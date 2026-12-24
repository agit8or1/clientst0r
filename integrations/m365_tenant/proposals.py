"""109.3 Ticket-driven onboarding and offboarding proposals.

Flow (nothing is written to a tenant before step 4):

1. preview(): the plan built from the ticket's new_employee / offboard request
   form and the technician's choices, validated against this customer's own
   tenant inventory (licence SKUs from licensing, groups from the inventory,
   the leaver from the inventory, Intune devices of the person). Never writes,
   never calls Microsoft.
2. submit(): re-runs the preview, refuses a plan that changed since it was
   shown (digest), records the proposal and its steps and asks for a
   second-person approval bound to the digest (rmm_permissions approvals,
   action ``identity.administer``, peer approval at least).
3. Approval on the RMM Approvals page by someone else who may do this here,
   with their own step-up.
4. execute(): the requester only, with a fresh step-up, consumes the approval
   and runs each step through the ADMINISTRATIVE client
   (integrations.providers.m365_admin, a separate app registration). Each step
   looks the tenant state up first (idempotent: no duplicate user, licence or
   membership) and is DONE only when the provider's read-back confirms it.
   A failure stops the run and leaves the proposal PARTIAL: execute() again
   (same requester, fresh step-up, within RESUME_HOURS of the approval's use)
   resumes from the first unfinished step.

Every permission and approval check runs before any client is built, so an
unauthorized request never reaches Microsoft. Each run adds an internal note
to the ticket and an audit entry (object_type integrations.M365AdminProposal).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

ACTION = 'identity.administer'
RESUME_HOURS = 24
MAX_SKUS = 20
MAX_GROUPS = 50
UPN_RE = re.compile(r'^[A-Za-z0-9._%+\-\']{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,}$')
MAILBOX_OPTIONS = ('Convert to shared mailbox', 'Delegate to someone', 'Forward email', 'Archive and remove',
                   'Not sure — please advise')
DEVICE_ACTIONS = ('none', 'lock', 'retire')


class ProposalError(Exception):
    pass


# -- what the ticket suggests -----------------------------------------------------

def _answers(ticket):
    try:
        sub = ticket.service_request_submission
    except Exception:   # noqa: BLE001 - no request form on this ticket
        return '', {}
    starter = getattr(sub.catalog_item, 'starter_key', '') if sub.catalog_item_id else ''
    rows = {r.get('key'): r.get('value') for r in (sub.answers or []) if isinstance(r, dict)}
    return starter, rows


def _contact_email(ticket, value):
    from assets.models import Contact
    if str(value or '').isdigit():
        c = Contact.objects.filter(pk=int(value), organization_id=ticket.organization_id).first()
        if c is not None:
            return (c.email or '').strip().lower(), str(c)
    return '', ''


def _text(data, key, limit=255):
    return str(data.get(key) or '').strip()[:limit]


def _suggest_offboard(ticket, rows):
    email, name = _contact_email(ticket, rows.get('employee'))
    mailbox = rows.get('mailbox') if rows.get('mailbox') in MAILBOX_OPTIONS else MAILBOX_OPTIONS[-1]
    return {'upn': email, 'display_name': name, 'mailbox': mailbox, 'device_action': 'retire'}


def _suggest_onboard(conn, rows):
    first, last = _text(rows, 'first_name', 64), _text(rows, 'last_name', 64)
    return {'upn': _text(rows, 'requested_email', 320).lower(),
            'display_name': _text(rows, 'display_name') or f'{first} {last}'.strip(),
            'given_name': first, 'surname': last, 'job_title': _text(rows, 'job_title', 128),
            'department': _text(rows, 'department', 64), 'usage_location': conn.default_usage_location}


def suggest(ticket, conn):
    """(kind, initial form values) from the ticket's request form."""
    starter, rows = _answers(ticket)
    if starter == 'offboard':
        return 'offboard', _suggest_offboard(ticket, rows)
    if starter == 'new_employee':
        return 'onboard', _suggest_onboard(conn, rows)
    return '', {}


# -- plan ---------------------------------------------------------------------------

