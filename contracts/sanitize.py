"""HTML sanitising for contract text.

Everything that ends up in a contract — template sections, clauses, typed
edits — passes through `clean_html` on save and again when a version is
issued. The allow-list is small on purpose:

* no images, iframes, objects, forms, scripts, styles or style attributes,
  so nothing in a contract can load a remote or local resource, in the
  browser or in the PDF renderer;
* links only to http(s) and mailto, opened with rel="noopener noreferrer";
* classes only from a fixed list (alignment, indentation, page breaks).
"""
from __future__ import annotations

import re

import nh3

ALLOWED_TAGS = [
    'p', 'br', 'h1', 'h2', 'h3', 'h4', 'strong', 'b', 'em', 'i', 'u', 's', 'sub', 'sup',
    'ul', 'ol', 'li', 'blockquote', 'pre', 'code', 'table', 'thead', 'tbody', 'tr', 'th', 'td',
    'hr', 'a', 'span', 'div',
]
ALLOWED_CLASSES = {
    'page-break', 'ql-align-center', 'ql-align-right', 'ql-align-justify',
    *(f'ql-indent-{n}' for n in range(1, 9)),
}
ALLOWED_PROTOCOLS = ['http', 'https', 'mailto']
# Dangerous containers go with their content (a stripped tag otherwise keeps its text).
REMOVED_WITH_CONTENT = {'script', 'style', 'iframe', 'object', 'embed', 'template', 'noscript', 'svg', 'math'}
_TABLE_ROW = re.compile(r'^row-[a-z0-9]{1,12}$')
PAGE_BREAK = '<hr class="page-break">'
_PAGE_BREAK_RE = re.compile(r'<hr\s+class="page-break"\s*/?>', re.I)

# Every attribute a contract may carry; _attr_filter then checks the value.
_ATTRIBUTES = {
    '*': {'class'},
    'a': {'href', 'title'},
    'td': {'colspan', 'rowspan', 'data-row'},
    'th': {'colspan', 'rowspan'},
}


def _class_ok(value):
    return all(c in ALLOWED_CLASSES for c in value.split())


def _href_ok(value):
    # Only absolute http(s) and mailto links: a relative link in a signed
    # contract would point into whichever site shows it.
    return value.lower().startswith(('http://', 'https://', 'mailto:'))


def _span_ok(value):
    return value.isdigit() and 0 < int(value) <= 20


def _row_ok(value):
    return _TABLE_ROW.match(value)


# Attribute name -> check its value must pass; other allowed attributes are kept as they are.
_ATTR_CHECKS = {'class': _class_ok, 'href': _href_ok, 'colspan': _span_ok, 'rowspan': _span_ok,
                'data-row': _row_ok}


def _attr_filter(tag, name, value):
    """Return the value to keep, or None to drop the attribute."""
    value = value or ''
    check = _ATTR_CHECKS.get(name)
    if check is None:
        return value
    return value if check(value) else None


_cleaner = nh3.Cleaner(
    tags=set(ALLOWED_TAGS), attributes=_ATTRIBUTES, attribute_filter=_attr_filter,
    url_schemes=set(ALLOWED_PROTOCOLS), clean_content_tags=REMOVED_WITH_CONTENT, strip_comments=True,
    # Links open in a new tab without the opener or a referrer.
    link_rel='noopener noreferrer', set_tag_attribute_values={'a': {'target': '_blank'}},
)


def clean_html(html: str) -> str:
    if not html:
        return ''
    html = re.sub(r'(?i)<div\s+class="page-break"\s*>\s*</div>', PAGE_BREAK, html)
    # Non-breaking spaces (rich-text editors emit one for every space) would
    # stop text wrapping on the signing page and in the PDF.
    html = html.replace('&nbsp;', ' ').replace('\u00a0', ' ').replace('&#160;', ' ')
    # Bare text is never turned into a link (a merge field such as
    # {{client.name}} looks like a host name).
    return _cleaner.clean(html).strip()


def split_page_breaks(html: str) -> list[str]:
    return _PAGE_BREAK_RE.split(html or '')


def plain_text(value: str, limit: int = 2000) -> str:
    """A single-line or multi-line text field: strip markup and control
    characters (escaping happens when the value is shown)."""
    from django.utils.html import strip_tags
    value = strip_tags(value or '').replace('\r\n', '\n')
    value = ''.join(ch for ch in value if ch == '\n' or ch == '\t' or ord(ch) >= 32)
    return value[:limit].strip()
