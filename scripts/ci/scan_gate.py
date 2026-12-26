#!/usr/bin/env python3
"""Turn a security scanner's output into a CI verdict, using the exceptions register.

    python scripts/ci/scan_gate.py <scanner> --report FILE --scanner-exit N [options]
    python scripts/ci/scan_gate.py register [--register FILE]
    python scripts/ci/scan_gate.py sarif --sarif FILE [--schema FILE]

Scanners: semgrep (JSON, plus its SARIF via --sarif), bandit (JSON), ruff (JSON), osv (osv-scanner JSON),
trivy (JSON), code-scanning (the open alerts and analyses of the GitHub code-scanning API), shellcheck (json1)
and hadolint (JSON).

ShellCheck and Hadolint gate on "no new findings" (roadmap 117.156): the findings that existed when the check
was introduced are listed per tool, file and rule with a count in scripts/ci/lint-baseline.json (--baseline).
Up to that many findings of a rule in a file are reported as baseline debt; one more and all of them block
again, as with a register entry. Lower or remove a baseline entry when the debt is paid; never raise one to
let a new finding through (fix it, or accept it in the code with `# shellcheck disable=SCxxxx` plus a reason).
`python scripts/ci/scan_gate.py baseline --tool shellcheck --report FILE` prints the counts of a report.

Every run ends in exactly one outcome, each with its own exit code, so CI can never mistake a crashed,
cut-short or unreadable scan for a clean one:

    0  clean      the scan completed and nothing blocking is left outside a current register entry
    1  findings   at least one blocking finding without a current register entry
    2  malformed  the report is missing, not JSON, not the scanner's schema, or the SARIF is invalid
    3  scanner    the scanner itself failed (an exit code it documents as an error)
    4  partial    the scan did not complete: files or rules timed out, failed to parse, or a required
                  analysis is missing or stale
    5  register   the exceptions register is invalid or holds an expired entry

Findings that already existed before a change are not exempt: the full-tree scans block on every finding that
is not fixed or accepted in the register (.github/security-exceptions.toml). An accepted finding is a
decision with a reason, an owner and an expiry date at most a year ahead; an expired entry fails the build.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path, PurePosixPath

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    tomllib = None

CLEAN, FINDINGS, MALFORMED, SCANNER, PARTIAL, REGISTER = 0, 1, 2, 3, 4, 5
STATE = {CLEAN: 'clean', FINDINGS: 'blocking findings', MALFORMED: 'malformed output',
         SCANNER: 'scanner failure', PARTIAL: 'incomplete scan', REGISTER: 'invalid exceptions register'}
DEFAULT_REGISTER = Path('.github/security-exceptions.toml')
MAX_EXPIRY_DAYS = 366

ADVISORY_FIELDS = ('id', 'package', 'reason', 'mitigation', 'owner', 'expires')
FINDING_FIELDS = ('tool', 'rule', 'path', 'count', 'reason', 'owner', 'expires')
TOOLS = ('semgrep', 'bandit', 'ruff', 'trivy', 'codeql', 'osv', 'scorecard')
# OpenSSF Scorecard rates the repository, not a file: GitHub reports this text as the location of such an alert.
SCORECARD_PATH = 'no file associated with this alert'
DEFAULT_BASELINE = Path('scripts/ci/lint-baseline.json')
BASELINE_TOOLS = ('shellcheck', 'hadolint')
# Diagnostics that mean a file could not be parsed, so the rest of it was not checked.
PARSE_FAILURES = {'shellcheck': {'SC1072', 'SC1073'}, 'hadolint': {'DL1000'}}

# Ruff's flake8-bandit rules that always block outside tests: dangerous primitives, not style.
RUFF_BLOCKING = {
    'S102', 'S103', 'S301', 'S302', 'S307', 'S308', 'S310', 'S312', 'S313', 'S314', 'S315', 'S316', 'S317',
    'S318', 'S319', 'S321', 'S323', 'S324', 'S501', 'S502', 'S503', 'S504', 'S505', 'S506', 'S507', 'S508',
    'S509', 'S601', 'S602', 'S604', 'S605', 'S606', 'S608', 'S609', 'S610', 'S611', 'S612', 'S701', 'S702',
    'S704',
}
RANK = {'low': 1, 'medium': 2, 'high': 3, 'critical': 4}


class Malformed(Exception):
    pass


class RegisterError(Exception):
    pass


# --------------------------------------------------------------------------- register

def _date(value, where):
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        raise RegisterError(f'{where}: expires is not a date (YYYY-MM-DD)')


def load_register(path: Path | None, today: dt.date | None = None, strict: bool = False):
    """{'advisories': [...], 'findings': [...], 'expired': [...]} from the register.

    Every entry needs all its fields; a finding entry names one file (no wildcards) and how many findings
    of that rule it covers there. strict=True (the `register` check) also refuses expired entries and expiry
    dates more than a year ahead; the scanners just stop applying an expired entry."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    out = {'advisories': [], 'findings': [], 'expired': []}
    if path is None or not path.exists():
        if strict:
            raise RegisterError(f'register {path} not found')
        return out
    if tomllib is None:
        raise RegisterError('reading the register needs Python 3.11+ (tomllib)')
    try:
        doc = tomllib.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise RegisterError(f'register is not valid TOML: {exc}')
    unknown = sorted(set(doc) - {'exception', 'finding'})
    if unknown:
        raise RegisterError(f'unknown table(s) in the register: {", ".join(unknown)}')
    seen = set()
    for kind, fields, bucket in (('exception', ADVISORY_FIELDS, 'advisories'), ('finding', FINDING_FIELDS, 'findings')):
        for i, e in enumerate(doc.get(kind, [])):
            where = f'[[{kind}]] #{i + 1}'
            missing = [k for k in fields if e.get(k) in (None, '')]
            if missing:
                raise RegisterError(f'{where} is missing {", ".join(missing)}')
            extra = sorted(set(e) - set(fields) - {'note'})
            if extra:
                raise RegisterError(f'{where} has unknown field(s) {", ".join(extra)}')
            expires = _date(e['expires'], where)
            entry = dict(e, expires=expires)
            if kind == 'finding':
                if e['tool'] not in TOOLS:
                    raise RegisterError(f'{where}: tool must be one of {", ".join(TOOLS)}')
                p = str(e['path'])
                if any(c in p for c in '*?[') or p.startswith('/') or '..' in PurePosixPath(p).parts or p.endswith('/'):
                    raise RegisterError(f'{where}: path must name one file, relative, without wildcards ({p})')
                if not isinstance(e['count'], int) or isinstance(e['count'], bool) or e['count'] < 1:
                    raise RegisterError(f'{where}: count must be a positive whole number')
                key = (e['tool'], e['rule'], p)
                if key in seen:
                    raise RegisterError(f'{where}: duplicate entry for {e["tool"]} {e["rule"]} {p}')
                seen.add(key)
            if strict and expires < today:
                raise RegisterError(f'{where} expired on {expires} ({e.get("rule") or e.get("id")}); '
                                    're-review it: fix the finding or renew the decision')
            if strict and (expires - today).days > MAX_EXPIRY_DAYS:
                raise RegisterError(f'{where} expires {expires}, more than a year ahead; decisions are reviewed '
                                    'at least yearly')
            (out[bucket] if expires >= today else out['expired']).append(entry)
    return out


