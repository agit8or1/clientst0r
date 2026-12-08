# Agit8or Identity — Adopting it in an Agit8or app

> **Status: adoption checklist.** Agit8or Identity (the shared Keycloak) is
> **not deployed yet** (MIGRATION.md Phase A awaits owner approval).
> Clientst0r is the first app to implement the relying-party side
> (`oidc_sso/`, v3.17.690, unit-tested against a fake OP, not yet run against
> a live Keycloak — CLIENTST0R_TASKS.md); Rem0te's side is a proposal
> (REM0TE_HANDOFF.md). Future apps (Office Unbound, ExploitHound,
> MailThreatZero, Roots-HQ, m0nitor, MyAppDone, …) follow this checklist; §9
> names the Clientst0r tests that already cover each conformance case.

The app is an OIDC Relying Party against **any certified OP**; do not code
against Keycloak-specific APIs outside a small adapter module (claim
normalisation per ARCHITECTURE.md §4.4, `acr` names). The shared OP is
Keycloak (realm `agit8or`, one Organization per MSP); the app's client gets
client roles `<org-alias>:<role>`, `Full scope allowed` off, back-channel
logout URL + session required, and a per-client assignment-gate flow.

## 1. Registration

- [ ] Request a client at the OP: confidential client (server-side web) or
      public client with PKCE (native/SPA backed by a BFF — tokens must still
      stay server-side).
- [ ] App key (`agit8or.app` value) agreed, e.g. `exploithound`.
- [ ] Exact redirect URI(s), post-logout redirect URI(s), back-channel logout
      URI registered. No wildcards.
- [ ] Role keys for the app defined at the OP (coarse; e.g. `admin`,
      `analyst`, `readonly`).
- [ ] Token endpoint auth: `private_key_jwt` preferred, `client_secret_basic`
      acceptable. Secret/key stored encrypted, never in the repo.

## 2. Login

- [ ] Use a maintained OIDC / JOSE library (Python: Authlib, or PyJWT +
      `cryptography` as Clientst0r's `oidc_sso` does; Node: openid-client;
      Go: coreos/go-oidc + x/oauth2). Discovery from the issuer URL. No
      custom crypto.
- [ ] Authorization Code + PKCE S256 only; `state` and `nonce` stored
      server-side; scopes `openid email profile agit8or`.
- [ ] Validate ID token: signature (JWKS, refresh on unknown `kid`,
      rate-limited), `iss` exact, `aud`/`azp`, alg allowlist (no `none`, no
      `HS*`), `exp`, `iat` skew ≤ 120 s, `nonce`.
- [ ] Validate the org / assignment claims: with the normalised `agit8or`
      object — known `v`, `app` = own key, `status=active`, at least one
      bound org with `assigned=true`; with Keycloak's native claims (what
      Clientst0r does) — pinned org alias (+ id) in the `organization` claim,
      only `<alias>:` client roles counted, at least one mapped role.
- [ ] No tokens in URLs, `localStorage` or `sessionStorage`; session cookie
      HttpOnly + Secure + SameSite; rotate session id at login;
      `Referrer-Policy: no-referrer` on the callback; scrub `code`/tokens
      from logs.

## 3. Accounts and authorisation

- [ ] Identity key is `(iss, sub)`; store in an external-identity table with a
      unique constraint. **Never link or match by email.**
- [ ] JIT only with `email_verified=true` + explicit assignment + at least
      one mapped role; email collision → refuse and point to the linking
      flow.
- [ ] Mapping table `(provider, org_id, role_key) → local role`; unmapped
      keys grant nothing; mapped grants tagged by source and reconciled on
      every login; manual grants untouched.
- [ ] `orgs[].customers` is a ceiling, never a grant.
- [ ] `platform_admin` is not mapped to any app super-admin.
- [ ] Authorisation stays local and is re-checked on every request from the
      app's DB — claims are not consulted after login.
- [ ] Install/tenant bound to explicit OP org ids; other orgs ignored.

