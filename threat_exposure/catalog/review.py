"""119.3 Review queue of reported product strings the catalog could not
identify (spec section 7), and its decisions.

    queue_key(vendor, product, kind) -> str
    record_unmatched(rows, now=None) -> int  (rows written)
        rows: dicts with vendor, product, kind, source (key), organization_id,
        match (the CatalogMatch, for its suggestion). Batched: two queries
        per 500 distinct strings, whatever the number of rows.
    map_unmatched(item, product, user, request=None) -> ProductAlias
    ignore_unmatched(item, user, request=None) / reopen_unmatched(item, user, request=None)

The queue is install-wide and holds the reported text, counts and source
keys only, never a customer name. A mapping adds a normalized alias (origin
"review") limited to the reported manufacturer when there is one, so the same
string resolves deterministically afterwards; every decision is audited.
"""
from __future__ import annotations

from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from . import normalize as N

MAX_SAMPLES = 10
CHUNK = 500


def _clean_product(product):
    text, _v = N.extract_version(N._PARENS.sub(' ', str(product or '')))
    toks = N._drop_arch(N.norm(text).split())
    return ' '.join(toks) or N.norm(product)


def queue_key(vendor, product, kind=''):
    return f'{N.manufacturer_key(vendor)}|{_clean_product(product)}|{kind or ""}'[:300]


def record_unmatched(rows, now=None):
    from threat_exposure.models import UnmatchedProduct
    now = now or timezone.now()
    groups = {}
    for r in rows:
        product = str(r.get('product') or '').strip()
        if not N.norm(product):
            continue
        key = queue_key(r.get('vendor'), product, r.get('kind'))
        g = groups.setdefault(key, {'vendor': str(r.get('vendor') or '').strip()[:200], 'product': product[:300],
                                    'kind': (r.get('kind') or '')[:12], 'n': 0, 'orgs': set(), 'sources': [],
                                    'suggested': None, 'basis': ''})
        g['n'] += 1
        if r.get('organization_id'):
            g['orgs'].add(r['organization_id'])
        src = str(r.get('source') or '')[:40]
        if src and src not in g['sources']:
            g['sources'].append(src)
        m = r.get('match')
        if m is not None and getattr(m, 'suggested_product', None) is not None and g['suggested'] is None:
            g['suggested'] = m.suggested_product
            g['basis'] = 'ambiguous' if m.basis == 'ambiguous' else 'fuzzy'
    keys = list(groups)
    written = 0
    for i in range(0, len(keys), CHUNK):
        chunk = keys[i:i + CHUNK]
        existing = {u.normalized_key: u for u in UnmatchedProduct.objects.filter(normalized_key__in=chunk)}
        create, update = [], []
        for key in chunk:
            g = groups[key]
            u = existing.get(key)
            if u is None:
                u = UnmatchedProduct(normalized_key=key, vendor_text=g['vendor'], product_text=g['product'],
                                     kind=g['kind'])
                create.append(u)
            else:
                update.append(u)
            u.occurrences = (u.occurrences or 0) + g['n']
            u.customer_count = max(u.customer_count or 0, len(g['orgs']))
            samples = list(u.sample_sources or [])
            for s in g['sources']:
                if s not in samples and len(samples) < MAX_SAMPLES:
                    samples.append(s)
            u.sample_sources = samples
            u.last_seen_at = now
            if u.status == 'open' and g['suggested'] is not None:
                u.suggested_product = g['suggested']
                u.suggestion_basis = g['basis']
        with transaction.atomic():
            if create:
                UnmatchedProduct.objects.bulk_create(create, ignore_conflicts=True)
            if update:
                for u in update:
                    u.updated_at = now
                UnmatchedProduct.objects.bulk_update(
                    update, ['occurrences', 'customer_count', 'sample_sources', 'last_seen_at', 'suggested_product',
                             'suggestion_basis', 'updated_at'])
        written += len(create) + len(update)
    return written


def _decide(item, user, status, product=None):
    item.status = status
    item.mapped_product = product
    item.decided_by = user
    item.decided_at = timezone.now()
    item.full_clean(exclude=['suggested_product', 'decided_by', 'mapped_product'])
    item.save()


def map_unmatched(item, product, user, request=None):
    """Map the reported string to `product`: a normalized alias (limited to
    the reported manufacturer when the catalog knows it, else a manufacturer
    alias is added for the reported vendor text when it is free)."""
    from threat_exposure import audit
    from threat_exposure.models import ManufacturerAlias, ProductAlias

    from . import resolver
    if product is None:
        raise ValidationError('Choose the product this text maps to.')
    pattern = _clean_product(item.product_text)
    if not pattern:
        raise ValidationError('The reported text has nothing to map.')
    with transaction.atomic():
        hint = None
        vkey = N.manufacturer_key(item.vendor_text)
        if vkey:
            idx_mid = resolver.get_index().mfr_by_key.get(vkey)
            if idx_mid is None:
                ManufacturerAlias.objects.get_or_create(
                    normalized_alias=vkey,
                    defaults={'manufacturer': product.manufacturer, 'alias': item.vendor_text[:160],
                              'origin': 'review'})
                idx_mid = ManufacturerAlias.objects.get(normalized_alias=vkey).manufacturer_id
            if idx_mid != product.manufacturer_id:
                raise ValidationError(f'The reported vendor "{item.vendor_text}" belongs to another manufacturer '
                                      f'in the catalog; map it to one of that manufacturer\'s products.')
            hint = product.manufacturer
        alias, _created = ProductAlias.objects.get_or_create(
            pattern_kind='normalized', normalized_pattern=pattern, product=product,
            defaults={'pattern': item.product_text[:300], 'manufacturer_hint': hint, 'origin': 'review'})
        _decide(item, user, 'mapped', product)
    resolver.invalidate()
    audit.record(user, 'update', item, f'Unmatched product "{item}" mapped to {product}',
                 event='threat_catalog_review_mapped', organization=None, request=request,
                 extra={'product_id': product.pk, 'alias': pattern})
    return alias


def ignore_unmatched(item, user, request=None):
    from threat_exposure import audit
    _decide(item, user, 'ignored')
    audit.record(user, 'update', item, f'Unmatched product "{item}" ignored', event='threat_catalog_review_ignored',
                 organization=None, request=request)


def reopen_unmatched(item, user, request=None):
    from threat_exposure import audit
    _decide(item, user, 'open')
    audit.record(user, 'update', item, f'Unmatched product "{item}" reopened', event='threat_catalog_review_reopened',
                 organization=None, request=request)


def open_counts():
    """{status: count} of the queue (one query)."""
    from django.db.models import Count

    from threat_exposure.models import UnmatchedProduct
    out = defaultdict(int)
    for row in UnmatchedProduct.objects.order_by().values('status').annotate(n=Count('pk')):
        out[row['status']] = row['n']
    return dict(out)
