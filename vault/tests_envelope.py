"""Envelope encryption v3, record UUIDs and mixed-version reads (roadmap 151.6, WP-05a).

Real AES-GCM/HKDF from ``cryptography``, a real root key file in a private temp
directory, real vault models on the test database. Nothing under test is mocked.
"""
import base64
import io
import logging
import shutil
import tempfile
import uuid
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings

from audit.models import AuditLog
from core.models import Organization
from vault import encryption as v1
from vault import keystore as ks
from vault.crypto import (CRYPTO_VERSION_ENVELOPE, V3_PREFIX, EncryptionDowngradeError, EncryptionError,
                          EnvelopeIntegrityError, EnvelopeKeyMissing, EnvelopeWritesRefused, is_v3)
from vault.crypto import envelope, keys
from vault.encryption_v2 import (decrypt_v2, encrypt_password, encrypt_totp_secret, encrypt_v2,
                                 KEY_CONTEXT_PASSWORD)
from vault.models import Password, PersonalVault
from vault.models_envelope import RecordIdentityError, VaultCustomerKey, VaultDataKey
from vault.models_keystore import VaultCryptoState, VaultRecoveryVerification

PW = 'Correct-horse-battery-staple-7731!'
NOTES = 'Recovery codes 4471-9930 8812-0043'
TOTP = 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
LICENSE = 'LIC-77QX-ABCD-9921-ZZPQ'
PERSONAL = 'personal snippet: wifi=Blue-Heron-55'
SECRETS = (PW, NOTES, TOTP, LICENSE, PERSONAL)


