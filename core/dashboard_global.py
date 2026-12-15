"""Global View widgets for the new dashboard (v3.17.681).

Global View is the dashboard with no customer selected. These widgets show
figures across every customer the signed-in MSP staff member reaches, and
only those:

    reach              core.tenancy.accessible_org_ids (the staff client
                       scope, or memberships), intersected with
    the page's flag    accounts.permission_utils.orgs_with_perm for the flag
                       the source page checks (tickets_view, monitoring_view,
                       integrations_view)

`None` from both means every customer (superusers and unrestricted staff);
Organization.objects.all() is never used otherwise. Every gate starts with
gate_global: signed in, MSP staff, and no customer selected, so none of
these appear for customer users or inside a customer.
"""
from __future__ import annotations

from django.db.models import Count, Q

# The bottom row's Clients panel lists the top five (owner request
# 2026-12-13: the dashboard fits one window); "View all" opens the list.
TOP_CLIENTS = 5
LIST_ROWS = 12


def _dw():
    from core import dashboard_widgets as dw
    return dw


# ---------------------------------------------------------------------------
# Reach
# ---------------------------------------------------------------------------

def reach(request):
    """Customer ids this request reaches (None = every customer); memoised."""
    def compute():
        from core.tenancy import accessible_org_ids
        return accessible_org_ids(request)
    return _dw()._memo(request, 'g_reach', compute)


def org_ids_for(request, perm):
    """Customers reached AND holding `perm` (None = every customer)."""
    def compute():
        from accounts.permission_utils import orgs_with_perm
        a, b = reach(request), orgs_with_perm(request.user, perm)
        if a is None:
            return None if b is None else set(b)
        return set(a) if b is None else set(a) & set(b)
    return _dw()._memo(request, ('g_perm', perm), compute)


def scoped(qs, request, perm, field='organization'):
    ids = org_ids_for(request, perm)
    qs = qs.filter(**{f'{field}__is_active': True})
    return qs if ids is None else qs.filter(**{f'{field}_id__in': ids})


def unrestricted(request):
    return reach(request) is None


# ---------------------------------------------------------------------------
# Gates
# ---------------------------------------------------------------------------

def gate_global(request):
    dw = _dw()
    return (request.user.is_authenticated and dw.current_org(request) is None
            and (request.user.is_superuser or dw.is_staff(request)))


def gate_g_tickets(request):
    # /psa/ (require_psa_enabled; tickets_view per customer).
    dw = _dw()
    return (gate_global(request) and dw.psa_on(request)
            and dw.path_ok(request, dw.url('psa:ticket_list') or '/psa/')
            and org_ids_for(request, 'tickets_view') != set())


def gate_g_monitoring(request):
    dw = _dw()
    return (gate_global(request)
            and dw.path_ok(request, dw.url('monitoring:website_monitor_list') or '/monitoring/')
            and org_ids_for(request, 'monitoring_view') != set())


def gate_g_rmm(request):
    dw = _dw()
    return (gate_global(request)
            and dw.path_ok(request, dw.url('integrations:rmm_alerts') or '/integrations/rmm/alerts/')
            and dw.rmm_configured(request)
            and not _rmm_scope_empty(request))


def _rmm_scope_empty(request):
    from integrations.rmm_visibility import rmm_scope
    return rmm_scope(request.user).empty


def gate_g_clients(request):
    return gate_global(request) and reach(request) != set()


def gate_g_system(request):
    return gate_global(request) and request.user.is_superuser


def gate_g_map(request):
    # locations.views.global_location_map_data returns every customer's
    # locations, so the map is offered only to users who reach every
    # customer, and only when the global map is switched on. Phase 152.6
    # restores the map as a widget ('map'); until the permission-scoped
    # map (locations.dashboard_map) is installed, Global View uses this
    # rule and endpoint, and the Active clients figure keeps its map button.
    if not (gate_global(request) and unrestricted(request)):
        return False
    from core.models import SystemSetting
    try:
        return bool(SystemSetting.get_settings().global_locations_map_enabled)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Builders (org is always None here)
# ---------------------------------------------------------------------------

def open_tickets(request):
    # The ticket list's own scope (psa.views._scoped_ticket_qs), so each
    # figure equals the rows of the list its tile opens (Batch 2: the old
    # reach-and-active-customer rule left out access-group customers and
    # counted fewer tickets than the list showed).
    def compute():
        from psa.my_work import open_q
        from psa.views import _scoped_ticket_qs
        return _scoped_ticket_qs(request).filter(open_q())
    return _dw()._memo(request, 'g_open_qs', compute)


