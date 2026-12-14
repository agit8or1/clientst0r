"""Built-in adapters (118.24). Each reads records Clientst0r already stores and
returns `coverage.capture.Proposal` values; most wrap a stage B pre-fill
service so the rules (stale or disconnected sources never healthy, unknown
stays unknown, nothing guessed) live in one place."""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from ..coverage.capture import Proposal, scope_kwargs, source_status
from . import Adapter, register

WEBSITE_FRESH = timedelta(days=7)


# --- wrappers of the stage B pre-fills -----------------------------------------------------------------------

def _identity_observe(org, now):
    from ..coverage import prefill_identity
    return prefill_identity.proposals(org, now)[0]


def _identity_sources(org, now):
    from ..coverage import prefill_identity
    return prefill_identity.proposals(org, now)[1]


def _cloud_observe(org, now):
    from ..coverage import prefill_cloud
    # Keeps the stored Secure Score records current (read from the cached sync data).
    prefill_cloud.sync_secure_scores(org, now)
    return prefill_cloud.proposals(org, now)[0]


def _cloud_sources(org, now):
    from ..coverage import prefill_cloud
    return prefill_cloud.sources(org, now)


def _endpoint_observe(org, now):
    from ..coverage import prefill_endpoint
    # Protection states and finding candidates first (the page's refresh does the same).
    refreshed = prefill_endpoint.refresh_states(org, None, now)
    return prefill_endpoint.proposals(org, now, refreshed=refreshed)[0]


def _endpoint_sources(org, now):
    from ..coverage import prefill_endpoint
    return prefill_endpoint.sources(org, now)


def _email_observe(org, now):
    from ..coverage import prefill_email
    return prefill_email.proposals(org, now)[0]


def _email_sources(org, now):
    from ..coverage import prefill_email
    return prefill_email.sources(org, now)


def from_suggestion(org, s):
    """A resilience pre-fill Suggestion (118.12-118.14) as a Proposal, or None
    when its location is not the customer's."""
    scope = scope_kwargs()
    if s.scope_kind == 'location':
        from ..network import customer_locations
        loc = customer_locations(org).filter(pk=s.location_id).first()
        if loc is None:
            return None
        scope = scope_kwargs('location', location=loc)
    integration = s.provenance == 'integration_observed'
    values = {'state': s.state, 'coverage_numerator': s.coverage_numerator,
              'coverage_denominator': s.coverage_denominator, 'evidence_source': s.evidence_source,
              'evidence_summary': s.summary[:1000], 'evidence_confidence': 0.7 if integration else 0.6,
              'freshness_limit_days': s.freshness_limit_days,
              'source_connected': s.source_connected if integration else None}
    if s.observed_at is not None:
        values['observed_at'] = s.observed_at
    return Proposal(s.control_key, values, list(s.sources or []), s.summary[:500], scope=scope,
                    provenance=s.provenance, observation_source='integration' if integration else 'clientst0r_record',
                    last_sync_at=s.observed_at if integration else None)


def _backup_observe(org, now):
    from ..resilience.backup import suggestions
    return [p for p in (from_suggestion(org, s) for s in suggestions(org, now=now)) if p is not None]


def _monitoring_lines(org, now, buckets=None):
    from ..resilience.monitoring import monitoring_sources
    out = []
    for bucket, items in monitoring_sources(org, now).items():
        if buckets and bucket not in buckets:
            continue
        for name, connected, at, _src in items:
            out.append(source_status(f'{name} ({bucket.upper() if bucket in ("edr", "rmm", "siem") else bucket})',
                                     at, connected=connected, now=now,
                                     note='' if connected else 'not reporting or the last sync failed'))
    return out


def _backup_sources(org, now):
    return _monitoring_lines(org, now, ('backup',))


def _monitoring_observe(org, now):
    from ..resilience.monitoring import suggestions
    return [p for p in (from_suggestion(org, s) for s in suggestions(org, now=now)) if p is not None]


def _monitoring_sources(org, now):
    return _monitoring_lines(org, now)


def _network_observe(org, now):
    from .. import network
    out = []
    proposals, _details = network.prefill_proposals(org)
    for p in proposals:
        control = network.control_by_title(network.CATEGORY, p.control_title)
        if control is None:
            continue
        integration = p.provenance == 'integration_observed'
        num, den = p.coverage if p.coverage else (None, None)
        values = {'state': p.state, 'coverage_numerator': num, 'coverage_denominator': den,
                  'evidence_source': p.evidence_source, 'evidence_summary': f'{p.source_label}: {p.note}'[:1000],
                  'source_connected': p.source_connected if integration else None,
                  'evidence_confidence': 0.7 if integration else 0.6}
        if p.observed_at is not None:
            values['observed_at'] = p.observed_at
        fields = p.scope.fields()
        out.append(Proposal(control.key, values, list(p.sources or []), f'{p.source_label}: {p.note}'[:500],
                            scope=scope_kwargs(fields['scope_kind'], location=fields['location'],
                                               zone=fields['zone']),
                            provenance=p.provenance,
                            observation_source='integration' if integration else 'clientst0r_record',
                            last_sync_at=p.observed_at if integration else None))
    return out