def check_register(path: Path, today=None):
    lines = ['## Security exceptions register', '']
    try:
        reg = load_register(path, today, strict=True)
    except RegisterError as exc:
        lines.append(f'**Invalid register** — {exc}.')
        return REGISTER, lines
    lines.append(f'**Valid** — {len(reg["advisories"])} accepted advisories, {len(reg["findings"])} accepted '
                 'scanner findings; none expired.')
    return CLEAN, lines


# --------------------------------------------------------------------------- findings

def is_test_path(path: str) -> bool:
    p = PurePosixPath(path)
    parts = set(p.parts[:-1])
    name = p.name
    return bool(parts & {'tests', 'test', 'security_tests'}) or name.startswith(('test_', 'tests_')) \
        or name in ('tests.py', 'conftest.py') or name.endswith(('_test.py', '_tests.py'))


def apply_register(findings, reg_findings, tool):
    """Split blocking findings into (uncovered, accepted). An entry covers up to `count` findings of its rule in
    its file; if more turn up, none of them is covered (a new occurrence must be reviewed)."""
    groups = {}
    for f in findings:
        groups.setdefault((f['rule'], f['path']), []).append(f)
    entries = {(e['rule'], e['path']): e for e in reg_findings if e['tool'] == tool}
    uncovered, accepted, unused = [], [], []
    for key, items in sorted(groups.items()):
        e = entries.get(key)
        if e is not None and len(items) <= e['count']:
            accepted += [(f, e) for f in items]
        else:
            uncovered += items
    used = set(groups)
    unused = [e for k, e in entries.items() if k not in used]
    return uncovered, accepted, unused


