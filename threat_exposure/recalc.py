"""Score recalculation (118.4 / 118.5 engine adapter).

    recalculate(org, force=False) -> ScoreResult | None
    request(org, reason, user=None, inline=None) -> queues (and, for small
        customers, recalculates right after the save commits)
    process_queue(limit=None) -> number of customers recalculated

`recalculate` builds the inputs from stored records (threat_exposure.inputs),
runs the engine with the stored configuration (build_scoring_model with the
customer's industry template and the effective AI adjustment mode), stores an
append-only ScoreResult with the "Why this score?" breakdown, and caches each
external service's own score and explanation on the service. The AI
adjustment (OPTIONAL AI) is passed to the engine, which bounds it; a stale one
(made for other answers) is marked stale and never blocks the calculation.

Nothing runs while the module is off. The background entry point is
`manage.py threat_exposure_recalculate` (queued customers; `--all` for every
customer), which also respects the "Automated scoring" switch.
"""
from __future__ import annotations

import logging
from dataclasses import replace

from django.db import transaction
from django.utils import timezone

from . import access
from .scoring import compute, explain
from .scoring import constants as C

log = logging.getLogger(__name__)

# A save recalculates right away (after commit) when the customer has at most
# this many external services and control rows; larger customers are left to
# the background command. Measured: a customer with the full catalog unknown
# and a handful of services computes in well under a second.
INLINE_MAX_SERVICES = 25
INLINE_MAX_ROWS = 800
ACTIVE_ADJUSTMENT_STATUSES = ('proposed', 'accepted', 'auto_applied')


def _active_adjustment(org):
    from .models import ScoreAdjustment
    return (ScoreAdjustment.objects.filter(organization=org, status__in=ACTIVE_ADJUSTMENT_STATUSES)
            .select_related('decided_by').order_by('-created_at').first())


def _answered(node):
    return node.get('status') not in ('unknown', 'stale') and node.get('state') != C.UNKNOWN


def service_explanation(result, breakdown, svc, settings_obj):
    """The per-service "why": the scope's own score, the controls on the
    service, the overrides it triggered and whether its own data suffices."""
    sid = f'service:{svc.pk}'
    scope = result.scope(sid) if hasattr(result, 'scope') else None
    controls = []
    for cat in breakdown.get('categories', []):
        for node in cat.get('controls', []):
            if node.get('scope_id') == sid:
                controls.append(dict(node, category=cat['category'], category_label=cat['label']))
    overrides = [o for o in breakdown.get('overrides', []) if o.get('scope_id') == sid]
    findings = [dict(f, category=cat['category']) for cat in breakdown.get('categories', [])
                for f in cat.get('findings', []) if f.get('scope_id') == sid]
    countable = [n for n in controls if n.get('status') != 'not_applicable']
    answered = sum(1 for n in countable if _answered(n))
    completeness = round(100.0 * answered / len(countable), 1) if countable else 0.0
    insufficient = (not countable or completeness < float(settings_obj.insufficient_completeness)) and not overrides
    controls.sort(key=lambda n: (-(n.get('gap') or 0) * (n.get('importance') or 1), n.get('name', '')))
    return {
        'scope_id': sid,
        'residual': None if scope is None or insufficient else scope.residual,
        'estimate': scope.residual if scope is not None else None,
        'inherent': scope.inherent if scope is not None else None,
        'band': C.BAND_INSUFFICIENT if scope is None or insufficient else scope.band,
        'override_floor': scope.override_floor if scope is not None else 0,
        'exposure': svc.exposure, 'public_access_purpose': svc.public_access_purpose or '',
        'categories': [list(x) for x in (scope.categories if scope is not None else ())],
        'completeness': completeness, 'answered': answered, 'applicable': len(countable),
        'insufficient': insufficient, 'controls': controls, 'overrides': overrides, 'findings': findings,
        'model_version': result.model_version,
    }


def governance_summary(gov):
    """The governance factors for "Why this score?" (JSON-safe)."""
    def iso(d):
        return d.isoformat() if d else None
    return {'regulated': gov.regulated, 'regulations': list(gov.regulations), 'cyber_insurance': gov.cyber_insurance,
            'review_interval_days': gov.review_interval_days, 'review_reasons': list(gov.review_reasons),
            'next_review_due': iso(gov.next_review_due), 'required_controls': list(gov.required_controls),
            'data_sensitivity_floor': gov.data_sensitivity_floor, 'sources': list(gov.sources)}


def apply_review_schedule(org, gov):
    """Write the governance review date (118.14) to the latest assessment's
    `next_review_on`. It only ever brings the date forward (a new regulation,
    a shorter template interval, an insurance renewal); a later date already
    stored is kept as the reminder. Returns the date written or None."""
    from .models import Assessment
    due = gov.computed_review_due
    if due is None:
        return None
    latest = Assessment.objects.filter(organization=org).order_by('-created_at').first()
    if latest is None or (latest.next_review_on is not None and latest.next_review_on <= due):
        return None
    Assessment.objects.filter(pk=latest.pk).update(next_review_on=due, updated_at=timezone.now())
    return due


