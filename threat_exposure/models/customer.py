"""Per-customer assessment, business profile, data classification,
business processes and criticality (118.2; extended by 118.4 and 118.15).

The business profile stores only what no other record holds: industry,
business type and employee count are customer360.CustomerProfile; counts of
locations, endpoints, servers and vendors are computed from locations,
assets and customer vendor accounts (threat_exposure.adapter); dependencies
between services and assets are assets.Relationship rows.
"""
from django.conf import settings
from django.db import models

from .. import vocab
from .base import CustomerScoped, Provenanced
from core.deletion import CASCADE_CHECKED


class Assessment(CustomerScoped):
    """One assessment run for a customer: who works on it, its template and
    dates. Control assessments are the customer's current state and are not
    copied per assessment; a snapshot freezes them (AssessmentSnapshot)."""
    title = models.CharField(max_length=200, default='Threat & exposure assessment')
    status = models.CharField(max_length=16, choices=vocab.ASSESSMENT_STATUSES, default='draft', db_index=True)
    template = models.ForeignKey('threat_exposure.IndustryTemplate', on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name='assessments')
    lead_technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='+')
    assigned_technicians = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='+')
    started_on = models.DateField(null=True, blank=True)
    due_on = models.DateField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    next_review_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    source = models.CharField(max_length=16, default='manual',
                              choices=[('manual', 'Manual'), ('onboarding', 'Customer onboarding'),
                                       ('scheduled', 'Scheduled'), ('ai_draft', 'AI draft (OPTIONAL AI)')])
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'status'], name='te_assess_org_status'),
                   models.Index(fields=['organization', '-created_at'], name='te_assess_org_created')]

    def __str__(self):
        return f'{self.title} ({self.get_status_display()})'


class BusinessProfile(CustomerScoped, Provenanced):
    """Section 4 business information that no other record holds (one per
    customer)."""
    REVENUE_DEPENDENCY = [('unknown', 'Unknown'), ('low', 'Low'), ('moderate', 'Moderate'), ('high', 'High'),
                          ('total', 'Business cannot operate without technology')]
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='threat_business_profile')
    industry_template = models.ForeignKey('threat_exposure.IndustryTemplate', on_delete=models.SET_NULL,
                                          null=True, blank=True, related_name='+')
    remote_employee_count = models.PositiveIntegerField(null=True, blank=True)
    operating_hours = models.CharField(max_length=255, blank=True)
    after_hours_requirements = models.TextField(blank=True)
    operating_regions = models.JSONField(default=list, blank=True, help_text='Region names.')
    application_access_countries = models.JSONField(default=list, blank=True, help_text='ISO 3166 alpha-2 codes.')
    employee_access_countries = models.JSONField(default=list, blank=True, help_text='ISO 3166 alpha-2 codes.')
    international_travel = models.TextField(blank=True)
    customer_facing_technology = models.TextField(blank=True)
    revenue_dependency = models.CharField(max_length=10, choices=REVENUE_DEPENDENCY, default='unknown')
    continuity_requirements = models.TextField(blank=True)
    max_tolerable_downtime_hours = models.PositiveIntegerField(null=True, blank=True)
    downtime_cost_per_hour = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    seasonal_requirements = models.TextField(blank=True)
    internal_it_resources = models.TextField(blank=True)
    msp_responsibilities = models.TextField(blank=True)
    customer_responsibilities = models.TextField(blank=True)
    shared_responsibilities = models.TextField(blank=True)
    annual_security_budget = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    has_cyber_insurance = models.BooleanField(null=True, blank=True, help_text='Empty means unknown.')
    cyber_insurance_carrier = models.CharField(max_length=200, blank=True)
    cyber_insurance_coverage = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    cyber_insurance_renewal = models.DateField(null=True, blank=True)
    regulatory_requirements = models.JSONField(default=list, blank=True,
                                               help_text='Names of regulations the customer reports.')
    # 118.4: counts are read from records (locations, assets, vendor accounts,
    # customer360.CustomerProfile.employee_count); a technician may override
    # one, e.g. {"endpoints": 60}. Keys: threat_exposure.inputs.COUNT_KEYS.
    count_overrides = models.JSONField(default=dict, blank=True,
                                       help_text='Counts entered over the ones derived from records.')
    notes = models.TextField(blank=True)

    class Meta:
        verbose_name = 'business risk profile'

    def __str__(self):
        return f'Business risk profile of {self.organization}'

    def clean(self):
        self.clean_provenance()


