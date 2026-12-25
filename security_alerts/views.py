"""
Phase 9 — Triage UI + webhook receiver for security alerts.
"""
from core.error_responses import public_error
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import (
    JsonResponse, HttpResponseBadRequest, HttpResponseForbidden,
    Http404,
)
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from accounts.permission_utils import require_perm, user_has_perm
from core.public_throttle import throttled
from .ingest import upsert_alert
from .siem import _bucket_severity
from .forms import (
    SecurityVendorConnectionForm,
    SecurityAlertRuleForm,
    SIEMWebhookEndpointForm,
)
from .models import (
    RemediationPlaybook,
    SecurityAlert,
    SecurityAlertRule,
    SecurityIncident,
    SecurityIncidentEvent,
    SecurityVendorConnection,
    SIEMWebhookEndpoint,
)
from audit.guard import audited_change
from integrations.settings_audit import audited_settings_view


def _reach(user, perm=None):
    """Customer ids whose security data the user may see (None = every
    customer); with `perm`, also where that action flag is held."""
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, 'security_alerts_view')
    if perm:
        # Action views: the action flag must be held in the record's own
        # customer. `require_perm` only asks "anywhere", so before v3.17.619
        # a flag from one membership (e.g. acknowledge at customer A)
        # applied to every customer the user could view.
        acting = orgs_with_perm(user, perm)
        if allowed is None:
            allowed = acting
        elif acting is not None:
            allowed = set(allowed) & set(acting)
    return allowed


def _by_customer(qs, user, perm=None, prefix=''):
    """Alerts and incidents by their customer: `client_org`, else the owning
    tenant (`organization`) — the rule executive/metrics, health_score and
    security_alerts/related use (51.91). Before, they were filtered on the
    owning tenant only, so a technician whose scope held the MSP's own
    tenant saw every customer's alerts on its connections."""
    from executive.metrics import limit_customer_or_owner
    return limit_customer_or_owner(qs, _reach(user, perm), customer=f'{prefix}client_org',
                                   owner=f'{prefix}organization')


def _config_rows(qs, user, perm=None, customer='client_org'):
    """Vendor connections, SIEM endpoints and alert rules: owned by a
    customer in reach and, when pinned to a customer (`client_org`, a rule's
    `match_client_org`), that customer in reach too (51.91)."""
    from django.db.models import Q
    ids = _reach(user, perm)
    if ids is None:
        return qs
    ids = list(ids)
    return qs.filter(organization_id__in=ids).filter(
        Q(**{f'{customer}__isnull': True}) | Q(**{f'{customer}_id__in': ids}))


def _user_orgs(user, perm=None):
    """Orgs whose security data the user may see.

    Uses the same rule as the rest of the app: superusers and MSP staff whose
    global role grants `security_alerts_view` (or who have no global role)
    see every organization; anyone else only the organizations, and their
    subsidiaries, where a membership grants it. Before v3.17.619 this read
    raw memberships, so a technician with a global role and no membership
    saw no alerts at all.
    """
    from core.models import Organization
    allowed = _reach(user, perm)
    if allowed is None:
        return Organization.objects.all()
    return Organization.objects.filter(pk__in=allowed)


def _owner_org(user, orgs):
    """Default owner offered for a new connection / rule / endpoint: the
    user's first membership when they may act there, else the only allowed
    customer. None when that leaves a choice: the form then asks (51.91;
    before, the first organization row was taken, so a technician without a
    membership filed MSP-wide connections under an arbitrary customer)."""
    primary = _primary_org(user)
    if primary is not None and orgs.filter(pk=primary.pk).exists():
        return primary
    first_two = list(orgs.order_by('pk')[:2])
    return first_two[0] if len(first_two) == 1 else None


def _primary_org(user):
    membership = user.memberships.filter(is_active=True).select_related('organization').first()
    return membership.organization if membership else None


# ---------------------------------------------------------------------------
# Alert list / detail / triage actions
# ---------------------------------------------------------------------------

def _safe_date(value, parse_date):
    try:
        return parse_date(value or '')
    except ValueError:
        return None


@login_required
@require_perm('security_alerts_view')
def alert_list(request):
    qs = _by_customer(SecurityAlert.objects.all(), request.user).select_related(
        'connection', 'client_org', 'organization', 'auto_ticket',
    )

    severity = request.GET.get('severity')
    status = request.GET.get('status')
    vendor = request.GET.get('vendor')
    client = request.GET.get('client')
    start = request.GET.get('start')
    end = request.GET.get('end')
    late = request.GET.get('late') == '1'

    if late:
        qs = qs.filter(delivered_late=True)
    if severity:
        qs = qs.filter(severity=severity)
    if status:
        qs = qs.filter(status=status)
    if vendor:
        qs = qs.filter(connection__provider=vendor)
    # Malformed filter values are ignored instead of failing the page.
    from django.utils.dateparse import parse_date
    if client and client.isdigit():
        from executive.metrics import limit_customer_or_owner
        qs = limit_customer_or_owner(qs, {int(client)})
    start_date = _safe_date(start, parse_date)
    end_date = _safe_date(end, parse_date)
    if start_date:
        qs = qs.filter(seen_at__date__gte=start_date)
    if end_date:
        qs = qs.filter(seen_at__date__lte=end_date)

    alerts = qs.order_by('-seen_at')[:500]

    context = {
        'alerts': alerts,
        'severity_choices': SecurityAlert.SEVERITY_CHOICES,
        'status_choices': SecurityAlert.STATUS_CHOICES,
        'provider_choices': SecurityVendorConnection.PROVIDER_CHOICES,
        'clients': _user_orgs(request.user),
        'filters': {
            'severity': severity or '', 'status': status or '',
            'vendor': vendor or '', 'client': client or '',
            'start': start or '', 'end': end or '', 'late': '1' if late else '',
        },
        'can_acknowledge': user_has_perm(request.user, 'security_alerts_acknowledge'),
        'can_manage_rules': user_has_perm(request.user, 'security_alerts_create_rules'),
        'can_manage_connections': user_has_perm(request.user, 'security_alerts_manage_connections'),
    }
    return render(request, 'security_alerts/alert_list.html', context)


