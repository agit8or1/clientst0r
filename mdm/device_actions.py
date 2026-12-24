"""106.4 Approved device actions: lock and retire on Microsoft Intune.

1. request(): a technician who may manage MDM at the customer and holds the
   RMM ``device.administer`` permission asks for a lock or retire of one
   current device of that customer. The request is bound to a digest of the
   exact action and needs a second person's approval (rmm_permissions
   approvals; at least a peer).
2. send(): the requester only, approved, with a fresh step-up and (for
   retire) the device name typed as confirmation. The approval is consumed,
   then the action is posted to Intune through the connection's SEPARATE
   administrative app registration (MdmConnection.action_credentials) — never
   the read credentials — and the device is read back: the request is
   CONFIRMED only when Intune lists the action in deviceActionResults.
3. check(): reads the device back again for a request still waiting.

Wipe is not offered. Unauthorized requests never reach Intune: every check
runs before a client is built. Audited as object_type mdm.MdmDeviceAction.
"""
from __future__ import annotations

import hashlib
import json

from django.db import transaction
from django.utils import timezone

from .models import MdmDevice
from .models import MdmDeviceAction as A

ACTION = 'device.administer'
GRAPH_NAMES = {'lock': 'remoteLock', 'retire': 'retire'}
SUPPORTED_PROVIDERS = ('intune',)


class DeviceActionError(Exception):
    pass


def digest_for(device, action):
    payload = json.dumps({'org': device.organization_id, 'connection': device.connection_id, 'device': device.pk,
                          'provider_id': device.provider_id, 'action': action}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _audit(user, act, description, request=None, success=True):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='update' if act.pk else 'create', organization=act.organization,
                 object_type='mdm.MdmDeviceAction', object_id=act.pk, object_repr=str(act)[:200],
                 description=description[:1000], path=getattr(request, 'path', '') or '', success=success,
                 extra_data={'event': 'mdm_device_action', 'status': act.status, 'action': act.action,
                             'digest': act.digest})


def _check_request(user, device, action):
    from rmm_permissions.decision import can

    from .access import MANAGE, can_act_on
    if action not in GRAPH_NAMES:
        raise DeviceActionError('Choose lock or retire.')
    if device.organization_id is None or device.removed_at is not None:
        raise DeviceActionError('Only a current device mapped to a customer can be acted on.')
    if device.connection.provider not in SUPPORTED_PROVIDERS:
        raise DeviceActionError('Device actions are offered for Microsoft Intune only.')
    if not can_act_on(user, device.organization_id, MANAGE):
        raise DeviceActionError('You may not manage device management at this customer.')
    d = can(user, device.organization, ACTION)
    if not d.allowed:
        raise DeviceActionError(d.reason)
    return d


def request(user, device, action, reason, *, ticket=None, proposal=None, http_request=None):
    from rmm_permissions.approvals import request_approval
    reason = (reason or '').strip()
    if not reason:
        raise DeviceActionError('Give a reason; approvers see it.')
    if ticket is not None and ticket.organization_id != device.organization_id:
        raise DeviceActionError('That ticket belongs to a different customer.')
    _check_request(user, device, action)
    digest = digest_for(device, action)
    with transaction.atomic():
        act = A.objects.create(organization_id=device.organization_id, connection=device.connection, device=device,
                               action=action, reason=reason[:500], digest=digest, ticket=ticket,
                               m365_proposal=proposal, requested_by=user)
        summary = f'{act.get_action_display()} of {device} at {device.organization.name}. Reason: {reason}'
        act.approval = request_approval(user, device.organization, ACTION, digest=digest, summary=summary,
                                        request=http_request)
        act.save(update_fields=['approval'])
        _audit(user, act, f'Device action requested: {summary}', http_request)
    return act


def requests_for_proposal(prop, actor):
    """One request per device of an offboarding proposal (never twice)."""
    spec = prop.spec
    ids = []
    for device in MdmDevice.objects.filter(pk__in=spec.get('device_ids') or [], organization_id=prop.organization_id):
        existing = A.objects.filter(m365_proposal=prop, device=device).first()
        if existing is None:
            try:
                existing = request(actor, device, spec['device_action'],
                                   f'Offboarding of {spec["upn"]} (proposal #{prop.pk})', ticket=prop.ticket,
                                   proposal=prop)
            except DeviceActionError:
                continue
        ids.append(existing.pk)
    return ids


def refresh_status(act):
    from rmm_permissions.models import RMMApproval
    if act.status != A.PENDING_APPROVAL or act.approval_id is None:
        return act
    a = act.approval
    if a.status == RMMApproval.APPROVED and a.expires_at > timezone.now():
        act.status = A.APPROVED
    elif a.status == RMMApproval.REJECTED:
        act.status = A.REJECTED
    elif a.status == RMMApproval.CANCELLED or a.expires_at <= timezone.now():
        act.status = A.CANCELLED
    else:
        return act
    act.save(update_fields=['status', 'updated_at'])
    return act


