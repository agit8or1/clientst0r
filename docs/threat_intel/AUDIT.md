# Phase 119 — audit of the existing implementation

Audited 2026-12-12, read-only, against:

- `dev/tea-118` at **622b651fe**: Phase 118 stages A–D plus 118.24 adapters, checked out as a detached worktree.
- The uncommitted **118.25** (threat intelligence correlation) and **118.27** (health score link) build in
  the Phase 118 stage E branch.

Paths are relative to the repository root. "118.25 build" means that branch's files at the time of the audit.

**Summary.** Phase 118 already provides the skeleton this program needs:

- the customer-scoped model base, provenance and append-only observations;
- a deterministic, versioned engine with a threat-intel input (`ThreatIntelMatch`) and the KEV-on-internet override;
- the access helper and 25 permissions;
- a module switch plus sub-switches, including an unused `threat_intel_enabled`;
- the scheduler pattern;
- the 118.24 adapter registry over stored integration data;
- the 118.25 local advisory store with version-range correlation.

What is missing is almost everything that makes it intelligence:

- feeds of any kind (no KEV, NVD, EPSS, OSV, CSAF or news client exists anywhere);
- a normalized product catalog;
- a technology inventory model with per-source evidence;
- multi-source advisories;
- a capability vocabulary;
- a generic connector builder;
- the UI area, campaigns, alert rules, watchlists, gaps and reports.

Every integration test is fixture-based. Nothing is live tested against a vendor.

## A. What exists, per spec section

### §1 Review / architecture

- `docs/threat_exposure/ARCHITECTURE.md` (sections 1–19, plus 118.25 / 118.27 sections in the 118.25 build).
- `REQUIREMENTS.md`, `CHECKLIST.md`, `SCORING.md`.
- The reuse map in ARCHITECTURE §1 is accurate and still holds.

### §2 Vendor independence

- Already the rule in CLAUDE.md ("Standalone operation"). Phase 118 works with no integration: manual answers,
  `Provenanced`, `unknown` never secure.
- 118.25 correlates documented external services and assets as well as RMM software, so a customer with no
  integration can match.
- Missing: generic imports of inventory for threat purposes (§5), and Agit8or peers as adapters (OPNMGR and m0nitor
  have no code; see §4).

### §3 Integration engine

- **118.24** `threat_exposure/adapters/`:
  - `Adapter` dataclass (`key`, `label`, `reads`, `observe(org, now) -> [Proposal]`, `sources(org, now)`,
    `categories`, `integrations`);
  - `REGISTRY` / `register()` / `available()`;
  - 10 adapters over stored data;
  - `runner.apply` as the single writer of `Observation` rows;
  - `conflicts.py` (`ObservationConflict`), `evidence.py` (stale or disconnected → `source_connected=False`);
  - `AdapterRun`, and the `threat_exposure_adapters` job behind `integration_adapters_enabled`.
- **`integrations/sdk/`** (`IntegrationProvider` ABC: `slug`, `label`, `category`, `test_connection`, `sync`,
  `webhook_handler`; registry `register` / `get` / `by_category`). Used by `security_alerts/adapters/`.
  `security_alerts/capabilities.py` already refuses to claim polling for stub adapters, which is the honesty pattern
  119.4 generalises.
- Per-family provider bases: `integrations/providers/rmm_base.py`, `integrations/providers/base.py`
  (`_create_session` with `Retry(total=3, backoff_factor=1, status_forcelist=[429,500,502,503,504])` plus
  `guard_session`; `interactive()` budget), `mdm/providers/`, `backup_monitoring/providers/`, `netconfig/adapters.py`.
- **Missing:**
  - a capability vocabulary (`SECTION_18` is a display tuple of available / partial / planned);
  - a per-adapter switch (spec §23);
  - customer and asset mapping as an interface;
  - per-connection capability declaration;
  - pagination, rate-limit and evidence contracts;
  - one interface across RMM / MDM / backup / netconfig / security vendors (each has its own base);
  - MSP-wide versus customer-specific connection semantics are per family and inconsistent.
- **Decision:** 119.4 adds a `sources/` capability layer that wraps the existing provider families. It does not
  replace them. It declares capabilities, discovers the existing connections (RMMConnection, MdmConnection,
  M365Connection, BackupConnection, UnifiConnection, OmadaConnection, GrandstreamConnection, BackupTarget,
  SecurityVendorConnection, SIEMWebhookEndpoint, PSAConnection) and points at the writer that turns their stored data
  into inventory observations (119.5). It extends `integrations.sdk.IntegrationProvider` with an optional
  `capabilities` attribute rather than a new base class.

### §4 Vendor coverage

See `PROVIDERS.md`.

