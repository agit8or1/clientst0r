# Vault access path inventory (spec Phase 1)

Static review of `dev/vault-hardening` (3.17.895, aaea27606) on 2026-12-13. Nothing was executed. Line numbers are
from that commit. **CONFIRMED** = seen in the code; **SUSPECTED** = needs a runtime check (each has a test assigned in
[WORKPACKAGES.md](WORKPACKAGES.md)). Gap ids `G-nn` (confirmed) and `S-nn` (suspected) are referenced by the
architecture and work packages.

Abbreviations in the "checks" columns: **A** authentication, **S** account active, **O** organization membership /
customer reach, **P** customer permission (name given), **Ob** object permission (personal owner, portal sharing),
**R** `VaultAccessRule` (`access_rules.evaluate`, fails closed), **Ap** approval (`requires_reveal_approval`, consumed
or not), **St** step-up (fresh re-authentication), **RL** rate limit, **Au** audit (D = durable `require_audit`/
`disclose`, N = non-durable `AuditLog.log`/`audit_or_report`, – = none), **NS** `Cache-Control: no-store`.
"gate" = `vault/permissions.py` `gate_reveal`; "disclose" = `vault/disclosure.py` `disclose` (durable audit and
approval claim before decrypt).

## Ranked confirmed gaps

| Rank | Id | Severity | Gap | Where | Package |
|---|---|---|---|---|---|
| 1 | G-15 | **High** | Documentation/asset AI refuses prompts containing any stored password or license key of the active customer (`any(s in text for s in org_secrets(org))`, substring ≥ 6 chars) and says so: a free, unthrottled guessing oracle for vault secrets, reachable with `@login_required` + AI switch, no vault permission. Many guesses fit in one prompt; bisection finds the exact one. | `docs/services/ai_guard.py:56-64,99`; `docs/views.py:2066,2101,2151,2191`; `assets/views.py:1000` | WP-16 |
| 2 | G-16 | **High** | Bitwarden import writes secrets to plaintext columns: secure-note items and login notes → `Password.notes`; card number, CVV, identity data (SSN, passport) and hidden custom fields → `custom_fields`. Visible without reveal to every `vault_view` user, searchable, exported in clear, shown in Django admin, partly copied into audit form data. | `vault/bitwarden_import.py:168,185,215,239-265,284-296,341-346,383-403` | WP-15 (+ data fix in WP-18) |
| 3 | G-17 | **High** | Other users' personal (My Vault) entries leak metadata. `visible_passwords` (`vault/permissions.py:5`) filters only on `vault_view` and does not exclude `is_personal` rows of other users (every personal entry has an organization). `password_detail` (`vault/views.py:197-202`) skips the row check for any `is_personal` entry, so `/vault/<pk>/` renders another user's personal entry (title, username, URL, plaintext notes) to members of the selected organization. Consumers listing titles: `accounts/views.py:1445`, `core/kpi_registry.py:290`, `assets/relationship_views.py:195,325,354`, `core/dashboard_panels.py:258`, `netconfig/views.py:301`, `core/management/commands/run_scheduler.py:370`, `core/settings_views.py:2890`. Reveal stays owner-only. | as listed | WP-01 (`decide`), WP-02a |
| 4 | G-04 | **High** | REST `PATCH /api/passwords/<id>/` can move an entry to another customer with only `vault_view` there: `PasswordViewSet` sets no `edit_perm`, so the base `perform_update` target check `require_perm(target_org, None)` is a no-op (`api/views.py:151-163`, `:455`); `organization` is writable (`api/serializers.py:162-168`). The move drops the source customer's access rules, and because the password/secure-note AAD contains the org id and `save()` does not re-encrypt, the moved secret probably becomes undecryptable (S-03). | `api/views.py:151-163,455`; `api/serializers.py:160-168` | WP-02b, WP-05a §2.6 |
| 5 | G-18 | Medium | Ciphertext binding is weak: `decrypt_v2` silently falls back to unauthenticated v1 decryption when v2 fails (`vault/encryption_v2.py:~286-300`), so anyone able to write the database can substitute any v1 ciphertext made under the same master key; the password AAD omits the record id (`vault/models.py:163-191`, `password_id=None`) and secure notes likewise (`:195-214`), so ciphertext can be swapped between a customer's entries; `license_key` uses the `secret_fields` AAD `vault.Password.license_key` with no org or row, so it can be moved between customers. | `vault/encryption_v2.py`, `vault/models.py`, `vault/secret_fields.py:281` | WP-05a |
| 6 | G-01 | Medium | Approvals are not bound to a channel, action or organization: `_usable_approval` / `claim_approval` filter on password, requester, status and expiry only; `VaultRevealRequest` has no channel column. A web approval or break-glass can be spent through mobile, extension, portal or a REST session. | `vault/permissions.py:83-91,153-178`; `vault/models.py:796` | WP-08 |
| 7 | G-02 | Medium | TOTP codes never consume an approval (`consume=False` / `record_disclosure`): while an approval is valid the holder can generate unlimited codes. | `vault/views.py:1174`; `vault/extension_views.py:474`; `api/views.py:575` | WP-08 |
| 8 | G-23 | Medium | Break-glass lets any holder of `vault_view_password` self-approve an approval-gated entry with a 30-character justification; no rate limit, no step-up, no policy control, allowed during any incident. The approval requirement is advisory against an insider. | `vault/views.py:500-553` | WP-08, WP-10 |
| 9 | G-19 | Medium | `PasswordAdmin` (no `fields`/`exclude`) shows every entry including other users' personal ones; plaintext `notes`, `custom_fields`, legacy plaintext `otpauth://` seeds; editable `requires_reveal_approval`, portal exposure, `organization`, `personal_owner`; edits bypass `require_audit`; bulk delete. | `vault/admin.py:8-19` | WP-02c |
| 10 | G-20 | Medium | Attachments on vault entries: download needs only `files_view` + `vault_view` (no reveal permission, approval, access rule, personal ownership, audit); upload needs only `files_upload`; files stored unencrypted in MEDIA. No current template uploads them, so only the endpoint or legacy data reach it. | `core/media_views.py:213`; `files/views.py:67,125` | WP-02c |
| 11 | G-21 | Medium | AI troubleshoot shows "Redacted: vault_secret N", another guessing oracle (put candidates in ticket text, read the count). | `templates/psa_ai/troubleshoot_session.html:46`; `psa_ai/services/troubleshoot.py:236,446` | WP-16 |
| 12 | G-25 | Medium | `secret_scrub.org_secrets` decrypts every shared password and license key of a customer to scrub AI text (spec Phase 11 forbids decrypting to scrub) and still misses secure notes, TOTP seeds, plaintext notes, `custom_fields`, personal entries and other customers' secrets. | `psa_ai/services/secret_scrub.py:38-58` | WP-16 |
| 13 | G-07 | Medium | Extension permission check passes every superuser and every `is_staff_user` unconditionally (`vault_extension_use`, `vault_extension_offline_cache`); staff may pin a token to any organization without `navigable_org_ids`. `vault_view` filtering still bounds the data. | `vault/extension_views.py:168-173,177-190` | WP-02b |
| 14 | G-03 | Medium | No reveal-specific throttle on REST (`?reveal=true`, `/reveal/`, `/otp/` only hit the 1000/h user throttle); extension TOTP has no rate limit; break-glass and request-reveal have none. Web, extension and portal share 30/h; mobile 30/h. | `api/views.py:343`; `vault/extension_views.py:445`; `vault/views.py:451,500` | WP-02b, WP-08 |
| 15 | G-22 | Medium | netconfig credential link is gated (`gate_reveal`) but not disclosed: no durable audit, no approval spent, access rules not re-checked at collection time; the collector decrypts on schedule with a non-durable audit row. | `netconfig/views.py:257-280`; `netconfig/collector.py:41,115` | WP-02c |
| 16 | G-24 | Medium | `password_test_breach` decrypts with only `can_access_password`: no approval, access rule or step-up check, no rate limit, audit written after decryption; gives a breached/count oracle on approval-gated entries. | `vault/views.py:733-760` | WP-02a |
| 17 | G-26 | Medium | Plaintext sensitive metadata: `Password.notes` and `custom_fields` are plaintext everywhere (REST detail, mobile list/detail and search, exports, admin); legacy plaintext `otpauth://` TOTP seeds remain at rest until first use (`vault/models.py:237`, `fix_corrupted_totp.py`). | `vault/models.py:90,146,237` | WP-15 |
| 18 | G-27 | Medium | Duplicated authorization logic: `password_reveal` re-implements `gate_reveal` inline (`vault/views.py:310-372`); mobile reveal re-implements approval/rules/step-up (G-11); each web view repeats the Global View lookup. Drift risk; the spec asks to eliminate duplication. | `vault/views.py`, `api_mobile/views_vault.py` | WP-01, WP-02a/b |
| 19 | G-05 | Low | REST `?reveal=true` decrypts in the serializer before `disclose()` (against 117.50); a decrypt error returns 500 with nothing recorded; OTP code and license key are audited as `field='password'`. `/otp/` generates the code before the audit row. | `api/views.py:496-502,542,567-575` | WP-02b |
| 20 | G-06 | Low | An API key scoped to `read` on the vault resource can reveal plaintext via GET `?reveal=true` and GET `/otp/` (GET maps to read); keys with `resource_scopes=None` (pre-51.85) are unrestricted. | `api/resources.py:92-100` | WP-02b |
| 21 | G-08 | Low | Extension token issue needs only a session: no step-up, no `vault_extension_use`, no rate limit, TTL up to 365 days, non-durable audit; reveal does not require the master-password verification. | `vault/extension_views.py:37-100,582-680`; `vault/models.py:981` | WP-02b |
| 22 | G-09 | Low | `bulk_sync` exports up to 500 server-key ciphertexts per page under one non-durable audit row, no `no_store`, no throttle; the client cannot decrypt them, so the offline cache appears non-functional. | `vault/extension_views.py:339-414` | WP-02b |
| 23 | G-10 | Low | Extension autofill reverse-suffix host match: a target host of `com` or `co.uk` returns up to 50 titles and usernames. | `vault/extension_views.py:~300` | WP-02b |
| 24 | G-11 | Low | Mobile reveal copies the gate instead of calling `gate_reveal`/`denial_body`; approval-required answers 202. | `api_mobile/views_vault.py:371-454` | WP-02b |
| 25 | G-12 | Low | Mobile list/detail and REST list/retrieve are not audited and lack `no_store` (mobile docstring claims audit). | `api_mobile/views_vault.py:88,247`; `api/views.py:343,480` | WP-02b |
| 26 | G-13 | Low | Mobile PATCH and REST updates overwrite secrets of approval-gated entries with `vault_edit` alone (integrity). | `api_mobile/views_vault.py:308` | WP-02b |
| 27 | G-14 | Low | Mobile asset-to-credential link needs `assets_edit` + visibility, no `vault_edit`. | `api_mobile/views_assets.py:303` | WP-02b |
| 28 | G-28 | Low | Audit middleware stores the first 100 characters of the plaintext `notes` field and does not redact the step-up `otp` code. | `audit/middleware.py:13-21,143-151`; `vault/views.py:421` | WP-11 |
| 29 | G-29 | Low | Superuser data export (`export_data`, type passwords) includes every user's personal entries and plaintext notes. | `core/settings_views.py:2831,2890,3000-3008` | WP-02c |
| 30 | G-30 | Low | Personal vault CRUD: owner-only and `no_store` on detail/edit, but no audit, no rate limit, no step-up. | `vault/views.py:1280-1376` | WP-02a |
| 31 | G-31 | Low | Metadata to third parties/email: vault titles in mobile push payloads (`api_mobile/signals.py:230`), expiry emails include personal entries (`run_scheduler.py:350-415`); unscoped tag counts (`core/tag_views.py:27`); scheduled breach scan audit has no organization and prints titles. | as listed | WP-02c |
| 32 | G-32 | Low | `license_key` (`EncryptedTextField`) decrypts transparently on every `Password` load, so any full-row load holds the plaintext (e.g. `secret_scrub.py:50`, serializers, admin). | `vault/models.py:117` | WP-05a (explicit read) |
| 33 | G-33 | Low | `core.SecureNote` detail lacks `no_store`. | `core/securenotes_views.py:101` | WP-02a |

