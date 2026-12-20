"""119.20 Safe predefined transforms for import field mappings (spec 5).

A mapping never contains code: each field names a chain of operations from
the fixed table `OPS` below, each with at most one or two short literal
parameters. There is no expression language, no regular expression typed by
a user (no ReDoS), no template rendering and no attribute access. Unknown
operations, too many steps and oversized parameters are refused when the
mapping is validated (`validate_chain`), before anything runs.

A value is a string or a list of strings (a list comes from `split` or from
a JSON array). A text operation on a list applies to every element; `first`,
`last`, `index` and `join` turn a list back into one string.
"""
from __future__ import annotations

from datetime import datetime, timezone as dt_timezone

from django.core.exceptions import ValidationError

MAX_STEPS = 8
MAX_PARAM = 200
MAX_LIST = 2000          # elements a split may produce (a malformed cell cannot explode)
MAX_VALUE = 4000         # characters a value may grow to (replace / prefix cannot inflate it)
MAX_MAP_PAIRS = 100

DATE_FORMATS = ('%Y-%m-%d', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%SZ',
                '%Y-%m-%dT%H:%M:%S.%fZ', '%d/%m/%Y', '%m/%d/%Y', '%d.%m.%Y', '%Y/%m/%d',
                '%d/%m/%Y %H:%M', '%m/%d/%Y %H:%M', '%m/%d/%Y %I:%M %p', '%d %b %Y', '%b %d, %Y')


def _text(v):
    return v if isinstance(v, str) else ('' if v is None else str(v))


def _each(fn):
    """A text operation applied to a string, or to every element of a list."""
    def run(value, *params):
        if isinstance(value, list):
            return [fn(_text(x), *params)[:MAX_VALUE] for x in value]
        return fn(_text(value), *params)[:MAX_VALUE]
    return run


def _split(value, sep=';'):
    sep = sep or ';'
    if isinstance(value, list):
        out = []
        for x in value:
            out.extend(_text(x).split(sep))
    else:
        out = _text(value).split(sep)
    return [x.strip() for x in out if x.strip()][:MAX_LIST]


def _join(value, sep=', '):
    if isinstance(value, list):
        return (sep or ', ').join(_text(x) for x in value if _text(x))[:MAX_VALUE]
    return _text(value)


def _pick(position):
    def run(value, *_p):
        if not isinstance(value, list):
            return _text(value)
        return _text(value[position]) if value else ''
    return run


def _index(value, n='0'):
    if not isinstance(value, list):
        return _text(value)
    i = int(n)
    return _text(value[i]) if -len(value) <= i < len(value) else ''


def _default(value, fallback=''):
    if isinstance(value, list):
        return value if value else fallback
    return _text(value) if _text(value).strip() else fallback


def _parse_pairs(spec):
    """'a=b; c=d' -> {'a': 'b', 'c': 'd'} (keys case-insensitive)."""
    out = {}
    for part in _text(spec).split(';'):
        if '=' in part:
            k, v = part.split('=', 1)
            if k.strip():
                out[k.strip().casefold()] = v.strip()
    return out


def _map(text, spec):
    table = _parse_pairs(spec)
    return table.get(text.strip().casefold(), text)


def _empty_if(text, spec):
    words = {w.strip().casefold() for w in _text(spec).split(';') if w.strip()}
    return '' if text.strip().casefold() in words else text


def _version(text):
    from ..catalog.normalize import extract_version
    return extract_version(text)[1]


def _without_version(text):
    from ..catalog.normalize import extract_version
    return ' '.join(extract_version(text)[0].split())


def _kb(text):
    from ..catalog.normalize import normalize_update_id
    return normalize_update_id(text) if text.strip() else ''


