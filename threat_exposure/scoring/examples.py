"""Synthetic worked examples for docs/threat_exposure/SCORING.md. Fictional data only; never production data.

`acme_inputs()` models the "ACME Corporation" overview of spec section 3: an internet-facing application
missing critical updates, incomplete administrative MFA enforcement and missing outbound IP reputation
filtering. The numbers in SCORING.md are produced by `python3 -m threat_exposure.scoring.examples`, and a test
checks the document still matches the engine.
"""

from datetime import datetime

from . import constants as C
from .inputs import AssessmentInputs, ControlResult, CustomerProfile, Finding, Scope

AS_OF = datetime(2026, 12, 1, 12, 0, 0)

V, U, P, M, X = C.VERIFIED_EFFECTIVE, C.ENABLED_UNVERIFIED, C.PARTIALLY_IMPLEMENTED, C.MISSING, C.UNKNOWN


def _c(cid, cat, state, scope=None, name='', **kw):
    kw.setdefault('evidence_age_days', 10)
    kw.setdefault('evidence_confidence', 0.9)
    kw.setdefault('provenance', C.PROVENANCE_TECHNICIAN_VERIFIED)
    return ControlResult(control_id=cid, category=cat, state=state, scope_id=scope, name=name or cid, **kw)


def acme_inputs():
    scopes = (
        Scope('www', 'Public website', 'service', criticality=2, exposure=C.EXPOSURE_INTERNET_FACING,
              public_access_purpose=C.PURPOSE_WORLDWIDE_PUBLIC, data_sensitivity=1),
        Scope('portal', 'Customer portal (IIS)', 'service', criticality=5, exposure=C.EXPOSURE_INTERNET_FACING,
              public_access_purpose=C.PURPOSE_CUSTOMER_FACING, data_sensitivity=5, dependency_count=3),
        Scope('rdgw', 'RD Gateway', 'service', criticality=4, exposure=C.EXPOSURE_INTERNET_FACING,
              public_access_purpose=C.PURPOSE_EMPLOYEE_ONLY),
        Scope('dc01', 'Domain controller', 'asset', criticality=5, exposure=C.EXPOSURE_INTERNAL,
              dependency_count=4),
        Scope('fleet', 'Workstations (48)', 'asset', criticality=2, exposure=C.EXPOSURE_INTERNAL),
        Scope('hq', 'Head office network', 'network', criticality=4, exposure=C.EXPOSURE_INTERNAL),
    )
    integ = dict(evidence_source='integration', evidence_age_days=2, evidence_confidence=1.0,
                 provenance=C.PROVENANCE_INTEGRATION_OBSERVED)
    controls = (
        # External exposure
        _c('waf', C.EXTERNAL_EXPOSURE, V, 'www', 'Web application firewall'),
        _c('geo', C.EXTERNAL_EXPOSURE, M, 'www', 'Geographic restriction', kind='geo_restriction'),
        _c('patching', C.EXTERNAL_EXPOSURE, V, 'www', 'Current security patches'),
        _c('waf', C.EXTERNAL_EXPOSURE, M, 'portal', 'Web application firewall'),
        _c('patching', C.EXTERNAL_EXPOSURE, C.FAILED, 'portal', 'Current security patches', importance=2),
        _c('tls', C.EXTERNAL_EXPOSURE, V, 'portal', 'TLS configuration'),
        _c('inbound_rep', C.EXTERNAL_EXPOSURE, U, 'portal', 'Inbound IP reputation'),
        _c('geo', C.EXTERNAL_EXPOSURE, V, 'rdgw', 'Geographic restriction', kind='geo_restriction'),
        _c('mfa', C.EXTERNAL_EXPOSURE, V, 'rdgw', 'MFA enforcement'),
        # Identity
        _c('m365_mfa', C.IDENTITY, P, None, 'Microsoft 365 MFA', coverage_numerator=48, coverage_denominator=50,
           enforcement=C.ENFORCEMENT_ENFORCED, importance=2, **integ),
        _c('admin_mfa', C.IDENTITY, P, None, 'Administrative MFA', coverage_numerator=4, coverage_denominator=5,
           enforcement=C.ENFORCEMENT_ENFORCED, importance=3, **integ),
        _c('legacy_auth', C.IDENTITY, V, None, 'Legacy authentication blocked', **integ),
        _c('phish_resistant', C.IDENTITY, P, None, 'Phishing-resistant MFA', coverage_numerator=3,
           coverage_denominator=50),
        # Endpoint
        _c('edr', C.ENDPOINT, P, 'fleet', 'EDR coverage', coverage_numerator=46, coverage_denominator=48, **integ),
        _c('os_patch', C.ENDPOINT, U, 'fleet', 'OS security updates', **integ),
        _c('edr', C.ENDPOINT, X, 'dc01', 'EDR coverage',
           protection_states=(C.INSTALLED, C.RUNNING, C.REPORTING), **integ),
        _c('os_patch', C.ENDPOINT, V, 'dc01', 'OS security updates', **integ),
        # Internal network
        _c('outbound_rep', C.INTERNAL_NETWORK, M, 'hq', 'Outbound malicious IP reputation filtering'),
        _c('dns_filter', C.INTERNAL_NETWORK, V, 'hq', 'DNS filtering'),
        _c('segmentation', C.INTERNAL_NETWORK, P, 'hq', 'Network segmentation'),
        # Remote access
        _c('vpn_mfa', C.REMOTE_ACCESS, V, None, 'VPN MFA', coverage_numerator=22, coverage_denominator=22),
        _c('rmm_tools', C.REMOTE_ACCESS, U, None, 'Unauthorized remote tools blocked'),
        # Backup
        _c('backup', C.BACKUP, V, 'dc01', 'Server backups', **integ),
        _c('restore_test', C.BACKUP, V, 'dc01', 'Restore verified', evidence_age_days=40),
        _c('immutable', C.BACKUP, M, None, 'Immutable backups'),
        # Email
        _c('dmarc', C.EMAIL, U, None, 'DMARC enforcement'),
        _c('filtering', C.EMAIL, V, None, 'Advanced email filtering', **integ),
        # Monitoring
        _c('siem', C.MONITORING, M, None, 'Centralized log monitoring'),
        _c('alerting', C.MONITORING, U, None, 'Security alerting'),
        # Cloud / data / third party / human / physical
        _c('cloud_admin_mfa', C.CLOUD_SAAS, V, None, 'Privileged cloud MFA', **integ),
        _c('sharing', C.DATA_PROTECTION, P, None, 'External sharing restrictions'),
        _c('vendor_review', C.THIRD_PARTY, X, None, 'Vendor security review'),
        _c('training', C.HUMAN, P, None, 'Security awareness training', coverage_numerator=35,
           coverage_denominator=50),
        _c('badge', C.PHYSICAL, V, None, 'Badge access to server room'),
    )
    findings = (
        Finding('F-101', C.EXTERNAL_EXPOSURE, C.SEVERITY_CRITICAL, 'portal',
                'Internet-facing application missing critical updates', dedup_key='portal-iis-patches',
                source='rmm'),
        Finding('F-102', C.ENDPOINT, C.SEVERITY_CRITICAL, 'portal',
                'Internet-facing application missing critical updates', dedup_key='portal-iis-patches',
                source='vulnerability scanner'),
        Finding('F-103', C.IDENTITY, C.SEVERITY_HIGH, None, 'Incomplete administrative MFA enforcement'),
        Finding('F-104', C.INTERNAL_NETWORK, C.SEVERITY_HIGH, 'hq',
                'Missing outbound malicious IP reputation filtering'),
    )
    expected = {C.EXTERNAL_EXPOSURE: 10, C.IDENTITY: 5, C.ENDPOINT: 4, C.INTERNAL_NETWORK: 3, C.REMOTE_ACCESS: 2,
                C.BACKUP: 3, C.EMAIL: 2, C.MONITORING: 2, C.CLOUD_SAAS: 1, C.DATA_PROTECTION: 1, C.THIRD_PARTY: 1,
                C.HUMAN: 1, C.PHYSICAL: 1}
    return AssessmentInputs(
        profile=CustomerProfile(industry='professional_services', template='professional_services',
                                business_impact=4, data_sensitivity=4, criticality=4,
                                provenance=C.PROVENANCE_TECHNICIAN_VERIFIED),
        scopes=scopes, controls=controls, findings=findings, expected_controls=expected, as_of=AS_OF)


