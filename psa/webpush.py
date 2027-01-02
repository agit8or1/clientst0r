"""Web Push delivery for the PWA (roadmap 21.9).

Implemented with the `cryptography` package only (no pywebpush):

* VAPID (RFC 8292): an ES256 JWT signed with the install's P-256 key, sent
  as ``Authorization: vapid t=<jwt>, k=<public key>``.
* Message encryption (RFC 8291 / RFC 8188 ``aes128gcm``): ECDH with the
  browser's ``p256dh`` key, HKDF with its ``auth`` secret, AES-128-GCM, one
  record.

Keys: one key pair per install, generated on first use and stored encrypted
(``psa.WebPushVapidKey``). Every subscription is bound to that pair: replacing
it ends them all. A pair that used to be set in the environment became the row
in psa 0132 (59.26). ``settings.WEBPUSH_VAPID_PUBLIC_KEY`` / ``_PRIVATE_KEY``
(base64url public point; PEM or base64url raw private scalar) are empty and
override the row only in tests and development settings. The contact address
(JWT ``sub``) is set in the Service Desk settings.

Delivery never runs on the request path: ``notify_user`` stores one
``core.DeliveryOutbox`` row (kind ``webpush``) per subscription in the
caller's transaction (59.19); the row is tried right after commit on the
background worker and then by the scheduler (``delivery_outbox`` task), so a
restart between the change and the send loses nothing. Each call has a
bounded timeout; a network error, 429 or 5xx is retried with backoff, any
other refusal is final, and a row older than the push time to live (24 h) is
dropped rather than sent late. The row's ``event_id`` is sent as the
``Topic`` header so the push service replaces, rather than repeats, an
undelivered copy. Rows carry the subscription id and the display text, never
the subscription keys. Endpoints must be HTTPS on a known browser push
service so a subscription cannot point the server at internal hosts.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import struct
import time
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core import ai_config
from core.safe_http import BlockedDestinationError, build_guarded_session, validate_public_url

logger = logging.getLogger('psa.webpush')

TIMEOUT = (3.05, 6)          # connect, read (seconds)
TTL_SECONDS = 24 * 3600
MAX_PAYLOAD = 3000           # bytes of JSON before encryption (one 4096-byte record)
MAX_SUBSCRIPTIONS_PER_USER = 10
RECORD_SIZE = 4096

DEFAULT_PUSH_HOST_SUFFIXES = (
    'fcm.googleapis.com',                 # Chrome, Edge (Chromium), Android
    'push.services.mozilla.com',          # Firefox
    'push.apple.com',                     # Safari (web.push.apple.com)
    'notify.windows.com',                 # legacy Edge / Windows
)


class WebPushError(Exception):
    pass


# ---------------------------------------------------------------------------
# base64url helpers
# ---------------------------------------------------------------------------

def b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64u_decode(text: str) -> bytes:
    text = (text or '').strip().replace('+', '-').replace('/', '_')
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

def _ec():
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec


def _public_bytes(public_key) -> bytes:
    from cryptography.hazmat.primitives import serialization
    return public_key.public_bytes(serialization.Encoding.X962,
                                   serialization.PublicFormat.UncompressedPoint)


def _load_private(text: str):
    from cryptography.hazmat.primitives import serialization
    ec = _ec()
    text = (text or '').strip()
    if text.startswith('-----BEGIN'):
        return serialization.load_pem_private_key(text.encode(), password=None)
    raw = b64u_decode(text)
    if len(raw) != 32:
        raise WebPushError('WEBPUSH_VAPID_PRIVATE_KEY must be a PEM key or a 32-byte base64url scalar.')
    return ec.derive_private_key(int.from_bytes(raw, 'big'), ec.SECP256R1())


def generate_key_pair():
    """(private_key_object, public_key_b64url, private_pem_text)."""
    from cryptography.hazmat.primitives import serialization
    ec = _ec()
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return key, b64u_encode(_public_bytes(key.public_key())), pem


def vapid_keys():
    """(private_key_object, public_key_b64url) for this install."""
    pub = getattr(settings, 'WEBPUSH_VAPID_PUBLIC_KEY', '') or ''
    priv = getattr(settings, 'WEBPUSH_VAPID_PRIVATE_KEY', '') or ''
    if pub and priv:
        key = _load_private(priv)
        derived = b64u_encode(_public_bytes(key.public_key()))
        if derived != b64u_encode(b64u_decode(pub)):
            raise WebPushError('WEBPUSH_VAPID_PUBLIC_KEY does not match WEBPUSH_VAPID_PRIVATE_KEY.')
        return key, derived
    from .models import WebPushVapidKey
    row = WebPushVapidKey.objects.order_by('pk').first()
    if row is None:
        with transaction.atomic():
            row = WebPushVapidKey.objects.select_for_update().order_by('pk').first()
            if row is None:
                _key, public, pem = generate_key_pair()
                row = WebPushVapidKey.objects.create(public_key=public, private_key=pem)
    return _load_private(row.private_key), row.public_key


def public_key() -> str:
    return vapid_keys()[1]


def _subject() -> str:
    sub = ai_config.get('WEBPUSH_VAPID_SUBJECT')
    if sub:
        return sub
    site = (getattr(settings, 'SITE_URL', '') or '').rstrip('/')
    if site.startswith('https://'):
        return site
    email = getattr(settings, 'DEFAULT_FROM_EMAIL', '') or ''
    if '@' in email:
        return 'mailto:' + email.split('<')[-1].strip(' >')
    return 'mailto:push@localhost'


# ---------------------------------------------------------------------------
# VAPID JWT (RFC 8292)
# ---------------------------------------------------------------------------

def vapid_jwt(private_key, audience: str, *, subject: str | None = None, now: int | None = None) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    ec = _ec()
    now = int(now if now is not None else time.time())
    header = b64u_encode(json.dumps({'typ': 'JWT', 'alg': 'ES256'}, separators=(',', ':')).encode())
    claims = b64u_encode(json.dumps({'aud': audience, 'exp': now + 12 * 3600,
                                     'sub': subject or _subject()}, separators=(',', ':')).encode())
    signing_input = f'{header}.{claims}'.encode()
    der = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return f'{header}.{claims}.{b64u_encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))}'


# ---------------------------------------------------------------------------
# Encryption (RFC 8291, aes128gcm)
# ---------------------------------------------------------------------------

def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def encrypt(payload: bytes, p256dh: str, auth: str, *, _server_key=None, _salt: bytes | None = None) -> bytes:
    """aes128gcm body for one push message. `_server_key` and `_salt` exist
    for the RFC 8291 test vector only."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    ec = _ec()
    try:
        ua_public = b64u_decode(p256dh)
        auth_secret = b64u_decode(auth)
    except Exception as exc:
        raise WebPushError('The subscription keys are not valid base64url.') from exc
    if len(ua_public) != 65 or ua_public[0] != 4:
        raise WebPushError('The subscription p256dh key is not an uncompressed P-256 point.')
    if len(auth_secret) < 16:
        raise WebPushError('The subscription auth secret is too short.')
    try:
        ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    except ValueError as exc:
        raise WebPushError('The subscription p256dh key is not on the P-256 curve.') from exc
    as_key = _server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = _public_bytes(as_key.public_key())
    shared = as_key.exchange(ec.ECDH(), ua_key)
    ikm = _hkdf(auth_secret, shared, b'WebPush: info\x00' + ua_public + as_public, 32)
    salt = _salt or os.urandom(16)
    cek = _hkdf(salt, ikm, b'Content-Encoding: aes128gcm\x00', 16)
    nonce = _hkdf(salt, ikm, b'Content-Encoding: nonce\x00', 12)
    if len(payload) + 1 + 16 > RECORD_SIZE:
        raise WebPushError('Notification payload is too large.')
    ciphertext = AESGCM(cek).encrypt(nonce, payload + b'\x02', None)
    return salt + struct.pack('!L', RECORD_SIZE) + bytes([len(as_public)]) + as_public + ciphertext


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

