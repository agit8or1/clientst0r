"""Evidence-based component states for Administration -> System status.

A component is shown healthy only with recent evidence of success: a check
made while rendering the page, or a recorded result (last run, last sync,
last backup) inside its freshness window. Otherwise it is:

  stale           the last success is older than the freshness window
  failing         the last recorded result is a failure
  degraded        partly working (a partial sync, an unverified backup)
  not_checked     enabled but no result recorded yet
  not_configured  nothing set up to check
  disabled        switched off (task off, module off, feature off)

A task merely being enabled is never evidence that it runs; external data
older than its window is never shown as current.
"""
from datetime import timedelta

from django.utils import timezone

STATE_LABELS = {
    'healthy': ('Healthy', 'success'),
    'degraded': ('Degraded', 'warning'),
    'failing': ('Failing', 'danger'),
    'stale': ('Stale', 'warning'),
    'not_checked': ('Not checked', 'secondary'),
    'not_configured': ('Not configured', 'secondary'),
    'disabled': ('Off', 'secondary'),
}

# A periodic result counts as current for this many intervals (plus grace).
INTERVALS_FRESH = 3
GRACE = timedelta(minutes=15)

GOOD_SYNC = ('ok', 'success')
PARTIAL_SYNC = ('partial',)


def _row(key, name, state, checked_at=None, detail='', evidence=''):
    label, tone = STATE_LABELS[state]
    return {'key': key, 'name': name, 'state': state, 'label': label, 'tone': tone,
            'checked_at': checked_at, 'detail': detail, 'evidence': evidence}


def freshness_window(interval_minutes):
    return timedelta(minutes=max(1, int(interval_minutes or 0)) * INTERVALS_FRESH) + GRACE


def task_state(task, now=None):
    """(state, detail) of one ScheduledTask from its recorded runs."""
    from core.feature_gates import task_allowed
    now = now or timezone.now()
    if not task.enabled:
        return 'disabled', 'Task switched off in Settings > Scheduler.'
    if not task_allowed(task.task_type):
        return 'disabled', 'Skipped: its module is turned off (Settings > Modules).'
    if not task.last_run_at:
        return 'not_checked', 'Has not run yet.'
    if task.last_status == 'failed':
        return 'failing', (task.last_error or 'The last run failed.')[:300]
    age = now - task.last_run_at
    if age > freshness_window(task.interval_minutes):
        return 'stale', f'Last run {_ago(age)} ago; it runs every {task.interval_minutes} min.'
    if task.last_status == 'running':
        return 'healthy', 'Running now.'
    return 'healthy', f'Last run {_ago(age)} ago.'


