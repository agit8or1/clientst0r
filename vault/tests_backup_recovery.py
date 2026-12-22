"""Backup and disaster recovery (audit 2026-12-15 §9, roadmap 151.18 restore test and finalize,
docs/vault_security/RECOVERY.md).

Real backups and real restores with SYNTHETIC vault records created by each test (never production
data): ``manage.py backup`` writes the archive of the test database, ``vault.restore_check`` restores it
into a separate temporary SQLite database with a temporary key directory and a separate process
(``manage.py vault_restore_check`` under ``config.settings_restore_check``) reads every value back with
the restored keys. The digest of every (record, purpose, plaintext) read back from the restored copy is
compared with the same digest computed on the source database, so "decrypts" means "decrypts to the
same values". Nothing is mocked.

Not covered here: MySQL/MariaDB dumps (the restore test reports them as unsupported; a scratch
database server is needed) and off-host archives restored end to end (their own verification is
tested in core.tests).
"""
import io
import os
import shutil
import tarfile
import tempfile
import uuid
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog, AuditShipTarget
from core import backup_integrity
from vault import keystore as ks
from vault import migration_tools as mt
from vault import recovery_kit
from vault import restore_check as rt
from vault import secret_fields as sf
from vault.crypto import CRYPTO_VERSION_ENVELOPE, EncryptionDowngradeError, jobs, keys
from vault.models import Password, PersonalVault
from vault.models_keystore import VaultCryptoState, VaultRecoveryVerification
from vault.models_rotation import VaultLegacyCiphertext, VaultMigrationRun
from vault.tests_envelope import LICENSE, NOTES, PERSONAL, PW, TOTP, _RootKeyMixin
from vault.tests_extension_gate import TEST_MIDDLEWARE
from vault.tests_migration_tools import TOKEN, TOKEN2, _Base

KIT_PASSPHRASE = 'Synthetic-kit passphrase 7731 Orchid!'
FAST_KDF = {'t': 1, 'm': 8192, 'p': 1}
DIGEST_KEY = b'restore-test-digest-key-32-bytes'


def _kit_file(directory: Path, keyfile) -> Path:
    kit = recovery_kit.build_kit(keyfile, KIT_PASSPHRASE, kdf=FAST_KDF, enforce_floor=False)
    p = directory / f'kit-{uuid.uuid4().hex[:6]}.json'
    p.write_bytes(recovery_kit.kit_to_bytes(kit))
    return p


