"""Re-keying stored inventory rows from SHA-1 to SHA-256 keys, in bounded batches
(audit 2026-12-15 item 2; formats and transition: inventory.fingerprints).

Every function works in batches of `batch` rows ordered by primary key; each
batch is its own short transaction (a long-held SQLite write lock blocks
sign-ins), with an optional pause between batches. All of them are idempotent:
a re-keyed row no longer has a legacy shape (or its `legacy_*` column is set)
and is skipped, so an interrupted run is resumed by running it again.

* rekey_observations: current observations whose stored SHA-1 fingerprint is
  reproduced exactly from the row's own columns get the SHA-256 fingerprint
  (the old one goes to `legacy_fingerprint`). A row that cannot be reproduced is
  left alone (counted as `pending_sync`): its source re-keys it on its next
  synchronization, when the writer has the original values. When a current row
  of the same fact already carries the SHA-256 key, the two are merged
  (fingerprints.merge_observation) instead — never a duplicate.
* rekey_matches: AdvisoryMatch rows with an `inv:` key whose linked observation
  reproduces it get the `inv2:` key (old key in `legacy_match_key`); when the
  new key already has a row, the people's decisions are carried onto it and
  the old row is retired (kept, not current).
* rollback: puts the kept SHA-1 keys back (refusing a row whose old key is
  taken by another current row) — run it before going back to a release that
  only knows SHA-1 keys.
* finalise: clears the kept SHA-1 keys; after it there is no rollback.
"""
from __future__ import annotations

import time

from django.db import transaction
from django.utils import timezone

from . import fingerprints as FPS

DEFAULT_BATCH = 500
MAX_BATCH = 5000


def _batch(batch):
    return max(1, min(int(batch or DEFAULT_BATCH), MAX_BATCH))


def _derivations(row):
    """(legacy, new) fingerprint pairs the writers produce from these stored values."""
    vendor, product, version = row['vendor_reported'] or '', row['product_reported'] or '', row['version_reported'] or ''
    out = []
    for parts in ((vendor, product), (product,), (product, row['edition_reported'] or '')):
        lfp, nfp = FPS.legacy_fingerprint(*parts), FPS.fingerprint(*parts)
        out.append((lfp, nfp))
        out.append((FPS.legacy_with_version(lfp, version), FPS.with_version(nfp, version)))
        lp, np_ = FPS.legacy_protection(lfp), FPS.protection(nfp)
        out.append((lp, np_))
        out.append((FPS.legacy_with_version(lp, version), FPS.with_version(np_, version)))
    return out


def new_fingerprint_for(row):
    """The SHA-256 fingerprint of a stored row, or None when its SHA-1 one is not reproduced exactly."""
    fp = row['fingerprint']
    for legacy, new in _derivations(row):
        if legacy == fp:
            return new
    return None


def _pause(sleep):
    if sleep:
        time.sleep(sleep)


def rekey_observations(*, batch=DEFAULT_BATCH, sleep=0.0, max_batches=0, dry_run=False, now=None):
    from ..models import InventoryObservation as IO
    now = now or timezone.now()
    batch = _batch(batch)
    out = {'scanned': 0, 'legacy': 0, 'rekeyed': 0, 'merged': 0, 'pending_sync': 0, 'batches': 0}
    cursor = 0
    cols = ('pk', 'organization_id', 'adapter_key', 'source_record_id', 'kind', 'fingerprint', 'vendor_reported',
            'product_reported', 'version_reported', 'edition_reported')
    while True:
        rows = list(IO.objects.filter(is_current=True, legacy_fingerprint__isnull=True, pk__gt=cursor)
                    .exclude(source_record_id='').order_by('pk').values(*cols)[:batch])
        if not rows:
            break
        cursor = rows[-1]['pk']
        out['scanned'] += len(rows)
        plan = []
        for r in rows:
            if not FPS.is_legacy(r['fingerprint']):
                continue
            out['legacy'] += 1
            new = new_fingerprint_for(r)
            if new is None:
                out['pending_sync'] += 1
            else:
                plan.append((r, new))
        if plan and not dry_run:
            with transaction.atomic():
                for r, new in plan:
                    twin = (IO.objects.filter(organization_id=r['organization_id'], adapter_key=r['adapter_key'],
                                              source_record_id=r['source_record_id'], kind=r['kind'],
                                              fingerprint=new, is_current=True)
                            .exclude(pk=r['pk']).values_list('pk', flat=True).first())
                    if twin is not None:
                        FPS.merge_observation(r['pk'], twin, now)
                        out['merged'] += 1
                        continue
                    n = (IO.objects.filter(pk=r['pk'], fingerprint=r['fingerprint'], is_current=True)
                         .update(fingerprint=new, legacy_fingerprint=r['fingerprint'], updated_at=now))
                    out['rekeyed'] += n
        elif plan:
            out['rekeyed'] += len(plan)
        out['batches'] += 1
        if max_batches and out['batches'] >= max_batches:
            out['stopped_early'] = True
            break
        _pause(sleep)
    return out


