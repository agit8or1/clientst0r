# Vault hardening work packages

Implementation split of the owner's phases 1–16 ([REQUIREMENTS.md](REQUIREMENTS.md)) following
[ARCHITECTURE.md](ARCHITECTURE.md). Each package is sized for one agent in a few hours. Roadmap items are
`151.N` (Phase 151, [ROADMAP](../ROADMAP.md#phase-151)); the mapping is in the last column of the overview.

Rules for every package:

- Branch from `dev/vault-hardening`, one branch per package (`dev/vault-wp-NN`), merged back into
  `dev/vault-hardening` only after its acceptance tests pass. Never `git add -A`.
- "Owns" = the package may create or rewrite these files. "Additive only" = the package may add functions, URL
  entries, template blocks, model imports or settings keys, but must not change or remove existing behaviour there
  except the lines the package's purpose names. Two packages that both list a file as additive may run in parallel;
  two packages that own the same file may not.
- Migrations use the pre-assigned numbers below; if a predecessor has not landed, depend on the latest landed
  migration and keep the number; the integrator fixes the chain at merge. Other branches outside this programme
  may take `accounts 0081+`, `audit 0006+`, `core 0147+` first: re-check the head before creating one.
- Tests: run only the package's own test modules plus the listed regression modules, serially, with the shared
  `PYTHONPATH` (see PROGRESS.md). No full-suite runs on this machine.
- Every package updates its `151.N` roadmap bullet, `docs/feature-inventory.json` entry and runs
  `python3 scripts/roadmap_dashboard.py` in its merge commit, and adds a log line to PROGRESS.md.
- Plaintext secrets never appear in test names, logs, fixtures committed to git or assertion messages; tests use
  synthetic values such as `SYNTH-<uuid>`.

## Overview and order

| Wave | WP | Title | Depends on | Spec phase | Roadmap |
|---|---|---|---|---|---|
| 1 | WP-01 | Central policy service `decide()` and disclosure refactor | — | 1 | 151.1 |
| 1 | WP-03 | Security state models, generations and permissions | — | 6, 7 | 151.2 |
| 1 | WP-04 | Root key store and recovery kit | — | 2, 14 | 151.3 |
| 2 | WP-02a | Route web, personal vault and portal paths through the policy | WP-01 | 1 | 151.4 |
| 2 | WP-02b | Route REST, GraphQL, mobile and extension paths through the policy | WP-01 | 1 | 151.5 |
| 2 | WP-05a | Envelope encryption v3, record UUIDs, mixed-version reads | WP-04 | 2 | 151.6 |
| 2 | WP-06 | Security classifications and policy resolution | WP-01, WP-03 | 4 | 151.7 |
| 2 | WP-11 | Audit chain key, fields, verification page, retention | WP-04 | 10 | 151.8 |
| 3 | WP-02c | Background, server-use and export paths; no-direct-decrypt guard; tenant isolation matrix | WP-02a, WP-02b | 1, 15 | 151.9 |
| 3 | WP-05b | Rotation and migration job engine with progress and resume | WP-05a | 2, 14 | 151.10 |
| 3 | WP-07 | Hardware security keys: attestation, approved authenticators, enforcement | WP-01, WP-06 | 5 | 151.11 |
| 3 | WP-08 | Approvals bound to channel, two-person approval, grants, checkout, offboarding | WP-01, WP-06 | 9 | 151.12 |
| 3 | WP-09 | Suspicious access detection, incidents and notifications | WP-01, WP-03 | 6 | 151.13 |
| 3 | WP-10 | Emergency lockdown and console recovery | WP-01, WP-03 | 7 | 151.14 |
| 3 | WP-16 | AI and integration boundary | WP-01 | 11 | 151.15 |
| 4 | WP-12 | Host-proof vault core: vendored crypto, keys, enrol, unlock, protect | WP-01, WP-05a, WP-06 | 3 | 151.16 |
| 4 | WP-15 | Metadata encryption, blind indexes, search, plaintext report | WP-05a, WP-05b | 8 | 151.17 |
| 4 | WP-18 | Migration tooling: preflight, backup verification, dry run, finalize, rollback | WP-04, WP-05b | 14 | 151.18 |
| 5 | WP-13 | Host-proof sharing, rotation, recovery kits and organisational M-of-N recovery | WP-12, WP-08 | 3, 14 | 151.19 |
| 5 | WP-14 | Vault Security dashboard and score | WP-03, WP-06, WP-09, WP-10, WP-11 (others shown as unknown until landed) | 12 | 151.20 |
| 5 | WP-05c | Optional: integration and service credentials on root-derived keys | WP-05b | 2, 11 | 151.21 |
| 6 | WP-17 | Security setup wizard and profiles | WP-06, WP-07, WP-09, WP-10, WP-12, WP-18 | 13 | 151.22 |
| 6 | WP-19 | Full integration, concurrency, multi-worker and browser tests | all functional packages | 15 | 151.23 |
| 7 | WP-20 | Documentation, comparison and release | all | 16 | 151.24 |

Critical path: WP-01 → WP-02a/b → WP-02c, and WP-04 → WP-05a → WP-05b → WP-15/18, and WP-05a + WP-06 → WP-12 →
WP-13. Wave 1 packages are independent of each other (WP-03 does not touch `vault/policy.py`; WP-01 reads lockdown
and suspension through stub functions in `vault/policy_state.py` that WP-03 fills in).

---

## WP-01 Central policy service and disclosure refactor (151.1)

- **Owns:** `vault/policy.py` (new: `AccessRequest`, `Decision`, `decide`, `ACTIONS`, `ACTION_PERMS`,
  `audit_denial`), `vault/policy_state.py` (new: `active_lockdowns()`, `active_suspension()`,
  `policy_generation()` stubs returning "none" until WP-03), `vault/classification.py` (new: built-in default table
  §4.2 and `resolve_policy()` with stricter-of rules; reads policy rows only once WP-06 adds them),
  `vault/tests_policy.py` (new).
- **Additive only:** `vault/disclosure.py` (`disclose()` accepts `access=` and calls `decide()` first; old signature
  kept as shim), `vault/permissions.py` (`gate_reveal`, `gate_portal_reveal`, `can_access_password` become thin
  wrappers over `decide()`; refusal codes extended: `lockdown_active`, `vault_suspended`, `mfa_required`,
  `hardware_key_required`, `reason_required`, `channel_not_allowed`), `tech_access/protected.py`
  (`mark_fresh_auth` records `via`, `credential_pk`, `single_use_id`).
- **Migrations:** none.
- **Depends on:** none.
- **Acceptance tests (`vault/tests_policy.py`):** decision matrix over channel × action × (owner, member with/without
  each permission, staff with/without grants, superuser, portal user, inactive user); Global View resolves the
  credential's own organization; personal entries owner-only on every channel; policy exception → `deny`
  `policy_unavailable` 503; step-up never satisfiable on bearer channels; `disclose()` refuses when `decide()`
  denies and writes no audit row and consumes no approval. Regression: `vault.tests_reveal_permissions`,
  `vault.tests_disclosure_security`, `vault.tests_reveal_race_117`, `vault.tests_authz_tech`.

## WP-03 Security state models, generations and permissions (151.2)

- **Owns:** `vault/models_security.py` (new: `VaultPolicyGeneration`, `VaultSessionGeneration`, `VaultLockdown`,
  `VaultLockdownTarget`, `VaultSuspension`, `VaultSecurityIncident`, `VaultIncidentNote`, `VaultAccessCounter`,
  `VaultCustomerTouch`, `VaultSecuritySettings`), `vault/generation.py` (new: bump/read helpers modelled on
  `accounts/authz_cache.py`), `vault/counters.py` (new: upsert increment, window sum, distinct-customer count),
  `vault/migrations/0019_security_state.py`, `vault/tests_security_state.py`.
- **Additive only:** `vault/models.py` (import of the new module), `vault/policy_state.py` (fill the stubs),
  `vault/admin.py` (read-only admin for incidents/lockdowns, no secrets), `accounts/models.py` and role seeds
  (`vault_security_view`, `vault_security_admin`, `vault_export` permissions, defaulting off except superuser
  roles), `accounts/migrations/0082_vault_security_permissions.py`.
- **Migrations:** vault 0019, accounts 0081.
- **Depends on:** none (WP-01 consumes it through `policy_state.py`).
- **Acceptance tests:** generation bump is visible to a second database connection without cache (two threads with
  separate connections on a file SQLite database); counter increments from 8 threads × 50 increments sum exactly;
  distinct-customer window; dedupe key uniqueness under concurrent inserts; orphan codex tables dropped when
  present, no-op otherwise; new permissions default off.

## WP-04 Root key store and recovery kit (151.3)

- **Owns:** `vault/keystore.py` (new: load, permission check, kid lookup, fingerprint, in-memory cache),
  `vault/recovery_kit.py` (new: Argon2id + AES-GCM kit export/verify/restore), `vault/management/commands/vault_keys.py`
  (`init`, `status`, `export-kit`, `verify-kit`, `restore-kit`; later subcommands added by WP-05b),
  `vault/migrations/0020_keystore.py`, `vault/tests_keystore.py`.
- **Additive only:** `config/settings.py` (`VAULT_ROOT_KEY_FILE`, `VAULT_ROOT_KEY_CONTAINER`),
  `core/management/commands/backup.py` and `core/offhost_backup/*` (explicit exclusion of the key path + test),
  `core/system_warnings.py` (missing kid / bad permissions warning), `docker-compose.yml` and `install.sh`
  (secret mount / `vault_keys init` prompt, documented, not run automatically on existing installs).
- **Migrations:** vault 0020.
- **Depends on:** none.
- **Acceptance tests:** init refuses to overwrite; file mode 0600 and refusal on world-readable or writable files;
  kit round trip with the right passphrase, failure with a wrong one, failure on tampered kit (tag check); kit
  never contains plaintext keys outside the ciphertext; `verify-kit` records a verification row; missing referenced
  kid fails closed; backup archive list excludes the key path; no key material in logs (captured log scan).

## WP-02a Web, personal vault and portal paths (151.4)

- **Owns:** none exclusively; it rewrites the access logic in the views listed below.
- **Additive only (behaviour changes limited to authorization):** `vault/views.py` (`password_reveal` uses
  `decide()`+`disclose()` instead of its inline copy; `password_detail`, `password_test_breach` (gate + audit before
  decrypt, `action='server_use'`, not counted as human), `generate_otp_api`, `password_qrcode`, request/break-glass
  views (rate limit, `decide(action='break_glass')`), personal vault views (audit view/edit/delete, `decide()` with
  personal object), `password_edit`/`password_delete`/`password_create` through `decide()`), `portal/views.py`
  (`vault_reveal`, `vault_list`, org-admin vault), templates only where a refusal code needs a message.
- **Migrations:** none.
- **Depends on:** WP-01.
- **Acceptance tests (`vault/tests_paths_web.py`, `portal/tests_vault_policy.py`):** every web and portal endpoint
  refuses each missing permission, inactive user, other customer, other user's personal entry, Global View without
  per-customer permission; breach check refused without reveal permission and with an unmet approval; the 503 vs
  403 wording is correct for lockdown/suspension; personal vault reads audited. Regression: `vault.tests`,
  `vault.tests_secure_notes`, `vault.tests_fa_vault`, `vault.tests_access_rule_ui`, `portal` vault tests.

## WP-02b REST, GraphQL, mobile and extension paths (151.5)

- **Additive only (authorization changes):** `api/views.py` (`PasswordViewSet`: reveal via `decide()`; serializer no
  longer decrypts before `disclose()`; per-field audit of password / license key / OTP; reveal needs write-class
  resource scope; reveal throttle `vault.reveal`; `perform_update` org move requires `vault_create`+`vault_edit` in
  target and re-encrypts; no_store on list/detail), `api/serializers.py`, `api/resources.py`, `api/throttles.py`,
  `api_mobile/views_vault.py` (call `decide()`/`denial_body`, audit metadata reads, no_store, 403 instead of 202 for
  approval with a code, approval/step-up for secret overwrite on approval-gated entries), `api_mobile/views_assets.py`
  (`vault_edit` for asset links), `api_mobile/scoping.py` (exclude inactive orgs), `vault/extension_views.py`
  (remove the staff/superuser pass, `token_issue` requires step-up + `vault_extension_use` + rate limit + navigable
  org for pins + TTL max 90 days, TOTP rate limit, autofill exact-host/registrable-domain match, `bulk_sync`
  durable audit + no_store + throttle or removal of the non-functional offline cache), `vault/extension_auth.py`
  (revoke tokens on password change / 2FA reset via signal), `api/graphql/schema.py` (metadata only, through
  `decide(action='list')`).
- **Migrations:** none.
- **Depends on:** WP-01.
- **Acceptance tests (`api/tests_vault_policy.py`, `api_mobile/tests_vault_policy.py`,
  `vault/tests_extension_policy.py`):** one test per INVENTORY gap G-03, G-05, G-06, G-07, G-08, G-09, G-10, G-11,
  G-12, G-13, G-14 proving it closed; API key scopes; staff without `vault_extension_use` refused; token revoked on
  password change. Regression: `api.tests`, `api.tests_resource_scopes`, `api.tests_view_permissions`,
  `api_mobile.tests_reveal_fail_closed`, `api_mobile.tests_vault_audit_durable`, `vault.tests_extension_gate`,
  `vault.tests_extension_view_permissions`.

## WP-05a Envelope encryption v3 (151.6)

- **Owns:** `vault/crypto/__init__.py`, `vault/crypto/envelope.py` (seal/open, format v3, AAD), `vault/crypto/keys.py`
  (customer KEK and DEK lifecycle, wrap/unwrap under root and KEK, per-process KEK cache), `vault/tests_envelope.py`,
  migrations vault 0021–0024.
- **Additive only:** `vault/models.py` (`record_uuid`, `crypto_version`, `set_*`/`get_*` dispatch to v3 when enabled
  and per record; `get_otp_secret` stops lazy re-encrypting on read for v3 records), `vault/encryption_v2.py` (raise
  instead of falling back to v1 when the caller says the record is v3; no change for v2 records).
- **Migrations:** vault 0021 (add nullable columns), 0022 (populate UUIDs in batches), 0023 (unique non-null),
  0024 (`VaultCustomerKey`, `VaultDataKey`).
- **Depends on:** WP-04.
- **Acceptance tests:** round trip per purpose; tag tamper rejected; ciphertext copied to another record, another
  customer or another field rejected (AAD); legacy value in a v3 record raises `EncryptionDowngradeError`; v2/v1/
  Fernet/plaintext-TOTP rows still readable; writes stay v2 while `envelope_writes` is off; UUID present before
  first save; UUID immutable; missing KEK or root kid fails closed; nonces unique over 10 000 encryptions.

## WP-06 Security classifications (151.7)

- **Owns:** `vault/classification.py` (taking over from WP-01's defaults: policy row resolution, mandatory fields),
  `vault/views_classification.py`, `templates/vault/classification/*.html`, `vault/tests_classification.py`,
  migration vault 0026.
- **Additive only:** `vault/models.py` (`classification`, `usage`, `protection`, `policy_overrides`; legacy
  `requires_reveal_approval` mapped), `vault/forms.py` (classification picker, stricter-only override editor),
  `vault/urls.py`, `vault/policy.py` (hook the resolved policy into steps 4, 7–11), `templates/vault/password_*.html`
  (badge and picker).
- **Migrations:** vault 0026.
- **Depends on:** WP-01, WP-03.
- **Acceptance tests:** default table matches §4.2 exactly; global mandatory field cannot be relaxed by customer or
  credential; customer can relax a non-mandatory default; credential can only tighten; existing rows stay
  `standard`; single-admin mode warning and fallback; policy change applies on next request through the generation;
  each requirement produces the right refusal code on each channel.

## WP-11 Audit chain key, fields, verification page, retention (151.8)

- **Owns:** `audit/vault_fields.py` (new: builder for §10.2 fields), `audit/views_integrity.py`,
  `templates/audit/integrity.html`, `audit/tests_vault_audit.py`, `audit/migrations/0006_retention_policy.py`.
- **Additive only:** `audit/chain.py` (audit key from the root key file when present, new kid; old kids verifiable),
  `audit/models.py` (`AuditRetentionPolicy`), `vault/disclosure.py` (`record_disclosure` uses the field builder),
  `core/system_warnings.py`, `core/models.py` + `core/migrations/0150_vault_audit_verify_task.py` (scheduled daily
  verify), `core/management/commands/run_scheduler.py` (`COMMAND_TASKS`).
- **Migrations:** audit 0006, core 0150.
- **Depends on:** WP-04.
- **Acceptance tests:** chain verifies across the kid switch; tampering with a row's description, deletion of a row
  and insertion are each detected with the first broken sequence; vault audit rows contain the §10.2 fields and no
  synthetic secret; verification failure raises a system warning; retention pruning keeps verification passing;
  lockdown/policy/key changes are durable (fail closed when the audit write fails).

## WP-02c Background, server-use and export paths; guard; isolation matrix (151.9)

- **Owns:** `vault/server_use.py` (new: `server_disclose()`), `vault/tests_no_direct_decrypt.py` (AST scan for
  decrypt calls outside the allowlist), `core/tests/test_vault_tenant_isolation.py` (synthetic organizations, users,
  credentials across every channel).
- **Additive only:** `vault/management/commands/check_password_breaches.py`, `vault/breach_checker.py`,
  `netconfig/collector.py`, export and report views found in INVENTORY (§ Reports, exports, bulk), `core/backup`
  diagnostics, `vault/bitwarden_import.py`, `vault/disclosure.py` (remove the old-signature shim once every caller
  passes `access=`).
- **Migrations:** none.
- **Depends on:** WP-02a, WP-02b.
- **Acceptance tests:** the guard test passes with the allowlist and fails on an injected direct call; scheduled
  breach scan skips host-proof and lockdown-scoped credentials and writes one audit row per run; netconfig collector
  refused during lockdown and for `server_use_allowed=False`; isolation matrix: user of customer A cannot list,
  view, reveal, TOTP, export, edit, move or delete anything of customer B on web, portal, REST, GraphQL, mobile and
  extension; revoked permission and deactivated user take effect on the next request.

## WP-05b Rotation and migration job engine (151.10)

- **Owns:** `vault/crypto/jobs.py` (job runner, batch transactions, verify-after-write, heartbeat claim),
  `vault/views_keys.py` + `templates/vault/security/keys.html` (progress page, start/pause/resume with step-up),
  `vault/tests_rotation.py`, migration vault 0025, core 0147.
- **Additive only:** `vault/management/commands/vault_keys.py` (`rotate-root`, `rotate-customer`,
  `rotate-credential`, `run-job`, `jobs`, `retire`), `core/models.py` + `core/management/commands/run_scheduler.py`
  (`vault_rotation_tick`).
- **Migrations:** vault 0025, core 0147.
- **Depends on:** WP-05a.
- **Acceptance tests:** each rotation kind end-to-end; a job killed mid-batch (simulated exception after N records)
  resumes and finishes with every record readable; heartbeat claim prevents two runners processing the same batch;
  retire refused while references exist; no key deleted; error summary contains no values.

## WP-07 Hardware security keys (151.11)

- **Owns:** `accounts/webauthn_attestation.py` (packed and fido-u2f x5c verification against configured roots),
  `accounts/hardware_keys.py` (classification of credentials, requirement resolution, exemptions),
  `accounts/views_security_keys.py`, `templates/accounts/security_keys/*.html`, `accounts/tests_hardware_keys.py`,
  `accounts/migrations/0082_hardware_keys.py`.
- **Additive only:** `accounts/passkeys.py` (security-key enrolment options `direct`/`cross-platform`/UV required),
  `accounts/passkey_views.py` (enrolment route, revoke/replace, stamp hardware class on step-up),
  `accounts/models.py` (`ApprovedAuthenticator`, `HardwareKeyRequirement`, `HardwareKeyExemption`, new
  `PasskeyCredential` fields), `tech_access/protected.py`, `vault/policy.py` (hardware factor), `accounts/urls.py`.
- **Migrations:** accounts 0082.
- **Depends on:** WP-01, WP-06.
- **Acceptance tests:** synthetic attestation signed by a test CA accepted for an approved AAGUID, rejected for a
  wrong root, wrong AAGUID extension or a backup-eligible credential; non-synchronised platform credential without
  attestation is not approved hardware unless manually approved; enforcement per user/role/customer/classification/
  credential; revoked key fails the next disclosure; replayed assertion rejected; ordinary login works with the
  feature disabled; enabling a rule lists users who would be locked out. **Pending (cannot run here):** real
  YubiKey/FIDO2 USB and NFC enrolment, platform authenticator attestation, browser UI ceremony.

## WP-08 Approvals, grants, checkout, offboarding (151.12)

- **Owns:** `vault/approvals.py` (request, decide, consume, two-person counting, sweep), `vault/views_access.py`
  (grants, checkouts, access review, offboarding report), `templates/vault/access/*.html`,
  `vault/tests_approvals.py`, migration vault 0027, core 0149.
- **Additive only:** `vault/models.py` (binding columns on `VaultRevealRequest`, new models),
  `vault/permissions.py` (`claim_approval` binding), `vault/views.py` (request/decide/break-glass call
  `vault/approvals.py`), `templates/vault/reveal_request_list.html`, `core/models.py` + scheduler
  (`vault_grant_sweep`).
- **Migrations:** vault 0027, core 0149.
- **Depends on:** WP-01, WP-06.
- **Acceptance tests:** approval cannot be used on another credential, customer, user, channel or action; 20
  concurrent consumers claim one approval exactly once (threads, file SQLite); two-person requires two distinct
  non-requester approvers; self-approval refused for superusers; TOTP needs a window grant or consumes; expired
  grants removed by the sweep and refused immediately; break-glass refused during lockdown and for Critical by
  default; offboarding report lists accessed credentials and revokes everything in one action.

## WP-09 Suspicious access detection and incidents (151.13)

- **Owns:** `vault/detection.py` (rule evaluation after commit, suspensions, incidents, dedupe), `vault/notify.py`
  (email, system warnings, push, webhooks, tickets, security_alerts mirror), `vault/views_incidents.py`,
  `templates/vault/security/incidents*.html`, `templates/vault/security/detection.html`,
  `vault/tests_detection.py`, migration vault 0028, core 0148.
- **Additive only:** `vault/disclosure.py` (counter increments in the transaction, on_commit evaluation),
  `core/webhook_events.py` (`SUPPORTED_EVENTS`), `core/system_warnings.py`, `core/notifications.py` (`_counts`),
  `customer360/` (open incident count on the customer page), `core/models.py` + scheduler
  (`vault_detection_prune`).
- **Migrations:** vault 0028, core 0148.
- **Depends on:** WP-01, WP-03.
- **Acceptance tests:** each default rule fires at its threshold and not below; monitor vs enforce; concurrent
  disclosures from two threads produce one incident and one notification; another user's failed attempts never
  suspend the victim; automated `server_use` not counted; extension TOTP metric separate; suspension blocks
  disclosures but not login or metadata; incident acknowledge/note/resolve; alert and ticket bodies contain no
  synthetic secret; customer webhooks never receive install-wide incidents.

## WP-10 Emergency lockdown and console recovery (151.14)

- **Owns:** `vault/lockdown.py` (activate/recover with scoped side effects, review list, rotation tasks),
  `vault/views_lockdown.py`, `templates/vault/security/lockdown*.html`,
  `vault/management/commands/vault_lockdown.py`, `vault/tests_lockdown.py`, migration vault 0029.
- **Additive only:** `vault/apps.py` (login signal stamps session generation for every login path),
  `vault/policy_state.py`, `vault/models_security.py` (recovery-code hash field via 0029), `vault/urls.py`,
  host-proof state endpoint stub (filled by WP-12).
- **Migrations:** vault 0029.
- **Depends on:** WP-01, WP-03.
- **Acceptance tests:** every scope blocks exactly its channels/targets on every channel; a second worker process
  (subprocess running a view through the test client against the same file SQLite database) honours a lockdown set
  by the first without restart; lockdown survives process restart; concurrent reveal vs lockdown never discloses
  after the lockdown commit; recovery requires console + recovery code; recovery does not restore tokens, approvals,
  grants or sessions; users must re-authenticate; review list and rotation tasks created; activation needs
  `vault_security_admin` + step-up + typed confirmation.

## WP-16 AI and integration boundary (151.15)

- **Owns:** `vault/ai_boundary.py`, `psa_ai/tests_vault_exclusion.py`.
- **Additive only:** every AI entry point listed in INVENTORY § AI (prompt builders switch to allowlisted
  serializers), `psa_ai/services/secret_scrub.py` (stop decrypting vault entries; keep free-text regex scrubbing),
  support/diagnostic bundle builders, queued job payloads that carry vault objects.
- **Migrations:** none.
- **Depends on:** WP-01.
- **Acceptance tests:** for every AI entry point, a patched AI client receives a prompt containing none of the
  synthetic vault values (password, username, notes, hosts, license key, TOTP) for standard and protected
  credentials; scrub code path performs no decrypt (patched `get_password` raises); diagnostic bundle contains no
  synthetic values and not the key file.

## WP-12 Host-proof vault core (151.16)

- **Owns:** `static/vendor/libsodium/0.8.4/*`, `static/vendor/shamir-secret-sharing/0.0.4/*` (vendoring per
  ARCHITECTURE §3.1), `static/vault/hp/*.js` (crypto module, enrol, unlock, protect, memory wiping),
  `vault/hostproof.py` (server API: store/fetch ciphertext and wrapped keys through `decide()`),
  `vault/views_hostproof.py`, `templates/vault/hostproof/*.html`, `vault/tests_hostproof.py`, migration vault 0030.
- **Additive only:** `static/vendor/VENDORED.md`, `core/tests/test_vendored_libraries.py`, `core/csp_middleware.py`
  (named `HOST_PROOF_CSP` policy), `vault/models.py`, `vault/urls.py`, `vault/policy.py` (`hp_fetch`, `hp_write`),
  `templates/vault/password_detail.html` (protected state), lists (lock badge).
- **Migrations:** vault 0030.
- **Depends on:** WP-01, WP-05a, WP-06.
- **Acceptance tests:** server API refuses plaintext fields for protected credentials; protecting an existing
  credential clears server-readable fields only after the client's verification step; server never receives the
  passphrase or private key (request-body capture in tests with a scripted client using Node + libsodium from the
  vendored files); CSP header on every host-proof page matches the policy; SRI hashes match files; host-proof
  credentials excluded from server breach checks, extension, mobile, API plaintext, exports and AI. **Browser tests:**
  Playwright with Chromium exists for the user's Python (`~/.local/bin/playwright`, browsers in
  `~/.cache/ms-playwright/`); WP-19 runs the end-to-end ceremony; WP-12 includes a Node-based crypto interop test.

## WP-15 Metadata encryption, blind indexes, search, report (151.17)

- **Owns:** `vault/crypto/blind_index.py`, `vault/metadata.py` (field policy, migration job kind),
  `vault/management/commands/vault_crypto_report.py`, `vault/management/commands/vault_fix_plaintext_totp.py`,
  `vault/tests_metadata.py`, migration vault 0032.
- **Additive only:** `vault/models.py`, `vault/views.py` (list/search), `api/views.py` and `api_mobile/views_vault.py`
  (search through blind index), global search provider for vault, `vault/forms.py`.
- **Migrations:** vault 0032.
- **Depends on:** WP-05a, WP-05b.
- **Acceptance tests:** notes encrypted by default for new rows and by migration job for old; exact username search
  works through the index, partial search does not leak; per-customer index keys differ; report counts with no
  values; plaintext TOTP rows encrypted by the command and none remain; history encrypted.

## WP-18 Migration tooling (151.18)

- **Owns:** `vault/management/commands/vault_migrate.py`, `vault/migration_tools.py` (preflight, backup restore test
  into a temporary SQLite database, dry run, finalize, rollback), `vault/tests_migration_tools.py`.
- **Additive only:** `core/management/commands/backup.py` (hook for verification), docs.
- **Migrations:** none (uses 0025's `VaultLegacyCiphertext`).
- **Depends on:** WP-04, WP-05b.
- **Acceptance tests:** preflight fails without key file, kit verification or recent backup; dry run changes nothing;
  run is idempotent and resumable; record counts verified; finalize refused before verify; rollback restores legacy
  ciphertext for unmodified records and lists the rest; error output contains no secrets.

## WP-13 Host-proof sharing, rotation, recovery (151.19)

- **Owns:** `static/vault/hp/share.js`, `static/vault/hp/recovery.js`, `vault/hostproof_sharing.py`,
  `vault/views_hostproof_recovery.py`, templates, `vault/tests_hostproof_sharing.py`, migration vault 0031.
- **Additive only:** `vault/hostproof.py`, `vault/approvals.py` (approval → wrapped-key delivery only),
  `vault/urls.py`.
- **Migrations:** vault 0031.
- **Depends on:** WP-12, WP-08.
- **Acceptance tests:** share to an authorized recipient; recipient without customer access refused; substituted
  recipient public key detected by pin and signature check; unshare deletes the wrapped key and triggers item-key
  rotation and a rotate-at-source task; user keypair rotation re-wraps all items; recovery kit restores access;
  organisational M-of-N recovery with M shares works and with M−1 fails; administrator cannot enable recovery for an
  existing user without that user's browser; lost passphrase without kit or org recovery = no access (asserted).

## WP-14 Vault Security dashboard (151.20)

- **Owns:** `vault/scoring.py`, `vault/views_dashboard.py`, `templates/vault/security/dashboard.html` and partials,
  `vault/tests_dashboard.py`.
- **Additive only:** navigation (Security → Vault Security), Password Vault header link, Administration and Security
  settings links, Customer 360 link, customer security report link, `vault/urls.py`.
- **Migrations:** none.
- **Depends on:** WP-03, WP-06, WP-09, WP-10, WP-11 (WP-05a/b, WP-07, WP-12, WP-15 metrics show "unknown" until
  they land).
- **Acceptance tests:** every metric pass/fail/unknown with explanation and deduction; unknown never counted as pass;
  score bounded 0–100 and reproducible from inputs; filters; permission `vault_security_view` scoped per customer;
  page renders in light/dark and at phone width (template test + screenshot in WP-19); no secret or secret-derived
  value in the HTML.

## WP-05c Optional: integration and service credentials on root-derived keys (151.21)

- **Owns:** `vault/secret_fields_v3.py` (root-derived field key, `enc3$` prefix), migration helper and command
  `vault_keys migrate-fields`, tests.
- **Additive only:** `vault/secret_fields.py` (read `enc3$`, write when enabled), `core/management/commands/
  check_secrets_storage.py`.
- **Migrations:** none (data migration by command).
- **Depends on:** WP-05b.
- **Acceptance tests:** every `secret_fields` user reads both formats; migration resumable and verified; no change
  when disabled.

## WP-17 Security setup wizard (151.22)

- **Owns:** `vault/views_setup.py`, `templates/vault/security/setup/*.html`, `vault/setup_profiles.py`,
  `vault/tests_setup.py`, migration vault 0033.
- **Additive only:** `vault/urls.py`, dashboard link.
- **Migrations:** vault 0033.
- **Depends on:** WP-06, WP-07, WP-09, WP-10, WP-12, WP-18.
- **Acceptance tests:** 13 steps resumable; profiles pre-fill the documented settings; compatibility warnings list
  affected users/integrations/tokens; loss-capable steps refused without a recorded recovery verification; custom
  mode saves only what was changed.

## WP-19 Integration, concurrency, multi-worker and browser tests (151.23)

- **Owns:** `vault/tests_integration_*.py`, `scripts/vault_security/multiworker_check.py` (two gunicorn-free worker
  processes via `manage.py shell -c` subprocesses against a file SQLite test database), `scripts/vault_security/
  hp_e2e.py` (Playwright Chromium: enrol, protect, share, unlock, lockdown wipe), leak scanner over logs, DB dump and
  captured request bodies.
- **Additive only:** test settings.
- **Migrations:** none.
- **Depends on:** all functional packages.
- **Acceptance tests:** spec Phase 15 list, each item mapped to a test id in PROGRESS.md; results recorded with
  actual output. **Pending here:** physical security keys; MySQL engine run (only SQLite available locally unless a
  MySQL instance is provided); Safari/Firefox (Chromium only).

## WP-20 Documentation, comparison and release (151.24)

- **Owns:** `docs/vault_security/*.md` operator and user docs (architecture, encryption, key lifecycle, host-proof,
  hardware keys, classifications, monitoring, lockdown, recovery, migration, limitations, threat model update, test
  results, capability comparison — the comparison stays in `docs/vault_security/` only), `SECURITY.md`,
  `docs/browser-extension-api.md` updates.
- **Additive only:** `README.md` (feature description without competitor names), `CHANGELOG.md`, `docs/ROADMAP.md`,
  install/upgrade docs.
- **Depends on:** all.
- **Acceptance:** docs match implemented behaviour (spot-checked against tests); no competitor names outside
  `docs/vault_security/`; limitations stated; no claim of certification or verified zero knowledge.