@login_required
@require_perm('security_alerts_view')
def alert_detail(request, pk):
    alert = get_object_or_404(
        _by_customer(SecurityAlert.objects.all(), request.user).select_related(
            'connection', 'client_org', 'organization',
            'acknowledged_by', 'auto_ticket',
        ),
        pk=pk,
    )
    pretty_payload = json.dumps(alert.raw_payload or {}, indent=2, sort_keys=True)
    from .related import related_devices
    return render(request, 'security_alerts/alert_detail.html', {
        'alert': alert,
        'pretty_payload': pretty_payload,
        'can_acknowledge': user_has_perm(request.user, 'security_alerts_acknowledge'),
        # Workflow: alert -> incident -> device -> RMM. Incidents in the
        # customers this user may view, as on the incident list.
        'incidents': _by_customer(alert.incidents.all(), request.user).order_by('-opened_at')[:10],
        'related': related_devices(request, alert),
    })


@login_required
@require_perm('security_alerts_acknowledge')
@require_POST
def alert_decide(request, pk):
    """Acknowledge / dismiss / resolve / convert to ticket."""
    alert = get_object_or_404(
        _by_customer(SecurityAlert.objects.all(), request.user, 'security_alerts_acknowledge')
        .select_related('connection'),
        pk=pk,
    )
    decision = (request.POST.get('decision') or '').lower()
    now = timezone.now()
    # An alert someone already resolved or dismissed is closed: a stray or
    # repeated click must not reopen it or overwrite its acknowledge time
    # (which is what the response-time report measures).
    if decision in ('acknowledge', 'dismiss', 'resolve', 'convert') and alert.status in ('dismissed', 'resolved'):
        messages.info(request, f'This alert is already {alert.get_status_display().lower()}.')
    elif decision == 'acknowledge' and alert.status == 'acknowledged':
        messages.info(request, 'This alert is already acknowledged.')
    elif decision == 'acknowledge':
        alert.status = 'acknowledged'
        alert.acknowledged_at = now
        alert.acknowledged_by = request.user
        alert.save(update_fields=['status', 'acknowledged_at', 'acknowledged_by'])
        messages.success(request, 'Alert acknowledged.')
    elif decision == 'dismiss':
        alert.status = 'dismissed'
        alert.save(update_fields=['status'])
        messages.info(request, 'Alert dismissed.')
    elif decision == 'resolve':
        alert.status = 'resolved'
        alert.resolved_at = now
        alert.save(update_fields=['status', 'resolved_at'])
        messages.success(request, 'Alert resolved.')
    elif decision == 'convert':
        # Force-create a ticket regardless of rules: synthesize a one-off rule path.
        from psa.models import Ticket, Queue, TicketPriority, TicketStatus, TicketType
        try:
            queue = Queue.objects.filter(is_active=True).first()
            priority_code = {
                'critical': 'P1', 'high': 'P2', 'medium': 'P3',
                'low': 'P4', 'info': 'P5',
            }.get(alert.severity, 'P3')
            priority = (TicketPriority.objects.filter(code=priority_code).first()
                        or TicketPriority.objects.first())
            status = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first()
            ttype = TicketType.objects.first()
            ticket = Ticket.objects.create(
                organization=alert.client_org or alert.organization,
                subject=f'[Security] {alert.title[:200]}',
                description=alert.description or '',
                queue=queue, priority=priority, status=status, ticket_type=ttype,
                source='monitoring',
                created_by=request.user,
            )
            alert.auto_ticket = ticket
            fields = ['auto_ticket']
            if alert.status == 'new':
                alert.status = 'acknowledged'
                alert.acknowledged_at = now
                alert.acknowledged_by = request.user
                fields += ['status', 'acknowledged_at', 'acknowledged_by']
            alert.save(update_fields=fields)
            messages.success(request, f'Created ticket {ticket.ticket_number}.')
        except Exception as exc:
            messages.error(request, f'Failed to create ticket: {exc}')
    else:
        messages.error(request, f'Unknown decision: {decision}')
    from core.safe_redirect import safe_post_next
    return redirect(safe_post_next(request, 'security_alerts:alert_list'))


# The statuses each bulk decision changes (alert_bulk_decide).
_BULK_FROM = {
    'acknowledge': ('new',),
    'dismiss': ('new', 'acknowledged'),
    'resolve': ('new', 'acknowledged'),
}


@login_required
@require_perm('security_alerts_acknowledge')
@require_POST
def alert_bulk_decide(request):
    decision = (request.POST.get('decision') or '').lower()
    ids = request.POST.getlist('alert_ids')
    qs = _by_customer(SecurityAlert.objects.filter(pk__in=ids), request.user, 'security_alerts_acknowledge')
    now = timezone.now()
    n = 0
    from core.bulk_preview import render_preview, wants_preview
    if wants_preview(request) and decision in _BULK_FROM:
        # 113.11: the alerts this decision would change, before it runs.
        from django.urls import reverse
        affected = list(qs.filter(status__in=_BULK_FROM[decision]).select_related('organization')
                        .order_by('-seen_at'))
        verb = {'acknowledge': 'Acknowledge', 'dismiss': 'Dismiss', 'resolve': 'Resolve'}[decision]
        return render_preview(
            request, title=f'{verb} security alerts', action_label=verb,
            rows=[{'label': a.title, 'href': reverse('security_alerts:alert_detail', args=[a.pk]),
                   'detail': f'{a.get_severity_display()} · {a.get_status_display()} · '
                             f'{a.organization.name if a.organization_id else ""}'} for a in affected],
            skipped=len([i for i in ids if str(i).isdigit()]) - len(affected),
            columns=('Alert', 'Severity · status · customer'),
            cancel_url=reverse('security_alerts:alert_list'))
    if decision == 'acknowledge':
        n = qs.filter(status='new').update(
            status='acknowledged', acknowledged_at=now, acknowledged_by=request.user,
        )
        done = 'acknowledged'
    elif decision == 'dismiss':
        n = qs.filter(status__in=('new', 'acknowledged')).update(status='dismissed')
        done = 'dismissed'
    elif decision == 'resolve':
        n = qs.filter(status__in=('new', 'acknowledged')).update(status='resolved', resolved_at=now)
        done = 'resolved'
    else:
        messages.error(request, f'Unknown bulk decision: {decision}')
        return redirect('security_alerts:alert_list')
    messages.success(request, f'{n} alert{"s" if n != 1 else ""} {done}.')
    return redirect('security_alerts:alert_list')


# ---------------------------------------------------------------------------
# Connections CRUD
# ---------------------------------------------------------------------------

@login_required
@require_perm('security_alerts_view')
def connection_list(request):
    conns = _config_rows(SecurityVendorConnection.objects.all(), request.user).select_related(
        'organization', 'client_org',
    )
    from .provider_screens import SECURITY
    can_manage = user_has_perm(request.user, 'security_alerts_manage_connections')
    conns = list(conns)
    _attach_poll_state(conns)
    return render(request, 'security_alerts/connection_list.html', {
        'connections': conns,
        'can_manage': can_manage,
        'category': SECURITY,
        'provider_tiles': SECURITY.tiles(list(conns)) if can_manage else [],
    })


