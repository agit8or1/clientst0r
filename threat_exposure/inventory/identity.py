"""119.5 Asset consolidation across sources (spec 7).

`consolidate(org_id, records, now)` groups one customer's source records (a
documented asset, an RMM device, a device management device) into
`AssetIdentity` rows and keeps one `AssetIdentityLink` per source record, so
several sources reporting the same machine read as one asset without losing
any source's evidence.

Records join only on strong keys:

* an explicit link stored by an integration (RMM device -> asset, MDM device
  -> asset or RMM device) when both ends belong to the same customer;
* the same serial number (placeholder serials such as "To be filled by
  O.E.M." are ignored), hardware UUID, MAC address (multicast, all-zero and
  locally administered addresses ignored) or Intune device id.

Never on IP address or host name, and never across customers (every input is
one customer's; a link to another customer's record is dropped). Two
documented assets in one group mark the identity "needs review" instead of
silently merging them. Identities keep their id across runs (the group
reuses the identity most of its records were linked to); an identity left
with no source record is retired, never deleted.

Batched: two reads, a fixed number of bulk writes per call.
"""
from __future__ import annotations

import re

from django.db import transaction
from django.utils import timezone

JUNK_SERIALS = frozenset({
    'TOBEFILLEDBYOEM', 'TOBEFILLEDBYOEM.', 'DEFAULTSTRING', 'SYSTEMSERIALNUMBER', 'CHASSISSERIALNUMBER', 'NONE',
    'NA', 'N/A', 'NULL', 'UNKNOWN', 'NOTSPECIFIED', 'NOTAVAILABLE', 'INVALID', 'OEM', '0123456789', '123456789',
    '1234567890', 'SERIAL', 'NOTAPPLICABLE', 'VMWARE', 'XXXXXXXX',
})
_HEX = re.compile(r'[^0-9a-f]')


def norm_serial(value):
    s = re.sub(r'[\s\-_:.]', '', str(value or '')).upper()
    if len(s) < 4 or s in JUNK_SERIALS or len(set(s)) == 1:
        return ''
    return s[:120]


def norm_mac(value):
    m = _HEX.sub('', str(value or '').lower())
    if len(m) != 12 or len(set(m)) == 1:
        return ''
    first = int(m[:2], 16)
    if first & 0b01 or first & 0b10:     # multicast or locally administered (randomised, virtual)
        return ''
    return m


def norm_uuid(value):
    u = _HEX.sub('', str(value or '').lower())
    if len(u) != 32 or len(set(u)) == 1:
        return ''
    return u


def record(adapter, record_id, *, label='', serial='', macs=(), uuid='', rmm_id='', mdm_id='', intune_id='',
           asset_id=None, links=(), last_seen=None, source_content_type_id=None, source_object_id=None):
    """One source record for `consolidate`. `links`: (adapter, record id) of
    records the source itself says are the same machine (same customer)."""
    return {'adapter': adapter, 'record_id': record_id, 'label': str(label or '')[:200],
            'serial': norm_serial(serial), 'macs': sorted({m for m in (norm_mac(x) for x in macs) if m}),
            'uuid': norm_uuid(uuid), 'rmm_id': str(rmm_id or '')[:100], 'mdm_id': str(mdm_id or '')[:100],
            'intune_id': str(intune_id or '')[:100], 'asset_id': asset_id, 'links': list(links),
            'last_seen': last_seen, 'ct': source_content_type_id, 'oid': source_object_id}


class _UF:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def group(records):
    """Lists of records that describe one machine (strong keys only)."""
    keys = {(r['adapter'], r['record_id']): r for r in records}
    uf = _UF()
    seen = {}
    for key, r in keys.items():
        uf.find(key)
        for other in r['links']:
            if tuple(other) in keys:            # the other end is this customer's record
                uf.union(key, tuple(other))
        strong = [('serial', r['serial'])] if r['serial'] else []
        strong += [('mac', m) for m in r['macs']]
        if r['uuid']:
            strong.append(('uuid', r['uuid']))
        if r['intune_id']:
            strong.append(('intune', r['intune_id']))
        for s in strong:
            if s in seen:
                uf.union(key, seen[s])
            else:
                seen[s] = key
    groups = {}
    for key in keys:
        groups.setdefault(uf.find(key), []).append(keys[key])
    return list(groups.values())


def _matched_on(members):
    out = set()
    serials = [m['serial'] for m in members if m['serial']]
    if len(serials) != len(set(serials)):
        out.add('serial')
    macs = [x for m in members for x in m['macs']]
    if len(macs) != len(set(macs)):
        out.add('mac')
    if any(m['links'] for m in members) and len(members) > 1:
        out.add('integration link')
    if len([m for m in members if m['intune_id']]) > 1:
        out.add('intune id')
    return sorted(out)


