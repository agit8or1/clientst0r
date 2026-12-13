# Review of `codex/vault-incident-controls-20261212` (07221b643)

Reviewed 2026-12-13 against `dev/vault-hardening` (3.17.895 release branch, aaea27606). The branch is one commit on
top of bf2eac65e (v3.17.894), 17 files, about 375 lines. Since bf2eac65e the base has changed `vault/views.py`
(about 70 lines), so a merge would also conflict there. **Decision: do not merge. Port the ideas listed as keep or
fix into the work packages named below; replace the rest.** Package ids refer to [WORKPACKAGES.md](WORKPACKAGES.md).

Verdict legend: **keep** (port as is, small edits), **fix** (the idea stays, the implementation changes),
**replace** (superseded by the architecture), **drop** (not carried forward).

## Findings on the owner's concerns

| # | Concern | Finding |
|---|---|---|
| 1 | Global lock | **Confirmed.** `protect()` calls `state()` = `VaultState.objects.select_for_update().get_or_create(pk=1)` inside the disclosure transaction (security.py `state`, `protect`). On PostgreSQL every disclosure on every worker serialises on one row for the whole transaction, which in `disclose()` also includes the decrypt. On SQLite `FOR UPDATE` is ignored, but the `VaultEvent` insert takes the database write lock for the rest of the transaction anyway. `get_or_create(pk=1)` also races on first use (IntegrityError on the loser). The branch's own doc says "The singleton row serializes disclosures". |
| 2 | Env-var key allowlist | **Confirmed.** `key_required()` / `verified()` read `VAULT_APPROVED_KEY_HASHES` from `os.environ` on each call; changing it means editing the environment on every server and restarting. The allowlist is per individual credential (`credential_hash`), not per authenticator model, and it is install-wide (no per user, role, customer, classification or credential scope). Spec Phase 5 requires UI administration and those scopes. |
| 3 | "Not backup-eligible" = hardware | **Confirmed, partly mitigated.** `mark_key()` only issues a proof when `backup_eligible`, `backup_state` and `clone_warning` are all false, and `verified()` also requires the hash allowlist, so a device-bound platform passkey (Windows Hello, a device-bound Android key) is accepted only if an administrator lists its hash. But `vault_guard keys` lists every non-backup-eligible passkey as a candidate "hardware key", which invites exactly the mistake the spec forbids. No AAGUID or attestation is stored or checked. |
| 4 | Counter races and DoS | **Partly confirmed.** Counting is per actor (`request.user`) and only successful disclosures that reached `record_disclosure` are counted, so another user cannot push a victim over the threshold without the victim's own credentials or tokens: no direct cross-user DoS. Problems: (a) check-then-insert dedupe (`not recent.filter(kind='burst').exists()` then `create`) is racy across workers, so concurrent requests can file duplicate alerts and duplicate suspensions (harmless but noisy); it is only correct today because of the global lock in #1; (b) the 25th access suspends the account for all channels, and extension TOTP autofill, personal-vault views and edits and manual breach checks all count as "access", so normal extension use can suspend a legitimate user (self-DoS) and there is no automated-versus-human distinction; (c) a stolen API key or extension token suspends its owner everywhere (acceptable, but the suspension should be scoped to the channel that misbehaved where possible); (d) counts scan `VaultEvent` with `count()` on every disclosure, unbounded table, no retention. |
| 5 | Superuser-only console, one scope | **Confirmed.** `console()` checks `is_superuser`, lock only (no recovery in the UI, which is correct per spec), one install-wide scope. No customer, user, credential, classification, API-only or extension-only scope; no permission for non-superuser security administrators; no recovery instructions page before enabling. |
| 6 | `VaultEvent` without FKs or organization | **Mostly confirmed.** Integer columns (`actor`, `tenant`, `entry`) survive user and record deletion, which is right for evidence, but there is no organization FK for scoping who can see the event, no IP, channel, correlation id, reason or severity, no retention, no tamper evidence, and the events are not in `audit.AuditLog`. Fine as a counter table; not an audit or incident record. |
| 7 | Lock and recover both revoke | **Confirmed, behaviour is right, scope is wrong.** `change_lock()` cancels every pending/approved unused `VaultRevealRequest` and revokes every `WebExtensionAuthToken` on both lock and recover. Revoking on recover is correct (anything issued during containment is suspect, and the spec says recovery never restores old tokens or approvals). But it is install-wide even when only one customer or user is affected, it does not touch API keys or mobile tokens (they are instead refused by the `generation` timestamp check, which makes every pre-recovery API key and mobile token unusable for disclosure until reissued, with no UI telling the owner), and it does not end vault unlock sessions explicitly (relies on `vault_login_at`). |
| 8 | Migration 0019 | **No collision now.** Vault head on this branch is 0018; no other local or remote branch has a vault migration ≥ 0019 except the codex branch itself. Because we port rather than merge, the new migrations are renumbered per [ARCHITECTURE.md § Data model](ARCHITECTURE.md#data-model); `0019_vault_security` is not reused, so an install that ever applied the codex branch must be handled (see "Installs that ran the codex branch" below). |

Additional defects found:

- **Wrong error for lockdown on some channels.** `VaultAccessDenied` subclasses `DisclosureAuditError` (status 403), but
  `vault/views.py` `generate_otp_api` and `vault/extension_views.py` TOTP answer `DisclosureAuditError` with a
  hard-coded 503 and the "could not be recorded" wording, so lockdown and suspension look like an audit outage there.
- **Enforcement hooked into the audit writer.** `protect()` runs inside `record_disclosure`, so it fires only for paths
  that already audit through it. Paths that decrypt without `disclose` (manual breach check, scheduled breach scan,
  netconfig collector, AI secret scrub, personal vault) are not covered except the two the branch patched by hand.
  Policy must run before the decision to decrypt, not inside the audit write.
- **`password_test_breach` counted but still ungated.** The branch adds `protect()` there, yet the view still skips
  `gate_reveal` (approval, access rules, step-up) and decrypts before auditing.
- **`personal_guard` wraps whole views in `transaction.atomic`**, including the edit POST, and counts a personal note
  edit as a credential access with `tenant=None`.
- **Clock-based generation.** Recovery is enforced by comparing `time.time_ns()` on the locking worker with
  `vault_login_at` / token `created_at` written by other workers. Clock skew between hosts or a session created in the
  same microsecond window makes this fragile; a monotonic database counter is safer.
- **`login_stamp` only on interactive login.** Sessions created before the deploy have `vault_login_at = 0` and are
  refused after the first lock/recover (intended), but passkey and SSO logins that do not fire `user_logged_in`
  identically would also be refused. Needs checking per login path.
- **`mail_admins` only.** Alerts go to Django `ADMINS`, which is usually empty here; no in-app notification, ticket,
  webhook or security dashboard integration.
- **UI.** Unstyled console template (no page header component, no dark-mode tokens); a bare "Confirm with security
  key" link is added to the password list and personal vault for every user even when enforcement is off (a
  placeholder-style control the spec forbids); the console's "Vault security" button is superuser-only.