- **API clients that exist:**
  - RMM: NinjaOne, Datto RMM, ConnectWise Automate, Atera, Tactical RMM, Rem0te.
  - Microsoft 365 / Entra (Graph, including Defender alerts).
  - MDM: Intune, Jamf, Kandji, ABM, Android.
  - Network: UniFi, Omada, Grandstream, plus the netconfig SSH collectors (FortiOS, Cisco IOS / ASA, MikroTik, Arista,
    Junos, ProCurve).
  - Backup: Veeam, PBS, Comet, plus restic / Borg / Kopia push.
  - Google Workspace (licences only), the PSAs, and the generic security vendor / SIEM webhooks.
- **No code:** about 35 listed vendors.
- **No live tests anywhere.** The Rem0te cross-peer CI is the only real two-app test.

### §5 Generic connector and import builder

- `imports/`:
  - `ImportJob` (`field_mappings` JSON, `dry_run`, rollback, encrypted staging storage, `source_api_key` encrypted);
  - `imports/services/tabular.py` `read_tabular()` (CSV / TSV / XLSX; XLSX limited to 25 MB / 200 MB uncompressed /
    5000 members; openpyxl uses defusedxml);
  - `csv_importer.py`, `imports/retention.py` (task `import_staging_cleanup`).
- Webhook receivers: `api_access/webhook_guard.py` (`read_body`, timestamp header, `claim` replay window 660 s / 24 h,
  `duplicate_response`); `security_alerts/views.py` `webhook_receive` and `siem_webhook_receive`; `siem.parse_inbound`
  (CEF / JSON); `events/ingest_limits.allow`.
- Safe XML: defusedxml is in requirements and used by `docs/` and `office/`.
- **Missing:**
  - reusable mapping templates;
  - JSON and XML generic import;
  - REST pull connectors;
  - RSS / Atom and TAXII;
  - a mapping wizard with suggestions and safe transforms;
  - a CSV size cap (`tabular._read_csv` reads the whole file; gap G6);
  - an ingestion API for third parties.

### §6 Internal data

Everything §6 lists exists as records and is already read by Phase 118 pre-fills:

- Customer 360 (`CustomerProfile` industry / type / size, locations, `BusinessApplication`, `CloudService`,
  `HostingService`, `CustomerHostname`, `CustomerDomain` with DNS findings, `CustomerVendorAccount`, `VPNConnection`,
  `SecurityControl` / `SecurityException` / `SecurityAssessment`, backup and DR plans, phone systems).
- `assets.Asset` (os_name / os_version, firmware_version, firmware_latest, vendor EOL / EOS), `assets.Service`,
  `assets.Relationship`, `assets.Vulnerability`.
- `hardware.EquipmentModel` (release / EOL / EOS dates), `licensing`.
- `monitoring.WebsiteMonitor` / `Expiration`, `netconfig.ConfigBackup.firmware_version`.
- `security_alerts.SecurityAlert` / `SecurityIncident`, `psa.Ticket`, T&E `ExternalService` (app name / version, OS /
  version, exposure), `Finding`, `RiskException`.

**Missing:** one normalized view of "which product and version, on which asset, from which source". 118.25's
`intel.inventory()` builds this on the fly from three sources (external services, assets, RMM software) with
free-text product strings. MDM apps, Jamf / Android apps, UniFi / Omada / netconfig firmware, Customer 360
applications and cloud services, and backup server versions are not read.

### §7 Normalization and evidence

- `Observation` (control evidence) has every §7 field: source, adapter, observed / last sync, raw and normalized,
  confidence, confirmed, fresh until, evidence reference, superseded.
- `Provenanced`, and the conflict review (`ObservationConflict`).
- RMM ownership rules (`ownership_status='resolved'`, `integrations/ownership.py`, `rmm_association.py`) and the
  same-customer linked-asset rule are already respected by 118.25.
- **Missing:**
  - a product catalog (manufacturer and product aliases, CPE, purl, families, editions, version schemes);
  - patch supersedence and backport awareness;
  - lifecycle data beyond per-asset EOL dates and the `EquipmentModel` dates;
  - a review queue for unidentified products;
  - asset consolidation across sources (118.25 counts an RMM device and its linked asset separately per item);
  - technology observations as records.
- Version comparison:
  - 118.25 `parse_version` / `version_affected` (numeric / word tokens) is reusable as the "generic" scheme.
  - `packaging==24.1` is installed (PEP 440).
  - There is no `univers`, `cpe` or `feedparser` library. Any new dependency needs the dependency-floor and audit
    process from Phase 117.

### §8 Feeds

- **None.** No HTTP client for any intelligence source exists. 118.25 deliberately added none.
- The `python_dep_scan` / Snyk / `scan_system_packages` jobs cover Clientst0r's own dependencies and host, not
  customer inventory.
- `core/geoip_db.py:117` is the only streamed file download, and it is unguarded (raw `requests`).
- `core/safe_http.fetch_public_url` cannot download feeds:
  - text only;
  - HTML content types by default;
  - rejects any body with a NUL byte in the first 4 KB (`core/safe_http.py:721`), so `.gz` / `.zip` fail;
  - 2 MB default cap.
- 119.4 must add a guarded streamed download helper next to it (gap G7).

### §9 Advisory processing

