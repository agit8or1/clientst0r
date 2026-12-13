"""Product lifecycle from endoflife.date (119.7) and the catalog's
lifecycle and supersedence record stores (119.3 sinks, registered here).

Fetcher: `GET https://endoflife.date/api/v1/products/full` (one request, all
products with their releases). The API is beta and pinned to v1: a
response whose `schema_version` is not 1.x, or that is not shaped as
expected, fails the run visibly (the catalog keeps its dates). One
`lifecycle` record per product release: release date, end of active
support, end of security support, end of extended support, link. MIT
licence; product descriptions (Wikipedia, CC BY-SA) are not stored.

Lifecycle sink (`store_lifecycle`): writes dates into catalog products only
when the mapping is deterministic:

1. an explicit identifier on a catalog product, kind "Vendor product id",
   value `endoflife.date:<product>/<release>` (an administrator's
   mapping), else
2. the catalog resolver on "<product label> <release label>" with a
   deterministic basis, and only when the product is release specific: every
   word of the release label is in the product name and the product label
   alone does not resolve to the same product (so "nginx 1.24" never writes
   the 1.24 dates onto "nginx").

Administrator edits always win. A product whose dates came from elsewhere
(seed, administrator) is never touched; a product the feed filled carries
`lifecycle_source = "endoflife.date <product>/<release> #<fingerprint of
the dates written>"`, and when its dates no longer match the fingerprint
(someone edited them) the feed leaves it alone from then on. Changes go
through `save()` so the resolver index sees them.

Supersedence sink (`store_supersedence`): `supersedence` records
(`update_id`, `supersedes` list, optional product text, release date) add
`PatchSupersedence` rows with origin "feed"; existing rows (an
administrator's included) are never changed or deleted.
"""
from __future__ import annotations

import hashlib

from django.utils import timezone

from ..sources.connector import FeedConnector
from . import advisory_parse as P
from .base import FeedRecord, FetchResult

LIFECYCLE_PREFIX = 'endoflife.date'
FULL_MAX_BYTES = 32 * 1024 * 1024
DATE_FIELDS = ('released_on', 'end_of_mainstream_support', 'end_of_security_support', 'end_of_life')


def _date(v):
    """endoflife.date fields are a date or a boolean; only dates count."""
    return P.iso_date(v) if isinstance(v, str) else ''


def parse_products(data):
    """`/products/full` JSON -> [lifecycle FeedRecord] or ParseError."""
    data = P.as_dict(data)
    version = P.text(data.get('schema_version'), 20)
    if not version.startswith('1.'):
        raise P.ParseError(f'endoflife.date schema version {version or "missing"} is not supported (pinned to 1.x)')
    products = data.get('result')
    if not isinstance(products, list):
        raise P.ParseError('endoflife.date response has no product list')
    out = []
    for prod in products[:5000]:
        prod = P.as_dict(prod)
        name, label = P.text(prod.get('name'), 80), P.text(prod.get('label'), 160)
        if not name:
            continue
        idents = [{'type': P.text(P.as_dict(i).get('type'), 20), 'id': P.text(P.as_dict(i).get('id'), 300)}
                  for i in P.as_list(prod.get('identifiers'), 50)]
        for rel in P.as_list(prod.get('releases'), 500):
            rel = P.as_dict(rel)
            rname = P.text(rel.get('name'), 60)
            if not rname:
                continue
            eol = _date(rel.get('eolFrom'))
            payload = {
                'product': name, 'product_label': label or name, 'release': rname,
                'release_label': P.text(rel.get('label'), 80) or rname,
                'released_on': _date(rel.get('releaseDate')),
                'end_of_mainstream_support': _date(rel.get('eoasFrom')),
                'end_of_security_support': eol,
                'end_of_life': _date(rel.get('eoesFrom')) or eol,
                'link': P.http_urls([P.dget(rel, 'latest', 'link')])[0] if P.http_urls(
                    [P.dget(rel, 'latest', 'link')]) else '',
                'identifiers': [i for i in idents if i['id']],
            }
            out.append(FeedRecord('lifecycle', f'{name}/{rname}', payload,
                                  raw_ref=f'https://endoflife.date/{name}'))
    return out


class EndOfLifeConnector(FeedConnector):
    key = 'endoflife_date'
    label = 'endoflife.date product lifecycle'
    kinds = ('lifecycle', 'custom')
    supplies = ('lifecycle',)
    default_interval_minutes = 1440

    def full_url(self, source):
        url = source.url.rstrip('/')
        return url if url.endswith('/full') else url + '/full'

    def fetch(self, source, checkpoint):
        from .. import http
        cp = dict(checkpoint or {})
        result = FetchResult(checkpoint=cp)
        url = self.full_url(source)
        data, res = self.get_json(source, url, max_bytes=FULL_MAX_BYTES)
        result.http_status = res.status_code
        result.checkpoint = http.remember_validators(cp, url, res)
        if data is None:
            result.not_modified = True
            return result
        result.records = parse_products(data)
        return result


# --- the lifecycle sink ---------------------------------------------------------------------------------------

