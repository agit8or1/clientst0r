"""Vocabulary shared by the scoring engine: categories, control states, bands and statuses.

Everything here is plain data. Keys are stable identifiers stored by the models and APIs; labels are for display.
Higher score always means higher risk.
"""

# --- Categories (spec section 15, "Initial category weights") ---------------------------------------------------

EXTERNAL_EXPOSURE = 'external_exposure'
IDENTITY = 'identity'
ENDPOINT = 'endpoint'
INTERNAL_NETWORK = 'internal_network'
REMOTE_ACCESS = 'remote_access'
BACKUP = 'backup'
EMAIL = 'email'
MONITORING = 'monitoring'
CLOUD_SAAS = 'cloud_saas'
DATA_PROTECTION = 'data_protection'
THIRD_PARTY = 'third_party'
HUMAN = 'human'
PHYSICAL = 'physical'

# Ordered by default weight, highest first; this order is also the deterministic tie-break order.
CATEGORIES = (
    EXTERNAL_EXPOSURE, IDENTITY, ENDPOINT, INTERNAL_NETWORK, REMOTE_ACCESS, BACKUP, EMAIL, MONITORING,
    CLOUD_SAAS, DATA_PROTECTION, THIRD_PARTY, HUMAN, PHYSICAL,
)

CATEGORY_LABELS = {
    EXTERNAL_EXPOSURE: 'External exposure',
    IDENTITY: 'Identity and authentication',
    ENDPOINT: 'Endpoint and server security',
    INTERNAL_NETWORK: 'Internal network',
    REMOTE_ACCESS: 'Remote access',
    BACKUP: 'Backup and recovery',
    EMAIL: 'Email security',
    MONITORING: 'Monitoring and response',
    CLOUD_SAAS: 'Cloud and SaaS',
    DATA_PROTECTION: 'Data protection',
    THIRD_PARTY: 'Third-party risk',
    HUMAN: 'Human risk',
    PHYSICAL: 'Physical security',
}

# Percent; sums to 100.
DEFAULT_CATEGORY_WEIGHTS = {
    EXTERNAL_EXPOSURE: 18, IDENTITY: 15, ENDPOINT: 12, INTERNAL_NETWORK: 10, REMOTE_ACCESS: 10, BACKUP: 10,
    EMAIL: 7, MONITORING: 6, CLOUD_SAAS: 4, DATA_PROTECTION: 3, THIRD_PARTY: 2, HUMAN: 2, PHYSICAL: 1,
}

# --- Control states (spec section 15, "Control states") ----------------------------------------------------------

VERIFIED_EFFECTIVE = 'verified_effective'
ENABLED_UNVERIFIED = 'enabled_unverified'
PARTIALLY_IMPLEMENTED = 'partially_implemented'
MONITORING_ONLY = 'monitoring_only'
MISSING = 'missing'
MISCONFIGURED = 'misconfigured'
FAILED = 'failed'
UNKNOWN = 'unknown'
STALE = 'stale'
NOT_APPLICABLE = 'not_applicable'
COMPENSATING_CONTROL = 'compensating_control'
ACCEPTED_RISK = 'accepted_risk'

CONTROL_STATES = (
    VERIFIED_EFFECTIVE, ENABLED_UNVERIFIED, PARTIALLY_IMPLEMENTED, MONITORING_ONLY, MISSING, MISCONFIGURED, FAILED,
    UNKNOWN, STALE, NOT_APPLICABLE, COMPENSATING_CONTROL, ACCEPTED_RISK,
)

CONTROL_STATE_LABELS = {
    VERIFIED_EFFECTIVE: 'Verified effective',
    ENABLED_UNVERIFIED: 'Enabled but unverified',
    PARTIALLY_IMPLEMENTED: 'Partially implemented',
    MONITORING_ONLY: 'Monitoring only',
    MISSING: 'Missing',
    MISCONFIGURED: 'Misconfigured',
    FAILED: 'Failed',
    UNKNOWN: 'Unknown',
    STALE: 'Stale',
    NOT_APPLICABLE: 'Not applicable',
    COMPENSATING_CONTROL: 'Compensating control',
    ACCEPTED_RISK: 'Accepted risk',
}

# States that are a confirmed negative observation. Only these can trigger a control-based critical override;
# Unknown and Stale never do (unknown is not a confirmed failure).
CONFIRMED_FAILING_STATES = frozenset({MISSING, MISCONFIGURED, FAILED})

# States whose credit is uncertain: they widen the uncertainty range and do not count toward completeness.
UNCERTAIN_STATES = frozenset({UNKNOWN, STALE})

# --- Protection-state ladder (spec section 8) --------------------------------------------------------------------

PURCHASED = 'purchased'
LICENSED = 'licensed'
INSTALLED = 'installed'
RUNNING = 'running'
REPORTING = 'reporting'
UPDATED = 'updated'
CONFIGURED = 'configured'
ENFORCED = 'enforced'
LADDER_VERIFIED_EFFECTIVE = 'verified_effective'
ALERT_DELIVERY_VALIDATED = 'alert_delivery_validated'

