"""119.4 administration pages: intelligence sources and the capability
registry.

Intelligence sources (/threat-exposure/intel/sources/): every built-in
definition (docs/threat_intel/SOURCES.md, all disabled) and every source row
with its health computed from stored fields (last attempt, last success,
errors, rate limit; a stale or failing source is never shown as current);
enable / disable, settings, write-only credentials, a connection test (a
bounded dry run on POST, rate-limited, audited) and the fetch runs with
their redacted errors; hosts allowed on a private network.
Needs `threat_manage_intel_sources` for every customer (install-wide
configuration of outbound traffic) and "Threat intelligence" on (404 off).

Capability registry (/threat-exposure/settings/capabilities/): what every
provider, adapter and source declares, declared versus fixture tested
versus live tested (a live test is only a recorded manual verification:
date, by, note), the existing connections discovered from local rows, and
the per-adapter switches (`AdapterSetting`). Needs
`threat_manage_integrations` for every customer; module on.

No page makes an outside call while it renders; only the connection test
POST calls out (through threat_exposure.http).
"""
from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from audit.guard import audited_change
from core import safe_http

from . import access, audit
from . import http as ti_http
from .models import AdapterSetting, CapabilityDeclaration, IntelFetchRun, IntelHostAllowance, IntelSource
from .sources import builtin, capabilities, connector, health, registry

SOURCES_PERM = access.INTEL_MANAGE_SOURCES_PERM
INTEGRATIONS_PERM = 'threat_manage_integrations'
AUDIT_OP = 'threat_intel_source_change'
TEST_RATE = '10/h'
RUNS_PER_PAGE = 25


def _intel_on():
    if not access.intel_feature_enabled(access.INTEL_SWITCH):
        raise Http404('Threat intelligence is turned off.')


# --- forms ----------------------------------------------------------------------------------------------

