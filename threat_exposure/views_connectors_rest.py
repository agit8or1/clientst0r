"""119.21 pages: generic REST pull and webhook connectors.

/threat-exposure/intel/connectors/rest/            list (REST, RSS / Atom, webhook and API connectors)
/threat-exposure/intel/connectors/rest/new/        add (created disabled)
/threat-exposure/intel/connectors/rest/<pk>/       settings, state, runs and row errors
  .../toggle/   enable / disable (POST)            .../test/    connection test (POST, REST)
  .../run/      run at the next scheduler pass     .../rotate/  new webhook token and secret
/threat-exposure/intel/connectors/hooks/<token>/   the signed webhook receiver (connectors.webhook)

Gate: module, "Threat intelligence" and "Integration adapters" on (404 off).
Permission: `threat_manage_integrations`; a customer connector needs it at that
customer, an MSP-wide connector for every customer; "run" also needs
`threat_run_sync`. A connector of a customer the user cannot reach is a 404.
Credentials and webhook secrets are write-only: stored encrypted, never put
back in a form, shown once when issued, logged only as "[replaced]".
No page calls out while it renders: the connection test is a POST (one bounded
GET, nothing stored, 10 per hour per user, audited) and "run" only asks the
scheduler.
"""
from __future__ import annotations

import json

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from audit.guard import audited_change
from core import safe_http

from . import access, audit
from . import http as ti_http
from .connectors import alerts_source, rest, rss_pull, schedule, webhook
from .models import ConnectorDefinition, ImportRowError, ImportRun, IntelHostAllowance, MappingTemplate

PERM = 'threat_manage_integrations'
SYNC_PERM = access.INTEL_RUN_SYNC_PERM
SWITCH = webhook.SWITCH
KINDS = ('rest', 'rss', 'webhook', 'api', 'alerts')   # rss: RSS / Atom pull; api: 119.22; alerts: stored SIEM / vendor alerts
PULL_KINDS = schedule.PULL_KINDS
AUDIT_OP = 'threat_intel_connector_change'
TEST_RATE = '10/h'
RUNS_PER_PAGE = 25

gate = access.require_intel_perm(PERM, switch=SWITCH)


def _may(user, connector, perm=PERM):
    if connector.organization_id is None:
        return access.can_manage_install(user, perm)
    return access.has_perm(user, connector.organization_id, perm)


def _get(request, pk, perm=PERM):
    connector = get_object_or_404(ConnectorDefinition.objects.select_related('organization', 'mapping_template'),
                                  pk=pk, kind__in=KINDS)
    if not _may(request.user, connector, perm):
        raise Http404('No such connector.')
    return connector


def _scoped(request):
    qs = ConnectorDefinition.objects.filter(kind__in=KINDS).select_related('organization')
    allowed = request.threat_org_ids
    if allowed is None:
        return qs
    if access.can_manage_install(request.user, PERM):
        return qs
    return qs.filter(organization_id__in=allowed)


def _json_field(label, help_text):
    return forms.CharField(required=False, label=label, help_text=help_text,
                           widget=forms.Textarea(attrs={'rows': 3, 'class': 'font-monospace'}))