118.25 `Advisory`:

- `key` is unique globally;
- one vendor and product per advisory;
- version ranges as a string, fixed version, severity, exploited flag, published / patch dates, references,
  remediation, `source` (manual / import / assets_vulnerability), optional single customer.

Missing:

- multi-source advisories per CVE (the unique `key` forbids two sources for one CVE);
- one advisory for many CVEs or products;
- CVSS, EPSS, KEV dates, ransomware, revisions, rejected / withdrawn, configuration prerequisites;
- an audit history of material changes.

### §10 Correlation

118.25 `intel.py` (652 lines):

- `inventory()`, `evaluate()` (status, confidence, evidence text), `correlate_org()` (upsert matches, retire vanished
  ones), `correlate_all()` (every active customer, queues `recalc.request(inline=False)`);
- `engine_matches()` through `inputs.INTEL_SOURCES`;
- `set_manual_status`, `clear_manual_status` (audited, cleared when the version changes);
- `raise_finding` (one finding per dedup key `intel:<advisory>:<scope>`, `detection_source='threat_intel'`).

It uses the existing status constants (`scoring/constants.py` `INTEL_*`). Stale RMM data never shows "not affected".
This is the base to extend. Gaps are in section B.

### §11 Non-CVE threats

None. `Finding.detection_source='threat_intel'` exists. Industry likelihood exists in the engine
(`model.industry_likelihood`).

### §12 / §13 Dashboard and newsfeed

- 118.19 MSP dashboard (`threat_exposure/dashboard.py`, `dashboard_queries.py` with 19 named queries, including
  "Customers affected by new advisories"; `core.SavedView` list `threat_dashboard`; audited CSV export; fixed query
  budget).
- 118.25 pages: `/threat-exposure/intel/affected/`, `/intel/advisories/`, `/<org>/intel/`.
- The navigation section `mod_threat_exposure` sits under Security & Monitoring. `security_alerts:threat_overview`
  ("Threat Overview") is a different, alert-driven page (`security_alerts/exposure.py`, 0–1000). Phase 119 must not
  reuse that name ambiguously: call the new area "Threat Intelligence".
- Missing: KPIs, newsfeed, CVE explorer, advisory detail with tabs, triage actions.

### §14 Customer 360

- `customer360/sections.py` `register_section`.
- The T&E section (`threat_exposure/views_overview.py`, `overview.SECTION_GROUPS`), the overview inclusion tag, and
  the 118.25 "Threat intelligence" section.
- `assets/device_workspace.py:428` `matching_vulnerabilities` shows `assets.Vulnerability` on the asset page using a
  substring match with no version check (gap G3).
- Missing: summary card, timeline, "why flagged", external service / application detail panels.

### §15 Scoring

- Engine `threat_exposure/scoring/engine.py` (`tea-2026.1`):
  - potentially affected intel adds `potential_intel_likelihood_bump` (0.1) per match;
  - confirmed adds 0.15 and counts as a finding, deduplicated with findings by key;
  - `kev_internet_facing` override when known exploited and the scope is internet-facing.
- Inherent / residual / completeness / confidence are already separate. Snapshots, "Why this score?", AI-not-
  authoritative and health-score independence are all in place.
- Gaps: section B (B4, B5).

### §16 Reassessment

- `recalc.request(org, reason, inline=...)` queues a `RecalculationRequest`.
- `threat_exposure_recalculate` (queue / `--all`), `inputs_hash` short-circuit.
- 118.24 adapter runs queue recalculations.
- Missing: a signal / event pipeline from inventory changes, advisory revisions, EPSS changes, ticket resolution and
  integration disconnects into targeted correlation plus recalculation.

### §17 Alerting

There is **no shared notification layer**. What exists:

- the bell `core/notifications.py` (fixed aggregate sources);
- e-mail with `accounts/digests.py` `hold_for_digest` (realtime / hourly / daily / weekly);
- PSA `_send_email` / `_send_sms` / `_send_push`;
- outbound webhooks `core/webhook_sender.py` `send_webhook(event_type, payload, organization)` (per organization,
  HMAC, guarded; `core.Webhook.EVENT_CHOICES`);
- on-call `psa/routing/models.py:293` `OnCallShift`;
- maintenance windows `psa/routing/models.py:488` `AlertMaintenanceWindow` (+ `alert_policy.maintenance_for`,
  `in_business_hours`);
- `AlertPolicyRule` (alert → ticket / join / hold / suppress);
- `events/` (`OperationalEvent` with ack / resolved / suppressed, `SourceHealth`, projection queue).

There is no Teams or Slack channel, no generic cooldown, quiet hours or escalation policy, and the 118
`notifications_enabled` switch and `threat_manage_notifications` permission are defined but unused (gap G9).

**Decision:** 119.17 projects intelligence alerts into `events.OperationalEvent` as a new source, so ack / suppress
and the events UI are reused. It adds `IntelAlertRule` with cooldown and quiet-hours logic, and delivers through:

- the bell;
- `hold_for_digest`;
- `core.webhook_sender` (with an install-level variant: today it needs an organization);
- Teams and Slack incoming-webhook URLs as channel rows sent through the safe client (no new provider SDK).

It reuses `OnCallShift` and `AlertMaintenanceWindow`. The channel abstraction is small and lives in
`threat_exposure/alerting/channels.py`, so another module can promote it later.

### §18 Campaigns and ticketing

- 118.17 `threat_exposure/remediation.py` `create_ticket(finding, user, automated)` (select_for_update on the
  finding, PSA on check, `tickets_create`, staff visibility, audit), `create_project`, `create_quote`, `verify`
  (remediated only with verification and `threat_resolve_findings`).
- `psa/routing/alert_policy.py:477` `_create_ticket` is the most complete ticket creator (rule-based queue and
  priority).
- SLA due dates are filled on `Ticket.save` (`psa/sla.py` `apply_due_dates`).
- `psa.Project` / `ProjectTask`.
- Missing: a campaign model, a multi-customer campaign generating per-customer tickets, a timeline of exposure
  milestones, and SLA metrics for remediation.
- **`assets.Vulnerability.create_remediation_ticket` leaks across customers: bug B1.**

### §19 Gaps

- `readiness/scoring.py` `evaluate(org)` (documentation readiness).
- `readiness_missing_doc_tickets` task.
- 118.26 AI "documentation gaps" draft.
- 118.15 completeness.
- Missing: threat-assessment-specific gap rules (firmware without version, OS without build, app without version,
  unknown EDR, unmapped RMM device, stale inventory, unverified exposure, missing technician) and their effect on
  coverage and confidence.

### §20 AI

- 118.26 `threat_exposure/ai/core.py`:
  - `available`, `clean` (redaction through `psa_ai.services.evidence.redact`);
  - `RefBook`, `build_facts`;
  - `prompt` (system rules plus untrusted envelope);
  - `call` → `psa_ai.services.policy_call.complete_for_org` (vault secret scrub, budget reserve / settle, gateway);
  - `parse_json` (output filter, references validated);
  - `AIDraft` storage; `ai/assists.py` (11 kinds).
- Gaps:
  - G10: T&E AI calls skip `guardrails.record_usage` / `user_rate_exceeded`.
  - G11: `prepare_for_org` requires a customer AI policy, so there is no path for install-wide intel summaries with
    no customer.

### §21 Watchlists

None. `core.SavedView` can hold saved filters.

### §22 Reports

- 118.23 `report_builder.build` (frozen JSON content on `ThreatReport`), audiences customer / internal,
  `strip_for_viewer`, `register_provider(name, fn)`, `report_pdf.render`, `reports.pdf_export.build_pdf`.
- Scheduled delivery through `reports.generators.register_report_type`; portal report pages; `audited_export`.
- There is no QBR model; the QBR is a report type.
- Missing: intelligence report types and sections, and XLSX export (there is no XLSX formula-safe writer, gap G12).

### §23 Administration and permissions

- Permission registry and `RoleTemplate` booleans (accounts 0080, 25 `threat_*` keys).
- `access.py` (`require_org_perm`, `require_install_perm`, `org_ids`, `scope_queryset`, `can_manage_install`).
- `ThreatExposureSettings.FEATURE_SWITCHES` (22 switches).
- Module switch `SystemSetting.threat_exposure_enabled` (off by default, `core/modules.py:166`).
- `gate_patterns`.
- Authz inventory script and CI gate (the T&E decorators are recognised in `core/authz_inventory/registry.py:143`).
- Missing: 8 permissions and 13 switches (PROGRAM §6–7).

### §24 Performance

- Query budgets (`core/tests/test_page_budgets.py`), pre-computed rows, `inputs_hash`, scheduler claim locking.
- 118.25 correlation is O(advisories × inventory items) in Python per customer, every 6 h for every active customer
  (gap B6). That is fine for manual advisories, but not for 250k CVEs.

### §25 Security

All of these exist and are reused:

- **SSRF:** `core/safe_http.py` (`OutboundPolicy`, `validate_url`, `guard_session`, connect-time IP pinning, metadata
  blocked, `configured_service_policy`, `lan_controller_policy`; private endpoints only with
  `ALLOW_PRIVATE_IP_INTEGRATIONS` or a LAN policy).
- **Encrypted credentials:** `vault/secret_fields.py` (`EncryptedTextField`, `EncryptedJSONField`,
  `SealedTextField`; AES-GCM `enc2$`).
- **Webhook replay protection:** `api_access/webhook_guard.py`.
- **HTML sanitising:** nh3 (`contracts/sanitize.clean_html`; bleach until 117.113).
- **CSV formula safety:** `core/csv_safe.py`.
- **Uploads:** `files/upload_rules.check_file`.
- **Audit:** `audit.guard.require_audit` / `audited_export`, plus the audit chain seal.
- **Safe XML:** defusedxml.

### §26 UI

