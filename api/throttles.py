"""
DRF throttles of the REST API: the per-key request limit and the vault's own counters.
Sign-in, password reset, API key and AI limits live with their views (api_mobile/throttles.py,
portal/auth_views.py, api/key_views.py, core/ai_abuse_control.py).
"""
from rest_framework.throttling import SimpleRateThrottle


# Per-key request limit (roadmap 81.4, v3.17.714). A key with
# rate_limit_per_minute set is held to that rate, on top of the standard user
# and anonymous limits. Counters live in the configured cache, so with the
# default per-process cache each application worker counts separately.
class APIKeyRateThrottle(SimpleRateThrottle):
    scope = 'api_key'
    rate = None  # set per request from the key

    def __init__(self):
        # SimpleRateThrottle reads THROTTLE_RATES[scope] here; the rate comes
        # from the key instead, so skip that lookup.
        self.num_requests, self.duration = None, 60

    def allow_request(self, request, view):
        key = getattr(request, 'api_key', None)
        if key is None:
            key = getattr(getattr(request, '_request', None), 'api_key', None)
        limit = getattr(key, 'rate_limit_per_minute', None)
        if not limit:
            return True
        self.num_requests, self.duration = int(limit), 60
        self.key = f'throttle_api_key_{key.pk}'
        self.history = self.cache.get(self.key, [])
        self.now = self.timer()
        while self.history and self.history[-1] <= self.now - self.duration:
            self.history.pop()
        if len(self.history) >= self.num_requests:
            return self.throttle_failure()
        return self.throttle_success()

    def get_cache_key(self, request, view):  # not used: allow_request sets self.key
        return None


# 151.5 (WP-02b, INVENTORY G-03): the vault's own counters on the REST API.
# They use django-ratelimit's groups, so the counters are the ones the web
# app, the browser extension and the portal already use for the same user:
# `vault.reveal` 30/hour (reveal, ?reveal=true) and `vault.totp` 100/hour
# (one-time codes). Only the vault's secret paths count.
class _VaultRatelimitThrottle(SimpleRateThrottle):
    group = ''
    limit = ''
    actions = ()

    def __init__(self):  # the rate is the group's, not a DRF scope
        pass

    def applies(self, request, view):
        action = getattr(view, 'action', None)
        if action == 'retrieve' and 'retrieve' in self.actions:
            return request.query_params.get('reveal') == 'true'
        return action in self.actions

    def allow_request(self, request, view):
        if not self.applies(request, view):
            return True
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated:
            return True  # authentication refuses it anyway
        from django_ratelimit.core import is_ratelimited
        django_request = getattr(request, '_request', request)
        limited = is_ratelimited(django_request, group=self.group, key='user', rate=self.limit,
                                 increment=True)
        return not limited

    def wait(self):
        return 3600

    def get_cache_key(self, request, view):  # not used
        return None


class VaultRevealRateThrottle(_VaultRatelimitThrottle):
    group = 'vault.reveal'
    limit = '30/h'
    actions = ('reveal', 'retrieve')


class VaultTotpRateThrottle(_VaultRatelimitThrottle):
    group = 'vault.totp'
    limit = '100/h'
    actions = ('otp',)
