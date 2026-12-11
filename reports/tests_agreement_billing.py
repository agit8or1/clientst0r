"""Phase 36.3 / 36.4 / 36.6: agreement usage patterns and alerts, agreement
profitability, and the revenue leakage expansion."""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

from dateutil.relativedelta import relativedelta
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate, UserProfile, UserType
from core.models import Organization
from psa.models import (Contract, Invoice, InvoiceLineItem, Queue, Ticket, TicketPriority, TicketStatus,
                        TicketTimeEntry, TicketType)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed, _use_prepaid_hours


def _staff(username, role=None, superuser=False):
    user = User.objects.create_user(username, f'{username}@msp.test', 'pw-36-test',
                                    is_superuser=superuser, is_staff=superuser)
    try:
        profile = user.profile
    except UserProfile.DoesNotExist:
        profile = UserProfile.objects.create(user=user)
    profile.user_type = UserType.STAFF
    profile.global_role_template = role
    profile.save()
    return user


def _scope(user, *orgs):
    user.profile.client_scope = 'selected'
    user.profile.save()
    user.profile.scope_organizations.set(orgs)
    return user


def _login(user, org=None):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.id
    s.save()
    return c


def _ticket(org):
    return Ticket.objects.create(
        organization=org, subject=f'{org.name} work', queue=Queue.objects.first(),
        status=TicketStatus.objects.filter(slug='new').first(), priority=TicketPriority.objects.first(),
        ticket_type=TicketType.objects.first())


def _days_ago_in(month, day=15):
    return (timezone.localdate() - date(month.year, month.month, day)).days


