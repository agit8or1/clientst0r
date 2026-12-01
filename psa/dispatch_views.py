"""Phase 114.1: JSON endpoints that schedule tickets from the dispatch board.

All of them POST, need a write-capable session, and go through psa.dispatch,
which checks permissions, customer boundaries, conflicts and concurrency and
writes the audit log. Responses: ``{"ok": true, "appointment": {...},
"warnings": [...], "undo": {...}}`` or ``{"ok": false, "error": code,
"message": ..., "warnings": [...]}`` with 400/403/404/409.
"""
import json
from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.decorators import require_write

from . import dispatch
from .feature_flags import require_psa_enabled


def _payload(request):
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body or b'{}')
        except ValueError:
            raise dispatch.DispatchError('invalid', 'Malformed request.')
        if not isinstance(data, dict):
            raise dispatch.DispatchError('invalid', 'Malformed request.')
        return data
    return request.POST.dict()


def _when(value, label):
    if value in (None, ''):
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        raise dispatch.DispatchError('invalid', f'{label} is not a valid date and time.')
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _flag(data, key):
    return str(data.get(key, '')).lower() in ('1', 'true', 'yes', 'on')


def _version(data):
    try:
        return int(data.get('version'))
    except (TypeError, ValueError):
        raise dispatch.DispatchError('invalid', 'The appointment version is missing.')


def _respond(result):
    return JsonResponse({'ok': True, 'action': result.action,
                         'appointment': dispatch.as_dict(result.appointment),
                         'warnings': result.warnings, 'undo': result.undo})


def _guard(fn):
    def wrapper(request, *args, **kwargs):
        try:
            return fn(request, *args, **kwargs)
        except dispatch.DispatchError as e:
            return JsonResponse(e.as_dict(), status=e.status)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
@_guard
def appointment_create(request):
    """Schedule a ticket: ticket, technician, start, end, mode, site, notes, confirm."""
    data = _payload(request)
    ticket = dispatch.scoped_ticket(request, str(data.get('ticket') or '').strip())
    result = dispatch.schedule(
        request, ticket, technician_id=data.get('technician'),
        start=_when(data.get('start'), 'Start'), end=_when(data.get('end'), 'End'),
        mode=data.get('mode') or 'remote', site_id=data.get('site'),
        notes=str(data.get('notes') or ''), confirm=_flag(data, 'confirm'))
    return _respond(result)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
@_guard
def appointment_update(request, pk):
    """Move, resize or edit: version plus any of technician, start, end, mode, site, notes, confirm."""
    data = _payload(request)
    appt = dispatch.scoped_appointment(request, pk)
    result = dispatch.update(
        request, appt, expected_version=_version(data), technician_id=data.get('technician'),
        start=_when(data.get('start'), 'Start'), end=_when(data.get('end'), 'End'),
        mode=data.get('mode') or None, site_id=data.get('site') if 'site' in data else None,
        notes=data.get('notes') if 'notes' in data else None, confirm=_flag(data, 'confirm'))
    return _respond(result)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
@_guard
def appointment_unschedule(request, pk):
    """Return the ticket to the queue: version."""
    data = _payload(request)
    appt = dispatch.scoped_appointment(request, pk)
    return _respond(dispatch.unschedule(request, appt, expected_version=_version(data)))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
@_guard
def appointment_undo(request, pk):
    """Undo the last change: the ``undo`` object a previous response returned."""
    data = _payload(request)
    appt = dispatch.scoped_appointment(request, pk)
    action = data.get('action')
    if action == 'unschedule':
        result = dispatch.unschedule(request, appt, expected_version=_version(data))
    elif action == 'restore':
        state = data.get('state')
        if isinstance(state, str):
            try:
                state = json.loads(state)
            except ValueError:
                state = None
        if not isinstance(state, dict):
            raise dispatch.DispatchError('invalid', 'Nothing to undo.')
        result = dispatch.restore(request, appt, expected_version=_version(data), state=state,
                                  confirm=_flag(data, 'confirm'))
    else:
        raise dispatch.DispatchError('invalid', 'Nothing to undo.')
    if data.get('restore_assignee') not in (None, ''):
        dispatch.restore_assignee(request, appt.ticket, data.get('restore_assignee'))
    return _respond(result)
