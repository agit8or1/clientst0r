"""Key rotation and re-encryption jobs (roadmap 151.10, WP-05b).

Real root key file in a private temp directory, real AES-GCM / HKDF from
``cryptography``, real vault models and the real SQLite test database. The job
engine is not patched; the only instrumentation is ``jobs._FAULT_HOOK``, which
simulates a process dying at a chosen item.
"""
import io
import os
import time
import unittest
import json
import threading
import uuid
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization, ScheduledTask
from vault import keystore as ks
from vault.crypto import CRYPTO_VERSION_ENVELOPE, envelope, is_v3, jobs, keys
from vault.models import Password, PersonalVault
from vault.models_envelope import VaultCustomerKey, VaultDataKey
from vault.models_keystore import VaultCryptoState, VaultRecoveryVerification, VaultRootKeyRef
from vault.models_rotation import VaultKeyRotationJob, VaultLegacyCiphertext
from vault.tests_envelope import LICENSE, NOTES, PERSONAL, PW, TOTP, _RootKeyMixin
from vault.tests_extension_gate import TEST_MIDDLEWARE

OTPAUTH = 'otpauth://totp/Example:ops?secret=JBSWY3DPEHPK3PXP&issuer=Example'


class SimulatedCrash(BaseException):
    """Stands in for the process being killed: not an Exception, so nothing in
    the engine handles it and the runner's claim stays behind."""


class _Base(_RootKeyMixin):

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, jobs, '_FAULT_HOOK', None)
        self.verify_kit()

    def verify_kit(self):
        f = ks.load(use_cache=False)
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=f.kids(),
                                                 fingerprints=f.fingerprints(), by_label='test')

    def entries(self, n, org=None):
        return [self.new_entry(org=org, title=f'Entry {i}', password=f'{PW}-{i}') for i in range(n)]

    def assert_readable(self, entry, i=None):
        q = self.fresh(entry)
        self.assertEqual(q.get_password(), PW if i is None else f'{PW}-{i}')
        self.assertEqual(q.get_secure_notes(), NOTES)
        self.assertEqual(q.get_otp_secret(), TOTP)
        self.assertEqual(q.get_license_key(), LICENSE)

    def rotate_root_file(self):
        planned = ks.plan_rotation(ks.load(use_cache=False))
        ks.replace_file(self.keypath, planned)
        ks.clear_cache()
        ks.record_refs(ks.load(), created_by='test')
        self.verify_kit()
        return planned.active()['kid']

    def run_to_end(self, job, **kw):
        jobs.start_job(job, label='test')
        out = jobs.run_job(job.pk, **kw)
        job.refresh_from_db()
        return out

    def secret_strings(self):
        return [PW, NOTES, TOTP, LICENSE, PERSONAL, 'JBSWY3DPEHPK3PXP'] + self.key_secret_forms()

    def assert_no_secrets(self, text):
        for s in self.secret_strings():
            self.assertNotIn(s, text)


