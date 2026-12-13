"""Equipment catalog lists are for MSP staff only (roadmap 112.8)."""
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, UserProfile, UserType
from assets.models import Vendor
from assets.tests import TEST_MIDDLEWARE, _login_in_org
from core.models import Organization


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class EquipmentCatalogAccessTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name='Cat Org', slug='cat-org')
        self.vendor = Vendor.objects.create(name='Acme Networks', slug='acme-networks-catalog-test')
        self.urls = [reverse('assets:vendor_list'),
                     reverse('assets:vendor_detail', args=[self.vendor.pk]),
                     reverse('assets:equipment_model_list')]

    def _user(self, name, staff):
        u = User.objects.create_user(name, password='pw')
        Membership.objects.create(user=u, organization=self.org, role=Role.OWNER, is_active=True)
        if staff:
            UserProfile.objects.filter(user=u).update(user_type=UserType.STAFF)
            u = User.objects.get(pk=u.pk)
        c = Client()
        _login_in_org(c, u, self.org)
        return c

    def test_customer_user_gets_403(self):
        c = self._user('cust-owner', staff=False)
        for url in self.urls:
            self.assertEqual(c.get(url).status_code, 403, url)

    def test_msp_staff_can_view(self):
        c = self._user('tech', staff=True)
        for url in self.urls:
            self.assertEqual(c.get(url).status_code, 200, url)
        self.assertContains(c.get(self.urls[0]), 'Acme Networks')

    def test_anonymous_is_sent_to_sign_in(self):
        r = Client().get(self.urls[0])
        self.assertEqual(r.status_code, 302)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class EquipmentModelCrudTests(TestCase):
    """Create, read, update and the JSON lookups for equipment models (51.100).
    equipment_model_edit used to raise NameError: EquipmentModel was never
    imported in it."""

    def setUp(self):
        from assets.models import EquipmentModel
        self.org = Organization.objects.create(name='Crud Org', slug='crud-org')
        self.vendor = Vendor.objects.create(name='Crud Vendor', slug='crud-vendor-51100')
        self.model = EquipmentModel.objects.create(
            vendor=self.vendor, model_name='CR-100', slug='crud-vendor-cr-100', equipment_type='switch')
        self.admin = User.objects.create_superuser('crud-admin', 'crud@example.invalid', 'pw')
        self.client = Client()
        _login_in_org(self.client, self.admin, self.org)

    def _form(self, **over):
        data = {'vendor': self.vendor.pk, 'model_name': 'CR-200', 'model_number': 'X-200',
                'slug': 'crud-vendor-cr-200', 'equipment_type': 'router', 'description': '',
                'rack_units': '', 'datasheet_url': '', 'documentation_url': '',
                'release_date': '', 'eol_date': '', 'eos_date': '', 'is_active': 'on'}
        data.update(over)
        return data

    def test_create(self):
        from assets.models import EquipmentModel
        r = self.client.post(reverse('assets:equipment_model_create'), self._form())
        created = EquipmentModel.objects.get(slug='crud-vendor-cr-200')
        self.assertRedirects(r, reverse('assets:equipment_model_detail', args=[created.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(created.vendor, self.vendor)

    def test_edit_page_renders(self):
        r = self.client.get(reverse('assets:equipment_model_edit', args=[self.model.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'CR-100')

    def test_edit_saves(self):
        url = reverse('assets:equipment_model_edit', args=[self.model.pk])
        r = self.client.post(url, self._form(model_name='CR-100 Rev B', slug='crud-vendor-cr-100'))
        self.assertRedirects(r, reverse('assets:equipment_model_detail', args=[self.model.pk]),
                             fetch_redirect_response=False)
        self.model.refresh_from_db()
        self.assertEqual(self.model.model_name, 'CR-100 Rev B')
        self.assertEqual(self.model.equipment_type, 'router')

    def test_edit_unknown_model_is_404(self):
        r = self.client.get(reverse('assets:equipment_model_edit', args=[999999]))
        self.assertEqual(r.status_code, 404)

    def test_list_detail_and_api(self):
        self.assertContains(self.client.get(reverse('assets:equipment_model_list')), 'CR-100')
        self.assertEqual(
            self.client.get(reverse('assets:equipment_model_detail', args=[self.model.pk])).status_code, 200)
        r = self.client.get(reverse('assets:equipment_model_api', args=[self.model.pk]))
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse('assets:equipment_models_by_vendor_api', args=[self.vendor.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('CR-100', r.content.decode())

    def test_customer_user_cannot_edit(self):
        u = User.objects.create_user('crud-cust', password='pw')
        Membership.objects.create(user=u, organization=self.org, role=Role.OWNER, is_active=True)
        c = Client()
        _login_in_org(c, u, self.org)
        url = reverse('assets:equipment_model_edit', args=[self.model.pk])
        self.assertEqual(c.get(url).status_code, 403)
        self.assertEqual(c.post(url, self._form(model_name='hijack', slug='crud-vendor-cr-100')).status_code, 403)
        self.model.refresh_from_db()
        self.assertEqual(self.model.model_name, 'CR-100')
