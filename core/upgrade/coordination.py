"""Upgrades on installs with more than one application host (roadmap 59.18).

Three things that used to exist only on the host running the upgrade:

* the apply lock (a per-host flock, core.upgrade.journal.upgrade_lock): Apply
  now also takes a database lock (UpgradeCoordination row 'upgrade') with a
  conditional UPDATE, so two hosts can never start an upgrade at once. It
  expires (UPGRADE_LOCK_SECONDS, renewed every minute while an upgrade runs on
  a multi-host install), and a lock left by a process of this host that no
  longer exists is free at once, so a crashed upgrade never blocks the next;
* the maintenance flag (core.maintenance): on a multi-host install the
  upgrading process also sets the flag in the database for the whole run of
  the update script, and the other hosts serve the maintenance page while it
  is set. It lapses CLUSTER_MAINTENANCE_SECONDS after the upgrading process
  stops renewing it (crash, killed host) and two hours after it was set at the
  latest. The upgrading host keeps reading only its file flag, which needs no
  database (a SQLite migration holds the write lock);
* the upgrade's progress: the stage and status are mirrored to the same row,
  shown by `manage.py upgrade_status` on every host.

"Multi-host" is explicit: CLUSTER_MULTI_HOST=True on every host. Nothing is
guessed from the network. Every scheduler run (runner or standby) writes a
heartbeat row for its host (ClusterHost); with the setting on, an upgrade is
refused while another host's heartbeat is younger than
CLUSTER_HOST_ALIVE_SECONDS (the documented procedure stops the other hosts
first), and the automatic (nightly) upgrade is refused outright. With the
setting off, another host seen in the last CLUSTER_HOST_SEEN_SECONDS is only
reported as a warning, so a single host behaves as before.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import uuid
from contextlib import contextmanager
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, close_old_connections, connection, models, transaction
from django.utils import timezone

logger = logging.getLogger('core')

LOCK_NAME = 'upgrade'
DEFAULT_LOCK_SECONDS = 20 * 60
CLUSTER_MAINTENANCE_SECONDS = 10 * 60
MAINTENANCE_MAX_SECONDS = 2 * 60 * 60
RENEW_SECONDS = 60
CLUSTER_HOST_SEEN_SECONDS = 15 * 60
PROCEDURE = 'docs/HIGH_AVAILABILITY.md#upgrading'


class Refused(Exception):
    """The upgrade must not start on this host now."""


def multi_host() -> bool:
    return bool(getattr(settings, 'CLUSTER_MULTI_HOST', False))


def host_id() -> str:
    return (getattr(settings, 'CLUSTER_HOST_ID', '') or '').strip() or socket.gethostname()


def _alive_seconds() -> int:
    try:
        return max(int(getattr(settings, 'CLUSTER_HOST_ALIVE_SECONDS', 180)), 30)
    except (TypeError, ValueError):
        return 180


def _lock_seconds() -> int:
    try:
        return max(int(getattr(settings, 'UPGRADE_LOCK_SECONDS', DEFAULT_LOCK_SECONDS)), 60)
    except (TypeError, ValueError):
        return DEFAULT_LOCK_SECONDS


def _models():
    from core.models import ClusterHost, UpgradeCoordination
    return ClusterHost, UpgradeCoordination


# --- host heartbeats -------------------------------------------------------

def record_heartbeat(now=None) -> bool:
    """Called by every run_scheduler process. Never raises."""
    ClusterHost, _ = _models()
    from config.version import VERSION
    now = now or timezone.now()
    try:
        fields = {'last_seen_at': now, 'version': VERSION[:64], 'pid': os.getpid()}
        if ClusterHost.objects.filter(host_id=host_id()).update(**fields):
            return True
        try:
            with transaction.atomic():
                ClusterHost.objects.create(host_id=host_id(), **fields)
        except IntegrityError:
            ClusterHost.objects.filter(host_id=host_id()).update(**fields)
        return True
    except Exception:
        logger.warning('could not record the cluster heartbeat', exc_info=True)
        return False


def other_hosts(within_seconds: int, now=None) -> list:
    """Hosts other than this one whose scheduler ran in the last `within_seconds`."""
    ClusterHost, _ = _models()
    now = now or timezone.now()
    return list(ClusterHost.objects.filter(last_seen_at__gte=now - timedelta(seconds=within_seconds))
                .exclude(host_id=host_id()).order_by('host_id'))


def _describe(hosts) -> str:
    now = timezone.now()
    return ', '.join(f'{h.host_id} (v{h.version or "?"}, {int((now - h.last_seen_at).total_seconds())} s ago)'
                     for h in hosts)


def check_hosts(*, auto: bool = False) -> list[str]:
    """Raise Refused when this upgrade must not run here; return warnings otherwise."""
    if multi_host():
        if auto:
            raise Refused('This install is set up for several application hosts (CLUSTER_MULTI_HOST), '
                          'so the automatic update does not run: it would upgrade one host while the '
                          f'others keep running the old release. Upgrade by hand following {PROCEDURE}, '
                          'and keep clientst0r-auto-update.timer disabled on every host.')
        try:
            alive = other_hosts(_alive_seconds())
        except Exception as e:
            raise Refused(f'Could not read the application host heartbeats ({e}); on a multi-host '
                          'install the upgrade only starts once the other hosts are known to be stopped.')
        if alive:
            raise Refused(f'Other application hosts are still running: {_describe(alive)}. Stop gunicorn '
                          f'and the scheduler timers on every other host ({PROCEDURE}, step 3), wait '
                          f'{_alive_seconds()} s, then apply again on this host.')
        return []
    try:
        seen = other_hosts(CLUSTER_HOST_SEEN_SECONDS)
    except Exception:
        return []
    if seen:
        return [f'Other application hosts ran the scheduler against this database recently: '
                f'{_describe(seen)}. If this install has more than one application host, set '
                f'CLUSTER_MULTI_HOST=True on every host and upgrade following {PROCEDURE}; this '
                'upgrade only changes this host.']
    return []


# --- the database lock -----------------------------------------------------

def new_holder_id() -> str:
    return f'{host_id()}:{os.getpid()}:{uuid.uuid4().hex[:8]}'


def _holder_dead_here(holder: str) -> bool:
    """True when `holder` was a process of this host that no longer exists."""
    parts = (holder or '').rsplit(':', 2)
    if len(parts) != 3 or parts[0] != host_id():
        return False
    try:
        pid = int(parts[1])
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (ValueError, PermissionError, OSError):
        return False
    return False


def acquire(holder: str, now=None) -> tuple[bool, object]:
    """Take the lock. Returns (won, row)."""
    _, Row = _models()
    now = now or timezone.now()
    expires = now + timedelta(seconds=_lock_seconds())
    row = Row.objects.filter(name=LOCK_NAME).first()
    if row is None:
        try:
            with transaction.atomic():
                row = Row.objects.create(name=LOCK_NAME, holder=holder, host_id=host_id(), acquired_at=now,
                                         renewed_at=now, expires_at=expires, stage='started',
                                         status='running', updated_at=now)
            return True, row
        except IntegrityError:
            row = Row.objects.filter(name=LOCK_NAME).first()
    free = models.Q(holder='') | models.Q(expires_at__isnull=True) | models.Q(expires_at__lte=now)
    if row is not None and row.holder and _holder_dead_here(row.holder):
        free |= models.Q(holder=row.holder)
    won = Row.objects.filter(name=LOCK_NAME).filter(free).update(
        holder=holder, host_id=host_id(), acquired_at=now, renewed_at=now, expires_at=expires,
        stage='started', status='running', maintenance=False, maintenance_since=None,
        maintenance_expires_at=None, target_version='', target_ref='', updated_at=now)
    return bool(won), Row.objects.filter(name=LOCK_NAME).first()


def renew(holder: str, *, stage: str = '', status: str = '') -> bool:
    _, Row = _models()
    now = timezone.now()
    fields = {'renewed_at': now, 'expires_at': now + timedelta(seconds=_lock_seconds()), 'updated_at': now}
    if stage:
        fields['stage'] = stage[:32]
    if status:
        fields['status'] = status[:32]
    qs = Row.objects.filter(name=LOCK_NAME, holder=holder)
    won = qs.update(**fields)
    # The maintenance flag lapses unless renewed with the lock.
    qs.filter(maintenance=True).update(
        maintenance_expires_at=now + timedelta(seconds=CLUSTER_MAINTENANCE_SECONDS))
    return bool(won)


def release(holder: str, *, status: str = '') -> bool:
    _, Row = _models()
    now = timezone.now()
    fields = {'holder': '', 'expires_at': None, 'maintenance': False, 'maintenance_expires_at': None,
              'updated_at': now}
    if status:
        fields['status'] = status[:32]
    return bool(Row.objects.filter(name=LOCK_NAME, holder=holder).update(**fields))


def set_maintenance(holder: str, *, target_version: str = '', target_ref: str = '') -> bool:
    _, Row = _models()
    now = timezone.now()
    return bool(Row.objects.filter(name=LOCK_NAME, holder=holder).update(
        maintenance=True, maintenance_since=now,
        maintenance_expires_at=now + timedelta(seconds=CLUSTER_MAINTENANCE_SECONDS),
        target_version=str(target_version or '')[:64], target_ref=str(target_ref or '')[:128],
        updated_at=now))


def clear_maintenance(holder: str) -> bool:
    _, Row = _models()
    return bool(Row.objects.filter(name=LOCK_NAME, holder=holder).update(
        maintenance=False, maintenance_expires_at=None, updated_at=timezone.now()))


def record_installed(holder: str, version: str) -> bool:
    _, Row = _models()
    return bool(Row.objects.filter(name=LOCK_NAME, holder=holder).update(
        installed_version=str(version or '')[:64], installed_by_host=host_id(), updated_at=timezone.now()))


def state():
    _, Row = _models()
    return Row.objects.filter(name=LOCK_NAME).first()


# --- what other hosts read (core.maintenance, multi-host only) -------------

def remote_maintenance(now=None) -> dict | None:
    """The flag another host set, or a release mismatch; None when neither.

    Only meaningful with CLUSTER_MULTI_HOST. Raises on database errors (the
    caller treats them as "no flag")."""
    row = state()
    if row is None or (row.host_id == host_id() and row.maintenance):
        # This host's own upgrade: its file flag is the source here.
        return None
    now = now or timezone.now()
    if row.maintenance and row.maintenance_expires_at and now < row.maintenance_expires_at and \
            row.maintenance_since and (now - row.maintenance_since).total_seconds() < MAINTENANCE_MAX_SECONDS:
        return {'reason': 'cluster_upgrade', 'host': row.host_id, 'target_version': row.target_version,
                'target_ref': row.target_ref, 'since': row.maintenance_since.timestamp()}
    if row.installed_version and row.installed_by_host != host_id():
        from config.version import VERSION
        try:
            from packaging import version as pv
            behind = pv.parse(VERSION) < pv.parse(row.installed_version)
        except Exception:
            behind = False
        if behind:
            return {'reason': 'version_behind', 'host': row.installed_by_host,
                    'target_version': row.installed_version, 'running_version': VERSION,
                    'since': (row.updated_at or now).timestamp()}
    return None


# --- the coordinator Apply uses --------------------------------------------

class _Keeper(threading.Thread):
    """Renews the lock (and the maintenance flag) every minute and mirrors the
    journal's stage. Multi-host installs only; failures are logged, and a lock
    that cannot be renewed lapses on its own."""

    def __init__(self, holder, interval=RENEW_SECONDS):
        super().__init__(name='upgrade-coordination', daemon=True)
        self.holder, self.interval = holder, interval
        self._stop_event = threading.Event()
        self.renewals = 0

    def run(self):
        try:
            while not self._stop_event.wait(self.interval):
                self.sync_once()
        finally:
            connection.close()

    def sync_once(self):
        try:
            close_old_connections()
            from . import journal
            data = journal.read() or {}
            if renew(self.holder, stage=str(data.get('stage') or ''), status=str(data.get('status') or '')):
                self.renewals += 1
        except Exception:
            logger.warning('could not renew the upgrade lock', exc_info=True)

    def stop(self):
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=10)


class Coordinator:
    """One upgrade run's hold on the database lock (None-safe helpers)."""

    def __init__(self, holder, keeper=None):
        self.holder, self.keeper = holder, keeper

    def maintenance_on(self, target_version='', target_ref=''):
        if not (self.holder and multi_host()):
            return False
        try:
            return set_maintenance(self.holder, target_version=target_version, target_ref=target_ref)
        except Exception:
            logger.warning('could not set the cluster maintenance flag', exc_info=True)
            return False

    def maintenance_off(self):
        if not self.holder:
            return False
        try:
            return clear_maintenance(self.holder)
        except Exception:
            logger.warning('could not clear the cluster maintenance flag', exc_info=True)
            return False

    def installed(self, version):
        if not self.holder:
            return False
        try:
            return record_installed(self.holder, version)
        except Exception:
            logger.warning('could not record the installed release', exc_info=True)
            return False


