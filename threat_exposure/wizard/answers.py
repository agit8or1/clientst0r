"""The wizard's answer path: one place that writes wizard, questionnaire and
AI answers into the stage B stores (ControlAssessment, BusinessProfile,
DataClassificationRecord, ExternalService).

Provenance and who may write what:

* ``manual`` / ``technician_verified`` - a technician (``threat_edit_assessments``;
  verifying, or recording *verified effective*, also needs
  ``threat_verify_controls``). Replaces any earlier value.
* ``customer_self_reported`` - a portal questionnaire answer. It fills a value
  nobody answered, or one that is itself unconfirmed (self-reported or AI
  suggested). It never replaces a technician's or an integration's value: the
  answer is then kept as an observation only, so the disagreement stays
  visible. A customer can never record *verified effective* or not applicable.
* ``ai_suggested`` (OPTIONAL AI) - needs the source records. It fills only a
  value nobody answered or an earlier AI suggestion; never *verified
  effective* or not applicable (database constraint ``te_ca_ai_not_verified``).

Every write appends an observation (control answers), is audited with before
and after values and queues a background recalculation (``recalc.request``).
The same records stay editable at any time from the category pages.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .. import access, audit, vocab

EDIT_PERM = 'threat_edit_assessments'
VERIFY_PERM = 'threat_verify_controls'
PERSON = ('manual', 'technician_verified')
UNCONFIRMED = ('customer_self_reported', 'ai_suggested')
AI_FORBIDDEN_STATES = frozenset({'verified_effective', 'not_applicable'})
CUSTOMER_FORBIDDEN_STATES = frozenset({'verified_effective', 'not_applicable'})
OBS_SOURCE = {'manual': 'manual', 'technician_verified': 'technician_verification',
              'customer_self_reported': 'customer_self_reported', 'ai_suggested': 'manual'}
EVIDENCE_SOURCE = {'manual': 'technician', 'technician_verified': 'technician', 'customer_self_reported': 'customer',
                   'ai_suggested': 'document'}
CONTROL_FIELDS = ('state', 'coverage_numerator', 'coverage_denominator', 'justification', 'evidence_summary', 'notes')

# BusinessProfile fields the wizard (and AI) may write.
PROFILE_FIELDS = ('remote_employee_count', 'operating_hours', 'revenue_dependency', 'max_tolerable_downtime_hours',
                  'downtime_cost_per_hour', 'has_cyber_insurance', 'cyber_insurance_carrier',
                  'cyber_insurance_renewal', 'regulatory_requirements', 'internal_it_resources',
                  'continuity_requirements', 'industry_template')
SERVICE_FIELDS = ('exposure', 'public_access_purpose')


class Kept(Exception):
    """The value was not written because a person or an integration answered it."""


def _user_source(user):
    return [{'type': 'user', 'id': user.pk, 'label': user.get_username()}] if user is not None else []


def _check(user, org, provenance, state=None):
    if provenance in PERSON:
        if not access.has_perm(user, org, EDIT_PERM):
            raise PermissionDenied('Recording an answer needs the "Edit assessments" permission.')
        if (provenance == 'technician_verified' or state == 'verified_effective') \
                and not access.has_perm(user, org, VERIFY_PERM):
            raise PermissionDenied('Verifying needs the "Verify controls" permission.')
    elif provenance == 'ai_suggested':
        if state in AI_FORBIDDEN_STATES:
            raise ValidationError('An AI suggestion can never be verified effective or not applicable.')
    elif provenance == 'customer_self_reported':
        if state in CUSTOMER_FORBIDDEN_STATES:
            raise ValidationError('A customer answer cannot be verified effective or not applicable.')
    else:
        raise ValueError(provenance)


def _writable(row, provenance):
    """May an answer of `provenance` replace `row`?"""
    if provenance in PERSON or row is None or row.pk is None:
        return True
    if row.provenance == 'unknown' and getattr(row, 'state', 'unknown') == 'unknown':
        return True
    if provenance == 'customer_self_reported':
        return row.provenance in UNCONFIRMED or bool((getattr(row, 'detail', None) or {}).get('prefill'))
    if provenance == 'ai_suggested':
        return row.provenance == 'ai_suggested'
    return False


def _allowed_over(provenance):
    """Record-level provenances an unconfirmed answer may replace."""
    return ('unknown', 'ai_suggested') if provenance == 'ai_suggested' else ('unknown',) + UNCONFIRMED


def _snapshot(row):
    out = {f: getattr(row, f) for f in CONTROL_FIELDS}
    out['provenance'] = row.provenance
    return out


def save_control(user, org, control, values, *, provenance='manual', sources=None, assessment=None,
                 scope_kind='customer', request=None, note='', actor=None):
    """Write one control answer at a customer-wide (or remote workers) scope.

    Returns the saved row. Raises Kept when the value was not written (an
    observation is still appended for customer answers), PermissionDenied or
    ValidationError. `actor` is the portal user for customer answers."""
    from ..models import ControlAssessment, Observation
    from ..models.controls import scope_key_for
    state = values.get('state') or 'unknown'
    if state not in dict(vocab.TECHNICAL_STATES):
        raise ValidationError({'state': 'Unknown state.'})
    _check(user, org, provenance, state)
    if state == 'not_applicable' and not (values.get('justification') or '').strip():
        raise ValidationError({'justification': 'Not applicable needs a documented justification.'})
    if provenance == 'ai_suggested' and not sources:
        raise ValidationError({'provenance_sources': 'An AI suggestion must name the records it used.'})
    num, den = values.get('coverage_numerator'), values.get('coverage_denominator')
    if num is not None and den is None:
        raise ValidationError({'coverage_denominator': 'Enter the total as well.'})
    if num is not None and den is not None and num > den:
        raise ValidationError({'coverage_numerator': 'Covered cannot exceed the total.'})
    who = actor or user
    now = timezone.now()
    pending_obs = []
    try:
        with transaction.atomic():
            key = scope_key_for(scope_kind)
            row = (ControlAssessment.objects.select_for_update()
                   .filter(organization=org, control=control, scope_key=key).first())
            if not _writable(row, provenance):
                if provenance == 'customer_self_reported':
                    # Kept rolls the transaction back; the customer's answer is still recorded as evidence.
                    pending_obs.append(dict(
                        organization=org, control=control, control_assessment=row, source='customer_self_reported',
                        observed_at=now, normalized_status=state, confidence=40, is_confirmed=False,
                        raw_payload={'coverage': [num, den], 'kept': True}, note=(values.get('evidence_summary')
                                                                                 or note or '')[:2000],
                        created_by=who, updated_by=who))
                raise Kept(f'{control.title} is already answered ({row.get_provenance_display()}).')
            created = row is None
            before = {} if created else _snapshot(row)
            if created:
                row = ControlAssessment(organization=org, control=control, scope_kind=scope_kind, created_by=who)
            for f in CONTROL_FIELDS:
                if f in values:
                    v = values[f]
                    if f in ('justification', 'evidence_summary', 'notes'):
                        v = (v or '').strip()
                    setattr(row, f, v)
            row.state = state
            if provenance in PERSON:
                row.set_provenance(provenance, _user_source(user))
            else:
                row.set_provenance(provenance, sources or _user_source(who))
            if provenance == 'technician_verified':
                row.confirmed_by = user
                row.confirmed_at = now
                row.last_verified_at = now
                row.verified_by = user
            row.not_applicable_by = user if state == 'not_applicable' else None
            row.evidence_source = EVIDENCE_SOURCE[provenance]
            row.source_connected = None
            row.observed_at = now if state != 'unknown' else row.observed_at
            if assessment is not None:
                row.assessment = assessment
            detail = dict(row.detail or {})
            detail.pop('prefill', None)
            detail['wizard'] = {'provenance': provenance, 'at': now.isoformat()}
            row.detail = detail
            row.updated_by = who
            row.full_clean(exclude=['scope_key'])
            row.save()
            previous = (Observation.objects.filter(organization=org, control_assessment=row, superseded_by__isnull=True)
                        .order_by('-observed_at', '-pk').first())
            obs = Observation.objects.create(
                organization=org, control=control, control_assessment=row, source=OBS_SOURCE[provenance],
                observed_at=now, normalized_status=state,
                confidence={'technician_verified': 90, 'manual': 70, 'customer_self_reported': 40,
                            'ai_suggested': 30}[provenance],
                is_confirmed=provenance == 'technician_verified',
                raw_payload={'coverage': [row.coverage_numerator, row.coverage_denominator], 'provenance': provenance,
                             'sources': list(row.provenance_sources or [])[:20]},
                evidence_reference=';'.join(f'{s.get("type")}:{s.get("id")}'
                                            for s in (row.provenance_sources or []))[:500],
                note=(row.evidence_summary or note or '')[:2000], created_by=who, updated_by=who)
            if previous is not None:
                type(previous).objects.filter(pk=previous.pk).update(superseded_by=obs)
            changes = audit.diff(before, _snapshot(row))
            if changes:
                audit.record(who, 'create' if created else 'update', row,
                             f'{control.title} ({row.scope_key}): {row.get_state_display()}',
                             event='threat_wizard_answer',
                             organization=org, request=request, changes=changes,
                             extra={'control': control.key, 'provenance': provenance})
    except Kept:
        for kw in pending_obs:
            Observation.objects.create(**kw)
        raise
    if changes:
        from .. import recalc
        recalc.request(org, f'{control.category} answer changed (wizard)', user)
    return row


def reject_ai_control(user, row, request=None):
    """Reject an AI-suggested control value: back to Unknown, audited."""
    if row.provenance != 'ai_suggested':
        raise ValidationError('Only AI-suggested values can be rejected here.')
    if not access.has_perm(user, row.organization, 'threat_confirm_ai'):
        raise PermissionDenied('Rejecting suggested values needs the "Confirm AI suggestions" permission.')
    before = _snapshot(row)
    row.state = 'unknown'
    row.coverage_numerator = row.coverage_denominator = None
    row.evidence_summary = ''
    row.set_provenance('unknown', [])
    row.observed_at = None
    row.updated_by = user
    row.save()
    audit.record(user, 'update', row, f'Rejected AI suggestion for {row.control.title}',
                 event='threat_ai_value_rejected', request=request, changes=audit.diff(before, _snapshot(row)))
    from .. import recalc
    recalc.request(org=row.organization, reason='AI suggestion rejected', user=user)
    return row


# --- business profile and data classification ---------------------------------------------

def _plain(v):
    if hasattr(v, 'pk'):
        return v.pk
    if hasattr(v, 'isoformat'):
        return v.isoformat()
    if v is None or isinstance(v, (str, int, float, bool, list, dict)):
        return v
    return str(v)


def save_profile(user, org, values, *, provenance='manual', sources=None, request=None, actor=None,
                 only_empty=False):
    """Write BusinessProfile fields (PROFILE_FIELDS). Returns (profile,
    {field: before}) for the fields written; raises Kept when nothing could
    be written. `only_empty` (AI and customers) fills empty fields only."""
    from ..models import BusinessProfile
    _check(user, org, provenance)
    who = actor or user
    with transaction.atomic():
        profile = BusinessProfile.objects.select_for_update().filter(organization=org).first()
        created = profile is None
        if created:
            profile = BusinessProfile(organization=org, created_by=who)
        if provenance not in PERSON and not created and profile.provenance not in _allowed_over(provenance):
            raise Kept('The business profile was answered by a person.')
        written = {}
        for f, v in values.items():
            if f not in PROFILE_FIELDS:
                continue
            current = getattr(profile, f)
            empty = current in (None, '', [], 'unknown')
            if only_empty and not empty:
                continue
            if _plain(current) != _plain(v):
                written[f] = _plain(current)
                setattr(profile, f, v)
        if not written:
            if provenance not in PERSON:
                raise Kept('Nothing to fill in the business profile.')
            return profile, {}
        if provenance in PERSON:
            profile.set_provenance(provenance, _user_source(user))
            if provenance == 'technician_verified':
                profile.confirmed_by = user
                profile.confirmed_at = timezone.now()
        else:
            profile.set_provenance(provenance, list(sources or []) or _user_source(who))
        profile.updated_by = who
        profile.full_clean(exclude=['organization'])
        profile.save()
        audit.record(who, 'create' if created else 'update', profile, 'Business risk profile saved (wizard)',
                     event='threat_profile_changed', organization=org, request=request,
                     changes={f: {'from': b, 'to': _plain(getattr(profile, f))} for f, b in written.items()},
                     extra={'provenance': provenance})
    from .. import recalc
    recalc.request(org, 'business profile changed (wizard)', user)
    return profile, written


def save_classification(user, org, key, present, *, provenance='manual', sources=None, request=None, actor=None):
    """Record whether a data class is held. Returns the record; raises Kept."""
    from ..models import DataClassificationRecord
    if key not in dict(vocab.DATA_CLASSIFICATIONS):
        raise ValidationError('Unknown data classification.')
    if present not in (True, False, None):
        raise ValidationError('Held must be yes, no or unknown.')
    _check(user, org, provenance)
    who = actor or user
    with transaction.atomic():
        rec = DataClassificationRecord.objects.select_for_update().filter(organization=org, classification=key).first()
        created = rec is None
        if created and present is None:
            return None  # nothing to record: unknown stays unrecorded
        if provenance not in PERSON and not created and rec.provenance not in _allowed_over(provenance):
            raise Kept(f'{rec} was answered by a person.')
        if not created and rec.present == present and rec.provenance == provenance:
            return rec
        before = None if created else rec.present
        if created:
            rec = DataClassificationRecord(organization=org, classification=key, created_by=who)
        rec.present = present
        if provenance in PERSON:
            rec.set_provenance(provenance, _user_source(user))
        else:
            rec.set_provenance(provenance, list(sources or []) or _user_source(who))
        rec.updated_by = who
        rec.full_clean(exclude=['organization'])
        rec.save()
        audit.record(who, 'create' if created else 'update', rec, f'Data classification "{rec}" saved (wizard)',
                     event='threat_profile_changed', organization=org, request=request,
                     changes={'present': {'from': before, 'to': present}}, extra={'provenance': provenance})
    from .. import recalc
    recalc.request(org, 'data classification changed (wizard)', user)
    return rec


def save_service_detail(user, org, svc, values, *, sources, request=None):
    """AI only: draft exposure details of an existing external service whose
    details nobody confirmed. Returns {field: before}; raises Kept."""
    if svc.organization_id != org.pk:
        raise ValidationError('This service belongs to another customer.')
    if not sources:
        raise ValidationError('An AI suggestion must name the records it used.')
    if svc.provenance not in ('unknown', 'ai_suggested'):
        raise Kept(f'{svc.name} was documented by a person.')
    written = {}
    with transaction.atomic():
        for f, v in values.items():
            if f in SERVICE_FIELDS and getattr(svc, f) != v:
                written[f] = getattr(svc, f)
                setattr(svc, f, v)
        if not written:
            raise Kept(f'Nothing to change on {svc.name}.')
        svc.set_provenance('ai_suggested', sources)
        svc.updated_by = user
        svc.save()
        audit.record(user, 'update', svc, f'AI drafted details of {svc.name}', event='threat_wizard_answer',
                     organization=org, request=request,
                     changes={f: {'from': b, 'to': getattr(svc, f)} for f, b in written.items()},
                     extra={'provenance': 'ai_suggested'})
    from .. import recalc
    recalc.request(org, 'external service drafted (AI)', user)
    return written
