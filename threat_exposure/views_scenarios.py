"""118.20 Threat scenarios: the scenario list with the likelihood x impact
heatmap (also drawn in the Customer 360 Threat & Exposure section) and the
scenario detail page.

Everything reads the scenarios stored with the customer's latest ScoreResult
(`breakdown['scenarios']`, evaluated by recalc with the pure scenario model in
threat_exposure.scoring.scenarios); the engine never runs while a page
renders. Likelihood and impact are estimated ratings from the documented
posture, never statistically validated incident probabilities. Higher means
more risk. Reading needs MSP staff and threat_view_details; costs need
threat_view_costs.
"""
from __future__ import annotations

from django.db.models import Q
from django.http import Http404
from django.shortcuts import render

from . import access, overview, vocab
from .scoring import constants as C
from .scoring import scenarios as scenario_model

PERM = 'threat_view_details'
COST_PERM = 'threat_view_costs'


def _require_staff(request):
    if not (request.user.is_superuser or access.is_msp_staff(request.user)):
        raise Http404('Not available.')


def _decorate(org, item):
    s = dict(item)
    s['band_info'] = overview.band_info(s.get('band') or C.BAND_INSUFFICIENT)
    s['likelihood_label'] = scenario_model.LEVEL_LABELS.get(s.get('likelihood_level'), '')
    s['impact_label'] = scenario_model.LEVEL_LABELS.get(s.get('impact_level'), '')
    s['url'] = overview._url('threat_exposure:scenario_detail', org, {'key': s['key']})
    return s


def scenario_context(org, result=None):
    """List and heatmap data from the stored result (no engine run)."""
    if result is None:
        result = overview.latest_result(org)
    stored = ((result.breakdown or {}).get('scenarios') if result is not None else None) or {}
    items = [_decorate(org, s) for s in stored.get('items') or []]
    order = {'critical': 0, 'high': 1, 'elevated': 2, 'moderate': 3, 'low': 4, 'minimal': 5}
    ranked = sorted(items, key=lambda s: (not s['applicable'], s['insufficient'],
                                          -(s['residual'] if s['residual'] is not None else -1),
                                          order.get(s['band'], 9), s['title']))
    for n, s in enumerate(ranked, 1):
        s['n'] = n  # the marker number in the heatmap
    heat = scenario_model.heatmap(items)
    for row in heat['rows']:
        for cell in row['cells']:
            cell['zone_css'] = overview.BAND_CSS.get(cell['zone'], 'unknown')
    return {'result': result, 'stored': bool(stored), 'items': ranked, 'heat': heat,
            'model_version': stored.get('model_version', ''),
            'scored': sum(1 for s in items if s['applicable'] and not s['insufficient']),
            'list_url': overview._url('threat_exposure:scenarios', org)}


@access.require_org_perm(PERM)
def scenario_list(request, org_id):
    _require_staff(request)
    org = request.threat_org
    ctx = {'org': org, 'scen': scenario_context(org), 'back_url': _workspace(org, 'scenarios')}
    return render(request, 'threat_exposure/scenarios/list.html', ctx)


def _workspace(org, sub=''):
    from .views_overview import workspace_url
    return workspace_url(org, sub)


def _scope_groups(org, scopes):
    """Affected systems, applications, locations and business processes of the
    stored scope ids (one customer, a few queries)."""
    from .models import BusinessProcess, ExternalService
    service_ids, asset_ids, location_ids, other = [], [], [], []
    for s in scopes:
        sid = s.get('scope_id') or ''
        kind, _, pk = sid.partition(':')
        if kind == 'service' and pk.isdigit():
            service_ids.append(int(pk))
        elif kind == 'asset' and pk.isdigit():
            asset_ids.append(int(pk))
        elif kind == 'location' and pk.isdigit():
            location_ids.append(int(pk))
        else:
            other.append(s.get('name') or sid)
    services = list(ExternalService.objects.filter(organization=org, pk__in=service_ids)
                    .only('pk', 'name', 'service_id', 'organization_id').order_by('name'))
    app_ids = [s.service_id for s in services if s.service_id]
    names = {s['scope_id']: s['name'] for s in scopes}
    systems = [names.get(f'asset:{pk}', f'asset:{pk}') for pk in asset_ids] + other
    locations = [names.get(f'location:{pk}', f'location:{pk}') for pk in location_ids]
    cond = Q()
    if app_ids:
        cond |= Q(services__in=app_ids)
    if asset_ids:
        cond |= Q(assets__in=asset_ids)
    if location_ids:
        cond |= Q(locations__in=location_ids)
    processes = (list(BusinessProcess.objects.filter(organization=org).filter(cond).distinct()
                      .order_by('name').values_list('name', flat=True)) if cond else [])
    return {'applications': [s.name for s in services], 'systems': systems, 'locations': locations,
            'processes': processes}


