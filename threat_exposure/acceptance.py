"""Risk acceptance and customer decisions (118.22, spec section 21).

Builds the decision workflow on the foundation `RiskException` (118.2) and
the records 118.17 creates from a finding ("document exception", "accept
risk", "request customer approval"). No parallel model.

Flow
* request(): a finding, a control answer or a risk recorded by hand; the
  decision asked for (accepted risk, temporary exception, declined, deferred,
  transferred to an insurer or third party), the justification, compensating
  controls, business owner and an expiry date, which is always required.
  Needs ``threat_manage_findings`` (finding) or ``threat_edit_assessments``
  (control or by hand). The row waits as Pending approval.
* approve() / reject(): an MSP approver holding ``threat_accept_risk`` who
  is NOT the requester (no exception, superusers included). Approving puts
  the decision in force: a linked finding reads Accepted risk (deferred
  keeps it open with a review date) and a linked control answer is flagged
  accepted, its technical state kept.
* request_acknowledgement() / acknowledge(): optional customer
  acknowledgement in the portal behind the "Electronic acknowledgement"
  switch, addressed to one portal user of the customer. Staff write and
  review the text before it is sent; the portal records who, when, from
  which IP and browser, and the exact text shown (with its SHA-256).
* review(): re-review by an approver (not the requester): new expiry and
  review dates. renew(): a new request from an expired, revoked or rejected
  decision. revoke(): ends a decision or withdraws a request.
* expire_due() / send_reminders(): the scheduled maintenance job
  (``manage.py threat_exposure_maintenance``).

Hard rules
* Acceptance NEVER lowers the technical score (scenario 3): the finding
  keeps counting and the control keeps its technical state. Every change
  that may alter the breakdown labels queues a recalculation; the number
  does not move.
* An expired decision reads Expired (`RiskException.effective_decision`)
  even before the job records it, reopens the finding and is recorded in
  the history (audit entry, and a snapshot when snapshots are on).
* Every step is audited with the user, time and IP address.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from . import access, audit, vocab

log = logging.getLogger('threat_exposure.acceptance')

SWITCH = 'risk_acceptance_enabled'
ACK_SWITCH = 'electronic_ack_enabled'
APPROVE_PERM = 'threat_accept_risk'
VIEW_PERM = 'threat_view_details'
FINDING_PERM = 'threat_manage_findings'
CONTROL_PERM = 'threat_edit_assessments'
COST_PERM = 'threat_view_costs'

REQUESTABLE = (
    ('accepted_risk', 'Accept the risk'),
    ('temporary_exception', 'Temporary exception'),
    ('declined', 'Customer declined the recommendation'),
    ('deferred', 'Customer deferred the remediation'),
    ('transferred', 'Transfer the risk (insurance or a third party)'),
)
REQUESTABLE_KEYS = frozenset(k for k, _l in REQUESTABLE)
IN_FORCE = ('accepted_risk', 'temporary_exception', 'declined', 'deferred', 'transferred')
# Decisions under which the finding reads Accepted risk and a control answer is flagged accepted.
# Deferred keeps the finding open with a review date.
ACCEPTING = ('accepted_risk', 'temporary_exception', 'declined', 'transferred')
CLOSED = ('expired', 'revoked', 'rejected')
REMINDER_DAYS = 14
EXPIRING_DAYS = 30

DISCLAIMER = ('This acknowledgement records your decision about a risk your IT provider identified. It is not '
              'legal protection, and it does not by itself show compliance with any regulation or insurance '
              'requirement.')


class AcceptanceUnavailable(Exception):
    """Risk acceptance or electronic acknowledgement is switched off."""


# --- helpers ---------------------------------------------------------------------------------------------------

def enabled():
    return access.feature_enabled(SWITCH)


def ack_enabled():
    return access.feature_enabled(ACK_SWITCH)


def _require(user, org, perm, what):
    if user is None or not access.has_perm(user, org, perm):
        raise PermissionDenied(f'{what} needs the {perm} permission for this customer.')
    if not access.is_msp_staff(user):
        raise PermissionDenied('Only MSP staff decide risk exceptions.')


def can_request(user, org):
    return access.is_msp_staff(user) and (access.has_perm(user, org, FINDING_PERM)
                                          or access.has_perm(user, org, CONTROL_PERM))


def can_approve(user, exc):
    """May `user` approve or review `exc`? Holds threat_accept_risk and is not the requester."""
    return bool(access.is_msp_staff(user) and access.has_perm(user, exc.organization_id, APPROVE_PERM)
                and exc.created_by_id != user.pk)


def text_hash(text):
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()


def detail_url(exc):
    return reverse('threat_exposure:acceptance_detail', args=[exc.organization_id, exc.pk])


def _locked(exc):
    from .models import RiskException
    return RiskException.objects.select_for_update().select_related('organization').get(pk=exc.pk)


def _queue_recalc(org, user, reason):
    from . import recalc
    recalc.request(org, reason=reason, user=user)


def _snapshot(org, reason, user=None):
    """Record the decision change in the history (118.18) when snapshots are on."""
    try:
        from . import snapshots
        return snapshots.take(org, 'manual', user=user, reason=reason[:255])
    except Exception:  # noqa: BLE001 - history never blocks a decision
        log.exception('could not take a snapshot for %s', org.pk)
        return None


def _clean_text(value, limit=None):
    value = (value or '').strip()
    return value[:limit] if limit else value


# --- request -------------------------------------------------------------------------------------------------

def request(user, org, data, *, finding=None, control_assessment=None, http_request=None):
    """A decision request awaiting approval. `data`: requested_decision,
    justification, compensating_controls, expires_on (required),
    next_review_on, business_owner, customer_representative(_name),
    transferred_to, identified_risk, business_impact, recommended_remediation,
    estimated_cost, affected_assets, supporting_documents, correspondence,
    external_service (else taken from the finding or control)."""
    from .models import RiskException
    if not enabled():
        raise AcceptanceUnavailable('Risk acceptance is turned off in the module settings.')
    if finding is not None:
        _require(user, org, FINDING_PERM, 'Requesting a decision on a finding')
    elif control_assessment is not None:
        _require(user, org, CONTROL_PERM, 'Requesting a decision on a control')
    elif not can_request(user, org):
        raise PermissionDenied('Requesting a decision needs threat_manage_findings or threat_edit_assessments.')
    for obj in (finding, control_assessment):
        if obj is not None and obj.organization_id != org.pk:
            raise ValidationError('This record belongs to another customer.')
    if control_assessment is None and finding is not None and finding.control_assessment_id:
        control_assessment = finding.control_assessment
    decision = data.get('requested_decision') or ''
    if decision not in REQUESTABLE_KEYS:
        raise ValidationError('Choose the decision to request.')
    justification = _clean_text(data.get('justification'))
    if not justification:
        raise ValidationError('Record the justification.')
    expires_on = data.get('expires_on')
    today = timezone.localdate()
    if not expires_on:
        raise ValidationError('Every decision expires: set an expiry date.')
    if expires_on <= today:
        raise ValidationError('The expiry must be in the future.')
    review_on = data.get('next_review_on')
    if review_on and review_on > expires_on:
        raise ValidationError('The next review must be on or before the expiry date.')
    if decision == 'transferred' and not _clean_text(data.get('transferred_to')):
        raise ValidationError('Name the insurer or third party the risk is transferred to.')
    if finding is not None and finding.status in ('remediated', 'false_positive'):
        raise ValidationError('This finding is closed.')
    title = _clean_text(data.get('identified_risk'), 255)
    if not title:
        if finding is not None:
            title = finding.title[:255]
        elif control_assessment is not None:
            title = f'{control_assessment.control.title} ({control_assessment.scope_key})'[:255]
    if not title:
        raise ValidationError('Describe the identified risk.')
    rep = data.get('customer_representative')
    service = data.get('external_service')
    if service is None:
        service = ((finding.external_service if finding is not None and finding.external_service_id else None)
                   or (control_assessment.external_service if control_assessment is not None
                       and control_assessment.external_service_id else None))
    if service is not None and service.organization_id != org.pk:
        raise ValidationError('This service belongs to another customer.')
    exc = RiskException(
        organization=org, finding=finding, control_assessment=control_assessment, external_service=service,
        identified_risk=title,
        requested_decision=decision, decision='pending_approval', justification=justification,
        business_impact=_clean_text(data.get('business_impact')) or (finding.business_impact if finding else ''),
        recommended_remediation=(_clean_text(data.get('recommended_remediation'))
                                 or (finding.recommended_remediation if finding else '')),
        estimated_cost=data.get('estimated_cost') if data.get('estimated_cost') is not None
        else (finding.estimated_one_time_cost if finding else None),
        compensating_controls=_clean_text(data.get('compensating_controls')),
        business_owner=_clean_text(data.get('business_owner'), 200),
        customer_representative=rep if rep is not None and rep.organization_id == org.pk else None,
        customer_representative_name=_clean_text(data.get('customer_representative_name'), 200)
        or (str(rep)[:200] if rep is not None else ''),
        transferred_to=_clean_text(data.get('transferred_to'), 200),
        decline_reason=justification if decision == 'declined' else '',
        technician=user, expires_on=expires_on, next_review_on=review_on,
        correspondence=_clean_text(data.get('correspondence')), created_by=user, updated_by=user)
    with transaction.atomic():
        exc.full_clean()
        exc.save()
        assets = list(data.get('affected_assets') or ())
        if not assets and finding is not None:
            assets = list(finding.affected_assets.all())
        assets = [a for a in assets if a.organization_id == org.pk]
        if assets:
            exc.affected_assets.add(*assets)
        docs = [d for d in (data.get('supporting_documents') or ()) if d.organization_id == org.pk]
        if docs:
            exc.supporting_documents.add(*docs)
        audit.record(user, 'create', exc, f'Decision requested ({exc.get_requested_decision_display()}) until '
                     f'{expires_on}: {title}', event='threat_exception_requested', request=http_request,
                     extra={'finding_id': finding.pk if finding else None,
                            'control_assessment_id': control_assessment.pk if control_assessment else None,
                            'external_service_id': service.pk if service else None,
                            'requested_decision': decision, 'expires_on': str(expires_on)})
    return exc


# --- approval ------------------------------------------------------------------------------------------------

def _apply(exc, user):
    """Put an approved decision into effect on the finding and the control
    answer. Technical states never change."""
    from .models import ControlAssessment, Finding
    now = timezone.now()
    if exc.finding_id:
        f = Finding.objects.select_for_update().get(pk=exc.finding_id)
        if f.status not in ('remediated', 'false_positive'):
            fields = ['updated_at', 'updated_by']
            if exc.decision in ACCEPTING and f.status != 'accepted_risk':
                f.status = 'accepted_risk'
                fields.append('status')
            if exc.decision == 'deferred':
                f.review_on = exc.next_review_on or exc.expires_on
                fields.append('review_on')
            f.updated_by = user
            f.save(update_fields=fields)
    if exc.decision in ACCEPTING:
        ca_ids = {exc.control_assessment_id} if exc.control_assessment_id else set()
        if exc.finding_id and exc.finding and exc.finding.control_assessment_id:
            ca_ids.add(exc.finding.control_assessment_id)
        if ca_ids:
            ControlAssessment.objects.filter(pk__in=ca_ids, organization_id=exc.organization_id).update(
                accepted_risk=True, exception=exc, updated_at=now)


def _unapply(exc, user):
    """The decision stopped being in force: clear the control flag and reopen
    an accepted finding that has no other decision in force."""
    from .models import ControlAssessment, Finding, RiskException
    now = timezone.now()
    ControlAssessment.objects.filter(exception=exc, accepted_risk=True).update(accepted_risk=False, updated_at=now)
    if not exc.finding_id:
        return None
    others = RiskException.objects.filter(finding_id=exc.finding_id, decision__in=ACCEPTING,
                                          revoked_at__isnull=True).exclude(pk=exc.pk).filter(
        Q(expires_on__isnull=True) | Q(expires_on__gte=timezone.localdate()))
    f = Finding.objects.select_for_update().get(pk=exc.finding_id)
    if f.status == 'accepted_risk' and not others.exists():
        f.status = 'reopened'
        f.reopened_count = (f.reopened_count or 0) + 1
        f.updated_by = user
        f.save(update_fields=['status', 'reopened_count', 'updated_by', 'updated_at'])
        return f
    return None


def approve(user, exc, *, expires_on=None, next_review_on=None, note='', http_request=None):
    if not enabled():
        raise AcceptanceUnavailable('Risk acceptance is turned off in the module settings.')
    _require(user, exc.organization, APPROVE_PERM, 'Approving a decision')
    with transaction.atomic():
        locked = _locked(exc)
        if locked.decision != 'pending_approval':
            raise ValidationError('Only a request awaiting approval can be approved.')
        if locked.created_by_id == user.pk:
            raise PermissionDenied('The approver must be someone other than the requester.')
        decision = locked.requested_decision or 'temporary_exception'
        expires_on = expires_on or locked.expires_on
        today = timezone.localdate()
        if not expires_on or expires_on <= today:
            raise ValidationError('Set an expiry date in the future.')
        if next_review_on and next_review_on > expires_on:
            raise ValidationError('The next review must be on or before the expiry date.')
        if decision == 'declined' and not locked.decline_reason:
            locked.decline_reason = locked.justification or note
        before = locked.decision
        now = timezone.now()
        locked.decision = decision
        locked.requested_decision = decision
        locked.expires_on = expires_on
        locked.next_review_on = next_review_on or locked.next_review_on
        locked.approved_by = user
        locked.approved_at = now
        locked.approved_on = today
        if decision in ACCEPTING:
            locked.accepted_on = today
        locked.approval_note = _clean_text(note)
        locked.updated_by = user
        locked.full_clean()
        locked.save()
        _apply(locked, user)
        audit.record(user, 'update', locked, f'Decision approved: {locked.get_decision_display()} until '
                     f'{expires_on}. The technical risk score is unchanged.', event='threat_exception_approved',
                     request=http_request, changes={'decision': {'from': before, 'to': decision}},
                     extra={'requested_by': locked.created_by_id, 'expires_on': str(expires_on)})
    _queue_recalc(locked.organization, user, 'risk decision approved')
    return locked


def reject(user, exc, reason, *, http_request=None):
    _require(user, exc.organization, APPROVE_PERM, 'Rejecting a request')
    reason = _clean_text(reason, 255)
    if not reason:
        raise ValidationError('Record why the request is rejected.')
    with transaction.atomic():
        locked = _locked(exc)
        if locked.decision != 'pending_approval':
            raise ValidationError('Only a request awaiting approval can be rejected.')
        if locked.created_by_id == user.pk:
            raise PermissionDenied('The approver must be someone other than the requester.')
        locked.decision = 'rejected'
        locked.revoke_reason = reason
        locked.approved_by = user
        locked.approved_at = timezone.now()
        locked.updated_by = user
        locked.save(update_fields=['decision', 'revoke_reason', 'approved_by', 'approved_at', 'updated_by',
                                   'updated_at'])
        audit.record(user, 'update', locked, f'Decision request rejected: {reason}', event='threat_exception_rejected',
                     request=http_request, changes={'decision': {'from': 'pending_approval', 'to': 'rejected'}})
    return locked


def revoke(user, exc, reason, *, http_request=None):
    """End a decision in force, or withdraw a request. The requester may
    withdraw their own request; ending a decision needs threat_accept_risk."""
    reason = _clean_text(reason, 255)
    if not reason:
        raise ValidationError('Record why it is revoked.')
    with transaction.atomic():
        locked = _locked(exc)
        if locked.decision in CLOSED or locked.revoked_at is not None:
            raise ValidationError('This decision is already closed.')
        own_request = locked.decision == 'pending_approval' and locked.created_by_id == getattr(user, 'pk', None)
        if not own_request:
            _require(user, locked.organization, APPROVE_PERM, 'Revoking a decision')
        before = locked.decision
        locked.decision = 'revoked'
        locked.revoked_at = timezone.now()
        locked.revoked_by = user
        locked.revoke_reason = reason
        locked.updated_by = user
        if locked.ack_status == 'requested':
            locked.ack_status = 'withdrawn'
        locked.save(update_fields=['decision', 'revoked_at', 'revoked_by', 'revoke_reason', 'updated_by',
                                   'updated_at', 'ack_status'])
        reopened = _unapply(locked, user) if before in IN_FORCE else None
        audit.record(user, 'update', locked, f'Decision revoked: {reason}', event='threat_exception_revoked',
                     request=http_request, changes={'decision': {'from': before, 'to': 'revoked'}},
                     extra={'finding_reopened': reopened.pk if reopened else None})
    if before in IN_FORCE:
        _queue_recalc(locked.organization, user, 'risk decision revoked')
    return locked


def review(user, exc, *, expires_on, next_review_on=None, note='', http_request=None):
    """Re-review a decision in force (or one past its date not yet recorded
    as expired): new expiry and review dates. The reviewer holds
    threat_accept_risk and is not the original requester."""
    _require(user, exc.organization, APPROVE_PERM, 'Reviewing a decision')
    note = _clean_text(note)
    if not note:
        raise ValidationError('Record the outcome of the review.')
    with transaction.atomic():
        locked = _locked(exc)
        if locked.decision not in IN_FORCE or locked.revoked_at is not None:
            raise ValidationError('Only a decision in force can be reviewed; renew an expired one instead.')
        if locked.expires_on and locked.expires_on < timezone.localdate():
            raise ValidationError('This decision has expired; renew it as a new request.')
        if locked.created_by_id == user.pk:
            raise PermissionDenied('The reviewer must be someone other than the requester.')
        if not expires_on or expires_on <= timezone.localdate():
            raise ValidationError('Set an expiry date in the future.')
        if next_review_on and next_review_on > expires_on:
            raise ValidationError('The next review must be on or before the expiry date.')
        before = {'expires_on': str(locked.expires_on), 'next_review_on': str(locked.next_review_on)}
        locked.expires_on = expires_on
        locked.next_review_on = next_review_on
        locked.last_reviewed_at = timezone.now()
        locked.last_reviewed_by = user
        locked.correspondence = '\n\n'.join(p for p in (locked.correspondence, f'Review {timezone.localdate()}: '
                                                          f'{note}') if p)
        locked.updated_by = user
        locked.save(update_fields=['expires_on', 'next_review_on', 'last_reviewed_at', 'last_reviewed_by',
                                   'correspondence', 'updated_by', 'updated_at'])
        audit.record(user, 'update', locked, f'Decision reviewed; now expires {expires_on}: {note[:300]}',
                     event='threat_exception_reviewed', request=http_request,
                     changes=audit.diff(before, {'expires_on': str(expires_on),
                                                 'next_review_on': str(next_review_on)}))
    return locked


def renew(user, exc, *, http_request=None):
    """A new pending request from a closed decision, copying its content.
    The new expiry must be set by the requester before approval, so it
    starts from the requester's proposal of today + the old duration."""
    from .models import RiskException
    if not enabled():
        raise AcceptanceUnavailable('Risk acceptance is turned off in the module settings.')
    if exc.effective_decision not in CLOSED:
        raise ValidationError('Only an expired, revoked or rejected decision can be renewed.')
    if not can_request(user, exc.organization):
        raise PermissionDenied('Renewing needs threat_manage_findings or threat_edit_assessments.')
    if RiskException.objects.filter(renewed_from=exc, decision='pending_approval').exists():
        raise ValidationError('A renewal of this decision is already awaiting approval.')
    span = (exc.expires_on - (exc.approved_on or exc.created_at.date())) if exc.expires_on else timedelta(days=90)
    span = max(span, timedelta(days=7))
    data = {
        'requested_decision': exc.requested_decision or (exc.decision if exc.decision in REQUESTABLE_KEYS
                                                         else 'accepted_risk'),
        'justification': exc.justification or exc.correspondence or exc.identified_risk,
        'compensating_controls': exc.compensating_controls, 'business_owner': exc.business_owner,
        'customer_representative': exc.customer_representative,
        'customer_representative_name': exc.customer_representative_name, 'transferred_to': exc.transferred_to,
        'identified_risk': exc.identified_risk, 'business_impact': exc.business_impact,
        'recommended_remediation': exc.recommended_remediation, 'estimated_cost': exc.estimated_cost,
        'affected_assets': list(exc.affected_assets.all()),
        'supporting_documents': list(exc.supporting_documents.all()),
        'expires_on': timezone.localdate() + span,
    }
    finding = exc.finding if exc.finding_id and exc.finding.status not in ('remediated', 'false_positive') else None
    new = request(user, exc.organization, data, finding=finding,
                  control_assessment=exc.control_assessment if finding is None else None, http_request=http_request)
    RiskException.objects.filter(pk=new.pk).update(renewed_from=exc)
    new.renewed_from = exc
    audit.record(user, 'update', exc, f'Renewal requested (request {new.pk})', event='threat_exception_renewal',
                 request=http_request, extra={'renewal_id': new.pk})
    return new


