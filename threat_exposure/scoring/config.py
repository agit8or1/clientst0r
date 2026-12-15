"""Scoring model configuration (versioned).

A `ScoringModel` is an immutable description of the methodology: weights, band thresholds, credits, override
rules and policies. Every result carries the model it was computed with, so a historical assessment can be
reproduced and a methodology change can be told apart from a posture change (see `analysis.compare`).

Defaults are configurable product defaults requiring calibration, not universal industry risk ratings.
"""

from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from . import constants as C


def _ro(d):
    return MappingProxyType(dict(d))


@dataclass(frozen=True)
class OverrideRule:
    """A configurable minimum overall residual risk for a confirmed critical condition."""
    key: str
    floor: int
    condition: str
    remediation: str
    enabled: bool = True
    # When True, an effective compensating protection on the same scope suppresses the trigger (only the
    # "unsupported internet-facing server without effective compensating protections" rule by default).
    suppressed_by_compensating: bool = False


DEFAULT_OVERRIDE_RULES = (
    OverrideRule(C.OVERRIDE_ACTIVE_COMPROMISE, 100, 'Active unresolved system compromise',
                 'Contain and eradicate the compromise, then verify recovery.'),
    OverrideRule(C.OVERRIDE_KEV_INTERNET_FACING, 95,
                 'Applicable unmitigated known exploited vulnerability on an internet-facing system',
                 'Patch or mitigate the known exploited vulnerability, or remove public exposure, then verify.'),
    OverrideRule(C.OVERRIDE_PUBLIC_RDP_NO_MFA, 95, 'Unrestricted public RDP without MFA',
                 'Remove public RDP; publish it through a gateway or VPN that enforces MFA.'),
    OverrideRule(C.OVERRIDE_UNAUTH_PUBLIC_ADMIN, 95, 'Unauthenticated public administrative interface',
                 'Remove the administrative interface from public access and require authentication.'),
    OverrideRule(C.OVERRIDE_NO_RECOVERABLE_BACKUPS, 85, 'No recoverable backups for critical systems',
                 'Implement backups for the critical systems and verify a restore.'),
    OverrideRule(C.OVERRIDE_PRIVILEGED_CLOUD_NO_MFA, 80, 'Privileged cloud accounts without MFA',
                 'Enforce MFA, preferably phishing-resistant, for every privileged cloud account.'),
    OverrideRule(C.OVERRIDE_UNSUPPORTED_INTERNET_SERVER, 80,
                 'Unsupported internet-facing server without effective compensating protections',
                 'Upgrade or replace the unsupported server, or isolate it behind verified compensating protections.',
                 suppressed_by_compensating=True),
)

# Effectiveness credit (0..1) earned by each control state. 1.0 = fully effective safeguard.
DEFAULT_STATE_CREDITS = {
    C.VERIFIED_EFFECTIVE: 1.0,
    C.ENABLED_UNVERIFIED: 0.6,
    C.PARTIALLY_IMPLEMENTED: 0.5,  # used when no coverage numbers are given
    C.MONITORING_ONLY: 0.25,
    C.MISSING: 0.0,
    C.MISCONFIGURED: 0.1,
    C.FAILED: 0.0,
    C.STALE: 0.2,
}

UNKNOWN_MODE_CREDITS = {
    C.UNKNOWN_PESSIMISTIC: 0.0,
    C.UNKNOWN_CONSERVATIVE: 0.15,
    C.UNKNOWN_NEUTRAL: 0.5,
}

# Credit of each protection-ladder rung. The earned rung is the highest one reached without a gap from
# "installed" upward (purchased / licensed are pre-installation and optional).
DEFAULT_LADDER_CREDITS = {
    C.PURCHASED: 0.0,
    C.LICENSED: 0.0,
    C.INSTALLED: 0.25,
    C.RUNNING: 0.4,
    C.REPORTING: 0.5,
    C.UPDATED: 0.65,
    C.CONFIGURED: 0.75,
    C.ENFORCED: 0.85,
    C.LADDER_VERIFIED_EFFECTIVE: 1.0,
}
LADDER_CHAIN = (C.INSTALLED, C.RUNNING, C.REPORTING, C.UPDATED, C.CONFIGURED, C.ENFORCED,
                C.LADDER_VERIFIED_EFFECTIVE)

DEFAULT_BAND_THRESHOLDS = (  # (lower bound inclusive, band)
    (85, C.BAND_CRITICAL), (70, C.BAND_HIGH), (50, C.BAND_ELEVATED), (35, C.BAND_MODERATE), (20, C.BAND_LOW),
    (0, C.BAND_MINIMAL),
)

