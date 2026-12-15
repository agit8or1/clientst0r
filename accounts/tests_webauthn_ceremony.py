"""WebAuthn ceremonies end to end for hardware-key step-up (audit 2026-12-15 §6, roadmap 151.11).

Complements accounts.tests_passkeys (verifier and passkey pages) and accounts.tests_hardware_keys
(attestation, classification, enforcement). A software authenticator (an EC P-256 key generated in
the test with `cryptography`) builds real clientDataJSON, authenticatorData, attestation objects
("none" and "packed" with an x5c chain from a synthetic CA) and assertion signatures; the server-side
verifier and views run unmodified. Covered here, through the HTTP views:

* security-key enrolment: success, and refusal for a wrong origin, a wrong RP ID and an expired
  challenge (nothing is stored);
* hardware-key step-up before a vault reveal: wrong origin, wrong RP ID and an expired challenge are
  refused without granting fresh authentication; a captured assertion replayed against a new
  challenge is refused; a counter that goes backwards blocks the key and signs the user out
  everywhere; a revoked key's assertion is refused;
* recovery for a lost key: an exemption approved by a second administrator lets the ordinary step-up
  through, and ending it applies to the next reveal.

Physical authenticators (YubiKey / FIDO2 over USB or NFC, platform authenticators) and the browser
ceremony itself are NOT exercised here: they need real hardware and a browser.
"""
import time

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from accounts import hardware_keys, passkeys
from accounts.models import HardwareKeyRequirement, HardwareKeySettings, PasskeyCredential
from accounts.tests_hardware_keys import (HwAuthenticator, SECRET, _DBBase, _entry, _hw_cred, _set_mode)
from accounts.tests_passkeys import ORIGIN, RP_ID, _assertion_body, _challenge, _login, _post_json
from accounts.webauthn import b64url_encode
from vault import policy
from vault.tests_extension_gate import TEST_MIDDLEWARE

PASSWORD = 'pw-wp07-123'


