"""Tests for scripts/ci/audit_report.py — check states, versions, test counts and the workflow wiring.

Run:  python -m unittest scripts/ci/test_audit_report.py
(also run in security.yml's register job and from the Django suite via core.tests.test_security_scanning).
"""
import datetime as dt
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_report as R  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
JOBS = sorted({c[4] for c in R.CHECKS})


def needs(result='success', **overrides):
    """A needs object where every job has `result` and every step output is its outcome."""
    out = {}
    for c in R.CHECKS:
        job, output = c[4], c[5]
        entry = out.setdefault(job, {'result': result, 'outputs': {}})
        if output:
            entry['outputs'][output] = result
    for job, value in overrides.items():
        out[job.replace('_', '-')] = value
    return out


def states(report):
    return {c['id']: c['state'] for c in report['checks']}


class StateTests(unittest.TestCase):
    def build(self, n, event='push'):
        return R.build(n, event, 'o/r', 'a' * 40, now=dt.datetime(2026, 12, 19, tzinfo=dt.timezone.utc))

    def test_all_pass_on_push_and_full_scans_not_applicable(self):
        r = self.build(needs())
        s = states(r)
        self.assertEqual(s['semgrep-diff'], 'PASS')
        for cid in ('semgrep-full', 'gitleaks-history', 'trufflehog', 'code-scanning'):
            self.assertEqual(s[cid], 'NOT APPLICABLE', cid)
        self.assertEqual(r['overall'], 'PASS')
        self.assertEqual(r['version'], R.read_version())
        self.assertEqual(r['date'], '2026-12-19T00:00:00Z')

    def test_schedule_turns_the_diff_checks_not_applicable(self):
        s = states(self.build(needs(), event='schedule'))
        self.assertEqual(s['semgrep-diff'], 'NOT APPLICABLE')
        self.assertEqual(s['gitleaks-commits'], 'NOT APPLICABLE')
        self.assertEqual(s['code-scanning'], 'PASS')

    def test_skipped_or_cancelled_is_never_pass(self):
        for result in ('skipped', 'cancelled', ''):
            with self.subTest(result=result):
                r = self.build(needs(trivy_fs={'result': result, 'outputs': {}}))
                self.assertEqual(states(r)['trivy-fs'], 'NOT RUN')
                self.assertEqual(r['overall'], 'NOT RUN')

    def test_step_outcomes_split_a_job(self):
        n = needs(python_sast={'result': 'failure', 'outputs': {'bandit': 'success', 'ruff': 'failure',
                                                                 'unused': 'success'}})
        s = states(self.build(n))
        self.assertEqual((s['bandit'], s['ruff-security'], s['ruff-unused']), ('PASS', 'FAIL', 'PASS'))
        self.assertEqual(self.build(n)['overall'], 'FAIL')

    def test_a_step_stopped_by_an_earlier_failure_is_not_run(self):
        n = needs(dependency_audit={'result': 'failure',
                                    'outputs': {'pip_audit': 'failure,skipped,skipped', 'osv': 'skipped'}})
        s = states(self.build(n))
        self.assertEqual((s['pip-audit'], s['osv-scanner']), ('FAIL', 'NOT RUN'))
        n = needs(dependency_audit={'result': 'failure', 'outputs': {'pip_audit': 'success,success,skipped',
                                                                     'osv': 'failure'}})
        self.assertEqual(states(self.build(n))['pip-audit'], 'NOT RUN')

    def test_steps_passed_in_a_cancelled_job_are_not_a_pass(self):
        n = needs(python_sast={'result': 'cancelled', 'outputs': {'bandit': 'success', 'ruff': 'success',
                                                                   'unused': 'cancelled'}})
        s = states(self.build(n))
        self.assertEqual((s['bandit'], s['ruff-unused']), ('NOT RUN', 'NOT RUN'))

    def test_baseline_debt_is_a_warning(self):
        n = needs(shell_docker_lint={'result': 'success', 'outputs': {
            'shellcheck': 'success', 'shellcheck_debt': '49', 'hadolint': 'success', 'hadolint_debt': '0'}})
        r = self.build(n)
        s = states(r)
        self.assertEqual((s['shellcheck'], s['hadolint']), ('WARNING', 'PASS'))
        self.assertEqual(r['overall'], 'WARNING')

    def test_missing_job_is_unavailable(self):
        n = needs()
        del n['sbom']
        r = self.build(n)
        self.assertEqual(states(r)['sbom'], 'UNAVAILABLE')
        self.assertEqual(r['overall'], 'NOT RUN')

    def test_malformed_needs(self):
        with self.assertRaises(R.BadInput):
            self.build([])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'needs.json'
            p.write_text('not json')
            self.assertEqual(R.main(['--needs', str(p), '--event', 'push', '--repository', 'o/r', '--sha', 'x']), 2)

    def test_every_state_is_known_and_counted(self):
        r = self.build(needs())
        self.assertEqual(set(r['counts']), set(R.STATES))
        self.assertEqual(sum(r['counts'].values()), len(R.CHECKS))
        self.assertTrue({c['state'] for c in r['checks']} <= set(R.STATES))