def _attach_poll_state(conns):
    """84.1/84.5: each connection's last successful API poll and whether
    that is stale, from the monitoring health record (one query)."""
    from datetime import timedelta

    from django.contrib.contenttypes.models import ContentType

    from events.source_health_store import default_stale_minutes
    from integrations.models import IntegrationSyncHealth
    if not conns:
        return
    ct = ContentType.objects.get_for_model(SecurityVendorConnection)
    rows = {r.object_id: r for r in IntegrationSyncHealth.objects.filter(
        content_type=ct, kind='security', object_id__in=[c.pk for c in conns])}
    now = timezone.now()
    for c in conns:
        row = rows.get(c.pk)
        c.last_success_at = row.last_success_at if row else None
        minutes = (row.stale_after_minutes if row else None) or default_stale_minutes(c, 'security')
        c.poll_stale = _poll_is_stale(c, now - timedelta(minutes=minutes))


def _poll_is_stale(conn, cutoff):
    """An API poll that is switched on and has not succeeded since ``cutoff``."""
    if not (conn.polls_api and conn.api_polling_enabled and conn.is_active):
        return False
    return conn.last_success_at is None or conn.last_success_at < cutoff


@login_required
@require_perm('security_alerts_manage_connections')
@audited_change('integration_settings_change')
def connection_create(request):
    """The old generic "New Connection" URL: GET opens the vendor picker (or,
    with ?provider=, that vendor's screen); a POST naming a provider is still
    handled as that vendor's screen."""
    from integrations.provider_screens import redirect_to_picker
    from .provider_screens import SECURITY
    if request.method != 'POST':
        return redirect_to_picker(request, SECURITY)
    spec = SECURITY.get(request.POST.get('provider') or '')
    if spec is None:
        messages.error(request, 'Choose a security vendor.')
        return redirect('security_alerts:connection_list')
    return _connection_form(request, None, spec)


@login_required
@require_perm('security_alerts_manage_connections')
@audited_change('integration_settings_change')
def connection_provider_new(request, provider):
    """One vendor's own configuration screen (new connection)."""
    from .provider_screens import SECURITY
    spec = SECURITY.get(provider)
    if spec is None:
        raise Http404('Unknown security vendor')
    return _connection_form(request, None, spec)


@login_required
@require_perm('security_alerts_manage_connections')
@audited_change('integration_settings_change')
def connection_form(request, pk=None):
    if pk is None:
        return connection_create(request)
    return _connection_form(request, pk, None)


def _connection_form(request, pk, spec):
    from .provider_screens import SECURITY, VENDOR_CATEGORY
    orgs = _user_orgs(request.user, 'security_alerts_manage_connections')
    _scope_kw = {'orgs': orgs, 'owner_default': _owner_org(request.user, orgs)}
    instance = None
    if pk is not None:
        instance = get_object_or_404(
            _config_rows(SecurityVendorConnection.objects.all(), request.user,
                         'security_alerts_manage_connections'), pk=pk,
        )
        spec = SECURITY.for_connection(instance)
    screen = SECURITY.screen_context(spec, item=instance)
    if request.method == 'POST' and instance and request.POST.get('regenerate_webhook'):
        # Token is stored hashed and the secret encrypted, so the only way
        # to hand them out again is to mint new ones.
        instance.issue_webhook_credentials()
        instance.save(update_fields=['webhook_token_hash', 'webhook_secret', 'updated_at'])
        messages.warning(request, 'New webhook URL and secret issued. The previous ones no longer work.')
        return render(request, 'security_alerts/connection_form.html', {
            'form': SecurityVendorConnectionForm(instance=instance, provider_spec=spec, **_scope_kw), 'instance': instance,
            'issued_webhook_token': instance.issued_webhook_token,
            'issued_webhook_secret': instance.issued_webhook_secret, **screen,
        })
    if request.method == 'POST':
        old_cutover = instance.signature_required_from if instance else None
        form = SecurityVendorConnectionForm(request.POST, instance=instance, provider_spec=spec, **_scope_kw)
        if form.is_valid():
            obj = form.save(commit=False)
            if not instance:
                obj.organization = form.cleaned_data['owner']
                obj.created_by = request.user
                obj.category = VENDOR_CATEGORY.get(obj.provider, obj.category or 'edr')
            obj.save()
            from .signature_cutover import audit_cutover_change
            audit_cutover_change(request, obj, old_cutover, obj.signature_required_from)
            issued = getattr(obj, 'issued_webhook_token', None)
            if issued:
                # Shown in this response only — never stored in the session.
                messages.success(request, 'Connection saved. Copy the webhook URL and secret now; they are not shown again.')
                return render(request, 'security_alerts/connection_form.html', {
                    'form': SecurityVendorConnectionForm(instance=obj, provider_spec=spec, **_scope_kw), 'instance': obj,
                    'issued_webhook_token': issued,
                    'issued_webhook_secret': obj.issued_webhook_secret, **screen,
                })
            messages.success(request, 'Connection saved.')
            return redirect('security_alerts:connection_list')
    else:
        form = SecurityVendorConnectionForm(instance=instance, provider_spec=spec, **_scope_kw)
    return render(request, 'security_alerts/connection_form.html', {
        'form': form, 'instance': instance, **screen,
    })


@login_required
@require_perm('security_alerts_manage_connections')
@require_POST
def connection_test(request, pk):
    conn = get_object_or_404(_config_rows(SecurityVendorConnection.objects.all(), request.user,
                                          'security_alerts_manage_connections'), pk=pk)
    from .capabilities import api_adapter, not_implemented_message
    adapter = api_adapter(conn.provider)
    if not adapter:
        return JsonResponse({'ok': False, 'code': 'not_implemented',
                             'message': not_implemented_message(conn.get_provider_display())})
    try:
        result = adapter.test_connection(conn)
    except Exception as exc:
        result = {'ok': False, 'message': public_error(exc, 'Connection test failed')}
    return JsonResponse(result)


@login_required
@require_perm('security_alerts_manage_connections')
@require_POST
def connection_sync(request, pk):
    conn = get_object_or_404(_config_rows(SecurityVendorConnection.objects.all(), request.user,
                                          'security_alerts_manage_connections'), pk=pk)
    from .capabilities import api_adapter, not_implemented_message
    adapter = api_adapter(conn.provider)
    if not adapter:
        messages.warning(request, not_implemented_message(conn.get_provider_display()))
        return redirect('security_alerts:connection_list')
    result = adapter.sync(conn)
    if result.get('ok'):
        messages.success(request, f'Sync ok — imported {result.get("records_imported", 0)} alert(s).')
    else:
        messages.error(request, f'Sync failed: {result.get("errors")}')
    return redirect('security_alerts:connection_list')


