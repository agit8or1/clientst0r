"""Phase 153.13: reports.queries.sla_trend_by_priority in one query.

The SLA trend ran three COUNT queries per bucket and priority: 3 x 5 x the
number of buckets (221 queries for the default 90-day weekly SLA trends page,
91 days by day = 1,365). It now reads one grouped query and buckets the rows
in Python. `_reference` below is the previous implementation, kept verbatim
as the oracle: the new result must equal it for every bucket size, customer
scope and the boundary cases (local midnight, breach exactly at the due time,
never responded with the due time past or still ahead, closed without a due
time, priorities outside P1-P5).
"""
from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.db import connection
from django.db.models import F, Q
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Organization
from psa.tests._base import _setup_seed


def _reference(start_date, end_date, organization=None, bucket='week'):
    """sla_trend_by_priority before 153.13 (three counts per bucket and priority)."""
    from psa.models import Ticket
    from reports.queries import scope_to_organizations
    buckets = []
    if bucket == 'day':
        cur = start_date
        while cur <= end_date:
            buckets.append((cur.strftime('%m/%d'), cur, cur))
            cur += timedelta(days=1)
    elif bucket == 'month':
        cur = start_date.replace(day=1)
        while cur <= end_date:
            if cur.month == 12:
                next_start = date(cur.year + 1, 1, 1)
            else:
                next_start = date(cur.year, cur.month + 1, 1)
            end = min(end_date, next_start - timedelta(days=1))
            label = cur.strftime('%Y-%m')
            buckets.append((label, max(cur, start_date), end))
            cur = next_start
    else:
        cur = start_date - timedelta(days=start_date.weekday())
        while cur <= end_date:
            week_end = cur + timedelta(days=6)
            label = cur.strftime('%m/%d')
            buckets.append((label, max(cur, start_date), min(week_end, end_date)))
            cur += timedelta(days=7)
    priorities = ['P1', 'P2', 'P3', 'P4', 'P5']
    now = timezone.now()
    series = {p: [] for p in priorities}
    totals = {p: {'tickets': 0, 'response_breaches': 0, 'resolution_breaches': 0} for p in priorities}
    for label, b_start, b_end in buckets:
        for p in priorities:
            qs = Ticket.objects.filter(priority__code=p, created_at__date__gte=b_start,
                                       created_at__date__lte=b_end)
            qs = scope_to_organizations(qs, 'organization', organization)
            cnt = qs.count()
            resp_breach = qs.exclude(first_response_due_at__isnull=True).filter(
                Q(first_response_at__gt=F('first_response_due_at'))
                | Q(first_response_at__isnull=True, first_response_due_at__lt=now)).count()
            res_breach = qs.exclude(resolution_due_at__isnull=True).filter(
                closed_at__gt=F('resolution_due_at')).count()
            series[p].append({
                'bucket': label, 'tickets': cnt, 'response_breaches': resp_breach,
                'resolution_breaches': res_breach,
                'response_pct': round((resp_breach / cnt * 100), 1) if cnt else 0.0,
                'resolution_pct': round((res_breach / cnt * 100), 1) if cnt else 0.0,
            })
            totals[p]['tickets'] += cnt
            totals[p]['response_breaches'] += resp_breach
            totals[p]['resolution_breaches'] += res_breach
    for p, t in totals.items():
        t['response_pct'] = round((t['response_breaches'] / t['tickets'] * 100), 1) if t['tickets'] else 0.0
        t['resolution_pct'] = round((t['resolution_breaches'] / t['tickets'] * 100), 1) if t['tickets'] else 0.0
    return {'buckets': [b[0] for b in buckets], 'priorities': priorities, 'series': series,
            'totals_by_priority': totals}


class SLATrendByPriorityTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        cls.a = Organization.objects.create(name='SLA trend A', slug='sla-trend-a')
        cls.b = Organization.objects.create(name='SLA trend B', slug='sla-trend-b')
        cls.c = Organization.objects.create(name='SLA trend C', slug='sla-trend-c')
        prios = list(TicketPriority.objects.filter(code__in=['P1', 'P2', 'P3', 'P4', 'P5']).order_by('code'))
        cls.odd_priority = TicketPriority.objects.create(code='PX', name='Outside the report')
        status = TicketStatus.objects.first()
        common = dict(queue=Queue.objects.first(), ticket_type=TicketType.objects.first(), status=status)
        # Local (America/New_York) midnight of 2026-03-02 (EST, UTC-5) and the
        # day the clocks change (2026-03-08) are inside the range.
        base = datetime(2026, 2, 20, 5, 0, tzinfo=dt_timezone.utc)
        now = timezone.now()
        orgs = [cls.a, cls.b, cls.c]
        i = 0
        for day in range(0, 45):
            for offset in (timedelta(seconds=-1), timedelta(0), timedelta(hours=13)):
                created = base + timedelta(days=day) + offset
                prio = prios[i % 5] if i % 11 else cls.odd_priority
                case = i % 7
                due_r = created + timedelta(hours=1)
                due_x = created + timedelta(hours=8)
                fields = {
                    0: dict(first_response_due_at=due_r, first_response_at=due_r + timedelta(minutes=5),
                            resolution_due_at=due_x, closed_at=due_x + timedelta(hours=1)),
                    1: dict(first_response_due_at=due_r, first_response_at=due_r,           # exactly due: no breach
                            resolution_due_at=due_x, closed_at=due_x),
                    2: dict(first_response_due_at=due_r, first_response_at=None,            # never answered, due past
                            resolution_due_at=due_x, closed_at=None),
                    3: dict(first_response_due_at=now + timedelta(days=3), first_response_at=None,  # due ahead
                            resolution_due_at=None, closed_at=created + timedelta(days=1)),
                    4: dict(first_response_due_at=None, first_response_at=created + timedelta(days=2),
                            resolution_due_at=None, closed_at=None),
                    5: dict(first_response_due_at=due_r, first_response_at=due_r - timedelta(minutes=1),
                            resolution_due_at=due_x, closed_at=due_x - timedelta(minutes=1)),
                    6: dict(first_response_due_at=due_r, first_response_at=due_r + timedelta(days=1),
                            resolution_due_at=due_x, closed_at=due_x + timedelta(seconds=1)),
                }[case]
                t = Ticket.objects.create(organization=orgs[i % 3], subject=f'sla trend {i}', priority=prio,
                                          **common)
                Ticket.objects.filter(pk=t.pk).update(created_at=created, **fields)
                i += 1
        cls.start = date(2026, 2, 21)
        cls.end = date(2026, 4, 3)

    def _compare(self, **kwargs):
        from reports.queries import sla_trend_by_priority
        self.assertEqual(sla_trend_by_priority(self.start, self.end, **kwargs),
                         _reference(self.start, self.end, **kwargs))

    def test_matches_previous_implementation(self):
        for bucket in ('day', 'week', 'month'):
            for org in (None, self.a, self.a.pk, [self.a.pk, self.b.pk], [self.c], []):
                with self.subTest(bucket=bucket, organization=org):
                    self._compare(bucket=bucket, organization=org)

    def test_data_covers_the_cases(self):
        result = _reference(self.start, self.end, bucket='month')
        totals = result['totals_by_priority']
        self.assertGreater(sum(t['tickets'] for t in totals.values()), 100)
        self.assertGreater(sum(t['response_breaches'] for t in totals.values()), 10)
        self.assertGreater(sum(t['resolution_breaches'] for t in totals.values()), 10)

    def test_empty_and_reversed_ranges(self):
        from reports.queries import sla_trend_by_priority
        for bucket in ('day', 'week', 'month'):
            with self.subTest(bucket=bucket):
                self.assertEqual(sla_trend_by_priority(self.end, self.start, bucket=bucket),
                                 _reference(self.end, self.start, bucket=bucket))
                far = date(2030, 1, 1)
                self.assertEqual(sla_trend_by_priority(far, far + timedelta(days=20), bucket=bucket),
                                 _reference(far, far + timedelta(days=20), bucket=bucket))

    def test_one_query_whatever_the_number_of_buckets(self):
        from reports.queries import sla_trend_by_priority
        for bucket in ('day', 'week', 'month'):
            with self.subTest(bucket=bucket):
                with CaptureQueriesContext(connection) as ctx:
                    sla_trend_by_priority(self.start, self.end, bucket=bucket)
                self.assertEqual(len(ctx.captured_queries), 1)