class SourceSettingsForm(forms.ModelForm):
    """Credentials are write-only: the field is never filled from the
    stored value; empty keeps it, "clear" removes it."""
    new_credential = forms.CharField(required=False, label='New API key or token', strip=True,
                                     widget=forms.PasswordInput(render_value=False, attrs={'autocomplete': 'off'}),
                                     help_text='Stored encrypted and never shown again. Leave empty to keep.')
    clear_credential = forms.BooleanField(required=False, label='Remove the stored credential')

    class Meta:
        model = IntelSource
        fields = ['url', 'auth_mode', 'poll_interval_minutes', 'rate_limit_per_minute', 'category', 'trust_level',
                  'priority', 'note']   # 119.6: category, trust level and priority are configurable
        widgets = {'note': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.is_builtin:
            # Built-in endpoints are fixed (the fetcher is written for them).
            self.fields['url'].disabled = True
        self.fields['rate_limit_per_minute'].help_text = 'Requests per minute to this host (empty: 30).'
        # 119.6: left out of a post (older clients), trust level and priority keep their stored values.
        self.fields['trust_level'].required = False
        self.fields['priority'].required = False

    def clean_url(self):
        url = self.cleaned_data['url']
        if self.instance.is_builtin:
            return self.instance.url
        try:
            ti_http.validate(url)
        except safe_http.UnsafeURLError as exc:
            raise ValidationError(f'This address is not allowed: {exc}') from None
        return url

    def clean_rate_limit_per_minute(self):
        value = self.cleaned_data.get('rate_limit_per_minute')
        if value is not None and not 1 <= value <= 600:
            raise ValidationError('Between 1 and 600 requests per minute.')
        return value

    def clean_trust_level(self):
        return self.cleaned_data.get('trust_level') or self.instance.trust_level

    def clean_priority(self):
        value = self.cleaned_data.get('priority')
        if value is None:
            return self.instance.priority
        if value is not None and not 0 <= value <= 1000:
            raise ValidationError('Between 0 and 1000 (lower wins when sources disagree).')
        return value

    def clean_new_credential(self):
        value = self.cleaned_data.get('new_credential') or ''
        if any(c in value for c in '\r\n'):
            raise ValidationError('A credential cannot contain line breaks.')
        return value


class HostAllowanceForm(forms.ModelForm):
    class Meta:
        model = IntelHostAllowance
        fields = ['host', 'reason']

    def clean_host(self):
        import ipaddress
        host = (self.cleaned_data.get('host') or '').strip().lower().strip('[]').rstrip('.')
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if not host or any(c in host for c in '/@ ?#\\') or (':' in host and literal is None):
            raise ValidationError('Enter a hostname or an IP address only (no scheme, port or path).')
        netloc = f'[{host}]' if literal is not None and literal.version == 6 else host
        try:
            # Metadata and other always-blocked names stay refused even when allowed.
            safe_http.validate_url(f'https://{netloc}/', safe_http.OutboundPolicy(allow_lan=True, allowed_ports=None))
        except safe_http.UnsafeURLError as exc:
            raise ValidationError(f'This host cannot be allowed: {exc}') from None
        return host


class LiveTestForm(forms.Form):
    live_tested_on = forms.DateField(label='Verified on', widget=forms.DateInput(attrs={'type': 'date'}))
    live_test_note = forms.CharField(label='What was verified, against which instance', max_length=500)

    def clean_live_tested_on(self):
        value = self.cleaned_data['live_tested_on']
        if value > timezone.localdate():
            raise ValidationError('A verification cannot be in the future.')
        return value


# --- intelligence sources -------------------------------------------------------------------------------

def _definition_rows(now):
    from .sources import vendor_priority
    boosted = vendor_priority.boosted_sources()   # 119.7 / 8.17: vendors in customer inventories
    rows = {s.key: s for s in IntelSource.objects.all()}
    fetcher_keys = set(registry.fetchers())
    kinds = dict(IntelSource._meta.get_field('kind').choices)
    out = []
    for spec in builtin.BUILTIN_SOURCES:
        src = rows.pop(spec['key'], None)
        out.append({'spec': spec, 'source': src, 'key': spec['key'], 'label': spec['label'],
                    'kind': spec['kind'], 'kind_label': kinds.get(spec['kind'], spec['kind']), 'owner': spec['owner'], 'supplies': spec['supplies'],
                    'recommended': spec['recommended'], 'inventory_vendor': boosted.get(spec['key']),
                    'has_fetcher': spec['key'] in fetcher_keys,
                    'health': health.source_health(src, now, has_fetcher=spec['key'] in fetcher_keys)
                    if src is not None else None})
    for src in sorted(rows.values(), key=lambda s: (s.priority, s.label)):
        has = registry.fetcher_for(src) is not None
        out.append({'spec': None, 'source': src, 'key': src.key, 'label': src.label, 'kind': src.kind,
                    'kind_label': kinds.get(src.kind, src.kind), 'owner': '', 'supplies': (), 'recommended': False, 'inventory_vendor': None, 'has_fetcher': has,
                    'health': health.source_health(src, now, has_fetcher=has)})
    return out


@access.require_install_perm(SOURCES_PERM)
def source_list(request):
    _intel_on()
    now = timezone.now()
    rows = _definition_rows(now)
    return render(request, 'threat_exposure/sources/list.html', {
        'rows': rows, 'now': now, 'missing': sum(1 for r in rows if r['source'] is None),
        'enabled_count': sum(1 for r in rows if r['source'] is not None and r['source'].enabled),
        'hosts': list(IntelHostAllowance.objects.select_related('created_by')),
        'host_form': HostAllowanceForm(),
        'feeds_on': access.intel_feature_enabled('intel_vuln_feeds_enabled'),
        'nvd_notice': builtin.NVD_NOTICE,   # 119.6: NVD's terms ask for the notice wherever its data is offered
        'news_on': access.intel_feature_enabled('intel_news_enabled'),
    })


@require_POST
@access.require_install_perm(SOURCES_PERM)
@audited_change(AUDIT_OP)
def add_builtin(request):
    _intel_on()
    result = builtin.sync_builtin_sources()
    audit.record(request.user, 'create', IntelSource(key='builtin', label='Built-in intelligence sources'),
                 f'Built-in intelligence source definitions added ({result["created"]} new, all disabled)',
                 event='threat_intel_sources_builtin', request=request, extra=result)
    messages.success(request, f'{result["created"]} built-in source(s) added, all disabled. Nothing downloads until '
                              f'you enable a source.')
    return redirect('threat_exposure:ti_sources')


@require_POST
@access.require_install_perm(SOURCES_PERM)
@audited_change(AUDIT_OP)
def source_setup(request, key):
    _intel_on()
    src = builtin.ensure_source(key)
    if src is None:
        raise Http404('No such built-in source.')
    audit.record(request.user, 'create', src, f'Intelligence source {src.label} added (disabled)',
                 event='threat_intel_source_added', request=request)
    return redirect('threat_exposure:ti_source', src.pk)


@access.require_install_perm(SOURCES_PERM)
@audited_change(AUDIT_OP)
def source_detail(request, pk):
    _intel_on()
    src = get_object_or_404(IntelSource, pk=pk)
    if request.method == 'POST':
        form = SourceSettingsForm(request.POST, instance=src)
        if form.is_valid():
            before = {f: getattr(IntelSource.objects.get(pk=src.pk), f) for f in form.Meta.fields}
            obj = form.save(commit=False)
            cred_change = ''
            if form.cleaned_data.get('clear_credential'):
                obj.credential = ''
                cred_change = 'removed'
            elif form.cleaned_data.get('new_credential'):
                obj.credential = form.cleaned_data['new_credential']
                cred_change = 'replaced'
            obj.updated_by = request.user
            obj.save()
            changes = audit.diff(before, {f: getattr(obj, f) for f in form.Meta.fields})
            if cred_change:
                changes['credential'] = {'from': '[redacted]', 'to': f'[{cred_change}]'}   # never the value
            audit.record(request.user, 'update', obj, f'Intelligence source {obj.label} settings changed',
                         event='threat_intel_source_settings', request=request, changes=changes)
            messages.success(request, 'Source settings saved.')
            return redirect('threat_exposure:ti_source', obj.pk)
    else:
        form = SourceSettingsForm(instance=src)
    now = timezone.now()
    fetcher = registry.fetcher_for(src)
    runs = Paginator(IntelFetchRun.objects.filter(source=src).select_related('started_by')
                     .order_by('-started_at', '-pk'), RUNS_PER_PAGE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/sources/detail.html', {
        'src': src, 'form': form, 'spec': builtin.BUILTIN_BY_KEY.get(src.key) if src.is_builtin else None,
        'health': health.source_health(src, now, has_fetcher=fetcher is not None), 'has_fetcher': fetcher is not None,
        'runs': runs, 'has_credential': bool(src.credential), 'now': now,
        'nvd_notice': builtin.NVD_NOTICE if src.key == 'nvd' or (src.checkpoint or {}).get('fetcher') == 'nvd' else '',
        'run_requested': bool((src.checkpoint or {}).get('run_requested')),
        'can_run': access.can_manage_install(request.user, access.INTEL_RUN_SYNC_PERM),
    })


