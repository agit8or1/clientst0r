"""116.23 profile templates and custom sections; 116.26 portal exposure.

* ProfileTemplate        — a starting shape for a kind of customer (small
                           business, healthcare, financial ...): which Customer
                           360 sections are shown as tabs (the others stay under
                           More, nothing is hidden), the industry it sets on an
                           empty profile, the readiness standards that apply to
                           its customers and the custom sections they get.
* CustomerTemplate       — which template a customer uses (one at most).
* CustomSection          — a section defined without code: typed fields
                           (text, long text, number, date, yes/no, choice, web
                           address, e-mail, credential reference to a vault
                           entry), optional conditional fields (shown and
                           required only when another field has a value),
                           single or repeatable records, and its own view and
                           edit permissions.
* CustomSectionRecord    — one record of a custom section for one customer.
* PortalExposure         — per customer and per section switches, all off by
                           default, for what the customer portal shows (116.26).
* PortalSubmission       — what a customer user sent from the portal: contact
                           confirmations and corrections, purchasing preferences,
                           inventory and documentation corrections. Corrections
                           become documentation proposals for staff review.
"""
from django.conf import settings
from django.db import models

__all__ = ['ProfileTemplate', 'CustomerTemplate', 'CustomSection', 'CustomSectionRecord', 'PortalExposure',
           'PortalSubmission']

SECTION_PERM_CHOICES = [
    ('assets_view', 'View assets (customer documentation)'),
    ('assets_edit', 'Edit assets (customer documentation)'),
    ('monitoring_view', 'View monitoring'),
    ('monitoring_edit', 'Edit monitoring'),
    ('reports_view_financial', 'View financial reports'),
    ('security_alerts_view', 'View security alerts'),
    ('org_manage_settings', 'Manage customer settings'),
]


class CustomSection(models.Model):
    key = models.SlugField(max_length=40, unique=True)
    title = models.CharField(max_length=120)
    icon = models.CharField(max_length=40, blank=True, default='fa-list',
                            help_text='A Font Awesome icon name, e.g. fa-list.')
    description = models.CharField(max_length=500, blank=True)
    # [{name, label, type, required, choices, help, show_if: {field, equals}}] — validated by
    # customer360.custom_sections.parse_fields.
    fields = models.JSONField(default=list)
    repeatable = models.BooleanField(default=False,
                                     help_text='Several records per customer (a list) instead of one.')
    applies_to_all = models.BooleanField(
        default=False, help_text='Every customer gets this section; otherwise only customers whose template '
                                 'includes it.')
    view_perm = models.CharField(max_length=40, choices=SECTION_PERM_CHOICES, default='assets_view')
    edit_perm = models.CharField(max_length=40, choices=SECTION_PERM_CHOICES, default='assets_edit')
    order = models.PositiveIntegerField(default=100)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_custom_sections'
        ordering = ['order', 'title']

    def __str__(self):
        return self.title


class ProfileTemplate(models.Model):
    KIND_CHOICES = [
        ('small_business', 'Small business'), ('healthcare', 'Healthcare'), ('financial', 'Financial services'),
        ('manufacturing', 'Manufacturing'), ('legal', 'Legal'), ('retail', 'Retail'), ('enterprise', 'Enterprise'),
        ('co_managed', 'Co-managed IT'), ('nonprofit', 'Nonprofit'), ('custom', 'Custom'),
    ]

    name = models.CharField(max_length=120, unique=True)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default='custom')
    description = models.CharField(max_length=500, blank=True)
    industry = models.CharField(max_length=120, blank=True,
                                help_text='Set on the customer profile when it has no industry yet (industry-scoped '
                                          'readiness standards then apply).')
    # Customer 360 section keys shown as tabs; empty = every section.
    sections = models.JSONField(default=list, blank=True)
    readiness_standards = models.ManyToManyField('readiness.DocumentationStandard', blank=True, related_name='+',
                                                 help_text='Readiness standards that apply to customers using this '
                                                           'template, in addition to their own scope.')
    custom_sections = models.ManyToManyField(CustomSection, blank=True, related_name='templates')
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_profile_templates'
        ordering = ['name']

    def __str__(self):
        return self.name


