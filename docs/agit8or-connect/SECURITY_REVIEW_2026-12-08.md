# Quick Connect / Agit8or Connect — independent security review (2026-12-08)

## 1. Scope and method

Scope: Clientst0r's implementation of Agit8or Connect protocol 1.0 (code-flow pairing) and 1.1 "Quick Connect"
(browser-mediated bootstrap): pairing, key and secret storage, request signing, replay protection, default-deny
source policy, revocation and suspension, kill switch, health and automatic retest, destination pinning, audit chain,
and the CSRF and session handling of the pairing pages.

Method: manual source review of the code on `main` at `551a821e3` (v3.17.882). Nothing was run, edited, deployed
or sent to another host. Roadmap and `docs/agit8or-connect/LIMITATIONS.md` statements were treated as claims and
checked against the code. A finding is reported only when the code path was read end to end. Anything not fully
verified is marked **(uncertain)**.

Attacker models considered:
- a network attacker (on-path, or any internet source) against the `/connect/v1/*` and `/.well-known/agit8or-connect`
  endpoints;
- a source address that is allowlisted, or a peer that holds a valid connection;
- a malicious or compromised peer installation (initiator or responder);
- a low-privilege Clientst0r user (no `view_app_connections` / `manage_app_connections`), a view-only user, and a
  manage user acting beyond the intended controls;
- someone holding a stolen administrator session.

## 2. What was reviewed

Clientst0r side (`/home/administrator`):
- `connect/views_api.py`, `connect/auth.py`, `connect/identity.py`, `connect/store.py`, `connect/ratelimit.py`
- `connect/pairing.py`, `connect/quick_connect.py`, `connect/views_qc.py`, `connect/views_ui.py`
- `connect/source_policy.py`, `api_access/enforce.py` (middleware hook), `api_access/groups.py`, `core/client_ip.py`
- `connect/activation.py` (first 200 lines plus approval logic), `connect/lifecycle.py`, `connect/health.py`
  (retest paths), `connect/destinations.py` (probe, retest), `connect/transport.py`, `connect/client.py`
  (token cache, state checks), `connect/events.py` (inbound receive, handlers), `connect/approvals.py`,
  `connect/audit_log.py`, `connect/models.py` (sealed fields), `connect/diagnostics.py` (export only)
- `tech_access/protected.py` (re-authentication, approvers)
- URL configuration: `config/urls.py`, `connect/urls_api.py`, `connect/urls_qc.py`, `connect/urls_ui.py`;
  middleware order and cookie / framing / referrer settings in `config/settings.py`
- Templates under `templates/connect/` (checked for unescaped output and dynamic `href`s)

Vendored SDK (`/home/administrator/agit8or_connect`): `jws.py`, `tokens.py`, `keys.py`, `discovery.py`,
`quick_connect.py`, `webhooks.py` (verify), `adapters/safe_http.py`.

Public reference (`/home/administrator/agit8or-connect-public`): spot-checked only (JWS algorithm allow-list,
TLS verification switches). It has diverged from the vendored SDK; the findings below concern the vendored copy that
Clientst0r runs.

Documents: `docs/agit8or-connect/LIMITATIONS.md`, `docs/agit8or-connect/PROTOCOL-1.1.md` (port rules).

Not reviewed in depth: `connect/audit_anchor.py`, `connect/permissions.py`, `connect/monitor.py`,
`connect/incidents.py`, `connect/alerts.py`, the remaining parts of `activation.py` and `diagnostics.py`,
`core/safe_http.py` beyond the pinning and connect paths, the scheduler's task runner, the TypeScript SDK.

## 3. Findings

Summary: **0 critical, 0 high, 2 medium, 5 low, 6 info.**

### Medium

#### M1 — Step-up re-authentication can be brute-forced without limit and reports which factor failed

- `tech_access/protected.py:64-82` (`verify_credentials`, `reauthenticate`)
- Callers on the Connect pages: `connect/views_qc.py:203-220` (`reauth` view, "Confirm it's you"),
  `connect/views_ui.py:607-614` (`_reauth`, inline password on network approval, retest, Quick Connect on,
  enforce now, change approval)

