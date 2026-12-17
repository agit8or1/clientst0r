"""Tests for scripts/quality/quality_ratchet.py and the committed baseline (roadmap 153.5).

Run:  python3 -m unittest scripts/quality/test_quality_ratchet.py
(also from the Django suite via core.tests.test_quality_metrics, and in security.yml's register job).
"""
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_metrics as M  # noqa: E402
import quality_ratchet as Q  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TODAY = '2026-12-17'


def figures(**over):
    base = {k: 10 for k in Q.METRICS}
    base.update(duplication_percent=3.0, complexity_average=5.0)
    base.update(over)
    return base


class QualityRatchetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_ratchet(self, current, baseline=None, reasons=None, **base):
        report = self.dir / 'metrics.json'
        report.write_text(json.dumps({'rules_version': M.RULES_VERSION, 'commit': 'abc', 'ratchet': current}))
        bpath = self.dir / 'baseline.json'
        doc = {'mode': 'enforce', 'rules_version': M.RULES_VERSION, 'metrics': baseline, 'tolerance': {},
               'history': []}
        doc.update(base)
        bpath.write_text(json.dumps(doc))
        rpath = self.dir / 'reasons.json'
        rpath.write_text(json.dumps({'accepted': reasons or []}))
        out = self.dir / 'out.txt'
        out.write_text('')
        with contextlib.redirect_stdout(io.StringIO()):
            code = Q.main(['--metrics', str(report), '--baseline', str(bpath), '--reasons', str(rpath),
                           '--github-output', str(out), '--today', TODAY])
        return code, out.read_text().split()

    def test_no_baseline_is_a_warning_not_a_pass(self):
        self.assertEqual(self.run_ratchet(figures(), None, mode='report-only'),
                         (Q.OK, ['state=WARNING', 'debt=1']))

    def test_unchanged_passes(self):
        self.assertEqual(self.run_ratchet(figures(), figures()), (Q.OK, ['state=PASS', 'debt=0']))

    def test_improvement_passes(self):
        self.assertEqual(self.run_ratchet(figures(complexity_over_10=9), figures()), (Q.OK, ['state=PASS', 'debt=0']))

    def test_any_growth_fails_when_enforced(self):
        for k in Q.METRICS:
            with self.subTest(k):
                grown = figures(**{k: figures()[k] + 1})
                self.assertEqual(self.run_ratchet(grown, figures()), (Q.GREW, ['state=FAIL', 'debt=1']))

    def test_tolerance_for_percentages(self):
        self.assertEqual(self.run_ratchet(figures(duplication_percent=3.02), figures())[1][0], 'state=PASS')
        self.assertEqual(self.run_ratchet(figures(duplication_percent=3.05), figures())[1][0], 'state=FAIL')

    def test_report_only_growth_warns(self):
        self.assertEqual(self.run_ratchet(figures(import_cycles=11), figures(), mode='report-only'),
                         (Q.OK, ['state=WARNING', 'debt=1']))

    def reason(self, **over):
        e = {'metric': 'functions_over_150_lines', 'allowed': 12, 'owner': 'maintainers',
             'reason': 'Generated report builder kept in one function until 153.71 splits it.',
             'review_by': '2027-03-01'}
        e.update(over)
        return e

    def test_reason_file_accepts_growth_up_to_the_stated_value(self):
        grown = figures(functions_over_150_lines=12)
        self.assertEqual(self.run_ratchet(grown, figures(), [self.reason()]), (Q.OK, ['state=WARNING', 'debt=1']))
        too_much = figures(functions_over_150_lines=13)
        self.assertEqual(self.run_ratchet(too_much, figures(), [self.reason()])[1][0], 'state=FAIL')

    def test_expired_reason_no_longer_accepts(self):
        grown = figures(functions_over_150_lines=12)
        self.assertEqual(self.run_ratchet(grown, figures(), [self.reason(review_by='2026-12-01')])[1][0],
                         'state=FAIL')

    def test_bad_inputs_are_never_a_pass(self):
        bad = [
            ({}, dict(mode='strict')),
            ({}, dict(rules_version=M.RULES_VERSION + 1)),
            ({}, dict(metrics=None)),                                  # enforce without metrics
            ({}, dict(metrics={'duplication_percent': 1})),            # incomplete
            ({}, dict(tolerance={'import_cycles': 5})),
            ({'reasons': [self.reason(reason='short')]}, {}),
            ({'reasons': [self.reason(review_by='2029-01-01')]}, {}),
            ({'reasons': [self.reason(metric='lines')]}, {}),
            ({'reasons': [self.reason(owner='')]}, {}),
        ]
        for kw, base in bad:
            with self.subTest(kw=kw, base=base):
                args = dict(baseline=figures())
                args.update(base)
                code, out = self.run_ratchet(figures(), args.pop('baseline'), kw.get('reasons'), **args)
                self.assertEqual((code, out[0]), (Q.BAD, 'state=FAIL'))
        report = self.dir / 'x.json'
        report.write_text('{"rules_version": 1}')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(Q.main(['--metrics', str(report), '--baseline', str(self.dir / 'baseline.json')]), Q.BAD)

    def test_record_writes_figures_and_history(self):
        bpath = self.dir / 'b.json'
        bpath.write_text(json.dumps({'mode': 'enforce', 'rules_version': M.RULES_VERSION, 'metrics': None,
                                     'tolerance': {}, 'history': []}))
        report = self.dir / 'm.json'
        report.write_text(json.dumps({'rules_version': M.RULES_VERSION, 'commit': 'abc123', 'ratchet': figures()}))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(Q.main(['--metrics', str(report), '--baseline', str(bpath), '--record',
                                     '--today', TODAY]), Q.BAD)  # no reason
            self.assertEqual(Q.main(['--metrics', str(report), '--baseline', str(bpath), '--record',
                                     '--reason', 'first baseline', '--today', TODAY]), Q.OK)
        doc = json.loads(bpath.read_text())
        self.assertEqual(doc['metrics'], figures())
        self.assertEqual(doc['measured'], {'date': TODAY, 'commit': 'abc123'})
        self.assertEqual(doc['history'][0]['reason'], 'first baseline')
        Q.read_baseline(bpath)


