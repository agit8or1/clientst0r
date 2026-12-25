"""
RMM handoffs, read-only diagnostics, remote launch and fix referrals from a
ticket (docs/contracts/ticket-rmm-v1, Phase 56.5 / 56.6).

These are not AI features. They work with AI switched off; they need PSA,
technician access (Phase 57 — the RMM, Remote access and Fixes groups) and
a paired RMM that advertises the matching capability.

Targets. A ticket can reach a device only through a verified, same-business
association: the ticket's own asset, linked to an RMMDevice whose customer
is settled and is the ticket's customer, on a connection that is a live
ticket-rmm-v1 pairing of that same customer with a pinned tenant
(`targets()`). The browser names a target by its position in that list's
device IDs; an ID outside it is refused. The RMM's device ID is never taken
from the browser, a hostname or model output.

What Clientst0r does and doesn't do:

  * Handoff — sends the ticket's redacted context (the same evidence and
    redaction rules as "Analyze ticket", previewed first). Shown as Sent only
    when the RMM confirms receipt with a signed `handoff.received` event.
  * Diagnostic — asks for one named read-only diagnostic from the RMM's own
    advertised list. The result arrives by signed event, is sanitised,
    size-limited and kept as staff-only evidence on the request (never a
    ticket comment, never customer-visible), and counts toward theft
    detection's diagnostic bytes.
  * Remote launch — asks the RMM for a short-lived launch URL, checks it
    against the connection's console hosts, redirects the technician and
    forgets it. The launch is audited; the URL is never stored or logged.
  * Fix referral — records a referral; the RMM's signed status updates move
    it (received / approved / rejected / running / succeeded / failed).
    Clientst0r never executes anything, never marks a fix approved itself,
    and no status can close the ticket or send a customer reply: events only
    ever update the RMMRequest row.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import evidence as ev, processor

MAX_RESULT_BYTES = 32 * 1024
MAX_NOTE_CHARS = 1000
MAX_FIX_CHARS = 2000
LAUNCH_MAX_LIFETIME = timedelta(minutes=10)
EXPIRE_AFTER = {'handoff': timedelta(hours=1), 'diagnostic': timedelta(hours=1),
                'fix_referral': timedelta(days=14)}

# Technician-access capability for each action.
ACTION_CAPABILITY = {
    'handoff': 'rmm_handoff',
    'diagnostic': 'diagnostics_readonly',
    'remote_view': 'remote_view',
    'remote_control': 'remote_control',
    'fix_low': 'fix_request_low',
    'fix_high': 'fix_request_high',
}
# What the target's pairing must advertise for each action.
ACTION_ADVERTISED = {
    'handoff': 'rmm_handoff',
    'diagnostic': 'diagnostics_readonly',
    'remote_view': 'remote_view',
    'remote_control': 'remote_control',
    'fix_low': 'signed_actions',
    'fix_high': 'signed_actions',
}
# RMM permission action (rmm_permissions.catalog) for each action. The
# decision includes the technician-access capability above, plus role tiers,
# overrides and second-person approval.
RMM_ACTION = {
    'handoff': 'rmm.handoff',
    'diagnostic': 'diagnostics.run',
    'remote_view': 'remote.request_support',
    'remote_control': 'remote.request_control',
    'fix_low': 'remediation.request_low',
    'fix_high': 'remediation.request_high',
}
ACTION_LABEL = {
    'handoff': 'Send to RMM', 'diagnostic': 'Run diagnostic', 'remote_view': 'View session',
    'remote_control': 'Control session', 'fix_low': 'Refer a fix', 'fix_high': 'Refer higher-risk work',
}

# (kind, event type) → (new status, statuses it may move from).
TRANSITIONS: dict[tuple[str, str], tuple[str, set]] = {
    ('handoff', 'handoff.received'): ('sent', {'pending'}),
    ('handoff', 'handoff.rejected'): ('rejected', {'pending'}),
    ('diagnostic', 'diagnostic.accepted'): ('received', {'pending'}),
    ('diagnostic', 'diagnostic.running'): ('running', {'pending', 'received'}),
    ('diagnostic', 'diagnostic.completed'): ('completed', {'pending', 'received', 'running'}),
    ('diagnostic', 'diagnostic.failed'): ('failed', {'pending', 'received', 'running'}),
    ('diagnostic', 'diagnostic.rejected'): ('rejected', {'pending', 'received'}),
    ('fix_referral', 'fix.received'): ('received', {'pending'}),
    ('fix_referral', 'fix.approved'): ('approved', {'pending', 'received'}),
    ('fix_referral', 'fix.rejected'): ('rejected', {'pending', 'received'}),
    ('fix_referral', 'fix.running'): ('running', {'approved'}),
    ('fix_referral', 'fix.succeeded'): ('succeeded', {'approved', 'running'}),
    ('fix_referral', 'fix.failed'): ('failed', {'approved', 'running'}),
}
REQUEST_EVENT_TYPES = {t for (_k, t) in TRANSITIONS}

_ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')


class ActionRefused(Exception):
    def __init__(self, message, status=403):
        super().__init__(message)
        self.message, self.status = message, status


@dataclass
class Target:
    device: object
    connection: object

    @property
    def tenant_id(self):
        from integrations.ticket_rmm import tenant_for
        return tenant_for(self.connection, self.device.organization_id)


# --- targets -----------------------------------------------------------------

def targets(ticket) -> list[Target]:
    """Devices this ticket may reach: verified, same-customer, same-tenant.

    Every device of every asset the ticket is about (psa.affected
    .ticket_assets: the primary asset, then the affected devices a
    technician added), each through its own verified RMM link."""
    from integrations.models import RMMDevice
    from integrations.rmm_association import exposed_device_list
    from integrations.ticket_rmm import is_processor, multi_customer, settings, tenant_for
    from psa.affected import ticket_assets
    out = []
    for asset in ticket_assets(ticket):
        if asset.organization_id != ticket.organization_id:
            continue
        for d in sorted(exposed_device_list(asset), key=lambda d: d.pk):
            conn = d.connection
            if (d.organization_id != ticket.organization_id
                    or d.linked_asset_id != asset.pk or not conn.is_active or not is_processor(conn)):
                continue
            if multi_customer(conn):
                # A platform multi-customer pairing serves this customer only
                # through its mapped, RMM-confirmed tenant, and the device must
                # be reported under that tenant, never another customer's.
                tenant = tenant_for(conn, ticket.organization_id)
                if not tenant or d.client_id != tenant:
                    continue
            elif conn.organization_id != ticket.organization_id:
                continue
            if d.link_status in (RMMDevice.LINK_REVIEW, RMMDevice.LINK_UNLINKED) or not d.external_id:
                continue
            # rem0te reports each computer's business; it must be the pinned tenant.
            if conn.provider_type == 'rem0te' and d.client_id and d.client_id != settings(conn)['tenant_id']:
                continue
            out.append(Target(d, conn))
    return out


def find_target(ticket, device_pk) -> Target:
    try:
        pk = int(device_pk)
    except (TypeError, ValueError):
        raise ActionRefused('Choose one of the devices linked to this ticket.', 400)
    for t in targets(ticket):
        if t.device.pk == pk:
            return t
    raise ActionRefused('That device is not linked to this ticket through a paired RMM of this customer.', 404)


# --- availability ------------------------------------------------------------

def _decision(user, ticket, action, target=None):
    from rmm_permissions import can
    return can(user, ticket.organization, RMM_ACTION[action], device=target.device if target else None,
               ticket=ticket)


def authorize(user, ticket, target: Target, action, request=None, digest=''):
    """The audited permission check right before an RMM operation runs.
    Needs approval → an approval request is filed and the operation is
    refused until a second person approves it."""
    from rmm_permissions import rmm_action
    d = rmm_action(user, ticket.organization, RMM_ACTION[action], device=target.device, ticket=ticket,
                   digest=digest, request=request)
    if d.permitted_now:
        return d
    if not d.allowed:
        raise ActionRefused(d.reason)
    from rmm_permissions.approvals import request_approval
    a = request_approval(user, ticket.organization, RMM_ACTION[action], device=target.device, ticket=ticket,
                         digest=digest, summary=f'{ACTION_LABEL[action]} on {ticket.ticket_number}',
                         request=request)
    raise ActionRefused(f'{d.reason} Approval #{a.pk} has been requested; try again once it is approved.', 409)


def action_state(user, ticket, target: Target, action) -> tuple[bool, str, str]:
    """(usable, reason when not, grant 'allowed'|'request'). The access
    decision is about the target's own asset (its device class decides
    whether read-only diagnostics cover it), not the ticket's primary one."""
    from integrations.ticket_rmm import advertised
    d = _decision(user, ticket, action, target)
    remote = action in ('remote_view', 'remote_control')
    if not d.allowed or (d.grant == 'request' and not remote):
        return False, d.reason, ''
    if ACTION_ADVERTISED[action] not in advertised(target.connection):
        return False, f"{target.connection.name} doesn't offer this.", ''
    if action == 'diagnostic' and not diagnostics_for(target):
        return False, f'{target.connection.name} lists no read-only diagnostics for this device.', ''
    if action in NEEDS_AGENT:
        offline = agent_offline_reason(target.device)
        if offline:
            return False, offline, ''
    return True, '', ('request' if d.grant == 'request' else 'allowed')


