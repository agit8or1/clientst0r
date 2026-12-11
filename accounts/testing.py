"""Test helpers for explicit grants (117.1 / 117.3).

Since inherited and implicit access were removed, an MSP technician with no
global role, membership or access group holds and reaches nothing. Test
helpers that create an ordinary technician give it `technician_role()` as an
explicit global role: every registered permission except the vault (vault
reach was already per customer for staff without a global role, v3.17.653),
the critical administration permissions (roles, organization settings,
single sign-on, ownership, integration and key configuration), organization
member and role management, ticket-routing administration and the security module
(alerts and events) - the ordinary technician the fixtures describe. Tests whose
technician is meant to be limited by a membership or an access group create
it without this role (psa.tests._base._make_msp_tech(..., explicit_role=False)).
Test-only; never imported by product code.
"""

TECHNICIAN_ROLE_NAME = 'Test technician (explicit grant)'


def technician_keys():
    from .permission_registry import CRITICAL, PERMISSIONS
    return {p.key for p in PERMISSIONS
            if not p.key.startswith(('vault_', 'routing_'))
            and p.module not in ('org', 'security') and p.sensitivity != CRITICAL}


def _technician_role(name):
    from .models import RoleTemplate
    role = RoleTemplate.objects.filter(name=name, organization__isnull=True).first()
    if role is None:
        role = RoleTemplate(name=name, organization=None, audience='internal')
        keys = technician_keys()
        for f in RoleTemplate.permission_field_names():
            setattr(role, f, f in keys)
        role.save()
    return role


def technician_role():
    """The technician role, assigned on purpose by a test."""
    return _technician_role(TECHNICIAN_ROLE_NAME)


IMPLICIT_TECHNICIAN_ROLE_NAME = 'Test technician (fixture default)'


def implicit_technician_role():
    """The same role as `technician_role`, given by psa.tests._base
    ._make_msp_tech to a technician the test did not give a role. A fixture
    that then gives that technician a customer membership or an access-group
    place means a technician limited by it (what such fixtures meant before
    117.1, when memberships reached every customer), so this default role is
    taken off again at that moment. A role a test assigned itself - including
    `technician_role()` - is never touched."""
    _connect()
    return _technician_role(IMPLICIT_TECHNICIAN_ROLE_NAME)


def _drop_default(user_ids, users=()):
    from .models import UserProfile
    dropped = set()
    for profile in UserProfile.objects.filter(user_id__in=list(user_ids),
                                              global_role_template__name=IMPLICIT_TECHNICIAN_ROLE_NAME):
        profile.global_role_template = None
        profile.save(update_fields=['global_role_template'])
        dropped.add(profile.user_id)
    # The profile cached on the test's user object is saved again with the
    # user (force_login): keep it in step.
    for user in users:
        if user is None or user.pk not in dropped:
            continue
        cached = user._state.fields_cache.get('profile')
        if cached is not None:
            cached.global_role_template = None
            cached.global_role_template_id = None


def _on_membership(sender, instance, created, **kwargs):
    if created and instance.user_id:
        _drop_default([instance.user_id], [instance._state.fields_cache.get('user')])


def _on_group_members(sender, instance, action, pk_set, reverse, **kwargs):
    if action != 'post_add':
        return
    if reverse:
        _drop_default([instance.pk], [instance])
    elif pk_set:
        _drop_default(pk_set)


_connected = False


def _connect():
    global _connected
    if _connected:
        return
    from django.db.models.signals import m2m_changed, post_save
    from tech_access.models import TechnicianGroup
    from .models import Membership
    post_save.connect(_on_membership, sender=Membership, dispatch_uid='accounts.testing.membership')
    m2m_changed.connect(_on_group_members, sender=TechnicianGroup.members.through,
                        dispatch_uid='accounts.testing.group_members')
    _connected = True


# Older name used by the fixtures.
full_access_role = technician_role


def role_like_membership(simple_role, role_template=None):
    """A global role holding what a membership with `simple_role` (and
    `role_template`) holds: how a technician whose membership used to act at
    every customer (before 117.1) is given that reach explicitly."""
    from .models import Membership, RoleTemplate
    perms = Membership(role=simple_role, role_template=role_template).get_permissions()
    name = f'Test global {simple_role}' + (f' / {role_template.name}' if role_template else '')
    role = RoleTemplate.objects.filter(name=name, organization__isnull=True).first()
    if role is None:
        role = RoleTemplate(name=name, organization=None, audience='internal')
        for f in RoleTemplate.permission_field_names():
            setattr(role, f, bool(getattr(perms, f, False)))
        role.save()
    return role


EVERY_PERMISSION_ROLE_NAME = 'Test every permission'


def every_permission_role():
    """A global role holding every registered permission (vault included)."""
    from .models import RoleTemplate
    from .permission_registry import ALL_KEYS
    role = RoleTemplate.objects.filter(name=EVERY_PERMISSION_ROLE_NAME, organization__isnull=True).first()
    if role is None:
        role = RoleTemplate(name=EVERY_PERMISSION_ROLE_NAME, organization=None, audience='internal')
        keys = set(ALL_KEYS)
        for f in RoleTemplate.permission_field_names():
            setattr(role, f, f in keys)
        role.save()
    return role
