"""Writing what providers and ingest reports tell us into the models."""
import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import (RUN_FAILED, RUN_RUNNING, RUN_STATUS_CHOICES, RUN_SUCCESS, RUN_WARNING,
                     BackupJob, BackupRepository, BackupRun, ProtectedSystem)

logger = logging.getLogger('backup_monitoring')

VALID_STATUSES = {c[0] for c in RUN_STATUS_CHOICES}
GOOD = (RUN_SUCCESS, RUN_WARNING)   # a completed backup (warnings still produced one)


def _group_customer(connection, group_name):
    if not group_name:
        return None
    from .models import BackupGroupMapping
    m = BackupGroupMapping.objects.filter(connection=connection, group_name=group_name[:255]).first()
    return m.customer if m else None


def ensure_system(connection, external_id, name, hostname='', serial='', group='', console_path=''):
    external_id = (external_id or '')[:255]
    if not external_id:
        return None
    details = {'hostname': (hostname or '')[:255], 'serial_number': (serial or '')[:255],
               'group_name': (group or '')[:255], 'console_path': (console_path or '')[:500]}
    system, created = ProtectedSystem.objects.get_or_create(
        connection=connection, external_id=external_id,
        defaults=dict(details, customer=_group_customer(connection, group) or connection.default_customer,
                      name=(name or external_id)[:255]))
    if not created:
        changed = [f for f, v in details.items() if v and getattr(system, f) != v]
        for f in changed:
            setattr(system, f, details[f])
        if system.customer_id is None:
            mapped = _group_customer(connection, system.group_name)
            if mapped is not None:
                system.customer = mapped
                changed.append('customer')
        if changed:
            system.save(update_fields=changed)
    return system


def ensure_job(connection, external_id, name='', system_external_id='', system_name='', schedule='',
               retention='', info=None):
    """`info` is the provider's JobInfo when the job came from a job listing
    (system details, deep link, verification state)."""
    external_id = external_id[:255]
    system = ensure_system(connection, system_external_id, system_name,
                           **({'hostname': info.system_hostname, 'serial': info.system_serial,
                               'group': info.system_group, 'console_path': info.system_console_path}
                              if info is not None else {}))
    job = BackupJob.objects.filter(connection=connection, external_id=external_id).first()
    if job is None:
        job = BackupJob.objects.create(
            connection=connection, external_id=external_id, name=(name or external_id)[:255],
            organization=system.customer if system else connection.default_customer, system=system,
            schedule=schedule[:255], retention=retention[:255])
        if info is not None:
            _apply_job_info(job, info)
        return job
    changed = []
    for field, value in (('name', name), ('schedule', schedule), ('retention', retention)):
        value = (value or '')[:255]
        if value and getattr(job, field) != value:
            setattr(job, field, value)
            changed.append(field)
    if info is not None:
        changed += _apply_job_info(job, info, save=False)
    if system is not None and job.system_id is None:
        job.system, job.organization = system, system.customer
        changed += ['system', 'organization']
    if changed:
        job.save(update_fields=changed)
    return job


def _apply_job_info(job, info, save=True):
    changed = []
    for field, value in (('verification_state', info.verification_state[:10]), ('verified_at', info.verified_at),
                         ('protected_bytes', info.protected_bytes), ('console_path', info.console_path[:500])):
        if getattr(job, field) != value:
            setattr(job, field, value)
            changed.append(field)
    if save and changed:
        job.save(update_fields=changed)
    return changed


def record_replication(connection, info, now=None):
    from .models import BackupReplication
    rep, _ = BackupReplication.objects.get_or_create(
        connection=connection, external_id=info.external_id[:255],
        defaults={'organization': connection.default_customer, 'name': info.name[:255]})
    rep.name, rep.target = info.name[:255], (info.target or '')[:255]
    rep.state = info.state if info.state in {c[0] for c in BackupReplication.STATE_CHOICES} else 'unknown'
    rep.last_run_at = info.last_run_at
    if info.last_success_at:
        rep.last_success_at = info.last_success_at
    rep.lag_seconds = info.lag_seconds
    rep.message = (info.message or '')[:500]
    rep.last_checked_at = now or timezone.now()
    rep.save()
    return rep


