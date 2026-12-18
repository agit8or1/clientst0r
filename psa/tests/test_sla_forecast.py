"""Roadmap 93.8 — SLA at-risk forecast from queue load (psa/sla_forecast.py).

Pins: a heavy queue flags a ticket that a light queue does not; the working
time left is counted on the ticket's SLA calendar; expected handling time comes
from logged time on recently resolved tickets and falls back to one hour; the
fixed two-hour at-risk state is unchanged; the ticket list (filter, SLA chip,
row badge) and the dispatch console tab show only tickets in the viewer's
scope; and the forecast costs a constant number of queries.
"""
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from psa import sla_calendar, sla_forecast
from psa.models import (
    Queue, SLACalendar, Ticket, TicketPriority, TicketStatus, TicketTimeEntry, TicketType,
)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed

NY = ZoneInfo('America/New_York')
H = timedelta(hours=1)
EIGHT_FIVE = {str(d): [['09:00', '17:00']] for d in range(5)}


def ny(*args):
    return datetime(*args, tzinfo=NY)


class _Fixture(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.alpha = Organization.objects.create(name='Forecast Alpha', slug='fc-alpha')
        cls.bravo = Organization.objects.create(name='Forecast Bravo', slug='fc-bravo')
        for org in (cls.alpha, cls.bravo):
            _enable_psa_for(org)
        cls.open = TicketStatus.objects.create(name='Working 93.8', slug='fc-open')
        cls.waiting = TicketStatus.objects.create(name='Waiting 93.8', slug='fc-wait', pauses_sla=True)
        cls.done = TicketStatus.objects.create(name='Resolved 93.8', slug='fc-done', is_terminal=True)
        cls.normal = TicketPriority.objects.create(code='F3', name='Normal 93.8', sort_order=97)
        cls.urgent = TicketPriority.objects.create(code='F1', name='Urgent 93.8', sort_order=96)
        cls.office = SLACalendar.objects.create(name='Office 8x5 93.8', time_zone='America/New_York',
                                                weekly_hours=EIGHT_FIVE)
        cls.busy = _make_msp_tech(User.objects.create_user('fc_busy', 'b@msp.test', 'pw-fc-123'))
        cls.idle = _make_msp_tech(User.objects.create_user('fc_idle', 'i@msp.test', 'pw-fc-123'))
        cls.su = User.objects.create_superuser('fc_su', 'su@msp.test', 'pw-fc-123')

    def setUp(self):
        sla_calendar.clear_cache()
        sla_forecast.clear_cache()
        self.addCleanup(sla_forecast.clear_cache)

    def ticket(self, due, *, assignee=None, org=None, priority=None, status=None, calendar=None,
               first_response_due=None, subject='Forecast ticket'):
        t = Ticket.objects.create(organization=org or self.alpha, subject=subject,
                                  status=status or self.open, priority=priority or self.normal,
                                  queue=Queue.objects.first(), ticket_type=TicketType.objects.first(),
                                  assigned_to=assignee)
        Ticket.objects.filter(pk=t.pk).update(
            resolution_due_at=due, first_response_due_at=first_response_due,
            first_response_at=None if first_response_due else due - 10 * H if due else None,
            sla_calendar=calendar)
        t.refresh_from_db()
        return t

    def queue_of(self, user, n, now, *, start=H, **kw):
        """`n` tickets for `user`, due one after another from now + `start`."""
        return [self.ticket(now + start + i * timedelta(minutes=10), assignee=user, **kw) for i in range(n)]

    def history(self, minutes, *, priority=None, n=3):
        """`n` tickets resolved recently with `minutes` of logged time each."""
        now = timezone.now()
        for _ in range(n):
            t = Ticket.objects.create(organization=self.alpha, subject='Done before', status=self.done,
                                      priority=priority or self.normal, queue=Queue.objects.first(),
                                      ticket_type=TicketType.objects.first())
            Ticket.objects.filter(pk=t.pk).update(resolved_at=now - 2 * H, closed_at=now - 2 * H)
            TicketTimeEntry.objects.create(ticket=t, user=self.su, started_at=now - 5 * H,
                                           ended_at=now - 5 * H + timedelta(minutes=minutes))
        sla_forecast.clear_cache()


class ForecastRuleTests(_Fixture):

    def test_heavy_queue_flags_and_light_queue_does_not(self):
        now = timezone.now()
        self.queue_of(self.busy, 5, now)           # 5 h of work due before the target
        heavy = self.ticket(now + 4 * H, assignee=self.busy)
        self.queue_of(self.idle, 1, now)           # 1 h
        light = self.ticket(now + 4 * H, assignee=self.idle)
        fc = sla_forecast.forecast(now=now)
        self.assertIn(heavy.pk, fc)
        self.assertNotIn(light.pk, fc)
        f = fc[heavy.pk]
        self.assertEqual(f.ahead, 5 * H)
        self.assertEqual(f.ahead_count, 5)
        self.assertEqual(f.own, H)
        self.assertIn('About 5h of queued work ahead (5 tickets)', f.explanation)
        self.assertIn('4h working time left', f.explanation)

    def test_no_history_falls_back_to_the_default(self):
        self.assertEqual(sla_forecast.handling_times(), {None: sla_forecast.DEFAULT_HANDLING})
        self.assertEqual(sla_forecast.DEFAULT_HANDLING, H)

    def test_history_median_per_priority_with_fallback(self):
        self.history(30, priority=self.normal)
        self.history(240, priority=self.urgent, n=2)  # too few samples: overall median
        times = sla_forecast.handling_times()
        self.assertEqual(times[self.normal.pk], timedelta(minutes=30))
        self.assertNotIn(self.urgent.pk, times)
        self.assertEqual(times[None], timedelta(minutes=30))  # median of 30,30,30,240,240
        # With half-hour tickets the same queue of five is no longer a risk.
        now = timezone.now()
        self.queue_of(self.busy, 5, now)
        target = self.ticket(now + 4 * H, assignee=self.busy)
        self.assertNotIn(target.pk, sla_forecast.forecast(now=now))

    def test_working_hours_calendar_is_respected(self):
        # Friday 15:00 New York; due Monday 11:00 = 68 wall hours but only
        # 2 h Friday + 2 h Monday = 4 working hours on the 8×5 calendar.
        now = ny(2026, 1, 16, 15)
        due = ny(2026, 1, 19, 11)
        for i in range(5):
            self.ticket(due - timedelta(minutes=10 * (i + 1)), assignee=self.busy, calendar=self.office)
        on_calendar = self.ticket(due, assignee=self.busy, calendar=self.office)
        fc = sla_forecast.forecast(now=now)
        self.assertIn(on_calendar.pk, fc)
        self.assertEqual(fc[on_calendar.pk].left, 4 * H)
        # The same queue on the wall clock has 68 hours: no risk.
        Ticket.objects.filter(assigned_to=self.busy).update(sla_calendar=None)
        self.assertNotIn(on_calendar.pk, sla_forecast.forecast(now=now))

    def test_two_hour_window_is_unchanged_and_not_doubled(self):
        from psa.my_work import annotate_activity, sla_bucket_of
        now = timezone.now()
        self.queue_of(self.busy, 1, now, start=timedelta(minutes=10))
        soon = self.ticket(now + 90 * timedelta(minutes=1), assignee=self.busy)
        self.assertNotIn(soon.pk, sla_forecast.forecast(now=now))
        self.assertEqual(sla_bucket_of(annotate_activity(Ticket.objects.filter(pk=soon.pk)).get(), now),
                         'at_risk')

    def test_unassigned_paused_and_first_response(self):
        now = timezone.now()
        self.assertNotIn(self.ticket(now + 3 * H).pk, sla_forecast.forecast(now=now))  # no queue: skipped
        # Paused tickets are not work ahead.
        for _ in range(5):
            self.ticket(now + H, assignee=self.busy, status=self.waiting)
        target = self.ticket(now + 4 * H, assignee=self.busy)
        self.assertNotIn(target.pk, sla_forecast.forecast(now=now))
        # A first response needs only the work ahead: 3 h ahead, 3.5 h left.
        self.queue_of(self.idle, 3, now)
        reply = self.ticket(now + 10 * H, assignee=self.idle, first_response_due=now + 3.5 * H)
        self.assertNotIn(reply.pk, sla_forecast.forecast(now=now))
        self.ticket(now + 2 * H, assignee=self.idle)  # one more ahead: 4 h > 3.5 h
        fc = sla_forecast.forecast(now=now)
        self.assertIn(reply.pk, fc)
        self.assertEqual(fc[reply.pk].own, timedelta(0))
        self.assertIn('first response deadline', fc[reply.pk].explanation)

    def test_one_query_whatever_the_queue_size(self):
        now = timezone.now()
        sla_forecast.handling_times()
        self.queue_of(self.busy, 2, now)
        with CaptureQueriesContext(connection) as few:
            sla_forecast.forecast(now=now)
        self.queue_of(self.busy, 12, now)
        self.queue_of(self.idle, 6, now)
        with CaptureQueriesContext(connection) as many:
            sla_forecast.forecast(now=now)
        self.assertEqual(len(few), 1)
        self.assertEqual(len(many), 1)


class ForecastQueryTests(_Fixture):
    """The forecast reads every open assigned ticket and orders each queue in
    Python, so its query carries no ORDER BY. With Ticket's default ordering
    (-created_at) SQLite walked every ticket through the created_at index (psa 0118)
    to skip the sort: 3.6 -> 27 ms on the 10,000-ticket benchmark copy for a
    query that returned no row (dispatch board; RESULTS.md, DB-013)."""

    def test_forecast_query_is_not_ordered(self):
        now = timezone.now()
        self.queue_of(self.busy, 2, now)
        with CaptureQueriesContext(connection) as ctx:
            sla_forecast.forecast([self.busy.pk, self.idle.pk], now=now)
        ticket_reads = [s for s in (q['sql'].replace('`', '"') for q in ctx.captured_queries)
                        if 'FROM "psa_native_tickets"' in s and '"resolution_due_at"' in s]
        self.assertTrue(ticket_reads)
        for sql in ticket_reads:
            self.assertNotIn('ORDER BY', sql)

    def test_order_of_rows_does_not_change_the_forecast(self):
        now = timezone.now()
        self.queue_of(self.busy, 5, now)
        heavy = self.ticket(now + 4 * H, assignee=self.busy)
        expected = sla_forecast.forecast(now=now)
        from django.db.models.query import QuerySet
        original = QuerySet.values_list

        def reversed_rows(qs, *fields, **kw):
            return original(qs.order_by('created_at'), *fields, **kw)
        with mock.patch.object(QuerySet, 'values_list', reversed_rows):
            sla_forecast.clear_cache()
            again = sla_forecast.forecast(now=now)
        self.assertIn(heavy.pk, expected)
        self.assertEqual({k: (v.ahead, v.ahead_count, v.own, v.which) for k, v in expected.items()},
                         {k: (v.ahead, v.ahead_count, v.own, v.which) for k, v in again.items()})


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ForecastSurfaceTests(_Fixture):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.scoped = _make_msp_tech(User.objects.create_user('fc_scoped', 's@msp.test', 'pw-fc-123'))
        cls.scoped.profile.client_scope = 'selected'
        cls.scoped.profile.save()
        cls.charlie = Organization.objects.create(name='Forecast Charlie', slug='fc-charlie')
        _enable_psa_for(cls.charlie)
        cls.scoped.profile.scope_organizations.set([cls.alpha, cls.charlie])

    def setUp(self):
        super().setUp()
        now = timezone.now()
        self.queue_of(self.busy, 5, now)
        self.flag_alpha = self.ticket(now + 4 * H, assignee=self.busy, subject='Alpha queued behind five')
        self.flag_bravo = self.ticket(now + 4 * H + timedelta(minutes=1), assignee=self.busy,
                                      org=self.bravo, subject='Bravo queued behind six')
        self.calm = self.ticket(now + 4 * H, assignee=self.idle, subject='Calm ticket for idle tech')

    def login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['global_view_mode'] = True
        s.pop('current_organization_id', None)
        s.save()
        return c

    def test_ticket_list_filter_chip_and_badge(self):
        c = self.login(self.su)
        r = c.get(reverse('psa:ticket_list') + '?sla=forecast_risk')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.flag_alpha.subject)
        self.assertContains(r, self.flag_bravo.subject)
        self.assertNotContains(r, self.calm.subject)
        self.assertContains(r, 'Forecast at risk')
        # The SLA view: its chip, and the badge with the reason on the rows.
        r = c.get(reverse('psa:ticket_list') + '?view=sla')
        self.assertContains(r, 'sla=forecast_risk')
        self.assertContains(r, 'tw-sla-forecast')
        self.assertContains(r, 'of queued work ahead')
        self.assertEqual(r.context['sla_counts']['forecast_risk'], 2)
        # The fixed at-risk filter does not pick them up.
        r = c.get(reverse('psa:ticket_list') + '?sla=at_risk')
        self.assertNotContains(r, self.flag_alpha.subject)

    def test_scope_is_unchanged(self):
        with mock.patch('psa.views.get_request_organization', return_value=None):
            c = self.login(self.scoped)
            r = c.get(reverse('psa:ticket_list') + '?sla=forecast_risk')
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, self.flag_alpha.subject)
            self.assertNotContains(r, self.flag_bravo.subject)
            self.assertNotContains(r, self.flag_bravo.ticket_number)
            r = c.get('/psa/dispatch/')
            self.assertEqual(r.status_code, 200)
            self.assertNotContains(r, self.flag_bravo.subject)

    def test_dispatch_forecast_tab(self):
        with mock.patch('psa.views.get_request_organization', return_value=None):
            r = self.login(self.su).get('/psa/dispatch/')
        self.assertEqual(r.status_code, 200)
        tabs = {t['key']: t for t in r.context['queue_tabs']}
        self.assertEqual(tabs['sla_forecast']['label'], 'Forecast at risk')
        self.assertEqual(tabs['sla_forecast']['count'], 2)
        self.assertEqual(tabs['sla_risk']['count'], 5)  # the two-hour window: the five due first
        tabs_of = {t.pk: t.queue_tabs.split() for t in r.context['queue_tickets']}
        forecast = {pk for pk, keys in tabs_of.items() if 'sla_forecast' in keys}
        self.assertEqual(forecast, {self.flag_alpha.pk, self.flag_bravo.pk})
        self.assertNotIn('sla_risk', tabs_of[self.flag_alpha.pk])
        self.assertContains(r, 'forecast at risk')
        self.assertContains(r, 'of queued work ahead')

    def test_ticket_list_queries_do_not_grow_with_the_queue(self):
        c = self.login(self.su)
        path = reverse('psa:ticket_list') + '?view=sla&sla=forecast_risk'
        c.get(path)
        with CaptureQueriesContext(connection) as few:
            c.get(path)
        now = timezone.now()
        self.queue_of(self.busy, 10, now)
        self.queue_of(self.idle, 10, now)
        c.get(path)
        with CaptureQueriesContext(connection) as many:
            c.get(path)
        self.assertEqual(len(few), len(many))
