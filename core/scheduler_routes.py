"""One route per periodic job (153.85, RUN-10).

The website checks and the breach scan shipped both as systemd timers
(clientst0r-monitor, clientst0r-breach-scan) and as scheduler tasks that are on
by default, so on most installs each job ran twice. New installs no longer
enable those timers. On an existing install the timers stay, and the root
helper's `apply-system-config` adds `--skip-if-scheduled` to their command: the
timer run then does nothing while the scheduler demonstrably runs the same job
(its task is enabled and ran within the window below). If an administrator turns
the task off in Settings > Scheduler, or the scheduler stops, the timer takes
over again; a job is never left with no route.
"""
from datetime import timedelta

from django.utils import timezone

# Slack for a scheduler that is a little late (one-minute timer, other tasks
# ahead of this one in the same run).
GRACE = timedelta(minutes=15)


def scheduler_runs(task_type):
    """True when the in-app scheduler runs `task_type`: the task is enabled and
    last started within twice its interval plus GRACE."""
    from core.models import ScheduledTask
    task = (ScheduledTask.objects.filter(task_type=task_type)
            .only('enabled', 'last_run_at', 'interval_minutes').first())
    if not task or not task.enabled or not task.last_run_at:
        return False
    window = timedelta(minutes=2 * max(task.interval_minutes or 0, 1)) + GRACE
    return timezone.now() - task.last_run_at <= window


def add_argument(parser):
    parser.add_argument(
        '--skip-if-scheduled', action='store_true',
        help='Do nothing while the in-app scheduler runs this job (for the '
             'systemd timer kept on existing installs, 153.85).')


def skip(command, options, task_type):
    """For a command's handle(): True (and a note) when this run is the
    duplicate."""
    if options.get('skip_if_scheduled') and scheduler_runs(task_type):
        command.stdout.write(f'Skipped: the scheduler runs this job ({task_type}).')
        return True
    return False
