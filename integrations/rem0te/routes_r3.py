"""
Contract ticket-rmm-v1 revision 3 routes from the ticket panel (roadmap
51.113): handoffs (P7), read-only diagnostics (P2) with their signed events
(P3), and remote launch links (P6).

Each is offered only when the pairing negotiated revision 3 and Rem0te lists
the capability (`rmm_handoff`, `diagnostics_readonly`, `remote_control`) in
its capabilities document (`pairing.advertised()`); a revision-1 or -2 peer,
or a revision-3 peer without the list, never sees these requests. View-only
remote sessions are never offered: Rem0te answers VIEW_ONLY_NOT_ENFORCEABLE.

The ticket panel's checks are unchanged (rmm_actions: verified same-customer
targets, technician access, RMM permissions and second-person approval).
Here the request is built in Rem0te's shape, stored on the RMMRequest exactly
as sent (a retry sends the same bytes under the same idempotency key), signed
with Clientst0r's request key and a delegation for the requesting
technician, and Rem0te's answers move only the RMMRequest row — never the
ticket, its comments or its status.

Diagnostic results arrive as signed events, pushed to /events or read by the
scheduler (`poll_open`, from integrations.rem0te.reconcile every minute).
Every event is verified with Rem0te's signing key before it is applied,
bound to this peer, organization and request, and applied once (sequence).
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import timedelta
from typing import Tuple

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import client, pairing, protocol, schema

logger = logging.getLogger('integrations.rem0te')

DIAG_POLL_EVERY = timedelta(seconds=20)
MAX_DIAG_BYTES = 32768           # within the contract's 1024..65536
LAUNCH_MAX_LIFETIME = timedelta(minutes=10)
SUMMARY_CHARS = 4000
DETAILS_CHARS = 3500

# Rem0te's diagnostic view status -> the RMMRequest transition event type.
DIAG_STATUS_EVENT = {
    'accepted': 'diagnostic.accepted', 'running': 'diagnostic.running', 'completed': 'diagnostic.completed',
    'failed': 'diagnostic.failed', 'rejected': 'diagnostic.rejected',
}
REFUSAL_TEXT = {
    'VIEW_ONLY_NOT_ENFORCEABLE': 'Rem0te cannot enforce a view-only session; use a control session.',
    'FORBIDDEN': 'Rem0te refused the technician or organization. Check the mappings in Rem0te.',
    'DELEGATION_INVALID': 'Rem0te refused the technician delegation. Check the delegation key and clocks.',
    'IDEMPOTENCY_KEY_MISMATCH': 'Rem0te refused the request: its Idempotency-Key header does not match the '
                                'request key.',
    'IDEMPOTENCY_CONFLICT': 'Rem0te already has a different request under this request key.',
    'REQUEST_ID_CONFLICT': 'Rem0te already has this request id under a different request key.',
    'CONTAINED': 'Rem0te has paused this kind of request for the business (containment).',
    'NOT_IN_CATALOG': 'Rem0te does not offer that diagnostic.',
    'ENDPOINT_NOT_READY': 'The computer is not ready in Rem0te (offline, or its agent is too old).',
    'NOT_FOUND': 'Rem0te does not know this computer for this organization.',
}


class Refused(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.message, self.status = message, status


def offers(connection, capability) -> bool:
    return capability in pairing.advertised(connection)


def _ticket_ref(ticket, with_revision=True):
    from psa_ai.services import evidence as ev
    from .jobs import ticket_ext_id
    out = {'id': ticket_ext_id(ticket), 'ref': ticket_ext_id(ticket)}
    if with_revision:
        out['revision'] = int((ev.ticket_revision(ticket) or '0')[:7] or '0', 16)
    return out


def _base(connection, user, ticket, endpoint_id, key, request_id, with_revision=True):
    return {
        'contract': protocol.CONTRACT,
        'request_id': str(request_id),
        'idempotency_key': f'cs-{user.pk}-{key}'[:128],
        'organization_id': pairing.organization_id(connection),
        'technician_id': pairing.technician_id(user),
        'ticket': _ticket_ref(ticket, with_revision),
        'rem0te_endpoint_id': endpoint_id,
    }


def handoff_body(*, connection, user, ticket, endpoint_id, key, request_id, context, note) -> dict:
    """P7: the ticket's redacted context (the same evidence "Analyze ticket"
    previews) as Rem0te's summary, the technician's note as details."""
    lines = []
    for item in (context or {}).get('items') or []:
        text = str(item.get('text') or '').strip()
        if text:
            lines.append(text)
    summary = '\n\n'.join(lines)[:SUMMARY_CHARS] or ticket.subject[:SUMMARY_CHARS] or ticket.ticket_number
    body = dict(_base(connection, user, ticket, endpoint_id, key, request_id),
                context={'summary': summary, 'details': (note or '')[:DETAILS_CHARS]})
    schema.validate('handoff-request', body)
    return body


def diagnostic_body(*, connection, user, ticket, endpoint_id, key, request_id, diagnostic) -> dict:
    body = dict(_base(connection, user, ticket, endpoint_id, key, request_id), diagnostic=diagnostic,
                max_result_bytes=MAX_DIAG_BYTES)
    schema.validate('diagnostic-request', body)
    return body


def _update(req, **fields):
    from psa_ai.models import RMMRequest
    RMMRequest.objects.filter(pk=req.pk).update(**fields, updated_at=timezone.now())
    for k, v in fields.items():
        setattr(req, k, v)


def _refusal(r) -> str:
    text = REFUSAL_TEXT.get(r.code) or f'Rem0te refused the request ({r.code}).'
    return f'{text} ({r.code}: {r.message})'[:500]


def _post(req, route, scope):
    """POST the stored body. Returns the Result, or None when nothing was
    sent (containment, kill switch, local configuration)."""
    body = req.payload.get('rem0te_body')
    if not body:
        _update(req, status='failed', error='No Rem0te request stored on this request.')
        return None
    stopped = client.containment_refusal(req.connection)
    if stopped:
        _update(req, status='unavailable', remote_status=stopped[0], error=stopped[1][:500])
        return None
    try:
        return client.request(req.connection, 'POST', route, body,
                              delegation=(scope, body['technician_id'],
                                          protocol.sha256_hex(protocol.canonical_json(body))))
    except (client.NotSent, protocol.ProtocolError) as e:
        _update(req, status='unavailable', error=f'Not sent to Rem0te: {getattr(e, "message", e)}'[:500])
        return None


def _failed(req, r) -> str:
    if r.transport in ('unreachable', 'timeout', 'read') or r.status >= 500 or r.status == 429:
        # Kept 'created': the scheduler re-sends the same body under the same key.
        _update(req, error=f'{r.message} Clientst0r will retry.'[:500])
        return 'retrying'
    status = 'rejected' if r.status in (400, 403, 404, 409, 423) else 'failed'
    _update(req, status=status, remote_status=r.code[:40], error=_refusal(r))
    return status


def send(req) -> str:
    if req.kind == 'handoff':
        return send_handoff(req)
    if req.kind == 'diagnostic':
        return send_diagnostic(req)
    _update(req, status='failed', error='Rem0te takes this kind of request through action proposals only.')
    return 'failed'


def send_handoff(req) -> str:
    r = _post(req, '/handoffs', 'handoffs:create')
    if r is None:
        return req.status
    if not r.ok:
        return _failed(req, r)
    data = r.data if isinstance(r.data, dict) else {}
    body = req.payload['rem0te_body']
    if schema.errors('handoff', data) or data.get('request_id') != body['request_id'] \
            or data.get('idempotency_key') != body['idempotency_key'] or data.get('status') != 'recorded':
        _update(req, status='failed', error='Rem0te answered with a handoff that does not match what was sent.')
        return 'failed'
    # Rem0te recorded the staff note: that 201 is the receipt (P7 has no events).
    _update(req, status='sent', remote_id=str(data.get('note_id') or '')[:100], remote_status='recorded',
            confirmed_at=timezone.now(), error='')
    return 'sent'


def send_diagnostic(req) -> str:
    r = _post(req, '/diagnostics/requests', 'diagnostics:read')
    if r is None:
        return req.status
    if not r.ok:
        return _failed(req, r)
    return 'pending' if apply_view(req, r.data if isinstance(r.data, dict) else {}) else 'failed'


def _result_text(view):
    result = view.get('result')
    if result is None:
        return None
    return {'text': result if isinstance(result, str) else json.dumps(result, indent=2, sort_keys=True),
            'truncated': bool(view.get('truncated'))}


def apply_view(req, view) -> bool:
    """Apply Rem0te's diagnostic view (the POST answer or a GET)."""
    from psa_ai.services import rmm_actions
    body = req.payload.get('rem0te_body') or {}
    if schema.errors('diagnostic-request-view', view) or view.get('request_id') != body.get('request_id') \
            or view.get('idempotency_key') != body.get('idempotency_key') \
            or view.get('rem0te_endpoint_id') != req.device_external_id:
        _update(req, status='failed', error='Rem0te answered with a diagnostic that does not match what was sent.')
        return False
    from psa_ai.models import RMMRequest
    RMMRequest.objects.filter(pk=req.pk, status='created').update(status='pending', remote_id=body['request_id'],
                                                                   remote_status=view['status'][:40])
    req.refresh_from_db()
    etype = DIAG_STATUS_EVENT.get(view['status'])
    seq = int(view.get('last_event_sequence') or 0)
    if etype and seq:
        rmm_actions.apply_event(req, etype, seq, {'message': view.get('error') or '', 'result': _result_text(view)})
    return True


