"""OPTIONAL AI score adjustment (118.26, owner direction 4).

After the engine produced a ScoreResult, and only when the effective mode
(``adjustments.effective_ai_adjustment``: per-customer override, else the
install setting; off without ``psa_ai_enabled`` and the AI assistance switch)
is Suggest or Auto-apply, the AI proposes a signed number of points with a
written reason citing records. The proposal is stored as a ScoreAdjustment
for the result's ``inputs_hash``. The engine owns the bounds: at most the
configured maximum either way, never below a triggered critical-override
floor, clamped to 0-100. Suggest mode waits for a holder of
``threat_approve_ai_adjustments`` (``adjustments.decide``); Auto-apply
applies it, labelled and revertible. When the answers change the adjustment
is stale (recalc marks it), dropped, and ``request_due`` asks again in the
background (``manage.py threat_exposure_ai_adjust``). An adjustment never
blocks a recalculation, and with AI off the score is the engine score.
"""
from __future__ import annotations

import math

from django.db import transaction

from .. import audit, vocab
from ..scoring import constants as C
from . import core

TASK = ('The deterministic engine computed the risk score below. Propose a bounded correction only for what the '
        'rubric missed or got wrong, citing the records you rely on. A correction to an answer is not your job '
        'here: only the residual. Zero points is a valid answer.')
SCHEMA = '{"points": <number, negative lowers risk>, "reason": "<one paragraph>", "refs": ["<ref>"]}'
SOURCE = 'ai'


def needs_adjustment(org):
    """(mode, max_points, result) when a proposal is due, else None: the
    mode is on, the latest result has a score, and no adjustment exists for
    its inputs."""
    from ..adjustments import effective_ai_adjustment
    from ..models import ScoreAdjustment, ScoreResult
    mode, max_points = effective_ai_adjustment(org)
    if mode == C.AI_ADJUST_OFF:
        return None
    result = ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk').first()
    if result is None or result.insufficient_data or result.engine_score is None:
        return None
    if ScoreAdjustment.objects.filter(organization=org, based_on=result.inputs_hash).exclude(
            status='stale').exists():
        return None
    return mode, max_points, result


def propose(org, user=None, request=None):
    """Ask the AI for an adjustment of the latest result. Returns the
    ScoreAdjustment, or None when none is due or the output was invalid
    (logged and audited, never stored). Raises core.Refused when the AI layer
    refuses."""
    from .. import recalc
    from ..models import ScoreAdjustment
    due = needs_adjustment(org)
    if due is None:
        return None
    mode, max_points, result = due
    if user is not None and not core.available(user, org):
        raise core.Refused('AI assistance is off, or you lack the "Draft with AI" permission.')
    data, book = core.build_facts(user, org, onboarding=False)
    data['score'] = {'engine_score': result.engine_score, 'override_floor': result.override_floor,
                     'max_adjustment_points': max_points, 'model_version': result.model_version,
                     'ref': book.add('score_result', result.pk, 'Current score result'),
                     'categories': [{'category': c.get('category'), 'score': c.get('score')}
                                    for c in (result.breakdown or {}).get('categories', [])]}
    system, user_text = core.prompt(TASK, data, SCHEMA)
    text, model_label, _h = core.call(user, org, system, user_text)
    try:
        out = core.parse_json(text)
        points = out.get('points')
        if isinstance(points, bool) or not isinstance(points, (int, float)) or not math.isfinite(points):
            raise core.BadOutput('points is not a number')
        reason = core.clean(out.get('reason') or '', 2000)
        if not reason:
            raise core.BadOutput('no reason given')
        refs = book.valid(out.get('refs'))
        if refs is None:
            raise core.BadOutput('missing or unknown references')
    except core.BadOutput as exc:
        core.log.warning('AI score adjustment for %s rejected: %s', org.pk, exc)
        audit.record(user, 'create', org, 'AI score adjustment output rejected', event='threat_ai_adjustment_invalid',
                     organization=org, request=request, extra={'reason': str(exc)[:300], 'model': model_label})
        return None
    # Stored within the model's absolute limit; the engine applies the
    # configured maximum and the override floor (never trusted from AI).
    limit = float(vocab.MAX_ADJUSTMENT_POINTS)
    stored = max(-limit, min(limit, float(points)))
    with transaction.atomic():
        (ScoreAdjustment.objects.filter(organization=org, status__in=recalc.ACTIVE_ADJUSTMENT_STATUSES)
         .update(status='stale'))
        adj = ScoreAdjustment.objects.create(
            organization=org, result=result, mode=mode, engine_score=result.engine_score, points=stored,
            max_points=max_points, override_floor=result.override_floor, reason=reason,
            source=f'{SOURCE}:{model_label}'[:80], cited_records=[f'{r["type"]}:{r["id"]}' for r in refs],
            model_version=model_label, prompt_version=core.PROMPT_VERSION, based_on=result.inputs_hash,
            decision=C.ADJ_PENDING, status='proposed' if mode == C.AI_ADJUST_SUGGEST else 'auto_applied',
            created_by=user, updated_by=user)
        audit.record(user, 'create', adj, f'AI score adjustment proposed ({adj.points:+g} points, {mode})',
                     event='threat_ai_adjustment_proposed', organization=org, request=request,
                     extra={'points': adj.points, 'requested': points, 'engine_score': result.engine_score,
                            'max_points': max_points, 'mode': mode, 'model': model_label,
                            'cited': adj.cited_records})
    recalc.recalculate(org, force=True, user=user)
    adj.refresh_from_db()
    return adj


def request_due(limit=None, stdout=None):
    """Background: propose for every customer whose adjustment is due (new
    results, stale adjustments). Returns the number proposed."""
    from .. import access
    from ..models import ScoreResult
    if not access.feature_enabled('ai_assistance_enabled'):
        return 0
    org_ids = list(ScoreResult.objects.values_list('organization_id', flat=True).distinct())
    from core.models import Organization
    done = 0
    for org in Organization.objects.filter(pk__in=org_ids).order_by('pk'):
        if limit and done >= limit:
            break
        if needs_adjustment(org) is None:
            continue
        try:
            if propose(org) is not None:
                done += 1
        except core.Refused as exc:
            if stdout is not None:
                stdout.write(f'{org}: {exc}')
        except Exception:  # noqa: BLE001 - one customer never stops the rest
            core.log.exception('AI score adjustment failed for %s', org.pk)
    return done
