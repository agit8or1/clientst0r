"""92.2-92.4: count a usage meter independently of the invoice.

`observe(meter)` counts what the customer's synced inventory says the meter
measures: managed endpoints (RMM, MDM and backup together, each device once),
devices of one kind, or licence seats from Microsoft 365, Google Workspace
and Pax8. `take_snapshot(meter)` records it as a UsageSnapshot with every
source, its freshness and the identities counted. `propose(snapshot)` turns a
difference between a reliable count and what is (or will be) billed into a
UsageAdjustmentRequest. `approve` / `reject` are the only things that act on
one, and only for a person with the billing permission for the customer.

Rules (owner decision 2026-12-10, roadmap 92.3 / 102.12):
- Nothing here changes a meter, an invoice or a charge on its own.
- A count that is stale, unavailable or conflicting is recorded but never
  proposes an adjustment, and an approval re-checks the comparison first.
- One device seen by several systems is counted once: records are merged by
  their linked asset, serial number or RMM link, and by host name only when
  that cannot join two different devices.
- Replaying a count with the same result adds no snapshot and no request; an
  approved period is never charged twice.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

logger = logging.getLogger(__name__)
ZERO = Decimal(0)
DEFAULT_INACTIVE_DAYS = 30
DEVICE_BASES = ('endpoints', 'rmm_devices', 'mdm_devices', 'backup_systems')
LICENSE_BASES = ('license_consumed', 'license_purchased')
BASIS_SOURCE = {'endpoints': 'inventory', 'rmm_devices': 'rmm', 'mdm_devices': 'mdm',
                'backup_systems': 'backup', 'license_consumed': 'license', 'license_purchased': 'license'}
JUNK_SERIALS = {'', '0', 'none', 'null', 'n/a', 'na', 'unknown', 'default string', 'to be filled by o.e.m.',
                'system serial number', '0123456789', '123456789', 'chassis serial number'}


class UsageError(ValueError):
    pass


# --- identities -----------------------------------------------------------------------

def _serial(value):
    s = re.sub(r'\s+', '', str(value or '')).lower()
    return '' if s in {j.replace(' ', '') for j in JUNK_SERIALS} else s


def _host(value):
    h = str(value or '').strip().lower().split('.', 1)[0]
    return h


@dataclass
class Record:
    source: str
    label: str
    strong: set = field(default_factory=set)   # asset:, serial:, rmm:
    host: str = ''


@dataclass
class SourceCount:
    source: str
    label: str
    count: int = 0
    as_of: object = None
    stale: bool = False
    available: bool = True
    note: str = ''

    def as_json(self):
        return {'source': self.source, 'label': self.label, 'count': self.count,
                'as_of': self.as_of.isoformat() if self.as_of else '', 'stale': self.stale,
                'available': self.available, 'note': self.note}


@dataclass
class Observation:
    quantity: object = None            # Decimal | None
    status: str = 'ok'
    note: str = ''
    sources: list = field(default_factory=list)
    identities: list = field(default_factory=list)
    duplicates_merged: int = 0
    excluded: int = 0
    conflicts: list = field(default_factory=list)


class _Groups:
    """Union-find over device records."""

    def __init__(self, records):
        self.records = records
        self.parent = list(range(len(records)))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra

    def members(self):
        out = {}
        for i in range(len(self.records)):
            out.setdefault(self.find(i), []).append(i)
        return out

    def strong_of(self, root, groups):
        keys = set()
        for i in groups[root]:
            keys |= self.records[i].strong
        return keys


def _distinct(keys, prefix):
    return {k for k in keys if k.startswith(prefix)}


def merge_devices(records):
    """[(identity, [Record])] for distinct devices, plus conflict notes."""
    g = _Groups(records)
    seen = {}
    for i, r in enumerate(records):
        for k in r.strong:
            if k in seen:
                g.union(seen[k], i)
            else:
                seen[k] = i
    _merge_by_host(g)
    groups = g.members()
    conflicts = []
    out = []
    for root, idx in groups.items():
        keys = g.strong_of(root, groups)
        assets = _distinct(keys, 'asset:')
        if len(assets) > 1:
            conflicts.append(f'One device is linked to several assets ({", ".join(sorted(assets))}).')
        out.append((_identity(keys, [records[i] for i in idx]), [records[i] for i in idx]))
    return out, conflicts


def _merge_by_host(g):
    """Join groups by host name only when that cannot join two devices with
    different serial numbers or assets."""
    by_host = {}
    for i, r in enumerate(g.records):
        if r.host:
            by_host.setdefault(r.host, []).append(i)
    for idx in by_host.values():
        for i in idx[1:]:
            groups = g.members()
            a, b = g.find(idx[0]), g.find(i)
            if a == b:
                continue
            keys_a, keys_b = g.strong_of(a, groups), g.strong_of(b, groups)
            if _compatible(keys_a, keys_b):
                g.union(a, b)


def _compatible(a, b):
    for prefix in ('serial:', 'asset:'):
        sa, sb = _distinct(a, prefix), _distinct(b, prefix)
        if sa and sb and not (sa & sb):
            return False
    return True


def _identity(keys, records):
    for prefix in ('asset:', 'serial:', 'rmm:'):
        found = sorted(_distinct(keys, prefix))
        if found:
            return found[0]
    hosts = sorted(r.host for r in records if r.host)
    return f'host:{hosts[0]}' if hosts else f'{records[0].source}:{records[0].label}'


# --- device sources -------------------------------------------------------------------------

def _stale(as_of, now, days):
    return as_of is None or (now - as_of) > timedelta(days=days)


def _freshness(src, conns, last, now, days):
    src.as_of = min((last(c) for c in conns if last(c)), default=None)
    src.stale = any(_stale(last(c), now, days) for c in conns)


def _device_record(source, label, host, *, asset_id=None, serial='', rmm_id=None):
    strong = set()
    if asset_id:
        strong.add(f'asset:{asset_id}')
    if rmm_id:
        strong.add(f'rmm:{rmm_id}')
    if _serial(serial):
        strong.add(f'serial:{_serial(serial)}')
    return Record(source, label, strong, _host(host))


def _rmm(org_id, flt, now, days):
    from integrations.models import RMMConnection, RMMDevice
    conns = list(RMMConnection.objects.filter(is_active=True)
                 .filter(Q(organization_id=org_id) | Q(devices__organization_id=org_id)).distinct())
    src = SourceCount('rmm', 'RMM')
    if not conns:
        src.available, src.note = False, 'No active RMM connection covers this customer.'
        return src, []
    _freshness(src, conns, lambda c: c.last_sync_at, now, days)
    qs = RMMDevice.objects.filter(organization_id=org_id, ownership_status=RMMDevice.OWNERSHIP_RESOLVED,
                                  connection__in=conns)
    if flt.get('device_types'):
        qs = qs.filter(device_type__in=flt['device_types'])
    inactive = int(flt.get('inactive_days') or DEFAULT_INACTIVE_DAYS)
    cutoff = now - timedelta(days=inactive)
    gone = qs.filter(last_seen__lt=cutoff).count()
    records = [_device_record('rmm', d.device_name or d.hostname, d.hostname or d.device_name,
                              asset_id=d.linked_asset_id, serial=d.serial_number, rmm_id=d.pk)
               for d in qs.exclude(last_seen__lt=cutoff).only('pk', 'device_name', 'hostname', 'serial_number',
                                                               'linked_asset_id')]
    src.count = len(records)
    if gone:
        src.note = f'{gone} device(s) not seen for {inactive} days are not counted.'
    return src, records


def _mdm(org_id, flt, now, days):
    from mdm.alerts import connection_freshness
    from mdm.models import MdmConnection, MdmDevice
    conns = list(MdmConnection.objects.filter(active=True)
                 .filter(Q(organization_id=org_id) | Q(devices__organization_id=org_id)).distinct())
    src = SourceCount('mdm', 'MDM')
    if not conns:
        src.available, src.note = False, 'No active MDM connection covers this customer.'
        return src, []
    _freshness(src, conns, lambda c: c.last_sync_at, now, days)
    # The MDM module's own freshness rule too (mdm.alerts, as mdm.summary.device_counts uses).
    src.stale = src.stale or any(connection_freshness(c, now) != 'fresh' for c in conns)
    records = [_device_record('mdm', d.name or d.serial_number, d.name, asset_id=d.asset_id,
                              serial=d.serial_number, rmm_id=d.rmm_device_id)
               for d in MdmDevice.objects.filter(organization_id=org_id, removed_at__isnull=True,
                                                 connection__in=conns)
               .only('pk', 'name', 'serial_number', 'asset_id', 'rmm_device_id')]
    src.count = len(records)
    return src, records


def _backup_last(c):
    return max((t for t in (c.last_poll_at, c.last_ingest_at) if t), default=None)


def _backup(org_id, flt, now, days):
    from backup_monitoring.models import BackupConnection, ProtectedSystem
    conns = list(BackupConnection.objects.filter(Q(organization_id=org_id) | Q(customer_id=org_id)
                                                 | Q(systems__customer_id=org_id)).distinct())
    src = SourceCount('backup', 'Backup')
    if not conns:
        src.available, src.note = False, 'No backup connection covers this customer.'
        return src, []
    _freshness(src, conns, _backup_last, now, days)
    records = [_device_record('backup', p.name, p.hostname or p.name, asset_id=p.asset_id, serial=p.serial_number)
               for p in ProtectedSystem.objects.filter(customer_id=org_id, connection__in=conns)
               .only('pk', 'name', 'hostname', 'serial_number', 'asset_id')]
    src.count = len(records)
    return src, records


DEVICE_SOURCES = {'rmm_devices': (_rmm,), 'mdm_devices': (_mdm,), 'backup_systems': (_backup,),
                  'endpoints': (_rmm, _mdm, _backup)}


def _keys_of(ident, recs):
    keys = {ident}
    for r in recs:
        keys |= r.strong
        if r.host:
            keys.add(f'host:{r.host}')
    return {k.lower() for k in keys}


def _apply_exclusions(obs, devices, flt):
    exclude = {str(k).strip().lower() for k in flt.get('exclude') or ()}
    kept = []
    for ident, recs in devices:
        if exclude & _keys_of(ident, recs):
            obs.excluded += 1
        else:
            kept.append(ident)
    return kept


def _count_devices(meter, now, days):
    flt = meter.count_filter or {}
    org_id = meter.contract.client_org_id
    obs = Observation()
    records = []
    for fn in DEVICE_SOURCES[meter.count_basis]:
        src, recs = fn(org_id, flt, now, days)
        obs.sources.append(src)
        records.extend(recs)
    devices, obs.conflicts = merge_devices(records)
    obs.duplicates_merged = len(records) - len(devices)
    kept = _apply_exclusions(obs, devices, flt)
    obs.identities = sorted(kept)
    obs.quantity = Decimal(len(kept))
    _settle_status(obs)
    return obs


# --- licence seats ---------------------------------------------------------------------------

LICENSE_SOURCES = (('m365', 'Microsoft 365'), ('google_workspace', 'Google Workspace'), ('pax8', 'Pax8'))


def _seats(sub, basis):
    if basis == 'license_purchased':
        return sub.quantity_purchased or 0
    return sub.vendor_consumed


def _licence_source(code, label, mine, basis, now, days, obs, per_product):
    src = SourceCount(code, label)
    if not mine:
        src.available, src.note = False, f'No {label} subscriptions for this customer.'
        return src
    src.as_of = min((s.last_synced_at for s in mine if s.last_synced_at), default=None)
    src.stale = any(_stale(s.last_synced_at, now, days) or s.sync_error for s in mine)
    for sub in mine:
        seats = _seats(sub, basis)
        if seats is None:
            src.note = 'Seats in use are not reported by this source.'
            continue
        by_source = per_product.setdefault(sub.product_id, {})
        by_source[code] = by_source.get(code, 0) + int(seats)
        src.count += int(seats)
        obs.identities.append(f'license:{sub.pk}')
    return src


def _merge_products(obs, per_product):
    """Seats per product: one source's figure when several sources report the
    same product (counted once); different figures are a conflict."""
    total = 0
    for product_id, by_source in per_product.items():
        values = set(by_source.values())
        if len(by_source) > 1:
            obs.duplicates_merged += len(by_source) - 1
        if len(values) > 1:
            obs.conflicts.append(f'Product {product_id}: sources report different seat counts '
                                 f'({", ".join(f"{k} {v}" for k, v in sorted(by_source.items()))}).')
        total += max(values)
    return total


def _note_manual(obs, manual):
    if manual:
        obs.sources.append(SourceCount('manual', 'Entered by hand', sum(sub.quantity_purchased or 0 for sub in manual),
                                       note='Subscriptions entered by hand are not independent and are not counted.'))


def _count_licenses(meter, now, days):
    from licensing.models import LicenseSubscription
    flt = meter.count_filter or {}
    obs = Observation()
    qs = LicenseSubscription.objects.filter(organization_id=meter.contract.client_org_id,
                                            status__in=LicenseSubscription.LIVE_STATUSES)
    if flt.get('product_ids'):
        qs = qs.filter(product_id__in=flt['product_ids'])
    subs = list(qs.only('pk', 'product_id', 'source', 'quantity_purchased', 'vendor_consumed',
                        'last_synced_at', 'sync_error'))
    per_product = {}
    for code, label in LICENSE_SOURCES:
        mine = [sub for sub in subs if sub.source == code]
        obs.sources.append(_licence_source(code, label, mine, meter.count_basis, now, days, obs, per_product))
    _note_manual(obs, [sub for sub in subs if sub.source not in dict(LICENSE_SOURCES)])
    obs.identities.sort()
    obs.quantity = Decimal(_merge_products(obs, per_product))
    _settle_status(obs)
    return obs


# --- the observation ----------------------------------------------------------------------------

def _settle_status(obs):
    available = [s for s in obs.sources if s.available and s.source != 'manual']
    stale = [s.label for s in available if s.stale]
    _status_from(obs, available, stale)


def _status_from(obs, available, stale):
    if not available:
        obs.status, obs.quantity = 'unavailable', None
        obs.note = 'No source could be counted: ' + ' '.join(s.note for s in obs.sources if s.note)
    elif obs.conflicts:
        obs.status, obs.note = 'conflict', obs.conflicts[0]
    elif stale:
        obs.status, obs.note = 'stale', f'Not synced recently: {", ".join(stale)}.'
    else:
        obs.status = 'ok'


def observe(meter, *, now=None):
    """Count `meter` from the customer's synced inventory (read-only)."""
    from psa.billing import integrity
    now = now or timezone.now()
    days = integrity.thresholds()[0]
    if meter.count_basis in DEVICE_BASES:
        return _count_devices(meter, now, days)
    if meter.count_basis in LICENSE_BASES:
        return _count_licenses(meter, now, days)
    raise UsageError('This meter is counted by hand; there is nothing to check it against.')


