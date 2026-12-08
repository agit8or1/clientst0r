"""
Passkeys (Phase 111.1): the WebAuthn verifier (accounts/webauthn.py), the
passkey service (accounts/passkeys.py) and the pages (accounts/passkey_views.py).

A software authenticator built from `cryptography` keys signs real
registration and assertion responses; every refusal path is checked.
"""
import hashlib
import json
import struct
import time
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY

from accounts import passkeys, webauthn
from accounts.models import PasskeyCredential
from accounts.webauthn import WebAuthnError, b64url_encode

ORIGIN = 'https://clientst0r.example'
RP_ID = 'clientst0r.example'
MIDDLEWARE_WITH_2FA = [m for m in django_settings.MIDDLEWARE if 'AxesMiddleware' not in m]


# --- a tiny CBOR encoder (test side only) ------------------------------------

def _head(major, n):
    if n < 24:
        return bytes([major << 5 | n])
    if n < 256:
        return bytes([major << 5 | 24, n])
    if n < 65536:
        return bytes([major << 5 | 25]) + struct.pack('>H', n)
    return bytes([major << 5 | 26]) + struct.pack('>I', n)


def cbor(value):
    if value is None:
        return b'\xf6'
    if isinstance(value, bool):
        return b'\xf5' if value else b'\xf4'
    if isinstance(value, int):
        return _head(0, value) if value >= 0 else _head(1, -1 - value)
    if isinstance(value, bytes):
        return _head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode()
        return _head(3, len(raw)) + raw
    if isinstance(value, list):
        return _head(4, len(value)) + b''.join(cbor(v) for v in value)
    if isinstance(value, dict):
        return _head(5, len(value)) + b''.join(cbor(k) + cbor(v) for k, v in value.items())
    raise TypeError(value)


class SoftAuthenticator:
    def __init__(self, alg=webauthn.ALG_ES256, rp_id=RP_ID, cred_id=None):
        self.alg = alg
        self.rp_id = rp_id
        self.cred_id = cred_id or hashlib.sha256(repr(time.time_ns()).encode()).digest()[:16]
        self.count = 0
        if alg == webauthn.ALG_ES256:
            self.key = ec.generate_private_key(ec.SECP256R1())
            nums = self.key.public_key().public_numbers()
            self.cose = {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, 'big'), -3: nums.y.to_bytes(32, 'big')}
        else:
            self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            nums = self.key.public_key().public_numbers()
            self.cose = {1: 3, 3: -257, -1: nums.n.to_bytes(256, 'big'), -2: nums.e.to_bytes(3, 'big')}

    def sign(self, data):
        if self.alg == webauthn.ALG_ES256:
            return self.key.sign(data, ec.ECDSA(hashes.SHA256()))
        return self.key.sign(data, padding.PKCS1v15(), hashes.SHA256())

    @staticmethod
    def client_data(typ, challenge, origin=ORIGIN, **extra):
        body = {'type': typ, 'challenge': b64url_encode(challenge), 'origin': origin, 'crossOrigin': False}
        body.update(extra)
        return json.dumps(body).encode()

    def auth_data(self, flags=0x05, attested=False, rp_id=None, count=None, cose=None):
        out = hashlib.sha256((rp_id or self.rp_id).encode()).digest()
        out += bytes([flags | (0x40 if attested else 0)])
        out += struct.pack('>I', self.count if count is None else count)
        if attested:
            out += b'\x00' * 16 + struct.pack('>H', len(self.cred_id)) + self.cred_id + cbor(cose or self.cose)
        return out

    def create(self, challenge, *, origin=ORIGIN, typ='webauthn.create', flags=0x05, rp_id=None,
               fmt='none', att_stmt=None, cose=None):
        cdj = self.client_data(typ, challenge, origin)
        ad = self.auth_data(flags, attested=True, rp_id=rp_id, cose=cose)
        if fmt == 'packed' and att_stmt is None:
            att_stmt = {'alg': self.alg, 'sig': self.sign(ad + hashlib.sha256(cdj).digest())}
        att = cbor({'fmt': fmt, 'attStmt': att_stmt if att_stmt is not None else {}, 'authData': ad})
        return cdj, att

    def get(self, challenge, *, origin=ORIGIN, typ='webauthn.get', flags=0x05, rp_id=None, count=None,
            bump=True, **extra):
        if bump:
            self.count += 1
        cdj = self.client_data(typ, challenge, origin, **extra)
        ad = self.auth_data(flags, rp_id=rp_id, count=count)
        return cdj, ad, self.sign(ad + hashlib.sha256(cdj).digest())


CHALLENGE = b'c' * 32


# --- CBOR ----------------------------------------------------------------------

