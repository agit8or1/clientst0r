# Inventory keys: SHA-1 to SHA-256 (roadmap 117.101)

Inventory observations are identified inside their source record by a *fingerprint*, and inventory matches of
an advisory by a *match key*. Both were SHA-1 digests and are SHA-256 digests from v3.17.NEXT on (formats:
`threat_exposure/inventory/fingerprints.py`). They are lookup keys inside one customer's rows, not a security
boundary, but SHA-1 is retired everywhere.

## What happens on upgrade

* Migration `threat_exposure 0022` adds two nullable columns (`legacy_fingerprint`, `legacy_match_key`). On
  SQLite this is `ALTER TABLE ADD COLUMN`: no table copy, no data change, no long lock.
* Nothing else has to be done. When a source synchronizes, the inventory writer finds each existing row under
  its old key and gives it the new key **in place** — the same row, so its advisory matches, verification
  tasks, technician verification and history stay. The correlation does the same for matches (manual status,
  dismissal, finding link and first-seen date stay). If a fact has a row under both keys, they are merged into
  one; nothing is duplicated and nothing is deleted (the merged row is kept as superseded history).

## Re-keying at once (optional)

```
python manage.py threat_intel_inventory_rekey --status
python manage.py threat_intel_inventory_rekey --dry-run
python manage.py threat_intel_inventory_rekey                # --batch 500 --sleep 0.2 by default
```

Each batch is its own short transaction, with a pause between batches so sign-ins and other writers are not
blocked. Only rows whose old key is reproduced exactly from their stored values are changed; the others
(`pending_sync` in the output) are re-keyed by the next synchronization of their source. The command is
idempotent: if it is interrupted (or stopped with `--max-batches`), run it again and it continues.

## Rollback

The old key of every re-keyed row is kept until the transition is finalised. Before going back to a release
that only knows SHA-1 keys:

```
python manage.py threat_intel_inventory_rekey --rollback --dry-run
python manage.py threat_intel_inventory_rekey --rollback
```

then install the older release. Rows created after the upgrade have no SHA-1 key to restore; the older release
treats them as new facts on its next synchronization (no data is lost, matches are recomputed). A row whose
old key is already taken by another current row is reported under `conflicts` and left unchanged.

## Finalising

Once `--status` shows no current rows with an SHA-1 key, clear the kept keys:

```
python manage.py threat_intel_inventory_rekey --finalise
```

After this, rollback is no longer possible. `--force` finalises while some rows of disconnected sources still
carry an SHA-1 key; they keep working and are re-keyed whenever their source reports them again.
