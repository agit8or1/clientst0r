# Vault recovery: keys, backups and what happens when something is lost

Roadmap 151.18 (backup restore test, finalize), 151.11 (lost security keys), 151.14 (lockdown recovery).
Related: [ROOT_KEY.md](ROOT_KEY.md) (root key file and recovery kit), [LOCKDOWN.md](LOCKDOWN.md),
[../BACKUP_AND_RESTORE.md](../BACKUP_AND_RESTORE.md) (off-host backups), [../VAULT_SECURITY.md](../VAULT_SECURITY.md).

This page is written for the day something has gone wrong. Read it before that day.

## 1. What you must keep, and where

Every item below is needed to recover vault secrets. **None of them is inside any backup the application makes**, on
purpose: a stolen backup must not carry the keys that open it.

| Item | What it opens | Where it lives | How to back it up |
|---|---|---|---|
| `APP_MASTER_KEY` (and `APP_MASTER_KEY_PREVIOUS` during a rotation) | Legacy-format vault entries, `enc2$` integration secrets, `manage.py backup` archives (`.enc`) and their integrity manifests | `.env` / `keys.env` on the server | Escrow the value offline (password manager of the owner, printed in a safe). The pre-upgrade snapshot keeps a copy on the same host only. |
| Vault root key file (`VAULT_ROOT_KEY_FILE`) | Envelope v3 entries (through the customer keys), `enc3$` integration secrets, the audit chain key | `/etc/clientst0r/vault/root.key` (0600, outside the application tree) | Its **recovery kit** (`vault_keys export-recovery-kit`), verified with `vault_keys verify-recovery-kit`, stored offline away from the server and its backups. |
| Recovery kit passphrase | The recovery kit | Your head / a separate safe | Never next to the kit. |
| Off-host backup key (`csbk1_…`) | Off-host archives | Sealed in the database; shown once in Settings → Off-host Backups | Escrow offline when it is shown. |
| `SECRET_KEY`, `API_KEY_SECRET` | Sessions, signed links, API key hashes (not vault secrets) | `.env` | Escrow with the master key. Losing them signs everyone out and invalidates API keys; no vault data is lost. |
| Lockdown recovery code | Lifting an emergency lockdown (console only) | Shown once | Offline. |
| Security keys (hardware) | Vault access where a hardware-key rule applies | The users' key rings | Register two keys per person where rules apply. |

Customer keys (one per customer and per Personal vault owner) and record keys are stored **in the database**, wrapped
by the root key. They are restored with the database; they open only with the root key that wrapped them.

## 2. What losing each one means (blunt)

- **Root key file lost and recovery kit lost (or its passphrase forgotten): every envelope v3 vault entry and every
  `enc3$` integration secret is permanently unrecoverable.** No backup, no support request, no administrator, no code
  change can bring them back. The application was built so that nobody can. Legacy-format entries (still on
  `APP_MASTER_KEY`) are not affected. The audit chain can no longer be verified past that point.
- **Root key file lost, recovery kit intact:** recreate the file with `vault_keys restore-kit KIT` (it refuses a kit
  whose keys do not match the fingerprints the database recorded). Nothing is lost.
- **`APP_MASTER_KEY` lost:** every legacy-format vault entry, every `enc2$` integration secret (RMM, PSA, mail, LDAP,
  SSO, webhook credentials) and every `manage.py backup` `.enc` archive is permanently unrecoverable. If the migration
  to the root key was completed, vault entries survive (they are on the root key) **except license keys**, whose
  column keeps an `enc2$` layer under the master key around the envelope value; integration secrets moved to `enc3$`
  survive too. Authenticator (two-factor) seeds stay under the master key: people must set up their app again. Off-host archives are encrypted with the separate backup key, but the database inside
  still holds `enc2$` values, which need the master key.
- **Off-host backup key lost:** the off-host archives made with it cannot be opened. Generate a new key (new archives
  use it) and take a new backup at once; the live install is unaffected.
