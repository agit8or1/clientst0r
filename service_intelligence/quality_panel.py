"""115.11 "Closure readiness" section for the Service Intelligence ticket
panel (115.15). The panel calls `panel_context(request, ticket)` and includes
templates/service_intelligence/_panel_quality.html with the result.

Cost: one query (the policies that could apply) when no rule applies, which
is the default; a handful more when rules apply. Never a query per row.
"""
from __future__ import annotations

from django.urls import reverse

from service_intelligence import quality


def visible(request, ticket):
    """MSP staff only (the records are internal)."""
    from psa.visibility import is_msp_staff
    return is_msp_staff(request.user)


def panel_context(request, ticket):
    if not visible(request, ticket):
        return {'si_quality': None}
    rows = quality.closure_status(ticket, request.user)
    missing = [r for r in rows if r['state'] == 'missing']
    return {'si_quality': {
        'applies': bool(rows),
        'rows': rows,
        'missing': missing,
        'met_count': sum(1 for r in rows if r['state'] == 'met'),
        'overridden_count': sum(1 for r in rows if r['state'] == 'overridden'),
        'ready': not missing,
        'readiness_url': reverse('service_intelligence:quality_ticket',
                                 kwargs={'ticket_number': ticket.ticket_number}),
        'can_override': bool(missing) and quality.can_override(request.user, ticket),
    }}
