"""119.3 Version comparison (spec section 7; owner decision 1: no new
dependency, our own comparator). Pure functions: no Django, no database.

Schemes (models.catalog.VERSION_SCHEMES, chosen per product):

* ``generic``       numeric and word tokens; the 118.25 comparator, kept
                    exactly (2.0rc1 < 2.0 = 2.0.0);
* ``dotted``        dotted numeric with any number of parts (1.2.10 > 1.2.9);
* ``semver``        MAJOR.MINOR.PATCH[-pre][+build] (missing parts are 0;
                    build metadata is ignored; 1.0.0-rc.1 < 1.0.0);
* ``pep440``        Python versions (the already installed ``packaging``);
* ``rpm``           [epoch:]version[-release] with rpmvercmp (~ before
                    everything, ^ after the base; a missing release matches
                    any release, as rpm does for requirements);
* ``debian``        [epoch:]upstream[-revision] with dpkg ordering;
* ``windows_build`` major.minor.build.revision (10.0.19045.4529); the same
                    build with one revision missing cannot be ordered, so the
                    result is unknown, never "not affected";
* ``vendor``        a vendor scheme named per product (``VENDOR_SCHEMES``):
                    FortiOS, Cisco IOS, Junos, PAN-OS.

Range expressions (everything 118.25 ``intel.version_affected`` accepts, and
more):

* ``*``                          every version;
* ``>=2.0, <2.17.1``             all constraints of a part (comma = and);
* ``<1.0; =1.9`` / ``a || b``    a list of parts (any part = affected);
* ``2.4``, ``2.4.*``, ``2.4.x``  that version and its sub-versions;
* ``1.2 - 1.5``                  inclusive range (spaces around the dash);
* operators ``< <= > >= = == !=``;
* a Python list of such strings, or structured ranges (``AdvisoryAffected``
  JSON): ``{"introduced": "1.0", "fixed": "1.5"}``, ``last_affected``,
  ``limit``, ``version`` (exact), or ``{"events": [...]}`` in the OSV order;
  a ``scheme`` key in a structured range overrides the product scheme.

``evaluate`` returns a ``Verdict``: ``affected``, ``not_affected`` or
``unknown`` with a reason. An unreadable version or range is ``unknown``,
never "not affected". A fixed-build list (backported fixes) overrides the
range: a version at or above a listed build of the same release stream is not
affected. For a product whose vendor backports fixes, a range verdict of
"affected" without a fixed-build list is only ``unknown``.

    parse(text, scheme='generic', vendor_scheme='') -> Version | None
    compare(a, b, scheme='generic', vendor_scheme='') -> -1 | 0 | 1 | None
    evaluate(version, ranges, *, fixed='', fixed_builds=(), scheme='generic',
             vendor_scheme='', backports=False) -> Verdict
    is_affected(...) -> True | False | None      (same arguments)
    validate_ranges(ranges, scheme='generic', vendor_scheme='')  (RangeError)
"""
from __future__ import annotations

import re
from dataclasses import dataclass

AFFECTED, NOT_AFFECTED, UNKNOWN = 'affected', 'not_affected', 'unknown'
SCHEMES = ('generic', 'semver', 'dotted', 'pep440', 'rpm', 'debian', 'windows_build', 'vendor')
VENDOR_SCHEMES = (
    ('fortios', 'Fortinet FortiOS (7.2.5 build 1517)'),
    ('cisco_ios', 'Cisco IOS (15.2(4)M7) and IOS XE (17.9.4a)'),
    ('junos', 'Juniper Junos OS (21.4R3-S5)'),
    ('panos', 'Palo Alto Networks PAN-OS (10.2.4-h4)'),
)
VENDOR_SCHEME_KEYS = frozenset(k for k, _l in VENDOR_SCHEMES)
MAX_VERSION_LENGTH = 120


class RangeError(ValueError):
    """A range expression or one of its versions cannot be read."""


@dataclass(frozen=True)
class Version:
    scheme: str
    raw: str
    key: object          # scheme-specific comparison key
    parts: tuple = ()    # components for "that version and its sub-versions"
    given: int = 0       # number of components written

    def __str__(self):
        return self.raw


