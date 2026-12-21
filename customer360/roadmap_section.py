"""116.20 Lifecycle & Roadmap section on the customer page.

Visible to staff who may read the customer (customer360.access) when they may
add a roadmap item (``assets_edit``) or the customer has roadmap items or
assets carrying lifecycle data — a permission check and at most one query.
The lifecycle findings need ``assets_view`` (they name assets).
"""
from __future__ import annotations

from django.db.models import Exists, OuterRef, Q

from . import access, finance, it_budget, lifecycle

SECTION_ROWS = 8


def _assets_visible(request, org):
    if request.user.is_superuser:
        return True
    from accounts.permission_utils import has_perm_for_org
    return bool(has_perm_for_org(request.user, org, 'assets_view'))


def section_visible(request, org):
    if not access.can_view(request, org):
        return False
    if access.can_edit(request, org):
        return True
    from assets.models import Asset
    from core.models import Organization
    from .models import TechnologyRoadmapItem
    me = OuterRef('pk')
    lifecycle_data = (Q(warranty_expiry__isnull=False) | Q(vendor_end_of_life__isnull=False)
                      | Q(vendor_end_of_support__isnull=False))
    return Organization.objects.filter(pk=org.pk).filter(
        Exists(TechnologyRoadmapItem.objects.filter(organization=me, archived=False))
        | Exists(Asset.objects.filter(lifecycle_data, organization=me))
    ).exists()


def section_context(request, org):
    if not access.can_view(request, org):
        return {}
    from .models import TechnologyRoadmapItem
    findings, truncated, summary = [], False, []
    show_findings = _assets_visible(request, org)
    if show_findings:
        findings, truncated = lifecycle.findings_for(org)
        summary = lifecycle.summary(findings)
    items = list(TechnologyRoadmapItem.objects.filter(organization=org, archived=False,
                                                      status__in=TechnologyRoadmapItem.OPEN_STATUSES)
                 .order_by('target_year', 'target_quarter', 'title')[:SECTION_ROWS + 1])
    for i in items:
        i.cost_display = finance.money(i.estimated_cost, i.currency) if i.estimated_cost is not None else ''
    on_roadmap = set(TechnologyRoadmapItem.objects.filter(organization=org, archived=False)
                     .exclude(source_finding='').values_list('source_finding', 'source_asset_id'))
    for f in findings:
        f.on_roadmap = (f.kind, f.asset.pk) in on_roadmap
    return {
        'organization': org,
        'show_findings': show_findings,
        'lifecycle_findings': findings[:SECTION_ROWS],
        'lifecycle_count': len(findings),
        'lifecycle_truncated': truncated,
        'lifecycle_summary': summary,
        'roadmap_items': items[:SECTION_ROWS],
        'roadmap_more': len(items) > SECTION_ROWS,
        'can_edit': access.can_edit(request, org),
        # 116.43 IT budget card (initiatives only; suggestions on the full page).
        'budget': it_budget.year_summary(org, it_budget.horizon()),
    }
