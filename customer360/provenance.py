"""116.25 sync provenance and reconciliation.

Every value an integration reports for a documented record goes through
``sync_field``. The rule, per (record, field, source):

* the field is empty                                   → filled, ``synced``;
* the field already holds the reported value           → ``synced``;
* the field still holds what this source last wrote,
  and nobody verified the field or the record          → updated, ``synced``;
* a person kept the documented value always            → nothing, ``override``;
* a person kept the documented value and the source
  still reports the same value                         → nothing, ``rejected``;
* anything else (a person's value, a verified value)   → ``conflict``: the
  reported value is proposed in the reconciliation queue, never applied.

Accepting a conflict writes the reported value; keeping the documented value
records the decision. Both mark the field verified (verified_at), so later
changes from the source are proposed rather than applied. Every decision is
audited. Nothing here checks permissions: the views do
(customer360.views_provenance) — deciding needs the record's edit permission.

Sources call this from the stored data their own sync already keeps (RMM
devices, a UniFi controller's cached networks, a Microsoft 365 connection);
see customer360.infra_sync and integrations.rmm_association.apply_hardware.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from django.db import transaction
from django.utils import timezone

from .models.provenance import LOCATION_FIELD, RECORD_FIELD, FieldProvenance as FP
from core.client_ip import get_client_ip


@dataclass(frozen=True)
class Source:
    kind: str           # FieldProvenance.SOURCE_*
    ref: str            # stable external key, e.g. "rmm:3:abc", "unifi:2:site:net"
    label: str          # what people read, e.g. "Tactical RMM: Main (WS-01)"


def norm(value) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value).strip()


def target_key(obj) -> str:
    return f'{obj._meta.app_label}.{obj._meta.model_name}'


def _org_id(obj):
    org_id = getattr(obj, 'organization_id', None)
    if org_id is None and hasattr(obj, 'service'):
        org_id = obj.service.organization_id
    return org_id


def _record_verified(obj) -> bool:
    """Whole-record verification (customer360.verification), when the model
    is registered; False otherwise."""
    from . import verification as V
    if V.registration_for(obj) is None:
        return False
    try:
        return V.verification_for(obj).is_verified
    except Exception:  # noqa: BLE001 — never break a sync on a read
        return False


def field_label(obj, field):
    if field == LOCATION_FIELD:
        return 'Location'
    if field == RECORD_FIELD:
        return 'Record'
    try:
        return str(obj._meta.get_field(field).verbose_name).capitalize()
    except Exception:  # noqa: BLE001
        return field


def _display(value, limit=500):
    value = norm(value)
    return value if len(value) <= limit else value[:limit - 1] + '…'


def sync_field(obj, field, value, source: Source, *, current=None, apply: Optional[Callable] = None,
               display: Optional[Callable] = None, now=None, record_verified=None, rows=None):
    """Reconcile one reported value. Returns True when `obj` was changed in
    memory (the caller saves it) — or, with `apply`, when `apply(value)` ran.

    `current` overrides how the documented value is read (pseudo fields such
    as a placement); `display(value)` turns a stored value into text for the
    queue; `rows` is an optional {field_name: FieldProvenance} preload.
    """
    now = now or timezone.now()
    new = norm(value)
    if not new:
        return False
    cur = norm(getattr(obj, field) if current is None else current)
    show = display or (lambda v: v)
    key = target_key(obj)
    row = rows.get(field) if rows is not None else None
    if row is None:
        row = FP.objects.filter(target_key=key, target_id=obj.pk, field_name=field, source_ref=source.ref).first()
    creating = row is None
    if creating:
        row = FP(organization_id=_org_id(obj), target_key=key, target_id=obj.pk, field_name=field,
                 source_ref=source.ref)
    row.field_label = field_label(obj, field)[:120]
    row.target_label = str(obj)[:255]
    row.source_kind = source.kind
    row.source_label = source.label[:255]
    row.last_seen_at = now
    previous_discovered = row.discovered_value
    row.discovered_value = new
    row.discovered_display = _display(show(new))
    changed = False

    if row.status == FP.STATUS_OVERRIDE:
        pass
    elif cur == new:
        row.status = FP.STATUS_SYNCED
        row.applied_value = new
    elif row.status == FP.STATUS_REJECTED and previous_discovered == new:
        pass
    else:
        verified = row.verified_at is not None or (
            _record_verified(obj) if record_verified is None else record_verified)
        source_owned = not creating and row.applied_value and cur == row.applied_value
        if cur == '' or (source_owned and not verified):
            if apply is not None:
                apply(new)
            else:
                setattr(obj, field, value)
            row.status = FP.STATUS_SYNCED
            row.applied_value = new
            row.changed_at = now
            changed = True
        else:
            row.status = FP.STATUS_CONFLICT
            row.documented_value = cur
            row.documented_display = _display(show(cur))
    row.save()
    return changed


def link_record(obj, source: Source, now=None):
    """Tie a record to the external object it was created from or matched
    to (field ``__record__``)."""
    now = now or timezone.now()
    row, _ = FP.objects.update_or_create(
        target_key=target_key(obj), target_id=obj.pk, field_name=RECORD_FIELD, source_ref=source.ref,
        defaults={'organization_id': _org_id(obj), 'target_label': str(obj)[:255], 'field_label': 'Record',
                  'source_kind': source.kind, 'source_label': source.label[:255], 'last_seen_at': now,
                  'discovered_value': source.ref, 'applied_value': source.ref})
    return row


def linked_record(model, source: Source):
    """(obj, row): the record previously tied to `source`; obj None when it
    was deleted since (the row then says so and is never re-created)."""
    key = f'{model._meta.app_label}.{model._meta.model_name}'
    row = FP.objects.filter(target_key=key, field_name=RECORD_FIELD, source_ref=source.ref).first()
    if row is None:
        return None, None
    return model.objects.filter(pk=row.target_id).first(), row


# -- reading ------------------------------------------------------------------------

def rows_for(obj):
    return list(FP.objects.filter(target_key=target_key(obj), target_id=obj.pk)
                .exclude(field_name=RECORD_FIELD).order_by('field_name', 'source_label'))


def sources_for(objs):
    """{pk: [rows with field __record__]} for records of one model."""
    objs = [o for o in objs if o is not None]
    if not objs:
        return {}
    out = {}
    for row in FP.objects.filter(target_key=target_key(objs[0]), target_id__in=[o.pk for o in objs],
                                 field_name=RECORD_FIELD).order_by('source_label'):
        out.setdefault(row.target_id, []).append(row)
    return out


def conflict_count(org):
    return FP.objects.filter(organization=org, status=FP.STATUS_CONFLICT).count()


# -- targets (resolving a row to its record, and how a value is written) -----------------

def _asset_location_current(asset):
    from assets.models import Relationship
    ids = sorted(set(
        list(Relationship.objects.filter(organization_id=asset.organization_id, source_type='asset',
                                         source_id=asset.pk, target_type='location')
             .values_list('target_id', flat=True))
        + list(Relationship.objects.filter(organization_id=asset.organization_id, target_type='asset',
                                           target_id=asset.pk, source_type='location')
               .values_list('source_id', flat=True))))
    return ','.join(str(i) for i in ids)


def set_asset_location(asset, location_id, note=''):
    """Place `asset` at exactly one location (asset ↔ location relationships;
    hardware inventory sites and rack mounts are left alone)."""
    from assets.models import Relationship
    location_id = int(location_id)
    org_id = asset.organization_id
    (Relationship.objects.filter(organization_id=org_id, source_type='asset', source_id=asset.pk,
                                 target_type='location').exclude(target_id=location_id).delete())
    (Relationship.objects.filter(organization_id=org_id, target_type='asset', target_id=asset.pk,
                                 source_type='location').exclude(source_id=location_id).delete())
    Relationship.objects.get_or_create(
        organization_id=org_id, source_type='asset', source_id=asset.pk, target_type='location',
        target_id=location_id, relation_type='related', defaults={'notes': note[:500]})


def location_display(value):
    from locations.models import Location
    ids = [int(v) for v in norm(value).split(',') if v.strip().isdigit()]
    if not ids:
        return ''
    names = dict(Location.objects.filter(pk__in=ids).values_list('pk', 'name'))
    return ', '.join(names.get(i, f'location {i}') for i in ids)


def sync_asset_location(asset, location, source: Source, now=None):
    return sync_field(
        asset, LOCATION_FIELD, location.pk, source, current=_asset_location_current(asset),
        apply=lambda v: set_asset_location(asset, v, f'Placed here by {source.label}'),
        display=location_display, now=now)


# model key -> (edit permission, fields a decision may write)
ASSET_FIELDS = ('serial_number', 'manufacturer', 'model', 'hostname', 'ip_address', 'mac_address', 'os_name',
                'os_version', 'cpu', 'ram_gb', 'storage', LOCATION_FIELD)
TARGETS = {
    'assets.asset': ('assets_edit', ASSET_FIELDS),
    'customer360.directoryenvironment': ('assets_edit', ('name', 'primary_domain', 'tenant_id', 'kind')),
    'customer360.vpnconnection': ('assets_edit', ('name', 'vpn_type', 'protocol', 'local_endpoint',
                                                  'remote_endpoint')),
    'customer360.dhcpscope': ('assets_edit', ('name', 'range_start', 'range_end', 'lease_time', 'location_id',
                                              'subnet_id')),
}


def target_of(row):
    from django.apps import apps
    if row.target_key not in TARGETS:
        return None
    model = apps.get_model(row.target_key)
    obj = model.objects.filter(pk=row.target_id).first()
    if obj is None or _org_id(obj) != row.organization_id:
        return None
    return obj


def target_url(row, obj):
    from django.urls import reverse
    if obj is None:
        return ''
    if row.target_key == 'assets.asset':
        return reverse('assets:asset_detail', args=[obj.pk])
    kind = {'customer360.directoryenvironment': 'directory', 'customer360.vpnconnection': 'vpn',
            'customer360.dhcpscope': 'dhcp'}.get(row.target_key)
    return reverse('customer360:infra_record_edit', args=[row.organization_id, kind, obj.pk]) if kind else ''


def edit_perm(row):
    return TARGETS.get(row.target_key, ('assets_edit', ()))[0]


def _audit(request, row, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=row.organization,
                 object_type='c360_field_provenance', object_id=row.pk, object_repr=str(row)[:255],
                 description=description, ip_address=get_client_ip(request) or None,
                 user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
                 extra_data={'target': row.target_key, 'target_id': row.target_id, 'field': row.field_name,
                             'source': row.source_ref, **(extra or {})})


DECISIONS = ('accept', 'reject', 'override', 'resume')


def decide(request, row, decision, note=''):
    """Apply a person's decision. ValueError when it does not apply."""
    if decision not in DECISIONS:
        raise ValueError('Unknown decision.')
    obj = target_of(row)
    if obj is None:
        raise ValueError('The record no longer exists.')
    now = timezone.now()
    note = (note or '')[:500]
    with transaction.atomic():
        row = FP.objects.select_for_update().get(pk=row.pk)
        if decision == 'accept':
            if row.status != FP.STATUS_CONFLICT:
                raise ValueError('Only a value awaiting review can be accepted.')
            fields = TARGETS[row.target_key][1]
            if row.field_name not in fields:
                raise ValueError('This field cannot be written from here.')
            before = row.documented_display
            _write(obj, row)
            row.status = FP.STATUS_SYNCED
            row.applied_value = row.discovered_value
            row.changed_at = now
            text = f'Accepted {row.field_label} from {row.source_label}: "{before}" → "{row.discovered_display}"'
        elif decision == 'reject':
            if row.status != FP.STATUS_CONFLICT:
                raise ValueError('Only a value awaiting review can be rejected.')
            row.status = FP.STATUS_REJECTED
            text = f'Kept documented {row.field_label}; {row.source_label} reports "{row.discovered_display}"'
        elif decision == 'override':
            row.status = FP.STATUS_OVERRIDE
            text = f'Documented {row.field_label} kept always; {row.source_label} will not propose changes'
        else:  # resume
            if row.status not in (FP.STATUS_OVERRIDE, FP.STATUS_REJECTED):
                raise ValueError('Nothing to resume.')
            cur = norm(_asset_location_current(obj) if row.field_name == LOCATION_FIELD
                       else getattr(obj, row.field_name, ''))
            row.status = FP.STATUS_SYNCED if cur == row.discovered_value else FP.STATUS_CONFLICT
            row.documented_value = cur
            text = f'{row.field_label}: proposals from {row.source_label} resumed'
        if decision != 'resume':
            row.verified_at = now
            row.verified_by = request.user
        row.decided_at = now
        row.decided_by = request.user
        row.decision_note = note
        row.save()
        _audit(request, row, text, {'decision': decision, 'note': note})
    return row


