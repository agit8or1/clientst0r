"""
Outbound HTTP with SSRF protection.

Use `fetch_public_url()` whenever a URL that a user typed is fetched
server-side. It refuses anything that is not a public http(s) address on
port 80 or 443.

Integrations and monitors that talk to an operator-configured endpoint use
`guard_session()` on their requests.Session with an `OutboundPolicy`:

  * `configured_service_policy()` — PSA/RMM/accounting/distributor APIs and
    website monitors. Public addresses on any port; internal addresses only
    when ALLOW_PRIVATE_IP_INTEGRATIONS is on.
  * `lan_controller_policy()` — UniFi, Omada and Grandstream controllers,
    which normally live on the LAN. RFC1918/ULA/CGNAT addresses are always
    allowed; loopback and link-local follow the setting.

Cloud metadata endpoints and non-unicast addresses are blocked under every
policy, including with the setting on.

Two layers, because either one alone can be bypassed:

  * `validate_public_url()` checks the URL text: scheme, credentials, port,
    hostname, and literal IPs in any spelling. It runs on the original URL
    and again on every redirect target.

  * `_GuardedConnectionMixin._new_conn()` is the authoritative check. It
    runs at socket-open time inside urllib3. It resolves the hostname once,
    refuses if *any* resolved address is non-public, connects to the
    already-validated IP literal (so no second DNS lookup can rebind it),
    and re-checks the connected peer. The hostname stays on the connection,
    so SNI, certificate verification and the Host header are unchanged.

`fetch_public_url` follows redirects manually (max `MAX_REDIRECTS`),
ignores proxies and .netrc, and reads the body in chunks under a byte cap
and a wall-clock deadline. The deadline is enforced at the socket: every
socket opened or reused while it runs is shut down when it passes, so a
server that drips bytes slower than the per-read timeout cannot hold the
worker past it. Opening a connection counts too: each address is tried for
at most the time that is left, and neither an attempt nor a retry starts
after the deadline. `guard_session(..., total_timeout=N)` applies the same
deadline to every request on a guarded session. A guarded session lets requests follow redirects
as usual; each hop opens its connection through the guard. A guarded
session refuses to use a proxy, because the proxy would do the DNS lookup.
"""
import copy
import functools
import ipaddress
import os
import socket
import threading
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NameResolutionError, NewConnectionError
from urllib3.util import connection as urllib3_connection
from urllib3.util.retry import Retry
from urllib3.util.timeout import Timeout

ALLOWED_SCHEMES = frozenset({'http', 'https'})
ALLOWED_PORTS = frozenset({80, 443})
MAX_REDIRECTS = 3
MAX_URL_LENGTH = 2048
DEFAULT_MAX_BYTES = 2 * 1024 * 1024
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 10
TOTAL_TIMEOUT = 25

HTML_CONTENT_TYPES = frozenset({'text/html', 'application/xhtml+xml', 'text/plain'})

_BLOCKED_HOSTNAMES = frozenset({
    'localhost', 'localhost.localdomain', 'ip6-localhost', 'ip6-loopback',
    'metadata', 'metadata.google.internal', 'instance-data',
})

# Explicit list on top of the `ipaddress` flags, so protection does not
# depend on which ranges a given Python release classifies as global.
_BLOCKED_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    # IPv4
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16',
    '172.16.0.0/12', '192.0.0.0/24', '192.0.2.0/24', '192.88.99.0/24',
    '192.168.0.0/16', '198.18.0.0/15', '198.51.100.0/24', '203.0.113.0/24',
    '224.0.0.0/4', '240.0.0.0/4', '255.255.255.255/32',
    # Azure WireServer: a public-range address that only answers the VM itself.
    '168.63.129.16/32',
    # IPv6
    '::/128', '::1/128', '::ffff:0:0/96', '64:ff9b:1::/48', '100::/64',
    '2001::/23', '2001:db8::/32', '2002::/16', '3fff::/20', 'fc00::/7',
    'fe80::/10', 'fec0::/10', 'ff00::/8',
))
_NAT64_PREFIX = ipaddress.ip_network('64:ff9b::/96')

# Ranges a LAN-controller policy may reach without the operator opt-in.
_LAN_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10', 'fc00::/7',
))

# Blocked under every policy: instance-metadata / credential endpoints
# (AWS, ECS, GCP, Azure and its WireServer, Oracle, Alibaba) and addresses that are not unicast.
_ALWAYS_BLOCKED_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    '0.0.0.0/8', '169.254.169.254/32', '169.254.170.2/32', '169.254.170.23/32',
    '192.0.0.192/32', '100.100.100.200/32', '224.0.0.0/4', '240.0.0.0/4',
    '255.255.255.255/32', '::/128', 'fd00:ec2::254/128', 'ff00::/8',
    '168.63.129.16/32', 'fd20:ce::254/128',
))
_ALWAYS_BLOCKED_HOSTNAMES = frozenset({'metadata', 'metadata.google.internal', 'instance-data'})
_LAN_SUFFIXES = ('.local', '.localdomain', '.internal', '.home.arpa', '.lan')


class UnsafeURLError(ValueError):
    """The URL or the address it leads to is not allowed. Message is for logs only."""


class BlockedDestinationError(UnsafeURLError, requests.exceptions.ConnectionError):
    """Raised by a guarded session when the guard refuses a connection.

    Also a requests ConnectionError, so existing `except requests...` handlers
    in integrations report it as a failed connection without changes.
    """

    def __init__(self, *args, request=None, response=None):
        requests.exceptions.ConnectionError.__init__(self, *args, request=request, response=response)


class DestinationChangedError(UnsafeURLError):
    """A resolved or connected address is outside the approved (pinned) set."""

    def __init__(self, message, addresses=()):
        super().__init__(message)
        self.addresses = list(addresses)


