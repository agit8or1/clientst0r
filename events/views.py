"""Shared event layer pages: the event list, one event with its links, and
ingestion health. Staff only (the /security/ prefix) and scoped to the
customers where the user holds events_view (accounts 0064)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_POST

from accounts.permission_utils import has_perm_for_org, orgs_with_perm, require_perm, user_has_perm

from . import models as M
from . import projection, switches
from .queue import QUEUE_CAP

VIEW_PERM = 'events_view'
ACT_PERM = 'events_link'
ADMIN_PERM = 'events_manage_ingestion'


def scoped_events(user):
    """Events of the customers this user may see. MSP-wide events (no
    customer) only for users who see every customer."""
    allowed = orgs_with_perm(user, VIEW_PERM)
    qs = M.OperationalEvent.objects.all()
    # Events projected from RMM alerts carry the device name and alert text:
    # they follow the RMM data rule as well (integrations.rmm_visibility),
    # so the event list never shows what the RMM alert list would hide.
    from integrations.rmm_visibility import ACTION_VIEW_ALERTS, rmm_scope
    scope = rmm_scope(user, ACTION_VIEW_ALERTS)
    if not scope.is_global:
        qs = qs.filter(~Q(source=M.SOURCE_RMM) | scope.org_q('organization'))
    if allowed is None:
        return qs
    return qs.filter(organization_id__in=allowed)


def _may_act(user, event):
    if event.organization_id is None:
        return orgs_with_perm(user, ACT_PERM) is None
    return has_perm_for_org(user, event.organization, ACT_PERM)


@login_required
@require_perm(VIEW_PERM)
def event_list(request):
    qs = scoped_events(request.user).select_related('organization')
    f = {k: request.GET.get(k, '') for k in ('source', 'severity', 'status', 'customer', 'q', 'late')}
    if f['late'] == '1':
        qs = qs.filter(delivered_late=True)
    if f['source'] in dict(M.SOURCES):
        qs = qs.filter(source=f['source'])
    if f['severity'] in M.SEVERITY_RANK:
        qs = qs.filter(severity=f['severity'])
    if f['status'] == 'all':
        pass
    elif f['status'] in dict(M.STATUSES):
        qs = qs.filter(status=f['status'])
    else:
        f['status'] = ''
        qs = qs.filter(status__in=(M.STATUS_OPEN, M.STATUS_ACK))
    if f['customer'].isdigit():
        qs = qs.filter(organization_id=int(f['customer']))
    if f['q']:
        qs = qs.filter(Q(title__icontains=f['q']) | Q(asset_hint__icontains=f['q'])
                       | Q(vendor_event_id__icontains=f['q']))
    page = Paginator(qs.order_by('-last_seen_at'), 100).get_page(request.GET.get('page'))
    live = scoped_events(request.user).filter(status__in=(M.STATUS_OPEN, M.STATUS_ACK))
    counts = {r['source']: r['n'] for r in live.values('source').annotate(n=Count('pk'))}
    customers = (scoped_events(request.user).filter(organization__isnull=False)
                 .values_list('organization_id', 'organization__name').distinct().order_by('organization__name'))
    return render(request, 'events/event_list.html', {
        'page': page, 'filters': f, 'sources': [(k, v, counts.get(k, 0)) for k, v in M.SOURCES],
        'severities': M.SEVERITIES, 'statuses': M.STATUSES, 'customers': list(customers)[:500],
        'health_problems': M.SourceHealth.objects.filter(consecutive_failures__gt=0).count(),
    })


def source_url(event):
    try:
        if event.source == M.SOURCE_SECURITY:
            return reverse('security_alerts:alert_detail', args=[event.source_id])
        if event.source == M.SOURCE_MONITOR:
            return reverse('monitoring:website_monitor_detail', args=[event.source_id])
        if event.source == M.SOURCE_BACKUP:
            return reverse('backup_monitoring:alert_list')
        if event.source == M.SOURCE_MDM:
            return reverse('mdm:compliance')
        if event.source == M.SOURCE_RMM:
            return reverse('integrations:rmm_alerts')
        if event.source == M.SOURCE_CONNECT:
            from connect.models import ConnectIncident
            conn_id = ConnectIncident.objects.filter(pk=event.source_id).values_list('connection_id', flat=True).first()
            return reverse('connect:detail', args=[conn_id]) if conn_id else ''
    except NoReverseMatch:
        return ''
    return ''


@login_required
@require_perm(VIEW_PERM)
def event_detail(request, pk):
    event = get_object_or_404(scoped_events(request.user).select_related('organization', 'asset'), pk=pk)
    links = event.links.select_related('ticket', 'incident', 'created_by').order_by('created_at')
    return render(request, 'events/event_detail.html', {
        'event': event, 'links': links, 'source_url': source_url(event), 'can_act': _may_act(request.user, event),
        'related': (scoped_events(request.user).filter(correlation_group=event.correlation_group)
                    .exclude(pk=event.pk).order_by('-last_seen_at')[:20]
                    if event.correlation_group and switches.enabled(switches.CORRELATION) else []),
    })


@login_required
@require_POST
@require_perm(VIEW_PERM)
def event_link(request, pk):
    """Link a ticket or incident by hand. Both must belong to the event's
    customer; lifecycles stay separate."""
    from psa.models import Ticket
    from security_alerts.models import SecurityIncident
    event = get_object_or_404(scoped_events(request.user), pk=pk)
    if not _may_act(request.user, event):
        raise PermissionDenied('You may not change links for this customer.')
    number = (request.POST.get('ticket') or '').strip()
    incident_id = (request.POST.get('incident') or '').strip()
    link = None
    if number:
        tickets = Ticket.objects.filter(organization_id=event.organization_id) if event.organization_id else Ticket.objects.all()
        ticket = tickets.filter(ticket_number__iexact=number).first()
        if ticket is None:
            messages.error(request, f'No ticket {number} for this customer.')
            return redirect('events:detail', pk=pk)
        link = M.EventLink(event=event, ticket=ticket)
    elif incident_id.isdigit():
        incidents = SecurityIncident.objects.all()
        if event.organization_id:
            incidents = incidents.filter(Q(client_org_id=event.organization_id)
                                         | Q(client_org__isnull=True, organization_id=event.organization_id))
        incident = incidents.filter(pk=int(incident_id)).first()
        if incident is None:
            messages.error(request, f'No incident #{incident_id} for this customer.')
            return redirect('events:detail', pk=pk)
        link = M.EventLink(event=event, incident=incident)
    else:
        messages.error(request, 'Enter a ticket number or an incident number.')
        return redirect('events:detail', pk=pk)
    if event.links.filter(ticket_id=link.ticket_id, incident_id=link.incident_id).exists():
        messages.info(request, 'Already linked.')
        return redirect('events:detail', pk=pk)
    link.origin, link.created_by = M.EventLink.ORIGIN_MANUAL, request.user
    link.save()
    _audit(request, event, f'Linked {"ticket " + number if number else "incident #" + incident_id}')
    messages.success(request, 'Linked.')
    return redirect('events:detail', pk=pk)


@login_required
@require_POST
@require_perm(VIEW_PERM)
def event_unlink(request, pk, link_pk):
    event = get_object_or_404(scoped_events(request.user), pk=pk)
    if not _may_act(request.user, event):
        raise PermissionDenied('You may not change links for this customer.')
    link = get_object_or_404(event.links, pk=link_pk, origin=M.EventLink.ORIGIN_MANUAL)
    link.delete()
    _audit(request, event, 'Removed a link')
    messages.success(request, 'Link removed. Links recorded by the source follow the source.')
    return redirect('events:detail', pk=pk)


@login_required
@require_perm(VIEW_PERM)
def ingestion_health(request):
    settings = M.EventSettings.get()
    can_admin = user_has_perm(request.user, ADMIN_PERM) and orgs_with_perm(request.user, ADMIN_PERM) is None
    if request.method == 'POST':
        if not can_admin:
            raise PermissionDenied('Changing event ingestion needs the connection management permission.')
        action = request.POST.get('action')
        if action == 'retry':
            n = projection.retry_dead_letters()
            messages.success(request, f'{n} failed item(s) queued again.')
            _audit(request, None, f'Retried {n} failed event projections')
        elif action == 'customer_retention':
            return _customer_retention(request)
        elif action == 'coverage':
            return _coverage_settings(request, settings)
        elif action == 'modules':
            return _module_settings(request, settings)
        elif action == 'settings':
            try:
                values = {k: int(request.POST.get(k) or 0)
                          for k in ('retention_days', 'raw_retention_days', 'max_events')}
            except ValueError:
                messages.error(request, 'Retention and quota must be whole numbers.')
                return redirect('events:health')
            if values['retention_days'] and values['retention_days'] < 7:
                messages.error(request, 'Keep closed events for at least 7 days (0 keeps them forever).')
                return redirect('events:health')
            per_source = {}
            for key, _label in M.SOURCES:
                raw = (request.POST.get(f'retention_{key}') or '').strip()
                if raw == '':
                    continue
                if not raw.isdigit() or (0 < int(raw) < 7):
                    messages.error(request, 'Per-source retention must be blank, 0 or at least 7 days.')
                    return redirect('events:health')
                per_source[key] = int(raw)
            settings.ingestion_enabled = request.POST.get('ingestion_enabled') == '1'
            for k, v in values.items():
                setattr(settings, k, v)
            settings.source_retention_days = per_source
            settings.save()
            values['source_retention_days'] = per_source
            _audit(request, None, 'Changed event ingestion settings', extra={
                'ingestion_enabled': settings.ingestion_enabled, **values})
            messages.success(request, 'Saved.')
        return redirect('events:health')
    health = {h.source: h for h in M.SourceHealth.objects.all()}
    queue = M.ProjectionQueueItem.objects
    per_source = settings.source_retention_days or {}
    rows = [(key, label, health.get(key), per_source.get(key, '')) for key, label in M.SOURCES]
    return render(request, 'events/ingestion_health.html', {
        'rows': rows, 'settings': settings, 'can_admin': can_admin,
        'customer_retention': M.CustomerRetention.objects.select_related('organization')
                                .order_by('organization__name'),
        'customers': _retention_customers(request.user) if can_admin else [],
        'queued': queue.filter(dead=False).count(), 'dead': queue.filter(dead=True).order_by('-queued_at')[:50],
        'dead_count': queue.filter(dead=True).count(), 'event_count': M.OperationalEvent.objects.count(),
        'live_count': M.OperationalEvent.objects.filter(status__in=(M.STATUS_OPEN, M.STATUS_ACK)).count(),
        'queue_cap': QUEUE_CAP,
        'ingest_rates': _scoped_ingest_rates(request.user),
    })


def _scoped_ingest_rates(user):
    """Webhook connection counters, limited to the viewer's customers."""
    rows = M.IngestRate.objects.select_related('organization')
    orgs = orgs_with_perm(user, VIEW_PERM)
    if orgs is not None:
        rows = rows.filter(organization_id__in=orgs)
    return rows[:50]