PROTECTION_LADDER = (
    PURCHASED, LICENSED, INSTALLED, RUNNING, REPORTING, UPDATED, CONFIGURED, ENFORCED, LADDER_VERIFIED_EFFECTIVE,
    ALERT_DELIVERY_VALIDATED,
)

# --- MFA / enrollment vs enforcement (spec section 7) -----------------------------------------------------------

ENFORCEMENT_ENFORCED = 'enforced'
ENFORCEMENT_ENROLLED_ONLY = 'enrolled_only'
ENFORCEMENT_AVAILABLE_ONLY = 'available_only'

# --- Unknown-treatment modes ------------------------------------------------------------------------------------

UNKNOWN_PESSIMISTIC = 'pessimistic'   # unknown earns no credit, like a missing control (still labelled unknown)
UNKNOWN_CONSERVATIVE = 'conservative'  # default: small credit, well below an unverified control
UNKNOWN_NEUTRAL = 'neutral'           # half credit; the most favourable mode allowed

UNKNOWN_MODES = (UNKNOWN_PESSIMISTIC, UNKNOWN_CONSERVATIVE, UNKNOWN_NEUTRAL)

# --- Scope exposure and public-access purpose (spec section 5) --------------------------------------------------

EXPOSURE_INTERNET_FACING = 'internet_facing'
EXPOSURE_PARTNER = 'partner'            # reachable from vendor / partner networks
EXPOSURE_REMOTE_ACCESS = 'remote_access'  # reachable through VPN / ZTNA / remote tools
EXPOSURE_INTERNAL = 'internal'
EXPOSURE_ISOLATED = 'isolated'

EXPOSURE_LEVELS = (
    EXPOSURE_INTERNET_FACING, EXPOSURE_PARTNER, EXPOSURE_REMOTE_ACCESS, EXPOSURE_INTERNAL, EXPOSURE_ISOLATED,
)

PURPOSE_WORLDWIDE_PUBLIC = 'worldwide_public'   # e.g. a public marketing website
PURPOSE_CUSTOMER_FACING = 'customer_facing'     # customer portal with a known customer base
PURPOSE_EMPLOYEE_ONLY = 'employee_only'
PURPOSE_PARTNER_ONLY = 'partner_only'
PURPOSE_VENDOR_ACCESS = 'vendor_access'

PUBLIC_ACCESS_PURPOSES = (
    PURPOSE_WORLDWIDE_PUBLIC, PURPOSE_CUSTOMER_FACING, PURPOSE_EMPLOYEE_ONLY, PURPOSE_PARTNER_ONLY,
    PURPOSE_VENDOR_ACCESS,
)

# --- Findings --------------------------------------------------------------------------------------------------

SEVERITY_CRITICAL = 'critical'
SEVERITY_HIGH = 'high'
SEVERITY_MEDIUM = 'medium'
SEVERITY_LOW = 'low'
SEVERITY_INFO = 'info'

SEVERITIES = (SEVERITY_CRITICAL, SEVERITY_HIGH, SEVERITY_MEDIUM, SEVERITY_LOW, SEVERITY_INFO)
SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}  # 0 = most severe

FINDING_OPEN = 'open'
FINDING_REOPENED = 'reopened'
FINDING_IN_PROGRESS = 'in_progress'
FINDING_RESOLVED_UNVERIFIED = 'resolved_unverified'  # e.g. ticket closed, remediation not verified yet
FINDING_REMEDIATED_VERIFIED = 'remediated_verified'
FINDING_FALSE_POSITIVE = 'false_positive'

# Statuses that still count toward risk. A ticket closed without verification keeps counting (spec 29, scenario 7).
FINDING_COUNTING_STATUSES = frozenset({
    FINDING_OPEN, FINDING_REOPENED, FINDING_IN_PROGRESS, FINDING_RESOLVED_UNVERIFIED,
})

# --- Incidents -------------------------------------------------------------------------------------------------

INCIDENT_ACTIVE = 'active'
INCIDENT_CONTAINED = 'contained'
INCIDENT_RESOLVED = 'resolved'
INCIDENT_UNRESOLVED_STATUSES = frozenset({INCIDENT_ACTIVE, INCIDENT_CONTAINED})

# --- Threat intelligence match statuses (spec section 17) -------------------------------------------------------

INTEL_CONFIRMED_AFFECTED = 'confirmed_affected'
INTEL_POTENTIALLY_AFFECTED = 'potentially_affected'
INTEL_VERSION_UNKNOWN = 'version_unknown'
INTEL_PATCH_STATUS_UNKNOWN = 'patch_status_unknown'
INTEL_MITIGATED = 'mitigated'
INTEL_REMEDIATED = 'remediated'
INTEL_NOT_AFFECTED = 'not_affected'
INTEL_REQUIRES_VERIFICATION = 'requires_verification'

