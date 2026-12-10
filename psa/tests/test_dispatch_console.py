"""Phase 114.2–114.10 — the dispatch console page: views and navigation,
remembered preferences, technician rows with capacity from shifts, leave and
holidays, appointments apart from due dates, the queue's tabs, the summary
strip, the body-only reload and change polling, and a query count that does
not grow with the number of appointments."""
import json
from datetime import date, datetime, time, timedelta

from django.contrib.auth.models import Group, User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from psa import dispatch_board as db
from psa.models import ClientPSASettings, TicketAppointment
from psa.routing.tests import _login, _tech
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed
from psa.tests.test_dispatch_shifts_geo import _ticket
from resourcing.models import Holiday, LeaveRequest, WorkingHours


def _aware(d, hh, mm=0):
    return timezone.make_aware(datetime.combine(d, time(hh, mm)))


class RangeTests(TestCase):

    def test_ranges_and_steps(self):
        wed = date(2030, 1, 9)
        r = db.resolve_range('day', wed)
        self.assertEqual((r.start, r.end, r.prev, r.next), (wed, wed, wed - timedelta(days=1), wed + timedelta(days=1)))
        r = db.resolve_range('workweek', wed)
        self.assertEqual((r.start, r.end), (date(2030, 1, 7), date(2030, 1, 11)))
        r = db.resolve_range('week', wed)
        self.assertEqual((r.start, r.end, len(r.days)), (date(2030, 1, 7), date(2030, 1, 13), 7))
        r = db.resolve_range('twoweeks', wed)
        self.assertEqual((r.start, r.end, r.next), (date(2030, 1, 7), date(2030, 1, 20), wed + timedelta(days=14)))
        r = db.resolve_range('month', wed)
        self.assertEqual((r.start, r.end, r.prev, r.next), (date(2030, 1, 1), date(2030, 1, 31), date(2029, 12, 1),
                                                            date(2030, 2, 1)))
        r = db.resolve_range('agenda', wed)
        self.assertEqual(r.span, 14)
        r = db.resolve_range('custom', wed, start=date(2030, 1, 1), end=date(2030, 12, 31))
        self.assertEqual(r.span, db.MAX_CUSTOM_DAYS)

    def test_weekends_hidden(self):
        r = db.resolve_range('week', date(2030, 1, 9), weekends=False)
        self.assertEqual(len(r.days), 5)
        self.assertTrue(all(d.weekday() < 5 for d in r.days))

    def test_preference_values_are_validated(self):
        self.assertIsNone(db._clean_pref('view', 'bogus'))
        self.assertEqual(db._clean_pref('queue_width', '9999'), 640)
        self.assertEqual(db._clean_pref('tech', ['3', 'x', '4']), [3, 4])
        self.assertEqual(db._clean_pref('fields', 'subject,nope,time'), ['subject', 'time'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ConsolePageTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.admin = User.objects.create_superuser('console-admin', 'ca@msp.example', 'pw')
        cls.team = Group.objects.create(name='Field team')
        cls.tech = _tech('console-tech', cls.team)
        cls.tech2 = _tech('console-tech2')
        cls.org = Organization.objects.create(name='Console Co', slug='console-co')
        ClientPSASettings.objects.create(organization=cls.org, portal_enabled=True)
        cls.customer = User.objects.create_user('console-customer', 'cc@x.example', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.ADMIN, is_active=True)

    def setUp(self):
        _login(self.client, self.admin)
        self.today = timezone.localdate()

    def _board(self, **params):
        return self.client.get(reverse('psa:dispatch_board'), params)

    def _appt(self, ticket, tech, start, minutes=60, **kw):
        return TicketAppointment.objects.create(organization=ticket.organization, ticket=ticket, technician=tech,
                                                start=start, end=start + timedelta(minutes=minutes), **kw)

    def test_every_view_renders(self):
        t = _ticket(self.org, subject='Swap the UPS battery', assigned_to=self.tech)
        self._appt(t, self.tech, _aware(self.today, 10))
        for view in ('day', 'workweek', 'week', 'twoweeks', 'month', 'agenda'):
            r = self._board(view=view, date=self.today.isoformat())
            self.assertEqual(r.status_code, 200, view)
            self.assertEqual(r.context['range'].view, view)
            self.assertContains(r, t.ticket_number)
        r = self._board(view='custom', start=self.today.isoformat(), end=(self.today + timedelta(days=9)).isoformat())
        self.assertEqual(r.context['range'].span, 10)

    # 114.10: the board refreshes by comparing the new body with the last one
    # part by part (static/js/dispatch_board.js, norm() and REGIONS); output
    # that changes on every render would make every refresh replace it all.
    @staticmethod
    def _norm(html):
        import re
        html = re.sub(r'<script id="dispatch-data".*?</script>', '', html, flags=re.S)
        html = re.sub(r'(name="csrfmiddlewaretoken" value=")[^"]*"', r'\1"', html)
        return re.sub(r'\s+', ' ', html).strip()

    @staticmethod
    def _rows(html):
        import re
        parts = re.split(r'(?=<tr data-tech-row=")', html.split('</tbody>')[0])
        return {re.match(r'<tr data-tech-row="(\d+)"', p).group(1): p for p in parts[1:]}

    def test_unchanged_board_renders_identically(self):
        t = _ticket(self.org, subject='Swap the UPS battery', assigned_to=self.tech)
        self._appt(t, self.tech, _aware(self.today, 10))
        _ticket(self.org, subject='Unassigned printer')
        for view in ('day', 'week', 'month', 'agenda'):
            a = self._board(view=view, date=self.today.isoformat(), partial='1').content.decode()
            b = self._board(view=view, date=self.today.isoformat(), partial='1').content.decode()
            self.assertEqual(self._norm(a), self._norm(b), view)

    def test_a_change_touches_only_that_technicians_row(self):
        t = _ticket(self.org, subject='Swap the UPS battery', assigned_to=self.tech)
        a = self._appt(t, self.tech, _aware(self.today, 10))
        t2 = _ticket(self.org, subject='Patch the firewall', assigned_to=self.tech2)
        self._appt(t2, self.tech2, _aware(self.today, 13))
        before = self._rows(self._norm(self._board(view='week', date=self.today.isoformat(), partial='1').content.decode()))
        a.end += timedelta(minutes=30)
        a.save()
        after = self._rows(self._norm(self._board(view='week', date=self.today.isoformat(), partial='1').content.decode()))
        self.assertEqual(set(before), set(after))
        self.assertNotEqual(before[str(self.tech.pk)], after[str(self.tech.pk)])
        self.assertEqual(before[str(self.tech2.pk)], after[str(self.tech2.pk)])

    def test_previous_today_next_links_are_rendered(self):
        # 114.11: base.html's {% nav_state as nav %} once overwrote the board's
        # links, so Previous / Today / Next pointed at the page itself.
        import re
        day = date(2030, 1, 9)  # a Wednesday
        r = self._board(view='week', date=day.isoformat())
        html = r.content.decode()

        def href(attr):
            m = re.search(r'<a [^>]*href="([^"]*)"[^>]*' + attr, html)
            self.assertIsNotNone(m, attr)
            return m.group(1).replace('&amp;', '&')
        self.assertIn('date=2030-01-02', href('data-nav-prev'))
        self.assertIn('date=2030-01-16', href('data-nav-next'))
        self.assertIn(f'date={self.today.isoformat()}', href('data-nav-today'))

    def test_view_and_display_settings_are_remembered(self):
        self._board(view='twoweeks', density='compact', weekends='0')
        self.admin.profile.refresh_from_db()
        self.assertEqual(self.admin.profile.dispatch_preferences['view'], 'twoweeks')
        r = self._board()
        self.assertEqual(r.context['range'].view, 'twoweeks')
        self.assertEqual(r.context['prefs']['density'], 'compact')
        self.assertFalse(r.context['prefs']['weekends'])
        r = self._board(reset='1')
        self.assertEqual(r.context['range'].view, 'week')

    def test_appointment_and_due_date_are_shown_apart(self):
        due_only = _ticket(self.org, subject='Due only', assigned_to=self.tech,
                           resolution_due_at=_aware(self.today, 15))
        booked = _ticket(self.org, subject='Booked visit', assigned_to=self.tech)
        self._appt(booked, self.tech, _aware(self.today, 9), mode='onsite')
        r = self._board(view='day', date=self.today.isoformat())
        row = next(x for x in r.context['rows'] if x['tech'] == self.tech)
        cell = row['cells'][0]
        self.assertEqual([a.ticket for a in cell.appointments], [booked])
        self.assertEqual(cell.due, [due_only])
        self.assertContains(r, 'class="dispatch-due"')
        self.assertContains(r, 'mode-onsite')
        self.assertEqual(cell.scheduled, 60)

    def test_capacity_leave_holiday_and_overbooking(self):
        monday = self.today - timedelta(days=self.today.weekday())
        for wd in range(5):
            WorkingHours.objects.create(user=self.tech, weekday=wd, start_time=time(9), end_time=time(13))
        LeaveRequest.objects.create(user=self.tech, start_date=monday + timedelta(days=1),
                                    end_date=monday + timedelta(days=1), status='approved', leave_type='vacation')
        Holiday.objects.create(name='Board holiday', date=monday + timedelta(days=2))
        t = _ticket(self.org, subject='Long job', assigned_to=self.tech)
        self._appt(t, self.tech, _aware(monday, 9), minutes=300)
        r = self._board(view='week', date=monday.isoformat())
        row = next(x for x in r.context['rows'] if x['tech'] == self.tech)
        mon, tue, wed = row['cells'][:3]
        self.assertEqual(mon.capacity, 240)
        self.assertTrue(mon.overbooked)
        self.assertTrue(row['overbooked'])
        self.assertEqual((tue.capacity, tue.leave), (0, 'Vacation'))
        self.assertTrue(tue.nonworking)
        self.assertEqual((wed.capacity, wed.holiday), (0, 'Board holiday'))
        self.assertEqual(row['capacity'], 240 * 3)
        self.assertEqual(r.context['summary']['overbooked'], 1)
        self.assertContains(r, 'Board holiday')
        self.assertIn('Field team', row['teams'])

    def test_queue_tabs(self):
        now = timezone.now()
        unassigned = _ticket(self.org, subject='Nobody yet')
        unscheduled = _ticket(self.org, subject='Assigned only', assigned_to=self.tech)
        overdue = _ticket(self.org, subject='Late one', resolution_due_at=now - timedelta(hours=3))
        risk = _ticket(self.org, subject='Due soon', resolution_due_at=now + timedelta(hours=2))
        # Same two-hour at-risk window as the ticket list (psa/ticket_filters.py).
        not_yet = _ticket(self.org, subject='Due in three hours', resolution_due_at=now + timedelta(hours=3))
        later = _ticket(self.org, subject='Next month visit', assigned_to=self.tech)
        self._appt(later, self.tech, now + timedelta(days=40))
        r = self._board(view='week', date=self.today.isoformat())
        q = r.context['board']['queue']
        self.assertIn(unassigned, q['unassigned'])
        self.assertIn(unscheduled, q['unscheduled'])
        self.assertNotIn(later, q['unscheduled'])
        self.assertIn(overdue, q['overdue'])
        self.assertIn(risk, q['sla_risk'])
        self.assertNotIn(not_yet, q['sla_risk'])
        self.assertIn(later, q['outside'])
        self.assertEqual(list(r.context['overdue']), q['overdue'])
        self.assertEqual(list(r.context['sla_burn']), q['sla_risk'])
        counts = {t['key']: t['count'] for t in r.context['queue_tabs']}
        self.assertEqual(counts['outside'], 1)
        self.assertContains(r, 'data-tabs="')

    def test_filters(self):
        t1 = _ticket(self.org, subject='Filter alpha', assigned_to=self.tech)
        self._appt(t1, self.tech, _aware(self.today, 9))
        r = self._board(view='day', date=self.today.isoformat(), team=str(self.team.pk))
        self.assertEqual({x['tech'] for x in r.context['rows']}, {self.tech})
        r = self._board(view='day', date=self.today.isoformat(), team='', q='no-such-ticket-zzz')
        row = next(x for x in r.context['rows'] if x['tech'] == self.tech)
        self.assertEqual(row['cells'][0].appointments, [])
        r = self._board(view='day', date=self.today.isoformat(), q='', hide_idle='1')
        self.assertEqual({x['tech'] for x in r.context['rows']}, {self.tech})

    def test_partial_reload_and_changes(self):
        r = self._board(partial='1')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, '<html')
        self.assertContains(r, 'id="dispatch-data"')
        stamp = timezone.now().isoformat()
        changes = reverse('psa:dispatch_changes')
        self.assertFalse(self.client.get(changes, {'since': stamp}).json()['changed'])
        t = _ticket(self.org, subject='Fresh change')
        self.assertTrue(self.client.get(changes, {'since': stamp}).json()['changed'])
        self.assertTrue(t.pk)

    def test_prefs_endpoint(self):
        r = self.client.post(reverse('psa:dispatch_prefs'), {'queue_width': '420', 'queue_open': '0', 'view': 'x'})
        self.assertEqual(r.status_code, 200)
        self.admin.profile.refresh_from_db()
        self.assertEqual(self.admin.profile.dispatch_preferences['queue_width'], 420)
        self.assertFalse(self.admin.profile.dispatch_preferences['queue_open'])
        self.assertNotIn('view', self.admin.profile.dispatch_preferences)

    def test_customers_get_nothing(self):
        _login(self.client, self.customer)
        self.assertIn(self._board().status_code, (302, 403))
        self.assertIn(self.client.get(reverse('psa:dispatch_changes'), {'since': ''}).status_code, (302, 403))
        self.assertIn(self.client.post(reverse('psa:dispatch_prefs'), {'queue_width': '400'}).status_code, (302, 403))
        self.customer.profile.refresh_from_db()
        self.assertEqual(self.customer.profile.dispatch_preferences, {})

    def test_board_data_for_dialog(self):
        t = _ticket(self.org, subject='Dialog data', assigned_to=self.tech)
        a = self._appt(t, self.tech, _aware(self.today, 11))
        r = self._board(view='day', date=self.today.isoformat())
        data = r.context['board_json']
        self.assertEqual(data['appointments'][a.pk]['version'], 1)
        self.assertEqual(data['tickets'][t.ticket_number]['org'], self.org.pk)
        self.assertIn('create', data['urls'])
        raw = r.content.decode()
        start = raw.index('id="dispatch-data"')
        blob = raw[raw.index('>', start) + 1:raw.index('</script>', start)]
        self.assertEqual(json.loads(blob)['view'], 'day')

    def test_query_count_independent_of_appointments(self):
        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self._board(view='week', date=self.today.isoformat()).status_code, 200)
            return len(ctx)
        for i in range(2):
            t = _ticket(self.org, subject=f'Q{i}', assigned_to=self.tech)
            self._appt(t, self.tech, _aware(self.today, 8 + i))
        count()
        few = count()
        for i in range(12):
            t = _ticket(self.org, subject=f'R{i}', assigned_to=self.tech2)
            self._appt(t, self.tech2 if i % 2 else self.tech, _aware(self.today, 8) + timedelta(minutes=30 * i))
        self.assertEqual(count(), few)