def _usable_or_refuse(user, ticket, target: Target, action, request=None) -> str:
    """action_state for an operation about to run: a refusal is audited."""
    ok, reason, grant = action_state(user, ticket, target, action)
    if not ok:
        from rmm_permissions import audit_denial
        audit_denial(user, ticket.organization, RMM_ACTION[action], reason, device=target.device, request=request)
        raise ActionRefused(reason)
    return grant


# Actions that need the device's agent to answer now. A fix referral waits
# for approval in the RMM and is not refused here for an offline agent: the
# RMM decides (Rem0te answers ENDPOINT_NOT_READY when it can't run it).
NEEDS_AGENT = {'diagnostic', 'remote_view', 'remote_control'}


def agent_offline_reason(device) -> str:
    """Why the agent can't be reached, from fresh synced data only. Stale or
    unknown status is not treated as offline: the RMM answers for itself."""
    from integrations.rmm_association import device_status
    st = device_status(device)
    if st['state'] != 'offline':
        return ''
    when = timezone.localtime(device.last_seen).strftime('%Y-%m-%d %H:%M') if device.last_seen else 'unknown'
    return f'The agent is offline (last check-in {when}).'


def diagnostics_for(target: Target) -> list[dict]:
    from integrations.ticket_rmm import diagnostics
    dtype = (target.device.device_type or '').lower()
    have = {dtype}
    if target.connection.provider_type == 'rem0te' and _r3_on() and 'windows' in (target.device.os_type or '').lower() or 'windows' in (target.device.os_version or '').lower():
        have.add('windows')  # Rem0te names device classes by platform (revision 3)
    out = []
    for diag in diagnostics(target.connection):
        classes = diag.get('device_classes') or []
        if classes and not (have & set(classes)) and 'any' not in classes:
            continue
        out.append(diag)
    return out


