"""51.91: integration connections in global view for technicians limited to
some customers (integrations.ownership.platform_scope), and the global-view
customer picker on the Integrations page.

A technician whose global role grants integrations_view but whose client
scope is narrowed to customer A is not platform staff: in global view they
open only connections owned by A, never B's (a Microsoft 365 tenant's users,
licenses and mailboxes) and never a platform-owned one; the customer picker
lists only the customers they may select. A technician who reaches every
customer sees no change.
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import UserType
from accounts.tests_access_groups import bare_role
from core.models import Organization
from integrations.models import M365Connection, UnifiConnection
from integrations.ownership import (can_manage_platform, can_open_global_integrations, can_view_platform,
                                    platform_scope)
from psa.tests._base import TEST_MIDDLEWARE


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


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PlatformScopeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.a = Organization.objects.create(name='Plat Alpha 5191', slug='p5191-a')
        self.b = Organization.objects.create(name='Plat Bravo 5191', slug='p5191-b')
        self.m365_a = M365Connection.objects.create(organization=self.a, name='TENANT-A-5191', tenant_id='t-a')
        self.m365_b = M365Connection.objects.create(organization=self.b, name='TENANT-B-5191', tenant_id='t-b')
        self.platform = UnifiConnection.objects.create(organization=None, name='PLATFORM-UNIFI-5191',
                                                       host='https://unifi.example.test')
        viewer = bare_role('Plat 51.91 viewer', integrations_view=True, integrations_sync=True)
        admin = bare_role('Plat 51.91 admin', integrations_view=True, integrations_sync=True,
                          integrations_configure=True)
        self.full = _staff('p5191-full', viewer)
        self.only_a = _staff('p5191-a', viewer, 'selected', [self.a])
        self.admin_a = _staff('p5191-admin-a', admin, 'selected', [self.a])
        self.full_admin = _staff('p5191-admin', admin)

    def login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['global_view_mode'] = True
        s.save()
        return c

    def test_helpers(self):
        self.assertTrue(can_view_platform(self.full))
        self.assertIsNone(platform_scope(self.full, 'read'))
        self.assertTrue(can_manage_platform(self.full_admin))
        # Narrowed client scope: not platform staff, only A's own connections.
        self.assertFalse(can_view_platform(self.only_a))
        self.assertEqual(platform_scope(self.only_a, 'read'), {self.a.pk})
        self.assertEqual(platform_scope(self.only_a, 'write'), {self.a.pk})
        self.assertFalse(can_manage_platform(self.admin_a))
        self.assertEqual(platform_scope(self.admin_a, 'admin'), set())
        self.assertTrue(can_open_global_integrations(self.only_a))

    def test_connection_queryset_in_global_view(self):
        from types import SimpleNamespace
        from integrations.ownership import connection_queryset

        def rows(user, model, level='read'):
            return set(connection_queryset(SimpleNamespace(user=user, current_organization=None), model, level))
        self.assertEqual(rows(self.only_a, M365Connection), {self.m365_a})
        self.assertEqual(rows(self.only_a, M365Connection, 'write'), {self.m365_a})
        self.assertEqual(rows(self.only_a, UnifiConnection), set())
        self.assertEqual(rows(self.admin_a, M365Connection, 'admin'), set())
        self.assertEqual(rows(self.full, M365Connection), {self.m365_a, self.m365_b})
        self.assertEqual(rows(self.full, UnifiConnection), {self.platform})
        self.assertEqual(rows(self.full_admin, M365Connection, 'admin'), {self.m365_a, self.m365_b})

    def test_integration_list(self):
        page = self.login(self.only_a).get(reverse('integrations:integration_list')).content.decode()
        self.assertIn('TENANT-A-5191', page)
        self.assertNotIn('TENANT-B-5191', page)
        self.assertNotIn('PLATFORM-UNIFI-5191', page)
        page = self.login(self.full).get(reverse('integrations:integration_list')).content.decode()
        for name in ('TENANT-A-5191', 'TENANT-B-5191', 'PLATFORM-UNIFI-5191'):
            self.assertIn(name, page)

    def test_connection_pages(self):
        c = self.login(self.only_a)
        self.assertEqual(c.get(reverse('integrations:m365_detail', args=[self.m365_a.pk])).status_code, 200)
        self.assertEqual(c.get(reverse('integrations:m365_detail', args=[self.m365_b.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('integrations:unifi_detail', args=[self.platform.pk])).status_code, 404)
        full = self.login(self.full)
        self.assertEqual(full.get(reverse('integrations:m365_detail', args=[self.m365_b.pk])).status_code, 200)
        self.assertEqual(full.get(reverse('integrations:unifi_detail', args=[self.platform.pk])).status_code, 200)

    def test_global_view_customer_picker(self):
        """The global-view picker lists the customers the technician may
        select (navigable_org_ids), as the customer switcher; before, every
        active customer. A client-scoped technician is normally placed inside
        a customer by the middleware, so the page's global-view branch is
        driven directly here."""
        from unittest import mock
        with mock.patch('integrations.views.overview.get_request_organization', return_value=None):
            r = self.login(self.only_a).get(reverse('integrations:integration_list'))
            self.assertEqual(r.status_code, 200)
            self.assertEqual({o.pk for o in r.context['pick_orgs']}, {self.a.pk})
            r = self.login(self.full).get(reverse('integrations:integration_list'))
            self.assertTrue({self.a.pk, self.b.pk} <= {o.pk for o in r.context['pick_orgs']})