def _clean_list(values, limit):
    out = []
    for v in values or []:
        v = str(v).strip().lower()
        if v and v not in out:
            out.append(v)
    return out[:limit]


def _org_skus(org):
    from licensing.models import LicenseSubscription
    return {s.vendor_subscription_id.lower(): s.product.name for s in
            LicenseSubscription.objects.filter(organization=org, source='m365').exclude(status='expired')
            .select_related('product')}


def _org_groups(conn):
    from integrations.models import M365TenantGroup
    return {g.object_id.lower(): g for g in M365TenantGroup.objects.filter(
        connection=conn, organization_id=conn.organization_id, removed_at__isnull=True)}


def _tenant_user(conn, upn):
    from integrations.models import M365TenantUser
    return (M365TenantUser.objects.filter(connection=conn, organization_id=conn.organization_id,
                                          removed_at__isnull=True, user_principal_name__iexact=upn).first()
            if upn else None)


def _known_domains(conn):
    from integrations.models import M365TenantUser
    upns = M365TenantUser.objects.filter(connection=conn, removed_at__isnull=True).exclude(
        user_type__iexact='guest').values_list('user_principal_name', flat=True)[:5000]
    return {u.rsplit('@', 1)[-1].lower() for u in upns if '@' in u}


def _check_upn(conn, upn, errors, warnings):
    if not UPN_RE.match(upn):
        errors.append('Enter the new sign-in name (user principal name), e.g. jane.doe@contoso.com.')
    elif upn.rsplit('@', 1)[-1] not in _known_domains(conn):
        warnings.append('No current member of this tenant uses that domain; check that it is a verified domain.')
    elif _tenant_user(conn, upn) is not None:
        warnings.append('The inventory already has a user with this sign-in name: execution will not create a '
                        'second one and stops unless an earlier proposal created it.')


def _check_skus(conn, skus, usage, errors):
    if skus and not re.match(r'^[A-Z]{2}$', usage):
        errors.append('Licences need a usage location (two-letter country code).')
    owned = _org_skus(conn.organization)
    errors.extend(f'Licence {s} is not one of this customer\'s Microsoft 365 subscriptions.' for s in skus
                  if s not in owned)


def _onboard_spec(conn, data, errors, warnings):
    spec = {'upn': _text(data, 'upn', 320).lower(), 'display_name': _text(data, 'display_name'),
            'given_name': _text(data, 'given_name', 64), 'surname': _text(data, 'surname', 64),
            'job_title': _text(data, 'job_title', 128), 'department': _text(data, 'department', 64),
            'usage_location': _text(data, 'usage_location', 2).upper(),
            'sku_ids': _clean_list(data.get('sku_ids'), MAX_SKUS),
            'group_ids': _clean_list(data.get('group_ids'), MAX_GROUPS)}
    _check_upn(conn, spec['upn'], errors, warnings)
    if not spec['display_name']:
        errors.append('Enter the display name.')
    _check_skus(conn, spec['sku_ids'], spec['usage_location'], errors)
    _check_groups(conn, spec['group_ids'], errors)
    return spec


def _check_groups(conn, groups, errors):
    known = _org_groups(conn)
    for g in groups:
        grp = known.get(g)
        if grp is None:
            errors.append(f'Group {g} is not in this customer\'s tenant inventory.')
        elif grp.dynamic:
            errors.append(f'Group {grp.display_name} has dynamic membership; members cannot be added or removed.')


def _intune_devices(conn, upn):
    from mdm.models import MdmDevice
    if not upn:
        return []
    return list(MdmDevice.objects.filter(organization_id=conn.organization_id, removed_at__isnull=True,
                                         connection__provider='intune', assigned_user_email__iexact=upn)
                .select_related('connection').order_by('name'))


def _removable_groups(user):
    return sorted(m.group.object_id.lower() for m in user.memberships.select_related('group')
                  if not m.group.dynamic and m.group.removed_at is None)


