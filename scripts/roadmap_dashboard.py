#!/usr/bin/env python3
"""Regenerate the dashboard tables in docs/ROADMAP.md from the phase records.

The canonical record for each phase is two lines in docs/ROADMAP.md:

    ## Phase N — Title **(size · priority · area)** [status]
    <!-- phase: ws=A stage=1 state=partial view=next order=2 deps="…" next="…" blocker="…" unblock="…" note="…" -->

* The header line is what /core/roadmap.json and the in-app roadmap page read. Its bracket marker stays one of
  [planned], [in progress], [shipped — vX.Y.Z], [complete] (or the legacy **— shipped** / **— complete**).
* The comment refines it: state=partial|blocked|deferred|verify, the workstream (ws), program stage, NOW/NEXT/LATER
  view, dependencies, next action and blocker. Priority comes from the header (P0–P4); without one, the stage
  table's priority is shown with an asterisk.

Everything between `<!-- generated:NAME -->` and `<!-- /generated:NAME -->`, and the `**Status:**` line under
each phase record, is written by this script. Edit the records, then run:

    python3 scripts/roadmap_dashboard.py          # rewrite docs/ROADMAP.md, docs/dev-status.json, docs/dev-status.svg
    python3 scripts/roadmap_dashboard.py --check  # exit 1 if any of them is out of date or a record is invalid
    python3 scripts/roadmap_dashboard.py --check --compare origin/main   # also reconcile against a git ref
    python3 scripts/roadmap_dashboard.py --check --ref HEAD --compare origin/main   # check a commit, not the files

--compare REF (reconciliation) fails when, against REF, a phase or a history entry disappeared, a sub-item number
(N.M) is gone from both docs/ROADMAP.md and docs/ROADMAP_HISTORY.md, or a phase newly counted complete still has
planned or partial items in its history section. Unfinished work is never removed to raise the percentage: mark an
item *(dropped — reason)* or a phase state=deferred instead.

The same parse feeds the development status (dev_status(): categories, completion %, areas, active/inactive),
written to docs/dev-status.json and docs/dev-status.svg without timestamps, and imported by the in-app roadmap page
and /core/roadmap.json through core/roadmap_stats.py. The counting rules are in "How to update this roadmap".

Standard library only.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROADMAP = ROOT / 'docs' / 'ROADMAP.md'
ROADMAP_HISTORY = ROOT / 'docs' / 'ROADMAP_HISTORY.md'
INVENTORY = ROOT / 'docs' / 'feature-inventory.json'
README = ROOT / 'README.md'
sys.path.insert(0, str(Path(__file__).resolve().parent))
import feature_extract as fx  # noqa: E402  (sibling modules, standard library only)
import feature_status as fs  # noqa: E402
HISTORY_URL = 'https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md'

# Same pattern as core.views.roadmap_status_json.
HEADER_RE = re.compile(
    r'^##\s+Phase\s+(?P<num>\d+(?:\.\d+)?)'
    r'\s*[—\-]\s*(?P<title>.+?)'
    r'(?:\s*\*\*\((?P<size>[^)]+)\)\*\*)?'
    r'(?:\s*\*\*[—\-]\s*(?P<inline_status>shipped|complete)\*\*)?'
    r'(?:\s*\[(?P<bracket_status>[^\]]+)\])?'
    r'\s*$',
    re.MULTILINE,
)
META_RE = re.compile(r'^<!-- phase:(?P<body>.*?)-->\s*$')
PAIR_RE = re.compile(r'(\w+)=(?:"([^"]*)"|(\S+))')

WORKSTREAMS = {
    'A': 'Core PSA & Ticketing',
    'B': 'Billing & Financial Management',
    'C': 'Asset Management & Documentation',
    'D': 'RMM & Platform Integrations',
    'E': 'Sales & CRM',
    'F': 'Security & Administration',
    'G': 'Customer Portal & Communications',
    'H': 'Reporting, Analytics & Optional AI',
    'I': 'Deployment, Updates & Reliability',
}
STAGE_PRIORITY = {1: 'P0', 2: 'P1', 3: 'P2', 4: 'P3', 5: 'P3', 6: 'P3'}
STAGES = [
    (1, 'Core completion: PSA/RMM workflow, quote conversion, billing correctness, security, ticket workflow, setup'),
    (2, 'Backup management: St0r/UrBackup, Comet, one overview, alerts, reports, billing'),
    (3, 'Device management: MDM, compliance, Linux/macOS visibility, one device record'),
    (4, 'Sales and documentation: CRM discovery, estimator, quotes, documentation, discovery staging'),
    (5, 'Reporting and customer portal'),
    (6, 'Advanced integrations and optional AI'),
    (7, 'Polish, regression coverage, documentation, completion checklist'),
]
ICON = {
    'complete': '✅ Complete', 'verify': '✅ Complete — verify', 'in_progress': '🔵 In progress',
    'operational': '🟢 Operational', 'partial': '🟡 Partial', 'planned': '⬜ Planned', 'blocked': '🔴 Blocked',
    'deferred': '⏸️ Deferred',
}
# Record vocabulary. problems() reports anything outside it.
RECORD_KEYS = ('ws', 'area', 'stage', 'state', 'view', 'order', 'deps', 'next', 'blocker', 'unblock', 'note')
STATES = ('partial', 'blocked', 'deferred', 'verify', 'operational')
VIEWS = ('now', 'next', 'later')


def header_status(m: re.Match) -> str:
    bracket = (m.group('bracket_status') or '').strip().lower()
    inline = (m.group('inline_status') or '').strip().lower()
    if 'complete' in bracket or inline == 'complete' or 'shipped' in bracket or inline == 'shipped':
        return 'complete'
    if 'in progress' in bracket or 'in-progress' in bracket:
        return 'in_progress'
    return 'planned'


def parse(text: str) -> list[dict]:
    lines = text.split('\n')
    phases = []
    for i, line in enumerate(lines):
        m = HEADER_RE.match(line)
        if not m:
            continue
        meta, record = {}, None
        if i + 1 < len(lines):
            mm = META_RE.match(lines[i + 1])
            if mm:
                record = mm.group('body')
                for k, q, b in PAIR_RE.findall(record):
                    meta[k] = q if q else b
        size = (m.group('size') or '').strip()
        pr = re.search(r'\bP([0-4])\b', size)
        base = header_status(m)
        state = meta.get('state', '')
        if state in ('partial', 'blocked', 'deferred') and base != 'complete':
            shown = state
        elif state == 'verify' and base == 'complete':
            shown = 'verify'
        elif state == 'operational' and base == 'in_progress':
            shown = 'operational'
        else:
            shown = base
        stage = int(meta['stage']) if meta.get('stage', '').isdigit() else None
        if pr:
            prio = f'P{pr.group(1)}'
        elif stage in STAGE_PRIORITY and shown not in ('complete', 'verify'):
            prio = STAGE_PRIORITY[stage] + '\\*'
        else:
            prio = '—'
        version = re.search(r'v(\d+\.\d+\.\d+)', m.group('bracket_status') or '')
        phases.append({
            'num': m.group('num'), 'title': re.sub(r'\*\*', '', m.group('title')).strip(),
            'base': base, 'shown': shown, 'prio': prio, 'stage': stage, 'line': i,
            'version': version.group(1) if version else '', 'meta': meta,
            'has_meta': bool(meta), 'record': record,
        })
    return phases


def link(p: dict) -> str:
    return f'[{p["title"]}](#phase-{p["num"]})'


def cell(v: str) -> str:
    return (v or '—').replace('|', '/')


def is_open(p: dict) -> bool:
    return p['shown'] not in ('complete', 'verify')


def gen_counts(ph: list[dict], version: str) -> str:
    c = {k: sum(1 for p in ph if p['shown'] == k) for k in ICON}
    done = c['complete'] + c['verify']
    stages = sorted({p['stage'] for p in ph if p['stage'] and is_open(p) and p['meta'].get('view') == 'now'})
    active = f'Stage {stages[0]}' if stages else '—'
    rows = [
        '| | |', '|---|---|',
        '| Latest release | ![Latest release](https://img.shields.io/github/v/release/agit8or1/clientst0r?label=release) '
        '— see the [changelog](../CHANGELOG.md) |',
        '| Last roadmap audit | 2026-11-20 |',
        f'| Active stage | {active} — core completion (P0) |',
        f'| Phases | **{len(ph)}** in total |',
        f'| Phases complete (records) | **{fmt_pct(c["complete"], len(ph))}%** — {c["complete"]} of {len(ph)} phases '
        '([how this is counted](#maintaining)) |',
        f'| ✅ Complete | {done} (of which {c["verify"]} marked for verification) |',
        f'| 🟢 Operational | {c["operational"]} |',
        f'| 🔵 In progress | {c["in_progress"]} |',
        f'| 🟡 Partial | {c["partial"]} |',
        f'| ⬜ Planned | {c["planned"]} |',
        f'| 🔴 Blocked | {c["blocked"]} (plus blocked items inside other phases — see [Blockers](#blockers)) |',
        f'| ⏸️ Deferred | {c["deferred"]} |',
    ]
    return '\n'.join(rows)


def gen_view(ph: list[dict], view: str) -> str:
    sel = sorted((p for p in ph if p['meta'].get('view') == view and is_open(p)),
                 key=lambda p: (int(p['meta'].get('order', 99)), float(p['num'])))
    out = ['| # | Phase | Priority | Status | Next step | Depends on |', '|---|---|---|---|---|---|']
    for i, p in enumerate(sel, 1):
        out.append(f'| {i} | {p["num"]} — {link(p)} | {p["prio"]} | {ICON[p["shown"]]} | '
                   f'{cell(p["meta"].get("next"))} | {cell(p["meta"].get("deps"))} |')
    return '\n'.join(out)


def gen_later(ph: list[dict]) -> str:
    out = []
    for ws, name in WORKSTREAMS.items():
        sel = [p for p in ph if p['meta'].get('ws') == ws and is_open(p) and p['meta'].get('view') == 'later']
        if sel:
            out.append(f'- **{ws}. {name}:** ' + ', '.join(f'{p["num"]} {link(p)} ({p["prio"]})' for p in sel))
    return '\n'.join(out)


def gen_blockers(ph: list[dict]) -> str:
    out = ['| Phase | Blocker | Depends on | Decision / action needed | State |', '|---|---|---|---|---|']
    for p in ph:
        b = p['meta'].get('blocker')
        if b:
            out.append(f'| {p["num"]} — {link(p)} | {cell(b)} | {cell(p["meta"].get("deps"))} | '
                       f'{cell(p["meta"].get("unblock"))} | {ICON[p["shown"]]} |')
    return '\n'.join(out)


def gen_stages(ph: list[dict]) -> str:
    out = ['| Stage | Content | Priority | Phases |', '|---|---|---|---|']
    for n, text in STAGES:
        nums = [p['num'] for p in ph if p['stage'] == n]
        pr = STAGE_PRIORITY.get(n, '—')
        out.append(f'| {n} | {text} | {pr} | ' + (', '.join(f'[{x}](#phase-{x})' for x in nums) or 'remaining items') + ' |')
    out.append('| 8 | Rem0te functional expansion (separate backlog) | after Stage 7 | '
               '[Rem0te backlog](plans/platform-program/REM0TE_FEATURE_EXPANSION_ROADMAP.md) |')
    return '\n'.join(out)


def gen_matrix(ph: list[dict]) -> str:
    out = []
    for ws, name in WORKSTREAMS.items():
        sel = [p for p in ph if p['meta'].get('ws') == ws]
        open_ = [p for p in sel if is_open(p)]
        done = [p for p in sel if not is_open(p)]
        out.append(f'### {ws}. {name}\n')
        if open_:
            out.append('| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |')
            out.append('|---|---|---|---|---|---|')
            for p in open_:
                out.append(f'| {p["num"]} | {link(p)} | {p["prio"]} | {ICON[p["shown"]]} | '
                           f'{cell(p["meta"].get("deps"))} | {cell(p["meta"].get("next"))} |')
            out.append('')
        if done:
            out.append(f'<details markdown="1">\n<summary>{len(done)} completed phases</summary>\n')
            out.append('| ID | Feature | Status | Released | Note |')
            out.append('|---|---|---|---|---|')
            for p in done:
                out.append(f'| {p["num"]} | {link(p)} | {ICON[p["shown"]]} | '
                           f'{("v" + p["version"]) if p["version"] else "—"} | {cell(p["meta"].get("note"))} |')
            out.append('\n</details>\n')
    return '\n'.join(out).rstrip()


def gen_unprioritized(ph: list[dict]) -> str:
    sel = [p for p in ph if is_open(p) and p['prio'] == '—']
    return '\n'.join(f'- {p["num"]} — {link(p)} ({ICON[p["shown"]]})' for p in sel) or '- none'


def gen_verify(ph: list[dict]) -> str:
    out = ['| Phase | What to verify |', '|---|---|']
    for p in ph:
        if p['meta'].get('state') == 'verify':
            out.append(f'| {p["num"]} — {link(p)} | {cell(p["meta"].get("note") or p["meta"].get("next"))} |')
    return '\n'.join(out)


def status_line(p: dict) -> str:
    bits = [f'**Status:** {ICON[p["shown"]]}', f'**Priority:** {p["prio"]}']
    ws = p['meta'].get('ws')
    if ws in WORKSTREAMS:
        bits.append(f'**Workstream:** {ws}. {WORKSTREAMS[ws]}')
    areas = phase_areas(p)
    if areas:
        bits.append('**Area:** ' + ', '.join(AREAS[a] for a in areas))
    if p['meta'].get('deps'):
        bits.append(f'**Depends on:** {p["meta"]["deps"]}')
    line = ' · '.join(bits)
    if is_open(p) and p['meta'].get('next'):
        line += f'  \n**Next:** {p["meta"]["next"]}'
    if p['meta'].get('blocker'):
        line += f'  \n**Blocked:** {p["meta"]["blocker"]} — *unblocks when:* {p["meta"].get("unblock", "—")}'
    if p['meta'].get('note'):
        line += f'  \n**Note:** {p["meta"]["note"]}'
    return line


def render(text: str, version: str) -> str:
    ph = parse(text)
    blocks = {
        'counts': gen_counts(ph, version), 'now': gen_view(ph, 'now'), 'next': gen_view(ph, 'next'),
        'later': gen_later(ph), 'blockers': gen_blockers(ph), 'stages': gen_stages(ph),
        'matrix': gen_matrix(ph), 'verify': gen_verify(ph), 'unprioritized': gen_unprioritized(ph),
    }
    for name, body in blocks.items():
        pat = re.compile(r'(<!-- generated:%s -->)\n.*?(<!-- /generated:%s -->)' % (name, name), re.S)
        if not pat.search(text):
            raise SystemExit(f'docs/ROADMAP.md: markers for generated block "{name}" are missing')
        # blank lines keep Markdown parsers from treating the block as part of the HTML comment
        text = pat.sub(lambda m: m.group(1) + '\n\n' + body + '\n\n' + m.group(2), text)
    lines = text.split('\n')
    ph_lines = parse('\n'.join(lines))  # line numbers after the block rewrites above
    for p in reversed(ph_lines):  # bottom-up so earlier line numbers stay valid
        i = p['line'] + 2  # header, meta, status
        if p['has_meta'] and i < len(lines):
            if lines[i].startswith('**Status:**'):
                # a status line may span several lines joined by two-space breaks
                j = i
                while j + 1 < len(lines) and lines[j].endswith('  ') and lines[j + 1].startswith('**'):
                    j += 1
                lines[i:j + 1] = status_line(p).split('\n')
            else:
                lines[i:i] = status_line(p).split('\n') + ['']
    return '\n'.join(lines)


# ---------------------------------------------------------------------------------------------------------------
# Development status: docs/dev-status.json and docs/dev-status.svg, from the same parse as the tables above.
# The in-app roadmap page and /core/roadmap.json import dev_status() from this file (core/roadmap_stats.py).
# ---------------------------------------------------------------------------------------------------------------
DEV_STATUS_JSON = ROOT / 'docs' / 'dev-status.json'
DEV_STATUS_SVG = ROOT / 'docs' / 'dev-status.svg'

# Areas, in display order. A phase belongs to the area(s) named by area= in its record; without area=, to its
# workstream's area below. Workstreams A, G and I span several areas, so their phases must carry area=.
AREAS = {
    'psa': 'PSA', 'ticketing': 'Ticketing', 'billing': 'Billing', 'crm': 'CRM', 'documentation': 'Documentation',
    'security': 'Security', 'integrations': 'Integrations', 'reporting': 'Reporting', 'usability': 'Usability',
}
WORKSTREAM_AREA = {
    'B': 'billing', 'C': 'documentation', 'D': 'integrations', 'E': 'crm', 'F': 'security', 'H': 'reporting',
}

# Mutually exclusive categories, in display order: (key, label, parse()'s `shown` value).
CATEGORIES = (
    ('completed', 'Completed', 'complete'),
    ('operational', 'Operational', 'operational'),
    ('in_progress', 'In progress', 'in_progress'),
    ('partial', 'Partial', 'partial'),
    ('awaiting_verification', 'Awaiting verification', 'verify'),
    ('blocked', 'Blocked', 'blocked'),
    ('planned', 'Planned', 'planned'),
    ('deferred', 'Deferred', 'deferred'),
)
CATEGORY_OF = {shown: key for key, _label, shown in CATEGORIES}
CATEGORY_LABEL = {key: label for key, label, _shown in CATEGORIES}
CLOSED_CATEGORIES = ('completed', 'awaiting_verification')

# A phase counts as active when it is open and either sits in the NOW view or has a sub-item annotated
# *(shipped vX.Y.Z)* / *(partial — … vX.Y.Z …)* within the last RECENT_RELEASES patch releases of config/version.py.
RECENT_RELEASES = 20
ANNOTATION_RE = re.compile(r'\*\((?:shipped|partial)\b(.*?)\)\*', re.S)  # annotations wrap across lines
VERSION_RE = re.compile(r'\bv(\d+)\.(\d+)\.(\d+)\b')

METHOD = {
    'completion': 'percent_complete = completed / total phases, rounded half up to one decimal (0.0 when there are '
                  'no phases). completed = header marker [shipped — vX.Y.Z], [complete], **— shipped** or '
                  '**— complete**, without state=verify. Statuses come only from the phase records in '
                  'docs/ROADMAP.md, never from commits.',
    'categories': {
        'completed': 'Header shipped/complete, no state= (or a state that does not apply to a finished phase).',
        'operational': 'Header [in progress] with state=operational: shipped and in production use, work ongoing.',
        'in_progress': 'Header [in progress] with no state=, or with state=verify (verify applies only to a '
                       'finished phase).',
        'partial': 'Header not shipped/complete, state=partial.',
        'awaiting_verification': 'Header shipped/complete with state=verify.',
        'blocked': 'Header not shipped/complete, state=blocked.',
        'planned': 'Header [planned] or no marker, no state=.',
        'deferred': 'Header not shipped/complete, state=deferred.',
    },
    'areas': 'area= in the phase record (comma-separated; a phase counts toward every area it names), otherwise '
             'the workstream default: B billing, C documentation, D integrations, E CRM, F security, H reporting. '
             'Workstreams A, G and I need area=.',
    'activity': f'Open phases only (not completed or awaiting verification). active = view=now, or a sub-item '
                f'annotated *(shipped vX.Y.Z)* or *(partial ... vX.Y.Z)* within the last {RECENT_RELEASES} patch '
                f'releases of the reference version (config/version.py); inactive = not active but started '
                f'(in progress, operational, partial or blocked, or any shipped sub-item); not_started = the rest.',
}


def vtuple(v: str) -> tuple:
    m = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', v or '')
    return tuple(int(x) for x in m.groups()) if m else ()


def fmt_pct(part: int, whole: int) -> str:
    """Percentage rounded half up to one decimal, by integer arithmetic so every platform agrees."""
    if whole <= 0:
        return '0.0'
    tenths = (part * 1000 * 2 + whole) // (whole * 2)
    return f'{tenths // 10}.{tenths % 10}'


def category(p: dict) -> str:
    return CATEGORY_OF[p['shown']]


def phase_areas(p: dict) -> list[str]:
    raw = p['meta'].get('area', '')
    if raw:
        names = {a.strip() for a in raw.split(',') if a.strip()}
    else:
        default = WORKSTREAM_AREA.get(p['meta'].get('ws', ''))
        names = {default} if default else set()
    return [a for a in AREAS if a in names]


def sections(text: str, ph: list[dict]) -> dict:
    """Each phase's own lines: header to the next level-2 heading."""
    lines = text.split('\n')
    out = {}
    for p in ph:
        j = p['line'] + 1
        while j < len(lines) and not lines[j].startswith('## '):
            j += 1
        out[p['line']] = '\n'.join(lines[p['line']:j])
    return out


