"""Technology standards (Phase 116.6) and standards overrides (116.7).

* ``TechnologyCategory`` — install-wide catalog (desktops/laptops, firewalls,
  backup software, ...). Seeded by migration 0004; staff may add more.
* ``TechnologyStandard`` — one per category and scope. ``organization`` NULL
  is the install default; a row with a customer replaces the default for that
  customer and category (whole-row override). Nothing is merged field by
  field: what a customer sees is either the default or their own standard,
  and the page says which.
* ``StandardEntry`` — preferred / approved alternative / prohibited
  manufacturer or product, plus documented exceptions (with a reason). Each
  entry links to an existing catalog row where one exists
  (hardware.Manufacturer, hardware.HardwareModel, assets.EquipmentModel,
  pricing.PriceBookItem) and keeps the typed names as the fallback.
* ``StandardOverride`` — the recorded justification when an authorized user
  accepts a conflict on a quote, requisition, purchase order or job kit. The
  warning stays visible; the override says who accepted it, why and when.
"""
from django.conf import settings as django_settings
from django.db import models
from django.db.models import Q


class TechnologyCategory(models.Model):
    GROUP_CHOICES = [
        ('hardware', 'Hardware'),
        ('software', 'Software'),
        ('platform', 'Platform / service'),
    ]

    slug = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=100)
    group = models.CharField(max_length=20, choices=GROUP_CHOICES, default='hardware')
    match_keywords = models.CharField(
        max_length=500, blank=True,
        help_text='Comma-separated words that identify this category in a product name or '
                  'price book category (e.g. "laptop, notebook, desktop").')
    equipment_types = models.CharField(
        max_length=300, blank=True,
        help_text='Comma-separated catalog type keys (assets.EquipmentModel.equipment_type, '
                  'hardware.HardwareModel.category) that belong to this category.')
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'c360_technology_categories'
        ordering = ['sort_order', 'name']
        verbose_name_plural = 'technology categories'

    def __str__(self):
        return self.name

    @staticmethod
    def _split(value):
        return [p.strip().lower() for p in (value or '').split(',') if p.strip()]

    @property
    def keyword_list(self):
        return self._split(self.match_keywords)

    @property
    def equipment_type_list(self):
        return self._split(self.equipment_types)


class TechnologyStandard(models.Model):
    APPROVAL_NONE = 'none'
    APPROVAL_MANAGER = 'manager'
    APPROVAL_CUSTOMER = 'customer'
    APPROVAL_CHOICES = [
        (APPROVAL_NONE, 'No approval needed (warn only)'),
        (APPROVAL_MANAGER, 'Manager approval for exceptions'),
        (APPROVAL_CUSTOMER, 'Customer approval for exceptions'),
    ]
    WARRANTY_TYPES = [
        ('', 'Any'),
        ('onsite', 'Onsite / next business day'),
        ('advance_exchange', 'Advance exchange'),
        ('depot', 'Return to depot'),
        ('carry_in', 'Carry-in'),
        ('software_support', 'Software maintenance / support'),
    ]

    category = models.ForeignKey(TechnologyCategory, on_delete=models.PROTECT, related_name='standards')
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE, null=True, blank=True,
        related_name='c360_technology_standards',
        help_text='Empty: the install default every customer inherits.')

    minimum_specifications = models.TextField(blank=True)
    # Structured minimums, compared only with products that carry the same
    # numbers (assets.EquipmentModel.specifications cpu_cores / ram_gb /
    # storage_gb). The text above stays the human description.
    min_cpu_cores = models.PositiveSmallIntegerField(null=True, blank=True)
    min_ram_gb = models.PositiveIntegerField(null=True, blank=True)
    min_storage_gb = models.PositiveIntegerField(null=True, blank=True)

    standard_configuration = models.ForeignKey(
        'docs.Document', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='Document describing the standard build / configuration.')

    budget_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    budget_currency = models.CharField(max_length=3, blank=True, default='')
    budget_unit = models.CharField(max_length=40, blank=True, default='',
                                   help_text='e.g. per device, per user, per site.')

    warranty_years = models.PositiveSmallIntegerField(null=True, blank=True)
    warranty_type = models.CharField(max_length=20, choices=WARRANTY_TYPES, blank=True, default='')
    replacement_months = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text='Planned replacement lifecycle in months.')

    approved_distributors = models.ManyToManyField(
        'assets.Vendor', blank=True, related_name='c360_standard_distributors',
        help_text='Distributors / vendors purchases in this category go through.')
    approval_requirement = models.CharField(max_length=10, choices=APPROVAL_CHOICES,
                                            default=APPROVAL_NONE)
    notes = models.TextField(blank=True)

    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_technology_standards'
        ordering = ['category__sort_order', 'category__name']
        constraints = [
            models.UniqueConstraint(fields=['category', 'organization'],
                                    condition=Q(organization__isnull=False),
                                    name='c360_standard_one_per_customer_category'),
            models.UniqueConstraint(fields=['category'], condition=Q(organization__isnull=True),
                                    name='c360_standard_one_default_per_category'),
        ]

    def __str__(self):
        scope = self.organization.name if self.organization_id else 'install default'
        return f'{self.category} ({scope})'

    @property
    def is_default(self):
        return self.organization_id is None

    @property
    def requires_approval(self):
        return self.approval_requirement != self.APPROVAL_NONE

    def has_minimums(self):
        return any(v is not None for v in (self.min_cpu_cores, self.min_ram_gb, self.min_storage_gb))


