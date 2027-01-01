"""A location that an authorization of Cryptographic Security names stays (158.2).

The reference is on_delete=RESTRICT, so deleting used to end in a server error."""
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization, SystemSetting
from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, member
from crypto_security.models import CollectionAuthorization, ScopeSwitch
from integrations.models import RMMConnection, RMMDevice
from locations.models import Location


def authorize(organization, location):
    now = timezone.now()
    return CollectionAuthorization.objects.create(
        organization=organization, location=location, source='import', categories=['vpn'], justification='Review',
        effective_from=now, expires_at=now + timedelta(days=30))


def module(on):
    row = SystemSetting.get_settings()
    row.crypto_security_enabled = on
    row.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class LocationDeleteTests(R681Base):
    def setUp(self):
        module(True)
        self.site = Location.objects.create(organization=self.a, name='HQ')
        authorize(self.a, self.site)

    def delete(self, user):
        return self.login(user, self.a).post(reverse('locations:location_delete', args=[self.site.pk]), follow=True)

    def test_it_stays_with_the_reason(self):
        page = self.delete(self.su)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '1 authorization in Cryptographic Security')
        self.assertContains(page, 'status to Closed')
        self.assertTrue(Location.objects.filter(pk=self.site.pk).exists())

    def test_people_who_can_not_see_the_module_are_not_told_about_it(self):
        owner = member('r681_cowner', self.a, 'org_owner', role='owner')
        page = self.delete(owner)
        self.assertContains(page, 'Other records still refer to it.')
        self.assertNotContains(page, 'Cryptographic')
        self.assertNotContains(page, 'uthorization')
        self.assertTrue(Location.objects.filter(pk=self.site.pk).exists())

    def test_without_a_reference_it_is_deleted(self):
        CollectionAuthorization.objects.all().delete()
        self.assertContains(self.delete(self.su), 'deleted successfully')
        self.assertFalse(Location.objects.filter(pk=self.site.pk).exists())

    def test_the_admin_site_refuses_it_too(self):
        url = reverse('admin:locations_location_delete', args=[self.site.pk])
        self.assertEqual(self.login(self.su).post(url, {'post': 'yes'}).status_code, 200)
        self.assertTrue(Location.objects.filter(pk=self.site.pk).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OwnerDeleteTests(TestCase):
    """A customer owns a shared site that an authorization of another customer names."""

    def setUp(self):
        module(True)
        self.owner = Organization.objects.create(name='PSA-Owner', slug='psa-owner')
        self.tenant = Organization.objects.create(name='Tenant Birch', slug='tenant')
        self.target = Organization.objects.create(name='Target', slug='target')
        self.site = Location.objects.create(organization=self.owner, name='Shared', is_shared=True)
        self.site.associated_organizations.add(self.tenant)
        self.row = authorize(self.tenant, self.site)
        self.client.force_login(User.objects.create_superuser('root', password='x'))

    def kept(self):
        return Organization.objects.filter(pk=self.owner.pk).exists() and Location.objects.filter(pk=self.site.pk).exists()

    def test_delete_page(self):
        page = self.client.post(reverse('accounts:organization_delete', args=[self.owner.pk]), follow=True)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '1 authorization in Cryptographic Security')
        self.assertTrue(self.kept())

    def test_delete_page_for_an_owner_who_can_not_see_the_module(self):
        from accounts.models import Membership, Role
        user = User.objects.create_user('owner', password='x')
        Membership.objects.create(user=user, organization=self.owner, role=Role.OWNER, is_active=True)
        self.client.force_login(user)
        page = self.client.post(reverse('accounts:organization_delete', args=[self.owner.pk]), follow=True)
        self.assertContains(page, 'Other records still refer to it.')
        self.assertNotContains(page, 'Cryptographic')
        self.assertNotContains(page, 'Tenant Birch')
        self.assertTrue(self.kept())

    def test_merge(self):
        page = self.client.post(reverse('accounts:organization_merge'),
                                {'source_orgs': [self.owner.pk], 'target_org': self.target.pk}, follow=True)
        self.assertContains(page, 'Nothing was merged')
        self.assertNotContains(page, 'CollectionAuthorization')
        self.assertTrue(self.kept())

    def test_merge_of_a_customer_on_hold(self):
        self.row.delete()
        ScopeSwitch.objects.create(organization=self.owner, enabled=True, on_hold=True)
        page = self.client.post(reverse('accounts:organization_merge'),
                                {'source_orgs': [self.owner.pk], 'target_org': self.target.pk}, follow=True)
        self.assertContains(page, 'is on hold in Cryptographic Security and cannot be deleted. Nothing was merged.')
        self.assertTrue(self.kept())

    def test_an_own_authorization_goes_with_the_customer(self):
        self.row.delete()
        authorize(self.owner, self.site)
        self.client.post(reverse('accounts:organization_delete', args=[self.owner.pk]))
        self.assertFalse(Organization.objects.filter(pk=self.owner.pk).exists())

    def test_the_clean_up_command_skips_it(self):
        connection = RMMConnection.objects.create(organization=self.target, provider_type='ninjaone', name='RMM',
                                                  base_url='https://rmm.example.invalid')
        RMMDevice.objects.create(organization=self.owner, connection=connection, external_id='1', device_name='pc')
        out = StringIO()
        call_command('cleanup_imported_orgs', '--rmm', '--force', stdout=out)
        self.assertIn('other records still refer to it', out.getvalue())
        self.assertIn('Deleted 0 organizations', out.getvalue())
        self.assertTrue(self.kept())
