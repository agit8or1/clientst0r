"""Legacy-to-envelope migration tooling (151.18) and integration secrets on the
root-derived key (151.21).

Real root key file in a private temp directory, real AES-GCM / HKDF, real models
and the SQLite test database. The engine is not patched; ``jobs._FAULT_HOOK``
only simulates a runner dying or a record being edited at a chosen item.
"""
import io
import json
import os
import shutil
import tempfile
import threading
import uuid
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from audit.models import AuditLog, AuditShipTarget
from vault import keystore as ks
from vault import migration_tools as mt
from vault import secret_fields as sf
from vault import secret_fields_v3 as v3
from vault.crypto import CRYPTO_VERSION_ENVELOPE, is_v3, jobs, keys
from vault.models import Password, PersonalVault
from vault.models_envelope import VaultCustomerKey, VaultDataKey
from vault.models_keystore import VaultCryptoState, VaultRecoveryVerification
from vault.models_rotation import VaultKeyRotationJob, VaultLegacyCiphertext, VaultMigrationRun
from vault.tests_envelope import LICENSE, NOTES, PERSONAL, PW, TOTP, _RootKeyMixin
from vault.tests_extension_gate import TEST_MIDDLEWARE

TOKEN = 'hec-token-Quiet-Otter-4471'
TOKEN2 = 'hec-token-Bright-Lynx-9902'
PEM = '-----BEGIN PRIVATE KEY-----\nMC4CAQAwBQYDK2VwBCIEIMigr8tion-test-key-0042\n-----END PRIVATE KEY-----\n'


class SimulatedCrash(BaseException):
    """The runner process dies: not an Exception, so the engine does not handle it."""


class _Base(_RootKeyMixin):
    writes_on = False   # an install before the migration: everything legacy

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, jobs, '_FAULT_HOOK', None)
        self.backups = Path(tempfile.mkdtemp(prefix='cs0r-mig-backup-'))
        self.addCleanup(shutil.rmtree, self.backups, True)
        o = override_settings(VAULT_MIGRATION_BACKUP_DIR=str(self.backups))
        o.enable()
        self.addCleanup(o.disable)
        f = ks.load(use_cache=False)
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=f.kids(),
                                                 fingerprints=f.fingerprints(), by_label='test')

    # --- fixtures -------------------------------------------------------
    def make_backup(self, restore_tested=True):
        p = self.backups / 'clientst0r_backup_20261215_010000.tar.gz.enc'
        p.write_bytes(b'not a real backup, but a real file')
        if restore_tested:
            # The preflight needs a passing restore test of this file. The real
            # restore test (a real backup restored into a temporary database) is
            # exercised in vault.tests_restore_test; here only its record.
            VaultMigrationRun.objects.create(stage='restore_test', ok=True, by_label='test',
                                             backup={'kind': 'file', 'name': p.name, 'sha256': mt._sha256(p)})
        return p

    def legacy_data(self, n=3):
        self.entries = [self.new_entry(title=f'E{i}', password=f'{PW}-{i}') for i in range(n)]
        self.other = self.new_entry(org=self.org2, title='Other', password=f'{PW}-other')
        pv = PersonalVault(user=self.user, title='mine')
        pv.set_content(PERSONAL)
        pv.save()
        self.pv = pv
        self.ship = AuditShipTarget.objects.create(name='collector', kind='https', url='https://logs.example/',
                                                   token=TOKEN)
        self.ship2 = AuditShipTarget.objects.create(name='collector 2', kind='https', url='https://logs2.example/',
                                                    token=TOKEN2)
        for e in self.entries + [self.other]:
            self.assertEqual(e.crypto_version, 2)
        self.assertTrue(self.raw_ship(self.ship).startswith('enc2$'))

    def raw_ship(self, row):
        return self.raw(AuditShipTarget._meta.db_table, 'token', row.pk)

    def snapshot(self):
        """Every stored secret column, raw, plus the key/legacy tables."""
        out = {}
        for model in (Password, PersonalVault):
            cols = [c for c, _ in jobs._record_columns(model)]
            for pk, raw in jobs._raw_columns(model, list(model._base_manager.values_list('pk', flat=True))).items():
                out[(model.__name__, pk)] = tuple(raw[c] for c in cols)
            for pk, cv in model._base_manager.values_list('pk', 'crypto_version'):
                out[(model.__name__, pk, 'cv')] = cv
        qn = connection.ops.quote_name
        for model, field in v3.iter_fields():
            with connection.cursor() as cur:
                cur.execute(f'SELECT {qn(model._meta.pk.column)}, {qn(field.column)} FROM {qn(model._meta.db_table)}')
                for pk, val in cur.fetchall():
                    out[(v3.field_label(model, field), str(pk))] = val
        out['legacy_ct'] = VaultLegacyCiphertext.objects.count()
        out['dek'] = VaultDataKey.objects.count()
        out['kek'] = VaultCustomerKey.objects.count()
        st = VaultCryptoState.load()
        out['switches'] = (st.envelope_writes, st.field_writes)
        return out

    def assert_values(self):
        keys.clear_caches()
        for i, e in enumerate(self.entries):
            q = self.fresh(e)
            self.assertEqual(q.get_password(), f'{PW}-{i}')
            self.assertEqual(q.get_secure_notes(), NOTES)
            self.assertEqual(q.get_otp_secret(), TOTP)
            self.assertEqual(q.get_license_key(), LICENSE)
        self.assertEqual(self.fresh(self.other).get_password(), f'{PW}-other')
        self.assertEqual(self.fresh(self.pv).get_content(), PERSONAL)
        self.assertEqual(AuditShipTarget.objects.get(pk=self.ship.pk).token, TOKEN)
        self.assertEqual(AuditShipTarget.objects.get(pk=self.ship2.pk).token, TOKEN2)

    def secret_strings(self):
        return [PW, NOTES, TOTP, LICENSE, PERSONAL, TOKEN, TOKEN2] + self.key_secret_forms()

    def assert_no_secrets(self, text):
        for s in self.secret_strings():
            self.assertNotIn(s, text)

    def prepared(self):
        """Preflight + dry run, passing."""
        self.make_backup()
        pre = mt.preflight(label='test')
        self.assertTrue(pre.ok, pre.report.get('problems'))
        dry = mt.start_dry_run(label='test', run_seconds=60)
        self.assertTrue(dry.ok, dry.report)
        return pre, dry

    def migrate_all(self):
        self.prepared()
        run = mt.start_migration(label='test')
        run = mt.drive_jobs(run, max_seconds=120)
        self.assertTrue(run.ok, run.report)
        return run


