"""Security newsfeeds (119.8; spec sections 8, 11, 13 and 25): RSS 2.0,
RSS 1.0 (RDF) and Atom news ingestion into `NewsItem`, metadata only.

Fetch (NewsRssConnector, through the 119.4 safe client and connector SDK):
* one GET of the feed URL with ETag / Last-Modified (an unchanged feed is a
  304), at most FEED_MAX_BYTES, content types of RSS / Atom / XML only;
* the feed's `<ttl>` is honoured: a feed that asks for 60 minutes is not
  requested again sooner, whatever the poll interval;
* parsed with defusedxml (no DTD, no entity expansion, no external
  reference), at most MAX_ITEMS items per run.

Per item only metadata is kept (SOURCES.md "News is metadata only"): the
headline, the feed's own excerpt (`description` / Atom `summary`, never the
full `content:encoded` / Atom `content` body) as plain text of at most 500
characters (intel.sanitize.to_text: scripts, styles, images and tracking
pixels removed), the publication and update times, the link (http(s) only,
tracking parameters removed), the feed's categories, CVE ids found in the
headline and excerpt, and the threat categories of
intel.threats_noncve.classify as tags.

Store (`store_news`, the `news` record sink):
* deduplication: unique (source, guid); an item repeated in a feed or
  replayed is unchanged; a changed headline / excerpt / update time updates
  the row;
* clustering: stories about the same thing share `cluster_key` so they never
  count twice (spec 13: duplicate stories never increase risk; news feeds no
  score at all). The key is the first CVE the story names, else the
  canonical link (the same article syndicated by two feeds), else the key of
  a recent story (CLUSTER_WINDOW_HOURS) from another source whose headline
  shares at least CLUSTER_SIMILARITY of its significant words, else the
  story's own link;
* CVE linking: a story naming a CVE whose `Threat` exists is linked to it
  (the first named CVE with a threat). News never creates CVE threats; a
  story stored before its CVE threat is linked later by `link_pending_news`
  (registered with intel.on_material_change);
* non-CVE threats: a cluster without a CVE reported by at least two sources
  and classified into a non-CVE category becomes one TI threat
  (intel.threats_noncve.threat_for_news_cluster).

Built-in news sources are defined disabled in sources/builtin.py (SANS ISC is
not built in: owner decision). A custom feed is an IntelSource with kind
"news" whose `checkpoint['fetcher']` is "news_rss".

    parse_feed(body) -> (items: [dict], skipped: int)
    store_news(source, records, run=None) -> (new, updated, failed)
    link_pending_news(threat_ids, source=None) -> int
    run_news(write, **options)                 jobs.TI_RUNNERS['ti_feeds_news']
    register()                                 ThreatExposureConfig.ready()
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone as dt_timezone
from email.utils import parsedate_to_datetime

from django.utils import timezone

from .. import http
from ..intel import sanitize
from ..sources.connector import FeedConnector
from .base import FeedRecord, FetchResult

ATOM = '{http://www.w3.org/2005/Atom}'
RSS1 = '{http://purl.org/rss/1.0/}'
DC = '{http://purl.org/dc/elements/1.1/}'
RDF = '{http://www.w3.org/1999/02/22-rdf-syntax-ns#}'
FEED_MAX_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 200
SUMMARY_LIMIT = 500
HEADLINE_LIMIT = 500
MAX_TAGS = 12
MAX_TTL_MINUTES = 24 * 60
CLUSTER_WINDOW_HOURS = 72
CLUSTER_SIMILARITY = 0.6
CLUSTER_CANDIDATES = 500
FEED_TYPES = frozenset({'application/rss+xml', 'application/atom+xml', 'application/rdf+xml', 'application/xml',
                        'text/xml', 'text/plain', 'application/octet-stream'})
_STOP = frozenset((
    'a an and are as at be by for from has have how in into is it its new of on or over says the their this to '
    'up via was what when who why will with after amid more than about against out now just over under report '
    'reports attack attacks hackers hacker security flaw flaws vulnerability vulnerabilities').split())


class ParseError(ValueError):
    """The feed cannot be read (malformed, hostile or not RSS / Atom)."""


# --- parsing ---------------------------------------------------------------------------------------------------

def _xml(body):
    from defusedxml import DefusedXmlException
    from defusedxml.ElementTree import ParseError as XmlParseError
    from defusedxml.ElementTree import fromstring
    if not body:
        raise ParseError('empty feed')
    if len(body) > FEED_MAX_BYTES:
        raise ParseError('feed too large')
    try:
        return fromstring(body, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (DefusedXmlException, XmlParseError, ValueError, RecursionError) as exc:
        raise ParseError(f'refused XML: {type(exc).__name__}') from None


def _t(el, *names):
    for name in names:
        c = el.find(name)
        if c is not None:
            value = ''.join(c.itertext()) if len(c) else (c.text or '')
            if value.strip():
                return value[:sanitize.MAX_INPUT]
    return ''


def parse_dt(value):
    """An aware datetime of an RFC 822 / ISO 8601 value, or None."""
    s = ' '.join(str(value or '').split())[:64]
    if not s:
        return None
    dt = None
    try:
        dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
    except ValueError:
        try:
            dt = parsedate_to_datetime(s)
        except (TypeError, ValueError, IndexError):
            return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    if dt.year < 1990 or dt > timezone.now() + timedelta(days=2):
        return None   # clearly wrong dates are left empty rather than sorting a story to the top
    return dt


def _ttl(root):
    raw = root.findtext('channel/ttl') or ''
    try:
        return max(0, min(int(raw.strip()), MAX_TTL_MINUTES))
    except ValueError:
        return 0


def _raw_items(root):
    """[{guid, title, summary, link, published, updated, categories}] of any of the three formats."""
    tag = root.tag
    items = []
    if tag == 'rss' or root.find('channel') is not None and not tag.startswith('{'):
        for it in root.iter('item'):
            items.append({'guid': _t(it, 'guid'), 'title': _t(it, 'title'), 'summary': _t(it, 'description'),
                          'link': _t(it, 'link'), 'published': _t(it, 'pubDate', f'{DC}date'),
                          'updated': _t(it, f'{ATOM}updated'),
                          'categories': [c.text or '' for c in it.findall('category')][:MAX_TAGS]})
            if len(items) >= MAX_ITEMS:
                break
    elif tag == f'{RDF}RDF':
        for it in root.iter(f'{RSS1}item'):
            items.append({'guid': it.get(f'{RDF}about') or '', 'title': _t(it, f'{RSS1}title'),
                          'summary': _t(it, f'{RSS1}description'), 'link': _t(it, f'{RSS1}link'),
                          'published': _t(it, f'{DC}date'), 'updated': '',
                          'categories': [c.text or '' for c in it.findall(f'{DC}subject')][:MAX_TAGS]})
            if len(items) >= MAX_ITEMS:
                break
    elif tag == f'{ATOM}feed':
        for it in root.iter(f'{ATOM}entry'):
            link = ''
            for ln in it.findall(f'{ATOM}link'):
                if ln.get('rel', 'alternate') == 'alternate' and ln.get('href'):
                    link = ln.get('href')
                    break
            items.append({'guid': _t(it, f'{ATOM}id'), 'title': _t(it, f'{ATOM}title'),
                          'summary': _t(it, f'{ATOM}summary'), 'link': link,
                          'published': _t(it, f'{ATOM}published', f'{ATOM}updated'),
                          'updated': _t(it, f'{ATOM}updated'),
                          'categories': [c.get('label') or c.get('term') or ''
                                         for c in it.findall(f'{ATOM}category')][:MAX_TAGS]})
            if len(items) >= MAX_ITEMS:
                break
    else:
        raise ParseError('not an RSS or Atom feed')
    return items


def _guid(raw_guid, link, title, published):
    g = ' '.join(str(raw_guid or '').split())
    if g.lower().startswith(('javascript:', 'data:', 'vbscript:')):
        g = ''
    g = g or link or f'{title}|{published}'
    if len(g) > 300:
        g = 'sha256:' + hashlib.sha256(g.encode('utf-8', 'replace')).hexdigest()
    return g


def normalize_item(raw):
    """One raw item -> news payload dict, or None (no headline or no http(s) link)."""
    from ..intel.threats_noncve import classify
    headline = sanitize.to_text(raw.get('title'), HEADLINE_LIMIT)
    link = sanitize.safe_url(' '.join(str(raw.get('link') or '').split()))
    if not link and sanitize.safe_url(str(raw.get('guid') or '').strip()):
        link = sanitize.safe_url(str(raw.get('guid')).strip())   # RSS guid isPermaLink
    if not headline or not link:
        return None
    summary = sanitize.to_text(raw.get('summary'), SUMMARY_LIMIT)
    published = parse_dt(raw.get('published'))
    updated = parse_dt(raw.get('updated')) or published
    categories = []
    for c in raw.get('categories') or ():
        c = sanitize.to_text(c, 60).lower()
        if c and c not in categories:
            categories.append(c)
    cls = classify(headline, summary, ' '.join(categories))
    tags = []
    for t in cls.tags + categories:
        if t not in tags:
            tags.append(t)
    return {'guid': _guid(raw.get('guid'), link, headline, raw.get('published')), 'url': link,
            'headline': headline, 'summary': summary,
            'published_at': published.isoformat() if published else '',
            'updated_at': updated.isoformat() if updated else '',
            'cve_ids': sanitize.extract_cves(headline, summary), 'tags': tags[:MAX_TAGS],
            'threat_kind': cls.kind, 'industries': cls.industries, 'regions': cls.regions}


def parse_feed(body):
    """RSS / Atom bytes -> (news payloads, items skipped). ParseError for a
    hostile or malformed feed."""
    root = _xml(body)
    out, skipped, seen = [], 0, set()
    for raw in _raw_items(root):
        p = normalize_item(raw)
        if p is None:
            skipped += 1
            continue
        if p['guid'] in seen:
            continue
        seen.add(p['guid'])
        out.append(p)
    return out, skipped, _ttl(root)


# --- fetching ---------------------------------------------------------------------------------------------------

class NewsRssConnector(FeedConnector):
    kinds = ('news', 'custom')
    supplies = ('news',)
    default_interval_minutes = 30

    def __init__(self, key, label=''):
        self.key = key
        self.label = label or key

    def download(self, source, url, **kw):
        kw.setdefault('allowed_types', FEED_TYPES)
        kw.setdefault('headers', {'Accept': 'application/rss+xml, application/atom+xml, application/xml;q=0.9, '
                                            'text/xml;q=0.8'})
        return super().download(source, url, **kw)

    def fetch(self, source, checkpoint):
        cp = dict(checkpoint or {})
        result = FetchResult(checkpoint=cp)
        now = timezone.now()
        ttl = int(cp.get('ttl') or 0)
        last = parse_dt(cp.get('fetched_at'))
        if ttl and last and now < last + timedelta(minutes=ttl):
            result.not_modified = True    # the feed asked not to be polled this often
            return result
        body, res = self.get_bytes(source, source.url, max_bytes=FEED_MAX_BYTES, allowed_types=FEED_TYPES,
                                   headers={'Accept': 'application/rss+xml, application/atom+xml, '
                                                      'application/xml;q=0.9, text/xml;q=0.8'})
        result.http_status = res.status_code
        result.checkpoint = http.remember_validators(cp, source.url, res)
        result.checkpoint['fetched_at'] = now.isoformat()
        if body is None:
            result.not_modified = True
            return result
        items, skipped, feed_ttl = parse_feed(body)
        result.checkpoint['ttl'] = feed_ttl
        result.failed = skipped
        result.records = [FeedRecord('news', p['guid'], p, raw_ref=p['url']) for p in items]
        return result


# --- storing ----------------------------------------------------------------------------------------------------

def _words(headline):
    return {w for w in re.findall(r'[a-z0-9][a-z0-9.\-]{1,}', headline.lower()) if w not in _STOP and len(w) > 2}


def _similar(a, b):
    if len(a) < 3 or len(b) < 3:
        return False
    return len(a & b) / len(a | b) >= CLUSTER_SIMILARITY


def _key(prefix, value):
    return f'{prefix}:{hashlib.sha256(value.encode()).hexdigest()[:40]}'


def _payload(rec):
    """Re-validate a record (sinks never trust their caller): -> dict or None."""
    p = dict(rec.payload or {})
    url = sanitize.safe_url(p.get('url') or '')
    headline = sanitize.to_text(p.get('headline'), HEADLINE_LIMIT)
    guid = ' '.join(str(rec.source_record_id or '').split())[:300]
    if not (url and headline and guid):
        return None
    cves = [c for c in sanitize.extract_cves(' '.join(str(c) for c in (p.get('cve_ids') or ())))][:50]
    return {'guid': guid, 'url': url, 'headline': headline,
            'summary': sanitize.to_text(p.get('summary'), SUMMARY_LIMIT),
            'published_at': parse_dt(p.get('published_at')), 'source_updated_at': parse_dt(p.get('updated_at')),
            'cve_ids': cves, 'tags': [sanitize.to_text(t, 60) for t in (p.get('tags') or ())][:MAX_TAGS],
            'threat_kind': str(p.get('threat_kind') or ''), 'industries': list(p.get('industries') or ())[:20],
            'regions': list(p.get('regions') or ())[:20]}


def store_news(source, records, run=None, now=None):
    """The `news` sink: upsert NewsItem rows, cluster and link them.
    Returns (new, updated, failed). Bounded queries per call: existing rows of
    the batch, CVE threats named by the batch, recent cluster candidates."""
    from ..models import NewsItem, Threat
    now = now or timezone.now()
    rows, failed = {}, 0
    for rec in records:
        p = _payload(rec)
        if p is None:
            failed += 1
            continue
        rows[p['guid']] = p   # the last delivery of a guid wins
    if not rows:
        return 0, 0, failed
    existing = {n.guid: n for n in NewsItem.objects.filter(source=source, guid__in=list(rows))}
    all_cves = {c for p in rows.values() for c in p['cve_ids']}
    cve_threats = {k: pk for k, pk in Threat.objects.filter(canonical_key__in=all_cves)
                   .values_list('canonical_key', 'pk')}
    since = now - timedelta(hours=CLUSTER_WINDOW_HOURS)
    candidates = list(NewsItem.objects.filter(fetched_at__gte=since).exclude(cluster_key='')
                      .order_by('-fetched_at').values_list('pk', 'source_id', 'url', 'headline', 'cluster_key',
                                                           'threat_id')[:CLUSTER_CANDIDATES])
    by_url = {sanitize.canonical_url(u): (ck, tid) for _pk, _s, u, _h, ck, tid in candidates}
    cand_words = [(s, _words(h), ck, tid) for _pk, s, _u, h, ck, tid in candidates]
    cluster_threat = {ck: tid for _pk, _s, _u, _h, ck, tid in candidates if tid}

    new_objs, upd_objs, touched_clusters = [], [], {}
    for guid, p in rows.items():
        item = existing.get(guid)
        canon = sanitize.canonical_url(p['url'])
        threat_id = next((cve_threats[c] for c in p['cve_ids'] if c in cve_threats), None)
        if item is not None and item.cluster_key:
            ck = item.cluster_key
        elif p['cve_ids']:
            ck = f'cve:{p["cve_ids"][0]}'
        elif canon in by_url:
            ck = by_url[canon][0]
        else:
            words = _words(p['headline'])
            ck = next((c for s, w, c, _t in cand_words if s != source.pk and _similar(words, w)), '') \
                or _key('story', canon)
        threat_id = threat_id or cluster_threat.get(ck)
        by_url.setdefault(canon, (ck, threat_id))
        cand_words.append((source.pk, _words(p['headline']), ck, threat_id))
        if threat_id:
            cluster_threat.setdefault(ck, threat_id)
        values = {'url': p['url'][:1000], 'headline': p['headline'], 'summary': p['summary'],
                  'published_at': p['published_at'], 'source_updated_at': p['source_updated_at'],
                  'cve_ids': p['cve_ids'], 'tags': p['tags'], 'cluster_key': ck[:64]}
        if not p['cve_ids'] and p['threat_kind']:
            touched_clusters.setdefault(ck[:64], p)
        if item is None:
            new_objs.append(NewsItem(source=source, guid=guid, threat_id=threat_id, **values))
            continue
        changed = [f for f, v in values.items() if getattr(item, f) != v]
        if threat_id and item.threat_id is None:
            item.threat_id = threat_id
            changed.append('threat')
        if changed:
            for f, v in values.items():
                setattr(item, f, v)
            upd_objs.append(item)
    if new_objs:
        NewsItem.objects.bulk_create(new_objs, batch_size=500, ignore_conflicts=True)
    if upd_objs:
        NewsItem.objects.bulk_update(upd_objs, ['url', 'headline', 'summary', 'published_at', 'source_updated_at',
                                                'cve_ids', 'tags', 'cluster_key', 'threat'], batch_size=500)
    _promote_clusters(touched_clusters, now)
    return len(new_objs), len(upd_objs), failed


def _promote_clusters(clusters, now):
    """Corroborated non-CVE clusters -> one TI threat each."""
    from django.db.models import Count

    from ..intel.threats_noncve import MIN_CORROBORATING_SOURCES, Classification, threat_for_news_cluster
    from ..models import NewsItem
    if not clusters:
        return 0
    stats = {r['cluster_key']: r for r in NewsItem.objects.filter(cluster_key__in=list(clusters))
             .values('cluster_key').annotate(sources=Count('source', distinct=True))}
    made = 0
    for ck, p in clusters.items():
        st = stats.get(ck)
        if not st or st['sources'] < MIN_CORROBORATING_SOURCES:
            continue
        linked = NewsItem.objects.filter(cluster_key=ck, threat__isnull=False).values_list('threat_id', flat=True)
        tid = next(iter(linked), None)
        if tid is None:
            cls = Classification(kind=p['threat_kind'], tags=p['tags'], industries=p['industries'],
                                 regions=p['regions'])
            tid = threat_for_news_cluster(ck, p['headline'], p['summary'], cls, now).pk
            made += 1
        NewsItem.objects.filter(cluster_key=ck, threat__isnull=True).update(threat_id=tid)
    return made


def link_pending_news(threat_ids, source=None, days=30):
    """Link stories stored before their CVE threat existed (an
    intel.on_material_change hook). Bounded: unlinked stories of the last
    `days` days."""
    from ..models import NewsItem, Threat
    keys = dict(Threat.objects.filter(pk__in=list(threat_ids or ()), canonical_key__startswith='CVE-')
                .values_list('canonical_key', 'pk'))
    if not keys:
        return 0
    since = timezone.now() - timedelta(days=days)
    linked = 0
    for pk, cves in (NewsItem.objects.filter(threat__isnull=True, fetched_at__gte=since)
                     .values_list('pk', 'cve_ids')[:5000]):
        tid = next((keys[c] for c in (cves or ()) if c in keys), None)
        if tid:
            linked += NewsItem.objects.filter(pk=pk, threat__isnull=True).update(threat_id=tid)
    return linked


# --- registration and the task runner ---------------------------------------------------------------------------

def connectors():
    from ..sources.builtin import BUILTIN_SOURCES
    from .taxii import TaxiiConnector
    out = [NewsRssConnector(s['key'], s['label']) for s in BUILTIN_SOURCES if s['owner'] == '119.8']
    custom = NewsRssConnector('news_rss', 'News RSS / Atom feed')
    custom.custom_ok = True   # 119.8: offered by the "Add a source" form (119.6)
    out.append(custom)
    out.append(TaxiiConnector())
    return out


def register():
    from ..intel.store import on_material_change
    from ..sources import registry
    from .taxii import ensure_advisory_sink
    for c in connectors():
        registry.register_fetcher(c)
    registry.register_sink('news', store_news)
    from ..intel.threats_noncve import threat_facts_sink
    registry.register_sink('threat_facts', threat_facts_sink)
    ensure_advisory_sink()
    on_material_change(link_pending_news)


def run_news(write, **options):
    """`ti_feeds_news`: every due news and TAXII source."""
    from ..sources import runner
    from .taxii import ensure_advisory_sink
    ensure_advisory_sink()
    out = runner.run_due(kinds=runner.NEWS_KINDS, write=write)
    return f'{out["ran"]} news / TAXII source(s) fetched, {out["failed"]} failed.'
