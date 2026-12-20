"""Full-text matching for search (113.26).

Search used to match the whole query as one substring of a record's name.
Now every word of the query has to appear somewhere in the record — its
name, a document or knowledge-base body, a ticket subject or description,
an asset's hostname, serial, model or notes — in any order, and each word
also matches its aliases (core.search_aliases).

On SQLite with FTS5 (every supported SQLite build) the words are looked up
in FTS5 indexes kept next to the source tables:

    search_fts_documents  (title, body)            on documents
    search_fts_tickets    (subject, description)   on psa_native_tickets
    search_fts_assets     (name, hostname, serial_number, asset_tag,
                           manufacturer, model, notes)  on assets

They are external-content indexes kept current by triggers, so every write
path (forms, API, imports, queryset.update, raw SQL) updates them.
`ensure_indexes()` runs after every `migrate` (core.apps): Django rebuilds a
table to alter it on SQLite and that drops its triggers, so the triggers are
re-created and the index rebuilt whenever one is missing.

On MariaDB / MySQL (113.30) InnoDB FULLTEXT indexes on the same columns
(core migration 0160) answer the words in boolean mode, `+(word* alias*)` per
word; a word InnoDB does not index (shorter than innodb_ft_min_token_size, a
stopword, a hostname with dots) is matched with icontains, so every word
still has to appear. Inside a transaction (see `backend`) and where an index
is missing or on an SQLite build without FTS5 the same word matching runs as
`icontains` conditions, one per word.

The index only ever *narrows* a queryset that the caller has already scoped
(customer boundaries, role flags, access groups, visibility). It never
returns a row on its own, so it cannot widen what a user can see.

`snippet()` cuts the matching words out of the text for display. Callers
pass only text the user is allowed to read (the customer copy of a document
for customer users, never a vault secret).
"""
from __future__ import annotations

import html as _html
import logging
import re

from django.core.exceptions import ImproperlyConfigured
from django.db import connections
from django.db.models import Q
from django.db.models.expressions import RawSQL

from core.search_aliases import word_variants

logger = logging.getLogger('core')

# name -> (source table, indexed columns)
INDEXES = {
    'documents': ('search_fts_documents', 'documents', ('title', 'body')),
    'tickets': ('search_fts_tickets', 'psa_native_tickets', ('subject', 'description')),
    'assets': ('search_fts_assets', 'assets',
               ('name', 'hostname', 'serial_number', 'asset_tag', 'manufacturer', 'model', 'notes')),
}

# Every name above is interpolated into SQL as an identifier (FTS5 table,
# source table, columns, trigger names); only search words are bound as
# parameters. Refuse anything that is not a plain identifier.
_IDENTIFIER = re.compile(r'^[a-z_][a-z0-9_]*\Z')


def is_identifier(name) -> bool:
    """Whether `name` is a plain lower-case SQL identifier (the INDEXES rule)."""
    return isinstance(name, str) and bool(_IDENTIFIER.match(name))


for _fts, _table, _cols in INDEXES.values():
    if not all(is_identifier(n) for n in (_fts, _table, *_cols)):
        raise ImproperlyConfigured(f'search_fulltext: not a plain SQL identifier in {_fts!r}')

_available: dict[str, bool] = {}

# 113.30: MariaDB / MySQL. InnoDB FULLTEXT indexes on the same columns, made
# by core migration 0160 (MySQL vendors only): per source one index over all
# of the columns above (matching, relevance) and one over the first column
# alone (title, subject, name), because MATCH() must name exactly the columns
# of one FULLTEXT index and the title's score is weighted on its own.
#   name -> (index over all columns, index over the first column)
MYSQL_INDEXES = {
    'documents': ('search_ft_documents', 'search_ft_documents_title'),
    'tickets': ('search_ft_tickets', 'search_ft_tickets_subject'),
    'assets': ('search_ft_assets', 'search_ft_assets_name'),
}
for _names in MYSQL_INDEXES.values():
    if not all(is_identifier(n) for n in _names):
        raise ImproperlyConfigured(f'search_fulltext: not a plain SQL identifier in {_names!r}')


def _trigger_names(fts):
    return (f'{fts}_ai', f'{fts}_ad', f'{fts}_au')


