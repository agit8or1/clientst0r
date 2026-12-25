"""MSP status profiles with Clientst0r as the hub (catalog 0.4.0).

docs/agit8or-connect/kit/docs/profiles/MSP_INTEROP.md and HOST_SYNC.md:

  rem0te-clientst0r/1   endpoint alerts and device health in; ticket status out
  opnmgr-clientst0r/1   firewall alerts, inventory, health, VPN, posture and
                        drift in; ticket lifecycle out
  st0r-clientst0r/1     backup and restore alerts and backup health in;
                        ticket status out

Receiving (``receive``): after events.receive verified the signature, the
time window, sender, receiver, connection and event id, the profile route is
resolved from the stored negotiation and the peer's application type
(exactly one), the tenant through the connection's own grant with
``events:publish``, and ``agit8or_connect.sync.prepare`` validates the data
against the pinned catalog (unknown members dropped). The domain write, the
durable receipt and the per-subject revision cursor are written by
``agit8or_connect.sync.apply_change`` in ONE transaction with the connection
and grant locked; duplicates, stale and unchanged revisions are no-ops, an
equal revision with different data is recorded as a conflict and changes
nothing. Every message is informational: nothing here runs anything on an
endpoint, firewall or backup, restores, or closes a ticket.

Sending (``ticket_changed``): a ticket opened for a profile incident returns
its lifecycle only to the connection and incident it came from, built from
local state with Clientst0r's own identifiers, validated strictly against the
catalog, queued in the durable outbox (events.enqueue) inside the ticket's
transaction. Received events are never relayed to another application.
"""
from __future__ import annotations

import functools
import logging
from datetime import datetime, timezone as dt_tz
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, connection as db, transaction
from django.utils import timezone

from agit8or_connect import catalog as sdk_catalog
from agit8or_connect import sync as sdk_sync
from agit8or_connect.errors import ConnectError

from . import audit_log, catalog, identity, store

logger = logging.getLogger('connect')

LOCAL_APP = 'clientst0r'
PROFILE_BY_APP = {'rem0te': 'rem0te-clientst0r', 'opnmgr': 'opnmgr-clientst0r', 'st0r': 'st0r-clientst0r'}
OUR_EXTENSIONS = {name: (1,) for name in PROFILE_BY_APP.values()}
# The reviewed manifest digest (docs/agit8or-connect/PIN.json hub_kit.catalog_sha256).
CATALOG_PIN = 'c7f8ad36c7ebc59426510bfde6363726652437d0fd813211220a951fdbaa1332'
CATALOG_DIR = Path(settings.BASE_DIR) / 'docs' / 'agit8or-connect' / 'kit' / 'catalog'
ALERT_TYPES = ('alert.raised', 'alert.updated', 'alert.resolved')
# Inbound event types this host implements (and therefore advertises).
IMPLEMENTED_IN = frozenset(ALERT_TYPES + (
    'rem0te.device.health', 'st0r.backup.health', 'opnmgr.firewall.inventory', 'opnmgr.firewall.health',
    'opnmgr.vpn.status', 'opnmgr.security.posture', 'opnmgr.config.drift'))
TICKET_STATUS_OUT = 'clientst0r.ticket.status'


@functools.lru_cache(maxsize=1)
def profile_catalog():
    """The pinned, verified catalog (every file must match the manifest)."""
    return sdk_catalog.verify_release(str(CATALOG_DIR), pinned_manifest_sha256=CATALOG_PIN)


def discovery_extensions() -> dict:
    return {name: 1 for name in OUR_EXTENSIONS}


def peer_app(conn) -> str:
    return (conn.remote_app_type or '').lower()


def profile_id(conn):
    """'<name>/1' when the connection negotiated the profile for its
    application type, else None."""
    name = PROFILE_BY_APP.get(peer_app(conn))
    if name and (conn.negotiated_extensions or {}).get(name) == 1:
        return f'{name}/1'
    return None


