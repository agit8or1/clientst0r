"""PREPARED, NOT OFFERED: crypto-inventory/1 over Agit8or Connect (158.12).

Clientst0r's side of a contract for applications that already know a
customer's devices. ``OFFERED`` is empty, so ``handles`` is False on every
connection until the other application supports the contract, a release offers
it and both sides agreed on it. The connection itself (identity, signature,
replay protection, repeated deliveries, retries, dead letters) is `connect/`.

Who decides what:
- the customer comes from the connection's own grant, never from the message;
- a device is an asset only after an administrator linked it (connect/sync_review.py);
- every record passes `ingest.store`, which checks the authorization right then;
- the application owns its evidence, Clientst0r owns policies, findings and
  their state. "Done" is noted and never closes a finding: evidence does that.
Nothing received here is ever sent on to another application.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from agit8or_connect import catalog as sdk_catalog
from agit8or_connect.canonical import canonical_json, sha256_hex
from agit8or_connect.errors import ConnectError

from . import findings, importing, policies, switches
from .ingest import Fact, store
from .models import Observation, PeerRequest, PeerState

CONTRACT = 'crypto-inventory'
OFFERED: frozenset = frozenset()
FILE = Path(__file__).resolve().parent / 'contracts' / 'crypto_inventory_1.json'
RECORDS = frozenset({'crypto.inventory.snapshot', 'crypto.inventory.delta', 'crypto.evidence.update',
                     'crypto.verification.evidence'})


@lru_cache(maxsize=1)
def types() -> dict:
    return json.loads(FILE.read_text())['types']


def offered(conn) -> bool:
    return CONTRACT in OFFERED and (conn.negotiated_extensions or {}).get(CONTRACT) == 1


def handles(conn, event_type) -> bool:
    spec = types().get(event_type)
    return bool(spec) and spec['direction'] != 'out' and offered(conn) and 'events:publish' in (conn.inbound_scopes or [])


def validate(event_type, data) -> dict:
    """The declared members only, checked against the schema. Key material refuses the whole message."""
    schema = types()[event_type]['schema']
    cleaned = sdk_catalog.strip_unknown(schema, data, {})
    if sdk_catalog.schema_errors(schema, cleaned, {}) or importing.SECRET_VALUE.search(canonical_json(cleaned).encode()):
        raise ConnectError('invalid_request', 'invalid data')
    return cleaned


# --- receiving ---------------------------------------------------------------------

@dataclass(frozen=True)
class _Message:
    conn: object
    peer: PeerState
    data: dict

    @property
    def when(self):
        return datetime.fromtimestamp(self.data['observed_at'], tz=UTC)


def _assets(conn, organization_id):
    """{device id: asset} of the links an administrator confirmed."""
    from connect.models import ProfileState
    rows = ProfileState.objects.filter(
        connection=conn, organization_id=organization_id, link_status=ProfileState.LINK_CONFIRMED,
        asset__organization_id=organization_id).select_related('asset')
    return {row.subject_id: row.asset for row in rows}


def _records(message):
    known, facts, unknown = _assets(message.conn, message.peer.organization_id), [], 0
    for row in message.data['records']:
        asset = known.get(row.get('device_id'))
        if row.get('device_id') and asset is None:
            unknown += 1
            continue
        facts.append(Fact(
            category=row['category'], algorithm=row['algorithm'], purpose=row.get('purpose', 'unknown'), state=row['state'],
            confidence=row.get('confidence', 'medium'), asset=asset, source_record=row['record_id'],
            observed_at=datetime.fromtimestamp(row['observed_at'], tz=UTC),
            **{key: row.get(key, '') for key in ('component', 'component_version', 'vendor', 'protocol', 'protocol_version')}))
    ref = str(message.conn.pk)
    out = store(message.peer.organization, facts, source='connect', source_ref=ref)
    gone = message.data.get('removed') or []
    if gone:
        # Not known any more is not the same as solved: the evidence is out of date from now on.
        Observation.objects.filter(source='connect', source_ref=ref, source_record__in=gone, fresh_until__gt=timezone.now(),
                                   record__organization_id=message.peer.organization_id).update(fresh_until=timezone.now())
    refused = sum(out.refused.values())
    message.peer.last_result = (f'New: {out.created}, changed: {out.updated}, the same: {out.unchanged}, refused: {refused}, '
                                f'devices not linked: {unknown}, gone: {len(gone)}')
    return 'applied'


def _capabilities(message):
    data = message.data
    message.peer.categories, message.peer.collector = data['categories'], data.get('collector', '')
    message.peer.can_remediate = data.get('can_remediate', False)
    return 'applied'


def _collection(message):
    message.peer.collection, message.peer.collected_at = message.data['state'], message.when
    message.peer.message = message.data.get('message', '')
    return 'applied'


def _health(message):
    message.peer.health, message.peer.message = message.data['state'], message.data.get('message', '')
    return 'applied'


def _revoked(message):
    message.peer.revoked_at, message.peer.message = timezone.now(), message.data.get('reason', '')
    return 'revoked'


def _request_of(message):
    try:
        row = message.peer.requests.select_related('finding').filter(uid=message.data['request_id']).first()
    except ValidationError:
        row = None
    if row is None:
        raise ConnectError('invalid_request', 'unknown request', 404)
    return row


def _remediation(message):
    row = _request_of(message)
    before, row.state, row.message = row.state, message.data['state'], message.data.get('message', '')
    row.save(update_fields=['state', 'message', 'updated_at'])
    findings.log(row.finding, 'connected_app', before, row.state, row.message)
    return 'applied'


def _verification(message):
    row = _request_of(message)
    outcome = _records(message)
    findings.log(row.finding, 'evidence', note='New evidence after a requested change. The next assessment decides.')
    return outcome


HANDLERS = {'crypto.capabilities': _capabilities, 'crypto.collection.status': _collection, 'crypto.integration.health': _health,
            'crypto.authorization.revoked': _revoked, 'crypto.remediation.status': _remediation,
            'crypto.verification.evidence': _verification, 'crypto.inventory.snapshot': _records,
            'crypto.inventory.delta': _records, 'crypto.evidence.update': _records}


def _refusal(peer, event_type):
    if not switches.feature_enabled('integrations_enabled') or not switches.scope_enabled(peer.organization_id):
        return 'switched off here'
    if peer.paused or peer.revoked_at:
        return 'paused here'
    if event_type in RECORDS and not switches.feature_enabled('collection_enabled'):
        return 'collection is switched off'
    return ''


def apply(conn, grant, event_type, data) -> str:
    """applied | unchanged | stale | conflict | revoked. The caller holds the transaction."""
    peer, _new = PeerState.objects.get_or_create(connection=conn, organization=grant.organization)
    peer = PeerState.objects.select_for_update().select_related('organization').get(pk=peer.pk)
    refusal = _refusal(peer, event_type)
    if refusal:
        raise ConnectError('tenant_not_granted', refusal, 403)
    stream = event_type if event_type not in RECORDS else 'records'
    if event_type in ('crypto.remediation.status', 'crypto.verification.evidence'):
        stream = f'{event_type}:{data["request_id"]}'
    digest, (revision, last) = sha256_hex(canonical_json(data)), peer.revisions.get(stream, [0, ''])
    if data['revision'] <= revision:
        return 'stale' if data['revision'] < revision else 'unchanged' if digest == last else 'conflict'
    outcome = HANDLERS[event_type](_Message(conn, peer, data))
    peer.revisions = {**peer.revisions, stream: [data['revision'], digest]}
    peer.received_at = timezone.now()
    peer.save()
    return outcome


def receive(conn, env, eid) -> tuple:
    """(status, body) of a signature-checked event. Called by connect.events."""
    from agit8or_connect.tenants import authorize
    from connect import audit_log
    from connect import store as connections
    from connect.models import Connection, InboundEvent, TenantGrant
    found = authorize(connections.tenant_resolver, str(conn.pk), env.get('tenant', ''), 'events:publish', conn.inbound_scopes).local_tenant
    data = validate(env['type'], env.get('data'))
    try:
        with transaction.atomic():
            locked = Connection.objects.select_for_update().get(pk=conn.pk)
            grant = TenantGrant.objects.select_for_update().filter(pk=found.pk, active=True).first()
            if locked.state != Connection.ACTIVE or grant is None or 'events:publish' not in (grant.scopes or []):
                raise ConnectError('tenant_not_granted', 'the customer is no longer granted', 403)
            InboundEvent.objects.create(connection=locked, event_id=eid, event_type=env['type'], tenant_grant=grant,
                                        correlation_id=str(env.get('correlation_id') or '')[:128],
                                        data={'contract': CONTRACT, 'revision': data['revision'], 'records': len(data.get('records', []))})
            outcome = apply(locked, grant, env['type'], data)
    except IntegrityError:
        return 200, {'status': 'duplicate', 'id': eid}
    audit_log.record('event.received', outcome, connection=conn, app=conn.remote_installation_id, tenant=grant.remote_tenant_id,
                     scopes=['events:publish'], detail={'type': env['type'], 'event': eid, 'outcome': outcome})
    return 200, {'status': 'accepted', 'id': eid, 'outcome': outcome}


# --- sending: references and requests, never records or rules -------------------------

def _send(peer, event_type, **data):
    from connect import events
    from connect.models import TenantGrant
    grant = TenantGrant.objects.filter(connection=peer.connection, organization=peer.organization, active=True).first()
    # A stop must reach the other side even while the customer is paused here.
    refusal = '' if event_type == 'crypto.authorization.revoked' else _refusal(peer, event_type)
    if grant is None or refusal or not offered(peer.connection):
        raise ValidationError('This application does not take part for this customer.')
    now = timezone.now()
    body = {'schema': f'{event_type}/1', 'revision': int(now.timestamp() * 1000), 'observed_at': int(now.timestamp()), **data}
    return events.enqueue(peer.connection, event_type, validate(event_type, body), grant=grant)


def _devices(peer, finding):
    wanted = set(finding.impacts.filter(cleared_at=None).exclude(record__asset=None).values_list('record__asset_id', flat=True))
    return sorted(device for device, asset in _assets(peer.connection, peer.organization_id).items() if asset.pk in wanted)[:500]


def send_policy(peer):
    profile = policies.profile_for(peer.organization)
    return _send(peer, 'crypto.policy.reference', policy=profile.key, version=profile.version, title=profile.title)


def send_finding(peer, finding):
    return _send(peer, 'crypto.finding.reference', finding_id=str(finding.number), title=finding.title, level=finding.level,
                 state=finding.status, device_ids=_devices(peer, finding))


def send_exception(peer, exception):
    until = datetime.combine(exception.expires_on, datetime.min.time(), tzinfo=UTC)
    return _send(peer, 'crypto.exception.reference', finding_id=str(exception.finding.number), state=exception.status,
                 until=int(until.timestamp()))


def ask_for_change(peer, finding, user):
    """A request for people on the other side; the application decides and authorizes itself."""
    if finding.organization_id != peer.organization_id or not peer.can_remediate:
        raise ValidationError('This application can\'t take this request.')
    if not finding.is_open or finding.peer_requests.filter(peer=peer).exclude(state__in=('declined', 'failed', 'done')).exists():
        raise ValidationError('The finding is closed, or a request is already on its way.')
    with transaction.atomic():
        row = PeerRequest.objects.create(finding=finding, peer=peer, created_by=user)
        _send(peer, 'crypto.remediation.request', request_id=str(row.uid), finding_id=str(finding.number), title=finding.title,
              advice=str((finding.explanation or {}).get('action', ''))[:1000], device_ids=_devices(peer, finding))
        findings.log(finding, 'connected_app', after='sent', actor=user)
    return row


# --- people ------------------------------------------------------------------------

def pause(peer, on, user):
    """Stops this application for the customer at once, or lets it in again."""
    peer.paused, peer.updated_by = on, user
    if not on:
        peer.revoked_at = None
    peer.save(update_fields=['paused', 'updated_by', 'revoked_at'])
    if on and offered(peer.connection):
        _send(peer, 'crypto.authorization.revoked', reason='Paused by an administrator')


def rows(organization):
    """Connected applications of a customer: [(connection, state or None, offered)]."""
    from connect.models import Connection, TenantGrant
    known = {row.connection_id: row for row in PeerState.objects.filter(organization=organization)}
    found = TenantGrant.objects.filter(organization=organization, active=True, connection__state=Connection.ACTIVE)
    return [{'connection': grant.connection, 'peer': known.get(grant.connection_id), 'offered': offered(grant.connection)}
            for grant in found.select_related('connection')]


def helpers(finding):
    """Applications that can be asked to plan this change."""
    if not OFFERED or not finding.is_open:
        return []
    return [row['peer'] for row in rows(finding.organization) if row['offered'] and row['peer'] and row['peer'].can_remediate]
