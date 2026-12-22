"""Maintenance mode while an upgrade migrates the database (roadmap 51.154).

On SQLite a long `migrate` holds the database's write lock for its whole
run. Before this, every request that writes (sign-in, a session stamp)
waited out the 20 s busy timeout and failed with a 500 "database is
locked". Now the upgrade pipeline (core.upgrade.apply) writes a flag file
right before the migration starts and removes it as soon as the migration
has finished -- or failed -- and every worker answers with a plain
"Clientst0r is updating" page (HTML) or a JSON 503 (API and JSON requests)
while the flag is there.

The flag is a small JSON file in the private update-state directory
(`var/run/maintenance.json` under the app, the directory that already holds
the update progress file; UPDATE_PROGRESS_DIR or MAINTENANCE_FLAG_FILE
override it). It records when it was set and the version being installed.
A flag older than MAINTENANCE_MAX_AGE (2 hours) is ignored and logged as
stale, so an upgrade that crashed without cleaning up can never keep the
site closed.

The middleware does no database work at all: it stats the flag file at most
once per second per worker and serves the page without touching sessions,
users or settings. Exempt while the flag is set:

* /health/ answers 200 with "maintenance": true, so a container
  HEALTHCHECK does not restart the app in the middle of a migration;
* static files (STATIC_URL) are served as usual.

Nothing here touches the web server or proxy configuration: it is plain
Django, so a reverse proxy in front only ever sees an ordinary 503 with
Retry-After.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse, JsonResponse

logger = logging.getLogger('core')

MAINTENANCE_MAX_AGE = 2 * 60 * 60      # seconds; older flags are stale
CHECK_INTERVAL = 1.0                   # stat the flag at most once a second per worker
RETRY_AFTER = 60
REFRESH_SECONDS = 15
MESSAGE = 'Clientst0r is updating. It will be back in a few minutes.'


def flag_path() -> Path:
    configured = getattr(settings, 'MAINTENANCE_FLAG_FILE', None)
    if configured:
        return Path(str(configured).replace('{pid}', str(os.getpid())))
    base = getattr(settings, 'UPDATE_PROGRESS_DIR', None) or Path(settings.BASE_DIR) / 'var' / 'run'
    return Path(base) / 'maintenance.json'


def set_flag(*, target_version: str = '', target_ref: str = '', reason: str = 'migrating',
             pids=None) -> Path:
    """Write the flag atomically (0600, in the 0700 state directory).

    pids: the processes doing the work (the upgrade and its update script).
    Once none of them is alive the flag is ignored, so an upgrade killed
    mid-way does not keep the site closed until the flag goes stale."""
    path = flag_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    data = {'since': time.time(), 'target_version': str(target_version or '')[:64],
            'target_ref': str(target_ref or '')[:128], 'reason': reason,
            'pids': [int(p) for p in (pids or [os.getpid()]) if p]}
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.maintenance.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _cache.reset()
    logger.info('maintenance mode on (%s, %s)', reason, target_ref or target_version or '?')
    return path


def clear_flag() -> bool:
    """Remove the flag. True when one was removed. Never raises."""
    try:
        flag_path().unlink()
        removed = True
    except FileNotFoundError:
        removed = False
    except OSError:
        logger.exception('could not remove the maintenance flag')
        removed = False
    _cache.reset()
    if removed:
        logger.info('maintenance mode off')
    return removed


def read_flag(now: float | None = None) -> dict | None:
    """The active flag's data, or None (no flag, unreadable, or stale)."""
    path = flag_path()
    try:
        st = os.stat(path)
    except OSError:
        return None
    now = time.time() if now is None else now
    try:
        data = json.loads(path.read_text())
        since = float(data.get('since'))
    except (OSError, ValueError, TypeError, AttributeError):
        # Half-written or foreign: fall back to the file's own age.
        data, since = {}, st.st_mtime
    if now - since > MAINTENANCE_MAX_AGE:
        _log_stale(path, since)
        return None
    pids = data.get('pids') if isinstance(data, dict) else None
    if isinstance(pids, list) and pids and not any(_alive(p) for p in pids):
        _log_stale(path, since, 'none of the processes that set it is running any more')
        return None
    data['since'] = since
    return data


_stale_logged = set()


def _alive(pid) -> bool:
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (TypeError, ValueError, OSError):
        return False
    return True


