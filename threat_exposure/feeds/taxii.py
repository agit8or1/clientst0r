"""A generic, read-only TAXII 2.1 client for STIX 2.1 content (119.8; spec
5.12 "STIX/TAXII where supported", sections 8, 11 and 25).

Configured by an administrator as an IntelSource with kind "taxii" (or any
kind with `checkpoint['fetcher'] = 'taxii'`), disabled until enabled:

* `url` is a TAXII 2.1 collection URL (`.../collections/<id>/`; the client
  reads its `objects/` endpoint) or a static STIX bundle (`...json`);
* credentials (`auth_mode` basic / bearer / api_key) come from the encrypted
  `credential` and go in headers only (119.4 client);
* incremental: `added_after` plus the server's `next` cursor; at most
  MAX_PAGES pages of at most PAGE_LIMIT objects per run, the cursor is kept
  when the run stops early. After a complete pass `added_after` becomes the
  run's start minus an overlap hour (replays are idempotent), since the
  safe client does not expose the `X-TAXII-Date-Added-Last` header.

Defensive parsing: each page is at most PAGE_MAX_BYTES, JSON nesting errors
and wrong shapes fail visibly, every string is truncated and sanitised
(intel.sanitize), at most PAGE_LIMIT objects and MAX_RELATIONSHIPS
relationships per page are read, unknown object types are ignored, and
content marked TLP:AMBER, AMBER+STRICT or RED is skipped (an install shares
public intelligence with every technician).

Mapping (only metadata; no indicator pattern is executed or matched):

    vulnerability with a CVE external reference
                    advisory for that CVE (title, description, references)
    campaign, intrusion-set, threat-actor, malware (family), report,
    named indicator without a CVE
                    advisory without a CVE -> a TI-<uuid> non-CVE threat
                    (intel.store.ingest), its kind from the STIX type and
                    intel.threats_noncve.classify; industries and regions from
                    `targets` relationships to identity (sectors) and
                    location objects
    report / indicator naming CVEs
                    advisory for those CVEs (metadata)
    indicator `indicates` a threat object on the same page
                    counted on that threat (pattern types noted), not stored
                    as a threat of its own
    revoked objects advisory status "withdrawn"

Relationships across pages and runs (StixContext, kept bounded in the
checkpoint under `stix_ctx`): identity, location, marking-definition and
indicator objects are remembered (REFS_MAX), so a `targets` or `indicates`
relationship, or an object marking, can name an object of an earlier page;
a relationship whose threat object has not been seen yet waits in
`pending` (PENDING_MAX) until the object arrives; and a `targets`
relationship to a threat already stored by an earlier run (`seen`,
SEEN_MAX) becomes a `threat_facts` record that adds its industries and
regions to that threat (union only; nothing is removed). Within one run
every page's records stay in memory until the store, so a late
relationship is applied to the record itself. The oldest entries are dropped
first when a bound is reached; an `indicates` relationship to a threat of an
earlier run is not counted (its description is not rewritten).

    TaxiiConnector                 fetcher key "taxii"
    parse_objects(objects) -> (records, skipped)
    ensure_advisory_sink()         advisory records reach intel.store.ingest,
                                   then intel.threats_noncve.apply_records
"""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlencode, urlsplit, urlunsplit

from django.utils import timezone

from ..intel import sanitize
from ..sources.connector import FeedConnector, Page
from .base import FeedRecord

PAGE_LIMIT = 1000
PAGE_MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 20
MAX_RELATIONSHIPS = 5000
REFS_MAX = 2000
PENDING_MAX = 2000
SEEN_MAX = 5000
OVERLAP = timedelta(hours=1)
TAXII_ACCEPT = 'application/taxii+json;version=2.1'
TAXII_TYPES = frozenset({'application/taxii+json', 'application/stix+json', 'application/vnd.oasis.stix+json',
                         'application/json', 'text/plain', 'application/octet-stream'})
THREAT_TYPES = ('campaign', 'intrusion-set', 'threat-actor', 'malware', 'report', 'indicator')
DEFAULT_KIND = {'campaign': 'campaign', 'intrusion-set': 'campaign', 'threat-actor': 'campaign',
                'malware': 'campaign', 'report': 'campaign', 'indicator': 'campaign'}
