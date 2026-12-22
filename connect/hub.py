"""Clientst0r as the hub: per-organization view of connected applications.

Every value here comes from local records: customer links
(customer-directory/1), tenant grants (operational access), events the
connected applications delivered, Rem0te alert tickets (ticket-rmm-v1) and
the connection's own sync state. Nothing is fetched from another
application while a page renders. A value Clientst0r has no data for is
shown as not reported, never as healthy.
"""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone

from . import catalog

HUB_APPS = ('rem0te', 'opnmgr', 'st0r')
APP_NAMES = {'rem0te': 'Rem0te', 'opnmgr': 'OPNMGR', 'st0r': 'St0r'}
# Health of devices, firewalls and backups arrives as profile events
# (rem0te-clientst0r/1, opnmgr-clientst0r/1, st0r-clientst0r/1; connect/profiles.py)
# and is kept per subject in ProfileState. Four states are never merged:
# reported (current), stale (last observation older than STALE_AFTER),
# unavailable (every source connection is no longer active) and not reported.
HEALTH = (('device', 'rem0te', 'rem0te.device.health/1'), ('firewall', 'opnmgr', 'opnmgr.firewall.health/1'),
          ('backup', 'st0r', 'st0r.backup.health/1'))
STALE_AFTER = {'device': timedelta(hours=1), 'firewall': timedelta(hours=1), 'backup': timedelta(hours=36)}
ALERT_WINDOW = timedelta(days=30)


def app_key(conn) -> str:
    t = (conn.remote_app_type or '').lower()
    return t if t in HUB_APPS else 'other'


def _health(name, entries, now):
    """entries: [(state, observed_at, connection active)] for one organization."""
    if not entries:
        return {'state': 'not_reported', 'label': 'Not reported'}
    live = [e for e in entries if e[2]]
    if not live:
        return {'state': 'unavailable', 'label': 'Source disconnected: no current data'}
    counts = {}
    for st, _, _ in live:
        counts[st] = counts.get(st, 0) + 1
    seen = [e[1] for e in live if e[1]]
    at = max(seen) if seen else None
    summary = ', '.join(f'{n} {st}' for st, n in sorted(counts.items()))
    if at is None or now - at > STALE_AFTER[name]:
        when = f'{timezone.localtime(at):%Y-%m-%d %H:%M}' if at else 'unknown time'
        return {'state': 'stale', 'label': f'Stale (last observed {when}): {summary}', 'at': at}
    return {'state': 'reported', 'label': f'{summary} · observed {timezone.localtime(at):%Y-%m-%d %H:%M}',
            'at': at, 'counts': counts}


def organization_rows(org_ids=None, limit=500, within=None):
    """One row per organization that has at least one connected-application
    relationship (customer link or tenant grant), or the given ids. `within`
    (a set of organization ids, None = no restriction) limits the result to
    the customers the viewer may reach (core.tenancy.accessible_org_ids)."""
    from core.models import Organization
    from .models import Connection, CustomerLink, TenantGrant
    links = CustomerLink.objects.select_related('connection').exclude(connection__state=Connection.FAILED)
    grants = TenantGrant.objects.filter(active=True).select_related('connection') \
        .exclude(connection__state=Connection.FAILED)
    if org_ids is not None:
        links, grants = links.filter(organization_id__in=org_ids), grants.filter(organization_id__in=org_ids)
        ids = set(org_ids)
    elif within is not None:
        links, grants = links.filter(organization_id__in=within), grants.filter(organization_id__in=within)
        ids = set(links.values_list('organization_id', flat=True)) | set(grants.values_list('organization_id',
                                                                                             flat=True))
    else:
        ids = set(links.values_list('organization_id', flat=True)) | set(grants.values_list('organization_id',
                                                                                             flat=True))
    if within is not None:
        ids &= set(within)
    orgs = {o.pk: o for o in Organization.objects.filter(pk__in=ids).order_by('name')[:limit]}
    rows = {oid: {'org': org, 'apps': {}, 'connections': {}, 'last_sync': None, 'errors': [], 'conflicts': 0,
                  'alerts_30d': 0, 'open_alerts': 0, 'linked_tickets': 0, 'open_tickets': 0,
                  'health': {}} for oid, org in orgs.items()}
    _add_relationships(rows, links, grants)
    if not rows:
        return []
    _add_events_and_health(rows)
    _rem0te_tickets(rows)
    for r in rows.values():
        r['open_alerts'] += r.get('profile_incidents', 0)
        r['cells'] = [{'app': a, 'name': APP_NAMES[a], 'entries': r['apps'].get(a, [])} for a in HUB_APPS]
        r['other'] = r['apps'].get('other', [])
        r['health_list'] = [dict(r['health'][name], name=name) for name, _, _ in HEALTH]
    return list(rows.values())


