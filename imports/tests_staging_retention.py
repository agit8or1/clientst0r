"""Import staging files: encrypted at rest and deleted on a retention
schedule; imported records stay (117.97)."""
import os
import shutil
import tempfile
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Organization, ScheduledTask
from imports import retention, staging_storage
from imports.models import ImportJob, MigrationPlan, StagedRecord

SECRET = b'hostname,password\nfw01,Sup3r-S3cret-Value\n'


class _MediaMixin:
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp(prefix='impstg-')
        self.addCleanup(shutil.rmtree, self.media, True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        staging_storage._storage = None
        self.addCleanup(setattr, staging_storage, '_storage', None)
        self.org = Organization.objects.create(name='Stg Co', slug='stg-co')
        self.user = User.objects.create_user('stg-admin', password='pw', is_superuser=True)

    def _job(self, **kw):
        defaults = dict(source_type='csv', csv_target_model='asset', target_organization=self.org,
                        started_by=self.user, dry_run=False)
        defaults.update(kw)
        job = ImportJob.objects.create(**defaults)
        job.source_file.save('devices.csv', ContentFile(SECRET), save=True)
        return job

    def _plan(self, status='staged', staged_days_ago=0):
        job = ImportJob.objects.create(source_type='itglue', source_url='https://src.test',
                                       source_api_key='k', target_organization=self.org,
                                       started_by=self.user, dry_run=True)
        plan = MigrationPlan.objects.create(import_job=job, source_account='src.test',
                                            source_organization_id='1', status=status,
                                            staged_at=timezone.now() - timedelta(days=staged_days_ago))
        rec = StagedRecord(plan=plan, source_type='attachments', source_id='9', content_hash='x')
        rec.blob.save('staged', ContentFile(SECRET), save=False)
        rec.save()
        return plan, rec

    def _disk(self, name):
        with open(os.path.join(self.media, name), 'rb') as fh:
            return fh.read()


class EncryptionAtRestTests(_MediaMixin, TestCase):

    def test_uploaded_file_is_sealed_on_disk_and_read_back_in_plain(self):
        job = self._job()
        raw = self._disk(job.source_file.name)
        self.assertNotIn(b'Sup3r-S3cret-Value', raw)
        self.assertTrue(staging_storage.is_sealed(raw))
        job = ImportJob.objects.get(pk=job.pk)
        job.source_file.seek(0)
        self.assertEqual(job.source_file.read(), SECRET)
        self.assertEqual(job.source_file.size, len(SECRET))
        job = ImportJob.objects.get(pk=job.pk)
        with job.source_file.open('r') as fh:  # text mode, as the floor plan importer reads
            self.assertIn('fw01', fh.read())

    def test_staged_attachment_is_sealed_and_hash_uses_plaintext(self):
        from imports.migration.sources import compute_staging_hash
        plan, rec = self._plan()
        self.assertNotIn(b'Sup3r-S3cret-Value', self._disk(rec.blob.name))
        rec = StagedRecord.objects.get(pk=rec.pk)
        with rec.blob.open('rb') as fh:
            self.assertEqual(fh.read(), SECRET)
        first = compute_staging_hash(plan)
        self.assertEqual(first, compute_staging_hash(plan))

    def test_private_permissions(self):
        job = self._job()
        path = os.path.join(self.media, job.source_file.name)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o700)

    def test_altered_file_is_refused(self):
        job = self._job()
        path = os.path.join(self.media, job.source_file.name)
        raw = bytearray(self._disk(job.source_file.name))
        raw[-1] ^= 0x01
        with open(path, 'wb') as fh:
            fh.write(bytes(raw))
        with self.assertRaises(staging_storage.StagingDecryptError):
            staging_storage.staging_storage().open(job.source_file.name).read()

    def test_file_written_before_encryption_is_still_readable(self):
        name = 'imports/files/legacy.csv'
        os.makedirs(os.path.join(self.media, 'imports/files'), exist_ok=True)
        with open(os.path.join(self.media, name), 'wb') as fh:
            fh.write(SECRET)
        self.assertEqual(staging_storage.staging_storage().open(name).read(), SECRET)