def _module_settings(request, settings):
    """Module switches (82.6) and the push-connector rate limit (82.3).
    Install-wide; audited with the old and new values."""
    raw = (request.POST.get('push_rate_limit_per_minute') or '0').strip()
    if not raw.isdigit() or int(raw) > 100000:
        messages.error(request, 'The webhook rate limit must be a whole number from 0 to 100000.')
        return redirect('events:health')
    fields = switches.SWITCHES + ('push_rate_limit_per_minute',)
    before = {k: getattr(settings, k) for k in fields}
    for name in switches.SWITCHES:
        setattr(settings, name, request.POST.get(name) == '1')
    settings.push_rate_limit_per_minute = int(raw)
    settings.save()
    after = {k: getattr(settings, k) for k in fields}
    if after != before:
        _audit(request, None, 'Changed security module switches', extra={'before': before, 'after': after})
    messages.success(request, 'Saved.')
    return redirect('events:health')


def _coverage_settings(request, settings):
    """Backfill and coverage-gap notification settings (82.17, 82.19).
    Install-wide; audited with the old and new values."""
    try:
        lookback = int(request.POST.get('backfill_max_lookback_hours') or 0)
        gap_minutes = int(request.POST.get('coverage_gap_notify_minutes') or 0)
    except ValueError:
        messages.error(request, 'Lookback and threshold must be whole numbers.')
        return redirect('events:health')
    if not 1 <= lookback <= 24 * 90:
        messages.error(request, 'The backfill lookback must be between 1 hour and 90 days (2160 hours).')
        return redirect('events:health')
    if gap_minutes and gap_minutes < 5:
        messages.error(request, 'Notify after at least 5 minutes (0 switches the notification off).')
        return redirect('events:health')
    fields = ('backfill_enabled', 'backfill_max_lookback_hours', 'coverage_gap_notify_minutes',
              'coverage_recovery_notify')
    before = {k: getattr(settings, k) for k in fields}
    settings.backfill_enabled = request.POST.get('backfill_enabled') == '1'
    settings.backfill_max_lookback_hours = lookback
    settings.coverage_gap_notify_minutes = gap_minutes
    settings.coverage_recovery_notify = request.POST.get('coverage_recovery_notify') == '1'
    settings.save()
    after = {k: getattr(settings, k) for k in fields}
    _audit(request, None, 'Changed monitoring coverage settings', extra={'before': before, 'after': after})
    messages.success(request, 'Saved.')
    return redirect('events:health')


