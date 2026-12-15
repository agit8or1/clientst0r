"""What-if remediation planner (118.21, spec section 20). Pure and deterministic.

The plan is projected by running the full engine on the stored inputs with the chosen remediations applied: a
control becomes verified effective with full coverage (the engine's own "fixed control"), a finding becomes
remediated and verified. Overlapping improvements are therefore never simply added up. The current inputs are
never modified and nothing is stored here.

The AI score adjustment (OPTIONAL AI) is left out of both sides, so the projection compares engine scores.
Higher means more risk: a positive `reduction` is less risk.
"""

from dataclasses import dataclass, replace
from typing import Any, Optional

from . import constants as C
from . import scenarios as scenario_model
from .config import DEFAULT_MODEL, ScoringModel
from .engine import _fixed_control, compute, direction
from .inputs import AssessmentInputs

MAX_SOLO_PROJECTIONS = 40


@dataclass(frozen=True)
class PlanItem:
    item_id: str
    kind: str                       # 'control' or 'finding' ('tracked' = not modelled by the engine)
    ref: str = ''                   # control id, or finding id / dedup key
    scope_id: Any = '*'             # control scope (None = customer-wide, '*' = every scope)
    label: str = ''
    labor_hours: Optional[float] = None
    one_time_cost: Optional[float] = None
    monthly_cost: Optional[float] = None
    depends_on: tuple = ()          # item ids this remediation waits for (recorded by a technician)


def dependency_order(ids, deps):
    """Order `ids` so every item comes after the items it waits for, keeping
    the given order (the priority) wherever the dependencies allow.

    `deps` maps an item id to the ids it waits for; ids outside `ids` are
    ignored here (they are reported as missing prerequisites by plan()).
    Returns (order, cyclic): items caught in a dependency cycle cannot be
    ordered and are appended in priority order, listed in `cyclic`."""
    ids = list(dict.fromkeys(ids))
    present = set(ids)
    pos = {i: n for n, i in enumerate(ids)}
    waits = {i: {d for d in (deps.get(i) or ()) if d in present and d != i} for i in ids}
    order, done = [], set()
    while True:
        ready = [i for i in ids if i not in done and waits[i] <= done]
        if not ready:
            break
        nxt = min(ready, key=pos.__getitem__)
        order.append(nxt)
        done.add(nxt)
    cyclic = [i for i in ids if i not in done]
    return order + cyclic, cyclic


def apply_items(inputs: AssessmentInputs, items):
    """(new inputs, applied item ids, unmatched item ids). The original inputs are never modified."""
    applied, unmatched = [], []
    controls = list(inputs.controls)
    findings = list(inputs.findings)
    intel = list(inputs.intel)
    for item in items:
        hit = False
        if item.kind == 'control':
            for i, c in enumerate(controls):
                if c.control_id == item.ref and (item.scope_id == '*' or c.scope_id == item.scope_id):
                    controls[i] = _fixed_control(c)
                    hit = True
        elif item.kind == 'finding':
            keys = set()
            for f in findings:
                if item.ref in (f.finding_id, f.key):
                    keys.add(f.key)
            for i, f in enumerate(findings):
                if f.key in keys:
                    findings[i] = replace(f, status=C.FINDING_REMEDIATED_VERIFIED)
                    hit = True
            for i, m in enumerate(intel):
                if m.key in keys or item.ref in (m.match_id, m.key):
                    intel[i] = replace(m, status=C.INTEL_REMEDIATED)
                    hit = True
        (applied if hit else unmatched).append(item.item_id)
    new = replace(inputs, controls=tuple(controls), findings=tuple(findings), intel=tuple(intel))
    return new, tuple(applied), tuple(unmatched)


def _score(r):
    return r.residual_estimate


def _critical_findings(result):
    return tuple(sorted(f.key for f in result.findings
                        if f.severity == C.SEVERITY_CRITICAL and f.status in C.FINDING_COUNTING_STATUSES))


def _scenario_rows(cur, proj):
    out = []
    for a, b in zip(cur, proj):
        ca = a.residual_estimate if a.applicable else None
        cb = b.residual_estimate if b.applicable else None
        out.append({'key': a.key, 'title': a.title, 'applicable': a.applicable,
                    'current': ca, 'projected': cb, 'current_insufficient': a.insufficient,
                    'projected_insufficient': b.insufficient,
                    'current_band': a.band, 'projected_band': b.band,
                    'delta': None if ca is None or cb is None else cb - ca})
    return out


def _sum(values):
    vals = [float(v) for v in values if v is not None]
    return round(sum(vals), 2) if vals else None


