"""63.23 Policy assignment through the MDM or RMM: request, preview, approve, record.

Clientst0r requests and records; the MDM or RMM authorizes and executes
(CLAUDE.md "Standalone operation"). The flow:

1. preview(): the endpoints that would be affected — only current devices of
   the one customer the request is for, from one connection; each device the
   user may not act on is listed as excluded with the reason (other customer,
   removed, Rem0te contract has no route, RMM permission refused).
2. submit(): re-runs the preview server-side, refuses if anything changed
   from what was shown (digest), stores the request and its targets, and asks
   for the second-person approval the RMM permission rules require
   (`automation.deploy` — "Create or deploy policies and automation to
   devices", high impact, so always at least a peer approval). The approval is
   bound to the digest of the exact operation.
3. send(): the requester sends once approved; rmm_permissions.rmm_action
   consumes the approval (audited). Each target is then handed to the
   provider's assignment adapter only if that provider is verified
   (SUPPORT[...]['verified']). No provider is verified yet — that needs a
   sandbox tenant per provider — so every target is recorded "not sent", the
   request becomes "handed off" and the work is carried out in the provider's
   own console.
4. record_result(): per device, the provider's result (succeeded, failed,
   refused) with a note, recorded by a technician who may act on the
   customer; when every target has a final result the request completes.

Every step is in the audit log (object_type ``mdm.PolicyAssignmentRequest``).
"""
from __future__ import annotations

import hashlib
import json

from django.db import transaction
from django.utils import timezone

from .models import MdmDevice, PolicyAssignmentRequest as PAR, PolicyAssignmentTarget as PAT

ACTION = 'automation.deploy'
MAX_TARGETS = 500

# Assignment support per provider. `offered`: the provider has a documented way
# to assign a policy or profile to a device (or a group holding it).
# `verified`: Clientst0r's call was run against a sandbox tenant. Only a
# verified provider is ever called; none is yet.
SUPPORT = {
    ('mdm', 'intune'): {'offered': True, 'verified': False,
                        'note': 'Intune assigns policies to Entra groups; needs write permissions and a sandbox '
                                'tenant check before Clientst0r calls it.'},
    ('mdm', 'jamf'): {'offered': True, 'verified': False,
                      'note': 'Jamf Pro scopes configuration profiles to computers and groups; not verified '
                              'against a sandbox.'},
    ('mdm', 'kandji'): {'offered': True, 'verified': False,
                        'note': 'Kandji assigns library items through blueprints; not verified against a sandbox.'},
    ('mdm', 'android'): {'offered': True, 'verified': False,
                         'note': 'Android Management API applies a policy per device; not verified against a '
                                 'sandbox enterprise.'},
    ('mdm', 'abm'): {'offered': False, 'verified': False,
                     'note': 'Apple Business Manager assigns devices to an MDM server, not policies.'},
    ('mdm', 'mosyle'): {'offered': False, 'verified': False,
                        'note': 'No official API documentation is available.'},
    ('rmm', 'rem0te'): {'offered': False, 'verified': False,
                        'note': "Rem0te's ticket-rmm-v1 contract has no policy assignment route; assign the policy "
                                'in Rem0te, where its own approvals apply.'},
}
DEFAULT_RMM = {'offered': True, 'verified': False,
               'note': "This RMM's policy assignment call is not implemented or verified in Clientst0r."}


def support_for(source, provider) -> dict:
    s = SUPPORT.get((source, provider))
    if s is None:
        s = DEFAULT_RMM if source == PAR.SOURCE_RMM else {'offered': False, 'verified': False,
                                                         'note': 'Unknown provider.'}
    label = ('Verified' if s['verified'] else 'Not verified') if s['offered'] else 'Not offered'
    return dict(s, label=label)


class PolicyRequestError(Exception):
    pass


# -- connections and devices --------------------------------------------------------

def mdm_connections(user, org):
    from .access import MANAGE, visible
    from .models import MdmConnection
    from django.db.models import Q
    # The customer's own connections and MSP-wide ones holding its devices.
    return (MdmConnection.objects.filter(visible(user, MANAGE)).filter(
        Q(organization=org) | Q(organization__isnull=True, devices__organization=org)).distinct())


