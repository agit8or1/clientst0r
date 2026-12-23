"""Durable operator alert e-mails and the full scan's package scan (roadmap 59.23)."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from core import delivery_outbox, operator_alerts
from core.models import DeliveryOutbox, SystemSetting, SystemWarningNotification

User = get_user_model()


def _due_now():
    DeliveryOutbox.objects.update(next_attempt_at=timezone.now() - timedelta(seconds=1), claimed_until=None)


def _smtp_on():
    s = SystemSetting.get_settings()
    s.smtp_enabled = True
    s.smtp_host = 'smtp.example.test'
    s.smtp_from_email = 'alerts@example.test'
    s.site_url = 'https://psa.example.test/'
    s.save()
    SystemSetting.forget_request_copy()


@override_settings(DELIVERY_OUTBOX_ASYNC=False, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class OperatorEmailTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_superuser('op-alert-admin', 'oa@example.test', 'pw')
        _smtp_on()
        self.locmem = mock.patch('core.mailer.get_smtp_connection',
                                 side_effect=lambda s: mail.get_connection())
        self.locmem.start()
        self.addCleanup(self.locmem.stop)

    def test_stored_in_the_callers_transaction(self):
        with self.captureOnCommitCallbacks(execute=False):
            try:
                with transaction.atomic():
                    operator_alerts.queue_email('Rolled back', 'body')
                    raise RuntimeError('refused')
            except RuntimeError:
                pass
            self.assertTrue(operator_alerts.queue_email('Kept', 'body', link_path='/x/'))
        row = DeliveryOutbox.objects.get()
        self.assertEqual((row.kind, row.status, row.payload['title']), ('operator_email', 'pending', 'Kept'))

    def test_lost_after_commit_is_sent_by_the_scheduler_with_link_and_count(self):
        SystemWarningNotification.objects.create(warning_id='w-59-23', severity='high', title='t')
        with self.captureOnCommitCallbacks(execute=False):  # the process stopped before the attempt
            operator_alerts.queue_email('Source down', 'It stopped.', warning_id='w-59-23',
                                        link_path='/security/events/sources/', link_label='Monitoring reliability')
        self.assertEqual(len(mail.outbox), 0)
        delivery_outbox.tick()
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertTrue(msg.subject.endswith('] Source down'), msg.subject)
        self.assertIn('Monitoring reliability: https://psa.example.test/security/events/sources/', msg.body)
        self.assertEqual(DeliveryOutbox.objects.get().status, 'delivered')
        self.assertEqual(SystemWarningNotification.objects.get(warning_id='w-59-23').recipients_count, 1)
        _due_now()
        delivery_outbox.tick()
        self.assertEqual(len(mail.outbox), 1)

    def test_email_switched_off_cancels(self):
        s = SystemSetting.get_settings()
        s.smtp_enabled = False
        s.save()
        SystemSetting.forget_request_copy()
        with self.captureOnCommitCallbacks(execute=True):
            operator_alerts.queue_email('x', 'y')
        self.assertEqual(DeliveryOutbox.objects.get().status, 'cancelled')
        self.assertEqual(len(mail.outbox), 0)

    def test_failed_recipient_is_retried_alone(self):
        User.objects.create_superuser('op-alert-two', 'two@example.test', 'pw')
        real = mail.get_connection

        def flaky(settings):
            conn = real()
            orig = conn.send_messages

            def send(messages):
                if any('two@example.test' in m.to for m in messages):
                    raise OSError('mailbox busy')
                return orig(messages)
            conn.send_messages = send
            return conn
        self.locmem.stop()
        with mock.patch('core.mailer.get_smtp_connection', side_effect=flaky), \
                self.captureOnCommitCallbacks(execute=True):
            operator_alerts.queue_email('Partial', 'body', audience='superusers')
        row = DeliveryOutbox.objects.get()
        self.assertEqual(row.status, 'pending')
        self.assertEqual(row.progress['sent'], ['oa@example.test'])
        self.assertEqual([m.to for m in mail.outbox], [['oa@example.test']])
        self.locmem.start()
        _due_now()
        delivery_outbox.tick()
        row.refresh_from_db()
        self.assertEqual(row.status, 'delivered')
        self.assertEqual([m.to for m in mail.outbox], [['oa@example.test'], ['two@example.test']])

    def test_unknown_audience_refused(self):
        with self.assertRaises(ValueError):
            operator_alerts.queue_email('x', 'y', audience='everyone')


@override_settings(DELIVERY_OUTBOX_ASYNC=False)
class CallerTests(TestCase):
    """Each former thread now stores a row instead (59.23)."""

    def test_connect_status_alert(self):
        from connect import alerts, status
        conn = mock.Mock(pk=4242)
        with mock.patch.object(alerts, '_name', return_value='Peer'), \
                self.captureOnCommitCallbacks(execute=False):
            self.assertTrue(alerts.notify(conn, status.OFFLINE))
        row = DeliveryOutbox.objects.get(kind='operator_email')
        self.assertEqual(row.payload['link_path'], '/settings/integrations/connected-apps/4242/')
        self.assertEqual(row.payload['audience'], 'notification')
        self.assertTrue(row.payload['warning_id'].startswith('connect:4242:'))

    def test_vault_lockdown_goes_to_vault_security_admins(self):
        from vault import lockdown
        ld = mock.Mock(pk=77)
        with mock.patch.object(lockdown, '_scope_text', return_value='install-wide'), \
                self.captureOnCommitCallbacks(execute=False):
            lockdown.notify(ld, 'activated')
        row = DeliveryOutbox.objects.get(kind='operator_email')
        self.assertEqual((row.payload['audience'], row.payload['link_path']), ('vault_security', '/vault/lockdown/77/'))
        self.assertIn('Emergency vault lockdown 77 was activated', row.payload['body'])


@override_settings(DELIVERY_OUTBOX_ASYNC=False)
class PackageScanTests(TestCase):

    def test_one_waiting_scan_at_a_time_and_run_by_the_scheduler(self):
        with self.captureOnCommitCallbacks(execute=False):
            self.assertTrue(operator_alerts.queue_package_scan())
            self.assertTrue(operator_alerts.queue_package_scan())
        self.assertEqual(DeliveryOutbox.objects.filter(kind='package_scan').count(), 1)
        with mock.patch('django.core.management.call_command') as cmd:
            delivery_outbox.tick()
        cmd.assert_called_once()
        self.assertEqual(cmd.call_args.args[0], 'scan_system_packages')
        self.assertEqual(DeliveryOutbox.objects.get().status, 'delivered')

    def test_failed_scan_retries(self):
        with self.captureOnCommitCallbacks(execute=False):
            operator_alerts.queue_package_scan()
        with mock.patch('django.core.management.call_command', side_effect=RuntimeError('apt locked')):
            delivery_outbox.tick()
        row = DeliveryOutbox.objects.get()
        self.assertEqual(row.status, 'pending')
        self.assertIn('RuntimeError', row.last_error)
