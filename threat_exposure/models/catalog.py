"""Normalized technology catalog (Phase 119; tables by 119.2, behaviour by
119.3, spec section 7).

Install-wide reference data (no customer): manufacturers and products with
their aliases, identifiers (CPE 2.3, package URL, SWID, vendor ids), editions,
version scheme and lifecycle dates, patch supersedence, and the review queue
of product strings the catalog could not identify. Customer evidence points
at a Product (InventoryObservation.product, AdvisoryMatch.product); matching
runs on indexed product ids, never on free text (spec section 24).

Only a catalog match can confirm that a customer is affected (PROGRAM 1.3,
"Deterministic confirmation"); alias kinds are deliberately limited to exact,
normalized and token patterns (no regular expressions from administrators).
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

PRODUCT_KINDS = (
    ('os', 'Operating system'), ('application', 'Application'), ('firmware', 'Firmware'),
    ('hardware', 'Hardware'), ('service', 'Service'), ('package', 'Software package'),
)
# Version comparison schemes (119.3 implements each; owner decision 1: no new dependency).
VERSION_SCHEMES = (
    ('generic', 'Generic (numeric and word tokens)'), ('semver', 'Semantic versioning'),
    ('dotted', 'Dotted numeric'), ('pep440', 'Python (PEP 440)'), ('rpm', 'RPM-like (epoch:version-release)'),
    ('debian', 'Debian'), ('windows_build', 'Windows build (major.minor.build.revision)'),
    ('vendor', 'Vendor-specific (see the product note)'),
)
# 119.3: vendor schemes implemented by threat_exposure.catalog.versions (kept in step by a test).
VENDOR_VERSION_SCHEMES = (
    ('fortios', 'Fortinet FortiOS (7.2.5 build 1517)'),
    ('cisco_ios', 'Cisco IOS (15.2(4)M7) and IOS XE (17.9.4a)'),
    ('junos', 'Juniper Junos OS (21.4R3-S5)'),
    ('panos', 'Palo Alto Networks PAN-OS (10.2.4-h4)'),
)
ALIAS_PATTERN_KINDS = (
    ('exact', 'Exact text'), ('normalized', 'Normalized text (case, punctuation and spacing ignored)'),
    ('token', 'All tokens present (no regular expressions)'),
)
IDENTIFIER_KINDS = (('cpe23', 'CPE 2.3'), ('purl', 'Package URL'), ('swid', 'SWID tag'),
                    ('vendor_id', 'Vendor product id'))
CATALOG_ORIGINS = (('builtin', 'Built-in seed'), ('admin', 'Administrator'), ('feed', 'Intelligence feed'),
                   ('review', 'Review queue decision'), ('import', 'Import'))
UNMATCHED_STATUSES = (('open', 'Open'), ('mapped', 'Mapped to a product'), ('ignored', 'Ignored'))


class _Stamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Manufacturer(_Stamped):
    name = models.CharField(max_length=160)
    normalized_name = models.CharField(max_length=160, unique=True,
                                       help_text='Lower-case, punctuation-free key (119.3 normalizer).')
    website = models.URLField(max_length=300, blank=True)
    origin = models.CharField(max_length=10, choices=CATALOG_ORIGINS, default='admin')
    is_active = models.BooleanField(default=True)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ManufacturerAlias(_Stamped):
    manufacturer = models.ForeignKey(Manufacturer, on_delete=models.CASCADE, related_name='aliases')
    alias = models.CharField(max_length=160)
    normalized_alias = models.CharField(max_length=160, unique=True)
    origin = models.CharField(max_length=10, choices=CATALOG_ORIGINS, default='admin')

    class Meta:
        ordering = ['normalized_alias']

    def __str__(self):
        return f'{self.alias} -> {self.manufacturer_id}'


class Product(_Stamped):
    manufacturer = models.ForeignKey(Manufacturer, on_delete=models.PROTECT, related_name='products')
    name = models.CharField(max_length=200)
    normalized_name = models.CharField(max_length=200)
    family = models.CharField(max_length=160, blank=True, help_text='Product family, e.g. "Windows Server".')
    parent = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='children',
                               help_text='Family product this one belongs to (family matches, spec 10).')
    kind = models.CharField(max_length=12, choices=PRODUCT_KINDS, default='application')
    version_scheme = models.CharField(max_length=16, choices=VERSION_SCHEMES, default='generic')
    # 119.3: which vendor scheme `version_scheme='vendor'` uses (catalog.versions.VENDOR_SCHEMES).
    vendor_scheme = models.CharField(max_length=16, choices=VENDOR_VERSION_SCHEMES, blank=True)
    # Lifecycle (spec 7). Asset-level EOL dates stay on assets.Asset / hardware.EquipmentModel.
    released_on = models.DateField(null=True, blank=True)
    end_of_mainstream_support = models.DateField(null=True, blank=True)
    end_of_security_support = models.DateField(null=True, blank=True)
    end_of_life = models.DateField(null=True, blank=True)
    lifecycle_source = models.CharField(max_length=200, blank=True)
    lifecycle_checked_at = models.DateTimeField(null=True, blank=True)
    backports_fixes = models.BooleanField(
        default=False, help_text='The vendor backports security fixes (a version number alone may not show a fix).')
    origin = models.CharField(max_length=10, choices=CATALOG_ORIGINS, default='admin')
    is_active = models.BooleanField(default=True)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ['manufacturer__name', 'name']
        constraints = [models.UniqueConstraint(fields=['manufacturer', 'normalized_name'],
                                               name='te_prod_mfr_name_unique')]
        indexes = [models.Index(fields=['normalized_name'], name='te_prod_norm'),
                   models.Index(fields=['kind', 'is_active'], name='te_prod_kind_active'),
                   models.Index(fields=['end_of_security_support'], name='te_prod_eos')]

    def __str__(self):
        return self.name

    def clean(self):
        if self.parent_id and self.parent_id == self.pk:
            raise ValidationError({'parent': 'A product cannot be its own family.'})
        if self.version_scheme == 'vendor' and not self.vendor_scheme:
            raise ValidationError({'vendor_scheme': 'Choose the vendor version scheme.'})


class ProductAlias(_Stamped):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='aliases')
    pattern_kind = models.CharField(max_length=10, choices=ALIAS_PATTERN_KINDS, default='normalized')
    pattern = models.CharField(max_length=300)
    normalized_pattern = models.CharField(max_length=300)
    manufacturer_hint = models.ForeignKey(Manufacturer, on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='+', help_text='Only when the reported vendor is this one.')
    priority = models.SmallIntegerField(default=0, help_text='Higher wins when two aliases match.')
    origin = models.CharField(max_length=10, choices=CATALOG_ORIGINS, default='admin')

    class Meta:
        ordering = ['-priority', 'normalized_pattern']
        constraints = [models.UniqueConstraint(fields=['pattern_kind', 'normalized_pattern', 'product'],
                                               name='te_palias_unique')]
        indexes = [models.Index(fields=['pattern_kind', 'normalized_pattern'], name='te_palias_lookup')]

    def __str__(self):
        return self.pattern


class ProductIdentifier(_Stamped):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='identifiers')
    kind = models.CharField(max_length=10, choices=IDENTIFIER_KINDS)
    value = models.CharField(max_length=500, help_text='CPE 2.3 string or package URL without version.')
    origin = models.CharField(max_length=10, choices=CATALOG_ORIGINS, default='admin')

    class Meta:
        ordering = ['kind', 'value']
        constraints = [models.UniqueConstraint(fields=['kind', 'value'], name='te_pident_unique')]

    def __str__(self):
        return f'{self.kind}:{self.value}'


class ProductEdition(_Stamped):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='editions')
    name = models.CharField(max_length=120)
    normalized_name = models.CharField(max_length=120)

    class Meta:
        ordering = ['product', 'name']
        constraints = [models.UniqueConstraint(fields=['product', 'normalized_name'], name='te_pedition_unique')]

    def __str__(self):
        return self.name


class PatchSupersedence(_Stamped):
    """Update `update_id` supersedes `supersedes_id` (e.g. a cumulative KB): an
    installed newer update counts as the older fix (119.10)."""
    product = models.ForeignKey(Product, on_delete=models.CASCADE, null=True, blank=True,
                                related_name='supersedence')
    update_id = models.CharField(max_length=80, help_text='KB number or vendor update id.')
    supersedes_id = models.CharField(max_length=80)
    released_on = models.DateField(null=True, blank=True)
    origin = models.CharField(max_length=10, choices=CATALOG_ORIGINS, default='feed')
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['update_id']
        constraints = [
            models.UniqueConstraint(fields=['product', 'update_id', 'supersedes_id'], name='te_psup_unique'),
            models.CheckConstraint(condition=~Q(update_id=models.F('supersedes_id')), name='te_psup_not_self'),
        ]
        indexes = [models.Index(fields=['supersedes_id'], name='te_psup_supersedes')]

    def __str__(self):
        return f'{self.update_id} supersedes {self.supersedes_id}'


class UnmatchedProduct(_Stamped):
    """Review queue of reported product strings the catalog could not
    identify (spec 7). Install-wide; it holds the reported text and counts
    only, never a customer name (the samples are source keys)."""
    normalized_key = models.CharField(max_length=300, unique=True,
                                      help_text='Normalized "vendor|product|kind" of the reported text.')
    vendor_text = models.CharField(max_length=200, blank=True)
    product_text = models.CharField(max_length=300)
    kind = models.CharField(max_length=12, choices=PRODUCT_KINDS, blank=True)
    occurrences = models.PositiveIntegerField(default=0)
    customer_count = models.PositiveIntegerField(default=0)
    sample_sources = models.JSONField(default=list, blank=True, help_text='Source keys that reported it.')
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    suggested_product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='+', help_text='Suggestion only; never confirms.')
    suggestion_basis = models.CharField(max_length=20, blank=True, help_text='fuzzy or ai_suggested.')
    status = models.CharField(max_length=8, choices=UNMATCHED_STATUSES, default='open', db_index=True)
    mapped_product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-occurrences', 'product_text']
        indexes = [models.Index(fields=['status', '-occurrences'], name='te_unmatched_queue')]

    def __str__(self):
        return f'{self.vendor_text} {self.product_text}'.strip()

    def clean(self):
        if self.status == 'mapped' and not self.mapped_product_id:
            raise ValidationError({'mapped_product': 'Choose the product this text maps to.'})