def _has_fts5(cursor):
    try:
        cursor.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')")
        if cursor.fetchone()[0]:
            return True
    except Exception:
        pass
    try:
        cursor.execute('CREATE VIRTUAL TABLE IF NOT EXISTS temp._fts5_probe USING fts5(x)')
        cursor.execute('DROP TABLE IF EXISTS temp._fts5_probe')
        return True
    except Exception:
        return False


def ensure_indexes(using='default', verbosity=0):
    """Create any missing FTS5 index or trigger and rebuild that index.
    Idempotent and cheap when everything is in place. SQLite only."""
    conn = connections[using]
    if conn.vendor != 'sqlite':
        return []
    built = []
    with conn.cursor() as cur:
        if not _has_fts5(cur):
            logger.info('SQLite has no FTS5: search uses the word-by-word fallback')
            return []
        cur.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table', 'trigger')")
        present = {name for name, _type in cur.fetchall()}
        for key, (fts, table, cols) in INDEXES.items():
            if table not in present:
                continue
            if fts in present and all(t in present for t in _trigger_names(fts)):
                continue
            col_list = ', '.join(cols)
            new_vals = ', '.join(f'new.{c}' for c in cols)
            old_vals = ', '.join(f'old.{c}' for c in cols)
            cur.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS {fts} USING fts5({col_list}, content='{table}', "
                f"content_rowid='id', tokenize='unicode61 remove_diacritics 2', prefix='2 3')")
            ai, ad, au = _trigger_names(fts)
            for t in (ai, ad, au):
                cur.execute(f'DROP TRIGGER IF EXISTS {t}')
            cur.execute(f'CREATE TRIGGER {ai} AFTER INSERT ON {table} BEGIN '
                        f'INSERT INTO {fts}(rowid, {col_list}) VALUES (new.id, {new_vals}); END')
            cur.execute(f'CREATE TRIGGER {ad} AFTER DELETE ON {table} BEGIN '
                        f"INSERT INTO {fts}({fts}, rowid, {col_list}) VALUES ('delete', old.id, {old_vals}); END")
            cur.execute(f'CREATE TRIGGER {au} AFTER UPDATE ON {table} BEGIN '
                        f"INSERT INTO {fts}({fts}, rowid, {col_list}) VALUES ('delete', old.id, {old_vals}); "
                        f'INSERT INTO {fts}(rowid, {col_list}) VALUES (new.id, {new_vals}); END')
            cur.execute(f"INSERT INTO {fts}({fts}) VALUES ('rebuild')")
            built.append(key)
    _available.clear()
    if built and verbosity:
        print(f'  Search index built: {", ".join(built)}')
    return built


def rebuild(using='default'):
    """Rebuild every index from its table (management command)."""
    conn = connections[using]
    ensure_indexes(using)
    done = []
    with conn.cursor() as cur:
        for key, (fts, _table, _cols) in INDEXES.items():
            if available(key, using):
                cur.execute(f"INSERT INTO {fts}({fts}) VALUES ('rebuild')")
                done.append(key)
    return done


def _index_exists(key, conn):
    """Whether the full-text index of `key` exists on this database."""
    try:
        with conn.cursor() as cur:
            if conn.vendor == 'sqlite':
                cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=%s", [INDEXES[key][0]])
                return cur.fetchone() is not None
            if conn.vendor == 'mysql':
                cur.execute(
                    'SELECT COUNT(DISTINCT index_name) FROM information_schema.statistics '
                    "WHERE table_schema = DATABASE() AND table_name = %s AND index_type = 'FULLTEXT' "
                    'AND index_name IN (%s, %s)', [INDEXES[key][1], *MYSQL_INDEXES[key]])
                return cur.fetchone()[0] == 2
    except Exception:
        return False
    return False


def backend(key, using='default'):
    """'fts5' (SQLite FTS5 index), 'innodb' (MariaDB/MySQL FULLTEXT) or None
    (word-by-word icontains) for the index `key`.

    Existence is checked once per process. InnoDB applies full-text changes
    at commit, so inside a transaction MATCH does not see rows that
    transaction wrote: within an atomic block (never the case for a search
    request; always the case in a TestCase) InnoDB falls back to icontains,
    which sees them."""
    conn = connections[using]
    if key not in _available:
        _available[key] = _index_exists(key, conn)
    if not _available[key]:
        return None
    if conn.vendor == 'sqlite':
        return 'fts5'
    if conn.vendor == 'mysql' and not conn.in_atomic_block:
        return 'innodb'
    return None


