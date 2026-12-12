"""The former published installer password is refused on every sign-in path
(accounts/default_password.py, v3.17.895)."""
from __future__ import annotations

import json

from django.conf import settings as django_settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from accounts.default_password import PUBLISHED_PASSWORDS, REFUSED_MESSAGE, is_published

User = get_user_model()
MIDDLEWARE_NO_AXES = [m for m in django_settings.MIDDLEWARE if 'AxesMiddleware' not in m]
GOOD = 'A-much-better-passphrase-91'


class BackendTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser('admin', 'a@example.com', PUBLISHED_PASSWORDS[0])

    def _auth(self, username, password):
        return authenticate(RequestFactory().post('/'), username=username, password=password)

    def test_every_published_value_is_refused_even_when_it_is_the_accounts_password(self):
        for pw in PUBLISHED_PASSWORDS:
            with self.subTest(pw=pw):
                self.admin.set_password(pw)
                self.admin.save()
                self.assertIsNone(self._auth('admin', pw))

    def test_other_passwords_still_work(self):
        self.admin.set_password(GOOD)
        self.admin.save()
        self.assertEqual(self._auth('admin', GOOD), self.admin)

    def test_refusal_does_not_depend_on_the_account(self):
        # Same outcome for an unknown user: nothing is revealed about accounts.
        self.assertIsNone(self._auth('nobody-here', PUBLISHED_PASSWORDS[0]))

    def test_is_published_is_exact(self):
        self.assertTrue(is_published(PUBLISHED_PASSWORDS[0]))
        for other in ('changeme123!', 'ChangeMe123', ' ChangeMe123!', '', None, 123):
            with self.subTest(other=other):
                self.assertFalse(is_published(other))


@override_settings(MIDDLEWARE=MIDDLEWARE_NO_AXES, SECURE_SSL_REDIRECT=False)
class StaffSignInTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser('admin', 'a@example.com', PUBLISHED_PASSWORDS[0])

    def _post(self, c, username, password):
        return c.post(reverse('two_factor:login'), {
            'login_view-current_step': 'auth',
            'auth-username': username,
            'auth-password': password,
        })

    def test_published_password_is_refused_with_a_recovery_message(self):
        c = Client()
        r = self._post(c, 'admin', PUBLISHED_PASSWORDS[0])
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('_auth_user_id', c.session)
        self.assertContains(r, 'manage.py changepassword')

    def test_unknown_user_gets_the_same_message(self):
        r = self._post(Client(), 'nobody-here', PUBLISHED_PASSWORDS[0])
        self.assertContains(r, 'manage.py changepassword')

    def test_wrong_ordinary_password_gets_the_ordinary_error(self):
        r = self._post(Client(), 'admin', 'not-it-at-all-77')
        self.assertNotContains(r, 'manage.py changepassword')

    def test_reset_from_the_shell_restores_sign_in(self):
        self.admin.set_password(GOOD)
        self.admin.save()
        c = Client()
        self._post(c, 'admin', GOOD)
        # Either signed in, or moved on to the 2FA step: the password step passed.
        self.assertTrue('_auth_user_id' in c.session or any('login_view' in k or 'wizard' in k for k in c.session.keys()))
        r = self._post(Client(), 'admin', GOOD)
        if r.status_code == 200:
            self.assertNotContains(r, REFUSED_MESSAGE)


@override_settings(MIDDLEWARE=MIDDLEWARE_NO_AXES, SECURE_SSL_REDIRECT=False)
class MobileSignInTests(TestCase):
    def setUp(self):
        cache.clear()
        User.objects.create_superuser('admin', 'admin@example.com', PUBLISHED_PASSWORDS[0])

    def test_mobile_api_refuses_it_by_username_and_by_email(self):
        for username in ('admin', 'admin@example.com'):
            with self.subTest(username=username):
                cache.clear()
                r = Client().post('/api/mobile/v1/auth/login/',
                                  data=json.dumps({'username': username, 'password': PUBLISHED_PASSWORDS[0]}),
                                  content_type='application/json')
                self.assertNotEqual(r.status_code, 200, r.content)
                self.assertNotIn(b'"token"', r.content)


class BackendSelectionTests(TestCase):
    def test_never_chosen_to_load_a_session_user(self):
        from accounts.default_password import RefusePublishedPasswordBackend
        self.assertFalse(hasattr(RefusePublishedPasswordBackend, 'get_user'))
        u = User.objects.create_user('tech', password=GOOD)
        c = Client()
        c.force_login(u)
        self.assertNotIn('default_password', c.session.get('_auth_user_backend', ''))


class ValidatorTests(TestCase):
    def test_cannot_be_set_again(self):
        u = User.objects.create_user('tech', password=GOOD)
        for pw in PUBLISHED_PASSWORDS:
            with self.subTest(pw=pw):
                with self.assertRaises(ValidationError) as cm:
                    validate_password(pw, user=u)
                self.assertIn('published_password', [e.code for e in cm.exception.error_list])


class ReadinessTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_readiness_finds_every_published_value(self):
        from core import readiness
        for i, pw in enumerate(PUBLISHED_PASSWORDS):
            with self.subTest(pw=pw):
                u = User.objects.create_superuser(f'admin{i}', f'a{i}@example.com', pw)
                self.assertTrue(readiness.default_password_in_use(u))

    def test_system_warning_points_at_the_shell_reset(self):
        from core.system_warnings import _warnings_from_default_password
        User.objects.create_superuser('admin', 'a@example.com', PUBLISHED_PASSWORDS[0])
        rows = _warnings_from_default_password()
        self.assertIn('changepassword', rows[0]['detail'])