class ConnectorForm(forms.ModelForm):
    new_credential = forms.CharField(required=False, label='New API key, token or user:password', strip=True,
                                     widget=forms.PasswordInput(render_value=False, attrs={'autocomplete': 'off'}),
                                     help_text='Stored encrypted and never shown again. Leave empty to keep.')
    clear_credential = forms.BooleanField(required=False, label='Remove the stored credential')
    mapping_json = _json_field('Field mapping (JSON)', 'Target field -> JSON path in one record, e.g. '
                               '{"fields": {"hostname": "device.name", "product": "app.name", '
                               '"version": "app.version", "kind": "type"}}. Targets: record_id, customer, hostname, '
                               'serial, kind, vendor, product, version, edition, build, observed_at.')
    customer_mapping_json = _json_field('Customer rules (MSP-wide connectors, JSON)',
                                        '{"values": {"Acme": 12}, "match_names": false}: the record\'s "customer" '
                                        'value to a customer id; with match_names an exact customer name or slug. '
                                        'Unresolved records are skipped, never guessed.')
    records_path = forms.CharField(required=False, max_length=200, label='Records JSON path',
                                   help_text='e.g. $.data.items (empty: the body is the list).')
    pagination = forms.ChoiceField(choices=rest.PAGINATION_STYLES, required=False, initial='none')
    page_size = forms.IntegerField(required=False, min_value=1, max_value=1000, initial=100)
    cursor_path = forms.CharField(required=False, max_length=200, label='Next cursor JSON path')
    next_link_path = forms.CharField(required=False, max_length=200, label='Next-page URL JSON path')
    max_pages = forms.IntegerField(required=False, min_value=1, max_value=100, initial=20)
    max_records = forms.IntegerField(required=False, min_value=1, max_value=50000, initial=10000)
    api_key_header = forms.CharField(required=False, max_length=60, initial='X-Api-Key')
    params_json = _json_field('Query parameters (JSON)', '{"status": "active"}. Never credentials: they go in '
                              'the authentication settings and are sent as a header.')
    require_timestamp = forms.BooleanField(required=False, initial=True,
                                           label='Require a signed timestamp (replay protection)')
    max_body_kb = forms.IntegerField(required=False, min_value=1, max_value=webhook.MAX_BODY_KB, initial=1024,
                                     label='Largest delivery (KB)')
    siem_endpoints = forms.CharField(required=False, max_length=600, label='Stored alerts: SIEM receiver ids',
                                     help_text='Comma-separated ids of SIEM receivers whose stored alerts this '
                                               'connector reads (Security → SIEM).')
    vendor_connections = forms.CharField(required=False, max_length=600,
                                         label='Stored alerts: security vendor connection ids',
                                         help_text='Comma-separated ids of security vendor connections.')
    max_items = forms.IntegerField(required=False, min_value=1, max_value=2000, initial=500,
                                   label='RSS / Atom: most items per pull')

    REST_OPTS = ('records_path', 'pagination', 'page_size', 'cursor_path', 'next_link_path', 'max_pages',
                 'max_records', 'api_key_header')
    HOOK_OPTS = ('records_path', 'require_timestamp', 'max_body_kb')
    RSS_OPTS = ('max_items',)
    ALERT_OPTS = ('siem_endpoints', 'vendor_connections', 'max_records')

    class Meta:
        model = ConnectorDefinition
        fields = ['name', 'key', 'kind', 'target', 'organization', 'base_url', 'auth_mode', 'schedule_minutes',
                  'mapping_template']

    def __init__(self, *args, user=None, allowed=None, **kwargs):
        super().__init__(*args, **kwargs)
        from core.models import Organization
        self.user = user
        self.fields['kind'].choices = [(k, l) for k, l in self.fields['kind'].choices if k in KINDS]
        orgs = Organization.objects.order_by('name')
        if allowed is not None:
            orgs = orgs.filter(pk__in=allowed)
        self.fields['organization'].queryset = orgs
        self.install = access.can_manage_install(user, PERM)
        self.fields['organization'].required = not self.install
        self.fields['organization'].empty_label = 'MSP-wide (customer rules decide)' if self.install else None
        self.fields['mapping_template'].queryset = MappingTemplate.objects.filter(kind__in=KINDS)
        self.fields['schedule_minutes'].help_text = 'REST: minutes between pulls (15 or more); empty = only on request.'
        self.fields['base_url'].help_text = ('REST: the endpoint; RSS / Atom: the feed (https). A private address '
                                            'needs an allowed host on the intelligence sources page.')
        inst = self.instance
        if inst.pk:
            self.fields['kind'].disabled = True
            self.fields['key'].disabled = True
            opts = inst.options or {}
            for name in set(self.REST_OPTS) | set(self.HOOK_OPTS) | set(self.RSS_OPTS) | set(self.ALERT_OPTS):
                if name in opts:
                    value = opts[name]
                    self.initial[name] = ', '.join(str(v) for v in value) if isinstance(value, list) else value
            self.initial['params_json'] = json.dumps(opts.get('params') or {}) if opts.get('params') else ''
            self.initial['mapping_json'] = json.dumps(inst.mapping, indent=1) if inst.mapping else ''
            self.initial['customer_mapping_json'] = json.dumps(inst.customer_mapping) if inst.customer_mapping else ''

    def _load(self, name):
        raw = (self.cleaned_data.get(name) or '').strip()
        if not raw:
            return {}
        if len(raw) > 20000:
            raise ValidationError('At most 20000 characters.')
        try:
            value = json.loads(raw)
        except ValueError:
            raise ValidationError('Not valid JSON.') from None
        if not isinstance(value, dict):
            raise ValidationError('A JSON object is expected.')
        return value

    def clean_mapping_json(self):
        return self._load('mapping_json')

    def clean_customer_mapping_json(self):
        return self._load('customer_mapping_json')

    def clean_params_json(self):
        return self._load('params_json')

    def clean_schedule_minutes(self):
        value = self.cleaned_data.get('schedule_minutes')
        if value is not None and not 15 <= value <= 7 * 24 * 60:
            raise ValidationError('Between 15 minutes and 7 days.')
        return value

    def clean_new_credential(self):
        value = self.cleaned_data.get('new_credential') or ''
        if any(c in value for c in '\r\n'):
            raise ValidationError('A credential cannot contain line breaks.')
        return value

    def _clean_alerts(self, data):
        if data.get('target') not in alerts_source.TARGETS:
            self.add_error('target', 'Stored security alerts are customer data: they are delivered to the '
                                     'technology inventory only.')
        data['base_url'] = ''
        org = data.get('organization')
        try:
            self.options_value = alerts_source.clean_options({k: data.get(k) for k in self.ALERT_OPTS},
                                                             org.pk if org else None)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return data

    def _check_endpoint(self, data, kind):
        url = data.get('base_url') or ''
        if kind == 'rss' and data.get('target') not in rss_pull.TARGETS:
            self.add_error('target', 'An RSS / Atom feed delivers news, advisories or threat records '
                                     '(install-wide), never customer inventory or scanner findings.')
        if kind == 'rss' and data.get('organization'):
            self.add_error('organization', 'An RSS / Atom feed is install-wide: leave the customer empty.')
        if not url:
            self.add_error('base_url', 'A REST or RSS / Atom connector needs an endpoint.')
            return
        host = rest.host_of(url)
        allowed_private = IntelHostAllowance.objects.filter(host=host).exists()
        if not url.lower().startswith('https://') and not allowed_private:
            self.add_error('base_url', 'Use https (plain http only for an allowed private host).')
        try:
            ti_http.validate(url)
        except safe_http.UnsafeURLError as exc:
            self.add_error('base_url', f'This address is not allowed: {exc}')

    def _clean_rss(self, data):
        try:
            self.options_value = rss_pull.clean_options({k: data.get(k) for k in self.RSS_OPTS})
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return data

    def _clean_api(self, data):
        if data.get('target') == 'scanner':
            self.add_error('target', 'Scanner findings are imported from scanner export files.')
        data['base_url'] = ''
        self.options_value = {}
        return data

    def _pull_or_hook_opts(self, data, kind):
        if kind in PULL_KINDS:
            opts = {k: data.get(k) for k in self.REST_OPTS}
            opts['params'] = data.get('params_json') or {}
            return opts
        data['base_url'] = ''
        return {k: data.get(k) for k in self.HOOK_OPTS}

    def clean(self):
        data = super().clean()
        kind = data.get('kind') or self.instance.kind
        if not self.install and not data.get('organization'):
            self.add_error('organization', 'Choose a customer: MSP-wide connectors need the permission for every '
                                           'customer.')
        if kind == 'alerts':
            return self._clean_alerts(data)
        if kind in PULL_KINDS:
            self._check_endpoint(data, kind)
        if kind == 'rss':
            return self._clean_rss(data)
        if kind == 'api':
            return self._clean_api(data)
        opts = self._pull_or_hook_opts(data, kind)
        try:
            self.options_value = rest.clean_options(opts, kind)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return data


