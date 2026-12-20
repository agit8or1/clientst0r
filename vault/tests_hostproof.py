"""High-security (client-side encrypted) vault entries — roadmap 151.16 / 151.17 / 151.19.

What is proved here, with the real Django test client and database (SQLite) and
synthetic users, customers and credentials:

* the browser's scheme, reimplemented in this file with ``cryptography`` (the
  same constructions as static/vault/hp/hpcrypto.js: PBKDF2-SHA256 + AES-256-GCM
  key wrap, ECIES with ECDH P-256 + HKDF-SHA256 + AES-256-GCM, AES-256-GCM
  items with bound AAD) produces ciphertext the server accepts; the Node test
  of hpcrypto.js opens a fixture written here (interop, when node is installed);
* protecting an entry clears every server-readable secret field only after the
  browser's verification step; afterwards no database column of any table,
  no audit row and no request answer contains the secret, the passphrase or the
  unlocked private key;
* every server-side path refuses a high-security entry with
  ``client_side_protected``: web reveal (each field), TOTP code and QR, REST
  reveal / OTP, mobile reveal, browser-extension reveal / TOTP / sync,
  exports, server use (breach scans, collectors), the AI boundary readers, the
  model readers themselves, secret edits through the form and moves;
* ciphertext is delivered only through ``disclose()`` (policy, durable audit,
  lockdown) to a holder of a current wrapped key, on the web channel only;
* sharing only to people who may see the entry and whose key fingerprint the
  browser used; removal keeps the record, stops delivery at once and requires a
  re-key; re-keying replaces every wrap;
* recovery: the recovery key's public half only; per-user opt-in; resets need
  an install-wide vault security administrator with a confirmed identity,
  never for themselves, and force a new passphrase; without opt-in nothing can
  be recovered;
* 151.17: protected metadata is blank in clear and not found by search; the
  metadata report counts without values; legacy plaintext TOTP seeds are
  encrypted by the administrator-run command.

Not covered here: the real browser (scripts/ux/hostproof_browser_run.py drives
headless Chromium through these pages against a local demo instance; 151.23)
and MySQL (CI only).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from io import StringIO
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from vault import policy_state
from vault.models import Password, WebExtensionAuthToken
from vault.models_hostproof import (
    ClientSideProtectedError, ProtectedSecret, ProtectedSecretKey, VaultRecoveryKey, VaultUserKeypair,
)
from vault.policy import AccessRequest, decide
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'synthetic-hp-secret-151-16-Zq81'
NOTES = 'synthetic hp notes rack 151'
SECURE_NOTES = 'synthetic hp secure notes 151'
LICENSE = 'SYN-HP-LIC-1516'
TOTP = 'JBSWY3DPEHPK3PXP'
USERNAME = 'synthetic-hp-admin-151'
PASSPHRASE = 'synthetic vault passphrase 151 x'
ITERATIONS = 600_000


# --- the browser's scheme, reimplemented (test helper; hpcrypto.js is the product) ---------

def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _pbkdf2(passphrase, salt, iterations=ITERATIONS):
    return PBKDF2HMAC(hashes.SHA256(), 32, salt, iterations).derive(passphrase.encode())


def _spki(public_key) -> bytes:
    return public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def seal(data: bytes, recipient_spki_b64: str, aad: str) -> str:
    recipient = serialization.load_der_public_key(base64.b64decode(recipient_spki_b64))
    eph = ec.generate_private_key(ec.SECP256R1())
    epk = _spki(eph.public_key())
    shared = eph.exchange(ec.ECDH(), recipient)
    salt = hashlib.sha256(epk + base64.b64decode(recipient_spki_b64)).digest()
    key = HKDF(hashes.SHA256(), 32, salt, ('cs0r-hp-seal-1|' + aad).encode()).derive(shared)
    iv = os.urandom(12)
    ct = AESGCM(key).encrypt(iv, data, aad.encode())
    return json.dumps({'v': 'cs0r-ecies-1', 'epk': b64(epk), 'iv': b64(iv), 'ct': b64(ct)})


def open_sealed(sealed: str, private_key, own_spki_b64: str, aad: str) -> bytes:
    box = json.loads(sealed)
    epk = base64.b64decode(box['epk'])
    shared = private_key.exchange(ec.ECDH(), serialization.load_der_public_key(epk))
    salt = hashlib.sha256(epk + base64.b64decode(own_spki_b64)).digest()
    key = HKDF(hashes.SHA256(), 32, salt, ('cs0r-hp-seal-1|' + aad).encode()).derive(shared)
    return AESGCM(key).decrypt(base64.b64decode(box['iv']), base64.b64decode(box['ct']), aad.encode())


class BrowserKey:
    """What a user's browser holds after unlocking, plus the record it sends."""

    def __init__(self, user, version=1, passphrase=PASSPHRASE):
        self.user = user
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.public_b64 = b64(_spki(self.private.public_key()))
        self.fingerprint = hashlib.sha256(base64.b64decode(self.public_b64)).hexdigest()
        self.version = version
        self.record = {'version': version, 'public_key': self.public_b64, 'fingerprint': self.fingerprint,
                       **self.wrap(passphrase)}

    def pkcs8(self):
        return self.private.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption())

    def wrap(self, passphrase, iterations=ITERATIONS):
        salt, iv = os.urandom(16), os.urandom(12)
        ct = AESGCM(_pbkdf2(passphrase, salt, iterations)).encrypt(
            iv, self.pkcs8(), f'cs0r-hp-kp-1|{self.user.pk}|{self.version}'.encode())
        return {'kdf': 'PBKDF2-SHA256', 'kdf_iterations': iterations, 'kdf_salt': b64(salt),
                'wrapped_private_key': b64(ct), 'wrap_iv': b64(iv)}

    def wrap_item_key(self, ik, record_uuid, version):
        return {'user_id': self.user.pk, 'fingerprint': self.fingerprint,
                'wrapped_key': seal(ik, self.public_b64,
                                    f'cs0r-hp-ik-1|{record_uuid}|{version}|{self.user.pk}|{self.fingerprint}')}

    def open_item_key(self, wrapped, record_uuid, version):
        return open_sealed(wrapped, self.private, self.public_b64,
                           f'cs0r-hp-ik-1|{record_uuid}|{version}|{self.user.pk}|{self.fingerprint}')