class CBORDecoderTests(SimpleTestCase):
    def test_round_trip(self):
        value = {1: 2, 3: -7, -2: b'xy', 'fmt': 'none', 'l': [True, False, None]}
        self.assertEqual(webauthn.cbor_decode(cbor(value)), value)

    def _refused(self, data):
        with self.assertRaises(WebAuthnError) as ctx:
            webauthn.cbor_decode(data)
        self.assertEqual(ctx.exception.code, 'bad_cbor')

    def test_indefinite_length_refused(self):
        self._refused(b'\x5f\x41a\xff')  # indefinite byte string
        self._refused(b'\xbf\x01\x02\xff')  # indefinite map

    def test_trailing_bytes_refused(self):
        self._refused(cbor({1: 2}) + b'\x00')

    def test_truncated_refused(self):
        self._refused(cbor(b'abcdef')[:-2])

    def test_tags_and_floats_refused(self):
        self._refused(b'\xc2\x41\x01')  # tag 2
        self._refused(b'\xfb' + b'\x00' * 8)  # float64

    def test_duplicate_keys_refused(self):
        self._refused(b'\xa2\x01\x01\x01\x02')

    def test_excessive_nesting_refused(self):
        data = b'\x81' * 20 + b'\x00'
        self._refused(data)

    def test_oversized_length_refused(self):
        self._refused(b'\x9b' + b'\xff' * 8)  # array claiming 2^64-1 items
        self._refused(b'\x1c')  # reserved additional info

    def test_non_bytes_and_huge_input_refused(self):
        self._refused('text')
        self._refused(b'\x00' * (webauthn.MAX_CBOR_BYTES + 1))


# --- registration ----------------------------------------------------------------

class RegistrationVerifierTests(SimpleTestCase):
    def _verify(self, cdj, att, challenge=CHALLENGE, rp_id=RP_ID, origins=(ORIGIN,)):
        return webauthn.verify_registration(client_data_json=cdj, attestation_object=att,
                                            challenge=challenge, rp_id=rp_id, origins=origins)

    def _code(self, cdj, att, **kw):
        with self.assertRaises(WebAuthnError) as ctx:
            self._verify(cdj, att, **kw)
        return ctx.exception.code

    def test_es256_none_attestation(self):
        auth = SoftAuthenticator()
        result = self._verify(*auth.create(CHALLENGE))
        self.assertEqual(result.alg, -7)
        self.assertEqual(result.credential_id, auth.cred_id)
        self.assertEqual(webauthn.cbor_decode(result.public_key), auth.cose)
        self.assertFalse(result.attestation_trusted)

    def test_rs256_none_attestation(self):
        auth = SoftAuthenticator(webauthn.ALG_RS256)
        self.assertEqual(self._verify(*auth.create(CHALLENGE)).alg, -257)

    def test_packed_self_attestation(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._verify(*auth.create(CHALLENGE, fmt='packed')).fmt, 'packed')

    def test_packed_bad_signature_refused(self):
        auth = SoftAuthenticator()
        cdj, att = auth.create(CHALLENGE, fmt='packed', att_stmt={'alg': -7, 'sig': b'0' * 70})
        self.assertEqual(self._code(cdj, att), 'bad_signature')

    def test_unknown_format_refused(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(*auth.create(CHALLENGE, fmt='tpm', att_stmt={'x': 1})),
                         'unsupported_attestation')

    def test_none_with_statement_refused(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(*auth.create(CHALLENGE, att_stmt={'sig': b'x'})), 'bad_attestation')

    def test_wrong_origin_refused(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(*auth.create(CHALLENGE, origin='https://evil.example')), 'wrong_origin')
        self.assertEqual(self._code(*auth.create(CHALLENGE, origin=ORIGIN + ':8443')), 'wrong_origin')

    def test_wrong_rp_id_refused(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(*auth.create(CHALLENGE, rp_id='evil.example')), 'wrong_rp_id')

    def test_wrong_type_refused(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(*auth.create(CHALLENGE, typ='webauthn.get')), 'wrong_type')

    def test_wrong_challenge_refused(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(*auth.create(b'x' * 32)), 'wrong_challenge')

    def test_user_presence_required(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(*auth.create(CHALLENGE, flags=0x04)), 'user_not_present')

    def test_unsupported_algorithm_refused(self):
        auth = SoftAuthenticator()
        cose = {1: 1, 3: -8, -1: 6, -2: b'k' * 32}  # EdDSA
        self.assertEqual(self._code(*auth.create(CHALLENGE, cose=cose)), 'unsupported_alg')

    def test_small_rsa_key_refused(self):
        auth = SoftAuthenticator()
        cose = {1: 3, 3: -257, -1: b'\xff' * 128, -2: b'\x01\x00\x01'}
        self.assertEqual(self._code(*auth.create(CHALLENGE, cose=cose)), 'bad_key')

    def test_point_off_curve_refused(self):
        auth = SoftAuthenticator()
        cose = dict(auth.cose)
        cose[-3] = b'\x01' * 32
        self.assertEqual(self._code(*auth.create(CHALLENGE, cose=cose)), 'bad_key')

    def test_malformed_attestation_object_refused(self):
        auth = SoftAuthenticator()
        cdj, att = auth.create(CHALLENGE)
        self.assertEqual(self._code(cdj, att[:-3]), 'bad_cbor')
        self.assertEqual(self._code(cdj, cbor(['not', 'a', 'map'])), 'bad_attestation')

    def test_auth_data_trailing_bytes_refused(self):
        auth = SoftAuthenticator()
        cdj = auth.client_data('webauthn.create', CHALLENGE)
        att = cbor({'fmt': 'none', 'attStmt': {}, 'authData': auth.auth_data(attested=True) + b'\x00'})
        self.assertEqual(self._code(cdj, att), 'bad_auth_data')

    def test_cross_origin_refused(self):
        auth = SoftAuthenticator()
        cdj = SoftAuthenticator.client_data('webauthn.create', CHALLENGE, crossOrigin=True)
        _, att = auth.create(CHALLENGE)
        self.assertEqual(self._code(cdj, att), 'wrong_origin')


