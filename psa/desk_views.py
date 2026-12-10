"""Split workspace (113.20): the ticket pane shown beside the ticket list.

``ticket_pane`` renders one ticket for the right-hand side of the list: the
facts, the latest messages the viewer may read, a reply composer (drafts are
the ticket page's server-side TicketDraft, 113.21), a time-entry form (its
draft is kept in the browser per user and ticket) and status / priority /
owner changes. Every form posts to the ticket page's own endpoints
(ticket_post_comment, time_entry_manual, ticket_quick_action) with the
concurrency markers of psa/desk.py (113.22), so the server applies the same
permission checks and the same "someone changed it meanwhile" hold.

``ticket_changes`` lets the pane ask, while the technician is typing, what
others changed since it was shown (read-only, JSON).

MSP staff only, and only tickets in the ticket list's own scope
(psa.views._scoped_ticket_qs): 404 otherwise.
"""
from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.utils import timezone

from .feature_flags import require_psa_enabled
from .visibility import is_msp_staff, visible_comments

MESSAGES_SHOWN = 6


def _ticket(request, ticket_number):
    from .views import _scoped_ticket_qs
    if not is_msp_staff(request.user):
        raise Http404('Not found')
    ticket = (_scoped_ticket_qs(request).filter(ticket_number=ticket_number)
              .select_related('site', 'contact').first())
    if ticket is None:
        raise Http404('Not found')
    return ticket


@login_required
@require_psa_enabled
def ticket_pane(request, ticket_number):
    from django.db.models import Max
    from .desk import rev_of
    from .models import TicketDraft, TicketPriority, TicketStatus
    from .views import _can_assign, _eligible_assignees, _org_perm
    ticket = _ticket(request, ticket_number)
    visible = visible_comments(ticket, request.user)
    comments = list(visible.select_related('author').order_by('-created_at')[:MESSAGES_SHOWN])
    comments.reverse()
    last_comment_id = visible.aggregate(m=Max('pk'))['m'] or 0
    draft = TicketDraft.objects.filter(user=request.user, ticket=ticket).first()
    closed = bool(ticket.closed_at or (ticket.status_id and ticket.status.is_terminal))
    due = ticket.first_response_due_at if (ticket.first_response_at is None and ticket.first_response_due_at) \
        else ticket.resolution_due_at
    can_edit = _org_perm(request, ticket.organization_id, 'tickets_edit')
    can_assign = _can_assign(request, ticket.organization)
    return render(request, 'psa/_ticket_pane.html', {
        'ticket': ticket,
        'comments': comments,
        'last_comment_id': last_comment_id,
        'ticket_rev': rev_of(ticket),
        'draft': draft,
        'closed': closed,
        'due': due,
        'overdue': bool(due and due < timezone.now() and not ticket.status.pauses_sla),
        'can_edit': can_edit and not closed,
        'can_assign': can_assign and not closed,
        'statuses': list(TicketStatus.objects.filter(is_terminal=False).order_by('sort_order', 'name'))
        if can_edit else [],
        'priorities': list(TicketPriority.objects.order_by('sort_order')) if can_edit else [],
        'assignees': list(_eligible_assignees(ticket.organization).only('id', 'username', 'first_name',
                                                                        'last_name')[:200])
        if can_assign else [],
        'user_id': request.user.pk,
    })


@login_required
@require_psa_enabled
def ticket_changes(request, ticket_number):
    """GET ?last_seen_comment_id=&seen_rev= -> {changes: [{who, what, when}]}."""
    from .desk import as_json, changes_since, markers_from_post
    ticket = _ticket(request, ticket_number)
    last_seen, seen_rev, _ = markers_from_post(request.GET)
    if last_seen is None and seen_rev is None:
        return JsonResponse({'changes': []})
    return JsonResponse({'changes': as_json(changes_since(ticket, request.user, last_seen_comment_id=last_seen,
                                                          seen_rev=seen_rev))})