What the code does: `verify_credentials` calls `user.check_password()` directly and returns
`'Password incorrect.'`, and only when the password is right does it check the TOTP code and return
`'Authenticator code incorrect.'`. Neither caller counts failures, locks out, delays, or writes a failed-attempt audit
record. `check_password()` does not go through `django.contrib.auth.authenticate()`, so django-axes (which listens for
`user_login_failed`) never sees these attempts. The TOTP device has django-otp throttling, but the password is checked
first and separately.

Exploit scenario: someone with a stolen or unattended administrator session (exactly the case step-up
re-authentication is meant to cover) POSTs to `/settings/integrations/connected-apps/confirm/` in a loop. Each
response says whether the password was right. They learn the administrator's password without triggering axes
lockout or any alert. With it they pass the password factor of every step-up in the application. If the account has
no confirmed TOTP device they also get the 5-minute fresh-auth window, which unlocks Quick Connect approval
(`decide`), network approvals, turning Quick Connect on, and ending the observe period. The password can also be
reused anywhere else the administrator uses it.

Fix: give re-authentication its own durable failure counter per user, reusing the axes lockout or a
`ReAuthFailure` model: for example five failures in 15 minutes locks step-up, and the user must sign in again.
Return one generic message ("Password or authenticator code incorrect.") whichever factor failed. When the user has a
device, always verify both factors. Record each failure in the security audit log. Add a test that the sixth wrong
password is refused even when it is correct.

#### M2 — Outbound Connect requests have no overall deadline: a peer can hold a web worker or the scheduler indefinitely

- `agit8or_connect/adapters/safe_http.py:243-251`: `timeout=(5, self.timeout)` with `TIMEOUT = 15`
  (`connect/transport.py:203`), then `for chunk in r.iter_content(65536)` capped only by size (2 MiB)
- Synchronous callers on page requests: `connect/views_qc.py:81` → `quick_connect.check_peer` → `pairing.discover`;
  `connect/quick_connect.py:530-542` (`_exchange`, run from the `qc_attempt` POST);
  `connect/pairing.py:217` (`start_outbound`), `:257` (`poll`), `:582` (`approve_inbound`);
  `connect/views_ui.py` ops `poll`, `test`, `diagnose`, `retest`, `commit_test`, `disconnect`
- Scheduled callers: event delivery, monitor and retests (`connect/health.py`), key rotation

What the code does: the requests read timeout applies to each socket read, not to the whole response. A server that
sends one byte every 14 seconds never trips it, and reaching the 2 MiB cap at that rate takes years. A total deadline
exists in `core/safe_http._read_capped` (`core/safe_http.py:495-508`), but the Connect transport does not use it.

Exploit scenario: a paired peer turns malicious, or a host an administrator is asked to "just check" with Quick
Connect is malicious. It answers discovery, the token endpoint or the event endpoint with a slow drip. Each
administrator click on Test, Poll, Diagnose or the Quick Connect address check pins one gunicorn worker (8 on
production) for as long as the peer wants. The scheduled Connect jobs stall the same way, so event delivery, health
alerts and key rotation stop for every connection. This breaks the "bounded timeouts … never blocks local pages"
requirement in `CLAUDE.md` / `docs/ux/STANDALONE_REQUIREMENTS.md`. **(uncertain)** Whether the scheduler kills a
task after a wall-clock limit was not checked. If it does, the scheduler part is bounded, but the web-worker part is
not.

Fix: in `SafeHttpTransport.request`, keep a monotonic deadline (for example `connect + 2×TIMEOUT`, at most 30 s) and
abort in the chunk loop, as `_read_capped` does. Also set it on the TLS handshake and on DNS resolution. Run the
page-triggered calls with a shorter deadline (10 s), or move the long ones (test, diagnostics) to a background job
and poll for the result. Add a test with a local server that drips bytes.

### Low

#### L1 — Quick Connect lets one administrator open a public /16 to the pairing endpoints

- `connect/quick_connect.py:678-684, 709-710` (responder `decide`), `:511-519` (initiator `confirm_peer`)
- `connect/source_policy.py:65, 90-99` (`SOURCE_MIN_PREFIX = {4: 16, 6: 32}`, `private_exact` only for private)
- `agit8or_connect/quick_connect.py:107, 170-181` (egress MIN_PREFIX /16)