_current = threading.local()


def current() -> Coordinator:
    return getattr(_current, 'coordinator', None) or Coordinator(None)


@contextmanager
def cluster_lock(*, auto: bool = False, say=None, start_keeper: bool = True):
    """Hold the database upgrade lock for one Apply run.

    Refused (raised) when: the install is multi-host and this is the automatic
    run, or another host is still running; another live upgrade holds the lock;
    or, on a multi-host install, the lock cannot be read. On a single-host
    install a database error only logs a warning and the per-host flock alone
    guards the run, as before 59.18."""
    for w in check_hosts(auto=auto):
        logger.warning('upgrade: %s', w)
        if say:
            say(f'WARNING: {w}', 'warning')
    holder = new_holder_id()
    try:
        won, row = acquire(holder)
    except Exception as e:
        if multi_host():
            raise Refused(f'Could not take the upgrade lock in the database ({e}).')
        logger.warning('upgrade lock in the database unavailable; continuing with the host lock only',
                       exc_info=True)
        won, row, holder = False, None, None
    else:
        if not won:
            other = getattr(row, 'holder', '') or 'another process'
            until = getattr(row, 'expires_at', None)
            raise Refused(f'Another upgrade is running ({other} on host {getattr(row, "host_id", "?")}, '
                          f'stage {getattr(row, "stage", "") or "?"}); its lock lapses at '
                          f'{until.isoformat() if until else "its end"} if that upgrade stopped.')
    keeper = None
    if holder and multi_host() and start_keeper:
        keeper = _Keeper(holder)
        keeper.start()
    _current.coordinator = Coordinator(holder, keeper)
    status = 'failed'
    try:
        yield _current.coordinator
        status = 'finished'
    finally:
        _current.coordinator = None
        if keeper:
            keeper.stop()
        if holder:
            try:
                from . import journal
                status = str((journal.read() or {}).get('status') or status)
                release(holder, status=status)
            except Exception:
                logger.warning('could not release the upgrade lock (it lapses on its own)', exc_info=True)


