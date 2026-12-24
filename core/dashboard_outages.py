"""152.40: Needs attention, outages without a ticket.

Before 152.40 an outage reached Needs attention only through a ticket (a
ticket that a site-outage incident is recorded on ranks as critical,
psa.attention.outage_q). An outage nobody has a ticket for yet was missing.
These rows are shown above the ticket rows:

    site outage     an open psa.routing AlertIncident (several devices at one
                    site offline together) whose ticket is missing or closed;
                    read where the viewer holds tickets_view (the incident is
                    the ticket pipeline's record)
    RMM critical    an active critical integrations.RMMAlert that no alert
                    record (psa.routing AlertTicketLink, same connection and
                    alert id) ties to an open ticket or to an open site
                    outage (that outage has its own row); read under the RMM
                    visibility rule (integrations.rmm_visibility, view alerts)
    website down    an enabled monitoring.WebsiteMonitor declared down
                    (alert_state, debounced by monitoring.down_notifications);
                    read where the viewer holds monitoring_view. Website
                    monitors have no ticket link, so a down monitor stays
                    here until it recovers (said on the row)

Nothing is matched by name or guessed. The rows are unowned, so they show in
the Team and All scopes, not in Mine. Each source is one count query and one
bounded row query, whatever the number of customers or alerts.
"""
from __future__ import annotations

from django.db.models import Exists, OuterRef, Q
from django.urls import NoReverseMatch, reverse
from urllib.parse import urlencode

ROW_LIMIT = 5
SCOPES = ('team', 'all')


def _url(name, *args, query=''):
    try:
        u = reverse(name, args=args)
    except NoReverseMatch:
        return ''
    return f'{u}?{query}' if query else u


def _dg():
    from core import dashboard_global as dg
    return dg


def _org_ids(request, org, perm):
    """None (every customer) / set of customer ids where `perm` holds, within
    reach; the selected customer only when one is selected."""
    from core.dashboard_widgets import org_perm
    if org is not None:
        return {org.pk} if org_perm(request, perm) else set()
    return _dg().org_ids_for(request, perm)


def _filter_orgs(qs, ids, field='organization'):
    qs = qs.filter(**{f'{field}__is_active': True})
    return qs if ids is None else qs.filter(**{f'{field}_id__in': sorted(ids)})


def _open_ticket_q(prefix):
    return Q(**{f'{prefix}isnull': False, f'{prefix}closed_at__isnull': True,
                f'{prefix}status__is_terminal': False})


def incidents_qs(request, org):
    try:
        from psa.routing.models import AlertIncident
    except Exception:  # noqa: BLE001 — routing is optional
        return None
    from core.dashboard_widgets import psa_on
    if not psa_on(request):
        return None
    ids = _org_ids(request, org, 'tickets_view')
    if ids is not None and not ids:
        return None
    qs = AlertIncident.objects.filter(status='open').exclude(_open_ticket_q('ticket__'))
    return _filter_orgs(qs, ids)


def rmm_qs(request, org):
    from integrations.models import RMMAlert
    from integrations.rmm_visibility import ACTION_VIEW_ALERTS, rmm_scope
    rs = rmm_scope(request.user, ACTION_VIEW_ALERTS)
    if rs.empty:
        return None
    if org is not None:
        from core.utils import descendant_org_ids
        within = descendant_org_ids(org)
    else:
        within = _dg().reach(request)
    qs = RMMAlert.objects.filter(rs.q('device__', within), status='active', severity='critical',
                                 device__organization__is_active=True)
    try:
        from psa.routing.models import AlertTicketLink
    except Exception:  # noqa: BLE001
        return qs
    tracked = AlertTicketLink.objects.filter(
        connection_id=OuterRef('connection_id'), external_id=OuterRef('external_id')).filter(
        _open_ticket_q('ticket__') | Q(incident__status='open'))
    return qs.filter(~Exists(tracked))


def monitors_qs(request, org):
    from monitoring.models import WebsiteMonitor
    ids = _org_ids(request, org, 'monitoring_view')
    if ids is not None and not ids:
        return None
    return _filter_orgs(WebsiteMonitor.objects.filter(is_enabled=True, alert_state='down'), ids)


def _row(kind, title, sub, url, right='', note=''):
    return {'kind': kind, 'title': title, 'sub': sub, 'url': url, 'right': right, 'note': note,
            'icon': {'incident': 'fa-tower-broadcast', 'rmm': 'fa-server',
                     'monitor': 'fa-globe'}[kind]}


def build(request, org, scope, now, limit=ROW_LIMIT):
    """{'total': n, 'rows': [...], 'errors': [...]}: outages without an open
    ticket for this viewer, most severe kind first, at most `limit` rows."""
    from core.dashboard_widgets import short_age
    out = {'total': 0, 'rows': [], 'errors': []}
    if scope not in SCOPES:
        return out
    create_ok = _org_ids(request, org, 'tickets_create')

    def new_ticket(org_id, subject):
        if create_ok is not None and org_id not in create_ok:
            return ''
        return _url('psa:ticket_create', query=urlencode({'client': org_id, 'subject': subject[:300]}))

    def incidents():
        qs = incidents_qs(request, org)
        if qs is None:
            return 0, []
        rows = []
        for i in (qs.select_related('organization').order_by('-opened_at', '-pk')[:limit]):
            name = i.site_name or 'a site'
            label = f'Dependency outage at {name}' if i.kind == 'dependency' else f'Site outage at {name}'
            sub = 'devices alerting along recorded dependencies' if i.kind == 'dependency' else 'devices offline together'
            rows.append(_row('incident', label,
                             f'{i.organization.name} · {i.member_count} {sub} · no open ticket',
                             new_ticket(i.organization_id, label),
                             right=short_age(i.opened_at, now)))
        return qs.count(), rows

    def rmm():
        qs = rmm_qs(request, org)
        if qs is None:
            return 0, []
        rows = []
        alerts_url = _url('integrations:rmm_alerts')
        for a in (qs.select_related('device', 'device__organization').order_by('-triggered_at', '-pk')[:limit]):
            dev = a.device
            rows.append(_row('rmm', (a.message or a.alert_type or 'Critical RMM alert')[:120],
                             ' · '.join(x for x in (dev.device_name if dev else '',
                                                    dev.organization.name if dev and dev.organization_id else '',
                                                    'critical RMM alert, no ticket') if x),
                             alerts_url, right=short_age(a.triggered_at, now)))
        return qs.count(), rows

    def monitors():
        qs = monitors_qs(request, org)
        if qs is None:
            return 0, []
        rows = []
        for m in qs.select_related('organization').order_by('name', 'pk')[:limit]:
            rows.append(_row('monitor', f'Website {m.name} is down',
                             f'{m.organization.name} · monitor down',
                             _url('monitoring:website_monitor_detail', m.pk),
                             right=short_age(m.last_checked_at, now) if m.last_checked_at else '',
                             note='Website monitors are not linked to tickets'))
        return qs.count(), rows

    import logging
    log = logging.getLogger('core.dashboard_outages')
    for key, fn in (('site outages', incidents), ('RMM alerts', rmm), ('website monitors', monitors)):
        try:
            n, rows = fn()
        except Exception:  # noqa: BLE001 — one broken source must not hide the rest
            log.exception('needs attention outages: %s failed', key)
            out['errors'].append(key)
            continue
        out['total'] += n
        out['rows'].extend(rows)
    out['rows'] = out['rows'][:limit]
    return out
