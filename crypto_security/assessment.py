"""Applies a policy profile to stored records (158). Reads only."""
from __future__ import annotations

import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

from django.utils import timezone

from .engine.policy import Result, evaluate, load_profile
from .engine.taxonomy import normalize
from .models import CryptoRecord

FOLDER = Path(__file__).resolve().parent / 'standards'
DEFAULT_PROFILE = 'nist'
OUTCOMES = (('disallowed', 'Not allowed'), ('deprecated', 'Being phased out'), ('unknown', 'Unknown'),
            ('compliant', 'Meets the policy'), ('not_in_use', 'Not in use'))
REASONS = {
    'rule': 'A rule of the profile names it.', 'inactive': 'The latest evidence says it is not in use.',
    'not_recognized': 'The name is not recognized.', 'no_rule': 'The profile has no rule for it.',
    'key_size_missing': 'The key size is not known.', 'not_shown_in_use': 'Nothing shows that it is in use.',
    'stale_evidence': 'The evidence is too old.', 'no_evidence': 'There is no evidence.',
    'conflict': 'The sources disagree.',
}


@lru_cache(maxsize=8)
def profile(key=DEFAULT_PROFILE):
    if key not in {'nist', 'usg_joint'}:
        raise ValueError(key)
    return load_profile(json.loads((FOLDER / f'{key}.json').read_text(encoding='utf-8')))


def _result(record, chosen, now):
    seen = record.current
    if seen is None or record.conflicting:
        return Result('unknown', 'conflict' if seen else 'no_evidence')
    return evaluate(chosen, normalize(record.algorithm_name), record.purpose, seen.state, timezone.localdate(now),
                    fresh=seen.fresh_until > now)


def results(records, key=DEFAULT_PROFILE, now=None):
    """[(record, Result)]. Load records with select_related('current')."""
    now, chosen = now or timezone.now(), profile(key)
    return [(record, _result(record, chosen, now)) for record in records]


def assess(records, key=DEFAULT_PROFILE, now=None):
    """{record pk: what a page shows}"""
    labels = dict(OUTCOMES)
    return {record.pk: {
        'outcome': result.outcome, 'label': labels[result.outcome], 'reason': REASONS[result.reason],
        'next_status': labels.get(result.next_status, ''), 'next_date': result.next_date, 'planned': result.planned,
    } for record, result in results(records, key, now)}


def summary(organization, key=DEFAULT_PROFILE):
    rows = CryptoRecord.objects.filter(organization=organization, retired_at=None).select_related('current')
    counts = Counter(result.outcome for _record, result in results(rows, key))
    return [{'key': k, 'label': label, 'count': counts.get(k, 0)} for k, label in OUTCOMES]
