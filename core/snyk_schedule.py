"""When automatic Snyk scans run, and which types (roadmap 157.13, 157.15).

The Automated Security Scan task is the switch for all automatic scanning and is off by default. While it is on,
the scan frequency on the Snyk page decides how often Snyk runs, and the types ticked there decide what it scans.
The operating system packages keep the task's own interval.

The `snyk_scan_queue` scheduler task looks every minute whether a scan is due. The newest automatic scan row is the
clock, so a failed scan waits for the next turn as well instead of being repeated every minute.
"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

AUTO_PREFIX = 'auto-'
INTERVALS = {'hourly': timedelta(hours=1), 'daily': timedelta(days=1), 'weekly': timedelta(days=7)}
TYPE_FIELDS = (('open_source', 'snyk_test_open_source'), ('code', 'snyk_test_code'),
               ('container', 'snyk_test_container'), ('iac', 'snyk_test_iac'))


def selected_types(settings) -> list:
    return [scan_type for scan_type, field in TYPE_FIELDS if getattr(settings, field)]


def ready(settings) -> bool:
    return bool(settings.snyk_enabled and settings.snyk_api_token and selected_types(settings))


def automatic_scans_on() -> bool:
    from core.models import ScheduledTask
    return ScheduledTask.objects.filter(task_type='security_scan', enabled=True).exists()


def next_run(settings):
    """When the next automatic Snyk scan is due (a past time means now), or None when there is none."""
    from core.models import SnykScan
    interval = INTERVALS.get(settings.snyk_scan_frequency)
    if interval is None or not ready(settings) or not automatic_scans_on():
        return None
    last = (SnykScan.objects.filter(scan_id__startswith=AUTO_PREFIX).order_by('-started_at')
            .values_list('started_at', flat=True).first())
    return last + interval if last else timezone.now()


def run_if_due() -> bool:
    """Run the automatic scans when they are due. They report through the e-mail of run_security_scan."""
    from django.core.management import call_command
    from core.models import SystemSetting
    due = next_run(SystemSetting.get_settings())
    if due is None or due > timezone.now():
        return False
    call_command('run_security_scan', snyk_only=True, verbosity=0)
    return True
