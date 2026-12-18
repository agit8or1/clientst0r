"""153.85 (RUN-07): a fire-once rule whose later action fails does not repeat
its earlier actions. The firing marker was written after every action ran, so
an error left it unwritten and the rule ran again at the next event or SLA tick
(an internal note, assignment or watcher each time, up to the hourly limit)."""
from django.test import TestCase

from core.models import Organization
from psa.models import (Queue, Ticket, TicketComment, TicketPriority, TicketStatus, TicketType, WorkflowRule,
                        WorkflowRuleFiring)
from psa.tests._base import _setup_seed


class FireOnceFailureTests(TestCase):
    def setUp(self):
        _setup_seed()
        self.org = Organization.objects.create(name='Once Co', slug='wf-once-15385')
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='T', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.filter(slug='new').first())

    def _touch(self, times):
        for _ in range(times):
            self.ticket.refresh_from_db()
            self.ticket.subject += '.'
            self.ticket.save()

    def _notes(self):
        return TicketComment.objects.filter(ticket=self.ticket, source='workflow', body='step one').count()

    def test_failed_action_does_not_repeat_the_earlier_ones(self):
        rule = WorkflowRule.objects.create(
            name='Once', trigger='ticket_updated', conditions={}, is_active=True, fire_once_per_ticket=True,
            actions=[{'type': 'add_internal_note', 'body': 'step one'},
                     {'type': 'fire_rule'}])                 # raises: fire_rule requires "name"
        self._touch(3)
        rule.refresh_from_db()
        self.assertEqual(self._notes(), 1)
        self.assertIn('requires "name"', rule.last_error)
        self.assertEqual(WorkflowRuleFiring.objects.filter(rule=rule, ticket=self.ticket).count(), 1)

    def test_rule_whose_conditions_do_not_match_keeps_its_firing(self):
        rule = WorkflowRule.objects.create(
            name='Later', trigger='ticket_updated', is_active=True, fire_once_per_ticket=True,
            conditions={'subject_contains': 'urgent'},
            actions=[{'type': 'add_internal_note', 'body': 'step one'}])
        self._touch(2)
        self.assertFalse(WorkflowRuleFiring.objects.filter(rule=rule).exists())
        self.ticket.refresh_from_db()
        self.ticket.subject = 'urgent now'
        self.ticket.save()
        self._touch(2)
        self.assertEqual(self._notes(), 1)
