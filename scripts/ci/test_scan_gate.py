"""Tests for scripts/ci/scan_gate.py — every outcome, the register rules and SARIF validation.

Run:  python -m unittest scripts/ci/test_scan_gate.py
(also run in CI before the scans, and from the Django suite via core.tests.test_security_scanning).
"""
import argparse
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan_gate as G  # noqa: E402

TODAY = dt.date(2026, 12, 10)
SCHEMA = Path(__file__).resolve().parent / 'schemas' / 'sarif-schema-2.1.0.json'


def args(**kw):
    base = dict(block_severity='ERROR', min_severity='medium', min_confidence='medium', sarif=None, schema=None,
                require_category=None, max_age_days=8)
    base.update(kw)
    return argparse.Namespace(**base)


def semgrep_result(rule='python.lang.security.x', path='app/views.py', sev='ERROR', line=3):
    return {'check_id': rule, 'path': path, 'start': {'line': line}, 'extra': {'severity': sev}}


def sarif(results, ok=True):
    return {'version': '2.1.0', 'runs': [{
        'tool': {'driver': {'name': 'Semgrep OSS', 'rules': []}},
        'invocations': [{'executionSuccessful': ok}],
        'results': [{'ruleId': r['check_id'], 'level': 'error', 'message': {'text': 'x'},
                     'locations': [{'physicalLocation': {'artifactLocation': {'uri': r['path']},
                                                         'region': {'startLine': r['start']['line']}}}]}
                    for r in results]}]}


class _Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.reg = self.dir / 'reg.toml'
        self.reg.write_text('')

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        p = self.dir / name
        p.write_text(data if isinstance(data, str) else json.dumps(data))
        return p

    def run_gate(self, scanner, data, exit_code=0, **kw):
        report = self.write('report.json', data)
        return G.evaluate(scanner, report, exit_code, args(**kw), self.reg, self.dir, TODAY)