def panel(user, ticket) -> dict:
    """Everything the ticket's RMM panel shows a technician."""
    from psa_ai.models import RMMRequest
    rows = []
    for t in targets(ticket):
        actions = {}
        for action in ACTION_CAPABILITY:
            ok, reason, grant = action_state(user, ticket, t, action)
            actions[action] = {'ok': ok, 'reason': reason, 'grant': grant, 'label': ACTION_LABEL[action]}
        rows.append({'device': t.device, 'connection': t.connection, 'actions': actions,
                     'diagnostics': diagnostics_for(t) if actions['diagnostic']['ok'] else [],
                     'catalog': _catalog(t),
                     # Revision 3 (P4/P10, 51.113): a fix without a catalog action is a referral
                     # (a staff note in Rem0te); the computer summary is read on request.
                     'rem0te_r3': t.connection.provider_type == 'rem0te' and _r3_on()})
    from psa.affected import ticket_assets
    assets = ticket_assets(ticket)
    no_target_reason = ''
    if not rows:
        if not assets:
            no_target_reason = 'Set the asset this ticket is about to reach its device through a paired RMM.'
        else:
            no_target_reason = ('No paired RMM manages the devices on this ticket for this customer, so handoffs, '
                                'diagnostics, remote sessions and fix referrals are not available.')
    # Stored state only. Rem0te proposals are re-sent and their status read
    # by the scheduler (integrations.rem0te.reconcile -> actions.poll_open,
    # every minute), never while this page renders: an unreachable Rem0te
    # must not hold the ticket page for (5 s + 20 s) per open request.
    # One read for the panel (first 20) and the device rows (first 50); the
    # model's ordering is -created_at, as device_panel.enrich asks.
    recent = list(RMMRequest.objects.filter(ticket=ticket).select_related('actor', 'connection')
                  .order_by('-created_at')[:50])
    requests = recent[:20]
    suggestions = analysis_suggestions(ticket) if any(r['actions']['fix_low']['ok'] or r['actions']['fix_high']['ok']
                                                      for r in rows) else []
    data = {'targets': rows, 'requests': requests, 'no_target_reason': no_target_reason,
            'suggestions': suggestions}
    from . import device_panel
    device_panel.enrich(data, user, ticket, assets, recent_requests=recent)
    return data


def _catalog(target: Target) -> list[dict]:
    """Rem0te only: the catalog actions it advertised that Clientst0r defines
    (integrations.rem0te.catalog — data-driven, unknown actions never offered)."""
    if target.connection.provider_type != 'rem0te':
        return []
    from integrations.rem0te import pairing
    return pairing.proposable_actions(target.connection)


def analysis_suggestions(ticket) -> list[dict]:
    """Suggested checks from this ticket's latest successful analyses, for
    "Refer a fix". Referenced by job and index; the text is re-read from the
    stored result on submit, never taken from the browser."""
    from psa_ai.models import AnalysisRun
    out = []
    runs = (AnalysisRun.objects.filter(job__ticket=ticket, status='succeeded')
            .select_related('job').order_by('-finished_at', '-pk')[:3])
    for run in runs:
        for n, check in enumerate((run.result or {}).get('suggested_checks') or []):
            text = (check or {}).get('text') if isinstance(check, dict) else ''
            if text:
                out.append({'ref': f'{run.job_id}:{run.profile_id}:{n}', 'text': text[:300],
                            'actor_id': run.job.actor_id})
    return out[:12]


def _suggestion(ticket, ref) -> dict | None:
    for s in analysis_suggestions(ticket):
        if s['ref'] == ref:
            return s
    return None


# --- payloads ----------------------------------------------------------------

def handoff_context(ticket) -> dict:
    """The redacted ticket context a handoff sends — the evidence document
    "Analyze ticket" previews, built by the same code."""
    e = ev.build_evidence(ticket)
    return {'schema': e['schema'], 'ticket': e['ticket'], 'items': e['items'], 'excluded': e['excluded'],
            'redactions': e['redactions']}


def _absolute(request, name):
    path = reverse(name)
    return request.build_absolute_uri(path) if request is not None else path


def _base_payload(req, ticket, target, user, request):
    return {
        'contract': processor.CONTRACT,
        'request_id': str(req.id),
        'idempotency_key': req.idempotency_key,
        'organization_id': ticket.organization_id,
        'tenant_id': target.tenant_id,
        'ticket': {'id': ticket.pk, 'ref': ticket.ticket_number, 'revision': ev.ticket_revision(ticket)},
        'actor': {'id': user.pk, 'username': user.get_username()},
        'device': {'external_id': target.device.external_id, 'name': target.device.device_name},
        'events_url': _absolute(request, 'integration_api:events'),
    }


