"""Engine inputs kept with the latest score and saved remediation plans
(118.20 threat scenarios / 118.21 what-if remediation planner).

Direction: every score here is 0-100 and higher means MORE risk. A plan's
scores are PROJECTED: they come from re-running the deterministic engine on
the stored inputs with the chosen remediations applied, and they are never
mixed with real results (ScoreResult / AssessmentSnapshot). The actual score
changes only when remediation is recorded and verified.
"""
from django.db import models

from .base import CustomerScoped

PLAN_STATUSES = (('active', 'Active'), ('archived', 'Archived'))


class ScoreEngineData(CustomerScoped):
    """The exact engine inputs and model of one ScoreResult (snapshot_codec
    packed text), so the planner re-runs the engine on what was scored. Only
    the customer's latest result keeps a row (recalc deletes older ones);
    snapshots carry their own copy and saved plans their own projection."""
    result = models.OneToOneField('threat_exposure.ScoreResult', on_delete=models.CASCADE,
                                  related_name='engine_data')
    format = models.PositiveSmallIntegerField(default=1)
    inputs = models.TextField(help_text='snapshot_codec.pack(AssessmentInputs)')
    model = models.TextField(help_text='snapshot_codec.pack(ScoringModel)')
    inputs_hash = models.CharField(max_length=64)

    class Meta:
        verbose_name = 'score engine data'
        verbose_name_plural = 'score engine data'

    def __str__(self):
        return f'Engine inputs of result {self.result_id}'

    def engine_inputs(self):
        from ..snapshot_codec import unpack
        return unpack(self.inputs)

    def engine_model(self):
        from ..snapshot_codec import unpack
        return unpack(self.model)


class RemediationPlan(CustomerScoped):
    """A saved what-if plan: the chosen remediations and their PROJECTED
    effect. Never a real result; the actual score is unchanged."""
    name = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=PLAN_STATUSES, default='active', db_index=True)
    based_on = models.ForeignKey('threat_exposure.ScoreResult', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+', help_text='The stored result whose inputs were projected.')
    inputs_hash = models.CharField(max_length=64, blank=True)
    model_version = models.CharField(max_length=20, blank=True)
    scenario_model_version = models.CharField(max_length=24, blank=True)
    config_revision = models.PositiveIntegerField(default=1)
    items = models.JSONField(default=list, blank=True,
                             help_text='Chosen remediations: [{id, kind, ref, scope_id, label, finding_id, ...}].')
    current_score = models.PositiveSmallIntegerField(null=True, blank=True,
                                                     help_text='Engine score of the stored inputs (no AI adjustment).')
    projected_score = models.PositiveSmallIntegerField(null=True, blank=True,
                                                       help_text='Projected engine score after the plan.')
    current_band = models.CharField(max_length=20, blank=True)
    projected_band = models.CharField(max_length=20, blank=True)
    projected_insufficient = models.BooleanField(default=False)
    reduction = models.FloatField(default=0.0, help_text='Projected points of residual risk removed (positive = less risk).')
    labor_hours = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    one_time_cost = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    monthly_cost = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    projection = models.JSONField(default=dict, blank=True,
                                  help_text='Categories, scenarios, remaining overrides and findings, the order.')
    conversions = models.JSONField(default=list, blank=True,
                                   help_text='Tickets, projects and quotes linked through the findings.')

    class Meta:
        ordering = ['organization', '-created_at']
        indexes = [models.Index(fields=['organization', 'status', '-created_at'], name='te_plan_org_status')]

    def __str__(self):
        return f'{self.name} (projected)'

    @property
    def is_projected(self):
        """Always True: a plan never holds an actual score."""
        return True