# --- customer acknowledgement ----------------------------------------------------------------------------------

def is_portal_user(user, org):
    from accounts.models import Membership
    return bool(user is not None and user.is_active and not access.is_msp_staff(user)
                and Membership.objects.filter(user=user, organization=org, is_active=True).exists())


def portal_users(org):
    from accounts.models import Membership
    return [m.user for m in Membership.objects.filter(organization=org, is_active=True, user__is_active=True)
            .select_related('user', 'user__profile').order_by('user__username')[:200]
            if not access.is_msp_staff(m.user)]


def default_ack_text(exc):
    """A plain-language starting text the staff member edits and reviews."""
    lines = [f'Risk: {exc.identified_risk}']
    if exc.business_impact:
        lines.append(f'Possible business impact: {exc.business_impact}')
    if exc.recommended_remediation:
        lines.append(f'What we recommended: {exc.recommended_remediation}')
    lines.append(f'Decision: {exc.get_decision_display()}'
                 + (f' (transferred to {exc.transferred_to})' if exc.decision == 'transferred' else ''))
    if exc.justification:
        lines.append(f'Reason: {exc.justification}')
    if exc.compensating_controls:
        lines.append(f'Compensating controls: {exc.compensating_controls}')
    if exc.expires_on:
        lines.append(f'This decision applies until {exc.expires_on:%Y-%m-%d}, when it will be reviewed again.')
    lines.append('The risk stays in the technical risk score while this decision is in force.')
    return '\n\n'.join(lines)


