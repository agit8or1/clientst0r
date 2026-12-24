"""Restore requests (74.11): record, approve, follow. Never execute.

A technician, or a customer portal user where the customer's policy allows
it, asks for a system to be restored from a recovery point. The request
gets a PSA ticket and a PSAApproval; a second person who holds
`approve_backup_restore` for that customer approves or denies it after
confirming their identity (step-up). An approved request is carried out by a
technician in the backup product and its outcome recorded here.

This module never imports or calls a backup provider: no step of a request
contacts the vendor. A provider-side restore action would need its own
explicit, opt-in, approved path (not built; roadmap 74.13).

A completed request is not a verified restore: only a restore test recorded
by a person (RestoreTest, optionally linked to the request) is.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    RR_APPROVED,
    RR_CANCELLED,
    RR_COMPLETED,
    RR_DENIED,
    RR_FAILED,
    RR_IN_PROGRESS,
    RR_PENDING,
    RestoreRequest,
)

APPROVE = 'approve_backup_restore'
OBJECT_TYPE = 'backup_monitoring.RestoreRequest'

# action -> (allowed from, new status)
TRANSITIONS = {
    'start': ((RR_APPROVED,), RR_IN_PROGRESS),
    'complete': ((RR_IN_PROGRESS,), RR_COMPLETED),
    'fail': ((RR_IN_PROGRESS,), RR_FAILED),
    'cancel': ((RR_PENDING, RR_APPROVED), RR_CANCELLED),
}


def _audit(user, rr, description, event, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='update' if event != 'backup_restore_request_created' else 'create',
                 organization=rr.organization, object_type=OBJECT_TYPE, object_id=rr.pk,
                 object_repr=str(rr)[:200], description=description[:500],
                 extra_data=dict({'event': event, 'status': rr.status}, **extra))


def _ticket_note(rr, body):
    if rr.ticket_id:
        from .tickets import note
        note(rr.ticket, body)


def _validate(org, system, point):
    if system is None or system.customer_id != org.pk:
        raise ValidationError('Choose one of the customer\'s protected systems.')
    if point is not None:
        owner = point.system_id or (point.job.system_id if point.job_id else None)
        if owner != system.pk:
            raise ValidationError('That recovery point belongs to a different system.')


def _point_text(point):
    if point is None:
        return 'Newest good recovery point at the time of the restore'
    return f'{point.point_at:%Y-%m-%d %H:%M} UTC ({point.label or point.external_id})'


def create_request(*, org, system, point, scope, target, details, user, via='staff'):
    """Record the request, open its ticket and approval. Returns
    (request, ticket_problem) where ticket_problem is '' or why no ticket
    could be opened (the request and its approval exist either way)."""
    from psa.models import PSAApproval

    from .tickets import TicketSetupError, new_ticket
    _validate(org, system, point)
    details = (details or '').strip()
    if not details:
        raise ValidationError('Describe what to restore and where.')
    problem = ''
    with transaction.atomic():
        rr = RestoreRequest.objects.create(
            organization=org, system=system, system_name=(system.asset.name if system.asset_id else system.name)[:255],
            recovery_point=point, point_at=point.point_at if point else None,
            point_label=(point.label or point.external_id)[:255] if point else '', scope=scope, target=target,
            details=details[:8000], requested_by=user, requested_via=via)
        text = (f'Restore requested for {rr.system_name}.\n\nRecovery point: {_point_text(point)}\n'
                f'Scope: {rr.get_scope_display()}\nTarget: {rr.get_target_display()}\n\n{details}\n\n'
                'Needs approval by someone holding "Approve backup restores" for this customer. Clientst0r does '
                'not start the restore; it is carried out in the backup product.')
        try:
            with transaction.atomic():
                rr.ticket = new_ticket(org, f'[Backup] Restore request: {rr.system_name}'[:255], text, user=user,
                                       priority_code='P2', source='portal' if via == 'portal' else 'manual')
        except TicketSetupError as exc:
            problem = str(exc)
        rr.approval = PSAApproval.objects.create(
            organization=org, kind='change', object_type=OBJECT_TYPE, object_id=rr.pk,
            object_repr=f'Restore {rr.system_name}'[:300], requested_by=user, request_comment=details[:5000],
            related_ticket=rr.ticket)
        rr.save(update_fields=['ticket', 'approval'])
        _audit(user, rr, f'Restore requested for {rr.system_name} ({rr.get_requested_via_display()})',
               'backup_restore_request_created', via=via, point=rr.recovery_point_id)
    return rr, problem


def can_decide(user, rr) -> str:
    """'' when `user` may approve / deny `rr`, otherwise why not."""
    from accounts.permission_utils import is_msp_staff, user_has_org_perm
    if not (user.is_superuser or is_msp_staff(user)):
        return 'Restore requests are approved by MSP staff.'
    if not user_has_org_perm(user, rr.organization_id, APPROVE):
        return 'Approving restores needs the "Approve backup restores" permission for this customer.'
    if rr.requested_by_id == user.pk:
        return 'You requested this restore, so someone else has to approve it.'
    if rr.status != RR_PENDING:
        return 'This request has already been decided.'
    return ''


def _decide_approval(rr, user, approved, note):
    """Record the same decision on the request's PSAApproval."""
    from psa.models import ApprovalAlreadyDecided
    if not (rr.approval_id and rr.approval.status == 'pending'):
        return
    try:
        rr.approval.decide(user=user, approved=approved, comment=note)
    except ApprovalAlreadyDecided:
        pass


