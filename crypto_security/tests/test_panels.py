from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import SystemSetting
from crypto_security import findings
from crypto_security.ingest import Fact, store
from crypto_security.models import CryptoRecord
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PanelTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        store(self.org, [Fact('vpn', 'RSA-1024', 'signature', 'enabled', 'high', self.asset, 'Tunnel',
                              source_record='row 7')], source='import')
        findings.refresh(self.org)
        self.client.force_login(self.root)

    def switch_off(self):
        row = SystemSetting.get_settings()
        row.crypto_security_enabled = False
        row.save()

    def test_customer_page_section(self):
        url = reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=crypto'
        page = self.client.get(url)
        self.assertContains(page, 'Open Cryptographic Security')
        self.assertContains(page, 'RSA below 2048 bits')
        self.switch_off()
        self.assertEqual(self.client.get(url).status_code, 404)      # the tab is gone, like any unknown one

    def test_asset_page_panel(self):
        url = reverse('assets:asset_detail', args=[self.asset.pk])
        self.client.get(reverse('accounts:switch_organization', args=[self.org.pk]))
        self.assertContains(self.client.get(url), 'crypto-panel-title')
        self.switch_off()
        self.assertNotContains(self.client.get(url), 'crypto-panel-title')

    def test_record_history_survives_the_asset(self):
        row = CryptoRecord.objects.get()
        store(self.org, [Fact('vpn', 'RSA-1024', 'signature', 'disabled', 'high', self.asset, 'Tunnel')],
              source='import')
        self.asset.delete()
        page = self.client.get(self.url('record', self.org.pk, row.pk))
        for text in ('no longer in the asset list', 'Enabled', 'Disabled', 'row 7', 'RSA below 2048 bits'):
            self.assertContains(page, text)
        self.assertEqual(self.client.get(self.url('record', self.other.pk, row.pk)).status_code, 404)
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url('record', self.org.pk, row.pk)).status_code, 404)