def _date(text):
    """ISO date-time (UTC) from the fixed formats or epoch seconds; '' when
    the text is not a date (validation reports it)."""
    t = text.strip()
    if not t:
        return ''
    if t.isdigit() and 9 <= len(t) <= 13:      # epoch seconds or milliseconds
        n = int(t) / (1000 if len(t) == 13 else 1)
        try:
            return datetime.fromtimestamp(n, tz=dt_timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return ''
    try:
        dt = datetime.fromisoformat(t.replace('Z', '+00:00'))
    except ValueError:
        dt = None
        for fmt in DATE_FORMATS:
            try:
                dt = datetime.strptime(t, fmt)  # noqa: DTZ007 - zone-less values read as UTC below
                break
            except ValueError:
                continue
    if dt is None:
        return ''
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return dt.astimezone(dt_timezone.utc).isoformat()


def _truncate(text, n='200'):
    return text[:int(n)]


# key -> (label, parameter labels, function). The only operations a mapping may use.
OPS = {
    'trim': ('Trim spaces', (), _each(lambda t: t.strip())),
    'collapse_spaces': ('Collapse repeated spaces', (), _each(lambda t: ' '.join(t.split()))),
    'lower': ('Lower case', (), _each(lambda t: t.lower())),
    'upper': ('Upper case', (), _each(lambda t: t.upper())),
    'replace': ('Replace text', ('find', 'replace with'), _each(lambda t, a='', b='': t.replace(a, b) if a else t)),
    'remove_prefix': ('Remove a prefix', ('prefix',), _each(lambda t, p='': t[len(p):] if p and t.startswith(p) else t)),
    'remove_suffix': ('Remove a suffix', ('suffix',), _each(lambda t, s='': t[:-len(s)] if s and t.endswith(s) else t)),
    'split': ('Split into a list', ('separator (default ;)',), _split),
    'join': ('Join a list', ('separator (default , )',), _join),
    'first': ('First list item', (), _pick(0)),
    'last': ('Last list item', (), _pick(-1)),
    'index': ('List item number (0 = first)', ('number',), _index),
    'default': ('Value when empty', ('value',), _default),
    'empty_if': ('Treat as empty', ('values separated by ;',), _each(_empty_if)),
    'map': ('Map values', ('pairs: from=to; from=to',), _each(_map)),
    'truncate': ('Keep the first characters', ('length (1-500)',), _each(_truncate)),
    'extract_version': ('Keep only the version number', (), _each(_version)),
    'remove_version': ('Remove the version number', (), _each(_without_version)),
    'update_id': ('Normalize an update id (KB)', (), _each(_kb)),
    'date': ('Parse a date', (), _each(_date)),
}

CHOICES = tuple((k, v[0]) for k, v in OPS.items())


def validate_chain(chain):
    """The cleaned list of {'op', 'args'} or ValidationError. Parameters are
    literal text, checked for length; numeric ones must be numbers."""
    if chain in (None, ''):
        return []
    if not isinstance(chain, list):
        raise ValidationError('Transforms must be a list.')
    if len(chain) > MAX_STEPS:
        raise ValidationError(f'At most {MAX_STEPS} transforms per field.')
    out = []
    for step in chain:
        if not isinstance(step, dict):
            raise ValidationError('Each transform is an operation name with its parameters.')
        op = step.get('op')
        if op not in OPS:
            raise ValidationError(f'Unknown transform "{str(op)[:40]}". Choose one of the listed operations.')
        args = step.get('args') or []
        if not isinstance(args, list) or len(args) > len(OPS[op][1]) or \
                any(not isinstance(a, str) or len(a) > MAX_PARAM for a in args):
            raise ValidationError(f'Transform "{op}": invalid parameters.')
        if op == 'index' and args and not args[0].lstrip('-').isdigit():
            raise ValidationError('Transform "index": the parameter must be a whole number.')
        if op == 'truncate' and args and not (args[0].isdigit() and 1 <= int(args[0]) <= 500):
            raise ValidationError('Transform "truncate": a length from 1 to 500.')
        if op == 'map' and args and len(_parse_pairs(args[0])) > MAX_MAP_PAIRS:
            raise ValidationError(f'Transform "map": at most {MAX_MAP_PAIRS} pairs.')
        out.append({'op': op, 'args': [a for a in args]} if args else {'op': op})
    return out


def apply_chain(value, chain):
    """Run a validated chain over one value (string or list of strings)."""
    for step in chain or ():
        fn = OPS[step['op']][2]
        value = fn(value, *step.get('args', ()))
    return value