## 4. MFA and step-up

- [ ] Treat a session as MFA only when `acr ∈ {urn:agit8or:acr:mfa,
      urn:agit8or:acr:phr}` and `amr` is consistent.
- [ ] Sensitive actions: redirect with `max_age` (default 300) and
      `acr_values`; verify `auth_time` and `acr` on return.

## 5. Sessions and logout

- [ ] Store `sid`, `auth_time`, `acr` with the local session; index sessions
      by user and by `(iss, sid)`.
- [ ] App session never exceeds 8 h absolute; renew with `prompt=none`.
- [ ] RP-initiated logout: kill local session, then redirect to
      `end_session_endpoint`.
- [ ] Back-channel logout endpoint: validate `logout_token` (signature,
      `iss`, `aud`, `events`, no `nonce`, `sid`/`sub`, `jti` replay), kill
      sessions, return 200, no redirect, CSRF-exempt for that route only.
- [ ] Admin "sign out everywhere" for a user (per-user `sessions_valid_after`).

## 6. Separation from Agit8or Connect

- [ ] Never accept an Identity ID/access/logout token on any app-to-app
      endpoint; reject Identity issuers and non-Connect `typ` there.
- [ ] Never forward a user's tokens to another app. Acting for a user uses a
      Connect delegation assertion issued from the user's live local session
      (ARCHITECTURE.md §9).
- [ ] Separate keys, stores, audit event names (`auth.sso.*` vs
      `integration.*`) and admin permissions for Identity settings vs
      Connect settings.

## 7. Break-glass and resilience

- [ ] One sealed local emergency admin: shell-only enable with TTL, local MFA
      mandatory, never SSO-linked, alerts on enable and login, separate
      login route that works when SSO is enforced.
- [ ] OP outage: existing sessions continue; clear error on SSO login;
      fallback paths per the app's enforcement mode.
- [ ] Enforcement mode per org: `off | optional | enforced`.

## 8. Audit

- [ ] Events: `auth.sso.login`, `auth.sso.login_refused` (with reason),
      `auth.sso.link`, `auth.sso.unlink`, `auth.sso.jit_created`,
      `auth.sso.stepup`, `auth.sso.backchannel_logout`,
      `auth.sessions.revoked`, `auth.breakglass.enabled`,
      `auth.breakglass.login`. Include `iss`, `sub`, `sid`, `acr`, IP, user
      agent; never tokens. (Clientst0r's names: `sso_login`,
      `sso_login_denied`, `sso_link`, `sso_unlink`, `sso_step_up`,
      `sso_backchannel_logout`, `sso_config_change`,
      `oidc_sso_2fa_accepted`; session sign-out is action `logout` with
      `op=sign_out_sessions`.)

## 9. Conformance tests (must pass before an app is registered in production)

Run with a fake OP (locally minted JWKS/tokens) in unit tests, then against
the staging OP.