class RetentionTests(_MediaMixin, TestCase):

    def test_finished_import_loses_its_file_but_keeps_its_records(self):
        job = self._job(status='completed')
        path = os.path.join(self.media, job.source_file.name)
        out = retention.purge()
        self.assertEqual(out['uploaded_files'], 1)
        self.assertFalse(os.path.exists(path))
        job.refresh_from_db()
        self.assertFalse(job.source_file)
        self.assertEqual(job.status, 'completed')
        self.assertIn('retention', job.import_log)

    def test_dry_run_and_failed_imports_keep_their_file_until_the_limit(self):
        dry = self._job(status='completed', dry_run=True)
        failed = self._job(status='failed')
        pending = self._job(status='pending')
        self.assertEqual(retention.purge()['uploaded_files'], 0)
        for job in (dry, failed, pending):
            job.refresh_from_db()
            self.assertTrue(job.source_file)
        old = timezone.now() - timedelta(days=8)
        ImportJob.objects.filter(pk__in=[dry.pk, failed.pk, pending.pk]).update(updated_at=old)
        self.assertEqual(retention.purge()['uploaded_files'], 3)

    def test_running_import_keeps_its_file(self):
        job = self._job(status='running')
        ImportJob.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(days=30))
        self.assertEqual(retention.purge()['uploaded_files'], 0)

    @override_settings(IMPORT_STAGING_RETENTION_DAYS=2)
    def test_retention_days_are_configurable(self):
        job = self._job(status='pending')
        ImportJob.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(days=3))
        out = retention.purge()
        self.assertEqual(out['days'], 2)
        self.assertEqual(out['uploaded_files'], 1)

    def test_staged_attachments_of_applied_or_old_plans_are_deleted(self):
        applied, a_rec = self._plan(status='applied')
        fresh, f_rec = self._plan(status='reviewed')
        old, o_rec = self._plan(status='planned', staged_days_ago=8)
        busy, b_rec = self._plan(status='applying', staged_days_ago=30)
        out = retention.purge()
        self.assertEqual(out['staged_files'], 2)
        for rec, kept in ((a_rec, False), (f_rec, True), (o_rec, False), (b_rec, True)):
            rec.refresh_from_db()
            self.assertEqual(bool(rec.blob), kept, rec.plan.status)
        # The plan and its staged rows stay.
        self.assertTrue(MigrationPlan.objects.filter(pk=applied.pk).exists())
        self.assertTrue(StagedRecord.objects.filter(pk=a_rec.pk).exists())

    def test_unreferenced_files_are_removed_after_a_grace_period(self):
        job = self._job(status='pending')
        name = job.source_file.name
        ImportJob.objects.filter(pk=job.pk).delete()  # row gone, file left behind
        path = os.path.join(self.media, name)
        self.assertEqual(retention.purge()['orphans'], 0)  # too new
        past = (timezone.now() - timedelta(hours=2)).timestamp()
        os.utime(path, (past, past))
        self.assertEqual(retention.purge()['orphans'], 1)
        self.assertFalse(os.path.exists(path))

    def test_command_and_scheduled_task(self):
        self._job(status='completed')
        out = StringIO()
        call_command('purge_import_staging', '--dry-run', stdout=out)
        self.assertIn('would delete 1 uploaded file', out.getvalue())
        call_command('purge_import_staging', stdout=out)
        self.assertIn('deleted 1 uploaded file', out.getvalue())
        from core.management.commands.run_scheduler import COMMAND_TASKS
        self.assertEqual(COMMAND_TASKS['import_staging_cleanup'], ('purge_import_staging', []))
        ScheduledTask.get_or_create_defaults()
        task = ScheduledTask.objects.get(task_type='import_staging_cleanup')
        self.assertTrue(task.enabled)
        self.assertEqual(task.interval_minutes, 60)
