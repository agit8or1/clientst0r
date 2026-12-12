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

from datetime import timedelta

from django.utils import timezone

from . import audit

CERT_KEY = 'external-exposure-certificate-validity'
SUPPORT_KEY = 'external-exposure-supported-software-and-operating-system'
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


def prefill_service(svc, user=None, request=None):
    """Write the pre-fillable safeguards of one service. Returns the keys written."""
    from .models import ControlAssessment, ControlDefinition
    written = []
    for key, fn in ((CERT_KEY, certificate_answer), (SUPPORT_KEY, support_answer)):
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
        before = None if row is None else {'state': row.state, 'provenance': row.provenance}
        if row is None:
            row = ControlAssessment(organization=svc.organization, control=control, scope_kind='service',
                                    external_service=svc, created_by=user)
        row.state = state
        row.set_provenance(f['provenance'], f['sources'])
        row.evidence_source = f['evidence_source']
        row.observed_at = f['observed_at']
        row.source_connected = f['source_connected']
        row.evidence_summary = f['evidence'][:1000]
        row.detail = dict(row.detail or {}, source=PREFILL_TAG)
        row.updated_by = user
        row.save()
        after = {'state': row.state, 'provenance': row.provenance}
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
