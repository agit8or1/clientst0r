"""Deterministic threat and exposure scoring engine (spec section 15). See docs/threat_exposure/SCORING.md.

Pure functions only: no database, no clock, no randomness. Same inputs and model give the same result.
Higher score = higher risk.
"""

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from typing import Dict, List, Optional, Tuple

from . import constants as C
from .config import DEFAULT_MODEL, LADDER_CHAIN, ScoringModel
from .inputs import AssessmentInputs, ControlResult
from .results import (
    AssessmentResult, CategoryScore, CellScore, ChangeDirection, ControlExplanation, FindingExplanation,
    IntelContribution, OverrideTrigger, Recommendation, ScopeScore,
)

CUSTOMER_WIDE = 'Customer-wide'
_CAT_INDEX = {c: i for i, c in enumerate(C.CATEGORIES)}

# Credit modes for the uncertainty range.
_MODE_NORMAL = 'normal'
_MODE_OPTIMISTIC = 'optimistic'    # every unknown / stale value turns out effective
_MODE_PESSIMISTIC = 'pessimistic'  # every unknown / stale value turns out missing


def round_score(value):
    """Half-up rounding to an integer score in 0..100 (Python's round() is banker's rounding)."""
    if value is None:
        return None
    v = max(0.0, min(100.0, float(value)))
    return int(v + 0.5 + 1e-9)


def band_for(score, model: ScoringModel = DEFAULT_MODEL):
    """Risk band for a 0..100 score: Minimal 0-19, Low 20-34, Moderate 35-49, Elevated 50-69, High 70-84,
    Critical 85-100. None gives Insufficient data."""
    if score is None:
        return C.BAND_INSUFFICIENT
    s = round_score(score)
    for low, band in model.band_thresholds:
        if s >= low:
            return band
    return model.band_thresholds[-1][1]


def direction(old, new, tolerance=0.0) -> ChangeDirection:
    """Change direction of a risk score. Lower is better: a decrease is an improvement."""
    if old is None or new is None:
        return ChangeDirection(old, new, None, 'unknown', None)
    delta = float(new) - float(old)
    if abs(delta) <= tolerance:
        d = C.DIRECTION_UNCHANGED
    elif delta < 0:
        d = C.DIRECTION_IMPROVEMENT
    else:
        d = C.DIRECTION_DETERIORATION
    return ChangeDirection(old, new, delta, d, abs(delta))


def _clamp(v, lo=0.0, hi=1.0):
    return max(lo, min(hi, v))


def _level(v):
    return _clamp((v or 3), 1, 5) / 5.0


def _sort_key(control: ControlResult):
    return (_CAT_INDEX.get(control.category, 99), control.scope_id or '', control.control_id)


# --- Control evaluation ------------------------------------------------------------------------------------------

@dataclass
class _ControlEval:
    control: ControlResult
    applicable: bool
    effective_state: str
    credit: float
    known: bool            # counts toward completeness (not unknown / stale / unjustified N/A)
    uncertain: bool
    confidence: float
    status: str
    notes: Tuple[str, ...]
    na_justified: bool = False
    optimistic_credit: float = 1.0


def _ladder_credit(model, flags):
    flags = set(flags)
    credit = 0.0
    for rung in (C.PURCHASED, C.LICENSED):
        if rung in flags:
            credit = max(credit, model.ladder_credits.get(rung, 0.0))
    for rung in LADDER_CHAIN:
        if rung not in flags:
            break
        credit = max(credit, model.ladder_credits.get(rung, 0.0))
    return credit


def _evidence_age(control, as_of):
    if control.evidence_age_days is not None:
        return float(control.evidence_age_days)
    if control.observed_at is not None and as_of is not None:
        return max(0.0, (as_of - control.observed_at).total_seconds() / 86400.0)
    return None


def _positive_credit(model, control, state):
    """Credit of a (non-unknown, non-stale) state including coverage, enforcement and ladder."""
    notes = []
    cov = None
    if control.coverage_denominator:
        cov = _clamp((control.coverage_numerator or 0) / float(control.coverage_denominator))
    if state == C.COMPENSATING_CONTROL:
        credit = model.compensating_credit
    elif state == C.PARTIALLY_IMPLEMENTED and cov is not None:
        credit = model.partial_coverage_base
    else:
        credit = model.state_credits.get(state, 0.0)
    if cov is not None and state not in C.CONFIRMED_FAILING_STATES:
        credit *= cov
        notes.append('coverage %d/%d' % (control.coverage_numerator or 0, control.coverage_denominator))
    if control.enforcement == C.ENFORCEMENT_ENROLLED_ONLY:
        credit *= model.enrolled_only_factor
        notes.append('enrolled but not enforced')
    elif control.enforcement == C.ENFORCEMENT_AVAILABLE_ONLY:
        credit *= model.available_only_factor
        notes.append('available but not enrolled or enforced')
    if control.protection_states:
        ladder = _ladder_credit(model, control.protection_states)
        if ladder < credit:
            notes.append('protection state reached only %.0f%% credit' % (ladder * 100))
        credit = min(credit, ladder)
    return credit, notes


