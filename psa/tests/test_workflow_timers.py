"""Roadmap 91.6 (time-based triggers, delays, waits, approval gate), 91.7
(bounded retries), 91.8 (per-customer overrides) and 91.2 (rule versions).

Time is frozen by patching django.utils.timezone.now. Calendar: Mon-Fri
09:00-17:00 America/New_York. 2026-12-04 is a Friday.
"""
import json
from datetime import UTC, datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase, override_settings

from accounts.models import RoleTemplate
from audit.models import AuditLog
from core import delivery_outbox
from core.models import Organization
from psa import (
    sla_calendar,
    workflow_dry_run,
    workflow_graph,
    workflow_pending,
    workflow_timers,
)
from psa.models import (
    Charge,
    Queue,
    SLACalendar,
    Ticket,
    TicketComment,
    TicketPriority,
    TicketStatus,
    TicketType,
    WorkflowPendingAction,
    WorkflowRule,
    WorkflowRuleOverride,
    WorkflowRuleRun,
    WorkflowRuleVersion,
    WorkflowTimerMark,
)
from psa.tests._base import (
    TEST_MIDDLEWARE,
    _enable_psa_global,
    _make_msp_tech,
    _setup_seed,
)

NY = ZoneInfo('America/New_York')
EIGHT_FIVE = {str(d): [['09:00', '17:00']] for d in range(5)}
FRI_1600 = datetime(2026, 12, 4, 16, 0, tzinfo=NY)
MON_1000 = datetime(2026, 12, 7, 10, 0, tzinfo=NY)


def at(moment):
    """Freeze timezone.now() at `moment` (UTC)."""
    return mock.patch('django.utils.timezone.now', return_value=moment.astimezone(UTC))


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


class _Base(TestCase):
    def setUp(self):
        _setup_seed()
        sla_calendar.clear_cache()
        self.org = Organization.objects.create(name='Acme', slug='wft-acme')
        self.office = SLACalendar.objects.create(name='Office 8x5 wft', time_zone='America/New_York',
                                                 weekly_hours=EIGHT_FIVE)
        self.lead = User.objects.create_user('wft-lead', 'lead@msp.example', 'pw')
        _make_msp_tech(self.lead)
        self.open_status = TicketStatus.objects.filter(slug='new').first()

    def ticket(self, org=None, **kw):
        t = Ticket.objects.create(
            organization=org or self.org, subject='Switch down', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=self.open_status, vendor_contact='support@vendor.example', **kw)
        Ticket.objects.filter(pk=t.pk).update(sla_calendar=self.office)
        t.refresh_from_db()
        return t

    def escalation_rule(self, after=None, **kw):
        actions = [{'type': 'add_internal_note', 'body': 'Escalated to the vendor'},
                   {'type': 'delay', 'duration': '2 business hours', 'cancel_if_reply_from': 'vendor'},
                   {'type': 'notify_user', 'username': 'wft-lead', 'subject': 'Vendor has not answered'}]
        if after:
            actions += after
        return WorkflowRule.objects.create(
            name='Vendor escalation', trigger='ticket_updated', conditions={'waiting_on_vendor': True},
            actions=actions, fire_once_per_ticket=True, is_active=True, **kw)

    def escalate(self, ticket, when=FRI_1600):
        with at(when):
            ticket.waiting_on_vendor = True
            ticket.save()

    def tick(self, when):
        """The workflow tick, then the scheduler's delivery of stored e-mails."""
        with at(when):
            counts = workflow_pending.tick()
            delivery_outbox.tick()
            return counts


