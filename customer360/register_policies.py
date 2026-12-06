"""Support policy (116.10 – 116.12): the customer page section, the
verifiable record, the Service Intelligence ticket panel section and the
hooks that attach policy checklists to new tickets and to tickets whose type
or queue changes."""
import logging

from django.db.models.signals import post_init, post_save

from . import policies
from .sections import register_section
from .verification import register_verifiable

logger = logging.getLogger('customer360.policies')


_ROUTING = '_c360_policy_routing'
_NOT_LOADED = object()


def _routing(ticket):
    """(type, queue) as held in memory, read from __dict__ so a deferred field
    is never fetched just for this (it reads as not loaded)."""
    d = ticket.__dict__
    return (d.get('ticket_type_id', _NOT_LOADED), d.get('queue_id', _NOT_LOADED))


def _remember_routing(sender, instance, **kwargs):
    setattr(instance, _ROUTING, _routing(instance))


def _routing_changed(ticket, update_fields):
    """True when the type or queue differs from what was loaded. A field not
    loaded before (or now) is unknown, never "changed"."""
    if update_fields is not None and not {'ticket_type', 'ticket_type_id', 'queue', 'queue_id'} & set(update_fields):
        return False   # neither was written; keep the loaded values to compare later
    before = getattr(ticket, _ROUTING, None)
    after = _routing(ticket)
    setattr(ticket, _ROUTING, after)
    if before is None:
        return False
    return any(b is not _NOT_LOADED and a is not _NOT_LOADED and b != a for b, a in zip(before, after))


def _attach_policy_checklists(sender, instance, created, raw=False, update_fields=None, **kwargs):
    """116.12: a new ticket gets its customer's matching policy checklists, and
    so does an open ticket whose type or queue changes later (families already
    on the ticket are skipped, nothing is removed). One query (the customer's
    matching rules) when none apply; none on a save that changes neither."""
    if raw:
        return
    if not created:
        if not _routing_changed(instance, update_fields) or instance.closed_at:
            return
        user = None   # the changer is not known here; the audit entry names no actor
        try:
            rules = policies.matching_rules(instance)
            if rules:
                policies.apply_policy_checklists(instance, user, rules=rules)
        except Exception:  # noqa: BLE001 — never block saving a ticket
            logger.exception('Policy checklists failed for ticket %s', getattr(instance, 'pk', None))
        return
    setattr(instance, _ROUTING, _routing(instance))
    try:
        rules = policies.matching_rules(instance)
        if not rules:
            return
        user = instance.created_by if instance.created_by_id else None
        if user is not None and not policies.access.is_staff(user):
            user = None   # a customer filed it: the audit entry names no customer as the actor
        policies.apply_policy_checklists(instance, user, rules=rules)
    except Exception:  # noqa: BLE001 — never block creating a ticket
        logger.exception('Policy checklists failed for ticket %s', getattr(instance, 'pk', None))


def _register():
    from psa.models import Ticket
    from service_intelligence.panel import register_section as register_panel_section
    from .models import SupportPolicy

    register_verifiable(SupportPolicy, lambda p: p.organization, 'Support policy',
                        edit_perm=policies.EDIT_PERM, default_frequency_days=365)
    register_section('policy', 'Support policy', 'fa-clipboard-list', 'customer360/sections/policy.html',
                     order=47, visible=policies.section_visible, context=policies.section_context,
                     group='operations')
    register_panel_section('policy', 'Support policy', 'customer360/_policy_panel.html', order=10,
                           visible=policies.panel_visible, icon='fa-clipboard-list',
                           context=policies.panel_context)
    post_init.connect(_remember_routing, sender=Ticket, dispatch_uid='c360_policy_routing')
    post_save.connect(_attach_policy_checklists, sender=Ticket, dispatch_uid='c360_policy_checklists')


_register()
