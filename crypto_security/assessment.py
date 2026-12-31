"""Applies a policy profile to stored records (158). Reads only."""
from __future__ import annotations

import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

from django.utils import timezone

from .engine.policy import evaluate, load_profile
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


def _verdict(record, chosen, now):
    seen = record.current
    if seen is None:
        return {'outcome': 'unknown', 'reason': REASONS['no_evidence']}
    if record.conflicting:
        return {'outcome': 'unknown', 'reason': REASONS['conflict']}
    result = evaluate(chosen, normalize(record.algorithm_name), record.purpose, seen.state,
                      timezone.localdate(now), fresh=seen.fresh_until > now)
    return {'outcome': result.outcome, 'reason': REASONS[result.reason], 'rule': result.rule_id,
            'next_status': dict(OUTCOMES).get(result.next_status, ''), 'next_date': result.next_date,
            'planned': result.planned}


def assess(records, key=DEFAULT_PROFILE, now=None):
    """{record pk: verdict}. Load records with select_related('current')."""
    now, chosen, labels = now or timezone.now(), profile(key), dict(OUTCOMES)
    found = {record.pk: _verdict(record, chosen, now) for record in records}
    for verdict in found.values():
        verdict['label'] = labels[verdict['outcome']]
    return found


def summary(organization, key=DEFAULT_PROFILE):
    rows = CryptoRecord.objects.filter(organization=organization, retired_at=None).select_related('current')
    counts = Counter(v['outcome'] for v in assess(rows.iterator(chunk_size=500), key).values())
    return [{'key': k, 'label': label, 'count': counts.get(k, 0)} for k, label in OUTCOMES]
