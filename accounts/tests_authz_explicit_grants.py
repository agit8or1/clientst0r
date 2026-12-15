"""Explicit grants only (117.1 - 117.4).

Permissions come only from explicitly assigned global roles, customer
memberships and access groups, each grant with its own customers and record
scope; no grant means no access. Covers: staff without a global role
(memberships at their own customer only), staff with no grant at all,
Django-staff accounts without a staff profile, subsidiaries, access groups,
mixed roles on one membership, record scope, revocation / expiry / removal
taking effect on the next check, the administrative lockout guard, the
impact command and the Authorization review screen.
"""
import json
from io import StringIO
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import authz_cache, authz_review
from accounts.lockout import LastAdministratorError
from accounts.models import AuthorizationRestore, Membership, RoleReviewItem, RoleTemplate, UserType
from accounts.permission_registry import ALL_KEYS
from accounts.permission_utils import (has_perm_for_org, orgs_with_perm, staff_client_org_ids, staff_holds_at,
                                       staff_holds_everywhere, user_has_org_perm, user_has_perm,
                                       user_has_perm_any_org)
from accounts.scope import can_access_object, grants_for, scoped_queryset
from accounts.tests_roles_access import TEST_MIDDLEWARE, in_org
from audit.models import AuditLog
from core.models import Organization
from tech_access.models import TechnicianGroup

User = get_user_model()
PW = 'pw-Strong-123'


def role(name, *keys, org=None):
    rt = RoleTemplate(name=name, organization=org, audience='internal')
    wanted = set(keys)
    for f in RoleTemplate.permission_field_names():
        setattr(rt, f, f in wanted)
    rt.save()
    return rt


def staff(username, global_role=None, **profile):
    u = User.objects.create_user(username, f'{username}@example.com', PW)
    p = u.profile
    p.user_type = UserType.STAFF
    p.global_role_template = global_role
    for k, v in profile.items():
        setattr(p, k, v)
    p.save()
    return u


def member(user, org, rt, **kw):
    return Membership.objects.create(user=user, organization=org, role='readonly', role_template=rt,
                                     is_active=True, **kw)


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Cust A', slug='authz-a')
        cls.b = Organization.objects.create(name='Cust B', slug='authz-b')
        cls.parent = Organization.objects.create(name='Parent P', slug='authz-p')
        cls.child = Organization.objects.create(name='Child C', slug='authz-c', parent=cls.parent)
        cls.viewer = role('AZ viewer', 'assets_view', 'docs_view', 'tickets_view')
        cls.editor = role('AZ editor', 'assets_view', 'assets_create', 'assets_edit', 'docs_view')
        cls.root = User.objects.create_superuser('az_root', 'root@example.com', PW)


