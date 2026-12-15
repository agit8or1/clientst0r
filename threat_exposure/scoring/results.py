"""Result dataclasses returned by the scoring engine. Higher score = higher risk (0 minimal, 100 maximum)."""

from dataclasses import dataclass
from typing import Any, Optional, Tuple


@dataclass(frozen=True)
class ControlExplanation:
    control_id: str
    name: str
    category: str
    scope_id: Optional[str]
    state: str                  # state as supplied
    effective_state: str        # after acceptance mapping, freshness and context (e.g. 'stale')
    status: str                 # effective / partial / missing / unknown / stale / not_applicable / compensating
    provenance: str
    credit: float               # 0..1 safeguard effectiveness earned
    gap: float                  # 1 - credit
    importance: float
    coverage: Optional[Tuple[int, int]]
    confidence: float           # 0..1 evidence confidence of this control
    accepted_risk: bool
    compensating: bool
    notes: Tuple[str, ...]
    # Points the overall residual and the category residual would drop if this control were made verified
    # effective with full coverage (full engine recalculation). None when explanations were not requested.
    overall_reduction: Optional[float] = None
    category_reduction: Optional[float] = None


@dataclass(frozen=True)
class FindingExplanation:
    key: str                    # dedup key
    finding_id: str             # representative record
    title: str
    category: str
    scope_id: Optional[str]
    severity: str
    status: str
    accepted_risk: bool
    known_exploited: bool
    merged_ids: Tuple[str, ...]  # duplicates counted once with this finding
    source: str                  # 'finding' or 'intel'
    overall_reduction: Optional[float] = None
    category_reduction: Optional[float] = None


@dataclass(frozen=True)
class CellScore:
    """One category on one scope."""
    category: str
    scope_id: Optional[str]
    impact: float
    exposure: float
    likelihood: float
    inherent: float
    residual: float
    control_gap: float
    finding_pressure: float
    has_control_data: bool


@dataclass(frozen=True)
class CategoryScore:
    category: str
    label: str
    applicable: bool
    na_justification: str
    weight: float               # configured percentage
    normalized_weight: float    # share of the overall after N/A normalization (0..1)
    inherent: Optional[float]
    residual: Optional[float]
    band: str
    completeness: float         # percent
    confidence: float           # percent
    cells: Tuple[CellScore, ...]
    controls: Tuple[ControlExplanation, ...]
    findings: Tuple[FindingExplanation, ...]
    effective_safeguards: Tuple[str, ...]
    missing_safeguards: Tuple[str, ...]
    unknown_controls: Tuple[str, ...]


@dataclass(frozen=True)
class ScopeScore:
    scope_id: Optional[str]     # None = customer-wide
    name: str
    kind: str
    exposure: str
    public_access_purpose: Optional[str]
    inherent: int
    residual: int
    band: str
    categories: Tuple[Tuple[str, float], ...]  # (category, residual)
    override_floor: int


@dataclass(frozen=True)
class OverrideTrigger:
    key: str
    floor: int
    condition: str
    scope_id: Optional[str]
    asset: str
    evidence: str
    reason: str
    remediation: str
    source_ref: str             # 'control:<id>', 'finding:<id>', 'incident:<id>', 'intel:<id>'
    accepted_risk: bool         # labelled only: acceptance never suppresses an override


@dataclass(frozen=True)
class Recommendation:
    kind: str                   # 'control' or 'finding'
    ref: str                    # control_id, or the finding's dedup key (remediating it covers every duplicate)
    title: str
    category: str
    scope_id: Optional[str]
    overall_reduction: float
    category_reduction: float
    resolves_override: bool


@dataclass(frozen=True)
class IntelContribution:
    """119.11: one threat on one scope that raised the likelihood ("Why this score?")."""
    key: str                      # dedup key: the threat counted once across feeds, findings and tickets
    match_id: str
    title: str
    scope_id: Optional[str]
    status: str
    category: str
    weight: float                 # combined signal weight (clamped)
    bump: float                   # likelihood added on the scope
    known_exploited: bool = False
    epss: Optional[float] = None
    ransomware: bool = False
    evidence_state: str = ''
    reasons: Tuple[str, ...] = ()