class _CaptureLogs(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.messages = []

    def emit(self, record):
        try:
            self.messages.append(record.getMessage())
        except Exception:
            self.messages.append(str(record.msg))


class FormatTests(SimpleTestCase):
    """The v3 value format on its own (no database)."""

    def setUp(self):
        import os
        self.dek = os.urandom(32)
        self.rid = uuid.uuid4()

    def test_round_trip_per_purpose(self):
        for purpose in ('password', 'license_key', 'secure_notes', 'totp_seed', 'notes', 'username',
                        'conn_ssh_host', 'custom:recovery', 'history', 'personal_content'):
            value = envelope.seal_value(self.dek, 1, '12', self.rid, purpose, 'sécret ✓ ' + purpose)
            self.assertTrue(value.startswith(V3_PREFIX))
            v, nonce, ct = envelope.decode(value)
            self.assertEqual(envelope.open_value(self.dek, v, nonce, ct, '12', self.rid, purpose),
                             'sécret ✓ ' + purpose)

    def test_unknown_purpose_refused(self):
        with self.assertRaises(EnvelopeIntegrityError):
            envelope.seal_value(self.dek, 1, '12', self.rid, 'pass|word', 'x')

    def test_tag_and_header_tamper_rejected(self):
        value = envelope.seal_value(self.dek, 1, '12', self.rid, 'password', PW)
        body = value[len(V3_PREFIX):]
        blob = bytearray(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
        for idx in (len(blob) - 1, 20, 6):   # tag, ciphertext, nonce
            b = bytearray(blob)
            b[idx] ^= 0x01
            tampered = envelope.encode(int.from_bytes(b[1:5], 'big'), bytes(b[5:17]), bytes(b[17:]))
            v, n, c = envelope.decode(tampered)
            with self.assertRaises(EnvelopeIntegrityError):
                envelope.open_value(self.dek, v, n, c, '12', self.rid, 'password')
        # a changed DEK version in the header changes the AAD
        v, n, c = envelope.decode(value)
        with self.assertRaises(EnvelopeIntegrityError):
            envelope.open_value(self.dek, 2, n, c, '12', self.rid, 'password')

    def test_binding_to_customer_record_and_field(self):
        value = envelope.seal_value(self.dek, 1, '12', self.rid, 'password', PW)
        v, n, c = envelope.decode(value)
        for label, rid, purpose in (('13', self.rid, 'password'), ('u12', self.rid, 'password'),
                                    ('12', uuid.uuid4(), 'password'), ('12', self.rid, 'license_key')):
            with self.assertRaises(EnvelopeIntegrityError):
                envelope.open_value(self.dek, v, n, c, label, rid, purpose)

    def test_malformed_values_rejected(self):
        for bad in ('cs0r3$', 'cs0r3$!!!!', 'cs0r3$' + 'A' * 10, V3_PREFIX + base64.urlsafe_b64encode(
                b'\x02' + b'\x00\x00\x00\x01' + b'n' * 12 + b't' * 16).decode().rstrip('='),
                V3_PREFIX + base64.urlsafe_b64encode(b'\x03' + b'\x00' * 4 + b'n' * 12 + b't' * 16).decode()):
            with self.assertRaises(EnvelopeIntegrityError):
                envelope.decode(bad)

    def test_prefix_never_matches_legacy_formats(self):
        for legacy in ('AhIjRFVmd4iZqrvM3e7/ABEiM0RVZneImaq7zN3u/w==', 'enc2$AhIjRFVm', 'gAAAAABl',
                       'otpauth://totp/x?secret=ABC', ''):
            self.assertFalse(is_v3(legacy))

    def test_nonces_unique_over_10000_encryptions(self):
        nonces = set()
        for i in range(10000):
            _, nonce, _ = envelope.decode(envelope.seal_value(self.dek, 1, '1', self.rid, 'password', 'x'))
            nonces.add(nonce)
        self.assertEqual(len(nonces), 10000)


class _RootKeyMixin:
    """Private temp directory with a real root key file; envelope writes on."""
    writes_on = True

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix='cs0r-envelope-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.keypath = self.tmp / 'vault' / 'root.key'
        o = override_settings(VAULT_ROOT_KEY_FILE=str(self.keypath), VAULT_ROOT_KEY_CONTAINER=False)
        o.enable()
        self.addCleanup(o.disable)
        ks.clear_cache()
        keys.clear_caches()
        self.addCleanup(ks.clear_cache)
        self.addCleanup(keys.clear_caches)
        self.keyfile = ks.new_key_file()
        ks.write_new_file(self.keypath, self.keyfile)
        ks.record_refs(ks.load(), created_by='test')
        state = VaultCryptoState.load()
        state.envelope_writes = self.writes_on
        state.save()
        self.org = Organization.objects.create(name='Env Org A', slug=f'env-a-{uuid.uuid4().hex[:8]}')
        self.org2 = Organization.objects.create(name='Env Org B', slug=f'env-b-{uuid.uuid4().hex[:8]}')
        self.user = User.objects.create_user(f'env-{uuid.uuid4().hex[:8]}', password='x' * 20)

    def new_entry(self, org=None, title='Entry', **secrets):
        p = Password(organization=org or self.org, title=title, password_type='software_license')
        p.set_password(secrets.get('password', PW))
        p.set_secure_notes(secrets.get('notes', NOTES))
        p.set_otp_secret(secrets.get('totp', TOTP))
        p.license_key = secrets.get('license', LICENSE)
        p.save()
        return p

    def fresh(self, obj):
        keys.clear_caches()
        return type(obj)._base_manager.get(pk=obj.pk)

    def raw(self, table, column, pk):
        with connection.cursor() as cur:
            cur.execute(f'SELECT {column} FROM {table} WHERE id = %s', [pk])
            return cur.fetchone()[0]

    def key_secret_forms(self):
        out = []
        for e in self.keyfile.keys + self.keyfile.audit_keys:
            raw = e['key']
            out += [base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode().rstrip('='), raw.hex()]
        return out


class EnvelopeRecordTests(_RootKeyMixin, TestCase):

    def test_new_record_is_v3_and_round_trips_every_field(self):
        p = self.new_entry()
        self.assertEqual(p.crypto_version, CRYPTO_VERSION_ENVELOPE)
        for col in ('encrypted_password', 'encrypted_notes', 'otp_secret'):
            self.assertTrue(self.raw('passwords', col, p.pk).startswith(V3_PREFIX), col)
        q = self.fresh(p)
        self.assertEqual(q.crypto_version, 3)
        self.assertEqual(q.get_password(), PW)
        self.assertEqual(q.get_secure_notes(), NOTES)
        self.assertEqual(q.get_otp_secret(), TOTP)
        self.assertEqual(q.get_license_key(), LICENSE)
        self.assertTrue(is_v3(q.license_key))   # attribute holds the v3 value, not the clear text
        self.assertTrue(self.raw('passwords', 'license_key', p.pk).startswith('enc2$'))
        self.assertIsNotNone(q.generate_otp().get('code'))
        # one KEK for the customer, one DEK for the record
        self.assertEqual(VaultCustomerKey.objects.filter(organization=self.org).count(), 1)
        self.assertEqual(VaultDataKey.objects.filter(record_uuid=p.record_uuid).count(), 1)

    def test_no_plaintext_or_key_material_in_the_database(self):
        p = self.new_entry()
        pv = PersonalVault(user=self.user, title='mine')
        pv.set_content(PERSONAL)
        pv.save()
        with connection.cursor() as cur:
            dump = []
            for table in ('passwords', 'personal_vault', 'vault_customer_keys', 'vault_data_keys',
                          'vault_root_key_refs', AuditLog._meta.db_table):
                try:
                    cur.execute(f'SELECT * FROM {table}')
                except Exception:
                    continue
                dump += [str(c) for row in cur.fetchall() for c in row]
        blob = '\n'.join(dump)
        for s in SECRETS + tuple(self.key_secret_forms()):
            self.assertNotIn(s, blob)
        self.assertEqual(self.fresh(p).get_password(), PW)

    def test_personal_vault_round_trip_with_per_user_key(self):
        pv = PersonalVault(user=self.user, title='mine')
        pv.set_content(PERSONAL)
        pv.save()
        self.assertEqual(pv.crypto_version, 3)
        self.assertTrue(self.raw('personal_vault', 'encrypted_content', pv.pk).startswith(V3_PREFIX))
        self.assertEqual(self.fresh(pv).get_content(), PERSONAL)
        kek = VaultCustomerKey.objects.get(owner_user=self.user)
        self.assertIsNone(kek.organization_id)

    def test_ciphertext_copied_to_another_record_customer_or_field_is_rejected(self):
        a = self.new_entry(title='A')
        b = self.new_entry(title='B')
        c = self.new_entry(org=self.org2, title='C')
        stolen = a.encrypted_password
        for target in (b, c):
            Password._base_manager.filter(pk=target.pk).update(encrypted_password=stolen)
            with self.assertRaises(EncryptionError):
                self.fresh(target).get_password()
        # same record, other field
        Password._base_manager.filter(pk=a.pk).update(encrypted_notes=stolen)
        with self.assertRaises(EnvelopeIntegrityError):
            self.fresh(a).get_secure_notes()
        self.assertEqual(self.fresh(a).get_password(), PW)

    def test_record_moved_without_reencryption_fails_closed(self):
        p = self.new_entry()
        Password._base_manager.filter(pk=p.pk).update(organization=self.org2)
        with self.assertRaises(EnvelopeIntegrityError):
            self.fresh(p).get_password()
        # changing customer through save() without re-encryption is refused
        q2 = Password._base_manager.get(pk=self.new_entry(title='D').pk)
        q2.organization = self.org2
        with self.assertRaises(EnvelopeIntegrityError):
            q2.save()

    def test_reencrypt_for_organization_moves_v3_and_v2_entries(self):
        p = self.fresh(self.new_entry())
        p.reencrypt_for_organization(self.org2)
        p.save()
        q = self.fresh(p)
        self.assertEqual(q.organization_id, self.org2.pk)
        self.assertEqual((q.get_password(), q.get_secure_notes(), q.get_otp_secret(), q.get_license_key()),
                         (PW, NOTES, TOTP, LICENSE))
        deks = list(VaultDataKey.objects.filter(record_uuid=p.record_uuid).order_by('version'))
        self.assertEqual([d.status for d in deks], ['decrypt_only', 'active'])
        self.assertEqual(deks[-1].customer_key.organization_id, self.org2.pk)
        # legacy record: re-sealed with the target customer's AAD
        state = VaultCryptoState.load()
        state.envelope_writes = False
        state.save()
        legacy = Password(organization=self.org, title='legacy')
        legacy.set_password(PW)
        legacy.set_secure_notes(NOTES)
        legacy.save()
        legacy = self.fresh(legacy)
        legacy.reencrypt_for_organization(self.org2)
        legacy.save()
        moved = self.fresh(legacy)
        self.assertEqual(moved.crypto_version, 2)
        self.assertEqual((moved.get_password(), moved.get_secure_notes()), (PW, NOTES))

    def test_legacy_value_in_v3_record_raises_downgrade_error_audit_and_warning(self):
        p = self.new_entry()
        legacy_values = {
            'encrypted_password': [encrypt_password(PW, org_id=self.org.pk), v1.encrypt(PW),
                                   v1.get_fernet().encrypt(PW.encode()).decode()],
            'encrypted_notes': [encrypt_v2(NOTES, context=KEY_CONTEXT_PASSWORD, org_id=self.org.pk,
                                           record_type='password_notes')],
            'otp_secret': [encrypt_totp_secret(TOTP, org_id=self.org.pk), f'otpauth://totp/x?secret={TOTP}'],
        }
        getters = {'encrypted_password': 'get_password', 'encrypted_notes': 'get_secure_notes',
                   'otp_secret': 'get_otp_secret'}
        before = AuditLog.objects.filter(object_type='vault_envelope').count()
        for col, values in legacy_values.items():
            for value in values:
                Password._base_manager.filter(pk=p.pk).update(**{col: value})
                q = self.fresh(p)
                with self.assertRaises(EncryptionDowngradeError):
                    getattr(q, getters[col])()
                # the plaintext otpauth value is not lazily rewritten on read
                self.assertEqual(self.raw('passwords', col, p.pk), value)
                with self.assertRaises(EncryptionDowngradeError):
                    q.save()
            Password._base_manager.filter(pk=p.pk).update(**{col: getattr(p, col)})
        rows = AuditLog.objects.filter(object_type='vault_envelope', success=False)
        self.assertGreater(rows.count(), before)
        row = rows.first()
        self.assertEqual(row.extra_data['event'], 'downgrade_refused')
        self.assertEqual(row.extra_data['record_uuid'], str(p.record_uuid))
        for s in SECRETS:
            self.assertNotIn(s, row.description + str(row.extra_data))
        from core.system_warnings import _warnings_from_vault_envelope
        ids = [w['id'] for w in _warnings_from_vault_envelope()]
        self.assertTrue(any(i.startswith('vault_envelope_downgrade:') for i in ids))

    def test_legacy_license_key_in_v3_record_is_refused_not_laundered(self):
        p = self.new_entry()
        from vault.secret_fields import seal
        Password._base_manager.filter(pk=p.pk).update(license_key=seal('ATTACKER-KEY', 'vault.Password.license_key'))
        q = self.fresh(p)
        with self.assertRaises(EncryptionDowngradeError):
            q.get_license_key()
        q.title = 'renamed'
        with self.assertRaises(EncryptionDowngradeError):
            q.save()
        # a license key assigned in clear (form/API) is sealed with v3
        q = self.fresh(p)
        q.license_key = 'NEW-LICENSE-1'
        q.save()
        self.assertEqual(self.fresh(p).get_license_key(), 'NEW-LICENSE-1')
        self.assertTrue(is_v3(self.fresh(p).license_key))

    def test_decrypt_v2_refuses_when_caller_says_record_is_v3(self):
        legacy = encrypt_password(PW, org_id=self.org.pk)
        self.assertEqual(decrypt_v2(legacy, context=KEY_CONTEXT_PASSWORD, org_id=self.org.pk,
                                    record_type='password'), PW)
        with self.assertRaises(EncryptionDowngradeError):
            decrypt_v2(legacy, context=KEY_CONTEXT_PASSWORD, org_id=self.org.pk, record_type='password',
                       record_crypto_version=3)
        with self.assertRaises(EncryptionDowngradeError):
            decrypt_v2(v1.encrypt(PW), context=KEY_CONTEXT_PASSWORD, record_crypto_version=3)

    def test_existing_legacy_records_stay_readable_and_legacy_while_writes_are_on(self):
        p = Password(organization=self.org, title='old')
        p.encrypted_password = encrypt_password(PW, org_id=self.org.pk)
        p.crypto_version = 2
        p.__dict__['_envelope_decided'] = True   # as written by an earlier release
        p.save()
        cases = {
            'v2': encrypt_password(PW, org_id=self.org.pk),
            'v1': v1.encrypt(PW),
            'fernet': v1.get_fernet().encrypt(PW.encode()).decode(),
        }
        for name, value in cases.items():
            Password._base_manager.filter(pk=p.pk).update(encrypted_password=value)
            self.assertEqual(self.fresh(p).get_password(), PW, name)
        Password._base_manager.filter(pk=p.pk).update(otp_secret=f'otpauth://totp/x?secret={TOTP}')
        self.assertIn(TOTP, self.fresh(p).get_otp_secret())   # legacy plaintext TOTP still readable
        q = self.fresh(p)
        q.set_password('rotated-secret-123')
        q.save()
        q = self.fresh(p)
        self.assertEqual(q.crypto_version, 2)
        self.assertFalse(is_v3(q.encrypted_password))
        self.assertEqual(q.get_password(), 'rotated-secret-123')

    def test_v3_value_in_legacy_record_opens_by_prefix(self):
        p = self.new_entry()
        Password._base_manager.filter(pk=p.pk).update(crypto_version=2)
        self.assertEqual(self.fresh(p).get_password(), PW)

    def test_uuid_present_before_first_save_and_immutable(self):
        p = Password(organization=self.org, title='u')
        self.assertIsInstance(p.record_uuid, uuid.UUID)
        before = p.record_uuid
        p.set_password(PW)
        p.save()
        self.assertEqual(self.fresh(p).record_uuid, before)
        q = self.fresh(p)
        q.record_uuid = uuid.uuid4()
        with self.assertRaises(RecordIdentityError):
            q.save()
        # an instance built by hand with an existing pk is checked against the stored value
        r = Password(pk=p.pk, organization=self.org, title='u', encrypted_password=p.encrypted_password,
                     crypto_version=3)
        with self.assertRaises(RecordIdentityError):
            r.save()
        self.assertEqual(self.fresh(p).record_uuid, before)
        self.assertNotEqual(Password(organization=self.org).record_uuid, Password(organization=self.org).record_uuid)

    def test_no_secret_or_key_material_in_logs(self):
        cap = _CaptureLogs()
        root = logging.getLogger()
        root.addHandler(cap)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            p = self.new_entry()
            q = self.fresh(p)
            q.get_password(), q.get_otp_secret(), q.get_license_key(), q.generate_otp()
            Password._base_manager.filter(pk=p.pk).update(otp_secret=f'otpauth://totp/x?secret={TOTP}')
            with self.assertRaises(EncryptionDowngradeError):
                self.fresh(p).get_otp_secret()
        finally:
            root.removeHandler(cap)
            root.setLevel(old)
        text = '\n'.join(cap.messages)
        for s in SECRETS + tuple(self.key_secret_forms()):
            self.assertNotIn(s, text)

    def test_rotate_encryption_key_skips_v3_values(self):
        self.new_entry()
        legacy = Password(organization=self.org, title='legacy')
        legacy.encrypted_password = encrypt_password(PW, org_id=self.org.pk)
        legacy.__dict__['_envelope_decided'] = True
        legacy.save()
        out = io.StringIO()
        call_command('rotate_encryption_key', '--dry-run', stdout=out, stderr=io.StringIO())
        self.assertIn('all verified', out.getvalue())


class FailClosedTests(_RootKeyMixin, TestCase):

    def test_missing_root_key_file_fails_reads_and_writes_closed(self):
        p = self.new_entry()
        self.keypath.unlink()
        ks.clear_cache()
        keys.clear_caches()
        with self.assertRaises(EnvelopeKeyMissing):
            self.fresh(p).get_password()
        n = Password._base_manager.count()
        with self.assertRaises(EnvelopeKeyMissing):
            Password(organization=self.org2, title='new').set_password(PW)   # never a silent v2 write
        self.assertEqual(Password._base_manager.count(), n)

    def test_missing_kek_or_dek_row_fails_closed(self):
        p = self.new_entry()
        VaultDataKey.objects.filter(record_uuid=p.record_uuid).delete()
        with self.assertRaises(EnvelopeKeyMissing):
            self.fresh(p).get_password()
        q = self.new_entry(title='second')
        VaultCustomerKey.objects.filter(organization=self.org).update(wrapped_key=VaultCustomerKey.objects.filter(
            organization=self.org).first().wrapped_key[:-4] + 'AAAA')
        with self.assertRaises(EnvelopeIntegrityError):
            self.fresh(q).get_password()

    def test_wrong_root_key_with_same_kid_is_refused(self):
        p = self.new_entry()
        self.keypath.unlink()
        ks.write_new_file(self.keypath, ks.new_key_file())   # same kid r1, different key
        ks.clear_cache()
        keys.clear_caches()
        with self.assertRaises(EnvelopeIntegrityError):
            self.fresh(p).get_password()
        with self.assertRaises(EnvelopeKeyMissing):
            Password(organization=Organization.objects.create(name='Z', slug=f'z-{uuid.uuid4().hex[:6]}'),
                     title='n').set_password(PW)


class WritesOffTests(_RootKeyMixin, TestCase):
    writes_on = False

    def test_writes_stay_legacy_while_switch_is_off(self):
        p = self.new_entry()
        q = self.fresh(p)
        self.assertEqual(q.crypto_version, 2)
        for col in ('encrypted_password', 'encrypted_notes', 'otp_secret'):
            self.assertFalse(is_v3(self.raw('passwords', col, p.pk)))
        self.assertEqual((q.get_password(), q.get_secure_notes(), q.get_otp_secret(), q.get_license_key()),
                         (PW, NOTES, TOTP, LICENSE))
        self.assertEqual(q.license_key, LICENSE)
        self.assertFalse(VaultCustomerKey.objects.exists())
        self.assertFalse(VaultDataKey.objects.exists())

    def test_writes_off_needs_no_root_key_file(self):
        self.keypath.unlink()
        ks.clear_cache()
        p = self.new_entry()
        self.assertEqual(self.fresh(p).get_password(), PW)

    def test_switch_defaults_off(self):
        VaultCryptoState.objects.all().delete()
        self.assertFalse(keys.envelope_writes_enabled())
        self.assertFalse(VaultCryptoState.load().envelope_writes)

    def test_enable_requires_ready_keys_and_verified_kit(self):
        with self.assertRaises(EnvelopeWritesRefused):
            keys.enable_envelope_writes(actor='test')
        self.assertFalse(keys.envelope_writes_enabled())
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=self.keyfile.kids())
        keys.enable_envelope_writes(actor='test')
        self.assertTrue(keys.envelope_writes_enabled())
        self.new_entry()
        with self.assertRaises(EnvelopeWritesRefused):
            keys.disable_envelope_writes(actor='test')
        self.assertTrue(keys.envelope_writes_enabled())
        self.assertTrue(AuditLog.objects.filter(object_type='vault_crypto_state', success=False).exists())

    def test_disable_allowed_without_v3_records(self):
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=self.keyfile.kids())
        keys.enable_envelope_writes()
        keys.disable_envelope_writes()
        self.assertFalse(keys.envelope_writes_enabled())
