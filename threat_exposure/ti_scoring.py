"""119.11 Risk scoring integration of threat intelligence (spec section 15).

Threat intelligence feeds the existing Threat & Exposure engine (Phase 118,
model ``tea-2026.3``; stored ``tea-2026.2`` and ``tea-2026.1`` results keep their method); there is no separate intelligence score and AI never
computes or changes it (spec 15.31). Higher score = higher risk; insufficient
information is never zero risk.

Public API (the engine adapter and the 119.13-119.15 pages):

    engine_matches(org, as_of=None) -> tuple[ThreatIntelMatch]
        The customer's current matches for the engine (inputs.INTEL_SOURCES),
        one per (threat, scope): the strongest status of every inventory item
        and feed of that threat on that scope, so one threat is counted once
        across feeds, inventory items, findings and tickets (the dedup key is
        the threat's, shared with a finding raised from it). Not affected and
        withdrawn matches carry no signal. Nothing while "Threat intelligence"
        is off; while "Risk score contribution" is off every match keeps the
        neutral weight 1.0 (the 118.25 contribution, counted once per threat
        and scope), with it on the threat's signals weigh in.
    signal_weight(*, severity, known_exploited, exploitation, epss, ransomware,
                  cvss_vector, patch_available, patch_age_days) -> (weight, reasons)
        How strongly a threat's signals scale its likelihood bump (1.0 = an
        ordinary high-severity vulnerability). Pure.
    customer_summary(org) -> dict
        Counts behind "Why this score?": matched threats by status, uncertain,
        coverage, exploited, the strongest contributions of the stored result.

How the engine uses a match (scoring.engine._intel_bumps, models tea-2026.2 and tea-2026.3):

* likelihood bump per (threat, scope), strongest status only (audit B4):
  confirmed 0.15, potentially affected 0.10, uncertain (version / patch
  status unknown, requires verification) 0.03 — none in the optimistic
  bound, 0.10 in the pessimistic bound, so missing versions widen the
  uncertainty range instead of reading as safe (audit B5); times the weight;
* a confirmed known exploited vulnerability on an internet-facing service
  keeps raising the ``kev_internet_facing`` override (118.3, unchanged);
* exposure, authentication and business criticality: the scope's exposure and
  impact are already in the engine (external services carry their exposure
  and criticality); the weight adds the attack vector and privileges from the
  CVSS vector (network attack without authentication);
* verified mitigation / remediation: technician statuses carry no bump; a
  documented safeguard is context only (it reduces risk only through the
  control it is, never by changing the match);
* evidence confidence and freshness: uncertain matches lower the result's
  evidence confidence (up to 15 %) and keep it provisional while threat
  intelligence coverage is below 60 %; stale evidence never earns a better
  status (119.10);
* inherent risk, residual risk, completeness, confidence and intelligence
  coverage stay separate measures; customer health reads only the stored
  result (118.27 unchanged).

Context (model tea-2026.3, intel_method 'contextual'; only while "Risk score
contribution" is on, as `context_weighting` on the match):

* existing security incidents: an unresolved incident of the customer (the
  engine's incident inputs: incident records and unlinked open security
  incidents) on the match's scope or customer-wide multiplies the weight by
  1.25 (high / critical or a confirmed compromise) or 1.1 (lower severity);
* data sensitivity: the scope's data classification (the Threat & Exposure
  business profile's when the scope has none) multiplies it by 0.9 .. 1.2;
* affected asset count: each affected item of the threat on the scope beyond
  the first adds 5 % (at most six steps); the threat is still counted once;
* the combined weight is clamped to max_intel_context_weight (2.5); every
  factor is a reason line in "Why this score?".

Duplicate news stories never reach the score: news is not an engine input;
non-CVE threats reach it only through their correlated matches (requires
verification), once per threat.
"""
from __future__ import annotations


