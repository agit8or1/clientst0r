"""Copy reports for the rapid-copy monitor (roadmap 151.13).

``copy_event`` - POST /vault/<pk>/copied/: the entry page's copy buttons
report that a secret was copied to the clipboard. Counted for the signed-in
user only (metric copy_event, rule rapid_copy, alert only: a report from the
browser never suspends anyone). The request carries no value; the user must
be able to reveal the entry (vault_view_password at its customer, or its
owner for a personal entry), otherwise 404. Answers 204.
"""
from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.views.decorators.http import require_POST

from .models import Password
from .permissions import can_access_password


@login_required
@require_POST
def copy_event(request, pk):
    password = Password.objects.filter(pk=pk).first()
    if password is None or not can_access_password(request.user, password):
        raise Http404
    from . import detection
    try:
        detection.record_copy_event(request.user, password)
    except Exception:  # noqa: BLE001 - a lost report changes nothing for the user
        pass
    return HttpResponse(status=204)
