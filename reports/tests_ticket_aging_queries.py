"""Phase 153.13: ticket aging report reads the open tickets once.

The report counted each age bucket, listed its priorities and recounted every
open ticket inside the loop: 15 queries over the open tickets (the same total
count five times). The characterization test below pins the exact context and
CSV for bucket edges (exactly 24 h, 72 h, 7 d and 30 d old, a second either
side, created after "now"), closed tickets, other customers and a technician
limited to one customer; written against the previous code and unchanged.
"""
import csv
import io
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, staff

NOW = datetime(2026, 6, 15, 16, 0, 0, tzinfo=dt_timezone.utc)
S = timedelta(seconds=1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TicketAgingReportTests(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        Ticket.objects.all().delete()
        cls.scoped = staff('aging_scoped', 'tech_l2')
        cls.scoped.profile.client_scope = 'selected'
        cls.scoped.profile.save()
        cls.scoped.profile.scope_organizations.add(cls.a)
        st_open = TicketStatus.objects.get(slug='new')
        st_closed = TicketStatus.objects.get(slug='closed')
        p = {c: TicketPriority.objects.get(code=c) for c in ('P1', 'P2', 'P3', 'P4')}
        common = dict(queue=Queue.objects.first(), ticket_type=TicketType.objects.first())
        h, d = timedelta(hours=1), timedelta(days=1)
        ages = [
            ('a', 'P1', h), ('a', 'P2', 24 * h - S), ('a', 'P1', 24 * h), ('a', 'P3', 24 * h + S),
            ('a', 'P2', 72 * h - S), ('a', 'P2', 72 * h), ('b', 'P4', 5 * d), ('a', 'P1', 7 * d - S),
            ('a', 'P3', 7 * d), ('b', 'P3', 10 * d), ('a', 'P1', 30 * d - S), ('a', 'P4', 30 * d),
            ('b', 'P1', 90 * d), ('a', 'P2', -h),            # created after "now": in no bucket
        ]
        for i, (org, prio, age) in enumerate(ages):
            t = Ticket.objects.create(organization=cls.a if org == 'a' else cls.b, subject=f'aging {i}',
                                      status=st_open, priority=p[prio], **common)
            Ticket.objects.filter(pk=t.pk).update(created_at=NOW - age)
        for org, prio, age in (('a', 'P1', 40 * d), ('b', 'P2', 2 * h)):    # closed: never counted
            t = Ticket.objects.create(organization=cls.a if org == 'a' else cls.b, subject='aging closed',
                                      status=st_closed, priority=p[prio], **common)
            Ticket.objects.filter(pk=t.pk).update(created_at=NOW - age)

    def _get(self, user, **query):
        c = self.login(user)
        with mock.patch('django.utils.timezone.now', return_value=NOW):
            return c.get(reverse('reports:ticket_aging_report'), query)

    def _summary(self, response):
        ctx = response.context
        return {
            'rows': ctx['rows'],
            'by_priority': ctx['by_priority'],
            'bucket_totals': ctx['bucket_totals'],
            'total_open': ctx['total_open'],
            'aged': [t.subject for t in ctx['aged_tickets']],
            'aged_count': ctx['aged_count'],
        }

    def test_every_customer(self):
        r = self._get(self.su)
        self.assertEqual(r.status_code, 200)
        b = lambda *v: dict(zip(['0-24h', '24-72h', '3-7d', '7-30d', '30+d'], v))  # noqa: E731
        # 14 open tickets (one created after "now" is in no bucket but in the
        # percentage base), 13 in buckets.
        self.assertEqual(self._summary(r), {
            'rows': [{'bucket': '0-24h', 'count': 3, 'pct': 21.4}, {'bucket': '24-72h', 'count': 3, 'pct': 21.4},
                     {'bucket': '3-7d', 'count': 3, 'pct': 21.4}, {'bucket': '7-30d', 'count': 3, 'pct': 21.4},
                     {'bucket': '30+d', 'count': 1, 'pct': 7.1}],
            'by_priority': [('P1', b(2, 0, 1, 1, 1)), ('P2', b(1, 2, 0, 0, 0)), ('P3', b(0, 1, 1, 1, 0)),
                            ('P4', b(0, 0, 1, 1, 0))],
            'bucket_totals': b(3, 3, 3, 3, 1),
            'total_open': 13,
            'aged': ['aging 12', 'aging 11', 'aging 10', 'aging 9'],
            'aged_count': 4,
        })

    def test_technician_limited_to_one_customer(self):
        r = self._get(self.scoped)
        self.assertEqual(r.status_code, 200)
        b = lambda *v: dict(zip(['0-24h', '24-72h', '3-7d', '7-30d', '30+d'], v))  # noqa: E731
        self.assertEqual(self._summary(r), {
            'rows': [{'bucket': '0-24h', 'count': 3, 'pct': 27.3}, {'bucket': '24-72h', 'count': 3, 'pct': 27.3},
                     {'bucket': '3-7d', 'count': 2, 'pct': 18.2}, {'bucket': '7-30d', 'count': 2, 'pct': 18.2},
                     {'bucket': '30+d', 'count': 0, 'pct': 0.0}],
            'by_priority': [('P1', b(2, 0, 1, 1, 0)), ('P2', b(1, 2, 0, 0, 0)), ('P3', b(0, 1, 1, 0, 0)),
                            ('P4', b(0, 0, 0, 1, 0))],
            'bucket_totals': b(3, 3, 2, 2, 0),
            'total_open': 10,
            'aged': ['aging 11', 'aging 10'],
            'aged_count': 2,
        })

    def test_csv(self):
        r = self._get(self.su, format='csv')
        self.assertEqual(r.status_code, 200)
        rows = list(csv.reader(io.StringIO(r.content.decode())))
        self.assertEqual(rows, [
            ['Bucket', '0-24h', '24-72h', '3-7d', '7-30d', '30+d'],
            ['P1', '2', '0', '1', '1', '1'], ['P2', '1', '2', '0', '0', '0'], ['P3', '0', '1', '1', '1', '0'],
            ['P4', '0', '0', '1', '1', '0'], ['TOTAL', '3', '3', '3', '3', '1'],
        ])

    def test_open_tickets_read_once(self):
        c = self.login(self.su)
        url = reverse('reports:ticket_aging_report')
        c.get(url)
        with mock.patch('django.utils.timezone.now', return_value=NOW):
            with CaptureQueriesContext(connection) as ctx:
                c.get(url)
        on_tickets = [s for s in (q['sql'].replace('`', '"') for q in ctx.captured_queries)
                      if 'FROM "psa_native_tickets"' in s and 'is_terminal' in s]
        # The open tickets once, the aged list and its count.
        self.assertEqual(len(on_tickets), 3, on_tickets)
