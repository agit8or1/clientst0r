"""119.3 Text normalization of reported product strings (pure functions).

    norm(text)                    lower-case alphanumeric tokens joined by one space
    exact_key(text)               case-folded text with spacing collapsed ("exact" aliases)
    manufacturer_key(text)        norm() without corporate suffixes (Inc, Corp, GmbH ...)
    extract_version(text)         (text without its version, version) of a dotted version in the text
    candidates(product, vendor_keys, edition_words) -> list of normalized strings, least changed first
    canonical_identifier(kind, value) -> (canonical value, version or '')
    normalize_update_id(text)     "kb 5034441" / "5034441" -> "KB5034441"
"""
from __future__ import annotations

import re

_MARKS = re.compile(r'\((?:r|tm|c)\)|[®™©]', re.I)
_WORD = re.compile(r'[a-z0-9]+')
_PARENS = re.compile(r'\([^()]*\)|\[[^\[\]]*\]')
_VERSION = re.compile(r'(?<![\w.])v?(\d+(?:\.\d+)+(?:[-+~][0-9A-Za-z]+(?:\.[0-9A-Za-z]+)*)?)(?![\w.])')
CORPORATE_SUFFIXES = frozenset({'inc', 'incorporated', 'corp', 'corporation', 'co', 'company', 'ltd', 'limited',
                                'llc', 'gmbh', 'ag', 'sa', 'plc', 'bv', 'nv', 'srl', 'spa', 'ab', 'as', 'oy',
                                'pty', 'kk', 'the'})
ARCH_TOKENS = frozenset({'x64', 'x86', 'amd64', 'arm64', 'aarch64', 'i386', 'i686', 'win64', 'win32'})
ARCH_PAIRS = (('64', 'bit'), ('32', 'bit'))
# Edition words removed when looking a product up (the edition is then detected
# against the product's own ProductEdition rows).
EDITION_WORDS = frozenset({'standard', 'datacenter', 'essentials', 'enterprise', 'professional', 'pro', 'home',
                           'education', 'ltsc', 'ltsb', 'evaluation', 'foundation', 'business', 'ultimate',
                           'premium', 'starter', 'workstation', 'esr', 'edition'})
MAX_TEXT = 300


def norm(text):
    text = _MARKS.sub(' ', str(text or '')[:MAX_TEXT * 2])
    return ' '.join(_WORD.findall(text.lower()))[:MAX_TEXT]


def exact_key(text):
    return ' '.join(str(text or '').split()).casefold()[:MAX_TEXT]


def manufacturer_key(text):
    toks = norm(text).split()
    while len(toks) > 1 and toks[-1] in CORPORATE_SUFFIXES:
        toks.pop()
    while len(toks) > 1 and toks[0] == 'the':
        toks.pop(0)
    return ' '.join(toks)[:160]


def extract_version(text):
    """(text without the version, version) for the last dotted version in
    `text`; (text, '') when there is none."""
    text = str(text or '')
    found = list(_VERSION.finditer(text))
    if not found:
        return text, ''
    m = found[-1]
    return (text[:m.start()] + ' ' + text[m.end():]).strip(), m.group(1)


def _drop_arch(tokens):
    out, i = [], 0
    while i < len(tokens):
        if tokens[i] in ARCH_TOKENS:
            i += 1
            continue
        if i + 1 < len(tokens) and (tokens[i], tokens[i + 1]) in ARCH_PAIRS:
            i += 2
            continue
        out.append(tokens[i])
        i += 1
    return out


def _strip_prefix(tokens, prefixes):
    """`tokens` without a leading manufacturer name (longest first)."""
    for p in prefixes:
        n = len(p)
        if n and len(tokens) > n and tuple(tokens[:n]) == p:
            return tokens[n:]
    return tokens