# ---------------------------------------------------------------------------
# Rules CRUD
# ---------------------------------------------------------------------------

@login_required
@require_perm('security_alerts_view')
def rule_list(request):
    rules = _config_rows(SecurityAlertRule.objects.all(), request.user, customer='match_client_org')
    return render(request, 'security_alerts/rule_list.html', {
        'rules': rules,
        'can_manage': user_has_perm(request.user, 'security_alerts_create_rules'),
    })


@login_required
@require_perm('security_alerts_create_rules')
def rule_form(request, pk=None):
    orgs = _user_orgs(request.user, 'security_alerts_create_rules')
    _scope_kw = {'orgs': orgs, 'owner_default': _owner_org(request.user, orgs)}
    instance = None
    if pk is not None:
        instance = get_object_or_404(_config_rows(SecurityAlertRule.objects.all(), request.user,
                                                  'security_alerts_create_rules', customer='match_client_org'),
                                     pk=pk)
    if request.method == 'POST':
        form = SecurityAlertRuleForm(request.POST, instance=instance, **_scope_kw)
        if form.is_valid():
            obj = form.save(commit=False)
            if not instance:
                obj.organization = form.cleaned_data['owner']
            obj.save()
            messages.success(request, 'Rule saved.')
            return redirect('security_alerts:rule_list')
    else:
        form = SecurityAlertRuleForm(instance=instance, **_scope_kw)
    return render(request, 'security_alerts/rule_form.html', {
        'form': form, 'instance': instance,
    })


# Largest webhook body accepted (vendor and SIEM receivers).
WEBHOOK_MAX_BYTES = 2 * 1024 * 1024


# ---------------------------------------------------------------------------
# Inbound webhook
# ---------------------------------------------------------------------------

