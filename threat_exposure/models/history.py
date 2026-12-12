"""Score results, AI score adjustments and immutable snapshots (118.2;
118.3 computes results, 118.18 takes snapshots, 118.26 proposes
adjustments).

Direction: every score here is 0-100 and higher means MORE risk. An empty
score means "insufficient data", never zero risk.
"""
import hashlib
import json

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from .. import vocab
from .base import CustomerScoped

from ..scoring import constants as C

AI_ADJUSTMENT_MODES = vocab.AI_ADJUSTMENT_MODES
ADJUSTMENT_DECISIONS = vocab.ADJUSTMENT_DECISIONS
ADJUSTMENT_STATUSES = vocab.ADJUSTMENT_STATUSES
APPLIED_ADJUSTMENT_STATUSES = frozenset({'accepted', 'auto_applied'})
MAX_ADJUSTMENT_LIMIT = vocab.MAX_ADJUSTMENT_POINTS
# The engine's result-level adjustment status (constants.ADJ_STATUS_*).
ENGINE_ADJUSTMENT_STATUSES = (
    (C.ADJ_STATUS_NONE, 'No adjustment'), (C.ADJ_STATUS_OFF, 'Setting off'), (C.ADJ_STATUS_PROPOSED, 'Proposed'),
    (C.ADJ_STATUS_APPLIED, 'Applied'), (C.ADJ_STATUS_REJECTED, 'Rejected'), (C.ADJ_STATUS_REVERTED, 'Reverted'),
    (C.ADJ_STATUS_STALE, 'Stale'), (C.ADJ_STATUS_INSUFFICIENT, 'Insufficient data'),
)


def bounded_final_score(engine_score, points, max_points, floor=None):
    """Storage-side bound of an AI adjustment (owner direction section 4), the
    same rule as the engine's apply_adjustment: |points| <= max_points, never
    below a triggered critical-override floor, clamped to 0-100, rounded half
    up. None engine score (insufficient data) stays None: an adjustment never
    makes up a score."""
    from ..scoring import round_score
    if engine_score is None:
        return None
    limit = max(0.0, min(float(max_points), float(MAX_ADJUSTMENT_LIMIT)))
    pts = max(-limit, min(limit, float(points)))
    target = float(engine_score) + pts
    if floor is not None:
        target = max(target, float(floor))
    return round_score(target)


def stored_adjustment_status(engine_status, decision):
    """The stored status from the engine's result status, the decision and
    the mode: an applied adjustment nobody accepted was auto-applied."""
    if engine_status == C.ADJ_STATUS_APPLIED:
        return 'accepted' if decision == C.ADJ_ACCEPTED else 'auto_applied'
    return {C.ADJ_STATUS_PROPOSED: 'proposed', C.ADJ_STATUS_REJECTED: 'rejected',
            C.ADJ_STATUS_REVERTED: 'reverted', C.ADJ_STATUS_STALE: 'stale'}.get(engine_status, '')


def category_scores_from(breakdown):
    """{category: {"residual", "band", "completeness", "applicable"}} from a
    stored "Why this score?" breakdown (118.19 dashboard columns). Higher
    residual = more risk; a not-applicable category has no residual."""
    out = {}
    for cat in (breakdown or {}).get('categories', []) or []:
        key = cat.get('category')
        if not key:
            continue
        applicable = bool(cat.get('applicable', True))
        out[key] = {'residual': cat.get('residual') if applicable else None, 'band': cat.get('band') or '',
                    'completeness': cat.get('completeness'), 'applicable': applicable}
    return out


class CustomerThreatSettings(CustomerScoped):
    """Per-customer overrides of install settings. Empty = inherit."""
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='threat_settings')
    ai_adjustment_mode = models.CharField(max_length=12, choices=AI_ADJUSTMENT_MODES, blank=True)
    ai_adjustment_max_points = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(MAX_ADJUSTMENT_LIMIT)])

    class Meta:
        verbose_name = 'customer threat & exposure settings'

    def __str__(self):
        return f'Threat & Exposure settings of {self.organization}'


