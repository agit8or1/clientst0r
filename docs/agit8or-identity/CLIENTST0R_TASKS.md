# Agit8or Identity — Clientst0r task list

> **Status (audited from the code 2026-12-08, v3.17.883): Clientst0r client
> side implemented — 11 tasks implemented, 1 partial, 2 not started.** The
> generic OIDC client (CS-ID-02, roadmap 80.3, v3.17.690) is unit-tested
> against a fake OP but **not yet verified against a live Keycloak** (no IdP
> is deployed; MIGRATION.md Phase A awaits owner approval). Web "sign out
> everywhere" (CS-ID-03, roadmap 80.2) shipped in v3.17.689 and the Azure AD
> matching fix (CS-ID-01) in v3.17.688. Break-glass (CS-ID-13) and
> enforcement mode (CS-ID-14) are not started. The original design text of
> each task is kept; **As built** notes record where the code differs.
> Operator documentation: `docs/OIDC_SSO.md`.

Ordering: CS-ID-01 and CS-ID-03 were independent of any IdP and shipped
first. CS-ID-02 and CS-ID-04..12 are MIGRATION.md Phase B and shipped
together in v3.17.690 as the `oidc_sso` app. CS-ID-13/14 belong to Phase E.

| Task | Status | Main code |
|---|---|---|
| CS-ID-01 Azure AD matching | implemented v3.17.688 | `accounts/azure_auth.py` |
| CS-ID-02 Generic OIDC client | implemented v3.17.690 | `oidc_sso/` |
| CS-ID-03 Sign out everywhere | implemented v3.17.689 | `accounts/session_epoch.py` |
| CS-ID-04 Back-channel logout | implemented v3.17.690 | `oidc_sso/views.py` `backchannel_logout` |
| CS-ID-05 RP-initiated logout | implemented v3.17.690 | `oidc_sso/views.py` `SSOLogoutView` |
| CS-ID-06 Claim → membership mapping | implemented v3.17.690 | `oidc_sso/mapping.py` |
| CS-ID-07 JIT provisioning | implemented v3.17.690 | `oidc_sso/views.py` `_jit_create` |
| CS-ID-08 Linking flows | partial | `oidc_sso/views.py`, `oidc_sso/admin_views.py` |
| CS-ID-09 2FA via `acr`/`amr` | implemented v3.17.690 | `accounts/sso_mfa.py`, `oidc_sso/claims.py` |
| CS-ID-10 Step-up via OIDC | implemented v3.17.690 | `oidc_sso/views.py` `stepup_start` / `_finish_stepup` |
| CS-ID-11 Assignment and tenant checks | implemented v3.17.690 (adapted) | `oidc_sso/claims.py` `check_msp_pin` |
| CS-ID-12 Tests, fixtures, docs | implemented v3.17.690 | `oidc_sso/tests.py`, `docs/OIDC_SSO.md` |
| CS-ID-13 Break-glass account | not started | — |
| CS-ID-14 Enforcement mode | not started | — |

---

### CS-ID-01 — Fix Azure AD account matching (security, independent)

**Status: implemented v3.17.688** — `accounts/azure_auth.py`:
`verify_id_token()` (:222) validates the ID token itself (RS256 against
Microsoft's keys, `aud`, `exp`, flow nonce, `iss` = `…/<tid>/v2.0`, `tid` in
`allowed_tenants()` :179); `resolve_sso_user()` (:314) finds the account only
by the stored `UserProfile.azure_ad_oid` + `azure_ad_tid`
(`accounts/models.py` :795/:802), refuses a tenant mismatch, and on an e-mail
match refuses and records an `AzureADLinkRequest` (`accounts/models.py`
:2735). Auto-create is off by default (`load_azure_config()` :125) and
`_create_sso_user()` (:376) adds no organisation membership and no rights.
Linking: user-initiated after re-authentication
(`accounts/oauth_views.py` `azure_link_start` :56), or an administrator
confirms the recorded request with their password
(`azure_link_request_decide` :213). Tests:
`accounts/tests_azure_sso.py::IdTokenVerificationTests`,
`::AccountMatchingTests`, `::SignInFlowTests`, `::AdminConfirmedLinkTests`.

