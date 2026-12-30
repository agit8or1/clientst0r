# Clientst0r Security Policy

## Reporting Security Vulnerabilities

**We take security seriously.** If you discover a security vulnerability in Clientst0r, please report it responsibly.

### How to Report

**Preferred Method:**
- Use GitHub's Security Advisories: [Report a vulnerability](https://github.com/agit8or1/clientst0r/security/advisories/new)

**Alternative Contact:**
- Email: [agit8or@agit8or.net](mailto:agit8or@agit8or.net) — please do not report vulnerabilities in public issues

### What to Include

Please provide as much information as possible:
- Type of vulnerability (e.g., XSS, SQL injection, authentication bypass)
- Step-by-step instructions to reproduce the issue
- Affected versions
- Potential impact and severity assessment
- Proof-of-concept or exploit code (if applicable)
- Suggested fix (if you have one)

### Response Timeline

- **Initial Response**: Within 48 hours
- **Status Update**: Within 7 days
- **Fix Timeline**: Critical issues within 30 days, others within 90 days
- **Public Disclosure**: After patch is released and users have reasonable time to update (typically 30 days)

### Supported Versions

| Version  | Supported          |
| -------- | ------------------ |
| 3.17.x   | :white_check_mark: |
| < 3.17   | :x:                |

Security updates land on the current release line only. Clientst0r ships continuously and
upgrades in place from the web UI (**Administration → System → System Updates**), so the supported
line is always the latest one — update rather than pinning an older release.

### Disclosure Policy

- **Responsible Disclosure**: We request 90 days before public disclosure
- **Supported versions, published advisories and how to follow fixes**: [docs/security/trust/SUPPORT_AND_ADVISORIES.md](docs/security/trust/SUPPORT_AND_ADVISORIES.md)
- **Credit**: We will credit researchers in release notes (unless you prefer to remain anonymous)
- **CVE Assignment**: For critical vulnerabilities, we will request CVE assignment
- **Security Advisories**: Published on GitHub Security Advisories

---

Inside the application, **Administration → Security → Security Dashboard** shows the results of the scans described below. The numbers in the screenshot match the list under it. The screenshot is a capture of the application against a demo database.

<!-- guide-figure: guide-x2-security-policy -->
![Security Dashboard with numbered callouts on Run Full Scan, History, Configure and the scan results](docs/images/guides/guide-x2-security-policy.png "Administration → Security → Security Dashboard.")

1. Run Full Scan: dependency, code, infrastructure and OS package scans.
2. System Warnings: backups, vulnerable dependencies, connection health and expiring domains.
3. Vulnerability Status: results of the latest dependency scan.
<!-- /guide-figure -->

## Security & Code Quality practice

Security, reliability and code quality are part of every change: routine security reviews, vulnerability and CVE
monitoring of all dependencies, automated code analysis, dependency and supply-chain checks, secret scanning,
performance checks, automated and regression testing (including tests of the existing security controls),
AI-assisted code review alongside conventional review, and periodic comprehensive audits. Reported concerns are
investigated and prioritised by severity, exposure and potential impact. No software can be guaranteed free of
vulnerabilities; please report anything you find privately as described above.

Engineering standard for contributors and AI development agents:
[docs/standards/ENGINEERING_STANDARDS.md](docs/standards/ENGINEERING_STANDARDS.md). Testing:
[docs/TESTING.md](docs/TESTING.md). Release checklist: [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md).

## Security Documentation

**Applies to:** the current 3.17.x line
**Last reviewed:** access, vault, AI and limitations 2026-12-29 (v3.17.930); other sections 2026-12-15 (v3.17.906)
**Architecture:** Django 6 + DRF + Gunicorn + MariaDB; AI providers optional