def _ago(delta):
    minutes = int(delta.total_seconds() // 60)
    if minutes < 60:
        return f'{max(0, minutes)} min'
    if minutes < 48 * 60:
        return f'{minutes // 60} h'
    return f'{minutes // 1440} days'


def _web(now):
    import os
    return _row('web', 'Web application', 'healthy', now,
                f'Served this page (process {os.getpid()}).', 'this request')


def _database(db_info, now):
    if db_info.get('connected'):
        return _row('database', 'Database', 'healthy', now,
                    f"{db_info.get('engine', '')} answered a query while this page was built.",
                    'query on page load')
    return _row('database', 'Database', 'failing', now,
                (db_info.get('error') or 'The test query failed.')[:300], 'query on page load')


def _scheduler(now):
    from core.models import ScheduledTask
    from core.readiness import SCHEDULER_STALE_MINUTES
    last = (ScheduledTask.objects.filter(last_run_at__isnull=False)
            .order_by('-last_run_at').values_list('last_run_at', flat=True).first())
    if not last:
        return _row('scheduler', 'Scheduler', 'not_checked', None,
                    'No scheduled task has run yet. Check that clientst0r-scheduler.timer is enabled '
                    '(or the scheduler container is running).', 'last task start')
    age = now - last
    if age > timedelta(minutes=SCHEDULER_STALE_MINUTES):
        return _row('scheduler', 'Scheduler', 'stale', last,
                    f'No task has started for {_ago(age)}; the scheduler may be stopped.',
                    'last task start')
    return _row('scheduler', 'Scheduler', 'healthy', last,
                f'A task started {_ago(age)} ago.', 'last task start')


def _task(key, name, task_type, now):
    from core.models import ScheduledTask
    task = ScheduledTask.objects.filter(task_type=task_type).first()
    if task is None:
        return _row(key, name, 'not_configured', None, 'No scheduled task exists for this.', 'scheduled task')
    state, detail = task_state(task, now)
    return _row(key, name, state, task.last_run_at, detail, 'scheduled task result')


def _connections(key, name, model, now):
    """Worst state over the active, sync-enabled connections."""
    conns = list(model.objects.filter(is_active=True))
    if not conns:
        return _row(key, name, 'not_configured', None, 'No active connection.', 'last sync')
    syncing = [c for c in conns if getattr(c, 'sync_enabled', True)]
    if not syncing:
        return _row(key, name, 'disabled', None, 'Sync is switched off on every connection.', 'last sync')
    order = ['failing', 'stale', 'not_checked', 'degraded', 'healthy']
    worst, worst_detail, newest = 'healthy', '', None
    for c in syncing:
        when = c.last_sync_at
        if when and (newest is None or when > newest):
            newest = when
        status = (c.last_sync_status or '').lower()
        label = getattr(c, 'name', '') or f'Connection {c.pk}'
        if not when:
            state, detail = 'not_checked', f'{label}: has not synced yet.'
        elif status and status not in GOOD_SYNC + PARTIAL_SYNC:
            state, detail = 'failing', f'{label}: {(c.last_error or status)[:200]}'
        elif now - when > freshness_window(getattr(c, 'sync_interval_minutes', 60)):
            state, detail = 'stale', f'{label}: last sync {_ago(now - when)} ago.'
        elif status in PARTIAL_SYNC:
            state, detail = 'degraded', f'{label}: last sync finished with errors.'
        else:
            state, detail = 'healthy', ''
        if order.index(state) < order.index(worst):
            worst, worst_detail = state, detail
    if worst == 'healthy':
        worst_detail = f'{len(syncing)} connection(s); newest sync {_ago(now - newest)} ago.'
    return _row(key, name, worst, newest, worst_detail, 'last sync per connection')


def _offhost_backup(now):
    try:
        from core.models import OffhostBackupConfig
        from core.offhost_backup.service import health
        h = health(now)
        cfg = OffhostBackupConfig.objects.filter(pk=1).first()
    except Exception as e:  # noqa: BLE001
        return _row('offhost_backup', 'Off-host backups', 'not_checked', None,
                    f'Could not read the backup state: {e}'[:300], 'last backup')
    state = {
        'ok': 'healthy', 'stale': 'stale', 'unverified': 'degraded',
        'verify_failed': 'failing', 'failing': 'failing', 'not_ready': 'failing',
        'not_configured': 'not_configured', 'disabled': 'disabled',
    }.get(h.get('state'), 'not_checked')
    checked = getattr(cfg, 'last_backup_at', None) or getattr(cfg, 'last_success_at', None)
    return _row('offhost_backup', 'Off-host backups', state, checked,
                (h.get('detail') or '')[:300], 'last backup and restore verification')


def collect(db_info, now=None):
    """Every component with its state, evidence time and detail."""
    now = now or timezone.now()
    rows = [_web(now), _database(db_info, now), _scheduler(now)]
    from core.feature_gates import feature_on
    if feature_on('monitoring_enabled'):
        rows.append(_task('monitor', 'Website monitoring', 'website_monitoring', now))
    else:
        rows.append(_row('monitor', 'Website monitoring', 'disabled', None,
                         'The Monitoring module is turned off.', 'module switch'))
    try:
        from integrations.models import PSAConnection, RMMConnection
        rows.append(_connections('psa_sync', 'External PSA sync', PSAConnection, now))
        rows.append(_connections('rmm_sync', 'RMM sync', RMMConnection, now))
    except Exception:  # noqa: BLE001
        pass
    rows.append(_offhost_backup(now))
    return rows