Suspected (runtime check needed):

| Id | Severity | Suspicion | Check in |
|---|---|---|---|
| S-01 | Medium | Integration connection forms refill a blank secret from storage keyed on provider only, so a user with integrations "write" could re-point base URL/host to their own server and press "test" to receive the stored secret (`integrations/forms.py:33-47`, `integrations/views.py:3050`). | WP-16 |
| S-02 | Low | Extension tokens are not revoked on password change or 2FA reset (no hook found). | WP-02b |
| S-03 | Medium | An entry moved between customers (G-04) becomes undecryptable (org in AAD, no re-encrypt). | WP-02b |
| S-04 | Low | Portal users cannot satisfy step-up or create approval requests, so such entries are unrevealable in the portal (fails closed; usability). Also check whether `AuditLog.log` swallows failures in `portal/views.py:1110-1125`. | WP-02a |
| S-05 | Medium | AI evidence redaction counts (`psa_ai/services/evidence.py:137`) may be shown to the user (oracle like G-21). | WP-16 |
| S-06 | Low | `api_mobile/scoping.py:14` includes inactive organizations and ignores staff reach that is not membership-based. | WP-02b |
| S-07 | Low | Approve/deny is check-then-write (`req.status != 'pending'` then `approve()`); two concurrent approvers both succeed (harmless today, matters for two-person approval). | WP-08 |
| S-08 | Info | Which API key levels grant `vault_view_password` depends on `Membership(role=…).get_permissions()` (`api/permissions.py:93`). | WP-02b |

