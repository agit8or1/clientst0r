# Vault security architecture

Design for the vault hardening programme (roadmap Phase 151). Written 2026-12-13 from the code on
`dev/vault-hardening` (3.17.895). Implementation agents follow this document; deviations are recorded here with a
dated note. Companion documents: [INVENTORY.md](INVENTORY.md) (every access path and gap),
[WORKPACKAGES.md](WORKPACKAGES.md) (who builds what), [THREAT_MODEL.md](THREAT_MODEL.md),
[CODEX_BRANCH_REVIEW.md](CODEX_BRANCH_REVIEW.md).

Constraints that shape every section:

- **No new Python dependencies.** Available and pinned: `cryptography` 50.0.2, `argon2-cffi` 23.1.0, `pyotp` 2.9,
  `django-otp` 1.8.1, Django 6.0.11. The WebAuthn verifier is in-house (`accounts/webauthn.py`).
- **Database:** production runs SQLite (WAL); MySQL is the other supported engine; PostgreSQL is not configured.
  `select_for_update` is a no-op on SQLite and every write takes the database write lock, so designs must not depend
  on row locks and must keep write transactions short.
- **Cache:** `default` is `LocMemCache`, per process. Nothing cross-worker may rely on the cache. The established
  cross-worker pattern is a single generation row read with one cheap query per request
  (`accounts/authz_cache.py` `shared_generation`, `accounts.AuthzGeneration`); this design reuses it.
- **Scheduler:** `run_scheduler` every minute (`core/management/commands/run_scheduler.py`, `COMMAND_TASKS`).
- **Existing pieces to build on:** `vault/disclosure.py` (durable audit, `disclose`, `no_store`, step-up),
  `vault/permissions.py` (`gate_reveal`, refusal codes), `vault/access_rules.py` (`VaultAccessRule`),
  `audit/chain.py` (HMAC hash chain already in place, key derived from `APP_MASTER_KEY`, `chain_kid`),
  `audit/shipping.py` (syslog/HTTPS forwarding), `audit/guard.py` (`require_audit`), `tech_access/protected.py`
  (fresh auth, 300 s), `accounts/passkeys.py` + `accounts/webauthn.py` (passkeys, AAGUID stored, attestation
  requested `none`), `core/csp_middleware.py` (nonce CSP, per-view override), `static/vendor/VENDORED.md` (vendored
  JS with SHA-256), `core/system_warnings.py`, `core/mailer.py`, `core/webhook_events.py`, `psa/webpush.py`.

---

## 1. Central policy and disclosure service (Phase 1)

### 1.1 One decision function

New module `vault/policy.py`:

```python
@dataclass(frozen=True)
class AccessRequest:
    user: User                 # request.user (portal user, technician, token owner)
    request: HttpRequest|None  # None only for scheduled jobs (channel='system')
    channel: str               # web | portal | api | mobile | extension | system | export
    action: str                # see ACTIONS
    credential: Password|PersonalVault|None
    organization_id: int|None  # derived from credential; required for create/export
    purpose: str = 'human'     # human | automated (breach scan, collector, integration)
    reason: str = ''           # justification typed by the user, when policy needs one
    ticket_id: int|None = None

@dataclass(frozen=True)
class Decision:
    outcome: str               # allow | deny | step_up | approval_required
    code: str                  # stable refusal code (extends vault/permissions.py CODE_*)
    reason: str                # human message, never contains secrets
    requirements: tuple        # unmet factors: fresh_auth, mfa, hardware_key, approval, reason, ticket
    policy: EffectivePolicy    # resolved classification policy (for UI and audit)
    counted: bool              # counts toward human disclosure thresholds
    status: int                # HTTP status to answer with (403, 423 lockdown, 429 suspended, 503)

def decide(req: AccessRequest) -> Decision
```

`ACTIONS`: `list`, `view_metadata`, `reveal_password`, `reveal_license_key`, `reveal_secure_notes`, `totp_code`,
`totp_seed` (QR), `copy` (client-reported, audit only), `create`, `edit`, `edit_secret`, `move`, `delete`,
`export`, `bulk_sync`, `share`, `unshare`, `request_approval`, `approve`, `break_glass`, `server_use`,
`hp_fetch` (host-proof ciphertext + wrapped key), `hp_write`.

Checks, in this order; the first failure decides (fail closed: any exception → `deny`, code
`policy_unavailable`, 503):

1. **Identity:** authenticated, `is_active`, session epoch current (`accounts` session epoch), token not revoked or
   expired (bearer channels). Portal users only on `channel='portal'`.
2. **Lockdown:** active `VaultLockdown` rows matching install, customer, user, credential, classification or channel
   (§7). Code `lockdown_active`, 423.