class ScanOutcomeTests(_Files):
    def test_clean_semgrep(self):
        code, lines = self.run_gate('semgrep', {'results': [], 'errors': []})
        self.assertEqual(code, G.CLEAN, lines)

    def test_blocking_finding(self):
        code, lines = self.run_gate('semgrep', {'results': [semgrep_result()], 'errors': []})
        self.assertEqual(code, G.FINDINGS)
        self.assertIn('app/views.py:3', '\n'.join(lines))

    def test_old_findings_are_not_exempt(self):
        # The full-tree verdict has no notion of "already on main": every ERROR finding blocks.
        code, _ = self.run_gate('semgrep', {'results': [semgrep_result(), semgrep_result(path='old/legacy.py')],
                                            'errors': []})
        self.assertEqual(code, G.FINDINGS)

    def test_warning_and_test_code_are_reported_not_blocking(self):
        code, lines = self.run_gate('semgrep', {'results': [semgrep_result(sev='WARNING'),
                                                            semgrep_result(path='app/tests/test_x.py')],
                                                'errors': []})
        self.assertEqual(code, G.CLEAN, lines)
        self.assertIn('2 finding(s) below the blocking threshold', '\n'.join(lines))

    def test_timeout_is_an_incomplete_scan(self):
        code, lines = self.run_gate('semgrep', {'results': [], 'errors': [
            {'type': 'Timeout', 'level': 'warn', 'path': 'big.py', 'rule_id': 'r'}]})
        self.assertEqual(code, G.PARTIAL)
        self.assertIn('Incomplete scan', '\n'.join(lines))

    def test_python_syntax_error_is_incomplete_but_template_is_noted(self):
        code, _ = self.run_gate('semgrep', {'results': [], 'errors': [
            {'type': ['Syntax error', []], 'level': 'warn', 'path': 'app/x.py'}]})
        self.assertEqual(code, G.PARTIAL)
        code, lines = self.run_gate('semgrep', {'results': [], 'errors': [
            {'type': 'Syntax error', 'level': 'warn', 'path': 'templates/x.html'},
            {'type': ['PartialParsing', []], 'level': 'warn', 'path': 'app/y.py'}]})
        self.assertEqual(code, G.CLEAN, lines)

    def test_crashed_scanner(self):
        code, lines = self.run_gate('semgrep', {'results': [], 'errors': []}, exit_code=2)
        self.assertEqual(code, G.SCANNER)
        self.assertIn('not a clean run', '\n'.join(lines))

    def test_missing_and_malformed_reports(self):
        code, _ = G.evaluate('semgrep', self.dir / 'nope.json', 0, args(), self.reg, self.dir, TODAY)
        self.assertEqual(code, G.MALFORMED)
        self.assertEqual(self.run_gate('semgrep', '{"results": [')[0], G.MALFORMED)
        self.assertEqual(self.run_gate('semgrep', {'results': []})[0], G.MALFORMED)
        self.assertEqual(self.run_gate('bandit', {'results': [], 'errors': []}, exit_code=1)[0], G.MALFORMED)

    def test_sarif_must_match_the_json(self):
        results = [semgrep_result()]
        s = self.write('s.sarif', sarif([]))
        code, lines = self.run_gate('semgrep', {'results': results, 'errors': []}, sarif=str(s))
        self.assertEqual(code, G.PARTIAL, lines)
        s = self.write('s.sarif', sarif(results, ok=False))
        self.assertEqual(self.run_gate('semgrep', {'results': results, 'errors': []}, sarif=str(s))[0], G.PARTIAL)
        s = self.write('s.sarif', {'version': '2.1.0', 'runs': [{'tool': {'driver': {'name': 'x'}}}]})
        self.assertEqual(self.run_gate('semgrep', {'results': [], 'errors': []}, sarif=str(s))[0], G.MALFORMED)

    def test_sarif_schema(self):
        good = self.write('g.sarif', sarif([semgrep_result()]))
        self.assertEqual(G.validate_sarif(good, SCHEMA if self._has_jsonschema() else None), ([], []))
        bad = self.write('b.sarif', dict(sarif([]), version='9'))
        self.assertTrue(G.validate_sarif(bad)[0])

    @staticmethod
    def _has_jsonschema():
        try:
            import jsonschema  # noqa: F401
        except ImportError:
            return False
        return True

    def test_bandit_thresholds(self):
        data = {'errors': [], 'results': [
            {'test_id': 'B608', 'filename': './app/q.py', 'line_number': 4, 'issue_severity': 'MEDIUM',
             'issue_confidence': 'MEDIUM'},
            {'test_id': 'B105', 'filename': './app/q.py', 'line_number': 5, 'issue_severity': 'LOW',
             'issue_confidence': 'MEDIUM'},
            {'test_id': 'B608', 'filename': './app/tests.py', 'line_number': 5, 'issue_severity': 'MEDIUM',
             'issue_confidence': 'HIGH'}]}
        code, lines = self.run_gate('bandit', data, exit_code=1)
        self.assertEqual(code, G.FINDINGS)
        self.assertIn('| B608 | app/q.py:4 |', '\n'.join(lines))
        self.assertNotIn('app/tests.py', '\n'.join(lines))
        data['errors'] = [{'filename': './broken.py', 'reason': 'syntax error'}]
        self.assertEqual(self.run_gate('bandit', data, exit_code=1)[0], G.PARTIAL)

    def test_ruff_blocking_set(self):
        root = str(self.dir)
        data = [{'code': 'S602', 'filename': f'{root}/app/run.py', 'location': {'row': 2}, 'message': 'shell'},
                {'code': 'S105', 'filename': f'{root}/app/run.py', 'location': {'row': 3}, 'message': 'pw'}]
        code, lines = self.run_gate('ruff', data, exit_code=1)
        self.assertEqual(code, G.FINDINGS)
        self.assertIn('S602 | app/run.py:2', '\n'.join(lines))
        self.assertEqual(self.run_gate('ruff', data[1:], exit_code=1)[0], G.CLEAN)
        self.assertEqual(self.run_gate('ruff', data, exit_code=2)[0], G.SCANNER)

    def test_trivy_blocks_fixable_high(self):
        data = {'SchemaVersion': 2, 'Results': [{'Target': 'requirements.txt', 'Vulnerabilities': [
            {'VulnerabilityID': 'CVE-1', 'PkgName': 'a', 'Severity': 'HIGH', 'FixedVersion': '2'},
            {'VulnerabilityID': 'CVE-2', 'PkgName': 'b', 'Severity': 'CRITICAL', 'FixedVersion': ''},
            {'VulnerabilityID': 'CVE-3', 'PkgName': 'c', 'Severity': 'MEDIUM', 'FixedVersion': '1'}]}]}
        code, lines = self.run_gate('trivy', data, block_severity='HIGH,CRITICAL')
        self.assertEqual(code, G.FINDINGS)
        text = '\n'.join(lines)
        self.assertIn('CVE-1', text)
        self.assertNotIn('CVE-2', text)

    def test_osv_and_advisory_exceptions(self):
        data = {'results': [{'source': {'path': 'r.txt'}, 'packages': [
            {'package': {'name': 'quill', 'version': '2.0.3'},
             'vulnerabilities': [{'id': 'GHSA-v3m3-f69x-jf25', 'aliases': ['CVE-2025-15056']}]}]}]}
        self.assertEqual(self.run_gate('osv', data, exit_code=1)[0], G.FINDINGS)
        self.reg.write_text('[[exception]]\nid = "CVE-2025-15056"\npackage = "quill"\nreason = "r"\n'
                            'mitigation = "m"\nowner = "o"\nexpires = 2027-01-01\n')
        self.assertEqual(self.run_gate('osv', data, exit_code=1)[0], G.CLEAN)
        self.assertEqual(self.run_gate('osv', data, exit_code=127)[0], G.SCANNER)

    def test_code_scanning(self):
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        alert = {'number': 7, 'tool': {'name': 'CodeQL'},
                 'rule': {'id': 'py/full-ssrf', 'security_severity_level': 'critical', 'severity': 'error'},
                 'most_recent_instance': {'location': {'path': 'app/x.py', 'start_line': 9}}}
        medium = dict(alert, rule={'id': 'py/url-redirection', 'security_severity_level': 'medium'})
        analyses = [{'category': '/language:python', 'created_at': now, 'error': ''}]
        code, _ = self.run_gate('code-scanning', {'alerts': [alert, medium], 'analyses': analyses},
                                require_category=['/language:python'])
        self.assertEqual(code, G.FINDINGS)
        code, _ = self.run_gate('code-scanning', {'alerts': [medium], 'analyses': analyses},
                                require_category=['/language:python'])
        self.assertEqual(code, G.CLEAN)
        code, lines = self.run_gate('code-scanning', {'alerts': [], 'analyses': analyses},
                                    require_category=['/language:python', '/language:javascript-typescript'])
        self.assertEqual(code, G.PARTIAL)
        self.assertIn('javascript-typescript', '\n'.join(lines))
        old = [{'category': '/language:python', 'created_at': '2026-01-01T00:00:00Z', 'error': ''}]
        self.assertEqual(self.run_gate('code-scanning', {'alerts': [], 'analyses': old},
                                       require_category=['/language:python'])[0], G.PARTIAL)

    def test_scorecard_alert_needs_its_own_register_entry(self):
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        alert = {'number': 8, 'tool': {'name': 'Scorecard'},
                 'rule': {'id': 'CodeReviewID', 'security_severity_level': 'high', 'severity': 'error'},
                 'most_recent_instance': {'location': {'path': G.SCORECARD_PATH, 'start_line': 1}}}
        other = dict(alert, number=9, rule=dict(alert['rule'], id='TokenPermissionsID'))
        entry = ('[[finding]]\ntool = "{tool}"\nrule = "CodeReviewID"\npath = "' + G.SCORECARD_PATH + '"\ncount = 1\n'
                 'reason = "reviewed"\nowner = "security"\nexpires = 2027-06-01\n')

        def gate(*alerts):
            data = {'alerts': list(alerts), 'analyses': [{'category': 'semgrep', 'created_at': now, 'error': ''}]}
            return self.run_gate('code-scanning', data, require_category=['semgrep'])[0]
        self.assertEqual(gate(alert), G.FINDINGS)
        self.reg.write_text(entry.format(tool='semgrep'))
        self.assertEqual(gate(alert), G.FINDINGS, 'an entry for another tool does not cover it')
        self.reg.write_text(entry.format(tool='scorecard'))
        self.assertEqual(gate(alert), G.CLEAN)
        self.assertEqual(gate(alert, other), G.FINDINGS, 'other Scorecard checks still block')


