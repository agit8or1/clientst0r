"""Advisory RSS / Atom feeds (119.7): CERT-EU security advisories, and the
same reader for the CISA advisories feed and vendor PSIRT feeds without
CSAF (FortiGuard PSIRT).

Metadata only (SOURCES.md row 9, 12, 14): one advisory per feed item with
its title, the feed's own summary (tags stripped, unescaped, truncated),
publication date, link and the CVE ids named in the title or summary.
Affected products and versions are never read from free text: they come
from NVD, CSAF or the vendor record of the same CVE, so these records never
confirm a customer match on their own. The XML is parsed with defusedxml
(no DTD, no entities, no external references). Conditional requests
(ETag / Last-Modified) make an unchanged feed cost a 304.
"""
from __future__ import annotations

import hashlib

from .. import http
from ..sources.connector import FeedConnector
from . import advisory_parse as P
from .base import FeedRecord, FetchResult

ATOM = '{http://www.w3.org/2005/Atom}'
MAX_ITEMS = 500
FEED_MAX_BYTES = 8 * 1024 * 1024


def _child_text(el, *names):
    for name in names:
        c = el.find(name)
        if c is not None and (c.text or '').strip():
            return c.text
    return ''


def parse_feed(body, *, vendor=''):
    """RSS 2.0 / Atom bytes -> [advisory FeedRecord] (ParseError for a
    hostile or malformed feed)."""
    root = P.parse_xml(body, max_bytes=FEED_MAX_BYTES)
    items = []
    if root.tag == 'rss' or root.find('channel') is not None:
        for it in root.iter('item'):
            link = P.text(_child_text(it, 'link'), 1000)
            items.append({'id': P.text(_child_text(it, 'guid'), 300) or link, 'title': _child_text(it, 'title'),
                          'summary': _child_text(it, 'description'), 'link': link,
                          'date': _child_text(it, 'pubDate', '{http://purl.org/dc/elements/1.1/}date')})
            if len(items) >= MAX_ITEMS:
                break
    elif root.tag == f'{ATOM}feed':
        for it in root.iter(f'{ATOM}entry'):
            link = ''
            for ln in it.findall(f'{ATOM}link'):
                if ln.get('rel', 'alternate') == 'alternate' and ln.get('href'):
                    link = P.text(ln.get('href'), 1000)
                    break
            items.append({'id': P.text(_child_text(it, f'{ATOM}id'), 300) or link,
                          'title': _child_text(it, f'{ATOM}title'),
                          'summary': _child_text(it, f'{ATOM}summary', f'{ATOM}content'), 'link': link,
                          'date': _child_text(it, f'{ATOM}published', f'{ATOM}updated'),
                          'updated': _child_text(it, f'{ATOM}updated')})
            if len(items) >= MAX_ITEMS:
                break
    else:
        raise P.ParseError('not an RSS or Atom feed')
    records = []
    for it in items:
        title = P.clean_text(it['title'], 300)
        summary = P.clean_text(it['summary'], 2000)
        if not title:
            continue
        link = it['link'] if P.http_urls([it['link']]) else ''
        rid = it['id'] if it['id'] and not it['id'].lower().startswith(('javascript:', 'data:')) else link
        rid = rid or ('item-' + hashlib.sha256(f'{title}|{it["date"]}'.encode()).hexdigest()[:32])
        payload = {'cve_ids': P.cves_in(title, summary), 'title': title, 'description': summary,
                   'vendor': vendor, 'published_at': P.iso(it['date']),
                   'modified_at': P.iso(it.get('updated') or it['date']), 'references': [link] if link else []}
        records.append(FeedRecord('advisory', rid[:200], payload, raw_ref=link))
    return records


class AdvisoryRssConnector(FeedConnector):
    kinds = ('cert', 'vendor', 'custom')
    supplies = ('advisory',)
    default_interval_minutes = 120

    def __init__(self, key, label, vendor=''):
        self.key = key
        self.label = label
        self.vendor = vendor

    def fetch(self, source, checkpoint):
        cp = dict(checkpoint or {})
        result = FetchResult(checkpoint=cp)
        body, res = self.get_bytes(source, source.url, max_bytes=FEED_MAX_BYTES)
        result.http_status = res.status_code
        result.checkpoint = http.remember_validators(cp, source.url, res)
        if body is None:
            result.not_modified = True
            return result
        result.records = parse_feed(body, vendor=self.vendor)
        return result