def available(key, using='default'):
    """Whether a full-text index serves `key` here (see `backend`)."""
    return backend(key, using) is not None


def reset_cache():
    _available.clear()
    _innodb_limits.clear()


# ---------------------------------------------------------------------------
# InnoDB (MariaDB / MySQL)
# ---------------------------------------------------------------------------

_innodb_limits: dict[str, object] = {}
# A word InnoDB indexes as one token: letters and digits only (it splits on
# '.', '-', '@', '_' ...). Anything else is matched with icontains.
_INNODB_TOKEN = re.compile(r'[^\W_]+\Z', re.UNICODE)


def innodb_limits(using='default'):
    """(min token size, max token size, stopwords) of the server, read once
    per process. A word InnoDB does not index (too short, too long, a
    stopword) can never match `+word` in boolean mode, so such a word is
    matched with icontains instead."""
    if 'v' in _innodb_limits:
        return _innodb_limits['v']
    lo, hi, stop = 3, 84, frozenset()
    try:
        with connections[using].cursor() as cur:
            cur.execute('SELECT @@innodb_ft_min_token_size, @@innodb_ft_max_token_size, '
                        '@@innodb_ft_enable_stopword, @@innodb_ft_server_stopword_table')
            lo, hi, enabled, table = cur.fetchone()
            if enabled:
                if table:
                    db, _sep, name = str(table).partition('/')
                    if not (is_identifier(db.lower()) and is_identifier(name.lower())):
                        raise ValueError('stopword table name')
                    qn = connections[using].ops.quote_name
                    cur.execute(f'SELECT value FROM {qn(db)}.{qn(name)}')
                else:
                    cur.execute('SELECT value FROM information_schema.INNODB_FT_DEFAULT_STOPWORD')
                stop = frozenset(str(r[0]).casefold() for r in cur.fetchall())
    except Exception:
        # Unknown limits: treat every word as matchable with icontains only.
        lo, hi, stop = 10 ** 6, 0, frozenset()
    _innodb_limits['v'] = (int(lo), int(hi), stop)
    return _innodb_limits['v']


def _innodb_word(v, limits):
    lo, hi, stop = limits
    return bool(_INNODB_TOKEN.match(v)) and lo <= len(v) <= hi and v.casefold() not in stop


def innodb_boolean_terms(query, using='default'):
    """(boolean-mode AGAINST text, word groups left for icontains).

    Each word of the query becomes `+(word* alias* ...)`: the word or one of
    its aliases, prefix-matched (a short alias as a whole word), as on FTS5.
    A group with any variant InnoDB cannot index stays out of the text and
    is returned for icontains, so every word still has to appear."""
    limits = innodb_limits(using)
    terms, rest = [], []
    for variants in word_variants(query):
        if variants and all(_innodb_word(v, limits) for v in variants):
            alts = [v + ('*' if (i == 0 or len(v) >= SHORT_ALIAS) else '') for i, v in enumerate(variants)]
            terms.append('+(' + ' '.join(alts) + ')')
        else:
            rest.append(variants)
    return (' '.join(terms) or None), rest


def innodb_natural_text(query):
    """Natural-language AGAINST text for relevance: the query's words and
    their aliases (single tokens only)."""
    out = []
    for variants in word_variants(query):
        for v in variants:
            for tok in _FTS_TOKEN.findall(v):
                if tok not in out:
                    out.append(tok)
    return ' '.join(out) or None


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

_FTS_TOKEN = re.compile(r'\w+', re.UNICODE)


# Aliases shorter than this match whole words only ("ad" must not find
# "address"); the word the user typed always matches as a word start.
SHORT_ALIAS = 4


def _fts_phrase(text, prefix=True):
    toks = _FTS_TOKEN.findall(text)
    if not toks:
        return None
    return '"' + ' '.join(toks) + '"' + ('*' if prefix else '')


