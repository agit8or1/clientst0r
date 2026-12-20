"""119.21 RSS / Atom as a generic connector kind (`ConnectorDefinition.kind
== 'rss'`).

The same feed reader as the 119.8 newsfeed (`feeds.rss.parse_feed`:
defusedxml, RSS 2.0 / RSS 1.0 / Atom, item and size caps, the allowlist
sanitizer, http(s) links only, a stable guid), pulled like a REST connector:
one feed URL (`base_url`) on one host (`allowed_host`), every request
through `threat_exposure.http` (SSRF policy, connect-time IP pinning,
bounded timeouts, retries with backoff, token bucket, credentials in headers
only, ETag / Last-Modified), scheduled by `ti_connectors`, delivered through
the 119.20 mapping and the 119.22 adapter SDK like every connector.

Each item becomes one record (a dict) with the fields

    record_id   the item guid (or its link)
    url         the item link (http or https)
    headline    the title (sanitized text)
    summary     the feed excerpt (sanitized text, short)
    published_at / updated_at   ISO dates
    cve_ids     CVE ids named in the headline or summary
    tags        the feed categories plus the deterministic classification

A connector without its own field mapping that delivers to the `news`
target uses `DEFAULT_NEWS_MAPPING` (those fields one to one); the advisory
and threat targets need an explicit mapping (an RSS item says nothing about
products or threat types by itself). The inventory and scanner targets are
refused: a feed is install-wide intelligence, never customer data.

Options (`clean_options`): max_items 1-2000 (default 500),
rate_limit_per_minute 1-600 (default 30).
"""
from __future__ import annotations

from core import safe_http

from .. import http
from ..sources.connector import FeedConnector
from ..feeds.base import FetchResult

DEFAULTS = {'max_items': 500, 'rate_limit_per_minute': 30}
LIMITS = {'max_items': (1, 2000), 'rate_limit_per_minute': (1, 600)}
TARGETS = ('news', 'advisory', 'threat')
DEFAULT_NEWS_MAPPING = {'version': 1, 'fields': {
    'record_id': 'record_id', 'url': 'url', 'headline': 'headline', 'summary': 'summary',
    'published_at': 'published_at', 'cve_ids': 'cve_ids', 'tags': 'tags'}}
RECORD_FIELDS = ('record_id', 'url', 'headline', 'summary', 'published_at', 'updated_at', 'cve_ids', 'tags')


def clean_options(options):
    raw = dict(options or {})
    out = dict(DEFAULTS)
    for key, (lo, hi) in LIMITS.items():
        value = raw.get(key)
        if value in (None, ''):
            continue
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise ValueError(f'{key} must be a number.') from None
        if not lo <= value <= hi:
            raise ValueError(f'{key} must be between {lo} and {hi}.')
        out[key] = value
    return out


def default_mapping(connector):
    """The mapping used when the connector has none of its own (news only)."""
    if connector.kind == 'rss' and connector.target == 'news':
        return DEFAULT_NEWS_MAPPING
    return {}


def to_record(payload):
    return {'record_id': payload.get('guid', ''), 'url': payload.get('url', ''),
            'headline': payload.get('headline', ''), 'summary': payload.get('summary', ''),
            'published_at': payload.get('published_at', ''), 'updated_at': payload.get('updated_at', ''),
            'cve_ids': list(payload.get('cve_ids') or []), 'tags': list(payload.get('tags') or [])}


class RssPullConnector(FeedConnector):
    """One administrator-defined RSS / Atom feed. `source` in the SDK
    methods is the ConnectorDefinition."""
    key = '_generic_rss'
    label = 'Generic RSS / Atom connector'
    supplies = ('news',)
    read_only = True
    max_pages = 1

    def __init__(self, connector):
        from .rest import host_of
        self.connector = connector
        self.options = clean_options(connector.options)
        self.truncated = False
        self.pages = 0
        self._host_of = host_of

    def allowed_hosts(self, source):
        return {(source.allowed_host or '').lower().rstrip('.')} - {''}

    def check_endpoint(self, url):
        allowed = self.allowed_hosts(self.connector)
        if not allowed:
            raise safe_http.UnsafeURLError('The connector has no allowed host.')
        if self._host_of(url) not in allowed:
            raise safe_http.UnsafeURLError("The address is not on the connector's allowed host.")
        http.validate(url)
        return url

    def test_url(self, source):
        return self.check_endpoint(self.connector.base_url)

    def download(self, source, url, **kw):
        from ..feeds.rss import FEED_TYPES
        kw.setdefault('allowed_types', FEED_TYPES)
        return super().download(source, url, **kw)

    def fetch(self, source, checkpoint):
        from ..feeds.rss import FEED_MAX_BYTES, FEED_TYPES, parse_feed
        cp = {k: v for k, v in (checkpoint or {}).items() if k != 'cursor'}
        result = FetchResult(checkpoint=cp)
        url = self.check_endpoint(self.connector.base_url)
        body, res = self.get_bytes(source, url, max_bytes=FEED_MAX_BYTES, allowed_types=FEED_TYPES,
                                   rate_per_minute=self.options['rate_limit_per_minute'],
                                   headers={'Accept': 'application/rss+xml, application/atom+xml, '
                                                      'application/xml;q=0.9, text/xml;q=0.8'})
        self.pages = 1
        result.http_status = res.status_code if res is not None else None
        result.checkpoint = http.remember_validators(cp, url, res)
        if body is None:
            result.not_modified = True
            return result
        try:
            items, skipped, _ttl = parse_feed(body)
        except ValueError as exc:
            raise ValueError(f'The feed cannot be read: {exc}') from None
        if len(items) > self.options['max_items']:
            items = items[:self.options['max_items']]
            self.truncated = True
        result.failed = skipped
        result.records = [to_record(p) for p in items]
        return result
