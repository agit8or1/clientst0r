"""Documentation gaps and the verification queue (Phase 119; tables by
119.2, behaviour by 119.16, spec section 19). Customer-scoped: missing
information lowers coverage and confidence; it never makes a customer look
safer."""
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Q

from .base import CustomerScoped

GAP_SEVERITIES = (('high', 'High'), ('medium', 'Medium'), ('low', 'Low'))
COVERAGE_EFFECTS = (('coverage', 'Lowers intelligence coverage'), ('confidence', 'Lowers evidence confidence'),
                    ('provisional', 'Keeps the result provisional'), ('none', 'Informational'))
GAP_STATUSES = (('open', 'Open'), ('resolved', 'Resolved'), ('dismissed', 'Dismissed'))
TASK_STATUSES = (('open', 'Open'), ('in_progress', 'In progress'), ('done', 'Done'), ('dismissed', 'Dismissed'))


class VerificationTask(CustomerScoped):
    rule_key = models.CharField(max_length=60)
    title = models.CharField(max_length=200)
    detail = models.TextField(blank=True)
    target_content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True,
                                            related_name='+')
    target_object_id = models.PositiveBigIntegerField(null=True, blank=True)
    target = GenericForeignKey('target_content_type', 'target_object_id')
    match = models.ForeignKey('threat_exposure.AdvisoryMatch', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    inventory_observation = models.ForeignKey('threat_exposure.InventoryObservation', on_delete=models.SET_NULL,
                                              null=True, blank=True, related_name='+')
    conflict = models.ForeignKey('threat_exposure.ObservationConflict', on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name='+')
    status = models.CharField(max_length=12, choices=TASK_STATUSES, default='open')
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    due_on = models.DateField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)
    result = models.TextField(blank=True)
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['status', 'due_on', '-created_at']
        indexes = [models.Index(fields=['organization', 'status'], name='te_vtask_org_status'),
                   models.Index(fields=['assigned_to', 'status'], name='te_vtask_assignee')]

    def __str__(self):
        return self.title

    def clean(self):
        self.check_same_customer(match=self.match, inventory_observation=self.inventory_observation,
                                 conflict=self.conflict, ticket=self.ticket)


class DocumentationGap(CustomerScoped):
    rule_key = models.CharField(max_length=60, help_text='e.g. firmware_without_version, stale_inventory.')
    target_content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True,
                                            related_name='+')
    target_object_id = models.PositiveBigIntegerField(null=True, blank=True)
    target = GenericForeignKey('target_content_type', 'target_object_id')
    target_label = models.CharField(max_length=200, blank=True)
    severity = models.CharField(max_length=8, choices=GAP_SEVERITIES, default='medium')
    coverage_effect = models.CharField(max_length=12, choices=COVERAGE_EFFECTS, default='coverage')
    detail = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=GAP_STATUSES, default='open')
    first_detected_at = models.DateTimeField(auto_now_add=True)
    last_detected_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)
    verification_task = models.ForeignKey(VerificationTask, on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='gaps')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['status', 'severity', '-last_detected_at']
        indexes = [models.Index(fields=['organization', 'status', 'severity'], name='te_gap_org_status')]
        constraints = [models.UniqueConstraint(
            fields=['organization', 'rule_key', 'target_content_type', 'target_object_id'],
            condition=Q(status='open'), name='te_gap_open_unique')]

    def __str__(self):
        return f'{self.rule_key}: {self.target_label}'

    def clean(self):
        self.check_same_customer(verification_task=self.verification_task, ticket=self.ticket)
