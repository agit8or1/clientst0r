"""Audit-before-action for sensitive operations (roadmap 117.10).

Two ways to write an audit entry:

* `require_audit(...)` for sensitive operations: credential disclosure,
  privileged and permission changes, API key changes, destructive operations,
  sensitive exports and integration changes. The entry is written (in the
  caller's transaction when there is one) BEFORE the secret is disclosed or
  the change is made; when it cannot be written the failure is reported
  (audit.health) and `AuditUnavailable` is raised, so the operation does not
  happen. Callers turn it into a clear "try again later" error (HTTP 503).
* `audit_or_report(...)` for ordinary low-risk events (an API read): the
  operation continues when the write fails, and the failure is reported
  (log, administrator e-mail, system warning, and a catch-up entry).

Every entry carries the actor, customer, operation, timestamp, result and
the request's correlation id (`extra_data['correlation_id']`, also sent back
as the X-Request-ID response header by audit.middleware).
"""
from __future__ import annotations

import contextvars
import uuid
from contextlib import contextmanager
from functools import wraps

from django.db import transaction

from . import health

REQUEST_ATTR = '_audit_correlation_id'
HEADER = 'X-Request-ID'
UNAVAILABLE_MESSAGE = ('This action could not be recorded in the audit log, so it was not carried out. '
                       'Try again shortly; an administrator has been notified.')


class AuditUnavailable(Exception):
    """A required audit entry could not be written; the operation must not proceed."""

    def __init__(self, operation=''):
        super().__init__(UNAVAILABLE_MESSAGE)
        self.operation = operation


def _django_request(request):
    return getattr(request, '_request', request)


def correlation_id(request=None):
    """The current request's correlation id (created on first use), or ''
    outside a request."""
    if request is None:
        from accounts.authz_cache import current_request
        request = current_request()
    if request is None:
        return ''
    req = _django_request(request)
    cid = getattr(req, REQUEST_ATTR, None)
    if not cid:
        cid = uuid.uuid4().hex
        try:
            setattr(req, REQUEST_ATTR, cid)
        except Exception:  # pragma: no cover - read-only request objects
            return cid
    return cid


def _write(fields):
    from .models import AuditLog
    user = fields.pop('user', None)
    extra = dict(fields.pop('extra_data', None) or {})
    request = fields.pop('request', None)
    if request is not None:
        from core.client_ip import get_client_ip
        req = _django_request(request)
        fields.setdefault('ip_address', get_client_ip(req))
        fields.setdefault('user_agent', (req.META.get('HTTP_USER_AGENT', '') or '')[:500])
        fields.setdefault('path', (getattr(req, 'path', '') or '')[:500])
        cid = correlation_id(req)
        if cid:
            extra.setdefault('correlation_id', cid)
        api_key = getattr(request, 'api_key', None) or getattr(req, 'api_key', None)
        if api_key is not None:
            extra.setdefault('api_key_id', api_key.pk)
            extra.setdefault('api_key_prefix', api_key.key_prefix)
            extra.setdefault('auth', 'api_key')
    return AuditLog.log(user=user, extra_data=extra, **fields)


def require_audit(operation, **fields):
    """Write a durable audit entry or raise AuditUnavailable.

    `fields` are AuditLog.log arguments plus an optional `request`. Inside an
    atomic block the entry commits (or rolls back) with the change it
    describes; a savepoint keeps a failed write from poisoning the caller's
    transaction."""
    fields.setdefault('extra_data', {})
    fields['extra_data'] = dict(fields['extra_data'], operation=operation)
    try:
        with transaction.atomic():
            return _write(fields)
    except AuditUnavailable:
        raise  # an audited change's own write failed: already reported
    except Exception as exc:
        health.note_failure(exc, operation=operation, required=True)
        raise AuditUnavailable(operation) from None


def audit_or_report(operation, **fields):
    """Write an audit entry; on failure report it and return None."""
    fields.setdefault('extra_data', {})
    fields['extra_data'] = dict(fields['extra_data'], operation=operation)
    try:
        with transaction.atomic():
            return _write(fields)
    except Exception as exc:
        health.note_failure(exc, operation=operation, required=False)
        return None


# --- audited changes (roadmap 117.50) -----------------------------------------
#
# Sensitive web operations whose audit entries are written by shared code
# (role and membership signals, technician-access services, integration
# connection signals, a view's own AuditLog call) run inside an audited
# change: one transaction in which EVERY audit entry is required. An entry
# that cannot be written raises AuditUnavailable (and is reported through
# audit.health); even when the calling code swallows that exception the
# change is marked failed and the whole transaction is rolled back at the end,
# so nothing is committed without its audit entry. Views use the
# `audited_change` decorator, which answers the refusal with the same 503 as
# 117.10; exports use `audited_export`, which writes the entry before the
# file leaves.

class _Scope:
    __slots__ = ('operation', 'failed', 'written')

    def __init__(self, operation):
        self.operation = operation
        self.failed = False
        self.written = 0


_SCOPE = contextvars.ContextVar('audit_required_scope', default=None)

UNSAFE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')


def current_scope():
    """The audited change in progress, or None."""
    return _SCOPE.get()


def _store(save):
    """The single low-level write of an audit entry inside an audited change
    (tests patch it to simulate an unavailable audit log)."""
    save()