# ---------------------------------------------------------------------------
# 36.3 — recurring over- / under-servicing
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AgreementUsagePatternTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        from reports.agreement_usage import complete_months
        cls.today = timezone.localdate()
        cls.window = complete_months(cls.today, 3)
        cls.start = cls.window[0] - relativedelta(months=1)
        cls.approver = _staff('au_approver', superuser=True)
        cls.low_org = Organization.objects.create(name='Low Use Co', slug='au-low')
        cls.high_org = Organization.objects.create(name='High Use Co', slug='au-high')
        cls.mixed_org = Organization.objects.create(name='Mixed Use Co', slug='au-mixed')
        cls.low = cls._retainer(cls.low_org, 'Low retainer')
        cls.high = cls._retainer(cls.high_org, 'High retainer')
        cls.mixed = cls._retainer(cls.mixed_org, 'Mixed retainer')
        for m in cls.window:
            _use_prepaid_hours(cls.low, 120, user=cls.approver, days_ago=_days_ago_in(m))      # 2h = 20%
            _use_prepaid_hours(cls.high, 14 * 60, user=cls.approver, days_ago=_days_ago_in(m))  # 140%
        for m, h in zip(cls.window, (2, 6, 2)):
            _use_prepaid_hours(cls.mixed, h * 60, user=cls.approver, days_ago=_days_ago_in(m))

    @classmethod
    def _retainer(cls, org, name):
        return Contract.objects.create(
            organization=org, client_org=org, name=name, contract_type='retainer', status='active',
            start_date=cls.start, total_hours=Decimal('10'), billing_frequency='monthly',
            hourly_rate=Decimal('100'))

    def setUp(self):
        cache.clear()

    def test_monthly_included_hours(self):
        from reports.agreement_usage import monthly_included_hours
        self.assertEqual(monthly_included_hours(self.low), Decimal('10'))
        q = Contract(contract_type='retainer', billing_frequency='quarterly', total_hours=Decimal('30'),
                     start_date=self.start)
        self.assertEqual(monthly_included_hours(q), Decimal('10'))
        block = Contract(contract_type='block_hours', total_hours=Decimal('120'),
                         start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        self.assertEqual(monthly_included_hours(block), Decimal('10'))
        self.assertIsNone(monthly_included_hours(Contract(contract_type='block_hours', total_hours=Decimal('50'),
                                                          start_date=date(2026, 1, 1))))
        self.assertIsNone(monthly_included_hours(Contract(contract_type='managed_services',
                                                          total_hours=Decimal('0'), start_date=date(2026, 1, 1))))

    def test_classify_needs_every_month(self):
        from reports.agreement_usage import OVER, UNDER, classify
        self.assertEqual(classify([Decimal('10'), Decimal('29.9'), Decimal('0')]), UNDER)
        self.assertIsNone(classify([Decimal('10'), Decimal('30'), Decimal('0')]))
        self.assertEqual(classify([Decimal('131'), Decimal('200'), Decimal('130.1')]), OVER)
        self.assertIsNone(classify([Decimal('131'), Decimal('130'), Decimal('150')]))
        self.assertIsNone(classify([]))

    def test_patterns_from_ledger_months(self):
        from reports.agreement_usage import OVER, UNDER, usage_patterns
        got = {p.contract.pk: p for p in usage_patterns([self.low, self.high, self.mixed], as_of=self.today)}
        self.assertEqual(got[self.low.pk].kind, UNDER)
        self.assertEqual([m.pct for m in got[self.low.pk].months], [Decimal('20.0')] * 3)
        self.assertEqual(got[self.high.pk].kind, OVER)
        self.assertEqual([m.used_hours for m in got[self.high.pk].months], [Decimal('14')] * 3)
        self.assertIsNone(got[self.mixed.pk].kind)
        self.assertEqual(got[self.low.pk].month, self.window[-1])

    def test_agreement_that_did_not_run_the_whole_window_is_skipped(self):
        from reports.agreement_usage import usage_patterns
        late = Contract.objects.create(
            organization=self.low_org, client_org=self.low_org, name='Late start', contract_type='retainer',
            status='active', start_date=self.window[1], total_hours=Decimal('10'), billing_frequency='monthly')
        self.assertEqual(usage_patterns([late], as_of=self.today), [])

    def test_alert_goes_to_account_manager_once(self):
        from customer360.models import CustomerProfile
        from reports.agreement_usage import raise_alerts, unread_count
        from reports.models import AgreementUsageAlert, AgreementUsageNotice
        # The account manager sees the report through an explicit global
        # role limited to their customer (117.3: staff without a grant see
        # no customer).
        from accounts.testing import technician_role
        am = _scope(_staff('au_account_manager', technician_role()), self.low_org)
        CustomerProfile.objects.create(organization=self.low_org, account_manager=am)
        first = raise_alerts(self.today)
        self.assertEqual(first['created'], 2)   # low (under) + high (over); mixed has no pattern
        alert = AgreementUsageAlert.objects.get(contract=self.low)
        self.assertEqual(alert.pattern, 'under_serviced')
        self.assertEqual(alert.month, self.window[-1])
        self.assertEqual(alert.details[0]['pct'], '20.0')
        self.assertEqual(list(alert.notices.values_list('user__username', flat=True)), ['au_account_manager'])
        # Idempotent: a second (and third) run in the same month changes nothing.
        again = raise_alerts(self.today)
        raise_alerts(self.today + timedelta(days=1) if self.today.day < 28 else self.today)
        self.assertEqual(again['created'], 0)
        self.assertEqual(AgreementUsageAlert.objects.count(), 2)
        self.assertEqual(AgreementUsageNotice.objects.filter(alert=alert).count(), 1)
        self.assertEqual(unread_count(am), 1)

    def test_next_month_raises_a_new_alert(self):
        from reports.agreement_usage import raise_alerts
        from reports.models import AgreementUsageAlert
        raise_alerts(self.today)
        # A month later the window moves on; the current month has no usage,
        # so the under-serviced agreement is still under (a new alert), the
        # over-serviced one no longer qualifies.
        raise_alerts(self.today + relativedelta(months=1))
        months = sorted(AgreementUsageAlert.objects.filter(contract=self.low).values_list('month', flat=True))
        self.assertEqual(months, [self.window[-1], self.window[-1] + relativedelta(months=1)])
        self.assertEqual(AgreementUsageAlert.objects.filter(contract=self.high).count(), 1)

    def test_without_account_manager_only_permission_holders_are_told(self):
        from reports.agreement_usage import recipients
        boss = User.objects.create_superuser('au_boss', 'boss@msp.test', 'pw-36-test')
        fin_role = RoleTemplate.objects.create(name='AU Finance', reports_view_financial=True,
                                               view_profitability=True)
        l1_role = RoleTemplate.objects.create(name='AU L1', reports_view_financial=False)
        fin = _staff('au_finance', fin_role)
        fin_other = _scope(_staff('au_finance_scoped', fin_role), self.high_org)
        l1 = _staff('au_l1', l1_role)
        legacy = _staff('au_legacy')      # staff without a global role: not broadcast to
        customer = User.objects.create_user('au_customer', 'c@low.test', 'pw-36-test')
        Membership.objects.create(user=customer, organization=self.low_org, role=Role.OWNER, is_active=True)
        names = {u.username for u in recipients(self.low)}
        self.assertIn(boss.username, names)
        self.assertIn(fin.username, names)
        for u in (fin_other, l1, legacy, customer):
            self.assertNotIn(u.username, names)

    def test_account_manager_out_of_scope_falls_back(self):
        from customer360.models import CustomerProfile
        from reports.agreement_usage import recipients
        am = _scope(_staff('au_am_elsewhere'), self.high_org)
        CustomerProfile.objects.create(organization=self.low_org, account_manager=am)
        self.assertNotIn(am, recipients(self.low))
        self.assertIn(self.approver, recipients(self.low))

    def test_reconciliation_page_shows_pattern_and_clears_bell(self):
        from customer360.models import CustomerProfile
        from reports.agreement_usage import raise_alerts, unread_count
        CustomerProfile.objects.create(organization=self.high_org, account_manager=self.approver)
        raise_alerts(self.today)
        # Account manager of High Use Co; Low Use Co has none, so the
        # superuser is told about it as well.
        self.assertEqual(unread_count(self.approver), 2)
        r = _login(self.approver).get(reverse('reports:agreement_reconciliation'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-usage-patterns')
        self.assertContains(r, 'Over-serviced (re-quote)')
        self.assertContains(r, 'Under-serviced (upsell)')
        kinds = {p.contract.pk: p.kind for p in r.context['patterns']}
        self.assertEqual(kinds, {self.low.pk: 'under_serviced', self.high.pk: 'over_serviced'})
        self.assertEqual(unread_count(self.approver), 0)
        csv = _login(self.approver).get(reverse('reports:agreement_reconciliation') + '?format=csv')
        self.assertIn('Recurring pattern', csv.content.decode())

    def test_bell_lists_unread_alerts(self):
        from core import notifications
        from customer360.models import CustomerProfile
        from reports.agreement_usage import raise_alerts
        CustomerProfile.objects.create(organization=self.low_org, account_manager=self.approver)
        self.assertIsNone(notifications._agreement_usage(self.approver, {}))
        raise_alerts(self.today)
        self.assertEqual(notifications._agreement_usage(self.approver, {}), 2)

    def test_scoped_staff_do_not_see_other_customers_patterns(self):
        fin_role = RoleTemplate.objects.create(name='AU Fin2', reports_view_financial=True)
        scoped = _scope(_staff('au_scoped_viewer', fin_role), self.low_org)
        r = _login(scoped).get(reverse('reports:agreement_reconciliation'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual({p.contract.pk for p in r.context['patterns']}, {self.low.pk})
        self.assertNotContains(r, 'High retainer')
        r = _login(scoped).get(reverse('reports:agreement_reconciliation_detail', args=[self.high.pk]))
        self.assertEqual(r.status_code, 404)

    def test_customer_user_gets_403(self):
        customer = User.objects.create_user('au_cust_view', 'cv@low.test', 'pw-36-test')
        Membership.objects.create(user=customer, organization=self.low_org, role=Role.OWNER, is_active=True)
        r = _login(customer, self.low_org).get(reverse('reports:agreement_reconciliation'))
        self.assertEqual(r.status_code, 403)

    def test_management_command_and_scheduler_wiring(self):
        from core.feature_gates import TASK_SWITCHES
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        from reports.models import AgreementUsageAlert
        self.assertIn('agreement_usage_alerts', dict(ScheduledTask.TASK_TYPES))
        self.assertEqual(COMMAND_TASKS['agreement_usage_alerts'][0], 'agreement_usage_alerts')
        self.assertEqual(TASK_SWITCHES['agreement_usage_alerts'], 'reports_enabled')
        out = StringIO()
        call_command('agreement_usage_alerts', '--no-email', stdout=out)
        call_command('agreement_usage_alerts', '--no-email', stdout=out)
        self.assertIn('2 with a pattern', out.getvalue())
        self.assertEqual(AgreementUsageAlert.objects.count(), 2)


# ---------------------------------------------------------------------------
# 36.4 — agreement profitability
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AgreementProfitabilityTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from resourcing.models import TechCostRate
        _setup_seed()
        _enable_psa_global()
        cls.today = timezone.localdate()
        cls.month = cls.today.replace(day=1)
        cls.month_end = cls.month + relativedelta(months=1) - timedelta(days=1)
        cls.acme = Organization.objects.create(name='PnL Acme', slug='pnl-acme')
        cls.beta = Organization.objects.create(name='PnL Beta', slug='pnl-beta')
        cls.boss = User.objects.create_superuser('pnl_boss', 'pb@msp.test', 'pw-36-test')
        cls.tech = _staff('pnl_tech')
        TechCostRate.objects.create(user=cls.tech, rate_per_hour=Decimal('50'),
                                    effective_from=cls.today - timedelta(days=400))
        cls.contract = Contract.objects.create(
            organization=cls.acme, client_org=cls.acme, name='Acme Managed', contract_type='retainer',
            status='active', start_date=cls.month - relativedelta(months=2), total_hours=Decimal('10'),
            billing_frequency='monthly', recurring_amount=Decimal('1000'), hourly_rate=Decimal('150'))
        cls.other = Contract.objects.create(
            organization=cls.beta, client_org=cls.beta, name='Beta Block', contract_type='managed_services',
            status='active', start_date=cls.month - relativedelta(months=2), total_hours=Decimal('0'))
        _use_prepaid_hours(cls.contract, 240, user=cls.tech, days_ago=0)   # 4 h at $50 = $200 labour
        inv = Invoice.objects.create(
            organization=cls.acme, client_org=cls.acme, invoice_number='PNL-1', title='Period',
            invoice_date=cls.today, due_date=cls.today, status='sent', source_contract=cls.contract,
            billing_period_start=cls.month, total=Decimal('1300'), subtotal=Decimal('1300'),
            tax_amount=0, amount_paid=0, currency='USD')
        InvoiceLineItem.objects.create(invoice=inv, description='Monthly fee', quantity=1,
                                       unit_price=Decimal('1000'), source='contract',
                                       source_id=str(cls.contract.pk))
        InvoiceLineItem.objects.create(invoice=inv, description='Overage', quantity=2,
                                       unit_price=Decimal('150'), source='manual')
        Invoice.objects.create(
            organization=cls.beta, client_org=cls.beta, invoice_number='PNL-2', title='Beta',
            invoice_date=cls.today, due_date=cls.today, status='sent', source_contract=cls.other,
            total=Decimal('700'), subtotal=Decimal('700'), tax_amount=0, amount_paid=0, currency='USD')

    def test_agreement_pnl_figures(self):
        from reports.agreement_pnl import agreement_list
        rows, totals = agreement_list(self.month, self.month_end)
        row = next(r for r in rows if r['contract_id'] == self.contract.pk)
        self.assertEqual(row['billed_revenue'], Decimal('1300.00'))
        self.assertEqual(row['recurring_fee'], Decimal('1000.00'))
        self.assertEqual(row['other_billed'], Decimal('300.00'))
        self.assertEqual(row['recognized_revenue'], Decimal('1300.00'))
        self.assertEqual(row['labour_cost'], Decimal('200.00'))
        self.assertEqual(row['direct_cost'], Decimal('200.00'))
        self.assertEqual(row['gross_profit'], Decimal('1100.00'))
        self.assertEqual(row['margin_pct'], 84.6)
        self.assertEqual(row['included_hours'], Decimal('10.00'))
        self.assertEqual(row['used_hours'], Decimal('4.00'))
        self.assertEqual(row['used_pct'], Decimal('40.0'))
        self.assertEqual(row['effective_rate'], Decimal('325.00'))
        self.assertFalse(row['cost_partial'])
        beta = next(r for r in rows if r['contract_id'] == self.other.pk)
        self.assertIsNone(beta['included_hours'])
        self.assertIsNone(beta['effective_rate'])
        self.assertEqual(totals['billed_revenue'], Decimal('2000.00'))
        self.assertEqual(totals['gross_profit'], Decimal('1800.00'))

    def test_unknown_cost_makes_profit_partial(self):
        from reports.agreement_pnl import agreement_list
        nocost = _staff('pnl_nocost')
        t = _ticket(self.acme)
        start = timezone.now()
        TicketTimeEntry.objects.create(ticket=t, user=nocost, started_at=start,
                                       ended_at=start + timedelta(hours=1), duration_minutes=60, is_billable=True)
        rows, totals = agreement_list(self.month, self.month_end)
        row = next(r for r in rows if r['contract_id'] == self.contract.pk)
        self.assertTrue(row['cost_partial'])
        self.assertIsNone(row['gross_profit'])
        self.assertIsNone(row['margin_pct'])
        self.assertTrue(row['partial_reasons'])
        self.assertIsNone(totals['gross_profit'])

    def test_month_by_month_detail(self):
        from reports.agreement_pnl import agreement_months
        rows, totals = agreement_months(self.contract, self.month - relativedelta(months=2), self.month_end)
        self.assertEqual([r['month'] for r in rows],
                         [self.month - relativedelta(months=k) for k in (2, 1, 0)])
        self.assertEqual(rows[0]['billed_revenue'], Decimal('0.00'))
        self.assertEqual(rows[-1]['billed_revenue'], Decimal('1300.00'))
        self.assertEqual(totals['included_hours'], Decimal('30.00'))
        self.assertEqual(totals['used_hours'], Decimal('4.00'))
        self.assertEqual(totals['gross_profit'], Decimal('1100.00'))

    def test_pages_and_csv_for_finance_staff(self):
        c = _login(self.boss)
        r = c.get(reverse('reports:agreement_profitability'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Acme Managed')
        self.assertContains(r, 'data-profitability-notice')
        r = c.get(reverse('reports:agreement_profitability') + '?format=csv')
        self.assertEqual(r['Content-Type'].split(';')[0], 'text/csv')
        self.assertIn('Recurring fee', r.content.decode())
        url = reverse('reports:agreement_profitability_detail', args=[self.contract.pk])
        r = c.get(url + f'?from={self.month:%Y-%m}&to={self.month:%Y-%m}')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['rows']), 1)
        self.assertContains(r, '1300.00')
        self.assertEqual(c.get(url + '?format=csv').status_code, 200)

    def test_customer_users_and_unprivileged_staff_are_refused(self):
        customer = User.objects.create_user('pnl_customer', 'c@acme.test', 'pw-36-test')
        Membership.objects.create(user=customer, organization=self.acme, role=Role.OWNER, is_active=True)
        l1 = _staff('pnl_l1', RoleTemplate.objects.create(name='PnL L1', view_profitability=False,
                                                          reports_view_financial=True))
        detail = reverse('reports:agreement_profitability_detail', args=[self.contract.pk])
        for user, org in ((customer, self.acme), (l1, None)):
            c = _login(user, org)
            self.assertIn(c.get(reverse('reports:agreement_profitability')).status_code, (302, 403))
            self.assertIn(c.get(detail).status_code, (302, 403))

    def test_scoped_staff_see_only_their_customers(self):
        role = RoleTemplate.objects.create(name='PnL Fin', view_profitability=True, reports_view_financial=True)
        scoped = _scope(_staff('pnl_scoped', role), self.beta)
        c = _login(scoped)
        r = c.get(reverse('reports:agreement_profitability'))
        self.assertEqual({row['contract_id'] for row in r.context['rows']}, {self.other.pk})
        self.assertNotContains(r, 'Acme Managed')
        r = c.get(reverse('reports:agreement_profitability_detail', args=[self.contract.pk]))
        self.assertEqual(r.status_code, 404)


# ---------------------------------------------------------------------------
# 36.6 — revenue leakage expansion
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RevenueLeakageExpansionTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.today = timezone.localdate()
        cls.org = Organization.objects.create(name='Leak Two', slug='leak-two')
        cls.other = Organization.objects.create(name='Leak Other', slug='leak-other')
        cls.contract = Contract.objects.create(
            organization=cls.org, client_org=cls.org, name='Hourly', contract_type='managed_services',
            status='active', start_date=cls.today - timedelta(days=400), total_hours=Decimal('0'),
            hourly_rate=Decimal('100'))
        cls.alice = _staff('leak_alice')
        cls.alice.first_name, cls.alice.last_name = 'Alice', 'Tech'
        cls.alice.save()
        cls.bob = _staff('leak_bob')
        cls.t = _ticket(cls.org)
        cls.t_other = _ticket(cls.other)
        # (days ago, minutes, user): one entry in each aging bucket.
        for days, minutes, user in ((5, 60, cls.alice), (45, 90, cls.alice), (75, 30, cls.bob),
                                    (120, 120, cls.bob)):
            cls._entry(cls.t, user, days, minutes)
        # No contract for this customer: counted in hours, never priced.
        cls._entry(cls.t_other, cls.bob, 10, 60)
        billed = cls._entry(cls.t, cls.alice, 50, 600)
        inv = Invoice.objects.create(
            organization=cls.org, client_org=cls.org, invoice_number='LEAK2-1', title='Billed',
            invoice_date=cls.today, due_date=cls.today, status='sent', total=Decimal('1000'),
            subtotal=Decimal('1000'), tax_amount=0, amount_paid=0, currency='USD')
        InvoiceLineItem.objects.create(invoice=inv, description='Time', quantity=10, unit_price=Decimal('100'),
                                       source='time', source_id=str(billed.pk))

    @classmethod
    def _entry(cls, ticket, user, days, minutes):
        from datetime import datetime, time
        start = timezone.make_aware(datetime.combine(cls.today - timedelta(days=days), time(10, 0)))
        return TicketTimeEntry.objects.create(ticket=ticket, user=user, started_at=start,
                                              ended_at=start + timedelta(minutes=minutes),
                                              duration_minutes=minutes, is_billable=True)

    def test_aging_buckets(self):
        from reports.queries import revenue_leakage
        data = revenue_leakage(self.today, self.today, stale_days=30)
        aging = {b['key']: b for b in data['aging']}
        self.assertEqual(aging['0_30']['amount'], Decimal('100.00'))    # 1 h × $100
        self.assertEqual(aging['0_30']['hours'], Decimal('2.00'))       # + 1 h unrated
        self.assertEqual(aging['0_30']['hours_without_rate'], Decimal('1.00'))
        self.assertEqual(aging['31_60']['amount'], Decimal('150.00'))
        self.assertEqual(aging['61_90']['amount'], Decimal('50.00'))
        self.assertEqual(aging['90_plus']['amount'], Decimal('200.00'))
        self.assertEqual(data['aging_total']['amount'], Decimal('500.00'))
        self.assertEqual(data['aging_total']['entries'], 5)   # the invoiced entry is excluded

    def test_stale_section_unchanged(self):
        from reports.queries import revenue_leakage
        data = revenue_leakage(self.today, self.today, stale_days=30)
        row = next(r for r in data['stale_unbilled'] if r['client_id'] == self.org.pk)
        self.assertEqual(row['entry_count'], 3)      # 45, 75 and 120 days; not the 5-day one
        self.assertAlmostEqual(row['amount_at_risk'], 400.0)
        self.assertNotIn(self.other.pk, [r['client_id'] for r in data['stale_unbilled']])

    def test_per_technician_attribution(self):
        from reports.queries import revenue_leakage
        data = revenue_leakage(self.today, self.today, stale_days=30)
        techs = {t['user_id']: t for t in data['by_technician']}
        self.assertEqual(techs[self.alice.pk]['tech_name'], 'Alice Tech')
        self.assertEqual(techs[self.alice.pk]['amount'], Decimal('250.00'))
        self.assertEqual(techs[self.alice.pk]['stale_amount'], Decimal('150.00'))
        self.assertEqual(techs[self.bob.pk]['amount'], Decimal('250.00'))
        self.assertEqual(techs[self.bob.pk]['hours_without_rate'], Decimal('1.00'))
        self.assertEqual(techs[self.bob.pk]['entries'], 3)

    def test_per_client_monthly_trend(self):
        from reports.costing import entry_date
        from reports.queries import revenue_leakage
        data = revenue_leakage(self.today, self.today, stale_days=30, trend_months=6)
        months = data['trend']['months']
        self.assertEqual(len(months), 6)
        self.assertEqual(months[-1], self.today.replace(day=1))
        row = next(r for r in data['trend']['rows'] if r['client_id'] == self.org.pk)
        expected = {}
        for e in TicketTimeEntry.objects.filter(ticket=self.t).exclude(duration_minutes=600):
            m = entry_date(e).replace(day=1)
            if m >= months[0]:
                expected[m] = expected.get(m, Decimal('0')) + Decimal(e.duration_minutes) / 60 * 100
        got = {c['month']: c['amount'] for c in row['cells'] if c['entries']}
        self.assertEqual(got, {m: v.quantize(Decimal('0.01')) for m, v in expected.items()})
        self.assertEqual(row['amount'], sum(expected.values()).quantize(Decimal('0.01')))

    def test_scope_limits_every_section(self):
        from reports.queries import revenue_leakage
        data = revenue_leakage(self.today, self.today, organization=[self.other.pk])
        self.assertEqual(data['aging_total']['entries'], 1)
        self.assertEqual(data['aging_total']['amount'], Decimal('0.00'))
        self.assertEqual([r['client_id'] for r in data['trend']['rows']], [self.other.pk])

    def test_page_csv_and_widget(self):
        boss = User.objects.create_superuser('leak2_boss', 'lb@msp.test', 'pw-36-test')
        c = _login(boss)
        r = c.get(reverse('reports:psa_revenue_leakage'))
        self.assertEqual(r.status_code, 200)
        for marker in ('data-leakage-aging', 'data-leakage-techs', 'data-leakage-trend', 'Alice Tech'):
            self.assertContains(r, marker)
        body = c.get(reverse('reports:psa_revenue_leakage') + '?format=csv').content.decode()
        for section in ('Unbilled aging', 'Unbilled by technician', 'Unbilled trend'):
            self.assertIn(section, body)
        from reports.widget_sources import unbilled_hours
        self.assertIn('value', unbilled_hours({}))

    def test_customer_user_refused(self):
        customer = User.objects.create_user('leak2_cust', 'lc@x.test', 'pw-36-test')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER, is_active=True)
        r = _login(customer, self.org).get(reverse('reports:psa_revenue_leakage'))
        self.assertIn(r.status_code, (302, 403))
