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
| 2 | Per-customer envelope encryption | in progress | WP-04, WP-05a, WP-05b, WP-05c | WP-04 root key store + recovery kit implemented (dev/v-wp04, 151.3): [ROOT_KEY.md](ROOT_KEY.md) |
| 3 | Host-proof high security vault | planned | WP-12, WP-13 | priority; libsodium.js sumo 0.8.4 chosen |
| 4 | Security classifications | planned | WP-06 | |
| 5 | Optional hardware security keys | planned | WP-07 | physical-key tests pending (no keys here) |
| 6 | Suspicious access detection | WP-03 state built (dev/v-wp03); WP-09 planned | WP-03, WP-09 | counters, incidents, suspensions, DoS-safe metrics (151.2) |
| 7 | Emergency vault lockdown | planned | WP-03, WP-10 | |
| 8 | Encrypt sensitive metadata | planned | WP-15 | |
| 9 | Sharing and approvals | planned | WP-08 | |
| 10 | Auditing and tamper detection | planned | WP-11 | hash chain already exists (audit/chain.py) |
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
- 2026-12-13: WP-02a (151.4) on dev/v-wp02a: `vault/views.py` — one Global View lookup (`_lookup_password`) and `decide()` with channel `web` for detail (`view_metadata`; reach refusal stays 404), reveal (`reveal_password` / `reveal_license_key` / `reveal_secure_notes`, inline gate copy removed, `disclose(access=)`), TOTP (`totp_code`) and QR (`totp_seed`), create, edit (`edit_secret` when a secret field changes), delete, request reveal (`request_approval`, 20/h) and break-glass (`break_glass`, 10/h), approvals (`approve`, after the existing approver rules), breach check (`server_use`, `purpose='automated'`, plus the entry's approval requirement without spending it, durable audit before decrypt via `disclose`, 30/h; closes G-24); My Vault detail/edit/create/delete decided with the item and audited durably (no title or text in audit rows; decrypt after the row; closes G-30). `portal/views.py` list and reveal through `decide(channel='portal')` with `audit_denial` and `code` in refusals. Refusal page wording for lockdown / suspension / outage (`templates/vault/access_denied.html`). Deviations: breach check runs as `purpose='automated'` (not counted, no policy step-up/MFA; rule step-up and approval still apply) — the WP text asks for both "not counted" and approval; the portal org-admin sharing page is not routed (policy has no portal `share` action; WP-01 owns `vault/policy.py`); list pages keep `filter_by_org_perm` (no per-row decide). G-17 was already closed by 51.147 (`personal_scope`); `decide()` now also enforces it on every web path.