Healthy as built (keep): no serializer, GraphQL type or list returns the TOTP seed or secure notes; PersonalVault has
no API exposure; every plaintext path in the primary channels uses `disclose` or `record_disclosure`; client-supplied
organization ids are always validated (REST `api/scoping.py:147,197`, mobile `:113`, extension pin precedence
`vault/extension_auth.py:74`); edit forms never render stored secrets (`SecretInput`/`SecretTextarea`).

---

## Web interface (`vault/views.py`, `vault/urls.py`)

Global View: when no organization is selected and the user is superuser or MSP staff, views resolve the entry through
`visible_passwords(user)` (any customer with `vault_view`); otherwise through `get_org_object_or_404(Password, org)`
(selected customer and descendants). Either way the reveal checks use the entry's own organization
(`can_access_password` → `user_has_org_perm(user, password.organization_id, …)`), so Global View does not bypass
customer permissions for reveals; it does widen metadata through G-17.

| file:line | URL name | Returns / changes | A S O P Ob R Ap St RL Au NS | gate / disclose | Gaps |
|---|---|---|---|---|---|
| views.py:44 `password_list` | `vault:password_list` | metadata | A S O P(vault_view) – – – – RL(100/h, non-blocking) – – | – | G-17 (personal of others via `visible_passwords` in Global View; check list filter) |
| views.py:64 `password_list_datatables` | `vault:password_list_datatables` | metadata JSON | as list, RL 500/h non-blocking | – | G-17 |
| views.py:184 `password_detail` | `vault:password_detail` | metadata incl. username, URL, plaintext notes | A S O P(vault_view, **skipped for any personal entry**) R Au(N) RL(200/h non-blocking) | – | **G-17**, G-26 |
| views.py:273 `password_reveal` | `vault:password_reveal` | password / license key / secure notes plaintext | A S O P(vault_view_password) Ob Ap(consumed) R St RL(30/h `vault.reveal`, blocking) Au(D) NS | inline copy of gate + disclose | G-27; approval not channel-bound (G-01) |
| views.py:423 `confirm_identity` | `vault:confirm_identity` | step-up | A RL(20/h non-blocking) | – | `otp` not redacted in audit middleware (G-28) |
| views.py:452 `password_request_reveal` | `vault:password_request_reveal` | creates approval request | A S O P(vault_view_password) Au(D) | – | no RL (G-03) |
| views.py:501 `password_break_glass` | `vault:password_break_glass` | self-approved approval | A S O P(vault_view_password) Au(D), admin email | – | **G-23**, no RL |
| views.py:600 `vault_reveal_request_decide` | `vault:reveal_request_decide` | approve/deny | A; superuser (not self) / staff with `vault_view_password`+`vault_approve_reveal` / client org admin; Au(D) | – | S-07 |
| views.py:658 `vault_reveal_request_list` | `vault:reveal_request_list` | approval metadata | A, staff | – | – |
| views.py:733 `password_test_breach` | `vault:password_test_breach` | server-side decrypt, HIBP k-anonymity prefix | A S O P(vault_view_password) Ob Au(D, after decrypt) | **no gate**, no disclose | **G-24** |
| views.py:828 `password_create` | `vault:password_create` | write incl. secrets | A `require_write` `require_organization_context` Au(D) | – | goes through policy `create` (WP-02a) |
| views.py:942 `password_edit` | `vault:password_edit` | write; form never renders secrets | A S O P(vault_edit) Au(D) | – | approval-gated entries editable without approval (G-13 class) |
| views.py:1028 `password_delete` | `vault:password_delete` | hard delete | A S O P(vault_delete) Au(D) | – | no soft delete / recovery of deleted credentials |
| views.py:1057 `generate_password_api`, :1100 `check_password_strength_api` | utilities | no stored data | A | – | – |
| views.py:1142 `generate_otp_api` | `vault:generate_otp` | TOTP code | A S O P Ob Ap(not consumed) R St RL(100/h) Au(D) NS | gate + disclose(consume=False) | G-02; lockdown answered 503 |
| views.py:1202 `password_qrcode` | `vault:password_qrcode` | TOTP seed as QR | A S O P Ob Ap(consumed) R St RL(30/h) Au(D) NS | gate + disclose | – |
| views.py:1281–1376 personal vault list/detail/create/edit/delete | `vault:personal_vault_*` | owner's personal notes (decrypted in detail and edit form) | A Ob(owner) NS(detail, edit) | – | G-30 |
| views.py:1380 `bitwarden_import` | `vault:bitwarden_import` (check urls) | bulk write | A superuser Au(D) | – | **G-16** |
| views.py:1539–1794 access rules | `vault:access_rule_*` | policy rows | A `_require_access_rules_perm` Au(D) | – | policy changes not notified (WP-11) |