def _key_ok(key):
    return 8 <= len(key or '') <= 64 and key.replace('-', '').isalnum()


# --- create + send -----------------------------------------------------------

ROUTES = {'handoff': '/handoffs', 'diagnostic': '/diagnostics/requests', 'fix_referral': '/fixes'}


def _create_and_send(*, kind, ticket, target, user, key, digest_parts, fill, request, audit_text, extra=None):
    """Idempotent: the same key and the same request returns the first one;
    the same key for something else is refused (409)."""
    from audit.models import AuditLog
    from psa_ai.models import RMMRequest
    if not _key_ok(key):
        raise ActionRefused('Missing or malformed request key; start again.', 400)
    payload_digest = ev.digest(dict(digest_parts, kind=kind, ticket=ticket.pk, device=target.device.pk,
                                    connection=target.connection.pk))
    existing = RMMRequest.objects.filter(actor=user, idempotency_key=key).first()
    if existing is not None:
        if existing.payload_digest != payload_digest:
            raise ActionRefused('That request key was already used for something else.', 409)
        return existing, True
    lock = (extra or {}).get('open_proposal_lock')
    try:
        with transaction.atomic():
            if lock:
                _release_stale_lock(lock)
            req = RMMRequest.objects.create(
                organization=ticket.organization, ticket=ticket, connection=target.connection,
                device=target.device, device_external_id=target.device.external_id,
                device_name=target.device.device_name[:255], tenant_id=target.tenant_id, actor=user, kind=kind,
                payload_digest=payload_digest, idempotency_key=key, **(extra or {}))
            payload = _base_payload(req, ticket, target, user, request)
            payload.update(fill)
            req.payload = payload
            req.save(update_fields=['payload'])
    except IntegrityError:
        req = RMMRequest.objects.filter(actor=user, idempotency_key=key).first()
        if req is None and lock:
            # Another request key took this computer and action at the same
            # moment (51.96): only one proposal reaches Rem0te.
            raise _open_proposal_refusal(RMMRequest.objects.filter(open_proposal_lock=lock)
                                         .select_related('ticket').first())
        if req is None:
            raise
        if req.payload_digest != payload_digest:
            raise ActionRefused('That request key was already used for something else.', 409)
        return req, True
    AuditLog.log(user=user, action='create', organization=ticket.organization, object_type='psa_ai.RMMRequest',
                 object_repr=f'{req.get_kind_display()} on {ticket.ticket_number}'[:255],
                 description=f'{audit_text} on {ticket.ticket_number} to {target.connection.name} '
                             f'({target.device.device_name})'[:1000],
                 path=request.path if request is not None else '',
                 extra_data={'request': str(req.id), 'kind': kind, 'device': target.device.pk,
                             'connection': target.connection.pk, 'tenant': target.tenant_id})
    send(req)
    req.refresh_from_db()
    return req, False


def send(req):
    """POST the stored payload. A 2xx means accepted for processing, not
    received: a handoff shows Sent only after the signed receipt event."""
    from psa_ai.models import RMMRequest
    if req.connection.provider_type == 'rem0te':
        if (req.kind in (RMMRequest.KIND_HANDOFF, RMMRequest.KIND_DIAGNOSTIC)
                or (req.payload or {}).get('rem0te_body')) and _r3_on():
            return _r3().send(req)  # revision-3 routes (51.113), fix referrals included
        from integrations.rem0te import actions as rem0te_actions
        return rem0te_actions.send(req)
    try:
        data = processor._request(req.connection, 'POST', ROUTES[req.kind], req.payload,
                                  idempotency_key=req.idempotency_key)
    except processor.ProcessorConflict as e:
        RMMRequest.objects.filter(pk=req.pk).update(status='failed', error=str(e)[:500])
        return 'failed'
    except processor.ProcessorUnavailable as e:
        RMMRequest.objects.filter(pk=req.pk).update(status='unavailable', error=str(e)[:500])
        return 'unavailable'
    RMMRequest.objects.filter(pk=req.pk, status='created').update(
        status='pending', remote_id=str(data.get('remote_id') or data.get('id') or '')[:100])
    return 'pending'


def handoff(user, ticket, device_pk, key, context_digest, note='', request=None):
    target = find_target(ticket, device_pk)
    _usable_or_refuse(user, ticket, target, 'handoff', request)
    context = handoff_context(ticket)
    digest = ev.digest(context)
    if context_digest != digest:
        raise ActionRefused('The ticket changed since you previewed it. Preview again before sending.', 409)
    note = ev.redact((note or '').strip(), max_chars=MAX_NOTE_CHARS)
    authorize(user, ticket, target, 'handoff', request, digest=ev.digest({'context': digest, 'note': note}))
    fill = {'kind': 'handoff', 'context': context, 'context_digest': digest, 'note': note}
    extra = _rem0te_body(target, user, key, fill, lambda **kw: _r3().handoff_body(context=context, note=note, **kw),
                         ticket)
    return _create_and_send(kind='handoff', ticket=ticket, target=target, user=user, key=key,
                            digest_parts={'context': digest, 'note': note}, fill=fill,
                            request=request, audit_text='RMM handoff sent', extra=extra)


def _r3():
    from integrations.rem0te import routes_r3
    return routes_r3


