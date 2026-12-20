"""UniFi, Omada and Grandstream connections.

integrations.models.network: moved verbatim from integrations/models.py (roadmap 153.71).
"""
from django.db import models
from core.models import Organization, BaseModel
from core.utils import OrganizationManager
from vault.secret_fields import SealedTextField
from ..portal_links import portal_url_field
from .connections import ConnectionOwnership, OWNER_HELP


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
