"""Roadmap 91.1 / 91.9 (firing limits across events) and 91.4 (workflow
charges above a rule's automatic limit wait for billing approval)."""
import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from psa import workflow_engine
from psa.models import (Charge, Queue, Ticket, TicketPriority, TicketStatus, TicketType, WorkflowCharge,
                        WorkflowRule, WorkflowRuleRun)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


def _ticket(org, subject='T'):
    return Ticket.objects.create(
        organization=org, subject=subject, queue=Queue.objects.first(),
        priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
        status=TicketStatus.objects.filter(slug='new').first())


def _touch(ticket):
    ticket.refresh_from_db()
    ticket.subject = ticket.subject + '.'
    ticket.save()


class FiringLimitTests(TestCase):
    def setUp(self):
        _setup_seed()
        self.org = Organization.objects.create(name='Lim', slug='wf-lim')
        self.t1 = _ticket(self.org, 'one')
        self.t2 = _ticket(self.org, 'two')

    def _rule(self, **kw):
        return WorkflowRule.objects.create(name='Tagger', trigger='ticket_updated', conditions={}, is_active=True,
                                           actions=[{'type': 'add_internal_note', 'body': 'seen'}], **kw)

    def test_per_ticket_limit_cuts_off_and_records(self):
        rule = self._rule(max_fires_per_ticket_per_hour=2)
        for _ in range(5):
            _touch(self.t1)
        rule.refresh_from_db()
        self.assertEqual(rule.fire_count, 2)
        self.assertIn('firing limit', rule.last_error)
        cut = WorkflowRuleRun.objects.filter(rule=rule, outcome='rate_limited')
        # One row for the storm, the rest counted on it.
        self.assertEqual(cut.count(), 1)
        self.assertEqual(cut.get().suppressed_count, 2)
        self.assertEqual(cut.get().ticket_id, self.t1.pk)
        # Another ticket is not affected by t1's per-ticket limit.
        _touch(self.t2)
        rule.refresh_from_db()
        self.assertEqual(rule.fire_count, 3)

    def test_per_rule_limit_across_tickets(self):
        rule = self._rule(max_fires_per_hour=3)
        for t in (self.t1, self.t2, self.t1, self.t2, self.t1):
            _touch(t)
        rule.refresh_from_db()
        self.assertEqual(rule.fire_count, 3)
        self.assertEqual(WorkflowRuleRun.objects.filter(rule=rule, outcome='ok').count(), 3)
        self.assertTrue(WorkflowRuleRun.objects.filter(rule=rule, outcome='rate_limited').exists())

    def test_cutoffs_do_not_count_against_the_limit(self):
        rule = self._rule(max_fires_per_ticket_per_hour=1)
        for _ in range(4):
            _touch(self.t1)
        self.assertEqual(WorkflowRuleRun.objects.filter(rule=rule).exclude(outcome='rate_limited').count(), 1)

    @override_settings(PSA_WORKFLOW_MAX_FIRES_PER_TICKET_PER_HOUR=1)
    def test_install_default_applies_when_rule_blank(self):
        rule = self._rule()
        _touch(self.t1)
        _touch(self.t1)
        rule.refresh_from_db()
        self.assertEqual(rule.fire_count, 1)
        self.assertEqual(workflow_engine.effective_limits(rule)[1], 1)

    def test_limits_are_bounded(self):
        rule = self._rule(max_fires_per_hour=99999)
        self.assertEqual(workflow_engine.effective_limits(rule)[0], workflow_engine.LIMIT_CEILING)


