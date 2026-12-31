"""Readiness figures of one customer (158). Reads only.

Every figure is a count with its own total. They are not combined into one
percentage, and what is unknown is shown, never counted as ready.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from django.utils import timezone

from assets.models import Asset

from . import assessment, policies, vendors, vocab
from .engine import readiness as engine
from .engine.taxonomy import get
from .models import CryptoRecord, FindingImpact

PLANS = {'scheduled': 'scheduled', 'in_progress': 'scheduled', 'approved': 'scheduled', 'accepted_risk': 'exception'}
LABELS = dict(engine.STATUSES)
PURPOSE_LABELS = dict(vocab.PURPOSES)


def _plans(organization):
    """{record id: what is planned for it}, from open findings."""
    rows = FindingImpact.objects.filter(finding__organization=organization, cleared_at=None,
                                        finding__status__in=PLANS).values_list('record_id', 'finding__status')
    return {record_id: PLANS[status] for record_id, status in rows}


def _use(record, result, plans, now):
    algorithm, seen = get(record.algorithm_key), record.current
    reliable = seen is not None and not record.conflicting and seen.fresh_until > now
    return engine.Use(algorithm.quantum if algorithm else 'unknown', seen.state if seen else 'unknown', reliable,
                      result.outcome, plans.get(record.pk, ''))


def _places(results, plans, now, directory):
    places, vendor = defaultdict(list), {}
    for record, result in results:
        if record.purpose in engine.PURPOSES:
            key = (record.asset_id, record.asset_name, record.component, record.purpose)
            places[key].append(_use(record, result, plans, now))
            vendor[key] = vendor.get(key) or directory.find(record.vendor, record.component)
    return places, vendor


def _vulnerable(uses):
    return any(use.quantum == 'vulnerable' and use.state in vocab.IN_FORCE_STATES for use in uses)


def _coverage(organization, results, now):
    """Assets with at least one current record, of all active assets."""
    seen = {r.asset_id for r, _result in results if r.asset_id and r.current and r.current.fresh_until > now}
    total = Asset.objects.filter(organization=organization).count()
    return {'covered': len(seen), 'assets': total, 'without': total - len(seen)}


def report(organization, now=None):
    return build(organization, now or timezone.now(), policies.profile_for(organization), vendors.Directory())


def build(organization, now, profile, directory):
    """`report` with the policy and the vendor list given, for whoever goes through many customers."""
    rows = CryptoRecord.objects.filter(organization=organization, retired_at=None).select_related('current')
    results = assessment.results(rows, profile, now)
    places, vendor = _places(results, _plans(organization), now, directory)
    listed = [{'asset_id': key[0], 'asset': key[1], 'component': key[2], 'purpose': PURPOSE_LABELS[key[3]],
               'status': status, 'label': LABELS[status], 'remaining': _vulnerable(uses),
               'vendor': vendor[key]}
              for key, uses in sorted(places.items(), key=lambda item: (item[0][1], item[0][2], item[0][3]))
              for status in [engine.status_of(uses)]]
    counts = Counter(row['status'] for row in listed)
    outcomes = Counter(result.outcome for _record, result in results)
    return {
        'places': listed, 'coverage': _coverage(organization, results, now),
        'metrics': engine.metrics([row['status'] for row in listed], sum(row['remaining'] for row in listed)),
        'statuses': [(label, counts[key]) for key, label in engine.STATUSES],
        'compliance': {'compliant': outcomes['compliant'], 'records': len(results), 'unknown': outcomes['unknown']},
    }
