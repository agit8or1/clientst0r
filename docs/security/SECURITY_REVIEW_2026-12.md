# Security review 2026-12

**Reviewed version:** v3.17.889 (commit `41c1bb4e4`), reviewed 2026-12-10
**Fixes released in:** v3.17.890 (2026-12-11)
**Roadmap:** Phase 117 in [docs/ROADMAP.md](../ROADMAP.md)
**Register:** [FINDINGS_REGISTER.md](FINDINGS_REGISTER.md)

This is the public summary of the review. It lists what was examined, what was found by area and severity class, what
was fixed and what is still open. Reproduction steps, affected request paths and payloads are kept out of this
document on purpose. Where this report and the findings register disagree, the register is authoritative.

## Scope and method

The review was split into eight workstreams, each working on its own branch from the same base and recording its
findings privately with classification, root cause, fix and regression test:

| Workstream | Scope | Roadmap |
|---|---|---|
| Authorization | Global roles, memberships, access groups, client scope, record scope, staff flags, revocation and expiry, administrative lockout | 117.1–117.4 |
| Authorization inventory | Every route, GraphQL field, background task and AI workflow, generated and reviewed for missing customer filters | 117.5–117.7, 117.45–117.49 |
| API keys and audit | Key validation on every endpoint that accepts a key, key lifecycle, audit durability, redaction and integrity | 117.8–117.11 |
| Scans, CI and deployment | Static analysis, dependency and secret scanning, CI workflow permissions, container image, production secrets, temporary files | 117.12–117.16 |
| Rem0te integration | Pairing state, kill switch, mappings, signatures and replay, retries, duplicate proposals, cross-peer compatibility | 117.17–117.18 |
| Vault and AI | Encryption and key handling, credential disclosure, caching, step-up, audit ordering; OPTIONAL AI inputs, outputs and data minimization | 117.19–117.21 |
| Web application | Headers, CSP, cookies, proxies, rate limits, XSS, SSRF, uploads, races; authenticated dynamic scan | 117.22–117.24 |
| Data retention | Customer deletion, integration removal, audit and billing history | 117.75–117.78 |

**Classification.** Each finding was classed as *confirmed* (reproducible from the code path), *theoretical* (defence
in depth, no exploit path found), *not reproducible*, or *accepted limitation*, with a severity class of High, Medium
or Low. A finding is listed as fixed only when a regression test for it exists.

**Static analysis and scanners** (final tree, 2026-12-10):

| Tool | Version |
|---|---|
| CodeQL (Python, JavaScript/TypeScript, GitHub Actions; local run) | 2.27.6 |
| Semgrep (CI rule set, 600 s timeout) | 1.184.0 |
| Bandit | 1.9.4 |
| Ruff security rules (S) | 0.17.7 |
| Trivy (filesystem) | 0.77.0 |
| Gitleaks (all refs, 2,749 commits) | 8.30.1 |
| TruffleHog (full history) | 3.100.1 |
| OSV-Scanner, pip-audit | versions not recorded in the workstream notes |

**Dynamic scan (DAST).** OWASP ZAP 2.17.1 (package checksum verified) on OpenJDK 17.0.21, against two isolated local
deployments on 127.0.0.1: the reviewed version ("before") and the fixed tree ("after"), each on its own copy of the
demo database with `DEBUG` off and the full production middleware and authentication (2FA, lockouts, firewall). All
outbound network connections and process execution from the application were blocked and logged; none succeeded.
Four sessions per deployment, signed in with password and TOTP using scan-only demo accounts:

- anonymous (passive baseline only);
- customer portal user;
- staff technician;
- superuser.

Each authenticated session was spidered, then actively scanned. Reports are kept outside the repository.

**Enforced-CSP browser sweep.** Headless Chromium with the enforced policy over 600 staff pages and 16 portal pages,
recording CSP violations and JavaScript errors.

**Cross-peer tests.** The Clientst0r ↔ Rem0te interoperability suite run locally against Rem0te 0.154.0 (latest
supported) and 0.68.0 (backward-compatibility baseline), before and after the changes.

