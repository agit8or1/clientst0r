"""153.87: report reads that only sum or bucket tickets carry no ORDER BY.

Ticket's default ordering (-created_at) made SQLite walk every ticket through
the created_at index (psa 0118) for these unbounded reads instead of using the
filter's index: 2.2-2.6 s each at 500,000 tickets on the benchmark copy, 0.03-0.4 s
unordered. Their results do not depend on the order (sums, counts, buckets).
"""
import re
from datetime import timedelta

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base

_ORDERED_BY_DATE = re.compile(r' ORDER BY ("psa_native_tickets"\."created_at"|\d)')


def _date_ordered_unbounded_reads(ctx):
    out = []
    for q in ctx.captured_queries:
        sql = q['sql'].replace('`', '"')
        if (sql.lstrip().upper().startswith('SELECT') and 'FROM "psa_native_tickets"' in sql
                and ' LIMIT ' not in sql and ' GROUP BY ' not in sql and _ORDERED_BY_DATE.search(sql)):
            out.append(sql)
    return out


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class UnorderedTicketReadTests(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        now = timezone.now()
        common = dict(queue=Queue.objects.first(), ticket_type=TicketType.objects.first(),
                      priority=TicketPriority.objects.get(code='P1'))
        st_open = TicketStatus.objects.get(slug='new')
        st_closed = TicketStatus.objects.get(slug='closed')
        for i, org in enumerate((cls.a, cls.b, cls.a)):
            Ticket.objects.create(organization=org, subject=f'open {i}', status=st_open, **common)
            t = Ticket.objects.create(organization=org, subject=f'closed {i}', status=st_closed, **common)
            Ticket.objects.filter(pk=t.pk).update(
                created_at=now - timedelta(days=3 + i), first_response_at=now - timedelta(days=2),
                resolved_at=now - timedelta(days=1), closed_at=now - timedelta(days=1))

    def _assert_unordered(self, url_name):
        c = self.login(self.su)
        with CaptureQueriesContext(connection) as ctx:
            r = c.get(reverse(url_name))
        self.assertEqual(r.status_code, 200, url_name)
        self.assertEqual(_date_ordered_unbounded_reads(ctx), [], url_name)

    def test_exec_scorecard(self):
        self._assert_unordered('reports:exec_scorecard')

    def test_scorecard_chart_counts_tickets_per_day(self):
        r = self.login(self.su).get(reverse('reports:exec_scorecard'))
        chart = r.context['chart']
        counts = {label: n for label, n in zip(chart['labels'], chart['tickets']) if n}
        from psa.models import Ticket
        want = {}
        for when in Ticket.objects.values_list('created_at', flat=True):     # the fixture's and ours
            label = timezone.localtime(when).date().strftime('%m/%d')
            if label in chart['labels']:
                want[label] = want.get(label, 0) + 1
        self.assertEqual(counts, want)
        self.assertGreaterEqual(len(want), 4)          # today and the three closed tickets' days

    def test_ticket_aging_report(self):
        self._assert_unordered('reports:ticket_aging_report')

    def test_kpi_dashboard(self):
        self._assert_unordered('reports:kpi_dashboard')

    def test_operational_metrics_report(self):
        self._assert_unordered('reports:operational_metrics_report')

    def test_avg_resolution_widget(self):
        from reports.widget_sources import avg_resolution_hours
        with CaptureQueriesContext(connection) as ctx:
            data = avg_resolution_hours({})
        self.assertEqual(_date_ordered_unbounded_reads(ctx), [])
        self.assertTrue(data)
