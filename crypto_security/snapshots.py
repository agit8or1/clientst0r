"""Snapshots of a customer's inventory and what changed between two of them (158).

    assess(organization, now=None, user=None)   assessment, then a snapshot of its result
    compare(old, new)                           records added, removed and changed

A snapshot holds results and names, never evidence details. Unchanged content
is stored once, so a daily snapshot costs a few hundred bytes.
"""
from __future__ import annotations

import hashlib
import json

from django.db import transaction
from django.utils import timezone

from . import assessment, findings, policies, readiness, remediation, vocab
from .models import CryptoRecord, Snapshot, SnapshotContent

FIELDS = ('record', 'asset', 'component', 'purpose', 'algorithm', 'state', 'outcome')
COMPARED = ('state', 'outcome')
LABELS = {'purpose': dict(vocab.PURPOSES), 'state': dict(vocab.EVIDENCE_STATES), 'outcome': dict(assessment.OUTCOMES)}


def _rows(organization, profile, now):
    records = CryptoRecord.objects.filter(organization=organization, retired_at=None).select_related('current')
    return [[record.pk, record.asset_name, record.component, record.purpose, record.algorithm_name,
             record.current.state if record.current else 'unknown', result.outcome]
            for record, result in assessment.results(records.order_by('pk'), profile, now)]


def _figures(organization, now):
    report = readiness.report(organization, now)
    return {'metrics': report['metrics'], 'coverage': report['coverage'], 'compliance': report['compliance'],
            'findings': {row['key']: row['all'] for row in findings.exposure(organization)}}


def take(organization, now=None, user=None):
    now, profile = now or timezone.now(), policies.profile_for(organization)
    rows = _rows(organization, profile, now)
    digest = hashlib.sha256(json.dumps(rows).encode()).hexdigest()
    with transaction.atomic():
        content, _new = SnapshotContent.objects.get_or_create(organization=organization, sha256=digest,
                                                              defaults={'rows': rows})
        return Snapshot.objects.create(
            organization=organization, content=content, taken_at=now, taken_by=user, profile_key=profile.key,
            profile_title=profile.title, profile_version=profile.version, figures=_figures(organization, now))


def assess(organization, now=None, user=None):
    now = now or timezone.now()
    outcome = findings.refresh(organization, now)
    remediation.follow_tickets(organization)
    take(organization, now, user)
    return outcome


# --- comparing ---------------------------------------------------------------------

def _named(row):
    shown = dict(zip(FIELDS, row, strict=True))
    for field, labels in LABELS.items():
        shown[field] = labels.get(shown[field], shown[field])
    return shown


def _by_record(snapshot):
    return {row[0]: row for row in snapshot.content.rows}


def _change(old, new):
    before, after = _named(old), _named(new)
    return {**after, 'changes': [(before[field], after[field]) for field in COMPARED if before[field] != after[field]]}


def compare(old, new):
    before, after = _by_record(old), _by_record(new)
    changed = [_change(before[pk], after[pk]) for pk in sorted(before.keys() & after.keys())]
    return {'added': [_named(after[pk]) for pk in sorted(after.keys() - before.keys())],
            'removed': [_named(before[pk]) for pk in sorted(before.keys() - after.keys())],
            'changed': [row for row in changed if row['changes']],
            'policy_changed': (old.profile_key, old.profile_version) != (new.profile_key, new.profile_version)}
