"""Assessment wizard workflow (118.15): the running assessment, section
progress and assignment, save and resume, comments and evidence, bulk
updates, reusable location profiles and security standards, review and
approval, expiration, and the pre-fill that calls the stage B services.

Permissions are checked here as well as in the views:
* reading: ``threat_view_details``; answering, comments, bulk updates and
  applying a reusable set: ``threat_edit_assessments``;
* starting an assessment and assigning sections: ``threat_create_assessments``;
* evidence attachments: ``threat_manage_evidence``;
* approving: ``threat_verify_controls``, by someone other than the person who
  submitted it for review (a superuser may approve their own on a
  single-administrator install).
Every step is audited.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .. import access, audit, vocab
from . import answers, sections as S

log = logging.getLogger(__name__)

VIEW_PERM = 'threat_view_details'
EDIT_PERM = 'threat_edit_assessments'
CREATE_PERM = 'threat_create_assessments'
EVIDENCE_PERM = 'threat_manage_evidence'
APPROVE_PERM = 'threat_verify_controls'
OPEN_STATUSES = ('draft', 'in_progress', 'in_review')
EVIDENCE_ENTITY = 'threat_evidence'


def _need(user, org, perm, what):
    if not access.has_perm(user, org, perm):
        raise PermissionDenied(f'{what} needs the "{perm}" permission.')


# --- the running assessment ---------------------------------------------------------------

def current(org):
    """The open assessment of the customer (newest), or None."""
    from ..models import Assessment
    return Assessment.objects.filter(organization=org, status__in=OPEN_STATUSES).order_by('-created_at').first()


def latest(org):
    from ..models import Assessment
    return Assessment.objects.filter(organization=org).order_by('-created_at').first()


def start(user, org, *, source='manual', request=None, prefill=True):
    """The open assessment, or a new one (audited). Starting one pre-fills
    from existing records (stage B services, never an outside call)."""
    from ..models import Assessment
    existing = current(org)
    if existing is not None:
        return existing
    _need(user, org, CREATE_PERM, 'Starting an assessment')
    from ..models import BusinessProfile
    profile = BusinessProfile.objects.filter(organization=org).select_related('industry_template').first()
    a = Assessment.objects.create(organization=org, status='in_progress', source=source, lead_technician=user,
                                  started_on=timezone.localdate(), created_by=user, updated_by=user,
                                  template=profile.industry_template if profile else None)
    a.assigned_technicians.add(user)
    audit.record(user, 'create', a, 'Threat & exposure assessment started', event='threat_assessment_started',
                 request=request, extra={'source': source})
    if prefill and access.has_perm(user, org, EDIT_PERM):
        run_prefill(user, org, request=request)
    return a


def section_states(assessment):
    """{section_key: WizardSectionState}, creating missing rows."""
    from ..models import WizardSectionState
    have = {s.section: s for s in WizardSectionState.objects.filter(assessment=assessment)
            .select_related('assigned_to', 'completed_by')}
    for key in S.SECTION_KEYS:
        if key not in have:
            have[key] = WizardSectionState.objects.create(organization=assessment.organization,
                                                          assessment=assessment, section=key)
    return have


def gates(states):
    return {k: (st.data or {}).get('gate', '') for k, st in states.items()}


# --- progress -------------------------------------------------------------------------

def _answered_controls(org, controls):
    from ..models import ControlAssessment
    ids = [c.pk for c in controls]
    rows = ControlAssessment.objects.filter(organization=org, control_id__in=ids, scope_kind__in=S.CONTROL_SCOPES)
    return {r.control_id: r for r in rows}


def section_rows(org, section, facts):
    """[(control, row or None)] for a control section."""
    controls = S.controls_for(section, facts.facts)
    rows = _answered_controls(org, controls)
    return [(c, rows.get(c.pk)) for c in controls]


def _is_answered(row):
    return row is not None and row.state != 'unknown'


def progress(org, assessment, facts=None, states=None):
    """Per section: shown / condition, answered and total; overall percent.
    Unknown counts as unanswered (Unknown is a valid answer, but the
    assessment is not complete while it is unknown)."""
    from ..models import BusinessProfile, ControlAssessment, DataClassificationRecord
    states = states if states is not None else section_states(assessment)
    facts = facts or S.load_facts(org, gates(states))
    profile = BusinessProfile.objects.filter(organization=org).first()
    classes = {r.classification: r for r in DataClassificationRecord.objects.filter(organization=org)}
    all_controls = {}
    for sec in S.SECTIONS.values():
        if sec.kind == 'controls':
            all_controls[sec.key] = S.controls_for(sec, facts.facts)
    ids = [c.pk for cs in all_controls.values() for c in cs]
    rows = {r.control_id: r for r in ControlAssessment.objects.filter(
        organization=org, control_id__in=ids, scope_kind='customer')}
    out = []
    total = done = 0
    for key, sec in S.SECTIONS.items():
        cond, reason = S.condition(sec, facts)
        st = states.get(key)
        if sec.kind == 'profile':
            n_total = len(answers.PROFILE_FIELDS)
            n_done = 0 if profile is None else sum(
                1 for f in answers.PROFILE_FIELDS if getattr(profile, f) not in (None, '', [], 'unknown'))
        elif sec.kind == 'classification':
            n_total = len(vocab.DATA_CLASSIFICATIONS)
            n_done = sum(1 for k, _l in vocab.DATA_CLASSIFICATIONS
                         if classes.get(k) is not None and classes[k].present is not None)
        elif sec.kind == 'external':
            n_total = max(facts.services, 1)
            n_done = facts.services if facts.services else (1 if facts.gates.get('external') == 'no' else 0)
        else:
            cs = all_controls[key]
            n_total = len(cs)
            n_done = sum(1 for c in cs if _is_answered(rows.get(c.pk)))
        shown = cond == S.SHOW
        if shown or cond == S.GATE:
            total += n_total
            done += min(n_done, n_total)
        out.append({'section': sec, 'condition': cond, 'reason': reason, 'state': st, 'answered': n_done,
                    'total': n_total, 'percent': int(100 * n_done / n_total) if n_total else 100})
    percent = int(100 * done / total) if total else 0
    if done and not percent:
        percent = 1  # something is answered: never show 0%
    return out, percent, facts


# --- assignment and status ------------------------------------------------------------------

def assign(user, assessment, section, assignee, request=None):
    from django.contrib.auth import get_user_model
    org = assessment.organization
    _need(user, org, CREATE_PERM, 'Assigning sections')
    if section not in S.SECTIONS:
        raise ValidationError('Unknown section.')
    if assignee is not None:
        if not isinstance(assignee, get_user_model()):
            raise ValidationError('Unknown technician.')
        if not access.has_perm(assignee, org, EDIT_PERM):
            raise ValidationError('That technician cannot edit assessments for this customer.')
    st = section_states(assessment)[section]
    before = st.assigned_to_id
    st.assigned_to = assignee
    st.updated_by = user
    st.save()
    if assignee is not None:
        assessment.assigned_technicians.add(assignee)
    audit.record(user, 'update', st, f'Section "{S.SECTIONS[section].title}" assigned', event='threat_wizard_assigned',
                 organization=org, request=request,
                 changes={'assigned_to': {'from': before, 'to': getattr(assignee, 'pk', None)}})
    return st


def mark_section(user, assessment, section, status, *, reason='', request=None):
    org = assessment.organization
    _need(user, org, EDIT_PERM, 'Updating the wizard')
    if status not in ('in_progress', 'done', 'skipped', 'not_started'):
        raise ValidationError('Unknown status.')
    if status == 'skipped' and not (reason or '').strip():
        raise ValidationError('Say why the section is skipped.')
    st = section_states(assessment)[section]
    before = st.status
    st.status = status
    st.skip_reason = (reason or '').strip()[:2000] if status == 'skipped' else ''
    if status in ('done', 'skipped'):
        st.completed_by, st.completed_at = user, timezone.now()
    st.updated_by = user
    st.save()
    if assessment.status == 'draft':
        type(assessment).objects.filter(pk=assessment.pk).update(status='in_progress')
    if before != status:
        audit.record(user, 'update', st, f'Section "{S.SECTIONS[section].title}": {st.get_status_display()}',
                     event='threat_wizard_section', organization=org, request=request,
                     changes={'status': {'from': before, 'to': status}})
    return st


def set_gate(user, assessment, section, answer, *, justification='', request=None):
    """Answer a section's gating question. "No" for remote access files a
    category not-applicable request (applicability.py: justification and a
    second-person approval); "no" for external services skips the section
    after confirmation."""
    from .. import applicability
    if answer not in ('yes', 'no', ''):
        raise ValidationError('Answer yes, no or unknown.')
    org = assessment.organization
    _need(user, org, EDIT_PERM, 'Answering the wizard')
    if answer == 'no' and not (justification or '').strip():
        raise ValidationError('Confirming "none" needs a short justification.')
    st = section_states(assessment)[section]
    data = dict(st.data or {})
    data['gate'] = answer
    data['gate_justification'] = (justification or '').strip()[:2000]
    st.data = data
    if answer == 'no':
        st.status = 'skipped'
        st.skip_reason = data['gate_justification']
        st.completed_by, st.completed_at = user, timezone.now()
    st.updated_by = user
    st.save()
    audit.record(user, 'update', st, f'Section "{S.SECTIONS[section].title}" gating answer: {answer or "unknown"}',
                 event='threat_wizard_gate', organization=org, request=request,
                 extra={'answer': answer, 'justification': data['gate_justification'][:500]})
    if answer == 'no' and section == 'remote':
        try:
            applicability.request_na(user, org, 'remote_access', justification, request=request)
        except ValidationError:
            pass  # an open request or decision already exists
    return st


def submit_for_review(user, assessment, request=None):
    org = assessment.organization
    _need(user, org, EDIT_PERM, 'Submitting for review')
    if assessment.status not in ('draft', 'in_progress'):
        raise ValidationError('Only an assessment in progress can be submitted for review.')
    assessment.status = 'in_review'
    assessment.completed_at = timezone.now()
    assessment.updated_by = user
    assessment.save(update_fields=['status', 'completed_at', 'updated_by', 'updated_at'])
    audit.record(user, 'update', assessment, 'Assessment submitted for review', event='threat_assessment_submitted',
                 request=request)
    return assessment


def approve(user, assessment, decision='approve', note='', request=None):
    """Approve (or send back) an assessment in review. Approval sets the
    expiry date from the reassessment interval (or the governance review
    interval when it is shorter) and the next review date."""
    org = assessment.organization
    _need(user, org, APPROVE_PERM, 'Approving an assessment')
    if assessment.status != 'in_review':
        raise ValidationError('Only an assessment in review can be approved or sent back.')
    if decision == 'approve' and assessment.updated_by_id == user.pk and not user.is_superuser:
        raise PermissionDenied('Someone other than the person who submitted it approves the assessment.')
    now = timezone.now()
    if decision == 'approve':
        days = int(access.module_settings().reassessment_interval_days)
        try:
            from ..resilience import governance_factors
            days = min(days, int(governance_factors(org).review_interval_days or days))
        except Exception:  # noqa: BLE001 - governance is optional input here
            log.exception('governance interval unavailable for %s', org.pk)
        assessment.status = 'approved'
        assessment.approved_at = now
        assessment.approved_by = user
        assessment.expires_on = timezone.localdate() + timedelta(days=days)
        assessment.next_review_on = assessment.expires_on
    elif decision == 'return':
        assessment.status = 'in_progress'
    else:
        raise ValidationError('Unknown decision.')
    assessment.notes = (assessment.notes + ('\n' if assessment.notes and note else '') + (note or '')).strip()
    assessment.save()
    audit.record(user, 'update', assessment, 'Assessment approved' if decision == 'approve'
                 else 'Assessment sent back for changes', event=f'threat_assessment_{decision}d'
                 if decision == 'approve' else 'threat_assessment_returned', request=request,
                 extra={'expires_on': str(assessment.expires_on or ''), 'note': (note or '')[:500]})
    return assessment


def expire_due(today=None):
    """Move approved assessments past their expiry date to Expired. Returns
    the number expired. Does nothing while the module is off."""
    from ..models import Assessment
    if not access.module_enabled():
        return 0
    today = today or timezone.localdate()
    n = 0
    for a in Assessment.objects.filter(status='approved', expires_on__lt=today):
        Assessment.objects.filter(pk=a.pk).update(status='expired', updated_at=timezone.now())
        audit.record(None, 'update', a, 'Assessment expired', event='threat_assessment_expired',
                     extra={'expires_on': str(a.expires_on)})
        n += 1
    return n


# --- answers from the section page -----------------------------------------------------------

def save_section(user, org, assessment, section, items, *, request=None):
    """Write the answers of one control section. `items` is a list of
    (control, values, verify). Returns (saved, errors) where errors is
    {control_key: message}. Each answer is its own transaction, so one bad
    row never loses the others (save and resume)."""
    saved, errors = [], {}
    for control, values, verify in items:
        try:
            row = answers.save_control(user, org, control, values,
                                       provenance='technician_verified' if verify else 'manual',
                                       assessment=assessment, request=request)
            saved.append(row)
        except (ValidationError, PermissionDenied) as exc:
            errors[control.key] = ' '.join(getattr(exc, 'messages', None) or [str(exc)])
    if saved:
        st = section_states(assessment)[section]
        if st.status == 'not_started':
            mark_section(user, assessment, section, 'in_progress', request=request)
    return saved, errors


def bulk_update(user, org, assessment, controls, state, *, justification='', verify=False, request=None):
    """Set several controls to one state (audited per value)."""
    if state == 'not_applicable' and not (justification or '').strip():
        raise ValidationError('Not applicable needs a justification.')
    items = [(c, {'state': state, 'justification': justification if state == 'not_applicable' else ''}, verify)
             for c in controls]
    saved, errors = [], {}
    for control, values, v in items:
        try:
            saved.append(answers.save_control(user, org, control, values,
                                              provenance='technician_verified' if v else 'manual',
                                              assessment=assessment, request=request))
        except (ValidationError, PermissionDenied) as exc:
            errors[control.key] = ' '.join(getattr(exc, 'messages', None) or [str(exc)])
    if saved:
        audit.record(user, 'update', assessment, f'Bulk update: {len(saved)} control(s) set to {state}',
                     event='threat_wizard_bulk', request=request,
                     extra={'state': state, 'controls': [r.control.key for r in saved]})
    return saved, errors


# --- comments and evidence ------------------------------------------------------------------

def add_comment(user, assessment, section, body, *, control=None, upload=None, request=None, from_customer=False):
    """A comment, with an optional evidence file. The file is checked by
    files.upload_rules.check_file, stored privately as a files.Attachment
    (entity 'threat_evidence', served only to holders of threat_view_details
    at the customer) and recorded as an observation of the control."""
    from ..models import Observation, WizardComment
    org = assessment.organization
    if not from_customer:
        _need(user, org, EDIT_PERM, 'Commenting')
        if upload is not None:
            _need(user, org, EVIDENCE_PERM, 'Attaching evidence')
    body = (body or '').strip()
    if not body and upload is None:
        raise ValidationError('Write a comment or attach a file.')
    att = obs = None
    with transaction.atomic():
        if upload is not None:
            att = store_evidence(user, org, assessment, upload, body)
            if control is not None:
                row = None
                from ..models import ControlAssessment
                row = ControlAssessment.objects.filter(organization=org, control=control,
                                                       scope_kind='customer').first()
                obs = Observation.objects.create(
                    organization=org, control=control, control_assessment=row,
                    source='customer_self_reported' if from_customer else 'manual', observed_at=timezone.now(),
                    normalized_status=row.state if row else 'unknown', confidence=40 if from_customer else 60,
                    attachment=att, evidence_reference=f'files.Attachment:{att.pk}', note=body[:2000],
                    created_by=user, updated_by=user)
        c = WizardComment.objects.create(organization=org, assessment=assessment, section=section, control=control,
                                         body=body[:8000], attachment=att, observation=obs,
                                         from_customer=from_customer, created_by=user, updated_by=user)
        audit.record(user, 'create', c, f'Comment on "{section}"' + (' with evidence' if att else ''),
                     event='threat_wizard_comment', organization=org, request=request,
                     extra={'control': getattr(control, 'key', ''), 'attachment': getattr(att, 'pk', None)})
    return c


def store_evidence(user, org, assessment, upload, description=''):
    from files.models import Attachment
    from files.upload_rules import check_file, content_type_for
    content = upload.read()
    upload.seek(0)
    name = (getattr(upload, 'name', '') or 'evidence')[:200]
    why = check_file(name, content, getattr(upload, 'content_type', '') or '')
    if why:
        raise ValidationError(f'The file was refused: {why}.')
    return Attachment.objects.create(
        organization=org, entity_type=EVIDENCE_ENTITY, entity_id=assessment.pk, file=upload,
        original_filename=name, file_size=len(content), content_type=content_type_for(name),
        uploaded_by=user, description=(description or '')[:500])


# --- reusable location profiles and security standards ---------------------------------------

def apply_answer_set(user, org, answer_set, *, location=None, assessment=None, request=None):
    """Apply a reusable set. A security standard writes customer-wide
    answers; a location profile writes the location-scope answers of one of
    the customer's locations. Answers are `manual` (a person chose to apply
    them) and replace earlier values only where the set has one. Returns
    (written, skipped_keys)."""
    from ..models import ControlDefinition
    _need(user, org, EDIT_PERM, 'Applying a reusable set')
    if not answer_set.is_active:
        raise ValidationError('This set is inactive.')
    controls = {c.key: c for c in ControlDefinition.objects.filter(key__in=list(answer_set.answers or {}),
                                                                    is_active=True)}
    written, skipped = [], []
    if answer_set.kind == 'location':
        from ..inputs import customer_locations
        if location is None or not customer_locations(org).filter(pk=location.pk).exists():
            raise ValidationError('Choose one of the customer\'s locations.')
        from ..network import save_control as net_save
        from ..resilience.capture import save_answer as res_save
    for key, val in (answer_set.answers or {}).items():
        control = controls.get(key)
        if control is None or not isinstance(val, dict):
            skipped.append(key)
            continue
        values = {'state': val.get('state') or 'unknown', 'justification': val.get('justification') or '',
                  'evidence_summary': f'Applied from "{answer_set.name}"'}
        try:
            if answer_set.kind == 'standard':
                if control.default_scope not in S.CONTROL_SCOPES:
                    skipped.append(key)
                    continue
                written.append(answers.save_control(user, org, control, values, assessment=assessment,
                                                    scope_kind=control.default_scope, request=request))
            else:
                if control.default_scope != 'location':
                    skipped.append(key)
                    continue
                if control.category == 'internal_network':
                    row, _c = net_save(org, user, control, {'scope_kind': 'location', 'location': location}, values,
                                       request=request, assessment=assessment)
                else:
                    row = res_save(user, org, control, 'location', location, values, request=request)
                written.append(row)
        except (ValidationError, PermissionDenied) as exc:
            log.info('reusable set %s: %s skipped (%s)', answer_set.pk, key, exc)
            skipped.append(key)
    audit.record(user, 'update', answer_set, f'Applied "{answer_set.name}" ({len(written)} answers)',
                 event='threat_answer_set_applied', organization=org, request=request,
                 extra={'location': getattr(location, 'pk', None), 'written': len(written), 'skipped': skipped})
    return written, skipped


def answer_set_controls(kind):
    """Controls a reusable set of `kind` may hold."""
    from ..models import ControlDefinition
    qs = ControlDefinition.objects.filter(is_active=True)
    if kind == 'location':
        qs = qs.filter(default_scope='location')
    else:
        qs = qs.filter(default_scope__in=S.CONTROL_SCOPES)
    return list(qs.order_by('category', 'sort_order', 'pk'))


# --- pre-fill ---------------------------------------------------------------------------

def run_prefill(user, org, request=None):
    """Pre-fill from records Clientst0r already holds by calling each stage B
    pre-fill service (never an outside call). None of them overwrites an
    answer a person, a customer or AI gave. Returns {area: summary}."""
    from ..models import BusinessProfile, ExternalService
    out = {}

    def run(name, fn):
        try:
            out[name] = fn()
        except (PermissionDenied, ValidationError) as exc:
            out[name] = f'skipped: {exc}'
        except Exception as exc:  # noqa: BLE001 - one area never blocks the rest
            log.exception('wizard pre-fill %s failed for %s', name, org.pk)
            out[name] = f'failed: {exc.__class__.__name__}'

    from .. import prefill as profile_prefill

    def profile():
        with transaction.atomic():
            p = BusinessProfile.objects.filter(organization=org).first() or BusinessProfile(organization=org,
                                                                                             created_by=user)
            written = profile_prefill.prefill_profile(p, user, request)
            for svc in ExternalService.objects.filter(organization=org, is_archived=False).prefetch_related(
                    'website_monitors', 'hostnames', 'assets'):
                written += profile_prefill.prefill_service(svc, user, request)
        return len(written)
    run('profile', profile)
    from ..coverage import refresh
    for area in ('identity', 'endpoint', 'email', 'cloud'):
        run(area, lambda area=area: refresh.run(area, org, user, request=request).get('updated', 0))
    from .. import network
    run('network', lambda: network.apply_prefill(org, user, request)[0])
    from ..resilience import backup, capture as res_capture, governance, monitoring
    for area, mod in (('backup', backup), ('monitoring', monitoring), ('governance', governance)):
        run(area, lambda area=area, mod=mod: len(res_capture.apply_suggestions(user, org, mod.suggestions(org),
                                                                                area=area, request=request)[0]))
    from .. import remote_access

    def remote():
        remote_access.detect(org, user=user, request=request)
        return remote_access.derive_controls(org, user=user)
    run('remote', remote)
    return out
