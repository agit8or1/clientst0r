"""Explainable risk classes (158). Pure: data in, result out.

    classify(verdict, context, weights, on) -> Risk

The policy result sets the class; business factors can raise it, never lower
it. `critical` needs a policy that does not allow the algorithm today. A
class says how urgent the work is under that policy. It is not a measured
probability of an attack, and nothing here estimates cryptanalytic strength.
Too little information stays `unknown`, whatever the factors say.
"""
from __future__ import annotations

from dataclasses import dataclass

CLASSES = (('critical', 'Critical'), ('high', 'High'), ('medium', 'Medium'), ('low', 'Low'), ('unknown', 'Unknown'),
           ('informational', 'Informational'), ('compliant', 'Compliant'), ('exception', 'Exception'))
RANK = {key: len(CLASSES) - n for n, (key, _label) in enumerate(CLASSES)}
BASE = {'disallowed': ('high', 60), 'deprecated': ('medium', 40), 'unknown': ('unknown', 30),
        'not_in_use': ('informational', 0)}
CRITICAL_FROM, HIGH_FROM = 90, 65

LIFETIMES = (('lt1', 'Less than 1 year'), ('1_3', '1 to 3 years'), ('3_5', '3 to 5 years'), ('5_10', '5 to 10 years'),
             ('10_20', '10 to 20 years'), ('gt20', 'More than 20 years'), ('indefinite', 'Indefinite'),
             ('unknown', 'Unknown'))
LONG_LIVED = frozenset({'5_10', '10_20', 'gt20', 'indefinite'})
SENSITIVE = frozenset({'restricted', 'highly_restricted', 'regulated', 'long_term'})
EXPOSURES = (('internet', 'Reachable from the internet'), ('internal', 'Internal only'), ('unknown', 'Unknown'))
CRITICALITIES = (('critical', 'Critical'), ('high', 'High'), ('normal', 'Normal'), ('low', 'Low'),
                 ('unknown', 'Unknown'))
FACTORS = (
    ('internet', 'Reachable from the internet', 20), ('critical_service', 'Critical business service', 20),
    ('important_service', 'Important business service', 10), ('sensitive_data', 'Sensitive or regulated data', 10),
    ('long_lived_data', 'Data that must stay confidential for 5 years or more', 15),
    ('trust', 'Other systems rely on it for trust or sign-in', 15), ('many_assets', 'Ten or more assets', 5),
    ('deadline_near', 'The policy changes within 12 months', 25), ('no_fix', 'No supported fix is known', 5),
)
DEFAULT_WEIGHTS = {key: points for key, _label, points in FACTORS}
LABELS = {key: label for key, label, _points in FACTORS}
MAX_WEIGHT = 50


@dataclass(frozen=True)
class Context:
    exposure: str = 'unknown'
    criticality: str = 'unknown'
    data_class: str = ''
    lifetime: str = 'unknown'
    trust: bool = False
    no_fix: bool = False
    assets: int = 0


@dataclass(frozen=True)
class Risk:
    level: str
    points: int
    factors: tuple          # ((label, points), ...)
    missing: tuple          # business facts nobody has stated


def check_weights(weights):
    """The weights, or ValueError. Every factor needs a value from 0 to 50."""
    if not isinstance(weights, dict) or set(weights) != set(DEFAULT_WEIGHTS):
        raise ValueError('Give every factor a value.')
    if any(type(v) is not int or not 0 <= v <= MAX_WEIGHT for v in weights.values()):
        raise ValueError(f'A value is a whole number from 0 to {MAX_WEIGHT}.')
    return weights


def _applying(verdict, context, purpose, on):
    near = verdict.next_date is not None and (verdict.next_date - on).days <= 365
    checks = {
        'internet': context.exposure == 'internet', 'critical_service': context.criticality == 'critical',
        'important_service': context.criticality == 'high', 'sensitive_data': context.data_class in SENSITIVE,
        # Recorded traffic can be read later; a signature can't be forged in the past.
        'long_lived_data': context.lifetime in LONG_LIVED and purpose == 'key_establishment',
        'trust': context.trust or purpose == 'certificate', 'many_assets': context.assets >= 10,
        'deadline_near': near, 'no_fix': context.no_fix,
    }
    return [key for key, applies in checks.items() if applies]


def _missing(context):
    facts = (('exposure', 'Whether it is reachable from the internet'), ('criticality', 'How important it is'),
             ('lifetime', 'How long the data must stay confidential'))
    return tuple(label for name, label in facts if getattr(context, name) == 'unknown')


def _start(verdict):
    if verdict.outcome == 'compliant':
        return ('low', 20) if verdict.next_date else ('compliant', 0)
    return BASE[verdict.outcome]


def _raise(level, points, outcome):
    if outcome == 'disallowed' and points >= CRITICAL_FROM:
        return 'critical'
    if outcome in ('disallowed', 'deprecated') and points >= HIGH_FROM:
        return 'high'
    if level == 'low' and points >= HIGH_FROM:
        return 'medium'
    return level


def classify(verdict, context, purpose, on, weights=None) -> Risk:
    weights = weights or DEFAULT_WEIGHTS
    level, points = _start(verdict)
    if level in ('compliant', 'informational'):
        return Risk(level, 0, (), ())
    factors = tuple((LABELS[key], weights[key]) for key in _applying(verdict, context, purpose, on) if weights[key])
    points = min(100, points + sum(value for _label, value in factors))
    return Risk(_raise(level, points, verdict.outcome), points, factors, _missing(context))


def worst(levels):
    return max(levels, key=lambda level: RANK[level], default='compliant')