| ID | Test | Pass condition | Clientst0r coverage (`oidc_sso/tests.py` unless noted) |
|---|---|---|---|
| C01 | Valid login | Session created, `(iss, sub)` linked | `LoginFlowTests` (`test_happy_path`) |
| C02 | `aud` = another app | Refused | `TokenValidationTests` (`test_wrong_aud`, `test_wrong_azp`, `test_multiple_aud_needs_azp`) |
| C03 | `iss` differs (incl. trailing slash) | Refused | `TokenValidationTests` (`test_wrong_iss`, `test_discovery_issuer_must_match`); `LoginFlowTests` (`test_wrong_issuer_in_token`) — exact string compare in `tokens.py` |
| C04 | `alg=none` / `HS256` signed with client secret | Refused | `TokenValidationTests` (`test_alg_none_rejected`, `test_hs256_rejected`); `AdminTests` (`test_hs_algorithms_cannot_be_configured`) |
| C05 | Wrong / missing `nonce`; replayed `state` | Refused | `TokenValidationTests` (`test_nonce_mismatch`); `LoginFlowTests` (`test_state_mismatch`, `test_state_single_use`, `test_nonce_replay_rejected`) |
| C06 | Missing PKCE verifier at token exchange | OP refuses; app shows error | `LoginFlowTests` (`test_pkce_verifier_mismatch`) — fake OP; live OP pending |
| C07 | Email equals an existing user, new `sub` | Not linked, no JIT | `LoginFlowTests` (`test_email_match_never_links`); Azure: `accounts/tests_azure_sso.py::AccountMatchingTests` |
| C08 | `email_verified=false` | No JIT | `LoginFlowTests` (`test_jit_requires_verified_email`) |
| C09 | No `assigned` bound org | Refused | `LoginFlowTests` (`test_msp_pin_alias_mismatch`, `test_no_role_denied`) — native-claims form |
| C10 | Only unbound-org entries | Refused | `LoginFlowTests` (`test_msp_pin_id_mismatch`, `test_other_orgs_roles_discarded`) |
| C11 | Unknown `agit8or.v` / wrong `app` / `status≠active` | Refused | Not applicable: Clientst0r does not consume the `agit8or` object (CS-ID-11); disabled local account: `LoginFlowTests` (`test_inactive_user_denied`) |
| C12 | Role removed between logins | Mapped grant removed, manual grant kept | `MappingTests` (`test_sso_memberships_reconciled_manual_untouched`, `test_removal_applies_even_when_login_refused`) |
| C13 | `customers` narrower than local scope | Effective scope is the intersection | `MappingTests` (`test_customer_claims_narrow_managed_staff`, `test_customer_claims_never_widen_assigned_scope`) |
| C14 | `platform_admin=true` | No app super-admin | `MappingTests` (`test_never_grants_superuser`); `platform_admin` is never read |
| C15 | `acr=pwd` | Not treated as MFA | `MFATests` (`test_idp_password_only_not_accepted`, `test_local_totp_required_when_idp_mfa_not_accepted`) |
| C16 | `acr=mfa`, `amr=["pwd"]` | Rejected as inconsistent | `MFATests` (`test_mfa_rules`) |
| C17 | Step-up with stale `auth_time` / lower `acr` | Action refused | `StepUpAndLinkTests` (`test_stepup_stale_auth_time_refused`, `test_stepup_needs_idp_mfa_when_user_has_totp`); `TokenValidationTests` (`test_max_age`) |
| C18 | Back-channel logout by `sid` | Only matching sessions killed | `BackChannelLogoutTests` (`test_kills_session_by_sid_and_rejects_replay`, `test_other_sid_untouched`) |
| C19 | Back-channel logout by `sub` only | All user sessions killed | `BackChannelLogoutTests` (`test_sub_only_kills_all_sso_sessions`); epoch: `accounts/tests_session_epoch.py::EpochMechanicsTests` |
| C20 | Logout token with `nonce` / wrong `events` / replayed `jti` | 400, nothing killed | `BackChannelLogoutTests` (`test_nonce_or_missing_event_rejected`, `test_kills_session_by_sid_and_rejects_replay`, `test_invalid_signature_rejected`, `test_unit_validation`) |
| C21 | RP-initiated logout | Local session gone, redirect to OP end-session | `LoginFlowTests` (`test_rp_initiated_logout`, `test_local_logout_unchanged`) |
| C22 | Tokens in URL / web storage | None found (grep test of templates + HTTP capture) | Partial: `LoginFlowTests` (`test_no_tokens_in_audit_log`); no template grep / HTTP-capture test yet |
| C23 | Identity token on a Connect endpoint | Refused | Not covered by a test yet |
| C24 | Break-glass: web enable attempt; TTL expiry; login alert | Refused; disabled; alert sent | Not built (CS-ID-13) |
| C25 | OP unreachable | Existing sessions OK; clear error; fallback per mode | Implemented (`views.login_start` catches `OPError`, local sign-in unaffected) but not covered by a test yet; outbound guard: `SSRFTests` |
