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

import uuid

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