class ScoreResult(CustomerScoped):
    """One engine computation for a customer (append-only): the stored
    AssessmentResult. `engine_score` is the deterministic engine result,
    `final_score` the residual after an applied AI adjustment. Both are
    empty when the data is insufficient."""
    assessment = models.ForeignKey('threat_exposure.Assessment', on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='score_results')
    computed_at = models.DateTimeField(auto_now_add=True, db_index=True)
    model_version = models.CharField(max_length=20, help_text='Engine model version, e.g. tea-2026.1.')
    config_revision = models.PositiveIntegerField(default=1)
    inputs_hash = models.CharField(max_length=64, help_text='inputs_fingerprint() of the engine inputs.')
    engine_score = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)],
                                                    help_text='Residual risk from the engine; empty = insufficient data.')
    inherent_score = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    residual_estimate = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(100)],
        help_text='Conservative estimate, computed even when the data is insufficient (staff view only).')
    uncertainty_low = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    uncertainty_high = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    band = models.CharField(max_length=20, default=C.BAND_INSUFFICIENT)
    technical_band = models.CharField(max_length=20, blank=True)
    completeness = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    confidence = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    insufficient_data = models.BooleanField(default=True)
    provisional = models.BooleanField(default=True)
    provisional_reasons = models.JSONField(default=list, blank=True)
    override_floor = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    breakdown = models.JSONField(default=dict, blank=True, help_text='The engine\'s "Why this score?" data.')
    adjustment = models.ForeignKey('threat_exposure.ScoreAdjustment', on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    adjustment_status = models.CharField(max_length=20, choices=ENGINE_ADJUSTMENT_STATUSES,
                                         default=C.ADJ_STATUS_NONE)
    applied_adjustment = models.FloatField(default=0.0)
    clamped = models.BooleanField(default=False)
    final_score = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    # 118.19: the per-category residuals of `breakdown`, kept small so the
    # MSP-wide dashboard reads them for every customer without loading the
    # full "Why this score?" tree. Filled on save (category_scores_from).
    category_scores = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        ordering = ['organization', '-computed_at']
        indexes = [models.Index(fields=['organization', '-computed_at'], name='te_result_org_time')]

    def __str__(self):
        return f'{self.organization} {self.final_score if self.final_score is not None else "insufficient data"}'

    @classmethod
    def from_engine(cls, organization, result, *, assessment=None, config_revision=1, adjustment=None,
                    breakdown=None):
        """An unsaved row from an engine AssessmentResult (a straight mapping)."""
        from ..scoring import inputs_fingerprint
        insufficient = bool(result.insufficient)
        return cls(
            organization=organization, assessment=assessment, model_version=result.model_version,
            config_revision=config_revision,
            inputs_hash=inputs_fingerprint(result.inputs) if result.inputs is not None else '',
            engine_score=None if insufficient else result.engine_score, inherent_score=result.inherent,
            residual_estimate=result.residual_estimate, uncertainty_low=result.uncertainty_low,
            uncertainty_high=result.uncertainty_high, band=result.band, technical_band=result.technical_band,
            completeness=round(result.completeness, 2), confidence=round(result.confidence, 2),
            insufficient_data=insufficient, provisional=result.provisional,
            provisional_reasons=list(result.provisional_reasons), override_floor=result.override_floor or None,
            breakdown=breakdown if breakdown is not None else {}, adjustment=adjustment,
            adjustment_status=result.adjustment_status, applied_adjustment=float(result.applied_adjustment),
            clamped=bool(result.clamped), final_score=None if insufficient else result.final_score,
        )

    def save(self, *args, **kwargs):
        if not self.category_scores and self.breakdown:
            self.category_scores = category_scores_from(self.breakdown)
        if self.insufficient_data:
            self.engine_score = None
            self.final_score = None
            self.band = C.BAND_INSUFFICIENT
        elif self.adjustment_status != C.ADJ_STATUS_APPLIED:
            self.final_score = self.engine_score
            self.applied_adjustment = 0.0
        super().save(*args, **kwargs)


class ScoreAdjustment(CustomerScoped):
    """An AI score adjustment (OPTIONAL AI, owner direction section 4): the
    engine's ScoreAdjustment input plus who decided and the stored outcome.
    The AI call and its UI are 118.26; this is the stored, audited record."""
    result = models.ForeignKey(ScoreResult, on_delete=models.CASCADE, related_name='adjustments')
    mode = models.CharField(max_length=12, choices=AI_ADJUSTMENT_MODES, default=C.AI_ADJUST_SUGGEST,
                            help_text='The effective mode when it was proposed.')
    engine_score = models.PositiveSmallIntegerField(validators=[MaxValueValidator(100)])
    points = models.FloatField(validators=[MinValueValidator(-MAX_ADJUSTMENT_LIMIT),
                                           MaxValueValidator(MAX_ADJUSTMENT_LIMIT)],
                               help_text='Signed points requested; the engine bounds them.')
    max_points = models.PositiveSmallIntegerField(validators=[MaxValueValidator(MAX_ADJUSTMENT_LIMIT)])
    override_floor = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    reason = models.TextField()
    source = models.CharField(max_length=80, default='ai', help_text="Source tag, e.g. 'ai:<provider>'.")
    cited_records = models.JSONField(default=list, help_text='Records and answers the reason cites.')
    model_version = models.CharField(max_length=120, help_text='AI model.')
    prompt_version = models.CharField(max_length=40)
    based_on = models.CharField(max_length=64, help_text='inputs_fingerprint() the adjustment was made for.')
    decision = models.CharField(max_length=10, choices=ADJUSTMENT_DECISIONS, default=C.ADJ_PENDING,
                                db_index=True)
    status = models.CharField(max_length=14, choices=ADJUSTMENT_STATUSES, default='proposed', db_index=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    final_score = models.PositiveSmallIntegerField(validators=[MaxValueValidator(100)])

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'status'], name='te_adj_org_status')]

    def __str__(self):
        return f'{self.points:+g} points ({self.get_status_display()})'

    def to_engine(self):
        """The engine's ScoreAdjustment input."""
        from ..scoring import ScoreAdjustment as EngineAdjustment
        return EngineAdjustment(
            points=float(self.points), reason=self.reason, source=self.source, decision=self.decision,
            model_version=self.model_version, prompt_version=self.prompt_version,
            decided_by=self.decided_by.get_username() if self.decided_by_id else '', decided_at=self.decided_at,
            cited_records=tuple(str(r) for r in (self.cited_records or ())), based_on=self.based_on)

    def clean(self):
        errors = {}
        if not (self.reason or '').strip():
            errors['reason'] = 'An adjustment needs a written reason.'
        if not self.cited_records:
            errors['cited_records'] = 'An adjustment must cite the records it relies on.'
        if abs(self.points) > self.max_points:
            errors['points'] = f'At most {self.max_points} points either way.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.final_score = bounded_final_score(self.engine_score, self.points, self.max_points,
                                               self.override_floor)
        super().save(*args, **kwargs)


