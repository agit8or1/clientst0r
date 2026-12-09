"""Who may see synced RMM data (devices, software, alerts, device maps and
every count or summary built from them) — the one rule for every surface.

    rmm_scope(user, action='device.view') -> RMMScope
    scope.q(prefix='')            Q for RMMDevice rows (prefix 'device__' for
                                  RMMAlert / RMMSoftware rows)
    scope_devices(qs, user, within=None)
    scope_device_rows(qs, user, within=None)   alerts / software
    can_see_rmm_data(user, organization)

A device is visible to `user` when ALL of these hold:

  * the user is an active MSP technician (customer users never see RMM data,
    whatever their role says) and not under containment;
  * the device's customer is settled: organization set and ownership
    "resolved". An unresolved or moved device belongs to no customer: it is
    never listed, counted or mapped for anyone here (the ownership review
    queue is its only page, and only for technicians who reach every
    customer);
  * a device of a single-customer connection belongs to that connection's
    customer (rmm_permissions' tenant step);
  * the customer is reached by one of
      - an `integrations_view` grant with record scope "organization"
        (accounts.scope.grants_for: memberships cover their subsidiaries,
        a global role covers the technician's client scope, access groups
        their customers). A grant limited to assigned / own records covers
        no device (devices have no owner or assignee);
      - a live technician-access assignment there (own or a group's),
        which is how RMM tier technicians see devices (rmm_permissions
        `device.view`, legacy:assignment / tier grants);
  * and nothing blocks it there: no live explicit deny of '*' and no live
    deny override of the action (or '*') for this technician, their global
    role or everyone — at this customer, at a parent customer of it, or at
    every customer.

Everything is computed from the current rows on each request (memoised for
the request only, tech_access.request_cache, dropped by any write to a rule
row), so a revoked grant, a new deny or a containment applies on the next
request. Callers filter BEFORE counting or aggregating.

The object-level check for a single device is still
rmm_permissions.decision.can(user, org, 'device.view', device=...), which
applies the same blocks (integrations.views._refuse_blocked_device).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

from django.db.models import F, Q

ACTION_VIEW_DEVICES = 'device.view'
ACTION_VIEW_ALERTS = 'alert.view'


@dataclass(frozen=True)
class RMMScope:
    # None = every customer; otherwise the customers reached.
    allow: Optional[frozenset]
    # Customers blocked for this technician (deny overrides, explicit denies;
    # subsidiaries of a blocked customer included).
    deny: frozenset = frozenset()
    nothing: bool = False

    @property
    def is_global(self) -> bool:
        """Reaches every customer with nothing blocked."""
        return not self.nothing and self.allow is None and not self.deny

    @property
    def empty(self) -> bool:
        return self.nothing or (self.allow is not None and not (self.allow - self.deny))

    def covers(self, org_id) -> bool:
        if self.nothing or org_id is None:
            return False
        org_id = getattr(org_id, 'pk', org_id)
        return org_id not in self.deny and (self.allow is None or org_id in self.allow)

    def reaches_any(self, within: Iterable[int]) -> bool:
        """Covers at least one of `within` (a customer and its subsidiaries)."""
        return any(self.covers(i) for i in within)

    def org_ids(self, within: Optional[Iterable[int]] = None):
        """The customers covered, intersected with `within` (None = all);
        None only when every customer is covered and `within` is None."""
        if self.nothing:
            return set()
        if self.allow is None and within is None:
            if not self.deny:
                return None
            from core.models import Organization
            return set(Organization.objects.exclude(pk__in=self.deny).values_list('pk', flat=True))
        ids = set(within) if within is not None else set(self.allow)
        if self.allow is not None:
            ids &= self.allow
        return ids - self.deny

    def org_q(self, field: str = 'organization') -> Q:
        """Q on any row's customer field: the customers covered (for rows
        derived from RMM data that keep their own customer, e.g. projected
        events)."""
        if self.nothing:
            return Q(pk__in=[])
        q = Q(**{f'{field}__isnull': False})
        if self.allow is not None:
            q &= Q(**{f'{field}_id__in': list(self.allow)})
        if self.deny:
            q &= ~Q(**{f'{field}_id__in': list(self.deny)})
        return q

    def q(self, prefix: str = '', within: Optional[Iterable[int]] = None) -> Q:
        """Q for RMMDevice rows (prefix '' ) or rows hanging off a device
        (prefix 'device__')."""
        if self.nothing:
            return Q(pk__in=[])
        from .models import RMMConnection, RMMDevice
        p = prefix
        q = Q(**{f'{p}organization__isnull': False, f'{p}ownership_status': RMMDevice.OWNERSHIP_RESOLVED})
        # A single-customer connection's devices belong to its own customer.
        q &= ~(Q(**{f'{p}connection__customer_scope': RMMConnection.CUSTOMER_SCOPE_SINGLE,
                    f'{p}connection__organization__isnull': False})
               & ~Q(**{f'{p}connection__organization_id': F(f'{p}organization_id')}))
        if within is not None:
            q &= Q(**{f'{p}organization_id__in': list(within)})
        if self.allow is not None:
            q &= Q(**{f'{p}organization_id__in': list(self.allow)})
        if self.deny:
            q &= ~Q(**{f'{p}organization_id__in': list(self.deny)})
        return q


NOTHING = RMMScope(allow=frozenset(), nothing=True)


def _active_staff(user) -> bool:
    from psa.visibility import is_msp_staff
    return bool(user is not None and getattr(user, 'is_authenticated', False)
                and getattr(user, 'is_active', False) and is_msp_staff(user))


def _assignment_org_ids(user, now):
    from tech_access.models import AccessAssignment
    return set(AccessAssignment.objects.live(now)
               .filter(Q(user=user) | Q(group__members=user))
               .values_list('organization_id', flat=True))


def _block_rows(user):
    """(contained, explicit '*' deny org ids, deny overrides of any RMM view
    action) for `user` — one query in the usual case where none exists; the
    rows are read only when one does. Memoised per request, shared by the
    device and alert scopes."""
    from django.contrib.auth import get_user_model
    from django.db.models import Exists, OuterRef
    from django.utils import timezone
    from rmm_permissions.models import RMMPermissionOverride
    from tech_access.models import Containment, ExplicitDeny

    def read():
        now = timezone.now()
        live = Q(expires_at__isnull=True) | Q(expires_at__gt=now)
        overrides = RMMPermissionOverride.objects.live(now).filter(
            effect=RMMPermissionOverride.DENY, action__in=(ACTION_VIEW_DEVICES, ACTION_VIEW_ALERTS, '*'))
        flags = (get_user_model().objects.filter(pk=user.pk).annotate(
            contained=Exists(Containment.objects.filter(user=OuterRef('pk'), lifted_at__isnull=True)),
            denied=Exists(ExplicitDeny.objects.filter(live, user=OuterRef('pk'), capability='*')),
            overridden=Exists(overrides),
        ).values('contained', 'denied', 'overridden').first()) or {}
        denies = (list(ExplicitDeny.objects.filter(live, user=user, capability='*')
                       .values_list('organization_id', flat=True)) if flags.get('denied') else [])
        rows = list(overrides) if flags.get('overridden') else []
        return bool(flags.get('contained')), denies, rows
    from tech_access import request_cache
    return request_cache.memo(('rmm_blocks', user.pk), read)


def _compute(user, action) -> RMMScope:
    from django.utils import timezone

    if not _active_staff(user):
        return NOTHING
    contained, denies, overrides = _block_rows(user)
    if contained:
        return NOTHING
    now = timezone.now()

    # --- blocks ---------------------------------------------------------------
    blocked = set()
    for org_id in denies:
        if org_id is None:
            return NOTHING
        blocked.add(org_id)
    if overrides:
        from rmm_permissions.decision import global_role
        role_id = getattr(global_role(user), 'pk', None)
        for o in overrides:
            if o.action not in (action, ACTION_VIEW_DEVICES, '*') or not o.matches(user, role_id):
                continue
            if o.organization_id is None:
                return NOTHING
            blocked.add(o.organization_id)
    deny = set()
    if blocked:
        from core.utils import descendant_org_ids
        for org_id in blocked:
            deny |= descendant_org_ids(org_id)

    # --- reach ----------------------------------------------------------------
    from accounts.scope import ORGANIZATION, grants_for
    allow = set()
    for g in grants_for(user, 'integrations_view'):
        if g.record_scope != ORGANIZATION:
            continue
        if g.org_ids is None:
            allow = None
            break
        allow |= set(g.org_ids)
    if allow is not None:
        allow |= _assignment_org_ids(user, now)
    return RMMScope(allow=None if allow is None else frozenset(allow), deny=frozenset(deny))


def rmm_scope(user, action: str = ACTION_VIEW_DEVICES) -> RMMScope:
    """The RMM data `user` may see, memoised for the current request only."""
    pk = getattr(user, 'pk', None)
    if pk is None:
        return _compute(user, action)
    from tech_access import request_cache
    return request_cache.memo(('rmm_scope', pk, action), lambda: _compute(user, action))


def scope_devices(qs, user, within=None, action: str = ACTION_VIEW_DEVICES):
    """RMMDevice queryset narrowed to what `user` may see (and to `within`
    customer ids when given, e.g. the selected customer and its subsidiaries)."""
    return qs.filter(rmm_scope(user, action).q('', within))


def scope_device_rows(qs, user, within=None, action: str = ACTION_VIEW_DEVICES):
    """RMMAlert / RMMSoftware queryset narrowed through the row's device (the
    device's customer decides, never the row's own stored organization)."""
    return qs.filter(rmm_scope(user, action).q('device__', within))


def can_see_rmm_data(user, organization) -> bool:
    """Whether `user` may see RMM data of `organization` at all (asset and
    ticket pages, the device workspace). Same rule as the lists."""
    if organization is None or getattr(organization, 'pk', None) is None:
        return False
    return rmm_scope(user).covers(organization.pk)


def can_see_device(user, device) -> bool:
    """Object-level form of the list rule for one RMMDevice."""
    if device is None or not device.is_exposed:
        return False
    conn = getattr(device, 'connection', None)
    if conn is not None and conn.is_single_customer and conn.organization_id != device.organization_id:
        return False
    return rmm_scope(user).covers(device.organization_id)