def acme_report():
    """Plain-text summary used to write the worked example in SCORING.md."""
    from .engine import compute
    r = compute(acme_inputs())
    lines = [
        'Model version         %s' % r.model_version,
        'Residual risk         %s/100 %s' % (r.residual, r.band_label.upper()),
        'Inherent risk         %s/100 %s' % (r.inherent, C.BAND_LABELS[_band(r.inherent)].upper()),
        'Assessment complete   %.0f%%' % r.completeness,
        'Evidence confidence   %.0f%%' % r.confidence,
        'Uncertainty range     %d-%d' % (r.uncertainty_low, r.uncertainty_high),
        'Provisional           %s' % ('yes (%s)' % '; '.join(r.provisional_reasons) if r.provisional else 'no'),
        'Critical overrides    %s' % (', '.join('%s %d' % (o.key, o.floor) for o in r.overrides) or 'none'),
        '',
        'Category                          weight  residual',
    ]
    for c in r.categories:
        lines.append('%-33s %5.1f%%  %s' % (c.label, c.normalized_weight * 100,
                                            '%5.1f %s' % (c.residual, C.BAND_LABELS[c.band])
                                            if c.residual is not None else 'n/a'))
    lines += ['', 'Per service / scope                residual']
    for s in r.scopes:
        lines.append('%-33s %5d  %s' % (s.name, s.residual, C.BAND_LABELS[s.band]))
    lines += ['', 'Top recommended improvements (overall points, full recalculation)']
    for i, rec in enumerate(r.recommendations[:5], 1):
        lines.append('%d. %-60s -%.1f' % (i, rec.title, rec.overall_reduction))
    from .analysis import project
    from .results import ProposedChange
    fix_finding = ProposedChange.make('finding', 'portal-iis-patches', status=C.FINDING_REMEDIATED_VERIFIED)
    fix_patching = ProposedChange.make('control', 'patching', scope_id='portal', state=C.VERIFIED_EFFECTIVE)
    a = project(acme_inputs(), [fix_finding])
    b = project(acme_inputs(), [fix_patching])
    both = project(acme_inputs(), [fix_finding, fix_patching])
    lines += ['', 'What-if (full recalculation)',
              'Remediate portal finding only          %d -> %d' % (a.current.residual, a.projected.residual),
              'Verify portal patching only            %d -> %d' % (b.current.residual, b.projected.residual),
              'Both together                          %d -> %d  (-%.1f, sum of separate reductions -%.1f)'
              % (both.current.residual, both.projected.residual, both.reduction, a.reduction + b.reduction)]
    return '\n'.join(lines)


def _band(score):
    from .engine import band_for
    return band_for(score)


if __name__ == '__main__':  # pragma: no cover
    print(acme_report())
