"""Retention for import staging files.

Staging files are the uploaded import files (`ImportJob.source_file`) and
the attachments downloaded while staging a migration rehearsal
(`StagedRecord.blob`). They are needed only until the import is done, so
the scheduled task `import_staging_cleanup` (command
`purge_import_staging`) deletes:

* the files of a finished import at once: an import that completed for
  real (not a dry run), was rolled back or cancelled; a rehearsal that was
  applied or rolled back;
* any other staging file after IMPORT_STAGING_RETENTION_DAYS (default 7)
  without activity, except while its import is running or queued;
* files under the staging folders that no import refers to any more (a
  deleted import), once they are an hour old.

Only the staging files go. The imported records, the import job, its log,
the plan, its rollback record and the source-ID mappings stay. A rehearsal
whose files were removed before it was applied has to be fetched again;
its frozen staging hash no longer matches, so apply refuses rather than
importing without the attachments.
"""
import logging
import os
from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger('imports')

DEFAULT_RETENTION_DAYS = 7
ORPHAN_GRACE = timedelta(hours=1)
STAGING_DIRS = ('imports/staging', 'imports/files')

FINISHED_PLAN_STATUSES = ('applied', 'rolled_back', 'partially_rolled_back')
BUSY_PLAN_TASK_STATES = ('queued', 'running')


def retention_days():
    try:
        days = int(getattr(settings, 'IMPORT_STAGING_RETENTION_DAYS', DEFAULT_RETENTION_DAYS))
    except (TypeError, ValueError):
        days = DEFAULT_RETENTION_DAYS
    return max(1, days)


def _finished_job_q():
    return (Q(status__in=('completed', 'completed_with_errors'), dry_run=False)
            | Q(status__in=('rolled_back', 'partially_rolled_back', 'cancelled')))


def purge(now=None, days=None, dry_run=False):
    """Delete expired staging files. Returns counts per kind."""
    from imports.models import ImportJob, StagedRecord
    from imports.staging_storage import staging_storage

    now = now or timezone.now()
    days = retention_days() if days is None else max(1, int(days))
    cutoff = now - timedelta(days=days)
    out = {'days': days, 'staged_files': 0, 'uploaded_files': 0, 'orphans': 0, 'errors': 0}

    # Rehearsal attachments.
    recs = (StagedRecord.objects.exclude(blob='')
            .filter(Q(plan__status__in=FINISHED_PLAN_STATUSES)
                    | Q(plan__staged_at__lt=cutoff)
                    | Q(plan__staged_at__isnull=True, fetched_at__lt=cutoff))
            .exclude(plan__status='applying')
            .exclude(plan__task_state__in=BUSY_PLAN_TASK_STATES)
            .only('id', 'blob'))
    for rec in recs.iterator():
        if dry_run:
            out['staged_files'] += 1
            continue
        try:
            rec.blob.delete(save=False)
            StagedRecord.objects.filter(pk=rec.pk).update(blob='')
            out['staged_files'] += 1
        except Exception:
            out['errors'] += 1
            logger.exception('Could not delete staged file of record %s', rec.pk)

    # Uploaded import files.
    jobs = (ImportJob.objects.exclude(source_file='').exclude(source_file__isnull=True)
            .filter(_finished_job_q() | Q(updated_at__lt=cutoff))
            .exclude(status='running'))
    for job in jobs.iterator():
        if dry_run:
            out['uploaded_files'] += 1
            continue
        try:
            job.source_file.delete(save=False)
            ImportJob.objects.filter(pk=job.pk).update(source_file='')
            job.source_file = ''
            job.add_log('Uploaded file deleted by the staging retention policy; '
                        'the imported records are kept.')
            out['uploaded_files'] += 1
        except Exception:
            out['errors'] += 1
            logger.exception('Could not delete the uploaded file of import job %s', job.pk)

    # Files no import refers to any more.
    storage = staging_storage()
    referenced = set(StagedRecord.objects.exclude(blob='').values_list('blob', flat=True))
    referenced |= set(ImportJob.objects.exclude(source_file='').exclude(source_file__isnull=True)
                      .values_list('source_file', flat=True))
    grace_before = (now - ORPHAN_GRACE).timestamp()
    for top in STAGING_DIRS:
        try:
            root = storage.path(top)
        except Exception:
            continue
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root, topdown=False):
            for fname in files:
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, storage.location).replace(os.sep, '/')
                if rel in referenced:
                    continue
                try:
                    if os.path.getmtime(full) > grace_before:
                        continue
                    if not dry_run:
                        os.remove(full)
                    out['orphans'] += 1
                except OSError:
                    out['errors'] += 1
            if not dry_run and dirpath != root:
                try:
                    os.rmdir(dirpath)  # only succeeds when empty
                except OSError:
                    pass

    logger.info('Import staging retention (%s days): %s', days, out)
    return out
