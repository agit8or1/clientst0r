"""Historical snapshots and change tracking (118.18, section 24).

* `take(org, kind)` recalculates the customer (recalc.recalculate, force) and
  stores an immutable AssessmentSnapshot: the scores of that ScoreResult, the
  AI adjustment field by field, and a payload holding the exact engine inputs
  and model (threat_exposure.snapshot_codec, compressed) plus readable
  summaries (control states, findings, assets, evidence, policy). The payload
  also records what changed since the previous snapshot: previous and new
  score, reason, controls changed, findings opened and resolved, assets added
  and removed, evidence changes, model version, policy changes, technician
  and time, and the split of the change into methodology and posture
  (scoring.compare; an AI adjustment turned on or off is methodology).
* `reproduce(snapshot)` computes the stored inputs under the stored model
  again; the result matches the stored scores.
* `comparison(org, period=... | start, end)` compares two snapshots (7 days,
  30 days, 90 days, 6 months, 12 months or a custom range).
* `run_scheduled(now)` takes the daily snapshot of every assessed customer,
  the weekly one on Mondays and the monthly one on the first day of the month
  (each at most once per day); `prune(now)` applies the evidence retention.

Nothing is stored while the module or the "Historical snapshots" switch is
off. Higher score = higher risk: a negative delta is an improvement.
"""
from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from . import access, audit, snapshot_codec
from .scoring import compare, constants as C

log = logging.getLogger(__name__)

SWITCH = 'snapshots_enabled'
PERIODS = (('7d', '7 days', 7), ('30d', '30 days', 30), ('90d', '90 days', 90), ('6m', '6 months', 182),
           ('12m', '12 months', 365))
PERIOD_DAYS = {k: d for k, _l, d in PERIODS}
MANUAL_KINDS = ('manual', 'before_remediation', 'after_remediation', 'qbr', 'incident')
SCHEDULED_KINDS = ('daily', 'weekly', 'monthly')
POLICY_FIELDS = ('category_weights', 'band_thresholds', 'override_rules', 'unknown_mode', 'default_freshness_days',
                 'insufficient_completeness', 'insufficient_confidence', 'provisional_completeness',
                 'provisional_confidence', 'ai_adjustment_mode', 'ai_adjustment_max')
LIST_CAP = 200
CLOSED_FINDING_STATUSES = ('remediated', 'false_positive')


def _direction(d):
    return None if d is None else asdict(d)


def _policy(model, config_revision):
    out = {k: snapshot_codec.encode(getattr(model, k)) for k in POLICY_FIELDS}
    out['config_revision'] = config_revision
    return out


def _controls(result):
    out = {}
    for cat in result.categories:
        for c in cat.controls:
            out[f'{c.control_id}@{c.scope_id or "customer"}'] = c.effective_state
    return out


def build_payload(org, row, result):
    from assets.models import Asset
    from .models import Finding, Observation
    findings = dict(Finding.objects.filter(organization=org).values_list('dedup_key', 'status'))
    obs = Observation.objects.filter(organization=org)
    return {
        'engine': snapshot_codec.engine_payload(result),
        'scores': {'engine_score': row.engine_score, 'final_score': row.final_score, 'inherent': row.inherent_score,
                   'band': row.band, 'insufficient_data': row.insufficient_data,
                   'completeness': float(row.completeness or 0), 'confidence': float(row.confidence or 0),
                   'override_floor': row.override_floor, 'applied_adjustment': row.applied_adjustment,
                   'categories': {c.category: (None if c.residual is None else round(c.residual, 1))
                                  for c in result.categories}},
        'model_version': result.model_version,
        'controls': _controls(result),
        'findings': findings,
        'assets': sorted(Asset.objects.filter(organization=org).values_list('pk', flat=True)),
        'evidence': {'observations': obs.count(), 'last_observation_id': obs.order_by('-pk').values_list(
            'pk', flat=True).first()},
        'policy': _policy(result.model, row.config_revision),
    }


def _asset_names(ids):
    from assets.models import Asset
    return [{'id': pk, 'name': name} for pk, name in
            Asset.objects.filter(pk__in=list(ids)[:LIST_CAP]).values_list('pk', 'name').order_by('name')]