def request_acknowledgement(user, exc, recipient, text, *, reviewed=False, http_request=None):
    """Send `text` to `recipient` (a portal user of the customer) for
    acknowledgement. `reviewed` is the sender's confirmation that they read
    the exact text the customer will see."""
    if not ack_enabled():
        raise AcceptanceUnavailable('Electronic acknowledgement is turned off in the module settings.')
    _require(user, exc.organization, APPROVE_PERM, 'Asking the customer to acknowledge')
    text = _clean_text(text, 8000)
    if not text:
        raise ValidationError('Write the text the customer acknowledges.')
    if not reviewed:
        raise ValidationError('Confirm that you reviewed the text before it is sent.')
    if recipient is None or not is_portal_user(recipient, exc.organization):
        raise ValidationError('Choose a portal user of this customer.')
    with transaction.atomic():
        locked = _locked(exc)
        if not locked.in_force:
            raise ValidationError('Only a decision in force can be sent for acknowledgement.')
        if locked.ack_status == 'acknowledged':
            raise ValidationError('The customer already acknowledged this decision.')
        locked.ack_status = 'requested'
        locked.ack_recipient = recipient
        locked.ack_text = text
        locked.ack_text_hash = text_hash(text)
        locked.ack_requested_by = user
        locked.ack_requested_at = timezone.now()
        locked.ack_response_note = ''
        locked.updated_by = user
        locked.save(update_fields=['ack_status', 'ack_recipient', 'ack_text', 'ack_text_hash', 'ack_requested_by',
                                   'ack_requested_at', 'ack_response_note', 'updated_by', 'updated_at'])
        audit.record(user, 'update', locked, f'Acknowledgement requested from {recipient.get_username()} '
                     '(text reviewed by the sender)', event='threat_exception_ack_requested', request=http_request,
                     extra={'recipient': recipient.pk, 'text_sha256': locked.ack_text_hash, 'text': text[:2000]})
    return locked