def _write(obj, row):
    value = row.discovered_value
    if row.field_name == LOCATION_FIELD:
        set_asset_location(obj, value, f'Placed here from {row.source_label} (accepted)')
        return
    field = obj._meta.get_field(row.field_name.removesuffix('_id')) if row.field_name.endswith('_id') \
        else obj._meta.get_field(row.field_name)
    if row.field_name.endswith('_id'):
        setattr(obj, row.field_name, int(value) if value else None)
    elif field.get_internal_type() in ('IntegerField', 'PositiveIntegerField', 'BigIntegerField'):
        setattr(obj, row.field_name, int(float(value)) if value else None)
    else:
        setattr(obj, row.field_name, value)
    obj.full_clean(exclude=[f.name for f in obj._meta.fields if f.name != row.field_name.removesuffix('_id')])
    obj.save()
    if row.target_key == 'assets.asset' and row.source_kind == FP.SOURCE_RMM:
        # The RMM's own bookkeeping (integrations.rmm_association.apply_hardware):
        # the accepted value is now the one this device wrote.
        cf = dict(obj.custom_fields) if isinstance(obj.custom_fields, dict) else {}
        sources = dict(cf.get('rmm_field_sources') or {})
        sources[row.field_name] = {'src': row.source_ref.removeprefix('rmm:'), 'v': value}
        cf['rmm_field_sources'] = sources
        type(obj).objects.filter(pk=obj.pk).update(custom_fields=cf)


