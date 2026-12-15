"""119.3 Resolving reported product strings to catalog products.

``resolve(vendor, product, version)`` is what the 119.10 correlator and the
119.5 inventory writers call; ``resolve_many`` does the same for a batch with
one catalog read (no query per row). Both read an in-memory index of the
catalog (manufacturers, aliases, identifiers, products, editions) that is
rebuilt only when the catalog changed (one cheap stamp query per call).

Order of the deterministic steps (the first hit wins):

1. identifier: the reported product is a CPE or package URL known to the
   catalog (``ProductIdentifier``);
2. exact alias (case-folded text);
3. normalized alias, tried on the reported text, then without bracketed
   notes / architecture / version, without a leading manufacturer name and
   without edition words (``normalize.candidates``);
4. the product's own normalized name (only with a confirmed manufacturer, or
   with no vendor reported and one product of that name);
5. token alias: every token of an administrator's token pattern is present
   (at least two tokens; no regular expressions).

An alias limited to a manufacturer (``manufacturer_hint``) applies only when
the reported vendor is that manufacturer; a product whose manufacturer
differs from the reported (and recognized) vendor never matches. Two products
tied at the same priority are ambiguous: no product, a review item.

Anything else is at most a **suggestion** (``basis='fuzzy'``,
``product=None``, ``suggested_product`` set): token similarity never confirms
(audit B7, PROGRAM 1.3). Callers send unmatched and ambiguous strings to the
review queue with ``review.record_unmatched``.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from dataclasses import dataclass, field

from . import normalize as N
from . import versions as V

# basis -> confidence (0-100, the InventoryObservation scale)
CONFIDENCE = {'identifier': 100, 'alias_exact': 100, 'alias_normalized': 95, 'product_name': 90,
              'alias_token': 85, 'fuzzy': 60, 'ambiguous': 0, 'unmatched': 0}
DETERMINISTIC_BASES = frozenset({'identifier', 'alias_exact', 'alias_normalized', 'product_name', 'alias_token'})
FUZZY_THRESHOLD = 0.5
FUZZY_MAX_DF = 200          # tokens shared by more products than this do not propose candidates
UNKNOWN_VENDOR_PENALTY = 10  # alias hit while the reported vendor is not in the catalog


@dataclass(frozen=True)
class CatalogMatch:
    product: object = None            # catalog Product (deterministic matches only)
    edition: object = None            # ProductEdition detected in the text, if any
    version_parsed: object = None     # versions.Version under the product's scheme, None when unreadable
    basis: str = 'unmatched'
    confidence: int = 0
    version: str = ''                 # version text used (reported, or found in the product text)
    manufacturer: object = None       # Manufacturer recognized from the vendor (or the product text)
    suggested_product: object = None  # fuzzy suggestion; never confirms
    reason: str = ''
    candidates: tuple = field(default=(), compare=False)   # tied product ids of an ambiguous match

    @property
    def deterministic(self):
        return self.product is not None and self.basis in DETERMINISTIC_BASES

    @property
    def product_id(self):
        return self.product.pk if self.product is not None else None

    @property
    def advisory_basis(self):
        """``AdvisoryMatch.match_basis`` vocabulary: 'exact' for a catalog
        match, 'fuzzy' for a suggestion, '' when nothing matched."""
        if self.deterministic:
            return 'exact'
        return 'fuzzy' if self.suggested_product is not None else ''

    @property
    def needs_review(self):
        return not self.deterministic


class CatalogIndex:
    """Everything resolve needs, read in six queries."""

    def __init__(self, stamp=None):
        from threat_exposure.models import (Manufacturer, ManufacturerAlias, Product, ProductAlias,
                                            ProductEdition, ProductIdentifier)
        self.stamp = stamp
        self.manufacturers = {m.pk: m for m in Manufacturer.objects.filter(is_active=True)}
        self.mfr_by_key = {}
        for m in self.manufacturers.values():
            self.mfr_by_key[m.normalized_name] = m.pk
        for a in ManufacturerAlias.objects.filter(manufacturer__is_active=True).only(
                'manufacturer_id', 'normalized_alias'):
            self.mfr_by_key.setdefault(a.normalized_alias, a.manufacturer_id)
        self.mfr_prefixes = {}
        for key, mid in self.mfr_by_key.items():
            self.mfr_prefixes[tuple(key.split())] = mid
        # Also the full normalized names ("microsoft corporation") as prefixes.
        for m in self.manufacturers.values():
            self.mfr_prefixes.setdefault(tuple(N.norm(m.name).split()), m.pk)
        self.prefix_list = sorted(self.mfr_prefixes, key=len, reverse=True)
        self.products = {p.pk: p for p in Product.objects.filter(
            is_active=True, manufacturer__is_active=True).select_related('manufacturer')}
        self.parent = {pk: p.parent_id for pk, p in self.products.items()}
        self.by_name = defaultdict(list)
        for p in self.products.values():
            self.by_name[p.normalized_name].append(p.pk)
        self.exact, self.normalized = defaultdict(list), defaultdict(list)
        self.token_aliases, self.token_index = [], defaultdict(list)
        for a in ProductAlias.objects.filter(product__is_active=True, product__manufacturer__is_active=True).only(
                'product_id', 'pattern_kind', 'normalized_pattern', 'manufacturer_hint_id', 'priority'):
            entry = (a.product_id, a.manufacturer_hint_id, a.priority)
            if a.pattern_kind == 'exact':
                self.exact[a.normalized_pattern].append(entry)
            elif a.pattern_kind == 'normalized':
                self.normalized[a.normalized_pattern].append(entry)
            else:
                toks = frozenset(a.normalized_pattern.split())
                if len(toks) >= 2:
                    idx = len(self.token_aliases)
                    self.token_aliases.append((toks, entry))
                    for t in toks:
                        self.token_index[t].append(idx)
        self.identifiers = {(i.kind, i.value): i.product_id for i in ProductIdentifier.objects.filter(
            product__is_active=True, product__manufacturer__is_active=True).only('kind', 'value', 'product_id')}
        self.editions = defaultdict(list)
        for e in ProductEdition.objects.filter(product__is_active=True, product__manufacturer__is_active=True):
            toks = tuple(e.normalized_name.split())
            if toks:
                self.editions[e.product_id].append((toks, e))
        for lst in self.editions.values():
            lst.sort(key=lambda x: len(x[0]), reverse=True)
        # Fuzzy suggestions: token -> product ids (names and normalized aliases).
        self.fuzzy_docs = defaultdict(set)
        for p in self.products.values():
            self.fuzzy_docs[p.pk].add(frozenset(p.normalized_name.split()))
        for pattern, entries in self.normalized.items():
            for pid, _h, _p in entries:
                self.fuzzy_docs[pid].add(frozenset(pattern.split()))
        self.fuzzy_index = defaultdict(set)
        for pid, docs in self.fuzzy_docs.items():
            for d in docs:
                for t in d:
                    self.fuzzy_index[t].add(pid)

    # -- lookups ---------------------------------------------------------------------------------------------------

    def family_ids(self, product_id):
        """The product and its family ancestors (cycle-safe)."""
        out, seen = [], set()
        while product_id and product_id not in seen:
            seen.add(product_id)
            out.append(product_id)
            product_id = self.parent.get(product_id)
        return out

    def manufacturer_for(self, vendor, product):
        """(manufacturer id or None, vendor reported but unknown?)."""
        key = N.manufacturer_key(vendor)
        if key:
            mid = self.mfr_by_key.get(key)
            if mid is None:
                mid = self.mfr_prefixes.get(tuple(N.norm(vendor).split()))
            if mid is not None:
                return mid, False
        toks = tuple(N.norm(product).split())
        for p in self.prefix_list:
            if len(toks) > len(p) and toks[:len(p)] == p:
                return self.mfr_prefixes[p], bool(key)
        return None, bool(key)

    def _pick(self, entries, mid):
        """(product id, tied ids) from alias entries, or (None, tied)."""
        ok = []
        for pid, hint, prio in entries:
            if hint and hint != mid:
                continue
            if mid and self.products[pid].manufacturer_id != mid:
                continue
            ok.append((prio, pid))
        if not ok:
            return None, ()
        top = max(p for p, _ in ok)
        ids = sorted({pid for p, pid in ok if p == top})
        return (ids[0], ()) if len(ids) == 1 else (None, tuple(ids))

    def _edition(self, product_id, toks):
        for etoks, e in self.editions.get(product_id, ()):
            n = len(etoks)
            if any(tuple(toks[i:i + n]) == etoks for i in range(len(toks) - n + 1)):
                return e
        return None

    def _fuzzy(self, toks):
        toks = frozenset(t for t in toks if not t.isdigit() or len(t) == 4)   # keep years, drop build numbers
        if not toks:
            return None, 0.0
        pool = set()
        for t in toks:
            ids = self.fuzzy_index.get(t)
            if ids and len(ids) <= FUZZY_MAX_DF:
                pool |= ids
        best, score = None, 0.0
        for pid in sorted(pool):
            for d in self.fuzzy_docs[pid]:
                s = len(toks & d) / len(toks | d)
                if s > score:
                    best, score = pid, s
        return (best, score) if score >= FUZZY_THRESHOLD else (None, score)

    # -- resolve ---------------------------------------------------------------------------------------------------

    def resolve(self, vendor='', product='', version='', *, suggest=True):
        vendor, product = str(vendor or '')[:200], str(product or '')[:300]
        version = str(version or '').strip()[:V.MAX_VERSION_LENGTH]
        mid, vendor_unknown = self.manufacturer_for(vendor, product)
        mfr = self.manufacturers.get(mid)
        found, basis, reason, tied = None, 'unmatched', '', ()
        id_version = ''
        kind = N.looks_like_identifier(product)
        if kind:
            value, id_version = N.canonical_identifier(kind, product)
            pid = self.identifiers.get((kind, value)) if value else None
            if pid is not None:
                found, basis, reason = pid, 'identifier', f'{"CPE" if kind == "cpe23" else "Package URL"} {value}'
        if found is None and not kind:
            pid, tied = self._pick(self.exact.get(N.exact_key(product), ()), mid)
            if pid is not None:
                found, basis, reason = pid, 'alias_exact', 'exact alias'
        conf_drop = 0
        if found is None and not tied and not kind:
            prefixes = [p for p in self.prefix_list if mid is None or self.mfr_prefixes[p] == mid]
            for i, cand in enumerate(N.candidates(product, prefixes)):
                pid, tied = self._pick(self.normalized.get(cand, ()), mid)
                if pid is not None:
                    found, basis, reason = pid, 'alias_normalized', f'alias "{cand}"'
                    conf_drop = 0 if i == 0 else 5
                    break
                if tied:
                    break
                ids = [x for x in self.by_name.get(cand, ())
                       if (mid and self.products[x].manufacturer_id == mid) or (mid is None and not vendor_unknown)]
                if len(ids) == 1:
                    found, basis, reason = ids[0], 'product_name', f'product name "{cand}"'
                    break
                if len(ids) > 1:
                    tied = tuple(sorted(ids))
                    break
        all_toks = N.norm(product).split()
        if found is None and not tied and not kind:
            have = frozenset(all_toks) | frozenset(N.norm(vendor).split())
            idxs = {i for t in have for i in self.token_index.get(t, ())}
            hits = [self.token_aliases[i] for i in sorted(idxs) if self.token_aliases[i][0] <= have]
            if hits:
                most = max(len(t) for t, _e in hits)
                pid, tied = self._pick([e for t, e in hits if len(t) == most], mid)
                if pid is not None:
                    found, basis, reason = pid, 'alias_token', 'token alias'
        if not version:
            version = id_version or N.extract_version(N._PARENS.sub(' ', product))[1] or N.extract_version(product)[1]
        if found is not None:
            p = self.products[found]
            conf = CONFIDENCE[basis] - conf_drop
            if vendor_unknown and basis != 'identifier':
                conf -= UNKNOWN_VENDOR_PENALTY
                reason += '; the reported vendor is not in the catalog'
            parsed = V.parse(version, p.version_scheme, p.vendor_scheme) if version else None
            return CatalogMatch(product=p, edition=self._edition(found, all_toks), version_parsed=parsed,
                                basis=basis, confidence=max(conf, 1), version=version,
                                manufacturer=mfr or p.manufacturer, reason=reason)
        if tied:
            return CatalogMatch(basis='ambiguous', version=version, manufacturer=mfr, candidates=tied,
                                suggested_product=self.products[tied[0]],
                                reason=f'{len(tied)} catalog products match equally')
        if suggest:
            cands = N.candidates(product, self.prefix_list)
            pid, score = self._fuzzy(frozenset(cands[-1].split()) if cands else frozenset())
            if pid is not None and (mid is None or self.products[pid].manufacturer_id == mid):
                return CatalogMatch(basis='fuzzy', confidence=int(CONFIDENCE['fuzzy'] * score), version=version,
                                    manufacturer=mfr, suggested_product=self.products[pid],
                                    reason=f'name similarity {score:.2f} (suggestion only)')
        return CatalogMatch(version=version, manufacturer=mfr, reason='no catalog product matches')


# --- index cache -------------------------------------------------------------------------------------------------

_lock = threading.Lock()
_cached = {'index': None}


def _stamp():
    """One query: row count, latest change and highest id of every catalog table.

    Built with the ORM (a UNION ALL of one whole-table aggregate per model): the
    constant table number is not a GROUP BY column, so every part is exactly
    one row, also for an empty table."""
    from django.db.models import Count, IntegerField, Max, Value

    from threat_exposure.models import (Manufacturer, ManufacturerAlias, Product, ProductAlias, ProductEdition,
                                        ProductIdentifier)
    parts = [(m._base_manager.order_by().annotate(_t=Value(i, output_field=IntegerField())).values('_t')
              .annotate(_n=Count('pk'), _u=Max('updated_at'), _m=Max('pk')).values_list('_t', '_n', '_u', '_m'))
             for i, m in enumerate((Manufacturer, ManufacturerAlias, Product, ProductAlias, ProductIdentifier,
                                    ProductEdition))]
    rows = parts[0].union(*parts[1:], all=True)
    return tuple(tuple(str(x) for x in row) for row in sorted(rows, key=lambda r: r[0]))


def get_index():
    stamp = _stamp()
    idx = _cached['index']
    if idx is not None and idx.stamp == stamp:
        return idx
    with _lock:
        idx = CatalogIndex(stamp)
        _cached['index'] = idx
    return idx


def invalidate():
    _cached['index'] = None


def resolve(vendor='', product='', version='', *, suggest=True, index=None):
    """CatalogMatch(product, edition, version_parsed, basis, confidence, ...)."""
    return (index or get_index()).resolve(vendor, product, version, suggest=suggest)


def resolve_many(items, *, suggest=True, index=None):
    """CatalogMatch per item, in order. `items` are (vendor, product, version)
    tuples or dicts with those keys; equal items are resolved once."""
    idx = index or get_index()
    memo, out = {}, []
    for it in items:
        if isinstance(it, dict):
            key = (it.get('vendor') or '', it.get('product') or '', it.get('version') or '')
        else:
            key = tuple((list(it) + ['', '', ''])[:3])
            key = tuple(str(x or '') for x in key)
        if key not in memo:
            memo[key] = idx.resolve(*key, suggest=suggest)
        out.append(memo[key])
    return out
