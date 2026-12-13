"""Roadmap 93.1, 93.2, 93.5 — SLA clocks on working-hours calendars.

Fixed datetimes throughout (America/New_York unless stated). 2026 DST: clocks
go forward on Sunday 8 March and back on Sunday 1 November.

Calendar used by most tests: Mon–Fri 09:00–17:00 New York ("8×5").
"""
from datetime import date, datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from psa import sla, sla_calendar
from psa.models import (
    Contract, ContractSLACoverage, CustomerSLACalendar, Queue, SLACalendar, Ticket, TicketPriority,
    TicketStatus, TicketType,
)
from psa.sla_calendar import WorkingTime, normalize_weekly, weekly_errors
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed
from resourcing.models import Holiday

NY = ZoneInfo('America/New_York')
UTC = dt_timezone.utc
EIGHT_FIVE = {str(d): [['09:00', '17:00']] for d in range(5)}
H = timedelta(hours=1)


def ny(*args):
    return datetime(*args, tzinfo=NY)


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def eight_five(**kw):
    return WorkingTime(tz=NY, weekly=normalize_weekly(EIGHT_FIVE), **kw)


class WorkingTimeArithmeticTests(SimpleTestCase):
    """The pure calendar arithmetic (psa.sla_calendar.WorkingTime)."""

    def test_weekend_is_skipped(self):
        # Friday 16:00 + 4 working hours = 1 h Friday + 3 h Monday.
        self.assertEqual(eight_five().add(ny(2026, 1, 16, 16), 4 * H), ny(2026, 1, 19, 12))

    def test_created_outside_working_hours_starts_when_work_starts(self):
        wt = eight_five()
        self.assertEqual(wt.add(ny(2026, 1, 17, 10), H), ny(2026, 1, 19, 10))  # Saturday
        self.assertEqual(wt.add(ny(2026, 1, 19, 6, 30), H), ny(2026, 1, 19, 10))  # Monday before 9
        self.assertEqual(wt.add(ny(2026, 1, 19, 20), H), ny(2026, 1, 20, 10))  # Monday evening

    def test_deadline_that_fills_a_window_lands_on_its_end(self):
        self.assertEqual(eight_five().add(ny(2026, 1, 16, 16), H), ny(2026, 1, 16, 17))

    def test_dst_spring_forward(self):
        # Friday 6 March 16:00 EST (21:00 UTC); clocks go forward on Sunday.
        # 1 h Friday + 3 h Monday = Monday 12:00 EDT = 16:00 UTC (not 17:00).
        due = eight_five().add(ny(2026, 3, 6, 16), 4 * H)
        self.assertEqual(due, utc(2026, 3, 9, 16))
        self.assertEqual(due.astimezone(NY).hour, 12)

    def test_dst_fall_back(self):
        # Friday 30 October 16:00 EDT (20:00 UTC); clocks go back on Sunday.
        # Monday 2 November 12:00 EST = 17:00 UTC.
        due = eight_five().add(ny(2026, 10, 30, 16), 4 * H)
        self.assertEqual(due, utc(2026, 11, 2, 17))
        self.assertEqual(due.astimezone(NY).hour, 12)

    def test_dst_working_day_keeps_its_length(self):
        wt = eight_five()
        self.assertEqual(wt.between(ny(2026, 3, 9, 0), ny(2026, 3, 10, 0)), 8 * H)
        self.assertEqual(wt.between(ny(2026, 11, 2, 0), ny(2026, 11, 3, 0)), 8 * H)

    def test_dst_whole_day_window_counts_real_time(self):
        every_day = WorkingTime(tz=NY, weekly=normalize_weekly(
            {str(d): [['00:00', '24:00']] for d in range(7)}))
        self.assertEqual(every_day.between(ny(2026, 3, 8, 0), ny(2026, 3, 9, 0)), 23 * H)
        self.assertEqual(every_day.between(ny(2026, 11, 1, 0), ny(2026, 11, 2, 0)), 25 * H)
        # 24 hours of clock from Saturday noon EST ends Sunday 13:00 EDT.
        self.assertEqual(every_day.add(ny(2026, 3, 7, 12), 24 * H).astimezone(NY).replace(tzinfo=None),
                         datetime(2026, 3, 8, 13))

    def test_around_the_clock_across_dst(self):
        wt = WorkingTime(tz=NY, always_open=True)
        start = ny(2026, 10, 31, 12)  # EDT
        due = wt.add(start, 24 * H)
        self.assertEqual(due - start, 24 * H)
        self.assertEqual(due.astimezone(NY).hour, 11)  # an hour "earlier" on the wall clock

    def test_holiday_is_skipped(self):
        wt = eight_five(holidays=frozenset({date(2026, 1, 19)}))
        self.assertEqual(wt.add(ny(2026, 1, 16, 16), 4 * H), ny(2026, 1, 20, 12))
        self.assertFalse(wt.is_working(ny(2026, 1, 19, 10)))

    def test_recurring_holiday(self):
        wt = eight_five(recurring=frozenset({(12, 25)}))
        # Thursday 24 Dec 2026 16:00 + 2 h = 1 h Thu, (Fri 25th holiday), 1 h Mon 28th.
        self.assertEqual(wt.add(ny(2026, 12, 24, 16), 2 * H), ny(2026, 12, 28, 10))

    def test_between_counts_only_working_time(self):
        wt = eight_five()
        self.assertEqual(wt.between(ny(2026, 1, 16, 16), ny(2026, 1, 19, 10)), 2 * H)
        self.assertEqual(wt.between(ny(2026, 1, 16, 18), ny(2026, 1, 19, 8)), timedelta(0))
        self.assertEqual(wt.between(ny(2026, 1, 19, 10), ny(2026, 1, 16, 16)), timedelta(0))

    def test_add_and_between_agree(self):
        wt = eight_five(holidays=frozenset({date(2026, 3, 10)}))
        start = ny(2026, 3, 5, 13, 17)
        for minutes in (1, 59, 60, 240, 481, 2880, 10000):
            due = wt.add(start, timedelta(minutes=minutes))
            self.assertEqual(wt.between(start, due), timedelta(minutes=minutes), minutes)

    def test_no_working_hours_runs_around_the_clock(self):
        wt = WorkingTime(tz=NY, weekly={})
        self.assertEqual(wt.add(ny(2026, 1, 17, 10), H), ny(2026, 1, 17, 11))

    def test_weekly_validation(self):
        self.assertEqual(weekly_errors(EIGHT_FIVE), [])
        self.assertTrue(weekly_errors({'0': [['17:00', '09:00']]}))
        self.assertTrue(weekly_errors({'0': [['09:00', '12:00'], ['11:00', '13:00']]}))
        self.assertTrue(weekly_errors({'0': [['9am', '5pm']]}))
        self.assertTrue(weekly_errors({'9': [['09:00', '17:00']]}))
        self.assertEqual(weekly_errors({'0': [['00:00', '24:00']]}), [])

    def test_summary(self):
        self.assertEqual(sla_calendar.weekly_summary(EIGHT_FIVE), 'Mon–Fri 09:00–17:00')


