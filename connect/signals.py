"""Ticket lifecycle back to the application that reported the incident
(connect/profiles.py ticket_changed)."""
import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

logger = logging.getLogger('connect')


@receiver(post_save, sender='psa.Ticket', dispatch_uid='connect_profile_ticket_changed')
def profile_ticket_changed(sender, instance, created, raw=False, **kwargs):
    if raw or created:
        return          # a new ticket is announced by profiles._maybe_ticket once it is linked
    from .models import ProfileIncident
    if not ProfileIncident.objects.filter(ticket_id=instance.pk).exists():
        return
    from . import profiles
    try:
        profiles.ticket_changed(instance)
    except Exception:
        # Saving a ticket never fails because a connected application cannot be told; logged with the trace.
        logger.warning('connect: could not queue the ticket status for ticket %s', instance.pk, exc_info=True)
