"""Threat & Exposure Assessment vocabulary (Phase 118, 118.2).

Plain data shared by the models, the seed migration, the access helper and
the adapter that feeds the scoring engine (118.3, ``threat_exposure.scoring``).
Every key the engine reads comes from ``threat_exposure.scoring.constants``,
so a model value maps to an engine input unchanged. Nothing here touches the
database.

Direction rule: a higher risk score means HIGHER risk (0 minimal, 100
maximum). Coverage, completeness and confidence are percentages where higher
is better; they are never shown as risk scores.
"""
from __future__ import annotations

from .scoring import constants as C

# --- categories ----------------------------------------------------------------
# (key, label, default weight %) - section 15 "Initial category weights".
# Total 100. Governance and the business profile are not weighted: they decide
# applicability, impact, assessment requirements and review frequency.
SCORED_CATEGORIES = tuple((k, C.CATEGORY_LABELS[k], C.DEFAULT_CATEGORY_WEIGHTS[k]) for k in C.CATEGORIES)
UNSCORED_CATEGORIES = (
    ('governance', 'Governance and compliance'),
)
CATEGORY_KEYS = tuple(k for k, _l, _w in SCORED_CATEGORIES)
DEFAULT_CATEGORY_WEIGHTS = {k: w for k, _l, w in SCORED_CATEGORIES}
CATEGORY_LABELS = {k: label for k, label, _w in SCORED_CATEGORIES}
CATEGORY_LABELS.update(dict(UNSCORED_CATEGORIES))
CATEGORY_CHOICES = [(k, CATEGORY_LABELS[k]) for k in CATEGORY_KEYS] + list(UNSCORED_CATEGORIES)
assert sum(DEFAULT_CATEGORY_WEIGHTS.values()) == 100

# --- risk bands (section 3) ------------------------------------------------------
# (key, label, lower bound inclusive). Upper bound is the next band's lower - 1.
DEFAULT_BANDS = (
    ('minimal', 'Minimal', 0),
    ('low', 'Low', 20),
    ('moderate', 'Moderate', 35),
    ('elevated', 'Elevated', 50),
    ('high', 'High', 70),
    ('critical', 'Critical', 85),
)
DEFAULT_BAND_THRESHOLDS = {k: lo for k, _l, lo in DEFAULT_BANDS}
BAND_LABELS = {k: label for k, label, _lo in DEFAULT_BANDS}
BAND_LABELS.update({C.BAND_INSUFFICIENT: 'Insufficient data', C.BAND_NOT_APPLICABLE: 'Not applicable'})



def band_for(score, thresholds=None):
    """Band key for a 0-100 risk score; 'insufficient_data' for None (never 'minimal')."""
    if score is None:
        return C.BAND_INSUFFICIENT
    th = thresholds or DEFAULT_BAND_THRESHOLDS
    current = 'minimal'
    for key, _label, _lo in DEFAULT_BANDS:
        if score >= th.get(key, 0):
            current = key
    return current


# --- critical overrides (section 15) ---------------------------------------------
# (key, label, minimum overall risk). Configurable product defaults requiring
# calibration, not universal industry ratings.
# (key, label, minimum overall risk, remediation, suppressed by compensating)
# - the engine's DEFAULT_OVERRIDE_RULES, read from threat_exposure.scoring.
def _default_overrides():
    from .scoring.config import DEFAULT_OVERRIDE_RULES
    return tuple((r.key, r.condition, r.floor, r.remediation, r.suppressed_by_compensating)
                 for r in DEFAULT_OVERRIDE_RULES)


DEFAULT_CRITICAL_OVERRIDES = _default_overrides()

# --- control states (section 15) -------------------------------------------------
# The 12 engine states. A stored control assessment holds its technical state
# (TECHNICAL_STATES: everything except accepted risk) plus the `compensating`
# and `accepted_risk` flags. When a risk is accepted the adapter passes
# state=accepted_risk and the stored state as the engine's `underlying_state`,
# so accepting a risk never hides what the control does.
CONTROL_STATES = tuple((k, C.CONTROL_STATE_LABELS[k]) for k in C.CONTROL_STATES)
CONTROL_STATE_LABELS = dict(CONTROL_STATES)
TECHNICAL_STATES = tuple((k, label) for k, label in CONTROL_STATES if k != C.ACCEPTED_RISK)

