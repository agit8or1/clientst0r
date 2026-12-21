"""Coordination between application hosts (roadmap 59.12, docs/HIGH_AVAILABILITY.md).

Both models are only rows in the shared database: the scheduler runner lease and
the table behind the optional database-backed shared cache. Neither needs a
service besides the database.
"""
from django.db import models


class SchedulerLease(models.Model):
    """Which scheduler process is the runner (roadmap 59.12).

    With two or more application hosts every host may have the scheduler timer
    enabled. Only the process holding the lease for its lane runs tasks; the
    others stand by and take over once the holder stops renewing it (the host
    died, the process was killed) and `expires_at` has passed. Database-backed
    so it needs no extra service and works on SQLite and MariaDB alike; taken
    and renewed with conditional UPDATEs (core/scheduler_lease.py), never with
    a read-then-write.

    The lease decides who runs; ScheduledTask.claim() still guards each task,
    so a holder that lost its lease in the middle of a task cannot cause that
    task to run twice.
    """
    name = models.CharField(max_length=64, unique=True)
    holder = models.CharField(max_length=200, blank=True, default='')
    acquired_at = models.DateTimeField(null=True, blank=True)
    renewed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    previous_holder = models.CharField(max_length=200, blank=True, default='')
    takeovers = models.PositiveIntegerField(
        default=0, help_text='Times the lease was taken from a holder that let it expire.')
    taken_over_from = models.CharField(
        max_length=200, blank=True, default='',
        help_text='The holder the latest takeover replaced (a runner that stopped renewing).')
    taken_over_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'core_scheduler_lease'

    def __str__(self):
        return f'{self.name}: {self.holder or "free"}'


class SharedCacheEntry(models.Model):
    """The table of the optional shared cache (SHARED_CACHE_BACKEND=database).

    Django's DatabaseCache reads and writes this table with its own SQL; the
    model exists so a migration creates it (same columns as `manage.py
    createcachetable`) and no install needs an extra setup step. Holds the
    counters, one-time tokens and nonces that must be the same on every
    application host: rate limits, the mobile two-factor step, the browser
    extension's unlock nonce (config/shared_cache.py)."""
    cache_key = models.CharField(max_length=255, primary_key=True)
    value = models.TextField()
    expires = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'core_shared_cache'
