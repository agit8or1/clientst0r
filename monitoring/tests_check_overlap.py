"""153.81: overlapping check_websites runs never check one monitor twice.

The scheduler's website_monitoring task (every 5 minutes, enabled by default)
and clientst0r-monitor.timer (every 5 minutes) both run the command. Each run
read the monitor list once and checked every due monitor, so two runs that
overlapped both checked them (two outbound requests and two history rows per
monitor). Simulated by starting a second run from inside the first run's
first check."""
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import Organization
from monitoring.models import WebsiteMonitor


class OverlappingRunsTests(TestCase):

    def setUp(self):
        org = Organization.objects.create(name='Overlap Co', slug='overlap-co')
        self.m1 = WebsiteMonitor.objects.create(organization=org, name='one', url='https://one.example.com')
        self.m2 = WebsiteMonitor.objects.create(organization=org, name='two', url='https://two.example.com')

    def test_each_due_monitor_is_checked_once(self):
        checked = []
        state = {'nested': False}

        def fake_check(monitor):
            checked.append(monitor.pk)
            if not state['nested']:
                state['nested'] = True
                call_command('check_websites', stdout=StringIO())   # a second run starts meanwhile
            monitor.last_checked_at = timezone.now()
            monitor.status = 'active'
            WebsiteMonitor.objects.filter(pk=monitor.pk).update(last_checked_at=monitor.last_checked_at,
                                                                status='active')

        with mock.patch.object(WebsiteMonitor, 'check_status', autospec=True, side_effect=fake_check):
            call_command('check_websites', stdout=StringIO())
        self.assertEqual(sorted(checked), sorted([self.m1.pk, self.m2.pk]))

    def test_force_still_checks_everything(self):
        WebsiteMonitor.objects.update(last_checked_at=timezone.now())
        with mock.patch.object(WebsiteMonitor, 'check_status', autospec=True) as check:
            call_command('check_websites', '--force', stdout=StringIO())
        self.assertEqual(check.call_count, 2)

    def test_a_monitor_not_due_is_not_checked(self):
        WebsiteMonitor.objects.filter(pk=self.m1.pk).update(last_checked_at=timezone.now())
        with mock.patch.object(WebsiteMonitor, 'check_status', autospec=True) as check:
            call_command('check_websites', stdout=StringIO())
        self.assertEqual([c.args[0].pk for c in check.call_args_list], [self.m2.pk])