# STIX 2.1 TLP 1.0 marking definitions (OASIS predefined ids) and TLP 2.0 names.
TLP_RESTRICTED_IDS = {
    'marking-definition--f88d31f6-486f-44da-b317-01333bde0b82',   # TLP:AMBER
    'marking-definition--5e57c739-391a-4eb3-b6be-7d15ca92d5ed',   # TLP:RED
    'marking-definition--55d920b0-5e8b-4f79-9ee9-91f868d9b421',   # TLP 2.0 AMBER
    'marking-definition--939a9414-2ddd-4d32-a0cd-375ea402b003',   # TLP 2.0 AMBER+STRICT
    'marking-definition--e828b379-4e03-4974-9ac4-e53a884c97c1',   # TLP 2.0 RED
}


class ParseError(ValueError):
    """The TAXII envelope or STIX bundle cannot be read."""


def _s(v, limit=300):
    return sanitize.to_text(v, limit) if isinstance(v, str) else ''


def _list(v, limit=1000):
    return v[:limit] if isinstance(v, list) else []


def _dict(v):
    return v if isinstance(v, dict) else {}


def _restricted(obj, markings):
    for ref in _list(obj.get('object_marking_refs'), 50):
        if not isinstance(ref, str):
            continue
        if ref in TLP_RESTRICTED_IDS:
            return True
        name = markings.get(ref, '')
        if name.upper().startswith(('TLP:AMBER', 'TLP:RED')):
            return True
    return False


def _cves(obj):
    out = []
    for ref in _list(obj.get('external_references'), 200):
        ref = _dict(ref)
        ext = _s(ref.get('external_id'), 40).upper()
        if str(ref.get('source_name') or '').lower() == 'cve' and sanitize.CVE_RE.fullmatch(ext):
            out.append(ext)
    if obj.get('type') == 'vulnerability' and sanitize.CVE_RE.fullmatch(_s(obj.get('name'), 40).upper()):
        out.append(_s(obj.get('name'), 40).upper())
    if obj.get('type') in ('report', 'indicator'):
        out += sanitize.extract_cves(_s(obj.get('name'), 500), _s(obj.get('description'), 4000))
    seen = []
    for c in out:
        if c not in seen:
            seen.append(c)
    return seen[:50]


def _refs(obj):
    urls = [sanitize.safe_url(_dict(r).get('url') or '') for r in _list(obj.get('external_references'), 200)]
    return [u for u in dict.fromkeys(urls) if u][:50]


def _is_relation(r):
    return isinstance(r, list) and len(r) == 3 and all(isinstance(x, str) for x in r)


class StixContext:
    """Bounded memory of STIX objects and relationships across the pages
    of one collection (see the module docstring). `facts` collects
    {threat id: {'industries': [...], 'regions': [...]}} for threats stored
    by an earlier run; `records` the records of this run by STIX id."""

    def __init__(self, data=None):
        data = _dict(data)
        self.refs = {k: v for k, v in _dict(data.get('refs')).items() if isinstance(k, str) and isinstance(v, dict)}
        self.pending = [r for r in _list(data.get('pending'), PENDING_MAX) if _is_relation(r)]
        self.seen = [i for i in _list(data.get('seen'), SEEN_MAX) if isinstance(i, str)]
        self._seen_set = set(self.seen)
        self.records = {}
        self.facts = {}

    def as_checkpoint(self):
        refs = dict(list(self.refs.items())[-REFS_MAX:])
        return {'refs': refs, 'pending': self.pending[-PENDING_MAX:], 'seen': self.seen[-SEEN_MAX:]}

    def remember(self, obj):
        ref = ref_of(obj)
        if ref is not None:
            oid = obj['id'][:200]
            self.refs.pop(oid, None)
            self.refs[oid] = ref

    def mark_seen(self, oid):
        if oid not in self._seen_set:
            self.seen.append(oid)
            self._seen_set.add(oid)
        if len(self.seen) > SEEN_MAX:
            for old in self.seen[:-SEEN_MAX]:
                self._seen_set.discard(old)
            self.seen = self.seen[-SEEN_MAX:]

    def markings(self):
        return {k: v.get('name', '') for k, v in self.refs.items() if v.get('t') == 'marking'}