@csrf_exempt
def webhook_receive(request, token):
    """
    Vendor-agnostic inbound webhook. URL contains a per-connection
    token. Optional HMAC signature header for cryptographic auth.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest('POST only')

    conn = SecurityVendorConnection.lookup_by_webhook_token(token, is_active=True)
    if not conn:
        raise Http404('Unknown webhook token')

    from api_access import webhook_guard as G
    from .siem import verify_signature
    try:
        body = G.read_body(request, WEBHOOK_MAX_BYTES)
        ts = G.timestamp(request)
    except G.Refused as exc:
        return exc.response()
    material = G.signed_material(ts, body)
    sig_header = request.META.get('HTTP_X_CST0R_SIGNATURE') or ''
    receiver = f'security_vendor:{conn.pk}'
    required = conn.signature_enforced  # switch on, or cut-over date reached (51.88)
    if sig_header or required or ts is not None:
        # A timestamp is only meaningful when it is signed.
        if not (conn.webhook_secret and verify_signature(conn.webhook_secret, material, sig_header)):
            if not sig_header:
                from .signature_cutover import record_unsigned_refusal
                record_unsigned_refusal(conn, receiver)
            return HttpResponseForbidden('Invalid or missing signature')
    # Per-connection rate limit (82.3): checked after authentication, before
    # the replay claim, so a refused delivery is accepted when retried.
    from events.ingest_limits import allow, throttled_response
    ok, retry_after = allow(receiver, label=f'Security vendor: {conn.name}', organization=conn.organization)
    if not ok:
        return throttled_response(retry_after)
    if not G.claim(receiver, material, ts is not None):
        return G.duplicate_response()
    try:
        return _vendor_ingest(conn, request, body)
    except Exception:
        G.release(receiver, material)
        raise


def _vendor_ingest(conn, request, body):

    # Resolve adapter
    from integrations.sdk.registry import get as get_provider
    adapter = get_provider(f'security_{conn.provider}') or get_provider(conn.provider)

    alerts = []
    if adapter and hasattr(adapter, 'webhook_handler'):
        try:
            alerts = adapter.webhook_handler(conn, request) or []
        except NotImplementedError:
            alerts = []
        except Exception:
            # Adapter doesn't implement (or raised the SDK NotSupported
            # sentinel) — fall through to generic JSON parsing below.
            alerts = []
    if not alerts:
        # Fallback: parse JSON body as a single alert dict
        try:
            data = json.loads(body.decode('utf-8') or '{}')
            if isinstance(data, dict):
                alerts = [data]
            elif isinstance(data, list):
                alerts = data
        except Exception:
            alerts = []

    # Persist alerts via the same code path as sync()
    from .adapters.base import _maybe_auto_ticket
    imported = 0
    for a in alerts:
        ext = a.get('external_id') or a.get('id') or ''
        if not ext:
            continue
        obj, created = upsert_alert(
            {'connection': conn, 'external_id': ext},
            {
                'organization': conn.organization,
                'client_org': conn.client_org,
                'severity': _bucket_severity(a.get('severity')),
                'title': (a.get('title') or '')[:300],
                'description': a.get('description') or '',
                'asset_hint': (a.get('asset_hint') or '')[:200],
                'raw_payload': a if isinstance(a, dict) else {},
            },
        )
        if created:
            imported += 1
            _maybe_auto_ticket(obj)
            try:
                from .models import _correlate_alert_to_incident
                _correlate_alert_to_incident(obj)
            except Exception:
                pass

    conn.last_sync_at = timezone.now()
    conn.last_sync_status = 'ok'
    conn.last_error = ''
    conn.save(update_fields=['last_sync_at', 'last_sync_status', 'last_error'])
    return JsonResponse({'ok': True, 'imported': imported})


# ---------------------------------------------------------------------------
# Phase 23 v3.17.337 — SIEM webhook endpoints (CRUD + receiver)
# ---------------------------------------------------------------------------

@login_required
@require_perm('security_alerts_view')
def siem_endpoint_list(request):
    endpoints = _config_rows(SIEMWebhookEndpoint.objects.all(), request.user).select_related('organization', 'client_org')
    return render(request, 'security_alerts/siem_endpoint_list.html', {
        'endpoints': endpoints,
        'can_manage': user_has_perm(request.user, 'security_alerts_manage_connections'),
    })


@login_required
@require_perm('security_alerts_manage_connections')
@audited_settings_view
def siem_endpoint_form(request, pk=None):
    orgs = _user_orgs(request.user, 'security_alerts_manage_connections')
    _scope_kw = {'orgs': orgs, 'owner_default': _owner_org(request.user, orgs)}
    instance = None
    if pk is not None:
        instance = get_object_or_404(
            _config_rows(SIEMWebhookEndpoint.objects.all(), request.user,
                         'security_alerts_manage_connections'), pk=pk,
        )
    if request.method == 'POST' and instance and request.POST.get('regenerate_webhook'):
        instance.issue_webhook_credentials()
        instance.save(update_fields=['token_hash', 'hmac_secret', 'updated_at'])
        from audit.models import AuditLog
        AuditLog.log(
            user=request.user,
            action='siem_endpoint_saved',
            organization=instance.organization,
            object_type='security_alerts.SIEMWebhookEndpoint',
            object_id=instance.pk,
            object_repr=instance.name,
            description=f'Issued new webhook URL token and HMAC secret for {instance.name}',
        )
        messages.warning(request, 'New webhook URL and HMAC secret issued. The previous ones no longer work.')
        return render(request, 'security_alerts/siem_endpoint_form.html', {
            'form': SIEMWebhookEndpointForm(instance=instance, **_scope_kw), 'instance': instance,
            'issued_token': instance.issued_token,
            'issued_hmac_secret': instance.issued_hmac_secret,
        })
    if request.method == 'POST':
        old_cutover = instance.signature_required_from if instance else None
        form = SIEMWebhookEndpointForm(request.POST, instance=instance, **_scope_kw)
        if form.is_valid():
            obj = form.save(commit=False)
            if not instance:
                obj.organization = form.cleaned_data['owner']
                obj.created_by = request.user
            obj.save()
            from .signature_cutover import audit_cutover_change
            audit_cutover_change(request, obj, old_cutover, obj.signature_required_from)
            from audit.models import AuditLog
            AuditLog.log(
                user=request.user,
                action='siem_endpoint_saved',
                organization=obj.organization,
                object_type='security_alerts.SIEMWebhookEndpoint',
                object_id=obj.pk,
                object_repr=obj.name,
                description=f'Saved SIEM webhook endpoint {obj.name}',
            )
            issued = getattr(obj, 'issued_token', None)
            if issued:
                messages.success(request, 'SIEM webhook endpoint saved. Copy the URL and HMAC secret now; they are not shown again.')
                return render(request, 'security_alerts/siem_endpoint_form.html', {
                    'form': SIEMWebhookEndpointForm(instance=obj, **_scope_kw), 'instance': obj,
                    'issued_token': issued,
                    'issued_hmac_secret': obj.issued_hmac_secret,
                })
            messages.success(request, 'SIEM webhook endpoint saved.')
            return redirect('security_alerts:siem_endpoint_list')
    else:
        form = SIEMWebhookEndpointForm(instance=instance, **_scope_kw)
    return render(request, 'security_alerts/siem_endpoint_form.html', {
        'form': form, 'instance': instance,
    })


@csrf_exempt
def siem_webhook_receive(request, token):
    """Phase 23 v3.17.337 — generic CEF/JSON inbound webhook.

    Authenticates with the per-endpoint URL token; optional HMAC-SHA256
    signature in `X-Cst0r-Signature`. Returns 404 for unknown tokens,
    403 for invalid signatures (or missing when `require_hmac=True`).
    """
    from .siem import (
        verify_signature,
    )
    if request.method != 'POST':
        return HttpResponseBadRequest('POST only')

    endpoint = SIEMWebhookEndpoint.lookup_by_token(token, is_active=True)
    if not endpoint:
        raise Http404('Unknown SIEM webhook token')

    from api_access import webhook_guard as G
    try:
        body = G.read_body(request, WEBHOOK_MAX_BYTES)
        ts = G.timestamp(request)
    except G.Refused as exc:
        return exc.response()
    material = G.signed_material(ts, body)
    sig_header = request.META.get('HTTP_X_CST0R_SIGNATURE') or ''
    receiver = f'siem:{endpoint.pk}'
    # Required: switch on, or the cut-over date reached (51.88).
    if endpoint.signature_enforced or sig_header or ts is not None:
        # Signature required, or present (never accept a bogus one), or a
        # timestamp was sent (only meaningful when signed).
        if not sig_header or not verify_signature(endpoint.hmac_secret, material, sig_header):
            if not sig_header:
                from .signature_cutover import record_unsigned_refusal
                record_unsigned_refusal(endpoint, receiver)
            return HttpResponseForbidden('Invalid or missing signature')
    from events.ingest_limits import allow, throttled_response
    ok, retry_after = allow(receiver, label=f'SIEM: {endpoint.name}', organization=endpoint.organization)
    if not ok:
        return throttled_response(retry_after)
    if not G.claim(receiver, material, ts is not None):
        return G.duplicate_response()
    try:
        response = _siem_ingest(endpoint, body)
    except Exception:
        G.release(receiver, material)
        raise
    if response.status_code >= 400:
        G.release(receiver, material)
    return response


def _siem_ingest(endpoint, body):
    from .siem import ingest_payload, parse_inbound

    try:
        alerts = parse_inbound(body, endpoint.expected_format)
    except Exception as exc:
        endpoint.last_error = str(exc)[:500]
        endpoint.save(update_fields=['last_error'])
        return JsonResponse({'ok': False, 'error': 'parse_failed'}, status=400)

    if not alerts:
        endpoint.last_error = 'no_events_parsed'
        endpoint.save(update_fields=['last_error'])
        return JsonResponse(
            {'ok': True, 'imported': 0, 'note': 'no events parsed'},
        )

    imported = ingest_payload(endpoint, alerts)
    endpoint.last_seen_at = timezone.now()
    endpoint.last_error = ''
    endpoint.received_count = (endpoint.received_count or 0) + len(alerts)
    endpoint.save(update_fields=['last_seen_at', 'last_error', 'received_count'])
    return JsonResponse({
        'ok': True,
        'received': len(alerts),
        'imported': imported,
    })


# ---------------------------------------------------------------------------
# Phase 23 v3.17.338 — Security incidents + timelines
# ---------------------------------------------------------------------------

@login_required
@require_perm('security_alerts_view')
def incident_list(request):
    qs = _by_customer(SecurityIncident.objects.all(), request.user).select_related('client_org', 'organization', 'assigned_to')

    severity = request.GET.get('severity')
    status = request.GET.get('status')
    if severity:
        qs = qs.filter(severity=severity)
    if status:
        qs = qs.filter(status=status)

    incidents = qs.order_by('-opened_at')[:300]
    return render(request, 'security_alerts/incident_list.html', {
        'incidents': incidents,
        'severity_choices': SecurityIncident.SEVERITY_CHOICES,
        'status_choices': SecurityIncident.STATUS_CHOICES,
        'filters': {'severity': severity or '', 'status': status or ''},
    })


@login_required
@require_perm('security_alerts_view')
def incident_detail(request, pk):
    incident = get_object_or_404(
        _by_customer(SecurityIncident.objects.all(), request.user).select_related(
            'organization', 'client_org', 'assigned_to', 'created_by',
        ),
        pk=pk,
    )
    from .related import related_devices
    from .models import find_matching_playbook
    events = incident.events.select_related('actor', 'alert').order_by('occurred_at', 'pk')
    alerts = incident.alerts.select_related('connection', 'siem_endpoint').order_by('-seen_at')
    return render(request, 'security_alerts/incident_detail.html', {
        'incident': incident,
        'events': events,
        'alerts': alerts,
        'can_acknowledge': user_has_perm(request.user, 'security_alerts_acknowledge'),
        'related': related_devices(request, incident),
        'suggested_playbook': find_matching_playbook(incident) if incident.is_open else None,
        **_endpoint_actions(request.user, incident),
    })


def _playbook_run_summary(playbook, results):
    """A tag counts as done (it is a label); an isolation request is only
    waiting for its own approval, so it is named apart."""
    statuses = [status for _, status, _ in results]
    done = sum(1 for st in statuses if st in ('ok', 'tagged'))
    text = (f'Playbook "{playbook.name}" ran: {done} of {len(results)} step(s) completed. '
            f'See the timeline for each step.')
    waiting = statuses.count('requested')
    if waiting:
        text += f' {waiting} isolation request(s) await approval below; nothing is isolated yet.'
    return text


def _may_act(user, incident, perm):
    return _by_customer(SecurityIncident.objects.filter(pk=incident.pk), user, perm).exists()


def _endpoint_actions(user, incident):
    """86.2: isolation requests with their true state, and the assets that
    only carry the quarantine tag (a label, shown apart)."""
    from .isolation import find_target
    requests_ = list(incident.isolation_requests.select_related(
        'connection', 'requested_by', 'decided_by').order_by('-requested_at', '-pk')[:50])
    tagged = []
    if incident.asset_hint:
        from django.db.models import Q

        from assets.models import Asset
        tagged = list(Asset.objects.filter(
            Q(name__iexact=incident.asset_hint) | Q(hostname__iexact=incident.asset_hint),
            organization=incident.organization, tags__slug='security-quarantine').only('id', 'name')[:5])
    conn, _device, _name, why = find_target(incident)
    return {
        'isolation_requests': requests_,
        'quarantine_tagged_assets': tagged,
        'isolation_target': conn,
        'isolation_unavailable_reason': why,
        'can_request_isolation': incident.is_open and _may_act(user, incident, 'security_alerts_acknowledge'),
        'can_approve_isolation': _may_act(user, incident, 'security_alerts_manage_connections'),
    }


@login_required
@require_perm('security_alerts_acknowledge')
@require_POST
def incident_request_isolation(request, pk):
    """86.2: record a request to isolate (or release) the incident's
    endpoint. Nothing is sent until it is approved."""
    from .isolation import create_request
    incident = get_object_or_404(
        _by_customer(SecurityIncident.objects.all(), request.user, 'security_alerts_acknowledge'), pk=pk)
    action = request.POST.get('action') or 'isolate'
    if action not in ('isolate', 'release'):
        messages.error(request, 'Unknown endpoint action.')
    elif not incident.is_open:
        messages.error(request, 'Endpoint actions can only be requested on open incidents.')
    else:
        req, created = create_request(incident, action=action, user=request.user, via='manual',
                                      reason=(request.POST.get('reason') or '').strip())
        if req.state == 'unavailable':
            messages.warning(request, f'Not available, nothing was sent: {req.detail}')
        elif created:
            messages.success(request, 'Request recorded; it waits for approval. Nothing has been sent.')
        else:
            messages.info(request, 'A request for this device is already open.')
    return redirect('security_alerts:incident_detail', pk=incident.pk)


@login_required
@require_perm('security_alerts_manage_connections')
@require_POST
def isolation_decide(request, pk):
    """86.2: approve (and send) or reject an isolation request. Needs
    security_alerts_manage_connections in the incident's own customer."""
    from .isolation import NotAllowed, approve, reject
    from .models import EndpointIsolationRequest
    req = get_object_or_404(
        _by_customer(EndpointIsolationRequest.objects.select_related('incident', 'connection'), request.user,
                     'security_alerts_manage_connections'), pk=pk)
    decision = request.POST.get('decision')
    try:
        if decision == 'approve':
            req = approve(req, request.user)
            level = messages.success if req.state in ('acknowledged', 'sent') else messages.warning
            level(request, f'Approved. Request state: {req.get_state_display()}.')
        elif decision == 'reject':
            reject(req, request.user, (request.POST.get('note') or '').strip())
            messages.info(request, 'Request rejected; nothing was sent.')
        else:
            messages.error(request, 'Unknown decision.')
    except NotAllowed as exc:
        messages.error(request, str(exc))
    return redirect('security_alerts:incident_detail', pk=req.incident_id)


