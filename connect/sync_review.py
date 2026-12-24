"""Two-way synchronization review for one connection (79.73, 79.74).

  certificate / compatibility   what the connections dashboard shows about the
                                other application's certificate expiry (as the
                                last diagnostics run observed it) and the
                                protocol, negotiated extensions and SDK
  conflicts                     list and resolve SyncConflict rows: keep the
                                local value, accept the other application's
                                value, or dismiss; audited
  subject links                 link a reported device or backup client
                                (ProfileState) to an RMMDevice, ProtectedSystem
                                and Asset of the SAME customer: suggested by
                                external id or serial number, never by a name;
                                confirmed by an administrator
  reconciliation                per connection: current, stale, disconnected
                                and conflicting rows and the last successful
                                synchronization; stale or disconnected data is
                                never counted as current

Everything here reads local records; nothing calls the other application.
Customer scope: callers pass ``org_ids`` (core.tenancy.accessible_org_ids;
None = every customer) and every row outside it is invisible.
"""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import audit_log

# --- certificate and compatibility (dashboard) ---------------------------------------------------


def certificate(conn, now=None) -> dict:
    """{'state': unknown | ok | warning | expired, 'not_after', 'days_left', 'checked_at'}.
    Unknown when no diagnostics run observed an expiry: never shown as valid."""
    from .diagnostics import CERT_WARN_DAYS
    if conn.cert_not_after is None:
        return {'state': 'unknown', 'label': 'Not checked yet (run Diagnostics)', 'not_after': None,
                'days_left': None, 'checked_at': None}
    now = now or timezone.now()
    days = int((conn.cert_not_after - now).total_seconds() // 86400)
    if conn.cert_not_after <= now:
        state, label = 'expired', 'Expired'
    elif days < CERT_WARN_DAYS:
        state, label = 'warning', f'Expires in {days} day{"s" if days != 1 else ""}'
    else:
        state, label = 'ok', f'{days} days left'
    return {'state': state, 'label': label, 'not_after': conn.cert_not_after, 'days_left': days,
            'checked_at': conn.cert_checked_at, 'warn_days': CERT_WARN_DAYS}


def compatibility(conn) -> dict:
    """Protocol version, negotiated extensions and the SDK in use here. The
    other application does not report its SDK version in discovery, so it
    is shown as not reported rather than guessed."""
    import agit8or_connect as sdk

    from . import directory, profiles
    negotiated = sorted((conn.negotiated_extensions or {}).items())
    ours = dict(directory.OUR_EXTENSIONS, **profiles.OUR_EXTENSIONS)
    protocol_ok = str(conn.remote_protocol_version or '') in sdk.SUPPORTED_VERSIONS
    expected = profiles.PROFILE_BY_APP.get(profiles.peer_app(conn))
    missing = [expected] if expected and (conn.negotiated_extensions or {}).get(expected) != 1 else []
    if not protocol_ok:
        state, label = 'incompatible', f'Protocol {conn.remote_protocol_version or "?"} is not supported here'
    elif missing:
        state, label = 'limited', f'{missing[0]}/1 not negotiated: status profiles are not received'
    else:
        state, label = 'compatible', 'Compatible'
    return {'state': state, 'label': label, 'protocol': conn.remote_protocol_version, 'protocol_ok': protocol_ok,
            'extensions': negotiated, 'missing': missing, 'offered_here': sorted(ours),
            'sdk_version': sdk.__version__, 'protocol_revision': sdk.PROTOCOL_REVISION,
            'peer_sdk_version': None}


# --- conflicts ---------------------------------------------------------------------------------


class Refused(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def conflicts(conn, org_ids=None, view='open'):
    from .models import SyncConflict
    qs = SyncConflict.objects.filter(connection=conn).select_related('organization', 'resolved_by')
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    if view == 'open':
        qs = qs.filter(resolved_at__isnull=True)
    elif view == 'resolved':
        qs = qs.filter(resolved_at__isnull=False)
    return qs.order_by('-created_at')


def conflict_for(conn, pk, org_ids=None):
    """One conflict of this connection inside the viewer's customers, or None."""
    return conflicts(conn, org_ids, view='all').filter(pk=pk).first()


def local_snapshot(conflict) -> dict:
    """What Clientst0r holds now for a revision conflict's subject (the applied data)."""
    from .models import ProfileIncident, ProfileState
    if conflict.kind != conflict.KIND_REVISION:
        return {}
    if conflict.event_type.startswith('alert.'):
        inc = ProfileIncident.objects.filter(connection_id=conflict.connection_id,
                                             organization_id=conflict.organization_id,
                                             incident_id=conflict.subject_id).first()
        return dict(inc.data or {}) if inc else {}
    st = ProfileState.objects.filter(connection_id=conflict.connection_id, organization_id=conflict.organization_id,
                                     schema=conflict.schema, subject_id=conflict.subject_id).first()
    return dict(st.data or {}) if st else {}


def resolve(conflict_pk, resolution, user, note='') -> str:
    """Resolve one open conflict; returns a message. Raises Refused (nothing changed)."""
    from .models import SyncConflict
    if resolution not in dict(SyncConflict.RESOLUTIONS):
        raise Refused('invalid', 'Choose keep local, accept the other application\'s value, or dismiss.')
    with transaction.atomic():
        c = SyncConflict.objects.select_for_update().select_related('connection').filter(pk=conflict_pk).first()
        if c is None or c.resolved_at is not None:
            raise Refused('resolved', 'This conflict was already resolved.')
        if resolution == SyncConflict.ACCEPT_PEER:
            _accept_peer(c, user)
        elif resolution == SyncConflict.KEEP_LOCAL and c.kind == SyncConflict.KIND_FIELD:
            from . import msp_contracts
            msp_contracts.keep_local(c)
        c.resolution, c.resolved_at, c.resolved_by = resolution, timezone.now(), user
        c.resolution_note = (note or '')[:300]
        c.save(update_fields=['resolution', 'resolved_at', 'resolved_by', 'resolution_note'])
        audit_log.record('sync_conflict.resolved', resolution, connection=c.connection, user=user,
                         detail={'conflict': c.pk, 'kind': c.kind, 'organization_id': c.organization_id,
                                 'schema': c.schema, 'subject': c.subject_id, 'field': c.field,
                                 'revision': c.revision})
    return {SyncConflict.KEEP_LOCAL: 'Kept the value in Clientst0r.',
            SyncConflict.ACCEPT_PEER: 'Took the other application\'s value.',
            SyncConflict.DISMISSED: 'Conflict dismissed; nothing changed.'}[resolution]


def _active_grant(c):
    from .models import Connection, TenantGrant
    conn = Connection.objects.select_for_update().get(pk=c.connection_id)
    if conn.state != Connection.ACTIVE:
        raise Refused('inactive', 'The connection is not active: only keep local or dismiss is possible.')
    grant = TenantGrant.objects.filter(connection=conn, organization_id=c.organization_id, active=True).first()
    if grant is None or 'events:publish' not in (grant.scopes or []):
        raise Refused('not_granted', 'The customer is no longer granted on this connection: only keep local or '
                                     'dismiss is possible.')
    return conn, grant


def _accept_peer(c, user):
    from .models import SyncConflict
    conn, grant = _active_grant(c)
    if c.kind == SyncConflict.KIND_FIELD:
        from . import msp_contracts
        msp_contracts.accept_peer(c, user)
        return
    _accept_revision(c, conn, grant)


def _accept_revision(c, conn, grant):
    """Apply the data that was not applied, if it is still the latest revision."""
    from . import profiles
    from .models import SyncCursor
    if not c.peer_data or not c.payload_hash:
        raise Refused('no_data', 'This conflict was recorded before the other application\'s data was kept; '
                                 'keep local or dismiss it.')
    cursor = SyncCursor.objects.select_for_update().filter(subject_key=c.subject_key).first()
    if cursor is None or cursor.revision != c.revision:
        raise Refused('superseded', 'A newer revision arrived since: this conflict is out of date. Dismiss it.')
    pid = profiles.profile_id(conn)
    if pid is None:
        raise Refused('not_negotiated', 'The status profile is no longer negotiated on this connection.')
    if cursor.payload_hash != c.payload_hash:
        profiles.apply_domain(conn, grant, {'type': c.event_type, 'data': dict(c.peer_data),
                                            'revision': c.revision, 'profile': pid})
        SyncCursor.objects.filter(subject_key=c.subject_key).update(payload_hash=c.payload_hash)


# --- device and backup subjects ↔ local records ------------------------------------------------

LINKABLE = {'rem0te.device.health/1': 'device', 'st0r.backup.health/1': 'backup'}


def subjects(conn, org_ids=None):
    from .models import ProfileState
    qs = ProfileState.objects.filter(connection=conn, schema__in=LINKABLE).select_related(
        'organization', 'asset', 'rmm_device', 'protected_system', 'linked_by')
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    return qs.order_by('organization__name', 'schema', 'subject_id')


def _serial(value) -> str:
    return str(value or '').strip()[:255]


def _add(out, seen, **s):
    key = (s.get('asset_id'), s.get('rmm_device_id'), s.get('protected_system_id'))
    if key in seen:
        return
    seen.add(key)
    out.append(s)


def _assets_by_serial(org_id, serial):
    from assets.models import Asset
    if not serial:
        return []
    return list(Asset.objects.filter(organization_id=org_id, serial_number__iexact=serial)[:3])


def _device_suggestions(state, out, seen):
    from integrations.models import RMMDevice
    devices = (RMMDevice.objects.filter(organization_id=state.organization_id, external_id=state.subject_id,
                                        connection__provider_type='rem0te')
               .select_related('linked_asset')[:5])
    for d in devices:
        linked = d.linked_asset if d.linked_asset and d.linked_asset.organization_id == state.organization_id \
            else None
        found = [(linked, 'same Rem0te device id')] if linked else \
            [(a, 'Rem0te device id, then the same serial number')
             for a in _assets_by_serial(state.organization_id, _serial(d.serial_number))]
        for a, why in found or [(None, 'same Rem0te device id (no asset yet)')]:
            _add(out, seen, asset_id=a.pk if a else None, asset_name=a.name if a else '', rmm_device_id=d.pk,
                 rmm_device_name=d.device_name, why=why)


def _backup_suggestions(state, out, seen):
    from backup_monitoring.models import ProtectedSystem
    systems = (ProtectedSystem.objects.filter(customer_id=state.organization_id, external_id=state.subject_id)
               .select_related('asset')[:5])
    for p in systems:
        linked = p.asset if p.asset and p.asset.organization_id == state.organization_id else None
        found = [(linked, 'same backup client id')] if linked else \
            [(a, 'backup client id, then the same serial number')
             for a in _assets_by_serial(state.organization_id, _serial(p.serial_number))]
        for a, why in found or [(None, 'same backup client id (no asset yet)')]:
            _add(out, seen, asset_id=a.pk if a else None, asset_name=a.name if a else '', protected_system_id=p.pk,
                 protected_system_name=p.name, why=why)


def suggestions(state) -> list:
    """Possible local matches for one reported subject, by external id or
    serial number only. A name is never used. Suggestions only: nothing is
    linked until an administrator confirms."""
    out, seen = [], set()
    kind = LINKABLE.get(state.schema)
    if kind == 'device':
        _device_suggestions(state, out, seen)
    elif kind == 'backup':
        _backup_suggestions(state, out, seen)
    serial = _serial((state.data or {}).get('serial_number'))
    for a in _assets_by_serial(state.organization_id, serial):
        _add(out, seen, asset_id=a.pk, asset_name=a.name, why='same serial number')
    return out[:5]


def _target(model, pk, org_field, org_id, what):
    if not pk:
        return None
    obj = model.objects.filter(pk=pk).first()
    if obj is None or getattr(obj, org_field) != org_id:
        # Another customer's record is indistinguishable from a missing one.
        raise Refused('not_found', f'No such {what} for this customer.')
    return obj


def _link_targets(org, asset_id, rmm_device_id, protected_system_id):
    """(asset, device, backup client), each of customer ``org`` or refused."""
    from assets.models import Asset
    from backup_monitoring.models import ProtectedSystem
    from integrations.models import RMMDevice
    device = _target(RMMDevice, rmm_device_id, 'organization_id', org, 'device')
    system = _target(ProtectedSystem, protected_system_id, 'customer_id', org, 'backup client')
    asset = _target(Asset, asset_id, 'organization_id', org, 'asset')
    if asset is None:
        asset = next((x for x in (getattr(device, 'linked_asset', None), getattr(system, 'asset', None))
                      if x is not None and x.organization_id == org), None)
    if asset is None and device is None and system is None:
        raise Refused('nothing', 'Choose an asset, device or backup client to link.')
    return asset, device, system


def confirm_link(state_pk, user, *, asset_id=None, rmm_device_id=None, protected_system_id=None, org_ids=None):
    """Link one subject to records of the same customer. Returns the row."""
    from .models import ProfileState
    with transaction.atomic():
        st = ProfileState.objects.select_for_update().filter(pk=state_pk, schema__in=LINKABLE).first()
        if st is None or (org_ids is not None and st.organization_id not in org_ids):
            raise Refused('not_found', 'No such reported device or backup client.')
        org = st.organization_id
        asset, device, system = _link_targets(org, asset_id, rmm_device_id, protected_system_id)
        st.asset, st.rmm_device, st.protected_system = asset, device, system
        st.link_status, st.linked_by, st.linked_at = ProfileState.LINK_CONFIRMED, user, timezone.now()
        st.link_reason = 'Linked by an administrator'
        st.save(update_fields=['asset', 'rmm_device', 'protected_system', 'link_status', 'linked_by', 'linked_at',
                               'link_reason'])
        audit_log.record('profile_subject.linked', 'ok', connection=st.connection, user=user,
                         detail={'state': st.pk, 'schema': st.schema, 'subject': st.subject_id,
                                 'organization_id': org, 'asset': getattr(asset, 'pk', None),
                                 'rmm_device': getattr(device, 'pk', None),
                                 'protected_system': getattr(system, 'pk', None)})
    return st


def leave_unlinked(state_pk, user, org_ids=None):
    from .models import ProfileState
    with transaction.atomic():
        st = ProfileState.objects.select_for_update().filter(pk=state_pk, schema__in=LINKABLE).first()
        if st is None or (org_ids is not None and st.organization_id not in org_ids):
            raise Refused('not_found', 'No such reported device or backup client.')
        st.asset = st.rmm_device = st.protected_system = None
        st.link_status, st.linked_by, st.linked_at = ProfileState.LINK_REJECTED, user, timezone.now()
        st.link_reason = 'Left unlinked by an administrator'
        st.save(update_fields=['asset', 'rmm_device', 'protected_system', 'link_status', 'linked_by', 'linked_at',
                               'link_reason'])
        audit_log.record('profile_subject.unlinked', 'ok', connection=st.connection, user=user,
                         detail={'state': st.pk, 'schema': st.schema, 'subject': st.subject_id,
                                 'organization_id': st.organization_id})
    return st


def asset_subjects(asset):
    """Every confirmed reported subject (endpoint, backup) of one asset."""
    from .models import ProfileState
    return ProfileState.objects.filter(asset=asset, organization_id=asset.organization_id,
                                       link_status=ProfileState.LINK_CONFIRMED).select_related('connection')


def asset_panel(user, asset) -> list:
    """Rows for the asset page: each confirmed reported subject with its
    state and freshness (current / stale / disconnected). Empty while Connect
    is off or for users without view_app_connections."""
    from accounts.permission_utils import user_has_perm

    from . import catalog, identity
    from .models import Connection, TenantGrant
    if not identity.enabled() or not user_has_perm(user, 'view_app_connections'):
        return []
    rows, now = [], timezone.now()
    states = list(asset_subjects(asset))
    granted = set(TenantGrant.objects.filter(connection_id__in={s.connection_id for s in states}, active=True,
                                             organization_id=asset.organization_id)
                  .values_list('connection_id', flat=True))
    for st in states:
        status = row_status(st, st.connection.state == Connection.ACTIVE,
                            {st.organization_id} if st.connection_id in granted else set(), now)
        rows.append({'state': st, 'status': status, 'kind': LINKABLE.get(st.schema, ''),
                     'app': catalog.app_type_label(st.connection.remote_app_type)})
    return rows


# --- reconciliation ------------------------------------------------------------------------------

STATUSES = ('current', 'stale', 'disconnected')
# How old an observation may be before it is stale. Device, firewall and
# backup thresholds are the hub's (connect/hub.py); posture and drift are
# assessments, reported far less often.
_ASSESSMENTS = {'opnmgr.security.posture/1', 'opnmgr.config.drift/1'}


def stale_after(schema) -> timedelta:
    from . import hub
    if schema == 'st0r.backup.health/1':
        return hub.STALE_AFTER['backup']
    if schema in _ASSESSMENTS:
        return hub.STALE_AFTER['backup']
    return hub.STALE_AFTER['device']


def row_status(state, active, granted, now) -> str:
    """current | stale | disconnected. Never current without a fresh
    observation from an active connection whose customer is still granted."""
    if not active or state.organization_id not in granted:
        return 'disconnected'
    if state.observed_at is None or now - state.observed_at > stale_after(state.schema):
        return 'stale'
    return 'current'


def _states(conn, org_ids):
    from .models import ProfileState
    qs = ProfileState.objects.filter(connection=conn).select_related('organization', 'asset')
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    return qs.order_by('schema', 'organization__name', 'subject_id')


def _open_conflict_subjects(conn, org_ids):
    qs = conflicts(conn, org_ids, view='open').filter(kind='revision')
    return {(c['schema'], c['subject_id']) for c in qs.values('schema', 'subject_id')}


def _granted(conn):
    from .models import TenantGrant
    return set(TenantGrant.objects.filter(connection=conn, active=True).values_list('organization_id', flat=True))


def subject_rows(conn, org_ids=None, now=None):
    """One dict per reported subject (the CSV export)."""
    from .models import Connection
    now = now or timezone.now()
    active, granted = conn.state == Connection.ACTIVE, _granted(conn)
    open_subjects = _open_conflict_subjects(conn, org_ids)
    for st in _states(conn, org_ids):
        yield {'state': st, 'status': row_status(st, active, granted, now),
               'conflict': (st.schema, st.subject_id) in open_subjects}


def report(conn, org_ids=None, now=None) -> dict:
    """Counts per schema and overall, last successful synchronization."""
    from django.db.models import Max

    from .models import Connection
    per, totals = {}, dict.fromkeys(STATUSES + ('conflicting', 'total'), 0)
    for r in subject_rows(conn, org_ids, now):
        row = per.setdefault(r['state'].schema, dict.fromkeys(STATUSES + ('conflicting', 'total'), 0))
        for bucket in (row, totals):
            bucket[r['status']] += 1
            bucket['total'] += 1
            bucket['conflicting'] += 1 if r['conflict'] else 0
    open_conflicts = conflicts(conn, org_ids, view='open').count()
    received = _states(conn, org_ids).aggregate(last=Max('received_at'))['last']
    if conn.state != Connection.ACTIVE:
        overall = 'disconnected'
    elif open_conflicts:
        overall = 'conflicts'
    elif totals['stale'] or totals['disconnected']:
        overall = 'stale'
    elif totals['total']:
        overall = 'current'
    else:
        overall = 'not_reported'
    return {'schemas': sorted(per.items()), 'totals': totals, 'open_conflicts': open_conflicts,
            'last_success_at': conn.last_success_at, 'last_received_at': received, 'overall': overall,
            'connection_active': conn.state == Connection.ACTIVE}


CSV_HEADER = ['customer', 'schema', 'subject', 'reported state', 'status', 'observed at', 'received at', 'revision',
              'open conflict', 'linked asset']


def csv_rows(conn, org_ids=None, now=None):
    yield CSV_HEADER
    for r in subject_rows(conn, org_ids, now):
        st = r['state']
        yield [
            st.organization.name, st.schema, st.subject_id, st.state, r['status'],
            st.observed_at.isoformat() if st.observed_at else '', st.received_at.isoformat(), st.revision,
            'yes' if r['conflict'] else 'no',
            st.asset.name if st.asset_id and st.link_status == 'confirmed' else '']