def refresh_job_summary(job):
    last = job.runs.order_by('-started_at').first()
    good = job.runs.filter(status__in=GOOD).order_by('-started_at').first()
    job.last_run_at = last.started_at if last else None
    job.last_status = last.status if last else ''
    job.last_success_at = (good.finished_at or good.started_at) if good else None
    job.save(update_fields=['last_run_at', 'last_status', 'last_success_at'])


def record_run(job, external_id, started_at, status, finished_at=None, bytes_processed=None, message=''):
    """Idempotent: a run is identified by (connection, external_id). A repeat
    of an already-final run changes nothing (this is the replay guard); a
    run first seen as `running` is updated when it finishes.
    Returns (run, outcome) with outcome in created / updated / duplicate."""
    if status not in VALID_STATUSES:
        status = RUN_FAILED
    duration = None
    if finished_at and started_at and finished_at >= started_at:
        duration = int((finished_at - started_at).total_seconds())
    external_id = external_id[:255]
    run = BackupRun.objects.filter(connection=job.connection, external_id=external_id).first()
    if run is not None:
        if run.status == RUN_RUNNING and status != RUN_RUNNING:
            run.status, run.finished_at, run.duration_seconds = status, finished_at, duration
            run.bytes_processed, run.message = bytes_processed, message[:5000]
            run.save()
            refresh_job_summary(run.job)
            return run, 'updated'
        return run, 'duplicate'
    try:
        with transaction.atomic():
            run = BackupRun.objects.create(
                job=job, connection=job.connection, external_id=external_id, started_at=started_at,
                finished_at=finished_at, status=status, bytes_processed=bytes_processed,
                duration_seconds=duration, message=message[:5000])
    except IntegrityError:
        return BackupRun.objects.get(connection=job.connection, external_id=external_id), 'duplicate'
    refresh_job_summary(job)
    return run, 'created'


def record_repository(connection, external_id, name, total_bytes=None, used_bytes=None, available=True,
                      message='', now=None):
    repo, created = BackupRepository.objects.get_or_create(
        connection=connection, external_id=external_id[:255],
        defaults={'organization': connection.default_customer, 'name': (name or external_id)[:255]})
    repo.name = (name or external_id)[:255]
    repo.total_bytes, repo.used_bytes = total_bytes, used_bytes
    repo.available, repo.message = bool(available), (message or '')[:500]
    repo.last_checked_at = now or timezone.now()
    repo.save()
    return repo


