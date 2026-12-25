"""Twilio Programmable Voice (roadmap 99.1 / 99.5 / 99.11).

Built only from Twilio's public documentation (checked 2026-12-24):

* Webhook security (twilio.com/docs/usage/webhooks/webhooks-security and the
  reference validator in the twilio-python SDK, request_validator.py):
  ``X-Twilio-Signature`` = Base64(HMAC-SHA1(auth token, URL + every POST
  parameter name and value, names sorted)). The SDK checks the URL with and
  without the default port, because the port is signed inconsistently; we do
  the same. Requests signed with a configured shared key
  (``X-Twilio-Webhooks-Signature-Settings``) are refused: not supported here.
* Twilio documents no timestamp or nonce for replay protection. We add our
  own: the signed ``Timestamp`` parameter (RFC 2822, sent with call-progress
  events) must be within the webhook guard's window when present, the signed
  material is claimed once (api_access.webhook_guard), and every event is
  de-duplicated permanently by CallSid + SequenceNumber + CallStatus.
* Call resource (twilio.com/docs/voice/api/call-resource): POST
  /2010-04-01/Accounts/{AccountSid}/Calls.json with To, From, Twiml,
  StatusCallback and StatusCallbackEvent (initiated ringing answered
  completed); callbacks carry CallSid, ParentCallSid, CallStatus, Direction,
  From, To, CallDuration, SequenceNumber, Timestamp, RecordingUrl.
* TwiML <Dial callerId> with <Number statusCallbackEvent statusCallback>
  (twilio.com/docs/voice/twiml/dial, /number) reports the dialled leg with
  ParentCallSid set.

State honesty: a parent leg reaching ``in-progress`` means Twilio is running
TwiML (or the technician picked up their own phone for click-to-call), not
that the other person answered. Only a child leg (ParentCallSid present)
reaching ``in-progress`` marks the call connected.
"""
import base64
import email.utils
import hashlib
import hmac
import re
from urllib.parse import urlsplit, urlunsplit
from xml.sax.saxutils import escape, quoteattr

from django.http import QueryDict
from django.utils import timezone

from api_access import webhook_guard as G

from ..models import STATE_CONNECTED, STATE_DIALING, STATE_RINGING
from .base import (
    TARGET_ENDED,
    Adapter,
    NormalizedEvent,
    ProviderError,
    ProviderTimeout,
    clip_payload,
)

API_BASE = 'https://api.twilio.com/2010-04-01'
TIMEOUT_SECONDS = 10
ACCOUNT_SID_RE = re.compile(r'^AC[0-9a-fA-F]{32}$')
CALL_SID_RE = re.compile(r'^CA[0-9a-fA-F]{32}$')
TERMINAL = frozenset({'completed', 'busy', 'failed', 'no-answer', 'canceled'})
PAYLOAD_KEYS = ['CallSid', 'ParentCallSid', 'CallStatus', 'Direction', 'CallDuration', 'SequenceNumber',
                'Timestamp', 'SipResponseCode', 'StirStatus', 'CallbackSource']
EVENTS = 'initiated ringing answered completed'


def compute_signature(token, url, params):
    """The X-Twilio-Signature value for ``url`` and form ``params`` (a QueryDict)."""
    material = url
    for name in sorted(set(params.keys())):
        for value in sorted(set(params.getlist(name))):
            material += name + value
    mac = hmac.new(token.encode('utf-8'), material.encode('utf-8'), hashlib.sha1)
    return base64.b64encode(mac.digest()).decode('ascii')


def _url_variants(url):
    parts = urlsplit(url)
    host = parts.hostname or ''
    default = 443 if parts.scheme == 'https' else 80
    with_port = urlunsplit((parts.scheme, f'{host}:{parts.port or default}', parts.path, parts.query, ''))
    without = urlunsplit((parts.scheme, host, parts.path, parts.query, ''))
    return {url, with_port, without}


def signature_valid(token, url, params, signature):
    if not token or not signature:
        return False
    return any(hmac.compare_digest(compute_signature(token, u, params), signature) for u in _url_variants(url))


def _occurred_at(raw):
    if not raw:
        return None
    try:
        when = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        raise G.Refused(400, 'invalid Timestamp')
    if when.tzinfo is None:
        raise G.Refused(400, 'invalid Timestamp')
    if abs((timezone.now() - when).total_seconds()) > G.TOLERANCE:
        raise G.Refused(401, 'timestamp outside the allowed window')
    return when


def _target(status, is_child, direction):
    if status in TERMINAL:
        return TARGET_ENDED if not is_child else ''
    if status == 'in-progress':
        if is_child:
            return STATE_CONNECTED
        return STATE_DIALING if direction == 'outbound' else STATE_RINGING
    if status in ('queued', 'initiated'):
        return STATE_RINGING if is_child or direction == 'inbound' else STATE_DIALING
    if status == 'ringing':
        return STATE_RINGING
    return ''


def _direction(raw):
    if raw == 'inbound':
        return 'inbound'
    if raw == 'outbound-api':
        return 'outbound'
    return ''


def _int_or_none(raw):
    raw = (raw or '').strip()
    return int(raw) if raw.isdigit() and len(raw) < 10 else None


def _call_ids(params):
    sid = params.get('CallSid', '')
    parent = params.get('ParentCallSid', '')
    if not CALL_SID_RE.match(sid) or (parent and not CALL_SID_RE.match(parent)):
        raise G.Refused(400, 'invalid CallSid')
    return sid, parent


