"""Ticket preview for the dashboard's Needs attention panel (Batch 2).

A small read-only HTML fragment: the ticket's header facts, why it needs
attention, its SLA deadline, the description and the last two messages the
viewer may read. MSP staff only (the panel is staff-only); the ticket must be
in the ticket list's own scope (psa.views._scoped_ticket_qs), so the preview
never shows a ticket the ticket page would refuse. Opening it changes
nothing: no presence, no read marker, no audit noise.
"""
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from .feature_flags import require_psa_enabled
from .visibility import is_msp_staff, visible_comments


@login_required
@require_psa_enabled
def ticket_preview(request, ticket_number):
    from . import attention
    from .views import _scoped_ticket_qs
    if not is_msp_staff(request.user):
        raise Http404('Not found')
    qs = _scoped_ticket_qs(request).filter(ticket_number=ticket_number)
    ticket = qs.select_related('site').first()
    if ticket is None:
        raise Http404('Not found')
    now = timezone.now()
    prepared = attention.prepare(request, qs, 'all', now)
    rows = attention.rows(prepared, limit=1, now=now)
    row = rows[0] if rows else None
    comments = list(visible_comments(ticket, request.user).filter(is_system=False)
                    .select_related('author').order_by('-created_at', '-pk')[:2])
    return render(request, 'psa/_ticket_preview.html', {
        'ticket': ticket, 'row': row, 'comments': comments,
        'errors': prepared.viewer.errors,
    })