def plan(inputs: AssessmentInputs, items, model: ScoringModel = DEFAULT_MODEL, *,
         max_solo=MAX_SOLO_PROJECTIONS) -> dict:
    """Project a plan. Returns JSON-safe data:

    current / projected (engine score estimate, band, insufficient), reduction, direction, per-category and
    per-scenario changes, remaining critical overrides and critical findings, per-item solo reduction and effort,
    the recommended order (critical conditions first, then risk reduction per hour of effort, never before a
    remediation an item waits for), the projected risk after each step of that order, dependencies (cycles and
    prerequisites outside the plan reported) and cost totals.
    """
    items = list(items)
    base = replace(inputs, adjustment=None)
    current = compute(base, model, explain=False)
    new_inputs, applied, unmatched = apply_items(base, items)
    projected = compute(new_inputs, model, explain=False)

    cats = []
    for cat in C.CATEGORIES:
        a, b = current.category(cat), projected.category(cat)
        if a is None or b is None:
            continue
        cats.append({'category': cat, 'label': C.CATEGORY_LABELS[cat], 'applicable': a.applicable,
                     'current': None if a.residual is None else round(a.residual, 1),
                     'projected': None if b.residual is None else round(b.residual, 1),
                     'delta': None if a.residual is None or b.residual is None else round(b.residual - a.residual, 1)})

    cur_scen = scenario_model.evaluate(current, model)
    proj_scen = scenario_model.evaluate(projected, model)

    current_triggers = {(o.key, o.source_ref, o.scope_id or '') for o in current.overrides}
    solo = {}
    if len(items) <= max_solo:
        for item in items:
            if item.item_id in unmatched:
                continue
            alt_inputs, _a, _u = apply_items(base, [item])
            alt = compute(alt_inputs, model, explain=False)
            alt_triggers = {(o.key, o.source_ref, o.scope_id or '') for o in alt.overrides}
            solo[item.item_id] = (round(current.residual_exact - alt.residual_exact, 2),
                                  bool(current_triggers - alt_triggers))

    rows = []
    for item in items:
        red, resolves = solo.get(item.item_id, (None, False))
        effort = item.labor_hours if item.labor_hours and item.labor_hours > 0 else None
        per_hour = round(red / effort, 3) if red is not None and effort else None
        rows.append({'id': item.item_id, 'kind': item.kind, 'ref': item.ref, 'label': item.label or item.ref,
                     'scope_id': item.scope_id if item.scope_id != '*' else None,
                     'matched': item.item_id in applied, 'solo_reduction': red, 'resolves_override': resolves,
                     'labor_hours': item.labor_hours, 'one_time_cost': item.one_time_cost,
                     'monthly_cost': item.monthly_cost, 'reduction_per_hour': per_hour})

    def order_key(r):
        return (not r['resolves_override'], r['reduction_per_hour'] is None, -(r['reduction_per_hour'] or 0),
                -(r['solo_reduction'] or 0), r['label'], r['id'])
    priority = [r['id'] for r in sorted((r for r in rows if r['matched']), key=order_key)]
    # Dependencies (recorded by a technician): an item never comes before what it waits for. A prerequisite
    # that is not part of the plan is reported, never silently assumed done.
    in_plan = {it.item_id for it in items}
    deps = {it.item_id: tuple(d for d in (it.depends_on or ()) if d != it.item_id) for it in items}
    order, cyclic = dependency_order(priority, deps)
    missing = {i: [d for d in ds if d not in in_plan] for i, ds in deps.items()}
    for r in rows:
        r['depends_on'] = [d for d in deps.get(r['id'], ()) if d in in_plan]
        r['missing_prerequisites'] = missing.get(r['id']) or []
        r['in_cycle'] = r['id'] in cyclic
    # The projected risk after each step of the order: one engine run per step (bounded like the solo runs).
    steps = []
    if len(order) <= max_solo:
        by_id = {it.item_id: it for it in items}
        done = []
        for iid in order:
            done.append(by_id[iid])
            step_inputs, _a, _u = apply_items(base, done)
            res = compute(step_inputs, model, explain=False)
            steps.append({'id': iid, 'score': _score(res), 'band': res.technical_band,
                          'exact': round(res.residual_exact, 2)})
    monthly = _sum(r['monthly_cost'] for r in rows)
    return {
        'direction': 'higher score = higher risk',
        'model_version': model.version, 'scenario_model_version': scenario_model.SCENARIO_MODEL_VERSION,
        'current': {'score': _score(current), 'band': current.technical_band, 'insufficient': current.insufficient,
                    'exact': round(current.residual_exact, 2), 'override_floor': current.override_floor},
        'projected': {'score': _score(projected), 'band': projected.technical_band,
                      'insufficient': projected.insufficient, 'exact': round(projected.residual_exact, 2),
                      'override_floor': projected.override_floor},
        'reduction': round(current.residual_exact - projected.residual_exact, 2),
        'change': direction(_score(current), _score(projected)).direction,
        'categories': cats,
        'scenarios': _scenario_rows(cur_scen, proj_scen),
        'remaining_overrides': [{'key': o.key, 'floor': o.floor, 'condition': o.condition, 'scope_id': o.scope_id,
                                 'remediation': o.remediation} for o in projected.overrides],
        'remaining_critical_findings': list(_critical_findings(projected)),
        'items': rows, 'order': order, 'applied': list(applied), 'unmatched': list(unmatched),
        'dependencies': {i: list(d) for i, d in deps.items() if d}, 'dependency_cycles': list(cyclic),
        'steps': steps,
        'totals': {'labor_hours': _sum(r['labor_hours'] for r in rows),
                   'one_time_cost': _sum(r['one_time_cost'] for r in rows), 'monthly_cost': monthly,
                   'annual_cost': round(monthly * 12, 2) if monthly is not None else None,
                   'items_without_estimate': sum(1 for r in rows if r['labor_hours'] is None
                                                 and r['one_time_cost'] is None and r['monthly_cost'] is None)},
    }


__all__ = ['PlanItem', 'apply_items', 'dependency_order', 'plan', 'MAX_SOLO_PROJECTIONS']