## REST API (`api/`)

Shared: API key (`api/authentication.py` `validate_key`: active, unexpired, owner active, owner holds `api_access`,
customer active) or session with CSRF; resource scope `vault` (`api/resources.py:92`); organization set = key scope ∩
owner's reach ∩ `api_access` (`api/scoping.py:90`, client `?organization=` validated `:147`); DRF throttles user
1000/h, anon 50/h, per-key limit if set.

| file:line | Endpoint | Returns / changes | Checks | gate / disclose | Gaps |
|---|---|---|---|---|---|
| api/views.py:343 list (`PasswordListSerializer` serializers.py:129) | GET `password-list` | metadata | P(vault_view) per customer, key level, key record scope, own personal only | – | G-12 |
| api/views.py:480 retrieve | GET `password-detail` | metadata + plaintext `notes` | as list; Au(N) | – | G-12, G-26 |
| api/views.py:480 retrieve `?reveal=true` | GET `password-detail` | **password, license key, live OTP** | key level `vault_view_password`; machine identity refused when approval needed (`:410`); gate; disclose(field=password); NS | gate + disclose (decrypt before audit) | G-05, G-06, G-03 |
| api/views.py:516 reveal | POST `password-reveal` | password, license key | gate; disclose(reveal=…); NS | gate + disclose | G-03, license key audited as password (G-05) |
| api/views.py:547 otp | GET `password-otp` | TOTP code | gate; `record_disclosure` (no consume) after generation; NS | gate + record_disclosure | G-02, G-05, G-06 |
| api/views.py:443 create | POST `password-list` | metadata row (secret fields read-only) | key level + `vault_create` + `vault_view` in target; Au(D) | – | – |
| api/views.py:455 update | PUT/PATCH `password-detail` | metadata incl. **organization move** | `vault_edit` on source only; Au(D) | – | **G-04**, S-03 |
| api/views.py:469 destroy | DELETE `password-detail` | delete | `vault_delete` or owner; Au(D) | – | – |
| api/graphql/schema.py:79,410,414 | POST `graphql` | metadata allowlist (id, title, username, url, type, org, timestamps) | session only, CSRF; P(vault_view) + own personal; no mutations | – | not audited |

## Mobile API (`api_mobile/`)

Shared: `MobileTokenAuthentication` (`authentication.py:17`: HMAC lookup, not revoked/expired, user active); token is
user-wide (no organization pin or scope); organizations = active memberships (`scoping.py:14,31`).

| file:line | Endpoint | Returns / changes | Checks | gate / disclose | Gaps |
|---|---|---|---|---|---|
| views_vault.py:88 GET | `vault_list` | metadata + plaintext notes; search matches notes | membership + `vault_view`; own personal | – | G-12, G-26, S-06 |
| views_vault.py:88 POST | `vault_list` | create with secret | `vault_view` + `vault_create`; Au(D) | – | – |
| views_vault.py:247 GET | `vault_detail` | metadata + notes | as list | – | G-12 |
| views_vault.py:247 PATCH | `vault_detail` | edit incl. secret overwrite | `vault_edit`; Au(D) | – | G-13 |
| views_vault.py:350 | `vault_reveal` | **password** | inline approval (202), `evaluate`, `check_step_up`, disclose, throttle 30/h, NS | inline copy + disclose | G-11 |
| views_assets.py:303 | `asset_vault_link` | link/unlink | `assets_edit` + visibility | – | G-14 |

