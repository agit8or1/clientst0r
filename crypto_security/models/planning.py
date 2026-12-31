"""Estimates per finding, migration plans and links to tickets (158)."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from core.models import Organization
from core.utils import OrganizationManager

from ..engine.planning import SCENARIOS
from .findings import Finding

CATEGORIES = (
    ('policy', 'Policy adjustment'), ('configuration', 'Configuration change'), ('patch', 'Software patch'),
    ('software', 'Software upgrade'), ('os', 'Operating system upgrade'), ('firmware', 'Firmware upgrade'),
    ('certificate', 'Certificate replacement'), ('ca', 'Certificate authority change'),
    ('authentication', 'Authentication change'), ('hardware', 'Hardware replacement'), ('vendor', 'Change of vendor'),
    ('dependency', 'Application dependency update'), ('keys', 'Better key management'),
    ('backup', 'Better backup protection'), ('compensating', 'Compensating control'),
    ('evidence', 'More evidence needed'), ('vendor_answer', 'Vendor answer needed'), ('exception', 'Approved exception'),
    ('decommission', 'Decommissioning'),
)
PRICE_KINDS = (('estimated', 'Our estimate'), ('vendor_quoted', 'Vendor quote'), ('customer_quoted', 'Quoted to the customer'),
               ('approved', 'Approved by the customer'), ('committed', 'Ordered'), ('invoiced', 'Invoiced'))


def _money(label, **kwargs):
    return models.DecimalField(label, max_digits=12, decimal_places=2, null=True, blank=True,
                               validators=[MinValueValidator(0)], **kwargs)


class Estimate(models.Model):
    """What fixing one finding takes. Empty means unknown, never zero."""
    finding = models.OneToOneField(Finding, on_delete=models.CASCADE, related_name='estimate')
    category = models.CharField('kind of work', max_length=15, choices=CATEGORIES, blank=True)
    hours = models.DecimalField('hours of work', max_digits=7, decimal_places=2, null=True, blank=True,
                                validators=[MinValueValidator(0)])
    cost = _money('other one-time costs', help_text='Hardware, licences, certificates and travel, without hours.')
    monthly = _money('extra cost per month')
    price_kind = models.CharField('where the price comes from', max_length=16, choices=PRICE_KINDS, default='estimated')
    downtime_minutes = models.PositiveIntegerField('expected downtime, in minutes', null=True, blank=True)
    refresh_on = models.DateField('planned hardware replacement', null=True, blank=True)
    wanted_on = models.DateField('own target date', null=True, blank=True)
    needs = models.ManyToManyField(Finding, blank=True, related_name='+', verbose_name='must be done first')
    impact = models.TextField('effect on the business', max_length=2000, blank=True)
    compatibility = models.TextField('compatibility', max_length=2000, blank=True)
    validation = models.TextField('how it is checked afterwards', max_length=2000, blank=True)
    rollback = models.TextField('way back', max_length=2000, blank=True)
    actual_hours = models.DecimalField('hours spent', max_digits=7, decimal_places=2, null=True, blank=True,
                                       validators=[MinValueValidator(0)])
    actual_cost = _money('actual one-time costs')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+',
                                   editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crypto_security_estimate'


class MigrationPlan(models.Model):
    DRAFT, APPROVED, WITHDRAWN = 'draft', 'approved', 'withdrawn'
    STATUSES = ((DRAFT, 'Draft'), (APPROVED, 'Approved'), (WITHDRAWN, 'Withdrawn'))

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    name = models.CharField(max_length=200)
    location = models.ForeignKey('locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+', verbose_name='only this site')
    scenario = models.CharField(max_length=10, choices=SCENARIOS, default='risk')
    budget = _money('budget', help_text='Leave empty if there is none yet. It never postpones urgent work.')
    hourly_rate = _money('hourly rate', help_text='Empty: hours have no price.')
    note = models.TextField(max_length=2000, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT, editable=False)
    # What was approved, as it was: later findings and estimates don't change it.
    approved_plan = models.JSONField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+',
                                   editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+',
                                    editable=False)
    approved_at = models.DateTimeField(null=True, blank=True, editable=False)
    project = models.ForeignKey('psa.Project', on_delete=models.SET_NULL, null=True, related_name='+', editable=False)
    quote = models.ForeignKey('psa.Quote', on_delete=models.SET_NULL, null=True, related_name='+', editable=False)

    objects = OrganizationManager()

    class Meta:
        db_table = 'crypto_security_plan'
        ordering = ['-created_at', '-pk']

    def __str__(self):
        return self.name

    def clean(self):
        if self.location_id:
            from customer360.sites import customer_locations
            if not customer_locations(self.organization).filter(pk=self.location_id).exists():
                raise ValidationError({'location': 'This site belongs to another customer.'})


class FindingTicket(models.Model):
    """A ticket for a finding. One ticket may cover several findings."""
    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, related_name='tickets')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='+')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'crypto_security_finding_ticket'
        ordering = ['-pk']
        constraints = [models.UniqueConstraint(fields=['finding', 'ticket'], name='crypto_finding_ticket')]
