"""Legacy-to-envelope migration tooling (roadmap 151.18 and 151.21, docs/vault_security/ARCHITECTURE.md §14).

Moves existing vault entries from the legacy format (APP_MASTER_KEY, ``vault.encryption_v2``) to envelope
encryption v3 under the vault root key, and the ``secret_fields`` integration and service credentials from
``enc2$`` (APP_MASTER_KEY) to ``enc3$`` (root-derived key, ``vault.secret_fields_v3``). Every step is started by an
administrator (``manage.py vault_migrate`` or Vault -> Vault Migration); nothing here runs on upgrade, from a data
migration or from the scheduler on its own (the scheduler only advances jobs an administrator started).

Steps
-----
1. ``preflight``  key store ready and recorded, a verified recovery kit covering the current root keys, a backup
                  made in the last 24 hours (a backup file or a successful off-host backup), record and column counts,
                  and every value that does not decrypt today (record uuid / row key and error class only).
2. ``dry run``    the real batch logic through the job engine (``legacy_to_v3`` / ``fields_to_v3`` jobs with
                  ``dry_run``): every value is decrypted, re-encrypted and opened again in memory, nothing is
                  written (job progress rows only). Mandatory: the migration is refused without a passing dry run
                  after the latest passing preflight.
3. ``run``        switches new writes to v3 (``envelope_writes`` / ``field_writes``, off by default), then creates
                  and starts one job per customer / Personal vault owner and per integration secret column. Batches,
                  conditional updates, read-back verification per record, claim + heartbeat, pause/resume/cancel
                  are the engine's (``vault.crypto.jobs``). Originals of vault entries are kept in
                  ``VaultLegacyCiphertext``; legacy readers stay, so legacy and v3 records read side by side.
4. ``verify``     reads every v3 entry and every ``enc3$`` value back through the normal readers.
5. ``rollback``   explicit and audited: writes go back to the legacy formats, entries whose current plaintext
                  still equals their kept legacy copy get it back (conditional update + read-back); entries changed
                  or created since are listed and stay on v3 (still readable, nothing is lost); ``enc3$`` values are
                  re-sealed to ``enc2$`` with read-back.

0. ``restore test`` (``vault.restore_check``, console: ``manage.py vault_migrate restore-test``): the backup is
                  authenticated, restored into a temporary database with a temporary key directory (root key from the
                  recovery kit or a copy of the key file) and every vault value is read back in a separate process.
                  The preflight requires a passing restore test of the backup it relies on (last 24 hours).
6. ``finalize``   after a passing, complete verification: legacy-format vault entries and ``enc2$`` values in the
                  migrated columns are refused on read (``VaultCryptoState.legacy_reads_off``), so a restored old row
                  or a substituted legacy ciphertext no longer opens. Reversible (``unfinalize``) while the kept legacy
                  copies exist; nothing is deleted. Rollback is refused while finalized.
7. ``purge``      optional and irreversible, at least 7 days after finalize, with a passing complete verification
                  and backup restore test from the last 24 hours: a dry run counts the kept legacy copies, then the
                  administrator types ``PURGE <count>`` and every ``VaultLegacyCiphertext`` row is deleted in
                  batches (audited before and after). Afterwards rollback has nothing to restore.

Status functions for the Vault Security dashboard and setup wizard (151.20 / 151.22) -- read-only, no values:
    ``status()``            everything below in one dict (cheap enough for a page view)
    ``counts()``            record / column format counts
    ``next_step()``         ('preflight' | 'dry_run' | 'run' | 'running' | 'verify' | 'done', explanation)
    ``latest_run(stage)``   the latest ``VaultMigrationRun`` of a stage
    ``precondition_problems(stage)``  why ``stage`` ('dry_run', 'run', 'writes') would be refused now

Nothing here logs, audits, reports or raises with a secret value or key material.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

logger = logging.getLogger('vault')

PREFLIGHT_MAX_AGE = timedelta(hours=24)
BACKUP_MAX_AGE = timedelta(hours=24)
DRY_RUN_MAX_AGE = timedelta(hours=24)
MIGRATION_KINDS = ('legacy_to_v3', 'fields_to_v3')
MAX_LISTED = 200
AUDIT_OBJECT_TYPE = 'vault_migration'
BACKUP_GLOB = 'clientst0r_backup_*'


class MigrationRefused(Exception):
    """A migration step was refused; the message names no value or key material."""


def _err(exc) -> str:
    return type(exc).__name__


def _who(user, label):
    return (label or getattr(user, 'username', '') or '')[:150]


def _audit(event, description, extra, *, user=None, request=None, success=True):
    from audit.vault_fields import require_security_audit
    require_security_audit(event, user=user, request=request, description=description[:500],
                           object_type=AUDIT_OBJECT_TYPE, extra=dict(extra, event=event), success=success)


def _models():
    from vault.models import Password, PersonalVault
    from vault.models_rotation import VaultKeyRotationJob, VaultLegacyCiphertext, VaultMigrationRun
    return Password, PersonalVault, VaultKeyRotationJob, VaultLegacyCiphertext, VaultMigrationRun


def _v3():
    from vault import secret_fields_v3
    return secret_fields_v3


# ---------------------------------------------------------------------------
# counts and scopes (no values)
# ---------------------------------------------------------------------------

def _legacy_password_qs():
    from vault.crypto import CRYPTO_VERSION_ENVELOPE
    Password = _models()[0]
    return Password._base_manager.filter(crypto_version__lt=CRYPTO_VERSION_ENVELOPE, protection='server')


def _legacy_personal_qs():
    from vault.crypto import CRYPTO_VERSION_ENVELOPE
    PersonalVault = _models()[1]
    return PersonalVault._base_manager.filter(crypto_version__lt=CRYPTO_VERSION_ENVELOPE, protection='server')


def record_scopes():
    """[('org', id), ('user', id)] that still have legacy-format entries."""
    orgs = sorted(set(_legacy_password_qs().values_list('organization_id', flat=True)))
    users = sorted(set(_legacy_personal_qs().values_list('user_id', flat=True)))
    return [('org', o) for o in orgs if o] + [('user', u) for u in users if u]


def field_targets():
    """Integration secret columns ('app.Model.field') holding a value not yet sealed
    under the active root key (every column with data when no root key is ready)."""
    v3 = _v3()
    out = []
    for label, c in sorted(v3.format_counts().items()):
        if c['enc2'] or c['enc3_old_kid'] or c['other']:
            out.append(label)
    return out


def counts():
    """{'records': {...}, 'fields': {...}, 'columns': {label: {...}}}: format counts only."""
    from vault.crypto import CRYPTO_VERSION_ENVELOPE
    Password, PersonalVault = _models()[:2]
    v3 = _v3()
    cols = v3.format_counts()
    fields = {'enc2': 0, 'enc3': 0, 'enc3_old_kid': 0, 'other': 0}
    for c in cols.values():
        for k in fields:
            fields[k] += c[k]
    records = {
        'legacy_passwords': _legacy_password_qs().count(),
        'legacy_personal': _legacy_personal_qs().count(),
        'v3_passwords': Password._base_manager.filter(crypto_version__gte=CRYPTO_VERSION_ENVELOPE).count(),
        'v3_personal': PersonalVault._base_manager.filter(crypto_version__gte=CRYPTO_VERSION_ENVELOPE).count(),
        'host_proof_skipped': Password._base_manager.exclude(protection='server').count(),
    }
    records['legacy'] = records['legacy_passwords'] + records['legacy_personal']
    records['v3'] = records['v3_passwords'] + records['v3_personal']
    return {'records': records, 'fields': fields, 'columns': cols}


# ---------------------------------------------------------------------------
# backup reference
# ---------------------------------------------------------------------------

def _backup_dirs():
    dirs = [Path(getattr(settings, 'VAULT_MIGRATION_BACKUP_DIR', '') or Path(settings.BASE_DIR) / 'backups')]
    return [d for d in dirs if d.is_dir()]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def backup_reference(path=None, *, now=None):
    """The backup the operator relies on: a backup file (``path``, or the newest
    ``manage.py backup`` archive) or the last successful off-host backup, made in
    the last 24 hours. Returns a description (name, size, time, SHA-256 of the
    file); raises MigrationRefused when there is none. Reads metadata and the file
    checksum only, never the content."""
    now = now or timezone.now()
    candidates = []
    if path:
        p = Path(path)
        if not p.is_file():
            raise MigrationRefused('the backup file does not exist or is not a regular file')
        candidates = [p]
    else:
        for d in _backup_dirs():
            candidates += [p for p in d.glob(BACKUP_GLOB) if p.is_file()]
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in candidates[:1]:
        st = p.stat()
        made = timezone.datetime.fromtimestamp(st.st_mtime, tz=timezone.get_current_timezone())
        if st.st_size <= 0:
            raise MigrationRefused('the backup file is empty')
        if now - made > BACKUP_MAX_AGE:
            if path:
                raise MigrationRefused('the backup file is older than 24 hours; make a fresh backup first')
            break
        return {'kind': 'file', 'path': str(p), 'size': st.st_size, 'made_at': made.isoformat(),
                'sha256': _sha256(p)}
    if not path:
        try:
            from core.models import OffhostBackupConfig
            cfg = (OffhostBackupConfig.objects.filter(last_backup_status='success', last_backup_at__isnull=False)
                   .order_by('-last_backup_at').first())
        except Exception:
            cfg = None
        if cfg is not None and now - cfg.last_backup_at <= BACKUP_MAX_AGE:
            return {'kind': 'offhost', 'config_id': cfg.pk, 'made_at': cfg.last_backup_at.isoformat()}
    raise MigrationRefused('no backup made in the last 24 hours was found (run manage.py backup, or an off-host '
                           'backup, or name the backup file)')


# ---------------------------------------------------------------------------
# readability scan (in memory; refs and error classes only)
# ---------------------------------------------------------------------------

def scan_unreadable(limit=MAX_LISTED):
    """Values that do not decrypt today and would fail the migration:
    {'records': [{'ref', 'error'}], 'fields': [{'ref', 'error'}], 'records_checked', 'fields_checked'}."""
    from vault.crypto import jobs
    Password, PersonalVault = _models()[:2]
    out = {'records': [], 'fields': [], 'records_checked': 0, 'fields_checked': 0}
    for qs in (_legacy_password_qs(), _legacy_personal_qs()):
        model = qs.model
        pks = list(qs.order_by('pk').values_list('pk', flat=True))
        for start in range(0, len(pks), 200):
            chunk = pks[start:start + 200]
            raws = jobs._raw_columns(model, chunk)
            for rec in model._base_manager.filter(pk__in=chunk).order_by('pk'):
                out['records_checked'] += 1
                try:
                    jobs.record_plaintexts(rec, raws[rec.pk])
                except Exception as e:
                    if len(out['records']) < limit:
                        out['records'].append({'ref': str(rec.record_uuid), 'error': _err(e)})
    handler = jobs.HANDLERS['fields_to_v3']
    v3 = _v3()
    from vault import raw_columns
    for model, field in v3.iter_fields():
        label = v3.field_label(model, field)
        qs = (model._base_manager.alias(_stored=raw_columns.raw(field.name))
              .filter(_stored__isnull=False).exclude(_stored=''))
        rows = raw_columns.rows(qs.order_by('pk'), [field.name])
        for pk, raw in rows:
            out['fields_checked'] += 1
            try:
                if v3.is_v3(raw):
                    v3.unseal(raw, field.row_aad(pk))
                else:
                    handler._plaintext(field, pk, raw)
            except Exception as e:
                if len(out['fields']) < limit:
                    out['fields'].append({'ref': f'{label}#{pk}', 'error': _err(e)})
    return out


# ---------------------------------------------------------------------------
# runs and preconditions
# ---------------------------------------------------------------------------

def latest_run(stage, *, ok=None):
    Run = _models()[4]
    qs = Run.objects.filter(stage=stage)
    if ok is not None:
        qs = qs.filter(ok=ok)
    return qs.order_by('-at', '-id').first()


def _new_run(stage, *, user=None, label='', ok=None, **kw):
    Run = _models()[4]
    return Run.objects.create(stage=stage, ok=ok, by=user if getattr(user, 'pk', None) else None,
                              by_label=_who(user, label), **kw)


def _jobs_of(run):
    Job = _models()[2]
    return list(Job.objects.filter(pk__in=run.job_ids or []).order_by('pk'))


def refresh_run(run):
    """A dry run or migration run whose jobs have all finished gets its result."""
    if run is None or run.ok is not None or run.stage not in ('dry_run', 'run'):
        return run
    js = _jobs_of(run)
    if any(j.status in ('pending', 'running', 'paused', 'verifying') for j in js):
        return run
    ok = all(j.status == 'complete' and not j.failed_count for j in js)
    report = dict(run.report or {})
    report['jobs'] = [{'id': j.pk, 'kind': j.kind, 'scope': j.scope_label, 'status': j.status,
                       'processed': j.processed, 'failed': j.failed_count,
                       'errors': (j.error_summary or [])[:20]} for j in js]
    report['processed'] = sum(j.processed for j in js)
    report['failed'] = sum(j.failed_count for j in js)
    Run = type(run)
    n = Run.objects.filter(pk=run.pk, ok__isnull=True).update(ok=ok, report=report, finished_at=timezone.now())
    run.refresh_from_db()
    if n:
        _audit(f'vault_migration_{run.stage}_finished',
               f'Vault migration {run.get_stage_display().lower()} #{run.pk} finished: '
               f'{"passed" if ok else "failed"} ({report["processed"]} item(s), {report["failed"]} failed)',
               {'run_id': run.pk, 'ok': ok, 'processed': report['processed'], 'failed': report['failed']},
               success=ok)
    return run


def precondition_problems(stage):
    """Reasons ``stage`` ('dry_run', 'run' or 'writes') is refused now (empty = allowed)."""
    from vault.crypto import jobs
    problems, _st = jobs.key_store_problems()
    now = timezone.now()
    pre = latest_run('preflight')
    if pre is None or not pre.ok:
        problems.append('no passing preflight (run the preflight first)')
    elif now - pre.at > PREFLIGHT_MAX_AGE:
        problems.append('the last passing preflight is older than 24 hours; run it again')
    if stage in ('run', 'writes') and pre is not None and pre.ok:
        dry = refresh_run(latest_run('dry_run'))
        if dry is None or dry.at < pre.at:
            problems.append('no dry run after the latest preflight (run the dry run first)')
        elif dry.ok is None:
            problems.append('the dry run is still running')
        elif not dry.ok:
            problems.append('the latest dry run failed; fix the listed entries and run it again')
        elif now - dry.at > DRY_RUN_MAX_AGE:
            problems.append('the last dry run is older than 24 hours; run it again')
    if stage == 'run' and active_migration_jobs(dry_run=False):
        problems.append('a migration is already in progress')
    return list(dict.fromkeys(problems))


def _refuse(stage, problems, *, user=None, request=None, label=''):
    _audit(f'vault_migration_{stage}_refused', f'Vault migration: {stage.replace("_", " ")} refused',
           {'problems': problems, 'by': _who(user, label)}, user=user, request=request, success=False)
    raise MigrationRefused('; '.join(problems))


def active_migration_jobs(*, dry_run=None):
    Job = _models()[2]
    qs = Job.objects.filter(kind__in=MIGRATION_KINDS, status__in=('pending', 'running', 'paused', 'verifying'))
    if dry_run is not None:
        qs = qs.filter(dry_run=dry_run)
    return list(qs.order_by('pk'))


# ---------------------------------------------------------------------------
# 1. preflight
# ---------------------------------------------------------------------------

def preflight(*, backup_path=None, user=None, label='', request=None):
    """Check everything the migration needs; record and return a VaultMigrationRun.
    Writes nothing but the run row and its audit entry."""
    from vault.crypto import jobs
    problems, st = jobs.key_store_problems()
    backup = {}
    try:
        backup = backup_reference(backup_path)
    except MigrationRefused as e:
        problems.append(str(e))
    tested = restore_test_for(backup) if backup else None
    if backup and tested is None:
        problems.append('no passing backup restore test of this backup in the last 24 hours (run: manage.py '
                        'vault_migrate restore-test --backup FILE)')
    report = {'key_store': {'mode': st.get('mode'), 'active_kid': st.get('active_kid'),
                            'kit_current': bool(st.get('kit_current'))},
              'counts': counts(), 'restore_test_id': getattr(tested, 'pk', None)}
    if st.get('mode') == 'ready' and st.get('active_kid'):
        scan = scan_unreadable()
        report['unreadable'] = scan
        n_bad = len(scan['records']) + len(scan['fields'])
        if n_bad:
            problems.append(f'{n_bad} value(s) do not decrypt today; they are listed in the report and would '
                            f'keep their current encryption (fix or remove them first)')
    problems = list(dict.fromkeys(problems))
    report['problems'] = problems
    ok = not problems
    with transaction.atomic():
        run = _new_run('preflight', user=user, label=label, ok=ok, backup=backup, report=report,
                       finished_at=timezone.now(), detail=('passed' if ok else '; '.join(problems))[:300])
        _audit('vault_migration_preflight', f'Vault migration preflight #{run.pk}: {"passed" if ok else "failed"}',
               {'run_id': run.pk, 'ok': ok, 'problems': problems, 'backup': {k: backup.get(k) for k in
                ('kind', 'path', 'size', 'made_at', 'sha256')} if backup else None,
                'by': _who(user, label)}, user=user, request=request, success=ok)
    return run


# ---------------------------------------------------------------------------
# 2. dry run
# ---------------------------------------------------------------------------

def _create_jobs(*, dry_run, user, label, request, batch_size, records=True, fields=True):
    from vault.crypto import jobs
    from core.models import Organization
    from django.contrib.auth import get_user_model
    created = []
    try:
        if records:
            for kind, ident in record_scopes():
                scope = ({'organization': Organization.objects.get(pk=ident)} if kind == 'org'
                         else {'owner_user': get_user_model().objects.get(pk=ident)})
                created.append(jobs.create_job('legacy_to_v3', dry_run=dry_run, batch_size=batch_size, user=user,
                                               label=label, request=request, **scope))
        if fields:
            for target in field_targets():
                created.append(jobs.create_job('fields_to_v3', target=target, dry_run=dry_run,
                                               batch_size=batch_size, user=user, label=label, request=request))
        for job in created:
            jobs.start_job(job, user=user, label=label, request=request)
    except jobs.RotationError as e:
        for job in created:   # nothing ran yet: withdraw the jobs of this attempt
            try:
                jobs.cancel_job(job, user=user, label=label, request=request)
            except jobs.RotationError:
                pass
        raise MigrationRefused(str(e)) from None
    return created


def drive_jobs(run, *, max_seconds=None):
    """Advance the run's started jobs in this process (console, tests); the
    scheduler does the same every minute. Returns the refreshed run."""
    import time
    from vault.crypto import jobs
    deadline = time.monotonic() + max_seconds if max_seconds else None
    for job in _jobs_of(run):
        if job.status not in ('running', 'verifying'):
            continue
        left = None
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                break
        try:
            jobs.run_job(job.pk, max_seconds=left)
        except Exception as e:   # the job keeps its committed progress and says why it stopped
            logger.warning('Vault migration job %s stopped (%s)', job.pk, _err(e))
    return refresh_run(run)


def start_dry_run(*, user=None, label='', request=None, batch_size=None, run_seconds=None):
    """Dry-run jobs for every scope and column (nothing written). With
    ``run_seconds`` they are also advanced here; otherwise the scheduler runs them."""
    from vault.crypto import jobs
    problems = precondition_problems('dry_run')
    for job in active_migration_jobs(dry_run=True):
        problems.append(f'dry-run job #{job.pk} is still unfinished (wait or cancel it)')
    if problems:
        _refuse('dry_run', problems, user=user, request=request, label=label)
    created = _create_jobs(dry_run=True, user=user, label=label, request=request,
                           batch_size=batch_size or jobs.DEFAULT_BATCH)
    with transaction.atomic():
        run = _new_run('dry_run', user=user, label=label, job_ids=[j.pk for j in created],
                       report={'counts': counts()['records'] | {'field_targets': field_targets()}})
        _audit('vault_migration_dry_run', f'Vault migration dry run #{run.pk} started ({len(created)} job(s))',
               {'run_id': run.pk, 'jobs': run.job_ids, 'by': _who(user, label)}, user=user, request=request)
    if not created:
        return refresh_run(run)
    if run_seconds:
        return drive_jobs(run, max_seconds=run_seconds)
    return run


# ---------------------------------------------------------------------------
# 3. the write switches and the migration itself
# ---------------------------------------------------------------------------

def enable_writes(*, records=True, fields=True, user=None, label='', request=None):
    """New vault entries (``records``) and integration secret writes (``fields``)
    use the root key from now on. Only after a passing preflight and dry run."""
    from vault.crypto import EnvelopeWritesRefused, keys
    problems = precondition_problems('writes')
    if problems:
        _refuse('writes', problems, user=user, request=request, label=label)
    who = _who(user, label)
    try:
        if records:
            keys.enable_envelope_writes(actor=who)
        if fields:
            _v3().enable_writes(actor=who, user=user, request=request)
    except (EnvelopeWritesRefused, _v3().FieldWritesRefused) as e:
        raise MigrationRefused(str(e)) from None
    run = _new_run('writes', user=user, label=label, ok=True, finished_at=timezone.now(),
                   report={'records': bool(records), 'fields': bool(fields), 'on': True},
                   detail='v3 writes switched on')
    _audit('vault_migration_writes_on', 'Vault migration: new writes use the root key',
           {'run_id': run.pk, 'records': bool(records), 'fields': bool(fields), 'by': who}, user=user,
           request=request)
    return run


def start_migration(*, records=True, fields=True, user=None, label='', request=None, batch_size=None):
    """Switch new writes to v3, then create and start the migration jobs. Refused
    without a passing preflight (with a fresh backup) and a passing dry run."""
    from vault.crypto import jobs
    problems = precondition_problems('run')
    if problems:
        _refuse('run', problems, user=user, request=request, label=label)
    enable_writes(records=records, fields=fields, user=user, label=label, request=request)
    created = _create_jobs(dry_run=False, user=user, label=label, request=request, records=records, fields=fields,
                           batch_size=batch_size or jobs.DEFAULT_BATCH)
    with transaction.atomic():
        run = _new_run('run', user=user, label=label, job_ids=[j.pk for j in created],
                       backup=(latest_run('preflight', ok=True).backup or {}),
                       report={'records': bool(records), 'fields': bool(fields), 'counts': counts()['records']})
        _audit('vault_migration_run', f'Vault migration #{run.pk} started ({len(created)} job(s))',
               {'run_id': run.pk, 'jobs': run.job_ids, 'by': _who(user, label)}, user=user, request=request)
    if not created:
        return refresh_run(run)
    return run


def _migration_jobs(job_id=None):
    Job = _models()[2]
    qs = Job.objects.filter(kind__in=MIGRATION_KINDS)
    if job_id is not None:
        qs = qs.filter(pk=job_id)
    return qs


def pause(*, job_id=None, user=None, label='', request=None):
    """Pause one migration job, or every running one, at the next batch boundary."""
    from vault.crypto import jobs
    done = []
    for job in _migration_jobs(job_id).filter(status__in=('running', 'verifying')):
        done.append(jobs.pause_job(job, user=user, label=label, request=request))
    return done


def resume(*, job_id=None, user=None, label='', request=None):
    """Resume paused (or retry failed) migration jobs. The key store must still be ready."""
    from vault.crypto import jobs
    done = []
    try:
        for job in _migration_jobs(job_id).filter(status__in=('paused', 'failed')):
            done.append(jobs.start_job(job, user=user, label=label, request=request))
    except jobs.RotationError as e:
        raise MigrationRefused(str(e)) from None
    return done


def cancel(*, job_id=None, user=None, label='', request=None):
    """Cancel unfinished migration jobs. Converted items stay converted (and
    readable); ``rollback`` undoes them."""
    from vault.crypto import jobs
    done = []
    for job in _migration_jobs(job_id).filter(status__in=('pending', 'running', 'paused', 'verifying', 'failed')):
        done.append(jobs.cancel_job(job, user=user, label=label, request=request))
    for stage in ('run', 'dry_run'):
        refresh_run(latest_run(stage))
    return done


# ---------------------------------------------------------------------------
# 4. verify
# ---------------------------------------------------------------------------

def verify(*, user=None, label='', request=None):
    """Read every v3 entry and every enc3$ value back through the normal readers.
    ok = nothing failed; ``complete`` = additionally nothing is left in a legacy format."""
    from vault.crypto import CRYPTO_VERSION_ENVELOPE, jobs
    Password, PersonalVault = _models()[:2]
    v3 = _v3()
    failures = []
    checked = {'records': 0, 'fields': 0}
    for model in (Password, PersonalVault):
        pks = list(model._base_manager.filter(crypto_version__gte=CRYPTO_VERSION_ENVELOPE).order_by('pk')
                   .values_list('pk', flat=True))
        for start in range(0, len(pks), 200):
            chunk = pks[start:start + 200]
            raws = jobs._raw_columns(model, chunk)
            for rec in model._base_manager.filter(pk__in=chunk).order_by('pk'):
                checked['records'] += 1
                try:
                    jobs.record_plaintexts(rec, raws[rec.pk])
                except Exception as e:
                    failures.append({'ref': str(rec.record_uuid), 'error': _err(e)})
    for model, field in v3.iter_fields():
        for pk, raw in _v3_rows(model, field):
            checked['fields'] += 1
            try:
                v3.unseal(raw, field.row_aad(pk))
            except Exception as e:
                failures.append({'ref': f'{v3.field_label(model, field)}#{pk}', 'error': _err(e)})
    c = counts()
    complete = (not failures and c['records']['legacy'] == 0 and c['fields']['enc2'] == 0
                and c['fields']['enc3_old_kid'] == 0)
    ok = not failures
    report = {'checked': checked, 'failures': failures[:MAX_LISTED], 'failed': len(failures),
              'counts': {'records': c['records'], 'fields': c['fields']}, 'complete': complete}
    with transaction.atomic():
        run = _new_run('verify', user=user, label=label, ok=ok, report=report, finished_at=timezone.now(),
                       detail=(f'{checked["records"]} entr(ies) and {checked["fields"]} secret(s) read back; '
                               f'{len(failures)} failed; {"nothing left in a legacy format" if complete else "legacy values remain"}')[:300])
        _audit('vault_migration_verify', f'Vault migration verification #{run.pk}: {run.detail}',
               {'run_id': run.pk, 'ok': ok, 'checked': checked, 'failed': len(failures), 'complete': complete,
                'by': _who(user, label)}, user=user, request=request, success=ok)
    return run


# ---------------------------------------------------------------------------
# 5. rollback
# ---------------------------------------------------------------------------

class _Kept(Exception):
    """The entry stays on v3 (with the reason); nothing was changed."""


def _rollback_record(model, pk):
    from vault.crypto import CRYPTO_VERSION_ENVELOPE, CRYPTO_VERSION_LEGACY, jobs
    LegacyCT = _models()[3]
    rec = model._base_manager.get(pk=pk)
    if rec.crypto_version < CRYPTO_VERSION_ENVELOPE:
        return False
    if getattr(rec, 'protection', 'server') != 'server':
        raise _Kept('host-proof entry')
    raw_now = jobs._raw_columns(model, [pk])[pk]
    now_pt = jobs.record_plaintexts(rec, raw_now)
    copies = dict(LegacyCT.objects.filter(record_uuid=rec.record_uuid).values_list('purpose', 'value'))
    legacy_raw = {column: copies[purpose] for column, purpose in jobs._record_columns(model) if purpose in copies}
    if not copies and now_pt:
        raise _Kept('no legacy copy: created or re-keyed after the switch')
    if set(legacy_raw) != set(now_pt):
        raise _Kept('changed since the migration')
    # The kept copies, read in memory exactly as a legacy record reads them.
    tmp = model._base_manager.get(pk=pk)
    tmp.crypto_version = CRYPTO_VERSION_LEGACY
    for column, value in legacy_raw.items():
        if column == 'license_key':
            value = model._meta.get_field('license_key').from_db_value(value, None, connection)
        setattr(tmp, column, value)
    try:
        legacy_pt = jobs.record_plaintexts(tmp, legacy_raw)
    except Exception:
        raise _Kept('the kept legacy copy does not decrypt') from None
    if legacy_pt != now_pt:
        raise _Kept('changed since the migration')
    from vault import raw_columns
    unchanged = {raw_columns.column_field(model, column): raw_now.get(column)
                 for column, _purpose in jobs._record_columns(model)}
    with transaction.atomic():
        n = (raw_columns.stored_equals(model._base_manager.filter(pk=pk, crypto_version=rec.crypto_version),
                                       unchanged)
             .update(crypto_version=CRYPTO_VERSION_LEGACY, **legacy_raw))
        if n != 1:
            raise _Kept('changed during the rollback; run it again')
        fresh = model._base_manager.get(pk=pk)
        got = jobs.record_plaintexts(fresh, jobs._raw_columns(model, [pk])[pk])
        if fresh.crypto_version != CRYPTO_VERSION_LEGACY or got != now_pt:
            raise jobs.RewrapVerifyError('the restored entry did not read back to the same values')
    return True


def _v3_rows(model, field):
    """[(pk, stored value)] of the rows whose `field` holds an enc3$ value."""
    from vault import raw_columns
    v3 = _v3()
    qs = model._base_manager.alias(_stored=raw_columns.raw(field.name)).filter(_stored__startswith=v3.PREFIX)
    return raw_columns.rows(qs.order_by('pk'), [field.name])


def _rollback_field_value(model, field, db_pk, raw):
    from vault import secret_fields as sf
    v3 = _v3()
    pk = model._meta.pk.to_python(db_pk)
    aad = field.row_aad(pk)
    plaintext = v3.unseal(raw, aad)
    new = sf.seal(plaintext, aad)   # enc2$ under APP_MASTER_KEY, explicitly
    if sf.unseal(new, aad) != plaintext:
        raise ValueError('verification mismatch')
    from vault import raw_columns
    with transaction.atomic():
        if raw_columns.set_stored(model, pk, field.name, raw, new) != 1:
            raise _Kept('changed during the rollback; run it again')
        stored = raw_columns.stored_value(model, pk, field.name)
        if not sf.is_sealed_v2(stored) or sf.unseal(stored, aad) != plaintext:
            raise ValueError('verification mismatch')


def rollback(*, records=True, fields=True, dry_run=False, user=None, label='', request=None):
    """Explicit, audited return to the legacy formats. Refused while migration
    jobs are unfinished (cancel them first). New writes go back to the legacy
    formats first; then every v3 entry whose plaintext still equals its kept
    legacy copy gets that copy back, the rest are listed and stay on v3 (still
    readable; nothing is lost); enc3$ values are re-sealed to enc2$. With
    ``dry_run`` only the report is produced."""
    from vault.crypto import CRYPTO_VERSION_ENVELOPE
    from vault.models_keystore import VaultCryptoState
    Password, PersonalVault = _models()[:2]
    v3 = _v3()
    who = _who(user, label)
    if finalized():
        _refuse('rollback', ['the migration is finalized (legacy reads are off); unfinalize it first'],
                user=user, request=request, label=label)
    unfinished = [j for j in active_migration_jobs(dry_run=False)
                  if (j.kind == 'legacy_to_v3' and records) or (j.kind == 'fields_to_v3' and fields)]
    if unfinished:
        _refuse('rollback', [f'migration job(s) {", ".join("#" + str(j.pk) for j in unfinished)} are unfinished; '
                             f'cancel them first'], user=user, request=request, label=label)
    if not dry_run:
        with transaction.atomic():
            state = VaultCryptoState.load()
            upd = []
            if records and state.envelope_writes:
                state.envelope_writes = False
                upd.append('envelope_writes')
            if fields and state.field_writes:
                state.field_writes = False
                upd.append('field_writes')
            if upd:
                state.save(update_fields=upd + ['updated_at'])
            _audit('vault_migration_writes_off', 'Vault migration rollback: new writes use the legacy formats again',
                   {'switched_off': upd, 'by': who}, user=user, request=request)
    report = {'dry_run': bool(dry_run), 'records_restored': 0, 'records_kept': [], 'records_kept_count': 0,
              'fields_restored': 0, 'fields_failed': [], 'fields_failed_count': 0}
    if records:
        for model in (Password, PersonalVault):
            pks = list(model._base_manager.filter(crypto_version__gte=CRYPTO_VERSION_ENVELOPE).order_by('pk')
                       .values_list('pk', flat=True))
            for pk in pks:
                rec_uuid = model._base_manager.filter(pk=pk).values_list('record_uuid', flat=True).first()
                try:
                    if dry_run:
                        _rollback_check_only(model, pk)
                        report['records_restored'] += 1
                    elif _rollback_record(model, pk):
                        report['records_restored'] += 1
                except _Kept as e:
                    report['records_kept_count'] += 1
                    if len(report['records_kept']) < MAX_LISTED:
                        report['records_kept'].append({'ref': str(rec_uuid), 'reason': str(e)})
                except Exception as e:
                    report['records_kept_count'] += 1
                    if len(report['records_kept']) < MAX_LISTED:
                        report['records_kept'].append({'ref': str(rec_uuid), 'reason': _err(e)})
    if fields:
        for model, field in v3.iter_fields():
            for db_pk, raw in _v3_rows(model, field):
                ref = f'{v3.field_label(model, field)}#{model._meta.pk.to_python(db_pk)}'
                try:
                    if dry_run:
                        v3.unseal(raw, field.row_aad(model._meta.pk.to_python(db_pk)))
                    else:
                        _rollback_field_value(model, field, db_pk, raw)
                    report['fields_restored'] += 1
                except Exception as e:
                    report['fields_failed_count'] += 1
                    if len(report['fields_failed']) < MAX_LISTED:
                        report['fields_failed'].append({'ref': ref, 'reason': str(e) if isinstance(e, _Kept)
                                                        else _err(e)})
    ok = not report['records_kept_count'] and not report['fields_failed_count']
    detail = (f'{"would restore" if dry_run else "restored"} {report["records_restored"]} entr(ies) and '
              f'{report["fields_restored"]} secret(s); {report["records_kept_count"]} entr(ies) stay on v3, '
              f'{report["fields_failed_count"]} secret(s) not re-sealed')
    with transaction.atomic():
        run = _new_run('rollback', user=user, label=label, ok=ok, report=report, finished_at=timezone.now(),
                       detail=detail[:300])
        _audit('vault_migration_rollback', f'Vault migration rollback #{run.pk}{" (dry run)" if dry_run else ""}: '
                                           f'{detail}',
               {'run_id': run.pk, 'dry_run': bool(dry_run), 'records_restored': report['records_restored'],
                'records_kept': report['records_kept_count'], 'fields_restored': report['fields_restored'],
                'fields_failed': report['fields_failed_count'], 'by': who}, user=user, request=request, success=ok)
    return run


def _rollback_check_only(model, pk):
    """Dry-run variant of ``_rollback_record``: the same checks, nothing written."""
    sid = transaction.savepoint() if connection.in_atomic_block else None
    if sid is None:
        with transaction.atomic():
            try:
                _rollback_record(model, pk)
            finally:
                transaction.set_rollback(True)
        return
    try:
        _rollback_record(model, pk)
    finally:
        transaction.savepoint_rollback(sid)


# ---------------------------------------------------------------------------
# 0. backup restore test (vault.restore_check runs it; recorded here)
# ---------------------------------------------------------------------------

RESTORE_TEST_MAX_AGE = timedelta(hours=24)


def record_restore_test(*, ok, backup, report, user=None, label='', request=None):
    check = report.get('check') or {}
    rec, fl, ck = check.get('records') or {}, check.get('fields') or {}, check.get('customer_keys') or {}
    detail = (f'{"passed" if ok else "failed"}: {rec.get("checked", 0)} entr(ies), {fl.get("checked", 0)} '
              f'secret(s), {ck.get("checked", 0)} customer key(s) read back from {backup.get("name", "")} '
              f'(keys: {report.get("key_source") or "none"})')
    if not ok and report.get('problems'):
        detail = 'failed: ' + '; '.join(report['problems'])
    with transaction.atomic():
        run = _new_run('restore_test', user=user, label=label, ok=ok, backup=backup, report=report,
                       finished_at=timezone.now(), detail=detail[:300])
        _audit('vault_migration_restore_test', f'Vault backup restore test #{run.pk}: {detail}',
               {'run_id': run.pk, 'ok': ok, 'backup': {k: backup.get(k) for k in ('name', 'size', 'made_at',
                                                                                  'sha256')},
                'key_source': report.get('key_source'), 'problems': report.get('problems', []),
                'by': _who(user, label)}, user=user, request=request, success=ok)
    return run


def restore_test_for(backup, *, now=None):
    """The passing restore test (last 24 hours) of the backup ``backup_reference``
    returned: the same file (SHA-256) for a file backup; for an off-host backup,
    a restore test of a downloaded archive made after that backup."""
    now = now or timezone.now()
    Run = _models()[4]
    qs = Run.objects.filter(stage='restore_test', ok=True, at__gte=now - RESTORE_TEST_MAX_AGE).order_by('-at')
    for run in qs[:50]:
        b = run.backup or {}
        if backup.get('kind') == 'file' and b.get('sha256') and b.get('sha256') == backup.get('sha256'):
            return run
        if backup.get('kind') == 'offhost' and b.get('made_at') and b['made_at'] >= backup.get('made_at', ''):
            return run
    return None


# ---------------------------------------------------------------------------
# 6. finalize (legacy reads off) and its reversal
# ---------------------------------------------------------------------------

FINALIZE_VERIFY_MAX_AGE = timedelta(hours=24)


def finalized() -> bool:
    from vault.models_keystore import VaultCryptoState
    return bool(VaultCryptoState.objects.filter(pk=1).values_list('legacy_reads_off', flat=True).first())


def finalize_problems():
    """Reasons finalize is refused now (empty = allowed)."""
    from vault.models_keystore import VaultCryptoState
    from vault.crypto import jobs
    problems, _st = jobs.key_store_problems()
    state = VaultCryptoState.objects.filter(pk=1).first()
    if state is None or not state.envelope_writes or not state.field_writes:
        problems.append('new writes do not use the root key yet (run the migration first)')
    if active_migration_jobs():
        problems.append('migration jobs are unfinished')
    c = counts()
    if c['records']['legacy'] or c['fields']['enc2'] or c['fields']['enc3_old_kid'] or c['fields']['other']:
        problems.append('values in a legacy format remain (run the migration and the verification)')
    ver = latest_run('verify')
    if ver is None or not ver.ok or not (ver.report or {}).get('complete'):
        problems.append('no passing, complete verification (run the verification)')
    elif timezone.now() - ver.at > FINALIZE_VERIFY_MAX_AGE:
        problems.append('the last verification is older than 24 hours; run it again')
    return list(dict.fromkeys(problems))


def _set_legacy_reads_off(value, *, stage, user, label, request):
    from vault.models_keystore import VaultCryptoState
    from vault.crypto import keys
    with transaction.atomic():
        state = VaultCryptoState.load()
        changed = state.legacy_reads_off != value
        state.legacy_reads_off = value
        state.save(update_fields=['legacy_reads_off', 'updated_at'])
        detail = ('legacy reads switched off: legacy-format entries and enc2$ secrets in migrated columns are '
                  'refused' if value else 'legacy reads switched back on')
        run = _new_run(stage, user=user, label=label, ok=True, finished_at=timezone.now(),
                       report={'legacy_reads_off': value, 'changed': changed,
                               'legacy_copies_kept': _models()[3].objects.count()},
                       detail=detail[:300])
        _audit('vault_migration_finalize' if value else 'vault_migration_unfinalize',
               f'Vault migration {"finalized" if value else "finalize reversed"} (#{run.pk}): {detail}',
               {'run_id': run.pk, 'legacy_reads_off': value, 'by': _who(user, label)}, user=user, request=request)
    keys.clear_legacy_reads_cache()
    return run


def finalize(*, user=None, label='', request=None):
    """Switch legacy reads off install-wide after a passing, complete verification.
    Administrator-started only (console ``--yes`` or the page with identity
    confirmation and the typed word FINALIZE); audited. Deletes nothing: the kept
    legacy copies stay, so ``unfinalize`` and then ``rollback`` remain possible.
    Takes effect on every worker within keys.LEGACY_READS_CACHE_SECONDS."""
    problems = finalize_problems()
    if problems:
        _refuse('finalize', problems, user=user, request=request, label=label)
    return _set_legacy_reads_off(True, stage='finalize', user=user, label=label, request=request)


def unfinalize(*, user=None, label='', request=None):
    """Reverse finalize: legacy-format values are read again (audited)."""
    if not finalized():
        raise MigrationRefused('the migration is not finalized')
    return _set_legacy_reads_off(False, stage='finalize', user=user, label=label, request=request)


# ---------------------------------------------------------------------------
# 7. purge of the kept legacy copies (after finalize; irreversible)
# ---------------------------------------------------------------------------

PURGE_MIN_FINALIZED = timedelta(days=7)
PURGE_DRY_RUN_MAX_AGE = timedelta(hours=1)
PURGE_BATCH = 500


def purge_confirmation_phrase(count) -> str:
    return f'PURGE {int(count)}'


def legacy_copy_counts():
    """{'total': n, 'by_kind': {'vault.password/password': n, ...}} (no values)."""
    from django.db.models import Count
    Legacy = _models()[3]
    rows = Legacy.objects.values('model_label', 'purpose').annotate(n=Count('id')).order_by('model_label', 'purpose')
    by_kind = {f'{r["model_label"]}/{r["purpose"]}': r['n'] for r in rows}
    return {'total': sum(by_kind.values()), 'by_kind': by_kind}


def _purge_finalize_age_problems(now):
    fin = latest_run('finalize', ok=True)
    if fin is None or not (fin.report or {}).get('legacy_reads_off') or now - fin.at < PURGE_MIN_FINALIZED:
        return ['finalized less than 7 days ago: keep the legacy copies until the install has run '
                'on the root key for a week']
    return []


def _purge_verify_problems(now):
    ver = latest_run('verify')
    if ver is None or not ver.ok or not (ver.report or {}).get('complete'):
        return ['no passing, complete verification (run the verification)']
    if now - ver.at > FINALIZE_VERIFY_MAX_AGE:
        return ['the last verification is older than 24 hours; run it again']
    return []


def purge_problems(*, now=None):
    """Reasons the purge is refused now (empty = allowed). The purge removes the
    only way back to the legacy format, so it needs: finalized for at least
    seven days, a passing complete verification and a passing backup restore
    test from the last 24 hours, and no migration job running."""
    from vault.crypto import jobs
    now = now or timezone.now()
    problems, _st = jobs.key_store_problems()
    if not finalized():
        problems.append('the migration is not finalized (finalize first; the kept copies are the way back)')
    else:
        problems.extend(_purge_finalize_age_problems(now))
    if active_migration_jobs():
        problems.append('migration jobs are unfinished')
    problems.extend(_purge_verify_problems(now))
    restore = latest_run('restore_test', ok=True)
    if restore is None or now - restore.at > RESTORE_TEST_MAX_AGE:
        problems.append('no passing backup restore test in the last 24 hours (manage.py vault_migrate '
                        'restore-test): the backup is what remains after the purge')
    return list(dict.fromkeys(problems))


def purge_dry_run(*, user=None, label='', request=None):
    """Count what the purge would delete; writes only the run row and its audit
    entry. The real purge needs a dry run from the last hour with the same
    count, and the typed phrase PURGE <count>."""
    problems = purge_problems()
    c = legacy_copy_counts()
    ok = not problems
    detail = (f'{c["total"]} kept legacy cop(ies) would be deleted' if ok
              else 'refused: ' + '; '.join(problems))
    with transaction.atomic():
        run = _new_run('purge', user=user, label=label, ok=ok, finished_at=timezone.now(),
                       report={'dry_run': True, 'counts': c, 'problems': problems}, detail=detail[:300])
        _audit('vault_migration_purge_dry_run', f'Vault legacy copy purge dry run #{run.pk}: {detail}',
               {'run_id': run.pk, 'dry_run': True, 'counts': c, 'problems': problems, 'by': _who(user, label)},
               user=user, request=request, success=ok)
    return run


def _delete_in_batches(Legacy):
    """Delete every row of `Legacy`, PURGE_BATCH per transaction; how many were deleted."""
    deleted = 0
    while True:
        ids = list(Legacy.objects.order_by('pk').values_list('pk', flat=True)[:PURGE_BATCH])
        if not ids:
            break
        with transaction.atomic():
            n, _ = Legacy.objects.filter(pk__in=ids).delete()
        deleted += n
    return deleted


def purge_legacy_copies(*, confirm='', user=None, label='', request=None):
    """Delete every kept legacy copy (VaultLegacyCiphertext) after finalize.
    Irreversible: afterwards rollback has nothing to restore and unfinalize only
    re-allows reading legacy formats. Refused unless purge_problems() is empty,
    a passing purge dry run from the last hour counted exactly what is there
    now, and `confirm` is PURGE <that count>. Deletes in batches; audited before
    (fail closed) and after."""
    problems = purge_problems()
    if problems:
        _refuse('purge', problems, user=user, request=request, label=label)
    c = legacy_copy_counts()
    dry = (_models()[4].objects.filter(stage='purge', ok=True, report__dry_run=True,
                                       at__gte=timezone.now() - PURGE_DRY_RUN_MAX_AGE)
           .order_by('-at', '-id').first())
    if dry is None or ((dry.report or {}).get('counts') or {}).get('total') != c['total']:
        _refuse('purge', ['no purge dry run in the last hour that counted the copies there are now '
                          '(run the purge dry run again)'], user=user, request=request, label=label)
    if (confirm or '').strip() != purge_confirmation_phrase(c['total']):
        _refuse('purge', [f'type {purge_confirmation_phrase(c["total"])} exactly to delete the kept legacy copies'],
                user=user, request=request, label=label)
    Legacy = _models()[3]
    with transaction.atomic():
        run = _new_run('purge', user=user, label=label, ok=None,
                       report={'dry_run': False, 'counts': c, 'dry_run_id': dry.pk})
        _audit('vault_migration_purge_started', f'Vault legacy copy purge #{run.pk} started ({c["total"]} cop(ies))',
               {'run_id': run.pk, 'counts': c, 'dry_run_id': dry.pk, 'by': _who(user, label)},
               user=user, request=request)
    deleted = _delete_in_batches(Legacy)
    remaining = Legacy.objects.count()
    ok = remaining == 0
    detail = f'{deleted} kept legacy cop(ies) deleted' + ('' if ok else f'; {remaining} remain (run it again)')
    Run = type(run)
    Run.objects.filter(pk=run.pk).update(ok=ok, finished_at=timezone.now(), detail=detail[:300],
                                         report={'dry_run': False, 'counts': c, 'dry_run_id': dry.pk,
                                                 'deleted': deleted, 'remaining': remaining})
    run.refresh_from_db()
    _audit('vault_migration_purge_finished', f'Vault legacy copy purge #{run.pk}: {detail}',
           {'run_id': run.pk, 'deleted': deleted, 'remaining': remaining, 'by': _who(user, label)},
           user=user, request=request, success=ok)
    return run


# ---------------------------------------------------------------------------
# status for the dashboard and setup wizard
# ---------------------------------------------------------------------------

def next_step():
    """(step, explanation) for the operator."""
    c = counts()
    if active_migration_jobs(dry_run=False):
        return 'running', 'the migration jobs are running; pause, resume or cancel them here'
    nothing_left = (c['records']['legacy'] == 0 and c['fields']['enc2'] == 0 and c['fields']['enc3_old_kid'] == 0
                    and c['fields']['other'] == 0)
    if nothing_left and (c['records']['v3'] or c['fields']['enc3']):
        ver = latest_run('verify')
        if ver is None or not ver.ok or not (ver.report or {}).get('complete'):
            return 'verify', 'everything is converted; run the verification'
        if not finalized():
            return 'finalize', ('every entry and integration secret uses the root key; finalize to refuse '
                                'legacy-format values from now on (reversible)')
        return 'done', 'every entry and integration secret uses the root key; legacy reads are off'
    pre = latest_run('preflight')
    if pre is None or not pre.ok or timezone.now() - pre.at > PREFLIGHT_MAX_AGE:
        return 'preflight', 'run the preflight (root key, recovery kit, fresh backup, readability)'
    dry = refresh_run(latest_run('dry_run'))
    if dry is not None and dry.at >= pre.at and dry.ok is None:
        return 'dry_run', 'the dry run is running (nothing is written); reload to see its result'
    if dry is None or dry.at < pre.at or not dry.ok or timezone.now() - dry.at > DRY_RUN_MAX_AGE:
        return 'dry_run', 'run the dry run (nothing is written)'
    return 'run', 'start the migration'


def status():
    """One dict for dashboards and the setup wizard (counts, switches, runs, jobs; no values)."""
    from vault.crypto import jobs
    from vault.models_keystore import VaultCryptoState
    problems, st = jobs.key_store_problems()
    state = VaultCryptoState.objects.filter(pk=1).first()
    runs = {stage: refresh_run(latest_run(stage)) for stage in ('restore_test', 'preflight', 'dry_run', 'run',
                                                                'verify', 'finalize', 'rollback', 'writes',
                                                                'purge')}
    step, why = next_step()
    return {
        'key_store': {'mode': st.get('mode'), 'active_kid': st.get('active_kid'),
                      'kit_current': bool(st.get('kit_current')), 'problems': problems},
        'envelope_writes': bool(state and state.envelope_writes),
        'field_writes': bool(state and state.field_writes),
        'legacy_reads_off': bool(state and state.legacy_reads_off),
        'finalize_problems': finalize_problems() if step in ('finalize', 'done') else [],
        'legacy_copies': legacy_copy_counts(),
        'purge_problems': purge_problems() if bool(state and state.legacy_reads_off) else [],
        'counts': counts(),
        'runs': runs,
        'active_jobs': active_migration_jobs(),
        'next_step': step,
        'next_step_detail': why,
        'blocking': {stage: precondition_problems(stage) for stage in ('dry_run', 'run')},
    }
