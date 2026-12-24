"""109.1 Tenant inventory sync: structured rows with history.

sync_tenant(conn) reads a customer-owned connection's tenant through the READ
app registration (GET only, integrations.m365_tenant.fetch) and:

* upserts users (incl. guests), groups and direct memberships by Graph id,
  logging every added / removed / changed field as an M365TenantChange;
* reconciles a collection only when its read succeeded: a failed read keeps
  the rows of the last good read and the section's last good read time;
* links licences through licensing (licensing.sync.sync_m365_connection,
  the existing subscription and assignment records), never a copy;
* records a snapshot with each section's availability, the security posture
  (Conditional Access, security defaults, Secure Score) for drift, and open
  service-health issues; drift against the previous snapshot is logged.

Platform-owned connections (no customer) are refused: every inventory row
belongs to one customer. The first read is the baseline (no change rows).
"""
from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import fetch

log = logging.getLogger('integrations.m365_tenant')

USER_FIELDS = ('user_principal_name', 'display_name', 'mail', 'user_type', 'account_enabled', 'job_title',
               'department', 'assigned_sku_ids')
GROUP_FIELDS = ('display_name', 'mail', 'group_types', 'security_enabled', 'mail_enabled', 'is_team', 'dynamic')


class TenantInventoryError(Exception):
    pass


def _dt(value):
    return parse_datetime(value) if isinstance(value, str) and value else None


def provider_for(conn):
    from integrations.providers.m365 import M365Provider
    creds = conn.get_credentials() or {}
    if not (conn.tenant_id and creds.get('client_id') and creds.get('client_secret')):
        raise TenantInventoryError('The connection has no stored app registration.')
    return M365Provider(conn.tenant_id, creds['client_id'], creds['client_secret'])


# -- users -------------------------------------------------------------------

def _str(row, key, limit):
    return str(row.get(key) or '')[:limit]


def _bool(value):
    return value if isinstance(value, bool) else None


def _sku_ids(row):
    lics = [lic for lic in row.get('assignedLicenses') or [] if isinstance(lic, dict)]
    return sorted(str(lic['skuId']).lower() for lic in lics if lic.get('skuId'))


def _user_values(row, sign_in_ok):
    values = {
        'user_principal_name': _str(row, 'userPrincipalName', 320), 'display_name': _str(row, 'displayName', 255),
        'mail': _str(row, 'mail', 320), 'user_type': _str(row, 'userType', 20),
        'account_enabled': _bool(row.get('accountEnabled')), 'job_title': _str(row, 'jobTitle', 255),
        'department': _str(row, 'department', 255), 'assigned_sku_ids': _sku_ids(row),
        'created_in_tenant_at': _dt(row.get('createdDateTime')),
    }
    if sign_in_ok:
        values['last_sign_in_at'] = _dt((row.get('signInActivity') or {}).get('lastSignInDateTime'))
        values['sign_in_known'] = True
    return values


class _Log:
    """Collects change rows for one snapshot (written in bulk)."""

    def __init__(self, conn, baseline):
        self.conn, self.baseline, self.rows = conn, baseline, []

    def add(self, kind, change, object_id, label, fields=None):
        if self.baseline:
            return
        from integrations.models import M365TenantChange
        self.rows.append(M365TenantChange(organization_id=self.conn.organization_id, connection=self.conn,
                                          kind=kind, change=change, object_id=str(object_id)[:128],
                                          label=str(label)[:320], fields=fields or {}))

    def save(self, snapshot):
        from integrations.models import M365TenantChange
        for r in self.rows:
            r.snapshot, r.at = snapshot, snapshot.taken_at
        M365TenantChange.objects.bulk_create(self.rows)
        return len(self.rows)


def _diff(obj, values, names):
    out = {}
    for name in names:
        before, after = getattr(obj, name), values.get(name)
        if name in values and before != after:
            out[name] = [_jsonable(before), _jsonable(after)]
    return out


def _jsonable(v):
    return v.isoformat() if hasattr(v, 'isoformat') else v