def unlock_record(record, user_id, passphrase):
    kek = _pbkdf2(passphrase, base64.b64decode(record['kdf_salt']), record['kdf_iterations'])
    pkcs8 = AESGCM(kek).decrypt(base64.b64decode(record['wrap_iv']), base64.b64decode(record['wrapped_private_key']),
                                f'cs0r-hp-kp-1|{user_id}|{record["version"]}'.encode())
    return serialization.load_der_private_key(pkcs8, None)


def encrypt_item(payload, ik, org_id, record_uuid, version):
    iv = os.urandom(12)
    ct = AESGCM(ik).encrypt(iv, json.dumps(payload).encode(), f'cs0r-hp-item-1|{org_id}|{record_uuid}|{version}'.encode())
    return {'format': 'cs0r-hp-1', 'item_key_version': version, 'ciphertext': b64(ct), 'iv': b64(iv)}


def decrypt_item(item, ik, org_id, record_uuid):
    return json.loads(AESGCM(ik).decrypt(base64.b64decode(item['iv']), base64.b64decode(item['ciphertext']),
                                         f'cs0r-hp-item-1|{org_id}|{record_uuid}|{item["item_key_version"]}'.encode()))


# --- fixtures -------------------------------------------------------------------------------

def _step_up(client):
    s = client.session
    s['tech_access_reauth_at'] = int(timezone.now().timestamp())
    s.save()


def _login(client, user, org):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.pk
    s.save()


def _post_json(client, url, body):
    return client.post(url, data=json.dumps(body), content_type='application/json')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='HP Clinic', slug='hp-151-16-a')
        cls.other = Organization.objects.create(name='HP Other', slug='hp-151-16-b')
        cls.role = RoleTemplate.objects.create(
            name='hp full', vault_view=True, vault_view_password=True, vault_create=True, vault_edit=True, vault_export=True,
            vault_delete=True, vault_extension_use=True, vault_extension_offline_cache=True)
        cls.viewer_role = RoleTemplate.objects.create(name='hp viewer', vault_view=True)
        cls.alice = User.objects.create_user('hp-alice', 'hp-alice@example.test', 'pw-hp-151!')
        cls.bob = User.objects.create_user('hp-bob', 'hp-bob@example.test', 'pw-hp-151!')
        cls.carol = User.objects.create_user('hp-carol', 'hp-carol@example.test', 'pw-hp-151!')  # other customer
        cls.dave = User.objects.create_user('hp-dave', 'hp-dave@example.test', 'pw-hp-151!')  # metadata only
        for u in (cls.alice, cls.bob):
            Membership.objects.create(user=u, organization=cls.org, role=Role.ADMIN, role_template=cls.role)
        Membership.objects.create(user=cls.carol, organization=cls.other, role=Role.ADMIN, role_template=cls.role)
        Membership.objects.create(user=cls.dave, organization=cls.org, role=Role.EDITOR, role_template=cls.viewer_role)
        cls.admin = User.objects.create_superuser('hp-admin', 'hp-admin@example.test', 'pw-hp-admin-151!')
        cls.admin2 = User.objects.create_superuser('hp-admin2', 'hp-admin2@example.test', 'pw-hp-admin-151!')

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.entry = Password(organization=self.org, title='HP Firewall', username=USERNAME,
                              url='https://fw.example.test', notes=NOTES, password_type='otp')
        self.entry.set_password(SECRET)
        self.entry.set_secure_notes(SECURE_NOTES)
        self.entry.set_otp_secret(TOTP)
        self.entry.license_key = LICENSE
        self.entry.save()
        self.keys = {}

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def client_for(self, user, step_up=True):
        c = Client()
        _login(c, user, self.org)
        if step_up:
            _step_up(c)
        return c

    def enrol(self, user, client=None, **extra):
        key = BrowserKey(user)
        c = client or self.client_for(user)
        r = _post_json(c, reverse('vault:hp_enrol'), {**key.record, 'acknowledge_loss': True, **extra})
        self.assertEqual(r.status_code, 200, r.content)
        self.keys[user.pk] = key
        return key

    def protect(self, entry=None, *, by=None, recipients=None, metadata=('notes',)):
        """The browser flow: stage, fetch back, verify, confirm. Returns the item key."""
        entry = entry or self.entry
        by = by or self.alice
        c = self.client_for(by)
        payload = {'password': SECRET, 'secure_notes': SECURE_NOTES, 'license_key': LICENSE, 'totp_seed': TOTP}
        for m in metadata:
            payload[m] = getattr(entry, m)
        ik = os.urandom(32)
        holders = recipients or [by]
        body = {**encrypt_item(payload, ik, entry.organization_id, entry.record_uuid, 1),
                'protected_metadata': list(metadata),
                'wraps': [self.keys[u.pk].wrap_item_key(ik, entry.record_uuid, 1) for u in holders]}
        r = _post_json(c, reverse('vault:hp_protect', args=[entry.pk]), body)
        self.assertEqual(r.status_code, 200, r.content)
        entry.refresh_from_db()
        self.assertEqual(entry.protection, 'server')          # nothing cleared before verification
        self.assertTrue(entry.encrypted_password)
        got = c.post(reverse('vault:hp_fetch', args=[entry.pk])).json()
        back = decrypt_item(got, self.keys[by.pk].open_item_key(got['wrapped_key'], entry.record_uuid, 1),
                            entry.organization_id, entry.record_uuid)
        self.assertEqual(back, payload)
        r = _post_json(c, reverse('vault:hp_confirm', args=[entry.pk]),
                       {'verified': True, 'ciphertext_sha256': hashlib.sha256(got['ciphertext'].encode()).hexdigest()})
        self.assertEqual(r.status_code, 200, r.content)
        entry.refresh_from_db()
        return ik, payload


