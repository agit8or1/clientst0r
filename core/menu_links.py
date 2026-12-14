"""Custom menu links (roadmap 113.37): links an administrator adds to the
left sidebar from Settings → General → Menu Links.

* ``validate_menu_url`` accepts only an absolute ``http://`` / ``https://``
  address with a host and no credentials, or a path on this site that starts
  with a single ``/``. Everything else is refused: other schemes
  (``javascript:``, ``data:``, ``vbscript:``, ``file:``), protocol-relative
  ``//host``, backslashes (browsers read ``/\\host`` as ``//host``),
  whitespace and control or invisible characters anywhere in the value.
* ``validate_icon`` accepts one Font Awesome class name (``fa-[a-z0-9-]+``).
* ``visible_links(ctx)`` is what the sidebar draws: the enabled links this
  user may see, as plain dicts. The rows are kept per process and keyed on
  the access generation (accounts.authz_cache): every save or delete calls
  ``changed()``, which bumps it, so every worker reads the new list at its
  next request without a query per page in between.

The URL is only ever written into an ``href`` attribute through normal
template escaping; links opening in a new tab carry
``rel="noopener noreferrer"``. The customer portal never draws these links.
"""
import re
import threading
import unicodedata
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError

ICON_RE = re.compile(r'^fa-[a-z0-9-]+$')
MAX_URL = 2000
# Unicode categories refused anywhere in a URL: controls, format characters
# (zero-width, bidi overrides), surrogates, private use, unassigned and every
# kind of space or line separator.
_BAD_CATEGORIES = frozenset({'Cc', 'Cf', 'Cs', 'Co', 'Cn', 'Zs', 'Zl', 'Zp'})

_lock = threading.Lock()
_cache = {'key': None, 'rows': None}


def validate_menu_url(value):
    """The URL, unchanged, or ValidationError. Leading and trailing spaces
    are trimmed first (a pasted value); any inside it is refused."""
    url = (value or '').strip()
    if not url:
        raise ValidationError('Enter a URL.')
    if len(url) > MAX_URL:
        raise ValidationError(f'The URL is longer than {MAX_URL} characters.')
    if any(unicodedata.category(ch) in _BAD_CATEGORIES or ch.isspace() for ch in url):
        raise ValidationError('The URL may not contain spaces or control characters.')
    if '\\' in url:
        raise ValidationError('The URL may not contain a backslash.')
    if url.startswith('/'):
        if url.startswith('//'):
            raise ValidationError('Start a link on this site with a single "/" (for example /core/guides/).')
        return url
    lowered = url.lower()
    if not (lowered.startswith('http://') or lowered.startswith('https://')):
        raise ValidationError('Use an http:// or https:// address, or a path on this site starting with "/".')
    try:
        parts = urlsplit(url)
        port = parts.port  # noqa: F841 - raises on a malformed port
    except ValueError:
        raise ValidationError('Enter a valid URL.')
    if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
        raise ValidationError('Enter a full address with a host name, for example https://example.com/.')
    if parts.username is not None or parts.password is not None or '@' in parts.netloc:
        raise ValidationError('The URL may not contain a user name or password.')
    return url


def validate_icon(value):
    icon = (value or '').strip() or 'fa-link'
    if icon.startswith('fas ') or icon.startswith('fa-solid '):
        icon = icon.split(' ', 1)[1].strip()
    if not ICON_RE.match(icon) or len(icon) > 60:
        raise ValidationError('Use one Font Awesome icon name such as fa-link or fa-book.')
    return icon


def is_external(url):
    return not (url or '').startswith('/')


def changed():
    """A link was added, changed or removed: drop the kept list here and
    bump the access generation every worker reads (accounts.authz_cache)."""
    with _lock:
        _cache['key'] = None
        _cache['rows'] = None
    try:
        from accounts import authz_cache
        authz_cache.invalidate('custom menu links changed')
    except Exception:  # pragma: no cover - never block the save itself
        pass


def _generation_key(request):
    try:
        from accounts import authz_cache
        shared = authz_cache.shared_generation(request)
        if shared is None:
            return None
        return (authz_cache.local_generation(), shared)
    except Exception:  # pragma: no cover
        return None


def _safe(url):
    try:
        return validate_menu_url(url) == url
    except ValidationError:
        return False


def _read():
    # A row written around the form (shell, fixture) is checked again here:
    # a URL the form would refuse is never drawn.
    from core.models import CustomMenuLink
    return [
        {'pk': r['pk'], 'name': r['name'], 'url': r['url'], 'icon': r['icon'],
         'visibility': r['visibility'], 'new_tab': r['open_in_new_tab']}
        for r in CustomMenuLink.objects.filter(enabled=True)
        .order_by('sort_order', 'name', 'pk')
        .values('pk', 'name', 'url', 'icon', 'visibility', 'open_in_new_tab')
        if _safe(r['url'])
    ]


def enabled_links(request=None):
    """Every enabled link (all visibilities), from the per-process copy when
    the access generation has not moved since it was read."""
    key = _generation_key(request)
    if key is not None:
        with _lock:
            if _cache['key'] == key and _cache['rows'] is not None:
                return _cache['rows']
    try:
        rows = _read()
    except Exception:  # the table missing before migrate: no links
        return []
    if key is not None:
        with _lock:
            _cache['key'] = key
            _cache['rows'] = rows
    return rows


def may_see(link_visibility, user, is_msp_staff):
    from core.models import CustomMenuLink
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if link_visibility == CustomMenuLink.EVERYONE:
        return True
    if link_visibility == CustomMenuLink.STAFF:
        return bool(is_msp_staff or user.is_superuser)
    if link_visibility == CustomMenuLink.SUPERUSERS:
        return bool(user.is_superuser)
    return False


def visible_links(ctx):
    """The links the sidebar draws for this request:
    ``[{label, href, icon, new_tab, external, keywords}]``."""
    user = ctx.get('user')
    if user is None or not getattr(user, 'is_authenticated', False):
        return []
    staff = bool(ctx.get('is_staff_user'))
    out = []
    for r in enabled_links(ctx.get('request')):
        if not may_see(r['visibility'], user, staff):
            continue
        out.append({
            'key': f"link-{r['pk']}",
            'label': r['name'],
            'href': r['url'],
            'icon': f"fas {r['icon']}" if ICON_RE.match(r['icon'] or '') else 'fas fa-link',
            'new_tab': bool(r['new_tab']),
            'external': is_external(r['url']),
            'keywords': 'link custom',
        })
    return out
