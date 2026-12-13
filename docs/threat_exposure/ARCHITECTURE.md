# Threat & Exposure Assessment — architecture (Phase 118)

Owner: roadmap [Phase 118](../ROADMAP.md#phase-118). Specification: [REQUIREMENTS.md](REQUIREMENTS.md).
Requirement status: [CHECKLIST.md](CHECKLIST.md). This document is the 118.1 review and design. Later
sub-items extend it in the same commit as their code.

Rules that hold everywhere:

- **Higher score means higher risk.** Scores run from 0 (minimal) to 100 (maximum). Improvement means the score
  goes down. Coverage, completeness and confidence are percentages where higher is better, and they are never
  shown as risk scores.
- **Unknown is neither secure nor a confirmed failure.** An empty or insufficient assessment has no score
  (`NULL`) and shows "Insufficient data". It is never stored or shown as 0.
- **Risk acceptance never lowers the technical score** and never suppresses a critical override.
- **The engine computes every score.** No LLM sets a score, finding, evidence or verification. An optional AI
  adjustment is bounded, labelled, audited and stored apart from the engine score.
- **No offensive scanning, exploit testing or probing.** The module reads only documented inventory and
  authorized, read-only integration data.
- **The module is off by default.** Turning it off hides it and stops its jobs, and keeps every record.
- **The threat risk score is independent of the customer health score.** The two run in opposite directions.
  118.27 adds an optional, configurable contribution.

## 1. Review of the existing implementation and the reuse map

Phase 118 links to these records. It never copies them.

| Area | What exists (module path) | How Phase 118 uses it |
|---|---|---|
| Customer 360 | `customer360/sections.py` `register_section(key, title, icon, template, order, visible, context, group, show_tab)`. Sections register from `register_*.py` modules or from an `AppConfig.ready`. Groups: profile, environment, business, operations, quality. Overview: `accounts/client_workspace.py` `overview()` KPIs; inclusion tags in `templates/accounts/workspace/_overview.html` (for example `client_health_panel`). Access: `customer360/access.py`, `customer360/secbak_access.py`. | 118.16 registers a "Threat & Exposure" section from `threat_exposure.apps` and adds an overview inclusion tag (compact risk summary). `visible()` must be cheap and read only stored results. |
| Customer 360 security profile | `customer360/models/security.py`: `SecurityControl` (per customer and area: requirement, configured state, verification, `evidence_document`), `SecurityException`, `SecurityAssessment`. `customer360/security_observed.py` `observations_for(org)` builds observations at display time from security vendor connections, SIEM endpoints, RMM data, M365 cached data and software policies. | Control definitions carry `customer360_area`. The adapter (118.24) reads the documented and verified state of that area as a `clientst0r_record` observation, so nobody enters it twice. `RiskException.legacy_security_exception` links a formal acceptance to an existing Customer 360 exception. `security_observed` is the first observation source. |
| Customer profile | `customer360.CustomerProfile` (industry, business type, employee count, account manager). Counts of locations, assets and vendor accounts are computed. Assigned technicians: `psa.CustomerTechnicianPreference`. | The business profile stores only fields that no other record holds. Industry, business type and employee count are read from `CustomerProfile`. The counts of locations, endpoints, servers and vendors are computed by the adapter. |
| Health score | `health_score/`: 0–100, **higher is healthier**. Signals are registered with `@health_score.registry.signal(dimension, key, ...)`. Weights are in `HealthScoreConfig`. `CustomerHealthSnapshot.client`. | Kept independent. 118.27 registers an optional signal in the `security` dimension that converts the risk score to the health direction (`100 - risk`) and is off by default. |
| Existing exposure score | `security_alerts/exposure.py` `compute_exposure_score(org)` (0–1000, alert-driven), cached on `Organization.exposure_score`; the "Threat Overview" page `security_alerts:threat_overview`. | Different measure (alert pressure). It is not reused as the risk score. Its open alerts and incidents feed observations (118.13 / 118.24). Phase 118 uses the URL prefix `/threat-exposure/` and the namespace `threat_exposure`, so nothing collides with it. |
| Compliance | `compliance/` frameworks, checklists and evidence packs (`compliance_evidence` permission, `compliance/views.py:_user_can_access_pack`). Items have an `evidence_link` URL only. | Templates never claim compliance. 118.14 links governance answers to framework enrolment where one exists. |
| Readiness | `readiness/scoring.py` `evaluate(org)`, `readiness/c360.py`. | Documentation gaps are an input to completeness (118.15). |
| Assets | `assets.Asset` (os, EOL, firmware, warranty), `assets.Service` (criticality low / medium / high / critical), `assets.Relationship` (dependencies), `assets.Vulnerability` (cve, `create_remediation_ticket`), `assets.SoftwarePolicy`, `assets.Contact`. `assets.Vendor` is a global catalog. | Criticality ratings point at assets, services, locations, vendor accounts and processes. `Service.criticality` is read through `vocab.SERVICE_CRITICALITY_MAP` unless a rating overrides it. Dependencies stay `Relationship` rows. 118.25 correlates against `Vulnerability`. |
| Applications and hosting | `customer360.BusinessApplication` (one-to-one with `assets.Service`; hosting, server assets, dependencies), `customer360.CloudService`, `customer360.HostingService`, `customer360.CustomerHostname` (fqdn, TLS expiry), `customer360.CustomerVendorAccount`. | `ExternalService` links all of them by foreign key or many-to-many. |
| Domains, DNS, certificates | `customer360.CustomerDomain` (SPF, DKIM, DMARC, MTA-STS, DNSSEC), `DomainObservation`, `DomainFinding`; hostnames above; `monitoring.WebsiteMonitor` (certificate data); `monitoring.Expiration`. The `assets/domain_models.py` `Domain` and `SSLCertificate` classes are not installed models, so they are not used. | External services link domains, hostnames and website monitors. Email controls (118.10) read SPF, DKIM and DMARC from `CustomerDomain` and `DomainFinding`. |
| Network | `monitoring.VLAN`, `monitoring.Subnet`, `netconfig.ConfigBackup`, `network_discovery`, `customer360.VPNConnection`, `customer360.HAGroup`. There is no firewall or NAT model. | Zones are `monitoring.VLAN`. The firewall is an `assets.Asset` (`ExternalService.firewall_asset`). Firewall and NAT rules are documented as text on the service. Configuration backups come from `netconfig`. |
| RMM, M365, MDM | `integrations.RMMDevice` (`raw_data`; facts through `integrations/rmm_fields.py`; visibility through `integrations/rmm_visibility.py`), `integrations.M365Connection.cached_data`, `mdm.MdmDevice` (compliance, encryption). | 118.8 and 118.24 adapters turn them into observations: coverage numerators and denominators and protection ladder states. RMM visibility rules (`can_see_rmm_data`) apply to what is shown. |
| Backups | `backup_monitoring` (`BackupJob`, `ProtectedSystem`, `AssetBackupCoverage`, `RestoreTest`), `customer360.BackupPlan`, `customer360.DisasterRecoveryPlan`, `customer360/backup_coverage.py`. | 118.12 reads coverage and restore tests. Backup success and restore success stay separate controls. |
| Security alerts | `security_alerts.SecurityAlert` and `SecurityIncident` (customer match `Q(client_org=c) \| Q(organization=c, client_org__isnull=True)`). | Active incidents feed the `active_compromise` override and the incident timelines (118.13). |
| Reports and PDF | `reports/pdf_export.py` `render_pdf(title, subtitle, kpis, tables, filename)` (ReportLab), `reports/generators.py`, `ReportTemplate`, `ScheduledReport`, `GeneratedReport`. The Business Overview lives in `executive/`. There is no QBR model; the AI QBR prompt is in `customer360/intelligence.py`. | 118.23 builds the Security & Risk report on the existing generator and PDF helper, and adds a section to scheduled and QBR-style reports. |
| PSA | `psa.Ticket` (`organization`), `psa.Project` and `psa.Quote` (`client_org` = the customer). There is no generic ticket service; the patterns to follow are `backup_monitoring/tickets.py`, `readiness/tickets.py` and `customer360/roadmap_conversions.py` (`to_ticket`, `to_project`, quote conversion in `views_finance.py`). | `Finding.ticket`, `Finding.project` and `Finding.quote` are foreign keys. 118.17 follows the `roadmap_conversions` pattern with select_for_update deduplication and skips customers with an external PSA. |
| Onboarding | `onboarding/registry.py` `register_step(StepCls, kinds=..., after=..., before=...)`. The new-customer sequence is in `onboarding/steps/core.py` (`customer`, `locations`, ..., `rmm`, `backup_monitoring`, ...). | See section 9: the assessment wizard registers its steps there (118.15). |
| Permissions | `accounts/permission_registry.py` (one entry per `RoleTemplate` boolean), `accounts/role_seeds.py` (built-in definitions with seed versions), `accounts.models.derive_legacy_flags` (simple roles), `accounts/group_features.py`, `accounts.permission_utils` (`user_has_org_perm`, `orgs_with_perm`, `has_perm_for_org`, `staff_holds_everywhere`), `accounts.scope`, `core.tenancy`, `psa.visibility.is_msp_staff`. | Section 4 below. |
| Module switches | `core.modules.MODULES` (Settings → Modules → Optional modules), `core.feature_gates` (`MODULE_SWITCHES` are the always-on switches; `require_feature`, `gate_patterns`, `TASK_SWITCHES`). | Section 5 below. |
| Scheduler | `core.models.ScheduledTask` (`TASK_TYPES`, defaults in `get_or_create_defaults`), `core/management/commands/run_scheduler.py` `COMMAND_TASKS`, `task_allowed`. | Section 6 below. |
| Audit | `audit.models.AuditLog.log(...)`; `audit/guard.py` `require_audit` (write-first for sensitive operations). | `threat_exposure/audit.py` `record()`. Exports and reports (118.23) use `require_audit`. |
| Secure files | `files.Attachment` (private, served through `core/media_views.py` `MEDIA_REGISTRY`), `files/upload_rules.py` `check_file`, `docs.Document`. | Evidence links `files.Attachment` or `docs.Document`. The module adds no FileField of its own, so `MEDIA_REGISTRY` needs no entry. |
| Design system | `docs/ux/SHARED_DESIGN_SYSTEM.md`, `--cs-` tokens, `{% page_header %}`, `ui-badge`, `ui-table-wrap`, `core/_empty_state.html`; CSP nonces on inline scripts. Navigation is `core/navigation.py`; `core.tests.test_nav_reachability` and `test_settings_menu` check it; `core/guide_coverage.py` requires a guide for every new navigation section. | Risk bands use text labels next to colour. The settings page sits in Settings → Modules, so no new navigation section is needed before 118.16 and 118.19 add one, together with its guide. |

## 2. Data model (`threat_exposure` app)

Every customer-scoped model inherits `CustomerScoped`: `organization` (FK `core.Organization`, CASCADE), `created_at`,
`updated_at`, `created_by` and `updated_by`, with `OrganizationManager`. `check_same_customer()` refuses links to
records of another customer.

The models that hold answers or values also inherit `Provenanced`:
- `provenance`: unknown / manual / customer_self_reported / integration_observed / ai_suggested / technician_verified
- `provenance_sources` (JSON list of `{type, id, label}`; required for `ai_suggested`)
- `provenance_at`, `confirmed_by`, `confirmed_at`

Install-wide reference data has no customer. An install serves one MSP, and an Organization is a customer.

### Install-wide configuration (`models/config.py`)

| Model | Fields | Notes |
|---|---|---|
| `ThreatExposureSettings` (pk=1) | one boolean per `FEATURE_SWITCHES` entry (section 5), `ai_adjustment_mode` (off / suggest / auto, default off), `ai_adjustment_max_points` (0–25, default 10), `unknown_treatment` (pessimistic / conservative / neutral, default conservative), `insufficient_completeness` (25), `insufficient_confidence` (15), `provisional_completeness` (70), `provisional_confidence` (50), `default_freshness_days` (90), `reassessment_interval_days` (365), `evidence_retention_days` (1095) | `get()` returns an unsaved default when no row exists. The thresholds carry the engine's `ScoringModel` field names and defaults. |
| `ScoringConfig` (pk=1) | `category_weights` (all 13 categories, whole numbers, total exactly 100), `band_thresholds` (Minimal 0, Low 20, Moderate 35, Elevated 50, High 70, Critical 85; strictly increasing), `revision` | `revision` goes up on every saved change and is stored with results and snapshots, so a methodology change can be told apart from a posture change. |
| `CriticalOverrideRule` | `key`, `condition`, `floor`, `remediation`, `enabled`, `suppressed_by_compensating`, `is_builtin` | The engine's `OverrideRule` field for field (`to_engine()`). Seeded from the engine's `DEFAULT_OVERRIDE_RULES` (the 7 defaults of section 15). |
| `IndustryTemplate` | `key`, `name`, `description`, `category_weights` (empty means the install weights), `band_thresholds`, `control_overrides` (`{control_key: {applicability, weight}}`), `review_interval_days`, `regulatory_notes`, `is_builtin`, `is_active`, `sort_order` | Seeded with the 13 templates of section 4. A template is a starting point and never a compliance claim. |
| `ControlDefinition` | `key`, `category`, `group`, `title`, `description`, `guidance`, `applies_when` (applicability facts), `default_scope`, `weight` (1–10), `measures_coverage`, `uses_protection_ladder`, `customer360_area`, `critical_override`, `detail_schema`, `model_version`, `is_builtin`, `is_active`, `sort_order` | 347 built-in controls, seeded from the specification's lists for the 13 scored categories plus governance (`threat_exposure/seed_data.py`). |

Applicability facts (`vocab.APPLICABILITY_FACTS`) include `has_external_services`, `uses_m365`, `has_remote_access`,
`has_wireless`, `handles_regulated_data` and others. A control applies unless one of its facts is known to be false.
An unknown fact keeps the control applicable, so a missing answer never hides a control.

### Customer data (`models/customer.py`, `controls.py`, `exposure.py`, `findings.py`, `history.py`)

| Model | Key fields | Links to existing records |
|---|---|---|
| `Assessment` | status (draft / in_progress / in_review / approved / expired / archived), template, lead_technician, assigned_technicians, started_on, due_on, completed_at, approved_at/by, next_review_on, expires_on, source (manual / onboarding / scheduled / ai_draft), notes | `IndustryTemplate`, users |
| `BusinessProfile` (one per customer, Provenanced) | remote employees, operating hours, after-hours needs, regions, application and employee access countries, travel, customer-facing technology, revenue dependency, continuity, maximum downtime, downtime cost, seasonal needs, IT resources, MSP / customer / shared responsibilities, security budget, cyber insurance (yes/no/unknown, carrier, coverage, renewal), regulatory requirements | Reads `CustomerProfile` (industry, type, employees) and computed counts; `industry_template` |
| `DataClassificationRecord` (Provenanced; unique per customer and class) | classification (13 classes), present (unknown allowed), residence, backup locations, access, external sharing, encryption, retention, impact of disclosure / destruction / unavailability | `applications` → `assets.Service`, `systems` → `assets.Asset` |
| `BusinessProcess` (Provenanced) | name, description, maximum downtime | services, assets, locations, `customer360.CustomerVendorAccount` |
| `CriticalityRating` (Provenanced) | criticality (mission critical … low impact), rationale | exactly one of asset / service / location / vendor account / process (check constraint); at most one rating per target |
| `ControlAssessment` (Provenanced) | control, scope (customer / location / zone / service / remote workers / asset / population) with `scope_key`. The engine's `ControlResult` fields: `state` (the technical state: the 12 states of section 15 except accepted risk), coverage numerator / denominator (check: numerator ≤ denominator), `enforcement`, `protection_states` (list of ladder steps reached), `evidence_confidence` (0–1), `evidence_source`, `observed_at` (gives `evidence_age_days`), `freshness_limit_days`, `source_connected`, `compensating`, `accepted_risk` (a flag; the technical state is kept and passed as `underlying_state`), `justification` (required for not applicable). Also who marked it not applicable, last verified and by whom, evidence summary and `detail` (category JSON). `to_control_result()` returns the engine input; `display_state` reads stale like the engine. | `assessment`, `locations.Location`, `monitoring.VLAN` (zone), `ExternalService`, `assets.Asset`, `RiskException` |
| `Observation` (append-only) | source (manual / customer self-reported / technician verification / integration / Clientst0r record), adapter key, observed at, last successful sync, raw status, raw payload (stored redacted), normalized status, confidence, confirmed or estimate, fresh until, evidence reference, superseded by | control, control assessment, `assets.Asset`, external service, `docs.Document`, `files.Attachment` |
| `ValueConfirmation` (immutable) | target (content type and id), from / to provenance, sources, bulk batch id, note | the confirmed record |
| `ExternalService` (Provenanced) | the general, hosting and network fields of section 5; the engine's `Scope.exposure` (internet-facing, partner, remote access, internal, isolated; default internet-facing) and `Scope.public_access_purpose` (worldwide public, customer-facing, employees only, partners only, vendor access; empty = not documented); justification; support status and end of life; responsibilities; ports, public IPs and countries as JSON; cached `risk_score` (NULL = not scored), `risk_scored_at`, `risk_model_version`; `detail` | contacts (owners), vendor account, technician, location, `customer360.HostingService`, `CloudService`, `BusinessApplication`, `assets.Service`, assets, `CustomerDomain`, `CustomerHostname`, `monitoring.WebsiteMonitor`, firewall asset, `monitoring.VLAN`. External safeguards are `ControlAssessment` rows with `scope_kind='service'`. |
| `Finding` | `uid` (UUID), `dedup_key` (unique per customer; the engine's `Finding.dedup_key`), title, description, category, severity, risk contribution, business impact, evidence, detection source, first identified, last observed, responsible technician and party, remediation, labour, one-time and monthly cost, target date, status (13 workflow statuses; `vocab.FINDING_ENGINE_STATUS` maps each to the engine's open / reopened / in progress / resolved unverified / remediated verified / false positive, and accepted risk keeps counting), resolution evidence, verified at/by, resolved at, reopened count | control, control assessment, external service, override rule, assets, locations, observations, `psa.Ticket`, `psa.Project`, `psa.Quote`. Remediated only with `verified_at`. |
| `RiskException` (never deleted) | identified risk, business impact, remediation, estimated cost, decision (8 statuses), decline reason, compensating controls, customer representative, technician, approved / accepted / expires / next review dates, acknowledgement (name, time, IP), correspondence, revoked at/by/reason | finding, `customer360.SecurityException`, assets, `assets.Contact`, `docs.Document` |
| `CustomerThreatSettings` | per-customer overrides: `ai_adjustment_mode` (empty = inherit), `ai_adjustment_max_points` | — |
| `ScoreResult` (append-only) | the engine's `AssessmentResult`: model version (`tea-2026.1`), config revision, inputs hash (`inputs_fingerprint`), `engine_score` (NULL = insufficient data), inherent score, residual estimate, uncertainty low / high, band and technical band, completeness, confidence, insufficient_data, provisional and its reasons, override floor, breakdown ("Why this score?"), adjustment and the engine's adjustment status, applied adjustment, clamped, `final_score`. `from_engine()` builds a row from a result. | assessment, `ScoreAdjustment` |
| `ScoreAdjustment` | the engine's `ScoreAdjustment` input (points, reason, source, decision pending / accepted / rejected / reverted, model version, prompt version, decided by / at, cited records, `based_on` fingerprint; `to_engine()`), plus the mode at proposal, engine score, max points, override floor, the stored status (proposed / accepted / rejected / auto_applied / reverted / stale) and `final_score` (bounded on save) | result |
| `AssessmentSnapshot` (immutable: save after create and delete both raise) | kind (daily / weekly / monthly / manual / before / after remediation / QBR / incident), reason, model version, config revision, engine / inherent / final score, the adjustment copied field by field, completeness, confidence, insufficient_data, change kind (posture / methodology / both / initial), payload JSON and its SHA-256 | assessment, result, previous snapshot |
| `BackupSystemRecord` (118.12, Provenanced) | one critical system or application (exactly one of asset / application, or a name): product, owner, frequency, retention; yes / no / unknown for monitored, alert delivery, encrypted, immutable, offline, offsite, geographic separation, separate credentials, admin MFA, network isolation; RPO / RTO (when no DR plan holds them); backup job and restore test recorded by hand (only when no monitoring exists); full DR test; procedures and dependencies; coverage decision and the recovery gap (required when not covered) | `assets.Asset` / `assets.Service`, `customer360.BackupPlan`, `backup_monitoring.ProtectedSystem`, `docs.Document`. Monitoring jobs, restore tests, plans and DR objectives are read, never copied (`threat_exposure/resilience/backup.py`). |
| `IncidentRecord` (118.13) | links one `security_alerts.SecurityIncident` (title, severity and status are read from it) or records a standalone incident; summary, `confirmed_compromise` with evidence, who confirmed it and when; risk change note | applications (`assets.Service`), assets, controls, findings, `psa.Ticket`, `AssessmentSnapshot` (before / after) |
| `IncidentTimelineEvent` (118.13) | milestone (the 14 of section 13), time, certainty (confirmed / estimated / unverified), evidence source, reference, note; `derived_key` for milestones derived from the security incident | `docs.Document`, `files.Attachment`, `security_alerts.SecurityIncidentEvent` / `SecurityAlert` |
| `CategoryApplicabilityDecision` (`models/recalc.py`; one model for every area) | a whole scored category not applicable at a customer: category, justification (required), status (pending / approved / rejected / revoked), `requested_by`, `decided_by` / `decided_at`, decision note; at most one pending or approved row per customer and category (`te_catna_one_open`); never deleted (revoke keeps history); `to_engine()` gives the engine's `CategoryApplicability` | — |

Indexes cover each customer-scoped query: organization with status, severity, category, state, control and
time.

**Design for extension.** The core is typed. Category-specific detail goes in `ControlAssessment.detail` and
`ExternalService.detail`, described by `ControlDefinition.detail_schema`. When a category needs its own list of
records, the category agent adds a small model (for example a remote access method in 118.9, an incident timeline
in 118.13, a filtering category policy in 118.6) that inherits `CustomerScoped` / `Provenanced`. Such a model
links back to `ControlAssessment` or `ExternalService` and never duplicates an existing record. New built-in
controls are added by a data migration that calls `seed_data.seed` after the catalog is extended. Keys are never
renamed.

## 3. Feeding the scoring engine (118.3 adapter)

The engine in `threat_exposure/scoring/` (118.3) is pure: plain data in, plain data out, no database. The adapter
(`threat_exposure/inputs.py` `build_inputs(org, as_of)`, built with 118.4 / 118.5; 118.24 adds integration
observations) turns the models into engine inputs, and `threat_exposure/recalc.py` `recalculate(org)` stores the result:

1. **Facts.** Computed from existing records and the business profile: counts of locations, assets and servers,
   M365 connections, external services, remote access, vendors and regulated data classes. A fact that cannot be
   established is `None` (unknown).
2. **Configuration.** `ScoringConfig.category_weights` (or the assessment template's weights),
   `band_thresholds`, enabled `CriticalOverrideRule`s, `ThreatExposureSettings.unknown_treatment` and the
   thresholds, plus `config_revision`.
3. **Controls.** For every active `ControlDefinition` that applies under the facts and the template overrides: the
   customer's `ControlAssessment` rows. Missing rows count as unknown. Each row passes on its technical `state` (an
   accepted risk becomes `state=accepted_risk` with the technical state as `underlying_state`, so it never earns
   credit), coverage, protection ladder, evidence confidence and source, provenance, evidence age and freshness
   limit, whether the source is connected, the scope and its criticality (`CriticalityRating`, else `Service.criticality`), and whether the scope is
   internet-facing (external service).
4. **Exposure and impact.** External services with exposure, public-access purpose, required countries and criticality. This makes the
   scoring context-aware: a public website meant for worldwide access is not penalised for having no geographic
   restriction. Data classification impacts and business profile dependency are also passed on.
5. **Evidence.** The newest unsuperseded observation per control and scope: source, confidence and freshness. A
   disconnected adapter adds nothing and never turns a control healthy.
6. **Override triggers.** Confirmed conditions only: an open `SecurityIncident`, a control with
   `critical_override` that is missing or failed and confirmed, and so on.
7. **Exceptions.** Passed only so the output can list them. They never change the technical inputs.

**Inputs from 118.12-118.14** (`threat_exposure.resilience`; each function is a pure read for one customer):

| Function | Returns | Adapter use |
|---|---|---|
| `engine_incidents(org)` | `tuple[scoring.Incident]`, sorted by id | `AssessmentInputs.incidents`. Every `IncidentRecord` (`incident-record:<pk>`; status read from the linked security incident: open / investigating → active, contained → contained, resolved / closed → resolved; `confirmed_compromise` only when a holder of `threat_verify_controls` confirmed it with evidence) plus every open `SecurityIncident` nobody has linked (`security-incident:<pk>`, always unconfirmed: it raises likelihood, never the override). An unresolved confirmed compromise triggers `active_compromise` (floor 100). Scope is customer-wide (`scope_id=None`). |
| `engine_applicability(org)` | `tuple[scoring.CategoryApplicability]` | Delegates to `threat_exposure.applicability.engine_applicability`, which `build_inputs` calls directly: only approved category decisions (`applicable=False`, justification, approver's username). Pending, rejected and revoked requests never reach the engine. |
| `governance_factors(org)` | `GovernanceFactors` | `facts` (`has_locations`, `has_server_room`, `has_vendors`: True when records show it, else absent = unknown) merge into the applicability facts; `data_sensitivity_floor` (5 for PHI, payment card or government data, 4 for other regulated classes) is the minimum for `CustomerProfile.data_sensitivity`; `required_controls` (template `control_overrides` marked required, controls whose Customer 360 security area is required, regulatory and insurance controls) count as expected in `expected_controls`; `review_interval_days`, `review_reasons` and `next_review_due` set `Assessment.next_review_on` and the reassessment reminder (the shortest of the install interval, the industry template, 180 days for regulated customers and the customer's own "Security review schedule" answer, `ControlAssessment.detail['interval_days']`; due 60 days before a recorded cyber insurance renewal when that is sooner); `regulated`, `regulations`, `cyber_insurance` and `sources` are shown in "Why this score?". How `build_inputs` applies them: `merge_governance_facts` fills only facts the profile leaves unknown; `control_applies(..., required)` makes a required control applicable whatever the facts say (template `not_applicable` still removes it); `engine_profile` raises `data_sensitivity` to the floor; `recalc.recalculate` stores the factors as `breakdown['governance']` and `recalc.apply_review_schedule` writes `computed_review_due` (last completed assessment + interval, or 60 days before the insurance renewal when sooner) to the latest `Assessment.next_review_on`, only ever bringing it forward. |

Governance controls are unweighted (`vocab.UNSCORED_CATEGORIES`); they act only through these factors. The backup,
monitoring, physical, third-party and human controls are ordinary `ControlAssessment` rows. The backup control
`backup-recoverable-backups-for-critical-systems` carries the override key `no_recoverable_backups_critical`: its
pre-fill is `missing` (not covered) or `failed` (latest restore test failed) as soon as one critical system is
confirmed unrecoverable, `verified_effective` only when every critical system is covered and passed a current restore
test, and stays unknown otherwise, so unknown never triggers the floor. A successful backup job and a successful
restore test are separate controls (`backup-recent-successful-backup` / `backup-no-failed-backups` from backup
monitoring, `backup-restore-tested-recently` / `backup-restore-test-succeeded` from restore test records).

**Pre-fill (118.12-118.14).** The area pages (`/threat-exposure/<org>/backup|monitoring|governance/`) show a
suggestion per control read from local records (backup monitoring, Customer 360 backup and DR plans, network
configuration backups, security vendor connections, SIEM endpoints, RMM connections, alert rules and SLA policies,
physical security systems, vendor accounts and their verification, the business profile, security assessments and
exceptions, support policy, compliance enrolment). "Apply" writes them as `integration_observed` (synced data, with
`source_connected` false when the source stopped reporting) or `manual` (documentation records), with the source
records in `provenance_sources`, an observation and an audit entry. It never overwrites an answer a person entered;
only rows it wrote itself (`detail['prefill']`) are refreshed. The awareness training, cyber insurance and
regulatory areas of the Customer 360 security profile are left to the 118.24 adapter (`customer360_area`), so
nothing is counted twice.

The configuration maps to the engine's `ScoringModel` through `threat_exposure.models.config.build_scoring_model()`
(weights, bands, override rules, unknown mode, data sufficiency thresholds and the effective AI adjustment mode and
maximum from `threat_exposure.adjustments.effective_ai_adjustment(org)`). Each control row maps to a `ControlResult`
through `ControlAssessment.to_control_result()`, each external service to a `Scope` (`exposure`,
`public_access_purpose`, criticality through `vocab.CRITICALITY_LEVEL`), and each finding to the engine's `Finding`
(`dedup_key`, status through `vocab.FINDING_ENGINE_STATUS`).

Implementation notes (118.4 / 118.5):
- Every applicable catalog control without a row is passed as Unknown: customer-wide, or once per active external
  service for service-scoped controls. The public remote desktop control applies only to remote desktop, RD Gateway
  and remote application services. Template control emphasis `not_applicable` removes a control; `weight` sets its
  importance.
- Control keys the engine knows by a generic kind are mapped (`inputs.CONTROL_KINDS`: geographic restriction,
  geographic allowlisting, source IP restriction), so a `worldwide_public` service is not penalised for them.
- Evidence age is left to the engine (`observed_at` and `as_of`), which keeps `inputs_fingerprint` stable.
- Category not applicable has one model (`CategoryApplicabilityDecision`) and one service
  (`threat_exposure/applicability.py`), described below. Only approved decisions reach the engine.
- Incidents come from callables registered in `inputs.INCIDENT_SOURCES`; 118.13 registers
  `resilience.engine_incidents`. Threat-intel matches come from `inputs.INTEL_SOURCES` (118.25: `intel.engine_matches`).
- There is one adapter. `coverage.engine_map.build_inputs(org, areas)` is a slice of `inputs.build_inputs`
  narrowed to the categories of some areas (no incidents or intel), used by the area pages and tests.
  `network.engine_controls` / `engine_scopes` list stored rows for display. Neither feeds the stored score.
  Every page writes the same `ControlAssessment` rows (one per control and scope), so no category is counted
  twice. Coverage and the protection ladder pass through `to_control_result()`. Asset rows of servers and
  administrator populations default to criticality 4 unless a `CriticalityRating` says otherwise. Endpoint
  finding candidates (`Observation` rows) are never engine inputs; 118.17 turns them into findings.

**Category not applicable** (`threat_exposure/applicability.py`, used by the profile page, the identity /
endpoint / email / cloud pages and the backup / monitoring / governance pages):
- `request_na(user, org, category, justification)` needs `threat_edit_assessments` and a justification. It
  refuses a second open (pending or approved) decision for the same category.
- `decide(user, row, 'approve' | 'reject')` needs `threat_approve_exceptions`. The approver must differ from the
  requester; a superuser may approve their own request (single-administrator installs).
- `decide(user, row, 'revoke')` needs `threat_edit_assessments` or `threat_approve_exceptions`. It ends a
  pending or approved decision, so the category counts again.
- Each step is audited (`threat_category_na_requested`, `_approved`, `_rejected`, `_revoked`). Approving, or
  revoking an approved decision, queues a recalculation.
- `engine_applicability(org)` returns the approved decisions only.
- Each external service's own score and explanation are cached on the service (`risk_score`, `detail['score']`).
  A service whose own safeguards are answered below the insufficient-data threshold shows "Insufficient data",
  unless it triggered a critical override.
- Saves queue a `RecalculationRequest`; for a customer with at most 25 services and 800 control rows the score is
  recalculated right after the save commits, larger customers wait for `manage.py threat_exposure_recalculate`
  (queue, `--all`, `--org`), which does nothing while the module or "Automated scoring" is off.

The output is stored as a `ScoreResult`: engine score, inherent score, completeness, confidence, insufficient
data, provisional, override floor and breakdown. `inputs_hash` is a SHA-256 of the canonical inputs. It detects
stale AI adjustments and avoids recalculating when nothing changed.

Provenance in the engine:
- `ai_suggested` and `customer_self_reported` values count, labelled.
- They lower confidence and keep the result provisional.
- An `ai_suggested` value is never `verified_effective`. A database check constraint and model validation both
  enforce this.

## 4. Permissions

There are 25 role permissions. The 22 of section 27 are joined by three from the owner directions:
`threat_ai_generate`, `threat_confirm_ai` and `threat_approve_ai_adjustments`. They are registered in
`accounts/permission_registry.py` (module `threat`), and each is a `RoleTemplate` boolean (accounts 0080).

| Key | Sensitivity | Customer-assignable |
|---|---|---|
| threat_view_scores | standard | yes (effective only while customer-facing visibility is on) |
| threat_view_details | elevated | no |
| threat_view_sensitive | sensitive | no |
| threat_create_assessments, threat_edit_assessments | elevated | no |
| threat_verify_controls | elevated | no |
| threat_manage_evidence, threat_manage_findings | elevated | no |
| threat_resolve_findings | elevated | no |
| threat_approve_exceptions | sensitive | no |
| threat_accept_risk | sensitive | yes (customers act only through 118.22 flows) |
| threat_manage_scoring | sensitive | no |
| threat_manage_templates | elevated | no |
| threat_manage_integrations | sensitive | no |
| threat_view_recommendations | standard | no |
| threat_view_costs | sensitive | no |
| threat_generate_reports | elevated | no |
| threat_publish_reports | sensitive | no |
| threat_view_history | standard | yes (effective only while customer-facing visibility is on) |
| threat_manage_notifications | elevated | no |
| threat_export | sensitive | no |
| threat_view_global_dashboard | elevated | no |
| threat_ai_generate | elevated (OPTIONAL AI) | no |
| threat_confirm_ai | elevated | no |
| threat_approve_ai_adjustments | sensitive (OPTIONAL AI) | no |

Default grants:

| Role | Grants |
|---|---|
| Superusers | Everything; unchanged |
| Owner | Everything (the owner definition holds every key) |
| Organization Administrator | Every key |
| Manager (service manager) | Senior technician set, plus approve exceptions, accept risk, costs, publish reports, export, global dashboard and draft with AI |
| L1 Tech | View scores, details, history and recommendations; create and edit assessments; manage evidence and findings |
| L2 / L3 Tech | L1 plus sensitive detail, verify controls, resolve findings, generate reports and confirm AI values |
| Security Analyst | L2 set plus the global dashboard |
| Security Administrator | Manager set plus scoring, templates, integrations, notifications and AI adjustment approval |
| Auditor | View scores, details and history, plus the global dashboard |
| Customer Administrator | View scores and history (effective only while customer-facing visibility is on) |
| Other customer roles | None |
| Simple roles (no template) | Derived in `derive_legacy_flags`: everyone reads scores, details, history and recommendations; writers also work assessments; Owner / Admin get the management set; integrations, notifications and AI adjustment approval stay explicit grants |

Migration accounts 0080 adds the fields. It gives untouched built-in roles their new definition: it recomputes the
seed checksums the same way 0079 did and bumps their seed versions. Customized and custom roles get nothing.
Access groups may grant the keys; `threat_view_sensitive` and `threat_view_costs` are at the Full level.

**Enforcement.** `threat_exposure/access.py` is the only helper. Every view, API, export, report, search source and
job uses it.
- MSP staff need one grant that covers the whole customer (`orgs_with_perm`).
- Customer users get only `threat_view_scores` and `threat_view_history`, only at their own customers and only
  while customer-facing visibility is on.
- Install-wide configuration needs the permission for every customer (`staff_holds_everywhere`) or a superuser.
- A record of another customer returns 404.

## 5. Switches and settings

- **Module switch:** `core.SystemSetting.threat_exposure_enabled`, default **off**. It is listed in Settings →
  Modules → Optional modules (`core.modules`, key `threat_exposure`).
  - It is deliberately not one of `core.feature_gates.MODULE_SWITCHES`. Those switches are on for every new install;
    new modules default off.
  - Every route is wrapped by `gate_patterns(urlpatterns, 'threat_exposure_enabled')`, and the access helper also
    fails closed.
  - Off: pages return 404, links are hidden and jobs do nothing. No data is deleted.
- **Feature switches** (`ThreatExposureSettings`, Settings → Modules → Threat & Exposure). Each one is effective only
  while the module is on. The AI switches also need `psa_ai_enabled`.

| Switch | Default |
|---|---|
| Customer risk dashboard | on |
| MSP risk dashboard | on |
| Assessment wizard | on |
| External exposure inventory | on |
| Automated scoring | on |
| Historical snapshots | on |
| Technical reports | on |
| Automated findings | on |
| Remediation planning | on |
| Risk acceptance | on |
| Threat intelligence | off |
| Customer questionnaires | off |
| Customer-facing risk visibility | off |
| Customer reports | off |
| AI assistance | off |
| AI-generated assessment drafts | off |
| Automated ticket creation | off |
| Cost recommendations | off |
| Electronic acknowledgement | off |
| Scheduled assessments | off |
| Notification rules | off |
| Integration adapters | off |

  The internal working parts default on, so turning the module on gives a working module. Anything that reaches
  customers, automates an action, costs money, calls out or uses AI defaults off.
- **AI score adjustment:** Off (default) / Suggest / Auto-apply (`auto`), maximum 0–25 points (default 10). A customer can
  override both (`CustomerThreatSettings`). The setting is effective only with `psa_ai_enabled` and the AI
  assistance switch.
- **Weights and thresholds:** `ScoringConfig`. The weights must total 100.
- Every change to settings, weights, thresholds, overrides and templates is audited with before and after values.

## 6. Background jobs

The module keeps the "no slow call while a page renders" rule. Its jobs run under the existing scheduler. The
foundation registers no scheduled task. Each later item that needs one adds it in five places: `TASK_TYPES` with a
core migration, `COMMAND_TASKS`, a default entry, the command, and a skip check (`threat_exposure.jobs.job_allowed()`,
which needs the module and the job's feature switch). It is not added to `TASK_SWITCHES`, because that map is only
for always-on module switches.

| Job | Id |
|---|---|
| Recalculate customers whose inputs changed (incremental, by `inputs_hash`) | 118.3 / 118.16 |
| Daily, weekly and monthly snapshots, then evidence retention (`threat_exposure_snapshots`, every 6 hours, each kind once a day) | 118.18 |
| Automated findings (`threat_exposure_findings`, hourly; needs "Automated findings") | 118.17 |
| Exception expiry and review reminders (`threat_exposure_maintenance`, every 6 hours) | 118.22 |
| Integration adapters (`threat_exposure_adapters`, every 3 hours; needs "Integration adapters", off by default) | 118.24 |
| Advisory correlation | 118.25 |

`manage.py threat_exposure_maintenance` (foundation, scheduled by 118.22) expires risk decisions past their date and
sends the reminders (section 14), and expires approved assessments (118.15). It does nothing while the module is off.

## 7. Evidence, observations and conflicts

- An observation is never edited. A newer one supersedes it (`superseded_by`), so history is kept.
- Manual documentation is a `manual` observation. A technician check is a `technician_verification`. A customer
  answer is `customer_self_reported`, and it stays self-reported until a technician confirms it. An existing
  Clientst0r record is a `clientst0r_record` (for example a Customer 360 `SecurityControl` or a backup restore
  test).
- Freshness: an observation's `fresh_until` defaults to `default_freshness_days`; a control row's freshness is its
  `observed_at` against `freshness_limit_days` (or the engine limit per evidence source). An expired observation makes the control
  read as stale. It is never read as healthy.
- Conflicts (118.24): when the newest manual and integration observations of the same control and scope disagree,
  a review task is created, and both stay visible.
- Files are uploaded through `files.Attachment` (`check_file`, private storage, `MEDIA_REGISTRY`) or linked as a
  `docs.Document`. Raw payloads are stored redacted.
- Retention: superseded observations older than `evidence_retention_days` may be pruned. Snapshots are kept, and
  they carry their own payload.

## 8. AI drafting, confirmation and score adjustment (OPTIONAL AI, built in 118.26)

**Drafting:**
- A user with `threat_ai_generate` asks for drafts. This needs the module, `psa_ai_enabled` and the
  `ai_generated_assessment_enabled` switch.
- The AI reads only records the requesting user may see. It uses the existing redaction and customer isolation of
  `core.ai_gate` and `customer360/intelligence.py`.
- It proposes values for profile fields, data classifications, control states and coverage, and external-service
  details. It can also propose a whole assessment in one action.
- Each value is written through the normal answer path with `provenance='ai_suggested'` and `provenance_sources`
  naming the cited records. A value without sources is refused (`Provenanced.clean_provenance`).
- An AI value can never be `verified_effective` (database constraint `te_ca_ai_not_verified`). It never creates
  evidence, verifies, accepts, closes or sends anything.

**Confirming:**
- A user with `threat_confirm_ai` confirms values one at a time or in bulk.
- `threat_exposure.provenance.confirm()` sets `technician_verified`, `confirmed_by` and `confirmed_at`, writes one
  `ValueConfirmation` per value (with a shared `bulk_batch`) and writes an audit entry.
- Rejecting a value sets it back to unknown or to the previous manual value, and is audited.

**Score adjustment:**
1. The engine produces a `ScoreResult`.
2. If the effective mode (customer override, else install setting; off without AI) is Suggest or Auto-apply, 118.26
   asks the AI for a signed adjustment with a reason and cited sources.
3. A `ScoreAdjustment` is stored with the AI model, prompt version and the result's `inputs_hash`.
4. The final score is bounded:
   - by `history.bounded_final_score` on save;
   - by the engine, which owns the authoritative rule: |points| ≤ maximum, never below a triggered critical-override
     floor, clamped to 0–100.
5. In Suggest mode, a holder of `threat_approve_ai_adjustments` accepts or rejects it
   (`threat_exposure.adjustments.decide()`, audited). In Auto-apply mode it is
   applied as `auto_applied` and can be reverted. Every decision is audited.
6. When the inputs change, the adjustment becomes `stale`, is dropped and is requested again. It never blocks a
   recalculation.
7. Snapshots store the engine score, the adjustment and the final score separately. Changing the mode is recorded
   as a methodology change.

**What is shown:** customer views show the final score. Staff views also show the engine score and the adjustment.
"Why this score?" lists the adjustment as its own line.

**As built (118.26):**
- `threat_exposure/ai/core.py`: switches, permission, the fact builder (only records the user may read, redacted by
  `psa_ai.services.evidence.redact`) and a `RefBook` of the references the facts contain. Calls go through
  `psa_ai.services.policy_call` (the existing gateway, policy, injection guard and output filter).
- `ai/drafting.py`: "Generate assessment with AI". Every value is validated against the catalog and the allowed
  values and must cite references from the `RefBook`; anything else (scores, findings, evidence, verification,
  unknown keys, `verified_effective`, `not_applicable`, unknown services) is dropped and logged in
  `AIDraft.detail['rejected']` and the `threat_exposure.ai` logger, never stored. Valid values go through
  `wizard/answers.py`, which never replaces a manual, customer, integration or verified answer.
- `ai/assists.py`: eleven on-demand drafts (executive summary, explanation, technician and customer
  recommendations, documentation gaps, evidence summary, remediation plan, QBR narrative, customer communication,
  score-change explanation, confirmed-finding priorities) stored as `AIDraft` rows with their cited records; an
  answer without valid references is not shown. Nothing is sent.
- `ai/adjust.py`: proposes the adjustment for the latest result; `manage.py threat_exposure_ai_adjust` re-requests
  due ones (new results and stale adjustments) in the background (scheduler registration is outstanding work).
- Pages: `/threat-exposure/<customer>/ai/` (404 with AI off) and the confirmation list
  `/threat-exposure/<customer>/wizard/confirm/` (confirm or reject, one or many).

## 9. Onboarding hook and editing at any time (built in 118.15)

**Onboarding hook:**
- The assessment wizard is a set of onboarding steps, registered from `threat_exposure.apps.ready()` with
  `onboarding.registry.register_step(StepCls, kinds=(NEW_CUSTOMER,), after='backup_monitoring')`.
- That places it after the RMM and backup steps, so their records exist to pre-fill from, and before the
  document, approval and activation steps.
- Steps:
  1. business profile and data classification;
  2. external services (skipped after confirmation when there are none);
  3. the conditional category questions (Microsoft 365 questions only when a tenant is linked, remote access
     questions only when remote access exists, regulated-data requirements only when such classes are present).
- Each step is available only while the module and the wizard switch are on. Otherwise it shows "Available once
  Threat & Exposure Assessment is enabled" and can be skipped, as the registry already does.
- Answers are saved per step, so the session can be finished later. Pre-filled values carry their provenance
  (`integration_observed`, or `ai_suggested` when AI is on).

**As built (118.15):**
- Steps `threat_profile`, `threat_external` and `threat_controls` (`threat_exposure/onboarding_steps.py`); the
  controls step asks the key controls (weight 3 or more, or a critical override) of every shown section and the
  remote access gate.
- The full wizard at `/threat-exposure/<customer>/wizard/` (`views_wizard.py`, `wizard/`) for new and existing
  customers: fifteen sections with conditions (`wizard/sections.py`), progress, per-section assignment to several
  technicians, save and resume, Unknown, not applicable with justification, verification
  (`threat_verify_controls`), bulk set and bulk confirm, comments and private evidence (`files.Attachment` entity
  `threat_evidence` plus an `Observation`), review and approval by someone other than the last editor, and
  expiration (`threat_exposure_maintenance`).
- Starting an assessment runs every stage B pre-fill (`wizard.service.run_prefill`); answering "no remote access"
  files a category not-applicable request through `applicability.request_na`.
- Reusable location profiles and security standards (`ReusableAnswerSet`, install-wide, `threat_manage_templates`)
  at `/threat-exposure/wizard-sets/`.
- Customer questionnaires (switch `questionnaires_enabled`, off by default) in the portal at
  `/portal/security-questionnaires/`; answers are stored as `customer_self_reported` and never replace a
  technician's answer.

**Editing at any time:**
- Every profile and assessment item has an edit form in the customer's Customer 360 Threat & Exposure section
  (118.16), behind `threat_edit_assessments`.
- The form uses the same answer path as the wizard. The change is audited with before and after values.
- The provenance becomes `manual`, or `technician_verified` when the editor verifies it.
- The customer is marked for background recalculation; nothing is computed while the page renders.
- The next snapshot records the change as a posture change.

## 10. Migrations and rollback

| Migration | Change |
|---|---|
| `core 0143_systemsetting_threat_exposure_enabled` | Adds the module switch (default off) |
| `accounts 0080_roletemplate_threat_exposure` | Adds 25 role booleans and grants them to untouched built-in roles; customized roles are not changed |
| `tech_access 0013_owners_group_threat_exposure` | Gives the default Owners access group the new keys its Owner role now grants (nothing is widened) |
| `threat_exposure 0001_initial` | All tables, indexes and constraints |
| `threat_exposure 0002_seed_catalog` | Controls, templates, overrides, weights and the settings row; idempotent; only creates missing rows |
| `threat_exposure 0003_profile` | Profile count overrides, the recalculation queue and `CategoryApplicabilityDecision`, the one category-level not-applicable model (118.4, 118.5) |
| `threat_exposure 0003_network` | Network scope detail, web category policies, remote access methods, approved tools and detections (118.6, 118.9) |
| `threat_exposure 0003_identity` | Endpoint protection states, endpoint freshness policy, e-mail profile, Secure Score records (118.7, 118.8, 118.10, 118.11) |
| `threat_exposure 0003_resilience` | Backup system records, incident records and timelines (118.12-118.14) |
| `threat_exposure 0004_merge_stage_b` | Merges the four 0003 migrations; no operations |
| `threat_exposure 0005_wizard` | Wizard section states, comments, reusable answer sets, questionnaires and AI drafts (118.15, 118.26) |
| `threat_exposure 0005_findings` | Finding lifecycle fields: origin, source reference, condition cleared, review date, customer approval request (118.17); retention help text (118.18) |
| `core 0145_threat_exposure_findings_snapshot_tasks` | Scheduler task types `threat_exposure_findings` and `threat_exposure_snapshots` (118.17, 118.18) |
| `threat_exposure 0008_reports` | `ThreatReport`: generated reports with frozen content, review and release (118.23) |
| `threat_exposure 0008_scenarios_planner` | `ScoreEngineData` (the engine inputs and model of each customer's latest result) and `RemediationPlan` (saved, projected what-if plans) (118.20, 118.21) |
| `threat_exposure 0010_adapters` | `AdapterRun` (latest run per customer and adapter) and `ObservationConflict` (118.24) |
| `core 0148_adapters` | Scheduler task type `threat_exposure_adapters` (118.24) |

Rollback options:
- **Turn the module off.** This is the supported way to stop it. Everything stays.
- **Full schema rollback,** after a backup:
  1. Run `manage.py migrate threat_exposure zero`. This drops the module's tables and deletes the module's data.
  2. Run `manage.py migrate tech_access 0012`, then `manage.py migrate accounts 0079`. This removes the 25 role fields. The seed versions moved by 0080 stay
     at the new number, so run `manage.py seed_roles` after re-applying.
  3. Run `manage.py migrate core 0142`. This removes the switch.

Customer, asset, ticket and audit data outside the module is never touched by these migrations.

## 11. Internal network and remote access (118.6, 118.9)

**Internal network (118.6).** Pages under `/threat-exposure/<org>/network/` (`views_network.py`, service
`threat_exposure/network.py`).
- Scopes: the customer's locations (`customer360.sites.customer_locations`, shared locations included), its VLANs
  (`monitoring.VLAN`) as networks / zones, the remote workforce, and the whole customer. URL tokens
  `location-<id>`, `zone-<id>`, `remote_workers`, `customer`; a record of another customer is a 404.
- Control answers are `ControlAssessment` rows of category `internal_network`, written through
  `network.save_control` (also used by 118.9): Unknown is always available, Not applicable needs a justification,
  Verified effective needs `threat_verify_controls`, each save writes an observation and an audit entry.
- `NetworkScopeDetail` holds the descriptive infrastructure facts of a scope (firewall asset, firmware, support
  lifecycle, subscription, IDS / IPS, default policies, review dates, filtering ownership). `management_address`
  and `rule_notes` need `threat_view_sensitive`.
- `WebCategoryPolicy` documents a website category at a scope. `network.evaluate_category_policy`: only an Allow
  of a threat category (malware, phishing, newly registered domains) is a gap; an Allow of an acceptable-use or
  security-sensitive category is a business decision. The threat category policies derive "Website category
  filtering" (`network.category_filtering_state`).
- The coverage matrix (`network.build_matrix`) maps each row through `vocab.CELL_FOR_STATE` (accepted risk keeps
  its technical state); every cell carries a text label and an icon. The cell page shows configuration, evidence
  (observations), exceptions and linked findings.
- Pre-fill (`network.prefill_proposals` / `apply_prefill`) reads only local records: firewall assets at a location
  (asset ↔ location relationships) and their firmware check, `netconfig` backups and collection targets, VLAN
  names, and UniFi controller data already synced. Synced values are `integration_observed` with the sync time
  and `source_connected` (older than 7 days, inactive or failed = disconnected, read as stale); documentation
  values are `manual`. `network.may_autofill` only writes rows that are absent, untouched Unknown, or were
  written by the same automatic path.

**Remote access (118.9).** Pages under `/threat-exposure/<org>/remote/` (`views_remote.py`, service
`threat_exposure/remote_access.py`).
- `RemoteAccessMethod` (13 types, every section 9 field, links to external services, VPN connections, RMM
  connections, vendor accounts, assets and risk exceptions; `source_detail` is sensitive).
- `ApprovedRemoteTool` is the customer's approved / prohibited list (substring of the software name).
- `remote_access.detect` reads `integrations.RMMSoftware` for the customer, matches a catalog of known tools and the
  list, and stores `RemoteToolDetection` rows (`integration_observed`, flags unauthorized / redundant / abandoned /
  undocumented). Without an approved list nothing is called unauthorized. Nothing is deleted: a tool that
  disappears is marked "no longer observed".
- `remote_access.derive_controls` writes the customer-wide remote access controls from the inventory. Coverage
  counts unknown answers in the total, never as covered. A confirmed unrestricted public RDP method without
  enforced MFA sets "No public Remote Desktop without MFA" to Failed, which triggers the engine override
  `public_rdp_without_mfa`; when MFA or the source restriction is unknown the control stays Unknown.
- `network.engine_controls` / `network.engine_scopes` list the stored rows and scopes of both categories for
  display (118.16). The score itself comes from `inputs.build_inputs` (section 3).

## 12. Identity, endpoint, email and cloud areas (118.7, 118.8, 118.10, 118.11)

Pages: `/threat-exposure/<customer>/<area>/` with `area` = `identity`, `endpoint`, `email` or `cloud`
(`threat_exposure/views_identity.py`, `urls_identity.py`, templates under `templates/threat_exposure/identity/`,
`endpoint/`, `email/`, `cloud/`). Each page lists every control of its categories (cloud covers `cloud_saas` and
`data_protection`), its rows per scope, the data sources with their last successful sync, and an edit page per
control and scope. Reading needs `threat_view_details`; saving needs `threat_edit_assessments`; verifying (or
recording *verified effective*) needs `threat_verify_controls`; record references in the evidence history need
`threat_view_sensitive`. The endpoint freshness page is install-wide (`threat_manage_scoring`).

Code: `threat_exposure/coverage/`.
- `capture.save_answer` writes a technician's answer (provenance `manual` or `technician_verified`), appends an
  observation and audits the change. Coverage numbers with state Unknown derive the state; a critical-override control
  at 0 of N is Missing; "Privileged cloud accounts with MFA" with any account not covered is Missing, which maps
  privileged cloud accounts without MFA to the `privileged_cloud_without_mfa` override. The per-population
  administrative MFA row in identity keeps partial credit (4 of 5).
- `capture.apply_proposals` writes pre-fill proposals. It fills rows nobody answered or that an earlier pre-fill wrote
  (`detail.prefill`), never a technician's, customer's or AI-suggested answer; the observation is stored either way.
  Unchanged data writes no new observation.
- Category-level not applicable uses the shared service (`threat_exposure.applicability`, section 3).
- `prefill_identity`, `prefill_endpoint`, `prefill_email`, `prefill_cloud` read only local records (the module
  docstrings list them). "Refresh from synced records" (`refresh.run`) is the on-demand trigger; no outside call is
  made. Sources that are inactive or whose last sync failed give `source_connected = False`; evidence older than its
  limit is stale in the engine. A disconnected source's last data never becomes a confirmed failure either (Unknown).
- Endpoint: `EndpointProtectionState` holds the ladder per product and endpoint (`observed_states` are the steps the
  sync saw; the other steps are technician-set and survive a refresh). Finding candidates are `Observation` rows with
  `adapter_key = 'endpoint_candidates'` and `raw_payload.finding_candidate = true` (reasons, severity, escalation,
  `dedup_key = endpoint-protection:<endpoint>`); `prefill_endpoint.finding_candidates(org)` lists the live ones for
  118.17. A cleared candidate is superseded by an observation with `cleared = true`. Servers always raise candidates;
  workstations only with `EndpointFreshnessPolicy.flag_workstations`. Per-server rows (scope asset) carry the
  product's own ladder, so one unhealthy server is not diluted by healthy workstations.
- Email: SPF, DKIM, DMARC and DMARC enforcement come from the newest successful `DomainObservation` (source `dns`)
  of the scheduled domain discovery job, else from the documented records (which never prove absence).
- Cloud: Microsoft Secure Score is copied to `SecureScoreRecord` and shown on its own; it fills no answer and is no
  engine input.
- `engine_map.build_inputs(org, areas)` is the slice of the one adapter (`inputs.build_inputs`) for these areas
  (section 3).

## 13. Customer 360 risk overview (118.16)

- **Reads stored rows only.** `threat_exposure/overview.py` builds the compact summary (`risk_summary`) and the
  Executive overview (`dashboard`) from the latest `ScoreResult`, its breakdown, earlier results (trend, previous
  score, 30-day / 90-day / 12-month changes: current minus the newest scored result at least that old, "—" when there
  is none, flagged when the configuration revision or model differs), `Finding` and `RiskException` counts and the
  latest `Assessment`. The engine never runs while a page renders.
- **Where it shows.** The Customer 360 section `threat` (`views_overview.register`, from `ThreatExposureConfig.ready`;
  visible to MSP staff with `threat_view_scores` while the module and "Customer risk dashboard" are on), the summary tag
  `{% threat_risk_summary organization %}` on the customer overview, the print view `/threat-exposure/<org>/overview/`,
  "Why this score?" (`overview/why/`, `threat_view_details`) and the portal page `portal:te_risk` (final score only,
  customer-facing visibility and `threat_view_scores`).
- **Sections.** `overview.SECTION_GROUPS` holds the 22 sections of spec section 2 in four groups. Category sections link
  their stage B pages; sections owned by later ids show an empty state naming the id.
- **Colours.** `color.risk.<band>.{fill,on-fill,text}` tokens (design spec 1.1.0) through `static/css/threat_exposure.css`
  (`.te-b--<band>`); every coloured mark carries a text label. A fall is shown as an improvement.
- **AI adjustment override.** `overview/ai-adjustment/` edits `CustomerThreatSettings` (`threat_manage_scoring`),
  audits `threat_ai_adjustment_override_changed` and queues a recalculation (a methodology change).
- **Scheduling.** `threat_exposure.jobs.SCHEDULED_TASKS`: `threat_exposure_recalc` (queue, every 15 minutes) and
  `threat_exposure_recalc_all` (`--all`, daily) in `ScheduledTask.TASK_TYPES` (core 0144), `run_scheduler.COMMAND_TASKS`
  and the defaults. The command does nothing while the module or "Automated scoring" is off.
## 14. Findings and history (118.17, 118.18)

**Findings** (`threat_exposure/findings_generate.py`, `remediation.py`, `views_findings.py`; pages under
`/threat-exposure/<customer>/findings/` and `/threat-exposure/findings/` for every customer the user may see).
- `Finding.origin` says where a finding came from: `manual` (recorded by a person), `candidate` (endpoint finding
  candidate), `control_gap`, `override` or `detection`. The last three mirror a condition the engine already scores
  through control rows or incidents (`MIRROR_ORIGINS`), so `inputs.build_inputs` leaves them out: nothing is scored
  twice. Manual and candidate findings are engine inputs; their status maps through `vocab.FINDING_ENGINE_STATUS`.
- Generation (`sync(org)`) reads stored records only: the latest `ScoreResult` breakdown (control nodes with status
  `missing` or `stale`, triggered overrides; an override raised by a control merges into that control's finding with
  severity critical), `prefill_endpoint.finding_candidates`, open `RemoteToolDetection` rows with a problem flag (not
  stale) and `resilience.backup.system_rows` rows confirmed not recoverable. Unknown never raises a finding. Dedup keys:
  `control:<key>@<scope>`, `override:<rule>@<source>`, `endpoint-protection:<endpoint>`, `remote-tool:<tool>`,
  `backup-recovery:<system>`.
- A finding seen again is updated in place (severity only ever raised automatically); a remediated one whose
  condition returns is reopened; one whose source affirmatively shows the condition cleared, or whose ticket closed,
  moves to Pending verification, which still counts. Only `remediation.verify` (needs `threat_resolve_findings`,
  resolution evidence and, for generated findings, a source that no longer shows the condition) sets Remediated.
- Ticket, project and quote follow `customer360/roadmap_conversions.py`: row lock, one of each per finding (a second
  request returns the linked record), skipped while `is_psa_enabled_for_client` is false (which includes customers
  with an external PSA). Automated tickets need "Automated ticket creation" and go only to new or reopened critical and
  high findings without a ticket.
- Accept risk and Document exception create a `RiskException` request awaiting approval (accepted risk or temporary
  exception, expiry required, "Risk acceptance" switch) through the 118.22 workflow below. Approval sets the finding to
  Accepted risk and flags a linked control `accepted_risk` (its technical state is kept).
- Evidence files are `files.Attachment` rows with entity type `threat_finding` (upload rules checked); the media
  rule (`core/media_views._files_attachment`) serves them only to holders of `threat_view_details` at the customer.

**History** (`threat_exposure/snapshots.py`, `snapshot_codec.py`, `views_history.py`; `/threat-exposure/<customer>/history/`).
- `take(org, kind)` runs `recalc.recalculate(force=True)` (which hands back the engine result as
  `row.engine_result`) and stores an `AssessmentSnapshot` with that row's scores, the adjustment field by field, and a
  payload: the packed engine inputs and model (`snapshot_codec.engine_payload`), readable control states, finding
  statuses, asset ids, evidence counts and policy (the model's weights, bands, rules, unknown mode, thresholds and AI
  adjustment mode and maximum), and `changes` against the previous snapshot.
- `snapshot_codec.reproduce` recomputes the stored inputs under the stored model; `reproduction_check` compares the
  scores and the input fingerprint. `scoring.compare` on two reproduced results gives the posture and methodology
  split (`change_kind`: initial, posture, methodology or both).
- Comparisons pick the newest snapshot at or before each end of the range (the earliest one inside the range when none
  is older, labelled). Retention (`prune`) removes snapshots older than `evidence_retention_days`, keeping each
  customer's newest and those linked from an `IncidentRecord`; QuerySet deletion is the only path past the model's
  immutability guard.

## 15. MSP-wide dashboard and saved filters (118.19)

`/threat-exposure/dashboard/` (`threat_exposure.views_dashboard`, data in `threat_exposure.dashboard`, the named
queries in `threat_exposure.dashboard_queries`). Access: login, the module switch, the "MSP risk dashboard" switch
(`msp_dashboard_enabled`) and `threat_view_global_dashboard` at one customer or more. Navigation: Security &
Monitoring → Threat & Exposure, drawn only under the same conditions.

- **Scope.** Every widget, table row, query result and export is limited to
  `access.org_ids(user, 'threat_view_global_dashboard')`; the CSV export further to the customers where the user
  holds `threat_export` (`audit.guard.audited_export`, entry written before the file leaves).
- **Pre-computed rows only.** The latest stored `ScoreResult` per customer (a correlated subquery, no id lists),
  its per-category residuals in `ScoreResult.category_scores` (filled on save from the breakdown; migration
  `0007_dashboard` back-fills existing rows) and aggregates over findings, risk exceptions, assessments, control
  assessments, observations and the category records. No engine run and no outbound call while a page renders;
  the query count is fixed whatever the number of customers (`core/tests/test_page_budgets.py`).
- **Direction and unknowns.** Higher means more risk; the 30-day change compares the latest score with the
  latest sufficient score at or before 30 days ago (else the first sufficient one inside the window). A negative
  change is an improvement. A change across a model version or configuration revision is labelled a
  methodology change and is not counted as improving or deteriorating. Customers without enough data show
  "Insufficient data" (never 0), are left out of the average and sort last. A category cell shows a number
  only when the overall score is sufficient, the category applies and its own completeness reaches the
  insufficient-data threshold.
- **Definitions.** Assessed = a stored score that is not "Insufficient data". Current assessment = the latest
  approved assessment, not expired, review date not passed, younger than the reassessment interval; one that is
  no longer current is stale. Unverified safeguards = controls "enabled, unverified" plus positive answers with
  unconfirmed provenance (AI suggested, customer self-reported). Integration failures = rows from a disconnected
  source (control answers, endpoint protection, remote tool detections, Secure Score) plus integration
  observations past their freshness. Highest-risk locations rank open gaps weighted by control importance (no
  location score is stored, so none is shown).
- **Named queries.** 19 definitions over stored rows (`dashboard_queries.QUERIES`); confirmed gaps only
  (missing, misconfigured, failed; partial where the query is about coverage), unknown never matches. Each
  opens `dashboard/customers/?query=<key>`: the matching customers in the table plus the matching records.
  "Customers affected by new advisories" reads open findings raised from threat intelligence and, since 118.25,
  current confirmed or potentially affected advisory matches of advisories published in the last 30 days.
- **Saved filters** reuse `core.SavedView` (list `threat_dashboard` in `core.workspace.SAVED_VIEW_LISTS`): a saved
  view stores the filters and the query, never access; each viewer's rows come from their own scope.

## 16. Risk acceptance and customer decisions (118.22)

`threat_exposure/acceptance.py` is the workflow; `views_acceptance.py`, `urls_acceptance.py`, `forms_acceptance.py`,
`templates/threat_exposure/acceptance/`; migration `0008_acceptance` (fields only), core `0147_acceptance` (task type).
There is no parallel model: everything is a `RiskException`.

- **Request** (`request`): a finding (`threat_manage_findings`), a control answer (`threat_edit_assessments`) or a risk
  recorded by hand (either). Decision asked for: accepted risk, temporary exception, declined, deferred or transferred
  (insurer or third party, `transferred_to` required). Justification and an expiry date in the future are always
  required; the next review is on or before the expiry. The row is `pending_approval` with `requested_decision`; the
  requester is `created_by`. The finding actions Accept risk and Document exception call it.
- **Approval** (`approve` / `reject`): MSP staff holding `threat_accept_risk` who are not the requester. There is no
  superuser exception (a single-administrator install needs a second account to accept a risk). Approving sets the
  decision, approver, approval and acceptance dates, and applies it: accepted risk, temporary exception, declined and
  transferred put the finding in Accepted risk and flag the linked control answer `accepted_risk` (`exception` set);
  deferred keeps the finding open with `review_on`. Rejected requests keep their reason.
- **Score**: nothing here changes an engine input. The engine already treats a flagged control as
  `accepted_risk` with its technical `underlying_state`, and an accepted finding keeps counting (scenario 3). The overview
  shows "Accepted risks" beside the score and, for staff, "Expired decisions" (past the date and not renewed).
- **Review, renew, revoke**: `review` (approver, not the requester) sets new expiry and review dates on a decision in
  force and resets the reminder dates. `renew` makes a new pending request from an expired, revoked or rejected one
  (`renewed_from`). `revoke` ends a decision (`threat_accept_risk`) or withdraws one's own request; ending a decision
  clears the control flag and reopens the finding when no other decision covers it.
- **Expiry**: `RiskException.effective_decision` reads Expired as soon as an in-force decision is past its date, so
  pages never show it as in force. `expire_due` (the job) records `expired`, reopens the finding, clears the flag, audits
  `threat_exception_expired`, queues a recalculation and takes one `manual` snapshot per customer ("Risk decision
  expired: ...") when snapshots are on.
- **Reminders** (`send_reminders`, only while "Risk acceptance" is on): decisions expiring within 14 days and overdue
  reviews, e-mailed to the requester, technician and approver who are still MSP staff with `threat_view_details` at the
  customer, through the profile e-mail switch and digest frequency (`accounts.digests`). `expiry_reminder_for` /
  `review_reminder_for` hold the date a reminder was sent for, so each goes once per date.
- **Customer acknowledgement** ("Electronic acknowledgement" switch, off by default): a holder of `threat_accept_risk`
  sends a decision in force to one portal user of the customer (active membership, not MSP staff) with a text they
  edit from `default_ack_text` and confirm they reviewed. The portal (`/portal/risk-decisions/`) lists only the
  decisions addressed to that user; acknowledging needs the typed full name and the hash of the text shown, and records
  name, time, IP, browser and the text's SHA-256 (also in the audit entry with the text). The user may decline with a
  note. A revoked or expired decision withdraws a waiting request. The `docs.Agreement` e-sign flow is not reused: it
  needs a published document and revision per decision; the evidence recorded follows its pattern. The pages state
  that an acknowledgement is not legal protection or proof of compliance.
- **Register** (`/threat-exposure/<customer>/acceptance/`, `threat_view_details`; the Customer 360 "Risk acceptance and
  exceptions" section): one aggregate query for the tiles, filters by decision group, acknowledgement, source and text,
  paginated; budgets in `core/tests/test_page_budgets.py::ThreatAcceptanceBudgetTests`.
## 17. Reports (118.23)

`/threat-exposure/<customer>/reports/` (`views_reports.py`, `urls_reports.py`, templates under
`templates/threat_exposure/reports/`); the Customer 360 "Reports" entry links it.

- **Built from stored rows, frozen.** `report_builder.build(org, report_type, audience, ...)` reads the latest
  `ScoreResult` and breakdown through `overview.dashboard` (the same numbers as the Executive overview), the result at
  the start of the reporting period, findings, the foundation `RiskException` fields, `snapshots.comparison` and the
  business profile, and returns JSON content stored on a `ThreatReport`. Viewing, printing and downloading read that
  content and compute nothing. Seven types: executive (page 1 plus the 15 spec pages), technical, findings, external
  exposure, risk acceptance register, quarterly business review, per-category detail; configurable sections; MSP,
  customer or white-label branding.
- **Audiences.** `customer`: final score only (no engine score, no AI adjustment line), no addresses, ports, host
  names, evidence, scopes or internal notes; needs "Customer reports"; drafts until a holder of
  `threat_publish_reports` confirms the review and releases them; the portal (`portal:te_reports`, `te_report`,
  `te_report_pdf`) lists released reports for users with `threat_view_scores` while customer-facing visibility is on.
  `internal`: needs "Technical reports" and `threat_view_details`; sensitive sections only when the generator held
  `threat_view_sensitive` and only shown to viewers who hold it (`report_builder.strip_for_viewer`).
- **Exports.** Staff PDF needs `threat_export`; staff and portal PDFs go through `audit.guard.audited_export` and write a
  `threat_report_exported` entry. The PDF uses `reports.pdf_export.build_pdf` (coloured band cells from the light-theme
  `color.risk` tokens, `report_builder.BAND_PRINT_COLORS`).
- **OPTIONAL AI.** Only a stored `AIDraft` (118.26) of a kind the report type allows, chosen by staff, labelled
  "AI-drafted" and dropped from display while AI is off. The report code never calls an AI.
- **Later items.** `report_builder.register_provider('scenarios' | 'roadmap' | 'projected', fn)`: 118.20 and 118.21
  fill those sections without changes here; until then they show "Not available".
- **Scheduled delivery.** `report_schedule.register()` adds `threat_exposure_technical` (fresh, never sensitive) and
  `threat_exposure_customer` (the newest released customer report) to the reports app
  (`reports.generators.register_report_type`), so `run_scheduled_reports` delivers them with its owner rechecks. There
  is no QBR feature in the codebase to extend; the QBR is a standalone report type.

**Section providers (integration, 118.20 / 118.21).** `threat_exposure/report_providers.py` registers the `scenarios`, `roadmap` and `projected` providers from `apps.ready()`. They read the scenarios stored with the latest `ScoreResult` and the latest active `RemediationPlan` (only while Remediation planning is on); customer reports list scenario titles and ratings only, never scope names. Scheduled report PDFs use `report_pdf.render` through the reports app's `render_pdf` generator hook.

## 18. Threat scenarios and the what-if planner (118.20, 118.21)

**Scenario model** (`threat_exposure/scoring/scenarios.py`, version `tea-scen-2026.1`; pure, no ORM, no clock).
- The 16 scenarios of spec section 16, each with preventive and recovery safeguards (catalog control keys with a
  weight), primary categories, impact weights (business impact, data sensitivity, criticality), an exposure kind
  (any, internet-facing, remote access), the override keys that floor it and the relevant data classes.
- It reads an engine `AssessmentResult`: the per-control credit, status and confidence the engine computed (so
  unknown, stale, unconfirmed and accepted-risk values keep the main score's treatment), the profile and scopes of
  its inputs, counted findings in the primary categories, unresolved incidents and the triggered overrides. A
  safeguard answered per scope counts its weakest scope.
- Likelihood and impact are 1-5 estimated ratings (labelled as such, never probabilities); inherent and residual risk
  are 0-100 (higher is more risk), floored by a triggered override the scenario names. Below the insufficient-data
  completeness threshold, or with no internet-facing service for the internet-facing scenario, it is "Insufficient
  data" (the conservative estimate is kept for staff); a confirmed critical override is never hidden. When all
  primary categories are approved not applicable, the scenario is not applicable.
- The projected residual sets every missing, partial and unknown safeguard of the scenario to verified (labelled
  projected).
- `recalc.recalculate` evaluates the scenarios from the result it just computed and stores them in
  `ScoreResult.breakdown['scenarios']`. Pages read them; they never run the model or the engine.

**Pages.** The Customer 360 section draws the list and the 5 x 5 likelihood x impact heatmap in place
(`?tab=threat&te=scenarios`; insufficient-data scenarios are listed apart, never plotted);
`/threat-exposure/<customer>/scenarios/` and `/scenarios/<key>/` (`views_scenarios.py`; MSP staff with
`threat_view_details`, costs with `threat_view_costs`). The detail page adds, for that one customer, the affected
systems, applications, locations and business processes, the relevant data classifications, the associated open
findings with their tickets and projects, and the estimated cost from the findings.

**Planner** (`threat_exposure/scoring/planner.py` pure, `threat_exposure/planner.py` service, `views_planner.py`).
- `recalc` keeps the exact engine inputs and model of the customer's latest result in `ScoreEngineData`
  (`snapshot_codec` packed text; older rows of the customer are deleted, snapshots keep their own copy).
- Candidates: missing and partial controls and the recommended set from the stored explanation, and open findings.
  A finding that mirrors a control gap (or an override raised by a control) is offered once, as the control, with the
  finding's effort and cost attached. Detection findings are tracked only (no engine input to change).
- A projection re-runs the full engine (one customer, on request) on the stored inputs with the chosen controls made
  verified effective (the engine's fixed control) and the chosen findings remediated and verified; the AI adjustment
  is left out of both sides. It gives the current and projected score and band, the reduction (one recalculation,
  overlaps counted once), per-category and per-scenario changes, the remaining critical conditions and critical
  findings, labour and costs, and the recommended order (critical conditions first, then the reduction of each item
  alone per hour of labour). Dependencies between remediations are not modelled.
- Nothing writes a `ScoreResult`, snapshot or control answer. Saved plans (`RemediationPlan`, `threat_manage_findings`,
  audited) are labelled projected; they convert to tickets, projects and quotes through the 118.17 finding actions
  (one of each per finding, never duplicated; gaps without a finding are skipped and named).
- Access: MSP staff, the "Remediation planning" switch and `threat_view_recommendations`; costs need
  `threat_view_costs`. The Customer 360 "Remediation roadmap" section lists active plans; the overview's "Projected
  risk after remediation" shows the latest active plan, else its empty state.

## 19. Integration adapters, observations and conflicts (118.24)

**Registry** (`threat_exposure/adapters/`). An `Adapter` has a key (the `Observation.adapter_key` it writes), a
label, what it reads, `observe(org, now)` returning `coverage.capture.Proposal` values and `sources(org, now)`
returning the source lines (name, last successful sync, connected, stale). Adapters read only data that an
integration has already stored; they make no outside call and never scan. Most wrap a stage B pre-fill service, and
reuse its adapter key so the page refresh and the job keep one history:

| Adapter | Wraps / reads |
|---|---|
| `identity_local` | `coverage.prefill_identity` (Microsoft 365 / Entra conditional access, MFA coverage) |
| `cloud_local` | `coverage.prefill_cloud` (tenant settings, Secure Score records) |
| `endpoint_local` | `coverage.prefill_endpoint` (RMM devices, device management, Entra device compliance, open security alerts; protection states and finding candidates refreshed first) |
| `email_local` | `coverage.prefill_email` (stored domain checks: SPF, DKIM, DMARC, MTA-STS, DNSSEC) |
| `website_monitor` | `prefill.certificate_answer` (website monitor certificate checks per external service) |
| `prefill.backup` | `resilience.backup.suggestions` (backup monitoring jobs, connections, restore tests, plans) |
| `prefill.monitoring` | `resilience.monitoring.suggestions` (security vendor connections, SIEM endpoints, RMM and backup connections, alert rules, SLA policies) |
| `network_local` | `network.prefill_proposals` (firewall assets, network configuration backups, VLANs, UniFi) |
| `remote_access` | `remote_access.detect` and `derive_controls` (RMM software inventory; they write their own rows) |
| `customer360_security` | Customer 360 `SecurityControl` of each control's `customer360_area` (current verification, else documented configuration; unknown and not applicable are never turned into an answer); a `clientst0r_record` observation with provenance manual |

`SECTION_18` lists every integration of spec section 18 with the adapters that cover it, or labels it planned (no
data stored: OPNMGR, m0nitor, secure web gateways, vulnerability management, WAF) or partly available (EDR consoles:
connection health and alerts only; DNS filtering: documented profile only; e-mail security: domain records only).
The registry page is `/threat-exposure/settings/adapters/` (`threat_manage_scoring` for every customer).

**Writer** (`adapters.runner.apply`). Every value becomes an append-only `Observation` (source, observed time, last
successful sync, raw and normalized status, confidence, `fresh_until`, evidence reference, `raw_payload.source_connected`);
an unchanged value adds nothing. A control row is written only when nobody answered it or a pre-fill wrote it and no
person has touched or confirmed it since, and a synced value of one adapter is never replaced by a documentation value
of another. `run_customer` runs every adapter in its own savepoint (one failing source keeps its previous data and
never blocks the others), stores an `AdapterRun` per adapter, runs conflict detection, audits the run and queues a
recalculation when anything changed. `manage.py threat_exposure_adapters` (scheduler, every 3 hours) runs every active
customer while the module and "Integration adapters" are on; the status page's "Refresh from integrations" button does
one customer (`threat_edit_assessments`).

**Freshness and outages (scenario 6).** A stale or disconnected source writes `source_connected=False` on the rows it
owns and an already expired `fresh_until`. Besides, `adapters.evidence.adjust` (called by `inputs.build_inputs` for each
row) passes an integration-observed row whose adapter's newest live observation has expired or reports the source
disconnected with `source_connected=False`, so the engine reads it as stale even before the next run. Old observations
are superseded, never deleted.

**Conflicts** (`adapters.conflicts`, `ObservationConflict`). The newest live, fresh, connected observation of each
adapter is compared by class (in place / partly in place / missing or failing) with a person's answer (kind `answer`)
and with the other adapters (kind `sources`). Unknown, stale and not applicable never conflict. Detection never
changes the answer. An open conflict caps the evidence confidence of an answer that is not technician-verified at 0.3
in the engine adapter (its state is unchanged). A holder of `threat_verify_controls` resolves it: keep the answer
(reason required; the same disagreement is not raised again until the answer or the observation changes) or accept the
observation (the row takes the observed values, provenance integration observed, and later runs keep it current).
Each step is audited (`threat_conflict_detected`, `_resolved`, `_cleared`). Conflicts whose sources agree again are
cleared automatically.

**Pages** (`views_adapters.py`, Customer 360 section "Integration data and conflicts"): adapter status per customer
(sources with last successful sync, last run, live and stale observation counts), the conflicts list, a conflict
page with both sides and the resolution form, and a control's evidence history; the identity / endpoint / email /
cloud control page and the network cell page show open conflicts. Stored rows only; budgets in
`core/tests/test_page_budgets.py::ThreatAdaptersBudgetTests`.

## 20. Threat intelligence correlation (118.25)

`threat_exposure/intel.py` (since 119.9 `intel/correlation.py`, re-exported by `threat_exposure.intel`; section 25) is the service; `models/intel.py` (`Advisory`, `AdvisoryMatch`), `views_intel.py`,
`urls_intel.py`, `forms_intel.py`, `templates/threat_exposure/intel/`; migration `0011_intel`, core `0149_intel` (task
type). Behind the "Threat intelligence" switch (off by default); turning it off keeps every advisory and match.

- **No new outbound feed.** No existing integration downloads advisory data, so none is added; nothing is scanned or
  probed. Sources: advisories entered by staff, a CSV / JSON file (below), and the CVE records Clientst0r already holds
  (`assets.Vulnerability`, copied by source record; their exploited flag is not recorded there). The Python dependency
  scan covers Clientst0r's own packages, not customer inventory, and the firmware check stores only the latest
  firmware version, not advisories, so neither is an advisory source.
- **Import format.** CSV with a header row, or JSON (a list of objects or `{"advisories": [...]}`), at most 2 MB and
  5,000 rows. Fields: `key` and `product` (required), `title`, `vendor`, `affected_versions`, `fixed_version`, `severity`
  (critical, high, medium, low), `exploited` (yes / no / true / false / 1 / 0), `published` and `patch_available`
  (YYYY-MM-DD), `references` (http(s) links, separated by spaces or ";"; other schemes are dropped), `description`,
  `remediation`. Rows are upserted by key; invalid rows are skipped and listed; the import is audited.
- **Version ranges.** `*` = every version; ranges separated by `;` (or `||`), constraints inside a range by `,` with
  `<`, `<=`, `>`, `>=`, `=`, `!=`; a bare version matches that version and its sub-versions. Without ranges,
  `fixed_version` means "every version below it". Versions compare by numeric and word tokens (2.0 = 2.0.0,
  2.0rc1 < 2.0).
- **Inventory** (`intel.inventory`, local records only): external services (name and application version, operating
  system and version), assets (manufacturer and model with the firmware version, operating system and version) and
  the RMM software inventory of settled devices (vendor, name, version). An asset attached to an external service is
  scored on the service scope; a device's linked asset counts only when it belongs to the same customer. RMM rows older
  than 7 days or from an inactive or failed connection are stale.
- **Statuses** (section 17): confirmed affected (inside the range, vendor confirmed or not named, current data);
  potentially affected (vendor not confirmed by the inventory, or stale data); version unknown; patch status unknown
  (no version information in the advisory); not affected (current data outside the range); requires verification
  (stale data outside the range; stale never shows as not affected). A technician (`threat_manage_findings`) may record
  confirmed affected, mitigated, remediated, not affected or requires verification with a reason (audited); the
  recorded status is kept until the detected version changes. Confidence is high, medium or low with the evidence text.
- **Engine.** `inputs.INTEL_SOURCES = [_threat_intel]` passes every current match except not affected as a
  `ThreatIntelMatch` (advisory key, scope, status, exploited flag, severity, category, dedup key
  `intel:<advisory>:<scope>`), ordered by id. The model is unchanged: potentially affected raises likelihood,
  confirmed affected counts as a finding, and a confirmed exploited-in-the-wild match on an internet-facing service
  triggers the existing `kev_internet_facing` override.
- **Findings.** "Raise a finding" creates (or reuses) one finding per dedup key with `detection_source='threat_intel'`
  and the same dedup key, so the engine counts the condition once; the finding lifecycle gives it the technician, due
  date, ticket and verification shown in the reports.
- **Job.** `manage.py threat_exposure_intel` (task `threat_exposure_intel`, every 6 hours; idle while the module or the
  switch is off) copies the asset vulnerability records, correlates every customer and queues a background
  recalculation (`recalc.request(inline=False)`) for each customer whose matches changed.
- **Pages.** `/threat-exposure/<customer>/intel/` (the Customer 360 "Threat intelligence" section,
  `threat_view_details`); `/threat-exposure/intel/affected/` (the MSP-wide affected customer report with publication
  and patch dates, exposure, affected inventory, safeguards recorded on the service, status, responsible technician,
  deadline, ticket and verification; every row limited to the viewer's customers); `/threat-exposure/intel/advisories/`
  (the advisory store: list, add, edit, file import, copy from asset vulnerabilities; `threat_manage_integrations` for
  every customer). Budgets in `core/tests/test_page_budgets.py::ThreatIntelBudgetTests`.

## 21. Optional contribution to the customer health score (118.27)

`threat_exposure/health_component.py` registers the signal `threat_exposure_risk` in the health score's Security
dimension (from `ThreatExposureConfig.ready`). It reads the latest stored `ScoreResult` only and never imports the
engine; the threat risk score stays independent.

- **Switch.** `HealthScoreConfig.include_threat_exposure` (health_score migration `0002`), off by default, on the
  health score weights page (install default or a customer override). While it is off, or the Threat & Exposure module
  is off, the signal is left out like a switched-off module (`registry.Signal.enabled`, checked in
  `scoring.compute_dimension`).
- **Value.** 100 - final score (higher risk, lower health), graded with the health thresholds. Insufficient data and
  "no assessment yet" are unknown (not scored, labelled "Insufficient data"); a provisional result is scored and
  labelled "Provisional"; a result older than 45 days is stale and not scored.
- **Methodology change.** Turning it on or off is audited (`health_score_methodology_changed`) and the next snapshot
  shows "Methodology change" (`scoring.methodology_changes`: signals added or removed between snapshots), so the
  overall change is not read as a change in health; the new signal is not listed under "Why it changed".
- **Visibility.** The signal requires `threat`: staff without `threat_view_scores` at the customer do not see it (the
  dimension and overall figure are recomputed without it), and the portal health summary never includes it.

## 22. Phase 119 shared data model, permissions, switches and tasks (119.2)

Phase 119 (threat intelligence, vulnerability management and customer impact) extends this app; it is not a
second module. 119.2 creates every shared table, permission, switch and scheduled task at once
(`threat_exposure` 0012_ti_foundation, `core` 0150_ti_tasks, `accounts` 0081_roletemplate_threat_intel,
`tech_access` 0014_owners_group_threat_intel), so the parallel Phase 119 packages add behaviour without colliding
on migrations. The program brief is `docs/threat_intel/` (REQUIREMENTS, CHECKLIST); the tables below carry no
behaviour beyond their constraints until the owning id ships.

### 22.1 Install-wide public intelligence (no customer)

| Model (module) | Purpose | Key constraints / indexes | Behaviour |
|---|---|---|---|
| `IntelSource` (`models/feeds.py`) | one intelligence source: kind, URL, auth mode, encrypted `credential`, **enabled (default off)**, trust, priority, poll interval, rate limit, terms and attribution, checkpoint, last attempt / success / error, counters | `key` unique; (enabled, kind) | 119.6 |
| `IntelFetchRun` | one fetch: counts, HTTP status, rate-limited until, redacted error, checkpoint before / after | (source, -started_at), (ok, -started_at) | 119.6 |
| `NewsItem` | metadata only: headline, sanitized summary, dates, link, cluster key, threat, CVE ids, tags | unique (source, guid); (-published_at); (threat, -published_at) | 119.8 |
| `Threat` (`models/intel.py`) | one CVE (`canonical_key` = CVE id) or non-CVE threat (`TI-<uuid>`); kind, severity, CVSS, EPSS, KEV (dates, ransomware), exploitation, patch available, rejected / withdrawn, industries, regions | `canonical_key` unique; EPSS in 0-1 and CVSS in 0-10 (check); indexes on kind/change, KEV, severity, EPSS | 119.9 / 119.8 |
| `Advisory` (118.25, extended) | adds `threat`, `intel_source`, `source_advisory_id`, `revision`, `status`, `cve_ids`, CVSS, `published_at` / `modified_at`, `raw_ref` | global `key` uniqueness dropped: local rows (no `intel_source`) keep one key namespace (`te_adv_local_key_unique`), feed rows unique per (`intel_source`, `source_advisory_id`), a feed row needs its record id | 119.9 |
| `AdvisoryAffected` | one affected product of an advisory: catalog product (nullable until normalized), vendor / product text, CPE, purl, structured version ranges, fixed versions, components, configuration prerequisites, platform | (product), (advisory) | 119.9 / 119.10 |
| `AdvisoryRevision` | material-change history: {field: [before, after]}, fetch run | (advisory, -at) | 119.9 |
| `Manufacturer`, `ManufacturerAlias`, `Product`, `ProductAlias`, `ProductIdentifier`, `ProductEdition`, `PatchSupersedence`, `UnmatchedProduct` (`models/catalog.py`) | the normalized catalog: families (`parent`), kinds, version schemes, lifecycle dates, backport flag; alias kinds exact / normalized / token (no regular expressions); CPE 2.3 / purl / SWID / vendor ids; supersedence; review queue (reported text and counts only, never a customer name) | normalized names unique per manufacturer; identifier (kind, value) unique; supersedence not self | 119.3 |
| `CapabilityDeclaration`, `AdapterSetting` (`models/sources.py`) | capability vocabulary of spec section 3 per provider or connection, with fixture / live testing record ("live tested" needs date, by and note, check constraint); per-adapter switch (missing row = follows the module switches) | unique per provider + capability (+ connection) | 119.4 |
| `ConnectorDefinition`, `MappingTemplate`, `ImportRun`, `ImportRowError` (`models/connectors.py`) | read-only generic connectors (file / REST / webhook / RSS / TAXII), encrypted credential and webhook secret, allowed host, mapping as data, customer / asset mapping rules, enabled (default off); runs with counts, dry run, checkpoint, row errors (redacted) | `key` unique; (connector, -created_at) | 119.20 / 119.21 |
| `RemediationCampaign`, `IntelAlertRule`, `IntelAlertEvent`, `Watchlist`, `WatchlistEntry`, `BriefingSubscription` | install-wide parents (a campaign spans customers; a rule or watchlist with no customer covers every customer) | see the models | 119.17 / 119.18 / 119.19 |

### 22.2 Customer evidence (`CustomerScoped`, read through `access`)

| Model | Purpose | Key constraints / indexes |
|---|---|---|
| `InventoryObservation` (`models/inventory.py`) | one source record's statement that a product / version is present on an asset, service or device: reported and normalized values, kind, catalog product and edition, generic source connection, source record id, fingerprint, verification, `is_current` | (organization, product, is_current) and (product, is_current) for batched correlation; one current row per (organization, adapter, source record, kind, fingerprint); must name an asset, service, device or subject; same-customer links |
| `AssetIdentity`, `AssetIdentityLink` | consolidation on strong keys only (serial, hardware UUID, MAC set, RMM / MDM / Intune ids), never across customers | (organization, serial), (organization, UUID); one identity per documented asset; one link per source record |
| `OwnershipReview` | a source record whose customer is unresolved (customer empty while open) | one open review per source record |
| `AdvisoryMatch` (118.25, extended) | adds `threat`, `product`, `match_basis`, `evidence_state`, `inventory_observations`, `explanation`, `exposure`, `safeguards`, dismissal fields | **unique (organization, threat, match_key)** (was per advisory); a fuzzy or AI basis never confirms (`clean`) |
| `ThreatTriage` | follow / acknowledge / assign / investigating / bookmark / dismiss by a user or team, for one customer or every customer (`organization` empty) | user or team required; assign needs an assignee; dismissal needs a reason |
| `CampaignTarget` | one customer of a campaign with ticket, finding, technician and exposure milestones | unique (campaign, organization) |
| `DocumentationGap`, `VerificationTask` (`models/gaps.py`) | gap rules and the verification queue | one open gap per (customer, rule, target) |

**Shared evidence vocabulary.** `models/base.EvidenceFields` (abstract) holds source, adapter key, observed at,
last successful sync, confidence, fresh until, evidence reference and superseded by. `Observation` (control
evidence) and `InventoryObservation` (technology evidence) both inherit it, so the two never drift; they are
separate tables because the facts and volumes differ and `adapters.conflicts` must never scan inventory rows.
`vocab.OBSERVATION_SOURCES` gained `import`.

**Re-keying existing matches.** 0012 gives every existing advisory a `Threat` (its CVE id when the key is exactly
one, else `TI-<uuid>`) and sets each match's threat to its advisory's, then makes the column required and swaps
the unique key. Because 118.25 keys were globally unique and only an exact CVE key shares a threat, no existing
match collapses: nothing is merged or deleted and manual statuses, notes and finding links are kept
(`test_ti_foundation::AdvisoryMatchMigrationTests`). `Advisory.save` keeps every new advisory grouped
(`Threat.ensure_for_advisory`); `intel.correlate_org` keys matches by threat, so two feeds describing one CVE
produce one match per inventory item (the first advisory wins until 119.10 picks the strongest). The engine dedup
key (`AdvisoryMatch.engine_key`) is unchanged; 119.11 owns scoring dedup (audit B4 / B5).

### 22.3 Permissions (accounts 0081)

Eight new keys in module `threat`, none customer-assignable: `threat_view_intel`, `threat_manage_intel_sources`,
`threat_manage_catalog`, `threat_manage_watchlists`, `threat_confirm_applicability`, `threat_mark_not_affected`,
`threat_manage_campaigns`, `threat_run_sync` (constants `access.INTEL_*`). The other spec section 23 permissions
reuse Phase 118 keys (PROGRAM section 6). Role defaults (untouched built-in roles only): Owner, Organization
Administrator and Security Administrator all eight; Manager view, watchlists, confirm, not affected, campaigns,
sync; L1 view and watchlists; L2 / L3 also confirm and not affected; Security Analyst L2 plus sync; Auditor view.
The default "Owners" access group follows its role (tech_access 0014). `access.require_intel_perm(perm, switch)`
is the view decorator for install-wide intelligence pages (404 while off, 403 without the permission at any
customer, `request.threat_org_ids` for the aggregate rule).

### 22.4 Switches

Thirteen new `ThreatExposureSettings` switches, all off, grouped under "Threat intelligence" on Settings → Threat &
Exposure: `intel_vuln_feeds_enabled`, `intel_news_enabled`, `intel_impact_enabled`, `intel_auto_reassess_enabled`,
`intel_score_contribution_enabled`, `intel_auto_tickets_enabled`, `intel_campaigns_enabled`,
`intel_emergency_notifications_enabled`, `intel_ai_enabled`, `intel_public_ai_enabled` (owner decision 2: AI on
public advisory text only), `intel_customer_reports_enabled`, `intel_portal_visibility_enabled`,
`intel_watchlists_enabled`. `access.intel_feature_enabled(switch)` is true only while the module, the 118.25
`threat_intel_enabled` switch, the switch itself and the Phase 118 switch it builds on
(`models.config.INTEL_SWITCH_REQUIRES`: automated tickets, AI assistance, customer reports, customer visibility)
are on; AI switches also need `psa_ai_enabled`. Per-source, per-adapter and per-connector switches are the
`enabled` rows above. `intel_score_contribution_enabled` is read by 119.11 (until then 118.25 matches reach the
engine as before).

### 22.5 Scheduled tasks (core 0150)

| Task | Command | Switch | Interval | Work by |
|---|---|---|---|---|
| `ti_feeds_vuln` | `threat_intel_feeds --kind vuln` | `intel_vuln_feeds_enabled` | 60 min | 119.6 / 119.7 |
| `ti_feeds_news` | `threat_intel_feeds --kind news` | `intel_news_enabled` | 30 min | 119.8 |
| `ti_inventory` | `threat_intel_inventory` | `intel_impact_enabled` | 60 min | 119.5 |
| `ti_correlate` | `threat_intel_correlate` | `intel_impact_enabled` | 15 min | 119.10 |
| `ti_reconcile` | `threat_intel_correlate --reconcile` | `intel_impact_enabled` | daily | 119.12 |
| `ti_connectors` | `threat_intel_connectors` | `integration_adapters_enabled` | 15 min | 119.21 |
| `ti_alerts` | `threat_intel_alerts` | `notifications_enabled` | 5 min | 119.17 |
| `ti_briefings` | `threat_intel_briefings` | `intel_watchlists_enabled` | 60 min | 119.19 |
| `ti_retention` | `threat_intel_retention` | `threat_intel_enabled` | daily | 119.29 |

Every task is seeded **disabled** in the scheduler and `jobs.TI_TASKS` lists it. Each command goes through
`jobs.run_ti_task`: while the module, "Threat intelligence" or its switch is off it prints the reason
("skipped: … is off") and changes nothing (audit G15); when on, it runs the owning id's runner registered in
`jobs.TI_RUNNERS` (one line per id), and until then says no work is registered and exits cleanly. 118.25's
`threat_exposure_intel` keeps running its own correlation until 119.10 aliases it to `ti_correlate`.

The feed fetcher interface (`threat_exposure/feeds/base.py`: `FeedFetcher`, `FeedRecord`, `FetchResult`) is part
of 119.2 so 119.6, 119.7 and 119.8 build in parallel.

Not in 119.2 (moved): the "Threat Intelligence" navigation section and its guide arrive with the first page,
119.13, so no empty section or placeholder page ships.

## 23. Normalized technology catalog and version comparison (119.3)

Install-wide reference data that maps what inventory sources report ("Microsoft Windows NT 10.0.14393", "Google
Chrome", "FortiGate") to one catalog product with its edition and a version read under that product's scheme. Code:
`threat_exposure/catalog/` (pure `versions.py` and `normalize.py`; `resolver.py`, `review.py`, `edits.py`,
`lifecycle.py`, `seed.py`, `forms.py`), pages `views_catalog.py` / `urls_catalog.py` /
`templates/threat_exposure/catalog/`. Migrations: `0013_catalog` adds `Product.vendor_scheme`; `0013_catalog_seed`
loads a small curated seed (idempotent, keeps administrator edits, reverse keeps the data). No outbound call and no
new dependency (owner decision 1).

### 23.1 Version comparison (`catalog/versions.py`, pure)

| Scheme | Rules |
|---|---|
| `generic` | the 118.25 comparator kept exactly (numeric and word tokens, 2.0rc1 < 2.0 = 2.0.0) |
| `dotted` | any number of numeric parts, trailing zeros equal |
| `semver` | MAJOR.MINOR.PATCH, pre-release below the release, numeric identifiers below alphanumeric, build metadata ignored |
| `pep440` | the already installed `packaging` |
| `rpm` | [epoch:]version[-release] with rpmvercmp (`~` before everything, `^` after the base); a missing release matches any release |
| `debian` | dpkg ordering of [epoch:]upstream[-revision] |
| `windows_build` | major.minor.build.revision; the same build with one revision missing cannot be ordered (unknown) |
| `vendor` | `Product.vendor_scheme`: FortiOS (`7.2.5 build 1517`), Cisco IOS / IOS XE (different trains of one release are not ordered), Junos (R / X trains not ordered), PAN-OS (`-hN` hotfixes) |

`evaluate(version, ranges, fixed=, fixed_builds=, scheme=, vendor_scheme=, backports=)` returns a `Verdict`
(`affected`, `not_affected`, `unknown` and a reason). Ranges: `*`; comma = and; `;` or `||` = or; a bare version,
`2.4.*` or `2.4.x` = that version and its sub-versions; `1.2 - 1.5` inclusive; a list of such strings; structured
ranges (`introduced` / `fixed` / `last_affected` / `limit` / `version`, OSV `events`, an optional `scheme`). Every
range 118.25 accepts gives the same answer (`IntelParityTests`). **An unreadable version or range is unknown, never
"not affected"**. Backports: a version at or above a listed fixed build of the same release stream (rpm / Debian:
same epoch and upstream version; others: same leading parts) is not affected whatever the range says; for a product
whose vendor backports fixes (`Product.backports_fixes`), an "affected" verdict without a fixed-build list is only
unknown.

### 23.2 Resolving reported strings (`catalog/resolver.py`)

`resolve(vendor, product, version) -> CatalogMatch(product, edition, version_parsed, basis, confidence, version,
manufacturer, suggested_product, reason, candidates)` and `resolve_many(items)` for a batch. Steps, first hit wins:
CPE / package URL identifier (100) → exact alias (100) → normalized alias on the reported text, then without
bracketed notes / architecture / version, without a leading manufacturer name, without edition words (95, 90 after
a transformation) → the product's normalized name with a confirmed manufacturer, or no vendor reported and one
product of that name (90) → token alias, every token present, two at least (85). A reported vendor not in the
catalog lowers an alias hit by 10. An alias limited to a manufacturer applies only when the reported vendor is that
manufacturer (every one-word seed alias is limited: Apple "iOS" never maps to Cisco IOS); a product of another
recognized manufacturer never matches; two products tied at one priority are `ambiguous` (no product). Anything else
is at most a `fuzzy` **suggestion** (`product=None`, `suggested_product` set, confidence ≤ 60): name similarity never
confirms (audit B7, PROGRAM 1.3). `CatalogMatch.deterministic` / `.advisory_basis` ('exact' / 'fuzzy') map onto
`AdvisoryMatch.match_basis`. Versions come from the reported version, the identifier or the product text and are
parsed under the product's scheme (`version_parsed` None when unreadable).

Performance (spec 24): `CatalogIndex` holds every lookup in memory (six queries); a stamp query (row count, latest
change and highest id of the six catalog tables, one `UNION ALL`) decides whether the cached index is current, so a
batch costs one query once cached and nothing per row (`ResolverTests.test_bulk_resolve_reads_the_catalog_once`).
Edits invalidate the index in the editing process; other workers see the stamp change. Catalog changes therefore go
through `save()` (a queryset `update()` does not move the stamp). `CatalogIndex.family_ids(product_id)` gives the
family chain for 119.10.

### 23.3 Review queue, edits, lifecycle and supersedence

* `review.record_unmatched(rows)` (callers: 119.5 writers, 119.10) aggregates unmatched and ambiguous strings by
  `vendor|product|kind` (version, architecture and bracketed notes removed) in two queries per 500 strings:
  occurrences, the largest number of customers in one run, up to ten source keys, the fuzzy suggestion. It never
  stores a customer name. `map_unmatched` adds a normalized alias (origin "review", limited to the reported
  manufacturer; an unknown vendor text becomes a manufacturer alias when free; a vendor of another manufacturer is
  refused); `ignore_unmatched` / `reopen_unmatched`. Every decision is audited.
* `edits.*`: manufacturers, products (normalized name, family loop refused, vendor scheme required for "vendor"),
  manufacturer aliases, product aliases (token aliases need two words), identifiers (canonical, one product per
  identifier), editions, supersedence (KB ids normalized), removal. Every change is audited (`threat_exposure.audit`,
  install-wide) and refreshes the index.
* `lifecycle.lifecycle_state(product)` (supported / mainstream ended / security ended / end of life / **unknown when
  no date**); `lifecycle.fix_installed(required, installed, product)` follows supersedence chains (product rows and
  rows without a product; cycle-safe; one query).

### 23.4 Pages and access

`/threat-exposure/intel/catalog/` (products, resolve tester), `products/new/`, `products/<pk>/` (aliases,
identifiers, editions, supersedence, version tester), `products/<pk>/edit/`, `manufacturers/[<pk>/]`,
`review/[<pk>/]`. Every page needs `threat_manage_catalog` **for every customer** (the catalog changes matching for
all of them; `access.require_install_perm`) and is 404 while the module or "Threat intelligence" is off (data kept).
The pages hold no customer data. Linked from the advisory store until 119.13 adds the Threat Intelligence section.
Query budgets: `core.tests.test_page_budgets.ThreatCatalogBudgetTests`.

### 23.5 Seed

About 60 common MSP products from 32 manufacturers: Windows and Windows Server families, Exchange, SQL Server, IIS,
Office, Microsoft 365 Apps, Edge, Teams, browsers, PDF reader, archivers, Java, remote access tools, Apache HTTP
Server, Tomcat, Log4j (CPE and Maven package URL), OpenSSL, OpenSSH, nginx, Python, Node.js, ESXi, vCenter, Veeam,
FortiOS, Cisco IOS / IOS XE, Junos, PAN-OS, SonicOS, UniFi, NetScaler ADC, Ivanti Connect Secure, RHEL, Ubuntu and
Debian (backporting vendors). Lifecycle dates are seeded only where the vendor publishes them (Microsoft Lifecycle
Policy); everything else reads "unknown" until 119.7's lifecycle feed or an administrator fills it.

Remaining (other ids): the inventory writers (119.5) and the correlator (119.10) call `resolve_many` and
`record_unmatched`; hardware models are supported as products of kind hardware but none is seeded and
`hardware.EquipmentModel` is not linked yet; component and configuration-prerequisite evaluation is 119.10.
## 24. Capability registry, connector interface and safe outbound client (119.4)

119.4 is the one outbound path and the one connector interface of Phase 119 (it also delivers the 84.1 connector
SDK for pull connectors and intelligence sources). It wraps the existing provider families; it does not replace
them.

### 24.1 Safe outbound client

| Layer | Where | Rules |
|---|---|---|
| Streamed download | `core/safe_http.download_to_file` (id-commented 119.4, AUDIT G7) | every `core.safe_http` guard (URL text check, connect-time IP pinning so DNS cannot rebind, no proxies, metadata always refused); redirects followed by hand (at most 3), each hop re-checked and optionally held to an allowed host set; caller headers (credentials, validators) dropped on a hop to another host; byte cap, separate decompressed cap and ratio cap for gzip (also a transfer `Content-Encoding`) and zip (member count, declared and actual sizes, members written to numbered files so archive paths never reach the filesystem), content-type allowlist; a 0700 private temporary directory removed by `DownloadResult.cleanup()`; wall-clock deadline at the socket |
| Retries and rate | same | the `providers/base._create_session` pattern: at most 3 retries with exponential backoff on 5xx, never on 429 (its Retry-After is returned as `RateLimitedError.retry_after`, never slept on); a per-host token bucket (`host_bucket`) |
| Intelligence wrapper | `threat_exposure/http.py` | User-Agent `Clientst0r/<version>` that a caller cannot override (owner decision 4); credentials from `IntelSource.credential` (encrypted) in headers only; ETag / Last-Modified from the source checkpoint (`conditional_headers`, `remember_validators`); private networks only for hosts an administrator lists (`IntelHostAllowance`: RFC 1918 / CGNAT / ULA, never loopback, link-local or metadata); every error and log line passes `redact`; refuses to run under the test runner (`NetworkRefused`) |

Nothing calls out while a page renders: the pages read stored rows; the connection test is a POST (one bounded GET,
nothing parsed or stored, 10 per hour per user, audited).

### 24.2 Connector interface and fetch runs

`sources/connector.FeedConnector` implements the 119.2 `feeds.base.FeedFetcher` protocol and adds connection
validation (`test_connection`), declared `supplies` / `capabilities`, retrieval helpers bound to the source's hosts,
cursor pagination (`fetch_page` → `Page`, at most `max_pages`; the checkpoint moves only with a complete page),
`normalize` (a bad record counts as failed and never stops the run), typed redacted errors and `health`.
`sources/registry` registers fetchers by source key (custom sources by `checkpoint['fetcher']`) and record sinks by
`FeedRecord.kind` (119.9 advisories / threat signals, 119.8 news, 119.3 lifecycle / supersedence).
`sources/runner.run_source` owns the lifecycle: a disabled source never runs; an `IntelFetchRun` per run with counts,
HTTP status, checkpoint before / after and a redacted error classified with the `events.source_health` reasons;
a 429 sets `rate_limited_until`; failures back off (interval × 2^failures, at most 24 h); a failed run keeps the
checkpoint and the stored records. `run_due(kinds)` is what the 119.6 / 119.7 / 119.8 task runners call
(`jobs.TI_RUNNERS` stays theirs). `sources/health.py` derives one state from stored fields (disabled, never
synchronized, current, stale, failing, rate limited, no fetcher yet) and always shows the last successful sync.

### 24.3 Capability registry and per-adapter switches

`sources/capabilities.py` declares, per provider, the spec section 3 capabilities it really stores today (seeded
from PROVIDERS.md: RMM, MDM, identity, backup, network, security webhooks, recorded vulnerabilities, monitors, peers
and planned imports), the code path and the fixture test classes; the 118.24 adapters declare theirs in
`adapters.ADAPTER_CAPABILITIES` (copied onto `Adapter.capabilities`). `sync_declarations` writes
`CapabilityDeclaration` rows (migration 0013 seeds the providers; "Refresh declarations from the code" adds the
adapters), never touches the live-test record and never deletes (a dropped declaration is marked "no longer
declared"). "Live tested" is only a manual record (date, by = the signed-in user, note), never set by code.
`discover_connections` counts the existing connection rows per family (total, customers, MSP-wide) so nothing is
configured twice. `adapters.available()` leaves out adapters switched off by an `AdapterSetting` row
(`registered()` lists all); a switched-off adapter writes nothing and its observations age into stale.

### 24.4 Built-in sources

`sources/builtin.py` lists the source matrix (SOURCES.md) as definitions: core vulnerability (KEV, NVD with its
mandatory notice, EPSS, Vulnrichment, CVE List), ecosystem and vendor (OSV bulk, GHSA, MSRC CSAF, Red Hat and Siemens
CSAF, CERT-EU, CERT/CC, CISA advisories, FortiGuard PSIRT, endoflife.date) and news feeds. SANS ISC is not built in
(owner decision 3). No row exists until an administrator adds the definitions (all disabled); enabling one is the
consent to that traffic. Existing rows keep the administrator's URL, interval, rate limit, credential and switch.

### 24.5 Pages and permissions

| Page | URL | Permission | Gate |
|---|---|---|---|
| Intelligence sources (list, add definitions, enable / disable, allowed hosts) | `/threat-exposure/intel/sources/` | `threat_manage_intel_sources` for every customer | module + "Threat intelligence" (404) |
| One source (settings, write-only credential, connection test, fetch runs) | `/threat-exposure/intel/sources/<pk>/` | same | same |
| Capability registry (matrix, live records, connections, adapter switches) | `/threat-exposure/settings/capabilities/` | `threat_manage_integrations` for every customer | module |

Every change is an audited change (`audit.guard.audited_change`) with a Threat & Exposure audit entry; a credential
appears in the log only as "[replaced]" / "[removed]". Migration: `threat_exposure` 0013_sources
(`IntelHostAllowance`, capability seed).
## 25. Advisory processing: multi-source merge, revisions and withdrawals (119.9)

118.25's `threat_exposure/intel.py` is now the package `threat_exposure/intel/`; `intel/__init__.py` re-exports
every name the module had, so `from threat_exposure import intel`, `from .intel import engine_matches` and the
118.25 tests are unchanged. `intel/correlation.py` is the moved 118.25 module (119.10 replaces its correlation
body); 119.9 adds `intel/store.py` (ingest), `intel/merge.py` (effective fields, provenance, threat merge,
withdrawal) and `intel/revisions.py` (material-change detection). Migration `0013_advisory_processing` (schema
only): `Advisory.threats` (M2M), `aliases`, `signals`, `material_state`, `content_hash`, `last_seen_at`;
`Threat.aliases`, `provenance`, `merged_into`; the match status `withdrawn` (`vocab.INTEL_WITHDRAWN`).

### 25.1 Ingest API (every feed calls it)

`intel.ingest(source, records, *, fetch_run=None, now=None, batch_size=500) -> IngestResult` takes the
`feeds.base.FeedRecord`s of one `IntelSource`. The payload keys are listed in the `intel/store.py` docstring
(advisory: CVE ids, aliases, texts, vendor / product, severity, CVSS, exploited, status, revision, dates,
references, the source's threat facts and the affected product list; threat_signal: a CVE with KEV / EPSS /
exploitation facts). `IngestResult` carries new / updated / revised / unchanged / failed / skipped counts,
`committed` (records inside committed batches), `ok` / `error` (redacted), up to 50 record errors,
`changed_threat_ids` and `merged_threats`; `as_counts()` maps onto `IntelFetchRun`.

- **Idempotent** per (`intel_source`, `source_advisory_id`). The same record twice in one batch: the last wins.
- **One Advisory per source record**, its `AdvisoryAffected` rows (one per product: vendor, product, CPE, purl,
  structured version ranges, fixed versions, components, configuration prerequisites, platform) and the 118.25
  string fields derived from the first product (`affected_versions` as a validated range string, `fixed_version`,
  `vendor`, `product`) so the 118.25 correlation reads feed rows until 119.10. Severity without a stated value is
  the CVSS band (9.0 critical, 7.0 high, 4.0 medium, above 0 low), else empty (unknown, never "medium").
- **Threat grouping.** One `Threat` per CVE. An advisory naming several CVEs links to every CVE threat through
  `Advisory.threats`; `Advisory.threat` is the first (the 118.25 FK, kept for matches). An advisory without a CVE
  joins the threat of a stored advisory whose record id or key it names as an alias (dedup across sources), else
  gets a `TI-<uuid>` threat. When a CVE is assigned later the TI threat is renamed to the CVE, or merged into the
  CVE's existing threat (`merge.merge_threat`): advisories, links, triage, news, alert events, watchlist entries
  and campaigns move; a match moves unless the CVE threat already has one for the same customer and inventory
  item, in which case its manual status, note and finding are copied onto that match when it has none and the old
  match stays on the old threat, no longer current. The TI threat is kept with `merged_into` set.
- **Signals.** A `threat_signal` (KEV, EPSS) is stored as the source's advisory row for that CVE, with no product
  (it never matches inventory by itself). A signal for a CVE nothing describes creates the threat only when it
  raises the known-exploited flag; score-only signals for unknown CVEs are skipped, so EPSS never creates a threat
  per scored CVE.

### 25.2 Merge and provenance (`merge.recompute_threats`)

Every source keeps its own values on its own row; the threat holds the effective values and
`Threat.provenance` = `{field: {"source", "advisory", "value"}, "alternatives": {...}, "sources": [...]}`.

| Effective field | Precedence |
|---|---|
| affected products, fixed versions, patch available | vendor, then aggregators (ecosystem, CERT), then vulnerability catalogs, then local rows; only a source that states versions counts; the others are listed under alternatives |
| severity, CVSS | NVD, then other vulnerability catalogs, vendor, aggregators, local rows; the vendor's and every other source's value shown alongside |
| title, summary | NVD / CVE catalogs, vendor, aggregators, local rows |
| known exploited (KEV) | a flag: listed while any source currently says listed, so only the source that raised it can lower it; dates and ransomware from the exploitation source first |
| exploitation status | the strongest any source states (a KEV listing or exploited flag counts as exploited in the wild); the earliest exploitation date |
| EPSS | the scoring source, latest date |
| rejected | a source marked the CVE rejected, or a vulnerability catalog withdrew the CVE record |
| withdrawn | every source row of the threat is withdrawn or rejected |

Ties go to `IntelSource.priority` (lower wins), then the older row. Rejected and withdrawn rows are kept and stop
contributing. Local rows (manual, import, asset vulnerability) take part through their threat FK.

### 25.3 Revisions and material changes (`intel/revisions.py`)

Material fields: affected products and ranges, fixed versions, severity band, exploited (flag, KEV listing,
exploitation status), status rejected / withdrawn, CVE ids. The content hash covers the whole normalized record
with whitespace collapsed and references and aliases compared as sets.

- Same hash: only `last_seen_at` moves (one `UPDATE` per batch).
- Same material state: values refreshed quietly (a description typo), no revision, no change event.
- Material change: values written, the `AdvisoryAffected` rows rebuilt, an `AdvisoryRevision` with
  `{field: [before, after]}` of the material fields only (with the source revision and fetch run), the advisory
  status becomes `revised` unless rejected / withdrawn, and the advisory's threats (old and new links) are
  recomputed and reported. A new source record is a material change of its threats, except a score-only signal.
- A threat whose effective severity, KEV flag, exploitation status, patch availability, rejected or withdrawn
  flag changed, or that had a material advisory revision, gets `last_material_change_at` and is in
  `changed_threat_ids`. EPSS movement alone is not material (119.11 reads it from the threat).

### 25.4 Rejection and withdrawal

A rejected or withdrawn threat's matches get status and computed status `withdrawn` (no engine signal:
`engine_matches` leaves them out; neutral tone). Nothing is deleted; `manual_status`, `manual_note`, `manual_by`
and the finding link are kept. The 118.25 correlation keeps such matches withdrawn and skips rejected / withdrawn
source rows of a live threat. When the threat is reinstated its matches return to the recorded status, else
"requires verification" until the next correlation.

### 25.5 Material-change hook (for 119.10 / 119.12)

After each committed batch the store sends `intel.material_change` (Django signal; `source`, `threat_ids`) and
calls every function registered with `intel.on_material_change(func)`; `intel.changed_threat_ids_since(when)`
is the reconciliation read. 119.9 never correlates.

### 25.6 Scale (spec section 24)

Records are processed in batches (default 500), each in its own transaction, with a bounded number of queries per
batch whatever its size: the batch's advisories (with their links), its CVE threats and alias candidates are read
once; advisories, affected rows, links, revisions and threats are written with bulk create / update. A failing
batch is rolled back and the run stops: earlier batches stay committed, `committed` tells how far it got, and a
replay is idempotent, so the caller resumes from its checkpoint. An unreadable record is counted as failed and
skipped. `ingest` is not called during a request (feeds run on the scheduler, gated by their switches); it does
not read the switches itself. `test_ti_advisory_processing::BatchTests` checks the query count stays flat as the
batch grows.

Known limits (planned): alias dedup looks up the identifiers a record names against stored record ids and keys,
not the reverse (a stored advisory's alias list naming a new record id); multi-CVE advisories produce 118.25
matches on their first CVE's threat only, and only the first affected product feeds the 118.25 string fields,
until 119.10 matches on `AdvisoryAffected` per threat. Rebuilt `AdvisoryAffected` rows keep a catalog product
already set on the row describing the same vendor, product, CPE and purl.

## 26. Unified technology inventory (119.5)

`threat_exposure/inventory/` turns what Clientst0r already stores into customer-scoped `InventoryObservation`
rows (119.2 table): which product and version, on which asset, service or device, from which source. Pages
`views_inventory.py` / `urls_inventory.py` / `templates/threat_exposure/inventory/`; migration `0015_inventory`
(`InventoryObservation.match_basis`, `source_label`; `AdapterRun.checkpoint`). No outside call, no scanning, no
new dependency.

### 26.1 Writers (`inventory/collectors.py`)

| Writer key | Reads | Facts | Freshness |
|---|---|---|---|
| `assets` | `assets.Asset` (documentation) | OS, hardware model, firmware | last edit + module default freshness (audit G2) |
| `external_services` | T&E `ExternalService` (not archived) | application and version, OS | as above |
| `business_apps` | Customer 360 `BusinessApplication` (one row per server asset) | application and version | as above |
| `cloud_services` | Customer 360 `CloudService` | cloud platform in use | as above |
| `rmm` | `RMMDevice` (resolved owner only) and `RMMSoftware` of every RMM connection | OS, hardware, software | connection's last sync + 7 days |
| `mdm` | `MdmDevice` (mapped customer, not removed) and its `apps` | OS, hardware, apps | last sync + 14 days |
| `network_controllers` | `NetworkAssetLink` (UniFi, Omada, Grandstream) | hardware, firmware (empty = version unknown) | last sync + 7 days |
| `netconfig` | `netconfig.BackupTarget` + latest `ConfigBackup.firmware_version` | network OS / firmware | last success + max(7 days, 3 × cadence) |

Observations use the existing vocabulary: documented records `clientst0r_record`, synchronized data `integration`,
technician-added facts `manual`, generic imports (119.20) `import`. A connection that is inactive or whose last
sync failed (an expired NinjaOne token, audit G5; a failing configuration collection) is **held**: the writer
neither collects nor retires its rows; they stay current as evidence with `fresh_until` clamped to now, so they read
stale, never current, never "not affected" (spec 7). Every writer returns per-connection health lines (name, last
successful sync, connected, stale, note) stored on `AdapterRun` (`inventory.<writer>`, the 118.24 health line).

### 26.2 The writer (`inventory/writer.py`)

`apply(org_id, writer_key, items, hold_connections=, index=, identity_map=)` is the single writer. Rows are keyed by
(customer, writer, source record, kind, fingerprint) (software fingerprint = vendor and name, plus the version when
one device reports several installs). Product strings go through `catalog.resolver.resolve_many` (one in-memory
index): only a deterministic catalog match sets `product` (`match_basis='exact'`); a fuzzy suggestion or an
ambiguous name leaves it empty, caps the confidence at 40 and is sent to `review.record_unmatched` (only for new or
changed rows, so a steady inventory does not inflate the queue). New key → new row; changed facts → new row that
supersedes the old (`is_current=False`, `superseded_by`); unchanged facts → freshness and link fields refreshed in
place; facts no longer reported → retired (kept). Values are one line, credential-like text redacted, truncated.
An item of another customer raises. Query count: one read of the current rows plus a fixed number of bulk
statements per 500 rows (`WriterTests.test_query_count_is_flat`).

### 26.3 Consolidation, ownership, conflicts

* `identity.consolidate` groups a customer's documented assets, RMM devices and MDM devices into `AssetIdentity`
  rows with one `AssetIdentityLink` per record, on strong keys only: integration links (same customer), serial
  (placeholders ignored), hardware UUID, MAC (multicast, zero and locally administered ignored), Intune id. Never IP
  or host name, never across customers. Identities keep their id across runs; two documented assets in one group →
  "needs review"; an identity without records → retired.
* `ownership.sync` opens one `OwnershipReview` per RMM device that is unresolved / moved / without a customer and per
  unmapped MDM device; they write nothing for any customer. The decision stays on the integration's device page;
  the review closes (with the customer) when the device is resolved there or removed.
* `conflicts.detect`: fresh current rows of one catalog product on one identity from two writers whose versions are
  neither equal nor one a less precise form of the other (compared under the product's version scheme) are marked
  `conflicting`, both kept, with one open `VerificationTask` (`inventory_version_conflict`, the sources and versions
  in the detail). A technician-verified row settles the group; agreement returns the rows to unverified and closes
  the task.

### 26.4 Runner and pages

`ti_inventory` (`jobs.TI_RUNNERS`, `inventory/runner.run`; idle unless the module, "Threat intelligence" and
"Customer impact assessment" are on): ownership sync; per writer one or two aggregate stamp queries for every
customer; a (customer, writer) whose stamp, the catalog stamp and the documentation freshness are unchanged since
its last successful run is skipped (`--full` ignores the stamps, `--customer` limits); when an identity writer
changes, all identity writers of that customer run so consolidation sees every source; each writer in its own
savepoint. A writer switched off by `AdapterSetting` (`inventory.<writer>`) writes nothing and its rows age into
stale. "Refresh now" only queues the scheduled task.

| Page | URL | Permission |
|---|---|---|
| All customers (counts, stale, conflicts, source state; writer switches; ownership reviews) | `/threat-exposure/intel/inventory/` | `threat_view_details` at a customer (counts limited to them); switches and reviews `threat_manage_integrations` for every customer; Refresh `threat_run_sync` for every customer |
| Customer inventory (summary, gaps: missing firmware / patch information, conflicts, sources, products, unidentified strings, add a fact) | `/threat-exposure/<customer>/intel/inventory/` | `threat_view_details`; adding, verifying, removing a manual fact `threat_manage_evidence` (audited) |
| Consolidated assets | `.../intel/inventory/assets/` | `threat_view_details`; serials and MACs need `threat_view_sensitive` |
| Product drill-down (observations, versions, history, lifecycle) | `.../intel/inventory/product/<id>/` | `threat_view_details` |

All 404 while the module, "Threat intelligence" or "Customer impact assessment" is off (data kept). Budgets:
`core.tests.test_page_budgets.ThreatInventoryBudgetTests`.

Remaining (other ids): per-device patch and protection facts, backup server versions and Intune detected apps
(119.24, `inventory/writers_security.py`); parsed firewall policy and firewall management APIs (119.25); Rem0te
software inventory (119.26, contract-gated); ownership and verification queue UI (119.16); 119.10 replaces
118.25's `intel.inventory()` with a read of current rows.
## 27. Core vulnerability feeds and source registry additions (119.6)

Five fetchers on the 119.4 connector SDK (`threat_exposure/feeds/`), registered with `sources.registry` by
`feeds/registry.register()` (called from `apps.ready()`), which also registers the `advisory` and `threat_signal`
record sinks: both go to `intel.store.ingest` (119.9). A store that stops (`IngestResult.ok` false) raises, and
`sources.runner.run_source` now treats any store exception as a failed run: the transaction is rolled back, the
checkpoint stays where it was, the run and the source show `store_failed: ...`.

| Fetcher | Source key / kind | Reads | Checkpoint | Emits |
|---|---|---|---|---|
| `kev.KevConnector` | `cisa_kev` / exploitation | the KEV JSON file (conditional request; no parse when `catalogVersion` is unchanged) | `catalog_version`, `date_released`, `listed` (CVE ids), HTTP validators | `threat_signal` per listed CVE (known exploited, dates, ransomware, required action; no vendor / product text, so it never matches inventory); `kev_listed: false` for a CVE that left the catalog (not withdrawn) |
| `nvd.NvdConnector` | `nvd` / vuln_catalog | CVE API 2.0, 2000 per page, `max_pages` 5 per run | `mode` (backfill / incremental), `backfill_started`, `last_modified_through`, `window_start` / `window_end`, `cursor` (startIndex) | `advisory` per CVE: English description, CVSS (v4.0 > v3.1 > v3.0 > v2, NVD's primary first), CPE configurations as affected rows with structured ranges (vulnerable matches; the AND platform kept as a prerequisite; a start-excluding bound kept as inclusive), references, dates, `Rejected` = rejected, NVD's copy of KEV dates |
| `epss.EpssConnector` | `epss` / scoring | the daily gzip CSV (conditional; first line `#model_version`, `score_date`) | `score_date`, `model_version`, validators | `threat_signal` with EPSS probability, percentile and date, only for CVEs that already have a `Threat`, and only when the stored value moved by 0.005 / 0.01 or is 7 days old |
| `cvelist.CveListConnector` | `cvelist` / vuln_catalog | `cves/deltaLog.json`, then one record file per queued CVE (100 per page) | `since` (newest `fetchTime` read), `queue` (CVE ids still to fetch, at most 20,000), validators | `advisory` from the CNA container (title, description, affected versions: `lessThan` = fixed, `lessThanOrEqual` = last affected, exact versions; unaffected, `git` and unreadable bounds skipped; `changes` not modelled), CNA CVSS, dates, REJECTED |
| `vulnrichment.VulnrichmentConnector` | `vulnrichment` / vuln_catalog | the same delta log and files as the CVE List | as the CVE List | `threat_signal` from the CISA ADP container only (SSVC exploitation, KEV date, ADP CVSS); records without it are skipped, not failed |

Rules:
- Every built-in source is disabled until an administrator enables it; the feed job runs only with the module,
  "Threat intelligence" and "Vulnerability feeds" on (`jobs.run_ti_task`).
- NVD: optional API key in the `apiKey` header (checked against the live API on 2026-12-13). The connector paces
  requests to NVD's documented limits (one per 6 s without a key, one per 0.6 s with one) on top of the per-host
  token bucket (capped at 10 / 100 per minute); 403 / 429 become a rate-limit wait. Incremental windows are at most
  120 days (the API refuses more) and start 15 minutes before the last completed window (replays are idempotent);
  a long gap is walked window by window in one run. The NVD notice (`sources.builtin.NVD_NOTICE`) is shown on the
  sources list and on the NVD source page.
- CVE List / Vulnrichment: file URLs are derived from the CVE id and the configured repository (GitHub raw host for
  the github.com repositories, else the source URL as a mirror base); links inside the delta log are never followed.
  The first run covers the delta log's 30 days; history comes from NVD.
- EPSS never creates a threat: the fetcher keeps only CVEs with a threat and the store skips any other score-only
  signal.

Feed job (`ti_feeds_vuln` -> `feeds.registry.run_vuln_feeds`, registered in `jobs.TI_RUNNERS`; it also runs the
119.7 vulnerability sources): (1) sources an administrator asked to run now (trigger "Run now", the user recorded),
(2) every due source (`runner.run_due`), (3) sources with work left over (`has_more`: an NVD backfill cursor, a CVE
List queue) again, trigger "Backfill", until a 15-minute budget is spent. Each pass is its own `IntelFetchRun`.

Pages (119.4's source pages extended; new routes in `urls_feeds.py` / `views_feeds.py`):
- `intel/sources/add/` (`ti_source_add`, `threat_manage_intel_sources` everywhere): an administrator-defined source
  read by a registered fetcher with `custom_ok` (KEV JSON, NVD-compatible API, EPSS file, CVE List layout; news
  fetchers can opt in). Created disabled, URL validated by the safe client's policy, credential write-only,
  built-in keys reserved; `checkpoint['fetcher']` names the fetcher.
- `intel/sources/<pk>/run/` (`ti_source_run`, POST, `threat_run_sync` everywhere): sets `checkpoint['run_requested']`
  for the next job pass; refused for a disabled source; no outside call while a page renders.
- The source settings form now edits category, trust level and priority (a built-in refresh no longer overwrites the
  category); the list shows trust / priority.

Built-in definitions changed: the CVE List and Vulnrichment rate limit is 60 per minute (one raw file per changed
CVE); NVD has no fixed rate limit (the connector's documented pace applies; a configured value only lowers it);
the NVD note records the verified header.

Known limits: SSVC "Automatable" / "Technical Impact" and CWE ids are parsed but the advisory store has no field
for them; no CVE List baseline archive import; NVD's notice on advisory pages arrives with the advisory detail
(119.14); every feed is fixture tested only (`threat_exposure/tests/test_ti_core_feeds.py`, hand-made samples in
`threat_exposure/tests/fixtures/ti/core/`).
## 28. Ecosystem, vendor and CERT advisory feeds and the lifecycle feed (119.7)

One `FeedConnector` per source in `threat_exposure/feeds/`, registered by `feeds/ecosystem.register()` (one line in
`apps.py`). Every source is a built-in definition from 119.4 (`sources/builtin.py`) and stays **disabled** until an
administrator enables it; the 119.6 task runner (`ti_feeds_vuln` → `sources.runner.run_due`) runs whatever is
enabled and due. All HTTP goes through `threat_exposure/http.py` (generic `Clientst0r/<version>` User-Agent,
host allowlist per source, caps, retries, token bucket); multi-request feeds wait for the bucket for at most a
few seconds per request and stop cleanly at a rate limit, keeping the checkpoint at the last record read. Parsing
helpers (`feeds/advisory_parse.py`) never raise anything but `ParseError`: JSON depth and size caps, defusedxml for
XML (DTDs, entities and external references refused), markup stripped from every text, only http(s) references.
No customer inventory or name is ever sent: the feeds are bulk exports, date cursors and public documents.

| Source key | Module | Read | Stored as |
|---|---|---|---|
| `osv` | `feeds/osv.py` | per configured ecosystem (`checkpoint['ecosystems']`, default PyPI, npm, Maven, NuGet, Go, crates.io, RubyGems, Packagist): `all.zip` once through `download_to_file` (bytes, decompressed total, per-member ratio and member-count caps; numbered member files), one ecosystem bootstrap per run; then `modified_id.csv` and the changed `<id>.json` (at most 500 per run, oldest first) | advisory per OSV id: CVE ids, aliases, package URL ranges (introduced / fixed / last_affected, ecosystem scheme; GIT ranges ignored), withdrawn; Chainguard / Wolfi (CC-BY-NC-ND) and MAL- reports excluded by default |
| `ghsa` | `feeds/ghsa.py` | REST `/advisories?type=reviewed&sort=updated&direction=asc&modified=>=<cursor>`, up to 10 pages; optional token | advisory per GHSA id: CVE, package ranges from `vulnerable_version_range`, first patched version, CVSS (v4 / v3), withdrawn |
| `msrc` | `feeds/msrc.py` | Microsoft's CSAF provider (as below) and the CVRF v3 monthly documents (two per run) | advisories; `supersedence` records (KB → superseded KB, per product) |
| `csaf_redhat`, `csaf_siemens`, custom `csaf` | `feeds/csaf.py` | `provider-metadata.json` → directory `changes.csv` or ROLIE feeds on the **same host**; documents changed after the per-distribution checkpoint (time, path), at most 200 per run, first run one year back; relative `.json` paths only | advisory per CSAF document: CVEs, product tree (vendor, family, product, version or `vers:` range, CPE, purl with rpm epoch, relationships as component of platform), VEX statuses (known / first / last affected listed, fixed as fixed versions, known not affected and under investigation never listed; a vendor advisory that only lists one fixed version per stream gives "below the fixed version"), highest CVSS, aggregate severity, `Exploited:Yes`, remediations; TLP AMBER / RED skipped |
| `cert_eu`, `cisa_advisories`, `fortiguard_psirt`, custom `advisory_rss` | `feeds/certeu.py` | RSS 2.0 / Atom with ETag / Last-Modified | metadata-only advisory: title, sanitized summary, date, link, CVE ids from the text; no affected products |
| `certcc` | `feeds/certcc.py` | current and previous month summaries, then each new note and its vendor statuses (30 notes per run) | advisory `VU#<id>`: CVE ids, vendor statuses as text (never product ranges) |
| `endoflife_date` | `feeds/lifecycle.py` | `/api/v1/products/full`, pinned to schema 1.x (anything else fails the run) | `lifecycle` record per product release |

Stores: `advisory` records go to `intel.store.ingest` (119.9) through `ecosystem.ingest_sink` (registered only
when no other package registered one). `feeds/lifecycle.py` registers the 119.3 catalog stores:

* **lifecycle**: dates go to a catalog product only on a deterministic mapping, either an administrator's
  identifier (kind "Vendor product id", `endoflife.date:<product>/<release>`) or a deterministic resolver match on
  "<label> <release>" that is release specific (every release word in the product name, and the label alone does
  not resolve to the same product). Administrator edits win: a product with dates from elsewhere is never touched;
  feed-written dates carry `lifecycle_source = "endoflife.date <product>/<release> #<fingerprint>"` and are left
  alone once someone changes them.
* **supersedence**: `PatchSupersedence` rows with origin "feed" are added; existing rows are never changed.

Tests: `threat_exposure/tests/test_ti_feeds_ecosystem.py` (fixture tests with hand-made samples in
`tests/fixtures/ti/b3/`, served by a fake transport through the real 119.4 download path). Nothing is live
tested. Not done: OpenPGP signature and `.sha256` checks of CSAF documents (no new dependency), per-record
licence storage for OSV (no field; the source's licence note covers it), vendor prioritisation by customer
inventory (8.17, needs 119.5), more built-in vendor PSIRT definitions.
## 29. Security newsfeeds, TAXII and non-CVE threats (119.8)

Code: `threat_exposure/feeds/rss.py` (news fetcher, news store, registration, task runner),
`threat_exposure/feeds/taxii.py` (TAXII 2.1 client, STIX mapping, the advisory sink wrapper),
`threat_exposure/intel/threats_noncve.py` (categories, non-CVE threat facts, name merge, news-cluster threats),
`threat_exposure/intel/sanitize.py` (HTML and URL sanitising). No migration: the 119.2 `NewsItem` and `Threat`
tables carry everything. Tests: `threat_exposure/tests/test_ti_news.py` (fixtures in `tests/fixtures/ti/b4/`).

### 29.1 News ingestion

`NewsRssConnector` (one per built-in news source in `sources/builtin.py`, plus `news_rss` for custom sources, kinds
news / custom) makes one conditional GET per run through the 119.4 client (RSS / Atom / XML content types, at most
4 MB) and does not call again inside the feed's `<ttl>` (kept in the checkpoint with the fetch time). RSS 2.0,
RSS 1.0 (RDF) and Atom are parsed with defusedxml (no DTD, entities or external references), at most 200 items.
Per item it keeps metadata only: headline (sanitized text), the feed's excerpt (`description` / Atom `summary`;
`content:encoded` and Atom `content` are never read) as sanitized text of at most 500 characters, publication and
update times (absurd dates left empty), the link (http(s) only, tracking parameters removed), categories, CVE ids
found locally and the threat categories as tags. An item without a headline or an http(s) link is skipped and
counted as failed; a hostile or malformed feed fails the run visibly and keeps the stored rows.

### 29.2 Sanitising (`intel/sanitize.py`)

The input is truncated (256 KB), tokenised with the standard library parser and rebuilt from tokens, so no input
markup passes through. `sanitize_html` keeps a small tag allowlist, links with http(s) targets only (rel
`noopener noreferrer nofollow`), drops every other attribute, removes scripts, styles, frames, forms, objects,
SVG / MathML with their content, and removes images altogether (no tracking pixels or remote resources); unclosed
tags are closed and nesting capped. `to_text` (what news summaries store) strips everything, decodes entities once
and strips again when a feed double-escapes markup. `safe_url` refuses non-http(s), relative, credentialed or
malformed URLs and drops tracking parameters; `canonical_url` is the duplicate-detection form.

### 29.3 News store, deduplication and clustering (`store_news`, the `news` sink)

Unique (source, guid): a replayed or repeated item is unchanged, a changed headline / excerpt / time updates the
row. Every story gets a `cluster_key`: its first CVE (`cve:CVE-…`), else the cluster of a stored story with the
same canonical link, else that of a story from another source in the last 72 hours sharing at least 60 % of its
significant headline words, else its own link hash. Duplicate stories share the key; news feeds no score, so a
story told twice never adds risk (spec 13 / 15.22). A story naming a CVE whose threat exists is linked to it;
news never creates a CVE threat, and `link_pending_news` (registered with `intel.on_material_change`) links
stories of the last 30 days once their CVE threat is created. The sink re-validates every record (URL, headline,
CVE ids). Queries per call are bounded: the batch's existing rows, the CVE threats it names, at most 500 recent
cluster candidates.

### 29.4 Non-CVE threats (`intel/threats_noncve.py`)

`classify` is a deterministic keyword classifier (word boundaries, first matching rule sets the kind among the
`Threat.kind` values; every match adds a tag; industries and regions from fixed lists); no AI. Two writers:

- **News clusters.** A cluster without a CVE that at least two sources report and that `classify` puts in a
  category becomes one `TI-<uuid>` threat (alias `news-cluster:<key>`, no severity: unknown is not low); all its
  stories link to it. One outlet alone never creates a threat.
- **TAXII / STIX.** Records go through `intel.store.ingest` as advisories without a CVE (one advisory store,
  revisions and the 119.9 alias dedup apply); `apply_records` then sets the threat's kind, industries, regions and
  a `name:<normalised>` alias, and merges TI threats with the same name alias into the oldest one
  (`merge.merge_threat`; the duplicate stays with `merged_into`). CVE threats are never touched.

`taxii.ensure_advisory_sink()` wraps whatever `advisory` sink is registered (the plain 119.9 ingest by default, or
the one 119.6 / 119.7 registered) so `apply_records` runs after the store; it is idempotent and also called by the
news task runner. Non-CVE threats affect no customer by themselves: their correlation is 119.10.

### 29.5 TAXII 2.1 client (`TaxiiConnector`, fetcher `taxii`)

An administrator-defined source (kind `taxii`, or `checkpoint.fetcher = taxii`): a collection URL (the client
reads `objects/`) or a static STIX bundle (`….json`), credential in headers (basic / bearer / API key). Paging:
`limit` (1000), `added_after` and the server's `next`; at most 20 pages per run, the cursor kept when the run
stops early; after a complete pass `added_after` is the run start minus one hour (the client does not expose
`X-TAXII-Date-Added-Last`; replays are idempotent). Each page is at most 10 MB; wrong shapes fail the run
visibly. Mapping: `vulnerability` with a CVE reference and reports / indicators naming CVEs → advisories for those
CVEs; campaigns, intrusion sets, threat actors, malware families, reports and named indicators without a CVE →
non-CVE threats (kind from the STIX type and `classify`, industries from `targets` → identity sectors, regions from
`targets` → location); an indicator that `indicates` a threat object on the page is counted on that threat (pattern
types noted, patterns never stored or executed); single malware samples, anonymous indicators and unusable objects
are skipped; revoked objects are withdrawn; TLP:AMBER, AMBER+STRICT and RED (1.0 ids, 2.0 ids and marking names)
are skipped because public intelligence is shared install-wide. Known limit: relationships are read within one
page or bundle.

### 29.6 Scheduling and switches

`jobs.TI_RUNNERS['ti_feeds_news'] = feeds.rss.run_news` runs `sources.runner.run_due(kinds=('news', 'taxii'))`;
idle while the module, "Threat intelligence" or "Security newsfeeds" (`intel_news_enabled`) is off, and every
source stays disabled until an administrator enables it (consent to outbound traffic). No view is added: the
newsfeed page is 119.13, the add-source form 119.6. The optional public-advisory AI summaries are not part of
119.8.
## 30. Import builder: file connectors with field mapping and transforms (119.20)

Administrators bring technology facts from tools Clientst0r has no adapter for: they upload a CSV, XLSX, JSON or XML
export, map its columns to Clientst0r fields with safe predefined transforms, check a dry run, then commit to the
technology inventory. Code: `threat_exposure/connectors/files.py` (readers, staging, writer adapter),
`connectors/mapping.py` (targets, suggestions, validation, customer and asset mapping, dry run),
`connectors/transforms.py` (the fixed transform list), `views_connectors.py` / `urls_connectors.py`,
`templates/threat_exposure/connectors/`. Tables are the 119.2 `ConnectorDefinition` (kind `file` = an import source),
`MappingTemplate`, `ImportRun`, `ImportRowError`; migration `0015_import_builder` only seeds the built-in template
(the spec section 5 example mapping). No new dependency, no outside call.

### 30.1 Reading files safely

| Check | Where |
|---|---|
| Name: `.csv`, `.xlsx`, `.json` or `.xml` only; no executable or macro part (`report.exe.csv`, `.xlsm`) | `files.file_format` |
| Content agrees with the type (`files.upload_rules.check_magic` / `check_declared_type`; a zip or OLE body under a text name is refused) | `files.check_upload` |
| 10 MB per file, 20 000 records, 200 columns, 4 000 characters per value (longer values cut and reported); over a cap the file is refused, never silently truncated | `files.MAX_*` |
| CSV and XLSX through `imports.services.tabular.read_tabular` (one tabular reader; its CSV has no size cap, audit G6, so the cap is applied before) | `files._read_tabular` |
| XLSX: archive members and uncompressed size capped; `vbaProject.bin`, a macro-enabled content type and external links refused; openpyxl reads stored values (`data_only`): a formula is never calculated | `files.check_xlsx_archive` |
| JSON: depth limit checked before parsing, records at a dotted path, nested objects flattened to dotted columns | `files._read_json` |
| XML: `defusedxml` with `forbid_dtd`, `forbid_entities`, `forbid_external`; element count capped; attributes become `@name` columns | `files._read_xml` |

`files.upload_rules.check_file` itself is not used because its name check refuses every `.json` file (the substring
`.js` of the extension matches its dangerous-pattern list); the import path applies the magic and declared-type checks
and its own stricter name check instead. Values stay text: a cell such as `=HYPERLINK(...)` is stored as written and
neutralised by `core.csv_safe` in the error report.

The uploaded bytes are staged sealed with the import staging key (`imports.staging_storage`, AES-GCM, 0600) under
`imports/staging/threat_intel/`; the existing import retention job removes an unreferenced staging file after its
grace period, an upload removes staged files of dry runs older than a day, and a commit removes its file at once.

### 30.2 Mapping (data, never code)

`{"version": 1, "fields": {target: {"source": column, "transforms": [{"op", "args"}]}}, "options": {...}}`. Targets:
customer, source record id, asset hostname, serial number, manufacturer, hardware model, firmware version, operating
system, OS version, OS build, software inventory (list), software publisher / name / version (one row per install),
installed and missing updates, patch status, endpoint protection product / version / state, last seen. Suggestions
come from header aliases (exact, then a word at either end); they are a starting point the administrator confirms.
Transforms (max 8 per field, literal parameters of at most 200 characters): trim, collapse spaces, lower, upper,
replace, remove prefix / suffix, split, join, first, last, list item, value when empty, treat as empty, map values,
keep the first characters, keep only / remove the version, normalize an update id, parse a date. There is no
expression language and no user-written regular expression.

Customers are explicit: one customer for the file, or each distinct value of the customer column mapped by hand to a
customer the importer holds the permission at. An unmapped value is a row error; nothing is inferred. Assets: a row
links to a documented asset of the same customer only when exactly one asset has that host name (name, host name or
its short form) or serial number; otherwise the fact keeps its own label and the dry run counts the ambiguity.

### 30.3 Dry run, commit, history

`mapping.evaluate` runs the whole import without writing: row validation, the record key (record id, else serial,
else host name), duplicates inside the file (first wins), facts per row (hardware, firmware, OS with patch status as
evidence, software with the version recognised at the end of an entry, update ids, protection), per-customer counts,
and how many product facts the catalog identifies (`resolver.resolve_many`, no review-queue write). A file whose hash
was already committed for the same source needs an explicit "import again". The commit re-reads the staged file,
re-validates the mapping and the customers against the importer's current permissions and evaluates again.

Facts are written per customer through the 119.5 single writer (`inventory/writer.apply`) under the writer key
`import.<source key>` with source `import`, confidence 60 and the chosen freshness (default 30 days). The writer is
reached only through `files._inventory_writer` (an adapter over the 119.5 module; on this branch it raises
`InventoryUnavailable` and the run is recorded as failed). Re-importing a source replaces that source's facts for the
customers in the file: changed facts supersede, missing facts are retired and kept as history; customers not in the
file are untouched. A writer failure rolls the commit back and is recorded on the run and the source (redacted).

| Page | URL | Permission |
|---|---|---|
| Sources and history | `/threat-exposure/intel/imports/` | `threat_manage_integrations` at a customer; runs listed only when all their customers are the viewer's; staged dry runs only to their uploader; enable / disable a source needs it for every customer |
| New import | `.../intel/imports/new/` | as above |
| Mapping wizard | `.../intel/imports/<run>/map/` | the uploader |
| Dry run / import result | `.../intel/imports/<run>/` | as the history |
| Error report (CSV, `core.csv_safe`, `audited_export`) | `.../intel/imports/<run>/errors.csv` | as the history |
| Mapping templates (columns and transforms only, never customers; built-in template cannot be deleted) | `.../intel/imports/templates/` | as above; delete own, or for every customer |

All 404 while the module, "Threat intelligence" or "Integration adapters" is off (data kept). Uploads, dry runs,
commits (one entry per customer), failures, templates and source changes are audited (`threat_intel_import_*`).
Budgets: `core.tests.test_page_budgets.ThreatImportBudgetTests`. Tests: `threat_exposure/tests/test_ti_imports.py`.

Remaining: advisory and news targets (inventory only now); scheduled pickup of files (119.21); scanner export formats
(119.23, `connectors/scanners/`).
## 31. Generic REST and webhook connectors (119.21)

119.21 adds the administrator-defined connectors for products without a native adapter (spec sections 5 and 25):
read-only REST pulls and signed inbound webhooks. Both are `ConnectorDefinition` rows (119.2) of kind `rest` or
`webhook`, off by default (`enabled`), and effective only while the module, "Threat intelligence" and "Integration
adapters" are on. Migration `0015_connectors_rest` (schema only): `options` (validated settings), `consecutive_failures`,
`webhook_token_hash`, the webhook counters and the last refusal.

### 31.1 REST pull (`connectors/rest.py`)

`RestConnector` is a 119.4 `FeedConnector` whose source is the connector row (it carries `auth_mode`, the encrypted
`credential` and `checkpoint`), so every request goes through `threat_exposure.http`: SSRF policy per hop
(public addresses only; private hosts only when listed as `IntelHostAllowance`), connect-time IP pinning, bounded
timeouts, retries with backoff, the per-host token bucket, the fixed `Clientst0r/<version>` User-Agent, credentials
in headers only, redacted errors and the test-runner refusal. Every hop, pagination links included, must stay on
`allowed_host` (derived from the endpoint when it is saved; https unless the host is an allowed private host).

| Option | Rule |
|---|---|
| `params` | static query parameters, at most 20; a name that looks like a credential (key, token, secret, password, auth, signature, session) is refused: credentials are sent as a header |
| `records_path`, `cursor_path`, `next_link_path` | fixed JSON path syntax: keys of letters, digits, `_`, `-`, `@`; `[n]` and `[*]`; at most 12 steps; no expressions |
| `pagination` | none, page number, offset / limit, cursor from the response, next-page URL from the response |
| `max_pages` (1-100), `max_records` (1-50 000) | a pull cut short is marked truncated and written incrementally |
| `api_key_header`, `rate_limit_per_minute` | header name for the API key mode (Host, User-Agent and the like refused); token bucket |

A REST sync starts at the first page every run (no cursor carried between runs). The connection test is a POST: one
bounded GET of the first page, nothing stored, 10 per hour per user, audited.

### 31.2 Signed webhooks (`connectors/webhook.py`)

`/threat-exposure/intel/connectors/hooks/<token>/` (CSRF exempt, no session; listed in
`docs/security/authz-public-allowlist.json`). Order of checks: POST only; 404 while switched off or for an unknown,
disabled or non-webhook connector (the 256-bit URL token is stored only as its SHA-256); size cap against the
declared and the read length (`webhook_guard.read_body`, default 1 MB, at most 5 MB); timestamp header
`X-Cst0r-Timestamp` within 300 s, required by default; `X-Cst0r-Signature` = hex HMAC-SHA256 with the connector's
encrypted secret over `"<timestamp>." + body`, compared with `hmac.compare_digest`; rate limit after authentication
(`events.ingest_limits.allow`, 429); replay claim (`webhook_guard.claim`; a repeat is acknowledged, not processed;
released when processing fails so the sender's retry works). The token and the secret are shown once (when created
or rotated, `Cache-Control: no-store`).

Audit trail: each accepted delivery is an `ImportRun` (kind webhook) with the body's SHA-256 and size, counts and a
redacted error; refusals increment `webhook_refused_total` and set `webhook_last_refusal` (time and reason). The
payload is never logged or stored: log lines carry the connector key, size and counts; a row error keeps at most
120 redacted characters of one field.

### 31.3 Scheduling and delivery (`connectors/schedule.py`)

`ti_connectors` (jobs.TI_RUNNERS) runs every enabled REST connector that is due: never run, `schedule_minutes`
elapsed (failures back off: interval × 2^failures, at most 24 h), or a run requested from its page (pages never
call out). A 429 holds it until `checkpoint.rate_limited_until`. A run is claimed with a conditional update of
`last_run_at`. A failed pull writes nothing and keeps the last good data; the connector keeps last run, last
success, last error (redacted) and consecutive failures.

`deliver` maps each record, resolves its customer and asset and writes inventory facts:

- **Mapping** (interface to 119.20): `connectors.mapping.map_record(mapping, record) -> (values, errors)` when the
  import builder is present; until then a fallback copies plain JSON paths (`{"fields": {"product": "app.name"}}`)
  and refuses any other entry. Targets: record_id, customer, hostname, serial, kind, vendor, product, version,
  edition, build, observed_at.
- **Customer**: a customer connector writes only to its customer. An MSP-wide connector uses explicit rules
  (`customer_mapping.values` value → customer id; with `match_names` an exact case-insensitive name or slug, never
  an ambiguous one); unresolved records are skipped with a row error.
- **Asset**: exact case-insensitive host name / asset name or serial number inside that customer only; otherwise the
  host name is the subject label.
- **Inventory** (interface to 119.5): `write_inventory` builds `inventory.writer.Item`s (adapter key
  `connector:<pk>`, source `import`) and calls `writer.apply`. A complete REST pull is a snapshot (facts no longer
  reported are retired, never deleted); a webhook delivery or a truncated pull is incremental: the current facts of
  records it does not mention are carried forward.

Only the `inventory` target is delivered so far; other targets fail the run with a clear message.

### 31.4 Pages and permissions

| Page | URL | Permission |
|---|---|---|
| Connectors (list) | `/threat-exposure/intel/connectors/rest/` | `threat_manage_integrations` at a customer; rows limited to the user's customers, MSP-wide rows only with the permission for every customer |
| Add / one connector (settings, state, runs, row errors; enable, test, rotate) | `.../rest/new/`, `.../rest/<pk>/` | same at the connector's customer (MSP-wide: every customer); otherwise 404 |
| Run at the next scheduler pass | `.../rest/<pk>/run/` | also `threat_run_sync` |

Gate: `access.require_intel_perm(..., switch='integration_adapters_enabled')` (404 off). Every change is an audited
change; credentials and secrets appear only as "[replaced]" / "[removed]". The capability registry links the list
while "Integration adapters" is on.

Known limits (planned): advisory, news and threat targets; existing SIEM and security vendor webhook endpoints as
connector sources; RSS / Atom through the 119.8 parser; `api_access.groups` does not yet classify the receiver path
for API access network rules.
