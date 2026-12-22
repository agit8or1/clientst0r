"""79.77: connected-application data on the customer page (Customer 360
overview) and in the customer health score.

Everything here is read from local records written by the MSP status
profiles (connect/profiles.py): ProfileState (latest state per subject) and
ProfileIncident. Nothing is fetched from another application while a page
renders or a score is computed.

Rules (the hub's, connect/hub.py, reused rather than repeated):

* four states are never merged: current, stale (older than
  hub.STALE_AFTER), source disconnected (the connection is no longer active)
  and not reported. Counts are taken per subject: a stale or disconnected
  subject is never counted with the current ones, and a section whose data is
  stale or disconnected is never shown as healthy;
* a St0r backup state "current" is backup status as reported by St0r, not a
  verified restore;
* links into the originating product are drawn only from a path the profile
  schema allows (``path`` members), re-checked against the schema's pattern
  and joined to the https origin of the connection's verified address; no
  absolute URL from an event is ever followed and no credentials are put in a
  link. Drill-down links (the hub page and the product) need
  view_app_connections.

The panel is left out altogether (no empty widget) while Connect is off, for
customer users, and for a customer with no profile data and no link or grant.
"""
from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import urlsplit

from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from . import hub, identity

DEVICE = 'rem0te.device.health/1'
BACKUP = 'st0r.backup.health/1'
FIREWALL = 'opnmgr.firewall.health/1'
VPN = 'opnmgr.vpn.status/1'
POSTURE = 'opnmgr.security.posture/1'
DRIFT = 'opnmgr.config.drift/1'
COUNTED = {DEVICE: 'device', BACKUP: 'backup', FIREWALL: 'firewall'}
# Firewall detail schemas read with their data (a customer has few firewalls).
DETAIL = (FIREWALL, VPN, POSTURE, DRIFT)
DETAIL_LIMIT = 200
# A VPN status follows the firewall's freshness; posture and drift are
# assessments reported on change, older than this they are shown stale.
ASSESSMENT_STALE_AFTER = timedelta(days=7)
INCIDENT_LIMIT = 8
SEVERE = ('critical', 'high')
# opnmgr.ref-1 / opnmgr.config.drift-1 / opnmgr.alert-1 `path` pattern.
PATH_RE = re.compile(r'^/[A-Za-z0-9_./?=&%-]{0,200}$')

STATE_BADGES = {
    'current': ('Current', 'ui-badge--active'),
    'stale': ('Stale', 'ui-badge--warn'),
    'unavailable': ('Source disconnected', 'ui-badge--danger'),
    'not_reported': ('Not reported', 'ui-badge--neutral'),
}
STATE_LABELS = {
    DEVICE: {'online': 'online', 'offline': 'offline', 'unknown': 'state unknown'},
    BACKUP: {'current': 'backup status current', 'overdue': 'backup overdue', 'failed': 'backup failed',
             'unknown': 'backup status unknown'},
    FIREWALL: {'online': 'online', 'offline': 'offline', 'degraded': 'degraded', 'unknown': 'connectivity unknown',
               'stale': 'reported stale by OPNManager'},
}


# --- shared summary (panel and health signals) --------------------------------------------------

def _classify(entries, limit, now):
    """entries: [(state, observed_at, active)] -> per-subject counts kept apart:
    current by state, stale, disconnected."""
    out = {'current': {}, 'stale': 0, 'disconnected': 0, 'newest': None, 'stale_newest': None}
    for state, at, active in entries:
        if not active:
            out['disconnected'] += 1
        elif at is None or now - at > limit or state == 'stale':     # 'stale': the source says so (OPNManager)
            out['stale'] += 1
            if at and (out['stale_newest'] is None or at > out['stale_newest']):
                out['stale_newest'] = at
        else:
            out['current'][state] = out['current'].get(state, 0) + 1
            if out['newest'] is None or at > out['newest']:
                out['newest'] = at
    return out


def _badge(state):
    key = 'current' if state == 'reported' else state
    label, css = STATE_BADGES[key]
    return {'state': key, 'badge': label, 'badge_class': css}


