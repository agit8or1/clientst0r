"""Security scanning in CI stays complete and fail-closed (roadmap 117.12-117.16).

Runs the scan-gate tests in the Django suite too (scripts/ci is not an app) and checks the repository's own
policy: the exceptions register is valid and unexpired, no security workflow hides a failure, every third-party
action is pinned to a full commit SHA, every workflow starts from read-only permissions, CodeQL covers all three
languages, and the image is scanned before it is pushed.
"""
import datetime as dt
import re
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
sys.path.insert(0, str(ROOT / 'scripts' / 'ci'))
import scan_gate  # noqa: E402
from test_scan_gate import LintBaselineTests, RegisterTests, ScanOutcomeTests  # noqa: E402,F401
from test_audit_report import OutputTests, StateTests, WorkflowWiringTests  # noqa: E402,F401
from test_coverage_ratchet import RatchetTests, RepositoryCoverageConfigTests  # noqa: E402,F401

WORKFLOWS = sorted((ROOT / '.github' / 'workflows').glob('*.yml'))


class RepositoryScanPolicyTests(SimpleTestCase):
    def test_register_is_valid_and_unexpired(self):
        code, lines = scan_gate.check_register(ROOT / '.github' / 'security-exceptions.toml', dt.date.today())
        self.assertEqual(code, scan_gate.CLEAN, '\n'.join(lines))

    def test_register_entries_point_at_existing_files(self):
        reg = scan_gate.load_register(ROOT / '.github' / 'security-exceptions.toml')
        repo_wide = [e for e in reg['findings'] if e['tool'] == 'scorecard' and e['path'] == scan_gate.SCORECARD_PATH]
        missing = [e['path'] for e in reg['findings'] if e['tool'] != 'osv' and e not in repo_wide
                   and not (ROOT / e['path']).exists()]
        self.assertEqual(missing, [], 'remove register entries whose file is gone')

    def test_security_workflows_never_swallow_failures(self):
        for name in ('security.yml', 'codeql.yml', 'docker-image.yml', 'codeql-retry.yml'):
            text = (ROOT / '.github' / 'workflows' / name).read_text()
            self.assertNotRegex(text, r'\|\|\s*true', name)
            self.assertNotIn('continue-on-error: true', text, name)

    def test_every_action_is_pinned_to_a_commit(self):
        for wf in WORKFLOWS:
            for m in re.finditer(r'^\s*(?:-\s*)?uses:\s*(\S+)', wf.read_text(), re.M):
                ref = m.group(1)
                if ref.startswith('./'):
                    continue
                self.assertRegex(ref, r'@[0-9a-f]{40}$', f'{wf.name}: {ref} is not pinned to a full SHA')

    def test_every_workflow_starts_read_only(self):
        for wf in WORKFLOWS:
            text = wf.read_text()
            top = re.search(r'^permissions:\s*\n((?:  .*\n)+)', text, re.M)
            self.assertIsNotNone(top, f'{wf.name}: no top-level permissions block')
            grants = dict(re.findall(r'^  ([a-z-]+):\s*(\w+)', top.group(1), re.M))
            writes = {k for k, v in grants.items() if v == 'write'}
            self.assertEqual(writes, set(), f'{wf.name}: write access belongs on the job that needs it')
            if wf.name == 'scorecard.yml':
                self.assertEqual(grants, {'contents': 'read'}, 'Scorecard grants belong on the analysis job')

    def test_codeql_covers_all_languages_and_retries_infrastructure_failures(self):
        text = (ROOT / '.github' / 'workflows' / 'codeql.yml').read_text()
        self.assertIn('language: [javascript-typescript, actions]', text)
        # 117.164: Python in slices of the default suite on the full database, checked and merged into
        # one /language:python upload (no part uploads on its own).
        self.assertIn('part: [taint-a, taint-b, redos, rest]', text)
        self.assertIn('disable-default-queries: true', text)
        self.assertIn('upload: never', text)
        self.assertIn('scripts/ci/codeql_partition.py', text)
        self.assertIn('github merge-results', text)
        self.assertIn("category: '/language:python'", text.split('python-results:')[1])
        self.assertNotIn('paths:', text, 'a path-limited part would drop data flow between modules')
        for part in ('taint-a', 'taint-b', 'rest'):
            self.assertTrue((ROOT / '.github' / 'codeql' / f'python-part-{part}.qls').is_file(), part)
        retry = (ROOT / '.github' / 'workflows' / 'codeql-retry.yml').read_text()
        self.assertIn('run_attempt == 1', retry)
        self.assertIn('(.steps | length) == 0', retry)
        sec = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        for cat in ('/language:python', '/language:javascript-typescript', '/language:actions', 'semgrep'):
            self.assertIn(f'--require-category {cat}', sec)

    def test_scanners_run_through_the_gate(self):
        sec = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        for scanner in ('semgrep', 'bandit', 'ruff', 'osv', 'trivy', 'code-scanning', 'register'):
            self.assertIn(f'scan_gate.py {scanner}', sec)
        self.assertIn('--schema scripts/ci/schemas/sarif-schema-2.1.0.json', sec)
        self.assertIn('gitleaks git', sec)
        self.assertIn('trufflehog git', sec)
        self.assertIn('--require-hashes', sec)

    def test_semgrep_runs_the_wider_rule_sets_in_both_scans(self):
        """117.58: default, Django, JavaScript and secrets rules block next to OWASP Top 10 and Python."""
        sec = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        m = re.search(r'^\s*SEMGREP_RULESETS:\s*(.+)$', sec, re.M)
        self.assertIsNotNone(m, 'the semgrep job names its rule sets in SEMGREP_RULESETS')
        self.assertEqual(set(m.group(1).split()), {'p/default', 'p/django', 'p/javascript', 'p/secrets',
                                                  'p/owasp-top-ten', 'p/python'})
        # Both the baseline scan and the weekly full-tree scan build their arguments from that list.
        self.assertEqual(sec.count('read -ra SETS <<< "$SEMGREP_RULESETS"'), 2)
        self.assertNotIn('--block-severity WARNING', sec)

    def test_image_is_scanned_before_it_is_pushed(self):
        text = (ROOT / '.github' / 'workflows' / 'docker-image.yml').read_text()
        self.assertLess(text.index('trivy image'), text.index('Build (+ push on main / tag)'))
        self.assertIn('scan_gate.py trivy', text)

    def test_published_image_is_signed_and_verified(self):
        """117.56: keyless cosign signature of the pushed digest, verified before the job goes on."""
        text = (ROOT / '.github' / 'workflows' / 'docker-image.yml').read_text()
        self.assertIn('scripts/ci/fetch_tool.sh cosign', text)
        self.assertIn('cosign sign --yes "$IMAGE"', text)
        self.assertIn('@${{ steps.build.outputs.digest }}', text)   # by digest, never by a movable tag
        self.assertIn('cosign verify --certificate-identity "$IDENTITY"', text)
        self.assertIn('--certificate-oidc-issuer https://token.actions.githubusercontent.com', text)
        self.assertLess(text.index('Build (+ push on main / tag)'), text.index('cosign sign'))
        self.assertLess(text.index('cosign sign'), text.index('Verify the signature (blocking)'))
        self.assertRegex(text, r'id-token: write')
        script = (ROOT / 'scripts' / 'verify_image_signature.sh').read_text()
        self.assertIn('--certificate-oidc-issuer https://token.actions.githubusercontent.com', script)
        self.assertIn('docker-image\\.yml@refs/(heads/main|tags/v', script)

    def test_base_image_is_pinned_by_digest(self):
        for line in (ROOT / 'Dockerfile').read_text().splitlines():
            if line.startswith('FROM '):
                self.assertRegex(line, r'@sha256:[0-9a-f]{64}')

    def test_unused_imports_and_variables_block_in_production_code(self):
        """51.128: F401/F841 were cleared from production code; CI keeps them at zero."""
        sec = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        self.assertIn('ruff check --isolated --select F401,F841 --no-cache', sec)
        self.assertNotIn('--exit-zero', sec)

    def test_offline_analysis_image_runs_unprivileged(self):
        """51.119: the review image's last USER is a non-root account that owns the checkout."""
        text = (ROOT / '.oss-scanner' / 'Dockerfile').read_text()
        users = re.findall(r'^USER\s+(\S+)', text, re.M)
        self.assertTrue(users, 'the analysis image needs a USER instruction')
        self.assertNotIn(users[-1].split(':')[0], ('root', '0'))
        # 117.158: USER by uid (Hadolint DL3066); 10001 is the reviewer account useradd creates.
        self.assertEqual(users[-1], '10001')
        self.assertIn('useradd -m -u 10001 -s /bin/bash reviewer', text)
        self.assertIn('COPY --chown=reviewer:reviewer . /src', text)
        # Everything that writes into /src (the .env, the database, collectstatic, tests) comes after USER.
        self.assertLess(text.index('USER 10001'), text.index('with open("/src/.env", "w")'))
        reg = scan_gate.load_register(ROOT / '.github' / 'security-exceptions.toml')
        self.assertFalse([e for e in reg['findings'] if e['path'] == '.oss-scanner/Dockerfile'
                          and e['rule'] == 'DS-0002'], 'the root-user exception is no longer needed')

    def test_production_image_lint_fixes(self):
        """117.158: USER by uid (the clientst0r account, uid 1000), exec-form HEALTHCHECK running the same
        command, and unpinned apt versions accepted only inline with a reason."""
        text = (ROOT / 'Dockerfile').read_text()
        self.assertIn('useradd -m -u 1000 clientst0r', text)
        self.assertEqual(re.findall(r'^USER\s+(\S+)', text, re.M)[-1], '1000')
        self.assertIn('CMD ["/bin/sh", "-c", "curl -fsS http://localhost:8000/health/ || exit 1"]', text)
        for name in ('Dockerfile', '.oss-scanner/Dockerfile'):
            body = (ROOT / name).read_text()
            for m in re.finditer(r'^# hadolint ignore=(\S+)\n', body, re.M):
                self.assertEqual(m.group(1), 'DL3008', name)
                self.assertIn('not pinned on purpose', body[max(0, m.start() - 400):m.start()], name)

    def test_pinned_tool_downloads_are_verified(self):
        text = (ROOT / 'scripts' / 'ci' / 'fetch_tool.sh').read_text()
        self.assertEqual(len(re.findall(r'sha=[0-9a-f]{64}', text)), 8)
        self.assertIn('sha256sum -c', text)
        lock = (ROOT / 'scripts' / 'ci' / 'scanner-requirements.txt').read_text()
        pins = re.findall(r'^[A-Za-z0-9_.-]+==\S+', lock, re.M)
        self.assertGreater(len(pins), 50)
        self.assertEqual(len(pins), len(re.findall(r'^[A-Za-z0-9_.-]+==\S+ \\\n\s+--hash=sha256:', lock, re.M)))


    def test_weekly_runs_are_staggered_over_the_weekend(self):
        # 117.153: weekend only, never two at the same minute, CodeQL before the code-scanning gate reads it.
        crons = {}
        for wf in WORKFLOWS:
            for cron in re.findall(r'^\s*- cron:\s*[\'"]([^\'"]+)[\'"]', wf.read_text(), re.M):
                minute, hour, dom, month, dow = cron.split()
                if dow != '*':
                    crons[wf.name] = (int(dow), int(hour) * 60 + int(minute))
        self.assertEqual(crons, {'install-upgrade.yml': (6, 113), 'codeql.yml': (6, 197), 'scorecard.yml': (6, 254),
                                 'msz-source-evidence.yml': (6, 313), 'security.yml': (6, 401),
                                 'tests-mariadb.yml': (0, 203), 'coverage.yml': (0, 347)})
        self.assertEqual(len(set(crons.values())), len(crons))
        self.assertGreaterEqual(crons['security.yml'][1] - crons['codeql.yml'][1], 180)
        for name in crons:
            text = (ROOT / '.github' / 'workflows' / name).read_text()
            if name == 'scorecard.yml':
                # The pinned Scorecard action supports publishing on default-branch push and schedule.
                # Manual dispatch and pull_request are experimental (ossf/scorecard-action README at the pinned SHA).
                self.assertRegex(text, r"(?m)^  push:\n    branches: \[main\]$")
                self.assertIn('publish_results: true', text)
                self.assertNotIn('workflow_dispatch:', text)
                self.assertNotRegex(text, r'(?m)^  pull_request:')
            else:
                self.assertIn('workflow_dispatch:', text, name)

    def test_shell_and_dockerfile_lint_gate_on_new_findings(self):
        text = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        self.assertIn('scripts/ci/fetch_tool.sh shellcheck', text)
        self.assertIn('scripts/ci/fetch_tool.sh hadolint', text)
        self.assertIn('scan_gate.py shellcheck', text)
        self.assertIn('scan_gate.py hadolint', text)
        self.assertIn("git ls-files -z '*.sh'", text)