# Coverage matrix cell statuses (section 6), derived from the states above.
COVERAGE_CELL_STATES = (
    ('verified_effective', 'Verified effective'),
    ('partial', 'Partially effective'),
    ('monitoring_only', 'Monitoring only'),
    ('missing', 'Missing'),
    ('failed', 'Failed'),
    ('unknown', 'Unknown'),
    ('stale', 'Stale'),
    ('not_applicable', 'Not applicable'),
)
CELL_FOR_STATE = {
    'verified_effective': 'verified_effective', 'enabled_unverified': 'partial', 'partially_implemented': 'partial',
    'monitoring_only': 'monitoring_only', 'missing': 'missing', 'misconfigured': 'failed', 'failed': 'failed',
    'unknown': 'unknown', 'stale': 'stale', 'not_applicable': 'not_applicable',
    'compensating_control': 'partial', 'accepted_risk': 'missing',
}

# --- protection-state ladder (section 8) -----------------------------------------
# Independent states; installing alone never gives full credit.
PROTECTION_STATES = (
    ('purchased', 'Purchased'),
    ('licensed', 'Licensed'),
    ('installed', 'Installed'),
    ('running', 'Running'),
    ('reporting', 'Reporting'),
    ('updated', 'Updated'),
    ('configured', 'Configured'),
    ('enforced', 'Enforced'),
    ('verified_effective', 'Verified effective'),
    ('alert_delivery_validated', 'Alert delivery validated'),
)
PROTECTION_STATE_KEYS = tuple(k for k, _l in PROTECTION_STATES)
assert PROTECTION_STATE_KEYS == C.PROTECTION_LADDER

# MFA and similar: enrollment is not enforcement (section 7).
ENFORCEMENT_CHOICES = (
    (C.ENFORCEMENT_ENFORCED, 'Enforced'),
    (C.ENFORCEMENT_ENROLLED_ONLY, 'Enrolled, not enforced'),
    (C.ENFORCEMENT_AVAILABLE_ONLY, 'Available only'),
)
# Evidence source of a control answer (the engine's freshness limits are per source).
EVIDENCE_SOURCES = (
    ('integration', 'Integration'), ('scan', 'Scan'), ('technician', 'Technician'),
    ('document', 'Document'), ('customer', 'Customer'),
)
UNKNOWN_MODES = (
    (C.UNKNOWN_PESSIMISTIC, 'Pessimistic: unknown earns no credit (still labelled unknown)'),
    (C.UNKNOWN_CONSERVATIVE, 'Conservative: small credit, well below an unverified control'),
    (C.UNKNOWN_NEUTRAL, 'Neutral: half credit, the most favourable mode allowed'),
)

# --- provenance (owner direction 2026-12-11) -----------------------------------
PROVENANCE_CHOICES = (
    ('unknown', 'Not recorded'),
    ('manual', 'Entered manually'),
    ('customer_self_reported', 'Customer self-reported'),
    ('integration_observed', 'Observed by an integration'),
    ('ai_suggested', 'AI suggested (OPTIONAL AI, unconfirmed)'),
    ('technician_verified', 'Technician verified'),
)
PROVENANCE_KEYS = tuple(k for k, _l in PROVENANCE_CHOICES)
UNCONFIRMED_PROVENANCE = C.UNCONFIRMED_PROVENANCES
assert set(PROVENANCE_KEYS) - {'unknown'} == set(C.PROVENANCES)

# --- scopes of a control assessment (section 6) -----------------------------------
SCOPE_KINDS = (
    ('customer', 'Whole customer'),
    ('location', 'Location'),
    ('zone', 'Network / VLAN / security zone'),
    ('service', 'External service'),
    ('remote_workers', 'Remote workers'),
    ('asset', 'Asset'),
    ('population', 'User population / account type'),
)

# --- criticality (section 4) -------------------------------------------------------
CRITICALITY_CHOICES = (
    ('mission_critical', 'Mission critical'),
    ('business_critical', 'Business critical'),
    ('important', 'Important'),
    ('standard', 'Standard'),
    ('low_impact', 'Low impact'),
)
# assets.Service.criticality -> ours, so an existing service criticality is
# read rather than entered again.
SERVICE_CRITICALITY_MAP = {'critical': 'mission_critical', 'high': 'business_critical',
                           'medium': 'important', 'low': 'standard'}