def _all_text_in_database():
    """Every text-ish value of every table (SQLite), for "never stored" checks."""
    out = []
    with connection.cursor() as cur:
        tables = connection.introspection.table_names(cur)
        for table in tables:
            quoted = connection.ops.quote_name(table)
            cur.execute(f'SELECT * FROM {quoted}')  # noqa: S608 -- table names from introspection, quoted; test only
            for row in cur.fetchall():
                for value in row:
                    if isinstance(value, (str, bytes)):
                        out.append(value if isinstance(value, str) else value.decode('latin-1'))
    return '\n'.join(out)


class EnrolTests(_Base):
    def test_enrol_stores_only_the_wrapped_key(self):
        key = self.enrol(self.alice)
        kp = VaultUserKeypair.objects.get(user=self.alice)
        self.assertEqual((kp.status, kp.version, kp.fingerprint), ('active', 1, key.fingerprint))
        self.assertGreaterEqual(kp.kdf_iterations, 600_000)
        # The stored record unlocks only with the passphrase (which the server never received).
        unlocked = unlock_record(self.client_for(self.alice).get(reverse('vault:hostproof_state')).json()['keypair'],
                                 self.alice.pk, PASSPHRASE)
        self.assertEqual(unlocked.private_numbers().private_value, key.private.private_numbers().private_value)
        text = _all_text_in_database()
        self.assertNotIn(PASSPHRASE, text)
        self.assertNotIn(b64(key.pkcs8()), text)
        row = AuditLog.objects.filter(extra_data__operation='vault_hp_enrol').get()
        self.assertEqual(row.extra_data['keypair_version'], 1)

    def test_shape_checks(self):
        c = self.client_for(self.alice)
        key = BrowserKey(self.alice)
        url = reverse('vault:hp_enrol')
        bad = [
            {**key.record, 'acknowledge_loss': True, 'kdf_iterations': 100_000},          # too cheap
            {**key.record, 'acknowledge_loss': True, 'fingerprint': '0' * 64},            # fingerprint mismatch
            {**key.record, 'acknowledge_loss': True, 'public_key': b64(b'x' * 91)},      # not a key
            {**key.record},                                                              # loss not acknowledged
            {**key.record, 'acknowledge_loss': True, 'version': 2},                      # wrong version
        ]
        rsa_like = ec.generate_private_key(ec.SECP384R1())
        bad.append({**key.record, 'acknowledge_loss': True, 'public_key': b64(_spki(rsa_like.public_key())),
                    'fingerprint': hashlib.sha256(_spki(rsa_like.public_key())).hexdigest()})  # wrong curve
        for body in bad:
            r = _post_json(c, url, body)
            self.assertIn(r.status_code, (400, 409), body.keys())
            self.assertNotIn(body['wrapped_private_key'], r.content.decode())
        self.assertFalse(VaultUserKeypair.objects.exists())

    def test_replacing_a_key_needs_step_up_and_keeps_the_old_one(self):
        self.enrol(self.alice)
        c = self.client_for(self.alice, step_up=False)
        key2 = BrowserKey(self.alice, version=2)
        r = _post_json(c, reverse('vault:hp_enrol'), {**key2.record, 'acknowledge_loss': True})
        self.assertEqual((r.status_code, r.json()['code']), (403, 'step_up_required'))
        _step_up(c)
        self.assertEqual(_post_json(c, reverse('vault:hp_enrol'), {**key2.record, 'acknowledge_loss': True})
                         .status_code, 200)
        self.assertEqual(list(VaultUserKeypair.objects.filter(user=self.alice).order_by('version')
                              .values_list('status', flat=True)), ['superseded', 'active'])

    def test_passphrase_change_keeps_the_key_pair(self):
        key = self.enrol(self.alice)
        c = self.client_for(self.alice)
        r = _post_json(c, reverse('vault:hp_rewrap'), {'version': 1, **key.wrap('a new passphrase 151 xyz')})
        self.assertEqual(r.status_code, 200)
        record = c.get(reverse('vault:hostproof_state')).json()['keypair']
        unlock_record(record, self.alice.pk, 'a new passphrase 151 xyz')
        with self.assertRaises(Exception):
            unlock_record(record, self.alice.pk, PASSPHRASE)

    def test_bearer_and_anonymous_requests_are_refused(self):
        self.assertIn(Client().post(reverse('vault:hp_enrol')).status_code, (302, 401, 403))
        secret, _ = WebExtensionAuthToken.issue(user=self.alice, organization=self.org)
        r = Client().get(reverse('vault:hostproof_state'), HTTP_AUTHORIZATION=f'Bearer {secret}')
        self.assertIn(r.status_code, (302, 401, 403))


