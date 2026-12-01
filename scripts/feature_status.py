"""Feature inventory and the three progress indicators (standard library only).

docs/feature-inventory.json is the machine-readable record of every roadmap feature (the items extracted by
scripts/feature_extract.py from docs/ROADMAP.md and docs/ROADMAP_HISTORY.md, plus one phase-level entry "N.0" for
a phase written without separately annotated features). Each entry keeps three independent fields:

  implementation  complete | substantial | partial | early | not_started   (development credit 100/75/50/25/0)
  testing         automated (test_evidence: "path::Class" that must exist) | manual (verification: who/when/what)
                  | none
  readiness       ready | not_ready (readiness_gap says why)

and scope: current | future | withdrawn (scope_reason required unless current). Only current features count.

  Development completion = sum of implementation credit / (current features x 100)
  Testing & validation   = current features with automated or manual evidence / current features
  Production readiness   = current features marked ready / current features

All three use the same denominator, so they read as "share of the current scope that is developed / validated /
production-ready". Testing and readiness never count anything without evidence that validate() can check.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

CREDIT = {'complete': 100, 'substantial': 75, 'partial': 50, 'early': 25, 'not_started': 0}
IMPLEMENTATION_LABEL = {'complete': 'Complete', 'substantial': 'Substantial', 'partial': 'Partial',
                        'early': 'Early', 'not_started': 'Not started'}
TESTING = ('automated', 'manual', 'none')
READINESS = ('ready', 'not_ready')
SCOPES = ('current', 'future', 'withdrawn')
FIELDS = {'phase', 'title', 'scope', 'scope_reason', 'implementation', 'implementation_evidence',
          'implementation_note', 'testing', 'test_evidence', 'verification', 'readiness', 'readiness_gap',
          'reviewed'}

# What a roadmap annotation allows the inventory to say about implementation.
ANNOTATION_ALLOWS = {
    'shipped': {'complete'},
    'partial': {'substantial', 'partial', 'early'},
    'planned': {'not_started'},
    'blocked': {'not_started', 'early', 'partial', 'substantial'},
}
WITHDRAWN_ANNOTATIONS = {'dropped', 'moved', 're-scoped', 'deferred'}


def load(path: Path) -> dict:
    if not path.exists():
        return {'schema': 1, 'features': {}}
    return json.loads(path.read_text(encoding='utf-8'))


def dump(inv: dict) -> str:
    return json.dumps(inv, indent=1, sort_keys=True, ensure_ascii=False) + '\n'


def _class_exists(read, ref: str) -> bool:
    path, _, cls = ref.partition('::')
    if not cls or '..' in Path(path).parts:
        return False
    body = read(path)
    return body is not None and re.search(rf'^\s*class\s+{re.escape(cls)}\b', body, re.M) is not None


def expected_ids(features: list[dict], phases_without: list[str]) -> dict:
    """{id: (phase, roadmap annotation status)} for every feature the roadmap defines."""
    out = {f['id']: (f['phase'], f['status']) for f in features}
    for n in phases_without:
        out[f'{n}.0'] = (n, 'phase-level')
    return out


def validate(inv: dict, expected: dict, exists=None, read=None) -> list[str]:
    """Problems with the inventory. exists(path) / read(path) look at the working tree or a git ref; without
    them evidence files are not checked."""
    check_files = exists is not None and read is not None
    out = []
    feats = inv.get('features', {})
    for fid in sorted(set(expected) - set(feats), key=_key):
        out.append(f'Feature {fid}: in the roadmap but missing from docs/feature-inventory.json')
    for fid in sorted(set(feats) - set(expected), key=_key):
        out.append(f'Feature {fid}: in docs/feature-inventory.json but not in the roadmap')
    for fid in sorted(set(feats) & set(expected), key=_key):
        e = feats[fid]
        bad = sorted(set(e) - FIELDS)
        if bad:
            out.append(f'Feature {fid}: unknown field(s) {", ".join(bad)}')
        impl, test, ready, scope = e.get('implementation'), e.get('testing'), e.get('readiness'), e.get('scope')
        if impl not in CREDIT:
            out.append(f'Feature {fid}: implementation must be one of {", ".join(CREDIT)}')
        if test not in TESTING:
            out.append(f'Feature {fid}: testing must be one of {", ".join(TESTING)}')
        if ready not in READINESS:
            out.append(f'Feature {fid}: readiness must be one of {", ".join(READINESS)}')
        if scope not in SCOPES:
            out.append(f'Feature {fid}: scope must be one of {", ".join(SCOPES)}')
        if scope in ('future', 'withdrawn') and not (e.get('scope_reason') or '').strip():
            out.append(f'Feature {fid}: scope={scope} needs scope_reason')
        if scope == 'current' and impl in CREDIT and impl != 'not_started' and not e.get('implementation_evidence'):
            out.append(f'Feature {fid}: implementation={impl} needs implementation_evidence (files)')
        if check_files:
            for p in e.get('implementation_evidence') or []:
                if p.startswith('external:'):  # outside the repository (e.g. the gitignored mobile app): a note
                    continue
                if '..' in Path(p).parts or not exists(p):
                    out.append(f'Feature {fid}: implementation evidence {p} does not exist')
        if test == 'automated':
            refs = e.get('test_evidence') or []
            if not refs:
                out.append(f'Feature {fid}: testing=automated needs test_evidence ("path::TestClass")')
            if check_files:
                for ref in refs:
                    if not _class_exists(read, ref):
                        out.append(f'Feature {fid}: test evidence {ref} not found')
        elif test == 'manual':
            v = e.get('verification') or {}
            if not all((v.get(k) or '').strip() for k in ('date', 'by', 'note')):
                out.append(f'Feature {fid}: testing=manual needs verification {{date, by, note}}')
        elif e.get('test_evidence'):
            out.append(f'Feature {fid}: test_evidence given but testing={test}')
        if ready == 'ready' and not (impl == 'complete' and test in ('automated', 'manual') and scope == 'current'):
            out.append(f'Feature {fid}: ready needs implementation=complete, test evidence and scope=current')
        if ready == 'not_ready' and impl == 'complete' and test != 'none' and not (e.get('readiness_gap') or '').strip():
            out.append(f'Feature {fid}: complete and tested but not_ready without a readiness_gap')
        if fid in expected:
            phase, ann = expected[fid]
            if e.get('phase') != phase:
                out.append(f'Feature {fid}: inventory phase {e.get("phase")} but the roadmap has it in phase {phase}')
            if ann in WITHDRAWN_ANNOTATIONS and scope == 'current':
                out.append(f'Feature {fid}: roadmap marks it {ann} but scope is current')
            allowed = ANNOTATION_ALLOWS.get(ann)
            if allowed and scope == 'current' and impl in CREDIT and impl not in allowed:
                want = {'complete': 'shipped', 'not_started': 'planned'}.get(impl, 'partial')
                out.append(f'Feature {fid}: roadmap says {ann} but the inventory says implementation={impl}; '
                           f'mark the roadmap item *({want} …)* or correct the inventory')
    return out


def _key(fid: str):
    major, _, minor = fid.partition('.')
    n = re.match(r'(\d+)(.*)', minor or '0')
    return (int(major) if major.isdigit() else 0, int(n.group(1)) if n else 0, n.group(2) if n else '')


def _block(entries: list[dict]) -> dict:
    cur = [e for e in entries if e.get('scope') == 'current']
    n = len(cur)
    credit = sum(CREDIT.get(e.get('implementation'), 0) for e in cur)
    tested = sum(1 for e in cur if e.get('testing') in ('automated', 'manual'))
    ready = sum(1 for e in cur if e.get('readiness') == 'ready')
    impl_counts = {k: sum(1 for e in cur if e.get('implementation') == k) for k in CREDIT}
    implemented = impl_counts['complete']
    return {
        'features': n,
        'development_pct': _pct(credit, n * 100),
        'testing_pct': _pct(tested, n),
        'readiness_pct': _pct(ready, n),
        'implementation': impl_counts,
        'tested': tested,
        'ready': ready,
        'implemented_untested': sum(1 for e in cur if e.get('implementation') == 'complete'
                                    and e.get('testing') == 'none'),
        'tested_share_of_implemented_pct': _pct(sum(1 for e in cur if e.get('implementation') == 'complete'
                                                    and e.get('testing') != 'none'), implemented),
    }


def _pct(part: int, whole: int) -> float:
    if whole <= 0:
        return 0.0
    tenths = (part * 1000 * 2 + whole) // (whole * 2)
    return tenths / 10


def metrics(inv: dict, phase_areas: dict, areas: dict) -> dict:
    """Overall and per-area indicators. phase_areas: {phase number: [area keys]}; areas: {key: label}."""
    feats = inv.get('features', {})
    entries = list(feats.values())
    overall = _block(entries)
    overall['scope'] = {s: sum(1 for e in entries if e.get('scope') == s) for s in SCOPES}
    overall['total'] = len(entries)
    out_areas = []
    for key, label in areas.items():
        members = [e for e in entries if key in phase_areas.get(e.get('phase'), [])]
        b = _block(members)
        b.update({'key': key, 'label': label})
        out_areas.append(b)
    return {'overall': overall, 'areas': out_areas}


METHOD = {
    'unit': 'One feature = one roadmap item with a status annotation (numbered N.M, or marked <!-- f:N.M -->), in '
            'docs/ROADMAP.md or docs/ROADMAP_HISTORY.md; a phase written without separate items is one feature '
            'N.0. Each is counted once.',
    'scope': 'Only scope=current features count. future = optional, aspirational or long-term (including not-started '
             'phases scheduled for later), withdrawn = dropped, moved or re-scoped; both need a scope_reason.',
    'development': 'Development completion = sum of implementation credit / (current features x 100): complete 100 '
                   '(working; minor bugs or missing tests do not reduce it), substantial 75, partial 50, early 25, '
                   'not started 0. Stubs, placeholders and mock implementations are not implemented.',
    'testing': 'Testing & validation = current features with evidence / current features. automated = named test '
               'classes that exist in the repository; manual = a recorded verification (date, by, note). The '
               'generator checks that every cited test class and file exists.',
    'readiness': 'Production readiness = current features marked ready / current features. ready needs complete '
                 'implementation, test evidence and no known gap (unverified provider, sandbox only, owner '
                 'decision, known defect).',
    'rounding': 'Percentages are rounded half up to one decimal.',
}