def summary(org_id, now=None):
    """Per-subject health of one organization's connected-application data.
    Two queries; independent of the number of subjects. None when the
    organization has no profile state at all."""
    from .models import Connection, ProfileIncident, ProfileState
    now = now or timezone.now()
    rows = list(ProfileState.objects.filter(organization_id=org_id, schema__in=list(COUNTED)).order_by()
                .values_list('schema', 'state', 'observed_at', 'connection__state'))
    sections = {}
    for schema, name in COUNTED.items():
        entries = [(st, at, cs == Connection.ACTIVE) for sch, st, at, cs in rows if sch == schema]
        counted = _classify(entries, hub.STALE_AFTER[name], now)
        state = hub._health(name, entries, now)['state']
        if state == 'reported' and not counted['current']:
            state = 'stale'          # every live subject is stale by its own time or its source's flag
        sec = dict(_badge(state), schema=schema, name=name, total=len(entries), **counted)
        labels = STATE_LABELS[schema]
        sec['counts'] = [{'state': st, 'label': labels.get(st, st), 'n': n}
                         for st, n in sorted(sec['current'].items())]
        sections[name] = sec
    inc = ProfileIncident.objects.filter(organization_id=org_id).exclude(status='resolved').order_by() \
        .aggregate(open=Count('id'),
                   severe_live=Count('id', filter=Q(severity__in=SEVERE, connection__state=Connection.ACTIVE)),
                   critical_live=Count('id', filter=Q(severity='critical', connection__state=Connection.ACTIVE)),
                   from_inactive=Count('id', filter=~Q(connection__state=Connection.ACTIVE)))
    return {'sections': sections, 'incidents': inc, 'now': now, 'has_states': bool(rows)}


# --- product links ---------------------------------------------------------------------------------

def safe_origin(base_url) -> str:
    """The https origin of a connection's verified address (Connection.base_url),
    or '' (no link). Never carries a user name, password, path or query."""
    try:
        p = urlsplit(base_url or '')
        port = p.port
    except ValueError:
        return ''
    if p.scheme != 'https' or not p.hostname or p.username or p.password or '@' in p.netloc:
        return ''
    host = p.hostname
    if ':' in host:
        host = f'[{host}]'
    return f'https://{host}' + (f':{port}' if port and port != 443 else '')


def product_link(origin, path) -> str:
    if not origin or not isinstance(path, str) or not PATH_RE.match(path) or path.startswith('//'):
        return ''
    return origin + path


def _path_of(data):
    data = data or {}
    for candidate in (data.get('path'), (data.get('firewall') or {}).get('path'),
                      (data.get('source') or {}).get('path')):
        if isinstance(candidate, str) and candidate:
            return candidate
    return ''


# --- the Customer 360 panel ------------------------------------------------------------------------

def _can_drill_down(user) -> bool:
    from accounts.permission_utils import user_has_perm
    return user_has_perm(user, 'view_app_connections')


def _has_anything(org_id) -> bool:
    """One query: does this customer have profile data, an incident, a
    customer link or an active grant? (No panel otherwise.)"""
    from django.db.models import Exists, OuterRef
    from core.models import Organization
    from .models import Connection, CustomerLink, ProfileIncident, ProfileState, TenantGrant
    ok = ~Q(connection__state=Connection.FAILED)
    row = (Organization.objects.filter(pk=org_id).order_by()
           .annotate(s=Exists(ProfileState.objects.filter(organization_id=OuterRef('pk'))),
                     i=Exists(ProfileIncident.objects.filter(organization_id=OuterRef('pk'))),
                     l=Exists(CustomerLink.objects.filter(ok, organization_id=OuterRef('pk'))),
                     g=Exists(TenantGrant.objects.filter(ok, organization_id=OuterRef('pk'), active=True)))
           .values_list('s', 'i', 'l', 'g').first())
    return bool(row and any(row))


def _when(at):
    return timezone.localtime(at) if at else None


def _fw_freshness(schema, state, at, active, now):
    if not active:
        return 'unavailable'
    limit = hub.STALE_AFTER['firewall'] if schema in (FIREWALL, VPN) else ASSESSMENT_STALE_AFTER
    if at is None or now - at > limit or (schema == FIREWALL and state == 'stale'):
        return 'stale'
    return 'reported'


def _vpn_item(item, data, fresh, at, vpn):
    tunnels = [t for t in (data or {}).get('tunnels') or [] if isinstance(t, dict)]
    up = sum(1 for t in tunnels if t.get('status') == 'up')
    down = sum(1 for t in tunnels if t.get('status') == 'down')
    item.update(up=up, down=down, other=len(tunnels) - up - down)
    if fresh == 'reported':
        vpn['up'] += up
        vpn['down'] += down
        vpn['other'] += len(tunnels) - up - down
        vpn['newest'] = max(filter(None, [vpn['newest'], at]))
    elif fresh == 'stale':
        vpn['stale'] += len(tunnels)
    else:
        vpn['disconnected'] += len(tunnels)
    return item


