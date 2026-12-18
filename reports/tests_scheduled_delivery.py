"""Phase 110.6: scheduled report delivery status, failure records and
retry with a growing delay; the schedule list shows failing schedules."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from reports.models import GeneratedReport, ReportTemplate, ScheduledReport
from reports.tests import TEST_MIDDLEWARE


class _Base(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name='Delivery Co', slug='delivery-co')
        self.root = User.objects.create_superuser('deliv_root', 'r@x.com', 'pw')
        self.template = ReportTemplate.objects.create(
            name='Delivery Report', report_type='organization_metrics', query_template='', is_global=True,
            created_by=self.root)
        self.s = ScheduledReport.objects.create(
            name='Nightly', template=self.template, organization=self.org, frequency='daily',
            delivery_method='email', recipients=[], output_format='csv',
            next_run=timezone.now() - timedelta(minutes=5))

    def run_due(self):
        call_command('run_scheduled_reports', verbosity=0, stdout=mock.MagicMock(), stderr=mock.MagicMock())
        self.s.refresh_from_db()


class DeliveryStatusTests(_Base):

    def test_success_is_recorded(self):
        self.run_due()
        self.assertEqual(self.s.last_status, 'ok')
        self.assertEqual(self.s.consecutive_failures, 0)
        self.assertIsNotNone(self.s.last_success_at)
        self.assertGreater(self.s.next_run, timezone.now() + timedelta(hours=23))

    def test_generation_failure_is_recorded_and_retried_with_growing_delay(self):
        with mock.patch('reports.generators.generate_report', side_effect=RuntimeError('disk full')):
            self.run_due()
            self.assertEqual(self.s.last_status, 'failed')
            self.assertIn('disk full', self.s.last_error)
            self.assertEqual(self.s.consecutive_failures, 1)
            first = self.s.next_run - self.s.last_run
            self.assertEqual(first, timedelta(minutes=15))
            failed = GeneratedReport.objects.filter(scheduled_report=self.s, status='failed')
            self.assertEqual(failed.count(), 1)
            self.assertIn('disk full', failed.get().error_message)
            # Not retried on the very next tick.
            self.run_due()
            self.assertEqual(self.s.consecutive_failures, 1)
            ScheduledReport.objects.filter(pk=self.s.pk).update(next_run=timezone.now() - timedelta(seconds=1))
            self.run_due()
            self.assertEqual(self.s.consecutive_failures, 2)
            self.assertEqual(self.s.next_run - self.s.last_run, timedelta(minutes=30))
        ScheduledReport.objects.filter(pk=self.s.pk).update(next_run=timezone.now() - timedelta(seconds=1))
        self.run_due()
        self.assertEqual(self.s.last_status, 'ok')
        self.assertEqual(self.s.consecutive_failures, 0)
        self.assertEqual(self.s.last_error, '')

    def test_retry_delay_is_capped_at_a_day(self):
        self.s.consecutive_failures = 30
        self.assertEqual(self.s.retry_delay(), timedelta(days=1))

    def test_email_not_delivered_is_a_failure(self):
        ScheduledReport.objects.filter(pk=self.s.pk).update(recipients=['ops@example.com'])
        self.run_due()   # no SMTP configured in tests
        self.assertEqual(self.s.last_status, 'delivery_failed')
        self.assertIn('Email not sent', self.s.last_error)
        self.assertEqual(self.s.consecutive_failures, 1)
        self.assertEqual(self.s.next_run - self.s.last_run, timedelta(minutes=15))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ScheduleListTests(_Base):

    def test_failing_schedule_is_shown_and_can_be_retried(self):
        ScheduledReport.objects.filter(pk=self.s.pk).update(
            last_status='failed', last_error='Generation failed: disk full', consecutive_failures=2,
            next_run=timezone.now() + timedelta(hours=1))
        self.client.force_login(self.root)
        r = self.client.get(reverse('reports:scheduled_list'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-failing-count="1"')
        self.assertContains(r, 'Generation failed: disk full')
        r = self.client.post(reverse('reports:scheduled_retry', args=[self.s.pk]))
        self.assertEqual(r.status_code, 302)
        self.s.refresh_from_db()
        self.assertLessEqual(self.s.next_run, timezone.now())

    def test_retry_needs_post(self):
        self.client.force_login(self.root)
        r = self.client.get(reverse('reports:scheduled_retry', args=[self.s.pk]))
        self.assertEqual(r.status_code, 405)


class PartialDeliveryTests(_Base):
    """153.81: one refused address no longer makes the run retry and re-send
    the report to every recipient already served (it was re-sent on every
    retry, 15 minutes doubling up to a day, with no end)."""

    def test_refused_address_does_not_resend_to_the_others(self):
        from django.core import mail
        ScheduledReport.objects.filter(pk=self.s.pk).update(
            recipients=['a@example.com', 'bad@example.com', 'c@example.com'])
        real_send = mail.EmailMessage.send

        def send(msg, fail_silently=False):
            if 'bad@example.com' in msg.to:
                raise OSError('550 mailbox unavailable')
            return real_send(msg, fail_silently=fail_silently)
        conn = mail.get_connection('django.core.mail.backends.locmem.EmailBackend')
        with mock.patch('core.mailer.get_smtp_connection', return_value=conn), \
                mock.patch.object(mail.EmailMessage, 'send', send):
            self.run_due()
            self.assertEqual(sorted(m.to[0] for m in mail.outbox), ['a@example.com', 'c@example.com'])
            self.assertEqual(self.s.last_status, 'delivery_failed')
            self.assertIn('bad@example.com', self.s.last_error)
            self.assertGreater(self.s.next_run, timezone.now() + timedelta(hours=23))   # not retried
            self.run_due()
            self.assertEqual(len(mail.outbox), 2)

    def test_nothing_delivered_is_still_retried(self):
        from django.core import mail
        ScheduledReport.objects.filter(pk=self.s.pk).update(recipients=['bad@example.com'])
        conn = mail.get_connection('django.core.mail.backends.locmem.EmailBackend')
        with mock.patch('core.mailer.get_smtp_connection', return_value=conn), \
                mock.patch.object(mail.EmailMessage, 'send', side_effect=OSError('550')):
            self.run_due()
        self.assertEqual(self.s.last_status, 'delivery_failed')
        self.assertEqual(self.s.next_run - self.s.last_run, timedelta(minutes=15))
