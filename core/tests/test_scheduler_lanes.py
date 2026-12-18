"""153.85 (RUN-13): the long scans run in their own scheduler lane, so they do
not hold up the every-minute scheduler; without a live long lane the short lane
still runs them (an install without the new unit loses nothing). 153.85 RUN-08
and RUN-10 are checked here too, from the shipped unit files and installer."""
import re
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase

from core.management.commands import run_scheduler as rs
from core.models import ScheduledTask

DEPLOY = Path(settings.BASE_DIR) / 'deploy'


class SchedulerLaneTests(TestCase):

    def setUp(self):
        ScheduledTask.objects.all().delete()
        for t in ('password_breach_scan', 'website_monitoring'):
            ScheduledTask.objects.create(task_type=t, interval_minutes=60, enabled=True,
                                         last_status='pending', next_run_at=None)
        rs._heartbeat_cache().delete(rs.LONG_LANE_HEARTBEAT_KEY)
        self.ran = []
        p = mock.patch.object(rs.Command, 'run_task', lambda cmd, task: self.ran.append(task.task_type))
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(ScheduledTask, 'get_or_create_defaults', classmethod(lambda cls: None))
        p2.start()
        self.addCleanup(p2.stop)

    def run_lane(self, lane):
        call_command('run_scheduler', '--lane', lane, stdout=StringIO())

    def test_short_lane_runs_long_scans_while_no_long_lane_runs(self):
        self.run_lane('short')
        self.assertEqual(sorted(self.ran), ['password_breach_scan', 'website_monitoring'])

    def test_long_lane_runs_only_long_scans_and_short_lane_then_leaves_them(self):
        self.run_lane('long')
        self.assertEqual(self.ran, ['password_breach_scan'])
        self.assertTrue(rs.long_lane_alive())
        ScheduledTask.objects.update(next_run_at=None, last_status='pending')
        self.ran.clear()
        self.run_lane('short')
        self.assertEqual(self.ran, ['website_monitoring'])

    def test_default_lane_runs_everything(self):
        rs.mark_long_lane_alive()
        call_command('run_scheduler', stdout=StringIO())
        self.assertEqual(sorted(self.ran), ['password_breach_scan', 'website_monitoring'])

    def test_unreadable_heartbeat_means_short_lane_runs_everything(self):
        with mock.patch.object(rs, '_heartbeat_cache', side_effect=RuntimeError('cache down')):
            self.run_lane('short')
        self.assertIn('password_breach_scan', self.ran)

    def test_long_tasks_are_scheduler_task_types(self):
        known = {k for k, _ in ScheduledTask.TASK_TYPES}
        self.assertLessEqual(rs.LONG_TASKS, known)


class SchedulerUnitTests(TestCase):

    def unit(self, name):
        return (DEPLOY / name).read_text()

    def test_lanes_in_the_shipped_units(self):
        self.assertRegex(self.unit('clientst0r-scheduler.service'), r'(?m)^ExecStart=.*run_scheduler --lane short$')
        self.assertRegex(self.unit('clientst0r-scheduler-long.service'), r'(?m)^ExecStart=.*run_scheduler --lane long$')
        self.assertIn('Requires=clientst0r-scheduler-long.service', self.unit('clientst0r-scheduler-long.timer'))

    def test_oneshot_jobs_have_a_start_timeout(self):
        """RUN-08: a hung oneshot kept its timer from ever starting it again."""
        for u in ('scheduler', 'scheduler-long', 'psa-sync', 'rmm-sync', 'monitor', 'breach-scan', 'accounting-sync'):
            text = self.unit(f'clientst0r-{u}.service')
            self.assertIn('Type=oneshot', text, u)
            self.assertRegex(text, r'(?m)^TimeoutStartSec=\d+h$', u)
        # Not the updater: stopping it during a migration would be worse than waiting.
        self.assertNotIn('TimeoutStartSec', self.unit('clientst0r-auto-update.service'))

    def test_installer_does_not_enable_duplicate_timers(self):
        """RUN-10: website checks and the breach scan are scheduler tasks on by default."""
        text = (Path(settings.BASE_DIR) / 'install.sh').read_text()
        enabled = re.search(r'local enable_by_default="([^"]*)"', text).group(1).split()
        self.assertNotIn('monitor', enabled)
        self.assertNotIn('breach-scan', enabled)
        self.assertIn('scheduler', enabled)
        self.assertIn('scheduler-long', enabled)
        ScheduledTask.objects.filter(task_type__in=['website_monitoring', 'password_breach_scan']).delete()
        ScheduledTask.get_or_create_defaults()
        for t in ('website_monitoring', 'password_breach_scan'):
            self.assertTrue(ScheduledTask.objects.get(task_type=t).enabled, t)