def _update_row(obj, values, names, now):
    """Apply `values` to an existing row; returns the changed fields."""
    delta = _diff(obj, values, names)
    if obj.removed_at is not None:
        delta['removed_at'] = [_jsonable(obj.removed_at), None]
    for k, v in values.items():
        setattr(obj, k, v)
    obj.last_seen_at, obj.removed_at = now, None
    obj.save()
    return delta


def _upsert(model, conn, rows, values_fn, kind, label_fn, names, changes, now):
    """Upsert `rows` keyed by Graph id; mark the missing ones removed."""
    existing = {o.object_id: o for o in model.objects.filter(connection=conn)}
    seen = set()
    for row in rows:
        oid = str(row.get('id') or '')
        if not oid:
            continue
        seen.add(oid)
        values = values_fn(row)
        obj = existing.get(oid)
        if obj is None:
            model.objects.create(organization_id=conn.organization_id, connection=conn, object_id=oid,
                                 first_seen_at=now, last_seen_at=now, **values)
            changes.add(kind, 'added', oid, label_fn(values))
            continue
        delta = _update_row(obj, values, names, now)
        if delta:
            changes.add(kind, 'changed', oid, label_fn(values), delta)
    for oid, obj in existing.items():
        if oid not in seen and obj.removed_at is None:
            obj.removed_at = now
            obj.save(update_fields=['removed_at'])
            changes.add(kind, 'removed', oid, str(obj))
    return len(seen)


def _sync_users(conn, section, sign_in, changes, now):
    from integrations.models import M365TenantUser
    return _upsert(M365TenantUser, conn, section.value, lambda r: _user_values(r, sign_in.ok), 'user',
                   lambda v: v['user_principal_name'], USER_FIELDS, changes, now)


def _mfa_of(row):
    if row is None:
        return None, [], None
    return bool(row.get('isMfaRegistered')), list(row.get('methodsRegistered') or []), _bool(row.get('isAdmin'))


def _apply_mfa(conn, section):
    from integrations.models import M365TenantUser
    by_id = {str(r.get('id')): r for r in section.value or [] if isinstance(r, dict) and r.get('id')}
    updated = 0
    for u in M365TenantUser.objects.filter(connection=conn, removed_at__isnull=True):
        reg, methods, admin = _mfa_of(by_id.get(u.object_id))
        if (u.mfa_registered, u.mfa_methods, u.is_admin) != (reg, methods, admin):
            u.mfa_registered, u.mfa_methods, u.is_admin = reg, methods, admin
            u.save(update_fields=['mfa_registered', 'mfa_methods', 'is_admin'])
            updated += 1
    return updated


# -- groups and memberships ------------------------------------------------------

def _group_values(row):
    types = [str(t) for t in row.get('groupTypes') or []]
    return {
        'display_name': _str(row, 'displayName', 255), 'mail': _str(row, 'mail', 320), 'group_types': types,
        'security_enabled': _bool(row.get('securityEnabled')), 'mail_enabled': _bool(row.get('mailEnabled')),
        'is_team': 'Team' in (row.get('resourceProvisioningOptions') or []),
        'dynamic': 'DynamicMembership' in types or bool(row.get('membershipRule')),
    }


def _sync_groups(conn, section, changes, now):
    from integrations.models import M365TenantGroup
    return _upsert(M365TenantGroup, conn, section.value, _group_values, 'group', lambda v: v['display_name'],
                   GROUP_FIELDS, changes, now)


def _sync_members(conn, provider, changes, now):
    """Direct members of each current group (bounded). A group whose read
    failed keeps its last good members. Returns the members Section."""
    from integrations.models import M365TenantGroup
    groups = list(M365TenantGroup.objects.filter(connection=conn, removed_at__isnull=True)
                  .order_by('display_name')[:fetch.MAX_MEMBER_GROUPS])
    failed = []
    for g in groups:
        section = fetch.members(provider, g.object_id)
        if not section.ok:
            g.members_error = section.detail[:300]
            g.save(update_fields=['members_error'])
            failed.append(section)
            continue
        _reconcile_members(conn, g, section.value, changes)
        g.members_read_at, g.members_error, g.member_count = now, '', len(section.value)
        g.save(update_fields=['members_read_at', 'members_error', 'member_count'])
    if failed and len(failed) == len(groups):
        return failed[0]
    detail = f'{len(failed)} of {len(groups)} group(s) could not be read' if failed else ''
    return fetch.Section(True, len(groups) - len(failed), detail=detail)


