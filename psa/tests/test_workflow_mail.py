"""Roadmap 91.11: the workflow step "E-mail a technician" stores its message in
the delivery outbox together with the step's progress. No mail server is
contacted: sending is the test backend or mocked."""
import smtplib
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.db import transaction
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from core import delivery_outbox
from core.models import DeliveryOutbox, Organization, SystemSetting
from psa import workflow_mail, workflow_pending, workflow_runs
from psa.models import WorkflowPendingAction, WorkflowRule, WorkflowRuleRun
from psa.tests._base import _make_msp_tech
from psa.tests.test_workflow_timers import _Base

SEND = 'django.core.mail.EmailMessage.send'


class _MailBase(_Base):
    def rule(self, before=(), after=(), **kw):
        step = {'type': 'notify_user', 'username': 'wft-lead', 'subject': 'Look at this', 'message': 'Please call.'}
        return WorkflowRule.objects.create(
            name='Tell lead', trigger='ticket_updated', conditions={'waiting_on_vendor': True},
            fire_once_per_ticket=True, is_active=True, actions=[*before, {**step, **kw}, *after])

    def fire(self, ticket=None):
        ticket = ticket or self.ticket()
        ticket.waiting_on_vendor = True
        ticket.save()
        return ticket

    def stored(self):
        return DeliveryOutbox.objects.filter(kind='workflow_email')

    def deliver(self):
        """One scheduler pass with every waiting row due and unclaimed."""
        past = timezone.now() - timedelta(seconds=1)
        DeliveryOutbox.objects.update(next_attempt_at=past, claimed_until=None)
        return delivery_outbox.tick()

    def status(self):
        return self.stored().get().status


class StoredWithTheStepTests(_MailBase):
    def waiting_row(self, after=()):
        self.rule(before=[{'type': 'delay', 'duration': '1 hour'}], after=after)
        self.fire()
        row = WorkflowPendingAction.objects.get()
        self.expire(row)
        return row

    def expire(self, row):
        past = timezone.now() - timedelta(seconds=1)
        WorkflowPendingAction.objects.filter(pk=row.pk).update(due_at=past)
        WorkflowPendingAction.objects.filter(pk=row.pk, lease_until__isnull=False).update(lease_until=past)

    def die_before_commit(self, row):
        """The worker is killed after the step ran, before its progress commits."""
        real = workflow_pending._update

        def update(pending, token, **fields):
            if 'progress' in fields:
                raise SystemExit('worker killed')
            return real(pending, token, **fields)
        with mock.patch.object(workflow_pending, '_update', update), self.assertRaises(SystemExit):
            workflow_pending.process_one(row.pk)
        workflow_runs._stack().clear()  # it died with the worker

    def test_a_crash_before_the_commit_does_not_send_twice(self):
        row = self.waiting_row(after=[{'type': 'add_tag', 'tag': 'told'}])
        self.die_before_commit(row)
        self.deliver()
        self.expire(row)
        self.assertEqual(workflow_pending.process_one(row.pk), 'done')
        self.deliver()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.stored().count(), 1)
        row.refresh_from_db()
        row.ticket.refresh_from_db()
        self.assertEqual(row.ticket.tags.count('told'), 1)

    def test_a_crash_before_the_commit_leaves_nothing_stored(self):
        self.die_before_commit(self.waiting_row())
        self.assertEqual(self.stored().count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_a_lost_lease_stores_nothing(self):
        row = self.waiting_row()
        token = workflow_pending._claim(row.pk, timezone.now())
        WorkflowPendingAction.objects.filter(pk=row.pk).update(lease_owner='other')
        row.refresh_from_db()
        self.assertEqual(workflow_pending._continue(row, token), '')
        self.assertEqual(self.stored().count(), 0)

    def test_a_rolled_back_ticket_change_stores_nothing(self):
        self.rule()
        ticket = self.ticket()
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.fire(ticket)
            self.assertEqual(self.stored().count(), 1)
            raise RuntimeError('change refused')
        self.assertEqual(self.stored().count(), 0)
        self.deliver()
        self.assertEqual(len(mail.outbox), 0)

    def test_a_message_that_cannot_be_stored_keeps_the_step_for_a_retry(self):
        self.rule(after=[{'type': 'add_tag', 'tag': 'told'}])
        with mock.patch('core.models.DeliveryOutbox.objects.using', side_effect=RuntimeError('db')):
            ticket = self.fire()
        row = WorkflowPendingAction.objects.get()
        self.assertEqual((row.kind, row.state), ('retry', 'pending'))
        self.assertIn('could not be stored', row.last_error)
        ticket.refresh_from_db()
        self.assertNotIn('told', ticket.tags)
        self.expire(row)
        self.assertEqual(workflow_pending.process_one(row.pk), 'done')
        self.assertEqual(self.stored().count(), 1)

    def test_run_log_says_handed_over_and_payload_has_no_address_or_ticket_text(self):
        self.rule()
        ticket = self.fire()
        step = WorkflowRuleRun.objects.get().actions[0]
        self.assertEqual(step['result'], 'ok')
        self.assertEqual(step['message'], 'e-mail to wft-lead handed to the delivery outbox '
                                          f'(delivery {self.stored().get().pk})')
        self.assertEqual(self.stored().get().payload, {
            'ticket_id': ticket.pk, 'organization_id': self.org.pk, 'user_id': self.lead.pk,
            'subject': 'Look at this', 'message': 'Please call.'})

    @override_settings(DELIVERY_OUTBOX_ASYNC=False)
    def test_sent_right_after_the_commit(self):
        self.rule()
        with self.captureOnCommitCallbacks(execute=True):
            ticket = self.fire()
            self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.status(), 'delivered')
        sent = mail.outbox[0]
        self.assertEqual((sent.to, sent.subject), (['lead@msp.example'], f'[{ticket.ticket_number}] Look at this'))
        self.assertIn('Please call.\n\nTicket ' + ticket.ticket_number, sent.body)


