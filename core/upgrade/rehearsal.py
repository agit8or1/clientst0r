"""Migration rehearsal: run a release's migrations against a copy of this
database before applying it (roadmap 51.153).

    manage.py upgrade_rehearse                    the channel's recommended update
    manage.py upgrade_rehearse --ref v3.17.900 --sha <40-hex>

What happens, without touching the live checkout or the live database:

    1. the revision is verified the way Apply verifies it (fetched, pinned to
       the sha, a release tag's signature checked): rehearsing runs the
       revision's own migration code
    2. free disk space is checked: the copy and the checkout need about twice
       the database's size; a rehearsal that does not fit is refused
    3. a private (0700) scratch directory is made under the backup area; the
       revision is checked out there with `git worktree add --detach` and the
       database is copied into it with SQLite's online backup API (never cp:
       WAL mode keeps recent commits in the -wal file)
    4. `manage.py migrate --noinput -v 2` runs from that checkout with this
       install's virtualenv and environment, its database being the copy
       (the target's settings put db.sqlite3 in its own BASE_DIR), its logs,
       uploads and backups under the scratch directory, with a hard timeout
    5. every migration's time (Django prints it at -v 2) and the total are
       recorded; the worktree and the copy are removed in `finally`

The result is one JSON file next to the update progress file
(var/run/upgrade_rehearsal.json): Settings -> Updates shows "Expected downtime
about N min (rehearsed <time> against a copy of this database)" before Apply.
A rehearsal that could not run says so ("could not rehearse: ...") and is
never reported as a success.
"""
from __future__ import annotations

import fcntl
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

from . import journal

logger = logging.getLogger('core')

DEFAULT_TIMEOUT = 60 * 60          # seconds: a rehearsal never runs longer than an hour
SLOWEST = 8
CHECKOUT_MARGIN = 64 * 1024 * 1024
STATUSES = ('running', 'ok', 'failed', 'timeout', 'unavailable')

# Django's migrate prints, at verbosity 2: "  Applying app.0001_name... OK (0.123s)"
APPLY_RE = re.compile(r'Applying\s+(?P<name>[\w.]+)\.\.\.\s*(?P<result>OK|FAKED)?(?:\s*\((?P<secs>[\d.]+)s\))?')
MISSING_DEP_RE = re.compile(r"(ModuleNotFoundError: No module named '[^']+'|ImportError: [^\n]+)")


class RehearsalRefused(Exception):
    """Nothing was started (disk, lock, engine, unverifiable revision)."""


# --- state ---------------------------------------------------------------

def state_path() -> Path:
    from core.update_progress import progress_dir
    return progress_dir() / 'upgrade_rehearsal.json'


