"""RMM connections, devices, alerts, software and device snapshots.

integrations.models.rmm: moved verbatim from integrations/models.py (roadmap 153.71).
"""
from django.db import models
from core.models import Organization, BaseModel
from core.utils import OrganizationManager
from core.customer_deletion import finalized_financial_records
from vault.secret_fields import SealedTextField
from .connections import ConnectionOwnership, OWNER_HELP


# ============================================================================
# RMM Integration Models
# ============================================================================

class RMMConnection(ConnectionOwnership, BaseModel):
    """
    RMM provider connection configuration per organization.
    Credentials and tokens are encrypted at rest.
    """
    PROVIDER_TYPES = [
        ('atera', 'Atera'),
        ('connectwise_automate', 'ConnectWise Automate'),
        ('connectwise_rmm', 'ConnectWise RMM'),
        ('datto_rmm', 'Datto RMM'),
        ('kaseya_vsa', 'Kaseya VSA 10'),
        ('meshcentral', 'MeshCentral'),
        ('nable_ncentral', 'N-able N-central'),
        ('nable_nsight', 'N-able N-sight'),
        ('ninjaone', 'NinjaOne'),
        ('pulseway', 'Pulseway'),
        ('rem0te', 'Rem0te'),
        ('syncro_rmm', 'Syncro RMM'),
        ('tactical_rmm', 'Tactical RMM'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='rmm_connections',
                                     null=True, blank=True, help_text=OWNER_HELP)
    provider_type = models.CharField(max_length=50, choices=PROVIDER_TYPES)
    name = models.CharField(max_length=255, help_text="Friendly name for this connection")

    # Connection settings (varies by provider)
    base_url = models.URLField(max_length=500)
    # The RMM's web console, where it differs from the API address (Tactical
    # RMM serves its web app from a separate host). Used only to build
    # "Open in …" links, never to call the API.
    console_base_url = models.URLField(max_length=500, blank=True, default='',
                                       help_text="Web console address, if different from the API URL "
                                                 "(e.g. https://rmm.example.com for Tactical RMM)")

    # Encrypted credentials (stored as JSON)
    encrypted_credentials = SealedTextField(legacy='v1_json', help_text="Encrypted (enc2$ envelope) JSON with API keys, secrets, tokens")

    # Sync settings
    sync_enabled = models.BooleanField(default=True)
    sync_devices = models.BooleanField(default=True)
    sync_alerts = models.BooleanField(default=True)
    sync_software = models.BooleanField(default=False)
    # Opt-in: keep the latest service list per device where the provider's
    # client already returns one (integrations/rmm_snapshots.py).
    sync_services = models.BooleanField(default=False, help_text=(
        "Keep each device's Windows service list where the RMM's device record carries it "
        "(Tactical RMM). Kept for 14 days, latest only."))
    sync_network_config = models.BooleanField(default=False)
    sync_interval_minutes = models.PositiveIntegerField(default=60)

    # Asset mapping - link RMM devices to Asset model
    map_to_assets = models.BooleanField(default=True, help_text="Automatically map RMM devices to Assets")

    # Which customer a device belongs to. A single-customer connection puts
    # every device in the connection's own organization; a multi-customer
    # connection resolves each device's customer from the RMM's own client
    # identity and holds anything it cannot resolve for staff review rather
    # than filing it under the connection owner.
    CUSTOMER_SCOPE_SINGLE = 'single'
    CUSTOMER_SCOPE_MULTI = 'multi'
    CUSTOMER_SCOPE_CHOICES = [
        (CUSTOMER_SCOPE_SINGLE, 'Single customer — every device belongs to this organization'),
        (CUSTOMER_SCOPE_MULTI, 'Multiple customers — match each device to its RMM customer'),
    ]
    customer_scope = models.CharField(
        max_length=10, choices=CUSTOMER_SCOPE_CHOICES, default=CUSTOMER_SCOPE_MULTI,
        help_text="Multi-customer connections hold devices whose customer can't be "
                  "resolved for review instead of assigning them to this organization.")

    # Organization import settings
    import_organizations = models.BooleanField(default=False, help_text="Automatically import/create organizations from RMM sites/clients")
    org_import_as_active = models.BooleanField(default=True, help_text="Set imported organizations as active")
    org_name_prefix = models.CharField(max_length=50, blank=True, default='', help_text='Prefix to add to imported organization names (e.g., "RMM-")')

    # Field mappings (JSON) for custom asset type mapping
    field_mappings = models.JSONField(default=dict, blank=True, help_text="Custom field mappings")

    # Status
    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)
    # Held while a sync runs, so a manual sync and the scheduler (or a retry)
    # never work the same connection at once. Expires on its own if a worker
    # dies mid-sync.
    sync_lock_until = models.DateTimeField(null=True, blank=True)

    objects = OrganizationManager()

    @property
    def is_single_customer(self):
        # Only a customer's own connection can be single-customer.
        return self.customer_scope == self.CUSTOMER_SCOPE_SINGLE and self.organization_id is not None

    class Meta:
        db_table = 'rmm_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f"{self.owner_slug}:{self.name} ({self.get_provider_type_display()})"

    def set_credentials(self, credentials_dict):
        """
        Encrypt and store credentials.
        credentials_dict: dict with keys like 'api_key', 'client_id', 'client_secret', 'access_token', etc.
        """
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        """
        Decrypt and return credentials dict.
        """
        if not self.encrypted_credentials:
            return {}
        return self._meta.get_field('encrypted_credentials').unseal_json(
            self.encrypted_credentials)

    def imported_organizations(self):
        """Customers this connection created from RMM sites that hold nothing
        but its RMM data (never the connection's owner). Shown on the delete
        page for information only: deleting the connection keeps them
        (roadmap 117.77); `cleanup_imported_orgs` removes them on request."""
        if self.organization_id is None:
            return []
        if self.org_name_prefix:
            potential_orgs = Organization.objects.filter(name__startswith=self.org_name_prefix)
        else:
            # No prefix - look for orgs that only have RMM devices and nothing else
            potential_orgs = Organization.objects.filter(rmm_devices__connection=self).distinct()
        out = []
        for org in potential_orgs:
            if org.id == self.organization_id:
                continue
            has_other_data = (
                org.passwords.exists() or
                org.assets.exists() or
                org.documents.exists() or
                org.processes.exists() or
                org.contacts.exists() or
                org.website_monitors.exists() or
                org.native_psa_tickets.exists()
            )
            # Roadmap 117.75: never one holding finalized billing records.
            if not has_other_data and not finalized_financial_records(org):
                out.append(org)
        return out

    def delete(self, *args, **kwargs):
        """
        Delete the connection and its mirrored RMM data (devices, alerts,
        software, snapshots). Customers are never deleted with it, not even
        ones it imported that hold nothing else (roadmap 117.77). Tickets,
        assets and the alert-to-ticket history are kept
        (integrations.signals). Ticket RMM requests and analysis jobs protect
        the connection: ProtectedError, and nothing is removed (one
        transaction).
        """
        from django.db import transaction

        with transaction.atomic():
            return super().delete(*args, **kwargs)