# --- authentication ----------------------------------------------------------------

class AssertionVerifierTests(SimpleTestCase):
    def _verify(self, auth, cdj, ad, sig, stored=0, require_uv=False, challenge=CHALLENGE):
        return webauthn.verify_authentication(
            client_data_json=cdj, authenticator_data=ad, signature=sig, challenge=challenge,
            rp_id=RP_ID, origins=[ORIGIN], public_key=cbor(auth.cose), alg=auth.alg,
            stored_sign_count=stored, require_uv=require_uv)

    def _code(self, *args, **kw):
        with self.assertRaises(WebAuthnError) as ctx:
            self._verify(*args, **kw)
        return ctx.exception.code

    def test_es256_and_rs256_assertions(self):
        for alg in (webauthn.ALG_ES256, webauthn.ALG_RS256):
            auth = SoftAuthenticator(alg)
            self.assertEqual(self._verify(auth, *auth.get(CHALLENGE)).sign_count, 1)

    def test_bad_signature_refused(self):
        auth = SoftAuthenticator()
        cdj, ad, sig = auth.get(CHALLENGE)
        self.assertEqual(self._code(auth, cdj, ad, sig[:-2] + b'\x00\x00'), 'bad_signature')
        other = SoftAuthenticator()
        self.assertEqual(self._code(auth, *other.get(CHALLENGE)), 'bad_signature')

    def test_tampered_client_data_refused(self):
        auth = SoftAuthenticator()
        cdj, ad, sig = auth.get(CHALLENGE)
        self.assertEqual(self._code(auth, cdj.replace(b'"crossOrigin": false', b'"crossOrigin": null'), ad, sig),
                         'bad_signature')

    def test_sign_count_regression_refused(self):
        auth = SoftAuthenticator()
        auth.count = 5
        self.assertEqual(self._code(auth, *auth.get(CHALLENGE, bump=False), stored=5), 'sign_count')
        self.assertEqual(self._code(auth, *auth.get(CHALLENGE, count=0, bump=False), stored=5), 'sign_count')

    def test_zero_counters_accepted(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._verify(auth, *auth.get(CHALLENGE, count=0, bump=False), stored=0).sign_count, 0)

    def test_user_verification_required_for_step_up(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(auth, *auth.get(CHALLENGE, flags=0x01), require_uv=True), 'user_not_verified')

    def test_user_presence_required(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(auth, *auth.get(CHALLENGE, flags=0x04)), 'user_not_present')

    def test_wrong_type_origin_rp_challenge_refused(self):
        auth = SoftAuthenticator()
        self.assertEqual(self._code(auth, *auth.get(CHALLENGE, typ='webauthn.create')), 'wrong_type')
        self.assertEqual(self._code(auth, *auth.get(CHALLENGE, origin='http://clientst0r.example')),
                         'wrong_origin')
        self.assertEqual(self._code(auth, *auth.get(CHALLENGE, rp_id='example')), 'wrong_rp_id')
        self.assertEqual(self._code(auth, *auth.get(b'z' * 32)), 'wrong_challenge')

    def test_malformed_auth_data_refused(self):
        auth = SoftAuthenticator()
        cdj, ad, sig = auth.get(CHALLENGE)
        self.assertEqual(self._code(auth, cdj, ad[:30], sig), 'bad_auth_data')
        self.assertEqual(self._code(auth, cdj, ad + b'\x01', sig), 'bad_auth_data')

    def test_stored_algorithm_mismatch_refused(self):
        auth = SoftAuthenticator()
        with self.assertRaises(WebAuthnError) as ctx:
            webauthn.verify_authentication(
                client_data_json=auth.get(CHALLENGE)[0], authenticator_data=auth.auth_data(),
                signature=b'x', challenge=CHALLENGE, rp_id=RP_ID, origins=[ORIGIN],
                public_key=cbor(auth.cose), alg=webauthn.ALG_RS256, stored_sign_count=0)
        self.assertEqual(ctx.exception.code, 'bad_key')


# --- pages -----------------------------------------------------------------------------

def _login(client, user):
    """Signed in with the password step only; the once-per-session
    "set up 2FA" prompt already shown."""
    client.force_login(user)
    session = client.session
    session['2fa_prompted'] = True
    session.save()


def _verified(client, cred):
    session = client.session
    session[DEVICE_ID_SESSION_KEY] = cred.persistent_id
    session.save()


def _post_json(client, url, body):
    return client.post(url, data=json.dumps(body), content_type='application/json')


