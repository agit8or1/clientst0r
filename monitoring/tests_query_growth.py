"""153.13 (OPT-009): the WAN monitor list runs the same number of queries
whatever the number of locations and WAN links.

In the global view the location filter named each location's customer with
one query per location (49 queries at 11 links, 160 at 51 in the baseline).
"""
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Organization
from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base

_seq = [0]


def _grow(n):
    from locations.models import WAN, Location
    for _ in range(n):
        _seq[0] += 1
        i = _seq[0]
        org = Organization.objects.create(name=f'WAN Growth {i:03d}', slug=f'wan-growth-{i}')
        loc = Location.objects.create(organization=org, name=f'WAN site {i}')
        WAN.objects.create(organization=org, location=loc, name=f'Fiber {i}', monitoring_enabled=True)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WANListQueriesDoNotGrowTests(R681Base):

    def _count(self, user):
        c = self.login(user)
        url = reverse('monitoring:wan_monitor_list')
        c.get(url)
        with CaptureQueriesContext(connection) as ctx:
            r = c.get(url)
        self.assertEqual(r.status_code, 200)
        return len(ctx.captured_queries), r.content.decode().count('WAN site ')

    def test_global_view(self):
        for user in (self.su, self.l2):
            with self.subTest(user=user.username):
                # Both sizes past the client switcher's inline list (ten
                # customers), whose recent-clients read starts above it.
                _grow(10)
                small, s_rows = self._count(user)
                _grow(12)
                large, l_rows = self._count(user)
                self.assertGreater(l_rows, s_rows)
                self.assertEqual(small, large)
