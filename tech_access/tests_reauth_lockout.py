"""Step-up re-authentication (tech_access.protected.verify_credentials):
one generic answer, both factors checked, failures audited and limited per
user (security review M1, 2026-12-08)."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from audit.models import AuditLog

from core import security_policy

from . import protected


def _limit():
    return security_policy.lockout_failure_limit()


class _Req:
    def __init__(self, user):
        self.user = user
        self.session = {}
        self.META = {'REMOTE_ADDR': '203.0.113.9'}
        self.path = '/confirm'


class ReauthLockoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('alice', 'alice@msp.test', 'pw-alice')

    def _totp(self):
        from django_otp.plugins.otp_totp.models import TOTPDevice
        return TOTPDevice.objects.create(user=self.user, name='phone', confirmed=True)

    def test_valid_credentials_unchanged(self):
        r = _Req(self.user)
        self.assertEqual(protected.reauthenticate(r, 'pw-alice'), '')
        self.assertTrue(protected.has_fresh_auth(r))
        self.assertEqual(protected.reauth_failures(self.user), 0)

    def test_one_generic_message_whichever_factor_failed(self):
        self._totp()
        wrong_password = protected.verify_credentials(self.user, 'nope', '123456')
        wrong_code = protected.verify_credentials(self.user, 'pw-alice', '000000')
        missing_code = protected.verify_credentials(self.user, 'pw-alice', '')
        self.assertEqual({wrong_password, wrong_code, missing_code}, {protected.REAUTH_FAILED})
        for text in (wrong_password, wrong_code):
            self.assertNotIn('Authenticator code incorrect', text)
            self.assertNotEqual(text, 'Password incorrect.')

    def test_both_factors_checked_even_when_the_password_is_wrong(self):
        from django_otp.plugins.otp_totp.models import TOTPDevice
        self._totp()
        with mock.patch.object(TOTPDevice, 'verify_token', return_value=True) as verify:
            self.assertEqual(protected.verify_credentials(self.user, 'nope', '123456'), protected.REAUTH_FAILED)
        verify.assert_called_once_with('123456')
        with mock.patch.object(TOTPDevice, 'verify_token', return_value=True):
            self.assertEqual(protected.verify_credentials(self.user, 'pw-alice', '123456'), '')

    def test_failures_are_audited(self):
        protected.reauthenticate(_Req(self.user), 'nope')
        row = AuditLog.objects.get(object_type=protected.REAUTH_AUDIT_TYPE)
        self.assertEqual((row.user, row.action, row.success), (self.user, 'login_failed', False))
        self.assertEqual(row.ip_address, '203.0.113.9')
        self.assertNotIn('nope', str(row.extra_data) + row.description)

    def test_sixth_attempt_refused_even_when_correct(self):
        r = _Req(self.user)
        for _ in range(_limit()):
            self.assertEqual(protected.reauthenticate(r, 'nope'), protected.REAUTH_FAILED)
        self.assertTrue(protected.reauth_locked(self.user))
        error = protected.reauthenticate(r, 'pw-alice')
        self.assertIn('Too many failed attempts', error)
        self.assertFalse(protected.has_fresh_auth(r))
        # verify_credentials (profile e-mail change, Microsoft link) shares the limit.
        self.assertIn('Too many failed attempts', protected.verify_credentials(self.user, 'pw-alice'))

    def test_limit_follows_the_security_setting(self):
        with mock.patch('core.security_policy.lockout_failure_limit', return_value=3):
            for _ in range(3):
                protected.verify_credentials(self.user, 'nope')
            self.assertTrue(protected.reauth_locked(self.user))

    def test_old_failures_expire(self):
        for _ in range(_limit()):
            protected.verify_credentials(self.user, 'nope')
        AuditLog.objects.filter(object_type=protected.REAUTH_AUDIT_TYPE).update(
            timestamp=timezone.now() - timedelta(hours=2))
        self.assertFalse(protected.reauth_locked(self.user))
        self.assertEqual(protected.verify_credentials(self.user, 'pw-alice'), '')

    def test_signing_in_again_lifts_the_lockout(self):
        for _ in range(_limit()):
            protected.verify_credentials(self.user, 'nope')
        self.assertTrue(protected.reauth_locked(self.user))
        self.user.last_login = timezone.now() + timedelta(seconds=1)
        self.user.save(update_fields=['last_login'])
        self.assertFalse(protected.reauth_locked(self.user))

    def test_limit_is_per_user(self):
        bob = User.objects.create_user('bob', 'bob@msp.test', 'pw-bob')
        for _ in range(_limit()):
            protected.verify_credentials(self.user, 'nope')
        self.assertEqual(protected.verify_credentials(bob, 'pw-bob'), '')
