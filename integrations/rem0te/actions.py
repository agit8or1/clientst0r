"""
Rem0te action proposals from a ticket (contract ticket-rmm-v1,
POST /action-proposals, GET /action-proposals/{job_id}).

A proposal authorizes nothing. Clientst0r proposes one of the catalog
actions Rem0te advertised in its capabilities (`features.actions`, e.g.
`windows.service.start@1`) that Clientst0r defines itself (catalog.py: fixed
parameters, or — revision 4, proposed and inactive — parameters validated
against the action's agreed schema) — there is no field for a command,
script, path or URL. Rem0te checks the delegated technician's live access to the computer,
answers `awaiting_approval` with an `approval_url`, and approval happens
there, by passkey, by Rem0te's approvers. Clientst0r shows the link and
Rem0te's status; it never marks anything approved and nothing here can close
the ticket or reply to the customer.

The proposal is stored on the RMMRequest (kind fix_referral) exactly as sent,
so a retry after a restart sends the same bytes under the same
idempotency key: Rem0te answers 200 with the original proposal.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import client, pairing, protocol, schema

logger = logging.getLogger('integrations.rem0te')

POLL_EVERY = timedelta(seconds=30)
EXPIRY_GRACE = timedelta(minutes=10)

# Rem0te's proposal status → RMMRequest.status.
STATUS_MAP = {
    'awaiting_approval': 'received',
    'approved': 'approved',
    'dispatched': 'running',
    'succeeded': 'succeeded',
    'failed': 'failed',
    'refused_by_endpoint': 'failed',
    'not_executed': 'failed',
    'unknown': 'failed',
    'rejected': 'rejected',
    'canceled': 'rejected',
    'expired': 'expired',
}
OPEN_REMOTE = {'awaiting_approval', 'approved', 'dispatched'}
# Outcomes that let Rem0te's 'succeeded' stand. Any other reported outcome
# (failed, refused, not_executed, uncertain) is recorded as failed: an
# unsuccessful or unknown result is never recorded as success.
SUCCESS_OUTCOMES = (None, 'succeeded', 'already_running')


def local_status(data, note='') -> tuple[str, str]:
    """(RMMRequest.status, status note) for Rem0te's proposal status and outcome."""
    status = STATUS_MAP.get(data.get('status'), 'failed')
    outcome = data.get('outcome')
    if status == 'succeeded' and outcome not in SUCCESS_OUTCOMES:
        why = (f'Rem0te reported the job finished with outcome "{client.safe_text(outcome, 20)}"; '
               'Clientst0r does not record that as a success.')
        return 'failed', (note + ' ' if note else '') + why
    return status, note

REFUSAL_TEXT = {
    'ACTION_NOT_IN_CATALOG': 'Rem0te does not offer that action.',
    'PARAMS_NOT_ALLOWED': 'Rem0te refused the action\'s parameters.',
    'ACTION_NOT_GRANTED': 'Your Rem0te account may not request that action on this computer.',
    'PROTECTED_DEVICE_CLASS': 'Rem0te protects this kind of computer from that action.',
    'ENDPOINT_NOT_READY': 'The computer is not ready for actions in Rem0te (offline, or its agent is too old).',
    'ACTION_PENDING': 'Rem0te already has an open action on this computer.',
    'ACTION_UNRECONCILED': 'An earlier action on this computer has not been reconciled in Rem0te.',
    'APPROVAL_SIGNER_ERROR': 'Rem0te\'s approval signer is unavailable; try again later.',
    'APPROVAL_SIGNER_REFUSED': 'Rem0te\'s approval signer refused the plan.',
    'FORBIDDEN': 'Rem0te refused the technician or organization. Check the mappings in Rem0te.',
    'DELEGATION_INVALID': 'Rem0te refused the technician delegation. Check the delegation key and clocks.',
    'IDEMPOTENCY_CONFLICT': 'Rem0te already has a different proposal under this request key.',
    # Contract revision 3 (Rem0te 0.158+): the Idempotency-Key header and request ids.
    'IDEMPOTENCY_KEY_MISMATCH': 'Rem0te refused the request: its Idempotency-Key header does not match the '
                                'request key.',
    'REQUEST_ID_CONFLICT': 'Rem0te already has this request id under a different request key.',
    # Codes Rem0te 0.31-0.68 can return on the proposal path (apps/api/src/actions/actions.service.ts,
    # re-wrapped into the contract envelope by integration/action-proposals.service.ts).
    'ACTION_NOT_DIRECT': 'Rem0te does not allow that action to run without approval.',
    'NOT_ALLOWED': 'Rem0te does not allow that action for this computer or business.',
    'BAD_TARGETS': 'Rem0te refused the target computer for that action.',
    'AGENT_MAY_STILL_RUN': 'The computer\'s agent may still be running an earlier action; Rem0te refused a new one.',
    'NOT_RECONCILABLE': 'Rem0te cannot reconcile an earlier action on this computer yet.',
    'INVALID_REQUEST': 'Rem0te refused the request as invalid.',
    'REFUSED': 'Rem0te refused the proposal without a specific reason.',
}