class ScannerConfigurationTests(SimpleTestCase):
    """Scanner configuration and exceptions stay valid (roadmap 51.115-51.118)."""

    def test_gitleaks_config_keeps_the_default_rules(self):
        # A custom config without [extend] useDefault (or rules of its own) has no rules at all, so every scan
        # reports "no leaks found" whatever the history holds.
        import tomllib
        cfg = tomllib.loads((ROOT / '.gitleaks.toml').read_text())
        self.assertTrue(cfg.get('extend', {}).get('useDefault') or cfg.get('rules'))
        for allow in [cfg.get('allowlist', {})] + list(cfg.get('allowlists', [])):
            self.assertFalse(allow.get('paths'), 'list reviewed findings by fingerprint in .gitleaksignore')

    def test_gitleaksignore_holds_only_fingerprints(self):
        import scanner_exceptions_doc as doc
        entries = [ln.strip() for ln in (ROOT / '.gitleaksignore').read_text().splitlines()
                   if ln.strip() and not ln.lstrip().startswith('#')]
        self.assertTrue(entries)
        bad = [e for e in entries if not doc.FINGERPRINT.match(e)]
        self.assertEqual(bad, [], 'gitleaks ignores anything that is not <commit>:<file>:<rule-id>:<line>')
        self.assertEqual(len(entries), len(set(entries)))
        self.assertTrue(all(reason for reason, _ in doc.gitleaks_groups()), 'every block needs a reason comment')

    def test_inline_suppressions_name_the_rule_and_a_reason(self):
        import scanner_exceptions_doc as doc
        for tool, rule, where, reason in doc.inline_suppressions():
            self.assertTrue(rule and reason, f'{where}: {tool} suppression needs a rule id and "-- reason"')

    def test_inline_suppressions_split_rules_and_strip_comment_closers(self):
        # A Django template suppression naming two rules is listed once per rule, with the
        # reason only (no comment closer). The marker is assembled here so this file itself
        # does not appear in the register.
        import tempfile
        import subprocess as sp
        import scanner_exceptions_doc as doc
        marker = 'no' + 'semgrep:'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'x.html').write_text('<p>{# ' + marker + ' rule.one, rule.two -- why not #}</p>\n')
            (root / 'y.py').write_text('x = 1  # ' + marker + ' rule.three -- py reason\n')
            sp.run(['git', 'init', '-q'], cwd=root, check=True)
            sp.run(['git', 'add', '.'], cwd=root, check=True)
            rows = doc.inline_suppressions(root)
        self.assertEqual(rows, [('semgrep', 'rule.one', 'x.html:1', 'why not'),
                                ('semgrep', 'rule.two', 'x.html:1', 'why not'),
                                ('semgrep', 'rule.three', 'y.py:1', 'py reason')])
        # Every comment end is stripped, the --!> form of the HTML one included (CodeQL py/bad-tag-filter).
        for closer in ('#}', '-->', '--!>', '*/'):
            with self.subTest(closer=closer):
                self.assertEqual(doc.comment_reason('a reason ' + closer + ' trailing text'), 'a reason')

        self.assertEqual(doc.comment_reason('  a reason  '), 'a reason')
        self.assertEqual(doc.comment_reason('first */ second #}'), 'first')
        self.assertEqual(doc.comment_reason('#} trailing'), '')

    def test_exceptions_page_is_current(self):
        import scanner_exceptions_doc as doc
        self.assertEqual(doc.main(['--check']), 0, 'run python3 scripts/ci/scanner_exceptions_doc.py')