class SpkiMismatchError(UnsafeURLError):
    """The server's certificate key is not one of the pinned SPKI digests."""

    def __init__(self, message, digest=''):
        super().__init__(message)
        self.digest = digest


def _in_pinned(value, pinned) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip.version == net.version and ip in net for net in pinned)


def spki_sha256(der_cert: bytes) -> str:
    """base64(SHA-256(SubjectPublicKeyInfo)) of a DER certificate."""
    import base64
    import hashlib
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_der_x509_certificate(der_cert)
    spki = cert.public_key().public_bytes(serialization.Encoding.DER,
                                          serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


class FetchError(Exception):
    """The fetch failed (timeout, connection, status, size, content). Message is for logs only."""


@dataclass(frozen=True)
class OutboundPolicy:
    """What a guarded connection may reach.

    allow_lan:      RFC1918, CGNAT and IPv6 ULA addresses.
    allow_local:    additionally loopback, link-local and every other
                    non-public range (the ALLOW_PRIVATE_IP_INTEGRATIONS opt-in).
    allowed_ports:  None means any port.

    pinned:         None (default: every other caller) or a frozenset of
                    ip_network objects. When set, EVERY resolved address and
                    the connected peer must lie inside it, on top of the
                    checks above (approved destinations, Agit8or Connect).
    spki_pins:      None or a frozenset of base64 SHA-256 digests of the
                    leaf certificate's SubjectPublicKeyInfo; checked after
                    the TLS handshake (HTTPS only).

    Metadata endpoints and non-unicast addresses are refused regardless.
    """
    allow_lan: bool = False
    allow_local: bool = False
    allowed_ports: Optional[frozenset] = ALLOWED_PORTS
    pinned: Optional[frozenset] = None
    spki_pins: Optional[frozenset] = None


PUBLIC_WEB = OutboundPolicy()


def _private_ips_opted_in() -> bool:
    from django.conf import settings
    return bool(getattr(settings, 'ALLOW_PRIVATE_IP_INTEGRATIONS', False))


def configured_service_policy() -> OutboundPolicy:
    """Operator-configured API endpoints and monitors: any port, internal only on opt-in."""
    opted_in = _private_ips_opted_in()
    return OutboundPolicy(allow_lan=opted_in, allow_local=opted_in, allowed_ports=None)


def lan_controller_policy() -> OutboundPolicy:
    """Self-hosted network controllers: the LAN is the normal place for them."""
    return OutboundPolicy(allow_lan=True, allow_local=_private_ips_opted_in(), allowed_ports=None)


@dataclass
class FetchResult:
    url: str
    status_code: int
    content_type: str
    text: str


def is_public_ip(value) -> bool:
    """True only for globally routable unicast addresses."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False

    if ip.version == 6:
        if ip.scope_id:
            return False
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip in _NAT64_PREFIX:
            return is_public_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip.is_site_local:
            return False

    if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_unspecified or ip.is_reserved or not ip.is_global):
        return False
    return not any(ip in net for net in _BLOCKED_NETWORKS)


def is_allowed_ip(value, policy: OutboundPolicy = PUBLIC_WEB) -> bool:
    """True if `policy` may connect to this address."""
    if is_public_ip(value):
        return True
    if not (policy.allow_lan or policy.allow_local):
        return False
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64_PREFIX:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if any(ip in net for net in _ALWAYS_BLOCKED_NETWORKS):
        return False
    if policy.allow_local:
        return True
    return any(ip in net for net in _LAN_NETWORKS)


def _looks_like_ipv4(host: str) -> bool:
    """WHATWG rule: a host whose last label is numeric is parsed as IPv4.

    Catches decimal (2130706433), hex (0x7f.1), octal (0177.0.0.1) and
    shortened (127.1) forms that resolvers accept but that are not
    canonical dotted quads.
    """
    last = host.rsplit('.', 1)[-1]
    if last.isdigit():
        return True
    return last.startswith('0x') and all(c in '0123456789abcdef' for c in last[2:])


def validate_public_url(url) -> str:
    """Check the URL text. Returns the stripped URL or raises UnsafeURLError.

    This is not sufficient on its own; DNS is re-checked at connect time.
    """
    return validate_url(url, PUBLIC_WEB)


def validate_url(url, policy: OutboundPolicy) -> str:
    """`validate_public_url` under an arbitrary policy."""
    if not isinstance(url, str):
        raise UnsafeURLError('URL must be a string')
    url = url.strip()
    if not url:
        raise UnsafeURLError('URL is empty')
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeURLError('URL too long')
    if any(ord(c) <= 0x20 or ord(c) == 0x7f or c == '\\' for c in url):
        raise UnsafeURLError('URL contains whitespace, control or backslash characters')

    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise UnsafeURLError(f'Malformed URL: {e}') from None

    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeURLError(f'Scheme not allowed: {parts.scheme!r}')
    if not parts.netloc or '@' in parts.netloc:
        raise UnsafeURLError('URL must have a host and no embedded credentials')
    if port is not None and policy.allowed_ports is not None and port not in policy.allowed_ports:
        raise UnsafeURLError(f'Port not allowed: {port}')

    host = (parts.hostname or '').lower()
    if host.endswith('.'):
        host = host[:-1]
    if not host or host.endswith('.') or '%' in host:
        raise UnsafeURLError('Invalid hostname')

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        if not is_allowed_ip(literal, policy):
            raise UnsafeURLError(f'Address not allowed: {host}')
        return url

    if ':' in host or _looks_like_ipv4(host):
        raise UnsafeURLError(f'Non-canonical IP address: {host}')
    lan_name = host.endswith(_LAN_SUFFIXES)
    local_name = (host in _BLOCKED_HOSTNAMES or host.endswith('.localhost')
                  or (host.endswith('.arpa') and not lan_name))
    if (host in _ALWAYS_BLOCKED_HOSTNAMES
            or (local_name and not policy.allow_local)
            or (lan_name and not (policy.allow_lan or policy.allow_local))):
        raise UnsafeURLError(f'Hostname not allowed: {host}')
    try:
        host.encode('idna')
    except UnicodeError:
        raise UnsafeURLError('Invalid hostname') from None
    return url


def resolve_public_addresses(host: str, port: int, policy: OutboundPolicy = PUBLIC_WEB) -> list:
    """Resolve `host` and return its addresses, or raise if any is non-public.

    Rejecting on *any* blocked record (not just the first) stops a name that
    publishes one public and one internal address.
    """
    host = host.strip('[]').rstrip('.')
    infos = socket.getaddrinfo(host, port, urllib3_connection.allowed_gai_family(), socket.SOCK_STREAM)
    addresses = []
    for info in infos:
        ip = info[4][0]
        if not is_allowed_ip(ip, policy):
            raise UnsafeURLError(f'{host} resolves to an address this connection may not use')
        if ip not in addresses:
            addresses.append(ip)
    if not addresses:
        raise UnsafeURLError(f'{host} did not resolve')
    return addresses


class TotalDeadlineExceeded(requests.Timeout):
    """A guarded request ran past its total (wall-clock) deadline.

    A requests.Timeout, so existing `except requests.Timeout` and
    `except requests.RequestException` handlers catch it unchanged.
    """


class _DeadlineReached(Exception):
    """Internal: a total deadline of this thread passed, so nothing new may
    start. Not an OSError or a urllib3 error, because urllib3 would retry
    those; the adapter turns it into TotalDeadlineExceeded."""


_active_deadlines = threading.local()


def _register_with_active_deadlines(sock):
    for deadline in getattr(_active_deadlines, 'stack', ()):
        deadline.register(sock)


class _SocketDeadline:
    """Wall-clock deadline for one guarded request (or one fetch, redirects
    included). While it is active in this thread, every socket a guarded
    connection opens or reuses is registered (as a duplicate descriptor, so
    closing it never touches a reused number); when the deadline passes a
    timer shuts the sockets down, which interrupts a blocked connect, send
    or read in the worker. Per-read socket timeouts alone do not bound a
    server that sends one byte just inside each timeout."""

    def __init__(self, seconds: float):
        self.seconds = float(seconds)
        self.ends = time.monotonic() + self.seconds
        self.expired = False
        self._socks = []
        self._lock = threading.Lock()
        self._done = False
        self._timer = threading.Timer(max(self.seconds, 0.0), self._fire)
        self._timer.daemon = True

    def __enter__(self):
        stack = getattr(_active_deadlines, 'stack', None)
        if stack is None:
            stack = _active_deadlines.stack = []
        stack.append(self)
        self._timer.start()
        return self

    def remaining(self) -> float:
        return self.ends - time.monotonic()

    def passed(self) -> bool:
        if not self.expired and self.remaining() <= 0:
            self.expired = True
        return self.expired

    def register(self, sock):
        # A TLS socket refuses dup(), so the descriptor itself is duplicated.
        # Shutting that down ends the connection below the TLS layer.
        try:
            fd = os.dup(sock.fileno())
        except (OSError, AttributeError):
            return
        try:
            dup = socket.socket(fileno=fd)
        except OSError:
            os.close(fd)
            return
        with self._lock:
            if self._done:
                dup.close()
                return
            self._socks.append(dup)
            if self.expired:
                self._shutdown(dup)

    @staticmethod
    def _shutdown(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _fire(self):
        with self._lock:
            if self._done:
                return
            self.expired = True
            for sock in self._socks:
                self._shutdown(sock)

    def __exit__(self, *exc):
        self._timer.cancel()
        stack = getattr(_active_deadlines, 'stack', [])
        if self in stack:
            stack.remove(self)
        with self._lock:
            self._done = True
            socks, self._socks = self._socks, []
        for sock in socks:
            try:
                sock.close()
            except OSError:
                pass
        return False


def _time_left() -> float | None:
    """Seconds left of the tightest deadline active in this thread, None
    without one. Raises _DeadlineReached once it has passed."""
    stack = getattr(_active_deadlines, 'stack', None)
    if not stack:
        return None
    deadline = min(stack, key=lambda d: d.ends)
    left = deadline.remaining()
    if left <= 0:
        raise _DeadlineReached(f'Request exceeded its total deadline of {deadline.seconds:g} seconds')
    return left


class _DeadlineRetry(Retry):
    """A Retry whose pause between attempts ends with the active deadline."""

    @classmethod
    def adopt(cls, retry: Retry) -> Retry:
        """`retry` with the same settings; a caller's own subclass is left alone."""
        if type(retry) is not Retry:
            return retry
        adopted = copy.copy(retry)
        adopted.__class__ = cls  # Retry.new() keeps the class for later attempts
        return adopted

    def sleep(self, response=None):
        left = _time_left()
        if left is None:
            return super().sleep(response)
        pause = self.get_retry_after(response) if self.respect_retry_after_header and response else None
        time.sleep(min(pause or self.get_backoff_time(), left))
        _time_left()


class _GuardedConnectionMixin:
    """Replaces urllib3's resolve-and-connect with a validated one."""

    _policy = PUBLIC_WEB

    def _connect_first(self, addresses):
        """A socket to the first address that answers, within the active deadline."""
        last_error = None
        for ip in addresses:
            left = _time_left()
            try:
                return self._connect_to(ip, left)
            except TimeoutError as e:
                last_error = ConnectTimeoutError(self, f'Connection to {self.host} timed out')
                last_error.__cause__ = e
            except OSError as e:
                last_error = NewConnectionError(self, f'Failed to establish a new connection: {e}')
        _time_left()  # out of time: say so, which also stops urllib3's retries
        raise last_error

    def _connect_to(self, ip, left):
        timeout = self.timeout
        own = Timeout.resolve_default_timeout(timeout)  # seconds, or None for no limit
        shortened = left is not None and (own is None or left < own)
        # An IP literal: create_connection's getaddrinfo is purely
        # numeric here, so DNS is not consulted a second time.
        sock = urllib3_connection.create_connection(
            (ip, self.port), left if shortened else timeout,
            source_address=self.source_address,
            socket_options=self.socket_options,
        )
        if shortened:
            # Only the connect was shortened; from here the registered
            # socket is ended by the deadline itself.
            sock.settimeout(own)
        return sock

    def _new_conn(self):
        policy = self._policy
        if policy.allowed_ports is not None and self.port not in policy.allowed_ports:
            raise UnsafeURLError(f'Port not allowed: {self.port}')
        _time_left()  # no name lookup after the deadline either
        try:
            addresses = resolve_public_addresses(self._dns_host, self.port, policy)
        except socket.gaierror as e:
            raise NameResolutionError(self.host, self, e) from e
        if policy.pinned is not None:
            outside = [ip for ip in addresses if not _in_pinned(ip, policy.pinned)]
            if outside:
                # Refused before any byte is sent: DNS now points elsewhere.
                raise DestinationChangedError(f'{self.host} resolves to an address outside the approved set',
                                              addresses)

        sock = self._connect_first(addresses)
        try:
            peer = sock.getpeername()[0]
        except OSError as e:
            sock.close()
            raise NewConnectionError(self, f'Could not read peer address: {e}') from e
        if peer not in addresses or not is_allowed_ip(peer, policy):
            sock.close()
            raise UnsafeURLError('Connected peer is not an allowed address')
        if policy.pinned is not None and not _in_pinned(peer, policy.pinned):
            sock.close()
            raise DestinationChangedError('Connected peer is outside the approved set', [peer])
        _register_with_active_deadlines(sock)
        return sock

    def request(self, *args, **kwargs):
        # A pooled (reused) connection already has its socket: put it under
        # the deadline of the request now using it.
        if getattr(self, 'sock', None) is not None:
            _register_with_active_deadlines(self.sock)
        return super().request(*args, **kwargs)


class _GuardedHTTPConnection(_GuardedConnectionMixin, HTTPConnection):
    pass


class _GuardedHTTPSConnection(_GuardedConnectionMixin, HTTPSConnection):
    def connect(self):
        super().connect()
        pins = self._policy.spki_pins
        if pins:
            try:
                digest = spki_sha256(self.sock.getpeercert(binary_form=True))
            except Exception:
                digest = ''
            if digest not in pins:
                self.sock.close()
                raise SpkiMismatchError('Server certificate key does not match the pinned key', digest)


class _GuardedHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _GuardedHTTPConnection


class _GuardedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _GuardedHTTPSConnection


@functools.lru_cache(maxsize=None)
def _pool_classes(policy: OutboundPolicy) -> dict:
    if policy == PUBLIC_WEB:
        return {'http': _GuardedHTTPConnectionPool, 'https': _GuardedHTTPSConnectionPool}
    http_conn = type('_GuardedHTTPConnection', (_GuardedHTTPConnection,), {'_policy': policy})
    https_conn = type('_GuardedHTTPSConnection', (_GuardedHTTPSConnection,), {'_policy': policy})
    return {
        'http': type('_GuardedHTTPConnectionPool', (_GuardedHTTPConnectionPool,), {'ConnectionCls': http_conn}),
        'https': type('_GuardedHTTPSConnectionPool', (_GuardedHTTPSConnectionPool,), {'ConnectionCls': https_conn}),
    }


class GuardedHTTPAdapter(HTTPAdapter):
    """requests adapter whose every socket goes through the guard."""

    def __init__(self, *args, policy: OutboundPolicy = PUBLIC_WEB, total_timeout: Optional[float] = None,
                 **kwargs):
        self.policy = policy  # read by init_poolmanager, which super().__init__ calls
        # Wall-clock bound for each request (connect, send, headers and, for
        # non-streamed requests, the body). None keeps per-read timeouts only.
        self.total_timeout = total_timeout
        super().__init__(*args, **kwargs)
        self.max_retries = _DeadlineRetry.adopt(self.max_retries)

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = dict(_pool_classes(self.policy))

    def send(self, request, *args, **kwargs):
        if self.total_timeout is None:
            return self._guarded_send(request, *args, **kwargs)
        stream = kwargs.get('stream', args[0] if args else False)
        with _SocketDeadline(self.total_timeout) as deadline:
            try:
                response = self._guarded_send(request, *args, **kwargs)
                if not stream:
                    response.content  # read the body while the deadline holds
            except BlockedDestinationError:
                raise
            except Exception as e:
                # A socket shut down by the deadline surfaces as a connection,
                # protocol or TLS error: report the deadline instead.
                if deadline.passed():
                    raise TotalDeadlineExceeded(
                        f'Request exceeded its total deadline of {self.total_timeout:g} seconds',
                        request=request) from e
                raise
            # A body cut short by the deadline is never a complete answer.
            if not stream and deadline.passed():
                response.close()
                raise TotalDeadlineExceeded(
                    f'Request exceeded its total deadline of {self.total_timeout:g} seconds', request=request)
            return response

    def _guarded_send(self, request, *args, **kwargs):
        try:
            return super().send(request, *args, **kwargs)
        except BlockedDestinationError:
            raise
        except _DeadlineReached as e:
            raise TotalDeadlineExceeded(str(e), request=request) from e
        except UnsafeURLError as e:
            # Raised from e: callers that pin (Agit8or Connect) read the cause
            # (DestinationChangedError / SpkiMismatchError) for evidence.
            # Raised inside urllib3, outside its OSError handling, so it was
            # neither retried nor wrapped. Re-raise as a requests error here.
            raise BlockedDestinationError(str(e), request=request) from e

    def proxy_manager_for(self, *args, **kwargs):
        # Through a proxy the proxy does the DNS, and the guard would only
        # see the proxy's address.
        raise BlockedDestinationError('Proxies are not supported for guarded connections')


def build_guarded_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # ignore *_PROXY env vars and ~/.netrc
    adapter = GuardedHTTPAdapter(max_retries=0)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


def guard_session(session: requests.Session, policy: OutboundPolicy, max_retries=0,
                  total_timeout: Optional[float] = None) -> requests.Session:
    """Route every request on an existing session through the guard. Returns the session.

    Headers, cookies, auth and verify settings on the session are untouched.
    With ``total_timeout`` (seconds) each request is also bounded by a
    wall-clock deadline and raises TotalDeadlineExceeded (a requests.Timeout)
    when it passes; streamed bodies are read by the caller, outside it.
    """
    adapter = GuardedHTTPAdapter(policy=policy, max_retries=max_retries, total_timeout=total_timeout)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


def _read_capped(response, max_bytes: int, deadline: float) -> bytes:
    declared = response.headers.get('Content-Length')
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise FetchError(f'Declared Content-Length {declared} exceeds {max_bytes}')

    chunks, total = [], 0
    for chunk in response.iter_content(chunk_size=16384):
        total += len(chunk)
        if total > max_bytes:
            raise FetchError(f'Response exceeds {max_bytes} bytes')
        if time.monotonic() > deadline:
            raise FetchError('Total fetch deadline exceeded')
        chunks.append(chunk)
    return b''.join(chunks)


def fetch_public_url(
    url: str,
    *,
    headers: Optional[dict] = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    allowed_content_types=HTML_CONTENT_TYPES,
    total_timeout: float = TOTAL_TIMEOUT,
) -> FetchResult:
    """GET a public URL safely and return its decoded text.

    Raises UnsafeURLError for a disallowed destination (including via a
    redirect) and FetchError for every other failure. Neither message is
    meant for end users.
    """
    deadline = time.monotonic() + total_timeout
    current = url

    # The socket-level deadline covers every hop and every read: a server
    # dripping bytes inside one chunk is cut off when it passes.
    with _SocketDeadline(total_timeout) as socket_deadline, build_guarded_session() as session:
        for _hop in range(MAX_REDIRECTS + 1):
            current = validate_public_url(current)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchError('Total fetch deadline exceeded')
            timeout = (min(CONNECT_TIMEOUT, remaining), min(READ_TIMEOUT, remaining))

            try:
                response = session.get(
                    current, headers=headers, timeout=timeout,
                    allow_redirects=False, stream=True,
                )
            except UnsafeURLError:
                raise
            except requests.RequestException as e:
                if socket_deadline.passed():
                    raise FetchError('Total fetch deadline exceeded') from e
                if isinstance(e, requests.Timeout):
                    raise FetchError(f'Timed out: {e}') from e
                raise FetchError(f'Request failed: {e}') from e

            with response:
                if response.is_redirect:
                    current = urljoin(current, response.headers['Location'])
                    continue
                if response.status_code >= 400:
                    raise FetchError(f'Upstream returned HTTP {response.status_code}')
                if response.status_code != 200:
                    raise FetchError(f'Unexpected upstream status {response.status_code}')

                content_type = response.headers.get('Content-Type', '').split(';')[0].strip().lower()
                if allowed_content_types and content_type and content_type not in allowed_content_types:
                    raise FetchError(f'Unsupported content type {content_type!r}')

                try:
                    body = _read_capped(response, max_bytes, deadline)
                except FetchError:
                    raise
                except Exception as e:
                    if socket_deadline.passed():
                        raise FetchError('Total fetch deadline exceeded') from e
                    if isinstance(e, requests.RequestException):
                        raise FetchError(f'Failed reading body: {e}') from e
                    raise
                # A body that ended because the deadline shut the socket is
                # truncated, never a complete answer.
                if socket_deadline.passed():
                    raise FetchError('Total fetch deadline exceeded')

                if b'\x00' in body[:4096]:
                    raise FetchError('Response looks binary')
                encoding = response.encoding or 'utf-8'
                try:
                    text = body.decode(encoding, errors='replace')
                except LookupError:
                    text = body.decode('utf-8', errors='replace')
                return FetchResult(current, response.status_code, content_type, text)

    raise FetchError(f'More than {MAX_REDIRECTS} redirects')


# --- 119.4: guarded streamed downloads for intelligence feeds (AUDIT G7) -----------------------
#
# `fetch_public_url` returns decoded text and refuses binary bodies, so it
# cannot fetch the gzip / zip feeds (EPSS CSV, CVE List deltas, OSV bulk
# exports). `download_to_file` streams one URL to a file in a private
# temporary directory under every guard above, plus:
#
#   * the retry pattern of integrations.providers.base._create_session
#     (bounded retries with exponential backoff on 5xx; never on 429, whose
#     Retry-After is handed back to the caller instead of being slept on);
#   * a per-host token bucket (`host_bucket`), so no feed is polled harder
#     than its rate limit, whichever code calls it;
#   * redirects followed by hand and re-checked (URL text, optional host
#     allowlist, and the connect-time guard on every hop); credentials are
#     dropped on a hop to another host;
#   * a cap on the bytes received, a separate cap on the bytes a gzip / zip
#     body may expand to (decompression bomb), a member-count cap for zip
#     archives, and a content-type allowlist;
#   * conditional requests (ETag / Last-Modified) answered 304 as
#     "not modified" without a body.
# The file lives in a 0700 directory of its own; the caller removes it with
# `DownloadResult.cleanup()` (or uses the result as a context manager).

import os as _os
import shutil as _shutil
import tempfile as _tempfile
import zlib as _zlib
import zipfile as _zipfile

DOWNLOAD_MAX_BYTES = 200 * 1024 * 1024
DOWNLOAD_MAX_DECOMPRESSED = 1024 * 1024 * 1024
DOWNLOAD_MAX_RATIO = 200          # decompressed / compressed, per member
DOWNLOAD_MAX_ZIP_MEMBERS = 50000
DOWNLOAD_TOTAL_TIMEOUT = 300
DOWNLOAD_RETRIES = 3
DOWNLOAD_BACKOFF = 1.0
_CHUNK = 64 * 1024
FEED_CONTENT_TYPES = frozenset({
    'application/json', 'application/xml', 'text/xml', 'text/csv', 'text/plain', 'application/rss+xml',
    'application/atom+xml', 'application/gzip', 'application/x-gzip', 'application/zip',
    'application/x-zip-compressed', 'application/octet-stream',
})


class HTTPFailureDetails:
    """Mixin for an exception about a failed HTTP call: `status_code` / `retry_after` (seconds) when the
    server answered; `health_reason` uses the events.source_health vocabulary (82.7)."""

    def __init__(self, message, *, status_code=None, retry_after=None, health_reason=''):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        if health_reason:
            self.health_reason = health_reason


class DownloadError(HTTPFailureDetails, FetchError):
    """A download failed. `status_code` / `retry_after` (seconds) when the
    server answered; `health_reason` uses the events.source_health
    vocabulary (82.7) so the caller can classify it."""


class RateLimitedError(DownloadError):
    """The per-host token bucket (or the server's 429) says wait."""

    def __init__(self, message, *, retry_after=None, status_code=None):
        super().__init__(message, status_code=status_code, retry_after=retry_after, health_reason='rate_limited')


class TokenBucket:
    """A thread-safe token bucket: `rate_per_minute` tokens refill evenly,
    at most `burst` are kept. `acquire()` waits up to `max_wait` seconds for
    a token, else raises RateLimitedError (with the wait needed)."""

    def __init__(self, rate_per_minute: float, burst: Optional[int] = None, *, clock=time.monotonic,
                 sleep=time.sleep):
        if rate_per_minute <= 0:
            raise ValueError('rate_per_minute must be positive')
        self.rate = float(rate_per_minute) / 60.0
        self.capacity = float(burst if burst is not None else max(1, min(int(rate_per_minute), 10)))
        self.tokens = self.capacity
        self._clock = clock
        self._sleep = sleep
        self._updated = clock()
        self._lock = threading.Lock()

    def _refill(self):
        now = self._clock()
        self.tokens = min(self.capacity, self.tokens + (now - self._updated) * self.rate)
        self._updated = now

    def try_acquire(self) -> float:
        """Take a token and return 0, or return the seconds until one is free."""
        with self._lock:
            self._refill()
            if self.tokens >= 1:
                self.tokens -= 1
                return 0.0
            return (1 - self.tokens) / self.rate

    def acquire(self, max_wait: float = 0.0):
        waited = 0.0
        while True:
            wait = self.try_acquire()
            if wait <= 0:
                return
            if waited + wait > max_wait:
                raise RateLimitedError(f'Rate limit reached; next request allowed in {wait:.1f} s',
                                       retry_after=int(wait) + 1)
            self._sleep(wait)
            waited += wait


_host_buckets = {}
_host_buckets_lock = threading.Lock()


def host_bucket(host: str, rate_per_minute: float, burst: Optional[int] = None) -> TokenBucket:
    """The process-wide bucket of one host (re-created when its rate changes)."""
    key = (host or '').lower()
    with _host_buckets_lock:
        bucket = _host_buckets.get(key)
        if bucket is None or abs(bucket.rate * 60.0 - float(rate_per_minute)) > 1e-9:
            bucket = _host_buckets[key] = TokenBucket(rate_per_minute, burst)
        return bucket


def reset_host_buckets():
    with _host_buckets_lock:
        _host_buckets.clear()


@dataclass
class DownloadResult:
    url: str                     # the final URL (after redirects)
    status_code: int
    content_type: str = ''
    path: str = ''               # the body (decompressed when asked); '' when not modified
    directory: str = ''
    bytes_received: int = 0
    bytes_written: int = 0
    etag: str = ''
    last_modified: str = ''
    not_modified: bool = False
    members: tuple = ()          # zip: ((name, path), ...) of the extracted members

    def cleanup(self):
        if self.directory and _os.path.isdir(self.directory):
            _shutil.rmtree(self.directory, ignore_errors=True)
        self.path = ''
        self.members = ()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.cleanup()
        return False


def _download_session(policy: OutboundPolicy, retries: int, backoff: float, total_timeout: float):
    """A guarded session with the provider retry pattern (bounded, backoff,
    5xx only; 429 is returned to the caller, Retry-After is never slept on)."""
    from urllib3.util.retry import Retry
    session = requests.Session()
    session.trust_env = False
    retry = Retry(total=retries, connect=retries, read=retries, redirect=0, backoff_factor=backoff,
                  backoff_max=30, status_forcelist=[500, 502, 503, 504], allowed_methods=['GET', 'HEAD'],
                  respect_retry_after_header=False, raise_on_status=False)
    return guard_session(session, policy, max_retries=retry, total_timeout=None)


def _open_private(path: str):
    """A new file readable by the owner only (0600), whatever the umask."""
    return _os.fdopen(_os.open(path, _os.O_WRONLY | _os.O_CREAT | _os.O_EXCL, 0o600), 'wb')


def _private_dir(dest_dir: Optional[str]) -> str:
    path = _tempfile.mkdtemp(prefix='clientst0r-feed-', dir=dest_dir)
    _os.chmod(path, 0o700)
    return path


def _gunzip_capped(src: str, dst: str, max_out: int, max_ratio: float) -> int:
    """Decompress gzip (every concatenated member) from `src` into `dst`
    without ever producing more than `max_out` bytes or more than
    `max_ratio` times the compressed size (decompression bomb)."""
    limit = min(max_out, max(_os.path.getsize(src), 1) * max_ratio)
    written = 0
    with open(src, 'rb') as fin, _open_private(dst) as fout:
        d = _zlib.decompressobj(16 + _zlib.MAX_WBITS)
        fed = False
        pending = b''
        while True:
            if d.unconsumed_tail:
                data = d.unconsumed_tail
            elif pending:
                data, pending = pending, b''
            else:
                data = fin.read(_CHUNK)
                if not data:
                    break
            try:
                out = d.decompress(data, _CHUNK)
            except _zlib.error:
                raise DownloadError('Body is not valid gzip', health_reason='invalid_response') from None
            fed = True
            written += len(out)
            if written > limit:
                raise DownloadError('Compressed body expands beyond the allowed size',
                                    health_reason='invalid_response')
            fout.write(out)
            if d.eof:
                pending = d.unused_data
                d = _zlib.decompressobj(16 + _zlib.MAX_WBITS)
                fed = False
        if fed and not d.eof:
            raise DownloadError('Gzip body is truncated', health_reason='invalid_response')
    return written


def _unzip_capped(src: str, directory: str, max_out: int, max_ratio: float, max_members: int):
    """Extract every file member to numbered files (never the archive's own
    paths, so no traversal), capping the total output, the per-member ratio
    and the member count. Declared sizes are checked first and the actual
    bytes again while reading (a header can lie)."""
    try:
        archive = _zipfile.ZipFile(src)
    except _zipfile.BadZipFile as e:
        raise DownloadError(f'Body is not a valid zip archive: {e}', health_reason='invalid_response') from None
    members, total = [], 0
    with archive:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        if len(infos) > max_members:
            raise DownloadError(f'Zip archive has more than {max_members} members',
                                health_reason='invalid_response')
        if sum(i.file_size for i in infos) > max_out:
            raise DownloadError('Zip archive expands beyond the allowed size', health_reason='invalid_response')
        for n, info in enumerate(infos):
            if info.flag_bits & 0x1:
                raise DownloadError('Encrypted zip members are not supported', health_reason='invalid_response')
            out_path = _os.path.join(directory, f'member-{n:06d}')
            limit = max(info.compress_size, 1) * max_ratio
            size = 0
            with archive.open(info) as fin, _open_private(out_path) as fout:
                while True:
                    chunk = fin.read(_CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    total += len(chunk)
                    if total > max_out or size > limit:
                        raise DownloadError('Zip archive expands beyond the allowed size',
                                            health_reason='invalid_response')
                    fout.write(chunk)
            members.append((info.filename[:300], out_path))
    return tuple(members), total


def download_to_file(
    url: str,
    *,
    policy: OutboundPolicy = PUBLIC_WEB,
    headers: Optional[dict] = None,
    max_bytes: int = DOWNLOAD_MAX_BYTES,
    max_decompressed_bytes: int = DOWNLOAD_MAX_DECOMPRESSED,
    max_ratio: float = DOWNLOAD_MAX_RATIO,
    max_zip_members: int = DOWNLOAD_MAX_ZIP_MEMBERS,
    allowed_types=FEED_CONTENT_TYPES,
    decompress: Optional[str] = None,
    timeout: float = DOWNLOAD_TOTAL_TIMEOUT,
    connect_timeout: float = 10,
    read_timeout: float = 30,
    retries: int = DOWNLOAD_RETRIES,
    backoff: float = DOWNLOAD_BACKOFF,
    rate_per_minute: Optional[float] = None,
    rate_wait: float = 0.0,
    etag: str = '',
    last_modified: str = '',
    allowed_hosts=None,
    dest_dir: Optional[str] = None,
) -> DownloadResult:
    """GET `url` under `policy` and stream the body to a private temporary
    file (119.4, AUDIT G7).

    decompress: None (store as received), 'gzip', 'zip' or 'auto' (by content
    type or the gzip / zip magic bytes). A transfer `Content-Encoding: gzip`
    is always decoded under the same caps. `allowed_hosts`, when given, is
    the set of hostnames every hop (redirects included) must stay within.
    Raises UnsafeURLError for a refused destination, RateLimitedError when
    the bucket or the server (429) says wait, DownloadError otherwise.
    `headers` (e.g. an API key) are sent only to the first URL's host.
    """
    if decompress not in (None, 'gzip', 'zip', 'auto'):
        raise ValueError(f'unknown decompress mode {decompress!r}')
    allowed = {h.lower() for h in allowed_hosts} if allowed_hosts else None
    deadline = time.monotonic() + timeout
    current = validate_url(url, policy)
    origin_host = (urlsplit(current).hostname or '').lower()
    base_headers = dict(headers or {})
    base_headers.setdefault('Accept-Encoding', 'identity')
    if etag:
        base_headers['If-None-Match'] = etag
    if last_modified:
        base_headers['If-Modified-Since'] = last_modified
    directory = _private_dir(dest_dir)
    try:
        with _SocketDeadline(timeout) as socket_deadline, \
                _download_session(policy, retries, backoff, timeout) as session:
            for _hop in range(MAX_REDIRECTS + 1):
                current = validate_url(current, policy)
                host = (urlsplit(current).hostname or '').lower()
                if allowed is not None and host not in allowed:
                    raise UnsafeURLError(f'Host not allowed for this source: {host}')
                if rate_per_minute:
                    host_bucket(host, rate_per_minute).acquire(max_wait=rate_wait)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DownloadError('Total download deadline exceeded', health_reason='timeout')
                hop_headers = dict(base_headers)
                if host != origin_host:
                    # Never forward credentials, cookies or validators to another host.
                    hop_headers = {k: v for k, v in hop_headers.items()
                                   if k.lower() in ('accept', 'accept-encoding', 'user-agent')}
                try:
                    response = session.get(current, headers=hop_headers, allow_redirects=False, stream=True,
                                           timeout=(min(connect_timeout, remaining), min(read_timeout, remaining)))
                except UnsafeURLError:
                    raise
                except requests.RequestException as e:
                    if socket_deadline.passed():
                        raise DownloadError('Total download deadline exceeded', health_reason='timeout') from e
                    if isinstance(e, requests.Timeout):
                        raise DownloadError(f'Timed out: {type(e).__name__}', health_reason='timeout') from e
                    raise DownloadError(f'Request failed: {type(e).__name__}',
                                        health_reason='endpoint_unavailable') from e
                with response:
                    status = response.status_code
                    if status in (301, 302, 303, 307, 308) and response.headers.get('Location'):
                        current = urljoin(current, response.headers['Location'])
                        continue
                    if status == 304:
                        return DownloadResult(url=current, status_code=304, not_modified=True,
                                              directory=directory, etag=response.headers.get('ETag', etag),
                                              last_modified=response.headers.get('Last-Modified', last_modified))
                    if status == 429:
                        from email.utils import parsedate_to_datetime
                        value = response.headers.get('Retry-After', '')
                        try:
                            wait = int(float(value))
                        except ValueError:
                            try:
                                wait = int(parsedate_to_datetime(value).timestamp() - time.time())
                            except (TypeError, ValueError):
                                wait = None
                        raise RateLimitedError('Upstream returned HTTP 429', status_code=429,
                                               retry_after=None if wait is None else max(0, min(wait, 86400)))
                    if status != 200:
                        raise DownloadError(f'Upstream returned HTTP {status}', status_code=status)
                    content_type = response.headers.get('Content-Type', '').split(';')[0].strip().lower()
                    if allowed_types and (content_type or 'application/octet-stream') not in allowed_types:
                        raise DownloadError(f'Unsupported content type {content_type!r}', status_code=status,
                                            health_reason='invalid_response')
                    declared = response.headers.get('Content-Length', '')
                    if declared.isdigit() and int(declared) > max_bytes:
                        raise DownloadError(f'Declared Content-Length {declared} exceeds {max_bytes}',
                                            status_code=status, health_reason='invalid_response')
                    raw_path = _os.path.join(directory, 'body.raw')
                    received = 0
                    try:
                        with _open_private(raw_path) as out:
                            for chunk in response.raw.stream(_CHUNK, decode_content=False):
                                received += len(chunk)
                                if received > max_bytes:
                                    raise DownloadError(f'Response exceeds {max_bytes} bytes', status_code=status,
                                                        health_reason='invalid_response')
                                if time.monotonic() > deadline:
                                    raise DownloadError('Total download deadline exceeded',
                                                        health_reason='timeout')
                                out.write(chunk)
                    except DownloadError:
                        raise
                    except Exception as e:
                        if socket_deadline.passed():
                            raise DownloadError('Total download deadline exceeded', health_reason='timeout') from e
                        raise DownloadError(f'Failed reading body: {type(e).__name__}',
                                            health_reason='endpoint_unavailable') from e
                    if socket_deadline.passed():
                        raise DownloadError('Total download deadline exceeded', health_reason='timeout')
                    result = DownloadResult(url=current, status_code=status, content_type=content_type,
                                            directory=directory, bytes_received=received,
                                            etag=response.headers.get('ETag', ''),
                                            last_modified=response.headers.get('Last-Modified', ''))
                    body_path = raw_path
                    encoding = response.headers.get('Content-Encoding', '').strip().lower()
                    if encoding in ('gzip', 'x-gzip'):
                        decoded = _os.path.join(directory, 'body.decoded')
                        _gunzip_capped(body_path, decoded, max_decompressed_bytes, max_ratio)
                        body_path = decoded
                    elif encoding not in ('', 'identity'):
                        raise DownloadError(f'Unsupported content encoding {encoding!r}',
                                            health_reason='invalid_response')
                    mode = decompress
                    if mode == 'auto':
                        with open(body_path, 'rb') as fh:
                            magic = fh.read(4)
                        if magic[:2] == b'\x1f\x8b' or content_type in ('application/gzip', 'application/x-gzip'):
                            mode = 'gzip'
                        elif magic == b'PK\x03\x04' or content_type in ('application/zip',
                                                                        'application/x-zip-compressed'):
                            mode = 'zip'
                        else:
                            mode = None
                    if mode == 'gzip':
                        out_path = _os.path.join(directory, 'body')
                        result.bytes_written = _gunzip_capped(body_path, out_path, max_decompressed_bytes,
                                                              max_ratio)
                        result.path = out_path
                    elif mode == 'zip':
                        result.members, result.bytes_written = _unzip_capped(
                            body_path, directory, max_decompressed_bytes, max_ratio, max_zip_members)
                        result.path = body_path
                    else:
                        result.path = body_path
                        result.bytes_written = _os.path.getsize(body_path)
                    return result
            raise DownloadError(f'More than {MAX_REDIRECTS} redirects', health_reason='invalid_response')
    except BaseException:
        _shutil.rmtree(directory, ignore_errors=True)
        raise