The other side's declared egress is signed by its own (unverified, self-generated) key. The v1 code flow accepts only
exact addresses at pairing time (`parse_pairing_sources` requires a full prefix). Quick Connect turns each declared
public network of up to /16 IPv4 or /32 IPv6 into a temporary connection-layer pairing rule. One administrator approves
it, and there is no second-administrator step. A malicious initiator who gets a responder administrator to click
Approve (for example "please approve our Quick Connect link") opens the responder's pairing endpoints (discovery,
health, pairing status, exchange) to 65,536 addresses for 15 minutes. This is still limited by the installation-layer
allowlist (verified, `evaluate_address` requires both layers) and by the one-time code, so the risk is low.

Fix: at pairing time, accept only exact addresses (/32, /128) for Quick Connect too, as in v1. Treat a declared range
as a reviewed change after the pairing (`is_widening` already does this for the permanent rule). Alternatively, ask
for a second administrator when any declared egress is wider than one address.

#### L2 — A cross-site GET to the Quick Connect review page uses up the review rate limit and writes attacker-chosen audit records

- `connect/views_qc.py:163-200` (`qc_authorize`, `@login_required`, GET renders the review)
- `connect/quick_connect.py:602-643` (`_reviews_in_last_hour`, limits 10 per user and 30 per installation per
  hour, counted from `qc.invitation_reviewed` audit rows)