**As built (deviations):** no bulk backfill command — existing users link
through the user flow or the admin-confirmed link request instead; a
superuser with a pre-v3.17.688 automatic link must link again once. When
auto-create is switched on there is no `xms_edov` / verified-domain check;
the new account simply has no access until an administrator assigns it.

Original design: link by `(tid, oid)` from the validated ID token; pin
allowed `tid`s; no silent e-mail linking; auto-create off by default and
without org membership. Tests: e-mail collision does not link; `(tid, oid)`
match links; wrong `tid` refused; auto-create off by default; no auto org
membership.

### CS-ID-02 — Generic OIDC client

**Status: implemented v3.17.690 (not verified against a live Keycloak)** —
app `oidc_sso/`, mounted at `accounts/sso/oidc/` (`config/urls.py`),
`oidc_sso.apps.OidcSsoConfig` in `INSTALLED_APPS`, `oidc_sso.backends.OIDCBackend`
last in `AUTHENTICATION_BACKENDS` (`config/settings.py` :356; it never accepts
credentials — the callback calls `login()` with it).

| Module | Role |
|---|---|
| `models.py` | `OIDCProvider`, `OIDCIdentity` (unique `(issuer, sub)` and `(provider, user)`), `OIDCRoleMapping`, `OIDCCustomerMapping`, `OIDCManagedMembership`, `OIDCManagedScope`, `OIDCSession`, `ReplayRecord` |
| `client.py` | authorize URL (PKCE S256, `state`, `nonce` in the server session, single use, 10 min TTL, max 5 pending), code exchange, userinfo, `end_session_url` |
| `discovery.py` | discovery (its `issuer` must equal the configured one), JWKS cache, one throttled refetch on unknown `kid` |
| `tokens.py` | `validate_id_token`, `validate_logout_token` (PyJWT) |
| `claims.py` | Keycloak adapter: `check_msp_pin`, `extract_roles`, `mfa_satisfied` |
| `mapping.py` | role / customer mapping and reconciliation |
| `keys.py` | RSA key pair for `private_key_jwt`, public JWK(S), client assertion |
| `http.py` | all OP traffic through `core/safe_http.py` (SSRF guard, optional private CA) |
| `views.py` | login, callback, link, unlink, step-up, local-code verify, back-channel logout, JWKS, `SSOLogoutView` |
| `admin_views.py` | Administration → Security → Single sign-on (OIDC); permission `manage_sso_settings` (`permissions.py`) |
| `audit.py` | `AuditLog` entries without tokens or codes |

Validation (`tokens.py` `_decode`): algorithm allowlist RS256/PS256/ES256/EdDSA
(no `none`, no `HS*`, not configurable to HS), `iss` exact string, `aud`
contains the client id, `azp` = client id when present and required with
several audiences, `exp`/`iat`/`nbf` with 60 s leeway, `iat` no older than
600 s, `nonce`, `at_hash` when present, `auth_time` vs `max_age`. Callback
responses set `Referrer-Policy: no-referrer` and `Cache-Control: no-store`.
Login button on the staff login page (`templates/two_factor/core/login.html`,
`{% oidc_login_buttons %}`) only while a provider is enabled; a disabled
provider 404s every endpoint.

**As built (deviations):**
- **PyJWT 2.x + `cryptography` instead of Authlib**; no new production
  dependency. Only library primitives, no custom crypto.
- App `oidc_sso/` instead of `accounts/oidc/`; `OIDCIdentity` instead of
  `ExternalIdentity`; URLs under `/accounts/sso/oidc/<slug>/…` instead of
  `auth/oidc/<slug>/…`; account page `/accounts/sso/oidc/account/` instead of
  `profile/identity/link/`.
- Claims are read in Keycloak's native shape (`organization` claim +
  `resource_access.<client_id>.roles`, both paths configurable); the
  normalised `agit8or` v1 object is not built or required, so there is no
  `agit8or.v` / `app` / `status` check (see CS-ID-11).
- No `min_acr_for_2fa`: MFA acceptance is an explicit switch
  (`accept_idp_mfa`, default off) plus lists of `acr` and `amr` values.
- Protected changes are superuser-only checks, not the two-administrator
  ProtectedChange flow (issuer/MSP pin change once accounts are linked,
  privileged role mappings, SSO-managed staff roles, pre-linking a superuser).