def withdraw_acknowledgement(user, exc, *, http_request=None):
    _require(user, exc.organization, APPROVE_PERM, 'Withdrawing an acknowledgement request')
    with transaction.atomic():
        locked = _locked(exc)
        if locked.ack_status != 'requested':
            raise ValidationError('No acknowledgement is waiting.')
        locked.ack_status = 'withdrawn'
        locked.updated_by = user
        locked.save(update_fields=['ack_status', 'updated_by', 'updated_at'])
        audit.record(user, 'update', locked, 'Acknowledgement request withdrawn',
                     event='threat_exception_ack_withdrawn', request=http_request)
    return locked


def for_portal_user(user, org):
    """Decisions addressed to this portal user at this customer, nothing else."""
    from .models import RiskException
    if not ack_enabled() or not is_portal_user(user, org):
        return RiskException.objects.none()
    return (RiskException.objects.filter(organization=org, ack_recipient=user)
            .exclude(ack_status__in=('', 'withdrawn')).order_by('-ack_requested_at'))


def _client_meta(http_request):
    if http_request is None:
        return None, ''
    from core.client_ip import get_client_ip
    return get_client_ip(http_request), (http_request.META.get('HTTP_USER_AGENT') or '')[:400]


def respond(user, exc, *, accept, name='', shown_hash='', note='', http_request=None):
    """The portal user's answer: acknowledge (typed full name, the hash of
    the text they were shown) or decline with an optional note."""
    if not ack_enabled():
        raise AcceptanceUnavailable('Electronic acknowledgement is turned off.')
    if exc.ack_recipient_id != getattr(user, 'pk', None) or not is_portal_user(user, exc.organization):
        raise PermissionDenied('This acknowledgement is not addressed to you.')
    name = _clean_text(name, 200)
    with transaction.atomic():
        locked = _locked(exc)
        if locked.ack_status != 'requested':
            raise ValidationError('This acknowledgement is no longer waiting for an answer.')
        if not locked.in_force:
            raise ValidationError('This decision is no longer in force; your IT provider will contact you.')
        if shown_hash != locked.ack_text_hash:
            raise ValidationError('The text changed since you opened it. Please read it again.')
        ip, agent = _client_meta(http_request)
        now = timezone.now()
        if accept:
            if not name:
                raise ValidationError('Type your full name to acknowledge.')
            locked.ack_status = 'acknowledged'
            locked.acknowledged_name = name
            locked.acknowledged_at = now
            locked.acknowledged_ip = ip
            locked.acknowledged_user_agent = agent
            locked.acknowledged_by = user
        else:
            locked.ack_status = 'declined'
            locked.acknowledged_at = now
            locked.acknowledged_ip = ip
            locked.acknowledged_user_agent = agent
            locked.acknowledged_by = user
        locked.ack_response_note = _clean_text(note, 2000)
        locked.save(update_fields=['ack_status', 'acknowledged_name', 'acknowledged_at', 'acknowledged_ip',
                                   'acknowledged_user_agent', 'acknowledged_by', 'ack_response_note', 'updated_at'])
        audit.record(user, 'update', locked,
                     (f'Customer acknowledgement by {name}' if accept else 'Customer declined to acknowledge')
                     + f' from {ip or "an unknown address"}', event='threat_exception_acknowledged' if accept
                     else 'threat_exception_ack_declined', request=http_request,
                     extra={'text_sha256': locked.ack_text_hash, 'text': locked.ack_text[:2000],
                            'user_agent': agent, 'note': locked.ack_response_note[:500]})
    return locked


