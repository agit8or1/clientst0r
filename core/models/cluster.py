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


class ClusterHost(models.Model):
    """One row per application host that ran the scheduler recently (59.18).

    run_scheduler writes it once a minute on every host, runner or standby
    (core/upgrade/coordination.py). The updater reads it: on an install set up
    as multi-host (CLUSTER_MULTI_HOST) an upgrade is refused while another host
    is still running, and on any install a second host seen recently is reported
    as a warning. Never deleted automatically; an old row only stops counting."""
    host_id = models.CharField(max_length=200, unique=True)
    last_seen_at = models.DateTimeField()
    version = models.CharField(max_length=64, blank=True, default='')
    pid = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        db_table = 'core_cluster_host'

    def __str__(self):
        return f'{self.host_id} (v{self.version or "?"}, {self.last_seen_at:%Y-%m-%d %H:%M})'


class UpgradeCoordination(models.Model):
    """The database-backed upgrade lock and maintenance flag (59.18).

    One row (name 'upgrade'). Apply takes the lock with a conditional UPDATE in
    addition to the per-host flock, so only one host can start an upgrade; it
    expires (`expires_at`, renewed while the upgrade runs on a multi-host
    install) so a crashed upgrade never blocks the next one for good. On a
    multi-host install the flag makes every other host serve the maintenance
    page while the upgrade's update script runs; it lapses when the upgrading
    process stops renewing it. The upgrading host itself keeps using the
    maintenance file (core/maintenance.py), which works while a SQLite
    migration holds the database's write lock. `installed_version` is the
    release the last successful upgrade installed: a host still running an
    older release serves the maintenance page instead of old code against the
    new schema (multi-host installs only)."""
    name = models.CharField(max_length=32, unique=True)
    holder = models.CharField(max_length=200, blank=True, default='')
    host_id = models.CharField(max_length=200, blank=True, default='')
    acquired_at = models.DateTimeField(null=True, blank=True)
    renewed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    maintenance = models.BooleanField(default=False)
    maintenance_since = models.DateTimeField(null=True, blank=True)
    maintenance_expires_at = models.DateTimeField(null=True, blank=True)
    target_version = models.CharField(max_length=64, blank=True, default='')
    target_ref = models.CharField(max_length=128, blank=True, default='')
    stage = models.CharField(max_length=32, blank=True, default='')
    status = models.CharField(max_length=32, blank=True, default='')
    installed_version = models.CharField(max_length=64, blank=True, default='')
    installed_by_host = models.CharField(max_length=200, blank=True, default='')
    updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'core_upgrade_coordination'

    def __str__(self):
        return f'{self.name}: {self.holder or "free"}'