class CodeQLPartitionTests(SimpleTestCase):
    """117.164: scripts/ci/codeql_partition.py — the Python parts must be exactly the default suite."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('codeql_partition', ROOT / 'scripts' / 'ci' / 'codeql_partition.py')
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def test_exact_partition_passes(self):
        self.assertEqual(self.mod.problems(['a.ql', 'b.ql', 'c.ql'], {'x': ['a.ql'], 'y': ['b.ql', 'c.ql']}), [])

    def test_missing_repeated_extra_and_empty_parts_fail(self):
        found = self.mod.problems(['a.ql', 'b.ql', 'c.ql'], {'x': ['a.ql', 'd.ql'], 'y': ['a.ql'], 'z': []})
        joined = '\n'.join(found)
        self.assertIn('missing from every part: b.ql', joined)
        self.assertIn('missing from every part: c.ql', joined)
        self.assertIn('not in the default suite: d.ql', joined)
        self.assertIn('in 2 parts: a.ql', joined)
        self.assertIn('z selects no query', joined)

    def test_the_rest_part_excludes_exactly_what_the_other_parts_select(self):
        import re
        qls = ROOT / '.github' / 'codeql'
        selected = []
        for name in ('python-part-taint-a.qls', 'python-part-taint-b.qls', 'python-part-redos.qls'):
            text = (qls / name).read_text()
            self.assertIn('from: codeql/python-queries', text)
            regex = re.search(r'id: /\^\(\?!\((.+)\)\$\)\.\*\$/', text)
            self.assertIsNotNone(regex, name)
            selected += [i.replace('\\', '') for i in regex.group(1).split('|')]
        rest = (qls / 'python-part-rest.qls').read_text()
        excluded = re.findall(r'^      - (py/[a-z-]+)$', rest, re.M)
        self.assertEqual(sorted(excluded), sorted(selected))
        self.assertEqual(len(selected), len(set(selected)))

    def test_the_workflow_runs_and_merges_every_part(self):
        import re
        text = (ROOT / '.github' / 'workflows' / 'codeql.yml').read_text()
        parts = {p.stem.removeprefix('python-part-') for p in (ROOT / '.github' / 'codeql').glob('python-part-*.qls')}
        self.assertEqual(set(re.search(r'part: \[(.+)\]', text).group(1).split(', ')), parts)
        self.assertIn(f'-eq {len(parts)} ]', text)
        # GitHub refuses an upload with several runs of one category.
        self.assertIn('--sarif-merge-runs-from-equal-category', text)
        # Only the polynomial-redos part may drop path steps.
        self.assertEqual(text.count('--max-paths=0"'), 1)
        self.assertIn("matrix.part == 'redos' && '{\"database\":{\"interpret-results\":[\"--max-paths=0\"]}}'", text)
