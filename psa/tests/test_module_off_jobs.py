"""Service desk scheduled jobs stop while the module is off (117.95).

With Settings -> Modules -> Service desk (psa_enabled) off, the scheduler
skips every PSA job without claiming it (so it runs on the first tick after
the module is back on), and each command started directly (cron, a timer,
by hand) returns after one log line without touching data. Retention jobs
keep running.
"""
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from core import feature_gates
from core.models import ScheduledTask, SystemSetting

PSA_JOBS = (
    'psa_generate_recurring_invoices', 'psa_advance_subscription_lifecycle',
    'psa_auto_renew_contracts', 'psa_apply_late_fees', 'psa_sla_workflow_tick',
    'psa_escalate_idle_approvals', 'psa_generate_workflow_suggestions',
    'psa_run_recurring_tickets', 'psa_poll_email', 'psa_send_outbound',
    'psa_ticket_reminders', 'psa_auto_replenish_suggestions', 'psa_run_recurring_purchases',
    'psa_count_usage',
    'rmm_warranty_tickets',
)


def _set(**values):
    s = SystemSetting.get_settings()
    for k, v in values.items():
        setattr(s, k, v)
    s.save()


class PsaJobsSkippedWhileModuleOffTests(TestCase):

    def test_every_psa_job_needs_the_service_desk(self):
        for job in PSA_JOBS:
            with self.subTest(job=job):
                self.assertIn('psa_enabled', feature_gates.task_switches(job))
        # Retention keeps running whatever the switch says.
        self.assertNotIn('psa_purge_secure_replies', feature_gates.TASK_SWITCHES)
        self.assertEqual(feature_gates.task_switches('psa_purge_secure_replies'), ())

    def test_scheduler_skips_psa_jobs_without_claiming_them(self):
        ScheduledTask.objects.all().delete()
        tasks = [ScheduledTask.objects.create(task_type=job, enabled=True, interval_minutes=60)
                 for job in PSA_JOBS]
        _set(psa_enabled=False)
        out = StringIO()
        with mock.patch('django.core.management.call_command') as cc:
            call_command('run_scheduler', stdout=out)
        ran = {c.args[0] for c in cc.call_args_list}
        self.assertFalse(ran & set(PSA_JOBS), ran)
        self.assertEqual(out.getvalue().count('(module turned off)'), len(PSA_JOBS))
        for task in tasks:
            task.refresh_from_db()
            self.assertIsNone(task.last_run_at, task.task_type)
            self.assertNotEqual(task.last_status, 'running')

    def test_procurement_job_also_stops_with_the_service_desk(self):
        _set(procurement_enabled=True, psa_enabled=False)
        self.assertFalse(feature_gates.task_allowed('psa_run_recurring_purchases'))
        _set(psa_enabled=True)
        self.assertTrue(feature_gates.task_allowed('psa_run_recurring_purchases'))
        _set(procurement_enabled=False)
        self.assertFalse(feature_gates.task_allowed('psa_run_recurring_purchases'))

    def test_jobs_resume_when_the_module_is_back_on(self):
        _set(psa_enabled=False)
        self.assertFalse(feature_gates.task_allowed('psa_poll_email'))
        _set(psa_enabled=True)
        for job in PSA_JOBS:
            self.assertTrue(feature_gates.task_allowed(job), job)

    def test_each_command_started_directly_skips_with_a_log_line(self):
        _set(psa_enabled=False)
        for job in PSA_JOBS:
            with self.subTest(job=job):
                out = StringIO()
                with self.assertLogs('psa', level='INFO') as logs:
                    call_command(job, stdout=out)
                self.assertIn('Service Desk module is turned off', out.getvalue())
                self.assertTrue(any(job in line for line in logs.output))

    def test_commands_do_their_work_while_the_module_is_on(self):
        _set(psa_enabled=True)
        out = StringIO()
        call_command('psa_ticket_reminders', stdout=out)
        self.assertNotIn('turned off', out.getvalue())
        self.assertIn('reminder(s) fired', out.getvalue())

    def test_failure_to_read_settings_fails_closed_for_the_service_desk(self):
        with mock.patch('core.feature_gates._settings_row', side_effect=RuntimeError('db down')):
            self.assertFalse(feature_gates.feature_on('psa_enabled'))
            self.assertTrue(feature_gates.feature_on('monitoring_enabled'))


class ResolutionTickWhileServiceDeskOffTests(TestCase):

    def test_ticket_notes_skipped_retention_kept(self):
        from service_intelligence import resolution
        _set(psa_enabled=False)
        with mock.patch.object(resolution, 'enqueue_unresolved') as enq, \
                mock.patch.object(resolution, 'process_triggers') as proc, \
                mock.patch.object(resolution, 'purge_expired', return_value=3) as purge:
            out = resolution.tick()
        enq.assert_not_called()
        proc.assert_not_called()
        purge.assert_called_once()
        self.assertEqual(out['purged'], 3)
        self.assertEqual(out['skipped'], 'service desk module off')