class DeliveryTests(_MailBase):
    def setUp(self):
        super().setUp()
        self.rule()
        self.t = self.fire()

    def assertCancelled(self, why):
        self.deliver()
        row = self.stored().get()
        self.assertEqual(row.status, 'cancelled')
        self.assertIn(why, row.last_error)
        self.assertEqual(len(mail.outbox), 0)

    def test_two_workers_deliver_once(self):
        pk, second = self.stored().get().pk, []

        def send(message, fail_silently=False):
            second.append(delivery_outbox.deliver_one(pk))  # another worker, while this one is sending
            second.append(delivery_outbox.tick()['due'])
            return 1
        with mock.patch(SEND, autospec=True, side_effect=send) as sent:
            self.assertEqual(delivery_outbox.deliver_one(pk), 'delivered')
            self.assertEqual(delivery_outbox.deliver_one(pk), '')
        self.assertEqual((sent.call_count, second), (1, ['', 0]))

    def test_inactive_recipient_cancels(self):
        User.objects.filter(pk=self.lead.pk).update(is_active=False)
        self.assertCancelled('not active')

    def test_deleted_recipient_cancels(self):
        self.lead.delete()
        self.assertCancelled('recipient was deleted')

    def test_recipient_without_address_cancels(self):
        User.objects.filter(pk=self.lead.pk).update(email='')
        self.assertCancelled('no e-mail address')

    def test_deleted_ticket_cancels(self):
        self.t.delete()
        self.assertCancelled('ticket was deleted')

    def test_lost_access_to_the_customer_cancels(self):
        other = Organization.objects.create(name='Beta', slug='wfm-beta')
        profile = self.lead.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([other])
        self.assertCancelled('not authorized for this customer')

    def test_ticket_moved_to_another_customer_cancels(self):
        other = Organization.objects.create(name='Beta', slug='wfm-beta')
        type(self.t).objects.filter(pk=self.t.pk).update(organization=other)
        self.assertCancelled('another customer')

    def test_mail_errors_are_retried_and_keep_the_message_id(self):
        for error in (ConnectionRefusedError(), TimeoutError(), smtplib.SMTPServerDisconnected('gone'),
                      smtplib.SMTPRecipientsRefused({'lead@msp.example': (451, b'later')})):
            with self.subTest(error=type(error).__name__), mock.patch(SEND, side_effect=error):
                self.deliver()
                row = self.stored().get()
                self.assertEqual(row.status, 'pending')
                self.assertIn(type(error).__name__, row.last_error)
                self.assertNotIn('lead@msp.example', row.last_error)
        self.assertEqual(self.deliver()['delivered'], 1)
        row = self.stored().get()
        self.assertEqual((row.status, row.attempts), ('delivered', 5))
        self.assertEqual(mail.outbox[0].message()['Message-ID'], f'<workflow-{row.event_id.hex}@clientst0r.local>')

    def test_a_definite_refusal_is_not_retried(self):
        for error in (smtplib.SMTPRecipientsRefused({'lead@msp.example': (550, b'unknown')}),
                      smtplib.SMTPDataError(554, b'rejected')):
            with self.subTest(error=type(error).__name__), mock.patch(SEND, side_effect=error):
                self.stored().update(status='pending')
                self.deliver()
                self.assertEqual(self.status(), 'dead')

    def test_the_known_limit_a_copy_has_the_same_message_id(self):
        """A stop between the mail server's yes and our note of it sends again."""
        pk = self.stored().get().pk
        with mock.patch.object(delivery_outbox, '_finish', side_effect=SystemExit), self.assertRaises(SystemExit):
            delivery_outbox.deliver_one(pk)
        self.deliver()
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(len({m.message()['Message-ID'] for m in mail.outbox}), 1)

    def test_settings_email_is_used_when_set_up(self):
        conf = SystemSetting.get_settings()
        conf.smtp_enabled, conf.smtp_host, conf.smtp_from_email = True, 'mail.msp.example', 'desk@msp.example'
        conf.save()
        with mock.patch('core.mailer.get_smtp_connection', return_value=mail.get_connection()) as connection:
            self.deliver()
        self.assertEqual(connection.call_count, 1)
        self.assertIn('desk@msp.example', mail.outbox[0].from_email)
        self.stored().update(status='pending')
        with mock.patch('core.mailer.get_smtp_connection', return_value=None):
            self.deliver()
        self.assertEqual(self.status(), 'pending')
        self.assertEqual(len(mail.outbox), 1)


