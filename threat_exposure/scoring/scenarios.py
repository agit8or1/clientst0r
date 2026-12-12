"""Threat scenario model (118.20, spec section 16). Pure, deterministic and versioned.

A scenario (ransomware, business email compromise, ...) is evaluated from an engine `AssessmentResult`: the
per-control credit, status and confidence the engine already computed (so unknown, stale, unconfirmed and
accepted-risk values keep exactly the treatment of the main score), the profile and scopes of its inputs, the
counted findings and incidents, and the critical overrides the engine triggered. No database, no clock.

Per scenario:

    preventive mitigation  m_p = weighted mean credit of its preventive safeguards
    recovery mitigation    m_r = weighted mean credit of its recovery safeguards
    (a safeguard answered per scope counts its WEAKEST scope, so many healthy assets never mask a weak one)

    inherent likelihood  L_i = clamp(base x exposure + pressure, 1, 5)
    residual likelihood  L_r = 1 + (L_i - 1) x (1 - PREVENT_STRENGTH x m_p)
    inherent impact      I_i = clamp(weighted business impact / data sensitivity / criticality, 1, 5)
    residual impact      I_r = 1 + (I_i - 1) x (1 - RECOVER_STRENGTH x m_r)
    inherent risk        = L_i x I_i / 25 x 100
    residual risk        = max(L_r x I_r / 25 x 100, floor of the triggered overrides the scenario names)

Higher means more risk. Likelihood and impact are 1-5 *ratings* (an estimate from the documented posture), never
statistically validated incident probabilities. Unknown safeguards earn only the engine's conservative unknown
credit and lower completeness; below the insufficient-data threshold the scenario shows "Insufficient data"
(with the conservative estimate kept for staff), never a favourable rating. A confirmed critical override is never
hidden behind "Insufficient data".
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from . import constants as C
from .config import DEFAULT_MODEL, ScoringModel
from .engine import band_for, round_score

SCENARIO_MODEL_VERSION = 'tea-scen-2026.1'

PREVENT_STRENGTH = 0.8   # full prevention keeps 20 % of the likelihood above the minimum
RECOVER_STRENGTH = 0.5   # recovery safeguards halve the impact above the minimum at most
PRESSURE_CAP = 1.5

LEVEL_LABELS = {1: 'Very low', 2: 'Low', 3: 'Moderate', 4: 'High', 5: 'Very high'}

# Exposure kinds: how the scenario's starting likelihood depends on documented exposure.
EXP_ANY = 'any'
EXP_INTERNET = 'internet_facing'
EXP_REMOTE = 'remote_access'

_STATUS_RANK = {'missing': 0, 'stale': 1, 'unknown': 2, 'partial': 3, 'compensating': 4, 'effective': 5}
_GAP_STATUSES = ('missing', 'partial')
_UNKNOWN_STATUSES = ('unknown', 'stale')


@dataclass(frozen=True)
class ScenarioDefinition:
    key: str
    title: str
    description: str
    base_likelihood: float                       # 1..5 starting threat pressure (a product default)
    primary_categories: Tuple[str, ...]          # the scenario is not applicable when all of these are N/A
    prevent: Tuple[Tuple[str, float], ...]       # (control id, weight) reducing likelihood
    recover: Tuple[Tuple[str, float], ...] = ()  # (control id, weight) reducing impact
    impact_weights: Tuple[float, float, float] = (0.4, 0.3, 0.3)  # business impact, data sensitivity, criticality
    exposure: str = EXP_ANY
    override_keys: Tuple[str, ...] = ()
    incident_pressure: bool = False              # unresolved incidents raise its likelihood
    data_classes: Tuple[str, ...] = ()           # relevant data classifications (shown by the Django layer)
    business_processes: bool = True              # affected business processes are shown


SCENARIOS: Tuple[ScenarioDefinition, ...] = (
    ScenarioDefinition(
        'internet_app_compromise', 'Internet-facing application compromise',
        'An attacker exploits an internet-facing application or service (a portal, VPN, mail or web server) '
        'through a missing patch, weak or missing authentication or an exposed administrative interface.',
        4, (C.EXTERNAL_EXPOSURE,),
        prevent=(('external-exposure-authentication-required', 5), ('external-exposure-no-applicable-known-exploited-vulnerability', 5),
                 ('external-exposure-current-security-patches', 4), ('external-exposure-supported-software-and-operating-system', 3),
                 ('external-exposure-mfa-enforced', 3), ('external-exposure-web-application-firewall', 3),
                 ('external-exposure-source-ip-restrictions', 2), ('external-exposure-inbound-ip-reputation-blocking', 2),
                 ('external-exposure-network-isolation-dmz-placement', 2), ('external-exposure-geographic-restrictions', 1),
                 ('external-exposure-intrusion-prevention-ips', 1), ('external-exposure-application-security-review', 1),
                 ('external-exposure-tls-configuration', 1)),
        recover=(('external-exposure-backup-coverage', 2), ('external-exposure-restore-verification', 1),
                 ('external-exposure-security-alerting', 1), ('external-exposure-incident-response-ownership', 1)),
        impact_weights=(0.4, 0.3, 0.3), exposure=EXP_INTERNET,
        override_keys=(C.OVERRIDE_KEV_INTERNET_FACING, C.OVERRIDE_UNAUTH_PUBLIC_ADMIN,
                       C.OVERRIDE_UNSUPPORTED_INTERNET_SERVER, C.OVERRIDE_PUBLIC_RDP_NO_MFA),
        data_classes=('pii', 'financial', 'customer_credentials', 'confidential')),
    ScenarioDefinition(
        'ransomware', 'Ransomware',
        'Malware encrypts or destroys servers, workstations and file shares and the business cannot work until '
        'systems are restored from backups.',
        4, (C.ENDPOINT, C.BACKUP),
        prevent=(('endpoint-edr-coverage', 4), ('endpoint-security-agent-operational', 3),
                 ('endpoint-operating-system-security-updates', 3), ('endpoint-no-applicable-known-exploited-vulnerabilities', 3),
                 ('identity-mfa-enforcement', 3), ('identity-administrative-mfa-enforcement', 3),
                 ('remote-access-no-public-remote-desktop-without-mfa', 3), ('endpoint-local-administrator-access-restricted', 2),
                 ('email-anti-malware', 2), ('monitoring-edr-monitoring', 2), ('endpoint-application-control', 1),
                 ('email-attachment-protection', 1), ('internal-network-dns-filtering', 1),
                 ('internal-network-server-isolation', 1), ('human-security-awareness-training', 1),
                 ('monitoring-after-hours-coverage', 1)),
        recover=(('backup-recoverable-backups-for-critical-systems', 5), ('backup-immutable-backups', 4),
                 ('backup-offline-backups', 3), ('backup-restore-test-succeeded', 3),
                 ('backup-separate-backup-credentials', 2), ('backup-documented-recovery-procedures', 1),
                 ('monitoring-incident-response-procedures', 1)),
        impact_weights=(0.5, 0.2, 0.3),
        override_keys=(C.OVERRIDE_ACTIVE_COMPROMISE, C.OVERRIDE_NO_RECOVERABLE_BACKUPS, C.OVERRIDE_PUBLIC_RDP_NO_MFA,
                       C.OVERRIDE_KEV_INTERNET_FACING),
        incident_pressure=True),
    ScenarioDefinition(
        'business_email_compromise', 'Business email compromise',
        'A mailbox is taken over or a sender is impersonated to redirect payments, change bank details or '
        'request sensitive information.',
        4, (C.EMAIL,),
        prevent=(('identity-mfa-enforcement', 4), ('email-payment-change-verification-procedures', 4),
                 ('email-dmarc-enforcement', 3), ('email-anti-phishing', 3), ('email-impersonation-protection', 2),
                 ('email-external-forwarding-restricted', 2), ('email-suspicious-mailbox-rules-monitored', 2),
                 ('identity-legacy-authentication-blocked', 2), ('identity-conditional-access', 2),
                 ('email-business-email-compromise-procedures', 2), ('human-security-awareness-training', 2),
                 ('email-external-sender-identification', 1), ('human-phishing-simulations', 1)),
        recover=(('email-compromised-account-monitoring', 2), ('email-mailbox-auditing', 1)),
        impact_weights=(0.5, 0.3, 0.2), data_classes=('financial', 'confidential')),
    ScenarioDefinition(
        'credential_theft', 'Credential theft',
        'User or administrator passwords are phished, guessed or reused from a breach and used to sign in.',
        4, (C.IDENTITY,),
        prevent=(('identity-mfa-enforcement', 4), ('identity-administrative-mfa-enforcement', 4),
                 ('identity-phishing-resistant-authentication', 2), ('identity-legacy-authentication-blocked', 2),
                 ('identity-conditional-access', 2), ('identity-separate-administrator-accounts', 2),
                 ('email-anti-phishing', 2), ('identity-mfa-method-strength', 1), ('identity-sign-in-risk-policies', 1),
                 ('identity-password-policy', 1), ('identity-password-manager-adoption', 1),
                 ('internal-network-phishing-protection', 1), ('human-phishing-simulations', 1)),
        recover=(('identity-account-monitoring', 2), ('email-compromised-account-monitoring', 1),
                 ('identity-session-controls', 1)),
        impact_weights=(0.3, 0.4, 0.3), override_keys=(C.OVERRIDE_PRIVILEGED_CLOUD_NO_MFA,)),
    ScenarioDefinition(
        'unauthorized_remote_access', 'Unauthorized remote access',
        'Someone connects through remote desktop, a VPN or a remote support tool that is exposed, unapproved or '
        'not protected by multi-factor authentication.',
        3, (C.REMOTE_ACCESS,),
        prevent=(('remote-access-no-public-remote-desktop-without-mfa', 5), ('remote-access-remote-access-mfa-enforced', 4),
                 ('remote-access-no-unauthorized-remote-access-applications', 3),
                 ('external-exposure-public-remote-desktop-restricted', 3), ('remote-access-remote-access-methods-inventoried', 2),
                 ('remote-access-vendor-remote-access-controlled', 2), ('endpoint-unauthorized-remote-support-tools-absent', 2),
                 ('identity-vpn-mfa', 2), ('remote-access-no-redundant-or-abandoned-remote-access', 1),
                 ('remote-access-source-restrictions-on-remote-access', 1), ('remote-access-access-reviewed', 1)),
        recover=(('remote-access-session-logging', 2), ('remote-access-session-recording', 1)),
        impact_weights=(0.4, 0.3, 0.3), exposure=EXP_REMOTE, override_keys=(C.OVERRIDE_PUBLIC_RDP_NO_MFA,)),
    ScenarioDefinition(
        'data_exfiltration', 'Data exfiltration',
        'An attacker who gained a foothold copies business or customer data out of the network or cloud services.',
        3, (C.DATA_PROTECTION, C.INTERNAL_NETWORK),
        prevent=(('internal-network-outbound-malicious-ip-blocking', 3), ('data-protection-dlp-coverage', 2),
                 ('data-protection-encryption-at-rest', 2), ('data-protection-sensitive-data-locations-known', 2),
                 ('internal-network-default-outbound-policy-restricted', 2), ('endpoint-edr-coverage', 2),
                 ('identity-mfa-enforcement', 2), ('data-protection-data-access-reviews', 1),
                 ('internal-network-proxy-and-anonymizer-restrictions', 1), ('internal-network-east-west-traffic-monitoring', 1),
                 ('cloud-saas-external-sharing-controlled', 1), ('data-protection-personal-cloud-storage-restricted', 1)),
        recover=(('monitoring-centralized-logging', 2), ('monitoring-siem', 1), ('monitoring-incident-response-procedures', 1)),
        impact_weights=(0.2, 0.6, 0.2), override_keys=(C.OVERRIDE_ACTIVE_COMPROMISE,), incident_pressure=True,
        data_classes=('pii', 'phi', 'payment_card', 'financial', 'intellectual_property', 'customer_credentials')),
    ScenarioDefinition(
        'insider_threat', 'Insider threats',
        'A current or former employee or contractor misuses access they hold, or should no longer hold, to take '
        'or damage data.',
        2, (C.IDENTITY, C.DATA_PROTECTION),
        prevent=(('identity-former-employee-accounts-removed', 3), ('identity-employee-offboarding-process', 3),
                 ('identity-periodic-access-reviews', 2), ('identity-privileged-access-management', 2),
                 ('data-protection-data-access-reviews', 2), ('identity-local-administrator-permissions-restricted', 1),
                 ('identity-shared-accounts-controlled', 1), ('data-protection-dlp-coverage', 1),
                 ('data-protection-usb-controls', 1), ('endpoint-usb-restrictions', 1), ('human-acceptable-use-policy', 1),
                 ('human-policy-acknowledgements', 1)),
        recover=(('identity-account-monitoring', 2), ('monitoring-centralized-logging', 1), ('email-mailbox-auditing', 1)),
        impact_weights=(0.3, 0.5, 0.2), data_classes=('pii', 'financial', 'intellectual_property', 'employee_records')),
    ScenarioDefinition(
        'vendor_compromise', 'Vendor compromise',
        'A supplier, software vendor or IT provider with access to the environment is breached and that access is '
        'used against the customer.',
        3, (C.THIRD_PARTY,),
        prevent=(('third-party-vendor-mfa', 3), ('third-party-vendor-administrative-access-controlled', 3),
                 ('third-party-vendor-inventory', 2), ('third-party-vendor-remote-access-reviewed', 2),
                 ('remote-access-vendor-remote-access-controlled', 2), ('third-party-vendor-access-expiration', 1),
                 ('third-party-vendor-security-assessments', 1), ('third-party-vendor-offboarding', 1),
                 ('third-party-vendor-application-access-reviewed', 1)),
        recover=(('third-party-vendor-incident-notification', 2), ('remote-access-session-logging', 1)),
        impact_weights=(0.4, 0.3, 0.3)),
    ScenarioDefinition(
        'cloud_account_compromise', 'Cloud account compromise',
        'A Microsoft 365, Google Workspace or cloud administrator account is taken over, giving control of mail, '
        'files and tenant settings.',
        4, (C.CLOUD_SAAS, C.IDENTITY),
        prevent=(('cloud-saas-privileged-cloud-accounts-with-mfa', 5), ('identity-administrative-mfa-enforcement', 4),
                 ('identity-mfa-enforcement', 3), ('identity-conditional-access', 2), ('identity-legacy-authentication-blocked', 2),
                 ('cloud-saas-administrative-roles-reviewed', 2), ('cloud-saas-microsoft-365-security-configuration', 2),
                 ('cloud-saas-google-workspace-security-configuration', 2), ('cloud-saas-oauth-grants-reviewed', 1),
                 ('identity-emergency-access-accounts', 1)),
        recover=(('cloud-saas-cloud-audit-logging', 2), ('cloud-saas-cloud-security-alerts', 2), ('cloud-saas-cloud-backup', 2),
                 ('backup-microsoft-365-backups', 2), ('monitoring-cloud-monitoring', 1)),
        impact_weights=(0.4, 0.4, 0.2), override_keys=(C.OVERRIDE_PRIVILEGED_CLOUD_NO_MFA,)),
    ScenarioDefinition(
        'unauthorized_file_sharing', 'Unauthorized file sharing',
        'Files are shared with outside parties or through anonymous links, by mistake or deliberately.',
        3, (C.CLOUD_SAAS, C.DATA_PROTECTION),
        prevent=(('cloud-saas-external-sharing-controlled', 4), ('cloud-saas-anonymous-sharing-links-restricted', 4),
                 ('cloud-saas-guest-accounts-reviewed-cloud', 2), ('data-protection-secure-file-sharing', 2),
                 ('data-protection-dlp-coverage', 2), ('data-protection-personal-cloud-storage-restricted', 1),
                 ('data-protection-personal-email-restricted', 1), ('data-protection-data-classification-documented', 1),
                 ('human-acceptable-use-policy', 1)),
        recover=(('cloud-saas-cloud-audit-logging', 2), ('cloud-saas-shadow-it-monitored', 1)),
        impact_weights=(0.2, 0.6, 0.2), data_classes=('pii', 'phi', 'financial', 'intellectual_property', 'confidential')),
    ScenarioDefinition(
        'backup_destruction', 'Backup destruction',
        'An attacker or a failure deletes, encrypts or corrupts the backups themselves, so a restore is no longer '
        'possible.',
        3, (C.BACKUP,),
        prevent=(('backup-separate-backup-credentials', 4), ('backup-backup-administrative-mfa', 4),
                 ('backup-immutable-backups', 4), ('backup-offline-backups', 3), ('backup-backup-network-isolation', 2),
                 ('internal-network-backup-network-isolation', 2), ('backup-backup-monitoring', 2),
                 ('identity-administrative-mfa-enforcement', 2), ('backup-backup-alert-delivery', 1)),
        recover=(('backup-recoverable-backups-for-critical-systems', 3), ('backup-offsite-backups', 3),
                 ('backup-geographic-separation', 2), ('backup-restore-test-succeeded', 2)),
        impact_weights=(0.6, 0.1, 0.3), override_keys=(C.OVERRIDE_NO_RECOVERABLE_BACKUPS,)),
    ScenarioDefinition(
        'critical_infrastructure_loss', 'Loss of critical infrastructure',
        'A firewall, server, network link or site fails (hardware fault, end of support, power or environment) '
        'and the systems that depend on it stop.',
        2, (C.INTERNAL_NETWORK, C.PHYSICAL, C.BACKUP),
        prevent=(('internal-network-high-availability', 2), ('internal-network-internet-redundancy', 2),
                 ('internal-network-firewall-firmware-supported', 2), ('internal-network-configuration-backups', 2),
                 ('endpoint-no-unsupported-operating-systems', 2), ('physical-ups', 2), ('physical-generator', 1),
                 ('physical-environmental-monitoring', 1), ('physical-fire-protection', 1), ('monitoring-rmm-monitoring', 1),
                 ('monitoring-no-monitoring-failures', 1)),
        recover=(('backup-recoverable-backups-for-critical-systems', 3), ('backup-full-disaster-recovery-test', 2),
                 ('backup-documented-recovery-procedures', 2), ('backup-recovery-time-objective-defined', 1),
                 ('backup-network-device-backups', 1), ('backup-firewall-configuration-backups', 1)),
        impact_weights=(0.6, 0.1, 0.3), override_keys=(C.OVERRIDE_NO_RECOVERABLE_BACKUPS,)),
    ScenarioDefinition(
        'physical_theft', 'Physical equipment theft',
        'Laptops, servers or network equipment are stolen from an office, a vehicle or a home, together with the '
        'data on them.',
        2, (C.PHYSICAL,),
        prevent=(('endpoint-disk-encryption', 4), ('physical-server-room-access', 3), ('physical-network-closet-access', 2),
                 ('physical-door-access-control', 2), ('physical-equipment-security', 2),
                 ('data-protection-encryption-at-rest', 2), ('physical-surveillance', 1), ('physical-visitor-management', 1),
                 ('physical-equipment-disposal', 1), ('data-protection-secure-disposal', 1)),
        recover=(('endpoint-device-management-enrollment', 1), ('backup-recoverable-backups-for-critical-systems', 1)),
        impact_weights=(0.3, 0.5, 0.2), data_classes=('pii', 'phi', 'payment_card', 'financial')),
    ScenarioDefinition(
        'business_interruption', 'Business interruption',
        'An incident of any kind stops the business from operating for longer than it can tolerate because '
        'detection, response or recovery is slow.',
        3, (C.BACKUP, C.MONITORING),
        prevent=(('monitoring-after-hours-coverage', 2), ('monitoring-no-monitoring-failures', 2), ('endpoint-edr-coverage', 2),
                 ('monitoring-security-alert-routing', 1), ('monitoring-emergency-escalation', 1),
                 ('internal-network-internet-redundancy', 1), ('internal-network-high-availability', 1),
                 ('third-party-single-points-of-failure-identified', 1)),
        recover=(('backup-recoverable-backups-for-critical-systems', 4), ('backup-restore-test-succeeded', 3),
                 ('backup-full-disaster-recovery-test', 2), ('backup-documented-recovery-procedures', 2),
                 ('monitoring-incident-response-procedures', 2), ('backup-recovery-time-objective-defined', 1),
                 ('backup-recovery-dependencies-documented', 1), ('monitoring-recovery-procedures-incident', 1)),
        impact_weights=(0.7, 0.0, 0.3),
        override_keys=(C.OVERRIDE_ACTIVE_COMPROMISE, C.OVERRIDE_NO_RECOVERABLE_BACKUPS), incident_pressure=True),
    ScenarioDefinition(
        'sensitive_information_disclosure', 'Sensitive information disclosure',
        'Regulated or confidential information is exposed through unencrypted mail or storage, a misdirected '
        'message, a public link or an AI tool.',
        3, (C.DATA_PROTECTION, C.EMAIL),
        prevent=(('data-protection-encryption-in-transit', 2), ('data-protection-encryption-at-rest', 2),
                 ('email-email-encryption', 2), ('data-protection-dlp-coverage', 2),
                 ('data-protection-data-classification-documented', 2), ('data-protection-sensitive-data-locations-known', 2),
                 ('data-protection-generative-ai-data-handling-policy', 1), ('cloud-saas-anonymous-sharing-links-restricted', 1),
                 ('human-social-engineering-awareness', 1), ('external-exposure-tls-configuration', 1)),
        recover=(('monitoring-customer-notification-procedures', 1), ('monitoring-cyber-insurance-notification-procedures', 1),
                 ('monitoring-evidence-preservation-procedures', 1)),
        impact_weights=(0.2, 0.7, 0.1), data_classes=('pii', 'phi', 'payment_card', 'financial', 'legal_privileged', 'employee_records', 'government')),
    ScenarioDefinition(
        'critical_vendor_service_loss', 'Loss of critical vendor services',
        'A cloud application, internet provider or other supplier the business depends on becomes unavailable '
        'or goes out of business.',
        2, (C.THIRD_PARTY,),
        prevent=(('third-party-vendor-dependencies-documented', 3), ('third-party-single-points-of-failure-identified', 3),
                 ('third-party-contractual-responsibilities', 2), ('internal-network-internet-redundancy', 2),
                 ('third-party-vendor-incident-notification', 1)),
        recover=(('cloud-saas-cloud-backup', 2), ('backup-saas-backups', 2), ('backup-recovery-dependencies-documented', 2),
                 ('backup-documented-recovery-procedures', 1)),
        impact_weights=(0.7, 0.0, 0.3)),
)

SCENARIO_KEYS = tuple(s.key for s in SCENARIOS)
_BY_KEY = {s.key: s for s in SCENARIOS}


def definition(key) -> Optional[ScenarioDefinition]:
    return _BY_KEY.get(key)


@dataclass(frozen=True)
class SafeguardResult:
    control_id: str
    name: str
    category: str
    role: str                     # 'prevent' or 'recover'
    weight: float
    credit: float                 # weakest scope's credit, 0..1
    status: str                   # worst status across scopes
    confidence: float             # 0..1, mean across scopes
    scopes: Tuple[Optional[str], ...]        # every scope the control is answered for (None = customer-wide)
    weak_scopes: Tuple[Optional[str], ...]   # scopes not effective
    provenance: str = ''
    accepted_risk: bool = False


@dataclass(frozen=True)
class ScenarioResult:
    key: str
    title: str
    description: str
    applicable: bool
    na_reason: str
    insufficient: bool
    insufficient_reason: str
    likelihood_inherent: float    # 1..5 ratings
    likelihood: float
    impact_inherent: float
    impact: float
    likelihood_level: int         # 1..5 for the heatmap
    impact_level: int
    inherent: int                 # 0..100, higher = more risk
    residual: Optional[int]       # None = insufficient data / not applicable
    residual_estimate: int        # conservative estimate, always computed for applicable scenarios
    band: str
    floor: int
    completeness: float           # percent, higher is better
    confidence: float             # percent, higher is better
    mitigation_prevent: float     # 0..1
    mitigation_recover: float
    pressure: float
    safeguards: Tuple[SafeguardResult, ...]
    existing: Tuple[str, ...]     # control ids of effective / compensating safeguards
    missing: Tuple[str, ...]      # control ids of missing or partial safeguards (ordered by weighted gap)
    unknown: Tuple[str, ...]      # control ids of unknown or stale safeguards
    affected_scopes: Tuple[str, ...]
    overrides: Tuple[str, ...]    # override keys raising the floor
    findings: Tuple[str, ...]     # counted finding dedup keys in the primary categories
    incidents: Tuple[str, ...]
    projected_residual: Optional[int]  # residual if every missing / partial / unknown safeguard were verified
    projected_reduction: Optional[int]
    explanation: Tuple[str, ...]
    model_version: str = SCENARIO_MODEL_VERSION


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _level(v):
    return int(_clamp(float(v) + 0.5 + 1e-9, 1, 5)) if v is not None else 0


def _controls_by_id(result):
    out: Dict[str, list] = {}
    cats = {}
    for cat in result.categories:
        cats[cat.category] = cat
        for ce in cat.controls:
            out.setdefault(ce.control_id, []).append(ce)
    return out, cats


def _aggregate(control_id, role, weight, explanations):
    app = [ce for ce in explanations if ce.status != 'not_applicable']
    if not app:
        return None
    worst = min(app, key=lambda ce: (ce.credit, _STATUS_RANK.get(ce.status, 2), ce.scope_id or ''))
    status = min((ce.status for ce in app), key=lambda s: _STATUS_RANK.get(s, 2))
    weak = tuple(sorted({ce.scope_id for ce in app if ce.status != 'effective'}, key=lambda s: s or ''))
    scopes = tuple(sorted({ce.scope_id for ce in app}, key=lambda s: s or ''))
    conf = sum(ce.confidence for ce in app) / len(app)
    return SafeguardResult(control_id, worst.name, worst.category, role, float(weight), float(worst.credit), status,
                           conf, scopes, weak, worst.provenance, any(ce.accepted_risk for ce in app))


def _mitigation(rows):
    tw = sum(r.weight for r in rows)
    if tw <= 0:
        return None
    return sum(r.weight * r.credit for r in rows) / tw


def _exposure(defn, inputs):
    """(factor, internet-facing scope ids) for the documented exposure."""
    scopes = inputs.scopes if inputs is not None else ()
    internet = tuple(s.scope_id for s in scopes if s.exposure == C.EXPOSURE_INTERNET_FACING)
    if defn.exposure == EXP_INTERNET:
        return 0.85 + 0.05 * min(len(internet), 5), internet
    if defn.exposure == EXP_REMOTE:
        remote = [s for s in scopes if s.exposure in (C.EXPOSURE_REMOTE_ACCESS, C.EXPOSURE_INTERNET_FACING)]
        return (1.1 if remote else 1.0), internet
    return 1.0, internet


def _impact(defn, inputs, internet_scopes):
    p = inputs.profile if inputs is not None else None
    bi, ds, cr = (p.business_impact, p.data_sensitivity, p.criticality) if p is not None else (3, 3, 3)
    wb, wd, wc = defn.impact_weights
    total = (wb + wd + wc) or 1.0
    base = (wb * _clamp(bi or 3, 1, 5) + wd * _clamp(ds or 3, 1, 5) + wc * _clamp(cr or 3, 1, 5)) / total
    if defn.exposure == EXP_INTERNET and internet_scopes and inputs is not None:
        top = max(_clamp(s.criticality or 3, 1, 5) for s in inputs.scopes if s.scope_id in internet_scopes)
        base = 0.6 * base + 0.4 * top
    return _clamp(base, 1, 5)


def _pressure(defn, result, cats):
    findings = []
    p = 0.0
    for cat in defn.primary_categories:
        cs = cats.get(cat)
        if cs is None or not cs.applicable:
            continue
        for f in cs.findings:
            if f.status not in C.FINDING_COUNTING_STATUSES:
                continue
            findings.append(f.key)
            p += 0.5 if f.severity in (C.SEVERITY_CRITICAL, C.SEVERITY_HIGH) or f.known_exploited else 0.2
    p = min(p, 1.0)
    incidents = []
    if defn.incident_pressure and result.inputs is not None:
        ip = 0.0
        for inc in result.inputs.incidents:
            if inc.status in C.INCIDENT_UNRESOLVED_STATUSES:
                incidents.append(inc.incident_id)
                ip += 1.0 if inc.confirmed_compromise else 0.5
        p += min(ip, 1.5)
    return min(p, PRESSURE_CAP), tuple(sorted(set(findings))), tuple(sorted(incidents))


def _risk(likelihood, impact):
    return likelihood * impact / 25.0 * 100.0


def _residual_parts(l_inh, i_inh, prevent_rows, recover_rows, fixed=frozenset()):
    def credit_rows(rows):
        return [r if r.control_id not in fixed else SafeguardResult(
            r.control_id, r.name, r.category, r.role, r.weight, 1.0, 'effective', r.confidence, r.scopes, (),
            r.provenance) for r in rows]
    mp = _mitigation(credit_rows(prevent_rows))
    mr = _mitigation(credit_rows(recover_rows))
    l_res = 1.0 + (l_inh - 1.0) * (1.0 - PREVENT_STRENGTH * (mp or 0.0))
    i_res = 1.0 + (i_inh - 1.0) * (1.0 - RECOVER_STRENGTH * (mr or 0.0)) if recover_rows else i_inh
    return l_res, i_res, mp or 0.0, mr or 0.0


def _not_applicable(defn, reason):
    return ScenarioResult(defn.key, defn.title, defn.description, False, reason, False, '', 0.0, 0.0, 0.0, 0.0, 0,
                          0, 0, None, 0, C.BAND_NOT_APPLICABLE, 0, 100.0, 100.0, 0.0, 0.0, 0.0, (), (), (), (), (), (),
                          (), (), None, None, ('Not applicable: %s' % reason,))


def evaluate_scenario(defn: ScenarioDefinition, result, model: ScoringModel = DEFAULT_MODEL) -> ScenarioResult:
    """One scenario from an engine AssessmentResult (deterministic)."""
    by_id, cats = _controls_by_id(result)
    primary = [cats.get(c) for c in defn.primary_categories]
    if primary and all(c is not None and not c.applicable for c in primary):
        just = '; '.join(sorted({c.na_justification for c in primary if c.na_justification}))
        return _not_applicable(defn, 'its categories were approved as not applicable' + (' (%s)' % just if just else ''))
    inputs = result.inputs

    prevent = [r for r in (_aggregate(k, 'prevent', w, by_id.get(k, ())) for k, w in defn.prevent) if r]
    recover = [r for r in (_aggregate(k, 'recover', w, by_id.get(k, ())) for k, w in defn.recover) if r]
    rows = prevent + recover
    factor, internet = _exposure(defn, inputs)
    pressure, finding_keys, incident_ids = _pressure(defn, result, cats)
    l_inh = _clamp(defn.base_likelihood * factor + pressure, 1, 5)
    i_inh = _impact(defn, inputs, internet)
    l_res, i_res, mp, mr = _residual_parts(l_inh, i_inh, prevent, recover)

    floors = {}
    for o in result.overrides:
        if o.key in defn.override_keys:
            floors[o.key] = max(floors.get(o.key, 0), o.floor)
    floor = max(floors.values(), default=0)
    inherent = round_score(_risk(l_inh, i_inh))
    estimate = round_score(max(_risk(l_res, i_res), floor))

    tw = sum(r.weight for r in rows)
    known_w = sum(r.weight for r in rows if r.status not in _UNKNOWN_STATUSES)
    completeness = 100.0 * known_w / tw if tw else 0.0
    confidence = 100.0 * sum(r.weight * r.confidence for r in rows) / tw if tw else 0.0

    insufficient_reason = ''
    if defn.exposure == EXP_INTERNET and not internet and not floor:
        insufficient_reason = ('no internet-facing service is documented; complete the external exposure inventory, '
                               'or have the category approved as not applicable')
    elif not rows and not floor:
        insufficient_reason = 'none of its safeguards are part of the assessment'
    elif completeness < model.insufficient_completeness and not floor:
        insufficient_reason = '%.0f%% of its safeguards are answered (minimum %.0f%%)' % (
            completeness, model.insufficient_completeness)
    insufficient = bool(insufficient_reason)

    def gap_key(r):
        return (-(r.weight * (1.0 - r.credit)), r.control_id)
    missing = tuple(r.control_id for r in sorted(rows, key=gap_key) if r.status in _GAP_STATUSES)
    unknown = tuple(r.control_id for r in sorted(rows, key=gap_key) if r.status in _UNKNOWN_STATUSES)
    existing = tuple(r.control_id for r in sorted(rows, key=lambda r: (-r.weight, r.control_id))
                     if r.status in ('effective', 'compensating'))
    affected = set()
    for r in rows:
        if r.status in _GAP_STATUSES + _UNKNOWN_STATUSES:
            affected.update(s for s in r.weak_scopes if s)
    if defn.exposure == EXP_INTERNET:
        affected.update(internet)

    # Projection: every missing, partial and unknown safeguard verified effective; the overrides those
    # controls raised are lifted, findings and incidents still count (a scenario-model estimate).
    fixed = frozenset(missing + unknown)
    projected = None
    reduction = None
    if fixed and not insufficient:
        lp, ip, _mp, _mr = _residual_parts(l_inh, i_inh, prevent, recover, fixed)
        refs = {'control:%s' % k for k in fixed}
        pfloor = max([o.floor for o in result.overrides if o.key in defn.override_keys
                      and o.source_ref not in refs] or [0])
        projected = round_score(max(_risk(lp, ip), pfloor))
        reduction = max(0, estimate - projected)

    names = {r.control_id: r.name or r.control_id for r in rows}
    expl = ['Likelihood %s (%.1f of 5) and impact %s (%.1f of 5) are estimated ratings from the documented '
            'posture, not measured incident probabilities.' % (LEVEL_LABELS[_level(l_res)], l_res,
                                                               LEVEL_LABELS[_level(i_res)], i_res)]
    if prevent:
        expl.append('Preventive safeguards earn %.0f%% of their possible credit; recovery safeguards %s.' % (
            100 * mp, ('%.0f%%' % (100 * mr)) if recover else 'are not part of the assessment'))
    if missing:
        expl.append('Largest gaps: %s.' % ', '.join(names[k] for k in missing[:3]))
    if unknown:
        expl.append('%d safeguard(s) are unknown or stale: they earn only a conservative credit and are not treated '
                    'as in place.' % len(unknown))
    if pressure:
        expl.append('Open findings or unresolved incidents raise the likelihood by %.1f.' % pressure)
    if floor:
        expl.append('A confirmed critical condition (%s) sets a minimum of %d.' % (', '.join(sorted(floors)), floor))
    if insufficient:
        expl.append('Insufficient data: %s.' % insufficient_reason)

    return ScenarioResult(
        key=defn.key, title=defn.title, description=defn.description, applicable=True, na_reason='',
        insufficient=insufficient, insufficient_reason=insufficient_reason,
        likelihood_inherent=round(l_inh, 2), likelihood=round(l_res, 2), impact_inherent=round(i_inh, 2),
        impact=round(i_res, 2), likelihood_level=_level(l_res), impact_level=_level(i_res), inherent=inherent,
        residual=None if insufficient else estimate, residual_estimate=estimate,
        band=C.BAND_INSUFFICIENT if insufficient else band_for(estimate, model), floor=floor,
        completeness=round(completeness, 1), confidence=round(confidence, 1), mitigation_prevent=round(mp, 4),
        mitigation_recover=round(mr, 4), pressure=round(pressure, 2), safeguards=tuple(rows), existing=existing,
        missing=missing, unknown=unknown, affected_scopes=tuple(sorted(affected)), overrides=tuple(sorted(floors)),
        findings=finding_keys, incidents=incident_ids, projected_residual=projected, projected_reduction=reduction,
        explanation=tuple(expl))


def evaluate(result, model: ScoringModel = DEFAULT_MODEL,
             definitions: Tuple[ScenarioDefinition, ...] = SCENARIOS) -> Tuple[ScenarioResult, ...]:
    """Every scenario for an engine result, in catalog order."""
    return tuple(evaluate_scenario(d, result, model) for d in definitions)


def to_dict(s: ScenarioResult, scope_names: Optional[Dict[str, str]] = None) -> dict:
    """JSON-safe form stored in ScoreResult.breakdown['scenarios']."""
    names = scope_names or {}
    return {
        'key': s.key, 'title': s.title, 'description': s.description, 'applicable': s.applicable,
        'na_reason': s.na_reason, 'insufficient': s.insufficient, 'insufficient_reason': s.insufficient_reason,
        'likelihood_inherent': s.likelihood_inherent, 'likelihood': s.likelihood,
        'impact_inherent': s.impact_inherent, 'impact': s.impact, 'likelihood_level': s.likelihood_level,
        'impact_level': s.impact_level, 'inherent': s.inherent, 'residual': s.residual,
        'residual_estimate': s.residual_estimate, 'band': s.band, 'floor': s.floor,
        'completeness': s.completeness, 'confidence': s.confidence, 'mitigation_prevent': s.mitigation_prevent,
        'mitigation_recover': s.mitigation_recover, 'pressure': s.pressure,
        'safeguards': [{
            'control_id': r.control_id, 'name': r.name, 'category': r.category, 'role': r.role, 'weight': r.weight,
            'credit': round(r.credit, 4), 'status': r.status, 'confidence': round(r.confidence, 4),
            'scopes': list(r.scopes), 'weak_scopes': list(r.weak_scopes), 'provenance': r.provenance,
            'accepted_risk': r.accepted_risk,
        } for r in s.safeguards],
        'existing': list(s.existing), 'missing': list(s.missing), 'unknown': list(s.unknown),
        'affected_scopes': [{'scope_id': sid, 'name': names.get(sid, sid)} for sid in s.affected_scopes],
        'overrides': list(s.overrides), 'findings': list(s.findings), 'incidents': list(s.incidents),
        'projected_residual': s.projected_residual, 'projected_reduction': s.projected_reduction,
        'explanation': list(s.explanation),
    }


def payload(result, model: ScoringModel = DEFAULT_MODEL) -> dict:
    """{'model_version', 'items': [...]} for one engine result (stored with the ScoreResult)."""
    names = {s.scope_id: (s.name or s.scope_id) for s in (result.inputs.scopes if result.inputs else ())}
    return {'model_version': SCENARIO_MODEL_VERSION, 'direction': 'higher score = higher risk',
            'items': [to_dict(s, names) for s in evaluate(result, model)]}


def heatmap(items) -> dict:
    """5 x 5 likelihood (rows, 5 at the top) x impact (columns) grid of scenario dicts. Insufficient and not
    applicable scenarios are listed apart and never plotted as low risk."""
    grid = {(l, i): [] for l in range(1, 6) for i in range(1, 6)}
    insufficient, na = [], []
    for s in items:
        if not s.get('applicable'):
            na.append(s)
        elif s.get('insufficient'):
            insufficient.append(s)
        else:
            grid[(s['likelihood_level'], s['impact_level'])].append(s)
    rows = [{'level': l, 'label': LEVEL_LABELS[l],
             'cells': [{'likelihood': l, 'impact': i, 'items': grid[(l, i)], 'zone': _zone(l, i)}
                       for i in range(1, 6)]} for l in range(5, 0, -1)]
    return {'rows': rows, 'impact_labels': [LEVEL_LABELS[i] for i in range(1, 6)], 'insufficient': insufficient,
            'not_applicable': na}


def _zone(likelihood, impact):
    """Band of the cell's centre score (for the cell's background)."""
    return band_for(_risk(likelihood, impact))


__all__ = ['SCENARIOS', 'SCENARIO_KEYS', 'SCENARIO_MODEL_VERSION', 'ScenarioDefinition', 'ScenarioResult',
           'SafeguardResult', 'evaluate', 'evaluate_scenario', 'payload', 'to_dict', 'heatmap', 'definition',
           'LEVEL_LABELS']
