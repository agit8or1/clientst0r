"""152.6: per-site status for the dashboard's client locations map.

A site (locations.Location) gets one of four states, each with the reasons
that produced it:

    critical   an active outage at the site: a monitored WAN link that is
               down, a website or service monitor at the site that is
               down, an open site-outage incident (several devices at the
               site offline together, psa.routing AlertIncident) whose ticket
               is about the site, a critical RMM alert or a critical backup
               alert on a device placed at the site, a P1 / critical ticket
               about the site, or every monitored device at the site offline
    warning    something needs attention: a WAN under maintenance or whose
               last check errored, a website monitor at the site in warning
               (slow, redirected, certificate expiring), an offline server or network device,
               an RMM error / warning alert, an open backup alert, a P2 /
               high-priority ticket about the site
    healthy    no problem above AND current monitoring data for the site: a
               monitored WAN link or website monitor at the site checked
               recently, or RMM devices placed at
               the site whose data the RMM returned recently
    unknown    no problem above and no current monitoring data: nothing
               monitors the site, or what does is stale

Missing or stale data is never healthy. A customer's overall health score is
not used: it is not site availability.

What links a record to a site (nothing here guesses one):
    WAN                     WAN.location
    website monitors        monitoring.WebsiteMonitor.site (152.31)
    tickets, appointments   Ticket.site, TicketAppointment.site
    site-outage incidents   AlertIncident.ticket.site
    devices                 the site's assets as customer360.sites reads them:
                            hardware.HardwareDevice.site, monitoring.RackDevice
                            in a rack at the site, asset <-> location
                            relationships;
                            integrations.RMMDevice.linked_asset to that asset
    RMM alerts              RMMAlert.device among those devices
    backup alerts           BackupAlert.asset (or its protected system's
                            asset) among those assets

Every source is read with one aggregate query for all sites at once; the
number of queries does not grow with the number of sites. Each source runs
only when the caller passes the customers it may be read for (`Access`):
a source the viewer may not see is left out, not shown as healthy.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone

HEALTHY, WARNING, CRITICAL, UNKNOWN = 'healthy', 'warning', 'critical', 'unknown'
RANK = {UNKNOWN: 0, HEALTHY: 1, WARNING: 2, CRITICAL: 3}
LABELS = {HEALTHY: 'Healthy', WARNING: 'Warning', CRITICAL: 'Critical', UNKNOWN: 'Unknown'}

# A WAN check older than this many check intervals (and at least the floor)
# is stale. The RMM rule is the integration health page's: three sync
# intervals, at least an hour (integrations.health_overview._hours).
WAN_STALE_FACTOR, WAN_STALE_FLOOR = 3, timedelta(minutes=30)
RMM_STALE_FACTOR, RMM_STALE_FLOOR, RMM_DEFAULT_INTERVAL = 3, timedelta(hours=1), 60
# Onsite visits counted for the "scheduled on-site visits" filter.
VISIT_WINDOW = timedelta(days=7)
# Device types whose being offline is a warning on its own; workstations and
# laptops go offline every evening.
INFRA_TYPES = ('server', 'network')

ALL = object()   # every customer (an unrestricted viewer)


@dataclass
class Access:
    """Customers each source may be read for: None = source off, ALL = every
    customer, a set = those customer ids. `rmm` is a Q over RMMDevice
    (integrations.rmm_visibility), None = off."""
    wan: object = None
    tickets: object = None
    rmm: Q | None = None
    backups: object = None
    monitors: object = None


@dataclass
class SiteStatus:
    status: str = UNKNOWN
    reasons: list = field(default_factory=list)       # problems, worst first
    evidence: list = field(default_factory=list)      # what is current and fine
    stale: list = field(default_factory=list)         # what exists but is stale
    idle: list = field(default_factory=list)          # current, but says nothing either way
    open_tickets: int | None = None
    urgent_tickets: int | None = None
    critical_alerts: int | None = None
    endpoints: int | None = None
    offline: int | None = None
    next_visit: object = None
    wans: int = 0
    monitors: int = 0
    last_update: object = None

    def flag(self, level, text):
        self.reasons.append((RANK[level], text))
        if RANK[level] > RANK[self.status]:
            self.status = level

    def seen(self, when):
        if when and (self.last_update is None or when > self.last_update):
            self.last_update = when

    def finish(self):
        problems = [t for _, t in sorted(self.reasons, key=lambda r: -r[0])]
        if self.status in (WARNING, CRITICAL):
            reason = '; '.join(problems[:3]) + (f' (+{len(problems) - 3} more)' if len(problems) > 3 else '')
        elif self.evidence:
            self.status = HEALTHY
            reason = '; '.join(self.evidence[:3])
        elif self.idle:
            reason = '; '.join(self.idle[:2])
        elif self.stale:
            reason = 'Monitoring data is stale: ' + '; '.join(self.stale[:2])
        else:
            reason = 'No monitoring linked to this site'
        return {
            'status': self.status, 'label': LABELS[self.status], 'reason': reason,
            'problems': problems[:8],
            'open_tickets': self.open_tickets, 'urgent_tickets': self.urgent_tickets,
            'wans': self.wans, 'monitors': self.monitors,
            'critical_alerts': self.critical_alerts, 'endpoints': self.endpoints, 'offline': self.offline,
            'next_visit': self.next_visit.isoformat() if self.next_visit else None,
            'last_update': self.last_update.isoformat() if self.last_update else None,
        }


def _org_filter(qs, ids, field_name='organization_id'):
    if ids is ALL:
        return qs
    return qs.filter(**{f'{field_name}__in': list(ids)})


def _on(ids):
    return ids is ALL or bool(ids)


def _ago(now, when):
    secs = max(0, int((now - when).total_seconds()))
    if secs < 90:
        return 'just now'
    if secs < 5400:
        return f'{secs // 60} min ago'
    if secs < 172800:
        return f'{secs // 3600} h ago'
    return f'{secs // 86400} days ago'


def _plural(n, word, plural=None):
    return f'{n} {word if n == 1 else (plural or word + "s")}'


def compute(location_ids: Iterable[int], access: Access, now=None, within=None) -> dict:
    """{location id: status dict} for `location_ids`, read under `access`.

    `within` (optional): a queryset of Location ids selecting the same sites,
    used in the source queries instead of the id list (152.75: thousands of
    ids bound into every source query cost more than the queries); rows of
    sites not in `location_ids` are ignored either way."""
    now = now or timezone.now()
    ids = list(location_ids)
    out = {i: SiteStatus() for i in ids}
    if not ids:
        return {}
    sel = ids if within is None else within
    if _on(access.wan):
        _wan(out, sel, access.wan, now)
    if _on(access.monitors):
        _monitors(out, sel, access.monitors, now)
    if _on(access.tickets):
        _tickets(out, sel, access.tickets, now)
    assets = None
    if access.rmm is not None or _on(access.backups):
        assets = _site_assets(sel)
    if access.rmm is not None:
        _rmm(out, assets, access.rmm, now)
    if _on(access.backups):
        _backups(out, assets, access.backups)
    return {i: s.finish() for i, s in out.items()}


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

def _wan(out, ids, orgs, now):
    from .models import WAN
    rows = _org_filter(WAN.objects.filter(location_id__in=ids), orgs).values(
        'location_id', 'name', 'status', 'monitoring_enabled', 'monitor_interval_minutes',
        'alert_state', 'last_check_result', 'last_checked_at')
    for r in rows:
        s, name = out.get(r['location_id']), r['name']
        if s is None:
            continue
        s.wans += 1
        if r['status'] == 'down' or (r['monitoring_enabled'] and r['alert_state'] == 'down'):
            s.flag(CRITICAL, f'WAN {name} is down')
            if r['last_checked_at']:
                s.seen(r['last_checked_at'])
            continue
        if r['status'] == 'maintenance':
            s.flag(WARNING, f'WAN {name} is under maintenance')
        if not r['monitoring_enabled']:
            continue
        checked = r['last_checked_at']
        limit = max(WAN_STALE_FLOOR, timedelta(minutes=(r['monitor_interval_minutes'] or 5) * WAN_STALE_FACTOR))
        if checked is None:
            s.stale.append(f'WAN {name} has never been checked')
        elif now - checked > limit:
            s.stale.append(f'WAN {name} last checked {_ago(now, checked)}')
        else:
            s.seen(checked)
            if r['last_check_result'] == 'error':
                s.flag(WARNING, f'WAN {name} check failed')
            else:
                s.evidence.append(f'WAN {name} up (checked {_ago(now, checked)})')


# A website check older than this many check intervals (and at least the
# floor) is stale; the scheduler checks monitors due once a minute.
MONITOR_STALE_FACTOR, MONITOR_STALE_FLOOR = 3, timedelta(minutes=30)


def _monitors(out, ids, orgs, now):
    """152.31: enabled website and service monitors linked to the site."""
    from monitoring.models import WebsiteMonitor
    rows = _org_filter(WebsiteMonitor.objects.filter(site_id__in=ids, is_enabled=True), orgs).values(
        'site_id', 'name', 'status', 'alert_state', 'check_interval_minutes', 'last_checked_at')
    for r in rows:
        s, name = out.get(r['site_id']), r['name']
        if s is None:
            continue
        s.monitors += 1
        checked = r['last_checked_at']
        if r['alert_state'] == 'down':
            # Declared down (monitoring.down_notifications): an outage until
            # a check recovers it, stale or not.
            s.flag(CRITICAL, f'Website {name} is down')
            s.seen(checked)
            continue
        limit = max(MONITOR_STALE_FLOOR,
                    timedelta(minutes=(r['check_interval_minutes'] or 60) * MONITOR_STALE_FACTOR))
        if checked is None:
            s.stale.append(f'Website {name} has never been checked')
            continue
        if now - checked > limit:
            s.stale.append(f'Website {name} last checked {_ago(now, checked)}')
            continue
        s.seen(checked)
        if r['status'] == 'down':
            s.flag(WARNING, f'Website {name} failed its last check')
        elif r['status'] == 'warning':
            s.flag(WARNING, f'Website {name} needs attention')
        elif r['status'] == 'active':
            s.evidence.append(f'Website {name} up (checked {_ago(now, checked)})')
        else:
            s.idle.append(f'Website {name} status unknown')


def _tickets(out, ids, orgs, now):
    from psa.attention import urgent_priority_q
    from psa.models import Ticket, TicketAppointment
    from psa.routing.models import AlertIncident

    open_qs = _org_filter(Ticket.objects.filter(site_id__in=ids).exclude(status__is_terminal=True), orgs)
    p1 = Q(priority__code='P1') | Q(priority__name__iexact='critical')
    rows = open_qs.values('site_id').annotate(
        n=Count('id'), urgent=Count('id', filter=urgent_priority_q()),
        p1=Count('id', filter=p1)).order_by()
    for s in out.values():
        s.open_tickets = 0
        s.urgent_tickets = 0
    for r in rows:
        s = out.get(r['site_id'])
        if s is None:
            continue
        s.open_tickets, s.urgent_tickets = r['n'], r['urgent']
        if r['p1']:
            s.flag(CRITICAL, _plural(r['p1'], 'critical ticket') + ' open')
        if r['urgent'] - r['p1'] > 0:
            s.flag(WARNING, _plural(r['urgent'] - r['p1'], 'high-priority ticket') + ' open')

    incidents = _org_filter(AlertIncident.objects.filter(status='open', kind='site', ticket__site_id__in=ids), orgs)
    for r in incidents.values('ticket__site_id', 'member_count', 'opened_at'):
        s = out.get(r['ticket__site_id'])
        if s is None:
            continue
        s.flag(CRITICAL, 'Site outage: ' + _plural(r['member_count'] or 0, 'device') + ' offline together')
        s.seen(r['opened_at'])

    visits = _org_filter(TicketAppointment.objects.filter(
        site_id__in=ids, mode='onsite', status=TicketAppointment.STATUS_SCHEDULED,
        end__gte=now, start__lte=now + VISIT_WINDOW), orgs)
    for r in visits.values('site_id').annotate(first=_min('start')).order_by():
        if r['site_id'] in out:
            out[r['site_id']].next_visit = r['first']


def _min(name):
    from django.db.models import Min
    return Min(name)


def _site_assets(ids):
    """{location id: set(asset ids)} from hardware placement and rack
    placement. The placements themselves are never shown; the RMM and backup
    records read through them are filtered by customer in their own source."""
    from hardware.models import HardwareDevice
    from monitoring.models import RackDevice
    by_site = defaultdict(set)
    hw = HardwareDevice.objects.filter(site_id__in=ids)
    rk = RackDevice.objects.filter(rack__site_id__in=ids, asset__isnull=False)
    for loc, aid in hw.values_list('site_id', 'asset_id'):
        by_site[loc].add(aid)
    for loc, aid in rk.values_list('rack__site_id', 'asset_id'):
        by_site[loc].add(aid)
    from assets.models import Relationship
    rels = Relationship.objects.filter(
        Q(source_type='asset', target_type='location', target_id__in=ids)
        | Q(target_type='asset', source_type='location', source_id__in=ids))
    for stype, sid, tid in rels.values_list('source_type', 'source_id', 'target_id'):
        if stype == 'asset':
            by_site[tid].add(sid)
        else:
            by_site[sid].add(tid)
    return by_site


def _rmm(out, assets, scope_q, now):
    from django.db.models.functions import Coalesce

    from integrations.models import RMMAlert, RMMDevice
    all_assets = {a for v in assets.values() for a in v}
    for s in out.values():
        s.endpoints, s.offline, s.critical_alerts = 0, 0, 0
    if not all_assets:
        return
    devs = list(RMMDevice.objects.filter(scope_q, linked_asset_id__in=all_assets).annotate(
        seen_at=Coalesce('data_refreshed_at', 'connection__last_sync_at')).values(
        'id', 'linked_asset_id', 'is_online', 'device_type', 'seen_at', 'connection__sync_interval_minutes'))
    by_asset = defaultdict(list)
    for d in devs:
        by_asset[d['linked_asset_id']].append(d)
    alerts = defaultdict(lambda: defaultdict(int))
    if devs:
        dev_ids = {d['id'] for d in devs}
        if len(dev_ids) <= BIND_LIMIT:
            sel = RMMAlert.objects.filter(device_id__in=dev_ids)
        else:
            # 152.78: past BIND_LIMIT devices, the active alerts of the devices
            # in the viewer's RMM scope (a subquery, nothing bound), those of
            # devices not at a drawn site left out below: the same counts
            # without binding thousands of device ids (subqueries over the
            # placements measured slower than binding).
            sel = RMMAlert.objects.filter(device__in=RMMDevice.objects.filter(scope_q).values('id'))
        for r in (sel.filter(status='active')
                  .values('device_id', 'severity').annotate(n=Count('id')).order_by()):
            if r['device_id'] in dev_ids:
                alerts[r['device_id']][r['severity']] += r['n']
    for loc, aset in assets.items():
        s = out.get(loc)
        if s is None:
            continue
        fresh = stale = offline = infra_off = crit = warn = 0
        for aid in aset:
            for d in by_asset.get(aid, ()):
                s.endpoints += 1
                interval = d['connection__sync_interval_minutes'] or RMM_DEFAULT_INTERVAL
                limit = max(RMM_STALE_FLOOR, timedelta(minutes=interval * RMM_STALE_FACTOR))
                a = alerts.get(d['id'], {})
                crit += a.get('critical', 0)
                warn += a.get('error', 0) + a.get('warning', 0)
                if d['seen_at'] is None or now - d['seen_at'] > limit:
                    stale += 1
                    continue
                fresh += 1
                s.seen(d['seen_at'])
                if not d['is_online']:
                    offline += 1
                    if d['device_type'] in INFRA_TYPES:
                        infra_off += 1
        s.offline, s.critical_alerts = offline, crit
        if crit:
            s.flag(CRITICAL, _plural(crit, 'critical RMM alert'))
        if warn:
            s.flag(WARNING, _plural(warn, 'RMM alert'))
        if fresh and offline == fresh and fresh > 1:
            s.flag(CRITICAL, f'All {fresh} monitored devices offline')
        elif infra_off:
            s.flag(WARNING, _plural(infra_off, 'server or network device') + ' offline')
        if fresh and offline < fresh:
            s.evidence.append(f'{fresh - offline} of {_plural(fresh, "device")} online')
        elif fresh and not infra_off:
            # One workstation, off for the evening: not an outage, not
            # evidence that the site is up either.
            s.idle.append('The only monitored device is offline')
        if stale:
            s.stale.append(_plural(stale, 'device') + ' not reported recently')


# Above this many placed assets the backup source reads its customers' open
# alerts with an asset instead of binding every asset id twice (152.78; Django
# prepares each bound value one by one).
BACKUP_BIND_LIMIT = 1000
# The same limit for the RMM source (152.78).
BIND_LIMIT = BACKUP_BIND_LIMIT


def _backups(out, assets, orgs):
    from backup_monitoring.models import ALERT_ACK, ALERT_OPEN, BackupAlert
    all_assets = {a for v in assets.values() for a in v}
    if not all_assets:
        return
    qs = _org_filter(BackupAlert.objects.filter(status__in=(ALERT_OPEN, ALERT_ACK)), orgs)
    if len(all_assets) <= BACKUP_BIND_LIMIT:
        qs = qs.filter(Q(asset_id__in=all_assets) | Q(system__asset_id__in=all_assets))
    else:
        # 152.78: thousands of asset ids bound twice cost more than reading
        # the open alerts of these customers with any asset; those of other
        # assets are left out below, so the counts are the same.
        qs = qs.filter(Q(asset_id__isnull=False) | Q(system__asset_id__isnull=False))
    per_asset = defaultdict(lambda: [0, 0])
    for r in qs.values('asset_id', 'system__asset_id', 'severity'):
        aid = r['asset_id'] or r['system__asset_id']
        if aid not in all_assets:
            continue
        per_asset[aid][1 if r['severity'] == 'critical' else 0] += 1
    for loc, aset in assets.items():
        s = out.get(loc)
        if s is None:
            continue
        warn = sum(per_asset[a][0] for a in aset if a in per_asset)
        crit = sum(per_asset[a][1] for a in aset if a in per_asset)
        if crit:
            s.flag(CRITICAL, _plural(crit, 'critical backup alert'))
        if warn:
            s.flag(WARNING, _plural(warn, 'backup alert'))
