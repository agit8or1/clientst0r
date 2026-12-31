"""The single writer of the cryptographic inventory (158).

    store(organization, facts, source=..., source_ref='', now=None) -> Outcome

Facts are written in blocks. The authorizations are read again for every
block, so a revocation or the emergency stop holds from the next block on.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import islice

from django.db import transaction
from django.utils import timezone

from . import vocab
from .authorization import Gate
from .engine.taxonomy import normalize
from .models import CryptoRecord, Observation

FRESH_DAYS = {'import': 90, 'cbom': 90, 'manual': 180, 'vendor': 180}
DEFAULT_FRESH_DAYS = 7
MAX_FUTURE = timedelta(minutes=10)
MAX_CONFIDENCE = {'manual': 'medium', 'vendor': 'medium', 'import': 'high', 'cbom': 'high'}
BLOCK = 100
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
    outcome, now, facts = Outcome(), now or timezone.now(), iter(facts)
    while block := list(islice(facts, BLOCK)):
        with transaction.atomic():
            _Block(organization, source, source_ref, now, outcome).run(block)
    return outcome


class _Block:
    """Up to BLOCK facts in one transaction, with the authorizations as they are at its start."""

    def __init__(self, organization, source, source_ref, now, outcome):
        self.org, self.source, self.ref, self.now, self.outcome = organization, source, source_ref, now, outcome
        self.gate = Gate(organization.pk)

    def _reason(self, fact):
        problem = problem_with(fact, self.now)
        if problem:
            return problem, None
        found = self.gate.decide(self.source, fact.category, fact.asset, self.ref, fact.data_class)
        return ('' if found else found.reason), found.authorization_id

    def run(self, facts):
        allowed = []
        for fact in facts:
            reason, authorization_id = self._reason(fact)
            if reason:
                self.outcome.refused[reason] += 1
            else:
                algorithm = normalize(fact.algorithm)
                allowed.append((fact, algorithm, fingerprint(fact, algorithm), authorization_id))
        self.known = {row.fingerprint: row for row in CryptoRecord.objects.select_for_update().filter(
            organization=self.org, fingerprint__in={mark for _f, _a, mark, _id in allowed}).prefetch_related('observations')}
        for row in allowed:
            result = self.write(*row)
            setattr(self.outcome, result, getattr(self.outcome, result) + 1)

    def record(self, fact, algorithm, mark, seen):
        if mark in self.known:
            return self.known[mark], False
        record, created = CryptoRecord.objects.get_or_create(organization=self.org, fingerprint=mark, defaults={
            'asset': fact.asset, 'asset_name': (fact.asset.name if fact.asset else '')[:255], 'category': fact.category,
            'component': fact.component[:255], 'component_version': fact.component_version[:100],
            'vendor': fact.vendor[:200], 'protocol': fact.protocol[:60], 'protocol_version': fact.protocol_version[:40],
            'purpose': fact.purpose, 'algorithm_key': algorithm.key, 'algorithm_name': algorithm.original[:200],
            'parameter': algorithm.parameter[:60], 'first_seen_at': seen, 'last_seen_at': seen})
        if not created:         # someone else stored it a moment ago
            record = CryptoRecord.objects.select_for_update().get(pk=record.pk)
        self.known[mark] = record
        return record, created

    def _observe(self, fact, record, authorization_id, seen, last):
        state, confidence = _attested(self.source, fact.state), _cap(self.source, fact.confidence)
        # What people wrote down ages like a manual entry, wherever it is kept.
        fresh_days = FRESH_DAYS.get('manual' if state == 'manual_attested' else self.source, DEFAULT_FRESH_DAYS)
        fresh_until = seen + timedelta(days=fresh_days)
        if last and (last.state, last.confidence) == (state, confidence):
            last.last_seen_at, last.fresh_until, last.authorization_id = seen, fresh_until, authorization_id
            last.save(update_fields=['last_seen_at', 'fresh_until', 'authorization'])
            return 'unchanged', last
        return 'updated', Observation.objects.create(
            record=record, authorization_id=authorization_id, source=self.source, source_ref=self.ref,
            source_record=fact.source_record[:200], state=state, confidence=confidence, observed_at=seen,
            last_seen_at=seen, fresh_until=fresh_until)

    def write(self, fact, algorithm, mark, authorization_id):
        seen = fact.observed_at or self.now
        record, created = self.record(fact, algorithm, mark, seen)
        rows = [] if created else list(record.observations.all())
        last = next((r for r in rows if (r.source, r.source_ref) == (self.source, self.ref)), None)
        if last and seen < last.last_seen_at:
            return 'unchanged'     # an older export never replaces newer evidence
        result, row = self._observe(fact, record, authorization_id, seen, last)
        rows = sorted({row, *rows}, key=lambda r: (r.last_seen_at, r.pk), reverse=True)
        # The same use can come up again in this block.
        record._prefetched_objects_cache = {'observations': rows}
        if fact.component_version:
            record.component_version = fact.component_version[:100]
        record.last_seen_at, record.retired_at = max(record.last_seen_at, seen), None
        reconcile(record, self.now)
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