def _r3_on() -> bool:
    """The revision-3 routes setting (51.113); off = the earlier behaviour."""
    from integrations.rem0te.identity import revision3_routes_enabled
    return revision3_routes_enabled()


def _rem0te_body(target, user, key, fill, build, ticket) -> dict:
    """Rem0te (revision 3, 51.113): the request in Rem0te's own shape,
    stored in the payload exactly as it is sent; the RMMRequest id is the
    contract's request_id. Returns the extra model fields ({} otherwise)."""
    if target.connection.provider_type != 'rem0te' or not _r3_on():
        return {}
    from integrations.rem0te import schema as rem0te_schema
    if not _key_ok(key):
        raise ActionRefused('Missing or malformed request key; start again.', 400)
    request_id = uuid.uuid4()
    try:
        fill['rem0te_body'] = build(connection=target.connection, user=user, ticket=ticket,
                                    endpoint_id=target.device.external_id, key=key, request_id=request_id)
    except rem0te_schema.SchemaError as e:
        raise ActionRefused(f'This device cannot take that Rem0te request: {e}', 400)
    return {'id': request_id}


def diagnostic(user, ticket, device_pk, diagnostic_key, key, request=None):
    target = find_target(ticket, device_pk)
    _usable_or_refuse(user, ticket, target, 'diagnostic', request)
    diag = next((d for d in diagnostics_for(target) if d['key'] == diagnostic_key), None)
    if diag is None:
        raise ActionRefused(f"{target.connection.name} doesn't offer that diagnostic for this device.", 400)
    authorize(user, ticket, target, 'diagnostic', request, digest=ev.digest({'diagnostic': diag['key']}))
    fill = {'kind': 'diagnostic', 'diagnostic': diag['key'], 'readonly': True, 'max_result_bytes': MAX_RESULT_BYTES}
    extra = {'diagnostic_key': diag['key'], 'diagnostic_label': diag['label'][:100]}
    extra.update(_rem0te_body(target, user, key, fill,
                              lambda **kw: _r3().diagnostic_body(diagnostic=diag['key'], **kw), ticket))
    return _create_and_send(kind='diagnostic', ticket=ticket, target=target, user=user, key=key,
                            digest_parts={'diagnostic': diag['key']}, fill=fill,
                            request=request, audit_text=f'Read-only diagnostic "{diag["label"]}" requested',
                            extra=extra)


def refer_fix(user, ticket, device_pk, key, risk='low', title='', description='', suggestion_ref='',
              request=None, action_key='', ai_suggested=False, params=None, starts_in_minutes=None,
              window_hours=None):
    # ai_suggested: the technician is requesting an action AI Troubleshoot
    # suggested (services/troubleshoot.request_action). It changes only the
    # origin label Rem0te sees; every check below still applies.
    from rmm_permissions import can
    target = find_target(ticket, device_pk)
    rem0te_action = None
    rem0te_referral = False
    if target.connection.provider_type == 'rem0te':
        # Rem0te takes catalog actions as proposals; the risk is the action's own.
        rem0te_action = next((a for a in _catalog(target) if a['key'] == action_key), None)
        if rem0te_action is None and not action_key and _r3_on():
            # Revision 3 (P4, 51.113): no catalog action, so a referral that
            # Rem0te records as a staff note for a technician (never a command).
            rem0te_referral = True
        elif rem0te_action is None:
            raise ActionRefused(f'Choose one of the actions {target.connection.name} offers.', 400)
        else:
            risk = rem0te_action.get('risk', 'high')
            title = title or rem0te_action['label']
    risk = 'high' if risk == 'high' else 'low'
    _usable_or_refuse(user, ticket, target, 'fix_high' if risk == 'high' else 'fix_low', request)
    source = {'type': 'technician'}
    if suggestion_ref:
        s = _suggestion(ticket, suggestion_ref)
        if s is None:
            raise ActionRefused('That analysis suggestion is no longer on this ticket.', 400)
        if s['actor_id'] != user.pk and not can(user, ticket.organization, 'remediation.refer',
                                                ticket=ticket).allowed:
            raise ActionRefused("Referring another technician's proposed fix needs “Refer a fix for independent "
                                'approval”.')
        job_id, profile_id, n = suggestion_ref.split(':')
        source = {'type': 'analysis', 'job_id': job_id, 'profile_id': int(profile_id), 'index': int(n)}
        description = description or s['text']
        title = title or s['text'][:120]
    title = ev.redact((title or '').strip(), max_chars=200)
    description = ev.redact((description or '').strip(), max_chars=MAX_FIX_CHARS)
    if not title or not description:
        raise ActionRefused('Give the fix a title and a description.', 400)
    fill = {'kind': 'fix_referral', 'fix': {'title': title, 'description': description, 'risk': risk,
                                            'source': source}}
    digest_parts = {'title': title, 'description': description, 'risk': risk, 'source': source}
    if rem0te_action is not None:
        from integrations.rem0te import actions as rem0te_actions, schema as rem0te_schema
        if not _key_ok(key):
            raise ActionRefused('Missing or malformed request key; start again.', 400)
        reason = f'Ticket {ticket.ticket_number}: {description}'
        inputs = _proposal_inputs(rem0te_action, params, starts_in_minutes, window_hours)
        try:
            fill['rem0te_proposal'] = rem0te_actions.proposal_body(
                connection=target.connection, user=user, ticket=ticket,
                device_external_id=target.device.external_id, action_key=rem0te_action['key'], reason=reason,
                origin='ai_suggestion' if (suggestion_ref or ai_suggested) else 'technician', key=key, **inputs)
        except rem0te_schema.SchemaError as e:
            raise ActionRefused(f'This device cannot take a Rem0te action proposal: {e}', 400)
        digest_parts['action'] = rem0te_action['key']
        digest_parts.update(_digest_inputs(rem0te_action, inputs))
    extra = {'fix_title': title[:200], 'fix_risk': risk}
    if rem0te_referral:
        origin = 'ai_suggestion' if (suggestion_ref or ai_suggested) else 'technician'
        extra.update(_rem0te_body(target, user, key, fill, lambda **kw: _r3().fix_referral_body(
            title=title, description=description, risk=risk, origin=origin, **kw), ticket))
        digest_parts['referral'] = True
    if rem0te_action is not None:
        _refuse_duplicate_proposal(user, target, fill['rem0te_proposal'], key)
        extra['open_proposal_lock'] = proposal_lock(target, fill['rem0te_proposal'])
    decision = authorize(user, ticket, target, 'fix_high' if risk == 'high' else 'fix_low', request,
                         digest=ev.digest(digest_parts))
    _second_approver(user, ticket, target, rem0te_action, decision, ev.digest(digest_parts), key, request)
    req, replay = _create_and_send(kind='fix_referral', ticket=ticket, target=target, user=user, key=key,
                                   digest_parts=digest_parts, fill=fill,
                                   request=request, audit_text=f'Fix referred for independent approval ({risk} risk)',
                                   extra=extra)
    if not replay and rem0te_action is not None and req.status == 'rejected':
        # Rem0te refused what Clientst0r allowed: its refusal wins, on record.
        from rmm_permissions import record_remote_refusal
        record_remote_refusal(decision, user, ticket.organization, code=req.remote_status, message=req.error,
                              request=request)
    return req, replay


