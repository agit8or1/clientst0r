"""Search within one customer across its Customer 360 sections (116.27).

The search box on the customer page opens the hidden ``search`` section
(``?tab=search&q=...``). Each searchable record type is one ``Source`` in
this registry; a new section adds its records with one ``register_source``
call in its ``register_<area>.py`` module (the built-in ones are in
``register_search.py``).

Rules every result follows:

* A source belongs to a section, and its rows are searched only when that
  section is visible to this user at this customer (``Section.is_visible``:
  the section's own permission check, memoized on the request). A user who
  cannot see a section gets nothing from it.
* The customer page's own scope (``customer360.access.can_view``) gates the
  whole search; rows are always filtered to this one customer.
* Only plain text fields listed here are searched and shown. A field that
  reaches the vault (passwords, PINs, alarm codes, admin credentials) or is
  named like a secret or an account identifier is refused at registration,
  so vault content is never searched or returned.
* Bounded: one query per source, at most PER_SOURCE + 1 rows each, whatever
  the amount of data; related rows the title needs come by select_related.

Output is plain strings (title, matched field, snippet split around the
match); templates escape them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from django.db.models import Q

from . import access

PER_SOURCE = 8
SNIPPET_BEFORE = 50
SNIPPET_AFTER = 90

# Words that make a field name unsearchable whatever its model says.
_SECRET_TOKENS = {'password', 'passwords', 'secret', 'secrets', 'credential', 'credentials', 'passcode',
                  'pin', 'pins', 'token', 'tokens', 'otp', 'totp', 'key', 'keys'}
_SECRET_NAMES = {'account_number', 'account_id', 'account_ids', 'registrar_account_id', 'dns_account_id',
                 'alarm_codes', 'tenant_id'}
_TEXT_TYPES = ('CharField', 'TextField', 'EmailField', 'SlugField')


def _limits():
    from core.palette import MAX_QUERY, MIN_QUERY
    return MIN_QUERY, MAX_QUERY


@dataclass(frozen=True)
class Source:
    key: str
    section: str
    label: str
    model: object
    fields: tuple
    title: Callable
    url: Callable
    org_field: str = 'organization'
    filters: dict = field(default_factory=dict)
    select_related: tuple = ()
    order_by: tuple = ('pk',)
    labels: dict = field(default_factory=dict)
    seq: int = 0


_SOURCES: dict[str, Source] = {}


def _check_field(model, lookup):
    """The verbose name of text field `lookup` on `model`; ValueError when it
    is not plain text, reaches the vault or is named like a secret."""
    parts = lookup.split('__')
    for part in parts:
        tokens = set(part.lower().split('_'))
        if part.lower() in _SECRET_NAMES or tokens & _SECRET_TOKENS:
            raise ValueError(f'{model.__name__}.{lookup}: secret-like fields are never searched.')
    current = model
    f = None
    for i, part in enumerate(parts):
        f = current._meta.get_field(part)
        related = getattr(f, 'related_model', None)
        if related is not None and related._meta.app_label == 'vault':
            raise ValueError(f'{model.__name__}.{lookup}: vault records are never searched.')
        if i < len(parts) - 1:
            if related is None:
                raise ValueError(f'{model.__name__}.{lookup}: {part} is not a relation.')
            current = related
    if f is None or f.is_relation or type(f).__name__ not in _TEXT_TYPES or getattr(f, 'choices', None):
        raise ValueError(f'{model.__name__}.{lookup}: only plain text fields are searched.')
    return str(f.verbose_name)


def register_source(key, section, label, model, fields, title, url, org_field='organization', filters=None,
                    select_related=(), order_by=('pk',)):
    """Add (or replace, same key) a searchable record type.

    ``title(obj)`` and ``url(obj, org)`` return plain strings; ``fields`` are
    text lookups (``'vendor__name'`` follows a relation, which is then
    fetched with select_related)."""
    fields = tuple(fields)
    if not fields:
        raise ValueError(f'Search source {key!r} has no fields.')
    labels = {lookup: _check_field(model, lookup) for lookup in fields}
    related = set(select_related)
    for lookup in fields:
        parts = lookup.split('__')
        for n in range(1, len(parts)):
            related.add('__'.join(parts[:n]))
    seq = _SOURCES[key].seq if key in _SOURCES else len(_SOURCES)
    source = Source(key=key, section=section, label=str(label), model=model, fields=fields, title=title,
                    url=url, org_field=org_field, filters=dict(filters or {}),
                    select_related=tuple(sorted(related)), order_by=tuple(order_by), labels=labels, seq=seq)
    _SOURCES[key] = source
    return source


def unregister_source(key):
    _SOURCES.pop(key, None)


def all_sources():
    return sorted(_SOURCES.values(), key=lambda s: s.seq)


def searchable_section_keys():
    return {s.section for s in _SOURCES.values()}


# -- helpers for registrations ------------------------------------------------------

def tab_url(org, key, anchor=''):
    from django.urls import reverse
    url = reverse('accounts:organization_detail', args=[org.pk]) + f'?tab={key}'
    return url + (f'#{anchor}' if anchor else '')


def url_for(name, *args):
    from django.urls import reverse
    return reverse(name, args=args)


# -- the search ---------------------------------------------------------------------

def clean_query(raw):
    _min, max_len = _limits()
    return ' '.join(str(raw or '').split())[:max_len]


def _value(obj, lookup):
    for part in lookup.split('__'):
        obj = getattr(obj, part, None)
        if obj is None:
            return ''
    return str(obj)


def _snippet(text, query):
    """(pre, match, post) around the first case-insensitive match in `text`,
    whitespace collapsed; None when it does not contain `query`."""
    text = ' '.join(text.split())
    at = text.lower().find(query.lower())
    if at < 0:
        return None
    end = at + len(query)
    start = max(0, at - SNIPPET_BEFORE)
    stop = min(len(text), end + SNIPPET_AFTER)
    pre = ('…' if start > 0 else '') + text[start:at]
    post = text[end:stop] + ('…' if stop < len(text) else '')
    return pre, text[at:end], post


def _hit(source, obj, query, org):
    for lookup in source.fields:
        parts = _snippet(_value(obj, lookup), query)
        if parts:
            break
    else:
        # The database matched (icontains folds case its own way); show the
        # first non-empty field instead of nothing.
        lookup = next((f for f in source.fields if _value(obj, f)), source.fields[0])
        text = ' '.join(_value(obj, lookup).split())
        parts = (text[:SNIPPET_BEFORE + SNIPPET_AFTER], '', '')
    try:
        url = source.url(obj, org) or ''
    except Exception:  # noqa: BLE001 — a broken link never breaks the search
        url = ''
    return {'kind': source.label, 'title': str(source.title(obj) or source.label), 'url': url,
            'field': source.labels.get(lookup, ''), 'pre': parts[0], 'match': parts[1], 'post': parts[2]}


def _rows(source, org, query):
    cond = Q()
    for lookup in source.fields:
        cond |= Q(**{f'{lookup}__icontains': query})
    qs = source.model._default_manager.filter(**{source.org_field: org}).filter(**source.filters).filter(cond)
    if source.select_related:
        qs = qs.select_related(*source.select_related)
    return list(qs.order_by(*source.order_by)[:PER_SOURCE + 1])


def search(request, org, query):
    """``[{key, title, icon, href, items, more}]`` for `query` at `org`, one
    entry per section with matches, in section order."""
    from .sections import get_section
    query = clean_query(query)
    min_len, _max = _limits()
    if len(query) < min_len or not access.can_view(request, org):
        return []
    groups = {}
    for source in all_sources():
        section = get_section(source.section)
        if section is None or not section.is_visible(request, org):
            continue
        rows = _rows(source, org, query)
        if not rows:
            continue
        group = groups.get(section.key)
        if group is None:
            group = groups[section.key] = {
                'key': section.key, 'title': section.title, 'icon': section.icon,
                'href': tab_url(org, section.key), 'items': [], 'more': False, '_order': (section.order, section.seq)}
        group['more'] = group['more'] or len(rows) > PER_SOURCE
        group['items'].extend(_hit(source, obj, query, org) for obj in rows[:PER_SOURCE])
    return sorted(groups.values(), key=lambda g: g.pop('_order'))


# -- the section ----------------------------------------------------------------------

def section_visible(request, org):
    """The search is offered when the user may open this customer's Customer
    360 records and sees at least one searchable section (their answers are
    memoized, so this repeats no query)."""
    if not access.can_view(request, org):
        return False
    from .sections import get_section
    for key in searchable_section_keys():
        section = get_section(key)
        if section is not None and section.is_visible(request, org):
            return True
    return False


def section_context(request, org):
    raw = request.GET.get('q', '')
    query = clean_query(raw)
    min_len, max_len = _limits()
    groups = search(request, org, query) if len(query) >= min_len else []
    return {'c360_query': query, 'groups': groups, 'too_short': len(query) < min_len,
            'total': sum(len(g['items']) for g in groups), 'min_query': min_len, 'max_query': max_len}