def routes(conn, direction=None) -> list:
    if profile_id(conn) is None:
        return []
    out = sdk_sync.routes(profile_catalog(), LOCAL_APP, peer_app(conn), conn.negotiated_extensions or {})
    return [r for r in out if direction is None or r['direction'] == direction]


def inbound_types(conn) -> list:
    """Candidate inbound routes ∩ implemented handlers ∩ the connection's
    granted events:publish."""
    if 'events:publish' not in (conn.inbound_scopes or []):
        return []
    return sorted({r['type'] for r in routes(conn, 'in')} & IMPLEMENTED_IN)


def handles(conn, event_type) -> bool:
    return event_type in inbound_types(conn)


def binding(conn, grant) -> dict:
    """Built entirely from trusted host records (HOST_SYNC.md)."""
    return {'owner_id': identity.installation_id(), 'connection_id': str(conn.pk), 'active': True,
            'local_app': LOCAL_APP, 'peer_app': peer_app(conn), 'peer_installation': conn.remote_installation_id,
            'local_tenant': catalog.tenant_id(grant.organization_id), 'remote_tenant': grant.remote_tenant_id,
            'negotiated': dict(conn.negotiated_extensions or {}), 'scopes': list(grant.scopes or []),
            'inbound_events': inbound_types(conn)}


def _dialect():
    return {'sqlite': 'sqlite', 'mysql': 'mysql', 'postgresql': 'postgres'}[db.vendor]


def receive(conn, env, eid) -> tuple:
    """(status, body) for a verified profile event."""
    from agit8or_connect.tenants import authorize
    from .models import Connection, InboundEvent, TenantGrant
    grant = authorize(store.tenant_resolver, str(conn.pk), env.get('tenant', ''), 'events:publish',
                      conn.inbound_scopes).local_tenant
    change = sdk_sync.prepare(profile_catalog(), binding(conn, grant), env)
    try:
        with transaction.atomic():
            locked = Connection.objects.select_for_update().get(pk=conn.pk)
            g = TenantGrant.objects.select_for_update().filter(pk=grant.pk, active=True).first()
            if locked.state != Connection.ACTIVE or g is None or 'events:publish' not in (g.scopes or []):
                raise ConnectError('tenant_not_granted', 'the customer is no longer granted', 403)
            InboundEvent.objects.create(connection=locked, event_id=eid, event_type=env['type'], tenant_grant=g,
                                        correlation_id=str(env.get('correlation_id') or '')[:128],
                                        data={'profile': change['profile'], 'revision': change['revision']})
            with db.cursor() as cur:
                outcome = sdk_sync.apply_change(cur, change, lambda ch: apply_domain(locked, g, ch),
                                                dialect=_dialect())
            if outcome == 'conflict':
                _record_conflict(locked, g, env['type'], change)
    except IntegrityError:
        return 200, {'status': 'duplicate', 'id': eid}
    audit_log.record('event.received', 'ok' if outcome != 'conflict' else 'conflict', connection=conn,
                     app=conn.remote_installation_id, tenant=grant.remote_tenant_id, scopes=['events:publish'],
                     correlation_id=str(env.get('correlation_id') or '')[:64],
                     detail={'type': env['type'], 'event': eid, 'profile': change['profile'], 'outcome': outcome})
    Connection.objects.filter(pk=conn.pk).update(last_success_at=timezone.now())
    return 200, {'status': 'accepted', 'id': eid, 'outcome': outcome}


def _record_conflict(conn, grant, event_type, change):
    """Equal revision, different data: nothing applied; the validated data is
    kept for an administrator's decision (connect/sync_review.py)."""
    from .models import SyncConflict
    data = change['data']
    SyncConflict.objects.create(connection=conn, organization_id=grant.organization_id,
                                subject_key=change['subject_key'], event_key=change['event_key'],
                                event_type=event_type, revision=change['revision'],
                                schema=str(data.get('schema') or '')[:64], subject_id=_subject(data),
                                payload_hash=change['payload_hash'], peer_data=data)