OPEN_PROPOSAL_STATUSES = ('created', 'pending', 'received', 'approved', 'running')


def _proposal_inputs(action, params, starts_in_minutes, window_hours) -> dict:
    """Validated parameters and scheduling window for a catalog action
    (integrations.rem0te.catalog); ActionRefused (400) when not valid."""
    from integrations.rem0te import catalog
    try:
        values = catalog.coerce_params(action, params or {})
        start, hours = catalog.schedule(action, starts_in_minutes, window_hours)
    except catalog.InvalidRequest as e:
        raise ActionRefused(str(e), 400)
    return {'params': values, 'starts_in_minutes': start, 'window_hours': hours}


def _digest_inputs(action, inputs) -> dict:
    """The exact operation an approval binds to: parameters and window, for
    actions that take them (fixed-parameter actions keep their old digest)."""
    if action.get('schema') is not None or action.get('needs_window'):
        return {'inputs': inputs}
    return {}


def _second_approver(user, ticket, target, action, decision, digest, key, request=None):
    """Catalog actions Clientst0r defines as needing a second approver
    (scheduled restart, update install) are proposed only with a second
    person's approval of exactly this operation, in addition to the RMM's
    own approvals. A replay of a request already made needs nothing new."""
    from psa_ai.models import RMMRequest
    from rmm_permissions.approvals import _audit, consume, notify_approvers
    from rmm_permissions.catalog import PEER
    from rmm_permissions.decision import device_ref
    from rmm_permissions.models import RMMApproval
    if action is None or not action.get('second_approver'):
        return
    if decision.approval_id is not None or RMMRequest.objects.filter(actor=user, idempotency_key=key).exists():
        return
    perm = RMM_ACTION['fix_high' if action.get('risk') == 'high' else 'fix_low']
    device_key, label = device_ref(target.device)
    if consume(user, ticket.organization, perm, device_key, digest) is not None:
        return
    now = timezone.now()
    approval = (RMMApproval.objects.filter(requester=user, organization=ticket.organization, action=perm,
                                           device_key=device_key, digest=digest, status=RMMApproval.PENDING,
                                           expires_at__gt=now).first())
    if approval is None:
        approval = RMMApproval.objects.create(
            requester=user, organization=ticket.organization, action=perm, device_key=device_key,
            device_label=label, ticket=ticket, digest=digest, approval_level=PEER,
            summary=f'{action["label"]} on {ticket.ticket_number} (second approver required)'[:500])
        _audit(user, approval, 'requested', request)
        notify_approvers(approval)
    raise ActionRefused(f'{action["label"]} needs a second approver in Clientst0r before it is proposed. '
                        f'Approval #{approval.pk} has been requested; try again once it is approved.', 409)


def _refuse_duplicate_proposal(user, target, proposal, key):
    """One open Rem0te proposal per computer and catalog action. A second
    request for the same action on the same computer (another request key,
    another technician, a double click, a workflow and a ticket at once) is
    refused here with a pointer to the open one, instead of relying on the
    RMM alone to notice. A replay of the same request key is not a
    duplicate: _create_and_send answers it with the original."""
    from psa_ai.models import RMMRequest
    if RMMRequest.objects.filter(actor=user, idempotency_key=key).exists():
        return
    action = proposal.get('action') or {}
    for other in (RMMRequest.objects.filter(connection=target.connection, kind=RMMRequest.KIND_FIX,
                                            device_external_id=target.device.external_id,
                                            status__in=OPEN_PROPOSAL_STATUSES)
                  .select_related('ticket').order_by('created_at')[:50]):
        sent = (other.payload or {}).get('rem0te_proposal') or {}
        if sent.get('action') == action:
            raise _open_proposal_refusal(other)


