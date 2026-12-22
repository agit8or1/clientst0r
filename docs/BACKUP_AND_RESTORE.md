# Backing up and restoring Clientst0r

This page is about backing up **Clientst0r itself**: its database and uploaded files. Watching
your customers' backups is a different feature, described in [BACKUP_MONITORING.md](BACKUP_MONITORING.md).

Clientst0r makes three kinds of backup:

| Kind | Where it goes | When it runs | Keys inside? |
|------|---------------|--------------|--------------|
| **Off-host backup** (this page) | An SFTP server or a mounted directory on another host | On a schedule, daily by default, with weekly restore verification | No. Encrypted with a separate backup key |
| Pre-upgrade snapshot | `backups/upgrades/` on this host | Before every update | Yes (`keys.env`), so it stays on this host. See [UPGRADE_AND_RECOVERY.md](UPGRADE_AND_RECOVERY.md) |
| `manage.py backup` | `backups/` on this host | When you run it | Encrypted with APP_MASTER_KEY |

Only the off-host backup survives losing the host. Set it up on every production install.

`manage.py backup` archives carry an integrity manifest (SHA-256 of every file, authenticated with a key derived
from APP_MASTER_KEY); `manage.py restore` refuses an archive that was changed.

Since 59.22, an encrypted `manage.py backup` archive (`clientst0r_backup_….tar.gz.enc`, the default) is written by
streaming the tar through the same segmented AES-256-GCM construction as the off-host backup, with a per-archive key
derived from APP_MASTER_KEY (format marker `CS0RBA1` at the start of the file). No unencrypted archive is written to
disk and memory use does not grow with the archive; a changed, reordered, truncated or extended archive fails to
decrypt. `manage.py restore` and `vault_migrate restore-test` still read archives written by earlier versions (one
Fernet token over the whole file, starting with `gAAAAA`; those are decrypted in memory as before), and both formats
also open with APP_MASTER_KEY_PREVIOUS after a key rotation. An archive in the new format needs this version or later
to restore; restore with the version the archive was made with, as for every backup. On MariaDB/MySQL, `manage.py
backup` uses the off-host backup's dump (`mysqldump --single-transaction --quick --routines --triggers --hex-blob
--no-tablespaces`, utf8mb4, credentials in a 0600 option file, never on the command line), and `manage.py restore`
loads it with the `mysql` (or `mariadb`) client the same way. To check that a backup and your vault
keys really restore, use `manage.py vault_migrate restore-test` (see
[vault_security/RECOVERY.md](vault_security/RECOVERY.md)).

<!-- guide-figure: guide-offhost-backups -->
![Off-host Backups with numbered callouts on the status, Back up now, the encryption key, the destination and the schedule](images/guides/guide-offhost-backups.png "Administration → Maintenance → Off-host Backups.")

1. Status: last backup, last verification, and anything that needs attention.
2. Back up now, or verify the newest archive now.
3. Step 1, the backup key. Store it somewhere that is not this server before you rely on backups.
4. Step 2, where archives go: an SFTP server (approve its host key) or a mounted directory.
5. Step 3, how often to back up and verify, and how many archives to keep.
<!-- /guide-figure -->

## What is in an off-host archive

Each archive is one file, `clientst0r-offhost-YYYYMMDDTHHMMSSZ.csbk`. Decrypted, it is a `tar.gz` that
contains a `backup/` directory with:

- `database.sqlite3` (SQLite installs): a consistent online copy made with SQLite's backup API.
- `database.sql` (MariaDB/MySQL installs): `mysqldump --single-transaction --routines --triggers --hex-blob`.
- `media/…`: every file under MEDIA_ROOT, including attachments, documents, pictures and uploads. Symlinks are skipped.
- `manifest.json`: app version, database engine, the table list, row counts, applied migrations, a
  SHA-256 for every file, and **fingerprints** of SECRET_KEY, APP_MASTER_KEY and API_KEY_SECRET. The
  fingerprints let you check that the keys you escrowed are the right ones. They are not the keys.

**Not in the archive:**

- `.env` / `keys.env`: APP_MASTER_KEY, APP_MASTER_KEY_PREVIOUS, SECRET_KEY, API_KEY_SECRET, the database password.
- The backup encryption key.
- The AI gateway keys.
- The application code. Reinstall the same version from git; the manifest records which one.

The database does contain the secrets the application stores: vault passwords, secure notes, TOTP
secrets, integration credentials, and the SFTP credentials for this feature. They are all **ciphertext
under APP_MASTER_KEY**. A restored database without the matching APP_MASTER_KEY starts up, but none of
those secrets can be read.

PostgreSQL installs are not supported, the same as `manage.py backup`.

## Encryption

- Archives are encrypted **on this host, before upload**, with AES-256-GCM from the `cryptography`
  library. The format is segmented (1 MiB segments in the STREAM layout, the same design age and Tink's
  streaming AEAD use), and each archive uses a fresh HKDF-derived key and nonce prefix.
- A changed, reordered, truncated or extended archive fails to decrypt. No unencrypted archive is ever
  written to disk: the tar is streamed straight into the encryptor. While a run is in progress, the database copy
  sits briefly in a 0700 staging directory (`backups/offhost-staging/`, or `OFFHOST_BACKUP_STAGING_DIR`).
- The **backup key** (`csbk1_…`) is 32 random bytes that only this feature uses. It is **not**
  APP_MASTER_KEY. It is generated when you set up off-host backups and shown **once**. On this host it is
  stored sealed with the application's secret-field encryption, so scheduled runs can encrypt.
- Every archive header records the key's fingerprint (for example `3fa2-91c0-77d1-0b4e`), so you can
  tell which key an archive needs.

## Key escrow: do this before you rely on backups

You need **two** secrets to restore, and a third if the vault root key is set up. Store them somewhere that does
not depend on this host:

1. **The backup key** (`csbk1_…`). It decrypts the archive. Without it the archives cannot be opened by
   you, by support, or by anyone else.
2. **The contents of `.env`**, at least APP_MASTER_KEY (plus APP_MASTER_KEY_PREVIOUS if it is set),
   SECRET_KEY and API_KEY_SECRET. These make the vault and credentials in the restored database readable.
   `.env` is never written into an off-host archive, so escrow it yourself. Do it again every time you
   rotate APP_MASTER_KEY.
3. **The vault root key recovery kit and its passphrase**, if `manage.py vault_keys status` says `ready` (the root key
   file is set up). The root key file is never written into any backup, so vault entries sealed under it cannot be
   read from a restored database until the file is recreated from the kit. Export and verify the kit with
   `manage.py vault_keys export-recovery-kit` and `verify-recovery-kit`
   ([vault_security/RECOVERY.md](vault_security/RECOVERY.md)); export a new one after every root key rotation. In the
   restore drill below, a restored database without the root key file opened only the legacy vault entries; every
   entry sealed under the root key failed until `vault_keys restore-kit` ran.

Good places for them: a company password manager whose recovery does not depend on this server, a
sealed printout in a safe, or both. Keep them in separate entries, and the kit's passphrase apart from the kit. Do **not** store them on the
backup server next to the archives, because then anyone who gets into that server has both the archives and
the keys.

When you generate a new backup key, archives already uploaded still need the **old** key. Keep the old
key until those archives have aged out of retention. That takes `keep_weekly` weeks.

## Setup

Administration → Maintenance → **Off-host Backups** (`/core/settings/maintenance/offhost-backups/`), superusers only.

1. **Generate backup key.** Copy the key shown into your escrow location. Then type its last 6
   characters and click **Confirm I stored it**. Backups cannot be switched on until you confirm.
2. **Destination.** Choose one:
   - **SFTP server:** enter the server, port, user and remote directory (the directory must already exist).
     For sign-in, either click **Generate SSH key pair** and add the public key shown to the backup user's
     `~/.ssh/authorized_keys`, or paste an existing unencrypted OpenSSH private key, or enter a password.
     Save, then click **Fetch host key**. Compare the fingerprint with
     `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the server and click **Approve this key**. You
     can also paste the server's public key line instead. Nothing is trusted on first use. If the server ever
     presents a different key, no credential is sent and the run fails until you approve the new key.
   - **Mounted directory:** a path on another disk or a network mount (NFS, SMB, `rclone mount`/`s3fs`
     for object storage). The path may not be inside the application or media directory. The page warns
     you if the directory is on the same filesystem as the application.
   - S3-compatible object storage is not built in, because no S3 client library is installed. Use an SFTP
     gateway or a mounted bucket.
   - SFTP addresses are checked before connecting. LAN addresses are allowed. Cloud metadata addresses
     are always refused. Loopback is allowed only with `ALLOW_PRIVATE_IP_INTEGRATIONS`.
