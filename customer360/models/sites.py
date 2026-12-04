"""116.13 Locations and facilities, 116.14 infrastructure by location.

* LocationFacility       — what a technician needs on site at one customer's
                           location: shipping address, building access,
                           parking, onsite contacts, office hours, server room /
                           network closet / demarcation point, wireless notes,
                           emergency procedures and access codes (vault
                           references only). One row per customer and
                           location, so a shared location (a data centre several
                           customers use) keeps each customer's own facility
                           details apart.
* DirectoryEnvironment   — an Active Directory domain or a Microsoft Entra
                           tenant.
* VPNConnection          — site-to-site, remote-access, SD-WAN or private link.
* DHCPScope              — one DHCP scope, linked to its server asset, its
                           location and its IPAM subnet.
* HAGroup                — an HA pair or cluster of assets.

Nothing here copies data that has a home elsewhere: addresses, images and
floor plans stay on ``locations.Location``; assets, racks, subnets, VLANs, WAN
circuits and diagrams are read from their own apps; credentials and access
codes are foreign keys to ``vault.Password`` and are shown only to users who
may see that entry (vault.permissions.visible_passwords).
"""
import ipaddress

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.models import BaseModel, Organization
from core.utils import OrganizationManager

from customer360.validators import web_url_validator

__all__ = ['LocationFacility', 'DirectoryEnvironment', 'VPNConnection', 'DHCPScope', 'HAGroup']


class _Authored(BaseModel):
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    objects = OrganizationManager()

    class Meta:
        abstract = True


class LocationFacility(_Authored):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='location_facilities')
    location = models.ForeignKey('locations.Location', on_delete=models.CASCADE, related_name='facilities')

    shipping_address = models.TextField(
        blank=True, help_text='Where deliveries go when it differs from the street address (dock, suite, attention)')
    building_access = models.TextField(
        blank=True, help_text='How to get in: reception, badge desk, door, sign-in, escort, after-hours entry')
    parking = models.TextField(blank=True, help_text='Where to park, permits, loading zones')
    office_hours = models.TextField(blank=True, help_text='When the site is staffed and can be visited')
    onsite_contacts = models.ManyToManyField(
        'assets.Contact', blank=True, related_name='onsite_facilities',
        help_text='Customer contacts who meet technicians on site')
    server_room = models.TextField(blank=True, help_text='Where the server room is and how to reach it')
    network_closets = models.TextField(blank=True, help_text='Network closets / IDFs and where each one is')
    demarc = models.TextField(
        'Internet demarcation point', blank=True,
        help_text="Where the provider's circuit enters the building (room, wall, panel)")
    wireless_notes = models.TextField(
        'Wireless coverage notes', blank=True, help_text='Known coverage, dead spots and access point placement')
    emergency_procedures = models.TextField(
        blank=True, help_text='Alarm, fire, evacuation and power-loss procedures a technician must know')
    access_codes = models.ManyToManyField(
        'vault.Password', blank=True, related_name='facility_access',
        help_text='Vault entries with door, alarm or lockbox codes (references; codes stay in the vault)')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_location_facilities'
        ordering = ['location__name']
        constraints = [
            models.UniqueConstraint(fields=['organization', 'location'], name='c360_facility_org_location'),
        ]

    def __str__(self):
        return f'Facility: {self.location.name}'

    def clean(self):
        loc = self.location if self.location_id else None
        if loc is not None and self.organization_id and loc.organization_id not in (None, self.organization_id):
            raise ValidationError({'location': 'That location belongs to a different customer.'})

    @property
    def has_details(self):
        return any(getattr(self, f) for f in (
            'shipping_address', 'building_access', 'parking', 'office_hours', 'server_room', 'network_closets',
            'demarc', 'wireless_notes', 'emergency_procedures', 'notes'))


class DirectoryEnvironment(_Authored):
    KIND_AD = 'ad'
    KIND_ENTRA = 'entra'
    KIND_CHOICES = [
        (KIND_AD, 'Active Directory domain'),
        (KIND_ENTRA, 'Microsoft Entra tenant'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='directory_environments')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=KIND_AD)
    name = models.CharField(
        max_length=255, help_text='AD: the DNS domain name (corp.example.com). Entra: the tenant display name.')
    primary_domain = models.CharField(
        max_length=255, blank=True, help_text='AD: NetBIOS name. Entra: the primary (verified) domain.')
    functional_level = models.CharField(
        max_length=60, blank=True, help_text='AD: forest / domain functional level (e.g. Windows Server 2016)')
    tenant_id = models.CharField(max_length=64, blank=True, help_text='Entra: directory (tenant) ID')
    admin_portal_url = models.URLField(max_length=500, blank=True, validators=[web_url_validator])
    domain_controllers = models.ManyToManyField(
        'assets.Asset', blank=True, related_name='directory_environments',
        help_text='AD: domain controller assets')
    locations = models.ManyToManyField('locations.Location', blank=True, related_name='directory_environments')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_directory_environments'
        ordering = ['kind', 'name']

    def __str__(self):
        return f'{self.get_kind_display()}: {self.name}'

    def clean(self):
        tid = (self.tenant_id or '').strip()
        if tid:
            import uuid
            try:
                uuid.UUID(tid)
            except ValueError:
                raise ValidationError({'tenant_id': 'A tenant ID is a GUID (xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx).'})
            self.tenant_id = tid.lower()