INTEL_STATUSES = (
    INTEL_CONFIRMED_AFFECTED, INTEL_POTENTIALLY_AFFECTED, INTEL_VERSION_UNKNOWN, INTEL_PATCH_STATUS_UNKNOWN,
    INTEL_MITIGATED, INTEL_REMEDIATED, INTEL_NOT_AFFECTED, INTEL_REQUIRES_VERIFICATION,
)
INTEL_UNCERTAIN_STATUSES = frozenset({
    INTEL_VERSION_UNKNOWN, INTEL_PATCH_STATUS_UNKNOWN, INTEL_REQUIRES_VERIFICATION,
})

# --- Risk bands (spec section 3) ------------------------------------------------------------------------------

BAND_MINIMAL = 'minimal'
BAND_LOW = 'low'
BAND_MODERATE = 'moderate'
BAND_ELEVATED = 'elevated'
BAND_HIGH = 'high'
BAND_CRITICAL = 'critical'
BAND_INSUFFICIENT = 'insufficient_data'
BAND_NOT_APPLICABLE = 'not_applicable'

BAND_LABELS = {
    BAND_MINIMAL: 'Minimal', BAND_LOW: 'Low', BAND_MODERATE: 'Moderate', BAND_ELEVATED: 'Elevated',
    BAND_HIGH: 'High', BAND_CRITICAL: 'Critical', BAND_INSUFFICIENT: 'Insufficient data',
    BAND_NOT_APPLICABLE: 'Not applicable',
}

# --- Change direction ------------------------------------------------------------------------------------------

DIRECTION_IMPROVEMENT = 'improvement'      # score went down
DIRECTION_DETERIORATION = 'deterioration'  # score went up
DIRECTION_UNCHANGED = 'unchanged'

# --- Critical override keys (spec section 15, "Critical overrides") ---------------------------------------------

OVERRIDE_ACTIVE_COMPROMISE = 'active_compromise'
OVERRIDE_KEV_INTERNET_FACING = 'kev_internet_facing'
OVERRIDE_PUBLIC_RDP_NO_MFA = 'public_rdp_without_mfa'
OVERRIDE_UNAUTH_PUBLIC_ADMIN = 'unauthenticated_public_admin'
OVERRIDE_NO_RECOVERABLE_BACKUPS = 'no_recoverable_backups_critical'
OVERRIDE_PRIVILEGED_CLOUD_NO_MFA = 'privileged_cloud_without_mfa'
OVERRIDE_UNSUPPORTED_INTERNET_SERVER = 'unsupported_internet_server'

# --- Provenance of a value (owner direction 2026-12-11) ------------------------------------------------------
# AI only drafts answers; the engine computes the number. Unconfirmed values count, but are labelled, lower
# confidence, keep the result provisional and can never earn verified-effective credit.

PROVENANCE_AI_SUGGESTED = 'ai_suggested'
PROVENANCE_MANUAL = 'manual'
PROVENANCE_CUSTOMER_SELF_REPORTED = 'customer_self_reported'
PROVENANCE_INTEGRATION_OBSERVED = 'integration_observed'
PROVENANCE_TECHNICIAN_VERIFIED = 'technician_verified'

PROVENANCES = (
    PROVENANCE_AI_SUGGESTED, PROVENANCE_MANUAL, PROVENANCE_CUSTOMER_SELF_REPORTED, PROVENANCE_INTEGRATION_OBSERVED,
    PROVENANCE_TECHNICIAN_VERIFIED,
)
UNCONFIRMED_PROVENANCES = frozenset({PROVENANCE_AI_SUGGESTED, PROVENANCE_CUSTOMER_SELF_REPORTED})

# --- AI score adjustment (owner direction 2026-12-11, section 4) --------------------------------------------
# A selectable, bounded adjustment of the engine score. The engine enforces the bounds; AI values are not trusted.

AI_ADJUST_OFF = 'off'
AI_ADJUST_SUGGEST = 'suggest'
AI_ADJUST_AUTO = 'auto'
AI_ADJUST_MODES = (AI_ADJUST_OFF, AI_ADJUST_SUGGEST, AI_ADJUST_AUTO)

ADJ_PENDING = 'pending'
ADJ_ACCEPTED = 'accepted'
ADJ_REJECTED = 'rejected'
ADJ_REVERTED = 'reverted'
ADJ_DECISIONS = (ADJ_PENDING, ADJ_ACCEPTED, ADJ_REJECTED, ADJ_REVERTED)

# Adjustment status reported on a result.
ADJ_STATUS_NONE = 'none'                  # no adjustment supplied
ADJ_STATUS_OFF = 'setting_off'            # supplied but the setting is off
ADJ_STATUS_PROPOSED = 'proposed'          # suggest mode, awaiting a technician
ADJ_STATUS_APPLIED = 'applied'
ADJ_STATUS_REJECTED = 'rejected'
ADJ_STATUS_REVERTED = 'reverted'
ADJ_STATUS_STALE = 'stale'                # made before the answers changed: dropped, request again
ADJ_STATUS_INSUFFICIENT = 'insufficient_data'  # never applied to an Insufficient-data result