3. **Test connection.**
4. **Schedule and retention.** Defaults: back up every 24 hours, verify every 7 days, keep 7 daily and 4
   weekly archives, and warn after 2 days without a successful backup.
5. **Switch on.** The scheduler task *Off-host Backup and Restore Verification* checks every 15
   minutes what is due. The first backup runs within 15 minutes, and the first verification runs right after it.
   **Back up now** and **Verify newest now** queue a run for the next scheduler pass, within a minute.

The scheduler must be running (`clientst0r-scheduler.timer`, or the scheduler container on Docker).

From the command line (as the application user, in the app directory):

```bash
python manage.py offhost_backup status
python manage.py offhost_backup run      # back up now
python manage.py offhost_backup verify   # verify the newest archive now
```

## Retention

After each successful upload, archives at the destination are pruned. The newest archive of each of
the last `keep_daily` days is kept, and so is the newest of each of the last `keep_weekly` ISO weeks. The
**newest archive** and the **newest archive that passed verification** are never removed. Only files named
`clientst0r-offhost-*.csbk` are ever touched.

## Restore verification

Every `verify_interval_days` (and after the first backup), the newest archive is downloaded into a 0700
scratch directory on this host. It is then read once (since 59.21: no decrypted copy of the archive is written and no
file is read back to hash it):