# --- domain writes (inside apply_change, same transaction) ---------------------------------------

def _ts(value):
    if isinstance(value, int) and value > 0:
        return datetime.fromtimestamp(value, tz=dt_tz.utc)
    return None


def _subject(data):
    return str(data.get('incident_id') or data.get('device_id') or data.get('asset_id')
               or (data.get('firewall') or {}).get('id') or '')[:128]


def apply_domain(conn, grant, change):
    if change['type'] in ALERT_TYPES:
        _incident(conn, grant, change)
    else:
        _state(conn, grant, change)


STATE_FIELDS = {
    # schema -> (state value, observed time field)
    'rem0te.device.health/1': (lambda d: d.get('state'), 'observed_at'),
    'st0r.backup.health/1': (lambda d: d.get('state'), 'observed_at'),
    'opnmgr.firewall.health/1': (lambda d: 'stale' if d.get('stale') else (d.get('connectivity') or 'unknown'),
                                 'observed_at'),
    'opnmgr.firewall.inventory/1': (lambda d: 'removed' if d.get('removed') else
                                    (d.get('connectivity') or 'unknown'), 'observed_at'),
    'opnmgr.vpn.status/1': (lambda d: _vpn_state(d.get('tunnels') or []), 'observed_at'),
    'opnmgr.security.posture/1': (lambda d: 'assessed', 'assessed_at'),
    'opnmgr.config.drift/1': (lambda d: d.get('status') or 'unknown', 'detected_at'),
}


def _vpn_state(tunnels):
    states = {str((t or {}).get('status') or (t or {}).get('state') or 'unknown') for t in tunnels
              if isinstance(t, dict)}
    if not states:
        return 'none'
    if states <= {'up', 'connected', 'established'}:
        return 'up'
    if states & {'down', 'disconnected'}:
        return 'down'
    return 'mixed'


def _state(conn, grant, change):
    from .models import ProfileState
    data = change['data']
    schema = data['schema']
    fn, when = STATE_FIELDS[schema]
    ProfileState.objects.update_or_create(
        connection=conn, organization_id=grant.organization_id, schema=schema, subject_id=_subject(data),
        defaults={'profile': change['profile'], 'state': str(fn(data) or 'unknown')[:32],
                  'observed_at': _ts(data.get(when)), 'revision': change['revision'], 'data': data,
                  'received_at': timezone.now()})


def _alert_fields(etype, data) -> dict:
    """status, kind, summary, observed, resolved_at from rem0te/st0r alert-1 or opnmgr.alert/1 data."""
    if data['schema'] == 'opnmgr.alert/1':
        status = data.get('status') or 'open'
        observed = _ts(data.get('last_observed_at'))
        return {'status': status, 'kind': str(data.get('category') or '')[:40],
                'summary': str(data.get('summary') or '')[:300], 'observed': observed,
                'resolved_at': _ts(data.get('resolved_at')) if status == 'resolved' else None}
    status = 'resolved' if etype == 'alert.resolved' else 'open'
    kind = str(data.get('condition') or '')[:40]
    observed = _ts(data.get('observed_at'))
    return {'status': status, 'kind': kind, 'summary': kind.replace('_', ' '), 'observed': observed,
            'resolved_at': observed if status == 'resolved' else None}


def _incident(conn, grant, change):
    from .models import ProfileIncident
    data = change['data']
    f = _alert_fields(change['type'], data)
    inc, created = ProfileIncident.objects.select_for_update().get_or_create(
        connection=conn, organization_id=grant.organization_id, incident_id=str(data['incident_id']),
        defaults={'profile': change['profile'], 'status': f['status'], 'severity': str(data.get('severity') or ''),
                  'kind': f['kind'], 'summary': f['summary'], 'subject_id': str(data.get('asset_id') or '')[:128],
                  'first_observed_at': f['observed'], 'last_observed_at': f['observed'],
                  'resolved_at': f['resolved_at'], 'revision': change['revision'], 'data': data})
    if not created:
        _update_incident(inc, f, data, change['revision'])
    if f['status'] != 'resolved' and inc.ticket_id is None:
        _maybe_ticket(conn, inc)