## Browser extension (`vault/extension_views.py`, bearer `WebExtensionAuthToken`)

Shared: `extension_auth.py:36` HMAC lookup, not revoked or expired, user active; organization = token pin, else
`X-Organization-Id` header, else global; data bounded by `filter_by_org_perm(…, 'vault_view')` (`:202`); personal
entries never included; `_has_extension_permission` passes superusers and staff unconditionally (G-07).

| file:line | Endpoint | Returns / changes | Checks | gate / disclose | Gaps |
|---|---|---|---|---|---|
| :37 `token_issue` | POST `extension_token_issue` | new token (TTL ≤ 365 d) | session + CSRF; pin needs membership (staff any org); Au(N) | – | G-08, G-07, S-02 |
| :102 `token_list`, :127 `token_revoke` | GET / POST | metadata / revoke | owner (superuser may revoke); Au(N) | – | – |
| :272 `autofill` | GET `extension_autofill` | metadata ≤ 50 | `vault_extension_use`, `vault_view`; Au(N aggregate) | – | G-10 |
| :339 `bulk_sync` | GET `extension_sync` | server ciphertext ≤ 500/page | `vault_extension_offline_cache`, `vault_view`; restricted rows stripped; Au(N aggregate) | – | G-09 |
| :445 `totp_code` | GET `extension_totp` | TOTP code | `vault_extension_use`, gate, disclose(consume=False), NS | gate + disclose | G-02, G-03 (no RL) |
| :502 `reveal` | POST `extension_reveal` | **password** | `vault_extension_use`, gate, disclose, RL 30/h shared, NS | gate + disclose | G-01 |
| :582/:633/:657 `verify_master_*` | pair / nonce / verify | verification key, nonce, HMAC check | token; `vault_extension_use` on pair | – | reveal does not require it (G-08) |
| :735 `generate` | GET `extension_generate` | random password | `vault_extension_use` | – | – |

## Customer portal (`portal/views.py`)

Shared: `portal_required` (`:112`): session, PSA enabled, active membership in a portal-enabled organization; the
selected organization is re-checked (`:87`).

| file:line | Endpoint | Returns / changes | Checks | gate / disclose | Gaps |
|---|---|---|---|---|---|
| :978 `vault_list` | `portal:vault_list` | metadata | `visible_to_portal_user` filter | – | not audited |
| :1000 `vault_reveal` | `portal:vault_reveal` | **password**, title, username | `gate_portal_reveal` (sharing, approval, rules, step-up), disclose, RL 30/h (non-blocking, checked), NS | gate_portal_reveal + disclose | S-04 |
| :1070, :1091 `org_admin_vault(_item)` | org admin | changes `client_allowed_users` | `is_org_admin`, entry in org and mode `org_admin_managed`; Au(N) in atomic | – | S-04 (audit swallow) |

No TOTP, license key or notes in the portal.

## Search, reports, exports, bulk actions, imports

| Path | Data | Checks | Gaps |
|---|---|---|---|
| `core/search_views.py:294` | metadata; matches title, username, URL, plaintext notes | A, `vault_view` per org, personal excluded, rate limited, no snippet | notes yes/no oracle (low; covered by G-26) |
| `core/palette.py:826` favourites | title | `favorites_views._may_see` | – |
| `reports/generators.py:110` `PasswordAuditReport` | counts | `vault_view`; scheduled runs refuse ownerless | – |
| `reports/saved_query.py:63,214` | title, username, type, org | `vault_view`; personal owner-only | – |
| `core/settings_views.py:2831` `export_data` + `_serialize_password:3000` | title, username, URL, plaintext notes, ciphertexts | superuser, `@audited_export` | G-29 |
| `customer360/*` (api, vendor_accounts, phone, sites, forms, export, site sheet, search, portal exposure) | titles via `visible_passwords` and `.only()` non-secret columns; API writes to vault refs refused (`customer360/api_write.py:112-120`) | `vault_view` | G-17 (via `visible_passwords`) |
| `accounts/views.py:1445` `organization_service_info` | title, username, URL; filters on notes | membership + `vault_view` | G-17 |
| `core/kpi_registry.py:290`, `assets/relationship_views.py:195,325,354`, `core/dashboard_panels.py:258`, `core/tag_views.py:27` | titles / counts | `visible_passwords` / `vault_view` / none | G-17, G-31 |
| `psa/views.py:561,1643`, `assets/device_workspace.py:479`, `service_intelligence/field.py:131`, `processes/forms.py:76`, `imports/migration/inventory.py:75`, `accounts/client_workspace.py:359` | title (+ username, `has_otp`) | `vault_view`, personal excluded | – |
| `netconfig/views.py:257-280` link credential | plaintext later sent to devices | `assets_edit`, `vault_view`, gate on change, approved host key | G-22, G-17 (picker `:301`) |
| Bulk actions | none exist for vault entries except extension `bulk_sync` | – | – |
| `vault/bitwarden_import.py` | write | superuser, durable audit | G-16 |
| `imports/services/hudu.py:187`, `itglue.py:187`, `csv_importer.py:423` | write via `set_password` | import permissions | source notes → plaintext notes (G-26); TOTP seeds dropped |
| `imports/migration/applier.py:160-262` | write via `SECRET_COLUMNS` setters | fingerprints only, errors redacted; staged plaintext in `StagedRecord.secret_data` (`EncryptedJSONField`) until purge | – |

