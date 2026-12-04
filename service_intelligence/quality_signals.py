"""115.11: start a new closure cycle when a resolved/closed ticket reopens.

Approvals, customer confirmations, post-resolution tests and overrides
recorded before the reopen stop counting (TicketClosureRecord.in_cycle). Runs
inside Ticket.save's transaction, so a failed save leaves nothing behind.

Cost: one small read (the stored status's terminal flag) only for saves that
can change the status to a non-terminal one; nothing else.
"""
import logging

from django.db.models.signals import pre_save
from django.dispatch import receiver
from django.utils import timezone

logger = logging.getLogger('service_intelligence.quality')


def _connect():
    from psa.models import Ticket

    @receiver(pre_save, sender=Ticket, dispatch_uid='si_quality_reopen_cycle')
    def _reopen_starts_cycle(sender, instance, raw=False, update_fields=None, **kwargs):
        if raw or not instance.pk or not instance.status_id:
            return
        if update_fields is not None and 'status' not in update_fields and 'status_id' not in update_fields:
            return
        status = instance.status
        if status is None or status.is_terminal:
            return
        was_terminal = (Ticket.objects.filter(pk=instance.pk)
                        .values_list('status__is_terminal', flat=True).first())
        if not was_terminal:
            return
        from service_intelligence.models.quality import TicketClosureRecord
        record, _ = TicketClosureRecord.objects.get_or_create(ticket_id=instance.pk)
        record.cycle_started_at = timezone.now()
        record.save(update_fields=['cycle_started_at', 'updated_at'])

    return _reopen_starts_cycle


_reopen_receiver = _connect()