- **Tests.** `tests_security_guard.py` uses `SimpleNamespace` requests and patches `PasskeyCredential.objects.filter`,
  so it never runs the real disclosure views, never runs two workers and never touches the database engine's locking.
  The owner's spec asks for full integration tests instead.

## Per change

| File | Change | Verdict | Reason / where it goes |
|---|---|---|---|
| `vault/security_models.py` `VaultState` | Singleton lock row with `locked`, `generation` | **replace** | Replaced by scoped `VaultLockdown` rows plus a monotonic `VaultPolicyGeneration` counter read through a cached generation (WP-03). Keeps "persists across restarts". |
| `vault/security_models.py` `VaultEvent` | Event/counter table, integer refs | **replace** | Split into `VaultAccessCounter` (bucketed counters with atomic `F()` increments, WP-03/WP-09) and `VaultSecurityIncident` (WP-09); evidence goes to `audit.AuditLog` with the hash chain (WP-11). Integer refs without FK cascade are kept for evidence fields. |
| `vault/migrations/0019_vault_security.py` | Creates the two tables | **replace** | New numbering per ARCHITECTURE.md. |
| `vault/security.py` `protect()` | Global lock, lockdown, generation, key, counters, suspension | **replace** | Becomes `vault/policy.py` `decide()` (WP-01) plus `vault/detection.py` (WP-09). No `select_for_update`; lockdown and suspension read from cache-validated rows; counters are per-actor buckets. |
| `vault/security.py` `change_lock()` | Lock/recover, revoke tokens, cancel approvals | **fix** | Port the revocation set into `vault/lockdown.py` `activate()` / `recover()` (WP-10), scoped to the lockdown's target, extended to API keys, mobile tokens, vault unlock sessions, approvals, checkouts and grants; never restore on recovery. |
| `vault/security.py` thresholds 10/5 min, 25/15 min, 5 customers/5 min | Hard-coded | **fix** | Same defaults as the spec, stored in `VaultDetectionRule` rows editable in the UI, monitor-only vs enforce (WP-09). |
| `vault/security.py` `alert()` | `VaultEvent` + `mail_admins` on commit | **fix** | Keep "notify on commit, robust"; route through incidents, in-app notification, email, webhook and optional ticket with dedupe (WP-09). |
| `vault/security.py` `login_stamp()` | Session stamp on login | **keep (idea)** | Becomes the session's `vault_auth_generation` stamp compared with the policy generation (WP-10). Check every login path (password, passkey, OIDC). |
| `vault/security.py` `mark_key()` / `verified()` | 60 s security-key proof in session; env allowlist; non-backup-eligible heuristic | **replace** | WP-07: approved authenticator policy by AAGUID and attestation stored at enrolment, administered in the UI; proof bound to session, user, credential, channel and a single-use challenge. The 60 s proof window idea is kept as the step-up freshness for hardware-key policies. |
| `vault/security_views.py` `console()` | Superuser LOCK form with step-up | **fix** | Port the "fresh auth + typed confirmation" pattern into the scoped lockdown console (WP-10), gated by a new `vault_security_admin` permission plus step-up, recovery instructions shown first. |
| `vault/security_views.py` `personal_guard` | Wraps personal vault views | **replace** | Personal vault reads go through `decide()` with `channel=web`, `object_kind=personal` (WP-02), no view-wide transaction. |
| `vault/management/commands/vault_guard.py` | status / lock / recover / keys / rotation-review | **fix** | Port as `vault_lockdown` command (status, activate with scope, recover with `--confirm-recovery` and recovery-code check) (WP-10); `rotation-review` becomes the affected-credential review list built from the audit log (WP-10); `keys` dropped (misleading, see #3). |
| `vault/disclosure.py` hook in `record_disclosure` | `protect()` inside the audit write; `VaultAccessDenied` | **replace** | Policy runs in `disclose()` before the approval claim and audit (WP-01). Keep a distinct denial exception with status 403 and a stable code (`lockdown_active`, `vault_suspended`); fix every caller that hard-codes 503. |
| `vault/apps.py` `ready()` signal | Connects `login_stamp` | **keep** | Same mechanism for the session generation stamp (WP-10). |
| `vault/models.py` import of security models | Re-export | **replace** | New models live in `vault/models_security.py` imported from `vault/models.py` (same pattern). |
| `vault/views.py` `password_test_breach` `protect()` | Counts breach checks | **replace** | WP-02 routes the breach check through `decide(action=server_use)`; it must not count as a human disclosure. |
| `vault/views.py` personal views `@personal_guard` | | **replace** | See above. |
| `vault/views.py` `vault_key_required` context | Banner flag | **replace** | Step-up UI comes from the policy decision (`step_up` reason names the required factor) (WP-07). |
| `accounts/passkey_views.py` `mark_key()` call after step-up | | **fix** | WP-07 records the authenticator class (approved hardware or not) on the fresh-auth stamp in `tech_access.protected.mark_fresh_auth`. |
| `templates/vault/security_console.html` | Unstyled console | **replace** | WP-10 / WP-14 templates with the page header component and design tokens. |
| `templates/vault/password_list.html`, `personal_vault_list.html` | Always-visible "Confirm with security key" link | **drop** | Shown even when enforcement is off; the step-up prompt appears only when a decision asks for it. |
| `templates/vault/password_detail.html` | Banner when key required | **replace** | Same as above. |
| `docs/VAULT_GUARD.md` | Operator notes | **fix** | Its honest limitations text (copies already disclosed, host isolation, no attestation) is carried into `docs/vault_security/` operator docs (WP-17). |
| `vault/tests_security_guard.py` | Mocked unit tests | **replace** | Integration tests through the real views and channels, plus a two-process concurrency test (WP-03, WP-09, WP-10, WP-16). |

## Installs that ran the codex branch

The branch was never merged or released, so no production install should have `vault.0019_vault_security` applied.
WP-03's first migration checks `django_migrations` for that name and, if present, drops the two codex tables
(`vault_vaultstate`, `vault_vaultevent`) after copying any non-`access` events into the audit log, so the new 0019
applies cleanly. This is a defensive no-op everywhere else.