class StandardEntry(models.Model):
    KIND_PREFERRED = 'preferred'
    KIND_APPROVED = 'approved'
    KIND_PROHIBITED = 'prohibited'
    KIND_EXCEPTION = 'exception'
    KIND_CHOICES = [
        (KIND_PREFERRED, 'Preferred'),
        (KIND_APPROVED, 'Approved alternative'),
        (KIND_PROHIBITED, 'Prohibited'),
        (KIND_EXCEPTION, 'Approved exception'),
    ]
    ALLOW_KINDS = (KIND_PREFERRED, KIND_APPROVED)

    standard = models.ForeignKey(TechnologyStandard, on_delete=models.CASCADE, related_name='entries')
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)

    manufacturer = models.ForeignKey('hardware.Manufacturer', on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='+')
    hardware_model = models.ForeignKey('hardware.HardwareModel', on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name='+')
    equipment_model = models.ForeignKey('assets.EquipmentModel', on_delete=models.SET_NULL,
                                        null=True, blank=True, related_name='+')
    price_book_item = models.ForeignKey('pricing.PriceBookItem', on_delete=models.SET_NULL,
                                        null=True, blank=True, related_name='+')
    # Typed names: the fallback when no catalog row exists, and a label that
    # survives a catalog row being deleted.
    manufacturer_name = models.CharField(max_length=200, blank=True)
    product_name = models.CharField(max_length=200, blank=True)

    reason = models.TextField(blank=True, help_text='Why (required for an exception).')
    expires_on = models.DateField(null=True, blank=True, help_text='Exceptions only: when it lapses.')
    sort_order = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'c360_standard_entries'
        ordering = ['kind', 'sort_order', 'pk']
        verbose_name_plural = 'standard entries'

    def __str__(self):
        return f'{self.get_kind_display()}: {self.label}'

    @property
    def manufacturer_label(self):
        if self.manufacturer_id and self.manufacturer:
            return self.manufacturer.name
        if self.equipment_model_id and self.equipment_model:
            return self.equipment_model.vendor.name if self.equipment_model.vendor_id else ''
        if self.hardware_model_id and self.hardware_model:
            return self.hardware_model.manufacturer.name
        return self.manufacturer_name

    @property
    def product_label(self):
        if self.hardware_model_id and self.hardware_model:
            return self.hardware_model.model
        if self.equipment_model_id and self.equipment_model:
            return self.equipment_model.model_name
        if self.price_book_item_id and self.price_book_item:
            return self.price_book_item.name
        return self.product_name

    @property
    def label(self):
        m, p = self.manufacturer_label, self.product_label
        if m and p and not p.lower().startswith(m.lower()):
            return f'{m} {p}'
        return p or m or '(unnamed)'

    @property
    def is_product_level(self):
        return bool(self.hardware_model_id or self.equipment_model_id or self.price_book_item_id
                    or self.product_name)


class StandardOverride(models.Model):
    """An authorized acceptance of a standards conflict on one document.

    Keyed on the document and a normalized product key, not on the line row:
    quote lines are replaced wholesale when a quote is saved, and an override
    must survive that for the same product."""
    SUBJECT_QUOTE = 'quote'
    SUBJECT_REQUISITION = 'requisition'
    SUBJECT_PURCHASE_ORDER = 'purchase_order'
    SUBJECT_TICKET_KIT = 'ticket_kit'
    SUBJECT_CHOICES = [
        (SUBJECT_QUOTE, 'Quote'),
        (SUBJECT_REQUISITION, 'Purchase requisition'),
        (SUBJECT_PURCHASE_ORDER, 'Purchase order'),
        (SUBJECT_TICKET_KIT, 'Ticket job kit'),
    ]
    FINDING_CHOICES = [
        ('prohibited', 'Prohibited'),
        ('not_approved', 'Not approved'),
        ('below_minimum', 'Below minimum'),
        ('missing_warranty', 'Missing warranty'),
        ('unknown', 'Unknown product'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_standard_overrides')
    category = models.ForeignKey(TechnologyCategory, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    subject_type = models.CharField(max_length=20, choices=SUBJECT_CHOICES)
    subject_id = models.PositiveIntegerField()
    product_key = models.CharField(max_length=300)
    product_label = models.CharField(max_length=300, blank=True)
    finding_kind = models.CharField(max_length=20, choices=FINDING_CHOICES)
    justification = models.TextField()
    customer_approval_reference = models.CharField(
        max_length=255, blank=True,
        help_text='Who at the customer approved, and how (required when the standard needs '
                  'customer approval).')
    approved_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    approved_by_name = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'c360_standard_overrides'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['subject_type', 'subject_id'])]

    def __str__(self):
        return f'{self.get_finding_kind_display()} accepted: {self.product_label or self.product_key}'
