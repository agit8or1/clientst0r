"""Control assessments, observations / evidence and value confirmations
(118.2; category detail added by 118.6-118.14, adapters by 118.24)."""
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from .. import vocab
from .base import CustomerScoped, Provenanced


def scope_key_for(scope_kind, location_id=None, zone_id=None, external_service_id=None, asset_id=None,
                  population=''):
    """Stable text key of a scope, used for uniqueness (NULLs never collide
    in a unique index, so the foreign keys alone cannot enforce it)."""
    if scope_kind == 'location':
        return f'location:{location_id}'
    if scope_kind == 'zone':
        return f'zone:{zone_id}'
    if scope_kind == 'service':
        return f'service:{external_service_id}'
    if scope_kind == 'asset':
        return f'asset:{asset_id}'
    if scope_kind == 'population':
        return f'population:{(population or "").strip().lower()[:80]}'
    return scope_kind  # customer, remote_workers


class ControlAssessment(CustomerScoped, Provenanced):
    """The current state of one control at one scope of a customer.

    The fields are the scoring engine's ``ControlResult`` (118.3), so
    ``to_control_result()`` is a straight mapping. ``state`` is the technical
    state; ``compensating`` and ``accepted_risk`` are separate flags, so
    accepting a risk never changes the technical state the engine scores
    (section 21). An AI-suggested value can never be ``verified_effective``
    (owner direction 2026-12-11)."""
    control = models.ForeignKey('threat_exposure.ControlDefinition', on_delete=models.PROTECT,
                                related_name='assessments')
    assessment = models.ForeignKey('threat_exposure.Assessment', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='control_assessments',
                                   help_text='The assessment that last changed this row.')
    scope_kind = models.CharField(max_length=16, choices=vocab.SCOPE_KINDS, default='customer')
    location = models.ForeignKey('locations.Location', on_delete=models.CASCADE, null=True, blank=True,
                                 related_name='+')
    zone = models.ForeignKey('monitoring.VLAN', on_delete=models.CASCADE, null=True, blank=True, related_name='+',
                             help_text='Network / VLAN / security zone.')
    external_service = models.ForeignKey('threat_exposure.ExternalService', on_delete=models.CASCADE, null=True,
                                         blank=True, related_name='control_assessments')
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    population = models.CharField(max_length=80, blank=True,
                                  help_text='User population or account type, e.g. "administrators".')
    scope_key = models.CharField(max_length=100, editable=False)

    # -- engine ControlResult fields
    state = models.CharField(max_length=24, choices=vocab.TECHNICAL_STATES, default='unknown', db_index=True,
                             help_text='Technical state. Accepted risk is the separate flag below.')
    coverage_numerator = models.PositiveIntegerField(null=True, blank=True)
    coverage_denominator = models.PositiveIntegerField(null=True, blank=True)
    enforcement = models.CharField(max_length=16, choices=vocab.ENFORCEMENT_CHOICES, blank=True,
                                   help_text='MFA and similar: enforced, enrolled only or available only.')
    protection_states = models.JSONField(
        default=list, blank=True, help_text='Protection ladder steps reached (vocab.PROTECTION_STATE_KEYS).')
    evidence_confidence = models.FloatField(null=True, blank=True,
                                            validators=[MinValueValidator(0.0), MaxValueValidator(1.0)],
                                            help_text='0..1 quality of the evidence; empty = engine default.')
    evidence_source = models.CharField(max_length=12, choices=vocab.EVIDENCE_SOURCES, default='technician')
    observed_at = models.DateTimeField(null=True, blank=True, help_text='When the state was last observed.')
    freshness_limit_days = models.PositiveIntegerField(
        null=True, blank=True, help_text='Older evidence is stale; empty = the engine limit per evidence source.')
    source_connected = models.BooleanField(
        null=True, blank=True, help_text='Integration-observed only: off = the source is disconnected (stale).')
    compensating = models.BooleanField(default=False, help_text='A documented compensating control applies.')
    accepted_risk = models.BooleanField(default=False,
                                        help_text='Formally accepted (needs the risk exception that records it). '
                                                  'Never changes the technical state or score.')
    justification = models.TextField(blank=True, help_text='Required when the state is not applicable.')

    # -- record keeping
    exception = models.ForeignKey('threat_exposure.RiskException', on_delete=models.SET_NULL, null=True,
                                  blank=True, related_name='control_assessments')
    not_applicable_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                          blank=True, related_name='+')
    last_verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    evidence_summary = models.TextField(blank=True)
    detail = models.JSONField(default=dict, blank=True, help_text='Category-specific detail.')
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['organization', 'control__category', 'control__sort_order', 'scope_key']
        indexes = [models.Index(fields=['organization', 'state'], name='te_ca_org_state'),
                   models.Index(fields=['organization', 'control'], name='te_ca_org_ctl')]
        constraints = [
            models.UniqueConstraint(fields=['organization', 'control', 'scope_key'], name='te_ca_unique_scope'),
            models.CheckConstraint(
                name='te_ca_coverage_le',
                condition=models.Q(coverage_numerator__isnull=True) | models.Q(coverage_denominator__isnull=True)
                | models.Q(coverage_numerator__lte=models.F('coverage_denominator'))),
            models.CheckConstraint(
                name='te_ca_ai_not_verified',
                condition=~models.Q(provenance='ai_suggested', state='verified_effective')),
        ]

    def __str__(self):
        return f'{self.control} @ {self.scope_key}'

    def compute_scope_key(self):
        return scope_key_for(self.scope_kind, self.location_id, self.zone_id, self.external_service_id,
                             self.asset_id, self.population)

    def save(self, *args, **kwargs):
        self.scope_key = self.compute_scope_key()
        super().save(*args, **kwargs)

    @property
    def engine_scope_id(self):
        """The engine's scope id: None for customer-wide rows."""
        return None if self.scope_kind == 'customer' else self.scope_key

    @property
    def display_state(self):
        """One of the 12 control states: accepted risk when accepted, else the
        technical state, read as stale once the evidence is older than its
        limit (the engine applies the same rule)."""
        if self.accepted_risk:
            return 'accepted_risk'
        if self.state not in ('unknown', 'not_applicable'):
            if self.source_connected is False:
                return 'stale'
            if self.observed_at and self.freshness_limit_days:
                if (timezone.now() - self.observed_at).days > self.freshness_limit_days:
                    return 'stale'
        return self.state

    @property
    def coverage_ratio(self):
        if self.coverage_numerator is None or not self.coverage_denominator:
            return None
        return self.coverage_numerator / self.coverage_denominator

    def to_control_result(self, as_of=None, importance=None):
        """The engine input for this row (threat_exposure.scoring.ControlResult)."""
        from ..scoring import ControlResult
        from ..scoring import constants as C
        control = self.control
        age = None
        if self.observed_at is not None:
            age = max(0.0, ((as_of or timezone.now()) - self.observed_at).total_seconds() / 86400.0)
        kwargs = {}
        if self.evidence_confidence is not None:
            kwargs['evidence_confidence'] = float(self.evidence_confidence)
        return ControlResult(
            control_id=control.key,
            category=control.category,
            state=C.ACCEPTED_RISK if self.accepted_risk else self.state,
            underlying_state=self.state if self.accepted_risk else None,
            scope_id=self.engine_scope_id,
            name=control.title,
            kind=control.key,
            importance=float(importance if importance is not None else control.weight),
            coverage_numerator=self.coverage_numerator,
            coverage_denominator=self.coverage_denominator,
            enforcement=self.enforcement or None,
            protection_states=tuple(self.protection_states or ()),
            evidence_source=self.evidence_source,
            provenance=self.provenance if self.provenance in C.PROVENANCES else C.PROVENANCE_MANUAL,
            evidence_age_days=age,
            observed_at=self.observed_at,
            freshness_limit_days=self.freshness_limit_days,
            source_connected=self.source_connected,
            compensating=self.compensating,
            accepted_risk=self.accepted_risk,
            justification=self.justification,
            override_key=control.critical_override or None,
            evidence=self.evidence_summary,
            remediation=control.guidance,
            **kwargs,
        )

    def clean(self):
        self.clean_provenance()
        errors = {}
        required = {'location': self.location_id, 'zone': self.zone_id, 'service': self.external_service_id,
                    'asset': self.asset_id, 'population': self.population}
        if self.scope_kind in required and not required[self.scope_kind]:
            errors['scope_kind'] = 'Pick the record this scope refers to.'
        if self.provenance == 'ai_suggested' and self.state == 'verified_effective':
            errors['state'] = 'An AI suggestion can never count as verified effective.'
        if self.state == 'not_applicable' and not (self.justification or '').strip():
            errors['justification'] = 'Not applicable needs a documented justification.'
        if (self.coverage_numerator is not None and self.coverage_denominator is not None
                and self.coverage_numerator > self.coverage_denominator):
            errors['coverage_numerator'] = 'Covered cannot exceed the total.'
        states = self.protection_states or []
        if not isinstance(states, (list, tuple)):
            errors['protection_states'] = 'A list of protection ladder steps.'
        else:
            bad = [k for k in states if k not in vocab.PROTECTION_STATE_KEYS]
            if bad:
                errors['protection_states'] = f'Unknown protection states: {", ".join(map(str, bad))}'
        if self.accepted_risk and self.exception_id is None:
            errors['exception'] = 'An accepted risk needs the risk exception that records it.'
        if errors:
            raise ValidationError(errors)
        self.check_same_customer(location=self.location, zone=self.zone, external_service=self.external_service,
                                 asset=self.asset, exception=self.exception, assessment=self.assessment)