# Not a refusal of this proposal: the business is set so that only people
# signed in to Rem0te's portal can request actions. Shown as unavailable with
# what to change, like a containment pause.
DIRECT_MODE = ('Rem0te runs this business in direct mode (no second approver), so it accepts action requests only '
               'from people signed in to the Rem0te portal. Nothing was proposed.')
DIRECT_MODE_ACTION = ('A Rem0te administrator switches the business back to signed approvals on the approval signer, '
                      'or the technician requests the action in the Rem0te portal.')


def proposal_body(*, connection, user, ticket, device_external_id, action_key, reason, origin, key, params=None,
                  starts_in_minutes=0, window_hours=4) -> dict:
    """The canonical proposal, every default explicit (req_sha256 covers the
    body after defaults). `params` are the validated parameters of a catalog
    action that takes them (catalog.coerce_params); otherwise the action's
    fixed parameters."""
    from .catalog import DEFINITIONS
    from .jobs import ticket_ext_id
    action = DEFINITIONS[action_key]
    body = {
        'contract': protocol.CONTRACT,
        'idempotency_key': f'cs-{user.pk}-{key}'[:128],
        'organization_id': pairing.organization_id(connection),
        'technician_id': pairing.technician_id(user),
        'rem0te_endpoint_id': device_external_id,
        'action': {'id': action['id'], 'version': action['version']},
        'params': dict(params if params is not None else action['params']),
        'reason': reason[:500],
        'origin': origin,
        'ticket_ref': ticket_ext_id(ticket),
        'starts_in_minutes': int(starts_in_minutes),
        'window_hours': int(window_hours),
    }
    schema.validate('action-proposal-request', body)
    return body


def _update(req, **fields):
    from psa_ai.models import RMMRequest
    RMMRequest.objects.filter(pk=req.pk).update(**fields, updated_at=timezone.now())
    for k, v in fields.items():
        setattr(req, k, v)