class _RestoreBase(_RootKeyMixin):
    """Synthetic data in every format on the test database, committed (TransactionTestCase) so that
    ``manage.py backup`` (SQLite backup API, its own connection) sees it."""
    writes_on = False
    serialized_rollback = True

    def setUp(self):
        super().setUp()
        self.work = Path(tempfile.mkdtemp(prefix='cs0r-dr-test-'))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.backups = self.work / 'backups'
        media = self.work / 'media'
        media.mkdir()
        (media / 'synthetic-upload.txt').write_text('synthetic attachment')
        o = override_settings(MEDIA_ROOT=str(media), VAULT_MIGRATION_BACKUP_DIR=str(self.backups))
        o.enable()
        self.addCleanup(o.disable)
        self.verify_kit()

    def verify_kit(self):
        f = ks.load(use_cache=False)
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=f.kids(),
                                                 fingerprints=f.fingerprints(), by_label='test')

    def synthetic_data(self):
        """Legacy entries, a legacy Personal vault entry and an enc2$ integration secret; then, with
        the root key switched on, envelope v3 entries in two customers, a v3 Personal vault entry and an
        enc3$ integration secret."""
        self.legacy = [self.new_entry(title=f'Legacy {i}', password=f'{PW}-L{i}') for i in range(2)]
        pv = PersonalVault(user=self.user, title='legacy personal')
        pv.set_content(PERSONAL)
        pv.save()
        self.ship = AuditShipTarget.objects.create(name='c1', kind='https', url='https://logs.example/', token=TOKEN)
        state = VaultCryptoState.load()
        state.envelope_writes = True
        state.field_writes = True
        state.save()
        self.v3a = [self.new_entry(title=f'V3 A{i}', password=f'{PW}-A{i}') for i in range(2)]
        self.v3b = [self.new_entry(org=self.org2, title='V3 B', password=f'{PW}-B')]
        pv3 = PersonalVault(user=self.user, title='v3 personal')
        pv3.set_content(PERSONAL + '-v3')
        pv3.save()
        self.ship2 = AuditShipTarget.objects.create(name='c2', kind='https', url='https://logs2.example/',
                                                    token=TOKEN2)
        for e in self.legacy:
            self.assertLess(e.crypto_version, CRYPTO_VERSION_ENVELOPE)
        for e in self.v3a + self.v3b:
            self.assertEqual(e.crypto_version, CRYPTO_VERSION_ENVELOPE)
        self.assertTrue(self.raw(AuditShipTarget._meta.db_table, 'token', self.ship.pk).startswith('enc2$'))
        self.assertTrue(self.raw(AuditShipTarget._meta.db_table, 'token', self.ship2.pk).startswith('enc3$'))

    def backup(self, *, encrypt=True):
        out = io.StringIO()
        args = ['backup', f'--output-dir={self.backups}', '--retention-days=0']
        if not encrypt:
            args.append('--no-encrypt')
        call_command(*args, stdout=out)
        files = sorted(self.backups.glob('clientst0r_backup_*'), key=lambda p: p.stat().st_mtime)
        self.assertTrue(files, out.getvalue())
        # Unique name per archive (the command names by the second).
        target = self.backups / f'clientst0r_backup_{uuid.uuid4().hex[:8]}{"".join(files[-1].suffixes)}'
        files[-1].rename(target)
        return target

    def source_digest(self):
        keys.clear_caches()
        return rt.check_database(DIGEST_KEY)

    def restore(self, backup, **kw):
        kw.setdefault('digest_key', DIGEST_KEY)
        kw.setdefault('label', 'test')
        return rt.restore_test(backup, **kw)

    def secret_strings(self):
        return [PW, NOTES, TOTP, LICENSE, PERSONAL, TOKEN, TOKEN2, KIT_PASSPHRASE] + self.key_secret_forms()

    def assert_no_secrets(self, text):
        for s in self.secret_strings():
            self.assertNotIn(s, text)


class _SQLiteRestoreOnly:
    """The restore check restores SQLite backups into a temporary SQLite database. A MariaDB/MySQL
    dump needs a scratch database server, which the restore check does not set up yet (roadmap
    151.18: it reports such a dump as not verifiable); these tests
    restore and read back, so they run where the backup is a SQLite database."""

    def setUp(self):
        if connection.vendor != 'sqlite':
            self.skipTest('restoring a MariaDB/MySQL dump needs a scratch server (151.18, not built yet)')
        super().setUp()