# --- expiry and reminders (scheduled) -----------------------------------------------------------------------------

def expire_due(today=None, *, dry_run=False):
    """Move every decision in force past its expiry date to Expired: audit
    entry, finding reopened, control flag cleared, recalculation queued and
    one history snapshot per customer. Returns the expired rows."""
    from .models import RiskException
    today = today or timezone.localdate()
    due = list(RiskException.objects.filter(decision__in=IN_FORCE, expires_on__lt=today, revoked_at__isnull=True)
               .select_related('organization', 'finding').order_by('organization_id', 'pk'))
    if dry_run:
        return due
    by_org = {}
    for exc in due:
        with transaction.atomic():
            locked = _locked(exc)
            if locked.decision not in IN_FORCE or locked.revoked_at is not None:
                continue
            before = locked.decision
            locked.decision = 'expired'
            locked.expired_at = timezone.now()
            if locked.ack_status == 'requested':
                locked.ack_status = 'withdrawn'
            locked.save(update_fields=['decision', 'expired_at', 'ack_status', 'updated_at'])
            reopened = _unapply(locked, None)
            audit.record(None, 'update', locked, f'Decision expired on {locked.expires_on}; it needs a new decision',
                         event='threat_exception_expired', changes={'decision': {'from': before, 'to': 'expired'}},
                         extra={'finding_reopened': reopened.pk if reopened else None})
        by_org.setdefault(locked.organization_id, (locked.organization, []))[1].append(locked)
    for org, rows in by_org.values():
        _queue_recalc(org, None, 'risk decision expired')
        _snapshot(org, 'Risk decision expired: ' + '; '.join(r.identified_risk for r in rows))
    return due