class DelayAcceptanceTests(_Base):
    """Wait two business hours after a vendor escalation; notify the lead only
    if still unanswered; cancel if the vendor responds."""

    def test_two_business_hours_span_the_weekend(self):
        rule = self.escalation_rule()
        t = self.ticket()
        self.escalate(t)
        row = WorkflowPendingAction.objects.get(rule=rule, ticket=t)
        self.assertEqual(row.state, 'pending')
        self.assertEqual(row.kind, 'delay')
        # Friday 16:00-17:00 is one hour, Monday 09:00-10:00 the second.
        self.assertEqual(row.due_at, MON_1000.astimezone(UTC))
        self.assertEqual([a['type'] for a in row.actions], ['notify_user'])
        run = WorkflowRuleRun.objects.get(rule=rule)
        self.assertEqual(run.outcome, 'waiting')
        self.assertEqual(run.run_key, row.run_key)
        self.assertEqual([a['result'] for a in run.actions], ['ok', 'waiting'])
        # Not before it is due: Saturday, and one minute early on Monday.
        self.tick(datetime(2026, 12, 5, 12, 0, tzinfo=NY))
        self.tick(MON_1000 - timedelta(minutes=1))
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(WorkflowPendingAction.objects.get(pk=row.pk).state, 'pending')
        self.tick(MON_1000 + timedelta(minutes=3))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['lead@msp.example'])
        self.assertIn('Vendor has not answered', mail.outbox[0].subject)
        row.refresh_from_db()
        self.assertEqual(row.state, 'done')
        cont = WorkflowRuleRun.objects.filter(rule=rule, pending_action=row).get()
        self.assertEqual(cont.outcome, 'ok')
        self.assertEqual(cont.run_key, run.run_key)
        # Later ticks do nothing more.
        self.tick(MON_1000 + timedelta(hours=1))
        self.assertEqual(len(mail.outbox), 1)

    def test_vendor_reply_cancels_the_notification(self):
        rule = self.escalation_rule()
        t = self.ticket()
        self.escalate(t)
        with at(datetime(2026, 12, 7, 9, 30, tzinfo=NY)):
            TicketComment.objects.create(ticket=t, body='Replacement ships today', author_email='jane@vendor.example')
        self.tick(MON_1000 + timedelta(minutes=3))
        self.assertEqual(len(mail.outbox), 0)
        row = WorkflowPendingAction.objects.get(rule=rule, ticket=t)
        self.assertEqual(row.state, 'cancelled')
        self.assertIn('the vendor replied', row.last_error)
        self.assertTrue(WorkflowRuleRun.objects.filter(rule=rule, outcome='cancelled', pending_action=row).exists())

    def test_customer_reply_does_not_count_as_vendor_reply(self):
        self.escalation_rule()
        t = self.ticket()
        self.escalate(t)
        with at(datetime(2026, 12, 7, 9, 30, tzinfo=NY)):
            TicketComment.objects.create(ticket=t, body='Any news?', author_email='boss@acme.example')
            # An internal note from anyone never counts as a reply.
            TicketComment.objects.create(ticket=t, body='vendor said soon', author_email='x@vendor.example',
                                         is_internal=True)
        self.tick(MON_1000 + timedelta(minutes=3))
        self.assertEqual(len(mail.outbox), 1)

    def test_only_if_condition_rechecked_at_run_time(self):
        rule = WorkflowRule.objects.create(
            name='Unanswered', trigger='ticket_updated', conditions={'waiting_on_vendor': True},
            fire_once_per_ticket=True, is_active=True,
            actions=[{'type': 'delay', 'duration': '1 hour', 'only_if': {'awaiting_reply_from': 'vendor'}},
                     {'type': 'add_tag', 'tag': 'chase'}])
        t = self.ticket()
        self.escalate(t)
        with at(FRI_1600 + timedelta(minutes=20)):
            TicketComment.objects.create(ticket=t, body='On it', author_email='support@vendor.example')
        self.tick(FRI_1600 + timedelta(hours=1, minutes=1))
        t.refresh_from_db()
        self.assertNotIn('chase', t.tags)
        self.assertEqual(WorkflowPendingAction.objects.get(rule=rule).state, 'cancelled')

    def test_closed_ticket_or_switched_off_rule_cancels(self):
        rule = self.escalation_rule()
        t = self.ticket()
        self.escalate(t)
        WorkflowRule.objects.filter(pk=rule.pk).update(is_active=False)
        self.tick(MON_1000 + timedelta(minutes=3))
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn('switched off', WorkflowPendingAction.objects.get(rule=rule).last_error)


