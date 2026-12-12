"""118.27: the optional Threat & Exposure component of the customer health
score (health_score app, Phase 78).

Registered as a signal of the Security dimension and left out altogether
unless the health score configuration's "Include Threat & Exposure" switch
(HealthScoreConfig.include_threat_exposure, off by default) is on and the
Threat & Exposure module is on. It reads the customer's latest stored
ScoreResult only; it never imports or runs the scoring engine.

The two scores run in opposite directions (risk: higher is worse; health:
higher is better), so the value is 100 - final_score. Insufficient data
contributes nothing and is labelled (status unknown, never scored as 0 or
100); a provisional result is scored and labelled provisional; a result
older than STALE_DAYS is stale and not scored. The threat risk score itself
stays independent: nothing here writes to Threat & Exposure.

Who sees it: the signal requires 'threat' (health_score.permissions hides it
from staff without threat_view_scores at the customer, and from the portal).
"""
from __future__ import annotations

from datetime import timedelta

from django.urls import NoReverseMatch, reverse

KEY = 'threat_exposure_risk'
STALE_DAYS = 45
REQUIRES = 'threat'


def component_enabled(config):
    from . import access
    return bool(getattr(config, 'include_threat_exposure', False)) and access.module_enabled()


def _url(org):
    try:
        return reverse('threat_exposure:overview', args=[org.pk])
    except NoReverseMatch:
        return ''


def threat_exposure_risk(ctx):
    from health_score.registry import ref, result, unknown

    from .models import ScoreResult
    row = (ScoreResult.objects.filter(organization=ctx.client).order_by('-computed_at', '-pk')
           .only('pk', 'computed_at', 'final_score', 'band', 'insufficient_data', 'provisional', 'model_version')
           .first())
    if row is None:
        return unknown('No Threat & Exposure assessment is stored yet: insufficient data, left out of the score.',
                       source='Threat & Exposure')
    refs = [ref(row, f'Threat & Exposure result {row.computed_at:%Y-%m-%d}', _url(ctx.client))]
    if row.insufficient_data or row.final_score is None:
        out = unknown('Insufficient data: the Threat & Exposure assessment is not complete enough to score, so it '
                      'contributes nothing (it is neither healthy nor unhealthy).',
                      source='Threat & Exposure', as_of=row.computed_at, refs=refs)
        out['label_note'] = 'Insufficient data'
        return out
    if ctx.now - row.computed_at > timedelta(days=STALE_DAYS):
        return unknown(f'The latest Threat & Exposure result is older than {STALE_DAYS} days and is not scored.',
                       source='Threat & Exposure', status='stale', as_of=row.computed_at, refs=refs)
    value = 100 - int(row.final_score)
    note = 'Provisional' if row.provisional else ''
    text = (f'Threat & Exposure residual risk {row.final_score} of 100 (higher is more risk), counted as health '
            f'{value} (100 minus the risk score).')
    if row.provisional:
        text += ' The risk result is provisional (unconfirmed or incomplete answers).'
    return result(value, ctx.grade(value), row.computed_at, 'Threat & Exposure', refs, text,
                  label_note=note, provisional=bool(row.provisional), risk_score=int(row.final_score))


def register():
    from health_score.registry import signal
    signal('security', KEY, 'Threat & Exposure risk (inverted)', weight=1.0,
           description='Optional (118.27): 100 minus the latest stored Threat & Exposure risk score. Turn it on '
                       'with "Include Threat & Exposure" above; insufficient data contributes nothing.',
           requires=REQUIRES, enabled=component_enabled)(threat_exposure_risk)