def _network_sources(org, now):
    from integrations.models import UnifiConnection
    out = []
    for c in UnifiConnection.objects.filter(organization=org).only('id', 'name', 'last_sync_at')[:10]:
        out.append(source_status(f'UniFi "{c.name}"', c.last_sync_at, now=now))
    out += _monitoring_lines(org, now, ('firewall',))
    return out


def _remote_observe(org, now):
    """Remote access detections from the RMM software inventory and the
    customer-wide remote access controls derived from them. Both stage B
    paths write their own rows and observations (never over a person's
    answer), so nothing is returned for the generic writer."""
    from .. import remote_access
    connected, _last = remote_access.rmm_source(org)
    if connected is None:
        return []
    remote_access.detect(org, None)
    remote_access.derive_controls(org, None)
    return []


def _remote_sources(org, now):
    from .. import remote_access
    connected, last = remote_access.rmm_source(org)
    if connected is None:
        return []
    return [source_status('RMM software inventory', last, connected=bool(connected), now=now,
                          stale_after=timedelta(days=7),
                          note='' if connected else 'no RMM connection has synced recently')]


# --- adapters of their own ----------------------------------------------------------------------------------

def _website_observe(org, now):
    """Certificate validity of each external service from its website
    monitors' stored checks (prefill.certificate_answer). Documented
    certificate dates are documentation, left to the exposure page."""
    from .. import prefill
    from ..models import ExternalService
    out = []
    services = (ExternalService.objects.filter(organization=org, is_archived=False)
                .prefetch_related('website_monitors', 'hostnames').order_by('pk'))
    for svc in services:
        answer = prefill.certificate_answer(svc, now)
        if answer is None:
            continue
        state, f = answer
        if f['provenance'] != 'integration_observed':
            continue
        values = {'state': state, 'evidence_source': 'integration', 'source_connected': f['source_connected'],
                  'evidence_summary': f['evidence'][:1000], 'evidence_confidence': 0.7}
        if f['observed_at'] is not None:
            values['observed_at'] = f['observed_at']
        out.append(Proposal(prefill.CERT_KEY, values, f['sources'], f['evidence'][:500],
                            scope=scope_kwargs('service', external_service=svc), last_sync_at=f['observed_at']))
    return out


def _website_sources(org, now):
    from ..models import ExternalService
    out, seen = [], set()
    for svc in (ExternalService.objects.filter(organization=org, is_archived=False)
                .prefetch_related('website_monitors')):
        for m in svc.website_monitors.all():
            if m.pk in seen:
                continue
            seen.add(m.pk)
            out.append(source_status(f'Website monitor "{m}"', m.last_checked_at, connected=bool(m.is_enabled),
                                     stale_after=WEBSITE_FRESH, now=now,
                                     note='' if m.is_enabled else 'monitor disabled'))
    return out


# Customer 360 security profile area -> engine state. A verification that is
# current wins over the documented configuration; unknown and not applicable
# are never turned into an answer (not applicable needs a justification).
VERIFICATION_STATES = {'compliant': 'verified_effective', 'partially_compliant': 'partially_implemented',
                       'non_compliant': 'failed'}
CONFIGURED_STATES = {'configured': 'enabled_unverified', 'partial': 'partially_implemented',
                     'not_configured': 'missing'}


def c360_state(sc, now):
    """(state, observed_at, evidence) for one SecurityControl, or None."""
    if sc.verification_result in VERIFICATION_STATES and sc.verified_at and not sc.verification_expired(now):
        return (VERIFICATION_STATES[sc.verification_result], sc.verified_at,
                f'Customer 360 security profile: {sc.get_verification_result_display()}'
                + (f' ({sc.verification_evidence[:200]})' if sc.verification_evidence else ''))
    if sc.configured_state in CONFIGURED_STATES:
        return (CONFIGURED_STATES[sc.configured_state], sc.configured_at or sc.updated_at,
                f'Customer 360 security profile: {sc.get_configured_state_display()}'
                + (f' ({sc.configured_detail[:200]})' if sc.configured_detail else ''))
    return None


