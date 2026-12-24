"""Calls and tickets (roadmap 99.4 / 99.6).

A technician confirms which customer a call belongs to (never automatic for
ambiguous numbers), links the call to an open ticket of that customer, or
creates a ticket from it. Every change is permission-checked against the
call's customer and audited. Nothing here bills: a time entry from a call is
the technician's own submission through the ticket's manual time entry form
(psa.views.time_tracking.time_entry_manual), which follows the existing
timesheet approval path.
"""
from django.db import transaction

from accounts.permission_utils import can_view_row, user_has_org_perm
from audit.models import AuditLog

from .access import allowed_orgs, org_visible
from .models import MATCH_CONFIRMED, PhoneIndex


class Refusal(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def _audit(user, call, description, ip, **extra):
    AuditLog.log(user=user, action='update', organization=call.client_org, object_type='telephony.CallRecord',
                 object_id=call.pk, object_repr=f'call {call.pk}', description=description, ip_address=ip,
                 extra_data=extra)


def confirm_match(user, call, kind, object_id, ip=None):
    """Pick one of the call's candidates (only those the user may see)."""
    pick = next((c for c in call.match_candidates or []
                 if c.get('kind') == kind and c.get('id') == object_id), None)
    if pick is None or not org_visible(pick.get('org'), allowed_orgs(user)):
        raise Refusal(404, 'Not one of this call\'s matches.')
    call.client_org_id = pick['org']
    call.contact_id = object_id if kind == PhoneIndex.KIND_CONTACT else None
    call.match_state, call.confirmed_by = MATCH_CONFIRMED, user
    call.save(update_fields=['client_org', 'contact', 'match_state', 'confirmed_by', 'updated_at'])
    _audit(user, call, f'Confirmed caller match ({kind} {object_id})', ip, kind=kind, object_id=object_id)


def open_tickets(user, call, limit=10):
    from psa.models import Ticket
    if not org_visible(call.client_org_id, allowed_orgs(user)):
        return []
    qs = (Ticket.objects.filter(organization_id=call.client_org_id, status__is_terminal=False)
          .select_related('status').order_by('-created_at'))
    rows = [t for t in qs[:limit * 2] if can_view_row(user, t, 'tickets_view')]
    # The caller's own tickets first (stable sort keeps newest-first otherwise).
    rows.sort(key=lambda t: call.contact_id is None or t.contact_id != call.contact_id)
    return rows[:limit]


def link_ticket(user, call, ticket_number, ip=None):
    from psa.models import Ticket
    ticket = Ticket.objects.filter(ticket_number=ticket_number).first()
    if ticket is None or not can_view_row(user, ticket, 'tickets_view'):
        raise Refusal(404, 'Ticket not found.')
    if call.client_org_id is not None and ticket.organization_id != call.client_org_id:
        raise Refusal(400, 'That ticket belongs to another customer than this call.')
    if call.client_org_id is None:
        call.client_org_id, call.match_state, call.confirmed_by = ticket.organization_id, MATCH_CONFIRMED, user
    call.ticket = ticket
    call.save(update_fields=['ticket', 'client_org', 'match_state', 'confirmed_by', 'updated_at'])
    _audit(user, call, f'Linked call to {ticket.ticket_number}', ip, ticket=ticket.pk)
    return ticket


def _ticket_defaults():
    from psa.models import Queue, TicketPriority, TicketStatus, TicketType
    values = {
        'queue': Queue.objects.filter(is_active=True).first(),
        'status': TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first(),
        'priority': TicketPriority.objects.filter(code='P3').first() or TicketPriority.objects.first(),
        'ticket_type': TicketType.objects.filter(is_active=True).first(),
    }
    if not all(values.values()):
        raise Refusal(400, 'Ticket defaults are missing (queue, status, priority, type).')
    return values


def _check_can_create(user, call):
    from psa.feature_flags import client_has_external_psa
    org = call.client_org
    if org is None:
        raise Refusal(400, 'Confirm which customer this call is for first.')
    if not user_has_org_perm(user, org, 'tickets_create') or not org_visible(org.pk, allowed_orgs(user)):
        raise Refusal(403, 'You may not create tickets for this customer.')
    if client_has_external_psa(org):
        raise Refusal(400, 'This customer\'s tickets are kept in an external PSA.')
    return org


def create_ticket(user, call, subject, ip=None):
    from psa.models import Ticket
    org = _check_can_create(user, call)
    subject = (subject or '').strip()[:300] or f'Phone call from {call.remote_e164 or "unknown number"}'
    description = (f'Created from a {call.get_direction_display().lower()} call '
                   f'({call.remote_e164 or call.from_raw}, {call.created_at:%Y-%m-%d %H:%M} UTC). '
                   'Caller ID is unverified.')
    with transaction.atomic():
        ticket = Ticket.objects.create(organization=org, subject=subject, description=description,
                                       contact=call.contact, source='manual', visibility='staff',
                                       client_can_view=False, created_by=user, updated_by=user,
                                       **_ticket_defaults())
        call.ticket = ticket
        call.save(update_fields=['ticket', 'updated_at'])
    AuditLog.log(user=user, action='create', organization=org, object_type='psa.Ticket', object_id=ticket.pk,
                 object_repr=ticket.ticket_number, description=f'Created ticket from call {call.pk}',
                 ip_address=ip, extra_data={'call': call.pk})
    return ticket