class RegisterTests(_Files):
    ENTRY = ('[[finding]]\ntool = "semgrep"\nrule = "python.lang.security.x"\npath = "app/views.py"\ncount = {count}\n'
             'reason = "reviewed"\nowner = "security"\nexpires = {expires}\n')

    def test_entry_covers_up_to_count(self):
        self.reg.write_text(self.ENTRY.format(count=1, expires='2027-06-01'))
        self.assertEqual(self.run_gate('semgrep', {'results': [semgrep_result()], 'errors': []})[0], G.CLEAN)
        two = [semgrep_result(line=3), semgrep_result(line=9)]
        code, lines = self.run_gate('semgrep', {'results': two, 'errors': []})
        self.assertEqual(code, G.FINDINGS, 'a new occurrence beyond the reviewed count must block')

    def test_entry_is_per_file_and_rule(self):
        self.reg.write_text(self.ENTRY.format(count=5, expires='2027-06-01'))
        self.assertEqual(self.run_gate('semgrep', {'results': [semgrep_result(path='app/other.py')],
                                                   'errors': []})[0], G.FINDINGS)

    def test_expired_entry_stops_applying_and_fails_the_register_check(self):
        self.reg.write_text(self.ENTRY.format(count=1, expires='2026-12-01'))
        code, lines = self.run_gate('semgrep', {'results': [semgrep_result()], 'errors': []})
        self.assertEqual(code, G.FINDINGS)
        self.assertIn('Expired register entries', '\n'.join(lines))
        self.assertEqual(G.check_register(self.reg, TODAY)[0], G.REGISTER)

    def test_register_validation(self):
        bad = {
            'wildcard path': self.ENTRY.format(count=1, expires='2027-01-01').replace('app/views.py', 'app/*.py'),
            'directory': self.ENTRY.format(count=1, expires='2027-01-01').replace('app/views.py', 'app/'),
            'missing reason': self.ENTRY.format(count=1, expires='2027-01-01').replace('reason = "reviewed"\n', ''),
            'zero count': self.ENTRY.format(count=0, expires='2027-01-01'),
            'unknown tool': self.ENTRY.format(count=1, expires='2027-01-01').replace('"semgrep"', '"grep"'),
            'too far ahead': self.ENTRY.format(count=1, expires='2028-06-01'),
            'unknown table': '[[mute]]\nrule = "x"\n',
            'duplicate': self.ENTRY.format(count=1, expires='2027-01-01') * 2,
        }
        for name, text in bad.items():
            with self.subTest(name):
                self.reg.write_text(text)
                self.assertEqual(G.check_register(self.reg, TODAY)[0], G.REGISTER)
        self.reg.write_text(self.ENTRY.format(count=1, expires='2027-01-01'))
        self.assertEqual(G.check_register(self.reg, TODAY)[0], G.CLEAN)

    def test_is_test_path(self):
        for p in ('a/tests/x.py', 'a/tests.py', 'a/test_x.py', 'a/tests_x.py', 'security_tests/x.py', 'x_test.py'):
            self.assertTrue(G.is_test_path(p), p)
        for p in ('a/views.py', 'scripts/run.py', 'core/testing_tools.py', 'a/contest.py'):
            self.assertFalse(G.is_test_path(p), p)