def _evaluate_control(model, control, scope, na_categories, as_of, mode):
    notes = []
    if control.category in na_categories:
        return _ControlEval(control, False, C.NOT_APPLICABLE, 0.0, True, False, 0.0, 'not_applicable',
                            ('category not applicable',), na_justified=True)
    state = control.state
    if state not in C.CONTROL_STATES:
        notes.append('unrecognised state %r treated as unknown' % state)
        state = C.UNKNOWN
    if state == C.NOT_APPLICABLE:
        if control.justification.strip():
            return _ControlEval(control, False, C.NOT_APPLICABLE, 0.0, True, False, 0.0, 'not_applicable',
                                ('not applicable: %s' % control.justification.strip(),), na_justified=True)
        notes.append('marked not applicable without justification: treated as unknown')
        state = C.UNKNOWN
    purpose = scope.public_access_purpose if scope else None
    if purpose and control.control_kind in model.context_not_applicable.get(purpose, ()):
        return _ControlEval(control, False, C.NOT_APPLICABLE, 0.0, True, False, 0.0, 'not_applicable',
                            ('not applicable for the intended %s access' % purpose.replace('_', ' '),),
                            na_justified=True)
    if state == C.ACCEPTED_RISK:
        state = control.underlying_state if control.underlying_state in C.CONTROL_STATES else C.MISSING
        if state in (C.ACCEPTED_RISK, C.NOT_APPLICABLE):
            state = C.MISSING
        notes.append('risk accepted; technical state %s kept' % state)
    elif control.accepted_risk:
        notes.append('risk accepted; technical contribution kept')

    # Freshness: a positive observation past its freshness limit, or from a disconnected integration, is stale.
    limit = control.freshness_limit_days or model.freshness_days.get(control.evidence_source,
                                                                     model.default_freshness_days)
    age = _evidence_age(control, as_of)
    expired = (age is not None and age > limit)
    disconnected = control.source_connected is False
    positive_states = (C.VERIFIED_EFFECTIVE, C.ENABLED_UNVERIFIED, C.PARTIALLY_IMPLEMENTED, C.MONITORING_ONLY,
                       C.COMPENSATING_CONTROL)
    pre_stale_state = state
    if state in positive_states and (expired or disconnected):
        notes.append('integration disconnected: last observation not counted as current' if disconnected
                     else 'evidence %.0f days old exceeds the %d-day freshness limit' % (age, limit))
        state = C.STALE

    provenance = control.provenance if control.provenance in C.PROVENANCES else C.PROVENANCE_MANUAL
    unconfirmed = provenance in C.UNCONFIRMED_PROVENANCES
    cap = model.state_credits.get(model.unconfirmed_credit_cap_state, 0.6)

    uncertain = False
    known = True
    if state == C.UNKNOWN and control.protection_states:
        credit, more = _positive_credit(model, control, C.VERIFIED_EFFECTIVE)
        notes.extend(more)
        notes.append('state inferred from protection-state ladder')
        optimistic = credit
    elif state == C.UNKNOWN:
        credit = model.unknown_credit()
        uncertain, known = True, False
        optimistic = 1.0
    elif state == C.STALE:
        stale_credit = model.state_credits.get(C.STALE, 0.2)
        optimistic, more = _positive_credit(model, control, pre_stale_state if pre_stale_state != C.STALE
                                            else C.ENABLED_UNVERIFIED)
        credit = min(stale_credit, optimistic)
        uncertain, known = True, False
    else:
        credit, more = _positive_credit(model, control, state)
        notes.extend(more)
        optimistic = credit

    if unconfirmed:
        if credit > cap:
            notes.append('%s value capped at %s credit until confirmed'
                         % (provenance.replace('_', ' '), C.CONTROL_STATE_LABELS[model.unconfirmed_credit_cap_state]))
        credit = min(credit, cap)
        optimistic = min(optimistic, cap)
    if control.compensating and state != C.COMPENSATING_CONTROL:
        if credit < model.compensating_credit:
            notes.append('compensating control credited')
        credit = max(credit, model.compensating_credit)
        optimistic = max(optimistic, credit)

    if uncertain and mode == _MODE_OPTIMISTIC:
        credit = optimistic
    elif uncertain and mode == _MODE_PESSIMISTIC:
        credit = 0.0
    credit = _clamp(credit)

    # Evidence confidence: source quality x freshness x provenance. Unknown and stale evidence give none.
    if state in (C.UNKNOWN, C.STALE) and not (state == C.UNKNOWN and control.protection_states):
        confidence = 0.0
    else:
        if age is None:
            fresh = 0.5
        else:
            fresh = _clamp(1.0 - 0.5 * age / float(limit or 1))
        confidence = _clamp(control.evidence_confidence) * fresh * model.provenance_confidence.get(provenance, 0.5)

    if state == C.UNKNOWN and not control.protection_states:
        status = 'unknown'
    elif state == C.STALE:
        status = 'stale'
    elif state in C.CONFIRMED_FAILING_STATES and credit < model.compensating_credit:
        status = 'missing'
    elif control.compensating or state == C.COMPENSATING_CONTROL:
        status = 'compensating'
    elif credit >= 0.9:
        status = 'effective'
    else:
        status = 'partial'
    return _ControlEval(control, True, state, credit, known, uncertain, confidence, status, tuple(notes),
                        optimistic_credit=optimistic)


# --- Core calculation --------------------------------------------------------------------------------------------

@dataclass
class _Core:
    inherent: float
    residual: float
    floor: int
    categories: List[CategoryScore]
    scopes: List[ScopeScore]
    overrides: List[OverrideTrigger]
    findings: List[FindingExplanation]
    evals: List[_ControlEval]
    completeness: float
    confidence: float
    applicable_controls: int
    unknown_count: int
    unjustified_na: List[str]
    warnings: List[str]
    category_residual: Dict[str, float]
    cell_members: Dict[int, List[Tuple[str, int]]]
    cell_tw: Dict[Tuple[str, int], float]
    unfloored: float
    scored: List[CategoryScore]
    na: Dict[str, str]
    intel: tuple = ()          # 119.11: IntelContribution per (threat key, scope) that moved the likelihood


def _importance(e):
    return max(e.control.importance, 0.0)


def _cell_residual(model, inherent, gap, keep):
    """residual = inherent x (floor + (1 - floor) x effective gap); effective gap = 1 - (1 - gap) x keep."""
    gap_eff = 1.0 - (1.0 - gap) * keep
    return inherent * (model.residual_floor + (1.0 - model.residual_floor) * gap_eff)


def _category_value(model, values_weights):
    return _aggregate(values_weights, model.scope_concentration)


