"""PREPARED, NOT ADVERTISED: receiving msp-company/1, msp-site/1 and msp-contact/1 (roadmap 79.75).

The contracts are proposals (docs/agit8or-connect/proposals/MSP_CONTRACTS.md and
the draft schemas beside it); they are not in the pinned catalog (0.4.0) and
Clientst0r does not advertise them. ``OFFERED`` is empty, so ``handles`` is
False on every connection: a connection can only use a contract after it
exists upstream, ``OFFERED`` lists it, discovery advertises it and the other
installation negotiated it. Nothing here changes PIN.json or the catalog.

What is ready (and unit-tested against the draft schemas):

- validation against the draft schema (unknown members dropped, then the
  remaining data checked with the SDK's own validator);
- the customer from the connection's own tenant grant only; the snapshot's
  ``company_id`` must be a company already linked through customer-directory/1
  to that same customer (a snapshot never creates or chooses a company);
- ``msp.contact.snapshot`` additionally needs ``contacts:read`` on the
  customer's grant (personal business contact data);
- revision order per record (stale and unchanged are no-ops, an equal revision
  with different data is a conflict);
- sites and contacts start ``pending``: nothing is created until an
  administrator links the record to an existing one of the same customer or
  creates it (``confirm_record``);
- field-level source authority: each field is kept by Clientst0r ('hub', the
  default) or by the other application ('peer'); a value is taken only when
  the authority allows it and the local value was not edited since the last
  synchronization; anything else becomes a field conflict for review
  (connect/sync_review.py). An absent field is unknown and never clears a
  value; ``status`` is shown, never applied (nothing is deactivated, merged
  or deleted).
"""
from __future__ import annotations

import functools
import json
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from agit8or_connect import catalog as sdk_catalog
from agit8or_connect.canonical import canonical_json, sha256_hex
from agit8or_connect.errors import ConnectError

from . import audit_log, store

SCHEMA_DIR = Path(settings.BASE_DIR) / 'docs' / 'agit8or-connect' / 'proposals' / 'schemas'
# event type -> (extension, record kind, draft schema file)
TYPES = {
    'msp.company.snapshot': ('msp-company', 'company', 'msp.company-1.schema.json'),
    'msp.site.snapshot': ('msp-site', 'site', 'msp.site-1.schema.json'),
    'msp.contact.snapshot': ('msp-contact', 'contact', 'msp.contact-1.schema.json'),
}
TYPE_BY_KIND = {kind: etype for etype, (_, kind, _) in TYPES.items()}
# Extensions Clientst0r implements AND advertises. Empty until the contracts
# exist upstream and a release turns them on: nothing is negotiated before.
OFFERED: frozenset = frozenset()
CONTACTS_SCOPE = 'contacts:read'
DEFAULT_AUTHORITY = 'hub'


# --- negotiation and validation ------------------------------------------------------------------

def negotiated(conn, extension) -> bool:
    return extension in OFFERED and (conn.negotiated_extensions or {}).get(extension) == 1


def handles(conn, event_type) -> bool:
    spec = TYPES.get(event_type)
    return bool(spec) and negotiated(conn, spec[0]) and 'events:publish' in (conn.inbound_scopes or [])


def _strip_annotations(node):
    """The drafts carry ``x-classification`` notes the SDK validator refuses
    as unknown keywords; they describe data, they do not constrain it."""
    if isinstance(node, dict):
        return {k: _strip_annotations(v) for k, v in node.items() if not k.startswith('x-') or k == 'x-note'}
    if isinstance(node, list):
        return [_strip_annotations(v) for v in node]
    return node


@functools.cache
def draft_schema(kind) -> dict:
    name = TYPES[TYPE_BY_KIND[kind]][2]
    return _strip_annotations(json.loads((SCHEMA_DIR / name).read_text()))


def validate(kind, data) -> tuple:
    """(cleaned data, errors): unknown members dropped, the rest checked."""
    schema = draft_schema(kind)
    cleaned = sdk_catalog.strip_unknown(schema, data, {})
    return cleaned, sdk_catalog.schema_errors(schema, cleaned, {})


def payload_hash(data) -> str:
    return sha256_hex(canonical_json(data))


# --- field maps: (key, value in the snapshot, local value, write it) ------------------------------

def _addr(part):
    return lambda d: (d.get('address') or {}).get(part)


def _attr(name):
    return (lambda o: getattr(o, name) or '',
            lambda o, v: (setattr(o, name, v), [name])[1])