@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class SecurityKeyEnrolmentCeremonyTests(_DBBase):
    def setUp(self):
        super().setUp()
        _set_mode(HardwareKeySettings.MODE_OPTIONAL)
        _entry(self.ca)
        self.user = self.member('s3-enrol')
        self.client = Client()
        _login(self.client, self.user)
        self.client.post(reverse('accounts:security_keys_mine'), {'action': 'confirm', 'password': PASSWORD})

    def _options(self):
        resp = self.client.post(reverse('accounts:security_key_register_options'))
        self.assertEqual(resp.status_code, 200, resp.content)
        opts = resp.json()['publicKey']
        self.assertEqual(opts['rp']['id'], RP_ID)
        return _challenge(self.client)

    def _register(self, auth, challenge, **kw):
        key, leaf = self.ca.leaf()
        cdj = auth.client_data('webauthn.create', challenge, kw.pop('origin', ORIGIN))
        import hashlib
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        from accounts.tests_hardware_keys import _der
        from accounts.tests_passkeys import cbor
        ad = auth.auth_data(0x05, attested=True, rp_id=kw.pop('rp_id', None))
        sig = key.sign(ad + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        att = cbor({'fmt': 'packed', 'attStmt': {'alg': -7, 'sig': sig, 'x5c': [_der(leaf)]}, 'authData': ad})
        body = {'id': b64url_encode(auth.cred_id), 'rawId': b64url_encode(auth.cred_id), 'type': 'public-key',
                'name': 'Blue key', 'response': {'clientDataJSON': b64url_encode(cdj),
                                                 'attestationObject': b64url_encode(att), 'transports': ['usb']}}
        return _post_json(self.client, reverse('accounts:security_key_register'), body)

    def test_enrolment_with_attestation_is_approved(self):
        resp = self._register(HwAuthenticator(), self._options())
        self.assertEqual(resp.status_code, 200, resp.content)
        cred = PasskeyCredential.objects.get(user=self.user)
        self.assertTrue(hardware_keys.is_approved_hardware(cred))

    def test_wrong_origin_rp_id_and_expired_challenge_refused(self):
        for kw, code in (({'origin': 'https://clientst0r.example.evil'}, 'wrong_origin'),
                         ({'origin': 'http://clientst0r.example'}, 'wrong_origin'),
                         ({'rp_id': 'evil.example'}, 'wrong_rp_id'),
                         ({'rp_id': 'example'}, 'wrong_rp_id')):
            with self.subTest(kw=kw):
                resp = self._register(HwAuthenticator(), self._options(), **kw)
                self.assertEqual((resp.status_code, resp.json()['code']), (400, code))
        challenge = self._options()
        session = self.client.session
        session[passkeys.SESSION_CHALLENGE]['expires'] = int(time.time()) - 1
        session.save()
        resp = self._register(HwAuthenticator(), challenge)
        self.assertEqual(resp.json()['code'], 'expired_challenge')
        self.assertFalse(PasskeyCredential.objects.filter(user=self.user).exists())


@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class HardwareStepUpCeremonyTests(_DBBase):
    """Vault reveal behind a hardware-key requirement; the step-up ceremony decides."""

    def setUp(self):
        super().setUp()
        _set_mode(HardwareKeySettings.MODE_ENFORCED)
        _entry(self.ca)
        self.user = self.member('s3-step')
        self.auth = HwAuthenticator()
        self.cred = _hw_cred(self.user, self.ca, auth=self.auth)
        HardwareKeyRequirement.objects.create(scope='user', user=self.user)
        self.pw = self.entry_pw()
        self.client = self._client()
        self.reveal_url = reverse('vault:password_reveal', args=[self.pw.pk])

    def _client(self):
        c = Client()
        _login(c, self.user)
        s = c.session
        s['current_organization_id'] = self.org.pk
        s.save()
        return c

    def _options(self, client=None):
        resp = (client or self.client).post(reverse('accounts:passkey_step_up_options') + '?hardware=1')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['publicKey']['rpId'], RP_ID)
        self.assertEqual(resp.json()['publicKey']['userVerification'], 'required')
        return _challenge(client or self.client)

    def _finish(self, body, client=None):
        body['password'] = PASSWORD
        return _post_json(client or self.client, reverse('accounts:passkey_step_up_finish'), body)

    def _reveal(self, client=None):
        return (client or self.client).post(self.reveal_url)

    def assert_no_reveal(self, client=None):
        resp = self._reveal(client)
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn(SECRET.encode(), resp.content)

    def test_step_up_with_the_key_reveals(self):
        self.assert_no_reveal()
        resp = self._finish(_assertion_body(self.auth, self._options(), flags=0x05))
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._reveal()
        self.assertEqual((resp.status_code, resp.json().get('password')), (200, SECRET))

    def test_wrong_origin_and_rp_id_refused(self):
        for kw, code in (({'origin': 'https://evil.example'}, 'wrong_origin'),
                         ({'origin': ORIGIN + ':8443'}, 'wrong_origin'),
                         ({'crossOrigin': True}, 'wrong_origin'),
                         ({'rp_id': 'evil.example'}, 'wrong_rp_id')):
            with self.subTest(kw=kw):
                client = self._client()     # a fresh session each time (failures sign out after five)
                resp = self._finish(_assertion_body(self.auth, self._options(client), **kw), client)
                self.assertEqual((resp.status_code, resp.json()['code']), (400, code))
                self.assert_no_reveal(client)

    def test_expired_challenge_refused(self):
        challenge = self._options()
        session = self.client.session
        session[passkeys.SESSION_CHALLENGE]['expires'] = int(time.time()) - 1
        session.save()
        resp = self._finish(_assertion_body(self.auth, challenge))
        self.assertEqual(resp.json()['code'], 'expired_challenge')
        self.assert_no_reveal()

    def test_captured_assertion_replayed_against_a_new_challenge_refused(self):
        captured = _assertion_body(self.auth, self._options())
        self.assertEqual(self._finish(dict(captured)).status_code, 200)
        attacker = self._client()
        self._options(attacker)          # a new challenge in the attacker's own session
        resp = self._finish(dict(captured), attacker)
        self.assertEqual(resp.json()['code'], 'wrong_challenge')
        self.assert_no_reveal(attacker)

    def test_counter_regression_blocks_the_key_and_signs_out(self):
        self.assertEqual(self._finish(_assertion_body(self.auth, self._options())).status_code, 200)
        clone = self._client()
        resp = self._finish(_assertion_body(self.auth, self._options(clone), count=1, bump=False), clone)
        self.assertEqual(resp.json()['code'], 'sign_count')
        self.cred.refresh_from_db()
        self.assertTrue(self.cred.clone_warning)
        self.assertFalse(hardware_keys.is_approved_hardware(self.cred))
        # Every session of the user ended, the original one included.
        resp = self.client.post(self.reveal_url)
        self.assertIn(resp.status_code, (302, 401, 403))
        self.assertNotIn(SECRET.encode(), resp.content)

    def test_revoked_key_assertion_refused(self):
        challenge = self._options()
        hardware_keys.revoke(self.cred, by=self.user, reason='left on a train')
        resp = self._finish(_assertion_body(self.auth, challenge))
        self.assertEqual(resp.json()['code'], 'unknown_credential')
        self.assert_no_reveal()

    def test_ordinary_passkey_step_up_does_not_satisfy_the_requirement(self):
        from accounts.tests_passkeys import SoftAuthenticator, _store
        soft = SoftAuthenticator()
        _store(self.user, soft, name='Laptop passkey')
        resp = self.client.post(reverse('accounts:passkey_step_up_options'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._finish(_assertion_body(soft, _challenge(self.client))).status_code, 200)
        resp = self._reveal()
        self.assertEqual((resp.status_code, resp.json()['code']), (403, policy.CODE_HARDWARE_KEY_REQUIRED))

    def test_lost_key_exemption_by_a_second_administrator(self):
        from tech_access.protected import SESSION_KEY
        a1 = User.objects.create_superuser('s3-a1', 's3a1@example.test', 'pw')
        a2 = User.objects.create_superuser('s3-a2', 's3a2@example.test', 'pw')
        hardware_keys.revoke(self.cred, by=a1, reason='reported lost by the user')
        ex = hardware_keys.request_exemption(self.user, by=a1, reason='key lost, replacement ordered', hours=2)
        s = self.client.session
        s[SESSION_KEY] = int(time.time())      # ordinary step-up (password + authenticator)
        s.save()
        self.assert_no_reveal()                 # not yet approved
        hardware_keys.approve_exemption(ex, by=a2)
        resp = self._reveal()
        self.assertEqual(resp.status_code, 200, resp.content)
        hardware_keys.end_exemption(ex, by=a1)
        self.assert_no_reveal()
