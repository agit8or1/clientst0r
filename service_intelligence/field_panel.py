""""Visit preparation" section of the Service Intelligence ticket panel
(115.9 / 115.15). Visible to MSP staff (no query: the panel counts its
sections on the ticket page); the section itself says when no onsite visit
is planned.

Cost of `panel_context`: one query, when the panel body is rendered — the
ticket's onsite (not returned to the queue) or prepared appointments with
their technician's profile (time zone) and preparation.
"""
from __future__ import annotations

from django.urls import reverse

_CACHE_ATTR = '_si_field_appointments'
MAX_SHOWN = 6


def _appointments(ticket):
    cached = getattr(ticket, _CACHE_ATTR, None)
    if cached is not None:
        return cached
    from django.db.models import Q
    from psa.models import TicketAppointment
    rows = list(TicketAppointment.objects
                .filter(ticket_id=ticket.pk)
                .filter((Q(mode='onsite') & ~Q(status=TicketAppointment.STATUS_CANCELLED))
                        | Q(visit_preparation__isnull=False))
                .select_related('technician', 'technician__profile', 'visit_preparation')
                .order_by('start')[:MAX_SHOWN + 1])
    setattr(ticket, _CACHE_ATTR, rows)
    return rows


def visible(request, ticket):
    from psa.visibility import is_msp_staff
    return bool(is_msp_staff(request.user))


def panel_context(request, ticket, page=None):
    """`page`: what the panel caller already has (`is_msp_staff` is reused)."""
    from service_intelligence import field
    staff = (page or {}).get('is_msp_staff')
    if not (staff if staff is not None else visible(request, ticket)):
        return {'si_field': None}
    rows = []
    for a in _appointments(ticket)[:MAX_SHOWN]:
        try:
            prep = a.visit_preparation
        except Exception:  # noqa: BLE001 — RelatedObjectDoesNotExist: not prepared
            prep = None
        rows.append({
            'appointment': a, 'arrival': field.arrival(a), 'prep': prep,
            'cancelled': a.status == a.STATUS_CANCELLED,
            'sheet_url': (reverse('service_intelligence:visit_sheet', args=[ticket.ticket_number, prep.pk])
                          if prep else ''),
            'prepare_url': ('' if prep or a.status == a.STATUS_CANCELLED else
                            reverse('service_intelligence:visit_prepare', args=[ticket.ticket_number, a.pk])),
        })
    return {'si_field': {'rows': rows, 'more': len(_appointments(ticket)) > MAX_SHOWN}}