class DataClassificationRecord(CustomerScoped, Provenanced):
    """One data classification at a customer and where it lives (section 4)."""
    classification = models.CharField(max_length=24, choices=vocab.DATA_CLASSIFICATIONS)
    present = models.BooleanField(null=True, blank=True, help_text='Empty means unknown.')
    residence = models.TextField(blank=True, help_text='Where the information resides.')
    applications = models.ManyToManyField('assets.Service', blank=True, related_name='+',
                                          help_text='Applications / services that process it.')
    systems = models.ManyToManyField('assets.Asset', blank=True, related_name='+')
    backup_locations = models.TextField(blank=True)
    access_description = models.TextField(blank=True, help_text='Who has access.')
    external_sharing = models.TextField(blank=True)
    encryption = models.CharField(max_length=12, default='unknown',
                                  choices=[('unknown', 'Unknown'), ('none', 'Not encrypted'),
                                           ('partial', 'Partly encrypted'), ('at_rest', 'At rest'),
                                           ('in_transit', 'In transit'), ('both', 'At rest and in transit')])
    retention_requirement = models.CharField(max_length=255, blank=True)
    impact_disclosure = models.CharField(max_length=12, choices=vocab.IMPACT_LEVELS, default='unknown')
    impact_destruction = models.CharField(max_length=12, choices=vocab.IMPACT_LEVELS, default='unknown')
    impact_unavailability = models.CharField(max_length=12, choices=vocab.IMPACT_LEVELS, default='unknown')
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['organization', 'classification']
        constraints = [models.UniqueConstraint(fields=['organization', 'classification'],
                                               name='te_dataclass_org_class')]

    def __str__(self):
        return self.get_classification_display()

    def clean(self):
        self.clean_provenance()


class BusinessProcess(CustomerScoped, Provenanced):
    """A critical business process and what it depends on (section 4)."""
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    max_tolerable_downtime_hours = models.PositiveIntegerField(null=True, blank=True)
    services = models.ManyToManyField('assets.Service', blank=True, related_name='+')
    assets = models.ManyToManyField('assets.Asset', blank=True, related_name='+')
    locations = models.ManyToManyField('locations.Location', blank=True, related_name='+')
    vendor_accounts = models.ManyToManyField('customer360.CustomerVendorAccount', blank=True, related_name='+')

    class Meta:
        ordering = ['organization', 'name']
        constraints = [models.UniqueConstraint(fields=['organization', 'name'], name='te_process_org_name')]

    def __str__(self):
        return self.name


class CriticalityRating(CustomerScoped, Provenanced):
    """Criticality of one existing record (exactly one target). A service's
    own `assets.Service.criticality` is read when no rating exists
    (vocab.SERVICE_CRITICALITY_MAP); a rating here overrides it."""
    TARGETS = ('asset', 'service', 'location', 'vendor_account', 'process')
    asset = models.ForeignKey('assets.Asset', on_delete=CASCADE_CHECKED, null=True, blank=True, related_name='+')
    service = models.ForeignKey('assets.Service', on_delete=CASCADE_CHECKED, null=True, blank=True,
                                related_name='+')
    location = models.ForeignKey('locations.Location', on_delete=CASCADE_CHECKED, null=True, blank=True,
                                 related_name='+')
    vendor_account = models.ForeignKey('customer360.CustomerVendorAccount', on_delete=CASCADE_CHECKED, null=True,
                                       blank=True, related_name='+')
    process = models.ForeignKey(BusinessProcess, on_delete=CASCADE_CHECKED, null=True, blank=True,
                                related_name='criticality_ratings')
    criticality = models.CharField(max_length=20, choices=vocab.CRITICALITY_CHOICES)
    rationale = models.TextField(blank=True)

    class Meta:
        indexes = [models.Index(fields=['organization', 'criticality'], name='te_crit_org_level')]
        constraints = [
            models.CheckConstraint(
                name='te_crit_one_target',
                condition=(
                    models.Q(asset__isnull=False, service__isnull=True, location__isnull=True,
                             vendor_account__isnull=True, process__isnull=True)
                    | models.Q(asset__isnull=True, service__isnull=False, location__isnull=True,
                               vendor_account__isnull=True, process__isnull=True)
                    | models.Q(asset__isnull=True, service__isnull=True, location__isnull=False,
                               vendor_account__isnull=True, process__isnull=True)
                    | models.Q(asset__isnull=True, service__isnull=True, location__isnull=True,
                               vendor_account__isnull=False, process__isnull=True)
                    | models.Q(asset__isnull=True, service__isnull=True, location__isnull=True,
                               vendor_account__isnull=True, process__isnull=False))),
            models.UniqueConstraint(fields=['asset'], condition=models.Q(asset__isnull=False),
                                    name='te_crit_asset_once'),
            models.UniqueConstraint(fields=['service'], condition=models.Q(service__isnull=False),
                                    name='te_crit_service_once'),
            models.UniqueConstraint(fields=['location'], condition=models.Q(location__isnull=False),
                                    name='te_crit_location_once'),
            models.UniqueConstraint(fields=['vendor_account'], condition=models.Q(vendor_account__isnull=False),
                                    name='te_crit_vendor_once'),
            models.UniqueConstraint(fields=['process'], condition=models.Q(process__isnull=False),
                                    name='te_crit_process_once'),
        ]

    def __str__(self):
        return f'{self.target} - {self.get_criticality_display()}'

    @property
    def target(self):
        for name in self.TARGETS:
            obj = getattr(self, name)
            if obj is not None:
                return obj
        return None

    def clean(self):
        self.clean_provenance()
        self.check_same_customer(**{n: getattr(self, n) for n in self.TARGETS})