def _slot(rows, oid, conn):
    r = rows.get(oid)
    if r is None:
        return None
    r['connections'][conn.pk] = conn
    return r['apps'].setdefault(app_key(conn), [])


def _add_relationships(rows, links, grants):
    for link in links:
        s = _slot(rows, link.organization_id, link.connection)
        if s is None:
            continue
        s.append({'remote_id': link.remote_id, 'label': link.last_label, 'kind': 'link',
                  'connection': link.connection, 'synced_at': link.last_synced_at, 'grant': False})
        r = rows[link.organization_id]
        r['last_sync'] = max(filter(None, [r['last_sync'], link.last_synced_at]))
    for g in grants:
        s = _slot(rows, g.organization_id, g.connection)
        if s is None:
            continue
        same = [e for e in s if e['connection'].pk == g.connection_id and e['remote_id'] == g.remote_tenant_id]
        if same:
            same[0]['grant'] = True
        else:
            s.append({'remote_id': g.remote_tenant_id, 'label': g.remote_tenant_label, 'kind': 'grant',
                      'connection': g.connection, 'synced_at': None, 'grant': True})


def _add_events_and_health(rows):
    from .models import Connection, InboundEvent, ProfileIncident, ProfileState
    since = timezone.now() - ALERT_WINDOW
    for oid, n in InboundEvent.objects.filter(tenant_grant__organization_id__in=rows.keys(),
                                              event_type='alert.raised', received_at__gte=since).order_by() \
            .values_list('tenant_grant__organization_id').annotate(n=Count('id')):
        rows[oid]['alerts_30d'] = n
    health, now = {}, timezone.now()
    schemas = {schema: name for name, _, schema in HEALTH}
    for oid, schema, state, at, cstate in ProfileState.objects.filter(
            organization_id__in=rows.keys(), schema__in=schemas).order_by() \
            .values_list('organization_id', 'schema', 'state', 'observed_at', 'connection__state'):
        health.setdefault(oid, {}).setdefault(schemas[schema], []).append((state, at, cstate == Connection.ACTIVE))
    for oid, n in ProfileIncident.objects.filter(organization_id__in=rows.keys()).exclude(status='resolved') \
            .order_by().values_list('organization_id').annotate(n=Count('id')):
        rows[oid]['profile_incidents'] = n
    for oid, r in rows.items():
        r['health'] = {name: _health(name, health.get(oid, {}).get(name, []), now) for name, _, _ in HEALTH}
        r['errors'] += _connection_errors(r['connections'].values())


def _connection_errors(conns) -> list:
    from .models import Connection
    out = []
    for conn in conns:
        label = catalog.app_type_label(conn.remote_app_type)
        if conn.directory_last_error:
            out.append(f'{label}: {conn.directory_last_error}')
        if conn.last_error and conn.state != Connection.ACTIVE:
            out.append(f'{label}: {conn.last_error}')
    return out


def _rem0te_tickets(rows):
    """Alerts and tickets from the existing Rem0te ticket integration
    (ticket-rmm-v1), which stays independent of Agit8or Connect."""
    try:
        from psa_ai.models import Rem0teAlertTicket
    except ImportError:      # pragma: no cover - the app is always installed
        return
    qs = Rem0teAlertTicket.objects.filter(organization_id__in=rows.keys()).order_by()
    for oid, open_alerts, linked, open_tickets in qs.values_list('organization_id').annotate(
            o=Count('id', filter=Q(resolved_at__isnull=True)), t=Count('ticket', filter=Q(ticket__isnull=False)),
            ot=Count('ticket', filter=Q(ticket__isnull=False, ticket__status__is_terminal=False))):
        r = rows[oid]
        r['open_alerts'] += open_alerts
        r['linked_tickets'] += linked
        r['open_tickets'] += open_tickets


def summary():
    """Counts for the overview header."""
    from .models import Connection, CustomerLink, DirectoryExportSelection
    conns = Connection.objects.filter(state=Connection.ACTIVE)
    by_app = {}
    for c in conns:
        by_app[app_key(c)] = by_app.get(app_key(c), 0) + 1
    return {'connections': by_app, 'links': CustomerLink.objects.count(),
            'offered': DirectoryExportSelection.objects.count(),
            'errors': conns.exclude(directory_last_error='').count()}
