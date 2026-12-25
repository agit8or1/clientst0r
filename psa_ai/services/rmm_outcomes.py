"""
What Clientst0r records after an RMM reports an action's outcome
(Objective 3, roadmap 63.14).

  record(req)            once a fix / catalog action request reaches a final
                         status: one internal (staff-only) timeline note on
                         the ticket with who asked, which device and customer,
                         the approval and execution status and the result or
                         error. Written once per request whatever repeats —
                         pushed and polled events, retries, a second worker —
                         guarded by a locked read of the request row. A
                         request a support workflow tracks gets the workflow's
                         own notes instead.
  verify_recovery(req)   after a reported success: is the problem gone, by
                         monitoring Clientst0r already holds (the computer's
                         Rem0te alerts on this pairing and the device's synced
                         status)? verified / not_verified / unknown, recorded
                         on the request with one more note. The RMM's word
                         alone never verifies anything.

Nothing here changes the ticket's status, replies to the customer or acts on
the computer.
"""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

FINAL = ('succeeded', 'failed', 'rejected', 'expired', 'unavailable')
RECOVERY_WINDOW = timedelta(minutes=60)
NOTE_CHARS = 1500


def _tracked_by_workflow(req) -> bool:
    try:
        from psa.support_workflows.models import WorkflowRun
    except Exception:  # noqa: BLE001 — workflows app absent
        return False
    return WorkflowRun.objects.filter(rmm_request_id=req.pk).exists()


def applies(req) -> bool:
    """Fix referrals and catalog action proposals; not handoffs or
    diagnostics (their results stay on the request, added on request)."""
    from psa_ai.models import RMMRequest
    return req.kind == RMMRequest.KIND_FIX


def _outcome_details(req) -> list[str]:
    name = req.connection.name
    pairs = ((req.approvals_required, f'Approvals required in {name}: {req.approvals_required}.'),
             (req.remote_status, f'{name} status: {req.remote_status}.'),
             (req.remote_outcome, f'Outcome reported by {name}: {req.remote_outcome}.'),
             (req.observed, 'Observed: ' + ', '.join(f'{k}={v}' for k, v in list((req.observed or {}).items())[:6])),
             (req.status_note, f'{name} says: {req.status_note}'),
             (req.error, f'Error: {req.error}'),
             (req.status == 'succeeded', ('Recovery is not confirmed yet: Clientst0r checks monitoring and adds '
                                          'a note when it knows.')))
    return [text for present, text in pairs if present]


def outcome_text(req) -> str:
    lines = [(f'RMM action outcome — {req.fix_title or req.get_kind_display()} on {req.device_name or "device"} '
              f'({req.organization.name}) via {req.connection.name}: {req.get_status_display()}.'),
             f'Requested by {req.actor.get_username()} on {timezone.localtime(req.created_at):%Y-%m-%d %H:%M}.']
    lines += _outcome_details(req)
    lines.append(f'Request {req.pk}')
    return '\n'.join(lines)[:NOTE_CHARS * 2]


def _note(req, body):
    from psa.models import TicketComment
    return TicketComment.objects.create(ticket_id=req.ticket_id, author=None, author_name='RMM integration',
                                        body=body, is_internal=True, is_system=True, source='rmm')


def record(req) -> bool:
    """The one automatic outcome note for a request that reached a final
    status. True when a note was written now."""
    from psa_ai.models import RMMRequest
    if not applies(req) or req.status not in FINAL:
        return False
    with transaction.atomic():
        row = (RMMRequest.objects.select_for_update().select_related('connection', 'actor', 'organization')
               .filter(pk=req.pk).first())
        if row is None or row.timeline_note_id or row.status not in FINAL or _tracked_by_workflow(row):
            return False
        comment = _note(row, outcome_text(row))
        fields = {'timeline_note': comment}
        if row.status == 'succeeded' and not row.recovery_state:
            fields.update(recovery_state='pending', recovery_checked_at=timezone.now())
        RMMRequest.objects.filter(pk=row.pk).update(**fields)
    for k, v in fields.items():
        setattr(req, k, v)
    return True