def _overall_value(model, scored, values):
    """(1 - kappa) x normalized-weight mean of categories + kappa x worst category."""
    k = model.category_concentration
    mean = sum(values[c.category] * c.normalized_weight for c in scored)
    return (1 - k) * mean + k * max(values[c.category] for c in scored)


def _scope_info(model, inputs, scope_id, scopes):
    """(name, kind, exposure_key, purpose, impact) of a scope; None = customer-wide."""
    p = inputs.profile
    if scope_id is None:
        exposure = p.default_exposure or model.default_customer_exposure
        impact = 0.5 * _level(p.criticality) + 0.25 * _level(p.data_sensitivity) + 0.25 * _level(p.business_impact)
        return CUSTOMER_WIDE, 'customer', exposure, None, _clamp(impact)
    s = scopes.get(scope_id)
    if s is None:
        return scope_id, 'unknown', C.EXPOSURE_INTERNAL, None, _clamp(
            0.5 * _level(3) + 0.25 * _level(p.data_sensitivity) + 0.25 * _level(p.business_impact))
    ds = s.data_sensitivity if s.data_sensitivity is not None else p.data_sensitivity
    impact = 0.5 * _level(s.criticality) + 0.25 * _level(ds) + 0.25 * _level(p.business_impact)
    steps = min(max(s.dependency_count, 0), model.dependency_impact_max_steps)
    impact *= 1.0 + model.dependency_impact_step * steps
    return s.name or s.scope_id, s.kind, s.exposure, s.public_access_purpose, _clamp(impact)


def _aggregate(values_weights, alpha):
    """Concentration-aware aggregate: alpha x worst + (1 - alpha) x weighted mean."""
    if not values_weights:
        return None
    worst = max(v for v, _ in values_weights)
    total_w = sum(w for _, w in values_weights)
    mean = (sum(v * w for v, w in values_weights) / total_w) if total_w > 0 else worst
    return alpha * worst + (1.0 - alpha) * mean


_INTEL_RANK = {C.INTEL_CONFIRMED_AFFECTED: 0, C.INTEL_POTENTIALLY_AFFECTED: 1}


def _intel_bumps(model, inputs, mode):
    """Likelihood bump per scope from threat intelligence matches, and the
    contributions behind it (119.11).

    legacy (tea-2026.1): a bump per potentially / confirmed match.
    weighted: one bump per (threat key, scope) with the strongest status
    (audit B4: several inventory items or feeds of one threat never stack),
    times the match weight (its signals; clamped to max_intel_weight).
    contextual (tea-2026.3): as weighted; a match with context_weighting
    also weighs unresolved incidents, scope data sensitivity and the
    affected item count (clamped to max_intel_context_weight). An
    uncertain status (version / patch status unknown, requires verification)
    adds a small bump, none in the optimistic bound and the potentially
    affected bump in the pessimistic bound (audit B5: unknown is never zero)."""
    bump: Dict[Optional[str], float] = {}
    contrib = []
    if model.intel_method == 'legacy':
        for m in inputs.intel:
            if m.status == C.INTEL_POTENTIALLY_AFFECTED:
                bump[m.scope_id] = bump.get(m.scope_id, 0.0) + model.potential_intel_likelihood_bump
            elif m.status == C.INTEL_CONFIRMED_AFFECTED:
                bump[m.scope_id] = bump.get(m.scope_id, 0.0) + model.confirmed_intel_likelihood_bump
        return bump, contrib
    best = {}
    for m in inputs.intel:
        if m.status in _INTEL_RANK:
            rank = _INTEL_RANK[m.status]
        elif m.status in C.INTEL_UNCERTAIN_STATUSES:
            rank = 2
        else:
            continue
        k = (m.key, m.scope_id)
        cur = best.get(k)
        if cur is None or (rank, -m.weight, m.match_id) < (cur[0], -cur[1].weight, cur[1].match_id):
            best[k] = (rank, m)
    context = _intel_context(model, inputs) if model.intel_method == 'contextual' else None
    for (key, scope_id) in sorted(best, key=lambda k: (k[0], k[1] or '')):
        rank, m = best[(key, scope_id)]
        weight = max(0.0, min(float(m.weight), model.max_intel_weight))
        reasons = tuple(m.reasons)
        if context is not None and m.context_weighting:
            factor, extra = _intel_context_factor(model, context, m)
            weight = max(0.0, min(weight * factor, model.max_intel_context_weight))
            reasons += extra
        if rank == 0:
            base = model.confirmed_intel_likelihood_bump
        elif rank == 1:
            base = model.potential_intel_likelihood_bump
        elif mode == _MODE_OPTIMISTIC:
            base = 0.0
        elif mode == _MODE_PESSIMISTIC:
            base = model.potential_intel_likelihood_bump
        else:
            base = model.uncertain_intel_likelihood_bump
        value = base * weight
        if value <= 0:
            continue
        bump[scope_id] = bump.get(scope_id, 0.0) + value
        contrib.append(IntelContribution(key, m.match_id, m.title or m.advisory_id, scope_id, m.status, m.category,
                                         round(weight, 3), round(value, 4), m.known_exploited, m.epss,
                                         m.ransomware, m.evidence_state, reasons))
    return bump, contrib


def _intel_context(model, inputs):
    """(strongest unresolved incident per scope, scopes, profile sensitivity) for the contextual method."""
    incidents = {}
    for inc in inputs.incidents:
        if inc.status not in C.INCIDENT_UNRESOLVED_STATUSES:
            continue
        major = C.SEVERITY_RANK.get(inc.severity, 9) <= 1 or inc.confirmed_compromise
        incidents[inc.scope_id] = incidents.get(inc.scope_id, False) or major
    return {'incidents': incidents, 'scopes': {s.scope_id: s for s in inputs.scopes},
            'sensitivity': inputs.profile.data_sensitivity}