Anyone can make a valid invitation (self-signed, `aud` = the victim's public origin). The session cookie is
`SameSite=Lax`, so top-level navigations carry it. A page that sends a signed-in administrator through a few top-level
navigations, or a link in a ticket or e-mail, records `qc.invitation_reviewed` rows with an attacker-chosen `app`,
`initiator_base` and egress in the Connect audit chain. Thirty of them block Quick Connect reviews for the whole
installation for an hour. Nothing is approved, so the impact is denial of service and audit noise.

Fix: count reviews per (user, invitation `iss`/`jti`) and do not count a re-render of the same invitation. Record the
review only when the administrator acts (approve or deny), or require a POST with a CSRF token from an interstitial
"Review this request" button before running verification.

#### L3 — Resume and kill-switch release need no fresh re-authentication, unlike the steps around them

- `connect/views_ui.py:544-550` (`op == 'resume'`), `:587-597` (`kill_switch` release)
- `connect/lifecycle.py:51-76` (`resume`), `:151-156` (`release_kill_switch`)

Retest of a Security Blocked connection, network approval, turning Quick Connect on and ending the observe period all
require `has_fresh_auth`. Resuming a suspended connection, including one suspended by the kill switch or for a
security reason, does not, and neither does releasing the kill switch. Any manage user, or a stolen session, can do
both. Resume still goes through the commit test, so a broken peer does not become active. But it undoes a deliberate
containment decision with only a CSRF-protected click.

Fix: require fresh re-authentication for `resume` and for kill-switch `release`. Consider a second administrator for
releasing the kill switch when it was engaged by someone else.

#### L4 — The destination preview can be used as an internal TLS port and certificate scanner

- `connect/quick_connect.py:272-299` (`normalize_destination` accepts any port), `connect/destinations.py:160-208`
  (`probe`: distinct `tcp_timeout` / `tcp_refused` / `tls_handshake` / certificate errors, SANs and SPKI shown)
- `connect/views_ui.py:126-131` (wizard), `connect/views_qc.py:76-81`

A user with `manage_app_connections` who ticks "allow private networks" can make the server connect to any private
host and port. The page then shows whether the port is open and the certificate's names and expiry, and a GET to
`/.well-known/agit8or-connect` follows. Loopback, link-local and metadata addresses are refused (verified). Because
`manage_app_connections` can be granted to non-superuser staff, this is a small privilege extension.

Fix: restrict preview ports to 443 plus an administrator-configured allow-list. Show a single "not reachable" result
for refused, timeout and handshake failures until a destination is approved. Rate-limit previews per user.

#### L5 — Any manage user can complete or cancel another administrator's Quick Connect attempt

- `connect/views_qc.py:116-137` (`qc_attempt` POST `confirm` / `cancel`; `_attempt` checks only revision and
  direction)

`handle_callback` binds the callback to the session and to `created_by` (`quick_connect.py:440-444`). The next
step, `confirm_peer`, approves the other side's egress as source rules and sends the exchange using the sealed code
and verifier stored on the row, and it does not check who started the attempt. Another administrator, or a stolen
session of one, can push an attempt through or cancel it. Both have the same permission, so the risk is low, but it
breaks the "only the browser session that started it" model the callback enforces.

Fix: in `qc_attempt` POST, require `inv.created_by_id == request.user.pk` (or fresh re-authentication for anyone
else), as the callback does.

### Info

- **I1 — `docs/agit8or-connect/LIMITATIONS.md` is out of date about the attack surface.** It says Clientst0r "does
  not advertise or serve any 1.1 extension yet" and that "connections show Connected as soon as both sides approve,
  before a connection test (QC-07, planned)". The code serves `/agit8or-connect/qc-authorize`,
  `/connect/v1/qc/exchange` and `/connect/v1/qc/probe` (`connect/urls_qc.py`, `connect/urls_api.py:22-23`) and has
  the C3 commit gate (`connect/activation.py`). Operators reading it will underestimate what is exposed. Update it.
- **I2 — Quick Connect works only on port 443, but the code accepts other ports and fails late.**
  `public_base_problem` (`connect/quick_connect.py:165-177`) and `normalize_destination` (`:272-299`) accept a
  non-443 port. `verify_invitation` and `verify_accept` are called with the SDK default `allowed_ports=(443,)`
  (`quick_connect.py:635, 672, 458`). A responder on another port therefore fails at the callback, after its
  administrator already approved and opened the temporary rule. An initiator on another port is refused at review.
  Refuse non-443 up front, or pass the administrator-approved port as PROTOCOL-1.1 §4.3 allows.
- **I3 — The audit chain is an unkeyed SHA-256 chain** (`connect/audit_log.py:44-74`). Anyone with database write
  access can rewrite it consistently, including truncating the tail. `connect/audit_anchor.py` exists but was not
  reviewed **(uncertain)** whether it anchors the head outside the database.
- **I4 — During the observe period, discovery and health are open to every address**
  (`connect/source_policy.py:378-383`, `route in UNION_ROUTES`). This applies only on installations that had
  connections before B1, and is limited to 14 days. It exposes the installation id, display name, version and
  kill-switch state.
- **I5 — Unhandled `ValueError`** on a non-numeric `rotation_days` (`connect/views_ui.py:110`) returns a 500.
  Manage users only.
- **I6 — The public SDK repository has diverged from the vendored SDK** (extra modules such as `addresses.py`,
  `sources.py` and `transport.py`; `jws.py` and `discovery.py` differ). The conformance claims of one do not carry over
  to the other.

## 4. Controls verified as sound

These were read end to end, and no issue was found in them:

- **JWS**: EdDSA only, `crit` refused, `typ` enforced, `kid` = RFC 7638 thumbprint enforced on every JWK, private
  members refused (`agit8or_connect/jws.py`, `keys.py`).
- **Tokens**:
  - `private_key_jwt`: `aud` is the exact token endpoint, lifetime is at most 60 s, `jti` is single-use, scoped per
    client.
  - Access tokens are signed with a per-connection key, include `cnf.jkt`, use `skew=0`, and the scopes used are the
    intersection with the current grant. `tokens_not_before` is set on suspend and revoke.
  - DPoP: the proof key must match `cnf.jkt` (at the token endpoint it must be the assertion key); `htm`, `htu` and
    `ath` are checked, `iat` must be within ±120 s, and `jti` is single-use in a database-backed UNIQUE replay store
    (`agit8or_connect/tokens.py`, `connect/auth.py`, `connect/store.py`).
- **Pairing (v1)**:
  - The code is stored as an HMAC with a pepper.
  - It can be used once, under `select_for_update`, and is bound to the invitation's source rules.
  - Five wrong attempts burn the invitation, counted only against invitations the request's source matched.
  - A request claiming an installation id that is already connected needs a second administrator.
- **Quick Connect**:
  - The state is bound to the session and to `created_by`.
  - The PKCE verifier and code are sealed to the row and wiped after the exchange.
  - The accept must come from the typed origin (`origin_of(base) == invitation aud`) and the ack must be signed by
    K_B.
  - The exchange is signed by K_A with a DPoP proof by K_A; the code, exchange `jti` and invitation are each
    single-use, and the state change happens in one transaction.
  - `redirect_uri` must be on the initiator's base origin.
  - Discovery endpoints must be on the discovery URL's origin.
  - The SAS covers the whole transcript, including egress and destination.
- **Source policy**: default deny at both the installation and connection layers, fail-closed when the policy
  cannot be loaded, X-Forwarded-For honoured only from trusted proxies, and a post-authentication `bind()` that ties
  the key holder to the matched rules. The only routes to the Connect views are the classified prefixes, and there
  are no i18n prefixes or duplicate mounts.
- **Outbound**: https only, TLS 1.2 or later, hostname checked, CA set either the system bundle or only the private
  CA, no redirects, no proxies, destinations pinned to approved addresses with an optional SPKI pin. A change moves
  the connection to Security Blocked.
- **Secrets at rest**: private keys, the client TLS key, the PKCE verifier and the pending code are AES-GCM sealed
  with row-bound AAD. Private halves are wiped on retirement and revocation.
- **Lifecycle**: revoke and suspend take effect for every worker (state re-read per call, token cache cleared). The
  kill switch is checked on every inbound and outbound path and in every approval path. Activation happens only
  through the commit gate.
- **Second administrator**: the protected-change applier re-checks the fingerprint and the kill switch, and the
  reviewer cannot be the requester (`tech_access/protected.py:192`).
- **Pairing pages**: the pages are CSRF-protected (none of the UI views is exempt), the API views are `csrf_exempt`
  but accept no session, and the "Confirm it's you" page only redirects to local `next` URLs. `X-Frame-Options: DENY`
  and `Referrer-Policy: strict-origin-when-cross-origin` are set. Templates escape peer-supplied strings; the only
  `|safe` is the locally generated QR SVG.

## 5. Residual risks

- Source-address trust depends on the trusted-proxy configuration. A misconfigured proxy list (for example a CDN
  range not listed, or an overly broad `TRUSTED_PROXY_CIDRS`) lets clients choose their address.
- Rate limits use the per-process local-memory cache (8 workers multiply every limit), as documented. Only
  allowlisted sources reach them.
- On SQLite, `select_for_update` is a no-op. Single use relies on SQLite's writer lock and the UNIQUE replay rows,
  which hold for the paths reviewed, but concurrency was not tested on PostgreSQL or MySQL.
- Quick Connect's protection against a malicious initiator rests on the responder administrator reading the review
  page and comparing the SAS. Social engineering an approval yields a pending connection, not access, because the
  permissions, network approval and commit test still apply.
- No test against an independent implementation or a real second installation over the network (as the limitations
  document says).

## 6. Verdict

The protocol core is well built and defensive: signatures, sender-constrained tokens, replay protection, pinned
destinations, default-deny source policy, the two-sided approval and commit gate, and secrets at rest. No critical
or high issue was found, and no path was found for an unauthenticated network attacker or a low-privilege user to
reach customer data, obtain a token, or activate a connection.

Before relying on it in production with a real peer, fix the two medium issues: the unthrottled step-up
re-authentication with its password oracle (shared with the rest of the application) and the missing total deadline
on outbound requests. Narrowing the Quick Connect temporary rules to exact addresses (L1) and requiring fresh
authentication for resume and kill-switch release (L3) are cheap and recommended. Update `LIMITATIONS.md` so it
matches what is actually served.

## 7. Resolution (2026-12-08, v3.17.885)

> **Register (2026-12-09):** these findings are tracked as CR-M1 … CR-I6 in the
> [security findings register](../security/FINDINGS_REGISTER.md), re-checked against the code.

Each finding was re-checked against the code before it was changed. Tests:
`tech_access/tests_reauth_lockout.py::ReauthLockoutTests` (M1) and
`connect/tests/test_security_review_2026_12_08.py` (`OutboundDeadlineTests`, `QuickConnectReviewFixes`,
`ConnectPageReviewFixes`).

| Finding | Status | Where |
|---|---|---|
| M1 step-up re-authentication | **Fixed** | `tech_access/protected.py` (`verify_credentials`, `reauth_locked`) |
| M2 no overall deadline | **Fixed** (DNS residual, below) | `agit8or_connect/adapters/safe_http.py` (`_Deadline`, `MAX_TOTAL_TIMEOUT`) |
| L1 public /16 at pairing time | **Fixed** | `connect/quick_connect.py` (`pairing_nets`), review templates |
| L2 cross-site review counting | **Fixed** (residual accepted, below) | `connect/quick_connect.py` (`_already_reviewed`) |
| L3 resume / kill-switch release | **Fixed** | `connect/views_ui.py` (`_fresh_or_refuse`), `detail.html`, `index.html` |
| L4 preview as a port scanner | **Partly fixed** (port list accepted, below) | `connect/pairing.py` (`preview_destination`), `connect/ratelimit.py` |
| L5 another administrator's attempt | **Fixed** for confirm; cancel accepted | `connect/views_qc.py` (`qc_attempt`) |
| I1 LIMITATIONS.md out of date | **Fixed** | `docs/agit8or-connect/LIMITATIONS.md` |
| I2 non-443 fails late | **Fixed** (initiator side) | `connect/quick_connect.py` (`normalize_destination`) |
| I3 unkeyed audit chain | **Accepted** (already anchored) | `connect/audit_anchor.py` |
| I4 observe period exposure | **Accepted** | — |
| I5 `rotation_days` 500 | **Fixed** | `connect/views_ui.py` (`_rotation_days`) |
| I6 public SDK divergence | **Accepted**, documented | — |

**M1 — fixed.** `verify_credentials` (shared by the "Confirm it's you" page, every inline password on the Connect
pages, Technician Access, RMM permissions, SSO settings, the profile e-mail change and the Microsoft sign-in link)
now:
- returns one message, "Password or authenticator code incorrect.", whichever factor failed;
- checks the password and, when the user has a confirmed device, the authenticator code before answering;
- records every failure in the main audit log (`AuditLog`, action `login_failed`, object type `step_up_reauth`,
  with the client address; never the password), which is sealed into the keyed audit chain;
- refuses every attempt, a correct one included, once the user has reached the Settings → Security lockout limit
  (default 5) within the lockout duration (default 30 minutes). The lockout ends when the window passes or when
  the user signs in again (failures before the last sign-in are not counted), which an attacker holding only a
  session cannot do.
The counter is durable (database rows), per user and shared by every worker. Valid credentials behave exactly as
before. A side effect: a valid authenticator code entered with a wrong password is now consumed by django-otp, so
the next attempt needs the next code.
Tests: `ReauthLockoutTests` (generic message, both factors checked, audit row, sixth attempt refused even when
correct, setting-driven limit, expiry, sign-in lifts it, per user) and
`ConnectPageReviewFixes.test_m1_confirm_page_answers_generically_and_locks`.

**M2 — fixed.** `SafeHttpTransport` has a wall-clock deadline for the whole request (`total_timeout`; default
`min(30 s, 2 × read timeout)`, so 30 s for Connect's 15 s read timeout). Every socket the request opens is
registered (as a duplicated descriptor) and a timer shuts it down when the deadline passes; this interrupts a
blocked connect, TLS handshake, header read or body read. The body loop also checks the deadline, and a body cut
short by the deadline is reported as `transport_error` (HTTP 504), never returned as complete. Residual, accepted:
DNS resolution (`getaddrinfo`) cannot be interrupted and stays bounded by the system resolver's own timeouts.
Page-triggered calls keep the same 30 s bound rather than a shorter one or a background job: 30 s is the upper
bound the requirement asks for, and moving Test / Diagnose to background jobs is a larger UX change.
`core/safe_http._read_capped` (other integrations) has the same per-chunk weakness and was not changed here.
Tests: `OutboundDeadlineTests` (a local TLS server dripping the body, one dripping the headers, a blocked read
interrupted, a slow fake stream, default bound).

**L1 — fixed.** The other side's declared egress becomes the temporary pairing rule only when every entry is an
exact address (/32, /128), on both the responder (`decide`) and the initiator (`confirm_peer`), as in the v1
code flow. A declared range is refused with `invalid_egress` and marked on the review screens ("a range: Quick
Connect needs exact addresses"); ranges can be added after pairing as a reviewed change under Network.
Tests: `QuickConnectReviewFixes.test_l1_pairing_rules_need_exact_addresses`, `test_l1_responder_refuses_a_declared_range`.

**L2 — fixed (residual accepted).** Showing an invitation the same administrator already reviewed in the last
hour (reload, return from "Confirm it's you", error re-render) is neither counted against the review limits nor
recorded again; the review record carries the invitation's `jti`. Residual: a page that sends a signed-in
administrator to many *different* self-signed invitations can still use up that administrator's hourly reviews
and add `qc.invitation_reviewed` rows. Accepted: the responder entry point must work as a cross-site top-level
GET (PROTOCOL-1.1 §5.2), an interstitial POST would add a step to every legitimate review, and the impact is
denial of Quick Connect reviews for up to an hour with nothing approved.
Test: `QuickConnectReviewFixes.test_l2_rerendering_the_same_invitation_is_counted_once`.

**L3 — fixed.** Resuming a suspended connection and releasing the kill switch need a fresh re-authentication
(an inline password, plus authenticator code if the user has one, or "Confirm it's you" in the last five
minutes), like retest. A second administrator for releasing the kill switch was not added: release activates
nothing (every connection stays suspended until resumed, each resume needs fresh authentication and passes the
commit test). Tests: `ConnectPageReviewFixes.test_l3_resume_needs_fresh_reauthentication`,
`test_l3_kill_switch_release_needs_fresh_reauthentication`.

**L4 — partly fixed.** Before a destination is approved, the preview (wizard, request review, Quick Connect
address check) shows one "Nothing answered with HTTPS on port N" result (`unreachable`) for a refused port, a
timeout and a failed handshake, and previews are limited to 20 per user per 10 minutes. Quick Connect accepts
port 443 only (I2). Accepted: the pairing-code wizard still accepts an explicit port in the other application's
address, because a v1 peer may legitimately serve Connect on another port and there is no administrator port
allow-list setting yet; the certificate names of a host whose certificate verifies are still shown (that is
what the administrator approves). The connection test and diagnostics of an approved destination keep the
precise step. Test: `ConnectPageReviewFixes.test_l4_preview_answers_one_unreachable_result_and_is_rate_limited`.

**L5 — fixed for confirm; cancel accepted.** Approving the other side's address and running the exchange
(`qc_attempt` op `confirm`) is allowed for the administrator who started the attempt, or for another
administrator only after a fresh re-authentication. Cancel stays open to every manage user: it only removes
temporary access (narrowing applies at once, as everywhere else in the protected-change model).
Test: `QuickConnectReviewFixes.test_l5_another_administrator_needs_fresh_auth_to_confirm`.

**I1 — fixed.** `LIMITATIONS.md` now lists the served 1.1 routes, the C3 commit gate, the port-443 and
exact-address rules, the re-authentication limit, the outbound deadline and the preview behaviour.

**I2 — fixed on the initiator side.** `normalize_destination` refuses a peer address on any port other than 443
before anything is sent or approved ("Quick Connect uses HTTPS on port 443 only … pair with a pairing code
instead"). This installation's own public URL on another port is not refused up front: whether it works depends
on the other application (an administrator-approved initiator port is roadmap item 79.28).
Test: `QuickConnectReviewFixes.test_i2_other_ports_refused_up_front`.

**I3 — accepted.** The Connect chain is anchored: `connect/audit_anchor.py` writes its head hourly and on every
Security Block into the main `AuditLog`, which is sealed into the HMAC chain keyed from `APP_MASTER_KEY`, and
`manage.py connect_verify_audit_chain` checks both. Residual: rows added after the last anchor (at most an hour)
can be truncated undetected, and someone with both database access and the master key can rewrite both chains.

**I4 — accepted.** The observe period applies only to installations that had connections before B1, is at most
14 days, cannot be extended, can be ended early (Enforce now), and discovery/health expose no customer data.

**I5 — fixed.** A key-rotation value that is not a whole number between 7 and 365 is a form error (HTTP 400 with
a message) instead of a server error. Test: `ConnectPageReviewFixes.test_i5_rotation_days_not_a_number_is_a_form_error`.

**I6 — accepted.** The public SDK repository is maintained separately; Clientst0r runs and tests the vendored copy,
and conformance claims are made for that copy only (as this review notes).

**Owner sign-off:** given 2026-12-09 ("accept recs"): the owner accepted this review's recommendations,
including the accepted residual risks for L2, L4, L5 (cancel), I3, I4 and I6 as described above.