@dataclass(frozen=True)
class Verdict:
    state: str
    reason: str

    @property
    def affected(self):
        """True / False / None (unknown), like 118.25 ``version_affected``."""
        return {AFFECTED: True, NOT_AFFECTED: False}.get(self.state)


def _sign(n):
    return (n > 0) - (n < 0)


def _pad_cmp(a, b, pad):
    n = max(len(a), len(b))
    a = tuple(a) + (pad,) * (n - len(a))
    b = tuple(b) + (pad,) * (n - len(b))
    return (a > b) - (a < b)


# --- generic (118.25) -----------------------------------------------------------------------------------------

_TOKEN = re.compile(r'\d+|[a-z]+')
_GPAD = (1, 0, '')


def _gtokens(text):
    return tuple((1, int(t), '') if t.isdigit() else (0, 0, t) for t in _TOKEN.findall(text.lower()))


def _parse_generic(text):
    raw = _gtokens(text)
    if not raw:
        return None
    trimmed = list(raw)
    while trimmed and trimmed[-1] == _GPAD:
        trimmed.pop()
    return Version('generic', text, tuple(trimmed), raw, len(raw))


def _cmp_generic(a, b):
    return _pad_cmp(a.key, b.key, _GPAD)


# --- dotted -----------------------------------------------------------------------------------------------------

_DOTTED = re.compile(r'^v?(\d+(?:\.\d+)*)$', re.I)


def _parse_dotted(text):
    m = _DOTTED.match(text)
    if not m:
        return None
    parts = tuple(int(p) for p in m.group(1).split('.'))
    return Version('dotted', text, parts, parts, len(parts))


def _cmp_ints(a, b):
    return _pad_cmp(a.key, b.key, 0)


# --- semver -----------------------------------------------------------------------------------------------------

_SEMVER = re.compile(r'^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$', re.I)


def _parse_semver(text):
    m = _SEMVER.match(text)
    if not m:
        return None
    core = tuple(int(g) if g is not None else 0 for g in m.groups()[:3])
    given = sum(g is not None for g in m.groups()[:3])
    pre = tuple(m.group(4).split('.')) if m.group(4) else None
    if pre is not None and any(not p for p in pre):
        return None
    return Version('semver', text, (core, pre), core, given if pre is None else 4)


def _pre_cmp(a, b):
    if a == b:
        return 0
    if a is None:
        return 1      # a release ranks above its pre-releases
    if b is None:
        return -1
    for x, y in zip(a, b):
        if x == y:
            continue
        xd, yd = x.isdigit(), y.isdigit()
        if xd and yd:
            return _sign(int(x) - int(y))
        if xd != yd:
            return -1 if xd else 1   # numeric identifiers rank below alphanumeric ones
        return -1 if x < y else 1
    return _sign(len(a) - len(b))


def _cmp_semver(a, b):
    c = (a.key[0] > b.key[0]) - (a.key[0] < b.key[0])
    return c or _pre_cmp(a.key[1], b.key[1])


# --- PEP 440 ----------------------------------------------------------------------------------------------------

def _parse_pep440(text):
    try:
        from packaging.version import InvalidVersion
        from packaging.version import Version as _PV
    except ImportError:  # pragma: no cover - packaging is a pinned requirement
        return None
    try:
        v = _PV(text)
    except InvalidVersion:
        return None
    exact = v.pre is not None or v.post is not None or v.dev is not None or v.local is not None
    return Version('pep440', text, v, (v.epoch,) + tuple(v.release), 99 if exact else 1 + len(v.release))


def _cmp_pep440(a, b):
    return (a.key > b.key) - (a.key < b.key)


# --- rpm --------------------------------------------------------------------------------------------------------

_RPM = re.compile(r'^(?:(\d+):)?([A-Za-z0-9._+~^]+)(?:-([A-Za-z0-9._+~^]+))?$')


