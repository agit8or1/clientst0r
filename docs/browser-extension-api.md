# Browser Extension API Contract

This document describes the server-side API under `/vault/api/extension/` that a browser
extension can call. The API shipped server-side in Phase 28 (v3.17.327 through v3.17.331).

## The install page

The extension's download and setup instructions are in the app at `/core/download-browser-extension/`
(account menu → **Apps & Downloads → Browser Extension**). It gives the ZIP, the Chrome / Edge and Firefox install steps and the
setup steps, which use a regular API key from the API Keys page (`/api/keys/`), not the tokens described below.
API keys start with `cst_live_` (keys made before the prefix change start with `itdocs_live_` and keep
working). The extension tokens below have no prefix.

<!-- guide-figure: guide-x3-extension -->
![Browser Extension page with the download button, install steps and setup steps](images/guides/guide-x3-extension.png "Account menu, Apps & Downloads, Browser Extension.")

1. Download Extension ZIP.
2. What the extension does.
3. Install in Chrome or Edge: developer mode, Load unpacked.
4. Setup: server URL and an Editor-level API key from the API Keys page.
5. Security notes.
<!-- /guide-figure -->

## Current status

| Piece | Status |
|---|---|
| Server API on this page | **Available.** Token-authenticated autofill lookup, TOTP, reveal (with approval gate), password generator, audited. |
| Token issuance | **Limited.** The endpoints below exist, but there is no button in the web UI yet; tokens can only be issued by calling `POST /vault/api/extension/tokens/issue/` from a signed-in browser session. |
| Browser extension | **Separate component, development build.** The extension lives in this repository under [`clientst0r-extension/`](../clientst0r-extension/README.md) (Manifest V3, Chrome/Edge 88+, Firefox 109+). It is unsigned and loads only in developer mode ("Load unpacked" / "Load Temporary Add-on"); it is not published to any browser store. A ZIP of it can be downloaded from `/core/download-browser-extension/`. |
| Extension ↔ this API | **Planned.** The shipped extension does not call this API yet. It authenticates with a regular REST API key and uses `/api/passwords/`, `/api/assets/` and `/api/organizations/`. Moving it onto these endpoints is planned. |
| Master-password lock | **Planned.** The server side of `verify-master` (pairing key, nonce, HMAC check) is in place; the extension has no lock or idle timeout yet. |
| Offline vault | **Planned / undecided.** `sync` returns ciphertext encrypted with the server's key, which the extension cannot decrypt; there is no client-side key design yet. |

Role view permissions apply to this API: since v3.17.600 a role without **View passwords**
gets no credentials from these endpoints, and since v3.17.599 tokens stop working when
their user is deactivated.

---

## Authentication

The extension uses **bearer-token authentication**. It does NOT carry the
user's Django session cookie because it lives in a different origin from
the app.

### Token issuance — session-authed

The token is issued from a signed-in browser session (the session cookie and CSRF token
authenticate the call). There is no "Issue extension token" button in the web UI yet, so
for now this endpoint has to be called directly:

```
POST /vault/api/extension/tokens/issue/
```

Body (form-encoded or JSON):

| Field             | Type    | Required | Description                                        |
|-------------------|---------|----------|----------------------------------------------------|
| `label`           | string  | no       | "Chrome on Mac" — UX hint to identify the install. |
| `organization_id` | int     | no       | Pin the token to a single org.                     |
| `ttl_days`        | int     | no       | TTL override; default 30, capped at 90 (365 before 151.5; existing tokens keep their expiry). |

Returns 201:

```json
{
  "id": 42,
  "token": "kS7g…snip…GpA",
  "label": "Chrome on Mac",
  "organization_id": null,
  "expires_at": "2026-06-04T20:59:00+00:00",
  "created_at": "2026-05-05T20:59:00+00:00"
}
```