## Background workers, scheduled tasks, management commands, backup

| Path | Data | Notes / gaps |
|---|---|---|
| `vault/management/commands/check_password_breaches.py:57` (scheduler `run_scheduler.py:294`) | decrypts every entry incl. personal; only SHA-1 prefix leaves | no policy check (lockdown, classification); audit without org; titles on stdout (G-31). WP-02c `server_disclose` |
| `run_scheduler.py:350` vault password expiry | titles emailed | personal entries included (G-31) |
| `netconfig/collector.py:41` | plaintext to devices | G-22 |
| `vault/management/commands/fix_corrupted_totp.py` | lists legacy plaintext seeds | G-26 |
| `core/management/commands/rotate_encryption_key.py` | decrypt/re-encrypt in memory, CLI | legacy master key rotation; keep |
| `core/secrets_management.py:35` `SecretsManager` | Fernet with PBKDF2(APP_MASTER_KEY, static salt) | legacy, rotation raises `NotImplementedError`; only a self-check uses it; retire in WP-05c |
| `core/upgrade/snapshot.py:250-300,1041-1070` | decrypts samples; snapshot stores `keys.env` (APP_MASTER_KEY) beside the DB (0700/0600); export passphrase-wrapped (Scrypt + AES-GCM) | design choice; with the root key file the snapshot must not include it (WP-04) |
| `core/management/commands/backup.py:223` | DB + media, Fernet under APP_MASTER_KEY; `--no-encrypt` allowed | plaintext notes/custom fields/attachments in clear with `--no-encrypt`; root key file exclusion (WP-04) |
| `core/offhost_backup/*` | DB + media, AES-256-GCM STREAM under a separate random backup key | – |
| Diagnostics (`core/views.py:1237`, `office/diagnostics.py`) | no vault data seen | add a bundle test (WP-16) |

## Django admin

| Registration | Exposure |
|---|---|
| `vault/admin.py` `PasswordAdmin` | G-19 |
| `PasswordRelationAdmin` | metadata |
| not registered: `PersonalVault`, `VaultRevealRequest`, `VaultAccessRule`, `WebExtensionAuthToken`, `PasswordBreachCheck` | – |
| `integrations/admin.py` `PSAConnectionAdmin` (no fieldsets) | editable ciphertext envelope (low) |
| imports, security_alerts, statuspage, api_mobile, network_discovery admins | secrets excluded or read-only |

## AI and automated processing

Every AI call goes through `psa_ai/services/policy_call.py:83` `complete_for_org` or `docs/services/ai_guard.py`
`GuardedProvider`, gated by the AI switches (`psa_ai_enabled` / docs AI).

| Entry point | Vault data reaching it | Gap |
|---|---|---|
| `psa_ai/services/policy_call.py:83` → reply drafts, triage, handoff, `customer360/intelligence.py:288`, `advisor/ai.py:165`, `service_intelligence/resolution.py:416`, `ai_path.py:142`, `threat_exposure/ai/core.py:196` | none by design; ticket/free text scrubbed by `secret_scrub` | G-25 |
| `psa_ai/services/context_builder.py` | none | – |
| `psa_ai/services/evidence.py:137` (`assist_views.py:74,117`, `rmm_actions.py:341`) | scrubbed evidence | S-05 |
| `psa_ai/services/troubleshoot.py:236,446` | scrubbed; redaction count shown | G-21 |
| `docs/services/ai_guard.py:99` → `docs/views.py:2066,2101,2151,2191`, `assets/views.py:1000` | refusal reveals secret presence | **G-15** |
| `locations/services/ai_floor_plan_generator.py:194` | none | – |
| `psa_ai` gateway worker (`ai_gateway_worker.py:7`) | refuses to start if it can see the master key | – |

## Integration credentials (separate class)

Not vault entries; all use `vault/secret_fields.py` envelopes (`enc2$`, HKDF(APP_MASTER_KEY, `field_secrets_v1`),
AAD `app.Model.field`, optional `#pk`). Forms never render stored values (`KeepStoredSecretsMixin`, `SecretInput`).
Access: integrations through `integration_access('read'|'write'|'admin')` (`integrations/ownership.py:182`),
SystemSetting through superuser settings screens. Open question S-01.

