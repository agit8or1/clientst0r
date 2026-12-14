"""Running the adapters for one customer (118.24).

`apply` is the one writer for adapter values:

* every value becomes an `Observation` (append-only; the previous live
  observation of the same control row and adapter is superseded, never
  deleted). An unchanged value adds nothing, so a run every few hours does not
  grow the history;
* the control row is written only when nobody has answered it, or when an
  earlier pre-fill wrote it and no person has touched or confirmed it since.
  A synced value of one adapter is never replaced by a documentation value of
  another. A person's answer is always kept: the observation is stored next to
  it and `conflicts.detect` compares the two;
* a disconnected or stale source keeps `source_connected=False` on the row and
  an expired `fresh_until` on its observation, so the engine reads the control
  as stale, never healthy (scenario 6), and the last successful sync time is
  kept on the observation.

`run_customer` runs every registered adapter (each in its own savepoint, so
one failing source never blocks the others), stores an `AdapterRun` per
adapter with its source lines, detects conflicts and queues a recalculation
when anything changed. It is called by `manage.py threat_exposure_adapters`
(scheduler; module and "Integration adapters" switch on) and by the
"Refresh from integrations" button.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from .. import access, audit
from ..coverage import capture

log = logging.getLogger(__name__)

EDIT_PERM = 'threat_edit_assessments'
SWITCH = 'integration_adapters_enabled'
CANDIDATE_ADAPTER = 'endpoint_candidates'  # 118.8 finding candidates: never evidence, never conflicts
DEFAULT_FRESH_DAYS = {'integration': 7, 'clientst0r_record': 365}


def owner_key(row):
    """The adapter that last wrote this row, '' when unknown."""
    d = row.detail or {}
    key = (d.get('adapter') or {}).get('key') if isinstance(d.get('adapter'), dict) else ''
    if not key and isinstance(d.get('prefill'), dict):
        key = d['prefill'].get('adapter') or ''
    return key or ''


def prefill_owned(row):
    """True when no person has answered the row: never answered, or written by
    a pre-fill (any stage B pre-fill tag) and not confirmed since."""
    if row.pk is None or (row.state == 'unknown' and row.provenance == 'unknown'):
        return True
    if row.confirmed_at is not None or row.provenance not in ('integration_observed', 'manual'):
        return False
    d = row.detail or {}
    return bool(d.get('prefill')) or d.get('source') == 'prefill'


def may_write(row, adapter_key, provenance):
    if not prefill_owned(row):
        return False
    prev = owner_key(row) if row.pk else ''
    if prev and prev != adapter_key and row.provenance == 'integration_observed' \
            and provenance != 'integration_observed':
        return False  # synced data wins over documentation of another source
    return True


def _payload(p):
    payload = dict(p.raw_payload)
    payload.update({'coverage': [p.values.get('coverage_numerator'), p.values.get('coverage_denominator')],
                    'enforcement': p.values.get('enforcement') or '',
                    'protection_states': list(p.values.get('protection_states') or []),
                    'source_connected': p.values.get('source_connected'),
                    'sources': p.sources})
    return capture._jsonable(payload)


def apply(org, adapter_key, proposals, *, now=None, user=None):
    """Write one adapter's proposals. Returns counts."""
    from ..models import ControlDefinition, Observation
    now = now or timezone.now()
    defs = {d.key: d for d in ControlDefinition.objects.filter(key__in={p.control_key for p in proposals},
                                                                is_active=True)}
    summary = {'proposals': len(proposals), 'updated': 0, 'kept': 0, 'observations': 0, 'missing_controls': []}
    for p in proposals:
        control = defs.get(p.control_key)
        if control is None:
            summary['missing_controls'].append(p.control_key)
            continue
        row = capture.get_row(org, control, p.scope, create=True)
        state = p.values.get('state', 'unknown')
        last = None
        if row.pk is not None:
            last = (Observation.objects.filter(organization=org, control=control, control_assessment=row,
                                               adapter_key=adapter_key, superseded_by__isnull=True)
                    .order_by('-observed_at', '-pk').first())
        observed = p.values.get('observed_at')
        if observed is None:
            # Documentation without a time of its own: keep the time this state was first seen.
            observed = last.observed_at if last is not None and last.normalized_status == state else now
        values = dict(p.values, observed_at=observed)
        days = values.get('freshness_limit_days') or DEFAULT_FRESH_DAYS.get(p.observation_source, 7)
        if p.provenance == 'integration_observed' and observed + timedelta(days=int(days)) <= now:
            # The source has not synced within its freshness period: stale, never healthy.
            values['source_connected'] = False
            p = replace(p, values=values)
        if may_write(row, adapter_key, p.provenance):
            before = {} if row.pk is None else capture._snapshot(row)
            for name in capture.PREFILL_FIELDS:
                if name in values:
                    setattr(row, name, values[name])
            if p.provenance != 'integration_observed':
                row.source_connected = None
            row.set_provenance(p.provenance, p.sources)
            detail = dict(row.detail or {})
            detail.update(p.detail)
            if not detail.get('prefill'):
                detail['prefill'] = {'adapter': adapter_key, 'at': now.isoformat(), 'note': p.note[:500]}
            detail['adapter'] = {'key': adapter_key, 'at': now.isoformat()}
            row.detail = detail
            if row.pk is None:
                row.created_by = user
            row.updated_by = user
            row.clean()
            row.save()
            if audit.diff(before, capture._snapshot(row)):
                summary['updated'] += 1
        else:
            summary['kept'] += 1
        payload = _payload(p)
        if last is not None and last.normalized_status == state and last.raw_payload == payload \
                and last.observed_at == observed:
            continue
        obs = Observation.objects.create(
            organization=org, control=control, control_assessment=row, asset=row.asset,
            external_service=row.external_service, source=p.observation_source, adapter_key=adapter_key,
            observed_at=observed, last_sync_at=p.last_sync_at, raw_status=(p.note or state)[:120],
            raw_payload=payload, normalized_status=state,
            confidence=int(round(100 * float(values.get('evidence_confidence') or 0.7))),
            is_confirmed=False, fresh_until=observed + timedelta(days=int(days)),
            evidence_reference=';'.join(f'{s.get("type")}:{s.get("id")}' for s in p.sources)[:500],
            note=p.note[:2000], created_by=user, updated_by=user)
        capture._supersede(obs)
        summary['observations'] += 1
    return summary


