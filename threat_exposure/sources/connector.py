"""The connector SDK (119.4; delivers roadmap 84.1 for pull connectors and
intelligence sources: one SDK).

A connector is a read-only pull client for one source. It implements the
119.2 `feeds.base.FeedFetcher` protocol (key, kinds, default interval,
`fetch(source, checkpoint) -> FetchResult`), so `registry.register_fetcher`
accepts it, and `runner.run_source` gives it the run lifecycle (fetch run
row, checkpoint, counts, redacted errors, rate-limit backoff, stale state).
The base supplies the standard parts of spec section 3:

    connection validation   test_connection(source) -> TestResult (bounded dry run,
                            nothing stored)
    capabilities            `supplies` (record kinds) and `capabilities` (spec 3 keys)
    retrieval               get_json / get_bytes / download through threat_exposure.http
                            (SSRF policy, timeouts, retries with backoff, per-host token
                            bucket, credentials in headers, ETag / Last-Modified)
    pagination              fetch() walks fetch_page() cursors up to `max_pages`, and
                            stops early when the page says so; the checkpoint is
                            advanced only by a complete page
    normalization           normalize(raw) -> FeedRecord | None; a record that fails
                            normalization counts as failed and never stops the run
    error handling          exceptions keep their type (UnsafeURLError, RateLimitedError,
                            DownloadError); messages are redacted
    health                  health(source) -> health.SourceHealth (stored fields only)
    read only               `read_only = True`; a connector only issues GET requests

Customer and asset mapping (for inventory connectors) is the 119.5 writer
interface; public intelligence carries no customer.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from core import safe_http

from .. import http
from ..feeds.base import FeedRecord, FetchResult
from . import health as health_mod


@dataclass
class Page:
    records: list = field(default_factory=list)
    next_cursor: Any = None          # None = last page
    checkpoint: dict = field(default_factory=dict)   # merged into the run checkpoint after the page
    http_status: int | None = None
    not_modified: bool = False


@dataclass
class TestResult:
    ok: bool
    message: str
    http_status: int | None = None
    elapsed_ms: int = 0
    bytes_received: int = 0
    reason: str = ''                 # events.source_health reason on failure


class FeedConnector:
    key = ''
    label = ''
    kinds: tuple = ()
    default_interval_minutes = 360
    supplies: tuple = ()             # feeds.base.RECORD_KINDS it produces
    capabilities: tuple = ()         # spec section 3 capability keys (inventory connectors)
    max_pages = 100
    api_key_header: str | None = None
    extra_hosts: tuple = ()          # hosts besides the source URL's that redirects may reach
    read_only = True

    # --- to implement -----------------------------------------------------------------------------
    def fetch_page(self, source, checkpoint: dict, cursor) -> Page:  # pragma: no cover - interface
        raise NotImplementedError

    def normalize(self, raw) -> FeedRecord | None:
        return raw if isinstance(raw, FeedRecord) else None

    def test_url(self, source) -> str:
        return source.url

    # --- provided ---------------------------------------------------------------------------------
    def allowed_hosts(self, source):
        host = (urlsplit(source.url).hostname or '').lower()
        return {host, *[h.lower() for h in self.extra_hosts]} - {''}

    def get_json(self, source, url, **kw):
        kw.setdefault('allowed_hosts', self.allowed_hosts(source))
        return http.get_json(url, source, api_key_header=self.api_key_header, **kw)

    def get_bytes(self, source, url, **kw):
        kw.setdefault('allowed_hosts', self.allowed_hosts(source))
        return http.get_bytes(url, source, api_key_header=self.api_key_header, **kw)

    def download(self, source, url, **kw):
        kw.setdefault('allowed_hosts', self.allowed_hosts(source))
        return http.download(url, source, api_key_header=self.api_key_header, **kw)

    def fetch(self, source, checkpoint: dict) -> FetchResult:
        result = FetchResult(checkpoint=dict(checkpoint or {}))
        cursor = (checkpoint or {}).get('cursor')
        for _n in range(self.max_pages):
            page = self.fetch_page(source, result.checkpoint, cursor)
            result.http_status = page.http_status or result.http_status
            if page.not_modified:
                result.not_modified = True
                break
            for raw in page.records:
                try:
                    rec = self.normalize(raw)
                except Exception as exc:   # one bad record never stops the run
                    result.failed += 1
                    if len(result.errors) < 20:
                        result.errors.append(http.redact(f'{type(exc).__name__}: {exc}', http.secrets_of(source)))
                    continue
                if rec is None:
                    result.failed += 1
                    continue
                result.records.append(rec)
            result.checkpoint.update(page.checkpoint or {})
            cursor = page.next_cursor
            if cursor is None:
                result.checkpoint.pop('cursor', None)
                break
            result.checkpoint['cursor'] = cursor
        return result

    def test_connection(self, source) -> TestResult:
        """A bounded dry run: one small GET of `test_url`, no conditional
        headers, nothing parsed or stored."""
        from events.source_health import classify_exception
        started = time.monotonic()
        try:
            with self.download(source, self.test_url(source), conditional=False, max_bytes=http.TEST_MAX_BYTES,
                               timeout=http.TEST_TIMEOUT, retries=0, rate_wait=0) as res:
                elapsed = int((time.monotonic() - started) * 1000)
                return TestResult(True, f'Reached {urlsplit(res.url).hostname}: HTTP {res.status_code}, '
                                        f'{res.bytes_received} bytes ({res.content_type or "no content type"}).',
                                  res.status_code, elapsed, res.bytes_received)
        except (safe_http.UnsafeURLError, safe_http.FetchError, http.NetworkRefused) as exc:
            reason, _retry = classify_exception(exc)
            msg = http.redact(exc.args[0] if exc.args else exc, http.secrets_of(source))
            if isinstance(exc, safe_http.DownloadError) and 'exceeds' in msg and exc.status_code == 200:
                # A large feed answered: the endpoint works; the dry run just does not read it all.
                return TestResult(True, f'Reached the source (HTTP 200); the body is larger than the test reads.',
                                  200, int((time.monotonic() - started) * 1000))
            return TestResult(False, msg, getattr(exc, 'status_code', None),
                              int((time.monotonic() - started) * 1000), reason=reason)

    def health(self, source, now=None):
        return health_mod.source_health(source, now, has_fetcher=True)


class GenericFeedConnector(FeedConnector):
    """Used for the connection test of a source whose own fetcher is not
    registered yet: it only validates reachability."""
    key = '_generic'
    kinds = ()

    def fetch_page(self, source, checkpoint, cursor):
        raise NotImplementedError('no fetcher is registered for this source yet')
