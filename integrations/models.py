"""
Integrations models - PSA connections and synced data
"""
import uuid
from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from core.models import Organization, BaseModel
from core.utils import OrganizationManager
from core.customer_deletion import finalized_financial_records
from vault.secret_fields import EncryptedTextField, SealedTextField, hash_token
from core.deletion import CASCADE_CHECKED
from .portal_links import portal_url_field


OWNER_HELP = ("Empty: platform-owned (the MSP's own connection; its data is assigned to "
              "customers through mappings). Set: this customer's own connection.")


class ConnectionOwnership:
    """Who a connection belongs to.

    A connection with no organization is platform-owned: the MSP runs it, and
    the data it brings in (devices, alerts, sites, companies, tickets) is
    assigned to customers through each type's mapping. Anything unmapped stays
    unassigned and is shown only to platform staff in global view. A
    connection with an organization is that customer's own (their Microsoft
    365 tenant, their on-site controller) and keeps the per-customer rules.
    """
    PLATFORM_LABEL = 'Platform'

    @property
    def is_platform_owned(self):
        return self.organization_id is None

    @property
    def owner_label(self):
        return self.PLATFORM_LABEL if self.organization_id is None else self.organization.name

    @property
    def owner_slug(self):
        return 'platform' if self.organization_id is None else self.organization.slug