| App | Model.field |
|---|---|
| audit | `AuditShipTarget.token` |
| core | `Organization.partner_secret`; `SecureNote.encrypted_content` (Sealed, legacy v1); `SystemSetting.smtp_password`, `ldap_bind_password`, `azure_ad_client_secret`, `snyk_api_token`, `github_pat`, `sms_auth_token`, `dell_api_key`, `hp_client_secret`, `lenovo_client_secret`; `Webhook.secret`, `custom_headers`; `OffhostBackupConfig.sftp_password`, `sftp_private_key`, `backup_key` |
| integrations | `PSA/RMM/Unifi/Omada/Grandstream/M365/Distributor/Accounting/Payment/Warranty/TaxConnection.encrypted_credentials` (Sealed, v1_json); `DistributorConnection.encrypted_webhook_secret`; `M365DocsGrant.refresh_token`, `access_token`; `Rem0teIdentity.*_private_key` |
| security_alerts | `SecurityVendorConnection.credentials_encrypted`, `webhook_secret`; `SIEMWebhookEndpoint.hmac_secret` |
| connect | `Connection.tls_client_key`; `ConnectionKey.private_key`; `QuickConnectInvitation.code_verifier`, `pending_code` (bind_row) |
| oidc_sso | `OIDCProvider.client_secret`, `private_key_pem` |
| psa | `TicketSecureReply.body`; `EmailIngestionConfig.encrypted_password`; `Quote.customer_token`; `WebPushSubscription.auth_secret`; `WebPushVapidKey.private_key` |
| others | `office.EditorInstance.shared_secret`; `statuspage.StatusPage.token`; `licensing.GoogleWorkspaceConnection.service_account`; `imports.ImportJob.source_api_key`, `StagedRecord.secret_data`; `scheduling.SchedulerWallboard.token`; `mdm.MdmConnection.credentials`; `backup_monitoring.BackupConnection.credentials`, `ingest_secret` |
| accounts | `TOTPDevice.key` → `EncryptedHexKeyField` (`enc2h$`), `StaticToken.token` → `HashedStaticTokenField` (`h$`, HMAC) — login 2FA seeds and backup codes (`accounts/otp_storage.py:63-65`) |

## TOTP, QR, secure notes, license keys, password history, deleted records

- TOTP code: web `views.py:1142`, extension `:445`, REST `api/views.py:547` (G-02). TOTP seed: only via the web QR
  (`views.py:1202`, approval consumed). No mobile or portal TOTP.
- Secure notes (`Password.encrypted_notes`, v2): only through `password_reveal?field=secure_notes`.
  `core.SecureNote` (secure messages) is a separate feature with its own token/password flow (G-33).
- License keys: only `vault.Password.license_key`; no license keys elsewhere (`customer360` `product_key` is a catalogue
  key, assets `serial_key` a serial number). G-32.
