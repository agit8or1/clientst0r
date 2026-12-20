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

Phase 119 (119.2) extends the store without a second one:

* `Threat` groups the advisories that describe the same CVE or non-CVE threat
  (one row per CVE id, else `TI-<uuid>`), holding the merged facts (CVSS,
  EPSS, KEV, exploitation); 119.9 merges sources into it.
* `Advisory` gains its source (`intel_source`, `source_advisory_id`), revision,
  status, CVE ids and CVSS. The global uniqueness of `key` is dropped: local
  rows (manual, import, asset vulnerability; no `intel_source`) keep one key
  namespace as before, feed rows are unique per (source, source advisory id).
* `AdvisoryAffected` (one advisory, many products) and `AdvisoryRevision`
  (material-change history).
* `AdvisoryMatch` is keyed by threat (organization, threat, match_key), so two
  feeds describing one CVE never double-count; `advisory` stays as the
  advisory that produced the match.
* `ThreatTriage`: follow / acknowledge / assign / investigate / bookmark /
  dismiss by a user or team, for every customer or one.
"""
import re
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from ..scoring import constants as C
from ..vocab import INTEL_WITHDRAWN
from .base import CustomerScoped
from core.deletion import CASCADE_CHECKED

INTEL_STATUS_CHOICES = (
    (C.INTEL_CONFIRMED_AFFECTED, 'Confirmed affected'),
    (C.INTEL_POTENTIALLY_AFFECTED, 'Potentially affected'),
    (C.INTEL_VERSION_UNKNOWN, 'Version unknown'),
    (C.INTEL_PATCH_STATUS_UNKNOWN, 'Patch status unknown'),
    (C.INTEL_MITIGATED, 'Mitigated'),
    (C.INTEL_REMEDIATED, 'Remediated'),
    (C.INTEL_NOT_AFFECTED, 'Not affected'),
    (C.INTEL_REQUIRES_VERIFICATION, 'Requires verification'),
    (INTEL_WITHDRAWN, 'Withdrawn (threat rejected or withdrawn)'),  # 119.9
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
    ('feed', 'Intelligence feed'),  # 119.2: rows with intel_source set
)
CVE_RE = re.compile(r'^CVE-\d{4}-\d{4,}$')
THREAT_KINDS = (
    ('vulnerability', 'Vulnerability'), ('campaign', 'Attack campaign'), ('phishing', 'Phishing campaign'),
    ('bec', 'Business email compromise'), ('identity', 'Identity attack'), ('supply_chain', 'Supply chain'),
    ('vendor_compromise', 'Vendor compromise'), ('rmm_compromise', 'RMM / remote tool compromise'),
    ('cloud_incident', 'Cloud service incident'), ('vendor_breach', 'Vendor breach'),
    ('auth_provider_incident', 'Authentication provider incident'),
    ('browser_extension', 'Malicious browser extension'), ('eol', 'End of life'),
    ('update_withdrawn', 'Update withdrawn'), ('update_defective', 'Defective update'),
    ('config_recommendation', 'Configuration recommendation'), ('industry', 'Industry-targeted threat'),
    ('regional', 'Regional threat'), ('outage', 'Service outage'),
)
EXPLOITATION_STATUSES = (
    ('unknown', 'Unknown'), ('none', 'No known exploitation'), ('poc', 'Public proof of concept'),
    ('active', 'Exploited in the wild'), ('widespread', 'Widespread exploitation'),
)
KEV_RANSOMWARE = (('', 'Not stated'), ('known', 'Known ransomware use'), ('unknown', 'Unknown'))
ADVISORY_STATUSES = (('published', 'Published'), ('revised', 'Revised'), ('rejected', 'Rejected'),
                     ('withdrawn', 'Withdrawn'))
# 119.2: how a match was made (spec 10). Only deterministic bases can confirm.
MATCH_BASES = (
    ('exact', 'Exact catalog product'), ('family', 'Product family'), ('range', 'Version range'),
    ('hardware', 'Hardware model'), ('firmware', 'Firmware version'), ('component', 'Component'),
    ('configuration', 'Configuration prerequisite'), ('fuzzy', 'Name similarity (never confirms)'),
    ('ai_suggested', 'AI suggestion (OPTIONAL AI; never confirms)'),
    # 119.10: non-CVE threats correlated by the customer's industry or region (never a product match).
    ('industry', 'Customer industry'), ('region', 'Customer region'),
    # 119.23: an open vulnerability scanner finding naming the CVE (potentially affected at most).
    ('scanner', 'Vulnerability scanner finding'),
)
NON_CONFIRMING_BASES = frozenset({'fuzzy', 'ai_suggested'})
EVIDENCE_STATES = (('sufficient', 'Sufficient evidence'), ('insufficient', 'Insufficient evidence'),
                   ('conflicting', 'Conflicting evidence'), ('stale', 'Stale evidence'))
EXPOSURE_CHOICES = (('unknown', 'Unknown'), ('internet_facing', 'Internet-facing'),
                    ('restricted', 'Restricted access'), ('internal', 'Internal only'))
TRIAGE_ACTIONS = (('follow', 'Follow'), ('acknowledge', 'Acknowledge'), ('assign', 'Assign'),
                  ('investigating', 'Investigating'), ('bookmark', 'Bookmark'), ('dismiss', 'Dismiss'))


class Threat(models.Model):
    """One CVE or non-CVE threat; groups the source advisories describing it
    (behaviour: 119.9 merge, 119.8 non-CVE records). Install-wide."""
    canonical_key = models.CharField(max_length=80, unique=True,
                                     help_text='CVE id, else TI-<uuid> for a non-CVE threat.')
    kind = models.CharField(max_length=24, choices=THREAT_KINDS, default='vulnerability')
    title = models.CharField(max_length=300, blank=True)
    summary = models.TextField(blank=True)
    severity = models.CharField(max_length=10, choices=ADVISORY_SEVERITIES, blank=True)
    cvss_score = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    cvss_version = models.CharField(max_length=8, blank=True)
    cvss_vector = models.CharField(max_length=200, blank=True)
    epss_probability = models.FloatField(null=True, blank=True)
    epss_percentile = models.FloatField(null=True, blank=True)
    epss_date = models.DateField(null=True, blank=True)
    kev_listed = models.BooleanField(default=False)
    kev_date_added = models.DateField(null=True, blank=True)
    kev_due_date = models.DateField(null=True, blank=True)
    kev_ransomware = models.CharField(max_length=8, choices=KEV_RANSOMWARE, blank=True)
    exploitation_status = models.CharField(max_length=12, choices=EXPLOITATION_STATUSES, default='unknown')
    exploitation_at = models.DateTimeField(null=True, blank=True)
    patch_available = models.BooleanField(null=True, blank=True, help_text='Empty = not known.')
    # 119.6: SSVC decision points (CISA Vulnrichment) and CWE ids, merged from the sources.
    ssvc_automatable = models.CharField(max_length=4, blank=True, choices=(('yes', 'Yes'), ('no', 'No')),
                                        help_text='SSVC Automatable; empty = not stated by any source.')
    ssvc_technical_impact = models.CharField(max_length=8, blank=True,
                                             choices=(('partial', 'Partial'), ('total', 'Total')),
                                             help_text='SSVC Technical Impact; empty = not stated by any source.')
    cwe_ids = models.JSONField(default=list, blank=True, help_text='CWE ids, e.g. ["CWE-79"].')
    rejected = models.BooleanField(default=False)
    withdrawn = models.BooleanField(default=False)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_material_change_at = models.DateTimeField(null=True, blank=True)
    industries = models.JSONField(default=list, blank=True)
    regions = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    # 119.9: merged facts keep their origin; a no-CVE threat merged into a CVE threat is kept, pointing at it.
    aliases = models.JSONField(default=list, blank=True,
                               help_text='Every other advisory identifier of the threat (GHSA, vendor ids).')
    provenance = models.JSONField(
        default=dict, blank=True,
        help_text='{field: {"source", "advisory", "value"}} for each effective field, plus "alternatives" '
                  '(other sources\' values shown alongside) and "sources".')
    merged_into = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='merged_from',
                                    help_text='Set when this no-CVE threat was merged into a CVE threat.')

    class Meta:
        ordering = ['-last_material_change_at', 'canonical_key']
        indexes = [models.Index(fields=['kind', '-last_material_change_at'], name='te_threat_kind_change'),
                   models.Index(fields=['kev_listed', '-kev_date_added'], name='te_threat_kev'),
                   models.Index(fields=['severity'], name='te_threat_severity'),
                   models.Index(fields=['-epss_probability'], name='te_threat_epss')]
        constraints = [
            models.CheckConstraint(condition=Q(epss_probability__isnull=True)
                                   | Q(epss_probability__gte=0, epss_probability__lte=1),
                                   name='te_threat_epss_range'),
            models.CheckConstraint(condition=Q(cvss_score__isnull=True) | Q(cvss_score__gte=0, cvss_score__lte=10),
                                   name='te_threat_cvss_range'),
        ]

    def __str__(self):
        return f'{self.canonical_key} {self.title}'.strip()

    @staticmethod
    def key_for(advisory_key):
        """The canonical key of an advisory key: the CVE id itself, else None
        (a non-CVE advisory gets its own TI-<uuid> threat until 119.9 merges)."""
        key = (advisory_key or '').strip().upper()
        return key if CVE_RE.match(key) else None

    @classmethod
    def ensure_for_advisory(cls, advisory):
        """The advisory's threat, created when missing (119.2 keeps every
        advisory grouped so matches can be keyed by threat; 119.9 merges)."""
        if advisory.threat_id:
            return advisory.threat
        key = cls.key_for(advisory.key)
        defaults = {'title': (advisory.title or '')[:300], 'severity': advisory.severity or '',
                    'exploitation_status': 'active' if advisory.exploited else 'unknown'}
        if key:
            threat, _ = cls.objects.get_or_create(canonical_key=key, defaults=defaults)
        else:
            threat = cls.objects.create(canonical_key=f'TI-{uuid.uuid4()}', kind='vulnerability', **defaults)
        advisory.threat = threat
        return threat
CONFIDENCE_CHOICES = (('high', 'High'), ('medium', 'Medium'), ('low', 'Low'))
INVENTORY_KINDS = (('service', 'External service'), ('asset', 'Asset'), ('software', 'RMM software inventory'),
                   # 119.10: a technology inventory observation (119.5) or the customer itself (industry / region).
                   ('inventory', 'Technology inventory'), ('customer', 'Customer profile'))
# 119.9: how an affected product was identified in the catalog (AdvisoryAffected.resolution).
AFFECTED_RESOLUTIONS = (('exact', 'Catalog product'), ('fuzzy', 'Suggestion only'), ('ambiguous', 'Ambiguous name'),
                        ('unmatched', 'Not in the catalog'))


class Advisory(models.Model):
    # 119.2: no longer unique on its own; see Meta.constraints.
    key = models.CharField(max_length=160,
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
    # 119.2: multi-source advisories (behaviour: 119.9).
    threat = models.ForeignKey(Threat, on_delete=models.SET_NULL, null=True, blank=True, related_name='advisories')
    intel_source = models.ForeignKey('threat_exposure.IntelSource', on_delete=models.PROTECT, null=True,
                                     blank=True, related_name='advisories',
                                     help_text='The feed it came from; empty for manual, import and asset rows.')
    source_advisory_id = models.CharField(max_length=200, blank=True,
                                          help_text='The record id at the source (feed rows).')
    revision = models.CharField(max_length=40, blank=True)
    status = models.CharField(max_length=10, choices=ADVISORY_STATUSES, default='published')
    cve_ids = models.JSONField(default=list, blank=True, help_text='Every CVE the advisory describes.')
    cvss_score = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    cvss_version = models.CharField(max_length=8, blank=True)
    cvss_vector = models.CharField(max_length=200, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    modified_at = models.DateTimeField(null=True, blank=True)
    raw_ref = models.URLField(max_length=1000, blank=True, help_text='URL of the source record (never its body).')
    # 119.9: the vendor's recommended mitigations as a list (never treated as a remediation by 119.10).
    mitigations = models.JSONField(default=list, blank=True, help_text='Vendor-recommended mitigations (text).')
    # 119.9: an advisory naming several CVEs links to every one of their threats (`threat` is the first);
    # source-level facts and the change-detection state written by intel.store.ingest.
    threats = models.ManyToManyField(Threat, blank=True, related_name='linked_advisories',
                                     help_text='Every threat (CVE) the advisory describes; `threat` is the first.')
    aliases = models.JSONField(default=list, blank=True, help_text='Other identifiers of the same advisory.')
    signals = models.JSONField(
        default=dict, blank=True,
        help_text="This source's threat facts: kev_listed, kev_date_added, kev_due_date, kev_ransomware, "
                  'epss_probability, epss_percentile, epss_date, exploitation_status, exploitation_at, '
                  'patch_available.')
    material_state = models.JSONField(default=dict, blank=True,
                                      help_text='Material fields at the last ingest (the revision baseline).')
    content_hash = models.CharField(max_length=64, blank=True,
                                    help_text='Hash of the normalized record; unchanged = only last seen moves.')
    last_seen_at = models.DateTimeField(null=True, blank=True, help_text='Last time a feed delivered it.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    class Meta:
        ordering = ['-published_on', 'key']
        indexes = [models.Index(fields=['is_active', 'published_on'], name='te_adv_active_pub'),
                   models.Index(fields=['source', 'source_ref'], name='te_adv_source'),
                   models.Index(fields=['threat', 'is_active'], name='te_adv_threat'),
                   models.Index(fields=['intel_source', '-modified_at'], name='te_adv_src_modified'),
                   models.Index(fields=['key'], name='te_adv_key'),
                   models.Index(fields=['source_advisory_id'], name='te_adv_src_record')]  # 119.9 alias dedup
        constraints = [
            # Local rows (manual, import, asset vulnerability) keep one key namespace (118.25 behaviour).
            models.UniqueConstraint(fields=['key'], condition=Q(intel_source__isnull=True),
                                    name='te_adv_local_key_unique',
                                    violation_error_message='An advisory with this key already exists.'),
            models.UniqueConstraint(fields=['intel_source', 'source_advisory_id'],
                                    condition=Q(intel_source__isnull=False), name='te_adv_source_record_unique'),
            models.CheckConstraint(condition=Q(intel_source__isnull=True) | ~Q(source_advisory_id=''),
                                   name='te_adv_feed_needs_record_id'),
        ]

    def __str__(self):
        return f'{self.key} {self.title}'

    def save(self, *args, **kwargs):
        # 119.2: every advisory belongs to a threat, so matches can be keyed by threat.
        if self.threat_id is None:
            Threat.ensure_for_advisory(self)
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = set(kwargs['update_fields']) | {'threat'}
        super().save(*args, **kwargs)


class AdvisoryAffected(models.Model):
    """One affected product of an advisory (one advisory, many products;
    119.9 fills it, 119.10 matches on `product`)."""
    # related_name 'affected_products': 'affected' is a count annotation in views_intel.
    advisory = models.ForeignKey(Advisory, on_delete=models.CASCADE, related_name='affected_products')
    product = models.ForeignKey('threat_exposure.Product', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+', help_text='Empty until normalized by the catalog.')
    vendor_text = models.CharField(max_length=200, blank=True)
    product_text = models.CharField(max_length=300, blank=True)
    cpe = models.CharField(max_length=500, blank=True)
    purl = models.CharField(max_length=500, blank=True)
    version_ranges = models.JSONField(
        default=list, blank=True,
        help_text='[{"scheme": "semver", "introduced": "2.0", "fixed": "2.17.1", "last_affected": "", '
                  '"limit": ""}]')
    fixed_versions = models.JSONField(default=list, blank=True)
    affected_components = models.JSONField(default=list, blank=True)
    configuration_prerequisites = models.JSONField(default=list, blank=True)
    platform = models.CharField(max_length=120, blank=True)
    # 119.9: applicable security updates (KB / vendor update ids; an installed update or one superseding it is
    # the fix, 119.3 supersedence) and the catalog resolution of the product (intel.affected.resolve_pending).
    security_updates = models.JSONField(default=list, blank=True, help_text='KB or vendor update ids that fix it.')
    match_key = models.CharField(max_length=300, blank=True,
                                 help_text='Normalized product name (unresolved products are matched on it).')
    resolution = models.CharField(max_length=10, choices=AFFECTED_RESOLUTIONS, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['advisory', 'pk']
        indexes = [models.Index(fields=['product'], name='te_advaff_product'),
                   models.Index(fields=['advisory'], name='te_advaff_advisory'),
                   models.Index(fields=['match_key'], name='te_advaff_match_key'),
                   models.Index(fields=['resolved_at'], name='te_advaff_resolved')]

    def __str__(self):
        return f'{self.advisory_id}: {self.vendor_text} {self.product_text}'.strip()


class AdvisoryRevision(models.Model):
    """Auditable history of material changes (spec 9; 119.9)."""
    advisory = models.ForeignKey(Advisory, on_delete=models.CASCADE, related_name='revisions')
    revision = models.CharField(max_length=40, blank=True)
    changes = models.JSONField(default=dict, blank=True, help_text='{field: [before, after]} of material fields.')
    is_material = models.BooleanField(default=True)
    at = models.DateTimeField()
    fetch_run = models.ForeignKey('threat_exposure.IntelFetchRun', on_delete=models.SET_NULL, null=True,
                                  blank=True, related_name='+')

    class Meta:
        ordering = ['-at', '-pk']
        indexes = [models.Index(fields=['advisory', '-at'], name='te_advrev_adv_time'),
                   models.Index(fields=['at'], name='te_advrev_at')]  # 119.29 retention

    def __str__(self):
        return f'{self.advisory_id} {self.revision or self.at}'


class AdvisoryMatch(CustomerScoped):
    advisory = models.ForeignKey(Advisory, on_delete=models.CASCADE, related_name='matches')
    match_key = models.CharField(max_length=80, help_text='The inventory item, e.g. service:4:app or software:9.')
    legacy_match_key = models.CharField(max_length=80, null=True, blank=True, editable=False,
                                        help_text='Earlier SHA-1 inventory key (inv:...), kept until the re-keying '
                                                  'is final (audit 2026-12-15).')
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
    # 119.2: keyed by threat (two feeds for one CVE never double-count); behaviour: 119.10.
    threat = models.ForeignKey(Threat, on_delete=models.CASCADE, related_name='matches')
    product = models.ForeignKey('threat_exposure.Product', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    match_basis = models.CharField(max_length=14, choices=MATCH_BASES, blank=True,
                                   help_text='Empty for 118.25 name matches.')
    evidence_state = models.CharField(max_length=12, choices=EVIDENCE_STATES, blank=True)
    inventory_observations = models.ManyToManyField('threat_exposure.InventoryObservation', blank=True,
                                                    related_name='matches')
    explanation = models.JSONField(default=list, blank=True,
                                   help_text='[{"text": "...", "url": "..."}] lines of "why flagged".')
    exposure = models.CharField(max_length=16, choices=EXPOSURE_CHOICES, default='unknown')
    safeguards = models.JSONField(default=list, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    dismissed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    dismissed_reason = models.TextField(blank=True)

    class Meta:
        ordering = ['organization', 'advisory', 'match_key']
        indexes = [models.Index(fields=['organization', 'is_current', 'status'], name='te_advm_org_cur_st'),
                   models.Index(fields=['advisory', 'is_current'], name='te_advm_adv_cur'),
                   models.Index(fields=['threat', 'is_current'], name='te_advm_threat_cur'),
                   models.Index(fields=['product', 'is_current'], name='te_advm_product_cur')]
        constraints = [models.UniqueConstraint(fields=['organization', 'threat', 'match_key'],
                                               name='te_advm_threat_unique')]

    def __str__(self):
        return f'{self.advisory.key} @ {self.inventory_label}'

    def save(self, *args, **kwargs):
        # 119.2: the threat follows the advisory unless set.
        if self.threat_id is None and self.advisory_id is not None:
            adv = self.advisory
            if adv.threat_id is None:
                adv.save(update_fields=['threat'])
            self.threat_id = adv.threat_id
        super().save(*args, **kwargs)

    def clean(self):
        if self.status == C.INTEL_CONFIRMED_AFFECTED and self.match_basis in NON_CONFIRMING_BASES \
                and self.manual_status != C.INTEL_CONFIRMED_AFFECTED:
            raise ValidationError({'match_basis': 'A fuzzy or AI match cannot confirm a customer is affected.'})

    @property
    def engine_key(self):
        """Dedup key shared with a finding raised from this match (counted once by the engine)."""
        # 119.11: a CVE threat is keyed by its CVE, so two feeds (or a feed and a local advisory) describing it
        # share one key; other threats keep the advisory key (118.25 findings keep matching).
        threat = self.threat if self.threat_id else None
        key = threat.canonical_key if threat is not None and CVE_RE.match(threat.canonical_key) else self.advisory.key
        return f'intel:{key}:{self.scope_id or "customer"}'[:200]


class ThreatTriage(CustomerScoped):
    """A user's or team's action on a threat (119.14): for every customer
    (organization empty) or for one customer."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty = every customer (install-wide action).')
    threat = models.ForeignKey(Threat, on_delete=models.CASCADE, related_name='triage')
    action = models.CharField(max_length=14, choices=TRIAGE_ACTIONS)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=CASCADE_CHECKED, null=True, blank=True,
                             related_name='+')
    team = models.ForeignKey('tech_access.TechnicianGroup', on_delete=CASCADE_CHECKED, null=True, blank=True,
                             related_name='+')
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    reason = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopen_reason = models.CharField(max_length=300, blank=True,
                                     help_text='e.g. a material change of the threat reopened a dismissal.')

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['threat', 'action', 'is_active'], name='te_triage_threat'),
                   models.Index(fields=['user', 'action', 'is_active'], name='te_triage_user')]
        constraints = [
            models.CheckConstraint(condition=Q(user__isnull=False) | Q(team__isnull=False),
                                   name='te_triage_user_or_team'),
            models.CheckConstraint(condition=~Q(action='assign') | Q(assigned_to__isnull=False),
                                   name='te_triage_assign_needs_assignee'),
        ]

    def __str__(self):
        return f'{self.action} {self.threat_id}'

    def clean(self):
        if self.action == 'dismiss' and not (self.reason or '').strip():
            raise ValidationError({'reason': 'A dismissal needs a reason.'})