# -- RMM hardware fields (integrations.rmm_association.apply_hardware) --------------------

class RMMFieldGuard:
    """Provenance for one asset and one RMM device during apply_hardware.

    ``may_apply(name, value, current)`` is asked before the RMM writes a field
    it owns: False when the field (or nothing else) was verified by a person,
    in which case the value is queued instead. ``observe(...)`` records every
    reported value, raising a conflict where the documented value differs.
    """

    def __init__(self, asset, device):
        self.asset = asset
        self.source = Source(FP.SOURCE_RMM, f'rmm:{device.connection_id}:{device.external_id}',
                             f'{device.connection.get_provider_type_display()}: {device.connection.name} '
                             f'({device.device_name})')
        self.now = timezone.now()
        self.rows = {r.field_name: r for r in FP.objects.filter(
            target_key='assets.asset', target_id=asset.pk, source_ref=self.source.ref)}

    def may_apply(self, name, value, current):
        """The RMM wants to overwrite a value it wrote earlier."""
        row = self.rows.get(name)
        if row is None or norm(current) == '':
            return True
        if row.status == FP.STATUS_OVERRIDE or row.verified_at is not None:
            return False
        return True

    def observe(self, name, value, current, applied):
        """Record the outcome for one field. `applied`: the RMM wrote it."""
        row = self.rows.get(name)
        new, cur = norm(value), norm(current)
        if not new:
            return
        if row is None:
            row = FP(organization_id=self.asset.organization_id, target_key='assets.asset',
                     target_id=self.asset.pk, field_name=name, source_ref=self.source.ref)
            self.rows[name] = row
        previous = row.discovered_value
        row.target_label = str(self.asset.name)[:255]
        row.field_label = field_label(self.asset, name)[:120]
        row.source_kind = self.source.kind
        row.source_label = self.source.label[:255]
        row.last_seen_at = self.now
        row.discovered_value = new
        row.discovered_display = _display(new)
        if applied:
            if cur != new:
                row.changed_at = self.now
            row.status = FP.STATUS_SYNCED
            row.applied_value = new
        elif row.status == FP.STATUS_OVERRIDE:
            pass
        elif cur == new:
            row.status = FP.STATUS_SYNCED
            row.applied_value = new
        elif row.status == FP.STATUS_REJECTED and previous == new:
            pass
        else:
            row.status = FP.STATUS_CONFLICT
            row.documented_value = cur
            row.documented_display = _display(cur)
        row.save()


def rmm_guard(asset, device):
    """An RMMFieldGuard, or None when the asset has no customer or anything
    fails (the RMM sync must never break on provenance)."""
    if asset is None or asset.pk is None or not asset.organization_id:
        return None
    try:
        return RMMFieldGuard(asset, device)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger('customer360').exception('provenance guard failed for asset %s', asset.pk)
        return None