def apply_signed_diagnostic_event(connection, signed: dict) -> Tuple[int, str]:
    """Verify and apply one signed diagnostic event {event, signature} (P3)."""
    from psa_ai.models import RMMRequest, RMMRequestEvent
    from psa_ai.services import rmm_actions
    errs = schema.errors('signed-diagnostic-event', signed)
    if errs:
        return 400, 'invalid: ' + '; '.join(errs[:3])
    event, signature = signed['event'], signed['signature']
    problem = protocol.verify_event_signature(event, signature, pairing.keyring(connection))
    if problem:
        logger.warning('Rem0te diagnostic event refused for connection %s: %s', connection.pk, problem)
        from . import health
        health.note(connection, 'inbound_auth', f'A diagnostic event did not verify with Rem0te\'s signing key '
                                                f'({problem}).', code='EVENT_SIGNATURE')
        return 401, problem
    from . import identity
    ident = identity.get(create=False)
    if event['peer_id'] != getattr(ident, 'peer_id', None) or event['organization_id'] != pairing.organization_id(
            connection):
        return 404, 'not for this peer or organization'
    snap = event.get('diagnostic') or {}
    req = RMMRequest.objects.filter(connection=connection, kind=RMMRequest.KIND_DIAGNOSTIC,
                                    remote_id=event['request_id']).first()
    if req is None or snap.get('request_id') != event['request_id'] \
            or snap.get('idempotency_key') != (req.payload.get('rem0te_body') or {}).get('idempotency_key') \
            or snap.get('rem0te_endpoint_id') != req.device_external_id:
        return 404, 'request unknown'
    try:
        with transaction.atomic():
            row = RMMRequestEvent.objects.create(request=req, event_id=event['event_id'], sequence=event['sequence'],
                                                 event_type=event['type'])
    except IntegrityError:
        return 200, 'duplicate'
    applied = rmm_actions.apply_event(req, event['type'], event['sequence'],
                                      {'message': snap.get('error') or '', 'result': _result_text(snap)})
    if applied:
        RMMRequestEvent.objects.filter(pk=row.pk).update(applied=True)
    return 200, 'applied' if applied else 'recorded'