**Role matrix.** A new security regression suite (`core/tests/security/`) covering every built-in role, two customers
and a subsidiary, on list, detail, search, count, export and write operations over the web UI, REST, GraphQL, the
mobile API and the portal, plus API keys, expired and revoked access, and access removed between two requests.

## Findings summary

Ids are the review's internal ids. Severity class is as assessed for the reviewed version.

### Authorization and customer boundaries

| Id | Area | Severity | Status |
|---|---|---|---|
| AUTHZ-01 | A customer membership's permissions applied at every customer for staff without a global role | High | Fixed (117.1) |
| AUTHZ-02 | Staff without any grant, and Django staff accounts without a staff profile, had implicit reach to every customer | High | Fixed (117.3) |
| AUTHZ-03 | Revocation and expiry | — | Not reproducible; regression tests added. Accepted: navigation links may lag a time-based expiry by up to 30 s (every page re-checks) |
| AUTHZ-04 | Last active superuser could be removed | Medium | Fixed (117.2) |
| AUTHZ-05 | Web pages ignored own/assigned record scope | High (affected accounts only; none on the reference production install) | Fixed for assets, documentation and vault; remaining pages planned (117.4) |
| AUTHZ-06 | Django staff flag counted as MSP staff for API key owners | Low (defence in depth) | Fixed (117.3); internal-content classification planned (117.40) |
| INV R-1 (INV-2, INV C-5–C-9, INV D-1–D-2) | Technician whose scope resolved to no customer treated as working across all customers | High | **Fixed (117.45) — Critical security** |
| INV-1 | Webhook delivery details available below administrator | Medium | Fixed (117.48) |
| INV A-1–A-3 | API and GraphQL reach ignored client scope; knowledge-base rules over the API | Low–Medium | Fixed (117.46, 117.48) |
| INV B-1 | Service-desk customer pickers and contracts ignored client scope | High | Partly fixed (117.48); a billing permission on the contract form awaits an owner decision |
| INV B-3 | Alert routing rules and maintenance windows | Medium | Fixed (117.48) |
| INV B-2, B-4–B-8 | Purchase orders, compliance packs, platform integration rights, RMM mapping list, service catalog, pricing forms | Low–Medium | Planned (117.49); B-4 and B-5: most restrictive default implemented v3.17.NEXT, awaiting owner confirmation |
| INV C-1–C-4, C-11 | Report widgets, document versions, knowledge-base queues and templates | Low–High | Fixed (117.47) |
| INV C-10, C-12, D-3 | Runbook dashboard, service information summary, CRM activities | Low–Medium | Fixed (117.48) |

### API keys and audit

| Id | Area | Severity | Status |
|---|---|---|---|
| AK-01 | Lead capture endpoint skipped API key lifecycle and level checks | High | Fixed (117.8) |
| AK-02 | Revoked or rotated keys could be switched back on by their owner | Medium | Fixed (117.9) |
| AK-03 | API key could use a reveal approval granted to its owner | Medium | Fixed (117.8) |
| AK-04, AK-05 | Multi-customer key reach and record scope for keys | Low–Medium | Fixed (117.8) |
| AK-06, AK-07 | Unknown key metadata; Read-Only write backstop | Low (defence in depth) | Fixed (117.8) |
| C03-01, C03-02 | Audit failures ignored; sensitive API operations audited after the fact | Medium | Fixed for API operations (117.10); remaining web operations planned (117.50) |
| C03-03, C03-04 | Correlation id and username; secrets in audit payloads | Low | Fixed (117.10, 117.11) |

### Vault and OPTIONAL AI