def rpmvercmp(a, b):
    """rpm's segment comparison of two version (or release) strings."""
    if a == b:
        return 0
    i = j = 0
    la, lb = len(a), len(b)
    while i < la or j < lb:
        while i < la and not a[i].isalnum() and a[i] not in '~^':
            i += 1
        while j < lb and not b[j].isalnum() and b[j] not in '~^':
            j += 1
        if (i < la and a[i] == '~') or (j < lb and b[j] == '~'):
            if not (i < la and a[i] == '~'):
                return 1
            if not (j < lb and b[j] == '~'):
                return -1
            i, j = i + 1, j + 1
            continue
        if (i < la and a[i] == '^') or (j < lb and b[j] == '^'):
            if i >= la:
                return -1
            if j >= lb:
                return 1
            if a[i] != '^':
                return 1
            if b[j] != '^':
                return -1
            i, j = i + 1, j + 1
            continue
        if not (i < la and j < lb):
            break
        si, sj = i, j
        if a[i].isdigit():
            while i < la and a[i].isdigit():
                i += 1
            while j < lb and b[j].isdigit():
                j += 1
            if sj == j:
                return 1      # numeric segment is newer than an alphabetic one
            x, y = a[si:i].lstrip('0'), b[sj:j].lstrip('0')
            if len(x) != len(y):
                return 1 if len(x) > len(y) else -1
        else:
            while i < la and a[i].isalpha():
                i += 1
            while j < lb and b[j].isalpha():
                j += 1
            if sj == j:
                return -1
            x, y = a[si:i], b[sj:j]
        if x != y:
            return 1 if x > y else -1
    if i >= la and j >= lb:
        return 0
    return -1 if i >= la else 1


def _parse_rpm(text):
    m = _RPM.match(text)
    if not m or not any(ch.isalnum() for ch in m.group(2)):
        return None
    epoch = int(m.group(1) or 0)
    ver, rel = m.group(2), m.group(3)
    comps = tuple(ver.split('.'))
    return Version('rpm', text, (epoch, ver, rel), comps, 99 if rel else len(comps))


def _cmp_rpm(a, b):
    (ea, va, ra), (eb, vb, rb) = a.key, b.key
    if ea != eb:
        return 1 if ea > eb else -1
    c = rpmvercmp(va, vb)
    if c or ra is None or rb is None:
        return c
    return rpmvercmp(ra, rb)


# --- debian -----------------------------------------------------------------------------------------------------

_DEB = re.compile(r'^(?:(\d+):)?([A-Za-z0-9.+~:-]+?)(?:-([A-Za-z0-9.+~]+))?$')


def _deb_order(c):
    if c.isdigit():
        return 0
    if c.isalpha():
        return ord(c)
    if c == '~':
        return -1
    return ord(c) + 256


def verrevcmp(a, b):
    """dpkg's comparison of two upstream versions (or revisions)."""
    i = j = 0
    la, lb = len(a), len(b)
    while i < la or j < lb:
        first_diff = 0
        while (i < la and not a[i].isdigit()) or (j < lb and not b[j].isdigit()):
            ac = _deb_order(a[i]) if i < la else 0
            bc = _deb_order(b[j]) if j < lb else 0
            if ac != bc:
                return _sign(ac - bc)
            i, j = i + 1, j + 1
        while i < la and a[i] == '0':
            i += 1
        while j < lb and b[j] == '0':
            j += 1
        while i < la and a[i].isdigit() and j < lb and b[j].isdigit():
            if not first_diff:
                first_diff = ord(a[i]) - ord(b[j])
            i, j = i + 1, j + 1
        if i < la and a[i].isdigit():
            return 1
        if j < lb and b[j].isdigit():
            return -1
        if first_diff:
            return _sign(first_diff)
    return 0


def _parse_debian(text):
    m = _DEB.match(text)
    if not m or not m.group(2) or not m.group(2)[0].isdigit():
        return None
    epoch = int(m.group(1) or 0)
    up, rev = m.group(2), m.group(3) or ''
    comps = tuple(up.split('.'))
    return Version('debian', text, (epoch, up, rev), comps, 99 if rev else len(comps))


def _cmp_debian(a, b):
    (ea, ua, ra), (eb, ub, rb) = a.key, b.key
    if ea != eb:
        return 1 if ea > eb else -1
    return verrevcmp(ua, ub) or verrevcmp(ra, rb)