def refresh_diagnostic(req, force=False) -> str:
    """Re-send an unsent diagnostic, or read its signed events."""
    if req.status == 'created' and not req.remote_id:
        return send_diagnostic(req)
    if req.status not in ('pending', 'received', 'running') or not req.remote_id:
        return req.status
    if not force and req.updated_at and timezone.now() - req.updated_at < DIAG_POLL_EVERY:
        return req.status
    if client.containment_refusal(req.connection):
        return req.status
    try:
        r = client.request(req.connection, 'GET', f'/diagnostics/requests/{req.remote_id}/events',
                           query={'after': req.last_event_sequence},
                           delegation=('diagnostics:read', pairing.technician_id(req.actor), None))
    except (client.NotSent, protocol.ProtocolError) as e:
        _update(req, error=str(getattr(e, 'message', e))[:500])
        return req.status
    if not r.ok or not isinstance(r.data, dict) or not isinstance(r.data.get('events'), list):
        _update(req, error=f'Could not read the diagnostic from Rem0te ({r.code}: {r.message})'[:500])
        return req.status
    for signed in r.data['events'][:100]:
        if isinstance(signed, dict):
            apply_signed_diagnostic_event(req.connection, signed)
    _update(req, error='')
    req.refresh_from_db()
    return req.status


