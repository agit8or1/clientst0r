"""118.21 What-if remediation planner pages.

The planner lists the remediations a technician can choose (open findings,
missing or partial controls, the recommended set), projects the chosen set by
re-running the pure engine on the stored inputs of the customer's latest score
(one customer, on request: threat_exposure.planner.project) and saves plans,
labelled projected, that can become tickets, projects or quotes through the
118.17 finding actions. The actual score never changes here.

Access: MSP staff, the module, the "Remediation planning" switch and
threat_view_recommendations to plan; threat_manage_findings to save, archive
and convert; costs need threat_view_costs.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from . import access, overview, planner
from .models import RemediationPlan
from .scoring import constants as C


def _gate(request):
    if not (request.user.is_superuser or access.is_msp_staff(request.user)):
        raise Http404('Not available.')
    if not planner.enabled():
        raise Http404('Remediation planning is turned off.')


def _workspace(org, sub=''):
    from .views_overview import workspace_url
    return workspace_url(org, sub)


def _perms(user, org):
    return {'can_save': access.has_perm(user, org, planner.SAVE_PERM),
            'show_costs': access.has_perm(user, org, planner.COST_PERM),
            'can_recalc': access.has_perm(user, org, 'threat_edit_assessments')}


def _band(key):
    return overview.band_info(key or C.BAND_INSUFFICIENT)


def _decorate_projection(p, cands_by_id, show_costs):
    if not p:
        return None
    p = dict(p)
    p['current_band_info'] = _band(p['current']['band'])
    p['projected_band_info'] = _band(p['projected']['band'])
    rows = {r['id']: dict(r) for r in p.get('items') or []}
    for r in rows.values():
        c = cands_by_id.get(r['id']) or {}
        r.update(category_label=c.get('category_label', ''), scope_name=c.get('scope_name', ''),
                 severity=c.get('severity', ''), finding_id=c.get('finding_id'))
        if not show_costs:
            r['one_time_cost'] = r['monthly_cost'] = None
    labels = {i: r.get('label') or i for i, r in rows.items()}
    steps = {st['id']: st for st in p.get('steps') or []}
    for r in rows.values():
        r['depends_on_labels'] = [labels.get(d, d) for d in r.get('depends_on') or []]
        r['missing_labels'] = [(cands_by_id.get(d) or {}).get('label') or d for d in r.get('missing_prerequisites') or []]
        r['step'] = steps.get(r['id'])
    p['ordered'] = [rows[i] for i in p.get('order') or [] if i in rows] + \
        [r for i, r in rows.items() if i not in set(p.get('order') or [])]
    p['has_dependencies'] = any(r.get('depends_on') or r.get('missing_prerequisites') for r in rows.values())
    if not show_costs:
        p['totals'] = dict(p['totals'], one_time_cost=None, monthly_cost=None, annual_cost=None)
    for s in p.get('scenarios') or []:
        s['current_band_info'] = _band(s.get('current_band'))
        s['projected_band_info'] = _band(s.get('projected_band'))
    return p


@access.require_org_perm(planner.VIEW_PERM)
def planner_home(request, org_id):
    """GET: the candidates and saved plans. POST action=project: the
    projection of the ticked items (nothing stored); action=save: store it."""
    _gate(request)
    org = request.threat_org
    perms = _perms(request.user, org)
    result, inputs, model = planner.engine_state(org)
    cands = planner.candidates(org, result) if result is not None else []
    if not perms['show_costs']:
        cands = [dict(c, one_time_cost=None, monthly_cost=None) for c in cands]
    by_id = {c['id']: c for c in cands}
    selected = request.POST.getlist('item') if request.method == 'POST' else []
    if request.method == 'GET' and request.GET.get('preset') == 'recommended':
        selected = planner.recommended_ids(cands)
    projection = None
    action = request.POST.get('action') if request.method == 'POST' else ('project' if selected else '')
    if action in ('project', 'save') and selected:
        if inputs is None:
            messages.warning(request, 'Recalculate the score first: the stored result has no engine inputs yet.')
        elif action == 'save':
            if not perms['can_save']:
                raise PermissionDenied('Saving plans needs the threat_manage_findings permission.')
            plan = planner.save_plan(request.user, org, request.POST.get('name') or '', selected,
                                     (request.POST.get('notes') or '')[:5000], request=request)
            messages.success(request, f'Plan "{plan.name}" saved. Its scores are projected; the actual score is '
                                      'unchanged.')
            return redirect('threat_exposure:plan_detail', org_id=org.pk, pk=plan.pk)
        else:
            raw, _chosen = planner.project(org, selected, result=result, inputs=inputs, model=model, cands=cands)
            projection = _decorate_projection(raw, by_id, perms['show_costs'])
    elif action in ('project', 'save'):
        messages.info(request, 'Choose at least one remediation.')
    plans = list(RemediationPlan.objects.filter(organization=org).order_by('-created_at', '-pk')
                 .only('pk', 'name', 'status', 'created_at', 'current_score', 'projected_score', 'projected_band',
                       'projected_insufficient', 'reduction', 'organization_id')[:20])
    ctx = {'org': org, 'result': result, 'has_inputs': inputs is not None, 'cands': cands,
           'selected': set(selected), 'projection': projection, 'plans': plans,
           'back_url': _workspace(org, 'roadmap'), 'max_items': planner.MAX_ITEMS,
           'adjusted': bool(result and result.final_score is not None and result.engine_score is not None
                            and result.final_score != result.engine_score)}
    ctx.update(perms)
    return render(request, 'threat_exposure/planner/home.html', ctx)


@access.require_org_perm(planner.VIEW_PERM)
def plan_detail(request, org_id, pk):
    _gate(request)
    org = request.threat_org
    plan = access.get_object_or_404(RemediationPlan.objects.filter(organization=org), request.user,
                                    planner.VIEW_PERM, pk=pk)
    perms = _perms(request.user, org)
    by_id = {it['id']: it for it in plan.items}
    projection = _decorate_projection(plan.projection, by_id, perms['show_costs'])
    from . import remediation
    labels = {it['id']: it.get('label') or it['id'] for it in plan.items}
    dependencies = [(i, labels.get(i, i), d, labels.get(d, d)) for i, ds in planner.plan_dependencies(plan).items()
                    for d in ds]
    ctx = {'org': org, 'plan': plan, 'projection': projection, 'back_url': _workspace(org, 'roadmap'),
           'dependencies': dependencies, 'plan_items': list(labels.items()),
           'planner_url': overview._url('threat_exposure:planner', org),
           'can_convert': {k: perms['can_save'] and remediation.can_create(request.user, org, k)
                           for k in ('ticket', 'project', 'quote')},
           'linked_findings': sum(1 for it in plan.items if it.get('finding_id'))}
    ctx.update(perms)
    return render(request, 'threat_exposure/planner/plan.html', ctx)


@require_POST
@access.require_org_perm(planner.SAVE_PERM)
def plan_convert(request, org_id, pk):
    _gate(request)
    org = request.threat_org
    plan = access.get_object_or_404(RemediationPlan.objects.filter(organization=org), request.user,
                                    planner.SAVE_PERM, pk=pk)
    kind = request.POST.get('kind')
    if kind not in ('ticket', 'project', 'quote'):
        raise Http404('Unknown conversion.')
    linked, skipped = planner.convert(plan, kind, request.user, request=request)
    created = sum(1 for r in linked if r['created'])
    if linked:
        messages.success(request, f'{created} {kind}(s) created, {len(linked) - created} already linked.')
    for s in skipped[:5]:
        messages.info(request, f'{s["item"]}: {s["reason"]}')
    return redirect('threat_exposure:plan_detail', org_id=org.pk, pk=plan.pk)


@require_POST
@access.require_org_perm(planner.SAVE_PERM)
def plan_status(request, org_id, pk):
    _gate(request)
    org = request.threat_org
    plan = access.get_object_or_404(RemediationPlan.objects.filter(organization=org), request.user,
                                    planner.SAVE_PERM, pk=pk)
    status = request.POST.get('status')
    if status not in ('active', 'archived'):
        raise Http404('Unknown status.')
    planner.set_status(request.user, plan, status, request=request)
    messages.success(request, f'Plan {"archived" if status == "archived" else "restored"}.')
    return redirect('threat_exposure:plan_detail', org_id=org.pk, pk=plan.pk)


@require_POST
@access.require_org_perm(planner.SAVE_PERM)
def plan_dependency(request, org_id, pk):
    """Record or remove a dependency between two remediations of a saved plan."""
    _gate(request)
    org = request.threat_org
    plan = access.get_object_or_404(RemediationPlan.objects.filter(organization=org), request.user,
                                    planner.SAVE_PERM, pk=pk)
    add = request.POST.get('op') != 'remove'
    try:
        changed = planner.set_dependency(request.user, plan, request.POST.get('item') or '',
                                         request.POST.get('prerequisite') or '', add=add, request=request)
    except planner.DependencyError as exc:
        messages.error(request, str(exc))
    else:
        if changed:
            messages.success(request, 'Dependency recorded; the order and projection follow it.' if add
                             else 'Dependency removed.')
        else:
            messages.info(request, 'Nothing changed.')
    return redirect('threat_exposure:plan_detail', org_id=org.pk, pk=plan.pk)
