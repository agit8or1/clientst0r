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
_CONTROL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁠-⁤﻿]')
_WS_RE = re.compile(r'\s+')


def _prepare(value) -> str:
    if value is None or isinstance(value, bool):
        return ''
    if isinstance(value, bytes):
        value = value.decode('utf-8', 'replace')
    if not isinstance(value, str):
        value = str(value)
    return _CONTROL_RE.sub('', value[:MAX_INPUT])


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
    plain = _WS_RE.sub(' ', _CONTROL_RE.sub('', plain)).strip()
    return truncate(plain, limit)


def truncate(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    cut = text[:max(limit - 1, 1)]
    space = cut.rfind(' ')
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(' ,;:-') + '…'


def safe_url(value) -> str:
    """An absolute http(s) URL, or ''. Rejects javascript:, data:, relative
    and protocol-relative URLs, embedded credentials, whitespace and control
    characters; removes tracking parameters and the fragment is kept."""
    if not isinstance(value, str):
        return ''
    url = html.unescape(value.strip())
    if not url or len(url) > 2000 or _CONTROL_RE.search(url) or re.search(r'\s', url) or '\\' in url:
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
