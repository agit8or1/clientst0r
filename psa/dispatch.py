"""Phase 114.1: scheduling tickets with technicians (TicketAppointment).

Every create, move, resize and return-to-queue goes through this module, from
the dispatch board's endpoints and from undo, so the same rules apply to all:

* the actor must be allowed to assign work on the ticket's customer
  (psa.views._can_assign: MSP staff with ``tickets_assign``) and the ticket must
  be one they can see (``_scoped_ticket_qs``) — both checked on the server;
* the technician must be an MSP technician (``_eligible_assignees``);
* the site, when given, must belong to the ticket's customer or be shared;
* end after start, at most MAX_DURATION long;
* conflicts — overlapping appointments, approved leave, holidays, outside the
  technician's shifts or working hours — are returned as warnings and only
  saved when the caller confirms them (``confirm=True``); an exact duplicate
  (same ticket, technician, start and end) is always refused;
* ``expected_version`` detects that another dispatcher changed the appointment
  since the board was drawn (refused with ``stale``);
* every change writes an AuditLog row, and the result carries what undo needs.

Scheduling a ticket also assigns it to the technician when it was unassigned
or assigned to someone else (the appointment and the assignee never disagree
for a ticket with one appointment). Times are aware datetimes (UTC in the
database); the board converts to the viewer's time zone.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from typing import List, Optional

from django.db import transaction
from django.utils import timezone

MAX_DURATION = timedelta(hours=24)
MIN_DURATION = timedelta(minutes=5)


class DispatchError(Exception):
    """A refused change. ``code``: forbidden, not_found, invalid, stale,
    duplicate, conflict (with ``warnings``)."""

    def __init__(self, code, message, warnings=None, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.warnings = warnings or []
        self.status = status

    def as_dict(self):
        out = {'ok': False, 'error': self.code, 'message': self.message}
        if self.warnings:
            out['warnings'] = self.warnings
        return out


@dataclass
class Result:
    appointment: object
    action: str
    warnings: List[str] = field(default_factory=list)
    undo: Optional[dict] = None


def _views():
    from psa import views
    return views


def scoped_ticket(request, ticket_number):
    """The ticket if the actor can see it and assign work on its customer."""
    v = _views()
    ticket = v._scoped_ticket_qs(request).filter(ticket_number=ticket_number).first()
    if ticket is None:
        raise DispatchError('not_found', 'Ticket not found.', status=404)
    if not v._can_assign(request, ticket.organization):
        raise DispatchError('forbidden', 'You cannot schedule work on this customer.', status=403)
    return ticket


def scoped_appointment(request, pk):
    from psa.models import TicketAppointment
    appt = (TicketAppointment.objects.select_related('ticket', 'technician', 'organization')
            .filter(pk=pk).first())
    if appt is None:
        raise DispatchError('not_found', 'Appointment not found.', status=404)
    # Same check as a ticket: visible and assignable, else it does not exist for them.
    scoped_ticket(request, appt.ticket.ticket_number)
    return appt


def eligible_technician(ticket, user_id):
    v = _views()
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        raise DispatchError('invalid', 'Choose a technician.')
    tech = v._eligible_assignees(ticket.organization).filter(pk=uid, is_active=True).first()
    if tech is None:
        raise DispatchError('invalid', 'That user is not an active MSP technician.')
    return tech


def valid_site(ticket, site_id):
    if site_id in (None, '', 0, '0'):
        return None
    from django.db.models import Q
    from locations.models import Location
    try:
        sid = int(site_id)
    except (TypeError, ValueError):
        raise DispatchError('invalid', 'Unknown site.')
    site = (Location.objects.filter(pk=sid)
            .filter(Q(organization=ticket.organization) | Q(organization__isnull=True)).first())
    if site is None:
        raise DispatchError('invalid', "That site does not belong to the ticket's customer.")
    return site


def _check_times(start, end):
    if start is None or end is None:
        raise DispatchError('invalid', 'Start and end are required.')
    if timezone.is_naive(start) or timezone.is_naive(end):
        raise DispatchError('invalid', 'Times need a time zone.')
    if end <= start:
        raise DispatchError('invalid', 'The end must be after the start.')
    if end - start < MIN_DURATION:
        raise DispatchError('invalid', 'An appointment lasts at least 5 minutes.')
    if end - start > MAX_DURATION:
        raise DispatchError('invalid', 'An appointment lasts at most 24 hours.')


def conflicts(tech, start, end, *, organization=None, exclude_pk=None) -> List[str]:
    """Plain-language reasons the technician is not free for [start, end)."""
    from psa.models import TicketAppointment
    out = []
    overlapping = (TicketAppointment.objects
                   .filter(technician=tech, status=TicketAppointment.STATUS_SCHEDULED,
                           start__lt=end, end__gt=start)
                   .select_related('ticket'))
    if exclude_pk:
        overlapping = overlapping.exclude(pk=exclude_pk)
    for other in overlapping[:5]:
        out.append(f'Overlaps {other.ticket.ticket_number} '
                   f'({timezone.localtime(other.start):%a %H:%M}–{timezone.localtime(other.end):%H:%M})')
    try:
        from resourcing.models import Holiday, LeaveRequest
        from resourcing.shifts import _working_hours_problem, has_schedule, shift_at, user_tz
        tz = user_tz(tech)
        day = start.astimezone(tz).date()
        last = (end - timedelta(microseconds=1)).astimezone(tz).date()
        while day <= last:
            if LeaveRequest.is_user_on_leave(tech, day):
                out.append(f'{tech.username} is on approved leave on {day.isoformat()}')
            if Holiday.is_holiday(day, organization):
                out.append(f'{day.isoformat()} is a holiday')
            day += timedelta(days=1)
        # Shifts (or, without a schedule, working hours) at the start and the end.
        for label, moment in (('start', start), ('end', end - timedelta(minutes=1))):
            local = moment.astimezone(tz)
            if has_schedule(tech, on=local.date()):
                problem = None if shift_at(tech, moment) else 'outside their scheduled shifts'
            else:
                problem = _working_hours_problem(tech, local)
            if problem:
                out.append(f'{tech.username} is {problem} at the {label} time')
        # 114.5: an appointment that runs through a break (a short gap between
        # working windows) is flagged even when its start and end are inside.
        from resourcing.shifts import breaks_during
        for b0, b1 in breaks_during(tech, start, end):
            out.append(f"{tech.username} has a break {b0.strftime('%H:%M')}–{b1.strftime('%H:%M')} "
                       f"on {b0.date().isoformat()}")
    except Exception:  # noqa: BLE001 — resourcing is optional
        pass
    return out


def _snapshot(appt):
    return {
        'technician': appt.technician_id, 'start': appt.start.isoformat(), 'end': appt.end.isoformat(),
        'mode': appt.mode, 'site': appt.site_id, 'notes': appt.notes, 'status': appt.status,
    }


def _audit(request, appt, description):
    from audit.models import AuditLog
    v = _views()
    AuditLog.log(user=request.user, action='update', organization=appt.organization,
                 object_type='psa.TicketAppointment', object_id=appt.pk,
                 object_repr=appt.ticket.ticket_number, description=description,
                 ip_address=v._client_ip(request), path=request.path)


def _assign_ticket(request, ticket, tech):
    """The scheduled technician becomes the assignee."""
    if ticket.assigned_to_id == tech.pk:
        return None
    previous = ticket.assigned_to_id
    ticket.assigned_to = tech
    ticket.save(update_fields=['assigned_to', 'updated_at'])
    return previous


def _fmt(dt):
    return timezone.localtime(dt).strftime('%Y-%m-%d %H:%M')


def schedule(request, ticket, *, technician_id, start, end, mode='remote', site_id=None,
             notes='', confirm=False) -> Result:
    """Create an appointment for a ticket the caller resolved with scoped_ticket."""
    from psa.models import TicketAppointment
    tech = eligible_technician(ticket, technician_id)
    _check_times(start, end)
    if mode not in dict(TicketAppointment.MODE_CHOICES):
        raise DispatchError('invalid', 'Choose remote or onsite.')
    site = valid_site(ticket, site_id)
    if ticket.status_id and getattr(ticket.status, 'is_terminal', False):
        raise DispatchError('invalid', 'A closed ticket cannot be scheduled.')
    with transaction.atomic():
        if TicketAppointment.objects.filter(ticket=ticket, technician=tech, start=start, end=end,
                                            status=TicketAppointment.STATUS_SCHEDULED).exists():
            raise DispatchError('duplicate', 'This appointment already exists.', status=409)
        warnings = conflicts(tech, start, end, organization=ticket.organization)
        if warnings and not confirm:
            raise DispatchError('conflict', 'The technician is not free at that time.', warnings, status=409)
        appt = TicketAppointment.objects.create(
            organization=ticket.organization, ticket=ticket, technician=tech, start=start, end=end,
            mode=mode, site=site, notes=(notes or '')[:2000], created_by=request.user,
            updated_by=request.user)
        previous_assignee = _assign_ticket(request, ticket, tech)
        _audit(request, appt,
               f'Scheduled {ticket.ticket_number} with {tech.username} {_fmt(start)}–{_fmt(end)} ({mode})'
               + (f' [conflicts confirmed: {"; ".join(warnings)}]' if warnings else ''))
    return Result(appt, 'scheduled', warnings,
                  undo={'action': 'unschedule', 'appointment': appt.pk, 'version': appt.version,
                        'restore_assignee': previous_assignee if previous_assignee is not None else 0})


def update(request, appt, *, expected_version, technician_id=None, start=None, end=None,
           mode=None, site_id=None, notes=None, confirm=False) -> Result:
    """Move, resize or edit a scheduled appointment (any argument left None stays)."""
    from psa.models import TicketAppointment
    ticket = appt.ticket
    tech = eligible_technician(ticket, technician_id) if technician_id not in (None, '') else appt.technician
    if tech is None:
        raise DispatchError('invalid', 'Choose a technician.')
    start = start or appt.start
    end = end or appt.end
    _check_times(start, end)
    mode = mode or appt.mode
    if mode not in dict(TicketAppointment.MODE_CHOICES):
        raise DispatchError('invalid', 'Choose remote or onsite.')
    site = valid_site(ticket, site_id) if site_id is not None else appt.site
    before = _snapshot(appt)
    with transaction.atomic():
        warnings = conflicts(tech, start, end, organization=ticket.organization, exclude_pk=appt.pk)
        if warnings and not confirm:
            raise DispatchError('conflict', 'The technician is not free at that time.', warnings, status=409)
        # Compare-and-set on version: a concurrent change by another
        # dispatcher makes this update match no row.
        changed = (TicketAppointment.objects
                   .filter(pk=appt.pk, version=expected_version, status=TicketAppointment.STATUS_SCHEDULED)
                   .update(technician=tech, start=start, end=end, mode=mode, site=site,
                           notes=(appt.notes if notes is None else notes)[:2000],
                           version=expected_version + 1, updated_by=request.user,
                           updated_at=timezone.now()))
        if not changed:
            raise DispatchError('stale', 'Someone else changed this appointment. The board has been '
                                'refreshed; check it and try again.', status=409)
        appt.refresh_from_db()
        previous_assignee = _assign_ticket(request, ticket, tech) if tech.pk != before['technician'] else None
        what = []
        if before['technician'] != tech.pk:
            what.append(f'technician → {tech.username}')
        if before['start'] != appt.start.isoformat() or before['end'] != appt.end.isoformat():
            what.append(f'{_fmt(appt.start)}–{_fmt(appt.end)}')
        if before['mode'] != appt.mode:
            what.append(appt.mode)
        if before['site'] != appt.site_id:
            what.append('site changed')
        if before['notes'] != appt.notes:
            what.append('notes changed')
        _audit(request, appt, f'Rescheduled {ticket.ticket_number}: ' + (', '.join(what) or 'no change')
               + (f' [conflicts confirmed: {"; ".join(warnings)}]' if warnings else ''))
    undo = {'action': 'restore', 'appointment': appt.pk, 'version': appt.version, 'state': before}
    if previous_assignee is not None:
        undo['restore_assignee'] = previous_assignee
    return Result(appt, 'updated', warnings, undo=undo)


def unschedule(request, appt, *, expected_version) -> Result:
    """Return the appointment's ticket to the queue (the row stays, cancelled)."""
    from psa.models import TicketAppointment
    before = _snapshot(appt)
    with transaction.atomic():
        changed = (TicketAppointment.objects
                   .filter(pk=appt.pk, version=expected_version, status=TicketAppointment.STATUS_SCHEDULED)
                   .update(status=TicketAppointment.STATUS_CANCELLED, version=expected_version + 1,
                           updated_by=request.user, updated_at=timezone.now()))
        if not changed:
            raise DispatchError('stale', 'Someone else changed this appointment. The board has been '
                                'refreshed; check it and try again.', status=409)
        appt.refresh_from_db()
        _audit(request, appt, f'Returned {appt.ticket.ticket_number} to the queue '
               f'(was {_fmt(appt.start)}–{_fmt(appt.end)})')
    return Result(appt, 'unscheduled', [],
                  undo={'action': 'restore', 'appointment': appt.pk, 'version': appt.version, 'state': before})


