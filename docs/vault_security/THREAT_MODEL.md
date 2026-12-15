# Vault threat model

Scope: the Clientst0r credential vault (customer credentials, personal vault, TOTP seeds, license keys, secure notes,
approvals, browser extension tokens) after the hardening programme described in [ARCHITECTURE.md](ARCHITECTURE.md).
Written 2026-12-13, before implementation; every "covers" statement is a design goal until the matching work package
ships and its tests pass. Nothing here claims certification, verified zero knowledge or immutability.

## Assets

| Asset | Where it lives | Notes |
|---|---|---|
| A1 Standard credential secrets (passwords, license keys, secure notes, TOTP seeds) | Database, encrypted (today under `APP_MASTER_KEY`; after WP-04/05 under per-credential DEKs wrapped by per-customer KEKs wrapped by the root key) | Server can decrypt by design (needed for reveal, autofill, breach checks, integrations). |
| A2 Host-proof credential secrets | Database, client-side encrypted (WP-12/13) | Server holds only ciphertext and wrapped keys it cannot unwrap. |
| A3 Credential metadata (title, username, URL, hosts, ports, notes, custom fields) | Database; plaintext today except secure notes and license key; selected fields encrypted after WP-15 | Needed for search and lists; partial protection only. |
| A4 Root key file | Local file outside the database (`/etc/clientst0r/vault-root.key` or configured path), 0600 | Plus the passphrase-encrypted recovery kit held offline. |
| A5 Legacy `APP_MASTER_KEY` (+ `_PREVIOUS`) | `.env` / `APP_MASTER_KEY_FILE` | Remains readable during migration; still protects integration credentials and other `secret_fields` users. |
| A6 User host-proof key material | Browser memory (unwrapped, short-lived); database (private key wrapped by a passphrase-derived key) | Passphrase never sent. |
| A7 Authorization state | Roles, memberships, access rules, approvals, grants, checkouts, lockdowns, suspensions | Integrity matters as much as secrecy. |
| A8 Audit trail | `audit.AuditLog` with hash chain (WP-11), optional syslog copy | Evidence for incident response. |
| A9 Sessions and bearer tokens | Django sessions, API keys, mobile tokens, extension tokens (hashed) | |
| A10 Recovery material | Root key recovery kit; user host-proof recovery kits; optional M-of-N organisational recovery shares | Held offline by people, never by the server. |

## Actors

| Actor | Capability assumed |
|---|---|
| T1 External attacker | Network access to the web app; no account, or a phished account. |
| T2 Malicious or careless technician | Valid account with some customer permissions; tries to see more customers or credentials than granted, to bypass approvals, or to exfiltrate in bulk. |
| T3 Malicious customer portal user | Valid portal account for one customer. |
| T4 Malicious superuser / application administrator | Full in-app administration, can change roles, policies and settings, cannot read the root key file or host-proof material by design. |
| T5 Database-only thief | Copy of the database or an ordinary application backup; no root key file, no `.env`. |
| T6 Full server compromise | Root on the application host while it runs: reads memory, files, keys, can modify code served to browsers. |
| T7 Compromised browser / endpoint of a user | Malware or a malicious extension in the user's browser while the user is unlocked. |
| T8 Compromised integration peer or AI provider | Receives what Clientst0r sends it. |
| T9 Stolen bearer token | API key, mobile token or extension token used from elsewhere. |

## Protections and their limits