def _rel(path: str, root: Path) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            p = p.relative_to(root)
        except ValueError:
            return str(p)
    s = p.as_posix()
    return s[2:] if s.startswith('./') else s


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise Malformed(f'report {path} was not written')
    except (OSError, ValueError) as exc:
        raise Malformed(f'report {path} is not valid JSON: {exc}')


def parse_semgrep(data, root, args):
    if not isinstance(data, dict) or not isinstance(data.get('results'), list) or not isinstance(data.get('errors'), list):
        raise Malformed('not Semgrep JSON output (needs "results" and "errors" lists)')
    block = {s.strip().upper() for s in args.block_severity.split(',')}
    findings, partial, notes = [], [], []
    for r in data['results']:
        try:
            sev = r['extra']['severity'].upper()
            f = {'rule': r['check_id'], 'path': _rel(r['path'], root), 'line': r['start']['line'], 'severity': sev}
        except (KeyError, TypeError, AttributeError):
            raise Malformed('a Semgrep result lacks check_id / path / start.line / extra.severity')
        f['blocking'] = sev in block and not is_test_path(f['path'])
        findings.append(f)
    for e in data['errors']:
        if not isinstance(e, dict):
            raise Malformed('a Semgrep error entry is not an object')
        kind = e.get('type')
        kind = kind[0] if isinstance(kind, list) and kind else kind
        path = _rel(str(e.get('path') or ''), root)
        text = f'{kind} {path} {e.get("rule_id") or ""}'.strip()
        # Partial parsing still scans the file; a syntax error in a template (Semgrep reads Django templates as
        # HTML) is noted. Anything else -- timeouts, out of memory, a fatal or rule error, or a code file that
        # could not be parsed -- means part of the tree was not scanned.
        if kind == 'PartialParsing':
            continue
        if kind == 'Syntax error' and PurePosixPath(path).suffix in ('.html', '.txt', '.md', '.xml', '.svg'):
            notes.append(text)
            continue
        partial.append(text)
    return findings, partial, notes


def parse_bandit(data, root, args):
    if not isinstance(data, dict) or not isinstance(data.get('results'), list) or not isinstance(data.get('errors'), list):
        raise Malformed('not Bandit JSON output (needs "results" and "errors" lists)')
    min_sev, min_conf = RANK[args.min_severity], RANK[args.min_confidence]
    findings = []
    for r in data['results']:
        try:
            sev, conf = r['issue_severity'].lower(), r['issue_confidence'].lower()
            f = {'rule': r['test_id'], 'path': _rel(r['filename'], root), 'line': r['line_number'],
                 'severity': f'{sev}/{conf}'}
        except (KeyError, TypeError, AttributeError):
            raise Malformed('a Bandit result lacks test_id / filename / line_number / severity / confidence')
        f['blocking'] = RANK.get(sev, 0) >= min_sev and RANK.get(conf, 0) >= min_conf and not is_test_path(f['path'])
        findings.append(f)
    partial = [f'{_rel(str(e.get("filename", "")), root)}: {str(e.get("reason", ""))[:200]}' for e in data['errors']]
    return findings, partial, []


