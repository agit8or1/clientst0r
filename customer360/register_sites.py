"""116.13 Locations and 116.14 Infrastructure sections on the customer page,
and the verifiable facility and infrastructure records."""
from .sections import register_section
from .verification import register_verifiable

SECTION_LOCATIONS = 50


def _locations_visible(request, org):
    from . import sites
    if not sites.can_view(request, org):
        return False
    if sites.can_edit(request, org):
        return True
    return sites.customer_locations(org).exists()


def _locations_context(request, org):
    from django.db.models import Count, Q
    from . import sites
    from . import verification as V
    from .models import LocationFacility
    rows = list(sites.customer_locations(org).annotate(
        wan_count=Count('wan_connections', filter=Q(wan_connections__organization=org), distinct=True)
    )[:SECTION_LOCATIONS + 1])
    truncated = len(rows) > SECTION_LOCATIONS
    rows = rows[:SECTION_LOCATIONS]
    facilities = {f.location_id: f for f in LocationFacility.objects.filter(
        organization=org, location_id__in=[r.pk for r in rows])}
    infos = V.verifications_for(list(facilities.values()))
    items = []
    for loc in rows:
        fac = facilities.get(loc.pk)
        items.append({'location': loc, 'facility': fac, 'v': infos.get(fac.pk) if fac else None,
                      'shared': loc.organization_id != org.pk})
    return {'items': items, 'truncated': truncated, 'can_edit': sites.can_edit(request, org),
            'return_to': request.get_full_path()}


def _infra_visible(request, org):
    from . import sites
    if not sites.can_view(request, org):
        return False
    if sites.can_edit(request, org):
        return True
    return sites.customer_locations(org).exists()


def _infra_context(request, org):
    from django.db.models import Count, Q
    from . import sites
    from .models import DHCPScope, DirectoryEnvironment, HAGroup, VPNConnection
    counts = {
        'directories': DirectoryEnvironment.objects.filter(organization=org).count(),
        'vpns': VPNConnection.objects.filter(organization=org).count(),
        'dhcp_scopes': DHCPScope.objects.filter(organization=org).count(),
        'ha_groups': HAGroup.objects.filter(organization=org).count(),
    }
    monitoring = sites.has_perm(request, org, 'monitoring_view')
    locations = sites.customer_locations(org)
    if monitoring:
        locations = locations.annotate(
            subnet_count=Count('subnets', filter=Q(subnets__organization=org), distinct=True),
            rack_count=Count('racks', filter=Q(racks__organization=org), distinct=True))
    locations = list(locations.annotate(
        hw_count=Count('hardware_devices', filter=Q(hardware_devices__organization=org), distinct=True)
    )[:SECTION_LOCATIONS])
    unlinked = 0
    if monitoring:
        from monitoring.models import Subnet
        unlinked = Subnet.objects.filter(organization=org, site__isnull=True).count()
    directories = list(DirectoryEnvironment.objects.filter(organization=org).order_by('kind', 'name')[:5])
    return {'counts': counts, 'locations': locations, 'monitoring': monitoring, 'unlinked_subnets': unlinked,
            'directories': directories, 'can_edit': sites.can_edit(request, org)}


def _register():
    from .models import DHCPScope, DirectoryEnvironment, HAGroup, LocationFacility, VPNConnection
    register_verifiable(LocationFacility, lambda f: f.organization, 'Facility details', default_frequency_days=180)
    register_verifiable(DirectoryEnvironment, lambda r: r.organization, 'Directory / tenant',
                        default_frequency_days=180)
    register_verifiable(VPNConnection, lambda r: r.organization, 'VPN / private link', default_frequency_days=180)
    register_verifiable(DHCPScope, lambda r: r.organization, 'DHCP scope', default_frequency_days=365)
    register_verifiable(HAGroup, lambda r: r.organization, 'HA group', default_frequency_days=365)

    register_section('locations', 'Locations', 'fa-building', 'customer360/sections/locations.html', order=25,
                     visible=_locations_visible, context=_locations_context, group='environment')
    register_section('infrastructure', 'Infrastructure', 'fa-network-wired',
                     'customer360/sections/infrastructure.html', order=27,
                     visible=_infra_visible, context=_infra_context, group='environment')


_register()