def last_activity(section: str) -> tuple:
    best = ()
    for m in ANNOTATION_RE.finditer(section):
        for v in VERSION_RE.findall(m.group(1)):
            best = max(best, tuple(int(x) for x in v))
    return best


def activity(p: dict, last: tuple, ref: tuple) -> str:
    if category(p) in CLOSED_CATEGORIES:
        return 'closed'
    recent = bool(last and ref and last[:2] == ref[:2] and last[2] > ref[2] - RECENT_RELEASES)
    if p['meta'].get('view') == 'now' or recent:
        return 'active'
    if category(p) in ('in_progress', 'operational', 'partial', 'blocked') or last:
        return 'inactive'
    return 'not_started'


def _summary(ph: list[dict]) -> dict:
    counts = {key: 0 for key, _l, _s in CATEGORIES}
    for p in ph:
        counts[category(p)] += 1
    return {'total': len(ph), 'completed': counts['completed'],
            'percent_complete': float(fmt_pct(counts['completed'], len(ph))), 'counts': counts}


def phases_without_features(text: str, history: str) -> list[str]:
    have = {f['phase'] for f in fx.all_features(text, history)}
    return [p['num'] for p in parse(text) if p['num'] not in have]


def dev_status(text: str, version: str, history: str | None = None, inventory: dict | None = None) -> dict:
    """Everything the status graphic, the JSON file and the in-app page show. Deterministic: no clock, sorted.
    With the feature inventory, also the three progress indicators (scripts/feature_status.py)."""
    ph = sorted(parse(text), key=lambda p: (float(p['num']), p['line']))
    ref = vtuple(version)
    secs = sections(text, ph)
    rows = []
    for p in ph:
        last = last_activity(secs[p['line']])
        rows.append({
            'number': p['num'], 'title': p['title'], 'category': category(p), 'areas': phase_areas(p),
            'activity': activity(p, last, ref), 'last_activity_version': '.'.join(map(str, last)) or None,
            'workstream': p['meta'].get('ws') or None,
        })
    overall = _summary(ph)
    acts = {'active': 0, 'inactive': 0, 'not_started': 0}
    for r in rows:
        if r['activity'] in acts:
            acts[r['activity']] += 1
    overall['activity'] = acts
    areas = []
    for key, label in AREAS.items():
        members = [p for p, r in zip(ph, rows) if key in r['areas']]
        a = _summary(members)
        a.update({'key': key, 'label': label,
                  'active': sum(1 for r in rows if key in r['areas'] and r['activity'] == 'active')})
        areas.append(a)
    out = {
        'schema': 1,
        'source': 'docs/ROADMAP.md',
        'reference_version': version,
        'categories': [{'key': k, 'label': l} for k, l, _s in CATEGORIES],
        'overall': overall,
        'areas': areas,
        'phases': rows,
        'method': METHOD,
    }
    if inventory is not None:
        f = fs.metrics(inventory, {p['num']: phase_areas(p) for p in ph}, AREAS)
        f['method'] = fs.METHOD
        f['source'] = 'docs/feature-inventory.json'
        out['features'] = f
        out['schema'] = 2
    return out