def _offboard_spec(conn, data, errors, warnings):
    upn = _text(data, 'upn', 320).lower()
    user = _tenant_user(conn, upn)
    mailbox = data.get('mailbox') if data.get('mailbox') in MAILBOX_OPTIONS else MAILBOX_OPTIONS[-1]
    action = data.get('device_action') if data.get('device_action') in DEVICE_ACTIONS else 'none'
    devices = _intune_devices(conn, upn) if action != 'none' else []
    if action != 'none' and not devices:
        warnings.append('No current Intune device in the inventory is assigned to this person.')
    spec = {'upn': upn, 'user_object_id': '', 'display_name': _text(data, 'display_name'), 'remove_sku_ids': [],
            'remove_group_ids': [], 'mailbox': mailbox, 'device_action': action,
            'device_ids': [d.pk for d in devices]}
    if user is None:
        errors.append('That sign-in name is not a current user in this customer\'s tenant inventory; refresh the '
                      'inventory or correct the name.')
        return spec
    spec.update(user_object_id=user.object_id, display_name=user.display_name,
                remove_sku_ids=sorted(user.assigned_sku_ids), remove_group_ids=_removable_groups(user))
    return spec


def steps_for(kind, spec):
    """[(key, label, params)] in execution order."""
    upn = spec['upn']
    if kind == 'onboard':
        out = [('create_user', f'Create user {upn}', {})]
        if spec['sku_ids']:
            out.append(('assign_licences', f'Assign {len(spec["sku_ids"])} licence(s)', {}))
        if spec['group_ids']:
            out.append(('add_groups', f'Add to {len(spec["group_ids"])} group(s)', {}))
        out.append(('mailbox_status', 'Mailbox provisioning (read back from Exchange Online)', {}))
        out.append(('device_note', 'Intune device assignment and enrollment', {}))
        return out
    out = [('block_sign_in', f'Block sign-in for {upn}', {}), ('revoke_sessions', 'Revoke sign-in sessions', {})]
    if spec['remove_sku_ids']:
        out.append(('remove_licences', f'Remove {len(spec["remove_sku_ids"])} licence(s)', {}))
    if spec['remove_group_ids']:
        out.append(('remove_groups', f'Remove from {len(spec["remove_group_ids"])} group(s)', {}))
    out.append(('mailbox_note', f'Mailbox: {spec["mailbox"]}', {}))
    if spec['device_action'] != 'none' and spec['device_ids']:
        label = f'Request device {spec["device_action"]} for {len(spec["device_ids"])} Intune device(s)'
        out.append(('device_requests', label, {}))
    return out


