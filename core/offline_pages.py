"""Read-only offline pages for technicians (roadmap 21.1).

The service worker (static/sw.js, served at /sw.js by ``service_worker`` so
its scope is the whole site) keeps a copy of a few technician pages the user
already opened — Field Mode, My Work and ticket pages — and shows that copy,
under an "offline, last updated …" banner, when the device has no
connection. This module is the single source of the policy:

* ``ALLOW`` / ``DENY`` — the strict path allow-list (and a deny-list checked
  first, as a second fence). The same lists are written into the served
  service worker, and core.tests.test_offline_pages checks both.
* ``OfflinePageMiddleware`` — marks a response cacheable (``X-Offline-Cache:
  1``) only when it is a 200 HTML page on an allowed path, for a signed-in
  MSP technician, and the view did not ask for ``Cache-Control: no-store``.
  Every HTML response also carries ``X-Offline-Key``: an opaque per-user key
  (``anon`` when signed out). The service worker drops every saved page
  when the key changes, so signing out or another user signing in clears
  the copies and one user's page is never shown to another.

Nothing is fetched ahead of time: only pages the user already received are
kept, and vault, secrets, secure notes, password reveal, settings and admin
pages never match the allow-list.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpResponse
from django.utils.crypto import salted_hmac
from django.views.decorators.http import require_GET

# Paths (request.path, no query string) a technician's copy may be kept for.
# Plain regular expressions valid in both Python and JavaScript.
ALLOW = (
    r'^/psa/field/$',                   # Field Mode
    r'^/psa/my-work/$',                 # My Work
    r'^/psa/t/[A-Za-z0-9._-]+/$',       # a ticket page
)

# Never kept, whatever ALLOW says (checked first).
DENY = (
    r'^/vault/',
    r'^/admin/',
    r'^/settings/',
    r'^/accounts?/',
    r'^/api/',
    r'^/portal/',
    r'^/core/secure-notes?/',
    r'^/core/secret/',
    r'^/s/',
    r'secret',
    r'secure',
    r'reveal',
    r'password',
    r'token',
    r'/admin',
)

# Most pages kept per user; the oldest copy is dropped first.
MAX_PAGES = 60

KEY_HEADER = 'X-Offline-Key'
CACHE_HEADER = 'X-Offline-Cache'
POLICY_MARKER = '/*@@OFFLINE_POLICY@@*/'

_ALLOW_RE = tuple(re.compile(p) for p in ALLOW)
_DENY_RE = tuple(re.compile(p) for p in DENY)
_POLICY_LINE = re.compile(re.escape(POLICY_MARKER) + r'\{[^\n]*\};')


def path_allowed(path: str) -> bool:
    """True when a copy of ``path`` may be kept for offline reading."""
    if not path or not path.startswith('/'):
        return False
    if any(r.search(path) for r in _DENY_RE):
        return False
    return any(r.search(path) for r in _ALLOW_RE)


def offline_key(user) -> str:
    """Opaque per-user key; the service worker keeps one user's pages at a time."""
    if not user or not user.is_authenticated:
        return 'anon'
    return salted_hmac('clientst0r.offline_pages', f'{user.pk}:{user.date_joined.isoformat()}',
                       algorithm='sha256').hexdigest()[:32]


def policy() -> dict:
    return {'allow': list(ALLOW), 'deny': list(DENY), 'max_pages': MAX_PAGES,
            'key_header': KEY_HEADER, 'cache_header': CACHE_HEADER}


def _no_store(response) -> bool:
    cc = (response.get('Cache-Control') or '').lower()
    return 'no-store' in cc


class OfflinePageMiddleware:
    """Adds X-Offline-Key to HTML responses and X-Offline-Cache: 1 to the
    ones the service worker may keep (see module docstring)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        ctype = (response.get('Content-Type') or '').lower()
        if not ctype.startswith('text/html'):
            return response
        user = getattr(request, 'user', None)
        response[KEY_HEADER] = offline_key(user)
        if (request.method == 'GET' and response.status_code == 200 and not request.GET
                and user is not None and user.is_authenticated
                and path_allowed(request.path) and not _no_store(response)):
            from psa.visibility import is_msp_staff
            if is_msp_staff(user):
                response[CACHE_HEADER] = '1'
        return response


@lru_cache(maxsize=1)
def _sw_source() -> str:
    for base in (Path(settings.BASE_DIR) / 'static', Path(settings.STATIC_ROOT or '')):
        p = base / 'sw.js'
        if p.is_file():
            return p.read_text(encoding='utf-8')
    raise Http404('service worker not found')


def service_worker_source() -> str:
    """static/sw.js with the offline policy written in."""
    src = _sw_source()
    # The marker is followed by the static copy's empty policy object, on
    # one line up to ";": both are replaced.
    out, n = _POLICY_LINE.subn(lambda _m: json.dumps(policy()) + ';', src, count=1)
    if n != 1:
        raise Http404('service worker has no policy marker')
    return out


@require_GET
def service_worker(request):
    """GET /sw.js — the site-wide service worker (scope /). Public: the file
    holds no user data, and a browser fetches it on its own schedule."""
    response = HttpResponse(service_worker_source(), content_type='application/javascript; charset=utf-8')
    response['Cache-Control'] = 'no-cache'
    response['Service-Worker-Allowed'] = '/'
    return response