class NothingWithoutStartTests(_Base, TestCase):

    def test_preflight_dry_run_and_scheduler_change_no_data(self):
        self.legacy_data()
        before = self.snapshot()
        self.prepared()
        jobs.tick(max_seconds=10)   # the scheduler finds nothing started that writes
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(VaultKeyRotationJob.objects.filter(dry_run=False).exists())
        self.assertEqual(mt.next_step()[0], 'run')
        self.assert_values()

    def test_dry_run_writes_nothing_and_reports_counts(self):
        self.legacy_data(4)
        self.make_backup()
        self.assertTrue(mt.preflight(label='test').ok)
        before = self.snapshot()
        dry = mt.start_dry_run(label='test', run_seconds=60)
        self.assertTrue(dry.ok)
        self.assertEqual(self.snapshot(), before)
        # 4 + 1 Password, 1 PersonalVault, 2 ship target tokens (plus any other secret column with data)
        self.assertGreaterEqual(dry.report['processed'], 8)
        self.assertEqual(dry.report['failed'], 0)
        self.assertTrue(all(j.dry_run for j in VaultKeyRotationJob.objects.all()))

    def test_switches_stay_off_until_the_migration_starts(self):
        self.legacy_data(1)
        self.prepared()
        st = VaultCryptoState.load()
        self.assertEqual((st.envelope_writes, st.field_writes), (False, False))
        self.assertFalse(v3.writes_enabled())
        AuditShipTarget.objects.create(name='new', kind='https', url='https://n.example/', token='fresh-token-x')
        self.assertTrue(self.raw_ship(AuditShipTarget.objects.get(name='new')).startswith('enc2$'))