class RootRewrapTests(_Base, TestCase):

    def test_root_rotation_rewraps_every_customer_key_and_deletes_none(self):
        a = self.entries(3)
        b = self.entries(2, org=self.org2)
        pv = PersonalVault(user=self.user, title='mine')
        pv.set_content(PERSONAL)
        pv.save()
        before = VaultCustomerKey.objects.count()
        self.assertEqual(before, 3)
        new_kid = self.rotate_root_file()
        self.assertEqual(new_kid, 'r2')
        job = jobs.create_job('root_rewrap', label='test')
        self.assertEqual((job.status, job.total), ('pending', 3))
        self.run_to_end(job)
        self.assertEqual(job.status, 'complete')
        self.assertIsNotNone(job.verified_at)
        self.assertEqual((job.processed, job.failed_count, job.new_kid, job.old_kid), (3, 0, 'r2', 'r1'))
        self.assertEqual(set(VaultCustomerKey.objects.values_list('root_kid', flat=True)), {'r2'})
        self.assertEqual(VaultCustomerKey.objects.count(), before)
        keys.clear_caches()
        for i, e in enumerate(a):
            self.assert_readable(e, i)
        for i, e in enumerate(b):
            self.assert_readable(e, i)
        self.assertEqual(self.fresh(pv).get_content(), PERSONAL)
        # r1 is still in the file and in the database (decrypt-only), never removed
        self.assertEqual(ks.load(use_cache=False).get('r1')['status'], 'decrypt_only')
        self.assertTrue(VaultRootKeyRef.objects.filter(kid='r1').exists())

    def test_start_refused_without_a_verified_kit_for_the_new_key(self):
        self.entries(1)
        planned = ks.plan_rotation(ks.load(use_cache=False))
        ks.replace_file(self.keypath, planned)
        ks.clear_cache()
        ks.record_refs(ks.load(), created_by='test')
        job = jobs.create_job('root_rewrap', label='test')
        with self.assertRaisesRegex(jobs.RotationError, 'recovery kit'):
            jobs.start_job(job, label='test')
        job.refresh_from_db()
        self.assertEqual(job.status, 'pending')
        self.assertEqual(set(VaultCustomerKey.objects.values_list('root_kid', flat=True)), {'r1'})

    def test_retire_root_key_only_after_a_verified_rewrap(self):
        self.entries(1)
        self.rotate_root_file()
        with self.assertRaisesRegex(jobs.RotationError, 'still wrapped'):
            jobs.retire_root_kid('r1')
        with self.assertRaisesRegex(jobs.RotationError, 'active key'):
            jobs.retire_root_kid('r2')
        self.run_to_end(jobs.create_job('root_rewrap', label='test'))
        jobs.retire_root_kid('r1', label='test')
        ref = VaultRootKeyRef.objects.get(kid='r1')
        self.assertEqual(ref.status, 'retired')
        self.assertIsNotNone(ks.load(use_cache=False).get('r1'))   # the file still holds it
        self.assertTrue(AuditLog.objects.filter(object_type='vault_key',
                                                extra_data__event='vault_root_key_retire').exists())


class CustomerKekTests(_Base, TestCase):

    def test_customer_rotation_rewraps_record_keys_of_that_customer_only(self):
        a = self.entries(5)
        b = self.entries(2, org=self.org2)
        b_wrapped = list(VaultDataKey.objects.filter(customer_key__organization=self.org2)
                         .values_list('wrapped_key', flat=True))
        job = jobs.create_job('customer_kek', organization=self.org, label='test', batch_size=2)
        self.assertEqual(job.total, 5)
        self.run_to_end(job)
        self.assertEqual((job.status, job.processed, job.failed_count), ('complete', 5, 0))
        self.assertGreaterEqual(job.batches, 3)
        v1, v2 = VaultCustomerKey.objects.filter(organization=self.org).order_by('version')
        self.assertEqual((v1.status, v2.status, job.new_key_ref), ('decrypt_only', 'active', v2.pk))
        self.assertEqual(set(VaultDataKey.objects.filter(record_uuid__in=[e.record_uuid for e in a])
                             .values_list('customer_key_id', flat=True)), {v2.pk})
        self.assertEqual(b_wrapped, list(VaultDataKey.objects.filter(customer_key__organization=self.org2)
                                         .values_list('wrapped_key', flat=True)))
        keys.clear_caches()
        for i, e in enumerate(a):
            self.assert_readable(e, i)
        # new writes use the new customer key
        e = self.new_entry(title='after')
        self.assertEqual(VaultDataKey.objects.get(record_uuid=e.record_uuid).customer_key_id, v2.pk)

    def test_personal_vault_key_rotation(self):
        pv = PersonalVault(user=self.user, title='mine')
        pv.set_content(PERSONAL)
        pv.save()
        job = jobs.create_job('customer_kek', owner_user=self.user, label='test')
        self.run_to_end(job)
        self.assertEqual(job.status, 'complete')
        self.assertEqual(VaultCustomerKey.objects.filter(owner_user=self.user, status='active').get().version, 2)
        keys.clear_caches()
        self.assertEqual(self.fresh(pv).get_content(), PERSONAL)

    def test_retire_customer_key_rules(self):
        self.entries(2)
        v1 = VaultCustomerKey.objects.get(organization=self.org)
        with self.assertRaisesRegex(jobs.RotationError, 'active key'):
            jobs.retire_customer_key(v1.pk)
        job = jobs.create_job('customer_kek', organization=self.org, label='test')
        jobs.start_job(job, label='test')
        with self.assertRaisesRegex(jobs.RotationError, 'still wrapped'):
            jobs.retire_customer_key(v1.pk)
        jobs.run_job(job.pk)
        jobs.retire_customer_key(v1.pk, label='test')
        v1.refresh_from_db()
        self.assertEqual(v1.status, 'retired')
        self.assertEqual(VaultCustomerKey.objects.filter(organization=self.org).count(), 2)   # kept

    def test_one_unfinished_job_per_scope(self):
        self.entries(1)
        jobs.create_job('customer_kek', organization=self.org, label='test')
        with self.assertRaisesRegex(jobs.RotationError, 'not finished'):
            jobs.create_job('customer_kek', organization=self.org, label='test')
        jobs.create_job('customer_kek', organization=self.org2, label='test')   # another scope is fine

    def test_customer_without_keys_has_nothing_to_rotate(self):
        job = jobs.create_job('customer_kek', organization=self.org2, label='test')
        with self.assertRaisesRegex(jobs.RotationError, 'no envelope key'):
            jobs.start_job(job, label='test')