class RMMDevice(BaseModel):
    """
    Synced device/asset from RMM.
    """
    DEVICE_TYPES = [
        ('laptop', 'Laptop'),
        ('mobile', 'Mobile Device'),
        ('network', 'Network Device'),
        ('server', 'Server'),
        ('unknown', 'Unknown'),
        ('virtual', 'Virtual Machine'),
        ('workstation', 'Workstation'),
    ]

    OS_TYPES = [
        ('android', 'Android'),
        ('ios', 'iOS'),
        ('linux', 'Linux'),
        ('macos', 'macOS'),
        ('other', 'Other'),
        ('windows', 'Windows'),
    ]

    # Null while the device's customer is unresolved or under review after an
    # upstream move: an unowned device is invisible to every customer-scoped
    # query until a technician decides.
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='rmm_devices',
                                     null=True, blank=True)
    connection = models.ForeignKey(RMMConnection, on_delete=models.CASCADE, related_name='devices')

    # Device identification
    external_id = models.CharField(max_length=255)
    device_name = models.CharField(max_length=255)
    device_type = models.CharField(max_length=50, choices=DEVICE_TYPES, default='unknown')

    # Hardware info
    manufacturer = models.CharField(max_length=255, blank=True)
    model = models.CharField(max_length=255, blank=True)
    serial_number = models.CharField(max_length=255, blank=True)

    # OS info
    os_type = models.CharField(max_length=50, choices=OS_TYPES, blank=True)
    os_version = models.CharField(max_length=255, blank=True)

    # Network info
    hostname = models.CharField(max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    mac_address = models.CharField(max_length=17, blank=True)

    # Customer and site as the RMM reports them. The customer is the RMM's
    # client / organization (Datto: the site); the site is its location.
    client_id = models.CharField(max_length=255, blank=True, help_text="RMM customer ID")
    client_name = models.CharField(max_length=255, blank=True, help_text="RMM customer name")
    site_id = models.CharField(max_length=255, blank=True, help_text="RMM site/location ID")
    site_name = models.CharField(max_length=255, blank=True, help_text="RMM site/location name")
    # Stable key the customer was resolved from: "id:<customer id>" or, for
    # payloads that only carry names, "name:<customer name>".
    customer_key = models.CharField(max_length=300, blank=True)

    OWNERSHIP_RESOLVED = 'resolved'
    OWNERSHIP_UNRESOLVED = 'unresolved'
    OWNERSHIP_MOVED = 'moved'
    OWNERSHIP_CHOICES = [
        (OWNERSHIP_RESOLVED, 'Customer resolved'),
        (OWNERSHIP_UNRESOLVED, 'Customer unresolved — needs review'),
        (OWNERSHIP_MOVED, 'Moved to another customer upstream — needs review'),
    ]
    ownership_status = models.CharField(max_length=12, choices=OWNERSHIP_CHOICES, default=OWNERSHIP_RESOLVED)
    ownership_note = models.TextField(blank=True)
    # Customer proposed by the RMM when a device moved or could be mapped.
    pending_organization = models.ForeignKey(Organization, on_delete=models.SET_NULL, null=True, blank=True,
                                             related_name='+')
    # A technician's decision about the customer holds while the RMM keeps
    # reporting the same customer key.
    confirmed_customer_key = models.CharField(max_length=300, blank=True)

    LINK_AUTO = 'auto'
    LINK_CONFIRMED = 'confirmed'
    LINK_REVIEW = 'review'
    LINK_UNLINKED = 'unlinked'
    LINK_CHOICES = [
        ('', 'Not linked'),
        (LINK_AUTO, 'Linked automatically'),
        (LINK_CONFIRMED, 'Linked by a technician'),
        (LINK_REVIEW, 'Needs review'),
        (LINK_UNLINKED, 'Left unlinked by a technician'),
    ]
    link_status = models.CharField(max_length=10, choices=LINK_CHOICES, blank=True, default='')
    link_note = models.TextField(blank=True)
    link_candidates = models.JSONField(default=list, blank=True)

    # Location info (for mapping devices on location maps)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True, help_text="Device latitude for map display")
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True, help_text="Device longitude for map display")

    # Status
    is_online = models.BooleanField(default=False)
    last_seen = models.DateTimeField(null=True, blank=True)

    # Link to local Asset
    linked_asset = models.ForeignKey(
        'assets.Asset',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='rmm_devices',
        help_text="Associated Asset if mapped"
    )

    # Raw RMM data (JSON)
    raw_data = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField(auto_now=True)
    # When the RMM last returned this device's data (not just a local save).
    data_refreshed_at = models.DateTimeField(null=True, blank=True)
    # Last "Refresh from RMM" from the Device Workspace (rate limit).
    manual_refresh_at = models.DateTimeField(null=True, blank=True)

    objects = OrganizationManager()

    @property
    def is_exposed(self):
        """Customer-facing views may show this device only when its customer
        is settled."""
        return bool(self.organization_id) and self.ownership_status == self.OWNERSHIP_RESOLVED

    class Meta:
        db_table = 'rmm_devices'
        unique_together = [['connection', 'external_id']]
        ordering = ['device_name']
        indexes = [
            models.Index(fields=['organization', 'device_name']),
            models.Index(fields=['is_online']),
            models.Index(fields=['last_seen']),
        ]

    def __str__(self):
        return f"{self.device_name} ({self.connection.get_provider_type_display()})"