- Design tokens `docs/ux/design-tokens.json` v1.1.0 (`--cs-`), `static/css/threat_exposure.css`
  (`--cs-color-risk-<band>-*`), `{% page_header %}`, `ui-badge`, `ui-table-wrap`, `core/_empty_state.html`.
- `core/guide_coverage.py` needs a guide for every new navigation section. `test_nav_reachability`.

### §27 Testing

- Phase 118 has about 25 test modules with fixtures, isolation and page budget tests. The synthetic demo pattern is
  `core/demo_samples/security_customer.py`.
- There is no acceptance test across mixed vendors, and no fixture for NinjaOne plus Fortinet or Datto plus SonicWall
  at the inventory level.

## B. Real bugs and design gaps found

### Bugs (should be fixed; owner noted)

**B1. Cross-customer data in vulnerability tickets.** `assets/models.py:1205` `Vulnerability.create_remediation_ticket`.

- For a global vulnerability (`organization=None`, the common case), `affected_assets()` returns matching assets
  across **every** customer.
- The ticket created for `organization=X` lists every one of them with `a.organization.name` in its description.
- No caller in a view today: only `assets/tests.py:945`. It is still a live API on the model, and the spec (§18)
  demands this path be verified.
- There is no duplicate-ticket check either.
- **Fix in 119.18:** filter `affected_assets()` to `target_org`, refuse when empty, dedup by an open ticket per
  (vulnerability, customer), and add a test with two customers.

**B2. Every global vulnerability inflates every customer's exposure score.** `security_alerts/exposure.py:63-73`.

- The comment says global vulnerabilities count "if their affected_assets touch this org", but the code counts every
  active global `Vulnerability` row for every customer, without checking whether the customer has the software.
- Today this is harmless only because almost nothing writes `Vulnerability`.
- **Consequence for Phase 119:** never write feed data into `assets.Vulnerability`.
- **Fix (119.10, small id-commented edit):** count only global rows whose `affected_assets()` include the customer,
  or read 119 matches when the T&E module is on.

**B3. Unescaped CSV export.** `threat_exposure/views_dashboard.py:131` uses `csv.writer` instead of
`core.csv_safe.writer` for user-entered text (customer name, industry, technician): spreadsheet formula injection
(spec §25). Fix in 119.13 (the D1 agent touches the dashboard) or as a 118 follow-up.

**B4. Duplicated likelihood bump.** `threat_exposure/scoring/engine.py:401-406`.

- The bump is added once **per match** and not deduplicated by `dedup_key`.
- In 118.25, one advisory can match the same scope through several inventory items: an asset's OS row and its
  hardware row, the asset and its RMM software rows, or several RMM software rows on a linked asset. All carry the
  same key `intel:<adv>:<scope>`.
- Confirmed matches are deduplicated in `_counted_findings`, but the bump stacks (clamped to 1.0).
- With multiple feeds per CVE (Phase 119), stacking would get worse.
- **Fix (119.11):** bump once per (dedup key, scope) with the strongest status. Engine model bump plus a regression
  test.
- *Resolved v3.17.NEXT (model `tea-2026.2`): one bump per (dedup key, scope), strongest status; CVE threats share
  the key `intel:<CVE>:<scope>` across feeds (`test_ti_engine::ScoringTests`).*

**B5. "Unknown" intel statuses carry no weight.** `scoring/constants.py:193` `INTEL_UNCERTAIN_STATUSES` is defined but
never used.

- `version_unknown`, `patch_status_unknown` and `requires_verification` have no effect on completeness, confidence or
  likelihood.
- A customer whose inventory has no versions therefore looks the same as one verified unaffected. This contradicts
  spec §15 / §19 ("incomplete information must not appear safer").
- **Fix (119.11):** uncertain matches lower intelligence coverage and evidence confidence, and keep the result
  provisional above a threshold.
- *Resolved v3.17.NEXT: uncertain matches add a small likelihood bump (none optimistic, potential pessimistic),
  lower evidence confidence, and keep the result provisional below 60 % intelligence coverage
  (`test_ti_engine::ScoringTests`).*

**B6. Correlation cost.** 118.25 `intel.correlate_all` / `correlate_org`:

- runs every active customer every 6 hours;
- does a Python double loop over advisories × inventory items, after loading the customer's whole RMM software
  table;
- the per-customer "Correlate now" button (`views_intel.correlate`) runs it **inside the request**.

That is acceptable for a few hundred manual advisories, but breaks spec §16 / §24 at feed scale. **Fix (119.10):**
indexed product IDs, batched by changed threat or customer, and the button queues a job.
*Resolved v3.17.NEXT: `ti_impact` correlates on catalog product ids (bounded queries, flat in the number of rows),
`ti_reassess` processes a queue by changed threat or customer, and the button only queues
(`test_ti_engine::PerformanceTests`, `ReassessTests`).*

**B7. Fuzzy product matching can confirm.** 118.25 `intel.evaluate`.

