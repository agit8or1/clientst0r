"""119.5 Sources that disagree about a version (spec 7).

When two sources (writer and connection) report the same catalog product on the same consolidated
asset with versions that cannot both be true (neither equal nor one a less
precise form of the other, compared under the product's version scheme),
both observations are kept, marked `conflicting` and explained, and one
open `VerificationTask` (rule `inventory_version_conflict`) asks a
technician to check the device. A technician-verified observation settles
its group: no task is opened for it, the other rows stay marked. Only fresh
current rows take part: a stale source next to a fresh one is shown as
stale, not as a conflict. When the sources agree again the rows return to
unverified and the task is closed with the reason.

Five queries per customer whatever the inventory size.
"""
from __future__ import annotations

from django.db.models import Q
from django.utils import timezone

RULE = 'inventory_version_conflict'
KINDS = ('os', 'software', 'firmware')


def agree(a, b, scheme='generic', vendor_scheme=''):
    from ..catalog import versions as V
    if a.strip().lower() == b.strip().lower():
        return True
    pa, pb = V.parse(a, scheme, vendor_scheme), V.parse(b, scheme, vendor_scheme)
    if pa is None or pb is None:
        return False
    if V._compare_parsed(pa, pb) == 0:
        return True
    return bool(V._prefix(pa, pb) or V._prefix(pb, pa))


def find(org_id, now=None, index=None):
    """[(identity id, product id, [rows])] of the customer's open conflicts."""
    from ..catalog import resolver
    from ..models import InventoryObservation as IO
    now = now or timezone.now()
    idx = index or resolver.get_index()
    rows = (IO.objects.filter(organization_id=org_id, is_current=True, product__isnull=False,
                              asset_identity__isnull=False, kind__in=KINDS)
            .filter(Q(fresh_until__isnull=True) | Q(fresh_until__gt=now)).exclude(normalized_version='')
            .order_by('asset_identity_id', 'product_id', 'adapter_key', 'pk')
            .values('pk', 'asset_identity_id', 'asset_identity__display_name', 'product_id', 'adapter_key',
                    'source_content_type_id', 'source_object_id',
                    'normalized_version', 'source_label', 'observed_at', 'verification', 'product_reported'))
    groups = {}
    for r in rows:
        groups.setdefault((r['asset_identity_id'], r['product_id']), []).append(r)
    out = []
    for (ident, pid), members in groups.items():
        per_source = {}
        for r in members:
            # One source = one writer and connection (two RMM connections are two sources).
            src = (r['adapter_key'], r['source_content_type_id'] or 0, r['source_object_id'] or 0)
            per_source.setdefault(src, set()).add(r['normalized_version'])
        if len(per_source) < 2:
            continue
        p = idx.products.get(pid)
        scheme = getattr(p, 'version_scheme', 'generic') or 'generic'
        vendor_scheme = getattr(p, 'vendor_scheme', '') or ''
        keys = sorted(per_source)
        disjoint = any(
            not any(agree(x, y, scheme, vendor_scheme) for x in per_source[a] for y in per_source[b])
            for i, a in enumerate(keys) for b in keys[i + 1:])
        if disjoint:
            out.append((ident, pid, members))
    return out


def _title(members, idx):
    p = idx.products.get(members[0]['product_id'])
    name = getattr(p, 'name', '') or members[0]['product_reported']
    return f'Sources disagree on the {name} version on {members[0]["asset_identity__display_name"]}'[:200]


def detect(org_id, now=None, index=None):
    """Mark conflicting rows, open / close verification tasks. Returns counts."""
    from django.contrib.contenttypes.models import ContentType

    from ..catalog import resolver
    from ..models import AssetIdentity, InventoryObservation as IO, VerificationTask
    now = now or timezone.now()
    idx = index or resolver.get_index()
    found = find(org_id, now, idx)
    conflicting = {r['pk'] for _i, _p, members in found for r in members if r['verification'] != 'technician_verified'}
    IO.objects.filter(organization_id=org_id, verification='conflicting').exclude(pk__in=conflicting).update(
        verification='unverified')
    if conflicting:
        IO.objects.filter(pk__in=conflicting).exclude(verification='technician_verified').update(
            verification='conflicting')
    ct = ContentType.objects.get_for_model(AssetIdentity).pk
    open_tasks = {(t.target_object_id, t.title): t for t in VerificationTask.objects.filter(
        organization_id=org_id, rule_key=RULE, status__in=('open', 'in_progress'))}
    create = []
    wanted = set()
    for ident, _pid, members in found:
        if any(r['verification'] == 'technician_verified' for r in members):
            continue
        title = _title(members, idx)
        wanted.add((ident, title))
        if (ident, title) in open_tasks:
            continue
        lines = [f'- {r["source_label"] or r["adapter_key"]}: version {r["normalized_version"]} '
                 f'(observed {r["observed_at"]:%Y-%m-%d})' for r in members]
        create.append(VerificationTask(
            organization_id=org_id, rule_key=RULE, title=title, target_content_type_id=ct, target_object_id=ident,
            inventory_observation_id=members[0]['pk'],
            detail='The sources below report different versions of the same product on this asset. Both '
                   'observations are kept; check the device and verify the correct one.\n' + '\n'.join(lines)))
    if create:
        VerificationTask.objects.bulk_create(create)
    stale = [t.pk for key, t in open_tasks.items() if key not in wanted]
    if stale:
        VerificationTask.objects.filter(pk__in=stale).update(
            status='done', resolved_at=now, updated_at=now,
            result='Closed automatically: the sources agree again, or a technician verified one observation.')
    return {'conflicts': len(found), 'opened': len(create), 'closed': len(stale)}