def _first_website(d):
    sites = d.get('websites') or []
    return sites[0] if sites else None


def _contact_name_get(o):
    return f'{o.first_name} {o.last_name}'.strip()


def _contact_name_set(o, v):
    first, _, last = str(v).strip().rpartition(' ')
    o.first_name, o.last_name = (first, last) if first else (last, '')
    o.first_name, o.last_name = o.first_name[:100], o.last_name[:100]
    return ['first_name', 'last_name']


_ADDRESS = [('address.line1', _addr('line1'), 'street_address'), ('address.line2', _addr('line2'), 'street_address_2'),
            ('address.city', _addr('city'), 'city'), ('address.region', _addr('region'), 'state'),
            ('address.postal_code', _addr('postal_code'), 'postal_code'), ('address.country', _addr('country'),
                                                                            'country')]
FIELDS = {
    'company': [('name', lambda d: d.get('name'), 'name'), ('legal_name', lambda d: d.get('legal_name'), 'legal_name'),
                ('phone', lambda d: d.get('phone'), 'phone'), ('email', lambda d: d.get('email'), 'email'),
                ('website', _first_website, 'website')] + _ADDRESS,
    'site': [('name', lambda d: d.get('name'), 'name'), ('phone', lambda d: d.get('phone'), 'phone')] + _ADDRESS,
    'contact': [('display_name', lambda d: d.get('display_name'), None),
                ('job_title', lambda d: d.get('job_title'), 'title'),
                ('business_email', lambda d: d.get('business_email'), 'email'),
                ('business_phone', lambda d: d.get('business_phone'), 'phone')],
}


def _accessors(kind, attr):
    if kind == 'contact' and attr is None:
        return _contact_name_get, _contact_name_set
    return _attr(attr)


def _spec(kind, key):
    for k, extract, attr in FIELDS[kind]:
        if k == key:
            return extract, _accessors(kind, attr)
    return None


# --- local records -------------------------------------------------------------------------------

def _model(kind):
    if kind == 'company':
        from core.models import Organization
        return Organization
    if kind == 'site':
        from locations.models import Location
        return Location
    from assets.models import Contact
    return Contact


def local_record(link):
    """The linked Organization / Location / Contact, only inside the link's customer."""
    if link.local_id is None:
        return None
    model = _model(link.kind)
    if link.kind == 'company':
        return model.objects.filter(pk=link.organization_id).first() if link.local_id == link.organization_id \
            else None
    return model.objects.filter(pk=link.local_id, organization_id=link.organization_id).first()


def authority(link, key) -> str:
    chosen = (link.field_authority or {}).get(key)
    if chosen in ('hub', 'peer'):
        return chosen
    if link.kind == 'company' and key == 'name':
        from .models import CustomerLink
        cl = CustomerLink.objects.filter(connection_id=link.connection_id, remote_id=link.remote_id).first()
        return cl.name_authority if cl else DEFAULT_AUTHORITY
    return DEFAULT_AUTHORITY


def decide(auth, incoming, local, previous) -> str:
    """same | unchanged (the other side did not change it since the last
    synchronization or decision) | apply | conflict."""
    if incoming == local:
        return 'same'
    if previous is not None and incoming == previous:
        return 'unchanged'
    return 'apply' if _may_take(auth, local, previous) else 'conflict'


def _may_take(auth, local, previous) -> bool:
    never_synced_and_empty = previous is None and not local
    if auth == 'peer':
        return local == previous or never_synced_and_empty
    return never_synced_and_empty


def _name_taken(kind, obj, value) -> bool:
    if kind != 'company':
        return False
    from core.models import Organization
    return Organization.objects.filter(name=value).exclude(pk=obj.pk).exists()


def _field_conflict(link, key, local, incoming):
    from .models import SyncConflict
    open_row = SyncConflict.objects.filter(record_link=link, field=key, resolved_at__isnull=True).first()
    if open_row is not None:
        open_row.peer_value, open_row.local_value, open_row.revision = incoming, local, link.revision
        open_row.save(update_fields=['peer_value', 'local_value', 'revision'])
        return open_row
    return SyncConflict.objects.create(
        connection_id=link.connection_id, organization_id=link.organization_id, kind=SyncConflict.KIND_FIELD,
        subject_key=sha256_hex(canonical_json(['msp', str(link.connection_id), link.kind, link.remote_id])),
        event_key='', event_type=TYPE_BY_KIND[link.kind], revision=link.revision,
        schema=f'msp.{link.kind}/1', subject_id=link.remote_id, field=key, local_value=local,
        peer_value=incoming, record_link=link)


