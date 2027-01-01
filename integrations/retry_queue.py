"""Integration retries as queued rows (roadmap 59.24).

"Retry now" on the integration health page (and on the dashboard strip) used
to run the connection's sync in a thread of the web process, guarded by a
15-minute lock: the retry was lost when that process stopped, and a longer
sync could be started twice. Now, like the queued Snyk scans (59.19,
core.snyk_queue):

* `health_overview.request_retry` writes an `IntegrationRetry` row in its
  transaction. `active_key` is unique while the retry is unfinished, so the
  database keeps one retry per connection.
* Immediate start: after commit a background thread claims and runs the row.
* Fallback: the scheduler task `integration_retry_queue` (long lane) runs a
  retry no web process started, and runs one again whose worker stopped.

A claim is a conditional UPDATE that stores the worker's own id and a lease
(`claimed_by`, `claimed_until`). A sync may take longer than any sensible
fixed lease, so a `LeaseKeeper` thread renews it while the sync runs, each
renewal one autocommitted UPDATE: no transaction stays open. The keeper is
stopped when the sync ends and dies with the process; LEASE after the last
renewal the row is due again. Every later write names the worker's id, so one
that lost its lease (the database was unreachable, or the process was
suspended) changes nothing and the new owner's result stands.

`MAX_ATTEMPTS` counts interrupted runs only: a sync that ran and failed is a
result, recorded at once. A PSA or RMM sync holds the connection's own sync
lock, which outlives a killed process by up to 30 minutes, and the scheduled
sync takes the same lock; a retry that meets it waits (`not_before`) without
using an attempt, for at most MAX_WAIT.

Running again after a crash is what the next scheduled sync would do anyway:
each retry function is the scheduled per-connection sync, which finds its
records by the provider's own ids and updates them.

The requester's right to sync the connection is checked again just before the
run, in the customer view they asked from: a retry is not run for somebody who
was deactivated or lost the permission in the meantime.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

from django.db import IntegrityError, close_old_connections, connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from . import health

logger = logging.getLogger('integrations.retry_queue')

LEASE = timedelta(minutes=5)
RENEW_SECONDS = 60
MAX_RUN = timedelta(hours=3)      # a sync that hangs longer stops being renewed
MAX_ATTEMPTS = 3
WAIT = timedelta(minutes=2)       # between tries while another sync holds the connection
MAX_WAIT = timedelta(hours=2)
KEEP = timedelta(days=30)

INTERRUPTED = (f'The sync was interrupted {MAX_ATTEMPTS} times (the server process running it stopped). '
               'Start the retry again.')
WAITED_TOO_LONG = 'Another sync of this connection was still running; the retry was given up.'
WAITING = 'Waiting for another sync of this connection to finish.'
SOURCE_OFF = 'This type of integration was switched off before the retry ran.'
CONNECTION_GONE = 'The connection no longer exists.'
CONNECTION_OFF = 'The connection was turned off before the retry ran.'
REQUESTER_GONE = 'The person who asked for the retry no longer has an active account.'
REQUESTER_REFUSED = 'The person who asked for the retry may no longer sync this connection.'


class Refused(Exception):
    """The retry may not run any more; the text says why."""


def _model():
    from .models import IntegrationRetry
    return IntegrationRetry


def key_for(source_key, pk):
    return f'{source_key}:{pk}'


# -- queueing -----------------------------------------------------------------

def enqueue(source_key, pk, name, user, scope_org_id):
    """Write the queued row in the caller's transaction. None when this
    connection already has an unfinished retry (the unique key decides)."""
    Retry = _model()
    fail_interrupted(active_key=key_for(source_key, pk))
    try:
        with transaction.atomic():
            return Retry.objects.create(
                source=source_key, connection_id=pk, connection_name=(name or '')[:255],
                active_key=key_for(source_key, pk), requested_by=user,
                in_customer_view=scope_org_id is not None, scope_organization_id=scope_org_id)
    except IntegrityError:
        return None


def due_id(source_key, pk):
    """The unfinished retry of this connection when no worker holds it."""
    return (_model().objects.filter(_due_filter(timezone.now()), active_key=key_for(source_key, pk))
            .values_list('pk', flat=True).first())


def active_states():
    """{'<source>:<pk>': 'queued' | 'running'} of every unfinished retry."""
    return dict(_model().objects.filter(active_key__isnull=False).values_list('active_key', 'status'))


# -- claim and lease ----------------------------------------------------------

def _due_filter(now):
    Retry = _model()
    return (Q(status=Retry.QUEUED) & (Q(not_before__isnull=True) | Q(not_before__lte=now))) | Q(
        status=Retry.RUNNING, claimed_until__lt=now)


def claim(job_id, worker, now=None) -> bool:
    Retry = _model()
    now = now or timezone.now()
    return Retry.objects.filter(_due_filter(now), pk=job_id, attempts__lt=MAX_ATTEMPTS).update(
        status=Retry.RUNNING, claimed_by=worker, claimed_until=now + LEASE, attempts=F('attempts') + 1,
        started_at=now, not_before=None, message='') == 1


def _held(job_id, worker):
    return _model().objects.filter(pk=job_id, status=_model().RUNNING, claimed_by=worker)


def renew(job_id, worker, now=None) -> bool:
    """Extend the lease. False when another worker has the retry. A lease that
    ran out but was not taken is still this worker's."""
    return _held(job_id, worker).update(claimed_until=(now or timezone.now()) + LEASE) == 1


