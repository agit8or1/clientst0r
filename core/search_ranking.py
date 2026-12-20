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

from django.db import NotSupportedError
from django.db.models import Case, F, FloatField, Func, IntegerField, Q, Value, When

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


RELEVANCE_FIELD = '_match_relevance'
# FTS5 column weights for bm25(): the first indexed column (title, subject,
# name) counts this many times a body word.
TITLE_WEIGHT = 10.0
NO_SCORE = 1e9


class Bm25Relevance(Func):
    """bm25() of the outer row in the FTS5 index `fts_key`, as a correlated
    scalar subquery (SQLite only). Built with the expression API rather than
    RawSQL: the identifiers (FTS5 table, the source table's rowid) come only
    from core.search_fulltext.INDEXES — an unknown key is refused — and are
    quoted with the connection's quote_name; the MATCH text is always a bound
    parameter; the outer row is the compiled primary-key column of the
    queryset, so table aliases are respected."""
    output_field = FloatField()
    # 153.13 (OPT-002): the scores of every match come from one MATCH,
    # materialized once per statement and looked up by rowid. The earlier
    # form (CORRELATED_TEMPLATE, still used before SQLite 3.35, which has no
    # MATERIALIZED) ran the MATCH again for every candidate row: 5.1 s
    # against 0.12 s for one search at 100,000 tickets. Same scores: bm25()
    # depends on the index statistics, not on which rows are returned.
    template = ('(WITH m AS MATERIALIZED (SELECT rowid AS id, bm25(%(fts)s, %(weights)s) AS score '
                'FROM %(fts)s WHERE %(fts)s MATCH %%s) '
                'SELECT score FROM m WHERE m.id = %(expressions)s)')
    CORRELATED_TEMPLATE = ('(SELECT bm25(%(fts)s, %(weights)s) FROM %(fts)s '
                           'WHERE %(fts)s MATCH %%s AND %(fts)s.rowid = %(expressions)s)')

    def __init__(self, fts_key, match, ncols):
        from core import search_fulltext as sf
        if fts_key not in sf.INDEXES:
            raise ValueError('unknown full-text index')
        if not isinstance(match, str) or not match:
            raise ValueError('empty MATCH expression')
        super().__init__(F('pk'))
        self.fts_key, self.match = fts_key, match
        self.weights = tuple(float(w) for w in ([TITLE_WEIGHT] + [1.0] * (int(ncols) - 1)))

    def as_sql(self, compiler, connection, **extra_context):
        from core import search_fulltext as sf
        if connection.vendor != 'sqlite':
            raise NotSupportedError('bm25() relevance needs SQLite FTS5')
        fts = sf.INDEXES[self.fts_key][0]
        if not sf.is_identifier(fts):
            raise ValueError('not a plain SQL identifier')
        extra_context['fts'] = connection.ops.quote_name(fts)
        extra_context['weights'] = ', '.join(repr(w) for w in self.weights)
        if connection.Database.sqlite_version_info < (3, 35, 0):
            extra_context['template'] = self.CORRELATED_TEMPLATE
        sql, params = super().as_sql(compiler, connection, **extra_context)
        return sql, (self.match, *params)


class MatchAgainst(Func):
    """`MATCH(col, ...) AGAINST (%s [IN BOOLEAN MODE])` on the outer row
    (MariaDB / MySQL, 113.30). The columns must be exactly those of one
    FULLTEXT index (core.search_fulltext.INDEXES / MYSQL_INDEXES); they are
    compiled as column references of the queryset, so table aliases are
    respected, and the AGAINST text is always a bound parameter. With
    `boolean` the expression is a condition (rows with a non-zero score),
    otherwise the natural-language relevance (higher is better)."""

    def __init__(self, columns, against, boolean=False):
        from core import search_fulltext as sf
        if not columns or not all(sf.is_identifier(c) for c in columns):
            raise ValueError('not a plain SQL identifier')
        if not isinstance(against, str) or not against:
            raise ValueError('empty AGAINST text')
        self.against, self.boolean = against, bool(boolean)
        from django.db.models import BooleanField
        super().__init__(*(F(c) for c in columns),
                         output_field=BooleanField() if boolean else FloatField())

    def as_sql(self, compiler, connection, **extra_context):
        if connection.vendor != 'mysql':
            raise NotSupportedError('MATCH ... AGAINST needs MariaDB/MySQL FULLTEXT indexes')
        if self.boolean:
            # A score, not 0/1: compared so Django's "= True" holds for every match.
            extra_context['template'] = '(MATCH (%(expressions)s) AGAINST (%%s IN BOOLEAN MODE) > 0)'
        else:
            extra_context['template'] = 'MATCH (%(expressions)s) AGAINST (%%s IN NATURAL LANGUAGE MODE)'
        extra_context['arg_joiner'] = ', '
        sql, params = super().as_sql(compiler, connection, **extra_context)
        return sql, (*params, self.against)


