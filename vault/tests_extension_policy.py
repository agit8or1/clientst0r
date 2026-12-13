"""Browser-extension vault paths through vault.policy.decide() (151.5, WP-02b).

G-07 no staff/superuser pass, G-08 token issue (step-up, permission, rate
limit, TTL, durable audit, MFA flag), G-09 bulk sync (durable audit, no-store,
throttle), G-10 autofill host matching, G-03 TOTP rate limit, S-02 tokens
revoked on password change and 2FA reset, lockdown on the extension channel.
"""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from vault import policy_state
from vault.channel_access import hosts_match, registrable_domain
from vault.models import Password, WebExtensionAuthToken
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'synthetic-ext-secret-151'


def _step_up(client):
    s = client.session
    s['tech_access_reauth_at'] = int(timezone.now().timestamp())
    s.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.org = Organization.objects.create(name='Example Clinic', slug='evp-a')
        self.other = Organization.objects.create(name='Example Accounting', slug='evp-b')
        self.user = User.objects.create_user('evp-owner', password='pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.pw = Password.objects.create(organization=self.org, title='Example login',
                                          url='https://example.com/login', username='alice')
        self.pw.set_password(SECRET)
        self.pw.set_otp_secret('JBSWY3DPEHPK3PXP')
        self.pw.save()
        self.secret, self.row = WebExtensionAuthToken.issue(user=self.user, organization=self.org)

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def bearer(self, secret=None):
        return {'HTTP_AUTHORIZATION': f'Bearer {secret or self.secret}'}


class NoStaffPassTests(_Base):
    """G-07: MSP staff and superusers need vault_extension_use like everyone."""

    def setUp(self):
        super().setUp()
        from psa.tests._base import _make_msp_tech
        role = RoleTemplate.objects.create(name='evp tech', vault_view=True, vault_view_password=True,
                                           vault_extension_use=False)
        self.tech = User.objects.create_user('evp-tech', password='pw')
        _make_msp_tech(self.tech, explicit_role=False)
        Membership.objects.create(user=self.tech, organization=self.org, role=Role.EDITOR, role_template=role,
                                  is_active=True)
        self.tech_secret, _ = WebExtensionAuthToken.issue(user=self.tech, organization=self.org)

    def test_staff_without_permission_is_refused(self):
        auth = self.bearer(self.tech_secret)
        self.assertEqual(Client().get('/vault/api/extension/autofill/', {'url': 'https://example.com'},
                                      **auth).status_code, 403)
        reveal = Client().post(f'/vault/api/extension/{self.pw.pk}/reveal/', **auth)
        self.assertEqual(reveal.status_code, 403)
        self.assertNotIn(SECRET, reveal.content.decode())
        self.assertEqual(Client().get(f'/vault/api/extension/{self.pw.pk}/totp/', **auth).status_code, 403)

    def test_staff_cannot_pin_a_customer_outside_their_reach(self):
        c = Client()
        c.force_login(self.tech)
        _step_up(c)
        resp = c.post('/vault/api/extension/tokens/issue/', {'organization_id': self.other.pk})
        self.assertEqual(resp.status_code, 403)

    def test_member_with_permission_still_reveals(self):
        resp = Client().post(f'/vault/api/extension/{self.pw.pk}/reveal/', **self.bearer())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['password'], SECRET)


