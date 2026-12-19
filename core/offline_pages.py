"""Read-only offline pages and the offline queue for technicians (roadmap 21.1).

The service worker (static/sw.js, served at /sw.js by ``service_worker`` so
its scope is the whole site) keeps a copy of a few technician pages the user
already opened — Field Mode, My Work and a reduced field copy of ticket
pages — and shows that copy, under an "offline, last updated …" banner, when
the device has no connection. Field actions, replies and internal notes made
offline wait in a queue on the device (static/js/field_mode.js). This module
is the single source of the policy:

* Enablement — ``SystemSetting.offline_mode`` (Settings → Offline access,
  superusers, audited): ``off`` (default, also on upgrade), ``all``
  (technicians' browsers) or ``managed`` (only browsers enrolled with an
  approved ``core.OfflineDevice``). Only MSP technicians ever get offline
  copies or queues.
* Retention — ``SystemSetting.offline_retention_hours`` (1–``RETENTION_MAX``):
  saved pages and queued drafts older than that are deleted on the device,
  and the server refuses a queued item whose binding is older.
* Binding — three keys, all HMACs the browser cannot derive:
  ``user_key`` (per user, stable: another user signing in on the browser
  deletes the first user's pages and queue), ``session_key`` (per signed-in
  session: rotated at every sign-in because the session key and its
  sign-in stamp change) and ``page_key`` (the session key and the current
  organization: switching organization drops the saved pages). Each queued
  item carries a ``binding`` token (signed, timestamped "user:session_key")
  issued by the server; a replay is accepted automatically only when the
  token verifies, belongs to the signed-in user and session and is within
  the retention period. An item from an earlier sign-in of the same user
  needs an explicit "Send" by the technician; items with no binding
  (queued before this hardening) are never replayed — the device shows them
  for review (copy / dismiss).
* ``ALLOW`` / ``DENY`` — the strict path allow-list (and a deny-list checked
  first). The same lists are written into the served service worker.
* ``OfflinePageMiddleware`` — on every HTML response: ``X-Offline-Key`` (the
  page key, or ``anon`` when signed out or offline access is not enabled
  for this browser: the worker then deletes every saved page),
  ``X-Offline-User`` and ``X-Offline-Retention``. Field Mode and My Work are
  marked ``X-Offline-Cache: 1``; a ticket page is never kept as rendered —
  it points with ``X-Offline-Copy`` at its reduced field copy
  (psa.offline_sync.ticket_offline_copy), which the worker saves instead.

Nothing is fetched ahead of time: only pages the user already opened are
kept, and vault, secrets, secure notes, password reveal, settings and admin
pages never match the allow-list.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.core import signing
from django.http import Http404, HttpResponse
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.http import require_GET

# Paths (request.path, no query string) a technician's copy may be kept for.
# Plain regular expressions valid in both Python and JavaScript.
ALLOW = (
    r'^/psa/field/$',                   # Field Mode
    r'^/psa/my-work/$',                 # My Work
    r'^/psa/t/[A-Za-z0-9._-]+/$',       # a ticket page (kept as its reduced field copy)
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

TICKET_PATH = re.compile(r'^/psa/t/([A-Za-z0-9._-]+)/$')

# Most pages kept per user; the oldest copy is dropped first.
MAX_PAGES = 60

RETENTION_DEFAULT = 24
RETENTION_MAX = 72          # hours; also the 72-hour window of psa.field_mode.occurred_at
MODES = ('off', 'all', 'managed')

KEY_HEADER = 'X-Offline-Key'
USER_HEADER = 'X-Offline-User'
RETENTION_HEADER = 'X-Offline-Retention'
CACHE_HEADER = 'X-Offline-Cache'
COPY_HEADER = 'X-Offline-Copy'
COPY_FOR_HEADER = 'X-Offline-Copy-For'
POLICY_MARKER = '/*@@OFFLINE_POLICY@@*/'

DEVICE_COOKIE = 'clientst0r_offline_device'
DEVICE_COOKIE_AGE = 400 * 24 * 3600
BINDING_SALT = 'clientst0r.offline.binding'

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
    """The per-user key (``user_key``): stable for a user, opaque, different
    for every user. The device deletes pages and queued items of any other
    user key it sees."""
    if not user or not user.is_authenticated:
        return 'anon'
    return salted_hmac('clientst0r.offline_pages', f'{user.pk}:{user.date_joined.isoformat()}',
                       algorithm='sha256').hexdigest()[:32]


user_key = offline_key


def session_key(request) -> str:
    """Per signed-in session: HMAC of the user, the session key, the
    session's sign-in stamp and the password hash. A new sign-in (new
    session key and stamp) or a password change gives a new value; it cannot
    be derived without the server secret and the session cookie."""
    user = getattr(request, 'user', None)
    session = getattr(request, 'session', None)
    if not user or not user.is_authenticated or session is None or not session.session_key:
        return ''
    from accounts.session_epoch import ISSUED_AT_KEY
    auth_hash = user.get_session_auth_hash() if hasattr(user, 'get_session_auth_hash') else ''
    raw = f'{user.pk}:{session.session_key}:{session.get(ISSUED_AT_KEY, "")}:{auth_hash}'
    return salted_hmac('clientst0r.offline.session', raw, algorithm='sha256').hexdigest()[:32]


def page_key(request) -> str:
    """The saved-page cache key: the session key plus the current
    organization, so switching organization or signing in again drops the
    saved pages."""
    skey = session_key(request)
    if not skey:
        return 'anon'
    org = request.session.get('current_organization_id', '')
    return salted_hmac('clientst0r.offline.pages', f'{skey}:{org}', algorithm='sha256').hexdigest()[:32]


def hash_device_token(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def device_for(request):
    """The OfflineDevice row this browser's enrolment cookie points at, for
    the signed-in user (any status), or None."""
    token = request.COOKIES.get(DEVICE_COOKIE) or ''
    user = getattr(request, 'user', None)
    if not token or len(token) > 200 or not user or not user.is_authenticated:
        return None
    from core.models import OfflineDevice
    return OfflineDevice.objects.filter(token_hash=hash_device_token(token), user=user).first()


@dataclass
class OfflineState:
    enabled: bool
    reason: str          # 'on' or why not: anon / not_staff / off / device_missing / device_pending / device_revoked
    mode: str
    retention_hours: int
    user_key: str = ''
    session_key: str = ''
    page_key: str = 'anon'
    device: object = None

    @property
    def retention_seconds(self) -> int:
        return self.retention_hours * 3600


def _settings_values():
    from core.models import SystemSetting
    s = SystemSetting.get_settings_for_request()
    mode = s.offline_mode if s.offline_mode in MODES else 'off'
    hours = clamp_retention(s.offline_retention_hours)
    return mode, hours


def clamp_retention(hours) -> int:
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        return RETENTION_DEFAULT
    return max(1, min(RETENTION_MAX, hours))


def state(request) -> OfflineState:
    """Whether offline pages and the offline queue are on for this request's
    user and browser (memoised on the request)."""
    cached = getattr(request, '_offline_state', None)
    if cached is not None:
        return cached
    mode, hours = _settings_values()
    user = getattr(request, 'user', None)
    st = OfflineState(enabled=False, reason='anon', mode=mode, retention_hours=hours)
    if user is not None and user.is_authenticated:
        st.user_key = offline_key(user)
        from psa.visibility import is_msp_staff
        if not is_msp_staff(user):
            st.reason = 'not_staff'
        elif mode == 'off':
            st.reason = 'off'
        elif mode == 'managed':
            dev = device_for(request)
            st.device = dev
            if dev is None:
                st.reason = 'device_missing'
            elif dev.status != dev.APPROVED:
                st.reason = 'device_' + dev.status
            else:
                st.enabled, st.reason = True, 'on'
        else:
            st.enabled, st.reason = True, 'on'
        if st.enabled:
            st.session_key = session_key(request)
            st.page_key = page_key(request)
            if not st.session_key:
                st.enabled, st.reason, st.page_key = False, 'anon', 'anon'
    try:
        request._offline_state = st
    except AttributeError:
        pass
    return st


# --- queued-item binding ----------------------------------------------------

def issue_binding(request) -> str:
    """A signed, timestamped "user:session_key" token for items queued on this
    page; '' when offline is not enabled for the request."""
    st = state(request)
    if not st.enabled:
        return ''
    return signing.TimestampSigner(salt=BINDING_SALT).sign(f'{request.user.pk}:{st.session_key}')


@dataclass
class BindingCheck:
    ok: bool
    code: str = ''
    message: str = ''
    earlier_session: bool = False


def verify_binding(request, token, *, confirmed=False) -> BindingCheck:
    """Check a queued item's binding token against the signed-in user and
    session. ``confirmed`` (the technician pressed Send on an item from an
    earlier sign-in) accepts the same user's earlier session."""
    st = state(request)
    if not st.enabled:
        return BindingCheck(False, 'offline_disabled',
                            'Offline access is not enabled for this browser; nothing was sent. '
                            'Copy the text and post it from the ticket.')
    token = (token or '').strip()
    if not token:
        return BindingCheck(False, 'unverified',
                            'This item has no verified owner on this device, so it was not sent. '
                            'Copy the text and post it from the ticket.')
    signer = signing.TimestampSigner(salt=BINDING_SALT)
    try:
        value = signer.unsign(token, max_age=st.retention_seconds)
    except signing.SignatureExpired:
        return BindingCheck(False, 'expired',
                            f'This item is older than the {st.retention_hours}-hour offline retention '
                            'period, so it was not sent.')
    except signing.BadSignature:
        return BindingCheck(False, 'unverified',
                            'This item could not be verified as yours, so it was not sent.')
    pk, _, skey = value.partition(':')
    if pk != str(request.user.pk):
        return BindingCheck(False, 'wrong_user', 'This item belongs to another user; nothing was sent.')
    if constant_time_compare(skey, st.session_key):
        return BindingCheck(True)
    if confirmed:
        return BindingCheck(True, earlier_session=True)
    return BindingCheck(False, 'earlier_session',
                        'This item was queued in an earlier sign-in. Review it and press Send to post it.',
                        earlier_session=True)


