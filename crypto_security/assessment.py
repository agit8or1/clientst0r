"""Applies a policy profile to stored records (158). Reads only."""
from __future__ import annotations

from collections import Counter

from django.utils import timezone

from .engine.policy import Result, evaluate
from .engine.taxonomy import normalize
from .models import CryptoRecord

OUTCOMES = (('disallowed', 'Not allowed'), ('deprecated', 'Being phased out'), ('unknown', 'Unknown'),
            ('compliant', 'Meets the policy'), ('not_in_use', 'Not in use'))
REASONS = {
    'rule': 'A rule of the profile names it.', 'inactive': 'The latest evidence says it is not in use.',
    'not_recognized': 'The name is not recognized.', 'no_rule': 'The profile has no rule for it.',
    'key_size_missing': 'The key size is not known.', 'not_shown_in_use': 'Nothing shows that it is in use.',
    'stale_evidence': 'The evidence is too old.', 'not_in_use_then': 'It was not in use when it was last seen, and that is long ago.', 'no_evidence': 'There is no evidence.',
    'conflict': 'The sources disagree.',
}


def judge(record, chosen, now):
    """The policy Result for one record loaded with its `current` evidence."""
    seen = record.current
    if seen is None or record.conflicting:
        return Result('unknown', 'conflict' if seen else 'no_evidence')
    return evaluate(chosen, normalize(record.algorithm_name), record.purpose, seen.state, timezone.localdate(now),
                    fresh=seen.fresh_until > now)


def results(records, chosen, now=None):
    """[(record, Result)] against the Profile `chosen`."""
    now = now or timezone.now()
    return [(record, judge(record, chosen, now)) for record in records]


def assess(records, chosen, now=None):
    """{record pk: what a page shows}"""
    labels = dict(OUTCOMES)
    return {record.pk: {
        'outcome': result.outcome, 'label': labels[result.outcome], 'reason': REASONS[result.reason],
        'next_status': labels.get(result.next_status, ''), 'next_date': result.next_date, 'planned': result.planned,
    } for record, result in results(records, chosen, now)}


def summary(organization, chosen):
    rows = CryptoRecord.objects.filter(organization=organization, retired_at=None).select_related('current')
    counts = Counter(result.outcome for _record, result in results(rows, chosen))
    return [{'key': k, 'label': label, 'count': counts.get(k, 0)} for k, label in OUTCOMES]
