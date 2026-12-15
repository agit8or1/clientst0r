# Vault security hardening: progress

Persistent progress record for the vault hardening programme requested 2026-12-12. Resume from here after a
context reset. Branch: `dev/vault-hardening` (worktree `/home/administrator/.wt-vault`), based on the 3.17.895
release branch at aaea27606. The owner's full specification is in `docs/vault_security/REQUIREMENTS.md`.

## Rules carried from the owner
- No external key management, paid services or mandatory third-party infrastructure; no custom cryptography.
- Never silently downgrade encryption; fail closed; preserve every existing credential and encrypted value.
- Do not migrate live secrets or change production; nothing irreversible without verified backups and recovery tests.
- Hardware keys stay optional; no administrative backdoor to host-proof credentials.
- Tests that need physical keys or unavailable environments are recorded here as pending.

## Phases
Roadmap: [Phase 151](../ROADMAP.md#phase-151). Work packages: [WORKPACKAGES.md](WORKPACKAGES.md).

| # | Phase | Status | Packages | Notes |
|---|---|---|---|---|
| 0 | Review codex branch (07221b643), architecture, threat model | complete (design) | — | [CODEX_BRANCH_REVIEW.md](CODEX_BRANCH_REVIEW.md), [ARCHITECTURE.md](ARCHITECTURE.md), [THREAT_MODEL.md](THREAT_MODEL.md) |
| 1 | Access path inventory, central policy and disclosure service, tenant isolation tests | inventory complete; WP-01 `decide()` built (dev/v-wp01); WP-02a web/My Vault/portal paths routed (dev/v-wp02a); WP-02c background/server-use/export paths, guard test and isolation matrix (dev/v-wp02c) | WP-01, WP-02a, WP-02b, WP-02c | [INVENTORY.md](INVENTORY.md): 33 confirmed gaps (4 high), 8 suspected |
| 2 | Per-customer envelope encryption | in progress | WP-04, WP-05a, WP-05b, WP-05c | WP-04 root key store + recovery kit implemented (dev/v-wp04, 151.3): [ROOT_KEY.md](ROOT_KEY.md); WP-05a envelope v3, record UUIDs, mixed-version reads (dev/v-wp05a, 151.6), writes off by default; WP-05b rotation/re-encryption jobs with progress, pause/resume, crash recovery (dev/v-wp05b, 151.10) |
| 3 | Host-proof high security vault | WP-12/WP-13 built (dev/s4-host-proof), partial | WP-12, WP-13 | plain WebCrypto (PBKDF2-SHA256 600k, ECDH P-256 ECIES, AES-256-GCM) instead of libsodium (ARCHITECTURE §3 dated note); single install recovery key instead of M-of-N; no pins, no browser run yet |
| 4 | Security classifications | WP-06 built (dev/v-wp06), partial | WP-06 | Critical not assignable until WP-02a/b reason prompts and WP-08 two-person approval |
| 5 | Optional hardware security keys | WP-07 built (dev/v-wp07, 151.11), partial | WP-07 | off by default; attestation (packed x5c, fido-u2f) against admin-configured roots, rules, exemptions; physical-key, platform attestation and browser-ceremony tests pending (no keys here); FIDO MDS BLOB import not built |
| 6 | Suspicious access detection | WP-03 state built (dev/v-wp03); WP-09 built (dev/v-wp09), partial | WP-03, WP-09 | rules in monitor mode by default; device step-up and extra monitors pending (151.13) |
| 7 | Emergency vault lockdown | WP-10 built (dev/v-wp10), partial | WP-03, WP-10 | [LOCKDOWN.md](LOCKDOWN.md); console-only recovery |
| 8 | Encrypt sensitive metadata | partial (dev/s4-host-proof) | WP-15 | high-security entries move notes/username/URL into the client ciphertext (blank in clear, not searchable); `vault_crypto_report`, `vault_fix_plaintext_totp`; server-side notes encryption and blind indexes for Standard entries not built |
| 9 | Sharing and approvals | WP-08 built (dev/v-wp08), partial | WP-08 | bound approvals, two-person approval, grants, checkout, access review, offboarding (151.12); host-proof sharing is WP-13 |
| 10 | Auditing and tamper detection | in progress | WP-11 | WP-11 built (dev/v-wp11, 151.8): root-file audit key, §10.2 fields, Integrity page, warnings, retention |
| 11 | AI and integration security | WP-16 built (dev/v-wp16), partial | WP-16 | G-15/G-21/G-25/S-05 oracles closed by 51.145; WP-16 adds the run-time boundary (`vault/ai_boundary.py`); integration credential least privilege with WP-05c |
| 12 | Vault Security dashboard | partial (dev/c1-vault-dashboard) | WP-14 | read-only status summary, counts only; score, password health, filters and drill-down remaining |
| 13 | Security setup wizard | partial (dev/c1-vault-dashboard) | WP-17 | read-only guided steps with profile comparison; applying profiles and the recovery-verification gate remaining |
| 14 | Backup, recovery and migration | WP-18 built (dev/c2-vault-migration), partial | WP-18 (+ WP-04, WP-05b) | preflight, mandatory dry run, write switches, migration jobs, verify, rollback (151.18); WP-05c integration secrets on the root-derived key (151.21); backup restore test and finalize pending |
| 15 | Automated security testing | planned | every package + WP-19 | runs alongside every phase |
| 16 | Documentation and release | partial (dev/c1-vault-dashboard) | WP-20 | [VAULT_SECURITY.md](../VAULT_SECURITY.md) administrator guide and runbooks; capability comparison stays in docs/vault_security/ |

## Environment notes
- Tests: `/home/administrator/venv/bin/python manage.py test <modules>` with
  `PYTHONPATH=/home/administrator/.cache/b1-pydeps:/home/administrator/.cache/c360-pydeps`, serially; never the full
  suite (machine shared with other agents).
- Database is SQLite in production (MySQL supported); `default` cache is per-process LocMem, so cross-worker state
  uses database generation rows.
- Playwright + Chromium available for the user's Python (`~/.local/bin/playwright`, `~/.cache/ms-playwright/`), not in
  the venv; Node 22 under `~/.nvm`.
- Pending (cannot test here): physical YubiKey/FIDO2 USB and NFC keys, platform-authenticator attestation, MySQL run
  unless an instance is provided, Safari/Firefox.

## Log
- 2026-12-12: branch created; review and phase 1 started.
- 2026-12-13: design stage complete: inventory (33 confirmed gaps, 8 suspected), architecture, threat model, work packages (24), codex branch review (port, do not merge); roadmap Phase 151 (151.1–151.24, planned) — phases 119–150 are reserved by the unmerged dev/plan-master enterprise plan.
- 2026-12-13: WP-01 (151.1) on `dev/v-wp01`: `vault/policy.py` (`AccessRequest`, `Decision`, `decide`, `ACTIONS`,
  `ACTION_PERMS`, `audit_denial`), `vault/classification.py` (§4.2 defaults, stricter-of resolution; reads
  `classification`, `policy_overrides`, `VaultClassificationPolicy` when WP-06 adds them), `vault/policy_state.py`
  (inert adapters for WP-03/WP-07/WP-10: `active_lockdowns`, `active_suspension`, `policy_generation`,
  `hardware_key_required_for`, `hardware_credential_approved`). `gate_reveal`, `gate_portal_reveal`,
  `can_access_password` run on `decide()`; `disclose(access=…)` re-decides inside its transaction (re-run on a
  generation change) and claims single-use step-up stamps; `mark_fresh_auth` records via / credential / hardware class
  / single-use id. Deviation (recorded in `vault/policy.py`): the approval check runs before access rules, MFA and
  step-up, as `gate_reveal` did, so the refusal code clients branch on is unchanged. The portal-user channel rule is
  enforced on `web` only for now (where middleware already enforces it); WP-02b adds the bearer channels. Two-person
  approval (`approvers_required >= 2`) fails closed until WP-08 adds approver counts.
- 2026-12-13: WP-03 (151.2) on dev/v-wp03: vault 0019 security state models (+ codex table clean-up), accounts 0081 `vault_security_view` / `vault_security_admin` (off, pending), `vault/generation.py`, `vault/counters.py`, `vault/policy_state.py` (fills WP-01's stubs: `policy_generation`, `active_lockdowns`, `active_suspension`, plus `active_lockdowns_for`, `is_locked_down`, `is_suspended`, `can_view/admin_vault_security`); concurrency verified with 8 threads on a file SQLite database (production options); MySQL pending. Note: accounts 0081 number is also used by dev/tea-118 (`0081_roletemplate_threat_intel`); the coordinator needs a merge migration and must recompute untouched built-in seed checksums after both.
- 2026-12-13: WP-04 (151.3) on dev/v-wp04: vault/keystore.py, vault/recovery_kit.py, `vault_keys` command (init, status, export-recovery-kit/export-kit, verify-recovery-kit/verify-kit, restore-kit, rotate-root dry run first), vault 0020_keystore (depends on 0018 here; repoint to 0019 at merge), backup/off-host/snapshot exclusion. Deviations: default path `/etc/clientst0r/vault/root.key` (dedicated 0700 dir; `/etc/clientst0r` is 0755) and group-readable files are refused, not warned (owner brief: refuse looser than 0600/0700); kit AAD binds every header field, not only install id + kids; `rotate-root` here only adds a key (no data to re-wrap until WP-05a; WP-05b adds the job). Pending: Docker secret mount on a real container, MySQL. No diagnostic/support bundle exists in the code base today; `vault.keystore.is_excluded_path()` is the hook for one.
- 2026-12-13: WP-05a (151.6) on dev/v-wp05a: `vault/crypto/` (envelope v3 format, KEK/DEK lifecycle, write switch), `vault/models_envelope.py` (`VaultCustomerKey`, `VaultDataKey`), `record_uuid` + `crypto_version` on `Password`/`PersonalVault`, model dispatch, downgrade refusal (audit + critical system warning), `Password.reencrypt_for_organization()`, `decrypt_v2(record_crypto_version=3)` refuses legacy; `rotate_encryption_key` and upgrade snapshots skip v3 values. Deviations (ARCHITECTURE §2.5 notes): one migration `0021_envelope_v3` instead of 0021–0024; license key double-wrapped (column `enc2$` around v3). Follow-ups: WP-02a/02b switch the license-key reveal call sites (`vault/views.py` `password_reveal`, `api/serializers.py` `get_license_key`, `api/views.py` reveal body) to `Password.get_license_key()`; WP-18 calls `vault.crypto.keys.enable_envelope_writes()` after its preflight. Pending: MySQL.
- 2026-12-13: WP-06 (151.7) on dev/v-wp06: vault 0022_classification (depends on 0020_keystore; 0021 is WP-05a's, merge migration by the coordinator) adds `Password.classification` (default standard), `usage`, `protection`, `policy_overrides`, `VaultSecuritySettings.single_admin_mode` and `VaultClassificationPolicy` (`vault/models_classification.py`, bumps the policy generation). `vault/classification.py`: Critical built-in floors (bulk export, reason), global rows with mandatory fields, customer rows, stricter-only overrides, a row snapshot keyed by the policy generation (never cached inside a transaction), single-admin fallback (one approval + reason + admin notification + 15 min self-approval delay for WP-08), `lockout_problems()`/`FACTOR_AVAILABLE` (reason, ticket, policy approval, two-person approval, hardware key: False until WP-02a/b, WP-08, WP-07 set them). `disclose()` without `access=` decides for any classified entry (web/mobile reveal, OTP, QR enforce the classification before WP-02a/b route them); web/mobile views answer the refusal code. `_mfa_satisfied` accepts an SSO sign-in with confirmed MFA. Pages: Vault → Classifications (policy, single-admin mode) and per-entry Classification (lowering/relaxing needs `vault_security_admin` + identity confirmation; audited durably). Only enforced fields are editable (MFA, fresh-auth window, API/extension/mobile/portal reveal). Deviations: migration number 0022 (brief) instead of 0026 (WORKPACKAGES); request-approval/break-glass preconditions still read the legacy flag (WP-08). Finding for WP-03: `policy_state.snapshot()` caches rows read inside a transaction under a generation that may roll back and be reused.
- 2026-12-13: WP-11 (151.8) on dev/v-wp11: `audit/chain.py` seals new entries with an HMAC key derived from the root
  key file's newest active audit key (chain_kid `root:aN`; older entries keep the APP_MASTER_KEY kid and verify;
  `AuditChainState.root_key_required` forbids falling back once used — sealing stops, tick keeps copying/verifying, a
  critical warning names the problem); verify records `first_broken_seq` and a per-key summary; `audit/vault_fields.py`
  (§10.2 builder + `require_security_audit`), used by `record_disclosure` and `audit_denial` (no reason on refusals);
  `audit/retention.py` + `AuditRetentionPolicy` (audit 0006; vault 7 years, other 30 days, floor 30) caps
  `prune_before` at the first kept entry; `audit:integrity` page (vault_security_view/admin install-wide, Verify now,
  retention form: shortening needs identity confirmation, durable audit, announcement); `vault_keys`
  init/restore-kit/rotate-root write their audit row first in the same transaction and refuse when it fails.
  Deviations: no core 0150 `vault_audit_verify` task — the existing `audit_chain` task (enabled, every 5 min) already
  verifies daily; a second task would duplicate it, so a "not checked for 48 h" warning was added instead. No vault
  0023 migration was needed. Retention is a minimum period, never automatic deletion (clean-ups keep the two-admin
  approval of 94.2). `record_uuid` is `<app.model>:<pk>` until 151.6 adds record UUIDs (the builder picks those up).
  Pending: MySQL; lockdown/policy/approval events adopting `require_security_audit` (WP-10/WP-06/WP-08).
- 2026-12-13: WP-02b (151.5) on dev/v-wp02b: REST (`PasswordViewSet`), GraphQL, mobile and extension vault paths
  ask `decide()` on their own channel through `vault/channel_access.py` (list filtering per customer, metadata
  audit, refusal bodies, API-key scope, registrable-domain matching). Closed G-03, G-05..G-14, S-02, S-06; G-04: the
  move is checked with `decide(action='move')` (denial audited) but still answered 400 as since 51.148, because
  re-encryption for the target customer belongs to 151.6 (deviation from WORKPACKAGES "re-encrypts"). Read-scoped
  API keys: refused with `api_scope_write_required`; migration path `VAULT_API_READ_SCOPE_REVEAL_UNTIL` + system
  warning, no key revoked. `PORTAL_USER_BLOCKED_CHANNELS` now includes api/mobile/extension. Vault migration 0025
  (`WebExtensionAuthToken.mfa_verified`, `revoked_reason`, depends on 0020; needs a merge with WP-05a's 0021–0024).
  Fixture changes in existing tests (assertions unchanged): token-lifecycle tests grant a membership and a step-up;
  the mobile asset-link role gains `vault_edit`; the durable-audit mobile approval refusal expects 403 (was 202, by
  spec). Pending: extension master-password verification is still not required before reveal; mobile/extension
  clients and MySQL not exercised here.
- 2026-12-13: WP-02a (151.4) on dev/v-wp02a: `vault/views.py` — one Global View lookup (`_lookup_password`) and `decide()` with channel `web` for detail (`view_metadata`; reach refusal stays 404), reveal (`reveal_password` / `reveal_license_key` / `reveal_secure_notes`, inline gate copy removed, `disclose(access=)`), TOTP (`totp_code`) and QR (`totp_seed`), create, edit (`edit_secret` when a secret field changes), delete, request reveal (`request_approval`, 20/h) and break-glass (`break_glass`, 10/h), approvals (`approve`, after the existing approver rules), breach check (`server_use`, `purpose='automated'`, plus the entry's approval requirement without spending it, durable audit before decrypt via `disclose`, 30/h; closes G-24); My Vault detail/edit/create/delete decided with the item and audited durably (no title or text in audit rows; decrypt after the row; closes G-30). `portal/views.py` list and reveal through `decide(channel='portal')` with `audit_denial` and `code` in refusals. Refusal page wording for lockdown / suspension / outage (`templates/vault/access_denied.html`). Deviations: breach check runs as `purpose='automated'` (not counted, no policy step-up/MFA; rule step-up and approval still apply) — the WP text asks for both "not counted" and approval; the portal org-admin sharing page is not routed (policy has no portal `share` action; WP-01 owns `vault/policy.py`); list pages keep `filter_by_org_perm` (no per-row decide). G-17 was already closed by 51.147 (`personal_scope`); `decide()` now also enforces it on every web path.
- 2026-12-14: WP-02c (151.9) on dev/v-wp02c: `vault/server_use.py` (`ServerUse`, `server_disclose()`, `decide(channel='system', purpose='automated', action='server_use')` plus host-proof and the starting person's lockdown/suspension; one durable `vault_server_use` audit row per job before any decrypt, refusals by code and id) used by `check_password_breaches` (ids instead of titles in output; audit failure stops the run) and `netconfig/collector.py` (refusal on the target and audited); export decided per entry (`passwords_refused`); `PasswordAdmin` hardened (G-19); vault attachments need reveal reach and edit decide (G-20 partial); push payload without title (G-31); `disclose()` requires `access=` (shim removed; `_classified_access` kept, still referenced by `vault.tests_classification`); license-key reveals use `get_license_key()` (web, REST). Guard `vault/tests_no_direct_decrypt.py` (AST, reasoned allowlist). Isolation matrix `core/tests/test_vault_tenant_isolation.py`: 3 users (A tech, A tech + vault-less B member, A portal user) x 6 channels x 36 actions x 2 targets (B entry, another user's personal entry) = 136 cells plus positive controls; revocation / deactivation on the next request on web, REST, mobile, extension. Coverage table appended to INVENTORY.md. Deviation: the breach scan keeps its pre-existing results summary row next to the single server-use row (rows are append-only, the results are only known after decrypting). Remaining: per-file attachment audit and approval/access rules, tag counts.
- 2026-12-14: WP-08 (151.12) on dev/v-wp08: `vault/approvals.py` (bound requests, two-person decisions with a
  write-first lock, single-use claim as one conditional UPDATE with the whole binding, grants, window approvals,
  checkouts, sweep, revoke/offboarding/access review), `vault/models_approvals.py` (`VaultApprovalDecision`,
  `VaultAccessGrant`, `VaultCheckout`), binding columns on `VaultRevealRequest`, vault 0028_approvals (legacy rows
  bound to credential, requester, the credential's customer, channel/action `any`, `legacy_binding=True`; approved
  rows without an end get decided_at + 60 min), core 0154 `vault_grant_sweep` task, `vault/views_access.py` + Access
  card on the entry page, Vault Access / Access Review / Offboarding pages. `decide()`: request approval for
  policy-required approval, `find_usable` for the approval step, checkout exclusivity (`checked_out`, 409),
  single-admin self-approval only under the documented fallback (delay + reason + admin email). `disclose()` binds
  the claim to its channel/action and spends an approval for TOTP codes (G-02; window approvals/grants are not spent).
  `FACTOR_AVAILABLE` policy and two-person approval on; `lockout_problems` checks there are enough approvers.
  Phase 111 offboarding also cancels approvals/grants/checkouts; rotation uses `accounts.CredentialRotationTask`
  (WP-10's `VaultRotationTask` was not available; the coordinator can switch). Concurrency: 20 threads on a file
  SQLite database (WAL, IMMEDIATE) claim one approval once. Deviations: migration numbers 0028/0154 (pre-assigned);
  grants are standing pre-approvals and never add reach; approvals for the API/mobile/extension must be requested for
  that channel (or `any`) — the request form offers it; existing test fixtures that create approvals directly now
  name their binding. Pending: MySQL row locking on two-person decisions (`UPDATE` first, designed for it, not run).
- 2026-12-15: WP-18 (151.18) and WP-05c (151.21) on dev/c2-vault-migration (resumed after a crashed session that
  had started `vault/secret_fields_v3.py`): `vault/migration_tools.py` (preflight with backup reference, readability
  scan, mandatory dry run through dry-run jobs, `enable_writes`, `start_migration`, pause/resume/cancel, `verify`,
  `rollback`; status functions `status()`, `counts()`, `next_step()`, `latest_run()`, `precondition_problems()` for
  the dashboard and wizard packages), `manage.py vault_migrate`, Vault -> Vault Migration (`vault/views_migration.py`,
  folded under the Vault Key Rotation tab), `VaultMigrationRun` + `VaultCryptoState.field_writes` + job `target` /
  `cursor_key` + kinds `fields_to_v3` and status `cancelled` (vault 0032). `enc3$` format for every `secret_fields`
  column (HKDF of the root key, AAD = `cs0r-enc3|<kid>|` + column AAD), written only while `field_writes` is on;
  `check_secrets_storage` / `rotate_encryption_key` updated. Deviations: the backup is referenced (file metadata and
  SHA-256, or the last successful off-host backup) rather than restored into a temporary database; `finalize` (turn off
  legacy reads) not built; the vault license key column stays on `enc2$` (its envelope-v3 layer is inside). Tests:
  `vault/tests_migration_tools.py`.
- 2026-12-14: WP-16 (151.15) on dev/v-wp16: `vault/ai_boundary.py` — `no_vault_decrypt`/`vault_free` scope (vault record decrypts raise inside it: `open_field`, `decrypt_v2` password/TOTP/personal contexts, vault `enc2$` columns on load; integration credentials unaffected) around the ticket context builder, Analyze evidence, Troubleshoot observations, customer intelligence facts, the AI scrub, `gateway.call_provider`, the documentation AI guard and the floor plan call; `check_outbound` refuses vault objects, storage keys and vault ciphertext in prompts, evidence, observations, queued AnalysisJob evidence (re-checked at execution) and bug-report payloads (which are also pattern-scrubbed). The G-15 oracle and the decrypt-to-scrub path were already withdrawn by 51.145 (v3.17.896); prompt builders were already allowlist-based, so what the AI receives is unchanged. Tests: `psa_ai/tests_vault_exclusion.py` (13 classes, every AI entry point with standard + protected + personal synthetic entries). Deviation: no separate "allowlisted serializer" for vault entries was added because no AI builder references vault entries at all (an unused serializer would be dead code); legacy v2 password ciphertext has no marker and is caught by field name / object type only.
- 2026-12-14: WP-16 (151.15) finished after the crashed session: verified against the WP-16 spec (every acceptance case covered; no code changes needed); `psa_ai.tests_vault_exclusion` 28 tests pass; regression `psa_ai`, `vault`, `customer360`, `locations.tests_floor_plan_generate` 1577 tests pass; `core.tests.test_dev_status` + `test_roadmap_dashboard` pass after commit. Also corrects 151.2's implementation evidence to `accounts/migrations/0082_vault_security_permissions.py` (the file was renumbered; the stale 0081 path failed the generator). Pending: 151.21 integration/service credential least privilege; MySQL not exercised; `api_access` diagnostics and `version_diagnostic` were reviewed (no vault data) but not wrapped.
- 2026-12-14: WP-05b (151.10) on dev/v-wp05b (resumed after the first session crashed before committing; its work
  kept unchanged): `vault/crypto/jobs.py` job engine (`root_rewrap`, `customer_kek`, `credential_dek`, `legacy_to_v3`
  with dry run and originals kept encrypted in `VaultLegacyCiphertext`), `vault/models_rotation.py`
  (`VaultKeyRotationJob` with progress, rate/ETA, failures as record id + error class, lock timings), two-phase
  batches (crypto outside the IMMEDIATE write transaction; conditional UPDATE + read-back decrypt per item; 0.5 s
  write budget per transaction), claim token + heartbeat (stale 300 s) re-checked on every commit, crash resume,
  verification pass before `complete`; `vault_keys rotate-customer|rotate-credential|run-job|pause-job|jobs|retire`
  and `rotate-root --apply` creating an unstarted re-wrap job; scheduler task `vault_rotation_tick` (runs only
  administrator-started jobs); Vault → Vault Key Rotation page (install-wide `vault_security_view`, changes need
  `vault_security_admin` + identity confirmation); system warnings for failed/stalled jobs. Deviations: migration
  numbers vault 0027 / core 0152 (programme pre-assignment) instead of 0025 / 0147; `retire` also covers customer and
  record keys; jobs that write under the root key are refused unless a verified recovery kit covers the current root
  keys; `legacy_to_v3` jobs are created by the engine API only (151.18 tooling starts them after its preflight).
  Pending: MySQL run; real-size timing only via the opt-in `RotationBenchmark` (`VAULT_ROTATION_BENCH=N`); on existing
  installs there is nothing to rotate until 151.18 turns envelope writes on.
- 2026-12-14: WP-07 (151.11) on `dev/v-wp07`: `accounts/webauthn_attestation.py` (packed x5c + fido-u2f verification with `cryptography`: signature, §8.2.1 leaf rules, AAGUID extension, chain to configured roots with validity, CA and path-length checks), `accounts/hardware_keys.py` (mode disabled/optional/enforced_by_rules, approved-hardware classification re-checked on use, rules per user/role/customer/classification/credential, locked-out preview and all-administrators refusal, revocation, manual approval by another administrator, lost-key exemptions approved by a second administrator), accounts 0083 (`HardwareKeySettings`, `ApprovedAuthenticator`, `HardwareKeyRequirement`, `HardwareKeyExemption`, PasskeyCredential fields). Deviations: the mode lives in `accounts.HardwareKeySettings` instead of `VaultSecuritySettings.hardware_keys` (no vault migration); `HardwareKeyRequirement.password_pk` is an integer, not a foreign key (accounts migrations never depend on vault ones); the FIDO Metadata Service BLOB upload is not built (roots are pasted PEM). Pending: real YubiKey/FIDO2 USB and NFC keys, platform-authenticator attestation, browser ceremony. Resumed after the 03:42 crash and finished 2026-12-14: tests `accounts.tests_hardware_keys` 41 OK; regression with `accounts.tests_passkeys`, `vault.tests_policy`, `vault.tests_classification`, `core.tests.test_nav_reachability`, `core.tests.test_dev_status` 209 run, 208 OK (the one `test_dev_status` reconcile failure was the committed 151.2 evidence pointing at 0081; this commit corrects it to 0082). Revoke-then-register is the replacement flow; there is no separate replace button.
- 2026-12-14: WP-09 (151.13) on dev/v-wp09: `vault/detection.py` (rules, after-commit evaluation, dedupe by unique key
  with continuation of the open incident, DoS-safe suspensions from the actor's own suspendable counters only),
  `vault/notify.py` (push, e-mail for high/critical, customer-only webhooks, optional staff-only tickets; one bounded
  background worker, synchronous with `VAULT_NOTIFY_ASYNC=False`), `vault/views_incidents.py` + templates
  (incidents, detail with ack/note/resolve/reopen/lift, Detection settings with identity confirmation),
  `vault/models_detection.py` (vault 0029_detection: `VaultDetectionRule` seeded in monitor mode,
  `VaultDetectionSettings`, `VaultKnownDevice`), core 0153 (`vault_detection_prune` task). Hooks (additive):
  `disclose()` counts inside its transaction (refuses with 503 when the counter cannot be written),
  `audit_denial()` counts refusals against the attempting actor / source, `tech_access.protected.reauthenticate`
  counts failed step-ups, break-glass opens an emergency incident; `policy_state.suspension_for_request` applies only
  to disclosure actions (`SUSPENDED_ACTIONS`). Fix of the WP-06 finding: the "state written" mark now lives on the
  connection (Django reuses one Atomic object per decorated function and across threads, so the block-identity
  scope could serve a rolled-back snapshot); such reads are never cached and the per-request generation is not
  memoised. Deviations: rule action is fixed per rule (not an editable column); `hp_unlock_failures` is
  `unlock_failures` and also counts step-up failures (host-proof unlocks arrive with WP-12 via
  `detection.record_unlock_failure`); unrecognised devices notify only (no step-up yet); lockdown webhook events are
  left to WP-10, which can call `detection.emergency_access(kind='lockdown_recovery', ...)`. Pending: Customer 360
  count, security_alerts mirror, digest, MySQL.
- 2026-12-14 (continued after the first WP-09 session crashed before committing): finished the pending parts.
  `vault/notify.py`: one-way `security_alerts` mirror of high/critical incidents while `security_alerts_enabled` is on
  (one `SecurityIncident` per vault incident, found again by `asset_hint='vault-incident-<id>'`; customer-scoped under
  the customer, install-wide under `VaultDetectionSettings.ticket_organization` or not mirrored; title, rule, severity
  and link only — the summary is not copied because install-wide summaries can name other customers; resolved when
  the vault incident is resolved, reopen is not mirrored); digest of repeat occurrences (`send_digest`, at most one per
  15 minutes across workers via a compare-and-swap UPDATE on the new `VaultDetectionSettings.last_digest_at`, added to
  the still-uncommitted vault 0029; push to each security admin with only the incidents they may act on, e-mail when
  one is high/critical); repeats queue a check (spaced 30 s per process) and the `vault_detection_prune` task, now every
  15 minutes, sends whatever is left. Customer 360: `vault.detection.customer_open_incidents` + a strip in the
  Security section (`customer360/security_profile.py`, `_section_security.html`) for users holding
  `vault_security_view` at that customer; the section also shows when only incidents exist. Deviation: the count sits
  in the existing Security section instead of a new tab. Pending: device step-up, rapid-copy / privilege / policy /
  key-change monitors, MySQL.
  Also changed in this session: the "state written" mark (`vault/generation.py`) now records the open savepoint ids
  and applies only while they match (a rolled-back savepoint drops it), so a test or request transaction that
  changed state earlier no longer disables snapshot caching for the rest of the transaction (it broke
  `tests_security_state` one-query test); an outer transaction that rolled back keeps the mark until the connection
  is seen outside a transaction (never caching is the safe side). `SUSPENDED_ACTIONS` also holds `approve` and
  `share` (a suspended account cannot let someone else disclose; WP-02a's `test_suspended_approver_cannot_approve`).
  Tests: 273 across vault/customer360/core targeted modules pass (1 skip: service desk lookups not seeded).
- 2026-12-14: WP-10 (151.14) on dev/v-wp10 (resumed after the first session crashed before committing; its design
  kept): `vault/lockdown.py` (activate / recover / review list / rotation tasks / notify / session stamps),
  `vault/models_lockdown.py` + vault 0030 (`VaultLockdownRecoveryCode` Argon2id hash, `VaultRotationTask`; depends on
  0026_merge_vault_wave2), `vault/views_lockdown.py` + `templates/vault/security/` (Vault → Emergency Lockdown,
  detail with review list and rotation tasks, recovery-code page shown once), `manage.py vault_lockdown`
  (status, activate, recover, review, recovery-code), `user_logged_in` stamps the vault session generation
  (`vault/apps.py`), `policy_state.lockdowns_for_request` refuses a session whose stamp was ended, nav tab, operator
  doc [LOCKDOWN.md](LOCKDOWN.md). Deviations: migration 0030 (WORKPACKAGES says 0029, taken by WP-09); the recovery
  code hash lives in its own single-row table, not a `VaultSecuritySettings` field (that model is unreleased, and the
  release migration check refuses AddField on it); recovery is console-only for every scope (the optional UI recovery
  of narrow scopes in ARCHITECTURE §7.4 is not built); `recover()` and the command refuse to run inside the web server
  (`keystore.refuse_outside_console`); credential/classification/channel scopes end the sessions of users who
  disclosed in scope in the 30-day window, not of every user. `/vault/hp/state/` (`views_lockdown.hostproof_state`)
  is a stub answering locked/unlocked for install/user lockdowns and ended stamps; WP-12 owns the final endpoint
  (URL name `vault:hostproof_state`; move or replace it at merge). For the coordinator: when WP-09 merges, wire
  `vault.lockdown.report_emergency_access()` (a no-op hook called on commit after every recovery, tested) to
  `detection.emergency_access(kind='lockdown_recovery', ...)`; WP-17 should generate the recovery code in the
  wizard; WP-14 reads `VaultRotationTask` for the dashboard. Fix outside the package (additive, WP-01's file):
  `vault/disclosure.py` `_decide_in_transaction` re-reads the request-memoized policy generation inside the
  disclosure transaction; before, a view that had decided earlier in the request (detail lookup) decided again on the
  pre-transaction generation, and the multi-process race test caught a reveal committed after the lockdown commit.
  Pending: MySQL; real SMTP delivery.

- 2026-12-14 (coordinator): wave 3 merged on `dev/vault-int3`, then fast-forwarded to `dev/vault-hardening`:
  WP-02c, WP-08, WP-16 (first, tested 722 OK), then WP-05b, WP-07, WP-09, WP-10. Merge migrations vault
  `0031_merge_vault_wave3` (0027 rotation, 0028 approvals, 0029 detection, 0030 lockdown) and core
  `0155_merge_vault_wave3` + `0156_vault_wave3_task_types`. Integration decisions: `FACTOR_AVAILABLE` keeps policy and
  two-person approval (151.12) and hardware keys (151.11) on; break-glass records the 151.13 emergency-access incident
  and keeps the 151.12 approval answer; `vault.lockdown.report_emergency_access()` now calls
  `detection.emergency_access(kind='lockdown_recovery', reference='lockdown:<id>:<kind>')` (no user: console);
  navigation: Security Incidents and Emergency Lockdown moved to the Password Vault tab row (Configure budget 6),
  External audit copy reached from the Audit Log tab and page, Fail2ban from Firewall & GeoIP (settings rows budget
  12 after Audit integrity and Security keys were added); rotation `TransactionTestCase`s use `serialized_rollback`.
  Test infrastructure found while integrating (not product bugs): fasttest worker clones were copied from a WAL master
  without its newest writes (content types) — ~250 bogus IntegrityErrors; the local runner now checkpoints before
  cloning. Integration run (vault, audit, accounts keys/passkeys, AI exclusion, customer360, isolation, nav, roadmap,
  scheduler, authz, tech_access): 1818 tests, all pass except
  `audit.tests_vault_audit.RetentionTests.test_shorter_vault_policy_lets_the_clean_up_continue`, which fails
  intermittently only in large mixed runs (passes alone and in `audit`/`audit vault` runs). Fixed 2026-12-14: an
  `audit.health` failure count left by the durable-audit tests made the next save write a failure summary row
  (stamped now) between the aged rows; the retention tests reset it and the durable-audit tests clean up
  (reproduced, then 206 audit/durable/legacy-key tests OK). Main v3.17.900 merged in; 1570 tests OK (vault, audit,
  customer360, nav, settings menu, security, roadmap). Pending as before: MySQL, physical keys, browser ceremonies.

### 2026-12-14 — released as v3.17.902

The owner asked to ship. Waves 1–3 (151.1–151.15) merged with main v3.17.901 (core merge migration 0157) and
released as v3.17.902. Upgrade review: no migration reads, decrypts or rewrites a secret (record UUIDs and key rows
only); without a root key file the vault stays in legacy mode under `APP_MASTER_KEY`; existing credentials stay
Standard; hardware keys default to disabled and detection rules to monitor; `check_migrations.py --base origin/main`
OK (20 files, under 40 operations each). Still open: 151.16–151.24, MySQL, physical keys, browser ceremonies.
- 2026-12-15: 151.20 / 151.22 / 151.24 on dev/c1-vault-dashboard (base v3.17.902): `vault/security_summary.py`
  (aggregate counts only, unknown on error, install-wide vs customer-scoped viewers), Vault Security page
  (`vault/views_dashboard.py`, tab in Password Vault), read-only setup guide (`vault/views_setup.py`, no POST, no
  migration: state is read each time, so no wizard state table (WP-17's vault 0033) was needed),
  `docs/VAULT_SECURITY.md` (guide, runbooks, upgrade notes) and the in-app help section. Deviations: no score
  (`vault/scoring.py`) yet; navigation stays inside the vault section (tab budget) rather than Security → Vault
  Security. Reclassified from the code: 151.1 and 151.2 complete (callers and permission checks exist; registry
  marks `vault_security_view/admin` enforced); 151.7 note updated (only the reason/ticket prompts still block
  Critical).
- 2026-12-15 (S2, dev/s2-vault-verify from 285a94f10): verification of audit items 4, 5 and 7 recorded in
  [AUDIT_2026-12-15.md](AUDIT_2026-12-15.md). Gaps closed: single-use step-up stamps spent with a unique INSERT
  (`VaultStepUpClaim`, vault `0033_s2_stepup_claims`) so concurrent requests of one session cannot reuse one; key
  retirement opens every replacing key/field first; the no-direct-decrypt guard catches ciphertext columns handed to a
  decrypt call; external audit checkpoints (`audit_chain checkpoint` / `verify-checkpoint`); THREAT_MODEL section on
  audit limits against a compromised administrator. New tests: `vault/tests_s2_verify.py` (incl. 8-thread concurrent
  reveal and stamp tests on the file SQLite database), `audit/tests_s2_audit.py`. MySQL still not run (151.23).

- 2026-12-15: 151.16 / 151.17 / 151.19 on dev/s4-host-proof (base 4077adb9f, v3.17.905 merged), owner's remediation
  request §8. Built: `static/vault/hp/hpcrypto.js` (WebCrypto only; UMD, Node-testable), `static/vault/hp/hpui.js`
  (pages: enrol / unlock / passphrase change / recovery opt-in; protect an existing entry with fetch-back verification
  before the server copy is cleared; create an entry encrypted from the start; open, edit, browser-side TOTP, share,
  remove, re-key; recovery key creation and reset), `vault/models_hostproof.py` + vault `0034_s4_host_proof` (numbered
  after the parallel 0033_s2/0033_s3; the coordinator adds the merge), `vault/hostproof.py` (shape validation incl. a
  real P-256 key and fingerprint, policy, durable audit), `vault/views_hostproof.py` (session-only JSON, no-store,
  tightened per-page CSP, SRI via `vault/templatetags/vault_hostproof.py`), `decide()` stage 3b
  (`client_side_protected` for every server-side secret action on every channel; `hp_fetch`/`hp_write` web-only),
  model readers raise `ClientSideProtectedError`, `password_reveal ?field=totp_seed` (same gate/audit as the QR, so
  the browser can carry the seed into the ciphertext), lock badge in list and detail, setup-guide step 10 now optional
  with counts, `vault_crypto_report`, `vault_fix_plaintext_totp`, `metadata_report.py`. Tests: `vault/tests_hostproof.py`
  (Python reimplementation of the scheme; every server path refused; no plaintext / passphrase / private key anywhere
  in the database after protection; sharing, revocation, re-key; recovery; CSP/SRI; report/fix commands; runs the
  Node suite with a Python-written interop fixture when node exists), `vault/tests_js/hpcrypto.test.js` (node:test),
  CI `.github/workflows/vault-hp-js.yml`. Not done: real-browser run of the pages (none performed), MySQL, pins and
  key-change warnings, user key-pair rotation, M-of-N, personal recovery kit, PersonalVault items, extension/mobile
  clients, server-side metadata encryption + blind indexes for Standard entries.