# Criticality -> the engine's 1..5 level (Scope.criticality).
CRITICALITY_LEVEL = {'mission_critical': 5, 'business_critical': 4, 'important': 3, 'standard': 2,
                     'low_impact': 1}

# --- data classification (section 4) -----------------------------------------------
DATA_CLASSIFICATIONS = (
    ('public', 'Public information'),
    ('internal', 'Internal information'),
    ('confidential', 'Confidential information'),
    ('pii', 'Personally identifiable information'),
    ('phi', 'Protected health information'),
    ('payment_card', 'Payment card information'),
    ('financial', 'Financial information'),
    ('legal_privileged', 'Legal and privileged information'),
    ('intellectual_property', 'Intellectual property'),
    ('government', 'Government information'),
    ('customer_credentials', 'Customer credentials'),
    ('employee_records', 'Employee records'),
    ('other_regulated', 'Other regulated information'),
)
REGULATED_CLASSES = frozenset({'pii', 'phi', 'payment_card', 'financial', 'government', 'other_regulated'})
IMPACT_LEVELS = (
    ('unknown', 'Unknown'),
    ('negligible', 'Negligible'),
    ('minor', 'Minor'),
    ('moderate', 'Moderate'),
    ('major', 'Major'),
    ('severe', 'Severe'),
)

# --- industry templates (section 4) --------------------------------------------------
INDUSTRY_TEMPLATES = (
    ('small_business', 'Small business'),
    ('professional_services', 'Professional services'),
    ('legal', 'Legal'),
    ('healthcare', 'Healthcare'),
    ('financial_services', 'Financial services'),
    ('manufacturing', 'Manufacturing'),
    ('retail', 'Retail'),
    ('education', 'Education'),
    ('government', 'Government'),
    ('nonprofit', 'Nonprofit'),
    ('technology_provider', 'Technology providers'),
    ('msp', 'MSPs'),
    ('custom', 'Custom'),
)

# --- external services (section 5) ---------------------------------------------------
EXTERNAL_APP_TYPES = (
    ('public_website', 'Public website'), ('customer_portal', 'Customer portal'),
    ('employee_portal', 'Employee portal'), ('iis_app', 'IIS application'), ('apache_app', 'Apache application'),
    ('nginx_app', 'Nginx application'), ('exchange_owa', 'Exchange / OWA'), ('rdp', 'Remote Desktop'),
    ('rd_gateway', 'RD Gateway'), ('remote_app', 'Remote applications'), ('vpn', 'VPN'), ('ztna', 'ZTNA'),
    ('ftp', 'FTP'), ('sftp', 'SFTP'), ('api', 'API'), ('web_service', 'Web service'),
    ('database', 'Database service'), ('voip_pbx', 'VoIP / PBX'), ('camera_nvr', 'Cameras / NVR'),
    ('physical_access', 'Physical access control'), ('nas_file_sharing', 'NAS / file sharing'),
    ('hypervisor_mgmt', 'Hypervisor management'), ('firewall_mgmt', 'Firewall management'),
    ('rmm_remote_support', 'RMM / remote support'), ('accounting_app', 'Accounting application'),
    ('legal_app', 'Legal application'), ('medical_app', 'Medical application'), ('erp', 'ERP'), ('crm', 'CRM'),
    ('custom_app', 'Custom application'), ('vendor_hosted', 'Vendor-hosted service'),
    ('cloud_app', 'Cloud application'), ('other', 'Other'),
)
HOSTING_TYPES = (
    ('unknown', 'Unknown'), ('customer_office', 'Customer office'), ('customer_location', 'Specific customer location'),
    ('msp_datacenter', 'MSP data center'), ('customer_datacenter', 'Customer data center'),
    ('colocation', 'Colocation'), ('public_cloud', 'Public cloud'), ('private_cloud', 'Private cloud'),
    ('vendor_hosted', 'Vendor hosted'), ('shared_hosting', 'Shared hosting'), ('saas', 'SaaS'),
)
# The engine's Scope.exposure and Scope.public_access_purpose (context-aware
# scoring: a worldwide public website is not penalised for having no
# geographic restriction).
EXPOSURE_CHOICES = (
    (C.EXPOSURE_INTERNET_FACING, 'Internet-facing'),
    (C.EXPOSURE_PARTNER, 'Reachable from partner / vendor networks'),
    (C.EXPOSURE_REMOTE_ACCESS, 'Reachable through VPN / ZTNA / remote tools'),
    (C.EXPOSURE_INTERNAL, 'Internal'),
    (C.EXPOSURE_ISOLATED, 'Isolated'),
)
PUBLIC_ACCESS_PURPOSES = (
    (C.PURPOSE_WORLDWIDE_PUBLIC, 'Worldwide public (e.g. public website)'),
    (C.PURPOSE_CUSTOMER_FACING, 'Customer-facing'),
    (C.PURPOSE_EMPLOYEE_ONLY, 'Employees only'),
    (C.PURPOSE_PARTNER_ONLY, 'Partners only'),
    (C.PURPOSE_VENDOR_ACCESS, 'Vendor access'),
)
RESPONSIBILITY_CHOICES = (
    ('unknown', 'Unknown'), ('msp', 'MSP'), ('customer', 'Customer'), ('vendor', 'Vendor'), ('shared', 'Shared'),
)

