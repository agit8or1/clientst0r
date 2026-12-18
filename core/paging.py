"""Read the first rows of an ordered queryset in two steps (153.13).

When a queryset carries expensive per-row expressions (correlated subqueries,
full-text relevance) or joins that only serve the displayed columns
(select_related), the database computes and joins them for every row that
matches the filters before it sorts and cuts the page. `page_by_pk` picks the
page first by primary key — the same filters and ORDER BY, so an expression
is still computed where a filter or the sort needs it, but nothing else and
no select_related join — and then reads only those rows with every column.
"""


def page_by_pk(ordered_qs, limit):
    """The first `limit` rows of `ordered_qs`, in its order. Rows that tie on
    every sort key keep the first query's order (SQL defines none for them).
    A row deleted between the two reads is left out."""
    pks = list(ordered_qs.values_list('pk', flat=True)[:limit])
    if not pks:
        return []
    by_pk = {row.pk: row for row in ordered_qs.order_by().filter(pk__in=pks)}
    return [by_pk[pk] for pk in pks if pk in by_pk]