def _one_field(link, obj, key, attr, incoming, synced, out) -> list:
    get, put = _accessors(link.kind, attr)
    local = get(obj)
    verdict = decide(authority(link, key), incoming, local, synced.get(key))
    if verdict == 'apply' and _name_taken(link.kind, obj, incoming):
        verdict = 'conflict'
    if verdict in ('same', 'apply'):
        synced[key] = incoming
    if verdict == 'apply':
        out['applied'].append(key)
        return put(obj, incoming)
    if verdict == 'conflict':
        _field_conflict(link, key, local, incoming)
        out['conflicts'].append(key)
    return []


def apply_fields(link, data) -> dict:
    """Apply what the authority allows; returns {'applied': [...], 'conflicts': [...]}."""
    obj = local_record(link)
    out = {'applied': [], 'conflicts': []}
    if obj is None:
        return out
    synced, dirty = dict(link.synced_values or {}), set()
    for key, extract, attr in FIELDS[link.kind]:
        incoming = extract(data)
        if incoming is not None:           # absent = unknown, never "empty"
            dirty.update(_one_field(link, obj, key, attr, incoming, synced, out))
    if dirty:
        obj.save(update_fields=sorted(dirty))
    link.synced_values = synced
    link.save(update_fields=['synced_values'])
    return out


# --- receiving -----------------------------------------------------------------------------------

def _company_org(conn, company_id):
    from .models import CustomerLink
    return CustomerLink.objects.filter(connection=conn, remote_id=company_id).values_list(
        'organization_id', flat=True).first()


def _record_link(conn, org_id, kind, data):
    from .models import MspRecordLink
    remote = str(data[f'{kind}_id'])
    defaults = {'organization_id': org_id}
    if kind == 'company':
        defaults.update(state=MspRecordLink.LINKED, local_id=org_id, linked_at=timezone.now())
    link, _ = MspRecordLink.objects.select_for_update().get_or_create(connection=conn, kind=kind, remote_id=remote,
                                                                      defaults=defaults)
    if link.organization_id != org_id:
        raise ConnectError('tenant_not_granted', 'the record belongs to another customer', 403)
    return link


def _revision_conflict(link, data, digest, etype):
    from .models import SyncConflict
    SyncConflict.objects.create(
        connection_id=link.connection_id, organization_id=link.organization_id,
        subject_key=sha256_hex(canonical_json(['msp', str(link.connection_id), link.kind, link.remote_id])),
        event_key='', event_type=etype, revision=data['revision'], schema=data['schema'],
        subject_id=link.remote_id, payload_hash=digest, peer_data=data, record_link=link)


def apply_snapshot(conn, grant, kind, data) -> str:
    """applied | pending | stale | unchanged | conflict. Caller holds the transaction."""
    from .models import MspRecordLink
    org_id = grant.organization_id
    if _company_org(conn, str(data['company_id'])) != org_id:
        raise ConnectError('tenant_not_granted', 'the company is not linked to this customer', 403)
    link = _record_link(conn, org_id, kind, data)
    digest, rev = payload_hash(data), data['revision']
    if rev < link.revision:
        return 'stale'
    if rev == link.revision:
        if digest == link.snapshot_hash:
            return 'unchanged'
        _revision_conflict(link, data, digest, TYPE_BY_KIND[kind])
        return 'conflict'
    link.snapshot, link.snapshot_hash, link.revision = data, digest, rev
    link.observed_at = datetime.fromtimestamp(data['observed_at'], tz=UTC)
    link.received_at = timezone.now()
    link.save(update_fields=['snapshot', 'snapshot_hash', 'revision', 'observed_at', 'received_at'])
    if link.state != MspRecordLink.LINKED:
        return 'pending'
    apply_fields(link, data)
    return 'applied'


def _grant_for(conn, env, kind):
    from agit8or_connect.tenants import authorize
    grant = authorize(store.tenant_resolver, str(conn.pk), env.get('tenant', ''), 'events:publish',
                      conn.inbound_scopes).local_tenant
    if kind == 'contact' and CONTACTS_SCOPE not in (grant.scopes or []):
        raise ConnectError('tenant_not_granted', 'contacts:read is not granted for this customer', 403)
    return grant


