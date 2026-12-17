"""Characterization snapshot of effective permissions (153.40).

Computes the complete permission map the current code produces and compares
it, byte for byte, with the committed snapshot
`accounts/testdata/permission_snapshot.json`. Any change to what a role,
membership, global role, access group or record scope grants - expansion or
reduction - fails this test. It exists so the permission definitions in
accounts/models.py can be restructured with proof that nothing moved.

Covered:
  * the four simple (legacy) roles: the full namespace each one builds
    (every attribute, including the derived flags), and the Membership
    helpers (is_owner, can_admin, can_write, ...);
  * the system role templates: the exact data
    RoleTemplate.get_or_create_system_templates() passes for each one, and
    the stored permission values of every global built-in template after
    seeding (system templates, RMM tiers, seeded internal / customer roles);
  * per-user effective permissions (permission_utils.effective_permissions,
    every registry key) at two unrelated customers, a parent and its
    subsidiary, for: legacy roles held by customer users and by MSP staff,
    a custom organization-specific role, additional roles, read-only, global
    access, the superuser (administrative), an inactive account, an account
    with no grant (denied), a staff member with a narrowed client scope, a
    technician in an access group scoped to one customer, a parent-org
    member, and a member limited to own records;
  * which customers each of a set of permissions reaches (orgs_with_perm),
    "any org" and "everywhere" answers, and a missing permission name;
  * row-level scope: scoped_queryset on assets and visible_passwords on the
    vault for every scenario.

Regenerate (only when a permission change is intended and reviewed):
    UPDATE_PERMISSION_SNAPSHOT=1 ~/.cache/test-pydeps/fasttest accounts.tests_permission_snapshot
"""
import contextlib
import io
import json
import os
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts import authz_cache
from accounts.models import Membership, Role, RoleTemplate, UserType
from accounts.permission_registry import ALL_KEYS
from accounts.permission_utils import (effective_permissions, orgs_with_perm, staff_holds_everywhere,
                                       user_has_org_perm, user_has_perm_any_org)
from accounts.scope import scoped_queryset
from core.models import Organization

User = get_user_model()
PW = 'pw-Strong-123'
SNAPSHOT = Path(__file__).resolve().parent / 'testdata' / 'permission_snapshot.json'
REACH_KEYS = ('assets_view', 'vault_view', 'vault_view_password', 'vault_delete', 'tickets_view',
              'tickets_view_internal', 'org_manage_settings', 'billing_send_invoices', 'roles_manage',
              'reports_export')
MISSING_KEY = 'snapshot_no_such_permission'


def _plain(value):
    if isinstance(value, (bool, int, str)) or value is None:
        return value
    return repr(value)


def _sorted_dict(d):
    return {k: _plain(d[k]) for k in sorted(d)}


def _legacy_maps():
    out = {}
    for role in Role.values:
        m = Membership(role=role)
        ns = m.get_permissions()
        out[role] = {
            'namespace': _sorted_dict(vars(ns)),
            'is_owner': m.is_owner(),
            'can_admin': m.can_admin(),
            'can_write': m.can_write(),
            'can_manage_users': bool(m.can_manage_users()),
            'can_manage_integrations': bool(m.can_manage_integrations()),
            'has_missing_permission': m.has_permission(MISSING_KEY),
        }
    return out


def _system_template_data():
    """Exact data get_or_create_system_templates() hands to get_or_create."""
    captured = []
    real = RoleTemplate.objects.get_or_create

    def capture(*args, **kwargs):
        captured.append({'name': kwargs['name'], 'defaults': _sorted_dict(kwargs['defaults'])})
        return real(*args, **kwargs)

    with mock.patch.object(RoleTemplate.objects, 'get_or_create', side_effect=capture), \
            contextlib.redirect_stdout(io.StringIO()):
        RoleTemplate.get_or_create_system_templates()
    return captured


def _global_templates():
    out = {}
    for rt in RoleTemplate.objects.filter(organization__isnull=True).order_by('name'):
        out[rt.name] = {'seed_key': rt.seed_key, 'rmm_tier': rt.rmm_tier, 'audience': rt.audience,
                        'is_system_template': rt.is_system_template,
                        'granted': sorted(k for k, v in rt.permission_values().items() if v)}
    return out