def _open_proposal_refusal(other):
    if other is None:
        return ActionRefused('This action is already requested for this computer. Follow that request instead of '
                             'sending another.', 409)
    return ActionRefused(f'This action is already requested for this computer (ticket '
                         f'{other.ticket.ticket_number}, {other.get_status_display().lower()}). Follow that '
                         'request instead of sending another.', 409)


def proposal_lock(target, proposal) -> str:
    """The unique key an open Rem0te proposal holds (51.96): this pairing,
    this computer, this catalog action and version. Two requests for it at
    the same moment — different request keys, technicians or workers — race
    on a unique column, so the second is refused before anything is sent,
    on every database, instead of both reaching Rem0te."""
    import hashlib
    action = proposal.get('action') or {}
    material = f'{target.device.external_id}\n{action.get("id", "")}@{action.get("version", "")}'
    return f'rem0te:{target.connection.pk}:{hashlib.sha256(material.encode()).hexdigest()}'


def _release_stale_lock(lock):
    """A proposal that is no longer open gives its lock up to the next one."""
    from psa_ai.models import RMMRequest
    (RMMRequest.objects.filter(open_proposal_lock=lock).exclude(status__in=OPEN_PROPOSAL_STATUSES)
     .update(open_proposal_lock=None))


# --- computer summary (Rem0te revision 3, P10) --------------------------------

def computer_summary(user, ticket, device_pk, request=None) -> dict:
    """Rem0te's health summary of the ticket's computer, read now (51.113).
    The same permission as a read-only diagnostic, allowed without a second
    person (a read that changes nothing); never while a page renders, never
    stored. Raises ActionRefused."""
    from audit.models import AuditLog
    from rmm_permissions import audit_denial
    target = find_target(ticket, device_pk)
    if target.connection.provider_type != 'rem0te' or not _r3_on():
        raise ActionRefused(f"{target.connection.name} doesn't offer a computer summary.", 400)
    d = _decision(user, ticket, 'diagnostic', target)
    if not d.permitted_now:
        reason = d.reason or 'You may not read this computer through the RMM.'
        audit_denial(user, ticket.organization, RMM_ACTION['diagnostic'], reason, device=target.device,
                     request=request)
        raise ActionRefused(reason)
    try:
        data = _r3().computer_summary(target.connection, user, target.device.external_id)
    except _r3().Refused as e:
        raise ActionRefused(e.message, e.status)
    AuditLog.log(user=user, action='read', organization=ticket.organization, object_type='psa_ai.ComputerSummary',
                 object_repr=f'Computer summary on {ticket.ticket_number}'[:255],
                 description=f'Rem0te computer summary of {target.device.device_name} read for '
                             f'{ticket.ticket_number}'[:1000],
                 path=request.path if request is not None else '',
                 extra_data={'device': target.device.pk, 'connection': target.connection.pk})
    return {'device': target.device, 'connection': target.connection, 'summary': data}


# --- remote launch -----------------------------------------------------------

def launch(user, ticket, device_pk, mode, request=None) -> str:
    """A validated, short-lived launch URL from the RMM. Never stored."""
    from audit.models import AuditLog
    from integrations.providers.rmm.console import host_of, validated_console_url
    from integrations.ticket_rmm import launch_hosts
    action = 'remote_control' if mode == 'control' else 'remote_view'
    target = find_target(ticket, device_pk)
    grant = _usable_or_refuse(user, ticket, target, action, request)
    authorize(user, ticket, target, action, request, digest=ev.digest({'mode': action, 'ticket': ticket.pk}))
    launch_id = str(uuid.uuid4())
    payload = {'contract': processor.CONTRACT, 'request_id': launch_id,
               'mode': 'control' if action == 'remote_control' else 'view', 'grant': grant,
               'organization_id': ticket.organization_id, 'tenant_id': target.tenant_id,
               'ticket': {'id': ticket.pk, 'ref': ticket.ticket_number},
               'actor': {'id': user.pk, 'username': user.get_username()},
               'device': {'external_id': target.device.external_id}}
    base = dict(user=user, action='api_call', organization=ticket.organization, object_type='psa_ai.RemoteLaunch',
                object_repr=f'Remote {payload["mode"]} on {ticket.ticket_number}'[:255],
                path=request.path if request is not None else '')
    extra = {'launch': launch_id, 'mode': payload['mode'], 'grant': grant, 'device': target.device.pk,
             'connection': target.connection.pk, 'tenant': target.tenant_id}
    if target.connection.provider_type == 'rem0te' and _r3_on():
        # Revision 3 (P6, 51.113): a ten-minute link to Rem0te's own device
        # page for the mapped technician; control only.
        try:
            url, facts = _r3().launch(target.connection, user, ticket, target.device.external_id)
        except _r3().Refused as e:
            AuditLog.log(description=f'Remote {payload["mode"]} launch through Rem0te failed: {e.message}'[:1000],
                         success=False, extra_data=extra, **base)
            raise ActionRefused(e.message, e.status)
        AuditLog.log(description=f'Remote {payload["mode"]} session launched on {target.device.device_name} '
                                 f'through {target.connection.name} ({ticket.ticket_number})'[:1000],
                     extra_data=dict(extra, launch=facts['launch'], host=facts['host']), **base)
        return url
    try:
        data = processor._request(target.connection, 'POST', '/remote/launch', payload, idempotency_key=launch_id)
    except (processor.ProcessorUnavailable, processor.ProcessorConflict) as e:
        AuditLog.log(description=f'Remote {payload["mode"]} launch failed: {e}'[:1000], success=False,
                     extra_data=extra, **base)
        raise ActionRefused(f'{target.connection.name} could not start a session: {e}', 502)
    url = validated_console_url(str(data.get('url') or ''), launch_hosts(target.connection))
    expires = parse_datetime(str(data.get('expires_at') or ''))
    now = timezone.now()
    bad = ''
    if not url:
        bad = 'the launch address is not an https address on one of this connection\'s console hosts'
    elif expires is None or expires <= now or expires > now + LAUNCH_MAX_LIFETIME:
        bad = 'the launch address has no valid short expiry'
    if bad:
        AuditLog.log(description=f'Remote {payload["mode"]} launch refused: {bad} '
                                 f'(host {host_of(str(data.get("url") or ""))[:100] or "none"})'[:1000],
                     success=False, extra_data=extra, **base)
        raise ActionRefused(f'Refused the session from {target.connection.name}: {bad}.', 502)
    AuditLog.log(description=f'Remote {payload["mode"]} session launched on {target.device.device_name} '
                             f'through {target.connection.name} ({ticket.ticket_number})'[:1000],
                 extra_data=dict(extra, host=host_of(url)), **base)
    return url