class RMMAlert(BaseModel):
    """
    Monitoring alert from RMM.
    """
    SEVERITY_CHOICES = [
        ('info', 'Information'),
        ('warning', 'Warning'),
        ('error', 'Error'),
        ('critical', 'Critical'),
    ]

    STATUS_CHOICES = [
        ('active', 'Active'),
        ('acknowledged', 'Acknowledged'),
        ('resolved', 'Resolved'),
        ('closed', 'Closed'),
    ]

    # Follows the device's customer; null while the device is unowned.
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='rmm_alerts',
                                     null=True, blank=True)
    connection = models.ForeignKey(RMMConnection, on_delete=models.CASCADE, related_name='alerts')
    device = models.ForeignKey(RMMDevice, on_delete=models.CASCADE, related_name='alerts')

    external_id = models.CharField(max_length=255)
    alert_type = models.CharField(max_length=255)
    message = models.TextField()
    severity = models.CharField(max_length=50, choices=SEVERITY_CHOICES, default='info')
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default='active')

    triggered_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)

    raw_data = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'rmm_alerts'
        unique_together = [['connection', 'external_id']]
        ordering = ['-triggered_at']
        indexes = [
            models.Index(fields=['organization', 'status']),
            models.Index(fields=['severity', 'status']),
            models.Index(fields=['triggered_at']),
        ]

    def __str__(self):
        return f"{self.alert_type} on {self.device.device_name} ({self.severity})"


