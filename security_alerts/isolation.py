"""Endpoint isolation requests (roadmap 86.2).

Clientst0r requests and records; the security vendor authorizes and
executes. Every request:

* is created by a technician on the incident or by a playbook step (which
  itself runs only after the playbook approval, 51.20) and starts as
  ``requested`` — nothing is sent until someone holding
  ``security_alerts_manage_connections`` for the incident's customer
  approves it;
* goes only through a vendor connection of the incident's own customer (or
  an MSP-wide one of the same tenant) whose adapter can isolate and on which
  an administrator allowed endpoint actions — otherwise it is recorded as
  ``unavailable`` with the reason, and never shown as a success;
* becomes ``confirmed_isolated`` / ``released`` only from the vendor's own
  read-back of the device, with that source and time recorded;
* is written to the incident timeline and the audit log at each change.

A "security-quarantine" asset tag (the playbook's tag step) is a label and is
kept apart from these states.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import EndpointIsolationRequest as Req

logger = logging.getLogger(__name__)

SOURCE_LOCAL = 'Clientst0r request record'
# Tolerance when matching a vendor action to a request by time (clock skew).
CLOCK_SKEW = timedelta(minutes=2)
REFRESH_EVERY = timedelta(minutes=2)
REFRESH_BATCH = 50
TARGET_STATE = {'isolate': 'isolated', 'release': 'not_isolated'}
CONFIRMED_STATE = {'isolate': 'confirmed_isolated', 'release': 'released'}


class NotAllowed(Exception):
    """The transition is not possible from the request's current state."""


# --- recording ------------------------------------------------------------------------------

def _audit(req, user, description, event):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='update', organization=req.client_org or req.organization,
                 object_type='security_alerts.EndpointIsolationRequest', object_id=req.pk,
                 object_repr=str(req)[:200], description=description[:2000],
                 extra_data={'event': event, 'incident': req.incident_id, 'state': req.state,
                             'action': req.action, 'connection': req.connection_id})


def _record(req, user, message):
    req.incident.add_event(kind='endpoint_action', message=message[:2000], user=user)
    _audit(req, user, message, f'endpoint_isolation_{req.state}')


def _set_state(req, state, *, user=None, detail=None, message='', **fields):
    req.state = state
    if detail is not None:
        req.detail = detail[:2000]
    for key, value in fields.items():
        setattr(req, key, value)
    req.save()
    _record(req, user, message or f'{req.get_action_display()} {req.device_name or req.device_id}: '
                                  f'{req.get_state_display()}' + (f' — {req.detail}' if req.detail else ''))


# --- target ---------------------------------------------------------------------------------

def connection_allowed(conn, incident):
    """Same tenant, and MSP-wide or pinned to the incident's own customer."""
    return (conn is not None and conn.organization_id == incident.organization_id
            and conn.client_org_id in (None, incident.client_org_id))


def _adapter(conn):
    from .capabilities import api_adapter
    adapter = api_adapter(conn.provider) if conn is not None else None
    return adapter if adapter is not None and getattr(adapter, 'supports_isolation', False) else None


def find_target(incident):
    """(connection, device_id, device_name, reason): the first alert of the
    incident from an allowed connection whose adapter can isolate and knows
    the device. ``reason`` explains an empty answer."""
    reason = 'No alert on this incident came from a vendor connection that can isolate endpoints.'
    alerts = incident.alerts.filter(connection__isnull=False).select_related('connection').order_by('-seen_at')
    for alert in alerts[:50]:
        conn = alert.connection
        if not connection_allowed(conn, incident):
            continue
        adapter = _adapter(conn)
        if adapter is None:
            continue
        device_id = adapter.device_id_from_alert(alert)
        if not device_id:
            reason = f'The alerts from {conn.name} do not name the vendor device id.'
            continue
        return conn, device_id, (alert.asset_hint or '')[:200], ''
    return None, '', incident.asset_hint[:200], reason


def _availability(conn):
    """'' when requests may be sent through ``conn``, else why not."""
    if conn is None:
        return 'No vendor connection.'
    if not conn.is_active:
        return f'The connection {conn.name} is switched off.'
    if not conn.endpoint_actions_enabled:
        return (f'Endpoint actions are switched off on the connection {conn.name} '
                f'(Security → Vendor Connections → Edit).')
    if _adapter(conn) is None:
        return f'Clientst0r cannot request isolation from {conn.get_provider_display()}.'
    return ''