def _retention_customers(user):
    from core.models import Organization
    return Organization.objects.filter(is_active=True).order_by('name').values_list('pk', 'name')[:1000]


def _customer_retention(request):
    from core.models import Organization
    org_id = request.POST.get('organization')
    raw = (request.POST.get('days') or '').strip()
    org = Organization.objects.filter(pk=org_id).first() if (org_id or '').isdigit() else None
    if org is None:
        messages.error(request, 'Choose a customer.')
        return redirect('events:health')
    if raw == '':
        M.CustomerRetention.objects.filter(organization=org).delete()
        _audit(request, None, f'Removed event retention override for {org.name}')
        messages.success(request, f'{org.name} follows the source and default retention again.')
        return redirect('events:health')
    if not raw.isdigit() or 0 < int(raw) < 7:
        messages.error(request, 'Retention must be 0 (keep) or at least 7 days.')
        return redirect('events:health')
    M.CustomerRetention.objects.update_or_create(organization=org, defaults={'retention_days': int(raw)})
    _audit(request, None, f'Event retention for {org.name}: {raw} days', extra={'organization': org.pk,
                                                                               'retention_days': int(raw)})
    messages.success(request, f'Saved retention for {org.name}.')
    return redirect('events:health')


def _audit(request, event, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=event.organization if event else None,
                 object_type='OperationalEvent' if event else 'EventSettings',
                 object_id=event.pk if event else 1, object_repr=(str(event) if event else 'Event ingestion')[:200],
                 description=description, extra_data=extra or {})


