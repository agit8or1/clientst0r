"""The trust-v1 contract, drift and run matching. python3 -m unittest scripts/security/tests/test_trust.py"""
import contextlib
import copy
import datetime as dt
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import trust  # noqa: E402

FIXTURE = json.loads((HERE / 'trust-fixture.json').read_text())
NOW = dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc)
REPO = 'example/product'


class ContractTests(unittest.TestCase):
    def problems(self, change=None, kind=None):
        data = copy.deepcopy(FIXTURE)
        if change:
            change(data[kind][0] if kind else data)
        return trust.validate(data, REPO, NOW)

    def test_fixture_meets_the_contract(self):
        self.assertEqual(self.problems(), [])

    def test_root_is_checked(self):
        for name, value in (('schemaVersion', 2), ('schemaVersion', True), ('repo', 'Example/product'),
                            ('claims', None), ('policyUrl', 'http://example.com')):
            self.assertTrue(self.problems(lambda d, n=name, v=value: d.update({n: v})), name)
        self.assertTrue(self.problems(lambda d: d.pop('reportUrl')))
        self.assertTrue(trust.validate([], REPO, NOW))

    def test_verified_needs_evidence_commit_and_date(self):
        for name, value in (('evidence', []), ('commit', None), ('commit', '1111111'), ('reviewedAt', None)):
            self.assertTrue(self.problems(lambda i, n=name, v=value: i.update({n: v}), 'claims'), name)

    def test_values_are_checked(self):
        for name, value in (('status', 'green'), ('defaultState', 'yes'), ('id', 'Has Space'), ('summary', None),
                            ('reviewedAt', '2026-13-45T00:00:00Z'), ('reviewedAt', '2026-01-02 03:04'),
                            ('reviewedAt', '2027-01-01T00:00:00Z'), ('evidence', 'x'),
                            ('evidence', ['http://github.com/a']), ('evidence', ['https://user@github.com/a']),
                            ('evidence', ['https://evil.example/a'])):
            self.assertTrue(self.problems(lambda i, n=name, v=value: i.update({n: v}), 'claims'), (name, value))
        self.assertTrue(self.problems(lambda i: i.pop('limitations'), 'claims'))
        self.assertTrue(self.problems(lambda i: i.update(sha256='abc'), 'artifacts'))
        self.assertTrue(self.problems(lambda i: i.update(enabledByDefault='no'), 'connections'))

    def test_ids_are_unique(self):
        self.assertTrue(self.problems(lambda d: d['claims'].append(d['claims'][0])))

    def test_a_check_without_a_pass_is_never_verified(self):
        for result in ('fail', 'skipped', 'cancelled', 'unavailable', 'pending'):
            change = {'status': 'verified', 'result': result, 'commit': '1' * 40, 'reviewedAt': '2026-01-02T03:04:05Z',
                      'evidence': ['https://github.com/a']}
            self.assertTrue(self.problems(lambda i, c=change: i.update(c), 'checks'), result)


class RunTests(unittest.TestCase):
    CHECK = {'id': 'x', 'workflow': 'security.yml', 'event': 'push'}
    SHA = 'a' * 40

    def run_row(self, **kw):
        return {'head_sha': self.SHA, 'event': 'push', 'path': '.github/workflows/security.yml',
                'repository': {'full_name': trust.REPO}, 'status': 'completed', 'conclusion': 'success',
                'created_at': '2026-01-01T00:00:00Z', 'updated_at': '2026-01-01T00:10:00Z',
                'html_url': 'https://github.com/agit8or1/clientst0r/actions/runs/1', **kw}

    def result(self, *rows):
        row = trust.overlay(self.CHECK, list(rows), self.SHA, '1.0.0')
        return row['result'], row['status']

    def test_only_a_completed_success_is_green(self):
        self.assertEqual(self.result(self.run_row()), ('pass', 'verified'))
        for conclusion, want in (('failure', ('fail', 'failed')), ('cancelled', ('cancelled', 'unknown')),
                                 ('skipped', ('skipped', 'unknown')), ('neutral', ('unavailable', 'unknown')),
                                 (None, ('unavailable', 'unknown'))):
            self.assertEqual(self.result(self.run_row(conclusion=conclusion)), want)
        self.assertEqual(self.result(self.run_row(status='in_progress', conclusion=None)), ('pending', 'unknown'))
        self.assertEqual(self.result(), ('unavailable', 'unknown'))

    def test_other_runs_do_not_count(self):
        for other in ({'head_sha': 'b' * 40}, {'event': 'pull_request'}, {'path': '.github/workflows/other.yml'},
                      {'repository': {'full_name': 'fork/clientst0r'}}):
            self.assertEqual(self.result(self.run_row(**other)), ('unavailable', 'unknown'), other)

    def test_the_newest_run_wins(self):
        later = self.run_row(created_at='2026-01-02T00:00:00Z', conclusion='failure')
        self.assertEqual(self.result(self.run_row(), later), ('fail', 'failed'))


