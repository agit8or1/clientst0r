"""Ticket queues page (113.19): the viewer's own saved ticket views, the shared
queues they may see and the built-in presets, each with a count.

A count is the number of tickets the queue's list shows *this viewer*: the
saved query string goes through the same parsing and filtering as the ticket
list (psa.views._ticket_list_filter), which starts from the viewer's own
ticket scope. A shared queue therefore never counts or lists a ticket the
viewer could not open from the ticket list.
"""
from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import QueryDict
from django.shortcuts import render
from django.urls import reverse

from .feature_flags import require_psa_enabled

MAX_COUNTED = 40


def queue_count(request, query: str) -> int:
    from .views import _ticket_list_filter
    return _ticket_list_filter(request, QueryDict(query or ''), '')['qs'].count()


def _rows(request):
    from core.models import SavedView
    from core.workspace import SAVED_VIEW_LISTS, clean_query, may_manage_shared, shared_views_for
    base = reverse('psa:ticket_list')
    rows = []
    for v in SavedView.objects.filter(user=request.user, list_key='tickets').select_related('shared_group'):
        rows.append({'kind': 'mine', 'name': v.name, 'query': clean_query('tickets', v.query), 'id': v.pk,
                     'shared': v.shared,
                     'shared_with': (v.shared_group.name if v.shared_group_id else 'every technician')
                     if v.shared else ''})
    for v in shared_views_for(request.user, 'tickets'):
        rows.append({'kind': 'shared', 'name': v.name, 'query': clean_query('tickets', v.query), 'id': v.pk,
                     'shared': True, 'owner': v.user.get_full_name() or v.user.username,
                     'shared_with': v.shared_group.name if v.shared_group_id else 'every technician'})
    for name, q in SAVED_VIEW_LISTS['tickets']['presets']:
        rows.append({'kind': 'preset', 'name': name, 'query': q})
    for i, r in enumerate(rows):
        r['url'] = f'{base}?{r["query"]}' if r['query'] else f'{base}?view=all'
        r['count'] = queue_count(request, r['query']) if i < MAX_COUNTED else None
    return rows, may_manage_shared(request.user)


@login_required
@require_psa_enabled
def ticket_queues(request):
    from .views import _staff_or_403
    _staff_or_403(request)
    rows, manager = _rows(request)
    return render(request, 'psa/ticket_queues.html', {
        'rows': rows, 'can_share': manager,
        'mine': [r for r in rows if r['kind'] == 'mine'],
        'shared': [r for r in rows if r['kind'] == 'shared'],
        'presets': [r for r in rows if r['kind'] == 'preset'],
    })