def _push_host(parts) -> str | None:
    """Require an unambiguous HTTPS authority and valid ASCII DNS labels."""
    if parts.scheme != 'https' or not parts.hostname or not parts.netloc.isascii():
        return None
    if parts.netloc.lower() not in (parts.hostname, parts.hostname + ':443'):
        return None
    host = parts.hostname.removesuffix('.')
    if len(host) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                                  for label in host.split('.')):
        return None
    return host


def _provider_allowed(host: str) -> bool:
    configured = getattr(settings, 'WEBPUSH_ALLOWED_HOST_SUFFIXES', ()) or ()
    if isinstance(configured, str):
        configured = (configured,)
    for suffix in (*DEFAULT_PUSH_HOST_SUFFIXES, *configured):
        if not isinstance(suffix, str) or not suffix.isascii():
            continue
        provider = suffix.lower().lstrip('.')
        if host == provider or host.endswith('.' + provider):
            return True
    return False


def _push_url(endpoint: str) -> str | None:
    """Build an HTTPS target from a validated provider and opaque push resource.

    The subscription is untrusted even after storage. Use the same normalized
    authority for VAPID and HTTP, without URL joining or decoding the resource.
    """
    if not isinstance(endpoint, str) or endpoint != endpoint.strip() or '#' in endpoint:
        return None
    try:
        parts = urlsplit(validate_public_url(endpoint))
        host = _push_host(parts)
        if not host or not _provider_allowed(host):
            return None
        resource = parts.path or '/'
        if parts.query:
            resource += '?' + parts.query
        return validate_public_url('https://' + host + resource)
    except ValueError:
        return None


def allowed_endpoint(endpoint: str) -> bool:
    """Apply the same browser push policy at registration and delivery."""
    return _push_url(endpoint) is not None


def _audience(endpoint: str) -> str:
    p = urlsplit(endpoint)
    return f'{p.scheme}://{p.netloc}'


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------