class PSAConnection(ConnectionOwnership, BaseModel):
    """
    PSA provider connection configuration per organization.
    Credentials and tokens are encrypted at rest.
    """
    PROVIDER_TYPES = [
        ('alga_psa', 'Alga PSA'),
        ('autotask', 'Autotask PSA'),
        ('connectwise_manage', 'ConnectWise Manage'),
        ('freshservice', 'Freshservice'),
        ('halo_psa', 'HaloPSA'),
        ('itflow', 'ITFlow'),
        ('kaseya_bms', 'Kaseya BMS'),
        ('rangermsp', 'RangerMSP (CommitCRM)'),
        ('syncro', 'Syncro'),
        ('zendesk', 'Zendesk'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='psa_connections',
                                     null=True, blank=True, help_text=OWNER_HELP)
    provider_type = models.CharField(max_length=50, choices=PROVIDER_TYPES)
    name = models.CharField(max_length=255, help_text="Friendly name for this connection")
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()

    # Connection settings (varies by provider)
    base_url = models.URLField(max_length=500)

    # Encrypted credentials (stored as JSON)
    encrypted_credentials = SealedTextField(legacy='v1_json', help_text="Encrypted (enc2$ envelope) JSON with API keys, secrets, tokens")

    # Sync settings
    sync_enabled = models.BooleanField(default=True)
    sync_companies = models.BooleanField(default=True)
    sync_contacts = models.BooleanField(default=True)
    sync_tickets = models.BooleanField(default=True)
    sync_agreements = models.BooleanField(default=False)
    sync_projects = models.BooleanField(default=False)
    sync_interval_minutes = models.PositiveIntegerField(default=60)

    # Organization import settings
    import_organizations = models.BooleanField(default=False, help_text="Automatically import/create organizations from PSA companies")
    org_import_as_active = models.BooleanField(default=True, help_text="Set imported organizations as active")
    org_name_prefix = models.CharField(max_length=50, blank=True, default='', help_text='Prefix to add to imported organization names (e.g., "PSA-")')

    # Field mappings (JSON)
    field_mappings = models.JSONField(default=dict, blank=True, help_text="Custom field mappings")

    # Status
    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)
    # 153.85 (RUN-09): held while a sync runs, as on RMMConnection: the timer,
    # the scheduler task and a retry from the page never sync one connection at
    # once. Expires on its own if a worker dies mid-sync.
    sync_lock_until = models.DateTimeField(null=True, blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'psa_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f"{self.owner_slug}:{self.name} ({self.get_provider_type_display()})"

    def set_credentials(self, credentials_dict):
        """
        Encrypt and store credentials.
        credentials_dict: dict with keys like 'api_key', 'client_id', 'client_secret', 'oauth_token', etc.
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

    def delete(self, *args, **kwargs):
        """
        Delete the connection, its synced PSA rows (companies, contacts,
        tickets mirrored from the PSA) and its external-id mappings.

        Roadmap 117.77: customers are never deleted with the connection, not
        even ones it created that hold nothing else; they keep their local
        data, tickets, documents, billing and audit records (CLAUDE.md:
        removing an integration never deletes local customer data). Clearing
        out imported-only customers is the explicit `cleanup_imported_orgs`
        command.
        """
        from django.contrib.contenttypes.models import ContentType
        from django.db import transaction

        with transaction.atomic():
            # Unlink this connection's external ids (they name records of a
            # connection that no longer exists). The local rows they pointed
            # at stay.
            ExternalObjectMap.objects.filter(
                connection_type=ContentType.objects.get_for_model(type(self)),
                connection_id=self.pk).delete()
            return super().delete(*args, **kwargs)


class ExternalObjectMap(BaseModel):
    """
    Mapping table between external PSA/RMM objects and local objects.
    Uses GenericForeignKey to support both PSAConnection and RMMConnection.
    """
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='external_object_maps',
                                     null=True, blank=True)

    # Generic connection field (supports PSAConnection or RMMConnection)
    connection_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    connection_id = models.PositiveIntegerField()
    connection = GenericForeignKey('connection_type', 'connection_id')

    # External object
    external_id = models.CharField(max_length=255, db_index=True)
    external_type = models.CharField(max_length=50)  # e.g., 'company', 'contact', 'ticket', 'rmm_client', 'rmm_site'
    external_hash = models.CharField(max_length=64, blank=True)  # For change detection

    # Local object
    local_type = models.CharField(max_length=50)  # e.g., 'psa_company', 'psa_contact', 'organization'
    local_id = models.PositiveIntegerField()

    # Sync metadata
    last_synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'external_object_maps'
        unique_together = [['connection_type', 'connection_id', 'external_type', 'external_id']]
        indexes = [
            models.Index(fields=['organization', 'external_type', 'external_id']),
            models.Index(fields=['local_type', 'local_id']),
            models.Index(fields=['connection_type', 'connection_id']),
        ]

    def __str__(self):
        conn_name = getattr(self.connection, 'name', 'Unknown')
        return f"{conn_name}:{self.external_type}:{self.external_id} -> {self.local_type}:{self.local_id}"


class PSACompany(BaseModel):
    """
    Synced company from PSA.
    """
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='psa_companies',
                                     null=True, blank=True)
    connection = models.ForeignKey(PSAConnection, on_delete=models.CASCADE, related_name='companies')

    external_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    phone = models.CharField(max_length=100, blank=True)
    website = models.URLField(max_length=500, blank=True)
    address = models.TextField(blank=True)

    # Raw PSA data (JSON)
    raw_data = models.JSONField(default=dict, blank=True)

    last_synced_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'psa_companies'
        unique_together = [['connection', 'external_id']]
        ordering = ['name']
        indexes = [
            models.Index(fields=['organization', 'name']),
        ]

    def __str__(self):
        return f"{self.name} ({self.connection.get_provider_type_display()})"


class PSAContact(BaseModel):
    """
    Synced contact from PSA.
    """
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='psa_contacts',
                                     null=True, blank=True)
    connection = models.ForeignKey(PSAConnection, on_delete=models.CASCADE, related_name='contacts')
    company = models.ForeignKey(PSACompany, on_delete=models.SET_NULL, null=True, blank=True, related_name='contacts')

    external_id = models.CharField(max_length=255)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=100, blank=True)
    title = models.CharField(max_length=100, blank=True)

    raw_data = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'psa_contacts'
        unique_together = [['connection', 'external_id']]
        ordering = ['last_name', 'first_name']
        indexes = [
            models.Index(fields=['organization', 'last_name']),
        ]

    def __str__(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"


class PSATicket(BaseModel):
    """
    Synced ticket from PSA.
    """
    STATUS_CHOICES = [
        ('closed', 'Closed'),
        ('in_progress', 'In Progress'),
        ('new', 'New'),
        ('resolved', 'Resolved'),
        ('waiting', 'Waiting'),
    ]

    PRIORITY_CHOICES = [
        ('high', 'High'),
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('urgent', 'Urgent'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='psa_tickets',
                                     null=True, blank=True)
    connection = models.ForeignKey(PSAConnection, on_delete=models.CASCADE, related_name='tickets')
    company = models.ForeignKey(PSACompany, on_delete=models.SET_NULL, null=True, blank=True, related_name='tickets')
    contact = models.ForeignKey(PSAContact, on_delete=models.SET_NULL, null=True, blank=True, related_name='tickets')

    external_id = models.CharField(max_length=255)
    ticket_number = models.CharField(max_length=100, blank=True)
    subject = models.CharField(max_length=500)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default='new')
    priority = models.CharField(max_length=50, choices=PRIORITY_CHOICES, default='medium')

    external_created_at = models.DateTimeField(null=True, blank=True)
    external_updated_at = models.DateTimeField(null=True, blank=True)

    raw_data = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'psa_tickets'
        unique_together = [['connection', 'external_id']]
        ordering = ['-external_updated_at']
        indexes = [
            models.Index(fields=['organization', 'status']),
            models.Index(fields=['external_updated_at']),
        ]

    def __str__(self):
        return f"{self.ticket_number}: {self.subject}"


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


# ============================================================================
# UniFi Integration Models
# ============================================================================

class UnifiConnection(ConnectionOwnership, BaseModel):
    """
    UniFi Network Application connection per organization.
    Pulls network topology data for documentation generation.
    mode='self_hosted' uses a local controller URL (default).
    mode='cloud' uses the UniFi Site Manager cloud API (api.ui.com).
    """
    MODE_SELF_HOSTED = 'self_hosted'
    MODE_CLOUD = 'cloud'
    MODE_CHOICES = [
        (MODE_SELF_HOSTED, 'Self-hosted (local controller)'),
        (MODE_CLOUD, 'Cloud (UniFi Site Manager / ui.com)'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='unifi_connections',
                                     null=True, blank=True, help_text=OWNER_HELP)
    name = models.CharField(max_length=255, help_text="Friendly name for this connection")
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    mode = models.CharField(max_length=20, choices=MODE_CHOICES, default=MODE_SELF_HOSTED,
                            help_text="Self-hosted controller or UniFi Site Manager cloud API")
    host = models.URLField(max_length=500, blank=True,
                           help_text="UniFi controller URL (self-hosted only), e.g. https://192.168.1.1")
    verify_ssl = models.BooleanField(default=False, help_text="Verify SSL certificate (disable for self-signed)")

    # Encrypted API key
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True, help_text="Encrypted JSON with api_key")

    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)
    cached_data = models.JSONField(default=dict, blank=True)

    # Auto-sync / asset import settings
    auto_sync_assets = models.BooleanField(default=False, help_text='Automatically import devices to asset registry on each sync')
    sync_interval_minutes = models.PositiveIntegerField(default=720, help_text='Auto-sync interval in minutes (0=disabled)')
    last_asset_sync_at = models.DateTimeField(null=True, blank=True)

    # Cloud org assignment: maps site name → Organization.id (cloud mode only)
    site_org_map = models.JSONField(default=dict, blank=True,
                                    help_text='Maps controller site id (or, for older mappings, site name) to a customer organization ID')

    # Link to generated doc
    doc = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True, related_name='unifi_connections')

    objects = OrganizationManager()

    class Meta:
        db_table = 'unifi_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f"{self.owner_slug}:{self.name}"

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        return self._meta.get_field('encrypted_credentials').unseal_json(
            self.encrypted_credentials)


# ============================================================================
# Omada Integration Models
# ============================================================================

class OmadaConnection(ConnectionOwnership, models.Model):
    """
    TP-Link Omada SDN Controller connection per organization.
    Pulls network device data for documentation and asset import.
    """
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='omada_connections',
                                     null=True, blank=True, help_text=OWNER_HELP)
    name = models.CharField(max_length=200)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    host = models.URLField(help_text='Omada controller URL, e.g. https://192.168.1.1:8043')
    verify_ssl = models.BooleanField(default=False)

    # Encrypted credentials: {username, password}
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)

    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=20, blank=True)
    last_error = models.TextField(blank=True)
    cached_data = models.JSONField(default=dict, blank=True)

    # Auto-sync / asset import settings
    auto_sync_assets = models.BooleanField(default=False, help_text='Automatically import devices to asset registry on each sync')
    sync_interval_minutes = models.PositiveIntegerField(default=720, help_text='Auto-sync interval in minutes (0=disabled)')
    last_asset_sync_at = models.DateTimeField(null=True, blank=True)
    # Controller site id (or name) → customer organization id. Used when the
    # connection is platform-owned; a customer's own controller imports every
    # site into that customer.
    site_org_map = models.JSONField(default=dict, blank=True,
                                    help_text='Maps controller site id (or name) to a customer organization ID '
                                              '(platform-owned connections)')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'omada_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f"{self.owner_slug}:{self.name}"

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        return self._meta.get_field('encrypted_credentials').unseal_json(
            self.encrypted_credentials)


# ============================================================================
# Grandstream Integration Models
# ============================================================================

class GrandstreamConnection(ConnectionOwnership, models.Model):
    """
    Grandstream GWN Manager (WiFi controller) connection per organization.
    Supports cloud (gwn.cloud) and self-hosted deployments.
    """
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='grandstream_connections',
                                     null=True, blank=True, help_text=OWNER_HELP)
    name = models.CharField(max_length=200)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    host = models.URLField(default='https://gwn.cloud', help_text='GWN Manager URL, e.g. https://gwn.cloud or self-hosted URL')
    verify_ssl = models.BooleanField(default=False)

    # Encrypted credentials: {api_key}
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)

    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=20, blank=True)
    last_error = models.TextField(blank=True)
    cached_data = models.JSONField(default=dict, blank=True)

    # Auto-sync / asset import settings
    auto_sync_assets = models.BooleanField(default=False, help_text='Automatically import devices to asset registry on each sync')
    sync_interval_minutes = models.PositiveIntegerField(default=720, help_text='Auto-sync interval in minutes (0=disabled)')
    last_asset_sync_at = models.DateTimeField(null=True, blank=True)
    # Controller site id (or name) → customer organization id. Used when the
    # connection is platform-owned; a customer's own controller imports every
    # site into that customer.
    site_org_map = models.JSONField(default=dict, blank=True,
                                    help_text='Maps controller site id (or name) to a customer organization ID '
                                              '(platform-owned connections)')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'grandstream_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f"{self.owner_slug}:{self.name}"

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        return self._meta.get_field('encrypted_credentials').unseal_json(
            self.encrypted_credentials)


# ============================================================================
# Microsoft 365 Integration Models
# ============================================================================

class M365Connection(ConnectionOwnership, BaseModel):
    """
    Microsoft 365 tenant connection per organization.
    Uses Azure AD app registration (client credentials flow) to read tenant data via Graph API.
    Credentials are encrypted at rest.
    """
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='m365_connections',
                                     null=True, blank=True, help_text=OWNER_HELP)
    name = models.CharField(max_length=255, help_text="Friendly name for this connection")
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    tenant_id = models.CharField(max_length=255, help_text="Azure AD tenant ID (Directory ID)")

    # Encrypted credentials: client_id, client_secret
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True, help_text="Encrypted JSON with client_id and client_secret")

    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)
    cached_data = models.JSONField(default=dict, blank=True)

    # Link to generated doc
    doc = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True, related_name='m365_connections')

    # -- Documents (SharePoint / OneDrive) capability ----------------------
    # Separate from the tenant-read / mail client-credentials app above: it
    # uses delegated sign-in per user (integrations/m365docs/) and never
    # changes the scopes or consent the connection already has.
    DOCS_ACCESS_CHOICES = [
        ('read', 'Read only (browse, link, open, import a copy)'),
        ('readwrite', 'Read and write (also create files and export copies)'),
    ]
    DOCS_SHAREPOINT_CHOICES = [
        ('none', "Users' own OneDrive only"),
        ('all', 'SharePoint libraries the user can already reach (Files.*.All delegated)'),
        ('selected', 'Only SharePoint sites granted to this app (Sites.Selected)'),
    ]
    docs_enabled = models.BooleanField(
        default=False,
        help_text='Documents (SharePoint/OneDrive): off by default. Uses separate, '
                  'per-user delegated consent.')
    docs_access = models.CharField(max_length=10, choices=DOCS_ACCESS_CHOICES, default='read')
    docs_sharepoint = models.CharField(max_length=10, choices=DOCS_SHAREPOINT_CHOICES,
                                       default='none')
    docs_sharepoint_host = models.CharField(
        max_length=253, blank=True,
        help_text="The tenant's SharePoint host, e.g. contoso.sharepoint.com. Links and "
                  'downloads are only followed to this host and its -my OneDrive host.')

    # -- Edit in Microsoft 365 (a working-copy round trip for clientst0r
    # files; integrations/m365docs/editing.py). Needs read-write documents.
    DOCS_EDIT_CLEANUP_CHOICES = [
        ('delete', 'Delete the working copy when the edit session ends'),
        ('keep', 'Keep the working copy in Microsoft 365 when the edit session ends'),
    ]
    docs_edit_enabled = models.BooleanField(
        default=False,
        help_text='Offer "Edit in Microsoft 365" for clientst0r Word, Excel and PowerPoint '
                  'files: a working copy is uploaded as the user and saved back on request.')
    docs_edit_location = models.ForeignKey(
        'M365AllowedLocation', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+',
        help_text="Where working copies go: each user's own OneDrive, or one allowed "
                  'library or folder.')
    docs_edit_folder_name = models.CharField(
        max_length=120, blank=True, default='clientst0r working copies',
        help_text='Folder created (once per user / location) for working copies. Empty: the '
                  "location's top level.")
    docs_edit_cleanup = models.CharField(max_length=10, choices=DOCS_EDIT_CLEANUP_CHOICES,
                                         default='delete')
    DOCS_EDIT_STAFF_TENANT_CHOICES = [
        ('platform', "The MSP's platform Microsoft 365 connection"),
        ('customer', "This customer's own Microsoft 365 connection"),
    ]
    docs_edit_staff_tenant = models.CharField(
        max_length=10, choices=DOCS_EDIT_STAFF_TENANT_CHOICES, default='platform',
        help_text="On a customer's own connection: which tenant receives the working copy when "
                  'MSP staff edit this customer\'s files and both qualify. Customer users always '
                  "use the customer's own connection.")
    docs_edit_stale_hours = models.PositiveIntegerField(
        default=72,
        help_text='Edit sessions idle this long are reminded (or ended when nothing changed '
                  'in Microsoft 365). Nothing is ever imported automatically.')

    objects = OrganizationManager()

    class Meta:
        db_table = 'm365_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f"{self.owner_slug}:{self.name}"

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        return self._meta.get_field('encrypted_credentials').unseal_json(
            self.encrypted_credentials)


class M365DocsGrant(models.Model):
    """One clientst0r user's delegated Microsoft 365 sign-in for documents on
    one connection. The refresh and access tokens are encrypted at rest
    (vault.secret_fields envelope, AAD bound to the column)."""
    connection = models.ForeignKey(M365Connection, on_delete=models.CASCADE,
                                   related_name='docs_grants')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='m365_docs_grants')
    refresh_token = EncryptedTextField(blank=True)
    access_token = EncryptedTextField(blank=True)
    access_expires_at = models.DateTimeField(null=True, blank=True)
    scopes = models.TextField(blank=True, help_text='Space-separated scopes Microsoft granted')
    ms_user_id = models.CharField(max_length=64, blank=True)
    ms_display_name = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    refreshed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'm365_docs_grants'
        constraints = [models.UniqueConstraint(fields=['connection', 'user'],
                                               name='m365_docs_grant_unique')]

    def __str__(self):
        return f'{self.connection_id}:{self.user_id}'

    @property
    def scope_set(self):
        return {s for s in (self.scopes or '').split() if s}


class M365AllowedLocation(models.Model):
    """A SharePoint site, document library (drive) or folder that an
    organization's administrators permit for browsing. Nothing outside these
    entries is listed, linked, created in, imported from or exported to."""
    KIND_CHOICES = [
        ('my_onedrive', "Each user's own OneDrive"),
        ('site', 'SharePoint site (all its libraries)'),
        ('drive', 'Document library / drive'),
        ('folder', 'Folder'),
    ]
    connection = models.ForeignKey(M365Connection, on_delete=models.CASCADE,
                                   related_name='docs_locations')
    # Empty for a platform-owned connection (the MSP's own tenant).
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True,
                                     blank=True, related_name='m365_docs_locations')
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    site_id = models.CharField(max_length=300, blank=True)
    drive_id = models.CharField(max_length=300, blank=True)
    item_id = models.CharField(max_length=300, blank=True)
    display_name = models.CharField(max_length=500)
    web_url = models.URLField(max_length=2000, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'm365_docs_locations'
        ordering = ['display_name']
        constraints = [models.UniqueConstraint(
            fields=['connection', 'kind', 'site_id', 'drive_id', 'item_id'],
            name='m365_docs_location_unique')]

    def __str__(self):
        return f'{self.get_kind_display()}: {self.display_name}'


class LinkedCloudDocument(models.Model):
    """A file that lives in Microsoft 365 and is linked from clientst0r.

    The file stays canonical in Microsoft 365: clientst0r stores only its
    identifiers and the last metadata it saw, never its content, and never
    syncs either way. The link belongs to one organization and, optionally,
    one clientst0r object (a Document, a ticket or an asset); with none it is
    listed in the organization's Documents → Microsoft 365 tab."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name='linked_cloud_documents')
    connection = models.ForeignKey(M365Connection, on_delete=models.CASCADE,
                                   related_name='linked_documents')
    location = models.ForeignKey(M365AllowedLocation, on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name='linked_documents')
    drive_id = models.CharField(max_length=300)
    item_id = models.CharField(max_length=300)
    name = models.CharField(max_length=500)
    web_url = models.URLField(max_length=2000, blank=True)
    etag = models.CharField(max_length=300, blank=True)
    size = models.BigIntegerField(null=True, blank=True)
    document = models.ForeignKey('docs.Document', on_delete=CASCADE_CHECKED, null=True,
                                 blank=True, related_name='linked_cloud_documents')
    ticket = models.ForeignKey('psa.Ticket', on_delete=CASCADE_CHECKED, null=True, blank=True,
                               related_name='linked_cloud_documents')
    asset = models.ForeignKey('assets.Asset', on_delete=CASCADE_CHECKED, null=True, blank=True,
                              related_name='linked_cloud_documents')
    linked_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'linked_cloud_documents'
        ordering = ['name']
        constraints = [models.CheckConstraint(
            condition=(models.Q(document__isnull=True, ticket__isnull=True)
                       | models.Q(document__isnull=True, asset__isnull=True)
                       | models.Q(ticket__isnull=True, asset__isnull=True)),
            name='linked_cloud_document_one_parent')]

    def __str__(self):
        return self.name

    @property
    def parent_kind(self):
        if self.document_id:
            return 'doc'
        if self.ticket_id:
            return 'ticket'
        if self.asset_id:
            return 'asset'
        return 'org'


class M365EditSession(models.Model):
    """One user's "Edit in Microsoft 365" round trip for one clientst0r file.

    A working copy of a known revision is uploaded to an allowed location as
    the user (delegated token), edited in Microsoft 365, and brought back only
    when the user asks ("Save back to clientst0r"), as a new revision through
    office.storage (stale-base protection, format validation, scan hook,
    quarantine). No tokens or download URLs are stored here.
    """
    STATE_CHOICES = [
        ('starting', 'Starting'),
        ('open', 'Open'),
        ('closed', 'Finished'),
        ('discarded', 'Discarded'),
        ('revoked', 'Revoked'),
        ('ended', 'Ended by cleanup'),
        ('failed', 'Failed to start'),
    ]
    LIVE_STATES = ('starting', 'open')
    COPY_CHOICES = [
        ('none', 'Not uploaded'),
        ('present', 'In Microsoft 365'),
        ('kept', 'Kept in Microsoft 365 by policy'),
        ('deleted', 'Deleted'),
        ('delete_pending', 'Deletion pending'),
        ('delete_failed', 'Could not be deleted'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name='m365_edit_sessions')
    connection = models.ForeignKey(M365Connection, on_delete=models.CASCADE,
                                   related_name='edit_sessions')
    location = models.ForeignKey(M365AllowedLocation, on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name='edit_sessions')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='m365_edit_sessions')
    # The clientst0r file (office.targets kinds; exactly one is set while it exists).
    document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name='m365_edit_sessions')
    attachment = models.ForeignKey('files.Attachment', on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='m365_edit_sessions')
    ticket_attachment = models.ForeignKey('psa.TicketAttachment', on_delete=models.SET_NULL,
                                          null=True, blank=True,
                                          related_name='m365_edit_sessions')
    target_key = models.CharField(max_length=60, db_index=True,
                                  help_text='"<kind>:<pk>" of the clientst0r file.')
    target_label = models.CharField(max_length=255, blank=True)
    base_revision = models.ForeignKey('office.FileRevision', on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='+')
    base_revision_number = models.PositiveIntegerField(default=0)
    base_sha256 = models.CharField(max_length=64, blank=True)
    # The working copy in Microsoft 365.
    drive_id = models.CharField(max_length=300, blank=True)
    folder_id = models.CharField(max_length=300, blank=True)
    item_id = models.CharField(max_length=300, blank=True)
    item_name = models.CharField(max_length=500, blank=True)
    web_url = models.URLField(max_length=2000, blank=True)
    uploaded_etag = models.CharField(max_length=300, blank=True)
    # Content tag (cTag) of the Microsoft copy whose content clientst0r holds
    # (the upload, the last save-back, or a save-back kept as a conflict).
    synced_ctag = models.CharField(max_length=300, blank=True)
    synced_sha256 = models.CharField(max_length=64, blank=True)
    remote_ctag = models.CharField(max_length=300, blank=True)
    remote_changed = models.BooleanField(null=True, blank=True)
    remote_checked_at = models.DateTimeField(null=True, blank=True)
    # Save-backs.
    last_saved_revision = models.ForeignKey('office.FileRevision', on_delete=models.SET_NULL,
                                            null=True, blank=True, related_name='+')
    last_saved_sha256 = models.CharField(max_length=64, blank=True)
    last_saved_at = models.DateTimeField(null=True, blank=True)
    save_count = models.PositiveIntegerField(default=0)
    last_conflict = models.ForeignKey('office.QuarantinedSave', on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='+')
    saving_since = models.DateTimeField(null=True, blank=True)
    # Lifecycle.
    state = models.CharField(max_length=12, choices=STATE_CHOICES, default='starting',
                             db_index=True)
    working_copy = models.CharField(max_length=16, choices=COPY_CHOICES, default='none')
    opened_at = models.DateTimeField(auto_now_add=True)
    last_activity_at = models.DateTimeField(default=timezone.now)
    reminded_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = 'm365_edit_sessions'
        ordering = ['-opened_at']
        constraints = [models.UniqueConstraint(
            fields=['user', 'target_key'], condition=models.Q(state__in=('starting', 'open')),
            name='m365_edit_one_live_session_per_user_file')]
        indexes = [models.Index(fields=['target_key', 'state'], name='m365_edit_target_state')]

    def __str__(self):
        return f'{self.target_label or self.target_key} ({self.get_state_display()})'

    @property
    def is_live(self):
        return self.state in self.LIVE_STATES