class StaffWithoutGlobalRoleTests(_Base):
    """117.1: a membership applies at its own customer only."""

    def setUp(self):
        self.tech = staff('az_tech')
        member(self.tech, self.a, self.editor)

    def test_membership_does_not_reach_other_customers(self):
        self.assertTrue(user_has_org_perm(self.tech, self.a, 'assets_edit'))
        self.assertFalse(user_has_org_perm(self.tech, self.b, 'assets_edit'))
        self.assertFalse(user_has_org_perm(self.tech, self.b, 'assets_view'))
        self.assertEqual(orgs_with_perm(self.tech, 'assets_view'), {self.a.pk})
        self.assertEqual(staff_client_org_ids(self.tech), {self.a.pk})
        self.assertFalse(has_perm_for_org(self.tech, self.b, 'assets_view'))

    def test_grants_carry_one_customer_each(self):
        grants = grants_for(self.tech, 'assets_view')
        self.assertEqual(len(grants), 1)
        self.assertEqual(set(grants[0].org_ids), {self.a.pk})
        self.assertEqual(grants_for(self.tech, 'vault_view'), [])

    def test_lists_and_detail_agree(self):
        from assets.models import Asset
        mine = Asset.objects.create(organization=self.a, name='a-srv', asset_type='server')
        other = Asset.objects.create(organization=self.b, name='b-srv', asset_type='server')
        rows = set(scoped_queryset(Asset.objects.all(), self.tech, 'assets_view',
                                   owner_fields=(), assignee_fields=()).values_list('pk', flat=True))
        self.assertEqual(rows, {mine.pk})
        self.assertTrue(can_access_object(self.tech, 'assets_view', mine, owner_fields=(), assignee_fields=()))
        self.assertFalse(can_access_object(self.tech, 'assets_view', other, owner_fields=(), assignee_fields=()))

    def test_selected_customer_decides_capability(self):
        with in_org(self.tech, self.b):
            self.assertFalse(user_has_perm(self.tech, 'assets_edit'))
        with in_org(self.tech, self.a):
            self.assertTrue(user_has_perm(self.tech, 'assets_edit'))
        self.assertTrue(user_has_perm_any_org(self.tech, 'assets_edit'))

    def test_msp_wide_needs_a_grant_for_every_customer(self):
        self.assertFalse(staff_holds_everywhere(self.tech, 'assets_view'))
        self.assertTrue(staff_holds_at(self.tech, self.a, 'assets_view'))
        self.assertFalse(staff_holds_at(self.tech, self.b, 'assets_view'))

    def test_client_scope_bounds_memberships(self):
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.b])
        self.assertFalse(user_has_org_perm(self.tech, self.a, 'assets_view'))
        self.assertEqual(orgs_with_perm(self.tech, 'assets_view'), set())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StaffWithoutGlobalRoleHttpTests(_Base):
    def setUp(self):
        from assets.models import Asset
        self.tech = staff('az_http')
        member(self.tech, self.a, self.viewer)
        self.mine = Asset.objects.create(organization=self.a, name='a-http', asset_type='server')
        self.other = Asset.objects.create(organization=self.b, name='b-http', asset_type='server')
        self.c = Client()
        self.c.force_login(self.tech)

    def _select(self, org):
        s = self.c.session
        s['current_organization_id'] = org.pk
        s.save()

    def test_cannot_select_or_open_another_customer(self):
        self._select(self.b)
        r = self.c.get(reverse('assets:asset_detail', args=[self.other.pk]))
        self.assertIn(r.status_code, (302, 403, 404))
        self.assertNotContains(r, 'b-http', status_code=r.status_code)

    def test_own_customer_list(self):
        self._select(self.a)
        r = self.c.get(reverse('assets:asset_list'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'a-http')
        self.assertNotContains(r, 'b-http')


class NoGrantTests(_Base):
    """117.3: no grant, no access."""

    def test_staff_without_any_source_sees_nothing(self):
        tech = staff('az_none')
        self.assertEqual(orgs_with_perm(tech, 'assets_view'), set())
        self.assertEqual(staff_client_org_ids(tech), set())
        self.assertFalse(user_has_perm_any_org(tech, 'assets_view'))
        self.assertFalse(staff_holds_everywhere(tech, 'reports_export'))
        self.assertFalse(staff_holds_at(tech, self.a, 'tickets_view_internal'))
        self.assertEqual(grants_for(tech, 'assets_view'), [])

    def test_django_staff_flag_alone_grants_nothing(self):
        u = User.objects.create_user('az_django', 'dj@example.com', PW, is_staff=True)
        self.assertEqual(orgs_with_perm(u, 'docs_view'), set())
        self.assertFalse(staff_holds_everywhere(u, 'reports_export'))
        from docs.permissions import _django_staff_without_role
        from readiness.permissions import readable_org_ids
        self.assertFalse(_django_staff_without_role(u))
        self.assertEqual(readable_org_ids(u), set())
        from vault.views import _vault_full_reach
        self.assertFalse(_vault_full_reach(u))

    def test_scope_to_request_without_grant_is_empty(self):
        from assets.models import Asset
        from core.tenancy import accessible_org_ids, scope_to_request
        Asset.objects.create(organization=self.a, name='x', asset_type='server')
        tech = staff('az_none2')
        req = SimpleNamespace(user=tech, is_staff_user=True)
        self.assertEqual(accessible_org_ids(req), set())
        self.assertEqual(accessible_org_ids(req, perm='assets_view'), set())
        self.assertFalse(scope_to_request(Asset.objects.all(), req).exists())

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_section_gate_denies_no_grant(self):
        tech = staff('az_none3')
        c = Client()
        c.force_login(tech)
        self.assertEqual(c.get(reverse('assets:asset_list')).status_code, 403)


class GlobalRoleTests(_Base):
    def test_global_role_reaches_client_scope_and_memberships_do_not_add(self):
        tech = staff('az_global', self.viewer)
        member(tech, self.a, self.editor)
        self.assertIsNone(orgs_with_perm(tech, 'assets_view'))
        self.assertFalse(user_has_org_perm(tech, self.a, 'assets_edit'))
        self.assertFalse(user_has_perm_any_org(tech, 'assets_edit'))

    def test_restricted_record_scope_is_not_customer_wide(self):
        tech = staff('az_own', self.viewer, record_scope='own')
        self.assertEqual(orgs_with_perm(tech, 'assets_view'), set())
        self.assertTrue(user_has_org_perm(tech, self.a, 'assets_view'))
        [g] = grants_for(tech, 'assets_view')
        self.assertEqual(g.record_scope, 'own')

    def test_membership_record_scope_own(self):
        from psa.models import Ticket  # noqa: F401  (model with created_by)
        u = User.objects.create_user('az_cust_own', 'co@example.com', PW)
        member(u, self.a, self.viewer, record_scope='own')
        self.assertEqual(orgs_with_perm(u, 'assets_view'), set())
        self.assertTrue(user_has_org_perm(u, self.a, 'assets_view'))


class HierarchyAndGroupTests(_Base):
    def test_parent_membership_covers_subsidiary_only(self):
        tech = staff('az_parent')
        member(tech, self.parent, self.viewer)
        self.assertTrue(user_has_org_perm(tech, self.child, 'assets_view'))
        self.assertFalse(user_has_org_perm(tech, self.a, 'assets_view'))
        self.assertEqual(orgs_with_perm(tech, 'assets_view'), {self.parent.pk, self.child.pk})

    def test_child_membership_never_covers_parent(self):
        tech = staff('az_child')
        member(tech, self.child, self.viewer)
        self.assertFalse(user_has_org_perm(tech, self.parent, 'assets_view'))

    def test_group_and_membership_never_combine(self):
        tech = staff('az_mixed')
        member(tech, self.a, role('AZ docs only', 'docs_view'))
        g = TechnicianGroup.objects.create(name='AZ assets at B', role_template=role('AZ assets', 'assets_view'),
                                           all_customers=False)
        g.customers.set([self.b])
        g.members.add(tech)
        self.assertTrue(user_has_org_perm(tech, self.a, 'docs_view'))
        self.assertTrue(user_has_org_perm(tech, self.b, 'assets_view'))
        self.assertFalse(user_has_org_perm(tech, self.a, 'assets_view'))
        self.assertFalse(user_has_org_perm(tech, self.b, 'docs_view'))
        self.assertEqual(orgs_with_perm(tech, 'docs_view'), {self.a.pk})
        self.assertEqual(orgs_with_perm(tech, 'assets_view'), {self.b.pk})

    def test_additional_roles_add_within_one_membership(self):
        u = User.objects.create_user('az_extra', 'ex@example.com', PW)
        m = member(u, self.a, role('AZ base', 'docs_view'))
        m.additional_roles.add(role('AZ addon', 'assets_view'))
        self.assertTrue(user_has_org_perm(u, self.a, 'assets_view'))
        self.assertFalse(user_has_org_perm(u, self.b, 'assets_view'))

    def test_assigned_client_scope_follows_live_assignments(self):
        from tech_access.models import AccessAssignment, AccessPreset
        tech = staff('az_assigned', self.viewer, client_scope='assigned')
        preset = AccessPreset.objects.create(name='AZ preset')
        a = AccessAssignment.objects.create(user=tech, organization=self.a, preset=preset,
                                            expires_at=timezone.now() + timezone.timedelta(hours=1))
        self.assertEqual(orgs_with_perm(tech, 'assets_view'), {self.a.pk})
        AccessAssignment.objects.filter(pk=a.pk).update(expires_at=timezone.now() - timezone.timedelta(seconds=1))
        self.assertEqual(orgs_with_perm(tech, 'assets_view'), set())


class RevocationTests(_Base):
    """Removed memberships, groups and deactivated accounts apply to the very
    next check, also inside a request that memoizes answers."""

    def test_membership_removed_inside_request(self):
        tech = staff('az_rev')
        m = member(tech, self.a, self.viewer)
        with in_org(tech, self.a):
            self.assertTrue(user_has_perm(tech, 'assets_view'))
            m.is_active = False
            m.save()
            self.assertFalse(user_has_perm(tech, 'assets_view'))
            self.assertEqual(orgs_with_perm(tech, 'assets_view'), set())

    def test_group_member_removed(self):
        tech = staff('az_grev')
        g = TechnicianGroup.objects.create(name='AZ rev', role_template=self.viewer, all_customers=True)
        g.members.add(tech)
        with in_org(tech, self.a):
            self.assertTrue(user_has_org_perm(tech, self.a, 'assets_view'))
            g.members.remove(tech)
            self.assertFalse(user_has_org_perm(tech, self.a, 'assets_view'))

    def test_deactivated_account_holds_nothing(self):
        tech = staff('az_off', self.viewer)
        tech.is_active = False
        tech.save()
        self.assertEqual(orgs_with_perm(tech, 'assets_view'), set())
        self.assertFalse(user_has_org_perm(tech, self.a, 'assets_view'))

    def test_role_flag_removed(self):
        rt = role('AZ shrinking', 'assets_view')
        tech = staff('az_shrink', rt)
        with in_org(tech, self.a):
            self.assertTrue(user_has_perm(tech, 'assets_view'))
            rt.assets_view = False
            rt.save()
            self.assertFalse(user_has_perm(tech, 'assets_view'))


class LockoutTests(_Base):
    def test_last_superuser_cannot_be_demoted_deactivated_or_deleted(self):
        User.objects.filter(is_superuser=True).exclude(pk=self.root.pk).update(is_superuser=False)
        self.root.refresh_from_db()
        self.root.is_superuser = False
        with self.assertRaises(LastAdministratorError):
            self.root.save()
        self.root.refresh_from_db()
        self.root.is_active = False
        with self.assertRaises(LastAdministratorError):
            self.root.save()
        from django.db import transaction
        with self.assertRaises(LastAdministratorError), transaction.atomic():
            User.objects.get(pk=self.root.pk).delete()
        self.assertTrue(User.objects.get(pk=self.root.pk).is_superuser)

    def test_allowed_while_another_superuser_remains(self):
        other = User.objects.create_superuser('az_root2', 'r2@example.com', PW)
        other.is_superuser = False
        other.save()
        self.assertFalse(User.objects.get(pk=other.pk).is_superuser)

    def test_refusal_is_audited(self):
        User.objects.filter(is_superuser=True).exclude(pk=self.root.pk).update(is_superuser=False)
        self.root.refresh_from_db()
        self.root.is_active = False
        with self.assertRaises(LastAdministratorError):
            self.root.save()
        self.assertTrue(AuditLog.objects.filter(description='account.lockout_refused', success=False).exists())


class ImpactAndRestoreTests(_Base):
    def setUp(self):
        self.tech = staff('az_imp')
        member(self.tech, self.a, self.editor)
        self.none = staff('az_imp_none')
        self.dj = User.objects.create_user('az_imp_dj', 'dj2@example.com', PW, is_staff=True)

    def test_report_lists_categories_and_losses(self):
        report = authz_review.impact_report()
        by_user = {r['username']: r for r in report['accounts']}
        self.assertEqual(by_user['az_imp']['category'], authz_review.STAFF_MEMBERSHIPS)
        lost = {x['permission'] for x in by_user['az_imp']['lost']}
        self.assertIn('assets_edit', lost)
        self.assertTrue(by_user['az_imp']['restorable'])
        self.assertEqual(by_user['az_imp_none']['category'], authz_review.STAFF_NO_SOURCES)
        self.assertEqual(by_user['az_imp_dj']['category'], authz_review.DJANGO_STAFF)
        self.assertGreaterEqual(report['summary']['active_superusers'], 1)

    def test_command_summary_has_no_names(self):
        out = StringIO()
        call_command('authz_impact', '--summary', stdout=out)
        self.assertIn('affected accounts', out.getvalue())
        self.assertNotIn('az_imp', out.getvalue())
        out = StringIO()
        call_command('authz_impact', '--json', '--summary', stdout=out)
        self.assertGreaterEqual(json.loads(out.getvalue())['summary']['affected_accounts'], 3)

    def test_report_is_read_only(self):
        before = (Membership.objects.count(), TechnicianGroup.objects.count(), RoleTemplate.objects.count())
        call_command('authz_impact', stdout=StringIO())
        self.assertEqual(before, (Membership.objects.count(), TechnicianGroup.objects.count(),
                                  RoleTemplate.objects.count()))
        self.assertFalse(user_has_org_perm(self.tech, self.b, 'assets_edit'))

    def test_restore_previous_is_explicit_audited_and_reversible(self):
        call_command('authz_impact', '--restore', '--user', str(self.tech.pk), stdout=StringIO())
        row = AuthorizationRestore.objects.get(user=self.tech)
        self.assertTrue(user_has_org_perm(self.tech, self.b, 'assets_edit'))
        self.assertFalse(user_has_org_perm(self.tech, self.b, 'vault_view'))
        self.assertIn('assets_edit', row.permissions)
        self.assertTrue(AuditLog.objects.filter(description='authz.restored', object_id=self.tech.pk).exists())
        call_command('authz_impact', '--revert', str(row.pk), stdout=StringIO())
        self.assertFalse(user_has_org_perm(self.tech, self.b, 'assets_edit'))
        self.assertFalse(TechnicianGroup.objects.filter(pk=row.access_group_id).exists())

    def test_restore_needs_named_accounts(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('authz_impact', '--restore', stdout=StringIO())

    def test_assign_role_limited_to_memberships(self):
        call_command('authz_impact', '--assign-role', str(self.viewer.pk), '--user', str(self.tech.pk),
                     '--limit-to-memberships', stdout=StringIO())
        self.tech.profile.refresh_from_db()
        self.assertEqual(self.tech.profile.global_role_template, self.viewer)
        self.assertEqual(orgs_with_perm(self.tech, 'assets_view'), {self.a.pk})
        row = AuthorizationRestore.objects.get(user=self.tech)
        authz_review.revert(row)
        self.tech.profile.refresh_from_db()
        self.assertIsNone(self.tech.profile.global_role_template)
        self.assertEqual(self.tech.profile.client_scope, 'all')

    def test_migration_helper_records_review_items(self):
        from django.contrib.auth.models import User as U

        from accounts.models import UserProfile
        items = authz_review.find_review_items(U, UserProfile, Membership, TechnicianGroup)
        reasons = {(r, d['user_id']) for r, d in items}
        self.assertIn(('authz_staff_memberships', self.tech.pk), reasons)
        self.assertIn(('authz_staff_no_sources', self.none.pk), reasons)
        self.assertIn(('authz_django_staff', self.dj.pk), reasons)
        n = authz_review.record_review_items(RoleReviewItem, items, 'test')
        self.assertEqual(n, len(items))
        self.assertEqual(authz_review.record_review_items(RoleReviewItem, items, 'test'), 0)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReviewScreenTests(_Base):
    def setUp(self):
        self.tech = staff('az_scr')
        member(self.tech, self.a, self.editor)
        self.c = Client()

    def test_superusers_only(self):
        self.c.force_login(staff('az_scr_admin', role('AZ all', *ALL_KEYS)))
        self.assertEqual(self.c.get(reverse('accounts:authorization_review')).status_code, 403)
        r = self.c.post(reverse('accounts:authorization_review_action'),
                        {'action': 'restore', 'user': self.tech.pk, 'confirm': '1'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(AuthorizationRestore.objects.exists())

    def test_list_confirm_then_restore(self):
        self.c.force_login(self.root)
        r = self.c.get(reverse('accounts:authorization_review'))
        self.assertContains(r, 'az_scr')
        r = self.c.post(reverse('accounts:authorization_review_action'), {'action': 'restore', 'user': self.tech.pk})
        self.assertContains(r, 'Confirm access change')
        self.assertFalse(AuthorizationRestore.objects.exists())
        r = self.c.post(reverse('accounts:authorization_review_action'),
                        {'action': 'restore', 'user': self.tech.pk, 'confirm': '1'})
        self.assertEqual(r.status_code, 302)
        row = AuthorizationRestore.objects.get(user=self.tech)
        self.assertEqual(row.actor, self.root)
        self.assertTrue(user_has_org_perm(self.tech, self.b, 'assets_edit'))

    def test_accept_marks_reviewed_without_change(self):
        self.c.force_login(self.root)
        self.c.post(reverse('accounts:authorization_review_action'),
                    {'action': 'reviewed', 'user': self.tech.pk, 'confirm': '1'})
        self.assertFalse(AuthorizationRestore.objects.exists())
        self.assertTrue(RoleReviewItem.objects.filter(user=self.tech, status='resolved').exists())
        self.assertFalse(user_has_org_perm(self.tech, self.b, 'assets_edit'))

    def test_rmm_tier_role_refused(self):
        tier = role('AZ tier', 'assets_view')
        tier.rmm_tier = 'l1'
        tier.save()
        self.c.force_login(self.root)
        r = self.c.post(reverse('accounts:authorization_review_action'),
                        {'action': 'assign', 'user': self.tech.pk, 'role': tier.pk, 'confirm': '1'})
        self.assertEqual(r.status_code, 404)
        self.tech.profile.refresh_from_db()
        self.assertIsNone(self.tech.profile.global_role_template)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WebRecordScopeTests(_Base):
    """117.4 (owner decision 2026-12-10): web asset, documentation and vault
    pages apply the record scope of the grant, as the REST API does. List,
    detail and edit pages give the same answer."""

    KEYS = ('assets_view', 'assets_edit', 'docs_view', 'docs_edit', 'vault_view', 'vault_edit')

    def setUp(self):
        from assets.models import Asset
        from docs.models import Document
        from vault.models import Password
        rt = role('AZ own records', *self.KEYS)
        self.own = User.objects.create_user('az_own', 'own@example.com', PW)
        member(self.own, self.a, rt, record_scope='own')
        self.full = User.objects.create_user('az_full', 'full@example.com', PW)
        member(self.full, self.a, rt)
        self.asset_mine = Asset.objects.create(organization=self.a, name='rs-asset-mine', asset_type='server',
                                               created_by=self.own)
        self.asset_other = Asset.objects.create(organization=self.a, name='rs-asset-other', asset_type='server',
                                                created_by=self.full)
        self.doc_mine = Document.objects.create(organization=self.a, title='rs-doc-mine', slug='rs-doc-mine',
                                                body='x', is_published=True, created_by=self.own)
        self.doc_other = Document.objects.create(organization=self.a, title='rs-doc-other', slug='rs-doc-other',
                                                 body='x', is_published=True, created_by=self.full)
        self.pw_mine = Password.objects.create(organization=self.a, title='rs-pw-mine', username='u',
                                               created_by=self.own)
        self.pw_other = Password.objects.create(organization=self.a, title='rs-pw-other', username='u',
                                                created_by=self.full)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = self.a.pk
        s.save()
        return c

    def test_lists_show_only_own_records(self):
        c = self._client(self.own)
        for url, mine, other in ((reverse('assets:asset_list'), 'rs-asset-mine', 'rs-asset-other'),
                                 (reverse('docs:document_list'), 'rs-doc-mine', 'rs-doc-other'),
                                 (reverse('vault:password_list_datatables'), 'rs-pw-mine', 'rs-pw-other')):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertContains(r, mine)
            self.assertNotContains(r, other)

    def test_detail_and_edit_agree_with_the_list(self):
        c = self._client(self.own)
        self.assertEqual(c.get(reverse('assets:asset_detail', args=[self.asset_mine.pk])).status_code, 200)
        self.assertIn(c.get(reverse('assets:asset_detail', args=[self.asset_other.pk])).status_code, (403, 404))
        self.assertIn(c.get(reverse('assets:asset_edit', args=[self.asset_other.pk])).status_code, (403, 404))
        self.assertEqual(c.get(reverse('docs:document_detail', args=[self.doc_mine.slug])).status_code, 200)
        self.assertIn(c.get(reverse('docs:document_detail', args=[self.doc_other.slug])).status_code, (403, 404))
        self.assertIn(c.get(reverse('docs:document_edit', args=[self.doc_other.slug])).status_code, (403, 404))
        self.assertIn(c.get(reverse('vault:password_detail', args=[self.pw_other.pk])).status_code, (403, 404))
        self.assertIn(c.get(reverse('vault:password_edit', args=[self.pw_other.pk])).status_code, (403, 404))

    def test_organization_scope_sees_every_record(self):
        c = self._client(self.full)
        r = c.get(reverse('assets:asset_list'))
        self.assertContains(r, 'rs-asset-mine')
        self.assertContains(r, 'rs-asset-other')
        self.assertEqual(c.get(reverse('docs:document_detail', args=[self.doc_mine.slug])).status_code, 200)
        self.assertEqual(c.get(reverse('vault:password_detail', args=[self.pw_mine.pk])).status_code, 200)

    def test_helpers_agree(self):
        from accounts.permission_utils import can_view_row, filter_by_org_perm
        from assets.models import Asset
        rows = set(filter_by_org_perm(Asset.objects.filter(organization=self.a), self.own, 'assets_view'))
        self.assertEqual(rows, {self.asset_mine})
        self.assertTrue(can_view_row(self.own, self.asset_mine, 'assets_view'))
        self.assertFalse(can_view_row(self.own, self.asset_other, 'assets_view'))
        self.assertTrue(can_view_row(self.full, self.asset_other, 'assets_view'))



@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RecordScopeCapabilityTests(_Base):
    """117.41: a member limited to own records keeps their role's per-customer
    capabilities (create, upload, edit, delete, API access) on the records that
    scope reaches, and never on the customer's other records."""

    KEYS = ('assets_view', 'assets_create', 'assets_edit', 'assets_delete', 'docs_view', 'docs_create',
            'docs_edit', 'docs_delete', 'files_view', 'files_upload', 'files_delete', 'api_access')

    def setUp(self):
        import tempfile
        from assets.models import Asset
        from docs.models import Document
        self.media = tempfile.mkdtemp(prefix='az-41-')
        media = override_settings(MEDIA_ROOT=self.media)
        media.enable()
        self.addCleanup(media.disable)
        rt = role('AZ41 own records', *self.KEYS)
        self.own = User.objects.create_user('az41_own', 'own41@example.com', PW)
        # Editor: the legacy write gate (@require_write) admits customer members by role.
        Membership.objects.create(user=self.own, organization=self.a, role='editor', role_template=rt,
                                  is_active=True, record_scope='own')
        self.full = User.objects.create_user('az41_full', 'full41@example.com', PW)
        Membership.objects.create(user=self.full, organization=self.a, role='editor', role_template=rt,
                                  is_active=True)
        self.asset_mine = Asset.objects.create(organization=self.a, name='c41-mine', asset_type='server',
                                               created_by=self.own)
        self.asset_other = Asset.objects.create(organization=self.a, name='c41-other', asset_type='server',
                                                created_by=self.full)
        self.doc_mine = Document.objects.create(organization=self.a, title='c41-doc-mine', slug='c41-doc-mine',
                                                body='x', is_published=True, created_by=self.own)
        self.doc_other = Document.objects.create(organization=self.a, title='c41-doc-other',
                                                 slug='c41-doc-other', body='x', is_published=True,
                                                 created_by=self.full)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.media, ignore_errors=True)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = self.a.pk
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_helpers(self):
        from accounts.permission_utils import can_act_on_record, user_has_org_perm
        self.assertFalse(has_perm_for_org(self.own, self.a, 'assets_edit'))  # not every record
        self.assertTrue(user_has_org_perm(self.own, self.a, 'assets_create'))
        self.assertTrue(can_act_on_record(self.own, self.asset_mine, 'assets_edit'))
        self.assertFalse(can_act_on_record(self.own, self.asset_other, 'assets_edit'))
        self.assertTrue(can_act_on_record(self.full, self.asset_other, 'assets_edit'))

    def test_document_capabilities(self):
        from docs import permissions as dp
        self.assertTrue(dp.can_create_in_org(self.own, self.a))
        self.assertTrue(dp.can_edit(self.own, self.doc_mine))
        self.assertFalse(dp.can_edit(self.own, self.doc_other))
        self.assertTrue(dp.can_delete(self.own, self.doc_mine))
        self.assertFalse(dp.can_delete(self.own, self.doc_other))
        c = self._client(self.own)
        _r = c.get(reverse('docs:document_create'))
        self.assertEqual(_r.status_code, 200, _r.content[-600:])
        self.assertEqual(c.get(reverse('docs:document_edit', args=[self.doc_mine.slug])).status_code, 200)
        self.assertIn(c.get(reverse('docs:document_edit', args=[self.doc_other.slug])).status_code, (403, 404))

    def _upload(self, c, asset):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return c.post('/files/upload/', {
            'file': SimpleUploadedFile('notes.txt', b'hello', content_type='text/plain'),
            'entity_type': 'asset', 'entity_id': str(asset.pk)})

    def test_upload_and_delete_on_own_records_only(self):
        from files.models import Attachment
        c = self._client(self.own)
        _r = self._upload(c, self.asset_mine)
        self.assertEqual(_r.status_code, 201, _r.content[:300])
        self.assertEqual(self._upload(c, self.asset_other).status_code, 403)
        self.assertEqual(self._upload(c, self.asset_other).json()['error'][:9], 'Your role')
        mine = Attachment.objects.get(entity_type='asset', entity_id=self.asset_mine.pk)
        self.assertEqual(self._upload(self._client(self.full), self.asset_other).status_code, 201)
        other = Attachment.objects.get(entity_type='asset', entity_id=self.asset_other.pk)
        self.assertEqual(c.post(reverse('files:delete_attachment', args=[other.pk])).status_code, 403)
        self.assertEqual(c.post(reverse('files:delete_attachment', args=[mine.pk])).status_code, 200)

    def test_asset_page_offers_upload_on_own_asset(self):
        r = self._client(self.own).get(reverse('assets:asset_detail', args=[self.asset_mine.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['can_upload_files'])
        self.assertTrue(r.context['can_delete_files'])
        self.assertTrue(r.context['can_check_warranty'])

    def test_warranty_check_refuses_other_records(self):
        c = self._client(self.own)
        r = c.post(reverse('assets:warranty_check', args=[self.asset_other.pk]))
        self.assertIn(r.status_code, (403, 404))
        from integrations import views as iv
        from django.test import RequestFactory
        req = RequestFactory().post('/')
        req.user = self.own
        from django.http import Http404
        with self.assertRaises(Http404):
            iv.warranty_check_asset.__wrapped__(req, self.asset_other.pk) if hasattr(
                iv.warranty_check_asset, '__wrapped__') else iv.warranty_check_asset(req, self.asset_other.pk)

    def test_api_key_create_edit_delete_within_scope(self):
        from accounts.models import Role
        from api.models import APIKey
        from assets.models import Asset
        _, raw = APIKey.create_key(organization=self.a, user=self.own, name='k41', role=Role.OWNER)
        api = Client(HTTP_AUTHORIZATION=f'Bearer {raw}')
        r = api.post('/api/assets/', {'name': 'c41-api', 'asset_type': 'server'},
                     content_type='application/json')
        self.assertEqual(r.status_code, 201, r.content[:300])
        created = Asset.objects.get(name='c41-api')
        self.assertEqual(created.created_by, self.own)
        r = api.patch(f'/api/assets/{self.asset_mine.pk}/', {'name': 'c41-mine-2'},
                      content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        r = api.patch(f'/api/assets/{self.asset_other.pk}/', {'name': 'nope'}, content_type='application/json')
        self.assertIn(r.status_code, (403, 404))
        self.assertEqual(api.delete(f'/api/assets/{self.asset_other.pk}/').status_code, 404)
        self.assertEqual(api.delete(f'/api/assets/{created.pk}/').status_code, 204)
        self.assertTrue(Asset.objects.filter(pk=self.asset_other.pk, name='c41-other').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ContactRecordScopeTests(_Base):
    """117.4: web contact list and detail follow the grant (customer and record
    scope), like assets; Global View lists only customers holding assets_view."""

    def setUp(self):
        from assets.models import Contact
        rt = role('AZ contacts', 'assets_view')
        self.own = User.objects.create_user('az_c_own', 'cown@example.com', PW)
        member(self.own, self.a, rt, record_scope='own')
        self.full = User.objects.create_user('az_c_full', 'cfull@example.com', PW)
        member(self.full, self.a, rt)
        self.tech = staff('az_c_tech')
        member(self.tech, self.a, rt)
        self.ca = Contact.objects.create(organization=self.a, first_name='Cee', last_name='AyeContact')
        self.cb = Contact.objects.create(organization=self.b, first_name='Cee', last_name='BeeContact')

    def _client(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        if org is not None:
            s['current_organization_id'] = org.pk
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_org_wide_member_sees_contacts(self):
        c = self._client(self.full, self.a)
        self.assertContains(c.get(reverse('assets:contact_list')),
                            reverse('assets:contact_detail', args=[self.ca.pk]))
        self.assertEqual(c.get(reverse('assets:contact_detail', args=[self.ca.pk])).status_code, 200)

    def test_own_records_member_reaches_no_contacts(self):
        c = self._client(self.own, self.a)
        r = c.get(reverse('assets:contact_list'))
        if r.status_code == 200:
            self.assertNotContains(r, reverse('assets:contact_detail', args=[self.ca.pk]))
        self.assertIn(c.get(reverse('assets:contact_detail', args=[self.ca.pk])).status_code, (403, 404))

    def test_global_view_lists_only_customers_in_reach(self):
        r = self._client(self.tech).get(reverse('assets:contact_list'))
        if r.status_code == 200:
            self.assertNotContains(r, reverse('assets:contact_detail', args=[self.cb.pk]))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RecordScopeAssetPagesTests(RecordScopeCapabilityTests):
    """117.41 on the asset create / delete pages (org_flag_required): a create
    flag is a capability at the customer, a record flag covers the record the
    URL names only when one grant reaches it."""

    def test_helpers(self):  # covered by the parent class
        pass

    test_document_capabilities = test_upload_and_delete_on_own_records_only = test_helpers
    test_asset_page_offers_upload_on_own_asset = test_warranty_check_refuses_other_records = test_helpers
    test_api_key_create_edit_delete_within_scope = test_helpers

    def test_create_page_and_delete_within_scope(self):
        from assets.models import Asset
        c = self._client(self.own)
        self.assertEqual(c.get(reverse('assets:asset_create')).status_code, 200)
        self.assertIn(c.post(reverse('assets:asset_delete', args=[self.asset_other.pk])).status_code, (403, 404))
        self.assertTrue(Asset.objects.filter(pk=self.asset_other.pk).exists())
        r = c.post(reverse('assets:asset_delete', args=[self.asset_mine.pk]))
        self.assertIn(r.status_code, (200, 302))
        self.assertFalse(Asset.objects.filter(pk=self.asset_mine.pk).exists())