def diff_payloads(old, new):
    """What changed between two payloads (readable parts only)."""
    oc, nc = old.get('controls', {}), new.get('controls', {})
    controls = [{'control': k, 'from': oc.get(k), 'to': nc.get(k)} for k in sorted(set(oc) | set(nc))
                if oc.get(k) != nc.get(k)]
    of, nf = old.get('findings', {}), new.get('findings', {})
    opened = sorted(k for k, s in nf.items() if s not in CLOSED_FINDING_STATUSES
                    and (k not in of or of[k] in CLOSED_FINDING_STATUSES))
    resolved = sorted(k for k, s in of.items() if s not in CLOSED_FINDING_STATUSES
                      and nf.get(k) in CLOSED_FINDING_STATUSES)
    oa, na = set(old.get('assets', [])), set(new.get('assets', []))
    op, np_ = old.get('policy', {}), new.get('policy', {})
    policy = sorted(k for k in set(op) | set(np_) if op.get(k) != np_.get(k))
    oe, ne = old.get('evidence', {}), new.get('evidence', {})
    return {
        'controls_changed': controls[:LIST_CAP], 'controls_changed_count': len(controls),
        'findings_opened': opened[:LIST_CAP], 'findings_resolved': resolved[:LIST_CAP],
        'assets_added': _asset_names(na - oa), 'assets_added_count': len(na - oa),
        'assets_removed_ids': sorted(oa - na)[:LIST_CAP], 'assets_removed_count': len(oa - na),
        'evidence': {'observations_before': oe.get('observations'), 'observations_after': ne.get('observations'),
                     'new_observations': max(0, (ne.get('observations') or 0) - (oe.get('observations') or 0))},
        'policy_changes': policy,
        'model_version': {'from': old.get('model_version'), 'to': new.get('model_version')},
    }


def comparison_of(old_result, new_result):
    cmp = compare(old_result, new_result)
    return {'total': _direction(cmp.total), 'methodology': _direction(cmp.methodology),
            'posture': _direction(cmp.posture), 'adjustment': _direction(cmp.adjustment),
            'model_change': _direction(cmp.model_change), 'methodology_changed': cmp.methodology_changed,
            'old_under_new_model': cmp.old_under_new_model,
            'categories': [{'category': cat, 'label': C.CATEGORY_LABELS.get(cat, cat),
                            'methodology': _direction(m), 'posture': _direction(p)}
                           for cat, m, p in cmp.categories]}


def change_kind(previous, cmp, old_hash, new_hash):
    if previous is None or cmp is None:
        return 'initial' if previous is None else 'posture'
    meth = bool(cmp['methodology_changed'])
    posture_delta = (cmp['posture'] or {}).get('delta')
    posture = old_hash != new_hash or bool(posture_delta)
    if meth and posture:
        return 'both'
    return 'methodology' if meth else 'posture'


def reproduce(snapshot):
    """The engine result computed again from the snapshot's stored inputs and
    model (raises ValueError when the snapshot holds none)."""
    return snapshot_codec.reproduce((snapshot.payload or {}).get('engine'))


def reproduction_check(snapshot):
    """{'ok', 'engine_score', 'final_score', 'stored_engine', 'stored_final', 'inputs_hash_ok', 'intact'}."""
    from .scoring import inputs_fingerprint
    try:
        res = reproduce(snapshot)
    except Exception as exc:  # noqa: BLE001
        return {'ok': False, 'error': str(exc)[:200], 'intact': snapshot.payload_intact()}
    engine = None if res.insufficient else res.engine_score
    final = None if res.insufficient else res.final_score
    hash_ok = inputs_fingerprint(res.inputs) == snapshot.payload['engine'].get('inputs_hash')
    return {'ok': engine == snapshot.engine_score and final == snapshot.final_score and hash_ok,
            'engine_score': engine, 'final_score': final, 'stored_engine': snapshot.engine_score,
            'stored_final': snapshot.final_score, 'inputs_hash_ok': hash_ok, 'intact': snapshot.payload_intact()}