from .scoring import constants as C
from .vocab import INTEL_WITHDRAWN
from django.utils import timezone

SEVERITY_WEIGHT = {C.SEVERITY_CRITICAL: 1.0, C.SEVERITY_HIGH: 1.0, C.SEVERITY_MEDIUM: 0.6, C.SEVERITY_LOW: 0.3}
EXPLOITED_FACTOR = 1.5
POC_FACTOR = 1.15
RANSOMWARE_FACTOR = 1.2
EPSS_HIGH, EPSS_HIGH_FACTOR = 0.5, 1.3
EPSS_MEDIUM, EPSS_MEDIUM_FACTOR = 0.1, 1.1
NO_AUTH_NETWORK_FACTOR = 1.15
HIGH_PRIVILEGE_FACTOR = 0.85
OVERDUE_PATCH_DAYS, OVERDUE_PATCH_FACTOR = 30, 1.1
MAX_WEIGHT = 2.0
NO_SIGNAL_STATUSES = (C.INTEL_NOT_AFFECTED, INTEL_WITHDRAWN)
SCORE_SWITCH = 'intel_score_contribution_enabled'


def _vector(vector):
    out = {}
    for part in (vector or '').split('/'):
        if ':' in part:
            k, v = part.split(':', 1)
            out[k.strip().upper()] = v.strip().upper()
    return out


def signal_weight(*, severity='', known_exploited=False, exploitation='', epss=None, ransomware=False,
                  cvss_vector='', patch_available=None, patch_age_days=None):
    """(weight, reasons). Unknown signals never lower the weight below an
    ordinary high-severity threat, except a stated medium / low severity."""
    w = SEVERITY_WEIGHT.get(severity, 1.0)
    reasons = [f'severity {severity or "unknown"} x{w:g}']
    if known_exploited or exploitation in ('active', 'widespread'):
        w *= EXPLOITED_FACTOR
        reasons.append(f'exploited in the wild x{EXPLOITED_FACTOR:g}')
    elif exploitation == 'poc':
        w *= POC_FACTOR
        reasons.append(f'public proof of concept x{POC_FACTOR:g}')
    if ransomware:
        w *= RANSOMWARE_FACTOR
        reasons.append(f'known ransomware use x{RANSOMWARE_FACTOR:g}')
    if epss is not None:
        if epss >= EPSS_HIGH:
            w *= EPSS_HIGH_FACTOR
            reasons.append(f'EPSS {epss:.0%} x{EPSS_HIGH_FACTOR:g}')
        elif epss >= EPSS_MEDIUM:
            w *= EPSS_MEDIUM_FACTOR
            reasons.append(f'EPSS {epss:.0%} x{EPSS_MEDIUM_FACTOR:g}')
        else:
            reasons.append(f'EPSS {epss:.1%} (no change)')
    vec = _vector(cvss_vector)
    if vec.get('AV') == 'N' and vec.get('PR') == 'N':
        w *= NO_AUTH_NETWORK_FACTOR
        reasons.append(f'network attack without authentication x{NO_AUTH_NETWORK_FACTOR:g}')
    elif vec.get('PR') == 'H':
        w *= HIGH_PRIVILEGE_FACTOR
        reasons.append(f'needs high privileges x{HIGH_PRIVILEGE_FACTOR:g}')
    if patch_available and patch_age_days is not None and patch_age_days > OVERDUE_PATCH_DAYS:
        w *= OVERDUE_PATCH_FACTOR
        reasons.append(f'fix available for {patch_age_days} days x{OVERDUE_PATCH_FACTOR:g}')
    w = min(w, MAX_WEIGHT)
    return round(w, 4), tuple(reasons)


def _patch_age(threat, advisory, today):
    d = advisory.patch_available_on or (advisory.published_on if threat is not None and threat.patch_available
                                        else None)
    return (today - d).days if d else None