@login_required
@require_perm('security_alerts_acknowledge')
@require_POST
def isolation_refresh(request, pk):
    """86.2: read the device state back from the vendor now."""
    from .isolation import refresh
    from .models import EndpointIsolationRequest
    req = get_object_or_404(
        _by_customer(EndpointIsolationRequest.objects.select_related('incident', 'connection'), request.user,
                     'security_alerts_acknowledge'), pk=pk)
    req = refresh(req, request.user)
    messages.info(request, f'Request state: {req.get_state_display()}.')
    return redirect('security_alerts:incident_detail', pk=req.incident_id)


@login_required
@require_perm('security_alerts_acknowledge')
@require_POST
def incident_decide(request, pk):
    """Status transitions + add note. POST decision=acknowledge|investigate|contain|resolve|close|note."""
    incident = get_object_or_404(
        _by_customer(SecurityIncident.objects.all(), request.user, 'security_alerts_acknowledge'), pk=pk,
    )
    decision = (request.POST.get('decision') or '').lower()
    note = (request.POST.get('note') or '').strip()
    now = timezone.now()
    transitions = {
        'acknowledge': ('investigating', 'acknowledged_at', 'acknowledged'),
        'investigate': ('investigating', None, 'status_change'),
        'contain': ('contained', 'contained_at', 'contained'),
        'resolve': ('resolved', 'resolved_at', 'resolved'),
        'close': ('closed', 'closed_at', 'closed'),
    }
    if decision == 'note':
        if note:
            incident.add_event(kind='note', message=note, user=request.user)
            messages.success(request, 'Note added.')
        else:
            messages.error(request, 'Note may not be empty.')
    elif decision in transitions and not incident.is_open:
        messages.info(request, f'This incident is already {incident.get_status_display().lower()}.')
    elif decision in transitions:
        new_status, ts_field, evt_kind = transitions[decision]
        incident.status = new_status
        update_fields = ['status']
        if ts_field:
            setattr(incident, ts_field, now)
            update_fields.append(ts_field)
        incident.save(update_fields=update_fields)
        incident.add_event(
            kind=evt_kind,
            message=note or f'Status → {new_status}',
            user=request.user,
        )
        messages.success(request, f'Incident moved to {new_status}.')
    else:
        messages.error(request, f'Unknown decision: {decision}')
    return redirect('security_alerts:incident_detail', pk=incident.pk)