def _member_type(row):
    t = str(row.get('@odata.type') or '')
    return t.rsplit('.', 1)[-1] if t else ''


def _reconcile_members(conn, group, rows, changes):
    from integrations.models import M365GroupMembership, M365TenantUser
    existing = {m.member_object_id: m for m in group.memberships.all()}
    by_id = {str(r['id']): r for r in rows if r.get('id')}
    ids = set(by_id)
    users = {u.object_id: u for u in M365TenantUser.objects.filter(connection=conn, object_id__in=ids)}
    for oid in sorted(ids - set(existing)):
        r = by_id[oid]
        name = _member_name(r)
        M365GroupMembership.objects.create(organization_id=conn.organization_id, group=group, member_object_id=oid,
                                           member_type=_member_type(r)[:40], member_name=name, user=users.get(oid))
        changes.add('membership', 'added', f'{group.object_id}/{oid}', f'{name} in {group.display_name}')
    _drop_members(group, [m for oid, m in existing.items() if oid not in ids], changes)


def _member_name(row):
    return str(row.get('userPrincipalName') or row.get('displayName') or '')[:320]


def _drop_members(group, gone, changes):
    from integrations.models import M365GroupMembership
    for m in gone:
        changes.add('membership', 'removed', f'{group.object_id}/{m.member_object_id}',
                    f'{m.member_name or m.member_object_id} in {group.display_name}')
    if gone:
        M365GroupMembership.objects.filter(pk__in=[m.pk for m in gone]).delete()


# -- security posture and drift ------------------------------------------------------

def _ca_rows(value):
    return sorted(({'id': str(p.get('id') or p.get('displayName') or ''), 'name': p.get('displayName') or '',
                    'state': p.get('state') or '', 'modified': p.get('modifiedDateTime') or ''}
                   for p in value or [] if isinstance(p, dict)), key=lambda p: p['id'])


def security_of(sections, previous):
    """The posture for this snapshot; a section that failed carries the
    previous value forward (marked stale)."""
    prev = (previous.security if previous is not None else {}) or {}
    out, stale = {}, []
    for key, conv in (('ca_policies', _ca_rows), ('security_defaults', lambda v: v), ('secure_score', lambda v: v)):
        s = sections[key]
        if s.ok:
            out[key] = conv(s.value)
        elif key in prev:
            out[key] = prev[key]
            stale.append(key)
    out['stale'] = stale
    return out


def drift(changes, before, after):
    """Log Conditional Access, security defaults and Secure Score drift."""
    if before is None:
        return
    b, a = before.security or {}, after
    fresh = [k for k in ('ca_policies', 'security_defaults') if k in b and k in a and k not in a.get('stale', [])]
    if 'ca_policies' in fresh:
        _ca_drift(changes, b['ca_policies'], a['ca_policies'])
    if 'security_defaults' in fresh and b['security_defaults'] != a['security_defaults']:
        changes.add('security_defaults', 'changed', 'securityDefaults', 'Security defaults',
                    {'isEnabled': [b['security_defaults'], a['security_defaults']]})
    _score_drift(changes, b, a)


def _score_drift(changes, b, a):
    old = (b.get('secure_score') or {}).get('current')
    new = (a.get('secure_score') or {}).get('current')
    if old is not None and new is not None and old != new:
        changes.add('secure_score', 'changed', 'secureScore', 'Secure Score',
                    {'currentScore': [old, new], 'delta': [None, round(float(new) - float(old), 2)]})


def _ca_drift(changes, before, after):
    b = {p['id']: p for p in before}
    a = {p['id']: p for p in after}
    for pid, p in a.items():
        if pid not in b:
            changes.add('ca_policy', 'added', pid, p['name'], {'state': [None, p['state']]})
            continue
        delta = {k: [b[pid].get(k), p.get(k)] for k in ('name', 'state', 'modified') if b[pid].get(k) != p.get(k)}
        if delta:
            changes.add('ca_policy', 'changed', pid, p['name'], delta)
    for pid, p in b.items():
        if pid not in a:
            changes.add('ca_policy', 'removed', pid, p['name'])