Tests: `oidc_sso/tests.py::LoginFlowTests`, `::TokenValidationTests`,
`::DisabledAndPageTests`, `::SSRFTests`, `::AdminTests`.

### CS-ID-03 — Web "sign out everywhere" (independent)

**Status: implemented v3.17.689** — `accounts/session_epoch.py`:
`UserProfile.sessions_valid_after` (`accounts/models.py` :540) is the user's
epoch; every session is stamped at login (`on_user_logged_in`, key
`_auth_issued_at`) and `SessionEpochMiddleware` (`accounts/middleware.py`
:61) ends sessions issued before the epoch on their next request, with no
extra query. `sign_out()` scopes *others* (current session re-stamped) and
*all*; mobile tokens are revoked only when chosen. UI: Profile → sign out of
other sessions / everywhere (`accounts/views.py` `sessions_sign_out` :267,
URL `profile/sessions/sign-out/`); admin user page → sign out everywhere,
behind fresh authentication (`user_sessions_sign_out` :292, URL
`users/<id>/sessions/sign-out/`); portal equivalent. Password change/reset,
deactivation, customer membership/org deactivation and 2FA device removal
by someone else also move the epoch. Audited as `AuditLog` action `logout`,
`extra_data.op = sign_out_sessions`. Tests:
`accounts/tests_session_epoch.py::SelfServiceTests`, `::AdminSignOutTests`,
`::PortalTests`, `::EpochMechanicsTests`, `::With2FAMiddlewareTests`.

**As built (deviation):** no general `UserSession` table. "Sign out
everywhere" uses the epoch (no scan of `django_session`, which is costly on
SQLite); the OP-session index for back-channel logout is the separate
`oidc_sso.OIDCSession` (`sid`, `sub`, `session_key`), written only at SSO
login and removed at logout (`oidc_sso/signals.py`). There is no list of
active web sessions in the UI.

### CS-ID-04 — Back-channel logout endpoint

**Status: implemented v3.17.690** — `oidc_sso/views.py` `backchannel_logout`
(POST only, CSRF-exempt, URL `<slug>/backchannel-logout/`).
`tokens.validate_logout_token` checks signature, `iss`, `aud`, `iat`,
`events` (back-channel logout event), no `nonce`, `sid` or `sub`, usable `jti`.
Replay: `ReplayRecord` unique `(issuer, jti)`, expired rows deleted inline on
each call (not a scheduler job). Sessions: by `(iss, sid)` via `OIDCSession`
(`oidc_sso/sessions.py` `logout_sid`), or for a `sub`-only token all SSO
sessions of that `sub` plus `sessions_valid_after` = now, which ends every
session of the linked user (`logout_sub`). Responds 200 / 400 JSON with
`Cache-Control: no-store`, never redirects; audited `sso_backchannel_logout`.
Tests: `oidc_sso/tests.py::BackChannelLogoutTests`.

**As built (deviation):** back-channel logout does not reconcile mapped
memberships (reconciliation happens at every sign-in).

### CS-ID-05 — RP-initiated logout

**Status: implemented v3.17.690** — `oidc_sso/views.py` `SSOLogoutView`
replaces the site's `logout/` route (`config/urls.py`). For a session the
OIDC callback signed in, after the local logout the browser goes to the
provider's `end_session_endpoint` with `client_id`, `id_token_hint` and
`post_logout_redirect_uri` (the staff login page). The ID token is kept only
in the server-side session for this purpose (`oidc_sso_id_token`) when the
provider's `rp_logout` is on. Non-SSO logout unchanged. No `state` parameter
is sent. Tests: `oidc_sso/tests.py::LoginFlowTests` (`test_rp_initiated_logout`,
`test_local_logout_unchanged`).

### CS-ID-06 — Claim → membership mapping

