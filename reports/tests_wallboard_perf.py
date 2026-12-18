"""Phase 153 (153.10, 153.11): wallboard data in a fixed number of queries.

`/reports/wallboard/data/` is polled by every wallboard screen about every
30 seconds. These tests pin

* the exact JSON for every case the six tiles, the recent-ticket ticker and
  the on-shift list distinguish (open / closed, P1 / other, assigned / not,
  overdue / not / exactly due, opened and closed just before and just after
  local midnight, a stale closed stamp on a reopened ticket, a closed status
  without a closed stamp, working hours in another timezone, inactive and
  split working hours) for a superuser, a technician limited to one client and
  a technician limited to the tickets assigned to them; written against the
  code before 153.10 / 153.11 and unchanged since;
* that the six counts are two queries bounded to the rows they count (153.10);
* that the number of queries does not grow with the number of technicians
  (153.11: the profile and working hours were read per technician).
"""
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, staff

# Monday 2026-06-15 12:00 in the install timezone (America/New_York, EDT = UTC-4).
NOW = datetime(2026, 6, 15, 16, 0, 0, tzinfo=dt_timezone.utc)
LOCAL_MIDNIGHT = datetime(2026, 6, 15, 4, 0, 0, tzinfo=dt_timezone.utc)
NEXT_MIDNIGHT = LOCAL_MIDNIGHT + timedelta(days=1)
SECOND = timedelta(seconds=1)
LONG_SUBJECT = 'Server room temperature alarm ' + 'x' * 70


def _utc(*args):
    return datetime(*args, tzinfo=dt_timezone.utc)


