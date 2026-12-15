"""Model comparison, what-if projection and the "Why this score?" explanation tree."""

from dataclasses import replace
from typing import Iterable

from . import constants as C
from .config import DEFAULT_MODEL, ScoringModel
from .engine import compute, direction
from .inputs import AssessmentInputs, ControlResult, Finding, Incident, Scope, ThreatIntelMatch
from .results import AssessmentResult, Comparison, ProposedChange, Projection


def compare(old: AssessmentResult, new: AssessmentResult) -> Comparison:
    """Split the change between two results into a methodology part and a posture part.

    posture      = new engine score - engine score of the OLD inputs under the NEW model  (only answers changed)
    model part   = engine score of the old inputs under the new model - old engine score  (only the model changed)
    adjustment   = new applied AI adjustment - old applied AI adjustment
    methodology  = model part + adjustment part
    total        = new final score - old final score = methodology + posture

    The AI score adjustment is never posture: turning the setting on or off, or a different adjustment, is a
    methodology difference. Both results must come from compute(), which keeps their inputs and model. Lower is
    better: a negative delta is an improvement.
    """
    if old.inputs is None or new.model is None:
        raise ValueError('compare() needs results produced by compute(), which keep their inputs and model')
    changed = old.model_version != new.model_version or old.model != new.model
    rescored = compute(old.inputs, new.model, explain=False) if changed else old
    total = direction(old.final_score, new.final_score)
    model_part = rescored.engine_score - old.engine_score
    adjustment_part = new.applied_adjustment - old.applied_adjustment
    methodology = direction(old.final_score, old.final_score + model_part + adjustment_part)
    posture = direction(rescored.engine_score, new.engine_score)
    cats = []
    for cat in C.CATEGORIES:
        o, r, n = old.category(cat), rescored.category(cat), new.category(cat)
        ov = o.residual if o else None
        rv = r.residual if r else None
        nv = n.residual if n else None
        cats.append((cat, direction(ov, rv), direction(rv, nv)))
    return Comparison(old.model_version, new.model_version, total, methodology, posture,
                      rescored.engine_score, changed or adjustment_part != 0, tuple(cats),
                      direction(old.applied_adjustment, new.applied_adjustment),
                      direction(old.engine_score, rescored.engine_score))


_TARGETS = {
    'control': ('controls', lambda r, ch: r.control_id == ch.ref and (ch.scope_id == '*' or r.scope_id == ch.scope_id)),
    'finding': ('findings', lambda r, ch: ch.ref in (r.finding_id, r.key)),
    'incident': ('incidents', lambda r, ch: r.incident_id == ch.ref),
    'intel': ('intel', lambda r, ch: ch.ref in (r.match_id, r.advisory_id, r.key)),
    'scope': ('scopes', lambda r, ch: r.scope_id == ch.ref),
}
_ADD_TYPES = ((ControlResult, 'controls'), (Finding, 'findings'), (Incident, 'incidents'),
              (ThreatIntelMatch, 'intel'), (Scope, 'scopes'))


def apply_changes(inputs: AssessmentInputs, changes: Iterable[ProposedChange]):
    """Return (new_inputs, applied, unmatched). The original inputs are never modified."""
    applied, unmatched = [], []
    for ch in changes:
        label = ch.label or '%s %s' % (ch.target, ch.ref)
        updates = dict(ch.updates)
        if ch.target == 'profile':
            inputs = replace(inputs, profile=replace(inputs.profile, **updates))
            applied.append(label)
            continue
        if ch.target == 'add':
            record = updates.get('record')
            attr = next((a for t, a in _ADD_TYPES if isinstance(record, t)), None)
            if attr is None:
                unmatched.append(label)
                continue
            inputs = replace(inputs, **{attr: tuple(getattr(inputs, attr)) + (record,)})
            applied.append(label)
            continue
        if ch.target not in _TARGETS:
            unmatched.append(label)
            continue
        attr, match = _TARGETS[ch.target]
        remove = updates.pop('remove', False)
        out, hit = [], False
        for rec in getattr(inputs, attr):
            if match(rec, ch):
                hit = True
                if not remove:
                    out.append(replace(rec, **updates))
            else:
                out.append(rec)
        (applied if hit else unmatched).append(label)
        inputs = replace(inputs, **{attr: tuple(out)})
    return inputs, tuple(applied), tuple(unmatched)


def project(inputs: AssessmentInputs, proposed_changes: Iterable[ProposedChange],
            model: ScoringModel = DEFAULT_MODEL, *, explain=False) -> Projection:
    """What-if: run the full engine on the inputs with the proposed changes applied.

    Overlapping improvements are not added together; the projection is a full recalculation. The actual
    assessment is untouched: `current` is computed from the unchanged inputs and nothing is stored.
    """
    current = compute(inputs, model, explain=explain)
    new_inputs, applied, unmatched = apply_changes(inputs, list(proposed_changes))
    projected = compute(new_inputs, model, explain=explain)
    return Projection(current, projected, current.residual_exact - projected.residual_exact,
                      direction(current.residual_estimate, projected.residual_estimate), applied, unmatched,
                      projected.overrides)


