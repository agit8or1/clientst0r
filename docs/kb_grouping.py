"""Group knowledge-base articles under their category headings.

Order: DocumentCategory.order then name, with a subcategory directly after
its parent, and an "Uncategorized" group last. Within a group the incoming
order of the articles is kept (callers sort by recency / popularity first).
"""

UNCATEGORIZED = 'Uncategorized'


def _chain(cat):
    chain = []
    seen = set()
    while cat is not None and cat.pk not in seen:
        seen.add(cat.pk)
        chain.append(cat)
        cat = cat.parent
    chain.reverse()
    return chain


def _category_info(full_path):
    cache = {}

    def info(cat):
        if cat is None:
            return ((1,), UNCATEGORIZED)
        if cat.pk not in cache:
            chain = _chain(cat)
            key = (0,) + tuple(
                part for c in chain for part in (c.order, (c.name or '').lower(), c.pk))
            label = ' › '.join(c.name for c in chain) if full_path else cat.name
            cache[cat.pk] = (key, label)
        return cache[cat.pk]
    return info


PAGE_SIZE = 100


def group_document_page(documents, page_number, per_page=PAGE_SIZE, full_path=True):
    """One page of ``documents`` in group order: (page_documents, page_obj).

    The same order as group_documents_by_category over the whole result, but
    only ``(pk, category_id)`` is read for every row; full rows (with the
    queryset's select_related / prefetch_related) are loaded for the page only
    (153.13: the documents list rendered every document twice, 19.8 s at the
    enterprise benchmark size). Each page document gets ``cat_index`` (its group's
    position in the whole result) and ``cat_label``.
    """
    from django.core.paginator import Paginator
    page = Paginator(_ordered_keys(documents, full_path), per_page).get_page(page_number)
    loaded = {d.pk: d for d in documents.filter(pk__in=[pk for pk, _, _ in page.object_list])}
    out = []
    for pk, index, label in page.object_list:
        d = loaded.get(pk)
        if d is not None:           # None: deleted between the two reads
            d.cat_index, d.cat_label = index, label
            out.append(d)
    return out, page


def _ordered_keys(documents, full_path):
    """[(pk, group index, group label)] for every document, in group order,
    from ``(pk, category_id)`` only."""
    from .models import DocumentCategory
    rows = list(dict.fromkeys(documents.values_list('pk', 'category_id')))  # a tag filter joins: dedup
    cats = {c.pk: c for c in DocumentCategory.objects.filter(
        pk__in={c for _, c in rows if c}).select_related('parent__parent__parent')}
    info = _category_info(full_path)
    keyed = sorted(((info(cats.get(cat_id)), pk) for pk, cat_id in rows),
                   key=lambda kp: kp[0][0])  # stable: keeps the incoming order inside a group
    ordered, index, last_key = [], -1, object()
    for (key, label), pk in keyed:
        if key != last_key:
            index, last_key = index + 1, key
        ordered.append((pk, index, label))
    return ordered


def group_documents_by_category(documents, full_path=True):
    """Return (ordered_documents, groups).

    Each document gets ``cat_index`` (group position) and ``cat_label``.
    ``groups`` is a list of ``{'label', 'category', 'documents'}`` dicts.
    ``full_path=False`` labels a subcategory with its own name only (use
    where the parent's name must not be disclosed).
    """
    info = _category_info(full_path)

    docs = list(documents)
    keyed = [(info(d.category), d) for d in docs]
    keyed.sort(key=lambda kd: kd[0][0])  # stable: keeps incoming order inside a group
    groups = []
    last_key = object()
    for (key, label), d in keyed:
        if key != last_key:
            groups.append({'label': label, 'category': d.category, 'documents': []})
            last_key = key
        d.cat_index = len(groups) - 1
        d.cat_label = label
        groups[-1]['documents'].append(d)
    return [d for _, d in keyed], groups
