"""IMAP connections for ticket e-mail ingestion with an address policy.

The IMAP host and port of an ingestion mailbox are set by integration
administrators of a customer organization, so the poller must not connect
wherever they point: the host is resolved once under the LAN-controller policy
(core.safe_http: private networks allowed, since on-premises mail servers are
common; loopback and link-local only with ALLOW_PRIVATE_IP_INTEGRATIONS; cloud
metadata never) and the socket is opened to the checked address, with a
timeout. The TLS handshake still uses the configured host name (SNI and
certificate verification are unchanged).
"""
import imaplib
import socket

CONNECT_TIMEOUT = 20


class ImapDestinationError(OSError):
    """The configured IMAP host is not an address the server may connect to."""


def _guarded_socket(host, port, timeout):
    from core.safe_http import UnsafeURLError, lan_controller_policy, resolve_public_addresses
    try:
        addresses = resolve_public_addresses(host, port, lan_controller_policy())
    except UnsafeURLError as exc:
        raise ImapDestinationError(f'{host} is not an address this server may connect to.') from exc
    except OSError as exc:
        raise ImapDestinationError(f'{host} could not be resolved.') from exc
    last = None
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout or CONNECT_TIMEOUT)
        except OSError as exc:
            last = exc
    raise ImapDestinationError(f'Could not connect to {host}:{port} ({last.__class__.__name__}).')


class GuardedIMAP4(imaplib.IMAP4):
    def _create_socket(self, timeout):
        return _guarded_socket(self.host, self.port, timeout)


class GuardedIMAP4_SSL(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = _guarded_socket(self.host, self.port, timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


def open_mailbox(host, port, use_ssl):
    cls = GuardedIMAP4_SSL if use_ssl else GuardedIMAP4
    return cls(host, port, timeout=CONNECT_TIMEOUT)