def ref_of(obj):
    """The compact facts kept of an identity, location, marking-definition
    or indicator object; None for other types."""
    otype = obj.get('type')
    if otype == 'identity':
        return {'t': 'identity', 'sectors': [_s(v, 60) for v in _list(obj.get('sectors'), 20) if _s(v, 60)]}
    if otype == 'location':
        return {'t': 'location', 'region': _s(obj.get('region'), 60), 'country': _s(obj.get('country'), 60)}
    if otype == 'marking-definition':
        return {'t': 'marking',
                'name': _s(obj.get('name'), 60) or ('TLP:' + _s(_dict(obj.get('definition')).get('tlp'), 20).upper())}
    if otype == 'indicator':
        return {'t': 'indicator', 'pattern_type': _s(obj.get('pattern_type'), 30)}
    return None


def _target_facts(ref):
    if ref.get('t') == 'identity':
        return [v for v in ref.get('sectors') or () if v], []
    if ref.get('t') == 'location':
        return [], [v for v in (ref.get('region'), ref.get('country')) if v]
    return [], []


def _add_facts(payload, industries, regions):
    payload['industries'] = list(dict.fromkeys(list(payload.get('industries') or []) + industries))[:20]
    payload['regions'] = list(dict.fromkeys(list(payload.get('regions') or []) + regions))[:20]


def _indicator_note(payload, description, kids):
    types = sorted({k for k in kids if k})
    payload['description'] = (description + f' ({len(kids)} indicator(s) in the feed'
                              + (f': {", ".join(types)}' if types else '') + ').').strip()[:4000]


def _late_target_facts(ctx, src, ref):
    """Apply a late `targets` relationship; True when it is kept pending."""
    industries, regions = _target_facts(ref)
    rec = ctx.records.get(src)
    if rec is not None:
        if rec.payload.get('threat_kind'):
            _add_facts(rec.payload, industries, regions)
        return False
    if src not in ctx._seen_set:
        return True
    if industries or regions:
        f = ctx.facts.setdefault(src, {'industries': [], 'regions': []})
        f['industries'] = list(dict.fromkeys(f['industries'] + industries))[:20]
        f['regions'] = list(dict.fromkeys(f['regions'] + regions))[:20]
    return False


def _late_indicates(ctx, src, dst):
    """Apply a late `indicates` relationship; True when it is kept pending."""
    rec = ctx.records.get(dst)
    ref = ctx.refs.get(src)
    if rec is None and dst in ctx._seen_set:
        return False        # a threat of an earlier run: not counted (see the module docstring)
    if rec is None or ref is None:
        return True
    if rec.payload.get('threat_kind') and ref.get('t') == 'indicator':
        kids = rec.payload.setdefault('_indicators', [])
        kids.append(ref.get('pattern_type') or '')
        _indicator_note(rec.payload, rec.payload.get('_description', rec.payload.get('description', '')),
                        kids)
    return False


def _resolve_late(ctx, rels):
    """Relationships whose threat object is not on the current page: applied
    to a record of this run, turned into facts for a threat of an earlier
    run, or kept pending (bounded)."""
    keep = []
    for src, rtype, dst in rels:
        if rtype == 'targets':
            ref = ctx.refs.get(dst)
            if ref is None or _late_target_facts(ctx, src, ref):
                keep.append([src, rtype, dst])
        elif rtype == 'indicates' and _late_indicates(ctx, src, dst):
            keep.append([src, rtype, dst])
    ctx.pending = keep[-PENDING_MAX:]