class SourceTests(unittest.TestCase):
    """Against a small repository made here."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inputs = self.root / 'security/trust/inputs'
        self.inputs.mkdir(parents=True)
        self.git('init', '-q', '-b', 'main')
        self.first = self.commit('def gate():\n    return True\n')
        self.git('tag', 'v1.0.0')
        names = {'ROOT': self.root, 'INPUTS': self.inputs, 'OUT': self.root / 'trust.json',
                 'DOC': self.root / 'doc/EVIDENCE.md'}
        for name, value in names.items():
            patcher = mock.patch.object(trust, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.claim()

    def git(self, *args):
        done = subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false',
                               '-c', 'tag.gpgsign=false', *args], cwd=self.root, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def commit(self, text):
        (self.root / 'gate.py').write_text(text)
        self.git('add', 'gate.py')
        self.git('commit', '-qm', 'x')
        return self.git('rev-parse', 'HEAD')

    def claim(self, **kw):
        row = {**FIXTURE['claims'][0], 'reviewedCommit': self.first, 'evidence': [{'path': 'gate.py', 'lines': '1-2'}],
               **kw}
        row.pop('commit')
        (self.inputs / 'claims-a.json').write_text(json.dumps([row]))

    def test_evidence_becomes_a_fixed_link(self):
        item = trust.build()['claims'][0]
        self.assertEqual(item['evidence'], [f'{trust.BLOB}{self.first}/gate.py#L1-L2'])
        self.assertEqual(item['status'], 'verified')

    def test_wrong_references_are_refused(self):
        for entry in ({'path': 'gone.py'}, {'path': 'gate.py', 'lines': '1-9'}, {'path': 'gate.py', 'lines': 'all'},
                      {'path': 'gate.py', 'test': 'T.test_missing'}):
            self.claim(evidence=[entry])
            with self.assertRaises(trust.TrustError):
                trust.build()

    def test_a_release_with_changed_code_makes_the_claim_stale(self):
        self.commit('def gate():\n    return False\n')
        self.assertEqual(trust.build()['claims'][0]['status'], 'verified')      # not released yet
        self.git('tag', 'v1.0.1')
        item = trust.build()['claims'][0]
        self.assertEqual(item['status'], 'stale')
        self.assertIn('gate.py', item['limitations'])

    def test_watched_code_needs_a_review(self):
        trust.review('gate.py', 'read it')
        self.assertEqual(trust.watch_problems(), [])
        (self.root / 'gate.py').write_text('changed')
        self.assertEqual(len(trust.watch_problems()), 1)
        with self.assertRaises(trust.TrustError):
            trust.review('gone.py', 'x')

    def test_a_missing_date_is_written_in_full(self):
        self.assertEqual(trust._day({'reviewedAt': None}), 'not reviewed')
        self.assertEqual(trust._day({'reviewedAt': '2026-01-31T10:00:00Z'}), '2026-01-31')

    def test_check_notices_edited_output(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(trust.main(['build']), 0)
            self.assertEqual(trust.main(['check']), 0)
            trust.DOC.write_text('edited')
            self.assertEqual(trust.main(['check']), 1)

    def test_the_release_commit_may_show_the_release_before(self):
        def run(cmd):
            with contextlib.redirect_stdout(io.StringIO()):
                return trust.main([cmd])
        self.assertEqual(run('build'), 0)
        self.commit('def gate():\n    return False\n')
        self.git('tag', 'v1.0.1')
        self.assertEqual(run('check'), 0)     # its own id can't be cited in it
        (self.root / 'other').write_text('x')
        self.git('add', 'other')
        self.git('commit', '-qm', 'next')
        self.assertEqual(run('check'), 1)     # the next commit has to show the new release
        self.assertEqual(run('build'), 0)
        self.assertEqual(run('check'), 0)

    def test_a_pass_from_the_last_release_is_not_carried_over(self):
        (self.inputs / 'checks.json').write_text(json.dumps([
            {'id': 'x', 'name': 'X', 'scope': 's', 'workflow': 'security.yml', 'event': 'push', 'result': 'unavailable',
             'status': 'unknown', 'limitations': ''}]))
        row = RunTests().run_row(head_sha=self.first)
        results = {'x': trust.overlay(RunTests.CHECK, [row], self.first, '1.0.0')}
        trust.OUT.write_text(json.dumps(trust.build(results)))
        self.assertEqual(trust.build(trust.carried_results())['checks'][0]['status'], 'verified')
        self.commit('x = 1\n')
        self.git('tag', 'v1.0.1')
        item = trust.build(trust.carried_results())['checks'][0]
        self.assertEqual((item['status'], item['commit']), ('stale', self.first))


if __name__ == '__main__':
    unittest.main()