Clientst0r implements defense-in-depth security with multiple layers of protection based on OWASP best practices and Django security guidelines. Where a control is partial or not yet implemented, this document says so; [FEATURES.md](FEATURES.md#security) labels each capability Available / Limited / Planned.

---

## Table of Contents

1. [Reporting Security Vulnerabilities](#reporting-security-vulnerabilities)
2. [Security Features](#security-features)
3. [Security Review 2026-12](#security-review-2026-12)
4. [Security Remediation 2026-12-15](#security-remediation-2026-12-15)
5. [Security Architecture](#security-architecture)
6. [Known Limitations](#known-limitations)
7. [Production Security Checklist](#production-security-checklist)
8. [Environment Configuration](#environment-configuration)
9. [Tenant Isolation](#tenant-isolation)
10. [API Security](#api-security)
11. [AI Endpoint Protection](#ai-endpoint-protection)
12. [Secrets Management](#secrets-management)
13. [Security Headers](#security-headers)
14. [Rate Limiting & Throttling](#rate-limiting--throttling)
15. [Authentication & Authorization](#authentication--authorization)
16. [Monitoring & Auditing](#monitoring--auditing)
17. [Incident Response](#incident-response)
18. [Phase 2: Advanced Security](#phase-2-advanced-security)

---

## Security Features

### Security Controls

#### Authentication & Authorization
- **Password Hashing**: Argon2 (OWASP recommended, resists GPU attacks)
- **2FA**: required by default, by authenticator app or passkey. An administrator can turn the requirement off
- **SSO**: Azure AD / Microsoft Entra ID OAuth integration
- **LDAP / Active Directory**: sign-in via `django-auth-ldap` (optional packages in `requirements-optional.txt`), LDAPS or StartTLS with certificate checking on by default, required group, optional MSP staff group; never creates superusers or takes over an existing local account; same 2FA and lockout rules as local users (v3.17.608)
- **Brute Force Protection**: django-axes, by username + real client IP behind the proxies in `TRUSTED_PROXY_CIDRS` (v3.17.890; defaults: 5 attempts, 30-minute lockout, set in Administration → Security → Security Settings)
- **Multi-Tenancy**: Organization-based with automated isolation tests. MSP staff (User Type = Staff) reach only the customers their explicit grants cover — a global role inside their client scope, customer memberships at that customer and its subsidiaries, and access groups; no grant means no access (v3.17.890, see [Security Architecture](#security-architecture)). Superusers work across all organizations; customer users are limited to their own organizations, see only tickets shared with the client, and never see internal comments or attachments (v3.17.599–600)
- **Role view permissions**: View passwords / documents / assets are enforced in the web UI, search, dashboards, REST and GraphQL APIs, mobile app and browser extension (v3.17.600). View files / monitors / integrations are enforced the same way since v3.17.664
- **Session Management**: Secure cookies with HttpOnly, Secure, SameSite=Lax; idle timeout (default 60 minutes) and a real maximum session length (default 8 hours) set in Administration → Security → Security Settings
- **Security settings precedence** (v3.17.610): the saved Administration → Security → Security Settings values (idle timeout, maximum session length, require 2FA, password minimum length and special-character rule, failed-login limit, lockout duration) take effect. An environment variable, if set, wins — `SESSION_IDLE_TIMEOUT` and `SESSION_COOKIE_AGE` (seconds), `REQUIRE_2FA`, `PASSWORD_MIN_LENGTH`, `PASSWORD_REQUIRE_SPECIAL`, `AXES_FAILURE_LIMIT`, `AXES_COOLOFF_TIME` (hours) — and the field shows "set by environment" and can't be changed in the UI. **Before updating an older install, check Administration → Security**: without `AXES_COOLOFF_TIME` the lockout becomes the saved value (default 30 minutes), and an install with "Require 2FA" unticked and no `REQUIRE_2FA` variable stops requiring 2FA

#### Data Protection
- **Vault encryption**: AES-256-GCM; per-purpose keys derived from `APP_MASTER_KEY` with HKDF-SHA256, bound to the customer and the kind of value as associated data (to the single record with envelope encryption, once a vault root key is set up)
- **Other stored secrets** (v3.17.607): every stored secret is encrypted or, for tokens the app only needs to compare, stored as a hash — integration and connection credentials, SMTP and SMS passwords, the LDAP bind password and Azure AD client secret, warranty and security-scanner API keys, partner secrets, webhook secrets and custom headers, import API keys, push-notification secrets, license keys, security-vendor and SIEM credentials, and browser-extension and inbound webhook tokens. Secrets use AES-256-GCM with an HKDF-derived key, bound to the field they belong to. Since v3.17.612 mobile sign-in tokens, share links, 2FA authenticator seeds and backup codes are covered too
- **No secret echo**: forms never show a stored secret back; leave a secret field blank to keep it. Webhook header values show as `********`; inbound webhook URLs and tokens are shown once
- **Key rotation**: `manage.py rotate_encryption_key`, with `APP_MASTER_KEY_PREVIOUS` for old keys (see [Key Rotation](#key-rotation)); `manage.py check_secrets_storage` reports anything stored unprotected
- **API keys**: stored as HMAC-SHA256 hashes (only a prefix in plaintext); stop working when the owning user is deactivated; reach is the intersection of key level, scope, the owner's grants and API access, and record scope (v3.17.890)
- **Legacy unrestricted API keys** (51.92): keys made before resource limits are listed with their observed usage at `/api/keys/legacy/`, limited through an audited guided migration, reviewed on an interval, and can be retired from a chosen date (off by default; refused calls get 403 and are audited). New keys start with no resources. See [docs/API_ACCESS_CONTROL.md](docs/API_ACCESS_CONTROL.md#resources-and-legacy-unrestricted-keys)
- **Backups**: `manage.py backup --encrypt` encrypts archives with AES-256-GCM and a key derived from `APP_MASTER_KEY`; older Fernet archives can still be restored
- **Uploaded files**: every `/media/` request is permission-checked against the record the file belongs to (v3.17.600)

#### API Security (DRF)
- **Production Mode**: Browsable API disabled, JSON-only renderers
- **Throttling**: per address without sign-in, per user, per API key where set, and for vault reveals; see [Rate limiting](#rate-limiting--throttling)
- **Authentication**: API key + session-based
- **Permissions**: IsAuthenticated by default
- **Schema/Docs**: Require authentication

#### Web Security
- **CSP**: Content-Security-Policy on every page with a per-request nonce on inline scripts; enforced by default since v3.17.890 (`CSP_REPORT_ONLY=True` reports only, as a temporary fallback) — see [CSP](#csp-content-security-policy)
- **HSTS**: 1-year max-age (31536000 seconds) in production
- **Clickjacking**: X-Frame-Options: DENY
- **MIME Sniffing**: X-Content-Type-Options: nosniff
- **Referrer Policy**: strict-origin-when-cross-origin
- **Permissions-Policy**: Disables geolocation, camera, microphone, payment, USB, FLoC
- **CSRF**: Multi-domain support with trusted origins
- **XSS Protection**: template auto-escaping, HTML sanitisation of documents, secure cookies, CSP

#### AI Protection (OPTIONAL AI)

- **Off at first**: one master switch. What each feature sends, where, and what is removed first: [AI data flows](docs/security/trust/AI_DATA_FLOWS.md)
- **Limits**: ticket AI has request, token and budget limits and records its use; AI features a person starts also have a daily limit per user (100) and per customer (1000). Documentation AI, floor plans, receipts and property import have request and token limits and an audit entry per request, but no budget per customer
- **Redaction**: by pattern, before text is sent. It can miss a credential written in ordinary words; `AI_PII_REDACTION_ENABLED` has no effect
- **Vault**: vault entries are never read to build a request

#### Compliance & Testing
- **Password Breach Detection**: HaveIBeenPwned k-anonymity integration
- **Vulnerability Scanning**: the project's own dependencies are checked by pip-audit (every hash lock), OSV-Scanner, Trivy and Dependabot, with the other CI scanners listed under [Scanner gates](#scanner-gates-and-the-exceptions-register). Administrators can also connect an optional Snyk account in the application (off by default) to scan from their own installation
- **Tenant Isolation Tests**: Automated test suite (10 test cases), plus the role-matrix security regression suite and the authorization inventory gate (v3.17.890)
- **Audit Trail**: Comprehensive logging of security events

---

## Security Review 2026-12

A security review of v3.17.889 was carried out on 2026-12-10 and its fixes ship in v3.17.890. The public report is
[docs/security/SECURITY_REVIEW_2026-12.md](docs/security/SECURITY_REVIEW_2026-12.md); every finding and its status is
in [docs/security/FINDINGS_REGISTER.md](docs/security/FINDINGS_REGISTER.md). Exploit and reproduction detail is not
published.

**Areas reviewed and what changed:**

- **Authorization and customer boundaries.** Permissions no longer carry over from one customer membership to other
  customers; accounts without an explicit grant see no customer data; a technician whose scope resolved to no customer
  is no longer treated as working across all customers; the REST API, GraphQL, documentation, report widgets and
  several service-desk, routing, CRM and process pages now follow the technician's reach.
- **API keys and audit logging.** One validation path for every endpoint that accepts a key; lifecycle rules for
  revoked and rotated keys; sensitive API operations are audited before they run and refused when the audit log is
  unavailable; secrets are masked in audit entries and log lines.
- **Vault and credential disclosure.** Encryption and key rotation reviewed; the first-run key setup can no longer
  replace a configured key; secret-bearing responses are not cached; disclosure is audited before the secret is
  shown; optional identity confirmation (step-up) per access rule.
- **OPTIONAL AI.** A customer's stored vault secrets are removed from AI requests; documentation AI follows the
  customer's AI policy; untrusted fetched content is delimited and model output is validated; queued analysis stops
  when the policy turns it off.
- **Web application.** Content Security Policy enforced; stored document content limited to the editor's own
  attributes; values on rack, closet and vehicle pages escaped; rate limits and lockouts keyed on the real client
  address behind trusted proxies and shared across workers; outbound connections from device SSH, IMAP and Microsoft
  365 report downloads restricted; upload size and decompression limits; race conditions on read-once links and
  approval decisions removed.
- **Rem0te integration.** The kill switch and a switched-off pairing stop traffic both ways; ambiguous or
  customer-less mappings are refused; the technician's access is re-checked on every retry.
- **Scanning, CI and deployment.** Scanner results gated (incomplete or crashed scans fail); a single exceptions
  register with expiry; full-history secret scanning; container image scanned before publishing; production refuses
  placeholder, short or reused secrets.
- **Data retention.** Customers with finalized billing records cannot be hard-deleted; removing an integration never
  deletes customers or its billing and audit history; audit entries survive deletion of their customer or user.

## Security Remediation 2026-12-15

The 2026-12-15 audit (reviewed commit 21b80614, v3.17.904) is remediated in v3.17.906. Per-item status, the code and
the test that proves each point are in [docs/vault_security/AUDIT_2026-12-15.md](docs/vault_security/AUDIT_2026-12-15.md)
(vault) and in the roadmap items 117.4, 117.41, 117.49, 117.74, 117.100–117.102, 151.x and 51.156.

- **Scanner gates.** Every blocking Bandit and Ruff finding is fixed in code, with no new exception-register
  entries. At the reviewed commit that was 13 findings; later work had raised it to 19 Bandit and 21 Ruff by the
  time of the fix. Dynamic SQL became ORM expressions or parameterized queries, with identifiers allowlisted and
  quoted. Inventory fingerprints and match keys moved from SHA-1 to SHA-256, with a resumable, duplicate-safe re-key
  of stored rows and a rollback until finalised (`docs/threat_intel/INVENTORY_KEYS.md`). Threat intelligence text
  is stripped of bidirectional controls and invisible characters, and source files hold none.
- **Customer boundaries.** Technicians whose client scope is narrowed now get the same answer on record pages as on
  lists. This covers MSP-wide financial and operational reports, PSA change/problem/release lists, canned replies,
  the service catalog, the new-ticket asset picker, monitoring racks/subnets/ports, time-entry history, onboarding
  sessions, customer groups and stored files. All 290 record-id URLs without a recognised object check were
  reviewed; CI now fails on a new one.
- **Vault.**
  - **Encryption:** envelope encryption with per-customer keys, AEAD, random nonces and ciphertext bound to
    customer, record and field. A substitution test proves a ciphertext copied to another customer or record does
    not decrypt. Older keys are retired only after every value encrypted under them is shown to open with its
    replacement.
  - **Access:** single-use step-up confirmations are claimed atomically (concurrency-tested). One policy decides
    every secret path: web, REST, GraphQL, mobile, extension, TOTP, QR, exports, integrations, jobs and AI.
  - **Audit and approvals:** the audit row is committed before disclosure. The hash chain detects deletion,
    modification and reordering, and external checkpoints can be exported. Two-person approval refuses
    self-approval at the decision layer.
  - **Hardware keys:** WebAuthn enrolment and step-up are tested with a software authenticator. Attestation
    (packed, FIDO U2F, TPM, Android key, Apple) and the FIDO metadata BLOB import are tested with objects built to
    the specifications and a test CA. Physical keys, real TPM, Android and Apple devices and a real metadata BLOB
    have not been tested.
  - **Detection and lockdown:** monitors for privilege, policy and key changes and an identity confirmation for
    unrecognised browser devices (when enforced) are tested. Lifting a narrow lockdown on the web is off by default,
    needs a second administrator and is tested, including its refusals.
  - **Backup and migration:** backups carry an integrity manifest and a changed archive is refused. A restore test
    proves synthetic legacy, envelope and integration secrets decrypt after a clean restore. Legacy-to-envelope
    migration is administrator-started, resumable and verified, with finalize and rollback; purging the kept
    legacy copies afterwards needs a dry run and a typed count. The vault restore test reads back SQLite backups
    only; it reports a MariaDB/MySQL dump as not verifiable (not built, no MySQL server here).
  - **High-security mode (optional):** entries are encrypted in the browser, so the server stores only ciphertext
    it cannot open. See the limits below.
- **What the vault does not protect against.** A fully compromised server administrator holds the audit key, so
  only off-server checkpoints or copies expose a rewritten audit history. High-security entries protect against
  database and backup theft and routine server access. They do not protect against a compromised server serving
  modified JavaScript, a compromised browser, or whoever holds the recovery file. Losing the root key and the
  recovery kit makes standard vault data unrecoverable. Losing a high-security passphrase without opted-in recovery
  makes that entry unrecoverable. See [docs/vault_security/THREAT_MODEL.md](docs/vault_security/THREAT_MODEL.md)
  and [docs/vault_security/RECOVERY.md](docs/vault_security/RECOVERY.md).
- **Not yet verified.**
  - The full suite on MariaDB: a CI workflow now runs it on every push to main, and its first run is the push of
    this release.
  - Physical security keys and a real-browser run of the high-security pages.
  - A restore test of MySQL/MariaDB dumps.
  - A Python 3.13 runtime.

---

## Security Architecture

This section describes the controls in place as of v3.17.890.

### Explicit grants and deny by default

Access to a customer's data comes only from:

1. a **global role** assigned to the account, applied inside the account's client scope with the role's record scope;
2. a **customer membership**, applied at that customer and its subsidiaries only;
3. an **access group** the account belongs to, applied per group.

Each grant is evaluated on its own: a permission, the customers it covers and its record scope always come from the
same grant, and one grant's permission is never combined with another grant's customers. An account with no grant
has no reach and no capability. The Django staff (admin-site) flag grants no customer data and does not make an API
key's owner MSP staff. Superusers keep full access. The last active superuser cannot be deactivated, demoted or
deleted.

Changes to roles, memberships, access groups and accounts apply to the next permission check. Expired technician
assignments are read live on each request.

To review the effect on existing accounts: `manage.py authz_impact` (read-only report; explicit, recorded
`--restore`, `--assign-role` and `--revert`) and **Access Management → Roles → Review → Authorization review**.

### Record scope

A grant can be limited to the whole customer, to records assigned to the account, or to records the account created.
The REST API (including API keys) and the web asset, documentation and password pages apply the same record scope on
lists, detail and edit pages, so a list and a detail page give the same answer. Other web pages still to be moved to
record scope are listed under [Known Limitations](#known-limitations).

### Authorization inventory and CI gate

`docs/security/authz-inventory.json`, generated by `scripts/security/authz_inventory.py`, lists every route with its
methods, authentication, permission, customer boundary and record check, plus GraphQL fields, background tasks and AI
workflows. Public endpoints are on a reviewed list (`docs/security/authz-public-allowlist.json`) with a reason. A test
fails when an endpoint has no recognised authorization, a public endpoint is not on the reviewed list or the inventory
is stale, and every protected endpoint is requested without credentials and must refuse.

### Role matrix

The security regression suite (`core/tests/security/`) exercises the built-in roles against two customers and a
subsidiary on sample list, detail, search, count, export and write operations over the web UI, REST and GraphQL, with
single checks for the mobile API and the portal, together with API keys, expired and revoked access, and access removed between two requests.

### Durable audit before disclosure

Sensitive operations write their audit entry first, in the same transaction as the operation where possible:

- API writes made with a key, API credential reveals and one-time codes, API key creation, rotation, changes and
  deletion, audit exports and audit clean-ups;
- vault reveals, TOTP codes and TOTP setup QR codes in the web app, browser extension, REST and mobile APIs and customer
  portal, and values and attachments of My Vault.

If the entry cannot be written, the operation is refused (HTTP 503) and no secret is shown; a single-use reveal
approval is kept for the next attempt. Ordinary reads continue and the failure is reported. Administrators are
alerted by e-mail (at most every 30 minutes) and a system warning, and an "audit write failed" entry records the gap
once writing works again. Audit entries carry a correlation id (`X-Request-ID`), and passwords, tokens, keys and
bearer credentials are masked in every new entry. Audit entries are not changed when their customer or user is
deleted, so the hash chain stays verifiable.

### Vault disclosure rules and step-up

- Vault entries are encrypted on the server with AES-256-GCM and per-purpose keys derived from `APP_MASTER_KEY`
  (see [Secrets Management](#secrets-management)). The server can decrypt them; this is not a zero-knowledge design.
- Reveal approvals and break-glass, as configured in vault access rules; a single-use approval is spent in the same
  transaction as the audit entry.
- An access rule can require identity confirmation: the person re-enters their password (and authenticator code)
  unless they did so in the last five minutes. API keys, the browser extension, the mobile app and the client portal
  cannot confirm identity, so they are refused for those entries. API keys never use a reveal approval granted to
  their owner.
- Every answer that reveals a vault value is sent with `Cache-Control: no-store`. TOTP setup QR codes are shown only on request.
  Copied secrets are cleared from the clipboard after 30 seconds and revealed secrets hidden after 60 seconds, while
  the page stays open.
- The vault import is superuser-only and audited.

### AI data scrubbing (OPTIONAL AI)

AI features are off unless enabled (`psa_ai_enabled`) and follow each customer's AI policy (excluded, local models
only, analysis and comparison switches), checked again when a queued job runs. Before text is sent to a provider:

- pattern-based redaction replaces text that looks like a credential or personal data (ticket AI, Customer 360 summaries
  and RMM endpoint output). It can miss some;
- vault entries are never read to build a request, and a request that tried to decrypt one is refused. Text is no longer
  compared with stored vault values, so a password someone typed into a ticket is only covered by the patterns;
- the documentation assistant, document import review and AI asset documentation refuse text containing a credential.

Fetched third-party content is delimited as untrusted, model output is validated against an expected shape, and the
risk level of suggested actions is set by Clientst0r. A person applies a suggestion; the optional sentiment label is set without a review.

### Content Security Policy

Enforced by default since v3.17.890, with a per-request nonce on inline scripts and no inline event handlers.
`CSP_REPORT_ONLY=True` is a temporary fallback. See [CSP](#csp-content-security-policy).

### Trusted proxy handling

The client address for sign-in lockouts and API rate limits is taken from `X-Forwarded-For` only when the
request comes from an address in `TRUSTED_PROXY_CIDRS` (default: this host). Forwarded scheme and host headers from
other peers are ignored and logged (`STRICT_PROXY_HEADERS`, on by default since 117.70; nginx on the same host over
TCP loopback or the unix socket is always trusted; `STRICT_PROXY_HEADERS=False` only logs them, which the Docker
Compose file uses until the proxy's address is listed). Rate-limit and lockout counters are shared by all
workers in a private directory (`RATELIMIT_CACHE_DIR`). On Docker Compose with the nginx container, add the
container's address to `TRUSTED_PROXY_CIDRS`.

### Scanner gates and the exceptions register

CI runs CodeQL (Python, JavaScript/TypeScript, GitHub Actions), Semgrep, Bandit, Ruff security rules, pip-audit,
OSV-Scanner, Trivy (filesystem, secrets, Dockerfiles and the built image before it is pushed), Gitleaks and
TruffleHog over the full history, and produces a CycloneDX SBOM. Every scanner result is classed as clean, findings,
incomplete, unreadable or crashed; only a clean, complete scan passes, and SARIF output is checked against the 2.1.0
schema. Accepted findings are recorded in `.github/security-exceptions.toml` with a reason, an owner and an expiry at
most a year ahead; an expired entry fails the build. Workflows start read-only, actions are pinned by commit SHA and
the image base is pinned by digest.

### Production secret checks

With `DEBUG` off, Clientst0r refuses to start when `SECRET_KEY`, `API_KEY_SECRET` or `APP_MASTER_KEY` is missing or
still a placeholder, when `SECRET_KEY` or `API_KEY_SECRET` is shorter than 32 characters, or when the two are the same.
The update applies the same check before migrating and restores the previous version if it fails. The first-run key
setup never replaces a configured `APP_MASTER_KEY` and never logs key material.

### Rem0te containment

Rem0te is optional; Clientst0r works without it. When paired:

- The emergency kill switch, a switched-off pairing or an inactive connection stops all Rem0te traffic both ways.
- A Rem0te connection without a customer, or a customer served by more than one switched-on pairing, sends and
  accepts nothing.
- Inbound requests and events are signed and checked for replay; outbound delegations are single-use and short-lived.
- The technician's current access is checked again before every request sent on their behalf, including retries.
- One open remediation proposal per computer and action. Clientst0r requests and records; Rem0te authorizes and
  executes.
- Interoperability is tested against Rem0te 0.68.0 and 0.154.0 on every change.

---

## Known Limitations

Checked against v3.17.930 on 2026-12-29. Work on each item is tracked in [docs/ROADMAP.md](docs/ROADMAP.md) (Phase 117).

| Limitation | Roadmap |
|---|---|
| Container images are signed, and the workflow checks the signature. The in-app update checks the maintainer's signature on a release tag; requiring signed commits on the preview channel is off by default | 117.56 (partial) |
| The web, scheduler and auto-update services keep a light systemd sandbox, because they use the root helper through sudo | 117.57 |
| The Content Security Policy still allows inline styles | 117.74 (partial) |
| Main accepts direct pushes: GitHub does not require the checks to pass or a second person to review first. The checks run after the push | — |
| A high-impact change suggested by AI needs one approval, unless a second approver is switched on (OPTIONAL AI) | 117.66 |
| There has been no independent audit or penetration test. See [what a reviewer should look at first](docs/security/trust/INDEPENDENT_REVIEW_SCOPE.md) | — |

Accepted limitations: Rem0te's HTTP responses are not signed under contract revision 2 (results arrive as signed
events over TLS); two exactly simultaneous duplicate Rem0te proposals can both pass Clientst0r's check on SQLite, with
Rem0te's own check as the backstop; backup archives and AI-gateway-sealed keys are not re-encrypted by key rotation.

---

## Production Security Checklist

### Pre-Deployment (Required)

#### 1. Environment Variables
```bash
# ===== CRITICAL SECRETS =====
# Django secret key (unique per environment, 50+ characters).
# Production refuses to start with the .env.example placeholder, a value shorter
# than 32 characters, or the same value as API_KEY_SECRET.
SECRET_KEY=<generate-with-django-command>

# Encryption master key (for vault passwords, credentials)
APP_MASTER_KEY=<generate-with-secrets-command>

# API key signing secret (MUST differ from SECRET_KEY)
API_KEY_SECRET=<generate-separate-secret>

# Database password (strong, unique)
DB_PASSWORD=<strong-password>

# Anthropic API key (if using AI features)
ANTHROPIC_API_KEY=sk-ant-...

# ===== SECURITY SETTINGS =====
DEBUG=False
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=31536000
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
# Optional. If set, overrides Administration → Security and locks the field there.
REQUIRE_2FA=True
# Content-Security-Policy: enforced by default; True = report only (temporary fallback)
CSP_REPORT_ONLY=False

# Reverse proxies allowed to supply X-Forwarded-For (default: this host).
# Docker Compose with the nginx container: add the container's address.
TRUSTED_PROXY_CIDRS=127.0.0.1/32,::1/128
# STRICT_PROXY_HEADERS=True   # default: ignore forwarded scheme/host from unlisted peers (False = log only)

# ===== ALLOWED HOSTS =====
ALLOWED_HOSTS=clientst0r.example.com,www.clientst0r.example.com
CSRF_TRUSTED_ORIGINS=https://clientst0r.example.com,https://www.clientst0r.example.com

# ===== AI LIMITS =====
AI_MAX_DAILY_REQUESTS_PER_USER=100
AI_MAX_DAILY_REQUESTS_PER_ORG=1000
AI_MAX_DAILY_SPEND_PER_USER=10.00
AI_MAX_DAILY_SPEND_PER_ORG=100.00

# ===== BRUTE FORCE PROTECTION =====
# Optional. Leave unset to manage these in Administration → Security.
# If set, they win and the fields there become read-only.
# AXES_FAILURE_LIMIT=5
# AXES_COOLOFF_TIME=1   # hours
```

#### 2. Generate Secrets
```bash
# SECRET_KEY (Django)
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"

# APP_MASTER_KEY (encryption) — base64 of 32 random bytes
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"

# API_KEY_SECRET (must differ from SECRET_KEY)
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

#### 3. Validate Configuration
```bash
# Django's deployment checks
python manage.py check --deploy

# Confirm APP_MASTER_KEY can encrypt and decrypt
python manage.py shell -c "from vault.encryption import encrypt, decrypt; assert decrypt(encrypt('ok')) == 'ok'; print('APP_MASTER_KEY OK')"
```

#### 4. Run Security Tests
```bash
# Tenant isolation tests (CRITICAL - must pass)
python manage.py test core.tests.test_tenant_isolation -v 2

# All tests must pass before production deployment
```

#### 5. Infrastructure Checklist
- [ ] Reverse proxy (nginx/caddy) terminates SSL
- [ ] Valid SSL certificate (Let's Encrypt or commercial)
- [ ] HTTPS-only (HTTP redirects to HTTPS)
- [ ] Database requires TLS (if remote)
- [ ] Database backups enabled and tested (daily + retention)
- [ ] Firewall rules limit access (SSH, database, application ports only)
- [ ] Fail2ban or similar for SSH brute force protection
- [ ] Log rotation configured (logrotate)
- [ ] Monitoring/alerting configured (Prometheus, Grafana, etc.)

#### 6. Application Checklist

The full list, with checks and ways back: [docs/security/trust/HARDENING.md](docs/security/trust/HARDENING.md). At least:

- [ ] Admin username changed from default
- [ ] All users have 2FA enabled (Administration → Security → Security Settings → Require 2FA, or REQUIRE_2FA=True)
- [ ] Administration → Security → Security Settings reviewed (session, lockout and password-policy values are live)
- [ ] `python manage.py check_secrets_storage` reports nothing unprotected
- [ ] Unnecessary endpoints disabled
- [ ] Rate limits appropriate for traffic patterns
- [ ] If AI is on: the limits of ticket AI and the spending limit in your provider account fit your budget
- [ ] Audit logs reviewed for anomalies

#### 7. HSTS Rollout (Gradual)
```bash
# Week 1: Test with short duration
SECURE_HSTS_SECONDS=300  # 5 minutes

# Week 2: Increase
SECURE_HSTS_SECONDS=86400  # 1 day

# Month 1: Increase
SECURE_HSTS_SECONDS=2592000  # 30 days

# Month 6+: Final (1 year)
SECURE_HSTS_SECONDS=31536000  # 1 year

# Optional: HSTS Preload (IRREVERSIBLE - be 100% sure)
SECURE_HSTS_PRELOAD=True
# Submit to: https://hstspreload.org/
```

### Post-Deployment Validation

#### 1. Security Headers Scan
```bash
# Verify all headers present
curl -I https://your-domain.com

# Online scanner (should score A or A+)
https://securityheaders.com/?q=your-domain.com
```

Expected headers:
- `Strict-Transport-Security: max-age=31536000; includeSubDomains`
- `X-Frame-Options: DENY`
- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: strict-origin-when-cross-origin`
- `Permissions-Policy: geolocation=(), microphone=(), camera=(), ...`

#### 2. SSL/TLS Configuration
```bash
# Test SSL configuration (should be A or A+)
https://www.ssllabs.com/ssltest/analyze.html?d=your-domain.com
```

#### 4. Tenant Isolation Verification
```bash
# Run automated tests
python manage.py test core.tests.test_tenant_isolation -v 2

# Manual verification:
# 1. Create two test organizations
# 2. Create user in each org
# 3. Create data (passwords, assets) for each org
# 4. Login as User A, try to access User B's data via URL manipulation
# 5. Verify 403/404 (never 200 with wrong org's data)
```

#### 5. AI Usage Monitoring

Ticket AI usage and budgets are shown under **Administration → AI**. Check the bill of your AI provider too: documentation
AI, floor plans, receipts and property import are not shown there; their requests are in the audit log.

## Environment Configuration

### Critical Environment Variables

```bash
# ========================================
# DJANGO CORE
# ========================================
SECRET_KEY=<unique-50+-character-string>
DEBUG=False
ALLOWED_HOSTS=clientst0r.example.com
CSRF_TRUSTED_ORIGINS=https://clientst0r.example.com

# ========================================
# DATABASE (MariaDB)
# ========================================
DB_ENGINE=mysql
DB_NAME=clientst0r
DB_USER=clientst0r_user
DB_PASSWORD=<strong-password>
DB_HOST=localhost
DB_PORT=3306

# Optional: Enable TLS for remote database
DB_TLS_ENABLED=True
DB_TLS_CA=/path/to/ca-cert.pem

# ========================================
# ENCRYPTION & SECRETS
# ========================================
# Master key for encrypting vault passwords, credentials, tokens
APP_MASTER_KEY=<unique-key-for-encryption>

# API key signing secret (MUST differ from SECRET_KEY)
API_KEY_SECRET=<unique-key-different-from-SECRET_KEY>

# ========================================
# SECURITY
# ========================================
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=31536000
SECURE_HSTS_PRELOAD=False  # Set to True only after 1+ year of HSTS
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
REQUIRE_2FA=True

# ========================================
# BRUTE FORCE PROTECTION (django-axes)
# ========================================
# Optional overrides of Administration → Security (the field shows "set by environment")
# AXES_FAILURE_LIMIT=5
# AXES_COOLOFF_TIME=1  # hours

# ========================================
# CONTENT-SECURITY-POLICY
# ========================================
CSP_ENABLED=True       # False turns the header off entirely
CSP_REPORT_ONLY=False  # default: enforce; True = report only (fallback)

# ========================================
# KEY ROTATION (only while rotating, or to restore older backups)
# ========================================
# APP_MASTER_KEY_PREVIOUS=<old key>[,<older key>]

# ========================================
# AI (Anthropic)
# ========================================
ANTHROPIC_API_KEY=sk-ant-...
CLAUDE_MODEL=claude-sonnet-4-5-20250929

# Daily request limits of the listed AI pages
AI_MAX_DAILY_REQUESTS_PER_USER=100
AI_MAX_DAILY_REQUESTS_PER_ORG=1000

# ========================================
# PASSWORD BREACH CHECKING (HaveIBeenPwned)
# ========================================
HIBP_ENABLED=True
HIBP_API_KEY=  # Optional, increases rate limit
HIBP_CHECK_ON_SAVE=True
HIBP_BLOCK_BREACHED=False  # Set to True to block breached passwords

# ========================================
# EXTERNAL APIS (Optional)
# ========================================
GOOGLE_MAPS_API_KEY=
MAPBOX_ACCESS_TOKEN=
BING_MAPS_API_KEY=
```

### Development vs Production

```bash
# Development (.env.dev)
DEBUG=True
SECRET_KEY=dev-key-insecure
SECURE_SSL_REDIRECT=False
SECURE_HSTS_SECONDS=0
SESSION_COOKIE_SECURE=False
CSRF_COOKIE_SECURE=False
REQUIRE_2FA=False

# Production (.env.prod)
DEBUG=False
SECRET_KEY=<actual-secret-50+-chars>
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=31536000
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
REQUIRE_2FA=True
```

---

## Tenant Isolation

### Architecture

Clientst0r uses **single-database multi-tenancy** with `organization_id` filtering:

```
┌─────────────────────────────────────────────┐
│           Single Database (MariaDB)         │
├─────────────────────────────────────────────┤
│  Customer records:                          │
│  - organization_id (ForeignKey)             │
│  - Filtered by the application              │
├─────────────────────────────────────────────┤
│  Org 1 Data  │  Org 2 Data  │  Org 3 Data  │
│  (filtered)  │  (filtered)  │  (filtered)  │
└─────────────────────────────────────────────┘
         ↑              ↑              ↑
         │              │              │
    User A         User B         User C
   (Org 1)        (Org 2)        (Org 3)
```

**Key Components:**
1. **`organization` field**: on models that hold customer records. Global articles and settings have none
2. **OrganizationManager**: filters by `organization_id` when the code calls `for_organization()`. It doesn't filter by itself
3. **CurrentOrganizationMiddleware**: Sets organization context from authenticated user
4. **Object-Level Permissions**: views check the customer of the record; the authorization inventory lists the check of each route

### Security Guarantees

**Customer users are refused other customers' records**: passwords, assets, documents, tickets, contacts, audit entries
and API requests. Tests cover each of these. Superusers, and staff whose grants cover several customers, are not limited
this way.

**Customer users are also not allowed to** (v3.17.599–600):
- Open or edit another customer's contracts, invoices, projects, quotes, recurring schedules, purchase records, email-to-ticket configs, canned replies or client account by changing an ID, or create records for another customer by changing the client in a form
- See tickets not marked as visible to the client, internal comments, or internal attachments (staff pages, portal and mobile app)
- Open the global dashboard, edit global document templates, or read the MSP's global knowledge base through the APIs
- Download an uploaded file attached to a record they cannot see

Superusers work across every organization. MSP staff (**User Type** *Staff*) reach only the customers their explicit grants cover (global role inside the client scope, customer memberships, access groups); an account without a grant sees no customer data, and Django's staff flag on its own grants none (v3.17.890). A technician whose client scope resolves to no customer sees nothing until given one.

**Enforced by**:
- Query filtering in the application (the database itself has no such rule)
- View-level permissions (organization check, customer-user scoping)
- Role view permissions (View passwords / documents / assets)
- API-level filtering (DRF permissions)
- A permission-checked view for every `/media/` download
- Automated test suite

**Known gaps**: see [Known Limitations](#known-limitations). Since v3.17.890 a permission on one membership no longer applies at other customers. Financial reports: grant **View financial reports** to MSP staff only. Gaps are tracked in [docs/ROADMAP.md](docs/ROADMAP.md).

### Testing Tenant Isolation

```bash
# Run full test suite
python manage.py test core.tests.test_tenant_isolation -v 2

# Tests include:
# 1. Password isolation (can't query other org's passwords)
# 2. Asset isolation (can't query other org's assets)
# 3. Document isolation
# 4. Audit log isolation
# 5. Cross-tenant API access (403/404 on other org's data)
# 6. Bulk operations respect boundaries
# 7. OrganizationManager filtering
# 8. Foreign key relationships
# 9. API list endpoints isolation
# 10. API detail endpoints isolation
```

### Manual Verification

```python
# Create two organizations
org1 = Organization.objects.create(name='Org 1', slug='org1')
org2 = Organization.objects.create(name='Org 2', slug='org2')

# Create data for each
password1 = Password.objects.create(organization=org1, title='Org1 Secret')
password2 = Password.objects.create(organization=org2, title='Org2 Secret')

# Verify isolation
assert Password.objects.filter(organization=org1).count() == 1
assert Password.objects.filter(organization=org2).count() == 1

# Cross-org query returns empty
assert Password.objects.filter(organization=org1, id=password2.id).count() == 0
```

---

## API Security

### DRF Configuration

#### Production: JSON-Only, No Browsable API

```python
# config/settings.py
REST_FRAMEWORK = {
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ] if not DEBUG else [
        'rest_framework.renderers.JSONRenderer',
        'rest_framework.renderers.BrowsableAPIRenderer',  # Only in dev
    ],
}
```

**Why**: DRF's browsable API has had XSS vulnerabilities (CVE fixed in 3.15.2). Disabling in production reduces attack surface.

### Throttling Configuration

See [Rate limiting and throttling](#rate-limiting--throttling).

### API Key Authentication

```python
# Generate API key for user
from api.models import APIKey

api_key, plaintext = APIKey.create_key(
    organization=organization,
    user=user,
    name='My API Key',
)
print(f'Key: {plaintext}')  # Only shown once; only the HMAC hash is stored

# Use API key
curl -H "Authorization: Bearer cst_live_YOUR_KEY" https://clientst0r.example.com/api/passwords/
```

**Security Notes:**
- API keys hashed with HMAC-SHA256 using `API_KEY_SECRET` (separate from `SECRET_KEY`)
- Keys can be revoked without changing user password
- Every endpoint that accepts a key, including inbound lead capture, goes through the same validation: expiry,
  certificate pinning, network rules, level, deactivated customers and the owner's API access (v3.17.890)
- Read-Only keys are refused on every write request; an unknown level or scope is refused
- Rate-limited via DRF throttles
- Audit logged; write requests are refused (503) when their audit entry cannot be written

---

## AI Endpoint Protection

What is in place, and for which features:

| Control | Applies to |
|---|---|
| Master switch, off at first | All AI features |
| Customer policy: excluded, local models only, sharing rules | Features that work for a named customer |
| Requests a minute per user | AI features a person starts |
| Tokens a day per customer and per user | Suggested replies, actions, triage and handoff wording; documentation AI, floor plans, receipts and property import |
| Budget per customer | Other ticket AI, service insights, summaries and assessments |
| 100 requests a day per user, 1000 per customer (`AI_MAX_DAILY_REQUESTS_PER_USER`, `AI_MAX_DAILY_REQUESTS_PER_ORG`) | AI features a person starts |
| Record of each request | Ticket AI: its run history; documentation AI, floor plans, receipts and property import: an audit entry without the text |
| Pattern redaction, or refusal of text with a credential | Ticket AI; documentation AI |

**Set a spending limit in your AI provider account as well.** Details: [AI data flows](docs/security/trust/AI_DATA_FLOWS.md).

---

## Secrets Management

### Encryption Architecture

```
APP_MASTER_KEY (environment, base64 of 32 bytes)
  [+ APP_MASTER_KEY_PREVIOUS: older keys, decrypt only]
    │
    ├── HKDF-SHA256 (per purpose) ──► AES-256-GCM + associated data
    │       vault passwords, TOTP secrets, personal vault (bound to customer and kind of value)
    │
    ├── HKDF-SHA256 ("field secrets") ──► AES-256-GCM, bound to "<app>.<Model>.<field>"
    │       stored as enc2$…: integration credentials, SMTP / SMS / LDAP passwords,
    │       secure notes, API keys and client secrets, webhook secrets and headers, …
    │
    └── AES-256-GCM in segments (key derived from the master key)
            encrypted backup archives (older ones: Fernet)

API_KEY_SECRET ──► HMAC-SHA256 hashes (never reversible)
        REST API keys, browser-extension tokens, inbound webhook tokens
```

Older values written in earlier formats are still decrypted, and the v3.17.607 update
converted existing plaintext and older-format values in place.

### What Gets Encrypted

- ✅ Vault passwords and TOTP secrets (`vault.Password`) — AES-256-GCM with per-purpose keys
- ✅ Personal vault entries — same, bound to the owning user. Encrypted with the server's master key, not a per-user key
- ✅ PSA, RMM, accounting, distributor and network-controller connection credentials, including OAuth tokens
- ✅ SMTP password, SMS provider token, email-to-ticket mailbox passwords
- ✅ LDAP bind password, Azure AD client secret
- ✅ Warranty and security-scanner API keys, security-vendor and SIEM credentials, partner secrets, license keys, push-notification secrets, import API keys
- ✅ Webhook signing secrets and custom header values
- ✅ Hashed, not encrypted: REST API keys (only a prefix in plaintext), browser-extension tokens, inbound webhook tokens. Installed extensions and webhook URLs already configured at vendors kept working through the conversion
- ✅ Hashed (v3.17.612): mobile app sign-in tokens (one per device, revocable), secure-note links, satisfaction-survey links, 2FA backup codes
- ✅ Encrypted and looked up by hash (v3.17.612): status-page, wallboard and quote-signing links, which staff re-share
- ✅ 2FA authenticator seeds (v3.17.612). Existing authenticator apps, mobile sign-ins and links already sent kept working through the conversion

Run `python manage.py check_secrets_storage` to confirm nothing is stored unprotected. It
prints table, column and primary key only — never values — and exits non-zero on any finding
(`--strict` also fails on accepted exceptions; `--schema-only` skips the data scan, so it
works in CI on an empty database).

### Key Generation

```bash
# Generate a new master key (base64 of 32 random bytes)
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"

# Set it in .env (native) or the compose .env file (Docker)
APP_MASTER_KEY=<the generated value>
```

Back the key up somewhere other than the server. Without it, encrypted data in the database
and in backups cannot be recovered.

### Key Rotation

`python manage.py rotate_encryption_key` re-encrypts every value encrypted under the master key with a new
key in one transaction. Each value is decrypted with the old key(s), encrypted with the new
key and decrypted again with only the new key before anything is written; any failure rolls
the whole run back and the command exits non-zero. `--dry-run` does the full round trip and
rolls back.

Zero-downtime rotation (recommended):

```bash
# 1. Generate a new key
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"

# 2. In .env: APP_MASTER_KEY=<new>, APP_MASTER_KEY_PREVIOUS=<old>; reload the app.
#    It now writes with the new key and reads with both.

# 3. Re-encrypt everything to APP_MASTER_KEY
python manage.py rotate_encryption_key

# 4. Remove APP_MASTER_KEY_PREVIOUS (or keep it while you may restore older backups) and reload.
```

Offline alternative: stop the app, run
`python manage.py rotate_encryption_key --new-key-file /root/new.key`, then set
`APP_MASTER_KEY` to the new key and start it again.

Not covered by rotation: values under a vault root key, hashed tokens (keyed by `API_KEY_SECRET`, not the master key) and
backup archives already on disk — restore reads those while the old key is listed in
`APP_MASTER_KEY_PREVIOUS`.

If the key may be compromised, rotate it as above and also rotate the credentials stored in
Clientst0r at their source (integration API keys, vault passwords).

### Validation

```bash
python manage.py check --deploy
python manage.py shell -c "from vault.encryption import encrypt, decrypt; assert decrypt(encrypt('ok')) == 'ok'; print('APP_MASTER_KEY OK')"
python manage.py check_secrets_storage
```

### Log Sanitization

```python
from core.secrets_management import sanitize_log_data

# Remove secrets before logging
data = {
    'username': 'admin',
    'password': 'secret123',
    'api_key': 'sk-ant-...',
    'email': 'user@example.com'
}

safe_data = sanitize_log_data(data)
# Result:
# {
#     'username': 'admin',
#     'password': '[REDACTED]',
#     'api_key': '[REDACTED]',
#     'email': 'user@example.com'
# }

logger.info(f'User data: {safe_data}')
```

**Sensitive Keys (Auto-Redacted):**
- password, secret, token, key
- api_key, api_secret, client_secret
- access_token, refresh_token, private_key
- app_master_key, db_password, anthropic_api_key

---

## Security Headers

### HSTS (HTTP Strict Transport Security)

**Purpose**: Force HTTPS for all connections

**Configuration:**
```python
SECURE_HSTS_SECONDS=31536000  # 1 year (production)
SECURE_HSTS_INCLUDE_SUBDOMAINS=True
SECURE_HSTS_PRELOAD=False  # Optional, irreversible
```

**Response Header:**
```
Strict-Transport-Security: max-age=31536000; includeSubDomains
```

**Rollout Plan:**
```bash
# Week 1: Test
SECURE_HSTS_SECONDS=300  # 5 minutes

# Week 2
SECURE_HSTS_SECONDS=86400  # 1 day

# Month 1
SECURE_HSTS_SECONDS=2592000  # 30 days

# Month 6+: Production
SECURE_HSTS_SECONDS=31536000  # 1 year
```

**HSTS Preload (Optional, Advanced):**
- **Irreversible**: Once in preload list, can't be removed for months
- **Requirements**: 1+ year max-age, includeSubDomains, preload directive
- **Submit**: https://hstspreload.org/
- **Only enable if 100% sure HTTPS will work forever**

### CSP (Content Security Policy)

**Purpose**: Prevent XSS, clickjacking, code injection

Since v3.17.610 a Content-Security-Policy is sent on every HTML page by
`core.csp_middleware.ContentSecurityPolicyMiddleware`, with a per-request nonce on inline
`<script>` blocks (templates use `nonce="{{ csp_nonce }}"`).

**Enforcement:** since v3.17.890 the policy is **enforced** by default. Violations are reported to
`CSP_REPORT_URI` (default `/csp-report/`, rate limited) and logged to the `security.csp` logger. If a
page misbehaves after an update, switch to report-only (`Content-Security-Policy-Report-Only`)
temporarily and report the page:

```bash
# .env
CSP_REPORT_ONLY=True    # report only (default False = enforce)
CSP_ENABLED=False       # emergency switch: send no CSP header at all
CSP_REPORT_URI=         # empty = no report directive
```

**Policy** (`CSP_POLICY` in `config/settings.py`, summarised):

```
default-src 'self'
script-src 'self' 'nonce-…'
script-src-attr 'none'               # no inline event handlers (v3.17.614)
style-src 'self' 'unsafe-inline'     # style-src-elem needs the nonce
img-src 'self' data: blob: + map tile hosts + CSP_IMG_SRC_EXTRA
connect-src 'self' https://api.pwnedpasswords.com https://embed.diagrams.net
frame-src 'self' https://embed.diagrams.net
object-src 'none'; base-uri 'self'; form-action 'self'
frame-ancestors 'none'               # 'self' on views that allow same-site framing
```

Inline `<script>` blocks need the nonce, and inline event handlers (`onclick=` and the like)
are blocked: since v3.17.614 pages wire events through `static/js/csp-events.js` instead.
Inline styles are still allowed. The in-app PDF preview, which allows same-site framing,
gets `frame-ancestors 'self'`.

### Permissions-Policy (formerly Feature-Policy)

**Purpose**: Disable unnecessary browser features

**Configuration:**
```python
PERMISSIONS_POLICY = {
    'geolocation': [],      # Disable geolocation
    'microphone': [],       # Disable microphone
    'camera': [],           # Disable camera
    'payment': [],          # Disable payment API
    'usb': [],              # Disable USB access
    'interest-cohort': [],  # Disable FLoC (privacy)
}
```

**Response Header:**
```
Permissions-Policy: geolocation=(), microphone=(), camera=(), payment=(), usb=(), interest-cohort=()
```

**If You Need Features:**
```python
PERMISSIONS_POLICY = {
    'geolocation': ['self'],  # Allow geolocation on same origin
    'camera': ['self', 'https://trusted-video-site.com'],  # Allow camera
}
```

### Referrer-Policy

**Purpose**: Control what URL information is leaked in Referer header

**Configuration:**
```python
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
```

**Options:**
- `no-referrer`: Never send referrer
- `same-origin`: Send only for same-origin requests
- `strict-origin`: Send only origin (no path) for HTTPS → HTTPS
- `strict-origin-when-cross-origin`: Full URL for same-origin, origin only for cross-origin (RECOMMENDED)

### X-Frame-Options

**Purpose**: Prevent clickjacking

**Configuration:**
```python
X_FRAME_OPTIONS = 'DENY'
```

**Options:**
- `DENY`: Cannot be framed (recommended)
- `SAMEORIGIN`: Can only be framed by same origin
- `ALLOW-FROM uri`: Can be framed by specific URI (deprecated, use CSP frame-ancestors)

### X-Content-Type-Options

**Purpose**: Prevent MIME sniffing

**Configuration:**
```python
SECURE_CONTENT_TYPE_NOSNIFF = True
```

**Response Header:**
```
X-Content-Type-Options: nosniff
```

---

## Rate Limiting & Throttling

### API limits

| Limit | Applies to |
|---|---|
| 50 an hour per address | API requests without sign-in |
| 1000 an hour per user | Signed-in API requests |
| The limit set on the key | That API key |
| 30 vault reveals an hour per user | Web, browser extension, REST API and customer portal together; the mobile API has its own 30 |

Web sign-in is limited by the lockout below, and password-reset forms have their own limits. `config/settings.py` also
names rates for `login`, `password_reset`, `token` and AI; don't rely on them for a page without checking that it uses them.

### Brute Force Protection (django-axes)

The failed-login limit (default 5) and lockout duration (default 30 minutes) are set in
**Administration → Security → Security Settings**. `AXES_FAILURE_LIMIT` and `AXES_COOLOFF_TIME` (hours), if set in the
environment, override them and lock the fields.

```python
# config/settings.py
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
```

**How It Works:**
- Tracks failed login attempts per username + IP combo (LDAP users included); the IP is the real client address behind the proxies in `TRUSTED_PROXY_CIDRS` (v3.17.890)
- Locks that username and address pair for the lockout duration after the failure limit; the account still works from another address
- Resets counter on successful login
- Stored in database (persistent across restarts)

**View Locked Accounts:**
```python
# Django admin → Axes → Access attempts
# Or command line:
python manage.py axes_reset  # Clear all locks
python manage.py axes_reset_username <name>  # Clear one user
```

---

## Authentication & Authorization

### Password Requirements

**Configuration:**
```python
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 12}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]
```

**Requirements:**
- ✅ Minimum length — 12 by default, set in Administration → Security → Security Settings (`PASSWORD_MIN_LENGTH` overrides)
- ✅ Special-character rule — Administration → Security → Security Settings (`PASSWORD_REQUIRE_SPECIAL` overrides)
- ✅ Not similar to username/email/first name/last name
- ✅ Not in common password list (10,000+ passwords)
- ✅ Not entirely numeric
- ✅ Argon2 hashing (OWASP recommended)

### 2FA (Two-Factor Authentication)

**Configuration:**
**Require 2FA** is set in Administration → Security → Security Settings (on by default). The `REQUIRE_2FA` environment
variable, if set, overrides it and locks the field. LDAP users follow the same rule.

```python
TWO_FACTOR_PATCH_ADMIN = False
LOGIN_URL = 'two_factor:login'
```

**Setup Process:**
1. User scans QR code with authenticator app (Google Authenticator, Authy, etc.)
2. Enters 6-digit code to verify
3. Backup codes generated (10 single-use codes)
4. The second factor is asked at each web sign-in, unless single sign-on counts as one

**Lost authenticator:** an administrator resets the second factor on the user page. The user sets it up again at the next
sign-in.

### API Keys

**Features:**
- Separate from user passwords
- Can be revoked without changing password
- Stop working when the owning user is deactivated, or when a customer user no longer belongs to the key's organization
- Optional expiry date; delete keys you no longer use
- Rate-limited via DRF throttles
- Audit logged; creation, rotation, changes, switching on/off and deletion are recorded before they happen
- A key switched off by an administrator or offboarding can be switched back on only by a key administrator; a rotated key can never be switched back on
- Named (e.g., "Mobile App", "CI/CD")
- Created from the web UI at `/api/keys/`

**Generate:**
```python
from api.models import APIKey

api_key, plaintext = APIKey.create_key(
    organization=organization,
    user=user,
    name='My App',
)
print(f'Key: {plaintext}')  # Only shown once, hash stored
```

**Use:**
```bash
curl -H "Authorization: Bearer cst_live_YOUR_KEY" \
    https://clientst0r.example.com/api/passwords/
```

**Revoke:**
```python
api_key.delete()  # Or mark inactive
```

### SSO (Azure AD)

**Configuration:**
Set in the application under **Administration**, not in Django admin:

```python
AZURE_AD_TENANT_ID=<your-tenant-id>
AZURE_AD_CLIENT_ID=<your-client-id>
AZURE_AD_CLIENT_SECRET=<your-client-secret>
AZURE_AD_REDIRECT_URI=https://clientst0r.example.com/accounts/azure/callback/
AZURE_AD_AUTO_CREATE_USERS=True  # Auto-create on first login
```

**Flow:**
1. User clicks "Login with Microsoft"
2. Redirects to Azure AD
3. User authenticates with Microsoft
4. Callback to Clientst0r with OAuth code
5. Exchange code for access token
6. Fetch user info from Microsoft Graph API
7. Create/update user in Clientst0r
8. Log in user

**Security:**
- OAuth 2.0 / OpenID Connect
- Microsoft passwords are not stored in Clientst0r (an account can still have a local password)
- Updates user info on each login
- Audit logged

### LDAP / Active Directory

Since v3.17.608, configured at **Administration → Users & Access → Directory Services** (`/core/settings/directory/`). Off
until enabled, and it won't switch on with missing or invalid settings.

- Requires the optional packages `django-auth-ldap` and `python-ldap`
  (`pip install --require-hashes -r requirements-lock.txt -r requirements-optional-lock.txt`, hash-locked; `python-ldap` needs the system packages
  listed in requirements-optional.txt). The settings page says if they're missing.
- Several servers; LDAPS or StartTLS with certificate checking (on by default, optional CA
  file).
- User search with attribute mapping; a required group (nested Active Directory groups
  included); an optional MSP staff group that decides at each sign-in whether a user is
  Staff or a customer user.
- **Test connection** checks the bind and an optional user lookup without saving anything or
  showing secrets. The bind password is stored encrypted.
- Local accounts keep working, and local accounts, including a local superuser, do not depend on the directory. LDAP users get the same 2FA rules and lockout as local users. LDAP never makes anyone
  a superuser and never takes over an existing local account with the same username.

---

## Monitoring & Auditing

### Audit Logging

**What Gets Logged:**

Entries come from two sources: explicit audit events, and a request log that records every
POST/PUT/DELETE and detail-page view of signed-in browser users (method, path, status, redacted form fields). Items
below may be covered by either. Most changes are stored without before/after values.

- ✅ Login/logout (success and failure)
- ✅ Password changes
- ✅ 2FA setup/changes
- ✅ API key operations (create, revoke)
- ✅ Data exports
- ✅ Permission changes
- ✅ User creation/deletion
- ✅ Organization changes
- ✅ Refused requests to record pages
- ✅ Ticket AI requests
- ✅ Configuration changes

**Durable audit (v3.17.890):** sensitive API operations and vault disclosures write their entry first and are
refused when it cannot be written; see [Durable audit before disclosure](#durable-audit-before-disclosure).
Secrets are masked in every new entry, and each entry written during a request carries a correlation id
(`X-Request-ID`). Entries stay unchanged when their customer or user is deleted.

**Audit Log Model:**
```python
class AuditLog(models.Model):
    # Who
    user = ForeignKey(User)
    username = CharField(max_length=150)  # Preserved even if user deleted

    # What
    action = CharField(max_length=50)  # create, read, update, delete, login, etc.
    object_type = CharField(max_length=100)
    object_id = PositiveIntegerField()
    description = TextField()

    # Where
    organization = ForeignKey(Organization)
    ip_address = GenericIPAddressField()
    user_agent = TextField()
    path = CharField(max_length=500)

    # When
    timestamp = DateTimeField(auto_now_add=True)

    # Additional
    extra_data = JSONField()
    success = BooleanField(default=True)
```

**Query Audit Logs:**
```python
# Failed login attempts
AuditLog.objects.filter(action='login_failed')

# Recent password changes
AuditLog.objects.filter(action='update', object_type='password').order_by('-timestamp')[:10]

# User activity
AuditLog.objects.filter(user=user).order_by('-timestamp')[:100]

# Organization activity
AuditLog.objects.filter(organization=org).order_by('-timestamp')
```

### Snyk Vulnerability Scanning

**Configuration:**
```python
# Administration → Security → Scan Configuration (/core/settings/snyk/)
SNYK_API_TOKEN=<your-snyk-token>  # Optional for enhanced features
SNYK_ENABLED=True
SNYK_SCAN_SCHEDULE='daily'  # Options: daily, weekly, monthly
SNYK_AUTO_FIX=False  # Enable automated dependency updates
SNYK_SEVERITY_THRESHOLD='low'  # Alert on: critical, high, medium, low
```

**What Gets Scanned:**
- **Python Dependencies** - All packages in requirements.txt and installed packages
- **JavaScript Dependencies** - package.json, package-lock.json, node_modules
- **Docker Images** - Container security scanning (if using Docker deployment)
- **Infrastructure as Code** - Kubernetes/Terraform configs (if present)
- **License Compliance** - Check for problematic licenses

**Scan Process:**
1. **Automatic Scans** - Runs on configured schedule via systemd timer
2. **Manual Scans** - One-click from Administration → Security → Scan Configuration → Run Scan
3. **GitHub Integration** - Automatic scans on pull requests (if GitHub Actions enabled)
4. **Result Processing**:
   - Parses JSON output from Snyk CLI
   - Categorizes by severity (critical, high, medium, low)
   - Stores in database with timestamp
   - Tracks trends and changes over time
   - Generates remediation recommendations

**Web UI Dashboard (Administration → Security → Vulnerability Scans, `/core/settings/snyk/scans/`):**
- **Total Vulnerability Count** - Current known vulnerabilities
- **Severity Breakdown** - Critical, high, medium, low counts with color coding
- **Trend Analysis** - Graph showing vulnerability trends (improving/worsening)
- **Recent Scan History** - List of recent scans with timestamps and results
- **Detailed Findings** - Package name, current version, vulnerable version, fixed version
- **Remediation Advice** - Specific upgrade commands and breaking change warnings
- **Severity Filters** - Filter view by severity level
- **Export Options** - Download scan results as JSON/CSV

**Features:**
- **Zero-Config Mode** - Works without API token (limited features)
- **Enhanced Mode** - With API token: deeper scans, more context, automated fixes
- **Email Alerts** - Notify admins when critical vulnerabilities found
- **Threshold Alerts** - Only alert on specified severity levels
- **Ignore List** - Mark specific vulnerabilities as accepted risk
- **Scheduled Reports** - Weekly/monthly summary emails

**Run Scan:**
```bash
# Manual scan via CLI
python manage.py run_snyk_scan

# With options
python manage.py run_snyk_scan --severity-threshold high --json

# Or via Web UI
# Administration → Security → Scan Configuration → Run Scan Now button (/core/settings/snyk/)
```

**Apply fix (v3.17.890):** the "Apply fix" buttons install only a fix version that a recent Snyk scan reported,
and only as an upgrade of a package that is already installed.

**Integration with CI/CD:**
- GitHub Actions workflow included (`.github/workflows/snyk.yml`)
- Automatic scans on push to main branch
- PR checks for new vulnerabilities
- Fail build on critical vulnerabilities (configurable)

### Log Files

```
/var/log/itdocs/
├── django.log              # Application logs
├── vault.log               # Password vault log: entry IDs and error types (0640, sensitive)
├── gunicorn-access.log     # HTTP access logs
├── gunicorn-error.log      # HTTP error logs
└── audit.log               # Security audit trail (if separate)
```

**Log Rotation:**
```bash
# /etc/logrotate.d/clientst0r
/var/log/itdocs/*.log {
    daily
    rotate 30
    compress
    delaycompress
    notifempty
    create 0640 www-data www-data
    sharedscripts
    postrotate
        systemctl reload clientst0r-gunicorn
    endscript
}
```

In `create`, name the account the application runs as. Keep the log directory closed to other local accounts (`chmod 750 /var/log/itdocs`). The application creates
`vault.log` as 0640 and removes wider permissions from an existing one when it starts.

**Authenticator seeds in old vault logs.** v3.4.6 to v3.17.606 wrote authenticator (TOTP) seeds to `vault.log`: the
whole seed for entries imported from Bitwarden before v3.4.3, the first and last four characters for the others.
Updating stops this but does not clean files that already exist. If the install ever ran one of those versions:

```bash
python manage.py vault_scrub_logs           # counts affected lines and lists the entry IDs; changes nothing
python manage.py vault_scrub_logs --apply   # overwrites the seeds in *.log and rotated copies, .gz included
```

Run it as the account the application runs as. Then replace the authenticator seed, at the service it belongs to, for
every entry listed as "whole seed was logged", and consider it for the others. The same lines went to the console, so
also remove old entries from the system journal (`journalctl --vacuum-time=...`) or container logs, from any log
collector, and from backups that include the log directory. `--path` checks an exported file or another directory.

---

## Incident Response

### Detection

**Monitor For:**
- Spike in failed login attempts (check Axes logs)
- Unusual API usage patterns (check audit logs)
- AI usage spikes (check the bill of your provider)
- Refused requests to record pages (audit log)
- Snyk critical vulnerabilities
- Unusual IP addresses in audit logs

**Tools:**
- Django admin → Audit Logs
- Django admin → Axes → Access Attempts
- Security Dashboard → Vulnerability Scans
- Grep logs: `grep "FAILED LOGIN" /var/log/itdocs/django.log`

### Containment

**If Compromised:**

1. **Disable Affected Accounts:**
```python
user.is_active = False
user.save()
```

2. **Block Attacker IPs:**
```bash
# Firewall
iptables -A INPUT -s <attacker-ip> -j DROP

# Or fail2ban
fail2ban-client set clientst0r banip <attacker-ip>
```

3. **Revoke API Keys:**
```python
APIKey.objects.filter(user=compromised_user).delete()
```

4. **Change Passwords:**
```python
# Force password reset
user.set_unusable_password()
user.save()

# Email user with reset link
```

5. **Reset the second factor (if compromised):** on the user page

### Eradication

1. **Patch Vulnerabilities:**
```bash
# Check Snyk dashboard for recommendations
pip install --upgrade <vulnerable-package>

# Or apply Snyk automated PR
git pull origin snyk-fix-<vuln-id>
```

2. **Rotate Secrets:**
```bash
# Rotate the affected credentials at their source and re-enter them,
# revoke API keys and browser-extension tokens, and reset user passwords.
# If APP_MASTER_KEY may be exposed, rotate it (see Key Rotation):
python manage.py rotate_encryption_key
```

3. **Reset 2FA:** on the page of each affected user

4. **Review Audit Logs:**
```python
# Check for data exfiltration
AuditLog.objects.filter(
    action='export',
    timestamp__gte=incident_start_time
)
```

### Recovery

1. **Restore from Backup (if data corruption):**
Follow [docs/BACKUP_AND_RESTORE.md](docs/BACKUP_AND_RESTORE.md). Restore to a separate server first: a restore replaces
the data.

2. **Re-enable Accounts:**
```python
user.is_active = True
user.save()
```

3. **Verify Tenant Isolation:**
```bash
python manage.py test core.tests.test_tenant_isolation -v 2
```

### Lessons Learned

**Document:**
- What happened?
- When did it happen?
- How was it detected?
- What was compromised?
- How was it contained?
- What was the root cause?
- How can we prevent this in the future?

**Update:**
- Security procedures
- Monitoring/alerting rules
- Rate limits (if abuse)
- AI spend caps (if cost abuse)
- Firewall rules
- Access controls

---

## Phase 2: Advanced Security

### Next Steps for Enterprise Hardening

See separate section below for copy/paste implementation guide.

**Includes:**
1. MariaDB hardening (TLS, least-privilege, backups)
2. Gunicorn configuration review
3. Build security (Semgrep, Gitleaks, SBOM)
4. GitHub Actions pinning
5. Supply chain security

---

## Resources

- [OWASP Top 10](https://owasp.org/www-project-top-ten/)
- [Django Security](https://docs.djangoproject.com/en/5.0/topics/security/)
- [DRF Authentication](https://www.django-rest-framework.org/api-guide/authentication/)
- [CSP Reference](https://developer.mozilla.org/en-US/docs/Web/HTTP/CSP)
- [HSTS Preload](https://hstspreload.org/)
- [Security Headers](https://securityheaders.com/)
- [SSL Labs](https://www.ssllabs.com/ssltest/)

---

**Last reviewed:** access, vault, AI and limitations 2026-12-29 (v3.17.930); other sections 2026-12-15 (v3.17.906)
**Applies to:** the current 3.17.x line
**Maintainer:** Clientst0r Security Team

---

## Implemented Controls

This list repeated the sections above and has been merged into them: [API security](#api-security),
[security headers](#security-headers), [tenant isolation](#tenant-isolation), [secrets management](#secrets-management)
and [AI](#ai-endpoint-protection).

---

## Operational Runbook

### Secrets
- Validate: `python manage.py check --deploy`, plus the encrypt/decrypt check under [Validation](#validation)
- Generate key: `python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"`
- Rotate: `python manage.py rotate_encryption_key` — see [Key Rotation](#key-rotation)
- Audit: `python manage.py check_secrets_storage`

### Tenant Boundary Verification
- Run isolation tests: `python manage.py test core.tests.test_tenant_isolation -v 2`

### Header Verification
- Validate response headers after deployment. CSP is enforced by default; watch the `security.csp` log for violations (`CSP_REPORT_ONLY=True` reports only, as a temporary fallback)

---

## Dependency advisories

Floors for indirect dependencies live at the end of `requirements.txt`. The update process (Settings → Updates →
Install, `deploy/update_instructions.sh`) runs `pip install -r requirements.txt` without `--upgrade`, so a raised floor
is what makes existing installations upgrade a package; the upgrade preflight dry-runs the same install first. Fresh
installs (`install.sh`, `scripts/bootstrap_ubuntu.sh`, the Docker image) resolve to the newest allowed release.

### 2026-11 — pyasn1 0.6.5 and oauthlib 4.0.1

| Advisory | Package | Fixed in | Introduced by | Exposure in Clientst0r |
|---|---|---|---|---|
| CVE-2026-119194 / GHSA-fm9c-5rcf-2q5p | pyasn1 | 0.6.5 | python-ldap (optional LDAP/AD), pyasn1-modules | low |
| CVE-2026-119195 / GHSA-9m75-vc3g-4x39 | pyasn1 | 0.6.5 | same | low |
| CVE-2026-119196 / GHSA-2qm8-x737-gmw5 | pyasn1 | 0.6.5 | same | low |
| CVE-2026-119197 / GHSA-mm57-4v3p-rchx | pyasn1 | 0.6.5 | same | low |
| CVE-2026-49272 / GHSA-3jp2-3mrg-2vxc | oauthlib | 4.0.1 | requests-oauthlib | none found |

- **pyasn1 (BER/DER decoding denial of service).** Clientst0r's own code never imports pyasn1. It is reached only
  through python-ldap, which decodes LDAP response controls (for example paged results) from the directory server an
  administrator configured for LDAP/Active Directory sign-in. Users and visitors cannot send ASN.1 to it; a malicious
  or impersonated directory server could. Use `ldaps://` or StartTLS with certificate checks. pyasn1-modules also
  arrives through google-auth when the Google API client is installed by hand; it is not in Clientst0r's requirements.
- **oauthlib (device authorization endpoint).** The fix is on the OAuth provider side. Clientst0r does not import
  oauthlib or requests-oauthlib in its code and implements no OAuth device authorization grant and no oauthlib-based
  provider. It is an OAuth/OIDC *client* only: Microsoft Entra sign-in uses msal, OIDC sign-in, Microsoft 365, Xero,
  QuickBooks Online, Halo, Pax8 and Ingram use their own `requests` calls (authorization code, refresh token, client
  credentials). The Agit8or Connect token endpoint accepts only `client_credentials` with `private_key_jwt` and does
  not use oauthlib.
- **Remediation.** Floors raised to `pyasn1>=0.6.5` and `oauthlib>=4.0.1`. Verified with `pip check` and `pip-audit`
  on a fresh install and on an upgrade of the current package set; rolling an update back does not downgrade them.
- **paramiko, PYSEC-2026-2858 / CVE-2026-44405** (RSA keys may sign with SHA-1). Fixed in v3.17.803 by moving to
  paramiko 5.1, which no longer accepts SHA-1 `ssh-rsa` signatures. The per-device "allow legacy SHA-1" switch on
  network devices and on the SFTP off-host backup destination was removed with it. paramiko is used only for outbound
  SSH to hosts an administrator adds: network-device configuration collection and SFTP off-host backups (both with
  host-key approval). Clientst0r runs no SSH server.

---

## Phase 2 Roadmap (Configuration Committed, Requires Activation)

### CI Security Pipeline
- ✅ Semgrep (SAST with OWASP Top 10 + Python rules); ⏳ wider rule sets (117.58)
- ✅ Gitleaks and TruffleHog (secrets, full history)
- ✅ CodeQL (Python, JavaScript/TypeScript, Actions) with a weekly coverage check
- ✅ Bandit, Ruff security rules, OSV-Scanner, Trivy (filesystem and image)
- ✅ SBOM generation (CycloneDX format)
- ✅ pip-audit (PyPI vulnerability checks)
- ✅ Scanner outcome gate and exceptions register with expiry (v3.17.890)

### Supply Chain Hardening
- ✅ Manual dependency management (pip-audit + pip list --outdated)
- ✅ Pre-commit hooks (Ruff + Bandit + Gitleaks)
- ✅ GitHub Actions pinned to commit SHAs (enforced by a test); read-only workflow permissions by default
- ✅ Hash-locked application installs (117.55) and signed images; ⏳ required signatures on the preview channel (117.56)

### Database Hardening
- ⏳ Least-privilege DB users (requires manual SQL)
- ⏳ TLS to database (if remote, requires CA cert)
- ✅ Encrypted backups (`manage.py backup`); ⏳ scheduled backups and restore tests

### Attack Surface Polish
- ✅ CSP reporting endpoint (`/csp-report/`); enforced by default since v3.17.890; ✅ image sources limited to this server and map tiles; ⏳ no inline styles (117.74)
- ⏳ Per-endpoint request body limits (document, spreadsheet and network-scan imports have size and decompression limits since v3.17.890)
- ⏳ Upload validation (MIME + magic bytes) — done for the files app and ticket attachments; not yet for document bulk upload
- ✅ API key hashing (HMAC-SHA256; only a prefix stored in plaintext)

**Activation:** CI checks run on push; the database items are manual operator steps.