- A match is a normalized token containment ("product" tokens inside the inventory string).
- An advisory with no vendor (`_vendor_state` → `confirmed`) and the range `*` produces **confirmed affected** for
  any inventory string that contains the product words. For example, advisory product "Server" would confirm every
  "Windows Server …" row.
- Spec §10: only deterministic matching confirms.
- **Fix (119.10):** confirmation requires a catalog product match (119.3). Token containment yields "potentially
  affected" at most.
- *Resolved v3.17.NEXT in `ti_impact` (`test_ti_engine::CorrelationTests::test_family_hardware_and_fuzzy`).*

**B8. Migration collisions in the 118.25 build.** It was branched before 118.24:

- `threat_exposure/migrations/0009_intel` depends on `0008_acceptance`, but `dev/tea-118` now has `0009_merge_stage_d`
  and `0010_adapters`;
- `core/migrations/0148_intel` collides with `core/0148_adapters`.

Coordinator renumbering before merge: `0011_intel` → `0010_adapters`, core `0149_intel` → `0148_adapters`, and the
TASK_TYPES AlterField regenerated.

### Design gaps (planned work, not bugs)

- **G1. Single-source advisory schema.** The 118.25 `Advisory.key` is unique, with one product per advisory and no
  revisions. 119.2 extends it (PROGRAM §4).
- **G2. Documentation is never stale.** 118.25 treats documentation items as never stale (`stale=False`,
  `synced_at=updated_at`). A three-year-old documented version can yield "confirmed affected, high confidence".
  119.10: documentation freshness follows `default_freshness_days`, and the explanation states the documentation age.
  *Resolved v3.17.NEXT: documentation ages out after `default_freshness_days` (stale evidence, never confirmed).*
- **G3. The asset vulnerability panel ignores versions.** `assets/device_workspace.py:428` `matching_vulnerabilities`
  and `assets_generate_remediation_suggestions` use a plain substring and never compare `fixed_version`, so patched
  installs show as affected. 119.15 replaces the asset panel's source with `AdvisoryMatch` when the module is on.
- **G4. M365 security data is not scheduled.** `integrations/views.py` `m365_sync` is the only full sync, so
  conditional access, Secure Score and Defender alerts go stale. 119.24 adds a scheduled refresh (read-only, existing
  client), or at least shows staleness.
- **G5. NinjaOne tokens expire.** NinjaOne uses a static `access_token` with no refresh (roadmap 63.20), so
  synchronization silently stops when the token expires. 119.5 must show that as stale or disconnected, never as
  current.
- **G6. No CSV size cap.** `imports/services/tabular.py:47` `_read_csv`. 119.20 adds one for its own path.
- **G7. No feed downloader.** `core/safe_http` has no streamed binary download. 119.4 adds `download_to_file(url,
  policy, max_bytes, timeout, allowed_types)` on `build_guarded_session()`.
- **G8. The URL gate fails open.** `core/feature_gates.feature_on` fails open on exceptions, so
  `gate_patterns(..., 'threat_exposure_enabled')` alone is not fail-closed. T&E views also call `access` (fails
  closed), so it is not exploitable. New 119 views must keep using `access.require_*`.
- **G9. Unused switches and permission.** `notifications_enabled`, `scheduled_assessments_enabled` and
  `threat_manage_notifications` are unused, and `threat_intel_enabled` is unused on `dev/tea-118` (only the 118.25
  build reads it). 119.17 consumes the notification ones.
- **G10. T&E AI has no usage bucket or per-user rate limit.** 119.27 adds `guardrails.record_usage` and
  `user_rate_exceeded` to `ai/core.call` (an id-commented edit), which benefits 118.26 too.
- **G11. No install-wide AI path.** There is no AI path without a customer policy. 119.27 runs install-wide summaries
  only on public advisory text (no customer data), and needs an install-level AI policy decision from the owner
  (backlog question). Until then, AI runs per customer only.
- **G12. No XLSX export.** No XLSX writer is formula-safe. 119.28 adds `core/xlsx_safe.py` (apply `csv_safe.safe_cell`
  to every string cell) or exports CSV only.
- **G13. Connect alert events are dropped.** `connect/events.py:281` stores inbound `alert.*` events with no handler,
  so peers deliver nothing usable yet. OPNMGR is not in `connect/catalog.py`. Rem0te `security_findings_v1` is
  "proposed_inactive" (`integrations/rem0te/contract/PIN.json:51`, INTEGRATION_COORDINATION.md §15), with six
  enabling conditions. 119.26 is contract-gated.
- **G14. Ticket creation ignores routing.** It picks the first active queue (remediation.py:129). 119.18 should use
  `psa/routing` rules when present.
- **G15. Scheduler hides "off".** T&E jobs report "success" while the module is off, because they are not in
  `TASK_SWITCHES`. This is consistent, but the Scheduler page does not show "skipped: module off". 119.2 should make
  the command output say so.

## C. Reuse map for Phase 119 (one of each)