# --- events from the RMM -----------------------------------------------------

def clean_text(value, max_chars) -> str:
    text = _ANSI.sub('', str(value or ''))
    return ev.redact(text, max_chars=max_chars)


def _clean_result(result) -> tuple[str, int, bool]:
    if not isinstance(result, dict):
        return '', 0, False
    raw = str(result.get('text') or '')
    size = len(raw.encode('utf-8'))
    truncated = bool(result.get('truncated')) or size > MAX_RESULT_BYTES
    if size > MAX_RESULT_BYTES:
        raw = raw.encode('utf-8')[:MAX_RESULT_BYTES].decode('utf-8', 'ignore')
    text = clean_text(raw, MAX_RESULT_BYTES)
    return text, min(size, 10 ** 9), truncated


def apply_event(req, event_type, sequence, data) -> bool:
    """Move a request from a signed event. Only the request row changes —
    never the ticket, its comments or its status."""
    from psa_ai.models import RMMRequest
    rule = TRANSITIONS.get((req.kind, event_type))
    if rule is None:
        return False
    new_status, from_states = rule
    fields = {'status': new_status, 'last_event_sequence': sequence,
              'status_note': clean_text(data.get('message'), 300)}
    if new_status == 'sent':
        fields['confirmed_at'] = timezone.now()
    if event_type == 'diagnostic.completed':
        text, size, truncated = _clean_result(data.get('result'))
        fields.update(result_text=text, result_bytes=size, result_truncated=truncated)
    if new_status in ('failed', 'rejected'):
        fields['error'] = clean_text(data.get('message') or data.get('error'), 500)
    moved = RMMRequest.objects.filter(pk=req.pk, last_event_sequence__lt=sequence,
                                      status__in=from_states).update(**fields)
    if moved:
        _after_event(req, event_type, new_status, fields)
    return bool(moved)


def _after_event(req, event_type, new_status, fields):
    """What follows a moved request: the outcome note (63.14), theft
    detection's diagnostic byte count."""
    if new_status in ('succeeded', 'failed', 'rejected'):
        from . import rmm_outcomes
        rmm_outcomes.record(req)
    if event_type == 'diagnostic.completed' and fields.get('result_bytes'):
        from tech_access import detection
        try:
            detection.record(req.actor, 'diagnostic_bytes', str(req.pk), req.organization_id, channel='api',
                             amount=fields['result_bytes'])
        except Exception:  # noqa: BLE001, S110 — detection is best effort; the event is applied regardless
            pass


def expire_stale(now=None) -> int:
    from psa_ai.models import RMMRequest
    now = now or timezone.now()
    n = 0
    for kind, age in EXPIRE_AFTER.items():
        # Work the RMM approved or is running is its to finish; only requests
        # still waiting for an answer expire.
        waiting = ['created', 'pending', 'received'] + (['running'] if kind != 'fix_referral' else [])
        stale = RMMRequest.objects.filter(kind=kind, created_at__lt=now - age, status__in=waiting)
        pks = list(stale.values_list('pk', flat=True)[:500]) if kind == RMMRequest.KIND_FIX else []
        n += stale.update(status='expired', error='No answer from the RMM in time.')
        _record_outcomes(pks)
    return n


def _record_outcomes(pks):
    """The automatic outcome note for requests that just expired (63.14)."""
    from psa_ai.models import RMMRequest

    from . import rmm_outcomes
    for req in RMMRequest.objects.filter(pk__in=pks, status='expired'):
        rmm_outcomes.record(req)
