"""Fixed-window rate limits in the shared counter store, counted atomically
by every worker (core.shared_counter, 153.84; was the per-process cache). The durable brute-force protection for pairing
codes is in the database (PairingInvitation.attempts), not here."""
from __future__ import annotations

import time

from core import shared_counter

LIMITS = {
    'pairing_ip': (10, 600), 'pairing_global': (60, 600),
    'token_ip': (120, 60), 'token_global': (1200, 60),
    'events_ip': (600, 60), 'api_ip': (600, 60), 'poll_ip': (120, 60), 'jwks_ip': (120, 60),
    # Destination previews (DNS + TLS handshake) per signed-in user (review L4).
    'preview_user': (20, 600),
}


def hit(bucket: str, key: str = '') -> bool:
    """Count one request; True while within the limit."""
    limit, window = LIMITS[bucket]
    slot = int(time.time() // window)
    k = f'connect:rl:{bucket}:{key}:{slot}'
    return shared_counter.hit(k, window + 5) <= limit


def request_key(request) -> str:
    """Source address plus the connection the request names (set by the
    source policy in the middleware)."""
    src = getattr(request, 'connect_source', None)
    if src is not None and src.ip is not None:
        return src.rate_key
    return f'{client_ip(request)}:-'


def client_ip(request) -> str:
    """The client address, read through the trusted-proxy resolver.

    REMOTE_ADDR alone is empty behind the local nginx socket (and is the
    proxy behind a TCP proxy), which put every client in one bucket."""
    from core.client_ip import get_client_ip
    return get_client_ip(request) or 'unknown'