class CustomerTemplate(models.Model):
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='c360_template')
    template = models.ForeignKey(ProfileTemplate, on_delete=models.PROTECT, related_name='assignments')
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_customer_templates'

    def __str__(self):
        return f'{self.template} for {self.organization_id}'


class CustomSectionRecord(models.Model):
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_custom_records')
    section = models.ForeignKey(CustomSection, on_delete=models.CASCADE, related_name='records')
    data = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_custom_records'
        ordering = ['pk']
        indexes = [models.Index(fields=['organization', 'section'], name='c360_custrec_org')]

    def __str__(self):
        first = next((str(v) for v in (self.data or {}).values() if v not in (None, '')), '')
        return f'{self.section.title}: {first}'[:200] if self.section_id else 'Custom record'


class PortalExposure(models.Model):
    SECTIONS = (
        ('show_inventory', 'Review inventory', 'Assets with type, model, site and warranty end; no addresses, '
                                               'serial numbers, credentials or notes.'),
        ('verify_contacts', 'Verify contacts', 'The customer confirms or corrects its contacts and their roles.'),
        ('purchasing_preferences', 'Purchasing preferences', 'The customer proposes purchasing preferences.'),
        ('show_roadmap', 'Technology roadmap', 'Roadmap items with category, priority, status and target; no '
                                               'cost estimates.'),
        ('show_roadmap_budget', 'IT budget plan', 'Roadmap items with their one-time and recurring cost '
                                                  'estimates and the yearly totals (116.43); nothing else '
                                                  'financial.'),
        ('show_security_summary', 'Security summary', 'Counts of security controls by verification result only.'),
        ('show_backup_summary', 'Backup summary', 'Backup and recovery plan names with offsite, encrypted and '
                                                  'immutable flags.'),
        ('show_contracts', 'Contracts and warranties', 'Active agreements and asset warranty end dates.'),
        ('show_approvals', 'Purchase and project approvals', 'A link to approve purchases and projects waiting '
                                                             'on the customer.'),
        ('submit_corrections', 'Documentation corrections', 'The customer sends corrections, which staff review '
                                                            'in the Approvals queue.'),
    )

    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='c360_portal_exposure')
    show_inventory = models.BooleanField(default=False)
    verify_contacts = models.BooleanField(default=False)
    purchasing_preferences = models.BooleanField(default=False)
    show_roadmap = models.BooleanField(default=False)
    show_roadmap_budget = models.BooleanField(default=False)  # 116.43
    show_security_summary = models.BooleanField(default=False)
    show_backup_summary = models.BooleanField(default=False)
    show_contracts = models.BooleanField(default=False)
    show_approvals = models.BooleanField(default=False)
    submit_corrections = models.BooleanField(default=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_portal_exposure'

    def __str__(self):
        return f'Portal exposure of {self.organization_id}'

    def enabled(self):
        return [key for key, _l, _h in self.SECTIONS if getattr(self, key)]


class PortalSubmission(models.Model):
    KIND_CONTACT_OK = 'contact_ok'
    KIND_CONTACT_FIX = 'contact_fix'
    KIND_PURCHASING = 'purchasing'
    KIND_INVENTORY_FIX = 'inventory_fix'
    KIND_DOC_FIX = 'doc_fix'
    KIND_CHOICES = [(KIND_CONTACT_OK, 'Contact confirmed'), (KIND_CONTACT_FIX, 'Contact correction'),
                    (KIND_PURCHASING, 'Purchasing preference'), (KIND_INVENTORY_FIX, 'Inventory correction'),
                    (KIND_DOC_FIX, 'Documentation correction')]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    contact = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    summary = models.CharField(max_length=200)
    body = models.TextField(blank=True, max_length=4000)
    proposal = models.ForeignKey('customer360.DocumentationProposal', on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name='+')
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'c360_portal_submissions'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', '-created_at'], name='c360_psub_org')]

    def __str__(self):
        return f'{self.get_kind_display()}: {self.summary}'