def closed_phase_problems(text: str, inventory: dict) -> list[str]:
    """A phase recorded complete (or awaiting verification) must not hold a current feature that is not complete."""
    out = []
    feats = inventory.get('features', {})
    for p in parse(text):
        if category(p) not in CLOSED_CATEGORIES:
            continue
        open_ = sorted((k for k, e in feats.items() if e.get('phase') == p['num'] and e.get('scope') == 'current'
                        and e.get('implementation') != 'complete'), key=fs._key)
        if open_:
            out.append(f'Phase {p["num"]} is recorded complete but features {", ".join(open_)} are not; reopen the '
                       f'phase (state=partial) or finish them')
    return out


def gen_progress(st: dict) -> str:
    """Markdown for the generated progress blocks in docs/ROADMAP.md and README.md."""
    f = st.get('features')
    if not f:
        return '_The feature inventory (docs/feature-inventory.json) is missing._'
    o = f['overall']
    im = o['implementation']
    lines = [
        '| Indicator | Current scope | |',
        '|---|---|---|',
        f'| **Development completion** | **{o["development_pct"]:.1f}%** | {im["complete"]} complete, '
        f'{im["substantial"]} substantial, {im["partial"]} partial, {im["early"]} early, {im["not_started"]} not '
        f'started (credit 100/75/50/25/0) |',
        f'| **Testing & validation** | **{o["testing_pct"]:.1f}%** | {o["tested"]} of {o["features"]} features '
        f'with test evidence; {o["implemented_untested"]} implemented features awaiting tests |',
        f'| **Production readiness** | **{o["readiness_pct"]:.1f}%** | {o["ready"]} of {o["features"]} features '
        f'implemented, tested and without a known gap |',
        '',
        f'{o["features"]} current features counted; {o["scope"]["future"]} future and {o["scope"]["withdrawn"]} '
        f'withdrawn features are excluded ({o["total"]} in the inventory). Development completion, testing and '
        f'readiness are separate measures, never combined. Method: [Development status](DEVELOPMENT_STATUS.md).',
        '',
        '| Area | Features | Development | Testing | Readiness |',
        '|---|---:|---:|---:|---:|',
    ]
    for a in f['areas']:
        lines.append(f'| {a["label"]} | {a["features"]} | {a["development_pct"]:.1f}% | {a["testing_pct"]:.1f}% | '
                     f'{a["readiness_pct"]:.1f}% |')
    return '\n'.join(lines)