class Observation(CustomerScoped):
    """One piece of evidence about a control (section 18). Append-only: a
    newer observation supersedes an older one; history is never erased, and a
    disconnected integration adds nothing (it never marks a control healthy).
    `raw_payload` must be stored redacted (no credentials)."""
    control = models.ForeignKey('threat_exposure.ControlDefinition', on_delete=models.PROTECT, null=True,
                                blank=True, related_name='observations')
    control_assessment = models.ForeignKey(ControlAssessment, on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name='observations')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    external_service = models.ForeignKey('threat_exposure.ExternalService', on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='observations')
    source = models.CharField(max_length=24, choices=vocab.OBSERVATION_SOURCES, default='manual')
    adapter_key = models.CharField(max_length=60, blank=True,
                                   help_text='Integration adapter that produced it (118.24), empty for manual.')
    observed_at = models.DateTimeField(default=timezone.now)
    last_sync_at = models.DateTimeField(null=True, blank=True,
                                        help_text='Last successful synchronization of the source.')
    raw_status = models.CharField(max_length=120, blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    normalized_status = models.CharField(max_length=24, choices=vocab.TECHNICAL_STATES, default='unknown')
    confidence = models.PositiveSmallIntegerField(default=50, validators=[MaxValueValidator(100)])
    is_confirmed = models.BooleanField(default=False,
                                       help_text='Confirmed event or fact; off = estimate or unverified.')
    fresh_until = models.DateTimeField(null=True, blank=True)
    evidence_reference = models.CharField(max_length=500, blank=True,
                                          help_text='Record reference or URL path of the evidence.')
    evidence_document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='+')
    attachment = models.ForeignKey('files.Attachment', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', help_text='Uploaded through the private file store.')
    superseded_by = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    note = models.TextField(blank=True)

    class Meta:
        ordering = ['-observed_at', '-pk']
        indexes = [models.Index(fields=['organization', 'control', '-observed_at'], name='te_obs_org_ctl_time'),
                   models.Index(fields=['organization', 'adapter_key'], name='te_obs_org_adapter')]

    def __str__(self):
        return f'{self.get_source_display()} {self.observed_at:%Y-%m-%d}: {self.normalized_status}'

    def is_fresh(self, now=None):
        return self.fresh_until is None or self.fresh_until > (now or timezone.now())

    def clean(self):
        self.check_same_customer(control_assessment=self.control_assessment, asset=self.asset,
                                 external_service=self.external_service, evidence_document=self.evidence_document,
                                 attachment=self.attachment)


class ValueConfirmation(CustomerScoped):
    """Append-only trail of provenance changes on a Provenanced record:
    a technician confirming an AI suggestion or a self-reported answer, one
    at a time or in bulk (threat_exposure.provenance.confirm)."""
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name='+')
    object_id = models.PositiveBigIntegerField()
    target = GenericForeignKey('content_type', 'object_id')
    from_provenance = models.CharField(max_length=24, choices=vocab.PROVENANCE_CHOICES)
    to_provenance = models.CharField(max_length=24, choices=vocab.PROVENANCE_CHOICES)
    sources = models.JSONField(default=list, blank=True)
    bulk_batch = models.CharField(max_length=36, blank=True, help_text='Shared by rows confirmed together.')
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'content_type', 'object_id'], name='te_conf_target')]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError('Confirmation records cannot be changed.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Confirmation records cannot be deleted.')