def rekey_matches(*, batch=DEFAULT_BATCH, sleep=0.0, max_batches=0, dry_run=False, now=None):
    from django.db.models import Prefetch

    from ..models import AdvisoryMatch, InventoryObservation as IO
    now = now or timezone.now()
    batch = _batch(batch)
    out = {'scanned': 0, 'rekeyed': 0, 'merged': 0, 'unresolved': 0, 'batches': 0}
    cursor = 0
    obs_qs = IO.objects.only('pk', 'adapter_key', 'source_record_id', 'kind', 'fingerprint', 'legacy_fingerprint')
    while True:
        rows = list(AdvisoryMatch.objects.filter(match_key__startswith=FPS.LEGACY_MATCH_PREFIX,
                                                 legacy_match_key__isnull=True, pk__gt=cursor)
                    .order_by('pk').prefetch_related(Prefetch('inventory_observations', queryset=obs_qs))[:batch])
        if not rows:
            break
        cursor = rows[-1].pk
        out['scanned'] += len(rows)
        plan = []
        for m in rows:
            if not FPS.LEGACY_MATCH_SHAPE.match(m.match_key):
                continue
            new = None
            for o in m.inventory_observations.all():
                cands = FPS.match_key_candidates(o.adapter_key, o.source_record_id or '', o.kind, o.fingerprint,
                                                 o.legacy_fingerprint, o.pk)
                if m.match_key in cands:
                    new = FPS.match_key(o.adapter_key, o.source_record_id or '', o.kind, o.fingerprint or o.pk)
                    break
            if new is None:
                out['unresolved'] += 1
            else:
                plan.append((m, new))
        if plan and not dry_run:
            with transaction.atomic():
                through = AdvisoryMatch.inventory_observations.through
                for m, new in plan:
                    twin = AdvisoryMatch.objects.filter(organization_id=m.organization_id, threat_id=m.threat_id,
                                                        match_key=new).exclude(pk=m.pk).first()
                    if twin is not None:
                        if FPS.carry_match_decisions(m, twin):
                            twin.save()
                        obs = [o.pk for o in m.inventory_observations.all()]
                        through.objects.bulk_create([through(advisorymatch_id=twin.pk, inventoryobservation_id=o)
                                                     for o in obs], ignore_conflicts=True)
                        AdvisoryMatch.objects.filter(pk=m.pk).update(is_current=False, last_correlated_at=now)
                        out['merged'] += 1
                        continue
                    out['rekeyed'] += (AdvisoryMatch.objects.filter(pk=m.pk, match_key=m.match_key)
                                       .update(match_key=new, legacy_match_key=m.match_key))
        elif plan:
            out['rekeyed'] += len(plan)
        out['batches'] += 1
        if max_batches and out['batches'] >= max_batches:
            out['stopped_early'] = True
            break
        _pause(sleep)
    if out['rekeyed'] or out['merged']:
        from .. import ti_cache
        ti_cache.bump('correlation')
    return out