DEFAULT_EXPOSURE_FACTORS = {
    C.EXPOSURE_INTERNET_FACING: 1.0,
    C.EXPOSURE_PARTNER: 0.7,
    C.EXPOSURE_REMOTE_ACCESS: 0.6,
    C.EXPOSURE_INTERNAL: 0.45,
    C.EXPOSURE_ISOLATED: 0.2,
}

# Base threat likelihood (0..1) per category before industry and threat signals.
DEFAULT_CATEGORY_LIKELIHOOD = {
    C.EXTERNAL_EXPOSURE: 0.85, C.IDENTITY: 0.85, C.ENDPOINT: 0.75, C.INTERNAL_NETWORK: 0.6,
    C.REMOTE_ACCESS: 0.8, C.BACKUP: 0.7, C.EMAIL: 0.85, C.MONITORING: 0.6, C.CLOUD_SAAS: 0.7,
    C.DATA_PROTECTION: 0.6, C.THIRD_PARTY: 0.5, C.HUMAN: 0.7, C.PHYSICAL: 0.3,
}

# Industry multipliers on likelihood; unknown industries use 1.0.
DEFAULT_INDUSTRY_LIKELIHOOD = {
    'healthcare': 1.15, 'finance': 1.15, 'legal': 1.1, 'government': 1.1, 'education': 1.05,
    'manufacturing': 1.05, 'retail': 1.05, 'professional_services': 1.0, 'nonprofit': 0.95,
}

DEFAULT_SEVERITY_PRESSURE = {  # how much one counted finding widens the safeguard gap
    C.SEVERITY_CRITICAL: 0.6, C.SEVERITY_HIGH: 0.35, C.SEVERITY_MEDIUM: 0.15, C.SEVERITY_LOW: 0.05,
    C.SEVERITY_INFO: 0.0,
}

DEFAULT_FRESHNESS_DAYS = {  # evidence older than this is stale (per evidence source)
    'integration': 7, 'scan': 30, 'technician': 180, 'document': 365, 'customer': 365,
}

# Control kinds that are automatically not applicable for a given public-access purpose (context-aware exposure).
# Evidence-confidence factor per provenance. Unconfirmed values (AI-suggested, customer self-reported) count in the
# score but lower confidence, keep the result provisional and are capped below verified-effective credit.
DEFAULT_PROVENANCE_CONFIDENCE = {
    C.PROVENANCE_TECHNICIAN_VERIFIED: 1.0,
    C.PROVENANCE_INTEGRATION_OBSERVED: 1.0,
    C.PROVENANCE_MANUAL: 0.85,
    C.PROVENANCE_CUSTOMER_SELF_REPORTED: 0.5,
    C.PROVENANCE_AI_SUGGESTED: 0.35,
}

# 119.11 threat intelligence methods: legacy (tea-2026.1), weighted (tea-2026.2), contextual (tea-2026.3).
INTEL_METHODS = ('legacy', 'weighted', 'contextual')

DEFAULT_CONTEXT_NOT_APPLICABLE = {
    C.PURPOSE_WORLDWIDE_PUBLIC: ('geo_restriction', 'geo_allowlist', 'source_ip_restriction'),
    C.PURPOSE_CUSTOMER_FACING: ('source_ip_restriction',),
}


