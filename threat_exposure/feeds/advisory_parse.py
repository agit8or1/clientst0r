"""Defensive parsing helpers shared by the 119.7 ecosystem and vendor feeds
(OSV, GHSA, CSAF / MSRC, CERT-EU, CERT/CC, endoflife.date).

Everything a feed reads is untrusted: hostile JSON (deep nesting, wrong
types, huge strings), hostile XML (DTDs, entity expansion: refused by
defusedxml), and free text with markup. These helpers never raise anything
but `ParseError` for bad input, never follow a reference and never execute
anything; text is tag-stripped, unescaped, whitespace-collapsed and
truncated.
"""
from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timezone as dt_timezone
from email.utils import parsedate_to_datetime

CVE_RE = re.compile(r'\bCVE-\d{4}-\d{4,7}\b', re.I)
_TAG_RE = re.compile(r'<[^>]{0,2000}>')
_WS_RE = re.compile(r'\s+')
MAX_JSON_BYTES = 64 * 1024 * 1024


class ParseError(ValueError):
    """The input cannot be read (malformed, hostile or the wrong shape)."""


# --- containers ---------------------------------------------------------------------------------------------

def load_json(body, *, max_bytes=MAX_JSON_BYTES):
    """bytes / str -> object, or ParseError (never RecursionError or
    UnicodeDecodeError)."""
    if body is None:
        raise ParseError('empty body')
    if isinstance(body, (bytes, bytearray)):
        if len(body) > max_bytes:
            raise ParseError('JSON body too large')
        try:
            body = bytes(body).decode('utf-8-sig')
        except UnicodeDecodeError:
            raise ParseError('JSON body is not UTF-8') from None
    try:
        return json.loads(body)
    except RecursionError:
        raise ParseError('JSON nesting too deep') from None
    except ValueError as exc:
        raise ParseError(f'invalid JSON: {type(exc).__name__}') from None


def load_json_file(path, *, max_bytes=MAX_JSON_BYTES):
    with open(path, 'rb') as fh:
        body = fh.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise ParseError('JSON file too large')
    return load_json(body, max_bytes=max_bytes)


def parse_xml(body, *, max_bytes=16 * 1024 * 1024):
    """XML -> ElementTree root through defusedxml (DTDs, entities and
    external references refused)."""
    from defusedxml import DefusedXmlException
    from defusedxml.ElementTree import ParseError as XmlParseError
    from defusedxml.ElementTree import fromstring
    if not body:
        raise ParseError('empty XML body')
    if len(body) > max_bytes:
        raise ParseError('XML body too large')
    try:
        return fromstring(body, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (DefusedXmlException, XmlParseError, ValueError, RecursionError) as exc:
        raise ParseError(f'refused XML: {type(exc).__name__}') from None


def as_dict(v):
    return v if isinstance(v, dict) else {}


def as_list(v, limit=10000):
    return v[:limit] if isinstance(v, list) else []


def dget(obj, *keys):
    """Nested dict lookup that never raises (non-dict steps give None)."""
    for k in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(k)
    return obj


def text(v, limit=300):
    """A plain, single-line string (numbers allowed, anything else empty)."""
    if isinstance(v, bool) or v is None:
        return ''
    if isinstance(v, (int, float)):
        v = str(v)
    if not isinstance(v, str):
        return ''
    return _WS_RE.sub(' ', v).strip()[:limit]


def clean_text(v, limit=4000):
    """Markup-free text: tags stripped, entities unescaped, whitespace
    collapsed, truncated. Never kept as HTML."""
    s = text(v, limit * 4) if not isinstance(v, str) else v[:limit * 4]
    s = _TAG_RE.sub(' ', s)
    s = html.unescape(s)
    s = _TAG_RE.sub(' ', s)            # entities that decoded into tags
    s = s.replace('<', ' ').replace('>', ' ')
    return _WS_RE.sub(' ', s).strip()[:limit]


def cves_in(*values):
    out = []
    for v in values:
        for m in CVE_RE.findall(v if isinstance(v, str) else ''):
            c = m.upper()
            if c not in out:
                out.append(c)
    return out[:200]


CWE_ID_RE = re.compile(r'^CWE-\d{1,5}$', re.I)
MAX_CWES = 20


def cwe_list(values, limit=MAX_CWES):
    """Valid CWE ids ("CWE-79") from untrusted strings, deduplicated, in
    order; placeholders such as NVD-CWE-noinfo / NVD-CWE-Other are dropped."""
    out = []
    for v in values or ():
        t = str(v or '').strip().upper()
        if CWE_ID_RE.match(t) and t not in out:
            out.append(t)
            if len(out) >= limit:
                break
    return out


def cve5_cwes(container):
    """CWE ids of a CVE JSON 5 container (cna or adp): problemTypes[].descriptions[].cweId."""
    vals = []
    for pt in as_list(as_dict(container).get('problemTypes'), 50):
        for d in as_list(as_dict(pt).get('descriptions'), 50):
            d = as_dict(d)
            vals.append(d.get('cweId') or (d.get('description') if d.get('type') == 'CWE' else ''))
    return cwe_list(vals)


def http_urls(values, limit=50):
    out = []
    for v in values:
        v = text(v, 1000)
        if re.match(r'^https?://[^\s<>"\']+$', v, re.I) and v not in out:
            out.append(v)
        if len(out) >= limit:
            break
    return out


# --- dates --------------------------------------------------------------------------------------------------

def iso(v):
    """ISO 8601 text of an ISO, RFC 822 / 2822 or date-only value; '' when
    unreadable (never raises)."""
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, date):
        return v.isoformat()
    else:
        s = text(v, 64)
        if not s:
            return ''
        dt = None
        try:
            dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
        except ValueError:
            try:
                dt = parsedate_to_datetime(s)
            except (TypeError, ValueError, IndexError):
                m = re.match(r'^(\d{4}-\d{2}-\d{2})', s)
                if m:
                    try:
                        return date.fromisoformat(m.group(1)).isoformat()
                    except ValueError:
                        return ''
                return ''
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return dt.isoformat()


