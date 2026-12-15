"""Forwarding headers are only believed when a trusted proxy sent them.

SECURE_PROXY_SSL_HEADER makes Django treat a request as HTTPS when it carries
``X-Forwarded-Proto: https``. That is right for the reverse proxy in front of
the app, but the app server may also listen on a TCP port reachable from the
network; a client talking to it directly must not be able to claim HTTPS
(which would skip the HTTPS redirect and make plain-HTTP requests look secure).

``TrustedProxyHeadersMiddleware`` runs first. When the connecting peer is not
a trusted proxy (TRUSTED_PROXY_CIDRS or Settings → trusted proxies, see
core.client_ip) and sends X-Forwarded-Proto/-Host/-Port/-Ssl or Forwarded:

* STRICT_PROXY_HEADERS on (the default since 117.70): the headers are dropped,
  so the request is treated as what it is (plain HTTP straight to the app
  server), and a warning naming the peer is logged at most once an hour per
  address so an install behind an unlisted proxy (which then sees an HTTPS
  redirect loop) can tell why;
* off (``STRICT_PROXY_HEADERS=False``, e.g. the Docker Compose file, whose nginx
  container has no fixed address): the headers are kept and the same warning is
  logged, so an administrator can add the proxy to the trusted list and turn
  strict mode back on.

A local reverse proxy is always trusted: gunicorn's unix socket (no peer
address) and the default TRUSTED_PROXY_CIDRS (127.0.0.1/32, ::1/128).

X-Forwarded-For is left alone: core.client_ip already walks it hop by hop
against the same list.

The same module wires the client address used by rate limits and lockouts to
core.client_ip, so a client cannot pick its own address with a forged
X-Forwarded-For (DRF throttles) and every visitor behind the local proxy does
not share one lockout bucket (django-axes).
"""
import logging
import time

from django.conf import settings

from core.client_ip import is_trusted_peer, ratelimit_ip

logger = logging.getLogger('security.proxy')
_WARN_INTERVAL = 3600.0
_warned = {}

FORWARDING_META_KEYS = (
    'HTTP_X_FORWARDED_PROTO',
    'HTTP_X_FORWARDED_HOST',
    'HTTP_X_FORWARDED_PORT',
    'HTTP_X_FORWARDED_SSL',
    'HTTP_FORWARDED',
)


class TrustedProxyHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        meta = request.META
        if any(key in meta for key in FORWARDING_META_KEYS) and not is_trusted_peer(request):
            strict = getattr(settings, 'STRICT_PROXY_HEADERS', True)
            if strict:
                for key in FORWARDING_META_KEYS:
                    meta.pop(key, None)
            _warn_untrusted(meta.get('REMOTE_ADDR', ''), strict)
        return self.get_response(request)


def _warn_untrusted(peer, strict=False):
    now = time.monotonic()
    if now - _warned.get(peer, -_WARN_INTERVAL) < _WARN_INTERVAL:
        return
    if len(_warned) > 1024:
        _warned.clear()
    _warned[peer] = now
    if strict:
        logger.warning('Ignored forwarding headers (X-Forwarded-Proto/Host) from %s, which is not a trusted '
                       'proxy. If it is your reverse proxy, add it to TRUSTED_PROXY_CIDRS or Settings > trusted '
                       'proxies (requests through it are otherwise treated as plain HTTP).', peer)
    else:
        logger.warning('Forwarding headers (X-Forwarded-Proto/Host) from %s, which is not a trusted proxy. '
                       'Add it to TRUSTED_PROXY_CIDRS or Settings > trusted proxies, then remove '
                       'STRICT_PROXY_HEADERS=False so only trusted proxies can mark a request as HTTPS.', peer)


def client_ip_for_axes(request):
    """AXES_CLIENT_IP_CALLABLE: the real client behind a trusted proxy."""
    return ratelimit_ip(request)


def _throttle_ident(self, request):
    """DRF BaseThrottle.get_ident: the trusted-proxy-aware client address.

    DRF's own implementation (with NUM_PROXIES unset) returns the whole
    X-Forwarded-For header when one is present, so every request with a new
    header value got a fresh anonymous throttle bucket."""
    return ratelimit_ip(request)


def install_throttle_ident():
    """Client address and shared counter store for every DRF throttle."""
    from rest_framework.throttling import BaseThrottle, SimpleRateThrottle
    BaseThrottle.get_ident = _throttle_ident
    SimpleRateThrottle.cache = shared_counter_cache()


def shared_counter_cache():
    """The cache for rate-limit and lockout counters: 'ratelimit', shared by
    all workers (config/settings.py), or 'default' where a settings module
    does not define it."""
    from django.core.cache import caches
    return caches['ratelimit' if 'ratelimit' in settings.CACHES else 'default']