def restore(request, appt, *, expected_version, state, confirm=False) -> Result:
    """Undo: put an appointment back as `state` (a _snapshot), through the same checks."""
    from datetime import datetime
    from psa.models import TicketAppointment
    try:
        start = datetime.fromisoformat(state['start'])
        end = datetime.fromisoformat(state['end'])
    except (KeyError, TypeError, ValueError):
        raise DispatchError('invalid', 'Nothing to undo.')
    tech = eligible_technician(appt.ticket, state.get('technician'))
    _check_times(start, end)
    site = valid_site(appt.ticket, state.get('site'))
    mode = state.get('mode') if state.get('mode') in dict(TicketAppointment.MODE_CHOICES) else appt.mode
    before = _snapshot(appt)
    with transaction.atomic():
        warnings = conflicts(tech, start, end, organization=appt.organization, exclude_pk=appt.pk)
        if warnings and not confirm:
            raise DispatchError('conflict', 'The technician is no longer free at that time.', warnings,
                                status=409)
        changed = (TicketAppointment.objects.filter(pk=appt.pk, version=expected_version)
                   .update(technician=tech, start=start, end=end, mode=mode, site=site,
                           notes=str(state.get('notes') or '')[:2000],
                           status=TicketAppointment.STATUS_SCHEDULED, version=expected_version + 1,
                           updated_by=request.user, updated_at=timezone.now()))
        if not changed:
            raise DispatchError('stale', 'Someone else changed this appointment since; undo is no longer '
                                'possible.', status=409)
        appt.refresh_from_db()
        _audit(request, appt, f'Undo on {appt.ticket.ticket_number}: back to {tech.username} '
               f'{_fmt(start)}–{_fmt(end)}')
    return Result(appt, 'restored', warnings,
                  undo={'action': 'restore', 'appointment': appt.pk, 'version': appt.version, 'state': before})


def restore_assignee(request, ticket, user_id):
    """Undo of the assignment a scheduling change made (0 = unassigned)."""
    if user_id in (None, ''):
        return
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        raise DispatchError('invalid', 'Unknown technician.')
    if user_id == 0:
        ticket.assigned_to = None
    else:
        ticket.assigned_to = eligible_technician(ticket, user_id)
    ticket.save(update_fields=['assigned_to', 'updated_at'])


def as_dict(appt):
    return {
        'id': appt.pk, 'ticket': appt.ticket.ticket_number, 'technician': appt.technician_id,
        'start': appt.start.isoformat(), 'end': appt.end.isoformat(),
        'duration_minutes': appt.duration_minutes, 'mode': appt.mode, 'site': appt.site_id,
        'notes': appt.notes, 'status': appt.status, 'version': appt.version,
    }