# --- creating -------------------------------------------------------------------------------

def create_request(incident, *, action='isolate', user=None, via='manual', reason=''):
    """(request, created). An open request for the same incident, device and
    action is returned instead of a second one."""
    if action not in TARGET_STATE:
        raise ValueError('unknown action')
    conn, device_id, device_name, why = find_target(incident)
    if conn is not None:
        existing = Req.objects.filter(incident=incident, connection=conn, device_id=device_id, action=action,
                                      state__in=('requested', 'approved') + Req.IN_FLIGHT_STATES).first()
        if existing is not None:
            return existing, False
        why = _availability(conn)
    req = Req.objects.create(
        organization=incident.organization, client_org=incident.client_org, incident=incident, connection=conn,
        action=action, device_id=device_id, device_name=device_name, reason=(reason or '')[:2000],
        requested_via=via, requested_by=user, state='unavailable' if why else 'requested',
        detail=why[:2000], state_source=SOURCE_LOCAL, state_as_of=timezone.now())
    if why:
        _record(req, user, f'{req.get_action_display()} not available, nothing was sent: {why}')
    else:
        _record(req, user, f'{req.get_action_display()} of {device_name or device_id} requested ({via}); '
                           f'awaiting approval. The endpoint is not isolated until the vendor confirms it.')
    return req, True


def playbook_request(incident, step, user=None):
    """The playbook step: records a request that waits for its own approval."""
    action = (step.config or {}).get('action') or 'isolate'
    if action not in TARGET_STATE:
        return ('skip', f'unknown isolation action {action!r}')
    req, created = create_request(incident, action=action, user=user, via='playbook',
                                  reason=f'Playbook "{step.playbook.name}"')
    if req.state == 'unavailable':
        return ('unavailable', f'isolation request {req.pk} not available, nothing sent: {req.detail}')
    note = '' if created else ' (already open)'
    return ('requested', f'isolation request {req.pk}{note} awaiting approval; the endpoint is not isolated')


# --- deciding and sending -------------------------------------------------------------------

def reject(req, user, note=''):
    with transaction.atomic():
        req = Req.objects.select_for_update().get(pk=req.pk)
        if req.state != 'requested':
            raise NotAllowed(f'The request is {req.get_state_display().lower()}.')
        _set_state(req, 'rejected', user=user, detail=note or 'Rejected by the approver.',
                   decided_by=user, decided_at=timezone.now(), state_source=SOURCE_LOCAL,
                   state_as_of=timezone.now())
    return req


def approve(req, user):
    """Approve a requested isolation / release and send it to the vendor."""
    with transaction.atomic():
        req = Req.objects.select_for_update().get(pk=req.pk)
        if req.state != 'requested':
            raise NotAllowed(f'The request is {req.get_state_display().lower()}.')
        _set_state(req, 'approved', user=user, decided_by=user, decided_at=timezone.now(),
                   state_source=SOURCE_LOCAL, state_as_of=timezone.now())
    return send(req, user)


def send(req, user=None):
    from integrations.health import redact_for

    from .adapters import http
    if req.state != 'approved':
        raise NotAllowed(f'The request is {req.get_state_display().lower()}.')
    why = _availability(req.connection) or ('' if connection_allowed(req.connection, req.incident)
                                            else 'The connection does not serve this customer.')
    now = timezone.now()
    if why:
        _set_state(req, 'unavailable', user=user, detail=f'Nothing was sent: {why}', state_source=SOURCE_LOCAL,
                   state_as_of=now)
        return req
    adapter = _adapter(req.connection)
    comment = f'Clientst0r incident {req.incident_id}, request {req.pk}, approved by ' \
              f'{req.decided_by.get_username() if req.decided_by else "unknown"}'
    call = adapter.request_isolation if req.action == 'isolate' else adapter.request_release
    try:
        answer = call(req.connection, req.device_id, comment)
    except http.AmbiguousWrite as exc:
        _set_state(req, 'sent', user=user, sent_at=now, state_source=SOURCE_LOCAL, state_as_of=now,
                   detail=f'{redact_for(req.connection, exc)}; the device state will be read back.')
        return req
    except Exception as exc:  # noqa: BLE001 - any adapter error is recorded as a failed request
        _set_state(req, 'failed', user=user, sent_at=now, state_source=SOURCE_LOCAL, state_as_of=now,
                   detail=f'The vendor refused or could not be reached: {redact_for(req.connection, exc)}')
        return req
    _set_state(req, 'acknowledged', user=user, sent_at=now, acknowledged_at=now,
               vendor_action_id=answer.get('vendor_action_id', ''), vendor_status=answer.get('vendor_status', ''),
               state_source=f'{req.connection.get_provider_display()} action response', state_as_of=now,
               detail='The vendor accepted the request; waiting for its read-back of the device.')
    return req


