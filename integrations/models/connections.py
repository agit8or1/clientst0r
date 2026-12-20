"""Connection ownership, PSA connections, external object maps and the PSA companies, contacts and tickets they sync.

integrations.models.connections: moved verbatim from integrations/models.py (roadmap 153.71).
"""
from django.db import models
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from core.models import Organization, BaseModel
from core.utils import OrganizationManager
from vault.secret_fields import SealedTextField
from ..portal_links import portal_url_field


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