@require_POST
@access.require_install_perm(SOURCES_PERM)
@audited_change(AUDIT_OP)
def source_toggle(request, pk):
    _intel_on()
    src = get_object_or_404(IntelSource, pk=pk)
    enable = request.POST.get('enabled') == '1'
    if src.enabled != enable:
        src.enabled = enable
        src.updated_by = request.user
        src.save(update_fields=['enabled', 'updated_by', 'updated_at'])
        audit.record(request.user, 'update', src,
                     f'Intelligence source {src.label} {"enabled" if enable else "disabled"}',
                     event='threat_intel_source_toggled', request=request,
                     changes={'enabled': {'from': not enable, 'to': enable}})
    if enable:
        messages.success(request, f'{src.label} is enabled. It is fetched by the scheduled feed job once its fetcher '
                                  f'and the feed switch are on; stored data is kept when you disable it.')
    else:
        messages.success(request, f'{src.label} is disabled. Its stored data is kept and labelled with its last '
                                  f'successful sync.')
    if request.POST.get('next') == 'list':
        return redirect('threat_exposure:ti_sources')
    return redirect('threat_exposure:ti_source', src.pk)


@require_POST
@access.require_install_perm(SOURCES_PERM)
@audited_change(AUDIT_OP)
def source_test(request, pk):
    """Connection test: one bounded GET (dry run; nothing parsed or stored),
    at most TEST_RATE per user, audited with the outcome (never the
    credential)."""
    _intel_on()
    from django_ratelimit.core import is_ratelimited
    src = get_object_or_404(IntelSource, pk=pk)
    if is_ratelimited(request, group='threat_intel_source_test', key='user', rate=TEST_RATE, increment=True):
        messages.error(request, 'Too many connection tests; try again later.')
        return redirect('threat_exposure:ti_source', src.pk)
    fetcher = registry.fetcher_for(src)
    tester = fetcher if hasattr(fetcher, 'test_connection') else connector.GenericFeedConnector()
    result = tester.test_connection(src)
    audit.record(request.user, 'update', src,
                 f'Intelligence source {src.label} connection test: {"ok" if result.ok else "failed"}',
                 event='threat_intel_source_test', request=request,
                 extra={'ok': result.ok, 'http_status': result.http_status, 'reason': result.reason,
                        'message': result.message[:300], 'elapsed_ms': result.elapsed_ms, 'dry_run': True})
    (messages.success if result.ok else messages.error)(
        request, ('Connection test passed: ' if result.ok else 'Connection test failed: ') + result.message)
    return redirect('threat_exposure:ti_source', src.pk)


@require_POST
@access.require_install_perm(SOURCES_PERM)
@audited_change(AUDIT_OP)
def host_add(request):
    _intel_on()
    form = HostAllowanceForm(request.POST)
    if form.is_valid():
        row = form.save(commit=False)
        row.created_by = request.user
        row.save()
        audit.record(request.user, 'create', row, f'Private-network host allowed for intelligence sources: {row.host}',
                     event='threat_intel_host_allowed', request=request, extra={'reason': row.reason})
        messages.success(request, f'{row.host} may now be reached on the local network.')
    else:
        messages.error(request, '; '.join(e for errs in form.errors.values() for e in errs))
    return redirect('threat_exposure:ti_sources')