def build_payload(title: str, body: str = '', url: str = '', tag: str = '') -> bytes:
    data = {'title': (title or 'Clientst0r')[:120], 'body': (body or '')[:400],
            'url': url if (url or '').startswith('/') and not (url or '').startswith('//') else '/',
            'tag': (tag or '')[:64]}
    raw = json.dumps(data, separators=(',', ':')).encode()
    if len(raw) > MAX_PAYLOAD:
        data['body'] = data['body'][:120]
        raw = json.dumps(data, separators=(',', ':')).encode()
    return raw


def deliver(subscription, message: dict, *, topic: str = '') -> dict:
    """POST one encrypted message to `subscription` (blocking, bounded).
    Records the outcome on the subscription; a 404/410 from the push service
    (the browser dropped the subscription) deactivates it. `retryable` in a
    failed result says whether trying again later can help. `topic` (at most
    32 URL-safe characters) lets the push service replace an undelivered
    copy of the same message."""
    import requests

    def _fail(err, *, deactivate=False, retryable=False):
        subscription.last_error = err[:500]
        fields = ['last_error']
        if deactivate:
            subscription.is_active = False
            fields.append('is_active')
        subscription.save(update_fields=fields)
        return {'success': False, 'error': err, 'retryable': retryable}

    endpoint = _push_url(subscription.endpoint)
    if endpoint is None:
        return _fail('Push endpoint is not an HTTPS browser push service.', deactivate=True)
    try:
        key, public = vapid_keys()
        body = encrypt(build_payload(message.get('title', ''), message.get('body', ''),
                                     message.get('url', ''), message.get('tag', '')),
                       subscription.p256dh_key, subscription.auth_secret)
        jwt = vapid_jwt(key, _audience(endpoint))
    except WebPushError as exc:
        return _fail(str(exc))
    except Exception as exc:  # noqa: BLE001 — bad key material must not raise into callers
        logger.warning('web push preparation failed: %s', exc)
        return _fail(f'Could not prepare the notification: {exc.__class__.__name__}')
    headers = {
        'Authorization': f'vapid t={jwt}, k={public}',
        'Content-Encoding': 'aes128gcm',
        'Content-Type': 'application/octet-stream',
        'TTL': str(TTL_SECONDS),
        'Urgency': 'normal',
    }
    if topic:
        headers['Topic'] = topic[:32]
    try:
        # Check the actual connection as well as the provider name. Never
        # inherit proxy or netrc settings, follow redirects or retain bodies.
        with build_guarded_session() as session:
            resp = session.post(endpoint, data=body, headers=headers, stream=True,
                                timeout=TIMEOUT, allow_redirects=False)
            status = resp.status_code
            resp.close()
    except BlockedDestinationError:
        return _fail('Push destination blocked by the outbound network policy.')
    except requests.RequestException as exc:
        return _fail(f'Push service unreachable: {exc.__class__.__name__}', retryable=True)
    if status in (200, 201, 202):
        subscription.last_delivery_at = timezone.now()
        subscription.last_error = ''
        subscription.save(update_fields=['last_delivery_at', 'last_error'])
        return {'success': True, 'status': status}
    if status in (404, 410):
        return _fail(f'Subscription expired at the push service ({status}).', deactivate=True)
    return _fail(f'Push service returned {status}.',
                 retryable=status == 429 or status >= 500)


def deliver_outbox_row(row):
    """`core.delivery_outbox` handler for kind `webpush`: one subscription."""
    from core.delivery_outbox import Cancel, GiveUp, Retry
    from .models import WebPushSubscription
    payload = row.payload or {}
    sub = WebPushSubscription.objects.filter(pk=payload.get('subscription_id'), is_active=True).first()
    if sub is None:
        raise Cancel('The browser subscription was removed or switched off.')
    result = deliver(sub, payload, topic=row.event_id.hex)
    if result.get('success'):
        return
    if not sub.is_active:
        raise Cancel(result.get('error') or 'Subscription expired.')
    raise (Retry if result.get('retryable') else GiveUp)(result.get('error') or 'Push failed.')


def notify_user(user, title: str, body: str = '', url: str = '', tag: str = '', *, force=False) -> int:
    """Queue a notification to every active subscription of `user`, stored
    with the caller's transaction and sent off the request path (59.19).
    Returns how many subscriptions it was queued for. Respects
    the user's Field Mode push preference unless `force` (the test button)."""
    if user is None or not getattr(user, 'is_active', False):
        return 0
    from .models import FieldModePreference, WebPushSubscription
    if not force and not FieldModePreference.for_user(user).push_assignments:
        return 0
    ids = list(WebPushSubscription.objects.filter(user=user, is_active=True)
               .order_by('-created_at').values_list('pk', flat=True)[:MAX_SUBSCRIPTIONS_PER_USER])
    if not ids:
        return 0
    from core import delivery_outbox
    message = {'title': title, 'body': body, 'url': url, 'tag': tag}
    stored = delivery_outbox.enqueue_many('webpush', [dict(message, subscription_id=pk) for pk in ids],
                                          expires_in=timedelta(seconds=TTL_SECONDS))
    return len(stored)
