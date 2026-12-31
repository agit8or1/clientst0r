"""The single writer of the cryptographic inventory (158).

    store(organization, facts, source=..., source_ref='', now=None) -> Outcome

Each fact is checked against the authorization registry immediately before it
is written, so a revocation between two facts stops the rest.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import vocab
from .authorization import decide
from .engine.taxonomy import normalize
from .models import CryptoRecord, Observation

FRESH_DAYS = {'import': 90, 'cbom': 90, 'manual': 180, 'vendor': 180}
DEFAULT_FRESH_DAYS = 7
MAX_FUTURE = timedelta(minutes=10)
MAX_CONFIDENCE = {'manual': 'medium', 'vendor': 'medium', 'import': 'high', 'cbom': 'high'}
_STATES = frozenset(k for k, _l in vocab.EVIDENCE_STATES)
_PURPOSES = frozenset(k for k, _l in vocab.PURPOSES)


@dataclass(frozen=True)
class Fact:
    category: str
    algorithm: str
    purpose: str = 'unknown'
    state: str = 'unknown'
    confidence: str = 'unknown'
    asset: object = None
    component: str = ''
    component_version: str = ''
    vendor: str = ''
    protocol: str = ''
    protocol_version: str = ''
    source_record: str = ''
    data_class: str = ''
    observed_at: object = None


@dataclass
class Outcome:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    refused: Counter = field(default_factory=Counter)


def fingerprint(fact, algorithm):
    """Identity of a use. The component version is left out: an upgrade is the
    same use with new evidence, not a second one."""
    parts = [fact.asset.pk if fact.asset else None, fact.category, fact.component.strip().lower(),
             fact.protocol.strip().lower(), fact.protocol_version.strip().lower(), fact.purpose,
             algorithm.key or algorithm.original.lower(), algorithm.parameter]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _cap(source, confidence):
    """A statement never counts as more certain than its kind of source allows."""
    rank = vocab.CONFIDENCE_RANK
    confidence = confidence if confidence in rank else 'unknown'
    limit = MAX_CONFIDENCE.get(source, 'confirmed')
    return confidence if rank[confidence] <= rank[limit] else limit


def _attested(source, state):
    """People and vendors attest; they don't observe."""
    if source == 'vendor':
        return 'vendor_attested'
    return 'manual_attested' if source == 'manual' and state == 'observed' else state


def problem_with(fact, now):
    if not str(fact.algorithm or '').strip():
        return 'algorithm_missing'
    if fact.state not in _STATES or fact.purpose not in _PURPOSES:
        return 'unknown_value'
    if fact.observed_at is not None and (timezone.is_naive(fact.observed_at) or fact.observed_at > now + MAX_FUTURE):
        return 'wrong_date'
    return ''


def store(organization, facts, *, source, source_ref='', now=None) -> Outcome:
    now = now or timezone.now()
    outcome = Outcome()
    for fact in facts:
        problem = problem_with(fact, now)
        if problem:
            outcome.refused[problem] += 1
            continue
        with transaction.atomic():
            decision = decide(organization.pk, source, fact.category, asset=fact.asset, source_ref=source_ref,
                              data_class=fact.data_class)
            if not decision:
                outcome.refused[decision.reason] += 1
                continue
            result = _write(organization, fact, source, source_ref, decision.authorization_id, now)
        setattr(outcome, result, getattr(outcome, result) + 1)
    return outcome


def _record(organization, fact, algorithm, seen):
    defaults = {
        'asset': fact.asset, 'asset_name': (fact.asset.name if fact.asset else '')[:255], 'category': fact.category,
        'component': fact.component[:255], 'component_version': fact.component_version[:100],
        'vendor': fact.vendor[:200], 'protocol': fact.protocol[:60], 'protocol_version': fact.protocol_version[:40],
        'purpose': fact.purpose, 'algorithm_key': algorithm.key, 'algorithm_name': algorithm.original[:200],
        'parameter': algorithm.parameter[:60], 'first_seen_at': seen, 'last_seen_at': seen}
    record, created = CryptoRecord.objects.get_or_create(
        organization=organization, fingerprint=fingerprint(fact, algorithm), defaults=defaults)
    return CryptoRecord.objects.select_for_update().get(pk=record.pk), created


def _write(organization, fact, source, source_ref, authorization_id, now):
    seen = fact.observed_at or now
    record, created = _record(organization, fact, normalize(fact.algorithm), seen)
    state, confidence = _attested(source, fact.state), _cap(source, fact.confidence)
    # What people wrote down ages like a manual entry, wherever it is kept.
    fresh_days = FRESH_DAYS.get('manual' if state == 'manual_attested' else source, DEFAULT_FRESH_DAYS)
    fresh_until = seen + timedelta(days=fresh_days)
    last = record.observations.filter(source=source, source_ref=source_ref).first()
    if last and seen < last.last_seen_at:
        return 'unchanged'     # an older export never replaces newer evidence
    if last and (last.state, last.confidence) == (state, confidence):
        Observation.objects.filter(pk=last.pk).update(last_seen_at=seen, fresh_until=fresh_until,
                                                      authorization_id=authorization_id)
        result = 'unchanged'
    else:
        Observation.objects.create(
            record=record, authorization_id=authorization_id, source=source, source_ref=source_ref,
            source_record=fact.source_record[:200], state=state, confidence=confidence, observed_at=seen,
            last_seen_at=seen, fresh_until=fresh_until)
        result = 'updated'
    if fact.component_version:
        record.component_version = fact.component_version[:100]
    record.last_seen_at, record.retired_at = max(record.last_seen_at, seen), None
    reconcile(record, now)
    return 'created' if created else result


def latest_per_source(record):
    rows = {}
    for row in record.observations.all():      # newest first
        rows.setdefault((row.source, row.source_ref), row)
    return list(rows.values())


def reconcile(record, now=None):
    """Pick the evidence to show and flag disagreement; nothing is discarded.
    Fresh beats stale, then confidence, then the newest."""
    now = now or timezone.now()
    rows = latest_per_source(record)
    rows.sort(key=lambda r: (r.fresh_until > now, vocab.CONFIDENCE_RANK[r.confidence], r.last_seen_at),
              reverse=True)
    fresh = [r for r in rows if r.fresh_until > now]
    active = {r.state in vocab.IN_FORCE_STATES for r in fresh
              if r.state in vocab.IN_FORCE_STATES | vocab.INACTIVE_STATES}
    record.current = rows[0] if rows else None
    record.conflicting = len(active) > 1
    record.save()