def _apply_proposal(req, data) -> bool:
    if schema.errors('action-proposal', data) or data.get('idempotency_key') != req.payload['rem0te_proposal'][
            'idempotency_key'] or data.get('rem0te_endpoint_id') != req.device_external_id:
        _update(req, error='Rem0te answered with a proposal that does not match what was sent.')
        return False
    approval = str(data.get('approval_url') or '')
    note = client.safe_text(data.get('status_reason') or '', 300)
    observed = data.get('observed')
    if isinstance(observed, dict):
        note = (note + ' ' if note else '') + 'Observed: ' + ', '.join(
            f'{client.safe_text(k, 20)}={client.safe_text(v, 30)}' for k, v in list(observed.items())[:6])
    status, note = local_status(data, note)
    window = data.get('window') if isinstance(data.get('window'), dict) else {}
    try:
        not_after = parse_datetime(str(window.get('not_after') or ''))
    except ValueError:
        not_after = None
    _update(req, remote_id=str(data['job_id'])[:100], remote_status=data['status'][:40],
            status=status, status_note=note[:500], error='',
            approval_url=approval[:500] if approval.startswith('https://') else '',
            confirmed_at=req.confirmed_at or timezone.now(),
            approvals_required=max(0, min(int(data.get('approvals_required') or 0), 100)),
            customer_signoff=bool(data.get('customer_signoff')),
            approval_expires_at=not_after,
            remote_outcome=client.safe_text(data.get('outcome') or '', 20),
            observed=({client.safe_text(k, 20): client.safe_text(v, 60) for k, v in list(observed.items())[:6]}
                      if isinstance(observed, dict) else {}))
    from psa_ai.services import rmm_outcomes
    rmm_outcomes.record(req)
    return True


def actor_refusal(req) -> str:
    """'' when the proposing technician may still have this proposal sent or
    tracked, else why not. Checked before every request that carries the
    technician's delegation (the first send, every re-send after an outage,
    every status read): the live permission for this risk, on this device,
    for this ticket's customer, and the device still being this pairing's
    computer for that customer."""
    from rmm_permissions import can
    from psa_ai.services.rmm_actions import RMM_ACTION
    ticket = req.ticket
    if not (req.organization_id == ticket.organization_id == req.connection.organization_id):
        return 'The ticket or the pairing now belongs to a different customer.'
    device = req.device
    if device is None or device.connection_id != req.connection_id or device.organization_id != ticket.organization_id \
            or str(device.external_id or '') != req.device_external_id:
        return 'The computer is no longer this customer\'s computer on this pairing.'
    action = RMM_ACTION['fix_high' if req.fix_risk == 'high' else 'fix_low']
    d = can(req.actor, ticket.organization, action, device=device, ticket=ticket)
    if not d.allowed:
        return 'The technician who proposed this no longer holds the permission for it.'
    return ''


def send(req) -> str:
    body = req.payload.get('rem0te_proposal')
    if not body:
        _update(req, status='failed', error='No Rem0te proposal stored on this request.')
        return 'failed'
    stopped = client.containment_refusal(req.connection)
    if stopped:
        _update(req, status='unavailable', remote_status=stopped[0], error=stopped[1][:500])
        return 'unavailable'
    why = actor_refusal(req)
    if why:
        _update(req, status='unavailable', remote_status='ACTOR_NOT_PERMITTED',
                error=f'Not sent to Rem0te: {why}'[:500])
        return 'unavailable'
    try:
        r = client.request(req.connection, 'POST', '/action-proposals', body,
                           delegation=('actions:propose', body['technician_id'],
                                       protocol.sha256_hex(protocol.canonical_json(body))))
    except (client.NotSent, protocol.ProtocolError) as e:
        _update(req, status='unavailable', error=f'Not sent to Rem0te: {getattr(e, "message", e)}'[:500])
        return 'unavailable'
    if r.ok:
        _apply_proposal(req, r.data if isinstance(r.data, dict) else {})
        return 'pending'
    if r.transport in ('unreachable', 'timeout', 'read') or r.status >= 500 or r.status == 429:
        # Kept 'created': the poller re-sends the same proposal, and Rem0te's
        # idempotency answers with the original if the first one landed.
        _update(req, error=f'{r.message} Clientst0r will retry.'[:500])
        return 'retrying'
    from . import health
    if r.code == 'CONTAINED' or r.status == 423:
        # A containment pause: not a rejection of this proposal. Rem0te's
        # free-text pause reason is not kept.
        why = ('Rem0te has paused approved actions for this business (containment). Nothing was proposed; propose '
               'it again once a Rem0te administrator lifts the pause.')
        _update(req, status='unavailable', remote_status='CONTAINED', error=why)
        health.note(req.connection, 'actions', why, code='CONTAINED',
                    action='A Rem0te administrator lifts the pause once the review is done.')
        return 'unavailable'
    if r.code == 'DIRECT_MODE_PORTAL_ONLY':
        _update(req, status='unavailable', remote_status=r.code, error=DIRECT_MODE)
        health.note(req.connection, 'actions', DIRECT_MODE, code=r.code, action=DIRECT_MODE_ACTION)
        return 'unavailable'
    known = r.code in REFUSAL_TEXT
    text = REFUSAL_TEXT[r.code] if known else f'Rem0te refused the proposal with a code Clientst0r does not recognise ({r.code}).'
    # Only a recognised contract refusal is shown as "Rejected"; anything else
    # (an unknown code, or an answer outside the contract's error envelope) is
    # a failure, so it never reads as an approver's decision.
    _update(req, status='rejected' if known and r.status in (400, 403, 409) else 'failed', remote_status=r.code[:40],
            error=f'{text} ({r.code}: {r.message})'[:500])
    if r.status not in (400, 409):
        health.note(req.connection, 'actions', f'{text} ({r.code})', code=r.code)
    return 'failed'


