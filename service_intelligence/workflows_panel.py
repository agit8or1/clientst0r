"""Workflow Intelligence section of the Service Intelligence ticket panel
(115.15). The panel host calls ``panel_context(request, ticket)`` and
includes ``service_intelligence/_panel_workflows.html`` with the result
under the name ``wf``. One query (the ticket's steps, joined to their
dependency and assignee); nothing for customers.
"""
from . import workflows as wf

TEMPLATE = 'service_intelligence/_panel_workflows.html'
MAX_SHOWN = 8


def panel_context(request, ticket, items=None):
    """Context for the panel section, or None when the user isn't MSP
    staff. `items`: the ticket's checklist rows when the page already read
    them (with depends_on select_related), so no extra query is made."""
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        return None
    if items is None:
        items = list(ticket.checklist_items.select_related('depends_on', 'assigned_to'))
    ordered = wf.ordered_for_display(items)
    open_steps = [i for i in ordered if not i.is_completed and i.branch_state in ('none', 'taken')]
    return {
        'ticket': ticket,
        'progress': wf.progress(items),
        'has_steps': bool(items),
        'next_steps': open_steps[:MAX_SHOWN],
        'more': max(0, len(open_steps) - MAX_SHOWN),
        'has_branches': any(i.branch_on for i in items),
    }