class RestoreIntoCleanDatabaseTests(_SQLiteRestoreOnly, _RestoreBase, TransactionTestCase):

    def test_every_format_and_customer_key_reads_back_with_the_same_values(self):
        self.synthetic_data()
        source = self.source_digest()
        self.assertTrue(source['ok'], source['problems'])
        backup = self.backup()
        self.assertTrue(backup.name.endswith('.tar.gz.enc'))
        ok, report, desc, run = self.restore(backup)
        self.assertTrue(ok, report)
        check = report['check']
        self.assertEqual(report['key_source'], 'live_key_file')
        self.assertIn('manifest authentic', report['integrity'])
        self.assertEqual(check['digest'], source['digest'])          # identical plaintexts
        self.assertGreaterEqual(check['records']['legacy'], 3)        # 2 entries + 1 Personal vault
        self.assertGreaterEqual(check['records']['v3'], 4)            # 3 entries + 1 Personal vault
        self.assertGreaterEqual(check['fields']['enc2'], 1)
        self.assertGreaterEqual(check['fields']['enc3'], 1)
        # one customer key each for customer A, customer B and the user's Personal vault
        self.assertGreaterEqual(check['customer_keys']['checked'], 3)
        self.assertEqual(check['customer_keys']['failed_count'], 0)
        self.assertEqual(check['root_keys']['missing'], [])
        self.assertEqual(check['migrations_applied'], 0)
        self.assertEqual((run.stage, run.ok), ('restore_test', True))
        self.assertEqual(run.backup['sha256'], mt._sha256(backup))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_migration_restore_test').exists())
        self.assert_no_secrets(str(report) + run.detail + str(run.report))
        # The preflight accepts this backup now.
        pre = mt.preflight(backup_path=str(backup), label='test')
        self.assertNotIn('restore test', ' '.join(pre.report['problems']))

    def test_root_key_from_the_recovery_kit(self):
        self.synthetic_data()
        source = self.source_digest()
        kit = _kit_file(self.work, ks.load(use_cache=False))
        backup = self.backup()
        ok, report, _desc, _run = self.restore(backup, kit_path=kit, passphrase=KIT_PASSPHRASE)
        self.assertTrue(ok, report)
        self.assertEqual(report['key_source'], 'recovery_kit')
        self.assertEqual(report['check']['digest'], source['digest'])
        ok, report, _desc, _run = self.restore(backup, kit_path=kit, passphrase='Wrong passphrase 1234 xyz!')
        self.assertFalse(ok)
        self.assertIn('recovery kit did not open', report['problems'][0])

    def test_without_any_root_key_only_legacy_values_open(self):
        self.synthetic_data()
        backup = self.backup()
        ok, report, _desc, _run = self.restore(backup, use_live_key=False)
        self.assertFalse(ok)
        check = report['check']
        self.assertEqual(check['root_keys']['missing'], ['r1'])
        self.assertGreaterEqual(check['records']['failed_count'], 4)    # every v3 record
        self.assertGreaterEqual(check['fields']['failed_count'], 1)     # the enc3$ secret
        self.assertEqual(check['customer_keys']['failed_count'], check['customer_keys']['checked'])

    def test_unencrypted_backup_with_manifest_restores(self):
        self.synthetic_data()
        source = self.source_digest()
        backup = self.backup(encrypt=False)
        self.assertTrue(backup.name.endswith('.tar.gz'))
        ok, report, _desc, _run = self.restore(backup)
        self.assertTrue(ok, report)
        self.assertEqual(report['check']['digest'], source['digest'])