| Id | Area | Severity | Status |
|---|---|---|---|
| V-01 | First-run key setup could replace a configured master key | High (integrity/availability) | Fixed (117.19) |
| V-02 | Secret-bearing responses cacheable | Low–Medium | Fixed (117.20) |
| V-03 | Audit and approval ordering on reveal | Low (theoretical; failed closed in practice) | Fixed (117.20) |
| V-04 | TOTP setup QR did not spend the single-use approval | Low–Medium | Fixed (117.20) |
| V-05 | No step-up option for credential disclosure | Medium (gap) | Fixed: optional per access rule (117.20) |
| V-06, V-07 | Vault import authorization; plaintext in error pages | Low (theoretical) | Fixed (117.20) |
| AI A-01 | Property URL import: AI switch, untrusted content, output validation | Medium | Fixed (117.21) |
| AI A-02, A-03 | Documentation AI ignored customer AI policy; stored vault secrets could reach the provider | Medium | Fixed (117.21) |
| AI A-04 | Suggested workflow lookup unscoped | — | Not reproducible (the action never ran); scoped and repaired (117.21) |
| AI A-05–A-07 | Queued analysis after policy change; endpoint output and Customer 360 facts not redacted | Low–Medium | Fixed (117.21) |
| — | Document import review replaces the document; single approval for high-impact AI actions | — | Fixed: review saved as a draft to accept (117.65); optional second approver, off by default (117.66) |

### Web application

| Id | Area | Severity | Status |
|---|---|---|---|
| WEB-01 | Stored script through editor attributes in document and knowledge-base content | High | **Fixed (117.24) — Critical security** |
| WEB-02 | Snyk remediation could install any version | Medium | Fixed (117.24) |
| WEB-03 | Unescaped values on rack, closet and vehicle pages | Medium | Fixed (117.24) |
| WEB-04 | Anonymous API throttles keyed on a client-chosen header | Medium | Fixed (117.22) |
| WEB-05 | CSP report-only by default | Medium | Fixed: enforced (117.22) |
| WEB-06, WEB-07 | Counters per worker; lockouts keyed on the proxy address | Low–Medium | Fixed (117.22) |
| WEB-08, WEB-09 | Races on read-once links and approval decisions | Low–Medium | Fixed (117.24) |
| WEB-10–WEB-12 | Outbound connections (device SSH, IMAP, Microsoft 365 reports) | Low–Medium | Fixed (117.24) |
| WEB-13 | Upload resource exhaustion | Medium | Fixed (117.24) |
| WEB-14 | Forwarded headers from untrusted peers | Low (theoretical) | Fixed (117.70, v3.17.NEXT): ignored and logged by default; the local proxy and listed proxies are trusted; Docker Compose keeps logging-only until its proxy is listed |
| WEB-15–WEB-18 | Form origins, input validation, malformed filters, CSP nonce on an inclusion tag | Low | Fixed (117.22–117.24) |
| — | Server error text inserted as markup on settings pages; vault reveal approval claim; mobile 2FA tokens per worker; CSP inline styles | Low | Planned (117.71–117.74) |

### Rem0te integration

