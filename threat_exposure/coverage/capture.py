"""Capture of control answers for the identity, endpoint, email and cloud
areas (118.7, 118.8, 118.10, 118.11).

Every write goes through this module:

* ``save_answer`` - a technician's answer for one control at one scope. The
  provenance becomes ``manual``, or ``technician_verified`` when the editor
  verifies it (``threat_verify_controls``). Not applicable needs a
  justification. The change is audited with before and after values and an
  observation is appended (observations are never edited).
* ``apply_proposals`` - pre-fill values read from local records. A proposal
  fills a row nobody answered yet, or one that an earlier pre-fill wrote; it
  never overwrites a technician's, customer's or AI-suggested answer. In that
  case only the observation is stored, so the disagreement stays visible.
* ``request_category_na`` / ``approve_category_na`` / ``revoke_category_na``
  - a whole category marked not applicable: justification required, counts
  only once approved by a holder of ``threat_approve_exceptions``.

Permission checks repeat here (not only in the views) so a background caller
can never skip them.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Optional

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from .. import access, audit

EDIT_PERM = 'threat_edit_assessments'
VERIFY_PERM = 'threat_verify_controls'
VIEW_PERM = 'threat_view_details'
SENSITIVE_PERM = 'threat_view_sensitive'
APPROVE_NA_PERM = 'threat_approve_exceptions'


@dataclass(frozen=True)
class Area:
    slug: str
    label: str
    categories: tuple
    icon: str
    section: int
    summary: str


AREAS = OrderedDict((a.slug, a) for a in (
    Area('identity', 'Identity and authentication', ('identity',), 'fa-user-shield', 7,
         'Coverage per application, platform, account type and population. Enrollment is recorded apart from '
         'enforcement: enrollment alone never earns full credit.'),
    Area('endpoint', 'Endpoint and server security', ('endpoint',), 'fa-laptop-code', 8,
         'Protection per product and endpoint on the ten-step ladder, agent check-in, definitions, patches and '
         'hardening. Installing a product alone never earns full credit.'),
    Area('email', 'Email security', ('email',), 'fa-envelope-circle-check', 10,
         'Domain protection from the DNS records Clientst0r already stores, filtering, mailbox security and '
         'procedures.'),
    Area('cloud', 'Cloud, SaaS and data protection', ('cloud_saas', 'data_protection'), 'fa-cloud', 11,
         'Tenants, SaaS applications, sharing and data protection. Microsoft Secure Score is shown separately and '
         'never replaces the risk score.'),
))
AREA_FOR_CATEGORY = {c: a.slug for a in AREAS.values() for c in a.categories}

ANSWER_FIELDS = ('state', 'coverage_numerator', 'coverage_denominator', 'enforcement', 'protection_states',
                 'evidence_source', 'observed_at', 'freshness_limit_days', 'compensating', 'justification',
                 'evidence_summary', 'notes')
PREFILL_FIELDS = ('state', 'coverage_numerator', 'coverage_denominator', 'enforcement', 'protection_states',
                  'evidence_source', 'observed_at', 'freshness_limit_days', 'source_connected', 'evidence_summary',
                  'evidence_confidence')
# Provenances a pre-fill may replace (with detail['prefill'] set for the latter two).
_PREFILL_OWNED = ('integration_observed', 'manual')


def get_area(slug):
    area = AREAS.get(slug)
    if area is None:
        raise Http404('No such area.')
    return area


def controls_for(area):
    from ..models import ControlDefinition
    return (ControlDefinition.objects.filter(category__in=area.categories, is_active=True)
            .order_by('sort_order', 'pk'))


def scope_kwargs(scope_kind='customer', location=None, zone=None, external_service=None, asset=None,
                 population=''):
    return {'scope_kind': scope_kind, 'location': location, 'zone': zone, 'external_service': external_service,
            'asset': asset, 'population': (population or '').strip()[:80]}


def _scope_key(kw):
    from ..models.controls import scope_key_for
    return scope_key_for(kw['scope_kind'], getattr(kw['location'], 'pk', kw['location']),
                         getattr(kw['zone'], 'pk', kw['zone']),
                         getattr(kw['external_service'], 'pk', kw['external_service']),
                         getattr(kw['asset'], 'pk', kw['asset']), kw['population'])


def get_row(org, control, scope=None, create=False):
    """The ControlAssessment of `control` at `scope` (unsaved new row when
    `create` and none exists, else None)."""
    from ..models import ControlAssessment
    scope = scope or scope_kwargs()
    row = ControlAssessment.objects.filter(organization=org, control=control, scope_key=_scope_key(scope)).first()
    if row is None and create:
        row = ControlAssessment(organization=org, control=control, **scope)
    return row


def _snapshot(row):
    out = {f: getattr(row, f) for f in ANSWER_FIELDS}
    out['observed_at'] = out['observed_at'].isoformat() if out['observed_at'] else None
    out['provenance'] = row.provenance
    out['accepted_risk'] = row.accepted_risk
    return out


def _supersede(obs):
    """Mark the older live observations of the same control row and adapter
    as superseded by `obs` (append-only history)."""
    from ..models import Observation
    (Observation.objects.filter(organization_id=obs.organization_id, control_id=obs.control_id,
                                control_assessment_id=obs.control_assessment_id, asset_id=obs.asset_id,
                                adapter_key=obs.adapter_key, superseded_by__isnull=True)
     .exclude(pk=obs.pk).update(superseded_by=obs))


_POSITIVE = ('verified_effective', 'enabled_unverified', 'partially_implemented', 'monitoring_only',
             'compensating_control')


def derive_state(control, row):
    """State rules applied to a technician's answer:

    * a coverage control answered with numbers and state Unknown takes the
      state the numbers imply (all / some / none covered);
    * a critical-override control measured at 0 of N is Missing, so the
      override can trigger;
    * "Privileged cloud accounts with MFA" with any privileged account not
      covered is Missing: privileged cloud accounts without MFA map to the
      ``privileged_cloud_without_mfa`` override (the per-population
      administrative MFA row in identity keeps partial credit instead)."""
    num, den = row.coverage_numerator, row.coverage_denominator
    if num is None or not den:
        return
    if row.state == 'unknown' and control.measures_coverage:
        row.state = coverage_state(num, den) or row.state
    if control.critical_override and num == 0 and row.state in _POSITIVE:
        row.state = 'missing'
    if (control.critical_override == 'privileged_cloud_without_mfa' and control.category == 'cloud_saas'
            and num < den and row.state in _POSITIVE):
        row.state = 'missing'


def save_answer(user, org, control, scope, values, *, verify=False, request=None, detail=None):
    """Store a technician's answer. Returns the saved row. Raises
    PermissionDenied or ValidationError."""
    from ..models import Observation
    if control.category not in AREA_FOR_CATEGORY:
        raise ValidationError('This control belongs to another area.')
    if not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Recording an answer needs the "Edit assessments" permission.')
    if (verify or values.get('state') == 'verified_effective') and not access.has_perm(user, org, VERIFY_PERM):
        raise PermissionDenied('Verifying a control needs the "Verify controls" permission.')
    now = timezone.now()
    with transaction.atomic():
        row = get_row(org, control, scope, create=True)
        is_new = row.pk is None
        before = {} if is_new else _snapshot(row)
        for name in ANSWER_FIELDS:
            if name in values:
                setattr(row, name, values[name])
        if row.state != 'not_applicable':
            row.not_applicable_by = None
        elif before.get('state') != 'not_applicable' or row.not_applicable_by_id is None:
            row.not_applicable_by = user
        if row.coverage_numerator is not None and row.coverage_denominator is None:
            raise ValidationError({'coverage_denominator': 'Enter the total as well.'})
        derive_state(control, row)
        if row.observed_at is None and row.state != 'unknown':
            row.observed_at = now
        row.set_provenance('technician_verified' if verify else 'manual',
                           sources=[{'type': 'user', 'id': user.pk, 'label': user.get_username()}])
        if verify:
            row.confirmed_by = user
            row.confirmed_at = now
            row.last_verified_at = now
            row.verified_by = user
            row.evidence_source = 'technician'
        row.source_connected = None  # a technician's own answer has no integration behind it
        new_detail = dict(row.detail or {})
        new_detail.pop('prefill', None)
        if detail:
            new_detail.update(detail)
        row.detail = new_detail
        row.updated_by = user
        if is_new:
            row.created_by = user
        row.clean()
        row.save()
        obs = Observation.objects.create(
            organization=org, control=control, control_assessment=row, asset=row.asset,
            external_service=row.external_service,
            source='technician_verification' if verify else 'manual', observed_at=row.observed_at or now,
            normalized_status=row.state, confidence=80 if verify else 60, is_confirmed=bool(verify),
            raw_payload={'coverage': [row.coverage_numerator, row.coverage_denominator],
                         'enforcement': row.enforcement, 'protection_states': list(row.protection_states or [])},
            note=(row.evidence_summary or '')[:2000], created_by=user, updated_by=user)
        _supersede(obs)
        changes = audit.diff(before, _snapshot(row))
        audit.record(user, 'create' if is_new else 'update', row,
                     f'{control.title} ({row.scope_key}) recorded', event='threat_control_answered',
                     organization=org, request=request, changes=changes,
                     extra={'control': control.key, 'scope': row.scope_key, 'verified': bool(verify)})
    return row


@dataclass
class Proposal:
    """A pre-fill value for one control at one scope, read from a local record."""
    control_key: str
    values: dict
    sources: list
    note: str = ''
    scope: dict = field(default_factory=scope_kwargs)
    provenance: str = 'integration_observed'   # 'manual' for documentation records
    observation_source: str = 'integration'    # vocab.OBSERVATION_SOURCES
    last_sync_at: object = None
    raw_payload: dict = field(default_factory=dict)
    detail: dict = field(default_factory=dict)


def _owned_by_prefill(row):
    if row.pk is None or row.provenance == 'unknown':
        return True
    return row.provenance in _PREFILL_OWNED and bool((row.detail or {}).get('prefill'))


def apply_proposals(org, user, proposals, adapter_key, *, request=None, now=None):
    """Write pre-fill proposals. Returns {'updated': n, 'kept': n,
    'observations': n, 'missing_controls': [...]}. `user` may be None for a
    background job (the caller checked the module switch); a user needs
    ``threat_edit_assessments`` at the customer."""
    from ..models import ControlDefinition, Observation
    if user is not None and not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Refreshing from synced records needs the "Edit assessments" permission.')
    now = now or timezone.now()
    defs = {d.key: d for d in ControlDefinition.objects.filter(key__in={p.control_key for p in proposals})}
    summary = {'updated': 0, 'kept': 0, 'observations': 0, 'missing_controls': []}
    with transaction.atomic():
        for p in proposals:
            control = defs.get(p.control_key)
            if control is None or not control.is_active:
                summary['missing_controls'].append(p.control_key)
                continue
            row = get_row(org, control, p.scope, create=True)
            state = p.values.get('state', 'unknown')
            if _owned_by_prefill(row):
                before = {} if row.pk is None else _snapshot(row)
                for name in PREFILL_FIELDS:
                    if name in p.values:
                        setattr(row, name, p.values[name])
                row.set_provenance(p.provenance, p.sources)
                detail = dict(row.detail or {})
                detail.update(p.detail)
                detail['prefill'] = {'adapter': adapter_key, 'at': now.isoformat(), 'note': p.note[:500]}
                row.detail = detail
                if row.pk is None:
                    row.created_by = user
                row.updated_by = user
                row.clean()
                row.save()
                if audit.diff(before, _snapshot(row)):
                    summary['updated'] += 1
            else:
                summary['kept'] += 1
            observed = p.values.get('observed_at') or now
            payload = dict(p.raw_payload)
            payload.update({'coverage': [p.values.get('coverage_numerator'), p.values.get('coverage_denominator')],
                            'enforcement': p.values.get('enforcement') or '',
                            'protection_states': list(p.values.get('protection_states') or []),
                            'source_connected': p.values.get('source_connected'),
                            'sources': p.sources})
            last = (Observation.objects.filter(organization=org, control=control, control_assessment=row,
                                               adapter_key=adapter_key, superseded_by__isnull=True)
                    .order_by('-observed_at', '-pk').first())
            if last is not None and last.normalized_status == state and last.raw_payload == _jsonable(payload) \
                    and last.observed_at == observed:
                continue
            obs = Observation.objects.create(
                organization=org, control=control, control_assessment=row, asset=row.asset,
                source=p.observation_source, adapter_key=adapter_key, observed_at=observed,
                last_sync_at=p.last_sync_at, raw_status=(p.note or state)[:120], raw_payload=_jsonable(payload),
                normalized_status=state, confidence=int(round(100 * float(p.values.get('evidence_confidence')
                                                                          or 0.7))),
                is_confirmed=False,
                fresh_until=observed + timedelta(days=int(p.values.get('freshness_limit_days') or 7)),
                evidence_reference=';'.join(f'{s.get("type")}:{s.get("id")}' for s in p.sources)[:500],
                note=p.note[:2000], created_by=user, updated_by=user)
            _supersede(obs)
            summary['observations'] += 1
        if user is not None and (summary['updated'] or summary['observations']):
            audit.record(user, 'update', org,
                         f'Pre-filled {summary["updated"]} control answer(s) from synced records ({adapter_key})',
                         event='threat_prefill', organization=org, request=request,
                         extra={'adapter': adapter_key, **{k: v for k, v in summary.items()}})
    return summary


def _jsonable(value):
    """Round-trip through JSON so stored payloads compare equal to fresh ones."""
    import json

    from django.core.serializers.json import DjangoJSONEncoder
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def coverage_state(numerator, denominator, *, absent_is_confirmed=True):
    """The control state a measured coverage implies: all covered ->
    enabled but unverified (an observation is never "verified effective"),
    some -> partially implemented, none -> missing when the measurement
    confirms absence, else unknown. None when nothing was measured."""
    if not denominator:
        return None
    if numerator >= denominator:
        return 'enabled_unverified'
    if numerator > 0:
        return 'partially_implemented'
    return 'missing' if absent_is_confirmed else 'unknown'


# --- category-level not applicable ------------------------------------------------------

def active_category_na(org, categories):
    from ..models import CategoryNotApplicable
    return {r.category: r for r in CategoryNotApplicable.objects.filter(
        organization=org, category__in=categories, approved_at__isnull=False, revoked_at__isnull=True)}


def request_category_na(user, org, category, justification, request=None):
    from ..models import CategoryNotApplicable
    if category not in AREA_FOR_CATEGORY:
        raise ValidationError('Unknown category.')
    if not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Marking a category not applicable needs the "Edit assessments" permission.')
    if not (justification or '').strip():
        raise ValidationError({'justification': 'Not applicable needs a documented justification.'})
    with transaction.atomic():
        if CategoryNotApplicable.objects.filter(organization=org, category=category,
                                                revoked_at__isnull=True).exists():
            raise ValidationError('This category already has a not-applicable request or decision.')
        row = CategoryNotApplicable(organization=org, category=category, justification=justification.strip(),
                                    requested_by=user, created_by=user, updated_by=user)
        row.full_clean()
        row.save()
        audit.record(user, 'create', row, f'{row} requested', event='threat_category_na_requested',
                     organization=org, request=request, extra={'category': category})
    return row


def approve_category_na(user, row, request=None):
    if not access.has_perm(user, row.organization, APPROVE_NA_PERM):
        raise PermissionDenied('Approving needs the "Approve exceptions" permission.')
    if row.requested_by_id == user.pk and not user.is_superuser:
        raise PermissionDenied('A request is approved by someone other than the person who made it.')
    if not row.is_pending:
        raise ValidationError('Only a pending request can be approved.')
    row.approved_by = user
    row.approved_at = timezone.now()
    row.updated_by = user
    row.save(update_fields=['approved_by', 'approved_at', 'updated_by', 'updated_at'])
    audit.record(user, 'update', row, f'{row} approved', event='threat_category_na_approved',
                 organization=row.organization, request=request, extra={'category': row.category})
    return row


def revoke_category_na(user, row, request=None):
    if not (access.has_perm(user, row.organization, APPROVE_NA_PERM)
            or (row.is_pending and row.requested_by_id == user.pk
                and access.has_perm(user, row.organization, EDIT_PERM))):
        raise PermissionDenied('Revoking needs the "Approve exceptions" permission.')
    if row.revoked_at is not None:
        raise ValidationError('Already revoked.')
    row.revoked_by = user
    row.revoked_at = timezone.now()
    row.updated_by = user
    row.save(update_fields=['revoked_by', 'revoked_at', 'updated_by', 'updated_at'])
    audit.record(user, 'update', row, f'{row} revoked', event='threat_category_na_revoked',
                 organization=row.organization, request=request, extra={'category': row.category})
    return row


def source_status(name, at, *, connected=True, stale_after=timedelta(days=7), now=None, note=''):
    """A data source line for the page: name, last sync, connected / stale."""
    now = now or timezone.now()
    stale = (not connected) or at is None or (now - at) > stale_after
    return {'name': name, 'at': at, 'connected': connected, 'stale': stale, 'note': note}


def optional_int(value) -> Optional[int]:
    try:
        return None if value in (None, '') else int(value)
    except (TypeError, ValueError):
        return None