# --- windows build ----------------------------------------------------------------------------------------------

_WIN = re.compile(r'^(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?$')


def _parse_windows(text):
    m = _WIN.match(text)
    if not m:
        return None
    g = m.groups()
    given = sum(x is not None for x in g)
    key = (int(g[0]), int(g[1]), int(g[2] or 0), int(g[3]) if g[3] is not None else None)
    parts = tuple(int(x) for x in g if x is not None)
    return Version('windows_build', text, key, parts, given)


def _cmp_windows(a, b):
    c = (a.key[:3] > b.key[:3]) - (a.key[:3] < b.key[:3])
    if c:
        return c
    ra, rb = a.key[3], b.key[3]
    if ra is None and rb is None:
        return 0
    if ra is None or rb is None:
        if a.given >= 3 and b.given >= 3:
            return None   # same build, one revision unknown: cannot be ordered
        return 0
    return _sign(ra - rb)


# --- vendor schemes ---------------------------------------------------------------------------------------------

_FORTIOS = re.compile(r'^v?(\d+)\.(\d+)(?:\.(\d+))?(?:[\s,_-]*build\s*0*(\d+))?(?:\s*\([^)]*\))?$', re.I)
_IOS = re.compile(r'^(\d+)\.(\d+)\((\d+)([a-z]?)\)([a-z]*)(\d*)$', re.I)
_IOSXE = re.compile(r'^(\d+)\.(\d+)(?:\.(\d+)([a-z]?))?$', re.I)
_JUNOS = re.compile(r'^(\d+)\.(\d+)([a-z])(\d+)(?:-s(\d+))?(?:\.(\d+))?$', re.I)
_PANOS = re.compile(r'^(\d+)\.(\d+)(?:\.(\d+))?(?:-h(\d+))?$', re.I)


def _parse_fortios(text):
    m = _FORTIOS.match(text)
    if not m:
        return None
    g = m.groups()
    core = (int(g[0]), int(g[1]), int(g[2] or 0))
    given = 2 + (g[2] is not None)
    return Version('fortios', text, (core, int(g[3]) if g[3] else None), core[:given], given)


def _cmp_fortios(a, b):
    c = (a.key[0] > b.key[0]) - (a.key[0] < b.key[0])
    if c or a.key[1] is None or b.key[1] is None:
        return c
    return _sign(a.key[1] - b.key[1])


def _parse_cisco_ios(text):
    m = _IOS.match(text)
    if m:
        g = m.groups()
        key = (int(g[0]), int(g[1]), g[4].upper(), int(g[2]), g[3].lower(), int(g[5] or 0))
        return Version('cisco_ios', text, key, (int(g[0]), int(g[1]), int(g[2])), 99)
    m = _IOSXE.match(text)
    if not m:
        return None
    g = m.groups()
    key = (int(g[0]), int(g[1]), '.', int(g[2] or 0), (g[3] or '').lower(), 0)
    given = 2 + (g[2] is not None)
    return Version('cisco_ios', text, key, (int(g[0]), int(g[1]), int(g[2] or 0))[:given], given)


def _cmp_cisco_ios(a, b):
    if a.key[:2] != b.key[:2]:
        return 1 if a.key[:2] > b.key[:2] else -1
    if a.key[2] != b.key[2]:
        return None   # different release trains of one major release are not ordered
    return (a.key[3:] > b.key[3:]) - (a.key[3:] < b.key[3:])


def _parse_junos(text):
    m = _JUNOS.match(text)
    if not m:
        return None
    g = m.groups()
    key = (int(g[0]), int(g[1]), g[2].upper(), int(g[3]), int(g[4] or 0), int(g[5] or 0))
    return Version('junos', text, key, (int(g[0]), int(g[1])), 99)


def _cmp_junos(a, b):
    if a.key[:2] != b.key[:2]:
        return 1 if a.key[:2] > b.key[:2] else -1
    if a.key[2] != b.key[2]:
        return None   # R / X / F trains are not ordered against each other
    return (a.key[3:] > b.key[3:]) - (a.key[3:] < b.key[3:])


