"""Deterministic policy evaluation (158). Pure: data in, result out.

    load_profile(data) -> Profile          validates declarative rules, runs nothing
    evaluate(profile, algorithm, purpose, state, on, fresh=True) -> Result

A result is `compliant` only when a rule of the profile names the algorithm
for that purpose, calls it acceptable, and current evidence shows it in force.
No rule, an unrecognized name, a missing key size, stale evidence or a mere
capability gives `unknown`: absence of information is never good news.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .. import vocab
from . import taxonomy

SCHEMA = 1
STATUSES = ('acceptable', 'deprecated', 'disallowed')
KINDS = ('mandatory', 'recommendation', 'organization', 'customer', 'government', 'industry', 'vendor',
         'informational')
PURPOSE_KEYS = frozenset(k for k, _l in vocab.PURPOSES) - {'unknown'}
RULE_KEYS = {'id', 'title', 'match', 'purposes', 'steps', 'action', 'source', 'note'}
MATCH_KEYS = {'keys', 'min_bits', 'max_bits'}
PROFILE_KEYS = {'schema', 'key', 'version', 'title', 'kind', 'applicability', 'reviewed', 'sources', 'rules'}
SOURCE_KEYS = {'title', 'publisher', 'url', 'published', 'read'}
MAX_RULES = 1000
MAX_TEXT = 1000


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Profile:
    key: str
    version: str
    title: str
    kind: str
    applicability: str
    sources: dict
    rules: tuple
    reviewed: str = ''


@dataclass(frozen=True)
class Result:
    outcome: str            # compliant, deprecated, disallowed, unknown, not_in_use
    reason: str
    rule_id: str = ''
    source: str = ''
    next_status: str = ''   # what the rule becomes next, and when
    next_date: date | None = None
    planned: bool = False


def _need(ok, message):
    if not ok:
        raise PolicyError(message)


def _text(value, label):
    _need(isinstance(value, str) and value.strip() and len(value) <= MAX_TEXT, f'{label}: text expected')


def _day(value, label):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise PolicyError(f'{label}: date expected') from None


def _check_source(key, source):
    _need(isinstance(source, dict) and set(source) == SOURCE_KEYS, f'source {key}: wrong fields')
    for field in ('title', 'publisher', 'url'):
        _text(source[field], f'source {key} {field}')
    _need(source['url'].startswith('https://'), f'source {key}: https address expected')
    _day(source['read'], f'source {key} read')
    if source['published'] != '':       # some official pages carry no date
        _day(source['published'], f'source {key} published')


def _check_match(rule_id, match):
    _need(isinstance(match, dict) and set(match) <= MATCH_KEYS and isinstance(match.get('keys'), list)
          and match['keys'], f'{rule_id}: wrong match')
    for key in match['keys']:
        _need(isinstance(key, str) and taxonomy.get(key) is not None, f'{rule_id}: unknown algorithm {key!r}')
    for field in ('min_bits', 'max_bits'):
        _need(field not in match or type(match[field]) is int, f'{rule_id}: {field} must be a number')


def _check_steps(rule_id, steps):
    _need(isinstance(steps, list) and steps, f'{rule_id}: no steps')
    previous = None
    for index, step in enumerate(steps):
        _need(isinstance(step, dict) and set(step) <= {'from', 'status', 'planned'}
              and step.get('status') in STATUSES, f'{rule_id}: wrong step')
        if index == 0:
            _need(step.get('from') is None, f'{rule_id}: the first step has no start date')
            continue
        start = _day(step.get('from'), f'{rule_id} step')
        _need(previous is None or start > previous, f'{rule_id}: steps out of order')
        previous = start


def _check_rule(rule, sources):
    _need(isinstance(rule, dict) and set(rule) <= RULE_KEYS, 'rule: unknown fields')
    for field in ('id', 'title', 'action'):
        _text(rule.get(field), f'rule {field}')
    _need(rule.get('source') in sources, f"{rule['id']}: source missing")
    purposes = rule.get('purposes')
    _need(isinstance(purposes, list) and purposes and all(p in PURPOSE_KEYS for p in purposes),
          f"{rule['id']}: wrong purposes")
    _check_match(rule['id'], rule.get('match'))
    _check_steps(rule['id'], rule.get('steps'))


def load_profile(data) -> Profile:
    _need(isinstance(data, dict) and set(data) == PROFILE_KEYS, 'profile: wrong fields')
    _need(data['schema'] == SCHEMA, 'profile: schema not supported')
    for field in ('key', 'version', 'title', 'applicability'):
        _text(data[field], field)
    _need(data['kind'] in KINDS, 'profile: unknown kind')
    _day(data['reviewed'], 'reviewed')
    _need(isinstance(data['sources'], dict) and data['sources'], 'profile: no sources')
    for key, source in data['sources'].items():
        _check_source(key, source)
    _need(isinstance(data['rules'], list) and 0 < len(data['rules']) <= MAX_RULES, 'profile: wrong rules')
    for rule in data['rules']:
        _check_rule(rule, data['sources'])
    ids = [rule['id'] for rule in data['rules']]
    _need(len(ids) == len(set(ids)), 'profile: a rule id is used twice')
    return Profile(data['key'], data['version'], data['title'], data['kind'], data['applicability'],
                   data['sources'], tuple(data['rules']), data['reviewed'])


def _bits(algorithm):
    return int(algorithm.parameter) if algorithm.parameter.isdigit() else None


def _find(profile, algorithm, purpose):
    """(rule, why not). A rule on key size needs a stated size."""
    size_missing = False
    for rule in profile.rules:
        match = rule['match']
        if algorithm.key not in match['keys'] or purpose not in rule['purposes']:
            continue
        if 'min_bits' in match or 'max_bits' in match:
            bits = _bits(algorithm)
            if bits is None:
                size_missing = True
                continue
            if not match.get('min_bits', 0) <= bits <= match.get('max_bits', bits):
                continue
        return rule, ''
    return None, 'key_size_missing' if size_missing else 'no_rule'


def _step(rule, on):
    """The step in force on a day and the one after it."""
    now, following = rule['steps'][0], None
    for step in rule['steps'][1:]:
        if date.fromisoformat(step['from']) <= on:
            now = step
        else:
            following = step
            break
    return now, following


def evaluate(profile, algorithm, purpose, state, on, fresh=True) -> Result:
    if state in vocab.INACTIVE_STATES:
        return Result('not_in_use', 'inactive' if fresh else 'not_in_use_then')
    if not algorithm.recognized:
        return Result('unknown', 'not_recognized')
    rule, why = _find(profile, algorithm, purpose)
    if rule is None:
        return Result('unknown', why)
    now, following = _step(rule, on)
    ahead = {'rule_id': rule['id'], 'source': rule['source']}
    if following:
        ahead.update(next_status=following['status'], next_date=date.fromisoformat(following['from']),
                     planned=bool(following.get('planned')))
    if state not in vocab.IN_FORCE_STATES:
        return Result('unknown', 'not_shown_in_use', **ahead)
    if not fresh:
        return Result('unknown', 'stale_evidence', **ahead)
    outcome = 'compliant' if now['status'] == 'acceptable' else now['status']
    return Result(outcome, 'rule', **ahead)