def explain(result: AssessmentResult) -> dict:
    """The "Why this score?" tree as plain JSON-serialisable data."""
    def control_node(c):
        return {
            'control_id': c.control_id, 'name': c.name, 'scope_id': c.scope_id, 'state': c.state,
            'state_label': C.CONTROL_STATE_LABELS.get(c.effective_state, c.effective_state),
            'status': c.status, 'provenance': c.provenance,
            'unconfirmed': c.provenance in C.UNCONFIRMED_PROVENANCES,
            'credit': c.credit, 'gap': c.gap, 'importance': c.importance,
            'coverage': list(c.coverage) if c.coverage else None, 'confidence': c.confidence,
            'accepted_risk': c.accepted_risk, 'compensating': c.compensating, 'notes': list(c.notes),
            'overall_reduction': c.overall_reduction, 'category_reduction': c.category_reduction,
        }

    def finding_node(f):
        return {
            'key': f.key, 'finding_id': f.finding_id, 'title': f.title, 'scope_id': f.scope_id,
            'severity': f.severity, 'status': f.status, 'accepted_risk': f.accepted_risk,
            'known_exploited': f.known_exploited, 'merged_ids': list(f.merged_ids), 'source': f.source,
            'overall_reduction': f.overall_reduction, 'category_reduction': f.category_reduction,
        }

    return {
        'model_version': result.model_version,
        'direction': 'higher score = higher risk',
        'residual': result.residual, 'residual_estimate': result.residual_estimate,
        'inherent': result.inherent, 'band': result.band, 'band_label': result.band_label,
        'completeness': result.completeness, 'confidence': result.confidence,
        'provisional': result.provisional, 'provisional_reasons': list(result.provisional_reasons),
        'uncertainty': {'low': result.uncertainty_low, 'high': result.uncertainty_high},
        'override_floor': result.override_floor,
        'engine_score': result.engine_score,
        'adjustment': {
            'status': result.adjustment_status,
            'requested_points': result.adjustment.points if result.adjustment else None,
            'applied_points': result.applied_adjustment,
            'proposed_points': result.proposed_adjustment,
            'clamped': result.clamped,
            'reason': result.adjustment.reason if result.adjustment else '',
            'source': result.adjustment.source if result.adjustment else '',
            'decision': result.adjustment.decision if result.adjustment else '',
            'decided_by': result.adjustment.decided_by if result.adjustment else '',
            'ai_model_version': result.adjustment.model_version if result.adjustment else '',
            'prompt_version': result.adjustment.prompt_version if result.adjustment else '',
            'cited_records': list(result.adjustment.cited_records) if result.adjustment else [],
            'label': 'AI score adjustment (OPTIONAL AI)',
        },
        'final_score': result.final_score,
        'overrides': [{
            'key': o.key, 'floor': o.floor, 'condition': o.condition, 'asset': o.asset, 'scope_id': o.scope_id,
            'evidence': o.evidence, 'reason': o.reason, 'remediation': o.remediation, 'source': o.source_ref,
            'accepted_risk': o.accepted_risk,
        } for o in result.overrides],
        'categories': [{
            'category': c.category, 'label': c.label, 'applicable': c.applicable,
            'not_applicable_justification': c.na_justification, 'weight': c.weight,
            'normalized_weight': round(c.normalized_weight, 4),
            'inherent': None if c.inherent is None else round(c.inherent, 1),
            'residual': None if c.residual is None else round(c.residual, 1), 'band': c.band,
            'completeness': round(c.completeness, 1), 'confidence': round(c.confidence, 1),
            'controls': [control_node(x) for x in c.controls],
            'findings': [finding_node(x) for x in c.findings],
            'effective_safeguards': list(c.effective_safeguards),
            'missing_safeguards': list(c.missing_safeguards),
            'unknown_controls': list(c.unknown_controls),
            'affected_scopes': [x.scope_id for x in c.cells],
        } for c in result.categories],
        'recommendations': [{
            'kind': r.kind, 'ref': r.ref, 'title': r.title, 'category': r.category, 'scope_id': r.scope_id,
            'overall_reduction': r.overall_reduction, 'category_reduction': r.category_reduction,
            'resolves_override': r.resolves_override,
        } for r in result.recommendations],
        # 119.11: threat intelligence behind the likelihood, counted once per threat and scope.
        'threat_intelligence': {
            'coverage': result.intel_coverage, 'uncertain': result.intel_uncertain,
            'contributions': [{
                'key': x.key, 'match_id': x.match_id, 'title': x.title, 'scope_id': x.scope_id, 'status': x.status,
                'category': x.category, 'weight': x.weight, 'likelihood_bump': x.bump,
                'known_exploited': x.known_exploited, 'epss': x.epss, 'ransomware': x.ransomware,
                'evidence_state': x.evidence_state, 'reasons': list(x.reasons),
            } for x in result.intel_contributions],
        },
        'unconfirmed_values': list(result.unconfirmed_values),
        'accepted_risks': list(result.accepted_risks),
        'unjustified_not_applicable': list(result.unjustified_not_applicable),
        'warnings': list(result.warnings),
    }