def poll_connection(connection, now=None):
    """One poll of an API provider. Always records the attempt; only a
    complete success moves `last_poll_at`, so a broken connection ages in the
    UI instead of looking current. Returns {'ok', 'message', counts...}."""
    from .providers import ProviderError, get_backup_provider
    now = now or timezone.now()
    connection.last_poll_attempt_at = now
    provider = get_backup_provider(connection)
    if provider.push:
        connection.save(update_fields=['last_poll_attempt_at'])
        return {'ok': True, 'message': 'Push provider: nothing to poll.', 'runs': 0}
    try:
        since = now - timedelta(days=30) if connection.last_poll_at is None else \
            connection.last_poll_at - timedelta(days=2)
        repos = provider.list_repositories()
        jobs = provider.list_jobs()
        runs = provider.list_runs(since)
        replications = provider.list_replications()
        points, points_error = _list_points(provider)
        server = provider.server_info()
    except ProviderError as exc:
        connection.last_poll_status, connection.last_poll_error = 'error', exc.public_message
        connection.save(update_fields=['last_poll_attempt_at', 'last_poll_status', 'last_poll_error'])
        _record_health(connection, now, error=exc, diagnostic=exc.public_message)
        return {'ok': False, 'message': exc.public_message, 'runs': 0}
    except Exception as exc:  # a provider bug must not stop the other connections
        logger.exception('backup poll failed for connection %s', connection.pk)
        # The exception text stays in the server log: it can carry URLs, hostnames
        # or library internals, and this message is shown in the UI and API.
        connection.last_poll_status, connection.last_poll_error = (
            'error', f'Unexpected error while polling ({exc.__class__.__name__}). See the server log.')
        connection.save(update_fields=['last_poll_attempt_at', 'last_poll_status', 'last_poll_error'])
        _record_health(connection, now, error=exc, diagnostic=connection.last_poll_error)
        return {'ok': False, 'message': connection.last_poll_error, 'runs': 0}

    since_window = since
    rejected = 0
    # Runs first stored while a coverage gap is open were not seen in real
    # time (roadmap 82.16): counted against the gap.
    from events import coverage
    window = coverage.open_window(connection, 'backup')
    late, max_delay = 0, None
    with transaction.atomic():
        for r in repos:
            record_repository(connection, r.external_id, r.name, r.total_bytes, r.used_bytes, r.available,
                              r.message, now)
        for j in jobs:
            ensure_job(connection, j.external_id, j.name, j.system_external_id, j.system_name, j.schedule,
                       j.retention, info=j)
        for rep in replications:
            record_replication(connection, rep, now)
        created = 0
        for run in runs:
            job = ensure_job(connection, run.job_external_id, run.job_name or run.job_external_id,
                             run.system_external_id, run.system_name)
            _, outcome = record_run(job, run.external_id, run.started_at, run.status, run.finished_at,
                                    run.bytes_processed, run.message)
            created += outcome == 'created'
            occurred = run.finished_at or run.started_at
            if outcome == 'created' and coverage.is_late(window, occurred, now):
                late += 1
                d = coverage.delay_seconds(occurred, now)
                max_delay = d if max_delay is None or (d is not None and d > max_delay) else max_delay
        if points is not None:
            record_recovery_points(connection, points, now)
        connection.last_poll_at = now
        connection.last_poll_status, connection.last_poll_error = 'ok', ''
        update = ['last_poll_attempt_at', 'last_poll_at', 'last_poll_status', 'last_poll_error']
        if server or points_error:
            connection.capabilities = dict(server or {}, checked_at=now.isoformat())
            if points_error:
                connection.capabilities['recovery_points_error'] = points_error
            update.append('capabilities')
        connection.save(update_fields=update)
    try:
        from .coverage import suggest_matches
        suggest_matches(connection)
    except Exception:
        logger.exception('asset match suggestions failed for backup connection %s', connection.pk)
    coverage.note_delivered(window, late=late, max_delay=max_delay)
    _record_health(connection, now, window_start=since_window, retrieved=len(runs), committed=len(runs) - rejected,
                   rejected=rejected, times=[r.finished_at or r.started_at for r in runs])
    return {'ok': True, 'message': 'ok', 'runs': created}


def _list_points(provider):
    """(RecoveryPointList or None, error text). Recovery points are optional:
    a provider that cannot list them leaves the rest of the poll intact and
    the points it had stay with their old as-of time (shown as such)."""
    from .providers import ProviderError
    try:
        return provider.list_recovery_points(), ''
    except ProviderError as exc:
        return None, exc.public_message
    except Exception as exc:  # a points bug must not stop the poll
        logger.exception('recovery point listing failed for backup connection %s', provider.connection.pk)
        return None, f'Unexpected error while listing recovery points ({exc.__class__.__name__}). See the server log.'


MAX_POINTS_PER_POLL = 20000


def _point_targets(connection):
    """{job external id: job} and {system external id: system} of a connection."""
    jobs = {j.external_id: j for j in BackupJob.objects.filter(connection=connection).select_related('system')}
    systems = {s.external_id: s for s in ProtectedSystem.objects.filter(connection=connection)}
    return jobs, systems


def _point_owner(job, system, connection):
    """(system, customer) a point belongs to: its job's, else its system's,
    else the connection's default customer."""
    system = system or (job.system if job is not None else None)
    if job is not None and job.organization_id:
        return system, job.organization
    if system is not None and system.customer_id:
        return system, system.customer
    return system, connection.default_customer


def _point_fields(info, job, system, connection):
    system, org = _point_owner(job, system, connection)
    return {'organization': org, 'system': system, 'job': job, 'point_at': info.point_at,
            'label': (info.label or '')[:255], 'kind': (info.kind or '')[:30], 'size_bytes': info.size_bytes,
            'verification_state': (info.verification_state or '')[:10], 'protected': bool(info.protected)}