class RefusalTests(_Base, TestCase):

    def test_run_refused_without_preflight_or_dry_run(self):
        self.legacy_data(1)
        before = self.snapshot()
        with self.assertRaises(mt.MigrationRefused):
            mt.start_migration(label='test')
        with self.assertRaises(mt.MigrationRefused):
            mt.start_dry_run(label='test')
        self.make_backup()
        self.assertTrue(mt.preflight(label='test').ok)
        with self.assertRaises(mt.MigrationRefused) as cm:
            mt.start_migration(label='test')
        self.assertIn('dry run', str(cm.exception))
        with self.assertRaises(mt.MigrationRefused):
            mt.enable_writes(label='test')
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_migration_run_refused').exists())

    def test_preflight_fails_without_fresh_backup_or_kit(self):
        self.legacy_data(1)
        run = mt.preflight(label='test')
        self.assertFalse(run.ok)
        self.assertTrue(any('backup' in p for p in run.report['problems']))
        old = self.make_backup()
        os.utime(old, (1_000_000_000, 1_000_000_000))
        self.assertFalse(mt.preflight(label='test').ok)
        self.make_backup(restore_tested=False).write_bytes(b'another backup, never restore-tested')
        run = mt.preflight(label='test')
        self.assertFalse(run.ok)
        self.assertTrue(any('restore test' in p for p in run.report['problems']))
        self.make_backup()
        VaultRecoveryVerification.objects.all().delete()
        run = mt.preflight(label='test')
        self.assertFalse(run.ok)
        self.assertTrue(any('recovery kit' in p for p in run.report['problems']))

    def test_missing_root_key_refuses_without_touching_data(self):
        self.legacy_data(2)
        self.prepared()
        before = self.snapshot()
        os.remove(self.keypath)
        ks.clear_cache()
        keys.clear_caches()
        with self.assertRaises(mt.MigrationRefused):
            mt.start_migration(label='test')
        self.assertFalse(mt.preflight(label='test').ok)
        self.assertEqual(self.snapshot(), before)

    def test_invalid_root_key_refuses_without_touching_data(self):
        self.legacy_data(2)
        self.prepared()
        before = self.snapshot()
        os.remove(self.keypath)
        ks.write_new_file(self.keypath, ks.new_key_file())   # a different key under the recorded kid
        ks.clear_cache()
        keys.clear_caches()
        with self.assertRaises(mt.MigrationRefused):
            mt.start_migration(label='test')
        with self.assertRaises(v3.FieldWritesRefused):
            v3.enable_writes(actor='test')
        self.assertEqual(self.snapshot(), before)

    def test_root_key_lost_mid_run_fails_closed(self):
        self.legacy_data(3)
        self.prepared()
        run = mt.start_migration(label='test')
        os.remove(self.keypath)
        ks.clear_cache()
        keys.clear_caches()
        before = self.snapshot()
        mt.drive_jobs(run, max_seconds=30)
        self.assertEqual(self.snapshot(), before)   # every item failed in preparation; nothing written
        run.refresh_from_db()
        self.assertIsNot(run.ok, True)


