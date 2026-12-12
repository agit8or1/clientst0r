"""Threat intelligence correlation (118.25, spec section 17).

`Advisory` is the local advisory store: install-wide (one MSP per install),
optionally limited to one customer. Advisories are entered by staff,
imported from a CSV / JSON file (docs/threat_exposure/ARCHITECTURE.md
"Threat intelligence") or copied from the asset vulnerability records
Clientst0r already holds (assets.Vulnerability). Nothing is downloaded.

`AdvisoryMatch` is one advisory matched to one inventory item of a customer
(an external service, an asset or an RMM software row), with the status of
section 17, a confidence and the evidence. Matches are derived by
threat_exposure.intel.correlate_org and read by the engine adapter through
inputs.INTEL_SOURCES; a technician may set mitigated, remediated, not
affected, requires verification or confirmed affected by hand (kept until the
detected version changes).
"""
from django.conf import settings
from django.db import models

from ..scoring import constants as C
from .base import CustomerScoped

INTEL_STATUS_CHOICES = (
    (C.INTEL_CONFIRMED_AFFECTED, 'Confirmed affected'),
    (C.INTEL_POTENTIALLY_AFFECTED, 'Potentially affected'),
    (C.INTEL_VERSION_UNKNOWN, 'Version unknown'),
    (C.INTEL_PATCH_STATUS_UNKNOWN, 'Patch status unknown'),
    (C.INTEL_MITIGATED, 'Mitigated'),
    (C.INTEL_REMEDIATED, 'Remediated'),
    (C.INTEL_NOT_AFFECTED, 'Not affected'),
    (C.INTEL_REQUIRES_VERIFICATION, 'Requires verification'),
)
# What a technician may record by hand on a match.
MANUAL_STATUSES = (C.INTEL_CONFIRMED_AFFECTED, C.INTEL_MITIGATED, C.INTEL_REMEDIATED, C.INTEL_NOT_AFFECTED,
                   C.INTEL_REQUIRES_VERIFICATION)
ADVISORY_SEVERITIES = (
    (C.SEVERITY_CRITICAL, 'Critical'), (C.SEVERITY_HIGH, 'High'), (C.SEVERITY_MEDIUM, 'Medium'),
    (C.SEVERITY_LOW, 'Low'),
)
ADVISORY_SOURCES = (
    ('manual', 'Entered by staff'),
    ('import', 'Imported from a file'),
    ('assets_vulnerability', 'Asset vulnerability record'),
)
CONFIDENCE_CHOICES = (('high', 'High'), ('medium', 'Medium'), ('low', 'Low'))
INVENTORY_KINDS = (('service', 'External service'), ('asset', 'Asset'), ('software', 'RMM software inventory'))


class Advisory(models.Model):
    key = models.CharField(max_length=80, unique=True,
                           help_text='Advisory or CVE identifier, e.g. CVE-2026-1234 or a vendor advisory id.')
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    vendor = models.CharField(max_length=120, blank=True,
                              help_text='Empty = any vendor (matched on the product alone, lower confidence).')
    product = models.CharField(max_length=200, help_text='Product name as it appears in the inventory.')
    affected_versions = models.CharField(
        max_length=300, blank=True,
        help_text='Affected version ranges: "*" for every version, ranges separated by ";", constraints '
                  'inside a range by "," (e.g. ">=2.0, <2.17.1; =1.9"). A bare version matches that version '
                  'and its sub-versions.')
    fixed_version = models.CharField(max_length=80, blank=True,
                                     help_text='First fixed version (used when no ranges are given).')
    severity = models.CharField(max_length=10, choices=ADVISORY_SEVERITIES, default=C.SEVERITY_HIGH)
    exploited = models.BooleanField(default=False, help_text='Known to be exploited in the wild.')
    published_on = models.DateField(null=True, blank=True)
    patch_available_on = models.DateField(null=True, blank=True)
    references = models.JSONField(default=list, blank=True, help_text='http(s) links to the advisory.')
    remediation = models.TextField(blank=True)
    source = models.CharField(max_length=24, choices=ADVISORY_SOURCES, default='manual')
    source_ref = models.CharField(max_length=80, blank=True, help_text='The source record (e.g. vulnerability id).')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty = applies to every customer.')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    class Meta:
        ordering = ['-published_on', 'key']
        indexes = [models.Index(fields=['is_active', 'published_on'], name='te_adv_active_pub'),
                   models.Index(fields=['source', 'source_ref'], name='te_adv_source')]

    def __str__(self):
        return f'{self.key} {self.title}'


class AdvisoryMatch(CustomerScoped):
    advisory = models.ForeignKey(Advisory, on_delete=models.CASCADE, related_name='matches')
    match_key = models.CharField(max_length=80, help_text='The inventory item, e.g. service:4:app or software:9.')
    inventory_kind = models.CharField(max_length=10, choices=INVENTORY_KINDS)
    external_service = models.ForeignKey('threat_exposure.ExternalService', on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='+')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    rmm_software_id = models.PositiveBigIntegerField(null=True, blank=True)
    inventory_label = models.CharField(max_length=300)
    vendor_seen = models.CharField(max_length=200, blank=True)
    product_seen = models.CharField(max_length=300, blank=True)
    detected_version = models.CharField(max_length=120, blank=True)
    scope_id = models.CharField(max_length=60, blank=True, help_text='The engine scope (service:N or asset:N).')
    category = models.CharField(max_length=24, default=C.ENDPOINT)
    computed_status = models.CharField(max_length=24, choices=INTEL_STATUS_CHOICES)
    status = models.CharField(max_length=24, choices=INTEL_STATUS_CHOICES, db_index=True,
                              help_text='The computed status, or the status recorded by hand.')
    confidence = models.CharField(max_length=8, choices=CONFIDENCE_CHOICES, default='low')
    evidence = models.TextField(blank=True)
    source = models.CharField(max_length=20, default='documentation',
                              help_text='documentation (Clientst0r records) or rmm (synced inventory).')
    source_synced_at = models.DateTimeField(null=True, blank=True)
    source_connected = models.BooleanField(default=True)
    manual_status = models.CharField(max_length=24, choices=INTEL_STATUS_CHOICES, blank=True)
    manual_note = models.TextField(blank=True)
    manual_version = models.CharField(max_length=120, blank=True,
                                      help_text='The detected version the manual status was recorded for.')
    manual_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='+')
    manual_at = models.DateTimeField(null=True, blank=True)
    finding = models.ForeignKey('threat_exposure.Finding', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_correlated_at = models.DateTimeField(null=True, blank=True)
    is_current = models.BooleanField(default=True, help_text='False once the inventory item no longer matches.')

    class Meta:
        ordering = ['organization', 'advisory', 'match_key']
        indexes = [models.Index(fields=['organization', 'is_current', 'status'], name='te_advm_org_cur_st'),
                   models.Index(fields=['advisory', 'is_current'], name='te_advm_adv_cur')]
        constraints = [models.UniqueConstraint(fields=['organization', 'advisory', 'match_key'],
                                               name='te_advm_unique')]

    def __str__(self):
        return f'{self.advisory.key} @ {self.inventory_label}'

    @property
    def engine_key(self):
        """Dedup key shared with a finding raised from this match (counted once by the engine)."""
        return f'intel:{self.advisory.key}:{self.scope_id or "customer"}'[:200]