def _registration_body(auth, challenge, **kw):
    cdj, att = auth.create(challenge, **kw)
    return {'id': b64url_encode(auth.cred_id), 'rawId': b64url_encode(auth.cred_id), 'type': 'public-key',
            'name': 'Laptop', 'response': {'clientDataJSON': b64url_encode(cdj),
                                           'attestationObject': b64url_encode(att)}}


def _assertion_body(auth, challenge, cred_id=None, **kw):
    cdj, ad, sig = auth.get(challenge, **kw)
    raw = cred_id or auth.cred_id
    return {'id': b64url_encode(raw), 'rawId': b64url_encode(raw), 'type': 'public-key',
            'response': {'clientDataJSON': b64url_encode(cdj), 'authenticatorData': b64url_encode(ad),
                         'signature': b64url_encode(sig)}}


def _challenge(client):
    from accounts.webauthn import b64url_decode
    return b64url_decode(client.session[passkeys.SESSION_CHALLENGE]['challenge'])


def _store(user, auth, name='Key'):
    return PasskeyCredential.objects.create(
        user=user, name=name, confirmed=True, credential_id=b64url_encode(auth.cred_id),
        credential_hash=passkeys.credential_hash(auth.cred_id), public_key=cbor(auth.cose),
        alg=auth.alg, sign_count=auth.count)


@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=MIDDLEWARE_WITH_2FA, SECURE_SSL_REDIRECT=False,
                   REQUIRE_2FA=False)
class PasskeyRegistrationViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('pk-user', password='pw-123456', is_staff=True)
        self.client = Client()
        _login(self.client, self.user)

    def _confirm(self):
        return self.client.post(reverse('accounts:passkey_confirm'), {'password': 'pw-123456'})

    def test_anonymous_redirected(self):
        resp = Client().get(reverse('accounts:passkeys'))
        self.assertEqual(resp.status_code, 302)
        resp = Client().post(reverse('accounts:passkey_register_options'))
        self.assertEqual(resp.status_code, 302)

    def test_register_needs_fresh_confirmation(self):
        self.assertEqual(self.client.get(reverse('accounts:passkeys')).status_code, 200)
        resp = self.client.post(reverse('accounts:passkey_register_options'))
        self.assertEqual(resp.status_code, 403)
        resp = _post_json(self.client, reverse('accounts:passkey_register'), {})
        self.assertEqual(resp.status_code, 403)

    def test_wrong_password_does_not_confirm(self):
        self.client.post(reverse('accounts:passkey_confirm'), {'password': 'nope'})
        self.assertEqual(self.client.post(reverse('accounts:passkey_register_options')).status_code, 403)

    def test_register_es256_and_audit(self):
        from audit.models import AuditLog
        self._confirm()
        resp = self.client.post(reverse('accounts:passkey_register_options'))
        self.assertEqual(resp.status_code, 200)
        options = resp.json()['publicKey']
        self.assertEqual(options['rp']['id'], RP_ID)
        self.assertEqual(options['attestation'], 'none')
        auth = SoftAuthenticator()
        resp = _post_json(self.client, reverse('accounts:passkey_register'),
                          _registration_body(auth, _challenge(self.client)))
        self.assertEqual(resp.status_code, 200, resp.content)
        cred = PasskeyCredential.objects.get(user=self.user)
        self.assertEqual(cred.name, 'Laptop')
        self.assertTrue(AuditLog.objects.filter(object_type='passkey', action='create').exists())
        # A passkey counts as a 2FA device.
        from django_otp import user_has_device
        self.assertTrue(user_has_device(self.user))

    def test_register_rs256(self):
        self._confirm()
        self.client.post(reverse('accounts:passkey_register_options'))
        auth = SoftAuthenticator(webauthn.ALG_RS256)
        resp = _post_json(self.client, reverse('accounts:passkey_register'),
                          _registration_body(auth, _challenge(self.client)))
        self.assertEqual(resp.status_code, 200, resp.content)
        cred = PasskeyCredential.objects.get(user=self.user)
        self.assertEqual(cred.alg, -257)
        # The new passkey verifies this (password-confirmed) session, so the
        # user is not sent straight to the passkey page.
        self.assertEqual(self.client.session[DEVICE_ID_SESSION_KEY], cred.persistent_id)
        self.assertEqual(self.client.get(reverse('accounts:passkeys')).status_code, 200)

    def test_replayed_challenge_refused(self):
        self._confirm()
        self.client.post(reverse('accounts:passkey_register_options'))
        body = _registration_body(SoftAuthenticator(), _challenge(self.client))
        self.assertEqual(_post_json(self.client, reverse('accounts:passkey_register'), body).status_code, 200)
        resp = _post_json(self.client, reverse('accounts:passkey_register'), body)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 'no_challenge')

    def test_failed_attempt_consumes_challenge(self):
        self._confirm()
        self.client.post(reverse('accounts:passkey_register_options'))
        challenge = _challenge(self.client)
        auth = SoftAuthenticator()
        bad = _registration_body(auth, challenge, origin='https://evil.example')
        resp = _post_json(self.client, reverse('accounts:passkey_register'), bad)
        self.assertEqual(resp.json()['code'], 'wrong_origin')
        resp = _post_json(self.client, reverse('accounts:passkey_register'), _registration_body(auth, challenge))
        self.assertEqual(resp.json()['code'], 'no_challenge')
        self.assertFalse(PasskeyCredential.objects.exists())

    def test_expired_challenge_refused(self):
        self._confirm()
        self.client.post(reverse('accounts:passkey_register_options'))
        challenge = _challenge(self.client)
        session = self.client.session
        session[passkeys.SESSION_CHALLENGE]['expires'] = int(time.time()) - 1
        session.save()
        resp = _post_json(self.client, reverse('accounts:passkey_register'),
                          _registration_body(SoftAuthenticator(), challenge))
        self.assertEqual(resp.json()['code'], 'expired_challenge')

    def test_challenge_for_another_purpose_refused(self):
        self._confirm()
        auth = SoftAuthenticator()
        _verified(self.client, _store(self.user, auth))
        self.assertEqual(self.client.post(reverse('accounts:passkey_step_up_options')).status_code, 200)
        resp = _post_json(self.client, reverse('accounts:passkey_register'),
                          _registration_body(SoftAuthenticator(), _challenge(self.client)))
        self.assertEqual(resp.json()['code'], 'no_challenge')

    def test_duplicate_credential_refused(self):
        other = User.objects.create_user('other', password='x')
        auth = SoftAuthenticator()
        _store(other, auth)
        self._confirm()
        self.client.post(reverse('accounts:passkey_register_options'))
        resp = _post_json(self.client, reverse('accounts:passkey_register'),
                          _registration_body(auth, _challenge(self.client)))
        self.assertEqual(resp.json()['code'], 'duplicate')

    def test_raw_id_mismatch_refused(self):
        self._confirm()
        self.client.post(reverse('accounts:passkey_register_options'))
        body = _registration_body(SoftAuthenticator(), _challenge(self.client))
        body['rawId'] = b64url_encode(b'another-id')
        self.assertEqual(_post_json(self.client, reverse('accounts:passkey_register'), body).json()['code'],
                         'id_mismatch')

    def test_malformed_body_refused(self):
        self._confirm()
        self.client.post(reverse('accounts:passkey_register_options'))
        resp = self.client.post(reverse('accounts:passkey_register'), data=b'not json',
                                content_type='application/json')
        self.assertEqual(resp.status_code, 400)

    def test_reserved_names_renamed(self):
        self._confirm()
        self.client.post(reverse('accounts:passkey_register_options'))
        body = _registration_body(SoftAuthenticator(), _challenge(self.client))
        body['name'] = 'default'
        _post_json(self.client, reverse('accounts:passkey_register'), body)
        self.assertNotEqual(PasskeyCredential.objects.get().name, 'default')

    def test_portal_user_gets_404(self):
        from django.http import Http404
        from django.test import RequestFactory
        from accounts import passkey_views
        for view in (passkey_views.passkey_list, passkey_views.passkey_register_options,
                     passkey_views.passkey_step_up):
            request = RequestFactory().post('/')
            request.user = self.user
            request.session = self.client.session
            with mock.patch('core.portal_surface.is_portal_user', return_value=True):
                with self.assertRaises(Http404):
                    view(request)