def parse_objects(objects, ctx=None):
    """STIX objects (one page or bundle) -> ([advisory FeedRecord], skipped).
    `ctx` (StixContext) carries objects and relationships between pages."""
    from ..intel.threats_noncve import classify
    ctx = ctx if ctx is not None else StixContext()
    objects = [o for o in _list(objects, PAGE_LIMIT) if isinstance(o, dict) and isinstance(o.get('id'), str)]
    by_id = {o['id'][:200]: o for o in objects}
    for o in objects:
        ctx.remember(o)
    markings = ctx.markings()
    targets, indicated, late = {}, {}, list(ctx.pending)
    rels = [o for o in objects if o.get('type') == 'relationship'][:MAX_RELATIONSHIPS]
    for r in rels:
        src, dst, rtype = r.get('source_ref'), r.get('target_ref'), r.get('relationship_type')
        if not isinstance(src, str) or not isinstance(dst, str) or rtype not in ('targets', 'indicates'):
            continue
        if _restricted(r, markings):
            continue
        src, dst = src[:200], dst[:200]
        if rtype == 'targets' and src in by_id and dst in by_id:
            targets.setdefault(src, []).append(by_id[dst])
        elif rtype == 'indicates' and src in by_id and dst in by_id and by_id[src].get('type') == 'indicator':
            indicated.setdefault(dst, []).append(by_id[src])
        else:
            late.append([src, rtype, dst])
    indicator_parents = {i['id'] for kids in indicated.values() for i in kids}
    indicator_parents |= {s for s, t, _d in late if t == 'indicates' and ctx.refs.get(s, {}).get('t') == 'indicator'}

    records, skipped = [], 0
    for o in objects:
        otype = o.get('type')
        if otype not in THREAT_TYPES + ('vulnerability',):
            continue
        if _restricted(o, markings):
            skipped += 1
            continue
        if otype == 'malware' and o.get('is_family') is False:
            skipped += 1   # a single sample is not a threat record
            continue
        cves = _cves(o)
        name = _s(o.get('name'), 300)
        if otype == 'indicator' and not cves and (o['id'] in indicator_parents or not name):
            skipped += 1   # counted on the threat it indicates, or anonymous
            continue
        if otype == 'vulnerability' and not cves:
            skipped += 1   # non-CVE vulnerability objects carry no product facts we could use
            continue
        description = _s(o.get('description'), 4000)
        labels = [_s(v, 60) for v in _list(o.get('labels'), 30) + _list(o.get('malware_types'), 30)
                  + _list(o.get('threat_actor_types'), 30) + _list(o.get('report_types'), 30) if _s(v, 60)]
        payload = {'title': name or o['id'][:200], 'description': description, 'references': _refs(o),
                   'published_at': _s(o.get('first_seen') or o.get('published') or o.get('created'), 40),
                   'modified_at': _s(o.get('modified'), 40), 'revision': _s(o.get('modified'), 40),
                   'status': 'withdrawn' if o.get('revoked') is True else 'published',
                   'aliases': [_s(a, 200) for a in _list(o.get('aliases'), 50) if _s(a, 200)]}
        if cves:
            payload['cve_ids'] = cves
        else:
            cls = classify(name, description, ' '.join(labels))
            kind = cls.kind or DEFAULT_KIND[otype]
            tags = list(cls.tags)
            if otype == 'malware' and any('ransomware' in v.lower() for v in labels):
                tags = ['ransomware'] + [t for t in tags if t != 'ransomware']
            industries, regions = list(cls.industries), list(cls.regions)
            for t in targets.get(o['id'], ()):
                i, r = _target_facts(ref_of(t) or {})
                industries += i
                regions += r
            kids = [_s(k.get('pattern_type'), 30) for k in indicated.get(o['id'], ())]
            if kids:
                payload['_indicators'] = kids
                _indicator_note(payload, description, kids)
            payload['_description'] = description
            payload.update({'threat_kind': kind, 'threat_name': name, 'stix_type': otype,
                            'industries': list(dict.fromkeys(industries))[:20],
                            'regions': list(dict.fromkeys(regions))[:20], 'tags': tags[:12]})
        raw_ref = payload['references'][0] if payload['references'] else ''
        rec = FeedRecord('advisory', o['id'][:200], payload, raw_ref=raw_ref)
        records.append(rec)
        ctx.records[rec.source_record_id] = rec
    _resolve_late(ctx, late)
    return records, skipped


def finish_records(records):
    """Drop the parser's working keys before the store."""
    for rec in records:
        rec.payload.pop('_indicators', None)
        rec.payload.pop('_description', None)
    return records


def facts_records(ctx):
    return [FeedRecord('threat_facts', sid, dict(facts)) for sid, facts in ctx.facts.items()]


def _envelope(body):
    data = body
    if not isinstance(data, dict):
        raise ParseError('the TAXII response is not an object')
    if data.get('type') == 'bundle':
        return _list(data.get('objects'), PAGE_LIMIT), False, None
    objects = data.get('objects', [])
    if not isinstance(objects, list):
        raise ParseError('the TAXII envelope has no object list')
    more = data.get('more') is True
    nxt = data.get('next') if isinstance(data.get('next'), str) else None
    return objects[:PAGE_LIMIT], more and bool(nxt), (nxt[:500] if nxt else None)