def receive(conn, env, eid) -> tuple:
    """(status, body) for a verified event of a negotiated contract."""
    from .models import Connection, InboundEvent, TenantGrant
    _, kind, _ = TYPES[env['type']]
    grant = _grant_for(conn, env, kind)
    data, errors = validate(kind, env.get('data'))
    if errors:
        raise ConnectError('invalid_request', 'invalid snapshot')
    try:
        with transaction.atomic():
            locked = Connection.objects.select_for_update().get(pk=conn.pk)
            g = TenantGrant.objects.select_for_update().filter(pk=grant.pk, active=True).first()
            if locked.state != Connection.ACTIVE or g is None or 'events:publish' not in (g.scopes or []):
                raise ConnectError('tenant_not_granted', 'the customer is no longer granted', 403)
            InboundEvent.objects.create(connection=locked, event_id=eid, event_type=env['type'], tenant_grant=g,
                                        correlation_id=str(env.get('correlation_id') or '')[:128],
                                        data={'contract': kind, 'revision': data['revision']})
            outcome = apply_snapshot(locked, g, kind, data)
    except IntegrityError:
        return 200, {'status': 'duplicate', 'id': eid}
    audit_log.record('event.received', outcome, connection=conn, app=conn.remote_installation_id,
                     tenant=grant.remote_tenant_id, scopes=['events:publish'],
                     detail={'type': env['type'], 'event': eid, 'outcome': outcome})
    Connection.objects.filter(pk=conn.pk).update(last_success_at=timezone.now())
    return 200, {'status': 'accepted', 'id': eid, 'outcome': outcome}


# --- administrator decisions (sync_review.resolve and the future review screen) ------------------

def keep_local(conflict):
    """The other application's value is acknowledged: it is not taken now and
    the same value is not raised again."""
    link = conflict.record_link
    if link is None or not conflict.field:
        return
    synced = dict(link.synced_values or {})
    synced[conflict.field] = conflict.peer_value
    link.synced_values = synced
    link.save(update_fields=['synced_values'])


def accept_peer(conflict, user):
    from .sync_review import Refused
    link = conflict.record_link
    if link is None:
        raise Refused('no_data', 'This conflict has no synchronized record.')
    if not conflict.field:
        raise Refused('no_data', 'A revision conflict of a synchronized record is resolved by the next revision; '
                                 'keep local or dismiss it.')
    obj, spec = local_record(link), _spec(link.kind, conflict.field)
    if obj is None or spec is None:
        raise Refused('no_data', 'The local record no longer exists.')
    _, (_, put) = spec
    if _name_taken(link.kind, obj, conflict.peer_value):
        raise Refused('name_taken', 'Another customer already has that name.')
    obj.save(update_fields=put(obj, conflict.peer_value))
    keep_local(conflict)


def _create_local(link):
    snap = link.snapshot or {}
    addr = snap.get('address') or {}
    if link.kind == 'site':
        from locations.models import Location
        return Location.objects.create(organization_id=link.organization_id, name=snap.get('name', '')[:255],
                                       street_address=addr.get('line1', ''), city=addr.get('city', ''),
                                       postal_code=addr.get('postal_code', ''), country=addr.get('country', ''),
                                       state=addr.get('region', ''))
    from assets.models import Contact
    obj = Contact(organization_id=link.organization_id)
    _contact_name_set(obj, snap.get('display_name', ''))
    obj.save()
    return obj


def confirm_record(link_pk, user, *, local_id=None, create=False):
    """Link a pending site or contact to an existing record of the SAME
    customer, or create it from the latest snapshot; then apply the fields."""
    from .models import MspRecordLink
    from .sync_review import Refused
    with transaction.atomic():
        link = MspRecordLink.objects.select_for_update().filter(pk=link_pk).exclude(kind='company').first()
        if link is None:
            raise Refused('not_found', 'No such synchronized record.')
        if create:
            obj = _create_local(link)
        else:
            obj = _model(link.kind).objects.filter(pk=local_id, organization_id=link.organization_id).first()
            if obj is None:
                raise Refused('not_found', 'No such record for this customer.')
        link.local_id, link.state = obj.pk, MspRecordLink.LINKED
        link.linked_by, link.linked_at, link.synced_values = user, timezone.now(), {}
        link.save(update_fields=['local_id', 'state', 'linked_by', 'linked_at', 'synced_values'])
        out = apply_fields(link, link.snapshot or {}) if link.snapshot else {'applied': [], 'conflicts': []}
        audit_log.record('msp_record.linked', 'created' if create else 'linked', connection=link.connection,
                         user=user, detail={'link': link.pk, 'kind': link.kind, 'organization_id': link.organization_id,
                                            'local_id': obj.pk})
    return link, out
