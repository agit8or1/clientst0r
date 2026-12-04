"""Support policy (116.10 – 116.12): the customer page section, the
verifiable record, the Service Intelligence ticket panel section and the
new-ticket hook that attaches policy checklists."""
import logging

from django.db.models.signals import post_save

from . import policies
from .sections import register_section
from .verification import register_verifiable

logger = logging.getLogger('customer360.policies')


def _attach_policy_checklists(sender, instance, created, raw=False, **kwargs):
    """116.12: a new ticket gets its customer's matching policy checklists.
    One query (the customer's matching rules) when none apply."""
    if not created or raw:
        return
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
    post_save.connect(_attach_policy_checklists, sender=Ticket, dispatch_uid='c360_policy_checklists')


_register()