def refresh(req, force=False) -> str:
    """Re-send an unsent proposal, or read Rem0te's status for a sent one."""
    if req.status in ('created',) and not req.remote_id:
        return send(req)
    if req.remote_status not in OPEN_REMOTE or not req.remote_id:
        return req.status
    if not force and req.updated_at and timezone.now() - req.updated_at < POLL_EVERY:
        return req.status
    stopped = client.containment_refusal(req.connection)
    if stopped:
        _update(req, error=f'Status not read from Rem0te: {stopped[1]}'[:500])
        return req.status
    why = actor_refusal(req)
    if why:
        # No token is minted for a technician who lost access. Rem0te
        # re-checks the technician itself before anything runs; Clientst0r
        # keeps the last status it read and says why it stopped reading.
        _update(req, error=f'Status no longer read from Rem0te: {why}'[:500])
        return req.status
    try:
        r = client.request(req.connection, 'GET', f'/action-proposals/{req.remote_id}',
                           delegation=('actions:read', pairing.technician_id(req.actor), None))
    except (client.NotSent, protocol.ProtocolError) as e:
        _update(req, error=str(getattr(e, 'message', e))[:500])
        return req.status
    if r.ok and isinstance(r.data, dict):
        _apply_proposal(req, r.data)
    else:
        _update(req, error=f'Could not read the proposal from Rem0te ({r.code}: {r.message})'[:500])
        if req.remote_status == 'awaiting_approval' and req.approval_expires_at \
                and timezone.now() > req.approval_expires_at + EXPIRY_GRACE:
            # Rem0te's approval window is over and Rem0te cannot be asked:
            # nothing can be approved any more, so stop showing it as open.
            _update(req, status='expired', remote_status='expired',
                    status_note='The approval window ended (Rem0te could not be reached to confirm).')
            from psa_ai.services import rmm_outcomes
            rmm_outcomes.record(req)
    return req.status


def poll_open(limit=100, connection=None) -> int:
    from psa_ai.models import RMMRequest
    n = 0
    qs = (RMMRequest.objects.filter(connection__provider_type='rem0te', kind=RMMRequest.KIND_FIX)
          .exclude(status__in=['succeeded', 'failed', 'rejected', 'expired', 'unavailable', 'completed', 'sent'])
          .exclude(payload__has_key='rem0te_body'))   # revision-3 fix referrals: routes_r3.poll_open (51.113)
    if connection is not None:
        qs = qs.filter(connection=connection)
    qs = qs.select_related('connection', 'actor').order_by('updated_at')[:limit]
    for req in qs:
        try:
            refresh(req)
            n += 1
        except Exception:
            logger.exception('refreshing Rem0te proposal %s failed', req.pk)
    return n