class HeldChargeEngineTests(TestCase):
    def setUp(self):
        _setup_seed()
        self.org = Organization.objects.create(name='Bill', slug='wf-bill')
        self.ticket = _ticket(self.org)

    def _rule(self, limit=None, amount='125.00'):
        return WorkflowRule.objects.create(
            name='Bill it', trigger='ticket_updated', conditions={}, is_active=True, charge_auto_limit=limit,
            actions=[{'type': 'create_charge', 'amount': amount, 'description': 'After-hours'},
                     {'type': 'add_tag', 'tag': 'after'}])

    def test_no_limit_holds_every_charge(self):
        rule = self._rule()
        _touch(self.ticket)
        self.assertFalse(Charge.objects.exists())
        key = WorkflowCharge.objects.get(rule=rule, ticket=self.ticket)
        self.assertEqual(key.status, WorkflowCharge.STATUS_PENDING)
        self.assertEqual(key.amount, Decimal('125.00'))
        self.assertIsNone(key.charge)
        rule.refresh_from_db()
        self.assertEqual(rule.last_error, '')  # held is not an error
        self.ticket.refresh_from_db()
        self.assertIn('after', self.ticket.tags)  # the rule carries on
        run = WorkflowRuleRun.objects.get(rule=rule)
        self.assertEqual(run.actions[0]['result'], 'held')

    def test_over_limit_is_held_not_created(self):
        self._rule(limit=Decimal('100.00'))
        _touch(self.ticket)
        self.assertFalse(Charge.objects.exists())
        self.assertEqual(WorkflowCharge.objects.get().status, 'pending')

    def test_within_limit_created(self):
        self._rule(limit=Decimal('125.00'))
        _touch(self.ticket)
        self.assertEqual(Charge.objects.get().amount, Decimal('125.00'))
        self.assertEqual(WorkflowCharge.objects.get().status, 'created')

    def test_held_charge_still_fires_once(self):
        rule = self._rule()
        _touch(self.ticket)
        _touch(self.ticket)
        self.assertEqual(WorkflowCharge.objects.filter(rule=rule).count(), 1)
        rule.refresh_from_db()
        self.assertIn('already charged', rule.last_error)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ChargeApprovalViewTests(TestCase):
    def setUp(self):
        _setup_seed()
        _enable_psa_global()
        self.a = Organization.objects.create(name='Cust A', slug='wfa-a')
        self.b = Organization.objects.create(name='Cust B', slug='wfa-b')
        self.rule = WorkflowRule.objects.create(name='Bill', trigger='ticket_updated', conditions={},
                                                is_active=True, actions=[])
        self.ta, self.tb = _ticket(self.a, 'a'), _ticket(self.b, 'b')
        self.held_a = WorkflowCharge.objects.create(rule=self.rule, ticket=self.ta, status='pending',
                                                    amount=Decimal('300.00'), currency='USD', description='A job')
        self.held_b = WorkflowCharge.objects.create(rule=self.rule, ticket=self.tb, status='pending',
                                                    amount=Decimal('90.00'), currency='USD', description='B job')
        billing = RoleTemplate.objects.create(name='Billing x', billing_manage_charges=True, tickets_view=True)
        plain = RoleTemplate.objects.create(name='Plain x', tickets_view=True)
        self.biller = self._staff('wfa-biller', billing, scope=[self.a])
        self.plain = self._staff('wfa-plain', plain)
        self.customer = User.objects.create_user('wfa-cust', 'c@a.example', 'pw')
        owner = RoleTemplate.objects.create(name='Cust owner x', billing_manage_charges=True, tickets_view=True)
        Membership.objects.create(user=self.customer, organization=self.a, role_template=owner, is_active=True)

    def _staff(self, name, role, scope=None):
        u = User.objects.create_user(name, f'{name}@msp.example', 'pw')
        _make_msp_tech(u)
        p = u.profile
        p.global_role_template = role
        if scope:
            p.client_scope = 'selected'
        p.save()
        if scope:
            p.scope_organizations.set(scope)
        return u

    def _decide(self, user, item, action='approve', note=''):
        return _login(user).post(f'/psa/rules/charge-approvals/{item.pk}/decide/', {'action': action, 'note': note})

    def test_biller_sees_only_their_customers(self):
        resp = _login(self.biller).get('/psa/rules/charge-approvals/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([c.pk for c in resp.context['pending']], [self.held_a.pk])

    def test_approve_creates_charge_once_and_audits(self):
        resp = self._decide(self.biller, self.held_a, note='ok by phone')
        self.assertEqual(resp.status_code, 302)
        self.held_a.refresh_from_db()
        self.assertEqual(self.held_a.status, 'approved')
        self.assertEqual(self.held_a.decided_by, self.biller)
        charge = Charge.objects.get()
        self.assertEqual((charge.amount, charge.client_org, charge.created_by), (Decimal('300.00'), self.a, self.biller))
        self.assertTrue(AuditLog.objects.filter(object_type='psa.WorkflowCharge', object_id=self.held_a.pk).exists())
        # A second decision does nothing.
        self._decide(self.biller, self.held_a)
        self._decide(self.biller, self.held_a, action='reject')
        self.assertEqual(Charge.objects.count(), 1)
        self.held_a.refresh_from_db()
        self.assertEqual(self.held_a.status, 'approved')

    def test_reject_creates_nothing(self):
        self._decide(self.biller, self.held_a, action='reject')
        self.held_a.refresh_from_db()
        self.assertEqual(self.held_a.status, 'rejected')
        self.assertFalse(Charge.objects.exists())

    def test_out_of_scope_customer_is_404(self):
        self.assertEqual(self._decide(self.biller, self.held_b).status_code, 404)
        self.held_b.refresh_from_db()
        self.assertEqual(self.held_b.status, 'pending')

    def test_staff_without_billing_permission_refused(self):
        self.assertEqual(self._decide(self.plain, self.held_a).status_code, 404)
        resp = _login(self.plain).get('/psa/rules/charge-approvals/')
        self.assertEqual(list(resp.context['pending']), [])
        self.assertFalse(Charge.objects.exists())

    def test_customer_user_404(self):
        self.assertEqual(_login(self.customer).get('/psa/rules/charge-approvals/').status_code, 404)
        self.assertEqual(self._decide(self.customer, self.held_a).status_code, 404)
        self.assertFalse(Charge.objects.exists())

    def test_get_on_decide_not_allowed(self):
        resp = _login(self.biller).get(f'/psa/rules/charge-approvals/{self.held_a.pk}/decide/')
        self.assertEqual(resp.status_code, 405)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RuleFormLimitTests(TestCase):
    def setUp(self):
        _setup_seed()
        _enable_psa_global()
        self.org = Organization.objects.create(name='Form', slug='wff-a')
        self.manager = User.objects.create_user('wff-mgr', 'm@msp.example', 'pw')
        _make_msp_tech(self.manager)
        self.manager.profile.global_role_template = RoleTemplate.objects.create(
            name='WF only', psa_manage_workflow_rules=True, tickets_view=True)
        self.manager.profile.save()
        self.billing_mgr = User.objects.create_user('wff-bill', 'b@msp.example', 'pw')
        _make_msp_tech(self.billing_mgr)
        self.billing_mgr.profile.global_role_template = RoleTemplate.objects.create(
            name='WF+billing', psa_manage_workflow_rules=True, billing_manage_charges=True, tickets_view=True)
        self.billing_mgr.profile.save()

    def _post(self, user, **over):
        data = {'name': 'Limited', 'trigger': 'ticket_updated', 'is_active': 'on', 'organization': self.org.pk,
                'conditions': '{}', 'actions': json.dumps([{'type': 'add_tag', 'tag': 'x'}]),
                'else_actions': '[]'}
        data.update(over)
        return _login(user).post('/psa/rules/new/', data)

    def test_limits_saved(self):
        self._post(self.manager, max_fires_per_hour='40', max_fires_per_ticket_per_hour='3')
        rule = WorkflowRule.objects.get(name='Limited')
        self.assertEqual((rule.max_fires_per_hour, rule.max_fires_per_ticket_per_hour), (40, 3))

    def test_limit_out_of_range_refused(self):
        resp = self._post(self.manager, max_fires_per_hour='0')
        self.assertEqual(resp.status_code, 400)
        resp = self._post(self.manager, max_fires_per_ticket_per_hour='100000')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(WorkflowRule.objects.filter(name='Limited').exists())

    def test_charge_limit_needs_billing_permission(self):
        resp = self._post(self.manager, charge_auto_limit='5000')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(WorkflowRule.objects.filter(name='Limited').exists())

    def test_charge_limit_set_by_billing_manager(self):
        self._post(self.billing_mgr, charge_auto_limit='250')
        self.assertEqual(WorkflowRule.objects.get(name='Limited').charge_auto_limit, Decimal('250.00'))

    def test_editing_without_billing_keeps_existing_limit(self):
        rule = WorkflowRule.objects.create(name='Limited', trigger='ticket_updated', organization=self.org,
                                           conditions={}, actions=[], is_active=True,
                                           charge_auto_limit=Decimal('75.00'))
        data = {'name': 'Limited', 'trigger': 'ticket_updated', 'is_active': 'on', 'organization': self.org.pk,
                'conditions': '{}', 'actions': json.dumps([{'type': 'add_tag', 'tag': 'x'}]),
                'else_actions': '[]'}
        _login(self.manager).post(f'/psa/rules/{rule.pk}/edit/', data)  # disabled field: not posted
        rule.refresh_from_db()
        self.assertEqual(rule.charge_auto_limit, Decimal('75.00'))
        data['charge_auto_limit'] = '9999'
        resp = _login(self.manager).post(f'/psa/rules/{rule.pk}/edit/', data)
        self.assertEqual(resp.status_code, 400)
        rule.refresh_from_db()
        self.assertEqual(rule.charge_auto_limit, Decimal('75.00'))