- **Lockdown recovery code lost:** replace it on the console with `vault_lockdown recovery-code --replace-lost`, only
  while no lockdown is active. During an active lockdown a lost code means the lockdown stays until someone with
  console access and the current code lifts it.
- **A user's only security key lost:** see section 6. No data is lost.
- **Database lost, keys intact:** restore the newest backup (section 4). Everything written after that backup is lost.

There is no master override. A support person, a vendor or another administrator cannot decrypt data whose keys are
gone.

## 3. After a root key replacement or rotation

- **Rotation** (`vault_keys rotate-root --apply`) adds a new active key and keeps the earlier ones in the file as
  decrypt-only. Backups made before the rotation still open with the rotated file, and with any kit exported after
  the rotation. Export and verify a new kit after every rotation.
- **Replacement** (the file was lost and a new one created with `vault_keys init`, or `retire` was followed by
  removing a key from the file by hand): a backup made before the replacement references the **old** root keys. It
  opens only with the old key file or **the old recovery kit**. Keep every recovery kit for as long as you keep backups
  that were made while its keys were in use. The restore test (section 5) says which key ids are missing.

## 4. Restoring after a disaster (rebuilt host)

1. Install the same Clientst0r version (or newer) on the new host; do not run the setup wizard.
2. Put the escrowed `APP_MASTER_KEY` (and `APP_MASTER_KEY_PREVIOUS` if you were mid-rotation), `SECRET_KEY` and
   `API_KEY_SECRET` into `.env`.
3. Restore the database and media: `manage.py restore ARCHIVE --decrypt` for a `manage.py backup` archive (it checks the
   integrity manifest first and refuses a changed archive; an old unencrypted archive without a manifest needs
   `--allow-unverified`), or the off-host procedure in [../BACKUP_AND_RESTORE.md](../BACKUP_AND_RESTORE.md).
4. Recreate the root key file from the recovery kit: `manage.py vault_keys restore-kit KIT` (passphrase prompted).
5. `manage.py migrate`, then `manage.py vault_keys status` (must say `ready`) and `manage.py vault_migrate verify`
   (reads every converted value back).
6. Start the application. Ask users to register their security keys again only if the keys themselves were lost.

## 5. Testing a backup before you need it: the restore test

```
manage.py vault_migrate restore-test --backup /path/to/clientst0r_backup_....tar.gz.enc --kit /path/to/root-kit.json
manage.py vault_migrate restore-test --backup /path/to/clientst0r-offhost-....csbk --backup-key-file key.txt --kit kit.json
```

What it does, without touching the live installation:

1. Authenticates the archive: AES-256-GCM segments for `.enc` archives (Fernet for older ones), then the integrity manifest (SHA-256 of every file, HMAC
   under a key derived from `APP_MASTER_KEY`); for off-host archives every encrypted segment and the manifest
   checksums. A changed, added or removed file fails the test before anything is restored.
2. Copies the database into a new private temporary directory as a clean, separate database.
3. Puts the root key into a separate temporary key directory: opened from the recovery kit with its passphrase
   (`--kit`, the real disaster path; `VAULT_KIT_PASSPHRASE` for scripted use), otherwise a copy of this server's key
   file, or none in legacy mode.
4. Starts a separate process (`manage.py vault_restore_check`, settings `config.settings_restore_check`) that opens only
   that copy with those keys, applies migrations if the backup is from an older version, unwraps every customer key
   and reads every vault entry, Personal vault entry and integration secret back through the normal readers.
5. Records the result (Vault → Vault Migration, step 0) with the backup's name, size, time and SHA-256, counts per
   format and the ids and error types of anything that failed; it is audited. The temporary directory, which briefly
   holds a decrypted database copy and the key file, is deleted whatever the outcome.

The migration preflight requires a passing restore test of the backup it relies on, made in the last 24 hours.

