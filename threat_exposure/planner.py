"""What-if remediation planner service (118.21, spec section 20).

    engine_state(org) -> (ScoreResult | None, AssessmentInputs | None, ScoringModel | None)
    candidates(org, result) -> [candidate dict]     open findings, missing / partial controls, the recommended set
    project(org, ids) -> projection dict             the pure engine on the stored inputs, changes applied
    save_plan(user, org, name, ids, notes='') -> RemediationPlan (projected; audited)
    convert(plan, kind, user) -> (linked, skipped)   tickets / projects / quotes through remediation.py
    set_dependency(user, plan, item, prereq, add=True) dependencies between a plan's remediations (audited)
    latest_plan(org) -> RemediationPlan | None

The projection re-runs the deterministic engine (threat_exposure.scoring.planner) on the inputs stored with the
customer's latest ScoreResult (ScoreEngineData), for ONE customer, on request. It never writes a ScoreResult,
a snapshot or a control answer: the actual score is unchanged until remediation is verified. A saved plan is
labelled projected everywhere.

Candidates. A finding that mirrors a control gap (origin control_gap, or an override raised by a control) is
the same remediation as its control, so it is offered once, as the control, with the finding's effort and cost
attached and the finding linked for conversions. Findings the engine scores directly (manual, candidate) are
offered as findings. Detection findings (remote tools, unrecoverable systems) are tracked in a plan but the
engine has no input to change for them, so they project no change and are labelled so.
"""
from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import transaction

from . import access, audit
from .scoring import constants as C

SWITCH = 'remediation_planning_enabled'
VIEW_PERM = 'threat_view_recommendations'
SAVE_PERM = 'threat_manage_findings'
COST_PERM = 'threat_view_costs'
MAX_ITEMS = 60
CLOSED_STATUSES = ('remediated', 'false_positive')


class NoInputs(Exception):
    """No stored engine inputs for the customer yet (recalculate first)."""


def enabled():
    return access.feature_enabled(SWITCH)


def engine_state(org):
    from .models import ScoreEngineData, ScoreResult
    result = (ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk')
              .only('pk', 'computed_at', 'model_version', 'config_revision', 'inputs_hash', 'engine_score',
                    'final_score', 'residual_estimate', 'band', 'technical_band', 'insufficient_data', 'breakdown',
                    'organization_id').first())
    if result is None:
        return None, None, None
    data = ScoreEngineData.objects.filter(organization=org, result=result).first()
    if data is None:
        return result, None, None
    return result, data.engine_inputs(), data.engine_model()


def control_item_id(control_id, scope_id):
    return f'c:{control_id}@{scope_id or "customer"}'


def _scope_from(text):
    return None if text in ('customer', '', None) else text


def _num(v):
    return float(v) if v is not None else None


def _finding_target(f):
    """('control', control id, scope id or '*') or ('finding', engine id, None) or ('tracked', '', None)."""
    from .models.findings import MIRROR_ORIGINS
    src = f.source_ref or ''
    if f.origin == 'control_gap' and src.startswith('control:'):
        cid, _, sid = src[len('control:'):].partition('@')
        return 'control', cid, _scope_from(sid)
    if f.origin == 'override' and src.startswith('control:'):
        cid = src[len('control:'):].partition('@')[0]
        return 'control', cid, '*'
    if f.origin in MIRROR_ORIGINS:
        return 'tracked', '', None
    return 'finding', f'finding:{f.pk}', None


def _scope_names(result):
    names = {}
    for sc in ((result.breakdown or {}).get('scenarios') or {}).get('items', []) if result else []:
        for s in sc.get('affected_scopes') or []:
            names[s['scope_id']] = s['name']
    return names