def replay_refusal(request):
    """For endpoints a queued item replays to: None when this is not a
    replay (no ``offline_replay``) or the binding verifies; otherwise the
    JSON conflict answer to return."""
    if request.POST.get('offline_replay') != '1':
        return None
    check = verify_binding(request, request.POST.get('offline_binding'),
                           confirmed=request.POST.get('offline_confirm') == '1')
    if check.ok:
        return None
    from django.http import JsonResponse
    return JsonResponse({'ok': False, 'conflict': True, 'code': check.code, 'message': check.message},
                        status=403 if check.code in ('offline_disabled', 'wrong_user', 'unverified') else 409)


# --- service worker ---------------------------------------------------------

def policy() -> dict:
    return {'allow': list(ALLOW), 'deny': list(DENY), 'max_pages': MAX_PAGES,
            'key_header': KEY_HEADER, 'user_header': USER_HEADER, 'retention_header': RETENTION_HEADER,
            'cache_header': CACHE_HEADER, 'copy_header': COPY_HEADER, 'copy_for_header': COPY_FOR_HEADER,
            'retention_max_hours': RETENTION_MAX}


def _no_store(response) -> bool:
    cc = (response.get('Cache-Control') or '').lower()
    return 'no-store' in cc


def copy_url(path: str) -> str:
    m = TICKET_PATH.match(path or '')
    if not m:
        return ''
    from django.urls import NoReverseMatch, reverse
    try:
        return reverse('psa:ticket_offline_copy', kwargs={'ticket_number': m.group(1)})
    except NoReverseMatch:
        return ''


