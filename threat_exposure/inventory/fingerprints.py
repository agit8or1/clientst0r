"""Inventory fingerprints and inventory match keys: SHA-256, with a re-keying path
for rows written with the earlier SHA-1 keys (audit 2026-12-15 item 2).

What the keys are
-----------------
* ``InventoryObservation.fingerprint`` identifies one fact inside its source
  record. The writer (inventory.writer.apply) upserts on (customer, writer,
  source record, kind, fingerprint) and the partial unique constraint
  ``te_invobs_current_unique`` allows one *current* row per key. Hash-derived
  shapes:

  ========================  =========================  ==============================
  derivation                legacy (SHA-1, <= v3.17.906) current (SHA-256)
  ========================  =========================  ==============================
  vendor + name             20 hex                     32 hex
  + version (same product   11 hex ':' 8 hex           20 hex ':' 12 hex
  twice on one record)
  protection (file import)  'prot:' 15 hex             'prot:' 24 hex
  protection + version      'prot:' 6 hex ':' 8 hex    'prot:' 15 hex ':' 12 hex
  ========================  =========================  ==============================

  Fixed fingerprints ('os', 'hardware', 'app', 'asset:<pk>', 'kb:<id>', SDK
  text keys) are not hashes and never change.
* ``AdvisoryMatch.match_key`` of an inventory item (ti_impact) is a digest of
  (writer, source record, kind, fingerprint): legacy ``inv:`` + 32 hex of
  SHA-1, now ``inv2:`` + 40 hex of SHA-256. AdvisoryMatch is unique on
  (customer, threat, match_key); manual status, dismissal, the finding link
  and first-seen date live on that row.

Neither key is a security boundary (they are lookup keys inside one customer's
rows), but SHA-1 is retired everywhere. Nothing needs the old hash except
finding rows written before the change, so ``legacy_*`` below computes it with
``usedforsecurity=False`` for exactly that, and goes away when the re-keying is
finalised.

Transition (no duplicates, nothing lost)
----------------------------------------
1. Schema 0022 adds two nullable columns (``InventoryObservation.legacy_fingerprint``,
   ``AdvisoryMatch.legacy_match_key``): ALTER TABLE ADD COLUMN, no table copy, no
   data change, so the migration is instant on SQLite.
2. Self-healing on use: the writer gets both keys of every fact (``Item.fingerprint``,
   ``Item.legacy_fingerprint``). A current row found only under the legacy key is
   re-keyed in place (same row: associations, matches, verification and history
   stay); a duplicate pair is merged (``merge_observation``). ti_impact does the
   same for AdvisoryMatch rows (``match_key_candidates``).
3. ``manage.py threat_intel_inventory_rekey`` re-keys stored rows in bounded,
   separately committed batches without waiting for the next synchronization:
   only rows whose legacy fingerprint is reproduced exactly from the stored
   columns are changed (never a guess); the rest are re-keyed by the next run of
   their source. Idempotent and resumable: re-keyed rows are no longer in a
   legacy shape and are skipped, so an interrupted run is simply started again.
4. Rollback: the old key stays in ``legacy_*`` until ``--finalise``;
   ``--rollback`` puts it back (see the command's help and docs/threat_intel).
"""
from __future__ import annotations

import hashlib
import re

NEW_LEN = 32           # hex characters of a plain SHA-256 fingerprint
LEGACY_LEN = 20
MATCH_PREFIX = 'inv2:'
LEGACY_MATCH_PREFIX = 'inv:'

LEGACY_SHAPE = re.compile(r'^(?:[0-9a-f]{20}|[0-9a-f]{11}:[0-9a-f]{8}|prot:[0-9a-f]{15}|prot:[0-9a-f]{6}:[0-9a-f]{8})\Z')
NEW_SHAPE = re.compile(r'^(?:[0-9a-f]{32}|[0-9a-f]{20}:[0-9a-f]{12}|prot:[0-9a-f]{24}|prot:[0-9a-f]{15}:[0-9a-f]{12})\Z')
LEGACY_MATCH_SHAPE = re.compile(r'^inv:[0-9a-f]{32}\Z')


def _raw(parts):
    from ..catalog import normalize as N
    return '|'.join(N.norm(str(p or '')) for p in parts).encode('utf-8')


def fingerprint(*parts) -> str:
    """A stable short key of a fact inside its source record (SHA-256)."""
    return hashlib.sha256(_raw(parts)).hexdigest()[:NEW_LEN]


def legacy_fingerprint(*parts) -> str:
    """The SHA-1 key rows were written with before the change. Only used to find
    those rows again (never for anything security-related); removed with the
    transition."""
    return hashlib.sha1(_raw(parts), usedforsecurity=False).hexdigest()[:LEGACY_LEN]


def with_version(fp: str, version) -> str:
    """`fp` (current format) for a second install of the same product on one record."""
    return f'{fp[:20]}:{fingerprint(version)[:12]}'