def _log_stale(path, since, why=None):
    key = (str(path), int(since), why)
    if key in _stale_logged:
        return
    _stale_logged.add(key)
    logger.warning('Ignoring a stale maintenance flag %s set %.0f minutes ago (%s); an upgrade '
                   'probably stopped without clearing it. See manage.py upgrade_status.', path,
                   (time.time() - since) / 60,
                   why or f'older than {MAINTENANCE_MAX_AGE // 60} minutes')


class _FlagCache:
    """Per-worker memo: the flag is looked at no more than once a second."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.checked = 0.0
        self.value = None

    def get(self):
        now = time.monotonic()
        if now - self.checked >= CHECK_INTERVAL:
            self.value = read_flag()
            self.checked = now
        return self.value


_cache = _FlagCache()

CLUSTER_CHECK_INTERVAL = 5.0   # seconds between database reads per worker (multi-host only)


class _ClusterFlagCache:
    """59.18, multi-host installs only (CLUSTER_MULTI_HOST): the maintenance
    flag another host's upgrade set in the database, and a release mismatch
    with the last upgrade. Read at most every CLUSTER_CHECK_INTERVAL seconds
    per worker; a database error counts as "no flag" (the request then fails
    or succeeds on its own, as without this check). On a single-host install
    this never touches the database."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.checked = -CLUSTER_CHECK_INTERVAL
        self.value = None

    def get(self):
        if not getattr(settings, 'CLUSTER_MULTI_HOST', False):
            return None
        now = time.monotonic()
        if now - self.checked >= CLUSTER_CHECK_INTERVAL:
            self.checked = now
            try:
                from core.upgrade.coordination import remote_maintenance
                self.value = remote_maintenance()
            except Exception:
                logger.warning('could not read the cluster maintenance flag', exc_info=True)
                self.value = None
        return self.value


_cluster_cache = _ClusterFlagCache()


def active() -> dict | None:
    """The local flag file first (no database: works while a SQLite migration
    holds the write lock), then, on a multi-host install, the database flag."""
    return _cache.get() or _cluster_cache.get()


def _wants_json(request) -> bool:
    if request.path.startswith('/api/') or '/api/' in request.path:
        return True
    accept = request.META.get('HTTP_ACCEPT', '')
    if 'application/json' in accept and 'text/html' not in accept:
        return True
    if (request.META.get('CONTENT_TYPE') or '').startswith('application/json'):
        return True
    return request.META.get('HTTP_X_REQUESTED_WITH') == 'XMLHttpRequest'


def _html(flag, request=None):
    from django.template import loader
    # Rendered without a RequestContext (no database while migrating): the
    # page's <style> gets the request's CSP nonce here (117.74).
    nonce = getattr(request, '_csp_nonce', None)
    return loader.get_template('maintenance.html').render({
        'refresh': REFRESH_SECONDS, 'target_version': flag.get('target_version') or '',
        'version_behind': flag.get('reason') == 'version_behind',
        'csp_nonce': str(nonce) if nonce is not None else '',
    })


def maintenance_response(request, flag):
    if _wants_json(request):
        resp = JsonResponse({'detail': MESSAGE, 'code': 'maintenance',
                             'retry_after': RETRY_AFTER}, status=503)
    else:
        try:
            body = _html(flag, request)
        except Exception:   # never fail the fallback page itself
            logger.exception('could not render the maintenance page')
            body = f'<!doctype html><title>Updating</title><p>{MESSAGE}</p>'
        resp = HttpResponse(body, status=503, content_type='text/html; charset=utf-8')
    resp['Retry-After'] = str(RETRY_AFTER)
    resp['Cache-Control'] = 'no-store'
    return resp


class MaintenanceModeMiddleware:
    """Serve the maintenance page while an upgrade migrates the database.
    Placed early (before sessions and authentication) so a request never
    reaches the database while the flag is set."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.static_url = getattr(settings, 'STATIC_URL', '/static/') or '/static/'
        if not self.static_url.startswith('/'):
            self.static_url = '/' + self.static_url

    def __call__(self, request):
        flag = active()
        if flag is None:
            return self.get_response(request)
        path = request.path
        if path.startswith(self.static_url):
            return self.get_response(request)
        if path in ('/health', '/health/'):
            from config.version import VERSION
            return JsonResponse({'ok': True, 'version': VERSION, 'maintenance': True}, status=200)
        return maintenance_response(request, flag)