def _recipients(exc):
    """MSP staff who may still see the decision: the requester, the
    technician and the approver."""
    seen, out = set(), []
    for u in (exc.created_by, exc.technician, exc.approved_by):
        if u is None or u.pk in seen or not u.is_active:
            continue
        seen.add(u.pk)
        if access.is_msp_staff(u) and access.has_perm(u, exc.organization_id, VIEW_PERM):
            out.append(u)
    return out


def _wants_email(user):
    profile = getattr(user, 'profile', None)
    try:
        return bool(user.email) and (profile is None or profile.email_notifications)
    except Exception:  # noqa: BLE001
        return bool(user.email)


def _notify(user, subject, body):
    """E-mail through the existing notification settings: the profile's
    e-mail switch and its digest frequency (accounts.digests)."""
    if not _wants_email(user):
        return False
    from accounts.digests import hold_for_digest
    if hold_for_digest(user, subject, body):
        return True
    from django.conf import settings as dj
    from django.core.mail import send_mail
    try:
        send_mail(subject=subject, message=body, recipient_list=[user.email],
                  from_email=getattr(dj, 'DEFAULT_FROM_EMAIL', None) or 'noreply@localhost', fail_silently=False)
        return True
    except Exception as exc:  # noqa: BLE001 - a reminder never breaks the job
        log.warning('risk decision reminder to %s failed: %s', user.pk, exc)
        return False


