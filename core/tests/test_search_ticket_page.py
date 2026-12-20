"""153.13 (OPT-002): global search reads the ticket results page by primary key first.

Selected in one statement with select_related joins and the ranking columns,
SQLite nested the joins around every matching ticket (19 s for one search at
100,000 tickets, docs/optimization/DATABASE.md). The page's keys are now
picked with the same filters and ORDER BY and only those rows are read whole.
The results must be exactly those of the one-statement read for a superuser,
a technician and a client-scoped technician, for several queries.
"""
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, staff


def _one_statement(ordered_qs, limit):
    return list(ordered_qs[:limit])


def _page_data(cls):
    """Tickets matching "printer" in many ways, at two customers, and a scoped technician."""
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    cls.scoped = staff('gs_page_scoped', 'tech_l2')
    cls.scoped.profile.client_scope = 'selected'
    cls.scoped.profile.save()
    cls.scoped.profile.scope_organizations.add(cls.a)
    common = dict(queue=Queue.objects.first(), status=TicketStatus.objects.first(),
                  priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first())
    subjects = ['Printer offline', 'Printer toner', 'printer driver', 'Copier jam', 'MFP scan to mail',
                'Mail delay', 'Printers on floor 2', 'Laptop and printer setup', 'VPN printer mapping']
    now = timezone.now()
    n = 0
    for rep in range(3):
        for k, subject in enumerate(subjects):
            n += 1
            t = Ticket.objects.create(organization=(cls.a, cls.b)[n % 2], subject=f'{subject} {rep}',
                                      description='printer ' * (k % 3) + 'details', **common)
            Ticket.objects.filter(pk=t.pk).update(created_at=now - timedelta(minutes=n * 3))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class GlobalSearchTicketPageTests(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        _page_data(cls)

    def _tickets(self, user, q):
        c = self.login(user)
        r = c.get(reverse('core:search'), {'q': q})
        self.assertEqual(r.status_code, 200)
        return r.context['counts'].get('tickets'), [t.ticket_number for t in r.context.get('tickets') or []]

    def test_same_results_as_one_statement(self):
        for user in (self.su, self.l2, self.scoped):
            for q in ('printer', 'printer setup', 'copier', 'qzx', 'PSA', 'mail'):
                with self.subTest(user=user.username, q=q):
                    new = self._tickets(user, q)
                    with mock.patch('core.paging.page_by_pk', _one_statement):
                        old = self._tickets(user, q)
                    self.assertEqual(new, old)

    def test_more_matches_than_the_page(self):
        count, rows = self._tickets(self.su, 'printer')
        self.assertGreater(count, len(rows))
        self.assertEqual(len(rows), 10)

    def test_page_statement_has_no_joins(self):
        c = self.login(self.su)
        c.get(reverse('core:search'), {'q': 'printer'})
        with CaptureQueriesContext(connection) as ctx:
            c.get(reverse('core:search'), {'q': 'printer'})
        page = [s for s in (q['sql'].replace('`', '"') for q in ctx.captured_queries)
                if s.startswith('SELECT "psa_native_tickets"."id"') and 'LIMIT 10' in s]
        self.assertEqual(len(page), 1, page)
        self.assertNotIn('JOIN "organizations"', page[0])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PaletteTicketPageTests(R681Base):
    """113.30: the command palette reads its ticket group the same two-step
    way (18 s for one palette search at 1,000,000 tickets on MariaDB when
    every matching ticket was built with its joins and ranking columns)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        _page_data(cls)

    def _palette(self, user, q):
        c = self.login(user)
        r = c.get(reverse('core:palette_search'), HTTP_X_PALETTE_QUERY=q)
        self.assertEqual(r.status_code, 200)
        return [i['label'] for g in r.json()['groups'] if g['key'] == 'tickets' for i in g['items']]

    def test_palette_same_tickets_as_one_statement(self):
        for user in (self.su, self.l2, self.scoped):
            for q in ('printer', 'printer setup', 'copier', 'qzx', 'mail'):
                with self.subTest(user=user.username, q=q):
                    new = self._palette(user, q)
                    with mock.patch('core.paging.page_by_pk', _one_statement):
                        old = self._palette(user, q)
                    self.assertEqual(new, old)
                    if q == 'printer':
                        self.assertTrue(new)

    def test_palette_page_statement_has_no_joins(self):
        c = self.login(self.su)
        c.get(reverse('core:palette_search'), HTTP_X_PALETTE_QUERY='printer')
        with CaptureQueriesContext(connection) as ctx:
            c.get(reverse('core:palette_search'), HTTP_X_PALETTE_QUERY='printer')
        keys = [s for s in (q['sql'].replace('`', '"') for q in ctx.captured_queries)
                if s.startswith('SELECT "psa_native_tickets"."id" AS "pk"')]
        self.assertEqual(len(keys), 1, keys)
        self.assertNotIn('JOIN "organizations"', keys[0])