class MigrationTests(_Base, TestCase):

    def test_full_migration_round_trips_every_value(self):
        self.legacy_data(3)
        plaintexts_before = {e.pk: jobs.record_plaintexts(self.fresh(e), jobs._raw_columns(Password, [e.pk])[e.pk])
                             for e in self.entries}
        self.migrate_all()
        for e in self.entries + [self.other]:
            q = self.fresh(e)
            self.assertEqual(q.crypto_version, CRYPTO_VERSION_ENVELOPE)
            self.assertTrue(is_v3(q.encrypted_password))
        for e in self.entries:
            q = self.fresh(e)
            self.assertEqual(jobs.record_plaintexts(q, jobs._raw_columns(Password, [e.pk])[e.pk]),
                             plaintexts_before[e.pk])   # identical bytes
        self.assertEqual(self.fresh(self.pv).crypto_version, CRYPTO_VERSION_ENVELOPE)
        raw = self.raw_ship(self.ship)
        self.assertTrue(raw.startswith(f'enc3${v3.active_kid()}$'))
        self.assert_values()
        st = VaultCryptoState.load()
        self.assertEqual((st.envelope_writes, st.field_writes), (True, True))
        ver = mt.verify(label='test')
        self.assertTrue(ver.ok)
        self.assertTrue(ver.report['complete'])
        self.assertEqual(mt.next_step()[0], 'finalize')
        # new writes now use the root key too
        t = AuditShipTarget.objects.create(name='after', kind='https', url='https://a.example/', token='after-token')
        self.assertTrue(self.raw_ship(t).startswith('enc3$'))
        self.assertEqual(AuditShipTarget.objects.get(pk=t.pk).token, 'after-token')

    def test_legacy_and_v3_records_read_side_by_side(self):
        self.legacy_data(4)
        self.prepared()
        run = mt.start_migration(label='test', batch_size=1)
        job = VaultKeyRotationJob.objects.get(pk__in=run.job_ids, kind='legacy_to_v3', organization=self.org)
        jobs.run_job(job.pk, max_batches=2)
        versions = sorted(self.fresh(e).crypto_version for e in self.entries)
        self.assertEqual(versions, [2, 2, 3, 3])
        self.assert_values()

    def test_rerun_is_idempotent(self):
        self.legacy_data(2)
        self.migrate_all()
        snap = self.snapshot()
        self.assertEqual(mt.record_scopes(), [])
        self.assertEqual(mt.field_targets(), [])
        self.make_backup()
        self.assertTrue(mt.preflight(label='test').ok)
        dry = mt.start_dry_run(label='test', run_seconds=30)
        self.assertTrue(dry.ok)
        run = mt.start_migration(label='test')
        self.assertEqual(run.job_ids, [])
        self.assertEqual(self.snapshot(), snap)

    def test_pause_resume_cancel(self):
        self.legacy_data(3)
        self.prepared()
        run = mt.start_migration(label='test', batch_size=1)
        self.assertTrue(mt.pause(label='test'))
        self.assertFalse(VaultKeyRotationJob.objects.filter(pk__in=run.job_ids, status='running').exists())
        mt.drive_jobs(run, max_seconds=10)   # paused jobs do not advance
        self.assertTrue(all(self.fresh(e).crypto_version == 2 for e in self.entries))
        mt.resume(label='test')
        job = VaultKeyRotationJob.objects.get(pk__in=run.job_ids, kind='legacy_to_v3', organization=self.org)
        jobs.run_job(job.pk, max_batches=1)
        cancelled = mt.cancel(label='test')
        self.assertTrue(cancelled)
        self.assertEqual(set(VaultKeyRotationJob.objects.filter(pk__in=run.job_ids).values_list('status', flat=True)),
                         {'cancelled'})
        run.refresh_from_db()
        self.assertFalse(run.ok)
        self.assert_values()   # what was converted stays readable, the rest is legacy and readable


class RollbackTests(_Base, TestCase):

    def test_rollback_restores_unchanged_and_keeps_edited_entries(self):
        self.legacy_data(3)
        legacy_raw = jobs._raw_columns(Password, [e.pk for e in self.entries])
        self.migrate_all()
        edited = self.fresh(self.entries[0])
        edited.set_password('Edited-after-migration-55!')
        edited.save()
        VaultKeyRotationJob.objects.filter(kind='legacy_to_v3').update(status='paused')
        with self.assertRaises(mt.MigrationRefused):   # refused while migration jobs are unfinished
            mt.rollback(label='test')
        VaultKeyRotationJob.objects.filter(kind='legacy_to_v3').update(status='complete')
        report = mt.rollback(label='test', dry_run=True)
        self.assertEqual(self.fresh(self.entries[1]).crypto_version, 3)   # dry run changed nothing
        self.assertEqual(report.report['records_kept_count'], 1)
        run = mt.rollback(label='test')
        self.assertFalse(run.ok)   # one entry stays on v3, listed
        self.assertEqual([k['ref'] for k in run.report['records_kept']], [str(edited.record_uuid)])
        for e in self.entries[1:]:
            q = self.fresh(e)
            self.assertEqual(q.crypto_version, 2)
            self.assertEqual(jobs._raw_columns(Password, [e.pk])[e.pk], legacy_raw[e.pk])
        self.assertEqual(self.fresh(self.entries[0]).get_password(), 'Edited-after-migration-55!')
        self.assertEqual(self.fresh(self.entries[1]).get_password(), f'{PW}-1')
        self.assertTrue(self.raw_ship(self.ship).startswith('enc2$'))
        self.assertEqual(AuditShipTarget.objects.get(pk=self.ship.pk).token, TOKEN)
        st = VaultCryptoState.load()
        self.assertEqual((st.envelope_writes, st.field_writes), (False, False))
        self.assertEqual(self.fresh(self.pv).get_content(), PERSONAL)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_migration_rollback').exists())