@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=MIDDLEWARE_WITH_2FA, SECURE_SSL_REDIRECT=False)
class PasskeyDeleteViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('pk-del', password='pw-123456', is_staff=True)
        self.auth = SoftAuthenticator()
        self.cred = _store(self.user, self.auth)
        self.client = Client()
        _login(self.client, self.user)
        _verified(self.client, self.cred)

    def _fresh(self):
        from tech_access.protected import SESSION_KEY
        session = self.client.session
        session[SESSION_KEY] = int(time.time())
        session.save()

    def test_delete_needs_fresh_confirmation(self):
        self.client.post(reverse('accounts:passkey_delete', args=[self.cred.pk]))
        self.assertTrue(PasskeyCredential.objects.filter(pk=self.cred.pk).exists())

    def test_other_users_passkey_is_404(self):
        other = User.objects.create_user('pk-other', password='x')
        theirs = _store(other, SoftAuthenticator())
        self._fresh()
        resp = self.client.post(reverse('accounts:passkey_delete', args=[theirs.pk]))
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(PasskeyCredential.objects.filter(pk=theirs.pk).exists())

    def test_last_factor_kept_when_2fa_required(self):
        self._fresh()
        with mock.patch('core.security_policy.require_2fa', return_value=True):
            self.client.post(reverse('accounts:passkey_delete', args=[self.cred.pk]))
        self.assertTrue(PasskeyCredential.objects.filter(pk=self.cred.pk).exists())

    def test_delete_and_audit(self):
        from audit.models import AuditLog
        self._fresh()
        with mock.patch('core.security_policy.require_2fa', return_value=False):
            self.client.post(reverse('accounts:passkey_delete', args=[self.cred.pk]))
        self.assertFalse(PasskeyCredential.objects.filter(pk=self.cred.pk).exists())
        self.assertTrue(AuditLog.objects.filter(object_type='passkey', action='delete').exists())

    def test_get_not_allowed(self):
        self._fresh()
        self.assertEqual(self.client.get(reverse('accounts:passkey_delete', args=[self.cred.pk])).status_code, 405)