3. **Reach:** customer and object permission. One implementation replaces the copies in `vault/views.py`,
   `api_mobile/views_vault.py`, `vault/extension_views.py`, `portal/views.py`:
   - personal entries: owner only, every channel, every action;
   - staff and members: `user_has_org_perm(user, credential.organization_id, perm)` where `perm` comes from
     `ACTION_PERMS` (`vault_view` for list/metadata, `vault_view_password` for reveal/TOTP, `vault_edit`,
     `vault_delete`, `vault_create`, `vault_export`, `vault_approve_reveal`, `vault_extension_use`,
     `vault_extension_offline_cache`). **No superuser or `is_staff_user` shortcut** except where an existing explicit
     grant model says so (the extension's unconditional staff pass is removed, INVENTORY G-07).
   - Global View: the credential's own organization is always the one checked; the selected organization only
     narrows lookups. A test asserts that every view resolving a credential in Global View calls `decide()` with the
     credential's organization.
   - `move`: `vault_edit` in the source **and** `vault_create` + `vault_edit` in the target, and the record is
     re-encrypted for the target customer in the same transaction (§2.6). (Closes INVENTORY G-04.)
   - portal: `credential.visible_to_portal_user(user)`.
4. **Channel policy:** the effective classification policy can forbid the channel (`api_allowed`,
   `extension_allowed`, `mobile_allowed`, `portal_allowed`, `export_allowed`, `bulk_export_allowed`). API keys
   additionally need the key level and resource scope; **revealing needs the `write`-class scope** (a GET with
   `?reveal=true` no longer passes with a read-only scope, INVENTORY G-06).
5. **Access rules:** `access_rules.evaluate()` (existing), including its `step_up` flag.
6. **Suspension:** active `VaultSuspension` for the actor and channel (§6). Code `vault_suspended`, 429.
7. **MFA:** policy `mfa_required` → the session must be OTP-verified (`request.user.is_verified()` from django-otp)
   or the user signed in with a passkey; bearer channels pass only when the token was issued from an MFA-verified
   session (recorded on the token at issue time).
8. **Freshness / step-up:** `fresh_auth_seconds` from the policy (Standard 900, Sensitive 300, Privileged 60,
   Critical 0 = every disclosure needs its own step-up, consumed on use). Satisfied by the
   `tech_access.protected` stamp, which gains the authenticator class and a single-use flag (§5.4). Bearer channels
   cannot satisfy it (existing rule).
9. **Hardware key:** policy or `HardwareKeyRequirement` row demands an approved authenticator (§5); satisfied only by
   a step-up made with an approved hardware credential within the window.
10. **Approval:** policy `approval_required` (or the legacy `requires_reveal_approval`) → a usable
    `VaultRevealRequest` bound to credential, requester, organization, channel and action (§9). Two-person approval
    when `approvers_required >= 2`.
11. **Reason / ticket:** policy `reason_required` / `ticket_required` → `req.reason` (≥ 10 characters) / a ticket in
    the same customer that the user can see.

`decide()` itself writes nothing. Denials are audited by the caller through `audit_denial(req, decision)` (one
helper, non-durable `audit_or_report`, rate-limited per actor to avoid log floods) and counted for detection
(`unauthorized_attempt` metric).

### 1.2 Disclosure

`vault/disclosure.py` `disclose()` gains a required `access: AccessRequest` argument (the old keyword arguments stay
as a shim during the port and are removed in WP-02c). Inside its transaction, in this order:

1. `decide(access)` again (re-check closes the window between the view's early check and the read; cheap because the
   generation and policy are memoised per request);
2. re-read the policy generation row (§7.3); if it changed since step 1, re-run step 1;
3. claim the approval with the conditional UPDATE (existing `claim_approval`, extended with the binding columns);
4. claim the single-use fresh-auth stamp when the policy is "each disclosure";
5. durable audit row (`require_audit`, existing) with the §10.2 fields;
6. counter increments (§6.2, same transaction, two small upserts);
7. `reveal()` (decrypt) — after the audit row, as today.

After commit: detection evaluation and notifications run in `transaction.on_commit(..., robust=True)`.

### 1.3 Classification policy resolution

`resolve_policy(credential, organization_id) -> EffectivePolicy`:

1. Start from the built-in defaults for the credential's classification (§4.2).
2. Apply the **global** `VaultClassificationPolicy` row for that classification (organization NULL). Each field has a
   `mandatory` flag in the global row (`mandatory_fields` JSON list).
3. Apply the **customer** row (organization = credential's customer): for a field the global row marks mandatory the
   stricter of the two values wins; for other fields the customer value replaces the global one (customers may relax
   non-mandatory defaults, e.g. allow API access for Sensitive).
4. Apply the **credential** overrides (`Password.policy_overrides` JSON): always stricter-of, never relaxes.

"Stricter" is defined per field type and lives in one table in `vault/classification.py`:

| Field type | Stricter means | Fields |
|---|---|---|
| boolean requirement | `True` wins | `mfa_required`, `approval_required`, `reason_required`, `ticket_required`, `hardware_key_required`, `notify_on_access`, `notify_admins`, `host_proof_default`, `single_use_authorization` |
| boolean allowance | `False` wins | `api_allowed`, `extension_allowed`, `mobile_allowed`, `portal_allowed`, `export_allowed`, `bulk_export_allowed`, `break_glass_allowed`, `offline_cache_allowed` |
| seconds window | smaller wins (0 = every time) | `fresh_auth_seconds`, `auto_lock_seconds`, `approval_ttl_seconds` |
| count | larger wins | `approvers_required` |
| business hours | `require_approval_outside_hours`: `True` wins | |

The resolution result is memoised per request and per process keyed by `(policy_generation, org, classification,
credential.policy_hash)`; the policy generation is bumped on any policy row change (§7.3), so changes apply on the
next request on every worker.

### 1.4 Routing every path

Every row of [INVENTORY.md](INVENTORY.md) is assigned to a work package that replaces its local checks with
`decide()` and, for plaintext, `disclose()`. Server-side machine use (breach scans, netconfig collector, AI scrub,
integrations) uses `decide(channel='system', purpose='automated', action='server_use')` and a new
`server_disclose()` that audits once per job (not per row), is not counted toward human thresholds, honours
lockdown and classification (`server_use_allowed` is `False` for host-proof and, by default, Critical), and never
returns the secret to a client. A guard test (WP-02c) fails when any module outside an allowlist calls
`get_password()`, `get_otp_secret()`, `get_secure_notes()`, `PersonalVault.get_content()`, the new envelope readers,
or reads `Password.license_key` (auto-decrypted field) — the allowlist is `vault/disclosure.py`, `vault/crypto/*`,
`vault/models.py` and the migration commands.

---

## 2. Envelope encryption (Phase 2)

### 2.1 Key hierarchy

```
root key (local file, never in DB)          kid r1, r2, …   32 random bytes each
 └─ customer KEK (one per customer)         VaultCustomerKey, wrapped by root, versioned
     └─ credential DEK (one per record)     VaultDataKey, wrapped by the customer KEK, versioned
         └─ field subkeys                   HKDF-SHA256(DEK, info="cs0r-field-v1|" + purpose)
personal vault: per-user KEK (VaultCustomerKey with owner_user, organization NULL) instead of the customer KEK
audit HMAC key: in the root key file, separate entry (§10)
blind-index keys: HKDF(root, "cs0r-bidx-v1|" + org_id + "|" + field) (§8)
```

Algorithms (all from `cryptography`): AES-256-GCM (`AESGCM`), 96-bit nonces from `os.urandom(12)`, HKDF-SHA256,
Argon2id via `argon2.low_level.hash_secret_raw(type=Type.ID)` for the recovery kit. Nonce reuse: every key encrypts
few messages (a DEK encrypts one value per field per write; a KEK wraps one DEK per record; the root wraps one KEK per
customer), far below the 2^32 random-nonce bound; rotation replaces keys anyway.

### 2.2 Root key file

- Path: setting `VAULT_ROOT_KEY_FILE`, default `/etc/clientst0r/vault-root.key` (native install), `/run/secrets/
  clientst0r-vault-root` (Docker compose secret). Never inside `BASE_DIR`, never in the repository, never in the
  database, never in backups made by `manage.py backup` or the off-host backup (both exclude it explicitly and a test
  asserts the path is not in the archive list), never in diagnostic bundles.
- Format: JSON `{"format": "cs0r-root-1", "install_id": "<uuid>", "keys": [{"kid": "r1", "key": "<b64>",
  "created": "<iso>", "status": "active|decrypt_only"}], "audit_keys": [{"kid": "a1", "key": "<b64>", ...}]}`.
- Permissions: file 0600, owned by the application user; directory 0700. On load the app refuses (fails closed,
  clear error, no secret logged) if the file is group- or world-writable or world-readable; group-readable gives a
  system warning. Docker secrets are mounted 0400/0444 by the engine: `world-readable` is allowed only when
  `VAULT_ROOT_KEY_CONTAINER=1` and the process runs in a container (documented).
- Generation: `manage.py vault_keys init` writes the file with `O_CREAT|O_EXCL`, mode 0600, from `os.urandom(32)`;
  refuses to overwrite. It records a `VaultRootKeyRef(kid, fingerprint, created_at, status)` row; `fingerprint` =
  first 16 hex of `HMAC-SHA256(key, "cs0r-root-fingerprint")` (non-reversible, identifies which key is present).
- Loading: once per process, cached in memory; `vault_keys status` reports which kids are present versus referenced
  in the database. A missing referenced kid is a system warning and every read that needs it fails closed with
  `EncryptionKeyMissing` (no fallback).
- **Recovery kit** (`vault_keys export-kit --out FILE`): prompts twice for a passphrase (≥ 16 characters, zxcvbn-style
  strength check from `vault/utils.py`), derives a 32-byte key with Argon2id (`t=3`, `m=262144` KiB, `p=4`,
  16-byte random salt, parameters stored in the kit), encrypts the whole root file JSON with AES-256-GCM, AAD
  `cs0r-root-kit-1|<install_id>|<kids>`. Output JSON holds format, KDF parameters, salt, nonce, ciphertext,
  install id, key fingerprints and creation time. `vault_keys verify-kit FILE` decrypts in memory, compares
  fingerprints with the live keys and records `VaultRecoveryVerification(kind='root_kit', ok, at, by)` — the
  dashboard's "last successful recovery verification". `vault_keys restore-kit FILE` recreates the key file (O_EXCL)
  on a rebuilt host.
- The web UI never displays or downloads root key material. The wizard (§13) shows the commands and refuses to
  enable the envelope format until a `root_kit` verification exists that is newer than the newest root kid.

### 2.3 Record identity

New column `record_uuid = UUIDField(default=uuid.uuid4, editable=False, unique=True)` on `vault.Password`,
`vault.PersonalVault` (and later `core.SecureNote` if it moves to envelope encryption). The default runs in
`Model.__init__`, so the UUID exists before any field is encrypted. Migration: add nullable → RunPython populates in
batches of 500 → alter to non-null unique. `record_uuid` is never changed by any code path (enforced by a
`pre_save` check comparing with the stored value and a test).

### 2.4 Ciphertext format v3

Column value: `cs0r3$` + base64url(no padding) of

```
0x03 | dek_version (u32 BE) | nonce (12) | ciphertext+tag
AAD = "cs0r3|" + org_id_or_"u"+user_id + "|" + record_uuid + "|" + purpose + "|" + str(dek_version)
```

`purpose` ∈ `password`, `license_key`, `secure_notes`, `totp_seed`, `notes`, `username`, `conn_*` (one per
connection field), `custom:<key>`, `history`, `personal_content`. The prefix cannot occur in legacy base64 values or
`enc2$` envelopes, so format detection is by prefix only.

`vault/crypto/envelope.py` exposes `seal_field(record, purpose, plaintext)` and `open_field(record, purpose, value)`;
`Password.set_password`/`get_password` etc. call them. `open_field` resolves DEK → KEK → root from the `kid`s on the
key rows, caching unwrapped KEKs per process for 60 s and unwrapped DEKs for the request only.

### 2.5 Mixed-version reads and downgrade protection

- Each secret-bearing record gets `crypto_version` (`SmallIntegerField`, default 2 for existing rows, 3 for rows
  written after the switch).
- `open_field` on `crypto_version=3` accepts **only** `cs0r3$` values; a legacy value in such a record raises
  `EncryptionDowngradeError` (a system warning plus an audit row). This closes today's AAD bypass where
  `decrypt_v2` silently falls back to unauthenticated v1 (`vault/encryption_v2.py` around line 300).
- On `crypto_version=2` records the existing readers run unchanged (v2 with AAD, v1, Fernet, plaintext
  `otpauth://` for TOTP) so every existing credential stays readable.
- Writes use v3 only when `VaultCryptoState.envelope_writes` is on; it can be switched on only by the migration
  command after preflight, a verified recovery kit and a successful dry run (§14). Before that, writes stay v2.
  Turning it off again is refused while any `crypto_version=3` record exists (never silently downgrade).
- Legacy-format gaps that v3 fixes, recorded for the migration report: password AAD omits the record id
  (`password_id=None`), so ciphertext can be swapped between a customer's entries; `license_key` uses the
  `secret_fields` AAD `vault.Password.license_key` with no org or row, so it can be moved between customers; secure
  notes also omit the record id; Personal vault binds to the user id only.

**Implementation notes (WP-05a, 2026-12-13).** (1) Migrations: the programme pre-assigned only vault 0021 to WP-05a
(0022/0023 went to WP-06/WP-11), so the design's 0021–0024 split is one migration, `0021_envelope_v3` (add nullable →
populate in batches of 500 → unique non-null, `crypto_version`, `VaultCustomerKey`, `VaultDataKey`). (2) `license_key`
keeps its `EncryptedTextField` column: on a v3 record the column's `enc2$` layer wraps the v3 value, so
`rotate_encryption_key` and `check_secrets_storage` keep working unchanged; `Password.get_license_key()` /
`set_license_key()` are the explicit accessors and a clear value assigned through a form or the API is sealed with v3 in
`save()`, while an unchanged legacy value loaded from a v3 record is refused (not re-sealed). (3) `Password` uses the
customer scope even for My Vault entries (the policy service enforces owner-only access); `PersonalVault` uses a per-user
KEK. (4) Key rows cascade with their customer or user (the records they protect are deleted with them). (5) Residual:
someone able to write the database can set `crypto_version` back to 2 and substitute legacy ciphertext; closing that
needs the finalize step that disables legacy reads install-wide (151.18).

### 2.6 Moving a credential between customers

`move` decrypts every field with the source customer's DEK chain and re-encrypts under a fresh DEK wrapped by the
target customer's KEK in one transaction, after `decide(action='move')`. On v2 records it re-encrypts with the
target org's AAD (fixes the suspected unreadable-after-move bug, INVENTORY G-04).

### 2.7 Rotation jobs

Model `VaultKeyRotationJob`: `kind` (`root_rewrap`, `customer_kek`, `credential_dek`, `legacy_to_v3`,
`v3_to_legacy_forbidden` is not a kind), `organization` (nullable), `record_uuid` (nullable), `status` (`pending`,
`running`, `paused`, `verifying`, `complete`, `failed`), `dry_run`, `total`, `processed`, `failed_count`,
`cursor` (last processed pk), `old_kid`, `new_kid`, `started_by`, `started_at`, `heartbeat_at`, `finished_at`,
`error_summary` (JSON of `{record_uuid, error_class}` only, never values).

- Runner: `manage.py vault_keys run-job ID` and scheduler task `vault_rotation_tick` (every minute, one batch of 200
  records per running job, `heartbeat_at` updated; a job whose heartbeat is older than 5 minutes is resumable by the
  next tick — no lock row needed, the conditional UPDATE on `heartbeat_at` claims it).
- Each batch is one transaction: re-wrap or re-encrypt, then immediately decrypt-verify every rewritten value in the
  same transaction; any failure rolls back that record and records its uuid and error class.
- Root rotation: generate `r(n+1)` in the key file (keeping `r(n)` as `decrypt_only`), re-wrap every
  `VaultCustomerKey`. Customer rotation: new KEK version, re-wrap all DEKs of that customer. Credential rotation:
  new DEK, re-encrypt that record's fields. Application master key rotation for the legacy layer stays
  `rotate_encryption_key` (existing).
- Retirement: a separate `vault_keys retire --kid` refuses unless a verification job proved that no row references
  the kid; it marks the key `retired` in the database and `decrypt_only` stays in the file. **Nothing ever deletes
  a key automatically**; removing it from the file is a documented manual step after a backup.
- Progress: the Vault Security dashboard (§12) and `vault_keys jobs` show processed/total, rate, ETA and failures.

**Implementation notes (WP-05b, 2026-12-14).** (1) Migrations: vault `0027_rotation_jobs` and core
`0152_vault_rotation_tick_task` (the programme's later pre-assignment supersedes 0025/0147). (2) Batches are split in
two phases because production SQLite runs `transaction_mode=IMMEDIATE` (every `atomic()` takes the write lock at
BEGIN): decrypting and re-encrypting happen before the transaction, the transaction only does the conditional
UPDATEs (`WHERE` old value), the read-back verification through the model readers and the job progress row, so the
lock is held for the database work only, not for the crypto work. A batch's preparation stops after 2 s and its write transaction after 0.5 s of applying (the remaining prepared items are prepared again in the next batch), so the longest lock hold stays near half a second whatever the batch size. (3) The
claim is `claim_token` + `heartbeat_at` on the job row (conditional UPDATE, stale after 300 s); every batch commit
re-checks it, and pausing clears it, so a runner that lost its claim commits nothing. (4) `customer_kek` creates the
new KEK version when the job is started (the old versions become `decrypt_only` immediately, so new records use the
new key), `credential_dek` re-encrypts an entry under DEK version n+1, `legacy_to_v3` (engine only; the 151.18 tooling
creates these after its preflight) requires envelope writes on, skips host-proof entries, stores the original column
values in `VaultLegacyCiphertext` (a value stored in clear before — plaintext `otpauth://`, unencrypted license key —
is kept in its legacy encrypted form, never in clear) and supports dry runs (in-memory KEK, nothing written). (5) Every
job that writes under the root key is refused unless the key store is ready and a verified recovery kit covers the
current root keys. (6) `retire` also covers customer keys and record keys (`--customer-key`, `--data-key`); a root kid
additionally needs a completed, verified `root_rewrap` job. (7) Web page: Vault -> Vault Key Rotation
(`vault/views_keys.py`), install-wide `vault_security_view` to view, `vault_security_admin` + fresh identity
confirmation to create/start/pause/resume; the request never runs a batch itself.

---

## 3. Host-proof vault (Phase 3)

> **Dated note 2026-12-15 (as built, 151.16 / 151.17 / 151.19, branch dev/s4-host-proof).** The owner's remediation
> request asked for the simplest sound design with plain WebCrypto and no library, so the shipped mode deviates from
> §3.1–§3.5 below as follows (the rest of this section is kept as the original design):
>
> - **Crypto stack:** browser WebCrypto only, no vendored library (`static/vault/hp/hpcrypto.js`, UMD, also run by
>   Node's built-in test runner). Passphrase KDF **PBKDF2-SHA256, 600 000 iterations** (minimum enforced by client and
>   server), 16-byte salt → AES-256-GCM key. User key pair **ECDH P-256** (no Ed25519 signing key). Sealing to a public
>   key: **ECIES** = ephemeral ECDH P-256 → HKDF-SHA256 (salt = SHA-256(ephemeral SPKI ‖ recipient SPKI), info =
>   `cs0r-hp-seal-1|<aad>`) → AES-256-GCM with the AAD. Items: random 256-bit item key, AES-256-GCM, 96-bit random
>   IV. AAD strings: `cs0r-hp-kp-1|user|version` (private-key wrap), `cs0r-hp-item-1|org|record_uuid|item_key_version`,
>   `cs0r-hp-ik-1|record_uuid|item_key_version|recipient|recipient_fingerprint`, `cs0r-hp-rec-1|user|version|recovery_fp`.
>   Fingerprint = SHA-256 of the SPKI. Argon2id is not available in WebCrypto; PBKDF2 at 600k is the documented trade-off.
> - **Data model** (vault 0034_s4_host_proof): `VaultUserKeypair`, `ProtectedSecret` (one per entry; `pending` until the
>   browser verifies), `ProtectedSecretKey` (one per recipient and item-key version; revocation keeps the row, clears
>   the key), `VaultRecoveryKey`. No `VaultKeyPin`, no self-signatures.
> - **Policy:** `decide()` stage 3b refuses `reveal_*`, `totp_*`, `edit_secret`, `move`, `export`, `bulk_sync`,
>   `server_use` on a host-proof entry on every channel (`client_side_protected`) and allows `hp_fetch` / `hp_write`
>   on the web channel only; the model readers (`get_password`, `get_secure_notes`, `get_license_key`,
>   `get_otp_secret`) raise `ClientSideProtectedError` as a second line. Ciphertext is delivered through `disclose()`
>   (approval, durable audit, detection counters).
> - **Recovery:** personal recovery kits and organisational M-of-N (Shamir) are **not** built. Instead one optional
>   install-wide recovery key pair, generated in an administrator's browser; the private half is downloaded once as a
>   PBKDF2-protected file and never sent; users opt in per key pair by sealing their private key to its public half.
>   A reset (second administrator, never self) re-wraps the user's private key under a one-time passphrase in the
>   custodian's browser and forces a new passphrase at the next unlock. No recovery = data loss, stated in the UI.
> - **Pages and CSP:** the pages extend the normal layout (its nonce scripts), so the policy is the default CSP tightened
>   per page (`connect-src 'self'`, no frames, `object-src`/`base-uri`/`worker-src` none, `form-action 'self'`) rather
>   than the stand-alone §3.5 policy; page code is in `static/vault/hp/` loaded with SRI (`{% hp_script %}`).
> - **Added 2026-12-20 (151.16 / 151.19, dev/fin-hostproof, vault 0037):**
>   - *Fingerprint pins* (`VaultKeyPin`): trust on first use, per owner and subject, each pin carrying an HMAC-SHA256
>     under a key only the owner's unlocked private key derives (ECDH of the owner's own key pair → HKDF), so a key the
>     server swapped shows as **changed** and a pin it rewrote as **altered**; both block wrapping to that person until
>     the user compares the full fingerprint and accepts it. Pins are not self-signatures of the recipient's key.
>   - *Personal recovery kit*: a 32-byte random code (Base32, shown once, printable) → HKDF-SHA256 → AES-256-GCM wrap
>     of the user's PKCS#8 key (`kit_*` columns of `VaultUserKeypair`); using it needs a step-up and a new passphrase.
>   - *User key-pair rotation*: a pending key pair, an inventory of everything the user holds (item wraps, My Vault
>     items, recovery shares, pins), staged re-wraps in batches, and a finish that refuses while anything is missing
>     (`rotation_incomplete`) and swaps everything in one transaction (old pair superseded).
>   - *Organisational M-of-N recovery*: Shamir over GF(2^8) in `hpcrypto.js` (tested under Node); the recovery private
>     key is split in the administrator's browser, each share sealed to a custodian's key; a reset of a user under a
>     split key needs an open request, releases by other custodians sealed to the requester (never readable by the
>     server), delivery once, and the threshold — the requester combines the key in their browser only.
>   - *My Vault items* (`ProtectedPersonalItem`): owner-only, AAD scope `u<user id>` instead of a customer id; no
>     sharing, no recovery by others except through the owner's own recovery opt-in.
>   - Automated browser run: `scripts/ux/hostproof_browser_run.py` (headless Chromium against a local demo instance).
> - **Not built yet:** browser-side password health checks, extension and mobile host-proof clients.

### 3.1 Client crypto stack

Chosen: **libsodium.js (sumo build)**, `libsodium-wrappers-sumo` 0.8.4 + `libsodium-sumo` 0.8.4, ISC licence,
from the npm registry, vendored under `static/vendor/libsodium/0.8.4/`.

| Candidate | Argon2id | Review status | Licence | Size (unpacked) | Verdict |
|---|---|---|---|---|---|
| libsodium.js sumo 0.8.4 (2026-04-19) | `crypto_pwhash` ALG_ARGON2ID13 | libsodium core independently audited (2017), long field use; JS wrapper is generated by the libsodium author | ISC | wrappers 554 KB + core 1.62 MB (the two browser files are ~1 MB, WebAssembly embedded, asm.js fallback) | **chosen**: one library for Argon2id, X25519 sealed boxes, Ed25519 signatures, XChaCha20-Poly1305 AEAD, generic hash, constant-time compare |
| hash-wasm 4.13.0 | yes | no independent audit found; single maintainer | MIT | 1.8 MB (per-algorithm modules are small) | rejected: Argon2id only, still needs a second library for everything else |
| argon2-browser 1.18.0 | yes | no audit; unmaintained since 2022 | MIT | small | rejected: unmaintained |
| WebCrypto only | no Argon2 | browser vendors | n/a | 0 | used only through libsodium's `getRandomValues`; X25519 in WebCrypto is too recent to rely on |

Organisational recovery splitting: **`shamir-secret-sharing` 0.0.4** (Apache-2.0, zero dependencies, uses WebCrypto
randomness, audited by Cure53 and Zellic in 2024 per its repository), vendored the same way, loaded only on the
recovery-setup page.

Checksum plan (WP-12):
1. Download the tarballs from `https://registry.npmjs.org/libsodium-wrappers-sumo/-/libsodium-wrappers-sumo-0.8.4.tgz`,
   `https://registry.npmjs.org/libsodium-sumo/-/libsodium-sumo-0.8.4.tgz` and
   `https://registry.npmjs.org/shamir-secret-sharing/-/shamir-secret-sharing-0.0.4.tgz` into an empty directory.
2. Verify the registry integrity before extracting:
   - wrappers `sha512-ql7hcgulKZ3ekfa2DGAogcCKsWU0diA/0nArz1CFzh93WQdb46/Kj18ka/Hifq6uA3Ush34Pc6vU/6HXeRwUkg==`
     (shasum `6656a3e7e0551ecce08ddee4bfb501a092eac6fa`)
   - core `sha512-TMtHShQfVVsaxDygyapvUC3o7YsPgXa/hRWeIgzyFz6w5k/1hirGptCxp1U7XwW3rCskaTTYKgV10v86UiGgNw==`
     (shasum `6d4687781fa0ad398af14a7df872d5c27cf8cd31`)
   - shamir `sha512-ui8u/cIg2j16b9on/LH3V/glL6wHdwiTo/Iajzqx0STniBvuOzl6VYUxhrow3waF0dggovJfYiBZSWfTAN4XLQ==`
3. Copy only the browser builds (`dist/modules-sumo/libsodium-wrappers.js`, `dist/modules-sumo/libsodium-sumo.js`,
   the shamir ESM build) and the licence files; record each file's SHA-256 and provenance in
   `static/vendor/VENDORED.md` and in `core/tests/test_vendored_libraries.py`.
4. Templates load them with `integrity="sha384-…"` (first SRI use in the project) and `crossorigin` omitted
   (same origin); a test recomputes the SRI hashes from the files.

### 3.2 Key model

Per user (browser-generated):
- `enc` keypair X25519 (`crypto_box_keypair`), `sign` keypair Ed25519 (`crypto_sign_keypair`).
- Passphrase key `pk = crypto_pwhash(32, passphrase, salt16, opslimit, memlimit, ALG_ARGON2ID13)`; defaults
  `opslimit=3`, `memlimit=256 MiB` (`OPSLIMIT_MODERATE`-class), lowered to 64 MiB only on devices that fail to
  allocate, with the chosen parameters stored. Parameters are versioned (`kdf_version`); on unlock with an old
  version the client re-derives with current parameters and re-wraps (upgrade on unlock).
- Private keys wrapped: `crypto_aead_xchacha20poly1305_ietf_encrypt(sk_enc||sk_sign, AAD="cs0r-hp-kp-1|user_id|kp_version", nonce24, pk)`.
- Recovery kit: a random 32-byte recovery key shown once (Base32 in groups, printable page, never stored); a second
  wrap of the private keys under it.
- Fingerprint: `crypto_generichash(16, "cs0r-hp-fp-1" || pk_enc || pk_sign)`, shown as 8 groups of 4 hex and a
  word list for comparison.
- Self-signature: `sign_sk` signs `(user_id, kp_version, pk_enc, created_at)` so a server-swapped `pk_enc` without
  a matching signature is rejected by clients that pinned `pk_sign`.

Per protected credential:
- Random 32-byte item key `ik`; secret payload JSON `{password, totp_seed, secure_notes, license_key}` encrypted with
  XChaCha20-Poly1305, AAD `"cs0r-hp-1|" + org_id + "|" + record_uuid + "|" + item_key_version`.
- For every recipient: `crypto_box_seal(ik, recipient.pk_enc)`, plus an Ed25519 signature by the wrapping user over
  `(record_uuid, item_key_version, recipient_user_id, recipient_fingerprint, sha256(wrapped))`.
- Recipient public-key substitution defence: each user stores signed pins (`VaultKeyPin`: pinned subject, subject
  fingerprint, signed by the owner's `sign_sk`); before wrapping to a recipient the client compares the directory key
  with the pin, warns on change, and requires explicit re-verification (fingerprint comparison, QR or words) before
  re-pinning. First contact uses trust-on-first-use with a visible "unverified" badge until verified.

### 3.3 Flows

- **Enrol:** strong passphrase (≥ 14 characters and strength score ≥ 3; must differ from the login password, checked
  client-side by never sending either and server-side only via a flag the client sets after comparing locally — the
  server cannot verify this and the document says so), key generation, recovery kit download/print with a
  "I stored it" check, optional organisational recovery consent (§3.4) — all in the browser.
- **Unlock:** derive `pk`, unwrap private keys into memory; auto-lock after the classification's `auto_lock_seconds`
  or on lockdown signal; failed unlocks reported to the server as an event (`hp_unlock_failed`, no secret) for
  detection (§6).
- **Protect a credential:** new credential → encrypt locally, post ciphertext + wrapped keys; existing standard
  credential → client fetches plaintext through the normal `disclose()` path, encrypts, posts, fetches back and
  verifies decryption, then confirms; only then does the server clear the server-readable fields
  (`encrypted_password`, `otp_secret`, `encrypted_notes`, `license_key`) and set `protection='host_proof'`
  (one transaction, audited). Never automatic, never server-side.
- **Share / unshare:** share = a current holder wraps `ik` to the new recipient (after the server's `decide(action=
  'share')` allows it and the recipient has access to the customer). Unshare = delete the recipient's wrapped key,
  then a remaining holder rotates `ik` (new version, re-encrypt, re-wrap to the remaining recipients) and the
  credential is flagged "rotate at source" (the old plaintext may have been seen). The server refuses to deliver
  wrapped keys for a revoked recipient immediately; rotation removes cryptographic access.
- **Rotate user keypair:** new keypair, re-wrap every item key the user holds (client-side, resumable list), old
  keypair marked superseded; other users see a key-change warning for that user.
- Authorization still applies: the server delivers ciphertext and the caller's wrapped key only after
  `decide(action='hp_fetch')` (lockdown, approvals, classification, suspension, audit all apply). Host-proof adds a
  cryptographic layer; it does not replace authorization.
- Approval-gated host-proof entries (implemented, roadmap 151.16): the approval binding is `action='hp_fetch'`,
  `channel='web'` (`vault.approvals.binding_refusal` refuses every other binding for a host-proof entry and `hp_fetch`
  for a server-side entry; break-glass is refused for host-proof entries). `disclose()` claims the single-use approval
  with the conditional UPDATE of `vault.approvals.claim`, writes the durable audit row, then reads the ciphertext, all
  in one transaction; the losing concurrent claim answers 403 `approval_already_used` with nothing recorded.

### 3.4 Recovery

- Personal: the recovery key (kit). Lost passphrase and lost kit = the user's protected credentials are lost unless
  other recipients hold them or organisational recovery was enabled by that user.
- Organisational M-of-N (optional, off by default): an admin generates an organisational recovery keypair in the
  browser; its private key is split client-side with Shamir into N shares (M required), each share encrypted to a
  named custodian's public key and shown/downloadable once; the server stores only the public key and the encrypted
  shares. Each user decides at enrolment (or later, explicitly) whether to wrap their private key to the
  organisational recovery public key; the explanation of what that allows is shown first. An administrator cannot
  turn this on for existing users: it needs each user's unwrapped private key, which only their browser has.
  Recovery = M custodians decrypt their shares in their browsers and combine them in the recovering custodian's
  browser; audited and notified.
- No server-side or superuser path decrypts host-proof data; emergency lockdown recovery and hardware-key recovery do
  not touch host-proof key material.

### 3.5 Pages and CSP

Host-proof pages (enrol, unlock, protected credential detail, sharing, recovery) get their own CSP through
`core.csp_middleware.build_csp_header(..., policy=HOST_PROOF_CSP)`:

```
default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' data:;
connect-src 'self'; font-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none';
object-src 'none'; worker-src 'self'; require-trusted-types-for 'script'; trusted-types cs0r-hp
```

No inline scripts (all JS in `static/vault/hp/*.js`, loaded with SRI), no third-party scripts, no analytics.
`'wasm-unsafe-eval'` is needed for libsodium's WebAssembly; `'unsafe-eval'` is not allowed. Responses are `no-store`;
decrypted values live only in JS variables, are cleared (`sodium.memzero` on typed arrays) on lock, never put in DOM
attributes, URLs, `localStorage`/`sessionStorage`/IndexedDB, cookies or error reports. Copy-to-clipboard clears the
clipboard after 30 s where the browser allows.

### 3.6 What the server stores, and why it cannot decrypt

Stored: `pk_enc`, `pk_sign`, fingerprint, self-signature, KDF parameters and salt, private keys wrapped under the
passphrase key and under the recovery key (and optionally under the organisational recovery public key), item
ciphertext, item keys sealed to recipients' X25519 public keys, signatures, pins, encrypted Shamir shares. To
decrypt any item the server would need an X25519 private key, which exists in plaintext only in a browser's memory
after the user typed the passphrase or recovery key (neither is ever sent), or after M custodians combined shares in
a browser. Brute force of the passphrase wrap is bounded by Argon2id cost and passphrase strength. Tests assert that
no request body, log line, audit row, database column or job payload contains the test passphrase, the private key
or the plaintext (WP-19).

**Residual risk:** whoever controls the server can serve modified JavaScript that captures the passphrase or
plaintext the next time a user unlocks. SRI does not help when the page that carries the SRI hashes is served by the
same origin. This is stated in the user and administrator documentation and in the UI enrolment text. Host-proof
protects stored data against database theft, backups, superusers and a server compromised while no user unlocks; it
does not protect against an active server compromise during use or against a compromised browser.

### 3.7 Exclusions

Host-proof credentials: `server_use_allowed=False` (no server-side breach check, no netconfig collector, no
integration use, no AI, no export plaintext, no extension autofill or mobile until those clients implement the same
crypto); lists show them with a lock badge; the dashboard runs password health checks in the browser on unlock and
reports only "checked / not checked" to the server, never scores or hashes. A credential an integration must use is
classified `service` (separate classification flag, never host-proof, least privilege, documented).

---

## 4. Classifications (Phase 4)

### 4.1 Model

- `Password.classification` CharField: `standard` (default), `sensitive`, `privileged`, `critical`; plus
  `Password.usage` = `human` (default) / `service` (integration credential that the server must read).
- `Password.policy_overrides` JSON (stricter-only, §1.3) and `Password.protection` = `server` / `host_proof`.
- `VaultClassificationPolicy(organization NULL|FK, classification, settings JSON, mandatory_fields JSON, updated_by,
  updated_at)`, unique `(organization, classification)`.
- `VaultSecuritySettings` (single row): `single_admin_mode`, detection mode, business hours default, notification
  routing, ticket queue, policy generation is separate (§7.3).
- Existing credentials keep `standard` and their `requires_reveal_approval` flag, which maps to
  `approval_required=True` as a credential override. **No automatic reclassification.** The review wizard (§13)
  suggests classifications from type and title (e.g. `windows_ad` domain admin, `ssh_key`, `api_key`) and applies
  only what the administrator confirms, after a check that every affected credential still has at least one user who
  can satisfy the new policy (an approver for two-person approval, an enrolled hardware key where required).

### 4.2 Default policy table (from the owner's specification)

| Setting | Standard | Sensitive | Privileged | Critical |
|---|---|---|---|---|
| Existing authorized vault access | yes | yes | yes | yes |
| Encrypted storage, complete auditing | yes | yes | yes | yes |
| `auto_lock_seconds` | 900 | 300 | 60 | 60 (and fresh auth per disclosure) |
| `mfa_required` | no | **yes** | yes | yes |
| `fresh_auth_seconds` | none | 300 (fresh authentication) | 60 (fresh authentication) | **0 = each disclosure** |
| `bulk_export_allowed` | yes | **no** (default) | no | **no (mandatory floor)** |
| `export_allowed` | yes | yes | **no** (default) | no |
| `api_allowed` | yes | yes | **no** (default) | **no ordinary API access** |
| `host_proof_default` | no | no | **yes for new human-use** | **yes for human-use** |
| `hardware_key_required` | no | no | optional (off) | optional (off) |
| `notify_on_access` | no | no | **immediate** | yes |
| `notify_admins` | no | no | no | **immediate administrator notification** |
| `single_use_authorization` | no | no | no | **yes** |
| `approval_required` / `approvers_required` | no / 0 | no / 0 | no / 0 | **yes / 2 (two-person)** |
| `reason_required` | no | no | no | **yes (mandatory)** |
| `ticket_required` | no | no | no | optional (off) |
| `break_glass_allowed` | yes | yes | yes | no (default) |

Single-administrator installations: two-person approval cannot be met. `single_admin_mode` (explicit, warned in the
wizard and on the dashboard) lets Critical fall back to "self-approval with mandatory reason, 15-minute delay and
notification" and is shown as a score deduction; it never activates automatically.

---

## 5. Hardware security keys (Phase 5)

### 5.1 What exists

`accounts/webauthn.py` (in-house CBOR/COSE verifier, ES256 and RS256, attestation formats `none` and `packed`
parsed, `attestation_trusted` always False), `accounts/passkeys.py` (session challenges, 300 s TTL, popped before
check = single use; `last_challenge_hash` on the credential; UV required for step-up; sign-count regression → clone
warning and sign-out), `PasskeyCredential` (`aaguid`, `attestation_format`, `backup_eligible`, `backup_state`,
`clone_warning`, `sign_count`). Registration requests `attestation: 'none'`.

### 5.2 Approved authenticators

- `ApprovedAuthenticator(aaguid unique, name, attestation_required bool, trust_roots_pem text, notes, added_by,
  added_at, enabled)` in `accounts`, administered at Administration → Security → Security keys (UI, no environment
  variables). Administrators add an AAGUID with the vendor's published attestation root certificate (pasted PEM or
  an uploaded FIDO Metadata Service BLOB file processed offline; no network call is required).
- Security-key enrolment is a separate button ("Register a security key") that requests
  `attestation: 'direct'`, `authenticatorAttachment: 'cross-platform'`, `residentKey: 'discouraged'`,
  `userVerification: 'required'`. Ordinary passkey registration is unchanged (`none`).
- New verifier code (`accounts/webauthn_attestation.py`) verifies `packed` (full x5c) and `fido-u2f` attestation
  against `trust_roots_pem` with `cryptography.x509` (chain, signature, `id-fido-gen-ce-aaguid` extension equals the
  credential AAGUID, basic constraints). `tpm`, `android-key`, `apple` formats are recorded but treated as
  unverified.
- New `PasskeyCredential` fields: `attestation_verified` (bool), `attestation_chain_fingerprint`, `transports`,
  `hardware_class` (`unverified`, `approved_attested`, `approved_manual`), `approved_by`, `approved_at`,
  `revoked_at`, `revoked_by`, `revocation_reason`.
- A credential is an **approved hardware key** only when `backup_eligible` and `backup_state` are false, not
  revoked, no clone warning, and either (a) its AAGUID is approved and attestation verified against that entry's
  roots (`approved_attested`), or (b) the entry allows `attestation_required=False` and an administrator approved
  this specific credential after an in-person check (`approved_manual`, shown as weaker). Being non-synchronised
  alone never qualifies (fixes codex concern #3).

### 5.3 Enforcement levels

`HardwareKeyRequirement(scope, user, role, organization, classification, password, created_by, created_at)` where
`scope` ∈ `user`, `role`, `customer`, `classification`, `credential`; plus the global mode in
`VaultSecuritySettings.hardware_keys` = `disabled` (default) / `optional` / `enforced_by_rules`. `decide()` adds
`hardware_key` to the requirements when any matching row exists and the mode is `enforced_by_rules`, or the
classification policy sets `hardware_key_required`. Nothing turns enforcement on automatically; adding a rule shows
the users who would be locked out (no approved key enrolled) and requires confirmation.

### 5.4 Step-up proof

`tech_access.protected.mark_fresh_auth` records `{at, via, credential_pk, hardware_class, single_use_id}`.
`decide()` accepts the hardware factor only when `hardware_class` is approved, the credential is still approved and
not revoked (checked on use, so revocation applies immediately), and the stamp is within the window; Critical
consumes the stamp (`single_use_id` claimed by deleting it from the session in `disclose()`). Challenge replay is
already prevented (session-bound single-use challenge plus `last_challenge_hash`); WP-07 adds a test for replaying a
captured assertion.

### 5.5 Revocation, replacement, recovery

Revocation (user or admin, step-up, audited, notification) sets `revoked_at`; replacement = enrol a new key, then
revoke. Lost all keys: an administrator with `vault_security_admin` and step-up creates a time-limited
`HardwareKeyExemption(user, until ≤ 24 h, reason)` approved by a second administrator (or the single-admin
procedure with delay); exemptions never touch host-proof material. Physical-key tests cannot run in this environment
and are recorded as pending in PROGRESS.md; automated tests use synthetic attestation objects signed by a test CA.

---

## 6. Suspicious access detection (Phase 6)

### 6.1 Rules

`VaultDetectionRule(key, enabled, mode monitor|enforce, threshold, window_seconds, action alert|suspend|incident|
step_up|throttle, suspend_seconds, severity, applies_to_channels)` seeded with the spec defaults:

| key | default |
|---|---|
| `reveal_burst_alert` | 10 human disclosures / 300 s → alert (medium) |
| `reveal_burst_suspend` | 25 human disclosures / 900 s → suspend disclosures 900 s (high) |
| `customer_spread` | 5 distinct customers / 300 s → incident (high) |
| `hp_unlock_failures` | 5 failed host-proof unlocks / 600 s → step-up + throttle |
| `critical_after_hours` | Critical disclosure outside business hours → immediate notification; optional approval |
| `new_device` | disclosure from an unrecognised device → step-up per policy |
| `emergency_access` | break-glass, exemption, lockdown recovery → immediate notification to security admins |
| also monitored | rapid copy (client event), customer switching, failed MFA/step-up, API/extension/TOTP volume (separate metrics, higher thresholds), bulk export attempts, unauthorized attempts, privilege changes (role/permission audit actions), policy changes, key changes |

All thresholds editable in the UI (Security → Vault Security → Detection); `monitor` mode records incidents without
suspending.

### 6.2 Worker-safe counters without global locks

- `VaultAccessCounter(actor_id, metric, bucket (minute, aligned), count)`, unique `(actor_id, metric, bucket)`,
  index `(actor_id, metric, bucket)`. Increment = `UPDATE … SET count = count + 1 WHERE actor_id=… AND metric=… AND
  bucket=…`; if it updated 0 rows, `INSERT` and on `IntegrityError` retry the UPDATE once. No row is shared between
  actors, so there is no global hot row; on SQLite the statements run inside the disclosure's existing write
  transaction.
- Window count = `SUM(count)` over `bucket >= now - window` (≤ 15 rows for a 15-minute window).
- Distinct customers: `VaultCustomerTouch(actor_id, organization_id, bucket)` unique insert-ignore;
  `COUNT(DISTINCT organization_id)` over the window.
- Pruning: scheduler task `vault_detection_prune` deletes buckets older than 24 h.
- Evaluation runs after commit; it reads the windows and creates incidents/suspensions. Duplicates are prevented by a
  unique `dedupe_key` (`rule:actor:window_start`) on `VaultSecurityIncident` and `VaultSuspension`: concurrent
  evaluators race on the INSERT, the loser gets `IntegrityError` and only bumps `last_seen`/`occurrences` with an
  `F()` update. No notification storm: one notification per incident; repeats within the incident's open period
  update the incident and are summarised in a digest at most every 15 minutes.

### 6.3 DoS resistance and automated activity

Only the actor's own **successful** disclosures, own failed host-proof unlocks and own step-up failures count toward
the actor's suspension. Failed attempts by anyone else (wrong customer, wrong credential, unauthenticated) are
counted against the attempting actor or source IP, never the target user. Suspension is scoped: by default it
blocks the channel that tripped the rule plus `web` disclosures, not metadata access or login; an administrator
lifts it from the incident page. `purpose='automated'` (`server_use`, integration sync, scheduled breach scan) and
extension autofill metadata are separate metrics that never count toward human thresholds; extension TOTP codes have
their own metric and threshold.

### 6.4 Incidents and integration

- `VaultSecurityIncident(severity low|medium|high|critical, status open|acknowledged|resolved, rule_key, actor_id
  (int, no FK cascade), organization (FK, nullable = install-wide), dedupe_key unique, first_seen, last_seen,
  occurrences, summary (no secrets), acknowledged_by/at, resolved_by/at, resolution, ticket (FK nullable),
  lockdown (FK nullable))` and `VaultIncidentNote(incident, author, body, created_at)`.
- Who sees them: users with the new permission `vault_security_view` (customer-scoped incidents need it in that
  customer; install-wide ones need it install-wide); acting needs `vault_security_admin`.
- Notifications (`vault/notify.py`), all after commit, all without plaintext or secret-derived data:
  - email via `core.mailer.send_to_recipients` to security admins (users holding `vault_security_admin`), falling
    back to superusers;
  - in-app: a `core/system_warnings.py` provider `_warnings_from_vault_security` (open high/critical incidents,
    active lockdowns, audit chain status) plus a count in `core/notifications.py` `_counts` for security admins;
    web push via `psa.webpush.notify_user`;
  - webhooks: new events `vault.incident.opened`, `vault.incident.resolved`, `vault.lockdown.activated`,
    `vault.lockdown.recovered` added to `core/webhook_events.SUPPORTED_EVENTS`; fired per organization for
    customer-scoped incidents; install-wide ones are not sent to customer webhooks (they would reveal other customers'
    activity) and go to audit shipping instead;
  - tickets: optional (`VaultSecuritySettings.ticket_queue`, minimum severity); created with the existing pattern
    (`mdm/tickets.py`), internal queue, title and ids only;
  - when the `security_alerts` module is enabled, high/critical incidents are mirrored as a `SecurityIncident` with a
    link back (one-way, optional);
  - Customer 360: open vault incidents count for that customer, linked to the filtered incident list.

---

## 7. Emergency lockdown (Phase 7)

### 7.1 Model

`VaultLockdown(scope install|customer|user|credentials|classification|api|extension|mobile, organization FK null,
target_user FK null, classification null, reason, activated_by, activated_at, activation_generation, recovered_at,
recovered_by, recovery_method console|ui, incident FK)` and `VaultLockdownTarget(lockdown, password)` for selected
credentials. Active = `recovered_at IS NULL`. Rows are never deleted.

### 7.2 Activation

Permission `vault_security_admin` (install-wide for install/API/extension scopes, in the customer for customer
scope), fresh authentication (step-up within 60 s), typed confirmation (`LOCK` plus the scope name), and the recovery
instructions shown on the page before the button. One transaction: insert lockdown (+ targets), bump the policy
generation, then scoped side effects:

- revoke matching `WebExtensionAuthToken`s (scope user/customer via token user/org pin; install/extension: all);
- cancel pending and unused approved `VaultRevealRequest`s, expire grants and checkouts in scope;
- end vault unlock state: bump `VaultSessionGeneration` (the session stamp is compared, so every fresh-auth and
  host-proof unlock in scope becomes invalid; host-proof pages poll `/vault/hp/state/` every 30 s and on focus, and
  wipe keys when told `locked`);
- API and mobile tokens are not revoked (they serve non-vault functions) but every vault action through them is
  denied by `decide()`;
- pause rotation and migration jobs and server-side secret jobs in scope (`server_use` denied);
- create a `VaultSecurityIncident` (critical), notify (§6.4), write the audit row (durable, fail closed: no audit,
  no lockdown — lockdown is the one action where we prefer an available audit; if the audit system is down the
  console command still works and logs to `audit.degraded`);
- build the affected-credential review list (§7.5).

### 7.3 Every worker, every channel, cheap

`VaultPolicyGeneration` (single row, `value` BigInt, same pattern as `accounts.AuthzGeneration`): bumped with
`F('value') + 1` on lockdown activation/recovery, classification policy changes, hardware-key rule changes and
detection settings changes. `decide()` reads it once per request with one primary-key SELECT (no lock) and keeps a
per-process snapshot of active lockdowns and policies keyed by the generation, so a change applies on the very next
request on every worker and across restarts (it is in the database). `disclose()` re-reads it inside its
transaction (§1.2). On SQLite, writes serialize, so a disclosure transaction that commits after the lockdown commit
has re-read the new generation; a disclosure whose transaction committed before the lockdown commit completed is
recorded and appears on the review list. On MySQL the re-read narrows the window to the statements between the
re-read and the commit; documented.

### 7.4 Recovery

- `manage.py vault_lockdown status|activate --scope … |recover --id N --confirm-recovery`. Recovery requires the
  server console **and** the lockdown recovery code: generated when lockdown is first enabled in the wizard, shown
  once, stored only as an Argon2id hash in `VaultSecuritySettings` (separately secured; the operator keeps it
  offline). Narrow scopes (user, credentials) may also be lifted in the UI by a security admin other than the
  activator, with step-up; install and customer scopes are console-only by default (configurable to UI with
  two-person confirmation).
- Recovery sets `recovered_at`, bumps the policy and session generations, writes audit, notifies. It never restores
  revoked extension tokens, cancelled approvals, expired grants or old sessions; users must authenticate again
  (session generation) and re-pair extensions. No universal password; nothing in recovery can decrypt host-proof data.

### 7.5 Review list and rotation workflow

`vault_lockdown review --id N` and the lockdown page list every credential in scope disclosed in the 30 days before
activation (from the audit log, by `record_uuid`/object id), with who and when, and create
`VaultRotationTask(password, lockdown, status open|rotated|not_needed, assigned_to, completed_by/at, notes)` rows;
the dashboard tracks them. Rotation at the source system is manual; the task records that it was done (and a new
secret saved) — Clientst0r never changes third-party passwords itself. Limitations shown in the UI: anything already
disclosed, copied, synced to clients or cached cannot be recalled.

---

## 8. Metadata encryption (Phase 8)

| Field | Default | Search |
|---|---|---|
| `Password.notes` (ordinary notes) | **encrypted** (purpose `notes`) | not searchable (option: none) |
| `Password.username` | configurable, default **encrypted + blind index** | exact match (normalised lower-case) |
| `database_host`, `database_name`, `ssh_host`, `email_server`, `domain` | encrypted + blind index | exact match |
| `database_port`, `ssh_port`, `email_port`, `database_type` | plaintext (low sensitivity, needed for display/sort) | as today |
| `title`, `url` | plaintext (lists, autofill host match) | as today; option to encrypt `url` with a host-only blind index |
| `license_key`, `otp_secret`, `encrypted_notes` | encrypted (already), moved to v3 | none |
| `custom_fields` keys marked sensitive (`VaultSensitiveFieldKey` list, name pattern from `secret_fields.SECRET_NAME_RE`) | encrypted per key | none |
| Credential history (old secrets) | encrypted v3, purpose `history` | none |
| Recovery codes | stored in `encrypted_notes` or a sensitive custom field | none |

- Blind index: `HMAC-SHA256(bidx_key(org, field), normalise(value))` truncated to 16 bytes, column `<field>_bidx`,
  indexed. Per-customer keys mean equal values in different customers do not match. Equality leakage is documented.
- Settings per field (`VaultMetadataPolicy`): `plaintext`, `encrypted_exact`, `encrypted_none`; changing a setting
  starts a resumable job (§2.7 machinery).
- Search (vault list, global search, Ctrl+K, REST `search`, mobile `q`): plaintext fields use `icontains` as today;
  encrypted fields match only exact values through the blind index; mobile's notes search is removed.
- Legacy plaintext TOTP (`otpauth://` stored unencrypted, re-encrypted lazily in `get_otp_secret`): a migration
  command finds and encrypts every such row (no lazy write on read in v3), and the report counts what remains.
- `vault_crypto_report` (command and dashboard panel): counts of unencrypted, legacy-format and v3 values per field
  and per customer; never values, never lengths or hashes.

> **As built (2026-12-20, 151.17, vault 0038), deviations from the table above:**
> - Notes are **not** encrypted by default: an install-wide vault security administrator chooses on Vault Security →
>   Metadata protection (step-up, audited) whether notes are encrypted (then not searchable) and which of username,
>   database host / name, SSH host, email server and domain are encrypted with an exact-match blind index. Defaults
>   stay in clear so an upgrade changes nothing; existing rows are converted only by
>   `manage.py vault_protect_metadata` (dry run by default, `--apply`, `--decrypt-all`; audited, read back).
> - Values use the existing `enc2$` envelope (APP_MASTER_KEY, AAD `vault.Password.<field>`, not row-bound) rather
>   than v3 purposes; `rotate_encryption_key` re-seals them and recomputes the indexes.
> - Blind index: HMAC-SHA256 under `HMAC(derive_key('cs0r-bidx-v1'), '<customer>|<field>')`, 16 bytes (32 hex) of
>   the NFKC / lower-case / trimmed value. A sealed value is never matched by substring (no ciphertext search).
> - No `VaultSensitiveFieldKey` for custom fields and no `VaultPasswordHistory`: the vault keeps no credential
>   history, so there was nothing to encrypt (`vault.tests_metadata.CredentialHistoryTests` fails if one appears).
> - Mobile search no longer matches notes at all; REST `search` uses the same blind-index rule.

---

## 9. Approvals, grants and checkout (Phase 9)

Extend `VaultRevealRequest` (`vault/models.py:796`):

- binding columns: `organization` (copied, must equal the credential's), `channel` (default `web`; `any` only when
  the requester asked for it and policy allows), `action` (`reveal_password`, `reveal_license_key`,
  `reveal_secure_notes`, `totp_code`, `totp_seed`, `hp_fetch`), `ticket` FK, `grant_type` (`single_use`, `window`,
  `checkout`), `window_ends`, `approvals_required`, `consumed_channel`;
- `VaultApprovalDecision(request, approver, decision, notes, decided_at)`, unique `(request, approver)`; the request
  becomes `approved` when the count of distinct approve decisions by users other than the requester reaches
  `approvals_required`, inside one transaction with a conditional UPDATE on `status='pending'`;
- consumption: `claim_approval` becomes one conditional UPDATE with
  `password, requester, organization, channel IN (channel, 'any'), action, status='approved', revealed_at IS NULL,
  expires_at > now` → only one concurrent reveal can claim; TOTP codes now consume or require a `window` grant
  (fixes INVENTORY G-02);
- self-approval blocked for every role, including superusers in single-admin mode unless the documented fallback is
  on;
- break-glass: governed by `break_glass_allowed` (off for Critical by default), refused during any matching lockdown,
  rate-limited, always a critical notification and an incident to review;
- `VaultAccessGrant(password, user, granted_by, starts, ends, channels, reason, revoked_at)` for time-limited access;
  `VaultCheckout(password, user, checked_out_at, due_at, checked_in_at, rotate_on_checkin)`; a scheduler task
  `vault_grant_sweep` expires grants, approvals and checkouts and records it;
- offboarding: `vault_offboarding_report(user)` lists every credential the user disclosed (audit log), held host-proof
  keys for, or had grants on; one action revokes grants, approvals, extension tokens and host-proof recipient
  entries, and opens `VaultRotationTask`s;
- access review: per customer, who can reveal which classification, last disclosure, with confirm/revoke actions
  (builds on Phase 111 access reviews where present).

Host-proof sharing stays cryptographic (§3.3): an approval lets the server hand out the requester's wrapped key only
if one exists; it cannot create one.

---

## 10. Audit tamper evidence (Phase 10)

### 10.1 Chain key

`audit/chain.py` already seals `AuditLog` rows with an HMAC chain (`chain_seq`, `chain_mac`, `chain_kid`) under a key
derived from `APP_MASTER_KEY`, with `verify` and `tick`. WP-11 adds an audit key source: when the root key file has an
`audit_keys` entry, new rows are sealed with it (new `chain_kid`); old kids stay verifiable from
`APP_MASTER_KEY`/`APP_MASTER_KEY_PREVIOUS`. The audit key is separate from the encryption keys.

### 10.2 Fields

Every vault audit row's `extra_data` carries: `channel`, `action`, `record_uuid`, `classification`, `auth_method`
(`password+otp`, `passkey`, `hw_key`, `api_key`, `mobile_token`, `extension_token`), `device_id` (hash of the device
cookie), `ticket_id`, `reason` (truncated, never secret), `result`, `correlation_id` (existing X-Request-ID),
`policy_generation`, `approval_id`. Timestamp, user, organization, IP and user agent are existing columns. A test
scans audit rows written by the vault test suite for the synthetic secrets.

### 10.3 Verification, warnings, retention, forwarding

`manage.py audit_chain verify` exists; WP-11 adds the Vault Security page panel (last verification, result, first
broken sequence), a scheduled verification (daily) and a system warning on failure. Retention:
`AuditRetentionPolicy` per action class (vault disclosure default 7 years; pruning uses the existing
`prune_before`, which keeps the chain verifiable from a signed checkpoint). Syslog/SIEM: existing `AuditShipTarget`
(RFC 5424 over TLS, HTTPS NDJSON, HEC); vault events are tagged so receivers can filter. High-risk disclosures already
fail closed when the audit write fails (`DisclosureAuditError`); WP-11 makes lockdown, policy changes, key changes
and approvals use the same durable path.

Claim limits: an attacker holding the server and the audit key can rewrite the chain from any point; detection then
relies on the remote copy. Documented, never called immutable.

---

## 11. AI and integration boundary (Phase 11)

- `vault/ai_boundary.py`: the only serializer any AI feature may use for vault data, returning an allowlisted dict
  (`id`, `title` only when the credential is `standard`, `password_type`, `classification`, `has_totp` boolean,
  `expires_at`, `customer`). Never username, URL, notes, hosts, secrets, or anything for host-proof credentials.
- Every AI entry point in [INVENTORY.md § AI](INVENTORY.md#ai-and-automated-processing) must build prompts from
  allowlisted serializers; WP-16 adds a test that patches the AI client and asserts the prompt contains none of the
  synthetic vault values across all entry points.
- `psa_ai/services/secret_scrub.py` currently decrypts every password (and license key) to scrub AI requests —
  forbidden by the spec. Replace with structural exclusion (vault data never enters prompts) and keep regex scrubbing
  of free text as a secondary net, without decrypting vault entries.
- Queued/background jobs carry ids only; workers call `decide(channel='system')` before any decrypt.
- Integration credentials (`integrations.*Connection.encrypted_credentials`, SMTP, LDAP, OIDC, webhooks, backup
  destinations — the `secret_fields` users) are a separate class: not vault entries, admin-only views, never revealed
  in the UI after save, never sent to AI; their key source moves from `APP_MASTER_KEY` to a root-file-derived key in
  a later optional package (WP-05c) with the same migration discipline.
- Support/diagnostic bundles and telemetry: exclude vault tables, the root key path and `.env`; a test builds the
  bundle and greps for synthetic values.

---

## 12. Vault Security dashboard (Phase 12)

Navigation: **Security → Vault Security** (`/vault/security/`), linked from the Password Vault header, Administration,
Security settings, Customer 360 (customer filter) and customer security reports. Permission `vault_security_view`.
Compact layout: one score strip, a two-column grid of panels, tables with drill-down; existing page header and design
tokens, light/dark, phone layout.

Score 0–100 (higher is better, labelled to avoid confusion with the Threat & Exposure risk score), computed by
`vault/scoring.py` from weighted checks, each producing `pass`, `fail` (with deduction and explanation and a
remediation link) or `unknown` (no deduction claimed as a pass; unknown checks are listed and lower the "coverage"
indicator). Inputs: encryption coverage (v3 share), host-proof coverage of Privileged/Critical human-use credentials,
classification breakdown, weak/reused/compromised/expired/stale passwords (existing strength score, breach checks,
`expires_at`, `updated_at`; reused detection uses per-customer blind-index HMACs of passwords computed during
migration and on write, never plaintext comparison across requests; host-proof ones are `unknown` unless checked
locally), legacy-format count, privileged lacking required protection, users without MFA, hardware-key enrolment,
recent incidents, active suspensions and lockdowns, pending approvals, last key rotation, last recovery
verification, audit integrity status, rotation tasks. Filters: customer, technician, classification, date, status.
Remediation actions are links to the existing pages or safe one-click actions with confirmation (start a rotation
job, open rotation tasks, request classification review).

## 13. Security setup wizard (Phase 13)

`/vault/security/setup/`, steps exactly as the spec's 13, each a short page with "why", "what changes", compatibility
warnings (lists the affected users, integrations, API keys and extension tokens before saving) and the profile
(Standard / Enhanced / Maximum Security / Custom) pre-filling classification policies, detection mode, hardware-key
mode and host-proof defaults. Steps that can cause permanent loss (enabling envelope writes, host-proof defaults,
organisational recovery off) require a recorded `VaultRecoveryVerification` first. State in
`VaultSetupProgress` (single row, per step status), resumable.

## 14. Backup, recovery and migration tooling (Phase 14)

`manage.py vault_migrate preflight|dry-run|run|status|verify|rollback`:

- preflight: key file present and permissions, kit verified, backup taken in the last 24 h and verified by restoring
  it into a temporary SQLite database and decrypting a sample (`core.backup` + `vault_keys verify-kit`), record
  counts, legacy formats per field, rows that fail to decrypt today (listed by uuid, error class);
- dry-run: runs the batch logic inside a transaction that is rolled back, reports counts and failures;
- run: creates `legacy_to_v3` jobs per customer (§2.7), resumable, idempotent (skips `crypto_version=3`), batch
  transactions, verification per record; originals are kept in `VaultLegacyCiphertext(record_uuid, purpose, value,
  created_at)` until `verify` succeeds and the operator runs `vault_migrate finalize` after a further backup; even
  then the legacy keys are not deleted;
- rollback: restores `VaultLegacyCiphertext` values and `crypto_version=2` for records not modified since migration;
  refused otherwise, with a list;
- host-proof migration is never server-side (§3.3); the tool only reports candidates.

**Implementation notes (WP-18 / WP-05c, 2026-12-15).** (1) `vault/migration_tools.py` + `manage.py vault_migrate
status|preflight|dry-run|writes-on|run|run-jobs|pause|resume|cancel|verify|rollback` + Vault -> Vault Migration. Every
step is recorded as a `VaultMigrationRun` (counts, record uuids / row keys and error classes only) and audited
(`require_security_audit`, fail closed). (2) Preconditions: `run` and `writes-on` need a passing preflight from the last
24 h (key store ready and recorded, kit current, a backup file — the newest `clientst0r_backup_*` archive or
`--backup FILE` — or a successful off-host backup from the last 24 h, nothing unreadable) and a passing dry run after
it. The backup is referenced (path, size, time, SHA-256), not yet restored into a temporary database. (3) The dry run is
the engine's dry-run jobs (`legacy_to_v3` and `fields_to_v3`), run by the scheduler or `run-jobs`; it writes only job
rows. (4) `run` switches `envelope_writes` / `field_writes` on and starts one `legacy_to_v3` job per customer / Personal
vault owner and one `fields_to_v3` job per integration secret column. `fields_to_v3` reads raw column values, keeps its
cursor in `cursor_key` (UUID-keyed tables), and applies with a conditional `UPDATE … WHERE column = old value` + read-
back; an edit in between is a conflict, retried in the next batch or pass. (5) Rollback is refused while migration jobs
are unfinished; it switches both write switches off, restores the kept legacy copy of every v3 entry whose current
plaintext equals that copy (conditional update + read-back), lists the rest (changed or created since; they stay
readable on v3), and re-seals `enc3$` values to `enc2$`. (6) `finalize` (disabling legacy reads) is not built.
(7) `enc3$` values: `enc3$<kid>$base64(0x03 | nonce | AES-256-GCM ct+tag)`, key HKDF-SHA256(root key, info
`cs0r-field-secrets-v3`), AAD `cs0r-enc3|<kid>|<column AAD>`; a missing root key raises `FieldKeyUnavailable` (the
transparent field keeps the ciphertext, never blanks or re-seals it). `vault.Password.license_key` is excluded (its
envelope-v3 value sits inside the `enc2$` column layer).

Recovery kits: root key kit (§2.2), user host-proof kits (§3.4), organisational recovery shares (§3.4). The
documentation explains capabilities and limits before enrolment.

---

## Data model

Migration numbers are pre-assigned so packages can be built in parallel; each depends on the previous number in its
app. If a package lands before its predecessor, it rebases its migration onto the latest landed one and keeps its
number range; `manage.py makemigrations --check` must pass on every merge.

| App | Migration | Model / field | Owner |
|---|---|---|---|
| vault | 0019_security_state | `VaultPolicyGeneration`, `VaultSessionGeneration`, `VaultLockdown`, `VaultLockdownTarget`, `VaultSuspension`, `VaultSecurityIncident`, `VaultIncidentNote`, `VaultAccessCounter`, `VaultCustomerTouch`, `VaultSecuritySettings`; drops orphan codex tables if present | WP-03 |
| vault | 0020_keystore | `VaultRootKeyRef`, `VaultRecoveryVerification`, `VaultCryptoState` | WP-04 |
| vault | 0021_record_uuid, 0022_record_uuid_populate, 0023_record_uuid_unique | `Password.record_uuid`, `PersonalVault.record_uuid`, `crypto_version` on both | WP-05a |
| vault | 0024_envelope_keys | `VaultCustomerKey`, `VaultDataKey` | WP-05a |
| vault | 0025_rotation_jobs | `VaultKeyRotationJob`, `VaultLegacyCiphertext` | WP-05b |
| vault | 0026_classification | `Password.classification`, `usage`, `protection`, `policy_overrides`; `VaultClassificationPolicy` | WP-06 |
| vault | 0027_approvals | `VaultRevealRequest` binding columns, `VaultApprovalDecision`, `VaultAccessGrant`, `VaultCheckout` | WP-08 |
| vault | 0028_detection | `VaultDetectionRule` (+ seed), `VaultBusinessHours`, `VaultKnownDevice` | WP-09 |
| vault | 0029_lockdown_tasks | `VaultRotationTask`, recovery-code hash field on `VaultSecuritySettings` | WP-10 |
| vault | 0030_host_proof | `VaultUserKeypair`, `ProtectedSecret`, `ProtectedSecretKey`, `VaultKeyPin` | WP-12 |
| vault | 0031_host_proof_recovery | `VaultOrgRecoveryKey`, `VaultRecoveryShare`, user recovery wrap fields | WP-13 |
| vault | 0032_metadata | `Password.notes` → encrypted column, `*_bidx` columns, `VaultMetadataPolicy`, `VaultSensitiveFieldKey`, `VaultPasswordHistory` | WP-15 |
| vault | 0033_setup | `VaultSetupProgress`, `AuditRetentionPolicy` lives in audit | WP-17 |
| accounts | 0082_vault_security_permissions | new permissions `vault_security_view`, `vault_security_admin`, `vault_export` on role templates (default off) | WP-03 |
| accounts | 0082_hardware_keys | `ApprovedAuthenticator`, `PasskeyCredential` attestation/hardware/revocation fields, `HardwareKeyRequirement`, `HardwareKeyExemption` | WP-07 |
| audit | 0006_retention_policy | `AuditRetentionPolicy`; no change to `AuditLog` columns | WP-11 |
| core | 0147 / 0148 / 0149 / 0150 | `ScheduledTask` choices `vault_rotation_tick` (WP-05b), `vault_detection_prune` (WP-09), `vault_grant_sweep` (WP-08), `vault_audit_verify` (WP-11) | as listed |

Heads on 2026-12-13: vault 0018, accounts 0080, audit 0005, core 0146. Other branches may claim accounts 0081+,
audit 0006+ or core 0147+ first; re-check before creating a migration.