def _template(name, org=None, **flags):
    values = {k: False for k in RoleTemplate.permission_field_names()}
    values.update(flags)
    return RoleTemplate.objects.create(name=name, organization=org, audience='internal', **values)


def _user(username, staff=False, global_role=None, active=True, superuser=False, scope='all', scope_orgs=()):
    if superuser:
        u = User.objects.create_superuser(username, f'{username}@example.com', PW)
    else:
        u = User.objects.create_user(username, f'{username}@example.com', PW)
    if staff:
        p = u.profile
        p.user_type = UserType.STAFF
        p.global_role_template = global_role
        p.client_scope = scope
        p.save()
        if scope_orgs:
            p.scope_organizations.set(scope_orgs)
    if not active:
        u.is_active = False
        u.save()
    return User.objects.get(pk=u.pk)


def _member(user, org, role='readonly', template=None, **kw):
    return Membership.objects.create(user=user, organization=org, role=role, role_template=template,
                                     is_active=True, **kw)


def _scenarios(orgs):
    """name -> user. Built from the global templates of the current code."""
    from tech_access.models import TechnicianGroup
    a, b, parent, child = orgs['A'], orgs['B'], orgs['P'], orgs['C']
    sys_owner = RoleTemplate.objects.get(name='Owner', organization__isnull=True)
    sys_editor = RoleTemplate.objects.get(name='Editor', organization__isnull=True)
    sys_readonly = RoleTemplate.objects.get(name='Read-Only', organization__isnull=True)
    users = {}
    for role in Role.values:
        cu = _user(f'snap_cust_{role}')
        _member(cu, a, role=role)
        users[f'customer_legacy_{role}'] = cu
        su = _user(f'snap_staff_{role}', staff=True)
        _member(su, a, role=role)
        users[f'staff_legacy_{role}'] = su
    custom = _template('Snap custom A', org=a, assets_view=True, assets_create=True, vault_view=True,
                       vault_view_password=True, tickets_view=True, docs_view=True)
    extra = _template('Snap extra', vault_edit=True, docs_edit=True, tickets_view_internal=True)
    cu = _user('snap_custom')
    _member(cu, a, template=custom)
    users['customer_custom_role'] = cu
    cu = _user('snap_additional')
    m = _member(cu, a, template=custom)
    m.additional_roles.add(extra)
    users['customer_custom_plus_additional'] = cu
    cu = _user('snap_readonly_tpl')
    _member(cu, a, template=sys_readonly)
    users['customer_readonly_template'] = cu
    cu = _user('snap_template_over_owner')
    _member(cu, a, role=Role.OWNER, template=sys_readonly)
    users['customer_owner_role_with_readonly_template'] = cu
    users['staff_global_owner_all'] = _user('snap_global', staff=True, global_role=sys_owner)
    users['staff_global_editor_selected_a'] = _user('snap_global_sel', staff=True, global_role=sys_editor,
                                                    scope='selected', scope_orgs=[a])
    su = _user('snap_staff_member', staff=True)
    _member(su, a, template=sys_editor)
    users['staff_no_global_member_a'] = su
    users['staff_no_grant'] = _user('snap_staff_none', staff=True)
    users['customer_no_membership'] = _user('snap_nobody')
    users['superuser'] = _user('snap_root', superuser=True)
    iu = _user('snap_inactive', active=False)
    _member(iu, a, role=Role.OWNER)
    users['inactive_owner'] = iu
    tech = _user('snap_group_tech', staff=True)
    grp_role = _template('Snap group role', assets_view=True, vault_view=True, vault_view_password=True,
                         tickets_view=True, tickets_view_internal=True)
    g = TechnicianGroup.objects.create(name='Snap group A', role_template=grp_role, all_customers=False)
    g.customers.set([a])
    g.members.add(tech)
    users['staff_access_group_a'] = tech
    pu = _user('snap_parent')
    _member(pu, parent, role=Role.EDITOR)
    users['customer_parent_editor'] = pu
    ou = _user('snap_own')
    _member(ou, a, template=custom, record_scope=Membership.SCOPE_OWN)
    users['customer_custom_own_records'] = ou
    return users


