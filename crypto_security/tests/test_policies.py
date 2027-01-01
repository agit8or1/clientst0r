import copy
import json
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from crypto_security import findings, policies
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoSecuritySettings,
    Finding,
    ScopeSwitch,
    StandardVersion,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests


def own_policy(**changes):
    data = copy.deepcopy(policies._bundled('nist'))
    data.update(key='acme', title='Contract policy', kind='customer', applicability='This contract only.', **changes)
    return data


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PolicyVersionTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        self.client.force_login(self.root)
        policies.sync()

    def newer(self):
        """A later NIST version that no longer accepts large RSA keys."""
        data = copy.deepcopy(policies._bundled('nist'))
        data['version'] = '2099-01-01'
        next(r for r in data['rules'] if r['id'] == 'nist-rsa')['steps'] = [{'from': None, 'status': 'disallowed'}]
        return policies._store(data, 'bundled', StandardVersion.PROPOSED)[0]

    def put(self, name='RSA-2048'):
        store(self.org, [Fact('vpn', name, 'signature', 'enabled', 'high', self.asset, 'Tunnel')], source='import')

    def offer(self, data):
        return policies.offer(json.dumps(data).encode(), self.asker)

    def test_first_version_applies_and_repeating_changes_nothing(self):
        self.assertEqual(policies.sync(), 0)
        self.assertEqual(StandardVersion.objects.filter(status='active').count(), len(policies.BUNDLED))

    def test_a_change_to_any_official_policy_waits_for_review(self):
        for key in policies.BUNDLED:
            with self.subTest(key):
                self.assertEqual(policies._bundled(key)['key'], key)
                changed = {**copy.deepcopy(policies._bundled(key)), 'version': '2099-01-01'}
                with mock.patch.object(policies, '_bundled', side_effect=lambda k, c=changed: c), \
                        mock.patch.object(policies, 'BUNDLED', (key,)):
                    self.assertEqual(policies.sync(), 1)
                self.assertNotEqual(policies.active(key).version, '2099-01-01')
                with self.assertRaises(ValidationError):
                    self.offer(own_policy() | {'key': key})
        keys = [key for key, _title in policies.usable()]
        self.assertEqual(sorted(keys), sorted(policies.BUNDLED))

    def test_a_new_version_waits_shows_its_impact_and_can_be_undone(self):
        self.put()
        findings.refresh(self.org)
        old, new = StandardVersion.objects.get(key='nist'), self.newer()
        self.assertEqual(Finding.objects.get().level, 'low')
        got = policies.impact(new)
        self.assertFalse(got['partial'])
        with mock.patch.object(policies, 'IMPACT_RECORDS', 0):
            self.assertTrue(policies.impact(new)['partial'])
        self.assertEqual((got['customers'], got['assets'], len(got['rules']['changed'])), (1, 1, 1))
        self.assertEqual(got['moved'], [('Meets the policy', 'Not allowed', 1)])
        policies.decide(new, self.boss, True)
        self.assertIsNone(ScopeSwitch.objects.get(organization=self.org).attempted_at)
        findings.refresh(self.org)
        self.assertEqual((Finding.objects.get().level, Finding.objects.get().profile_version), ('high', '2099-01-01'))
        policies.roll_back(old, self.boss)
        findings.refresh(self.org)
        self.assertEqual(Finding.objects.get().level, 'low')
        self.assertEqual(StandardVersion.objects.filter(key='nist', status='active').count(), 1)

    def test_an_import_cannot_pose_as_an_official_source(self):
        for changes in ({'key': 'nist'}, {'kind': 'government'}, {'kind': 'mandatory'}):
            with self.assertRaises(ValidationError):
                self.offer({**own_policy(), **changes})

    def test_bad_files_are_refused(self):
        for raw in (b'', b'{', b'[]', b'\xff', b'{"schema": NaN}', b'[' * 100000, json.dumps(own_policy(run='x')).encode(),
                    b' ' * (policies.MAX_BYTES + 1)):
            with self.assertRaises(ValidationError):
                policies.offer(raw, self.root)

    def test_second_person_when_required(self):
        row = self.offer(own_policy())
        CryptoSecuritySettings.objects.update(two_person_approval=True)
        with self.assertRaises(PermissionDenied):
            policies.decide(row, self.asker, True)
        self.assertEqual(policies.decide(row, self.boss, True).status, 'active')

    def test_choosing_another_policy_sets_old_findings_aside_and_back(self):
        self.put('RSA-1024')
        findings.refresh(self.org)
        with self.assertRaises(ValidationError):
            policies.choose('acme', self.root, self.org)
        policies.decide(self.offer(own_policy()), self.boss, True)
        policies.choose('acme', self.root, self.org)
        findings.refresh(self.org)
        states = dict(Finding.objects.values_list('profile_key', 'status'))
        self.assertEqual(states, {'nist': 'not_applicable', 'acme': 'new'})
        self.assertEqual(policies.key_for(self.other), 'nist')
        policies.choose('nist', self.root, self.org)
        findings.refresh(self.org)
        self.assertEqual(dict(Finding.objects.values_list('profile_key', 'status')),
                         {'nist': 'reopened', 'acme': 'not_applicable'})

    def test_pages(self):
        row = self.newer()
        detail = self.url('policy_detail', row.pk)
        for page in (self.url('policies'), detail, self.url('customer_policy', self.org.pk)):
            self.assertEqual(self.client.get(page).status_code, 200, page)
        self.client.post(detail, {'action': 'approve'})
        row.refresh_from_db()
        self.assertEqual(row.status, 'proposed')
        self.client.post(detail, {'action': 'approve', 'confirm_password': 'pw-root-1'})
        row.refresh_from_db()
        self.assertEqual(row.status, 'active')
        file = SimpleUploadedFile('own.json', json.dumps(own_policy()).encode())
        self.client.post(self.url('policies'), {'action': 'import', 'file': file})
        self.assertEqual(StandardVersion.objects.get(key='acme').status, 'proposed')
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url('policies')).status_code, 403)
        self.assertEqual(self.client.get(self.url('customer_policy', self.org.pk)).status_code, 404)
