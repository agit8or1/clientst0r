"""Each Customer 360 section renders its data on the real customer page
(accounts:organization_detail ?tab=<key>), not only when its template is
rendered on its own."""
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from assets.models import Vendor
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE

User = get_user_model()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SectionOnCustomerPageTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from customer360.models import CustomerDomain, CustomerVendorAccount
        cls.org = Organization.objects.create(name='Render Co', slug='render-co-c360')
        cls.su = User.objects.create_superuser('c360_render_su', 'su@render.test', 'pw')
        vendor = Vendor.objects.create(name='Fibrelink Render', slug='fibrelink-render', category='isp')
        CustomerVendorAccount.objects.create(organization=cls.org, vendor=vendor, account_number='RND-77')
        CustomerDomain.objects.create(organization=cls.org, name='render-example.com')

    def tab(self, key):
        self.client.force_login(self.su)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        r = self.client.get(reverse('accounts:organization_detail', args=[self.org.pk]) + f'?tab={key}')
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_domains_tab_lists_the_domain(self):
        html = self.tab('domains')
        self.assertIn('c360-domains-h', html)
        self.assertIn('render-example.com', html)

    def test_vendors_tab_lists_the_account(self):
        html = self.tab('vendors')
        self.assertIn('c360-vendors-heading', html)
        self.assertIn('Fibrelink Render', html)

    def test_standards_tab_renders(self):
        self.assertIn('c360-standards-title', self.tab('standards'))
