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
| 1 | Access path inventory, central policy and disclosure service, tenant isolation tests | inventory complete; WP-01 `decide()` built (dev/v-wp01); WP-02a web/My Vault/portal paths routed (dev/v-wp02a) | WP-01, WP-02a, WP-02b, WP-02c | [INVENTORY.md](INVENTORY.md): 33 confirmed gaps (4 high), 8 suspected |
| 2 | Per-customer envelope encryption | planned | WP-04, WP-05a, WP-05b, WP-05c | |
| 1 | Access path inventory, central policy and disclosure service, tenant isolation tests | inventory complete; implementation planned | WP-01, WP-02a, WP-02b, WP-02c | [INVENTORY.md](INVENTORY.md): 33 confirmed gaps (4 high), 8 suspected |
| 2 | Per-customer envelope encryption | in progress | WP-04, WP-05a, WP-05b, WP-05c | WP-04 root key store + recovery kit implemented (dev/v-wp04, 151.3): [ROOT_KEY.md](ROOT_KEY.md); WP-05a envelope v3, record UUIDs, mixed-version reads (dev/v-wp05a, 151.6), writes off by default |
| 3 | Host-proof high security vault | planned | WP-12, WP-13 | priority; libsodium.js sumo 0.8.4 chosen |
| 4 | Security classifications | WP-06 built (dev/v-wp06), partial | WP-06 | Critical not assignable until WP-02a/b reason prompts and WP-08 two-person approval |
| 5 | Optional hardware security keys | planned | WP-07 | physical-key tests pending (no keys here) |
| 6 | Suspicious access detection | WP-03 state built (dev/v-wp03); WP-09 planned | WP-03, WP-09 | counters, incidents, suspensions, DoS-safe metrics (151.2) |
| 7 | Emergency vault lockdown | WP-10 built (dev/v-wp10), partial | WP-03, WP-10 | [LOCKDOWN.md](LOCKDOWN.md); console-only recovery |
| 8 | Encrypt sensitive metadata | planned | WP-15 | |
| 9 | Sharing and approvals | planned | WP-08 | |
| 10 | Auditing and tamper detection | in progress | WP-11 | WP-11 built (dev/v-wp11, 151.8): root-file audit key, §10.2 fields, Integrity page, warnings, retention |
| 11 | AI and integration security | planned | WP-16 | G-15 oracle is high severity: do early |
| 12 | Vault Security dashboard | planned | WP-14 | |
| 13 | Security setup wizard | planned | WP-17 | |
| 14 | Backup, recovery and migration | planned | WP-18 (+ WP-04, WP-05b) | |
| 15 | Automated security testing | planned | every package + WP-19 | runs alongside every phase |
| 16 | Documentation and release | planned | WP-20 | capability comparison stays in docs/vault_security/ |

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
