"""Warranty years are read from product text without polynomial backtracking (117.14)."""
import time

from django.test import SimpleTestCase

from customer360 import standards


class WarrantyTextRegexTests(SimpleTestCase):
    def test_forms_still_recognised(self):
        for text, years in (('3 year warranty', '3'), ('5-yr', '5'), ('2 - years', '2'), ('10yrs', '10')):
            with self.subTest(text=text):
                self.assertEqual(standards._WARRANTY_TEXT.search(text).group(1), years)

    def test_long_space_run_is_fast(self):
        start = time.monotonic()
        standards._WARRANTY_TEXT.search('1' + ' ' * 100000 + '-' + ' ' * 100000 + 'x')
        self.assertLess(time.monotonic() - start, 2.0)