- Password history: **none exists** (the spec's "credential history" is new work, WP-15).
- Deleted/archived records: **no soft delete** on `Password`; delete is permanent (audit row kept, `AuditLog`
  organization kept on customer delete since audit 0005).
- Attachments: G-20.

---

## Encryption at rest

### Vault formats and key sources

| Data | Writer | Format | Key | AAD | Legacy reads |
|---|---|---|---|---|---|
| `Password.encrypted_password` | `set_password` → `encryption_v2.encrypt_password` | base64(0x02 ‖ nonce12 ‖ AES-256-GCM ct+tag) | HKDF-SHA256(APP_MASTER_KEY, info `password_vault_v1`, no salt) | `org:<id>` only (record id deliberately omitted) | v1 (base64 nonce‖ct under raw master key, no AAD), Fernet (`gAAAAA`), and **silent v1 fallback when v2 fails** (G-18) |
| `Password.encrypted_notes` (secure notes) | `set_secure_notes` → `encrypt_v2` | v2 | HKDF(`password_vault_v1`) | `org:<id>‖type:password_notes` | as above |
| `Password.otp_secret` | `set_otp_secret` → `encrypt_totp_secret` | v2 | HKDF(`totp_secrets_v1`) | `org:<id>` + type | v1, Fernet, **plaintext `otpauth://`** (re-encrypted lazily on read, `models.py:237`) |
| `Password.license_key` | `EncryptedTextField` | `enc2$` envelope | HKDF(`field_secrets_v1`) | `vault.Password.license_key` (no org, no row) | plaintext (`legacy='plain'`) |
| `PersonalVault.encrypted_content` | `set_content` → `encrypt_v2` | v2 | HKDF(`generic_data_v1`) | `type:personal_vault‖id:<user_id>` | v1, Fernet |
| `Password.notes`, `username`, `url`, connection fields, `custom_fields` | — | **plaintext** | — | — | — |
| `WebExtensionAuthToken.token_hash`, mobile/API tokens | `hash_token` | HMAC-SHA256(API_KEY_SECRET, purpose‖0‖raw) | API_KEY_SECRET | — | — |

- Nonces: `os.urandom(12)` everywhere (`encryption.py:152`, `encryption_v2.py:184`, `secret_fields.py:93`).
- Master key: `APP_MASTER_KEY` from the environment or `APP_MASTER_KEY_FILE` (`config/settings.py:857-872`),
  required in production; `APP_MASTER_KEY_PREVIOUS` (comma list) for decryption during rotation (`:877`);
  `.env` loaded with `override=True`. First-run generation: `vault/master_key_setup.py` `ensure_master_key` (called
  from `core/settings_views.py:3138`) never replaces a configured key, writes `base64(os.urandom(32))` into a new
  `.env` created 0600 with `O_EXCL` (an existing `.env` keeps its mode), logs no key material.
- Rotation: `core/management/commands/rotate_encryption_key.py` (zero-downtime with `_PREVIOUS`, or offline with
  `--new-key-file`, one transaction with verified round trips, `--dry-run`; hashed tokens and on-disk backups not
  covered); `connect/management/commands/connect_rotate_keys.py` for Connect keys.
- Key derivation helpers clear local variables "best effort" (Python cannot guarantee it).
- `vault/secret_fields.py`: `enc2$` (base64 of 0x02 ‖ nonce ‖ ct) and `enc2h$` (hex keys, TOTP device keys);
  AAD `app_label.Model.field` (+ `#pk` with `bind_row=True`); decrypt tries current then previous master keys;
  `legacy=` modes `plain`, `auto`, `v1`, `v1_json`, `v1_json_key:X`; `seal_existing_rows` / `seal_column_operation`
  migration helpers; discovery lists `HASHED_SECRET_FIELDS`, `GATEWAY_SEALED_FIELDS`, `RETIRED_SECRET_TABLES`;
  `check_secrets_storage` audits columns.

### Other encryption in the code base

| Location | Scheme | Key |
|---|---|---|
| `core/secrets_management.py:35-61` | Fernet with PBKDF2(APP_MASTER_KEY, static salt `clientst0r-salt-v1`) | legacy, effectively unused |
| `core/management/commands/backup.py:223` | Fernet via `vault.encryption.get_fernet()` | APP_MASTER_KEY |
| `core/offhost_backup/crypto.py:40-205` | AES-256-GCM STREAM, HKDF(backup key, 32-byte salt) | random backup key in `OffhostBackupConfig.backup_key` |
| `core/upgrade/snapshot.py:1041-1070` | AES-GCM, Scrypt(passphrase, n=2^15), AAD `CS0RSNAP1` | operator passphrase |
| `imports/staging_storage.py:42-66` | AES-GCM, HKDF(`import_staging_v1`), AAD `imports.staging`, header `CS0RSTG` | APP_MASTER_KEY |
| `psa_ai/services/gateway_keys.py:121-133` | ECIES-style AES-GCM, ephemeral public key as AAD | AI gateway key |
| `audit/chain.py` | HMAC hash chain (`chain_seq`, `chain_mac`, `chain_kid`) | derived from APP_MASTER_KEY (falls back to SECRET_KEY), previous keys verifiable |
| `core/management/commands/seed_demo_data.py:592` | raw `Fernet(APP_MASTER_KEY)` | demo only |

## Notes for the policy service

- Permission checks today: `accounts.permission_utils.user_has_org_perm` / `filter_by_org_perm` /
  `can_view_row`; nav decisions are cached against `accounts.AuthzGeneration`, which is bumped on permission changes,
  so revoked permissions apply on the next request where the generation is consulted; `decide()` must call the
  uncached permission functions or the generation-checked cache, never a longer-lived cache.
- Fresh authentication: `tech_access/protected.py` `FRESH_AUTH_SECONDS = 300`, session keys
  `tech_access_reauth_at`/`_via`; `mark_fresh_auth` from password+OTP or password+passkey (UV required).
- Login 2FA: django-two-factor-auth 1.16 / django-otp 1.8.1; passkeys log in as an OTP device.

## 151.9 (WP-02c) coverage of background, server-use and export paths (2026-12-14)

| Path | Status |
|---|---|
| `check_password_breaches` (scheduler `password_breach_scan`) | routed: `vault.server_use.ServerUse` (lockdown, classification `server_use_allowed`, host-proof), one durable `vault_server_use` audit row per run before the first decrypt (failure stops the job, scheduler records it), refusals listed by code and id in the row and the output, ids instead of titles on stdout; the existing results summary row is kept and now carries the organization for a single-customer run (closes the breach-scan part of G-31) |
| `netconfig/collector.py` (scheduled, `collect now`, mobile capture) | routed: `server_disclose()` per collection with the job audit row; refusals (lockdown, server use not allowed, host-proof, lockdown or suspension of the person who pressed "collect now") recorded on the target (`last_error`), in the existing collection audit row and as `vault_access_denied` (G-22). Access rules stay human-request only (no request on a job). |
| `vault/views.py` `password_test_breach` | already routed by 151.4 (`server_use`, `disclose(access=)`); unchanged |
| `core/settings_views.py` `export_data` | routed: `decide(channel='export', action='export')` per entry; refused entries left out and listed (`passwords_refused`), denials audited (G-29; personal entries already excluded since 51.147) |
| Django admin `PasswordAdmin` | hardened (G-19): secrets, ciphertext, license key and `custom_fields` excluded, others' personal entries hidden, customer / classification / approval gate / personal fields read-only, no add or delete |
| Attachments on vault entries (`core/media_views.py`, `files/views.py`) | partial (G-20): download needs reveal reach (`vault_view_password`, personal owner) and no lockdown; upload needs `decide(action='edit')`. **Remaining:** download is not audited per file, approvals and access rules (need a request) are not applied, files are not encrypted at rest |
| Mobile push on approval (`api_mobile/signals.py`) | title removed from the payload (G-31) |
| Vault password expiry emails | already owner-only for personal entries (51.147); no change |
| `core/tag_views.py` tag counts | **remaining** (G-31, superuser-only counts per customer; metadata) |
| `vault/bitwarden_import.py`, `imports/*` | write paths only (no decrypt); plaintext notes/custom fields are WP-15 (G-16, G-26) |
| `core/upgrade/snapshot.py`, `scripts/upgrade_rehearsal/*`, `vault_reencrypt_bitwarden_imports`, `fix_corrupted_totp` | operator/maintenance paths on the server; on the guard allowlist with reasons (`vault/tests_no_direct_decrypt.py`) |
| `core/management/commands/backup.py`, `core/offhost_backup/*`, diagnostics | no decryption of vault secrets; backups carry ciphertext (WP-04/WP-18 own key-file exclusion); diagnostics bundle test is WP-16 |
| `psa_ai/services/secret_scrub.py` | `org_secrets` already withdrawn (51.145): no decryption (G-25 remainder is WP-16) |
| `disclose()` | old-signature shim removed: `access=` is required, `None` raises before anything is audited or decrypted |