# --- monitoring reliability (82.9) -----------------------------------------------------------

def _scoped_source_health(user, customer=None):
    """(records, org_names, all_scope). Only customers where the user holds
    events_view; MSP-wide sources (the event pipeline, sources with no
    customer) only for users who see every customer."""
    from core.models import Organization
    from . import source_health_store as store
    allowed = orgs_with_perm(user, VIEW_PERM)
    all_scope = allowed is None
    org_ids = None if all_scope else set(allowed)
    if customer is not None:
        if not all_scope and customer not in org_ids:
            raise PermissionDenied('You cannot view this customer.')
        org_ids = {customer}
    records = store.gather(org_ids, include_msp_wide=all_scope and customer is None)
    if not all_scope or customer is not None:
        # Never show another customer's id in a shared source's customer list.
        visible = org_ids
        for r in records:
            r['customers'] = r['customers'] & visible
    ids = set().union(*[r['customers'] for r in records]) if records else set()
    names = dict(Organization.objects.filter(pk__in=ids).values_list('pk', 'name'))
    return records, names, all_scope


@login_required
@require_perm(VIEW_PERM)
def source_health(request):
    from . import source_health as sh
    from . import source_health_store as store
    raw = request.GET.get('customer', '')
    customer = int(raw) if raw.isdigit() else None
    records, names, all_scope = _scoped_source_health(request.user, customer)
    for r in records:
        r['display'] = sh.display(r)
        r['kind_label'] = store.KIND_LABELS.get(r['kind'], r['kind'])
        r['customer_names'] = sorted(names.get(o, '') for o in r['customers'])
    from datetime import timedelta
    from django.utils import timezone
    from . import coverage
    for r in records:
        r['coverage_display'] = coverage.coverage_display(r.get('coverage_state') or coverage.NOT_VERIFIED)
        w = r.get('coverage_window')
        r['window_display'] = coverage.coverage_display(w.state, recovered=w.recovered_count) if w else None
    rows = store.by_customer(records, names)
    msp_wide = [r for r in records if not r['customers']]
    overall = sh.summarize(records)
    # Coverage history (82.18): every gap of the visible sources in the
    # last 30 days, never overwritten by a later one.
    view = request.GET.get('coverage', '')
    view = view if view in ('gaps', 'delayed') else ''
    by_source = {r['source_id']: r for r in records if r.get('source_id')}
    now = timezone.now()
    windows = coverage.windows_for(by_source, since=now - timedelta(days=coverage.HISTORY_DAYS), limit=200)
    if view == 'delayed':
        windows = [w for w in windows if w.recovered_count]
    history = [{'w': w, 'd': coverage.coverage_display(w.state, recovered=w.recovered_count),
                'name': w.source_name or by_source.get(w.source_key, {}).get('name') or w.kind,
                'customers': by_source.get(w.source_key, {}).get('customer_names', [])} for w in windows]
    delayed = []
    if view == 'delayed':
        delayed = list(scoped_events(request.user).filter(delivered_late=True)
                       .select_related('organization').order_by('-first_seen_at')[:50])
    return render(request, 'events/source_health.html', {
        'customers': rows, 'msp_wide': msp_wide, 'overall': overall,
        'statement': sh.visibility_statement(overall), 'customer': customer,
        'customer_name': names.get(customer, '') if customer else '',
        'records': sorted(records, key=lambda r: (-r['display'].rank, r.get('name') or '')),
        'legend': [(k, v[0], v[1], v[2]) for k, v in sh.DISPLAY.items()],
        'coverage_legend': [coverage.coverage_display(k) for k in coverage.COVERAGE_VALUES],
        'history': history, 'delayed': delayed, 'view': view,
        'all_scope': all_scope, 'schema_version': sh.SCHEMA_VERSION,
    })