class RecoveryAfterMigrationAndRotationTests(_SQLiteRestoreOnly, _RestoreBase, TransactionTestCase):

    def test_restore_after_an_interrupted_migration(self):
        self.legacy = [self.new_entry(title=f'L{i}', password=f'{PW}-{i}') for i in range(4)]
        self.ship = AuditShipTarget.objects.create(name='c1', kind='https', url='https://logs.example/', token=TOKEN)
        job = jobs.create_job('legacy_to_v3', organization=self.org, batch_size=1, label='test')
        state = VaultCryptoState.load()
        state.envelope_writes = True                 # the migration switches new writes on first
        state.save()
        jobs.start_job(job, label='test')
        jobs.run_job(job.pk, max_batches=2)          # the runner stops half way (crash / restart)
        job.refresh_from_db()
        self.assertEqual(job.status, 'running')
        versions = sorted(Password._base_manager.filter(pk__in=[e.pk for e in self.legacy])
                          .values_list('crypto_version', flat=True))
        self.assertEqual(versions, [2, 2, 3, 3])
        source = self.source_digest()
        backup = self.backup()
        ok, report, _desc, _run = self.restore(backup)
        self.assertTrue(ok, report)
        self.assertEqual(report['check']['digest'], source['digest'])
        self.assertGreaterEqual(report['check']['records']['legacy'], 2)
        self.assertGreaterEqual(report['check']['records']['v3'], 2)
        # The job resumes on the live install afterwards and finishes.
        jobs.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, 'complete')

    def test_restore_after_root_key_rotation(self):
        state = VaultCryptoState.load()
        state.envelope_writes = True
        state.save()
        entries = [self.new_entry(title='A', password=f'{PW}-a'), self.new_entry(org=self.org2, title='B')]
        before_rotation = self.backup()
        planned = ks.plan_rotation(ks.load(use_cache=False))
        ks.replace_file(self.keypath, planned)
        ks.clear_cache()
        ks.record_refs(ks.load(), created_by='test')
        self.verify_kit()
        job = jobs.create_job('root_rewrap', label='test')
        jobs.start_job(job, label='test')
        jobs.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, 'complete')
        source = self.source_digest()
        after_rotation = self.backup()
        ok, report, _desc, _run = self.restore(after_rotation)
        self.assertTrue(ok, report)
        self.assertEqual(report['check']['digest'], source['digest'])
        self.assertEqual(report['check']['root_keys']['held'], ['r1', 'r2'])
        # A backup from before the rotation still opens with the rotated file (r1 kept decrypt-only).
        ok, report, _desc, _run = self.restore(before_rotation)
        self.assertTrue(ok, report)
        self.assertEqual(len(entries), 2)

    def test_after_root_key_replacement_the_old_backup_needs_the_old_kit(self):
        state = VaultCryptoState.load()
        state.envelope_writes = True
        state.save()
        self.new_entry(title='Before replacement', password=f'{PW}-old')
        old_kit = _kit_file(self.work, ks.load(use_cache=False))
        old_backup = self.backup()
        source = self.source_digest()
        # The key file is lost and a new one created (a different key under the same id).
        os.unlink(self.keypath)
        ks.clear_cache()
        keys.clear_caches()
        ks.write_new_file(self.keypath, ks.new_key_file())
        ok, report, _desc, _run = self.restore(old_backup)
        self.assertFalse(ok)
        self.assertEqual(report['check']['root_keys']['mismatched'], ['r1'])
        self.assertGreaterEqual(report['check']['customer_keys']['failed_count'], 1)
        self.assertGreaterEqual(report['check']['records']['failed_count'], 1)
        # With the recovery kit of the old key file it opens again.
        ok, report, _desc, _run = self.restore(old_backup, kit_path=old_kit, passphrase=KIT_PASSPHRASE)
        self.assertTrue(ok, report)
        self.assertEqual(report['check']['digest'], source['digest'])


