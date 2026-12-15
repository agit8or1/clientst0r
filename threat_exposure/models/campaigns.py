"""Remediation campaigns (Phase 119; tables by 119.2, behaviour by 119.18,
spec section 18).

A campaign is install-wide (one threat across many customers); each customer
is a `CampaignTarget` row (CustomerScoped), so a technician only ever sees the
targets of the customers they reach. Tickets come from the 118.17 finding
actions (threat_exposure.remediation), never from
assets.Vulnerability.create_remediation_ticket (AUDIT bug B1).
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .base import CustomerScoped

CAMPAIGN_PRIORITIES = (('emergency', 'Emergency'), ('high', 'High'), ('normal', 'Normal'), ('low', 'Low'))
CAMPAIGN_STATUSES = (('draft', 'Draft'), ('active', 'Active'), ('paused', 'Paused'),
                     ('completed', 'Completed'), ('cancelled', 'Cancelled'))
TARGET_STATUSES = (('pending', 'Pending'), ('notified', 'Notified'), ('acknowledged', 'Acknowledged'),
                   ('in_progress', 'In progress'), ('completed', 'Completed'), ('verified', 'Verified'),
                   ('not_applicable', 'Not applicable'), ('cancelled', 'Cancelled'))


class RemediationCampaign(models.Model):
    title = models.CharField(max_length=200)
    threat = models.ForeignKey('threat_exposure.Threat', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='campaigns')
    priority = models.CharField(max_length=10, choices=CAMPAIGN_PRIORITIES, default='normal')
    deadline = models.DateField(null=True, blank=True)
    instructions = models.TextField(blank=True)
    checklist = models.JSONField(default=list, blank=True)
    communication_draft = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=CAMPAIGN_STATUSES, default='draft', db_index=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title


class CampaignTarget(CustomerScoped):
    campaign = models.ForeignKey(RemediationCampaign, on_delete=models.CASCADE, related_name='targets')
    assets = models.ManyToManyField('assets.Asset', blank=True, related_name='+')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # 119.18: the customer's PSA project for this campaign (one per target, this customer only).
    project = models.ForeignKey('psa.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    finding = models.ForeignKey('threat_exposure.Finding', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    status = models.CharField(max_length=14, choices=TARGET_STATUSES, default='pending')
    # Exposure timeline milestones (spec 18 SLA metrics).
    disclosed_at = models.DateTimeField(null=True, blank=True)
    detected_at = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    note = models.TextField(blank=True)
    # 119.18: completion evidence, exceptions and escalation.
    evidence = models.TextField(blank=True, help_text='How the remediation was verified (required to verify).')
    exception_reason = models.TextField(blank=True)
    exception_until = models.DateField(null=True, blank=True)
    exception_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    escalated_at = models.DateTimeField(null=True, blank=True)
    escalation_note = models.TextField(blank=True)

    class Meta:
        ordering = ['campaign', 'organization']
        constraints = [models.UniqueConstraint(fields=['campaign', 'organization'], name='te_ctarget_unique')]
        indexes = [models.Index(fields=['organization', 'status'], name='te_ctarget_org_status')]

    def __str__(self):
        return f'{self.campaign_id} @ {self.organization_id}'

    def clean(self):
        self.check_same_customer(ticket=self.ticket, finding=self.finding, project=self.project)
        if self.status == 'verified' and not self.verified_by_id:
            raise ValidationError({'verified_by': 'Verification records who verified it.'})
        if self.status == 'verified' and not (self.evidence or '').strip():
            raise ValidationError({'evidence': 'Verification needs evidence.'})