class CredentialDekTests(_Base, TestCase):

    def test_credential_rotation_reencrypts_every_field_under_a_new_dek(self):
        e = self.new_entry()
        other = self.new_entry(title='other')
        other_cols = (other.encrypted_password, other.otp_secret)
        job = jobs.create_job('credential_dek', record_uuid=e.record_uuid, label='test')
        self.run_to_end(job)
        self.assertEqual((job.status, job.processed, job.new_kid), ('complete', 1, 'v2'))
        q = self.fresh(e)
        for column in ('encrypted_password', 'encrypted_notes', 'otp_secret', 'license_key'):
            value = getattr(q, column)
            self.assertTrue(is_v3(value), column)
            self.assertEqual(envelope.decode(value)[0], 2, column)
        self.assert_readable(e)
        self.assertEqual(list(VaultDataKey.objects.filter(record_uuid=e.record_uuid).order_by('version')
                              .values_list('version', 'status')), [(1, 'decrypt_only'), (2, 'active')])
        o = self.fresh(other)
        self.assertEqual((o.encrypted_password, o.otp_secret), other_cols)
        # the old record key can now be retired, the active one cannot
        old, new = VaultDataKey.objects.filter(record_uuid=e.record_uuid).order_by('version')
        with self.assertRaisesRegex(jobs.RotationError, 'active record key'):
            jobs.retire_data_key(new.pk)
        jobs.retire_data_key(old.pk, label='test')
        self.assert_readable(e)

    def test_retire_refused_while_a_field_uses_the_dek(self):
        e = self.new_entry()
        row = VaultDataKey.objects.get(record_uuid=e.record_uuid)
        VaultDataKey.objects.filter(pk=row.pk).update(status='decrypt_only')
        with self.assertRaisesRegex(jobs.RotationError, 'still encrypted'):
            jobs.retire_data_key(row.pk)

    def test_legacy_entry_has_no_record_key_to_rotate(self):
        VaultCryptoState.objects.filter(pk=1).update(envelope_writes=False)
        e = self.new_entry()
        self.assertEqual(e.crypto_version, 2)
        job = jobs.create_job('credential_dek', record_uuid=e.record_uuid, label='test')
        with self.assertRaisesRegex(jobs.RotationError, 'legacy format'):
            jobs.start_job(job, label='test')


