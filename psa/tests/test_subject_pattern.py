"""The email subject pattern that threads replies (psa.subject_pattern, roadmap 117.80).

The pattern is an administrator setting and the subject comes from whoever sends
the email: patterns with unbounded backtracking are refused on save and by the
poller, and only the start of a subject is searched."""
from django.test import SimpleTestCase

from psa.models import EmailIngestionConfig, Queue, TicketPriority, TicketType
from psa.subject_pattern import (
    DEFAULT_PATTERN, MAX_SUBJECT_LENGTH, PatternError, check_pattern, compile_pattern, find_ticket_number,
)
from psa.tests.test_authz_ops import AuthzOpsBase


class SubjectPatternTests(SimpleTestCase):
    def test_usual_patterns_are_accepted(self):
        for p in (DEFAULT_PATTERN, r'(PSA|TKT)-\d+', r'\[#(\d{4,8})\]', r'(?:Ticket\s+#)?(\d{6})',
                  r'(?P<num>\d{6})', r'(?i)psa-\d+', r'(ab){3}'):
            self.assertEqual(check_pattern(p), p)

    def test_dangerous_or_invalid_patterns_are_refused(self):
        for p in ('(a+)+$', r'(\w*x)*', '(a{1,9}){2,}', '((ab)+c)+', '(?:a+)*', r'(a)\1', '(?P<x>a)(?P=x)',
                  'x' * 201, '', '(unclosed', None):
            with self.subTest(pattern=p), self.assertRaises(PatternError):
                check_pattern(p)

    def test_only_the_start_of_a_subject_is_searched(self):
        rx = compile_pattern(DEFAULT_PATTERN)
        self.assertEqual(find_ticket_number(rx, 'Re: PSA-2026-000123 printer'), 'PSA-2026-000123')
        self.assertEqual(find_ticket_number(rx, 'x' * MAX_SUBJECT_LENGTH + ' PSA-2026-000123'), '')
        self.assertEqual(find_ticket_number(rx, None), '')

    def test_poller_refuses_a_stored_dangerous_pattern(self):
        from psa.management.commands.psa_poll_email import _ticket_pattern
        cfg = EmailIngestionConfig(subject_ticket_pattern='(a+)+$')
        with self.assertRaises(RuntimeError):
            _ticket_pattern(cfg)
        self.assertEqual(_ticket_pattern(EmailIngestionConfig(subject_ticket_pattern=DEFAULT_PATTERN)).pattern,
                         DEFAULT_PATTERN)


class SubjectPatternFormTests(AuthzOpsBase):
    def _data(self, pattern):
        return {'client_org_id': str(self.a.pk), 'name': 'Support', 'source': 'imap',
                'imap_host': 'imap.example.com', 'username': 'u', 'password': 'p',
                'default_queue': str(Queue.objects.first().pk),
                'default_priority': str(TicketPriority.objects.first().pk),
                'default_type': str(TicketType.objects.first().pk), 'is_active': 'on',
                'subject_ticket_pattern': pattern}

    def test_dangerous_pattern_is_not_saved(self):
        c = self._c(self.owner_a, self.a)
        c.post('/psa/email-configs/new/', self._data('(a+)+$'))
        self.assertFalse(EmailIngestionConfig.objects.filter(name='Support').exists())

    def test_valid_pattern_is_saved(self):
        c = self._c(self.owner_a, self.a)
        c.post('/psa/email-configs/new/', self._data(r'(PSA|TKT)-\d+'))
        self.assertEqual(EmailIngestionConfig.objects.get(name='Support').subject_ticket_pattern, r'(PSA|TKT)-\d+')