The `token` field is returned **exactly once**. The user copies it into
the extension's options page; the server never surfaces it again. Since
v3.17.607 the server stores only an HMAC-SHA256 hash of the token (keyed by
`API_KEY_SECRET`) plus a short prefix for identification, so a database read
does not yield a working token. Tokens issued before that release were
converted in place and keep working.

Audit-logs as `create` on `vault.WebExtensionAuthToken`, durably: when the audit row
cannot be written no token is issued (503, `code: audit_unavailable`).

Since 151.5 issuing also needs:

* a fresh identity confirmation in the same session (password and authenticator code, or a
  passkey, at `/vault/confirm-identity/`); otherwise 403 with `code: step_up_required` and
  `web_path`;
* the `vault_extension_use` permission in the pinned customer (unpinned: in at least one
  customer); a pin must be a customer the user may select (MSP staff: their client reach);
* at most 10 tokens per hour per user (403 when exceeded).

The response adds `mfa_verified`: whether the session was verified with a second factor.
Credentials whose security policy requires MFA are refused to tokens without it.

Tokens are revoked automatically when their user's password changes or a second factor is
removed or replaced (`revoked_reason` `password_changed` / `two_factor_reset`).

### Token list

```
GET /vault/api/extension/tokens/
```

Returns the calling user's tokens (no secret material):

```json
{
  "tokens": [
    {
      "id": 42, "label": "Chrome on Mac",
      "organization_id": null,
      "created_at": "...", "last_used_at": "...", "expires_at": "...",
      "revoked_at": null, "is_active": true
    }
  ]
}
```

### Token revocation

```
DELETE /vault/api/extension/tokens/<pk>/revoke/
```

(also accepts POST for form-fallback flows). Marks `revoked_at`. Owner
or superuser only — 403 otherwise. Audit-logs as `delete`.

### Bearer header

Every other endpoint below requires:

```
Authorization: Bearer <token>
```

The `extension_auth_required` decorator:

* validates the token (401 if missing, unknown, revoked or expired, or if the token's
  user has been deactivated)
* attaches `request.user` and `request.extension_token`
* resolves `request.current_organization` from:
  1. the token's pinned `organization` (if set) — the header is ignored
  2. otherwise the `X-Organization-Id` header (must be an active org the user can access)
  3. otherwise None (global view — only MSP staff see anything)
* bumps `last_used_at`

---

## Organization context

Extensions that operate across multiple orgs send a per-call header:

```
X-Organization-Id: 7
```

Tokens pinned to a single org ignore the header — they always resolve to
the pinned org (enforced since v3.17.599; earlier releases let the header
override the pin). Tokens NOT pinned honor the header per call. If neither
the header nor the pin is set, the request is in "global view" and only
returns rows the user can see across all orgs (MSP staff: superusers,
Django staff, or users whose User Type is Staff).

---

## Endpoint catalogue

| Endpoint                                              | Method | Auth   | RoleTemplate perm              | Audit log action            | Shipped     |
|-------------------------------------------------------|--------|--------|--------------------------------|-----------------------------|-------------|
| `/vault/api/extension/tokens/`                        | GET    | session| (any logged-in user)           | —                           | v3.17.327   |
| `/vault/api/extension/tokens/issue/`                  | POST   | session| (any logged-in user)           | `create`                    | v3.17.327   |
| `/vault/api/extension/tokens/<pk>/revoke/`            | DELETE | session| (any logged-in user)           | `delete`                    | v3.17.327   |
| `/vault/api/extension/autofill/?url=…`                | GET    | bearer | `vault_extension_use`          | `vault_autofill`            | v3.17.328   |
| `/vault/api/extension/sync/?cursor=&limit=`           | GET    | bearer | `vault_extension_offline_cache`| `vault_extension_sync`      | v3.17.328   |
| `/vault/api/extension/<pk>/totp/`                     | GET    | bearer | `vault_extension_use`          | `vault_extension_totp`      | v3.17.329   |
| `/vault/api/extension/<pk>/reveal/`                   | POST   | bearer | `vault_extension_use`          | `vault_extension_reveal`    | v3.17.329   |
| `/vault/api/extension/verify-master/pair/`            | POST   | bearer | `vault_extension_use`          | `vault_extension_verify_master_pair` | v3.17.891 |
| `/vault/api/extension/verify-master/nonce/`           | GET    | bearer | `vault_extension_use`          | —                           | v3.17.329   |
| `/vault/api/extension/verify-master/`                 | POST   | bearer | `vault_extension_use`          | `vault_extension_verify_master` | v3.17.329 |
| `/vault/api/extension/generate/?length=&symbols=&…`   | GET    | bearer | `vault_extension_use`          | —                           | v3.17.330   |

