"""
8.22 — mobile app token lifetime from MOBILE_TOKEN_TTL_DAYS (default 90 days,
0 = no expiry, invalid → default + warning), enforced at the auth boundary,
with a grace rule for tokens issued before expiry applied.
"""
import importlib
import json
import os
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from api_mobile import token_ttl
from api_mobile.models import MobileAuthToken

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]
NO_THROTTLE_REST = dict(django_settings.REST_FRAMEWORK, DEFAULT_THROTTLE_CLASSES=[])
ME = '/api/mobile/v1/auth/me/'


def _get(token):
    return Client().get(ME, HTTP_AUTHORIZATION=f'Token {token}')


class EnvParsingTests(SimpleTestCase):
    def test_absent_or_empty_is_the_default(self):
        for raw in (None, '', '   '):
            with self.subTest(raw=raw):
                self.assertEqual(token_ttl.parse_ttl_days(raw), (90, None))

    def test_valid_values(self):
        for raw, days in (('1', 1), ('30', 30), (' 365 ', 365), ('3650', 3650), (45, 45)):
            with self.subTest(raw=raw):
                self.assertEqual(token_ttl.parse_ttl_days(raw), (days, None))

    def test_zero_means_no_expiry(self):
        self.assertEqual(token_ttl.parse_ttl_days('0'), (0, None))

    def test_invalid_falls_back_to_default_with_a_warning(self):
        for raw in ('abc', '-5', '3651', '1.5', '90d', '99999999999'):
            with self.subTest(raw=raw):
                with self.assertLogs('security', level='WARNING') as logs:
                    days, error = token_ttl.parse_ttl_days(raw)
                self.assertEqual(days, 90)
                self.assertTrue(error)
                self.assertIn('MOBILE_TOKEN_TTL_DAYS', logs.output[0])

    def test_settings_module_reads_the_environment(self):
        # config/settings.py sets the value from .env through settings_ttl_days
        # (reloading the settings module inside a test run is not safe).
        from pathlib import Path
        src = (Path(django_settings.BASE_DIR) / 'config' / 'settings.py').read_text()
        self.assertIn("MOBILE_TOKEN_TTL_DAYS = _mobile_token_ttl_days(os.getenv('MOBILE_TOKEN_TTL_DAYS'))", src)
        self.assertEqual(token_ttl.settings_ttl_days('30'), 30)
        self.assertEqual(token_ttl.settings_ttl_days('0'), 0)
        self.assertEqual(token_ttl.settings_ttl_days(None), 90)
        with self.assertLogs('security', level='WARNING'):
            self.assertEqual(token_ttl.settings_ttl_days('junk'), 90)
        self.assertIsInstance(django_settings.MOBILE_TOKEN_TTL_DAYS, int)

    def test_active_value_revalidates_overrides(self):
        with override_settings(MOBILE_TOKEN_TTL_DAYS=None):
            self.assertEqual(token_ttl.active_ttl_days(), 90)
        with override_settings(MOBILE_TOKEN_TTL_DAYS=0):
            self.assertEqual(token_ttl.active_ttl_days(), 0)
        with override_settings(MOBILE_TOKEN_TTL_DAYS=-1), self.assertLogs('security', level='WARNING'):
            self.assertEqual(token_ttl.active_ttl_days(), 90)