def candidates(org, result):
    """Every remediation the planner offers, keyed by item id, in a stable order."""
    from .models import Finding
    breakdown = (result.breakdown or {}) if result is not None else {}
    names = _scope_names(result)
    out = {}
    recommended = {}
    for r in breakdown.get('recommendations') or []:
        if r.get('kind') == 'control':
            recommended[control_item_id(r.get('ref'), r.get('scope_id'))] = r.get('overall_reduction')
        else:
            recommended[('finding', r.get('ref'))] = r.get('overall_reduction')
    for cat in breakdown.get('categories') or []:
        for n in cat.get('controls') or []:
            iid = control_item_id(n.get('control_id'), n.get('scope_id'))
            if n.get('status') not in ('missing', 'partial') and iid not in recommended:
                continue
            sid = n.get('scope_id')
            out[iid] = {
                'id': iid, 'kind': 'control', 'ref': n.get('control_id'), 'scope_id': sid,
                'label': n.get('name') or n.get('control_id'), 'scope_name': names.get(sid, sid) if sid else '',
                'category': cat.get('category'), 'category_label': cat.get('label'), 'status': n.get('status'),
                'state_label': n.get('state_label') or '', 'severity': '', 'finding_id': None,
                'labor_hours': None, 'one_time_cost': None, 'monthly_cost': None,
                'recommended': iid in recommended, 'overall_reduction': recommended.get(iid, n.get('overall_reduction')),
            }
    findings = (Finding.objects.filter(organization=org).exclude(status__in=CLOSED_STATUSES)
                .only('pk', 'title', 'category', 'severity', 'status', 'origin', 'source_ref', 'dedup_key',
                      'estimated_labor_hours', 'estimated_one_time_cost', 'estimated_monthly_cost',
                      'organization_id').order_by('pk'))
    for f in findings:
        kind, ref, sid = _finding_target(f)
        costs = {'labor_hours': _num(f.estimated_labor_hours), 'one_time_cost': _num(f.estimated_one_time_cost),
                 'monthly_cost': _num(f.estimated_monthly_cost)}
        if kind == 'control':
            iid = control_item_id(ref, sid) if sid != '*' else f'c:{ref}@*'
            row = out.get(iid)
            if row is None:
                row = out[iid] = {
                    'id': iid, 'kind': 'control', 'ref': ref, 'scope_id': sid, 'label': f.title,
                    'scope_name': names.get(sid, sid) if sid and sid != '*' else '', 'category': f.category,
                    'category_label': dict(C.CATEGORY_LABELS).get(f.category, f.category), 'status': 'finding',
                    'state_label': '', 'recommended': iid in recommended, 'overall_reduction': recommended.get(iid),
                }
            row.update(severity=f.severity, finding_id=f.pk, finding_title=f.title, **costs)
            continue
        iid = f'f:{f.pk}'
        rec_key = ('finding', f.dedup_key)
        out[iid] = {
            'id': iid, 'kind': kind, 'ref': ref, 'scope_id': None, 'label': f.title, 'scope_name': '',
            'category': f.category, 'category_label': dict(C.CATEGORY_LABELS).get(f.category, f.category),
            'status': f.status, 'state_label': '', 'severity': f.severity, 'finding_id': f.pk,
            'finding_title': f.title, 'recommended': rec_key in recommended,
            'overall_reduction': recommended.get(rec_key), **costs,
        }
    for row in out.values():
        row.setdefault('severity', '')
        row.setdefault('finding_id', None)
        for k in ('labor_hours', 'one_time_cost', 'monthly_cost'):
            row.setdefault(k, None)
    order = {k: i for i, k in enumerate(C.CATEGORIES)}
    return sorted(out.values(), key=lambda r: (not r['recommended'], -(r['overall_reduction'] or 0),
                                               order.get(r['category'], 99), r['label'], r['id']))


def recommended_ids(cands):
    return [c['id'] for c in cands if c['recommended']]


def _plan_items(rows, deps=None):
    from .scoring.planner import PlanItem
    deps = deps or {}
    items = []
    for r in rows:
        kind = r['kind'] if r['kind'] in ('control', 'finding') else 'tracked'
        scope = '*' if r['kind'] == 'control' and (r['scope_id'] == '*') else r['scope_id']
        items.append(PlanItem(item_id=r['id'], kind=kind, ref=r['ref'] or '', scope_id=scope, label=r['label'],
                              labor_hours=r.get('labor_hours'), one_time_cost=r.get('one_time_cost'),
                              monthly_cost=r.get('monthly_cost'),
                              depends_on=tuple(deps.get(r['id']) or r.get('depends_on') or ())))
    return items


def project(org, ids, *, result=None, inputs=None, model=None, cands=None):
    """(projection, chosen candidate rows). Runs the pure engine for this
    one customer; nothing is stored."""
    from .scoring.planner import plan
    if inputs is None:
        result, inputs, model = engine_state(org)
    if inputs is None:
        raise NoInputs('Recalculate the score first: no stored engine inputs for this customer.')
    cands = cands if cands is not None else candidates(org, result)
    by_id = {c['id']: c for c in cands}
    chosen = [by_id[i] for i in dict.fromkeys(ids) if i in by_id][:MAX_ITEMS]
    projection = plan(inputs, _plan_items(chosen), model)
    projection['based_on'] = result.pk
    projection['tracked'] = [c['id'] for c in chosen if c['kind'] not in ('control', 'finding')]
    return projection, chosen