@dataclass(frozen=True)
class ScoringModel:
    # tea-2026.2 (119.11): threat intelligence counted once per threat and scope, weighted by its signals;
    # uncertain matches lower intelligence coverage and confidence (intel_method 'weighted'). Models stored
    # before it decode as tea-2026.1 with intel_method 'legacy' (snapshot_codec), so they reproduce exactly.
    # tea-2026.3 (119.11): intel_method 'contextual' adds, for matches whose context weighting is on (the "Risk
    # score contribution" switch), the customer's unresolved security incidents, the data sensitivity of the
    # affected scope and the number of affected items to the match weight. Stored tea-2026.2 models decode with
    # intel_method 'weighted' (snapshot_codec) and reproduce exactly.
    version: str = 'tea-2026.3'
    category_weights: Mapping[str, float] = field(default_factory=lambda: _ro(C.DEFAULT_CATEGORY_WEIGHTS))
    band_thresholds: Tuple[Tuple[int, str], ...] = DEFAULT_BAND_THRESHOLDS
    override_rules: Tuple[OverrideRule, ...] = DEFAULT_OVERRIDE_RULES
    state_credits: Mapping[str, float] = field(default_factory=lambda: _ro(DEFAULT_STATE_CREDITS))
    unknown_mode: str = C.UNKNOWN_CONSERVATIVE
    ladder_credits: Mapping[str, float] = field(default_factory=lambda: _ro(DEFAULT_LADDER_CREDITS))
    # Coverage: partially implemented control WITH numerator/denominator earns this × coverage.
    partial_coverage_base: float = 1.0
    # MFA: enrollment without enforcement and availability-only are capped.
    enrolled_only_factor: float = 0.5
    available_only_factor: float = 0.15
    # Credit for the 'compensating_control' state; the compensating flag on a weaker control lifts it to this.
    compensating_credit: float = 0.5
    provenance_confidence: Mapping[str, float] = field(
        default_factory=lambda: _ro(DEFAULT_PROVENANCE_CONFIDENCE))
    # Unconfirmed provenances never earn more than this state's credit (default: enabled but unverified).
    unconfirmed_credit_cap_state: str = C.ENABLED_UNVERIFIED
    exposure_factors: Mapping[str, float] = field(default_factory=lambda: _ro(DEFAULT_EXPOSURE_FACTORS))
    default_customer_exposure: str = C.EXPOSURE_REMOTE_ACCESS
    category_likelihood: Mapping[str, float] = field(default_factory=lambda: _ro(DEFAULT_CATEGORY_LIKELIHOOD))
    industry_likelihood: Mapping[str, float] = field(default_factory=lambda: _ro(DEFAULT_INDUSTRY_LIKELIHOOD))
    severity_pressure: Mapping[str, float] = field(default_factory=lambda: _ro(DEFAULT_SEVERITY_PRESSURE))
    freshness_days: Mapping[str, int] = field(default_factory=lambda: _ro(DEFAULT_FRESHNESS_DAYS))
    default_freshness_days: int = 90
    context_not_applicable: Mapping[str, Tuple[str, ...]] = field(
        default_factory=lambda: _ro(DEFAULT_CONTEXT_NOT_APPLICABLE))
    # Residual never drops below this share of inherent risk, even with every safeguard verified effective.
    residual_floor: float = 0.1
    # Concentration: category score = alpha × worst scope + (1 - alpha) × impact-weighted mean of scopes.
    scope_concentration: float = 0.75
    # Overall = (1 - kappa) × weighted mean of categories + kappa × worst category.
    category_concentration: float = 0.2
    # Likelihood signals.
    incident_likelihood_bump: float = 0.2
    potential_intel_likelihood_bump: float = 0.1
    confirmed_intel_likelihood_bump: float = 0.15
    # 119.11: 'weighted' = one bump per (threat, scope) with the strongest status, times the match weight
    # (clamped to max_intel_weight); uncertain statuses add uncertain_intel_likelihood_bump (none in the
    # optimistic bound, the potential bump in the pessimistic bound), lower confidence by up to
    # intel_confidence_penalty and keep the result provisional below provisional_intel_coverage.
    # 'legacy' = the tea-2026.1 behaviour (a bump per match, uncertain statuses ignored).
    intel_method: str = 'contextual'
    # 119.11 (contextual): factors on the weight of a context-weighted match, combined and clamped to
    # max_intel_context_weight. An unresolved security incident on the match's scope (or customer-wide)
    # multiplies by intel_incident_factor (a high / critical one) or intel_incident_minor_factor; the data
    # sensitivity of the scope (profile when the scope has none) by intel_sensitivity_factors[level]; each
    # affected item beyond the first adds intel_affected_item_step, up to intel_affected_item_max_steps.
    intel_incident_factor: float = 1.25
    intel_incident_minor_factor: float = 1.1
    intel_sensitivity_factors: Mapping[str, float] = field(
        default_factory=lambda: _ro({'1': 0.9, '2': 0.95, '3': 1.0, '4': 1.1, '5': 1.2}))
    intel_affected_item_step: float = 0.05
    intel_affected_item_max_steps: int = 6
    max_intel_context_weight: float = 2.5
    uncertain_intel_likelihood_bump: float = 0.03
    max_intel_weight: float = 2.0
    intel_confidence_penalty: float = 0.15
    provisional_intel_coverage: float = 60.0
    dependency_impact_step: float = 0.05
    dependency_impact_max_steps: int = 4
    # Data sufficiency (percentages).
    insufficient_completeness: float = 25.0
    insufficient_confidence: float = 15.0
    provisional_completeness: float = 70.0
    provisional_confidence: float = 50.0
    provisional_uncertainty: float = 20.0
    # AI score adjustment (off by default): mode and the maximum points either way (administrator range 0..25).
    ai_adjustment_mode: str = C.AI_ADJUST_OFF
    ai_adjustment_max: float = 10.0
    # Number of ranked improvements in the explanation.
    max_recommendations: int = 10

    # -- helpers --------------------------------------------------------------------------------------------

    def with_changes(self, **changes):
        """Return a new model (bump `version` when the methodology changes)."""
        return replace(self, **changes)

    def rule(self, key) -> Optional[OverrideRule]:
        for r in self.override_rules:
            if r.key == key:
                return r
        return None

    def unknown_credit(self) -> float:
        return UNKNOWN_MODE_CREDITS[self.unknown_mode]

    def validate(self):
        """Raise ValueError when the configuration would break an engine guarantee."""
        errors = []
        if not self.version:
            errors.append('version is required')
        unknown_categories = sorted(set(self.category_weights) - set(C.CATEGORIES))
        if unknown_categories:
            errors.append('unknown categories: %s' % ', '.join(unknown_categories))
        if any(w < 0 for w in self.category_weights.values()):
            errors.append('category weights must not be negative')
        if sum(self.category_weights.values()) <= 0:
            errors.append('category weights must sum to more than zero')
        if self.unknown_mode not in C.UNKNOWN_MODES:
            errors.append('unknown_mode must be one of %s' % ', '.join(C.UNKNOWN_MODES))
        for state, credit in self.state_credits.items():
            if not 0.0 <= credit <= 1.0:
                errors.append('credit for %s must be between 0 and 1' % state)
        # Unknown and stale evidence must never earn as much as a verified or unverified-but-enabled control.
        if self.state_credits.get(C.STALE, 0) >= self.state_credits[C.ENABLED_UNVERIFIED]:
            errors.append('stale credit must be below enabled-unverified credit')
        if self.compensating_credit >= self.state_credits[C.VERIFIED_EFFECTIVE]:
            errors.append('compensating credit must be below verified-effective credit')
        if not 0 <= self.enrolled_only_factor < 1:
            errors.append('enrolled_only_factor must be below 1 (enrollment never earns full credit)')
        if set(self.provenance_confidence) != set(C.PROVENANCES):
            errors.append('provenance_confidence must list every provenance')
        for prov in C.UNCONFIRMED_PROVENANCES:
            if self.provenance_confidence.get(prov, 1.0) >= 1.0:
                errors.append('unconfirmed provenance %s must lower confidence' % prov)
        if self.state_credits.get(self.unconfirmed_credit_cap_state, 1.0) >= self.state_credits[C.VERIFIED_EFFECTIVE]:
            errors.append('unconfirmed values must be capped below verified-effective credit')
        if self.ai_adjustment_mode not in C.AI_ADJUST_MODES:
            errors.append('ai_adjustment_mode must be one of %s' % ', '.join(C.AI_ADJUST_MODES))
        if not 0 <= self.ai_adjustment_max <= 25:
            errors.append('ai_adjustment_max must be between 0 and 25')
        lows = [t for t, _ in self.band_thresholds]
        if lows != sorted(lows, reverse=True) or lows[-1] != 0:
            errors.append('band thresholds must descend and end at 0')
        for r in self.override_rules:
            if not 0 <= r.floor <= 100:
                errors.append('override %s floor must be 0..100' % r.key)
        if self.intel_method not in INTEL_METHODS:
            errors.append('intel_method must be one of %s' % ', '.join(INTEL_METHODS))
        if self.max_intel_context_weight < self.max_intel_weight:
            errors.append('max_intel_context_weight must not be below max_intel_weight')
        if any(not 0 < float(v) <= 2 for v in self.intel_sensitivity_factors.values()):
            errors.append('intel_sensitivity_factors must be above 0 and at most 2')
        if self.intel_incident_factor < 1 or self.intel_incident_minor_factor < 1:
            errors.append('incident factors must be at least 1 (an incident never lowers risk)')
        if self.intel_affected_item_step < 0 or self.intel_affected_item_max_steps < 0:
            errors.append('affected item step and steps must not be negative')
        if not 0 <= self.intel_confidence_penalty < 1:
            errors.append('intel_confidence_penalty must be in [0, 1)')
        if self.max_intel_weight <= 0:
            errors.append('max_intel_weight must be above 0')
        if not 0 <= self.residual_floor < 1:
            errors.append('residual_floor must be in [0, 1)')
        for name in ('scope_concentration', 'category_concentration'):
            if not 0 <= getattr(self, name) <= 1:
                errors.append('%s must be in [0, 1]' % name)
        if errors:
            raise ValueError('; '.join(errors))
        return self


DEFAULT_MODEL = ScoringModel()