# ---------------------------------------------------------------------------
# Distributor connections (Workstream 8)
# ---------------------------------------------------------------------------

class DistributorConnection(ConnectionOwnership, BaseModel):
    """
    Distributor catalog/pricing connection per organization. Distinct
    from PSAConnection (different methods — distributors return product
    catalog, pricing, stock, orders; not tickets).
    """
    PROVIDER_TYPES = [
        ('ingram_xvantage', 'Ingram Micro Xvantage'),
        ('synnex', 'TD Synnex'),
        ('d_and_h', 'D&H Distributing'),
        ('scansource', 'ScanSource'),
        ('pax8', 'Pax8'),
        ('qbs', 'QBS Software'),
        ('westcoast', 'Westcoast'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name='distributor_connections',
                                     null=True, blank=True, help_text=OWNER_HELP)
    provider_type = models.CharField(max_length=50, choices=PROVIDER_TYPES)
    name = models.CharField(max_length=255)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()

    base_url = models.URLField(max_length=500, blank=True,
        help_text='Optional — defaults to the provider\'s production endpoint')
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True,
        help_text='Encrypted JSON with API keys, customer IDs, etc.')

    # Webhook signing secret (separate from credentials so admins can rotate
    # without re-issuing API keys). Encrypted.
    encrypted_webhook_secret = SealedTextField(blank=True, legacy='v1_json_key:s')
    # HMAC of the inbound webhook URL token. The token is shown once, when
    # issued; only this hash is stored. See issue_webhook_token().
    webhook_token_hash = models.CharField(max_length=64, blank=True, db_index=True,
        help_text='HMAC-SHA256 of the per-connection webhook URL token.')

    sync_enabled = models.BooleanField(default=True)
    sync_catalog = models.BooleanField(default=False,
        help_text='Sync the full product catalog (large; opt-in)')
    sync_pricing = models.BooleanField(default=True,
        help_text='Pull pricing on-demand for SKUs in tickets')
    sync_interval_minutes = models.PositiveIntegerField(default=1440,
        help_text='How often the catalog sync runs (default daily)')

    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'distributor_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        return self._meta.get_field('encrypted_credentials').unseal_json(
            self.encrypted_credentials)

    def set_webhook_secret(self, secret: str):
        if not secret:
            self.encrypted_webhook_secret = ''
            return
        self.encrypted_webhook_secret = self._meta.get_field(
            'encrypted_webhook_secret').seal(secret)

    def get_webhook_secret(self) -> str:
        if not self.encrypted_webhook_secret:
            return ''
        try:
            return self._meta.get_field('encrypted_webhook_secret').unseal_text(
                self.encrypted_webhook_secret)
        except Exception:
            return ''

    WEBHOOK_TOKEN_PURPOSE = 'integrations.distributor.webhook'

    @classmethod
    def hash_webhook_token(cls, raw_token: str) -> str:
        return hash_token(raw_token, cls.WEBHOOK_TOKEN_PURPOSE)

    @classmethod
    def lookup_by_webhook_token(cls, raw_token: str, **filters):
        if not raw_token:
            return None
        return cls.objects.filter(
            webhook_token_hash=cls.hash_webhook_token(raw_token), **filters).first()

    def issue_webhook_token(self) -> str:
        """Mint a new URL token, store its hash, return it (shown once)."""
        import secrets as _secrets
        raw = _secrets.token_urlsafe(32)
        self.webhook_token_hash = self.hash_webhook_token(raw)
        self.issued_webhook_token = raw
        return raw

    def save(self, *args, **kwargs):
        if not self.webhook_token_hash:
            self.issue_webhook_token()
        super().save(*args, **kwargs)


