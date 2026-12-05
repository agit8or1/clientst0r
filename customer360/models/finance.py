"""116.19 technology budget lines and 116.20 technology roadmap items.

Contracts, licences, warranties and vendor contracts are read from their own
records (psa.Contract, contracts.ContractDocument, licensing.
LicenseSubscription, assets.Asset warranty fields, customer360.
CustomerVendorAccount) and never copied here. The two tables below hold only
what had no home before:

* ``TechnologyBudgetLine`` — a customer's planned purchases, approved
  expenditures and capital items. Shown only to users holding the financial
  permission (customer360.finance.FINANCE_PERM) at the customer.
* ``TechnologyRoadmapItem`` — a planned technology change for the customer,
  optionally raised from a lifecycle finding (customer360.lifecycle) and
  converted on request into a draft quote, a budget line, a ticket, a
  project, a sales opportunity, a purchase requisition or a customer
  approval (customer360.roadmap_conversions). Conversions keep the link both
  ways (``quote``/``ticket``/``project``/``opportunity``/``requisition``/
  ``approval`` here and the target's ``c360_roadmap_items``;
  ``TechnologyBudgetLine.roadmap_item`` and ``budget_lines``).

Money is Decimal with the currency it was entered in (the install's
``psa_default_currency`` when the record was created).
"""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from core.models import BaseModel, Organization
from core.utils import OrganizationManager

CATEGORY_CHOICES = [
    ('hardware', 'Hardware'),
    ('software', 'Software'),
    ('licensing', 'Licensing and subscriptions'),
    ('cloud', 'Cloud services'),
    ('network', 'Network and infrastructure'),
    ('security', 'Security'),
    ('services', 'Professional services'),
    ('project', 'Project'),
    ('other', 'Other'),
]

QUARTER_CHOICES = [(1, 'Q1'), (2, 'Q2'), (3, 'Q3'), (4, 'Q4')]

YEAR_VALIDATORS = [MinValueValidator(2000), MaxValueValidator(2100)]


class _Tracked(BaseModel):
    archived = models.BooleanField(default=False, editable=False)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)

    class Meta:
        abstract = True