@require_POST
@access.require_install_perm(SOURCES_PERM)
@audited_change(AUDIT_OP)
def host_remove(request, pk):
    _intel_on()
    row = get_object_or_404(IntelHostAllowance, pk=pk)
    audit.record(request.user, 'delete', row, f'Private-network host no longer allowed: {row.host}',
                 event='threat_intel_host_removed', request=request)
    row.delete()
    messages.success(request, 'Host removed: it is refused again unless it is public.')
    return redirect('threat_exposure:ti_sources')


# --- capability registry and adapter switches ---------------------------------------------------------

@access.require_install_perm(INTEGRATIONS_PERM)
def capability_list(request):
    from . import adapters
    rows = list(CapabilityDeclaration.objects.filter(connection_object_id__isnull=True))
    settings_rows = {s.adapter_key: s for s in AdapterSetting.objects.select_related('updated_by')}
    adapter_rows = [{'adapter': a, 'setting': settings_rows.get(a.key),
                     'enabled': settings_rows[a.key].enabled if a.key in settings_rows else True}
                    for a in adapters.registered()]
    providers = capabilities.matrix(rows)
    return render(request, 'threat_exposure/sources/capabilities.html', {
        'providers': providers, 'adapter_rows': adapter_rows, 'connections': capabilities.discover_connections(),
        'live_count': sum(p['live'] for p in providers), 'fixture_count': sum(p['fixture'] for p in providers),
        'declared_count': len(rows),
        'adapters_on': access.feature_enabled('integration_adapters_enabled'),
    })


@require_POST
@access.require_install_perm(INTEGRATIONS_PERM)
@audited_change(AUDIT_OP)
def capability_sync(request):
    result = capabilities.sync_declarations()
    audit.record(request.user, 'update', CapabilityDeclaration(provider_key='registry', capability=''),
                 f'Capability declarations refreshed from the code ({result["created"]} new, {result["updated"]} '
                 f'changed, {result["retired"]} no longer declared)', event='threat_capabilities_synced',
                 request=request, extra=result)
    messages.success(request, 'Capability declarations refreshed from the code. Live-test records were kept.')
    return redirect('threat_exposure:ti_capabilities')


@require_POST
@access.require_install_perm(INTEGRATIONS_PERM)
@audited_change(AUDIT_OP)
def capability_live(request, pk):
    """Record (or clear) a manual live verification: date, by (the signed-in
    user) and note. The only way a capability becomes "live tested"."""
    row = get_object_or_404(CapabilityDeclaration, pk=pk)
    before = {'live_tested_on': str(row.live_tested_on or ''), 'live_tested_by': row.live_tested_by,
              'live_test_note': row.live_test_note}
    if request.POST.get('clear') == '1':
        row.live_tested_on, row.live_tested_by, row.live_test_note = None, '', ''
    else:
        form = LiveTestForm(request.POST)
        if not form.is_valid():
            messages.error(request, '; '.join(e for errs in form.errors.values() for e in errs))
            return redirect('threat_exposure:ti_capabilities')
        row.live_tested_on = form.cleaned_data['live_tested_on']
        row.live_tested_by = (request.user.get_full_name() or request.user.get_username())[:120]
        row.live_test_note = form.cleaned_data['live_test_note']
    row.save()
    after = {'live_tested_on': str(row.live_tested_on or ''), 'live_tested_by': row.live_tested_by,
             'live_test_note': row.live_test_note}
    audit.record(request.user, 'update', row, f'Live verification of {row.provider_key} / {row.capability} '
                                              f'{"cleared" if row.live_tested_on is None else "recorded"}',
                 event='threat_capability_live_test', request=request, changes=audit.diff(before, after))
    messages.success(request, 'Live verification saved.')
    return redirect('threat_exposure:ti_capabilities')


@require_POST
@access.require_install_perm(INTEGRATIONS_PERM)
@audited_change(AUDIT_OP)
def adapter_toggle(request, key):
    from . import adapters
    if key not in {a.key for a in adapters.registered()}:
        raise Http404('No such adapter.')
    enable = request.POST.get('enabled') == '1'
    row, _created = AdapterSetting.objects.get_or_create(adapter_key=key)
    if row.enabled != enable or _created:
        before = not enable if not _created else True
        row.enabled = enable
        row.updated_by = request.user
        row.save()
        audit.record(request.user, 'update', row, f'Integration adapter {key} {"enabled" if enable else "disabled"}',
                     event='threat_adapter_toggled', request=request,
                     changes={'enabled': {'from': before, 'to': enable}})
    messages.success(request, f'Adapter {key} is {"on" if enable else "off"}. '
                              + ('' if enable else 'It writes nothing; its earlier observations are kept and age '
                                                   'into stale.'))
    return redirect('threat_exposure:ti_capabilities')