def _addresses(ev, params, is_child, direction):
    """Who is who. Parent leg: From / To. A dialled child leg of an inbound
    call (``outbound-dial``) rings an agent, so its To is the agent's address;
    a click-to-call child leg rings the customer, and ingest ignores the
    address for a call it placed itself."""
    if is_child:
        if params.get('Direction', '') == 'outbound-dial':
            ev.agent_address = params.get('To', '')[:120]
        return
    ev.from_raw, ev.to_raw = params.get('From', '')[:120], params.get('To', '')[:120]
    ev.remote_raw = ev.from_raw if direction == 'inbound' else ''
    ev.agent_address = ev.to_raw if direction == 'outbound' else ''


def _event(params, occurred_at):
    sid, parent = _call_ids(params)
    status = (params.get('CallStatus') or '')[:40]
    is_child = bool(parent)
    direction = '' if is_child else _direction(params.get('Direction', ''))
    seq = _int_or_none(params.get('SequenceNumber'))
    ev = NormalizedEvent(
        event_key=f'{sid}:{"" if seq is None else seq}:{status}', call_id=parent or sid, status=status,
        target=_target(status, is_child, direction), leg='child' if is_child else 'parent', direction=direction,
        occurred_at=occurred_at or timezone.now(), seq=seq, outcome=status if status in TERMINAL else '',
        duration_s=None if is_child else _int_or_none(params.get('CallDuration')),
        recording_url=(params.get('RecordingUrl') or '')[:500],
        payload=clip_payload(params, PAYLOAD_KEYS))
    _addresses(ev, params, is_child, direction)
    return ev


class TwilioAdapter(Adapter):
    key = 'twilio'
    label = 'Twilio Programmable Voice'
    capabilities = frozenset({'click_to_call'})

    def credential_fields(self):
        return [('account_sid', 'Account SID', False), ('auth_token', 'Auth token (verifies webhook signatures)', True),
                ('api_key_sid', 'API key SID (optional, for click-to-call)', False),
                ('api_key_secret', 'API key secret (optional)', True)]

    def parse(self, request, connection, body):
        if request.META.get('HTTP_X_TWILIO_WEBHOOKS_SIGNATURE_SETTINGS'):
            raise G.Refused(403, 'shared-key signatures are not supported')
        if 'application/x-www-form-urlencoded' not in (request.content_type or ''):
            raise G.Refused(415, 'form-encoded body required')
        params = QueryDict(body, encoding='utf-8')
        token = connection.get_credentials().get('auth_token', '')
        sig = request.META.get('HTTP_X_TWILIO_SIGNATURE', '')
        if not signature_valid(token, request.build_absolute_uri(), params, sig):
            raise G.Refused(403, 'invalid or missing signature')
        account = connection.get_credentials().get('account_sid', '')
        if params.get('AccountSid', '') != account:
            raise G.Refused(403, 'account does not match this connection')
        ev = _event(params, _occurred_at(params.get('Timestamp', '')))
        ev.correlation = (request.GET.get('c') or '')[:36]
        return [ev]

    def originate(self, connection, agent_address, target_e164, callback_url):
        creds = connection.get_credentials()
        account = creds.get('account_sid', '')
        if not ACCOUNT_SID_RE.match(account) or not connection.caller_id_e164:
            raise ProviderError('Connection is missing the account SID or the caller ID number.')
        auth = (creds.get('api_key_sid'), creds.get('api_key_secret'))
        if not all(auth):
            auth = (account, creds.get('auth_token', ''))
        twiml = (f'<Response><Dial callerId={quoteattr(connection.caller_id_e164)}>'
                 f'<Number statusCallbackEvent="{EVENTS}" statusCallback={quoteattr(callback_url)}>'
                 f'{escape(target_e164)}</Number></Dial></Response>')
        data = [('To', agent_address), ('From', connection.caller_id_e164), ('Twiml', twiml),
                ('StatusCallback', callback_url)] + [('StatusCallbackEvent', e) for e in EVENTS.split()]
        return _post_call(f'{API_BASE}/Accounts/{account}/Calls.json', auth, data)


def _session():
    import requests

    from core.safe_http import PUBLIC_WEB, guard_session
    # max_retries=0: creating a call is not idempotent. A retry could ring
    # the technician and the customer twice, so a failure is reported, not retried.
    return guard_session(requests.Session(), PUBLIC_WEB, max_retries=0, total_timeout=TIMEOUT_SECONDS)


def _post_call(url, auth, data):
    import requests
    try:
        resp = _session().post(url, data=data, auth=auth, timeout=(5, TIMEOUT_SECONDS))
    except requests.Timeout:
        raise ProviderTimeout('No answer from the provider within the timeout.')
    except requests.RequestException:
        raise ProviderError('Could not reach the provider.')
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code >= 400:
        code = body.get('code', '') if isinstance(body, dict) else ''
        raise ProviderError(f'Provider refused the call (HTTP {resp.status_code}'
                            f'{", code " + str(code)[:10] if code else ""}).')
    sid = body.get('sid', '') if isinstance(body, dict) else ''
    if not CALL_SID_RE.match(sid or ''):
        raise ProviderError('Provider answer had no call id.')
    return sid
