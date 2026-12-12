"""118.14 Physical, third-party, human risk and governance page: the
governance factors (what changes applicability, required controls and the
review interval) and the controls of the four categories."""
from __future__ import annotations

from django.shortcuts import render

from . import access, vocab
from .resilience import capture, governance
from .views_resilience import area_context


@access.require_org_perm(capture.VIEW_PERM)
def governance_home(request, org_id):
    org = request.threat_org
    ctx = area_context(request, org, 'governance', governance.suggestions(org))
    factors = governance.governance_factors(org)
    labels = dict(vocab.APPLICABILITY_FACTS)
    ctx.update({'factors': factors, 'fact_rows': [(labels.get(k, k), v) for k, v in sorted(factors.facts.items())]})
    return render(request, 'threat_exposure/governance/home.html', ctx)