class TechnologyRoadmapItem(_Tracked):
    STATUS_PROPOSED = 'proposed'
    STATUS_APPROVED = 'approved'
    STATUS_SCHEDULED = 'scheduled'
    STATUS_DONE = 'done'
    STATUS_DECLINED = 'declined'
    STATUS_CHOICES = [
        (STATUS_PROPOSED, 'Proposed'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_SCHEDULED, 'Scheduled'),
        (STATUS_DONE, 'Done'),
        (STATUS_DECLINED, 'Declined'),
    ]
    OPEN_STATUSES = (STATUS_PROPOSED, STATUS_APPROVED, STATUS_SCHEDULED)

    PRIORITY_CHOICES = [
        ('critical', 'Critical'),
        ('high', 'High'),
        ('medium', 'Medium'),
        ('low', 'Low'),
    ]
    PRIORITY_RANK = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}

    # Kinds of customer360.lifecycle findings (kept in step with lifecycle.KINDS).
    FINDING_CHOICES = [
        ('', 'None'),
        ('end_of_life', 'End of life'),
        ('end_of_life_soon', 'End of life approaching'),
        ('end_of_support', 'Out of vendor support'),
        ('warranty_expired', 'Warranty expired'),
        ('warranty_expiring', 'Warranty expiring'),
        ('unsupported_os', 'Unsupported operating system'),
        ('age', 'Age'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name='technology_roadmap_items')
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='hardware')
    priority = models.CharField(max_length=10, choices=PRIORITY_CHOICES, default='medium')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PROPOSED)
    target_year = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=YEAR_VALIDATORS, help_text='Calendar year the change is planned for')
    target_quarter = models.PositiveSmallIntegerField(null=True, blank=True, choices=QUARTER_CHOICES)
    target_date = models.DateField(null=True, blank=True, help_text='A specific date, when one is known')
    estimated_cost = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal('0'))],
        help_text='Rough estimate for planning; not a quote')
    currency = models.CharField(max_length=3, default='USD', editable=False)

    assets = models.ManyToManyField('assets.Asset', blank=True, related_name='technology_roadmap_items')
    # The lifecycle finding this item was raised from (findings are computed
    # from the asset, so the kind and the asset identify it).
    source_finding = models.CharField(max_length=20, choices=FINDING_CHOICES, blank=True, default='')
    source_asset = models.ForeignKey(
        'assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    # Conversions (each made on request, never automatically).
    quote = models.ForeignKey(
        'psa.Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name='c360_roadmap_items',
        editable=False, help_text='Draft quote created from this item')
    converted_to_quote_at = models.DateTimeField(null=True, blank=True, editable=False)
    ticket = models.ForeignKey(
        'psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='c360_roadmap_items',
        editable=False, help_text='Ticket created from this item')
    converted_to_ticket_at = models.DateTimeField(null=True, blank=True, editable=False)
    project = models.ForeignKey(
        'psa.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name='c360_roadmap_items',
        editable=False, help_text='Project created from this item')
    converted_to_project_at = models.DateTimeField(null=True, blank=True, editable=False)
    opportunity = models.ForeignKey(
        'crm.Opportunity', on_delete=models.SET_NULL, null=True, blank=True, related_name='c360_roadmap_items',
        editable=False, help_text='Sales opportunity created from this item')
    converted_to_opportunity_at = models.DateTimeField(null=True, blank=True, editable=False)
    requisition = models.ForeignKey(
        'psa.PurchaseRequisition', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='c360_roadmap_items', editable=False, help_text='Purchase requisition created from this item')
    converted_to_requisition_at = models.DateTimeField(null=True, blank=True, editable=False)
    # A customer sign-off (psa.PSAApproval, is_client_approval) decided in
    # the portal; the approval's object_type/object_id name this item.
    approval = models.ForeignKey(
        'psa.PSAApproval', on_delete=models.SET_NULL, null=True, blank=True, related_name='c360_roadmap_items',
        editable=False, help_text='Customer approval requested for this item')
    converted_to_approval_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_roadmap_items'
        ordering = ['target_year', 'target_quarter', 'title']
        indexes = [models.Index(fields=['organization', 'archived', 'status'], name='c360_rmap_org_status')]

    def __str__(self):
        return self.title

    @property
    def target_label(self):
        if self.target_date:
            return self.target_date.isoformat()
        if self.target_year and self.target_quarter:
            return f'Q{self.target_quarter} {self.target_year}'
        if self.target_year:
            return str(self.target_year)
        return ''

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES


class TechnologyBudgetLine(_Tracked):
    KIND_CHOICES = [
        ('planned_purchase', 'Planned purchase'),
        ('approved_expenditure', 'Approved expenditure'),
        ('capital_item', 'Capital item'),
    ]
    STATUS_PLANNED = 'planned'
    STATUS_APPROVED = 'approved'
    STATUS_PURCHASED = 'purchased'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_PLANNED, 'Planned'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_PURCHASED, 'Purchased'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name='technology_budget_lines')
    title = models.CharField(max_length=200)
    kind = models.CharField(max_length=24, choices=KIND_CHOICES, default='planned_purchase')
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='hardware')
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0'))])
    currency = models.CharField(max_length=3, default='USD', editable=False)
    fiscal_year = models.PositiveSmallIntegerField(validators=YEAR_VALIDATORS)
    fiscal_quarter = models.PositiveSmallIntegerField(null=True, blank=True, choices=QUARTER_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PLANNED)

    quote = models.ForeignKey(
        'psa.Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name='c360_budget_lines')
    requisition = models.ForeignKey(
        'psa.PurchaseRequisition', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='c360_budget_lines')
    roadmap_item = models.ForeignKey(
        TechnologyRoadmapItem, on_delete=models.SET_NULL, null=True, blank=True, related_name='budget_lines')
    notes = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_budget_lines'
        ordering = ['fiscal_year', 'fiscal_quarter', 'title']
        indexes = [models.Index(fields=['organization', 'archived', 'fiscal_year'], name='c360_budget_org_year')]

    def __str__(self):
        return self.title

    @property
    def period_label(self):
        if self.fiscal_quarter:
            return f'FY{self.fiscal_year} Q{self.fiscal_quarter}'
        return f'FY{self.fiscal_year}'