class VPNConnection(_Authored):
    TYPE_CHOICES = [
        ('site_to_site', 'Site-to-site VPN'),
        ('remote_access', 'Remote-access VPN'),
        ('sd_wan', 'SD-WAN'),
        ('private_link', 'Private link / MPLS'),
        ('other', 'Other'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='vpn_connections')
    name = models.CharField(max_length=255)
    vpn_type = models.CharField('Type', max_length=20, choices=TYPE_CHOICES, default='site_to_site')
    protocol = models.CharField(max_length=60, blank=True, help_text='e.g. IPsec IKEv2, WireGuard, OpenVPN, SSL')
    local_endpoint = models.CharField(
        max_length=255, blank=True, help_text='Public address or host name of this side')
    remote_endpoint = models.CharField(
        max_length=255, blank=True, help_text='Public address or host name of the other side (peer, portal)')
    gateway_asset = models.ForeignKey(
        'assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='vpn_connections',
        help_text='Firewall or appliance that terminates the tunnel')
    locations = models.ManyToManyField('locations.Location', blank=True, related_name='vpn_connections')
    vendor_account = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='vpn_connections', help_text='Provider account (SD-WAN, private link)')
    credential = models.ForeignKey(
        'vault.Password', on_delete=models.SET_NULL, null=True, blank=True, related_name='vpn_connections',
        help_text='Vault entry with the pre-shared key or admin login (a reference only)')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_vpn_connections'
        ordering = ['name']

    def __str__(self):
        return self.name


class DHCPScope(_Authored):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='dhcp_scopes')
    name = models.CharField(max_length=255)
    server = models.ForeignKey(
        'assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='dhcp_scopes',
        help_text='Asset serving this scope (server, firewall, router)')
    location = models.ForeignKey(
        'locations.Location', on_delete=models.SET_NULL, null=True, blank=True, related_name='dhcp_scopes')
    subnet = models.ForeignKey(
        'monitoring.Subnet', on_delete=models.SET_NULL, null=True, blank=True, related_name='dhcp_scopes',
        help_text='IPAM subnet this scope hands out addresses in')
    range_start = models.GenericIPAddressField()
    range_end = models.GenericIPAddressField()
    lease_time = models.CharField(max_length=60, blank=True, help_text='e.g. 8 days')
    failover = models.CharField(max_length=255, blank=True, help_text='Failover partner or split, if any')
    notes = models.TextField(blank=True, help_text='Options, reservations policy, exclusions')

    class Meta:
        db_table = 'customer360_dhcp_scopes'
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.range_start}–{self.range_end})'

    def clean(self):
        errors = {}
        try:
            start = ipaddress.ip_address(self.range_start)
            end = ipaddress.ip_address(self.range_end)
        except (TypeError, ValueError):
            return
        if start.version != end.version:
            errors['range_end'] = 'The start and end of the range must be the same IP version.'
        elif end < start:
            errors['range_end'] = 'The range ends before it starts.'
        elif self.subnet_id:
            try:
                net = ipaddress.ip_network(self.subnet.network, strict=False)
            except ValueError:
                net = None
            if net is not None and (start not in net or end not in net):
                errors['range_start'] = f'The range is outside the subnet {net}.'
        if errors:
            raise ValidationError(errors)


class HAGroup(_Authored):
    KIND_CHOICES = [
        ('ha_pair', 'HA pair (active / passive)'),
        ('active_active', 'Active / active pair'),
        ('cluster', 'Cluster'),
        ('stack', 'Switch stack'),
        ('other', 'Other'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='ha_groups')
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default='ha_pair')
    members = models.ManyToManyField('assets.Asset', blank=True, related_name='ha_groups')
    location = models.ForeignKey(
        'locations.Location', on_delete=models.SET_NULL, null=True, blank=True, related_name='ha_groups')
    virtual_address = models.CharField(
        max_length=255, blank=True, help_text='Shared / virtual IP or cluster name')
    failover_notes = models.TextField(blank=True, help_text='How failover works and how to test it')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_ha_groups'
        ordering = ['name']
        verbose_name = 'HA group'

    def __str__(self):
        return self.name