**Status: implemented v3.17.690** — `oidc_sso/mapping.py`
(`resolve`, `sync_memberships`, `sync_staff_profile`, `apply`) with
`OIDCRoleMapping(provider, role_key, target staff|customer, role_template,
client_scope all|assigned, priority, is_active)` and
`OIDCCustomerMapping(provider, customer_key, organization)`. Roles
`<alias>:<role>` map to an MSP staff global role; `<alias>:customer:<key>:<role>`
to a `Membership` in the customer mapped to `<key>`. Memberships created by
SSO are tagged with `OIDCManagedMembership`; only those are re-roled,
reactivated or deactivated, including when the sign-in is then refused.
Staff role, user type and client scope change only for identities with
`manages_staff_role` (JIT accounts, or switched by a superuser); customer
roles in the token are a ceiling on their client scope (`OIDCManagedScope`).
Privileged role mappings need a superuser; SSO never sets `is_superuser` or
Django `is_staff`. Audited through `accounts/role_audit.py`; invalidates
`accounts/authz_cache.py`. Tests: `oidc_sso/tests.py::MappingTests`.

**As built (deviations):** `OIDCCustomerMapping` instead of a new
`core.Organization.identity_customer_key` column; `OIDCManagedMembership`
instead of a `Membership.oidc_mapping` FK; no `idp_org_id` on the mapping
(the provider pins one MSP org); reconcile on sign-in only.

### CS-ID-07 — JIT provisioning

**Status: implemented v3.17.690** — `oidc_sso/views.py` `_jit_create` /
`_finish_login`: only with the provider's `jit_provisioning` on (default
off), `email_verified=true` (unless `require_email_verified` is switched
off), an e-mail present, the MSP pin passed and a mapped **staff** role. An
existing account with the same e-mail blocks JIT and shows the linking
message. Username from the e-mail local part with a numeric suffix; no
usable password; `user_type = staff`, `manages_staff_role = True`. Tests:
`oidc_sso/tests.py::LoginFlowTests` (`test_jit_requires_verified_email`,
`test_jit_requires_role`, `test_jit_creates_managed_staff`,
`test_email_match_never_links`, `test_unknown_identity_jit_disabled`).

### CS-ID-08 — Linking flows

**Status: partial (v3.17.690)** — implemented: user-initiated link at
Profile → Single sign-on (`oidc_sso/views.py` `link_start`, requires
`has_fresh_auth()`, OIDC round trip with `prompt=login`, `_finish_link`
binds only to the signed-in user and refuses an `(iss, sub)` linked
elsewhere); self-service unlink behind fresh authentication (`unlink_self`);
admin pre-link / unlink by `sub` on the provider page
(`oidc_sso/admin_views.py` `_prelink`, `_unlink`; pre-linking a superuser
needs a superuser); identities shown on the user page
(`{% oidc_user_identities %}` in `templates/accounts/user_detail.html`).
All audited (`sso_link`, `sso_unlink`). Tests:
`oidc_sso/tests.py::StepUpAndLinkTests`, `::AdminTests` (`test_prelink_and_unlink`).

**Not built:** second-administrator approval for pre-linking elevated
(non-superuser) staff; the "unlink refused when it leaves an enforced-mode
user without a login method" rule waits for CS-ID-14. Pre-link lives on the
provider page, not on the user edit form.

### CS-ID-09 — 2FA acceptance via `acr`/`amr`

**Status: implemented v3.17.690** — `accounts/sso_mfa.py`
`sso_counts_as_2fa()` combines the Azure rule and the OIDC rule and is used
by `Enforce2FAMiddleware` (`accounts/middleware.py` :122). At sign-in the
callback sets the session flag `oidc_sso_mfa` only when the provider has
`accept_idp_mfa` on **and** `claims.mfa_satisfied()` holds: `acr` in the
configured list, or `amr` containing a configured second factor, and never
when `amr` is password-only. No OTP device is faked; an SSO session without
accepted MFA is sent to `oidc_sso:verify` for the local code instead of
being ended. `core.security_policy.require_2fa()` is still honoured. Audited
`oidc_sso_2fa_accepted`. Tests: `oidc_sso/tests.py::MFATests`.

**As built (deviation):** an explicit opt-in switch with `acr`/`amr` lists
instead of a `min_acr_for_2fa` ordering; default is local 2FA as before.

### CS-ID-10 — Step-up via OIDC