def parse_ruff(data, root, args):
    if not isinstance(data, list):
        raise Malformed('not Ruff JSON output (a list of diagnostics)')
    findings, partial = [], []
    for r in data:
        try:
            code, path, line = r.get('code'), _rel(r['filename'], root), r['location']['row']
        except (KeyError, TypeError, AttributeError):
            raise Malformed('a Ruff diagnostic lacks filename / location')
        if code is None:  # a file Ruff could not parse
            partial.append(f'{path}: {str(r.get("message", ""))[:200]}')
            continue
        findings.append({'rule': code, 'path': path, 'line': line, 'severity': '',
                         'blocking': code in RUFF_BLOCKING and not is_test_path(path)})
    return findings, partial, []


def parse_trivy(data, root, args):
    if not isinstance(data, dict) or 'Results' not in data and 'SchemaVersion' not in data:
        raise Malformed('not Trivy JSON output')
    block = {s.strip().upper() for s in args.block_severity.split(',')}
    findings = []
    for res in data.get('Results') or []:
        target = _rel(str(res.get('Target', '')), root)
        for v in res.get('Vulnerabilities') or []:
            fixed = bool(v.get('FixedVersion'))
            findings.append({'rule': v['VulnerabilityID'], 'path': target, 'line': 0, 'package': v.get('PkgName', ''),
                             'aliases': [], 'severity': v.get('Severity', ''), 'advisory': True,
                             'fix': v.get('FixedVersion') or 'no fix released',
                             'blocking': v.get('Severity', '').upper() in block and fixed})
        for m in res.get('Misconfigurations') or []:
            if m.get('Status') != 'FAIL':
                continue
            findings.append({'rule': m.get('ID') or m.get('AVDID'), 'path': target, 'line': 0,
                             'severity': m.get('Severity', ''), 'blocking': m.get('Severity', '').upper() in block})
        for s in res.get('Secrets') or []:
            findings.append({'rule': s.get('RuleID'), 'path': target, 'line': s.get('StartLine', 0),
                             'severity': s.get('Severity', ''), 'blocking': True})
    return findings, [], []


def parse_osv(data, root, args):
    if not isinstance(data, dict) or not isinstance(data.get('results', []), list):
        raise Malformed('not osv-scanner JSON output')
    findings = []
    for res in data.get('results') or []:
        source = _rel(str((res.get('source') or {}).get('path', '')), root)
        for pkg in res.get('packages') or []:
            name = (pkg.get('package') or {}).get('name', '')
            for v in pkg.get('vulnerabilities') or []:
                findings.append({'rule': v['id'], 'path': source, 'line': 0, 'package': name, 'advisory': True,
                                 'aliases': list(v.get('aliases') or []), 'severity': '',
                                 'fix': (pkg.get('package') or {}).get('version', ''), 'blocking': True})
    return findings, [], []


def parse_code_scanning(data, root, args):
    """data = {"alerts": [open alerts], "analyses": [analyses on the default branch]}. Blocks on open alerts whose
    security severity is high/critical (or, without one, whose rule severity is error), and reports a required
    analysis category that is missing, failed, or older than --max-age-days as an incomplete scan."""
    if not isinstance(data, dict) or not isinstance(data.get('alerts'), list) or not isinstance(data.get('analyses'), list):
        raise Malformed('expected {"alerts": [...], "analyses": [...]}')
    findings, partial = [], []
    for a in data['alerts']:
        try:
            rule = a['rule']
            tool = (a['tool']['name'] or '').lower()
            loc = a['most_recent_instance']['location']
        except (KeyError, TypeError):
            raise Malformed('a code-scanning alert lacks rule / tool / most_recent_instance.location')
        sec = (rule.get('security_severity_level') or '').lower()
        blocking = RANK.get(sec, 0) >= RANK['high'] if sec else (rule.get('severity') or '').lower() == 'error'
        findings.append({'rule': rule.get('id'), 'path': loc.get('path', ''), 'line': loc.get('start_line', 0),
                         'severity': sec or rule.get('severity', ''), 'number': a.get('number'),
                         'tool': tool if tool in ('codeql', 'scorecard') else 'semgrep',
                         'blocking': blocking and not is_test_path(loc.get('path', ''))})
    now = dt.datetime.now(dt.timezone.utc)
    for cat in args.require_category or []:
        runs = [x for x in data['analyses'] if x.get('category') == cat]
        if not runs:
            partial.append(f'no analysis for category {cat} on the default branch')
            continue
        latest = max(runs, key=lambda x: x.get('created_at', ''))
        when = dt.datetime.fromisoformat(latest['created_at'].replace('Z', '+00:00'))
        if latest.get('error'):
            partial.append(f'{cat}: the latest analysis reported an error: {latest["error"][:200]}')
        if (now - when).days > args.max_age_days:
            partial.append(f'{cat}: the latest analysis is {(now - when).days} days old (limit {args.max_age_days})')
    return findings, partial, []