def take(org, kind='manual', *, user=None, reason='', assessment=None):
    """Store a snapshot of the customer now. Returns it, or None while the
    module or the snapshot switch is off."""
    if not access.feature_enabled(SWITCH):
        return None
    from . import recalc
    from .models import AssessmentSnapshot
    if kind not in dict(_kinds()):
        raise ValueError(f'unknown snapshot kind {kind!r}')
    row = recalc.recalculate(org, force=True, user=user)
    if row is None or getattr(row, 'engine_result', None) is None:
        return None
    result = row.engine_result
    now = timezone.now()
    previous = AssessmentSnapshot.objects.filter(organization=org).order_by('-taken_at', '-pk').first()
    payload = build_payload(org, row, result)
    cmp = None
    changes = {}
    if previous is not None:
        changes = diff_payloads(previous.payload or {}, payload)
        try:
            cmp = comparison_of(reproduce(previous), result)
        except Exception:  # noqa: BLE001 - an unreadable old snapshot leaves the split unknown
            log.exception('could not reproduce snapshot %s', previous.pk)
    kind_of_change = change_kind(previous, cmp, (previous.payload or {}).get('engine', {}).get('inputs_hash')
                                 if previous else None, payload['engine']['inputs_hash'])
    changes.update({
        'previous_score': previous.final_score if previous else None,
        'previous_engine_score': previous.engine_score if previous else None,
        'new_score': row.final_score, 'new_engine_score': row.engine_score,
        'reason': reason or dict(_kinds())[kind], 'technician': user.get_username() if user else '',
        'timestamp': now.isoformat(), 'comparison': cmp, 'change_kind': kind_of_change,
        'previous_snapshot': previous.pk if previous else None,
    })
    payload['changes'] = changes
    adj = row.adjustment if row.adjustment_id else None
    snap = AssessmentSnapshot(
        organization=org, assessment=assessment, result=row, previous=previous, kind=kind, reason=reason[:255],
        model_version=row.model_version, config_revision=row.config_revision, engine_score=row.engine_score,
        inherent_score=row.inherent_score, final_score=row.final_score, completeness=row.completeness,
        confidence=row.confidence, insufficient_data=row.insufficient_data, change_kind=kind_of_change,
        payload=payload, created_by=user, updated_by=user)
    if adj is not None:
        snap.adjustment_points = row.applied_adjustment
        snap.adjustment_decision = adj.decision
        snap.adjustment_status = adj.status
        snap.adjustment_reason = adj.reason
        snap.adjustment_cited_records = list(adj.cited_records or [])
        snap.adjustment_model_version = adj.model_version
        snap.adjustment_prompt_version = adj.prompt_version
        snap.adjustment_decided_by = adj.decided_by
        snap.adjustment_decided_at = adj.decided_at
    with transaction.atomic():
        snap.save()
        audit.record(user, 'create', snap, f'{snap.get_kind_display()} snapshot taken'
                     + (f': {reason}' if reason else ''), event='threat_snapshot_taken',
                     extra={'kind': kind, 'change_kind': kind_of_change, 'final_score': row.final_score})
    return snap


def _kinds():
    from . import vocab
    return vocab.SNAPSHOT_KINDS


# --- comparisons ---------------------------------------------------------------------------

def _at_or_before(org, when):
    from .models import AssessmentSnapshot
    return (AssessmentSnapshot.objects.filter(organization=org, taken_at__lte=when)
            .order_by('-taken_at', '-pk').first())


def _first_after(org, when, before):
    from .models import AssessmentSnapshot
    return (AssessmentSnapshot.objects.filter(organization=org, taken_at__gt=when, taken_at__lt=before)
            .order_by('taken_at', 'pk').first())


def comparison(org, period=None, start=None, end=None, now=None):
    """Compare the customer's snapshot at the start of a period with the one
    at its end. Returns a dict, or None when fewer than two snapshots fall in
    the range. `period` is a PERIODS key; otherwise `start` and `end` (dates)
    give a custom range."""
    from .models import Finding
    now = now or timezone.now()
    tz = timezone.get_current_timezone()
    if period in PERIOD_DAYS:
        end_at = now
        start_at = now - timedelta(days=PERIOD_DAYS[period])
    else:
        if start is None or end is None or start > end:
            return None
        start_at = timezone.make_aware(datetime.combine(start, time.min), tz)
        end_at = timezone.make_aware(datetime.combine(end, time.max), tz)
    new = _at_or_before(org, end_at)
    if new is None:
        return None
    old = _at_or_before(org, start_at)
    earliest = False
    if old is None:
        old = _first_after(org, start_at, new.taken_at)
        earliest = old is not None
    if old is None or old.pk == new.pk:
        return None
    try:
        cmp = comparison_of(reproduce(old), reproduce(new))
    except Exception:  # noqa: BLE001
        log.exception('comparison of snapshots %s and %s failed', old.pk, new.pk)
        cmp = None
    changes = diff_payloads(old.payload or {}, new.payload or {})
    opened = Finding.objects.filter(organization=org, first_identified_at__gt=old.taken_at,
                                    first_identified_at__lte=new.taken_at)
    resolved = Finding.objects.filter(organization=org, status='remediated', verified_at__gt=old.taken_at,
                                      verified_at__lte=new.taken_at)
    return {'old': old, 'new': new, 'earliest_available': earliest, 'comparison': cmp, 'changes': changes,
            'findings_opened': opened.count(), 'findings_resolved': resolved.count(),
            'opened_list': list(opened.order_by('-first_identified_at')[:20]),
            'resolved_list': list(resolved.order_by('-verified_at')[:20]),
            'start': start_at, 'end': end_at}