def objects_url(source_url):
    parts = urlsplit(source_url)
    path = parts.path or '/'
    if path.lower().endswith('.json'):
        return source_url, True
    if not path.rstrip('/').endswith('/objects'):
        path = path.rstrip('/') + '/objects/'
    elif not path.endswith('/'):
        path += '/'
    return urlunsplit((parts.scheme, parts.netloc, path, '', '')), False


class TaxiiConnector(FeedConnector):
    key = 'taxii'
    label = 'TAXII 2.1 collection'
    kinds = ('taxii', 'custom')
    custom_ok = True   # 119.8: offered by the "Add a source" form (119.6)
    supplies = ('advisory', 'threat_facts')
    default_interval_minutes = 60
    max_pages = MAX_PAGES
    _ctx = None

    def download(self, source, url, **kw):
        kw.setdefault('allowed_types', TAXII_TYPES)
        kw.setdefault('headers', {'Accept': TAXII_ACCEPT})
        return super().download(source, url, **kw)

    def test_url(self, source):
        return objects_url(source.url)[0]

    def fetch_page(self, source, checkpoint, cursor):
        base, bundle = objects_url(source.url)
        cp = {}
        if cursor is None:
            cp['pending_added_after'] = (timezone.now() - OVERLAP).isoformat()
        params = {} if bundle else {'limit': PAGE_LIMIT}
        if not bundle and checkpoint.get('added_after'):
            params['added_after'] = checkpoint['added_after']
        if cursor:
            params['next'] = cursor
        url = base + ('?' + urlencode(params) if params else '')
        data, res = self.get_json(source, url, max_bytes=PAGE_MAX_BYTES, allowed_types=TAXII_TYPES,
                                  headers={'Accept': TAXII_ACCEPT}, conditional=False)
        if data is None:
            return Page(not_modified=True, http_status=res.status_code)
        objects, more, nxt = _envelope(data)
        records, skipped = parse_objects(objects, self._ctx)
        page = Page(records=records, next_cursor=nxt if more else None, http_status=res.status_code, checkpoint=cp)
        if skipped:
            cp['last_skipped'] = skipped   # restricted (TLP) or unusable objects of the last page
        if not more:
            pending = checkpoint.get('pending_added_after') or cp.get('pending_added_after')
            if pending and not bundle:
                cp['added_after'] = pending
            cp['pending_added_after'] = None
        return page

    def fetch(self, source, checkpoint):
        self._ctx = StixContext((checkpoint or {}).get('stix_ctx'))
        try:
            result = super().fetch(source, checkpoint)
            ctx = self._ctx
        finally:
            self._ctx = None
        finish_records(result.records)
        for rec in ctx.records.values():
            if rec.payload.get('threat_kind'):
                ctx.mark_seen(rec.source_record_id)
        result.records.extend(facts_records(ctx))
        result.checkpoint['stix_ctx'] = ctx.as_checkpoint()
        result.checkpoint = {k: v for k, v in result.checkpoint.items() if v is not None}
        return result


# --- the advisory sink with the non-CVE step ---------------------------------------------------------------------

def _default_ingest_sink(source, records, run=None):
    from ..intel.store import ingest
    res = ingest(source, records, fetch_run=run)
    uncommitted = max(0, res.records_in - res.committed) if not res.ok else 0
    if not res.ok and run is not None:
        run.error = (run.error + ' ' + res.error).strip()[:2000]
    return res.new, res.updated, res.failed + uncommitted


def _wrap(inner):
    def advisory_sink_with_noncve(source, records, run=None):
        records = list(records)
        counts = inner(source, records, run)
        from ..intel.threats_noncve import apply_records
        apply_records(source, records)
        return counts
    advisory_sink_with_noncve.ti_noncve = True
    advisory_sink_with_noncve.inner = inner
    return advisory_sink_with_noncve


def ensure_advisory_sink():
    """Make the `advisory` sink apply the non-CVE facts after the store:
    wraps whatever sink is registered (119.6 / 119.7 register
    intel.store.ingest), else the plain ingest. Idempotent."""
    from ..sources import registry
    current = registry.sink_for('advisory')
    if current is not None and getattr(current, 'ti_noncve', False):
        return current
    return registry.register_sink('advisory', _wrap(current or _default_ingest_sink))