def parse_shellcheck(data, root, args):
    """shellcheck -f json1: {"comments": [{file, line, level, code, message}, ...]}. Every diagnostic counts
    (style and up); scripts are not exempt for living under tests/."""
    if not isinstance(data, dict) or not isinstance(data.get('comments'), list):
        raise Malformed('not ShellCheck json1 output (needs a "comments" list)')
    findings, partial = [], []
    for c in data['comments']:
        try:
            rule, path, line, level = f'SC{int(c["code"])}', _rel(c['file'], root), c['line'], c['level']
        except (KeyError, TypeError, ValueError):
            raise Malformed('a ShellCheck comment lacks code / file / line / level')
        if rule in PARSE_FAILURES['shellcheck']:
            partial.append(f'{path}:{line}: {rule} {str(c.get("message", ""))[:160]}')
            continue
        findings.append({'rule': rule, 'path': path, 'line': line, 'severity': level, 'blocking': True})
    return findings, partial, []


def parse_hadolint(data, root, args):
    """hadolint -f json: [{code, file, line, level, message}, ...]. Every diagnostic counts (info and up)."""
    if not isinstance(data, list):
        raise Malformed('not Hadolint JSON output (a list of diagnostics)')
    findings, partial = [], []
    for c in data:
        try:
            rule, path, line, level = str(c['code']), _rel(c['file'], root), c['line'], c['level']
        except (KeyError, TypeError):
            raise Malformed('a Hadolint diagnostic lacks code / file / line / level')
        if rule in PARSE_FAILURES['hadolint']:
            partial.append(f'{path}:{line}: {rule} {str(c.get("message", ""))[:160]}')
            continue
        findings.append({'rule': rule, 'path': path, 'line': line, 'severity': level, 'blocking': True})
    return findings, partial, []


def load_baseline(path: Path | None, tool: str):
    """{(rule, path): count} for one tool from the lint baseline; a missing file is an empty baseline."""
    if path is None or not path.exists():
        return {}
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise RegisterError(f'baseline {path} is not valid JSON: {exc}')
    if not isinstance(doc, dict) or not all(k in BASELINE_TOOLS or k.startswith('_') for k in doc):
        raise RegisterError(f'baseline {path}: top-level keys must be {", ".join(BASELINE_TOOLS)}')
    out = {}
    for file, rules in (doc.get(tool) or {}).items():
        p = str(file)
        if not isinstance(rules, dict) or any(c in p for c in '*?[') or p.startswith('/') or p.endswith('/'):
            raise RegisterError(f'baseline {tool}: {p!r} must name one file and map rule -> count')
        for rule, count in rules.items():
            if not isinstance(count, int) or isinstance(count, bool) or count < 1:
                raise RegisterError(f'baseline {tool} {p} {rule}: count must be a positive whole number')
            out[(str(rule), p)] = count
    return out


def apply_baseline(findings, baseline):
    """Split findings into (new, debt, lowerable): a (rule, file) group within its baseline count is debt; a
    group above it is new in full. `lowerable` lists baseline entries with fewer findings than recorded."""
    groups = {}
    for f in findings:
        groups.setdefault((f['rule'], f['path']), []).append(f)
    new, debt = [], []
    for key, items in sorted(groups.items()):
        (debt if len(items) <= baseline.get(key, 0) else new).extend(items)
    lowerable = sorted((k, n, len(groups.get(k, []))) for k, n in baseline.items() if len(groups.get(k, [])) < n)
    return new, debt, lowerable


