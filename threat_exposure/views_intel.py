"""118.25 Threat intelligence correlation pages.

* /threat-exposure/<customer>/intel/            advisories affecting the customer (Customer 360 section page):
  threat_view_details; recording a status, raising a finding and re-correlating need threat_manage_findings.
* /threat-exposure/intel/affected/               MSP-wide affected customer report (threat_view_details at each
  customer listed; every row limited to the viewer's customers).
* /threat-exposure/intel/advisories/...          the advisory store: list, add, edit, file import, copy from the
  asset vulnerability records (install-wide: threat_manage_integrations for every customer).

Pages read stored rows only; correlation runs in the scheduler
(manage.py threat_exposure_intel) or for one customer on request.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access, audit, intel, vocab
from .forms_intel import AdvisoryForm, ImportForm, MatchStatusForm
from .models import Advisory, AdvisoryMatch, ControlAssessment
from .models.intel import INTEL_STATUS_CHOICES
from .scoring import constants as C

PAGE_SIZE = 50
STATUS_LABELS = dict(INTEL_STATUS_CHOICES)


def _status_filter(request, default='open'):
    st = request.GET.get('status') or default
    if st == 'open':
        return st, Q(status__in=intel.OPEN_STATUSES)
    if st == 'all':
        return st, Q()
    if st in STATUS_LABELS:
        return st, Q(status=st)
    return 'open', Q(status__in=intel.OPEN_STATUSES)


def _protections(rows):
    """{service id: number of safeguards recorded effective on that service} (one query)."""
    ids = {m.external_service_id for m in rows if m.external_service_id}
    if not ids:
        return {}
    states = (C.VERIFIED_EFFECTIVE, C.ENABLED_UNVERIFIED)
    qs = (ControlAssessment.objects.filter(scope_kind='service', external_service_id__in=ids, state__in=states)
          .values('external_service_id').annotate(n=Count('pk')))
    return {r['external_service_id']: r['n'] for r in qs}


def _endpoint_protection(rows):
    """{match pk: ["Product (kind): highest rungs", ...]}: the endpoint protection
    states (118.8) of the asset or RMM device a match was found on, shown as
    existing protections. Read-only, two queries; stale sources are labelled."""
    from integrations.models import RMMSoftware
    from .models import EndpointProtectionState
    keys = {}
    for m in rows:
        if m.asset_id:
            keys[m.pk] = [f'asset:{m.asset_id}']
    sw_ids = {m.rmm_software_id for m in rows if m.rmm_software_id and not m.asset_id}
    if sw_ids:
        dev = dict(RMMSoftware.objects.filter(pk__in=sw_ids).values_list('pk', 'device_id'))
        linked = {}
        from integrations.models import RMMDevice
        for d in RMMDevice.objects.filter(pk__in=set(dev.values())).values('pk', 'linked_asset_id'):
            linked[d['pk']] = d['linked_asset_id']
        for m in rows:
            if m.rmm_software_id in dev and m.pk not in keys:
                d = dev[m.rmm_software_id]
                keys[m.pk] = [f'rmm:{d}'] + ([f'asset:{linked[d]}'] if linked.get(d) else [])
    if not keys:
        return {}
    orgs = {m.organization_id for m in rows}
    by_key = {}
    labels = dict(vocab.PROTECTION_STATES)
    for r in EndpointProtectionState.objects.filter(organization_id__in=orgs,
                                                    endpoint_key__in={k for ks in keys.values() for k in ks}):
        steps = [k for k in vocab.PROTECTION_STATE_KEYS if k in (r.protection_states or [])]
        text = f'{r.product} ({r.get_product_kind_display()}): ' + (
            ', '.join(labels[k] for k in steps[-3:]) if steps else 'no step recorded')
        if r.source_connected is False:
            text += ' (source stale)'
        by_key.setdefault((r.organization_id, r.endpoint_key), []).append(text)
    out = {}
    for m in rows:
        texts = [t for k in keys.get(m.pk, []) for t in by_key.get((m.organization_id, k), [])]
        if texts:
            out[m.pk] = list(dict.fromkeys(texts))
    return out


def _decorate(rows):
    prot = _protections(rows)
    endpoint = _endpoint_protection(rows)
    for m in rows:
        m.tone = intel.STATUS_TONE.get(m.status, 'neutral')
        m.protections = prot.get(m.external_service_id) if m.external_service_id else None
        m.endpoint_protection = endpoint.get(m.pk) or []
    return rows


@access.require_org_perm(intel.VIEW_PERM)
def customer(request, org_id):
    org = request.threat_org
    st, q = _status_filter(request)
    base = AdvisoryMatch.objects.filter(organization=org, is_current=True)
    counts = dict(base.order_by().values_list('status').annotate(n=Count('pk')))
    qs = (base.filter(q).select_related('advisory', 'external_service', 'asset', 'finding__ticket',
                                        'finding__responsible_technician', 'manual_by')
          .order_by('status', '-advisory__exploited', 'advisory__key', 'match_key'))
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    rows = _decorate(list(page.object_list))
    can_manage = access.has_perm(request.user, org, intel.MANAGE_PERM)
    ti_on = access.intel_feature_enabled()  # 119.15: summary, timeline and "why flagged"
    if ti_on:
        from . import ti_views_data
        for m in rows:
            m.why = ti_views_data.match_explanation(m)
    intel_on = intel.enabled()
    inventory_on = access.intel_feature_enabled('intel_impact_enabled')
    return render(request, 'threat_exposure/intel/customer.html', {
        'ti_on': ti_on, 's': ti_views_data.customer_summary(org) if ti_on else None, 'show': ti_on,
        'timeline': ti_views_data.customer_timeline(org) if ti_on else [],
        'by_location': ti_views_data.location_summary(org) if ti_on else [],   # 119.15 drill-down by location
        'org': org, 'area': 'intel', 'page': page, 'rows': rows, 'status': st,
        'statuses': INTEL_STATUS_CHOICES, 'counts': [(k, l, counts.get(k, 0)) for k, l in INTEL_STATUS_CHOICES],
        'intel_on': intel_on, 'can_manage': can_manage,
        'can_store': access.can_manage_install(request.user, intel.STORE_PERM),
        'status_form': MatchStatusForm() if can_manage else None,
        'inventory_on': inventory_on,  # 119.5
        # 119.16 / 119.28: this customer's gaps and intelligence export.
        'gaps_on': inventory_on,
        'can_export_intel': intel_on and access.has_perm(request.user, org, 'threat_export'),
    })


def _match(request, org_id, pk):
    org = request.threat_org
    return get_object_or_404(AdvisoryMatch.objects.select_related('advisory', 'organization'), organization=org,
                             pk=pk)


@access.require_org_perm(intel.MANAGE_PERM)
@require_POST
def match_action(request, org_id, pk, action):
    m = _match(request, org_id, pk)
    try:
        if action == 'status':
            form = MatchStatusForm(request.POST)
            if not form.is_valid():
                raise ValidationError(' '.join(e for errs in form.errors.values() for e in errs))
            intel.set_manual_status(m, request.user, form.cleaned_data['status'], form.cleaned_data['note'])
            messages.success(request, f'{m.advisory.key}: status recorded.')
        elif action == 'clear':
            intel.clear_manual_status(m, request.user)
            messages.success(request, f'{m.advisory.key}: the recorded status was cleared.')
        elif action == 'finding':
            if not intel.enabled():
                raise ValidationError('Threat intelligence is off.')
            f = intel.raise_finding(m, request.user)
            messages.success(request, f'Finding "{f.title}" is linked to this advisory.')
        else:
            raise Http404()
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect('threat_exposure:intel_customer', org_id=m.organization_id)


@access.require_org_perm(intel.MANAGE_PERM)
@require_POST
def correlate(request, org_id):
    org = request.threat_org
    if not intel.enabled():
        messages.error(request, 'Threat intelligence is off in the module settings.')
        return redirect('threat_exposure:intel_customer', org_id=org.pk)
    # 119.10 / 119.12 (audit B6): never correlate inside the request; queue the customer for the
    # ti_correlate task (the 118.25 threat_exposure_intel task also re-correlates every customer).
    from . import ti_reassess
    ti_reassess.request_customer(org, 'correlation requested by a technician', force=True)
    audit.record(request.user, 'update', org, 'Threat intelligence re-correlation queued',
                 event='threat_intel_correlate', organization=org)
    messages.success(request, 'Re-correlation queued: the scheduled correlation task updates this customer '
                              'within minutes (nothing is correlated while this page loads).')
    return redirect('threat_exposure:intel_customer', org_id=org.pk)


@login_required
@access.require_module
def affected(request):
    allowed = access.org_ids(request.user, intel.VIEW_PERM)
    if allowed is not None and not allowed:
        raise Http404('No customers.')
    st, q = _status_filter(request)
    qs = AdvisoryMatch.objects.filter(is_current=True, advisory__is_active=True).filter(q)
    if allowed is not None:
        qs = qs.filter(organization_id__in=allowed)
    adv = (request.GET.get('advisory') or '').strip()
    if adv:
        qs = qs.filter(advisory__key=adv)
    qs = (qs.select_related('organization', 'advisory', 'external_service__responsible_technician', 'asset',
                            'finding__ticket', 'finding__responsible_technician')
          .order_by('-advisory__exploited', '-advisory__published_on', 'advisory__key', 'organization__name',
                    'match_key'))
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    rows = _decorate(list(page.object_list))
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'threat_exposure/intel/affected.html', {
        'page': page, 'rows': rows, 'status': st, 'statuses': INTEL_STATUS_CHOICES, 'advisory': adv,
        'intel_on': intel.enabled(), 'query': params.urlencode(),
        'wf_links': _wf_links(request.user, allowed),  # 119.16-119.28
    })


def _wf_links(user, view_allowed):
    from .views_ti_workflows import workflow_links
    return workflow_links(user, view_allowed)


# --- advisory store ---------------------------------------------------------------------------------------------

store_perm = access.require_install_perm(intel.STORE_PERM)


@store_perm
def advisory_list(request):
    qs = Advisory.objects.select_related('organization').annotate(
        affected=Count('matches', filter=Q(matches__is_current=True, matches__status__in=intel.AFFECTED)))
    text = (request.GET.get('q') or '').strip()
    if text:
        qs = qs.filter(Q(key__icontains=text) | Q(title__icontains=text) | Q(product__icontains=text)
                       | Q(vendor__icontains=text))
    if request.GET.get('exploited') == '1':
        qs = qs.filter(exploited=True)
    if request.GET.get('inactive') != '1':
        qs = qs.filter(is_active=True)
    page = Paginator(qs.order_by('-published_on', 'key'), PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/intel/advisories.html', {
        'page': page, 'rows': page.object_list, 'q': text, 'exploited': request.GET.get('exploited') == '1',
        'inactive': request.GET.get('inactive') == '1', 'intel_on': intel.enabled(), 'import_form': ImportForm(),
    })


@store_perm
def advisory_edit(request, pk=None):
    obj = get_object_or_404(Advisory, pk=pk) if pk else None
    form = AdvisoryForm(request.POST or None, instance=obj)
    if request.method == 'POST' and form.is_valid():
        adv = form.save(commit=False)
        fields = [('references' if f == 'references_text' else f) for f in form.changed_data]
        before = {}
        if obj is not None:
            stored = Advisory.objects.get(pk=obj.pk)
            before = {f: getattr(stored, f) for f in fields}
        if adv.pk is None:
            adv.created_by = request.user
        adv.updated_by = request.user
        adv.save()
        audit.record(request.user, 'update' if obj else 'create', adv,
                     f'Advisory {adv.key} {"updated" if obj else "added"}', event='threat_intel_advisory',
                     organization=adv.organization,
                     changes={f: {'from': str(before.get(f)), 'to': str(getattr(adv, f))} for f in fields})
        messages.success(request, f'Advisory {adv.key} saved. It is matched at the next correlation run.')
        return redirect('threat_exposure:intel_advisories')
    return render(request, 'threat_exposure/intel/advisory_form.html', {'form': form, 'obj': obj})


@store_perm
@require_POST
def advisory_import(request):
    form = ImportForm(request.POST, request.FILES)
    if not form.is_valid():
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
        return redirect('threat_exposure:intel_advisories')
    upload = form.cleaned_data['file']
    try:
        created, updated, errors = intel.import_file(upload.name, upload.read(intel.MAX_IMPORT_BYTES + 1),
                                                     request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('threat_exposure:intel_advisories')
    messages.success(request, f'{created} advisory(ies) added, {updated} updated.')
    for e in errors[:10]:
        messages.warning(request, e)
    if len(errors) > 10:
        messages.warning(request, f'{len(errors) - 10} more row(s) were skipped.')
    return redirect('threat_exposure:intel_advisories')


@store_perm
@require_POST
def advisory_import_vulnerabilities(request):
    created, updated = intel.import_vulnerabilities(request.user)
    audit.record(request.user, 'create', Advisory(key='assets_vulnerability'),
                 f'Advisories copied from asset vulnerability records: {created} new, {updated} updated',
                 event='threat_intel_import', organization=None)
    messages.success(request, f'{created} advisory(ies) added and {updated} updated from the asset vulnerability '
                              'records.')
    return redirect('threat_exposure:intel_advisories')

