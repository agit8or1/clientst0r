"""152.14 Management portal links for integration connections.

Every connection can name the web console it is managed in
(`management_portal_url`; the RMM connection keeps its existing
`console_base_url`, the backup connection its `console_url`). The dashboard
integration strip and the integration health page open that console in a new
tab. Resolution, first match wins:

1. the address an administrator stored on the connection (validated again
   every time it is drawn: a value written around the form is never linked);
2. the provider's fixed, public console (Microsoft 365 admin center,
   QuickBooks Online, Stripe Dashboard, ...), or the connection's own
   instance address when, for that provider, the configured instance *is* the
   console (Halo PSA, ITFlow, Jamf Pro, SentinelOne, an Omada controller, ...)
   — reduced to its https origin, so no path or query is carried over;
3. otherwise no external link: callers open the connection's page in
   Clientst0r.

Rules: https only, except plain http for a LAN appliance when the
administrator ticked "allow http" on save (and then only while the host is a
private address or a local name); never a user name, password, token or
signature in the link; never a stored credential value of the connection.
Nothing here calls the provider.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import parse_qsl, urlsplit

from django.core.exceptions import ValidationError
from django.db import models

PORTAL_URL_HELP = ('The web console this connection is managed in (opened in a new tab from the dashboard). '
                   'Leave blank to use the provider\'s standard console, or this connection\'s page in '
                   'Clientst0r when there is none. https only; never include a password or token.')

MAX_URL = 500


def portal_url_field():
    """The per-connection management portal address. Validated by
    validate_portal_url (forms) and resolve() (every time it is drawn);
    never used to call an API."""
    return models.URLField('Management portal URL', max_length=MAX_URL, blank=True, default='',
                           help_text=PORTAL_URL_HELP)


# Which model field holds the stored portal address, per health source
# (e-mail intake mailboxes and connected applications since 152.50).
FIELD_BY_SOURCE = {
    'rmm': 'console_base_url',
    'backup': 'console_url',
    'psa': 'management_portal_url',
    'mdm': 'management_portal_url',
    'security': 'management_portal_url',
    'accounting': 'management_portal_url',
    'distributor': 'management_portal_url',
    'unifi': 'management_portal_url',
    'omada': 'management_portal_url',
    'grandstream': 'management_portal_url',
    'm365': 'management_portal_url',
    'warranty': 'management_portal_url',
    'tax': 'management_portal_url',
    'payment': 'management_portal_url',
    'email': 'management_portal_url',
    'connect': 'management_portal_url',
}

# Fixed, public consoles: the same address for every customer of the
# provider. Regional or tenant-specific consoles are deliberately absent.
PROVIDER_DEFAULTS = {
    ('m365', ''): 'https://admin.microsoft.com/',
    ('accounting', 'quickbooks_online'): 'https://qbo.intuit.com/',
    ('accounting', 'xero'): 'https://go.xero.com/',
    ('accounting', 'freshbooks'): 'https://my.freshbooks.com/',
    ('accounting', 'wave'): 'https://my.waveapps.com/',
    ('payment', 'stripe'): 'https://dashboard.stripe.com/',
    ('payment', 'gocardless'): 'https://manage.gocardless.com/',
    ('tax', 'taxjar'): 'https://app.taxjar.com/',
    ('tax', 'avalara'): 'https://admin.avalara.com/',
    ('mdm', 'intune'): 'https://intune.microsoft.com/',
    ('mdm', 'abm'): 'https://business.apple.com/',
    ('security', 'defender'): 'https://security.microsoft.com/',
    ('security', 'sophos_central'): 'https://central.sophos.com/',
    ('security', 'threatlocker'): 'https://portal.threatlocker.com/',
    ('distributor', 'pax8'): 'https://app.pax8.com/',
    ('unifi', 'cloud'): 'https://unifi.ui.com/',
    ('email', 'graph'): 'https://admin.exchange.microsoft.com/',
}

# (source, provider) whose configured instance address is the web console.
# '*' = every provider of the source. The value is the attribute read.
INSTANCE_IS_CONSOLE = {
    ('psa', 'halo_psa'): 'base_url',
    ('psa', 'itflow'): 'base_url',
    ('psa', 'alga_psa'): 'base_url',
    ('psa', 'freshservice'): 'base_url',
    ('psa', 'zendesk'): 'base_url',
    ('mdm', 'jamf'): 'base_url',
    ('security', 'sentinelone'): 'base_url',
    ('backup', 'pbs'): 'base_url',
    ('backup', 'comet'): 'base_url',
    ('unifi', 'self_hosted'): 'host',
    ('omada', '*'): 'host',
    ('grandstream', '*'): 'host',
    ('connect', '*'): 'base_url',
}

# Query parameter names that carry a secret.
_SECRET_PARAM = re.compile(
    r'(?i)(pass|pwd|secret|token|key|auth|sig|signature|session|sid|code|credential|bearer|jwt|otp)')
_LAN_NETS = tuple(ipaddress.ip_network(n) for n in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10', '169.254.0.0/16', '127.0.0.0/8',
    'fc00::/7', 'fe80::/10', '::1/128'))
_LOCAL_SUFFIXES = ('.local', '.lan', '.internal', '.home.arpa', '.localdomain', '.corp', '.intranet')


def provider_key(source_key, conn):
    if source_key == 'unifi':
        return 'cloud' if (getattr(conn, 'mode', '') or '').lower() == 'cloud' else 'self_hosted'
    if source_key == 'email':
        return (getattr(conn, 'source', '') or '').lower()
    for attr in ('provider_type', 'provider'):
        value = getattr(conn, attr, None)
        if isinstance(value, str) and value:
            return value
    return ''


def is_lan_host(host) -> bool:
    """A private / link-local / loopback address, or a single-label or local
    domain name: an appliance on the MSP or customer network."""
    host = (host or '').strip('[]').lower().rstrip('.')
    if not host:
        return False
    try:
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(host)
    except ValueError:
        return '.' not in host or host.endswith(_LOCAL_SUFFIXES)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # An explicit list: ipaddress.is_private also counts documentation and
    # other reserved ranges (e.g. 203.0.113.0/24), which are not a LAN.
    return any(ip in net for net in _LAN_NETS if net.version == ip.version)


def validate_portal_url(value, *, allow_http=False, secrets=()) -> str:
    """The cleaned address ('' for blank) or ValidationError."""
    from core.menu_links import validate_menu_url
    url = (value or '').strip()
    if not url:
        return ''
    if len(url) > MAX_URL:
        raise ValidationError(f'The address is longer than {MAX_URL} characters.')
    if url.startswith('/'):
        raise ValidationError('Enter the full address of the console, for example https://console.example.com/.')
    url = validate_menu_url(url)   # spaces, control characters, user info, scheme, host
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme != 'https':
        if not allow_http:
            raise ValidationError('Use an https:// address. Plain http is allowed only for an appliance on your '
                                  'own network, with "Allow http" ticked.')
        if not is_lan_host(parts.hostname):
            raise ValidationError('Plain http is allowed only for an appliance on your own network (a private '
                                  'address or a local name). Use https:// for anything else.')
    for name, val in parse_qsl(parts.query, keep_blank_values=True):
        if _SECRET_PARAM.search(name):
            raise ValidationError('Remove the query parameter "%s": a portal link may not carry a password, '
                                  'token, key or signature.' % name[:40])
    if parts.fragment and _SECRET_PARAM.search(parts.fragment):
        raise ValidationError('Remove the part after "#": a portal link may not carry a token.')
    for secret in secrets or ():
        if secret and len(secret) >= 4 and secret in url:
            raise ValidationError('The address contains one of this connection\'s stored credentials. '
                                  'Enter the console address only.')
    return url


def _secrets_of(conn):
    try:
        from .health import credential_values
        values = credential_values(conn)
    except Exception:
        values = []
    # 152.50: an IMAP mailbox keeps its password outside get_credentials();
    # compared only, never shown, logged or stored.
    getter = getattr(conn, 'get_password', None)
    if callable(getter) and getattr(conn, 'encrypted_password', None):
        try:
            pw = getter()
        except Exception:
            pw = ''
        if isinstance(pw, str) and len(pw) >= 4:
            values.append(pw)
    return values


def _origin(url, *, allow_lan_http=False):
    """'scheme://host[:port]/' of a configured address, https only (http for
    a LAN host when allowed); '' otherwise. Path, query, fragment dropped."""
    if not url or not isinstance(url, str):
        return ''
    try:
        p = urlsplit(url.strip())
        port = p.port
    except ValueError:
        return ''
    scheme = (p.scheme or '').lower()
    if not p.hostname or p.username or p.password:
        return ''
    if scheme != 'https' and not (scheme == 'http' and allow_lan_http and is_lan_host(p.hostname)):
        return ''
    host = p.hostname.lower()
    if ':' in host:
        host = f'[{host}]'
    default_port = 443 if scheme == 'https' else 80
    return f'{scheme}://{host}{":%d" % port if port and port != default_port else ""}/'


def stored_url(source_key, conn) -> str:
    field = FIELD_BY_SOURCE.get(source_key)
    return (getattr(conn, field, '') or '').strip() if field else ''


def _rmm_console(conn):
    try:
        from core.app_switcher import _rmm_origin
        return _rmm_origin(conn)
    except Exception:
        return ''


def resolve(source_key, conn) -> dict:
    """{'url', 'kind', 'label'}: kind is 'custom', 'default', 'instance' or ''
    (no external console: open the connection's page in Clientst0r)."""
    secrets = None
    stored = stored_url(source_key, conn)
    if stored:
        secrets = _secrets_of(conn)
        try:
            # http stays valid only for a LAN host (it could only be saved
            # with "Allow http" ticked).
            url = validate_portal_url(stored, allow_http=True, secrets=secrets)
            return {'url': url, 'kind': 'custom', 'label': 'Management portal'}
        except ValidationError:
            pass
    if source_key == 'rmm':
        url = _rmm_console(conn)
        if url:
            return {'url': url, 'kind': 'instance', 'label': 'RMM console'}
    provider = provider_key(source_key, conn)
    default = PROVIDER_DEFAULTS.get((source_key, provider)) or PROVIDER_DEFAULTS.get((source_key, ''))
    if default:
        return {'url': default, 'kind': 'default', 'label': 'Provider console'}
    attr = INSTANCE_IS_CONSOLE.get((source_key, provider)) or INSTANCE_IS_CONSOLE.get((source_key, '*'))
    if attr:
        origin = _origin(getattr(conn, attr, '') or '')
        if origin:
            if secrets is None:
                secrets = _secrets_of(conn)
            if not any(s and len(s) >= 4 and s in origin for s in secrets):
                return {'url': origin, 'kind': 'instance', 'label': 'Console'}
    return {'url': '', 'kind': '', 'label': ''}