class TokenIssueTests(_Base):
    """G-08."""

    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.user)

    def test_step_up_is_required(self):
        resp = self.c.post('/vault/api/extension/tokens/issue/', {'label': 'Chrome'})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'step_up_required')
        self.assertTrue(resp.json()['web_path'])
        self.assertEqual(WebExtensionAuthToken.objects.filter(user=self.user).count(), 1)

    def test_permission_is_required(self):
        reader = User.objects.create_user('evp-reader', password='pw')
        Membership.objects.create(user=reader, organization=self.org, role=Role.READONLY, is_active=True)
        c = Client()
        c.force_login(reader)
        _step_up(c)
        self.assertEqual(c.post('/vault/api/extension/tokens/issue/', {}).status_code, 403)

    def test_issue_caps_ttl_records_mfa_and_audits_durably(self):
        _step_up(self.c)
        resp = self.c.post('/vault/api/extension/tokens/issue/', {'label': 'Chrome', 'ttl_days': '365'})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIn('no-store', resp['Cache-Control'])
        row = WebExtensionAuthToken.objects.get(pk=resp.json()['id'])
        self.assertLessEqual(row.expires_at, timezone.now() + timedelta(days=90, minutes=1))
        self.assertFalse(row.mfa_verified)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_extension_token_issue',
                                                object_id=row.pk).exists())

    def test_no_audit_row_no_token(self):
        _step_up(self.c)
        before = WebExtensionAuthToken.objects.count()
        with patch('audit.guard._write', side_effect=RuntimeError('audit down')):
            resp = self.c.post('/vault/api/extension/tokens/issue/', {'label': 'Chrome'})
        self.assertEqual(resp.status_code, 503)
        self.assertNotIn('token', resp.json())
        self.assertEqual(WebExtensionAuthToken.objects.count(), before)

    def test_rate_limited(self):
        _step_up(self.c)
        codes = [self.c.post('/vault/api/extension/tokens/issue/', {}).status_code for _ in range(11)]
        self.assertEqual(codes[:10], [201] * 10)
        self.assertEqual(codes[10], 403)

    def test_existing_long_lived_tokens_are_not_revoked(self):
        raw, old = WebExtensionAuthToken.issue(user=self.user, organization=self.org, ttl_days=365)
        resp = Client().get('/vault/api/extension/autofill/', {'url': 'https://example.com'},
                            HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assertEqual(resp.status_code, 200)


class BulkSyncTests(_Base):
    """G-09."""

    def test_sync_is_no_store_and_durably_audited(self):
        resp = Client().get('/vault/api/extension/sync/', **self.bearer())
        self.assertEqual(resp.status_code, 200)
        self.assertIn('no-store', resp['Cache-Control'])
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_extension_sync').exists())

    def test_no_audit_row_no_ciphertext(self):
        with patch('audit.guard._write', side_effect=RuntimeError('audit down')):
            resp = Client().get('/vault/api/extension/sync/', **self.bearer())
        self.assertEqual(resp.status_code, 503)
        self.assertNotIn('passwords', resp.json())

    def test_sync_is_throttled(self):
        codes = [Client().get('/vault/api/extension/sync/', **self.bearer()).status_code for _ in range(121)]
        self.assertEqual(codes[119], 200)
        self.assertEqual(codes[120], 403)


class AutofillMatchTests(_Base):
    """G-10."""

    def _matches(self, url):
        resp = Client().get('/vault/api/extension/autofill/', {'url': url}, **self.bearer())
        self.assertEqual(resp.status_code, 200)
        return {m['id'] for m in resp.json()['matches']}

    def test_bare_public_suffix_matches_nothing(self):
        Password.objects.create(organization=self.org, title='UK', url='https://shop.example.co.uk/')
        for url in ('https://com', 'https://co.uk', 'https://uk'):
            self.assertEqual(self._matches(url), set(), url)

    def test_same_site_matches(self):
        self.assertEqual(self._matches('https://login.example.com/'), {self.pw.pk})
        self.assertEqual(self._matches('https://example.com/'), {self.pw.pk})
        self.assertEqual(self._matches('https://example.org/'), set())

    def test_registrable_domain(self):
        self.assertEqual(registrable_domain('a.b.example.co.uk'), 'example.co.uk')
        self.assertIsNone(registrable_domain('co.uk'))
        self.assertIsNone(registrable_domain('10.0.0.1'))
        self.assertTrue(hosts_match('10.0.0.1', '10.0.0.1'))
        self.assertFalse(hosts_match('10.0.0.1', '10.0.0.2'))
        self.assertFalse(hosts_match('evil-example.com', 'example.com'))


class TotpRateLimitTests(_Base):
    """G-03 on the extension: TOTP codes are limited (100/hour)."""

    def test_totp_limit(self):
        codes = [Client().get(f'/vault/api/extension/{self.pw.pk}/totp/', **self.bearer()).status_code
                 for _ in range(101)]
        self.assertEqual(codes[99], 200)
        self.assertEqual(codes[100], 403)


class LockdownTests(_Base):
    def test_extension_lockdown(self):
        from vault.models_security import VaultLockdown
        VaultLockdown.objects.create(scope='extension')
        resp = Client().post(f'/vault/api/extension/{self.pw.pk}/reveal/', **self.bearer())
        self.assertEqual(resp.status_code, 423)
        self.assertEqual(resp.json()['code'], 'lockdown_active')
        self.assertEqual(Client().get('/vault/api/extension/autofill/', {'url': 'https://example.com'},
                                      **self.bearer()).json()['count'], 0)


class RevocationTests(_Base):
    """S-02: tokens are revoked on password change and second-factor reset."""

    def test_password_change_revokes(self):
        self.user.set_password('a-new-synthetic-password')
        self.user.save()
        self.row.refresh_from_db()
        self.assertIsNotNone(self.row.revoked_at)
        self.assertEqual(self.row.revoked_reason, 'password_changed')
        self.assertEqual(Client().post(f'/vault/api/extension/{self.pw.pk}/reveal/',
                                       **self.bearer()).status_code, 401)

    def test_same_password_resave_does_not_revoke(self):
        self.user.set_password('pw')
        self.user.save()
        self.user.first_name = 'Alice'
        self.user.save()
        self.row.refresh_from_db()
        self.assertIsNone(self.row.revoked_at)

    def test_two_factor_reset_revokes(self):
        from django_otp.plugins.otp_totp.models import TOTPDevice
        device = TOTPDevice.objects.create(user=self.user, name='phone', confirmed=True)
        self.row.refresh_from_db()
        self.assertIsNone(self.row.revoked_at)
        device.delete()
        self.row.refresh_from_db()
        self.assertEqual(self.row.revoked_reason, 'two_factor_reset')

    def test_two_factor_seed_change_revokes(self):
        from django_otp.plugins.otp_totp.models import TOTPDevice
        device = TOTPDevice.objects.create(user=self.user, name='phone', confirmed=True)
        device = TOTPDevice.objects.get(pk=device.pk)
        device.key = '3132333435363738393031323334353637383930'
        device.save()
        self.row.refresh_from_db()
        self.assertEqual(self.row.revoked_reason, 'two_factor_reset')
