"""116.25 reconciliation queue and provenance; 116.14 "Fill from integrations";
116.30 Customer intelligence page.

Access: Customer 360 rules (MSP staff, customer in reach: 404 otherwise),
``assets_view`` at the customer to read (the infrastructure rule). Deciding a
queued value needs the record's own edit permission (``assets_edit``; 403).
Filling from integrations needs ``assets_edit``. Every change is audited.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from . import infra_sync, intelligence, provenance, sites
from .models import FieldProvenance as FP
from .models import IntelligenceRun, IntelligenceSetting
from core.client_ip import get_client_ip

LIST_LIMIT = 300


def _queue_url(org, status=None):
    url = reverse('customer360:reconciliation', args=[org.pk])
    return f'{url}?status={status}' if status else url


@login_required
@require_GET
def reconciliation(request, org_id):
    org = sites.org_or_404(request, org_id)
    status = (request.GET.get('status') or FP.STATUS_CONFLICT).strip()
    qs = FP.objects.filter(organization=org).exclude(field_name='__record__').select_related('decided_by')
    if status in dict(FP.STATUS_CHOICES):
        qs = qs.filter(status=status)
    else:
        status = 'all'
    key = (request.GET.get('target') or '').strip()
    raw_id = (request.GET.get('target_id') or '').strip()
    if key and raw_id.isdigit() and len(raw_id) <= 18:
        qs = qs.filter(target_key=key, target_id=int(raw_id))
    rows = list(qs.order_by('-last_seen_at', 'pk')[:LIST_LIMIT])
    for row in rows:
        row.obj = provenance.target_of(row)
        row.url = provenance.target_url(row, row.obj)
    linked = list(FP.objects.filter(organization=org, field_name='__record__').order_by('-last_seen_at')[:100])
    for row in linked:
        row.obj = provenance.target_of(row)
        row.url = provenance.target_url(row, row.obj)
    return render(request, 'customer360/reconciliation.html', {
        'organization': org, 'rows': rows, 'status_filter': status, 'statuses': FP.STATUS_CHOICES,
        'conflicts': FP.objects.filter(organization=org, status=FP.STATUS_CONFLICT).count(),
        'linked': linked, 'can_edit': sites.can_edit(request, org), 'truncated': len(rows) >= LIST_LIMIT,
    })


@login_required
@require_POST
def reconciliation_decide(request, org_id, pk):
    org = sites.org_or_404(request, org_id)
    row = get_object_or_404(FP, pk=pk, organization=org)
    from . import access
    access.require_edit(request, org, provenance.edit_perm(row))
    decision = request.POST.get('decision') or ''
    try:
        provenance.decide(request, row, decision, request.POST.get('note') or '')
    except (ValueError, ValidationError) as exc:
        text = '; '.join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
        messages.error(request, f'Not changed: {text}')
    else:
        messages.success(request, {'accept': 'Value accepted and written to the record.',
                                   'reject': 'Documented value kept.',
                                   'override': 'Documented value kept; this source will not propose changes.',
                                   'resume': 'Proposals from this source resumed.'}[decision])
    # The status filter to return to: one of our own values, never the posted text.
    back = request.POST.get('status') or ''
    known = [s for s in [*dict(FP.STATUS_CHOICES), 'all'] if s == back]
    return redirect(_queue_url(org, known[0] if known else None))


@login_required
@require_POST
def fill_from_integrations(request, org_id):
    org = sites.org_or_404(request, org_id)
    sites.require_edit(request, org)
    stats = infra_sync.fill_customer(org)
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=org, object_type='c360_infrastructure',
                 object_id=org.pk, object_repr=org.name[:255],
                 description='Infrastructure filled from integrations', extra_data=stats,
                 ip_address=get_client_ip(request) or None, path=request.path[:500])
    messages.success(request, (
        f'From integrations: {stats["placed"]} asset placement(s), {stats["directories"]} new directory '
        f'environment(s), {stats["dhcp_scopes"]} new DHCP scope(s), {stats["vpns"]} new VPN connection(s). '
        f'{stats["conflicts"]} value(s) await review.'))
    return redirect('customer360:infrastructure', org_id=org.pk)


# -- 116.30 Customer intelligence -----------------------------------------------------------

def _intel_org(request, org_id):
    org = sites.org_or_404(request, org_id)
    return org


@login_required
def intelligence_page(request, org_id):
    org = _intel_org(request, org_id)
    kind = request.GET.get('kind') or 'summary'
    if kind not in intelligence.KINDS or kind == 'question':
        kind = 'summary'
    location = None
    loc_raw = request.GET.get('location') or ''
    locations = list(sites.customer_locations(org))
    if loc_raw.isdigit():
        location = next((loc for loc in locations if loc.pk == int(loc_raw)), None)
    if kind == 'onsite' and location is None and locations:
        location = locations[0]
    data = intelligence.facts(request, org, kind, location)
    runs = list(IntelligenceRun.objects.filter(organization=org).select_related('created_by', 'location')[:20])
    return render(request, 'customer360/intelligence.html', {
        'organization': org, 'kind': kind, 'kinds': [k for k in IntelligenceRun.KIND_CHOICES if k[0] != 'question'],
        'all_kinds': IntelligenceRun.KIND_CHOICES,
        'location': location, 'locations': locations, 'facts': data,
        'facts_json': __import__('json').dumps(data, indent=1, default=str, ensure_ascii=False),
        'ai_available': intelligence.ai_available(request, org),
        'ai_master': _ai_master(), 'feature_on': intelligence.feature_switch_on(),
        'may_toggle': intelligence.may_toggle(request.user), 'runs': runs,
    })


def _ai_master():
    from core.ai_gate import ai_features_enabled
    return ai_features_enabled()


@login_required
@require_POST
def intelligence_run(request, org_id):
    org = _intel_org(request, org_id)
    kind = request.POST.get('kind') or ''
    location = None
    loc_raw = request.POST.get('location') or ''
    if loc_raw.isdigit():
        try:
            location = sites.location_or_404(org, int(loc_raw))
        except Http404:
            location = None
    try:
        item = intelligence.run(request, org, kind, location, request.POST.get('question') or '')
    except intelligence.Refused as exc:
        messages.error(request, str(exc))
    else:
        if item.status == IntelligenceRun.STATUS_OK:
            messages.success(request, 'Suggestion ready for review below.')
        else:
            messages.warning(request, 'The answer was blocked by the output filter and is not shown.')
    url = reverse('customer360:intelligence', args=[org.pk])
    shown = next((k for k in intelligence.KINDS if k == kind and k != 'question'), 'summary')
    return redirect(f'{url}?kind={shown}'
                    + (f'&location={location.pk}' if location else ''))


@login_required
@require_POST
def intelligence_review(request, org_id, pk):
    org = _intel_org(request, org_id)
    item = get_object_or_404(IntelligenceRun, pk=pk, organization=org)
    decision = request.POST.get('decision')
    if decision not in (IntelligenceRun.REVIEW_USEFUL, IntelligenceRun.REVIEW_DISMISSED):
        raise Http404
    from django.utils import timezone
    item.review_status = decision
    item.reviewed_by = request.user
    item.reviewed_at = timezone.now()
    item.save(update_fields=['review_status', 'reviewed_by', 'reviewed_at'])
    intelligence._audit(request, org, item, f'Customer intelligence suggestion {item.get_review_status_display().lower()}')
    return redirect('customer360:intelligence', org_id=org.pk)


@login_required
@require_POST
def intelligence_toggle(request, org_id):
    org = _intel_org(request, org_id)
    if not intelligence.may_toggle(request.user):
        raise PermissionDenied('Only an administrator may switch Customer intelligence.')
    setting = IntelligenceSetting.get()
    setting.enabled = request.POST.get('enabled') == 'on'
    setting.updated_by = request.user
    setting.save()
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=None, object_type='c360_intelligence_setting',
                 object_id=1, object_repr='Customer intelligence',
                 description=f'Customer intelligence (OPTIONAL AI) switched {"on" if setting.enabled else "off"}',
                 ip_address=get_client_ip(request) or None, path=request.path[:500])
    messages.success(request, f'Customer intelligence switched {"on" if setting.enabled else "off"}.')
    return redirect('customer360:intelligence', org_id=org.pk)
