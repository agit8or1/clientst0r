"""117.19 / 117.20 regression tests: credential disclosure (durable audit,
no-store caching, step-up, QR seed approval use, import restriction) and
first-run master key handling."""
import os
import stat
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from api.models import APIKey
from audit.models import AuditLog
from core.models import Organization
from vault.models import Password, VaultAccessRule, VaultRevealRequest, WebExtensionAuthToken
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 's3cret-disclosure-117'


def _assert_no_store(tc, resp):
    tc.assertIn('no-store', resp.get('Cache-Control', ''))
    tc.assertEqual(resp.get('Pragma'), 'no-cache')


class _VaultBase(TestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Disclosure Co', slug='disclosure-117')
        self.other = Organization.objects.create(name='Other Co', slug='disclosure-117-other')
        self.user = User.objects.create_user('disc-owner', 'o@example.test', 'pw-117-owner!')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.password = Password.objects.create(organization=self.org, title='Router admin')
        self.password.set_password(SECRET)
        self.password.save()
        self.foreign = Password.objects.create(organization=self.other, title='Other router')
        self.foreign.set_password('foreign-secret-117')
        self.foreign.save()

    def _login(self, c=None, user=None):
        c = c or Client()
        c.force_login(user or self.user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class NoStoreHeadersTests(_VaultBase):
    def test_web_reveal_is_no_store(self):
        r = self._login().post(f'/vault/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['password'], SECRET)
        _assert_no_store(self, r)

    def test_web_totp_is_no_store(self):
        self.password.set_otp_secret('JBSWY3DPEHPK3PXPJBSWY3DP')
        self.password.save()
        r = self._login().get(f'/vault/{self.password.pk}/otp/')
        self.assertEqual(r.status_code, 200)
        _assert_no_store(self, r)

    def test_extension_reveal_is_no_store(self):
        secret, _ = WebExtensionAuthToken.issue(user=self.user, organization=self.org)
        r = Client().post(f'/vault/api/extension/{self.password.pk}/reveal/',
                          HTTP_AUTHORIZATION=f'Bearer {secret}')
        self.assertEqual(r.status_code, 200)
        _assert_no_store(self, r)

    def test_api_reveal_is_no_store(self):
        _, raw = APIKey.create_key(organization=self.org, user=self.user, name='k', role=Role.OWNER)
        api = Client(HTTP_AUTHORIZATION=f'Bearer {raw}')
        r = api.post(f'/api/passwords/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['password'], SECRET)
        _assert_no_store(self, r)
        r = api.get(f'/api/passwords/{self.password.pk}/?reveal=true')
        self.assertEqual(r.status_code, 200)
        _assert_no_store(self, r)

    def test_personal_vault_detail_is_no_store(self):
        from vault.models import PersonalVault
        note = PersonalVault(user=self.user, title='Mine')
        note.set_content('personal secret 117')
        note.save()
        r = self._login().get(f'/vault/personal/{note.pk}/')
        self.assertEqual(r.status_code, 200)
        _assert_no_store(self, r)

    def test_personal_vault_has_an_hourly_limit(self):
        from unittest.mock import patch
        from vault.models import PersonalVault
        note = PersonalVault(user=self.user, title='Mine')
        note.set_content('personal secret 117')
        note.save()
        c = self._login()
        with patch('vault.views.PERSONAL_RATE', '2/h'):
            answers = [c.get(f'/vault/personal/{note.pk}/') for _ in range(2)]
            answers.append(c.get(f'/vault/personal/{note.pk}/edit/'))
        self.assertEqual([r.status_code for r in answers], [200, 200, 429])
        self.assertNotIn(b'personal secret 117', answers[2].content)
        _assert_no_store(self, answers[2])
        self.assertTrue(AuditLog.objects.filter(action='reveal_rate_limited', object_id=note.pk).exists())

    def test_other_customers_entry_is_not_revealed(self):
        r = self._login().post(f'/vault/{self.foreign.pk}/reveal/')
        self.assertIn(r.status_code, (403, 404))
        self.assertNotIn(b'foreign-secret-117', r.content)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AuditFailureBlocksRevealTests(_VaultBase):
    """No durable audit row, no secret; the single-use approval is kept."""

    def _approve(self):
        self.password.requires_reveal_approval = True
        self.password.save()
        return VaultRevealRequest.objects.create(
            password=self.password, requester=self.user, justification='maintenance window tonight',
            status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1))

    def test_web_reveal_refused_and_approval_kept(self):
        approval = self._approve()
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit db down')):
            r = self._login().post(f'/vault/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 503)
        self.assertNotIn(SECRET.encode(), r.content)
        _assert_no_store(self, r)
        approval.refresh_from_db()
        self.assertIsNone(approval.revealed_at)
        # Once the audit works again the same approval reveals once.
        r = self._login().post(f'/vault/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 200)
        approval.refresh_from_db()
        self.assertIsNotNone(approval.revealed_at)
        self.assertTrue(AuditLog.objects.filter(action='reveal', object_id=self.password.pk).exists())

    def test_extension_reveal_refused(self):
        secret, _ = WebExtensionAuthToken.issue(user=self.user, organization=self.org)
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit db down')):
            r = Client().post(f'/vault/api/extension/{self.password.pk}/reveal/',
                              HTTP_AUTHORIZATION=f'Bearer {secret}')
        self.assertEqual(r.status_code, 503)
        self.assertNotIn(SECRET.encode(), r.content)

    def test_api_reveal_and_otp_refused(self):
        self.password.set_otp_secret('JBSWY3DPEHPK3PXPJBSWY3DP')
        self.password.password_type = 'otp'
        self.password.save()
        _, raw = APIKey.create_key(organization=self.org, user=self.user, name='k', role=Role.OWNER)
        api = Client(HTTP_AUTHORIZATION=f'Bearer {raw}')
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit db down')):
            r = api.post(f'/api/passwords/{self.password.pk}/reveal/')
            self.assertEqual(r.status_code, 503)
            self.assertNotIn(SECRET.encode(), r.content)
            r = api.get(f'/api/passwords/{self.password.pk}/?reveal=true')
            self.assertEqual(r.status_code, 503)
            self.assertNotIn(SECRET.encode(), r.content)
            r = api.get(f'/api/passwords/{self.password.pk}/otp/')
            self.assertEqual(r.status_code, 503)
            self.assertNotIn(b'"otp"', r.content)

    def test_web_totp_and_qr_refused(self):
        self.password.set_otp_secret('JBSWY3DPEHPK3PXPJBSWY3DP')
        self.password.password_type = 'otp'
        self.password.save()
        c = self._login()
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit db down')):
            self.assertEqual(c.get(f'/vault/{self.password.pk}/otp/').status_code, 503)
            r = c.get(f'/vault/{self.password.pk}/qrcode/')
            self.assertEqual(r.status_code, 503)
            self.assertNotEqual(r.get('Content-Type'), 'image/png')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QRSeedUsesApprovalTests(_VaultBase):
    def test_qr_code_spends_the_single_use_approval(self):
        self.password.set_otp_secret('JBSWY3DPEHPK3PXPJBSWY3DP')
        self.password.password_type = 'otp'
        self.password.requires_reveal_approval = True
        self.password.save()
        VaultRevealRequest.objects.create(
            password=self.password, requester=self.user, justification='set up a new phone today',
            status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1),
            action='totp_seed')  # 151.12: approvals are bound to an action
        c = self._login()
        first = c.get(f'/vault/{self.password.pk}/qrcode/')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first['Content-Type'], 'image/png')
        _assert_no_store(self, first)
        self.assertEqual(c.get(f'/vault/{self.password.pk}/qrcode/').status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StepUpRuleTests(_VaultBase):
    def setUp(self):
        super().setUp()
        VaultAccessRule.objects.create(organization=self.org, name='Confirm first', scope='organization',
                                       effect='allow', require_reauth=True)

    def test_web_reveal_needs_fresh_confirmation(self):
        c = self._login()
        r = c.post(f'/vault/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.json()['step_up_required'])
        self.assertNotIn(SECRET.encode(), r.content)
        bad = c.post('/vault/confirm-identity/', {'password': 'wrong'})
        self.assertEqual(bad.status_code, 403)
        self.assertEqual(c.post(f'/vault/{self.password.pk}/reveal/').status_code, 403)
        ok = c.post('/vault/confirm-identity/', {'password': 'pw-117-owner!'})
        self.assertEqual(ok.status_code, 200, ok.content)
        r = c.post(f'/vault/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['password'], SECRET)

    def test_confirmation_expires(self):
        c = self._login()
        c.post('/vault/confirm-identity/', {'password': 'pw-117-owner!'})
        s = c.session
        s['tech_access_reauth_at'] = int((timezone.now() - timedelta(minutes=10)).timestamp())
        s.save()
        self.assertEqual(c.post(f'/vault/{self.password.pk}/reveal/').status_code, 403)

    def test_sessionless_channels_are_refused(self):
        secret, _ = WebExtensionAuthToken.issue(user=self.user, organization=self.org)
        r = Client().post(f'/vault/api/extension/{self.password.pk}/reveal/',
                          HTTP_AUTHORIZATION=f'Bearer {secret}')
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.json().get('step_up_required'))
        _, raw = APIKey.create_key(organization=self.org, user=self.user, name='k', role=Role.OWNER)
        api = Client(HTTP_AUTHORIZATION=f'Bearer {raw}')
        r = api.post(f'/api/passwords/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(SECRET.encode(), r.content)

    def test_rule_without_reauth_keeps_old_behaviour(self):
        VaultAccessRule.objects.all().update(require_reauth=False)
        r = self._login().post(f'/vault/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 200)

    def test_rule_form_saves_option_for_allow_rules_only(self):
        su = User.objects.create_superuser('disc-su', 'su@example.test', 'pw-117-su!')
        Membership.objects.create(user=su, organization=self.org, role=Role.OWNER, is_active=True)
        c = self._login(user=su)
        r = c.post('/vault/access-rules/new/', {'name': 'Deny + reauth', 'effect': 'deny', 'scope': 'organization',
                                               'is_active': 'on', 'priority': '10', 'require_reauth': 'on',
                                               'timezone': 'UTC'})
        self.assertIn(r.status_code, (200, 302))
        rule = VaultAccessRule.objects.filter(name='Deny + reauth').first()
        if rule is not None:
            self.assertFalse(rule.require_reauth)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VaultImportRestrictionTests(_VaultBase):
    def test_import_view_refuses_non_superuser(self):
        from django.core.exceptions import PermissionDenied
        from django.test import RequestFactory
        from vault.views import bitwarden_import
        req = RequestFactory().get('/x/')
        req.user = self.user
        with self.assertRaises(PermissionDenied):
            bitwarden_import(req)


class MasterKeySetupTests(TestCase):
    def _env(self, text=None):
        d = tempfile.mkdtemp()
        p = Path(d) / '.env'
        if text is not None:
            p.write_text(text)
        return p

    def test_configured_urlsafe_key_is_kept_and_env_untouched(self):
        from vault.master_key_setup import ensure_master_key
        import base64
        key = base64.urlsafe_b64encode(b'\xfb' * 32).decode().rstrip('=')  # has '-'/'_', unpadded
        env = self._env(f'APP_MASTER_KEY={key}\n')
        with patch.dict(os.environ, {'APP_MASTER_KEY': key}), override_settings(APP_MASTER_KEY=key):
            self.assertFalse(ensure_master_key(env))
        self.assertEqual(env.read_text(), f'APP_MASTER_KEY={key}\n')

    def test_invalid_configured_key_is_never_replaced(self):
        from vault.master_key_setup import MasterKeySetupError, ensure_master_key
        env = self._env('APP_MASTER_KEY=not-a-key\n')
        with patch.dict(os.environ, {'APP_MASTER_KEY': 'not-a-key'}), override_settings(APP_MASTER_KEY='not-a-key'):
            with self.assertRaises(MasterKeySetupError):
                ensure_master_key(env)
        self.assertEqual(env.read_text(), 'APP_MASTER_KEY=not-a-key\n')

    def test_new_key_file_is_private_and_key_not_logged(self):
        from vault.master_key_setup import ensure_master_key
        env = self._env()
        environ = {k: v for k, v in os.environ.items() if k != 'APP_MASTER_KEY'}
        with patch.dict(os.environ, environ, clear=True), override_settings(APP_MASTER_KEY=''):
            with self.assertLogs('vault', level='INFO') as logs:
                self.assertTrue(ensure_master_key(env))
            from django.conf import settings
            new_key = settings.APP_MASTER_KEY
        self.assertEqual(stat.S_IMODE(env.stat().st_mode), 0o600)
        self.assertIn(f'APP_MASTER_KEY={new_key}', env.read_text())
        for line in logs.output:
            self.assertNotIn(new_key[:8], line)
