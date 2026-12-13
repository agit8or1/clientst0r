"""Vault root key store and recovery kit (roadmap 151.3, WP-04).

Everything runs on the real filesystem in a temporary directory: real file
modes, real O_EXCL creation, real Argon2id (the production parameters) and
AES-GCM, the real management command and the real backup code paths.
"""
import base64
import io
import json
import logging
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings

from audit.models import AuditLog
from vault import keystore as ks
from vault import recovery_kit as rk
from vault.models_keystore import VaultCryptoState, VaultRecoveryVerification, VaultRootKeyRef

PASSPHRASE = 'Granite orchard 47 lantern ferry!'
OTHER_PASSPHRASE = 'Velvet compass 93 harbour quill?'


class _TmpKeyMixin:
    """A private temp directory per test with VAULT_ROOT_KEY_FILE inside it."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix='cs0r-keystore-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.keydir = self.tmp / 'vault'
        self.keypath = self.keydir / 'root.key'
        o = override_settings(VAULT_ROOT_KEY_FILE=str(self.keypath), VAULT_ROOT_KEY_CONTAINER=False)
        o.enable()
        self.addCleanup(o.disable)
        ks.clear_cache()
        self.addCleanup(ks.clear_cache)

    def run_cmd(self, *args):
        out, err = io.StringIO(), io.StringIO()
        call_command('vault_keys', *args, stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def passfile(self, value=PASSPHRASE, name='pass.txt'):
        p = self.tmp / name
        p.write_text(value + '\n')
        os.chmod(p, 0o600)
        return str(p)

    def init(self):
        out, _ = self.run_cmd('init')
        return ks.load(), out

    def export(self, name='kit.json', passphrase=PASSPHRASE):
        path = self.tmp / name
        self.run_cmd('export-recovery-kit', '--out', str(path), '--passphrase-file',
                     self.passfile(passphrase, name + '.pass'))
        return path

    @staticmethod
    def secret_forms(keyfile):
        """Every printable form of every key in ``keyfile``."""
        forms = []
        for e in list(keyfile.keys) + list(keyfile.audit_keys):
            raw = e['key']
            forms += [base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode().rstrip('='),
                      raw.hex(), base64.b64encode(raw).decode().rstrip('=')]
        return forms


def _mode(p):
    return os.stat(p).st_mode & 0o777


# ---------------------------------------------------------------------------
# init, file and directory permissions
# ---------------------------------------------------------------------------

class InitAndPermissionTests(_TmpKeyMixin, TestCase):

    def test_init_creates_0600_file_in_0700_directory_and_records_fingerprints_only(self):
        f, out = self.init()
        self.assertEqual(_mode(self.keypath), 0o600)
        self.assertEqual(_mode(self.keydir), 0o700)
        self.assertEqual(os.stat(self.keypath).st_uid, os.geteuid())
        self.assertEqual(f.kids(), ['r1'])
        self.assertEqual([a['kid'] for a in f.audit_keys], ['a1'])
        self.assertEqual(len(f.get('r1')['key']), 32)
        ref = VaultRootKeyRef.objects.get(kid='r1')
        self.assertEqual(ref.fingerprint, ks.fingerprint(f.get('r1')['key']))
        self.assertEqual(VaultCryptoState.load().install_id, f.install_id)
        self.assertFalse(VaultCryptoState.load().envelope_writes)
        self.assertIn(ref.fingerprint, out)
        for form in self.secret_forms(f):
            self.assertNotIn(form, out)

    def test_init_refuses_to_overwrite(self):
        f, _ = self.init()
        before = self.keypath.read_bytes()
        VaultRootKeyRef.objects.all().delete()   # even without database references
        with self.assertRaisesMessage(CommandError, 'refusing to overwrite'):
            self.run_cmd('init')
        self.assertEqual(self.keypath.read_bytes(), before)

    def test_init_refuses_when_database_references_other_keys(self):
        VaultRootKeyRef.objects.create(kid='r1', fingerprint='0' * 16)
        with self.assertRaisesMessage(CommandError, 'restore-kit'):
            self.run_cmd('init')
        self.assertFalse(self.keypath.exists())

    def test_init_refuses_inside_application_or_media_tree(self):
        from django.conf import settings
        for root in (settings.BASE_DIR, self.tmp / 'media'):
            with self.subTest(root=str(root)), override_settings(MEDIA_ROOT=str(self.tmp / 'media')):
                target = Path(root) / 'vault-test-never-created' / 'root.key'
                with self.assertRaisesMessage(CommandError, 'outside the application tree'):
                    self.run_cmd('init', '--path', str(target))
                self.assertFalse(target.exists())

    def test_init_refuses_an_existing_shared_directory(self):
        self.keydir.mkdir(mode=0o755)
        os.chmod(self.keydir, 0o755)
        with self.assertRaisesMessage(CommandError, 'open to group or others'):
            self.run_cmd('init')
        self.assertFalse(self.keypath.exists())

    def test_load_refuses_looser_file_modes(self):
        self.init()
        for mode in (0o644, 0o640, 0o604, 0o620, 0o602, 0o700, 0o666):
            with self.subTest(mode=oct(mode)):
                os.chmod(self.keypath, mode)
                ks.clear_cache()
                with self.assertRaises(ks.RootKeyPermissionError) as cm:
                    ks.load()
                self.assertIn('chmod 600', str(cm.exception))
        os.chmod(self.keypath, 0o600)
        self.assertEqual(ks.load().kids(), ['r1'])

    def test_load_refuses_open_directory(self):
        self.init()
        for mode in (0o755, 0o750, 0o770, 0o711):
            with self.subTest(mode=oct(mode)):
                os.chmod(self.keydir, mode)
                ks.clear_cache()
                with self.assertRaisesMessage(ks.RootKeyPermissionError, 'chmod 700'):
                    ks.load()
        os.chmod(self.keydir, 0o700)
        ks.load()

    def test_permission_change_after_caching_is_noticed(self):
        self.init()
        ks.load()
        os.chmod(self.keypath, 0o644)
        with self.assertRaises(ks.RootKeyPermissionError):
            ks.load()

    def test_symlink_refused(self):
        self.init()
        link = self.keydir / 'link.key'
        os.symlink(self.keypath, link)
        with self.assertRaisesMessage(ks.RootKeyPermissionError, 'symbolic link'):
            ks.load(link)

    def test_container_flag_outside_a_container_still_refuses_world_readable(self):
        if ks._in_container():
            self.skipTest('running inside a container')
        self.init()
        os.chmod(self.keypath, 0o444)
        with override_settings(VAULT_ROOT_KEY_CONTAINER=True):
            ks.clear_cache()
            self.assertFalse(ks.container_mode())
            with self.assertRaises(ks.RootKeyPermissionError):
                ks.load()

    def test_container_mode_accepts_read_only_secret_but_never_writable(self):
        self.init()
        os.chmod(self.keypath, 0o444)
        os.chmod(self.keydir, 0o755)
        # Only the container probe is simulated; the permission logic runs for real.
        with override_settings(VAULT_ROOT_KEY_CONTAINER=True), mock.patch.object(ks, '_in_container',
                                                                                  return_value=True):
            ks.clear_cache()
            self.assertEqual(ks.load().kids(), ['r1'])
            os.chmod(self.keypath, 0o666)
            with self.assertRaisesMessage(ks.RootKeyPermissionError, 'writable by group or others'):
                ks.load()
        os.chmod(self.keypath, 0o600)

    def test_malformed_files_refused(self):
        self.keydir.mkdir(mode=0o700)
        cases = {
            'not json': b'APP_MASTER_KEY=abc',
            'wrong format': json.dumps({'format': 'x'}).encode(),
            'short key': json.dumps({'format': ks.FORMAT, 'install_id': '7d3c1c9e-56f5-4a53-9a3c-1c3f3d7f0b55',
                                     'keys': [{'kid': 'r1', 'key': base64.b64encode(b'x' * 16).decode(),
                                               'status': 'active'}]}).encode(),
            'no active': json.dumps({'format': ks.FORMAT, 'install_id': '7d3c1c9e-56f5-4a53-9a3c-1c3f3d7f0b55',
                                     'keys': [{'kid': 'r1', 'key': base64.b64encode(b'x' * 32).decode(),
                                               'status': 'decrypt_only'}]}).encode(),
        }
        for label, data in cases.items():
            with self.subTest(label):
                if self.keypath.exists():
                    self.keypath.unlink()
                fd = os.open(self.keypath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.write(fd, data)
                os.close(fd)
                ks.clear_cache()
                with self.assertRaises(ks.RootKeyFileInvalid):
                    ks.load()

    def test_repr_hides_key_material(self):
        f, _ = self.init()
        text = repr(f) + str(f)
        for form in self.secret_forms(f):
            self.assertNotIn(form, text)


# ---------------------------------------------------------------------------
# legacy mode, missing keys, status and warnings
# ---------------------------------------------------------------------------

class LegacyAndFailClosedTests(_TmpKeyMixin, TestCase):

    def test_no_file_is_legacy_mode_and_app_master_key_keeps_working(self):
        from core import security_features as sf
        from vault.encryption_v2 import decrypt_password, encrypt_password
        s = ks.status()
        self.assertEqual(s['mode'], 'legacy')
        self.assertEqual(ks.system_warnings(), [])
        state, text, _ = sf.EFFECTIVE['vault_root_key'](None)
        self.assertEqual(state, 'off')
        self.assertIn('Legacy mode', text)
        blob = encrypt_password('legacy-secret-value', org_id=11)
        self.assertEqual(decrypt_password(blob, org_id=11), 'legacy-secret-value')
        out, _ = self.run_cmd('status')
        self.assertIn('legacy', out)
        self.assertFalse(self.keypath.exists())   # status never creates anything

    def test_root_file_does_not_change_legacy_encryption(self):
        from vault.encryption_v2 import decrypt_password, encrypt_password
        blob = encrypt_password('value-before-init', org_id=12)
        self.init()
        self.assertEqual(decrypt_password(blob, org_id=12), 'value-before-init')
        self.assertEqual(decrypt_password(encrypt_password('after', org_id=12), org_id=12), 'after')

    def test_missing_referenced_kid_fails_closed(self):
        f, _ = self.init()
        VaultRootKeyRef.objects.create(kid='r2', fingerprint='abcdabcdabcdabcd')
        with self.assertRaises(ks.EncryptionKeyMissing):
            ks.get_root_key('r2')
        self.assertEqual(ks.get_root_key('r1'), f.get('r1')['key'])
        s = ks.status()
        self.assertEqual(s['mode'], 'error')
        self.assertEqual(s['missing_kids'], ['r2'])
        warnings = ks.system_warnings()
        self.assertEqual(warnings[0]['severity'], 'critical')
        with self.assertRaisesMessage(CommandError, 'not usable'):
            self.run_cmd('status')

    def test_deleted_file_with_references_is_an_error_not_legacy(self):
        self.init()
        self.keypath.unlink()
        ks.clear_cache()
        s = ks.status()
        self.assertEqual(s['mode'], 'error')
        self.assertIn('restore-kit', s['problems'][0])
        with self.assertRaises(ks.EncryptionKeyMissing):
            ks.get_root_key('r1')

    def test_bad_permissions_show_in_system_warnings_and_security_status(self):
        from core import security_features as sf
        from core.system_warnings import collect_system_warnings
        self.init()
        os.chmod(self.keypath, 0o644)
        ks.clear_cache()
        ids = [w['id'] for w in collect_system_warnings(min_severity='info')]
        self.assertIn('vault_root_key_error', ids)
        self.assertEqual(sf.EFFECTIVE['vault_root_key'](None)[0], 'partial')

    def test_ready_without_verified_kit_warns(self):
        self.init()
        w = ks.system_warnings()
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]['severity'], 'medium')

    def test_mismatched_fingerprint_is_an_error(self):
        self.init()
        VaultRootKeyRef.objects.filter(kid='r1').update(fingerprint='ffffffffffffffff')
        self.assertIn('r1', ks.status()['mismatched_kids'])


# ---------------------------------------------------------------------------
# recovery kit
# ---------------------------------------------------------------------------

class RecoveryKitTests(_TmpKeyMixin, TestCase):

    def test_round_trip_and_verification_row(self):
        f, _ = self.init()
        kit_path = self.export()
        self.assertEqual(_mode(kit_path), 0o600)
        kit = json.loads(kit_path.read_text())
        self.assertEqual(kit['kdf']['m'], 262144)
        self.assertEqual(kit['kdf']['t'], 3)
        self.assertEqual(kit['kdf']['p'], 4)
        opened = rk.open_kit(kit, PASSPHRASE)
        self.assertEqual(opened.get('r1')['key'], f.get('r1')['key'])
        self.assertEqual(opened.audit_keys[0]['key'], f.audit_keys[0]['key'])
        out, _ = self.run_cmd('verify-recovery-kit', str(kit_path), '--passphrase-file', self.passfile())
        self.assertIn('verified', out)
        v = VaultRecoveryVerification.objects.get()
        self.assertTrue(v.ok)
        self.assertEqual(v.kind, 'root_kit')
        self.assertEqual(v.kids, ['r1'])
        s = ks.status()
        self.assertTrue(s['kit_current'])
        self.assertEqual(ks.system_warnings(), [])

    def test_aliases_work(self):
        self.init()
        path = self.tmp / 'alias.json'
        self.run_cmd('export-kit', '--out', str(path), '--passphrase-file', self.passfile())
        self.run_cmd('verify-kit', str(path), '--passphrase-file', self.passfile())
        self.assertTrue(VaultRecoveryVerification.objects.get().ok)

    def test_wrong_passphrase_fails_and_is_recorded(self):
        self.init()
        kit_path = self.export()
        with self.assertRaisesMessage(CommandError, 'wrong passphrase or the kit was altered'):
            self.run_cmd('verify-recovery-kit', str(kit_path), '--passphrase-file', self.passfile(OTHER_PASSPHRASE))
        v = VaultRecoveryVerification.objects.get()
        self.assertFalse(v.ok)
        self.assertFalse(ks.status()['kit_current'])

    def test_tampered_kit_fails(self):
        f, _ = self.init()
        kit = json.loads(self.export().read_text())

        def flip_ct(k):
            ct = bytearray(base64.b64decode(k['ciphertext']))
            ct[len(ct) // 2] ^= 0x01
            k['ciphertext'] = base64.b64encode(bytes(ct)).decode()

        def flip_tag(k):
            ct = bytearray(base64.b64decode(k['ciphertext']))
            ct[-1] ^= 0x80
            k['ciphertext'] = base64.b64encode(bytes(ct)).decode()

        def change_fp(k):
            k['fingerprints']['r1'] = '0' * 16

        def change_install(k):
            k['install_id'] = '7d3c1c9e-56f5-4a53-9a3c-1c3f3d7f0b55'

        def change_kdf(k):
            k['kdf']['t'] = 4

        def change_nonce(k):
            n = bytearray(base64.b64decode(k['nonce']))
            n[0] ^= 1
            k['nonce'] = base64.b64encode(bytes(n)).decode()

        def change_created(k):
            k['created'] = '2020-01-01T00:00:00+00:00'

        for fn in (flip_ct, flip_tag, change_fp, change_install, change_kdf, change_nonce, change_created):
            with self.subTest(fn.__name__):
                k = json.loads(json.dumps(kit))
                fn(k)
                with self.assertRaisesMessage(rk.KitError, 'wrong passphrase or the kit was altered'):
                    rk.open_kit(k, PASSPHRASE)
        # And through the command, on a tampered file
        k = json.loads(json.dumps(kit))
        flip_ct(k)
        bad = self.tmp / 'tampered.json'
        bad.write_text(json.dumps(k))
        with self.assertRaises(CommandError):
            self.run_cmd('verify-recovery-kit', str(bad), '--passphrase-file', self.passfile())
        self.assertFalse(VaultRecoveryVerification.objects.filter(ok=True).exists())

    def test_kit_never_contains_plaintext_keys(self):
        f, _ = self.init()
        data = self.export().read_text()
        for form in self.secret_forms(f):
            self.assertNotIn(form, data)
        self.assertNotIn(PASSPHRASE, data)
        self.assertNotIn('"keys"', data)   # the key list exists only inside the ciphertext

    def test_weak_passphrase_refused_and_nothing_written(self):
        self.init()
        for weak in ('short pass 1!', 'aaaaaaaaaaaaaaaaaaaaaaaa', 'abcabcabcabcabcabcabc'):
            with self.subTest(weak):
                path = self.tmp / 'weak.json'
                with self.assertRaisesMessage(CommandError, 'passphrase refused'):
                    self.run_cmd('export-recovery-kit', '--out', str(path), '--passphrase-file',
                                 self.passfile(weak, 'weak.pass'))
                self.assertFalse(path.exists())

    def test_export_never_overwrites(self):
        self.init()
        path = self.tmp / 'existing.json'
        path.write_text('keep me')
        with self.assertRaisesMessage(CommandError, 'already exists'):
            self.run_cmd('export-recovery-kit', '--out', str(path), '--passphrase-file', self.passfile())
        self.assertEqual(path.read_text(), 'keep me')

    def test_export_to_stdout_is_the_kit_only(self):
        f, _ = self.init()
        out, err = self.run_cmd('export-recovery-kit', '--out', '-', '--passphrase-file', self.passfile())
        kit = json.loads(out)
        self.assertEqual(rk.open_kit(kit, PASSPHRASE).get('r1')['key'], f.get('r1')['key'])
        for form in self.secret_forms(f):
            self.assertNotIn(form, out + err)

    def test_export_without_key_file_fails(self):
        with self.assertRaises(CommandError):
            self.run_cmd('export-recovery-kit', '--out', str(self.tmp / 'k.json'), '--passphrase-file',
                         self.passfile())

    def test_crafted_kit_with_huge_kdf_memory_refused_before_deriving(self):
        self.init()
        kit = json.loads(self.export().read_text())
        kit['kdf']['m'] = 64 * 1024 * 1024
        with self.assertRaisesMessage(rk.KitError, 'out of range'):
            rk.open_kit(kit, PASSPHRASE)

    def test_restore_on_rebuilt_host(self):
        f, _ = self.init()
        kit_path = self.export()
        self.keypath.unlink()
        ks.clear_cache()
        with self.assertRaisesMessage(CommandError, 'already exists'):
            other = self.tmp / 'other'
            other.mkdir(mode=0o700)
            (other / 'root.key').write_text('x')
            self.run_cmd('restore-kit', str(kit_path), '--path', str(other / 'root.key'),
                         '--passphrase-file', self.passfile())
        out, _ = self.run_cmd('restore-kit', str(kit_path), '--passphrase-file', self.passfile())
        self.assertEqual(_mode(self.keypath), 0o600)
        restored = ks.load()
        self.assertEqual(restored.fingerprints(), f.fingerprints())
        self.assertEqual(restored.get('r1')['key'], f.get('r1')['key'])
        self.assertEqual(ks.status()['mode'], 'ready')
        for form in self.secret_forms(f):
            self.assertNotIn(form, out)

    def test_restore_refuses_a_kit_for_other_keys(self):
        self.init()
        foreign = ks.new_key_file()
        kit = rk.build_kit(foreign, PASSPHRASE)
        path = self.tmp / 'foreign.json'
        path.write_bytes(rk.kit_to_bytes(kit))
        self.keypath.unlink()
        ks.clear_cache()
        with self.assertRaisesMessage(CommandError, 'different installation'):
            self.run_cmd('restore-kit', str(path), '--passphrase-file', self.passfile())
        with self.assertRaisesMessage(CommandError, 'does not hold the root keys'):
            self.run_cmd('restore-kit', str(path), '--passphrase-file', self.passfile(), '--allow-other-install')
        self.assertFalse(self.keypath.exists())

    def test_verify_foreign_kit_does_not_match_live_keys(self):
        self.init()
        path = self.tmp / 'foreign.json'
        path.write_bytes(rk.kit_to_bytes(rk.build_kit(ks.new_key_file(), PASSPHRASE)))
        with self.assertRaisesMessage(CommandError, 'does not match'):
            self.run_cmd('verify-recovery-kit', str(path), '--passphrase-file', self.passfile())
        self.assertFalse(VaultRecoveryVerification.objects.get().ok)


# ---------------------------------------------------------------------------
# rotation
# ---------------------------------------------------------------------------

class RotateRootTests(_TmpKeyMixin, TestCase):

    def test_dry_run_changes_nothing(self):
        self.init()
        before = self.keypath.read_bytes()
        out, _ = self.run_cmd('rotate-root')
        self.assertIn('Dry run', out)
        self.assertEqual(self.keypath.read_bytes(), before)
        self.assertEqual(list(VaultRootKeyRef.objects.values_list('kid', flat=True)), ['r1'])

    def test_apply_adds_key_keeps_old_and_invalidates_kit(self):
        f, _ = self.init()
        kit_path = self.export()
        self.run_cmd('verify-recovery-kit', str(kit_path), '--passphrase-file', self.passfile())
        out, _ = self.run_cmd('rotate-root', '--apply')
        g = ks.load()
        self.assertEqual(g.kids(), ['r1', 'r2'])
        self.assertEqual(g.get('r1')['key'], f.get('r1')['key'])
        self.assertEqual(g.get('r1')['status'], 'decrypt_only')
        self.assertEqual(g.active()['kid'], 'r2')
        self.assertNotEqual(g.get('r2')['key'], f.get('r1')['key'])
        self.assertEqual(g.install_id, f.install_id)
        self.assertEqual(g.audit_keys[0]['key'], f.audit_keys[0]['key'])
        self.assertEqual(_mode(self.keypath), 0o600)
        self.assertEqual(sorted(os.listdir(self.keydir)), ['root.key'])   # no temp file left behind
        self.assertEqual(dict(VaultRootKeyRef.objects.values_list('kid', 'status')),
                         {'r1': 'decrypt_only', 'r2': 'active'})
        self.assertFalse(ks.status()['kit_current'])
        with self.assertRaisesMessage(CommandError, 'does not match'):
            self.run_cmd('verify-recovery-kit', str(kit_path), '--passphrase-file', self.passfile())
        for form in self.secret_forms(g):
            self.assertNotIn(form, out)


# ---------------------------------------------------------------------------
# no key material in logs, output or audit rows
# ---------------------------------------------------------------------------

class _CaptureAll(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.lines = []

    def emit(self, record):
        try:
            self.lines.append(self.format(record))
        except Exception:
            self.lines.append(str(record.msg))


@contextmanager
def capture_all_logs():
    h = _CaptureAll()
    root = logging.getLogger()
    old = root.level
    root.addHandler(h)
    root.setLevel(logging.DEBUG)
    try:
        yield h
    finally:
        root.removeHandler(h)
        root.setLevel(old)


class NoKeyMaterialLeakTests(_TmpKeyMixin, TestCase):

    def test_full_lifecycle_leaks_nothing(self):
        texts = []
        with capture_all_logs() as logs:
            o, e = self.run_cmd('init')
            texts += [o, e]
            kit_path = self.export()
            o, e = self.run_cmd('verify-recovery-kit', str(kit_path), '--passphrase-file', self.passfile())
            texts += [o, e]
            o, e = self.run_cmd('status')
            texts += [o, e]
            o, e = self.run_cmd('status', '--json')
            texts += [o, e]
            o, e = self.run_cmd('rotate-root', '--apply')
            texts += [o, e]
            try:
                self.run_cmd('verify-recovery-kit', str(kit_path), '--passphrase-file',
                             self.passfile(OTHER_PASSPHRASE, 'other.pass'))
            except CommandError as exc:
                texts.append(str(exc))
            os.chmod(self.keypath, 0o644)
            ks.clear_cache()
            try:
                self.run_cmd('status')
            except CommandError as exc:
                texts.append(str(exc))
            os.chmod(self.keypath, 0o600)
            ks.clear_cache()
        final = ks.load()
        audit = json.dumps(list(AuditLog.objects.filter(object_type='vault_root_key')
                                .values('description', 'extra_data')))
        verifications = json.dumps(list(VaultRecoveryVerification.objects.values()), default=str)
        haystack = '\n'.join(texts + logs.lines + [audit, verifications])
        self.assertTrue(AuditLog.objects.filter(object_type='vault_root_key').exists())
        for form in self.secret_forms(final):
            self.assertNotIn(form, haystack)
        self.assertNotIn(PASSPHRASE, haystack)
        self.assertNotIn(OTHER_PASSPHRASE, haystack)

    def test_refused_inside_web_server_process(self):
        sys.modules['gunicorn'] = type(sys)('gunicorn')
        try:
            with self.assertRaisesMessage(CommandError, 'only from a console'):
                self.run_cmd('init')
        finally:
            del sys.modules['gunicorn']
        self.assertFalse(self.keypath.exists())


# ---------------------------------------------------------------------------
# backups and archives never contain the key
# ---------------------------------------------------------------------------

def _scratch_sqlite(path):
    con = sqlite3.connect(str(path))
    con.executescript('CREATE TABLE django_migrations (id INTEGER PRIMARY KEY, app TEXT, name TEXT, applied TEXT);'
                      "INSERT INTO django_migrations (app, name, applied) VALUES ('core', '0001_initial', 'x');")
    con.commit()
    con.close()


class BackupExclusionTests(_TmpKeyMixin, SimpleTestCase):
    """The key placed (wrongly) under MEDIA_ROOT still never reaches an archive."""

    def setUp(self):
        super().setUp()
        self.media = self.tmp / 'media'
        (self.media / 'attachments').mkdir(parents=True)
        (self.media / 'attachments' / 'a.txt').write_text('attachment body')
        self.keydir = self.media / 'keys'
        self.keydir.mkdir(mode=0o700)
        self.keypath = self.keydir / 'root.key'
        self.keypath.write_bytes(ks.new_key_file().to_json_bytes())
        (self.keydir / '.root.key.tmp-123-abcd').write_text('rotation temp')
        (self.keydir / 'root.key.bak').write_text('a copy next to it')
        o = override_settings(VAULT_ROOT_KEY_FILE=str(self.keypath), MEDIA_ROOT=str(self.media))
        o.enable()
        self.addCleanup(o.disable)

    def assert_key_absent(self, names):
        joined = '\n'.join(names)
        self.assertIn('attachments/a.txt', joined)
        self.assertNotIn('root.key', joined)

    def test_paths_helper(self):
        self.assertTrue(ks.is_excluded_path(self.keypath))
        self.assertTrue(ks.is_excluded_path(self.keydir / '.root.key.tmp-1-2'))
        self.assertTrue(ks.is_excluded_path(self.keydir / 'root.key.bak'))
        self.assertFalse(ks.is_excluded_path(self.media / 'attachments' / 'a.txt'))
        self.assertFalse(ks.is_excluded_path(self.keydir / 'root.keyring'))
        self.assertIn(str(self.keypath), ks.backup_excluded_paths())

    def test_manage_py_backup_archive(self):
        from core.management.commands.backup import Command
        cmd = Command(stdout=io.StringIO(), stderr=io.StringIO())
        work = self.tmp / 'work'
        work.mkdir()
        cmd._backup_media(work)
        archive = self.tmp / 'b.tar.gz'
        cmd._create_compressed_archive(work, archive)
        with tarfile.open(archive) as tar:
            names = tar.getnames()
            blob = b''.join(tar.extractfile(m).read() for m in tar.getmembers() if m.isfile())
        self.assert_key_absent(names)
        self.assertNotIn(b'cs0r-root-1', blob)

    def test_offhost_backup_archive(self):
        from core.offhost_backup import archive as arc
        db = self.tmp / 'scratch.sqlite3'
        _scratch_sqlite(db)
        staging = self.tmp / 'staging'
        staging.mkdir()
        buf = io.BytesIO()
        manifest = arc.write_archive(buf, staging, media_root=str(self.media), sqlite_source=str(db))
        buf.seek(0)
        with tarfile.open(fileobj=buf, mode='r:gz') as tar:
            names = tar.getnames()
        self.assert_key_absent(names)
        self.assertFalse(any('root.key' in m for m in manifest['members']))
        self.assertTrue(any('vault root key' in n for n in manifest['not_included']))

    def test_upgrade_snapshot_media(self):
        from core.upgrade import snapshot
        db = self.tmp / 'db.sqlite3'
        _scratch_sqlite(db)
        base = self.tmp / 'base'
        base.mkdir()
        with override_settings(BASE_DIR=base, UPGRADE_BACKUP_DIR=self.tmp / 'backups', AI_GATEWAY_KEY_DIR=''), \
                mock.patch.object(snapshot, '_db', return_value={'ENGINE': 'django.db.backends.sqlite3',
                                                                 'NAME': str(db)}), \
                mock.patch.object(snapshot, 'current_revision', return_value='0' * 40):
            snap = snapshot.create(reason='keystore exclusion test')
        with tarfile.open(snap / 'media.tar') as tar:
            names = tar.getnames()
        self.assert_key_absent(names)
        for p in snap.rglob('*'):
            if p.is_file() and p.name != 'media.tar':
                self.assertNotIn(b'cs0r-root-1', p.read_bytes(), p.name)