def _update_incident(inc, f, data, revision):
    reopened = inc.status == 'resolved' and f['status'] != 'resolved'
    inc.status, inc.severity = f['status'], str(data.get('severity') or inc.severity)
    inc.kind, inc.summary = f['kind'] or inc.kind, f['summary'] or inc.summary
    inc.last_observed_at, inc.resolved_at = f['observed'] or inc.last_observed_at, f['resolved_at']
    inc.revision, inc.data = revision, data
    inc.save()
    if reopened:
        _note(inc, 'The connected application reports this incident again.')
    elif f['status'] == 'resolved':
        # Never closes the ticket: a source's recovery is not proof the problem is fixed.
        _note(inc, 'The connected application reports this incident resolved. The ticket is not closed '
                   'automatically.')


# --- one incident, one ticket, across channels and connections ------------------------------------
#
# Rem0te reports the same alert through two independent channels: the Rem0te
# ticket integration (ticket-rmm-v1, integrations/rem0te, Rem0teAlertTicket
# keyed by ``alert_id``) and the rem0te-clientst0r/1 profile here
# (ProfileIncident keyed by ``incident_id``). For Rem0te the two identifiers
# are the same value: ``incident_id`` of a rem0te.alert/1 event IS the
# ``alert_id`` of the ticket-rmm-v1 alert, within the same organization. Each
# channel looks the other up by that value before it opens a ticket
# (``rem0te_alert_ticket`` here, ``connect_ticket_for_alert`` for the ticket
# integration), so one Rem0te alert gets one ticket whichever channel is
# first, and a replayed event on either channel changes nothing.

def rem0te_alert_ticket(organization_id, alert_id):
    """Ticket id the Rem0te ticket integration opened for this alert id, or None."""
    from psa_ai.models import Rem0teAlertTicket
    return Rem0teAlertTicket.objects.filter(organization_id=organization_id, alert_id=alert_id,
                                            ticket__isnull=False).values_list('ticket_id', flat=True).first()


def connect_ticket_for_alert(organization_id, alert_id):
    """Ticket id a rem0te-clientst0r/1 incident with this id (= the ticket-rmm-v1
    alert id) already has in this organization, or None."""
    from .models import ProfileIncident
    return (ProfileIncident.objects.filter(organization_id=organization_id, incident_id=str(alert_id)[:128],
                                           connection__remote_app_type__iexact='rem0te', ticket__isnull=False)
            .order_by('created_at').values_list('ticket_id', flat=True).first())


def _earlier_connection_ticket(conn, inc) -> bool:
    """After a disconnect and a new pairing with the SAME installation, the
    incident keeps the ticket it had on the earlier connection (no second
    ticket for the same incident id)."""
    from .models import ProfileIncident
    earlier = (ProfileIncident.objects.filter(organization_id=inc.organization_id, incident_id=inc.incident_id,
                                              connection__remote_installation_id=conn.remote_installation_id,
                                              ticket__isnull=False)
               .exclude(pk=inc.pk).order_by('created_at').values_list('ticket_id', flat=True).first())
    if not earlier:
        return False
    inc.ticket_id = earlier
    inc.ticket_note = 'Linked to the ticket opened for this incident on an earlier connection to this application.'
    inc.save(update_fields=['ticket', 'ticket_note'])
    return True