def poll_open(connection=None, limit=100) -> int:
    from psa_ai.models import RMMRequest
    qs = RMMRequest.objects.filter(connection__provider_type='rem0te',
                                   kind__in=[RMMRequest.KIND_DIAGNOSTIC, RMMRequest.KIND_HANDOFF],
                                   status__in=['created', 'pending', 'received', 'running'])
    if connection is not None:
        qs = qs.filter(connection=connection)
    n = 0
    for req in qs.select_related('connection', 'actor').order_by('updated_at')[:limit]:
        try:
            if req.kind == RMMRequest.KIND_HANDOFF:
                if req.status == 'created':
                    send_handoff(req)
            else:
                refresh_diagnostic(req)
            n += 1
        except Exception:
            logger.exception('refreshing Rem0te request %s failed', req.pk)
    return n


def launch(connection, user, ticket, endpoint_id) -> Tuple[str, dict]:
    """P6: a launch link to Rem0te's own device page for the mapped
    technician (control only). Returns (url, audit facts). Raises Refused."""
    from integrations.providers.rmm.console import host_of, validated_console_url
    from integrations.ticket_rmm import launch_hosts
    request_id = uuid.uuid4()
    body = dict(_base(connection, user, ticket, endpoint_id, f'launch-{request_id.hex}', request_id,
                      with_revision=False), mode='control')
    schema.validate('remote-launch-request', body)
    stopped = client.containment_refusal(connection)
    if stopped:
        raise Refused(stopped[1], 503)
    try:
        r = client.request(connection, 'POST', '/remote/launch', body,
                           delegation=('remote:launch', body['technician_id'],
                                       protocol.sha256_hex(protocol.canonical_json(body))))
    except (client.NotSent, protocol.ProtocolError) as e:
        raise Refused(f'Not sent to Rem0te: {getattr(e, "message", e)}', 503)
    if not r.ok:
        raise Refused(_refusal(r) if r.code else r.message)
    data = r.data if isinstance(r.data, dict) else {}
    if schema.errors('remote-launch', data) or data.get('request_id') != body['request_id'] \
            or data.get('rem0te_endpoint_id') != endpoint_id or data.get('mode') != 'control':
        raise Refused('Rem0te answered with a launch that does not match what was asked for.')
    raw = str(data.get('launch_url') or '')
    url = validated_console_url(raw, launch_hosts(connection))
    expires = parse_datetime(str(data.get('expires_at') or ''))
    now = timezone.now()
    if not url:
        raise Refused('Refused the session from Rem0te: the launch address is not an https address on this '
                      f'connection\'s Rem0te host (host {host_of(raw)[:100] or "none"}).')
    if expires is None or expires <= now or expires > now + LAUNCH_MAX_LIFETIME:
        raise Refused('Refused the session from Rem0te: the launch address has no valid short expiry.')
    return url, {'launch': body['request_id'], 'host': host_of(url)}