def _fw_part(schema, state, data, item, link_to, at, fresh, vpn):
    """(slot name, item) for one firewall report."""
    data = data or {}
    if schema == FIREWALL:
        item['label'] = STATE_LABELS[FIREWALL].get(state, state)
        return 'health', item
    if schema == VPN:
        return 'tunnels', _vpn_item(item, data, fresh, at, vpn)
    if schema == DRIFT:
        item['label'] = {'in_sync': 'in sync', 'drifted': 'drifted'}.get(state, 'unknown')
        item['changes'] = data.get('change_count')
        item['link'] = link_to(data.get('path'))
        return 'drift', item
    item['risk_score'] = data.get('risk_score')
    item['coverage_pct'] = data.get('coverage_pct')
    return 'posture', item


def _firewalls(org_id, now, drill, conns):
    """Per firewall: connectivity, VPN tunnels, drift and posture, each with
    its own observation time and state badge. One query."""
    from .models import Connection, ProfileState
    rows = (ProfileState.objects.filter(organization_id=org_id, schema__in=DETAIL).order_by('subject_id', 'schema')
            .values_list('connection_id', 'schema', 'subject_id', 'state', 'observed_at', 'data',
                         'connection__state', 'connection__base_url')[:DETAIL_LIMIT])
    fws = {}
    vpn = {'up': 0, 'down': 0, 'other': 0, 'stale': 0, 'disconnected': 0, 'newest': None}
    for cid, schema, subject, state, at, data, cstate, base_url in rows:
        active = cstate == Connection.ACTIVE
        fresh = _fw_freshness(schema, state, at, active, now)
        ref = (data or {}).get('firewall') or {}
        fw = fws.setdefault((cid, subject), {'name': ref.get('name') or subject, 'link': '', 'health': None,
                                             'drift': None, 'posture': None, 'tunnels': None})
        origin = conns.setdefault(cid, safe_origin(base_url)) if drill else ''

        def link_to(path, origin=origin, active=active):
            return product_link(origin, path) if drill and active else ''
        if not fw['link']:
            fw['link'] = link_to(ref.get('path'))
        slot, item = _fw_part(schema, state, data, dict(_badge(fresh), state_value=state, at=_when(at)),
                              link_to, at, fresh, vpn)
        fw[slot] = item
    vpn['newest'] = _when(vpn['newest'])
    return list(fws.values()), vpn


def _incidents(org_id, drill, tickets_visible, conns):
    from .models import Connection, ProfileIncident
    order = ['critical', 'high', 'medium', 'low', 'info']
    rows = list(ProfileIncident.objects.filter(organization_id=org_id).exclude(status='resolved')
                .select_related('connection', 'ticket')
                .annotate(rank=Case(*[When(severity=s, then=Value(i)) for i, s in enumerate(order)],
                                    default=Value(len(order)), output_field=IntegerField()))
                .order_by('rank', '-last_observed_at', '-pk')[:INCIDENT_LIMIT])
    out = []
    for inc in rows:
        active = inc.connection.state == Connection.ACTIVE
        origin = conns.setdefault(inc.connection_id, safe_origin(inc.connection.base_url)) if drill else ''
        ticket_url = ''
        if inc.ticket_id and tickets_visible:
            try:
                ticket_url = reverse('psa:ticket_detail', args=[inc.ticket.ticket_number])
            except NoReverseMatch:
                ticket_url = ''
        out.append({'summary': inc.summary or inc.kind or inc.incident_id, 'severity': inc.severity or 'unknown',
                    'status': inc.status, 'at': _when(inc.last_observed_at),
                    'app': hub.APP_NAMES.get(hub.app_key(inc.connection), inc.connection.remote_app_type),
                    'disconnected': not active,
                    'ticket_number': inc.ticket.ticket_number if inc.ticket_id and tickets_visible else '',
                    'ticket_url': ticket_url,
                    'link': product_link(origin, _path_of(inc.data)) if drill and active else ''})
    return out


def panel(request, org, tickets_visible=False):
    """The context of the "Connected applications" panel, or None when it
    must not be drawn. Constant number of queries."""
    if not identity.enabled():
        return None
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        return None
    if not _has_anything(org.pk):
        return None
    data = summary(org.pk)
    inc = data['incidents']
    drill = _can_drill_down(request.user)
    conns = {}
    firewalls, vpn = _firewalls(org.pk, data['now'], drill, conns)
    sections = data['sections']
    for sec in sections.values():
        sec['newest'] = _when(sec['newest'])
        sec['stale_newest'] = _when(sec['stale_newest'])
    hub_url = ''
    if drill:
        try:
            hub_url = reverse('connect:hub_org', args=[org.pk])
        except NoReverseMatch:
            hub_url = ''
    return {'devices': sections['device'], 'backups': sections['backup'], 'firewall': sections['firewall'],
            'firewalls': firewalls, 'vpn': vpn, 'incident_counts': inc,
            'incidents': _incidents(org.pk, drill, tickets_visible, conns) if inc['open'] else [],
            'hub_url': hub_url, 'drill': drill}