@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=MIDDLEWARE_WITH_2FA, SECURE_SSL_REDIRECT=False,
                   REQUIRE_2FA=False)
class PasskeySignInTests(TestCase):
    """The passkey as the second factor: a password-only session reaches
    nothing but the passkey page until an assertion verifies."""

    def setUp(self):
        self.user = User.objects.create_user('pk-signin', password='pw-123456', is_staff=True)
        self.auth = SoftAuthenticator()
        self.cred = _store(self.user, self.auth)
        self.client = Client()
        _login(self.client, self.user)  # password step done, no second factor yet

    def _finish(self, body):
        return _post_json(self.client, reverse('accounts:passkey_verify_finish'), body)

    def _options(self):
        resp = self.client.post(reverse('accounts:passkey_verify_options'))
        self.assertEqual(resp.status_code, 200, resp.content)
        return _challenge(self.client)

    def test_unverified_session_sent_to_passkey_page(self):
        resp = self.client.get('/core/secure-notes/')
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp['Location'].startswith(reverse('accounts:passkey_verify')))
        self.assertIn('_auth_user_id', self.client.session)
        self.assertEqual(self.client.get(reverse('accounts:passkey_verify')).status_code, 200)
        # Device management and other passkey pages stay closed.
        resp = self.client.get(reverse('accounts:passkeys'))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp['Location'].startswith(reverse('accounts:passkey_verify')))

    def test_passkey_verifies_session(self):
        from audit.models import AuditLog
        body = _assertion_body(self.auth, self._options())
        body['next'] = '/core/secure-notes/'
        resp = self._finish(body)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['redirect'], '/core/secure-notes/')
        self.assertEqual(self.client.session[DEVICE_ID_SESSION_KEY], self.cred.persistent_id)
        self.cred.refresh_from_db()
        self.assertEqual(self.cred.sign_count, 1)
        self.assertIsNotNone(self.cred.last_used_at)
        self.assertTrue(AuditLog.objects.filter(object_type='passkey', action='login').exists())
        resp = self.client.get(reverse('accounts:passkeys'))
        self.assertEqual(resp.status_code, 200)

    def test_offsite_next_ignored(self):
        body = _assertion_body(self.auth, self._options())
        body['next'] = 'https://evil.example/'
        self.assertEqual(self._finish(body).json()['redirect'], reverse('core:dashboard'))

    def test_other_users_credential_refused(self):
        other = User.objects.create_user('pk-victim', password='x')
        theirs = SoftAuthenticator()
        _store(other, theirs)
        resp = self._finish(_assertion_body(theirs, self._options()))
        self.assertEqual(resp.json()['code'], 'unknown_credential')
        self.assertNotIn(DEVICE_ID_SESSION_KEY, self.client.session)

    def test_bad_signature_refused_and_audited(self):
        from audit.models import AuditLog
        body = _assertion_body(self.auth, self._options())
        body['response']['signature'] = b64url_encode(b'\x30\x06\x02\x01\x01\x02\x01\x01')
        resp = self._finish(body)
        self.assertEqual(resp.json()['code'], 'bad_signature')
        self.assertNotIn(DEVICE_ID_SESSION_KEY, self.client.session)
        self.assertTrue(AuditLog.objects.filter(object_type='passkey', success=False).exists())

    def test_replay_refused(self):
        body = _assertion_body(self.auth, self._options())
        self.assertEqual(self._finish(body).status_code, 200)
        # The session is verified now; a new unverified session replays it.
        c2 = Client()
        _login(c2, self.user)
        c2.post(reverse('accounts:passkey_verify_options'))
        resp = _post_json(c2, reverse('accounts:passkey_verify_finish'), body)
        self.assertIn(resp.json()['code'], ('wrong_challenge', 'sign_count'))

    def test_sign_count_regression_blocks_passkey(self):
        self.cred.sign_count = 10
        self.cred.save()
        self.auth.count = 3
        resp = self._finish(_assertion_body(self.auth, self._options()))
        self.assertEqual(resp.json()['code'], 'sign_count')
        self.cred.refresh_from_db()
        self.assertTrue(self.cred.clone_warning)
        # A clone flag ends every session of the user, this one included
        # (review 2026-12-08), so the passkey page is no longer available.
        resp = self.client.post(reverse('accounts:passkey_verify_options'))
        self.assertEqual(resp.json()['code'], 'not_available')
        # Signed in again, the blocked passkey is not offered.
        _login(self.client, self.user)
        resp = self.client.post(reverse('accounts:passkey_verify_options'))
        self.assertEqual(resp.json()['code'], 'no_passkey')

    def test_user_handle_mismatch_refused(self):
        body = _assertion_body(self.auth, self._options())
        body['response']['userHandle'] = b64url_encode(b'someone-else')
        self.assertEqual(self._finish(body).json()['code'], 'wrong_user')

    def test_finish_without_options_refused(self):
        resp = self._finish(_assertion_body(self.auth, b'q' * 32))
        self.assertEqual(resp.json()['code'], 'no_challenge')

    def test_repeated_failures_sign_out(self):
        for _ in range(passkeys.MAX_VERIFY_FAILURES):
            resp = self._finish(_assertion_body(self.auth, b'q' * 32))
        self.assertEqual(resp.json()['code'], 'too_many_failures')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_verify_pages_closed_without_passkey_or_login(self):
        self.assertEqual(Client().post(reverse('accounts:passkey_verify_options')).status_code, 403)
        plain = User.objects.create_user('no-pk', password='x', is_staff=True)
        c = Client()
        _login(c, plain)
        self.assertEqual(c.post(reverse('accounts:passkey_verify_options')).status_code, 403)

    def test_recovery_code_instead_of_passkey(self):
        from accounts.otp_views import generate_backup_codes
        codes = generate_backup_codes(self.user, 2)
        device = self.user.staticdevice_set.get(name='backup')
        resp = self.client.post(reverse('accounts:passkey_verify'), {'recovery_code': 'wrong'})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(DEVICE_ID_SESSION_KEY, self.client.session)
        device.refresh_from_db()
        self.assertGreater(device.throttling_failure_count, 0)  # django-otp throttling applies
        device.throttle_reset()
        resp = self.client.post(reverse('accounts:passkey_verify'), {'recovery_code': codes[0]})
        self.assertEqual(resp.status_code, 302)
        self.assertIn(DEVICE_ID_SESSION_KEY, self.client.session)
        self.assertEqual(device.token_set.count(), 1)  # single use

    def test_verified_session_cannot_reuse_verify(self):
        self._finish(_assertion_body(self.auth, self._options()))
        self.assertEqual(self.client.post(reverse('accounts:passkey_verify_options')).status_code, 403)


