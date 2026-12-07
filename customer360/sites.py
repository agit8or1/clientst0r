"""116.13 / 116.14: access rules and read helpers for sites and infrastructure.

Access (every view, the sections and the admin preview go through here):

* Customer 360 rules first (customer360.access): MSP staff only, the customer
  inside the user's reach. Customer users and customers outside reach get 404.
* Reading needs ``assets_view`` at the customer, changing needs
  ``assets_edit``: facility and infrastructure records are customer
  documentation, like assets and locations (locations follow the assets_*
  flags, see locations.views._require_location_perm).
* Records that live in other modules keep their own read rule on top:
  racks, subnets, VLANs and IP addresses need ``monitoring_view`` (the rack /
  IPAM pages' rule), diagrams ``docs_view``, vault references
  vault.permissions.visible_passwords (``vault_view``). A section the user
  may not read is left out of the page, not shown empty.

Nothing here copies data: every helper reads the record's own table.
"""
from __future__ import annotations

from collections import OrderedDict

from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404

from customer360 import access

VIEW_PERM = 'assets_view'
EDIT_PERM = 'assets_edit'

# vault.Password columns that carry no secret: the only ones ever read here.
PASSWORD_SAFE_FIELDS = ('id', 'title', 'organization_id', 'is_personal')

ASSET_LIMIT = 500


# -- access ---------------------------------------------------------------------

def can_view(request, org) -> bool:
    return access.can_view(request, org) and access.can_edit(request, org, VIEW_PERM)


def can_edit(request, org) -> bool:
    return can_view(request, org) and access.can_edit(request, org, EDIT_PERM)


def has_perm(request, org, perm) -> bool:
    """A further module permission at `org` (monitoring_view, docs_view ...)."""
    return access.can_edit(request, org, perm)


def org_or_404(request, org_id):
    org = access.get_org_or_404(request, org_id)
    if not can_view(request, org):
        raise Http404('No such customer.')
    return org


def require_edit(request, org):
    access.require_edit(request, org, EDIT_PERM)


def customer_locations(org):
    """Locations of `org`: its own and shared locations it is associated with."""
    from locations.models import Location
    return (Location.objects.filter(Q(organization=org) | Q(associated_organizations=org))
            .distinct().order_by('-is_primary', 'name'))


def location_or_404(org, location_id):
    from locations.models import Location
    loc = Location.objects.filter(pk=location_id).filter(
        Q(organization=org) | Q(associated_organizations=org)).distinct().first()
    if loc is None:
        raise Http404('No such location.')
    return loc


def record_or_404(model, org, pk):
    return get_object_or_404(model, pk=pk, organization=org)


# -- vault references ---------------------------------------------------------------

def credential_choices(user, org):
    """Vault entries of `org` the user may see (non-secret columns only)."""
    from vault.models import Password
    from vault.permissions import visible_passwords
    qs = Password.objects.filter(organization=org, is_personal=False)
    return visible_passwords(user, qs).only(*PASSWORD_SAFE_FIELDS).order_by('title')


def vault_references(user, org, password_ids):
    """[{'pk', 'title'}] for the entries the user may see, plus the number of
    referenced entries hidden from them. Never a username or secret."""
    ids = [i for i in password_ids if i]
    if not ids:
        return [], 0
    from vault.models import Password
    from vault.permissions import visible_passwords
    qs = Password.objects.filter(pk__in=ids, organization=org, is_personal=False)
    rows = list(visible_passwords(user, qs).only(*PASSWORD_SAFE_FIELDS).order_by('title'))
    return [{'pk': p.pk, 'title': p.title} for p in rows], len(set(ids)) - len(rows)


# -- location contents -------------------------------------------------------------------

def site_asset_ids(org, location):
    """Assets of `org` at `location`, with why each one is there:
    a hardware device placed at the site, a device mounted in a rack at the
    site, or an asset ↔ location relationship (importers write these).
    Assets have no location column of their own."""
    from assets.models import Relationship
    from hardware.models import HardwareDevice
    from monitoring.models import RackDevice

    why = OrderedDict()
    for aid in HardwareDevice.objects.filter(organization=org, site=location).values_list('asset_id', flat=True):
        why.setdefault(aid, 'Hardware inventory')
    for aid in (RackDevice.objects.filter(rack__organization=org, rack__site=location, asset__isnull=False,
                                          asset__organization=org).values_list('asset_id', flat=True)):
        why.setdefault(aid, 'Mounted in a rack here')
    rels = Relationship.objects.filter(organization=org).filter(
        Q(source_type='asset', target_type='location', target_id=location.pk)
        | Q(target_type='asset', source_type='location', source_id=location.pk)
    ).values_list('source_type', 'source_id', 'target_id')
    for stype, sid, tid in rels:
        why.setdefault(sid if stype == 'asset' else tid, 'Related to this location')
    return why