def iso_date(v):
    s = iso(v)
    return s[:10] if s else ''


# --- versions -----------------------------------------------------------------------------------------------

PURL_SCHEMES = {'pypi': 'pep440', 'npm': 'semver', 'cargo': 'semver', 'golang': 'semver', 'deb': 'debian',
                'rpm': 'rpm', 'apk': 'generic', 'maven': 'generic', 'nuget': 'generic', 'gem': 'generic',
                'composer': 'generic', 'hex': 'semver', 'pub': 'semver', 'swift': 'semver'}
ECOSYSTEM_SCHEMES = {'pypi': 'pep440', 'npm': 'semver', 'crates.io': 'semver', 'go': 'semver', 'debian': 'debian',
                     'ubuntu': 'debian', 'red hat': 'rpm', 'rocky linux': 'rpm', 'almalinux': 'rpm', 'suse': 'rpm',
                     'opensuse': 'rpm', 'mageia': 'rpm', 'hex': 'semver', 'pub': 'semver', 'swifturl': 'semver',
                     # GHSA REST names
                     'pip': 'pep440', 'rust': 'semver', 'erlang': 'semver'}
_RPM_RE = re.compile(r'^(\d+:)?[0-9][\w.+~^]*-[\w.+~^]+$')
_WINBUILD_RE = re.compile(r'^\d+\.\d+\.\d+\.\d+$')


def scheme_for(*, ecosystem='', purl='', version='', vendor=''):
    if purl.startswith('pkg:'):
        ptype = purl[4:].split('/', 1)[0].lower()
        if ptype in PURL_SCHEMES:
            return PURL_SCHEMES[ptype]
    eco = (ecosystem or '').split(':', 1)[0].strip().lower()
    if eco in ECOSYSTEM_SCHEMES:
        return ECOSYSTEM_SCHEMES[eco]
    if version and 'microsoft' in vendor.lower() and _WINBUILD_RE.match(version.lstrip('<=> ')):
        return 'windows_build'
    if version and _RPM_RE.match(version) and '.el' in version:
        return 'rpm'
    return 'generic'


_CONSTRAINT_RE = re.compile(r'^\s*(>=|<=|==|=|<|>|!=)?\s*v?([^\s<>=!,|]+)\s*$')


def constraint_ranges(spec, scheme='generic'):
    """A version constraint string -> structured ranges ([] when it cannot
    be read exactly; never a guess).

    Accepts the OASIS / purl `vers:<scheme>/<c>|<c>` form, the GHSA form
    (">= 1.0, < 1.2.3", "= 2.0", "<= 3"), and a bare comparison
    ("<10.0.17763.5329"). '|' and ';' separate alternatives, ',' joins the
    constraints of one range. A strict lower bound (">") or "!=" cannot be
    expressed as introduced / fixed / last_affected and makes the range
    unreadable (the caller keeps the advisory without a range: unknown)."""
    spec = text(spec, 500)
    if not spec:
        return []
    m = re.match(r'^vers:([a-z0-9.+-]+)/(.*)$', spec, re.I)
    if m:
        # vers: constraints are '|'-separated and sorted: a lower bound opens a
        # range, the next upper bound closes it; "=v" stands alone.
        alternatives, pending = [], None
        for part in m.group(2).split('|'):
            part = part.strip()
            if part.startswith('>'):
                if pending is not None:
                    alternatives.append(pending)
                pending = part
            elif part.startswith('<'):
                alternatives.append(f'{pending},{part}' if pending else part)
                pending = None
            else:
                if pending is not None:
                    alternatives.append(pending)
                    pending = None
                alternatives.append(part)
        if pending is not None:
            alternatives.append(pending)
    else:
        alternatives = re.split(r'[|;]', spec)
    out = []
    for alt in alternatives:
        alt = alt.strip()
        if not alt:
            continue
        if alt == '*':
            out.append({'scheme': scheme, 'introduced': '0'})
            continue
        rng = {'scheme': scheme}
        for raw in alt.split(','):
            cm = _CONSTRAINT_RE.match(raw)
            if not cm:
                return []
            op, ver = cm.group(1) or '=', cm.group(2)[:80]
            if op in ('>', '!='):
                return []
            if op == '>=':
                rng['introduced'] = ver
            elif op == '<':
                rng['fixed'] = ver
            elif op == '<=':
                rng['last_affected'] = ver
            else:
                rng['introduced'] = ver
                rng['last_affected'] = ver
        if 'introduced' not in rng:
            rng['introduced'] = '0'
        if len(rng) > 1:
            out.append(rng)
    return out[:50]


def osv_event_ranges(events, scheme):
    """OSV `events` (introduced / fixed / last_affected / limit, in order)
    -> structured ranges."""
    out, current = [], None
    for ev in as_list(events, 500):
        ev = as_dict(ev)
        if 'introduced' in ev:
            if current:
                out.append(current)
            current = {'scheme': scheme, 'introduced': text(ev.get('introduced'), 80) or '0'}
        elif current is not None:
            for k in ('fixed', 'last_affected', 'limit'):
                if k in ev and text(ev.get(k), 80):
                    current[k] = text(ev.get(k), 80)
                    out.append(current)
                    current = None
                    break
    if current:
        out.append(current)
    return out[:50]