def ticket_counts(request):
    def compute():
        dw = _dw()
        from psa.my_work import due_today_q, sla_bucket_qs
        now, _soon, _end = dw._sla_window()
        b = sla_bucket_qs('dash_due', now)
        return dw._with_deadline(open_tickets(request)).aggregate(
            open=Count('id'),
            unassigned=Count('id', filter=Q(assigned_to__isnull=True)),
            at_risk=Count('id', filter=b['at_risk']),
            breached=Count('id', filter=b['breached']),
            # Phase 152.5: the remaining figures from the same one query.
            critical=Count('id', filter=dw.urgent_q()),
            mine=Count('id', filter=Q(assigned_to=request.user)),
            due_today=Count('id', filter=due_today_q('dash_due', now)),
        )
    return _dw()._memo(request, 'g_ticket_counts', compute)


def _list(**params):
    from urllib.parse import urlencode
    return _dw().url('psa:ticket_list', query=urlencode(params))


def build_g_kpi_open(request, org):
    n = ticket_counts(request)['open']
    return _dw()._kpi(n, 'Open tickets', 'fa-ticket', _list(queue='open'),
                      tone='primary', sub='all clients')


def build_g_kpi_unassigned(request, org):
    n = ticket_counts(request)['unassigned']
    return _dw()._kpi(n, 'Unassigned', 'fa-user', _list(view='unassigned'), tone='warning')


def build_g_kpi_critical(request, org):
    dw = _dw()
    n = ticket_counts(request)['critical']
    return dw._kpi(n, 'Critical / high', 'fa-triangle-exclamation',
                   dw._critical_href(None, dw._memo(request, 'urgent_ids', dw.urgent_priority_ids)),
                   tone='danger')


def build_g_kpi_my_open(request, org):
    n = ticket_counts(request)['mine']
    return _dw()._kpi(n, 'Assigned to me', 'fa-user-check', _list(assigned='me', queue='open'),
                      tone='primary')


def build_g_kpi_due_today(request, org):
    n = ticket_counts(request)['due_today']
    return _dw()._kpi(n, 'Due today', 'fa-calendar-day', _list(due='today'),
                      tone='info' if n else 'secondary')


def gate_g_approvals(request):
    # My Work's approval queues (psa.views._my_work_approvals) for MSP staff
    # with PSA on; each queue applies its own approval rights.
    dw = _dw()
    return gate_global(request) and dw.psa_on(request) and dw.path_ok(request, dw.url('psa:my_work') or '/psa/')


def build_g_kpi_approvals(request, org):
    dw = _dw()
    queues = [q for q in dw._approval_queues(request) if q['count']]
    n = sum(q['count'] for q in queues)
    href = queues[0]['url'] if len(queues) == 1 else dw.url('psa:my_work') + '#mw-approvals'
    return dw._kpi(n, 'Pending approvals', 'fa-circle-check', href,
                   tone='warning' if n else 'secondary')


def build_g_kpi_sla_risk(request, org):
    n = ticket_counts(request)['at_risk']
    return _dw()._kpi(n, 'SLA at risk', 'fa-hourglass-half', _list(view='sla', sla='at_risk'),
                      tone='warning' if n else 'secondary')


def build_g_kpi_breached(request, org):
    n = ticket_counts(request)['breached']
    return _dw()._kpi(n, 'SLA breached', 'fa-clock', _list(view='sla', sla='breached'),
                      tone='danger')


def _rmm_alerts(request):
    # The one RMM rule (integrations.rmm_visibility: integrations_view or a
    # technician-access assignment, minus denies and containment, settled
    # customers only), applied before anything is counted.
    from integrations.models import RMMAlert
    from integrations.rmm_visibility import ACTION_VIEW_ALERTS, scope_device_rows
    within = reach(request)
    return scope_device_rows(RMMAlert.objects.filter(status='active', device__organization__is_active=True),
                             request.user, within=within, action=ACTION_VIEW_ALERTS)


def build_g_kpi_rmm(request, org):
    c = _rmm_alerts(request).aggregate(total=Count('id'),
                                       critical=Count('id', filter=Q(severity='critical')))
    sub = f"{c['critical']} critical" if c['critical'] else ''
    return _dw()._kpi(c['total'], 'Active RMM alerts', 'fa-triangle-exclamation',
                      _dw().url('integrations:rmm_alerts'),
                      tone='danger' if c['critical'] else 'secondary',
                      sub=sub, sub_tone='danger' if sub else '')


