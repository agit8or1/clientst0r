"""115.15 panel sections for Resolution Intelligence: "Suggested solutions"
(115.5) and "AI internal note" (115.6).

Visibility is computed once per request and shared by both sections
(resolution.panel_flags): the master AI switch (already read by the page),
one memoized Service Intelligence settings read, and the technician's AI
access on the ticket. With AI or the switches off the sections cost no
query of their own. The outputs shown are read with one query, also once
per request (`state`).
"""
from __future__ import annotations

import logging

from . import resolution
from .panel import register_section

logger = logging.getLogger('service_intelligence.resolution')

BASIS_LABELS = {
    'fact': ('Fact', 'Stated in the ticket material (cited).'),
    'assumption': ('Assumption', 'Inferred by the AI, not confirmed.'),
    'hypothesis': ('Hypothesis', 'A possibility to test.'),
}


def _suggestions_visible(request, ticket):
    return resolution.panel_flags(request, ticket)['suggestions']


def _note_visible(request, ticket):
    return resolution.panel_flags(request, ticket)['notes']


def register():
    register_section('resolution_suggestions', 'Suggested solutions',
                     'service_intelligence/_resolution_suggestions.html', order=40,
                     visible=_suggestions_visible, icon='fa-lightbulb')
    register_section('resolution_note', 'AI internal note', 'service_intelligence/_resolution_note.html',
                     order=45, visible=_note_visible, icon='fa-note-sticky')


def _decorate(output):
    """Template-friendly copy of an output: basis labels on every claim."""
    if output is None:
        return None
    r = dict(output.result or {})

    def label(items):
        out = []
        for c in items or []:
            c = dict(c)
            c['basis_label'], c['basis_help'] = BASIS_LABELS.get(c.get('basis'), BASIS_LABELS['hypothesis'])
            out.append(c)
        return out

    for key in ('likely_causes', 'alternative_causes', 'findings'):
        if key in r:
            r[key] = label(r[key])
    if r.get('suspected_cause'):
        r['suspected_cause'] = label([r['suspected_cause']])[0]
    return {'obj': output, 'r': r}


def state(request, ticket) -> dict:
    """Everything both sections render, once per request."""
    cache = getattr(request, '_si_resolution_state', None)
    if cache is not None and cache.get('ticket') == ticket.pk:
        return cache
    from .models import ResolutionOutput
    flags = resolution.panel_flags(request, ticket)
    data = {'ticket': ticket.pk, 'flags': flags, 'suggestions': None, 'note': None, 'message': None}
    if flags['suggestions'] or flags['notes']:
        try:
            pending = list(ResolutionOutput.objects.filter(ticket=ticket, status=ResolutionOutput.STATUS_PENDING)
                           .select_related('requested_by').order_by('-created_at', '-pk')[:4])
        except Exception:  # noqa: BLE001
            logger.exception('Could not read Resolution Intelligence outputs')
            pending = []
        data['suggestions'] = _decorate(next((o for o in pending if o.kind == o.KIND_SUGGESTIONS), None))
        data['note'] = _decorate(next((o for o in pending if o.kind == o.KIND_NOTE), None))
        session = getattr(request, 'session', None)
        if session is not None:
            data['message'] = session.pop(resolution.SESSION_MESSAGE_KEY.format(ticket.pk), None)
    request._si_resolution_state = data
    return data


def panel_context(request, ticket, page=None) -> dict:
    """For the hub's lazily loaded panel (section `context` callables take
    (request, ticket, page)): the same data the templates read through
    {% si_resolution_state %}, under the key `res`."""
    return {'res': state(request, ticket)}
