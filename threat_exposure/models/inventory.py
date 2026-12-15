"""Unified technology inventory (Phase 119; tables by 119.2, writers by 119.5,
119.23-119.26; spec sections 6 and 7).

Customer evidence: every row carries the customer (CustomerScoped) and is read
through threat_exposure.access. `InventoryObservation` is one source record's
statement that a product / version is present on an asset or service. It
shares the evidence vocabulary of control observations (EvidenceFields) but
is its own table: a different fact at a much larger volume, which the control
conflict review (adapters.conflicts) must never scan. Append-only: a newer
observation supersedes an older one (`superseded_by`, `is_current`), a
disconnected source never erases history and never implies "not affected".

`AssetIdentity` consolidates one customer asset across sources on strong keys
only (serial, hardware UUID, MAC set, RMM / MDM / Intune ids; never IP address
or hostname alone, never across customers). Unresolved customer ownership goes
to `OwnershipReview`.
"""
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from .base import CustomerScoped, EvidenceFields

OBSERVATION_KINDS = (
    ('os', 'Operating system'), ('software', 'Installed software'), ('firmware', 'Firmware'),
    ('hardware', 'Hardware model'), ('patch_installed', 'Security update installed'),
    ('patch_missing', 'Security update missing'), ('protection', 'Protection product state'),
    ('service', 'Service / application'),
)
VERIFICATION_STATES = (('unverified', 'Unverified'), ('technician_verified', 'Verified by a technician'),
                       ('conflicting', 'Conflicting sources'))
IDENTITY_STATUSES = (('active', 'Active'), ('needs_review', 'Needs review'), ('retired', 'Retired'))
OWNERSHIP_STATUSES = (('open', 'Open'), ('resolved', 'Resolved'), ('ignored', 'Ignored'))
MATCH_BASES = (('exact', 'Catalog match'), ('fuzzy', 'Suggestion only (not confirmed)'),
               ('ambiguous', 'Ambiguous name'), ('unmatched', 'Not in the catalog'))  # 119.5


class AssetIdentity(CustomerScoped):
    display_name = models.CharField(max_length=200)
    primary_asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+', help_text='The documented asset, when there is one.')
    serial_number = models.CharField(max_length=120, blank=True)
    hardware_uuid = models.CharField(max_length=64, blank=True)
    mac_addresses = models.JSONField(default=list, blank=True)
    rmm_device_ids = models.JSONField(default=list, blank=True)
    mdm_device_ids = models.JSONField(default=list, blank=True)
    intune_device_id = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=14, choices=IDENTITY_STATUSES, default='active')
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['organization', 'display_name']
        indexes = [models.Index(fields=['organization', 'serial_number'], name='te_aid_org_serial'),
                   models.Index(fields=['organization', 'hardware_uuid'], name='te_aid_org_uuid')]
        constraints = [models.UniqueConstraint(fields=['organization', 'primary_asset'],
                                               condition=Q(primary_asset__isnull=False),
                                               name='te_aid_org_asset_unique')]

    def __str__(self):
        return self.display_name

    def clean(self):
        self.check_same_customer(primary_asset=self.primary_asset)


class AssetIdentityLink(CustomerScoped):
    """One source record (RMM device, MDM device, asset, ...) of a consolidated identity."""
    identity = models.ForeignKey(AssetIdentity, on_delete=models.CASCADE, related_name='links')
    adapter_key = models.CharField(max_length=60)
    source_content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True,
                                            related_name='+')
    source_object_id = models.PositiveBigIntegerField(null=True, blank=True)
    source = GenericForeignKey('source_content_type', 'source_object_id')
    source_record_id = models.CharField(max_length=200)
    matched_on = models.JSONField(default=list, blank=True, help_text='The strong keys that matched.')
    confidence = models.PositiveSmallIntegerField(default=50)
    is_active = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['identity', 'adapter_key']
        constraints = [models.UniqueConstraint(fields=['organization', 'adapter_key', 'source_record_id'],
                                               name='te_aidl_source_unique')]

    def __str__(self):
        return f'{self.adapter_key}:{self.source_record_id}'

    def clean(self):
        self.check_same_customer(identity=self.identity)