@dataclass(frozen=True)
class AssessmentResult:
    model_version: str
    as_of: Any
    # The four measures.
    inherent: int
    residual: Optional[int]           # primary score; None when the band is Insufficient data
    residual_estimate: int            # conservative estimate, always computed (never 0 for an empty assessment)
    residual_exact: float
    inherent_exact: float
    completeness: float               # percent, higher is better
    confidence: float                 # percent, higher is better
    band: str
    band_label: str
    technical_band: str               # band of residual_estimate even when insufficient
    provisional: bool
    provisional_reasons: Tuple[str, ...]
    insufficient: bool
    uncertainty_low: int
    uncertainty_high: int
    uncertainty: int
    categories: Tuple[CategoryScore, ...]
    scopes: Tuple[ScopeScore, ...]
    overrides: Tuple[OverrideTrigger, ...]
    override_floor: int
    findings: Tuple[FindingExplanation, ...]
    accepted_risks: Tuple[str, ...]
    unjustified_not_applicable: Tuple[str, ...]
    unconfirmed_values: Tuple[str, ...]   # AI-suggested / customer self-reported values still to confirm
    recommendations: Tuple[Recommendation, ...]
    warnings: Tuple[str, ...]
    # AI score adjustment. residual / band use final_score; engine_score is the deterministic engine result.
    engine_score: int = 0
    applied_adjustment: float = 0.0      # after bounds, override floor and 0..100 clamping
    final_score: int = 0
    clamped: bool = False
    adjustment_status: str = 'none'
    adjustment: Any = None               # the ScoreAdjustment supplied, if any
    proposed_adjustment: Optional[float] = None  # suggest mode: bounded points awaiting a decision
    # The exact inputs and model, kept so the assessment can be reproduced and compared.
    inputs: Any = None
    model: Any = None
    # 119.11: threat intelligence coverage (percent of matched threats with a determinate status; None = no
    # matches), uncertain matches, and the contributions behind the likelihood (kept apart from the four
    # measures; customer health is unaffected).
    intel_coverage: Optional[float] = None
    intel_uncertain: int = 0
    intel_contributions: Tuple[IntelContribution, ...] = ()

    def category(self, key):
        for c in self.categories:
            if c.category == key:
                return c
        return None

    def scope(self, scope_id):
        for s in self.scopes:
            if s.scope_id == scope_id:
                return s
        return None


@dataclass(frozen=True)
class ChangeDirection:
    old: Optional[float]
    new: Optional[float]
    delta: Optional[float]      # new - old; negative is an improvement
    direction: str              # improvement / deterioration / unchanged / unknown
    points: Optional[float]     # absolute change


@dataclass(frozen=True)
class Comparison:
    old_model_version: str
    new_model_version: str
    total: ChangeDirection
    methodology: ChangeDirection  # old inputs: old model -> new model
    posture: ChangeDirection      # new model: old inputs -> new inputs
    old_under_new_model: Optional[int]  # engine score of the old inputs under the new model
    methodology_changed: bool
    categories: Tuple[Tuple[str, ChangeDirection, ChangeDirection], ...]  # (category, methodology, posture)
    adjustment: Optional[ChangeDirection] = None   # applied AI adjustment, old -> new (part of methodology)
    model_change: Optional[ChangeDirection] = None  # engine score of the old inputs, old model -> new model


@dataclass(frozen=True)
class ProposedChange:
    """One proposed improvement for what-if analysis.

    target: 'control' / 'finding' / 'incident' / 'intel' / 'scope' / 'profile'
    ref:    the record id (control_id, finding_id or dedup key, incident_id, match_id, scope_id); ignored for profile
    scope_id: narrows a control match when control ids repeat across scopes (use '*' for every scope)
    updates: field -> new value, applied with dataclasses.replace; {'remove': True} removes the record
    """
    target: str
    ref: str = ''
    updates: Tuple[Tuple[str, Any], ...] = ()
    scope_id: Any = '*'
    label: str = ''

    @classmethod
    def make(cls, target, ref='', scope_id='*', label='', **updates):
        return cls(target=target, ref=ref, updates=tuple(sorted(updates.items())), scope_id=scope_id, label=label)


@dataclass(frozen=True)
class Projection:
    current: AssessmentResult
    projected: AssessmentResult
    reduction: float            # current.residual_exact - projected.residual_exact (positive = less risk)
    direction: ChangeDirection
    applied: Tuple[str, ...]
    unmatched: Tuple[str, ...]
    remaining_overrides: Tuple[OverrideTrigger, ...]
