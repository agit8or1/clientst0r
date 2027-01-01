"""The browser push key pair and contact live in the database (roadmap 59.26)."""
import importlib
import os
from unittest import mock

from django.apps import apps as django_apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from core.models import SystemSetting
from psa import webpush
from psa.models import WebPushVapidKey

TEST_MIDDLEWARE = [m for m in settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]


def _pair():
    _key, public, pem = webpush.generate_key_pair()
    return public, pem


def _environ(public, private):
    return {'WEBPUSH_VAPID_PUBLIC_KEY': public, 'WEBPUSH_VAPID_PRIVATE_KEY': private}


class PairInUseTests(TestCase):
    """The pair subscriptions were made with stays the one in use."""
    migration = importlib.import_module('psa.migrations.0132_web_push_key_pair_from_environment')

    def carry(self, environ):
        self.migration.carry_over_environment(django_apps, None, environ=environ)

    def in_use_before(self, environ):
        """What 3.17.939 used: the environment pair when set, else the row."""
        with override_settings(**environ):
            return webpush.public_key()

    def assertSigns(self, public):
        """The stored private key belongs to `public`."""
        key, used = webpush.vapid_keys()
        self.assertEqual(used, public)
        self.assertEqual(webpush.b64u_encode(webpush._public_bytes(key.public_key())), public)
        self.assertEqual(WebPushVapidKey.objects.count(), 1)

    def test_environment_pair_without_a_row(self):
        public, pem = _pair()
        before = self.in_use_before(_environ(public, pem))
        self.carry(_environ(public, pem))
        self.assertSigns(before)

    def test_environment_pair_wins_over_a_different_row(self):
        stored, stored_pem = _pair()
        WebPushVapidKey.objects.create(public_key=stored, private_key=stored_pem)
        public, pem = _pair()
        before = self.in_use_before(_environ(public, pem))
        self.carry(_environ(public, pem))
        self.assertNotEqual(before, stored)
        self.assertSigns(before)

    def test_raw_private_key_and_padded_public_key(self):
        key, public, _pem = webpush.generate_key_pair()
        raw = webpush.b64u_encode(key.private_numbers().private_value.to_bytes(32, 'big'))
        environ = _environ(public + '=', raw)
        before = self.in_use_before(environ)
        self.carry(environ)
        self.assertEqual(before, public)
        self.assertSigns(before)

    def test_stored_pair_stays_without_an_environment_pair(self):
        stored, pem = _pair()
        WebPushVapidKey.objects.create(public_key=stored, private_key=pem)
        other, other_pem = _pair()
        for environ in ({}, _environ('', ''), _environ(other, ''), _environ('', other_pem)):
            with self.subTest(set=[k for k, v in environ.items() if v]):
                self.assertEqual(self.in_use_before(environ), stored)
                self.carry(environ)
                self.assertSigns(stored)

    def test_invalid_pairs_are_skipped_and_not_logged(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        stored, stored_pem = _pair()
        WebPushVapidKey.objects.create(public_key=stored, private_key=stored_pem)
        public, pem = _pair()
        p384 = ec.generate_private_key(ec.SECP384R1())
        p384_pem = p384.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()).decode()
        cases = {'mismatch': (_pair()[0], pem), 'garbage': ('pub-key', 'priv-key'),
                 'broken pem': (public, '-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----'),
                 'zero': (public, webpush.b64u_encode(bytes(32))), 'not ascii': ('é', pem),
                 'other curve': (webpush.b64u_encode(webpush._public_bytes(p384.public_key())), p384_pem)}
        for name, (pub, priv) in cases.items():
            with self.subTest(name), self.assertLogs('psa.webpush', level='WARNING') as logs:
                self.carry(_environ(pub, priv))
                self.assertSigns(stored)
                self.assertNotIn(priv, '\n'.join(logs.output))

    def test_fresh_install_makes_its_own_pair(self):
        self.carry({})
        self.assertFalse(WebPushVapidKey.objects.exists())
        self.assertSigns(webpush.public_key())

    def test_running_again_changes_nothing(self):
        public, pem = _pair()
        self.carry(_environ(public, pem))
        self.carry(_environ(public, pem))
        self.assertSigns(public)

    def test_the_private_key_is_encrypted_at_rest(self):
        public, pem = _pair()
        self.carry(_environ(public, pem))
        with connection.cursor() as cur:
            cur.execute('SELECT private_key FROM psa_web_push_vapid_keys')
            raw = cur.fetchone()[0]
        self.assertTrue(raw.startswith(('enc2$', 'enc3$')))
        self.assertNotIn('PRIVATE KEY', raw)

    def test_test_runs_skip_the_copy(self):
        public, pem = _pair()
        with mock.patch.dict(os.environ, _environ(public, pem)), mock.patch('sys.argv', ['manage.py', 'test']):
            self.migration.carry_over_unless_testing(django_apps, None)
        self.assertFalse(WebPushVapidKey.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PushContactTests(TestCase):

    def setUp(self):
        from psa.tests._base import _enable_psa_global
        _enable_psa_global()
        User = get_user_model()
        self.admin = User.objects.create_superuser('push-su', 'k@example.test', 'pw')
        self.plain = User.objects.create_user('push-plain', 'p@example.test', 'pw', is_staff=True)
        self.url = reverse('psa:settings')
        self.login(self.admin)

    def login(self, user):
        self.client.force_login(user)
        session = self.client.session
        session['2fa_prompted'] = True
        session.save()

    def post(self, value):
        return self.client.post(self.url, {'action': 'save_push_contact', 'webpush_vapid_subject': value})

    def stored(self):
        return SystemSetting.get_settings().webpush_vapid_subject

    def test_saved_used_audited_and_cleared(self):
        self.post('mailto:push@example.test')
        self.assertEqual(webpush._subject(), 'mailto:push@example.test')
        self.assertContains(self.client.get(self.url), 'value="mailto:push@example.test"')
        row = AuditLog.objects.filter(object_repr='Browser push contact').latest('pk')
        self.assertEqual(row.extra_data['changed_fields']['webpush_vapid_subject'],
                         {'from': '', 'to': 'mailto:push@example.test'})
        self.post('')
        with override_settings(SITE_URL='https://psa.example.test/'):
            self.assertEqual(webpush._subject(), 'https://psa.example.test')

    def test_only_mailto_and_https(self):
        self.post('https://psa.example.test/contact')
        for bad in ('push@example.test', 'http://psa.example.test', 'mailto:nobody', 'javascript:alert(1)',
                    'https://psa.example.test/' + 'a' * 250):
            self.post(bad)
            self.assertEqual(self.stored(), 'https://psa.example.test/contact', bad)

    def test_non_admin_is_refused(self):
        self.login(self.plain)
        self.assertEqual(self.post('mailto:push@example.test').status_code, 404)
        self.assertEqual(self.stored(), '')