Audit log rows are emitted with `extra_data.event = "<action>"` so a
search-friendly key is always present.

---

## Endpoint details

### `GET /vault/api/extension/autofill/`

Match credentials by URL.

Query params:

| Param | Required | Description                                |
|-------|----------|--------------------------------------------|
| `url` | yes      | The page URL the extension wants to autofill on. |

Match logic: parse the host (lowercase, sans port) and match against
`Password.url`'s host. Match passes when (since 151.5):

* hosts are equal, OR
* both hosts have the same registrable domain (`login.example.com` and
  `www.example.com` match a credential stored for `example.com`;
  `shop.example.co.uk` and `example.co.uk` match each other).

A bare public suffix (`com`, `co.uk`) or an IP address matches only itself, so
a page on `https://com/` no longer lists every `.com` credential.

Capped at 50 returned matches / 500 inspected rows. Personal-vault entries
(`is_personal=True`) are excluded.

Response:

```json
{
  "host": "example.com",
  "count": 1,
  "matches": [
    {
      "id": 17,
      "title": "Example admin panel",
      "username": "alice@example.com",
      "totp_available": true,
      "url": "https://example.com/admin"
    }
  ]
}
```

Errors:

* `400` — `url` parameter missing or unparseable.
* `403` — RoleTemplate is missing `vault_extension_use`.

### `GET /vault/api/extension/sync/`

Bulk-sync visible passwords as **encrypted blobs** for the offline cache.

Query params:

| Param    | Default | Description                                        |
|----------|---------|----------------------------------------------------|
| `cursor` | `null`  | Last `id` from the previous page; cursor-paginated.|
| `limit`  | `100`   | Page size (1 ≤ limit ≤ 500).                       |

Response:

```json
{
  "count": 100,
  "next_cursor": 12345,
  "has_more": true,
  "passwords": [
    {
      "id": 17,
      "title": "Example admin panel",
      "username": "alice@example.com",
      "url": "https://example.com/admin",
      "organization_id": 7,
      "encrypted_password": "<base64 blob — decrypt client-side>",
      "password_type": "website",
      "totp_available": true,
      "updated_at": "2026-05-05T20:00:00+00:00"
    }
  ]
}
```