# --- schedule and retention -------------------------------------------------------------------

def assessed_customers():
    from .models import ScoreResult
    return set(ScoreResult.objects.values_list('organization_id', flat=True).distinct())


def due_kinds(org, today):
    """Scheduled kinds not yet taken today: daily always, weekly on Monday,
    monthly on the first day of the month."""
    from .models import AssessmentSnapshot
    kinds = ['daily']
    if today.weekday() == 0:
        kinds.append('weekly')
    if today.day == 1:
        kinds.append('monthly')
    taken = set(AssessmentSnapshot.objects.filter(organization=org, kind__in=kinds, taken_at__date=today)
                .values_list('kind', flat=True))
    return [k for k in kinds if k not in taken]


def run_scheduled(now=None, *, stdout=None):
    """Take the due scheduled snapshots of every assessed customer. Returns
    the number stored."""
    if not access.feature_enabled(SWITCH):
        return 0
    from core.models import Organization
    now = now or timezone.now()
    today = timezone.localdate(now)
    stored = 0
    for org in Organization.objects.filter(pk__in=assessed_customers()).order_by('pk'):
        kinds = due_kinds(org, today)
        if not kinds:
            continue
        try:
            # Each kind due today is its own immutable record (a Monday that is
            # also the first of the month stores daily, weekly and monthly).
            for kind in kinds:
                if take(org, kind, reason=f'Scheduled {kind} snapshot') is not None:
                    stored += 1
        except Exception as exc:  # noqa: BLE001 - one customer never stops the others
            log.exception('scheduled snapshot failed for %s', org.pk)
            if stdout is not None:
                stdout.write(f'{org}: failed ({exc})')
    return stored


def prune(now=None):
    """Delete snapshots older than the evidence retention, except each
    customer's newest and those linked to an incident record. Audited per
    customer. Returns the number removed."""
    if not access.module_enabled():
        return 0
    from django.db.models import Max
    from .models import AssessmentSnapshot, IncidentRecord
    now = now or timezone.now()
    days = int(access.module_settings().evidence_retention_days or 1095)
    cutoff = now - timedelta(days=days)
    newest = set()
    for row in AssessmentSnapshot.objects.values('organization_id').annotate(m=Max('taken_at')):
        pk = (AssessmentSnapshot.objects.filter(organization_id=row['organization_id'], taken_at=row['m'])
              .order_by('-pk').values_list('pk', flat=True).first())
        newest.add(pk)
    linked = set(IncidentRecord.risk_snapshots.through.objects.values_list('assessmentsnapshot_id', flat=True))
    old = AssessmentSnapshot.objects.filter(taken_at__lt=cutoff).exclude(pk__in=newest | linked)
    removed = 0
    from core.models import Organization
    by_org = {}
    for org_id, pk in old.values_list('organization_id', 'pk'):
        by_org.setdefault(org_id, []).append(pk)
    for org_id, pks in by_org.items():
        with transaction.atomic():
            # QuerySet.delete skips the model's delete() guard on purpose:
            # retention is the one way snapshots leave the database.
            AssessmentSnapshot.objects.filter(pk__in=pks).delete()
            org = Organization.objects.filter(pk=org_id).first()
            if org is not None:
                audit.record(None, 'delete', org, f'{len(pks)} assessment snapshot(s) older than {days} days removed '
                             '(evidence retention)', organization=org, event='threat_snapshots_pruned',
                             extra={'count': len(pks), 'retention_days': days})
        removed += len(pks)
    return removed


def timeline(org, *, limit=60):
    """Snapshots oldest first with the change from the one before, for the
    customer-meeting improvement timeline."""
    from .models import AssessmentSnapshot
    rows = list(AssessmentSnapshot.objects.filter(organization=org).order_by('-taken_at', '-pk')[:limit])
    rows.reverse()
    out = []
    prev = None
    for s in rows:
        ch = (s.payload or {}).get('changes', {})
        delta = None
        if prev is not None and s.final_score is not None and prev.final_score is not None:
            delta = s.final_score - prev.final_score
        cmp = ch.get('comparison') or {}
        out.append({'snapshot': s, 'delta': delta,
                    'direction': (None if delta is None else 'improvement' if delta < 0
                                  else 'deterioration' if delta > 0 else 'unchanged'),
                    'posture_delta': (cmp.get('posture') or {}).get('delta'),
                    'methodology_delta': (cmp.get('methodology') or {}).get('delta'),
                    'findings_resolved': len(ch.get('findings_resolved') or []),
                    'findings_opened': len(ch.get('findings_opened') or []),
                    'controls_changed': ch.get('controls_changed_count') or 0})
        prev = s
    return out