class LeaseKeeper(threading.Thread):
    """Renews one claim until stop(), until it is lost, or for MAX_RUN."""

    def __init__(self, job_id, worker, interval=None, max_run=None):
        super().__init__(name=f'integration-retry-lease-{job_id}', daemon=True)
        self.job_id, self.worker = job_id, worker
        self.interval = interval or RENEW_SECONDS
        self.max_run = (max_run or MAX_RUN).total_seconds()
        self._stopped = threading.Event()

    def run(self):
        ends = time.monotonic() + self.max_run
        try:
            while not self._stopped.wait(self.interval):
                if time.monotonic() > ends:
                    logger.error('integration retry %s has run too long; its lease is no longer renewed', self.job_id)
                    return
                if not self._renew_once():
                    return
        finally:
            connection.close()      # this thread's own

    def _renew_once(self):
        try:
            close_old_connections()
            if renew(self.job_id, self.worker):
                return True
            logger.warning('integration retry %s: lease lost by %s', self.job_id, self.worker)
            return False
        except Exception:  # database briefly locked or unreachable: try again at the next interval
            logger.warning('integration retry %s: lease renewal failed', self.job_id, exc_info=True)
            return True

    def stop(self):
        self._stopped.set()
        if self.is_alive():
            self.join(timeout=30)


# -- running ------------------------------------------------------------------

def _requester(job):
    user = job.requested_by
    if user is None or not user.is_active:
        raise Refused(REQUESTER_GONE)
    return user


def _check_right(job, source, conn):
    """The checks of health_views and request_retry, against today's rows."""
    from psa.visibility import is_msp_staff
    user = _requester(job)
    scope = job.scope_organization
    if job.in_customer_view and scope is None:      # never widened to the global view
        raise Refused(REQUESTER_REFUSED)
    request = SimpleNamespace(user=user, current_organization=scope)
    if not (is_msp_staff(user) and source.queryset(request).filter(pk=conn.pk).exists()
            and source.can_retry(request, conn)):
        raise Refused(REQUESTER_REFUSED)


def _target(job):
    """(source, connection) as they are now."""
    from .health_overview import SOURCES_BY_KEY
    source = SOURCES_BY_KEY.get(job.source)
    if source is None or source.retry is None or not source.enabled():
        raise Refused(SOURCE_OFF)
    conn = source.model()._default_manager.filter(pk=job.connection_id).first()
    if conn is None:
        raise Refused(CONNECTION_GONE)
    return source, conn


def run_one(job_id) -> bool:
    """Claim and run one retry. False when it was not due or another worker
    holds it. Never raises for a failing sync."""
    from core.scheduler_lease import new_holder_id
    worker = new_holder_id()
    if not claim(job_id, worker):
        return False
    job = _model().objects.select_related('requested_by', 'scope_organization').get(pk=job_id)
    conn = None
    try:
        source, conn = _target(job)
        if not source.active(conn):
            raise Refused(CONNECTION_OFF)
        _check_right(job, source, conn)
    except Refused as exc:
        _finish(job, worker, conn, False, str(exc))
        return True
    _sync(job, worker, source, conn)
    return True