The server **never** decrypts on this endpoint. Note that the blob is the
server-side ciphertext (encrypted with the install's `APP_MASTER_KEY`), so no
client can decrypt it today. A client-side key design for an offline cache is
planned but not built; treat this endpoint as reserved.

Since 151.5 each sync page is audited durably before it is sent (no audit row, no data:
503 `audit_unavailable`), the response is `Cache-Control: no-store`, the endpoint is limited
to 120 calls per hour per user, and entries whose classification policy forbids bulk
export or the offline cache are sent `online_only` without ciphertext.

Errors:

* `400` — invalid `cursor` value.
* `403` — RoleTemplate is missing `vault_extension_offline_cache`, or the hourly limit was reached.
* `503` — the sync could not be audited.

### `GET /vault/api/extension/<pk>/totp/`

Returns the current TOTP code.

Response:

```json
{
  "code": "847291",
  "time_remaining": 17,
  "valid_until_unix": 1717538237,
  "issuer": "Example admin panel"
}
```

Errors:

* `400` — password has no TOTP secret configured (or the stored secret is malformed).
* `403` — missing `vault_extension_use`, a refusal with a `code` (below), or more than 100
  codes in an hour (since 151.5).
* `404` — password not visible to caller in current org.

### `POST /vault/api/extension/<pk>/reveal/`

Returns plaintext for autofill.

Body: empty (the bearer token IS the auth).

Response:

```json
{ "password": "hunter2" }
```

When `Password.requires_reveal_approval=True` and no valid approval exists:

```json
HTTP/1.1 403 Forbidden
{ "error": "Reveal approval required.", "requires_approval": true }
```

A satisfying approval is marked as used (single-use) on a successful
reveal. Audit-logs success and denial separately.

Errors:

* `403` — missing `vault_extension_use` OR `requires_approval=true`.

#### Refusal codes

Every refused reveal or TOTP request — here, on the REST API
(`/api/passwords/<id>/?reveal=true`, `/reveal/`, `/otp/`), in the mobile API
(`/api/mobile/v1/vault/<id>/reveal/`) and in the web app's JSON endpoints —
carries a stable `code`. Clients branch on `code`, never on the message text.

| `code` | Meaning | Extra fields |
|---|---|---|
| `step_up_required` | An access rule requires confirming identity in a browser session. Bearer clients (extension, API key, mobile app) can never satisfy it; tell the user to reveal the entry in the web app. | `step_up_required: true`, `web_path` (the entry's page, relative to the server URL) |
| `approval_required` | The entry needs an approved reveal request first. | `requires_approval: true` (mobile: `request_url`; HTTP 403 since 151.5, 202 before) |
| `policy_unavailable` | The access policy could not be evaluated (fails closed). HTTP 503. | — |
| `reveal_denied` | Any other refusal (permission, access rule). | — |
| `permission_denied` | A non-reveal action (list, edit, move, delete) is not permitted. | — |
| `lockdown_active` | An emergency vault lockdown covers this request (151.2). HTTP 423. | — |
| `vault_suspended` | Vault access of this account is suspended pending review. HTTP 429. | — |
| `mfa_required` | The entry's policy needs a second-factor-verified sign-in (bearer tokens: issued from one). | — |
| `hardware_key_required` | The entry's policy needs a step-up with an approved security key. | — |
| `reason_required` / `ticket_required` | The entry's policy needs a reason or a ticket. | — |
| `channel_not_allowed` | The entry's policy forbids this channel. | — |
| `api_scope_write_required` | REST only (151.5): the API key's Password vault access is read-only; revealing needs `write`. The key keeps working for everything else. | — |
| `client_side_protected` | A high-security entry (151.16): encrypted in the browser, the server cannot read it. It opens only in the web app, unlocked with the user's vault passphrase. No bearer client can ever reveal it. | `refusal.high_security: true`, `refusal.web_path` |
| `checked_out` | Another user has the entry checked out (151.12). HTTP 409. | — |
| `approval_already_used` | The single-use approval was spent by a concurrent request. | — |

Codes are only ever added, never renamed.

The message is in `error` (mobile: `detail`). Since 151.16 every refusal also
carries a `refusal` object (below); the browser extension shows its message
and, where the user acts in the web app, a link; it only opens `web_path` on
the configured server.

#### Refusal guidance (151.16)

What the user can do about a refusal, for clients that cannot satisfy it
themselves (browser extension, mobile app, scripts). Present on every refused
reveal / one-time code of the REST API (`/api/passwords/<id>/?reveal=true`,
`/reveal/`, `/otp/`), the extension token API (`/vault/api/extension/<id>/reveal/`,
`/totp/`) and the mobile API (`/api/mobile/v1/vault/<id>/reveal/`, secret
changes), next to the unchanged `code` and legacy fields. It never changes the
decision: the server refused before the guidance is written, and no retry,
link or approval turns a `client_side_protected` refusal into a reveal on a
bearer channel.

```json
{
  "error": "This entry is client-side protected (high-security mode): ...",
  "code": "client_side_protected",
  "refusal": {
    "version": 1,
    "code": "client_side_protected",
    "user_action": "open_in_web",
    "high_security": true,
    "message": "This is a high-security entry. It can only be opened in the Clientst0r web app, where it is unlocked with your vault passphrase.",
    "web_path": "/vault/hp/entry/42/"
  }
}
```

| Field | Meaning |
|---|---|
| `version` | Contract version (1). Fields are only added; `version` changes only if a field's meaning changes. |
| `code` | The same stable code as the top-level `code`. |
| `user_action` | `open_in_web` (high-security entry, policy forbids this app, reason or ticket needed), `step_up` (confirm identity / security key in the web app), `sign_in_with_mfa` (sign in to the app again with the second factor), `request_approval`, `approval_pending` (the caller's own request is waiting), `wait` (checked out by someone else), `retry_later` (policy or audit unavailable), `contact_administrator` (lockdown, suspension, read-only key, other refusals). Unknown values: treat as `contact_administrator`. |
| `high_security` | `true` for a client-side protected entry: never cache anything of it and never offer a reveal. |
| `message` | Fixed plain text for the user (no entry name, no policy values). |
| `web_path` | Optional. Relative path on the same server: the entry's page (high-security entries: `/vault/hp/entry/<id>/`), the approval request page, or the request list for `approval_pending`. Only for `open_in_web`, `step_up`, `request_approval` and `approval_pending`. Clients must accept only a path that starts with a single `/` and join it to the configured server URL. |
| `approval_request_id` | Optional. With `approval_pending`: the id of the caller's own pending request for this entry; never another user's. |
| `requirements` | Optional. Unmet factors by name only: `fresh_auth`, `mfa`, `hardware_key`, `approval`, `reason`, `ticket`. |

What the guidance never contains: a secret, a username, URL, note or title of
the entry, a classification or policy value, another user's request, or
anything about an entry the caller cannot list (those answer `404` with no
`code` and no `refusal`).

The REST list (`/api/passwords/`) marks high-security entries with
`high_security: true`, and the extension sync (`/vault/api/extension/sync/`)
sends them `online_only: true`, `high_security: true` and without ciphertext,
so a client drops any cached copy. The browser extension shows a "High
security" badge and a "Web app" button for them instead of a reveal.

Manual check of the extension (not automated; Node tests cover
`src/background/refusal.js` in `vault/tests_js/extension_refusal.test.js`):
load the unpacked extension, configure a test server, protect an entry in
high-security mode, then in the popup confirm the badge and the "Web app"
button open `/vault/hp/entry/<id>/` on the configured server; on a login page
of that entry's site, choose it in the autofill bar and confirm the message and
link replace the list and nothing is filled.
* `404` — password not visible to caller in current org.
* `500` — decrypt failure (logged).

### Master-password verify (proof-of-knowledge)

The extension unlocks locally with a master password the server never sees.
To let the server confirm the unlock, each token pairs once and then answers
nonce challenges. The extension has no lock yet; nothing in it calls these
endpoints today.

#### Step 0: pair (once per token)

```
POST /vault/api/extension/verify-master/pair/
```

Returns (HTTP 201, `Cache-Control: no-store`):

```json
{ "verification_key": "<64 hex chars>", "algorithm": "HMAC-SHA256" }
```

The key is derived on the server from the installation's master key and is
bound to this user and this token; it is not derived from the user's
password or its stored hash. The extension keeps it wrapped under its master
password. A second call on the same token answers 409
`{"code": "already_paired"}` without a key: to pair again, issue a new token
and revoke the old one.

Since v3.17.891 the earlier stub construction (a key derived from the stored
password hash) is no longer accepted. A token that has not paired gets 409
`{"code": "pairing_required", "verified": false}`, never `verified: true`.

#### Step 1: get a nonce

```
GET /vault/api/extension/verify-master/nonce/
```

Returns `{ "nonce": "…", "ttl_seconds": 60, "paired": true }`. The nonce is
cached server-side against the bearer token's id.

#### Step 2: prove knowledge

```
POST /vault/api/extension/verify-master/
Content-Type: application/json

{ "nonce": "…", "hmac_hex": "<lowercase hex HMAC_SHA256(verification_key, nonce)>" }
```

| Result | Status | Body |
|---|---|---|
| Match | 200 | `{"verified": true}` |
| Wrong HMAC | 401 | `{"code": "hmac_mismatch", "verified": false}` |
| Nonce expired / mismatch | 401 | `{"code": "nonce_invalid", "verified": false}` |
| Token never paired | 409 | `{"code": "pairing_required", "verified": false}` |
| No master key configured | 503 | `{"code": "unavailable", "verified": false}` |

The nonce is single-use — it's burned on POST regardless of outcome.
Audit-logs `vault_extension_verify_master` with `verified: true|false`.

### `GET /vault/api/extension/generate/`

Strong-password generator for the extension's "fill new credential" UI.

Query params:

| Param       | Default | Description                                |
|-------------|---------|--------------------------------------------|
| `length`    | 24      | Clamped 8 ≤ length ≤ 128.                  |
| `uppercase` | 1       | Include uppercase letters.                 |
| `lowercase` | 1       | Include lowercase letters.                 |
| `numbers`   | 1       | Include digits (`digits=` also accepted).  |
| `symbols`   | 1       | Include `!@#$%^&*()_+-=[]{}|;:,.<>?`.      |

Boolean params accept `1/0`, `true/false`, `yes/no`, `on/off`.

Response:

```json
{
  "password": "kp9$Wq…",
  "length": 24,
  "charset_size": 88,
  "entropy_bits": 154.96
}
```

Errors:

* `400` — `length` not a valid int, OR no character class selected.
* `403` — missing `vault_extension_use`.

---

## RoleTemplate permission flags

Two new boolean fields on `accounts.RoleTemplate` (added in v3.17.328,
migration `accounts/0032_*`):

| Field                            | Default | Required for                                              |
|----------------------------------|---------|-----------------------------------------------------------|
| `vault_extension_use`            | False   | All bearer-authed extension endpoints except sync.        |
| `vault_extension_offline_cache`  | False   | The bulk-sync endpoint that returns encrypted blobs.      |

Simple-role fallback (when `Membership.role_template` is null):

| Role      | `_use` | `_offline_cache` |
|-----------|--------|------------------|
| Owner     | True   | True             |
| Admin     | True   | True             |
| Editor    | True   | False            |
| Read-Only | False  | False            |

Since 151.5 the permission is checked in the credential's own customer for everyone:
superusers hold every permission, MSP staff hold it through their role like any other
vault permission (before, every MSP staff user passed unconditionally).

---

## Auditing

Every bearer-authed extension call writes an `audit.AuditLog` row with:

* `user` — the token's owner
* `organization` — resolved per the X-Organization-Id / pinned-org rules
* `object_type` — `vault.Password` for per-credential calls, `vault.WebExtensionAuthToken` for token-lifecycle calls, `vault.Password` (with `object_id=None`) for autofill / sync (which are queries, not single-row reads)
* `extra_data.event` — string-keyed event name for fast filtering: `vault_autofill`, `vault_extension_sync`, `vault_extension_totp`, `vault_extension_reveal`, `vault_extension_verify_master`
* `success` — False on permission denials / decrypt failures / verify-master mismatches

To list every extension action a user took:

```python
from audit.models import AuditLog
AuditLog.objects.filter(
    user=user,
    extra_data__event__startswith='vault_',
).order_by('-timestamp')
```

---

## Versioning + change policy

The endpoint shapes have been stable since v3.17.331 (the `verify-master`
and `sync` endpoints excepted, as noted above). Future changes will be
additive (new optional query params, new optional response fields).
Breaking changes will require a new versioned URL prefix
(`/vault/api/extension/v2/...`).

The extension binary should send `User-Agent: ClientStor-Extension/<version>`
so the server can distinguish extension calls from other API clients in
audit logs.
