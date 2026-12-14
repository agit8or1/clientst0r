# Vault root key file and recovery kit

Roadmap 151.3. Design: [ARCHITECTURE.md §2.2](ARCHITECTURE.md#22-root-key-file).

The vault root key file is the top of the vault's envelope-encryption key hierarchy. It is **optional**: an install
without it runs in *legacy mode*, where vault values stay encrypted under `APP_MASTER_KEY` exactly as before. Nothing
creates the file automatically, not the installer, an upgrade or the web interface. Creating it does not yet change
how any vault value is encrypted; envelope encryption under this key is a later step (151.6), switched on only by the
migration tooling after a verified recovery kit and a dry run.

## What it protects and where it lives

- Path: `VAULT_ROOT_KEY_FILE`, default `/etc/clientst0r/vault/root.key` (a dedicated directory: `/etc/clientst0r`
  itself is world-readable).
- File mode 0600, directory mode 0700, both owned by the user the application runs as. The application **refuses to
  load the key** (fails closed, the error names the problem and the `chmod` to run, never the key) when the file is
  readable, writable or executable by group or others, owned by another user, a symbolic link, inside a directory
  others can open, or inside the application directory, `MEDIA_ROOT` or `STATIC_ROOT`.
- Never in the database, the repository, `manage.py backup` archives, off-host backups or pre-upgrade snapshots: all
  three skip the configured path (and its rotation temp files) even when it was placed under `MEDIA_ROOT`. Back the
  key up with its recovery kit instead.
- The database stores only key ids and fingerprints (`HMAC-SHA256(key, "cs0r-root-fingerprint")`, first 16 hex
  digits: enough to tell which key is present, useless for recovering it).
- The web interface never shows or downloads key material.

## Commands (console on the server only)

`manage.py vault_keys` refuses to run inside the web server.

| Command | What it does |
|---|---|
| `vault_keys init [--path P]` | Creates the file (`O_CREAT|O_EXCL`, 0600, from `os.urandom`) with root key `r1` and audit key `a1`; refuses to overwrite and refuses when the database already references root keys (restore those instead). |
| `vault_keys status [--json] [--record]` | Mode (`legacy`, `ready`, `error`), path, key ids present versus referenced, fingerprints, last recovery verification. Exit status 1 in `error` mode. `--record` records present keys in the database. |
| `vault_keys export-recovery-kit --out FILE` (alias `export-kit`) | Prompts twice for a passphrase (16+ characters, strength checked) and writes an encrypted kit (0600, never overwrites). `--out -` writes it to standard output. `--passphrase-file F` for scripted use. |
| `vault_keys verify-recovery-kit FILE` (alias `verify-kit`) | Decrypts the kit in memory, compares every key fingerprint with the live file (or, on a rebuilt host, with the database) and records a `VaultRecoveryVerification`. |
| `vault_keys restore-kit FILE [--path P]` | Recreates the key file from a kit on a rebuilt host. Never overwrites; refuses a kit whose keys do not match the fingerprints the database recorded, or (without `--allow-other-install`) a kit from another installation. |
| `vault_keys rotate-root [--apply]` | Dry run by default: shows the plan. With `--apply`, adds a new active root key and keeps every earlier key in the file as decrypt-only (no key is ever removed). Export and verify a new kit afterwards. When customer keys exist, `--apply` also creates a root re-wrap job (not started; it starts only once a verified kit covers the new key). |
| `vault_keys rotate-customer --org ID\|--user NAME [--apply]` | Plan, or with `--apply` a job that adds a new customer key version (the old one becomes decrypt-only) and re-wraps that customer's record keys under it (151.10). |
| `vault_keys rotate-credential UUID [--apply]` | Plan, or with `--apply` a job that gives one entry a new record key and re-encrypts every field of it. |
| `vault_keys run-job ID [--max-seconds N]` | Starts (or resumes, or retries the failed items of) a job and runs it in the console, printing progress. |
| `vault_keys pause-job ID` / `vault_keys jobs [--json] [--all]` | Pause at the next batch boundary; list jobs with progress, rate, failures (record ids and error classes only) and the longest write lock. |
| `vault_keys retire --kid rN \| --customer-key ID \| --data-key ID` | Marks a key retired in the database once nothing references it (a root key additionally needs a completed, verified re-wrap job). Never deletes a key; a retired root key stays in the file until you remove it by hand after a verified backup and a new kit. |

Every action writes an audit log entry with key ids and fingerprints only.

## Rotation jobs (151.10)

Rotation runs as resumable jobs (`vault/crypto/jobs.py`, model `VaultKeyRotationJob`). A job is created by the
console commands above or on **Vault -> Vault Key Rotation** (install-wide `vault_security_admin` plus a confirmed
identity for every change) and runs only after an administrator starts it: in the console (`run-job`) or, once
started on the page, through the scheduler task **Vault Key Rotation Jobs** (`vault_rotation_tick`, every minute,
50 s budget). Nothing starts a job on upgrade.

- Each batch (default 200 items) is prepared outside any transaction (decrypt / unwrap with the old key, encrypt /
  wrap with the new one, checked in memory), then applied in one short write transaction (at most about 0.5 s;
  the rest of the batch follows in the next one): conditional update per
  item (a value changed meanwhile is retried later), read back and decrypt through the normal readers, compare;
  a mismatch rolls back that item only and records its id and error class.
- A runner claims the job with a token and heartbeat; every batch commit re-checks the claim, so two runners never
  commit the same batch. A runner that dies leaves no partial batch; after 5 minutes without a heartbeat the next
  runner resumes at the committed cursor.
- When a pass ends the job verifies that nothing references the old key any more; only then is it `complete` and
  `verified`. Failed items keep their previous encryption and stay readable; resuming a failed job retries them.
- Root, customer and record keys are never deleted. Old versions stay decrypt-only until `retire`.

## Recovery kit format

JSON with the format `cs0r-root-kit-1`: install id, key ids, fingerprints, creation time, the Argon2id parameters
(`t=3`, `m=262144` KiB, `p=4`, 32-byte output, 16-byte random salt), a 12-byte nonce and the AES-256-GCM ciphertext of
the whole key file. The additional authenticated data binds every header field, so a changed header, ciphertext or
tag fails to open with the same error as a wrong passphrase. Libraries: `cryptography` and `argon2-cffi`.

Store the kit offline, away from the server and its backups, and the passphrase separately. Without the key file and
without its kit, data encrypted under the root key cannot be recovered.

## Docker

Mount the file as a Compose secret (commented example in `docker-compose.yml`) and set
`VAULT_ROOT_KEY_FILE=/run/secrets/clientst0r-vault-root` and `VAULT_ROOT_KEY_CONTAINER=1`. Container mode accepts a
read-only root-owned 0444 secret and a 0755 secret directory, and only when the process really runs in a container;
group or world write is still refused. Key rotation then happens outside the container.

## System warnings and security status

- Security Features page, *Vault root key file and offline recovery kit*: Off in legacy mode, Partly when the file
  has a problem or no verified kit covers the current keys, On when ready and verified.
- System warnings: critical when the file cannot be used (permissions, malformed, or a key the database references
  is missing); medium when no verified recovery kit covers the current keys. Silent in legacy mode.
