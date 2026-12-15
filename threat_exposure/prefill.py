"""Pre-fill from records Clientst0r already holds (118.4 / 118.5).

Read locally, never from an outside service. Rules:

* a value from a synchronized source (a website monitor's certificate check)
  has provenance `integration_observed`, its sync time as `observed_at`, and
  `source_connected=False` when the monitor is disabled or has not checked
  within the integration freshness limit, so a stale source never counts as
  healthy;
* a value from a documentation record (a hostname's documented certificate
  expiry, a documented end-of-life date, compliance framework enrolment) has
  provenance `manual` and names the record in `provenance_sources`;
* a pre-fill never overwrites an answer a person gave: only missing rows,
  rows still Unknown with no recorded provenance, and rows an earlier
  pre-fill wrote are (re)written;
* where nothing is known the value stays Unknown. Nothing is guessed.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from django.utils import timezone

from . import audit

CERT_KEY = 'external-exposure-certificate-validity'
SUPPORT_KEY = 'external-exposure-supported-software-and-operating-system'
HOST_PROTECTION_KEY = 'external-exposure-endpoint-protection-on-the-host'
# The rungs a host must reach for its protection to count as healthy (as the 118.8 endpoint pre-fill).
HOST_HEALTHY = ('installed', 'running', 'reporting', 'updated')
INTEGRATION_FRESH_DAYS = 7
PREFILL_TAG = 'prefill'


def _src(obj, label=None):
    return {'type': f'{obj._meta.app_label}.{type(obj).__name__}', 'id': obj.pk, 'label': (label or str(obj))[:120]}


def _writable(row):
    if row is None:
        return True
    if (row.detail or {}).get('source') == PREFILL_TAG:
        return True
    return row.state == 'unknown' and row.provenance == 'unknown'


def certificate_answer(svc, now=None):
    """(state, fields) for the certificate validity control, or None."""
    now = now or timezone.now()
    monitors = [m for m in svc.website_monitors.all() if m.ssl_expires_at]
    if monitors:
        failed = [m for m in monitors if m.ssl_expires_at <= now]
        checked = [m.last_checked_at for m in monitors if m.last_checked_at]
        observed = min(checked) if checked else None
        connected = all(m.is_enabled and m.last_checked_at
                        and now - m.last_checked_at <= timedelta(days=INTEGRATION_FRESH_DAYS) for m in monitors)
        soonest = min(m.ssl_expires_at for m in monitors)
        return ('failed' if failed else 'verified_effective', {
            'provenance': 'integration_observed', 'evidence_source': 'integration', 'observed_at': observed,
            'source_connected': connected, 'sources': [_src(m) for m in monitors],
            'evidence': f'Website monitor certificate expires {soonest:%Y-%m-%d}'
                        + ('' if connected else ' (monitor disabled or not checked recently)')})
    hosts = [h for h in svc.hostnames.all() if h.tls_expires_on]
    if hosts:
        today = timezone.localdate()
        failed = [h for h in hosts if h.tls_expires_on <= today]
        soonest = min(h.tls_expires_on for h in hosts)
        return ('failed' if failed else 'enabled_unverified', {
            'provenance': 'manual', 'evidence_source': 'document', 'observed_at': None, 'source_connected': None,
            'sources': [_src(h, h.fqdn) for h in hosts],
            'evidence': f'Documented certificate expiry {soonest:%Y-%m-%d}'})
    return None


def support_answer(svc, now=None):
    """(state, fields) for the supported software control from documented
    end-of-life dates and the support status, or None."""
    today = timezone.localdate()
    sources = []
    reasons = []
    eol = svc.end_of_life
    if svc.support_status == 'unsupported':
        reasons.append('support status: unsupported')
    if eol and eol <= today:
        reasons.append(f'end of life {eol:%Y-%m-%d}')
    for a in svc.assets.all():
        for field in ('vendor_end_of_support', 'vendor_end_of_life'):
            d = getattr(a, field, None)
            if d and d <= today:
                reasons.append(f'{a.name}: {field.replace("vendor_", "").replace("_", " ")} {d:%Y-%m-%d}')
                sources.append(_src(a))
    sources.insert(0, _src(svc))
    if reasons:
        return 'failed', {'provenance': 'manual', 'evidence_source': 'document', 'observed_at': None,
                          'source_connected': None, 'sources': sources, 'evidence': '; '.join(reasons)}
    if svc.support_status in ('supported', 'extended') and (eol is None or eol > today):
        return 'enabled_unverified', {
            'provenance': 'manual', 'evidence_source': 'document', 'observed_at': None, 'source_connected': None,
            'sources': sources, 'evidence': f'Documented support status: {svc.get_support_status_display()}'
                                            + (f', end of life {eol:%Y-%m-%d}' if eol else '')}
    return None


def _best_ladder(rows):
    """The protection ladder of the host's best security product (most rungs)."""
    from . import vocab
    best = []
    for r in rows:
        if r.product_kind not in ('av', 'edr', 'other'):
            continue
        steps = [k for k in vocab.PROTECTION_STATE_KEYS if k in (r.protection_states or [])]
        if len(steps) > len(best):
            best = steps
    return best


