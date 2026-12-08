"""MDM alert -> PSA ticket. One ticket per alert, ever (`alert.ticket`)."""
from django.db import transaction

SEVERITY_PRIORITY = {'critical': 'P2', 'warning': 'P3'}


class TicketSetupError(Exception):
    """The service desk has no queue / status / priority / type to file under."""


def create_ticket_for_alert(alert, user=None):
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    from .models import MdmAlert
    if alert.organization_id is None:
        raise TicketSetupError('Map this device to a customer first: a ticket needs a customer.')
    with transaction.atomic():
        locked = MdmAlert.objects.select_for_update().get(pk=alert.pk)
        if locked.ticket_id:
            alert.ticket = locked.ticket
            return locked.ticket, False
        priority = (TicketPriority.objects.filter(code=SEVERITY_PRIORITY.get(alert.severity, 'P3')).first()
                    or TicketPriority.objects.first())
        queue = Queue.objects.filter(is_active=True).first()
        status = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first()
        ticket_type = TicketType.objects.first()
        if not (priority and queue and status and ticket_type):
            raise TicketSetupError('The service desk has no queue, status, priority or ticket type configured.')
        device = alert.device
        lines = [alert.detail, '', f'Connection: {alert.connection.name} ({alert.connection.get_provider_display()})']
        if device is not None:
            lines.append(f'Device: {device} · serial {device.serial_number or "not reported"} · '
                         f'user {device.assigned_user_name or device.assigned_user_email or "not reported"}')
        ticket = Ticket.objects.create(
            organization_id=alert.organization_id, subject=f'[Device management] {alert.title[:190]}',
            description='\n'.join(lines), queue=queue, priority=priority, status=status, ticket_type=ticket_type,
            source='monitoring', created_by=user)
        locked.ticket = ticket
        locked.save(update_fields=['ticket'])
    alert.ticket = ticket
    return ticket, True
