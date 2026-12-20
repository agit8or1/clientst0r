#!/usr/bin/env python3
"""Machine-readable audit report of one security.yml run (roadmap 117.159).

    python scripts/ci/audit_report.py --needs needs.json --event push --repository owner/repo --sha SHA \
        [--run-url URL] [--json audit-report.json] [--summary $GITHUB_STEP_SUMMARY]

The last job of .github/workflows/security.yml (`needs:` every other job, `if: always()`) passes
`toJSON(needs)`: each job's result (success, failure, cancelled, skipped) and its outputs. Jobs that run
several tools expose the outcome of each tool's step as an output, so every check gets its own state:

    PASS            the check ran and passed
    FAIL            the check ran and failed (findings, incomplete scan, scanner error)
    WARNING         the check passed, with known debt reported (e.g. lint baseline findings)
    NOT RUN         the check applies to this event but did not run: skipped, cancelled, or stopped by an
                    earlier failing step -- never reported as PASS
    NOT APPLICABLE  the check does not run for this event by design (e.g. the full-history scans on a push)
    UNAVAILABLE     no result reached the report (the job is missing from `needs`)

Tool versions come from the pins in the repository at this commit (scripts/ci/fetch_tool.sh,
scripts/ci/scanner-requirements.txt, scripts/ci/typecheck-requirements.txt, the action version comments in security.yml), i.e. what the run
installed. The report is an artifact of the run, never published.

`--unittest-log FILE` instead prints `tests={"run": N, "failures": N, "errors": N, "skipped": N}` from a
unittest log, for a job's $GITHUB_OUTPUT (the register job's gate tests).

Exit codes: 0 report written (whatever the checks' states -- the jobs themselves fail the workflow),
2 the needs JSON is missing or malformed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATES = ('PASS', 'FAIL', 'WARNING', 'NOT RUN', 'NOT APPLICABLE', 'UNAVAILABLE')
PUSH_PR = ('push', 'pull_request')
FULL = ('schedule', 'workflow_dispatch')

# id, name, tool, version source, job, output holding the step outcome(s) (None: the job result),
# events the check runs on (None: every event), output holding a debt count, output holding test counts.
CHECKS = (
    ('register', 'Exceptions register and gate tests', 'scan_gate.py (unittest)', ('python', ''),
     'register', 'outcome', None, None, 'tests'),
    ('pip-audit', 'Dependency audit: ranges, every hash lock, lowest versions', 'pip-audit',
     ('pip', 'pip-audit'), 'dependency-audit', 'pip_audit', None, None, None),
    ('osv-scanner', 'Dependency audit: resolved set', 'OSV-Scanner', ('fetch', 'osv-scanner'),
     'dependency-audit', 'osv', None, None, None),
    ('semgrep-diff', 'Semgrep: findings introduced by the change', 'Semgrep', ('pip', 'semgrep'),
     'semgrep', 'diff', PUSH_PR, None, None),
    ('semgrep-full', 'Semgrep: full tree, SARIF validated and uploaded', 'Semgrep', ('pip', 'semgrep'),
     'semgrep', 'full', FULL, None, None),
    ('bandit', 'Bandit (medium+ severity and confidence)', 'Bandit', ('pip', 'bandit'),
     'python-sast', 'bandit', None, None, None),
    ('ruff-security', 'Ruff security rules', 'Ruff', ('pip', 'ruff'), 'python-sast', 'ruff', None, None, None),
    ('ruff-unused', 'Unused imports and variables in production code', 'Ruff', ('pip', 'ruff'),
     'python-sast', 'unused', None, None, None),
    ('trivy-fs', 'Trivy filesystem scan', 'Trivy', ('fetch', 'trivy'), 'trivy-fs', None, None, None, None),
    ('gitleaks-commits', 'Gitleaks: pushed or pull request commits', 'Gitleaks (gitleaks-action)',
     ('action', 'gitleaks/gitleaks-action'), 'secrets', 'gitleaks_commits', PUSH_PR, None, None),
    ('gitleaks-history', 'Gitleaks: full history', 'Gitleaks', ('fetch', 'gitleaks'), 'secrets',
     'gitleaks_history', FULL, None, None),
    ('trufflehog', 'TruffleHog: verified live credentials, full history', 'TruffleHog', ('fetch', 'trufflehog'),
     'secrets', 'trufflehog', FULL, None, None),
    ('sbom', 'SBOM (CycloneDX) of the resolved dependency set', 'cyclonedx-py', ('pip', 'cyclonedx-bom'),
     'sbom', None, None, None, None),
    ('actionlint', 'Workflow lint', 'actionlint', ('fetch', 'actionlint'), 'workflow-lint', None, None, None, None),
    ('shellcheck', 'ShellCheck: no new findings in shell scripts', 'ShellCheck', ('fetch', 'shellcheck'),
     'shell-docker-lint', 'shellcheck', None, 'shellcheck_debt', None),
    ('hadolint', 'Hadolint: no new findings in Dockerfiles', 'Hadolint', ('fetch', 'hadolint'),
     'shell-docker-lint', 'hadolint', None, 'hadolint_debt', None),
    ('code-quality', 'Code quality ratchet: duplication, complexity, size, import cycles', 'code_metrics.py',
     ('python', ''), 'code-quality', 'ratchet', None, 'ratchet_debt', None),
    ('mypy', 'Type check of the listed recently changed modules', 'mypy', ('pip', 'mypy'), 'type-check', 'mypy',
     None, None, None),
    ('code-scanning', 'Code scanning: open alerts and analysis coverage on main', 'GitHub code scanning API',
     ('literal', 'REST API'), 'code-scanning', None, FULL, None, None),
)


class BadInput(Exception):
    pass


# --------------------------------------------------------------------------- versions

def tool_versions(root: Path = ROOT) -> dict:
    """{('fetch'|'pip'|'action'|'python', name): version} from the pins at this commit."""
    out = {}
    fetch = (root / 'scripts' / 'ci' / 'fetch_tool.sh')
    if fetch.exists():
        for tool, body in re.findall(r'^\s{2}([a-z-]+)\)\n(.*?);;', fetch.read_text(), re.M | re.S):
            m = re.search(r'/releases/download/v?([0-9][^/]*)/', body)
            if m:
                out[('fetch', tool)] = m.group(1)
    for lock_name in ('scanner-requirements.txt', 'typecheck-requirements.txt'):
        lock = root / 'scripts' / 'ci' / lock_name
        if lock.exists():
            for name, ver in re.findall(r'^([A-Za-z0-9_.-]+)==(\S+) \\$', lock.read_text(), re.M):
                out.setdefault(('pip', name.lower()), ver)
    wf = root / '.github' / 'workflows' / 'security.yml'
    if wf.exists():
        text = wf.read_text()
        for action, ver in re.findall(r'uses:\s*([\w.-]+/[\w.-]+)(?:/[\w./-]+)?@[0-9a-f]{40}\s*#\s*(\S+)', text):
            out.setdefault(('action', action), ver)
        m = re.search(r'python-version:\s*"?([0-9.]+)', text)
        if m:
            out[('python', '')] = f'Python {m.group(1)}'
    return out


def read_version(root: Path = ROOT) -> str:
    m = re.search(r"^VERSION\s*=\s*['\"]([^'\"]+)", (root / 'config' / 'version.py').read_text(), re.M)
    return m.group(1) if m else 'unknown'


# --------------------------------------------------------------------------- states

def _outcomes(value) -> list[str]:
    return [v.strip() for v in str(value).split(',')]


def check_state(needs: dict, job: str, output: str | None, events, event: str, debt_key: str | None = None):
    """(state, detail) for one check."""
    if events is not None and event not in events:
        return 'NOT APPLICABLE', f'runs on {", ".join(events)} only'
    if job not in needs:
        return 'UNAVAILABLE', f'job {job} reported no result'
    entry = needs[job] or {}
    result = entry.get('result') or ''
    outputs = entry.get('outputs') or {}
    if output is not None and outputs.get(output) not in (None, ''):
        outcomes = _outcomes(outputs[output])
        source = f'step outcome(s) {",".join(outcomes)}'
    else:
        outcomes = [result]
        source = f'job {result or "without a result"}'
    if 'failure' in outcomes:
        return 'FAIL', source
    if outcomes and all(o == 'success' for o in outcomes):
        if result == 'cancelled':
            # A check whose own steps passed inside a job that was cancelled is not a full result.
            return 'NOT RUN', f'{source}; job {result}'
        debt = outputs.get(debt_key) if debt_key else None
        if debt not in (None, '', '0'):
            return 'WARNING', f'passed; {debt} existing finding(s) are baseline debt'
        return 'PASS', source
    # skipped, cancelled, empty (never started): not a pass.
    return 'NOT RUN', source


def test_counts(needs: dict, job: str, key: str | None):
    if not key:
        return None
    raw = ((needs.get(job) or {}).get('outputs') or {}).get(key)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return {k: int(v) for k, v in data.items() if k in ('run', 'failures', 'errors', 'skipped') and str(v).isdigit()}


def unittest_counts(log: str) -> dict:
    """Counts from the last `Ran N tests` / `OK` / `FAILED (...)` lines of a unittest log."""
    ran = re.findall(r'^Ran (\d+) tests? in', log, re.M)
    tail = re.findall(r'^(?:OK|FAILED)\b.*$', log, re.M)
    counts = {'run': int(ran[-1]) if ran else 0}
    for key in ('failures', 'errors', 'skipped'):
        m = re.search(key + r'=(\d+)', tail[-1] if tail else '')
        counts[key] = int(m.group(1)) if m else 0
    return counts


def build(needs: dict, event: str, repository: str, sha: str, run_url: str = '', root: Path = ROOT,
          now: dt.datetime | None = None) -> dict:
    if not isinstance(needs, dict):
        raise BadInput('needs must be a JSON object (toJSON(needs))')
    versions = tool_versions(root)
    checks = []
    for cid, name, tool, vsrc, job, output, events, debt_key, tests_key in CHECKS:
        state, detail = check_state(needs, job, output, events, event, debt_key)
        item = {'id': cid, 'name': name, 'tool': tool,
                'tool_version': versions.get(vsrc, vsrc[1] if vsrc[0] == 'literal' else 'unknown'),
                'job': job, 'state': state, 'detail': detail}
        tests = test_counts(needs, job, tests_key)
        if tests:
            item['tests'] = tests
        checks.append(item)
    counts = {s: sum(1 for c in checks if c['state'] == s) for s in STATES}
    if counts['FAIL']:
        overall = 'FAIL'
    elif counts['NOT RUN'] or counts['UNAVAILABLE']:
        overall = 'NOT RUN'  # something that should have run did not: never summarised as a pass
    elif counts['WARNING']:
        overall = 'WARNING'
    else:
        overall = 'PASS'
    now = now or dt.datetime.now(dt.timezone.utc)
    return {'schema': 1, 'repository': repository, 'version': read_version(root), 'commit': sha,
            'event': event, 'run_url': run_url, 'date': now.strftime('%Y-%m-%dT%H:%M:%SZ'),
            'overall': overall, 'counts': counts, 'checks': checks}


def markdown(report: dict) -> str:
    lines = ['## Security audit report', '',
             f'**Overall: {report["overall"]}** — {report["repository"]} v{report["version"]}, commit '
             f'`{report["commit"][:12]}`, {report["event"]}, {report["date"]}', '',
             ' · '.join(f'{s}: {n}' for s, n in report['counts'].items() if n), '',
             '| Check | Tool | Version | State | Detail |', '|---|---|---|---|---|']
    for c in report['checks']:
        detail = c['detail']
        if c.get('tests'):
            detail += '; tests ' + ', '.join(f'{k} {v}' for k, v in c['tests'].items())
        lines.append(f'| {c["name"]} | {c["tool"]} | {c["tool_version"]} | {c["state"]} | {detail} |')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--unittest-log', type=Path, help='print the test counts of this unittest log and exit')
    ap.add_argument('--needs', type=Path, help='file holding toJSON(needs)')
    ap.add_argument('--event')
    ap.add_argument('--repository')
    ap.add_argument('--sha')
    ap.add_argument('--run-url', default='')
    ap.add_argument('--root', type=Path, default=ROOT)
    ap.add_argument('--json', type=Path, help='write the report here')
    ap.add_argument('--summary', type=Path, help='append the markdown here (e.g. $GITHUB_STEP_SUMMARY)')
    a = ap.parse_args(argv)
    if a.unittest_log:
        log = a.unittest_log.read_text(encoding='utf-8') if a.unittest_log.exists() else ''
        print('tests=' + json.dumps(unittest_counts(log)))
        return 0
    if not (a.needs and a.event and a.repository and a.sha):
        ap.error('--needs, --event, --repository and --sha are required')
    try:
        try:
            needs = json.loads(a.needs.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise BadInput(f'needs file {a.needs}: {exc}')
        report = build(needs, a.event, a.repository, a.sha, a.run_url, a.root)
    except BadInput as exc:
        print(f'::error::audit report: {exc}')
        return 2
    text = markdown(report)
    print(text)
    if a.json:
        a.json.write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    if a.summary:
        with a.summary.open('a', encoding='utf-8') as fh:
            fh.write(text + '\n')
    level = 'notice' if report['overall'] == 'PASS' else 'warning'
    print(f'::{level}::security audit report: {report["overall"]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