def candidates(product, vendor_prefixes=(), edition_words=EDITION_WORDS):
    """Normalized forms of a reported product string to look up, least
    changed first: as reported, without bracketed notes, architecture and
    version, without a leading manufacturer name, without edition words.
    `vendor_prefixes` are token tuples of manufacturer names and aliases."""
    raw = str(product or '')[:MAX_TEXT * 2]
    prefixes = sorted({tuple(p) for p in vendor_prefixes if p}, key=len, reverse=True)
    out = []

    def add(tokens):
        s = ' '.join(tokens)
        if s and s not in out:
            out.append(s)

    bases = [raw]
    noparens = _PARENS.sub(' ', raw)
    if noparens != raw:
        bases.append(noparens)
    for base in bases:
        without_version, version = extract_version(base)
        for text in ((base, without_version) if version else (base,)):
            toks = _drop_arch(norm(text).split())
            forms = (toks, _strip_prefix(toks, prefixes))
            for f in forms:
                add(f)
            for f in forms:
                add([t for t in f if t not in edition_words])
    return out


def tokens(text):
    return frozenset(norm(text).split())


# --- identifiers ------------------------------------------------------------------------------------------------

_CPE23 = re.compile(r'^cpe:2\.3:([aoh\*]):', re.I)
_CPE22 = re.compile(r'^cpe:/([aoh]):', re.I)


def _cpe_split(value):
    """Split a CPE 2.3 formatted string on unescaped colons."""
    parts, cur, esc = [], [], False
    for ch in value:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == '\\':
            cur.append(ch)
            esc = True
        elif ch == ':':
            parts.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append(''.join(cur))
    return parts


def canonical_identifier(kind, value):
    """(canonical identifier without version, version or '').

    * cpe23: ``cpe:2.3:part:vendor:product`` (lower-case); a CPE 2.2 URI
      (``cpe:/o:vendor:product:version``) is converted;
    * purl: ``pkg:type/namespace/name`` (type and namespace lower-case, no
      version, qualifiers or subpath);
    * swid / vendor_id: trimmed text.
    """
    value = str(value or '').strip()[:500]
    if kind == 'cpe23':
        low = value.lower()
        if _CPE22.match(low):
            bits = low[5:].split(':')
            part, rest = bits[0], bits[1:]
            vendor = rest[0] if rest else ''
            product = rest[1] if len(rest) > 1 else ''
            version = rest[2] if len(rest) > 2 else ''
        elif _CPE23.match(low):
            bits = _cpe_split(low)
            part = bits[2]
            vendor = bits[3] if len(bits) > 3 else ''
            product = bits[4] if len(bits) > 4 else ''
            version = bits[5] if len(bits) > 5 else ''
        else:
            return '', ''
        if not vendor or not product or vendor in ('*', '-') or product in ('*', '-'):
            return '', ''
        version = '' if version in ('*', '-', '') else version.replace('\\', '')
        return f'cpe:2.3:{part}:{vendor}:{product}', version
    if kind == 'purl':
        if not value.lower().startswith('pkg:'):
            return '', ''
        body = value[4:].lstrip('/')
        body = body.split('#', 1)[0].split('?', 1)[0]
        version = ''
        if '@' in body:
            body, version = body.rsplit('@', 1)
        segs = [s for s in body.split('/') if s]
        if len(segs) < 2:
            return '', ''
        ptype = segs[0].lower()
        ns = [s.lower() for s in segs[1:-1]]
        name = segs[-1]
        if ptype in ('pypi', 'npm', 'deb', 'rpm', 'apk', 'gem', 'nuget', 'golang', 'generic', 'github'):
            name = name.lower()
        from urllib.parse import unquote
        return 'pkg:' + '/'.join([ptype] + ns + [name]), unquote(version)
    return value, ''


def looks_like_identifier(text):
    t = str(text or '').strip().lower()
    if t.startswith('cpe:'):
        return 'cpe23'
    if t.startswith('pkg:'):
        return 'purl'
    return ''


_KB = re.compile(r'^(?:kb)?\s*-?\s*(\d{5,8})$', re.I)


def normalize_update_id(text):
    t = ' '.join(str(text or '').split()).upper()[:80]
    m = _KB.match(t)
    return f'KB{m.group(1)}' if m else t.replace(' ', '')