**Status: implemented v3.17.690** — "Confirm with <provider>"
(`templates/oidc_sso/_stepup_buttons.html`, shown on Technician Access,
Superuser Approval and the SSO account page) posts to
`oidc_sso/views.py` `stepup_start`: authorize with `prompt=login`,
`max_age=FRESH_AUTH_SECONDS` (300, `tech_access/protected.py` :44) and the
provider's optional `stepup_acr_values`. `_finish_stepup` requires the same
linked `(iss, sub)`, `auth_time` within 300 s, and IdP MFA when the user has
a local TOTP device, then writes `tech_access.protected.SESSION_KEY`, so every
`has_fresh_auth()` caller (:85) is satisfied. Local password + code
(`reauthenticate()` :78) unchanged. Audited `sso_step_up`. Tests:
`oidc_sso/tests.py::StepUpAndLinkTests`, `::TokenValidationTests` (`test_max_age`).

**As built (deviation):** one provider-level `acr_values` for step-up, not
per action; the required strength is "IdP MFA if the user has local 2FA".

### CS-ID-11 — App-assignment and tenant checks

**Status: implemented v3.17.690 (adapted to Keycloak's native claims)** —
`oidc_sso/claims.py` `check_msp_pin` refuses a token whose organization
claim lacks the pinned MSP alias (and id, when `msp_org_id` is set);
`extract_roles` discards roles without the `<alias>:` prefix; a token with no
mapped role cannot sign in (`_finish_login`), and a customer portal account
is refused. Per-request authorisation stays local. Tests:
`oidc_sso/tests.py::LoginFlowTests` (`test_msp_pin_alias_mismatch`,
`test_msp_pin_id_mismatch`, `test_other_orgs_roles_discarded`,
`test_no_role_denied`, `test_inactive_user_denied`).

**As built (deviation):** no `agit8or.app` / `status` / `v` checks because
the `agit8or` object is not consumed; app separation relies on `aud`/`azp`
and per-client roles (`Full scope allowed` off at the OP), and the OP does
not issue tokens to disabled users. An OP / realm dedicated to the MSP may
leave the org claim empty, then the issuer pin alone separates MSPs.

### CS-ID-12 — Tests, fixtures, docs

**Status: implemented v3.17.690** — `oidc_sso/tests.py` (fake OP `FakeOP`
with locally generated RSA/EC keys and a token minting helper, no network;
84 tests in `LoginFlowTests`, `MappingTests`, `TokenValidationTests`,
`MFATests`, `StepUpAndLinkTests`, `BackChannelLogoutTests`,
`DisabledAndPageTests`, `SSRFTests`, `AdminTests`). Operator guide with the
Keycloak walkthrough: `docs/OIDC_SSO.md`. Settings page: Administration →
Security → Single sign-on (OIDC) (`/accounts/sso/oidc/settings/`).

**As built (deviation):** tests live in the app (`oidc_sso/tests.py`), not
`accounts/tests_oidc.py`.

### CS-ID-13 — Break-glass account

**Status: not started.** No `UserProfile.break_glass` flag or
`manage.py breakglass` command exists. Until Phase E there is nothing to
break through: local superuser sign-in at `/account/login/` (password +
local TOTP) always remains available, and disabling the provider removes
SSO entirely (`docs/OIDC_SSO.md` "Break-glass").

Design: `UserProfile.break_glass` flag + `manage.py breakglass enable|disable
--user … --ttl 4h` (shell only); scheduler job auto-disables at TTL and
kills sessions; separate login URL usable when SSO is `enforced`;
mandatory local TOTP; high-severity audit + notification to superusers on
enable and each login. Creation goes through Superuser Approval.
Tests: disabled by default; cannot be enabled via web; auto-expiry; login
alerts; refused at the normal login page when enforced.

### CS-ID-14 — Enforcement mode (Phase E)

**Status: not started.** Providers have only `enabled`; no
`off|optional|enforced` mode exists, so local, Azure and LDAP sign-in always
stay available.

Design: provider setting `mode: off|optional|enforced`; enforcement refuses
local password, Azure and LDAP logins for staff (not portal, not
break-glass); preconditions checklist UI (MIGRATION.md Phase E). Depends on
CS-ID-13.

---

## Not in scope for Clientst0r here

Portal users (`portal/auth_views.py`) — Phase F (roadmap 80.6); the staff
SSO refuses customer portal accounts. Mobile tokens — unchanged.
Connect delegation claims — coordinated through the Connect docs.
SSO between Clientst0r and Rem0te — Phase D (roadmap 80.5).
