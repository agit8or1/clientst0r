"""Tests for scripts/bench/bench_profiles.py: the disposable-database guard and the statistics (roadmap 153.3).

Run:  python3 -m unittest scripts/bench/test_bench_profiles.py
(also from the Django suite via core.tests.test_quality_metrics, and in security.yml's register job).
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_profiles as B  # noqa: E402


class BenchGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.roots = (self.dir,)
        self.db = self.dir / 'small' / 'bench.sqlite3'
        self.db.parent.mkdir()
        self.db.write_bytes(b'SQLite format 3\0')

    def tearDown(self):
        self.tmp.cleanup()

    def mark(self, **over):
        doc = {'kind': B.MARKER_KIND, 'profile': 'small'}
        doc.update(over)
        B.marker_path(self.db).write_text(json.dumps(doc))

    def check(self, db=None, confirmed=True):
        return B.check_bench_db(db or self.db, confirmed, allowed_roots=self.roots)

    def test_accepts_a_marked_database_with_the_flag(self):
        self.mark()
        path, marker = self.check()
        self.assertEqual((path, marker['profile']), (self.db.resolve(), 'small'))

    def test_refusals(self):
        self.mark()
        with self.assertRaises(B.Refused):
            self.check(confirmed=False)
        with self.assertRaises(B.Refused):
            B.check_bench_db(B.PROD_DB, True)
        prodlike = self.dir / 'db.sqlite3'
        prodlike.write_bytes(b'x')
        with self.assertRaises(B.Refused):
            self.check(prodlike)
        with self.assertRaises(B.Refused):   # outside the allowed roots
            B.check_bench_db(self.db, True, allowed_roots=(Path('/var/tmp/nowhere-else'),))
        with self.assertRaises(B.Refused):
            self.check(self.dir / 'missing.sqlite3')

    def test_marker_is_required_and_checked(self):
        with self.assertRaises(B.Refused):
            self.check()
        for bad in ({'kind': 'something else'}, {'profile': 'galactic'}):
            self.mark(**bad)
            with self.assertRaises(B.Refused):
                self.check()
        B.marker_path(self.db).write_text('not json')
        with self.assertRaises(B.Refused):
            self.check()


class BenchStatisticsTests(unittest.TestCase):
    def test_percentile_nearest_rank(self):
        vals = list(range(1, 21))          # 1..20
        self.assertEqual(B.percentile(vals, 50), 10)
        self.assertEqual(B.percentile(vals, 95), 19)
        self.assertEqual(B.percentile(vals, 99), 20)   # below 100 samples P99 is the maximum
        self.assertEqual(B.percentile([5], 99), 5)
        with self.assertRaises(ValueError):
            B.percentile([], 50)

    def test_duplicate_queries(self):
        q = [('SELECT 1', None), ('SELECT 2', None), ('SELECT 1', None), ('SELECT 1', None),
             ('SELECT 3', (1,)), ('SELECT 3', (2,))]
        dup, top = B.duplicate_queries(q)
        self.assertEqual(dup, 2)
        self.assertEqual(top, [{'count': 3, 'sql': 'SELECT 1'}])

    def test_profiles_match_the_requested_sizes(self):
        self.assertEqual(B.PROFILES['small'], dict(customers=25, assets=500, technicians=5, tickets=10_000))
        self.assertEqual(B.PROFILES['medium'], dict(customers=100, assets=5_000, technicians=25, tickets=100_000))
        c = B.seed_counts('medium')
        self.assertEqual((c['customers'], c['endpoints'], c['tickets']), (100, 5_000, 100_000))


class ScaleTierGuardTests(unittest.TestCase):
    """153.150: tier sizes and the MariaDB scratch-database guard."""

    def test_tiers_are_the_requested_customer_and_endpoint_counts(self):
        got = {t: (B.PROFILES[p]['customers'], B.PROFILES[p]['assets']) for t, p in B.TIERS.items()}
        self.assertEqual(got, {'60': (60, 1_200), '250': (250, 5_000), '500': (500, 10_000)})

    def test_scratch_server_accepts_only_scratch_names_on_a_local_host(self):
        self.assertEqual(B.check_scratch_server('bench_scale_60', '127.0.0.1', True), 'bench_scale_60')
        for name, host, confirmed in [('bench_scale_60', '127.0.0.1', False), ('clientst0r', '127.0.0.1', True),
                                      ('itdocs', 'localhost', True), ('bench_x', 'db.prod.example', True),
                                      ('', '127.0.0.1', True), ('bench_x; drop', '127.0.0.1', True)]:
            with self.subTest(name=name, host=host, confirmed=confirmed):
                with self.assertRaises(B.Refused):
                    B.check_scratch_server(name, host, confirmed)

    def test_scratch_server_refuses_the_configured_application_database(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {'DB_NAME': 'bench_app'}):
            with self.assertRaises(B.Refused):
                B.check_scratch_server('bench_app', '127.0.0.1', True)


if __name__ == '__main__':
    unittest.main()
