"""51.91 decision: a membership outside a technician's client scope no longer
opens Customer 360 (customer360.access). Memberships do not add to a global
role (117.1) and the client workspace shows its data tabs only for customers
the technician may switch to, so Customer 360 follows the client scope too.
"""
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.http import Http404
from django.test import TestCase

from accounts.models import Membership, Role, UserType
from accounts.tests_access_groups import bare_role
from core.models import Organization
from customer360 import access


def _staff(username, role, scope='all', scope_orgs=()):
    u = User.objects.create_user(username, f'{username}@msp.test', 'pw-Strong-123')
    p = u.profile
    p.user_type = UserType.STAFF
    p.global_role_template = role
    p.client_scope = scope
    p.save()
    if scope_orgs:
        p.scope_organizations.set(scope_orgs)
    return User.objects.get(pk=u.pk)


def _req(user):
    return SimpleNamespace(user=user, is_staff_user=True, path='/customers/360/')


class MembershipOutsideScopeTests(TestCase):
    def setUp(self):
        self.a = Organization.objects.create(name='C360 Alpha 5191', slug='c5191-a')
        self.b = Organization.objects.create(name='C360 Bravo 5191', slug='c5191-b')
        role = bare_role('C360 51.91', assets_view=True, assets_edit=True)
        self.only_a = _staff('c5191-a', role, 'selected', [self.a])
        Membership.objects.create(user=self.only_a, organization=self.b, role=Role.ADMIN, is_active=True)
        self.full = _staff('c5191-full', role)

    def test_membership_outside_client_scope_does_not_open_customer_360(self):
        self.assertTrue(access.can_view(_req(self.only_a), self.a))
        self.assertFalse(access.can_view(_req(self.only_a), self.b))
        with self.assertRaises(Http404):
            access.get_org_or_404(_req(self.only_a), self.b.pk)

    def test_unrestricted_technician_unchanged(self):
        for org in (self.a, self.b):
            self.assertTrue(access.can_view(_req(self.full), org))

    def test_staff_without_global_role_keeps_membership_customers(self):
        u = _staff('c5191-member', None)
        Membership.objects.create(user=u, organization=self.b, role=Role.ADMIN, is_active=True)
        self.assertTrue(access.can_view(_req(u), self.b))
        self.assertFalse(access.can_view(_req(u), self.a))
