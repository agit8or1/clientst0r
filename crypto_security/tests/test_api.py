import json

from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from accounts.models import RoleTemplate
from api.models import APIKey, APIKeyScope
from crypto_security import api, reports, snapshots
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoRecord,
    CryptoSecuritySettings,
    Finding,
    VendorProduct,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_reports import ReportTests
from .test_views import PageTests

BASE = '/api/crypto-security/v1/'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ApiTests(TestCase):
    draft, approved, technician = PageTests.draft, PageTests.approved, ReportTests.technician

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        cache.clear()
        turn_on(self.org, self.other)
        self.approved(all_assets=True)
        store(self.org, [Fact('vpn', 'RSA-1024', 'key_establishment', 'enabled', 'high', self.asset, part)
                         for part in ('a', 'b', 'c')], source='import')
        snapshots.assess(self.org)
        VendorProduct.objects.create(vendor='Acme', product='Portal')
        self.key = self.make_key(self.root)

    def make_key(self, user, scopes=None, scope=APIKeyScope.ALL, org=None):
        scopes = {'crypto_security': 'write'} if scopes is None else scopes or None
        _row, plain = APIKey.create_key(org or self.org, user, 'k', role='admin', scope=scope, resource_scopes=scopes)
        return Client(HTTP_AUTHORIZATION=f'Bearer {plain}')

    def get(self, path, client=None, status=200):
        got = (client or self.key).get(BASE + path)
        self.assertEqual(got.status_code, status, f'{path}: {got.content[:200]}')
        return got.json()

    def mine(self, path=''):
        return f'customers/{self.org.pk}/{path}'

    def send(self, body, path='evidence/', client=None, org=None):
        return (client or self.key).post(f'{BASE}customers/{(org or self.org).pk}/{path}', json.dumps(body),
                                         content_type='application/json')

    def test_every_resource_answers_with_its_documented_fields(self):
        listed = self.get('')
        for name, row in listed['customer_resources'].items():
            for found in self.get(self.mine(f'{name}/'))['results']:
                self.assertEqual(list(found), row['fields'], name)
        for name, row in listed['resources'].items():
            for found in self.get(f'{name}/')['results']:
                self.assertEqual(list(found), row['fields'], name)
        for path in ('summary/', 'readiness/', 'cbom/', 'audit/', 'reports/'):
            self.get(self.mine(path))
        self.get('settings/')
        self.assertEqual({row['id'] for row in self.get('customers/')['results']}, {self.org.pk, self.other.pk})

    def test_version_1_keeps_its_fields(self):
        """Compatibility: fields may be added, never renamed or removed."""
        promised = {'inventory': {'id', 'asset_id', 'component', 'algorithm', 'algorithm_key', 'purpose', 'state', 'conflicting'},
                    'findings': {'number', 'title', 'level', 'status', 'deadline', 'policy', 'policy_version'},
                    'plans': {'id', 'name', 'status'}, 'exceptions': {'id', 'finding', 'status', 'expires_on'}}
        for name, fields in promised.items():
            self.assertLessEqual(fields, {f.partition(':')[0] for f in api.CUSTOMER[name].fields}, name)
        self.assertEqual(set(self.get(self.mine('summary/'))),
                         {'policy', 'coverage', 'readiness', 'statuses', 'compliance', 'open_findings'})

    def test_pages(self):
        got = self.get(self.mine('inventory/?page_size=2'))
        self.assertEqual((len(got['results']), got['more']), (2, True))
        got = self.get(self.mine('inventory/?page_size=2&page=2'))
        self.assertEqual((len(got['results']), got['more']), (1, False))
        for bad in ('page_size=0', 'page_size=201', 'page=x', 'page=-1'):
            self.assertEqual(self.get(self.mine(f'inventory/?{bad}'), status=400)['error']['code'], 'bad_page')

    def test_keys_that_are_not_accepted(self):
        self.get('', Client(), 401)
        self.assertEqual(self.get('', self.make_key(self.root, {}), 403)['error']['code'], 'key_scope')
        self.get('', self.make_key(self.root, {'assets': 'write'}), 403)
        reader = self.make_key(self.root, {'crypto_security': 'read'})
        self.get('', reader)
        self.assertEqual(self.send({'records': [{}]}, client=reader).status_code, 403)
        browser = Client()
        browser.force_login(self.root)
        self.get('', browser, 401)

    def test_a_key_reaches_only_its_customer_and_what_its_owner_may_see(self):
        single = self.make_key(self.root, scope=APIKeyScope.SINGLE, org=self.other)
        self.get(self.mine('findings/'), single, 404)
        self.assertEqual([row['id'] for row in self.get('customers/', single)['results']], [self.other.pk])
        user = self.technician('api_access', 'crypto_view', 'crypto_view_findings')
        limited = self.make_key(user)
        self.get(self.mine('findings/'), limited)
        self.get(f'customers/{self.other.pk}/findings/', limited, 404)
        for path in ('inventory/', 'authorizations/', 'audit/', 'cbom/', 'readiness/'):
            self.get(self.mine(path), limited, 404)
        self.get('settings/', limited, 404)
        self.assertEqual(self.send({'records': [{'category': 'vpn', 'algorithm': 'AES-256'}]}, client=limited).status_code, 404)
        RoleTemplate.objects.filter(memberships__user=user).update(crypto_view_findings=False)
        self.get(self.mine('findings/'), limited, 404)

    def test_off_means_not_found(self):
        CryptoSecuritySettings.objects.update(reports_enabled=False)
        self.org_switch(False)
        self.get(self.mine('findings/'), status=404)
        from core.models import SystemSetting
        row = SystemSetting.get_settings()
        row.crypto_security_enabled = False
        row.save()
        self.get('', status=404)

    def org_switch(self, on):
        from crypto_security.models import ScopeSwitch
        ScopeSwitch.objects.filter(organization=self.org).update(enabled=on)

    def test_reports(self):
        costs, plain = (reports.make(self.root, key, self.org) for key in ('r99', 'r15'))
        self.assertEqual(self.get(self.mine(f'reports/{plain.pk}/'))['content'], plain.content)
        user = self.technician('api_access', 'crypto_view', 'crypto_view_findings', 'crypto_export')
        limited = self.make_key(user)
        self.assertEqual([row['id'] for row in self.get(self.mine('reports/'), limited)['results']], [plain.pk])
        self.get(self.mine(f'reports/{costs.pk}/'), limited, 404)
        self.get(f'customers/{self.other.pk}/reports/{plain.pk}/', status=404)

    def test_hand_in_records(self):
        row = {'asset': 'fw-1', 'category': 'vpn', 'component': 'VPN', 'algorithm': 'ML-KEM-768', 'purpose': 'key_establishment',
               'state': 'enabled'}
        before = CryptoRecord.objects.count()
        got = self.send({'records': [row], 'dry_run': True}).json()
        self.assertEqual((got['ready'], CryptoRecord.objects.count()), (1, before))
        got = self.send({'records': [row, {**row, 'asset': 'nobody'}]}).json()
        self.assertEqual((got['created'], got['refused'], got['problems'][0]['code']), (1, 1, 'unknown_asset'))
        self.assertEqual(self.send({'records': [row]}).json()['unchanged'], 1)
        self.assertEqual(CryptoRecord.objects.count(), before + 1)
        got = self.send({'records': [row]}, org=self.other).json()
        self.assertEqual((got.get('created'), got['refused']), (0, 1))

    def test_bad_records_store_nothing(self):
        row = {'category': 'vpn', 'algorithm': 'AES-256'}
        key = '-----BEGIN ' + 'PRIVATE KEY-----'
        for body, status in (([], 400), ({'records': []}, 400), ({'records': [row], 'url': 'http://x'}, 400),
                             ({'records': [{**row, 'password': 'x'}]}, 400), ({'records': [{**row, 'vendor': {'a': 1}}]}, 400),
                             ({'records': [row] * 501}, 413), ({'records': [row, {**row, 'component': key}]}, 400)):
            got = self.send(body)
            self.assertEqual(got.status_code, status, got.content)
            self.assertIn('code', got.json()['error'])
        self.assertEqual(CryptoRecord.objects.count(), 3)

    def test_assess(self):
        Finding.objects.all().delete()
        self.assertEqual(self.send({}, 'assess/').json()['created'], 1)
        CryptoSecuritySettings.objects.update(suspended_at='2026-01-01T00:00Z')
        self.assertEqual(self.send({}, 'assess/').status_code, 409)

    def test_answers_are_private_and_numbered(self):
        got = self.key.get(BASE, HTTP_X_REQUEST_ID='mine')
        self.assertEqual(got['Cache-Control'], 'no-store, private')
        self.assertRegex(got['X-Request-ID'], '^[0-9a-f]{32}$')