def _render_form(request, form, connector=None, **extra):
    ctx = {'form': form, 'connector': connector,
           'page_title': connector.name if connector else 'Add a REST or webhook connector', 'allowed_hosts': list(IntelHostAllowance.objects.values_list(
        'host', flat=True)), **extra}
    return render(request, 'threat_exposure/connectors_rest/form.html', ctx)


def _save(form, request, connector):
    obj = form.save(commit=False)
    obj.options = form.options_value
    obj.mapping = form.cleaned_data.get('mapping_json') or {}
    obj.customer_mapping = form.cleaned_data.get('customer_mapping_json') or {}
    obj.allowed_host = rest.host_of(obj.base_url) if obj.kind in PULL_KINDS else ''
    change = ''
    if form.cleaned_data.get('clear_credential'):
        obj.credential, change = '', 'removed'
    elif form.cleaned_data.get('new_credential'):
        obj.credential, change = form.cleaned_data['new_credential'], 'replaced'
    if connector is None:
        obj.owner = request.user
        obj.enabled = False
    obj.save()
    return obj, change


AUDITED = ('name', 'target', 'organization_id', 'base_url', 'allowed_host', 'auth_mode', 'schedule_minutes',
           'mapping_template_id', 'options', 'mapping', 'customer_mapping')


