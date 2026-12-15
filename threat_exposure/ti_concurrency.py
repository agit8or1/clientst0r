"""119.29 Configurable concurrency of the threat intelligence background jobs.

At most `intel_job_concurrency` (module settings, 1..8, default 2) Phase 119
jobs run at the same time across every scheduler and command process, and
never two of the same kind. A running job holds an IntelJobLease row: its
slot number is unique and below the limit, and its task is unique, so the
database decides atomically (an insert either wins or raises IntegrityError,
on SQLite and PostgreSQL alike). A job that finds no free slot skips with
the reason and runs again on its next schedule; nothing is queued twice.
Leases expire after LEASE_HOURS so a killed process never blocks the jobs.

    run_leased(task, fn) -> str   fn() inside a lease, or the skip reason
"""
from __future__ import annotations

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

LEASE_HOURS = 6
MAX_CONCURRENCY = 8


def limit():
    try:
        from . import access
        return max(1, min(int(access.module_settings().intel_job_concurrency or 1), MAX_CONCURRENCY))
    except Exception:  # noqa: BLE001 - one at a time when the setting cannot be read
        return 1


def acquire(task, now=None):
    """The lease (or None, reason)."""
    from .models import IntelJobLease
    now = now or timezone.now()
    IntelJobLease.objects.filter(expires_at__lte=now).delete()
    if IntelJobLease.objects.filter(task=task).exists():
        return None, f'skipped: {task} is already running; it runs again at its next schedule.'
    n = limit()
    for slot in range(n):
        try:
            with transaction.atomic():
                return IntelJobLease.objects.create(slot=slot, task=task, started_at=now,
                                                    expires_at=now + timedelta(hours=LEASE_HOURS)), ''
        except IntegrityError:
            if IntelJobLease.objects.filter(task=task).exists():
                return None, f'skipped: {task} is already running; it runs again at its next schedule.'
            continue
    running = ', '.join(IntelJobLease.objects.order_by('slot').values_list('task', flat=True))
    return None, (f'deferred: {n} threat intelligence job(s) already running ({running}); the limit is set in the '
                  f'module settings. {task} runs again at its next schedule.')


def release(lease):
    from .models import IntelJobLease
    if lease is not None:
        IntelJobLease.objects.filter(pk=lease.pk).delete()


def run_leased(task, fn, write=lambda m: None):
    lease, reason = acquire(task)
    if lease is None:
        write(reason)
        return reason
    try:
        return fn()
    finally:
        release(lease)