def decide(rr, user, approved, note=''):
    """Approve or deny. The caller has confirmed the user's identity
    (step-up); permission and the second-person rule are checked here."""
    why = can_decide(user, rr)
    if why:
        raise PermissionDenied(why)
    note = (note or '').strip()[:1000]
    with transaction.atomic():
        claimed = RestoreRequest.objects.filter(pk=rr.pk, status=RR_PENDING).update(
            status=RR_APPROVED if approved else RR_DENIED, decided_by=user, decided_at=timezone.now(),
            decision_note=note)
        if not claimed:
            raise PermissionDenied('This request has already been decided.')
        _decide_approval(rr, user, approved, note)
        rr.refresh_from_db()
        verb = 'approved' if approved else 'denied'
        _ticket_note(rr, f'Restore request {verb} by {user.get_full_name() or user.get_username()}.'
                         + (f' Note: {note}' if note else ''))
        _audit(user, rr, f'Restore request for {rr.system_name} {verb}', 'backup_restore_request_decided',
               approved=approved)
    return rr


def _apply_transition(rr, user, action, notes, now):
    if action == 'start':
        rr.performed_by, rr.started_at = user, now
        rr.save(update_fields=['performed_by', 'started_at'])
    elif action in ('complete', 'fail'):
        rr.finished_at, rr.outcome_notes = now, notes[:8000]
        rr.save(update_fields=['finished_at', 'outcome_notes'])
    elif rr.approval_id and rr.approval.status == 'pending':
        rr.approval.status = 'cancelled'
        rr.approval.save(update_fields=['status'])


def advance(rr, user, action, notes=''):
    """start / complete / fail / cancel, recorded by a person."""
    if action not in TRANSITIONS:
        raise ValidationError('Unknown action.')
    allowed_from, new_status = TRANSITIONS[action]
    if rr.status not in allowed_from:
        raise ValidationError(f'A request that is "{rr.get_status_display()}" cannot be changed that way.')
    notes = (notes or '').strip()
    if action in ('complete', 'fail') and not notes:
        raise ValidationError('Record what was restored (or what went wrong).')
    now = timezone.now()
    with transaction.atomic():
        claimed = RestoreRequest.objects.filter(pk=rr.pk, status=rr.status).update(status=new_status, updated_at=now)
        if not claimed:
            raise ValidationError('The request changed meanwhile; reload the page.')
        rr.refresh_from_db()
        _apply_transition(rr, user, action, notes, now)
        _ticket_note(rr, f'Restore request {rr.get_status_display().lower()} '
                         f'({user.get_full_name() or user.get_username()}).' + (f'\n\n{notes}' if notes else ''))
        _audit(user, rr, f'Restore request for {rr.system_name}: {rr.get_status_display()}',
               'backup_restore_request_progress', action=action)
    return rr
