"""
Mobile API dashboard + organizations endpoints (v3.17.347).
"""
from __future__ import annotations

from django.db.models import Q
from django.utils import timezone
from .authentication import MobileTokenAuthentication
from rest_framework.decorators import (
    api_view, authentication_classes, permission_classes,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .scoping import accessible_org_ids, perm_org_ids, readable_tickets


def _safe_count(model_path, **filters):
    """Count rows defensively — missing app / model returns 0 instead of 500."""
    try:
        from importlib import import_module
        module_name, cls_name = model_path.rsplit('.', 1)
        mod = import_module(module_name)
        Model = getattr(mod, cls_name)
        return Model.objects.filter(**filters).count()
    except Exception:
        return 0


@api_view(['GET'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def dashboard_view(request):
    """
    GET /api/mobile/v1/dashboard/

    Returns the shape the mobile DashboardScreen consumes (v3.17.448 —
    aligned with `mobile/src/types/api.ts::DashboardSummary`):
      - counts: open_tickets, critical_tickets, my_open_tickets,
        expiring_soon, monitors_down
      - recent_tickets: list of Ticket dicts (max 5, most recently updated)
      - recent_assets:  list of Asset dicts (max 5, most recently created)
      - security: SecuritySummary with severity counts + recent_alerts

    Org-scoped to the user's active memberships. Each section is wrapped
    in a try/except so a missing optional app (psa, security_alerts, …)
    leaves its slice empty/zero rather than 500ing the whole dashboard.
    """
    from core.portal_surface import is_portal_user
    portal_user = is_portal_user(request.user)  # tickets only (117.176)
    org_ids = list(accessible_org_ids(request.user))
    now = timezone.now()
    soon = now + timezone.timedelta(days=30)

    # === Tickets ===
    open_tickets = critical_tickets = my_open_tickets = new_tickets = 0
    recent_tickets: list = []
    from core.feature_gates import feature_on
    try:
        if not feature_on('psa_enabled'):
            raise LookupError('service desk module off')
        from psa.models import Ticket  # noqa: WPS433 — soft import: PSA may be uninstalled
        from .views_tickets import _serialize_ticket
        # Customer users count and see only tickets shared with the client,
        # the same rule as the ticket list.
        open_qs = readable_tickets(Ticket.objects.filter(
            organization_id__in=org_ids, status__is_terminal=False,
        ), request.user)
        # Four counts, not one conditional aggregate: measured at 1,000,000
        # tickets (153.13, OPT-012) the aggregate took 923 ms against 696 ms,
        # because each count is answered by its own index and the aggregate
        # reads every open ticket's row.
        open_tickets = open_qs.count()
        critical_tickets = open_qs.filter(priority__code='P1').count()
        my_open_tickets = open_qs.filter(assigned_to=request.user).count()
        # v3.17.477 — "Open (New)" tile on the mobile dashboard. Counts
        # tickets currently sitting in the 'new' status (un-triaged) so
        # techs can see backlog separately from total open.
        new_tickets = open_qs.filter(status__slug='new').count()
        for t in (open_qs
                  .select_related('status', 'priority', 'organization', 'assigned_to')
                  .order_by('-updated_at')[:5]):
            recent_tickets.append(_serialize_ticket(t))
    except Exception:
        pass

    # === Recent assets (most recently created, 5) ===
    recent_assets: list = []
    try:
        from assets.models import Asset  # noqa: WPS433 — soft import
        from .views_assets import _serialize_asset
        asset_org_ids = [] if portal_user else perm_org_ids(request.user, 'assets_view')
        for a in (Asset.objects
                  .filter(organization_id__in=asset_org_ids)
                  .order_by('-created_at')[:5]):
            recent_assets.append(_serialize_asset(a))
    except Exception:
        pass

    # Expirations and monitors live under /monitoring/, so `monitoring_view`
    # governs them per customer, as on the web.
    monitoring_org_ids = perm_org_ids(request.user, 'monitoring_view')
    if portal_user or not feature_on('monitoring_enabled'):
        monitoring_org_ids = []

    # === Expirations (within next 30 days) ===
    expiring_soon = _safe_count(
        'monitoring.models.Expiration',
        organization_id__in=monitoring_org_ids, expires_at__lte=soon, expires_at__gte=now,
    )

    # === Monitors offline ===
    # (`status`, not `last_status`: the latter is not a field, so this count
    # silently came back 0 through _safe_count.)
    monitors_down = _safe_count(
        'monitoring.models.WebsiteMonitor',
        organization_id__in=monitoring_org_ids, status='down',
    )

    # === Security alerts ===
    security = {
        'open_alert_count': 0,
        'critical_alert_count': 0,
        'high_alert_count': 0,
        'medium_alert_count': 0,
        'low_alert_count': 0,
        'recent_alerts': [],
    }
    try:
        if not feature_on('security_alerts_enabled'):
            raise LookupError('security alerts module off')
        from security_alerts.models import SecurityAlert  # noqa: WPS433
        from psa.visibility import is_msp_staff
        # /security/ is MSP-staff only; the mobile block follows the same
        # rule and the security_alerts_view flag per customer.
        # By the alert's customer (client_org, else the owning tenant),
        # as the alert list does (51.91).
        from accounts.permission_utils import orgs_with_perm
        from executive.metrics import limit_customer_or_owner
        open_alerts = SecurityAlert.objects.filter(status='open')
        if not is_msp_staff(request.user):
            open_alerts = open_alerts.none()
        else:
            open_alerts = limit_customer_or_owner(
                limit_customer_or_owner(open_alerts, org_ids),
                orgs_with_perm(request.user, 'security_alerts_view'))
        security['open_alert_count'] = open_alerts.count()
        for sev in ('critical', 'high', 'medium', 'low'):
            security[f'{sev}_alert_count'] = open_alerts.filter(severity=sev).count()
        for sa in open_alerts.order_by('-created_at')[:5]:
            security['recent_alerts'].append({
                'id': sa.id,
                'severity': sa.severity,
                'title': sa.title,
                'created_at': sa.created_at.isoformat() if sa.created_at else None,
            })
    except Exception:
        pass

    return Response({
        'open_tickets': open_tickets,
        'critical_tickets': critical_tickets,
        'my_open_tickets': my_open_tickets,
        'new_tickets': new_tickets,
        'expiring_soon': expiring_soon,
        'monitors_down': monitors_down,
        'recent_tickets': recent_tickets,
        'recent_assets': recent_assets,
        'security': security,
    })


@api_view(['GET'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def organization_list_view(request):
    """
    GET /api/mobile/v1/organizations/?search=&page=

    Paginated list of organizations the user has access to.
    """
    from core.models import Organization

    org_ids = accessible_org_ids(request.user)
    qs = Organization.objects.filter(id__in=org_ids).order_by('name')

    search = (request.query_params.get('search') or '').strip()
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(slug__icontains=search))

    # Manual pagination — DRF default class would add overhead from a generic view.
    try:
        page = max(int(request.query_params.get('page', 1)), 1)
    except ValueError:
        page = 1
    page_size = 50
    start = (page - 1) * page_size
    total = qs.count()
    rows = qs[start:start + page_size]

    return Response({
        'count': total,
        'page': page,
        'page_size': page_size,
        'results': [
            {
                'id': o.id,
                'name': o.name,
                'slug': o.slug,
                'organization_type': getattr(o, 'organization_type', '') or '',
            }
            for o in rows
        ],
    })


@api_view(['GET'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def organization_detail_view(request, pk: int):
    """
    GET /api/mobile/v1/organizations/<id>/

    Detail with related counts. Cross-org reads are rejected with 404.
    """
    from core.models import Organization

    org_ids = accessible_org_ids(request.user)
    if pk not in org_ids:
        return Response({'detail': 'Not found'}, status=404)

    try:
        org = Organization.objects.get(pk=pk)
    except Organization.DoesNotExist:
        return Response({'detail': 'Not found'}, status=404)

    # Assets and contacts are both gated by `assets_view` in this customer;
    # without it the counts read as zero rather than leaking the volume.
    can_view_assets = pk in perm_org_ids(request.user, 'assets_view')
    asset_count = (_safe_count('assets.models.Asset', organization_id=pk)
                   if can_view_assets else 0)
    from core.feature_gates import feature_on
    ticket_count = 0
    if feature_on('psa_enabled'):
        from psa.models import Ticket
        ticket_count = readable_tickets(
            Ticket.objects.filter(organization_id=pk, status__is_terminal=False), request.user).count()
    contact_count = (_safe_count('assets.models.Contact', organization_id=pk)
                     if can_view_assets else 0)

    return Response({
        'id': org.id,
        'name': org.name,
        'slug': org.slug,
        'organization_type': getattr(org, 'organization_type', '') or '',
        'asset_count': asset_count,
        'open_ticket_count': ticket_count,
        'contact_count': contact_count,
    })
