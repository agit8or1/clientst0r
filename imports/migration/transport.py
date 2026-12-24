"""HTTP access to the source system.

``RequestsTransport`` is the only code in the rehearsal that touches the
network. Tests replace it with a recorded-fixture transport.

* API calls go to the configured source URL with the API key, through a
  session guarded by ``core.safe_http`` (no metadata endpoints, private ranges
  only on the operator opt-in).
* File downloads are size-capped while streaming. The API key is sent only
  when the download URL is on the API's own host; anything else (e.g. a
  pre-signed storage URL) is fetched without credentials under the public-web
  policy.
"""
from __future__ import annotations

import time
from urllib.parse import urljoin, urlparse

import requests


class SourceUnavailable(Exception):
    """An endpoint could not be read. ``kind``: permission / api_gap / error."""

    def __init__(self, kind, message, status=None):
        super().__init__(message)
        self.kind = kind
        self.status = status


class DownloadRejected(Exception):
    """A file was not downloaded (too large, wrong type, unsafe URL)."""


def classify_status(status):
    if status in (401, 403):
        return 'permission'
    if status in (404, 405, 501):
        return 'api_gap'
    return 'error'


class RequestsTransport:
    timeout = 30

    def __init__(self, base_url, headers):
        from core.safe_http import configured_service_policy, guard_session
        self.base_url = base_url.rstrip('/')
        self.base_host = (urlparse(self.base_url).hostname or '').lower()
        self.headers = dict(headers)
        self.session = guard_session(requests.Session(), configured_service_policy())

    def get_json(self, path, params=None):
        url = f"{self.base_url}{path}"
        try:
            resp = self.session.get(url, params=params or {}, headers=self.headers,
                                    timeout=self.timeout, allow_redirects=False)
        except requests.RequestException as exc:
            raise SourceUnavailable('error', f'request failed: {type(exc).__name__}') from exc
        if resp.status_code >= 400:
            raise SourceUnavailable(classify_status(resp.status_code),
                                    f'HTTP {resp.status_code}', status=resp.status_code)
        try:
            return resp.json()
        except ValueError as exc:
            raise SourceUnavailable('error', 'response was not JSON') from exc

    def get_bytes(self, url, max_bytes):
        """Return (content, content_type) or raise DownloadRejected."""
        from core.safe_http import (PUBLIC_WEB, FetchError, UnsafeURLError,
                                    _read_capped, guard_session)
        absolute = urljoin(self.base_url + '/', url)
        host = (urlparse(absolute).hostname or '').lower()
        if urlparse(absolute).scheme not in ('http', 'https'):
            raise DownloadRejected('unsupported URL scheme')
        same_host = host == self.base_host
        if same_host:
            session, headers = self.session, {k: v for k, v in self.headers.items()
                                              if k.lower() != 'content-type'}
        else:
            session, headers = guard_session(requests.Session(), PUBLIC_WEB), {}
        try:
            resp = session.get(absolute, headers=headers, timeout=self.timeout,
                               allow_redirects=False, stream=True)
        except UnsafeURLError as exc:
            raise DownloadRejected('download URL not allowed') from exc
        except requests.RequestException as exc:
            raise DownloadRejected(f'download failed: {type(exc).__name__}') from exc
        with resp:
            if resp.status_code >= 400:
                raise DownloadRejected(f'download returned HTTP {resp.status_code}')
            if resp.status_code != 200:
                raise DownloadRejected(f'unexpected download status {resp.status_code}')
            try:
                body = _read_capped(resp, max_bytes, time.monotonic() + 120)
            except FetchError as exc:
                raise DownloadRejected('file exceeds the size limit') from exc
            ctype = resp.headers.get('Content-Type', '').split(';')[0].strip().lower()
        return body, ctype


class RetryingTransport(RequestsTransport):
    """API sources with documented rate limits (Atera, SuperOps; 95.10).

    Same guarded session and bounded timeout as ``RequestsTransport``, plus:

    * HTTP 429 and 502/503/504 (and connection errors) are retried up to
      ``max_attempts`` times with exponential backoff; a ``Retry-After``
      header is honoured but capped at ``max_wait`` seconds, so one source
      can never hold the scheduler slice for long;
    * ``post_json`` for GraphQL endpoints; a GraphQL ``errors`` array is
      raised as ``SourceUnavailable`` (permission when the message says so,
      otherwise api_gap) instead of being read as data.

    The credentials travel only in the headers given at construction; they
    are never put into an error message.
    """
    timeout = 30
    max_attempts = 4
    base_wait = 2.0
    max_wait = 30.0
    retry_statuses = (429, 502, 503, 504)

    def __init__(self, base_url, headers, sleep=None):
        super().__init__(base_url, headers)
        self.sleep = sleep or time.sleep

    def _wait(self, attempt, resp=None):
        wait = self.base_wait * (2 ** attempt)
        if resp is not None:
            try:
                wait = float(resp.headers.get('Retry-After') or wait)
            except (TypeError, ValueError):
                pass
        self.sleep(max(0.0, min(wait, self.max_wait)))

    def _request(self, method, path, **kwargs):
        url = f"{self.base_url}{path}"
        for attempt in range(self.max_attempts):
            last = attempt == self.max_attempts - 1
            try:
                resp = self.session.request(method, url, headers=self.headers, timeout=self.timeout,
                                            allow_redirects=False, **kwargs)
            except requests.RequestException as exc:
                if last:
                    raise SourceUnavailable('error', f'request failed: {type(exc).__name__}') from exc
                self._wait(attempt)
                continue
            if resp.status_code in self.retry_statuses and not last:
                self._wait(attempt, resp)
                continue
            if resp.status_code == 429:
                raise SourceUnavailable('rate_limited', 'HTTP 429 (rate limit; retried, try again later)',
                                        status=429)
            if resp.status_code >= 400:
                raise SourceUnavailable(classify_status(resp.status_code), f'HTTP {resp.status_code}',
                                        status=resp.status_code)
            try:
                return resp.json()
            except ValueError as exc:
                raise SourceUnavailable('error', 'response was not JSON') from exc
        raise SourceUnavailable('error', 'no response')  # pragma: no cover - loop always returns or raises

    def get_json(self, path, params=None):
        return self._request('GET', path, params=params or {})

    def post_form(self, path, form):
        """Form-encoded POST for OAuth token requests. The form (it holds a
        client secret) is never put into an error message."""
        return self._request('POST', path, data=form)

    def post_json(self, path, payload):
        data = self._request('POST', path, json=payload)
        if isinstance(data, dict) and data.get('errors'):
            raise graphql_error(data['errors'])
        return data


def graphql_error(errors):
    """GraphQL ``errors`` -> SourceUnavailable with a short, secret-free reason."""
    first = errors[0] if isinstance(errors, list) and errors else {}
    message = str((first or {}).get('message') if isinstance(first, dict) else first or 'GraphQL error')[:200]
    lowered = message.lower()
    kind = 'permission' if any(w in lowered for w in ('unauthor', 'forbidden', 'permission', 'access denied',
                                                         'not allowed')) else 'api_gap'
    return SourceUnavailable(kind, f'GraphQL error: {message}')
