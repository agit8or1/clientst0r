"""102.18 / 153.151: Ready for Billing leaves nothing out and shows one page
of customers at a time. It used to stop at 100 tickets and 500 charges,
milestones and due agreements, without saying so."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from psa import billing_review
from psa.billing import queue as bq
from psa.models import Charge, Contract, Project, ProjectTask, Ticket, TicketExpense, TicketTimeEntry, local_midnight
from psa.tests._base import TEST_MIDDLEWARE
from psa.tests.test_billing_queue_102 import _QueueBase

D = Decimal


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Many(_QueueBase):

    def customers(self, n, *, start=0):
        return Organization.objects.bulk_create(
            [Organization(name=f'Many {i:03d}', slug=f'many-{i:03d}') for i in range(start, start + n)])

    def tickets(self, org, n, price='10'):
        t = self.ticket
        made = [Ticket.objects.create(organization=org, subject=f'Job {i}', queue=t.queue, priority=t.priority,
                                      ticket_type=t.ticket_type, status=t.status) for i in range(n)]
        Ticket.objects.filter(pk__in=[m.pk for m in made]).update(billing_status='ready',
                                                                  billing_status_at=timezone.now())
        TicketExpense.objects.bulk_create([
            TicketExpense(ticket=m, description='Cable', amount=D(price), quantity=1, unit_price=D(price),
                          category='materials', is_billable=True, incurred_on=self.today, user=self.admin)
            for m in made])
        return made

    def charges(self, org, n, amount='2'):
        Charge.objects.bulk_create([Charge(organization=org, client_org=org, description=f'Charge {i}',
                                           amount=D(amount), charge_date=self.today) for i in range(n)])


class CompleteQueueTests(_Many):

    def test_more_than_100_tickets_and_500_charges_are_all_counted(self):
        org, = self.customers(1)
        self.tickets(org, 103)
        self.charges(org, 505)
        g, = [g for g in bq.build_queue(self.admin) if g.client.pk == org.pk]
        self.assertEqual((len(g.tickets), len(g.charges)), (103, 505))
        self.assertEqual(g.ready_total, D('1030') + D('1010'))
        preview = bq.draft_preview(self.admin, org)
        self.assertEqual((len(preview.tickets), len(preview.charges) + len(preview.other_charges)), (103, 505))

    def test_a_customer_late_in_the_alphabet_is_not_pushed_out(self):
        first, last = self.customers(2)
        self.tickets(first, 101)
        self.tickets(last, 1)
        self.assertEqual([g.client.pk for g in bq.build_queue(self.admin)], [first.pk, last.pk])

    def test_milestones_and_due_agreements_over_500_are_all_counted(self):
        org, late = self.customers(2)
        project = Project.objects.create(organization=org, client_org=org, name='Rollout',
                                         billing_type=Project.BILLING_MILESTONE)
        ProjectTask.objects.bulk_create([ProjectTask(project=project, title=f'M{i}', is_milestone=True, status='done',
                                                     billing_amount=D('3')) for i in range(503)])
        Contract.objects.bulk_create([
            Contract(organization=c, client_org=c, name=f'Agreement {i}', status='active',
                     contract_type='managed_services', start_date=self.today - timedelta(days=60),
                     billing_frequency='monthly', next_billing_date=self.today, recurring_amount=D('1'))
            for c, n in ((org, 501), (late, 1)) for i in range(n)])
        ids = bq.waiting_customers(self.admin)
        self.assertEqual(ids, [org.pk, late.pk])
        self.assertEqual(len(bq.build_queue(self.admin, customer=org.pk)[0].milestones), 503)

    def test_batches_do_not_change_what_is_shown(self):
        orgs = self.customers(7)
        for i, org in enumerate(orgs):
            self.tickets(org, i % 3 + 1)
            self.charges(org, i % 2)

        def shape(queue):
            return [(g.client.pk, [(t.ticket.pk, t.total) for t in g.tickets], [c.key for c in g.charges],
                     g.ready_total) for g in queue]
        whole = shape(bq.build_queue(self.admin))
        sizes = bq.CUSTOMER_BATCH, bq.ROW_BATCH
        try:
            bq.CUSTOMER_BATCH, bq.ROW_BATCH = 2, 2
            self.assertEqual(shape(bq.build_queue(self.admin)), whole)
        finally:
            bq.CUSTOMER_BATCH, bq.ROW_BATCH = sizes
        self.assertEqual(len(whole), 7)


class PagedQueueTests(_Many):

    def setUp(self):
        super().setUp()
        self.orgs = self.customers(28)
        for org in self.orgs:
            self.tickets(org, 2)
        self.url = reverse('psa:billing_review')

    def shown(self, response):
        return [g.client.pk for g in response.context['ready_queue']]

    def test_pages_show_every_customer_once(self):
        c = self._client()
        first, second = c.get(self.url), c.get(self.url + '?page=2')
        self.assertEqual(self.shown(first) + self.shown(second), [o.pk for o in self.orgs])
        self.assertEqual(len(self.shown(first)), 25)
        self.assertContains(first, 'data-ready-totals="%s"' % reverse('psa:billing_queue_totals'))
        self.assertContains(first, '1–25 of 28')
        self.assertContains(first, 'On this page:')
        self.assertContains(second, 'name="page" value="2"')

    def test_ticket_table_has_pages_and_a_count(self):
        r = self._client().get(self.url + '?tickets=2&page=2')
        self.assertContains(r, '51–56 of 56')
        self.assertEqual(len(r.context['ticket_queue']), 6)
        self.assertContains(r, 'page=1&amp;tickets=2')        # the other list keeps its page

    def test_one_customer_is_shown_in_full_without_a_second_request(self):
        r = self._client().get(f'{self.url}?customer={self.orgs[27].pk}')
        self.assertEqual(self.shown(r), [self.orgs[27].pk])
        self.assertNotContains(r, 'data-ready-totals')

    def test_totals_cover_all_pages(self):
        r = self._client().get(reverse('psa:billing_queue_totals'))
        self.assertEqual(r['Cache-Control'], 'no-store')
        self.assertEqual(json.loads(r.content), {
            'customers': 28, 'tickets': 56, 'ready_total': '560.00', 'recurring_total': '0',
            'held_total': '0', 'excluded_total': '0'})

    def test_action_returns_to_the_same_page(self):
        org = self.orgs[26]
        item = TicketExpense.objects.filter(ticket__organization=org).first()
        r = self._client().post(reverse('psa:billing_queue_decide', args=[org.pk]),
                                {'item': [f'expense:{item.pk}'], 'decision': 'approve', 'page': '2'})
        self.assertIn('page=2', r['Location'])

    def test_a_page_costs_the_same_with_more_customers(self):
        c = self._client()
        c.get(self.url)

        def count():
            with CaptureQueriesContext(connection) as q:
                self.assertEqual(c.get(self.url).status_code, 200)
            return len(q)
        before = count()
        for org in self.customers(25, start=100):
            self.tickets(org, 2)
        self.assertEqual(count(), before)


class QueueAccessTests(_Many):

    def test_lists_and_totals_hold_only_customers_the_user_may_bill(self):
        mine, other = self.customers(2)
        self.tickets(mine, 1, '10')
        self.tickets(other, 1, '999')
        from unittest import mock
        with mock.patch.object(bq, 'allowed_customers', return_value={mine.pk}):
            self.assertEqual(bq.waiting_customers(self.admin), [mine.pk])
            self.assertEqual(bq.waiting_customers(self.admin, other.pk), [])
            totals = json.loads(self._client().get(reverse('psa:billing_queue_totals')).content)
        self.assertEqual((totals['customers'], totals['ready_total']), (1, '10.00'))

    def test_customer_users_and_guests_get_nothing(self):
        user = User.objects.create_user('queue-cust', password='x-Long-passw0rd!')
        self.assertEqual(bq.waiting_customers(user), [])
        url = reverse('psa:billing_queue_totals')
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(user)
        self.assertNotEqual(self.client.get(url).status_code, 200)


class DashboardFigureTests(_Many):

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def test_the_figure_is_the_queue_added_up(self):
        for org in self.customers(3):
            self.charges(org, 2)
        queue = bq.build_queue(self.admin)
        self.assertEqual(bq.dashboard_figure(self.admin), (
            sum(1 for g in queue if g.draftable_tickets or g.charges_ready), bq.summary(queue)['ready_total']))

    def test_a_large_queue_is_kept_per_viewer_and_customers_seen(self):
        orgs = self.customers(4)
        for org in orgs[:3]:
            self.charges(org, 1)
        other = User.objects.create_superuser('second', 's@example.com', 'x' * 20)
        with mock.patch.object(bq, 'CUSTOMER_BATCH', 2):
            first = bq.dashboard_figure(self.admin)
            self.charges(orgs[0], 1)
            self.assertEqual(bq.dashboard_figure(self.admin), first)
            self.assertEqual(bq.dashboard_figure(other)[1], first[1] + D('2'))
            self.charges(orgs[3], 1)   # a customer that was not waiting before
            self.assertEqual(bq.dashboard_figure(self.admin)[1], first[1] + D('4'))

    def test_a_small_queue_is_always_live(self):
        org, = self.customers(1)
        self.charges(org, 1)
        before = bq.dashboard_figure(self.admin)[1]
        self.charges(org, 1)
        self.assertEqual(bq.dashboard_figure(self.admin)[1], before + D('2'))


class AgreementTimeTests(_Many):

    def test_a_cycle_starts_and_ends_at_local_midnight(self):
        """Time just before the month only uses up the allowance; the last second of the month still counts."""
        start, end = billing_review.parse_cycle('2026-10')
        org, = self.customers(1)
        ticket, = self.tickets(org, 1)
        contract = Contract.objects.create(
            organization=org, client_org=org, name='Hours', status='active', contract_type='managed_services',
            start_date=start - timedelta(days=30), end_date=end - timedelta(days=1), billing_frequency='monthly')
        for at, minutes in ((local_midnight(start - timedelta(days=30)) - timedelta(seconds=1), 1000),  # before it began
                            (local_midnight(start) - timedelta(seconds=1), 50),
                            (local_midnight(start), 20), (local_midnight(end) - timedelta(seconds=1), 40),
                            (local_midnight(end), 2000)):   # after its last day
            TicketTimeEntry.objects.create(ticket=ticket, user=self.admin, started_at=at, is_billable=True,
                                           ended_at=at + timedelta(minutes=minutes), duration_minutes=minutes)
        with mock.patch.object(Contract, 'effective_total_minutes', return_value=80), \
                mock.patch('psa.billing.ledger.totals_many', side_effect=lambda cs, **k: {c.pk: None for c in cs}):
            row, = billing_review.build_rows([contract], start, end)
        self.assertEqual((row.to_date_minutes, row.cycle_minutes, row.included_minutes, row.overage_minutes),
                         (110, 60, 30, 30))
