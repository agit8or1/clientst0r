"""Backup alert -> PSA ticket. One ticket per alert, ever: `alert.ticket` is
the dedup (the alert itself is already unique per connection + dedup_key
while live)."""
from django.db import transaction

SEVERITY_PRIORITY = {'critical': 'P2', 'warning': 'P3'}


class TicketSetupError(Exception):
    """The PSA has no queue / status / priority / type to file a ticket under."""


def new_ticket(organization, subject, description, *, user=None, priority_code='P3', source='monitoring'):
    """A PSA ticket under the default queue / status / type. Raises
    TicketSetupError when the service desk is not set up."""
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    priority = TicketPriority.objects.filter(code=priority_code).first() or TicketPriority.objects.first()
    queue = Queue.objects.filter(is_active=True).first()
    status = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first()
    ticket_type = TicketType.objects.first()
    if not (priority and queue and status and ticket_type):
        raise TicketSetupError('The service desk has no queue, status, priority or ticket type configured.')
    return Ticket.objects.create(organization=organization, subject=subject[:255], description=description,
                                 queue=queue, priority=priority, status=status, ticket_type=ticket_type,
                                 source=source, created_by=user)


def create_ticket_for_alert(alert, user=None):
    with transaction.atomic():
        from .models import BackupAlert
        locked = BackupAlert.objects.select_for_update().get(pk=alert.pk)
        if locked.ticket_id:
            alert.ticket = locked.ticket
            return locked.ticket, False
        ticket = new_ticket(
            alert.organization, f'[Backup] {alert.title[:200]}',
            (f'{alert.detail}\n\nConnection: {alert.connection.name} '
             f'({alert.connection.get_provider_display()})' if alert.connection_id else
             f'{alert.detail}\n\nCustomer-level backup coverage alert.'),
            user=user, priority_code=SEVERITY_PRIORITY.get(alert.severity, 'P3'))
        locked.ticket = ticket
        locked.save(update_fields=['ticket'])
    alert.ticket = ticket
    return ticket, True


def note(ticket, body):
    _note(ticket, body)


def _note(ticket, body):
    from psa.models import TicketComment
    TicketComment.objects.create(ticket=ticket, body=body[:8000], is_internal=True, is_system=True,
                                 source='monitoring')


def ticket_after_recovery(alert, recovered, now):
    """74.10: a backup ticket closes only after a later successful backup or
    a technician's recorded decision.

    `recovered` (a later backup succeeded): resolve the ticket unless people
    worked on it or the closure requirements (115.18) say no; then it stays
    open with a note. Otherwise (the condition cleared some other way) the
    ticket stays open with a note for a technician to decide."""
    from django.db.models import Q
    from psa.models import TicketComment, TicketStatus
    ticket = alert.ticket
    if ticket is None or ticket.closed_at or (ticket.status_id and ticket.status.is_terminal):
        return False
    if not recovered:
        _note(ticket, f'Backup monitoring no longer reports "{alert.title}", but no later successful backup '
                      'was recorded. The ticket stays open for a technician to decide.')
        return False
    worked = (TicketComment.objects.filter(ticket=ticket).filter(Q(is_system=False) | Q(author__isnull=False))
              .exists() or ticket.time_entries.exists())
    status = (TicketStatus.objects.filter(slug='resolved', is_terminal=True).first()
              or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first())
    when = alert.job.last_success_at if alert.job_id else now
    if worked or status is None or getattr(status, 'requires_signoff', False):
        _note(ticket, f'A later backup succeeded ({when:%Y-%m-%d %H:%M} UTC); "{alert.title}" cleared. '
                      'People worked on this ticket, so it stays open for them to close.')
        return False
    summary = f'Backup recovered: a later backup succeeded ({when:%Y-%m-%d %H:%M} UTC).'
    from psa.closeout import automatic_close_problems
    if automatic_close_problems(ticket, source='backup_recovery', summary=summary, note=True,
                                note_source='monitoring'):
        return False
    from django.core.exceptions import ValidationError
    ticket.status, ticket.resolved_at = status, now
    ticket.closure_category, ticket.resolution_summary, ticket.updated_by = 'no_action', summary, None
    try:
        with transaction.atomic():
            ticket.save(update_fields=['status', 'resolved_at', 'closure_category', 'resolution_summary',
                                       'updated_by', 'updated_at'])
    except ValidationError:
        return False
    _note(ticket, summary + ' Resolved automatically by backup monitoring.')
    return True
