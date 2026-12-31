from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import SimpleTestCase, TestCase, override_settings

from core.models import SystemSetting
from crypto_security import jobs, plans, remediation, snapshots
from crypto_security.engine.planning import SCENARIOS, Item, build
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CryptoSecuritySettings,
    Estimate,
    Finding,
    MigrationPlan,
    ScopeSwitch,
    VendorProduct,
)
from psa.models import (
    Project,
    Queue,
    Quote,
    Ticket,
    TicketPriority,
    TicketStatus,
    TicketType,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests

TODAY = date(2027, 1, 1)
EVERY = [key for key, _label in SCENARIOS]


def after(days):
    return TODAY + timedelta(days=days)


class ScenarioTests(SimpleTestCase):
    def test_no_scenario_or_budget_postpones_what_is_not_allowed(self):
        item = Item(1, 'a', 'high', urgent=True, cost=Decimal(900), hours=Decimal(0), wanted_on=after(900),
                    refresh_on=after(900))
        for key in EVERY:
            got = build([item], key, TODAY, budget=Decimal(100))
            self.assertEqual((got.dates[1], got.shortfall), (TODAY, Decimal(800)), key)

    def test_nothing_is_planned_after_its_policy_date(self):
        item = Item(1, 'a', 'low', deadline=after(200), wanted_on=after(900), refresh_on=after(900), vendor_on=after(900))
        for key in EVERY:
            self.assertLessEqual(build([item], key, TODAY).dates[1], after(200), key)

    def test_prerequisites_come_first_and_a_circle_ends(self):
        rows = [Item(1, 'a', 'high', needs=frozenset({2})), Item(2, 'b', 'low', needs=frozenset({1}))]
        got = build(rows, 'risk', TODAY)
        self.assertEqual(got.dates[1], got.dates[2])

    def test_unknown_is_not_zero(self):
        rows = [Item(1, 'a', 'high', cost=Decimal(10), hours=Decimal(2)), Item(2, 'b', 'high', cost=Decimal(5))]
        without = build(rows, 'risk', TODAY).totals
        self.assertEqual((without['known'], without['unpriced']), (0, 2))
        rated = build(rows, 'risk', TODAY, rate=Decimal(50)).totals
        self.assertEqual((rated['known'], rated['unpriced'], rated['no_hours']), (Decimal(110), 1, 1))

    def test_what_cannot_be_met_is_said(self):
        rows = [Item(1, 'late vendor', 'high', deadline=after(100), vendor='not_available', vendor_on=after(200)),
                Item(2, 'passed', 'medium', deadline=after(-5), vendor='available'),
                Item(3, 'fine', 'medium', vendor='available', needs=frozenset({99}))]
        got = build(rows, 'minimum', TODAY)
        self.assertEqual({item.title for item, _why in got.unmet}, {'late vendor', 'passed'})
        self.assertEqual({item.title for item, _why in got.blockers}, {'late vendor', 'fine'})
        self.assertEqual([item.title for item in got.remaining], ['fine'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PlanTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)
        Queue.objects.get_or_create(slug='desk', defaults={'name': 'Desk'})
        cls.new = TicketStatus.objects.get_or_create(slug='new', defaults={'name': 'New'})[0]
        cls.closed = TicketStatus.objects.get_or_create(slug='closed', defaults={'name': 'Closed', 'is_terminal': True})[0]
        for code in ('P1', 'P2', 'P3'):
            TicketPriority.objects.get_or_create(code=code, defaults={'name': code})
        TicketType.objects.get_or_create(slug='task', defaults={'name': 'Task'})

    def setUp(self):
        turn_on(self.org, remediation_enabled=True, costs_enabled=True)
        row = SystemSetting.get_settings()
        row.psa_enabled = row.projects_enabled = True
        row.save()
        self.org.psa_enabled = True
        self.org.save()
        self.approved(all_assets=True)
        self.client.force_login(self.root)
        for name in ('RSA-1024', '3DES'):
            store(self.org, [Fact('vpn', name, 'signature' if name[0] == 'R' else 'bulk_encryption', 'enabled', 'high',
                                  self.asset, 'Gate 1', vendor='Acme')], source='import')
        snapshots.assess(self.org)
        self.first, self.second = Finding.objects.order_by('number')

    def plan(self, **values):
        return MigrationPlan.objects.create(organization=self.org, name='Move', created_by=self.root, **values)

    def ready(self):
        Estimate.objects.create(finding=self.first, hours=Decimal(2), cost=Decimal(100))
        return plans.approve(self.plan(hourly_rate=Decimal(50)), self.root)

    def test_an_approved_plan_does_not_change_afterwards(self):
        plan = self.ready()
        Estimate.objects.update(cost=Decimal(9999))
        plan.refresh_from_db()
        self.assertEqual(plan.approved_plan['totals']['known'], '200.00')
        with self.assertRaises(ValidationError):
            plans.approve(plan, self.root)

    def test_vendor_answers_reach_the_plan(self):
        VendorProduct.objects.create(vendor='Acme', product='Gate', status='announced', source='x',
                                     verified_on=TODAY, available_on=after(4000))
        self.assertEqual({(i.vendor, i.vendor_on, i.urgent) for i in plans.items(self.plan())},
                         {('not_available', after(4000), True)})

    def test_project_and_quote_once_and_without_invented_prices(self):
        plan = self.ready()
        project, new = remediation.make_project(plan, self.root)
        self.assertEqual((new, project.tasks.filter(is_milestone=False).count()), (True, 2))
        quote, new = remediation.make_quote(plan, self.root)
        self.assertEqual((new, quote.status, quote.subtotal, quote.line_items.count()), (True, 'draft', Decimal(200), 1))
        self.assertIn(f'- {self.second}', quote.description)
        self.assertFalse(remediation.make_project(plan, self.root)[1] or remediation.make_quote(plan, self.root)[1])
        self.assertEqual((Project.objects.count(), Quote.objects.count()), (1, 1))

    def test_a_draft_makes_nothing(self):
        with self.assertRaises(ValidationError):
            remediation.make_project(self.plan(), self.root)

    def test_one_ticket_and_closing_it_only_asks_for_evidence(self):
        ticket, count = remediation.make_ticket(self.org, [self.first, self.second], self.root)
        self.assertEqual((count, ticket.visibility, ticket.client_can_view), (2, 'staff', False))
        with self.assertRaises(ValidationError):
            remediation.make_ticket(self.org, [self.first], self.root)
        snapshots.assess(self.org)
        self.assertEqual(set(Finding.objects.values_list('status', flat=True)), {'new'})
        Ticket.objects.update(status=self.closed)
        snapshots.assess(self.org)
        self.assertEqual(set(Finding.objects.values_list('status', flat=True)), {'pending_verification'})
        Finding.objects.filter(pk=self.first.pk).update(status='in_progress')
        snapshots.assess(self.org)                  # a person's decision is not overruled again
        self.assertEqual(Finding.objects.get(pk=self.first.pk).status, 'in_progress')
        self.assertEqual(remediation.make_ticket(self.org, [self.first], self.root)[1], 1)

    def test_the_rule_makes_one_ticket_per_run(self):
        CryptoSecuritySettings.objects.update(auto_ticket_level='high', scheduled_assessments_enabled=True)
        for _again in range(2):
            self.assertEqual(jobs.assess_due(), 1)
            ScopeSwitch.objects.update(attempted_at=None)
        self.assertEqual(Ticket.objects.count(), 1)

    def test_other_customers_and_missing_rights(self):
        ScopeSwitch.objects.update_or_create(organization=self.other, site_key=0, defaults={'enabled': True})
        with self.assertRaises(ValidationError):
            remediation.make_ticket(self.other, [self.first], self.root)
        with self.assertRaises(PermissionDenied):
            remediation.make_ticket(self.org, [self.first], self.plain)
        CryptoSecuritySettings.objects.update(remediation_enabled=False)
        with self.assertRaises(PermissionDenied):
            remediation.make_ticket(self.org, [self.first], self.root)

    def test_pages(self):
        org = self.org.pk
        made = self.client.post(self.url('plan_new', org), {'name': 'Move', 'scenario': 'risk', 'budget': '10'})
        plan = MigrationPlan.objects.get()
        self.assertRedirects(made, self.url('plan_detail', org, plan.pk))
        self.client.post(self.url('estimate', org, self.first.number), {'hours': '1', 'cost': '5', 'price_kind': 'estimated'})
        page = self.url('plan_detail', org, plan.pk)
        self.assertContains(self.client.get(page), 'Everything within a year')
        action = self.url('plan_action', org, plan.pk)
        self.client.post(action, {'action': 'approve'})
        self.assertEqual(MigrationPlan.objects.get().status, 'draft')
        self.client.post(action, {'action': 'approve', 'confirm_password': 'pw-root-1'})
        self.client.post(action, {'action': 'project'})
        self.assertContains(self.client.get(page), 'Open project')
        self.assertEqual(self.client.get(self.url('plan_edit', org, plan.pk)).status_code, 404)
        self.assertEqual(self.client.get(self.url('plan_detail', self.other.pk, plan.pk)).status_code, 404)

    def test_several_findings_are_shown_before_the_ticket(self):
        url, data = self.url('make_tickets', self.org.pk), {'finding': [self.first.number, self.second.number]}
        self.assertContains(self.client.post(url, data), 'Create one ticket')
        self.assertEqual(Ticket.objects.count(), 0)
        self.client.post(url, {**data, 'confirmed': '1'})
        self.assertEqual(Ticket.objects.count(), 1)
        page = self.client.get(self.url('finding_detail', self.org.pk, self.first.number))
        self.assertContains(page, Ticket.objects.get().ticket_number)

    def test_costs_stay_hidden_while_forecasting_is_off(self):
        plan = self.ready()
        CryptoSecuritySettings.objects.update(costs_enabled=False)
        page = self.client.get(self.url('plan_detail', self.org.pk, plan.pk))
        self.assertNotContains(page, 'Known price')
        self.assertNotContains(self.client.get(self.url('estimate', self.org.pk, self.first.number)), 'one-time costs')
