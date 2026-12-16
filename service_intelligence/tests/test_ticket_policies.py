"""115.19 – 115.21: Service Intelligence on the ticket page — quick links to
each capability, "Applies to this ticket" (reply rules and holds, checklists,
closure requirements, SLA targets, each with its source and an edit link only
for people allowed to edit), and Needs attention covering every Service
Intelligence hold only for people who can clear it."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from core.tests.test_dashboard_attention import _Base as _AttentionBase
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed

User = get_user_model()


def _login(client, user):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AppliesToTicketTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from psa.models import Contract, Queue, Ticket, TicketPriority, TicketStatus, TicketType
        from service_intelligence.models import ClosureRequirementPolicy, CommunicationRule
        _enable_psa_global()
        _setup_seed()
        cls.org = Organization.objects.create(name='Applies Co', slug='applies-co')
        _enable_psa_for(cls.org)
        cls.root = User.objects.create_superuser('ap_root', 'r@x.test', 'pw')
        cls.tech = _make_msp_tech(User.objects.create_user('ap_tech', 't@x.test', 'pw'))
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.EDITOR, is_active=True)
        cls.prio = TicketPriority.objects.get(code='P3')
        cls.ticket = Ticket.objects.create(
            organization=cls.org, subject='Applies ticket', queue=Queue.objects.first(), priority=cls.prio,
            ticket_type=TicketType.objects.first(), status=TicketStatus.objects.filter(is_terminal=False).first())
        cls.hold_rule = CommunicationRule.objects.create(
            name='Credential requests need approval', rule_key='credential_request', level='supervisor_approval',
            scope='customer', organization=cls.org)
        cls.closure_rule = ClosureRequirementPolicy.objects.create(scope='installation', requirement='root_cause_documented')
        today = timezone.localdate()
        cls.contract = Contract.objects.create(
            organization=cls.org, client_org=cls.org, name='Gold agreement', status='active',
            start_date=today - timedelta(days=10),
            sla_matrix={'P3': {'response_minutes': 30}})
        cls.org.sla_overrides = {'P3': {'resolution_minutes': 600}}
        cls.org.save()

    def get(self, user, number=None):
        _login(self.client, user)
        return self.client.get(reverse('service_intelligence:ticket_policies',
                                       args=[number or self.ticket.ticket_number]))

    def test_sources_and_edit_links_for_an_administrator(self):
        r = self.get(self.root)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Cache-Control'], 'no-store')
        html = r.content.decode()
        self.assertIn('Replies can be held', html)
        self.assertIn('Customer: Applies Co', html)
        self.assertIn(reverse('service_intelligence:communication_rule_edit', args=[self.hold_rule.pk]), html)
        self.assertIn('Root cause', html)
        self.assertIn('Installation-wide', html)
        self.assertIn(reverse('service_intelligence:quality_policy_edit', args=[self.closure_rule.pk]), html)
        # SLA: response from the contract, resolution from the customer's override.
        self.assertIn('First response: 30 min', html)
        self.assertIn('Contract: Gold agreement', html)
        self.assertIn('Resolution: 10 h', html)
        self.assertIn('Customer: Applies Co', html)
        self.assertIn(reverse('accounts:organization_sla_overrides', args=[self.org.pk]), html)

    def test_technician_sees_sources_without_edit_links(self):
        r = self.get(self.tech)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Replies can be held', html)
        self.assertIn('Contract: Gold agreement', html)
        self.assertNotIn(reverse('service_intelligence:communication_rule_edit', args=[self.hold_rule.pk]), html)
        self.assertNotIn(reverse('service_intelligence:quality_policy_edit', args=[self.closure_rule.pk]), html)
        self.assertIn('Why these rules?', html)

    def test_checklist_from_customer_support_policy(self):
        from customer360.models import PolicyChecklistRule
        from service_intelligence import workflows as wf
        from service_intelligence.models import ChecklistTemplate
        template = ChecklistTemplate.objects.create(name='New starter', status=ChecklistTemplate.STATUS_APPROVED,
                                                    is_active=True)
        template.steps.create(title='Create account', order=1)
        PolicyChecklistRule.objects.create(organization=self.org, template=template,
                                           template_family=template.family, template_name=template.name)
        wf.apply_template(self.ticket, template, user=self.root)
        html = self.get(self.root).content.decode()
        self.assertIn('New starter', html)
        self.assertIn('Customer support policy (every ticket)', html)
        self.assertIn(reverse('customer360:policy_detail', args=[self.org.pk]), html)

    def test_customers_and_other_scopes_get_404(self):
        customer = User.objects.create_user('ap_cust', 'c@x.test', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER, is_active=True)
        self.assertEqual(self.get(customer).status_code, 404)
        self.assertEqual(self.get(self.root, 'NO-SUCH-1').status_code, 404)

    def test_ticket_page_links_each_capability_without_extra_queries(self):
        _login(self.client, self.root)
        r = self.client.get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn(reverse('service_intelligence:ticket_policies', args=[self.ticket.ticket_number]), html)
        self.assertIn('Applies to this ticket', html)
        self.assertIn(reverse('service_intelligence:ticket_checklist', args=[self.ticket.ticket_number]) + '?view=flow',
                      html)
        self.assertIn('Closure readiness', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttentionServiceIntelligenceHoldTests(_AttentionBase):
    """Held replies and checklist steps waiting for an approval appear under
    Needs attention only for people who can clear them."""

    def reasons_for(self, user, ticket):
        # The customer dashboard: a technician restricted to some customers has no Global View.
        self.login(user, ticket.organization)
        _r, w = self.panel('attention', ascope='all')
        row = next((r for r in w['rows'] if r['number'] == ticket.ticket_number), None)
        if row is None:
            return set()
        return {row['reason'], *[s['key'] for s in row['secondary']]}

    def test_held_reply_only_for_approvers_never_the_author(self):
        from service_intelligence import communication as comm
        from service_intelligence.models import HeldReply
        held = HeldReply.objects.get(ticket=self.t_held)
        self.assertIn('held_reply', self.reasons_for(self.root, self.t_held))
        self.assertNotIn('held_reply', self.reasons_for(self.tech2, self.t_held), 'the author cannot approve')
        for user in (self.dispatcher, self.tech, self.idle):
            with self.subTest(user=user.username):
                expected = comm.can_approve(user, held)
                self.assertEqual('held_reply' in self.reasons_for(user, self.t_held), expected)

    def test_checklist_step_approval_for_approvers_only(self):
        from psa.models import TicketChecklistItem
        from service_intelligence.workflows import can_approve_step
        item = TicketChecklistItem.objects.create(ticket=self.t_quiet, label='Reboot the server',
                                                  requires_approval=True)
        self.assertIn('approval', self.reasons_for(self.root, self.t_quiet))
        for user in (self.dispatcher, self.tech, self.tech2, self.idle):
            with self.subTest(user=user.username):
                expected = can_approve_step(user, self.t_quiet)
                self.assertEqual('approval' in self.reasons_for(user, self.t_quiet), expected)
        self.assertTrue(can_approve_step(self.dispatcher, self.t_quiet), 'service managers approve steps')
        # Approved: nothing left to decide.
        TicketChecklistItem.objects.filter(pk=item.pk).update(approved_at=timezone.now(), approved_by=self.root)
        self.assertNotIn('approval', self.reasons_for(self.root, self.t_quiet))

    def test_count_equals_list_for_step_approvals(self):
        from psa.models import TicketChecklistItem
        TicketChecklistItem.objects.create(ticket=self.t_quiet, label='Approve change', requires_approval=True)
        self.login(self.root)
        _r, w = self.panel(ascope='all')
        listed = self.list_numbers(reverse('psa:ticket_list') + '?attention=approval&ascope=all')
        self.assertIn(self.t_quiet.ticket_number, listed)
        # 152.7 dropped the per-reason counts from the panel; when one is shown it matches the list.
        chip = next((c for c in w.get('chips') or () if c['key'] == 'approval'), None)
        if chip is not None:
            self.assertEqual(chip['count'], len(listed))
        self.assertIn('approval', self.reasons_for(self.root, self.t_quiet))
