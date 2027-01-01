"""Pages for texts written with AI (158, OPTIONAL AI). 404 while it is off."""
from __future__ import annotations

import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from core.safe_redirect import safe_redirect

from . import access, assist, audit, switches
from .models import AIText, CryptoSecuritySettings, Finding, MigrationPlan

VIEW, COSTS = 'crypto_view_findings', 'crypto_view_costs'


def _require_on(org):
    if not (switches.feature_enabled('ai_enabled') and switches.scope_enabled(org.pk)):
        raise Http404('AI assistance is turned off.')


def _costs(request):
    return switches.feature_enabled('costs_enabled') and access.has_perm(request.user, request.crypto_org, COSTS)


def _mine(request):
    """Texts this person may read: those with prices need the permission for costs."""
    rows = AIText.objects.filter(organization=request.crypto_org).select_related('finding', 'plan', 'created_by', 'decided_by')
    return rows if _costs(request) else rows.filter(with_costs=False)


@access.require_org_perm(VIEW)
def ai_list(request, org_id):
    _require_on(request.crypto_org)
    return render(request, 'crypto_security/ai_list.html', {
        'org': request.crypto_org, 'conf': CryptoSecuritySettings.get(), 'can_write': assist.available(request.user, request.crypto_org),
        'kinds': [(key, assist.LABELS[key]) for key in assist.FOR_CUSTOMER],
        'page': Paginator(_mine(request).exclude(status=AIText.DISCARDED), 50).get_page(request.GET.get('page'))})


def _subject(request, kind):
    """(finding, plan) named in the address, only of this customer."""
    finding, plan = request.GET.get('finding', ''), request.GET.get('plan', '')
    if kind in assist.FOR_FINDING:
        return get_object_or_404(Finding, organization=request.crypto_org, number=finding if finding.isdigit() else 0), None
    if kind in assist.FOR_PLAN:
        return None, get_object_or_404(MigrationPlan, organization=request.crypto_org, pk=plan if plan.isdigit() else 0)
    if kind not in assist.FOR_CUSTOMER:
        raise Http404('No such text.')
    return None, None


@access.require_org_perm(assist.GENERATE_PERM)
def ai_new(request, org_id):
    """Shows what would be sent; sends it only after "Write"."""
    org, kind = request.crypto_org, request.GET.get('kind', '')
    _require_on(org)
    if switches.suspended():
        messages.error(request, assist.STOPPED)
        return redirect('crypto_security:ai_list', org_id=org_id)
    if not assist.available(request.user, org):
        raise PermissionDenied('This needs the permission to view findings.')
    finding, plan = _subject(request, kind)
    if request.method == 'POST':
        try:
            row = assist.write(request.user, org, kind, finding, plan, _costs(request))
        except assist.Refused as exc:
            audit.record(request, 'create', finding or plan or org, 'A text with AI was refused', event='crypto_ai_refused', organization=org,
                         changes={'kind': kind, 'reason': str(exc)[:300]})
            messages.error(request, str(exc))
            return safe_redirect(request, request.get_full_path(), 'crypto_security:overview')
        audit.record(request, 'create', row, 'A text was written with AI', event='crypto_ai_written',
                     changes={'kind': kind, 'model': row.model_label})
        return redirect('crypto_security:ai_text', org_id=org_id, pk=row.pk)
    try:
        data = assist.facts(org, kind, finding, plan, _costs(request))
    except assist.Refused as exc:
        messages.error(request, str(exc))
        return redirect('crypto_security:ai_list', org_id=org_id)
    return render(request, 'crypto_security/ai_new.html', {
        'org': org, 'label': assist.LABELS[kind], 'finding': finding, 'plan': plan,
        'data': json.dumps(data, ensure_ascii=False, indent=2)})


ACTIONS = {'save': (assist.GENERATE_PERM, None), 'approve': (assist.APPROVE_PERM, AIText.APPROVED),
           'discard': (assist.GENERATE_PERM, AIText.DISCARDED)}


@access.require_org_perm(VIEW)
def ai_text(request, org_id, pk):
    _require_on(request.crypto_org)
    row = get_object_or_404(_mine(request), pk=pk)
    may = {name: access.has_perm(request.user, request.crypto_org, perm) for name, (perm, _status) in ACTIONS.items()}
    if request.method == 'POST':
        action = request.POST.get('action', '')
        if not may.get(action):
            raise PermissionDenied('You may not do this.')
        try:
            row = assist.change(row, request.user, request.POST.get('text'), ACTIONS[action][1])
            audit.record(request, 'update', row, f'Text written with AI: {row.get_status_display().lower()}', event=f'crypto_ai_{action}')
        except assist.Refused as exc:
            messages.error(request, str(exc))
        return redirect('crypto_security:ai_text', org_id=org_id, pk=pk)
    return render(request, 'crypto_security/ai_text.html', {
        'org': request.crypto_org, 'row': row, 'may': may, 'data': json.dumps(row.facts, ensure_ascii=False, indent=2)})