def _intel_context_factor(model, context, m):
    """(factor, reasons) of one context-weighted match (119.11, tea-2026.3): unresolved security incidents
    on its scope or customer-wide, the data sensitivity of its scope and the number of affected items."""
    factor, reasons = 1.0, []
    inc = context['incidents']
    if m.scope_id in inc or None in inc:
        major = inc.get(m.scope_id, False) or inc.get(None, False)
        f = model.intel_incident_factor if major else model.intel_incident_minor_factor
        factor *= f
        where = 'on this system' if m.scope_id is not None and m.scope_id in inc else 'at the customer'
        reasons.append('unresolved %s security incident %s x%g' % ('high-severity' if major else 'lower-severity',
                                                                    where, f))
    scope = context['scopes'].get(m.scope_id) if m.scope_id is not None else None
    level = scope.data_sensitivity if scope is not None and scope.data_sensitivity is not None \
        else context['sensitivity']
    f = float(model.intel_sensitivity_factors.get(str(int(level or 3)), 1.0))
    if f != 1.0:
        factor *= f
        reasons.append('data sensitivity %d of 5 x%g' % (int(level or 3), f))
    steps = min(max(int(m.affected_items or 1) - 1, 0), model.intel_affected_item_max_steps)
    if steps and model.intel_affected_item_step:
        f = 1.0 + model.intel_affected_item_step * steps
        factor *= f
        reasons.append('%d affected items x%g' % (int(m.affected_items), round(f, 4)))
    return factor, tuple(reasons)


def _intel_coverage(model, inputs):
    """(coverage percent or None, uncertain count) over distinct (threat key, scope)."""
    statuses = {}
    for m in inputs.intel:
        if m.status == C.INTEL_NOT_AFFECTED:
            continue
        k = (m.key, m.scope_id)
        uncertain = m.status in C.INTEL_UNCERTAIN_STATUSES
        statuses[k] = statuses.get(k, True) and uncertain
    if not statuses:
        return None, 0
    n_uncertain = sum(1 for v in statuses.values() if v)
    return 100.0 * (len(statuses) - n_uncertain) / len(statuses), n_uncertain


def _counted_findings(inputs):
    """Deduplicate findings and confirmed threat-intel matches by key; return representatives and duplicates."""
    candidates = []
    for f in inputs.findings:
        if f.status in C.FINDING_COUNTING_STATUSES:
            candidates.append(('finding', f.key, f.finding_id, f.category, f.scope_id, f.severity, f.status,
                               f.accepted_risk, f.known_exploited, f.override_key, f.title, f.evidence,
                               f.remediation))
    for m in inputs.intel:
        if m.status == C.INTEL_CONFIRMED_AFFECTED:
            candidates.append(('intel', m.key, m.match_id, m.category, m.scope_id, m.severity, m.status, False,
                               m.known_exploited, None, m.title or m.advisory_id, m.evidence, m.remediation))
    groups = {}
    for c in candidates:
        groups.setdefault(c[1], []).append(c)
    reps = []
    for key in sorted(groups):
        items = sorted(groups[key], key=lambda c: (C.SEVERITY_RANK.get(c[5], 9), _CAT_INDEX.get(c[3], 99),
                                                   c[0], c[2]))
        rep = items[0]
        reps.append({
            'source': rep[0], 'key': key, 'id': rep[2], 'category': rep[3], 'scope_id': rep[4],
            'severity': rep[5], 'status': rep[6],
            'accepted': any(i[7] for i in items), 'kev': any(i[8] for i in items),
            'override_key': next((i[9] for i in items if i[9]), None), 'title': rep[10], 'evidence': rep[11],
            'remediation': rep[12], 'merged': tuple(sorted(i[2] for i in items[1:])),
        })
    return reps