def recalculate(org, *, force=False, user=None):
    """Compute and store the customer's score. Returns the ScoreResult (the
    previous one when nothing changed and `force` is off), or None when the
    module is off."""
    if not access.module_enabled():
        return None
    from .adjustments import effective_ai_adjustment
    from .inputs import build_inputs
    from .models import ExternalService, RecalculationRequest, ScoreResult, ScoringConfig
    from .models.config import build_scoring_model
    from .models.history import stored_adjustment_status

    now = timezone.now()
    ctx = {}
    inputs = build_inputs(org, now, context=ctx)
    profile = ctx.get('profile')
    template = profile.industry_template if profile is not None else None
    mode, max_points = effective_ai_adjustment(org)
    config = ScoringConfig.get()
    settings_obj = access.module_settings()
    model = build_scoring_model(template=template, settings_obj=settings_obj, config=config, ai_mode=mode,
                                ai_max=max_points)
    adj = _active_adjustment(org)
    if adj is not None:
        inputs = replace(inputs, adjustment=adj.to_engine())

    from .scoring import inputs_fingerprint
    fingerprint = inputs_fingerprint(inputs)
    last = ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk').first()
    if (not force and last is not None and last.inputs_hash == fingerprint
            and last.config_revision == config.revision and last.model_version == model.version
            and (last.adjustment_id == (adj.pk if adj else None))
            and (now - last.computed_at).total_seconds() < 86400):
        RecalculationRequest.objects.filter(organization=org).delete()
        return last

    result = compute(inputs, model, explain=True)
    breakdown = explain(result)
    gov = ctx.get('governance')
    if gov is not None:
        breakdown = dict(breakdown, governance=governance_summary(gov))
    # 118.20: the threat scenarios are evaluated here, from this result, and
    # stored with it, so pages never run the scenario model.
    from .scoring import scenarios as scenario_model
    breakdown = dict(breakdown, scenarios=scenario_model.payload(result, model))
    with transaction.atomic():
        if gov is not None:
            apply_review_schedule(org, gov)
        if adj is not None:
            status = stored_adjustment_status(result.adjustment_status, adj.decision)
            if result.adjustment_status == C.ADJ_STATUS_STALE:
                status = 'stale'
            if status and status != adj.status:
                type(adj).objects.filter(pk=adj.pk).update(status=status, updated_at=now)
        row = ScoreResult.from_engine(org, result, config_revision=config.revision,
                                      adjustment=adj, breakdown=breakdown)
        row.created_by = user
        row.updated_by = user
        row.save()
        store_engine_data(org, row, result)  # 118.21
        for svc in ctx.get('services', []):
            why = service_explanation(result, breakdown, svc, settings_obj)
            detail = dict(svc.detail or {})
            detail['score'] = why
            ExternalService.objects.filter(pk=svc.pk).update(
                risk_score=why['residual'], risk_scored_at=now, risk_model_version=result.model_version,
                detail=detail)
        RecalculationRequest.objects.filter(organization=org, requested_at__lte=now).delete()
    # The engine result keeps its exact inputs and model: snapshots (118.18)
    # store them so the assessment can be reproduced. Not a database field.
    row.engine_result = result
    return row


def store_engine_data(org, row, result):
    """118.21: keep the exact engine inputs and model of the customer's
    latest result (the what-if planner re-runs the engine on them). Older
    rows of the customer are removed; snapshots keep their own copy."""
    from . import snapshot_codec
    from .models import ScoreEngineData
    data = snapshot_codec.engine_payload(result)
    ScoreEngineData.objects.create(organization=org, result=row, format=data['format'], inputs=data['inputs'],
                                   model=data['model'], inputs_hash=data['inputs_hash'])
    ScoreEngineData.objects.filter(organization=org).exclude(result=row).delete()


def _small(org):
    from .models import ControlAssessment, ExternalService
    return (ExternalService.objects.filter(organization=org, is_archived=False).count() <= INLINE_MAX_SERVICES
            and ControlAssessment.objects.filter(organization=org).count() <= INLINE_MAX_ROWS)


def request(org, reason='', user=None, inline=None):
    """Queue a recalculation after a change. For a small customer the score
    is recalculated once the save has committed (a failure leaves the request
    queued for the background command); `inline=False` only queues."""
    if not access.module_enabled():
        return None
    from .models import RecalculationRequest
    now = timezone.now()
    req, created = RecalculationRequest.objects.get_or_create(
        organization=org, defaults={'requested_at': now, 'reason': reason[:255], 'created_by': user,
                                    'updated_by': user})
    if not created:
        RecalculationRequest.objects.filter(pk=req.pk).update(requested_at=now, reason=reason[:255],
                                                              updated_by=user, updated_at=now)
    if inline is None:
        inline = _small(org)
    if inline:
        def run():
            try:
                recalculate(org, force=True, user=user)
            except Exception as exc:  # the background command retries
                log.exception('threat score recalculation failed for %s', org.pk)
                RecalculationRequest.objects.filter(organization=org).update(last_error=str(exc)[:500])
        transaction.on_commit(run)
    return req


def process_queue(limit=None, *, stdout=None):
    """Recalculate queued customers, oldest first. Does nothing while the
    module or the "Automated scoring" switch is off."""
    if not access.feature_enabled('automated_scoring_enabled'):
        return 0
    from .models import RecalculationRequest
    qs = RecalculationRequest.objects.select_related('organization').order_by('requested_at')
    if limit:
        qs = qs[:limit]
    done = 0
    for req in list(qs):
        try:
            recalculate(req.organization, force=True)
            done += 1
        except Exception as exc:
            log.exception('threat score recalculation failed for %s', req.organization_id)
            RecalculationRequest.objects.filter(pk=req.pk).update(
                attempts=req.attempts + 1, last_error=str(exc)[:500])
            if stdout is not None:
                stdout.write(f'{req.organization}: failed ({exc})')
    return done
