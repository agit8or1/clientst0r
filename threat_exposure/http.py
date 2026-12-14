"""The safe outbound client of threat intelligence (119.4): a thin wrapper
over core.safe_http used by every feed fetcher (119.6-119.8), connector
(119.21) and connection test. Nothing else in the module makes outbound
calls.

Rules it enforces (PROGRAM 1.3, owner decisions, spec sections 24 and 25):

* SSRF: public addresses only (core.safe_http checks the URL text and the
  resolved address at connect time, on every redirect), unless an
  administrator has explicitly allowed the host (`IntelHostAllowance`, private
  LAN ranges only; loopback, link-local and cloud metadata stay refused);
* bounded: total and per-read timeouts, at most 3 retries with exponential
  backoff on 5xx, a per-host token bucket from the source's rate limit; a 429
  is never retried hard, its Retry-After goes back to the runner;
* the User-Agent is `Clientst0r/<version>`, never an e-mail address or any
  user or customer detail;
* credentials come from `IntelSource.credential` (encrypted), go in headers
  only (never in a URL), are dropped on a redirect to another host, and are
  never logged: every error string passes through `redact`;
* conditional requests from the source checkpoint (ETag / Last-Modified):
  an unchanged feed answers 304 and costs no download;
* never on the page-render path: views only read stored rows; the
  connection test is a POST that runs one bounded dry run;
* never under tests: `_network_allowed()` is False while the test runner
  runs, so a test that forgets to mock the HTTP layer fails loudly instead of
  reaching the internet.

API
  user_agent() -> str
  policy_for(url) -> OutboundPolicy
  auth_headers(source, api_key_header=None) -> dict
  conditional_headers(checkpoint, url) -> (etag, last_modified)
  remember_validators(checkpoint, url, result) -> dict
  download(url, source=None, **kw) -> core.safe_http.DownloadResult
  get_bytes(url, source=None, max_bytes=..., **kw) -> (bytes | None, DownloadResult)
  get_json(url, source=None, **kw) -> (object | None, DownloadResult)
  redact(text, secrets=()) -> str
"""
from __future__ import annotations

import base64
import json
import logging
import re
from urllib.parse import urlsplit

from django.conf import settings

from core import safe_http

log = logging.getLogger(__name__)

API_MAX_BYTES = 20 * 1024 * 1024
DEFAULT_RATE_PER_MINUTE = 30
DEFAULT_TIMEOUT = 120
TEST_TIMEOUT = 20           # the connection test (dry run) is short
TEST_MAX_BYTES = 256 * 1024
REDACTED = '[redacted]'

_SECRET_PATTERNS = (
    re.compile(r'(?i)(authorization\s*[:=]\s*)(bearer|basic|token)?\s*[^\s,;\'"]+'),
    re.compile(r'(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}'),
    re.compile(r'(?i)((?:api[_-]?key|apikey|access[_-]?token|token|secret|password|passwd|key)'
               r'\s*["\']?\s*[:=]\s*["\']?)[^\s&,;\'"]+'),
)


class NetworkRefused(RuntimeError):
    """Outbound access is refused here (the test runner)."""


def _network_allowed() -> bool:
    return not (getattr(settings, 'RUNNING_TESTS', False) or getattr(settings, 'TESTING', False))


def user_agent() -> str:
    from config.version import get_version
    return f'Clientst0r/{get_version()}'


def allowed_private_hosts() -> set:
    from .models import IntelHostAllowance
    return set(IntelHostAllowance.objects.values_list('host', flat=True))


def policy_for(url: str) -> safe_http.OutboundPolicy:
    """Public web (ports 80 / 443) unless an administrator allowed this host
    on the LAN (any port; RFC1918, CGNAT and ULA only)."""
    host = (urlsplit(url or '').hostname or '').lower().rstrip('.')
    if host and host in allowed_private_hosts():
        return safe_http.OutboundPolicy(allow_lan=True, allow_local=False, allowed_ports=None)
    return safe_http.PUBLIC_WEB


def validate(url: str) -> str:
    """URL text check under the policy the client would use (forms)."""
    return safe_http.validate_url(url, policy_for(url))


def auth_headers(source, api_key_header: str | None = None) -> dict:
    """Credential headers for `source` (never URL parameters)."""
    if source is None:
        return {}
    secret = (getattr(source, 'credential', '') or '').strip()
    mode = getattr(source, 'auth_mode', 'none')
    if not secret or mode == 'none':
        return {}
    if mode == 'bearer':
        return {'Authorization': f'Bearer {secret}'}
    if mode == 'basic':
        return {'Authorization': 'Basic ' + base64.b64encode(secret.encode()).decode()}
    if mode == 'api_key':
        name = api_key_header or (getattr(source, 'checkpoint', None) or {}).get('api_key_header') or 'X-Api-Key'
        return {str(name): secret}
    return {}


