"""116.13 / 116.14 / 116.25 read-only REST endpoints: facilities, the site
sheet, infrastructure records and field provenance.

Registered under ``/api/customer360/`` next to customer360.api.ROUTES (same
authentication, throttles, pagination, ``?organization=`` scoping and
``IsCustomer360Reader``: MSP staff only, key level checked against
``assets_view``). Rows are limited to customers where the user holds
``assets_view`` — the rule of the Locations and Infrastructure pages.
Vault references are title-only and only when the caller may see the entry.
"""
from __future__ import annotations

from django.http import Http404
from rest_framework import serializers, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from accounts.permission_utils import filter_by_org_perm
from api.permissions import key_role_allows
from api.scoping import resolve_scope_org_ids

from . import sites
from .api import C360Serializer, COMMON, Customer360ReadOnlyViewSet, IsCustomer360Reader
from .models import DHCPScope, DirectoryEnvironment, FieldProvenance, HAGroup, LocationFacility, VPNConnection


class FacilitySerializer(C360Serializer):
    vault_m2m = ('access_codes',)

    class Meta:
        model = LocationFacility
        fields = COMMON + (
            'location', 'shipping_address', 'building_access', 'parking', 'office_hours', 'onsite_contacts',
            'server_room', 'network_closets', 'demarc', 'wireless_notes', 'emergency_procedures', 'notes')


class DirectorySerializer(C360Serializer):
    class Meta:
        model = DirectoryEnvironment
        fields = COMMON + ('kind', 'name', 'primary_domain', 'functional_level', 'tenant_id', 'admin_portal_url',
                           'domain_controllers', 'locations', 'notes')


class VPNSerializer(C360Serializer):
    vault_fk = ('credential',)

    class Meta:
        model = VPNConnection
        fields = COMMON + ('name', 'vpn_type', 'protocol', 'local_endpoint', 'remote_endpoint', 'gateway_asset',
                           'locations', 'vendor_account', 'notes')


class DHCPSerializer(C360Serializer):
    class Meta:
        model = DHCPScope
        fields = COMMON + ('name', 'server', 'location', 'subnet', 'range_start', 'range_end', 'lease_time',
                           'failover', 'notes')


class HAGroupSerializer(C360Serializer):
    class Meta:
        model = HAGroup
        fields = COMMON + ('name', 'kind', 'members', 'location', 'virtual_address', 'failover_notes', 'notes')


class FacilityViewSet(Customer360ReadOnlyViewSet):
    model = LocationFacility
    serializer_class = FacilitySerializer
    select = ('location',)
    prefetch = ('onsite_contacts',)


class DirectoryViewSet(Customer360ReadOnlyViewSet):
    model = DirectoryEnvironment
    serializer_class = DirectorySerializer
    prefetch = ('domain_controllers', 'locations')


class VPNViewSet(Customer360ReadOnlyViewSet):
    model = VPNConnection
    serializer_class = VPNSerializer
    prefetch = ('locations',)


class DHCPViewSet(Customer360ReadOnlyViewSet):
    model = DHCPScope
    serializer_class = DHCPSerializer


class HAGroupViewSet(Customer360ReadOnlyViewSet):
    model = HAGroup
    serializer_class = HAGroupSerializer
    prefetch = ('members',)


class ProvenanceSerializer(serializers.ModelSerializer):
    organization_name = serializers.CharField(source='organization.name', read_only=True)

    class Meta:
        model = FieldProvenance
        fields = ('id', 'organization', 'organization_name', 'target_key', 'target_id', 'target_label',
                  'field_name', 'field_label', 'source_kind', 'source_label', 'discovered_value',
                  'documented_value', 'status', 'first_seen_at', 'last_seen_at', 'changed_at', 'verified_at',
                  'decided_at')


class ProvenanceViewSet(viewsets.ReadOnlyModelViewSet):
    """Per-field sync provenance (116.25). ``?status=conflict`` lists the
    reconciliation queue; ``?target=assets.asset&target_id=N`` one record."""
    api_resource = 'customer_records'  # 51.85
    permission_classes = [IsCustomer360Reader]
    serializer_class = ProvenanceSerializer

    def get_queryset(self):
        qs = (FieldProvenance.objects.select_related('organization')
              .filter(organization_id__in=list(resolve_scope_org_ids(self.request))))
        qs = filter_by_org_perm(qs, self.request.user, 'assets_view', field='organization')
        params = self.request.query_params
        status = params.get('status')
        if status:
            if status not in dict(FieldProvenance.STATUS_CHOICES):
                raise ValidationError({'status': ['Unknown status.']})
            qs = qs.filter(status=status)
        target, target_id = params.get('target'), params.get('target_id') or ''
        if target:
            qs = qs.filter(target_key=target)
            if target_id.isdigit():
                qs = qs.filter(target_id=int(target_id))
        return qs.order_by('id')


class SiteSheetViewSet(viewsets.ViewSet):
    """The site sheet of a customer's location.

    ``GET site-sheets/`` lists the locations of the customers in scope (one
    row per customer and location: a shared location appears once per
    customer). ``GET site-sheets/{location_id}/`` returns the sheet; add
    ``?organization=<id>`` when the location is shared by several customers
    in scope (400 otherwise).
    """
    api_resource = 'customer_records'  # 51.85
    permission_classes = [IsCustomer360Reader]

    def _orgs(self):
        from core.models import Organization
        ids = list(resolve_scope_org_ids(self.request))
        out = []
        for org in Organization.objects.filter(pk__in=ids).order_by('name'):
            if sites.can_view(self.request, org):
                out.append(org)
        return out

    def list(self, request):
        from .models import LocationFacility as LF
        rows = []
        for org in self._orgs():
            locs = list(sites.customer_locations(org))
            facilities = {f.location_id: f for f in LF.objects.filter(organization=org, location__in=locs)}
            from .site_sheet_data import location_summary
            for loc in locs:
                row = location_summary(org, loc, facilities.get(loc.pk))
                row['organization'] = org.pk
                row['organization_name'] = org.name
                rows.append(row)
        return Response({'count': len(rows), 'results': rows})

    def retrieve(self, request, pk=None):
        if not str(pk).isdigit():
            raise Http404
        candidates = []
        for org in self._orgs():
            try:
                loc = sites.location_or_404(org, int(pk))
            except Http404:
                continue
            candidates.append((org, loc))
        if not candidates:
            raise Http404
        if len(candidates) > 1:
            raise ValidationError({'organization': ['This location is shared; choose the customer with '
                                                    '?organization=<id>.']})
        org, loc = candidates[0]
        from .site_sheet_data import sheet_payload
        return Response(sheet_payload(request, org, loc, allow_vault=key_role_allows(request, 'vault_view')))


# (url segment, viewset, basename) — registered under /api/customer360/ by api/urls.py.
SITE_ROUTES = (
    ('facilities', FacilityViewSet, 'c360-facility'),
    ('site-sheets', SiteSheetViewSet, 'c360-site-sheet'),
    ('directory-environments', DirectoryViewSet, 'c360-directory'),
    ('vpn-connections', VPNViewSet, 'c360-vpn'),
    ('dhcp-scopes', DHCPViewSet, 'c360-dhcp-scope'),
    ('ha-groups', HAGroupViewSet, 'c360-ha-group'),
    ('field-provenance', ProvenanceViewSet, 'c360-field-provenance'),
)

