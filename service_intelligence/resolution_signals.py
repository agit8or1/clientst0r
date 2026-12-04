"""115.6 automatic internal AI notes: the ticket events that queue one.

  ticket created           -> 'ticket_created'
  escalated_at newly set   -> 'escalation'
  a customer reply         -> 'customer_reply' (significant new information)

Each receiver only queues a ResolutionTrigger (resolution.queue_trigger) when
the master AI switch, the hub switch `automatic_internal_notes` and the
matching ResolutionSettings mode are on; the scheduled task writes the note,
so no save ever waits on a model provider. Receivers never raise.

No recursion: a comment created from an AI output (source='ai_note') is
internal and is ignored here, and so is every internal, system or staff
comment — only a customer's own reply counts as new information.
"""
from __future__ import annotations

import logging

from django.db.models.signals import post_init, post_save
from django.dispatch import receiver

from psa.models import Ticket, TicketComment

from .resolution import AI_NOTE_SOURCE, queue_trigger

logger = logging.getLogger('service_intelligence.resolution')

CUSTOMER_SOURCES = ('portal', 'email')


@receiver(post_init, sender=Ticket, dispatch_uid='si_resolution_ticket_init')
def _remember_escalation(sender, instance, **kwargs):
    instance._si_prev_escalated_at = instance.__dict__.get('escalated_at')


@receiver(post_save, sender=Ticket, dispatch_uid='si_resolution_ticket_saved')
def _ticket_saved(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    try:
        if created:
            queue_trigger(instance, 'ticket_created')
        elif instance.escalated_at and not getattr(instance, '_si_prev_escalated_at', None):
            queue_trigger(instance, 'escalation')
        instance._si_prev_escalated_at = instance.escalated_at
    except Exception:  # noqa: BLE001
        logger.exception('Resolution Intelligence ticket hook failed')


def is_customer_reply(comment) -> bool:
    if comment.is_internal or comment.is_system or comment.source == AI_NOTE_SOURCE:
        return False
    if comment.source in CUSTOMER_SOURCES:
        return True
    if comment.author_id:
        from psa.visibility import is_msp_staff
        return not is_msp_staff(comment.author)
    return False


@receiver(post_save, sender=TicketComment, dispatch_uid='si_resolution_comment_saved')
def _comment_saved(sender, instance, created, raw=False, **kwargs):
    if not created or raw:
        return
    try:
        if is_customer_reply(instance):
            queue_trigger(instance.ticket, 'customer_reply')
    except Exception:  # noqa: BLE001
        logger.exception('Resolution Intelligence comment hook failed')