def _dec(v):
    return Decimal(str(v)) if v is not None else None


def save_plan(user, org, name, ids, notes='', *, request=None):
    """Store the projection of the chosen items as a plan (projected only)."""
    if not access.has_perm(user, org, SAVE_PERM):
        raise PermissionDenied(f'This needs the {SAVE_PERM} permission for this customer.')
    from .models import RemediationPlan, ScoringConfig
    result, inputs, model = engine_state(org)
    if inputs is None:
        raise NoInputs('Recalculate the score first: no stored engine inputs for this customer.')
    projection, chosen = project(org, ids, result=result, inputs=inputs, model=model)
    totals = projection['totals']
    plan = RemediationPlan.objects.create(
        organization=org, name=(name or 'Remediation plan').strip()[:200], notes=notes or '', based_on=result,
        inputs_hash=result.inputs_hash, model_version=projection['model_version'],
        scenario_model_version=projection['scenario_model_version'], config_revision=ScoringConfig.get().revision,
        items=[{k: c.get(k) for k in ('id', 'kind', 'ref', 'scope_id', 'scope_name', 'label', 'category',
                                      'category_label', 'severity', 'finding_id', 'labor_hours', 'one_time_cost',
                                      'monthly_cost')} for c in chosen],
        current_score=projection['current']['score'], projected_score=projection['projected']['score'],
        current_band=projection['current']['band'], projected_band=projection['projected']['band'],
        projected_insufficient=projection['projected']['insufficient'], reduction=projection['reduction'],
        labor_hours=_dec(totals['labor_hours']), one_time_cost=_dec(totals['one_time_cost']),
        monthly_cost=_dec(totals['monthly_cost']), projection=projection, created_by=user, updated_by=user)
    audit.record(user, 'create', plan, f'Remediation plan "{plan.name}" saved (projected {plan.current_score} -> '
                 f'{plan.projected_score}; the actual score is unchanged)', event='threat_plan_saved', request=request,
                 extra={'items': len(chosen), 'reduction': plan.reduction})
    return plan


def set_status(user, plan, status, *, request=None):
    if not access.has_perm(user, plan.organization_id, SAVE_PERM):
        raise PermissionDenied(f'This needs the {SAVE_PERM} permission for this customer.')
    before = plan.status
    plan.status = status
    plan.updated_by = user
    plan.save(update_fields=['status', 'updated_by', 'updated_at'])
    audit.record(user, 'update', plan, f'Remediation plan "{plan.name}" {status}', event='threat_plan_status',
                 request=request, changes=audit.diff({'status': before}, {'status': status}))


def convert(plan, kind, user, *, request=None):
    """Create (or reuse) a ticket, project or quote for every finding the plan
    links, through remediation.py: one of each per finding, never a
    duplicate. Returns (linked rows, skipped rows)."""
    from . import remediation
    from .models import Finding
    if kind not in ('ticket', 'project', 'quote'):
        raise ValueError(kind)
    if not access.has_perm(user, plan.organization_id, SAVE_PERM):
        raise PermissionDenied(f'This needs the {SAVE_PERM} permission for this customer.')
    action = {'ticket': remediation.create_ticket, 'project': remediation.create_project,
              'quote': remediation.create_quote}[kind]
    ids = [it.get('finding_id') for it in plan.items if it.get('finding_id')]
    findings = {f.pk: f for f in Finding.objects.filter(organization_id=plan.organization_id, pk__in=ids)
                .select_related('organization')}
    linked, skipped = [], []
    for it in plan.items:
        f = findings.get(it.get('finding_id'))
        if f is None:
            skipped.append({'item': it.get('label'), 'reason': 'no finding to convert (record the gap as a finding '
                                                               'first)'})
            continue
        try:
            record, created = action(f, user)
        except remediation.ActionUnavailable as exc:
            skipped.append({'item': it.get('label'), 'reason': str(exc)})
            continue
        linked.append({'finding_id': f.pk, 'kind': kind, 'record_id': record.pk, 'created': created,
                       'label': str(getattr(record, 'ticket_number', '') or record)[:200]})
    with transaction.atomic():
        from .models import RemediationPlan
        locked = RemediationPlan.objects.select_for_update().get(pk=plan.pk)
        known = {(c.get('finding_id'), c.get('kind')) for c in locked.conversions}
        rows = list(locked.conversions) + [{k: v for k, v in row.items() if k != 'created'} for row in linked
                                           if (row['finding_id'], row['kind']) not in known]
        locked.conversions = rows
        locked.updated_by = user
        locked.save(update_fields=['conversions', 'updated_by', 'updated_at'])
        plan.conversions = rows
    audit.record(user, 'update', plan, f'Remediation plan "{plan.name}": {kind}s linked for {len(linked)} '
                 f'finding(s), {len(skipped)} skipped', event='threat_plan_converted', request=request,
                 extra={'kind': kind, 'created': sum(1 for r in linked if r['created']), 'linked': len(linked)})
    return linked, skipped


