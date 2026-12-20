"""153.13 query review, second pass (docs/optimization/RESULTS.md, FINDINGS.md).

Each class pins one fix with a query-count assertion that fails on the
previous code and an answer check that the page shows the same as before:

* OPT-011  a scoped technician's client scope and a membership the user does
  not hold are read once per request (core.middleware carries the context-free
  memo entries; core.decorators.get_user_membership memoizes the lookup);
* OPT-012  the mobile dashboard counts its four ticket tiles in one query and
  reads the user's customers once;
* OPT-008  Client 360's overview counts open and unassigned tickets in one
  query and the open invoices with their balances;
* wallboards / dashboards / displays: widgets with the same source and
  parameters share one read per render;
* OPT-003  the dispatch board renders the technician list once, not inside
  every queue card.
"""
import re

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts import authz_cache
from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base


def _client(user, org=None):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()
    return c


def _repeats(captured, needle):
    """Statements mentioning `needle` run more than once with the same parameters."""
    seen = {}
    for q in captured:
        if needle in q['sql']:
            seen[q['sql']] = seen.get(q['sql'], 0) + 1
    return {sql: n for sql, n in seen.items() if n > 1}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ScopedTechnicianReadsOnceTests(R681Base):
    """OPT-011: 4-8 repeated membership / scope reads per scoped request."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        p = cls.l1.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([cls.a])

    def _get(self, url):
        c = _client(self.l1, self.a)
        c.get(url)
        with CaptureQueriesContext(connection) as ctx:
            r = c.get(url)
        self.assertEqual(r.status_code, 200)
        return r, ctx.captured_queries

    def test_dashboard_reads_scope_and_memberships_once(self):
        _r, qs = self._get(reverse('core:dashboard'))
        self.assertEqual(_repeats(qs, 'scope_organizations'), {})
        self.assertEqual(_repeats(qs, 'memberships'), {})

    def test_ticket_list_reads_once_and_shows_the_same_tickets(self):
        r, qs = self._get(reverse('psa:ticket_list'))
        self.assertEqual(_repeats(qs, 'scope_organizations'), {})
        self.assertEqual(_repeats(qs, 'memberships'), {})
        html = r.content.decode()
        self.assertIn(self.t_a_shared.ticket_number, html)
        self.assertNotIn(self.t_b.ticket_number, html)

    def test_out_of_scope_customer_is_still_refused(self):
        # The carried-over scope is the same scope: Bravo stays out of reach.
        c = _client(self.l1, self.b)
        r = c.get(reverse('psa:ticket_list'))
        self.assertNotIn(self.t_b.ticket_number, r.content.decode())

    def test_carry_over_keeps_only_context_free_entries(self):
        token = authz_cache.bind_request(type('R', (), {'user': None})())
        try:
            authz_cache.carry_over({('client_scope', 1): {5}, ('memberships', 1): [],
                                    ('perm', 1, 'tickets_view'): True, 'loose': 1})
            memo = authz_cache.current_context().memo
            self.assertEqual(set(memo), {('client_scope', 1), ('memberships', 1)})
        finally:
            authz_cache.unbind(token)

    def test_membership_lookup_follows_changes_within_the_request(self):
        from accounts.models import Membership
        from core.decorators import get_user_membership
        req = type('R', (), {})()
        req.user, req.session = self.l1, {}
        token = authz_cache.bind_request(req)
        try:
            self.assertIsNone(get_user_membership(req, self.b.pk))
            m = Membership.objects.create(user=self.l1, organization=self.b, role='admin', is_active=True)
            # The membership signal drops the memo: the new row is seen at once.
            found = get_user_membership(req, self.b.pk)
            self.assertEqual(getattr(found, 'pk', None), m.pk)
        finally:
            authz_cache.unbind(token)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MobileDashboardCountsTests(R681Base):
    """OPT-012: four COUNTs over the open tickets and three reads of the user's customers."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import Ticket, TicketPriority, TicketStatus
        p1 = TicketPriority.objects.filter(code='P1').first()
        new = TicketStatus.objects.filter(slug='new').first()
        base = Ticket.objects.filter(pk=cls.t_a_shared.pk).values(
            'status_id', 'priority_id', 'ticket_type_id', 'queue_id').first()
        for i in range(3):
            Ticket.objects.create(organization=cls.a, subject=f'qzx mobile {i}', client_can_view=True,
                                  status_id=(new.pk if new and i == 0 else base['status_id']),
                                  priority_id=(p1.pk if p1 and i < 2 else base['priority_id']),
                                  ticket_type_id=base['ticket_type_id'], queue_id=base['queue_id'],
                                  assigned_to=cls.cust_admin if i == 2 else None)

    def test_tiles_in_one_query_with_the_same_numbers(self):
        from api_mobile.models import MobileAuthToken
        from psa.models import Ticket
        from psa.visibility import customer_visible_tickets
        user = self.cust_admin
        token = MobileAuthToken.issue(user)[0]
        c = Client()
        url = reverse('api_mobile:dashboard')
        c.get(url, HTTP_AUTHORIZATION=f'Token {token}')
        with CaptureQueriesContext(connection) as ctx:
            r = c.get(url, HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(r.status_code, 200, r.content[:300])
        data = r.json()
        ticket_counts = [q for q in ctx.captured_queries
                         if 'psa_native_tickets' in q['sql'] and 'COUNT(' in q['sql']]
        self.assertEqual(len(ticket_counts), 1, [q['sql'][:120] for q in ticket_counts])
        self.assertEqual(_repeats(ctx.captured_queries, 'memberships'), {})
        open_qs = customer_visible_tickets(Ticket.objects.filter(
            organization_id__in=[self.a.pk], status__is_terminal=False), user)
        self.assertEqual(data['open_tickets'], open_qs.count())
        self.assertEqual(data['critical_tickets'], open_qs.filter(priority__code='P1').count())
        self.assertEqual(data['my_open_tickets'], open_qs.filter(assigned_to=user).count())
        self.assertEqual(data['new_tickets'], open_qs.filter(status__slug='new').count())
        self.assertGreater(data['open_tickets'], 0)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class Client360OverviewCountsTests(R681Base):
    """OPT-008: open / unassigned tickets in one count, open invoices with their balances."""

    def test_overview_counts(self):
        from psa.models import Ticket
        Ticket.objects.filter(pk=self.t_a_internal.pk).update(assigned_to=self.l1)
        c = _client(self.su, self.a)
        url = reverse('accounts:organization_detail', args=[self.a.pk])
        c.get(url)
        with CaptureQueriesContext(connection) as ctx:
            r = c.get(url)
        self.assertEqual(r.status_code, 200)
        ws = r.context['ws']
        overview_counts = [q for q in ctx.captured_queries
                           if 'psa_native_tickets' in q['sql'] and 'COUNT(' in q['sql']
                           and 'resolved_at' in q['sql']]
        self.assertEqual(len(overview_counts), 1, [q['sql'][:160] for q in overview_counts])
        open_qs = Ticket.objects.filter(organization=self.a, resolved_at__isnull=True, status__is_terminal=False)
        self.assertEqual(ws['tickets']['open_count'], open_qs.count())
        self.assertEqual(ws['tickets']['unassigned'], open_qs.filter(assigned_to__isnull=True).count())

    def test_balances_with_count_match_separate_reads(self):
        from datetime import date
        from decimal import Decimal

        from accounts.client_workspace import _balances
        from psa.models import Invoice
        for i, (total, paid) in enumerate(((Decimal('100.00'), Decimal('40.00')),
                                           (Decimal('50.00'), Decimal('50.00')))):
            Invoice.objects.create(organization=self.a, client_org=self.a, title=f'inv {i}',
                                   invoice_date=date(2026, 12, 1), total=total, amount_paid=paid)
        qs = Invoice.objects.filter(client_org=self.a)
        amounts, n = _balances(qs, with_count=True)
        self.assertEqual(n, qs.count())
        self.assertEqual(amounts, _balances(qs))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WidgetSourcesSharedPerRenderTests(R681Base):
    """Configurable wallboards ran one data query per widget (17 -> 32 queries
    for 5 -> 20 widgets); the same source and parameters now share one read."""

    def _board(self, n):
        from reports.models import Wallboard, WallboardWidget
        board = Wallboard.objects.create(organization=None, name=f'Shared {n}')
        for i in range(n):
            WallboardWidget.objects.create(wallboard=board, title=f'Open {i}', widget_type='kpi',
                                           data_source='open_tickets_count', order=i)
        return board

    def _count(self, board):
        c = _client(self.su)
        url = reverse('reports:wallboard_view', args=[board.pk])
        c.get(url)
        with CaptureQueriesContext(connection) as ctx:
            r = c.get(url)
        self.assertEqual(r.status_code, 200)
        return len(ctx.captured_queries), r

    def test_same_source_on_many_tiles_reads_once(self):
        small, r1 = self._count(self._board(1))
        large, r5 = self._count(self._board(5))
        # One more widget row read is the same query; nothing grows per tile.
        self.assertEqual(small, large)
        datas = [w['data'] for w in r5.context['rendered_widgets']]
        self.assertEqual(len(datas), 5)
        self.assertTrue(all(d == r1.context['rendered_widgets'][0]['data'] for d in datas))
        # Each tile has its own copy.
        self.assertEqual(len({id(d) for d in datas}), 5)

    def test_shared_reader_returns_copies_and_reads_once(self):
        from unittest import mock

        from reports import widget_sources
        calls = []

        def fake(source, params, viewer):
            calls.append(source)
            return {'value': [1, 2]}
        memo = {}
        with mock.patch.object(widget_sources, 'get_widget_data', side_effect=fake):
            a = widget_sources.get_widget_data_shared(memo, 'x', {'k': 1}, {})
            b = widget_sources.get_widget_data_shared(memo, 'x', {'k': 1}, {})
            widget_sources.get_widget_data_shared(memo, 'x', {'k': 2}, {})
        self.assertEqual(calls, ['x', 'x'])
        a['value'].append(3)
        self.assertEqual(b['value'], [1, 2])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DispatchAssigneeOptionsOnceTests(TestCase):
    """OPT-003: every unassigned card carried a <select> of every technician
    (400 cards x 250 technicians: most of the 9.3 MB page at the enterprise size)."""

    @classmethod
    def setUpTestData(cls):
        from core.models import Organization
        from psa.routing.tests import _tech
        from psa.tests._base import _enable_psa_global, _setup_seed
        from psa.tests.test_dispatch_shifts_geo import _ticket
        _setup_seed()
        _enable_psa_global()
        cls.admin = User.objects.create_superuser('opt3-admin', 'opt3@msp.example', 'pw')
        cls.techs = [_tech(f'opt3-tech-{i}') for i in range(4)]
        cls.org = Organization.objects.create(name='Opt3 Co', slug='opt3-co')
        cls.tickets = [_ticket(cls.org, subject=f'Opt3 ticket {i}') for i in range(6)]

    def _page(self):
        r = self.client.get(reverse('psa:dispatch_board'), {'view': 'week', 'queue': 'unassigned'})
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_technician_options_do_not_grow_with_cards(self):
        from psa.routing.tests import _login
        from psa.tests.test_dispatch_shifts_geo import _ticket
        _login(self.client, self.admin)
        tech = self.techs[0]
        option = f'<option value="{tech.pk}">'
        html = self._page()
        before = html.count(option)
        cards = len(re.findall(r'data-assign-options="dispatch-assignees"', html))
        self.assertGreaterEqual(cards, len(self.tickets))
        more = [_ticket(self.org, subject=f'Opt3 more {i}') for i in range(5)]
        html = self._page()
        self.assertEqual(len(re.findall(r'data-assign-options="dispatch-assignees"', html)), cards + 5)
        # Previously one more copy of every technician per card.
        self.assertEqual(html.count(option), before)
        tpl = re.search(r'<template id="dispatch-assignees">(.*?)</template>', html, re.S)
        self.assertIsNotNone(tpl)
        self.assertEqual(tpl.group(1).count(option), 1)
        # The picker still posts to the same endpoint for the same tickets.
        for t in self.tickets + more:
            self.assertIn(f'name="ticket_number" value="{t.ticket_number}"', html)