class DistributorWebhookEvent(BaseModel):
    """
    Append-only log of every distributor webhook hit. Stores the raw
    payload (limited to 64KB) for forensics. Used by sync workers to
    update orders / ASNs.
    """
    connection = models.ForeignKey(DistributorConnection, on_delete=models.CASCADE,
                                   related_name='webhook_events')
    event_type = models.CharField(max_length=80, blank=True)
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    signature_valid = models.BooleanField(default=False)
    body_truncated = models.TextField(blank=True)  # capped to 64KB upstream
    headers_summary = models.JSONField(default=dict, blank=True)
    processed = models.BooleanField(default=False)
    process_error = models.TextField(blank=True)

    class Meta:
        db_table = 'distributor_webhook_events'
        ordering = ['-received_at']
        indexes = [
            models.Index(fields=['connection', '-received_at']),
        ]

    def __str__(self):
        return f'{self.connection_id}/{self.event_type or "?"}@{self.received_at:%Y-%m-%d %H:%M}'


# ---------------------------------------------------------------------------
# Accounting integrations — push invoices to QuickBooks Online / Xero / etc.
# ---------------------------------------------------------------------------

class AccountingConnection(ConnectionOwnership, BaseModel):
    """
    Per-organization OAuth2 connection to an accounting system. Distinct
    from PSAConnection (third-party PSAs) and DistributorConnection
    (catalogs/orders). Stores client_id + client_secret + refresh_token
    encrypted; accessing the access_token refreshes it automatically when
    near expiry.
    """
    PROVIDER_TYPES = [
        ('quickbooks_online', 'QuickBooks Online'),
        ('xero', 'Xero'),
        ('freshbooks', 'FreshBooks'),
        ('wave', 'Wave Accounting'),
        ('zoho_books', 'Zoho Books'),
        ('sage_business_cloud', 'Sage Business Cloud'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='accounting_connections',
        null=True, blank=True, help_text=OWNER_HELP,
    )
    provider_type = models.CharField(max_length=50, choices=PROVIDER_TYPES)
    name = models.CharField(max_length=255)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()

    base_url = models.URLField(max_length=500, blank=True,
        help_text='Defaults to provider production endpoint when blank')

    # All credentials (client_id, client_secret, refresh_token, access_token,
    # expires_at, realm_id for QBO, tenant_id for Xero, etc.) encrypted as
    # a single JSON blob.
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)

    # Default tax rate to apply when creating invoices on the provider side
    # (when our line items don't have an explicit tax rate already mapped).
    default_tax_rate = models.DecimalField(max_digits=5, decimal_places=4, default=0)

    # QuickBooks Online: the Item every invoice line is booked against when the
    # line's GL code has no AccountingItemMapping (and for lines with no GL code
    # at all). QBO's SalesItemLineDetail.ItemRef takes an Item id; the income
    # account comes from that Item. Blank = a line whose GL code has no mapping
    # is refused rather than sent with a guessed reference.
    default_item_id = models.CharField(
        max_length=120, blank=True,
        help_text='QuickBooks Online: Item id used for invoice lines without '
                  'a GL-code mapping.')
    # Xero: the bank account (its Code) a payment pushed from here is deposited
    # into. Required for record_payment; there is no safe default.
    payment_account_code = models.CharField(
        max_length=40, blank=True,
        help_text='Xero: code of the bank account payments are recorded '
                  'against. Payments are not pushed until this is set.')

    sync_enabled = models.BooleanField(default=False,
        help_text='Allow live invoice push (off by default — sandbox first)')
    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'accounting_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        try:
            return self._meta.get_field('encrypted_credentials').unseal_json(
                self.encrypted_credentials)
        except Exception:
            return {}

    def update_credentials(self, **kwargs):
        """Merge new fields into the encrypted credentials blob."""
        creds = self.get_credentials()
        creds.update(kwargs)
        self.set_credentials(creds)


