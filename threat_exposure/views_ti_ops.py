"""Intelligence health (119.29) and OPTIONAL AI threat intelligence assists
(119.27).

    /threat-exposure/intel/health/                          intelligence health (stored rows only)
    /threat-exposure/<org>/intel/threats/<pk>/ai/            AI drafts for one threat at one customer
    /threat-exposure/<org>/intel/threats/<pk>/ai/<kind>/     POST: generate one draft
    /threat-exposure/<org>/intel/ai/                         customer-wide AI drafts (executive summary,
                                                             weekly briefing)
    /threat-exposure/<org>/intel/ai/<kind>/                  POST: generate one customer-wide draft

Health: the module, "Threat intelligence" (404 while off) and
threat_view_intel at one customer or more (403); customer rows limited to
the viewer's customers with threat_view_details.

AI: 404 unless an intelligence AI switch is effective (psa_ai_enabled, the
module, "Threat intelligence", "AI assistance" and "AI processing" or "AI on
public advisory text"); the page needs threat_view_details at the customer,
generating needs threat_ai_generate (and threat_view_details for the
customer drafts). Every model call is an explicit POST; drafts are never
sent and never change a match, finding, ticket or score.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access, ti_health
from .ai import core, intel_assists
from .models import AIDraft, AdvisoryMatch, Threat

VIEW = 'threat_view_details'
view_gate = access.require_intel_perm(access.INTEL_VIEW_PERM)


@view_gate
def health(request):
    org_ids = access.org_ids(request.user, access.INTEL_IMPACT_PERM)
    ctx = ti_health.summary(request.user, org_ids)
    ctx.update({'active': 'health', 'impact_visible': org_ids is None or bool(org_ids),
                'watch_on': access.intel_feature_enabled('intel_watchlists_enabled'),
                'can_sources': access.can_manage_install(request.user, access.INTEL_MANAGE_SOURCES_PERM)})
    return render(request, 'threat_exposure/ti_ops/health.html', ctx)


def _require_ai():
    if not (access.intel_feature_enabled() and intel_assists.any_on()):
        raise Http404('AI for threat intelligence is turned off.')


def _threat(pk):
    return get_object_or_404(Threat, pk=pk)


@access.require_org_perm(VIEW)
def ai_assists(request, org_id, pk):
    _require_ai()
    org, threat = request.threat_org, _threat(pk)
    user = request.user
    kinds = [{'key': k, 'label': dict(AIDraft.KINDS)[k], 'customer': k in intel_assists.CUSTOMER_KINDS,
              'on': intel_assists.switch_on(k), 'allowed': intel_assists.available(user, org, k)}
             for k in intel_assists.KINDS]
    return render(request, 'threat_exposure/ti_ops/ai.html', {
        'org': org, 't': threat, 'kinds': kinds,
        'matches': AdvisoryMatch.objects.filter(organization=org, threat=threat, is_current=True).count(),
        'drafts': list(AIDraft.objects.filter(organization=org, threat=threat, kind__in=intel_assists.KINDS)
                       .exclude(status='discarded').select_related('created_by')[:20]),
    })


@require_POST
@access.require_org_perm(core.GENERATE_PERM)
def ai_generate(request, org_id, pk, kind):
    _require_ai()
    org, threat = request.threat_org, _threat(pk)
    if kind not in intel_assists.KINDS:
        raise Http404('Unknown assist.')
    try:
        draft = intel_assists.run(request.user, org, threat, kind, request=request)
        if draft.status == 'ok':
            return redirect('threat_exposure:ai_draft', org_id=org.pk, pk=draft.pk)
        messages.error(request, 'The AI answer was rejected and not shown.')
    except core.Refused as exc:
        messages.error(request, str(exc))
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    return redirect('threat_exposure:ti_ai', org_id=org.pk, pk=threat.pk)


@access.require_org_perm(VIEW)
def org_ai(request, org_id):
    """Customer-wide intelligence drafts (OPTIONAL AI): executive summary and
    weekly briefing over this customer's matches only."""
    _require_ai()
    org, user = request.threat_org, request.user
    kinds = [{'key': k, 'label': dict(AIDraft.KINDS)[k], 'customer': True, 'on': intel_assists.switch_on(k),
              'allowed': intel_assists.available(user, org, k)} for k in intel_assists.ORG_KINDS]
    return render(request, 'threat_exposure/ti_ops/org_ai.html', {
        'org': org, 'kinds': kinds,
        'matches': AdvisoryMatch.objects.filter(organization=org, is_current=True).count(),
        'drafts': list(AIDraft.objects.filter(organization=org, kind__in=intel_assists.ORG_KINDS)
                       .exclude(status='discarded').select_related('created_by')[:20]),
    })


@require_POST
@access.require_org_perm(core.GENERATE_PERM)
def org_ai_generate(request, org_id, kind):
    _require_ai()
    org = request.threat_org
    if kind not in intel_assists.ORG_KINDS:
        raise Http404('Unknown assist.')
    try:
        draft = intel_assists.run(request.user, org, None, kind, request=request)
        if draft.status == 'ok':
            return redirect('threat_exposure:ai_draft', org_id=org.pk, pk=draft.pk)
        messages.error(request, 'The AI answer was rejected and not shown.')
    except (core.Refused, PermissionDenied) as exc:
        messages.error(request, str(exc))
    return redirect('threat_exposure:ti_org_ai', org_id=org.pk)
