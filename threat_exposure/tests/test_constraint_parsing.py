"""Version constraints from advisory feeds parse in linear time (51.118: CodeQL py/polynomial-redos on
threat_exposure/intel/correlation.py)."""
import time

from django.test import SimpleTestCase

from threat_exposure.intel import correlation


class ConstraintParsingTests(SimpleTestCase):
    def test_operators_and_versions(self):
        self.assertTrue(correlation._satisfies('1.2.3', '>=1.2.0'))
        self.assertTrue(correlation._satisfies('1.2.3', ' < 2.0 '))
        self.assertFalse(correlation._satisfies('2.0', '<2.0'))
        self.assertTrue(correlation._satisfies('1.0', '1.0'))

    def test_operator_without_version_is_unreadable(self):
        for bad in ('>=', '  ', '', '>'):
            with self.assertRaises(ValueError):
                correlation._satisfies('1.0', bad)

    def test_long_whitespace_runs_are_fast(self):
        start = time.monotonic()
        try:
            correlation._satisfies('1.0', '>=' + ' ' * 50000 + '!' + ' ' * 50000 + 'x\t')
        except ValueError:
            pass
        self.assertLess(time.monotonic() - start, 1.0)