def _core(inputs: AssessmentInputs, model: ScoringModel, mode=_MODE_NORMAL) -> _Core:
    warnings = []
    scopes = {s.scope_id: s for s in inputs.scopes}
    weights = {c: float(model.category_weights.get(c, 0.0)) for c in C.CATEGORIES}

    # Category applicability: only a justified N/A removes a category.
    na = {}
    unjustified = []
    for a in sorted(inputs.applicability, key=lambda a: _CAT_INDEX.get(a.category, 99)):
        if a.applicable:
            continue
        if a.justification.strip():
            na[a.category] = a.justification.strip()
        else:
            unjustified.append(a.category)
            warnings.append('%s marked not applicable without justification; still scored'
                            % C.CATEGORY_LABELS.get(a.category, a.category))

    evals = []
    for control in sorted(inputs.controls, key=_sort_key):
        if control.category not in _CAT_INDEX:
            warnings.append('control %s has unknown category %r; ignored' % (control.control_id, control.category))
            continue
        if control.scope_id is not None and control.scope_id not in scopes:
            warnings.append('control %s refers to unknown scope %s' % (control.control_id, control.scope_id))
        ev = _evaluate_control(model, control, scopes.get(control.scope_id), na, inputs.as_of, mode)
        if control.state == C.NOT_APPLICABLE and not ev.na_justified:
            unjustified.append('control:%s' % control.control_id)
        evals.append(ev)

    findings = [f for f in _counted_findings(inputs) if f['category'] in _CAT_INDEX and f['category'] not in na]

    # Likelihood signals per scope (None = customer-wide applies everywhere).
    incident_bump: Dict[Optional[str], float] = {}
    compromised = set()
    for inc in inputs.incidents:
        if inc.status not in C.INCIDENT_UNRESOLVED_STATUSES:
            continue
        bump = model.incident_likelihood_bump * (1.0 if C.SEVERITY_RANK.get(inc.severity, 9) <= 1 else 0.5)
        incident_bump[inc.scope_id] = incident_bump.get(inc.scope_id, 0.0) + bump
        if inc.confirmed_compromise:
            compromised.add(inc.scope_id)
    intel_bump, intel_contrib = _intel_bumps(model, inputs, mode)
    industry = model.industry_likelihood.get((inputs.profile.industry or '').lower(), 1.0)

    def likelihood(category, scope_id):
        if scope_id in compromised or None in compromised:
            return 1.0
        base = model.category_likelihood.get(category, 0.6) * industry
        base += incident_bump.get(scope_id, 0.0) + (incident_bump.get(None, 0.0) if scope_id is not None else 0.0)
        base += intel_bump.get(scope_id, 0.0)
        return _clamp(base)

    scope_cache = {}

    def info(scope_id):
        if scope_id not in scope_cache:
            scope_cache[scope_id] = _scope_info(model, inputs, scope_id, scopes)
        return scope_cache[scope_id]

    unknown_gap = 1.0 - (0.0 if mode == _MODE_PESSIMISTIC else 1.0 if mode == _MODE_OPTIMISTIC
                         else model.unknown_credit())

    categories = []
    category_residual = {}
    cell_index: Dict[Optional[str], List[Tuple[str, float, float]]] = {}
    cell_members: Dict[int, List[Tuple[str, int]]] = {}  # id(eval) -> cells (category, index) it belongs to
    cell_tw: Dict[Tuple[str, int], float] = {}
    total_w = sum(w for c, w in weights.items() if c not in na and w > 0)
    for cat in C.CATEGORIES:
        cat_evals = [e for e in evals if e.control.category == cat]
        app = [e for e in cat_evals if e.applicable]
        cat_findings = [f for f in findings if f['category'] == cat]
        is_na = cat in na
        nweight = 0.0 if (is_na or total_w <= 0) else weights[cat] / total_w

        # Completeness and confidence over the applicable controls (and the template's expectation).
        answered = sum(1 for e in cat_evals if e.known)
        assessed = len(cat_evals)
        expected = max(int(inputs.expected_controls.get(cat, 0) or 0), assessed)
        completeness = (100.0 * answered / expected) if expected else 0.0
        conf = (100.0 * (sum(e.confidence for e in app) + sum(1.0 for e in cat_evals if e.na_justified))
                / expected) if expected else 0.0

        controls_expl = tuple(_control_expl(e) for e in cat_evals)
        finding_expl = tuple(_finding_expl(f) for f in cat_findings)
        effective = tuple(_name(e.control) for e in app if e.status == 'effective')
        missing = tuple(_name(e.control) for e in app if e.status == 'missing')
        unknown = tuple(_name(e.control) for e in app if e.status in ('unknown', 'stale'))

        if is_na:
            categories.append(CategoryScore(cat, C.CATEGORY_LABELS[cat], False, na[cat], weights[cat], 0.0, None,
                                            None, C.BAND_NOT_APPLICABLE, 100.0, 100.0, (), controls_expl,
                                            finding_expl, effective, missing, unknown))
            continue

        wide = [e for e in app if e.control.scope_id is None]
        scope_ids = sorted({e.control.scope_id for e in app if e.control.scope_id is not None}
                           | {f['scope_id'] for f in cat_findings if f['scope_id'] is not None})
        by_scope: Dict[str, List[_ControlEval]] = {}
        for e in app:
            if e.control.scope_id is not None:
                by_scope.setdefault(e.control.scope_id, []).append(e)
        cells_def = [(sid, by_scope.get(sid, []) + wide) for sid in scope_ids]
        if wide or any(f['scope_id'] is None for f in cat_findings) or not cells_def:
            cells_def.insert(0, (None, wide))

        cells = []
        for sid, cell_evals in cells_def:
            _, _, exp_key, _, impact = info(sid)
            exposure = model.exposure_factors.get(exp_key, model.exposure_factors[C.EXPOSURE_INTERNAL])
            lk = likelihood(cat, sid)
            inherent = 100.0 * impact * (0.3 + 0.7 * exposure) * (0.5 + 0.5 * lk)
            tw = 0.0
            if cell_evals:
                tw = sum(_importance(e) for e in cell_evals)
                if tw <= 0:
                    raise ValueError('control importance must be positive')
                gap = sum(_importance(e) * (1.0 - e.credit) for e in cell_evals) / tw
                for e in cell_evals:
                    cell_members.setdefault(id(e), []).append((cat, len(cells)))
            else:
                gap = unknown_gap
            cell_tw[(cat, len(cells))] = tw
            keep = 1.0
            for f in cat_findings:
                if f['scope_id'] == sid:
                    keep *= 1.0 - model.severity_pressure.get(f['severity'], 0.15)
            pressure = 1.0 - keep
            residual = _cell_residual(model, inherent, gap, keep)
            cells.append(CellScore(cat, sid, impact, exposure, lk, inherent, residual, gap, pressure,
                                   bool(cell_evals)))
            cell_index.setdefault(sid, []).append((cat, inherent, residual))

        cat_inh = _aggregate([(c.inherent, c.impact) for c in cells], model.scope_concentration)
        cat_res = _category_value(model, [(c.residual, c.impact) for c in cells])
        category_residual[cat] = cat_res
        categories.append(CategoryScore(cat, C.CATEGORY_LABELS[cat], True, '', weights[cat], nweight, cat_inh,
                                        cat_res, band_for(cat_res, model), completeness, conf, tuple(cells),
                                        controls_expl, finding_expl, effective, missing, unknown))

    scored = [c for c in categories if c.applicable and c.normalized_weight > 0]
    if scored:
        residual = _overall_value(model, scored, category_residual)
        inherent = _overall_value(model, scored, {c.category: c.inherent for c in scored})
        completeness = sum(c.completeness * c.normalized_weight for c in scored)
        confidence = sum(c.confidence * c.normalized_weight for c in scored)
    else:
        residual = inherent = completeness = confidence = 0.0
        warnings.append('no applicable category')

    overrides = _overrides(model, inputs, evals, findings, info)
    floor = max([o.floor for o in overrides] or [0])

    scope_scores = []
    for sid in sorted(cell_index, key=lambda s: (s is not None, s or '')):
        name, kind, exp_key, purpose, _ = info(sid)
        rows = cell_index[sid]
        sw = sum(weights[c] for c, _, _ in rows) or 1.0
        k = model.category_concentration
        r = (1 - k) * sum(weights[c] * v for c, _, v in rows) / sw + k * max(v for _, _, v in rows)
        i = (1 - k) * sum(weights[c] * v for c, v, _ in rows) / sw + k * max(v for _, v, _ in rows)
        sfloor = max([o.floor for o in overrides if o.scope_id == sid] or [0])
        r, i = max(r, sfloor), max(i, sfloor)
        scope_scores.append(ScopeScore(sid, name, kind, exp_key, purpose, round_score(i), round_score(r),
                                       band_for(r, model), tuple((c, v) for c, _, v in rows), sfloor))

    return _Core(max(inherent, floor), max(residual, floor), floor, categories, scope_scores, overrides,
                 [_finding_expl(f) for f in findings], evals, completeness, confidence,
                 sum(1 for e in evals if e.applicable), sum(1 for e in evals if e.applicable and e.uncertain),
                 unjustified, warnings, category_residual, cell_members, cell_tw, residual, scored, na,
                 tuple(intel_contrib))