class SnapshotImmutable(ValidationError):
    pass


class AssessmentSnapshot(CustomerScoped):
    """An immutable record of a customer's assessment at one moment: the full
    payload (control states, findings, exposure, scores) plus the model
    version and configuration revision, so a historical report reproduces it
    and a methodology change is told apart from a posture change. The AI
    adjustment is kept apart from the engine score so a trend can be drawn
    with or without it."""
    assessment = models.ForeignKey('threat_exposure.Assessment', on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='snapshots')
    result = models.ForeignKey(ScoreResult, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    previous = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    kind = models.CharField(max_length=20, choices=vocab.SNAPSHOT_KINDS, default='manual')
    taken_at = models.DateTimeField(auto_now_add=True, db_index=True)
    reason = models.CharField(max_length=255, blank=True)
    model_version = models.CharField(max_length=20)
    config_revision = models.PositiveIntegerField(default=1)
    engine_score = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    inherent_score = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    adjustment_points = models.FloatField(null=True, blank=True, help_text='Points applied after the bounds.')
    adjustment_decision = models.CharField(max_length=10, choices=ADJUSTMENT_DECISIONS, blank=True)
    adjustment_status = models.CharField(max_length=14, choices=ADJUSTMENT_STATUSES, blank=True)
    adjustment_reason = models.TextField(blank=True)
    adjustment_cited_records = models.JSONField(default=list, blank=True)
    adjustment_model_version = models.CharField(max_length=120, blank=True)
    adjustment_prompt_version = models.CharField(max_length=40, blank=True)
    adjustment_decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                              blank=True, related_name='+')
    adjustment_decided_at = models.DateTimeField(null=True, blank=True)
    final_score = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    completeness = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    confidence = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    insufficient_data = models.BooleanField(default=True)
    change_kind = models.CharField(max_length=12, default='posture',
                                   choices=[('posture', 'Posture change'), ('methodology', 'Methodology change'),
                                            ('both', 'Posture and methodology'), ('initial', 'First snapshot')])
    payload = models.JSONField(default=dict)
    payload_sha256 = models.CharField(max_length=64, editable=False)

    class Meta:
        ordering = ['organization', '-taken_at']
        indexes = [models.Index(fields=['organization', '-taken_at'], name='te_snap_org_time'),
                   models.Index(fields=['organization', 'kind'], name='te_snap_org_kind')]

    def __str__(self):
        return f'{self.get_kind_display()} snapshot {self.taken_at:%Y-%m-%d}'

    @staticmethod
    def hash_payload(payload):
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise SnapshotImmutable('Assessment snapshots are immutable.')
        if self.insufficient_data:
            self.engine_score = None
            self.final_score = None
        self.payload_sha256 = self.hash_payload(self.payload)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise SnapshotImmutable('Assessment snapshots are immutable.')

    def payload_intact(self):
        return self.payload_sha256 == self.hash_payload(self.payload)