# --- dependencies between remediations ----------------------------------------------------------------------

class DependencyError(ValueError):
    pass


def plan_dependencies(plan):
    """{item id: [item ids it waits for]} of a saved plan."""
    return {it['id']: list(it.get('depends_on') or []) for it in plan.items if it.get('depends_on')}


def _reproject(plan):
    """Re-run the projection of a saved plan on the inputs it was made from
    (its based_on result), so the order and the per-step risk follow the
    dependencies. When those inputs are gone, only the order is recomputed."""
    from .models import ScoreEngineData
    from .scoring.planner import dependency_order, plan as run_plan
    deps = plan_dependencies(plan)
    data = (ScoreEngineData.objects.filter(organization_id=plan.organization_id, result_id=plan.based_on_id).first()
            if plan.based_on_id else None)
    if data is not None:
        projection = run_plan(data.engine_inputs(), _plan_items(plan.items, deps), data.engine_model())
        projection['based_on'] = plan.based_on_id
        projection['tracked'] = [it['id'] for it in plan.items if it.get('kind') not in ('control', 'finding')]
        return projection
    projection = dict(plan.projection or {})
    ids = {it['id'] for it in plan.items}
    order, cyclic = dependency_order(projection.get('order') or [], deps)
    rows = []
    for r in projection.get('items') or []:
        ds = deps.get(r['id']) or []
        rows.append(dict(r, depends_on=[d for d in ds if d in ids], missing_prerequisites=[d for d in ds
                                                                                      if d not in ids],
                         in_cycle=r['id'] in cyclic))
    projection.update(items=rows, order=order, dependencies=deps, dependency_cycles=cyclic, steps=[])
    return projection


def set_dependency(user, plan, item_id, prereq_id, *, add=True, request=None):
    """Record (or remove) that `item_id` waits for `prereq_id` in a saved
    plan. Both must be items of the plan; a dependency that would close a
    cycle is refused. The projection is re-run so the order respects it."""
    if not access.has_perm(user, plan.organization_id, SAVE_PERM):
        raise PermissionDenied(f'This needs the {SAVE_PERM} permission for this customer.')
    from .models import RemediationPlan
    from .scoring.planner import dependency_order
    with transaction.atomic():
        locked = RemediationPlan.objects.select_for_update().get(pk=plan.pk)
        labels = {it['id']: it.get('label') or it['id'] for it in locked.items}
        if item_id not in labels or prereq_id not in labels:
            raise DependencyError('Both remediations must be part of this plan.')
        if item_id == prereq_id:
            raise DependencyError('A remediation cannot wait for itself.')
        items = [dict(it) for it in locked.items]
        for it in items:
            if it['id'] != item_id:
                continue
            current = list(it.get('depends_on') or [])
            if add and prereq_id not in current:
                current.append(prereq_id)
            elif not add and prereq_id in current:
                current.remove(prereq_id)
            else:
                return False
            it['depends_on'] = current
        deps = {it['id']: it.get('depends_on') or [] for it in items}
        if add:
            _order, cyclic = dependency_order(list(labels), deps)
            if cyclic:
                raise DependencyError(f'"{labels[prereq_id]}" already waits for "{labels[item_id]}" '
                                      '(directly or through others): that would be a cycle.')
        locked.items = items
        locked.projection = _reproject(locked)
        locked.updated_by = user
        locked.save(update_fields=['items', 'projection', 'updated_by', 'updated_at'])
        plan.items, plan.projection = locked.items, locked.projection
    verb = 'waits for' if add else 'no longer waits for'
    audit.record(user, 'update', plan, f'Remediation plan "{plan.name}": "{labels[item_id]}" {verb} '
                 f'"{labels[prereq_id]}"', event='threat_plan_dependency', request=request,
                 extra={'item': item_id, 'prerequisite': prereq_id, 'added': add})
    return True


def latest_plan(org):
    from .models import RemediationPlan
    return (RemediationPlan.objects.filter(organization=org, status='active').order_by('-created_at', '-pk')
            .only('pk', 'name', 'created_at', 'current_score', 'projected_score', 'current_band', 'projected_band',
                  'projected_insufficient', 'reduction', 'model_version', 'items', 'organization_id').first())