def _monitors(request):
    from monitoring.models import WebsiteMonitor
    return scoped(WebsiteMonitor.objects.all(), request, 'monitoring_view')


def build_g_kpi_monitors_down(request, org):
    c = _monitors(request).aggregate(total=Count('id'), down=Count('id', filter=Q(status='down')))
    return _dw()._kpi(c['down'], 'Monitors down', 'fa-heart-pulse',
                      _dw().url('monitoring:website_monitor_list'),
                      tone='danger' if c['down'] else 'success', sub=f"of {c['total']}")


def _clients(request):
    from core.models import Organization
    qs = Organization.objects.filter(is_active=True)
    ids = reach(request)
    return qs if ids is None else qs.filter(pk__in=ids)


def build_g_kpi_clients(request, org):
    dw = _dw()
    n = _clients(request).count()
    ctx = dw._kpi(n, 'Active clients', 'fa-building', dw.url('accounts:organization_list'),
                  tone='primary')
    # The client locations map, opened from this figure (the map panel's
    # rule: gate_g_map).
    if gate_g_map(request):
        ctx['map'] = map_config(request)
    return ctx


def build_g_top_clients(request, org):
    dw = _dw()
    from core.models import Organization
    rows = list(open_tickets(request).values('organization_id')
                .annotate(n=Count('id')).order_by('-n', 'organization_id')[:TOP_CLIENTS])
    names = dict(Organization.objects.filter(pk__in=[r['organization_id'] for r in rows])
                 .values_list('pk', 'name'))
    peak = max([r['n'] for r in rows] or [1])
    out = []
    for r in rows:
        pk = r['organization_id']
        out.append({'name': names.get(pk, '?'), 'count': r['n'],
                    'pct': round(100 * r['n'] / peak),
                    'url': dw.url('accounts:organization_detail', pk),
                    'tickets_url': dw.url('psa:ticket_list', query=f'client={pk}&queue=open')})
    return {'rows': out, 'more_url': dw.url('accounts:organization_list')}


def build_g_monitors_down(request, org):
    """Monitor health (the bottom row's centre panel): how many monitors are
    down, warning, healthy and without a result yet, and the affected ones by
    name. A monitor that has never been checked, or whose status is unknown,
    counts as "no data", never as healthy."""
    dw = _dw()
    qs = _monitors(request)
    nodata = Q(status='unknown') | Q(last_checked_at__isnull=True)
    c = qs.aggregate(total=Count('id'),
                     down=Count('id', filter=Q(status='down')),
                     warning=Count('id', filter=Q(status='warning')),
                     healthy=Count('id', filter=Q(status='active', last_checked_at__isnull=False)),
                     nodata=Count('id', filter=nodata & ~Q(status__in=('down', 'warning'))))
    rows = []
    if c['down'] or c['warning']:
        rows = list(qs.filter(status__in=('down', 'warning')).select_related('organization')
                    .order_by('status', 'organization__name', 'name')[:LIST_ROWS])
        # 'down' sorts before 'warning'.
    if not c['total']:
        state = 'none'
    elif c['down']:
        state = 'down'
    elif c['warning']:
        state = 'warning'
    elif c['nodata'] == c['total']:
        state = 'nodata'
    else:
        state = 'healthy'
    return {'rows': rows, 'counts': c, 'state': state,
            'more_url': dw.url('monitoring:website_monitor_list')}


def build_g_rmm_alerts(request, org):
    order = {'critical': 0, 'error': 1, 'warning': 2, 'info': 3}
    alerts = list(_rmm_alerts(request).select_related('device', 'device__organization')
                  .order_by('-triggered_at')[:40])
    alerts.sort(key=lambda a: (order.get(a.severity, 9), -a.triggered_at.timestamp()))
    return {'alerts': alerts[:LIST_ROWS], 'more_url': _dw().url('integrations:rmm_alerts'),
            'rmm_configured': bool(alerts) or _dw().rmm_configured(request)}


def map_config(request):
    """What the client locations map dialog needs (the all-clients map data
    endpoint re-checks access when it is fetched)."""
    dw = _dw()
    from core.models import SystemSetting
    s = SystemSetting.get_settings()
    return {
        'map_default_zoom': s.map_default_zoom,
        'map_dragging_enabled': s.map_dragging_enabled,
        'locations_url': dw.url('locations:global_location_map_data'),
        'more_url': dw.url('locations:location_list'),
    }