def _rows(orgs, users):
    from assets.models import Asset
    from vault.models import Password
    from vault.permissions import visible_passwords
    owner = users['customer_custom_own_records']
    other = users['customer_custom_role']
    for code, org in orgs.items():
        Asset.objects.create(organization=org, name=f'snap-{code}-mine', asset_type='server', created_by=owner)
        Asset.objects.create(organization=org, name=f'snap-{code}-other', asset_type='server', created_by=other)
        Password.objects.create(organization=org, title=f'snap-{code}-mine', username='u', created_by=owner)
        Password.objects.create(organization=org, title=f'snap-{code}-other', username='u', created_by=other)
    out = {}
    for name, u in users.items():
        out[name] = {
            'assets_view': sorted(scoped_queryset(Asset.objects.filter(name__startswith='snap-'), u, 'assets_view')
                                  .values_list('name', flat=True)),
            'vault_visible': sorted(visible_passwords(u, Password.objects.filter(title__startswith='snap-'))
                                    .values_list('title', flat=True)),
        }
    return out


def _org_label(org_ids, names):
    if org_ids is None:
        return 'ALL'
    return sorted(names.get(i, 'other') for i in org_ids)


def build_permission_map():
    """The full map. Runs inside a test database."""
    snapshot = {
        'registry_keys': sorted(ALL_KEYS),
        'template_fields': sorted(RoleTemplate.permission_field_names()),
        'legacy_roles': _legacy_maps(),
        'system_template_data': _system_template_data(),
    }
    snapshot['global_templates'] = _global_templates()
    orgs = {'A': Organization.objects.create(name='Snap A', slug='snap-a'),
            'B': Organization.objects.create(name='Snap B', slug='snap-b'),
            'P': Organization.objects.create(name='Snap P', slug='snap-p')}
    orgs['C'] = Organization.objects.create(name='Snap C', slug='snap-c', parent=orgs['P'])
    names = {o.pk: code for code, o in orgs.items()}
    users = _scenarios(orgs)
    authz_cache.invalidate('permission snapshot')
    effective = {}
    for name, u in users.items():
        row = {}
        for code, org in orgs.items():
            perms = effective_permissions(u, org)
            row[f'granted_at_{code}'] = sorted(k for k, v in perms.items() if v)
            row[f'missing_key_at_{code}'] = user_has_org_perm(u, org, MISSING_KEY)
        row['orgs_with_perm'] = {k: _org_label(orgs_with_perm(u, k), names) for k in REACH_KEYS}
        row['any_org'] = {k: user_has_perm_any_org(u, k) for k in REACH_KEYS}
        row['staff_everywhere'] = {k: staff_holds_everywhere(u, k) for k in REACH_KEYS}
        effective[name] = row
    snapshot['effective'] = effective
    snapshot['rows'] = _rows(orgs, users)
    return snapshot


def render(snapshot):
    return json.dumps(snapshot, indent=1, sort_keys=True, ensure_ascii=False) + '\n'


class PermissionSnapshotTests(TestCase):
    """The effective permission map is byte-identical to the committed one."""

    def test_permission_map_matches_snapshot(self):
        text = render(build_permission_map())
        if os.environ.get('UPDATE_PERMISSION_SNAPSHOT') == '1':
            SNAPSHOT.parent.mkdir(exist_ok=True)
            SNAPSHOT.write_text(text, encoding='utf-8')
        expected = SNAPSHOT.read_text(encoding='utf-8')
        if text != expected:
            # Name the first differing area before failing on the full text.
            got, want = json.loads(text), json.loads(expected)
            for key in sorted(set(got) | set(want)):
                self.assertEqual(got.get(key), want.get(key), f'permission snapshot differs in {key!r}')
        self.assertEqual(text, expected)

    def test_cross_customer_is_denied(self):
        """Sanity on the snapshot itself: nothing held at A leaks to B."""
        snap = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
        for name, row in snap['effective'].items():
            if name in ('superuser', 'staff_global_owner_all'):
                continue
            self.assertEqual(row['granted_at_B'], [], name)
            self.assertFalse(any(r.endswith(('-B-mine', '-B-other')) for r in snap['rows'][name]['assets_view']),
                             name)
            self.assertFalse(any(r.startswith('snap-B-') for r in snap['rows'][name]['vault_visible']), name)
        self.assertTrue(snap['effective']['superuser']['granted_at_B'])
        self.assertEqual(snap['effective']['inactive_owner']['granted_at_A'], [])
        self.assertEqual(snap['effective']['staff_no_grant']['granted_at_A'], [])
        self.assertEqual(snap['rows']['customer_custom_own_records']['assets_view'], ['snap-A-mine'])