# --- findings (section 19) -----------------------------------------------------------
SEVERITIES = (
    (C.SEVERITY_CRITICAL, 'Critical'), (C.SEVERITY_HIGH, 'High'), (C.SEVERITY_MEDIUM, 'Medium'),
    (C.SEVERITY_LOW, 'Low'), (C.SEVERITY_INFO, 'Informational'),
)
FINDING_STATUSES = (
    ('new', 'New'), ('under_review', 'Under review'), ('confirmed', 'Confirmed'), ('assigned', 'Assigned'),
    ('scheduled', 'Scheduled'), ('in_progress', 'In progress'), ('awaiting_customer', 'Awaiting customer'),
    ('awaiting_vendor', 'Awaiting vendor'), ('pending_verification', 'Pending verification'),
    ('remediated', 'Remediated'), ('accepted_risk', 'Accepted risk'), ('false_positive', 'False positive'),
    ('reopened', 'Reopened'),
)
OPEN_FINDING_STATUSES = frozenset(k for k, _l in FINDING_STATUSES) - {'remediated', 'false_positive'}
# Workflow status (section 19) -> the engine's Finding.status. Accepted risk
# keeps counting (the engine's `accepted_risk` flag is set as well); only a
# verified remediation or a false positive stops counting.
FINDING_ENGINE_STATUS = {
    'new': C.FINDING_OPEN, 'under_review': C.FINDING_OPEN, 'confirmed': C.FINDING_OPEN, 'assigned': C.FINDING_OPEN,
    'scheduled': C.FINDING_OPEN, 'awaiting_customer': C.FINDING_OPEN, 'awaiting_vendor': C.FINDING_OPEN,
    'accepted_risk': C.FINDING_OPEN, 'in_progress': C.FINDING_IN_PROGRESS,
    'pending_verification': C.FINDING_RESOLVED_UNVERIFIED, 'remediated': C.FINDING_REMEDIATED_VERIFIED,
    'false_positive': C.FINDING_FALSE_POSITIVE, 'reopened': C.FINDING_REOPENED,
}
DETECTION_SOURCES = (
    ('manual', 'Manual'), ('assessment', 'Assessment'), ('automated', 'Automated rule'),
    ('integration', 'Integration'), ('threat_intel', 'Threat intelligence'),
)

# --- risk exceptions / decisions (section 21) ----------------------------------------
DECISION_STATUSES = (
    ('pending_approval', 'Pending approval'), ('approved', 'Approved'), ('declined', 'Declined'),
    ('deferred', 'Deferred'), ('accepted_risk', 'Accepted risk'), ('temporary_exception', 'Temporary exception'),
    ('expired', 'Expired'), ('revoked', 'Revoked'),
    # 118.22: a decision to transfer the risk (cyber insurance, a third party), and a request the approver refused.
    ('transferred', 'Transferred (insurance)'), ('rejected', 'Request rejected'),
)