class BackupTamperTests(_RestoreBase, TransactionTestCase):
    """A changed archive is refused before anything is restored or read."""

    def _repack(self, backup, change):
        """Unpack an unencrypted archive, let ``change(root)`` alter it, pack it again."""
        x = self.work / f'x-{uuid.uuid4().hex[:6]}'
        x.mkdir()
        with tarfile.open(backup, 'r:gz') as tar:
            tar.extractall(x, filter='data')
        change(x / 'backup')
        out = self.backups / f'clientst0r_backup_tampered_{uuid.uuid4().hex[:6]}.tar.gz'
        with tarfile.open(out, 'w:gz') as tar:
            tar.add(x / 'backup', arcname='backup')
        return out

    def _assert_refused(self, backup, text):
        ok, report, _desc, run = self.restore(backup)
        self.assertFalse(ok)
        self.assertNotIn('check', report)                 # nothing was restored or read
        self.assertIn(text, ' '.join(report['problems']))
        self.assertFalse(run.ok)

    def test_changed_encrypted_archive_refused(self):
        self.synthetic_data()
        backup = self.backup()
        data = bytearray(backup.read_bytes())
        data[len(data) // 2] ^= 0x01
        backup.write_bytes(bytes(data))
        self._assert_refused(backup, 'did not authenticate')
        with self.assertRaises(CommandError):
            call_command('restore', str(backup), '--force', stdout=io.StringIO())

    def test_changed_database_in_unencrypted_archive_refused(self):
        self.synthetic_data()
        backup = self.backup(encrypt=False)

        def change(root):
            with open(root / 'database.sql', 'r+b') as fh:
                fh.seek(4096)
                b = fh.read(1)
                fh.seek(4096)
                fh.write(bytes([b[0] ^ 0x01]))
        tampered = self._repack(backup, change)
        self._assert_refused(tampered, 'does not match the manifest')
        before = Password._base_manager.count()
        with self.assertRaisesRegex(CommandError, 'Integrity check failed'):
            call_command('restore', str(tampered), '--force', '--skip-media', stdout=io.StringIO())
        self.assertEqual(Password._base_manager.count(), before)     # the live database was not touched

    def test_forged_manifest_and_added_or_removed_files_refused(self):
        self.synthetic_data()
        backup = self.backup(encrypt=False)

        def forge(root):
            import json
            m = json.loads((root / 'manifest.json').read_text())
            m['files']['database.sql']['sha256'] = '0' * 64
            (root / 'manifest.json').write_text(json.dumps(m))
        self._assert_refused(self._repack(backup, forge), 'not authentic')
        self._assert_refused(self._repack(backup, lambda r: (r / 'media' / 'extra.php').write_text('x')),
                             'not in the manifest')
        self._assert_refused(self._repack(backup, lambda r: (r / 'metadata.json').unlink()), 'missing')

    def test_unencrypted_archive_without_manifest_refused(self):
        self.synthetic_data()
        backup = self.backup(encrypt=False)
        legacy = self._repack(backup, lambda r: (r / 'manifest.json').unlink())
        self._assert_refused(legacy, 'no integrity manifest')
        with self.assertRaisesRegex(CommandError, 'allow-unverified'):
            call_command('restore', str(legacy), '--force', '--skip-media', stdout=io.StringIO())

    def test_backups_are_encrypted_by_default(self):
        self.synthetic_data()
        backup = self.backup()
        data = backup.read_bytes()
        self.assertTrue(data.startswith(b'CS0RBA1\n'))               # streamed AES-256-GCM (59.22), not a tar
        self.assertNotIn(b'SQLite format 3', data)
        for s in (TOKEN, TOKEN2, PW, PERSONAL):
            self.assertNotIn(s.encode(), data)


class ManifestUnitTests(TestCase):
    def test_manifest_round_trip_and_key_binding(self):
        root = Path(tempfile.mkdtemp(prefix='cs0r-manifest-'))
        self.addCleanup(shutil.rmtree, root, True)
        (root / 'database.sql').write_bytes(b'db')
        (root / 'media').mkdir()
        (root / 'media' / 'a.txt').write_text('a')
        backup_integrity.write(root)
        self.assertEqual(backup_integrity.verify(root)['files'], 2)
        from vault.encryption import using_master_keys
        with using_master_keys(os.urandom(32)):
            with self.assertRaisesRegex(backup_integrity.BackupIntegrityError, 'not authentic'):
                backup_integrity.verify(root)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FinalizeTests(_Base, TestCase):
    """151.18 finalize: legacy reads off after a passing complete verification; reversible."""

    def test_refused_before_the_migration_is_complete(self):
        self.legacy_data(1)
        with self.assertRaisesRegex(mt.MigrationRefused, 'legacy format remain'):
            mt.finalize(label='test')
        self.assertFalse(mt.finalized())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_migration_finalize_refused').exists())

    def test_finalize_refuses_legacy_values_and_is_reversible(self):
        self.legacy_data(2)
        self.migrate_all()
        with self.assertRaisesRegex(mt.MigrationRefused, 'verification'):
            mt.finalize(label='test')
        self.assertTrue(mt.verify(label='test').report['complete'])
        run = mt.finalize(label='test')
        self.assertEqual(run.stage, 'finalize')
        self.assertTrue(mt.finalized())
        self.assertEqual(mt.next_step()[0], 'done')
        self.assert_values()                                   # v3 values still read
        # A legacy row brought back (an old backup row, or a substituted ciphertext) no longer opens.
        e = self.entries[0]
        copy = VaultLegacyCiphertext.objects.get(record_uuid=e.record_uuid, purpose='password').value
        Password._base_manager.filter(pk=e.pk).update(crypto_version=2, encrypted_password=copy)
        with self.assertRaises(EncryptionDowngradeError):
            self.fresh(e).get_password()
        aad = AuditShipTarget._meta.get_field('token').row_aad(self.ship.pk)
        AuditShipTarget.objects.filter(pk=self.ship.pk).update(token=sf.seal(TOKEN, aad))
        self.assertNotEqual(AuditShipTarget.objects.get(pk=self.ship.pk).token, TOKEN)   # stays sealed
        # The pending TOTP secret in a session (enc2$, not a column) is never refused.
        self.assertEqual(sf.unseal(sf.seal('JBSWY3DP', 'accounts.session.totp_secret'),
                                   'accounts.session.totp_secret'), 'JBSWY3DP')
        with self.assertRaisesRegex(mt.MigrationRefused, 'finalized'):
            mt.rollback(label='test')
        # Reversal: legacy values read again; nothing was deleted.
        mt.unfinalize(label='test')
        self.assertFalse(mt.finalized())
        self.assertEqual(self.fresh(e).get_password(), f'{PW}-0')
        self.assertEqual(AuditShipTarget.objects.get(pk=self.ship.pk).token, TOKEN)
        self.assertTrue(VaultLegacyCiphertext.objects.exists())
        events = set(AuditLog.objects.filter(object_type=mt.AUDIT_OBJECT_TYPE)
                     .values_list('extra_data__event', flat=True))
        self.assertTrue({'vault_migration_finalize', 'vault_migration_unfinalize'} <= events)

    def test_page_needs_step_up_and_typed_word(self):
        self.legacy_data(1)
        self.migrate_all()
        mt.verify(label='test')
        admin = User.objects.create_superuser('fin-admin', 'f@example.test', 'fin-admin-pw')
        c = Client()
        c.force_login(admin)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        url = reverse('vault:migration')
        c.post(url, {'action': 'finalize', 'confirm_word': 'FINALIZE'})
        self.assertFalse(mt.finalized())                       # identity not confirmed
        c.post(url, {'action': 'finalize', 'confirm_word': 'nope', 'confirm_password': 'fin-admin-pw'})
        self.assertFalse(mt.finalized())
        resp = c.post(url, {'action': 'finalize', 'confirm_word': 'FINALIZE', 'confirm_password': 'fin-admin-pw'},
                      follow=True)
        self.assertTrue(mt.finalized(), [str(m) for m in resp.context['messages']])
        page = c.get(url)
        self.assertContains(page, 'UNFINALIZE')
        c.post(url, {'action': 'unfinalize', 'confirm_word': 'UNFINALIZE', 'confirm_password': 'fin-admin-pw'})
        self.assertFalse(mt.finalized())

    def test_console(self):
        self.legacy_data(1)
        self.migrate_all()
        mt.verify(label='test')
        with self.assertRaisesRegex(CommandError, '--yes'):
            call_command('vault_migrate', 'finalize', stdout=io.StringIO())
        out = io.StringIO()
        call_command('vault_migrate', 'finalize', '--yes', stdout=out)
        self.assertTrue(mt.finalized())
        call_command('vault_migrate', 'unfinalize', '--yes', stdout=out)
        self.assertFalse(mt.finalized())
        self.assert_no_secrets(out.getvalue())


class RestoreCheckGuardTests(TestCase):
    def test_check_command_refuses_the_live_settings(self):
        with self.assertRaisesRegex(CommandError, 'only the vault restore test'):
            call_command('vault_restore_check', stdout=io.StringIO())
        self.assertFalse(VaultMigrationRun.objects.filter(stage='restore_test').exists())
        self.assertIsNotNone(connection)
