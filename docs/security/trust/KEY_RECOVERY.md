# Vault keys: recovery and who can read what

What a restored installation can and cannot open, and what an administrator of the database or the host can read, by
kind of data. The step-by-step disaster procedure is in [RECOVERY.md](../../vault_security/RECOVERY.md). Which checks
the application applies to its users is in [VAULT_GATES.md](VAULT_GATES.md).

## The keys

| Key | Where it lives | Opens |
|---|---|---|
| Master key (`APP_MASTER_KEY`) | A file on the application host, not the database | By default: all vault values, My Vault, Secure Notes, integration credentials, authenticator seeds, backup archives |
| Vault root key (optional) | A separate file outside the application folder, plus an offline recovery kit with a passphrase | Vault entries, My Vault and integration credentials after the migration to envelope encryption |
| Off-host backup key (optional) | Encrypted in the database, shown once to escrow | Off-host archives |
| A person's vault passphrase (optional) | Nowhere on the server | That person's high-security entries |

No key is inside a backup made by the application. **Nobody can recover a lost key**, the maintainer included.

## Recovery test, 2026-12-29

Run in disposable copies of the application (v3.17.930) in a temporary folder: own SQLite databases, synthetic data,
throwaway keys, the real `manage.py` commands. Each run read nine values back: password, secure notes, TOTP seed,
license key, My Vault content, Secure Note, mail password, webhook secret, authenticator seed.

| Step | Result |
|---|---|
| Back up, restore into an empty installation with the same master key | All nine values and the uploaded file read back |
| Restore the archive with another master key | Refused before anything was written; the message names the fingerprint of the key it needs |
| Copy of the database with another master key | None of the nine values readable. Sign-in passwords still verify, because they are hashes and need no key |
| Start in production mode without a master key | Refused |
| `rotate_encryption_key --dry-run`, then the real run with old and new key | 10 stored values re-encrypted and verified; all nine readable with the new key alone, none with the old key alone |
| Archive made before the rotation | Refused with the new key alone; restored with the old key listed as `APP_MASTER_KEY_PREVIOUS` |
| Root key: create, export and verify the kit, restore test, preflight, dry run, migration, verification | All passed; vault entries, My Vault, Secure Notes and integration credentials moved to the root key |
| Migrated backup, master key only | Only the authenticator seed readable; everything moved to the root key stayed closed |
| Same, after `vault_keys restore-kit` | All nine values readable |
| Recovery kit with a wrong passphrase | Refused |
| Same, root key present but another master key | **License key and authenticator seed not readable**; the other seven readable |

What follows from the last line: keep the master key even after moving to a root key. License keys keep a layer under
it, and without it people must set up their authenticator apps again.

Not run: MariaDB, Docker, off-host archives, high-security entries (no server key opens them), a real installation.

## What an administrator can read

"Database" means someone with the database or a copy of it, and nothing else. "Host" means someone who controls the
application server, and so has the database, the key files and the running program.

| Data | Database only | Host (database and keys) |
|---|---|---|
| Vault password, secure notes, TOTP seed, license key | No | **Yes** |
| High-security entry: value | No | Not from storage. Yes for someone who changes the page code and waits for a person to unlock |
| My Vault content | No | **Yes**, although the application refuses superusers |
| Vault titles, web addresses, custom fields | **Yes** | **Yes** |
| Vault usernames, plain notes, connection details | **Yes**, unless metadata protection is on (off by default) | **Yes** |
| Files attached to vault entries, other uploads | Names only; the files are not in the database | **Yes** |
| Secure Note text | No | **Yes** |
| Secure Note title, sender, times | **Yes** | **Yes** |
| Integration credentials, webhook secrets, authenticator seeds | No | **Yes** |
| Webhook addresses | **Yes** | **Yes** |
| Customers, contacts, tickets, documents, assets, billing | **Yes** | **Yes** |
| Audit log (who revealed what and when, never the value) | **Yes** | **Yes** |
| Sign-in passwords, API keys, mobile and extension tokens | Hashes only | Hashes only in storage; readable while being used |

An archive from `manage.py backup` shows nothing without the master key. A raw copy of the database file does: the
"Database only" column applies to it. A restore leaves the previous database beside the new one as a `.bak` file,
which is such a copy. The snapshot taken before an upgrade is kept on the same host together with the keys.

The "Database only" column was checked by searching every table of the disposable database for the synthetic values.
Tickets, contacts, assets and billing were not part of that search; their columns have no encryption in the code.

A host administrator can also change data and code. The application's checks do not limit them. To keep a value from
the people who run the server, use a high-security entry, and treat a compromised server as able to capture it on use.

## What to keep

1. The master key, off the server and away from the backups.
2. With a root key: the verified recovery kit off the server, and its passphrase somewhere else.
3. The off-host backup key, if off-host backups are used.
4. A restore test after each change of keys: `manage.py vault_migrate restore-test --backup FILE --kit KIT`.