def host_protection_answer(svc, now=None):
    """(state, fields) for "Endpoint protection on the host" from the
    protection ladder (118.8, EndpointProtectionState) of the servers and
    appliances linked to the service, or None when no linked host has
    protection data. Hosts without data are named, never counted as failed;
    a disconnected source never counts as healthy."""
    from . import vocab
    from .models import EndpointProtectionState
    hosts = list(svc.assets.all())
    if not hosts:
        return None
    rows = defaultdict(list)
    for r in EndpointProtectionState.objects.filter(organization_id=svc.organization_id,
                                                    endpoint_key__in=[f'asset:{a.pk}' for a in hosts]):
        rows[r.endpoint_key].append(r)
    with_data = [a for a in hosts if rows.get(f'asset:{a.pk}')]
    if not with_data:
        return None
    ladders = {a.pk: _best_ladder(rows[f'asset:{a.pk}']) for a in with_data}
    healthy = [a for a in with_data if set(HOST_HEALTHY) <= set(ladders[a.pk])]
    all_rows = [r for a in with_data for r in rows[f'asset:{a.pk}']]
    observed = [r.observed_at for r in all_rows if r.observed_at]
    observed_rows = [r for r in all_rows if r.provenance == 'integration_observed' or r.rmm_device_id]
    connected = None if not observed_rows else all(r.source_connected is not False for r in observed_rows)
    if len(healthy) == len(with_data):
        state = 'enabled_unverified'  # an observation is never "verified effective"
    elif healthy or any('installed' in ladders[a.pk] for a in with_data):
        state = 'partially_implemented'
    else:
        state = 'unknown'  # rows without an installed product: not a confirmed absence
    if connected is False and state != 'enabled_unverified':
        state = 'unknown'
    good = [ladders[a.pk] for a in healthy] or [ladders[a.pk] for a in with_data]
    common = [k for k in vocab.PROTECTION_STATE_KEYS if good and all(k in lad for lad in good)]
    labels = dict(vocab.PROTECTION_STATES)
    missing = [a.name for a in hosts if a not in with_data]
    evidence = (f'{len(healthy)} of {len(with_data)} linked host(s) with protection data have endpoint protection '
                'installed, running, reporting and up to date')
    if common:
        evidence += f'; every counted host reached: {", ".join(labels[k] for k in common)}'
    if missing:
        evidence += f'; no protection data for {", ".join(missing[:5])}'
    if connected is False:
        evidence += ' (source disconnected or stale)'
    return state, {
        'provenance': 'integration_observed' if observed_rows else 'manual',
        'evidence_source': 'integration' if observed_rows else 'document',
        'observed_at': min(observed) if observed else None, 'source_connected': connected,
        'sources': [_src(a) for a in with_data][:10], 'evidence': evidence,
        'protection_states': common, 'coverage': (len(healthy), len(with_data))}


def host_protection_rows(svc):
    """The protection ladder per linked host for the service page:
    [(asset, [EndpointProtectionState ...])], hosts without data included."""
    from .models import EndpointProtectionState
    hosts = list(svc.assets.all())
    rows = defaultdict(list)
    if hosts:
        for r in EndpointProtectionState.objects.filter(organization_id=svc.organization_id,
                                                        endpoint_key__in=[f'asset:{a.pk}' for a in hosts]):
            rows[r.endpoint_key].append(r)
    return [(a, rows.get(f'asset:{a.pk}', [])) for a in hosts]


def prefill_service(svc, user=None, request=None):
    """Write the pre-fillable safeguards of one service. Returns the keys written."""
    from .models import ControlAssessment, ControlDefinition
    written = []
    for key, fn in ((CERT_KEY, certificate_answer), (SUPPORT_KEY, support_answer),
                    (HOST_PROTECTION_KEY, host_protection_answer)):
        control = ControlDefinition.objects.filter(key=key, is_active=True).first()
        if control is None:
            continue
        answer = fn(svc)
        if answer is None:
            continue
        state, f = answer
        row = ControlAssessment.objects.filter(organization=svc.organization, control=control,
                                               scope_key=f'service:{svc.pk}').first()
        if not _writable(row):
            continue
        before = None if row is None else {'state': row.state, 'provenance': row.provenance,
                                           'protection_states': list(row.protection_states or [])}
        if row is None:
            row = ControlAssessment(organization=svc.organization, control=control, scope_kind='service',
                                    external_service=svc, created_by=user)
        row.state = state
        row.set_provenance(f['provenance'], f['sources'])
        row.evidence_source = f['evidence_source']
        row.observed_at = f['observed_at']
        row.source_connected = f['source_connected']
        row.evidence_summary = f['evidence'][:1000]
        if 'protection_states' in f:
            row.protection_states = list(f['protection_states'])
        if 'coverage' in f:
            row.coverage_numerator, row.coverage_denominator = f['coverage']
        row.detail = dict(row.detail or {}, source=PREFILL_TAG)
        row.updated_by = user
        row.save()
        after = {'state': row.state, 'provenance': row.provenance,
                 'protection_states': list(row.protection_states or [])}
        if before != after:
            audit.record(user, 'update' if before else 'create', row, f'Pre-filled "{control.title}" from records',
                         event='threat_prefill', request=request, changes=audit.diff(before or {}, after),
                         extra={'sources': f['sources']})
            written.append(key)
    return written


def prefill_profile(profile, user=None, request=None):
    """Regulatory requirements from compliance framework enrolment, when the
    profile has none. Returns the field names written."""
    if profile.regulatory_requirements:
        return []
    from compliance.models import OrganizationCompliance
    rows = list(OrganizationCompliance.objects.filter(organization=profile.organization)
                .select_related('framework'))
    names = sorted({r.framework.name for r in rows if r.framework_id})
    if not names:
        return []
    profile.regulatory_requirements = names
    if profile.provenance == 'unknown':
        profile.set_provenance('manual', [_src(r, r.framework.name) for r in rows])
    profile.updated_by = user
    profile.save()
    audit.record(user, 'update', profile, 'Pre-filled regulatory requirements from compliance frameworks',
                 event='threat_prefill', request=request,
                 changes={'regulatory_requirements': {'from': [], 'to': names}})
    return ['regulatory_requirements']
