"""153.13 / OPT-001: the ticket list computes its activity columns for the page only.

The latest staff / customer comment of each ticket (correlated subqueries,
psa.my_work.annotate_activity) used to be selected with the rows, so the
database computed them for every ticket matching the filters before sorting
and cutting the 200-row page (1.6-2.2 s of SQL at 10,000 tickets, about 20 s
at 100,000; docs/optimization/FINDINGS.md). The page is now picked by primary
key first and only those rows are read with every column.

* every sort, view, work queue, attention filter and search gives exactly the
  rows, order and next-step labels of reading the page in one query (the
  previous code, `_one_query_page`), for a superuser, a technician and a
  technician limited to one customer, with more matching tickets than the page;
* the statement that cuts the page does not compute the comment subqueries
  unless a filter or the sort needs them.
"""
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, staff


def _one_query_page(ordered_qs, limit):
    """The ticket list's page before 153.13."""
    return list(ordered_qs[:limit])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TicketListPageTests(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import Queue, Ticket, TicketComment, TicketPriority, TicketStatus, TicketType
        cls.scoped = staff('page_scoped', 'tech_l2')
        cls.scoped.profile.client_scope = 'selected'
        cls.scoped.profile.save()
        cls.scoped.profile.scope_organizations.add(cls.a)
        statuses = list(TicketStatus.objects.all())
        prios = list(TicketPriority.objects.all())
        techs = [None, cls.l1, cls.l2]
        now = timezone.now()
        tickets = Ticket.objects.bulk_create([
            Ticket(organization=(cls.a, cls.b)[i % 2], subject=f'page {"printer " if i % 3 == 0 else ""}{i}',
                   ticket_number=f'PAGE-{i:04d}', status=statuses[i % len(statuses)], priority=prios[i % len(prios)],
                   queue=Queue.objects.first(), ticket_type=TicketType.objects.first(),
                   assigned_to=techs[i % 3], client_can_view=True,
                   first_response_due_at=now + timedelta(hours=(i % 13) - 6) if i % 4 else None,
                   resolution_due_at=now + timedelta(hours=(i % 17) - 8) if i % 5 else None,
                   escalated_at=now - timedelta(hours=i) if i % 9 == 0 else None,
                   last_client_response_at=now - timedelta(hours=i % 30) if i % 7 == 0 else None)
            for i in range(240)])
        # Distinct creation times: every sort is then a total order (rows that
        # tie on every sort key had, and still have, no defined order).
        for i, t in enumerate(tickets):
            Ticket.objects.filter(pk=t.pk).update(created_at=now - timedelta(minutes=i * 7 + (i % 5)))
        comments = []
        for i, t in enumerate(tickets):
            if i % 2:
                comments.append(TicketComment(ticket=t, author=cls.l1, body='staff reply',
                                              created_at=now - timedelta(hours=i % 11)))
            if i % 3 == 1:
                comments.append(TicketComment(ticket=t, author=cls.cust_user, body='customer reply',
                                              created_at=now - timedelta(hours=i % 5)))
            if i % 5 == 2:
                comments.append(TicketComment(ticket=t, author=cls.l2, body='note', is_internal=True))
        TicketComment.objects.bulk_create(comments)

    QUERIES = ('', 'sort=age', 'sort=deadline', 'sort=newest', 'view=unassigned', 'view=sla', 'view=escalated',
               'queue=open', 'queue=waiting_us', 'queue=waiting_customer', 'queue=customer_replied',
               'attention=any', 'q=printer', 'q=printer&sort=age', 'sla=breached', 'assigned=unassigned')

    def _rows(self, user, query):
        c = self.login(user)
        r = c.get(reverse('psa:ticket_list') + '?' + query)
        self.assertEqual(r.status_code, 200)
        return [(t.ticket_number, getattr(t, 'next_step', None), getattr(t, 'last_action', None))
                for t in r.context['tickets']]

    def test_same_page_as_one_query(self):
        for user in (self.su, self.l2, self.scoped):
            for query in self.QUERIES:
                with self.subTest(user=user.username, query=query):
                    new = self._rows(user, query)
                    with mock.patch('psa.views._ticket_page', _one_query_page):
                        old = self._rows(user, query)
                    self.assertEqual(new, old)

    def test_the_page_is_longer_than_the_limit(self):
        self.assertEqual(len(self._rows(self.su, '')), 200)

    def test_page_statement_has_no_comment_subquery(self):
        c = self.login(self.su)
        url = reverse('psa:ticket_list')
        for query in ('', 'sort=age', 'q=printer', 'view=escalated'):
            with self.subTest(query=query):
                c.get(url + '?' + query)
                with CaptureQueriesContext(connection) as ctx:
                    c.get(url + '?' + query)
                page = [s for s in (q['sql'].replace('`', '"') for q in ctx.captured_queries)
                        if 'FROM "psa_native_tickets"' in s and 'LIMIT 200' in s]
                self.assertEqual(len(page), 1, page)
                self.assertNotIn('psa_ticket_comments', page[0])
