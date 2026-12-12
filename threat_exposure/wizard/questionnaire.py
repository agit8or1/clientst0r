"""Customer questionnaires answered through the portal (118.15, section 26),
behind the "Customer questionnaires" switch (``questionnaires_enabled``).

A technician (``threat_edit_assessments``) sends a questionnaire to one portal
user of the customer. The portal user answers the business profile, the data
classification and the customer-answerable control sections. Every answer is
written with provenance ``customer_self_reported`` (wizard.answers), never as
verified, and stays labelled until a technician confirms it
(``threat_exposure.provenance.confirm``). An answer that would replace a
technician's or an integration's value is kept as an observation and in
``Questionnaire.responses`` only.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from .. import access, audit, vocab
from . import answers, sections as S, service

SWITCH = 'questionnaires_enabled'
# States a customer may report: plain-language choices, never "verified".
CUSTOMER_STATES = (
    ('unknown', 'I don\'t know'),
    ('enabled_unverified', 'Yes, in place'),
    ('partially_implemented', 'Partly'),
    ('missing', 'No'),
)
CUSTOMER_STATE_KEYS = frozenset(k for k, _l in CUSTOMER_STATES)


def enabled():
    return access.feature_enabled(SWITCH)


def is_member(user, org):
    from accounts.models import Membership
    return Membership.objects.filter(user=user, organization=org, is_active=True).exists()


def send(user, org, recipient, section_keys, *, message='', due_on=None, request=None):
    from ..models import Questionnaire
    if not enabled():
        raise PermissionDenied('Customer questionnaires are turned off.')
    if not access.has_perm(user, org, service.EDIT_PERM):
        raise PermissionDenied('Sending a questionnaire needs the "Edit assessments" permission.')
    if recipient is None or not is_member(recipient, org):
        raise ValidationError('Choose a portal user of this customer.')
    keys = [k for k in section_keys if k in S.CUSTOMER_SECTIONS]
    if not keys:
        raise ValidationError('Choose at least one section.')
    assessment = service.start(user, org, request=request, prefill=False) \
        if access.has_perm(user, org, service.CREATE_PERM) else service.current(org)
    q = Questionnaire.objects.create(organization=org, assessment=assessment, sections=keys, recipient=recipient,
                                     message=(message or '')[:4000], due_on=due_on, created_by=user, updated_by=user)
    audit.record(user, 'create', q, f'Questionnaire sent to {recipient.get_username()}',
                 event='threat_questionnaire_sent', request=request, extra={'sections': keys})
    return q


def for_portal_user(user, org):
    from ..models import Questionnaire
    return Questionnaire.objects.filter(organization=org, recipient=user).order_by('-created_at')


def questions(q):
    """[(section, controls)] the customer answers, current facts applied."""
    facts = S.load_facts(q.organization)
    out = []
    for key in q.sections:
        sec = S.get(key)
        if sec is None or not sec.customer_askable:
            continue
        cond, _r = S.condition(sec, facts)
        if cond == S.HIDE:
            continue
        out.append((sec, S.controls_for(sec, facts.facts)))
    return out


PORTAL_PROFILE_FIELDS = ('remote_employee_count', 'operating_hours', 'revenue_dependency',
                         'max_tolerable_downtime_hours', 'has_cyber_insurance', 'cyber_insurance_carrier',
                         'cyber_insurance_renewal', 'regulatory_requirements')


def submit(q, user, data, *, final=False, request=None):
    """Write the portal user's answers (provenance customer_self_reported).
    `data` is the POST: ctl-<key>, note-<key>, cls-<class>, pf-<field>.
    Returns (written, kept)."""
    if not enabled():
        raise PermissionDenied('Customer questionnaires are turned off.')
    if q.recipient_id != user.pk or not is_member(user, q.organization):
        raise PermissionDenied('This questionnaire is addressed to someone else.')
    if not q.is_open:
        raise ValidationError('This questionnaire is closed.')
    org = q.organization
    responses = dict(q.responses or {})
    written = kept = 0
    src = [{'type': 'portal_user', 'id': user.pk, 'label': user.get_username()},
           {'type': 'threat_exposure.Questionnaire', 'id': q.pk, 'label': q.title}]
    for sec, controls in questions(q):
        if sec.kind == 'profile':
            values = _profile_values(data)
            if values:
                responses['profile'] = {k: answers._plain(v) for k, v in values.items()}
                try:
                    answers.save_profile(None, org, values, provenance='customer_self_reported', sources=src,
                                         request=request, actor=user)
                    written += 1
                except answers.Kept:
                    kept += 1
        elif sec.kind == 'classification':
            for key, _label in vocab.DATA_CLASSIFICATIONS:
                raw = data.get(f'cls-{key}', '')
                if raw not in ('yes', 'no'):
                    continue
                present = raw == 'yes'
                responses[f'class:{key}'] = present
                try:
                    answers.save_classification(None, org, key, present, provenance='customer_self_reported',
                                                sources=src, request=request, actor=user)
                    written += 1
                except answers.Kept:
                    kept += 1
        else:
            for c in controls:
                state = data.get(f'ctl-{c.key}', '')
                if state not in CUSTOMER_STATE_KEYS or state == 'unknown':
                    continue
                note = (data.get(f'note-{c.key}') or '').strip()[:2000]
                responses[c.key] = {'state': state, 'note': note, 'at': timezone.now().isoformat()}
                try:
                    answers.save_control(None, org, c, {'state': state, 'evidence_summary': note},
                                         provenance='customer_self_reported', sources=src,
                                         assessment=q.assessment, request=request, actor=user)
                    written += 1
                except answers.Kept:
                    kept += 1
    q.responses = responses
    q.status = 'submitted' if final else 'in_progress'
    if final:
        q.submitted_at = timezone.now()
    q.updated_by = user
    q.save()
    audit.record(user, 'update', q, 'Questionnaire ' + ('submitted' if final else 'saved') + ' by the customer',
                 event='threat_questionnaire_answered', request=request,
                 extra={'written': written, 'kept': kept, 'final': final})
    return written, kept


def _profile_values(data):
    out = {}
    for f in PORTAL_PROFILE_FIELDS:
        raw = (data.get(f'pf-{f}') or '').strip()
        if not raw:
            continue
        if f in ('remote_employee_count', 'max_tolerable_downtime_hours'):
            if raw.isdigit():
                out[f] = int(raw)
        elif f == 'has_cyber_insurance':
            if raw in ('yes', 'no'):
                out[f] = raw == 'yes'
        elif f == 'revenue_dependency':
            from ..models import BusinessProfile
            if raw in {k for k, _l in BusinessProfile.REVENUE_DEPENDENCY} and raw != 'unknown':
                out[f] = raw
        elif f == 'cyber_insurance_renewal':
            from django.utils.dateparse import parse_date
            d = parse_date(raw)
            if d:
                out[f] = d
        elif f == 'regulatory_requirements':
            out[f] = [x.strip()[:100] for x in raw.split(',') if x.strip()][:20]
        else:
            out[f] = raw[:255]
    return out


def close(user, q, request=None):
    if not access.has_perm(user, q.organization, service.EDIT_PERM):
        raise PermissionDenied('Closing a questionnaire needs the "Edit assessments" permission.')
    q.status = 'closed'
    q.updated_by = user
    q.save(update_fields=['status', 'updated_by', 'updated_at'])
    audit.record(user, 'update', q, 'Questionnaire closed', event='threat_questionnaire_closed', request=request)
    return q