def _parse_panos(text):
    m = _PANOS.match(text)
    if not m:
        return None
    g = m.groups()
    core = (int(g[0]), int(g[1]), int(g[2] or 0))
    given = 99 if g[3] else 2 + (g[2] is not None)
    return Version('panos', text, core + (int(g[3] or 0),), core[:min(given, 3)], given)


_SCHEME_FUNCS = {
    'generic': (_parse_generic, _cmp_generic),
    'dotted': (_parse_dotted, _cmp_ints),
    'semver': (_parse_semver, _cmp_semver),
    'pep440': (_parse_pep440, _cmp_pep440),
    'rpm': (_parse_rpm, _cmp_rpm),
    'debian': (_parse_debian, _cmp_debian),
    'windows_build': (_parse_windows, _cmp_windows),
    'fortios': (_parse_fortios, _cmp_fortios),
    'cisco_ios': (_parse_cisco_ios, _cmp_cisco_ios),
    'junos': (_parse_junos, _cmp_junos),
    'panos': (_parse_panos, _cmp_ints),
}


def _funcs(scheme, vendor_scheme=''):
    if scheme == 'vendor':
        scheme = vendor_scheme if vendor_scheme in VENDOR_SCHEME_KEYS else 'generic'
    return _SCHEME_FUNCS.get(scheme) or _SCHEME_FUNCS['generic']


def parse(text, scheme='generic', vendor_scheme=''):
    """The parsed version, or None when it cannot be read under `scheme`."""
    text = (str(text) if text is not None else '').strip()
    if not text or len(text) > MAX_VERSION_LENGTH:
        return None
    return _funcs(scheme, vendor_scheme)[0](text)


def _compare_parsed(a, b):
    if a is None or b is None or a.scheme != b.scheme:
        return None
    return _SCHEME_FUNCS[a.scheme][1](a, b)


def compare(a, b, scheme='generic', vendor_scheme=''):
    """-1 / 0 / 1, or None when either side cannot be read or the two cannot
    be ordered (e.g. the same Windows build with one revision unknown)."""
    return _compare_parsed(parse(a, scheme, vendor_scheme), parse(b, scheme, vendor_scheme))


def _prefix(have, want):
    """`have` is `want` or one of its sub-versions; None when unknown."""
    if have is None or want is None or have.scheme != want.scheme:
        return None
    if have.scheme == 'generic':
        h = have.parts + (_GPAD,) * max(0, len(want.parts) - len(have.parts))
        return h[:len(want.parts)] == want.parts
    if have.scheme in ('rpm', 'debian'):
        if want.given == 99:
            return _compare_parsed(have, want) == 0
        if have.key[0] != want.key[0]:
            return False
        return have.parts[:len(want.parts)] == want.parts
    if want.given == 99:
        c = _compare_parsed(have, want)
        return None if c is None else c == 0
    n = want.given
    pad = '0' if have.parts and isinstance(have.parts[0], str) else 0
    h = tuple(have.parts) + (pad,) * max(0, n - len(have.parts))
    return h[:n] == tuple(want.parts)[:n]


def _same_stream(have, fixed):
    """`have` belongs to the release stream `fixed` was published for (a
    backported fix): same epoch and upstream version for rpm / debian, else
    the same leading components (all but the last written one)."""
    if have.scheme in ('rpm', 'debian'):
        return have.key[0] == fixed.key[0] and have.key[1] == fixed.key[1]
    n = len(fixed.parts) - 1
    if n < 1:
        return False
    h = tuple(have.parts) + (0,) * max(0, n - len(have.parts))
    return h[:n] == tuple(fixed.parts)[:n]


# --- ranges -----------------------------------------------------------------------------------------------------

_OP = re.compile(r'^\s*(<=|>=|==|!=|<|>|=)?\s*(.+?)\s*$')
_WILDCARD = re.compile(r'^(.+?)\.(?:\*|x|X)$')
_HYPHEN = re.compile(r'^\s*(\S+)\s+-\s+(\S+)\s*$')
_OPS = {'<': lambda c: c < 0, '<=': lambda c: c <= 0, '>': lambda c: c > 0, '>=': lambda c: c >= 0,
        '=': lambda c: c == 0, '==': lambda c: c == 0, '!=': lambda c: c != 0}