@login_required
@require_perm(VIEW_PERM)
def source_health_json(request):
    """Machine-readable source health, schema 1.0.0, tenant-scoped."""
    from django.http import JsonResponse
    from django.utils import timezone
    from . import source_health as sh
    raw = request.GET.get('customer', '')
    customer = int(raw) if raw.isdigit() else None
    records, _names, _all = _scoped_source_health(request.user, customer)
    out = []
    for r in records:
        tenants = sorted(r['customers']) or [None]
        for t in tenants:
            out.append(sh.to_contract(r, tenant_id=t, source_id=r['source_id'], source_type=r['kind']))
    by_tenant = {}
    for p in out:
        by_tenant.setdefault(p['tenant_id'], []).append(p)
    summaries = []
    for t, payloads in by_tenant.items():
        recs = [r for r in records if (t is None and not r['customers']) or (t is not None and int(t) in r['customers'])]
        s = sh.summarize(recs)
        summaries.append({'tenant_id': t, 'monitoring_verified': s['verified'], 'alert_status': s['alert_status'],
                          'sources': s['total'], 'unverified_sources': len(s['gaps']),
                          'visibility_statement': sh.visibility_statement(s)})
    return JsonResponse({'schema_version': sh.SCHEMA_VERSION, 'product_id': sh.PRODUCT_ID,
                         'generated_at': timezone.now().isoformat().replace('+00:00', 'Z'),
                         'tenants': summaries, 'sources': out})