class ProtectTests(_Base):
    def setUp(self):
        super().setUp()
        self.enrol(self.alice)

    def test_protection_clears_every_server_readable_copy(self):
        self.protect(metadata=('notes', 'username'))
        e = Password._base_manager.get(pk=self.entry.pk)
        self.assertEqual(e.protection, 'host_proof')
        self.assertEqual((e.encrypted_password, e.encrypted_notes, e.otp_secret, e.notes, e.username),
                         ('', '', '', '', ''))
        self.assertFalse(Password._base_manager.filter(pk=e.pk).exclude(license_key='').exists())
        self.assertEqual(e.url, 'https://fw.example.test')   # not chosen: stays in clear
        text = _all_text_in_database()
        for value in (SECRET, SECURE_NOTES, LICENSE, TOTP, NOTES, USERNAME, PASSPHRASE):
            self.assertNotIn(value, text, value)
        secret = ProtectedSecret.objects.get(password=e)
        self.assertEqual((secret.status, secret.item_key_version), ('active', 1))
        ops = set(AuditLog.objects.filter(object_id=e.pk).values_list('extra_data__operation', flat=True))
        self.assertTrue({'vault_hp_protect_staged', 'vault_hp_protect', 'credential_disclosure'} <= ops)

    def test_confirm_needs_the_verified_ciphertext(self):
        c = self.client_for(self.alice)
        ik = os.urandom(32)
        body = {**encrypt_item({'password': SECRET}, ik, self.org.pk, self.entry.record_uuid, 1),
                'wraps': [self.keys[self.alice.pk].wrap_item_key(ik, self.entry.record_uuid, 1)]}
        self.assertEqual(_post_json(c, reverse('vault:hp_protect', args=[self.entry.pk]), body).status_code, 200)
        url = reverse('vault:hp_confirm', args=[self.entry.pk])
        self.assertEqual(_post_json(c, url, {'verified': False}).status_code, 400)
        self.assertEqual(_post_json(c, url, {'verified': True, 'ciphertext_sha256': '0' * 64}).status_code, 409)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.protection, 'server')
        self.assertEqual(self.entry.get_password(), SECRET)

    def test_wraps_must_include_the_writer_and_only_allowed_people(self):
        c = self.client_for(self.alice)
        self.enrol(self.carol)
        ik = os.urandom(32)
        item = encrypt_item({'password': SECRET}, ik, self.org.pk, self.entry.record_uuid, 1)
        url = reverse('vault:hp_protect', args=[self.entry.pk])
        carol_wrap = self.keys[self.carol.pk].wrap_item_key(ik, self.entry.record_uuid, 1)
        alice_wrap = self.keys[self.alice.pk].wrap_item_key(ik, self.entry.record_uuid, 1)
        r = _post_json(c, url, {**item, 'wraps': [carol_wrap]})
        self.assertEqual(r.json()['code'], 'recipient_not_allowed')
        r = _post_json(c, url, {**item, 'wraps': [alice_wrap, carol_wrap]})
        self.assertEqual(r.json()['code'], 'recipient_not_allowed')    # carol is in another customer
        r = _post_json(c, url, {**item, 'wraps': [{**alice_wrap, 'fingerprint': 'f' * 64}]})
        self.assertEqual(r.json()['code'], 'recipient_key_changed')
        self.assertFalse(ProtectedSecret.objects.exists())

    def test_viewer_without_edit_cannot_protect(self):
        self.enrol(self.dave)
        c = self.client_for(self.dave)
        ik = os.urandom(32)
        body = {**encrypt_item({'password': 'x'}, ik, self.org.pk, self.entry.record_uuid, 1),
                'wraps': [self.keys[self.dave.pk].wrap_item_key(ik, self.entry.record_uuid, 1)]}
        self.assertEqual(_post_json(c, reverse('vault:hp_protect', args=[self.entry.pk]), body).status_code, 403)

    def test_create_new_entry_encrypted_from_the_start(self):
        c = self.client_for(self.alice)
        rid = str(uuid.uuid4())
        ik = os.urandom(32)
        body = {'record_uuid': rid, 'title': 'HP new switch', 'password_type': 'network_device',
                'url': 'https://sw.example.test', 'protected_metadata': ['username', 'notes'],
                'wraps': [self.keys[self.alice.pk].wrap_item_key(ik, rid, 1)],
                **encrypt_item({'password': SECRET, 'username': USERNAME, 'notes': NOTES}, ik, self.org.pk, rid, 1)}
        r = _post_json(c, reverse('vault:hp_create'), body)
        self.assertEqual(r.status_code, 200, r.content)
        e = Password.objects.get(pk=r.json()['id'])
        self.assertEqual((e.protection, str(e.record_uuid), e.username, e.notes, e.encrypted_password),
                         ('host_proof', rid, '', '', ''))
        # Protected metadata must not also be sent in clear.
        body2 = {**body, 'record_uuid': str(uuid.uuid4()), 'username': USERNAME}
        self.assertEqual(_post_json(c, reverse('vault:hp_create'), body2).status_code, 400)
        self.assertNotIn(SECRET, _all_text_in_database())