def _constraint(text, scheme, vendor_scheme):
    """(op, Version) of one constraint; op None = the version and its sub-versions."""
    hy = _HYPHEN.match(text)
    if hy:
        return [_constraint('>=' + hy.group(1), scheme, vendor_scheme),
                _constraint('<=' + hy.group(2), scheme, vendor_scheme)]
    m = _OP.match(text)
    if not m or not m.group(2):
        raise RangeError(f'Cannot read the version constraint "{text.strip()}".')
    op, ver = m.group(1), m.group(2)
    wild = _WILDCARD.match(ver)
    if wild:
        if op not in (None, '=', '=='):
            raise RangeError(f'A wildcard needs no operator: "{text.strip()}".')
        op, ver = None, wild.group(1)
    v = parse(ver, scheme, vendor_scheme)
    if v is None:
        raise RangeError(f'Cannot read the version "{ver}" in "{text.strip()}".')
    if op is None and scheme in ('generic', 'pep440') and v.given == 0:  # pragma: no cover - defensive
        raise RangeError(f'Cannot read the version constraint "{text.strip()}".')
    return (op, v)


def _flatten(items):
    for it in items:
        if isinstance(it, list):
            yield from it
        else:
            yield it


def _string_parts(text, scheme, vendor_scheme):
    parts = []
    for part in re.split(r';|\|\|', text):
        cons = [c for c in part.split(',') if c.strip()]
        if cons:
            parts.append(list(_flatten(_constraint(c, scheme, vendor_scheme) for c in cons)))
    return parts


def _structured_parts(rng, scheme, vendor_scheme):
    scheme = rng.get('scheme') or scheme
    if scheme not in SCHEMES and scheme not in VENDOR_SCHEME_KEYS:
        raise RangeError(f'Unknown version scheme "{scheme}".')
    if scheme in VENDOR_SCHEME_KEYS:
        scheme, vendor_scheme = 'vendor', scheme

    def c(op, value):
        return _constraint(f'{op}{value}', scheme, vendor_scheme)

    if 'events' in rng:
        parts, lower = [], None
        for ev in rng.get('events') or []:
            if not isinstance(ev, dict) or len(ev) != 1:
                raise RangeError('Each range event names one of introduced, fixed, last_affected or limit.')
            (k, v), = ev.items()
            if k == 'introduced':
                lower = None if str(v).strip() in ('0', '') else c('>=', v)
                parts.append([lower] if lower else [])
            elif k in ('fixed', 'limit', 'last_affected'):
                if not parts:
                    parts.append([])
                parts[-1].append(c('<=' if k == 'last_affected' else '<', v))
                lower = None
            else:
                raise RangeError(f'Unknown range event "{k}".')
        return [p if p else [('*', None)] for p in parts]
    cons = []
    if 'version' in rng:
        cons.append(c('=', rng['version']))
    intro = rng.get('introduced')
    if intro not in (None, '', '0', 0):
        cons.append(c('>=', intro))
    for k, op in (('fixed', '<'), ('limit', '<'), ('last_affected', '<=')):
        if rng.get(k) not in (None, ''):
            cons.append(c(op, rng[k]))
    unknown = set(rng) - {'version', 'introduced', 'fixed', 'limit', 'last_affected', 'scheme'}
    if unknown:
        raise RangeError(f'Unknown range keys: {", ".join(sorted(unknown))}.')
    return [cons or [('*', None)]]


def parse_ranges(ranges, scheme='generic', vendor_scheme=''):
    """'*' (every version), [] (no range information) or a list of parts,
    each a list of (op, Version) constraints. RangeError when unreadable."""
    if ranges is None:
        return []
    if isinstance(ranges, str):
        text = ranges.strip()
        if text == '*':
            return '*'
        return _string_parts(text, scheme, vendor_scheme) if text else []
    if isinstance(ranges, dict):
        ranges = [ranges]
    if not isinstance(ranges, (list, tuple)):
        raise RangeError('Version ranges must be text, a list or structured ranges.')
    parts = []
    for item in ranges:
        if isinstance(item, str):
            sub = parse_ranges(item, scheme, vendor_scheme)
            if sub == '*':
                return '*'
            parts.extend(sub)
        elif isinstance(item, dict):
            parts.extend(_structured_parts(item, scheme, vendor_scheme))
        else:
            raise RangeError('Version ranges must be text, a list or structured ranges.')
    if any(p == [('*', None)] for p in parts):
        return '*'
    return parts