class LegacyToV3Tests(_Base, TestCase):
    writes_on = False

    def legacy_entry(self, title='Legacy', otp=TOTP):
        p = Password(organization=self.org, title=title, password_type='software_license')
        p.set_password(PW)
        p.set_secure_notes(NOTES)
        p.set_otp_secret(otp)
        p.license_key = LICENSE
        p.save()
        self.assertEqual(p.crypto_version, 2)
        return p

    def test_legacy_entries_become_v3_and_originals_are_kept_encrypted(self):
        plain = self.legacy_entry('one')
        uri = self.legacy_entry('two')
        Password.objects.filter(pk=uri.pk).update(otp_secret=OTPAUTH)   # an old plaintext import
        raw_before = self.raw('passwords', 'encrypted_password', plain.pk)
        job = jobs.create_job('legacy_to_v3', organization=self.org, label='test')
        with self.assertRaisesRegex(jobs.RotationError, 'writes are off'):
            jobs.start_job(job, label='test')
        VaultCryptoState.objects.filter(pk=1).update(envelope_writes=True)
        self.run_to_end(job)
        self.assertEqual((job.status, job.processed, job.failed_count), ('complete', 2, 0))
        q = self.fresh(plain)
        self.assertEqual(q.crypto_version, CRYPTO_VERSION_ENVELOPE)
        self.assert_readable(plain)
        self.assertEqual(self.fresh(uri).get_otp_secret(), OTPAUTH)
        self.assertTrue(self.raw('passwords', 'license_key', plain.pk).startswith('enc2$'))
        kept = VaultLegacyCiphertext.objects.get(record_uuid=plain.record_uuid, purpose='password')
        self.assertEqual(kept.value, raw_before)
        self.assertFalse(kept.reencoded)
        otp_kept = VaultLegacyCiphertext.objects.get(record_uuid=uri.record_uuid, purpose='totp_seed')
        self.assertTrue(otp_kept.reencoded)
        dump = json.dumps(list(VaultLegacyCiphertext.objects.values('value')))
        self.assertNotIn('otpauth://', dump)
        self.assert_no_secrets(dump)

    def test_unreadable_value_fails_that_item_only_and_reports_no_values(self):
        good = self.legacy_entry('good')
        bad = self.legacy_entry('bad')
        original = bad.encrypted_password
        Password.objects.filter(pk=bad.pk).update(encrypted_password='AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA')
        VaultCryptoState.objects.filter(pk=1).update(envelope_writes=True)
        job = jobs.create_job('legacy_to_v3', organization=self.org, label='test')
        self.run_to_end(job)
        self.assertEqual((job.status, job.processed, job.failed_count), ('failed', 1, 1))
        self.assertEqual(job.error_summary[0]['ref'], str(bad.record_uuid))
        self.assertEqual(set(job.error_summary[0]), {'ref', 'error'})
        self.assertEqual(self.fresh(bad).crypto_version, 2)   # untouched, original kept
        self.assertEqual(self.fresh(good).crypto_version, 3)
        self.assert_no_secrets(json.dumps(job.error_summary) + job.detail)
        # fixing the value and resuming retries only the failed item
        Password.objects.filter(pk=bad.pk).update(encrypted_password=original)
        jobs.start_job(job, label='test')
        jobs.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, 'complete')

    def test_dry_run_changes_nothing(self):
        e = self.legacy_entry()
        job = jobs.create_job('legacy_to_v3', organization=self.org, dry_run=True, label='test')
        self.run_to_end(job)
        self.assertEqual((job.status, job.processed), ('complete', 1))
        self.assertIn('dry run', job.detail)
        self.assertIsNone(job.verified_at)
        self.assertEqual(self.fresh(e).crypto_version, 2)
        self.assertFalse(VaultCustomerKey.objects.exists())
        self.assertFalse(VaultDataKey.objects.exists())
        self.assertFalse(VaultLegacyCiphertext.objects.exists())

    def test_personal_vault_migration(self):
        pv = PersonalVault(user=self.user, title='mine')
        pv.set_content(PERSONAL)
        pv.save()
        VaultCryptoState.objects.filter(pk=1).update(envelope_writes=True)
        job = jobs.create_job('legacy_to_v3', owner_user=self.user, label='test')
        self.run_to_end(job)
        self.assertEqual(job.status, 'complete')
        q = self.fresh(pv)
        self.assertEqual((q.crypto_version, q.get_content()), (3, PERSONAL))


