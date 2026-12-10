"""Search ranking (113.11): the best matches first in the command palette and
on the search page.

Every result group used to be ordered alphabetically, so typing "Apex" listed
"Capex Holdings" before "Apex". `ranked()` orders a queryset that is already
filtered and scoped (it never widens it) by how well one display field matches
the query:

  0  the field is the query (case-insensitive)
  1  the field starts with the query
  2  a word inside the field starts with the query
  3  the query appears anywhere in the field
  4  the row matched on another field only (serial number, body, e-mail ...)

113.25: an alias of the whole query (core.search_aliases: "fw" for
"firewall") ranks like a near match — its exact name in tier 1, a name or
word starting with it in tier 2, anywhere in tier 3 — after the query's own
exact match.

Ties keep the group's previous order (`then`), so equally good matches still
read alphabetically or newest first, as before.
"""
from __future__ import annotations

from django.db.models import Case, IntegerField, Q, Value, When

RANK_FIELD = '_match_rank'


def _word_start_q(field, query):
    # Space, hyphen, dot, slash and underscore separate words in names,
    # hostnames and titles.
    q = Q()
    for sep in (' ', '-', '.', '/', '_', '('):
        q |= Q(**{f'{field}__icontains': f'{sep}{query}'})
    return q


def rank_expression(field, query, aliases=None):
    if aliases is None:
        from core.search_aliases import whole_query_aliases
        aliases = whole_query_aliases(query)
    whens = [
        When(**{f'{field}__iexact': query}, then=Value(0)),
        When(**{f'{field}__istartswith': query}, then=Value(1)),
        When(_word_start_q(field, query), then=Value(2)),
        When(**{f'{field}__icontains': query}, then=Value(3)),
    ]
    alias_exact = Q()
    alias_start = Q()
    alias_any = Q()
    for a in aliases:
        alias_exact |= Q(**{f'{field}__iexact': a})
        alias_start |= Q(**{f'{field}__istartswith': a}) | _word_start_q(field, a)
        if len(a) >= 4:
            alias_any |= Q(**{f'{field}__icontains': a})
    if aliases:
        if not alias_any:
            alias_any = Q(pk__in=[])
        # Ordered after the query's own exact match; When is first-match.
        whens.insert(1, When(alias_exact, then=Value(1)))
        whens.insert(3, When(alias_start, then=Value(2)))
        whens.append(When(alias_any, then=Value(3)))
    return Case(*whens, default=Value(4), output_field=IntegerField())


def ranked(qs, query, field, then=None, aliases=None):
    """`qs` ordered best match first on `field`, then by `then` (default:
    `field`). An empty query leaves `qs` as it is."""
    query = (query or '').strip()
    if qs is None or not query:
        return qs
    order = tuple(then) if then else (field,)
    return qs.annotate(**{RANK_FIELD: rank_expression(field, query, aliases)}).order_by(RANK_FIELD, *order)


def rank_key(text, query):
    """The same tiers for a value already in Python (palette page matches)."""
    t = (text or '').casefold()
    q = (query or '').strip().casefold()
    if not q:
        return 4
    if t == q:
        return 0
    if t.startswith(q):
        return 1
    if any(f'{sep}{q}' in t for sep in (' ', '-', '.', '/', '_', '(')):
        return 2
    if q in t:
        return 3
    return 4