# --- read-back ------------------------------------------------------------------------------

def _parse(value):
    from events.source_health import _parse_time
    return _parse_time(value) if value else None


def _matches_request(req, read):
    """True when the succeeded vendor action is this request's own, or was
    created after this request was sent (an earlier isolation never
    confirms a new request)."""
    if req.vendor_action_id and read.get('action_id') == req.vendor_action_id:
        return True
    created = _parse(read.get('action_created'))
    return bool(created and req.sent_at and created >= req.sent_at - CLOCK_SKEW)


def refresh(req, user=None):
    """Read the device state back from the vendor and move the request on.
    Confirmation comes only from that read-back."""
    from integrations.health import redact_for
    if req.state not in Req.IN_FLIGHT_STATES:
        return req
    adapter = _adapter(req.connection)
    now = timezone.now()
    if adapter is None:
        req.last_checked_at = now
        req.detail = 'The vendor connection can no longer be read; the state is unconfirmed.'
        req.save(update_fields=['last_checked_at', 'detail', 'updated_at'])
        return req
    try:
        read = adapter.read_isolation_state(req.connection, req.device_id)
    except Exception as exc:  # noqa: BLE001 - any read-back error leaves the state unconfirmed
        req.last_checked_at = now
        req.detail = f'Read-back failed, state unconfirmed: {redact_for(req.connection, exc)}'[:2000]
        req.save(update_fields=['last_checked_at', 'detail', 'updated_at'])
        return req
    return _apply_read(req, read, user, now)


def _apply_read(req, read, user, now):
    source = f'{req.connection.get_provider_display()} device read-back'
    own = (read.get('outcomes') or {}).get(req.vendor_action_id) if req.vendor_action_id else None
    vendor_status = ((read.get('statuses') or {}).get(req.vendor_action_id) or req.vendor_status)[:60]
    if read.get('state') == TARGET_STATE[req.action] and _matches_request(req, read):
        _set_state(req, CONFIRMED_STATE[req.action], user=user, confirmed_at=now, last_checked_at=now,
                   vendor_status=vendor_status, state_source=source, state_as_of=_parse(read.get('as_of')) or now,
                   detail='')
    elif own == 'failed':
        _set_state(req, 'failed', user=user, last_checked_at=now, vendor_status=vendor_status, state_source=source,
                   state_as_of=now, detail=f'The vendor reports the action as {vendor_status}.')
    else:
        req.last_checked_at = now
        req.vendor_status = vendor_status
        req.detail = f'Not confirmed yet: the vendor reports the device as {read.get("state") or "unknown"}.'
        req.save(update_fields=['last_checked_at', 'vendor_status', 'detail', 'updated_at'])
    return req


def refresh_open(now=None):
    """Scheduled read-back of in-flight requests (bounded per run)."""
    now = now or timezone.now()
    due = (Req.objects.filter(state__in=Req.IN_FLIGHT_STATES, connection__isnull=False)
           .exclude(last_checked_at__gt=now - REFRESH_EVERY)
           .select_related('connection', 'incident').order_by('last_checked_at', 'pk')[:REFRESH_BATCH])
    count = 0
    for req in due:
        try:
            refresh(req)
            count += 1
        except Exception:
            logger.exception('isolation read-back failed for request %s', req.pk)
    return count
