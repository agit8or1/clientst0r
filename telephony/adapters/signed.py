"""The Clientst0r signed event contract, version 1 (roadmap 99.1).

For a PBX bridge (the planned Asterisk / FreePBX bridge, 99.2) or any
middleware that can sign a request. Documented in docs/TELEPHONY.md.

    POST /telephony/webhooks/<connection id>/
    X-Cst0r-Timestamp: <unix seconds>          (required)
    X-Cst0r-Signature: sha256=<hex HMAC-SHA256 of "<timestamp>." + body>
    {"v": 1, "events": [{"event_id": "...", "call_id": "...", "type": "call.ringing",
                         "occurred_at": "2026-12-24T10:00:00Z", "direction": "inbound",
                         "from": "+15555550123", "to": "+15555550100", "extension": "201",
                         "seq": 3, "duration_s": 42, "outcome": "answered"}]}

Unlike the SIEM receiver, the timestamp and signature can never be turned
off for this contract.
"""
import json

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from api_access import webhook_guard as G
from security_alerts.siem import verify_signature

from ..models import STATE_CONNECTED, STATE_DIALING, STATE_MISSED, STATE_RINGING
from .base import (
    MAX_EVENTS_PER_REQUEST,
    TARGET_ENDED,
    Adapter,
    NormalizedEvent,
    clip_payload,
)

TYPES = {
    'call.dialing': STATE_DIALING,
    'call.ringing': STATE_RINGING,
    'call.answered': STATE_CONNECTED,
    'call.ended': TARGET_ENDED,
    'call.missed': STATE_MISSED,
}
PAYLOAD_KEYS = ['type', 'direction', 'extension', 'queue', 'seq', 'duration_s', 'outcome']


def _text(item, key, limit=120):
    value = item.get(key)
    return value[:limit] if isinstance(value, str) else ''


def _int(item, key):
    value = item.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10**9 else None


def _when(item):
    raw = _text(item, 'occurred_at', 40)
    when = parse_datetime(raw) if raw else None
    if when is None or when.tzinfo is None:
        return timezone.now()
    return when


def _event(item):
    if not isinstance(item, dict):
        raise G.Refused(400, 'event must be an object')
    event_id, call_id, kind = _text(item, 'event_id', 100), _text(item, 'call_id'), _text(item, 'type', 30)
    if not event_id or not call_id or kind not in TYPES:
        raise G.Refused(400, 'event_id, call_id and a known type are required')
    direction = _text(item, 'direction', 10)
    direction = direction if direction in ('inbound', 'outbound') else ''
    frm, to = _text(item, 'from'), _text(item, 'to')
    return NormalizedEvent(
        event_key=f'ev:{event_id}', call_id=call_id, status=kind, target=TYPES[kind], direction=direction,
        from_raw=frm, to_raw=to, remote_raw=frm if direction == 'inbound' else (to if direction else ''),
        agent_address=_text(item, 'extension', 120), occurred_at=_when(item), seq=_int(item, 'seq'),
        duration_s=_int(item, 'duration_s'), outcome=_text(item, 'outcome', 40),
        recording_url=_text(item, 'recording_url', 500), payload=clip_payload(item, PAYLOAD_KEYS))


class SignedContractAdapter(Adapter):
    key = 'signed'
    label = 'Signed event contract'
    capabilities = frozenset()

    def parse(self, request, connection, body):
        ts = G.timestamp(request)
        if ts is None:
            raise G.Refused(401, 'X-Cst0r-Timestamp is required')
        secret = connection.get_credentials().get('hmac_secret', '')
        sig = request.META.get('HTTP_X_CST0R_SIGNATURE', '')
        if not secret or not verify_signature(secret, G.signed_material(ts, body), sig):
            raise G.Refused(403, 'invalid or missing signature')
        try:
            doc = json.loads(body.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise G.Refused(400, 'body is not JSON')
        if not isinstance(doc, dict) or doc.get('v') != 1 or not isinstance(doc.get('events'), list):
            raise G.Refused(400, 'expected {"v": 1, "events": [...]}')
        if len(doc['events']) > MAX_EVENTS_PER_REQUEST:
            raise G.Refused(413, 'too many events in one request')
        return [_event(item) for item in doc['events']]
