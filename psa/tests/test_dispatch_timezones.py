"""Phase 114.12 — working hours on the dispatch board are read in the
technician's profile time zone, the same zone every scheduling check uses, and
a row whose zone differs from the board's says so."""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import UserProfile
from psa.dispatch import conflicts
from psa.routing.tests import _login, _tech
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed
from resourcing.models import WorkingHours

DAY = date(2030, 1, 9)  # a Wednesday, outside daylight saving in both zones below


def _tech_in(username, zone):
    u = _tech(username)
    p, _ = UserProfile.objects.get_or_create(user=u)
    p.timezone = zone
    p.save()
    WorkingHours.objects.create(user=u, weekday=DAY.weekday(), start_time=time(9), end_time=time(17))
    return User.objects.get(pk=u.pk)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, TIME_ZONE='America/New_York')
class BoardTimeZoneTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.admin = User.objects.create_superuser('tz-admin', 'tz@msp.example', 'pw')
        cls.utc_tech = _tech_in('tz-utc', 'UTC')
        cls.ny_tech = _tech_in('tz-ny', 'America/New_York')

    def setUp(self):
        _login(self.client, self.admin)

    def _rows(self):
        r = self.client.get(reverse('psa:dispatch_board'), {'view': 'week', 'date': DAY.isoformat()})
        self.assertEqual(r.status_code, 200)
        return r, {row['tech'].pk: row for row in r.context['rows']}

    def _cell(self, row):
        return next(c for c in row['cells'] if c.day == DAY)

    def test_hours_are_read_in_the_technicians_zone(self):
        _, rows = self._rows()
        utc = self._cell(rows[self.utc_tech.pk]).windows
        self.assertEqual(utc, [(datetime(2030, 1, 9, 9, tzinfo=ZoneInfo('UTC')),
                                datetime(2030, 1, 9, 17, tzinfo=ZoneInfo('UTC')))])
        ny = self._cell(rows[self.ny_tech.pk]).windows
        self.assertEqual(ny[0][0], datetime(2030, 1, 9, 9, tzinfo=ZoneInfo('America/New_York')))

    def test_a_row_in_another_zone_is_marked(self):
        r, rows = self._rows()
        self.assertEqual(rows[self.utc_tech.pk]['tz_name'], 'UTC')
        self.assertEqual(rows[self.ny_tech.pk]['tz_name'], '')
        self.assertContains(r, 'title="Working hours are in tz-utc')
        self.assertContains(r, '<i class="fas fa-globe" aria-hidden="true"></i> UTC</div>')
        self.assertNotContains(r, 'title="Working hours are in tz-ny')

    def test_board_and_scheduling_checks_agree(self):
        _, rows = self._rows()
        for tech in (self.utc_tech, self.ny_tech):
            start, end = self._cell(rows[tech.pk]).windows[0]
            with self.subTest(tech=tech.username):
                self.assertEqual(conflicts(tech, start, end), [])
                self.assertTrue(conflicts(tech, end, end.replace(hour=end.hour + 1)))