Limits: MySQL/MariaDB dumps are not restored by the test (it needs a scratch database server); it reports that and
fails. Restore such a dump on a staging server and run `vault_migrate verify` there. Host-proof entries are counted
and skipped: the server cannot decrypt them by design.

Automated tests (`vault/tests_backup_recovery.py`) run this with synthetic records only: legacy, envelope v3 and
`enc3$` values in two customers and a Personal vault; the root key from the recovery kit; a backup taken in the middle
of an interrupted migration job; backups before and after a root key rotation; a backup made before a root key
replacement (fails with the new key file, passes with the old kit); and tampered archives (changed encrypted archive,
changed database in an unencrypted archive, forged manifest, added and removed files, missing manifest).

## 6. Lost security key (hardware keys, 151.11)

1. The user, or a vault security administrator, revokes the key (My security keys / Administration → Security →
   Security keys). The key stops working at the next request; the row is kept for the audit trail.
2. If a hardware-key rule covers the user, a vault security administrator requests an exemption (reason, at most 24
   hours). A **different** administrator approves it; in single-administrator mode the requester can activate it after
   one hour. While it is active, the user's ordinary step-up (password + authenticator) satisfies the rule. Nothing
   else changes: approvals, lockdowns and classifications still apply, and no host-proof key material is touched.
3. The user registers a replacement key (attestation is checked against the approved authenticators) and the exemption
   is ended (or expires).
4. If a counter regression flagged a key as possibly cloned, every session of that user was ended; treat it as an
   incident, revoke the key and review the vault audit log for that user.

Physical keys (YubiKey or other FIDO2 keys over USB and NFC, platform authenticators) are not exercised by the
automated tests; those use a software authenticator that produces real WebAuthn messages. Validate with the models you
approve before enforcing rules.

## 7. Two-person approval: what it can and cannot prevent

The requester can never approve their own request (every role, including superusers), approvers need the approve
permission at the entry's customer (or are that customer's organisation administrators), the same person cannot count
twice, and an account with the requester's e-mail address is treated as the requester. The application cannot tell
that two accounts with different e-mail addresses belong to one person: keep one account per person, review approver
lists in the access review, and use single-administrator mode only when there really is one administrator (it adds a
15-minute delay, a written reason and an e-mail to every administrator).

## 8. Finalizing the migration (legacy reads off)

After every vault entry and integration secret is on the root key and a complete verification passed (last 24 hours):
Vault → Vault Migration → Finalize (identity confirmation and the typed word `FINALIZE`), or
`manage.py vault_migrate finalize --yes`. From then on a legacy-format vault entry or an `enc2$` value in a migrated
column is refused on read (it would be a restored old row or a substituted ciphertext), within 30 seconds on every
worker. It is reversible (`unfinalize`, typed `UNFINALIZE`): nothing is deleted and the kept legacy copies of every
entry stay, so a rollback remains possible after reversing. Rollback is refused while finalized.

Restoring a backup made **before** the migration onto a finalized install brings legacy rows back: they will be
refused until you reverse the finalize step and run the migration again.

## 9. Purging the kept legacy copies (151.18)

Optional, administrator-started, never automatic. Once the install has been finalized for at least 7 days with legacy
reads off, no key rotation or migration job is running, and a complete verification and a backup restore test each
passed within 24 hours, `manage.py vault_migrate purge-legacy --dry-run` (or Vault → Vault Migration → Purge, dry run)
counts the kept copies and is audited; within the hour, `purge-legacy --confirm "PURGE N"` (N = the dry run's count;
refused when the count changed) deletes them in batches, audited when started and finished. After a purge the
migration cannot be rolled back to the legacy format; keep the pre-migration backup and recovery kit until you are
sure. The vault restore test reads back SQLite backups only: a **MariaDB/MySQL** dump is reported as not
verifiable, so on such an install the purge's restore-test requirement cannot be met until that is built (only CI has
a MariaDB server; it runs the general backup restore check, not the vault read-back).