@login_required
@require_perm('security_alerts_acknowledge')
@require_POST
def incident_run_playbook(request, pk):
    """SR-37 (51.20) — a technician approves and runs a remediation playbook
    on an incident. The playbook must be active, belong to the incident's
    tenant and match the incident; the approver is recorded on every
    timeline event of the run."""
    from .models import execute_playbook, playbook_matches

    incident = get_object_or_404(
        _by_customer(SecurityIncident.objects.all(), request.user, 'security_alerts_acknowledge'), pk=pk,
    )
    try:
        playbook_pk = int(request.POST.get('playbook') or 0)
    except (TypeError, ValueError):
        playbook_pk = 0
    playbook = RemediationPlaybook.objects.filter(
        pk=playbook_pk, organization=incident.organization,
    ).first()
    if playbook is None or not playbook_matches(playbook, incident):
        messages.error(request, 'That playbook does not apply to this incident.')
    elif not incident.is_open:
        messages.error(request, 'Playbooks can only run on open incidents.')
    else:
        results = execute_playbook(playbook, incident, approved_by=request.user)
        messages.success(request, _playbook_run_summary(playbook, results))
    return redirect('security_alerts:incident_detail', pk=incident.pk)


# ---------------------------------------------------------------------------
# Phase 23 v3.17.356 — Remediation playbooks
# ---------------------------------------------------------------------------

@login_required
@require_perm('security_alerts_acknowledge')
@require_POST
def incident_ai_summarize(request, pk):
    """Phase 23 v3.17.362 — **OPTIONAL AI** incident summarization.

    Gated by `SystemSetting.psa_ai_enabled`. When disabled, returns a
    flash-error and redirects to the incident detail page. When
    enabled, calls the pluggable summarizer and stores the summary as a
    timeline note.
    """
    from .ai_summarizer import summarize_incident

    incident = get_object_or_404(
        _by_customer(SecurityIncident.objects.all(), request.user, 'security_alerts_acknowledge'), pk=pk,
    )
    result = summarize_incident(incident, requested_by=request.user)
    if not result['enabled']:
        messages.error(request, result['reason'])
    elif not result['ok']:
        messages.error(request, f'AI summarization failed: {result["reason"]}')
    else:
        messages.success(request, 'AI summary added to incident timeline.')
    return redirect('security_alerts:incident_detail', pk=incident.pk)


@login_required
@require_perm('security_alerts_view')
def threat_overview(request):
    """Phase 23 v3.17.359 — Threat visibility dashboard.

    Single-pane view for an MSP analyst: open alerts by severity, open
    incidents by severity, top exposed orgs (cached score), in-flight
    playbook activity in the last 24h, and a 7-day-vs-prior-7-day
    week-over-week alert-volume trend.
    """
    from datetime import timedelta
    from .models import RemediationPlaybook
    from core.models import Organization

    orgs = _user_orgs(request.user)

    # Open alert counts per severity.
    open_alert_counts = {
        sev: _by_customer(SecurityAlert.objects.all(), request.user).filter(
            status__in=['new', 'acknowledged'],
            severity=sev,
        ).count()
        for sev, _ in SecurityAlert.SEVERITY_CHOICES
    }

    # Open incident counts per severity + total.
    open_incidents_qs = _by_customer(SecurityIncident.objects.all(), request.user).filter(
        status__in=['open', 'investigating', 'contained'],
    )
    open_incident_counts = {
        sev: open_incidents_qs.filter(severity=sev).count()
        for sev, _ in SecurityAlert.SEVERITY_CHOICES
    }
    total_open_incidents = open_incidents_qs.count()

    # Top exposed orgs (cached score).
    top_exposed = Organization.objects.filter(
        pk__in=orgs.values_list('pk', flat=True),
        is_active=True,
    ).order_by('-exposure_score')[:10]

    # In-flight playbook activity (timeline events of kind playbook_action
    # in the last 24h).
    cutoff = timezone.now() - timedelta(hours=24)
    recent_playbook_events = SecurityIncidentEvent.objects.filter(
        kind='playbook_action',
        occurred_at__gte=cutoff,
        incident__in=_by_customer(SecurityIncident.objects.all(), request.user),
    ).select_related('incident').order_by('-occurred_at')[:20]

    # Configured playbooks count.
    playbook_count = RemediationPlaybook.objects.filter(
        organization__in=orgs, is_active=True,
    ).count()

    # Week-over-week trend.
    now = timezone.now()
    week_a_start = now - timedelta(days=7)
    week_b_start = now - timedelta(days=14)
    week_a_count = _by_customer(SecurityAlert.objects.all(), request.user).filter(
        seen_at__gte=week_a_start,
    ).count()
    week_b_count = _by_customer(SecurityAlert.objects.all(), request.user).filter(
        seen_at__gte=week_b_start, seen_at__lt=week_a_start,
    ).count()
    if week_b_count > 0:
        wow_pct = round(((week_a_count - week_b_count) / week_b_count) * 100, 1)
    elif week_a_count > 0:
        wow_pct = 100.0
    else:
        wow_pct = 0.0

    return render(request, 'security_alerts/threat_overview.html', {
        'open_alert_counts': open_alert_counts,
        'open_incident_counts': open_incident_counts,
        'total_open_incidents': total_open_incidents,
        'top_exposed': top_exposed,
        'recent_playbook_events': recent_playbook_events,
        'playbook_count': playbook_count,
        'week_a_count': week_a_count,
        'week_b_count': week_b_count,
        'wow_pct': wow_pct,
    })