def _rem0te_ticket_integration_handles(conn, inc) -> bool:
    """With the existing Rem0te ticket integration (ticket-rmm-v1) on for this
    organization, that integration owns ticket creation: Connect links to its
    ticket for the same alert id and never opens a second one."""
    if peer_app(conn) != 'rem0te':
        return False
    from integrations.models import RMMConnection
    existing = rem0te_alert_ticket(inc.organization_id, inc.incident_id)
    if existing:
        inc.ticket_id = existing
        inc.ticket_note = 'Linked to the ticket of the Rem0te ticket integration.'
        inc.save(update_fields=['ticket', 'ticket_note'])
        return True
    if RMMConnection.objects.filter(organization_id=inc.organization_id, provider_type='rem0te',
                                    is_active=True).exists():
        inc.ticket_note = 'The Rem0te ticket integration opens tickets for this customer.'
        inc.save(update_fields=['ticket_note'])
        return True
    return False


def _maybe_ticket(conn, inc):
    if not conn.profile_tickets or _earlier_connection_ticket(conn, inc) \
            or _rem0te_ticket_integration_handles(conn, inc):
        return
    if inc.severity in ('info', 'low'):
        return
    try:
        with transaction.atomic():
            ticket = _create_ticket(conn, inc)
            inc.ticket_id, inc.ticket_note = ticket.pk, ''
            inc.save(update_fields=['ticket', 'ticket_note'])
            ticket_changed(ticket)
    except Exception as e:         # PSA not set up: the incident is kept, the reason shown
        inc.ticket_note = f'No ticket: {e}'[:200]
        inc.save(update_fields=['ticket_note'])


def _create_ticket(conn, inc):
    from psa.models import Ticket, TicketStatus
    from psa.routing import alert_policy as ap
    from psa.routing.models import AlertPolicySettings
    s = AlertPolicySettings.load()
    queue = ap._queue_for(None, s)
    status = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.order_by('sort_order').first()
    priority = ap._priority_for(None, {'critical': 'critical', 'high': 'critical'}.get(inc.severity, 'warning'))
    ttype = ap._type_for(None)
    if queue is None or status is None or priority is None or ttype is None:
        raise ap.NotReady('PSA has no ticket queue, status, priority or type yet (run psa_seed_defaults).')
    app = catalog.app_type_label(conn.remote_app_type)
    lines = [f'Opened for an incident reported by {app} ({conn.remote_display_name or conn.remote_app_type}).',
             '', f'Incident: {inc.incident_id}   Severity: {inc.severity or "—"}   Kind: {inc.kind or "—"}',
             f'Summary: {inc.summary or "—"}', '',
             'Informational: Clientst0r runs nothing on the source system because of this event. A later '
             '"resolved" from the source is added as a note and does not close this ticket.']
    ticket = Ticket(organization_id=inc.organization_id, subject=f'[{app}] {inc.summary or inc.kind}'[:300],
                    description='\n'.join(lines), queue=queue, priority=priority, status=status, ticket_type=ttype,
                    source='monitoring', visibility='staff', client_can_view=False,
                    tags=['alert', 'connected-application', peer_app(conn)],
                    custom_fields={'connect_profile_incident': {'incident_id': inc.incident_id,
                                                                'connection': str(conn.pk)}})
    ticket.save()
    return ticket


def _note(inc, body):
    if not inc.ticket_id:
        return
    try:
        from psa.models import Ticket
        from psa.routing.alert_policy import note
        t = Ticket.objects.select_related('status').filter(pk=inc.ticket_id).first()
        if t is not None and not t.status.is_terminal:
            note(t, body)
    except Exception:
        logger.warning('could not add a note to a connected-application ticket', exc_info=True)


# --- outbound ticket lifecycle -------------------------------------------------------------------

def _ticket_state(ticket) -> str:
    st = ticket.status
    slug = (getattr(st, 'slug', '') or '').lower()
    if st.is_terminal:
        return 'closed' if 'close' in slug or 'cancel' in slug else 'resolved'
    if ticket.assigned_to_id if hasattr(ticket, 'assigned_to_id') else False:
        return 'acknowledged'
    return 'open'


