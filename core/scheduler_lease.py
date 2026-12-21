"""Exactly one scheduler runner per lane, across hosts (roadmap 59.12).

Every application host may run the scheduler timer; the process that holds the
lane's SchedulerLease row runs the tasks, every other process stands by and
exits. The holder renews the lease from a heartbeat thread while it works. When
the holder stops renewing (host down, process killed, database unreachable from
that host) the lease expires after `ttl` seconds and the next runner to start on
any host takes it over.

Everything is a conditional UPDATE on one row, so the database settles races:
of two processes that both see an expired lease, only one UPDATE matches.
Works on SQLite and MariaDB; no cache or external lock service is involved.

Clocks: expiry is computed from the clock of the host writing it, so hosts must
keep their clocks in sync (NTP). The default TTL (120 s) is far larger than
normal NTP skew; a host whose clock runs ahead could take over early, in which
case ScheduledTask.claim() still keeps any task from running twice.
"""
import logging
import os
import socket
import threading
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, close_old_connections, connection, models, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 120


def lease_ttl_seconds():
    try:
        ttl = int(getattr(settings, 'SCHEDULER_LEASE_SECONDS', DEFAULT_TTL_SECONDS))
    except (TypeError, ValueError):
        ttl = DEFAULT_TTL_SECONDS
    return max(ttl, 10)


def lease_name_for_lane(lane):
    """`all` and `short` share one lease: on a host with one scheduler unit
    `all` is the runner, on a two-unit host `short` is; either way exactly one
    of them may run the short tasks. The long lane has its own lease."""
    return 'scheduler-long' if lane == 'long' else 'scheduler'


def new_holder_id():
    return f'{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}'


def _model():
    from core.models import SchedulerLease
    return SchedulerLease


def acquire(name, holder, ttl=None):
    """Take or renew the lease. True only if `holder` holds it afterwards."""
    Lease = _model()
    ttl = ttl or lease_ttl_seconds()
    now = timezone.now()
    expires = now + timedelta(seconds=ttl)
    if renew(name, holder, ttl):
        return True
    free = models.Q(holder='') | models.Q(expires_at__isnull=True) | models.Q(expires_at__lte=now)
    released = models.Q(holder='')
    taken = Lease.objects.filter(name=name).filter(free).update(
        previous_holder=models.F('holder'),
        # A takeover is taking the lease from a holder that let it expire; a
        # released lease (holder '') is not one.
        takeovers=models.Case(
            models.When(released, then=models.F('takeovers')),
            default=models.F('takeovers') + 1,
        ),
        taken_over_from=models.Case(
            models.When(released, then=models.F('taken_over_from')),
            default=models.F('holder'),
        ),
        taken_over_at=models.Case(
            models.When(released, then=models.F('taken_over_at')),
            default=models.Value(now),
        ),
        holder=holder, acquired_at=now, renewed_at=now, expires_at=expires,
    )
    if taken:
        return True
    if Lease.objects.filter(name=name).exists():
        return False
    try:
        with transaction.atomic():
            Lease.objects.create(name=name, holder=holder, acquired_at=now,
                                 renewed_at=now, expires_at=expires)
        return True
    except IntegrityError:
        # Another runner created the row between our check and our insert.
        return False


def renew(name, holder, ttl=None):
    """Extend a lease this holder still holds and that has not expired.

    An expired lease is not renewed here even if nobody took it yet: the
    holder goes through acquire() like everyone else, so "expired" means the
    same thing to every process."""
    ttl = ttl or lease_ttl_seconds()
    now = timezone.now()
    return bool(_model().objects.filter(name=name, holder=holder, expires_at__gt=now).update(
        renewed_at=now, expires_at=now + timedelta(seconds=ttl),
    ))


def release(name, holder):
    """Give the lease up at the end of a run so a standby can start at once."""
    return bool(_model().objects.filter(name=name, holder=holder).update(
        previous_holder=holder, holder='', expires_at=None,
    ))


def current(name):
    return _model().objects.filter(name=name).first()


class LeaseKeeper(threading.Thread):
    """Renews the lease every ttl/3 seconds while the runner works.

    `lost` is set when a renewal finds the lease no longer ours (it expired and
    another runner took it), or when renewals kept failing until the lease's
    expiry passed. The runner checks `lost` before each task and stops; a task
    already started finishes under its own ScheduledTask claim."""

    def __init__(self, name, holder, ttl=None):
        super().__init__(name=f'scheduler-lease-{name}', daemon=True)
        self.lease_name = name
        self.holder = holder
        self.ttl = ttl or lease_ttl_seconds()
        self.interval = max(self.ttl / 3.0, 1.0)
        self.lost = threading.Event()
        self._stop_event = threading.Event()
        self.renewals = 0

    def run(self):
        last_ok = timezone.now()
        try:
            while not self._stop_event.wait(self.interval):
                if self._renew_once(last_ok):
                    last_ok = timezone.now()
                if self.lost.is_set():
                    return
        finally:
            # This thread's own database connection.
            connection.close()

    def _renew_once(self, last_ok):
        try:
            close_old_connections()
            if renew(self.lease_name, self.holder, self.ttl):
                self.renewals += 1
                return True
            self.lost.set()
            logger.warning('Scheduler lease %s lost by %s', self.lease_name, self.holder)
        except Exception:  # database briefly unavailable or locked
            logger.warning('Scheduler lease %s renewal failed', self.lease_name, exc_info=True)
            if timezone.now() - last_ok >= timedelta(seconds=self.ttl):
                self.lost.set()
        return False

    def stop(self):
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=self.interval + 5)
