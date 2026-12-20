#!/usr/bin/env python3
"""Quality ratchet: duplication, complexity, size and import cycles may not grow (roadmap 153.5).

    python3 scripts/quality/quality_ratchet.py                       # measure this checkout and compare
    python3 scripts/quality/quality_ratchet.py --metrics code-metrics.json   # compare an existing report
        [--baseline scripts/quality/quality-baseline.json] [--reasons scripts/quality/quality-reasons.json]
        [--json code-metrics.json] [--summary $GITHUB_STEP_SUMMARY] [--github-output $GITHUB_OUTPUT]
    python3 scripts/quality/quality_ratchet.py --record --reason "why"   # write the current figures as baseline

Compares the `ratchet` figures of scripts/quality/code_metrics.py (exact duplication %, structural duplicate
groups, maximum and average cyclomatic complexity, functions above complexity 10 and 20, functions over 150 lines,
modules over 2,000 lines, import cycles and the modules in them) with scripts/quality/quality-baseline.json:

* no baseline recorded (`metrics` null): WARNING, never a failure and never a pass;
* mode "report-only": growth is a WARNING;
* mode "enforce": any figure above its baseline value plus its tolerance FAILS, unless an unexpired entry in
  scripts/quality/quality-reasons.json accepts that figure up to a stated value with a reason, owner and review
  date (then WARNING: accepted growth is debt, not a pass);
* a figure that fell is reported so the baseline can be lowered (`--record`), keeping the gain.

`--record` writes the measured figures into the baseline with the date and commit and appends a history entry with
the given reason (lowering after an improvement, or raising with a reason the reviewer accepts).

Exit codes: 0 pass or warning, 1 a figure grew beyond the enforced baseline, 2 a missing or malformed baseline,
reasons file or metrics report, or rules that differ from the baseline's (never a pass).
GitHub output: state=PASS|WARNING|FAIL and debt=<number of warnings> (security.yml's audit report shows WARNING
when debt is not 0).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import code_metrics  # noqa: E402

OK, GREW, BAD = 0, 1, 2
MODES = ('report-only', 'enforce')
# Metric -> default tolerance (absolute). Percentages and the average may move by rounding; counts may not grow.
METRICS = {
    'duplication_percent': 0.02,
    'duplication_percent_python': 0.02,
    'duplication_percent_template': 0.02,
    'duplication_percent_js': 0.02,
    'duplication_percent_css': 0.02,
    'structural_groups': 0,
    'complexity_max': 0,
    'complexity_average': 0.01,
    'complexity_over_10': 0,
    'complexity_over_20': 0,
    'functions_over_150_lines': 0,
    'modules_over_2000_lines': 0,
    'import_cycles': 0,
    'modules_in_import_cycles': 0,
}


class Bad(Exception):
    pass


def _load(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise Bad(f'{what} {path} not found')
    except (OSError, ValueError) as exc:
        raise Bad(f'{what} {path} is not valid JSON: {exc}')


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0


def read_baseline(path: Path) -> dict:
    doc = _load(path, 'baseline')
    if not isinstance(doc, dict) or doc.get('mode') not in MODES:
        raise Bad(f'baseline {path}: mode must be one of {", ".join(MODES)}')
    if doc.get('rules_version') != code_metrics.RULES_VERSION:
        raise Bad(f'baseline {path}: rules_version {doc.get("rules_version")!r} differs from code_metrics '
                  f'{code_metrics.RULES_VERSION}; re-record the baseline with --record when the rules change')
    m = doc.get('metrics')
    if m is not None:
        if not isinstance(m, dict) or set(m) != set(METRICS) or not all(_num(v) for v in m.values()):
            raise Bad(f'baseline {path}: metrics must hold a non-negative number for each of {", ".join(METRICS)}')
    elif doc['mode'] == 'enforce':
        raise Bad(f'baseline {path}: mode "enforce" needs recorded metrics')
    tol = doc.get('tolerance', {})
    if not isinstance(tol, dict) or any(k not in METRICS or not _num(v) or v > 1 for k, v in tol.items()):
        raise Bad(f'baseline {path}: tolerance maps metric names to numbers from 0 to 1')
    if not isinstance(doc.get('history', []), list):
        raise Bad(f'baseline {path}: history must be a list')
    return doc


def read_reasons(path: Path | None, today: dt.date) -> dict:
    """{metric: (allowed value, entry)} of the unexpired accepted increases."""
    if path is None or not path.exists():
        return {}
    doc = _load(path, 'reasons file')
    entries = doc.get('accepted') if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        raise Bad(f'reasons file {path}: needs an "accepted" list')
    out: dict[str, tuple] = {}
    for i, e in enumerate(entries):
        where = f'reasons file {path}, entry {i + 1}'
        if not isinstance(e, dict):
            raise Bad(f'{where}: not an object')
        missing = [k for k in ('metric', 'allowed', 'reason', 'owner', 'review_by') if not e.get(k) and e.get(k) != 0]
        if missing:
            raise Bad(f'{where}: missing {", ".join(missing)}')
        if e['metric'] not in METRICS:
            raise Bad(f'{where}: unknown metric {e["metric"]!r}')
        if not _num(e['allowed']):
            raise Bad(f'{where}: allowed must be a non-negative number')
        if len(str(e['reason']).strip()) < 20:
            raise Bad(f'{where}: the reason must explain the increase (at least 20 characters)')
        try:
            review = dt.date.fromisoformat(str(e['review_by']))
        except ValueError:
            raise Bad(f'{where}: review_by must be a date (YYYY-MM-DD)')
        if review > today + dt.timedelta(days=366):
            raise Bad(f'{where}: review_by is more than a year ahead')
        if review < today:
            continue  # expired: no longer accepted, the increase fails again until reviewed
        prev = out.get(e['metric'])
        if prev is None or e['allowed'] > prev[0]:
            out[e['metric']] = (e['allowed'], e)
    return out


def evaluate(current: dict, base: dict, reasons: dict):
    """(exit code, state, debt, lines)."""
    missing = [k for k in METRICS if not _num(current.get(k))]
    if missing:
        raise Bad(f'metrics report lacks {", ".join(missing)}')
    lines = ['## Code quality ratchet', '', f'Mode: {base["mode"]}. Rules version {code_metrics.RULES_VERSION}.', '',
             '| Figure | Baseline | Now | Change | Result |', '|---|---:|---:|---:|---|']
    rec = base.get('metrics')
    if rec is None:
        for k in METRICS:
            lines.append(f'| {k} | – | {current[k]} | – | no baseline |')
        lines += ['', '**WARNING** — no baseline recorded yet, so growth cannot be detected. Record one with '
                  '`python3 scripts/quality/quality_ratchet.py --record --reason "..."` (docs/QUALITY_BASELINE.md).']
        return OK, 'WARNING', 1, lines
    tol = {**METRICS, **base.get('tolerance', {})}
    grew, accepted, fell = [], [], []
    for k in METRICS:
        now, was = current[k], rec[k]
        delta = round(now - was, 4)
        if delta > tol[k]:
            allowed = reasons.get(k)
            if allowed and now <= allowed[0]:
                accepted.append(k)
                result = f'accepted up to {allowed[0]} until {allowed[1]["review_by"]}'
            else:
                grew.append(k)
                result = '**grew**'
        elif delta < 0:
            fell.append(k)
            result = 'improved'
        else:
            result = 'ok'
        lines.append(f'| {k} | {was} | {now} | {delta:+g} | {result} |')
    lines.append('')
    if fell:
        lines.append(f'Improved: {", ".join(fell)}. Lower the baseline to keep the gain: '
                     '`python3 scripts/quality/quality_ratchet.py --record --reason "..."`.')
    if grew and base['mode'] == 'enforce':
        lines += ['', f'**FAIL** — grew beyond the recorded baseline: {", ".join(grew)}. Reduce it (extract the '
                  'shared code, split the function or module, break the cycle), or record why the increase is '
                  'needed in scripts/quality/quality-reasons.json (metric, allowed value, reason, owner, review_by).']
        return GREW, 'FAIL', len(grew) + len(accepted), lines
    if grew or accepted:
        what = ', '.join(grew + accepted)
        lines += ['', f'**WARNING** — above the baseline: {what} '
                  + ('(report-only: not blocking).' if grew else '(accepted in the reasons file).')]
        return OK, 'WARNING', len(grew) + len(accepted), lines
    lines += ['', '**PASS** — nothing grew.']
    return OK, 'PASS', 0, lines


def record(baseline_path: Path, current: dict, reason: str, commit: str | None, today: dt.date):
    try:
        doc = json.loads(baseline_path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        doc = {'mode': 'enforce', 'tolerance': {}, 'history': []}
    old = doc.get('metrics')
    doc['rules_version'] = code_metrics.RULES_VERSION
    doc['metrics'] = {k: current[k] for k in METRICS}
    doc['measured'] = {'date': today.isoformat(), 'commit': commit}
    doc.setdefault('history', []).append({'date': today.isoformat(), 'commit': commit, 'reason': reason,
                                          'previous': old, 'recorded': doc['metrics']})
    baseline_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--metrics', type=Path, help='a code_metrics.py JSON report (default: measure this checkout)')
    ap.add_argument('--root', type=Path, default=ROOT)
    ap.add_argument('--baseline', type=Path, default=HERE / 'quality-baseline.json')
    ap.add_argument('--reasons', type=Path, default=HERE / 'quality-reasons.json')
    ap.add_argument('--json', type=Path, help='also write the full metrics report here')
    ap.add_argument('--summary', type=Path)
    ap.add_argument('--github-output', type=Path)
    ap.add_argument('--record', action='store_true', help='write the measured figures as the new baseline')
    ap.add_argument('--reason', help='why the baseline changes (required with --record)')
    ap.add_argument('--today', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(dt.timezone.utc).date()
    try:
        if a.metrics:
            report = _load(a.metrics, 'metrics report')
            current = report.get('ratchet') if isinstance(report, dict) else None
            if not isinstance(current, dict):
                raise Bad(f'{a.metrics} has no "ratchet" section (not a code_metrics.py report)')
            if report.get('rules_version') != code_metrics.RULES_VERSION:
                raise Bad(f'{a.metrics} was made with rules version {report.get("rules_version")!r}, '
                          f'not {code_metrics.RULES_VERSION}')
            commit = report.get('commit')
        else:
            full = code_metrics.analyse(a.root)
            current = code_metrics.ratchet_summary(full)
            commit = code_metrics.git_commit(a.root)
            if a.json:
                a.json.write_text(json.dumps({'commit': commit, **full, 'ratchet': current}, indent=1) + '\n',
                                  encoding='utf-8')
        if a.record:
            if not a.reason or len(a.reason.strip()) < 10:
                raise Bad('--record needs --reason explaining the change')
            record(a.baseline, current, a.reason.strip(), commit, today)
            print(f'recorded {a.baseline}')
            return OK
        code, state, debt, lines = evaluate(current, read_baseline(a.baseline), read_reasons(a.reasons, today))
    except Bad as exc:
        code, state, debt, lines = BAD, 'FAIL', 0, ['## Code quality ratchet', '',
                                                     f'**No result** — {exc}. This is not a pass.']
    text = '\n'.join(lines) + '\n'
    print(text)
    if a.summary:
        with a.summary.open('a', encoding='utf-8') as fh:
            fh.write(text + '\n')
    if a.github_output:
        with a.github_output.open('a', encoding='utf-8') as fh:
            fh.write(f'state={state}\ndebt={debt}\n')
    level = {'PASS': 'notice', 'WARNING': 'warning'}.get(state, 'error')
    print(f'::{level}::code quality ratchet: {state}')
    return code


if __name__ == '__main__':
    sys.exit(main())