def _sort_points(connection, listing, existing, now, source):
    """Split a listing into (new rows, changed rows, unchanged pks, seen ids)."""
    from .models import RecoveryPoint
    jobs, systems = _point_targets(connection)
    seen, new, changed, unchanged = set(), [], [], []
    for info in listing.points[:MAX_POINTS_PER_POLL]:
        ext = (info.external_id or '')[:255]
        if not ext or ext in seen:
            continue
        seen.add(ext)
        fields = _point_fields(info, jobs.get(info.job_external_id), systems.get(info.system_external_id),
                               connection)
        point = existing.get(ext)
        if point is None:
            new.append(RecoveryPoint(connection=connection, external_id=ext, source=source, first_seen_at=now,
                                     last_seen_at=now, **fields))
        elif _apply_point(point, fields):
            point.last_seen_at = now
            changed.append(point)
        else:
            unchanged.append(point.pk)
    return new, changed, unchanged, seen


def _delete_pks(model, pks):
    removed = 0
    for i in range(0, len(pks), 500):
        removed += model.objects.filter(pk__in=pks[i:i + 500]).delete()[0]
    return removed


def record_recovery_points(connection, listing, now=None):
    """Mirror the provider's recovery points (read-only). A complete listing
    replaces the connection's inventory points, so pruned points go; a
    partial or job-history listing only adds and refreshes. Returns
    {'created', 'updated', 'removed'}."""
    from .models import POINT_SOURCE_HISTORY, POINT_SOURCE_INVENTORY, RecoveryPoint
    now = now or timezone.now()
    source = POINT_SOURCE_HISTORY if listing.source == 'job_history' else POINT_SOURCE_INVENTORY
    existing = {p.external_id: p for p in RecoveryPoint.objects.filter(connection=connection)}
    new, changed, unchanged, seen = _sort_points(connection, listing, existing, now, source)
    RecoveryPoint.objects.bulk_create(new, batch_size=500)
    RecoveryPoint.objects.bulk_update(changed, list(_POINT_FIELDS) + ['last_seen_at'], batch_size=500)
    for i in range(0, len(unchanged), 500):
        RecoveryPoint.objects.filter(pk__in=unchanged[i:i + 500]).update(last_seen_at=now)
    removed = 0
    if listing.complete and len(listing.points) <= MAX_POINTS_PER_POLL:
        removed = _delete_pks(RecoveryPoint, [p.pk for ext, p in existing.items()
                                              if ext not in seen and p.source == POINT_SOURCE_INVENTORY])
    return {'created': len(new), 'updated': len(changed) + len(unchanged), 'removed': removed}


_POINT_FIELDS = ('organization', 'system', 'job', 'point_at', 'label', 'kind', 'size_bytes', 'verification_state',
                 'protected')


def _apply_point(point, fields):
    """Set `fields` on `point`; True when anything changed."""
    dirty = False
    for k in _POINT_FIELDS:
        current = getattr(point, f'{k}_id') if k in ('organization', 'system', 'job') else getattr(point, k)
        wanted = fields[k].pk if k in ('organization', 'system', 'job') and fields[k] is not None else fields[k]
        if current != wanted:
            setattr(point, k, fields[k])
            dirty = True
    return dirty


def _record_health(connection, now, *, error=None, diagnostic='', window_start=None, retrieved=0, committed=0,
                   rejected=0, times=()):
    """The poll as a monitoring collection (roadmap 82.7). Listing the
    repositories and jobs in the same poll is the bounded probe that makes an
    empty run window a verified quiet one. Run times are validated, never
    taken from list order."""
    try:
        from events import source_health as sh
        from events.source_health_store import record_collection
        from .models import BackupAlert
        open_alerts = None if error else BackupAlert.objects.filter(
            connection=connection, status__in=('open', 'acknowledged')).count()
        record_collection(connection, 'backup', sh.CollectionResult(
            attempted_at=now, window_start=window_start, window_end=now, retrieved=retrieved, processed=retrieved,
            committed=committed, rejected=rejected, error=error, diagnostic=diagnostic,
            verification='' if error else sh.V_PROBE, event_times=list(times), open_alerts=open_alerts,
            duration_ms=int((timezone.now() - now).total_seconds() * 1000)))
    except Exception:
        logger.exception('could not record backup source health for %s', connection.pk)