def engine_matches(org, as_of=None):
    """ThreatIntelMatch tuples (see the module docstring)."""
    from .intel.correlation import enabled
    if not enabled():
        return ()
    from .models import AdvisoryMatch
    from .scoring import ThreatIntelMatch
    rows = (AdvisoryMatch.objects.filter(organization=org, is_current=True, advisory__is_active=True)
            .exclude(status__in=NO_SIGNAL_STATUSES).select_related('advisory', 'threat').order_by('pk'))
    today = (as_of.date() if hasattr(as_of, 'date') else as_of) if as_of else timezone.localdate()
    from . import access
    weighted = access.intel_feature_enabled(SCORE_SWITCH)
    groups = {}
    for m in rows:
        key = (m.threat_id, m.scope_id or '')
        groups.setdefault(key, []).append(m)
    from .ti_impact import status_rank
    out = []
    for key in sorted(groups, key=lambda k: (groups[k][0].pk,)):
        ms = sorted(groups[key], key=lambda x: (status_rank(x.status), x.pk))
        m = ms[0]
        adv, threat = m.advisory, m.threat
        exploited = bool(adv.exploited or (threat and (threat.kev_listed or threat.exploitation_status in
                                                       ('active', 'widespread'))))
        severity = (threat.severity if threat and threat.severity else adv.severity) or C.SEVERITY_HIGH
        epss = threat.epss_probability if threat else None
        ransomware = bool(threat and threat.kev_ransomware == 'known')
        weight, reasons = (signal_weight(
            severity=severity, known_exploited=exploited,
            exploitation=threat.exploitation_status if threat else '', epss=epss, ransomware=ransomware,
            cvss_vector=(threat.cvss_vector if threat and threat.cvss_vector else adv.cvss_vector),
            patch_available=(threat.patch_available if threat and threat.patch_available is not None
                             else bool(adv.fixed_version or adv.patch_available_on)),
            patch_age_days=_patch_age(threat, adv, today)) if weighted else (1.0, ()))
        title = f'{threat.canonical_key if threat and not threat.canonical_key.startswith("TI-") else adv.key}: ' \
                f'{(threat.title if threat and threat.title else adv.title)}'
        out.append(ThreatIntelMatch(
            match_id=f'advisory-match:{m.pk}', advisory_id=adv.key, scope_id=m.scope_id or None, status=m.status,
            known_exploited=exploited, severity=severity, category=m.category, title=title[:255],
            dedup_key=m.engine_key, evidence=m.evidence[:500],
            remediation=(adv.remediation or (f'Update to {adv.fixed_version} or later.' if adv.fixed_version
                                             else ''))[:500],
            weight=weight, epss=epss, ransomware=ransomware, evidence_state=m.evidence_state or '',
            exposure=m.exposure or '', affected_items=len(ms), reasons=reasons, context_weighting=weighted))
    return tuple(out)


def customer_summary(org):
    """Counts and the stored contributions for the customer's "Why this score?" panel (two queries)."""
    from django.db.models import Count

    from .models import AdvisoryMatch, ScoreResult
    by_status = dict(AdvisoryMatch.objects.filter(organization=org, is_current=True).values_list('status')
                     .annotate(n=Count('pk')).values_list('status', 'n'))
    last = ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk').first()
    ti = ((last.breakdown or {}).get('threat_intelligence') if last else None) or {}
    contributions = sorted(ti.get('contributions', []), key=lambda c: -float(c.get('likelihood_bump') or 0))
    uncertain = sum(by_status.get(s, 0) for s in C.INTEL_UNCERTAIN_STATUSES)
    return {
        'by_status': by_status, 'uncertain': uncertain,
        'affected': by_status.get(C.INTEL_CONFIRMED_AFFECTED, 0) + by_status.get(C.INTEL_POTENTIALLY_AFFECTED, 0),
        'coverage': ti.get('coverage'), 'model_version': last.model_version if last else None,
        'contributions': contributions[:10],
    }
