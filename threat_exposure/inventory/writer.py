"""119.5 The single writer of `InventoryObservation` rows.

`apply(org_id, adapter_key, items, ...)` takes every fact one writer read for
one customer and makes the stored current rows say the same, in batches:

* each item is resolved through the 119.3 catalog (`resolver.resolve_many`,
  one in-memory index; no query per row). Only a deterministic catalog match
  sets `product` (`match_basis='exact'`); a fuzzy suggestion or an ambiguous
  name leaves the product empty, lowers the confidence and goes to the review
  queue (`review.record_unmatched`). Fuzzy matches never confirm (audit B7).
* rows are keyed by (customer, writer, source record, kind, fingerprint) —
  SHA-256 fingerprints (inventory.fingerprints); a current row still keyed by
  the fact's earlier SHA-1 fingerprint (`Item.legacy_fingerprint`) is re-keyed
  in place, or merged when both exist, never duplicated. A new
  key appends a row. Changed values append a row and supersede the old one
  (`is_current=False`, `superseded_by`); history is never deleted. Unchanged
  values only refresh the freshness and link fields in place.
* a current row whose fact the source no longer reports is retired (not
  current, kept). Rows of a held connection (disconnected or failing) are
  never retired: they stay as evidence and are marked stale now
  (`fresh_until` clamped), so a disconnected source never erases history and
  never reads as current (spec 7).
* every value is truncated to its column and redacted (control characters
  removed, credential-like text masked).

Query count per call: one read of the current rows, one stamp query of the
catalog index (cached), and a fixed number of bulk statements per 500 rows,
whatever the number of facts (`test_ti_inventory.WriterTests`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.utils import timezone

CHUNK = 500
UNMATCHED_CONFIDENCE_CAP = 40   # presence is known, the product is not identified
_CTRL = re.compile(r'[\x00-\x1f\x7f]+')

# Values that make a different fact (a change appends a row and supersedes the old one).
FACT_FIELDS = ('product_id', 'edition_id', 'vendor_reported', 'product_reported', 'version_reported',
               'normalized_version', 'edition_reported', 'build', 'match_basis')
# Values refreshed in place.
LINK_FIELDS = ('asset_id', 'external_service_id', 'asset_identity_id', 'rmm_device_id', 'mdm_device_id',
               'subject_label', 'source_label', 'evidence_reference', 'source_content_type_id', 'source_object_id',
               'source', 'observed_at', 'last_sync_at', 'fresh_until', 'confidence')
LIMITS = {'vendor_reported': 200, 'product_reported': 300, 'version_reported': 120, 'normalized_version': 120,
          'edition_reported': 120, 'build': 120, 'subject_label': 200, 'source_label': 200,
          'evidence_reference': 500, 'rmm_device_id': 100, 'mdm_device_id': 100, 'source_record_id': 200,
          'fingerprint': 64}


def clean(text, limit):
    """`text` as one line, credential-like assignments masked, truncated."""
    from ..http import redact
    text = ' '.join(_CTRL.sub(' ', str(text or '')).split())
    if not text:
        return ''
    if '=' in text or ':' in text:
        text = redact(text)
    return text[:limit]


def fingerprint(*parts):
    """A stable short key of a fact inside its source record (SHA-256; see
    inventory.fingerprints for the formats and the transition)."""
    from . import fingerprints
    return fingerprints.fingerprint(*parts)


def legacy_fingerprint(*parts):
    """The SHA-1 key the same parts were written under before; lookup only."""
    from . import fingerprints
    return fingerprints.legacy_fingerprint(*parts)


@dataclass
class Item:
    """One fact a writer read: `product` (`version`) of `kind` is present on
    the asset / service / device named by the link fields."""
    organization_id: int
    kind: str
    source_record_id: str
    fingerprint: str
    vendor: str = ''
    product: str = ''
    version: str = ''
    edition: str = ''
    build: str = ''
    asset_id: int | None = None
    external_service_id: int | None = None
    identity_key: tuple | None = None    # (link adapter, record id) in the identity map
    rmm_device_id: str = ''
    mdm_device_id: str = ''
    subject_label: str = ''
    source: str = 'integration'
    observed_at: datetime | None = None
    last_sync_at: datetime | None = None
    fresh_until: datetime | None = None
    confidence: int = 70
    evidence_reference: str = ''
    source_content_type_id: int | None = None
    source_object_id: int | None = None
    source_label: str = ''
    legacy_fingerprint: str = ''   # the SHA-1 key of the same fact, while rows may still carry it


def _values(item, match, identity_map, now):
    """Column values of `item` (cleaned) with the catalog resolution."""
    deterministic = match is not None and match.deterministic
    basis = 'exact' if deterministic else ((match.basis if match.basis in ('fuzzy', 'ambiguous') else 'unmatched')
                                           if match is not None else 'unmatched')
    version_used = (match.version if match is not None else '') or item.version
    conf = max(0, min(100, int(item.confidence)))
    if not deterministic:
        conf = min(conf, UNMATCHED_CONFIDENCE_CAP)
    vals = {
        'product_id': match.product.pk if deterministic else None,
        'edition_id': match.edition.pk if deterministic and match.edition is not None else None,
        'vendor_reported': item.vendor, 'product_reported': item.product, 'version_reported': item.version,
        'normalized_version': version_used, 'edition_reported': item.edition, 'build': item.build,
        'match_basis': basis,
        'asset_id': item.asset_id, 'external_service_id': item.external_service_id,
        'asset_identity_id': identity_map.get(item.identity_key) if item.identity_key else None,
        'rmm_device_id': item.rmm_device_id, 'mdm_device_id': item.mdm_device_id,
        'subject_label': item.subject_label, 'source_label': item.source_label,
        'evidence_reference': item.evidence_reference, 'source_content_type_id': item.source_content_type_id,
        'source_object_id': item.source_object_id, 'source': item.source,
        'observed_at': item.observed_at or now, 'last_sync_at': item.last_sync_at, 'fresh_until': item.fresh_until,
        'confidence': conf,
    }
    for k, limit in LIMITS.items():
        if k in vals:
            vals[k] = clean(vals[k], limit)
    return vals


def apply(org_id, adapter_key, items, *, now=None, hold_connections=(), index=None, identity_map=None,
          record_unmatched=True):
    """Make the current rows of (`org_id`, `adapter_key`) match `items`.

    `hold_connections`: (content type id, object id) of source connections
    that are disconnected or failing: their rows are kept (never retired) and
    marked stale now. Returns the counts."""
    from ..catalog import resolver, review
    from ..models import InventoryObservation as IO
    now = now or timezone.now()
    identity_map = identity_map or {}
    hold = {(ct, oid) for ct, oid in hold_connections}
    summary = {'facts': len(items), 'created': 0, 'superseded': 0, 'refreshed': 0, 'unchanged': 0, 'retired': 0,
               'held': 0, 'unmatched': 0}
    idx = index or resolver.get_index()
    by_key = {}
    legacy_of = {}
    for it in items:
        if it.organization_id != org_id:   # never mix customers
            raise ValueError('an inventory item of another customer was passed to the writer')
        key = (clean(it.source_record_id, 200), it.kind, clean(it.fingerprint, 64))
        by_key[key] = it                    # the same fact twice: the last wins
        lfp = clean(it.legacy_fingerprint, 64)
        if lfp and lfp != key[2]:
            legacy_of[key] = (key[0], key[1], lfp)
    matches = resolver.resolve_many([(it.vendor, it.product, it.version) for it in by_key.values()], index=idx)
    wanted = {key: _values(it, m, identity_map, now) for (key, it), m in zip(by_key.items(), matches)}
    match_for = dict(zip(by_key, matches))

    fields = ('pk', 'source_record_id', 'kind', 'fingerprint', 'verification') + FACT_FIELDS + LINK_FIELDS
    existing = {}
    for row in (IO.objects.filter(organization_id=org_id, adapter_key=adapter_key, is_current=True)
                .exclude(source_record_id='').values(*fields).iterator(chunk_size=2000)):
        existing[(row['source_record_id'], row['kind'], row['fingerprint'])] = row

    # SHA-1 -> SHA-256 transition: a fact found only under its legacy key keeps its row (re-keyed in place);
    # when both keys have a current row, the legacy one is merged into the other.
    rekey, merge = [], []
    for key, lkey in legacy_of.items():
        if lkey not in existing or lkey in wanted:
            continue
        if key in existing:
            merge.append((existing.pop(lkey)['pk'], existing[key]['pk']))
        else:
            row = existing.pop(lkey)
            existing[key] = row
            rekey.append(IO(pk=row['pk'], fingerprint=key[2], legacy_fingerprint=lkey[2]))
            row['fingerprint'] = key[2]

    create, refresh, supersede_old, retire = [], [], [], []
    for key, vals in wanted.items():
        old = existing.pop(key, None)
        if old is not None and by_key[key].observed_at is None:
            vals['observed_at'] = old['observed_at']     # no source timestamp: keep the first observation time
        if old is not None and all(old[f] == vals[f] for f in FACT_FIELDS):
            if any(old[f] != vals[f] for f in LINK_FIELDS):
                refresh.append(IO(pk=old['pk'], **{f: vals[f] for f in LINK_FIELDS}))
            else:
                summary['unchanged'] += 1
            continue
        obj = IO(organization_id=org_id, adapter_key=adapter_key, source_record_id=key[0], kind=key[1],
                 fingerprint=key[2], is_current=True, **vals)
        create.append(obj)
        if old is not None:
            supersede_old.append((old['pk'], obj))
    held_pks = []
    for row in existing.values():           # facts the source no longer reports
        if (row['source_content_type_id'], row['source_object_id']) in hold:
            if row['fresh_until'] is None or row['fresh_until'] > now:
                held_pks.append(row['pk'])
            summary['held'] += 1
        else:
            retire.append(row['pk'])

    with transaction.atomic():
        if rekey or merge:
            from . import fingerprints
            for pk, keep in merge:
                fingerprints.merge_observation(pk, keep, now)
            if rekey:
                IO.objects.bulk_update(rekey, ['fingerprint', 'legacy_fingerprint'], batch_size=CHUNK)
        old_pks = [pk for pk, _o in supersede_old] + retire
        for i in range(0, len(old_pks), CHUNK):
            IO.objects.filter(pk__in=old_pks[i:i + CHUNK]).update(is_current=False, updated_at=now)
        for i in range(0, len(held_pks), CHUNK):
            IO.objects.filter(pk__in=held_pks[i:i + CHUNK]).update(fresh_until=now, updated_at=now)
        if create:
            IO.objects.bulk_create(create, batch_size=CHUNK)
            if any(o.pk is None for o in create):   # pragma: no cover - backends without RETURNING
                ids = {(r.source_record_id, r.kind, r.fingerprint): r.pk for r in IO.objects.filter(
                    organization_id=org_id, adapter_key=adapter_key, is_current=True).only(
                    'pk', 'source_record_id', 'kind', 'fingerprint')}
                for o in create:
                    o.pk = ids.get((o.source_record_id, o.kind, o.fingerprint))
        if supersede_old:
            IO.objects.bulk_update([IO(pk=pk, superseded_by_id=new.pk) for pk, new in supersede_old],
                                   ['superseded_by'], batch_size=CHUNK)
        if refresh:
            IO.objects.bulk_update(refresh, list(LINK_FIELDS), batch_size=CHUNK)
    summary['created'] = len(create) - len(supersede_old)
    summary['superseded'] = len(supersede_old)
    summary['refreshed'] = len(refresh)
    summary['retired'] = len(retire)
    summary['rekeyed'] = len(rekey)
    summary['merged'] = len(merge)

    unmatched = [{'vendor': o.vendor_reported, 'product': o.product_reported, 'kind': o.kind,
                  'source': adapter_key, 'organization_id': org_id,
                  'match': match_for.get((o.source_record_id, o.kind, o.fingerprint))}
                 for o in create if o.product_id is None and o.product_reported]
    summary['unmatched'] = len(unmatched)
    if unmatched and record_unmatched:
        # Only facts that are new or changed in this run, so a steady inventory
        # does not inflate the queue's occurrence counts on every run.
        review.record_unmatched(unmatched, now=now)
    return summary