def _replace_block(text: str, name: str, body: str, where: str) -> str:
    pat = re.compile(r'(<!-- generated:%s -->)\n.*?(<!-- /generated:%s -->)' % (name, name), re.S)
    if not pat.search(text):
        raise SystemExit(f'{where}: markers for generated block "{name}" are missing')
    return pat.sub(lambda m: m.group(1) + '\n\n' + body + '\n\n' + m.group(2), text)


def render_json(st: dict) -> str:
    import json
    return json.dumps(st, indent=2, sort_keys=True, ensure_ascii=False) + '\n'


# Colours from docs/ux/SHARED_DESIGN_SYSTEM.md (status graphics and chart series), light / dark; every fill is at
# least 3:1 against its background and text at least 4.5:1.
SVG_COLOURS = {
    'completed': ('#15803D', '#4ADE80'), 'operational': ('#0D9488', '#2DD4BF'),
    'in_progress': ('#2563EB', '#60A5FA'), 'partial': ('#B45309', '#FBBF24'),
    'awaiting_verification': ('#7C3AED', '#A78BFA'), 'blocked': ('#DC2626', '#F87171'),
    'planned': ('#64748B', '#94A3B8'), 'deferred': ('#DB2777', '#F472B6'),
}
SVG_THEME = {  # class: (light, dark)
    'bg': ('#FFFFFF', '#0D1117'), 'edge': ('#D0D7DE', '#30363D'), 'tx': ('#0F172A', '#E6EDF3'),
    'mu': ('#475569', '#9198A1'), 'track': ('#E2E8F0', '#21262D'),
}