class ConcurrencyTests(_Base, TestCase):

    def _field_job(self, run):
        label = v3.field_label(AuditShipTarget, AuditShipTarget._meta.get_field('token'))
        return VaultKeyRotationJob.objects.get(pk__in=run.job_ids, target=label)

    def test_second_runner_cannot_take_a_held_job(self):
        self.legacy_data(2)
        self.prepared()
        run = mt.start_migration(label='test', fields=True, records=False)
        job = self._field_job(run)
        self.assertTrue(jobs._claim(job.pk, 'a' * 32, jobs.STALE_SECONDS))
        self.assertIsNone(jobs.run_job(job.pk, token='b' * 32))
        self.assertTrue(self.raw_ship(self.ship).startswith('enc2$'))
        out = jobs.run_job(job.pk, token='b' * 32, stale_seconds=0)   # the holder went stale
        self.assertEqual(out.status, 'complete')
        with self.assertRaises(jobs.ClaimLost):
            jobs._check_claim(job.pk, 'a' * 32)

    def test_killed_runner_resumes_without_half_writes(self):
        self.legacy_data(1)
        for i in range(4):
            AuditShipTarget.objects.create(name=f'x{i}', kind='https', url='https://x.example/', token=f'tok-{i}-zz')
        self.prepared()
        run = mt.start_migration(label='test', fields=True, records=False, batch_size=10)
        job = self._field_job(run)

        def die(stage, j, index):
            if stage == 'apply' and j.pk == job.pk and index == 2:
                raise SimulatedCrash()
        jobs._FAULT_HOOK = die
        with self.assertRaises(SimulatedCrash):
            jobs.run_job(job.pk)
        jobs._FAULT_HOOK = None
        # the batch transaction rolled back: nothing of it is half-written
        self.assertEqual(sum(1 for t in AuditShipTarget.objects.all() if self.raw_ship(t).startswith('enc3$')), 0)
        self.assertIsNone(jobs.run_job(job.pk))   # the dead runner's claim is still fresh
        out = jobs.run_job(job.pk, stale_seconds=0)
        self.assertEqual((out.status, out.failed_count), ('complete', 0))
        for t in AuditShipTarget.objects.all():
            self.assertTrue(self.raw_ship(t).startswith('enc3$'))
        for i in range(4):
            self.assertEqual(AuditShipTarget.objects.get(name=f'x{i}').token, f'tok-{i}-zz')

    def test_value_edited_during_migration_is_retried_never_overwritten(self):
        self.legacy_data(1)
        self.prepared()
        run = mt.start_migration(label='test', fields=True, records=False)
        job = self._field_job(run)
        target = self.ship

        def edit(stage, j, index):
            if stage == 'apply' and j.pk == job.pk and index == 0:
                jobs._FAULT_HOOK = None
                t = AuditShipTarget.objects.get(pk=target.pk)
                t.token = 'edited-meanwhile-token'
                t.save()
        jobs._FAULT_HOOK = edit
        out = jobs.run_job(job.pk)
        self.assertEqual(out.status, 'complete')
        self.assertGreaterEqual(out.conflicts, 0)
        self.assertEqual(AuditShipTarget.objects.get(pk=target.pk).token, 'edited-meanwhile-token')
        self.assertEqual(AuditShipTarget.objects.get(pk=self.ship2.pk).token, TOKEN2)

    def test_record_edited_during_migration_is_retried(self):
        self.legacy_data(2)
        self.prepared()
        run = mt.start_migration(label='test', records=True, fields=False)
        job = VaultKeyRotationJob.objects.get(pk__in=run.job_ids, organization=self.org)
        first = self.entries[0]

        def edit(stage, j, index):
            if stage == 'apply' and j.pk == job.pk and index == 0:
                jobs._FAULT_HOOK = None
                from vault.encryption_v2 import encrypt_password
                with connection.cursor() as cur:   # another worker's legacy-format write of a new value
                    cur.execute('UPDATE passwords SET encrypted_password = %s WHERE id = %s',
                                [encrypt_password('Changed-mid-run-77!', org_id=self.org.pk, password_id=None),
                                 first.pk])
        jobs._FAULT_HOOK = edit
        out = jobs.run_job(job.pk)
        self.assertEqual(out.status, 'complete')
        self.assertGreaterEqual(out.conflicts, 1)
        q = self.fresh(first)
        self.assertEqual(q.crypto_version, 3)
        self.assertEqual(q.get_password(), 'Changed-mid-run-77!')


