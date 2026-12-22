"""
Expo push notification dispatch (v3.17.463).

The mobile app registers its `ExponentPushToken[...]` via
`POST /api/mobile/v1/notifications/register/`. Server-side code calls
`send_push_to_user(user, ...)` from wherever it wants to notify — for
this release, only ticket-assignment changes trigger one push.

Routing is via Expo's relay (https://exp.host/--/api/v2/push/send),
which forwards to FCM on Android and APNS on iOS using the project's
EAS credentials. No per-deployment FCM project setup is required.

Durable (roadmap 59.19): `send_push_to_user` stores one
`core.DeliveryOutbox` row (kind `expo_push`) in the caller's transaction with
the device ids and the message, never the push tokens (looked up again at
send time, so a revoked or muted device gets nothing). The row is tried right
after commit on the background worker and then by the scheduler
(`delivery_outbox` task): a network error, 429 or 5xx is retried with
backoff, any other refusal is final, and a push older than 24 hours is
dropped. Every attempt carries the row's id as `data.delivery_id` so the app
can ignore a repeat.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from datetime import timedelta

logger = logging.getLogger('api_mobile.push')

EXPO_ENDPOINT = 'https://exp.host/--/api/v2/push/send'
TIMEOUT = 8
TTL = timedelta(hours=24)


def _post_to_expo(messages: list[dict], timeout: int = TIMEOUT) -> tuple[bool, bool, str]:
    """One bounded HTTP POST to Expo. Returns (ok, retryable, error); never
    raises."""
    if not messages:
        return True, False, ''
    try:
        body = json.dumps(messages).encode('utf-8')
        req = urllib.request.Request(
            EXPO_ENDPOINT, data=body,
            headers={
                'Content-Type': 'application/json',
                'Accept': 'application/json',
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status >= 300:
                return False, resp.status == 429 or resp.status >= 500, f'Expo returned {resp.status}.'
        return True, False, ''
    except urllib.error.HTTPError as e:
        logger.warning('expo push refused: %s', e.code)
        return False, e.code == 429 or e.code >= 500, f'Expo returned {e.code}.'
    except urllib.error.URLError as e:
        logger.warning('expo push failed: %s', e)
        return False, True, f'Expo unreachable ({type(e.reason).__name__}).'
    except Exception as e:  # noqa: BLE001 — never raise
        logger.exception('expo push error: %s', e)
        return False, True, f'Unexpected error ({type(e).__name__}).'


def _active_devices(user_id=None, device_ids=None):
    from field_ops.models import MobileDevice
    qs = MobileDevice.objects.filter(revoked=False, notifications_enabled=True).exclude(expo_push_token='')
    if user_id is not None:
        qs = qs.filter(user_id=user_id)
    if device_ids is not None:
        qs = qs.filter(pk__in=device_ids)
    return [d for d in qs if d.expo_push_token]


def send_push_to_user(
    user, title: str, body: str, data: dict | None = None,
) -> int:
    """
    Send a push to every active, opted-in mobile device for `user`.
    Returns the number of devices it was queued for. Returns 0 if the user
    has no devices, all are revoked, all are muted, or none have an Expo
    token registered.

    Stored with the caller's transaction and sent after commit off the
    request path, then retried by the scheduler (59.19), so a slow Expo
    response never blocks the request that triggered the notification.
    """
    if user is None or not getattr(user, 'is_authenticated', True):
        return 0
    # A deactivated account gets nothing, even while still an assignee.
    if not getattr(user, 'is_active', True):
        return 0
    try:
        device_ids = [d.pk for d in _active_devices(user_id=user.pk)]
    except Exception:
        return 0
    if not device_ids:
        return 0
    from core import delivery_outbox
    stored = delivery_outbox.enqueue('expo_push', {
        'device_ids': device_ids, 'title': (title or '')[:120], 'body': (body or '')[:240],
        'data': dict(data or {}),
    }, expires_in=TTL)
    return len(device_ids) if stored else 0


def deliver_outbox_row(row):
    """`core.delivery_outbox` handler for kind `expo_push`."""
    from core.delivery_outbox import Cancel, GiveUp, Retry
    payload = row.payload or {}
    devices = _active_devices(device_ids=payload.get('device_ids') or [])
    if not devices:
        raise Cancel('No active device left for this push.')
    data = dict(payload.get('data') or {}, delivery_id=str(row.event_id))
    messages = [{'to': d.expo_push_token, 'title': payload.get('title', ''), 'body': payload.get('body', ''),
                 'data': data, 'sound': 'default', 'priority': 'high'} for d in devices]
    ok, retryable, error = _post_to_expo(messages)
    if not ok:
        raise (Retry if retryable else GiveUp)(error)
