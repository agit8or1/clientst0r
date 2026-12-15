"""Input dataclasses for the scoring engine.

The engine never reads the database or the clock. Callers (the Django layer) translate model rows into these
immutable records and pass `as_of` explicitly. Levels are 1..5 (1 = lowest, 5 = highest).
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping, Optional, Tuple

from . import constants as C


@dataclass(frozen=True)
class CustomerProfile:
    industry: str = ''
    template: str = ''
    business_impact: int = 3      # 1..5 impact of a disruption on the business
    data_sensitivity: int = 3     # 1..5 most sensitive data class held
    criticality: int = 3          # 1..5 overall customer criticality
    # Exposure used for customer-wide controls (no asset scope), e.g. tenant-wide email or identity settings.
    default_exposure: Optional[str] = None
    # Provenance of the profile answers. Unconfirmed (AI-suggested / customer self-reported) keeps the result
    # provisional until a technician confirms them.
    provenance: str = C.PROVENANCE_MANUAL


@dataclass(frozen=True)
class Scope:
    """An asset, external service, location, network or other unit that controls and findings apply to."""
    scope_id: str
    name: str = ''
    kind: str = 'asset'           # asset / service / location / network / tenant / ...
    criticality: int = 3          # 1..5
    exposure: str = C.EXPOSURE_INTERNAL
    public_access_purpose: Optional[str] = None
    data_sensitivity: Optional[int] = None  # overrides the profile when set
    dependency_count: int = 0     # number of business processes / systems depending on it


@dataclass(frozen=True)
class CategoryApplicability:
    """Marks a whole category not applicable. Ignored (and reported) without a justification."""
    category: str
    applicable: bool = True
    justification: str = ''
    approved_by: str = ''


@dataclass(frozen=True)
class ControlResult:
    control_id: str
    category: str
    state: str = C.UNKNOWN
    scope_id: Optional[str] = None  # None = customer-wide
    name: str = ''
    kind: str = ''                  # control type, e.g. 'mfa_enforcement', 'geo_restriction' (defaults to id)
    importance: float = 1.0         # weight of this control inside its category
    # Coverage (identity, endpoint, ...): e.g. MFA enforced for 24 of 50 users.
    coverage_numerator: Optional[int] = None
    coverage_denominator: Optional[int] = None
    enforcement: Optional[str] = None  # enforced / enrolled_only / available_only (MFA and similar)
    # Protection-state ladder flags (purchased ... verified_effective, alert_delivery_validated).
    protection_states: Tuple[str, ...] = ()
    evidence_confidence: float = 0.7   # 0..1 quality of the evidence source
    evidence_source: str = 'technician'  # integration / scan / technician / document / customer
    # Who supplied the answer: ai_suggested / manual / customer_self_reported / integration_observed /
    # technician_verified. Unconfirmed answers are capped at enabled-but-unverified credit.
    provenance: str = C.PROVENANCE_MANUAL
    evidence_age_days: Optional[float] = None
    observed_at: Optional[datetime] = None
    freshness_limit_days: Optional[int] = None
    source_connected: Optional[bool] = None  # False = integration disconnected: observation is stale
    compensating: bool = False
    accepted_risk: bool = False
    underlying_state: Optional[str] = None  # technical state behind an 'accepted_risk' state
    justification: str = ''                 # required when state is not_applicable
    override_key: Optional[str] = None      # a confirmed failing state triggers this critical override
    evidence: str = ''
    remediation: str = ''

    @property
    def control_kind(self):
        return self.kind or self.control_id


@dataclass(frozen=True)
class Finding:
    finding_id: str
    category: str
    severity: str = C.SEVERITY_MEDIUM
    scope_id: Optional[str] = None
    title: str = ''
    dedup_key: str = ''              # identical findings across categories / sources share a key
    status: str = C.FINDING_OPEN
    accepted_risk: bool = False
    known_exploited: bool = False
    override_key: Optional[str] = None
    source: str = ''
    evidence: str = ''
    remediation: str = ''

    @property
    def key(self):
        return self.dedup_key or self.finding_id


@dataclass(frozen=True)
class Incident:
    incident_id: str
    scope_id: Optional[str] = None
    severity: str = C.SEVERITY_HIGH
    status: str = C.INCIDENT_ACTIVE
    confirmed_compromise: bool = False
    title: str = ''
    evidence: str = ''


@dataclass(frozen=True)
class ThreatIntelMatch:
    match_id: str
    advisory_id: str
    scope_id: Optional[str] = None
    status: str = C.INTEL_REQUIRES_VERIFICATION
    known_exploited: bool = False
    severity: str = C.SEVERITY_HIGH
    category: str = C.ENDPOINT
    title: str = ''
    dedup_key: str = ''
    evidence: str = ''
    remediation: str = ''
    # 119.11 (model tea-2026.2): the threat's signals, combined by threat_exposure.ti_scoring into `weight`
    # (a multiplier of the likelihood bump, clamped by the model), kept for the explanation.
    weight: float = 1.0
    epss: Optional[float] = None
    ransomware: bool = False
    evidence_state: str = ''          # sufficient / insufficient / conflicting / stale
    exposure: str = ''                # internet_facing / restricted / internal / unknown
    affected_items: int = 1           # inventory items of this threat on this scope (counted once)
    reasons: Tuple[str, ...] = ()     # why the weight is what it is
    # 119.11 (model tea-2026.3, intel_method 'contextual'): True while "Risk score contribution" is on, so the
    # engine also weighs the customer's unresolved incidents, the scope's data sensitivity and affected_items.
    context_weighting: bool = False

    @property
    def key(self):
        return self.dedup_key or '%s:%s' % (self.advisory_id, self.scope_id or '')


@dataclass(frozen=True)
class ScoreAdjustment:
    """An AI-proposed adjustment of the engine score (OPTIONAL AI). Bounds are enforced by the engine.

    `based_on` is `inputs_fingerprint()` of the answers the adjustment was made for; when the answers change the
    adjustment is stale and dropped.
    """
    points: float
    reason: str = ''
    source: str = 'ai'               # source tag, e.g. 'ai:<provider>'
    decision: str = 'pending'        # pending / accepted / rejected / reverted
    model_version: str = ''          # AI model and prompt versions, recorded for audit
    prompt_version: str = ''
    decided_by: str = ''
    decided_at: Optional[datetime] = None
    cited_records: Tuple[str, ...] = ()
    based_on: str = ''


@dataclass(frozen=True)
class AssessmentInputs:
    profile: CustomerProfile = field(default_factory=CustomerProfile)
    scopes: Tuple[Scope, ...] = ()
    controls: Tuple[ControlResult, ...] = ()
    findings: Tuple[Finding, ...] = ()
    incidents: Tuple[Incident, ...] = ()
    intel: Tuple[ThreatIntelMatch, ...] = ()
    applicability: Tuple[CategoryApplicability, ...] = ()
    # Controls the assessment template expects per category (for completeness); missing ones count as unanswered.
    expected_controls: Mapping[str, int] = field(default_factory=dict)
    as_of: Optional[datetime] = None
    adjustment: Optional[ScoreAdjustment] = None