def baseline_counts(findings):
    out = {}
    for f in findings:
        rules = out.setdefault(f['path'], {})
        rules[f['rule']] = rules.get(f['rule'], 0) + 1
    return {p: dict(sorted(r.items())) for p, r in sorted(out.items())}


PARSERS = {'semgrep': parse_semgrep, 'bandit': parse_bandit, 'ruff': parse_ruff, 'trivy': parse_trivy,
           'osv': parse_osv, 'code-scanning': parse_code_scanning, 'shellcheck': parse_shellcheck,
           'hadolint': parse_hadolint}
# Exit codes each scanner documents as "ran fine" (0) or "ran fine, found something" (1).
OK_EXITS = {'semgrep': {0, 1}, 'bandit': {0, 1}, 'ruff': {0, 1}, 'trivy': {0, 1}, 'osv': {0, 1},
            'code-scanning': {0}, 'shellcheck': {0, 1}, 'hadolint': {0, 1}}


# --------------------------------------------------------------------------- SARIF

def validate_sarif(path: Path, schema: Path | None = None, expect_results: int | None = None):
    """Structural check of a SARIF 2.1.0 log (plus the official JSON schema when given and jsonschema is
    available). Returns (problems, partial notes). A run whose invocation says it did not execute successfully,
    or whose unsuppressed results differ from the scanner's own report, is incomplete."""
    data = _load_json(path)
    problems, partial = [], []
    if data.get('version') != '2.1.0':
        problems.append('version is not 2.1.0')
    runs = data.get('runs')
    if not isinstance(runs, list) or not runs:
        problems.append('no runs')
        return problems, partial
    total = 0
    for i, run in enumerate(runs):
        name = ((run.get('tool') or {}).get('driver') or {}).get('name')
        if not isinstance(name, str) or not name:
            problems.append(f'run {i}: tool.driver.name missing')
        results = run.get('results')
        if not isinstance(results, list):
            problems.append(f'run {i}: results list missing (a crashed scan writes none)')
            continue
        for j, r in enumerate(results):
            if not (r.get('ruleId') or r.get('rule')):
                problems.append(f'run {i} result {j}: no ruleId')
            if not ((r.get('message') or {}).get('text') or (r.get('message') or {}).get('id')):
                problems.append(f'run {i} result {j}: no message')
            if r.get('level') not in (None, 'none', 'note', 'warning', 'error'):
                problems.append(f'run {i} result {j}: invalid level {r.get("level")!r}')
            if not r.get('suppressions'):
                total += 1
        for inv in run.get('invocations') or []:
            if inv.get('executionSuccessful') is False:
                partial.append(f'run {i} ({name}): invocation did not execute successfully')
        if len(problems) > 20:
            break
    if schema is not None:
        try:
            import jsonschema
        except ImportError:
            problems.append('jsonschema is not installed, so the schema check could not run')
        else:
            s = json.loads(schema.read_text(encoding='utf-8'))
            errs = list(jsonschema.validators.validator_for(s)(s).iter_errors(data))
            problems += [f'schema: {"/".join(map(str, e.absolute_path))}: {e.message[:160]}' for e in errs[:10]]
    if expect_results is not None and total != expect_results:
        partial.append(f'SARIF holds {total} unsuppressed results but the scanner reported {expect_results}')
    return problems, partial


# --------------------------------------------------------------------------- verdict