class ServerPathsRefusedTests(_Base):
    """A high-security entry is never readable through a server-side path."""

    def setUp(self):
        super().setUp()
        self.enrol(self.alice)
        self.protect()

    def assertRefused(self, resp, status=403):
        self.assertEqual(resp.status_code, status, resp.content[:300])
        body = resp.content.decode()
        for value in (SECRET, SECURE_NOTES, LICENSE, TOTP):
            self.assertNotIn(value, body)
        return resp

    def test_policy_refuses_every_server_action_on_every_channel(self):
        rf_request = self.client_for(self.alice).get('/').wsgi_request
        for channel in ('web', 'api', 'mobile', 'extension', 'export', 'portal'):
            for action in ('reveal_password', 'reveal_license_key', 'reveal_secure_notes', 'totp_code',
                           'totp_seed', 'edit_secret', 'export', 'bulk_sync'):
                d = decide(AccessRequest(user=self.alice, request=rf_request, channel=channel, action=action,
                                         credential=self.entry))
                self.assertFalse(d.allowed, (channel, action))
                if channel != 'portal':
                    self.assertEqual(d.code, 'client_side_protected', (channel, action))
        d = decide(AccessRequest(user=None, request=None, channel='system', action='server_use',
                                 credential=self.entry, purpose='automated'))
        self.assertEqual(d.code, 'client_side_protected')
        d = decide(AccessRequest(user=self.alice, request=rf_request, channel='web', action='move',
                                 credential=self.entry, target_organization_id=self.org.pk))
        self.assertEqual(d.code, 'client_side_protected')
        # Ciphertext is for the web app only.
        for channel in ('api', 'mobile', 'extension'):
            d = decide(AccessRequest(user=self.alice, request=rf_request, channel=channel, action='hp_fetch',
                                     credential=self.entry))
            self.assertEqual(d.code, 'channel_not_allowed')

    def test_model_readers_refuse(self):
        e = Password.objects.get(pk=self.entry.pk)
        for reader in (e.get_password, e.get_secure_notes, e.get_license_key, e.get_otp_secret):
            with self.assertRaises(ClientSideProtectedError):
                reader()

    def test_web_reveal_totp_and_qr(self):
        c = self.client_for(self.alice)
        for field in ('password', 'license_key', 'secure_notes', 'totp_seed'):
            r = self.assertRefused(c.post(reverse('vault:password_reveal', args=[self.entry.pk]) + f'?field={field}'))
            self.assertEqual(r.json()['code'], 'client_side_protected')
        self.assertRefused(c.get(reverse('vault:generate_otp', args=[self.entry.pk])), status=r.status_code)
        self.assertRefused(c.get(reverse('vault:password_qrcode', args=[self.entry.pk])))

    def test_rest_api(self):
        from api.models import APIKey
        _obj, plain = APIKey.create_key(self.org, self.alice, 'hp', role=Role.OWNER,
                                        resource_scopes={'vault': 'write'})
        bearer = Client(HTTP_AUTHORIZATION=f'Bearer {plain}')
        session = self.client_for(self.alice)
        for c in (bearer, session):
            r = c.get(f'/api/passwords/{self.entry.pk}/?reveal=true')
            self.assertNotEqual(r.status_code, 200, r.content[:200])
            self.assertRefused(r, status=r.status_code)
            r = c.post(f'/api/passwords/{self.entry.pk}/reveal/')
            self.assertRefused(r, status=r.status_code)
            self.assertNotEqual(r.status_code, 200)
            r = c.get(f'/api/passwords/{self.entry.pk}/otp/')
            self.assertRefused(r, status=r.status_code)
            self.assertNotEqual(r.status_code, 200)

    @override_settings(REQUIRE_2FA=False)
    def test_mobile(self):
        from api_mobile.tests import _auth_post, _clear_throttle_cache, _post
        _clear_throttle_cache()
        c = Client()
        token = _post(c, '/api/mobile/v1/auth/login/', {'username': 'hp-alice', 'password': 'pw-hp-151!'}).json()['token']
        r = _auth_post(c, f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', token)
        self.assertRefused(r, status=r.status_code)
        self.assertNotEqual(r.status_code, 200)

    def test_browser_extension(self):
        secret, _ = WebExtensionAuthToken.issue(user=self.alice, organization=self.org)
        auth = {'HTTP_AUTHORIZATION': f'Bearer {secret}'}
        r = Client().post(f'/vault/api/extension/{self.entry.pk}/reveal/', **auth)
        self.assertRefused(r, status=r.status_code)
        self.assertNotEqual(r.status_code, 200)
        r = Client().get(f'/vault/api/extension/{self.entry.pk}/totp/', **auth)
        self.assertRefused(r, status=r.status_code)
        self.assertNotEqual(r.status_code, 200)
        r = Client().get('/vault/api/extension/sync/', **auth)
        self.assertNotIn(SECRET, r.content.decode())

    def test_export_and_server_use(self):
        from vault.server_use import ServerUse
        use = ServerUse('t', description='test job')
        self.assertEqual(use.screen([self.entry]), [])
        from core.settings_views import _exportable_passwords
        req = self.client_for(self.alice).get('/').wsgi_request
        allowed, refused = _exportable_passwords(req, [self.entry])
        self.assertEqual(allowed, [])
        self.assertEqual(refused, {'client_side_protected': [self.entry.pk]})
        out = StringIO()
        with mock.patch('vault.breach_checker.PasswordBreachChecker.check_password', return_value=(False, 0)) as chk:
            call_command('check_password_breaches', '--force', stdout=out)
        chk.assert_not_called()

    def test_ai_prompts_cannot_carry_or_decrypt_it(self):
        from vault import ai_boundary
        e = Password.objects.get(pk=self.entry.pk)
        with ai_boundary.no_vault_decrypt('test'):
            with self.assertRaises(Exception):
                e.get_password()
        with self.assertRaises(ai_boundary.VaultBoundaryViolation):
            ai_boundary.check_outbound(e, where='test')

    def test_secret_edit_through_the_form_is_refused(self):
        c = self.client_for(self.alice)
        r = c.post(reverse('vault:password_edit', args=[self.entry.pk]),
                   {'title': 'HP Firewall', 'password_type': 'otp', 'plaintext_password': 'new-server-readable-151'})
        self.assertIn(r.status_code, (403,))
        self.assertNotIn('new-server-readable-151', _all_text_in_database())

    def test_fetch_is_audited_and_web_only(self):
        c = self.client_for(self.alice)
        before = AuditLog.objects.filter(extra_data__operation='credential_disclosure').count()
        r = c.post(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('no-store', r['Cache-Control'])
        self.assertEqual(AuditLog.objects.filter(extra_data__operation='credential_disclosure').count(), before + 1)
        # Audit down: nothing delivered.
        with mock.patch('audit.guard._write', side_effect=RuntimeError('audit down')):
            r = c.post(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertEqual(r.status_code, 503)
        self.assertNotIn('ciphertext', r.json())

    def test_lockdown_stops_fetch(self):
        from vault.models_security import VaultLockdown
        VaultLockdown.objects.create(scope='customer', organization=self.org)
        policy_state.clear_snapshot_cache()
        r = self.client_for(self.alice).post(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertEqual(r.status_code, 423)
        self.assertNotIn('ciphertext', r.json())

    def test_list_badge_and_search_do_not_expose_protected_metadata(self):
        c = self.client_for(self.alice)
        r = c.get(reverse('vault:password_list_datatables'), {'draw': 1, 'start': 0, 'length': 25,
                                                               'search[value]': NOTES[:12]})
        self.assertEqual(r.json()['recordsFiltered'], 0)
        r = c.get(reverse('vault:password_list_datatables'), {'draw': 1, 'start': 0, 'length': 25,
                                                               'search[value]': 'HP Firewall'})
        self.assertIn('High-security', r.content.decode())


class SharingTests(_Base):
    def setUp(self):
        super().setUp()
        self.enrol(self.alice)
        self.enrol(self.bob)
        self.ik, self.payload = self.protect()

    def share_bob(self):
        w = self.keys[self.bob.pk].wrap_item_key(self.ik, self.entry.record_uuid, 1)
        return _post_json(self.client_for(self.alice), reverse('vault:hp_share', args=[self.entry.pk]), {'wrap': w})

    def test_share_then_recipient_decrypts(self):
        r = self.client_for(self.bob).post(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertEqual((r.status_code, r.json()['code']), (403, 'no_wrapped_key'))
        self.assertEqual(self.share_bob().status_code, 200)
        got = self.client_for(self.bob).post(reverse('vault:hp_fetch', args=[self.entry.pk])).json()
        ik = self.keys[self.bob.pk].open_item_key(got['wrapped_key'], self.entry.record_uuid, 1)
        self.assertEqual(decrypt_item(got, ik, self.org.pk, self.entry.record_uuid)['password'], SECRET)
        self.assertEqual(AuditLog.objects.filter(extra_data__operation='vault_hp_share').get()
                         .extra_data['recipient_id'], self.bob.pk)

    def test_share_refused_for_people_outside_the_customer_and_for_non_holders(self):
        self.enrol(self.carol)
        w = self.keys[self.carol.pk].wrap_item_key(self.ik, self.entry.record_uuid, 1)
        r = _post_json(self.client_for(self.alice), reverse('vault:hp_share', args=[self.entry.pk]), {'wrap': w})
        self.assertEqual(r.json()['code'], 'recipient_not_allowed')
        # Bob holds no key yet, so he cannot share it on.
        w = self.keys[self.bob.pk].wrap_item_key(self.ik, self.entry.record_uuid, 1)
        r = _post_json(self.client_for(self.bob), reverse('vault:hp_share', args=[self.entry.pk]), {'wrap': w})
        self.assertEqual(r.json()['code'], 'no_wrapped_key')

    def test_unshare_revokes_at_once_and_rekey_replaces_every_wrap(self):
        self.share_bob()
        c = self.client_for(self.alice)
        r = _post_json(c, reverse('vault:hp_unshare', args=[self.entry.pk]), {'user_id': self.bob.pk})
        self.assertEqual(r.status_code, 200)
        row = ProtectedSecretKey.objects.get(recipient=self.bob)
        self.assertIsNotNone(row.revoked_at)
        self.assertEqual((row.wrapped_key, row.revoked_by_id), ('', self.alice.pk))   # record kept
        secret = ProtectedSecret.objects.get(password=self.entry)
        self.assertTrue(secret.rekey_required and secret.rotate_at_source)
        r = self.client_for(self.bob).post(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertEqual(r.json()['code'], 'no_wrapped_key')
        # Sharing again needs a re-key first; the last holder cannot be removed.
        self.assertEqual(self.share_bob().json()['code'], 'rekey_required')
        r = _post_json(c, reverse('vault:hp_unshare', args=[self.entry.pk]), {'user_id': self.alice.pk})
        self.assertEqual(r.json()['code'], 'last_holder')
        # Re-key: version 2, new item key, wrapped to Alice only.
        ik2 = os.urandom(32)
        body = {**encrypt_item(self.payload, ik2, self.org.pk, self.entry.record_uuid, 2), 'rekey': True,
                'protected_metadata': ['notes'],
                'wraps': [self.keys[self.alice.pk].wrap_item_key(ik2, self.entry.record_uuid, 2)]}
        r = _post_json(c, reverse('vault:hp_write', args=[self.entry.pk]), body)
        self.assertEqual(r.status_code, 200, r.content)
        secret.refresh_from_db()
        self.assertEqual((secret.item_key_version, secret.rekey_required), (2, False))
        self.assertFalse(ProtectedSecretKey.objects.filter(item_key_version=1).exclude(wrapped_key='').exists())
        got = c.post(reverse('vault:hp_fetch', args=[self.entry.pk])).json()
        ik = self.keys[self.alice.pk].open_item_key(got['wrapped_key'], self.entry.record_uuid, 2)
        self.assertEqual(decrypt_item(got, ik, self.org.pk, self.entry.record_uuid), self.payload)
        # Bob's old item key does not open version 2.
        with self.assertRaises(Exception):
            decrypt_item(got, self.ik, self.org.pk, self.entry.record_uuid)

    def test_recipient_who_loses_customer_access_is_refused(self):
        self.share_bob()
        Membership.objects.filter(user=self.bob).update(is_active=False)
        r = self.client_for(self.bob).post(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertIn(r.status_code, (403, 404))
        self.assertNotIn('ciphertext', r.content.decode())


class RecoveryTests(_Base):
    def make_recovery_key(self, client=None):
        priv = ec.generate_private_key(ec.SECP256R1())
        pub = b64(_spki(priv.public_key()))
        fp = hashlib.sha256(base64.b64decode(pub)).hexdigest()
        c = client or self.client_for(self.admin)
        r = _post_json(c, reverse('vault:hp_recovery_key_create'),
                       {'version': 1, 'public_key': pub, 'fingerprint': fp, 'stored_offline': True})
        return r, priv, pub, fp

    def test_only_a_confirmed_security_admin_creates_it(self):
        r, *_ = self.make_recovery_key(self.client_for(self.alice))
        self.assertEqual(r.status_code, 403)
        r, *_ = self.make_recovery_key(self.client_for(self.admin, step_up=False))
        self.assertEqual(r.json()['code'], 'step_up_required')
        r, priv, pub, fp = self.make_recovery_key()
        self.assertEqual(r.status_code, 200)
        key = VaultRecoveryKey.objects.get()
        self.assertEqual((key.public_key, key.fingerprint, key.status), (pub, fp, 'active'))
        pkcs8 = priv.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption())
        self.assertNotIn(b64(pkcs8), _all_text_in_database())

    def test_opted_in_user_is_recovered_and_must_choose_a_new_passphrase(self):
        _r, rec_priv, rec_pub, rec_fp = self.make_recovery_key()
        key = BrowserKey(self.alice)
        recovery_wrap = seal(key.pkcs8(), rec_pub, f'cs0r-hp-rec-1|{self.alice.pk}|1|{rec_fp}')
        c = self.client_for(self.alice)
        r = _post_json(c, reverse('vault:hp_enrol'), {**key.record, 'recovery_wrapped_private_key': recovery_wrap,
                                                     'recovery_key_fingerprint': rec_fp})
        self.assertEqual(r.status_code, 200, r.content)
        self.keys[self.alice.pk] = key
        ik, payload = self.protect()
        # Alice forgets her passphrase. A second administrator, holding the recovery file, resets it.
        admin = self.client_for(self.admin)
        url = reverse('vault:hp_recovery_user', args=[self.alice.pk])
        got = admin.get(url).json()
        pkcs8 = open_sealed(got['recovery_wrapped_private_key'], rec_priv, rec_pub,
                            f'cs0r-hp-rec-1|{self.alice.pk}|{got["version"]}|{got["recovery_key"]["fingerprint"]}')
        recovered = BrowserKey(self.alice)
        recovered.private = serialization.load_der_private_key(pkcs8, None)
        one_time = 'ABCDE-FGHJK-LMNPQ-RSTUV-WXYZ2'
        r = _post_json(admin, url, {'version': 1, **recovered.wrap(one_time)})
        self.assertEqual(r.status_code, 200, r.content)
        kp = VaultUserKeypair.objects.get(user=self.alice)
        self.assertTrue(kp.must_change_passphrase)
        self.assertEqual(kp.recovered_by_id, self.admin.pk)
        record = c.get(reverse('vault:hostproof_state')).json()['keypair']
        self.assertTrue(record['must_change_passphrase'])
        unlocked = unlock_record(record, self.alice.pk, one_time)
        got = c.post(reverse('vault:hp_fetch', args=[self.entry.pk])).json()
        item_key = open_sealed(got['wrapped_key'], unlocked, key.public_b64,
                               f'cs0r-hp-ik-1|{self.entry.record_uuid}|1|{self.alice.pk}|{key.fingerprint}')
        self.assertEqual(decrypt_item(got, item_key, self.org.pk, self.entry.record_uuid), payload)
        # Choosing a new passphrase clears the flag.
        _post_json(c, reverse('vault:hp_rewrap'), {'version': 1, **recovered.wrap('my brand new passphrase 151')})
        kp.refresh_from_db()
        self.assertFalse(kp.must_change_passphrase)
        ops = list(AuditLog.objects.filter(extra_data__operation__in=['vault_hp_recovery_read',
                                                                       'vault_hp_recovery_reset'])
                   .values_list('extra_data__operation', flat=True))
        self.assertEqual(sorted(ops), ['vault_hp_recovery_read', 'vault_hp_recovery_reset'])
        self.assertNotIn(one_time, _all_text_in_database())

    def test_no_opt_in_means_no_recovery_and_no_self_recovery(self):
        self.make_recovery_key()
        self.enrol(self.alice)
        admin = self.client_for(self.admin)
        r = admin.get(reverse('vault:hp_recovery_user', args=[self.alice.pk]))
        self.assertEqual(r.json()['code'], 'no_recovery_wrap')
        r = _post_json(admin, reverse('vault:hp_recovery_user', args=[self.admin.pk]), {'version': 1})
        self.assertEqual(r.json()['code'], 'self_recovery')
        r = self.client_for(self.bob).get(reverse('vault:hp_recovery_user', args=[self.alice.pk]))
        self.assertEqual(r.status_code, 403)


class PagesTests(_Base):
    def test_pages_render_with_the_tighter_csp_and_sri(self):
        from vault.templatetags.vault_hostproof import integrity_for
        self.enrol(self.alice)
        c = self.client_for(self.alice)
        for url in (reverse('vault:hp_keys'), reverse('vault:hp_entry', args=[self.entry.pk]),
                    reverse('vault:hp_new')):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            csp = r.get('Content-Security-Policy', '')
            if getattr(django_settings, 'CSP_ENABLED', True):
                self.assertIn("connect-src 'self'", csp)
                self.assertIn("frame-ancestors 'none'", csp)
                self.assertIn("object-src 'none'", csp)
                self.assertNotIn('unsafe-eval', csp)
            self.assertIn('no-store', r['Cache-Control'])
            html = r.content.decode()
            for path in ('vault/hp/hpcrypto.js', 'vault/hp/hpui.js'):
                self.assertIn(f'integrity="{integrity_for(path)}"', html)
            self.assertIn('does not protect against', html)
        self.assertEqual(self.client_for(self.alice).get(reverse('vault:hp_recovery')).status_code, 403)
        self.assertEqual(self.client_for(self.admin).get(reverse('vault:hp_recovery')).status_code, 200)

    def test_integrity_matches_the_file(self):
        from vault.templatetags.vault_hostproof import integrity_for
        path = os.path.join(django_settings.BASE_DIR, 'static', 'vault', 'hp', 'hpcrypto.js')
        with open(path, 'rb') as fh:
            expected = 'sha384-' + base64.b64encode(hashlib.sha384(fh.read()).digest()).decode()
        self.assertEqual(integrity_for('vault/hp/hpcrypto.js'), expected)


class MetadataReportTests(_Base):
    def test_report_counts_without_values(self):
        Password.objects.create(organization=self.org, title='Legacy TOTP', encrypted_password='',
                                otp_secret='otpauth://totp/x?secret=' + TOTP)
        out = StringIO()
        call_command('vault_crypto_report', '--json', stdout=out)
        report = json.loads(out.getvalue())
        self.assertEqual(report['plaintext_totp'], 1)
        self.assertGreaterEqual(report['clear']['notes'], 1)
        self.assertNotIn(TOTP, out.getvalue())
        self.assertNotIn(NOTES, out.getvalue())

    def test_fix_plaintext_totp_is_dry_run_by_default_then_encrypts(self):
        legacy = Password.objects.create(organization=self.org, title='Legacy TOTP', encrypted_password='',
                                         otp_secret='otpauth://totp/x?secret=' + TOTP)
        out = StringIO()
        call_command('vault_fix_plaintext_totp', stdout=out)
        legacy.refresh_from_db()
        self.assertTrue(legacy.otp_secret.startswith('otpauth://'))
        call_command('vault_fix_plaintext_totp', '--apply', stdout=out)
        legacy.refresh_from_db()
        self.assertFalse(legacy.otp_secret.startswith('otpauth://'))
        self.assertEqual(legacy.get_otp_secret(), 'otpauth://totp/x?secret=' + TOTP)
        self.assertNotIn(TOTP, out.getvalue())
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_totp_encrypted').exists())


NODE = shutil.which('node')


class NodeCryptoTests(TestCase):
    """Runs the Node test of hpcrypto.js (node:test + WebCrypto, no packages, no
    network) including an interop fixture written by the Python scheme above."""

    def test_node_suite_and_python_interop(self):
        if not NODE:
            self.skipTest('node is not installed here; CI runs vault/tests_js in vault-hp-js.yml')
        user = User(pk=4242, username='interop')
        key = BrowserKey(user)
        rid, org_id = str(uuid.uuid4()), 77
        ik = os.urandom(32)
        payload = {'password': SECRET, 'notes': NOTES}
        fixture = {'user_id': user.pk, 'passphrase': PASSPHRASE, 'keypair': key.record, 'record_uuid': rid,
                   'org_id': org_id, 'item': encrypt_item(payload, ik, org_id, rid, 1),
                   'wrapped_key': key.wrap_item_key(ik, rid, 1)['wrapped_key'], 'payload': payload}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'fixture.json')
            with open(path, 'w') as fh:
                json.dump(fixture, fh)
            proc = subprocess.run(  # noqa: S603 -- fixed argv, test only
                [NODE, '--test', os.path.join(django_settings.BASE_DIR, 'vault', 'tests_js', 'hpcrypto.test.js')],
                capture_output=True, text=True, timeout=300, env={**os.environ, 'HP_INTEROP_FIXTURE': path})
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-2000:])
        self.assertIn('# fail 0', proc.stdout)
        self.assertNotIn('# skipped 1', proc.stdout)   # the interop test really ran