class RepositoryQualityRatchetTests(unittest.TestCase):
    """The committed baseline and reasons file are valid, and CI runs the ratchet."""

    def test_committed_baseline_and_reasons_are_valid(self):
        base = Q.read_baseline(ROOT / 'scripts' / 'quality' / 'quality-baseline.json')
        self.assertEqual(base['mode'], 'enforce')
        self.assertIsNotNone(base['metrics'])
        self.assertTrue(base['measured']['commit'])
        Q.read_reasons(ROOT / 'scripts' / 'quality' / 'quality-reasons.json', Q.dt.date.today())

    def test_summary_and_ratchet_name_the_same_figures(self):
        report = {'python': {'complexity': {'max': 1, 'average': 1, 'over_10': 0, 'over_20': 0},
                             'function_size': {'over_150_lines': 0}, 'module_size': {'over_2000_lines': 0}},
                  'duplication': {'combined': {'percent': 0},
                                  'languages': {k: {'percent': 0} for k in M.DUP_LANGS}},
                  'structural_duplication': {'groups': 0}, 'imports': {'cycles': 0, 'modules_in_cycles': 0}}
        self.assertEqual(set(M.ratchet_summary(report)), set(Q.METRICS))

    def test_security_workflow_runs_the_ratchet_and_its_tests(self):
        text = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        self.assertIn('\n  code-quality:\n', text)
        block = re.split(r'\n  [a-z][a-z0-9-]*:\n', text.split('\n  code-quality:\n', 1)[1])[0]
        self.assertIn('python scripts/quality/quality_ratchet.py', block)
        self.assertIn('--github-output "$GITHUB_OUTPUT"', block)
        self.assertNotIn('continue-on-error', block)
        reg = text.split('\n  register:\n', 1)[1].split('\n  dependency-audit:\n', 1)[0]
        for t in ('scripts/quality/test_code_metrics.py', 'scripts/quality/test_quality_ratchet.py',
                  'scripts/bench/test_bench_profiles.py'):
            self.assertIn(t, reg)


if __name__ == '__main__':
    unittest.main()
