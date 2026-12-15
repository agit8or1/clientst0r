"""119.9 Affected products in the catalog, security updates and mitigations.

The ingest (intel.store) stores each affected product as the source wrote it
(``AdvisoryAffected``: vendor, product, CPE, package URL, ranges). Matching
runs on catalog product ids (spec section 24), so every affected row is
resolved once through the 119.3 catalog:

* ``resolve_pending(limit=...)`` resolves rows never resolved, and the
  unresolved rows again after the catalog changed (an administrator mapped a
  name, a seed or the equipment catalog added a product). Only a deterministic
  catalog match sets ``product`` (``resolution='exact'``); a fuzzy suggestion
  or an ambiguous name leaves it empty (they are matched by name and can never
  confirm, 119.10). Every row gets ``match_key`` (the normalized product name)
  so unresolved products are found by an indexed lookup, not a scan. Bounded
  (``limit`` rows per call, a fixed number of queries per 500 rows). Advisory
  names are not sent to the catalog review queue (that queue is for the
  customers' inventory; a feed names many products no customer uses).
* ``required_updates(affected, advisory)`` the applicable security updates:
  the row's ``security_updates`` (KB / vendor update ids from the source),
  else KB numbers named in the advisory's remediation text. Compared with
  installed updates through patch supersedence (catalog.lifecycle).
* ``mitigations(advisory)`` the vendor-recommended mitigations: the
  advisory's ``mitigations`` list, else its remediation text. A mitigation is
  context, never a remediation (spec 10.33).
"""
from __future__ import annotations

import re

from django.db.models import Q
from django.utils import timezone

from ..catalog import normalize as N

CHUNK = 500
_KB = re.compile(r'\bKB\s?-?(\d{6,8})\b', re.I)


def match_key(vendor_text, product_text):
    """Normalized product name of an affected row (without a leading vendor name)."""
    prod = N.norm(product_text)
    vend = N.norm(vendor_text)
    if vend and prod.startswith(vend + ' '):
        prod = prod[len(vend) + 1:]
    return prod[:300]


def _catalog_changed_at():
    from ..models import Product, ProductAlias, ProductIdentifier
    from django.db.models import Max
    stamps = [m.objects.aggregate(at=Max('updated_at'))['at'] for m in (Product, ProductAlias, ProductIdentifier)]
    stamps = [s for s in stamps if s]
    return max(stamps) if stamps else None


def resolve_pending(*, limit=5000, now=None, index=None):
    """Resolve affected rows to catalog products (see the module docstring).
    Returns {'resolved', 'exact', 'unmatched'}."""
    from ..catalog import resolver
    from ..models import AdvisoryAffected
    now = now or timezone.now()
    changed = _catalog_changed_at()
    q = Q(resolved_at__isnull=True)
    if changed is not None:
        q |= Q(product__isnull=True, resolved_at__lt=changed)
    rows = list(AdvisoryAffected.objects.filter(q).order_by('pk')
                .only('pk', 'vendor_text', 'product_text', 'cpe', 'purl', 'product_id', 'resolution')[:limit])
    out = {'resolved': 0, 'exact': 0, 'unmatched': 0}
    if not rows:
        return out
    idx = index or resolver.get_index()
    for start in range(0, len(rows), CHUNK):
        chunk = rows[start:start + CHUNK]
        queries = []
        for r in chunk:
            ident = r.cpe or r.purl
            # An identifier resolves on its own; otherwise the vendor and product text.
            queries.append(('', ident, '') if ident else (r.vendor_text, r.product_text, ''))
        matches = resolver.resolve_many(queries, index=idx)
        for r, m in zip(chunk, matches):
            if not m.deterministic and (r.cpe or r.purl) and r.product_text:
                m = idx.resolve(r.vendor_text, r.product_text, '')
            r.match_key = match_key(r.vendor_text, r.product_text)
            r.resolved_at = now
            if m.deterministic:
                r.product_id = m.product_id
                r.resolution = 'exact'
                out['exact'] += 1
            else:
                if r.product_id is None:
                    r.resolution = 'ambiguous' if m.basis == 'ambiguous' else (
                        'fuzzy' if m.suggested_product is not None else 'unmatched')
                    out['unmatched'] += 1
        AdvisoryAffected.objects.bulk_update(chunk, ['product', 'match_key', 'resolution', 'resolved_at'],
                                             batch_size=CHUNK)
        out['resolved'] += len(chunk)
    return out


def kb_ids(text):
    """KB numbers named in free text, normalized ("KB5034441")."""
    return sorted({f'KB{m}' for m in _KB.findall(text or '')})


def required_updates(affected, advisory):
    """The applicable security updates of one affected product (see the docstring)."""
    ups = [str(u).strip() for u in (getattr(affected, 'security_updates', None) or []) if str(u or '').strip()]
    if ups:
        return ups
    return kb_ids(getattr(advisory, 'remediation', '') or '')


def mitigations(advisory):
    items = [str(m).strip() for m in (getattr(advisory, 'mitigations', None) or []) if str(m or '').strip()]
    if items:
        return items
    text = (getattr(advisory, 'remediation', '') or '').strip()
    return [text[:500]] if text else []