def sc(code=2086, path='install.sh', line=4, level='info'):
    return {'file': path, 'line': line, 'endLine': line, 'column': 1, 'endColumn': 2, 'level': level,
            'code': code, 'message': 'x', 'fix': None}


def hl(code='DL3008', path='Dockerfile', line=3, level='warning'):
    return {'code': code, 'column': 1, 'file': path, 'level': level, 'line': line, 'message': 'x'}


class LintBaselineTests(_Files):
    """ShellCheck and Hadolint: no new findings (roadmap 117.156)."""

    def setUp(self):
        super().setUp()
        self.base = self.dir / 'baseline.json'
        self.base.write_text(json.dumps({'_comment': ['x'], 'shellcheck': {'install.sh': {'SC2086': 2}},
                                         'hadolint': {'Dockerfile': {'DL3008': 1}}}))

    def gate(self, scanner, data, exit_code=1):
        return self.run_gate(scanner, data, exit_code, baseline=self.base)

    def test_clean_run(self):
        self.assertEqual(self.gate('shellcheck', {'comments': []}, 0)[0], G.CLEAN)
        self.assertEqual(self.gate('hadolint', [], 0)[0], G.CLEAN)

    def test_baseline_findings_are_debt_not_blocking(self):
        a = args(baseline=self.base)
        code, lines = G.evaluate('shellcheck', self.write('r.json', {'comments': [sc(line=1), sc(line=9)]}), 1, a,
                                 self.reg, self.dir, TODAY)
        self.assertEqual(code, G.CLEAN, lines)
        self.assertEqual(a.debt, 2)
        self.assertIn('Baseline debt', '\n'.join(lines))
        self.assertEqual(self.gate('hadolint', [hl()])[0], G.CLEAN)

    def test_one_more_than_the_baseline_blocks_the_whole_group(self):
        code, lines = self.gate('shellcheck', {'comments': [sc(line=1), sc(line=2), sc(line=3)]})
        self.assertEqual(code, G.FINDINGS)
        self.assertIn('3 blocking finding(s) not in the lint baseline', '\n'.join(lines))
        self.assertEqual(self.gate('hadolint', [hl(line=1), hl(line=2)])[0], G.FINDINGS)

    def test_new_rule_or_new_file_blocks(self):
        self.assertEqual(self.gate('shellcheck', {'comments': [sc(code=2046)]})[0], G.FINDINGS)
        self.assertEqual(self.gate('shellcheck', {'comments': [sc(path='deploy/new.sh')]})[0], G.FINDINGS)
        self.assertEqual(self.gate('hadolint', [hl(path='.oss-scanner/Dockerfile')])[0], G.FINDINGS)
        # Every level counts, and a script under tests/ is not exempt.
        self.assertEqual(self.gate('shellcheck', {'comments': [sc(code=2129, level='style',
                                                                   path='scripts/tests/run.sh')]})[0], G.FINDINGS)

    def test_no_baseline_file_means_everything_is_new(self):
        code, _ = self.run_gate('shellcheck', {'comments': [sc()]}, 1, baseline=self.dir / 'none.json')
        self.assertEqual(code, G.FINDINGS)

    def test_paid_debt_is_reported_as_lowerable(self):
        code, lines = self.gate('shellcheck', {'comments': [sc()]})
        self.assertEqual(code, G.CLEAN)
        self.assertIn('install.sh SC2086 2 -> 1', '\n'.join(lines))

    def test_parse_failure_is_incomplete(self):
        self.assertEqual(self.gate('shellcheck', {'comments': [sc(code=1073, level='error')]})[0], G.PARTIAL)
        self.assertEqual(self.gate('hadolint', [hl(code='DL1000', level='error')])[0], G.PARTIAL)

    def test_scanner_failure_and_malformed_output(self):
        self.assertEqual(self.gate('shellcheck', {'comments': []}, 2)[0], G.SCANNER)
        self.assertEqual(self.gate('hadolint', [], 3)[0], G.SCANNER)
        self.assertEqual(self.gate('shellcheck', [])[0], G.MALFORMED)
        self.assertEqual(self.gate('hadolint', {'comments': []})[0], G.MALFORMED)
        self.assertEqual(self.gate('hadolint', '')[0], G.MALFORMED)
        self.assertEqual(self.gate('shellcheck', {'comments': [{'file': 'x.sh'}]})[0], G.MALFORMED)

    def test_invalid_baseline_is_refused(self):
        for bad in ({'shellcheck': {'deploy/*.sh': {'SC2086': 1}}}, {'shellcheck': {'a.sh': {'SC2086': 0}}},
                    {'pylint': {}}, 'not json'):
            with self.subTest(bad=bad):
                self.base.write_text(bad if isinstance(bad, str) else json.dumps(bad))
                self.assertEqual(self.gate('shellcheck', {'comments': []}, 0)[0], G.REGISTER)

    def test_baseline_counts_and_github_output(self):
        report = self.write('sc.json', {'comments': [sc(), sc(line=7), sc(code=2046, path='a.sh')]})
        self.assertEqual(G.baseline_counts(G.parse_shellcheck(json.loads(report.read_text()), self.dir, None)[0]),
                         {'a.sh': {'SC2046': 1}, 'install.sh': {'SC2086': 2}})
        out = self.dir / 'out.txt'
        code = G.main(['shellcheck', '--report', str(report), '--scanner-exit', '1', '--baseline', str(self.base),
                       '--register', str(self.reg), '--root', str(self.dir), '--github-output', str(out)])
        self.assertEqual(code, G.FINDINGS)
        self.assertEqual(out.read_text(), 'state=blocking-findings\ndebt=2\n')

    def test_repository_baseline_is_valid(self):
        root = Path(__file__).resolve().parents[2]
        for tool in G.BASELINE_TOOLS:
            entries = G.load_baseline(root / G.DEFAULT_BASELINE, tool)
            self.assertIsInstance(entries, dict, tool)
            missing = sorted({p for _, p in entries if not (root / p).is_file()})
            self.assertEqual(missing, [], f'{tool}: remove baseline entries for files that are gone')

    def test_repository_baseline_is_paid_off(self):
        # 117.157 / 117.158 (2026-12-20): every ShellCheck and Hadolint finding was fixed or accepted inline with
        # a reason, so the baseline is empty; debt may never be added back (fix the finding instead).
        root = Path(__file__).resolve().parents[2]
        for tool in G.BASELINE_TOOLS:
            self.assertEqual(G.load_baseline(root / G.DEFAULT_BASELINE, tool), {}, tool)


if __name__ == '__main__':
    unittest.main()