def _absolute(path):
    from django.conf import settings as dj
    base = (getattr(dj, 'SITE_URL', '') or '').rstrip('/')
    return f'{base}{path}' if base else path


def send_reminders(today=None):
    """Reminders for decisions expiring within REMINDER_DAYS and overdue
    reviews. Each is sent once per date (expiry_reminder_for /
    review_reminder_for); a review that sets a new date allows a new one."""
    from .models import RiskException
    today = today or timezone.localdate()
    sent = {'expiry': 0, 'review': 0}
    base = (RiskException.objects.filter(decision__in=IN_FORCE, revoked_at__isnull=True)
            .select_related('organization', 'created_by__profile', 'technician__profile', 'approved_by__profile'))
    expiring = base.filter(expires_on__gte=today, expires_on__lte=today + timedelta(days=REMINDER_DAYS)).exclude(
        expiry_reminder_for=F('expires_on'))
    for exc in expiring.order_by('pk'):
        days = (exc.expires_on - today).days
        subject = f'Risk decision expires in {days} day{"s" if days != 1 else ""}: {exc.identified_risk}'[:200]
        body = (f'{exc.organization.name}: "{exc.identified_risk}" ({exc.get_decision_display()}) expires on '
                f'{exc.expires_on:%Y-%m-%d}. Review it before then, or it expires and the finding reopens.\n\n'
                f'{_absolute(detail_url(exc))}')
        for u in _recipients(exc):
            _notify(u, subject, body)
        RiskException.objects.filter(pk=exc.pk).update(expiry_reminder_for=exc.expires_on)
        audit.record(None, 'update', exc, f'Expiry reminder sent ({exc.expires_on})',
                     event='threat_exception_expiry_reminder')
        sent['expiry'] += 1
    overdue = base.filter(next_review_on__isnull=False, next_review_on__lte=today).exclude(
        review_reminder_for=F('next_review_on'))
    for exc in overdue.order_by('pk'):
        subject = f'Risk decision review due: {exc.identified_risk}'[:200]
        body = (f'{exc.organization.name}: the review of "{exc.identified_risk}" '
                f'({exc.get_decision_display()}) was due on {exc.next_review_on:%Y-%m-%d}.\n\n'
                f'{_absolute(detail_url(exc))}')
        for u in _recipients(exc):
            _notify(u, subject, body)
        RiskException.objects.filter(pk=exc.pk).update(review_reminder_for=exc.next_review_on)
        audit.record(None, 'update', exc, f'Review reminder sent ({exc.next_review_on})',
                     event='threat_exception_review_reminder')
        sent['review'] += 1
    return sent


