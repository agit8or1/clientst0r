"""Roadmap 52.25 — notification e-mail digests."""
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.digests import send_due_digests
from accounts.models import EmailDigestItem, UserProfile
from psa.notifications import _send_email


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class EmailDigestTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user('digest-tech', email='tech@example.com', password='pw')
        self.profile, _ = UserProfile.objects.get_or_create(user=self.user)

    def _set(self, freq, **extra):
        self.profile.notification_frequency = freq
        for k, v in extra.items():
            setattr(self.profile, k, v)
        self.profile.save()
        self.user.refresh_from_db()

    def test_realtime_sends_now(self):
        self._set('realtime')
        ok, why = _send_email(self.user, 'Assigned', 'body', digest=True)
        self.assertTrue(ok)
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(EmailDigestItem.objects.exists())

    def test_digest_holds_then_sends_one_email_when_due(self):
        self._set('hourly')
        _send_email(self.user, 'Assigned T-1', 'first body', digest=True)
        _send_email(self.user, 'Assigned T-2', 'second body', digest=True)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(EmailDigestItem.objects.count(), 2)
        self.assertEqual(send_due_digests()['sent'], 0)  # not an hour old yet
        EmailDigestItem.objects.update(created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(send_due_digests()['sent'], 1)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn('2 notifications', msg.subject)
        self.assertIn('Assigned T-1', msg.body)
        self.assertIn('second body', msg.body)
        self.assertFalse(EmailDigestItem.objects.exists())

    def test_non_digest_mail_is_never_held(self):
        self._set('weekly')
        _send_email(self.user, 'Approval needed', 'act now')
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(EmailDigestItem.objects.exists())

    def test_switch_back_to_realtime_flushes(self):
        self._set('daily')
        _send_email(self.user, 'Scheduled', 'body', digest=True)
        self._set('realtime')
        self.assertEqual(send_due_digests()['sent'], 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_notifications_off_drops_held_items(self):
        self._set('daily')
        _send_email(self.user, 'Scheduled', 'body', digest=True)
        self._set('daily', email_notifications=False)
        self.assertEqual(send_due_digests()['dropped'], 1)
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(EmailDigestItem.objects.exists())

    def test_failed_send_keeps_items(self):
        self._set('hourly')
        _send_email(self.user, 'Assigned', 'body', digest=True)
        EmailDigestItem.objects.update(created_at=timezone.now() - timedelta(hours=2))
        with self.settings(EMAIL_BACKEND='core.tests.nonexistent.Backend'):
            out = send_due_digests()
        self.assertEqual(out['failed'], 1)
        self.assertEqual(EmailDigestItem.objects.count(), 1)

    def test_command_and_scheduler_registration(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        self.assertEqual(COMMAND_TASKS['send_email_digests'], ('send_email_digests', []))
        self.assertIn('send_email_digests', {d['task_type'] for d in ScheduledTask.PERIODIC_COMMAND_DEFAULTS})
        out = StringIO()
        call_command('send_email_digests', stdout=out)
        self.assertIn('digests sent=0', out.getvalue())

    def test_profile_form_keeps_frequency_when_omitted(self):
        from accounts.forms import UserProfileForm
        self._set('weekly')
        form = UserProfileForm(instance=self.profile, user=self.user)
        self.assertIn('notification_frequency', form.fields)
        self.assertFalse(form.fields['notification_frequency'].required)