def read_state() -> dict | None:
    try:
        data = json.loads(state_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_state(data: dict) -> dict:
    path = state_path()
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.rehearsal.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return data


def _pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (TypeError, ValueError, OSError):
        return False
    return True


def current() -> dict | None:
    """The stored result; a 'running' entry whose process is gone is shown
    as failed (the rehearsal was killed)."""
    data = read_state()
    if data and data.get('status') == 'running' and data.get('pid') and not _pid_alive(data['pid']):
        data = {**data, 'status': 'failed',
                'error': 'The rehearsal stopped without finishing (its process is gone).'}
    return data


def for_target(sha: str | None) -> dict | None:
    data = current()
    if data and sha and (data.get('target') or {}).get('sha') == sha:
        return data
    return None


def rehearsal_root() -> Path:
    configured = getattr(settings, 'UPGRADE_REHEARSAL_DIR', None)
    return Path(configured) if configured else journal.backup_root().parent / 'rehearsal'


@contextmanager
def _lock():
    root = journal.ensure_private_dir(rehearsal_root())
    fd = os.open(str(root / 'rehearse.lock'), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RehearsalRefused('A rehearsal is already running.')
        yield
    finally:
        os.close(fd)


# --- the parts -----------------------------------------------------------

def parse_migrate_output(text: str) -> list[dict]:
    """[{name, seconds}] for every migration `migrate -v 2` applied."""
    out = []
    for m in APPLY_RE.finditer(text or ''):
        if m.group('result') != 'OK':
            continue
        out.append({'name': m.group('name'),
                    'seconds': float(m.group('secs')) if m.group('secs') else None})
    return out


def expected_minutes(seconds: float) -> int:
    return max(1, int(math.ceil(float(seconds) / 60.0)))


def _db_file() -> Path:
    return Path(str(settings.DATABASES['default']['NAME']))


def _db_bytes() -> int:
    total = 0
    base = _db_file()
    for p in (base, Path(f'{base}-wal')):
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def _checkout_bytes(sha: str) -> int:
    from .revision import git
    r = git('ls-tree', '-r', '-l', sha, timeout=60)
    total = 0
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            parts = line.split(None, 4)
            if len(parts) >= 4 and parts[3].isdigit():
                total += int(parts[3])
    return total


def check_disk(sha: str) -> tuple[bool, str, int]:
    from .preflight import _human
    root = rehearsal_root()
    probe = root
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    db = _db_bytes()
    need = 2 * db + _checkout_bytes(sha) + CHECKOUT_MARGIN
    detail = (f'database {_human(db)}; a rehearsal needs about {_human(need)} free in {root}, '
              f'{_human(free)} is free')
    return free >= need, detail, db


def verify_revision(target, emit):
    """Fetch and verify the target exactly as Apply does: the rehearsal
    executes the revision's migration code."""
    from .revision import RevisionError, check_remote_unchanged, fetch, git, verify_release_tag, \
        version_at
    try:
        target.validate()
        if git('cat-file', '-e', f'{target.sha}^{{commit}}').returncode != 0:
            check_remote_unchanged(target)
            fetch(target)
            emit(f'Fetched {target.sha[:12]}')
        if target.kind in ('release', 'prerelease'):
            emit(f'Tag signature verified: {verify_release_tag(target)}')
        return version_at(target.sha)
    except RevisionError as e:
        raise RehearsalRefused(f'the revision could not be verified: {e}')


def _child_env(scratch: Path) -> dict:
    env = dict(os.environ)
    env.update({
        'DB_ENGINE': 'sqlite3',
        'DJANGO_SETTINGS_MODULE': 'config.settings',
        'CLIENTST0R_REHEARSAL': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
        # Logs and backups of the rehearsal stay in the scratch directory.
        'ITDOCS_LOG_DIR': str(scratch / 'logs'),
        'CLIENTST0R_BACKUP_DIR': str(scratch / 'backups'),
        'UPLOAD_ROOT': str(scratch / 'uploads'),
    })
    for name in ('UPDATE_PROGRESS_DIR', 'MAINTENANCE_FLAG_FILE', 'UPGRADE_REHEARSAL_DIR'):
        env.pop(name, None)
    return env


# Settings call load_dotenv(override=True), which searches upward from the
# code and would find the live install's .env (the scratch directory sits
# inside the install): its values beat the child's environment. The copy
# written next to the checked-out code is found first; it keeps the keys data
# migrations need but points everything with a side effect into the scratch
# directory, so a rehearsal never writes to the live database, uploads, logs
# or backups.
_DOTENV_OVERRIDES = ('DB_ENGINE', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_HOST', 'DB_PORT',
                     'UPLOAD_ROOT', 'ITDOCS_LOG_DIR', 'CLIENTST0R_BACKUP_DIR',
                     'UPDATE_PROGRESS_DIR', 'MAINTENANCE_FLAG_FILE', 'UPGRADE_REHEARSAL_DIR')


def _write_child_dotenv(code: Path, scratch: Path) -> None:
    lines = []
    live = Path(settings.BASE_DIR) / '.env'
    try:
        raw = live.read_text(encoding='utf-8')
    except (FileNotFoundError, PermissionError):
        raw = ''
    for line in raw.splitlines():
        key = line.split('=', 1)[0].strip()
        if key.startswith('export '):
            key = key[len('export '):].strip()
        if key in _DOTENV_OVERRIDES:
            continue
        lines.append(line)
    (scratch / 'uploads').mkdir(mode=0o700, exist_ok=True)
    lines += ['DB_ENGINE=sqlite3',
              f"UPLOAD_ROOT={scratch / 'uploads'}",
              f"ITDOCS_LOG_DIR={scratch / 'logs'}",
              f"CLIENTST0R_BACKUP_DIR={scratch / 'backups'}"]
    target = code / '.env'
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')


def _run_migrate(code: Path, env: dict, timeout: int):
    """(returncode or None on timeout, output, seconds)."""
    cmd = [sys.executable, str(code / 'manage.py'), 'migrate', '--noinput', '-v', '2']
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, cwd=str(code), env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out or '', time.monotonic() - t0
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        out, _ = proc.communicate()
        return None, out or '', time.monotonic() - t0


def _cleanup(scratch: Path | None, code: Path | None, emit):
    """Remove the temporary worktree (checkout and git's record of it) and
    the scratch directory with the copy. `git worktree prune` runs only when
    the removal failed, to drop the record of the deleted directory."""
    from .revision import git
    removed = True
    if code is not None:
        try:
            r = git('worktree', 'remove', '--force', str(code), timeout=120)
            removed = r.returncode == 0
            if not removed:
                emit(f'git worktree remove: {(r.stderr or r.stdout).strip()[:200]}')
        except Exception:
            removed = False
            logger.exception('could not remove the rehearsal worktree')
    if scratch is not None:
        shutil.rmtree(scratch, ignore_errors=True)
    if not removed:
        try:
            git('worktree', 'prune', timeout=60)
        except Exception:
            logger.exception('git worktree prune failed')


def _tail(text, lines=30, chars=6000):
    return '\n'.join((text or '').strip().splitlines()[-lines:])[-chars:]


# --- the run ---------------------------------------------------------------

def run(target, *, user=None, timeout: int = DEFAULT_TIMEOUT, emit=None, trigger='manual') -> dict:
    """Rehearse `target` (core.upgrade.revision.Target). Returns the stored
    result. Never raises for an ordinary failure."""
    lines = []

    def say(msg):
        lines.append(msg)
        logger.info('rehearsal: %s', msg)
        if emit:
            emit(msg)

    from config.version import VERSION as installed_version
    from django.utils import timezone
    started = timezone.now()
    result = {'status': 'running', 'target': target.as_dict(), 'installed_version': installed_version,
              'started_at': started.isoformat(), 'finished_at': None, 'pid': os.getpid(),
              'trigger': trigger, 'user': getattr(user, 'username', None) or 'system',
              'migrations': [], 'slowest': [], 'applied_count': 0, 'migrate_seconds': None,
              'total_seconds': None, 'expected_downtime_minutes': None, 'database_bytes': None,
              'error': None, 'output_tail': ''}
    t0 = time.monotonic()
    owns = False
    try:
        with _lock():
            write_state(result)
            owns = True
            _rehearse(target, result, say, timeout)
    except RehearsalRefused as e:
        result.update(status='unavailable', error=f'could not rehearse: {e}')
        say(result['error'])
    except Exception as e:   # never leave "running" behind, never claim success
        logger.exception('upgrade rehearsal crashed')
        result.update(status='failed', error=f'could not rehearse: {e.__class__.__name__}: {e}')
        say(result['error'])
    result['finished_at'] = timezone.now().isoformat()
    result['total_seconds'] = round(time.monotonic() - t0, 1)
    if result['status'] == 'running':   # defensive: _rehearse always sets it
        result.update(status='failed', error='could not rehearse: the rehearsal did not finish')
    try:
        # A rehearsal refused because another one holds the lock leaves that
        # one's state alone.
        if owns or not is_running() or (read_state() or {}).get('pid') == os.getpid():
            write_state(result)
    except OSError:
        logger.exception('could not store the rehearsal result')
    _audit(user, result)
    return result


def _rehearse(target, result, say, timeout):
    from . import snapshot
    from core import sqlite_copy

    if snapshot.db_engine() != 'sqlite':
        raise RehearsalRefused(f'only an SQLite database can be rehearsed on a copy (this install '
                               f'uses {snapshot.db_engine()}). The update itself is unaffected.')
    from .revision import is_git_install
    if not is_git_install():
        raise RehearsalRefused('this install is not a git checkout (Docker?): there is nothing '
                               'to check the release out into.')
    assessment = journal.assess()
    if assessment['state'] == 'running':
        raise RehearsalRefused('an upgrade is running right now.')

    say(f'Rehearsing {target.kind} {target.ref} @ {target.sha[:12]}')
    target_version = verify_revision(target, say)
    result['target_version'] = target_version
    ok, detail, db_bytes = check_disk(target.sha)
    result['database_bytes'] = db_bytes
    say(f'Disk: {detail}')
    if not ok:
        raise RehearsalRefused(f'not enough free disk space ({detail}). Free some space (old '
                               'pre-upgrade backups can be removed under Pre-upgrade backups) '
                               'and try again.')

    from .revision import git
    root = journal.ensure_private_dir(rehearsal_root())
    scratch = code = None
    old_umask = os.umask(0o077)
    try:
        scratch = Path(tempfile.mkdtemp(prefix='rehearse-', dir=str(root)))
        os.chmod(scratch, 0o700)
        for sub in ('logs', 'backups'):
            (scratch / sub).mkdir(mode=0o700)
        code = scratch / 'code'
        r = git('worktree', 'add', '--detach', str(code), target.sha, timeout=600)
        if r.returncode != 0:
            code = None if not (scratch / 'code').exists() else scratch / 'code'
            raise RehearsalRefused('could not check the revision out into a temporary worktree: '
                                   + (r.stderr or r.stdout).strip()[:300])
        say(f'Checked out {target.ref} into a temporary worktree')
        t_copy = time.monotonic()
        sqlite_copy.copy_database(str(_db_file()), code / 'db.sqlite3')
        os.chmod(code / 'db.sqlite3', 0o600)
        result['copy_seconds'] = round(time.monotonic() - t_copy, 1)
        say(f"Copied the database with SQLite's backup API in {result['copy_seconds']}s")

        _write_child_dotenv(code, scratch)
        rc, out, secs = _run_migrate(code, _child_env(scratch), timeout)
        migrations = parse_migrate_output(out)
        timed = sorted((m for m in migrations if m['seconds'] is not None),
                       key=lambda m: m['seconds'], reverse=True)
        result.update(migrations=migrations, applied_count=len(migrations),
                      slowest=timed[:SLOWEST], migrate_seconds=round(secs, 1),
                      output_tail=_tail(out))
        if rc is None:
            result.update(status='timeout', expected_downtime_minutes=expected_minutes(secs),
                          error=f'the migrations did not finish within {timeout // 60} minutes '
                                f'({len(migrations)} applied by then); the real update would keep '
                                'the site in maintenance at least that long.')
            say(result['error'])
            return
        if rc != 0:
            missing = MISSING_DEP_RE.search(out)
            if missing and not migrations:
                result.update(status='unavailable', error=(
                    'could not rehearse: the new release needs Python packages that are not '
                    f'installed in this virtualenv yet ({missing.group(1)}). The update installs '
                    'them before migrating, so this says nothing about the migrations themselves.'))
            else:
                last = [ln for ln in out.strip().splitlines() if ln.strip()][-1:] or ['(no output)']
                result.update(status='failed', error=(
                    f'migrate failed on the copy (exit {rc}) after {len(migrations)} migration(s): '
                    f'{last[0][:300]}. The live database was not touched; the same error would '
                    'stop the real update.'))
            say(result['error'])
            return
        result.update(status='ok', expected_downtime_minutes=(
            expected_minutes(secs) if migrations else 0))
        say(f"Migrations rehearsed: {len(migrations)} applied in {secs:.1f}s"
            + (f"; slowest {timed[0]['name']} ({timed[0]['seconds']:.1f}s)" if timed else ''))
    finally:
        os.umask(old_umask)
        _cleanup(scratch, code, say)


def _audit(user, result):
    try:
        from audit.models import AuditLog
        t = result.get('target') or {}
        what = f"{t.get('ref')} @ {(t.get('sha') or '')[:12]}"
        if result['status'] == 'ok':
            desc = (f'Upgrade rehearsal of {what}: {result["applied_count"]} migration(s) in '
                    f'{result["migrate_seconds"]}s')
        else:
            desc = f'Upgrade rehearsal of {what} {result["status"]}: {result.get("error")}'
        AuditLog.objects.create(
            action='update_rehearsal', description=desc[:1000], user=user,
            username=getattr(user, 'username', None) or 'system', success=result['status'] == 'ok',
            extra_data={k: result.get(k) for k in ('target', 'status', 'migrate_seconds',
                                                   'applied_count', 'slowest', 'error', 'trigger')})
    except Exception:
        logger.exception('could not write the rehearsal audit entry')


# --- starting one in the background ---------------------------------------

def is_running() -> bool:
    data = current()
    return bool(data and data.get('status') == 'running')


def start_background(target, *, user=None, trigger='manual') -> int:
    """Start `manage.py upgrade_rehearse` as its own detached process (it
    outlives the request and a worker reload). Returns its pid."""
    if is_running():
        raise RehearsalRefused('A rehearsal is already running.')
    cmd = [sys.executable, str(Path(settings.BASE_DIR) / 'manage.py'), 'upgrade_rehearse',
           '--kind', target.kind, '--ref', target.ref, '--sha', target.sha, '--trigger', trigger]
    if user is not None and getattr(user, 'pk', None):
        cmd += ['--user-id', str(user.pk)]
    from core.update_progress import progress_dir
    log = progress_dir() / 'upgrade_rehearsal.log'
    fd = os.open(str(log), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        # Kept by core.detached until it exits: no "still running" warning, reaped (117.130).
        from core import detached
        proc = detached.spawn(cmd, cwd=str(settings.BASE_DIR), stdin=subprocess.DEVNULL,
                              stdout=fd, stderr=subprocess.STDOUT, start_new_session=True,
                              close_fds=True)
    finally:
        os.close(fd)
    from django.utils import timezone
    from config.version import VERSION as installed_version
    write_state({'status': 'running', 'target': target.as_dict(), 'pid': proc.pid,
                 'installed_version': installed_version, 'started_at': timezone.now().isoformat(),
                 'trigger': trigger, 'user': getattr(user, 'username', None) or 'system',
                 'error': None})
    return proc.pid


def maybe_auto(info: dict | None) -> str:
    """After an update check: rehearse the channel's recommended update when
    the admin turned that on (SystemSetting.upgrade_auto_rehearse, off by
    default) and it has not been rehearsed yet. Returns what it did."""
    try:
        from core.models import SystemSetting
        if not SystemSetting.get_settings().upgrade_auto_rehearse:
            return 'off'
    except Exception:
        return 'off'
    t = (info or {}).get('target') if not (info or {}).get('error') else None
    if not t or not t.get('sha'):
        return 'nothing to rehearse'
    if for_target(t['sha']) or is_running():
        return 'already rehearsed'
    from .revision import Target
    try:
        start_background(Target(t['kind'], t['ref'], t['sha'], t.get('version') or ''),
                         trigger='automatic')
    except Exception as e:
        logger.exception('could not start the automatic rehearsal')
        return f'not started: {e}'
    return 'started'


def after_update_check() -> str:
    """maybe_auto() with the stored answer of the check that just ran. Never
    raises: an automatic rehearsal is a courtesy, not part of the check."""
    try:
        from core.updater import UpdateService
        return maybe_auto(UpdateService().check_for_updates(fetch=False))
    except Exception as e:
        logger.exception('automatic upgrade rehearsal: not started')
        return f'not started: {e}'


def summary(data: dict | None) -> dict | None:
    """What Settings -> Updates shows for a stored result."""
    if not data:
        return None
    from django.utils.dateparse import parse_datetime
    when = parse_datetime(data.get('finished_at') or data.get('started_at') or '')
    s = dict(data)
    s['when'] = when
    s['slowest'] = [{**m, 'seconds_fmt': f"{m['seconds']:.1f}s"} for m in (data.get('slowest') or [])
                    if m.get('seconds') is not None]
    return s