class CrashAndClaimTests(_Base, TestCase):

    def test_job_killed_mid_batch_resumes_and_finishes(self):
        a = self.entries(12)
        job = jobs.create_job('customer_kek', organization=self.org, label='test', batch_size=5)
        jobs.start_job(job, label='test')
        calls = {'n': 0}

        def crash(stage, job_, index):
            if stage == 'apply':
                calls['n'] += 1
                if calls['n'] == 8:   # the 3rd item of the 2nd batch
                    raise SimulatedCrash()

        jobs._FAULT_HOOK = crash
        with self.assertRaises(SimulatedCrash):
            jobs.run_job(job.pk, token='a' * 32)
        jobs._FAULT_HOOK = None
        job.refresh_from_db()
        self.assertEqual((job.processed, job.status, job.claim_token), (5, 'running', 'a' * 32))
        new = VaultCustomerKey.objects.get(pk=job.new_key_ref)
        self.assertEqual(VaultDataKey.objects.filter(customer_key=new).count(), 5)   # batch 2 rolled back
        self.assertIsNone(jobs.run_job(job.pk, token='b' * 32))   # the dead runner's claim is still fresh
        VaultKeyRotationJob.objects.filter(pk=job.pk).update(heartbeat_at=timezone.now() - timedelta(minutes=10))
        out = jobs.run_job(job.pk, token='b' * 32)
        self.assertEqual((out.status, out.processed, out.failed_count, out.claim_token), ('complete', 12, 0, ''))
        keys.clear_caches()
        for i, e in enumerate(a):
            self.assert_readable(e, i)

    def test_ordinary_exception_releases_the_claim_and_a_rerun_finishes(self):
        self.entries(4)
        job = jobs.create_job('customer_kek', organization=self.org, label='test', batch_size=2)
        jobs.start_job(job, label='test')

        def fail(stage, job_, index):
            if stage == 'apply' and index == 1:
                raise RuntimeError('disk full')

        jobs._FAULT_HOOK = fail
        with self.assertRaises(RuntimeError):
            jobs.run_job(job.pk)
        jobs._FAULT_HOOK = None
        job.refresh_from_db()
        self.assertEqual((job.processed, job.claim_token), (0, ''))
        self.assertIn('RuntimeError', job.detail)
        self.assertEqual(jobs.run_job(job.pk).status, 'complete')

    def test_a_runner_whose_claim_was_taken_over_commits_nothing(self):
        self.entries(4)
        job = jobs.create_job('customer_kek', organization=self.org, label='test', batch_size=2)
        jobs.start_job(job, label='test')
        self.assertTrue(jobs._claim(job.pk, 'a' * 32, jobs.STALE_SECONDS))
        self.assertFalse(jobs._claim(job.pk, 'b' * 32, jobs.STALE_SECONDS))
        VaultKeyRotationJob.objects.filter(pk=job.pk).update(heartbeat_at=timezone.now() - timedelta(minutes=10))
        self.assertTrue(jobs._claim(job.pk, 'b' * 32, jobs.STALE_SECONDS))
        job.refresh_from_db()
        with self.assertRaises(jobs.ClaimLost):
            jobs.run_batch(job, 'a' * 32)
        job.refresh_from_db()
        self.assertEqual((job.processed, job.cursor, job.claim_token), (0, 0, 'b' * 32))
        self.assertFalse(VaultDataKey.objects.filter(customer_key_id=job.new_key_ref).exists())

    def test_pause_stops_at_the_batch_boundary_and_resume_finishes(self):
        self.entries(6)
        job = jobs.create_job('customer_kek', organization=self.org, label='test', batch_size=2)
        jobs.start_job(job, label='test')
        jobs.run_job(job.pk, max_batches=1)
        jobs.pause_job(job, label='test')
        self.assertIsNone(jobs.run_job(job.pk))   # a paused job is not claimed
        job.refresh_from_db()
        self.assertEqual((job.status, job.processed), ('paused', 2))
        self.assertEqual(len(jobs.tick(max_seconds=5)), 0)
        jobs.start_job(job, label='test')
        self.assertEqual(jobs.run_job(job.pk).status, 'complete')

    def test_write_lock_budget_splits_a_batch_without_losing_items(self):
        a = self.entries(4)
        self.addCleanup(setattr, jobs, 'LOCK_BUDGET_SECONDS', jobs.LOCK_BUDGET_SECONDS)
        jobs.LOCK_BUDGET_SECONDS = 0   # one item per write transaction
        job = jobs.create_job('customer_kek', organization=self.org, label='test', batch_size=10)
        self.run_to_end(job)
        self.assertEqual((job.status, job.processed, job.batches), ('complete', 4, 4))
        keys.clear_caches()
        for i, e in enumerate(a):
            self.assert_readable(e, i)

    def test_tick_runs_only_jobs_an_administrator_started(self):
        self.entries(2)
        pending = jobs.create_job('customer_kek', organization=self.org, label='test')
        self.assertEqual(jobs.tick(max_seconds=5), [])
        pending.refresh_from_db()
        self.assertEqual((pending.status, pending.processed), ('pending', 0))
        jobs.start_job(pending, label='test')
        call_command('vault_rotation_tick', stdout=io.StringIO())
        pending.refresh_from_db()
        self.assertEqual(pending.status, 'complete')

    def test_job_rows_and_audit_hold_no_values_or_key_material(self):
        self.entries(3)
        self.rotate_root_file()
        self.run_to_end(jobs.create_job('root_rewrap', label='test'))
        self.run_to_end(jobs.create_job('customer_kek', organization=self.org, label='test'))
        e = Password.objects.filter(organization=self.org).first()
        self.run_to_end(jobs.create_job('credential_dek', record_uuid=e.record_uuid, label='test'))
        dump = json.dumps(list(VaultKeyRotationJob.objects.values()), default=str)
        dump += json.dumps(list(AuditLog.objects.filter(object_type__in=(jobs.AUDIT_OBJECT_TYPE, 'vault_key'))
                                .values('description', 'extra_data')), default=str)
        self.assertIn('vault_rotation_job_complete', dump)
        self.assert_no_secrets(dump)