def _name(control):
    label = control.name or control.control_id
    return '%s (%s)' % (label, control.scope_id) if control.scope_id else label


def _control_expl(e: _ControlEval, overall=None, category=None):
    c = e.control
    cov = (c.coverage_numerator or 0, c.coverage_denominator) if c.coverage_denominator else None
    return ControlExplanation(
        c.control_id, c.name or c.control_id, c.category, c.scope_id, c.state, e.effective_state, e.status,
        c.provenance, round(e.credit, 4), round(1.0 - e.credit, 4) if e.applicable else 0.0, c.importance, cov,
        round(e.confidence, 4), bool(c.accepted_risk or c.state == C.ACCEPTED_RISK),
        bool(c.compensating or c.state == C.COMPENSATING_CONTROL), e.notes, overall, category)


def _finding_expl(f, overall=None, category=None):
    return FindingExplanation(f['key'], f['id'], f['title'], f['category'], f['scope_id'], f['severity'],
                              f['status'], f['accepted'], f['kev'], f['merged'], f['source'], overall, category)


def _overrides(model, inputs, evals, findings, info):
    triggers = []

    def add(key, scope_id, evidence, reason, ref, accepted=False):
        rule = model.rule(key)
        if rule is None or not rule.enabled:
            return
        triggers.append(OverrideTrigger(rule.key, rule.floor, rule.condition, scope_id, info(scope_id)[0],
                                        evidence, reason, rule.remediation, ref, accepted))

    for inc in sorted(inputs.incidents, key=lambda i: i.incident_id):
        if inc.confirmed_compromise and inc.status in C.INCIDENT_UNRESOLVED_STATUSES:
            add(C.OVERRIDE_ACTIVE_COMPROMISE, inc.scope_id, inc.evidence or inc.title,
                'Incident %s is a confirmed compromise and is %s' % (inc.incident_id, inc.status),
                'incident:%s' % inc.incident_id)
    for f in findings:
        exposure = info(f['scope_id'])[2]
        if f['kev'] and exposure == C.EXPOSURE_INTERNET_FACING:
            add(C.OVERRIDE_KEV_INTERNET_FACING, f['scope_id'], f['evidence'] or f['title'],
                'Known exploited vulnerability %s is open on an internet-facing system' % f['key'],
                '%s:%s' % (f['source'], f['id']), f['accepted'])
        if f['override_key']:
            add(f['override_key'], f['scope_id'], f['evidence'] or f['title'],
                'Open %s finding %s' % (f['severity'], f['title'] or f['id']), 'finding:%s' % f['id'], f['accepted'])
    for e in evals:
        c = e.control
        if not (e.applicable and c.override_key) or e.effective_state not in C.CONFIRMED_FAILING_STATES:
            continue
        rule = model.rule(c.override_key)
        if rule and rule.suppressed_by_compensating and (c.compensating or _scope_has_compensation(evals, c)):
            continue
        add(c.override_key, c.scope_id, c.evidence or C.CONTROL_STATE_LABELS[e.effective_state],
            '%s is %s' % (c.name or c.control_id, C.CONTROL_STATE_LABELS[e.effective_state].lower()),
            'control:%s' % c.control_id, bool(c.accepted_risk or c.state == C.ACCEPTED_RISK))
    triggers.sort(key=lambda t: (-t.floor, t.key, t.scope_id or '', t.source_ref))
    return triggers


def _scope_has_compensation(evals, control):
    """An effective compensating control on the same scope (verified, current, not unconfirmed)."""
    for e in evals:
        c = e.control
        if c is control or c.scope_id != control.scope_id or not e.applicable:
            continue
        if (c.state == C.COMPENSATING_CONTROL or c.compensating) and e.status != 'stale' and e.credit >= 0.5 \
                and c.provenance not in C.UNCONFIRMED_PROVENANCES:
            return True
    return False


def inputs_fingerprint(inputs: AssessmentInputs) -> str:
    """Stable hash of the answers (everything except the adjustment itself and `as_of`).

    An AI adjustment records the fingerprint it was made for; when the answers change it is stale.
    """
    data = asdict(replace(inputs, adjustment=None, as_of=None))
    blob = json.dumps(data, sort_keys=True, default=str, separators=(',', ':'))
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