1. Its SHA-256 is computed as it is read and compared with the hash recorded at upload.
2. It is decrypted with the backup key; every segment must authenticate, and the end of the stream must be the
   segment marked as the last one (truncation and extension are refused).
3. The tar is extracted member by member into a new directory. Absolute paths, `..`, links, devices, key files and a
   name that appears twice are refused; files are created new, never through an existing path.
4. Every file's SHA-256, computed while it was written, is checked against the manifest, and a file the manifest
   does not list is refused.
5. The database is checked:
   - **SQLite:** the copy is opened read-only, `PRAGMA integrity_check` must return `ok`, and the row counts of
     key tables (migrations, users, organizations, vault passwords, audit log) must match the manifest.
   - **MariaDB/MySQL:** the dump must be complete (mysqldump's `-- Dump completed` trailer), create every
     table in the manifest and carry the migration history.

The live database and media are never touched. The scratch directory is deleted afterwards. The result
appears on the page, in the audit log and in the run history.

## Warnings

- **System warnings** (the warnings list and digest e-mail) show a warning when off-host backups are switched on
  and there has been no successful backup within the warning window, a run cannot start, the newest
  archive failed verification, or no archive has passed verification recently.
- **Readiness** (Settings home) lists *Off-host backups* until they are set up and healthy.
- Configuration changes, key generation and confirmation, host-key approvals, and every run go to the
  audit log (object type `offhost_backup`). Secrets are never logged.

## Restoring after losing the host: step by step

You need: an archive, the backup key, the escrowed `.env` values, the vault root key recovery kit and its
passphrase (if the root key file was set up), and a host to restore onto.

1. **Install the same version** of Clientst0r on the new host (`bash install.sh`, or Docker), using the
   app version from the archive's manifest. Do not open the web UI yet.
2. **Put the escrowed keys back.** Edit `.env` so APP_MASTER_KEY (and APP_MASTER_KEY_PREVIOUS if
   you had one), SECRET_KEY and API_KEY_SECRET are your escrowed values. Keep the database settings
   for the new host. If the root key file is not at the default `/etc/clientst0r/vault/root.key`, set
   `VAULT_ROOT_KEY_FILE` to where it will go (a dedicated 0700 directory outside the application directory).
3. **Fetch the archive** from the SFTP server or share, for example
   `scp backup@nas:/backups/clientst0r/clientst0r-offhost-20261120T020000Z.csbk /root/`.
4. **Check and unpack it in one pass** in the app directory as the application user. The key is read from a prompt
   or from `--key-file`. It is never taken as an argument, because other users can see arguments in the process list.

   ```bash
   python manage.py offhost_backup check-archive /root/clientst0r-offhost-….csbk --extract-to /root/restore
   ```

   This reads the archive once: every segment is decrypted and authenticated, every file is unpacked and its SHA-256
   compared with the manifest as it is written, and then the database is checked (the same checks as the weekly
   restore verification below). `/root/restore` must be new or empty. Everything is unpacked into a hidden
   `.incomplete-…` directory inside it, and only when every check passed does it become `/root/restore/backup/`
   (mode 0700). If any check fails, nothing is left there and the command exits non-zero. A changed, truncated or
   extended archive, or one that holds links, `..` paths, key files or files the manifest does not list, is refused.

   The command needs no working database or configuration on the new host. If you use `--key-file`, put the key in a
   0600 file and delete it afterwards. Without `--extract-to`, `check-archive` only checks (in a temporary directory
   it removes). `offhost_backup decrypt ARCHIVE OUT.tar.gz` still writes the decrypted `tar.gz` if you want to unpack
   it by hand, but then nothing checks the files against the manifest.
5. **Compare key fingerprints.** `/root/restore/backup/manifest.json` → `key_fingerprints` should match the keys
   now in `.env`. In the same Python shell, `from core.upgrade.snapshot import key_fingerprint`.
6. **Stop the application:** `sudo systemctl stop clientst0r-gunicorn clientst0r-scheduler.timer`.
7. **Restore the database.**
   - SQLite: copy `backup/database.sqlite3` over the database file named in your settings (normally
     `db.sqlite3` in the app directory). Keep ownership as the application user and set mode 0600. If a
     `db.sqlite3-wal` or `db.sqlite3-shm` file is next to it (an install that was started before), delete those
     first while the application is stopped, or SQLite replays the old journal onto the restored copy.
   - MariaDB/MySQL: create an empty database and user, then load the dump:
     `mysql --defaults-extra-file=/root/my.cnf clientst0r < /root/restore/backup/database.sql`.
8. **Restore uploaded files:** copy `backup/media/` into MEDIA_ROOT (normally `media/` in the app
   directory), owned by the application user.
9. **Restore the vault root key file** (only if it was set up): as the application user,
   `python manage.py vault_keys restore-kit /path/to/root-kit.json` (the passphrase is prompted, or read from
   `--passphrase-file`). It refuses a kit whose keys do not match the ones the restored database references, and
   never overwrites an existing key file. `python manage.py vault_keys status` must then say `ready`.
10. **Migrate and start:** `python manage.py migrate`, then
   `sudo systemctl start clientst0r-gunicorn clientst0r-scheduler.timer`.
11. **Check:** sign in, open a vault entry (this proves APP_MASTER_KEY is right; with a root key file, open an
    entry created after it was set up too), and open an attachment.
    Then re-check Settings → Off-host Backups. The restored settings still point at the old destination,
    and the host key will need approving again if the backup server changed.
12. **Clean up** `/root/restore` and any key or passphrase file. They hold the whole database in the clear.

To rehearse this without disturbing production, run steps 3–5 on any machine. They only read the archive.

## Restore drill: measured recovery time

`scripts/bench/restore_drill.py` (roadmap 59.13) runs the procedure above end to end on a synthetic install and times
every step. It seeds the 500-customer / 10,000-endpoint scale dataset (100,000 tickets, about 935,000 rows in 955
tables), adds synthetic uploaded files with attachment records, a vault root key file with its recovery kit and vault
entries sealed under it (next to the legacy entries under APP_MASTER_KEY), and sets up an off-host backup to a mounted
directory. It then runs `manage.py offhost_backup run`, copies the archive to a new, empty install directory with its
own database, MEDIA_ROOT, vault key directory and `.env` (built from the escrowed values), and follows steps 2 to 10:
`check-archive --extract-to` (until 59.21: `check-archive`, `decrypt`, `tar -xzf`), key fingerprints, database, uploaded files, `vault_keys restore-kit`,
`migrate`, and the application started with gunicorn until `/health/` answers 200.

Afterwards it checks:

- the row count of every table against the source
- the SHA-256 of every uploaded file
- every attachment record against its file
- 700 sampled vault entries decrypted with the restored keys (200 legacy, 500 under the root key)
- `vault_keys status` reports `ready`
- seven pages with the restored data (dashboard, customer, asset, vault list and entry, ticket list and detail)
  return 200 through the started application.

The drill uses only disposable directories under `/var/tmp` (it refuses the production install and any directory
that looks like one) and synthetic data. "Clean host" means a new install directory on the same machine, run by the
same code checkout and Python environment, and the transfer is a local copy, so add your own network transfer time.

| Run | Dataset | Archive | Recovery time | Slowest steps | Verification |
|---|---|---:|---:|---|---|
| SQLite 3.45.1, 2026-12-22, 40-CPU VM, 31 GB RAM, single-pass `check-archive --extract-to` (59.21) ([details](optimization/restore/tier500-sqlite.md), [before/after](optimization/restore/single-pass-59.21.md)) | 500 / 10,000, 308 MB database, 2,048 MB uploads | 2,104 MB | **95 s** (repeat run: 94 s) | check-archive 49 s, migrate 24 s | PASS |
| SQLite 3.45.1, 2026-12-22, same machine, before 59.21 ([before/after](optimization/restore/single-pass-59.21.md)) | same source install | 2,101 MB | **133 s** | check-archive 59 s, migrate 24 s, decrypt 16 s, extract 14 s | PASS |
| SQLite 3.45.1, 2026-12-21, same machine, before 59.21 (first recorded run) | 500 / 10,000, 308 MB database, 2,048 MB uploads | 2,101 MB | **129 s** (repeat run: 128 s) | check-archive 55 s, migrate 25 s, decrypt 14 s, extract 13 s | PASS |
| MariaDB 10.11.20, 2026-12-22, GitHub runner (Xeon Platinum 8573C), 4 CPUs, 15.6 GB RAM, single-pass (59.21) ([details](optimization/restore/tier500-mysql.md), CI run 50956087466) | 500 / 10,000, 177 MB dump, 1,024 MB uploads | 1,041 MB | **67 s** | loading the dump 34 s, migrate 15 s, check-archive 8 s | PASS |
| MariaDB 10.11.20, 2026-12-21, GitHub runner, 4 CPUs, 15 GB RAM, before 59.21 (CI run 50873941106; its report is in the git history of optimization/restore/tier500-mysql.md) | 500 / 10,000, 177 MB dump, 1,024 MB uploads | 1,039 MB | **52 s** | loading the dump 17 s, migrate 10 s, check-archive 9 s | PASS |

The backup itself took 119 to 120 s on SQLite before 59.21 (gzip level 9 over 2.4 GB) and 61 to 62 s after it (uploads that do not compress are stored, the database is compressed at level 6: [gzip-levels.md](optimization/restore/gzip-levels.md)); 36 s on MariaDB (1.2 GB, before 59.21).
SQLite and MariaDB runs used different machines and upload sizes, so compare each phase only with its own run. The two MariaDB runs are single CI runs on different runner CPUs: in the run after 59.21 the phases it does not change were slower too (loading the dump 34 s instead of 17 s, migrate 15 s instead of 10 s), while checking, decrypting and unpacking went from 17.2 s (three steps) to 8.3 s and the backup from 36 s to 24 s. Full per-step tables, sizes, machine and load average:
[optimization/restore/](optimization/restore/). Run it yourself (about 20 minutes on SQLite, most of it seeding):

```bash
nice -n 10 python scripts/bench/restore_drill.py --disposable --tier 500 --media-mb 2048
```

What the drill found:

- Before this drill the steps above did not restore the vault root key file. Without
  `vault_keys restore-kit`, the restored database opened only the 200 legacy entries, and all 500 entries sealed under
  the root key failed. Step 9 and the third escrow item were added.
- `check-archive` decrypted and unpacked the whole archive once to check it, and the restore steps then did it again
  (about 55 of the 129 seconds at this size on SQLite). Since 59.21, `check-archive --extract-to` reads it once and
  leaves the checked extraction for the restore: 88.8 s of checking, decrypting and unpacking became 47 to 49 s, and
  the recovery time 133 s became 95 s on the same machine on the same day
  ([before/after](optimization/restore/single-pass-59.21.md)).
- Not covered by the drill: `manage.py backup` / `manage.py restore` (the on-host archive). Reading them for the
  drill showed their MariaDB path passed the database password on the `mysqldump` / `mysql` command line (fixed in
  v3.17.916), used fewer dump options than the off-host backup and encrypted the whole archive in memory (both fixed
  in 59.22, see above). The off-host procedure above does not use them.