class AccountingAuditLog(BaseModel):
    """Phase 27 v2 (v3.17.260): one row per accounting-system interaction.

    Captures every push_invoice / record_payment call so reconciliation can
    explain *why* an invoice's status diverges from QBO/Xero. Stores small
    request/response summaries (truncated; never full payloads) — enough to
    debug without pulling secrets or PII into the table.
    """
    ACTION_CHOICES = [
        ('push_invoice', 'Push Invoice'),
        ('record_payment', 'Record Payment'),
        ('test_connection', 'Test Connection'),
        ('refresh_token', 'Refresh Token'),
        # v3.17.531: `poll_balance` had been written since v3.17.280 without
        # being registered here, so those rows rendered with a blank label.
        ('poll_balance', 'Poll Invoice Balance'),
        ('push_customer', 'Push Customer'),
        ('pull_customers', 'Pull Customers'),
        ('pull_payments', 'Pull Payments'),
        ('pull_invoices', 'Pull Invoice State'),
        ('reconcile_invoice', 'Reconcile Invoice Push'),
        ('push_refused', 'Push Refused'),
        # Phase 71 (accounting completion).
        ('update_invoice', 'Update Invoice'),
        ('void_invoice', 'Void Invoice'),
        ('push_credit_memo', 'Push Credit Memo'),
        ('record_refund', 'Record Refund'),
        ('webhook', 'Webhook Received'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='accounting_audit_logs',
        null=True, blank=True,
    )
    # Roadmap 117.78: the row outlives its connection. Deleting the
    # connection clears the link (SET_NULL); connection_name and
    # provider_type keep the history readable.
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.SET_NULL,
        related_name='audit_logs', null=True, blank=True,
    )
    connection_name = models.CharField(
        max_length=200, blank=True, default='',
        help_text="The accounting connection's name, kept after it is deleted.")
    provider_type = models.CharField(max_length=50)
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    resource_type = models.CharField(max_length=40, blank=True,
        help_text='e.g. invoice, payment')
    resource_id = models.CharField(max_length=120, blank=True,
        help_text='Local PK of the source row (Invoice.pk / Payment.pk)')
    external_id = models.CharField(max_length=120, blank=True,
        help_text='Provider-side ID returned on success')
    success = models.BooleanField(default=False)
    http_status = models.PositiveIntegerField(null=True, blank=True)
    error_message = models.CharField(max_length=500, blank=True)
    request_summary = models.CharField(max_length=500, blank=True)
    response_summary = models.CharField(max_length=500, blank=True)

    objects = OrganizationManager()

    def save(self, *args, **kwargs):
        if self._state.adding and self.connection_id and not self.connection_name:
            self.connection_name = (self.connection.name or '')[:200]
        super().save(*args, **kwargs)

    class Meta:
        db_table = 'accounting_audit_logs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', '-created_at']),
            models.Index(fields=['connection', '-created_at']),
            models.Index(fields=['action', 'success']),
        ]

    def __str__(self):
        ok = 'ok' if self.success else 'fail'
        return f'{self.provider_type}:{self.action} ({ok}) #{self.pk}'


class AccountingCustomerLink(BaseModel):
    """Phase 44.1 (v3.17.531): which provider customer an organization maps to.

    This mapping used to live as a `customer_map` dict inside the connection's
    encrypted credentials blob. That made it invisible to queries, absent from
    the admin, impossible to report on, and — worst — collateral damage of a
    credentials reset, which would silently orphan every mapping and cause the
    next push to create duplicate customers provider-side.

    The unique constraints are the point of the model. One organization maps to
    at most one customer per connection, and one provider customer is claimed by
    at most one organization, so a mapping cannot silently fork.
    """
    SOURCES = [
        ('push', 'Created here, pushed to the provider'),
        ('matched', 'Matched an existing provider customer by name'),
        ('pull', 'Imported from the provider'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='accounting_customer_links',
        null=True, blank=True,
        help_text='The customer that owns the connection; empty for a platform-owned one.',
    )
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.CASCADE,
        related_name='customer_links',
    )
    client_org = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='accounting_customer_mappings',
        help_text='The client this provider customer represents.',
    )
    provider_customer_id = models.CharField(
        max_length=120,
        help_text='Customer Id in the accounting system.')
    display_name = models.CharField(
        max_length=255, blank=True,
        help_text='Provider-side DisplayName, kept for reporting and matching.')
    source = models.CharField(max_length=20, choices=SOURCES, default='push')
    last_pushed_at = models.DateTimeField(null=True, blank=True)
    last_pulled_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'accounting_customer_links'
        ordering = ['display_name']
        constraints = [
            models.UniqueConstraint(
                fields=['connection', 'client_org'],
                name='uniq_accounting_link_per_client'),
            models.UniqueConstraint(
                fields=['connection', 'provider_customer_id'],
                name='uniq_accounting_link_per_customer'),
        ]
        indexes = [
            models.Index(fields=['organization', 'connection']),
        ]

    def __str__(self):
        return f'{self.client_org_id} -> {self.provider_customer_id}'


