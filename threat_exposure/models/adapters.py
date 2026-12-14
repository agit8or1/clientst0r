"""Integration adapter runs and observation conflicts (118.24).

The observations themselves are the foundation's append-only ``Observation``
rows (118.2). This module adds:

* ``AdapterRun``: the outcome of the last run of one adapter for one customer
  (counts and the source lines with their last successful sync), so the
  status page reads stored rows instead of evaluating sources while it
  renders;
* ``ObservationConflict``: a review task raised when an integration
  disagrees with a person's answer, or two integrations disagree, about the
  same control and scope. A conflict never changes the answer; a holder of
  ``threat_verify_controls`` resolves it (keep the answer, with a reason, or
  accept the observation) and the resolution is audited.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from .base import CustomerScoped

CONFLICT_KINDS = (
    ('answer', 'Integration disagrees with the recorded answer'),
    ('sources', 'Two integrations disagree'),
)
CONFLICT_STATUSES = (
    ('open', 'Needs review'),
    ('resolved', 'Resolved'),
    ('cleared', 'Cleared: the sources agree again'),
)
CONFLICT_RESOLUTIONS = (
    ('', 'Not resolved'),
    ('kept_answer', 'Recorded answer kept'),
    ('accepted_observation', 'Observation accepted'),
    ('agreed', 'Sources agree again'),
)


class AdapterRun(CustomerScoped):
    """Latest run of one adapter for one customer (updated in place)."""
    adapter_key = models.CharField(max_length=60)
    ran_at = models.DateTimeField(default=timezone.now)
    ok = models.BooleanField(default=True)
    error = models.CharField(max_length=500, blank=True)
    proposals = models.PositiveIntegerField(default=0, help_text='Values the adapter read from stored records.')
    updated = models.PositiveIntegerField(default=0, help_text='Unanswered or pre-filled rows written.')
    kept = models.PositiveIntegerField(default=0, help_text="Rows kept because a person answered them.")
    observations = models.PositiveIntegerField(default=0, help_text='New observations appended.')
    sources = models.JSONField(default=list, blank=True,
                               help_text='[{name, at (ISO), connected, stale, note}] at the time of the run.')
    # 119.5: the inventory writers' incremental stamp (source row counts and latest sync times); a run with an
    # unchanged stamp writes nothing.
    checkpoint = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['organization', 'adapter_key']
        constraints = [models.UniqueConstraint(fields=['organization', 'adapter_key'], name='te_adrun_unique')]

    def __str__(self):
        return f'{self.adapter_key} @ {self.ran_at:%Y-%m-%d %H:%M}'


class ObservationConflict(CustomerScoped):
    """A disagreement about one control row (control and scope)."""
    control = models.ForeignKey('threat_exposure.ControlDefinition', on_delete=models.PROTECT, related_name='+')
    control_assessment = models.ForeignKey('threat_exposure.ControlAssessment', on_delete=models.CASCADE,
                                           related_name='conflicts')
    kind = models.CharField(max_length=10, choices=CONFLICT_KINDS, default='answer')
    adapter_key = models.CharField(max_length=60, help_text='Adapter whose observation disagrees.')
    other_adapter_key = models.CharField(max_length=60, blank=True, help_text='The second adapter (sources).')
    observation = models.ForeignKey('threat_exposure.Observation', on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+')
    other_observation = models.ForeignKey('threat_exposure.Observation', on_delete=models.SET_NULL, null=True,
                                          blank=True, related_name='+')
    recorded_state = models.CharField(max_length=24, help_text='The answer (or first source) at detection.')
    recorded_provenance = models.CharField(max_length=24, blank=True)
    observed_state = models.CharField(max_length=24, help_text='What the integration observed.')
    summary = models.CharField(max_length=500, blank=True)
    detected_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=10, choices=CONFLICT_STATUSES, default='open', db_index=True)
    resolution = models.CharField(max_length=24, choices=CONFLICT_RESOLUTIONS, blank=True)
    resolution_note = models.TextField(blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-detected_at', '-pk']
        indexes = [models.Index(fields=['organization', 'status'], name='te_conf_org_status'),
                   models.Index(fields=['organization', 'control_assessment', 'status'], name='te_conf_org_row')]

    def __str__(self):
        return f'{self.control} ({self.control_assessment.scope_key}): {self.recorded_state} / {self.observed_state}'

    @property
    def is_open(self):
        return self.status == 'open'