def _digest(obs):
    raw = json.dumps({'q': str(obs.quantity), 's': obs.status, 'i': obs.identities,
                      'src': [(s.source, s.count, s.stale, s.available) for s in obs.sources]},
                     sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def period_for(meter):
    c = meter.contract
    return c.next_billing_date or timezone.localdate()


def take_snapshot(meter, *, period_start=None, user=None, now=None):
    """(snapshot, created). A count with the same result as the period's
    latest snapshot returns that snapshot (replays add nothing)."""
    from psa.models import UsageSnapshot
    obs = observe(meter, now=now)
    period_start = period_start or period_for(meter)
    digest = _digest(obs)
    latest = (UsageSnapshot.objects.filter(meter=meter, period_start=period_start)
              .order_by('-taken_at', '-pk').first())
    if latest is not None and latest.identity_digest == digest:
        return latest, False
    snap = UsageSnapshot.objects.create(
        meter=meter, client_org_id=meter.contract.client_org_id, period_start=period_start,
        taken_at=now or timezone.now(), count_basis=meter.count_basis, observed_quantity=obs.quantity,
        status=obs.status, status_note=obs.note[:500], sources=[s.as_json() for s in obs.sources],
        duplicates_merged=obs.duplicates_merged, excluded=obs.excluded, conflicts=obs.conflicts[:50],
        identities=obs.identities[:UsageSnapshot.IDENTITY_LIMIT], identity_digest=digest, created_by=user)
    return snap, True


# --- comparing with what is billed --------------------------------------------------------------

@dataclass
class Comparison:
    mode: str
    invoice: object
    billed: Decimal
    expected: Decimal
    counted: Decimal

    @property
    def delta(self):
        return self.expected - self.billed


def period_invoice(meter, period_start):
    from psa.models import Invoice
    return (Invoice.objects.filter(source_contract_id=meter.contract_id, billing_period_start=period_start,
                                   is_credit_memo=False).exclude(status='void').first())


def invoiced_quantity(meter, invoice):
    q = invoice.line_items.filter(source='contract', source_id=f'meter:{meter.pk}').aggregate(n=Sum('quantity'))
    return Decimal(str(q['n'] or 0))


def compare(snapshot):
    """What the reliable `snapshot` expects against what is billed: the
    period's invoice line (plus earlier approved corrections of it) or, before
    the period is invoiced, the meter's current count."""
    from psa.models import UsageAdjustmentRequest as R
    meter = snapshot.meter
    counted = Decimal(str(snapshot.observed_quantity))
    expected = meter.billable_quantity(counted)
    invoice = period_invoice(meter, snapshot.period_start)
    if invoice is None:
        return Comparison(R.MODE_UPCOMING, None, meter.billable_quantity(meter.current_quantity), expected, counted)
    corrected = (R.objects.filter(meter=meter, period_start=snapshot.period_start, state=R.STATE_APPROVED,
                                  mode=R.MODE_INVOICED).aggregate(n=Sum('delta_quantity'))['n'] or ZERO)
    return Comparison(R.MODE_INVOICED, invoice, invoiced_quantity(meter, invoice) + corrected, expected, counted)


def _audit(user, action, req, description):
    from audit.models import AuditLog
    AuditLog.objects.create(
        user=user, username=getattr(user, 'username', '') or 'system', action=action,
        object_type='psa.UsageAdjustmentRequest', object_id=req.pk, object_repr=str(req)[:200],
        description=description[:500], organization_id=req.client_org_id,
        extra_data={'meter': req.meter_id, 'period': req.period_start.isoformat(), 'mode': req.mode,
                    'delta': str(req.delta_quantity), 'amount': str(req.amount), 'snapshot': req.snapshot_id})


def propose(snapshot):
    """The open adjustment request for a difference, or None. Only a reliable
    count proposes; a recount with the same numbers keeps the open request."""
    from core.money import line_total
    from psa.models import UsageAdjustmentRequest as R
    if not snapshot.reliable or snapshot.meter.count_basis == 'manual':
        return None
    meter = snapshot.meter
    cmp = compare(snapshot)
    with transaction.atomic():
        open_req = (R.objects.select_for_update()
                    .filter(meter=meter, period_start=snapshot.period_start, state=R.STATE_OPEN).first())
        if open_req is not None:
            same = (open_req.mode == cmp.mode and open_req.billed_quantity == cmp.billed
                    and open_req.expected_quantity == cmp.expected)
            if same:
                return open_req
            open_req.state = R.STATE_SUPERSEDED
            open_req.decision_note = f'Replaced by the count of snapshot {snapshot.pk}.'
            open_req.save(update_fields=['state', 'decision_note'])
        if cmp.delta == 0:
            return None
        amount = line_total(abs(cmp.delta), meter.unit_price)
        req = R.objects.create(
            meter=meter, client_org_id=snapshot.client_org_id, snapshot=snapshot,
            period_start=snapshot.period_start, mode=cmp.mode, invoice=cmp.invoice,
            billed_quantity=cmp.billed, expected_quantity=cmp.expected, counted_quantity=cmp.counted,
            delta_quantity=cmp.delta, unit_price=meter.unit_price,
            amount=amount if cmp.delta > 0 else -amount,
            direction=R.UNDER if cmp.delta > 0 else R.OVER)
        _audit(None, 'create', req, f'Usage count differs from billing: {req.get_direction_display()} by '
                                    f'{abs(cmp.delta):g} {meter.get_unit_display()} ({meter.name})')
    return req


def count_meter(meter, *, user=None, now=None):
    """Take a snapshot and propose any adjustment. (snapshot, request|None)."""
    snap, _created = take_snapshot(meter, user=user, now=now)
    return snap, propose(snap)


# --- decisions ------------------------------------------------------------------------------------

def can_decide(user, client_org_id):
    from psa.billing import queue as bq
    return bq.can(user, client_org_id, bq.MANAGE)


def _locked_open(req_id, user):
    from psa.models import UsageAdjustmentRequest as R
    req = R.objects.select_for_update().select_related('meter', 'meter__contract', 'snapshot').get(pk=req_id)
    if not can_decide(user, req.client_org_id):
        raise UsageError('Your role does not include managing billing for this customer.')
    if req.state != R.STATE_OPEN:
        raise UsageError(f'This request is already {req.get_state_display().lower()}.')
    return req


def approve(req_id, user, note=''):
    """Apply an open request: before the period is invoiced the meter takes
    the counted quantity; after, an account charge (or credit) for the
    difference goes to Ready for Billing. The comparison is re-checked first."""
    with transaction.atomic():
        req = _locked_open(req_id, user)
        cmp = compare(req.snapshot)
        if (cmp.mode, cmp.billed, cmp.expected) != (req.mode, req.billed_quantity, req.expected_quantity):
            raise UsageError('Billing changed since this was proposed (the period may have been invoiced). '
                             'Count again to get a current request.')
        if req.mode == req.MODE_UPCOMING:
            _apply_count(req)
        else:
            _raise_charge(req, user)
        req.state, req.decided_by, req.decided_at = req.STATE_APPROVED, user, timezone.now()
        req.decision_note = (note or '')[:500]
        req.save(update_fields=['state', 'decided_by', 'decided_at', 'decision_note', 'charge', 'applied_quantity'])
        _audit(user, 'update', req, f'Usage adjustment approved: {req.get_direction_display()} by '
                                    f'{abs(req.delta_quantity):g} ({req.meter.name})')
    return req


def _apply_count(req):
    from psa.models import ContractMeter
    meter = ContractMeter.objects.select_for_update().get(pk=req.meter_id)
    meter.record_count(req.counted_quantity, source=BASIS_SOURCE.get(meter.count_basis, 'api'),
                       as_of=req.snapshot.taken_at)
    req.applied_quantity = req.counted_quantity


def _raise_charge(req, user):
    from psa.models import Charge
    contract = req.meter.contract
    over = req.direction == req.OVER
    what = 'credit' if over else 'charge'
    reason = (f'Usage count for {req.period_start:%Y-%m-%d}: {req.counted_quantity:g} counted, '
              f'{req.billed_quantity:g} billed (adjustment request {req.pk}, snapshot {req.snapshot_id}).')
    req.charge = Charge.objects.create(
        organization_id=contract.organization_id, client_org_id=req.client_org_id,
        description=f'{req.meter.name}: usage {what} for the period from {req.period_start:%Y-%m-%d}'[:300],
        amount=abs(req.amount), currency=getattr(contract, 'currency', '') or 'USD',
        charge_date=timezone.localdate(), is_credit=over, adjustment_reason=reason[:500], created_by=user)


def reject(req_id, user, note=''):
    with transaction.atomic():
        req = _locked_open(req_id, user)
        req.state, req.decided_by, req.decided_at = req.STATE_REJECTED, user, timezone.now()
        req.decision_note = (note or '')[:500]
        req.save(update_fields=['state', 'decided_by', 'decided_at', 'decision_note'])
        _audit(user, 'update', req, f'Usage adjustment rejected ({req.meter.name})')
    return req


# --- the scheduled count -----------------------------------------------------------------------------

def counted_meters():
    from psa.models import ContractMeter
    return (ContractMeter.objects.filter(is_active=True, contract__status='active')
            .exclude(count_basis='manual').exclude(contract__billing_frequency='none')
            .select_related('contract'))


def run_all(*, now=None):
    """Count every checked meter once. {'counted', 'requests', 'unreliable', 'errors'}."""
    stats = {'counted': 0, 'requests': 0, 'unreliable': 0, 'errors': 0}
    for meter in counted_meters().iterator():
        try:
            snap, req = count_meter(meter, now=now)
        except Exception:  # one meter's failure never stops the rest; logged and counted
            logger.exception('usage count failed for meter %s', meter.pk)
            stats['errors'] += 1
            continue
        stats['counted'] += 1
        stats['requests'] += 1 if req is not None else 0
        stats['unreliable'] += 0 if snap.reliable else 1
    return stats