def _endpoint_alerts(req):
    from psa_ai.models import Rem0teAlertTicket
    if req.connection.provider_type != 'rem0te':
        return []
    return list(Rem0teAlertTicket.objects.filter(connection_id=req.connection_id,
                                                 organization_id=req.organization_id,
                                                 rem0te_endpoint_id=req.device_external_id)
                .order_by('-created_at')[:20])


def _synced_alerts(req):
    if req.device is None:
        return []
    return list(req.device.alerts.filter(organization_id=req.organization_id).order_by('-triggered_at')[:20])


def _alert_signal(req) -> tuple[int, object]:
    """(alerts still open on the device, latest recovery since the request
    or None) from the Rem0te alerts of this pairing and the synced alerts."""
    rem = _endpoint_alerts(req)
    open_count = len([a for a in rem if a.state != 'resolved'])
    open_count += len([a for a in _synced_alerts(req) if a.status in ('active', 'acknowledged')])
    recovered = [a.resolved_at for a in rem
                 if a.state == 'resolved' and a.resolved_at and a.resolved_at >= req.created_at]
    return open_count, (max(recovered) if recovered else None)


def assess(req, now) -> tuple[str, str]:
    """(state, why) for a succeeded request waiting for monitoring."""
    from integrations.rmm_association import device_status
    if req.device is not None and device_status(req.device, now)['state'] == 'offline':
        return 'not_verified', 'The device is offline according to its latest synced status.'
    open_count, recovered_at = _alert_signal(req)
    if not open_count and recovered_at:
        when = timezone.localtime(recovered_at).strftime('%Y-%m-%d %H:%M')
        return 'verified', f'Monitoring reports the alert recovered at {when}.'
    if now < (req.recovery_checked_at or req.updated_at or req.created_at) + RECOVERY_WINDOW:
        return 'pending', ''
    if open_count:
        return 'not_verified', f'{open_count} alert(s) on this device are still open after the verification window.'
    return 'unknown', 'No monitoring signal for this device; verify the fix by hand.'


def verify_recovery(req, now=None) -> str:
    """Decide recovery once for a request waiting for monitoring; returns the state."""
    from psa_ai.models import RMMRequest
    now = now or timezone.now()
    if req.recovery_state != 'pending':
        return req.recovery_state
    state, why = assess(req, now)
    if state == 'pending':
        return state
    with transaction.atomic():
        moved = RMMRequest.objects.filter(pk=req.pk, recovery_state='pending').update(
            recovery_state=state, recovery_note=why[:500], recovery_checked_at=now)
        if not moved:
            return RMMRequest.objects.filter(pk=req.pk).values_list('recovery_state', flat=True).first() or ''
        label = dict(RMMRequest.RECOVERY_CHOICES)[state]
        comment = _note(req, f'RMM action recovery — {req.fix_title or req.get_kind_display()} on '
                             f'{req.device_name or "device"}: {label}. {why}\nRequest {req.pk}')
        RMMRequest.objects.filter(pk=req.pk).update(recovery_note_comment=comment)
    req.recovery_state, req.recovery_note, req.recovery_checked_at = state, why[:500], now
    return state


def verify_pending(connection=None, limit=100, now=None) -> int:
    """Scheduler pass: decide recovery for succeeded requests still waiting."""
    from psa_ai.models import RMMRequest
    qs = RMMRequest.objects.filter(recovery_state='pending', status='succeeded')
    if connection is not None:
        qs = qs.filter(connection=connection)
    n = 0
    for req in qs.select_related('connection', 'device', 'ticket').order_by('updated_at')[:limit]:
        if verify_recovery(req, now) != 'pending':
            n += 1
    return n
