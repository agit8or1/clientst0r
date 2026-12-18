"""Tests for scripts/ci/coverage_ratchet.py and the repository's coverage configuration.

Run:  python -m unittest scripts/ci/test_coverage_ratchet.py
(also run in security.yml's register job and from the Django suite via core.tests.test_security_scanning).
"""
import configparser
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coverage_ratchet as C  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class RatchetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_ratchet(self, covered=500, valid=1000, **base):
        report = self.dir / 'coverage.json'
        report.write_text(json.dumps({'totals': {'num_statements': valid, 'covered_lines': covered}}))
        baseline = self.dir / 'baseline.json'
        baseline.write_text(json.dumps({'mode': 'report-only', 'percent': None, 'tolerance': 0.1, **base}))
        out = self.dir / 'out.txt'
        out.write_text('')
        code = C.main(['--report', str(report), '--baseline', str(baseline), '--github-output', str(out)])
        return code, out.read_text().strip()

    def test_no_baseline_yet_is_a_warning_not_a_pass(self):
        self.assertEqual(self.run_ratchet(), (C.OK, 'state=WARNING'))

    def test_report_only_drop_warns(self):
        self.assertEqual(self.run_ratchet(covered=400, percent=50.0), (C.OK, 'state=WARNING'))

    def test_enforced_drop_fails_and_tolerance_applies(self):
        self.assertEqual(self.run_ratchet(covered=400, mode='enforce', percent=50.0), (C.DROP, 'state=FAIL'))
        self.assertEqual(self.run_ratchet(covered=4995, valid=10000, mode='enforce', percent=50.0),
                         (C.OK, 'state=PASS'))
        self.assertEqual(self.run_ratchet(covered=4980, valid=10000, mode='enforce', percent=50.0),
                         (C.DROP, 'state=FAIL'))

    def test_equal_or_higher_passes(self):
        self.assertEqual(self.run_ratchet(covered=500, mode='enforce', percent=50.0), (C.OK, 'state=PASS'))
        self.assertEqual(self.run_ratchet(covered=900, mode='enforce', percent=50.0), (C.OK, 'state=PASS'))

    def test_bad_inputs_are_never_a_pass(self):
        self.assertEqual(self.run_ratchet(mode='enforce'), (C.BAD, 'state=FAIL'))  # enforce without percent
        self.assertEqual(self.run_ratchet(mode='strict'), (C.BAD, 'state=FAIL'))
        self.assertEqual(self.run_ratchet(percent=150), (C.BAD, 'state=FAIL'))
        self.assertEqual(self.run_ratchet(tolerance=5), (C.BAD, 'state=FAIL'))
        self.assertEqual(self.run_ratchet(valid=0, covered=0), (C.BAD, 'state=FAIL'))
        (self.dir / 'bad.json').write_text('{"totals": {}}')
        self.assertEqual(C.main(['--report', str(self.dir / 'bad.json'),
                                 '--baseline', str(ROOT / 'scripts/ci/coverage-baseline.json')]), C.BAD)
        self.assertEqual(C.main(['--report', str(self.dir / 'missing.json'),
                                 '--baseline', str(ROOT / 'scripts/ci/coverage-baseline.json')]), C.BAD)


class RepositoryCoverageConfigTests(unittest.TestCase):
    def test_repository_baseline_is_valid(self):
        base = C.read_baseline(ROOT / 'scripts' / 'ci' / 'coverage-baseline.json')
        if base['mode'] == 'enforce':
            self.assertTrue(base.get('measured'), 'an armed ratchet records the run it was measured on')

    def test_coveragerc_measures_every_app_and_omits_only_non_production_code(self):
        cfg = configparser.ConfigParser()
        cfg.read(ROOT / '.coveragerc')
        source = set(cfg['run']['source'].split())
        apps = {p.parent.name for p in ROOT.glob('*/apps.py')}
        self.assertEqual(apps - source, set(), 'every Django app is production code and must be measured')
        self.assertIn('config', source)
        omit = set(cfg['run']['omit'].split())
        allowed = {'*/tests/*', '*/tests.py', '*/tests_*.py', '*/test_*.py', '*/migrations/*', 'venv/*',
                   '*/static/*', '*/vendor/*'}
        self.assertEqual(omit - allowed, set(), 'omit only tests, migrations, venv, static and vendored code')
        self.assertEqual(cfg['run'].get('parallel'), 'True')
        self.assertIn('multiprocessing', cfg['run'].get('concurrency'))


    def test_coverage_shards_fail_when_the_test_run_does_not_finish(self):
        # 2026-12-17: three shards crashed (pool error) yet passed, because `| tee` hid the exit status; the
        # report then combined partial data (53% against 83% measured locally).
        wf = (ROOT / '.github' / 'workflows' / 'coverage.yml').read_text()
        step = wf[wf.index('under coverage\n'):wf.index('- name: Test counts')]
        self.assertIn('set -o pipefail', step)
        self.assertLess(step.index('set -o pipefail'), step.index('| tee'))
        self.assertIn("grep -qE '^Ran [0-9]+ tests? in'", step)

    def test_coverage_runs_on_a_file_test_database(self):
        # Shared-cache in-memory SQLite raises "database table is locked" across threads and crashes the pool.
        wf = (ROOT / '.github' / 'workflows' / 'coverage.yml').read_text()
        self.assertIn('SQLITE_TEST_NAME=', wf)
        self.assertNotIn('SQLITE_JOURNAL_MODE', wf)  # the shipped WAL setting is what the suite checks
        self.assertIn("os.getenv('SQLITE_TEST_NAME')", (ROOT / 'config' / 'settings.py').read_text())

if __name__ == '__main__':
    unittest.main()
