from datetime import timedelta
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from audit.models import AuditLog
from crypto_security import capability, collect, readiness
from crypto_security.models import (
    CollectionAuthorization,
    CryptoRecord,
    CryptoSecuritySettings,
    Observation,
    ScopeSwitch,
)
from customer360.models import BackupPlan, VPNConnection
from integrations.models import RMMConnection, RMMDevice, RMMSoftware
from mdm.models import MdmConnection, MdmDevice
from monitoring.models import WebsiteMonitor
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests

HOUR = timedelta(hours=1)


class CapabilityTests(SimpleTestCase):
    def test_only_versions_the_vendor_names(self):
        yes = (('windows', 'Windows 11 Pro 10.0.26100'), ('windows', 'Windows 11 Pro - 24H2/26100'), ('windows', 'Windows 11 25H2'),
               ('windows', 'Windows Server 2025 Standard'), ('macos', 'macOS 26.1'), ('ios', 'iOS 26'))
        no = (('windows', 'Windows 11 Pro 10.0.22631'), ('windows', 'Windows 11 Pro - 23H2/22631'), ('windows', 'Windows 11'),
              ('windows', 'Windows 10 Enterprise 10.0.19045'), ('windows', 'Windows Server 2022 Standard (20348)'),
              ('macos', '15.6'), ('ios', ''), ('linux', 'Ubuntu 26.04'), ('android', '26'))
        for kind, version in yes:
            self.assertIsNotNone(capability.of_system(kind, version), version)
        for kind, version in no:
            self.assertIsNone(capability.of_system(kind, version), version)

    def test_software_is_recognized_by_its_whole_name(self):
        for name, version, found in (('OpenSSL', '3.5.1', capability.OPENSSL), ('OpenSSL 3.6.0 (64-bit)', '', capability.OPENSSL),
                                     ('OpenSSL', '3.4.9', None), ('OpenSSL', '', None), ('OpenSSL Viewer', '9.0', None),
                                     ('openssh-server', '9.9p1', capability.OPENSSH), ('OpenSSH', '9.8', None), ('PuTTY', '10', None)):
            self.assertIs(capability.of_software(name, version), found, (name, version))

    def test_every_statement_names_its_source(self):
        for row in capability.ALL:
            self.assertTrue(row.url.startswith('https://') and row.source and row.note, row.product)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CollectTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org, self.other)
        self.now = timezone.now()
        self.monitor = WebsiteMonitor.objects.create(
            organization=self.org, name='Shop', url='https://shop.example', ssl_enabled=True, status='active', last_checked_at=self.now,
            ssl_key='RSA-2048', ssl_signature='sha256WithRSAEncryption', ssl_cipher='TLS_AES_256_GCM_SHA384')

    def scope(self, source='clientst0r', **kwargs):
        return self.approved(source=source, **{'all_assets': True, 'categories': ['web_hosting', 'vpn', 'backup', 'endpoints', 'software'],
                                               **kwargs})

    def found(self):
        return {(r.component, r.algorithm_name, r.purpose, r.current.state) for r in CryptoRecord.objects.select_related('current')}

    def test_nothing_without_an_authorization_or_with_a_switch_off(self):
        self.assertEqual(collect.run_due(self.now), 0)
        self.draft(source='clientst0r', all_assets=True)
        self.assertEqual(collect.run_due(self.now), 0)
        self.scope()
        for off in (lambda: CryptoSecuritySettings.objects.update(collection_enabled=False),
                    lambda: ScopeSwitch.objects.update(enabled=False)):
            off()
            self.assertEqual(collect.run_due(self.now), 0)
            CryptoSecuritySettings.objects.update(collection_enabled=True)
        self.assertFalse(Observation.objects.exists())

    def test_website_checks_become_observed_evidence(self):
        self.scope()
        self.assertEqual(collect.run_due(self.now), 1)
        self.assertEqual(self.found(), {
            ('Shop: certificate key', 'RSA-2048', 'signature', 'observed'),
            ('Shop: signature of the issuer', 'sha256WithRSAEncryption', 'certificate', 'observed'),
            ('Shop: connection', 'AES-256-GCM', 'bulk_encryption', 'observed')})

    def test_a_check_that_failed_proves_nothing(self):
        self.scope()
        for change in ({'last_error': ' Certificate details unavailable: expired'}, {'status': 'down', 'last_error': ''},
                       {'status': 'active', 'ssl_key': ''}):
            WebsiteMonitor.objects.update(**change)
            CollectionAuthorization.objects.update(collected_at=None)
            collect.run_due(self.now)
            self.assertEqual(self.found(), set(), change)

    def test_a_replaced_key_ends_the_old_use_but_a_deleted_monitor_does_not(self):
        self.scope()
        collect.run_due(self.now)
        WebsiteMonitor.objects.update(ssl_key='P-256', last_checked_at=self.now + 25 * HOUR)
        collect.run_due(self.now + 25 * HOUR)
        states = {name: state for part, name, _purpose, state in self.found() if part == 'Shop: certificate key'}
        self.assertEqual(states, {'RSA-2048': 'removed', 'P-256': 'observed'})
        self.monitor.delete()
        collect.run_due(self.now + 50 * HOUR)
        self.assertEqual(CryptoRecord.objects.get(algorithm_name='P-256').current.state, 'observed')

    def test_documentation_is_a_statement_and_gaps_stay_unknown(self):
        self.monitor.delete()
        VPNConnection.objects.create(organization=self.org, name='Branch', protocol='WireGuard', gateway_asset=self.asset)
        VPNConnection.objects.create(organization=self.org, name='Old', protocol='IPsec IKEv2')
        BackupPlan.objects.create(organization=self.org, name='Nightly', encrypted=True)
        BackupPlan.objects.create(organization=self.org, name='Files', encrypted=False)
        BackupPlan.objects.create(organization=self.org, name='Cloud')
        self.scope()
        collect.run_due(self.now)
        self.assertEqual(self.found(), {
            ('Branch', 'X25519', 'key_establishment', 'manual_attested'),
            ('Branch', 'ChaCha20-Poly1305', 'bulk_encryption', 'manual_attested'),
            ('Old', 'Not recorded', 'key_establishment', 'manual_attested'),
            ('Nightly', 'Not recorded', 'storage_encryption', 'manual_attested'),
            ('Files', 'No encryption', 'storage_encryption', 'manual_attested')})
        row = CryptoRecord.objects.get(component='Nightly')
        self.assertEqual(row.algorithm_key, '')
        self.assertGreater(row.current.fresh_until, self.now + 100 * 24 * HOUR)

    def test_only_what_the_authorization_covers(self):
        VPNConnection.objects.create(organization=self.org, name='Branch', protocol='WireGuard', gateway_asset=self.asset)
        VPNConnection.objects.create(organization=self.org, name='Hidden', protocol='WireGuard', gateway_asset=self.asset2)
        row = self.scope(all_assets=False, assets=[self.asset], categories=['vpn'])
        collect.run_due(self.now)
        self.assertEqual({part for part, *_rest in self.found()}, {'Branch'})
        row.refresh_from_db()
        self.assertIn('outside the authorizations: 5', row.collected_note)

    def devices(self):
        shared = {'connection': RMMConnection.objects.create(organization=self.org, provider_type='tactical_rmm', name='RMM'),
                  'organization': self.org}
        pc = RMMDevice.objects.create(**shared, external_id='1', device_name='PC-1', os_type='windows', os_version='Windows 11 24H2',
                                      last_seen=self.now, linked_asset=self.asset)
        RMMSoftware.objects.create(**shared, device=pc, name='OpenSSL', version='3.5.2')
        RMMSoftware.objects.create(**shared, device=pc, name='OpenSSL', version='1.1.1')
        phones = MdmConnection.objects.create(organization=self.org, provider='intune', name='MDM')
        for number, encrypted in enumerate((True, False, None)):
            MdmDevice.objects.create(connection=phones, organization=self.org, provider_id=str(number), name=f'Phone {number}',
                                     platform='ios', os_version='18.1', encrypted=encrypted)

    def test_integrations_show_capability_not_use(self):
        self.devices()
        self.scope('rmm')
        self.scope('mdm')
        self.assertEqual(collect.run_due(self.now), 2)
        self.assertEqual({state for part, *_rest, state in self.found() if part in ('Windows', 'OpenSSL')}, {'supported'})
        self.assertEqual({(part, name) for part, name, *_rest in self.found() if 'Phone' in part},
                         {('Phone 0: device storage', 'Not recorded'), ('Phone 1: device storage', 'No encryption')})
        report = readiness.report(self.org, self.now)['metrics']
        self.assertGreater(report['capable'], 0)
        self.assertEqual((report['deployed'], report['verified']), (0, 0))

    def test_integrations_have_their_own_switch(self):
        self.devices()
        self.scope('rmm')
        CryptoSecuritySettings.objects.update(integrations_enabled=False)
        collect.run_due(self.now)
        self.assertFalse(CryptoRecord.objects.exists())

    def test_the_interval_is_kept_and_a_failure_waits(self):
        row = self.scope(min_interval_minutes=1440)
        self.assertEqual([collect.run_due(self.now + n * HOUR) for n in (0, 1, 23, 25)], [1, 0, 0, 1])
        later = self.now + 50 * HOUR
        with mock.patch.object(collect, 'collect', side_effect=RuntimeError), self.assertLogs('crypto_security.collect', 'ERROR'):
            self.assertEqual(collect.run_due(later), 0)
        row.refresh_from_db()
        self.assertEqual((row.collected_note, collect.next_time(row)), ('The last collection failed.', later + HOUR))

    def test_another_customers_records_are_never_read(self):
        VPNConnection.objects.create(organization=self.org, name='Wrong', protocol='WireGuard', gateway_asset=self.foreign)
        self.approved(organization=self.other, source='clientst0r', all_assets=True, categories=['web_hosting', 'vpn'])
        collect.run_due(self.now)
        self.assertFalse(CryptoRecord.objects.exists())
        self.scope()
        collect.run_due(self.now + HOUR)
        self.assertEqual({r.asset for r in CryptoRecord.objects.filter(component='Wrong')}, {None})

    def test_the_readiness_page_names_the_sources(self):
        self.client.force_login(self.root)
        page = self.client.get(self.url('readiness', self.org.pk))
        for row in capability.ALL:
            self.assertContains(page, row.url)

    def test_collect_now(self):
        row = self.scope()
        self.client.force_login(self.root)
        url = self.url('scope_collect', self.org.pk, row.pk)
        page = self.client.post(url, follow=True)
        self.assertContains(page, 'New: 3')
        self.assertContains(self.client.post(url, follow=True), 'Nothing was collected')
        self.assertEqual(AuditLog.objects.filter(extra_data__event='crypto_collected').count(), 1)
        self.client.force_login(self.plain)
        self.assertIn(self.client.post(url).status_code, (403, 404))
