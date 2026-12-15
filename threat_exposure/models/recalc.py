"""Background recalculation queue and category applicability decisions
(118.4 / 118.5 engine adapter).

* RecalculationRequest: one row per customer whose stored score is out of
  date. Saves on the assessment pages add or refresh it; the background
  command (`manage.py threat_exposure_recalculate`) or "Recalculate now"
  computes the score and removes it. Nothing is computed while a page renders
  unless the customer is small (threat_exposure.recalc.request).
* CategoryApplicabilityDecision: a whole category marked not applicable for a
  customer. It needs a justification and an approval (SCORING.md "Not
  applicable"); only an approved decision reaches the engine. Decisions are
  never deleted: revoking keeps the row.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .. import vocab
from .base import CustomerScoped


class RecalculationRequest(CustomerScoped):
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='threat_recalculation_request')
    requested_at = models.DateTimeField(db_index=True)
    reason = models.CharField(max_length=255, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=500, blank=True)

    class Meta:
        verbose_name = 'threat score recalculation request'
        ordering = ['requested_at']

    def __str__(self):
        return f'Recalculate {self.organization} ({self.reason or "changed"})'


class CategoryApplicabilityDecision(CustomerScoped):
    """The one category-level not-applicable record (SCORING.md "Not
    applicable"), shared by every area page (profile, identity / endpoint /
    email / cloud, network, backup / monitoring / governance).

    A request needs ``threat_edit_assessments`` and a justification; approving
    or rejecting needs ``threat_approve_exceptions`` held by someone other
    than the requester (a superuser may approve their own). Only an approved
    row reaches the engine (``to_engine()``), through
    ``threat_exposure.applicability``. At most one pending or approved row per
    customer and category. Rows are never deleted: revoking keeps history."""
    STATUSES = (('pending', 'Awaiting approval'), ('approved', 'Approved'), ('rejected', 'Rejected'),
                ('revoked', 'Revoked'))
    OPEN_STATUSES = ('pending', 'approved')
    category = models.CharField(max_length=24, choices=vocab.CATEGORY_CHOICES)
    justification = models.TextField()
    status = models.CharField(max_length=10, choices=STATUSES, default='pending', db_index=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['organization', 'category', '-created_at']
        indexes = [models.Index(fields=['organization', 'category', 'status'], name='te_catna_org_cat')]
        constraints = [models.UniqueConstraint(
            fields=['organization', 'category'], condition=models.Q(status__in=('pending', 'approved')),
            name='te_catna_one_open')]

    def __str__(self):
        return f'{self.get_category_display()} not applicable ({self.get_status_display()})'

    @property
    def is_active(self):
        return self.status == 'approved'

    @property
    def is_pending(self):
        return self.status == 'pending'

    def clean(self):
        if not (self.justification or '').strip():
            raise ValidationError({'justification': 'Not applicable needs a documented justification.'})
        if self.category not in vocab.CATEGORY_KEYS:
            raise ValidationError({'category': 'Only scored categories can be marked not applicable.'})

    def to_engine(self):
        """The engine input; only meaningful for an approved row."""
        from ..scoring import CategoryApplicability
        approver = self.decided_by.get_username() if self.decided_by_id else ''
        return CategoryApplicability(category=self.category, applicable=False, justification=self.justification,
                                     approved_by=approver)

    def delete(self, *args, **kwargs):
        raise ValidationError('Applicability decisions are kept as history: revoke instead of deleting.')


class ImpactReassessment(models.Model):
    """119.12: a queued threat intelligence reassessment (customer impact
    correlation, 119.10). One open row per key, coalescing every trigger:

    * ``customer:<id>``  re-correlate one customer (inventory, documentation,
      controls, verification or a resolved remediation changed);
    * ``threats``        re-correlate the customers that may be affected by
      these threats (``threat_ids``; an advisory arrived or changed,
      exploitation became known, EPSS moved, a fix was published).

    Install-wide (the ``threats`` row has no customer); processed in bounded
    batches by the ``ti_correlate`` task (threat_exposure.ti_reassess), never
    in a page request. A row is deleted once processed; a failure keeps it
    with the error and an attempt count."""
    key = models.CharField(max_length=40, unique=True)
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty for a threat-driven request.')
    threat_ids = models.JSONField(default=list, blank=True, help_text='Threats to re-correlate (threat requests).')
    reasons = models.JSONField(default=list, blank=True, help_text='Distinct trigger reasons (bounded).')
    requested_at = models.DateTimeField(db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['requested_at', 'pk']
        verbose_name = 'threat intelligence reassessment request'

    def __str__(self):
        return self.key