| Need | Reuse | Do not build |
|---|---|---|
| Advisory store | extend `threat_exposure.Advisory` / `AdvisoryMatch` (118.25) | a second CVE table; `assets.Vulnerability` as a feed target |
| Engine input | `inputs.INTEL_SOURCES` → `ThreatIntelMatch` (add optional fields with defaults: `epss`, `ransomware`, `evidence_state`, `exposure`) | a separate intel score |
| Control evidence | `Observation` + `ObservationConflict` | — |
| Technology evidence | new `InventoryObservation`, with `EvidenceFields` shared with `Observation` | per-source inventory copies |
| Provider families | `integrations.sdk`, `rmm_base`, `mdm/providers`, `backup_monitoring/providers`, `netconfig/adapters`, `security_alerts/adapters` + `capabilities.py` | a new provider base class |
| Customer scope | `threat_exposure/access.py`, `accounts.permission_utils`, `psa.visibility.is_msp_staff` | `is_staff` checks |
| Switches | `ThreatExposureSettings.FEATURE_SWITCHES`, `access.feature_enabled` | `MODULE_SWITCHES` entries |
| Jobs | `ScheduledTask` + `COMMAND_TASKS` + `jobs.SCHEDULED_TASKS`; one core migration in stage A | per-agent core migrations |
| HTTP | `core/safe_http` (+ new streamed download), `providers/base._create_session` retry pattern | raw `requests` |
| Credentials | `vault/secret_fields.EncryptedTextField` / `SealedTextField` | plaintext JSON |
| Files | `imports/services/tabular.read_tabular`, `files/upload_rules.check_file`, encrypted `staging_storage`, defusedxml | new upload path |
| Webhooks | `api_access/webhook_guard` + `security_alerts` receiver chain + `events/ingest_limits` | new HMAC code |
| HTML | nh3 `contracts/sanitize.clean_html` (or a stricter text-only variant) | regex stripping |
| CSV | `core/csv_safe` | `csv.writer` on user data |
| Notifications | `events.OperationalEvent`, `accounts.digests.hold_for_digest`, `core/webhook_sender`, `core/notifications`, `psa/routing` `OnCallShift` / `AlertMaintenanceWindow` | a parallel mailer |
| Tickets | `remediation.create_ticket` (+ `psa/routing` rules), SLA via `Ticket.save` | `Vulnerability.create_remediation_ticket` |
| AI | `threat_exposure/ai/core.py` → `psa_ai.services.policy_call`, `AIDraft` | direct provider calls |
| Reports | `report_builder.register_provider`, `report_pdf`, `reports.generators.register_report_type`, `audited_export` | a new PDF stack |
| Saved views | `core.SavedView` + `core.workspace.SAVED_VIEW_LISTS` | a new saved-filter model |
| Customer 360 | `register_section`, `overview.SECTION_GROUPS`, inclusion tags | — |
| Version compare | 118.25 `parse_version` (generic), `packaging` (PEP 440) | a third ad-hoc comparator |
| Lifecycle | `Asset.vendor_end_of_life` / `_support`, `hardware.EquipmentModel` dates | duplicate EOL fields on assets |

## D. Overlap rules with 118.24 / 118.25 (so nothing is duplicated)

1. **118.24 adapters stay the control-evidence path.** Phase 119 adds technology evidence beside them. An adapter may
   produce both (119.4 lets one adapter declare several capabilities); the writers are separate (`runner.apply` for
   controls, `inventory.writer.apply` for technology). Both share the source health line (`AdapterRun.sources`),
   which 119.4 extends rather than copies.
2. **`SECTION_18` becomes data.** 119.4 replaces the display tuple with `CapabilityDeclaration` rows seeded from it
   (same names, states mapped: available → fully / partially implemented, partial → partially implemented, planned →
   planned). The registry page shows the new matrix.
3. **118.25 `intel.inventory()` is replaced by a read of current `InventoryObservation` rows** (119.10), once 119.5 has
   written them for the same three sources. Until then it keeps working. The return shape (dict items) is kept, so
   `correlate_org` callers are unchanged.
4. **118.25 `Advisory` keeps its manual / import / assets_vulnerability rows.** Feeds add rows with `intel_source` set.
   `Threat` groups them. Matches move from per-advisory to per-threat keys with a data migration that keeps manual
   statuses (118.25 `manual_status`, `manual_note`, `manual_by`).
5. **The 118.25 job `threat_exposure_intel` remains the correlation task id** (aliased by `ti_correlate`), so the
   Scheduler page history is kept.
6. **The 118.25 switch `threat_intel_enabled` is the "Threat intelligence module" switch** of spec §23. No new module
   switch.
7. **The 118.25 permissions** (`threat_view_details` to view, `threat_manage_findings` to record status,
   `threat_manage_integrations` for the store) are refined by PROGRAM §6. Existing holders keep working through role
   defaults.
8. **118.27 is untouched.** Threat intel affects the health score only through the stored `ScoreResult`.

## G. Overlap with other roadmap phases (no duplication)

