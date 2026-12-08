"""Bulk-action previews (113.11): before a bulk action runs, the rows it will
change, then one Confirm.

A list's bulk form sends ``bulk_step=preview``. The bulk view works out the
rows exactly as it would act on them (same scoping, same status filter), and
while the step is "preview" it renders ``core/bulk_preview.html`` instead of
acting: the affected rows, the rows that will be skipped, and a form that
posts the same fields again without the step. Nothing changes until that
second POST, which goes through the view's own permission checks again.

The preview adds a step; it never replaces a check. A form that already asks
for confirmation keeps asking, and a direct POST without the step (API
clients, scripts) is handled exactly as before.
"""
from __future__ import annotations

from django.shortcuts import render

STEP_FIELD = 'bulk_step'
PREVIEW = 'preview'
# Fields never echoed into the confirm form.
_NOT_ECHOED = {'csrfmiddlewaretoken', STEP_FIELD}
MAX_ROWS = 200


def wants_preview(request):
    return request.method == 'POST' and request.POST.get(STEP_FIELD) == PREVIEW


def echoed_fields(request):
    """(name, value) pairs of the original POST, for the confirm form."""
    out = []
    for name in request.POST:
        if name in _NOT_ECHOED:
            continue
        for value in request.POST.getlist(name):
            out.append((name, value))
    return out


def render_preview(request, *, title, action_label, rows, cancel_url, skipped=0,
                   note='', danger=False, columns=None):
    """The preview page. `rows` are dicts with ``label`` and optional
    ``detail``/``href``; `skipped` counts selected rows the action will not
    touch (wrong status, out of reach). With no rows the confirm button is
    not drawn."""
    rows = list(rows)
    return render(request, 'core/bulk_preview.html', {
        'title': title,
        'action_label': action_label,
        'rows': rows[:MAX_ROWS],
        'more': max(0, len(rows) - MAX_ROWS),
        'count': len(rows),
        'skipped': max(0, int(skipped or 0)),
        'note': note,
        'danger': danger,
        'columns': columns or ('Item', 'Details'),
        'fields': echoed_fields(request),
        'action_url': request.path,
        'cancel_url': cancel_url,
    })