def fingerprint(values):
    raw = '|'.join(str(values.get(f) or '') for f in DATE_FIELDS)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _current(product):
    return {f: (getattr(product, f).isoformat() if getattr(product, f) else '') for f in DATE_FIELDS}


def feed_owns(product):
    """True when the feed may write this product's dates: no date recorded
    and no other lifecycle source, or the feed wrote them and nobody has
    edited them since."""
    src = product.lifecycle_source or ''
    cur = _current(product)
    if src.startswith(LIFECYCLE_PREFIX + ' '):
        return '#' in src and src.rsplit('#', 1)[1].strip() == fingerprint(cur)
    return not src.strip() and not any(cur.values())


def _release_specific(product, release_label):
    from ..catalog.normalize import norm
    words = set(norm(product.name).split())
    want = set(norm(release_label).split())
    return bool(want) and want <= words


def store_lifecycle(source, records, run=None):
    """Lifecycle records -> catalog product dates. Returns (new, updated,
    failed); unmapped releases are neither (most endoflife.date products are
    not in a given catalog)."""
    from datetime import date

    from ..catalog import resolver
    from ..models import Product, ProductIdentifier
    recs = [r for r in records if r.kind == 'lifecycle']
    if not recs:
        return 0, 0, 0
    explicit = {}
    for pid, value in ProductIdentifier.objects.filter(kind='vendor_id', value__startswith=LIFECYCLE_PREFIX + ':') \
            .values_list('product_id', 'value'):
        explicit[value[len(LIFECYCLE_PREFIX) + 1:].strip().lower()] = pid
    items, labels = [], []
    for r in recs:
        p = r.payload
        items.append(('', f"{p.get('product_label', '')} {p.get('release_label', '')}", ''))
        labels.append(('', p.get('product_label', ''), ''))
    idx = resolver.get_index()
    full = resolver.resolve_many(items, suggest=False, index=idx)
    bare = resolver.resolve_many(labels, suggest=False, index=idx)
    targets = {}   # product id -> record (first mapping wins; explicit beats resolved)
    for r, m_full, m_bare in zip(recs, full, bare):
        key = r.source_record_id.lower()
        if key in explicit:
            targets[explicit[key]] = (r, 'explicit')
            continue
        if not m_full.deterministic:
            continue
        if m_bare.deterministic and m_bare.product_id == m_full.product_id:
            continue
        if not _release_specific(m_full.product, r.payload.get('release_label') or r.payload.get('release', '')):
            continue
        targets.setdefault(m_full.product_id, (r, 'resolved'))
    if not targets:
        return 0, 0, 0
    now = timezone.now()
    updated = 0
    for product in Product.objects.filter(pk__in=list(targets)):
        rec, _how = targets[product.pk]
        if not feed_owns(product):
            continue
        values = {f: rec.payload.get(f) or '' for f in DATE_FIELDS}
        if not any(values.values()):
            continue
        new_source = f'{LIFECYCLE_PREFIX} {rec.source_record_id} #{fingerprint(values)}'[:200]
        if _current(product) == values and product.lifecycle_source == new_source:
            continue
        for f in DATE_FIELDS:
            setattr(product, f, date.fromisoformat(values[f]) if values[f] else None)
        product.lifecycle_source = new_source
        product.lifecycle_checked_at = now
        product.save(update_fields=list(DATE_FIELDS) + ['lifecycle_source', 'lifecycle_checked_at', 'updated_at'])
        updated += 1
    if updated:
        resolver.invalidate()
    return 0, updated, 0


# --- the supersedence sink ------------------------------------------------------------------------------------

def store_supersedence(source, records, run=None):
    """Supersedence records -> PatchSupersedence rows (origin feed), added
    only; existing rows are never changed."""
    from ..catalog import resolver
    from ..catalog.normalize import normalize_update_id
    from ..models import PatchSupersedence
    rows, failed = [], 0
    texts = []
    for r in records:
        if r.kind != 'supersedence':
            continue
        p = r.payload or {}
        upd = normalize_update_id(p.get('update_id'))
        olds = [normalize_update_id(x) for x in P.as_list(p.get('supersedes'), 100)]
        olds = [o for o in olds if o and o != upd]
        if not upd or not olds:
            failed += 1
            continue
        rows.append((upd, olds, P.text(p.get('product'), 200), P.iso_date(p.get('released_on')),
                     P.text(p.get('note'), 300)))
        texts.append(('', P.text(p.get('product'), 200), ''))
    if not rows:
        return 0, 0, failed
    matches = resolver.resolve_many(texts, suggest=False)
    existing = set(PatchSupersedence.objects.filter(update_id__in={r[0] for r in rows})
                   .values_list('product_id', 'update_id', 'supersedes_id'))
    new = []
    for (upd, olds, ptext, released, note), m in zip(rows, matches):
        pid = m.product_id if (ptext and m.deterministic) else None
        for old in olds:
            key = (pid, upd, old)
            if key in existing:
                continue
            existing.add(key)
            new.append(PatchSupersedence(product_id=pid, update_id=upd[:80], supersedes_id=old[:80],
                                         released_on=released or None, origin='feed', note=note))
    PatchSupersedence.objects.bulk_create(new, ignore_conflicts=True)
    if new:
        resolver.invalidate()
    return len(new), 0, failed
