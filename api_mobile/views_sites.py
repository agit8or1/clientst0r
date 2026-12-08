"""
Mobile API site sheet (116.13) — what the app shows a technician on site.

    GET /api/mobile/v1/organizations/<id>/sites/                 locations of the customer
    GET /api/mobile/v1/organizations/<id>/sites/<location_id>/   the site sheet

The same content and rules as the web site sheet (customer360.site_sheet_data):
MSP staff only, the customer must be one the user holds an active membership
in (the mobile API's own scope) AND inside the user's Customer 360 reach, with
``assets_view`` there. Racks need ``monitoring_view``, diagrams ``docs_view``.
Access codes are vault references (id and title) the user may see; the code
itself stays in the vault and is revealed only through the vault endpoint
with its own checks. Anything else answers 404.
"""
from __future__ import annotations

from django.http import Http404
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .authentication import MobileTokenAuthentication
from .scoping import perm_org_ids

NOT_FOUND = {'detail': 'Not found'}


def _org(request, pk):
    from core.models import Organization
    from customer360 import access, sites
    if not access.is_staff(request.user) or pk not in perm_org_ids(request.user, 'assets_view'):
        return None
    org = Organization.objects.filter(pk=pk).first()
    if org is None or not sites.can_view(request, org):
        return None
    return org


@api_view(['GET'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def site_list_view(request, pk: int):
    from customer360 import sites
    from customer360.models import LocationFacility
    from customer360.site_sheet_data import location_summary
    org = _org(request, pk)
    if org is None:
        return Response(NOT_FOUND, status=404)
    locs = list(sites.customer_locations(org))
    facilities = {f.location_id: f for f in LocationFacility.objects.filter(organization=org, location__in=locs)}
    return Response({'organization': {'id': org.pk, 'name': org.name},
                     'results': [location_summary(org, loc, facilities.get(loc.pk)) for loc in locs]})


@api_view(['GET'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def site_sheet_view(request, pk: int, location_id: int):
    from customer360 import sites
    from customer360.site_sheet_data import sheet_payload
    org = _org(request, pk)
    if org is None:
        return Response(NOT_FOUND, status=404)
    try:
        location = sites.location_or_404(org, location_id)
    except Http404:
        return Response(NOT_FOUND, status=404)
    return Response(sheet_payload(request, org, location))
