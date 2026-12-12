"""Report sections filled by 118.20 / 118.21 (118.23 provider hook).

Each provider reads stored rows only: the scenarios saved with the customer's
latest ScoreResult (breakdown['scenarios']) and the latest active
RemediationPlan. Nothing here runs the engine or the planner. Customer
reports get business-level text; scope (asset) names and safeguard detail
stay in the internal report."""
from __future__ import annotations

from . import report_builder as rb

LEVELS = {1: 'Very low', 2: 'Low', 3: 'Moderate', 4: 'High', 5: 'Very high'}


def _feature(switch):
    from . import access
    return access.feature_enabled(switch)


def scenarios(org, *, audience):
    from .overview import latest_result
    result = latest_result(org)
    stored = ((result.breakdown or {}).get('scenarios') if result is not None else None) or {}
    items = [s for s in stored.get('items') or () if s.get('applicable', True)]
    if not items:
        return None
    rated = sorted((s for s in items if not s.get('insufficient')), key=lambda s: -(s.get('residual') or 0))
    unrated = [s for s in items if s.get('insufficient')]
    header = ['Scenario', 'Likelihood', 'Impact', 'Residual risk (0-100)']
    rows = [[s.get('title', s.get('key', '')), LEVELS.get(s.get('likelihood_level'), '-'),
             LEVELS.get(s.get('impact_level'), '-'), str(round(s.get('residual') or 0))] for s in rated]
    paragraphs = ['Likelihood and impact are estimated ratings from 1 (very low) to 5 (very high), not probabilities. '
                  'Higher residual risk means more risk.']
    if unrated:
        paragraphs.append('Not enough information yet to rate: ' + ', '.join(s.get('title', s.get('key', ''))
                                                                        for s in unrated) + '.')
    return {'intro': 'How the main threats to the business are rated today, highest residual risk first.',
            'paragraphs': paragraphs, 'header': header, 'rows': rows}


def _plan():
    from .planner import latest_plan
    return latest_plan


def roadmap(org, *, audience):
    if not _feature('remediation_planning_enabled'):
        return None
    plan = _plan()(org)
    if plan is None or not plan.items:
        return None
    rows = [[str(i + 1), str(item.get('label') or item.get('ref') or '')] for i, item in enumerate(plan.items)]
    return {'intro': f'The proposed remediation plan "{plan.name}", in the recommended order.',
            'paragraphs': ['Critical conditions come first, then the steps that remove the most risk per hour of work.'],
            'header': ['Step', 'Recommendation'], 'rows': rows}


def projected(org, *, audience):
    if not _feature('remediation_planning_enabled'):
        return None
    plan = _plan()(org)
    if plan is None:
        return None
    from .overview import band_info

    def label(band):
        return band_info(band)['label']
    projected_text = ('Insufficient data' if plan.projected_insufficient
                      else f'{plan.projected_score} ({label(plan.projected_band)})')
    rows = [['Current risk score', f'{plan.current_score} ({label(plan.current_band)})'
             if plan.current_score is not None else 'Not scored'],
            ['Projected after the plan', projected_text],
            ['Projected reduction', f'{round(plan.reduction or 0, 1)} points']]
    return {'intro': 'A projection of the risk score once the proposed plan is completed. It is an estimate, '
                     'not a measured score.',
            'paragraphs': [], 'header': ['', ''], 'rows': rows}


def register():
    rb.register_provider('scenarios', scenarios)
    rb.register_provider('roadmap', roadmap)
    rb.register_provider('projected', projected)
