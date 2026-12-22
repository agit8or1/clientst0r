"""Snyk scans started from the browser, as queued rows (roadmap 59.19).

The Snyk pages used to run `run_snyk_scan` in a thread of the web process;
the scan was lost (and its row, created inside the thread, never existed or
stayed `running`) when that process or host stopped. Now:

* The view creates the `SnykScan` row with status `pending` in its
  transaction and returns at once.
* Immediate start: after commit a background thread claims the row and runs
  the scan (scans are user-started and the page polls for the result).
* Fallback: the scheduler task `snyk_scan_queue` (`manage.py snyk_scan_queue`,
  a long-lane task) runs any queued scan no web process claimed, and runs a
  scan again whose worker stopped: the claim is a lease (`claimed_until`),
  renewed by nothing, longer than the scan's own 5-minute timeout. After
  `MAX_ATTEMPTS` claims the scan is marked failed.
* A claim is a conditional UPDATE (SQLite, MariaDB and PostgreSQL), so the
  thread and the scheduler, or two scheduler hosts, never run one scan twice
  at the same time. A scan is read-only on the code tree, so running it again
  after a crash is safe.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import timedelta

from django.conf import settings as django_settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

logger = logging.getLogger('core')

LEASE = timedelta(minutes=15)   # the CLI has a 5-minute timeout; comparison and saving come after it
MAX_ATTEMPTS = 2
INTERRUPTED = 'The scan was interrupted twice (the server running it stopped). Start it again.'
SWITCHED_OFF = 'Snyk scanning was switched off or its token removed before the scan ran.'


def queue_scan(scan_type, user, *, prefix='manual', start=True):
    """Create the queued scan row (in the caller's transaction) and start it
    after commit. Returns the row."""
    from core.models import SnykScan, SystemSetting
    settings = SystemSetting.get_settings()
    scan = SnykScan.objects.create(
        scan_id=f'{prefix}-{uuid.uuid4().hex[:8]}', scan_type=scan_type, status='pending',
        severity_threshold=settings.snyk_severity_threshold,
        triggered_by=user if getattr(user, 'pk', None) else None)
    if start:
        transaction.on_commit(lambda: start_now(scan.pk))
    return scan


def start_now(scan_pk):
    """Best-effort immediate start off the request path; the scheduler task
    covers a start that never happens."""
    if not getattr(django_settings, 'SNYK_QUEUE_ASYNC', True):
        run_one(scan_pk)
        return

    def target():
        from django.db import connection
        try:
            run_one(scan_pk)
        finally:
            connection.close()
    threading.Thread(target=target, name='snyk-scan', daemon=True).start()


def _due_filter(now):
    return (Q(status='pending') & (Q(claimed_until__isnull=True) | Q(claimed_until__lt=now))) | Q(
        status='running', claimed_until__isnull=False, claimed_until__lt=now)


def claim(scan_pk, now=None) -> bool:
    from core.models import SnykScan
    now = now or timezone.now()
    return SnykScan.objects.filter(_due_filter(now), pk=scan_pk, cancel_requested=False,
                                   attempts__lt=MAX_ATTEMPTS).update(
        status='running', claimed_until=now + LEASE, attempts=F('attempts') + 1) == 1


def _fail(scan_pk, message):
    from core.models import SnykScan
    SnykScan.objects.filter(pk=scan_pk, status__in=('pending', 'running')).update(
        status='failed', error_message=message, completed_at=timezone.now(), claimed_until=None)


def run_one(scan_pk) -> bool:
    """Claim and run one queued scan. False when it was not due or another
    worker holds it."""
    from django.core.management import call_command
    from core.models import SnykScan, SystemSetting
    if not claim(scan_pk):
        return False
    scan = SnykScan.objects.get(pk=scan_pk)
    settings = SystemSetting.get_settings()
    if not (settings.snyk_enabled and settings.snyk_api_token):
        _fail(scan_pk, SWITCHED_OFF)
        return True
    try:
        call_command('run_snyk_scan', scan_id=scan.scan_id, user_id=scan.triggered_by_id,
                     scan_type=scan.scan_type)
    except Exception:  # the command records its own failures; this guards the worker
        logger.exception('Queued Snyk scan %s raised', scan.scan_id)
        _fail(scan_pk, 'The scan failed. Details are in the server log.')
    return True


def tick(limit=3, budget_seconds=1200) -> dict:
    """Run queued or interrupted scans (oldest first), then fail the ones
    that were interrupted too often."""
    from core.models import SnykScan
    now = timezone.now()
    started = time.monotonic()
    failed = 0
    for pk in SnykScan.objects.filter(_due_filter(now), attempts__gte=MAX_ATTEMPTS).values_list('pk', flat=True):
        _fail(pk, INTERRUPTED)
        failed += 1
    due = list(SnykScan.objects.filter(_due_filter(now), cancel_requested=False, attempts__lt=MAX_ATTEMPTS)
               .order_by('started_at', 'pk').values_list('pk', flat=True)[:limit])
    ran = 0
    for pk in due:
        if time.monotonic() - started > budget_seconds:
            break
        ran += 1 if run_one(pk) else 0
    return {'due': len(due), 'ran': ran, 'failed': failed}