class OfflinePageMiddleware:
    """Adds the offline headers (see module docstring) to HTML responses."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        ctype = (response.get('Content-Type') or '').lower()
        if not ctype.startswith('text/html'):
            return response
        st = state(request)
        response[KEY_HEADER] = st.page_key if st.enabled else 'anon'
        response[USER_HEADER] = st.user_key if st.user_key != 'anon' else ''
        response[RETENTION_HEADER] = str(st.retention_seconds)
        if (st.enabled and request.method == 'GET' and response.status_code == 200 and not request.GET
                and path_allowed(request.path) and not _no_store(response)):
            if TICKET_PATH.match(request.path):
                url = copy_url(request.path)
                if url:
                    response[COPY_HEADER] = url
            else:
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
    holds no user data, and a browser fetches it on its own schedule.

    Opened as a page (Sec-Fetch-Dest: document: typed, bookmarked, or reached
    through a redirect) it goes to the home page instead of showing the
    script's source (117.163). The browser's own service-worker fetch says
    "serviceworker"; a browser that sends no Sec-Fetch-Dest gets the script.
    """
    if request.headers.get('Sec-Fetch-Dest') == 'document':
        from django.shortcuts import redirect
        return redirect('/')
    response = HttpResponse(service_worker_source(), content_type='application/javascript; charset=utf-8')
    response['Cache-Control'] = 'no-cache'
    response['Service-Worker-Allowed'] = '/'
    return response
