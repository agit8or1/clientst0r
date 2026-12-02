"""Phase 114.5 — breaks on the dispatch board.

A break is a short gap (up to three hours) between two of a technician's
working windows on the same day: split working hours (09:00–12:00 and
13:00–17:00) or two shifts. The board shows it, and scheduling across it is
flagged like any other conflict.
"""
from datetime import date, datetime, time, timedelta

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from psa.dispatch import conflicts
from psa.routing.tests import _login, _tech
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed
from resourcing.models import ShiftAssignment, ShiftTemplate, WorkingHours
from resourcing.shifts import breaks_between

DAY = date(2030, 1, 9)  # a Wednesday


def _local_tech(username):
    """A technician whose profile time zone is the server's, so their working
    hours and shifts read the same on the board and in the checks."""
    from accounts.models import UserProfile
    u = _tech(username)
    p, _ = UserProfile.objects.get_or_create(user=u)
    p.timezone = timezone.get_default_timezone_name()
    p.save()
    return User.objects.get(pk=u.pk)  # drop the profile cached with the old zone


def _at(hh, mm=0, day=DAY):
    return datetime.combine(day, time(hh, mm), tzinfo=timezone.get_default_timezone())


class BreaksBetweenTests(SimpleTestCase):
    def test_short_gaps_are_breaks_long_ones_are_not(self):
        self.assertEqual(breaks_between([(_at(13), _at(17)), (_at(9), _at(12))]), [(_at(12), _at(13))])
        self.assertEqual(breaks_between([(_at(6), _at(10)), (_at(14), _at(22))]), [])  # 4 h: a split day
        self.assertEqual(breaks_between([(_at(9), _at(17))]), [])

    def test_overlapping_and_touching_windows_leave_no_break(self):
        self.assertEqual(breaks_between([(_at(9), _at(13)), (_at(12), _at(17))]), [])
        self.assertEqual(breaks_between([(_at(9), _at(12)), (_at(12), _at(17))]), [])
        self.assertEqual(breaks_between([(_at(9), _at(15)), (_at(10), _at(11)), (_at(15, 30), _at(18))]),
                         [(_at(15), _at(15, 30))])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BoardBreakTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.admin = User.objects.create_superuser('brk-admin', 'brk@msp.example', 'pw')
        cls.tech = _local_tech('brk-tech')
        cls.org = Organization.objects.create(name='Break Co', slug='break-co')
        for wd in range(5):
            WorkingHours.objects.create(user=cls.tech, weekday=wd, start_time=time(9), end_time=time(12))
            WorkingHours.objects.create(user=cls.tech, weekday=wd, start_time=time(13), end_time=time(17))

    def setUp(self):
        _login(self.client, self.admin)

    def _cell(self, view):
        r = self.client.get(reverse('psa:dispatch_board'), {'view': view, 'date': DAY.isoformat()})
        self.assertEqual(r.status_code, 200)
        row = next(x for x in r.context['rows'] if x['tech'] == self.tech)
        return r, next(c for c in row['cells'] if c.day == DAY)

    def test_week_view_notes_the_break_and_capacity_excludes_it(self):
        r, cell = self._cell('week')
        self.assertEqual(cell.break_labels, ['12:00–13:00'])
        self.assertEqual(cell.capacity, 7 * 60)
        self.assertContains(r, 'title="Break 12:00–13:00"')

    def test_day_view_draws_the_break_on_the_timeline(self):
        r, cell = self._cell('day')
        self.assertEqual(len(cell.break_blocks), 1)
        self.assertContains(r, 'class="dt-break"')
        self.assertContains(r, 'title="Break 12:00–13:00"')

    def test_no_break_without_a_gap(self):
        other = _local_tech('brk-solid')
        WorkingHours.objects.create(user=other, weekday=DAY.weekday(), start_time=time(8), end_time=time(16))
        r = self.client.get(reverse('psa:dispatch_board'), {'view': 'week', 'date': DAY.isoformat()})
        row = next(x for x in r.context['rows'] if x['tech'] == other)
        self.assertEqual(next(c for c in row['cells'] if c.day == DAY).breaks, [])

    def test_shifts_with_a_gap_give_a_break(self):
        other = _local_tech('brk-shifts')
        for name, a, b in (('Morning', 7, 11), ('Afternoon', 12, 16)):
            tpl = ShiftTemplate.objects.create(name=name, start_time=time(a), end_time=time(b))
            ShiftAssignment.objects.create(template=tpl, user=other, weekdays=[DAY.weekday()],
                                           effective_from=DAY - timedelta(days=7))
        r = self.client.get(reverse('psa:dispatch_board'), {'view': 'week', 'date': DAY.isoformat()})
        row = next(x for x in r.context['rows'] if x['tech'] == other)
        self.assertEqual(next(c for c in row['cells'] if c.day == DAY).break_labels, ['11:00–12:00'])


class BreakConflictTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.tech = _local_tech('brk-conflict')
        WorkingHours.objects.create(user=cls.tech, weekday=DAY.weekday(), start_time=time(9), end_time=time(12))
        WorkingHours.objects.create(user=cls.tech, weekday=DAY.weekday(), start_time=time(13), end_time=time(17))

    def test_appointment_across_the_break_is_flagged(self):
        text = ' | '.join(conflicts(self.tech, _at(11), _at(14)))
        self.assertIn('has a break 12:00–13:00', text)

    def test_appointment_inside_working_time_is_not(self):
        self.assertEqual(conflicts(self.tech, _at(9), _at(11)), [])
        self.assertEqual(conflicts(self.tech, _at(13), _at(16)), [])