| Phase / item | Overlap | Rule for Phase 119 |
|---|---|---|
| **84.1 Connector SDK** (planned): polling with checkpoints, pagination, rate limits, backoff, retries, token-expiry warnings, health checks, conformance against recorded fixtures, Monitoring Health Standard telemetry (82.7) | Same as the 119.4 connector interface. | **One SDK.** 119.4 builds the read-only pull-connector base to 84.1's acceptance criteria, including 82.7 source-health telemetry. 84.1's bullet is annotated "delivered by 119.4" when it ships. 119.4 does not build a second base. |
| **84.2 Generic receivers** (planned): signed webhook receiver with replay protection; TLS syslog collector | 119.21 authenticated webhooks. | 119.21 builds the generic signed webhook on `api_access/webhook_guard` and annotates 84.2 partial (webhook part). The syslog collector stays in 84.2. |
| **84.3 Connection administration** (partial) | Capability labels (`security_alerts/capabilities.py`). | 119.4's `CapabilityDeclaration` generalises those labels. Security vendor connections keep their pages. |
| **84.4–84.7 vendor batches** (planned): Wazuh, Sentinel, OPNsense, pfSense, Defender for Endpoint, CrowdStrike, SentinelOne, Splunk, Elastic, Graylog, QRadar, Sophos, Huntress, Fortinet, Palo Alto, SonicWall, Entra, Okta, Duo, Google Workspace, cloud security services, Defender for Office 365, Proofpoint, Mimecast, Tenable, Qualys, Greenbone | The native connectors spec §4 asks for. | **Native vendor API connectors are Phase 84's.** 119.24 / 119.25 do not build parallel clients. They add the technology-inventory capability (installed software, versions, firmware, protection state) to existing connections now, and to each Phase 84 connector as it lands, declaring capabilities in the 119.4 registry. 119.23 is file import of scanner exports, which complements the 84.7 scanner APIs. |
| **84.8 ExploitHound / MailThreatZero** (planned) | Agit8or vulnerability findings. | Optional peers through the same interface; never required (119.26 rules). |
| **85 Operations Center, alert triage and correlation** (planned) | Intelligence alerts in a triage console. | 119.17 projects alerts into `events.OperationalEvent`, so Phase 85 shows them without a second alert store. |
| **82 Shared operational event layer** (in progress): `OperationalEvent`, `SourceHealth`, 82.7 source-health telemetry | Feed and integration health. | Feed and connector health is also written as 82.7 source health, so one health vocabulary exists. `IntelFetchRun` keeps the per-run detail. |
| **61 / 95 import framework** (plan, review, apply, rollback; `imports/services/tabular`, staging storage, 95.1 guarantees, 95.4 value and field mapping) | 119.20 mapping wizard, dry run, duplicates, errors, history. | Reuse the services (`read_tabular`, encrypted staging, `check_file`, the 95.1 guarantees as acceptance criteria), not the models. Those models target Clientst0r records with rollback of created rows, while 119.20's target is append-only observations that supersede rather than roll back. So 119.20 keeps its own small `ImportRun` / `MappingTemplate`, and copies the 95.4 mapping UI pattern. |
| **63.20 NinjaOne sign-in that works** (not started) | NinjaOne token expiry (G5). | Stays in 63. 119.5 only shows stale or disconnected. |
| **109.4 Google Workspace inventory** (not started) | Google Workspace users and security data. | Stays in 109. 119.24 consumes it when it lands. |
| **117 security remediation** (in progress) | AI security, authorization inventory, dependency floors, Rem0te contract. | 119 follows 117's rules: authz inventory, no new dependency without the floor process, never activate the proposed Rem0te capability. |

## E. Things that cannot be verified here (backlog)

- **Live vendor testing.** No credentials and no sandbox tenants; owner rule: test locally, no VMs.
- **NinjaOne OAuth refresh** (63.20).
- **Vendor APIs for about 35 vendors** (PROVIDERS.md backlog).
- **Rem0te `security_findings_v1`, OPNMGR and m0nitor contracts.** Needs Rem0te-side agreement.
- **Install-wide AI policy.** Owner decision (G11).
- **New third-party Python libraries** (feedparser, univers, cpe). Each needs owner approval through the Phase 117
  dependency-floor process. The plan assumes stdlib + defusedxml parsing of RSS / Atom / CSAF and an in-house version
  scheme module, so no new dependency is required.
- **News site terms** for most publishers (SOURCES.md "Still unverified"). News is metadata-only, and SANS ISC is shipped
  disabled pending administrator acceptance.

## F. Coordinator actions before stage A

1. Renumber the 118.25 build's migrations (B8) and merge 118.25 / 118.27 into `dev/tea-118`.
2. Decide whether B1–B3 go out as a 118 follow-up release first (recommended: B1 and B3 are small, and B3 is a §25
   issue already in a shipped page).
3. Create `dev/ti-119`, land 119.1 (docs + roadmap + inventory) as the stage A base.