class RMMSoftware(BaseModel):
    """
    Software inventory from RMM.
    """
    # Follows the device's customer; null while the device is unowned.
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='rmm_software',
                                     null=True, blank=True)
    connection = models.ForeignKey(RMMConnection, on_delete=models.CASCADE, related_name='software_inventory')
    device = models.ForeignKey(RMMDevice, on_delete=models.CASCADE, related_name='software')

    external_id = models.CharField(max_length=255, blank=True)
    name = models.CharField(max_length=255)
    version = models.CharField(max_length=255, blank=True)
    vendor = models.CharField(max_length=255, blank=True)
    install_date = models.DateTimeField(null=True, blank=True)

    raw_data = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'rmm_software'
        ordering = ['name', 'version']
        indexes = [
            models.Index(fields=['organization', 'name']),
            models.Index(fields=['device', 'name']),
        ]

    def __str__(self):
        vendor_str = f" by {self.vendor}" if self.vendor else ""
        version_str = f" {self.version}" if self.version else ""
        return f"{self.name}{version_str}{vendor_str}"


class RMMDeviceSnapshot(BaseModel):
    """The latest list of one kind (services today) an RMM reported for a
    device, with when it was collected. One row per device and kind: each
    collection replaces the last, and rows older than the retention window
    are deleted (integrations/rmm_snapshots.py). Follows the device's
    customer; deleted when the device changes customer."""
    KIND_SERVICES = 'services'
    KIND_CHOICES = [(KIND_SERVICES, 'Services')]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='rmm_snapshots',
                                     null=True, blank=True)
    connection = models.ForeignKey(RMMConnection, on_delete=models.CASCADE, related_name='snapshots')
    device = models.ForeignKey(RMMDevice, on_delete=models.CASCADE, related_name='snapshots')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    items = models.JSONField(default=list, blank=True)
    item_count = models.PositiveIntegerField(default=0)
    truncated = models.BooleanField(default=False)
    collected_at = models.DateTimeField()

    objects = OrganizationManager()

    class Meta:
        db_table = 'rmm_device_snapshots'
        unique_together = [['device', 'kind']]
        indexes = [models.Index(fields=['collected_at'])]

    def __str__(self):
        return f"{self.kind} of {self.device_id} at {self.collected_at:%Y-%m-%d %H:%M}"
