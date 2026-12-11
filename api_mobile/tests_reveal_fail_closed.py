"""Mobile vault reveal fails closed (51.89, REG-01; OCT-2).

Moved from the offline `security_tests/` suite, whose stale test doubles had
stopped these checks from running. POST /api/mobile/v1/vault/<id>/reveal/
must not decrypt or return the secret when the member may not reveal, when
the vault access policy cannot be evaluated, or when it returns no decision.
"""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role, RoleTemplate
from api_mobile.tests import (NO_THROTTLE_REST, TEST_MIDDLEWARE, _auth_post,
                              _clear_throttle_cache, _post)
from core.models import Organization
from vault.models import Password

SECRET = 's3cret-mobile-reg01'


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=NO_THROTTLE_REST)
class MobileRevealFailClosedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Example Accounting', slug='reg01-mobile')
        see_only = RoleTemplate.objects.create(name='reg01 mobile see only', vault_view=True,
                                               vault_view_password=False)
        reveal = RoleTemplate.objects.create(name='reg01 mobile reveal', vault_view=True,
                                             vault_view_password=True)
        cls.reader = User.objects.create_user('reg01-m-reader', password='hunter2')
        Membership.objects.create(user=cls.reader, organization=cls.org, role=Role.READONLY,
                                  role_template=see_only, is_active=True)
        cls.revealer = User.objects.create_user('reg01-m-revealer', password='hunter2')
        Membership.objects.create(user=cls.revealer, organization=cls.org, role=Role.EDITOR,
                                  role_template=reveal, is_active=True)
        cls.entry = Password.objects.create(organization=cls.org, title='Router', username='admin')
        cls.entry.set_password(SECRET)
        cls.entry.save()

    def setUp(self):
        _clear_throttle_cache()
        self.client = Client()

    def _token(self, username):
        resp = _post(self.client, '/api/mobile/v1/auth/login/', {'username': username, 'password': 'hunter2'})
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()['token']

    def _reveal(self, username):
        token = self._token(username)
        with patch.object(Password, 'get_password', side_effect=AssertionError('decrypted')) as get_pw:
            resp = _auth_post(self.client, f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', token)
        get_pw.assert_not_called()
        self.assertNotIn(SECRET.encode(), resp.content)
        self.assertNotIn('secret', resp.json())
        return resp

    def test_mobile_denies_readonly(self):
        self.assertEqual(self._reveal('reg01-m-reader').status_code, 403)

    def test_policy_failure_does_not_release_secret(self):
        with patch('vault.access_rules.evaluate', side_effect=RuntimeError('policy unavailable')):
            resp = self._reveal('reg01-m-revealer')
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json().get('code'), 'policy_unavailable')

    def test_invalid_policy_result_does_not_release_secret(self):
        with patch('vault.access_rules.evaluate', return_value={}):
            self.assertEqual(self._reveal('reg01-m-revealer').status_code, 403)

    def test_policy_denial_does_not_release_secret(self):
        with patch('vault.access_rules.evaluate', return_value={'allowed': False, 'reason': 'Outside hours'}):
            self.assertEqual(self._reveal('reg01-m-revealer').status_code, 403)

    def test_member_who_may_reveal_still_gets_the_secret(self):
        token = self._token('reg01-m-revealer')
        resp = _auth_post(self.client, f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', token)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json().get('secret'), SECRET)