class RestartAndConcurrencyTests(_Base):
    """A dead runner's step is taken over once its lease expires, without
    losing or repeating a step; concurrent ticks never duplicate a charge or
    a message."""

    def _due_row(self, after=None):
        rule = self.escalation_rule(after=after, charge_auto_limit='100.00')
        t = self.ticket()
        self.escalate(t)
        return rule, t, WorkflowPendingAction.objects.get(rule=rule, ticket=t)

    def test_live_lease_blocks_and_expired_lease_is_taken_over(self):
        _rule, _t, row = self._due_row()
        later = MON_1000 + timedelta(minutes=3)
        WorkflowPendingAction.objects.filter(pk=row.pk).update(
            state='running', lease_owner='dead-runner', lease_until=later.astimezone(UTC)
            + timedelta(minutes=2))
        self.tick(later)
        self.assertEqual(len(mail.outbox), 0)  # the lease is still held
        self.tick(later + timedelta(minutes=5))  # lease expired: taken over
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(WorkflowPendingAction.objects.get(pk=row.pk).state, 'done')
        self.tick(later + timedelta(minutes=30))
        self.assertEqual(len(mail.outbox), 1)

    def test_steps_finished_before_the_crash_are_not_repeated(self):
        __rule, t, row = self._due_row(after=[{'type': 'add_tag', 'tag': 'chased'}])
        # The dead runner had sent the e-mail (progress 1) when it stopped.
        later = MON_1000 + timedelta(minutes=10)
        WorkflowPendingAction.objects.filter(pk=row.pk).update(
            state='running', lease_owner='dead', progress=1,
            lease_until=(later - timedelta(minutes=1)).astimezone(UTC))
        self.tick(later)
        self.assertEqual(len(mail.outbox), 0)
        t.refresh_from_db()
        self.assertIn('chased', t.tags)
        self.assertEqual(WorkflowPendingAction.objects.get(pk=row.pk).state, 'done')

    def test_a_claimed_step_is_not_run_by_a_second_worker(self):
        _rule, _t, row = self._due_row(after=[{'type': 'create_charge', 'amount': '50.00',
                                             'description': 'After-hours escalation'}])
        later = MON_1000 + timedelta(minutes=3)
        with at(later):
            token = workflow_pending._claim(row.pk, later.astimezone(UTC))
            self.assertTrue(token)
            # Second worker: same row, same moment.
            self.assertEqual(workflow_pending.process_one(row.pk), '')
            self.assertEqual(workflow_pending.tick()['done'], 0)
            row.refresh_from_db()
            self.assertEqual(workflow_pending._continue(row, token), 'done')
            self.assertEqual(workflow_pending.process_one(row.pk), '')
            delivery_outbox.tick()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Charge.objects.filter(organization=self.org, description='After-hours escalation').count(), 1)

    def test_lost_lease_commits_nothing(self):
        __rule, t, row = self._due_row(after=[{'type': 'add_tag', 'tag': 'late'}])
        later = MON_1000 + timedelta(minutes=3)
        WorkflowPendingAction.objects.filter(pk=row.pk).update(progress=1)  # e-mail already sent
        with at(later):
            token = workflow_pending._claim(row.pk, later.astimezone(UTC))
            # Another worker took the row over in the meantime.
            WorkflowPendingAction.objects.filter(pk=row.pk).update(lease_owner='other')
            row.refresh_from_db()
            self.assertEqual(workflow_pending._continue(row, token), '')
        t.refresh_from_db()
        self.assertNotIn('late', t.tags)  # the step rolled back with its progress mark
        row.refresh_from_db()
        self.assertEqual((row.progress, row.lease_owner, row.state), (1, 'other', 'running'))

    def test_storing_the_same_wait_twice_keeps_one_row(self):
        rule, t, row = self._due_row()
        from psa.workflow_engine import RunContext
        ctx = RunContext(rule, 'ticket_updated', 'then', run_key=row.run_key)
        stored = workflow_pending._store(t, ctx, kind='delay', step_index=row.step_index, resume_index=2,
                                         step={}, actions=[], due_at=row.due_at)
        self.assertEqual(stored.pk, row.pk)
        self.assertEqual(WorkflowPendingAction.objects.filter(run_key=row.run_key).count(), 1)


