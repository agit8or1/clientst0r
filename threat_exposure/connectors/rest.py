"""119.21 Administrator-defined read-only REST pull connectors (spec 5, 25).

A REST connector (`ConnectorDefinition.kind == 'rest'`) is one GET endpoint
(`base_url`) on one host (`allowed_host`), an authentication mode with a
write-only encrypted credential, static query parameters, a pagination style
and a JSON path to the records. It is a 119.4 connector
(`sources.connector.FeedConnector`): every request goes through
`threat_exposure.http`, so the SSRF policy (public addresses only, private
hosts only when an administrator listed them as `IntelHostAllowance`;
loopback, link-local and metadata always refused), connect-time IP pinning,
bounded timeouts, retries with backoff, the per-host token bucket, the fixed
`Clientst0r/<version>` User-Agent, credentials in headers only (dropped on a
redirect to another host, never logged) and the test-runner refusal all
apply. Every hop, the pagination links included, must stay on `allowed_host`.

Options (`ConnectorDefinition.options`, validated by `clean_options`):

    params            static query parameters {name: value} (never credentials)
    records_path      JSON path to the record list ('' = the body is the list)
    pagination        none | page | offset | cursor | next_link
    page_param, page_start, size_param, page_size     (page)
    offset_param, limit_param, page_size              (offset)
    cursor_param, cursor_path                         (cursor)
    next_link_path                                    (next_link)
    max_pages         1-100 (default 20)
    max_records       1-50000 (default 10000)
    api_key_header    header name for the "API key header" mode
    rate_limit_per_minute   1-600 (default 30)

JSON paths are a fixed dotted syntax (`$.data.items[*]`, `result.next`,
`items[0].id`): letters, digits, `_`, `-` and `@` per key, `[n]` and `[*]`
indexes, at most 12 steps. No expressions, no code.

API
  json_path(data, path) -> list
  json_first(data, path, default=None)
  clean_options(options, kind='rest') -> dict      ValueError on a bad option
  RestConnector(connector).fetch(connector, checkpoint) -> FetchResult (records = dicts)
  RestConnector(connector).test_connection(connector) -> sources.connector.TestResult
  RestConnector.truncated                          True when max_pages / max_records cut the pull short
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from core import safe_http

from .. import http
from ..sources.connector import FeedConnector, Page

PAGINATION_STYLES = (('none', 'No pagination'), ('page', 'Page number'), ('offset', 'Offset and limit'),
                     ('cursor', 'Cursor from the response'), ('next_link', 'Next-page URL from the response'))
DEFAULTS = {
    'params': {}, 'records_path': '', 'pagination': 'none',
    'page_param': 'page', 'page_start': 1, 'size_param': 'per_page', 'page_size': 100,
    'offset_param': 'offset', 'limit_param': 'limit',
    'cursor_param': 'cursor', 'cursor_path': '', 'next_link_path': '',
    'max_pages': 20, 'max_records': 10000, 'api_key_header': 'X-Api-Key', 'rate_limit_per_minute': 30,
}
LIMITS = {'page_start': (0, 1), 'page_size': (1, 1000), 'max_pages': (1, 100), 'max_records': (1, 50000),
          'rate_limit_per_minute': (1, 600)}
MAX_PARAMS = 20
_KEY = re.compile(r'^[A-Za-z0-9_@-]{1,80}$')
_STEP = re.compile(r'^([A-Za-z0-9_@-]{0,80})((?:\[(?:\d{1,6}|\*)\])*)$')
_INDEX = re.compile(r'\[(\d{1,6}|\*)\]')
_PARAM_NAME = re.compile(r'^[A-Za-z0-9_.\[\]-]{1,60}$')
_HEADER_NAME = re.compile(r'^[A-Za-z0-9-]{1,60}$')
# Credentials go in headers only (never in a URL, where proxies and logs keep them).
_SECRET_PARAM = re.compile(r'(?i)(key|token|secret|passw|auth|signature|session|credential)')
MAX_PATH_STEPS = 12


# --- JSON path ----------------------------------------------------------------------------------------

def _parse_path(path):
    path = (path or '').strip()
    if len(path) > 200:
        raise ValueError('A JSON path is at most 200 characters.')
    if path in ('', '$'):
        return []
    if path.startswith('$.'):
        path = path[2:]
    elif path.startswith('$['):
        path = path[1:]
    steps = []
    for part in path.split('.'):
        m = _STEP.match(part)
        if not m or (not m.group(1) and not m.group(2)):
            raise ValueError(f'Invalid JSON path step "{part[:40]}": use keys, [n] and [*] only.')
        if m.group(1):
            steps.append(('key', m.group(1)))
        for idx in _INDEX.findall(m.group(2)):
            steps.append(('all', None) if idx == '*' else ('index', int(idx)))
    if len(steps) > MAX_PATH_STEPS:
        raise ValueError(f'A JSON path has at most {MAX_PATH_STEPS} steps.')
    return steps


def validate_path(path):
    _parse_path(path)
    return (path or '').strip()


def json_path(data, path):
    """Every value `path` selects in `data` (a list; [] when nothing)."""
    current = [data]
    for kind, arg in _parse_path(path):
        nxt = []
        for value in current:
            if kind == 'key' and isinstance(value, dict) and arg in value:
                nxt.append(value[arg])
            elif kind == 'index' and isinstance(value, list) and arg < len(value):
                nxt.append(value[arg])
            elif kind == 'all':
                if isinstance(value, list):
                    nxt.extend(value)
                elif isinstance(value, dict):
                    nxt.extend(value.values())
        current = nxt
        if not current:
            return []
    return current


def json_first(data, path, default=None):
    found = json_path(data, path)
    return found[0] if found else default


def records_from(body, path):
    """The record list at `path`: a list there is the records; a single
    object is one record; scalars are dropped."""
    found = json_path(body, path)
    if len(found) == 1 and isinstance(found[0], list):
        found = found[0]
    return [r for r in found if isinstance(r, dict)]


# --- options ------------------------------------------------------------------------------------------

def clean_options(options, kind='rest'):
    """The validated options (defaults filled in). ValueError on anything
    unsafe or out of range."""
    raw = dict(options or {})
    out = dict(DEFAULTS)
    if kind == 'webhook':
        from .webhook import clean_webhook_options
        return clean_webhook_options(raw)
    for key in DEFAULTS:
        if key in raw and raw[key] not in (None, ''):
            out[key] = raw[key]
    if out['pagination'] not in dict(PAGINATION_STYLES):
        raise ValueError('Unknown pagination style.')
    for key, (lo, hi) in LIMITS.items():
        try:
            out[key] = int(out[key])
        except (TypeError, ValueError):
            raise ValueError(f'{key} must be a number.') from None
        if not lo <= out[key] <= hi:
            raise ValueError(f'{key} must be between {lo} and {hi}.')
    for key in ('page_param', 'size_param', 'offset_param', 'limit_param', 'cursor_param'):
        out[key] = str(out[key]).strip()
        if not _PARAM_NAME.match(out[key]):
            raise ValueError(f'{key} is not a valid query parameter name.')
    for key in ('records_path', 'cursor_path', 'next_link_path'):
        out[key] = validate_path(str(out[key]))
    if out['pagination'] == 'cursor' and not out['cursor_path']:
        raise ValueError('Cursor pagination needs the JSON path of the next cursor.')
    if out['pagination'] == 'next_link' and not out['next_link_path']:
        raise ValueError('Next-link pagination needs the JSON path of the next-page URL.')
    out['api_key_header'] = str(out['api_key_header']).strip()
    if not _HEADER_NAME.match(out['api_key_header']) or out['api_key_header'].lower() in (
            'host', 'user-agent', 'cookie', 'content-length', 'transfer-encoding'):
        raise ValueError('The API key header name is not allowed.')
    params = out['params']
    if not isinstance(params, dict) or len(params) > MAX_PARAMS:
        raise ValueError(f'Query parameters must be an object with at most {MAX_PARAMS} entries.')
    clean_params = {}
    for name, value in params.items():
        name = str(name).strip()
        if not _PARAM_NAME.match(name):
            raise ValueError(f'"{name[:40]}" is not a valid query parameter name.')
        if _SECRET_PARAM.search(name):
            raise ValueError(f'"{name}" looks like a credential: credentials go in the authentication settings '
                             f'(sent as a header), never in the URL.')
        if isinstance(value, (dict, list)) or len(str(value)) > 200:
            raise ValueError(f'The value of "{name}" must be a short text.')
        clean_params[name] = str(value)
    out['params'] = clean_params
    return out


def host_of(url):
    return (urlsplit(url or '').hostname or '').lower().rstrip('.')


# --- the connector ------------------------------------------------------------------------------------

class RestConnector(FeedConnector):
    """One administrator-defined REST endpoint. `source` in the SDK methods
    is the ConnectorDefinition (it carries auth_mode, credential and
    checkpoint like an IntelSource)."""
    key = '_generic_rest'
    label = 'Generic REST connector'
    supplies = ('inventory',)
    read_only = True

    def __init__(self, connector):
        self.connector = connector
        self.options = clean_options(connector.options, 'rest')
        self.api_key_header = self.options['api_key_header']
        self.max_pages = self.options['max_pages']
        self.truncated = False
        self.pages = 0
        self._count = 0

    # -- request building --
    def allowed_hosts(self, source):
        host = (source.allowed_host or '').lower().rstrip('.')
        return {host} - {''}

    def check_endpoint(self, url):
        """Refuse a URL off the connector's host, or one the SSRF policy
        refuses (private hosts need an IntelHostAllowance)."""
        allowed = self.allowed_hosts(self.connector)
        if not allowed:
            raise safe_http.UnsafeURLError('The connector has no allowed host.')
        if host_of(url) not in allowed:
            raise safe_http.UnsafeURLError('The address is not on the connector\'s allowed host.')
        http.validate(url)
        return url

    def page_url(self, cursor):
        o = self.options
        parts = urlsplit(self.connector.base_url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query.update(o['params'])
        style = o['pagination']
        if style == 'page':
            query[o['page_param']] = str(o['page_start'] if cursor is None else cursor)
            query[o['size_param']] = str(o['page_size'])
        elif style == 'offset':
            query[o['offset_param']] = str(0 if cursor is None else cursor)
            query[o['limit_param']] = str(o['page_size'])
        elif style == 'cursor' and cursor not in (None, ''):
            query[o['cursor_param']] = str(cursor)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ''))

    def test_url(self, source):
        return self.check_endpoint(self.page_url(None))

    # -- pagination --
    def fetch_page(self, source, checkpoint, cursor):
        o = self.options
        style = o['pagination']
        if style == 'next_link' and cursor:
            url = urljoin(self.connector.base_url, str(cursor))
        else:
            url = self.page_url(cursor)
        self.check_endpoint(url)
        body, result = self.get_json(source, url, conditional=False, rate_per_minute=o['rate_limit_per_minute'],
                                     timeout=http.DEFAULT_TIMEOUT)
        self.pages += 1
        records = records_from(body, o['records_path']) if body is not None else []
        room = o['max_records'] - self._count
        if len(records) > room:
            records = records[:max(room, 0)]
            self.truncated = True
        self._count += len(records)
        nxt = None
        if not self.truncated and records:
            if style == 'page':
                current = o['page_start'] if cursor is None else int(cursor)
                nxt = current + 1 if len(records) >= o['page_size'] else None
            elif style == 'offset':
                current = 0 if cursor is None else int(cursor)
                nxt = current + len(records) if len(records) >= o['page_size'] else None
            elif style == 'cursor':
                value = json_first(body, o['cursor_path'])
                nxt = str(value)[:500] if value not in (None, '', False) and value != cursor else None
            elif style == 'next_link':
                link = json_first(body, o['next_link_path'])
                nxt = str(link)[:1000] if isinstance(link, str) and link.strip() else None
        if nxt is not None and self.pages >= self.max_pages:
            self.truncated = True
        return Page(records=records, next_cursor=nxt, http_status=result.status_code if result else None)

    def normalize(self, raw):
        return raw if isinstance(raw, dict) else None

    def fetch(self, source, checkpoint):
        """A full pull from the first page (a REST sync is a snapshot: the
        cursor is never carried over to the next run)."""
        cp = {k: v for k, v in (checkpoint or {}).items() if k != 'cursor'}
        result = super().fetch(source, cp)
        result.checkpoint.pop('cursor', None)
        return result