class CommandTests(_Base, TestCase):

    def cmd(self, *args):
        out = io.StringIO()
        call_command('vault_keys', *args, stdout=out, stderr=io.StringIO())
        return out.getvalue()

    def test_rotate_customer_plan_apply_run_and_jobs(self):
        self.entries(3)
        out = self.cmd('rotate-customer', '--org', str(self.org.pk))
        self.assertIn('3 record key(s)', out)
        self.assertFalse(VaultKeyRotationJob.objects.exists())
        out = self.cmd('rotate-customer', '--org', str(self.org.pk), '--apply')
        job = VaultKeyRotationJob.objects.get()
        self.assertEqual(job.status, 'pending')
        out = self.cmd('run-job', str(job.pk))
        self.assertIn('complete and verified', out)
        out = self.cmd('jobs', '--json')
        self.assertEqual(json.loads(out)[0]['status'], 'complete')
        v1 = VaultCustomerKey.objects.get(organization=self.org, version=1)
        out = self.cmd('retire', '--customer-key', str(v1.pk))
        self.assertIn('retired', out)
        self.assert_no_secrets(out)

    def test_rotate_root_apply_creates_an_unstarted_rewrap_job(self):
        self.entries(1)
        self.cmd('rotate-root', '--apply')
        job = VaultKeyRotationJob.objects.get(kind='root_rewrap')
        self.assertEqual(job.status, 'pending')
        with self.assertRaisesRegex(CommandError, 'recovery kit'):
            self.cmd('run-job', str(job.pk))
        ks.clear_cache()
        self.verify_kit()
        self.assertIn('complete and verified', self.cmd('run-job', str(job.pk)))
        self.assertEqual(set(VaultCustomerKey.objects.values_list('root_kid', flat=True)), {'r2'})

    def test_rotate_credential_and_retire_kid_refusals(self):
        e = self.new_entry()
        self.cmd('rotate-credential', str(e.record_uuid), '--apply')
        with self.assertRaisesRegex(CommandError, 'active key'):
            self.cmd('retire', '--kid', 'r1')