class CustomerSeparationTests(_MailBase):
    def test_each_message_goes_only_to_people_of_that_customer(self):
        other = Organization.objects.create(name='Beta', slug='wfm-beta')
        for name, org in (('wfm-a', self.org), ('wfm-b', other)):
            user = User.objects.create_user(name, f'{name}@msp.example', 'pw')
            _make_msp_tech(user)
            user.profile.client_scope = 'selected'
            user.profile.save()
            user.profile.scope_organizations.set([org])
        self.rule(username='wfm-a', after=[{'type': 'notify_user', 'username': 'wfm-b'}])
        mine, theirs = self.fire(), self.fire(self.ticket(org=other))
        self.assertEqual(self.stored().count(), 2)
        self.deliver()
        self.assertEqual(sorted((m.to[0], m.subject.split(']')[0][1:]) for m in mail.outbox),
                         [('wfm-a@msp.example', mine.ticket_number), ('wfm-b@msp.example', theirs.ticket_number)])


class MessageIdTests(SimpleTestCase):
    def test_only_a_plain_host_name_is_used_as_domain(self):
        row = DeliveryOutbox(kind='workflow_email')
        for value, domain in (('mail.msp.example', 'mail.msp.example'), (' msp.example ', 'msp.example'),
                              (None, 'clientst0r.local'), ('', 'clientst0r.local'),
                              ('a b.example', 'clientst0r.local'), ('x>\r\nBcc: a@b.example', 'clientst0r.local'),
                              ('-bad.example', 'clientst0r.local'), ('a.' * 130 + 'example', 'clientst0r.local')):
            with self.subTest(value=value), override_settings(PSA_OUTBOUND_MESSAGE_ID_DOMAIN=value):
                self.assertEqual(workflow_mail.message_id(row), f'<workflow-{row.event_id.hex}@{domain}>')
