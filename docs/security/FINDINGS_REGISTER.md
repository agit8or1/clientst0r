# Security findings register

One row per historical security finding, from every security review and audit in this repository, reconciled
against the current code. This register is the place to look up a finding's status; the source documents keep
their original text, with a status note pointing here.

**Reconciled:** 2026-12-09 on `dev/b1-findings` (based on v3.17.887, `e132db1f8`). Every "fixed" row was checked
by reading the code path named in *Evidence*; where a test class is named, it was run on 2026-12-09 (see
[Test run](#test-run-2026-12-09)). A row is never marked fixed on the strength of a changelog entry alone.

## Sources

| Prefix | Source | Scope |
|---|---|---|
| `SR-nn` | [`docs/plans/competitive/SECURITY_REVIEW.md`](../plans/competitive/SECURITY_REVIEW.md) | Phase 0 code audit at v3.17.719/720 and the Clientst0r ↔ Rem0te integration audit; SR-37 from the platform audit ([`CLIENTST0R_AUDIT.md`](../plans/platform-program/CLIENTST0R_AUDIT.md) §G/§L) |
| `QC-nn` | [`docs/plans/quick-connect/AUDIT.md`](../plans/quick-connect/AUDIT.md) §4 | Agit8or Connect / Quick Connect audit, 2026-11-20 |
| `CR-xx` | [`docs/agit8or-connect/SECURITY_REVIEW_2026-12-08.md`](../agit8or-connect/SECURITY_REVIEW_2026-12-08.md) | Independent Quick Connect review, 2026-12-08 (M1–M2, L1–L5, I1–I6) |
| `OCT-n` | [`docs/security-review-2026-10-02.md`](../security-review-2026-10-02.md) | Vault capability and trusted-proxy review, 2026-10-02 |
| `CRIT-688` | `CHANGELOG.md` 3.17.688 and 3.17.726 | The only release labelled *Critical security* |
| `REG-nn`, `DEP-nn` | This reconciliation | Found while reconciling (2026-12-09) |

`CHANGELOG.md` `### Security` sections describe shipped fixes. Each one that answers a review finding is cited in
the *Fixed in* column below rather than listed again. `.github/security-exceptions.toml` holds no accepted
advisories (only its policy header).

Status values: **fixed** (code and, where named, a passing test), **partly fixed** (remaining work listed),
**accepted risk** (a recorded decision, residual stated), **open** (real and not fixed), **not applicable** (not a
finding against this code, or the code path is not active).

## Versions: deployment versus CI

Two different "versions" matter for a security claim. Keep them apart.

- **Deployment version**: what a given server actually runs. Read on 2026-12-09, read-only, on this host: the
  production checkout `/home/administrator` is at `v3.17.887` (`e132db1f8`). Its virtual environment
  `/home/administrator/venv` has **Django 6.0.9**, djangorestframework 3.18.3, cryptography 50.0.2, requests
  2.33.1, urllib3 2.8.0, paramiko 5.1.0, pillow 13.0.0, gunicorn 23.0.0 and **filelock 4.2.4** (`pip freeze`;
  Django and filelock were installed 2026-11-07). Whether the running gunicorn workers have reloaded onto
  3.17.887 was not observed (the owner applies updates from Settings → Updates). This register makes no claim
  about the running process.
- **CI-resolved version**: what `.github/workflows/security.yml` audits. That job builds a fresh environment and
  runs `pip-audit -r requirements.txt -r requirements-graphql.txt -r requirements-optional.txt`, which resolves the
  **newest versions the ranges allow** on the day it runs. For example `Django>=6.0.8,<6.1` resolved to Django
  6.0.11 at the time of this batch, and `filelock>=4.2.1` resolves to the newest 4.x.

**A green CI dependency audit does not prove the deployed environment is clean.** The updater
(`deploy/update_instructions.sh`) runs `pip install -r requirements.txt` without `--upgrade`. A package that
already satisfies its range stays at the installed version, even when a newer release in the same range fixes an
advisory. Only raising the floor in `requirements.txt` (guarded by `core/tests/test_dependency_floors.py`) moves an
existing installation. Observed example: `pip-audit` run against `/home/administrator/venv` on 2026-12-09 reported
**30 advisories in filelock 4.2.4**, all fixed in 4.3.0 (one also in 4.2.12). The same range resolves to a clean
version in CI. See DEP-01. The same audit found no advisory for Django 6.0.9 in its database that day. That is a
statement about the advisory database on that date, not a guarantee.

How to check a deployed environment:

1. In the application: **Administration → Security → Security Dashboard** and the Python package scanner
   (`/core/security/python-scanner/`), which runs `pip-audit` in the application's environment. The application
   version is on the About page and in Settings → Updates.
2. On the server, read-only: `<app>/venv/bin/pip freeze` for exact versions, and
   `<app>/venv/bin/pip-audit --format json` for advisories against what is installed.
3. Compare with the CI result for the same commit. A difference means the deployment needs a floor raise (or a
   one-off upgrade) before it can be called clean.

## Verified improvements to preserve

These controls were verified in the current code. Don't weaken them when nearby code changes.

| Control | Where | Tests (run 2026-12-09) |
|---|---|---|
| Workflow re-entry guard: a rule already on the per-thread chain is skipped when its own action saves the ticket (SR-01) | `psa/workflow_engine.py` `fire()` (`rule.pk in chain` → `workflow_runs.note_reentry`) | `psa/tests/test_workflow_reentrancy.py::WorkflowReentrancyTests` |
| `fire_rule` loop and depth guard (`MAX_CHAIN_DEPTH = 8`, `LoopRefused`) plus save-time graph validation | `psa/workflow_engine.py`, `psa/workflow_graph.py` | `psa/tests/test_workflow_builder.py::WorkflowEngineLoopGuardTests`, `::WorkflowGraphTests` |
| Action budget per top-level ticket event (`MAX_ACTIONS_PER_EVENT = 50`, `BudgetExceeded`) | `psa/workflow_engine.py` | `WorkflowReentrancyTests.test_action_budget_per_event` |
| Storm control across events: per-rule (default 300/h) and per-ticket (default 20/h) firing limits, cut-offs recorded and coalesced (roadmap 91.1/91.9) | `psa/workflow_engine.py` `limit_problem`, `psa/workflow_runs.py` | `psa/tests/test_workflow_limits.py::FiringLimitTests`, `::RuleFormLimitTests` |
| `create_charge` bills once per (rule, ticket); charges above the rule's automatic limit wait for a billing approver (91.4) | `psa/workflow_engine.py`, charge approval views | `WorkflowReentrancyTests`, `psa/tests/test_workflow_limits.py::HeldChargeEngineTests`, `::ChargeApprovalViewTests` |
| Alert storm control: outage hold groups simultaneous "offline" alerts into one parent incident; maintenance suppression; idempotent `(connection, external_id)` claim | `psa/routing/alert_policy.py` | `psa/routing/tests_alerts.py::OutageHoldMaintenanceTests`, `::LegacyAndDedupTests` |
| Security auto-ticket dedup (24 h, same customer/device/title) and 20 tickets/hour/source cap (SR-08) | `security_alerts/adapters/base.py` | `security_alerts/tests_ingest_hardening.py::AutoTicketFloodTests` |

Known gap kept from the inventory (91.1): firing limits are counted from the best-effort run log, so a firing whose
log write fails is not counted.

## Register

### Competitive Phase 0 review (SR)

| ID | Title | Sev. | Status | Evidence (current code · tests) | Remaining work | Fixed in |
|---|---|---|---|---|---|---|
| SR-01 | Workflow rules re-enter through `ticket.save()`; `create_charge` unbounded | High | **fixed** | `psa/workflow_engine.py` `fire()` chain check, `MAX_ACTIONS_PER_EVENT`, firing limits, held charges · `WorkflowReentrancyTests`, `FiringLimitTests`, `HeldChargeEngineTests`, `ChargeApprovalViewTests`, `WorkflowEngineLoopGuardTests` | Inventory gap 91.1 (limits counted from the run log) | v3.17.732; limits and charge approval v3.17.885 |
| SR-02 | PBS provider makes unguarded requests to an operator URL | Med–High | **fixed** | `backup_monitoring/providers/pbs.py` → `providers/_http.py` (`core.safe_http`); staff-only, audited "private network" flag (`backup_monitoring/forms.py`, `views.py`) · `backup_monitoring/tests.py::PBSAddressGuardTests` | — | v3.17.728 |
| SR-03 | Workflow assign/watch actions accept any active user | Medium | **fixed** | `psa/workflow_access.py`, `psa/routing/engine.py` authorization reused at save and fire time · `psa/tests/test_workflow_assignment_scope.py::WorkflowAssignmentScopeTests`, `psa/tests/test_workflow_kb_contracts.py::WorkflowDynamicAssignmentTests`, `psa/tests/test_workflow_rule_scope.py::WorkflowRuleScopeTests` | — | v3.17.727; rule scope v3.17.738 |
| SR-04 | Invoice approval lacks separation of duties and a staff check | Medium | **fixed** | `psa/views.py` `invoice_approve` (MSP staff only; creator refused while another staff member exists; refusal audited) · `psa/tests/test_invoice_permissions.py::InvoiceApprovalSeparationTests` | Single-staff installs may self-approve (audited, by design) | v3.17.724 |
| SR-05 | Bulk document upload performs no file validation | Medium | **fixed** | `docs/upload_check.py` used by `docs/views.py` (type, 50 MB, content vs extension, stored type from name) · `docs/tests_upload_check.py::CheckTests`, `::BulkUploadTests`, `::FormTests`, `docs/tests.py::DocumentFileUploadTests` | — | v3.17.724 |
| SR-06 | Ticket attachments trust declared MIME type and allow SVG | Low–Med | **fixed** | `psa/attachment_rules.py` (extension + magic bytes; SVG downloads) for uploads and `psa_poll_email` · `psa/tests/test_public_hardening.py::AttachmentRuleTests`, `::TicketAttachUploadTests`, `::EmailAttachmentTests` | — | v3.17.725 |
| SR-07 | Audit log has no tamper evidence, retention or export | Medium | **fixed** | `audit/chain.py` HMAC chain, `manage.py audit_chain seal/verify/export`, archive before prune, no admin delete; external append-only copy (`docs/AUDIT_LOG_EXTERNAL_COPY.md`) · `audit/tests_chain.py::ChainTests`, `::RetentionTests`, `::AdminAndWiringTests`, `audit/tests_shipping.py::SyslogTests`, `::HttpsTests`, `core/tests/test_security_catalog.py::AuditCleanupIsRecordedTests` | Residual: someone with the database and `APP_MASTER_KEY` can reseal; the external copy is the control | v3.17.736; external copy Phase 94 (v3.17.807) |
| SR-08 | Security-alert auto-tickets not deduplicated; legacy webhooks accept token-only posts | Medium | **partly fixed** | Dedup and hourly cap in `security_alerts/adapters/base.py`; unsigned connections listed by `security_alerts/overview.py` · `security_alerts/tests_ingest_hardening.py::AutoTicketFloodTests`, `::UnsignedWebhookOverviewTests` | Connections created before v3.17.715 still accept token-only posts until an administrator ticks *require signature*; the proposed dated cut-over is not built → roadmap **51.88** | v3.17.727 |
| SR-09 | Alert re-delivery with the same external id overwrites fields | Low–Med | **fixed** | `security_alerts/ingest.py` (never lowers severity or resets status; attempt audited) · `security_alerts/tests_ingest_hardening.py::RedeliveryTests` | — | v3.17.727 |
| SR-10 | Vendor webhook severity stored unvalidated | Low | **fixed** | `security_alerts/siem.py` bucketing reused by vendor ingest · `security_alerts/tests.py::WebhookSeverityTests` | — | v3.17.724 |
| SR-11 | Public lead form rate-limits on the proxy address | Low–Med | **fixed** | `crm/views.py`, `core/public_throttle.py` use `core.client_ip.get_client_ip` · `psa/tests/test_public_hardening.py::LeadFormRateLimitTests`, `core/tests/test_client_ip.py::ClientIPTests` | — | v3.17.725 |
| SR-12 | Public token endpoints without throttles | Low | **partly fixed** | `@throttled` on `psa:csat_respond` (`psa/views.py`), the security digest unsubscribe, `portal/agreement_views.py` unsubscribe and quote signing · `psa/tests/test_public_hardening.py::CsatThrottleTests` | `network_discovery/views.py` `collector_config` / `collector_results` (key-authenticated, size-capped) have no rate limit; the script `upload` endpoint has one → roadmap **51.87** | v3.17.725, v3.17.737 |
| SR-13 | `asset_api_detail` exempt from CSRF with session auth | Low | **fixed** | `assets/views.py` (no `csrf_exempt`) · `assets/tests.py::AssetApiCsrfTests` | — | v3.17.724 |
| SR-14 | Some staff views skip per-customer restriction checks | Low–Med | **fixed** | `monitoring/views.py` `website_monitor_detail`, `processes/views.py`, `reports/views.py` widgets · `monitoring/tests_global_view_r681.py::WebsiteMonitorCustomerTests`, `core/tests/test_review_wave4.py::StaffScopeTests` | — | v3.17.727 (monitors), v3.17.729 |
| SR-15 | `asset_api_detail` falls back to an unscoped lookup | Low | **fixed** | `assets/views.py` lookup within the user's reach · `core/tests/test_review_wave4.py::StaffScopeTests` | — | v3.17.729 |
| SR-16 | Legacy IT Glue/Hudu importer makes unguarded requests | Low–Med | **fixed** | `imports/services/base.py` guarded session · `core/tests/test_review_wave4.py::LegacyImporterGuardTests` | — | v3.17.729 |
| SR-17 | No routine scheduled backup; keys stored beside data | Medium | **fixed** | `core/offhost_backup/` (encrypted, separate backup key, scheduler task, restore verification); `.env` keys never in the archive · `core/tests/test_offhost_backup.py::CryptoTests`, `::LocalBackupTests`, `::SFTPTests`, `::SchedulerRegistrationTests`, `::RetentionTests`, `::SettingsViewTests` | Key escrow is an operator step (documented) | v3.17.744 |
| SR-18 | Bulk document upload logs POST data | Low | **fixed** | `docs/views.py` logs user and count only · `core/tests/test_review_wave4.py::StaffScopeTests` (`test_bulk_upload_logs_no_form_values_or_file_names`) | — | v3.17.729 |
| SR-19 | Credentialed CORS for localhost origins on every path | Low | **fixed** | `config/settings.py` (CORS limited to `/api/`, localhost origins only under DEBUG) · `core/tests/test_review_wave4.py::CorsSettingsTests` | — | v3.17.729 |
| SR-20 | Dead GraphQL URL module with `csrf_exempt` | Info | **fixed** | `api/urls_graphql.py` deleted · `api/tests_security_hardening.py::DeadGraphQLModuleTests` | — | v3.17.737 |
| SR-21 | Interim R2 policy accepts unknown fields from a peer declaring revision > 2 | Low–Med | **accepted risk** | `integrations/rem0te/schema.py` (`lenient=True` only for a newer declared revision; unknown fields never acted on) | Settle R2 with Rem0te, then validate revision 3+ strictly → roadmap 63.16 (conditional on Rem0te) | — |
| SR-22 | Rem0te business pin is trust-on-first-use | Low | **accepted risk** | `integrations/rem0te/pairing.py` (first good check pins `business_id`; a later mismatch is refused) | Optional administrator confirmation before pinning; not scheduled (pairing is already authenticated by out-of-band Ed25519 keys) | — |
| SR-23 | No client-certificate support for Rem0te peers that pin one | Low | **fixed** | `integrations/rem0te/client_cert.py`, `client.py`, `manage.py rem0te_client_cert` · `integrations/tests_rem0te_client_cert.py::ClientCertificateTests` | — | v3.17.885 (roadmap 63.17) |
| SR-24 | Rem0te silently drops alert kinds Clientst0r cannot see | Medium | **fixed** (Clientst0r side) | `integrations/rem0te/pairing.py` `REM0TE_KINDS_NOT_SENT`, shown on the connection page · `integrations/tests_rem0te.py::ConnectionFormAndPageTests` | Receiving the kinds needs a contract revision → roadmap 63.16 (conditional) | v3.17.721 |
| SR-25 | Cross-peer assurance stale (pinned 0.30.1), never exercises remediation | Medium | **fixed** | `integrations/rem0te/contract/PIN.json` (Rem0te 0.68.0); `.github/workflows/cross-peer-e2e.yml` runs the full remediation chain (CHANGELOG 3.17.721: 141 checks) | Not re-run in this reconciliation (needs the Rem0te checkout and a Postgres service) | v3.17.721 |
| SR-26 | `DIRECT_MODE_PORTAL_ONLY` refusal not mapped; envelope unverified | Low | **fixed** | `integrations/rem0te/actions.py` (direct mode → *unavailable*; unknown or non-envelope refusals → *failed* with the raw code) · `psa_ai/tests_rem0te_rev2.py::RefusalCodeTests` | — | v3.17.721 |
| SR-27 | Double tickets when Rem0te automatic PSA tickets also target Clientst0r | Low–Med | **open** (Rem0te side) | Requested in `docs/plans/coordination/clientst0r-response-2026-12-08.md` | Rem0te suppresses automatic tickets or exposes the setting; Clientst0r then warns and adds a cross-peer test → roadmap 63.19 (conditional) | — |
| SR-28 | Rem0te returns the containment reason in 423 bodies (R4) | Low | **partly fixed** | Clientst0r never stores or shows the reason · `psa_ai/tests_rem0te_rev2.py::ContainmentTests` | Rem0te request R4 (keep the reason off the wire) → roadmap 63.19 | Clientst0r side before v3.17.720 |
| SR-29 | Rem0te inference retries only three times (R11) | Low | **open** (Rem0te side) | Rem0te worker; not changeable from Clientst0r | Rem0te request R11 → roadmap 63.19 | — |
| SR-30 | Rem0te mapping uniqueness includes revoked rows | Low | **open** (Rem0te side, unverified) | Rem0te schema; not reproducible from this repository | Rem0te fix and a cross-peer revoke/re-map test → roadmap 63.19 | — |
| SR-31 | Technician probe relies on undocumented 404-vs-403 and spends a `jti` (R3) | Low | **open** | `integrations/rem0te/setup.py` `technician_probe` still calls `GET /jobs/{nil uuid}` | Rem0te request R3 (documented probe), then switch → roadmap 63.19 | — |
| SR-32 | Proposed P16 ticket request has no idempotency | Info | **not applicable** | No P16 route is served (fail-closed 404) | Require idempotency when P16 is designed | — |
| SR-33 | Vendored `clientst0r-interop.json` older than the PIN claims | Info | **open** (Rem0te side) | `integrations/rem0te/contract/clientst0r-interop.json` is still the Rem0te 0.30.1 run (generated 2026-11-11) | Rem0te regenerates; Clientst0r re-vendors → roadmap 63.19 | — |
| SR-34 | API key scopes are organization reach plus three levels | Low | **open** | `api/models.py` `APIKeyScope` (single / descendants / all) and `role`; no per-resource scope | Per-resource scopes (tickets, assets, documents; vault off by default) → roadmap **51.85** | — |
| SR-35 | Vault extension views are `csrf_exempt` | Info | **not applicable** (comments added) | Bearer-only `vault/extension_auth.py`; a comment at each exemption | — | comments v3.17.737 |
| SR-36 | Payment webhooks `csrf_exempt` without a comment | Info | **fixed** | `payments/views.py` comments; signatures checked in `payments.webhooks` · `payments/tests.py::WebhookEndpointTests` | — | v3.17.737 |
| SR-37 | Security playbooks run without approval; a step reports success without acting | Medium | **fixed** | `security_alerts/models.py` (suggest, then approve; per-playbook `auto_run` off by default), customer-scoped rule step, honest step results · `security_alerts/tests_playbook_approval.py::AutoRunDefaultTests`, `::WorkflowRuleStepTests`, `::RunPlaybookViewTests`, `security_alerts/tests.py::RemediationPlaybookTests` | — | v3.17.737 (roadmap 51.20) |

### Quick Connect audit (QC), 2026-11-20

| ID | Title | Sev. | Status | Evidence (current code · tests) | Remaining work | Fixed in |
|---|---|---|---|---|---|---|
| QC-01 | Connect endpoints reachable from any source | High | **fixed** | `connect/source_policy.py` default-deny two-layer allowlist · `connect/tests/test_increment_b1.py` (`FreshEnableDeniesEverything`, `TwoLayers`, `PerConnectionBinding`, …) | Observe period for pre-B1 installs (CR-I4, accepted) | v3.17.746 (B1) |
| QC-02 | Unauthenticated denial of pairing | Medium | **fixed** | Invitation bound to the peer's address; wrong codes count only against invitations that source may use · `test_increment_b1.py::PairingSources` | — | v3.17.746 (B1) |
| QC-03 | Unauthenticated callers write permanent audit-chain rows | Medium | **fixed** | `connect/denials.py` folded log and per-minute summary · `test_increment_a.py::UnauthenticatedRefusalsAreFolded` | — | v3.17.743 (A), v3.17.746 (B1) |
| QC-04 | Connect outbound policy inherits the private-address opt-in | Medium | **fixed** | `connect/transport.py` builds its own `OutboundPolicy` · `test_increment_a.py::OutboundPolicyIgnoresSiteOptIn` | — | v3.17.743 (A) |
| QC-05 | No pinned outbound destination | Medium | **fixed** | `connect/destinations.py`, pinned `core/safe_http` transport · `connect/tests/test_increment_b2.py` (`Rebinding`, `SecurityBlocked`, `RealTls`) | — | v3.17.746 (B2) |
| QC-06 | Events dead-letter after 12 attempts, never retried | Medium | **fixed** | `connect/events.py` (circuit; only delivered-to-peer attempts counted; age limit; administrator requeue) · `connect/tests/test_increment_d.py::QueueRecovery` | — | v3.17.752 (D) |
| QC-07 | Connection shows Connected before any test | Medium | **fixed** | `connect/activation.py` commit gate · `connect/tests/test_increment_c3.py` | — | v3.17.750 (C3) |
| QC-08 | Approval paths ignore the kill switch | Low | **fixed** | `test_increment_a.py::KillSwitchBlocksApprovals` | — | v3.17.743 (A) |
| QC-09 | mTLS client key written to a temp file | Low | **fixed** | In-memory / memfd, private 0700 fallback and start-up sweep · `test_increment_a.py::MtlsKeyNeverOnDisk` | — | v3.17.743 (A) |
| QC-10 | `AGIT8OR_CONNECT_PUBLIC_URL` optional, giving relative URLs | Low | **fixed** | `test_increment_a.py::PublicUrlRequired` | — | v3.17.743 (A) |
| QC-11 | State-changing GET on the review page | Low | **fixed** | `test_increment_a.py::ReviewPageGetIsSafe` | — | v3.17.743 (A) |
| QC-12 | Inbound request may claim an existing peer's installation id | Low | **fixed** | Warning and a second-administrator protected change · `test_increment_a.py::DuplicateInstallationId` | — | v3.17.743 (A) |
| QC-13 | Rate limits per process (multiplied by workers) | Low | **accepted risk** | Buckets keyed by source and connection; only allowlisted sources reach them (B1); still the per-process cache | Documented residual (CR review §5) | bounded v3.17.746 |
| QC-14 | `client.get_token` / `call` ignore connection state | Low | **fixed** | `test_increment_a.py::ClientRequiresActive` | — | v3.17.743 (A) |
| QC-15 | Unknown `kid` triggers a JWKS fetch | Low | **accepted risk** | At most once a minute per connection, and only from allowlisted sources after B1 | — | bounded v3.17.746 |
| QC-16 | Fingerprinting: version and kill-switch state on discovery and health | Low | **accepted risk** | `connect/identity.py` still publishes the version; discovery and health reachable only from allowlisted sources (B1), except during the observe period (CR-I4) | — | bounded v3.17.746 |

### Independent Quick Connect review (CR), 2026-12-08

Resolution and tests are in §7 of the review. Re-checked here against the code.

| ID | Title | Sev. | Status | Evidence (tests) | Remaining work | Fixed in |
|---|---|---|---|---|---|---|
| CR-M1 | Step-up re-authentication brute-forceable; reports which factor failed | Medium | **fixed** | `tech_access/protected.py` · `tech_access/tests_reauth_lockout.py::ReauthLockoutTests`, `connect/tests/test_security_review_2026_12_08.py::ConnectPageReviewFixes` | — | v3.17.885 |
| CR-M2 | Outbound Connect requests have no overall deadline | Medium | **fixed** (Connect) | `agit8or_connect/adapters/safe_http.py` `_Deadline` · `test_security_review_2026_12_08.py::OutboundDeadlineTests` | DNS resolution is not interruptible (accepted). `core/safe_http.py` (other integrations) checks its total deadline only between body chunks, so a server that drips bytes inside one chunk can hold a worker → roadmap **51.86** | v3.17.885 |
| CR-L1 | Quick Connect opens a public /16 to the pairing endpoints | Low | **fixed** | `connect/quick_connect.py` `pairing_nets` · `::QuickConnectReviewFixes` | — | v3.17.885 |
| CR-L2 | Cross-site GET uses up the review rate limit | Low | **partly fixed** (residual accepted) | `_already_reviewed` · `::QuickConnectReviewFixes` | Many different self-signed invitations can still use up an administrator's hourly reviews (accepted in the review) | v3.17.885 |
| CR-L3 | Resume and kill-switch release need no fresh re-authentication | Low | **fixed** | `connect/views_ui.py` `_fresh_or_refuse` · `::ConnectPageReviewFixes` | — | v3.17.885 |
| CR-L4 | Destination preview usable as a TLS port scanner | Low | **partly fixed** (residual accepted) | One "unreachable" result; 20 previews per 10 minutes · `::ConnectPageReviewFixes` | The pairing-code wizard still accepts an explicit port; no administrator port allow-list (roadmap 79.28 covers the initiator port) | v3.17.885 |
| CR-L5 | Any manage user can complete or cancel another administrator's attempt | Low | **fixed** (confirm); cancel accepted | `connect/views_qc.py` `qc_attempt` · `::QuickConnectReviewFixes` | — | v3.17.885 |
| CR-I1 | `LIMITATIONS.md` out of date | Info | **fixed** | `docs/agit8or-connect/LIMITATIONS.md` | — | v3.17.885 |
| CR-I2 | Non-443 ports accepted and fail late | Info | **fixed** (initiator) | `normalize_destination` · `::QuickConnectReviewFixes` | This installation's own non-443 URL → roadmap 79.28 | v3.17.885 |
| CR-I3 | Unkeyed Connect audit chain | Info | **accepted risk** | `connect/audit_anchor.py` anchors the head hourly into the keyed main chain | Up to an hour of tail can be truncated undetected | — |
| CR-I4 | Observe period opens discovery and health | Info | **accepted risk** | `connect/source_policy.py` (at most 14 days, pre-B1 installs only) | — | — |
| CR-I5 | Non-numeric `rotation_days` returns 500 | Info | **fixed** | `connect/views_ui.py` `_rotation_days` · `::ConnectPageReviewFixes` | — | v3.17.885 |
| CR-I6 | Public SDK repository diverged from the vendored SDK | Info | **accepted risk** | Conformance is claimed for the vendored copy only | — | — |

Owner sign-off on the CR review and its accepted residuals is recorded in §7 of the review.

### Vault and proxy review (OCT), 2026-10-02

| ID | Title | Status | Evidence (current code · tests) | Remaining work | Fixed in |
|---|---|---|---|---|---|
| OCT-1 | Reveal, OTP and QR enforce `vault_view_password` on the target organization; personal secrets need their owner | **fixed** | `vault/permissions.py` `can_access_password`, `vault/views.py` · `vault/tests_authz_tech.py::VaultAuthzTechTests` | Also `vault/tests_reveal_permissions.py::CanAccessPasswordTests`, `::WebSecretPathsDenyReadonlyTests`, `::WebOtpAndQrHonorVaultPolicyTests` (51.89) | v3.17.592 |
| OCT-2 | Mobile reveal fails closed on policy errors | **fixed** | `api_mobile/views_vault.py` `vault_reveal_view` · `api_mobile/tests_reveal_fail_closed.py::MobileRevealFailClosedTests` (51.89) | — | v3.17.592 |
| OCT-3 | Client address only through trusted proxies; malformed chains fail closed | **fixed** | `core/client_ip.py`, `TRUSTED_PROXY_CIDRS` · `core/tests/test_client_ip.py::ClientIPTests`, `::FirewallLANExemptionTests`, `::ProxyChainEdgeTests` (moved from the retired offline suite, 51.89) | — | v3.17.592 |
| OCT-4 | Bundled Nginx templates overwrite `X-Forwarded-For` | **fixed** (configuration) | `deploy/` Nginx templates | Multi-hop deployments must configure their proxies deliberately (documented in the review) | v3.17.592 |

### Critical release and findings from this reconciliation

| ID | Title | Sev. | Status | Evidence | Remaining work | Fixed in |
|---|---|---|---|---|---|---|
| CRIT-688 | Microsoft sign-in matched on e-mail allowed account takeover | Critical | **fixed** | `accounts/azure_auth.py` identity match · `accounts/tests_azure_sso.py::AccountMatchingTests`, `::SignInFlowTests`, `::IdTokenVerificationTests`, `::AdminConfirmedLinkTests` | — | v3.17.688 |
| REG-01 | Offline suite `security_tests/test_vault_and_proxy.py` is stale: all 11 `VaultPermissions` tests error (17 errors with sub-tests) because the test doubles lack attributes the permission code now reads (for example `is_staff`); CI does not run it | Low (assurance) | **fixed** (2026-12-11, 51.89: suite retired, checks rewritten as Django tests and run by the authorization-inventory workflow) | Run 2026-12-09: `Ran 16 tests … FAILED (errors=17)`; `ProxyResolution` passes. Equivalent Django coverage exists (`vault/tests_authz_tech.py`, `core/tests/test_client_ip.py`) except mobile fail-closed (OCT-2) | Rewrite as Django tests (including mobile reveal fail-closed) or retire, and run in CI → roadmap **51.89** | — |
| DEP-01 | Deployed venv has filelock 4.2.4 (30 advisories, fixed in 4.3.0) while CI resolves a clean version | Low (filelock is a pip-audit/cachecontrol dependency; the advisories need a local account) | **fixed in the code; installations fixed on update** (v3.17.888) | `requirements.txt` `filelock>=4.3.0` (was 4.2.1); `scripts/verify_requirements.py` after the update install; floors audited in CI (`scripts/ci/requirement_floors.py`); `core/tests/test_dependency_floors.py::DependencyFloorTests`; see `docs/security/DEPENDENCY_AUDIT.md` | Each installation is fixed when it applies v3.17.888; the release-image audit runs in CI on the next push | v3.17.888 |

## Open items and where they are tracked

| Finding | Tracked by |
|---|---|
| SR-34 API key per-resource scopes | Roadmap 51.85 (planned) |
| CR-M2 residual: total deadline in `core/safe_http` body reads | Roadmap 51.86 (planned) |
| SR-12 residual: network discovery collector throttles | Roadmap 51.87 (planned) |
| SR-08 residual: legacy unsigned security webhooks | Roadmap 51.88 (planned) |
| REG-01 stale offline security tests | Roadmap 51.89 (shipped v3.17.NEXT) |
| DEP-01 filelock floor | Batch 1 item 1 (dependency floors): fixed, `filelock>=4.3.0` |
| SR-21; SR-24 (receiving the kinds) | Roadmap 63.16 (conditional on Rem0te) |
| SR-27, SR-28, SR-29, SR-30, SR-31, SR-33 | Roadmap 63.19 (conditional on Rem0te; coordination file) |
| SR-22, QC-13, QC-15, QC-16, CR-L2, CR-L4, CR-L5 (cancel), CR-I3, CR-I4, CR-I6 | Accepted risk; residual stated above |

Portal permissions, RMM tenant scoping, offline pages and the Django floor are being changed by parallel Batch 1
items. None of the historical findings above belongs to them, except DEP-01 (dependency floors).

## Test run (2026-12-09)

All test classes cited above were run on 2026-12-09 in a worktree at v3.17.887 plus this documentation change
(no application code changed), with `manage.py test --noinput`:

| Run | Labels | Result |
|---|---|---|
| 1 | Every SR, QC, CR and CRIT-688 class above (41 labels: workflow re-entry, limits and loop guard; alert storm control; PBS guard; workflow assignment scope; invoice separation; document and attachment upload checks; public throttles; audit chain; ingest hardening; playbook approval; asset CSRF; staff scope, CORS, importer guard; website monitor scope; off-host backup; dead GraphQL module; Rem0te client certificate, connection page, refusal codes, containment; payment webhooks; workflow rule scope; re-authentication lockout; Connect increments A, B1, B2, C3, D, security suite and the 2026-12-08 review tests; Microsoft sign-in; `core/safe_http`; dependency floors) | `Ran 521 tests` — **OK** |
| 2 | `vault.tests_authz_tech.VaultAuthzTechTests`, `core.tests.test_client_ip` (OCT-1, OCT-3) | `Ran 20 tests` — **OK** |
| 3 | `audit.tests_shipping` (SR-07 external copy) | `Ran 23 tests` — **OK** |
| 4 | `security_tests/test_vault_and_proxy.py` (offline, `python -m unittest`) | `Ran 16 tests` — **FAILED (errors=17)**; `ProxyResolution` passes, every `VaultPermissions` test errors (REG-01) |

Not run here: the cross-peer suite (SR-25; needs the Rem0te checkout and Postgres) and anything on the Rem0te side.

## How to maintain this register

- A finding changes status only with evidence: the code path read and, where one exists, a passing test class.
- Never delete a row. A withdrawn finding becomes **not applicable**, with the reason.
- A new review document gets a prefix in *Sources* and its own table. Its own text stays as written, with a status
  note pointing here.
- Keep *Versions* honest: report what was observed, on which host, on which date.