def _jsonable_sources(lines):
    out = []
    for line in lines or []:
        at = line.get('at')
        out.append({'name': str(line.get('name', ''))[:200], 'at': at.isoformat() if at else None,
                    'connected': bool(line.get('connected')), 'stale': bool(line.get('stale')),
                    'note': str(line.get('note') or '')[:200]})
    return out


def run_customer(org, *, now=None, user=None, request=None, keys=None):
    """Run the adapters for one customer. Returns {adapter_key: summary,
    'conflicts': {...}}. A user (the refresh button) needs
    threat_edit_assessments; the background job passes none."""
    from ..models import AdapterRun
    from . import available, conflicts
    if user is not None and not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Refreshing from integrations needs the "Edit assessments" permission.')
    now = now or timezone.now()
    results = {}
    changed = False
    for adapter in available():
        if keys and adapter.key not in keys:
            continue
        summary = {'proposals': 0, 'updated': 0, 'kept': 0, 'observations': 0}
        error = ''
        try:
            with transaction.atomic():
                proposals = adapter.observe(org, now) or []
                summary = apply(org, adapter.key, proposals, now=now, user=user)
                sources = _jsonable_sources(adapter.sources(org, now))
        except Exception as exc:  # one broken source never blocks the others
            log.exception('threat adapter %s failed for customer %s', adapter.key, org.pk)
            error = f'{type(exc).__name__}: {exc}'[:500]
            sources = []
        AdapterRun.objects.update_or_create(
            organization=org, adapter_key=adapter.key,
            defaults={'ran_at': now, 'ok': not error, 'error': error, 'sources': sources,
                      'proposals': summary.get('proposals', 0), 'updated': summary.get('updated', 0),
                      'kept': summary.get('kept', 0), 'observations': summary.get('observations', 0),
                      'updated_by': user})
        changed = changed or bool(summary.get('updated') or summary.get('observations'))
        results[adapter.key] = dict(summary, error=error)
    found = conflicts.detect(org, now=now)
    results['conflicts'] = found
    if changed or found['opened'] or found['cleared']:
        audit.record(user, 'update', org,
                     'Integration adapters: ' + ', '.join(
                         f'{k} {v["updated"]} written / {v["observations"]} observed'
                         for k, v in results.items() if k != 'conflicts' and (v['updated'] or v['observations']))
                     + f'; conflicts opened {found["opened"]}, cleared {found["cleared"]}',
                     event='threat_adapters_run', organization=org, request=request,
                     extra={'adapters': {k: v for k, v in results.items() if k != 'conflicts'},
                            'conflicts': found})
        from .. import recalc
        recalc.request(org, 'integration observations changed', user, inline=False if user is None else None)
    return results


def run_all(*, now=None, stdout=None, org_ids=None):
    """The scheduled job: every active customer, while the module and the
    "Integration adapters" switch are on. Returns the number of customers run."""
    from core.models import Organization
    if not access.feature_enabled(SWITCH):
        return 0
    qs = Organization.objects.filter(is_active=True).order_by('pk')
    if org_ids:
        qs = qs.filter(pk__in=org_ids)
    n = 0
    for org in qs.iterator():
        run_customer(org, now=now)
        n += 1
    if stdout is not None:
        stdout.write(f'{n} customer(s) read from stored integration data.')
    return n