def innodb_relevance(cols, query):
    """Lower is better, like bm25(): minus (TITLE_WEIGHT × the title's
    natural-language score + the score over every indexed column). Rows the
    words do not score (matched by prefix or icontains only) get 0 and so
    come after every scored row, as unscored rows do on FTS5."""
    from core import search_fulltext as sf
    text = sf.innodb_natural_text(query)
    if not text:
        return None
    score = (MatchAgainst(cols[:1], text) * Value(TITLE_WEIGHT)) + MatchAgainst(cols, text)
    from django.db.models import ExpressionWrapper
    return ExpressionWrapper(Value(0.0) - score, output_field=FloatField())


def relevance_expression(qs, fts_key, query, field):
    """Lower is better. Inside one tier, how relevant the record is to the
    words of the query (113.30), so body-only matches are no longer simply
    alphabetical:

    * SQLite with the FTS5 index: bm25() of the record for the query's MATCH
      expression, the title column weighted TITLE_WEIGHT times — fewer,
      rarer and title words score better than one common body word. One
      correlated lookup by rowid per matching row, inside the same query
      (no extra round trip, so query counts do not change).
    * MariaDB / MySQL with the FULLTEXT indexes (core migration 0160):
      MATCH ... AGAINST in natural language mode, the title index weighted
      TITLE_WEIGHT times (`innodb_relevance`), in the same query.
    * Elsewhere (SQLite without FTS5, MariaDB without the indexes or inside a
      transaction): how many of the query's words (or an alias of each) the
      title holds, most first.
    """
    from django.db.models.functions import Coalesce

    from core import search_fulltext as sf
    from core.search_aliases import word_variants
    variants = word_variants(query)
    if not variants:
        return None
    kind = sf.backend(fts_key) if fts_key else None
    if kind == 'innodb':
        _fts, table, cols = sf.INDEXES[fts_key]
        if qs.model._meta.db_table != table:
            return None
        return innodb_relevance(cols, query)
    if kind == 'fts5':
        expr = sf.match_expression(query)
        if not expr:
            return None
        _fts, table, cols = sf.INDEXES[fts_key]
        if qs.model._meta.db_table != table:
            return None
        return Coalesce(Bm25Relevance(fts_key, expr, len(cols)), Value(NO_SCORE), output_field=FloatField())
    return _title_hits(variants, field)


def _title_hits(variants, field):
    """Minus the number of the query's words (or an alias of each) `field` holds, first eight words."""
    hits = None
    for alts in variants[:8]:
        cond = Q()
        for i, v in enumerate(alts):
            cond |= Q(**{f'{field}__icontains': v})
        one = Case(When(cond, then=Value(-1)), default=Value(0), output_field=IntegerField())
        hits = one if hits is None else hits + one
    return hits


def ranked(qs, query, field, then=None, aliases=None, fts=None):
    """`qs` ordered best match first on `field`, then — with `fts`, the
    core.search_fulltext index of the model — by relevance to the query's
    words (113.30), then by `then` (default: `field`). An empty query leaves
    `qs` as it is."""
    query = (query or '').strip()
    if qs is None or not query:
        return qs
    order = tuple(then) if then else (field,)
    qs = qs.annotate(**{RANK_FIELD: rank_expression(field, query, aliases)})
    rel = relevance_expression(qs, fts, query, field) if fts else None
    if rel is not None:
        return qs.annotate(**{RELEVANCE_FIELD: rel}).order_by(RANK_FIELD, RELEVANCE_FIELD, *order)
    return qs.order_by(RANK_FIELD, *order)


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
