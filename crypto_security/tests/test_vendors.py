from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from assets.models import Asset
from crypto_security import readiness, vendors
from crypto_security.ingest import Fact, store
from crypto_security.models import CryptoRecord, VendorProduct
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VendorTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        self.client.force_login(self.root)
        self.row = VendorProduct.objects.create(vendor='Acme', product='Gate', status='announced', source='Notes',
                                                verified_on=timezone.localdate())

    def post(self, **changes):
        data = {'vendor': 'Acme', 'product': 'Router', 'status': 'unknown', 'post_quantum': 'unknown',
                'hybrid': 'unknown', 'confidence': 'unknown', **changes}
        return self.client.post(self.url('vendor_new'), data)

    def test_statements_need_a_source_and_a_date(self):
        self.assertEqual(self.post(status='supported').status_code, 200)
        self.assertEqual(self.post(status='supported', source='Release notes').status_code, 200)
        self.assertEqual(self.post(documentation_url='http://vendor.example/doc').status_code, 200)
        self.assertEqual(self.post(documentation_url='javascript:alert(1)').status_code, 200)
        self.assertFalse(VendorProduct.objects.filter(product='Router').exists())
        self.assertEqual(self.post(status='supported', source='Notes', verified_on='2026-12-01').status_code, 302)

    def test_an_announcement_is_not_available(self):
        self.assertFalse(self.row.available)
        self.assertContains(self.client.get(self.url('vendor_detail', self.row.pk)), 'Not generally available')

    def test_old_statements_are_marked(self):
        self.assertFalse(vendors.due(self.row))
        self.assertTrue(vendors.due(self.row, timezone.localdate() + timedelta(days=181)))

    def test_directory_prefers_the_closest_name(self):
        pro = VendorProduct.objects.create(vendor='ACME', product='Gate Pro')
        found = vendors.Directory()
        self.assertEqual(found.find('acme', 'Gate Pro 200'), pro)
        self.assertEqual(found.find('Acme', 'gate 100'), self.row)
        self.assertIsNone(found.find('Other', 'Gate'))
        self.assertIsNone(found.find('', ''))

    def test_readiness_names_the_vendor_answer_and_keeps_the_status(self):
        store(self.org, [Fact('vpn', 'RSA-2048', 'key_establishment', 'enabled', 'high', self.asset, 'Gate 100',
                              vendor='Acme')], source='import')
        place = readiness.report(self.org)['places'][0]
        self.assertEqual((place['status'], place['vendor'].status), ('vendor', 'announced'))

    def test_usage_shows_only_customers_the_person_may_see(self):
        for org in (self.org, self.other):
            Asset.objects.create(organization=org, name=f'gw-{org.pk}', asset_type='firewall', manufacturer='Acme',
                                 model='Gate 100')
        self.assertEqual(vendors.assets(self.row, {self.org.pk}).count(), 1)
        self.assertEqual(vendors.assets(self.row, set()).count(), 0)
        self.assertEqual(vendors.records(self.row, set()).count(), CryptoRecord.objects.none().count())

    def test_letter_names_no_customer_and_nothing_is_sent(self):
        self.row.open_questions = 'Is there a trial?'
        text = vendors.letter(self.row)
        self.assertIn('9. Is there a trial?', text)
        self.assertNotIn(self.org.name, text)

    def test_only_the_install_wide_permission_edits(self):
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url('vendor_edit', self.row.pk)).status_code, 403)
        self.assertEqual(self.client.get(self.url('vendor_list')).status_code, 403)