class SchedulerRegistryTests(TestCase):

    def test_vault_rotation_tick_is_registered_and_seeded(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        self.assertEqual(COMMAND_TASKS['vault_rotation_tick'], ('vault_rotation_tick', []))
        ScheduledTask.get_or_create_defaults()
        task = ScheduledTask.objects.get(task_type='vault_rotation_tick')
        self.assertEqual((task.interval_minutes, task.enabled), (1, True))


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
        self.admin = User.objects.create_superuser('wp05b-admin', 'a@example.test', 'wp05b-admin-pw')
        self.url = reverse('vault:key_rotation')

    def test_page_shows_jobs_without_key_material(self):
        self.entries(2)
        job = jobs.create_job('customer_kek', organization=self.org, label='test')
        self.run_to_end(job)
        resp = self.login(self.admin).get(self.url)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn(f'#{job.pk}', body)
        self.assertIn('Complete', body)
        self.assert_no_secrets(body)

    def test_member_and_customer_level_admin_are_refused(self):
        member = User.objects.create_user('wp05b-member', 'm@example.test', 'wp05b-pw!')
        Membership.objects.create(user=member, organization=self.org, role=Role.READONLY, is_active=True)
        self.assertEqual(self.login(member).get(self.url).status_code, 403)
        tmpl = RoleTemplate.objects.create(name='wp05b sec admin', vault_view=True, vault_security_admin=True,
                                           vault_security_view=True)
        org_admin = User.objects.create_user('wp05b-orgadmin', 'o@example.test', 'wp05b-pw!')
        Membership.objects.create(user=org_admin, organization=self.org, role=Role.READONLY, role_template=tmpl,
                                  is_active=True)
        c = self.login(org_admin)
        self.assertEqual(c.get(self.url).status_code, 403)
        self.assertEqual(c.post(self.url, {'action': 'create_root'}).status_code, 403)
        self.assertFalse(VaultKeyRotationJob.objects.exists())

    def test_start_and_pause_need_step_up(self):
        self.entries(2)
        job = jobs.create_job('customer_kek', organization=self.org, label='test')
        c = self.login(self.admin)
        resp = c.post(self.url, {'action': 'start', 'job': job.pk})
        self.assertEqual(resp.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.status, 'pending')
        c.post(self.url, {'action': 'start', 'job': job.pk, 'confirm_password': 'wrong-password'})
        job.refresh_from_db()
        self.assertEqual(job.status, 'pending')
        c.post(self.url, {'action': 'start', 'job': job.pk, 'confirm_password': 'wp05b-admin-pw'})
        job.refresh_from_db()
        self.assertEqual((job.status, job.started_by_id), ('running', self.admin.pk))
        self.assertEqual(job.processed, 0)   # the web request does not run it; the scheduler does
        c.post(self.url, {'action': 'pause', 'job': job.pk})   # identity confirmed a moment ago
        job.refresh_from_db()
        self.assertEqual(job.status, 'paused')
        self.assertTrue(AuditLog.objects.filter(object_type=jobs.AUDIT_OBJECT_TYPE,
                                                extra_data__event='vault_rotation_job_pause',
                                                user=self.admin).exists())

    def test_create_and_start_customer_job_from_the_page(self):
        self.entries(1)
        c = self.login(self.admin)
        c.post(self.url, {'action': 'create_customer', 'org': self.org.pk, 'start_now': 'on',
                          'confirm_password': 'wp05b-admin-pw'})
        job = VaultKeyRotationJob.objects.get()
        self.assertEqual((job.kind, job.status, job.organization_id), ('customer_kek', 'running', self.org.pk))
        jobs.tick(max_seconds=10)
        job.refresh_from_db()
        self.assertEqual(job.status, 'complete')


class ConcurrentRunnerTests(_RootKeyMixin, TransactionTestCase):
    """Two runners in separate threads (separate database connections, file
    SQLite) on the same job: every item is processed exactly once."""
    # The flush after this test would otherwise empty migration-seeded rows
    # (content types, detection rules) for tests that run later in the worker.
    serialized_rollback = True

    def test_two_runners_never_process_the_same_batch(self):
        f = ks.load(use_cache=False)
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=f.kids(),
                                                 fingerprints=f.fingerprints(), by_label='test')
        entries = [self.new_entry(title=f'E{i}', password=f'{PW}-{i}') for i in range(40)]
        job = jobs.create_job('customer_kek', organization=self.org, label='test', batch_size=5)
        jobs.start_job(job, label='test')
        results, errors = [], []
        barrier = threading.Barrier(2)

        def runner(tag):
            try:
                barrier.wait()
                while True:
                    j = jobs.run_job(job.pk, token=tag * 32, max_batches=1, stale_seconds=3600)
                    results.append((tag, j.status if j else None))
                    cur = VaultKeyRotationJob.objects.get(pk=job.pk)
                    if cur.status not in ('running', 'verifying'):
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
        self.assertEqual((job.status, job.processed, job.failed_count, job.conflicts), ('complete', 40, 0, 0))
        self.assertEqual(VaultDataKey.objects.filter(customer_key_id=job.new_key_ref).count(), 40)
        keys.clear_caches()
        for i, e in enumerate(entries):
            self.assertEqual(Password.objects.get(pk=e.pk).get_password(), f'{PW}-{i}')