class InventoryObservation(EvidenceFields, CustomerScoped):
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    external_service = models.ForeignKey('threat_exposure.ExternalService', on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='+')
    asset_identity = models.ForeignKey(AssetIdentity, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='observations')
    rmm_device_id = models.CharField(max_length=100, blank=True)
    mdm_device_id = models.CharField(max_length=100, blank=True)
    subject_label = models.CharField(max_length=200, blank=True,
                                     help_text='What it was observed on, when no record links (e.g. a cloud app).')
    product = models.ForeignKey('threat_exposure.Product', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+', help_text='Empty until the catalog identifies it.')
    edition = models.ForeignKey('threat_exposure.ProductEdition', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    kind = models.CharField(max_length=16, choices=OBSERVATION_KINDS)
    # As reported by the source (redacted and truncated by the writer).
    vendor_reported = models.CharField(max_length=200, blank=True)
    product_reported = models.CharField(max_length=300, blank=True)
    version_reported = models.CharField(max_length=120, blank=True)
    normalized_version = models.CharField(max_length=120, blank=True)
    edition_reported = models.CharField(max_length=120, blank=True)
    build = models.CharField(max_length=120, blank=True)
    source_content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True,
                                            related_name='+', help_text='The source connection (generic).')
    source_object_id = models.PositiveBigIntegerField(null=True, blank=True)
    source_connection = GenericForeignKey('source_content_type', 'source_object_id')
    source_record_id = models.CharField(max_length=200, blank=True)
    fingerprint = models.CharField(max_length=64, blank=True,
                                   help_text='Writer key of this fact inside the source record (idempotent upsert).')
    # Audit 2026-12-15: the SHA-1 fingerprint this row carried before it was re-keyed to SHA-256 (rollback path;
    # cleared by `threat_intel_inventory_rekey --finalise`). Nullable without a default: on SQLite the column is
    # added with ALTER TABLE ADD COLUMN, without copying the table.
    legacy_fingerprint = models.CharField(max_length=64, null=True, blank=True, editable=False,
                                          help_text='Earlier SHA-1 fingerprint, kept until the re-keying is final.')
    verification = models.CharField(max_length=20, choices=VERIFICATION_STATES, default='unverified')
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    verified_at = models.DateTimeField(null=True, blank=True)
    is_current = models.BooleanField(default=True)
    # 119.5: how the catalog identified the product ('exact' = deterministic catalog match; a fuzzy suggestion or
    # an ambiguous name never sets `product`) and the source connection as people know it.
    match_basis = models.CharField(max_length=12, choices=MATCH_BASES, blank=True)
    source_label = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['-observed_at', '-pk']
        indexes = [
            models.Index(fields=['organization', 'product', 'is_current'], name='te_invobs_org_prod_cur'),
            models.Index(fields=['product', 'is_current'], name='te_invobs_prod_cur'),
            models.Index(fields=['organization', 'asset', 'is_current'], name='te_invobs_org_asset_cur'),
            models.Index(fields=['organization', 'adapter_key', 'source_record_id'], name='te_invobs_source'),
            models.Index(fields=['organization', 'is_current', 'fresh_until'], name='te_invobs_freshness'),
            models.Index(fields=['product', 'normalized_version'], name='te_invobs_prod_ver'),
        ]
        constraints = [models.UniqueConstraint(
            fields=['organization', 'adapter_key', 'source_record_id', 'kind', 'fingerprint'],
            condition=Q(is_current=True) & ~Q(source_record_id=''), name='te_invobs_current_unique')]

    def __str__(self):
        return f'{self.product_reported} {self.version_reported}'.strip()

    def clean(self):
        self.check_same_customer(asset=self.asset, external_service=self.external_service,
                                 asset_identity=self.asset_identity)
        if not (self.asset_id or self.external_service_id or self.asset_identity_id or self.rmm_device_id
                or self.mdm_device_id or self.subject_label):
            raise ValidationError('An observation must name the asset, service or device it was observed on.')


class OwnershipReview(CustomerScoped):
    """A source record whose customer could not be resolved (spec 7). The
    customer is empty while open; nothing is matched for it until resolved."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty while the owner is unresolved.')
    adapter_key = models.CharField(max_length=60)
    source_content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True,
                                            related_name='+')
    source_object_id = models.PositiveBigIntegerField(null=True, blank=True)
    source_record_id = models.CharField(max_length=200)
    device_label = models.CharField(max_length=200, blank=True)
    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=8, choices=OWNERSHIP_STATUSES, default='open', db_index=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['status', '-created_at']
        constraints = [models.UniqueConstraint(fields=['adapter_key', 'source_record_id'],
                                               condition=Q(status='open'), name='te_ownrev_open_unique')]

    def __str__(self):
        return f'{self.adapter_key}:{self.source_record_id}'
