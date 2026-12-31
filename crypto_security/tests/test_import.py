import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from assets.models import Asset
from crypto_security import importing
from crypto_security.engine import cbom
from crypto_security.models import (
    CollectionAuthorization,
    CryptoRecord,
    CryptoSecuritySettings,
    ImportRun,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests

HEADER = 'Hostname,Category,Component,Algorithm,Key length,Used for,State\n'
KEY = '-----BEGIN ' + 'PRIVATE KEY-----'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ImportTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.client.force_login(self.root)

    def upload(self, text, name='crypto.csv', **extra):
        data = text if isinstance(text, bytes) else text.encode()
        return self.client.post(self.url('import', self.org.pk), {'file': SimpleUploadedFile(name, data), **extra})

    def confirm(self, action='import'):
        run = ImportRun.objects.get()
        page = self.client.get(self.url('import_run', self.org.pk, run.pk))
        self.client.post(self.url('import_run', self.org.pk, run.pk), {'action': action})
        run.refresh_from_db()
        return page, run

    def test_preview_stores_nothing_and_confirm_imports_what_is_covered(self):
        self.approved(assets=[self.asset])
        self.upload(HEADER + 'fw-1,VPN,Tunnel,RSA,2048,Digital signature,enabled\nsrv-1,VPN,x,AES-256-GCM,,,enabled\n'
                    'nobody,VPN,x,AES,256,,enabled\nfw-1,Nonsense,x,AES,256,,enabled\n')
        self.assertFalse(CryptoRecord.objects.exists())
        page, run = self.confirm()
        for text in ('1 record can be imported', 'No asset has this name: 1', 'Unknown category: 1',
                     'No authorization covers it: 1'):
            self.assertContains(page, text)
        record = CryptoRecord.objects.get()
        self.assertEqual((record.asset, record.algorithm_name, record.purpose), (self.asset, 'RSA-2048', 'signature'))
        self.assertEqual((run.status, run.stage_name, run.counts['created']), ('done', '', 1))

    def test_same_name_twice_is_not_guessed(self):
        self.approved(all_assets=True)
        Asset.objects.create(organization=self.org, name='FW-1', asset_type='firewall')
        self.upload(HEADER + 'fw-1,VPN,x,RSA,2048,,enabled\n')
        self.assertContains(self.confirm()[0], 'Several assets have this name: 1')

    def test_files_with_secrets_are_refused_and_not_stored(self):
        for text in ('Category,Algorithm,Password\nVPN,AES-256,x\n', 'Category,Algorithm,PSK\nVPN,AES-256,x\n',
                     HEADER + f'fw-1,VPN,"{KEY}",RSA,2048,,enabled\n'):
            page = self.upload(text)
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, 'Remove it and try again')
        self.assertFalse(ImportRun.objects.exists())

    def test_wrong_files_are_refused(self):
        for name, data in (('a.exe', b'MZ'), ('a.csv', b'one,two\n1,2\n'), ('a.json', b'{"bomFormat": "CycloneDX"}'),
                           ('a.json', b'{nope')):
            self.assertEqual(self.upload(data, name).status_code, 200, name)
        self.assertFalse(ImportRun.objects.exists())

    def test_discard_and_second_confirm_change_nothing(self):
        self.approved(all_assets=True)
        self.upload(HEADER + 'fw-1,VPN,x,RSA,2048,,enabled\n')
        run = self.confirm('discard')[1]
        self.assertEqual((run.status, run.stage_name), ('discarded', ''))
        self.client.post(self.url('import_run', self.org.pk, run.pk), {'action': 'import'})
        self.assertFalse(CryptoRecord.objects.exists())

    def test_a_revoked_scope_between_preview_and_confirm_stops_the_import(self):
        self.approved(all_assets=True)
        self.upload(HEADER + 'fw-1,VPN,x,RSA,2048,,enabled\n')
        CollectionAuthorization.objects.update(status='revoked')
        self.assertEqual(self.confirm()[1].counts['refused'], {'not_authorized': 1})
        self.assertFalse(CryptoRecord.objects.exists())

    def test_large_files_wait_for_the_scheduler_and_the_stop_holds_them(self):
        self.approved(all_assets=True)
        self.upload(HEADER + ''.join(f'fw-1,VPN,c{n},RSA,2048,,enabled\n'
                                     for n in range(importing.INLINE_LIMIT + 1)))
        self.assertEqual(self.confirm()[1].status, 'queued')
        self.client.post(self.url('emergency_stop'), {'action': 'stop'})
        call_command('crypto_security_run', verbosity=0)
        self.assertEqual(ImportRun.objects.get().status, 'queued')
        CryptoSecuritySettings.objects.update(suspended_at=None)
        call_command('crypto_security_run', verbosity=0)
        self.assertEqual((ImportRun.objects.get().status, CryptoRecord.objects.count()),
                         ('done', importing.INLINE_LIMIT + 1))

    def test_cbom_round_trip(self):
        self.approved(all_assets=True, source='cbom', categories=['software'])
        doc = {'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'components': [
            {'type': 'cryptographic-asset', 'bom-ref': 'a', 'name': 'ML-KEM-768', 'cryptoProperties': {
                'assetType': 'algorithm', 'algorithmProperties': {'primitive': 'kem'}}}]}
        self.upload(json.dumps(doc), 'bom.json', category='software', asset=self.asset.pk, component='Payroll')
        self.confirm()
        record = CryptoRecord.objects.select_related('current').get()
        self.assertEqual((record.component, record.current.state), ('Payroll', 'supported'))
        page = self.client.get(self.url('export', self.org.pk), {'format': 'cbom'})
        self.assertEqual([c.algorithm for c in cbom.read(page.content).components], ['ML-KEM-768'])

    def test_csv_export_neutralises_formulas_and_needs_the_permission(self):
        self.approved(all_assets=True)
        self.upload(HEADER + 'fw-1,VPN,"=cmd()",RSA,2048,,enabled\n')
        self.confirm()
        page = self.client.get(self.url('export', self.org.pk))
        self.assertNotIn(b',=cmd()', b''.join(page.streaming_content))
        self.client.force_login(self.plain)
        for name in ('export', 'import', 'import_template'):
            self.assertEqual(self.client.get(self.url(name, self.org.pk)).status_code, 404)

    def test_a_run_of_another_customer_is_not_found(self):
        self.approved(all_assets=True)
        self.upload(HEADER + 'fw-1,VPN,x,RSA,2048,,enabled\n')
        url = reverse('crypto_security:import_run', args=[self.other.pk, ImportRun.objects.get().pk])
        self.assertEqual(self.client.get(url).status_code, 404)
