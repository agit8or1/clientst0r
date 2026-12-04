"""Roadmap 93.4 — a priority change keeps the SLA pause credit, on every path.

Time spent in a pausing status (Waiting on Client / Vendor) pushes both due
dates out when the ticket resumes (`psa.sla.resume_sla`) and is added to
`Ticket.sla_paused_minutes`. The priority-change recompute used to re-anchor at
`created_at` and drop that credit, so a ticket that had waited on the customer
for a day could breach the moment its priority changed. And the workflow
`set_priority` action changed the priority without moving the deadlines at all.

Every path now goes through `psa.sla.recompute_for_priority_change`: staff
quick action, mobile PATCH, alert-policy escalation, workflow `set_priority`
and the AI-suggested priority action. The workflow dry run stays read-only.
"""
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from psa import sla, workflow_dry_run, workflow_engine
from psa.models import (
    ClientPSASettings, Queue, Ticket, TicketPriority, TicketStatus, TicketType, WorkflowRule,
)
from psa.routing.tests import _login
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed

SLACK = timedelta(seconds=5)
JSON = {'HTTP_ACCEPT': 'application/json', 'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PriorityChangeSlaTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Prio SLA Co', slug='prio-sla-co')
        ClientPSASettings.objects.create(organization=cls.org, portal_enabled=True)
        cls.open = TicketStatus.objects.create(name='Working 93.4', slug='p934-open')
        cls.waiting = TicketStatus.objects.create(name='Waiting 93.4', slug='p934-wait', pauses_sla=True)
        cls.low = TicketPriority.objects.create(code='Q4', name='Low 93.4', sort_order=90,
                                                response_target_minutes=480, resolution_target_minutes=2880)
        cls.high = TicketPriority.objects.create(code='Q1', name='High 93.4', sort_order=91,
                                                 response_target_minutes=30, resolution_target_minutes=240)
        cls.admin = User.objects.create_superuser('p934-admin', 'a@p934.example', 'pw')

    def _ticket(self, **kw):
        return Ticket.objects.create(
            organization=self.org, subject=kw.pop('subject', 'Printer down'), status=self.open,
            priority=self.low, queue=Queue.objects.first(), ticket_type=TicketType.objects.first(), **kw)

    def _completed_pause(self, t, minutes):
        """Wait on the client for `minutes`, then resume, through the real
        status-change signal."""
        t.status = self.waiting
        t.save()
        Ticket.objects.filter(pk=t.pk).update(sla_paused_at=timezone.now() - timedelta(minutes=minutes))
        t.refresh_from_db()
        t.status = self.open
        t.save()
        t.refresh_from_db()
        self.assertEqual(t.sla_paused_minutes, minutes)
        self.assertIsNone(t.sla_paused_at)
        return t

    def _expected(self, t, priority, paused):
        return (t.created_at + timedelta(minutes=priority.response_target_minutes + paused),
                t.created_at + timedelta(minutes=priority.resolution_target_minutes + paused))

    def assertDue(self, t, priority, paused):
        t.refresh_from_db()
        fr, res = self._expected(t, priority, paused)
        self.assertAlmostEqual(t.first_response_due_at, fr, delta=SLACK)
        self.assertAlmostEqual(t.resolution_due_at, res, delta=SLACK)

    # ----- the helper ---------------------------------------------------------

    def test_completed_pause_credit_is_kept(self):
        t = self._completed_pause(self._ticket(), 90)
        self.assertDue(t, self.low, 90)  # what resume_sla did
        prior = t.priority_id
        t.priority = self.high
        self.assertTrue(sla.recompute_for_priority_change(t, prior))
        self.assertDue(t, self.high, 90)
        self.assertEqual(t.priority, self.high)  # save=True writes the priority too

    def test_currently_paused_then_resume_gives_the_right_deadline(self):
        t = self._ticket()
        t.status = self.waiting
        t.save()
        # 30 minutes from an earlier, completed pause; this one began 45 minutes ago.
        Ticket.objects.filter(pk=t.pk).update(sla_paused_minutes=30,
                                              sla_paused_at=timezone.now() - timedelta(minutes=45))
        t.refresh_from_db()
        prior = t.priority_id
        t.priority = self.high
        sla.recompute_for_priority_change(t, prior)
        # Only the completed pause counts while the pause is open ...
        self.assertDue(t, self.high, 30)
        t.status = self.open
        t.save()
        t.refresh_from_db()
        # ... and resuming adds the open one exactly once.
        self.assertEqual(t.sla_paused_minutes, 75)
        self.assertDue(t, self.high, 75)
        # A recompute now agrees with the stored deadlines.
        fr, res = sla.compute_due_dates(t)
        self.assertAlmostEqual(res, t.resolution_due_at, delta=timedelta(seconds=60))
        self.assertAlmostEqual(fr, t.first_response_due_at, delta=timedelta(seconds=60))

    def test_unchanged_priority_does_not_recompute(self):
        t = self._ticket()
        manual = timezone.now() + timedelta(days=9)
        Ticket.objects.filter(pk=t.pk).update(resolution_due_at=manual)
        t.refresh_from_db()
        with mock.patch('psa.sla.apply_due_dates') as m:
            self.assertFalse(sla.recompute_for_priority_change(t, t.priority_id))
        m.assert_not_called()
        self.assertEqual(t.resolution_due_at, manual)

    def test_settled_response_deadline_is_left_alone(self):
        t = self._ticket()
        responded = timezone.now()
        Ticket.objects.filter(pk=t.pk).update(first_response_at=responded)
        t.refresh_from_db()
        before = t.first_response_due_at
        prior = t.priority_id
        t.priority = self.high
        sla.recompute_for_priority_change(t, prior)
        t.refresh_from_db()
        self.assertEqual(t.first_response_due_at, before)
        self.assertAlmostEqual(t.resolution_due_at, t.created_at + timedelta(minutes=240), delta=SLACK)

    def test_create_is_unchanged(self):
        t = self._ticket()
        self.assertDue(t, self.low, 0)

    # ----- each priority-change path -------------------------------------------

    def test_staff_quick_action(self):
        t = self._completed_pause(self._ticket(), 60)
        _login(self.client, self.admin)
        r = self.client.post(reverse('psa:ticket_quick_action', args=[t.ticket_number]),
                             {'action': 'set_priority', 'priority': self.high.pk}, **JSON)
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual(t.priority, self.high)
        self.assertDue(t, self.high, 60)

    def test_mobile_patch(self):
        from api_mobile.models import MobileAuthToken
        tech = _make_msp_tech(User.objects.create_user('p934-tech', password='pw'))
        Membership.objects.create(user=tech, organization=self.org, role=Role.EDITOR, is_active=True)
        token, _ = MobileAuthToken.issue(tech)
        t = self._completed_pause(self._ticket(), 120)
        r = Client().patch(f'/api/mobile/v1/tickets/{t.pk}/', data=json.dumps({'priority_id': self.high.pk}),
                           content_type='application/json', HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertDue(t, self.high, 120)

    def test_alert_policy_escalation(self):
        from psa.routing import alert_policy
        from psa.routing.models import AlertTicketLink
        t = self._completed_pause(self._ticket(subject='Disk full'), 40)
        link = AlertTicketLink.objects.create(
            source='rmm', external_id='p934-alert', organization=self.org, disposition='created', ticket=t,
            rule_snapshot={'escalate_after_minutes': 30, 'escalation_priority_id': self.high.pk})
        AlertTicketLink.objects.filter(pk=link.pk).update(created_at=timezone.now() - timedelta(minutes=31))
        self.assertIsNotNone(alert_policy._escalate(link.pk, timezone.now()))
        t.refresh_from_db()
        self.assertEqual(t.priority, self.high)
        self.assertIsNotNone(t.escalated_at)
        self.assertDue(t, self.high, 40)

    def test_workflow_set_priority_recomputes(self):
        t = self._completed_pause(self._ticket(), 15)
        workflow_engine.run_action(t, {'type': 'set_priority', 'code': self.high.code})
        t.refresh_from_db()
        self.assertEqual(t.priority, self.high)
        self.assertDue(t, self.high, 15)

    def test_workflow_set_priority_unchanged_keeps_dates(self):
        t = self._ticket()
        manual = timezone.now() + timedelta(days=9)
        Ticket.objects.filter(pk=t.pk).update(resolution_due_at=manual)
        t.refresh_from_db()
        workflow_engine.run_action(t, {'type': 'set_priority', 'code': self.low.code})
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, manual)

    def test_workflow_rule_on_create_moves_the_deadlines(self):
        WorkflowRule.objects.create(name='P934 escalate printers', trigger='ticket_created', is_active=True,
                                    conditions={'subject_contains': 'p934-vip'},
                                    actions=[{'type': 'set_priority', 'code': self.high.code}])
        t = self._ticket(subject='p934-vip printer')
        t.refresh_from_db()
        self.assertEqual(t.priority, self.high)
        self.assertDue(t, self.high, 0)

    def test_workflow_dry_run_changes_nothing(self):
        t = self._completed_pause(self._ticket(), 20)
        before = Ticket.objects.filter(pk=t.pk).values(
            'priority_id', 'first_response_due_at', 'resolution_due_at', 'updated_at').get()
        rule = WorkflowRule.objects.create(name='P934 dry', trigger='ticket_updated', is_active=True,
                                           conditions={}, actions=[{'type': 'set_priority',
                                                                    'code': self.high.code}])
        with mock.patch('psa.sla.recompute_for_priority_change') as m:
            res = workflow_dry_run.dry_run(rule, t, rule.trigger)
        m.assert_not_called()
        self.assertEqual(res['steps'][0]['status'], 'would')
        after = Ticket.objects.filter(pk=t.pk).values(
            'priority_id', 'first_response_due_at', 'resolution_due_at', 'updated_at').get()
        self.assertEqual(before, after)

    def test_ai_suggested_priority(self):
        from decimal import Decimal

        from core.models import SystemSetting
        from psa_ai.models import AISuggestion
        from psa_ai.services.action_applier import apply_suggestion
        s = SystemSetting.get_settings()
        s.psa_ai_enabled = True
        s.save()
        user = User.objects.create_user('p934-ai', password='pw', email='ai@p934.example')
        Membership.objects.update_or_create(user=user, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        t = self._completed_pause(self._ticket(), 50)
        suggestion = AISuggestion.objects.create(
            organization=self.org, native_ticket=t, kind='action', risk_level='low', review_state='draft',
            model_name='m', confidence=Decimal('0.9'), action_type='set_priority',
            action_payload={'target_code': self.high.code}, suggested_body='raise it', requested_by=user)
        log = apply_suggestion(suggestion, actor=user)
        self.assertTrue(log.success, log.error)
        self.assertDue(t, self.high, 50)
