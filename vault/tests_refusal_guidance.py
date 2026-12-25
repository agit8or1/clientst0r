"""151.16: machine-readable refusal guidance for the browser extension and the mobile app.

A refused reveal on a bearer channel (REST API key used by the extension, the
extension token API, the mobile API) carries `refusal` (vault/refusal.py):
what the user can do next — open the high-security entry in the web app,
confirm their identity, request an approval or wait for their own pending
one — with a same-server `web_path`. The refusal itself is decided by
vault.policy.decide() exactly as before; these tests also check that the
body holds no secret material, no metadata beyond what the caller can see
and nothing about other customers' entries.
"""
from __future__ import annotations

import json
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from core.models import Organization
from vault import policy_state, refusal
from vault.models import Password, VaultRevealRequest, WebExtensionAuthToken

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

SECRET = 'synthetic-refusal-secret-Qx41'
TOTP = 'JBSWY3DPEHPK3PXP'
LICENSE = 'LIC-REFUSAL-9931'
USERNAME = 'svc-refusal-admin'
TITLE = 'Refusal Core Firewall'
OTHER_TITLE = 'Other Customer Vault Entry'
PW = 'pw-refusal-151!'


class GuidanceUnitTests(SimpleTestCase):
    """vault.refusal.guidance() for every code: a known user action, fixed text, no link where the user
    acts outside the web app."""

    def test_every_code_has_a_known_action_and_fixed_text(self):
        for code in list(refusal._ACTIONS) + ['reveal_denied', 'permission_denied', 'something_new']:
            body = refusal.guidance(code)
            self.assertEqual(body['version'], refusal.CONTRACT_VERSION)
            self.assertEqual(body['code'], code)
            self.assertIn(body['user_action'], refusal.USER_ACTIONS, code)
            self.assertTrue(body['message'])
            self.assertFalse(body['high_security'])
            self.assertNotIn('web_path', body)        # no entry: no link
            self.assertNotIn('approval_request_id', body)

    def test_mapping(self):
        expected = {
            'client_side_protected': 'open_in_web', 'channel_not_allowed': 'open_in_web',
            'reason_required': 'open_in_web', 'ticket_required': 'open_in_web',
            'step_up_required': 'step_up', 'hardware_key_required': 'step_up',
            'mfa_required': 'sign_in_with_mfa', 'approval_required': 'request_approval',
            'approval_already_used': 'request_approval', 'checked_out': 'wait',
            'policy_unavailable': 'retry_later', 'audit_unavailable': 'retry_later',
            'lockdown_active': 'contact_administrator', 'vault_suspended': 'contact_administrator',
            'api_scope_write_required': 'contact_administrator', 'reveal_denied': 'contact_administrator',
        }
        for code, action in expected.items():
            self.assertEqual(refusal.guidance(code)['user_action'], action, code)

    def test_requirements_are_names_only(self):
        body = refusal.guidance('step_up_required', requirements=('fresh_auth', 'secret=abc', 'hardware_key'))
        self.assertEqual(body['requirements'], ['fresh_auth', 'hardware_key'])


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Refusal Clinic', slug='refusal-151-16-a')
        cls.other = Organization.objects.create(name='Refusal Other', slug='refusal-151-16-b')
        cls.role = RoleTemplate.objects.create(
            name='refusal full', vault_view=True, vault_view_password=True, vault_create=True, vault_edit=True,
            vault_delete=True, vault_extension_use=True, vault_extension_offline_cache=True, api_access=True)
        cls.alice = User.objects.create_user('refusal-alice', 'ra@example.test', PW)
        cls.bob = User.objects.create_user('refusal-bob', 'rb@example.test', PW)
        cls.carol = User.objects.create_user('refusal-carol', 'rc@example.test', PW)   # other customer only
        for u in (cls.alice, cls.bob):
            Membership.objects.create(user=u, organization=cls.org, role=Role.ADMIN, role_template=cls.role)
        Membership.objects.create(user=cls.carol, organization=cls.other, role=Role.ADMIN, role_template=cls.role)

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.entry = self._entry(self.org, TITLE)
        self.other_entry = self._entry(self.other, OTHER_TITLE)

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    @staticmethod
    def _entry(org, title):
        e = Password(organization=org, title=title, username=USERNAME, url='https://fw.refusal.test',
                     password_type='otp')
        e.set_password(SECRET)
        e.set_otp_secret(TOTP)
        e.license_key = LICENSE
        e.save()
        return e

    def make_high_security(self, entry=None):
        entry = entry or self.entry
        # The policy reads `protection` only; the browser flow itself is tested in tests_hostproof.
        Password.objects.filter(pk=entry.pk).update(protection='host_proof')
        policy_state.clear_snapshot_cache()

    def assertNoSecrets(self, resp, *, title_visible=True):
        body = resp.content.decode()
        for value in (SECRET, TOTP, LICENSE):
            self.assertNotIn(value, body)
        self.assertNotIn(OTHER_TITLE, body)
        refusal_obj = resp.json().get('refusal') or {}
        # The guidance repeats nothing about the entry but its own page path.
        text = json.dumps(refusal_obj)
        for value in (TITLE, USERNAME, 'fw.refusal.test'):
            self.assertNotIn(value, text)

    # --- channel clients -------------------------------------------------------
    def api_client(self, user):
        from api.models import APIKey
        _obj, plain = APIKey.create_key(self.org, user, 'refusal', role=Role.OWNER,
                                        resource_scopes={'vault': 'write'})
        return Client(HTTP_AUTHORIZATION=f'Bearer {plain}')

    def ext_auth(self, user, org=None):
        secret, _ = WebExtensionAuthToken.issue(user=user, organization=org or self.org)
        return {'HTTP_AUTHORIZATION': f'Bearer {secret}'}

    def mobile_token(self, user):
        from api_mobile.tests import _post
        r = _post(Client(), '/api/mobile/v1/auth/login/', {'username': user.username, 'password': PW})
        self.assertEqual(r.status_code, 200, r.content[:200])
        return r.json()['token']

    def mobile_reveal(self, token, entry=None):
        from api_mobile.tests import _auth_post
        return _auth_post(Client(), f'/api/mobile/v1/vault/{(entry or self.entry).pk}/reveal/', token)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class HighSecurityRefusalTests(_Base):
    """client_side_protected on every bearer channel the extension and the mobile app use."""

    def setUp(self):
        super().setUp()
        self.make_high_security()
        self.hp_path = reverse('vault:hp_entry', args=[self.entry.pk])

    def assertHighSecurity(self, resp, key='error'):
        self.assertEqual(resp.status_code, 403, resp.content[:300])
        data = resp.json()
        self.assertEqual(data['code'], 'client_side_protected')
        self.assertIn(key, data)
        r = data['refusal']
        self.assertEqual(r['version'], 1)
        self.assertEqual(r['code'], 'client_side_protected')
        self.assertEqual(r['user_action'], 'open_in_web')
        self.assertTrue(r['high_security'])
        self.assertEqual(r['web_path'], self.hp_path)
        self.assertNoSecrets(resp)

    def test_rest_api_reveal_and_otp(self):
        c = self.api_client(self.alice)
        self.assertHighSecurity(c.get(f'/api/passwords/{self.entry.pk}/?reveal=true'))
        self.assertHighSecurity(c.post(f'/api/passwords/{self.entry.pk}/reveal/'))
        self.assertHighSecurity(c.get(f'/api/passwords/{self.entry.pk}/otp/'))

    def test_rest_list_marks_high_security(self):
        r = self.api_client(self.alice).get('/api/passwords/')
        self.assertEqual(r.status_code, 200)
        rows = r.json()['results'] if isinstance(r.json(), dict) else r.json()
        flags = {row['id']: row['high_security'] for row in rows}
        self.assertTrue(flags[self.entry.pk])
        self.assertNotIn(self.other_entry.pk, flags)     # other customer never listed
        self.assertNotIn(SECRET, r.content.decode())

    def test_extension_token_reveal_and_totp(self):
        auth = self.ext_auth(self.alice)
        self.assertHighSecurity(Client().post(f'/vault/api/extension/{self.entry.pk}/reveal/', **auth))
        self.assertHighSecurity(Client().get(f'/vault/api/extension/{self.entry.pk}/totp/', **auth))

    def test_extension_sync_never_hands_out_a_high_security_entry_for_caching(self):
        r = Client().get('/vault/api/extension/sync/', **self.ext_auth(self.alice))
        self.assertEqual(r.status_code, 200, r.content[:300])
        row = next(p for p in r.json()['passwords'] if p['id'] == self.entry.pk)
        self.assertTrue(row['online_only'])
        self.assertTrue(row['high_security'])
        self.assertIsNone(row['encrypted_password'])
        self.assertFalse(row['totp_available'])
        self.assertNotIn(SECRET, r.content.decode())

    def test_mobile_reveal(self):
        self.assertHighSecurity(self.mobile_reveal(self.mobile_token(self.alice)), key='detail')

    def test_refusal_logic_unchanged_no_bypass(self):
        """The guidance is only text: an approved request, a fresh step-up or a retry never reveals."""
        VaultRevealRequest.objects.create(password=self.entry, requester=self.alice, justification='x' * 20,
                                          status='approved', organization=self.org, channel='api',
                                          expires_at=timezone.now() + timezone.timedelta(hours=1))
        c = self.api_client(self.alice)
        for _ in range(2):
            self.assertHighSecurity(c.get(f'/api/passwords/{self.entry.pk}/?reveal=true'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class ApprovalRefusalTests(_Base):

    def setUp(self):
        super().setUp()
        Password.objects.filter(pk=self.entry.pk).update(requires_reveal_approval=True)
        policy_state.clear_snapshot_cache()

    def _ext_reveal(self, user):
        return Client().post(f'/vault/api/extension/{self.entry.pk}/reveal/', **self.ext_auth(user))

    def test_request_approval_links_the_request_page(self):
        r = self._ext_reveal(self.alice)
        self.assertEqual(r.status_code, 403, r.content[:300])
        g = r.json()['refusal']
        self.assertEqual((r.json()['code'], g['user_action']), ('approval_required', 'request_approval'))
        self.assertEqual(g['web_path'], reverse('vault:password_request_reveal', args=[self.entry.pk]))
        self.assertNotIn('approval_request_id', g)
        self.assertFalse(g['high_security'])
        self.assertNoSecrets(r)

    def test_own_pending_request_is_named(self):
        req = VaultRevealRequest.objects.create(password=self.entry, requester=self.alice,
                                                justification='Need it for the outage', status='pending',
                                                organization=self.org)
        r = self._ext_reveal(self.alice)
        g = r.json()['refusal']
        self.assertEqual(g['user_action'], 'approval_pending')
        self.assertEqual(g['approval_request_id'], req.pk)
        self.assertEqual(g['web_path'], reverse('vault:reveal_request_list'))
        self.assertNotIn('Need it for the outage', r.content.decode())
        self.assertNoSecrets(r)

    def test_someone_elses_pending_request_is_not_disclosed(self):
        VaultRevealRequest.objects.create(password=self.entry, requester=self.bob, justification='bob reason x',
                                          status='pending', organization=self.org)
        g = self._ext_reveal(self.alice).json()['refusal']
        self.assertEqual(g['user_action'], 'request_approval')
        self.assertNotIn('approval_request_id', g)

    def test_mobile_approval_refusal(self):
        r = self.mobile_reveal(self.mobile_token(self.alice))
        self.assertEqual(r.status_code, 403, r.content[:300])
        self.assertEqual(r.json()['refusal']['user_action'], 'request_approval')
        self.assertIn('request_url', r.json())          # the legacy field stays
        self.assertNoSecrets(r)

    def test_rest_approval_refusal(self):
        r = self.api_client(self.alice).post(f'/api/passwords/{self.entry.pk}/reveal/')
        self.assertEqual(r.status_code, 403, r.content[:300])
        self.assertIn(r.json()['refusal']['user_action'], ('request_approval', 'contact_administrator'))
        self.assertNoSecrets(r)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class StepUpAndOtherRefusalTests(_Base):

    def test_step_up_on_a_bearer_channel(self):
        with mock.patch('vault.access_rules.evaluate',
                        return_value={'allowed': True, 'step_up': True, 'reason': 'rule'}):
            r = Client().post(f'/vault/api/extension/{self.entry.pk}/reveal/', **self.ext_auth(self.alice))
        self.assertEqual(r.status_code, 403, r.content[:300])
        data = r.json()
        self.assertEqual(data['code'], 'step_up_required')
        self.assertTrue(data['step_up_required'])                  # legacy flags kept
        self.assertEqual(data['refusal']['user_action'], 'step_up')
        self.assertEqual(data['refusal']['web_path'], reverse('vault:password_detail', args=[self.entry.pk]))
        self.assertEqual(data['refusal']['requirements'], ['fresh_auth'])
        self.assertNoSecrets(r)

    def test_policy_outage_says_retry_later_without_a_link(self):
        with mock.patch('vault.access_rules.evaluate', side_effect=RuntimeError('db down')):
            r = Client().post(f'/vault/api/extension/{self.entry.pk}/reveal/', **self.ext_auth(self.alice))
        self.assertEqual(r.status_code, 503)
        g = r.json()['refusal']
        self.assertEqual(g['user_action'], 'retry_later')
        self.assertNotIn('web_path', g)

    def test_read_only_api_key(self):
        from api.models import APIKey
        _obj, plain = APIKey.create_key(self.org, self.alice, 'ro', role=Role.OWNER,
                                        resource_scopes={'vault': 'read'})
        r = Client(HTTP_AUTHORIZATION=f'Bearer {plain}').get(f'/api/passwords/{self.entry.pk}/?reveal=true')
        self.assertEqual(r.status_code, 403, r.content[:300])
        self.assertEqual(r.json()['code'], 'api_scope_write_required')
        self.assertEqual(r.json()['refusal']['user_action'], 'contact_administrator')
        self.assertNoSecrets(r)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class CrossCustomerIsolationTests(_Base):
    """Another customer's entry answers 404 with no guidance: no code, no path, no title."""

    def setUp(self):
        super().setUp()
        self.make_high_security(self.other_entry)

    def assertHidden(self, resp):
        self.assertEqual(resp.status_code, 404, resp.content[:300])
        body = resp.content.decode()
        self.assertNotIn('refusal', body)
        self.assertNotIn('web_path', body)
        self.assertNotIn(OTHER_TITLE, body)
        self.assertNotIn('client_side_protected', body)
        self.assertNotIn(SECRET, body)

    def test_rest(self):
        c = self.api_client(self.alice)
        self.assertHidden(c.get(f'/api/passwords/{self.other_entry.pk}/?reveal=true'))
        self.assertHidden(c.post(f'/api/passwords/{self.other_entry.pk}/reveal/'))

    def test_extension(self):
        auth = self.ext_auth(self.alice)
        self.assertHidden(Client().post(f'/vault/api/extension/{self.other_entry.pk}/reveal/', **auth))
        self.assertHidden(Client().get(f'/vault/api/extension/{self.other_entry.pk}/totp/', **auth))

    def test_mobile(self):
        self.assertHidden(self.mobile_reveal(self.mobile_token(self.alice), self.other_entry))

    def test_pending_request_of_another_customer_never_named(self):
        """carol's own request for her customer's entry is hers; alice's refusal never shows it."""
        VaultRevealRequest.objects.create(password=self.other_entry, requester=self.carol,
                                          justification='carol reason xx', status='pending',
                                          organization=self.other)
        Password.objects.filter(pk=self.entry.pk).update(requires_reveal_approval=True)
        policy_state.clear_snapshot_cache()
        r = Client().post(f'/vault/api/extension/{self.entry.pk}/reveal/', **self.ext_auth(self.alice))
        self.assertNotIn('approval_request_id', r.json()['refusal'])