def _opnmgr_status(ticket) -> str:
    slug = (getattr(ticket.status, 'slug', '') or '').lower()
    for k in ('new', 'in_progress', 'waiting', 'resolved', 'closed'):
        if k.replace('_', '') in slug.replace('-', '').replace('_', ''):
            return k
    return 'resolved' if ticket.status.is_terminal else 'open'


def ticket_changed(ticket):
    """Queue the ticket lifecycle for every profile incident linked to it
    (normally one). Called from the ticket's post_save, inside its transaction."""
    from .models import Connection, ProfileIncident
    for inc in ProfileIncident.objects.select_for_update().filter(ticket_id=ticket.pk).select_related('connection'):
        conn = inc.connection
        if conn.state != Connection.ACTIVE or profile_id(conn) is None:
            continue
        grant = conn.tenant_grants.filter(organization_id=inc.organization_id, active=True).first()
        if grant is None or 'events:publish' not in (conn.outbound_scopes or []):
            continue
        out = [r['type'] for r in routes(conn, 'out')]
        state = _ticket_state(ticket)
        if peer_app(conn) == 'opnmgr':
            event_type, data = _opnmgr_event(inc, ticket, out)
        else:
            if TICKET_STATUS_OUT not in out or state == inc.ticket_state_sent:
                continue
            event_type = TICKET_STATUS_OUT
            data = {'schema': 'msp.ticket/1', 'revision': inc.ticket_revision + 1,
                    'observed_at': int(timezone.now().timestamp()), 'incident_id': inc.incident_id,
                    'ticket_id': str(ticket.pk), 'state': state}
        if event_type is None:
            continue
        errors = profile_catalog().validate_event_data(profile_id(conn), event_type, data)
        if errors:
            logger.warning('connect: ticket event for %s not sent: %s', conn.pk, errors[:3])
            continue
        from . import events
        events.enqueue(conn, event_type, data, grant=grant)
        inc.ticket_revision += 1
        inc.ticket_state_sent = state if peer_app(conn) != 'opnmgr' else data['ticket']['status']
        inc.save(update_fields=['ticket_revision', 'ticket_state_sent'])


def _opnmgr_event(inc, ticket, out):
    import re
    if not re.match(r'^inc-[0-9]{1,18}$', inc.incident_id):
        return None, None
    status = _opnmgr_status(ticket)
    if status == inc.ticket_state_sent:
        return None, None
    prev = inc.ticket_state_sent
    if not prev:
        event_type = 'clientst0r.ticket.created'
    elif status in ('resolved', 'closed'):
        event_type = 'clientst0r.ticket.resolved'
    elif prev in ('resolved', 'closed'):
        event_type = 'clientst0r.ticket.reopened'
    else:
        event_type = 'clientst0r.ticket.status_changed'
    if event_type not in out:
        return None, None
    created = int(ticket.created_at.timestamp())
    updated = int((getattr(ticket, 'updated_at', None) or timezone.now()).timestamp())
    tdata = {'number': str(getattr(ticket, 'ticket_number', '') or ticket.pk)[:32],
             'status': status, 'acknowledged': status not in ('new',), 'created_at': created,
             'updated_at': max(updated, created)}
    tdata['number'] = re.sub(r'[^A-Za-z0-9-]', '-', tdata['number'])[:32] or str(ticket.pk)
    if status in ('resolved', 'closed'):
        tdata['resolved_at'] = max(updated, created)
    return event_type, {'schema': 'clientst0r.ticket/1', 'incident_id': inc.incident_id,
                        'revision': inc.ticket_revision + 1, 'ticket': tdata}


def prune_receipts(now=None, keep_days=30) -> int:
    """Receipts are kept well past the delivery and replay window (7 days)."""
    from .models import SyncReceipt
    cutoff = int((now or timezone.now()).timestamp()) - keep_days * 86400
    return SyncReceipt.objects.filter(received_at__lt=cutoff).delete()[0]