def allocate(counts: list[int], width: int) -> list[int]:
    """Split `width` pixels in proportion to counts (largest remainder; ties go to the earlier category)."""
    total = sum(counts)
    if total <= 0:
        return [0] * len(counts)
    base = [c * width // total for c in counts]
    rems = sorted(range(len(counts)), key=lambda i: (-(counts[i] * width % total), i))
    for i in rems[:width - sum(base)]:
        base[i] += 1
    return base


def _bar(x: int, y: int, w: int, h: int, counts: dict, label: str) -> list[str]:
    keys = [k for k, _l, _s in CATEGORIES]
    widths = allocate([counts[k] for k in keys], w)
    out = [f'<rect class="track" x="{x}" y="{y}" width="{w}" height="{h}" rx="3"/>']
    cx = x
    for k, wd in zip(keys, widths):
        if wd:
            out.append(f'<rect class="c-{k.replace("_", "-")}" x="{cx}" y="{y}" width="{wd}" height="{h}">'
                       f'<title>{label}: {CATEGORY_LABEL[k]} {counts[k]}</title></rect>')
            cx += wd
    return out


INDICATORS = (  # (key in features.overall, label, colour class)
    ('development_pct', 'Development completion', 'c-completed'),
    ('testing_pct', 'Testing & validation', 'c-in-progress'),
    ('readiness_pct', 'Production readiness', 'c-operational'),
)


def _gauge(x: int, y: int, w: int, h: int, pct: float, cls: str, label: str) -> list[str]:
    fill = int(round(w * max(0.0, min(pct, 100.0)) / 100))
    out = [f'<rect class="track" x="{x}" y="{y}" width="{w}" height="{h}" rx="3"/>']
    if fill:
        out.append(f'<rect class="{cls}" x="{x}" y="{y}" width="{fill}" height="{h}" rx="3">'
                   f'<title>{label}: {pct:.1f}%</title></rect>')
    return out


def render_svg(st: dict) -> str:
    from xml.sax.saxutils import escape
    labels = CATEGORY_LABEL
    o, W, pad = st['overall'], 840, 24
    bw = W - 2 * pad
    f = st.get('features')
    top = 60
    parts_desc = []
    css = ['text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}']
    dark = []
    for cls, (lt, dk) in SVG_THEME.items():
        prop = 'stroke' if cls == 'edge' else 'fill'
        css.append(f'.{cls}{{{prop}:{lt}}}')
        dark.append(f'.{cls}{{{prop}:{dk}}}')
    for k, (lt, dk) in SVG_COLOURS.items():
        cls = 'c-' + k.replace('_', '-')
        css.append(f'.{cls}{{fill:{lt}}}')
        dark.append(f'.{cls}{{fill:{dk}}}')
    css.append('@media (prefers-color-scheme:dark){' + ''.join(dark) + '}')
    body = []
    y = top
    if f:
        fo = f['overall']
        for key, label, cls in INDICATORS:
            body.append(f'<text class="tx" x="{pad}" y="{y + 14}" font-size="14">{escape(label)}</text>')
            body.append(f'<text class="tx" x="{W - pad}" y="{y + 14}" font-size="16" font-weight="700" '
                        f'text-anchor="end">{fo[key]:.1f}%</text>')
            body += _gauge(pad + 200, y + 3, bw - 200 - 80, 14, fo[key], cls, escape(label))
            y += 30
        im = fo['implementation']
        body.append(f'<text class="mu" x="{pad}" y="{y + 10}" font-size="12">{fo["features"]} current features: '
                    f'{im["complete"]} complete, {im["substantial"]} substantial, {im["partial"]} partial, '
                    f'{im["early"]} early, {im["not_started"]} not started (credit 100/75/50/25/0)</text>')
        body.append(f'<text class="mu" x="{pad}" y="{y + 28}" font-size="12">{fo["implemented_untested"]} '
                    f'implemented features awaiting tests · {fo["scope"]["future"]} future and '
                    f'{fo["scope"]["withdrawn"]} withdrawn features not counted</text>')
        y += 52
        parts_desc.append(f'Development completion {fo["development_pct"]:.1f}%, testing and validation '
                          f'{fo["testing_pct"]:.1f}%, production readiness {fo["readiness_pct"]:.1f}% of '
                          f'{fo["features"]} current features.')
    body.append(f'<text class="tx" x="{pad}" y="{y + 12}" font-size="14" font-weight="600">Phase status</text>')
    body.append(f'<text class="mu" x="{W - pad}" y="{y + 12}" font-size="12" text-anchor="end">{o["completed"]} of '
                f'{o["total"]} phases complete per their records ({o["percent_complete"]:.1f}%)</text>')
    y += 20
    body += _bar(pad, y, bw, 14, o['counts'], 'All phases')
    y += 34
    colw = bw // 4
    for i, (k, l, _s) in enumerate(CATEGORIES):
        x, yy = pad + (i % 4) * colw, y + (i // 4) * 22
        body.append(f'<rect class="c-{k.replace("_", "-")}" x="{x}" y="{yy - 10}" width="11" height="11" rx="2"/>')
        body.append(f'<text class="tx" x="{x + 17}" y="{yy}" font-size="13">{l} '
                    f'<tspan font-weight="700">{o["counts"][k]}</tspan></text>')
    y += 44
    a = o['activity']
    body.append(f'<text class="mu" x="{pad}" y="{y}" font-size="13">Open phases: {a["active"]} active · '
                f'{a["inactive"]} inactive · {a["not_started"]} not started</text>')
    y += 34
    body.append(f'<text class="tx" x="{pad}" y="{y}" font-size="14" font-weight="600">By area</text>')
    body.append(f'<text class="mu" x="{W - pad}" y="{y}" font-size="12" text-anchor="end">'
                + ('development · testing · readiness' if f else 'complete / phases · active') + '</text>')
    y += 14
    lx, bx, bwa = pad, pad + 120, bw - 120 - 230
    fareas = {x['key']: x for x in f['areas']} if f else {}
    for i, ar in enumerate(st['areas']):
        yy = y + i * 26
        body.append(f'<text class="tx" x="{lx}" y="{yy + 11}" font-size="13">{escape(ar["label"])}</text>')
        if f:
            fa = fareas[ar['key']]
            body += _gauge(bx, yy, bwa, 12, fa['development_pct'], 'c-completed', escape(ar['label']) + ' development')
            body.append(f'<text class="tx" x="{W - pad}" y="{yy + 11}" font-size="13" text-anchor="end">'
                        f'{fa["development_pct"]:.1f}% · {fa["testing_pct"]:.1f}% · {fa["readiness_pct"]:.1f}% '
                        f'({fa["features"]})</text>')
        else:
            body += _bar(bx, yy, bwa, 12, ar['counts'], ar['label'])
            body.append(f'<text class="tx" x="{W - pad}" y="{yy + 11}" font-size="13" text-anchor="end">'
                        f'{ar["completed"]} / {ar["total"]} · {ar["percent_complete"]:.1f}% · '
                        f'{ar["active"]} active</text>')
    H = y + 26 * len(st['areas']) + 14
    counts_text = ', '.join(f'{labels[k]} {o["counts"][k]}' for k in labels)
    parts_desc.append(f'Phases: {o["completed"]} of {o["total"]} complete per their records. {counts_text}. '
                      f'Open phases: {a["active"]} active, {a["inactive"]} inactive, {a["not_started"]} not started.')
    if f:
        parts_desc.append('By area (development, testing, readiness): ' + '; '.join(
            f'{x["label"]} {x["development_pct"]:.1f}%, {x["testing_pct"]:.1f}%, {x["readiness_pct"]:.1f}%'
            for x in f['areas']) + '.')
    parts_desc.append(f'Generated from docs/ROADMAP.md and docs/feature-inventory.json at v{st["reference_version"]}.')
    head = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
        'aria-labelledby="ds-title ds-desc">',
        '<title id="ds-title">Clientst0r development status</title>',
        f'<desc id="ds-desc">{escape(" ".join(parts_desc))}</desc>',
        '<style>' + ''.join(css) + '</style>',
        f'<rect class="bg edge" x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="8"/>',
        f'<text class="tx" x="{pad}" y="38" font-size="18" font-weight="600">Development status</text>',
        f'<text class="mu" x="{W - pad}" y="38" font-size="12" text-anchor="end">current release scope · '
        f'v{escape(st["reference_version"])}</text>',
    ]
    return '\n'.join(head + body + ['</svg>']) + '\n'


def current_version() -> str:
    m = re.search(r"VERSION\s*=\s*'([^']+)'", (ROOT / 'config' / 'version.py').read_text())
    return m.group(1) if m else '?'


def problems(text: str, version: str = '') -> list[str]:
    """Everything that makes the records unreadable or the counts untrustworthy. --check fails on any of these."""
    out = []
    ph = parse(text)
    lines = text.split('\n')
    headers = {p['line'] for p in ph}
    for i, line in enumerate(lines):
        if re.match(r'^##\s+Phase\b', line) and i not in headers:
            out.append(f'line {i + 1}: phase header does not match "## Phase N — Title **(size)** [status]"')
        if line.lstrip().startswith('<!-- phase:'):
            if not META_RE.match(line):
                out.append(f'line {i + 1}: malformed phase record (must be one line ending in -->)')
            elif i - 1 not in headers:
                out.append(f'line {i + 1}: phase record is not directly under a phase header')
    seen = {}
    for p in ph:
        n, meta = p['num'], p['meta']
        if n in seen:
            out.append(f'Phase {n}: duplicate phase number (lines {seen[n] + 1} and {p["line"] + 1})')
        seen.setdefault(n, p['line'])
        if not p['has_meta']:
            out.append(f'Phase {n}: no <!-- phase: … --> record under the header')
        elif meta.get('ws') not in WORKSTREAMS:
            out.append(f'Phase {n}: workstream must be one of {", ".join(WORKSTREAMS)}')
        if p['record'] is not None:
            rest = PAIR_RE.sub('', p['record']).strip()
            if rest:
                out.append(f'Phase {n}: unreadable text in the record: {rest[:40]!r}')
        for k in sorted(set(meta) - set(RECORD_KEYS)):
            out.append(f'Phase {n}: unknown record key {k}= (allowed: {", ".join(RECORD_KEYS)})')
        state = meta.get('state')
        if state is not None and state not in STATES:
            out.append(f'Phase {n}: unknown state={state} (allowed: {", ".join(STATES)})')
        elif state in ('partial', 'blocked', 'deferred', 'operational') and p['base'] == 'complete':
            out.append(f'Phase {n}: header says shipped/complete but state={state}; change one of them')
        elif state == 'operational' and p['base'] != 'in_progress':
            out.append(f'Phase {n}: state=operational needs the [in progress] header marker')
        if meta.get('view') is not None and meta['view'] not in VIEWS:
            out.append(f'Phase {n}: unknown view={meta["view"]} (allowed: {", ".join(VIEWS)})')
        if 'area' in meta:
            bad = sorted({a.strip() for a in meta['area'].split(',')} - set(AREAS))
            if bad:
                out.append(f'Phase {n}: unknown area {", ".join(bad)} (allowed: {", ".join(AREAS)})')
        if not phase_areas(p):
            out.append(f'Phase {n}: no area — add area= (one or more of {", ".join(AREAS)}) to the record')
        if f'<a id="phase-{n}"></a>' not in text:
            out.append(f'Phase {n}: missing anchor <a id="phase-{n}"></a>')
    sec = sections(text, ph)
    for p in ph:
        if category(p) in CLOSED_CATEGORIES:
            left = UNFINISHED_RE.findall(sec[p['line']])
            if left:
                out.append(f'Phase {p["num"]}: counted complete but still lists {len(left)} planned or partial '
                           'item(s); finish them, move them to another phase, or keep the phase open')
    st = dev_status(text, version)
    if sum(st['overall']['counts'].values()) != st['overall']['total'] or st['overall']['total'] != len(ph):
        out.append('status counts do not add up to the number of phases')
    for a in st['areas']:
        if sum(a['counts'].values()) != a['total']:
            out.append(f'area {a["key"]}: status counts do not add up to its phases')
    return out


UNFINISHED_RE = re.compile(r'\*\((?:planned|partial)\b')
SUBITEM_RE = re.compile(r'\*\*(\d+\.\d+[a-z]?)\s|^#{2,4}\s+Sub-phase\s+(\d+\.\d+[a-z]?)\b'
                        r'|<!-- f:(\d+\.\d+[a-z]?) -->', re.M)
HISTORY_PHASE_RE = re.compile(r'^###\s+Phase\s+(\d+)\b', re.M)


def subitem_ids(*texts: str) -> set:
    return {a or b or c for t in texts for a, b, c in SUBITEM_RE.findall(t)}


def history_sections(history: str) -> dict:
    parts = HISTORY_PHASE_RE.split(history)
    out = {}
    for i in range(1, len(parts), 2):
        out[parts[i]] = out.get(parts[i], '') + parts[i + 1]
    return out


def reconcile(base_roadmap: str, base_history: str, roadmap: str, history: str) -> list[str]:
    """What changed between a base (e.g. origin/main or the previous push) and now that would make the roadmap or
    its percentages untrustworthy. Items may change status or move to the history file; they may not vanish."""
    out = []
    old_ph, new_ph = parse(base_roadmap), parse(roadmap)
    new_nums = {p['num'] for p in new_ph}
    for p in old_ph:
        if p['num'] not in new_nums:
            out.append(f'Phase {p["num"]} ({p["title"]}) was removed from docs/ROADMAP.md; phases are never '
                       'deleted (use state=deferred, or keep a completed phase\'s header and link)')
    gone = subitem_ids(base_roadmap, base_history) - subitem_ids(roadmap, history)
    for n in sorted(gone, key=lambda x: [int(y) if y.isdigit() else y for y in re.split(r'[.]', x)]):
        out.append(f'Sub-item {n} disappeared from both docs/ROADMAP.md and docs/ROADMAP_HISTORY.md; mark it '
                   '*(dropped — reason)* instead of deleting it')
    old_hist = set(HISTORY_PHASE_RE.findall(base_history))
    for n in sorted(old_hist - set(HISTORY_PHASE_RE.findall(history)), key=int):
        out.append(f'Phase {n} was removed from docs/ROADMAP_HISTORY.md; history is never deleted')
    was_closed = {p['num'] for p in old_ph if category(p) in CLOSED_CATEGORIES}
    hist = history_sections(history)
    for p in new_ph:
        if category(p) == 'completed' and p['num'] not in was_closed:
            left = UNFINISHED_RE.findall(hist.get(p['num'], ''))
            if left:
                out.append(f'Phase {p["num"]}: newly marked complete, but its history section lists {len(left)} '
                           'planned or partial item(s)')
    return out


def git_show(ref: str, path: Path) -> str | None:
    """The file at a git ref, or None when the ref or file does not exist."""
    try:
        r = subprocess.run(['git', 'show', f'{ref}:{path.relative_to(ROOT).as_posix()}'], cwd=ROOT,
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def git_tracked(ref: str) -> set | None:
    """Paths (files and their parent directories) present at a git ref, or None when it can't be listed."""
    try:
        r = subprocess.run(['git', 'ls-tree', '-r', '-t', '--name-only', ref], cwd=ROOT,
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return set(r.stdout.splitlines()) if r.returncode == 0 else None


def outputs(text: str, version: str, history: str = '', inventory: dict | None = None,
            readme: str | None = None) -> dict:
    """Every generated file, keyed by path: the rewritten roadmap (and README) plus the status JSON and graphic."""
    new = render(text, version)
    st = dev_status(new, version, history, inventory)
    files = {}
    if inventory is not None:
        block = gen_progress(st)
        new = _replace_block(new, 'progress', block, 'docs/ROADMAP.md')
        if readme is not None:
            files[README] = _replace_block(readme, 'progress', block.replace('](DEVELOPMENT_STATUS.md)',
                                                                         '](docs/DEVELOPMENT_STATUS.md)'), 'README.md')
    files.update({ROADMAP: new, DEV_STATUS_JSON: render_json(st), DEV_STATUS_SVG: render_svg(st)})
    return files


def _arg(argv: list[str], name: str) -> str | None:
    if name in argv:
        i = argv.index(name)
        if i + 1 >= len(argv):
            raise SystemExit(f'{name} needs a git ref')
        return argv[i + 1]
    return None


def report(lines: list[str]) -> None:
    """Print failures; under GitHub Actions also as error annotations and in the job summary."""
    gha = os.environ.get('GITHUB_ACTIONS') == 'true'
    for line in lines:
        print(f'::error title=Roadmap reconciliation::{line}' if gha else line)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if gha and summary and lines:
        with open(summary, 'a', encoding='utf-8') as fh:
            fh.write('### Roadmap reconciliation failed\n\n' + ''.join(f'- {x}\n' for x in lines)
                     + '\nFix the records in docs/ROADMAP.md, then run `python3 scripts/roadmap_dashboard.py` '
                       'and commit the generated files with the change.\n')


def main(argv: list[str]) -> int:
    ref, base = _arg(argv, '--ref'), _arg(argv, '--compare')
    if ref is not None:
        def read(path):
            body = git_show(ref, path)
            if body is None and path in (ROADMAP, ROOT / 'config' / 'version.py'):
                raise SystemExit(f'{path.relative_to(ROOT)} not found at {ref}')
            return body
        text = read(ROADMAP)
        m = re.search(r"VERSION\s*=\s*'([^']+)'", read(ROOT / 'config' / 'version.py'))
        version = m.group(1) if m else '?'
        history = read(ROADMAP_HISTORY) or ''

        tracked = git_tracked(ref)

        def exists(rel):
            # One listing of the ref instead of a `git show` per evidence path: faster, and binary
            # evidence (screenshots) is never decoded as text.
            if tracked is not None:
                return Path(rel).as_posix() in tracked
            return git_show(ref, ROOT / rel) is not None

        def read_rel(rel):
            return git_show(ref, ROOT / rel)
    else:
        def read(path):
            return path.read_text(encoding='utf-8') if path.exists() else None
        text = read(ROADMAP)
        version = current_version()
        history = read(ROADMAP_HISTORY) or ''

        def exists(rel):
            return (ROOT / rel).exists()

        def read_rel(rel):
            p = ROOT / rel
            return p.read_text(encoding='utf-8', errors='replace') if p.is_file() else None
    inv_text = read(INVENTORY)
    inventory = __import__('json').loads(inv_text) if inv_text else None
    files = outputs(text, version, history, inventory, read(README))
    errs = problems(files[ROADMAP], version)
    if inventory is None:
        errs.append('docs/feature-inventory.json is missing')
    else:
        expected = fs.expected_ids(fx.all_features(text, history), phases_without_features(text, history))
        errs += fs.validate(inventory, expected, exists, read_rel)
        errs += closed_phase_problems(files[ROADMAP], inventory)
    if base is not None:
        base_roadmap = git_show(base, ROADMAP)
        if base_roadmap is None:
            print(f'note: no docs/ROADMAP.md at {base}; reconciliation skipped')
        else:
            errs += reconcile(base_roadmap, git_show(base, ROADMAP_HISTORY) or '', text, history)
    if '--check' in argv or ref is not None:
        stale = [f'{path.relative_to(ROOT)} is out of date: run python3 scripts/roadmap_dashboard.py and commit it'
                 for path, body in files.items() if read(path) != body]
        report(stale + errs)
        return 1 if stale or errs else 0
    for path, body in files.items():
        if not path.exists() or path.read_text(encoding='utf-8') != body:
            path.write_text(body, encoding='utf-8')
    report(errs)
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