@gate
def connector_list(request):
    rows = list(_scoped(request).order_by('name'))
    return render(request, 'threat_exposure/connectors_rest/list.html', {
        'rows': rows, 'now': timezone.now(),
        'install': access.can_manage_install(request.user, PERM),
    })


@gate
@audited_change(AUDIT_OP)
def connector_new(request):
    form = ConnectorForm(request.POST or None, user=request.user, allowed=request.threat_org_ids)
    if request.method == 'POST' and form.is_valid():
        obj, change = _save(form, request, None)
        audit.record(request.user, 'create', obj, f'Generic {obj.get_kind_display()} connector {obj.name} added '
                                                  f'(disabled)', event='threat_intel_connector_added',
                     request=request, changes={'credential': {'from': '', 'to': f'[{change}]'}} if change else None)
        if obj.kind == 'webhook':
            token, secret = webhook.issue_credentials(obj)
            return _credentials(request, obj, token, secret)
        messages.success(request, 'Connector added. It stays disabled until you enable it.')
        return redirect('threat_exposure:ti_connector_rest', obj.pk)
    return _render_form(request, form)


def _credentials(request, obj, token, secret):
    url = request.build_absolute_uri(reverse('threat_exposure:ti_connector_hook', args=[token]))
    response = render(request, 'threat_exposure/connectors_rest/credentials.html', {
        'connector': obj, 'hook_url': url, 'secret': secret,
        'signature_header': webhook.SIGNATURE_HEADER, 'timestamp_header': webhook.TIMESTAMP_HEADER})
    response['Cache-Control'] = 'no-store'
    return response