| Protection (WP) | Covers | Does not cover |
|---|---|---|
| Central policy service `decide()` (WP-01/02) | T2, T3, T9: every channel gets the same customer, object, classification, approval, step-up, lockdown and suspension checks; Global View cannot bypass customer rules; revoked permissions apply on the next request (no permission cache longer than the authz generation). | A path that is not routed through it. The inventory and a test that greps for direct `get_password()` / `get_otp_secret()` / `license_key` reads outside the allowlist (WP-16) are the control. |
| Envelope encryption with per-customer KEKs and per-credential DEKs, AAD binding (WP-04/05) | T5: database or backup alone yields nothing readable. Ciphertext moved between rows, customers or fields fails authentication (closes today's gaps: password AAD has no record id; license key AAD has no org or record; v2 silently falls back to unauthenticated v1). Per-customer and per-credential rotation limit the blast radius of a leaked DEK/KEK. | T6: the running server holds the unwrapped root key and can decrypt every standard credential. Per-customer keys do **not** protect against full server compromise. T4 can reveal any standard credential they can grant themselves permission to. |
| Root key file outside the DB, recovery kit (WP-04) | T5; accidental key commit to git; ordinary backups (key excluded). | T6; an attacker who gets both a backup and the key file or the recovery kit plus its passphrase. Loss of key file and kit = permanent loss of standard credentials (documented, wizard forces a recovery test). |
| Host-proof vault (WP-12/13) | T4, T5, T6-at-rest: server stores only ciphertext and keys wrapped to user public keys or passphrase-derived keys; no admin backdoor; superuser cannot decrypt; recovery only with user kits or M-of-N shares held by people. Public-key fingerprints, pinning and key-change warnings resist a server that substitutes a recipient key during sharing (T4/T6 at share time, if users verify fingerprints). | **T6 active**: a compromised server can serve modified JavaScript that captures the passphrase or plaintext the next time a user unlocks. CSP, no third-party JS, pinned vendored crypto and Subresource Integrity raise the bar but cannot stop the origin itself from serving malicious code. T7: anything decrypted in the browser can be read by malware there. Users who skip fingerprint verification accept the server's key directory. Lost passphrase and lost kit = permanent loss (by design). |
| Classifications (WP-06) | T2: stricter rules for sensitive, privileged and critical credentials; floors set globally cannot be lowered by customer or credential settings; two-person approval and single-use authorisations for critical. | T4 can change global policy (audited, notified, hash-chained, cannot silently decrypt host-proof). |
| Approvals and grants (WP-08) | T2: approvals bound to credential, requester, customer and channel, consumed atomically; no self-approval; expiry. | Collusion of two authorised people; plaintext already disclosed cannot be recalled. |
| Hardware keys (WP-07) | T1 with phished password and TOTP; T9 (bearer channels cannot satisfy a hardware-key policy). Approved authenticator by AAGUID + attestation, fresh single-use challenge, user verification. | Authenticators without attestation can only be approved by administrator decision (marked unverified); a stolen key plus the PIN; T6. Physical-key tests cannot run here (pending). |
| Suspicious access detection (WP-09) | T2 bulk exfiltration, T9 misuse: thresholds alert, suspend the actor's disclosures, open incidents. Counters are per actor, so another user cannot trigger a victim's suspension (only the victim's own successful disclosures and own failed unlocks count; failed attempts by others against a victim's *account* count toward the victim's throttling only through the existing login lockout, never toward vault suspension). | Slow exfiltration under thresholds; a suspension is a containment measure, not prevention. |
| Emergency lockdown (WP-10) | Any actor after detection: scoped stop of disclosures across every worker and channel within one cache TTL (≤ 5 s target, immediate on the worker that set it), revocation of tokens, approvals, grants, unlock sessions; survives restarts. Recovery only from the server console with a recovery code; never restores revoked material. | Credentials already disclosed, copied or cached by clients before lockdown; T6 (root can edit the database row). |
| Metadata encryption (WP-15) | T5 for the selected fields; blind indexes allow exact-match search without a plaintext index. | Fields left searchable by configuration; titles stay plaintext by default (needed for lists); blind indexes leak equality. |
| Audit hash chain + HMAC, verification, syslog (WP-11) | Detects deletion, insertion or edit of audit rows by T4 or T5-with-write-access; remote syslog keeps a copy outside the host. High-risk disclosures fail closed when the audit write fails. | T6 holding the HMAC key can rewrite the chain from any point onward and suppress forwarding; detection then depends on the remote copy. Not immutable. |
| AI boundary (WP-16) | T8: AI prompts are built from allowlisted serializers that never include vault secrets or metadata fields marked sensitive; protected credentials are never decrypted for scrubbing. | Secrets that users paste into ticket text or documents outside the vault (regex scrubbing remains a secondary net). |
| Cache-control `no-store`, sensitive variables, no secrets in logs or audit text (existing + WP-02) | Browser and proxy caches, error pages, logs. | Screen capture, clipboard managers on the user's machine (T7). |

## High-security mode as built (2026-12-15, 151.16 / 151.17 / 151.19)

The host-proof row above was written against the libsodium design; the shipped mode uses plain WebCrypto (see
[ARCHITECTURE.md §3, dated note](ARCHITECTURE.md#3-host-proof-vault-phase-3)). Its claims, stated plainly:

| Threat | Protected? | Why / why not |
|---|---|---|
| T5 database or backup theft | **Yes**, for high-security entries | Only AES-256-GCM ciphertext, item keys sealed to users' P-256 public keys, and private keys wrapped under PBKDF2-SHA256 (600 000 iterations) passphrase keys are stored. Brute force is bounded by passphrase strength × PBKDF2 cost: a weak passphrase is the weak point (14-character minimum, checked in the browser only). |
| T4 superuser / application administrator, routine server administration (including the root key file holder) | **Yes**, while they do not modify the code served to browsers | No server path decrypts: `decide()` refuses every server-side secret action (`client_side_protected`), the model readers raise, the server never receives a passphrase, a private key or an item key in clear. |
| Recovery key holder | **No** (by design) | Whoever holds the recovery key file *and* its passphrase can open the entries of users who opted in to recovery. Opt-in is per user; resets need a second administrator and are audited. |
| T6 active server compromise | **No** | A compromised server can serve modified JavaScript that captures the passphrase or plaintext at the next unlock. SRI on the scripts does not help (the page carrying the hashes comes from the same origin). The tighter page CSP (scripts from this server or the nonce only, network only to this server, no frames/plugins) limits injected third-party code, not the origin. |
| T7 compromised browser or endpoint | **No** | Decrypted values exist in the page's memory and in the fields the user opens; copy-to-clipboard clears after 30 s where the browser allows. |
| Server substitutes a recipient's public key when sharing | **Partly** | The browser checks the key against the fingerprint the server lists, which a malicious server controls too. Users must compare fingerprints out of band (shown on the key page and in the access list). Pinning with key-change warnings is not built. |
| Removed recipient | **Partly** | The server stops delivering their wrapped key at once; cryptographic removal needs a re-key by a remaining holder (the entry is flagged until then). Anything they already saw must be changed at its source (flagged too). |
| Old backups after protecting an existing entry | **No** | Backups taken before protection keep the server-readable values. Protect new secrets from the start (*Add high-security entry*) or rotate at the source. |
| Metadata | **Partly** | Notes / username / URL are encrypted only when chosen; the title, type, customer, dates and who holds a key stay in clear. |

## Out of scope / accepted risks

- Physical access to the server while running, cold-boot or memory forensics (T6 equivalent).
- Supply-chain compromise of pinned Python packages (`cryptography`, `argon2-cffi`, `webauthn`) or the vendored
  WASM library: mitigated by pinning and checksums, not eliminated.
- Single-administrator installations: two-person approval cannot be enforced with one person; the configuration
  allows a documented single-administrator mode with warnings and recovery safeguards (WP-06).
- Credentials disclosed before a lockdown or revocation remain known to whoever saw them; rotation at the source is
  the only remedy, which the rotation workflow tracks but cannot perform on third-party systems.

## Audit integrity against a fully compromised server administrator (security audit 2026-12-15)

What the audit chain (`audit/chain.py`, 151.8) proves, and what it cannot, when the attacker is T6 (root on the
application host) or a server administrator who can read the vault root key file and write the database:

- **What still holds.** Every disclosure writes its audit row in the same transaction as the approval claim and before
  the secret is read (`vault/disclosure.py` `disclose()`); when the row cannot be written nothing is decrypted or
  returned. Sealed rows carry an HMAC chain, so an attacker with the database **alone** (T4/T5) cannot change, remove,
  reorder or insert sealed rows without `audit_chain verify` reporting it (`audit/tests_chain.py`,
  `audit/tests_vault_audit.py::TamperDetectionTests`, `audit/tests_s2_audit.py::ReorderTests`).
- **What a key holder can do.** The audit HMAC key is derived from the root key file on the same host. Whoever reads
  that file can rewrite any part of the history and re-seal it so that the server's own verification passes
  (`audit/tests_s2_audit.py::CheckpointTests.test_rewrite_with_the_key_passes_verify_but_not_the_checkpoint` shows
  exactly this). The chain on the server is therefore *tamper-evident against database-only access*, not against T6.
- **What detects a key holder.** Only copies the attacker does not control:
  1. the external copy (`audit.shipping`, syslog or HTTPS collector), which receives every sealed entry with its seal
     shortly after sealing — rows already shipped cannot be recalled;
  2. external checkpoints (`manage.py audit_chain checkpoint --out FILE`, then `audit_chain verify-checkpoint FILE`):
     the head sequence number and seal, kept off the server by an administrator; any rewrite of history up to that
     entry changes its seal and the check fails. Checkpoints hold no key and no secret;
  3. the head written to the application log on every seal, when logs are shipped.
- **What nobody can detect.**
  - Entries written after the newest external copy or checkpoint, if the attacker suppresses shipping first.
  - Rows written and deleted again before the next seal (the scheduler seals every few minutes): an unsealed row has
    no seal yet, and a removed unsealed row leaves no sequence gap.
  - Disclosures the attacker makes without the application (reading memory, the database plus the key file, or
    patching code): T6 can decrypt every standard credential directly and never write an audit row at all. Audit
    integrity is evidence for honest code paths, not a control against a compromised host.
  - A suppressed or modified alert, a disabled scheduler, or a rolled-back database restored from a backup together
    with its own chain (the checkpoint check catches the rollback only if a newer checkpoint was kept).
- **Consequences for operators.** Keep the external copy enabled, take checkpoints on a schedule (for example with each
  backup) and store them where the server's administrators cannot write, and compare them after any suspected
  compromise. Host-proof entries (151.16/151.17, when shipped) are the only credentials a T6 attacker cannot read at
  rest; an active T6 attacker can still capture them the next time a user unlocks them in the browser.