class AccountingItemMapping(BaseModel):
    """Which provider Item a local GL account code is booked against.

    InvoiceLineItem.gl_account_code is our chart-of-accounts code. Xero takes
    that directly (LineItem.AccountCode). QuickBooks Online does not: a sales
    line references an Item (SalesItemLineDetail.ItemRef) and the Item carries
    the income account. Sending the account code as an ItemRef — what the
    adapter did before — references an Item that does not exist, or worse, an
    unrelated Item whose id happens to equal the code.
    """
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.CASCADE,
        related_name='item_mappings',
    )
    gl_account_code = models.CharField(
        max_length=40, help_text='Local GL account code on invoice lines.')
    provider_item_id = models.CharField(
        max_length=120, help_text='Item id in the accounting system.')
    display_name = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = 'accounting_item_mappings'
        ordering = ['gl_account_code']
        constraints = [
            models.UniqueConstraint(
                fields=['connection', 'gl_account_code'],
                name='uniq_accounting_item_mapping'),
        ]

    def __str__(self):
        return f'{self.gl_account_code} -> item {self.provider_item_id}'


class InvoicePushAttempt(models.Model):
    """One logical push of an invoice to an accounting provider.

    Written (and committed) *before* the provider is called, so a push whose
    outcome we never learned — a timeout, a 5xx, a crashed worker — leaves a
    durable record that something may exist provider-side. A later push for
    the same invoice must reconcile against the provider before it may create
    anything.

    States:
      pending   — claimed; a request is (or was about to be) in flight
      succeeded — provider id known (created or adopted)
      failed    — the provider definitely did not create an invoice
      unknown   — the request may or may not have landed; reconcile first

    `open_slot` holds the invoice id while the attempt is pending or unknown
    and is NULL otherwise. It is unique, so the database itself allows at most
    one open attempt per invoice on every backend (a nullable unique column
    works on MariaDB, which ignores conditional unique constraints).
    """
    STATE_PENDING = 'pending'
    STATE_SUCCEEDED = 'succeeded'
    STATE_FAILED = 'failed'
    STATE_UNKNOWN = 'unknown'
    STATES = [
        (STATE_PENDING, 'Pending'),
        (STATE_SUCCEEDED, 'Succeeded'),
        (STATE_FAILED, 'Failed'),
        (STATE_UNKNOWN, 'Unknown — reconcile before retrying'),
    ]

    invoice = models.ForeignKey(
        'psa.Invoice', on_delete=models.CASCADE,
        related_name='push_attempts',
    )
    # Roadmap 117.78: an attempt is billing history and outlives its
    # connection (SET_NULL); connection_name and provider_type keep it
    # readable. Deleting the connection also releases an open attempt's
    # slot (integrations.signals), since it can no longer be reconciled.
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='push_attempts',
    )
    connection_name = models.CharField(
        max_length=200, blank=True, default='',
        help_text="The accounting connection's name, kept after it is deleted.")
    provider_type = models.CharField(max_length=50, blank=True, default='')
    idempotency_key = models.CharField(
        max_length=64, db_index=True,
        help_text='Stable per invoice + connection; written into the provider '
                  'invoice (QBO PrivateNote / Xero Reference) so it can be '
                  'found again.')
    request_id = models.CharField(
        max_length=64, unique=True,
        help_text='Per logical push; sent as QBO requestid / Xero '
                  'Idempotency-Key. Reused when retrying an unknown attempt.')
    state = models.CharField(max_length=20, choices=STATES,
                             default=STATE_PENDING, db_index=True)
    open_slot = models.CharField(max_length=32, null=True, blank=True,
                                 unique=True, editable=False)
    forced = models.BooleanField(default=False)
    tries = models.PositiveIntegerField(default=1)
    resolution = models.CharField(
        max_length=40, blank=True,
        help_text='created | adopted | confirmed_absent | ...')
    external_id = models.CharField(max_length=120, blank=True)
    error = models.TextField(blank=True)
    requested_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    requested_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'accounting_invoice_push_attempts'
        ordering = ['-requested_at']
        indexes = [
            models.Index(fields=['invoice', 'connection', 'state']),
        ]

    def save(self, *args, **kwargs):
        if self._state.adding and self.connection_id:
            if not self.connection_name:
                self.connection_name = (self.connection.name or '')[:200]
            if not self.provider_type:
                self.provider_type = (self.connection.provider_type or '')[:50]
        super().save(*args, **kwargs)

    def __str__(self):
        target = f'conn#{self.connection_id}' if self.connection_id else f'"{self.connection_name}" (deleted)'
        return f'invoice#{self.invoice_id} -> {target} [{self.state}]'


class AccountingSyncJob(models.Model):
    """Phase 71.8 / 71.10: the durable accounting outbox.

    Every write to an accounting provider that is not a direct, operator-
    clicked invoice push goes through a row here: invoice updates and voids,
    credit memos, payments and refunds posted from the payment gateways, and
    the refreshes a provider webhook asks for. The row is written (and
    committed) before the provider is called, so nothing is lost when a
    worker dies, and a failure is visible and retryable instead of a log line.

    `event_key` is the stable internal billing-event id ("void:invoice:12:3").
    It is unique, so enqueuing the same event twice is a no-op that only bumps
    `duplicate_hits` — the duplicate-detection report reads it.

    `request_id` is sent to the provider as QBO `requestid` / Xero
    `Idempotency-Key` and is kept across retries, so a retry of a write whose
    outcome was unknown is replayed by the provider rather than applied twice.

    States:
      queued     waiting for its first run
      running    claimed by a worker
      retry      failed transiently; runs again at `next_attempt_at`
      succeeded  done
      dead       gave up (non-retryable error or attempts exhausted) — review
      cancelled  withdrawn by an operator
      resolved   an operator fixed it by hand and closed it
    """
    KIND_PUSH_INVOICE = 'push_invoice'
    KIND_UPDATE_INVOICE = 'update_invoice'
    KIND_VOID_INVOICE = 'void_invoice'
    KIND_PUSH_CREDIT_MEMO = 'push_credit_memo'
    KIND_POST_PAYMENT = 'post_payment'
    KIND_POST_REFUND = 'post_refund'
    KIND_WEBHOOK_REFRESH = 'webhook_refresh'
    KINDS = [
        (KIND_PUSH_INVOICE, 'Push invoice'),
        (KIND_UPDATE_INVOICE, 'Update invoice'),
        (KIND_VOID_INVOICE, 'Void invoice'),
        (KIND_PUSH_CREDIT_MEMO, 'Push credit memo'),
        (KIND_POST_PAYMENT, 'Post payment'),
        (KIND_POST_REFUND, 'Post refund'),
        (KIND_WEBHOOK_REFRESH, 'Refresh from webhook'),
    ]

    STATE_QUEUED = 'queued'
    STATE_RUNNING = 'running'
    STATE_RETRY = 'retry'
    STATE_SUCCEEDED = 'succeeded'
    STATE_DEAD = 'dead'
    STATE_CANCELLED = 'cancelled'
    STATE_RESOLVED = 'resolved'
    STATES = [
        (STATE_QUEUED, 'Queued'),
        (STATE_RUNNING, 'Running'),
        (STATE_RETRY, 'Waiting to retry'),
        (STATE_SUCCEEDED, 'Succeeded'),
        (STATE_DEAD, 'Needs review'),
        (STATE_CANCELLED, 'Cancelled'),
        (STATE_RESOLVED, 'Resolved by hand'),
    ]
    OPEN_STATES = (STATE_QUEUED, STATE_RUNNING, STATE_RETRY)

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, null=True, blank=True,
        related_name='accounting_sync_jobs',
        help_text='Owner of the connection; empty for a platform-owned one.')
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.CASCADE, related_name='sync_jobs')
    kind = models.CharField(max_length=30, choices=KINDS, db_index=True)
    event_key = models.CharField(
        max_length=160, unique=True,
        help_text='Stable billing-event id; enqueuing the same event twice is a no-op.')
    request_id = models.CharField(
        max_length=64, unique=True,
        help_text='Sent as QBO requestid / Xero Idempotency-Key; kept across retries.')
    invoice = models.ForeignKey(
        'psa.Invoice', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='accounting_sync_jobs')
    payment = models.ForeignKey(
        'psa.Payment', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='accounting_sync_jobs')
    # The record that caused a payment / refund job (payments.PaymentAttempt,
    # payments.Refund, payments.Dispute) — marked posted / failed when the job
    # finishes.
    source_type = models.CharField(max_length=40, blank=True)
    source_id = models.CharField(max_length=40, blank=True)
    # Kind-specific detail (webhook entity, intermediate provider ids of a
    # multi-step write so a retry continues rather than starting over).
    payload = models.JSONField(default=dict, blank=True)

    state = models.CharField(max_length=20, choices=STATES, default=STATE_QUEUED, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=6)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    last_http_status = models.PositiveIntegerField(null=True, blank=True)
    external_id = models.CharField(max_length=120, blank=True)
    duplicate_hits = models.PositiveIntegerField(
        default=0, help_text='Times the same billing event was enqueued again and refused.')
    resolution_note = models.CharField(max_length=500, blank=True)

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    resolved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'accounting_sync_jobs'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(fields=['state', 'next_attempt_at']),
            models.Index(fields=['connection', 'state']),
        ]

    def __str__(self):
        return f'{self.kind} #{self.pk} [{self.state}]'

    @property
    def is_open(self):
        return self.state in self.OPEN_STATES