class _CalendarFixture(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Calendar Co', slug='calendar-co')
        cls.open = TicketStatus.objects.create(name='Working 93.2', slug='c932-open')
        cls.waiting = TicketStatus.objects.create(name='Waiting 93.2', slug='c932-wait', pauses_sla=True)
        cls.done = TicketStatus.objects.create(name='Resolved 93.2', slug='c932-done', is_terminal=True)
        cls.normal = TicketPriority.objects.create(code='C3', name='Normal 93.2', sort_order=95,
                                                   response_target_minutes=60, resolution_target_minutes=480)
        cls.urgent = TicketPriority.objects.create(code='C1', name='Urgent 93.2', sort_order=94,
                                                   response_target_minutes=30, resolution_target_minutes=240)
        cls.office = SLACalendar.objects.create(name='Office 8x5', time_zone='America/New_York',
                                                weekly_hours=EIGHT_FIVE)
        cls.always = SLACalendar.objects.create(name='Always 24x7', time_zone='America/New_York',
                                                always_open=True)

    def setUp(self):
        sla_calendar.clear_cache()

    def ticket(self, created, priority=None, status=None, org=None):
        """A ticket created at the fixed moment `created`, due dates computed
        as on create."""
        t = Ticket.objects.create(organization=org or self.org, subject='Printer down',
                                  status=status or self.open, priority=priority or self.normal,
                                  queue=Queue.objects.first(), ticket_type=TicketType.objects.first())
        Ticket.objects.filter(pk=t.pk).update(created_at=created)
        t.refresh_from_db()
        sla.apply_due_dates(t)
        t.refresh_from_db()
        return t

    def set_customer_calendar(self, cal, org=None):
        CustomerSLACalendar.objects.update_or_create(organization=org or self.org, defaults={'calendar': cal})

    def contract(self, **kw):
        return Contract.objects.create(organization=self.org, client_org=self.org, name=kw.pop('name', 'MSA'),
                                       status='active', start_date=date(2020, 1, 1), **kw)


class CalendarPrecedenceTests(_CalendarFixture):
    """93.1: contract coverage > contract > customer > parent > install default."""

    def test_no_calendar_runs_around_the_clock_as_before(self):
        t = self.ticket(ny(2026, 1, 16, 16))
        self.assertIsNone(t.sla_calendar_id)
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 16, 16) + 8 * H)
        self.assertEqual(t.sla_calendar_source, '')

    def test_install_default(self):
        self.office.is_default = True
        self.office.save()
        t = self.ticket(ny(2026, 1, 16, 16))
        self.assertEqual(t.sla_calendar_id, self.office.pk)
        self.assertEqual(t.sla_calendar_source, 'Install default')
        self.assertEqual(t.first_response_due_at, ny(2026, 1, 16, 17))
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 19, 16))  # 1 h Fri + 7 h Mon

    def test_only_one_default(self):
        self.office.is_default = True
        self.office.save()
        self.always.is_default = True
        self.always.save()
        self.assertEqual(list(SLACalendar.objects.filter(is_default=True)), [self.always])

    def test_customer_beats_default_and_parent_inherits(self):
        self.always.is_default = True
        self.always.save()
        child = Organization.objects.create(name='Calendar Child', slug='calendar-child', parent=self.org)
        self.set_customer_calendar(self.office)
        t = self.ticket(ny(2026, 1, 16, 16))
        self.assertEqual((t.sla_calendar_id, t.sla_calendar_source),
                         (self.office.pk, 'Customer "Calendar Co"'))
        c = self.ticket(ny(2026, 1, 16, 16), org=child)
        self.assertEqual((c.sla_calendar_id, c.sla_calendar_source),
                         (self.office.pk, 'Parent customer "Calendar Co"'))

    def test_contract_beats_customer(self):
        self.set_customer_calendar(self.always)
        self.contract(sla_calendar=self.office)
        t = self.ticket(ny(2026, 1, 16, 16))
        self.assertEqual((t.sla_calendar_id, t.sla_calendar_source), (self.office.pk, 'Contract "MSA"'))

    def test_priority_coverage_beats_contract_calendar(self):
        """93.5: 8×5 for normal work, 24×7 for the urgent priority."""
        c = self.contract(sla_calendar=self.office)
        ContractSLACoverage.objects.create(contract=c, priority=self.urgent, calendar=self.always)
        normal = self.ticket(ny(2026, 1, 16, 16))
        urgent = self.ticket(ny(2026, 1, 16, 16), priority=self.urgent)
        self.assertEqual(normal.sla_calendar_id, self.office.pk)
        self.assertEqual(urgent.sla_calendar_id, self.always.pk)
        self.assertEqual(urgent.sla_calendar_source, 'Contract "MSA", coverage for C1')
        self.assertEqual(urgent.resolution_due_at, ny(2026, 1, 16, 20))  # 4 h straight through

    def test_ticket_created_outside_working_hours(self):
        self.set_customer_calendar(self.office)
        t = self.ticket(ny(2026, 1, 17, 22))  # Saturday night
        self.assertEqual(t.first_response_due_at, ny(2026, 1, 19, 10))
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 19, 17))