@unittest.skipUnless(os.environ.get('VAULT_ROTATION_BENCH'), 'set VAULT_ROTATION_BENCH=N to time a rotation')
class RotationBenchmark(_RootKeyMixin, TransactionTestCase):
    """Timing on the file SQLite test database with real commits:
    VAULT_ROTATION_BENCH=5000 fasttest vault.tests_rotation.RotationBenchmark"""
    serialized_rollback = True
    writes_on = False

    def test_time_rotation(self):
        n = int(os.environ['VAULT_ROTATION_BENCH'])
        f = ks.load(use_cache=False)
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=f.kids(),
                                                 fingerprints=f.fingerprints(), by_label='bench')
        t = time.monotonic()
        for i in range(n):
            p = Password(organization=self.org, title=f'B{i}', password_type='software_license')
            p.set_password(f'{PW}-{i}')
            p.set_secure_notes(NOTES)
            p.set_otp_secret(TOTP)
            p.license_key = LICENSE
            p.save()
        seed_s = time.monotonic() - t
        VaultCryptoState.objects.filter(pk=1).update(envelope_writes=True)
        report = {'records': n, 'seed_seconds': round(seed_s, 1), 'jobs': []}
        for kind in ('legacy_to_v3', 'customer_kek', 'root_rewrap'):
            if kind == 'root_rewrap':
                planned = ks.plan_rotation(ks.load(use_cache=False))
                ks.replace_file(self.keypath, planned)
                ks.clear_cache()
                ks.record_refs(ks.load(), created_by='bench')
                f = ks.load()
                VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=f.kids(),
                                                         fingerprints=f.fingerprints(), by_label='bench')
            job = jobs.create_job(kind, organization=self.org if kind != 'root_rewrap' else None, label='bench')
            jobs.start_job(job, label='bench')
            t = time.monotonic()
            jobs.run_job(job.pk)
            wall = time.monotonic() - t
            job.refresh_from_db()
            self.assertEqual((job.status, job.failed_count), ('complete', 0))
            report['jobs'].append({'kind': kind, 'items': job.processed, 'batch_size': job.batch_size,
                                   'batches': job.batches, 'wall_seconds': round(wall, 2),
                                   'lock_ms_max': job.lock_ms_max, 'lock_ms_total': job.lock_ms_total,
                                   'work_ms_total': job.work_ms_total})
        keys.clear_caches()
        for p in Password.objects.filter(organization=self.org).order_by('?')[:50]:
            self.assertEqual(p.get_password(), f'{PW}-{p.title[1:]}')
        out = os.environ.get('VAULT_ROTATION_BENCH_OUT')
        if out:
            with open(out, 'w') as fh:
                json.dump(report, fh, indent=2)
        print(json.dumps(report, indent=2))