def evaluate(scanner, report: Path, scanner_exit: int, args, register: Path | None, root: Path, today=None):
    today = today or dt.datetime.now(dt.timezone.utc).date()
    title = {'code-scanning': 'Code scanning alerts', 'shellcheck': 'ShellCheck', 'hadolint': 'Hadolint'}.get(
        scanner, scanner.capitalize())
    lines = [f'## {title}', '']
    if scanner_exit not in OK_EXITS[scanner]:
        lines.append(f'**Scanner failure** — {scanner} exited {scanner_exit}. No result; this is not a clean run.')
        return SCANNER, lines
    try:
        reg = load_register(register, today)
        baseline = load_baseline(getattr(args, 'baseline', None), scanner) if scanner in BASELINE_TOOLS else {}
    except RegisterError as exc:
        lines.append(f'**Invalid register** — {exc}.')
        return REGISTER, lines
    try:
        findings, partial, notes = PARSERS[scanner](_load_json(report), root, args)
        if getattr(args, 'sarif', None):
            expect = len([f for f in findings]) if scanner == 'semgrep' else None
            problems, more = validate_sarif(Path(args.sarif), Path(args.schema) if args.schema else None, expect)
            if problems:
                raise Malformed('SARIF invalid: ' + '; '.join(problems[:10]))
            partial += more
    except Malformed as exc:
        lines.append(f'**Malformed scanner output** — {exc}. No result; this is not a clean run.')
        return MALFORMED, lines
    if scanner_exit == 1 and not findings and scanner in ('bandit', 'osv'):
        lines.append(f'**Malformed scanner output** — {scanner} reported findings (exit 1) but the report lists none.')
        return MALFORMED, lines

    blocking = [f for f in findings if f['blocking']]
    debt, lowerable = [], []
    if scanner in BASELINE_TOOLS:
        blocking, debt, lowerable = apply_baseline(blocking, baseline)
        findings = blocking + debt
    args.debt = len(debt)
    advisories = [f for f in blocking if f.get('advisory')]
    others = [f for f in blocking if not f.get('advisory')]
    uncovered, accepted = [], []
    for f in advisories:
        ids = {f['rule'], *f.get('aliases', [])}
        e = next((e for e in reg['advisories'] if e['id'] in ids and e['package'].lower() == f['package'].lower()), None)
        (accepted.append((f, e)) if e else uncovered.append(f))
    by_tool = {}
    for f in others:
        by_tool.setdefault(f.get('tool', scanner if scanner != 'code-scanning' else 'codeql'), []).append(f)
    for tool, items in by_tool.items():
        u, a, n = apply_register(items, reg['findings'], tool)
        uncovered += u
        accepted += a
    reported = len(findings) - len(blocking) - len(debt)

    outside = 'not in the lint baseline' if scanner in BASELINE_TOOLS else 'without a register entry'
    if uncovered:
        lines += [f'**{len(uncovered)} blocking finding(s) {outside}.**', '',
                  '| Rule | Location | Severity |', '|---|---|---|']
        for f in sorted(uncovered, key=lambda f: (f['path'], f['line'], f['rule'])):
            where = f'{f["path"]}:{f["line"]}' if f['line'] else f['path']
            extra = f' ({f["package"]}, fix: {f.get("fix")})' if f.get('advisory') else ''
            lines.append(f'| {f["rule"]}{extra} | {where} | {f["severity"]} |')
    else:
        where = 'the lint baseline' if scanner in BASELINE_TOOLS else 'the register'
        lines.append(f'**No blocking finding** outside {where} ({len(findings)} finding(s) in total).')
    if accepted:
        lines += ['', f'{len(accepted)} finding(s) accepted in the register (reason, owner, expiry recorded there).']
    if debt:
        per_rule = {}
        for f in debt:
            per_rule[f['rule']] = per_rule.get(f['rule'], 0) + 1
        lines += ['', f'**Baseline debt:** {len(debt)} existing finding(s) in {len({f["path"] for f in debt})} '
                  f'file(s), recorded in {getattr(args, "baseline", None)} (not blocking; burn-down planned): ' +
                  ', '.join(f'{r} x{n}' for r, n in sorted(per_rule.items()))]
    if lowerable:
        lines += ['', 'Baseline entries that can be lowered (fewer findings than recorded): ' +
                  ', '.join(f'{p} {r} {n} -> {m}' for (r, p), n, m in lowerable)]
    if reported:
        lines += ['', f'{reported} finding(s) below the blocking threshold or in test code: reported, not blocking.']
    if reg['expired']:
        lines += ['', 'Expired register entries (no longer applied): ' +
                  ', '.join(f'{e.get("rule") or e.get("id")} {e.get("path") or e.get("package")} ({e["expires"]})'
                            for e in reg['expired'])]
    if notes:
        lines += ['', f'{len(notes)} file(s) noted, not code: ' + '; '.join(notes[:10])]
    if partial:
        lines += ['', f'**Incomplete scan** — {len(partial)} problem(s); part of the tree was not analysed:']
        lines += [f'- {p}' for p in partial[:50]]
        return PARTIAL, lines
    return (FINDINGS if uncovered else CLEAN), lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('scanner', choices=sorted(PARSERS) + ['register', 'sarif', 'baseline'])
    ap.add_argument('--report', type=Path)
    ap.add_argument('--scanner-exit', type=int, default=0)
    ap.add_argument('--register', type=Path, default=DEFAULT_REGISTER)
    ap.add_argument('--root', type=Path, default=Path.cwd())
    ap.add_argument('--sarif', help='SARIF file to validate as well (semgrep: must hold the same results)')
    ap.add_argument('--schema', help='SARIF JSON schema (scripts/ci/schemas/sarif-schema-2.1.0.json)')
    ap.add_argument('--block-severity', default='ERROR', help='semgrep: ERROR[,WARNING]; trivy: HIGH,CRITICAL')
    ap.add_argument('--min-severity', default='medium', choices=['low', 'medium', 'high'])
    ap.add_argument('--min-confidence', default='medium', choices=['low', 'medium', 'high'])
    ap.add_argument('--require-category', action='append', help='code-scanning: analysis category that must exist')
    ap.add_argument('--max-age-days', type=int, default=8)
    ap.add_argument('--summary', type=Path, help='append markdown here (e.g. $GITHUB_STEP_SUMMARY)')
    ap.add_argument('--baseline', type=Path, default=DEFAULT_BASELINE,
                    help='shellcheck/hadolint: per file and rule counts of existing findings')
    ap.add_argument('--tool', choices=BASELINE_TOOLS, help='baseline: which tool the report is from')
    ap.add_argument('--github-output', type=Path,
                    help='append state=<outcome> and debt=<n> here (e.g. $GITHUB_OUTPUT)')
    a = ap.parse_args(argv)
    a.debt = 0
    if a.scanner == 'baseline':
        if not (a.tool and a.report):
            ap.error('baseline needs --tool and --report')
        try:
            findings, _, _ = PARSERS[a.tool](_load_json(a.report), a.root.resolve(), a)
        except Malformed as exc:
            print(f'::error::{exc}')
            return MALFORMED
        print(json.dumps({a.tool: baseline_counts(findings)}, indent=1))
        return CLEAN
    if a.scanner == 'register':
        code, lines = check_register(a.register)
    elif a.scanner == 'sarif':
        if not a.sarif:
            ap.error('sarif needs --sarif')
        lines = ['## SARIF check', '']
        try:
            problems, partial = validate_sarif(Path(a.sarif), Path(a.schema) if a.schema else None)
        except Malformed as exc:
            problems, partial = [str(exc)], []
        code = MALFORMED if problems else PARTIAL if partial else CLEAN
        lines += [f'- {p}' for p in problems + partial] or ['**Valid** SARIF 2.1.0.']
    else:
        if a.report is None:
            ap.error(f'{a.scanner} needs --report')
        code, lines = evaluate(a.scanner, a.report, a.scanner_exit, a, a.register, a.root.resolve())
    text = '\n'.join(lines) + '\n'
    print(text)
    if a.summary:
        with a.summary.open('a', encoding='utf-8') as fh:
            fh.write(text + '\n')
    print(f'::{"notice" if code == CLEAN else "error"}::{a.scanner}: {STATE[code]}')
    if a.github_output:
        with a.github_output.open('a', encoding='utf-8') as fh:
            fh.write(f'state={STATE[code].replace(" ", "-")}\ndebt={a.debt}\n')
    return code


if __name__ == '__main__':
    sys.exit(main())
