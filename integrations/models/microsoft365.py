"""Microsoft 365 connections, document grants, allowed locations, linked cloud documents and edit sessions.

integrations.models.microsoft365: moved verbatim from integrations/models.py (roadmap 153.71).
"""
import uuid
from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
from core.models import Organization, BaseModel
from core.utils import OrganizationManager
from vault.secret_fields import EncryptedTextField, SealedTextField
from core.deletion import CASCADE_CHECKED
from ..portal_links import portal_url_field
from .connections import ConnectionOwnership, OWNER_HELP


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

    # -- Tenant inventory and administration (109.1-109.3) ----------------
    dormant_days = models.PositiveIntegerField(
        default=90, help_text='Tenant inventory: an enabled account with no sign-in for this many days is '
                              'reported as dormant.')
    default_usage_location = models.CharField(
        max_length=2, blank=True, help_text='Two-letter country code proposed for new users (licences need it).')
    # Administrative (write) access uses a SEPARATE app registration with its
    # own application permissions, stored sealed here and never used for the
    # read sync above. Off until an administrator enables it.
    admin_enabled = models.BooleanField(
        default=False, help_text='Allow approved provisioning proposals to write to this tenant.')
    admin_credentials = SealedTextField(blank=True, help_text='Sealed JSON: client_id, client_secret, tenant_id '
                                                              'of the separate administrative app registration')
    admin_credentials_updated_at = models.DateTimeField(null=True, blank=True)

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

    def set_admin_credentials(self, credentials_dict):
        self.admin_credentials = self._meta.get_field('admin_credentials').seal_json(credentials_dict or {})
        self.admin_credentials_updated_at = timezone.now()

    def get_admin_credentials(self):
        if not self.admin_credentials:
            return {}
        return self._meta.get_field('admin_credentials').unseal_json(self.admin_credentials) or {}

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