@gate
@audited_change(AUDIT_OP)
def connector_detail(request, pk):
    connector = _get(request, pk)
    if request.method == 'POST':
        before = {f: getattr(connector, f) for f in AUDITED}
        form = ConnectorForm(request.POST, instance=connector, user=request.user, allowed=request.threat_org_ids)
        if form.is_valid():
            obj, change = _save(form, request, connector)
            changes = audit.diff(before, {f: getattr(obj, f) for f in AUDITED})
            if change:
                changes['credential'] = {'from': '[redacted]', 'to': f'[{change}]'}   # never the value
            audit.record(request.user, 'update', obj, f'Generic connector {obj.name} settings changed',
                         event='threat_intel_connector_settings', request=request, changes=changes)
            messages.success(request, 'Connector settings saved.')
            return redirect('threat_exposure:ti_connector_rest', obj.pk)
    else:
        form = ConnectorForm(instance=connector, user=request.user, allowed=request.threat_org_ids)
    runs = Paginator(ImportRun.objects.filter(connector=connector).select_related('user')
                     .order_by('-created_at', '-pk'), RUNS_PER_PAGE).get_page(request.GET.get('page'))
    latest = runs.object_list[0] if runs.object_list else None
    row_errors = list(ImportRowError.objects.filter(run=latest)[:50]) if latest else []
    return _render_form(request, form, connector, runs=runs, latest=latest, row_errors=row_errors,
                        has_credential=bool(connector.credential), now=timezone.now(),
                        next_due=schedule.next_due(connector),
                        may_sync=_may(request.user, connector, SYNC_PERM),
                        hook_path=reverse('threat_exposure:ti_connector_hook', args=['TOKEN']),
                        api_path=_api_path(connector))


def _api_path(connector):
    if connector.kind != 'api':
        return ''
    from .api_ingest import ENDPOINT_FOR_TARGET
    return reverse('ti_ingest_api:records', args=[connector.key, ENDPOINT_FOR_TARGET.get(connector.target, '')])


def _ready(connector):
    """Why `connector` cannot be enabled ('' when it can)."""
    if connector.kind == 'api':     # records arrive in the canonical schema (connectors.sdk): no mapping
        return 'scanner findings are imported from files' if connector.target == 'scanner' else ''
    if not schedule.effective_mapping(connector):
        return 'it has no field mapping'
    try:
        if connector.kind == 'alerts':
            alerts_source.clean_options(connector.options, connector.organization_id)
            return '' if connector.target in alerts_source.TARGETS else 'stored alerts go to the inventory only'
        if connector.kind == 'rss':
            rss_pull.clean_options(connector.options)
        else:
            rest.clean_options(connector.options, connector.kind)
    except ValueError as exc:
        return f'its settings are invalid ({exc})'
    if connector.kind == 'rss' and (connector.target not in rss_pull.TARGETS or connector.organization_id):
        return 'an RSS / Atom feed delivers install-wide news, advisories or threat records only'
    if connector.kind in PULL_KINDS:
        if not connector.base_url or rest.host_of(connector.base_url) != connector.allowed_host:
            return 'its endpoint is missing or not on its allowed host'
    elif not (connector.webhook_secret and connector.webhook_token_hash):
        return 'it has no receiver token and signing secret (rotate them)'
    return ''


@require_POST
@gate
@audited_change(AUDIT_OP)
def connector_toggle(request, pk):
    connector = _get(request, pk)
    enable = request.POST.get('enabled') == '1'
    if enable and (why := _ready(connector)):
        messages.error(request, f'The connector cannot be enabled: {why}.')
        return redirect('threat_exposure:ti_connector_rest', connector.pk)
    if connector.enabled != enable:
        connector.enabled = enable
        connector.save(update_fields=['enabled', 'updated_at'])
        audit.record(request.user, 'update', connector,
                     f'Generic connector {connector.name} {"enabled" if enable else "disabled"}',
                     event='threat_intel_connector_toggled', request=request,
                     changes={'enabled': {'from': not enable, 'to': enable}})
    messages.success(request, f'{connector.name} is {"enabled" if enable else "disabled"}. '
                     + ('' if enable else 'Its stored inventory facts are kept and age into stale.'))
    return redirect('threat_exposure:ti_connector_rest', connector.pk)