def validate_ranges(ranges, scheme='generic', vendor_scheme=''):
    """RangeError (a ValueError) with a readable message when unreadable."""
    parse_ranges(ranges, scheme, vendor_scheme)


def _check(have, op, want):
    """True / False / None for one constraint (versions in the same scheme)."""
    if have.scheme != want.scheme:
        return None
    if op is None:
        return _prefix(have, want)
    c = _compare_parsed(have, want)
    return None if c is None else _OPS[op](c)


def _reparse(version_text, v, want):
    """`version_text` in the constraint's scheme (structured ranges may name
    their own scheme)."""
    if want is None or v is None or want.scheme == v.scheme:
        return v
    scheme = want.scheme
    if scheme in VENDOR_SCHEME_KEYS:
        return parse(version_text, 'vendor', scheme)
    return parse(version_text, scheme)


def evaluate(version, ranges='', *, fixed='', fixed_builds=(), scheme='generic', vendor_scheme='',
             backports=False):
    """The verdict of `version` against an advisory's ranges, fixed version
    and fixed-build list (backports). Never "not affected" when unsure."""
    fixed_builds = [b for b in (fixed_builds or ()) if str(b or '').strip()]
    try:
        parts = parse_ranges(ranges, scheme, vendor_scheme)
    except RangeError as exc:
        return Verdict(UNKNOWN, f'The affected range cannot be read: {exc}')
    vtext = (str(version) if version is not None else '').strip()
    v = parse(vtext, scheme, vendor_scheme)
    if v is not None:
        for fb in fixed_builds:
            f = parse(fb, scheme, vendor_scheme)
            if f is None:
                continue
            c = _compare_parsed(v, f)
            if c is not None and c >= 0 and _same_stream(v, f):
                return Verdict(NOT_AFFECTED, f'Version {vtext} includes the fixed build {fb} (backported fix).')
    if parts == '*':
        return Verdict(AFFECTED, 'Every version is affected.')
    if not vtext:
        return Verdict(UNKNOWN, 'No version is recorded.')
    if v is None:
        return Verdict(UNKNOWN, f'The version "{vtext[:60]}" cannot be read as {scheme}.')
    verdict = None
    if parts:
        unknown = False
        for part in parts:
            results = [_check(_reparse(vtext, v, want), op, want) if want is not None else None
                       for op, want in part]
            if any(r is False for r in results):
                continue
            if any(r is None for r in results):
                unknown = True
                continue
            verdict = Verdict(AFFECTED, f'Version {vtext} is inside the affected range.')
            break
        if verdict is None:
            if unknown:
                return Verdict(UNKNOWN, f'Version {vtext} cannot be ordered against the affected range.')
            return Verdict(NOT_AFFECTED, f'Version {vtext} is outside the affected range.')
    elif str(fixed or '').strip():
        f = parse(fixed, scheme, vendor_scheme)
        c = _compare_parsed(v, f)
        if c is None:
            return Verdict(UNKNOWN, f'Version {vtext} cannot be compared with the fixed version {fixed}.')
        if c >= 0:
            return Verdict(NOT_AFFECTED, f'Version {vtext} is at or above the fixed version {fixed}.')
        verdict = Verdict(AFFECTED, f'Version {vtext} is below the fixed version {fixed}.')
    else:
        return Verdict(UNKNOWN, 'The advisory gives no affected range or fixed version.')
    if backports and not fixed_builds:
        return Verdict(UNKNOWN, f'{verdict.reason} The vendor backports security fixes and no fixed build is '
                                'listed, so the version number alone cannot confirm it.')
    return verdict


def is_affected(version, ranges='', **kwargs):
    """True / False / None (unknown): ``evaluate(...).affected``."""
    return evaluate(version, ranges, **kwargs).affected
