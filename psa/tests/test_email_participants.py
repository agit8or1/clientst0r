"""117.178: only someone already on a ticket can reply to it by its number
alone, or add people to its Cc list."""
import email

from django.contrib.auth.models import User
from django.test import TestCase

from accounts.models import Membership, Role
from core.models import Organization
from psa.email_parsing import parse_authentication_results
from psa.management.commands.psa_poll_email import Command, _ticket_pattern
from psa.models import (
    EmailIngestionConfig, EmailMessage, Queue, Ticket, TicketComment, TicketPriority, TicketStatus, TicketType,
)
from psa.tests._base import _setup_seed

FAIL = 'Authentication-Results: mx.msp.test; dmarc=fail\n'


class EmailParticipantTests(TestCase):
    def setUp(self):
        _setup_seed()
        self.org = Organization.objects.create(name='Acme', slug='acme-part')
        self.new = TicketStatus.objects.filter(slug='new').first()
        self.config = EmailIngestionConfig.objects.create(
            organization=self.org, name='Support', username='support@msp.test', default_queue=Queue.objects.first(),
            default_priority=TicketPriority.objects.first(), default_type=TicketType.objects.first())
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='HR case', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(), status=self.new,
            requester_email='alice@acme.test', visibility='client', client_can_view=True)
        self.n = 0

    def send(self, sender, cc='watcher@evil.test', subject=None, extra=''):
        self.n += 1
        subject = subject or f'Re: {self.ticket.ticket_number}'
        msg = email.message_from_string(
            f'{extra}From: X <{sender}>\nTo: support@msp.test\nCc: {cc}\nSubject: {subject}\n'
            f'Message-ID: <m{self.n}@x.test>\n\nThanks, any update?\n')
        self.config.refresh_from_db()
        result = Command()._process_message(
            self.config, self.new, msg, dmarc_strict=self.config.enforce_dmarc,
            spam_threshold=self.config.spam_keyword_threshold, ticket_pattern=_ticket_pattern(self.config))
        self.ticket.refresh_from_db()
        return result

    def member(self, name, role):
        user = User.objects.create_user(name, f'{name}@acme.test', 'pw')
        Membership.objects.create(user=user, organization=self.org, role=role, is_active=True)

    def assert_untouched(self):
        self.assertEqual(self.ticket.cc_emails or [], [])
        self.assertFalse(TicketComment.objects.filter(ticket=self.ticket, source='email').exists())

    def test_outsider_with_the_number_gets_a_separate_ticket(self):
        self.assertEqual(self.send('stranger@evil.test'), 'created')
        self.assert_untouched()
        other = Ticket.objects.exclude(pk=self.ticket.pk).get()
        self.assertEqual(other.requester_email, 'stranger@evil.test')
        note = other.comments.get(is_internal=True, source='email')
        self.assertIn(self.ticket.ticket_number, note.body)

    def test_coworker_who_may_not_see_the_ticket_is_an_outsider(self):
        self.member('bob', Role.READONLY)
        self.assertEqual(self.send('bob@acme.test'), 'created')
        self.assert_untouched()

    def test_people_on_the_ticket_reply_and_copy_others(self):
        self.member('boss', Role.OWNER)
        for sender, cc in (('Alice@acme.test', 'one@acme.test'), ('one@acme.test', 'two@acme.test'),
                           ('boss@acme.test', 'three@acme.test')):
            with self.subTest(sender):
                self.assertEqual(self.send(sender, cc=cc), 'replied')
                self.assertIn(cc, self.ticket.cc_emails)

    def test_forged_requester_is_an_outsider(self):
        self.assertEqual(self.send('alice@acme.test', extra=FAIL), 'created')
        self.assert_untouched()

    def test_a_verdict_sent_with_the_message_does_not_count(self):
        msg = email.message_from_string(FAIL + 'Authentication-Results: x; dmarc=pass\n\nx')
        self.assertEqual(parse_authentication_results(msg)['dmarc'], 'fail')

    def test_threaded_reply_from_someone_else_adds_nobody(self):
        EmailMessage.objects.create(organization=self.org, ticket=self.ticket, ingestion_config=self.config,
                                    direction='out', message_id='<sent@msp.test>', from_email='support@msp.test')
        self.assertEqual(self.send('forwarded@other.test', subject='Re: HR case',
                                   extra='In-Reply-To: <sent@msp.test>\n'), 'replied')
        self.assertEqual(self.ticket.cc_emails or [], [])

    def test_a_new_ticket_keeps_the_people_copied(self):
        self.assertEqual(self.send('new@acme.test', cc='boss@acme.test', subject='Printer'), 'created')
        self.assertEqual(Ticket.objects.get(subject='Printer').cc_emails, ['boss@acme.test'])

    def test_mailbox_gates_hold_messages(self):
        EmailIngestionConfig.objects.update(enforce_dmarc=True)
        self.assertEqual(self.send('alice@acme.test', extra=FAIL), 'quarantined')
        self.assert_untouched()