@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=MIDDLEWARE_WITH_2FA, SECURE_SSL_REDIRECT=False)
class PasskeyStepUpTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('pk-step', password='pw-123456', is_staff=True)
        self.auth = SoftAuthenticator()
        self.cred = _store(self.user, self.auth)
        self.client = Client()
        _login(self.client, self.user)
        _verified(self.client, self.cred)

    def _options(self):
        resp = self.client.post(reverse('accounts:passkey_step_up_options'))
        self.assertEqual(resp.json()['publicKey']['userVerification'], 'required')
        return _challenge(self.client)

    def _finish(self, body):
        return _post_json(self.client, reverse('accounts:passkey_step_up_finish'), body)

    def _fresh(self):
        from django.test import RequestFactory
        from tech_access.protected import has_fresh_auth
        request = RequestFactory().get('/')
        request.session = self.client.session
        return has_fresh_auth(request)

    def test_password_and_passkey_give_fresh_auth(self):
        body = _assertion_body(self.auth, self._options())
        body['password'] = 'pw-123456'
        resp = self._finish(body)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(self._fresh())
        # Adding another passkey is now allowed.
        self.assertEqual(self.client.post(reverse('accounts:passkey_register_options')).status_code, 200)

    def test_wrong_password_refused(self):
        body = _assertion_body(self.auth, self._options())
        body['password'] = 'wrong'
        self.assertEqual(self._finish(body).json()['code'], 'bad_password')
        self.assertFalse(self._fresh())
        # The challenge was consumed with the failed attempt.
        body['password'] = 'pw-123456'
        self.assertEqual(self._finish(body).json()['code'], 'no_challenge')

    def test_user_verification_required(self):
        body = _assertion_body(self.auth, self._options(), flags=0x01)
        body['password'] = 'pw-123456'
        self.assertEqual(self._finish(body).json()['code'], 'user_not_verified')
        self.assertFalse(self._fresh())

    def test_sign_in_challenge_not_usable_for_step_up(self):
        session = self.client.session
        session.pop(DEVICE_ID_SESSION_KEY)
        session.save()
        self.client.post(reverse('accounts:passkey_verify_options'))
        session = self.client.session
        session[DEVICE_ID_SESSION_KEY] = self.cred.persistent_id
        session.save()
        body = _assertion_body(self.auth, _challenge(self.client))
        body['password'] = 'pw-123456'
        self.assertEqual(self._finish(body).json()['code'], 'no_challenge')

    def test_password_alone_not_enough_for_passkey_user(self):
        from tech_access.protected import verify_credentials
        self.assertNotEqual(verify_credentials(self.user, 'pw-123456', ''), '')

    def test_totp_user_unchanged(self):
        from django_otp.plugins.otp_totp.models import TOTPDevice
        from tech_access.protected import verify_credentials
        plain = User.objects.create_user('totp-only', password='pw')
        self.assertEqual(verify_credentials(plain, 'pw', ''), '')
        TOTPDevice.objects.create(user=plain, name='default', confirmed=True)
        from tech_access.protected import REAUTH_FAILED
        self.assertEqual(verify_credentials(plain, 'pw', ''), REAUTH_FAILED)

    def test_confirmed_with_passkey_only_after_step_up(self):
        from django.test import RequestFactory
        from tech_access.protected import confirmed_with_passkey
        body = _assertion_body(self.auth, self._options())
        body['password'] = 'pw-123456'
        self._finish(body)
        request = RequestFactory().get('/')
        request.session = self.client.session
        request.user = self.user
        self.assertTrue(confirmed_with_passkey(request))
        request.session['tech_access_reauth_via'] = 'password'
        self.assertFalse(confirmed_with_passkey(request))

    def test_reauthenticate_accepts_password_after_passkey_step_up(self):
        from django.test import RequestFactory
        from tech_access.protected import SESSION_KEY, reauthenticate
        request = RequestFactory().get('/')
        request.session = self.client.session
        request.user = self.user
        self.assertNotEqual(reauthenticate(request, 'pw-123456'), '')  # no step-up yet
        body = _assertion_body(self.auth, self._options())
        body['password'] = 'pw-123456'
        self._finish(body)
        request.session = self.client.session
        stamp = request.session[SESSION_KEY]
        self.assertNotEqual(reauthenticate(request, 'wrong'), '')
        self.assertEqual(reauthenticate(request, 'pw-123456'), '')
        self.assertEqual(request.session[SESSION_KEY], stamp)  # window not extended

    def test_confirm_link_only_for_passkey_users(self):
        from django.template import Context, Template
        from django.test import RequestFactory
        tpl = Template('{% load passkey_tags %}{% passkey_confirm_link %}')
        request = RequestFactory().get('/tech-access/')
        request.user = self.user
        self.assertIn(reverse('accounts:passkey_step_up'), tpl.render(Context({'request': request})))
        request.user = User.objects.create_user('no-passkey', password='x')
        self.assertEqual(tpl.render(Context({'request': request})), '')

    def test_step_up_page_renders(self):
        self.assertEqual(self.client.get(reverse('accounts:passkey_step_up')).status_code, 200)
        self.assertEqual(Client().get(reverse('accounts:passkey_step_up')).status_code, 302)