class ConcurrentFieldRunnerTests(_RootKeyMixin, TransactionTestCase):
    """Two runners in separate threads on one fields_to_v3 job (file SQLite):
    every value is converted exactly once and reads back."""
    serialized_rollback = True
    writes_on = False

    def test_two_runners(self):
        f = ks.load(use_cache=False)
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=f.kids(),
                                                 fingerprints=f.fingerprints(), by_label='test')
        rows = [AuditShipTarget.objects.create(name=f'c{i}', kind='https', url='https://c.example/',
                                               token=f'conc-{i}-token') for i in range(30)]
        VaultCryptoState.objects.filter(pk=1).update(field_writes=True)
        label = v3.field_label(AuditShipTarget, AuditShipTarget._meta.get_field('token'))
        job = jobs.create_job('fields_to_v3', target=label, batch_size=4, label='test')
        jobs.start_job(job, label='test')
        errors = []
        barrier = threading.Barrier(2)

        def runner(tag):
            try:
                barrier.wait()
                while True:
                    jobs.run_job(job.pk, token=tag * 32, max_batches=1, stale_seconds=3600)
                    if VaultKeyRotationJob.objects.get(pk=job.pk).status not in ('running', 'verifying'):
                        break
            except Exception as e:   # pragma: no cover - surfaced below
                errors.append(repr(e))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=runner, args=(t,)) for t in 'ab']
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        job.refresh_from_db()
        self.assertEqual((job.status, job.processed, job.failed_count), ('complete', 30, 0))
        for i, r in enumerate(rows):
            self.assertEqual(AuditShipTarget.objects.get(pk=r.pk).token, f'conc-{i}-token')


class SecretFieldsV3Tests(_Base, TestCase):

    def test_uuid_bind_row_column_migrates_and_reads(self):
        from connect.models import Connection, ConnectionKey
        c = Connection.objects.create(direction='outbound', state='active', remote_app_type='rem0te',
                                      remote_installation_id='mig', base_url='https://peer.example/')
        rows = []
        for i in range(3):
            k = ConnectionKey(connection=c, kid=f'kid{i}', public_jwk={})
            k.set_private_pem(PEM + str(i))
            k.save()
            rows.append(k)
        self.legacy_data(1)
        self.migrate_all()
        for i, k in enumerate(rows):
            k = ConnectionKey.objects.get(pk=k.pk)
            self.assertTrue(k.private_key.startswith('enc3$'))
            self.assertEqual(k.private_pem(), PEM + str(i))
        # bound to its row: a value copied to another row does not open
        a, b = (ConnectionKey.objects.get(pk=rows[0].pk), ConnectionKey.objects.get(pk=rows[1].pk))
        b.private_key = a.private_key
        with self.assertRaises(sf.SecretFieldError):
            b.private_pem()

    def test_enc3_value_with_missing_key_fails_closed(self):
        self.legacy_data(1)
        self.migrate_all()
        raw = self.raw_ship(self.ship)
        os.remove(self.keypath)
        ks.clear_cache()
        keys.clear_caches()
        with self.assertRaises(v3.FieldKeyUnavailable):
            sf.unseal(raw, 'audit.AuditShipTarget.token')
        # the transparent field keeps the ciphertext instead of guessing or blanking it
        self.assertEqual(AuditShipTarget.objects.get(pk=self.ship.pk).token, raw)

    def test_writes_off_refused_while_enc3_values_exist(self):
        self.legacy_data(1)
        self.migrate_all()
        with self.assertRaises(v3.FieldWritesRefused):
            v3.disable_writes(actor='test')
        self.assertTrue(v3.writes_enabled())

    def test_check_secrets_storage_and_rotate_key_with_enc3(self):
        self.legacy_data(1)
        self.migrate_all()
        raw = self.raw_ship(self.ship)
        out = io.StringIO()
        try:
            call_command('check_secrets_storage', stdout=out)
        except SystemExit:
            pass
        self.assertFalse([line for line in out.getvalue().splitlines()
                          if 'PLAINTEXT' in line and 'AuditShipTarget.token' in line])
        self.assertIn('under the root-derived key', out.getvalue())
        call_command('rotate_encryption_key', '--dry-run', stdout=io.StringIO())
        call_command('rotate_encryption_key', stdout=io.StringIO())
        self.assertEqual(self.raw_ship(self.ship), raw)   # never rewritten to enc2$
        os.remove(self.keypath)
        ks.clear_cache()
        out = io.StringIO()
        with self.assertRaises(SystemExit):
            call_command('check_secrets_storage', stdout=out)
        self.assertIn('root key the vault root key file does not hold', out.getvalue())