class AccountingWebhookEvent(models.Model):
    """Phase 71.7: one signed notification from QuickBooks Online or Xero.

    Only deliveries whose signature verified are stored; a forged or unsigned
    post is refused (401) and leaves nothing behind. The receiver never calls
    the provider itself — each entity named in the event becomes an
    AccountingSyncJob (webhook_refresh) the queue worker runs.
    """
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.CASCADE, related_name='webhook_events')
    provider_type = models.CharField(max_length=50)
    received_at = models.DateTimeField(default=timezone.now, db_index=True)
    entity_count = models.PositiveIntegerField(default=0)
    jobs_created = models.PositiveIntegerField(default=0)
    ignored = models.PositiveIntegerField(
        default=0, help_text='Entities for another company / tenant or of a type not synced.')
    summary = models.CharField(max_length=500, blank=True)
    body_sha256 = models.CharField(max_length=64, blank=True)

    class Meta:
        db_table = 'accounting_webhook_events'
        ordering = ['-received_at']

    def __str__(self):
        return f'{self.provider_type} webhook #{self.pk} ({self.entity_count} entities)'


# ---------------------------------------------------------------------------
# Phase 15 v8 (v3.17.296) — ACH / payment processor connections.
# ---------------------------------------------------------------------------

class PaymentConnection(ConnectionOwnership, BaseModel):
    """Per-organization OAuth2 / API-key connection to an ACH / card
    processor. Adapter stubs for Stripe + GoCardless ship today;
    completing the OAuth dance + live `charge()` calls happens when
    an MSP connects a real account.
    """
    PROVIDER_TYPES = [
        ('stripe', 'Stripe (cards + ACH)'),
        ('gocardless', 'GoCardless (Direct Debit / ACH)'),
        ('manual', 'Manual / external (no automation)'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='payment_connections',
        null=True, blank=True, help_text=OWNER_HELP,
    )
    provider_type = models.CharField(max_length=40, choices=PROVIDER_TYPES,
                                      default='manual')
    name = models.CharField(max_length=200)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    base_url = models.URLField(max_length=500, blank=True)
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)
    is_active = models.BooleanField(default=True)
    sync_enabled = models.BooleanField(default=False,
        help_text='Allow live charges (off by default — sandbox first).')
    last_charge_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'payment_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        try:
            return self._meta.get_field('encrypted_credentials').unseal_json(
                self.encrypted_credentials)
        except Exception:
            return {}

    def update_credentials(self, **kwargs):
        creds = self.get_credentials()
        creds.update(kwargs)
        self.set_credentials(creds)


# ---------------------------------------------------------------------------
# Phase 17 v5 (v3.17.309) — Vendor warranty lookup connections.
# ---------------------------------------------------------------------------

class WarrantyConnection(ConnectionOwnership, BaseModel):
    """Connection to a hardware vendor's warranty-lookup API: the single
    credential store for warranty lookups (73.5). Platform-owned (no
    organization) connections serve every customer; a customer's own
    connection takes precedence for that customer's assets. All lookups go
    through `integrations.warranty_lookup`."""
    PROVIDER_TYPES = [
        ('dell', 'Dell TechDirect Warranty'),
        ('hp', 'HP Inc. Warranty'),
        ('hpe', 'HPE (no lookup API; manual dates)'),
        ('lenovo', 'Lenovo Support Warranty'),
        ('manual', 'Manual / external (no automation)'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='warranty_connections',
        null=True, blank=True, help_text=OWNER_HELP,
    )
    provider_type = models.CharField(max_length=40, choices=PROVIDER_TYPES,
                                      default='manual')
    name = models.CharField(max_length=200)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    base_url = models.URLField(max_length=500, blank=True)
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)
    is_active = models.BooleanField(default=True)
    last_lookup_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'warranty_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        try:
            return self._meta.get_field('encrypted_credentials').unseal_json(
                self.encrypted_credentials)
        except Exception:
            return {}

    def update_credentials(self, **kwargs):
        creds = self.get_credentials()
        creds.update(kwargs)
        self.set_credentials(creds)


# ---------------------------------------------------------------------------
# Phase 15 v12 (v3.17.297) — Tax compute connections (Avalara / TaxJar).
# ---------------------------------------------------------------------------

class TaxConnection(ConnectionOwnership, BaseModel):
    """Per-organization connection to a sales-tax compute service.
    Adapter stubs for Avalara + TaxJar ship today; live `compute_tax()`
    lands when an MSP wires up a real account."""
    PROVIDER_TYPES = [
        ('avalara', 'Avalara AvaTax'),
        ('taxjar', 'TaxJar'),
        ('manual', 'Manual / external (use invoice tax_rate)'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='tax_connections',
        null=True, blank=True, help_text=OWNER_HELP,
    )
    provider_type = models.CharField(max_length=40, choices=PROVIDER_TYPES,
                                      default='manual')
    name = models.CharField(max_length=200)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    base_url = models.URLField(max_length=500, blank=True)
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)
    is_active = models.BooleanField(default=True)
    last_lookup_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'tax_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        try:
            return self._meta.get_field('encrypted_credentials').unseal_json(
                self.encrypted_credentials)
        except Exception:
            return {}

    def update_credentials(self, **kwargs):
        creds = self.get_credentials()
        creds.update(kwargs)
        self.set_credentials(creds)


# ============================================================================
# Standard sync health (one row per connection, any integration type)
# ============================================================================

