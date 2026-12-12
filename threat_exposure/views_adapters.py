"""118.24 Integration adapters: the per-customer status page (sources, last
successful sync, freshness, counts; the Customer 360 "Integration data and
conflicts" section), the conflicts list and conflict page, a control row's
evidence page, and the install-wide adapter registry.

Reading needs threat_view_details; "Refresh from integrations"
threat_edit_assessments (and the "Integration adapters" switch); resolving a
conflict threat_verify_controls; the registry threat_manage_scoring for every
customer. Pages read stored rows only (adapter runs, observations,
conflicts): no source is evaluated while a page renders.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from . import access, vocab
from .adapters import SECTION_18, STATE_LABELS, available
from .adapters import conflicts as conflict_service
from .adapters import runner
from .models import AdapterRun, ControlAssessment, Observation, ObservationConflict

VIEW_PERM = 'threat_view_details'
EDIT_PERM = runner.EDIT_PERM
VERIFY_PERM = conflict_service.VERIFY_PERM
SCORING_PERM = 'threat_manage_scoring'
PAGE_SIZE = 50
STATUS_FILTERS = (('open', 'Needs review'), ('resolved', 'Resolved'), ('cleared', 'Cleared'), ('all', 'All'))


def _sources(run):
    out = []
    for line in (run.sources if run is not None else None) or []:
        at = parse_datetime(line['at']) if line.get('at') else None
        out.append(dict(line, at=at))
    return out


def adapter_rows(org, now):
    """One row per registered adapter with its stored run and live observation counts."""
    runs = {r.adapter_key: r for r in AdapterRun.objects.filter(organization=org)}
    stale_q = Q(fresh_until__lte=now) | Q(raw_payload__source_connected=False)
    agg = {r['adapter_key']: r for r in (
        Observation.objects.filter(organization=org, superseded_by__isnull=True).exclude(adapter_key='')
        .values('adapter_key').annotate(live=Count('pk'), stale=Count('pk', filter=stale_q),
                                        last_sync=Max('last_sync_at'), last_observed=Max('observed_at')))}
    rows = []
    for a in available():
        run = runs.get(a.key)
        stats = agg.get(a.key, {})
        sources = _sources(run)
        rows.append({'adapter': a, 'run': run, 'sources': sources, 'live': stats.get('live', 0),
                     'stale': stats.get('stale', 0), 'last_sync': stats.get('last_sync'),
                     'last_observed': stats.get('last_observed'),
                     'disconnected': [s for s in sources if s.get('stale') or not s.get('connected')]})
    return rows


@access.require_org_perm(VIEW_PERM)
def status(request, org_id):
    org = request.threat_org
    now = timezone.now()
    open_qs = conflict_service.open_conflicts(org)
    return render(request, 'threat_exposure/adapters/status.html', {
        'org': org, 'area': 'integrations', 'rows': adapter_rows(org, now), 'now': now,
        'open_count': open_qs.count(),
        'open_conflicts': list(open_qs.select_related('control', 'control_assessment')[:10]),
        'switch_on': access.feature_enabled(runner.SWITCH),
        'can_refresh': access.feature_enabled(runner.SWITCH) and access.has_perm(request.user, org, EDIT_PERM),
    })


@require_POST
@access.require_org_perm(EDIT_PERM)
def refresh(request, org_id):
    org = request.threat_org
    if not access.feature_enabled(runner.SWITCH):
        messages.error(request, 'Integration adapters are off in the module settings.')
        return redirect('threat_exposure:adapters_status', org.pk)
    result = runner.run_customer(org, user=request.user, request=request)
    found = result.pop('conflicts')
    written = sum(v['updated'] for v in result.values())
    observed = sum(v['observations'] for v in result.values())
    failed = [k for k, v in result.items() if v.get('error')]
    messages.success(request, f'Read stored integration data: {written} control answer(s) filled, {observed} new '
                              f'observation(s), {found["opened"]} new conflict(s), {found["cleared"]} cleared.')
    if failed:
        messages.warning(request, 'These adapters failed and kept their previous data: ' + ', '.join(failed))
    return redirect('threat_exposure:adapters_status', org.pk)


@access.require_org_perm(VIEW_PERM)
def conflict_list(request, org_id):
    org = request.threat_org
    status_filter = request.GET.get('status') if request.GET.get('status') in dict(STATUS_FILTERS) else 'open'
    qs = ObservationConflict.objects.filter(organization=org)
    counts = dict(qs.values_list('status').annotate(n=Count('pk')))
    if status_filter != 'all':
        qs = qs.filter(status=status_filter)
    qs = qs.select_related('control', 'control_assessment', 'resolved_by').order_by('-detected_at', '-pk')
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/adapters/conflicts.html', {
        'org': org, 'area': 'conflicts', 'page': page, 'rows': page.object_list, 'status_filter': status_filter,
        'filters': [(k, label, sum(counts.values()) if k == 'all' else counts.get(k, 0))
                    for k, label in STATUS_FILTERS],
    })


@access.require_org_perm(VIEW_PERM)
def conflict_detail(request, org_id, pk):
    org = request.threat_org
    conflict = get_object_or_404(ObservationConflict.objects.select_related(
        'control', 'control_assessment', 'observation', 'other_observation', 'resolved_by'), organization=org, pk=pk)
    can_resolve = conflict.is_open and access.has_perm(request.user, org, VERIFY_PERM)
    error = ''
    if request.method == 'POST':
        if not access.has_perm(request.user, org, VERIFY_PERM):
            raise PermissionDenied('Resolving a conflict needs the "Verify controls" permission.')
        try:
            conflict_service.resolve(request.user, conflict, request.POST.get('action', ''),
                                     request.POST.get('note', ''), which=request.POST.get('which', 'observation'),
                                     request=request)
        except ValidationError as exc:
            error = '; '.join(exc.messages)
        else:
            messages.success(request, f'Conflict resolved: {conflict.get_resolution_display()}.')
            return redirect('threat_exposure:adapters_conflict', org.pk, conflict.pk)
    return render(request, 'threat_exposure/adapters/conflict.html', {
        'org': org, 'area': 'conflicts', 'c': conflict, 'row': conflict.control_assessment,
        'can_resolve': can_resolve, 'error': error, 'states': vocab.CONTROL_STATE_LABELS,
    })


@access.require_org_perm(VIEW_PERM)
def control_evidence(request, org_id, pk):
    org = request.threat_org
    row = get_object_or_404(ControlAssessment.objects.select_related('control'), organization=org, pk=pk)
    obs = (Observation.objects.filter(organization=org, control_assessment=row)
           .order_by('-observed_at', '-pk'))
    page = Paginator(obs, PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/adapters/control.html', {
        'org': org, 'area': 'integrations', 'row': row, 'page': page, 'observations': page.object_list,
        'conflicts': list(row.conflicts.order_by('-detected_at', '-pk')[:20]), 'now': timezone.now(),
        'states': vocab.CONTROL_STATE_LABELS,
    })


@access.require_install_perm(SCORING_PERM)
def registry(request):
    adapters = available()
    by_key = {a.key: a for a in adapters}
    matrix = [{'name': name, 'state': state, 'state_label': STATE_LABELS[state], 'note': note,
               'adapters': [by_key[k] for k in keys if k in by_key]} for name, keys, state, note in SECTION_18]
    return render(request, 'threat_exposure/adapters/registry.html', {
        'adapters': adapters, 'matrix': matrix, 'switch_on': access.feature_enabled(runner.SWITCH),
    })