@require_POST
@gate
@audited_change(AUDIT_OP)
def connector_test(request, pk):
    """REST connection test: one bounded GET of the first page (dry run;
    nothing parsed into records or stored), TEST_RATE per user, audited."""
    from django_ratelimit.core import is_ratelimited
    from .sources.connector import TestResult
    connector = _get(request, pk)
    if connector.kind not in ('rest', 'rss'):
        messages.error(request, 'Only REST and RSS / Atom connectors make an outbound connection; send a signed test '
                                'delivery from the sender and check the runs below.')
        return redirect('threat_exposure:ti_connector_rest', connector.pk)
    if is_ratelimited(request, group='threat_intel_connector_test', key='user', rate=TEST_RATE, increment=True):
        messages.error(request, 'Too many connection tests; try again later.')
        return redirect('threat_exposure:ti_connector_rest', connector.pk)
    try:
        puller = rss_pull.RssPullConnector if connector.kind == 'rss' else rest.RestConnector
        result = puller(connector).test_connection(connector)
    except ValueError as exc:
        result = TestResult(False, f'The connector settings are invalid: {exc}')
    audit.record(request.user, 'update', connector,
                 f'Generic connector {connector.name} connection test: {"ok" if result.ok else "failed"}',
                 event='threat_intel_connector_test', request=request,
                 extra={'ok': result.ok, 'http_status': result.http_status, 'reason': result.reason,
                        'message': result.message[:300], 'elapsed_ms': result.elapsed_ms, 'dry_run': True})
    (messages.success if result.ok else messages.error)(
        request, ('Connection test passed: ' if result.ok else 'Connection test failed: ') + result.message)
    return redirect('threat_exposure:ti_connector_rest', connector.pk)


@require_POST
@gate
@audited_change(AUDIT_OP)
def connector_run(request, pk):
    connector = _get(request, pk)
    if not _may(request.user, connector, SYNC_PERM):
        raise Http404('No such connector.')
    if connector.kind not in PULL_KINDS or not connector.enabled:
        messages.error(request, 'Only an enabled REST, RSS / Atom or stored-alerts connector can be run.')
        return redirect('threat_exposure:ti_connector_rest', connector.pk)
    schedule.request_run(connector, request.user)
    audit.record(request.user, 'update', connector, f'Generic connector {connector.name}: run requested',
                 event='threat_intel_connector_run_requested', request=request)
    messages.success(request, 'The connector runs at the next pass of the "ti_connectors" scheduled task.')
    return redirect('threat_exposure:ti_connector_rest', connector.pk)


@require_POST
@gate
@audited_change(AUDIT_OP)
def connector_rotate(request, pk):
    connector = _get(request, pk)
    if connector.kind != 'webhook':
        raise Http404('Not a webhook connector.')
    token, secret = webhook.issue_credentials(connector)
    audit.record(request.user, 'update', connector,
                 f'Generic webhook connector {connector.name}: receiver token and signing secret replaced',
                 event='threat_intel_connector_rotated', request=request,
                 changes={'webhook_secret': {'from': '[redacted]', 'to': '[replaced]'},
                          'webhook_token': {'from': '[redacted]', 'to': '[replaced]'}})
    return _credentials(request, connector, token, secret)


_HOOK_PATH = '/threat-exposure/intel/connectors/hooks/[token]/'


@csrf_exempt
def connector_hook(request, token):
    """Signed webhook receiver (no session: the URL token and the HMAC
    signature authenticate; see connectors.webhook).

    The path carries the receiver token, so Django's request logger (which
    writes the path of every 4xx/5xx response) is bypassed here: refusals and
    errors are logged by this view with the token replaced."""
    import logging

    from django.http import HttpResponse
    log = logging.getLogger('django.request')
    try:
        response = webhook.handle(request, token)
    except Http404:
        response = HttpResponse('Not found', status=404, content_type='text/plain')
    except Exception as exc:
        logging.getLogger(__name__).error('Webhook receiver failed: %s (%s %s)',
                                          exc.__class__.__name__, request.method, _HOOK_PATH)
        response = HttpResponse('Server error', status=500, content_type='text/plain')
    if response.status_code >= 400:
        log.warning('%s: %s %s', response.reason_phrase, request.method, _HOOK_PATH)
        response._has_been_logged = True
    return response