def client_for(conn):
    """The administrative client of an Intune connection (separate app)."""
    from integrations.providers.m365_admin import AdminGraphError, M365AdminClient
    if not conn.actions_enabled:
        raise DeviceActionError('Device actions are off for this connection.')
    creds = conn.get_action_credentials()
    if (creds.get('tenant_id') or '') != (conn.account_ref or '').strip():
        raise DeviceActionError('The action app registration was saved for another tenant; enter it again.')
    if creds.get('client_id') and creds.get('client_id') == conn.get_credentials().get('client_id'):
        raise DeviceActionError('The action app registration must be a different app from the read one.')
    try:
        return M365AdminClient(conn.account_ref.strip(), creds.get('client_id', ''), creds.get('client_secret', ''))
    except AdminGraphError as exc:
        raise DeviceActionError(str(exc)) from exc


def _authorize_send(http_request, act, typed):
    from tech_access.protected import has_fresh_auth
    refresh_status(act)
    if act.requested_by_id != http_request.user.pk:
        raise DeviceActionError('Only the person who requested it sends it.')
    if act.status != A.APPROVED:
        raise DeviceActionError('This request is not approved and ready to send.')
    if not has_fresh_auth(http_request):
        raise DeviceActionError('Confirm your password (step-up) first.')
    if act.action == A.ACTION_RETIRE and (typed or '').strip() != (act.device.name or act.device.provider_id):
        raise DeviceActionError('Type the device name exactly to confirm the retire.')
    if digest_for(act.device, act.action) != act.digest or act.device.organization_id != act.organization_id:
        raise DeviceActionError('The device changed since the request; request it again.')
    _check_request(http_request.user, act.device, act.action)


def send(http_request, act, typed='', client_factory=None):
    from integrations.providers.m365_admin import AdminGraphError
    from rmm_permissions.decision import rmm_action
    _authorize_send(http_request, act, typed)
    client = (client_factory or client_for)(act.connection)
    d = rmm_action(http_request.user, act.organization, ACTION, digest=act.digest, request=http_request,
                   consume_approval=True)
    if not d.permitted_now:
        raise DeviceActionError(d.reason or 'Not permitted now.')
    act.sent_by, act.sent_at = http_request.user, timezone.now()
    try:
        client.device_action(act.device.provider_id, act.action)
    except AdminGraphError as exc:
        act.status, act.result_message = A.FAILED, str(exc)[:500]
        act.save()
        _audit(http_request.user, act, f'Device action failed at Intune: {exc}', http_request, success=False)
        return act
    act.status = A.SENT
    act.save()
    _audit(http_request.user, act, 'Device action sent to Intune.', http_request)
    return _read_back(http_request, act, client)


LIVE_STATES = ('pending', 'active', 'done')


def _action_result(device, name):
    """The device's result row for action `name` that Intune accepted."""
    for r in device.get('deviceActionResults') or []:
        if not isinstance(r, dict):
            continue
        if str(r.get('actionName')).lower() == name.lower() and str(r.get('actionState')).lower() in LIVE_STATES:
            return r
    return None


def _read_back(http_request, act, client):
    from integrations.providers.m365_admin import AdminGraphError
    try:
        dev = client.managed_device(act.device.provider_id)
    except AdminGraphError as exc:
        act.result_message = f'Sent; read-back failed ({exc}).'[:500]
        act.save(update_fields=['result_message', 'updated_at'])
        return act
    hit = _action_result(dev, GRAPH_NAMES[act.action])
    if hit is None:
        act.result_message = 'Sent; Intune does not list the action yet. Check again later.'
        act.save(update_fields=['result_message', 'updated_at'])
        return act
    act.status, act.confirmed_at = A.CONFIRMED, timezone.now()
    act.provider_confirmation = {k: hit.get(k) for k in ('actionName', 'actionState', 'startDateTime',
                                                          'lastUpdatedDateTime')}
    act.provider_confirmation['managementState'] = dev.get('managementState')
    act.result_message = f'Confirmed by Intune: {hit.get("actionName")} {hit.get("actionState")}.'
    act.save()
    _audit(http_request.user, act, act.result_message, http_request)
    if act.ticket_id:
        from integrations.m365_tenant.proposals import ticket_note
        ticket_note(act.ticket, f'Device action #{act.pk}: {act.result_message} ({act.device}).')
    return act


def check(http_request, act, client_factory=None):
    from .access import MANAGE, can_act_on
    if act.status != A.SENT:
        raise DeviceActionError('Only a sent request waiting for confirmation is checked.')
    if not can_act_on(http_request.user, act.organization_id, MANAGE):
        raise DeviceActionError('You may not manage device management at this customer.')
    return _read_back(http_request, act, (client_factory or client_for)(act.connection))


def cancel(http_request, act):
    from rmm_permissions.approvals import reject
    if act.requested_by_id != http_request.user.pk:
        raise DeviceActionError('Only the requester cancels a request.')
    if act.status not in (A.PENDING_APPROVAL, A.APPROVED):
        raise DeviceActionError('Only a request that was not sent can be cancelled.')
    if act.approval_id:
        reject(act.approval, http_request, 'Cancelled by the requester')
    act.status = A.CANCELLED
    act.save(update_fields=['status', 'updated_at'])
    _audit(http_request.user, act, 'Device action cancelled by the requester.', http_request)
    return act
