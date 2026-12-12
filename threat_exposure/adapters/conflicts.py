"""Conflict detection and resolution (118.24, spec section 18).

A conflict is a review task: the newest live, fresh observation of a
connected integration disagrees with

* a person's answer on the same control row (manual, technician-verified,
  customer self-reported or AI-suggested), kind ``answer``; or
* the newest observation of another adapter on the same row, kind ``sources``.

States are compared by class (effective / partial / failing). Unknown, stale
and not applicable never conflict, and a stale or disconnected source raises
nothing. Detection never changes the answer. An open conflict lowers the
evidence confidence of an unverified answer in the engine adapter
(`evidence.adjust`); a technician-verified answer keeps its confidence and the
conflict stays listed until someone resolves it.

Resolution needs ``threat_verify_controls`` and is audited:

* ``keep``    the recorded answer stands; a reason is required. The same
              disagreement is not raised again until the answer or the
              observation changes;
* ``accept``  the row takes the observed values (provenance integration
              observed, or manual for a Clientst0r record) and later adapter
              runs keep it current.

A conflict whose sources agree again is cleared automatically.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .. import access, audit, vocab
from .runner import CANDIDATE_ADAPTER, prefill_owned

VERIFY_PERM = 'threat_verify_controls'
STATE_CLASS = {
    'verified_effective': 'effective', 'enabled_unverified': 'effective', 'compensating_control': 'effective',
    'partially_implemented': 'partial', 'monitoring_only': 'partial',
    'missing': 'failing', 'misconfigured': 'failing', 'failed': 'failing',
}
CLASS_LABELS = {'effective': 'in place', 'partial': 'partly in place', 'failing': 'missing or failing'}


def state_class(state):
    return STATE_CLASS.get(state)


def _usable(obs, now):
    if obs.fresh_until is not None and obs.fresh_until <= now:
        return False
    return (obs.raw_payload or {}).get('source_connected') is not False


def _label(state):
    return vocab.CONTROL_STATE_LABELS.get(state, state)


def _wanted(org, now):
    """{(row_id, kind, adapter, other): spec} of the disagreements now."""
    from ..models import Observation
    live = (Observation.objects.filter(organization=org, superseded_by__isnull=True,
                                       control_assessment__isnull=False)
            .exclude(adapter_key='').exclude(adapter_key=CANDIDATE_ADAPTER)
            .select_related('control_assessment', 'control').order_by('-observed_at', '-pk'))
    newest = {}
    for obs in live:
        key = (obs.control_assessment_id, obs.adapter_key)
        if key not in newest:
            newest[key] = obs
    by_row = {}
    for (row_id, _a), obs in newest.items():
        if _usable(obs, now) and state_class(obs.normalized_status):
            by_row.setdefault(row_id, []).append(obs)
    out = {}
    for row_id, items in by_row.items():
        items.sort(key=lambda o: o.adapter_key)
        row = items[0].control_assessment
        row_class = state_class(row.state)
        if not prefill_owned(row) and row_class and row.provenance != 'unknown':
            for obs in items:
                if state_class(obs.normalized_status) != row_class:
                    out[(row_id, 'answer', obs.adapter_key, '')] = {
                        'row': row, 'observation': obs, 'other': None, 'recorded_state': row.state,
                        'recorded_provenance': row.provenance, 'observed_state': obs.normalized_status,
                        'summary': f'Recorded answer: {_label(row.state)} ({row.get_provenance_display()}); '
                                   f'{obs.adapter_key} observed {_label(obs.normalized_status)}.'}
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                if state_class(a.normalized_status) != state_class(b.normalized_status):
                    out[(row_id, 'sources', a.adapter_key, b.adapter_key)] = {
                        'row': row, 'observation': a, 'other': b, 'recorded_state': b.normalized_status,
                        'recorded_provenance': 'integration_observed', 'observed_state': a.normalized_status,
                        'summary': f'{a.adapter_key} observed {_label(a.normalized_status)}; '
                                   f'{b.adapter_key} observed {_label(b.normalized_status)}.'}
    return out


def detect(org, *, now=None):
    """Open new conflicts, refresh open ones and clear those whose sources
    agree again. Returns {'opened', 'open', 'cleared'}."""
    from ..models import ObservationConflict
    now = now or timezone.now()
    wanted = _wanted(org, now)
    opened = cleared = 0
    with transaction.atomic():
        existing = {(c.control_assessment_id, c.kind, c.adapter_key, c.other_adapter_key): c
                    for c in ObservationConflict.objects.filter(organization=org, status='open')}
        for key, spec in wanted.items():
            c = existing.pop(key, None)
            if c is not None:
                c.observation = spec['observation']
                c.other_observation = spec['other']
                c.recorded_state = spec['recorded_state']
                c.observed_state = spec['observed_state']
                c.summary = spec['summary'][:500]
                c.last_seen_at = now
                c.save(update_fields=['observation', 'other_observation', 'recorded_state', 'observed_state',
                                      'summary', 'last_seen_at', 'updated_at'])
                continue
            row_id, kind, adapter, other = key
            already = ObservationConflict.objects.filter(
                organization=org, control_assessment_id=row_id, kind=kind, adapter_key=adapter,
                other_adapter_key=other, status='resolved', resolution='kept_answer',
                recorded_state=spec['recorded_state'], observed_state=spec['observed_state']).exists()
            if already:
                continue  # a technician kept this answer against this very observation
            c = ObservationConflict.objects.create(
                organization=org, control=spec['row'].control, control_assessment=spec['row'], kind=kind,
                adapter_key=adapter, other_adapter_key=other, observation=spec['observation'],
                other_observation=spec['other'], recorded_state=spec['recorded_state'],
                recorded_provenance=spec['recorded_provenance'], observed_state=spec['observed_state'],
                summary=spec['summary'][:500], detected_at=now, last_seen_at=now)
            audit.record(None, 'create', c, f'Integration conflict on {c.control.title}: {c.summary}',
                         event='threat_conflict_detected', organization=org,
                         extra={'control': c.control.key, 'scope': spec['row'].scope_key, 'kind': kind})
            opened += 1
        for c in existing.values():
            c.status = 'cleared'
            c.resolution = 'agreed'
            c.resolved_at = now
            c.save(update_fields=['status', 'resolution', 'resolved_at', 'updated_at'])
            audit.record(None, 'update', c, f'Integration conflict on {c.control.title} cleared: the sources agree',
                         event='threat_conflict_cleared', organization=org)
            cleared += 1
    return {'opened': opened, 'open': len(wanted), 'cleared': cleared}


def resolve(user, conflict, action, note='', *, which='observation', request=None):
    """Resolve an open conflict (`keep` or `accept`). Returns the conflict."""
    from .. import recalc
    from ..coverage import capture
    org = conflict.organization
    if not access.has_perm(user, org, VERIFY_PERM):
        raise PermissionDenied('Resolving a conflict needs the "Verify controls" permission.')
    if conflict.status != 'open':
        raise ValidationError('This conflict is no longer open.')
    note = (note or '').strip()
    now = timezone.now()
    with transaction.atomic():
        row = type(conflict.control_assessment).objects.select_for_update().get(pk=conflict.control_assessment_id)
        if action == 'keep':
            if not note:
                raise ValidationError({'note': 'Say why the recorded answer is right and the integration is not.'})
            conflict.resolution = 'kept_answer'
        elif action == 'accept':
            obs = conflict.other_observation if which == 'other' else conflict.observation
            if obs is None:
                raise ValidationError('The observation is no longer available.')
            before = capture._snapshot(row)
            payload = obs.raw_payload or {}
            cov = payload.get('coverage') or [None, None]
            row.state = obs.normalized_status
            row.coverage_numerator, row.coverage_denominator = (cov + [None, None])[:2]
            row.protection_states = list(payload.get('protection_states') or row.protection_states or [])
            row.enforcement = payload.get('enforcement') or row.enforcement
            row.observed_at = obs.observed_at
            row.evidence_source = vocab.EVIDENCE_SOURCE_FOR_OBSERVATION.get(obs.source, 'integration')
            integration = obs.source == 'integration'
            row.source_connected = payload.get('source_connected') if integration else None
            row.evidence_summary = (obs.note or row.evidence_summary)[:4000]
            row.set_provenance('integration_observed' if integration else 'manual',
                               list(payload.get('sources') or [])[:20]
                               or [{'type': 'threat_exposure.Observation', 'id': obs.pk, 'label': obs.adapter_key}])
            row.confirmed_by = None
            row.confirmed_at = None
            detail = dict(row.detail or {})
            detail['prefill'] = {'adapter': obs.adapter_key, 'at': now.isoformat(),
                                 'note': f'accepted from a conflict by {user.get_username()}'}
            detail['adapter'] = {'key': obs.adapter_key, 'at': now.isoformat()}
            row.detail = detail
            row.updated_by = user
            row.clean()
            row.save()
            audit.record(user, 'update', row, f'{row.control.title} ({row.scope_key}) set from {obs.adapter_key}',
                         event='threat_control_answered', organization=org, request=request,
                         changes=audit.diff(before, capture._snapshot(row)),
                         extra={'conflict': conflict.pk, 'observation': obs.pk})
            conflict.resolution = 'accepted_observation'
        else:
            raise ValidationError('Unknown action.')
        conflict.status = 'resolved'
        conflict.resolution_note = note[:2000]
        conflict.resolved_by = user
        conflict.resolved_at = now
        conflict.updated_by = user
        conflict.save()
        audit.record(user, 'update', conflict,
                     f'Integration conflict on {conflict.control.title} resolved: {conflict.get_resolution_display()}',
                     event='threat_conflict_resolved', organization=org, request=request,
                     changes={'status': {'from': 'open', 'to': 'resolved'},
                              'resolution': {'from': '', 'to': conflict.resolution}},
                     extra={'note': note[:500], 'control': conflict.control.key})
    recalc.request(org, 'integration conflict resolved', user)
    return conflict


def open_conflicts(org):
    from ..models import ObservationConflict
    return ObservationConflict.objects.filter(organization=org, status='open')
