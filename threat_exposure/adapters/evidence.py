"""Adapter observations as evidence in the engine adapter (118.24).

`inputs.build_inputs` passes one ControlResult per control row; observations
never become results of their own, so nothing is counted twice (the stage B
pre-fills and the adapters write into those same rows). This module only
adjusts a row's result from its observations:

* a row written from synced data (provenance integration observed) whose
  adapter's newest live observation has expired (`fresh_until` passed) or
  reports the source disconnected is passed with `source_connected=False`:
  the engine reads it as stale, never healthy, even before the next adapter
  run rewrites the row (scenario 6);
* a row with an open conflict whose answer is not technician-verified gets
  its evidence confidence capped at CONFLICT_CONFIDENCE, so a disputed answer
  keeps counting but lowers confidence (and can keep the result provisional).
  Its state is never changed.
"""
from __future__ import annotations

from dataclasses import replace

CONFLICT_CONFIDENCE = 0.3


def context(org, as_of):
    """Two queries for the whole customer."""
    from ..models import Observation, ObservationConflict
    from .runner import CANDIDATE_ADAPTER
    conflicted = set(ObservationConflict.objects.filter(organization=org, status='open')
                     .values_list('control_assessment_id', flat=True))
    newest = {}
    rows = (Observation.objects.filter(organization=org, superseded_by__isnull=True,
                                       control_assessment__isnull=False,
                                       control_assessment__provenance='integration_observed')
            .exclude(adapter_key='').exclude(adapter_key=CANDIDATE_ADAPTER)
            .order_by('-observed_at', '-pk')
            .values_list('control_assessment_id', 'adapter_key', 'fresh_until', 'raw_payload'))
    for row_id, adapter, fresh_until, payload in rows:
        newest.setdefault((row_id, adapter), (fresh_until, payload))
        newest.setdefault((row_id, ''), (fresh_until, payload))
    return {'as_of': as_of, 'conflicted': conflicted, 'newest': newest}


def adjust(cr, row, ctx):
    """The ControlResult `cr` of `row`, adjusted from its observations."""
    if ctx is None:
        return cr
    if row.provenance == 'integration_observed' and cr.source_connected is not False:
        from .runner import owner_key
        hit = ctx['newest'].get((row.pk, owner_key(row))) or ctx['newest'].get((row.pk, ''))
        if hit is not None:
            fresh_until, payload = hit
            if (fresh_until is not None and fresh_until <= ctx['as_of']) \
                    or (payload or {}).get('source_connected') is False:
                cr = replace(cr, source_connected=False)
    if row.pk in ctx['conflicted'] and row.provenance != 'technician_verified':
        cr = replace(cr, evidence_confidence=min(float(cr.evidence_confidence), CONFLICT_CONFIDENCE))
    return cr