def apply_adjustment(engine_score, adjustment, model, inputs, override_floor, insufficient):
    """Bound an AI adjustment. Returns (final, applied, clamped, status, proposed).

    Bounds are enforced here, never trusted from the AI: +/- model.ai_adjustment_max points, never below a
    triggered critical-override floor, clamped to 0..100. Suggest mode applies only an accepted adjustment.
    """
    if adjustment is None:
        return engine_score, 0.0, False, C.ADJ_STATUS_NONE, None
    if model.ai_adjustment_mode == C.AI_ADJUST_OFF:
        return engine_score, 0.0, False, C.ADJ_STATUS_OFF, None
    if adjustment.based_on and adjustment.based_on != inputs_fingerprint(inputs):
        return engine_score, 0.0, False, C.ADJ_STATUS_STALE, None
    limit = float(model.ai_adjustment_max)
    requested = float(adjustment.points)
    bounded = max(-limit, min(limit, requested))
    target = max(0.0, min(100.0, max(engine_score + bounded, float(override_floor))))
    final = round_score(target)
    applied = float(final - engine_score)
    clamped = applied != requested
    if insufficient:
        return engine_score, 0.0, False, C.ADJ_STATUS_INSUFFICIENT, None
    if adjustment.decision == C.ADJ_REJECTED:
        return engine_score, 0.0, False, C.ADJ_STATUS_REJECTED, None
    if adjustment.decision == C.ADJ_REVERTED:
        return engine_score, 0.0, False, C.ADJ_STATUS_REVERTED, None
    if model.ai_adjustment_mode == C.AI_ADJUST_SUGGEST and adjustment.decision != C.ADJ_ACCEPTED:
        return engine_score, 0.0, False, C.ADJ_STATUS_PROPOSED, applied
    return final, applied, clamped, C.ADJ_STATUS_APPLIED, None


# --- Public entry point --------------------------------------------------------------------------------------

def compute(inputs: AssessmentInputs, model: ScoringModel = DEFAULT_MODEL, *, explain=True) -> AssessmentResult:
    """Score an assessment. Deterministic; `inputs.as_of` supplies the time used for evidence age."""
    model.validate()
    core = _core(inputs, model)
    low = _core(inputs, model, _MODE_OPTIMISTIC).residual
    high = _core(inputs, model, _MODE_PESSIMISTIC).residual

    unconfirmed = sorted(
        ['control:%s%s' % (e.control.control_id, '@%s' % e.control.scope_id if e.control.scope_id else '')
         for e in core.evals if e.applicable and e.control.provenance in C.UNCONFIRMED_PROVENANCES])
    if inputs.profile.provenance in C.UNCONFIRMED_PROVENANCES:
        unconfirmed.insert(0, 'profile')

    reasons = []
    insufficient = (core.applicable_controls == 0 or core.completeness < model.insufficient_completeness
                    or core.confidence < model.insufficient_confidence)
    if core.overrides:
        insufficient = False  # a confirmed critical condition is never hidden behind "Insufficient data"
    confidence = core.confidence
    intel_coverage, intel_uncertain = (None, 0)
    if model.intel_method != 'legacy':
        intel_coverage, intel_uncertain = _intel_coverage(model, inputs)
        if intel_coverage is not None and intel_uncertain:
            # 119.11 (audit B5): uncertain matches lower evidence confidence instead of reading as safe.
            confidence = confidence * (1.0 - model.intel_confidence_penalty * (100.0 - intel_coverage) / 100.0)
    if core.completeness < model.provisional_completeness:
        reasons.append('assessment %.0f%% complete' % core.completeness)
    if confidence < model.provisional_confidence:
        reasons.append('evidence confidence %.0f%%' % confidence)
    if intel_coverage is not None and intel_uncertain and intel_coverage < model.provisional_intel_coverage:
        reasons.append('threat intelligence coverage %.0f%%: %d matched threat(s) need a version or patch status'
                       % (intel_coverage, intel_uncertain))
    if high - low > model.provisional_uncertainty:
        reasons.append('uncertainty range %d-%d' % (round_score(low), round_score(high)))
    if unconfirmed:
        reasons.append('%d unconfirmed AI-suggested or customer-reported value(s)' % len(unconfirmed))
    provisional = bool(reasons) or insufficient

    estimate = round_score(core.residual)
    final, applied, clamped, adj_status, proposed = apply_adjustment(
        estimate, inputs.adjustment, model, inputs, core.floor, insufficient)
    if adj_status == C.ADJ_STATUS_APPLIED and applied:
        reasons.append('includes an AI score adjustment of %+d points' % applied)
        provisional = True
    band = C.BAND_INSUFFICIENT if insufficient else band_for(final, model)
    accepted = sorted({'control:%s' % e.control.control_id for e in core.evals
                       if e.applicable and (e.control.accepted_risk or e.control.state == C.ACCEPTED_RISK)}
                      | {'finding:%s' % f.finding_id for f in core.findings if f.accepted_risk})

    categories = core.categories
    findings = core.findings
    recommendations = ()
    if explain:
        categories, findings, recommendations = _explain(inputs, model, core)

    return AssessmentResult(
        model_version=model.version, as_of=inputs.as_of,
        inherent=round_score(core.inherent), residual=None if insufficient else final,
        residual_estimate=estimate, residual_exact=core.residual, inherent_exact=core.inherent,
        completeness=round(core.completeness, 1), confidence=round(confidence, 1),
        band=band, band_label=C.BAND_LABELS[band],
        technical_band=band_for(core.residual, model), provisional=provisional,
        provisional_reasons=tuple(reasons), insufficient=insufficient,
        uncertainty_low=round_score(low), uncertainty_high=round_score(high),
        uncertainty=round_score(high) - round_score(low),
        categories=tuple(categories), scopes=tuple(core.scopes), overrides=tuple(core.overrides),
        override_floor=core.floor, findings=tuple(findings), accepted_risks=tuple(accepted),
        unjustified_not_applicable=tuple(core.unjustified_na), unconfirmed_values=tuple(unconfirmed),
        recommendations=tuple(recommendations), warnings=tuple(core.warnings),
        engine_score=estimate, applied_adjustment=applied, final_score=final, clamped=clamped,
        adjustment_status=adj_status, adjustment=inputs.adjustment, proposed_adjustment=proposed,
        inputs=inputs, model=model,
        intel_coverage=None if intel_coverage is None else round(intel_coverage, 1), intel_uncertain=intel_uncertain,
        intel_contributions=tuple(core.intel))


