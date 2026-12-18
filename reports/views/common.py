"""Organization, date, money and CSV helpers shared by the report views.

reports.views.common: moved verbatim from reports/views.py (roadmap 153.71).
"""
from core import csv_safe
from django.http import HttpResponse
from datetime import date


def get_user_organizations(user):
    """Get all organizations the user is a member of"""
    from core.models import Organization
    if user.is_superuser:
        return Organization.objects.all()
    return Organization.objects.filter(
        memberships__user=user,
        memberships__is_active=True
    ).distinct()


def get_user_primary_organization(user):
    """Get user's primary organization (first active membership)"""
    membership = user.memberships.filter(is_active=True).select_related('organization').first()
    return membership.organization if membership else None


def _global_templates_ok(user):
    """Global report templates (shared by every customer): superusers and
    MSP staff holding reports_manage_dashboards for every customer (117.44:
    not the Django admin-site flag)."""
    from accounts.permission_utils import staff_holds_everywhere
    return bool(user.is_authenticated and staff_holds_everywhere(user, 'reports_manage_dashboards'))


def _working_org(request):
    """The organization selected in the session, else the first membership."""
    from core.middleware import get_request_organization
    return get_request_organization(request) or get_user_primary_organization(request.user)


# ---------------------------------------------------------------------------
# Phase 3.1 — Profitability by Client (PSA)
# ---------------------------------------------------------------------------

def _parse_date(s, fallback):
    """Parse YYYY-MM-DD safely; fall back when missing or invalid."""
    if not s:
        return fallback
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return fallback


def _fmt_money(v):
    return '' if v is None else f"{v:.2f}"


def _fmt_pct(v):
    return '' if v is None else f"{v:.1f}"


PROFITABILITY_LABEL = 'Operational profitability estimate — not your accounting P&L'


def _financial_definitions():
    from ..financials import DEFINITIONS
    return DEFINITIONS


def _csv_response(filename, header, rows, totals_row=None, label=None):
    """Helper: stream a CSV with an optional label line, a header, rows, and
    an optional totals row."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    writer = csv_safe.writer(response)
    if label:
        writer.writerow([f'# {label}'])
    writer.writerow(header)
    for r in rows:
        writer.writerow(r)
    if totals_row:
        writer.writerow(totals_row)
    return response
