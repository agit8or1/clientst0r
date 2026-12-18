"""117.90–117.93 regression tests: browser-extension verification key,
token-only extension endpoints, no secret material in decrypt/TOTP logs,
and the stable step-up refusal code on every bearer channel."""
import hashlib
import hmac
import json
import logging

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role
from api.models import APIKey
from core.models import Organization
from vault.models import Password, VaultAccessRule, WebExtensionAuthToken
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'fa-vault-plaintext-9137'


class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='FA Vault Co', slug='fa-vault-co')
        self.user = User.objects.create_user('fa-vault-owner', 'o@example.test', 'pw-fa-vault-1!')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.password = Password.objects.create(organization=self.org, title='Firewall admin',
                                                url='https://fw.example.test/')
        self.password.set_password(SECRET)
        self.password.save()
        self.token, self.row = WebExtensionAuthToken.issue(user=self.user, organization=self.org)

    def _bearer(self):
        return {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}

    def _nonce(self):
        r = Client().get('/vault/api/extension/verify-master/nonce/', **self._bearer())
        self.assertEqual(r.status_code, 200)
        return r.json()['nonce']

    def _verify(self, nonce, key):
        mac = hmac.new(key, nonce.encode(), hashlib.sha256).hexdigest()
        return Client().post('/vault/api/extension/verify-master/',
                             data=json.dumps({'nonce': nonce, 'hmac_hex': mac}),
                             content_type='application/json', **self._bearer())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ExtensionVerificationKeyTests(_Base):
    """117.90: the key is HKDF from the install key, bound to user + token."""

    def _pair(self, token=None):
        return Client().post('/vault/api/extension/verify-master/pair/',
                             HTTP_AUTHORIZATION=f'Bearer {token or self.token}')

    def test_password_hash_construction_is_refused(self):
        r = self._pair()
        self.assertEqual(r.status_code, 201)
        legacy = hashlib.sha256(self.user.password.encode()).digest()
        resp = self._verify(self._nonce(), legacy)
        self.assertEqual(resp.status_code, 401)
        self.assertFalse(resp.json()['verified'])

    def test_unpaired_token_never_verifies(self):
        legacy = hashlib.sha256(self.user.password.encode()).digest()
        resp = self._verify(self._nonce(), legacy)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()['code'], 'pairing_required')
        self.assertFalse(resp.json()['verified'])

    def test_paired_key_verifies_and_pairs_once(self):
        r = self._pair()
        self.assertEqual(r.status_code, 201)
        self.assertIn('no-store', r.get('Cache-Control', ''))
        key = bytes.fromhex(r.json()['verification_key'])
        self.assertNotEqual(key, hashlib.sha256(self.user.password.encode()).digest())
        self.assertEqual(self._verify(self._nonce(), key).status_code, 200)
        again = self._pair()
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.json()['code'], 'already_paired')
        self.assertNotIn('verification_key', again.json())

    def test_key_is_bound_to_token_and_user(self):
        key = bytes.fromhex(self._pair().json()['verification_key'])
        other_token, other_row = WebExtensionAuthToken.issue(user=self.user, organization=self.org)
        other_key = bytes.fromhex(self._pair(other_token).json()['verification_key'])
        self.assertNotEqual(key, other_key)
        # The first token's key does not verify for the second token.
        r = Client().get('/vault/api/extension/verify-master/nonce/',
                         HTTP_AUTHORIZATION=f'Bearer {other_token}')
        nonce = r.json()['nonce']
        mac = hmac.new(key, nonce.encode(), hashlib.sha256).hexdigest()
        resp = Client().post('/vault/api/extension/verify-master/',
                             data=json.dumps({'nonce': nonce, 'hmac_hex': mac}),
                             content_type='application/json',
                             HTTP_AUTHORIZATION=f'Bearer {other_token}')
        self.assertEqual(resp.status_code, 401)

    def test_key_depends_on_install_key(self):
        import base64
        key = bytes.fromhex(self._pair().json()['verification_key'])
        new_master = base64.b64encode(b'\x07' * 32).decode()
        with override_settings(APP_MASTER_KEY=new_master, APP_MASTER_KEY_PREVIOUS=''):
            self.row.refresh_from_db()
            self.assertNotEqual(self.row.verify_master_keys()[0], key)

    def test_nonce_is_single_use(self):
        key = bytes.fromhex(self._pair().json()['verification_key'])
        nonce = self._nonce()
        self.assertEqual(self._verify(nonce, key).status_code, 200)
        self.assertEqual(self._verify(nonce, key).status_code, 401)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ExtensionEndpointsRefuseCookieOnlyTests(_Base):
    """117.91: every csrf_exempt extension endpoint authenticates by bearer
    token only; a signed-in session cookie alone is refused."""

    def _cookie_client(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def test_cookie_only_requests_are_refused(self):
        c = self._cookie_client()
        pk = self.password.pk
        calls = [
            ('get', '/vault/api/extension/autofill/?url=https://fw.example.test/'),
            ('get', '/vault/api/extension/sync/'),
            ('get', f'/vault/api/extension/{pk}/totp/'),
            ('post', f'/vault/api/extension/{pk}/reveal/'),
            ('get', '/vault/api/extension/verify-master/nonce/'),
            ('post', '/vault/api/extension/verify-master/'),
            ('post', '/vault/api/extension/verify-master/pair/'),
            ('get', '/vault/api/extension/generate/'),
        ]
        for method, url in calls:
            with self.subTest(url=url):
                r = getattr(c, method)(url)
                self.assertEqual(r.status_code, 401, r.content)
                self.assertNotIn(SECRET.encode(), r.content)
        self.row.refresh_from_db()
        self.assertIsNone(self.row.master_paired_at)

    def test_bearer_still_works(self):
        r = Client().get('/vault/api/extension/generate/', **self._bearer())
        self.assertEqual(r.status_code, 200)


class _CaptureAll(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def text(self):
        out = []
        for r in self.records:
            out.append(r.getMessage())
            if r.exc_info:
                out.append(logging.Formatter().formatException(r.exc_info))
        return '\n'.join(out)


class DecryptLoggingTests(_Base):
    """117.92: nothing derived from plaintext, ciphertext or keys is logged at any level."""

    def setUp(self):
        super().setUp()
        self.handler = _CaptureAll()
        self.loggers = [logging.getLogger(), logging.getLogger('vault')]
        self.saved = [(lg, lg.level, lg.disabled) for lg in self.loggers]
        for lg in self.loggers:
            lg.addHandler(self.handler)
            lg.setLevel(logging.DEBUG)
            lg.disabled = False

    def tearDown(self):
        for lg, level, disabled in self.saved:
            lg.removeHandler(self.handler)
            lg.setLevel(level)
            lg.disabled = disabled
        super().tearDown()

    def _assert_clean(self, *needles):
        text = self.handler.text()
        for needle in needles:
            self.assertNotIn(needle, text)

    def test_successful_and_failed_decrypt_log_nothing_secret(self):
        from vault.encryption_v2 import EncryptionError, decrypt_v2, encrypt_v2
        blob = encrypt_v2(SECRET, org_id=self.org.pk, record_type='password')
        self.assertEqual(decrypt_v2(blob, org_id=self.org.pk, record_type='password'), SECRET)
        with self.assertRaises(EncryptionError) as ctx:
            decrypt_v2(blob, org_id=self.org.pk + 1, record_type='password')  # wrong AAD
        self.assertNotIn(SECRET, str(ctx.exception))
        with self.assertRaises(EncryptionError):
            decrypt_v2('!!not-base64!!', org_id=self.org.pk)
        self._assert_clean(SECRET, blob[:12], blob[-12:], 'context=', 'length=', 'version byte:')

    def test_undecodable_plaintext_bytes_are_not_quoted(self):
        # A value that decrypts to non-UTF-8 bytes: the UnicodeDecodeError
        # message quotes the bytes; only its type may reach logs or errors.
        import base64
        import os
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from vault.encryption import EncryptionError, decrypt, get_master_key
        nonce = os.urandom(12)
        raw = b'\xffsecret-bytes'
        blob = base64.b64encode(nonce + AESGCM(get_master_key()).encrypt(nonce, raw, None)).decode()
        with self.assertRaises(EncryptionError) as ctx:
            decrypt(blob)
        self.assertNotIn('0xff', str(ctx.exception))
        self.assertIn('UnicodeDecodeError', str(ctx.exception))

    def test_totp_paths_log_no_seed_material(self):
        seed = 'JBSWY3DPEHPK3PXP'
        self.password.set_otp_secret(f'otpauth://totp/x?secret={seed}&issuer=Acme')
        self.password.password_type = 'otp'
        self.password.save()
        self.assertTrue(self.password.generate_otp()['code'])
        bad = 'JBSWY3DP!@#$EHPK'
        self.password.set_otp_secret(bad)
        self.password.save()
        result = self.password.generate_otp()
        self.assertTrue(result['error'])
        self.assertNotIn('!', result['message'].replace('Invalid TOTP secret: it contains', ''))
        self._assert_clean(seed, seed[:4], bad, "{'!'", 'secret length', 'Secret length',
                           'Parsed parameters', 'issuer')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StepUpRefusalCodeTests(_Base):
    """117.93: every bearer channel answers a step-up rule with
    `code: step_up_required` and the entry's web path, never the secret."""

    def setUp(self):
        super().setUp()
        VaultAccessRule.objects.create(organization=self.org, name='Confirm first', scope='organization',
                                       effect='allow', require_reauth=True)
        self.web_path = f'/vault/{self.password.pk}/'

    def _check(self, r, message_key='error'):
        self.assertEqual(r.status_code, 403, r.content)
        body = r.json()
        self.assertEqual(body['code'], 'step_up_required')
        self.assertTrue(body['step_up_required'])
        self.assertEqual(body['web_path'], self.web_path)
        self.assertTrue(body[message_key])
        self.assertNotIn(SECRET.encode(), r.content)

    def test_extension_reveal_and_totp(self):
        self._check(Client().post(f'/vault/api/extension/{self.password.pk}/reveal/', **self._bearer()))

    def test_rest_api_reveal_otp_and_retrieve(self):
        _, raw = APIKey.create_key(organization=self.org, user=self.user, name='k', role=Role.OWNER)
        api = Client(HTTP_AUTHORIZATION=f'Bearer {raw}')
        self._check(api.post(f'/api/passwords/{self.password.pk}/reveal/'))
        self._check(api.get(f'/api/passwords/{self.password.pk}/?reveal=true'))

    @override_settings(REQUIRE_2FA=False)
    def test_mobile_reveal(self):
        c = Client()
        r = c.post('/api/mobile/v1/auth/login/',
                   data=json.dumps({'username': self.user.username, 'password': 'pw-fa-vault-1!'}),
                   content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        token = r.json()['token']
        r = c.post(f'/api/mobile/v1/vault/{self.password.pk}/reveal/', data='',
                   content_type='application/json', HTTP_AUTHORIZATION=f'Token {token}')
        self._check(r, message_key='detail')

    def test_web_reveal_has_code(self):
        c = Client()
        c.force_login(self.user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        r = c.post(f'/vault/{self.password.pk}/reveal/')
        self._check(r)

    def test_approval_code(self):
        VaultAccessRule.objects.all().delete()
        self.password.requires_reveal_approval = True
        self.password.save()
        r = Client().post(f'/vault/api/extension/{self.password.pk}/reveal/', **self._bearer())
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'approval_required')
        self.assertNotIn('web_path', r.json())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, CACHES={
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'nonce-default'},
    'ratelimit': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'nonce-shared'},
})
class ExtensionNonceAcrossWorkersTests(_Base):
    """153.80: the verification nonce lives in the store every worker shares
    ('ratelimit'), so the POST is accepted by another worker process than the
    one that issued the nonce. Simulated by clearing the per-process default
    cache between the two requests (what a second worker sees)."""

    def test_nonce_issued_by_one_worker_is_accepted_by_another(self):
        from django.core.cache import caches
        r = Client().post('/vault/api/extension/verify-master/pair/', **self._bearer())
        self.assertEqual(r.status_code, 201)
        key = bytes.fromhex(r.json()['verification_key'])
        nonce = self._nonce()
        caches['default'].clear()
        resp = self._verify(nonce, key)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.json().get('verified'))
