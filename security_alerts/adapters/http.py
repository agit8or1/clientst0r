"""Bounded outbound HTTP for security vendor adapters (roadmap 84.1 / 84.5).

One small client for the security connectors, so every adapter gets the
same rules:

* explicit timeouts on every call (connect and read), never unbounded;
* redirects are not followed (a bearer token never travels to another host);
* only https URLs on the hosts the adapter declares are contacted (SSRF);
* reads (GET) are retried on 429, 5xx and connection errors with
  exponential backoff, a few times only; a Retry-After longer than the
  in-process cap is raised to the caller, which records it so the scheduled
  poller waits (events.source_health_store.due) instead of sleeping;
* writes (POST) are retried only on 429 — a rejected request was never
  processed. A 5xx or a timeout on a write is ambiguous: it is raised as
  ``AmbiguousWrite`` and the caller reads the vendor's state back instead of
  sending again.

Errors carry ``status_code`` / ``retry_after`` / ``health_reason`` so the
monitoring health contract classifies them, and their text never contains a
credential (callers redact with integrations.health.redact_for as well).
"""
import time
from urllib.parse import urlsplit

import requests

CONNECT_TIMEOUT = 5
READ_TIMEOUT = 20
MAX_READ_ATTEMPTS = 3
MAX_WRITE_ATTEMPTS = 2
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 8.0
# A Retry-After longer than this is not slept on in-process.
MAX_INLINE_RETRY_AFTER = 10
RETRY_STATUSES = (429, 500, 502, 503, 504)

# Tests patch this to avoid real sleeps.
_sleep = time.sleep


class VendorHTTPError(Exception):
    """A vendor call failed. ``status_code`` is the HTTP status (None for a
    network error), ``retry_after`` seconds when the vendor said so."""

    def __init__(self, message, *, status_code=None, retry_after=None, health_reason=''):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        if health_reason:
            self.health_reason = health_reason


class AmbiguousWrite(VendorHTTPError):
    """A write got no clear answer (timeout, connection error or 5xx): it may
    or may not have been applied, so it is never sent again blindly."""


class HostNotAllowed(VendorHTTPError):
    health_reason = 'configuration_error'


def check_url(url, allowed_hosts):
    """Refuse anything but https on an allowed host (exact name or a
    ``.suffix`` entry)."""
    parts = urlsplit(url or '')
    host = (parts.hostname or '').lower()
    if parts.scheme != 'https' or not host:
        raise HostNotAllowed('Only https vendor URLs are used.')
    for allowed in allowed_hosts:
        allowed = allowed.lower()
        if host == allowed or (allowed.startswith('.') and host.endswith(allowed)):
            return url
    raise HostNotAllowed(f'The host {host} is not an API host of this vendor.')


def _retry_after(response):
    try:
        return max(0, int(float((response.headers or {}).get('Retry-After'))))
    except (TypeError, ValueError):
        return None


def _backoff(attempt):
    return min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * (2 ** attempt))


def _error_for(response, label):
    status = response.status_code
    reason = 'auth_failed' if status == 401 else 'permission_denied' if status == 403 else ''
    return VendorHTTPError(f'{label} answered HTTP {status}', status_code=status,
                           retry_after=_retry_after(response), health_reason=reason)


def _send(method, url, *, is_write, label, **kw):
    """One attempt. Returns the response, or None for a retryable network
    error on a read; raises AmbiguousWrite for a network error on a write."""
    try:
        return requests.request(method, url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), allow_redirects=False, **kw)
    except requests.RequestException as exc:
        kind = 'timeout' if isinstance(exc, requests.Timeout) else 'endpoint_unavailable'
        if is_write:
            raise AmbiguousWrite(f'{label} did not answer ({type(exc).__name__}); the request may or may '
                                 f'not have been applied', health_reason=kind) from None
        return None


def _wait_before_retry(response, attempt, label):
    """Seconds to wait before the next attempt; raises when the vendor asks
    for longer than is slept in-process (the poller then waits)."""
    wait = _retry_after(response)
    if wait is not None and wait > MAX_INLINE_RETRY_AFTER:
        raise _error_for(response, label)
    return max(wait or 0, _backoff(attempt))


def _next_wait(response, attempt, *, last, is_write, retry_statuses, attempts, label):
    """After a failed attempt: seconds to wait before retrying, or raise."""
    if response is None:
        if last:
            raise VendorHTTPError(f'{label} unreachable after {attempts} attempts',
                                  health_reason='endpoint_unavailable')
        return _backoff(attempt)
    status = response.status_code
    if is_write and status >= 500:
        raise AmbiguousWrite(f'{label} answered HTTP {status}; the request may or may not have been applied',
                             status_code=status)
    if status not in retry_statuses or last:
        raise _error_for(response, label)
    return _wait_before_retry(response, attempt, label)


def request(method, url, *, allowed_hosts, label, headers=None, params=None, json=None, data=None):
    """Send one bounded request and return the response (2xx only).

    Raises VendorHTTPError (or AmbiguousWrite for an unclear write)."""
    check_url(url, allowed_hosts)
    is_write = method.upper() not in ('GET', 'HEAD')
    attempts = MAX_WRITE_ATTEMPTS if is_write else MAX_READ_ATTEMPTS
    retry_statuses = (429,) if is_write else RETRY_STATUSES
    for attempt in range(attempts):
        response = _send(method, url, is_write=is_write, label=label, headers=headers, params=params,
                         json=json, data=data)
        if response is not None and 200 <= response.status_code < 300:
            return response
        _sleep(_next_wait(response, attempt, last=attempt == attempts - 1, is_write=is_write,
                          retry_statuses=retry_statuses, attempts=attempts, label=label))
    raise VendorHTTPError(f'{label}: no answer')  # pragma: no cover - the last attempt returns or raises


def json_of(response, label):
    try:
        body = response.json()
    except ValueError:
        raise VendorHTTPError(f'{label} answered with something that is not JSON',
                              health_reason='invalid_response') from None
    if not isinstance(body, dict):
        raise VendorHTTPError(f'{label} answered with an unexpected JSON shape', health_reason='invalid_response')
    return body