ADAPTER_ORDER = {'asset': 0, 'rmm': 1, 'mdm': 2}


def consolidate(org_id, records, now=None):
    """Write the identities of one customer. Returns {(adapter, record id): identity id}."""
    from ..models import AssetIdentity, AssetIdentityLink
    now = now or timezone.now()
    groups = group(records)
    links = {(lk['adapter_key'], lk['source_record_id']): lk for lk in AssetIdentityLink.objects.filter(
        organization_id=org_id).values('pk', 'adapter_key', 'source_record_id', 'identity_id', 'is_active')}
    identities = {i.pk: i for i in AssetIdentity.objects.filter(organization_id=org_id)}
    claimed, plan = set(), []
    for members in sorted(groups, key=lambda g: min((m['adapter'], m['record_id']) for m in g)):
        votes = {}
        for m in members:
            lk = links.get((m['adapter'], m['record_id']))
            if lk and lk['identity_id'] in identities and lk['identity_id'] not in claimed:
                votes[lk['identity_id']] = votes.get(lk['identity_id'], 0) + 1
        ident_id = min(votes, key=lambda k: (-votes[k], k)) if votes else None
        if ident_id is not None:
            claimed.add(ident_id)
        plan.append((members, ident_id))

    retired = [i for pk, i in identities.items() if pk not in claimed]
    create, update = [], []
    for members, ident_id in plan:
        members = sorted(members, key=lambda m: (ADAPTER_ORDER.get(m['adapter'], 9), m['record_id']))
        assets = sorted({m['asset_id'] for m in members if m['adapter'] == 'asset' and m['asset_id']})
        obj = identities[ident_id] if ident_id is not None else AssetIdentity(organization_id=org_id)
        obj.display_name = next((m['label'] for m in members if m['label']), members[0]['record_id'])[:200]
        obj.primary_asset_id = assets[0] if assets else None
        obj.serial_number = next((m['serial'] for m in members if m['serial']), '')
        obj.hardware_uuid = next((m['uuid'] for m in members if m['uuid']), '')
        obj.mac_addresses = sorted({x for m in members for x in m['macs']})[:20]
        obj.rmm_device_ids = sorted({m['rmm_id'] for m in members if m['rmm_id']})[:20]
        obj.mdm_device_ids = sorted({m['mdm_id'] for m in members if m['mdm_id']})[:20]
        obj.intune_device_id = next((m['intune_id'] for m in members if m['intune_id']), '')
        obj.status = 'needs_review' if len(assets) > 1 else 'active'
        seen_at = [m['last_seen'] for m in members if m['last_seen']]
        obj.last_seen_at = max(seen_at) if seen_at else None
        obj.updated_at = now
        (update if obj.pk else create).append(obj)
        obj._members = members

    fields = ['display_name', 'primary_asset', 'serial_number', 'hardware_uuid', 'mac_addresses', 'rmm_device_ids',
              'mdm_device_ids', 'intune_device_id', 'status', 'last_seen_at', 'updated_at']
    with transaction.atomic():
        if retired:
            AssetIdentity.objects.filter(pk__in=[i.pk for i in retired]).update(
                status='retired', primary_asset=None, updated_at=now)
        if update:
            # Free primary assets first, so two identities never hold one asset during the update.
            AssetIdentity.objects.filter(pk__in=[o.pk for o in update]).update(primary_asset=None)
            AssetIdentity.objects.bulk_update(update, fields, batch_size=500)
        if create:
            AssetIdentity.objects.bulk_create(create, batch_size=500)
        out, link_create, link_update = {}, [], []
        for obj in create + update:
            matched = _matched_on(obj._members)
            for m in obj._members:
                key = (m['adapter'], m['record_id'])
                out[key] = obj.pk
                lk = links.pop(key, None)
                row = AssetIdentityLink(organization_id=org_id, identity_id=obj.pk, adapter_key=m['adapter'],
                                        source_record_id=m['record_id'], source_content_type_id=m['ct'],
                                        source_object_id=m['oid'], matched_on=matched,
                                        confidence=90 if matched else 50, is_active=True,
                                        last_seen_at=m['last_seen'], updated_at=now)
                if lk is None:
                    link_create.append(row)
                else:
                    row.pk = lk['pk']
                    link_update.append(row)
        if link_update:
            AssetIdentityLink.objects.bulk_update(
                link_update, ['identity', 'source_content_type', 'source_object_id', 'matched_on', 'confidence',
                              'is_active', 'last_seen_at', 'updated_at'], batch_size=500)
        if link_create:
            AssetIdentityLink.objects.bulk_create(link_create, batch_size=500)
        gone = [lk['pk'] for lk in links.values() if lk['is_active']]
        if gone:
            AssetIdentityLink.objects.filter(pk__in=gone).update(is_active=False, updated_at=now)
    return out