@access.require_org_perm(PERM)
def scenario_detail(request, org_id, key):
    _require_staff(request)
    org = request.threat_org
    defn = scenario_model.definition(key)
    if defn is None:
        raise Http404('No such scenario.')
    result = overview.latest_result(org)
    stored = ((result.breakdown or {}).get('scenarios') if result is not None else None) or {}
    item = next((s for s in stored.get('items') or [] if s.get('key') == key), None)
    ctx = {'org': org, 'defn': defn, 'result': result, 'back_url': _workspace(org, 'scenarios'),
           'list_url': overview._url('threat_exposure:scenarios', org)}
    if item is None:
        return render(request, 'threat_exposure/scenarios/detail.html', ctx)
    s = _decorate(org, item)
    cats = {c.get('category'): c for c in (result.breakdown or {}).get('categories') or []}
    rows = []
    for g in s.get('safeguards') or []:
        rows.append(dict(g, status_css=overview.STATUS_CSS.get(g['status'], 'unknown'),
                         url=overview.record_url(org, g['category'], g['control_id'],
                                                 (g.get('weak_scopes') or [None])[0]),
                         category_label=C.CATEGORY_LABELS.get(g['category'], g['category']),
                         pct=round(100 * float(g.get('credit') or 0))))
    by_id = {r['control_id']: r for r in rows}
    from .models import DataClassificationRecord, Finding
    classes = dict(vocab.DATA_CLASSIFICATIONS)
    present = list(DataClassificationRecord.objects.filter(organization=org, classification__in=defn.data_classes)
                   .values_list('classification', 'present'))
    data_rows = [{'label': classes.get(k, k), 'present': p} for k, p in sorted(present)]
    known = {k for k, _p in present}
    data_rows += [{'label': classes.get(k, k), 'present': None} for k in defn.data_classes if k not in known]
    gap_refs = [f'control:{cid}@' for cid in list(s.get('missing') or []) + list(s.get('unknown') or [])]
    cond = Q(dedup_key__in=s.get('findings') or [])
    for ref in gap_refs:
        cond |= Q(source_ref__startswith=ref)
    findings = list(Finding.objects.filter(organization=org).filter(cond).exclude(status__in=('remediated', 'false_positive'))
                    .select_related('ticket', 'project', 'quote').order_by('pk')[:50])
    show_costs = access.has_perm(request.user, org, COST_PERM)
    cost = None
    if show_costs:
        values = [f.estimated_one_time_cost for f in findings if f.estimated_one_time_cost is not None]
        cost = {'one_time': sum(values) if values else None,
                'monthly': sum(f.estimated_monthly_cost for f in findings if f.estimated_monthly_cost is not None)
                if any(f.estimated_monthly_cost is not None for f in findings) else None,
                'without': sum(1 for f in findings if f.estimated_one_time_cost is None)}
    ctx.update({
        's': s, 'safeguards': rows,
        'existing': [by_id[k] for k in s.get('existing') or [] if k in by_id],
        'missing': [by_id[k] for k in s.get('missing') or [] if k in by_id],
        'unknown': [by_id[k] for k in s.get('unknown') or [] if k in by_id],
        'groups': _scope_groups(org, s.get('affected_scopes') or []), 'data_rows': data_rows,
        'findings': findings, 'show_costs': show_costs, 'cost': cost,
        'tickets': [f.ticket for f in findings if f.ticket_id], 'projects': [f.project for f in findings if f.project_id],
        'overrides': [o for o in (result.breakdown or {}).get('overrides') or [] if o.get('key') in (s.get('overrides') or [])],
        'categories': [{'label': cats[c].get('label'), 'url': overview.category_url(org, c)}
                       for c in defn.primary_categories if c in cats],
        'planner_url': overview._url('threat_exposure:planner', org) if access.feature_enabled('remediation_planning_enabled')
        else '',
    })
    return render(request, 'threat_exposure/scenarios/detail.html', ctx)