class IntegrationSyncHealth(models.Model):
    """
    Outcome of the most recent sync attempt for one integration connection.

    Written only through `integrations.health.record_sync()`, which redacts
    credentials from everything it stores. Connections that have never written
    a row are rendered from their legacy `last_sync_*` fields instead.
    """
    STATUS_CHOICES = [
        ('never', 'Never synced'),
        ('success', 'Success'),
        ('partial', 'Partial'),
        ('error', 'Error'),
    ]

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    connection = GenericForeignKey('content_type', 'object_id')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='integration_sync_health')
    kind = models.CharField(max_length=40, blank=True, help_text='unifi, omada, psa, rmm, m365, ...')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='never')
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)

    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)

    error = models.TextField(blank=True, help_text='Redacted error from the last attempt')
    issues = models.JSONField(default=list, blank=True,
                              help_text='Affected customers/sites: [{message, customer, site, action, kind}]')
    corrective_action = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Monitoring health contract 1.0.0 (events/source_health.py, docs/standards/
    # MONITORING_HEALTH_STANDARD.md). Four independent fields; the label shown
    # to people is derived, never stored.
    health = models.CharField(max_length=10, default='unknown',
                              choices=[(v, v) for v in ('healthy', 'degraded', 'failed', 'unknown')])
    collection_outcome = models.CharField(max_length=15, default='not_attempted',
                                          choices=[(v, v) for v in ('success', 'partial', 'failed',
                                                                    'not_attempted')])
    alert_status = models.CharField(max_length=15, default='unknown',
                                    choices=[(v, v) for v in ('no_alerts', 'active_alerts', 'unknown')])
    failure_reason = models.CharField(max_length=30, blank=True, default='')
    completeness = models.CharField(max_length=12, default='unverified')
    verification = models.CharField(max_length=20, blank=True, default='',
                                    help_text='How an empty window was verified (probe_passed, connection_test, ...)')
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)
    window_end_complete = models.DateTimeField(null=True, blank=True,
                                               help_text='End of the last completely collected window (the cursor)')
    retrieved_count = models.PositiveIntegerField(default=0)
    processed_count = models.PositiveIntegerField(default=0)
    committed_count = models.PositiveIntegerField(default=0)
    rejected_count = models.PositiveIntegerField(default=0)
    newest_event_at = models.DateTimeField(null=True, blank=True)
    newest_event_basis = models.CharField(max_length=24, blank=True, default='unknown')
    duration_ms = models.PositiveIntegerField(default=0)
    consecutive_failures = models.PositiveIntegerField(default=0)
    stale_after_minutes = models.PositiveIntegerField(null=True, blank=True,
                                                      help_text='Freshness threshold; empty = the source default')
    critical = models.BooleanField(default=True, help_text='Notify technicians when this source fails')
    next_attempt_at = models.DateTimeField(null=True, blank=True, help_text='Retry backoff: not before this time')
    display_state = models.CharField(max_length=24, blank=True, default='',
                                     help_text='Last derived display state, for transition tracking')
    state_changed_at = models.DateTimeField(null=True, blank=True)
    alerted_state = models.CharField(max_length=24, blank=True, default='',
                                     help_text='Failure state technicians were told about (deduplication)')
    last_collection_id = models.CharField(max_length=80, blank=True, default='',
                                          help_text='Idempotency key of the last recorded attempt')
    # Integration health view (63.21): the most recent failed attempt is kept
    # after a later success, so "last failure" stays answerable.
    last_failure_at = models.DateTimeField(null=True, blank=True)
    last_failure_error = models.TextField(blank=True, default='', help_text='Redacted error of the last failure')

    class Meta:
        db_table = 'integration_sync_health'
        # One row per (connection, kind): a connection's sync and its RMM
        # contract pairing (kind 'rem0te', integrations.rem0te.health) each
        # keep their own outcome.
        unique_together = [['content_type', 'object_id', 'kind']]

    def __str__(self):
        return f"{self.kind}#{self.object_id}: {self.status}"


# ============================================================================
# Network controller device → asset links (stable dedup key)
# ============================================================================

class NetworkAssetLink(models.Model):
    """
    Which asset a network-controller device was imported as.

    Keyed by (source, connection_id, device_key) where device_key is
    'mac:<normalised mac>' or 'serial:<serial>'. Lets repeated syncs (scheduled
    and manual) update the same asset instead of creating another, and lets the
    placement report tell which assets a controller produced.
    """
    source = models.CharField(max_length=20)  # unifi / omada / grandstream
    connection_id = models.PositiveIntegerField()
    device_key = models.CharField(max_length=300)
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, related_name='network_links')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='network_asset_links')
    site_id = models.CharField(max_length=255, blank=True)
    site_name = models.CharField(max_length=255, blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'network_asset_links'
        unique_together = [['source', 'connection_id', 'device_key']]
        indexes = [models.Index(fields=['source', 'connection_id'])]

    def __str__(self):
        return f"{self.source}#{self.connection_id} {self.device_key} → asset {self.asset_id}"


# ===========================================================================
# Rem0te ticket-rmm-v1 (Ed25519). integrations/rem0te/ has the protocol.
# ===========================================================================

class Rem0teIdentity(models.Model):
    """Clientst0r's own identity towards Rem0te: one row per install.

    Rem0te lists Clientst0r once in its root-owned INTEGRATION_PEERS_FILE —
    a peer id, the audience Rem0te signs for (`peerAudience`), two public
    keys and two URLs — and maps each Clientst0r organization to a business.
    Every Rem0te connection here shares this identity.

    Two keys, as the contract requires: the *request* key signs requests to
    Rem0te and inference responses; the *delegation* key mints technician
    delegation tokens. A stolen request key alone cannot act as a
    technician. Private keys are encrypted at rest (enc2$ envelope, like
    every other integration secret) and are never shown, exported or sent.
    """
    peer_id = models.CharField(max_length=64, default='clientst0r',
                               help_text="Clientst0r's peer id in Rem0te's peers file (peers[].id).")
    audience = models.CharField(max_length=256, blank=True, default='',
                                help_text="Clientst0r's audience (peers[].peerAudience): what Rem0te signs "
                                          'its requests to Clientst0r for.')
    public_base_url = models.URLField(max_length=500, blank=True, default='',
                                      help_text='Where Rem0te reaches Clientst0r (https; http only for loopback).')
    request_kid = models.CharField(max_length=64, blank=True, default='')
    request_private_key = EncryptedTextField(blank=True, default='')
    delegation_kid = models.CharField(max_length=64, blank=True, default='')
    delegation_private_key = EncryptedTextField(blank=True, default='')
    # Overlapping rotation: the next key pair is staged here, listed in the
    # peers-file entry next to the current one, and only signs once an
    # administrator confirms Rem0te was restarted with it (promote).
    next_request_kid = models.CharField(max_length=64, blank=True, default='')
    next_request_private_key = EncryptedTextField(blank=True, default='')
    next_delegation_kid = models.CharField(max_length=64, blank=True, default='')
    next_delegation_private_key = EncryptedTextField(blank=True, default='')
    next_staged_at = models.DateTimeField(null=True, blank=True)
    rotated_at = models.DateTimeField(null=True, blank=True)
    # 51.113: the revision-3 ticket-panel routes (handoff, read-only
    # diagnostics, remote launch) stay off until the cross-peer test with a
    # real Rem0te passes; off is the earlier behaviour exactly.
    revision3_routes = models.BooleanField(
        default=False, help_text='Use Rem0te revision-3 routes from the ticket panel (after the cross-peer test).')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'integrations_rem0te_identity'

    def __str__(self):
        return f'Rem0te identity {self.peer_id}'


class Rem0teReplayGuard(models.Model):
    """Single-use markers for requests Rem0te signs to Clientst0r (request
    nonces). One INSERT is the test-and-set, so two concurrent replays cannot
    both win, and the rows outlive the clock-skew window and a restart."""
    key = models.CharField(max_length=200, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'integrations_rem0te_replay_guard'


class IntegrationStripPreference(models.Model):
    """152.13: one user's choices for the dashboard integration status strip.

    Keys are '<health source>:<connection pk>' (integrations.health_overview).
    Lists are cleaned on save (integrations.status_strip.clean_prefs): only
    well-formed keys, bounded length. A key the user can no longer see is
    simply ignored when the strip is drawn."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='integration_strip_pref')
    visible = models.BooleanField(default=True, help_text='Show the strip on the dashboard.')
    icons_only = models.BooleanField(default=False, help_text='Icons without provider names.')
    problems_only = models.BooleanField(default=False, help_text='Only connections that are not healthy.')
    pinned = models.JSONField(default=list, blank=True, help_text='Keys always shown first, in this order.')
    order = models.JSONField(default=list, blank=True, help_text='Preferred order of the other keys.')
    hidden = models.JSONField(default=list, blank=True, help_text='Keys never shown on the strip.')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'integrations_strip_preference'

    def __str__(self):
        return f'Integration strip preferences of {self.user_id}'
