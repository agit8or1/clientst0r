#!/usr/bin/env python3
"""Coverage ratchet: no unexplained reduction of line coverage (roadmap 117.155).

    python scripts/ci/coverage_ratchet.py --report coverage.json [--baseline scripts/ci/coverage-baseline.json]
        [--summary $GITHUB_STEP_SUMMARY] [--github-output $GITHUB_OUTPUT]

Compares the total line coverage of a coverage.py JSON report (`coverage json`) with the recorded baseline in
scripts/ci/coverage-baseline.json:

* mode "report-only" (the state until the first full CI run is recorded): a drop below the baseline, or no
  baseline yet, is a WARNING; the job does not fail.
* mode "enforce": a total more than `tolerance` percentage points below `percent` fails (exit 1).

An explained reduction (code deleted with its tests, a deliberate change of what is measured) lowers
`percent` in the same commit and adds an entry to `history` with the reason; a rise of more than one point is
reported so the baseline can be raised. Arming: after the first full run of .github/workflows/coverage.yml on
main, copy its total (TOTAL line of the job summary / totals.percent_covered of coverage.json) into `percent`, fill `measured`
(date, commit, run URL, lines valid/covered) and set mode to "enforce" -- see docs/QUALITY_BASELINE.md.

Exit codes: 0 pass or warning, 1 coverage fell below the enforced baseline, 2 the report or baseline is
missing or malformed (never a pass).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

OK, DROP, BAD = 0, 1, 2
MODES = ('report-only', 'enforce')


class Bad(Exception):
    pass


def read_total(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise Bad(f'{path} was not written')
    except (OSError, ValueError) as exc:
        raise Bad(f'{path} is not valid JSON: {exc}')
    totals = doc.get('totals') if isinstance(doc, dict) else None
    try:
        valid, covered = int(totals['num_statements']), int(totals['covered_lines'])
    except (TypeError, KeyError, ValueError):
        raise Bad(f'{path} is not a coverage.py JSON report (totals.num_statements / covered_lines)')
    if valid <= 0:
        raise Bad(f'{path} measured no lines (nothing ran under coverage)')
    return {'lines_valid': valid, 'lines_covered': covered, 'percent': round(100.0 * covered / valid, 2)}


def read_baseline(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise Bad(f'baseline {path} not found')
    except (OSError, ValueError) as exc:
        raise Bad(f'baseline {path} is not valid JSON: {exc}')
    if not isinstance(doc, dict) or doc.get('mode') not in MODES:
        raise Bad(f'baseline {path}: mode must be one of {", ".join(MODES)}')
    pct = doc.get('percent')
    if pct is not None and (isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 <= pct <= 100):
        raise Bad(f'baseline {path}: percent must be a number from 0 to 100, or null before the first CI run')
    tol = doc.get('tolerance', 0.1)
    if isinstance(tol, bool) or not isinstance(tol, (int, float)) or not 0 <= tol <= 2:
        raise Bad(f'baseline {path}: tolerance must be 0 to 2 percentage points')
    if doc['mode'] == 'enforce' and pct is None:
        raise Bad(f'baseline {path}: mode "enforce" needs a recorded percent')
    if not isinstance(doc.get('history', []), list):
        raise Bad(f'baseline {path}: history must be a list')
    return doc


def evaluate(total: dict, base: dict):
    """(exit code, state, lines) -- state is PASS, WARNING or FAIL."""
    pct, mode, tol = base.get('percent'), base['mode'], base.get('tolerance', 0.1)
    lines = ['## Line coverage', '',
             f'**{total["percent"]:.2f}%** of {total["lines_valid"]} production lines '
             f'({total["lines_covered"]} covered). Ratchet mode: {mode}.']
    if pct is None:
        lines += ['', '**WARNING** — no baseline recorded yet, so a reduction cannot be detected. Record this '
                  "run's total in scripts/ci/coverage-baseline.json once it is a full run on main "
                  '(docs/QUALITY_BASELINE.md).']
        return OK, 'WARNING', lines
    delta = round(total['percent'] - pct, 2)
    lines.append(f'Baseline {pct:.2f}% (tolerance {tol} points): change {delta:+.2f} points.')
    if delta < -tol:
        if mode == 'enforce':
            lines += ['', '**FAIL** — coverage fell below the recorded baseline. Add tests, or explain the '
                      'reduction by lowering `percent` with a `history` entry giving the reason.']
            return DROP, 'FAIL', lines
        lines += ['', '**WARNING** — below the baseline (report-only: not blocking until the ratchet is armed).']
        return OK, 'WARNING', lines
    if delta > 1:
        lines += ['', f'Coverage rose {delta:.2f} points: raise `percent` in the baseline to keep the gain.']
    return OK, 'PASS', lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--report', type=Path, required=True, help='coverage.json (coverage json)')
    ap.add_argument('--baseline', type=Path, default=Path('scripts/ci/coverage-baseline.json'))
    ap.add_argument('--summary', type=Path)
    ap.add_argument('--github-output', type=Path)
    a = ap.parse_args(argv)
    try:
        code, state, lines = evaluate(read_total(a.report), read_baseline(a.baseline))
    except Bad as exc:
        code, state, lines = BAD, 'FAIL', ['## Line coverage', '', f'**No result** — {exc}. This is not a pass.']
    text = '\n'.join(lines) + '\n'
    print(text)
    if a.summary:
        with a.summary.open('a', encoding='utf-8') as fh:
            fh.write(text + '\n')
    if a.github_output:
        with a.github_output.open('a', encoding='utf-8') as fh:
            fh.write(f'state={state}\n')
    level = {'PASS': 'notice', 'WARNING': 'warning'}.get(state, 'error')
    print(f'::{level}::coverage ratchet: {state}')
    return code


if __name__ == '__main__':
    sys.exit(main())