class CalendarClockTests(_CalendarFixture):
    """93.2: DST, holidays, pause/resume, reopen and priority change."""

    def setUp(self):
        super().setUp()
        self.set_customer_calendar(self.office)

    def test_dst_spring_and_fall_on_a_ticket(self):
        t = self.ticket(ny(2026, 3, 6, 16))
        self.assertEqual(t.resolution_due_at, utc(2026, 3, 9, 20))   # Monday 16:00 EDT
        t = self.ticket(ny(2026, 10, 30, 16))
        self.assertEqual(t.resolution_due_at, utc(2026, 11, 2, 21))  # Monday 16:00 EST

    def test_customer_holiday_and_shared_holiday(self):
        Holiday.objects.create(name='Shared', date=date(2026, 1, 19))
        Holiday.objects.create(name='Customer day', date=date(2026, 1, 20), organization=self.org)
        t = self.ticket(ny(2026, 1, 16, 16))
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 21, 16))  # skips Mon and Tue
        other = Organization.objects.create(name='Other Co', slug='other-co-932')
        self.set_customer_calendar(self.office, org=other)
        o = self.ticket(ny(2026, 1, 16, 16), org=other)
        self.assertEqual(o.resolution_due_at, ny(2026, 1, 20, 16))  # only the shared one

    def test_calendar_own_holiday_and_opt_out_of_shared(self):
        Holiday.objects.create(name='Office only', date=date(2026, 1, 19), calendar=self.office)
        Holiday.objects.create(name='Shared', date=date(2026, 1, 20))
        self.office.observe_shared_holidays = False
        self.office.save()
        t = self.ticket(ny(2026, 1, 16, 16))
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 20, 16))  # own holiday skipped, shared not
        # A calendar's own holiday is not a day off for capacity planning.
        self.assertFalse(Holiday.is_holiday(date(2026, 1, 19)))

    def test_pause_and_resume_in_working_time(self):
        t = self.ticket(ny(2026, 1, 16, 9))      # due Fri 10:00 / Fri 17:00
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 16, 17))
        sla.pause_sla(t, now=ny(2026, 1, 16, 16))
        credited = sla.resume_sla(t, now=ny(2026, 1, 19, 10))  # 2 working hours paused
        t.refresh_from_db()
        self.assertEqual(credited, (ny(2026, 1, 19, 10) - ny(2026, 1, 16, 16)).total_seconds() // 60)
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 19, 11))  # 1 h left at 16:00 Fri
        self.assertEqual(len(t.sla_pause_log), 1)

    def test_pause_spanning_only_non_working_time_moves_nothing(self):
        t = self.ticket(ny(2026, 1, 16, 9))
        sla.pause_sla(t, now=ny(2026, 1, 16, 18))
        sla.resume_sla(t, now=ny(2026, 1, 19, 8))
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 16, 17))

    def test_recompute_keeps_working_time_pause_credit(self):
        t = self.ticket(ny(2026, 1, 16, 9))
        sla.pause_sla(t, now=ny(2026, 1, 16, 16))
        sla.resume_sla(t, now=ny(2026, 1, 19, 10))
        t.refresh_from_db()
        stored = t.resolution_due_at
        sla.apply_due_dates(t)
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, stored)

    def test_reopen_credits_time_spent_resolved(self):
        """Resolved Friday 11:00 with 6 working hours left, reopened Monday
        10:00: the clock resumes with 6 hours, due Monday 16:00 (the signal
        pauses on a terminal status and resumes on reopen, as below)."""
        t = self.ticket(ny(2026, 1, 16, 9))
        Ticket.objects.filter(pk=t.pk).update(first_response_at=ny(2026, 1, 16, 9, 30))
        t.refresh_from_db()
        t.resolved_at = ny(2026, 1, 16, 11)
        sla.pause_sla(t, now=ny(2026, 1, 16, 11))
        t.resolved_at = None
        sla.resume_sla(t, now=ny(2026, 1, 19, 10))
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 19, 16))
        self.assertFalse(sla.resolution_breached(t, now=ny(2026, 1, 19, 15)))
        self.assertTrue(sla.resolution_breached(t, now=ny(2026, 1, 19, 16, 1)))
        # A recompute (e.g. a priority change back and forth) agrees.
        sla.apply_due_dates(t, keep_settled=True)
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 19, 16))

    def test_reopen_through_status_change_pauses_while_resolved(self):
        t = self.ticket(ny(2026, 1, 16, 9))
        t.status, t.resolved_at = self.done, timezone.now()
        t.save()
        t.refresh_from_db()
        self.assertIsNotNone(t.sla_paused_at)  # resolved: clock stopped
        before = t.resolution_due_at
        Ticket.objects.filter(pk=t.pk).update(sla_paused_at=t.sla_paused_at - timedelta(days=3))
        t.refresh_from_db()
        t.status, t.resolved_at = self.open, None
        t.save()
        t.refresh_from_db()
        self.assertIsNone(t.sla_paused_at)
        self.assertEqual(len(t.sla_pause_log), 1)
        self.assertGreater(t.resolution_due_at, before)  # three days include working time

    def test_priority_change_mid_clock_moves_to_other_coverage(self):
        """93.5: escalating to C1 puts the ticket on 24×7 coverage, pause credit
        counted on the new calendar."""
        c = self.contract(sla_calendar=self.office)
        ContractSLACoverage.objects.create(contract=c, priority=self.urgent, calendar=self.always)
        t = self.ticket(ny(2026, 1, 16, 9))
        self.assertEqual(t.sla_calendar_id, self.office.pk)
        sla.pause_sla(t, now=ny(2026, 1, 16, 10))
        sla.resume_sla(t, now=ny(2026, 1, 16, 12))   # 2 h paused (working and wall)
        t.refresh_from_db()
        prior = t.priority_id
        t.priority = self.urgent
        sla.recompute_for_priority_change(t, prior)
        t.refresh_from_db()
        self.assertEqual(t.sla_calendar_id, self.always.pk)
        # 24×7 from Fri 09:00: 4 h target + 2 h pause = Fri 15:00.
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 16, 15))
        # A weekend pause counts on 24×7 even though the 8×5 clock was stopped.
        t2 = self.ticket(ny(2026, 1, 16, 16))
        sla.pause_sla(t2, now=ny(2026, 1, 16, 18))
        sla.resume_sla(t2, now=ny(2026, 1, 19, 8))
        t2.refresh_from_db()
        t2.priority = self.urgent
        sla.recompute_for_priority_change(t2, self.normal.pk)
        t2.refresh_from_db()
        self.assertEqual(t2.resolution_due_at, ny(2026, 1, 16, 20) + (ny(2026, 1, 19, 8) - ny(2026, 1, 16, 18)))

    def test_warning_and_at_risk_in_working_time(self):
        t = self.ticket(ny(2026, 1, 16, 9))   # resolution Fri 17:00 (8 working h)
        Ticket.objects.filter(pk=t.pk).update(resolution_due_at=ny(2026, 1, 19, 10),
                                              first_response_at=ny(2026, 1, 16, 9, 30))
        t.refresh_from_db()
        # Friday 16:30: 66 wall hours but 1.5 working hours left.
        now = ny(2026, 1, 16, 16, 30)
        chip = sla.status_chip(t, now=now)
        self.assertEqual(chip['kind'], 'warning')
        self.assertEqual(chip['minutes_remaining'], 90)
        self.assertIn('working', chip['label'])
        from core.workspace import SLA_SOON
        from psa.my_work import annotate_activity, sla_bucket_of, sla_bucket_qs
        self.assertTrue(sla.due_within(t, t.resolution_due_at, now, SLA_SOON))
        qs = annotate_activity(Ticket.objects.filter(pk=t.pk))
        b = sla_bucket_qs('sla_due_at', now)
        self.assertTrue(qs.filter(b['at_risk']).exists())
        self.assertFalse(qs.filter(b['on_track']).exists())
        self.assertEqual(sla_bucket_of(qs.get(), now), 'at_risk')
        # Same ticket on the wall clock would be on track.
        Ticket.objects.filter(pk=t.pk).update(sla_calendar=None)
        self.assertTrue(qs.filter(sla_bucket_qs('sla_due_at', now)['on_track']).exists())

    def test_pct_elapsed_in_working_time(self):
        t = self.ticket(ny(2026, 1, 16, 9))   # 8 working h, due Fri 17:00
        self.assertAlmostEqual(sla.pct_elapsed(t, now=ny(2026, 1, 16, 13)), 50.0)
        self.assertAlmostEqual(sla.pct_elapsed(t, now=ny(2026, 1, 16, 17)), 100.0)

    def test_customer_holiday_in_at_risk_query(self):
        Holiday.objects.create(name='Customer day', date=date(2026, 1, 19), organization=self.org)
        sla_calendar.clear_cache()
        t = self.ticket(ny(2026, 1, 16, 9))
        Ticket.objects.filter(pk=t.pk).update(resolution_due_at=ny(2026, 1, 20, 10),
                                              first_response_at=ny(2026, 1, 16, 9, 30))
        from psa.my_work import annotate_activity, sla_bucket_qs
        now = ny(2026, 1, 16, 16, 30)  # 0.5 h Fri + (Mon holiday) + 1 h Tue
        qs = annotate_activity(Ticket.objects.filter(pk=t.pk))
        self.assertTrue(qs.filter(sla_bucket_qs('sla_due_at', now)['at_risk']).exists())