class LegacyExpiryRuleTests(SimpleTestCase):
    def setUp(self):
        self.now = timezone.now()

    def test_recently_used_token_gets_a_full_lifetime_from_last_use(self):
        created = self.now - timedelta(days=400)
        used = self.now - timedelta(hours=2)
        self.assertEqual(token_ttl.legacy_expiry(created, used, 90, self.now), used + timedelta(days=90))

    def test_long_unused_token_gets_the_grace_period_not_instant_expiry(self):
        created = self.now - timedelta(days=400)
        used = self.now - timedelta(days=200)
        self.assertEqual(token_ttl.legacy_expiry(created, used, 90, self.now), self.now + timedelta(days=7))

    def test_never_used_token_counts_from_issue(self):
        created = self.now - timedelta(days=10)
        self.assertEqual(token_ttl.legacy_expiry(created, None, 30, self.now), created + timedelta(days=30))

    def test_zero_lifetime_sets_no_expiry(self):
        self.assertIsNone(token_ttl.legacy_expiry(self.now, None, 0, self.now))


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=NO_THROTTLE_REST)
class ExpiryAtAuthBoundaryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('ttl-user', password='pw-ttl-123')

    def _login(self):
        resp = Client().post('/api/mobile/v1/auth/login/',
                             data=json.dumps({'username': 'ttl-user', 'password': 'pw-ttl-123'}),
                             content_type='application/json')
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()['token']

    @override_settings(MOBILE_TOKEN_TTL_DAYS=30)
    def test_sign_in_and_refresh_issue_tokens_with_the_configured_lifetime(self):
        before = timezone.now()
        raw = self._login()
        row = MobileAuthToken.lookup(raw)
        self.assertAlmostEqual(row.expires_at, before + timedelta(days=30), delta=timedelta(minutes=1))
        resp = Client().post('/api/mobile/v1/auth/refresh/', data='', content_type='application/json',
                             HTTP_AUTHORIZATION=f'Token {raw}')
        new = MobileAuthToken.lookup(resp.json()['token'])
        self.assertAlmostEqual(new.expires_at, timezone.now() + timedelta(days=30), delta=timedelta(minutes=1))

    def test_default_lifetime_is_90_days(self):
        with override_settings(MOBILE_TOKEN_TTL_DAYS=None):
            _raw, row = MobileAuthToken.issue(self.user)
        self.assertAlmostEqual(row.expires_at, timezone.now() + timedelta(days=90), delta=timedelta(minutes=1))

    @override_settings(MOBILE_TOKEN_TTL_DAYS=0)
    def test_zero_issues_tokens_without_expiry_and_leaves_old_ones_alone(self):
        raw, row = MobileAuthToken.issue(self.user)
        self.assertIsNone(row.expires_at)
        self.assertEqual(_get(raw).status_code, 200)
        row.refresh_from_db()
        self.assertIsNone(row.expires_at)

    @override_settings(MOBILE_TOKEN_TTL_DAYS=30)
    def test_expired_token_refused_exactly_like_revoked_and_unknown(self):
        expired_raw, expired = MobileAuthToken.issue(self.user)
        MobileAuthToken.objects.filter(pk=expired.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        revoked_raw, revoked = MobileAuthToken.issue(self.user)
        revoked.revoke()
        responses = [_get(expired_raw), _get(revoked_raw), _get('not-a-token')]
        self.assertEqual({r.status_code for r in responses}, {401})
        self.assertEqual({r.content for r in responses}, {responses[0].content})
        self.assertEqual({r.get('WWW-Authenticate') for r in responses}, {'Token'})

    @override_settings(MOBILE_TOKEN_TTL_DAYS=30)
    def test_token_without_expiry_gets_one_on_use_and_keeps_working(self):
        raw, row = MobileAuthToken.issue(self.user, ttl_days=0)  # issued while expiry was off
        last = timezone.now() - timedelta(hours=1)
        MobileAuthToken.objects.filter(pk=row.pk).update(created_at=last - timedelta(days=60), last_used_at=last)
        self.assertEqual(_get(raw).status_code, 200)
        row.refresh_from_db()
        self.assertAlmostEqual(row.expires_at, last + timedelta(days=30), delta=timedelta(seconds=5))

    @override_settings(MOBILE_TOKEN_TTL_DAYS=30)
    def test_long_dormant_token_gets_grace_then_stops(self):
        raw, row = MobileAuthToken.issue(self.user, ttl_days=0)
        old = timezone.now() - timedelta(days=200)
        MobileAuthToken.objects.filter(pk=row.pk).update(created_at=old, last_used_at=old)
        self.assertEqual(_get(raw).status_code, 200)  # not cut off by the upgrade
        row.refresh_from_db()
        self.assertAlmostEqual(row.expires_at, timezone.now() + timedelta(days=7), delta=timedelta(minutes=1))
        MobileAuthToken.objects.filter(pk=row.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(_get(raw).status_code, 401)

    @override_settings(MOBILE_TOKEN_TTL_DAYS=30)
    def test_revocation_unchanged(self):
        a, _ = MobileAuthToken.issue(self.user)
        b, _ = MobileAuthToken.issue(self.user, ttl_days=0)
        c, row_c = MobileAuthToken.issue(self.user)
        row_c.revoke()
        self.assertEqual(_get(c).status_code, 401)
        resp = Client().post('/api/mobile/v1/auth/revoke-all/', data='', content_type='application/json',
                             HTTP_AUTHORIZATION=f'Token {a}')
        self.assertEqual(resp.json()['revoked'], 2)
        self.assertEqual(_get(a).status_code, 401)
        self.assertEqual(_get(b).status_code, 401)
        self.assertIsNotNone(MobileAuthToken.lookup(b).revoked_at)


@override_settings(MOBILE_TOKEN_TTL_DAYS=90)
class UpgradeMigrationTests(TestCase):
    """api_mobile 0004 stamps an expiry on unrevoked tokens that had none."""

    def _run(self):
        from django.apps import apps
        mod = importlib.import_module('api_mobile.migrations.0004_mobile_token_expiry')
        mod.stamp_legacy_expiry(apps, SimpleNamespace(connection=connection))

    def test_existing_tokens_get_an_expiry_without_being_cut_off(self):
        user = User.objects.create_user('mig-user', password='pw')
        now = timezone.now()
        _, active = MobileAuthToken.issue(user, ttl_days=0)
        _, dormant = MobileAuthToken.issue(user, ttl_days=0)
        _, revoked = MobileAuthToken.issue(user, ttl_days=0)
        _, dated = MobileAuthToken.issue(user, ttl_days=10)
        MobileAuthToken.objects.filter(pk=active.pk).update(created_at=now - timedelta(days=200),
                                                            last_used_at=now - timedelta(days=1))
        MobileAuthToken.objects.filter(pk=dormant.pk).update(created_at=now - timedelta(days=300),
                                                             last_used_at=now - timedelta(days=300))
        revoked.revoke()
        dated_expiry = MobileAuthToken.objects.get(pk=dated.pk).expires_at

        self._run()
        rows = {r.pk: r for r in MobileAuthToken.objects.all()}
        self.assertAlmostEqual(rows[active.pk].expires_at, now + timedelta(days=89), delta=timedelta(minutes=1))
        self.assertAlmostEqual(rows[dormant.pk].expires_at, now + timedelta(days=7), delta=timedelta(minutes=1))
        self.assertIsNone(rows[revoked.pk].expires_at)
        self.assertEqual(rows[dated.pk].expires_at, dated_expiry)
        self.assertTrue(all(rows[pk].is_active for pk in (active.pk, dormant.pk)))
        self._run()  # idempotent
        self.assertEqual(MobileAuthToken.objects.get(pk=active.pk).expires_at, rows[active.pk].expires_at)

    @override_settings(MOBILE_TOKEN_TTL_DAYS=0)
    def test_expiry_off_changes_nothing(self):
        user = User.objects.create_user('mig-user0', password='pw')
        _, row = MobileAuthToken.issue(user)
        self._run()
        row.refresh_from_db()
        self.assertIsNone(row.expires_at)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SecurityFeaturesShowsLifetimeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import Organization
        cls.org = Organization.objects.create(name='TTL Customer', slug='ttl-customer')
        cls.su = User.objects.create_user('ttl_su', 'su@msp.test', 'pw-ttl-123!', is_superuser=True,
                                          is_staff=True)

    def _state(self, env=None):
        from core import security_features as sf
        environ = {k: v for k, v in os.environ.items() if k != 'MOBILE_TOKEN_TTL_DAYS'}
        environ.update(env or {})
        with mock.patch.object(sf, '_environ', return_value=environ):
            return {f['key']: f['effective'] for f in sf.effective_states(self.org)}['sessions']

    @override_settings(MOBILE_TOKEN_TTL_DAYS=90)
    def test_default_is_on_and_names_the_value(self):
        state = self._state()
        self.assertEqual(state['state'], 'on')
        self.assertIn('expire 90 days', state['text'])
        self.assertNotIn('MOBILE_TOKEN_TTL_DAYS', state['env'])

    @override_settings(MOBILE_TOKEN_TTL_DAYS=0)
    def test_zero_is_a_warning_not_healthy(self):
        state = self._state({'MOBILE_TOKEN_TTL_DAYS': '0'})
        self.assertEqual(state['state'], 'partial')
        self.assertIn('no expiry', state['text'])
        self.assertIn('MOBILE_TOKEN_TTL_DAYS', state['env'])

    @override_settings(MOBILE_TOKEN_TTL_DAYS=90)
    def test_invalid_env_value_is_named_and_not_healthy(self):
        state = self._state({'MOBILE_TOKEN_TTL_DAYS': 'forever'})
        self.assertEqual(state['state'], 'partial')
        self.assertIn('not valid', state['text'])
        self.assertIn('90 days', state['text'])

    @override_settings(MOBILE_TOKEN_TTL_DAYS=45)
    def test_page_shows_the_active_value(self):
        self.client.force_login(self.su)
        resp = self.client.get(reverse('core:security_features'), {'org': self.org.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Mobile tokens: expire 45 days after sign-in or refresh.', resp.content.decode())