# --- assessments and snapshots ---------------------------------------------------------
ASSESSMENT_STATUSES = (
    ('draft', 'Draft'), ('in_progress', 'In progress'), ('in_review', 'In review'),
    ('approved', 'Approved'), ('expired', 'Expired'), ('archived', 'Archived'),
)
SNAPSHOT_KINDS = (
    ('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly'), ('manual', 'Manual assessment'),
    ('before_remediation', 'Before remediation'), ('after_remediation', 'After remediation'),
    ('qbr', 'Quarterly business review'), ('incident', 'Incident-related'),
)

# --- AI score adjustment (owner direction 2026-12-11, section 4) ----------------------
AI_ADJUSTMENT_MODES = (
    (C.AI_ADJUST_OFF, 'Off'),
    (C.AI_ADJUST_SUGGEST, 'Suggest: a technician accepts or rejects'),
    (C.AI_ADJUST_AUTO, 'Auto-apply: applied, labelled and revertible'),
)
# The engine's ScoreAdjustment.decision values.
ADJUSTMENT_DECISIONS = (
    (C.ADJ_PENDING, 'Pending'), (C.ADJ_ACCEPTED, 'Accepted'), (C.ADJ_REJECTED, 'Rejected'),
    (C.ADJ_REVERTED, 'Reverted'),
)
# Displayed status: proposed / accepted / rejected / auto-applied / reverted / stale.
ADJUSTMENT_STATUSES = (
    ('proposed', 'Proposed'), ('accepted', 'Accepted'), ('rejected', 'Rejected'),
    ('auto_applied', 'Auto-applied'), ('reverted', 'Reverted'), ('stale', 'Stale'),
)
MAX_ADJUSTMENT_POINTS = 25

# --- observation sources (section 18) --------------------------------------------------
OBSERVATION_SOURCES = (
    ('manual', 'Manual documentation'), ('customer_self_reported', 'Customer self-reported'),
    ('technician_verification', 'Technician verification'), ('integration', 'Integration adapter'),
    ('clientst0r_record', 'Existing Clientst0r record'),
    ('import', 'Imported file or generic connector'),  # 119.2 (119.20 / 119.21 / 119.23)
)
# Observation source -> the engine's ControlResult.evidence_source (freshness
# limits and confidence are per evidence source).
EVIDENCE_SOURCE_FOR_OBSERVATION = {
    'manual': 'document', 'customer_self_reported': 'customer', 'technician_verification': 'technician',
    'integration': 'integration', 'clientst0r_record': 'document', 'import': 'integration',
}

# --- applicability facts ----------------------------------------------------------------
# A control definition's `applies_when` lists facts; it applies when every
# listed fact is true for the customer (empty = always applies). The adapter
# (threat_exposure.adapter.profile_facts) computes them from existing records
# and the business profile; an unknown fact counts as "applies" so a missing
# answer never hides a control.
APPLICABILITY_FACTS = (
    ('has_external_services', 'The customer has internet-facing services'),
    ('uses_m365', 'The customer uses Microsoft 365'),
    ('uses_google_workspace', 'The customer uses Google Workspace'),
    ('uses_cloud', 'The customer uses cloud or SaaS services'),
    ('has_remote_access', 'The customer has remote access methods'),
    ('has_remote_workers', 'The customer has remote workers'),
    ('has_servers', 'The customer has servers'),
    ('has_locations', 'The customer has physical locations'),
    ('has_server_room', 'A location has a server room or network closet'),
    ('has_wireless', 'The customer has wireless networks'),
    ('has_vendors', 'The customer has vendors with access'),
    ('handles_regulated_data', 'The customer handles regulated data'),
    ('handles_payment_cards', 'The customer handles payment card data'),
    ('has_email', 'The customer uses business e-mail'),
)
APPLICABILITY_FACT_KEYS = tuple(k for k, _l in APPLICABILITY_FACTS)

# --- threat intelligence match status (119.9) ------------------------------------
# A match whose threat was rejected (CVE rejected) or withdrawn shows
# "withdrawn": it carries no engine signal and is never deleted; a status a
# technician recorded stays in AdvisoryMatch.manual_* and returns if the threat
# is reinstated. Not an engine status (the engine only weighs confirmed and
# potentially affected), so it lives here rather than in scoring.constants.
INTEL_WITHDRAWN = 'withdrawn'