class _WallboardFixture(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        from resourcing.models import WorkingHours

        Ticket.objects.all().delete()   # the base fixture's tickets carry real-time stamps

        cls.scoped = staff('wb_scoped', 'tech_l2')
        cls.scoped.profile.client_scope = 'selected'
        cls.scoped.profile.save()
        cls.scoped.profile.scope_organizations.add(cls.a)
        cls.assignee = staff('wb_assigned', 'tech_l2')
        cls.assignee.profile.record_scope = 'assigned'
        cls.assignee.profile.save()

        def tech(username, tz='America/New_York', hours=()):
            u = staff(username, 'tech_l1')
            u.profile.timezone = tz
            u.profile.save()
            for weekday, start, end, active in hours:
                WorkingHours.objects.create(user=u, weekday=weekday, start_time=start,
                                            end_time=end, is_active=active)
            return u

        tech('wb_day', hours=[(0, time(9), time(17), True)])
        tech('wb_tokyo', tz='Asia/Tokyo', hours=[(0, time(9), time(17), True)])   # Tuesday 01:00 there
        tech('wb_edge', hours=[(0, time(12), time(13), True)])                      # starts exactly now
        tech('wb_later', hours=[(0, time(13), time(17), True)])
        tech('wb_inactive_rows', hours=[(0, time(9), time(17), False)])
        tech('wb_tuesday', hours=[(1, time(9), time(17), True)])
        tech('wb_split', hours=[(0, time(8), time(10), True), (0, time(11, 30), time(12, 30), True)])
        tech('wb_bad_tz', tz='Not/AZone', hours=[(0, time(15), time(17), True)])   # UTC 16:00: on shift
        gone = tech('wb_disabled')
        gone.is_active = False
        gone.save()

        st_open = TicketStatus.objects.get(slug='new')
        st_closed = TicketStatus.objects.get(slug='closed')
        p = {c: TicketPriority.objects.get(code=c) for c in ('P1', 'P2', 'P3')}
        common = dict(queue=Queue.objects.first(), ticket_type=TicketType.objects.first())

        def ticket(key, org, status, prio, created, assigned=None, due=None, closed=None, subject=None):
            t = Ticket.objects.create(organization=org, subject=subject or f'wb {key}', status=status,
                                      priority=p[prio], assigned_to=assigned, **common)
            Ticket.objects.filter(pk=t.pk).update(created_at=created, resolution_due_at=due, closed_at=closed,
                                                  status=status, assigned_to=assigned)
            return t

        cls.t = {
            'A1': ticket('A1', cls.a, st_open, 'P1', LOCAL_MIDNIGHT, due=NOW - timedelta(hours=1),
                         subject=LONG_SUBJECT),
            'A2': ticket('A2', cls.a, st_open, 'P3', LOCAL_MIDNIGHT - SECOND, assigned=cls.assignee,
                         due=NOW + timedelta(hours=1)),
            'A3': ticket('A3', cls.a, st_closed, 'P1', _utc(2026, 6, 10, 12), assigned=cls.assignee,
                         due=NOW - timedelta(hours=5), closed=LOCAL_MIDNIGHT),
            'A4': ticket('A4', cls.a, st_closed, 'P3', _utc(2026, 6, 1, 12), closed=LOCAL_MIDNIGHT - SECOND),
            'A5': ticket('A5', cls.a, st_open, 'P3', NEXT_MIDNIGHT - SECOND),
            'A6': ticket('A6', cls.a, st_open, 'P2', _utc(2026, 6, 2, 12), assigned=cls.assignee, due=NOW,
                         closed=_utc(2026, 6, 15, 10)),
            'A7': ticket('A7', cls.a, st_closed, 'P1', _utc(2026, 6, 15, 10)),
            'A8': ticket('A8', cls.a, st_open, 'P1', NEXT_MIDNIGHT),
            'B1': ticket('B1', cls.b, st_open, 'P1', _utc(2026, 6, 15, 12), due=NOW - timedelta(minutes=1)),
            'B2': ticket('B2', cls.b, st_closed, 'P3', _utc(2026, 6, 3, 12), assigned=cls.assignee,
                         closed=_utc(2026, 6, 15, 15)),
        }

    def _data(self, user):
        c = self.login(user)
        with mock.patch('django.utils.timezone.now', return_value=NOW):
            r = c.get(reverse('reports:wallboard_data'))
        self.assertEqual(r.status_code, 200)
        return r.json()


def _tiles(open_total, overdue, unassigned, p1, opened, closed, colors):
    labels = [('Open Tickets', 'fa-ticket'), ('SLA Overdue', 'fa-triangle-exclamation'),
              ('Unassigned', 'fa-circle-question'), ('P1 Open', 'fa-fire'),
              ('Opened Today', 'fa-arrow-up'), ('Closed Today', 'fa-check')]
    values = (open_total, overdue, unassigned, p1, opened, closed)
    return [{'label': lab, 'value': v, 'color': col, 'icon': icon}
            for (lab, icon), v, col in zip(labels, values, list(colors) + ['info', 'success'])]


PRIORITY_COLOR = {'P1': 'danger', 'P2': 'warning', 'P3': 'info'}
ON_SHIFT_BASE = ['r681_root', 'r681_admin', 'r681_owner', 'r681_mgr', 'r681_l1', 'r681_l2', 'r681_l3',
                 'r681_sales', 'wb_scoped', 'wb_assigned']
ON_SHIFT_HOURS = ['wb_day', 'wb_edge', 'wb_split', 'wb_bad_tz']


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WallboardDataCharacterizationTests(_WallboardFixture):
    """The exact wallboard JSON, written against the code before 153.10 / 153.11."""

    def _recent(self, keys, minutes):
        out = []
        for key, mins in zip(keys, minutes):
            t = self.t[key]
            t.refresh_from_db()
            out.append({'ticket_number': t.ticket_number, 'subject': t.subject[:80],
                        'priority': t.priority.code, 'priority_color': PRIORITY_COLOR[t.priority.code],
                        'organization': t.organization.name, 'created_ago_min': mins})
        return out

    def _assert(self, data, tiles, recent):
        self.assertEqual(data['tiles'], tiles)
        self.assertEqual(data['recent_tickets'], recent)
        self.assertEqual(sorted(x['username'] for x in data['techs_on_shift']),
                         sorted(ON_SHIFT_BASE + ON_SHIFT_HOURS))
        self.assertEqual(data['as_of'], '2026-06-15 12:00:00')

    def test_superuser_sees_every_customer(self):
        self._assert(
            self._data(self.su),
            _tiles(6, 2, 4, 3, 4, 2, ['success', 'warning', 'success', 'danger']),
            self._recent(['A8', 'A5', 'B1', 'A7', 'A1'], [-720, -719, 240, 360, 720]))

    def test_technician_limited_to_one_client(self):
        self._assert(
            self._data(self.scoped),
            _tiles(5, 1, 3, 2, 3, 1, ['success', 'warning', 'success', 'warning']),
            self._recent(['A8', 'A5', 'A7', 'A1', 'A2'], [-720, -719, 360, 720, 720]))

    def test_technician_limited_to_assigned_tickets(self):
        self._assert(
            self._data(self.assignee),
            _tiles(2, 0, 0, 0, 0, 2, ['success', 'success', 'success', 'success']),
            self._recent(['A2', 'A3', 'B2', 'A6'], [720, 7440, 17520, 18960]))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WallboardDataQueryTests(_WallboardFixture):

    def _queries(self, user):
        c = self.login(user)
        url = reverse('reports:wallboard_data')
        c.get(url)   # warm per-process caches
        with mock.patch('django.utils.timezone.now', return_value=NOW):
            with CaptureQueriesContext(connection) as ctx:
                r = c.get(url)
        self.assertEqual(r.status_code, 200)
        return [q['sql'].replace('`', '"') for q in ctx.captured_queries]

    def test_six_counts_in_two_bounded_queries(self):
        # 153.10: was six COUNT queries over every ticket. Now one over the
        # open tickets and one over the tickets created or closed today, by
        # an instant range (no per-row timezone cast).
        for user in (self.su, self.scoped, self.assignee):
            with self.subTest(user=user.username):
                counts = [s for s in self._queries(user) if 'COUNT(' in s.upper() and '"psa_native_tickets"' in s]
                self.assertEqual(len(counts), 2, counts)
                # the open filter: SQLite writes NOT "x", MariaDB "x" = 0
                self.assertTrue(any(f in counts[0] for f in (
                    'NOT "psa_ticket_statuses"."is_terminal"', '"psa_ticket_statuses"."is_terminal" = 0')),
                    counts[0])
                self.assertIn('"psa_native_tickets"."closed_at" >=', counts[1])
                for sql in counts:
                    self.assertNotIn('cast_date', sql)

    def test_queries_do_not_grow_with_technicians(self):
        # 153.11: the profile and the working hours were read per technician.
        from resourcing.models import WorkingHours
        small = len(self._queries(self.scoped))
        for i in range(12):
            u = staff(f'wb_more_{i}', 'tech_l1')
            if i % 2:
                WorkingHours.objects.create(user=u, weekday=0, start_time=time(9), end_time=time(17))
        large = len(self._queries(self.scoped))
        self.assertEqual(small, large)


class LocalDayBoundsTests(SimpleTestCase):
    """The range used for "opened / closed today" selects exactly the instants
    whose local date is that day, also on daylight-saving days and in zones
    whose clocks change at midnight (153.10)."""

    CASES = [
        ('America/New_York', date(2026, 3, 8)), ('America/New_York', date(2026, 11, 1)),
        ('America/New_York', date(2026, 6, 15)), ('Europe/Berlin', date(2026, 3, 29)),
        ('America/Santiago', date(2026, 4, 5)), ('America/Santiago', date(2026, 9, 6)),
        ('America/Havana', date(2026, 3, 8)), ('America/Havana', date(2026, 11, 1)),
        ('Asia/Beirut', date(2026, 3, 29)), ('Australia/Lord_Howe', date(2026, 4, 5)),
        ('Pacific/Apia', date(2011, 12, 30)),     # a calendar day skipped entirely
        ('UTC', date(2026, 1, 1)), ('Asia/Kolkata', date(2026, 1, 1)),
    ]

    def test_bounds_match_the_local_date(self):
        import zoneinfo
        from django.utils import timezone as dj_tz
        from reports.views import _local_day_bounds
        for name, day in self.CASES:
            tz = zoneinfo.ZoneInfo(name)
            with self.subTest(zone=name, day=day):
                bounds = _local_day_bounds(day, tz)
                t0 = datetime.combine(day - timedelta(days=1), time.min, tzinfo=dt_timezone.utc)
                instants = [t0 + timedelta(minutes=15 * k) for k in range(4 * 24 * 3)]
                if bounds:
                    instants += [b + d for b in bounds for d in (-timedelta(microseconds=1), timedelta(0))]
                for t in instants:
                    on_day = dj_tz.localtime(t, tz).date() == day
                    if bounds is None:
                        continue    # the caller falls back to the date lookup
                    self.assertEqual(bounds[0] <= t < bounds[1], on_day, (name, day, t))


class TicketDateIndexPlanTests(SimpleTestCase):
    """153.14: the wallboard ticker / ticket list order and the closed-today
    range are served by the psa 0118 indexes (SQLite plans; on MariaDB the same
    single-column B-tree indexes exist)."""
    databases = {'default'}

    def _plan(self, qs):
        if connection.vendor != 'sqlite':
            self.skipTest('EXPLAIN QUERY PLAN text is SQLite-specific')
        sql, params = qs.query.sql_with_params()
        with connection.cursor() as cur:
            cur.execute('EXPLAIN QUERY PLAN ' + sql, params)
            return ' | '.join(str(r[-1]) for r in cur.fetchall())

    def test_indexes_exist(self):
        from psa.models import Ticket
        names = {i.name for i in Ticket._meta.indexes}
        self.assertTrue({'psa_ticket_created_at_idx', 'psa_ticket_closed_at_idx'} <= names)

    def test_newest_first_uses_the_created_at_index(self):
        from psa.models import Ticket
        plan = self._plan(Ticket.objects.order_by('-created_at').values_list('pk', flat=True)[:5])
        self.assertIn('psa_ticket_created_at_idx', plan)
        self.assertNotIn('TEMP B-TREE', plan)

    def test_closed_range_uses_the_closed_at_index(self):
        from psa.models import Ticket
        plan = self._plan(Ticket.objects.filter(closed_at__gte=NOW, closed_at__lt=NOW + timedelta(days=1))
                          .values_list('pk', flat=True))
        self.assertIn('psa_ticket_closed_at_idx', plan)


class OpenTicketCountPlanTests(TestCase):
    """153.14 follow-up: a customer's open tickets (closed_at IS NULL) are read
    through the customer index, not the closed_at index, on a database that has
    statistics (Settings -> optimize runs ANALYZE).

    With a full closed_at index SQLite chose it for IS NULL: sqlite_stat1 keeps the
    average rows per key, and unique close timestamps make that 2 however many
    tickets are open. Measured on the 10,000-ticket benchmark copy: 0.31 -> 6.2 ms per
    count (scoped dashboard SQL 5.7 -> 27.8 ms); with 90 % of tickets closed and a
    fresh ANALYZE still 3.4 ms. The index is partial (closed_at IS NOT NULL): the
    closed-today range uses it, IS NULL cannot."""

    def test_open_tickets_of_a_customer_use_the_customer_index(self):
        if connection.vendor != 'sqlite':
            self.skipTest('sqlite_stat1 and EXPLAIN QUERY PLAN are SQLite-specific')
        from psa.models import Ticket
        table = Ticket._meta.db_table
        with connection.cursor() as cur:
            cur.execute(f'PRAGMA index_list("{table}")')
            names = [row[1] for row in cur.fetchall()]
            org_idx = None
            for name in names:
                cur.execute(f'PRAGMA index_info("{name}")')
                if [r[2] for r in cur.fetchall()] == ['organization_id']:
                    org_idx = name
            self.assertIsNotNone(org_idx)
            cur.execute('ANALYZE sqlite_schema')          # creates sqlite_stat1 when missing
            cur.execute('DELETE FROM sqlite_stat1 WHERE tbl = %s', [table])
            cur.executemany('INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES (%s, %s, %s)', [
                (table, org_idx, '10000 400'),                       # 25 customers
                (table, 'psa_ticket_closed_at_idx', '10000 2'),      # what ANALYZE records
                (table, 'psa_ticket_created_at_idx', '10000 2'),
            ])
            cur.execute('ANALYZE sqlite_schema')          # reload the statistics
            qs = Ticket.objects.filter(organization_id=1, closed_at__isnull=True).values_list('pk', flat=True)
            sql, params = qs.query.sql_with_params()
            cur.execute('EXPLAIN QUERY PLAN ' + sql, params)
            plan = ' | '.join(str(r[-1]) for r in cur.fetchall())
            closed = Ticket.objects.filter(closed_at__gte=NOW, closed_at__lt=NOW + timedelta(days=1))
            sql, params = closed.values_list('pk', flat=True).query.sql_with_params()
            cur.execute('EXPLAIN QUERY PLAN ' + sql, params)
            closed_plan = ' | '.join(str(r[-1]) for r in cur.fetchall())
        self.assertNotIn('psa_ticket_closed_at_idx', plan)
        self.assertIn('(organization_id=?)', plan)          # an index led by the customer
        self.assertIn('psa_ticket_closed_at_idx', closed_plan)