def rollback(*, batch=DEFAULT_BATCH, sleep=0.0, dry_run=False, now=None):
    """Restores the kept SHA-1 keys. Returns counts; `conflicts` rows are left
    as they are because a current row already holds their old key."""
    from ..models import AdvisoryMatch, InventoryObservation as IO
    now = now or timezone.now()
    batch = _batch(batch)
    out = {'observations': 0, 'matches': 0, 'conflicts': 0}
    cursor = 0
    while True:
        rows = list(IO.objects.filter(legacy_fingerprint__isnull=False, pk__gt=cursor).order_by('pk')
                    .values('pk', 'organization_id', 'adapter_key', 'source_record_id', 'kind', 'fingerprint',
                            'legacy_fingerprint', 'is_current')[:batch])
        if not rows:
            break
        cursor = rows[-1]['pk']
        with transaction.atomic():
            for r in rows:
                if r['is_current'] and IO.objects.filter(
                        organization_id=r['organization_id'], adapter_key=r['adapter_key'],
                        source_record_id=r['source_record_id'], kind=r['kind'], fingerprint=r['legacy_fingerprint'],
                        is_current=True).exclude(pk=r['pk']).exists():
                    out['conflicts'] += 1
                    continue
                if not dry_run:
                    IO.objects.filter(pk=r['pk'], fingerprint=r['fingerprint']).update(
                        fingerprint=r['legacy_fingerprint'], legacy_fingerprint=None, updated_at=now)
                out['observations'] += 1
        _pause(sleep)
    cursor = 0
    while True:
        rows = list(AdvisoryMatch.objects.filter(legacy_match_key__isnull=False, pk__gt=cursor).order_by('pk')
                    .values('pk', 'organization_id', 'threat_id', 'match_key', 'legacy_match_key')[:batch])
        if not rows:
            break
        cursor = rows[-1]['pk']
        with transaction.atomic():
            for r in rows:
                if AdvisoryMatch.objects.filter(organization_id=r['organization_id'], threat_id=r['threat_id'],
                                                match_key=r['legacy_match_key']).exclude(pk=r['pk']).exists():
                    out['conflicts'] += 1
                    continue
                if not dry_run:
                    AdvisoryMatch.objects.filter(pk=r['pk'], match_key=r['match_key']).update(
                        match_key=r['legacy_match_key'], legacy_match_key=None)
                out['matches'] += 1
        _pause(sleep)
    return out


def status():
    """Counts of the transition (no values)."""
    from ..models import AdvisoryMatch, InventoryObservation as IO
    legacy_current = sum(1 for fp in IO.objects.filter(is_current=True, legacy_fingerprint__isnull=True)
                         .exclude(source_record_id='').values_list('fingerprint', flat=True).iterator(chunk_size=2000)
                         if FPS.is_legacy(fp))
    return {
        'observations_legacy_current': legacy_current,
        'observations_rollback_kept': IO.objects.filter(legacy_fingerprint__isnull=False).count(),
        'matches_legacy': AdvisoryMatch.objects.filter(match_key__startswith=FPS.LEGACY_MATCH_PREFIX,
                                                       legacy_match_key__isnull=True, is_current=True).count(),
        'matches_rollback_kept': AdvisoryMatch.objects.filter(legacy_match_key__isnull=False).count(),
    }


def finalise(*, batch=DEFAULT_BATCH, sleep=0.0, force=False):
    """Clears the kept SHA-1 keys (no rollback afterwards). Refused while current
    rows still carry a legacy key, unless `force`."""
    from ..models import AdvisoryMatch, InventoryObservation as IO
    st = status()
    if not force and (st['observations_legacy_current'] or st['matches_legacy']):
        raise ValueError(f'{st["observations_legacy_current"]} observation(s) and {st["matches_legacy"]} match(es) '
                         'still carry a SHA-1 key; let their sources synchronize (or pass --force)')
    batch = _batch(batch)
    out = {'observations': 0, 'matches': 0}
    for model, col, key in ((IO, 'legacy_fingerprint', 'observations'), (AdvisoryMatch, 'legacy_match_key', 'matches')):
        while True:
            pks = list(model.objects.filter(**{f'{col}__isnull': False}).order_by('pk').values_list('pk', flat=True)[:batch])
            if not pks:
                break
            with transaction.atomic():
                out[key] += model.objects.filter(pk__in=pks).update(**{col: None})
            _pause(sleep)
    return out