# --- register ---------------------------------------------------------------------------------------------------

GROUPS = (
    ('all', 'All'), ('pending', 'Pending approval'), ('in_force', 'In force'), ('accepted', 'Accepted risk'),
    ('temporary', 'Temporary exception'), ('declined', 'Declined'), ('deferred', 'Deferred'),
    ('transferred', 'Transferred (insurance)'), ('expiring', f'Expiring within {EXPIRING_DAYS} days'),
    ('expired', 'Expired'), ('revoked', 'Revoked'), ('rejected', 'Request rejected'),
)
_GROUP_DECISION = {'pending': 'pending_approval', 'accepted': 'accepted_risk', 'temporary': 'temporary_exception',
                   'declined': 'declined', 'deferred': 'deferred', 'transferred': 'transferred',
                   'revoked': 'revoked', 'rejected': 'rejected'}


def q_in_force(today):
    return Q(decision__in=IN_FORCE, revoked_at__isnull=True) & (Q(expires_on__isnull=True)
                                                               | Q(expires_on__gte=today))


def q_expired(today):
    return Q(decision='expired') | (Q(decision__in=IN_FORCE, revoked_at__isnull=True, expires_on__lt=today))


def filter_group(qs, group, today=None):
    today = today or timezone.localdate()
    if group == 'in_force':
        return qs.filter(q_in_force(today))
    if group == 'expired':
        return qs.filter(q_expired(today))
    if group == 'expiring':
        return qs.filter(q_in_force(today), expires_on__lte=today + timedelta(days=EXPIRING_DAYS))
    if group in _GROUP_DECISION:
        qs = qs.filter(decision=_GROUP_DECISION[group])
        if _GROUP_DECISION[group] in IN_FORCE:
            qs = qs.filter(q_in_force(today))
        return qs
    return qs


def register_counts(qs, today=None):
    """One aggregate query: the tiles of the register."""
    from django.db.models import Count
    today = today or timezone.localdate()
    inf = q_in_force(today)
    return qs.aggregate(
        pending=Count('pk', filter=Q(decision='pending_approval')),
        in_force=Count('pk', filter=inf),
        accepted=Count('pk', filter=inf & Q(decision__in=('accepted_risk', 'temporary_exception'))),
        declined=Count('pk', filter=inf & Q(decision='declined')),
        deferred=Count('pk', filter=inf & Q(decision='deferred')),
        transferred=Count('pk', filter=inf & Q(decision='transferred')),
        expiring=Count('pk', filter=inf & Q(expires_on__lte=today + timedelta(days=EXPIRING_DAYS))),
        expired=Count('pk', filter=q_expired(today)),
        ack_waiting=Count('pk', filter=Q(ack_status='requested')),
    )


def finding_status_label(status):
    return dict(vocab.FINDING_STATUSES).get(status, status)


def q_for_service(svc):
    """118.5: the decisions about one external service: recorded on it, or on one of its findings or
    safeguards."""
    from django.db.models import Q
    return (Q(external_service=svc) | Q(finding__external_service=svc)
            | Q(control_assessment__external_service=svc))