def digest_for(conn, ticket, kind, spec):
    payload = json.dumps({'org': conn.organization_id, 'connection': conn.pk, 'ticket': ticket.pk, 'kind': kind,
                          'spec': spec}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def preview(user, ticket, conn, kind, data):
    """The plan. Never writes, never calls Microsoft."""
    from rmm_permissions.decision import can
    from service_intelligence.workflows import can_work_ticket
    errors, warnings = [], []
    if conn.organization_id is None or conn.organization_id != ticket.organization_id:
        raise ProposalError('That Microsoft 365 connection does not belong to this ticket\'s customer.')
    if kind not in ('onboard', 'offboard'):
        raise ProposalError('Choose onboarding or offboarding.')
    decision = can(user, ticket.organization, ACTION)
    if not can_work_ticket(user, ticket):
        errors.append('You may not work this ticket.')
    builder = _onboard_spec if kind == 'onboard' else _offboard_spec
    spec = builder(conn, data, errors, warnings)
    if not conn.admin_enabled:
        warnings.append('Administrative access is off for this connection: the proposal can be approved, but '
                        'it cannot be executed until an administrator configures it.')
    return {'kind': kind, 'spec': spec, 'steps': steps_for(kind, spec), 'errors': errors, 'warnings': warnings,
            'decision': decision, 'digest': digest_for(conn, ticket, kind, spec),
            'ok': not errors and decision.allowed}


# -- submit / status ------------------------------------------------------------------

def _audit(user, p, description, request=None, success=True, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='update' if p.pk else 'create', organization=p.organization,
                 object_type='integrations.M365AdminProposal', object_id=p.pk, object_repr=str(p)[:200],
                 description=description[:1000], path=getattr(request, 'path', '') or '', success=success,
                 extra_data={'event': 'm365_admin_proposal', 'status': p.status, 'digest': p.digest,
                             'kind': p.kind, **extra})


def ticket_note(ticket, body):
    from psa.models import TicketComment
    TicketComment.objects.create(ticket=ticket, is_internal=True, is_system=True, source='workflow',
                                 body=body[:4000])


def submit(request, ticket, conn, kind, data, reason, shown_digest):
    from integrations.models import M365AdminProposal as P
    from integrations.models import M365AdminStep
    from rmm_permissions.approvals import request_approval
    user = request.user
    reason = (reason or '').strip()
    if not reason:
        raise ProposalError('Give a reason; approvers see it.')
    p = preview(user, ticket, conn, kind, data)
    if p['digest'] != shown_digest:
        raise ProposalError('The plan changed since the preview. Review the preview again.')
    if not p['decision'].allowed:
        raise ProposalError(p['decision'].reason)
    if p['errors']:
        raise ProposalError(' '.join(p['errors']))
    with transaction.atomic():
        prop = P.objects.create(organization=ticket.organization, connection=conn, ticket=ticket, kind=kind,
                                spec=p['spec'], digest=p['digest'], reason=reason[:500], requested_by=user,
                                target_object_id=p['spec'].get('user_object_id', ''))
        for i, (key, label, params) in enumerate(p['steps']):
            M365AdminStep.objects.create(proposal=prop, order=i, key=key, label=label[:300], params=params)
        summary = (f'{prop.get_kind_display()} of {p["spec"]["upn"]} in {conn.name} ({len(p["steps"])} step(s)) for '
                   f'ticket {ticket.ticket_number}. Reason: {reason}')
        prop.approval = request_approval(user, ticket.organization, ACTION, digest=prop.digest, summary=summary,
                                         request=request)
        prop.save(update_fields=['approval'])
        _audit(user, prop, f'Provisioning proposal recorded: {summary}', request)
        ticket_note(ticket, f'Microsoft 365 {prop.get_kind_display().lower()} proposal #{prop.pk} for '
                            f'{p["spec"]["upn"]} recorded by {user.get_username()}; waiting for a second '
                            'person\'s approval. Nothing has been changed in the tenant.')
    return prop


def refresh_status(prop):
    from integrations.models import M365AdminProposal as P
    from rmm_permissions.models import RMMApproval
    if prop.status != P.PENDING_APPROVAL or prop.approval_id is None:
        return prop
    a = prop.approval
    now = timezone.now()
    if a.status == RMMApproval.APPROVED and a.expires_at > now:
        prop.status = P.APPROVED
    elif a.status == RMMApproval.REJECTED:
        prop.status = P.REJECTED
    elif a.status == RMMApproval.CANCELLED or a.expires_at <= now:
        prop.status = P.CANCELLED
    else:
        return prop
    prop.save(update_fields=['status', 'updated_at'])
    return prop


def cancel(request, prop):
    from integrations.models import M365AdminProposal as P
    from rmm_permissions.approvals import reject
    if prop.requested_by_id != request.user.pk:
        raise ProposalError('Only the requester cancels a proposal.')
    if prop.status not in (P.PENDING_APPROVAL, P.APPROVED):
        raise ProposalError('Only a proposal that was not executed can be cancelled.')
    if prop.approval_id:
        reject(prop.approval, request, 'Cancelled by the requester')
    prop.status = P.CANCELLED
    prop.save(update_fields=['status', 'updated_at'])
    _audit(request.user, prop, 'Provisioning proposal cancelled by the requester.', request)


# -- execute ---------------------------------------------------------------------------

def _check_integrity(prop):
    if digest_for(prop.connection, prop.ticket, prop.kind, prop.spec) != prop.digest:
        raise ProposalError('The stored plan does not match what was approved.')
    if prop.connection.organization_id != prop.organization_id or prop.ticket.organization_id != prop.organization_id:
        raise ProposalError('The connection or ticket no longer belongs to this customer.')


def _authorize(request, prop):
    """Every check before any client exists. Returns 'start' or 'resume'."""
    from integrations.models import M365AdminProposal as P
    from rmm_permissions.decision import can
    from tech_access.protected import has_fresh_auth
    refresh_status(prop)
    _recover_stuck(prop)
    if prop.requested_by_id != request.user.pk:
        raise ProposalError('Only the person who requested it executes it.')
    if prop.status not in (P.APPROVED, P.PARTIAL):
        raise ProposalError('This proposal is not approved and ready to execute.')
    if not has_fresh_auth(request):
        raise ProposalError('Confirm your password (step-up) first.')
    _check_integrity(prop)
    d = can(request.user, prop.organization, ACTION)
    if not d.allowed:
        raise ProposalError(d.reason)
    if prop.status == P.PARTIAL:
        if prop.approved_until is None or prop.approved_until <= timezone.now():
            raise ProposalError('The approval window for resuming has passed; propose it again.')
        return 'resume'
    return 'start'


STUCK_MINUTES = 15


def _recover_stuck(prop):
    """A run that stopped mid-way (process ended) becomes resumable."""
    from integrations.models import M365AdminProposal as P
    if prop.status == P.EXECUTING and prop.updated_at < timezone.now() - timedelta(minutes=STUCK_MINUTES):
        P.objects.filter(pk=prop.pk, status=P.EXECUTING).update(status=P.PARTIAL)
        prop.status = P.PARTIAL


def _consume(request, prop):
    from rmm_permissions.decision import rmm_action
    d = rmm_action(request.user, prop.organization, ACTION, digest=prop.digest, request=request,
                   consume_approval=True)
    if not d.permitted_now:
        raise ProposalError(d.reason or 'Not permitted now.')
    prop.approved_until = timezone.now() + timedelta(hours=RESUME_HOURS)


def execute(request, prop, client_factory=None):
    """Run (or resume) an approved proposal. Returns the proposal."""
    from integrations.models import M365AdminProposal as P
    from integrations.providers.m365_admin import AdminGraphError, M365AdminClient

    from . import steps as step_runner
    mode = _authorize(request, prop)
    try:
        client = (client_factory or M365AdminClient.for_connection)(prop.connection)
    except AdminGraphError as exc:
        raise ProposalError(str(exc)) from exc
    with transaction.atomic():
        prop = P.objects.select_for_update().get(pk=prop.pk)
        if prop.status == P.EXECUTING:
            raise ProposalError('This proposal is already executing.')
        if mode == 'start':
            _consume(request, prop)
        prop.status, prop.executed_by, prop.executed_at = P.EXECUTING, request.user, timezone.now()
        prop.save(update_fields=['status', 'executed_by', 'executed_at', 'approved_until', 'updated_at'])
    _audit(request.user, prop, f'Provisioning proposal {"resumed" if mode == "resume" else "executing"}.', request)
    results = step_runner.run(prop, client, request.user)
    return _finish(request, prop, results)


def _finish(request, prop, results):
    from integrations.models import M365AdminProposal as P
    from integrations.models import M365AdminStep as S
    statuses = list(prop.steps.values_list('status', flat=True))
    prop.status = P.COMPLETED if all(s in S.FINAL for s in statuses) else P.PARTIAL
    prop.save(update_fields=['status', 'target_object_id', 'updated_at'])
    lines = '\n'.join(f'- {r}' for r in results) or '- nothing to run'
    tail = ('All steps are done and confirmed by Microsoft.' if prop.status == P.COMPLETED else
            f'Not finished: execute again to resume (until {prop.approved_until:%Y-%m-%d %H:%M} UTC).')
    ticket_note(prop.ticket, f'Microsoft 365 {prop.get_kind_display().lower()} proposal #{prop.pk} executed by '
                             f'{request.user.get_username()}:\n{lines}\n{tail}')
    _audit(request.user, prop, f'Provisioning proposal run finished: {prop.get_status_display()}. ' + '; '.join(
        results), request, success=prop.status == P.COMPLETED)
    return prop


def history(prop):
    from audit.models import AuditLog
    return AuditLog.objects.filter(object_type='integrations.M365AdminProposal',
                                   object_id=prop.pk).order_by('timestamp')