def store_entry(save, adding=True):
    """Called by AuditLog.save. Outside an audited change: just save. Inside:
    save in a savepoint; on failure mark the change failed, report it and
    raise AuditUnavailable."""
    scope = _SCOPE.get()
    if scope is None or not adding:
        return save()
    try:
        with transaction.atomic():
            _store(save)
    except Exception as exc:
        scope.failed = True
        health.note_failure(exc, operation=scope.operation, required=True)
        raise AuditUnavailable(scope.operation) from None
    scope.written += 1
    return None


@contextmanager
def required_audit_scope(operation):
    """Run a sensitive change in one transaction in which every audit entry is
    required; raise AuditUnavailable (rolling everything back) when one could
    not be written. Nested scopes join the outer one."""
    outer = _SCOPE.get()
    if outer is not None:
        with transaction.atomic():
            yield outer
        return
    scope = _Scope(operation)
    token = _SCOPE.set(scope)
    try:
        with transaction.atomic():
            yield scope
            if scope.failed:
                raise AuditUnavailable(operation)
    finally:
        _SCOPE.reset(token)


def _wants_json(request):
    req = _django_request(request)
    accept = req.META.get('HTTP_ACCEPT', '') or ''
    return (req.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in accept
            or (req.content_type or '').startswith('application/json'))


def unavailable_response(request):
    """The 117.10 refusal: HTTP 503 with UNAVAILABLE_MESSAGE (JSON for script
    calls, plain text otherwise). Messages queued by the refused view are
    dropped: they described a change that did not happen."""
    from django.http import HttpResponse, JsonResponse
    req = _django_request(request)
    try:
        from django.contrib.messages import get_messages
        storage = get_messages(req)
        for _m in storage:
            pass
        storage.used = True
    except Exception:  # pragma: no cover - no message storage on this request
        pass
    if _wants_json(req):
        response = JsonResponse({'error': UNAVAILABLE_MESSAGE, 'success': False}, status=503)
    else:
        response = HttpResponse(UNAVAILABLE_MESSAGE, status=503, content_type='text/plain; charset=utf-8')
    response['Retry-After'] = '30'
    return response


def audited_change(operation, methods=UNSAFE_METHODS):
    """View decorator: run the view's changing requests (`methods`) as an
    audited change; when an audit entry cannot be written nothing is
    committed and the answer is the 117.10 503. Safe requests run as before."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if request.method not in methods:
                return view_func(request, *args, **kwargs)
            correlation_id(request)
            try:
                with required_audit_scope(operation):
                    return view_func(request, *args, **kwargs)
            except AuditUnavailable:
                return unavailable_response(request)
        wrapped.audited_change = operation
        return wrapped
    return decorator


def is_export_response(response):
    """A file handed out to the browser: an attachment, or CSV / spreadsheet /
    archive content."""
    disposition = (response.get('Content-Disposition') or '').lower() if hasattr(response, 'get') else ''
    ctype = (response.get('Content-Type') or '').lower() if hasattr(response, 'get') else ''
    return ('attachment' in disposition or ctype.startswith('text/csv')
            or 'spreadsheet' in ctype or 'ms-excel' in ctype or ctype.startswith('application/zip')
            or 'filename=' in disposition)


def audited_export(operation, object_type='export', own_entry=False):
    """View decorator for exports and downloads: when the view answers with a
    file (is_export_response), an `export` audit entry (actor, customer,
    path, query, file name, correlation id) is written before the file
    leaves; when it cannot be written the file is not sent (117.10 503).
    Entries the view writes itself are required too (audited change).

    ``own_entry=True``: the view already writes its own audit entry for the
    export (with richer detail); the generic entry is then added only when the
    view wrote none, so the file never leaves without an entry and there is no
    duplicate (117.99)."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            correlation_id(request)
            response = None
            try:
                with required_audit_scope(operation) as scope:
                    response = view_func(request, *args, **kwargs)
                    if response is not None and getattr(response, 'status_code', 200) < 300 \
                            and is_export_response(response) and not (own_entry and scope.written):
                        _record_export(request, operation, object_type, response, kwargs)
            except AuditUnavailable:
                if response is not None:
                    # Never stream the refused file: release its open file or iterator. Not
                    # response.close(), which sends request_finished mid-request and makes
                    # Django close this request's database connection.
                    for closer in list(getattr(response, '_resource_closers', ())):
                        try:
                            closer()
                        except Exception:  # pragma: no cover
                            pass
                    if hasattr(response, '_resource_closers'):
                        response._resource_closers.clear()
                return unavailable_response(request)
            return response
        wrapped.audited_export = operation
        return wrapped
    return decorator


def _record_export(request, operation, object_type, response, view_kwargs):
    req = _django_request(request)
    user = getattr(req, 'user', None)
    if user is not None and not getattr(user, 'is_authenticated', False):
        user = None
    org = getattr(req, 'current_organization', None)
    if org is None:
        try:
            from core.middleware import get_request_organization
            org = get_request_organization(req)
        except Exception:
            org = None
    disposition = response.get('Content-Disposition') or ''
    filename = ''
    if 'filename=' in disposition:
        filename = disposition.split('filename=', 1)[1].strip().strip('"')[:200]
    from .middleware import is_sensitive_field
    query = {k: v[:200] for k, v in req.GET.items() if not is_sensitive_field(k, req.path)}
    object_id = next((v for v in view_kwargs.values() if isinstance(v, int)), None)
    require_audit(operation, request=req, user=user, action='export', organization=org,
                  object_type=object_type, object_id=object_id,
                  object_repr=(filename or operation)[:255],
                  description=f'Export: {operation}' + (f' ({filename})' if filename else ''),
                  extra_data={'event': 'export', 'filename': filename, 'query': query,
                              'content_type': (response.get('Content-Type') or '')[:100]})
