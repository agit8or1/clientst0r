"""OPTIONAL AI pages (118.26): /threat-exposure/<customer>/ai/.

Shown only while ``psa_ai_enabled`` and the module's AI assistance switch
are on (404 otherwise; nothing about AI shows with AI off). Generating needs
``threat_ai_generate``; confirming values needs ``threat_confirm_ai``;
deciding on score adjustments needs ``threat_approve_ai_adjustments``. Every
model call is an explicit POST.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access, adjustments, recalc
from .ai import adjust, assists, core, drafting
from .models import AIDraft, ScoreAdjustment, ScoreResult

VIEW = 'threat_view_details'


def _require_ai():
    if not core.assistance_on():
        raise Http404('AI assistance is turned off.')


@access.require_org_perm(VIEW)
def ai_home(request, org_id):
    _require_ai()
    org = request.threat_org
    mode, max_points = adjustments.effective_ai_adjustment(org)
    result = ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk').first()
    u = request.user
    return render(request, 'threat_exposure/ai/home.html', {
        'org': org, 'can_generate': core.available(u, org), 'can_draft': core.available(u, org, drafting=True),
        'can_approve': access.has_perm(u, org, adjustments.APPROVE_PERM),
        'drafts': (AIDraft.objects.filter(organization=org).exclude(status='discarded')
                   .select_related('created_by')[:30]),
        'assist_kinds': [(k, dict(AIDraft.KINDS)[k]) for k in assists.KINDS],
        'adjustments': ScoreAdjustment.objects.filter(organization=org).select_related('decided_by')[:15],
        'mode': mode, 'max_points': max_points, 'result': result,
        'due': adjust.needs_adjustment(org) is not None,
    })


@require_POST
@access.require_org_perm(core.GENERATE_PERM)
def ai_generate(request, org_id):
    _require_ai()
    org = request.threat_org
    try:
        draft = drafting.generate(request.user, org, request=request)
        (messages.success if draft.status == 'ok' else messages.error)(
            request, draft.text or 'The AI answer was rejected; nothing was stored.')
    except core.Refused as exc:
        messages.error(request, str(exc))
    return redirect('threat_exposure:ai', org_id=org.pk)


@require_POST
@access.require_org_perm(core.GENERATE_PERM)
def ai_assist(request, org_id, kind):
    _require_ai()
    org = request.threat_org
    if kind not in assists.KINDS:
        raise Http404('Unknown assist.')
    try:
        draft = assists.run(request.user, org, kind, request=request)
        if draft.status == 'ok':
            return redirect('threat_exposure:ai_draft', org_id=org.pk, pk=draft.pk)
        messages.error(request, 'The AI answer was rejected and not shown.')
    except core.Refused as exc:
        messages.error(request, str(exc))
    return redirect('threat_exposure:ai', org_id=org.pk)


@access.require_org_perm(VIEW)
def ai_draft(request, org_id, pk):
    _require_ai()
    org = request.threat_org
    draft = get_object_or_404(AIDraft, organization=org, pk=pk)
    if request.method == 'POST':
        try:
            assists.discard(request.user, draft, request=request)
            messages.success(request, 'Draft discarded.')
        except PermissionDenied as exc:
            messages.error(request, str(exc))
        return redirect('threat_exposure:ai', org_id=org.pk)
    return render(request, 'threat_exposure/ai/draft.html', {'org': org, 'draft': draft})


@require_POST
@access.require_org_perm(core.GENERATE_PERM)
def ai_adjust_request(request, org_id):
    _require_ai()
    org = request.threat_org
    try:
        adj = adjust.propose(org, request.user, request=request)
        if adj is None:
            messages.info(request, 'No adjustment proposed (the setting is off, the score has insufficient data, an '
                                   'adjustment exists for these answers, or the AI answer was rejected).')
        else:
            messages.success(request, f'AI proposed {adj.points:+g} points ({adj.get_status_display()}).')
    except core.Refused as exc:
        messages.error(request, str(exc))
    return redirect('threat_exposure:ai', org_id=org.pk)


@require_POST
@access.require_org_perm(adjustments.APPROVE_PERM)
def ai_adjust_decide(request, org_id, pk):
    _require_ai()
    org = request.threat_org
    adj = get_object_or_404(ScoreAdjustment, organization=org, pk=pk)
    try:
        adjustments.decide(request.user, adj, request.POST.get('action', ''), request=request,
                           note=request.POST.get('note', ''))
        recalc.recalculate(org, force=True, user=request.user)
        messages.success(request, 'Decision recorded and the score recalculated.')
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', None) or [str(exc)]))
    return redirect('threat_exposure:ai', org_id=org.pk)