class CommandTests(_Base, TestCase):

    def test_steps_from_the_console_without_secrets_in_output(self):
        self.legacy_data(2)
        self.make_backup()
        out = io.StringIO()
        call_command('vault_migrate', 'status', stdout=out)
        call_command('vault_migrate', 'preflight', stdout=out)
        call_command('vault_migrate', 'dry-run', '--run-seconds', '60', stdout=out)
        with self.assertRaises(CommandError):
            call_command('vault_migrate', 'run', stdout=out)   # no --yes
        self.assertEqual(self.fresh(self.entries[0]).crypto_version, 2)
        call_command('vault_migrate', 'run', '--yes', stdout=out)
        call_command('vault_migrate', 'run-jobs', '--max-seconds', '60', stdout=out)
        call_command('vault_migrate', 'verify', stdout=out)
        call_command('vault_migrate', 'status', '--json', stdout=out)
        call_command('vault_migrate', 'rollback', '--dry-run', stdout=out)
        self.assert_no_secrets(out.getvalue())
        self.assertEqual(self.fresh(self.entries[0]).crypto_version, 3)
        self.assert_values()

    def test_preflight_failure_is_an_error(self):
        self.legacy_data(1)
        with self.assertRaises(CommandError):
            call_command('vault_migrate', 'preflight', stdout=io.StringIO())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ViewTests(_Base, TestCase):

    def login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('mig-admin', 'a@example.test', 'mig-admin-pw')
        self.url = reverse('vault:migration')

    def test_page_shows_counts_without_secrets(self):
        self.legacy_data(2)
        resp = self.login(self.admin).get(self.url)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('Vault migration', body)
        self.assert_no_secrets(body)
        self.migrate_all()
        body = self.login(self.admin).get(self.url).content.decode()
        self.assert_no_secrets(body)

    def test_member_refused(self):
        member = User.objects.create_user('mig-member', 'm@example.test', 'mig-pw-123!')
        Membership.objects.create(user=member, organization=self.org, role=Role.READONLY, is_active=True)
        c = self.login(member)
        self.assertEqual(c.get(self.url).status_code, 403)
        self.assertEqual(c.post(self.url, {'action': 'preflight'}).status_code, 403)
        self.assertFalse(VaultMigrationRun.objects.exists())

    def test_steps_need_step_up_and_typed_confirmation(self):
        self.legacy_data(1)
        self.make_backup()
        c = self.login(self.admin)
        c.post(self.url, {'action': 'preflight'})
        self.assertFalse(VaultMigrationRun.objects.filter(stage='preflight').exists())   # identity not confirmed
        c.post(self.url, {'action': 'preflight', 'confirm_password': 'mig-admin-pw'})
        self.assertTrue(VaultMigrationRun.objects.get(stage='preflight').ok)
        c.post(self.url, {'action': 'dry_run'})
        dry = VaultMigrationRun.objects.get(stage='dry_run')
        jobs.tick(max_seconds=20)   # the scheduler runs the dry run
        self.assertTrue(mt.refresh_run(dry).ok)
        c.post(self.url, {'action': 'run', 'confirm_word': 'nope'})
        self.assertFalse(VaultMigrationRun.objects.filter(stage='run').exists())
        self.assertEqual(self.fresh(self.entries[0]).crypto_version, 2)
        c.post(self.url, {'action': 'run', 'confirm_word': 'MIGRATE'})
        run = VaultMigrationRun.objects.get(stage='run')
        self.assertEqual(self.fresh(self.entries[0]).crypto_version, 2)   # the request runs no batch
        jobs.tick(max_seconds=20)
        self.assertTrue(mt.refresh_run(run).ok)
        self.assertEqual(self.fresh(self.entries[0]).crypto_version, 3)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_migration_run', user=self.admin).exists())
