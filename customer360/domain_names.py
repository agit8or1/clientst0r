"""Domain name normalisation and validation for the domains register (116.8).

``normalize_domain(value)`` returns the ASCII (punycode) form of a registrable
or sub-domain name, lower case, without a trailing dot. It refuses:

* IP addresses in any spelling (dotted, IPv6, and the WHATWG all-numeric last
  label that browsers and resolvers would treat as IPv4);
* anything that is not a host name (scheme, path, port, user info, spaces) —
  a pasted URL is reduced to its host name first, so ``https://Example.com/x``
  becomes ``example.com``;
* single-label names and names under internal / reserved suffixes
  (``.local``, ``.lan``, ``.internal``, ``home.arpa`` …) unless the caller
  explicitly allows internal names. Public discovery (116.9) never runs for an
  internal name, allowed or not.

Internationalised names are converted with UTS #46 (the ``idna`` package that
``requests`` already depends on), so ``bücher.example`` is stored as
``xn--bcher-kva.example``; ``display_name()`` turns it back for the UI.
"""
import ipaddress
import re
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError

MAX_NAME_LENGTH = 253
LABEL_RE = re.compile(r'^(?!-)[a-z0-9-]{1,63}(?<!-)$')

# Suffixes that never resolve on the public internet (RFC 6761, RFC 6762,
# RFC 8375, ICANN name-collision guidance and common private conventions).
INTERNAL_SUFFIXES = (
    'local', 'localhost', 'localdomain', 'internal', 'intranet', 'private', 'lan', 'home', 'corp',
    'test', 'invalid', 'example', 'onion', 'home.arpa', 'in-addr.arpa', 'ip6.arpa', 'arpa',
)


def _strip_to_host(raw):
    value = (raw or '').strip()
    if '://' in value:
        try:
            parts = urlsplit(value)
        except ValueError:
            raise ValidationError('Enter a domain name, not a URL that cannot be parsed.')
        if parts.username or parts.password:
            raise ValidationError('A domain name cannot contain user information.')
        value = parts.hostname or ''
    return value


def is_internal_name(ascii_name):
    """True for single-label names and names under an internal suffix."""
    name = (ascii_name or '').lower().rstrip('.')
    if '.' not in name:
        return True
    return any(name == s or name.endswith('.' + s) for s in INTERNAL_SUFFIXES)


def _looks_like_ip(value):
    candidate = value.strip('[]')
    try:
        ipaddress.ip_address(candidate)
        return True
    except ValueError:
        pass
    last = value.rstrip('.').rsplit('.', 1)[-1]
    # WHATWG: a host whose last label is numeric (decimal, 0x hex, octal) is IPv4.
    return bool(last) and bool(re.fullmatch(r'(0x[0-9a-f]*|[0-9]+)', last, re.I))


def normalize_domain(raw, *, allow_internal=False):
    """Return the normalised ASCII form of ``raw`` or raise ValidationError."""
    value = _strip_to_host(raw)
    if not value:
        raise ValidationError('Enter a domain name.')
    if _looks_like_ip(value):
        raise ValidationError('Enter a domain name, not an IP address.')
    if any(ch in value for ch in ' /\\@:?#%'):
        raise ValidationError('A domain name contains only letters, digits, hyphens and dots.')
    value = value.rstrip('.')
    if value.startswith('*.'):
        raise ValidationError('Enter the domain itself, not a wildcard.')
    try:
        import idna
        ascii_name = idna.encode(value, uts46=True, transitional=False).decode('ascii')
    except ImportError:  # pragma: no cover - idna ships with requests
        try:
            ascii_name = value.encode('idna').decode('ascii')
        except UnicodeError:
            raise ValidationError('This is not a valid domain name.')
    except Exception:
        raise ValidationError('This is not a valid domain name.')
    ascii_name = ascii_name.lower()
    if len(ascii_name) > MAX_NAME_LENGTH:
        raise ValidationError('A domain name is at most 253 characters long.')
    labels = ascii_name.split('.')
    if any(not LABEL_RE.match(label) for label in labels):
        raise ValidationError('Each part of a domain name is 1–63 letters, digits or hyphens, '
                              'and does not start or end with a hyphen.')
    if labels[-1].isdigit():
        raise ValidationError('Enter a domain name, not an IP address.')
    if is_internal_name(ascii_name) and not allow_internal:
        raise ValidationError('This is an internal or reserved name. Tick "internal name" to record it; '
                              'public discovery never runs for internal names.')
    return ascii_name


def display_name(ascii_name):
    """The Unicode form of a stored name, for display only."""
    if not ascii_name or 'xn--' not in ascii_name:
        return ascii_name
    try:
        import idna
        return idna.decode(ascii_name)
    except Exception:
        return ascii_name


def validate_web_url(value):
    """Portal URLs: http or https only (URLField alone also accepts ftp)."""
    if not value:
        return
    scheme = urlsplit(value).scheme.lower()
    if scheme not in ('http', 'https'):
        raise ValidationError('Only http:// and https:// links are allowed.')