class ExistingDueDatesTests(_CalendarFixture):
    """Upgrade: existing due dates stay until an administrator recomputes."""

    def test_adding_a_calendar_does_not_move_stored_due_dates(self):
        t = self.ticket(ny(2026, 1, 16, 16))
        before = (t.first_response_due_at, t.resolution_due_at)
        self.office.is_default = True
        self.office.save()
        t.refresh_from_db()
        self.assertEqual((t.first_response_due_at, t.resolution_due_at), before)
        self.assertIsNone(t.sla_calendar_id)

    def test_recompute_preview_and_apply(self):
        from psa import sla_recompute
        t = self.ticket(ny(2026, 1, 16, 16))
        self.office.is_default = True
        self.office.save()
        rows = sla_recompute.preview(Ticket.objects.filter(pk=t.pk))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['new_resolution'], ny(2026, 1, 19, 16))
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 17, 0))  # preview writes nothing
        changed = sla_recompute.apply(Ticket.objects.filter(pk=t.pk), ids=[t.pk])
        self.assertEqual(changed, 1)
        t.refresh_from_db()
        self.assertEqual(t.resolution_due_at, ny(2026, 1, 19, 16))
        self.assertEqual(t.sla_calendar_id, self.office.pk)


class RoutingReadsCalendarTests(_CalendarFixture):

    def test_routing_business_hours_follow_the_calendar(self):
        from psa.routing.engine import in_business_hours
        from psa.routing.models import RoutingSettings
        msp = RoutingSettings.load()
        saturday = ny(2026, 1, 17, 10)
        monday = ny(2026, 1, 19, 10)
        self.set_customer_calendar(self.always)
        self.assertTrue(in_business_hours(saturday, msp, self.org))
        self.set_customer_calendar(self.office)
        self.assertFalse(in_business_hours(saturday, msp, self.org))
        self.assertTrue(in_business_hours(monday, msp, self.org))
        Holiday.objects.create(name='Shared', date=date(2026, 1, 19))
        self.assertFalse(in_business_hours(monday, msp, self.org))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CalendarSettingsViewTests(_CalendarFixture):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = User.objects.create_superuser('cal-admin', 'a@cal.example', 'pw')
        cls.tech = User.objects.create_user('cal-tech', 't@cal.example', 'pw')
        _make_msp_tech(cls.tech)

    def login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_admin_only(self):
        c = self.login(self.tech)
        self.assertEqual(c.get(reverse('psa:sla_calendars')).status_code, 404)
        r = c.post(reverse('psa:sla_calendar_new'), {'name': 'Sneaky', 'always_open': 'on'})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(SLACalendar.objects.filter(name='Sneaky').exists())
        self.assertEqual(c.get(reverse('psa:sla_recompute')).status_code, 404)

    def test_create_edit_holiday_and_delete(self):
        c = self.login(self.admin)
        r = c.get(reverse('psa:sla_calendars'))
        self.assertContains(r, 'Office 8x5')
        r = c.post(reverse('psa:sla_calendar_new'), {
            'name': 'Support hours', 'time_zone': 'Europe/London', 'is_default': 'on',
            'observe_shared_holidays': 'on',
            **{f'd{d}_start': '08:00' for d in range(5)}, **{f'd{d}_end': '18:00' for d in range(5)}})
        cal = SLACalendar.objects.get(name='Support hours')
        self.assertRedirects(r, reverse('psa:sla_calendar_edit', args=[cal.pk]), fetch_redirect_response=False)
        self.assertTrue(cal.is_default)
        self.assertEqual(cal.weekly_hours['0'], [['08:00', '18:00']])
        self.assertNotIn('5', cal.weekly_hours)
        # Bad input is refused and nothing changes.
        r = c.post(reverse('psa:sla_calendar_edit', args=[cal.pk]), {
            'name': 'Support hours', 'time_zone': 'Mars/Olympus', 'd0_start': '08:00', 'd0_end': '18:00'})
        self.assertEqual(r.status_code, 200)
        cal.refresh_from_db()
        self.assertEqual(cal.time_zone, 'Europe/London')
        r = c.post(reverse('psa:sla_calendar_edit', args=[cal.pk]), {
            'name': 'Support hours', 'time_zone': 'Europe/London', 'd0_start': '18:00', 'd0_end': '08:00'})
        self.assertEqual(r.status_code, 200)
        # Holidays.
        c.post(reverse('psa:sla_calendar_edit', args=[cal.pk]),
               {'action': 'add_holiday', 'holiday_name': 'Founders day', 'holiday_date': '2026-06-01'})
        h = Holiday.objects.get(calendar=cal)
        self.assertEqual(h.date, date(2026, 6, 1))
        c.post(reverse('psa:sla_calendar_edit', args=[cal.pk]), {'action': 'delete_holiday', 'holiday_id': h.pk})
        self.assertFalse(Holiday.objects.filter(pk=h.pk).exists())
        c.post(reverse('psa:sla_calendar_edit', args=[cal.pk]), {'action': 'delete_calendar'})
        self.assertFalse(SLACalendar.objects.filter(pk=cal.pk).exists())

    def test_recompute_page_previews_then_applies_with_confirmation(self):
        t = self.ticket(ny(2026, 1, 16, 16))
        self.office.is_default = True
        self.office.save()
        c = self.login(self.admin)
        r = c.get(reverse('psa:sla_recompute'))
        self.assertContains(r, t.ticket_number)
        # Without the confirmation box nothing is written.
        c.post(reverse('psa:sla_recompute'), {'ticket_ids': [t.pk]})
        t.refresh_from_db()
        self.assertIsNone(t.sla_calendar_id)
        r = c.post(reverse('psa:sla_recompute'), {'ticket_ids': [t.pk], 'confirm': 'on'})
        # Back to the same page, through the same-site redirect check.
        self.assertRedirects(r, reverse('psa:sla_recompute'), fetch_redirect_response=False)
        t.refresh_from_db()
        self.assertEqual(t.sla_calendar_id, self.office.pk)

    def test_customer_page_picks_a_calendar(self):
        c = self.login(self.admin)
        url = reverse('accounts:organization_sla_overrides', args=[self.org.pk])
        r = c.get(url)
        self.assertContains(r, 'Office 8x5')
        c.post(url, {'sla_calendar': str(self.office.pk)})
        self.assertEqual(CustomerSLACalendar.objects.get(organization=self.org).calendar, self.office)
        c.post(url, {'sla_calendar': ''})
        self.assertFalse(CustomerSLACalendar.objects.filter(organization=self.org).exists())

    def test_contract_form_picks_calendar_and_priority_coverage(self):
        k = self.contract()
        c = self.login(self.admin)
        url = reverse('psa:contract_edit', args=[k.pk])
        r = c.get(url)
        self.assertContains(r, 'name="sla_calendar"')
        c.post(url, {'name': 'MSA', 'client_org': self.org.pk, 'client_org_id': self.org.pk,
                     'contract_type': 'block_hours', 'status': 'active',
                     'sla_calendar': str(self.office.pk), f'sla_{self.urgent.code}_calendar': str(self.always.pk)})
        k.refresh_from_db()
        self.assertEqual(k.sla_calendar, self.office)
        self.assertEqual(ContractSLACoverage.objects.get(contract=k, priority=self.urgent).calendar, self.always)
        c.post(url, {'name': 'MSA', 'client_org': self.org.pk, 'client_org_id': self.org.pk,
                     'contract_type': 'block_hours', 'status': 'active',
                     'sla_calendar': '', f'sla_{self.urgent.code}_calendar': ''})
        k.refresh_from_db()
        self.assertIsNone(k.sla_calendar)
        self.assertFalse(ContractSLACoverage.objects.filter(contract=k).exists())

    def test_ticket_page_shows_the_calendar_and_where_it_came_from(self):
        self.set_customer_calendar(self.office)
        t = self.ticket(ny(2026, 1, 16, 16))
        c = self.login(self.admin)
        r = c.get(reverse('psa:ticket_detail', args=[t.ticket_number]))
        self.assertContains(r, 'data-sla-calendar')
        self.assertContains(r, 'Office 8x5')
        self.assertContains(r, 'Customer &quot;Calendar Co&quot;')