def rmm_connections(user, org):
    from integrations.models import RMMConnection
    from django.db.models import Q
    return RMMConnection.objects.filter(Q(organization=org) | Q(devices__organization=org)).distinct()


def candidate_devices(source, connection, org):
    """Current devices of this customer on this connection."""
    if source == PAR.SOURCE_MDM:
        return (MdmDevice.objects.filter(connection=connection, organization=org, removed_at__isnull=True)
                .order_by('name'))
    from integrations.models import RMMDevice
    return (RMMDevice.objects.filter(connection=connection, organization=org,
                                     ownership_status=RMMDevice.OWNERSHIP_RESOLVED).order_by('device_name'))


def _device_label(source, d):
    if source == PAR.SOURCE_MDM:
        return d.name or d.serial_number or d.provider_id, d.provider_id, d.get_platform_display()
    return d.device_name, d.external_id, d.get_os_type_display() if d.os_type else ''


def can_request(user, org):
    """The RMM permission decision for this customer (no device)."""
    from rmm_permissions.decision import can
    return can(user, org, ACTION)


def _mdm_manage(user, org):
    from .access import MANAGE, can_act_on
    return can_act_on(user, org.pk, MANAGE)


# -- preview ----------------------------------------------------------------------------

def digest_for(org, source, connection, operation, policy_ref, device_ids) -> str:
    payload = json.dumps({'org': org.pk, 'source': source, 'connection': connection.pk, 'op': operation,
                          'policy': policy_ref.strip(), 'devices': sorted(int(i) for i in device_ids)},
                         sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def preview(user, org, source, connection, device_ids, operation, policy_ref):
    """What submit() would do. Never writes, never calls a provider."""
    from rmm_permissions.decision import can
    if source not in (PAR.SOURCE_MDM, PAR.SOURCE_RMM):
        raise PolicyRequestError('Unknown source.')
    if operation not in (PAR.OP_ASSIGN, PAR.OP_REMOVE):
        raise PolicyRequestError('Unknown operation.')
    if not (policy_ref or '').strip():
        raise PolicyRequestError("Enter the provider's ID of the policy or profile.")
    ids = []
    for i in device_ids:
        try:
            ids.append(int(i))
        except (TypeError, ValueError):
            continue
    ids = sorted(set(ids))
    if not ids:
        raise PolicyRequestError('Choose at least one device.')
    if len(ids) > MAX_TARGETS:
        raise PolicyRequestError(f'At most {MAX_TARGETS} devices per request.')
    org_decision = can_request(user, org)
    if source == PAR.SOURCE_MDM and not _mdm_manage(user, org):
        raise PolicyRequestError('You may not manage device management at this customer.')
    provider = connection.provider if source == PAR.SOURCE_MDM else connection.provider_type
    support = support_for(source, provider)
    allowed_qs = candidate_devices(source, connection, org)
    allowed = {d.pk: d for d in allowed_qs.filter(pk__in=ids)}
    Model = allowed_qs.model
    others = {d.pk: d for d in Model.objects.filter(pk__in=[i for i in ids if i not in allowed])}
    included, excluded = [], []
    for pk in ids:
        d = allowed.get(pk)
        if d is None:
            o = others.get(pk)
            if o is None:
                reason = 'No such device.'
            elif getattr(o, 'organization_id', None) != org.pk:
                reason = 'Belongs to a different customer (or is not mapped to one).'
            elif getattr(o, 'connection_id', None) != connection.pk:
                reason = 'Reported by a different connection.'
            else:
                reason = 'No longer reported by the provider, or its customer is unresolved.'
            excluded.append({'pk': pk, 'name': str(o) if o is not None else f'#{pk}', 'reason': reason})
            continue
        name, ref, platform = _device_label(source, d)
        if source == PAR.SOURCE_RMM:
            dd = can(user, org, ACTION, device=d)
            if not dd.allowed:
                excluded.append({'pk': pk, 'name': name, 'reason': dd.reason})
                continue
        included.append({'pk': pk, 'device': d, 'name': name, 'ref': ref, 'platform': platform})
    digest = digest_for(org, source, connection, operation, policy_ref, [t['pk'] for t in included])
    return {'included': included, 'excluded': excluded, 'support': support, 'provider': provider,
            'decision': org_decision, 'digest': digest, 'ok': bool(included) and org_decision.allowed}


# -- submit / send / record -------------------------------------------------------------

def _audit(user, par, description, request=None, success=True, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='update' if par.pk else 'create', organization=par.organization,
                 object_type='mdm.PolicyAssignmentRequest', object_id=par.pk, object_repr=str(par)[:200],
                 description=description[:1000], path=getattr(request, 'path', '') or '', success=success,
                 extra_data={'event': 'mdm_policy_assignment', 'status': par.status, 'digest': par.digest,
                             'provider': par.provider, **extra})


def submit(request, org, source, connection, device_ids, operation, policy_ref, policy_name, reason,
           shown_digest):
    """Store the request (after re-running the preview) and ask for approval."""
    from rmm_permissions.approvals import request_approval
    user = request.user
    reason = (reason or '').strip()
    policy_name = (policy_name or '').strip() or policy_ref.strip()
    if not reason:
        raise PolicyRequestError('Give a reason; approvers see it.')
    p = preview(user, org, source, connection, device_ids, operation, policy_ref)
    if p['digest'] != shown_digest:
        raise PolicyRequestError('The affected devices changed since the preview. Review the preview again.')
    if not p['decision'].allowed:
        raise PolicyRequestError(p['decision'].reason)
    if not p['included']:
        raise PolicyRequestError('None of the chosen devices can be included.')
    with transaction.atomic():
        par = PAR.objects.create(
            organization=org, source=source, provider=p['provider'], operation=operation,
            mdm_connection=connection if source == PAR.SOURCE_MDM else None,
            rmm_connection=connection if source == PAR.SOURCE_RMM else None,
            policy_ref=policy_ref.strip()[:200], policy_name=policy_name[:200], reason=reason[:500],
            digest=p['digest'], requested_by=user,
            delivery='provider' if p['support']['verified'] else 'manual')
        for t in p['included']:
            PAT.objects.create(request=par, device_name=t['name'][:255], device_ref=(t['ref'] or '')[:255],
                               platform=(t['platform'] or '')[:20],
                               mdm_device=t['device'] if source == PAR.SOURCE_MDM else None,
                               rmm_device=t['device'] if source == PAR.SOURCE_RMM else None)
        _audit(user, par, f'Policy assignment requested: {par.get_operation_display().lower()} "{par.policy_name}" '
                          f'({par.policy_ref}) on {len(p["included"])} device(s) via {connection}; '
                          f'{len(p["excluded"])} excluded. Reason: {reason}', request,
               devices=[t['pk'] for t in p['included']])
        summary = (f'{par.get_operation_display()} policy "{par.policy_name}" on {len(p["included"])} device(s) '
                   f'of {org.name} via {connection}. Reason: {reason}')
        if p['decision'].needs_approval:
            par.approval = request_approval(user, org, ACTION, digest=par.digest, summary=summary, request=request)
            par.status = PAR.PENDING_APPROVAL
        else:
            par.status = PAR.APPROVED
        par.save(update_fields=['approval', 'status'])
    return par


def refresh_status(par):
    """Follow the approval's outcome (rejected, expired, cancelled)."""
    from rmm_permissions.models import RMMApproval
    if par.status != PAR.PENDING_APPROVAL or par.approval_id is None:
        return par
    a = par.approval
    if a.status == RMMApproval.APPROVED and a.expires_at > timezone.now():
        par.status = PAR.APPROVED
    elif a.status in (RMMApproval.REJECTED, RMMApproval.CANCELLED) or (
            a.status in (RMMApproval.PENDING, RMMApproval.APPROVED) and a.expires_at <= timezone.now()):
        par.status = PAR.REJECTED if a.status == RMMApproval.REJECTED else PAR.CANCELLED
    else:
        return par
    par.save(update_fields=['status', 'updated_at'])
    return par


def send(request, par):
    """Requester only, once approved: consume the approval and hand each target
    to a verified provider adapter, or record it "not sent" for the hand-off."""
    from rmm_permissions.decision import rmm_action
    user = request.user
    refresh_status(par)
    if par.requested_by_id != user.pk:
        raise PolicyRequestError('Only the person who requested it sends it.')
    if par.status != PAR.APPROVED:
        raise PolicyRequestError('This request is not approved and ready to send.')
    d = rmm_action(user, par.organization, ACTION, digest=par.digest, request=request,
                   consume_approval=par.approval_id is not None)
    if not d.permitted_now:
        raise PolicyRequestError(d.reason or 'Not permitted now.')
    support = support_for(par.source, par.provider)
    now = timezone.now()
    with transaction.atomic():
        targets = list(par.targets.select_for_update())
        if support['verified']:  # pragma: no cover — no provider adapter is verified yet
            raise PolicyRequestError('Provider adapters are not available.')
        note = (f"Not sent: policy assignment through this provider is not verified ({support['note']}) "
                'Carry it out in the provider console, then record the result here.')[:500]
        for t in targets:
            t.result, t.result_message, t.result_source, t.result_at = PAT.NOT_SENT, note, 'clientst0r', now
            t.save(update_fields=['result', 'result_message', 'result_source', 'result_at'])
        par.status, par.sent_by, par.sent_at = PAR.HANDED_OFF, user, now
        par.save(update_fields=['status', 'sent_by', 'sent_at', 'updated_at'])
        _audit(user, par, f'Policy assignment handed off for {len(targets)} device(s): the provider integration is '
                          f'not verified, so nothing was sent to {par.provider}.', request)
    return par


def can_record(user, par):
    if par.source == PAR.SOURCE_MDM:
        return _mdm_manage(user, par.organization) and can_request(user, par.organization).allowed
    return can_request(user, par.organization).allowed


def record_result(request, par, target, result, message):
    if target.request_id != par.pk:
        raise PolicyRequestError('That device is not part of this request.')
    if par.status not in (PAR.HANDED_OFF, PAR.SENT, PAR.PARTIAL, PAR.FAILED, PAR.COMPLETED):
        raise PolicyRequestError('Results are recorded after the request was sent or handed off.')
    if result not in PAT.FINAL:
        raise PolicyRequestError('Choose succeeded, failed or refused.')
    if not can_record(request.user, par):
        raise PolicyRequestError('You may not record results for this customer.')
    message = (message or '').strip()
    if result != PAT.SUCCEEDED and not message:
        raise PolicyRequestError("Copy the provider's message for a failure or refusal.")
    before = target.get_result_display()
    target.result, target.result_message = result, message[:500]
    target.result_source, target.result_by, target.result_at = 'technician', request.user, timezone.now()
    target.save(update_fields=['result', 'result_message', 'result_source', 'result_by', 'result_at'])
    results = list(par.targets.values_list('result', flat=True))
    if all(r in PAT.FINAL for r in results):
        ok = sum(1 for r in results if r == PAT.SUCCEEDED)
        par.status = PAR.COMPLETED if ok == len(results) else (PAR.FAILED if ok == 0 else PAR.PARTIAL)
        par.save(update_fields=['status', 'updated_at'])
    _audit(request.user, par, f'Result for {target.device_name}: {before} → {target.get_result_display()} '
                              f'(recorded from the provider console){": " + message if message else ""}', request,
           target=target.pk)
    return target


def cancel_by_requester(request, obj, error, audit):
    """Cancel an MDM request (policy assignment or device action) that has not been sent: requester only;
    its pending approval is rejected; `audit(obj)` records it. The model has PENDING_APPROVAL, APPROVED and
    CANCELLED statuses."""
    from rmm_permissions.approvals import reject
    model = type(obj)
    if obj.requested_by_id != request.user.pk:
        raise error('Only the requester cancels a request.')
    if obj.status not in (model.PENDING_APPROVAL, model.APPROVED):
        raise error('Only a request that was not sent yet can be cancelled.')
    if obj.approval_id:
        reject(obj.approval, request, 'Cancelled by the requester')
    obj.status = model.CANCELLED
    obj.save(update_fields=['status', 'updated_at'])
    audit(obj)
    return obj


def cancel(request, par):
    return cancel_by_requester(request, par, PolicyRequestError, lambda p: _audit(
        request.user, p, 'Policy assignment request cancelled by the requester.', request))


def history(par):
    from audit.models import AuditLog
    return AuditLog.objects.filter(object_type='mdm.PolicyAssignmentRequest', object_id=par.pk).order_by('timestamp')