@override_settings(PSA_WORKFLOW_RETRY_ATTEMPTS=3)
class RetryTests(_Base):
    def rule(self):
        return WorkflowRule.objects.create(
            name='Tell lead', trigger='ticket_updated', conditions={'waiting_on_vendor': True},
            fire_once_per_ticket=True, is_active=True,
            actions=[{'type': 'notify_user', 'username': 'wft-lead'}, {'type': 'add_tag', 'tag': 'told'}])

    def test_transient_failures_are_retried_with_backoff_and_bounded(self):
        rule = self.rule()
        t = self.ticket()
        # enqueue() answers None when the message could not be stored (91.11).
        with mock.patch('core.delivery_outbox.enqueue', return_value=None):
            self.escalate(t)
            row = WorkflowPendingAction.objects.get(rule=rule)
            self.assertEqual((row.kind, row.state, row.attempts, row.max_attempts), ('retry', 'pending', 1, 3))
            self.assertEqual(row.due_at, (FRI_1600 + timedelta(minutes=1)).astimezone(UTC))
            first = WorkflowRuleRun.objects.get(rule=rule, pending_action__isnull=True)
            self.assertEqual(first.outcome, 'retrying')
            self.assertEqual(first.actions[0]['result'], 'retry')
            self.tick(FRI_1600 + timedelta(seconds=30))  # not due yet
            self.assertEqual(WorkflowPendingAction.objects.get(pk=row.pk).attempts, 1)
            self.tick(FRI_1600 + timedelta(minutes=2))
            row.refresh_from_db()
            self.assertEqual((row.state, row.attempts), ('pending', 2))
            self.assertEqual(row.due_at, (FRI_1600 + timedelta(minutes=7)).astimezone(UTC))
            self.tick(FRI_1600 + timedelta(minutes=8))
            row.refresh_from_db()
            self.assertEqual((row.state, row.attempts), ('failed', 3))
            self.assertIn('Gave up after 3 attempts', row.last_error)
            self.tick(FRI_1600 + timedelta(days=1))
        row.refresh_from_db()
        self.assertEqual(row.attempts, 3)
        attempts = list(WorkflowRuleRun.objects.filter(rule=rule, pending_action=row)
                        .order_by('attempt').values_list('attempt', 'outcome'))
        self.assertEqual(attempts, [(2, 'retrying'), (3, 'error')])
        self.assertEqual(len(row.attempt_log), 3)
        t.refresh_from_db()
        self.assertNotIn('told', t.tags)
        self.assertEqual(len(mail.outbox), 0)

    def test_success_on_retry_runs_the_rest_once(self):
        rule = self.rule()
        t = self.ticket()
        with mock.patch('core.delivery_outbox.enqueue', return_value=None):
            self.escalate(t)
        self.tick(FRI_1600 + timedelta(minutes=2))
        self.tick(FRI_1600 + timedelta(minutes=30))
        self.assertEqual(len(mail.outbox), 1)
        t.refresh_from_db()
        self.assertEqual(t.tags.count('told'), 1)
        self.assertEqual(WorkflowPendingAction.objects.get(rule=rule).state, 'done')

    def test_definite_errors_are_not_retried(self):
        rule = WorkflowRule.objects.create(
            name='Bad', trigger='ticket_updated', conditions={'waiting_on_vendor': True}, is_active=True,
            fire_once_per_ticket=True, actions=[{'type': 'set_vendor_follow_up', 'in': 'soonish'}])
        self.escalate(self.ticket())
        self.assertFalse(WorkflowPendingAction.objects.filter(rule=rule).exists())
        self.assertEqual(WorkflowRuleRun.objects.get(rule=rule).outcome, 'error')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OverrideIsolationTests(_Base):
    def setUp(self):
        super().setUp()
        _enable_psa_global()
        self.other = Organization.objects.create(name='Beta', slug='wft-beta')
        role = RoleTemplate.objects.create(name='WF mgr wft', psa_manage_workflow_rules=True, tickets_view=True)
        self.tech_a = User.objects.create_user('wft-a', 'a@msp.example', 'pw')
        _make_msp_tech(self.tech_a)
        p = self.tech_a.profile
        p.global_role_template = role
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.org])

    def test_switch_off_for_one_customer_only(self):
        WorkflowRule.objects.create(name='Tag all', trigger='ticket_updated', conditions={}, is_active=True,
                                    actions=[{'type': 'add_tag', 'tag': 'seen'}])
        rule = WorkflowRule.objects.get(name='Tag all')
        WorkflowRuleOverride.objects.create(rule=rule, organization=self.org, is_disabled=True)
        mine, theirs = self.ticket(), self.ticket(org=self.other)
        for t in (mine, theirs):
            t.subject += '!'
            t.save()
            t.refresh_from_db()
        self.assertNotIn('seen', mine.tags)
        self.assertIn('seen', theirs.tags)

    def test_timer_override_applies_to_that_customer_only(self):
        rule = WorkflowRule.objects.create(name='Idle', trigger='no_response', is_active=True,
                                           timer_config={'after': '4 hours', 'party': 'any'},
                                           actions=[{'type': 'add_tag', 'tag': 'idle'}])
        WorkflowRuleOverride.objects.create(rule=rule, organization=self.org, timer_config={'after': '1 hour'})
        start = datetime(2026, 12, 8, 10, 0, tzinfo=NY)
        with at(start):
            mine, theirs = self.ticket(), self.ticket(org=self.other)
        with at(start + timedelta(hours=2)):
            workflow_timers.tick()
        mine.refresh_from_db()
        theirs.refresh_from_db()
        self.assertIn('idle', mine.tags)
        self.assertNotIn('idle', theirs.tags)

    def test_pending_step_of_switched_off_customer_is_cancelled_not_the_others(self):
        rule = self.escalation_rule()
        mine, theirs = self.ticket(), self.ticket(org=self.other)
        self.escalate(mine)
        self.escalate(theirs)
        WorkflowRuleOverride.objects.create(rule=rule, organization=self.org, is_disabled=True)
        self.tick(MON_1000 + timedelta(minutes=3))
        self.assertEqual(WorkflowPendingAction.objects.get(ticket=mine).state, 'cancelled')
        self.assertEqual(WorkflowPendingAction.objects.get(ticket=theirs).state, 'done')
        self.assertEqual(len(mail.outbox), 1)

    def test_restricted_tech_cannot_name_another_customers_tech_in_notify_step(self):
        from psa.workflow_access import reference_problems
        other_tech = User.objects.create_user('wft-b', 'b@msp.example', 'pw')
        _make_msp_tech(other_tech)
        p = other_tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.other])
        step = [{'type': 'notify_user', 'username': 'wft-b'}]
        self.assertTrue(reference_problems(self.tech_a, self.org, step))
        self.assertEqual(reference_problems(self.tech_a, self.org, [{'type': 'notify_user', 'username': '@assignee'}]), [])

    def test_restricted_tech_can_set_own_customer_but_not_another(self):
        rule = WorkflowRule.objects.create(name='MSP wide', trigger='ticket_updated', is_active=True,
                                           actions=[{'type': 'add_tag', 'tag': 'x'}])
        c = _login(self.tech_a)
        url = f'/psa/rules/{rule.pk}/overrides/'
        self.assertEqual(c.get(url).status_code, 200)
        resp = c.post(url, {'organization': self.other.pk, 'is_disabled': 'on'})
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(WorkflowRuleOverride.objects.filter(organization=self.other).exists())
        resp = c.post(url, {'organization': self.org.pk, 'is_disabled': 'on', 'note': 'they asked'})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(WorkflowRuleOverride.objects.get(rule=rule, organization=self.org).is_disabled)
        self.assertTrue(AuditLog.objects.filter(object_type='psa.WorkflowRuleOverride', object_id=rule.pk).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RuleVersionTests(_Base):
    def setUp(self):
        super().setUp()
        _enable_psa_global()
        self.admin = User.objects.create_superuser('wft-admin', 'adm@msp.example', 'pw')

    def test_create_and_edit_record_versions_and_runs_point_at_them(self):
        c = _login(self.admin)
        data = {'name': 'Tagger', 'trigger': 'ticket_updated', 'is_active': 'on', 'organization': '',
                'conditions': '{}', 'actions': json.dumps([{'type': 'add_tag', 'tag': 'a'}]), 'else_actions': '[]'}
        self.assertEqual(c.post('/psa/rules/new/', data).status_code, 302)
        rule = WorkflowRule.objects.get(name='Tagger')
        self.assertEqual(list(rule.versions.values_list('number', flat=True)), [1])
        data['actions'] = json.dumps([{'type': 'add_tag', 'tag': 'b'}])
        self.assertEqual(c.post(f'/psa/rules/{rule.pk}/edit/', data).status_code, 302)
        v2 = rule.versions.get(number=2)
        self.assertEqual(v2.created_by, self.admin)
        self.assertEqual(v2.definition['actions'], [{'type': 'add_tag', 'tag': 'b'}])
        self.assertTrue(AuditLog.objects.filter(object_type='psa.WorkflowRule', object_id=rule.pk,
                                                description__contains='version 2').exists())
        # Saving unchanged adds nothing; firing (bookkeeping saves) adds nothing.
        c.post(f'/psa/rules/{rule.pk}/edit/', data)
        t = self.ticket()
        t.subject += '.'
        t.save()
        self.assertEqual(rule.versions.count(), 2)
        self.assertEqual(WorkflowRuleRun.objects.get(rule=rule).rule_version, v2)
        resp = c.get(f'/psa/rules/{rule.pk}/versions/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Version 2')
        self.assertEqual(c.get(f'/psa/rules/{rule.pk}/flow/').status_code, 200)

    def test_rule_saved_by_code_gets_a_version_too(self):
        rule = WorkflowRule.objects.create(name='Code', trigger='ticket_created', actions=[])
        self.assertEqual(WorkflowRuleVersion.objects.filter(rule=rule).count(), 1)
        rule.is_active = False
        rule.save()
        self.assertEqual(WorkflowRuleVersion.objects.filter(rule=rule).count(), 2)


class TimerTriggerTests(_Base):
    def test_no_response_fires_once_per_waiting_period_in_business_hours(self):
        rule = WorkflowRule.objects.create(
            name='Customer silent', trigger='no_response', is_active=True,
            timer_config={'after': '4 business hours', 'party': 'customer'},
            actions=[{'type': 'add_internal_note', 'body': 'chase the customer'}])
        t = self.ticket()
        with at(FRI_1600):
            TicketComment.objects.create(ticket=t, body='Can you reboot?', author=self.lead)
        notes = TicketComment.objects.filter(ticket=t, body='chase the customer')
        with at(datetime(2026, 12, 7, 11, 59, tzinfo=NY)):  # 3 working hours later
            workflow_timers.tick()
        self.assertEqual(notes.count(), 0)
        with at(datetime(2026, 12, 7, 12, 5, tzinfo=NY)):
            workflow_timers.tick()
            workflow_timers.tick()  # a second tick at the same moment fires nothing more
        self.assertEqual(notes.count(), 1)
        # The customer answers, the technician asks again: a new waiting period.
        with at(datetime(2026, 12, 7, 13, 0, tzinfo=NY)):
            TicketComment.objects.create(ticket=t, body='Done', author_email='boss@acme.example')
        with at(datetime(2026, 12, 7, 13, 30, tzinfo=NY)):
            TicketComment.objects.create(ticket=t, body='Still broken?', author=self.lead)
        with at(datetime(2026, 12, 8, 9, 31, tzinfo=NY)):
            workflow_timers.tick()
        self.assertEqual(notes.count(), 2)
        self.assertEqual(WorkflowTimerMark.objects.filter(rule=rule, ticket=t).count(), 2)

    def test_scheduled_rule_runs_once_per_period(self):
        rule = WorkflowRule.objects.create(name='Daily', trigger='scheduled', is_active=True,
                                           timer_config={'every': '1 day'}, conditions={'is_unassigned': True},
                                           actions=[{'type': 'add_internal_note', 'body': 'daily check'}])
        t = self.ticket()
        notes = TicketComment.objects.filter(ticket=t, body='daily check')
        day = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
        with at(day):
            workflow_timers.tick()
            workflow_timers.tick()
        self.assertEqual(notes.count(), 1)
        with at(day + timedelta(days=1)):
            workflow_timers.tick()
        self.assertEqual(notes.count(), 2)
        self.assertEqual(WorkflowRuleRun.objects.filter(rule=rule, actor_label='scheduler').count(), 2)

    def test_vendor_follow_up_fires_once_per_time(self):
        WorkflowRule.objects.create(name='Chase vendor', trigger='vendor_follow_up_due', is_active=True,
                                    actions=[{'type': 'add_internal_note', 'body': 'chase vendor'}])
        t = self.ticket()
        with at(FRI_1600):
            t.waiting_on_vendor = True
            t.vendor_follow_up_at = FRI_1600 + timedelta(hours=1)
            t.save()
        notes = TicketComment.objects.filter(ticket=t, body='chase vendor')
        with at(FRI_1600 + timedelta(minutes=30)):
            workflow_timers.tick()
        self.assertEqual(notes.count(), 0)
        with at(FRI_1600 + timedelta(hours=2)):
            workflow_timers.tick()
            workflow_timers.tick()
        self.assertEqual(notes.count(), 1)

    def test_config_errors(self):
        self.assertTrue(workflow_timers.config_errors('no_response', {'after': 'whenever'}))
        self.assertTrue(workflow_timers.config_errors('scheduled', {'every': '1 minute'}))
        self.assertTrue(workflow_timers.config_errors('scheduled', {'every': '2 business hours'}))
        self.assertEqual(workflow_timers.config_errors('no_response', {'after': '2 business hours',
                                                                       'party': 'vendor'}), [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ApprovalAndPendingViewTests(_Base):
    def setUp(self):
        super().setUp()
        _enable_psa_global()
        self.other = Organization.objects.create(name='Beta', slug='wft-beta2')
        self.admin = User.objects.create_superuser('wft-admin2', 'adm2@msp.example', 'pw')
        role = RoleTemplate.objects.create(name='WF mgr wft2', psa_manage_workflow_rules=True, tickets_view=True)
        self.outsider = User.objects.create_user('wft-out', 'out@msp.example', 'pw')
        _make_msp_tech(self.outsider)
        p = self.outsider.profile
        p.global_role_template = role
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.other])
        self.rule = WorkflowRule.objects.create(
            name='Gate', trigger='ticket_updated', conditions={'waiting_on_vendor': True}, is_active=True,
            fire_once_per_ticket=True,
            actions=[{'type': 'require_approval', 'reason': 'Reboot the core switch'},
                     {'type': 'add_tag', 'tag': 'approved-work'}])
        self.t = self.ticket()
        self.escalate(self.t)
        self.row = WorkflowPendingAction.objects.get(rule=self.rule)

    def test_steps_after_the_gate_wait_for_approval(self):
        self.assertEqual(self.row.state, 'awaiting_approval')
        workflow_pending.tick()
        self.t.refresh_from_db()
        self.assertNotIn('approved-work', self.t.tags)
        resp = _login(self.admin).post(f'/psa/rules/pending/{self.row.pk}/', {'action': 'approve'})
        self.assertEqual(resp.status_code, 302)
        self.t.refresh_from_db()
        self.assertIn('approved-work', self.t.tags)
        self.row.refresh_from_db()
        self.assertEqual((self.row.state, self.row.decided_by), ('done', self.admin))
        self.assertTrue(AuditLog.objects.filter(object_type='psa.WorkflowPendingAction',
                                                object_id=self.row.pk).exists())

    def test_reject_cancels_and_another_customers_tech_gets_404(self):
        resp = _login(self.outsider).post(f'/psa/rules/pending/{self.row.pk}/', {'action': 'approve'})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(WorkflowPendingAction.objects.get(pk=self.row.pk).state, 'awaiting_approval')
        _login(self.admin).post(f'/psa/rules/pending/{self.row.pk}/', {'action': 'reject', 'note': 'not now'})
        self.row.refresh_from_db()
        self.assertEqual(self.row.state, 'cancelled')
        workflow_pending.tick()
        self.t.refresh_from_db()
        self.assertNotIn('approved-work', self.t.tags)

    def test_cancel_and_resume_a_delay(self):
        rule = self.escalation_rule()
        t = self.ticket()
        self.escalate(t)
        row = WorkflowPendingAction.objects.get(rule=rule)
        c = _login(self.admin)
        c.post(f'/psa/rules/pending/{row.pk}/', {'action': 'cancel'})
        row.refresh_from_db()
        self.assertEqual(row.state, 'cancelled')
        self.tick(MON_1000 + timedelta(minutes=3))
        self.assertEqual(len(mail.outbox), 0)
        with at(MON_1000 + timedelta(minutes=5)):
            c.post(f'/psa/rules/pending/{row.pk}/', {'action': 'resume'})
        row.refresh_from_db()
        self.assertEqual(row.state, 'pending')
        self.tick(MON_1000 + timedelta(minutes=8))
        self.assertEqual(len(mail.outbox), 1)
        resp = c.get(f'/psa/rules/{rule.pk}/flow/')
        self.assertContains(resp, 'Waiting and scheduled steps')
        self.assertEqual(AuditLog.objects.filter(object_type='psa.WorkflowPendingAction', object_id=row.pk).count(), 2)

    def test_resuming_a_rejected_approval_never_skips_the_approval(self):
        _login(self.admin).post(f'/psa/rules/pending/{self.row.pk}/', {'action': 'reject'})
        _login(self.admin).post(f'/psa/rules/pending/{self.row.pk}/', {'action': 'resume'})
        self.row.refresh_from_db()
        self.assertEqual(self.row.state, 'awaiting_approval')
        workflow_pending.tick()
        self.t.refresh_from_db()
        self.assertNotIn('approved-work', self.t.tags)


class BuilderAndDryRunTests(_Base):
    def test_dry_run_explains_the_delay_and_runs_nothing(self):
        rule = self.escalation_rule()
        t = self.ticket(waiting_on_vendor=True)
        with at(FRI_1600):
            result = workflow_dry_run.dry_run(rule, t, 'ticket_updated')
        delay = next(s for s in result['steps'] if s['type'] == 'delay')
        self.assertEqual(delay['status'], 'would')
        self.assertIn('2 business hours', delay['message'])
        self.assertIn('Mon 2026-12-07 10:00', delay['message'])
        self.assertIn('the vendor replies first', delay['message'])
        self.assertFalse(WorkflowPendingAction.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_validation_of_timing_steps(self):
        errors = workflow_graph.validate('x', {}, [{'type': 'delay', 'duration': 'later'}], [])
        self.assertTrue(any('duration' in e for e in errors))
        self.assertEqual(workflow_graph.validate('x', {}, [{'type': 'delay', 'duration': '2 business hours'},
                                                           {'type': 'notify_user', 'username': '@assignee'}], []),
                         [])
        WorkflowRule.objects.create(name='Waits', trigger='ticket_updated', is_active=True,
                                    actions=[{'type': 'delay', 'duration': '1 hour'}])
        errors = workflow_graph.validate('Parent', {}, [{'type': 'fire_rule', 'name': 'Waits'}], [])
        self.assertTrue(any('wait steps are skipped' in e for e in errors))
        for t in ('delay', 'wait_until', 'require_approval', 'notify_user', 'set_vendor_follow_up'):
            self.assertIn(t, workflow_graph.ACTION_LABELS)
            self.assertIn(t, workflow_dry_run.PLANNERS)