def legacy_with_version(fp: str, version) -> str:
    return f'{fp[:11]}:{legacy_fingerprint(version)[:8]}'


def protection(fp: str) -> str:
    return f'prot:{fp[:24]}'


def legacy_protection(fp: str) -> str:
    return f'prot:{fp[:15]}'


def is_legacy(fp) -> bool:
    return bool(fp) and bool(LEGACY_SHAPE.match(fp))


# --- AdvisoryMatch keys of inventory observations ----------------------------------------------------------

def _match_raw(adapter_key, record, kind, fp_or_pk):
    return f'{adapter_key}|{record}|{kind}|{fp_or_pk}'.encode()


def match_key(adapter_key, record, kind, fp_or_pk) -> str:
    return MATCH_PREFIX + hashlib.sha256(_match_raw(adapter_key, record, kind, fp_or_pk)).hexdigest()[:40]


def legacy_match_key(adapter_key, record, kind, fp_or_pk) -> str:
    """The SHA-1 match key of rows written before the change (lookup only)."""
    return LEGACY_MATCH_PREFIX + hashlib.sha1(_match_raw(adapter_key, record, kind, fp_or_pk),
                                              usedforsecurity=False).hexdigest()[:32]


def match_key_candidates(adapter_key, record, kind, fp, legacy_fp, pk) -> tuple:
    """Earlier keys the same observation may have been matched under: the
    SHA-1 key of its current or legacy fingerprint, and the SHA-256 key of its
    legacy fingerprint (a match written between the code change and the
    observation's re-keying)."""
    out = []
    for f in (legacy_fp, fp or pk):
        if f:
            out.append(legacy_match_key(adapter_key, record, kind, f))
    if legacy_fp:
        out.append(match_key(adapter_key, record, kind, legacy_fp))
    return tuple(dict.fromkeys(out))


# --- merging a duplicate pair ----------------------------------------------------------------------------------

VERIFICATION_RANK = {'technician_verified': 0, 'conflicting': 1}


def merge_observation(legacy_pk, keep_pk, now):
    """Fold the current legacy-keyed row `legacy_pk` into the current row
    `keep_pk` of the same fact: match links and gap references move to `keep_pk`,
    a technician verification is kept, and the legacy row is superseded (not
    current, `superseded_by` = `keep_pk`) — never deleted. Call inside a
    transaction."""
    from ..models import AdvisoryMatch, InventoryObservation as IO
    from ..models.gaps import VerificationTask
    old = IO.objects.filter(pk=legacy_pk).values('verification', 'verified_by_id', 'verified_at').first()
    keep = IO.objects.filter(pk=keep_pk).values('verification').first()
    if old is None or keep is None:
        return
    if VERIFICATION_RANK.get(old['verification'], 9) < VERIFICATION_RANK.get(keep['verification'], 9):
        IO.objects.filter(pk=keep_pk).update(verification=old['verification'], verified_by_id=old['verified_by_id'],
                                             verified_at=old['verified_at'], updated_at=now)
    through = AdvisoryMatch.inventory_observations.through
    linked = list(through.objects.filter(inventoryobservation_id=legacy_pk).values_list('advisorymatch_id', flat=True))
    if linked:
        through.objects.bulk_create([through(advisorymatch_id=m, inventoryobservation_id=keep_pk) for m in linked],
                                    ignore_conflicts=True)
        through.objects.filter(inventoryobservation_id=legacy_pk).delete()
    VerificationTask.objects.filter(inventory_observation_id=legacy_pk).update(inventory_observation_id=keep_pk)
    from django.contrib.contenttypes.models import ContentType
    VerificationTask.objects.filter(target_content_type=ContentType.objects.get_for_model(IO),
                                    target_object_id=legacy_pk).update(target_object_id=keep_pk)
    IO.objects.filter(pk=legacy_pk).update(is_current=False, superseded_by_id=keep_pk, updated_at=now)


MANUAL_FIELDS = ('manual_status', 'manual_note', 'manual_version', 'manual_by_id', 'manual_at')
DISMISS_FIELDS = ('dismissed_at', 'dismissed_by_id', 'dismissed_reason')


def carry_match_decisions(src, dst) -> bool:
    """Copy the people's decisions of AdvisoryMatch `src` onto `dst` where `dst`
    has none (manual status, dismissal, finding, first seen). Returns whether
    `dst` changed (the caller saves it)."""
    changed = False
    if src.manual_status and not dst.manual_status:
        for f in MANUAL_FIELDS:
            setattr(dst, f, getattr(src, f))
        changed = True
    if src.dismissed_at and not dst.dismissed_at:
        for f in DISMISS_FIELDS:
            setattr(dst, f, getattr(src, f))
        changed = True
    if src.finding_id and not dst.finding_id:
        dst.finding_id = src.finding_id
        changed = True
    if src.first_seen_at and dst.first_seen_at and src.first_seen_at < dst.first_seen_at:
        dst.first_seen_at = src.first_seen_at
        changed = True
    return changed
