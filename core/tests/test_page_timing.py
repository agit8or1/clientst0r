"""Ticket page time target (113.7): 400 ms, warm, on the page-budget fixture.

Wall-clock timings depend on the host, so this runs only when asked:

    CLIENTST0R_PAGE_TIMING=1 python manage.py test core.tests.test_page_timing

It prints the median, minimum and maximum of 15 warm requests (superuser and
technician) and fails when the median is above TARGET_MS. Query counts are
guarded on every run by core.tests.test_page_budgets.
"""
import os
import statistics
import time
import unittest

from core.tests.test_page_budgets import PageBudgetBase

TARGET_MS = 400
RUNS = 15


@unittest.skipUnless(os.environ.get('CLIENTST0R_PAGE_TIMING'), 'set CLIENTST0R_PAGE_TIMING=1 to time pages')
class TicketPageTimeTargetTests(PageBudgetBase):

    def median_ms(self, user, org=None):
        tickets = self.realistic(org)
        self.login(user, org)
        path = self.path('psa:ticket_detail', tickets[0])
        for _ in range(3):      # warm: templates compiled, per-worker caches filled
            self.assertEqual(self.client.get(path).status_code, 200)
        times = []
        for _ in range(RUNS):
            start = time.perf_counter()
            self.client.get(path)
            times.append((time.perf_counter() - start) * 1000)
        median = statistics.median(times)
        print(f'\nticket page ({user.username}): median {median:.0f} ms, min {min(times):.0f}, max {max(times):.0f}')
        return median

    def test_superuser_within_target(self):
        self.assertLessEqual(self.median_ms(self.superuser), TARGET_MS)

    def test_technician_within_target(self):
        self.assertLessEqual(self.median_ms(self.technician(), self.orgs[0]), TARGET_MS)