| Id | Area | Severity | Status |
|---|---|---|---|
| REM-01, REM-02 | Kill switch and switched-off pairing did not stop all traffic | Medium | Fixed (117.18) |
| REM-03 | Ambiguous or customer-less mappings | Low–Medium | Fixed (117.18) |
| REM-04 | Authorization not re-checked on retries and replays | Medium | Fixed (117.18) |
| REM-05 | Duplicate remediation proposals | Low | Fixed; exactly simultaneous requests on SQLite accepted (Rem0te's own check remains) |
| REM-06, REM-08 | Proposed contract bodies; direct mode | — | Not reproducible; regression tests added |
| REM-07 | Rem0te HTTP responses unsigned under contract revision 2 | — | Accepted limitation (results arrive as signed events over TLS) |

### Scans, CI and deployment

| Id | Area | Severity | Status |
|---|---|---|---|
| SCN-01 | A CodeQL job never started (runner acquisition) and nothing noticed | Low (assurance) | Fixed: automatic retry and weekly coverage check (117.12); to be observed in CI |
| SCN-02 | Full-tree Semgrep results ignored; timeouts reported as success | Medium (assurance) | Fixed (117.13) |
| SCN-03 | Placeholder secrets accepted in production | High (affected installs only; none known) | Fixed (117.15) |
| SCN-04 | Workflow permissions broader than needed | Low | Fixed (117.16) |
| SCN-05 | Image published before it was scanned; base not pinned | Low–Medium | Fixed (117.14, 117.16); not verifiable locally |
| SCN-A1 | Integration API key in logs and error text | Medium | Fixed |
| SCN-A2–SCN-A7 | Package remediation limits, temporary files, error text, query escaping, regular expressions, hardening | Low (mostly theoretical) | Fixed |
| — | An old migration ran a host script on every `migrate` | Low | Fixed (117.15) |
| — | Preview update channel unsigned; hash-locked installs; service sandboxing; wider Semgrep rules | — | Planned (117.55–117.58) |

### Data retention

| Id | Area | Severity | Status |
|---|---|---|---|
| DL-1 | Customer deletion removed finalized billing records | Medium–High (data integrity; needs an owner or superuser) | Fixed (117.75) |
| DL-2 | Customer or user deletion changed sealed audit entries | Medium | Fixed (117.75) |
| DL-3 | Vault help text overstated protections | Low | Fixed (117.76) |
| DL-4 | Removing an integration deleted imported customers | Medium | Fixed (117.77) |
| DL-5 | Removing an accounting or RMM connection deleted its audit and push history | Medium | Fixed (117.78) |

### DAST triage

| Alert | Status |
|---|---|
| SQL injection (High, portal ticket forms) | False positive: database lock errors on the single-file scan database under concurrent requests; ORM only |
| CSP policy quality (wildcard image source, inline styles, `report-uri`) | Accepted for now; planned (117.74) |
| CSP header not set (before) | Fixed by enforcement; remaining hits are non-HTML files |
| CSRF cookie without HttpOnly | By design (read by page scripts for CSRF tokens) |
| Missing anti-CSRF token | False positive (a demo dialog form that is never submitted) |
| Application error disclosure | Generic error page only. Causes fixed (malformed filters, vendor edit, analytics events); two functional errors on other pages remain open |
| Private IP, timestamps, comments, ids in URLs | Informational / false positive |

## Verification evidence

- **Regression tests.** The private notes map each fixed finding to a named regression test class, except SCN-05
  (image pipeline, needs a CI run to observe) and some SCN-A7 hardening items. This report does not record a full
  test-suite run; see the release's CI results.
- **Service Intelligence technician flow:** 26 of 26 steps passed in a browser at 1280 px and 390 px on a demo copy
  (`scripts/ux/si_flow_acceptance.py`); Setup Assistant service steps checked at both widths
  (`scripts/ux/setup_acceptance.py`).
- **Vault disclosure:** 24 of 24 browser checks passed on a demo copy (`scripts/ux/vault_disclosure_acceptance.py`).
- **Rem0te cross-peer suite:** 141/141 against Rem0te 0.154.0 and 0.68.0 on the base; with the changes, 141/141
  against 0.154.0, and against 0.68.0 one run of 138/141 (a restart-timing race) followed by 141/141.
- **Enforced CSP sweep:** 600 staff pages with one violation (fixed), 16 portal pages with none; no JavaScript errors.
- **DAST alert types** (High / Medium / Low / Informational):

  | Session | Before | After |
  |---|---|---|
  | Anonymous | 0 / 1 / 1 / 3 | 0 / 2 / 2 / 2 |
  | Portal | 1 / 1 / 2 / 2 | 1 / 2 / 2 / 1 |
  | Technician | 0 / 1 / 4 / 7 | 0 / 2 / 5 / 6 |
  | Superuser | 0 / 2 / 4 / 7 | 0 / 3 / 5 / 6 |

  Counts are alert types, not instances. The remaining High is the SQL injection false positive above. The Medium
  increase after the fixes is the scanner now evaluating the enforced policy's quality.
- **Scanner totals** (final tree):

  | Tool | Result |
  |---|---|
  | Ruff S | 66 blocking results reviewed; each recorded in the exceptions register with a reason; 0 unregistered |
  | Bandit | 77 blocking results reviewed; 0 unregistered |
  | Semgrep | 16 ERROR results reviewed and registered; 0 unregistered, no timeouts |
  | Trivy filesystem | 1 Dockerfile finding (scanner tool image) accepted |
  | OSV-Scanner, pip-audit | Clean |
  | Front-end editor advisory (no fix available; content is sanitised on the server) | Accepted |
  | CodeQL (local) | 197 results before, 164 after fixes; reviewed false positives registered; some high-severity results still to be triaged |
  | Gitleaks | 0 leaks |
  | TruffleHog | 0 verified; 96 unverified candidates, all test vectors, fixtures or placeholders; nothing to rotate |

## Planned follow-ups

| Roadmap | Item |
|---|---|
| 117.4 | Remaining views and web pages move to per-grant reach and record scope |
| 117.40 | Django admin-site flag no longer classifies an account as MSP staff for internal content |
| 117.49 | Remaining authorization inventory items (vault Global View, records without a detected record check, purchase orders, compliance packs, platform integration rights, service catalog, pricing) |
| 117.50 | Remaining sensitive web operations write their audit entry first *(done v3.17.893 / v3.17.NEXT with 117.99)* |
| 117.55 | Hash-locked dependency installs |
| 117.56 | Signed container images; signature verification for preview-channel updates |
| 117.57 | systemd sandboxing for web and worker services |
| 117.58 | Wider Semgrep rule sets blocking after triage |
| 117.65, 117.66 | OPTIONAL AI: draft step for document import review; optional second approver for high-impact actions |
| 117.70 | Ignore forwarded scheme headers from untrusted peers by default *(done v3.17.NEXT)* |
| 117.71 | Server error text shown as text on settings and integration pages |
| 117.72 | Single-use vault reveal approvals claimed atomically |
| 117.73 | Mobile second-factor tokens in the shared cache |
| 117.74 | CSP without inline styles, narrower image sources, `report-to` |

## Owner decisions still open

- Which permission gates the contract form (INV B-1).
- INV B-4 and INV B-5: **decided — confirmed by the owner 2026-12-20** (v3.17.NEXT, 117.49). The most
  restrictive rule that keeps today's legitimate use working was implemented and the owner accepted it as the
  rule; an access group covering every customer keeps counting as a global role for platform rights.
  - **B-4, compliance evidence packs** (and the compliance framework pages that share the gate,
    `compliance.views._user_can_access_pack`): `compliance_evidence` for the **whole customer** — a grant with
    record scope "organization" (`accounts.permission_utils.has_perm_for_org`). MSP staff also need the customer
    in their client scope; customer users also need an Owner or Admin membership at that customer; superusers
    always. Before, any grant holding `compliance_evidence` counted, including one limited to own or assigned
    records, although a pack summarises every user, device and document of the customer. Nobody with an
    organisation-wide grant loses access. Tests: `compliance/tests.py::EvidencePackPermissionTests`,
    `accounts/tests_authz_117_4_pickers.py::EvidencePackRecordScopeTests`. Possible relaxation: let a separate
    "view" permission open a read-only pack.
  - **B-5, platform-level integration rights** (`integrations/ownership.py`): unchanged rule, now confirmed in
    tests and documented as the default — platform-owned connections, their credentials, unassigned data and the
    site/customer mappings need a superuser or an MSP technician whose global role (or an access group covering
    every customer) holds the flag for the level (`integrations_view` / `_sync` / `_configure`) for **every**
    customer; a technician whose flag reaches fewer customers opens only those customers' own connections in
    global view, read and sync only, never a platform one, and never creates, edits or deletes there. Narrowed in
    this release: the customers a customer-owned UniFi / Omada / Grandstream controller's sites can be assigned to
    (picker and save, `integrations.views.network._site_org_targets`) need `integrations_configure` for the whole
    target customer — before, any MSP staff member could assign any sub-customer of the controller's customer and
    the UniFi picker listed every customer. Open question for the owner: whether an access group covering every
    customer should keep counting as a global role for platform rights (today it does; restricting it would
    remove platform access from anyone who has it only through such a group).
- ~~When to switch `STRICT_PROXY_HEADERS` on by default (117.70)~~ — switched on in v3.17.NEXT (2026-12-14), after the
  warnings shipped in v3.17.890; Docker Compose keeps logging-only until its proxy's address is listed.
- Whether OPTIONAL AI document import review gets a draft step (117.65) and whether high-impact AI actions get an
  optional second approver (117.66).
- Whether to bind gunicorn's TCP port to 127.0.0.1 on native installs that do not need it.
- Confirmation of the two items labelled Critical security in the v3.17.890 release notes.
