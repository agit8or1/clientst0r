"""Control capture shared by the backup, monitoring and governance pages
(118.12-118.14).

* `area_rows(org, area, suggestions)` lists every control of the area's
  categories at its scopes (customer-wide, or one row per location for
  location-scoped controls), with the stored answer and the pre-fill
  suggestion beside it.
* `save_answer(...)` writes one technician answer into ControlAssessment,
  appends an Observation and records an audit entry with before and after
  values.
* `apply_suggestions(...)` writes pre-fill suggestions, but never over a value
  a person entered: only into rows that are missing, still unknown, or were
  written by an earlier pre-fill (``detail['prefill']``).
* `request_category_na` / `decide_category_na` handle category-level not
  applicable with justification and a second person's approval.

Nothing here reads an outside service; pre-fill reads local records only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from .. import access, audit, vocab

AREAS = {
    'backup': {'title': 'Backup and disaster recovery', 'categories': ('backup',), 'icon': 'fas fa-database',
               'id': '118.12'},
    'monitoring': {'title': 'Monitoring and incident response', 'categories': ('monitoring',),
                   'icon': 'fas fa-satellite-dish', 'id': '118.13'},
    'governance': {'title': 'Physical, third-party, human risk and governance',
                   'categories': ('physical', 'third_party', 'human', 'governance'), 'icon': 'fas fa-landmark',
                   'id': '118.14'},
}

VIEW_PERM = 'threat_view_details'
EDIT_PERM = 'threat_edit_assessments'
VERIFY_PERM = 'threat_verify_controls'
APPROVE_NA_PERM = 'threat_approve_exceptions'
SENSITIVE_PERM = 'threat_view_sensitive'

STATE_TONES = {'verified_effective': 'done', 'enabled_unverified': 'info', 'partially_implemented': 'warn',
               'compensating_control': 'warn', 'monitoring_only': 'warn', 'stale': 'warn', 'missing': 'danger',
               'misconfigured': 'danger', 'failed': 'danger', 'accepted_risk': 'danger', 'unknown': 'neutral',
               'not_applicable': 'neutral'}
PROVENANCE_LABELS = dict(vocab.PROVENANCE_CHOICES)


def state_tone(state):
    return STATE_TONES.get(state, 'neutral')

# Answer fields copied into the audit diff.
AUDITED_FIELDS = ('state', 'coverage_numerator', 'coverage_denominator', 'protection_states', 'evidence_source',
                  'observed_at', 'evidence_summary', 'justification', 'notes', 'provenance', 'source_connected',
                  'freshness_limit_days', 'detail')


@dataclass
class Suggestion:
    """A pre-fill value read from an existing local record. `provenance` is
    integration_observed for synced data and manual for a documentation
    record; `source_connected=False` marks a stale or disconnected source,
    which the engine and the page read as stale, never as healthy."""
    control_key: str
    state: str
    summary: str
    provenance: str = 'manual'
    sources: list = field(default_factory=list)
    scope_kind: str = 'customer'
    location_id: Optional[int] = None
    coverage_numerator: Optional[int] = None
    coverage_denominator: Optional[int] = None
    observed_at: Optional[datetime] = None
    source_connected: Optional[bool] = None
    freshness_limit_days: Optional[int] = None

    @property
    def evidence_source(self):
        return 'integration' if self.provenance == 'integration_observed' else 'document'

    @property
    def scope_key(self):
        from ..models.controls import scope_key_for
        return scope_key_for(self.scope_kind, location_id=self.location_id)

    @property
    def is_stale(self):
        return self.source_connected is False

    @property
    def state_label(self):
        return vocab.CONTROL_STATE_LABELS.get(self.state, self.state)

    @property
    def tone(self):
        return state_tone(self.state)

    @property
    def provenance_label(self):
        return PROVENANCE_LABELS.get(self.provenance, self.provenance)


@dataclass
class Row:
    control: object
    scope_kind: str
    scope_param: str
    scope_label: str
    assessment: object = None
    suggestion: Optional[Suggestion] = None
    inapplicable_reason: str = ''

    @property
    def display_state(self):
        return self.assessment.display_state if self.assessment else 'unknown'

    @property
    def state_label(self):
        return vocab.CONTROL_STATE_LABELS.get(self.display_state, self.display_state)

    @property
    def tone(self):
        return state_tone(self.display_state)

    @property
    def provenance_label(self):
        return PROVENANCE_LABELS.get(self.assessment.provenance, '') if self.assessment else ''


def area_or_404(area):
    if area not in AREAS:
        raise Http404('No such page.')
    return AREAS[area]


def controls_for(area):
    from ..models import ControlDefinition
    return list(ControlDefinition.objects.filter(category__in=AREAS[area]['categories'], is_active=True)
                .order_by('sort_order', 'key'))


def _locations(org):
    from locations.models import Location
    return list(Location.objects.filter(organization=org).order_by('name').only('id', 'name'))


def parse_scope(org, value):
    """'customer' | 'location:<id>' -> (scope_kind, location or None), 404 for
    a location of another customer."""
    value = (value or 'customer').strip()
    if value == 'customer':
        return 'customer', None
    kind, _sep, pk = value.partition(':')
    if kind == 'location' and pk.isdigit():
        from locations.models import Location
        loc = Location.objects.filter(organization=org, pk=int(pk)).first()
        if loc is not None:
            return 'location', loc
    raise Http404('No such scope.')


def scope_param(scope_kind, location=None):
    return f'location:{location.pk}' if scope_kind == 'location' and location is not None else 'customer'


def inapplicable_reason(control, facts):
    """A control applies unless one of its facts is known to be false."""
    for fact in control.applies_when or []:
        if facts.get(fact) is False:
            return dict(vocab.APPLICABILITY_FACTS).get(fact, fact)
    return ''


def area_rows(org, area, suggestions=(), facts=None):
    """[{category, label, groups: [{group, rows}]}] for the area page."""
    from ..models import ControlAssessment
    facts = facts or {}
    controls = controls_for(area)
    locations = _locations(org)
    stored = {}
    for ca in (ControlAssessment.objects.filter(organization=org, control__in=controls)
               .select_related('control', 'location')):
        stored[(ca.control_id, ca.scope_key)] = ca
    by_key = {}
    for s in suggestions:
        by_key[(s.control_key, s.scope_key)] = s
    out, index = [], {}
    for control in controls:
        cat = control.category
        if cat not in index:
            index[cat] = {'category': cat, 'label': vocab.CATEGORY_LABELS.get(cat, cat), 'groups': [],
                          '_groups': {}}
            out.append(index[cat])
        entry = index[cat]
        if control.group not in entry['_groups']:
            grp = {'group': control.group, 'rows': []}
            entry['_groups'][control.group] = grp
            entry['groups'].append(grp)
        scopes = [('customer', None)]
        if control.default_scope == 'location' and locations:
            scopes = [('location', loc) for loc in locations]
        seen = set()
        reason = inapplicable_reason(control, facts)
        for kind, loc in scopes:
            from ..models.controls import scope_key_for
            key = scope_key_for(kind, location_id=loc.pk if loc else None)
            seen.add(key)
            entry['_groups'][control.group]['rows'].append(Row(
                control=control, scope_kind=kind, scope_param=scope_param(kind, loc),
                scope_label=loc.name if loc else 'Whole customer', assessment=stored.get((control.pk, key)),
                suggestion=by_key.get((control.key, key)), inapplicable_reason=reason))
        # Rows stored at another supported scope stay visible.
        for (cid, key), ca in stored.items():
            if cid == control.pk and key not in seen and ca.scope_kind in ('customer', 'location'):
                entry['_groups'][control.group]['rows'].append(Row(
                    control=control, scope_kind=ca.scope_kind, scope_param=scope_param(ca.scope_kind, ca.location),
                    scope_label=ca.location.name if ca.location_id else 'Whole customer', assessment=ca,
                    inapplicable_reason=reason))
    for entry in out:
        entry.pop('_groups')
    return out


def summary_counts(sections):
    counts = {'total': 0, 'answered': 0, 'unknown': 0, 'stale': 0, 'not_applicable': 0}
    for sec in sections:
        for grp in sec['groups']:
            for row in grp['rows']:
                counts['total'] += 1
                state = row.display_state
                if state == 'unknown':
                    counts['unknown'] += 1
                else:
                    counts['answered'] += 1
                if state == 'stale':
                    counts['stale'] += 1
                if state == 'not_applicable':
                    counts['not_applicable'] += 1
    return counts


def _snapshot(ca):
    data = {}
    for f in AUDITED_FIELDS:
        v = getattr(ca, f)
        data[f] = v.isoformat() if hasattr(v, 'isoformat') else v
    return data


def _get_row(org, control, scope_kind, location):
    from ..models import ControlAssessment
    from ..models.controls import scope_key_for
    key = scope_key_for(scope_kind, location_id=location.pk if location else None)
    ca = ControlAssessment.objects.select_for_update().filter(organization=org, control=control,
                                                              scope_key=key).first()
    if ca is None:
        ca = ControlAssessment(organization=org, control=control, scope_kind=scope_kind, location=location)
    return ca


def _supersede_and_add(ca, **obs):
    from ..models import Observation
    prev = Observation.objects.filter(organization=ca.organization, control_assessment=ca,
                                      superseded_by__isnull=True).order_by('-observed_at', '-pk').first()
    new = Observation.objects.create(organization=ca.organization, control=ca.control, control_assessment=ca, **obs)
    if prev is not None:
        Observation.objects.filter(pk=prev.pk).update(superseded_by=new)
    return new


def save_answer(user, org, control, scope_kind, location, data, *, verify=False, request=None):
    """Write one answer. `data` holds the ControlAnswerForm cleaned fields.
    Raises PermissionDenied / ValidationError."""
    if not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Editing an assessment needs threat_edit_assessments.')
    if verify and not access.has_perm(user, org, VERIFY_PERM):
        raise PermissionDenied('Verifying a control needs threat_verify_controls.')
    now = timezone.now()
    with transaction.atomic():
        ca = _get_row(org, control, scope_kind, location)
        created = ca.pk is None
        before = {} if created else _snapshot(ca)
        for f in ('state', 'coverage_numerator', 'coverage_denominator', 'evidence_summary', 'justification',
                  'notes'):
            if f in data:
                setattr(ca, f, data[f] if data[f] is not None or f.startswith('coverage') else '')
        ca.protection_states = list(data.get('protection_states') or [])
        ca.evidence_source = data.get('evidence_source') or 'technician'
        ca.observed_at = data.get('observed_at') or now
        detail = dict(ca.detail or {})
        detail.pop('prefill', None)  # a person's answer replaces a pre-filled one
        for k, v in (data.get('detail') or {}).items():
            if v in (None, ''):
                detail.pop(k, None)
            else:
                detail[k] = v
        ca.detail = detail
        # A manual answer is not an integration observation.
        ca.source_connected = None
        ca.freshness_limit_days = None
        if verify:
            ca.set_provenance('technician_verified')
            ca.confirmed_by = user
            ca.confirmed_at = now
            ca.last_verified_at = now
            ca.verified_by = user
        else:
            ca.set_provenance('manual')
        if ca.state == 'not_applicable':
            ca.not_applicable_by = user
        else:
            ca.not_applicable_by = None
        if created:
            ca.created_by = user
        ca.updated_by = user
        ca.full_clean(exclude=['scope_key'])
        ca.save()
        _supersede_and_add(ca, source='technician_verification' if verify else 'manual', observed_at=ca.observed_at,
                           normalized_status=ca.state, confidence=80 if verify else 60, is_confirmed=bool(verify),
                           evidence_reference='', note=(ca.evidence_summary or '')[:2000], created_by=user)
        changes = audit.diff(before, _snapshot(ca))
        if changes:
            audit.record(user, 'create' if created else 'update', ca,
                         f'{control.title} @ {ca.scope_key}: {vocab.CONTROL_STATE_LABELS.get(ca.state, ca.state)}',
                         event='threat_control_answered', organization=org, request=request, changes=changes)
    return ca


def apply_suggestions(user, org, suggestions, *, area, request=None):
    """Write pre-fill suggestions. Returns (written, skipped)."""
    from ..models import ControlDefinition
    if not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Applying pre-fill needs threat_edit_assessments.')
    controls = {c.key: c for c in ControlDefinition.objects.filter(key__in={s.control_key for s in suggestions})}
    written, skipped = [], []
    now = timezone.now()
    with transaction.atomic():
        for s in suggestions:
            control = controls.get(s.control_key)
            if control is None:
                continue
            location = None
            if s.scope_kind == 'location':
                from locations.models import Location
                location = Location.objects.filter(organization=org, pk=s.location_id).first()
                if location is None:
                    continue
            ca = _get_row(org, control, s.scope_kind, location)
            prefilled = bool((ca.detail or {}).get('prefill'))
            untouched = ca.pk is None or (ca.state == 'unknown' and ca.provenance == 'unknown')
            if not (untouched or prefilled):
                skipped.append(s)
                continue
            before = {} if ca.pk is None else _snapshot(ca)
            created = ca.pk is None
            ca.state = s.state
            ca.coverage_numerator = s.coverage_numerator
            ca.coverage_denominator = s.coverage_denominator
            ca.evidence_source = s.evidence_source
            ca.observed_at = s.observed_at or now
            ca.source_connected = s.source_connected if s.provenance == 'integration_observed' else None
            ca.freshness_limit_days = s.freshness_limit_days
            ca.evidence_summary = s.summary[:4000]
            ca.set_provenance(s.provenance, s.sources)
            detail = dict(ca.detail or {})
            detail['prefill'] = {'at': now.isoformat(), 'area': area}
            ca.detail = detail
            if created:
                ca.created_by = user
            ca.updated_by = user
            ca.full_clean(exclude=['scope_key'])
            ca.save()
            first = (s.sources or [{}])[0]
            _supersede_and_add(
                ca, source='integration' if s.provenance == 'integration_observed' else 'clientst0r_record',
                adapter_key=f'prefill.{area}', observed_at=ca.observed_at,
                last_sync_at=s.observed_at if s.provenance == 'integration_observed' else None,
                normalized_status=s.state, confidence=60 if s.source_connected is not False else 20,
                is_confirmed=s.source_connected is not False,
                evidence_reference=f"{first.get('type', '')}:{first.get('id', '')}"[:500] if first else '',
                raw_payload={'sources': s.sources[:20]}, note=s.summary[:2000], created_by=user)
            changes = audit.diff(before, _snapshot(ca))
            if changes:
                audit.record(user, 'create' if created else 'update', ca,
                             f'Pre-filled {control.title} @ {ca.scope_key} from existing records',
                             event='threat_control_prefilled', organization=org, request=request, changes=changes)
            written.append(ca)
    return written, skipped


# --- category-level not applicable ----------------------------------------------------

def open_category_decisions(org, categories):
    from ..models import CategoryApplicability
    return {r.category: r for r in CategoryApplicability.objects.filter(
        organization=org, category__in=categories, status__in=('pending', 'approved')).select_related(
        'requested_by', 'decided_by')}


def request_category_na(user, org, category, justification, *, request=None):
    from ..models import CategoryApplicability
    if not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Marking a category not applicable needs threat_edit_assessments.')
    row = CategoryApplicability(organization=org, category=category, justification=(justification or '').strip(),
                                requested_by=user, created_by=user, updated_by=user)
    row.full_clean()
    with transaction.atomic():
        if CategoryApplicability.objects.select_for_update().filter(
                organization=org, category=category, status__in=('pending', 'approved')).exists():
            raise ValidationError('This category already has an open not-applicable decision.')
        row.save()
        audit.record(user, 'create', row, f'Requested: {row}', event='threat_category_na_requested',
                     organization=org, request=request, extra={'justification': row.justification})
    return row


def decide_category_na(user, row, decision, note='', *, request=None):
    """decision: approve | reject | revoke."""
    org = row.organization
    if decision not in ('approve', 'reject', 'revoke'):
        raise ValidationError('Unknown decision.')
    if decision == 'revoke':
        if not (access.has_perm(user, org, APPROVE_NA_PERM) or access.has_perm(user, org, EDIT_PERM)):
            raise PermissionDenied('Revoking needs threat_edit_assessments.')
        if row.status not in ('pending', 'approved'):
            raise ValidationError('Only an open decision can be revoked.')
        new_status = 'revoked'
    else:
        if not access.has_perm(user, org, APPROVE_NA_PERM):
            raise PermissionDenied('Approving needs threat_approve_exceptions.')
        if row.status != 'pending':
            raise ValidationError('Only a pending request can be decided.')
        if row.requested_by_id == user.pk and not user.is_superuser:
            raise PermissionDenied('Another person must approve a not-applicable request.')
        new_status = 'approved' if decision == 'approve' else 'rejected'
    with transaction.atomic():
        before = row.status
        row.status = new_status
        row.decided_by = user
        row.decided_at = timezone.now()
        row.decision_note = (note or '')[:500]
        row.updated_by = user
        row.save()
        audit.record(user, 'update', row, f'{row}', event=f'threat_category_na_{new_status}', organization=org,
                     request=request, changes={'status': {'from': before, 'to': new_status}})
    return row


def engine_applicability(org):
    """Approved category decisions as engine inputs."""
    from ..models import CategoryApplicability
    return tuple(r.to_engine() for r in CategoryApplicability.objects.filter(
        organization=org, status='approved').select_related('decided_by').order_by('category'))
