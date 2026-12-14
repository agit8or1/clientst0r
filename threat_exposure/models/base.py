"""Shared bases of the Threat & Exposure models (118.2).

Every customer-scoped model carries `organization` (the customer, core.
Organization) for tenant isolation and is read through
threat_exposure.access. Install-wide reference data (settings, scoring
configuration, the control catalog, industry templates) has no customer: one
MSP per install.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.utils import timezone

from core.models import Organization
from core.utils import OrganizationManager

from .. import vocab


class CustomerScoped(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+',
                                     help_text='The customer this record belongs to.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    objects = OrganizationManager()

    class Meta:
        abstract = True

    def check_same_customer(self, **related):
        """ValidationError when a linked record belongs to another customer."""
        errors = {}
        for name, obj in related.items():
            if obj is None:
                continue
            org_id = getattr(obj, 'organization_id', None)
            if org_id is not None and org_id != self.organization_id:
                errors[name] = 'This record belongs to another customer.'
        if errors:
            raise ValidationError(errors)


class Provenanced(models.Model):
    """Where an answer or value came from, and who confirmed it (owner
    direction 2026-12-11). `ai_suggested` values count in the score, labelled,
    lower evidence confidence and keep the result provisional until a
    technician confirms them; they never count as verified effective.
    Confirming moves the provenance to `technician_verified`, records who and
    when, and writes a ValueConfirmation row and an audit entry
    (threat_exposure.provenance.confirm)."""
    provenance = models.CharField(max_length=24, choices=vocab.PROVENANCE_CHOICES, default='unknown',
                                  db_index=True)
    provenance_sources = models.JSONField(
        default=list, blank=True,
        help_text='The records a value was drafted or observed from: [{"type": "assets.Asset", "id": 1, '
                  '"label": "..."}]. Required for AI suggestions.')
    provenance_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+', editable=False)
    confirmed_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        abstract = True

    @property
    def is_unconfirmed(self):
        return self.provenance in vocab.UNCONFIRMED_PROVENANCE

    def clean_provenance(self):
        if self.provenance == 'ai_suggested' and not self.provenance_sources:
            raise ValidationError({'provenance_sources': 'An AI suggestion must name the records it used.'})

    def set_provenance(self, provenance, sources=None):
        if provenance not in vocab.PROVENANCE_KEYS:
            raise ValueError(provenance)
        self.provenance = provenance
        self.provenance_sources = list(sources or [])
        self.provenance_at = timezone.now()
        if provenance != 'technician_verified':
            self.confirmed_by = None
            self.confirmed_at = None


class EvidenceFields(models.Model):
    """119.2: the evidence vocabulary shared by every observation table, so
    control evidence (Observation, 118.2 / 118.24) and technology evidence
    (InventoryObservation, 119.5) never drift (spec section 7: source,
    source record, observed, last successful synchronization, confidence,
    freshness, evidence reference). Append-only: a newer observation
    supersedes an older one and history is never erased; a disconnected
    source adds nothing and never implies a secure condition."""
    source = models.CharField(max_length=24, choices=vocab.OBSERVATION_SOURCES, default='manual')
    adapter_key = models.CharField(max_length=60, blank=True,
                                   help_text='Integration adapter that produced it (118.24), empty for manual.')
    observed_at = models.DateTimeField(default=timezone.now)
    last_sync_at = models.DateTimeField(null=True, blank=True,
                                        help_text='Last successful synchronization of the source.')
    confidence = models.PositiveSmallIntegerField(default=50, validators=[MaxValueValidator(100)])
    fresh_until = models.DateTimeField(null=True, blank=True)
    evidence_reference = models.CharField(max_length=500, blank=True,
                                          help_text='Record reference or URL path of the evidence.')
    superseded_by = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    EVIDENCE_FIELD_NAMES = ('source', 'adapter_key', 'observed_at', 'last_sync_at', 'confidence', 'fresh_until',
                            'evidence_reference', 'superseded_by')

    class Meta:
        abstract = True

    def is_fresh(self, now=None):
        return self.fresh_until is None or self.fresh_until > (now or timezone.now())

    def is_stale(self, now=None):
        """Stale evidence is never "not affected" or healthy (PROGRAM section 1.3)."""
        return not self.is_fresh(now)
