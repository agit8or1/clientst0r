"""Per-customer Microsoft 365 document locations on a platform connection (51.59).

A platform administrator assigns allowed locations of the MSP's own tenant to
one customer. MSP staff working in that customer browse, link, create, import
and export there through the platform connection; other customers, customer
users and platform-wide locations stay out of reach. Microsoft is replaced at
the HTTP layer by the FakeMicrosoft of tests_m365docs.
"""
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from audit.models import AuditLog
from integrations.m365docs import access
from integrations.models import LinkedCloudDocument, M365AllowedLocation, M365Connection
from integrations.tests_m365docs import DRIVE, OTHER_DRIVE, TENANT, TEST_MIDDLEWARE, M365DocsBase
from psa.tests._base import _make_msp_tech


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PlatformCustomerLocationTests(M365DocsBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.tech = User.objects.create_user('m365-cl-tech', 'tech@example.com', 'x')
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.EDITOR,
                                  is_active=True)
        Membership.objects.create(user=cls.tech, organization=cls.other_org, role=Role.EDITOR,
                                  is_active=True)
        _make_msp_tech(cls.tech)
        cls.root = User.objects.create_superuser('m365-cl-root', 'root@example.com', 'x')

    def setUp(self):
        super().setUp()
        self.platform = M365Connection(organization=None, name='MSP tenant', tenant_id=TENANT,
                                       cached_data={'users': [1]}, docs_enabled=True,
                                       docs_access='readwrite', docs_sharepoint='all',
                                       docs_sharepoint_host='contoso.sharepoint.com')
        self.platform.set_credentials({'client_id': 'msp-app', 'client_secret': 'msp-secret'})
        self.platform.save()
        # Folder Contracts (F1) belongs to Org A; the drive-B library is platform-wide.
        self.cust_loc = M365AllowedLocation.objects.create(
            connection=self.platform, organization=self.org, kind='folder', drive_id=DRIVE,
            item_id='F1', display_name='Org A contracts')
        self.platform_loc = M365AllowedLocation.objects.create(
            connection=self.platform, organization=None, kind='drive', drive_id=OTHER_DRIVE,
            display_name='MSP internal')
        self.grant(self.tech, conn=self.platform)

    def global_login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['global_view_mode'] = True
        s.pop('current_organization_id', None)
        s.save()

    # -- configuration -----------------------------------------------------

    def test_platform_admin_assigns_location_to_a_customer(self):
        self.grant(self.root, conn=self.platform)
        self.global_login(self.root)
        url = reverse('integrations:m365docs_location_add', args=[self.platform.pk])
        resp = self.client.post(url, {'kind': 'folder', 'drive_id': DRIVE, 'item_id': 'F2',
                                      'customer': str(self.other_org.pk)})
        self.assertEqual(resp.status_code, 302)
        loc = M365AllowedLocation.objects.get(connection=self.platform, item_id='F2')
        self.assertEqual(loc.organization_id, self.other_org.pk)
        entry = AuditLog.objects.filter(extra_data__office_event='m365_location_add').latest('pk')
        self.assertEqual(entry.extra_data.get('customer'), self.other_org.pk)
        # Each user's own OneDrive is never a customer's location.
        self.client.post(url, {'kind': 'my_onedrive', 'customer': str(self.org.pk)})
        self.assertFalse(M365AllowedLocation.objects.filter(kind='my_onedrive').exists())
        # The same folder cannot silently move to another customer.
        self.client.post(url, {'kind': 'folder', 'drive_id': DRIVE, 'item_id': 'F2',
                               'customer': str(self.org.pk)})
        loc.refresh_from_db()
        self.assertEqual(loc.organization_id, self.other_org.pk)
        # The settings page lists customer locations and offers the customer choice.
        resp = self.client.get(reverse('integrations:m365docs_settings', args=[self.platform.pk]))
        self.assertContains(resp, 'Assigned to customers')
        self.assertContains(resp, 'Org A contracts')
        self.assertContains(resp, 'name="customer"')
        self.assertNotContains(resp, 'onclick')
        # Remove a customer's location from global view.
        self.client.post(reverse('integrations:m365docs_location_delete',
                                 args=[self.platform.pk, loc.pk]))
        self.assertFalse(M365AllowedLocation.objects.filter(pk=loc.pk).exists())

    def test_customer_choice_refused_on_a_customers_own_connection(self):
        self.grant(self.owner)
        self.login(self.owner)
        url = reverse('integrations:m365docs_location_add', args=[self.conn.pk])
        self.client.post(url, {'kind': 'folder', 'drive_id': DRIVE, 'item_id': 'F2',
                               'customer': str(self.other_org.pk)})
        self.assertFalse(M365AllowedLocation.objects.filter(connection=self.conn).exists())

    def test_platform_settings_not_configurable_inside_a_customer(self):
        self.login(self.root)
        url = reverse('integrations:m365docs_location_add', args=[self.platform.pk])
        resp = self.client.post(url, {'kind': 'folder', 'drive_id': DRIVE, 'item_id': 'F2',
                                      'customer': str(self.org.pk)})
        self.assertEqual(resp.status_code, 403)

    # -- use inside the customer ---------------------------------------------

    def test_staff_see_and_browse_customer_locations_only(self):
        conns = access.connections_for(self.tech, self.org)
        self.assertIn(self.platform.pk, [c.pk for c in conns])
        bound = next(c for c in conns if c.pk == self.platform.pk)
        self.assertEqual([loc.pk for loc in access.locations(bound)], [self.cust_loc.pk])
        self.login(self.tech)
        resp = self.client.get(reverse('integrations:m365docs_home'))
        self.assertContains(resp, 'Org A contracts')
        self.assertNotContains(resp, 'MSP internal')
        settings_url = reverse('integrations:m365docs_settings', args=[self.platform.pk])
        self.assertNotContains(resp, f'href="{settings_url}"')
        url = reverse('integrations:m365docs_browse', args=[self.platform.pk])
        resp = self.client.get(url, {'loc': self.cust_loc.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '2026')
        # The platform-wide location is not reachable from a customer.
        resp = self.client.get(url, {'loc': self.platform_loc.pk})
        self.assertEqual(resp.status_code, 404)

    def test_other_customer_gets_nothing(self):
        self.assertNotIn(self.platform.pk,
                         [c.pk for c in access.connections_for(self.tech, self.other_org)])
        self.login(self.tech, self.other_org)
        url = reverse('integrations:m365docs_browse', args=[self.platform.pk])
        self.assertEqual(self.client.get(url, {'loc': self.cust_loc.pk}).status_code, 404)
        resp = self.client.post(reverse('integrations:m365docs_link', args=[self.platform.pk]),
                                {'drive': DRIVE, 'item': 'D1', 'for': 'org'})
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(LinkedCloudDocument.objects.exists())

    def test_customer_users_never_use_the_platform_connection(self):
        self.grant(self.owner, conn=self.platform)
        self.assertNotIn(self.platform.pk,
                         [c.pk for c in access.connections_for(self.owner, self.org)])
        self.login(self.owner)
        url = reverse('integrations:m365docs_browse', args=[self.platform.pk])
        self.assertEqual(self.client.get(url, {'loc': self.cust_loc.pk}).status_code, 404)

    def test_link_is_stored_on_the_customer_and_opens_there_only(self):
        self.login(self.tech)
        resp = self.client.post(reverse('integrations:m365docs_link', args=[self.platform.pk]),
                                {'drive': DRIVE, 'item': 'D1', 'for': 'org'})
        self.assertEqual(resp.status_code, 302)
        row = LinkedCloudDocument.objects.get()
        self.assertEqual((row.connection_id, row.organization_id, row.location_id),
                         (self.platform.pk, self.org.pk, self.cust_loc.pk))
        entry = AuditLog.objects.filter(extra_data__office_event='m365_link').latest('pk')
        self.assertEqual(entry.organization_id, self.org.pk)
        resp = self.client.post(reverse('integrations:m365docs_open', args=[row.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp['Location'].startswith('https://contoso.sharepoint.com/'))
        # Outside the customer's folder: refused.
        self.client.post(reverse('integrations:m365docs_link', args=[self.platform.pk]),
                         {'drive': DRIVE, 'item': 'D2', 'for': 'org'})
        self.assertEqual(LinkedCloudDocument.objects.count(), 1)
        # From another customer the link does not exist.
        self.login(self.tech, self.other_org)
        resp = self.client.post(reverse('integrations:m365docs_open', args=[row.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_unbound_platform_connection_keeps_platform_locations(self):
        self.assertEqual([loc.pk for loc in access.locations(self.platform)],
                         [self.platform_loc.pk])
        with self.assertRaises(Exception):
            access.parent_from_param('org', M365Connection.objects.get(pk=self.platform.pk))