def _sync(job, worker, source, conn):
    from .sync import SyncAlreadyRunning
    keeper = LeaseKeeper(job.pk, worker)
    keeper.start()
    try:
        ok, message = source.retry(conn)
    except SyncAlreadyRunning:
        keeper.stop()
        _wait(job, worker, conn)
        return
    except Exception as exc:  # recorded, never raised into the worker
        logger.exception('integration retry failed for %s %s', job.source, job.connection_id)
        ok, message = False, f'Retry failed ({exc.__class__.__name__}). See the server log.'
    finally:
        keeper.stop()
    _finish(job, worker, conn, ok, message)


def _wait(job, worker, conn):
    """Another sync holds the connection: queue again, attempt given back."""
    now = timezone.now()
    if now - job.requested_at > MAX_WAIT:
        _finish(job, worker, conn, False, WAITED_TOO_LONG)
        return
    _held(job.pk, worker).update(
        status=_model().QUEUED, claimed_by='', claimed_until=None, not_before=now + WAIT,
        attempts=F('attempts') - 1, message=WAITING)


def _finish(job, worker, conn, ok, message):
    """Record the result and its audit entry together, if still the owner."""
    if not _close(_held(job.pk, worker), job, conn, ok, message):
        logger.warning('integration retry %s: result of %s dropped, its lease was lost', job.pk, worker)


def _close(rows, job, conn, ok, message) -> bool:
    Retry = _model()
    message = (health.redact_for(conn, message or '') if conn is not None else health.redact(message or ''))[:1000]
    with transaction.atomic():
        closed = rows.update(status=Retry.DONE if ok else Retry.FAILED, message=message, active_key=None,
                             claimed_until=None, not_before=None, finished_at=timezone.now())
        if closed:
            _audit_result(job, conn, ok, message)
    return bool(closed)


def _audit_result(job, conn, ok, message):
    from audit.models import AuditLog

    from .health_overview import SOURCES_BY_KEY
    source = SOURCES_BY_KEY.get(job.source)
    AuditLog.log(
        user=job.requested_by, action='sync',
        organization=getattr(conn, 'organization', None) if conn is not None else job.scope_organization,
        object_type='integration_retry', object_id=job.connection_id,
        object_repr=key_for(job.source, job.connection_id), success=ok,
        description=(f'Retry of {source.group if source else job.source} connection "{job.connection_name}" '
                     f'{"finished" if ok else "failed"}: {message}')[:1000],
        extra_data={'source': job.source, 'connection': str(job.connection_id), 'name': job.connection_name,
                    'attempts': job.attempts})


# -- scheduler ----------------------------------------------------------------

def fail_interrupted(**only) -> int:
    """Fail the retries whose last allowed attempt was interrupted too."""
    Retry = _model()
    now = timezone.now()
    due = _due_filter(now)
    failed = 0
    for job in (Retry.objects.filter(due, attempts__gte=MAX_ATTEMPTS, **only)
                .select_related('requested_by', 'scope_organization')):
        try:
            conn = _target(job)[1]
        except Refused:
            conn = None
        # The same condition inside the UPDATE: a worker that renewed in between keeps it.
        failed += _close(Retry.objects.filter(due, pk=job.pk, attempts__gte=MAX_ATTEMPTS), job, conn, False,
                         INTERRUPTED)
    return failed


def tick(limit=10, budget_seconds=1200) -> dict:
    """Run queued or interrupted retries, oldest first; prune old rows."""
    Retry = _model()
    started = time.monotonic()
    failed = fail_interrupted()
    due = list(Retry.objects.filter(_due_filter(timezone.now()), attempts__lt=MAX_ATTEMPTS)
               .order_by('requested_at', 'pk').values_list('pk', flat=True)[:limit])
    ran = 0
    for job_id in due:
        if time.monotonic() - started > budget_seconds:
            break
        ran += run_guarded(job_id)
    return {'due': len(due), 'ran': ran, 'failed': failed, 'pruned': prune()}


def run_guarded(job_id) -> int:
    """run_one for a thread or the scheduler: never raises."""
    try:
        return int(run_one(job_id))
    except Exception:  # the database, or a check: the lease runs out and it is tried again
        logger.exception('integration retry %s could not be run', job_id)
        return 0


def prune(now=None) -> int:
    Retry = _model()
    return Retry.objects.filter(status__in=(Retry.DONE, Retry.FAILED),
                                finished_at__lt=(now or timezone.now()) - KEEP).delete()[0]