def describe(now=None) -> list[str]:
    """Lines for `manage.py upgrade_status`."""
    now = now or timezone.now()
    lines = [f'Application hosts: {"several (CLUSTER_MULTI_HOST)" if multi_host() else "single (default)"}; '
             f'this host: {host_id()}']
    try:
        row = state()
        ClusterHost, _ = _models()
        hosts = list(ClusterHost.objects.filter(
            last_seen_at__gte=now - timedelta(seconds=CLUSTER_HOST_SEEN_SECONDS)).order_by('host_id'))
    except Exception as e:
        return lines + [f'  (cluster state unavailable: {e})']
    for h in hosts:
        lines.append(f'  host {h.host_id}: v{h.version or "?"}, scheduler seen '
                     f'{int((now - h.last_seen_at).total_seconds())} s ago')
    if row is not None:
        held = row.holder and row.expires_at and row.expires_at > now
        lines.append(f'  upgrade lock: {"held by " + row.holder if held else "free"}'
                     f' (host {row.host_id or "-"}, stage {row.stage or "-"}, status {row.status or "-"})')
        if row.maintenance and row.maintenance_expires_at and row.maintenance_expires_at > now:
            lines.append(f'  maintenance page on the other hosts since {row.maintenance_since:%Y-%m-%d %H:%M:%S}'
                         f' (target {row.target_ref or row.target_version or "?"})')
        if row.installed_version:
            lines.append(f'  last upgrade installed v{row.installed_version} (host {row.installed_by_host})')
    return lines
