"""152.85: editors are health-checked on a schedule, so the dashboard shows
their real state instead of "no health check for N days"."""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.utils import timezone

from audit.models import AuditLog
from integrations.dashboard_more import _office_state
from office import diagnostics
from office.models import EditorInstance
from office.providers import HealthResult

from .tests import OfficeTestBase


class ScheduledHealthTests(OfficeTestBase):
    def setUp(self):
        super().setUp()
        self.use_fake_provider()
        self.now = timezone.now()

    def _run(self):
        return diagnostics.run_due_health_checks(now=self.now)

    def _result(self, status):
        return mock.patch('office.tests.FakeProvider.health_check', return_value=HealthResult(status=status))

    def test_stale_editor_is_checked_by_the_scheduled_task(self):
        inst = self.make_instance(last_check_at=self.now - timedelta(days=44))
        self.assertEqual(_office_state(inst, self.now)[0], 'stale')
        call_command('office_managed', run_pending=True, stdout=StringIO())
        inst.refresh_from_db()
        self.assertEqual(_office_state(inst, timezone.now())[0], 'ok')

    def test_only_due_and_enabled_editors_are_checked(self):
        self.make_instance(last_check_at=self.now - timedelta(minutes=30))
        self.make_instance(enabled=False, last_check_at=None)
        self.assertEqual(self._run(), 0)
        self.make_instance(last_check_at=None)
        self.make_instance(health_status='down', last_check_at=self.now - timedelta(minutes=3))
        self.assertEqual(self._run(), 2)

    def test_failure_is_recorded_and_audited_only_on_change(self):
        inst = self.make_instance(last_check_at=self.now - timedelta(hours=2))
        audits = AuditLog.objects.filter(object_type='office.instance')
        before = audits.count()
        with self._result('down'):
            self._run()
            inst.refresh_from_db()
            self.assertEqual(inst.health_status, 'down')
            self.assertEqual(audits.count(), before + 1)
            EditorInstance.objects.update(last_check_at=self.now - timedelta(hours=2))
            self._run()
        self.assertEqual(audits.count(), before + 1)

    def test_managed_editor_is_left_alone_during_an_operation(self):
        self.make_instance(mode='managed_local', last_check_at=None)
        with mock.patch('office.managed.jobs.active', return_value=object()):
            self.assertEqual(self._run(), 0)
        self.assertEqual(self._run(), 1)