def site_assets(org, location):
    """(assets, truncated): the location's assets, each with `.site_reason`."""
    from assets.models import Asset
    why = site_asset_ids(org, location)
    if not why:
        return [], False
    rows = list(Asset.objects.filter(organization=org, pk__in=list(why))
                .only('id', 'name', 'asset_type', 'hostname', 'ip_address', 'manufacturer', 'model',
                      'serial_number', 'photo', 'organization_id')
                .order_by('asset_type', 'name')[:ASSET_LIMIT + 1])
    truncated = len(rows) > ASSET_LIMIT
    rows = rows[:ASSET_LIMIT]
    for a in rows:
        a.site_reason = why.get(a.pk, '')
    return rows, truncated


def assets_by_type(assets):
    groups = OrderedDict()
    for a in assets:
        groups.setdefault(a.get_asset_type_display(), []).append(a)
    return [{'label': k, 'assets': v} for k, v in sorted(groups.items(), key=lambda kv: kv[0].lower())]


def site_racks(org, location):
    from monitoring.models import Rack
    return list(Rack.objects.filter(organization=org, site=location)
                .annotate(device_count=Count('rack_devices')).order_by('name'))


def site_wans(org, location):
    return list(location.wan_connections.filter(organization=org)
                .select_related('vendor_account__vendor').order_by('-is_primary', 'name'))


def site_floor_plans(location):
    return list(location.floor_plans.select_related('diagram').order_by('floor_number'))


def site_subnets(org, location):
    from monitoring.models import Subnet
    return list(Subnet.objects.filter(organization=org, site=location).select_related('vlan')
                .annotate(ip_total=Count('ip_addresses'),
                          ip_assigned=Count('ip_addresses', filter=Q(ip_addresses__status='assigned')))
                .order_by('network'))


def site_vlans(org, location, subnets):
    """VLANs at the site: those in a VLAN group limited to the site, and those
    of the site's subnets."""
    from monitoring.models import VLAN
    ids = {s.vlan_id for s in subnets if s.vlan_id}
    return list(VLAN.objects.filter(organization=org).filter(Q(vlan_group__site=location) | Q(pk__in=ids))
                .select_related('vlan_group').distinct().order_by('vlan_id'))


def site_hardware(org, location):
    from hardware.models import HardwareDevice
    return list(HardwareDevice.objects.filter(organization=org, site=location)
                .select_related('asset', 'hardware_model__manufacturer').order_by('asset__name'))


def site_diagrams(org, location, floor_plans):
    """Diagrams for the site: those attached to its floor plans, from this
    customer only."""
    from docs.models import Diagram
    ids = [fp.diagram_id for fp in floor_plans if fp.diagram_id]
    if not ids:
        return []
    return list(Diagram.objects.filter(organization=org, pk__in=ids, is_template=False)
                .only('id', 'title', 'slug', 'diagram_type', 'organization_id').order_by('title'))


def customer_diagrams(org, limit=20):
    from docs.models import Diagram
    return list(Diagram.objects.filter(organization=org, is_template=False,
                                       diagram_type__in=('network', 'rack', 'architecture', 'floorplan'))
                .only('id', 'title', 'slug', 'diagram_type', 'organization_id').order_by('title')[:limit])


def site_discovery(org, location, limit=5):
    from network_discovery.models import DiscoverySite, NetworkDiscoveryImport
    imports = list(NetworkDiscoveryImport.objects.filter(organization=org, location=location)
                   .order_by('-created_at')[:limit])
    collectors = list(DiscoverySite.objects.filter(organization=org, location=location).order_by('name'))
    return {'imports': imports, 'collectors': collectors}


def site_records(org, location):
    """Customer 360 structured records that reference `location`."""
    from customer360.models import DHCPScope, DirectoryEnvironment, HAGroup, VPNConnection
    return {
        'directories': list(DirectoryEnvironment.objects.filter(organization=org, locations=location)
                            .prefetch_related('domain_controllers').distinct().order_by('kind', 'name')),
        'vpns': list(VPNConnection.objects.filter(organization=org, locations=location)
                     .select_related('gateway_asset').distinct().order_by('name')),
        'dhcp_scopes': list(DHCPScope.objects.filter(organization=org, location=location)
                            .select_related('server', 'subnet').order_by('name')),
        'ha_groups': list(HAGroup.objects.filter(organization=org, location=location)
                          .prefetch_related('members').order_by('name')),
    }


def facility_for(org, location):
    from customer360.models import LocationFacility
    return (LocationFacility.objects.filter(organization=org, location=location)
            .prefetch_related('onsite_contacts').first())


