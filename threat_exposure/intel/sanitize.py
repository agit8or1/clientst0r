"""Sanitising untrusted feed text (119.8; spec section 25: HTML sanitization,
protection against malicious feed content).

Everything a news feed, TAXII server or custom feed sends is hostile until
proven otherwise. This module is the one place that turns it into something
safe to store and show. It uses only the standard library HTML tokenizer
(no new dependency) and rebuilds the output from tokens, so nothing the
input contains is ever passed through as markup:

    sanitize_html(value, max_length=20000) -> str
        allowlisted HTML for display: a fixed set of formatting tags, links
        with http(s) targets only (rel="noopener noreferrer nofollow",
        target="_blank"), every attribute but `href` dropped; scripts, styles,
        frames, forms, embedded objects, SVG / MathML are removed with their
        content; images are removed altogether, so no tracking pixel or
        remote resource survives. Unclosed tags are closed, stray end tags
        dropped, nesting capped.
    to_text(value, limit=500) -> str
        plain text (what NewsItem.summary stores): the same removal, then
        tags stripped, entities decoded once, control characters and
        whitespace collapsed, cut at a word boundary with an ellipsis.
    safe_url(value) -> str
        an absolute http(s) URL without credentials, control characters or
        tracking parameters (utm_*, fbclid, gclid, ...); '' otherwise.
    canonical_url(value) -> str
        safe_url normalised for duplicate detection (lower-case host without
        "www.", no fragment, no trailing slash, sorted query).
    extract_cves(*texts) -> [CVE ids] (upper-case, first-seen order, at most 200)

The input is truncated before it is tokenised (MAX_INPUT), so a feed cannot
make the parser do unbounded work.
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_INPUT = 256 * 1024
MAX_DEPTH = 40
CVE_RE = re.compile(r'\bCVE-\d{4}-\d{4,7}\b', re.I)

ALLOWED_TAGS = frozenset({
    'a', 'b', 'blockquote', 'br', 'code', 'em', 'i', 'li', 'ol', 'p', 'pre', 'strong', 'sub', 'sup', 'u', 'ul',
})
VOID_TAGS = frozenset({'br'})
# Removed together with everything inside them.
DROP_CONTENT_TAGS = frozenset({
    'script', 'style', 'noscript', 'template', 'iframe', 'frame', 'frameset', 'object', 'embed', 'applet',
    'svg', 'math', 'form', 'textarea', 'select', 'button', 'head', 'title', 'canvas', 'audio', 'video',
    'picture', 'map', 'xml',
})
# Block-level tags that become a space (text) or are dropped (HTML) without their content being lost.
_BLOCKISH = frozenset({'p', 'div', 'br', 'li', 'tr', 'td', 'th', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
                       'blockquote', 'pre', 'section', 'article', 'header', 'footer', 'hr', 'dd', 'dt'})
TRACKING_PARAMS = re.compile(
    r'^(utm_[a-z0-9_]*|fbclid|gclid|dclid|gbraid|wbraid|msclkid|mc_cid|mc_eid|_hsenc|_hsmi|mkt_tok|yclid|'
    r'igshid|oly_anon_id|oly_enc_id|vero_id|rb_clickid|s_cid|ncid|cmpid|__s)$', re.I)
# Characters stripped from untrusted text (119.8; audit 2026-12-15 item 3). Written as \u escapes so the
# source itself never holds an invisible character. None of them is needed to read Arabic, Hebrew, CJK or any
# other script: the Unicode bidirectional algorithm lays out right-to-left text without explicit controls.
#   C0 controls (except tab, newline, carriage return) and DEL
#   bidirectional controls: U+061C ARABIC LETTER MARK, U+200E/U+200F LRM/RLM, U+202A-U+202E embeddings and
#     overrides (LRE, RLE, PDF, LRO, RLO), U+2066-U+2069 isolates (LRI, RLI, FSI, PDI) -- they can reorder
#     what is displayed ("Trojan Source"), e.g. make a CVE id, version or URL read differently than stored
#   zero-width and invisible format characters: U+00AD soft hyphen, U+180E Mongolian vowel separator, U+200B
#     zero width space, U+2060-U+2064 word joiner and invisible operators, U+206A-U+206F deprecated format
#     characters, U+FEFF zero width no-break space / BOM, U+FFF9-U+FFFB interlinear annotation -- they hide
#     inside identifiers ("CVE-2024-\u200b1234" no longer matches) and make two different strings look equal
BIDI_CONTROLS = '\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069'
INVISIBLE_FORMAT = '\u00ad\u180e\u200b\u2060-\u2064\u206a-\u206f\ufeff\ufff9-\ufffb'
_CONTROL_RE = re.compile('[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f' + BIDI_CONTROLS + INVISIBLE_FORMAT + ']')
# U+200C ZERO WIDTH NON-JOINER and U+200D ZERO WIDTH JOINER are part of correct spelling in Persian, Urdu and
# Indic scripts and of emoji sequences, so they are kept between two non-ASCII characters. Next to ASCII (Latin
# identifiers, CVE ids, versions, host names) or at either end they only hide inside text, and are removed.
_JOINERS = '\u200c\u200d'
_JOINER_RE = re.compile('(?<![^\\x00-\\x7f])[' + _JOINERS + ']+|[' + _JOINERS + ']+(?![^\\x00-\\x7f])')
# A URL never needs any of them.
_URL_REJECT_RE = re.compile('[\\x00-\\x1f\\x7f' + BIDI_CONTROLS + INVISIBLE_FORMAT + _JOINERS + ']')
_WS_RE = re.compile(r'\s+')


def _prepare(value) -> str:
    if value is None or isinstance(value, bool):
        return ''
    if isinstance(value, bytes):
        value = value.decode('utf-8', 'replace')
    if not isinstance(value, str):
        value = str(value)
    return strip_invisible(value[:MAX_INPUT])


def strip_invisible(text: str) -> str:
    """`text` without control, bidirectional-control and invisible format
    characters; zero-width (non-)joiners are kept only between two non-ASCII
    characters (see _JOINER_RE). Every other character, including Arabic,
    Hebrew and CJK text, is left as it is."""
    if not text:
        return ''
    return _JOINER_RE.sub('', _CONTROL_RE.sub('', text))


class _Rebuilder(HTMLParser):
    """Tokenises untrusted HTML and re-emits only what is allowed."""

    def __init__(self, keep_markup: bool):
        super().__init__(convert_charrefs=True)
        self.keep = keep_markup
        self.out = []
        self.stack = []          # open allowed tags (markup mode)
        self.drop_depth = 0      # inside a DROP_CONTENT_TAGS subtree
        self.drop_stack = []

    # --- tags -------------------------------------------------------------------------------------------------
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.drop_depth:
            if tag in DROP_CONTENT_TAGS:
                self.drop_stack.append(tag)
                self.drop_depth += 1
            return
        if tag in DROP_CONTENT_TAGS:
            self.drop_stack.append(tag)
            self.drop_depth = 1
            return
        if not self.keep:
            if tag in _BLOCKISH:
                self.out.append(' ')
            return
        if tag not in ALLOWED_TAGS:
            if tag in _BLOCKISH:
                self.out.append(' ')
            return
        if tag in VOID_TAGS:
            self.out.append(f'<{tag}>')
            return
        if len(self.stack) >= MAX_DEPTH:
            return
        if tag == 'a':
            href = safe_url(dict(attrs).get('href') or '')
            if href:
                self.out.append(f'<a href="{html.escape(href, quote=True)}" rel="noopener noreferrer nofollow" '
                                f'target="_blank">')
            else:
                self.out.append('<a>')
        else:
            self.out.append(f'<{tag}>')
        self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if self.drop_depth or tag in DROP_CONTENT_TAGS:
            return
        if self.keep and tag in VOID_TAGS:
            self.out.append(f'<{tag}>')
        elif tag in _BLOCKISH:
            self.out.append(' ')

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.drop_depth:
            if tag in DROP_CONTENT_TAGS and tag in self.drop_stack:
                while self.drop_stack:
                    self.drop_depth -= 1
                    if self.drop_stack.pop() == tag:
                        break
                self.drop_depth = max(self.drop_depth, 0)
            return
        if not self.keep:
            if tag in _BLOCKISH:
                self.out.append(' ')
            return
        if tag not in self.stack:
            if tag in _BLOCKISH:
                self.out.append(' ')
            return
        while self.stack:
            open_tag = self.stack.pop()
            self.out.append(f'</{open_tag}>')
            if open_tag == tag:
                break

    # --- text -------------------------------------------------------------------------------------------------
    def handle_data(self, data):
        if self.drop_depth:
            return
        # Character references are decoded by now (&#x202e; is U+202E): strip again.
        data = strip_invisible(data)
        self.out.append(html.escape(data, quote=False) if self.keep else data)

    def handle_comment(self, data):
        return  # comments (and conditional comments) are dropped

    def handle_decl(self, decl):
        return

    def handle_pi(self, data):
        return

    def unknown_decl(self, data):
        return

    def result(self) -> str:
        if self.keep:
            while self.stack:
                self.out.append(f'</{self.stack.pop()}>')
        return ''.join(self.out)


def _rebuild(value, keep_markup):
    parser = _Rebuilder(keep_markup)
    try:
        parser.feed(value)
        parser.close()
    except Exception:  # noqa: BLE001 - the tokenizer is lenient; anything odd yields what was read so far
        pass
    return parser.result()


def sanitize_html(value, max_length: int = 20000) -> str:
    """Allowlisted, self-contained HTML (see the module docstring). The
    result is at most `max_length` characters of input-derived text; when it
    is cut, markup is not, because the cut happens on the input."""
    text = _prepare(value)
    if not text.strip():
        return ''
    out = _rebuild(text[:max_length * 2], keep_markup=True)
    if len(out) > max_length:
        # Re-run on a shorter input so the output stays balanced instead of cutting a tag in half.
        out = _rebuild(text[:max_length // 2], keep_markup=True)
    return out.strip()


def to_text(value, limit: int = 500) -> str:
    """Plain, single-line text of untrusted HTML or text."""
    text = _prepare(value)
    if not text.strip():
        return ''
    plain = _rebuild(text, keep_markup=False)
    # A feed that double-escapes (&lt;script&gt;) decodes into markup here: strip it once more as text.
    if '<' in plain and re.search(r'<\s*/?\s*[a-z!]', plain, re.I):
        plain = _rebuild(plain, keep_markup=False)
    plain = plain.replace('<', ' ').replace('>', ' ')
    plain = _WS_RE.sub(' ', strip_invisible(plain)).strip()
    return truncate(plain, limit)


def truncate(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    cut = text[:max(limit - 1, 1)]
    space = cut.rfind(' ')
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(' ,;:-') + '\u2026'


def safe_url(value) -> str:
    """An absolute http(s) URL, or ''. Rejects javascript:, data:, relative
    and protocol-relative URLs, embedded credentials, whitespace and control
    characters; removes tracking parameters and the fragment is kept."""
    if not isinstance(value, str):
        return ''
    url = html.unescape(value.strip())
    if not url or len(url) > 2000 or _URL_REJECT_RE.search(url) or re.search(r'\s', url) or '\\' in url:
        return ''
    try:
        parts = urlsplit(url)
        host = parts.hostname or ''
        port = parts.port   # raises ValueError for a malformed port
    except ValueError:
        return ''
    if parts.scheme.lower() not in ('http', 'https') or not host or parts.username or parts.password:
        return ''
    if not re.match(r'^[a-z0-9.\-\[\]:]+$', host, re.I):
        return ''
    netloc = host.lower() if ':' not in host else f'[{host.lower()}]'
    if port:
        netloc = f'{netloc}:{port}'
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k)]
    clean = urlunsplit((parts.scheme.lower(), netloc, parts.path or '/', urlencode(query, doseq=True),
                        parts.fragment))
    return clean if len(clean) <= 1000 else ''


def canonical_url(value) -> str:
    url = safe_url(value)
    if not url:
        return ''
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    if parts.port and not ((parts.scheme == 'http' and parts.port == 80) or
                           (parts.scheme == 'https' and parts.port == 443)):
        host = f'{host}:{parts.port}'
    path = re.sub(r'/+$', '', parts.path) or '/'
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return urlunsplit(('https', host, path, query, ''))


def extract_cves(*texts) -> list:
    out = []
    for t in texts:
        if not isinstance(t, str):
            continue
        for m in CVE_RE.findall(t[:MAX_INPUT]):
            c = m.upper()
            if c not in out:
                out.append(c)
                if len(out) >= 200:
                    return out
    return out