def _fixed_control(c: ControlResult) -> ControlResult:
    return replace(
        c, state=C.VERIFIED_EFFECTIVE, underlying_state=None, accepted_risk=False,
        coverage_numerator=c.coverage_denominator if c.coverage_denominator else c.coverage_numerator,
        enforcement=C.ENFORCEMENT_ENFORCED if c.enforcement else None,
        protection_states=tuple(LADDER_CHAIN) if c.protection_states else (),
        evidence_age_days=0.0, observed_at=None, source_connected=None if c.source_connected is None else True,
        provenance=C.PROVENANCE_TECHNICIAN_VERIFIED)


def _floor_without(model, core, refs, scope_id=None, compensating=False):
    """Override floor after removing the triggers raised by `refs` (and, when a compensating control becomes
    effective on `scope_id`, the triggers its rule lets compensation suppress)."""
    floors = []
    for t in core.overrides:
        if t.source_ref in refs and (scope_id is None or t.scope_id == scope_id):
            continue
        rule = model.rule(t.key)
        if compensating and rule and rule.suppressed_by_compensating and t.scope_id == scope_id:
            continue
        floors.append(t.floor)
    return max(floors or [0])


def _control_marginal(inputs, model, core, ev):
    """Overall and category residual if this control were verified effective with full coverage.

    Incremental: only the cells that contain the control change; the result equals a full recalculation
    (covered by a test).
    """
    c = ev.control
    scope = next((s for s in inputs.scopes if s.scope_id == c.scope_id), None)
    fixed = _evaluate_control(model, _fixed_control(c), scope, core.na, inputs.as_of, _MODE_NORMAL)
    delta = fixed.credit - ev.credit
    cat = c.category
    category = next(x for x in core.categories if x.category == cat)
    values = []
    for idx, cell in enumerate(category.cells):
        res = cell.residual
        if (cat, idx) in core.cell_members.get(id(ev), ()):
            tw = core.cell_tw[(cat, idx)]
            gap = cell.control_gap - _importance(ev) * delta / tw
            res = _cell_residual(model, cell.inherent, gap, 1.0 - cell.finding_pressure)
        values.append((res, cell.impact))
    new_cat = _category_value(model, values)
    cat_values = dict(core.category_residual)
    cat_values[cat] = new_cat
    overall = _overall_value(model, core.scored, cat_values) if core.scored else 0.0
    floor = _floor_without(model, core, {'control:%s' % c.control_id}, c.scope_id, c.compensating)
    return max(overall, floor), new_cat


def _explain(inputs, model, core):
    """Marginal contribution of every weak control and counted finding (what removing its gap would change)."""
    base_overall = core.residual
    resolving = {t.source_ref for t in core.overrides}
    control_red = {}
    recs = []
    for ev in core.evals:
        c = ev.control
        if not ev.applicable or ev.credit >= 1.0:
            continue
        new_overall, new_cat = _control_marginal(inputs, model, core, ev)
        o = base_overall - new_overall
        k = core.category_residual.get(c.category, 0.0) - new_cat
        control_red[id(c)] = (round(o, 2), round(k, 2))
        recs.append(Recommendation('control', c.control_id, 'Make %s verified effective' % _name(c), c.category,
                                   c.scope_id, round(o, 2), round(k, 2), 'control:%s' % c.control_id in resolving))
    finding_red = {}
    for f in core.findings:
        trial_f = tuple(replace(x, status=C.FINDING_REMEDIATED_VERIFIED) if x.key == f.key else x
                        for x in inputs.findings)
        trial_i = tuple(replace(m, status=C.INTEL_REMEDIATED) if m.key == f.key else m for m in inputs.intel)
        alt = _core(replace(inputs, findings=trial_f, intel=trial_i), model)
        o = base_overall - alt.residual
        k = core.category_residual.get(f.category, 0.0) - alt.category_residual.get(f.category, 0.0)
        finding_red[f.key] = (round(o, 2), round(k, 2))
        refs = {'finding:%s' % f.finding_id, 'intel:%s' % f.finding_id} | {'finding:%s' % m for m in f.merged_ids}
        recs.append(Recommendation('finding', f.key, 'Remediate and verify: %s' % (f.title or f.key),
                                   f.category, f.scope_id, round(o, 2), round(k, 2), bool(refs & resolving)))

    categories = []
    for cat in core.categories:
        new_controls = []
        for ce, e in zip(cat.controls, [e for e in core.evals if e.control.category == cat.category]):
            o, k = control_red.get(id(e.control), (0.0, 0.0) if e.applicable else (None, None))
            new_controls.append(replace(ce, overall_reduction=o, category_reduction=k))
        new_findings = tuple(replace(fe, overall_reduction=finding_red.get(fe.key, (0.0, 0.0))[0],
                                     category_reduction=finding_red.get(fe.key, (0.0, 0.0))[1])
                             for fe in cat.findings)
        categories.append(replace(cat, controls=tuple(new_controls), findings=new_findings))
    findings = [replace(f, overall_reduction=finding_red.get(f.key, (0.0, 0.0))[0],
                        category_reduction=finding_red.get(f.key, (0.0, 0.0))[1]) for f in core.findings]
    recs.sort(key=lambda r: (not r.resolves_override, -r.overall_reduction, -r.category_reduction,
                             _CAT_INDEX.get(r.category, 99), r.kind, r.ref, r.scope_id or ''))
    recs = [r for r in recs if r.overall_reduction > 0 or r.category_reduction > 0 or r.resolves_override]
    return categories, findings, recs[:model.max_recommendations]