def site_photos(location, racks, assets):
    """Equipment and building photos already stored elsewhere: the
    location's own images, rack / closet diagrams and asset photos. Served
    through core.media_views, which checks access again."""
    photos = []
    for field, label in (('street_view_image', 'Street view'), ('satellite_image', 'Satellite view'),
                         ('property_diagram', 'Property diagram'), ('area_map_image', 'Area map')):
        f = getattr(location, field)
        if f:
            photos.append({'url': f.url, 'label': label})
    for r in racks:
        if r.closet_diagram:
            photos.append({'url': r.closet_diagram.url, 'label': f'Rack {r.name}'})
    for a in assets:
        if a.photo:
            photos.append({'url': a.photo.url, 'label': a.name})
    return photos


SUMMARY_FIELDS = [
    ('building_access', 'Building access'),
    ('parking', 'Parking'),
    ('office_hours', 'Office hours'),
    ('server_room', 'Server room'),
    ('network_closets', 'Network closets'),
    ('demarc', 'Internet demarcation point'),
    ('emergency_procedures', 'Emergency procedures'),
]


def visit_summary(request, org, location):
    """116.13 → 115.9: what the site sheet records about `location`, for the
    onsite visit sheet. None when there is no location, it isn't this
    customer's, or the viewer may not read the customer's sites (the same
    rule as the site sheet). Access codes are vault references the viewer
    may see, titles only."""
    from django.urls import reverse
    if org is None or location is None or not can_view(request, org):
        return None
    from locations.models import Location
    if not Location.objects.filter(pk=location.pk).filter(
            Q(organization=org) | Q(associated_organizations=org)).exists():
        return None
    facility = facility_for(org, location)
    summary = {
        'url': reverse('customer360:site_sheet', args=[org.pk, location.pk]),
        'facility': facility, 'fields': [], 'contacts': [], 'access_codes': [], 'hidden_access_codes': 0,
    }
    if facility is None:
        return summary
    summary['fields'] = [(label, getattr(facility, name)) for name, label in SUMMARY_FIELDS
                         if getattr(facility, name)]
    summary['contacts'] = list(facility.onsite_contacts.all())
    summary['access_codes'], summary['hidden_access_codes'] = vault_references(
        request.user, org, list(facility.access_codes.values_list('pk', flat=True)))
    return summary


CONFIG_STALE_DAYS = 7


def config_backups_on():
    """Configuration Backups is on (it requires Monitoring)."""
    from core.feature_gates import feature_on
    return feature_on('netconfig_enabled') and feature_on('monitoring_enabled')


def config_backups(org, assets):
    """116.14: the latest configuration backup of each network device among
    `assets` (and of any other asset that has backups), metadata only: when
    it was captured and last confirmed unchanged, how, the drift result and
    whether an approved baseline exists. Never the configuration text; the
    Configuration Backups pages keep their own rule for reading it. Empty
    when the module is switched off."""
    from datetime import timedelta

    from django.utils import timezone

    if not assets or not config_backups_on():
        return []
    from netconfig.models import ConfigBackup
    from netconfig.views import NETWORK_ASSET_TYPES
    by_id = {a.pk: a for a in assets}
    latest, approved = {}, set()
    for b in (ConfigBackup.objects.filter(organization=org, asset_id__in=list(by_id))
              .only('id', 'asset_id', 'captured_at', 'last_seen_at', 'source', 'drift_state', 'is_approved',
                    'firmware_version')
              .order_by('asset_id', '-captured_at')):
        latest.setdefault(b.asset_id, b)
        if b.is_approved:
            approved.add(b.asset_id)
    cutoff = timezone.now() - timedelta(days=CONFIG_STALE_DAYS)
    rows = []
    for a in assets:
        b = latest.get(a.pk)
        if b is None and a.asset_type not in NETWORK_ASSET_TYPES:
            continue
        rows.append({'asset': a, 'backup': b, 'has_baseline': a.pk in approved,
                     'stale': b is not None and b.last_seen_at < cutoff})
    rows.sort(key=lambda r: (r['backup'] is not None, r['asset'].name.lower()))
    return rows


def customer_config_backups(org, limit=200):
    """(rows, truncated): config_backups() for every network device of the
    customer and every asset of it that has a backup."""
    if not config_backups_on():
        return [], False
    from assets.models import Asset
    from netconfig.models import ConfigBackup
    from netconfig.views import NETWORK_ASSET_TYPES
    with_backups = ConfigBackup.objects.filter(organization=org).values('asset_id')
    assets = list(Asset.objects.filter(organization=org)
                  .filter(Q(asset_type__in=NETWORK_ASSET_TYPES) | Q(pk__in=with_backups))
                  .only('id', 'name', 'asset_type', 'hostname', 'ip_address', 'organization_id')
                  .order_by('name')[:limit + 1])
    truncated = len(assets) > limit
    return config_backups(org, assets[:limit]), truncated