@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=MIDDLEWARE_WITH_2FA, SECURE_SSL_REDIRECT=False,
                   REQUIRE_2FA=False)
class PasskeyReviewFixTests(TestCase):
    """Independent review of 2026-12-08: a repeated assertion is a replay, not
    a clone; a clone flag ends every session; no origin from the Host header
    outside development."""

    def setUp(self):
        self.user = User.objects.create_user('pk-review', password='pw-123456', is_staff=True)
        self.auth = SoftAuthenticator()
        self.cred = _store(self.user, self.auth)

    def _pending(self):
        client = Client()
        _login(client, self.user)
        client.post(reverse('accounts:passkey_verify_options'))
        return client

    def _copy_challenge(self, source, target):
        session = target.session
        session[passkeys.SESSION_CHALLENGE] = source.session[passkeys.SESSION_CHALLENGE]
        session.save()

    def _double_submit(self, **kw):
        first = self._pending()
        second = Client()
        _login(second, self.user)
        # The second request copied the session before the first consumed it.
        self._copy_challenge(first, second)
        body = _assertion_body(self.auth, _challenge(first), **kw)
        url = reverse('accounts:passkey_verify_finish')
        self.assertEqual(_post_json(first, url, body).status_code, 200)
        return _post_json(second, url, body)

    def test_double_submit_is_a_replay_not_a_clone(self):
        resp = self._double_submit()
        self.assertEqual(resp.json()['code'], 'replay')
        self.cred.refresh_from_db()
        self.assertFalse(self.cred.clone_warning)

    def test_double_submit_with_zero_counter_refused(self):
        self.auth.count = 0
        self.cred.sign_count = 0
        self.cred.save()
        resp = self._double_submit(count=0, bump=False)
        self.assertEqual(resp.json()['code'], 'replay')

    def test_clone_flag_ends_all_sessions(self):
        from accounts.models import UserProfile
        before = UserProfile.objects.filter(user=self.user).values_list('sessions_valid_after', flat=True).first()
        self.cred.sign_count = 10
        self.cred.save()
        self.auth.count = 3
        client = self._pending()
        resp = _post_json(client, reverse('accounts:passkey_verify_finish'),
                          _assertion_body(self.auth, _challenge(client)))
        self.assertEqual(resp.json()['code'], 'sign_count')
        after = UserProfile.objects.get(user=self.user).sessions_valid_after
        self.assertIsNotNone(after)
        self.assertNotEqual(before, after)

    @override_settings(WEBAUTHN_ORIGIN='', DEBUG=False)
    def test_no_origin_from_host_header_in_production(self):
        from core.models import SystemSetting
        s = SystemSetting.get_settings()
        s.site_url = ''
        s.save()
        from django.test import RequestFactory
        request = RequestFactory().get('/', HTTP_HOST='evil.example')
        with self.assertRaises(passkeys.PasskeyError) as ctx:
            passkeys.relying_party(request)
        self.assertEqual(ctx.exception.code, 'no_origin')