class OutputTests(unittest.TestCase):
    def test_versions_come_from_the_pins(self):
        v = R.tool_versions(ROOT)
        for c in R.CHECKS:
            src = c[3]
            if src[0] != 'literal':
                self.assertIn(src, v, f'{c[0]}: no pinned version found for {src}')
        self.assertRegex(v[('fetch', 'shellcheck')], r'^\d+\.\d+')
        self.assertRegex(v[('pip', 'semgrep')], r'^\d+\.\d+')

    def test_unittest_counts(self):
        self.assertEqual(R.unittest_counts('...\nRan 31 tests in 0.2s\n\nOK (skipped=2)\n'),
                         {'run': 31, 'failures': 0, 'errors': 0, 'skipped': 2})
        self.assertEqual(R.unittest_counts('Ran 5 tests in 1s\n\nFAILED (failures=1, errors=2)\n'),
                         {'run': 5, 'failures': 1, 'errors': 2, 'skipped': 0})
        self.assertEqual(R.unittest_counts(''), {'run': 0, 'failures': 0, 'errors': 0, 'skipped': 0})

    def test_json_and_markdown_written(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            n = needs()
            n['register']['outputs']['tests'] = json.dumps({'run': 40, 'failures': 0, 'errors': 0, 'skipped': 0})
            (d / 'needs.json').write_text(json.dumps(n))
            code = R.main(['--needs', str(d / 'needs.json'), '--event', 'push', '--repository', 'o/r',
                           '--sha', 'b' * 40, '--json', str(d / 'r.json'), '--summary', str(d / 's.md')])
            self.assertEqual(code, 0)
            report = json.loads((d / 'r.json').read_text())
            for key in ('repository', 'version', 'commit', 'date', 'overall', 'checks'):
                self.assertIn(key, report)
            reg = next(c for c in report['checks'] if c['id'] == 'register')
            self.assertEqual(reg['tests']['run'], 40)
            self.assertIn('| ShellCheck: no new findings', (d / 's.md').read_text())


class WorkflowWiringTests(unittest.TestCase):
    """security.yml's audit-report job waits for every other job and every check names a real job and step."""

    def setUp(self):
        self.text = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        self.jobs = re.findall(r'^  ([a-z][a-z0-9-]*):\n', self.text.split('\njobs:\n', 1)[1], re.M)

    def test_report_job_needs_every_job_and_always_runs(self):
        block = self.text.split('\n  audit-report:\n', 1)[1]
        needs_list = re.search(r'needs: \[([^\]]+)\]', block).group(1)
        listed = {j.strip() for j in needs_list.replace('\n', ' ').split(',')}
        self.assertEqual(listed, set(self.jobs) - {'audit-report'})
        self.assertIn('if: always()', block.split('steps:', 1)[0])
        self.assertEqual(set(JOBS), set(self.jobs) - {'audit-report'}, 'every job needs a check in CHECKS')

    def test_every_step_output_exists(self):
        for c in R.CHECKS:
            job, output = c[4], c[5]
            if output is None:
                continue
            block = self.text.split(f'\n  {job}:\n', 1)[1].split('\n    steps:', 1)[0]
            self.assertRegex(block, rf'\n      {re.escape(output)}: \$\{{\{{', f'{job} lacks output {output}')
        for ref in re.findall(r'steps\.([a-z_]+)\.(?:outcome|outputs)', self.text):
            self.assertRegex(self.text, rf'\n\s+id: {ref}\n', f'no step with id {ref}')


if __name__ == '__main__':
    unittest.main()