def match_expression(query):
    """FTS5 MATCH text for `query`: every word (or one of its aliases),
    prefix-matched, in any column. None when the query has no words."""
    terms = []
    for variants in word_variants(query):
        alts = [p for p in (_fts_phrase(v, prefix=(i == 0 or len(v) >= SHORT_ALIAS))
                            for i, v in enumerate(variants)) if p]
        if not alts:
            continue
        terms.append(alts[0] if len(alts) == 1 else '(' + ' OR '.join(alts) + ')')
    return ' AND '.join(terms) if terms else None


def words_q(key, query, fields):
    """Q: every word of `query` (or an alias of it) appears in the record.

    FTS5 index `key` when it exists (all of its columns are searched), else
    one `icontains` per word over `fields`. Returns None when the query has
    no words."""
    variants = word_variants(query)
    if not variants:
        return None
    kind = backend(key)
    if kind == 'fts5':
        expr = match_expression(query)
        if not expr:
            return None
        fts = INDEXES[key][0]
        return Q(pk__in=RawSQL(f'SELECT rowid FROM {fts} WHERE {fts} MATCH %s', [expr]))
    cond = Q()
    if kind == 'innodb':
        text, variants = innodb_boolean_terms(query)
        if text:
            from core.search_ranking import MatchAgainst
            cond &= Q(MatchAgainst(INDEXES[key][2], text, boolean=True))
    for alts in variants:
        one = Q()
        for i, v in enumerate(alts):
            for f in fields:
                one |= alias_q(f, v) if i else Q(**{f'{f}__icontains': v})
        cond &= one
    return cond


def alias_q(field, alias):
    """Q: `alias` in `field` — anywhere for a long alias, as a whole word
    start for a short one ("ad" finds "AD sync", not "address")."""
    if len(alias) >= SHORT_ALIAS:
        return Q(**{f'{field}__icontains': alias})
    from core.search_ranking import _word_start_q
    return Q(**{f'{field}__istartswith': alias}) | _word_start_q(field, alias)


# ---------------------------------------------------------------------------
# Snippets
# ---------------------------------------------------------------------------

_TAGS = re.compile(r'<[^>]+>')
_MD = re.compile(r'(^|\s)[#>*\-`|]+\s|[*_`]{1,3}|!?\[([^\]]*)\]\([^)]*\)', re.MULTILINE)
_SPACE = re.compile(r'\s+')
SNIPPET_RADIUS = 70


def plain_text(text):
    """Body text without HTML tags and the common markdown marks."""
    text = _TAGS.sub(' ', text or '')
    text = _html.unescape(text)
    text = _MD.sub(lambda m: (m.group(1) or ' ') if m.group(2) is None else m.group(2), text)
    return _SPACE.sub(' ', text).strip()


def _needle_pattern(query):
    pieces = []
    for alts in word_variants(query):
        for i, a in enumerate(alts):
            if not a:
                continue
            esc = re.escape(a)
            pieces.append((len(a), esc if (i == 0 or len(a) >= SHORT_ALIAS) else rf'\b{esc}\b'))
    if not pieces:
        return None
    pieces.sort(key=lambda p: -p[0])
    return re.compile('|'.join(p for _, p in pieces), re.IGNORECASE)


def snippet(text, query, radius=SNIPPET_RADIUS):
    """[(segment, is_match), ...] around the first word of `query` (or an
    alias of it) found in `text`, or [] when none is. Plain text segments;
    the template escapes them."""
    text = plain_text(text)
    pattern = _needle_pattern(query)
    if not text or pattern is None:
        return []
    first = pattern.search(text)
    if first is None:
        return []
    start = max(0, first.start() - radius)
    end = min(len(text), first.end() + radius)
    if start > 0:
        sp = text.find(' ', start)
        start = sp + 1 if 0 <= sp < first.start() else start
    window = text[start:end]
    parts = []
    if start > 0:
        parts.append(('… ', False))
    pos = 0
    for m in pattern.finditer(window):
        if m.start() > pos:
            parts.append((window[pos:m.start()], False))
        parts.append((m.group(0), True))
        pos = m.end()
    if pos < len(window):
        parts.append((window[pos:], False))
    if end < len(text):
        parts.append((' …', False))
    return parts


def snippet_text(parts):
    return ''.join(p for p, _ in parts)
