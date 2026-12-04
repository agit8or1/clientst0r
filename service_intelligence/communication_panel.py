"""Communication Intelligence part of the Service Intelligence ticket panel
(115.15). The lead wires ``panel_context`` into the panel and includes
templates/service_intelligence/_panel_communication.html with it as
``si_communication``.

Fixed cost: three queries (rules, preferences, pending held replies),
independent of the number of rules, contacts or replies.
"""
from . import communication as comm
from .models.communication import HeldReply


def panel_context(request, ticket, preferences=None):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        return {'visible': False}
    rules = comm.effective_rules(ticket, request.user)
    return {
        'visible': True,
        'preferences': preferences if preferences is not None else comm.effective_preferences(ticket),
        'rules': [{'name': er.rule.name,
                   'check': comm.CHECKERS[er.rule.rule_key].label,
                   'level': er.rule.level,
                   'level_label': er.rule.get_level_display(),
                   'source': er.source,
                   'mandatory': er.rule.mandatory} for er in rules],
        'held_count': HeldReply.objects.filter(ticket=ticket, status='pending').count(),
        'can_manage': comm.can_manage_rules(request.user),
        'ticket': ticket,
    }