@login_required
@require_perm('security_alerts_view')
def security_overview(request):
    """v3.17.681 — operational Security Overview: read-only counts from the
    alert, incident, RMM alert, monitoring and MTTA pages, each behind that
    page's own check (security_alerts/overview.py). No actions, no scores."""
    from .overview import build_overview
    return render(request, 'security_alerts/overview.html', build_overview(request))


@login_required
@require_perm('security_alerts_view')
def playbook_list(request):
    orgs = _user_orgs(request.user)
    playbooks = RemediationPlaybook.objects.filter(
        organization__in=orgs,
    ).select_related('match_client_org').prefetch_related('steps')
    return render(request, 'security_alerts/playbook_list.html', {
        'playbooks': playbooks,
        'can_manage': user_has_perm(request.user, 'security_alerts_create_rules'),
    })


# ---------------------------------------------------------------------------
# Phase 9.4 — weekly digest subscriptions
# ---------------------------------------------------------------------------

@login_required
@require_perm('security_alerts_view')
def digest_subscriptions(request):
    """Staff: who at a customer gets the weekly security alert digest, and a
    preview of what it would say. Changes need security_alerts_manage_connections."""
    from django.core.exceptions import PermissionDenied
    from django.core.validators import validate_email
    from django.core.exceptions import ValidationError
    from audit.models import AuditLog
    from assets.models import Contact
    from accounts.permission_utils import has_perm_for_org
    from .digest import digest_rows, render_digest
    from .models import SecurityDigestSubscription

    orgs = _user_orgs(request.user).filter(is_active=True).order_by('name')
    org = None
    raw = request.POST.get('org') or request.GET.get('org')
    if raw and str(raw).isdigit():
        org = orgs.filter(pk=int(raw)).first()
    if org is None:
        from core.middleware import get_request_organization
        current = get_request_organization(request)
        if current is not None:
            org = orgs.filter(pk=current.pk).first()

    if request.method == 'POST':
        if org is None:
            raise Http404
        if not has_perm_for_org(request.user, org.pk, 'security_alerts_manage_connections'):
            raise PermissionDenied
        action = request.POST.get('action') or ''
        back = redirect(f'{reverse("security_alerts:digest_subscriptions")}?org={org.pk}')
        if action == 'add':
            email = (request.POST.get('email') or '').strip().lower()
            contact = None
            cid = request.POST.get('contact')
            if cid and str(cid).isdigit():
                contact = Contact.objects.filter(pk=int(cid), organization=org).first()
                if contact and not email:
                    email = (contact.email or '').strip().lower()
            try:
                validate_email(email)
            except ValidationError:
                messages.error(request, 'Enter a valid e-mail address (or pick a contact that has one).')
                return back
            sub, _ = SecurityDigestSubscription.objects.get_or_create(organization=org, email=email)
            if contact and not sub.contact_id:
                sub.contact = contact
            sub.set_subscribed(True, via='staff', by=request.user)
            messages.success(request, f'{email} will receive the weekly digest for {org.name}.')
        elif action in ('all_clear_on', 'all_clear_off'):
            from .models import SecurityDigestCustomerSetting
            setting, _ = SecurityDigestCustomerSetting.objects.get_or_create(organization=org)
            setting.send_all_clear = action == 'all_clear_on'
            setting.updated_by = request.user
            setting.save()
            email = '(all-clear e-mails)'
            messages.success(
                request,
                f'Weekly all-clear e-mails {"on" if setting.send_all_clear else "off"} for {org.name}.')
        elif action in ('on', 'off'):
            sub = get_object_or_404(SecurityDigestSubscription, pk=request.POST.get('sub'), organization=org)
            sub.set_subscribed(action == 'on', via='staff', by=request.user)
            email = sub.email
            messages.success(request, f'Digest {"on" if action == "on" else "off"} for {email}.')
        else:
            messages.error(request, 'Unknown action.')
            return back
        AuditLog.log(
            user=request.user, action='update', organization=org,
            object_type='security_alerts.SecurityDigestSubscription', object_repr=email,
            description=f'Security digest {action} for {email} ({org.name})',
            path=request.path, extra_data={'event': 'security_digest_subscription', 'action': action},
        )
        return back

    subs, rows, preview, contacts = [], [], None, []
    all_clear = False
    if org is not None:
        from .models import SecurityDigestCustomerSetting
        all_clear = SecurityDigestCustomerSetting.all_clear_enabled(org)
        subs = list(SecurityDigestSubscription.objects.filter(organization=org).select_related('user', 'contact'))
        rows = digest_rows(org)
        if rows:
            from core.models import SystemSetting
            from core.mailer import brand_name
            preview = render_digest(org, rows, brand=brand_name(SystemSetting.get_settings()),
                                    unsubscribe='(each contact\'s personal unsubscribe link)')
        elif all_clear:
            from core.models import SystemSetting
            from core.mailer import brand_name
            from .digest import render_all_clear
            preview = render_all_clear(org, brand=brand_name(SystemSetting.get_settings()),
                                       unsubscribe='(each contact\'s personal unsubscribe link)')
        have = {s.email for s in subs}
        contacts = [c for c in Contact.objects.filter(organization=org).exclude(email='')
                    if c.email.lower() not in have]
    return render(request, 'security_alerts/digest_subscriptions.html', {
        'orgs': orgs, 'org': org, 'subs': subs, 'rows': rows, 'preview': preview, 'contacts': contacts,
        'all_clear': all_clear,
        'can_manage': bool(org) and has_perm_for_org(request.user, org.pk, 'security_alerts_manage_connections'),
    })


@csrf_exempt
@throttled('security.digest_unsubscribe', '30/m', token_rate='20/h')
def digest_unsubscribe(request, token):
    """Public, signed unsubscribe. GET shows a confirmation button (mail
    scanners fetch links); POST unsubscribes, including the RFC 8058
    one-click POST mail clients send. The signed token is the authority, so
    no login and no CSRF token are needed for this one action."""
    from audit.models import AuditLog
    from .digest import subscription_for_token
    sub = subscription_for_token(token)
    if sub is None:
        return render(request, 'security_alerts/digest_unsubscribe.html', {'invalid': True}, status=404)
    done = False
    if request.method == 'POST':
        if sub.is_subscribed:
            sub.set_subscribed(False, via='unsubscribe_link')
            AuditLog.log(
                user=None, action='update', organization=sub.organization,
                object_type='security_alerts.SecurityDigestSubscription', object_id=sub.pk,
                object_repr=sub.email, description=f'{sub.email} unsubscribed from the security digest by link',
                path=request.path, extra_data={'event': 'security_digest_unsubscribe'},
            )
        done = True
    return render(request, 'security_alerts/digest_unsubscribe.html', {'sub': sub, 'done': done})