# -- availability, licences and the run ------------------------------------------------

def _availability(sections, previous, now):
    prev = (previous.availability if previous is not None else {}) or {}
    out = {}
    for key, s in sections.items():
        last_good = now.isoformat() if s.ok else (prev.get(key) or {}).get('read_at')
        out[key] = {'state': s.state if not s.ok else 'ok', 'detail': s.detail, 'read_at': last_good}
    return out


def _licences(conn, provider):
    from licensing.sync import sync_m365_connection
    try:
        result = sync_m365_connection(conn, provider=provider)
    except Exception as exc:   # noqa: BLE001 - recorded as the licences section
        return fetch.failure('licences', exc)
    if result.errors:
        return fetch.Section(False, state='error', detail='read failed (see Licences)')
    return fetch.Section(True, result.created + result.updated)


def _snapshot_status(sections):
    if all(s.ok for s in sections.values()):
        return 'ok'
    if not any(s.ok for s in sections.values()):
        return 'failed'
    return 'partial'


def _counts(conn):
    from integrations.models import M365TenantGroup, M365TenantUser
    users = M365TenantUser.objects.filter(connection=conn, removed_at__isnull=True)
    return {'users': users.count(), 'guests': users.filter(user_type__iexact='guest').count(),
            'disabled': users.filter(account_enabled=False).count(),
            'groups': M365TenantGroup.objects.filter(connection=conn, removed_at__isnull=True).count()}


def sync_tenant(conn, provider=None, user=None):
    """Read the tenant and record a snapshot. Returns the snapshot."""
    from integrations.models import M365TenantSnapshot
    if conn.organization_id is None:
        raise TenantInventoryError("Platform-owned connection: the tenant inventory is kept for a customer's "
                                   'own connection only.')
    provider = provider or provider_for(conn)
    now = timezone.now()
    previous = M365TenantSnapshot.objects.filter(connection=conn).order_by('-taken_at', '-pk').first()
    sections = fetch.everything(provider)
    changes = _Log(conn, baseline=previous is None)
    with transaction.atomic():
        if sections['users'].ok:
            _sync_users(conn, sections['users'], sections['sign_in'], changes, now)
        if sections['mfa'].ok:
            _apply_mfa(conn, sections['mfa'])
        if sections['groups'].ok:
            _sync_groups(conn, sections['groups'], changes, now)
            sections['members'] = _sync_members(conn, provider, changes, now)
        else:
            sections['members'] = fetch.Section(False, state='unavailable', detail='groups could not be read')
    sections['licences'] = _licences(conn, provider)
    security = security_of(sections, previous)
    drift(changes, previous, security)
    health = sections['service_health'].value if sections['service_health'].ok else (
        (previous.service_health if previous is not None else {}) or {})
    snap = M365TenantSnapshot.objects.create(
        organization_id=conn.organization_id, connection=conn, taken_at=now, status=_snapshot_status(sections),
        availability=_availability(sections, previous, now), counts=_counts(conn), security=security,
        service_health=health, triggered_by=user if getattr(user, 'pk', None) else None)
    n = changes.save(snap)
    _audit(conn, snap, n, user)
    return snap


def _audit(conn, snap, n, user):
    from audit.models import AuditLog
    unavailable = sorted(k for k, v in snap.availability.items() if v.get('state') != 'ok')
    AuditLog.log(user=user if getattr(user, 'pk', None) else None, action='sync', organization=conn.organization,
                 object_type='integrations.M365TenantSnapshot', object_id=snap.pk, object_repr=str(conn)[:200],
                 description=(f'Microsoft 365 tenant inventory read ({snap.get_status_display().lower()}): '
                              f'{snap.counts.get("users", 0)} users, {snap.counts.get("groups", 0)} groups, '
                              f'{n} change(s)' + (f'; not available: {", ".join(unavailable)}' if unavailable
                                                    else ''))[:1000],
                 extra_data={'event': 'm365_tenant_sync', 'status': snap.status, 'unavailable': unavailable})
