"""The dashboard, for every customer or one, and the findings behind its figures (158)."""
from __future__ import annotations

from django.core.paginator import Paginator
from django.db.models import Case, Count, IntegerField, Q, When
from django.shortcuts import render

from . import access, dashboard, reports, switches
from .engine import risk
from .filters import Filters
from .models import CryptoSecuritySettings

PORTFOLIO, FINDINGS, COSTS = 'crypto_view_portfolio', 'crypto_view_findings', 'crypto_view_costs'


def _costs(user, organizations):
    """Costs show only when the person may see them at every customer on the page."""
    held = access.org_ids(user, COSTS)
    return switches.feature_enabled('costs_enabled') and (held is None or {org.pk for org in organizations} <= held)


def _page(request, organizations, org=None):
    filters = Filters(request.GET, organizations)
    return render(request, 'crypto_security/dashboard.html', {
        'org': org, 'filters': filters, 'shown_levels': [dashboard.LEVELS[key] for key in dashboard.SHOWN_LEVELS],
        'd': dashboard.build(filters, costs=_costs(request.user, filters.chosen)), 'conf': CryptoSecuritySettings.get()})


@access.require_staff_perm(PORTFOLIO)
def portfolio(request):
    return _page(request, reports.portfolio(request.user))


@access.require_org_perm(FINDINGS)
def customer(request, org_id):
    return _page(request, [request.crypto_org], request.crypto_org)


@access.require_staff_perm(FINDINGS)
def finding_search(request):
    """Findings of every customer this person may see. Also what a figure on the dashboard opens."""
    filters = Filters(request.GET, reports.readable(request.user))
    order = Case(*(When(level=key, then=-rank) for key, rank in risk.RANK.items()), default=0, output_field=IntegerField())
    rows = filters.findings().select_related('organization', 'assignee').annotate(
        affected=Count('impacts', filter=Q(impacts__cleared_at=None))).order_by(order, '-points', 'organization__name', 'number')
    return render(request, 'crypto_security/finding_search.html', {
        'filters': filters, 'page': Paginator(rows, 50).get_page(request.GET.get('page'))})