def secrets_of(source) -> tuple:
    secret = (getattr(source, 'credential', '') or '').strip() if source is not None else ''
    if not secret:
        return ()
    out = [secret, base64.b64encode(secret.encode()).decode()]
    if ':' in secret:
        out.extend(p for p in secret.split(':', 1) if len(p) >= 4)
    return tuple(out)


def redact(text, secrets=()) -> str:
    """`text` with every known secret and anything that looks like a
    credential assignment replaced by [redacted]; truncated to 500."""
    text = str(text or '')
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    text = _SECRET_PATTERNS[0].sub(lambda m: m.group(1) + REDACTED, text)
    text = _SECRET_PATTERNS[1].sub(lambda m: m.group(1) + ' ' + REDACTED, text)
    text = _SECRET_PATTERNS[2].sub(lambda m: m.group(1) + REDACTED, text)
    return text[:500]


def conditional_headers(checkpoint, url):
    """(etag, last_modified) remembered for `url` in a source checkpoint."""
    entry = ((checkpoint or {}).get('http') or {}).get(url) or {}
    return entry.get('etag', ''), entry.get('last_modified', '')


def remember_validators(checkpoint, url, result) -> dict:
    """A copy of `checkpoint` with the validators of `result` stored for
    `url` (kept for at most 50 URLs)."""
    cp = dict(checkpoint or {})
    http = dict(cp.get('http') or {})
    if result is not None and (result.etag or result.last_modified):
        http[url] = {'etag': result.etag[:200], 'last_modified': result.last_modified[:100]}
        while len(http) > 50:
            http.pop(next(iter(http)))
    cp['http'] = http
    return cp


def download(url, source=None, *, headers=None, api_key_header=None, conditional=True, rate_per_minute=None,
             timeout=DEFAULT_TIMEOUT, allowed_hosts=None, **kw) -> safe_http.DownloadResult:
    """Stream `url` to a private temporary file (caller cleans up: use the
    result as a context manager). Errors are re-raised with redacted
    messages; the exception type is kept (UnsafeURLError, RateLimitedError,
    DownloadError)."""
    if not _network_allowed():
        raise NetworkRefused('Outbound requests are refused while tests run; mock threat_exposure.http.')
    hdrs = {'User-Agent': user_agent(), 'Accept': '*/*'}
    hdrs.update(headers or {})
    hdrs.update(auth_headers(source, api_key_header))
    hdrs['User-Agent'] = user_agent()   # never overridden by a caller
    etag = last_modified = ''
    if conditional and source is not None:
        etag, last_modified = conditional_headers(getattr(source, 'checkpoint', None), url)
    rate = rate_per_minute or (getattr(source, 'rate_limit_per_minute', None) if source is not None else None) \
        or DEFAULT_RATE_PER_MINUTE
    secrets = secrets_of(source)
    host = urlsplit(url).hostname or ''
    try:
        return safe_http.download_to_file(url, policy=policy_for(url), headers=hdrs, etag=etag,
                                          last_modified=last_modified, rate_per_minute=rate, timeout=timeout,
                                          allowed_hosts=allowed_hosts, **kw)
    except safe_http.FetchError as exc:
        exc.args = (redact(exc.args[0] if exc.args else exc, secrets),)
        log.warning('threat intel fetch from %s failed: %s', host, exc.args[0])
        raise
    except safe_http.UnsafeURLError as exc:
        exc.args = (redact(exc.args[0] if exc.args else exc, secrets),)
        log.warning('threat intel fetch from %s refused: %s', host, exc.args[0])
        raise


def get_bytes(url, source=None, *, max_bytes=API_MAX_BYTES, **kw):
    """(body or None when not modified, DownloadResult) for an API call."""
    kw.setdefault('max_decompressed_bytes', max_bytes)
    with download(url, source, max_bytes=max_bytes, **kw) as result:
        if result.not_modified:
            return None, result
        if result.members:
            raise safe_http.DownloadError('Expected a single body, got an archive', health_reason='invalid_response')
        with open(result.path, 'rb') as fh:
            body = fh.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise safe_http.DownloadError(f'Body exceeds {max_bytes} bytes', health_reason='invalid_response')
    return body, result


def get_json(url, source=None, **kw):
    kw.setdefault('allowed_types', frozenset({'application/json', 'text/json', 'application/problem+json',
                                              'text/plain', 'application/octet-stream'}))
    body, result = get_bytes(url, source, **kw)
    if body is None:
        return None, result
    try:
        return json.loads(body.decode('utf-8-sig')), result
    except (UnicodeDecodeError, ValueError) as exc:
        raise safe_http.DownloadError(f'Response is not valid JSON: {type(exc).__name__}',
                                      health_reason='invalid_response') from None