def _c360_observe(org, now):
    from customer360.models import SecurityControl

    from ..models import ControlDefinition
    controls = {}
    for c in ControlDefinition.objects.filter(is_active=True).exclude(customer360_area='').order_by('sort_order'):
        controls.setdefault(c.customer360_area, []).append(c)
    if not controls:
        return []
    out = []
    for sc in SecurityControl.objects.filter(organization=org, area__in=list(controls)).order_by('area'):
        answer = c360_state(sc, now)
        if answer is None:
            continue
        state, observed, evidence = answer
        src = [{'type': 'customer360.SecurityControl', 'id': sc.pk, 'label': sc.area_label[:120]}]
        for control in controls[sc.area]:
            values = {'state': state, 'evidence_source': 'document', 'evidence_summary': evidence[:1000],
                      'evidence_confidence': 0.6, 'freshness_limit_days': int(sc.verification_valid_days or 365)}
            if observed is not None:
                values['observed_at'] = observed
            out.append(Proposal(control.key, values, src, evidence[:500], provenance='manual',
                                observation_source='clientst0r_record'))
    return out


def _c360_sources(org, now):
    from customer360.models import SecurityControl
    rows = list(SecurityControl.objects.filter(organization=org).only('id', 'updated_at')[:200])
    if not rows:
        return []
    last = max(r.updated_at for r in rows if r.updated_at) if any(r.updated_at for r in rows) else None
    return [{'name': f'Customer 360 security profile ({len(rows)} areas)', 'at': last, 'connected': True,
             'stale': False, 'note': 'documentation record, not an integration'}]


# --- registration (run order) --------------------------------------------------------------------------------

register(Adapter('identity_local', 'Microsoft 365 / Entra identity',
                 'Conditional access policies and MFA coverage from the stored Microsoft 365 sync.',
                 _identity_observe, _identity_sources, categories=('identity', 'cloud_saas'),
                 integrations=('Microsoft 365', 'Microsoft Entra')))
register(Adapter('cloud_local', 'Microsoft 365 cloud and Secure Score',
                 'Tenant settings and Microsoft Secure Score from the stored Microsoft 365 sync.',
                 _cloud_observe, _cloud_sources, categories=('cloud_saas', 'data_protection'),
                 integrations=('Microsoft 365',)))
register(Adapter('endpoint_local', 'RMM, device management and endpoint detections',
                 'RMM devices (check-in, patch facts, Datto RMM antivirus), device management (compliance, '
                 'encryption), Entra device compliance and open security alerts.',
                 _endpoint_observe, _endpoint_sources, categories=('endpoint',),
                 integrations=('Rem0te', 'NinjaOne', 'Other RMM platforms', 'Microsoft Intune', 'Microsoft Entra',
                               'Microsoft Defender', 'SentinelOne', 'Other EDR platforms')))
register(Adapter('email_local', 'Domains and DNS',
                 'SPF, DKIM, DMARC, MTA-STS and DNSSEC from the stored Customer 360 domain checks.',
                 _email_observe, _email_sources, categories=('email',),
                 integrations=('Microsoft 365', 'Email security providers')))
register(Adapter('website_monitor', 'Website and certificate monitors',
                 'Certificate validity of each external service from its website monitors\' stored checks.',
                 _website_observe, _website_sources, categories=('external_exposure',),
                 integrations=('Website and certificate monitors',)))
register(Adapter('prefill.backup', 'Backup monitoring',
                 'Backup jobs, connections and restore tests from backup monitoring, Customer 360 backup and DR '
                 'plans and network configuration backups.',
                 _backup_observe, _backup_sources, categories=('backup',), integrations=('Backup platforms',)))
register(Adapter('prefill.monitoring', 'Security monitoring sources',
                 'Security vendor connections (EDR and firewall), SIEM webhook endpoints, RMM and backup monitoring '
                 'connections, alert rules and incident SLA policies.',
                 _monitoring_observe, _monitoring_sources, categories=('monitoring',),
                 integrations=('Microsoft Defender', 'SentinelOne', 'Other EDR platforms', 'SIEM and SOC platforms',
                               'Firewall management platforms', 'Other RMM platforms')))
register(Adapter('network_local', 'Firewalls and network configuration',
                 'Firewall assets, network configuration backups, VLANs and UniFi controller data.',
                 _network_observe, _network_sources, categories=('internal_network',),
                 integrations=('Firewall management platforms',)))
register(Adapter('remote_access', 'Remote access tools (RMM software inventory)',
                 'Remote access tools found in the RMM software inventory and the controls derived from them.',
                 _remote_observe, _remote_sources, categories=('remote_access',),
                 integrations=('Rem0te', 'NinjaOne', 'Other RMM platforms')))
register(Adapter('customer360_security', 'Customer 360 security profile',
                 'Documented and verified state of each Customer 360 security profile area '
                 '(a Clientst0r record, not an integration).',
                 _c360_observe, _c360_sources, integrations=('Customer 360 security profile', 'DNS filtering platforms')))
