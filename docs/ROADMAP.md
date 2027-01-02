# Clientst0r — Development Roadmap

**Clientst0r** is a self-hosted platform for managed service providers: PSA (tickets, contracts, billing, quotes),
IT documentation and assets, a password vault, monitoring, a customer portal and integrations. Endpoint management
(RMM) lives in the separate **Rem0te** application; Clientst0r requests and records, Rem0te approves and executes.

[Overview](#overview) · [Current priorities](#current-priorities) · [Active development](#now) ·
[Next priorities](#next) · [Feature matrix](#feature-matrix) · [Blockers & dependencies](#blockers) ·
[Completed features](#completed) · [Future roadmap](#later) · [Technical details](#technical-details) ·
[Release history](#release-history) · [Related planning documents](#related-documents) ·
[How to update this roadmap](#maintaining)

<a id="overview"></a>

## Overview

### Progress

<!-- generated:progress -->

| Indicator | Current scope | |
|---|---|---|
| **Development completion** | **92.5%** | 1385 complete, 50 substantial, 23 partial, 0 early, 92 not started (credit 100/75/50/25/0) |
| **Testing & validation** | **93.5%** | 1450 of 1550 features with test evidence; 7 implemented features awaiting tests |
| **Production readiness** | **69.1%** | 1071 of 1550 features implemented, tested and without a known gap |

1550 current features counted; 125 future and 5 withdrawn features are excluded (1680 in the inventory). Development completion, testing and readiness are separate measures, never combined. Method: [Development status](DEVELOPMENT_STATUS.md).

| Area | Features | Development | Testing | Readiness |
|---|---:|---:|---:|---:|
| PSA | 162 | 98.3% | 96.9% | 84.0% |
| Ticketing | 130 | 92.3% | 94.6% | 81.5% |
| Billing | 140 | 81.6% | 82.1% | 62.9% |
| CRM | 23 | 91.3% | 100.0% | 52.2% |
| Documentation | 197 | 98.4% | 99.0% | 82.2% |
| Security | 520 | 93.3% | 94.8% | 62.1% |
| Integrations | 187 | 76.3% | 79.7% | 39.0% |
| Reporting | 40 | 100.0% | 100.0% | 100.0% |
| Usability | 200 | 97.3% | 97.5% | 67.0% |

<!-- /generated:progress -->

### Phases

<!-- generated:counts -->

| | |
|---|---|
| Latest release | ![Latest release](https://img.shields.io/github/v/release/agit8or1/clientst0r?label=release) — see the [changelog](../CHANGELOG.md) |
| Last roadmap audit | 2026-11-20 |
| Active stage | Stage 1 — core completion (P0) |
| Phases | **124** in total |
| Phases complete (records) | **45.2%** — 56 of 124 phases ([how this is counted](#maintaining)) |
| ✅ Complete | 58 (of which 2 marked for verification) |
| 🟢 Operational | 0 |
| 🔵 In progress | 44 |
| 🟡 Partial | 8 |
| ⬜ Planned | 13 |
| 🔴 Blocked | 0 (plus blocked items inside other phases — see [Blockers](#blockers)) |
| ⏸️ Deferred | 1 |

<!-- /generated:counts -->

**Strategy — finish Clientst0r first.** Rem0te receives only compatibility, integration and critical security
work until the [Clientst0r completion checklist](#before-rem0te) is met; its larger backlog is kept in the
[Rem0te feature expansion roadmap](plans/platform-program/REM0TE_FEATURE_EXPANSION_ROADMAP.md).

**Status legend:** ✅ Complete · 🔵 In progress · 🟡 Partial (some parts work; what is missing is named) ·
⬜ Planned · 🔴 Blocked (waiting on a decision or another product) · ⏸️ Deferred. A ✅ phase means the whole phase is
done; finished items inside open phases are marked *(shipped vX)* in that phase's details.

<a id="current-priorities"></a>

## Current priorities

The P0 sequence, in order:

1. Audit-log integrity and playbook approval security — [94.1](#phase-94), [51.20](#phase-51)
2. Ticket Time & Charges and the prepaid-hour ledger — [Phase 101](#phase-101)
3. Ready for Billing and invoice correctness — [Phase 102](#phase-102)
4. Quote-to-contract and quote-to-invoice — [70.1, 70.2](#phase-70)
5. Remaining PSA/RMM integration work — [63.11–63.17](#phase-63)
6. Ticket automation and workflow safety — [Phase 91](#phase-91)

Then, in this order: backup management (P1, [Phase 74](#phase-74)), device management (P2,
[Phase 106](#phase-106)), then CRM and discovery, reporting, customer portal, advanced integrations and optional AI
(P3).

| Priority | Meaning |
|---|---|
| **P0 — Critical** | Core completion, financial correctness or critical security |
| **P1 — High** | Important next-stage capabilities |
| **P2 — Medium** | Planned platform expansion |
| **P3 — Future** | Enhancements and advanced integrations |
| **P4 — Deferred / exploratory** | Needs a later decision |

A priority marked `*` is taken from the [stage table](#later) because the phase header carries none.

<details>
<summary>Priority notes for review</summary>

- Phases 52, 91 and 111 are in Stage 1 (P0) but their headers say P1. Both are kept as written; the header value is shown.
- Billing prerequisites 68, 69, 92 and 93 carry no priority of their own although P0 Phases 101 and 102 depend on
  them; the dependency is shown in each row.
- Open phases with no priority and no stage:

<!-- generated:unprioritized -->

- 8 — [Native mobile apps (iOS + Android) with GPS auto-time + Timeclock](#phase-8) (🔵 In progress)
- 9 — [Security alert ingestion: EDR / AV / Firewall on the dashboard](#phase-9) (🟡 Partial)
- 14 — [Visual Workflow Automation Engine](#phase-14) (🟡 Partial)
- 21 — [Advanced Mobile Technician Workflows](#phase-21) (🟡 Partial)
- 23 — [Security Event & Incident Workflows](#phase-23) (🟡 Partial)
- 33 — [Network Discovery & Auto Documentation](#phase-33) (🟡 Partial)
- 56 — [Ticket AI Assist and RMM handoff](#phase-56) (🔵 In progress)
- 57 — [Technician security levels and abuse prevention](#phase-57) (🔵 In progress)
- 59 — [Verified installs and upgrades](#phase-59) (🔵 In progress)
- 62 — [Pluggable document editors](#phase-62) (🔵 In progress)
- 65 — [Contract documents and digital signing](#phase-65) (🔵 In progress)
- 68 — [Commercial price book and service plans](#phase-68) (🔵 In progress)
- 69 — [Labor rate cards and cost rates](#phase-69) (🔵 In progress)
- 71 — [Accounting sync completion](#phase-71) (🔵 In progress)
- 72 — [Payment processing and sales tax](#phase-72) (🔵 In progress)
- 73 — [Procurement, distributors, licensing and warranty lifecycle](#phase-73) (🔵 In progress)
- 79 — [Agit8or Connect: secure application-to-application integration](#phase-79) (🔵 In progress)
- 80 — [Agit8or Identity: single sign-on for people](#phase-80) (🔵 In progress)
- 81 — [API access control and network restrictions](#phase-81) (🟡 Partial)
- 82 — [Shared operational event and alert foundation](#phase-82) (🔵 In progress)
- 92 — [Verified usage and recurring billing](#phase-92) (🟡 Partial)
- 93 — [Business-hours SLA calendars](#phase-93) (🔵 In progress)
- 95 — [PSA migration importers](#phase-95) (🔵 In progress)

<!-- /generated:unprioritized -->

</details>

<a id="now"></a>

## Active development — NOW

Work being implemented now or approved as the next P0 task.

<!-- generated:now -->

| # | Phase | Priority | Status | Next step | Depends on |
|---|---|---|---|---|---|
| 1 | 51 — [Reliability and customer-boundary hardening](#phase-51) | P0\* | 🔵 In progress | Verify per-customer Microsoft 365 locations and multi-customer RMM pairing against a real tenant and RMM | — |
| 2 | 113 — [One consistent interface, shared design system and standalone guarantees](#phase-113) | P1 | 🔵 In progress | 113.10 customer deep links once contract proposals CX-1–CX-3 are agreed | 67 |
| 3 | 92 — [Verified usage and recurring billing](#phase-92) | — | 🟡 Partial | 92.1 recurring charge generation | 70; Rem0te counts (92.4) |
| 4 | 93 — [Business-hours SLA calendars](#phase-93) | — | 🔵 In progress | Close the phase once 93.8 is released | — |
| 5 | 99 — [Phone system integration and call-to-ticket](#phase-99) | P2 | 🔵 In progress | 99.13 live provider verification, then 99.2 Asterisk bridge and 99.12 role keys | 64, 81, 82 |
| 6 | 115 — [Clientst0r Service Intelligence](#phase-115) | P2 | 🔵 In progress | 115.16 phone-layout acceptance by field technicians | 52, 56, 63, 114 |
| 7 | 116 — [Customer 360 IT intelligence profile](#phase-116) | P2 | 🔵 In progress | owner checks: 116.13 site sheet on a phone, 116.26 corrections queue choice, 116.30 live-model trial | 53, 74, 78, 93, 115 |
| 8 | 117 — [Security remediation and hardening (audit 2026-12-10)](#phase-117) | P0 | 🔵 In progress | 117.1 explicit grants | 51, 53 |
| 9 | 118 — [Threat & Exposure Assessment](#phase-118) | P1 | 🔵 In progress | 118.2 data model, permissions and switches; 118.3 scoring engine | 116, 117 |
| 10 | 154 — [License management and revenue assurance](#phase-154) | P1 | 🔵 In progress | 154.1 separate license records and 154.14 period reconciliation (in development, not released) | 73, 92, 102 |
| 11 | 157 — [Security transparency and installation health](#phase-157) | P1 | 🔵 In progress | 157.13 and 157.15 with a real Snyk account; 157.14 with a hosted database | 117, 151 |
| 12 | 158 — [Cryptographic security and post-quantum readiness](#phase-158) | P1 | 🔵 In progress | trial of the beta with a first customer, then real mail, AI and official sources (158.6, 158.19, 158.21) | 118, 157 |

<!-- /generated:now -->

<a id="next"></a>

## Next priorities — NEXT

Approved, in priority order, not started (or started only in parts already listed above).

<!-- generated:next -->

| # | Phase | Priority | Status | Next step | Depends on |
|---|---|---|---|---|---|
| 1 | 102 — [Ready for Billing queue and invoice integrity](#phase-102) | P0 | 🔵 In progress | — | 15, 36, 75, 92, 101 |
| 2 | 70 — [Contracts, recurring billing and quote conversion](#phase-70) | P0 | 🔵 In progress | 70.1 hours, rates and SLA with 70.4 contract line items | 65, 68, 69 |
| 3 | 63 — [RMM integration and technician workspace](#phase-63) | P0 | 🔵 In progress | 63.11–63.16, 63.19 and 63.25 as Rem0te ships each item; 63.24 with provider sandbox tenants | 52, 56, 57; Rem0te contract |
| 4 | 91 — [Workflow automation safety](#phase-91) | P1 | 🔵 In progress | 91.10 builder controls for wait conditions; browser check of the waiting-steps timeline | 14 |
| 5 | 74 — [Backup monitoring, backup management and endpoint health](#phase-74) | P1 | 🔵 In progress | 74.13 opt-in provider actions; 74.7 when the St0r API lands | 63, 82; St0r API (74.7) |
| 6 | 106 — [Device management (MDM) integrations](#phase-106) | P2 | 🔵 In progress | 106.4 approved device actions, lock and retire first; sandbox-tenant verification per provider | 64, 74.9, 82, 92 |
| 7 | 79 — [Agit8or Connect: secure application-to-application integration](#phase-79) | — | 🔵 In progress | 79.29 needs an owner-approved public harness release | Rem0te contract |
| 8 | 95 — [PSA migration importers](#phase-95) | — | 🔵 In progress | 95.2 run the ITFlow importer against a real ITFlow installation | 61, 94.3 |
| 9 | 107 — [Documentation search, attachments, sharing and asset history](#phase-107) | P3 | 🟡 Partial | 107.4 retire duplicate graphs; 107.5-107.7 follow-ups | 16, 53 |
| 10 | 119 — [Threat intelligence, vulnerability management and customer impact](#phase-119) | P1 | 🔵 In progress | 119.3 catalog, 119.4 capability registry and safe client, 119.9 advisory processing (stage A2) | 118, 117 |
| 11 | 155 — [Cloud administration for Microsoft 365 and Google Workspace](#phase-155) | P1 | ⬜ Planned | 155.1 to 155.5: cloud area, capability matrix, connection checks and the shared approval path | 109, 111, 116, 154 |
| 12 | 156 — [Clientst0r Cloud Security Engine](#phase-156) | P1 | ⬜ Planned | 156.1 one-time source review with provenance and licenses | 109, 118, 155 |

<!-- /generated:next -->

<a id="feature-matrix"></a>

## Feature matrix

Every phase appears once, under one workstream. Workstreams are presentation groups; stages and phase numbers are
unchanged. Click a feature for its details.

<!-- generated:matrix -->

### A. Core PSA & Ticketing

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 8 | [Native mobile apps (iOS + Android) with GPS auto-time + Timeclock](#phase-8) | — | 🔵 In progress | — | On-device check of the mobile write flows (8.17) and app tests |
| 14 | [Visual Workflow Automation Engine](#phase-14) | — | 🟡 Partial | — | Multi-stage approval chains on the approval step |
| 21 | [Advanced Mobile Technician Workflows](#phase-21) | — | 🟡 Partial | — | device acceptance of the offline pages, queued replies, offline photos and field tools on a phone |
| 91 | [Workflow automation safety](#phase-91) | P1 | 🔵 In progress | 14 | 91.10 builder controls for wait conditions; browser check of the waiting-steps timeline |
| 93 | [Business-hours SLA calendars](#phase-93) | — | 🔵 In progress | — | Close the phase once 93.8 is released |
| 115 | [Clientst0r Service Intelligence](#phase-115) | P2 | 🔵 In progress | 52, 56, 63, 114 | 115.16 phone-layout acceptance by field technicians |

<details markdown="1">
<summary>14 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 2 | [Resource management foundation](#phase-2) | ✅ Complete | — | — |
| 6 | [ITIL maturity](#phase-6) | ✅ Complete | — | — |
| 10 | [Advanced Email-to-Ticket Engine](#phase-10) | ✅ Complete | — | — |
| 11 | [Advanced Dispatch & Technician Scheduling](#phase-11) | ✅ Complete | — | Geo-aware routing and travel time deferred (needs Phase 8 GPS data) |
| 20 | [Approval & Change Management Workflows](#phase-20) | ✅ Complete | v3.17.277 | — |
| 25 | [Mature Timesheet Approval Workflows](#phase-25) | ✅ Complete | — | — |
| 35 | [Advanced Project Management](#phase-35) | ✅ Complete | — | — |
| 38 | [Client Onboarding / Offboarding Runbooks](#phase-38) | ✅ Complete | — | — |
| 46 | [Job Kit: tools and materials on a ticket](#phase-46) | ✅ Complete | v3.17.533 | — |
| 47 | [Public scheduler wallboard](#phase-47) | ✅ Complete | v3.17.533 | — |
| 48 | [Task warning windows](#phase-48) | ✅ Complete | v3.17.535 | — |
| 52 | [Technician workspace](#phase-52) | ✅ Complete | v3.17.812 | — |
| 60 | [Optional ticket routing](#phase-60) | ✅ Complete | v3.17.664 | — |
| 114 | [Dispatch console](#phase-114) | ✅ Complete — verify | v3.17.837 | — |

</details>

### B. Billing & Financial Management

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 65 | [Contract documents and digital signing](#phase-65) | — | 🔵 In progress | 15, 64 | 65.10 reviewed legal wording |
| 68 | [Commercial price book and service plans](#phase-68) | — | 🔵 In progress | 15 | 68.1 staff screens; 68.2 plans on contracts; 68.3 item picker |
| 69 | [Labor rate cards and cost rates](#phase-69) | — | 🔵 In progress | 2, 68 | 69.1–69.3 rates used by invoicing (with 101.4) |
| 70 | [Contracts, recurring billing and quote conversion](#phase-70) | P0 | 🔵 In progress | 65, 68, 69 | 70.1 hours, rates and SLA with 70.4 contract line items |
| 71 | [Accounting sync completion](#phase-71) | — | 🔵 In progress | 44 | 71.11 sandbox verification; 71.9 other providers |
| 72 | [Payment processing and sales tax](#phase-72) | — | 🔵 In progress | 71 | Provider verification; payment posting to accounting |
| 92 | [Verified usage and recurring billing](#phase-92) | — | 🟡 Partial | 70; Rem0te counts (92.4) | 92.1 recurring charge generation |
| 102 | [Ready for Billing queue and invoice integrity](#phase-102) | P0 | 🔵 In progress | 15, 36, 75, 92, 101 | — |
| 104 | [Customer approvals, deposits, change orders and portal billing](#phase-104) | P1 | 🔵 In progress | 72, 101, 103 | 104.1 out-of-scope approval |
| 154 | [License management and revenue assurance](#phase-154) | P1 | 🔵 In progress | 73, 92, 102 | 154.1 separate license records and 154.14 period reconciliation (in development, not released) |

<details markdown="1">
<summary>6 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 1 | [Contract / agreement engine deepening](#phase-1) | ✅ Complete | — | Reopened by the 2026-11-30 code audit; 1.5 proration at contract end shipped v3.17.829 and 1.3 per-cycle rollover v3.17.885 (details in ROADMAP_HISTORY.md) |
| 15 | [Recurring Billing & Contract Management](#phase-15) | ✅ Complete | v3.17.299 | — |
| 27 | [Advanced Accounting Reconciliation](#phase-27) | ✅ Complete | v3.17.281 | — |
| 36 | [Agreement Reconciliation & Pre-Invoice Approval](#phase-36) | ✅ Complete | — | Reopened by the 2026-11-30 code audit; 36.3 pattern alerts, 36.4 agreement P&L and 36.6 leakage expansion shipped v3.17.885 (details in ROADMAP_HISTORY.md) |
| 44 | [Full Two-Way Accounting Sync](#phase-44) | ✅ Complete | v3.17.531 | — |
| 101 | [Ticket Time & Charges and prepaid-hour ledger](#phase-101) | ✅ Complete | v3.17.751 | — |

</details>

### C. Asset Management & Documentation

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 33 | [Network Discovery & Auto Documentation](#phase-33) | — | 🟡 Partial | 32, 16 | 108.6 map integration-synced neighbour data |
| 62 | [Pluggable document editors](#phase-62) | — | 🔵 In progress | documents | 62.5 Google Docs connector |
| 73 | [Procurement, distributors, licensing and warranty lifecycle](#phase-73) | — | 🔵 In progress | 4, 13, 68 | 73.3 live distributor verification; 73.8, 73.9 |
| 95 | [PSA migration importers](#phase-95) | — | 🔵 In progress | 61, 94.3 | 95.2 run the ITFlow importer against a real ITFlow installation |
| 107 | [Documentation search, attachments, sharing and asset history](#phase-107) | P3 | 🟡 Partial | 16, 53 | 107.4 retire duplicate graphs; 107.5-107.7 follow-ups |
| 108 | [Discovery scope approval and suggested-device staging](#phase-108) | P3 | ⬜ Planned | 32, 33 | 108.1 approved scan ranges |
| 116 | [Customer 360 IT intelligence profile](#phase-116) | P2 | 🔵 In progress | 53, 74, 78, 93, 115 | owner checks: 116.13 site sheet on a phone, 116.26 corrections queue choice, 116.30 live-model trial |

<details markdown="1">
<summary>11 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 4 | [Procurement workflow](#phase-4) | ✅ Complete | — | — |
| 13 | [Procurement & Lifecycle Management](#phase-13) | ✅ Complete | v3.17.272 | — |
| 16 | [Documentation Relationship Mapping](#phase-16) | ✅ Complete | v3.17.303 | — |
| 17 | [Advanced Asset Intelligence](#phase-17) | ✅ Complete | v3.17.310 | — |
| 18 | [Multi-Location Client Hierarchy](#phase-18) | ✅ Complete | v3.17.283 | — |
| 22 | [Knowledge Base & SOP Management](#phase-22) | ✅ Complete | — | — |
| 32 | [Remote Network Discovery Import](#phase-32) | ✅ Complete | — | — |
| 34 | [Network Configuration Backup](#phase-34) | ✅ Complete | — | — |
| 53 | [Documentation readiness and lifecycle](#phase-53) | ✅ Complete | v3.17.656 | — |
| 55 | [Hardware catalog and visual inventory](#phase-55) | ✅ Complete | v3.17.630 | — |
| 61 | [One-customer migration rehearsals (IT Glue, Hudu)](#phase-61) | ✅ Complete | v3.17.664 | — |

</details>

### D. RMM & Platform Integrations

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 9 | [Security alert ingestion: EDR / AV / Firewall on the dashboard](#phase-9) | — | 🟡 Partial | — | Real vendor API connectors (Phase 84); today every vendor is webhook-only |
| 23 | [Security Event & Incident Workflows](#phase-23) | — | 🟡 Partial | — | Approval-driven security automation (Phase 86); playbooks run only after approval since v3.17.737 |
| 56 | [Ticket AI Assist and RMM handoff](#phase-56) | — | 🔵 In progress | 57; Rem0te ticket-rmm-v1 | Remaining Rem0te-side items move with 63.11–63.16 |
| 63 | [RMM integration and technician workspace](#phase-63) | P0 | 🔵 In progress | 52, 56, 57; Rem0te contract | 63.11–63.16, 63.19 and 63.25 as Rem0te ships each item; 63.24 with provider sandbox tenants |
| 74 | [Backup monitoring, backup management and endpoint health](#phase-74) | P1 | 🔵 In progress | 63, 82; St0r API (74.7) | 74.13 opt-in provider actions; 74.7 when the St0r API lands |
| 79 | [Agit8or Connect: secure application-to-application integration](#phase-79) | — | 🔵 In progress | Rem0te contract | 79.29 needs an owner-approved public harness release |
| 82 | [Shared operational event and alert foundation](#phase-82) | — | 🔵 In progress | 81 | 82.13 health reports over Connect; 82.3 per-connection rate limits; 82.14 vendor probes and history with the Phase 84 connectors |
| 84 | [Security connector framework and vendor integrations](#phase-84) | P3\* | ⬜ Planned | 81, 82 | 84.1 connector SDK; vendor batches |
| 85 | [Operations Center, alert triage and correlation](#phase-85) | P3\* | ⬜ Planned | 82, 84 | 85.1 Operations Center |
| 86 | [SOAR Lite: approval-driven security automation](#phase-86) | P3\* | ⬜ Planned | 85, 51.20; Rem0te contract | 86.1 builder on the Phase 91 engine |
| 87 | [Alert routing, on-call and escalation](#phase-87) | P3\* | ⬜ Planned | 82, 85 | 87.1 notification routing |
| 88 | [Service dependency and impact mapping](#phase-88) | P3\* | 🔵 In progress | 16, 82 | 88.1 provenance of inferred links |
| 106 | [Device management (MDM) integrations](#phase-106) | P2 | 🔵 In progress | 64, 74.9, 82, 92 | 106.4 approved device actions, lock and retire first; sandbox-tenant verification per provider |
| 109 | [Microsoft 365 administration](#phase-109) | P3 | 🔵 In progress | 64, 82 | Live verification of 109.1 to 109.3 against an authorized test tenant; 109.5 scheduled refresh and approved baseline |
| 155 | [Cloud administration for Microsoft 365 and Google Workspace](#phase-155) | P1 | ⬜ Planned | 109, 111, 116, 154 | 155.1 to 155.5: cloud area, capability matrix, connection checks and the shared approval path |

<details markdown="1">
<summary>1 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 7 | [Outsourcing, integrations, polish](#phase-7) | ✅ Complete | — | — |

</details>

### E. Sales & CRM

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 97 | [Prospect IT assessment and CRM enhancements](#phase-97) | P1 | ⬜ Planned | 5, 64, 75.3 | 97.1 assessment templates |
| 98 | [Service estimator and forecast accuracy](#phase-98) | P1 | ⬜ Planned | 97, 68–70, 75, 76, 92 | 98.1 estimation models |
| 103 | [Quote builder, options and price-book selection](#phase-103) | P1 | 🔵 In progress | 65, 68, 70 | 103.1 price book in the editors; 103.4 quantity limits; 103.6 discount thresholds |
| 105 | [Market pricing research and AI proposals](#phase-105) | P3 | ⬜ Planned | 76, 97, 98, 103, 56 | 105.1 research provider |

<details markdown="1">
<summary>2 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 5 | [CRM / sales pipeline](#phase-5) | ✅ Complete — verify | — | 5.3 IMAP lead poller was stubbed and deferred to a 5.4 follow-up; confirm whether it now works |
| 76 | [Profitability and pricing advisor](#phase-76) | ✅ Complete | v3.17.696 | — |

</details>

### F. Security & Administration

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 51 | [Reliability and customer-boundary hardening](#phase-51) | P0\* | 🔵 In progress | — | Verify per-customer Microsoft 365 locations and multi-customer RMM pairing against a real tenant and RMM |
| 57 | [Technician security levels and abuse prevention](#phase-57) | — | 🔵 In progress | — | Confirm remaining items against 64 roles |
| 80 | [Agit8or Identity: single sign-on for people](#phase-80) | — | 🔵 In progress | Keycloak | 80.4 Keycloak deployment; 80.5; 80.6 |
| 81 | [API access control and network restrictions](#phase-81) | — | 🟡 Partial | — | 81.4 per-key concurrency limits |
| 117 | [Security remediation and hardening (audit 2026-12-10)](#phase-117) | P0 | 🔵 In progress | 51, 53 | 117.1 explicit grants |
| 118 | [Threat & Exposure Assessment](#phase-118) | P1 | 🔵 In progress | 116, 117 | 118.2 data model, permissions and switches; 118.3 scoring engine |
| 151 | [Vault security hardening and host-proof encryption](#phase-151) | P0 | 🔵 In progress | 111, 117 | 151.25 mobile app refusal guidance; 151.18 backup restore test and finalize; 151.23 MySQL and hardware-key tests |
| 119 | [Threat intelligence, vulnerability management and customer impact](#phase-119) | P1 | 🔵 In progress | 118, 117 | 119.3 catalog, 119.4 capability registry and safe client, 119.9 advisory processing (stage A2) |
| 156 | [Clientst0r Cloud Security Engine](#phase-156) | P1 | ⬜ Planned | 109, 118, 155 | 156.1 one-time source review with provenance and licenses |
| 157 | [Security transparency and installation health](#phase-157) | P1 | 🔵 In progress | 117, 151 | 157.13 and 157.15 with a real Snyk account; 157.14 with a hosted database |
| 158 | [Cryptographic security and post-quantum readiness](#phase-158) | P1 | 🔵 In progress | 118, 157 | trial of the beta with a first customer, then real mail, AI and official sources (158.6, 158.19, 158.21) |

<details markdown="1">
<summary>10 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 28 | [Browser Extension + Offline Vault Access](#phase-28) | ✅ Complete | v3.17.331 | Server-side API shipped; the browser extension binary is out of scope |
| 31 | [Vault GeoIP / IP / Time Access Rules](#phase-31) | ✅ Complete | v3.17.163 | — |
| 37 | [Vault Approval & Break-Glass Workflow](#phase-37) | ✅ Complete | — | — |
| 39 | [Compliance Evidence Packs](#phase-39) | ✅ Complete | — | — |
| 41 | [Compliance Frameworks & Recertification](#phase-41) | ✅ Complete | v3.17.444 | — |
| 43 | [Multi-Organization REST API Access](#phase-43) | ✅ Complete | v3.17.496 | — |
| 49 | [Interface consistency and tenant-boundary hardening](#phase-49) | ✅ Complete | — | — |
| 64 | [Roles, permission groups and access settings](#phase-64) | ✅ Complete | — | 64.1–64.8 shipped; portal_contract_review and vault_export are reserved flags (no feature to guard yet) |
| 94 | [Evidence integrity and routine backups](#phase-94) | ✅ Complete | v3.17.807 | — |
| 111 | [Identity lifecycle and access reviews](#phase-111) | ✅ Complete | — | 111.1 passkeys await a real browser and authenticator (readiness gap); 111.5 live OIDC sign-in verified 2026-12-09 |

</details>

### G. Customer Portal & Communications

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 77 | [Customer command center portal](#phase-77) | P3\* | ⬜ Planned | 72, 73, 74 | 77.1 unified customer dashboard |
| 99 | [Phone system integration and call-to-ticket](#phase-99) | P2 | 🔵 In progress | 64, 81, 82 | 99.13 live provider verification, then 99.2 Asterisk bridge and 99.12 role keys |
| 100 | [Optional simple PBX appliance](#phase-100) | P4 | ⏸️ Deferred | 99 | Go/no-go review after Phase 99 ships |

<details markdown="1">
<summary>4 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 12 | [Customer Communication Workflows](#phase-12) | ✅ Complete | — | — |
| 40 | [Public / Client-Facing Status Page](#phase-40) | ✅ Complete | — | — |
| 54 | [Guided customer service requests](#phase-54) | ✅ Complete | v3.17.669 | — |
| 66 | [Client pulse checks](#phase-66) | ✅ Complete | v3.17.808 | — |

</details>

### H. Reporting, Analytics & Optional AI

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 75 | [Profitability analytics, customer commercial portal, onboarding wizard and executive dashboard](#phase-75) | P3\* | 🔵 In progress | 68–74 | 75.2 customer commercial portal; 75.5 permissions |
| 83 | [NOC/SOC wallboards and secure display pairing](#phase-83) | P3\* | 🔵 In progress | 82 | 83.1 presentation mode |
| 89 | [Security posture scorecards and customer service reviews](#phase-89) | P3\* | ⬜ Planned | 78, 82, 84 | 89.1 posture scorecard |
| 90 | [AI Operations Analyst](#phase-90) | P3\* | ⬜ Planned | 85, 56 | 90.1 alert analysis |
| 110 | [Service-delivery reporting and one set of definitions](#phase-110) | P3 | 🔵 In progress | 3, 75, 102 | 110.1 one calculation layer |

<details markdown="1">
<summary>4 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 3 | [Financial reporting + BI](#phase-3) | ✅ Complete | — | — |
| 19 | [Advanced Reporting & Analytics](#phase-19) | ✅ Complete | v3.17.326 | — |
| 26 | [Custom Report Writer + Saved Queries](#phase-26) | ✅ Complete | — | JSON and Excel export deferred; auto-chart status to confirm |
| 78 | [Customer health score](#phase-78) | ✅ Complete | v3.17.814 | — |

</details>

### I. Deployment, Updates & Reliability

| ID | Feature / deliverable | Priority | Status | Dependencies | Next action |
|---|---|---|---|---|---|
| 59 | [Verified installs and upgrades](#phase-59) | — | 🔵 In progress | updater, root helper | 59.7 LTS channel |
| 96 | [First-install setup wizard and interactive onboarding](#phase-96) | P0 | 🔵 In progress | 59, 64, 67 | 96.5 sample data |
| 113 | [One consistent interface, shared design system and standalone guarantees](#phase-113) | P1 | 🔵 In progress | 67 | 113.10 customer deep links once contract proposals CX-1–CX-3 are agreed |
| 152 | [Operations dashboard redesign](#phase-152) | P1 | 🔵 In progress | 67 | — |
| 153 | [Platform optimization, performance and maintainability](#phase-153) | P1 | 🔵 In progress | 117, 152 | 153.13 query review; 153.71 large modules |

<details markdown="1">
<summary>6 completed phases</summary>

| ID | Feature | Status | Released | Note |
|---|---|---|---|---|
| 42 | [First-class Docker / containerized deployment](#phase-42) | ✅ Complete | v3.17.490 | — |
| 45 | [System-wide Appearance Controls](#phase-45) | ✅ Complete | v3.17.527 | — |
| 50 | ["Help Us Grow" call to action](#phase-50) | ✅ Complete | v3.17.586 | — |
| 58 | [Condensed navigation](#phase-58) | ✅ Complete | v3.17.647 | — |
| 67 | [Interface, navigation and dashboard redesign](#phase-67) | ✅ Complete | — | — |
| 112 | [Complete user documentation with annotated screenshots](#phase-112) | ✅ Complete | v3.17.798 | — |

</details>

<!-- /generated:matrix -->

<a id="blockers"></a>

## Blockers & dependencies

Only blockers that stop current or next work are listed; ordinary prerequisites are in the matrix.

<!-- generated:blockers -->

| Phase | Blocker | Depends on | Decision / action needed | State |
|---|---|---|---|---|
| 59 — [Verified installs and upgrades](#phase-59) | LTS channel needs a published support policy | updater, root helper | Owner publishes a support policy | 🔵 In progress |
| 63 — [RMM integration and technician workspace](#phase-63) | 63.11–63.16 need Rem0te contract items (P2/P3, R13, P10, P6, R7/P5, P7, R2) | 52, 56, 57; Rem0te contract | Rem0te ships the items; two-application tests pass | 🔵 In progress |
| 65 — [Contract documents and digital signing](#phase-65) | Starter contract wording is sample text | 15, 64 | Legal review of the wording | 🔵 In progress |
| 71 — [Accounting sync completion](#phase-71) | Provider capabilities verified only against mocks | 44 | QuickBooks Online and Xero sandbox accounts | 🔵 In progress |
| 72 — [Payment processing and sales tax](#phase-72) | Payment providers verified only against mocks | 71 | Payment provider sandbox accounts | 🔵 In progress |
| 74 — [Backup monitoring, backup management and endpoint health](#phase-74) | 74.7 needs St0r’s integration API (in development, St0r PR #54) | 63, 82; St0r API (74.7) | St0r ships /api/v1 with scoped tokens | 🔵 In progress |
| 79 — [Agit8or Connect: secure application-to-application integration](#phase-79) | 79.6 is Rem0te work; 79.7 would duplicate Phase 63 over a second channel | Rem0te contract | Decision on one Rem0te channel; Rem0te Stage 8 | 🔵 In progress |
| 80 — [Agit8or Identity: single sign-on for people](#phase-80) | 80.4 Keycloak deployment requires approval | Keycloak | Owner approves a Keycloak deployment | 🔵 In progress |
| 100 — [Optional simple PBX appliance](#phase-100) | Exploratory; not built until Phase 99 is proven | 99 | Go decision against the recorded criteria | ⏸️ Deferred |
| 106 — [Device management (MDM) integrations](#phase-106) | Mosyle has no official API documentation found | 64, 74.9, 82, 92 | Obtain official Mosyle API documentation (other providers unaffected) | 🔵 In progress |
| 108 — [Discovery scope approval and suggested-device staging](#phase-108) | 108.4 SNMP/LLDP/CDP collection | 32, 33 | Owner decision (previously declined) | ⬜ Planned |

<!-- /generated:blockers -->

**Cross-product dependencies**

| Product | What Clientst0r needs | Where it is tracked |
|---|---|---|
| Rem0te | Contract items P2/P3, R13, P10, P6, R7/P5, P7, R2 for 63.11–63.16; per-endpoint capability flags for 63.18; signed counts for 92.4 | [Rem0te backlog](plans/platform-program/REM0TE_FEATURE_EXPANSION_ROADMAP.md) Priority 9; coordination file |
| St0r | Versioned `/api/v1` with scoped tokens (in development) for 74.7 | St0r PR #54 (`docs/ROADMAP.md` in St0r) |
| Comet Backup | Read-only administrator account; separate account for actions | [Comet API notes](plans/backup-integrations/COMET_API_NOTES.md) |
| MDM providers | Per-provider credentials and consent; Mosyle documentation | [MDM specification](plans/mdm/README.md) |
| Accounting and payment providers | Sandbox accounts for verification (71.11, 72) | Phases 71, 72 |

<a id="completed"></a>

## Completed features

Each workstream in the [feature matrix](#feature-matrix) lists its completed phases in a collapsed table. The full
original descriptions, sub-items and release versions of completed phases are in
[ROADMAP_HISTORY.md](ROADMAP_HISTORY.md); release notes are in the [changelog](../CHANGELOG.md).

<a id="verify"></a>

**Statuses to verify** — completed phases whose wording and the code may disagree:

<!-- generated:verify -->

| Phase | What to verify |
|---|---|
| 5 — [CRM / sales pipeline](#phase-5) | 5.3 IMAP lead poller was stubbed and deferred to a 5.4 follow-up; confirm whether it now works |
| 57 — [Technician security levels and abuse prevention](#phase-57) | Confirm remaining items against 64 roles |
| 114 — [Dispatch console](#phase-114) | dispatchers using it on live data (114.1, 114.3, 114.8) |

<!-- /generated:verify -->

<a id="later"></a>

## Future roadmap — LATER

Planned and partly built phases not in NOW or NEXT, by workstream:

<!-- generated:later -->

- **B. Billing & Financial Management:** 65 [Contract documents and digital signing](#phase-65) (—), 68 [Commercial price book and service plans](#phase-68) (—), 69 [Labor rate cards and cost rates](#phase-69) (—), 71 [Accounting sync completion](#phase-71) (—), 72 [Payment processing and sales tax](#phase-72) (—), 104 [Customer approvals, deposits, change orders and portal billing](#phase-104) (P1)
- **C. Asset Management & Documentation:** 33 [Network Discovery & Auto Documentation](#phase-33) (—), 62 [Pluggable document editors](#phase-62) (—), 73 [Procurement, distributors, licensing and warranty lifecycle](#phase-73) (—), 108 [Discovery scope approval and suggested-device staging](#phase-108) (P3)
- **D. RMM & Platform Integrations:** 56 [Ticket AI Assist and RMM handoff](#phase-56) (—), 82 [Shared operational event and alert foundation](#phase-82) (—), 84 [Security connector framework and vendor integrations](#phase-84) (P3\*), 85 [Operations Center, alert triage and correlation](#phase-85) (P3\*), 86 [SOAR Lite: approval-driven security automation](#phase-86) (P3\*), 87 [Alert routing, on-call and escalation](#phase-87) (P3\*), 88 [Service dependency and impact mapping](#phase-88) (P3\*), 109 [Microsoft 365 administration](#phase-109) (P3)
- **E. Sales & CRM:** 97 [Prospect IT assessment and CRM enhancements](#phase-97) (P1), 98 [Service estimator and forecast accuracy](#phase-98) (P1), 103 [Quote builder, options and price-book selection](#phase-103) (P1), 105 [Market pricing research and AI proposals](#phase-105) (P3)
- **F. Security & Administration:** 57 [Technician security levels and abuse prevention](#phase-57) (—), 80 [Agit8or Identity: single sign-on for people](#phase-80) (—)
- **G. Customer Portal & Communications:** 77 [Customer command center portal](#phase-77) (P3\*), 100 [Optional simple PBX appliance](#phase-100) (P4)
- **H. Reporting, Analytics & Optional AI:** 75 [Profitability analytics, customer commercial portal, onboarding wizard and executive dashboard](#phase-75) (P3\*), 83 [NOC/SOC wallboards and secure display pairing](#phase-83) (P3\*), 89 [Security posture scorecards and customer service reviews](#phase-89) (P3\*), 90 [AI Operations Analyst](#phase-90) (P3\*), 110 [Service-delivery reporting and one set of definitions](#phase-110) (P3)
- **I. Deployment, Updates & Reliability:** 59 [Verified installs and upgrades](#phase-59) (—), 96 [First-install setup wizard and interactive onboarding](#phase-96) (P0)

<!-- /generated:later -->

**Stages**

<!-- generated:stages -->

| Stage | Content | Priority | Phases |
|---|---|---|---|
| 1 | Core completion: PSA/RMM workflow, quote conversion, billing correctness, security, ticket workflow, setup | P0 | [51](#phase-51), [63](#phase-63), [64](#phase-64), [70](#phase-70), [91](#phase-91), [94](#phase-94), [96](#phase-96), [101](#phase-101), [102](#phase-102), [111](#phase-111), [114](#phase-114) |
| 2 | Backup management: St0r/UrBackup, Comet, one overview, alerts, reports, billing | P1 | [74](#phase-74) |
| 3 | Device management: MDM, compliance, Linux/macOS visibility, one device record | P2 | [106](#phase-106) |
| 4 | Sales and documentation: CRM discovery, estimator, quotes, documentation, discovery staging | P3 | [97](#phase-97), [98](#phase-98), [103](#phase-103), [104](#phase-104), [107](#phase-107), [108](#phase-108) |
| 5 | Reporting and customer portal | P3 | [75](#phase-75), [77](#phase-77), [89](#phase-89), [110](#phase-110) |
| 6 | Advanced integrations and optional AI | P3 | [83](#phase-83), [84](#phase-84), [85](#phase-85), [86](#phase-86), [87](#phase-87), [88](#phase-88), [90](#phase-90), [99](#phase-99), [105](#phase-105), [109](#phase-109) |
| 7 | Polish, regression coverage, documentation, completion checklist | — | [59](#phase-59), [112](#phase-112), [113](#phase-113) |
| 8 | Rem0te functional expansion (separate backlog) | after Stage 7 | [Rem0te backlog](plans/platform-program/REM0TE_FEATURE_EXPANSION_ROADMAP.md) |

<!-- /generated:stages -->

<a id="before-rem0te"></a>

**Before Rem0te expansion resumes** — the Clientst0r completion checklist
([full text](plans/platform-program/README.md#clientst0r-completion-checklist-stage-7-exit)):

1. The platform workflows run end to end on a test install with both applications' real code, each with an
   automated test.
2. Every P0 and P1 item is complete or explicitly deferred by the owner.
3. No open security-review finding rated Medium or above.
4. Every listed integration is verified against the real service or labelled by its actual level.
5. Billing acceptance tests pass, with one set of financial definitions.
6. A fresh install reaches a secured state through the setup wizard; upgrades keep all data.
7. The pinned Rem0te contract matches Rem0te's release and the cross-application suite passes.
8. Documentation describes only what items 1–7 verified.

**Out of scope**

- Multi-currency beyond per-record `currency` field
- Multi-language support beyond Django i18n hooks
- ~~Native mobile apps (PWA only — per memory)~~ → **moved into Phase 8**
- Marketplace/app store
- White-label tenant branding beyond per-org logo
- An endpoint agent or remote-access relay inside Clientst0r — RMM functions come from Rem0te (a separate
  application) or a supported third-party RMM.
- A backup engine or an MDM server inside Clientst0r — backup and MDM come from the providers it integrates.

<a id="technical-details"></a>

## Technical details

One section per phase, in numeric order. Open phases keep their full detail (expand *Details*); completed phases
link to [ROADMAP_HISTORY.md](ROADMAP_HISTORY.md).

<a id="phase-1"></a>

## Phase 1 — Contract / agreement engine deepening **(M · foundation)** [complete]
<!-- phase: ws=B note="Reopened by the 2026-11-30 code audit; 1.5 proration at contract end shipped v3.17.829 and 1.3 per-cycle rollover v3.17.885 (details in ROADMAP_HISTORY.md)" -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing  
**Note:** Reopened by the 2026-11-30 code audit; 1.5 proration at contract end shipped v3.17.829 and 1.3 per-cycle rollover v3.17.885 (details in ROADMAP_HISTORY.md)

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 1](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-1).

---

<a id="phase-2"></a>

## Phase 2 — Resource management foundation **(M · foundation)** [complete]
<!-- phase: ws=A area=psa -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 2](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-2).

---

<a id="phase-3"></a>

## Phase 3 — Financial reporting + BI **(L · keystone)** [complete]
<!-- phase: ws=H -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 3](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-3).

---

<a id="phase-4"></a>

## Phase 4 — Procurement workflow **(L)** **— shipped**
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 4](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-4).

---

<a id="phase-5"></a>

## Phase 5 — CRM / sales pipeline **(L)** **— complete**
<!-- phase: ws=E state=verify note="5.3 IMAP lead poller was stubbed and deferred to a 5.4 follow-up; confirm whether it now works" -->
**Status:** ✅ Complete — verify · **Priority:** — · **Workstream:** E. Sales & CRM · **Area:** CRM  
**Note:** 5.3 IMAP lead poller was stubbed and deferred to a 5.4 follow-up; confirm whether it now works

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 5](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-5).

---

<a id="phase-6"></a>

## Phase 6 — ITIL maturity **— complete**
<!-- phase: ws=A area=ticketing -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** Ticketing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 6](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-6).

---

<a id="phase-7"></a>

## Phase 7 — Outsourcing, integrations, polish **(continuous track)** [complete]
<!-- phase: ws=D -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 7](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-7).

---

<a id="phase-8"></a>

## Phase 8 — Native mobile apps (iOS + Android) with GPS auto-time + Timeclock **(L · keystone)** [in progress]
<!-- phase: ws=A area=psa next="On-device check of the mobile write flows (8.17) and app tests" note="8.17 write flows added v3.17.885; the app screens have no automated tests yet (8.4, 8.15, 8.17)" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA  
**Next:** On-device check of the mobile write flows (8.17) and app tests  
**Note:** 8.17 write flows added v3.17.885; the app screens have no automated tests yet (8.4, 8.15, 8.17)

- **8.22 Mobile app token lifetime set from the environment, with a default expiry** *(shipped v3.17.915 — `MOBILE_TOKEN_TTL_DAYS` is read from `.env` (`config/settings.py` via `api_mobile/token_ttl.py`): default 90 days from sign-in or refresh, 1–3650 allowed, `0` = no expiry only when written explicitly (Security features shows the sign-in row as Partial), an invalid value uses the default with a logged warning and is named on the page; an expired token gets the same `401 Invalid token.` as a revoked or unknown one; revocation unchanged. Upgrade: tokens issued without an expiry are not cut off — migration `api_mobile` 0004 (or the token's next use, for one that still has none, e.g. after switching from 0) sets last use (or issue) + lifetime, never sooner than 7 days from that moment, so active users keep a full lifetime and long-unused tokens stop after a 7-day grace; tests `api_mobile/tests_token_ttl.py`)* — the token model reads `MOBILE_TOKEN_TTL_DAYS`, but `config/settings.py` never sets it from the environment, so mobile tokens last until revoked on every install. Read it from `.env` with a documented default, show the active value on the security features page, and keep revocation as today. Added 2026-12-20 from the competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)).

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 8](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-8).

---

<a id="phase-9"></a>

## Phase 9 — Security alert ingestion: EDR / AV / Firewall on the dashboard **(M)** [in progress]
<!-- phase: ws=D area=security,integrations state=partial next="Real vendor API connectors (Phase 84); today every vendor is webhook-only" -->
**Status:** 🟡 Partial · **Priority:** — · **Workstream:** D. RMM & Platform Integrations · **Area:** Security, Integrations  
**Next:** Real vendor API connectors (Phase 84); today every vendor is webhook-only

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

> Header changed from *shipped — v3.17.168* to *in progress* on 2026-11-20: what shipped in v3.17.168 stays below; the phase is not finished (see the status line).

MSPs run a stack of security tools that all alert independently — SentinelOne, CrowdStrike, Defender, Sophos, Bitdefender, Webroot, Fortinet, Palo Alto, Sonicwall, etc. The PSA dashboard should aggregate alerts from all of them, surface critical issues per client, and let techs triage from one screen.

### Sub-phase 9.1 — Connection framework *(shipped v3.17.168)*

- Generic `SecurityVendorConnection` model: provider type (edr/av/firewall), org-scoped credentials (encrypted), poll interval, last_sync_at, last_error
- Provider type enums covering EDR (CrowdStrike Falcon, SentinelOne Singularity, Microsoft Defender for Endpoint, Sophos Central, Huntress, ThreatLocker), AV (Bitdefender GravityZone, Webroot, Malwarebytes, ESET), Firewall (Fortinet FortiGate, Palo Alto, Sonicwall, Cisco Meraki MX, Sophos XG, pfSense)
- Two-way mapping: each connection optionally pinned to a client `Organization` (multi-tenant alert routing)
- Reuses existing integration patterns (status pill from v3.17.135)

### Sub-phase 9.2 — Alert model + poller *(shipped v3.17.168)*

- `SecurityAlert` model: connection FK, external_id (dedupe key), severity (info/low/medium/high/critical), title, description, asset hint, raw_payload (JSON), seen_at, acknowledged_by, acknowledged_at, status (new/acknowledged/dismissed/resolved), auto_ticket FK (optional)
- Per-vendor poller adapters returning normalized alert dicts; one mgmt cmd `poll_security_alerts` runs every 5 min via cron
- Idempotent dedupe by (connection_id, external_id)
- Alert webhook receiver endpoint `/security/webhook/<token>/` for vendors that push (HMAC-verified)

### Sub-phase 9.3 — Dashboard + auto-ticketing *(shipped v3.17.168)*

- New "Security alerts" card on the global dashboard + per-org dashboard: count by severity in the last 24h, drill-down to filtered list, color-coded
- New page `/security/alerts/` — full triage UI; filter by severity / vendor / client / status
- Per-vendor or per-severity rule: auto-create a PSA ticket from an alert (priority mapped from severity, queue configurable, assignee from a default rule). Mirrors workflow rules engine (v3.17.111).
- Bulk "ack / dismiss / convert to ticket" actions

### Sub-phase 9.4 — Reporting *(shipped v3.17.168)*

- "Mean time to acknowledge" metric per client / per vendor
- Suppression rules (don't auto-ticket from this vendor between 22:00–06:00 etc.)
- Weekly digest email to client of unresolved alerts (opt-in) *(shipped v3.17.664)* — `security_alerts.SecurityDigestSubscription` holds a per-contact opt-in per customer (off by default). Portal users switch it on or off in portal preferences; staff add customer contacts and switch them at `/security/digest/`, with a preview of this week's digest. `send_security_digests` runs weekly from the in-app scheduler, mails only customers with unresolved (new / acknowledged) alerts, and lists severity, title, device, first-seen date and open / being-investigated only — no description, vendor payload, connection, rule, ticket or acknowledger. Each digest carries a signed unsubscribe link (GET confirms, POST unsubscribes, RFC 8058 one-click supported) that works without signing in; a contact mailed in the last six days is skipped. Optional per-customer "all clear" e-mail *(shipped v3.17.664)*: off by default; when switched on at `/security/digest/`, opted-in contacts get a short "no unresolved alerts" note in weeks with nothing open <!-- f:9.5 -->

> **Status note (audit 2026-11-20):** ingestion, normalization and the dashboard shipped as described, but
> no vendor has a working API connector: every vendor listed above reaches Clientst0r as a signed or token
> webhook only, and the product labels them that way since v3.17.723. Real vendor connectors are Phase 84.

**Sizing:** **M** — 9.1+9.2 = 2 weeks (one reference adapter + the framework), 9.3 = 2 weeks, 9.4 = 1 week. Each new vendor adapter beyond the first is ~2-4 days. Ship the framework + 1-2 reference adapters first, then add vendors as customer demand arrives.

**Dependencies:** none. Can run alongside Phase 2 / 3 / 8.

</details>

---

<a id="phase-10"></a>

## Phase 10 — Advanced Email-to-Ticket Engine **(M)** [complete]
<!-- phase: ws=A area=ticketing -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** Ticketing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 10](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-10).

---

<a id="phase-11"></a>

## Phase 11 — Advanced Dispatch & Technician Scheduling **(M)** [complete]
<!-- phase: ws=A area=psa note="Geo-aware routing and travel time deferred (needs Phase 8 GPS data)" -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA  
**Note:** Geo-aware routing and travel time deferred (needs Phase 8 GPS data)

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 11](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-11).

---

<a id="phase-12"></a>

## Phase 12 — Customer Communication Workflows **(M)** [complete]
<!-- phase: ws=G area=ticketing -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** G. Customer Portal & Communications · **Area:** Ticketing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 12](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-12).

---

<a id="phase-13"></a>

## Phase 13 — Procurement & Lifecycle Management **(M)** [shipped — v3.17.272]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 13](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-13).

---

<a id="phase-14"></a>

## Phase 14 — Visual Workflow Automation Engine **(L)** [in progress]
<!-- phase: ws=A area=psa state=partial next="Multi-stage approval chains on the approval step" -->
**Status:** 🟡 Partial · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA  
**Next:** Multi-stage approval chains on the approval step

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

> Header changed from *shipped — v3.17.290* to *in progress* on 2026-11-20: what shipped in v3.17.290 stays below; the phase is not finished (see the status line).

**Roadmap item:** Visual Workflow & Operational Automation Engine. Extends the workflow rules engine (v3.17.111) + visual rule builder (v3.17.112).

Planned capabilities:
- Visual workflow builder *(history: partial — visual rule builder shipped v3.17.112)* *(shipped v3.17.664: the builder edits both branches of a rule (then / otherwise), chains rules with "Run another rule" steps and sets the once-per-ticket guard; a flow view per rule and a flow map of every rule draw trigger → condition → branches with chained rules inline; definitions are checked before saving (action types, required settings, missing chained rules, loops) and the engine refuses chain loops at run time; raw JSON editing stays available and the stored shape is unchanged)* *(shipped v3.17.885 — graphical canvas on the rule form: trigger → conditions → then/otherwise branches → chained rules drawn as nodes; steps added, edited, deleted, dragged to reorder or to the other branch, with button equivalents for keyboard use and a stacked layout at phone width; static JS/CSS, no CDN; writes the same JSON the form view writes and the server validates it unchanged; not yet checked in a browser)* <!-- f:14.1 -->
- Conditional workflow routing (branching based on ticket fields) *(shipped v3.17.285 — `WorkflowRule.else_actions` JSONField runs when `conditions` evaluate false; engine picks branch and counts both as fires)* <!-- f:14.2 -->
- SLA-driven automation *(shipped v3.17.286 — `sla_threshold_crossed` trigger + `sla_pct_at_least` condition + `WorkflowRule.fire_once_per_ticket` guard via `WorkflowRuleFiring` join table; `psa_sla_workflow_tick` cron evaluates open tickets every 5 min)* <!-- f:14.3 -->
- Ticket orchestration (multi-step automated sequences) *(shipped v3.17.285 — new `fire_rule` action type chains by name within the same org / MSP-wide scope; sub-rule's else_actions also honored)* <!-- f:14.4 -->
- Approval chains (extends Phase 6.1 CAB pattern) *(partial — a "Wait for approval" step (require_approval) holds the rest of a rule's branch until someone with psa_manage_workflow_rules at the ticket's customer approves it (reject cancels), shipped v3.17.926; multi-stage chains with several approvers planned)* <!-- f:14.10 -->
- Trigger / action workflows *(shipped v3.17.926 — the workflow rule engine (trigger → conditions → then/otherwise actions) gains time-based triggers, wait steps, an e-mail step and a vendor follow-up step; see 91.6)* <!-- f:14.11 -->
- Escalation logic (auto-escalate after N hours unanswered) *(shipped v3.17.926 — "No reply within a time" trigger (party customer, vendor, technician or anyone; business hours on the ticket's SLA calendar) and "Wait 2 business hours" steps cancelled when the vendor replies)* <!-- f:14.12 -->
- Scheduled automations *(shipped v3.17.926 — "On a schedule" trigger runs a rule on open tickets every 5 minutes to 31 days, one run per period across workers)* <!-- f:14.13 -->
- State-based workflows *(shipped — already covered by `status_changed` trigger + `status` condition; v3.17.289 confirmation)* <!-- f:14.5 -->
- Dynamic technician assignment (round-robin, skill-match, load-balanced) *(shipped v3.17.287 — 3 new action types: `assign_round_robin` (oldest-assigned wins), `assign_skill_match` (Django Group lookup, load-tiebreak), `assign_load_balanced` (lowest open-ticket count); all skip inactive users)* <!-- f:14.6 -->
- Workflow templates *(shipped v3.17.288 — `WorkflowRuleTemplate` model + `instantiate(organization, name_override)` clone method; UI at `/psa/rules/templates/` with per-template "Use Template" button)* <!-- f:14.7 -->
- Cross-module workflow integration (PSA ↔ procurement ↔ CRM) *(shipped v3.17.289 — `create_charge` action type lets workflow rules add billing rows; future actions for procurement/CRM cross-module land as the need arises)* <!-- f:14.8 -->
- AI-assisted workflow suggestions (**OPTIONAL AI**) *(shipped v3.17.290 — `WorkflowSuggestion` model + `psa_generate_workflow_suggestions` heuristic command (LLM-swap-in later) gated by `psa_ai_enabled`; review/accept/dismiss UI at `/psa/rules/suggestions/`)* <!-- f:14.9 -->

**Goal:** Reduce repetitive operational tasks while improving workflow consistency.

</details>

---

<a id="phase-15"></a>

## Phase 15 — Recurring Billing & Contract Management **(M)** [shipped — v3.17.299]
<!-- phase: ws=B -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 15](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-15).

---

<a id="phase-16"></a>

## Phase 16 — Documentation Relationship Mapping **(M)** [shipped — v3.17.303]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 16](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-16).

---

<a id="phase-17"></a>

## Phase 17 — Advanced Asset Intelligence **(L)** [shipped — v3.17.310]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 17](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-17).

---

<a id="phase-18"></a>

## Phase 18 — Multi-Location Client Hierarchy **(M)** [shipped — v3.17.283]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 18](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-18).

---

<a id="phase-19"></a>

## Phase 19 — Advanced Reporting & Analytics **(continuous)** [shipped — v3.17.326]
<!-- phase: ws=H -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 19](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-19).

---

<a id="phase-20"></a>

## Phase 20 — Approval & Change Management Workflows **(M)** [shipped — v3.17.277]
<!-- phase: ws=A area=ticketing -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** Ticketing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 20](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-20).

---

<a id="phase-21"></a>

## Phase 21 — Advanced Mobile Technician Workflows **(L)** [in progress]
<!-- phase: ws=A area=psa state=partial next="device acceptance of the offline pages, queued replies, offline photos and field tools on a phone" note="Reopened by the 2026-11-30 code audit: most items are data models without a user interface (details in ROADMAP_HISTORY.md)" -->
**Status:** 🟡 Partial · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA  
**Next:** device acceptance of the offline pages, queued replies, offline photos and field tools on a phone  
**Note:** Reopened by the 2026-11-30 code audit: most items are data models without a user interface (details in ROADMAP_HISTORY.md)

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 21](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-21).

---

<a id="phase-22"></a>

## Phase 22 — Knowledge Base & SOP Management **(M)** [complete]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 22](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-22).

---

<a id="phase-23"></a>

## Phase 23 — Security Event & Incident Workflows **(L)** [in progress]
<!-- phase: ws=D area=security state=partial next="Approval-driven security automation (Phase 86); playbooks run only after approval since v3.17.737" -->
**Status:** 🟡 Partial · **Priority:** — · **Workstream:** D. RMM & Platform Integrations · **Area:** Security  
**Next:** Approval-driven security automation (Phase 86); playbooks run only after approval since v3.17.737

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

> Header changed from *shipped — v3.17.363* to *in progress* on 2026-11-20: what shipped in v3.17.363 stays below; the phase is not finished (see the status line).

**Roadmap item:** Security Event Correlation & Incident Operations. Extends Phase 9 (security alert ingestion) — these are the next-tier incident workflows on top of the basic alert dashboard.

Planned capabilities:
- Security event ingestion *(shipped v3.17.168 via Phase 9.1+9.2 — SecurityVendorConnection + SecurityAlert + pollers + webhook)* <!-- f:23.1 -->
- SIEM integrations *(shipped v3.17.337 — generic CEF/JSON/Syslog inbound endpoint with HMAC auth at /security/siem/webhook/)* <!-- f:23.2 -->
- Vulnerability correlation (CVE → affected assets → exposure) *(shipped v3.17.306–307 via Phase 17 v6+v8 — Vulnerability + affected_assets + ticket linking)* <!-- f:23.3 -->
- CVE-to-ticket workflows *(shipped v3.17.307 via Phase 17 v8 — vuln-to-ticket linking)* <!-- f:23.4 -->
- Security incident timelines *(shipped v3.17.338 — SecurityIncident + SecurityIncidentEvent + auto-correlation by asset+severity window + `/security/incidents/`)* <!-- f:23.5 -->
- Exposure scoring *(shipped v3.17.339 — Organization.exposure_score cached + `recompute_exposure_scores` mgmt cmd + org-detail badge)* <!-- f:23.6 -->
- Incident SLA tracking *(shipped v3.17.355 — SecurityIncidentSLAPolicy + `check_incident_sla_breaches` mgmt cmd + idempotent timeline events)* <!-- f:23.7 -->
- Automated remediation workflows *(shipped v3.17.358 — RemediationPlaybook + RemediationPlaybookStep engine; auto-fires on incident open; step types create_ticket / send_email / quarantine_asset_flag / run_workflow_rule)* <!-- f:23.8 -->
- Security dashboarding *(shipped v3.17.168 via Phase 9.3 — `/security/alerts/`)* <!-- f:23.9 -->
- Threat visibility *(shipped v3.17.361 — `/security/threat-overview/` single-pane dashboard with severity rollups, top-exposed orgs, playbook activity, week-over-week trend)* <!-- f:23.10 -->
- Security event reporting *(shipped v3.17.168 via Phase 9.4 — MTTA + suppression + digest framework)* <!-- f:23.11 -->
- AI-assisted incident summarization (**OPTIONAL AI**) *(shipped v3.17.362 — gated by `psa_ai_enabled`; pluggable provider; POST `/security/incidents/<id>/ai-summarize/` writes summary as timeline note)* <!-- f:23.12 -->

Potential integrations:
- Huntress
- SentinelOne
- CrowdStrike
- Microsoft security ecosystem (Defender, Sentinel)
- Sophos
- Other security platforms

**Goal:** Improve operational security visibility and incident response workflows.
> **Status note (audit 2026-11-20, SR-37):** remediation playbooks run automatically when an incident opens,
> with no approval step; the `run_workflow_rule` step reports success without running anything and looks up
> the rule without a customer check. Fix planned in 51.20 (approval or off by default, real-or-removed step,
> customer check); approval-driven playbooks are Phase 86.

</details>

---

<a id="phase-25"></a>

## Phase 25 — Mature Timesheet Approval Workflows **(M)** [complete]
<!-- phase: ws=A area=psa -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 25](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-25).

---

<a id="phase-26"></a>

## Phase 26 — Custom Report Writer + Saved Queries **(L)** [complete]
<!-- phase: ws=H note="JSON and Excel export deferred; auto-chart status to confirm" -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting  
**Note:** JSON and Excel export deferred; auto-chart status to confirm

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 26](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-26).

---

<a id="phase-27"></a>

## Phase 27 — Advanced Accounting Reconciliation **(M)** [shipped — v3.17.281]
<!-- phase: ws=B -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 27](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-27).

---

<a id="phase-28"></a>

## Phase 28 — Browser Extension + Offline Vault Access **(L)** [shipped — v3.17.331 — server-side API; extension binary out of scope]
<!-- phase: ws=F note="Server-side API shipped; the browser extension binary is out of scope" -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security  
**Note:** Server-side API shipped; the browser extension binary is out of scope

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 28](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-28).

---

<a id="phase-31"></a>

## Phase 31 — Vault GeoIP / IP / Time Access Rules **(S)** [shipped — v3.17.163]
<!-- phase: ws=F -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 31](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-31).

---

<a id="phase-32"></a>

## Phase 32 — Remote Network Discovery Import **(M · future / late-stage)** [complete]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 32](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-32).

---

<a id="phase-33"></a>

## Phase 33 — Network Discovery & Auto Documentation **(L)** [in progress]
<!-- phase: ws=C state=partial view=later deps="32, 16" next="108.6 map integration-synced neighbour data" -->
**Status:** 🟡 Partial · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation · **Depends on:** 32, 16  
**Next:** 108.6 map integration-synced neighbour data

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Multi-protocol persistent network discovery and topology inference. Phase 32 ships a one-shot, scoped, single-use ping / ARP script — useful for the first walk-through of a new client. Phase 33 is the always-on companion: a lightweight per-site collector that sweeps ICMP / ARP on a schedule, keeps the asset inventory current, and generates topology diagrams without manual draw-time.

Planned capabilities:
- **Lightweight site collector / agent** — one per client site, packaged as a small container or systemd unit. Pulls config from server, pushes results back. No persistent admin credentials embedded; uses a per-site rotating token similar to Phase 32's scheme.
- ICMP and ARP discovery *(SNMP / LLDP / CDP collection is not in scope — stubs removed v3.17.594)*
- Automatic device inventory import *(extends the single-shot Phase 32 import flow)*
- Auto-generated topology maps *(extends Phase 16 Documentation Relationship Mapping with a dedicated network-layer view)*
- Device relationship mapping (which switches connect which APs / endpoints)
- Switch port / MAC / IP correlation table (resolve "which port is this device on" per VLAN)
- Manual and scheduled scans (cron-driven background jobs; on-demand trigger from the UI)
- Per-client and per-location discovery keys (rotation + revocation, audit log)

Dependencies: Phase 32 (token + import models — extend rather than replace), Phase 16 (relationship graph rendering), Asset model.

**Goal:** Reduce manual network documentation work — keep the topology, switch port assignments, and device inventory in sync with reality without a tech having to redraw or re-export anything.

✅ **Phase 33 complete at v3.17.557.** Built on Phase 32's models rather than replacing them, as the dependency note asked.

- **`DiscoverySite`** — a per-site collector with a rotating, revocable key. It is a standing credential, which Phase 32's token deliberately is not, and the boundary that makes that acceptable is enforced and tested: it reads **only its own scan settings** (no assets, no credentials, no other site) and writes **only** discovery results into one organization and one location.
- **`NetworkLink`** — LLDP/CDP adjacencies, idempotent on re-report. A neighbour we do not manage is kept as an unresolved node rather than dropped, because "there is something on port 12 we don't manage" is exactly what a topology map should show. A link not seen for a month is flagged stale rather than deleted.
- **`SwitchPortEntry`** — the port / VLAN / MAC / IP correlation table that answers "which port is this device on". One row per (port, VLAN, MAC), so an uplink carrying many MACs is a fact to display rather than a conflict to resolve.
- **Topology map** — force-directed SVG rendered from a seeded layout, so the same network draws the same way twice.
- **Scheduled and on-demand scans** — cadence lives on the site; "scan now" is a flag the collector picks up on its next check-in, because it polls and we never connect inbound to a client network.

**Scope note, stated plainly:** the server side is complete and tested (112 tests). `deploy/network-collector/collector.py` is a reference implementation that ping-sweeps and reads ARP with only the standard library. It does not collect SNMP, LLDP or CDP data; the unused SNMP stubs and per-site SNMP settings were removed in v3.17.594. The topology and port-map views show whatever neighbour and port records the results endpoint receives.
> **Status note (audit 2026-11-20):** server side complete (scan jobs, import, review, asset creation). The
> topology map and port map need LLDP/CDP/bridge-table data that nothing produces: the collector sends ICMP
> and ARP results only, and `classify_enabled` is not honoured. SNMP/LLDP/CDP collection is **blocked**
> pending an owner decision (an SNMP collector was previously declined). Discovery scope approval and
> staging are Phase 108.

</details>

---

<a id="phase-34"></a>

## Phase 34 — Network Configuration Backup **(M)** [complete]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 34](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-34).

---

<a id="phase-35"></a>

## Phase 35 — Advanced Project Management **(L)** [complete]
<!-- phase: ws=A area=psa -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 35](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-35).

---

<a id="phase-36"></a>

## Phase 36 — Agreement Reconciliation & Pre-Invoice Approval **(M)** [complete]
<!-- phase: ws=B note="Reopened by the 2026-11-30 code audit; 36.3 pattern alerts, 36.4 agreement P&L and 36.6 leakage expansion shipped v3.17.885 (details in ROADMAP_HISTORY.md)" -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing  
**Note:** Reopened by the 2026-11-30 code audit; 36.3 pattern alerts, 36.4 agreement P&L and 36.6 leakage expansion shipped v3.17.885 (details in ROADMAP_HISTORY.md)

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 36](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-36).

---

<a id="phase-37"></a>

## Phase 37 — Vault Approval & Break-Glass Workflow **(M)** [complete]
<!-- phase: ws=F -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 37](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-37).

---

<a id="phase-38"></a>

## Phase 38 — Client Onboarding / Offboarding Runbooks **(M)** [complete]
<!-- phase: ws=A area=psa -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 38](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-38).

---

<a id="phase-39"></a>

## Phase 39 — Compliance Evidence Packs **(M)** [complete]
<!-- phase: ws=F -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 39](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-39).

---

<a id="phase-40"></a>

## Phase 40 — Public / Client-Facing Status Page **(M)** [complete]
<!-- phase: ws=G area=psa -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** G. Customer Portal & Communications · **Area:** PSA

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 40](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-40).

---

<a id="phase-41"></a>

## Phase 41 — Compliance Frameworks & Recertification **(M)** [shipped — v3.17.444]
<!-- phase: ws=F -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 41](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-41).

---

<a id="phase-42"></a>

## Phase 42 — First-class Docker / containerized deployment **(S · packaging)** [shipped — v3.17.490]
<!-- phase: ws=I area=usability -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 42](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-42).

---

<a id="phase-43"></a>

## Phase 43 — Multi-Organization REST API Access **(S · integrations)** [shipped — v3.17.496]
<!-- phase: ws=F -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 43](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-43).

---

<a id="phase-44"></a>

## Phase 44 — Full Two-Way Accounting Sync **(L)** [shipped — v3.17.531]
<!-- phase: ws=B -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 44](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-44).

---

<a id="phase-45"></a>

## Phase 45 — System-wide Appearance Controls **(S)** [shipped — v3.17.527]
<!-- phase: ws=I area=usability -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 45](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-45).

---

<a id="phase-46"></a>

## Phase 46 — Job Kit: tools and materials on a ticket **(M)** [shipped — v3.17.533]
<!-- phase: ws=A area=ticketing -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** Ticketing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 46](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-46).

---

<a id="phase-47"></a>

## Phase 47 — Public scheduler wallboard **(S)** [shipped — v3.17.533]
<!-- phase: ws=A area=psa -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 47](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-47).

---

<a id="phase-48"></a>

## Phase 48 — Task warning windows **(S)** [shipped — v3.17.535]
<!-- phase: ws=A area=psa -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 48](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-48).

---

<a id="phase-49"></a>

## Phase 49 — Interface consistency and tenant-boundary hardening **(M · quality)** [complete]
<!-- phase: ws=F -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 49](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-49).

---

<a id="phase-50"></a>

## Phase 50 — "Help Us Grow" call to action **(S · growth)** [shipped — v3.17.586]
<!-- phase: ws=I area=usability -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 50](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-50).

---

<a id="phase-51"></a>

## Phase 51 — Reliability and customer-boundary hardening **(M · quality)** [in progress]
<!-- phase: ws=F stage=1 view=now order=2 deps="—" next="Verify per-customer Microsoft 365 locations and multi-customer RMM pairing against a real tenant and RMM" -->
**Status:** 🔵 In progress · **Priority:** P0\* · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** —  
**Next:** Verify per-customer Microsoft 365 locations and multi-customer RMM pairing against a real tenant and RMM

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

A code audit in October 2026 found work that the product described as finished
but that did not hold up in use: periodic jobs that nothing ran, edit forms that
let a customer's own users reach other customers' records, and role switches
that were stored but never checked. This phase fixes those before new features
are built on top of them.

- **Customer boundaries on PSA forms** *(shipped v3.17.599)* — customer users <!-- f:51.25 -->
  can no longer open, edit or create contracts, invoices, projects, quotes,
  recurring schedules, requisitions, purchase orders, email configs or canned
  replies for a customer they don't belong to, by URL or by form field. The
  client account, charge and portal-invite pages are scoped the same way. MSP
  staff still work across every customer.
- **Shared templates and roles** *(shipped v3.17.599)* — only MSP staff can edit <!-- f:51.26 -->
  or delete global document templates; role assignment accepts only system
  roles or the customer's own custom roles.
- **Access ends with the account** *(shipped v3.17.599)* — API keys and browser <!-- f:51.27 -->
  extension tokens stop working when their user is deactivated, a customer
  user's key stops working when they leave that customer, and an extension
  token pinned to a customer can't be pointed at another one.
- **Every periodic job runs from the scheduler** *(shipped v3.17.599)* — <!-- f:51.28 -->
  recurring invoices, SLA workflow ticks, KB review reminders, approval
  escalation and more than twenty other jobs that no timer or cron entry ran
  are now scheduler tasks, visible with their last result on Settings →
  Scheduler. The crontab lines older updates added are removed. Scheduled
  invoicing bills only the current period: a contract more than one period
  behind is reported, never back-billed. Late fees are scheduled but off by
  default.
- **Role view permissions enforced** *(shipped v3.17.600)* — `vault_view`, <!-- f:51.29 -->
  `docs_view` and `assets_view` are checked on every page, in search, the REST
  and GraphQL APIs, the mobile API and the browser extension; the ticket
  sidebar's credential card follows the same rule. `files_view`,
  `monitoring_view` and `integrations_view` are enforced the same way on
  `/files/`, `/monitoring/` and `/integrations/`, in search, dashboards,
  GraphQL, the mobile API and the navbar; upgrading switches the monitoring
  and integrations flags on for every existing role so nobody loses access
  *(shipped v3.17.664)*. `files_upload`
  and `files_delete` are checked on photo/attachment upload and delete (web
  and mobile), vehicle photo lists follow `files_view`, and RMM data on asset
  and ticket pages follows `integrations_view` (or RMM device access);
  upgrading switches upload and delete on for every role that has `files_view`
  *(shipped v3.17.664)*.
- **Protected file downloads** *(shipped v3.17.600)* — every uploaded file is <!-- f:51.30 -->
  served through an authenticated view that checks the record it belongs to,
  so native installs can download attachments and Docker installs no longer
  serve uploads publicly.
- **Import correctness** *(shipped v3.17.603)* — imports land in the right <!-- f:51.31 -->
  customer, report real outcomes, never write during dry runs, roll back
  safely and don't duplicate CSV rows on re-run.
- **Secrets encrypted at rest, key rotation** *(shipped v3.17.607)* — every <!-- f:51.32 -->
  stored secret encrypted or hashed, forms never echo secrets,
  `rotate_encryption_key` and `check_secrets_storage` commands.
- **LDAP / Active Directory sign-in** *(shipped v3.17.608)* — optional, with <!-- f:51.33 -->
  test connection, required and staff groups; mapping directory groups to
  customer memberships, applied at sign-in and re-checked by a throttled
  background sync (removal without signing in again, sessions trimmed, skips
  and reports when the directory is unreachable) *(shipped v3.17.664)*.
- **Website-down alerts, complete webhook events, receipt AI gate** <!-- f:51.34 -->
  *(shipped v3.17.609)*; ticket, contact and invoice webhook events
  (`ticket.created` / `ticket.updated` / `ticket.status_changed`,
  `contact.created` / `contact.updated`, `invoice.created` (issued) /
  `invoice.updated` / `invoice.status_changed`) use the same signing and
  delivery, send metadata only (no descriptions, comments or line items) and
  go only to the record's own customer; tickets only when shared with the
  customer, invoices only once issued *(shipped v3.17.664)*.
- **Monitoring docs match the product** *(shipped v3.17.616)* — the <!-- f:51.35 -->
  monitoring guide and help page rewritten from the code; the Monitor Uptime
  report computes uptime from check history.
- **Scheduled WAN connection checks with alerts** *(shipped v3.17.617)* — each <!-- f:51.36 -->
  monitored WAN is pinged at its own interval; down after 2 failed checks in a
  row and recovery send one email each and `wan.down` / `wan.up` webhooks
  (`wan.check_failed` per failure); check history and 30-day uptime; WANs set
  Inactive, Planned or Under Maintenance are paused; `ping` added to the
  Docker image.
- **Drafts for editors only** *(shipped v3.17.620)* — drafts and documents <!-- f:51.37 -->
  pending review open (web page, export, versions, GraphQL) only for users who
  can edit or publish them; GraphQL `createDocument` saves a draft without the
  publish permission.
- **Internal approvals staff only** *(shipped v3.17.627)* — `/psa/approvals/` <!-- f:51.38 -->
  (list, decide, history) is MSP staff only; customer sign-offs are decided
  only by the customer in the portal.
- **Global KB staff only** *(shipped v3.17.625)* — `/psa/kb/` and the global <!-- f:51.39 -->
  KB edit, move and category permissions limited to MSP staff; drafts listed
  only for KB editors.
- **CRM and Security Alerts staff only** *(shipped v3.17.619)* — `/crm/` and <!-- f:51.40 -->
  `/security/` are MSP staff only (lead capture and vendor/SIEM webhooks
  unaffected); Security Alerts scopes staff by global role; CRM activity
  logging scoped to the current organization.
- **API key permission levels and reports access** *(shipped v3.17.618)* — <!-- f:51.41 -->
  an API key's Read-Only / Editor / Admin / Owner level is enforced (it was
  stored but never checked); REST writes check the create, edit, delete and
  publish permissions; `/reports/` is MSP staff only; report template and
  scheduled-report pages work; scheduled reports use the SMTP settings; API,
  GraphQL and reports guides rewritten from the code.
- **Live security settings and Content-Security-Policy** *(shipped <!-- f:51.42 -->
  v3.17.610)* — saved Security settings apply (environment overrides win); CSP
  with nonces in report-only mode. Inline event handlers removed and blocked
  by `script-src-attr 'none'` *(shipped v3.17.614)*; inline styles remain
  allowed.
- **Accurate documentation and capability labels** *(shipped v3.17.611)* — <!-- f:51.43 -->
  README, FEATURES, SECURITY and guides corrected; screenshot gallery
  recaptured.
- **Tokens, share links and 2FA keys protected at rest** *(shipped v3.17.612)* <!-- f:51.44 -->
  — per-device hashed mobile sign-in tokens with sign-out-everywhere, hashed or
  encrypted share links, encrypted authenticator seeds and hashed backup codes,
  license keys behind the reveal gate, partner secret removed from ticket-share
  requests.
- **Dispatch and assignment limited to MSP technicians** *(shipped v3.17.613)* <!-- f:51.45 -->
  — board rows, heatmap, suggestions and every assignee picker list
  technicians only; leftover assignments to non-technicians are flagged; the
  server rejects non-technician assignees on web and mobile.
- **Staff technicians as first-class users** *(shipped v3.17.602)* — Staff <!-- f:51.46 -->
  user-type techs are assignable on any customer's work, and their global role
  applies to membership-checked permissions.
- **Billing correctness** *(shipped v3.17.601)* — renewed contracts keep <!-- f:51.47 -->
  billing; contract hours are computed from billable, in-window, role-eligible
  time; cancel-at-period-end contracts stop billing and get cancelled; ticket
  invoices never re-bill time and respect prepaid and flat-fee coverage; the
  invoice approval gate can't be bypassed; editing an invoice keeps each
  line's source.
- **Customer users see what the portal shows them** *(shipped v3.17.600)* — <!-- f:51.48 -->
  shared tickets only, no internal comments or attachments, on the staff UI and
  the mobile API; cross-customer ticket reach is an MSP-staff capability.
- **Readable links in the dark themes** *(shipped v3.17.634)* — Dark, Dracula <!-- f:51.49 -->
  and Monokai used their button colour for link text, which fell to about 2:1
  on cards in Dark, and hover went darker. Those themes now have their own link
  colour, at least 4.5:1 on every page and card surface, lighter on hover; a
  test checks the ratios. The light themes followed *(shipped v3.17.635)*:
  Sunset and Gruvbox were about 2.5:1, Solarized and Nord under 4.5:1; every
  theme now passes, and the test covers all of them.
- **Dependency floors that actually take effect** *(shipped v3.17.640)* — the <!-- f:51.50 -->
  update flow never upgrades a package that still meets its range, so installs
  drifted to 115 advisories. Minimum versions are raised for Django, DRF,
  urllib3 and the indirect packages with advisories, so the next update brings
  any install up to date; Authlib and nltk, kept only for an unused scanner,
  are gone. *(shipped v3.17.888 — floors raised again for Django 6.0.11, filelock
  4.3.0, dnspython 2.9.2 and python-ldap 3.4.5; both update paths check the installed
  packages against the requirements after installing and the in-app update rolls back
  when they do not match; CI audits every requirement at its lowest permitted version
  and checks, audits and inventories (SBOM) the release image per commit and digest;
  docs/security/DEPENDENCY_AUDIT.md)*
- **Bootstrap served locally** *(shipped v3.17.642)* — every page loaded <!-- f:51.51 -->
  Bootstrap from a CDN, so a blocked or failing CDN left the app unstyled. The
  unmodified 5.3.0 release now ships in `static/vendor/bootstrap/`, and a test
  fails if a template or view links the CDN copy again.
- **RMM devices stay with their own customer** *(shipped v3.17.643)* — every <!-- f:51.52 -->
  RMM integration (NinjaOne, Datto RMM, Atera, ConnectWise Automate, Tactical
  RMM) settles each device's customer from the RMM's own customer ID before
  anything is linked or shown. Connections are single- or multiple-customer.
  Unplaced or moved devices wait in a staff review queue instead of falling
  back to the connection owner. Asset matching uses a unique serial, or a
  unique hostname inside the customer, and never an IP address. Conflicts go
  to review with the candidates. Technician decisions and edits are kept.
  Alerts and software follow their device's customer. `rmm_reconcile`
  previews and applies the fix-up for existing data.
- **Updates page checks the root helper** *(shipped v3.17.645)* — Settings → <!-- f:51.53 -->
  Updates and the Apply pre-check ask whether the app may run the root helper,
  which every update uses, instead of probing old `sudo systemctl` rules. A
  failed old probe no longer shows a setup banner asking for NOPASSWD rules.
- **Updates page: every version, channel as policy, review before install** *(shipped v3.17.697)* — <!-- f:51.54 -->
  Settings → Updates lists every published stable release and prerelease (all pages of the GitHub
  Releases API, drafts excluded) and the development build from main, whatever the channel. The
  channel (Stable, Prerelease, Preview) only sets what is recommended, notified and auto-installed.
  Installing any eligible version goes through a review (signature, compatibility, preflight) and
  explicit confirmation; older versions need a migration-compatibility check. Restore points are
  listed with the exact restore command. The confirm dialog can no longer be hidden behind the
  app-install banner.
  Compact layout (status strip, collapsed version list and sections) *(shipped v3.17.698)*.
  Two channels only, Official release and Preview / testing *(shipped v3.17.701)*.
- **Customer users on technician pages, reveal defaults, password hashing** <!-- f:51.55 -->
  *(shipped v3.17.650)* — a customer user who opened a shared ticket's staff
  page saw time entries, expenses, kit, workflows, similar tickets and
  contract data, and could post to merge, quick-action, expense, kit, KB-link
  and workflow URLs; those are now technician-only (403), and a customer's
  attachment is always public. The asset page's RMM tab is technician-only.
  New custom roles no longer reveal credential values unless the box is
  ticked. Argon2 is now the active password hasher (the setting had the wrong
  name, so PBKDF2 was used); existing hashes upgrade at next sign-in.
- **Security Features: what ships, and what is on at each customer** <!-- f:51.56 -->
  *(shipped v3.17.651)* — the catalog is grouped into Sign-in, Client access,
  Vault and secrets, Tickets and AI, and Audit, and each entry states what it
  protects, its default, what it needs and where it is configured. The About
  and documentation pages show that description; Settings → Security →
  Security Features (superusers) adds the effective state at a chosen
  customer, read from the settings the code enforces, with environment
  overrides named. Unsupported claims (compliance standards, "immutable" logs,
  a 1-hour lockout, a fixed "2FA enabled" badge) are gone.
  `docs/CLIENT_DATA_PROTECTION.md` explains who sees what, vault reveals,
  ticket AI, RMM enforcement and known limitations.
- **Vault and audit follow-ups** *(shipped v3.17.652)* — browser-extension <!-- f:51.57 -->
  reveals are audited as reveals and share the web vault's 30/hour limit
  (they had none); the extension's offline cache leaves out entries that need
  approval; deleting audit entries (Maintenance clean-up or Django admin) is
  itself recorded.
- **Vault titles inside assigned customers, online-only restricted entries, <!-- f:51.58 -->
  Superuser Approval** *(shipped v3.17.653)* — a technician sees a customer's
  vault entries (titles, usernames, counts, search, APIs, extension, pickers,
  reports) only where a membership or an explicit global role grants "view
  vault"; Admin → Security → Vault Visibility lists staff who lost
  cross-customer visibility, read-only. Entries that need approval or that an
  access rule applies to sync to the extension without their secret, so the
  next sync replaces older local copies. Optional Superuser Approval (off on
  upgrade, needs two eligible administrators, switching it off is a protected
  change) makes a superuser grant wait for a different administrator; grants
  made on the host are recorded and announced.
- **Integrations belong to the platform** *(shipped — platform ownership, global-view management and mapping-only data v3.17.667, including per-customer network devices from platform UniFi, Omada and Grandstream controllers by site mapping; per-customer Microsoft 365 document locations on the platform connection and multi-customer ticket-rmm-v1 pairing of platform RMM connections v3.17.885)*: connections are <!-- f:51.59 -->
  platform-owned by default and added from global view, with an optional
  owner of one customer (its own Microsoft 365 tenant or on-site controller).
  Data from a platform connection reaches a customer only through the
  connection's mapping (PSA company, RMM customer, controller site,
  accounting customer); unmapped data stays with platform staff in global
  view. Managing platform connections needs a global role granting
  `integrations_configure` (sync and view have their own flags); a
  customer's admins see only their own connections and a read-only note.
  Existing connections keep their customer until a platform administrator
  uses the audited "Make platform-owned" action (or
  `manage.py integrations_ownership`). Extends integrations from global view
  (shipped v3.17.662). Per-customer document locations on the platform
  Microsoft 365 connection (the MSP's own tenant): a platform administrator
  assigns a site, library or folder to one customer; MSP staff in that
  customer use only its locations, links are stored on the customer, and
  customer users never use the platform connection. Multi-customer ticket
  pairing: a platform RMM connection's key serves the tenants the RMM lists in
  its signed capabilities, each customer through its RMM customer mapping;
  requests carry that customer's tenant and devices only, and events are
  accepted only for it (v3.17.885).
- **Pre-upgrade backups that look after themselves** *(shipped v3.17.667)*: <!-- f:51.60 -->
  every update trims old backups before and after it runs, keeping the
  newest verified one and anything a recovery needs; Settings → Updates
  lists them with sizes, retention settings, Delete and Clean up now, and
  the backup step shows its parts, elapsed and expected time.
- **Snyk CLI update alerts** *(shipped v3.17.667)*: a daily check e-mails <!-- f:51.61 -->
  superusers once per new CLI version; upgrading stays a manual,
  exact-version install.
- **Local days everywhere "today" matters** *(shipped v3.17.666)*: reports, <!-- f:51.62 -->
  PSA contracts and invoices, vehicles, resourcing, runbooks, payroll export,
  the mobile calendar, notifications and AI triage limits use the
  installation's time zone, so evening dates no longer roll over to tomorrow.
- **Local days on the wall display and Schedule panel** *(shipped v3.17.665)*: <!-- f:51.63 -->
  both use the installation's time zone for "today", so the evening's tasks
  no longer disappear once the UTC date rolls over.
- **RMM software sync for every provider** *(shipped v3.17.663)*: NinjaOne, <!-- f:51.64 -->
  Datto RMM, Atera and ConnectWise Automate software inventory syncs, Datto
  uses its documented device and software routes, and a failed read keeps
  the stored list instead of clearing it.
- **Integrations from global view** *(shipped v3.17.662)*: in global view the <!-- f:51.65 -->
  Integrations page explains that connections belong to an organization and
  offers an organization picker, so the RMM, UniFi, Microsoft 365, Omada and
  Grandstream Add buttons no longer bounce back.
- **RMM page and invoice scoping** *(shipped v3.17.661)*: RMM pages are <!-- f:51.66 -->
  for MSP technicians only, deleting an RMM device is limited to the selected
  customer, admin-only and audited, and invoices, invoice PDFs and the client
  account page need `billing_view_invoices` for the billed customer, including
  when no customer is selected.
- **Reveal, sign-in and audit-retention hardening** *(shipped v3.17.660)* — the <!-- f:51.67 -->
  customer portal's password reveal honours the approval requirement, access
  rules and the shared reveal rate limit, and shows nothing when its audit
  entry can't be written (mobile reveals and portal access changes likewise).
  A Microsoft sign-in counts as 2FA only when Microsoft confirmed MFA or the
  operator sets `AZURE_SSO_TRUSTED_AS_2FA`; otherwise the user enters their
  authenticator code. Audit clean-up keeps at least 30 days, and new installs
  no longer write `REQUIRE_2FA=False`.
- **Microsoft sign-in matched on identity, not e-mail** *(shipped v3.17.688)* — <!-- f:51.68 -->
  a Microsoft sign-in finds an account only by the verified tenant and object
  ID it is linked to. Existing accounts are linked by their owner after
  re-authenticating, or by an administrator confirming a recorded request;
  only the configured (or allow-listed) tenants are accepted; the flow uses
  PKCE and a nonce; auto-create is off by default and creates accounts with no
  access. An unlinked sign-in is matched to an account for a link request by
  the mailbox address or the sign-in name (UPN), which often differ
  *(shipped v3.17.764)*.
- **Scheduled UniFi asset sync places and types devices correctly** <!-- f:51.69 -->
  *(shipped v3.17.664)* — the scheduled `sync_network_assets` run and the manual
  Import to Assets page share one implementation
  (`integrations/network_assets.py`): device type from the controller's
  product type, features or model (gateway, switch, AP, UPS ...); each
  controller site's devices go to the customer that site maps to, for
  self-hosted and cloud connections alike; repeated runs update the same
  asset (controller + MAC/serial within the customer). Sites with no
  customer, more than one, or a name shared by several sites are skipped and
  listed on the connection page and in the sync result with what to fix.
  A read-only placement report (MSP staff admins) lists assets earlier syncs
  put under the wrong customer, typed wrongly or created twice; correcting
  them is a separate, confirmed action that records each asset's previous
  values in the audit log. Existing assets are left as they are until an
  admin applies a correction.
- **Standard integration sync health** *(shipped v3.17.664)* — PSA, RMM, Microsoft <!-- f:51.70 -->
  365, UniFi, Omada and Grandstream connections record last attempt, last
  successful sync, created / updated / skipped / failed counts, affected
  customers and sites, and a specific next step (re-enter credentials, check
  URL/port, map a site, fix the certificate). A run that dropped records or
  skipped sites shows as Partial, not Success. Errors are stored and shown
  with tokens, keys, passwords and credentials in URLs removed, including
  errors saved before this change. Shown on Integrations and on each
  connection's page. Distributor and accounting connections show their
  existing status fields (redacted) until they adopt the same recorder.
- **Edit forms keep what they don't submit** *(shipped v3.17.664)* — extends the bundled-services fix (shipped v3.17.584, #147). <!-- f:51.71 -->
  Contract, invoice and quote edits keep a field the submission does not carry
  or carries malformed (reported, never a 500); a blank value, an unticked
  checkbox or a removed row still clears. A contract saved before its bundle
  editor ran keeps its bundle. Technician Access keeps capabilities, group
  members, customer restrictions, approvers and detection settings a
  submission leaves out. Switching client with unsaved edits asks first, and a
  form left open while another tab switched client is refused instead of
  being saved under the other client. Browser checks:
  `scripts/browser_tests/form_friction.py`.
- **Separate customer portal sign-in and country policy** *(shipped v3.17.669)* — customers sign in at <!-- f:51.72 -->
  `/portal/login/` with their own password reset, two-factor enrolment and
  lockout pages; the staff sign-in refuses customer portal accounts and the
  portal sign-in refuses staff and superusers. Customer users who open a
  staff page are sent to the portal. Firewall Settings gains a country policy
  for the portal surface (portal pages, the portal sign-in and links sent to
  customers) next to the existing rules, which keep governing the staff
  backend, so the backend can be limited to fewer countries than customers
  sign in from; it inherits the staff rules until changed. An optional portal
  host name (Settings → General or `PORTAL_HOSTNAME`) serves the portal and
  customer links on their own host, with staff pages there returning 404.
  The portal and its sign-in pages have their own look with the customer's
  logo and colour, light and dark.
- **Security review fixes, first wave** *(shipped v3.17.724)* — invoice approval needs MSP staff and, <!-- f:51.73 -->
  while another staff member exists, someone other than the invoice's creator (refusals audited); files
  stored as documents are checked (executable, script and HTML types refused, 50MB limit, content must
  match the extension, stored type taken from the file name); security-vendor webhook severities are mapped
  onto the known levels with unknown values logged; the asset edit endpoint used by rack and closet pages
  no longer skips CSRF protection. Each finding has a reproducing test.
- **Security review fixes, second wave** *(shipped v3.17.725)* — rate limits count each visitor behind the <!-- f:51.74 -->
  trusted proxies instead of one shared bucket (public lead form and every per-address limit); public
  survey and unsubscribe links are throttled per address and per link; a satisfaction survey says when it
  was already answered and limits changes; ticket attachments (uploads and inbound e-mail) take their type
  from the extension, must match it in content and may not hide an executable or HTML in the name.
- **Security review fixes, third wave** *(shipped v3.17.727)* — a re-delivered alert never lowers its <!-- f:51.75 -->
  severity; security auto-tickets join an open ticket for the same customer, device and title and are
  capped per source per hour; unsigned webhooks are listed on the Security Overview; workflow assign and
  watcher actions apply the routing engine's customer authorization; creating from Global View uses the
  picked customer and only reachable ones; website monitors show their customer, are scoped on the detail
  page, and report failed checks in plain words.
- **Technician write access and backup server addresses** *(shipped v3.17.728)* — technicians without the <!-- f:51.76 -->
  administrator staff flag write by their global role within their customer scope (Global View create
  works); backup server requests go through the outbound-address guard, with a staff-only, audited
  per-connection opt-in for private addresses.
- **Security review fixes, fourth wave** *(shipped v3.17.729)* — process detail in Global View and dashboard <!-- f:51.77 -->
  widget changes check the record's customer; the asset API stays in reach without a selected customer;
  the legacy importer's requests are address-guarded; bulk upload logs counts only; CORS limited to the
  API and off in production.
- **Workflow re-entry and charge limits** *(shipped v3.17.732)* — a running rule is not started again by its <!-- f:51.78 -->
  own ticket save, one ticket event runs at most 50 actions, and `create_charge` bills a ticket once per rule.
**Added 2026-11-20 (platform audit; P0 unless noted):**

- **51.20 Security playbooks behind approval (SR-37)** *(shipped v3.17.737 — playbooks run only after approval unless `auto_run` is switched on per playbook; the workflow-rule step reports "not supported" or "refused", never ok)* — remediation playbooks off by default or
  behind an approval, the `run_workflow_rule` step either runs the rule or is removed, and the rule lookup
  checks the incident's customer. Tests: a forged alert sends no mail; a rule from another customer is
  refused.
- **51.21 Remove the dead GraphQL module (SR-20)** *(shipped v3.17.737, with SR-35/SR-36 comments and an unsigned-webhook test)* — with a URL-resolver test.
- **51.22 Throttling on public quote-signing and satisfaction-survey endpoints** *(shipped v3.17.737)*.
- **51.23 Workflow rule visibility by customer scope** *(shipped v3.17.738 — rules and the flow pages follow the technician's customer scope; editing needs `psa_manage_workflow_rules`; rules for every customer are read-only to restricted technicians)* — technicians restricted to some customers
  see and edit only those customers' rules; rule editing checks the roles registry (64.8).
- **51.24 Concurrent ticket routing on SQLite** *(shipped v3.17.824)* — a routing concurrency test failed once with
  "database table is locked" on a loaded machine. Cause: the default test database is in-memory with a shared cache,
  where a conflicting writer fails at once instead of waiting; the test's skip check read the setting before the test
  database existed. A file-backed database queues writers (BEGIN IMMEDIATE, busy timeout), so production routing is
  unaffected. The test now decides at run time and allows enough lock retries on the shared-cache database.
- **51.79 Customer portal permissions as explicit grants** *(shipped v3.17.888 — new portal users see only their own
  tickets and file / reply through the Ticket Contributor add-on; organization-wide tickets, approvals and agreement
  evidence need a customer role or the Organization Ticket Viewer, Request Approver or Agreement Evidence Viewer
  add-on; simple Owner / Admin keep all five, Editor keeps the organization's tickets, filing and replying, Read-Only holds
  none; enforced in every
  portal view, the request picker and lookups, the mobile API and every ticket count; `manage.py
  portal_access_impact` impact report (text / JSON) with `--apply`, `--restore` and `--revert`; the upgrade migration
  keeps existing portal users' filing and replying, portal administrators' organization-wide access and named
  approvers' approvals (Named Approver add-on) as recorded, reversible grants; not yet run against a production database copy)* — portal
  defaults to own tickets, explicit grants for everything else, an impact report for existing memberships and a
  documented, reversible migration (docs/ROLES_AND_ACCESS.md, "Customer portal permissions").

**Added 2026-12-09 (security findings register, `docs/security/FINDINGS_REGISTER.md`; findings still open after
reconciling every historical review against the code):**

- **51.85 API key per-resource scopes (SR-34)** *(shipped v3.17.893 — `APIKey.resource_scopes` (api 0008):
  `api/resources.py` names ten resources (tickets, assets and hardware, documents, contacts, customer records,
  customers, tags, sales leads, billing, vault) with read or read-and-write each; `api.authentication.establish`
  refuses a limited key outside them (audited, 403) after the level check, and every endpoint that accepts a key
  names its resource — one that names none is refused to limited keys; new keys from the form start with read on
  everyday records, vault, billing and leads off; existing keys stay unrestricted until "Limit this key" is ticked
  on Edit; create, edit (audit written first), list and rotation carry the scopes; `api.tests_resource_scopes`
  walks the URL patterns for unmapped endpoints)* — an API key can be limited to resources (tickets,
  assets, documents; vault off by default) on top of its organization reach and level; existing keys keep their
  current behaviour until edited. Test: a key with tickets read only is refused on vault, invoice and asset
  writes.
- **51.86 Total deadline for guarded outbound reads (CR-M2 residual)** *(shipped v3.17.892 — `core/safe_http`
  enforces the total deadline at the socket: every socket a guarded connection opens or reuses is shut down when the
  wall-clock deadline passes, so `fetch_public_url` stops a dripping server at `total_timeout` (redirects included);
  `guard_session(..., total_timeout=N)` gives any guarded session the same bound and raises a `requests.Timeout`
  subclass; outgoing webhooks use 30 s; defaults otherwise unchanged)* — `core/safe_http` checked its
  total deadline only between body chunks, so a server that drips bytes inside one chunk could hold a worker past
  the deadline; apply the wall-clock deadline used by the Connect transport to every guarded request. Test: a
  dripping local server is cut off at the deadline.
- **51.87 Throttles on network discovery collector endpoints (SR-12 residual)** *(shipped v3.17.892 — per real
  client address and per hashed collector key on both endpoints, counted before the key is looked up or the body
  parsed (a key sent in the body is counted once parsed); over the limit returns 429 with Retry-After and records
  no check-in, scan hand-over or import)* — per-address and
  per-key limits on `collector/config/` and `collector/results/`, as the script upload endpoint already has.
  Test: requests over the limit get 429 and change nothing.
- **51.88 Cut-over for unsigned security webhooks (SR-08 residual)** *(shipped v3.17.892 — a "Require signatures from" date on each security vendor connection and SIEM endpoint, set by staff who manage connections; empty on upgrade so nothing changes until it is set; before the date token-only posts are still accepted and the connection form, the connection and endpoint lists and the Security Overview warn with the date; from the date unsigned posts are refused with the generic response and counted; setting, changing or clearing the date is audited)* — vendor and SIEM connections
  created before signatures were required still accept token-only posts; offer a dated switch to required
  signatures, warn before the date, audit the change. Test: after the cut-over an unsigned post is refused.
- **51.89 Offline security tests repaired or retired (REG-01)** *(shipped v3.17.892 — `security_tests/` retired; its
  checks run as Django tests: `vault/tests_reveal_permissions.py` (reveal permission per customer, parent customers,
  personal owner, disabled admin, global role; all six browser secret paths refuse a read-only member before
  decrypting; web TOTP and QR return 403 on a denial or empty decision and 503 on a policy outage),
  `api_mobile/tests_reveal_fail_closed.py` (mobile reveal: read-only 403, policy outage 503, empty or denying decision
  403, never decrypted), three proxy-chain cases added to `core/tests/test_client_ip.py`, and the v3.17.650 hashing and
  role-default checks moved to `accounts/tests_release_650.py`; the authorization-inventory workflow runs them in CI)* — 11 of 16 tests in
  `security_tests/test_vault_and_proxy.py` error against the current permission code and CI does not run them;
  move the mobile reveal fail-closed checks into Django tests and run them in CI, or retire the file.
- **51.90 RMM data follows one customer and device rule everywhere** *(shipped v3.17.888 — `integrations/rmm_visibility.py` scopes devices, alerts, software, device maps and every count built from them before counting: the device lists, alert and software pages, device detail and console link, both device maps (the global one returned every customer's device locations to any staff member), the connection page and ownership review, the global and customer dashboard widgets, search and the command palette, recent devices, My Work panels, the client workspace RMM tab, asset list RMM columns and filters, the asset and ticket RMM summaries, the Device Workspace and its events, customer operations (customer users with `integrations_view` got alert texts), the software compliance report, the MDM device report and CSV, RMM-sourced events and the RMM health-score signals; effective customer reach (`integrations_view` grants or a live technician-access assignment), parent/child customers, explicit denies and deny overrides (a deny at a parent now also covers its subsidiaries, in the decision engine too), containment, single-customer connections and unresolved ownership, re-read on every request; the generate-profile document no longer copies RMM data for users who can't see it; compliance evidence packs follow the staff member's client scope. Audit: `docs/plans/security/TENANT_SCOPING_AUDIT_2026-12.md`)* — customer and device permissions applied before rows, summaries or counts are returned, with a tenant-scoping matrix test.
  - *(fixed v3.17.914 — found by cross-peer scenario s14 on 2026-12-20: assets created from an RMM device were stored with the types 'computer' and 'network', which are not asset types, so a synced workstation never counted as a standard workstation for read-only diagnostics. Workstations, desktops and laptops now keep their class and a network device is 'other' until classified; owner decision 2026-12-21: the upgrade converts existing 'network' assets to 'other' and 'computer' assets to 'workstation' (assets 0032; only those two invalid values change).)*
- **51.91 Remaining tenant-scoping gaps from the December 2026 audit** *(shipped v3.17.893 — platform rights (platform-owned connections, unassigned data, mappings, owner choices) need the integrations flag to reach every customer; a technician limited to some customers opens in Global View, for view and sync only, the connections owned by those customers (`integrations.ownership.platform_scope`); security alerts, incidents, Threat Overview, the Security Overview, the security report widgets and the mobile dashboard follow the alert's customer (`client_org`, else the owner); vendor connections, SIEM endpoints and rules pinned to a customer need that customer in reach; customer and owner pickers list only customers in reach and the owner is chosen, never the first organization row; the Integrations page customer picker lists the customers the technician may select; decision: a membership outside a technician's client scope no longer opens Customer 360; report "delayed events" rows from RMM alerts follow the viewer's RMM rule)* — platform connections in Global
  View (Microsoft 365 tenant data and other connection pages) for technicians limited to some customers; security
  alerts, incidents and the Security Overview scoped by the alert's customer (`client_org`, else the owner) instead of
  the owning tenant; owner and customer pickers for new security connections; the Global View customer picker on the
  Integrations page; deciding whether a membership outside a technician's client scope opens Customer 360; report
  widget event sources by the viewer's RMM rule. Details in `docs/plans/security/TENANT_SCOPING_AUDIT_2026-12.md`.
- **51.93 Vault changes require a durable audit record (mobile, web and API)** *(shipped v3.17.895 — CS-1212-02: mobile create, edit, rotate and asset link/unlink, REST create/update/delete and web create/edit/delete, breach check, Bitwarden import and access-rule changes write their audit entry in the same transaction as the change (`audit.guard.require_audit` / `audited_change`); when it cannot be written the change is rolled back, the caller gets a 503 with a generic message, administrators are alerted through `audit.health` and nothing secret is logged; mobile reveal refusals and policy decisions are recorded or reported instead of silently dropped; audit rows carry field names, never values; the external audit copy (94.1) is the outbox: committed rows only, retries with backoff, `chain_seq` as idempotency key)* — personal (My Vault) notes are not audited yet.
- **51.97 Audit personal vault notes** *(shipped v3.17.903 — My Vault create, edit, delete and every content view write a durable audit entry in the change's own transaction through `audit.guard.require_audit` (`personal_vault_create` / `_update` / `_delete` / `_reveal`, object type `personal_vault`, the item id and field names only, never the title or the content; `content_changed` on edits); when the entry cannot be written the change is rolled back and answered 503 (`vault/tests_paths_web.py` PersonalVaultPathTests))* — `personal_vault_create`, `personal_vault_edit` and `personal_vault_delete` write no audit entry. Add durable entries (names only, never values) in the change's transaction, as 51.93 did for the shared vault. Found while fixing 51.93.
- **51.98 Durable outbound webhook delivery for vault events** *(shipped v3.17.903 — `password.*` and `vault.*` events are written to a stored outbox (`core.WebhookOutbox`, core 0158) in the same transaction as the change, one row per subscribed webhook, tried right after commit and then by the scheduler (`webhook_outbox` task every minute, `manage.py webhook_outbox`): claimed with a five-minute lease so two workers never send one row, retried with backoff from 1 minute to 24 hours, given up after 9 attempts and kept 90 days; a switched-off webhook cancels its rows; every attempt carries the same `event_id` (body and `X-Webhook-Event-Id`) and the event's own timestamp so a receiver can drop a repeat; payloads stay metadata only (`core/webhook_outbox.py`, `core/tests/test_webhook_outbox.py`). Other events kept the in-memory path until 59.19)* — `password.*` webhooks are queued in memory after commit and are lost on a restart. Deliver them through a stored outbox with retry and idempotency. (The audit trail's external copy, 94.1, is already durable.) Found while fixing 51.93.
- **51.94 Support workflow proposal refresh: short transactions, idempotent, safe under concurrent requests** *(shipped v3.17.895 — the two-app run (s12) hit "database is locked" and then TransactionManagementError: refresh held one transaction around Rem0te's HTTP poll and its writes and kept querying after a lock error inside it. Rem0te is now polled with no transaction open; every change to a run (refresh, propose, manual steps, diagnostic, cancel, monitoring recovery) is worked out from a fresh, locked copy and saved in one short transaction (`psa/support_workflows/engine.py` `_locked`); ticket notes follow the commit (`on_commit`); a repeated or concurrent refresh or recovery finds the state already advanced and adds no second note, history entry or proposal (a replayed propose with the same request key is one proposal); only SQLite lock contention is retried, as a whole unit, outside a caller's transaction, a bounded number of times with backoff; other database errors go to the caller)* — support workflow writes safe under concurrent requests and peer webhooks.
- **51.96 One open Rem0te proposal per device across request keys** *(shipped v3.17.903 — an open Rem0te action proposal holds a unique lock for its pairing, computer and catalog action (`RMMRequest.open_proposal_lock`, psa_ai 0014); two requests created at the same moment with different request keys race on that unique column, so the second is refused (409, naming the open request's ticket) before anything is sent to Rem0te, on every database; a proposal that is no longer open gives the lock up to the next one; a replay of the same request key is still the original (`psa_ai/tests_rem0te_51.py` OpenProposalLockTests). One open proposal per computer and action, as the existing check: different catalog actions on one computer stay possible, and Rem0te's own `ACTION_PENDING` still applies)* — `rmm_actions._refuse_duplicate_proposal` checks for an open proposal and then creates one in a separate step, so two proposals with *different* request keys sent at the same moment can both reach Rem0te. Run-level attach is already safe (the second gets 409); the remote side needs a per-device lock or a unique open-proposal constraint. Found while fixing 51.94.
- **51.92 Legacy unrestricted API keys: review, guided migration and retirement (CS-1212-01)** *(shipped v3.17.895 —
  `api/legacy_keys.py`, `api/legacy_views.py`, api 0009: the Legacy unrestricted keys page (`/api/keys/legacy/`;
  superusers see every key, key managers their customers' keys) lists owner, customer, created, last used, expiry,
  review status, resources seen and the clients that used each key, by prefix only; calls with an unrestricted key
  are counted per endpoint pattern and read / write (`APIKeyUsage`, last address and user agent, no secrets) and
  older calls are read from the audit log; the suggested scopes are prefilled for the administrator to adjust and
  approve, audited with who, before and after; review with a reason every `APIKeyPolicy.review_days` (90), overdue
  keys flagged on the page and in the system warnings; expiry and rotation from the page; retirement off by default,
  warn only (`Warning` / `Deprecation` headers) or retire on a future date (`Sunset`, then 403 and an audit entry);
  new keys from the form start with no resources and need an explicit choice (replaces the 51.85 default of read on
  everyday records); a URL-pattern walk checks every key endpoint declares a resource or is refused)* — existing
  unrestricted keys move to granular scopes through a reviewed, audited workflow instead of a silent revoke, with
  an optional retirement date.
- **51.110 Rem0te contract ticket-rmm-v1 revision 3 understood and validated (revisions 1–3 supported)** *(shipped v3.17.897 — the scheduled cross-peer leg against Rem0te main failed because Rem0te reports revision 3 since 0.158 while Clientst0r implemented 2 and only tolerated revision 3's fields. The contract is copied from Rem0te 0.194.3 (revision 3; identical to 0.158.0) with `rev2/` keeping the revision-2 capabilities schema; a peer is validated against the revision it reports first, so revision-2 peers are checked exactly as before and a revision-3 document strictly; a document claiming an older revision with newer fields, or a newer peer that does not match revision 3, is refused (`CONTRACT_MISMATCH`), never crashed; a peer above revision 3 is used as revision 3 with a warning. `integrations/rem0te/schema.py`, `pairing.py`, `contract/PIN.json`)*
- **51.111 Capability negotiation with revision-3 Rem0te peers** *(shipped v3.17.897 — `negotiated_revision` = the lower of Rem0te's revision and 3, kept through an outage; with revision 3 Clientst0r offers analysis and catalog actions only when Rem0te's `capabilities` list includes them (no list, or a check stored before upgrading = `features` decide, as in revision 2); handoff, read-only diagnostics and remote launch stay unoffered for Rem0te because Clientst0r does not call the revision-3 routes yet; job and action-proposal POSTs carry `Idempotency-Key` equal to the body key for revision-3 peers only, with wording for `IDEMPOTENCY_KEY_MISMATCH` and `REQUEST_ID_CONFLICT`. The in-process fake Rem0te speaks revisions 2 and 3)*
- **51.112 Cross-peer matrix: revision-2 baseline, revision-3 latest, Rem0te main** *(shipped v3.17.897 — `PIN.json` `tested_releases`: baseline 0.68.0 (revision 2), latest 0.194.3 (revision 3, the vendored contract), main non-blocking; each leg passes the revision its Rem0te must report (`EXPECT_CONTRACT_REVISION`), s1 keeps the revision-2 check for the baseline and checks negotiation, strict validation and offered capabilities for revision 3 and for whatever main reports. Recorded in `INTEGRATION_COORDINATION.md` §16)*
- **51.113 Use Rem0te's revision-3 routes from the ticket panel** *(shipped v3.17.914 — handoffs (P7), read-only diagnostics (P2) with their signed events (P3, pushed to /events or read by the scheduler) and remote control launch links (P6) shipped v3.17.903 behind the negotiated revision 3 and Rem0te's `capabilities` list (`rmm_handoff`, `diagnostics_readonly`, `remote_control`; view-only never offered), built against the vendored contract and tested with the in-process Rem0te (`integrations/rem0te/routes_r3.py`, `psa_ai/tests_rem0te_51.py` Revision3RouteTests, Revision3RoutesOffTests); 2026-12-15: behind the install setting "Use Rem0te revision-3 routes (after the cross-peer test)" in Settings → RMM → Rem0te setup, off by default and audit-logged when changed — off is the earlier behaviour exactly, and the switch stays off until the cross-peer test with a real Rem0te passes; v3.17.914: fix referrals without a catalog action (`POST /fixes`, P4, recorded by Rem0te as a staff note; an answer that is not a referral is refused; a fix with a catalog action still uses action proposals) with their signed events (P5, verified, bound, applied once; pushed or read back from `/fixes/{id}/events`), and the computer summary (P10: read only when a technician asks, `computers:read`, validated, never stored, audited) — in-process Rem0te tests `psa_ai/tests_rem0te_51.py` Revision3FixReferralAndSummaryTests; cross-peer scenario s14 (`scripts/e2e/cross_peer/revision3_routes.py`) covers all revision-3 routes and passed 2026-12-21 against Rem0te's pinned release ec74c65 (160 checks, 0 failed) and Rem0te main (s14 passed; s12 has the known passkey enrolment failure on main); the harness stands in for the computer's agent on the diagnostic run, as Rem0te's own suite does; the setting stays off by default — switching it on is the administrator's choice)* — diagnostics (P2/P3), fix referrals (P4/P5), remote launch links (P6), handoffs (P7) and the computer summary (P10) are in Rem0te 0.158+ and vendored, but Clientst0r does not call them, so those actions are not offered for Rem0te. Build each behind the negotiated revision and Rem0te's `capabilities` list, with signed-event handling and a cross-peer scenario first. Found while fixing 51.110.
- **51.114 Analysis availability honours what Rem0te offers** *(shipped v3.17.903 — "Analyze ticket" and model comparison are unavailable, with the reason shown, when the paired Rem0te does not offer analysis: `features.ticket_analysis` off (any revision) or `analysis.jobs` missing from a revision-3 `capabilities` list (`psa_ai.services.profiles.processor_offers_analysis` reads `pairing.advertised()`); nothing is sent to Rem0te; revision-2 behaviour and other providers unchanged (`psa_ai/tests_rem0te_51.py` AnalysisAvailabilityTests))* — the ticket analysis button is offered for any compatible Rem0te pairing; it does not check `features.ticket_analysis` (any revision) or `analysis.jobs` (revision 3), so a Rem0te that does not offer analysis refuses the job after it is sent. Gate availability on `pairing.advertised()`. Kept separate so revision-2 behaviour is unchanged in 51.111. Found while fixing 51.111.
- **51.95 Vulnerability remediation tickets and the Threat & Exposure export stay within the customer** *(shipped v3.17.895 — `Vulnerability.create_remediation_ticket` lists only the target customer's affected assets (a global vulnerability matched assets at every customer and named them, with their customer, in one customer's ticket) and returns the open ticket for the same vulnerability and customer instead of creating another; the Threat & Exposure dashboard CSV export writes through `core.csv_safe`, so user-entered names cannot inject spreadsheet formulas. Found by the Phase 119 audit)*
- **51.125 Fewer database queries on the busiest pages** *(shipped v3.17.897 — measured per page with a query-capturing probe on the page-budget fixture: the audit trail reuses the client the request already resolved instead of reading it again on every logged request; read-only settings reads on Customer 360, the asset pages, My Work, customer operations and pulse go through the per-request copy (`SystemSetting.get_settings_for_request`); the dashboard reads the profile the request already holds and counts "My open tickets" once for the KPI and the My queue panel; the Integrations page reads the UniFi, Omada and Grandstream links in one query; the ticket page's prepaid forecast reads an agreement's block balances once instead of once per pending time entry (`dict.setdefault` built its default on every entry); Ready for Billing does not re-read the ledger accounts it just read; the dispatch board's skill ranking reuses the board's technician list; a customer user's first client is chosen in one query. Page budgets in `core/tests/test_page_budgets.py` lowered to the new counts)*
- **51.126 Deprecated and removed APIs replaced** *(shipped v3.17.897 — `django.utils.timezone.utc`, removed in Django 5, was still used for naive times in the mobile location ping and time entry endpoints, the Connect certificate check and the Rem0te capability recheck, so a timestamp without an offset raised an error (500 on the mobile endpoints); they use `datetime.UTC`. PyMuPDF is imported as `pymupdf` (the `fitz` name is deprecated). Tests stop storing bare dates in date-time fields)*
- **51.127 Hot-path functions split into smaller units** *(shipped v3.17.897 — behaviour unchanged, covered by new characterization tests: client resolution on every request (`core.middleware.CurrentOrganizationMiddleware`, complexity 32), the ticket list filters and ordering (`psa.views._ticket_list_params`, `_order_ticket_list`), the asset list filters and dropdown choices, and the sidebar build (`core.navigation.primary_nav`). The command palette search was left as it is: split into helpers it hides its customer scoping from the authorization inventory's detector)*
- **51.128 Remaining lint backlog in production code** *(partial — v3.17.903: unused imports (F401, 459) and unused variables (F841, 87) cleared from production code with ruff 0.17.7: re-exports kept as explicit `as` aliases or a reasoned noqa, the optional CORS import became a find_spec check, removals checked against mock targets and imports elsewhere, makemigrations and the authorization inventory unchanged except one AI-caller record that listed a scoping helper the module imported but never used; CI now blocks new F401/F841 in production code; v3.17.914 — UP and PERF101 safe fixes in the integrations, psa_ai, locations and agit8or_connect production code (agit8or_connect at its 3.10 floor), files other open branches edit skipped, the typing imports they left unused removed. Remaining: C901 (see 117.136), PERF and UP in the other apps, left for app-by-app work because a tree-wide rewrite would conflict with every open branch)* — after 51.125–51.127, production code (tests, migrations and vendored code excluded) still has 455 unused imports (F401), 86 unused variables (F841), 770 complexity warnings (C901), 317 performance suggestions (PERF) and 2,055 upgrade suggestions (UP). Clear them app by app alongside other work on those files, keeping re-exports, side-effect imports and the imports the authorization inventory reads as scoping evidence (`scripts/security/authz_inventory.py`), and regenerate the inventory in the same change.
- **51.140 Dependency maintenance, December 2026: GitHub Actions and the hash lock** *(shipped v3.17.896 — the six action updates from Dependabot PR #228 (CodeQL init/autobuild/analyze/upload-sarif 4.39.3 → 4.39.5, setup-node 7.1.0 → 7.2.0, harden-runner 2.22.4 → 2.24.0; minor releases, no input this repository uses changed) applied, still pinned to full commit SHAs checked against the release tags; `requirements-lock.txt` regenerated with `scripts/lock_requirements.sh` inside the existing ranges, which moves only filelock 4.5.0 → 4.5.2 (patch); two regenerations are byte-identical and the three locks install with `pip install --require-hashes` into a fresh venv; pip-audit (ranges, floors, each lock) and OSV-Scanner report 0 known vulnerabilities before and after)* — actions and locked dependencies current without new packages.
- **51.141 Python 3.13 container base (Dependabot PR #227)** *(shipped v3.17.907 — the Dockerfile's builder and runtime stages move to `python:3.13-slim-bookworm` pinned by digest (sha256:f0fa218d…, CPython 3.13.18, still Debian 12 for the MariaDB client tools); the authorization inventory CI job runs on 3.12 and 3.13 (matrix, fail-fast off). The hash locks are unchanged: compiled on 3.13 they resolve to the same package set (only newer patch releases), and they install on 3.13 with `--require-hashes` and the build-dependency constraint; mysqlclient 2.2.8, python-ldap 3.4.8 and maxminddb 2.6.2 publish no Linux 3.13 wheels and build from source against the system headers (the image's builder stage has them), everything else installs from wheels. Full suite on CPython 3.13.18 (SQLite, --parallel 4, 2026-12-16): 15441 tests, no failure specific to 3.13 — the one remaining failure (rack scope, `RackDeviceAssetScopeTests.test_can_rack_a_descendants_asset`) also fails on 3.12; `AdvisoryMatchMigrationTests` ran on its own (passes, 42 min, about 11 GB peak memory); the authz inventory check passes on 3.13. Earlier audit notes (a tokenize error in `core/tests/nav_landing_routes.py`, content-type FK errors) did not reproduce with all locks installed and a fresh test database. Not run here: the 3.13 image build and its Trivy scan (no Docker on the dev host) — they run in CI on the next push. Verified 2026-12-16 in CI on the release commit a0acbe45b (docker-image run 49788104201): the 3.13 image build, the blocking Trivy image scan, the cosign signature check and the installed-dependency audit passed. Dependabot now proposes only patch releases and digest rebuilds of the base image, never a jump to another Python minor or major version (`.github/dependabot.yml` ignore rule, after it opened 3.13 → 3.15 PRs))*
- **51.115 Secret scanning detects again; gitleaks ignore entries are single reviewed findings** *(shipped v3.17.896 — `.gitleaks.toml` defined no rules (a custom config without `[extend] useDefault = true`), so every Gitleaks run, in CI and the weekly full-history scan, reported "no leaks found" whatever the history held; it now extends the built-in rule set. The six `.gitleaksignore` lines (file:line and wildcard forms) were invalid in gitleaks 8.30 and ignored; they are replaced by the fingerprints (`<commit>:<file>:<rule-id>:<line>`) of the 227 findings the restored rules report over 2,861 commits, each reviewed as a test fixture, published test vector, documentation placeholder, removed build cache or pattern false positive, grouped under its reason; the whole-file path allowlist and the broad `example` pattern are gone. Full history: 0 leaks, 0 invalid entries)* — Gitleaks runs with its rules again.
- **51.116 Scanner exceptions revalidated against the current code, with a generated register page** *(shipped v3.17.896 — every register entry (`.github/security-exceptions.toml`) and in-code suppression rechecked with Bandit 1.9.4, Ruff 0.17.7, Semgrep 1.184.0 (CI rule sets), Trivy 0.77.0 and Gitleaks 8.30.1: obsolete entries removed (the migration that no longer sets file modes), fixed findings' entries removed, an over-counted Semgrep entry reduced to its one finding; reviewed Semgrep warnings from code scanning documented in place with rule and reason (owner-only 0o700 directories, a `next` field checked by the same-site helper); `docs/security/SCANNER_EXCEPTIONS.md` lists every exception with tool, rule, location, reason, owner and expiry and is generated by `scripts/ci/scanner_exceptions_doc.py` (a test fails when it is stale); no scanner rule disabled and no path excluded)* — one readable register of accepted findings.
- **51.117 Fixes from the scanner triage** *(shipped v3.17.896 — the Office live-check tool parses document XML with defusedxml (entity declarations refused); the hardware catalog import names its safe YAML loader explicitly; the permission registry's integrity checks raise instead of `assert`, so they also run under `python -O`; the SLA recompute page redirects through the same-site check; the Threat & Exposure scope selector navigates only to same-site paths (`//host` refused); the offline analysis image declares that it has no health check)* — confirmed scanner findings fixed in code rather than registered.
- **51.118 CodeQL register entries and open code-scanning alerts revalidated with a local CodeQL run** *(shipped v3.17.903 — CodeQL 2.27.7 (bundle checksum-verified) run locally with the code-scanning suites and the workflow's path filters on the merged tree (main v3.17.901 + the vault programme): 124 Python and 9 JavaScript results compared with the 45 CodeQL register entries and the 68 open alerts. Register: 43 entries still match a local result (most with no open alert were dismissed in GitHub, not fixed), 1 removed (psa_ai/services/secret_scrub.py no longer reported), 2 counts raised after review (mobile ticket and checklist payloads: CodeQL's cross-module flow from exception messages stored in model fields). Fixed instead of registered: a quadratic version-constraint pattern in threat_exposure/intel/correlation.py, a vault log line that named the revocation reason, and three vault access-review redirects built from request.path (now reverse()); hardened and registered: the dashboard's Leaflet URLs and the network scope switcher (same-origin only). Not registered, and not blocking: the medium-severity py/stack-trace-exposure results (about 30, curated domain-error messages) and high-severity results in test code)* — 23 CodeQL register entries have no open alert on main (fixed, moved or dismissed in GitHub) and about 20 open alerts (mostly `py/stack-trace-exposure` in api, vault, api_mobile and pricing views; three in test code) are not in the register. Needs a CodeQL database of the current tree to tell fixed from dismissed before removing or adding entries. Found by 51.116.
- **51.119 Offline analysis image runs as a non-root user** *(shipped v3.17.903 — `.oss-scanner/Dockerfile` installs dependencies as root, then copies the checkout as user `reviewer` (uid 10001) and runs everything after (the generated .env, migrate, collectstatic, the smoke tests) as that user; the Trivy DS-0002 register entry is removed; not built here (no Docker access), the next image scan confirms)* — Trivy DS-0002 on `.oss-scanner/Dockerfile` stays accepted in the register until 2027-06-10: the throwaway review image runs as root. Add a non-root user owning `/src` once the review tooling is confirmed to work without root (base-image updates belong to the dependency phase). Found by 51.116.
- **51.100 Equipment model editing works again** *(shipped v3.17.896 — `assets.views.equipment_model_edit` used `EquipmentModel` without importing it, so every edit page and save raised a server error; the import is in place and create, edit, detail, list and both JSON lookups are covered by regression tests, with customer users still refused. An invalid `# noqa` directive on `asset_api_detail` is now a plain comment)*
- **51.101 AI floor plan generation files its records under the right customer (OPTIONAL AI)** *(shipped v3.17.896 — `locations.views.generate_floor_plan` referenced an undefined `organization` and passed fields the models do not have, so every generation failed. The floor plan belongs to its location; the docs diagram is filed under the location's owning customer (the same customer whose role flags are checked), or, for a shared location, under the selected customer once the user holds the same flags there; Global View on a shared location is refused before anything is written. Regeneration reuses the floor plan's own diagram and keeps the replaced drawing as a diagram version; an unrelated diagram with the same name is never overwritten. Still gated by `psa_ai_enabled`)*
- **51.102 Autotask ticket statuses map from the connection, the instance picklist, then defaults** *(shipped v3.17.896 — the status map repeated the key `5` three times, so only its last entry survived. A status now comes from the connection's own `field_mappings["ticket_status_map"]` (kept as configured), then the labels of the instance's ticket status picklist (fetched once per sync, cached for an hour), then Autotask's out-of-the-box values (1 New, 5 Complete, 7 Waiting Customer, 8 In Progress); anything else is treated as an open, new ticket and logged once with the numeric value only)*
- **51.103 Static-analysis corrections (undefined names, duplicate keys, redefinitions)** *(shipped v3.17.896 — the duplicate `v2.14.9` release entry in `create_github_releases` is one entry holding the fuller release notes; `connect/source_policy.py` and `psa_ai/services/reply_generator.py` import their annotation types under `TYPE_CHECKING`; `core/sms.py` no longer shadows the Django settings module. `ruff --select F821,F811,F601,PGH004,F632,F841` on production code: F821 6→0, F601 3→0, invalid noqa 1→0, F811 22→21 (the rest are redundant local re-imports, not defects), F841 86 unchanged (dead stores, reviewed, none hides a defect))*
- **51.99 No shared default administrator password** *(shipped v3.17.895 — `install.sh` creates `admin` with a random 24-character password, printed once and saved nowhere; before, every install got the same password, printed by the installer and written in the install docs. Sign-in with that former published password, or the example value the Docker guide showed, is refused on every path (staff, portal, mobile API, Connect) by `accounts.default_password.RefusePublishedPasswordBackend`, with a message naming the shell reset (`manage.py changepassword`); a password validator stops it being set again. The readiness check and system warning (96.1) now say how to reset. Extends 96.1)*
- **51.145 OPTIONAL AI never compares text with stored vault secrets** *(shipped v3.17.896 — the documentation and asset AI guard, Analyze-ticket evidence, AI Troubleshoot and every policy-stack AI call no longer decrypt the customer's vault entries to look for them in outgoing text, and nothing in an AI response, refusal, masked text or redaction count depends on stored values; vault data stays out of AI context because the prompt builders use explicit field allowlists; credential-shaped patterns (private keys, API keys, tokens, "password: …") are still redacted or refused as a second net; `psa_ai.services.secret_scrub` no longer reads the vault. Gated by `psa_ai_enabled` / the documentation AI switch as before)* — AI requests treat stored vault values like any other text.
- **51.146 Bitwarden import stores secrets encrypted** *(shipped v3.17.896 — item notes, card number, CVV, cardholder and expiry, identity data and hidden custom fields go into the entry's encrypted secure notes (reveal-only), never into the plaintext notes or custom-field columns; only the card brand and text/boolean custom fields stay plain; `manage.py vault_reencrypt_bitwarden_imports` moves values left by earlier imports (dry run by default, counts only, `--apply` to write, never run automatically))* — imported secrets readable only through the reveal flow.
- **51.147 Personal vault entries are visible only to their owner** *(shipped v3.17.896 — in every view and API: list, detail, edit, delete, reveal, TOTP, QR code, breach check, reveal requests, Global View, pickers, KPIs, dashboard panels, network-device credential links, the administrator data export and expiry e-mails (sent to the owner only); superusers included. `vault.permissions.personal_scope`)* — tenant/user isolation matrix test.
- **51.148 REST API refuses to move vault entries between customers** *(shipped v3.17.896 — `PATCH /api/passwords/<id>/` with a different `organization` is answered 400; the web app has no move path either, and stored secrets are bound to their customer. Same-customer values and other edits are unchanged)*
- **51.149 Integration connection tests use stored credentials only for the saved endpoint** *(shipped v3.17.897 — changing an integration's address now requires re-entering its credentials: on the PSA, RMM, UniFi, Omada, Grandstream, Microsoft 365, distributor, MDM and backup-server connection screens, AI model profiles (provider, and an Ollama profile's address), SMTP (host, port), LDAP (server URI, also for its connection test) and the off-host backup SFTP destination (host, port), a change to any field that decides where credentials are sent (base URL, host, controller mode, tenant, subdomain, region) makes every stored secret on that screen required again, with a field error and nothing saved otherwise; other edits keep blank secrets as before. One shared helper (`core/credential_destination.py`, re-exported by `integrations.credential_destination`) serves every screen; connection tests and syncs only use the saved connection; each saved address change is audited with the old and new host (never a secret). The accounting and warranty screens take no address input, which tests now pin; tax and payment gateways use fixed provider addresses; an SFTP private key is never sent (key sign-in signs), so only the password must be re-entered)* — stored credentials stay with the address they were saved for.
- **51.150 Dashboard fits one desktop screen** *(shipped v3.17.898 — Global View and client dashboards: the Audit activity panel and its queries are gone (audit log pages unchanged); the client map opens in a dialog with fullscreen from a button on the Active clients figure, and the vendored map library loads only then; one-row header without trail or greeting; key figures in one row of 52 px tiles with full labels, non-zero warning and critical counts emphasised and zero counts subdued; Needs attention is the main panel and shows only whole ticket rows that fit, with the true total, expand and View all; a bottom row of three panels (clients with the most open tickets, monitor health with down / warning / healthy / total and no-data separate from healthy, system status for administrators). Sized by flex/grid and a resize observer, never by hidden overflow, scaling or inner scrollbars; narrow (< 1100 px) or short (< 560 px) windows scroll normally. Saved layouts naming the removed panels are cleaned; Reset to default restores the new layout. Fewer panel requests (Global View 7 → 5); the L2 technician preset shows RMM alerts as its third bottom panel when an RMM is connected and Tasks otherwise)* — fits without page scroll at 1280×720 to 1920×1080 in the browser checks.
- **51.151 File upload type check matches whole extensions** *(shipped v3.17.903 — `files.upload_rules.check_name` and the `/files/upload/` view compare each dot-separated extension segment with the blocked list (`has_dangerous_extension`), so `report.json` is accepted and `x.js.txt`, `invoice.exe.pdf` and `.js.txt` stay refused; directory parts of the name are ignored)* — `files/upload_rules.check_file` refused any
  name that contains a blocked pattern as a substring, so `report.json` is refused because it contains `.js`. Match
  each dot-separated name segment against the blocked list instead, keeping double extensions such as `x.js.txt`
  refused (found 2026-12-13 while building the 119.20 import builder).
- **51.152 Release check: migrations that are quick to apply** *(shipped v3.17.899 — `scripts/check_migrations.py`
  fails a release whose new migrations have more than 40 operations (`--max-ops`) or AddField / AlterField on a model
  another migration of the same release creates, with file:line and a fix hint (fold the field into CreateModel, or
  squash before the release); `--base REF` (default origin/main), `--since-last-release`, `--all`; Django's own
  circular-relation pattern and a `# check-migrations: allow <reason>` marker are accepted; the released migrations up
  to v3.17.898 that break a rule are listed by file and rule in `scripts/check_migrations_baseline.json` (never edited,
  never extended); CI `.github/workflows/migration-check.yml` and `scripts/release.sh` run it)* — v3.17.898's
  threat_exposure 0012 (262 operations, mostly AddField on tables created in the same release) kept the database
  locked for 10+ minutes on SQLite.
- **51.153 Migration rehearsal on a copy before applying** *(shipped v3.17.899 — `manage.py upgrade_rehearse` and
  Rehearse on Settings -> Updates (superuser, audited, rate-limited, its own background process): the revision is
  verified as Apply verifies it, free disk for about 2× the database is checked, the release is checked out into a
  temporary `git worktree` and the database copied into it with SQLite's backup API inside a 0700 directory, `migrate
  -v 2` runs there with the install's virtualenv and a one-hour limit, per-migration times and the total are stored in
  `var/run/upgrade_rehearsal.json`, and the worktree and copy are removed in `finally`; the page shows "Expected
  downtime about N min (rehearsed … against a copy of this database)" with the slowest migrations, or "Could not
  rehearse" / failed / timed out with the reason, never a success it did not see. Optional "Rehearse new updates
  automatically" after the scheduled update check, off by default)* — verified with a stand-in release in the tests;
  not yet run against a real release on a production-size copy.
- **51.154 Maintenance page while the database migrates** *(shipped v3.17.899 — Apply sets a flag file
  (`var/run/maintenance.json`: time, target version, the upgrade's processes) right before `migrate` and clears it
  when the migration finishes or fails and again in `finally`; `core.maintenance.MaintenanceModeMiddleware`, placed
  before sessions and authentication, stats the flag at most once a second per worker and serves a self-contained
  503 "Clientst0r is updating — back in a few minutes" page (auto-refresh 15 s) or JSON
  `{"detail", "code": "maintenance"}` with `Retry-After: 60`, without any database query; `/health/` answers 200 with
  `"maintenance": true`, static files are served; a flag older than 2 hours or whose processes are gone is ignored
  and logged. Pure Django: no web server or proxy change. The Updates page keeps showing progress through it)* —
  dependency install and collectstatic do not lock the database and stay outside the window; effective for upgrades
  from the release that ships it.
- **51.155 Evaluate PostgreSQL as an optional production database** *(planned — conditional, evaluation only)* —
  adopt it only if the evaluation shows it is better for this product; SQLite stays fully supported either way
  (standalone installs), and no code changes until then. Criteria, each measured, not assumed: migration time and
  downtime on a production-size copy; concurrent write behaviour (sign-ins and sessions during long writes);
  backup/restore and off-host backup parity with the SQLite path (verified pre-upgrade backups, restore tests,
  rollback); install complexity for both install paths (`bash install.sh` and `docker compose`); a migration path
  from existing SQLite installs with verified rollback; resource use on small hosts; test-suite compatibility.
- **51.156 Full test suite on MariaDB in CI** *(shipped v3.17.906 — `.github/workflows/tests-mariadb.yml`: the whole
  Django suite against a MariaDB 10.11 service with production settings (strict SQL mode, utf8mb4), split into four
  reproducible shards by `scripts/ci/test_shards.py`, migrations applied and checked against the models, the resolved
  package and server versions written to the job summary; on every push to main, weekly and on demand)* — production
  installs use MariaDB while local runs use SQLite; backend differences (collation, strict mode, row locking,
  transactions) must be caught in CI. First run, 2026-12-15 on v3.17.906, did not complete: parallel workers
  cloned test databases without tables and aborted on unpicklable errors, and the optional packages (LDAP) were missing;
  now eight shards of one process each with the optional lock installed. It found one real bug — ticket activity
  times came back as strings on MariaDB (COALESCE/GREATEST with a bound literal), fixed with a cast on MySQL/MariaDB;
  a complete green run is not recorded yet. Local MariaDB 10.11 and backend fixes (v3.17.907): a user-space
  MariaDB for development (`scripts/dev/local_mariadb.sh`, `docs/LOCAL_MARIADB.md`, 127.0.0.1 only) reproduced the
  second CI run's ~50 failures; fixed in code: connections use the database's collation, so `CAST(id AS CHAR)` compares
  with text columns (billing "is it invoiced" failed with "Illegal mix of collations" on every install created as
  utf8mb4_unicode_ci, `core/db_session.py`); AI budget reservations no longer subtract from unsigned columns
  (`psa_ai/services/budget.py`, error 1690); deleting a parent no longer fails a CheckConstraint because Django nulls
  nullable CASCADE keys first on MariaDB (31 keys on `core.deletion.CASCADE_CHECKED`, no schema change: Office
  revisions, access assignments, event links, ...); support-workflow and routing retries also treat MariaDB deadlocks
  and lock wait timeouts as lock contention; conditional unique constraints enforced (51.159); `install.sh` loads the MariaDB time zone tables when they are empty (without them every date converted to the install's time zone is NULL) and system check `core.W051` warns when a server cannot convert. Tests made
  backend-aware: quoted identifiers, raw SQL with reserved words, row order, file-database concurrency tests on a
  scratch MariaDB database (`core/testing_scratch_db.py`); still SQLite-only with a reason: the multi-process lockdown
  test (copies a SQLite file) and the restore-into-clean-database tests (MariaDB dumps need 151.18). Remaining: a
  complete green CI run. Third CI run (v3.17.907): one test failed on shard 6 — the 0012 migration test's reverse
  migration hit the conditional-unique emulation (error 1072) and its half-migrated schema broke the next class;
  fixed v3.17.908 (51.159).
- **51.157 Faster updates** *(shipped v3.17.907 — steps that cannot get in each other's way run side by side, the
  rest got cheaper; the order verified backup → code → dependencies → migrations → reload, the rollback rules and the
  single database writer are unchanged. Pre-upgrade backup: uploads archived by GNU tar (a leaner tarfile loop when it
  is missing, same `media.tar` format) in a background thread while the database is copied and the keys saved, the
  parts hashed side by side, and verification re-hashes and reads the archive while the database restore test runs;
  vault root key exclusion resolved once per directory. Update script: the migration doctor runs alongside the backup
  re-check (both read-only) and no longer renders model states (same findings on 423 operations compared), collectstatic
  runs alongside `migrate` (files only; both must succeed before the reload, its "Step 4/5" lines are printed after the
  migration so progress and the maintenance page see the old order; a failed migration puts the previous release's
  static manifest back for the still-running old code), the optional steps run in one process
  (`manage.py post_update_steps`, same order and log lines, a failing step warns and the next one runs, GeoIP check in a
  background thread — file and network only), bytecode is pre-compiled through one process pool
  (`scripts/precompile_bytecode.py`; `compileall -j 0` started a pool per package). `upgrade_restore` collects the
  restored revision's static files again. Backup-size estimates count the overlap)* — measured on a disposable copy
  (production-size uploads: 29k files / 440 MB; 12 pending migrations), see the timings below. Evaluated and not done:
  reusing unchanged uploads from the previous snapshot by hard links — it changes the snapshot format that older
  releases' restore, export/import and off-host copies read and makes retention's size accounting wrong, for little
  gain once archiving takes seconds. Migrations stay sequential; nothing runs beside them that writes the database.
  Timings (disposable copy, host busy with other test runs; two runs each, before → after): pre-upgrade backup
  create 40.8 s → 5.6 s and verify 13.1 s → 4.9 s; checks before the migration 44–55 s → 14 s; collectstatic
  8–9 s → hidden behind the migration; optional steps 47–58 s → 12 s; bytecode 10–11 s → 2 s; whole update script
  224–279 s → 150–165 s, of which the migrations themselves (unchanged) took 108–138 s.
- **51.158 Fast fresh install on MariaDB** *(first speed-up v3.17.907: `manage.py migrate` keeps one
  cache of the swappable-model lookup that Django otherwise empties on every model a migration state renders
  (`core/migration_speed.py`, same plan, operations and SQL); measured on a local MariaDB 10.11, fresh database, same
  host: 64 min 35 s before, 48 min 41 s after (sum of per-migration times 3 861 s → 2 898 s; slowest
  threat_exposure.0012 541 s → 417 s). Profile: nearly all of the time is Python re-rendering migration state
  (~880 related models), not database work)* *(shipped v3.17.914 — squashed migrations for new installs, owner decision 2026-12-20:
  70 squashed migrations (`replaces = [...]`, generated by `scripts/dev/squash_migrations.py`) stand for 823 of the
  827 original migrations of 55 apps; a new database applies them, a database that applied the originals keeps them
  and Django only records the squashed ones as applied, a database part way through a range continues with the
  originals. No historical migration was edited or deleted. Ranges are cut per app so the graph stays acyclic for new,
  up-to-date and part-way databases; data steps are the original RunPython operations imported from the original
  files, in their original place; between two data steps the new models are created by one
  `core.migration_ops.CreateModels` step (one render of the migration state instead of one per model, which was most
  of the time) in their state at that point; `FlushDeferredSQL` runs queued index/foreign-key statements where an
  original migration ended. Rehearsals on disposable databases, 2026-12-20, shared host under load (load average
  5–30, so times are indicative): fresh SQLite 48 min 51 s → 13 min 43 s; fresh MariaDB 10.11 (local, user space)
  51 min 25 s → 15 min 31 s. Fresh install with and without the squashed migrations: SQLite schema identical (940
  tables, 3 563 indexes, column order aside) and every seeded row identical apart from random keys and times;
  MariaDB identical except two index names (a unique index on `vault_webextension_tokens.token_hash` is named
  `token_hash` instead of the historical `token`; `rack_devices.rack_id` uses the leading column of the unique
  (rack, start_unit, face) index instead of a separate one), 70 of 70 conditional unique rules enforced,
  `makemigrations --check` clean. Upgrades: SQLite databases built with v3.17.911 and v3.17.900 code then migrated
  with this code (7 and 49 original migrations applied, squashed ones recorded) have the same schema as a fresh
  install, and the v3.17.900 one is identical, data included, to the same database upgraded with the v3.17.912 code;
  an up-to-date MariaDB database only records the 70 squashed migrations (25 s, schema unchanged); `migrate --check` and
  `showmigrations` clean after each. Tests: `core/tests/test_squashed_migrations.py` (same models as the original
  history; graph for new, up-to-date and part-way databases; CreateModels/FlushDeferredSQL on a database). Not
  verified here: the Docker and native install jobs of the "Install and upgrade" workflow)* *(fixed 2026-12-20, CI
  findings: reversing a `CreateModels` step on MariaDB/MySQL now drops the foreign keys that point at a model created
  later in the step (60 forward references and 9 cycles in the squashed files) before dropping the tables, which
  failed with error 1451; the interrupt rehearsal's half-applied migration and the migration doctor pick the first
  unapplied migration per app as Django's loader sees it (a fully recorded squashed range is applied), instead of the
  first new file)* — a fresh MariaDB database takes 24 minutes (v3.17.905) to over
  30 minutes (v3.17.906) to migrate in the Docker CI job, so a first install looks hung. Measure where the time goes
  and cut it (for example consolidating old migrations for new installs while upgrades keep the full history), with
  the install and upgrade rehearsals proving both paths. The container's start window was raised to 60 minutes
  meanwhile.
- **51.159 Conditional unique constraints enforced on MariaDB** *(shipped v3.17.907 — `core/mysql_partial_unique.py`:
  MariaDB has no partial indexes, so the 70 `UniqueConstraint(condition=...)` rules (one open access review per
  customer, one running timer per user and ticket, one default price book, a vendor id once per customer, ...) were
  not enforced on production installs (check models.W036). After every `migrate` each gets a virtual column
  `IF(<condition>, 1, NULL)` and a unique index led by it, the same meaning as a partial unique index; tables a
  migration alters are released before it and rebuilt after; existing rows that already break a rule are never
  changed or deleted, the rule is reported instead (`manage.py check_conditional_unique`, exit 1 while one is not
  enforced); no-op on SQLite and PostgreSQL)* *(fixed v3.17.908 — migrations driven by a `MigrationExecutor` directly:
  only the `migrate` command sends the signals that release a table before a migration alters it, so the 0012
  re-key migration test (it migrates back to 0011) failed on MariaDB with error 1072 — MariaDB refuses to drop a
  column that a multi-column unique index still names — and left the test schema half-migrated for the next class;
  `mysql_partial_unique.executor_migrate()` does the same release/rebuild around an executor (forward and reverse),
  `core/testing_migrations.py` uses it and rebuilds the test schema when migrating back fails; a reverse plan of a
  `RenameModel` now finds the table under the new name too; a test refuses a bare `executor.migrate()` in the code.
  Verified on a local MariaDB 10.11: the `migrate` command path already released the tables (`migrate
  threat_exposure 0011_intel` and back on a v3.17.907 database, all 70 rules enforced afterwards); the migration test,
  `vault.tests_migration_tools` and this module pass; a forced failure of migrating back rebuilt the schema)*
- **51.160 Migration reversal and advancement regression tests, test-schema recovery** *(shipped v3.17.908 —
  audit 2026-12-16 phase 1: the third MariaDB CI run's three shard-6 errors were one failure and two cascades — the
  0012 migration test's reverse migration stopped half-way (51.159, error 1072), so `manufacturer_id` was gone while
  0012 stayed recorded (1054 in the test's own tearDown) and the next class's serialized-data restore hit the
  missing `intel_dashboard_cache_seconds` column (1054). `core/testing_migrations.py`: `migrate_to()` (executor with
  the emulation handled), `restore_latest_schema()` for tearDown (migrates forward, then compares every model's tables
  and columns with the database — `schema_differences()` — and rebuilds the test schema and fails when either step
  fails), and `executor_migrate()` reconciles the rules again when a plan is interrupted. The reversal test now covers
  one full cycle latest → 0011 → 0012 → latest: existing advisory matches re-keyed with manual status, notes and
  organisation kept, customer data outside the reversed migrations untouched, seeded manufacturer aliases rebuilt
  identically, the settings row kept (a reversed column returns at its default), schema matching the models and every
  conditional unique rule enforced on MariaDB; fresh-install checks (no pending migration, tables match the models)
  run on every engine. No migration was changed)*
- **51.161 Catalog seed checked against its historical models** *(shipped v3.17.908 — `0013_catalog_seed` calls the
  live `threat_exposure.catalog.seed.apply()` with the 0013_catalog historical models; a test runs it against that
  state (inside a rolled-back transaction) so a later change to the seed that names a newer field fails in CI instead
  of on a fresh install or a re-advancement)*
- **51.162 Settings → Updates checks GitHub in the background when its stored answer is old** *(shipped v3.17.920 —
  the page still renders from the stored answer and never waits for GitHub; when that answer is older than five
  minutes, never fetched or predates the last upgrade, the page then asks `settings/updates/refresh/` (POST,
  superusers, 60/h), which checks GitHub at most once per five minutes for every open page together, not while a
  failed check backs off or an upgrade runs, and shows a newer release in the existing "newer build" notice; the
  five-minute poll uses the same endpoint. Before, a release published after the last 15-minute scheduled check was
  not offered until "Check for updates now")*
- **51.163 Settings read only the checkout's own `.env`** *(shipped v3.17.922 — `config/settings.py` loads
  `BASE_DIR/.env` (`DOTENV_PATH`) instead of a bare `load_dotenv()`, which searched every parent directory: a
  development worktree or scratch copy inside an install loaded that install's database name, upload root, API keys
  and feature switches during tests. Installs are unchanged (their `.env` is already next to the code); the upgrade
  rehearsal already writes its own `.env` next to the checked-out code)*
- **51.164 Diagram pictures no longer pile up in uploads and backups** *(shipped v3.17.928 — updates create previews only for diagrams without one, a replaced picture is deleted once no diagram uses it, and `clean_diagram_files` counts or deletes the leftovers; found on an install with 30,000 leftover files, where they took almost all of the backup time)*
- **51.165 Outgoing HTTPS calls with a total time limit work again** *(shipped v3.17.937 — since v3.17.892 the
  total time limit (51.86) copied the connection in a way encrypted connections refuse, so guarded HTTPS calls that
  use the limit failed. The limit now ends the connection below the encryption layer; the tests use a real local
  HTTPS server)*
- **51.166 The total time limit of outgoing calls includes connecting** *(shipped v3.17.938 — the
  limit (51.86) started to count for a connection only once it was open, so a service with several addresses that do
  not answer could take longer than the limit. Every address and every retry now gets at most the time that is left,
  and nothing new starts after it; a name lookup that has already started still runs to its own end)*
- **51.167 One time limit for connecting to the document server** *(shipped v3.17.939)* — all addresses of the office
  document server (`office/net.py`) share one connection time limit, as the other outgoing calls do since 51.166.
  Before, each address got the full limit.
- **51.168 The command that removes imported customers runs without `--rmm` again** *(shipped v3.17.939)* —
  `cleanup_imported_orgs` stopped with an error about a field name when it was called without that option. It now also
  keeps every customer that holds anything of its own (tickets, contacts, contracts, draft invoices and so on, each
  named in the output), and customers without the connection's name prefix, because the import also links customers
  that were already there. `--force` still overrides both, never finalized billing records.
- **51.169 Ticket page reads labor rates once** *(shipped v3.17.939)* — the charges of a ticket looked up technician
  skills, rate cards and the billing rule again for every time entry. Each is now read once per page; every entry still
  gets its own rate.
- **51.170 Map and property services use the key saved now** *(shipped v3.17.940)* — a replaced or removed key applied only
  after a restart, and a failed request wrote its address, with the key in it, to the server log. Found with 59.26.
- **51.171 Every notification uses the mail server from Settings → Email** *(planned)* — several notifications (ticket
  assignments, among others) call Django's plain mail function, which ignores that page and tries a mail server on this
  host. Found with 91.11, which uses the page for the workflow e-mail.
- **51.172 Product name ClientSt0r with the subtitle MSP Operations Platform** *(partial — logos, page titles, footer, About
  page, install prompt, test e-mail and README shipped v3.17.940; the guides and the other pages still say Clientst0r)*

</details>

---

<a id="phase-52"></a>

## Phase 52 — Technician workspace **(L · P1)** [shipped — v3.17.812]
<!-- phase: ws=A area=ticketing deps=51 -->
**Status:** ✅ Complete · **Priority:** P1 · **Workstream:** A. Core PSA & Ticketing · **Area:** Ticketing · **Depends on:** 51

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 52](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-52).

---

<a id="phase-53"></a>

## Phase 53 — Documentation readiness and lifecycle **(L)** [shipped — v3.17.656]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 53](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-53).

---

<a id="phase-54"></a>

## Phase 54 — Guided customer service requests **(L)** [shipped — v3.17.669]
<!-- phase: ws=G area=ticketing -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** G. Customer Portal & Communications · **Area:** Ticketing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 54](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-54).

---

<a id="phase-55"></a>

## Phase 55 — Hardware catalog and visual inventory **(L)** [shipped — v3.17.630]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 55](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-55).

---

<a id="phase-56"></a>

## Phase 56 — Ticket AI Assist and RMM handoff **(L · OPTIONAL AI)** [in progress]
<!-- phase: ws=D view=later deps="57; Rem0te ticket-rmm-v1" next="Remaining Rem0te-side items move with 63.11–63.16" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 57; Rem0te ticket-rmm-v1  
**Next:** Remaining Rem0te-side items move with 63.11–63.16

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

**OPTIONAL AI** — gated by `psa_ai_enabled`, the customer's PSA switch, a customer
AI policy, an enabled model profile and technician access (Phase 57). Clientst0r
owns the ticket UI, AI settings, provider credentials, the inference gateway and
customer replies; a paired RMM (any that implements ticket-rmm-v1; rem0te is the
reference implementation) processes jobs and, in later milestones,
collects approved device evidence and independently approves and runs endpoint
work. Contract: `docs/contracts/ticket-rmm-v1/`.

- **56.1 Ticket-only analysis and drafts** — "Analyze ticket" with a preview of
  the redacted evidence, destination and cost; staff-only facts with evidence
  references, causes, missing information, checks, warnings and editable
  replies; works without a device; "Use reply" never overwrites the composer
  and only Send publishes; the old Approve & Send path and the
  `run_rmm_script` AI action removed. *(shipped v3.17.646 — tested against a
  fixture processor; the rem0te side of the contract is not built yet)*
- **56.2 Model profiles, customer policies and the gateway** — Claude, OpenAI
  and approved on-premises Ollama; company, assigned-MSP or (where the customer
  allows) technician-owned keys, write-only and sealed to the gateway key;
  one economical default; atomic daily budgets; local-only for both processor
  and model; the gateway re-checks job, actor, tenant, profile, evidence digest,
  expiry and budget on every call. *(shipped v3.17.646; isolated worker mode is
  opt-in — the default in-process mode is reported as not isolated)*
  Technicians add their own Claude / OpenAI keys under My Profile → My AI keys,
  usable only by them where the customer allows technicians' keys.
  *(shipped v3.17.648)*
- **56.3 Compare models** — separately permissioned, shows every recipient and
  its cost first, labels disagreements, returns partial results.
  *(shipped v3.17.646)*
- **56.4 Signed integration channel** — mutual HMAC signing, DB-backed nonces,
  delegated short-lived identity, idempotent jobs (409 on a changed payload),
  sequenced and de-duplicated events, polling recovery, outage leaves manual
  work untouched. *(shipped v3.17.646 — Clientst0r side; the recovery poll runs
  every minute from the in-app scheduler since v3.17.648)* Pairing works with
  any RMM provider, the remote tenant is pinned from the RMM's signed
  capabilities answer, and the connection page shows pairing status with a
  Check pairing button. *(shipped v3.17.658)*
- **56.5 Private RMM handoffs, read-only diagnostics and remote launch** —
  targets only from verified same-business associations; "Sent" only on a
  confirmed receipt. *(shipped v3.17.658 — Clientst0r side: Send to
  RMM, advertised read-only diagnostics with staff-only results, remote
  view/control launch; works with AI off; tested against a fixture processor.
  The RMM side belongs to Rem0te and is tracked in its roadmap (owner decision 2026-12-08))*
- **56.7 Rem0te pairing over Ed25519** — Rem0te's own revision of the contract:
  Ed25519 request, response and event signatures, Clientst0r request and
  delegation keys (encrypted at rest, shown with the peers-file entry on the
  connection page), technician delegation tokens bound to the request body,
  the contract pinned to a Rem0te revision with incompatible peers refused,
  specific secret-free Check pairing reasons, and a reversible migration that
  marks HMAC Rem0te pairings for re-pairing. HMAC pairing stays for every
  other provider. *(shipped v3.17.664)*
- **56.8 Rem0te alerts, jobs and action proposals** — Rem0te monitoring alerts
  open exactly one staff-only ticket and the ticket is linked back in Rem0te;
  analysis jobs run through Rem0te with signed results; L2+ technicians
  propose Rem0te catalog actions that Rem0te approves and runs. A cross-peer
  end-to-end run against a real Rem0te (`scripts/e2e/cross_peer/`, CI
  workflow `cross-peer-e2e`). *(shipped v3.17.664; refusal reasons for Rem0te 0.31–0.68 codes, direct mode
  shown as unavailable, and the list of Rem0te alert kinds not sent shipped v3.17.721)*
- **56.6 Fix review** — only when the RMM advertises signed actions; Clientst0r
  refers, the RMM approves and runs. *(shipped v3.17.658 — Clientst0r referral and signed
  status; approval and execution happen in Rem0te, proven end to end by the cross-peer
  remediation-chain run against Rem0te 0.68.0 in v3.17.721)*
- **56.9 Ticket AI and automation history** — one staff-only, chronological
  timeline per ticket: model/profile actually run, prompt version (file name +
  content hash) on every draft and run, the human decision on each draft
  (sent unchanged, edited then sent, kept internal, send refused) and
  suggestion (approval requested, approved, rejected), approval requirement
  and expiry for suggested changes, fix referrals and Rem0te proposals,
  Rem0te outcome (job error code, proposal status and observed result),
  alert tickets and routing decisions (marked as never starting a remote
  session or endpoint action). Technicians with access at the customer only;
  AI entries need AI output access and show no AI text while AI is off;
  per-customer retention with a scheduled purge. *(shipped v3.17.664)*
- **56.10 Customer sentiment on customer messages** **OPTIONAL AI** — owner request 2026-12-21: the
  configured model reads the tone of customer messages to flag frustrated or unhappy customers; selectable,
  with reporting. Off by default; an install switch under Ticket AI models (superusers, audit-logged), active
  only while `psa_ai_enabled` is on, with a per-customer opt-out in the AI policy. Customer-written public
  messages only (portal, inbound e-mail from the customer, customer replies, the opening request), never
  internal notes or technician replies; one message at a time, redacted and filtered by the customer's
  sharing rules, through the gateway, model profiles and budgets (local Ollama profiles too). Strict JSON
  answer (positive / neutral / frustrated / angry, a 0–100 score, a one-line reason) or nothing is recorded.
  Runs in the background (scheduler task `poll_analysis_jobs` or the gateway worker), bounded batches,
  retries with backoff, once per message; it records and flags only, never replies or changes a ticket.
  Staff-only indicator and trend on the ticket page and list; optional notification of the assigned
  technician (off by default); "Customer sentiment" report (unhappy customers, per-customer counts and trend,
  flagged messages, CSV behind `reports_export`, scoped to the technician's customers, unknown shown as
  unknown); retention with the AI history window. *(shipped v3.17.914 — on dev/ai-sentiment; tested with
  mocked providers only, no run against a real provider account or Ollama server yet; known gap: a message
  from a customer that was not eligible when it was scanned (no AI policy, no usable model) is not analysed
  later when the customer becomes eligible; each scan re-checks the last 15 minutes for messages committed
  out of id order)*

**Sizing:** **L** — 56.1–56.4 shipped; Clientst0r side of 56.5–56.6 shipped
v3.17.658; the RMM side waits on rem0te.

</details>

---

<a id="phase-57"></a>

## Phase 57 — Technician security levels and abuse prevention **(L · security)** [in progress]
<!-- phase: ws=F state=verify view=later deps="—" next="Confirm remaining items against 64 roles" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** —  
**Next:** Confirm remaining items against 64 roles

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **57.1 Presets and assignments** — L1 Help Desk / L2 Technician / L3 Senior
  presets seeded idempotently; clone and customise; assign per technician or
  group, per customer, with expiry; customer defaults and restrictions;
  explicit denies; effective-access preview with explanations; diffs before
  saving; reset-to-default preview; audit of every change. Portal users are
  outside presets; staff/admin/superuser flags never imply a level.
  *(shipped v3.17.646)*
- **57.2 One resolver on every path** — ticket page, AI routes (including the
  old inbox/apply/workflow routes), direct IDs, result reads and gateway
  dispatch, re-checked on every request and when a queued job runs.
  *(shipped v3.17.646)*
- **57.3 Vault isolation for AI** — provider keys sealed to an X25519 gateway
  key; a restricted worker without the vault master key; destination allowlist,
  no redirects, metadata and DNS-rebinding blocked. *(shipped — audit 2026-11-30: complete; first — shipped
  v3.17.646; worker runs as the same OS user, a separate user is a deployment
  step)* The worker as its own OS user (`clientst0r-ai`) that can't read
  `.env`: set up by `bash install.sh` on MariaDB/MySQL installs and by
  `deploy/setup-ai-gateway-user.sh` on existing ones, the `ai-gateway` compose
  profile on Docker, checked in the native-install CI job.
  *(shipped v3.17.664)*
- **57.4 Protected changes** — widening needs fresh authentication and a
  distinct approver; self-promotion and own-recovery-address approvals refused;
  the previously verified contact is notified. *(shipped v3.17.646)* The e-mail
  address of superusers, approvers and MSP technicians moves the same way, from
  the profile page, the user editor and the Django admin, and the old address
  is told at every step. *(shipped v3.17.648)* Granting superuser from inside
  the app as a protected change, as an optional Superuser Approval policy
  (off on upgrade; host-level grants recorded and announced).
  *(shipped v3.17.653)*
- **57.5 Read-only theft detection** — distinct tickets, customers, exports and
  diagnostic bytes per identity across UI, REST and mobile API, 1 h and 24 h
  windows, on by default, tunable, containment by level, no ticket text in
  alerts. *(shipped v3.17.646; diagnostic bytes counted from RMM diagnostic
  results since v3.17.658)*
- **57.6 Remote actions with live RMM authorization** — view, control and
  elevation as time-limited grants from the RMM. *(shipped v3.17.658 — view/control
  launch with an allowed or on-request grant; time-limited grants are the RMM's
  to implement (Rem0te's roadmap, owner decision 2026-12-08); an elevation
  request needs a ticket-rmm contract extension, tracked as 57.8)*
- **57.7 Why a technician can do something** — extends the effective-access
  preview (shipped v3.17.646): for a technician, customer and capability, the
  outcome and the chain of sources at that customer (assignments active,
  expired and revoked, group membership, denies, customer restriction, paired
  RMM, technician standing and Superuser grant, membership role), who granted
  each and when, expiry, links to the assignment record and the approving
  protected change, and audit history with before/after. Assignments record
  their approving change and revoker; role changes are audited.
  *(shipped v3.17.664)*
- **57.8 Elevation request** *(planned — conditional on the ticket-rmm contract adding an elevation message, to be
  proposed to Rem0te through the coordination document)* — a technician with the Request elevation permission asks
  the paired RMM for time-limited elevated rights on a device; the RMM grants, limits and ends them.

**Sizing:** **L** — 57.1–57.7 shipped (57.6's RMM-side grants in Rem0te); 57.8 conditional on a contract change.

</details>

---

<a id="phase-58"></a>

## Phase 58 — Condensed navigation **(M · UX)** [shipped — v3.17.647]
<!-- phase: ws=I area=usability -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 58](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-58).

---

<a id="phase-59"></a>

## Phase 59 — Verified installs and upgrades **(M · reliability)** [in progress]
<!-- phase: ws=I area=usability stage=7 view=later deps="updater, root helper" next="59.7 LTS channel" blocker="LTS channel needs a published support policy" unblock="Owner publishes a support policy" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability · **Depends on:** updater, root helper  
**Next:** 59.7 LTS channel  
**Blocked:** LTS channel needs a published support policy — *unblocks when:* Owner publishes a support policy

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

An upgrade installs exactly the revision the administrator reviewed. It
doesn't migrate without a backup that has been proven to restore, and an
upgrade that stops partway can be recognised and recovered.
Guide: `docs/UPGRADE_AND_RECOVERY.md`.

- **59.1 Release channels** *(shipped v3.17.664)*: **Stable** (the
  latest signed published release, the default) and opt-in **Preview** (newer
  commits on main, labelled unreleased). Settings → Updates and the update
  badge show the installed build, the recommended release, and main's
  unreleased commits (count and list). They show which channel the instance
  follows and exactly what Apply would install. If GitHub is unreachable or
  rate-limited, the page shows the last good answer, marked stale.
- **59.2 Pinned, verified Apply** *(shipped v3.17.664)*: Apply carries
  the reviewed commit sha. It refuses if origin moved, fetches that commit,
  and verifies the release tag signature against the trusted release key. It
  then runs the update script from that revision. The same pipeline backs
  `manage.py upgrade_apply`, `update.sh`, `install.sh` option 1 and the
  nightly timer.
- **59.3 Preflight checks** *(shipped v3.17.664)*: disk space, database
  reachable, pending migrations, media writable, required keys, backup
  destination, dependency resolution. Results are shown in the UI before
  Apply and logged.
- **59.4 Verified pre-upgrade backups** *(shipped v3.17.664)*: the
  database, uploaded files and keys, kept in an owner-only directory. Each
  backup is restore-tested into a scratch database, including a vault decrypt
  with the stored key, before any migration. There is restore, plus
  passphrase-encrypted export and import. The Docker entrypoint takes one
  before migrating an existing database.
- **59.5 Interrupted-upgrade recovery** *(shipped v3.17.664)*: an
  upgrade journal, `upgrade_status`, `upgrade_apply --resume`,
  `upgrade_restore`, and `migration_doctor`. The doctor tells a half-applied
  MySQL/MariaDB migration apart from one that ran but wasn't recorded (#128,
  #129). The recovery panel replaces Apply while recovery is needed.
  Repair from the browser *(shipped v3.17.709)*: the panel's **Repair**
  button finishes an unfinished upgrade with a newer build that contains the
  stuck revision (`upgrade_apply --resume --sha`), and **Resume** re-runs the
  same revision, both reusing the verified pre-upgrade backup.
  Restoring a SQLite backup taken on a release older than v3.17.745 failed after the older code was put
  back (a module it lacks was imported mid-restore) *(fixed v3.17.826 — found by the CI rehearsal)*.
- **59.6 Install and upgrade rehearsals in CI** *(shipped v3.17.664)*:
  fresh native and Docker installs; a multi-release upgrade with
  representative data; a killed upgrade recovered by restore and by resume;
  a half-applied migration on MariaDB. Checks after each step cover login
  with 2FA, tenant isolation, file serving, vault decryption, clean
  migrations and a scheduler tick. Workflow:
  `.github/workflows/install-upgrade.yml`; scripts:
  `scripts/upgrade_rehearsal/`.
  The Docker app's health start period is 30 minutes *(fixed v3.17.890 — found by the CI rehearsal: a fresh
  MariaDB migrate on a slow runner took over the previous 15 and the stack reported the app unhealthy)*.
  The resume rehearsal on MariaDB accepts the documented refusal when the kill lands inside a multi-step migration
  (DDL is not rolled back), then restores the verified backup and upgrades *(fixed v3.17.891 — the kill point is timing)*.
- **59.7 LTS channel** *(planned)*: only once there is a published support
  window and a backport policy for security fixes. Until then there is no
  LTS.
- **Security update label for critical fixes only** *(shipped v3.17.726)* — the update badge turns red only for a release explicitly marked as a critical security fix; routine hardening shows as an ordinary update. <!-- f:59.10 -->
- **59.8 Development status dashboard** *(shipped v3.17.820)* — completion and status counts generated from the
  phase records (`docs/dev-status.svg`, `docs/dev-status.json`, README, in-app roadmap page, `/core/roadmap.json`),
  recalculated by CI on every push.
- **59.9 Roadmap reconciliation on every push** *(shipped v3.17.823)* — the pre-push hook and CI check the pushed
  commit: generated statistics current, records valid, and nothing removed against the base (phases, sub-items,
  history); a phase cannot count as complete while it lists planned or partial items. Failures are reported as CI
  annotations and in the job summary.
- **59.11 Feature-level progress indicators** *(shipped v3.17.825)* — machine-readable feature inventory
  (`docs/feature-inventory.json`, 986 features) with separate implementation, testing, readiness and scope; three
  indicators — development completion (credit 100/75/50/25/0), testing & validation and production readiness —
  over the current scope only, in the README, roadmap overview, status graphic and JSON, in-app page and
  `/core/roadmap.json`. Evidence checked on every push; reassessed against the code 2026-11-30
  ([method](DEVELOPMENT_STATUS.md)).
- **59.12 High-availability reference architecture, tested** *(shipped v3.17.916 — [HIGH_AVAILABILITY.md](HIGH_AVAILABILITY.md) reference topology (two or more application hosts behind a load balancer, MariaDB, shared media and upload storage), per-host configuration, upgrade procedure across hosts, backups; exactly one scheduler runner enforced by a database lease (`SchedulerLease`, `core/scheduler_lease.py`: standby hosts exit, take over after `SCHEDULER_LEASE_SECONDS`, heartbeat renewal) and `ScheduledTask.claim()` re-checking due-ness inside its UPDATE (a runner with an old snapshot could re-run a task another runner had just finished); `SHARED_CACHE_BACKEND=database` for rate limits, sign-in step tokens and nonces shared by every host (`core_shared_cache`, row-locked increments keeping the window expiry); `GET /health/ready/` (503 when the database is unreachable); `docker-compose.ha.yml` (app-2, scheduler-2, nginx balancer); recorded failover test `.github/workflows/ha-failover.yml` (2026-12-21 run 50872393506: PASS — host killed under two-factor sign-in load with 0 failed requests, hung scheduler runner taken over after lease expiry with no double run; two hosts on one CI runner); database failover (replica promotion or managed failover) documented, not tested — readiness gap; per-host limits tracked as 59.17–59.20)* — a documented supported topology (database server with replica or managed database, two or more web hosts behind a load balancer, shared media storage, exactly one scheduler runner) and a recorded failover test. Added 2026-12-20 from the competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)).
- **59.13 Timed restore drill at production scale** *(shipped v3.17.916 — `scripts/bench/restore_drill.py` seeds the 500-customer / 10,000-endpoint scale dataset with synthetic uploads, a vault root key file and recovery kit and vault entries under it, backs up with `manage.py offhost_backup run`, restores onto a new empty install directory (database, MEDIA_ROOT, vault key directory, `.env` from the escrowed values; same machine and code checkout) with the documented procedure, verifies every table's row count, every upload's checksum, 700 sampled vault entries, `vault_keys status` ready, `/health/` and seven pages through gunicorn, and times every step; guarded to disposable `/var/tmp` directories (`restore_drill_guard`); `.github/workflows/restore-drill.yml` runs it on MariaDB. Recorded 2026-12-21: SQLite 129 s recovery (repeat 128 s) with a 2.1 GB archive, MariaDB 10.11 52 s with a 1.0 GB archive (CI run 50873941106), both PASS; [results](BACKUP_AND_RESTORE.md#restore-drill-measured-recovery-time). The drill found that the off-host restore steps did not restore the vault root key file (entries sealed under it failed): procedure and escrow list fixed in docs/BACKUP_AND_RESTORE.md; slower steps tracked in 59.21 and 59.22)* — restore database, media and vault keys of a 500-customer / 10,000-endpoint dataset on a clean host and record the recovery time; existing restore verification (weekly off-host check, `vault_migrate restore-test`) does not time a large restore. Added 2026-12-20 from the competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)).
- **59.14 Integration validation register** *(shipped v3.17.915 — append-only `ValidationRun` rows (kind live or sandbox, run date, recorded by, provider version, result passed/partial/failed, notes, evidence link or reference), Administration → Integrations → Validation register listing every integration of the catalogue with its latest run or the label, the same compact label on each integration card, recording limited to superusers and integrations administrators and audit-logged, `manage.py record_validation_run` for scripted harnesses; runs are never edited or deleted, a correction is a newer run; no run is seeded, so every integration stays unverified until one is recorded; `integrations/tests_validation_register.py` ValidationRegisterTests)* — every integration records its last live or sandbox run (date, by, provider version, result) and Administration → Integrations labels integrations without one as "built from the vendor documentation, not yet verified against a live account". Added 2026-12-20 from the competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)).
- **59.17 Faster hand-over of a dead scheduler runner's claimed task** *(shipped v3.17.917 — `ScheduledTask.claimed_by` / `claim_renewed_at` (migration core 0162): the claim records the runner's lease holder id and its lease keeper renews the claim while the task runs, also after losing the lease; another runner takes the task over once the holder has no live lease in any lane, has not renewed the claim for one lease lifetime and, on the same host, its process is gone, all re-checked inside the claiming UPDATE; a late result of a runner that was taken over is not written over the new claim; rows claimed before this release keep the 6-hour window; `core/tests/test_scheduler_claim_handover.py`; HA failover run 50952286520 2026-12-22 PASS: the killed runner's claimed task was handed over 43 s after SIGKILL with lease 30 s, never before, no double run)* — a task the runner was in the middle of when its host died stays marked running until the 6-hour stale-run window; record the claiming lease holder on the task so a takeover can reclaim it once that holder's lease expired. Added 2026-12-21 from the 59.12 audit.
- **59.18 Coordinated upgrade across application hosts** *(shipped v3.17.917 — `core/upgrade/coordination.py`: database upgrade lock (`UpgradeCoordination`, migration core 0162) taken by Apply next to the per-host flock, renewed every minute on a multi-host install, lapsing after `UPGRADE_LOCK_SECONDS` or at once when its local process is gone; explicit `CLUSTER_MULTI_HOST=True` makes every other host serve the maintenance page from a database flag while the update script runs (lapses 10 min after renewals stop, 2 h at most; the upgrading host keeps its file flag, which needs no database during a SQLite migration), serves the maintenance page on a host still running an older release than the last upgrade installed, refuses `upgrade_apply --auto`, and refuses Apply while another host's scheduler heartbeat (`ClusterHost`, written by every run_scheduler) is younger than 3 min; without the setting nothing changes on a single host and a second host seen in the heartbeats is a warning (Apply output, preflight "application hosts"); `manage.py upgrade_status` shows lock, stage, flag and hosts on every host; procedure in [HIGH_AVAILABILITY.md](HIGH_AVAILABILITY.md#upgrading); `core/tests/test_upgrade_coordination.py`; not yet run on separate machines — readiness gap)* — the maintenance flag and upgrade progress are files on the upgrading host and the apply lock is a per-host `flock`; a database-backed flag and lock so every host shows the maintenance page and only one host can start an upgrade, and the updater refuses to run on a multi-host install without the documented procedure. Added 2026-12-21 from the 59.12 audit.
- **59.19 Durable background deliveries** *(shipped v3.17.917 — every outbound webhook event now goes through the stored webhook outbox of 51.98 (`core/webhook_events.py` `fire()`; the in-memory path is gone, so every event carries `event_id` / `X-Webhook-Event-Id`); browser push (`psa/webpush.py`, one row per subscription, `Topic` header = event id, 24-hour expiry), mobile push (`api_mobile/push.py`, device ids stored instead of push tokens, `data.delivery_id`) and vault incident notifications (`vault/notify.py`, payload event + incident id only, each channel recorded in `progress` with its own rows so a retry does not repeat it; a failed e-mail retries) are rows of the new generic `core.DeliveryOutbox` (kind + payload, core 0162) written in the triggering transaction, tried right after commit on the background worker and then by the `delivery_outbox` scheduler task (`manage.py delivery_outbox`), claimed by conditional UPDATE with a five-minute lease, backoff 1 minute to 24 hours, dead after 9 attempts (system warning; read-only Django admin lists for both outboxes with a superuser-only retry action), kept 30 / 90 days (`core/delivery_outbox.py`); Snyk scans started from the browser are queued `SnykScan` rows (status pending, `claimed_until` / `attempts`) started after commit and picked up by the long-lane `snyk_scan_queue` task if no process started them or the worker died, at most two runs (`core/snyk_queue.py`); `core/tests/test_delivery_outbox.py`. An e-mail sent just before a crash can be sent twice; operator alert e-mails in threads and the full scan's OS package scan stay in memory: 59.23)* — outbound webhooks other than `password.*`/`vault.*`, web push, vault incident push/email/ticket notifications and browser-started Snyk scans run in in-memory queues or threads of the web process and are lost if that process or host dies; move them to database outboxes drained by the scheduler, as the vault webhook outbox (51.98) already is. Added 2026-12-21 from the 59.12 audit.
- **59.20 Host-local administrative actions on multi-host installs** *(planned)* — settings pages that write `.env` (AI provider keys, master key helper), restart buttons, fail2ban, apt/pip/Snyk actions and mobile build downloads act on the host that served the request; show which host acted and document or propagate the change to every host. Added 2026-12-21 from the 59.12 audit.
- **59.21 Single-pass verified restore of an off-host archive** *(shipped v3.17.917 — `manage.py offhost_backup check-archive ARCHIVE --extract-to DIR` reads the archive once: ciphertext hashed and decrypted segment by segment (`crypto.DecryptingReader`, end of stream proven), tar unpacked member by member into a hidden `.incomplete-*` directory of a new or empty DIR (no links, `..`, absolute paths, devices, key files or duplicate names; files created new) with every file hashed as it is written, then manifest, checksums (and no unlisted file), SQLite integrity and row counts or the MariaDB dump checks; only then is `DIR/backup` moved into place, otherwise nothing is left; the weekly verification uses the same single pass; archives are tar.gz written as gzip members per level (level 6, stored for members that do not compress), still read by earlier readers, and earlier archives still restore (`core/tests/test_backup_single_pass.py`). Measured 2026-12-22 at scale500 on SQLite, same machine and day: recovery 133 s before, 94–95 s after; backup 119 s before, 61–62 s after ([before/after](optimization/restore/single-pass-59.21.md), [gzip levels](optimization/restore/gzip-levels.md)); MariaDB CI drill run 50956087466 PASS: checking, decrypting and unpacking 17.2 s before, 8.3 s after on a different runner; docs/BACKUP_AND_RESTORE.md step 4 uses it)* — in the 59.13 drill `offhost_backup check-archive` decrypted and unpacked the whole archive to verify it and the restore steps then decrypted and unpacked it again: 55 of 129 s at 500 customers with 2 GB of uploads on SQLite. A command that verifies and leaves the checked extraction for the restore removes the second pass; the backup's gzip at the highest level on already-compressed uploads (120 s for 2.4 GB) is the other slow step. Added 2026-12-21 from the 59.13 restore drill.
- **59.22 `manage.py backup` / `restore` MariaDB path without the password on the command line** *(shipped v3.17.917 — v3.17.916: the credentials go to `mysqldump` / `mysql` in a 0600 option file, removed after the run (`core/tests/test_backup_restore.py` MysqlPasswordNotOnCommandLineTests); v3.17.917: `manage.py backup` uses the off-host backup's dump (`archive.run_mysqldump`: `--single-transaction --quick --routines --triggers --hex-blob --no-tablespaces`, utf8mb4) and `restore` loads it with the `mysql`/`mariadb` client in utf8mb4; encrypted archives are streamed through the segmented AES-256-GCM construction under a key derived from APP_MASTER_KEY (`core/backup_crypto.py`, format marker `CS0RBA1` version 1; no plaintext archive on disk, constant memory; tampering, reordering, truncation and extension refused), and archives written before (one Fernet token) still restore, also with APP_MASTER_KEY_PREVIOUS (`core/tests/test_backup_single_pass.py` OnHostStreamedEncryptionTests); `vault_migrate restore-test` reads both formats. Not run against a real MariaDB server: the dump and load are tested with a mocked client))* — the on-host archive commands pass the database password to `mysqldump` / `mysql` as an argument (visible in the process list to other local users) and Fernet-encrypt the whole archive in memory; align them with the off-host backup (0600 option file, `--hex-blob --routines --triggers`, streaming encryption). Found while preparing the 59.13 drill, which uses the off-host path; not exercised by it. Added 2026-12-21.
- **59.23 Durable operator alert e-mails and package scan** *(shipped v3.17.924 — alert e-mails for repeated API refusals (`api_access/alerts.py`), monitoring source health and coverage gaps (`events/source_health_store.py`, `events/coverage.py`), connected application status (`connect/alerts.py`) and emergency vault lockdowns (`vault/lockdown.py`) are `operator_email` rows of the delivery outbox (59.19) written with their once-per-window marker, tried after commit and then by the `delivery_outbox` scheduler task; recipients are resolved at send time from an audience (notification recipients, superusers, vault security administrators), addresses already reached are kept in `progress` so a retry mails only the rest, e-mail switched off or nobody to mail cancels the row; the OS package scan of "Run full scan" is a `package_scan` row (one waiting at a time, retried on failure) (`core/operator_alerts.py`, `core/tests/test_operator_alerts.py`). Already durable, unchanged: break-glass alerts (a `BreakGlassUse` row retried by the scheduler until e-mailed). Deliberately direct: the audit log health alert (`audit/health.py`) fires when database writes fail, often in a transaction that is rolled back, so an outbox row in that database would be lost when it is needed; it stays rate-limited per process and is also a system warning. Integration retry moved to 59.24)* — alert e-mails still sent from threads of the web process (`api_access/alerts.py` repeat source, `audit/health.py` audit write failures, `events/coverage.py` and `events/source_health_store.py` source health, `connect/alerts.py` connected application status, `accounts/break_glass.py`, `vault/lockdown.py`, `integrations/health_overview.py` retry) and the OS package scan of "Run full scan" (`core/settings_views/snyk.py`) are lost if the process stops first; move them to the delivery outbox (59.19) or a queued job. Added 2026-12-22 from the 59.19 inventory of in-memory deliveries.
- **59.24 Integration retry survives a stopped process** *(shipped v3.17.940 — "Retry now" writes an `IntegrationRetry` row with the request (`integrations/retry_queue.py`, migrations integrations 0058 and core 0178), started right after commit and otherwise run by the long-lane scheduler task `integration_retry_queue`; a conditional-UPDATE claim with a five-minute lease renewed every minute while the sync runs, a worker that lost it records nothing, three interrupted runs at most; a unique key keeps one unfinished retry per connection instead of the 15-minute lock; a PSA or RMM retry that meets the connection's sync lock waits for it, two hours at most; connection, source and the requester's account and permission are checked again before the run; the dashboard strip shows queued and running retries from the rows; finished rows are kept 30 days (`integrations/tests_retry_queue.py`))* — Settings → Integrations health "Retry" (`integrations/health_overview.py`) runs the connection's sync in a thread of the web process; if the process stops, the retry is lost (the audit log shows it requested but never finished) until the scheduled sync runs. A sync can take longer than the delivery outbox's five-minute lease, so it needs a queued job with a lease that covers a whole sync (or one renewed while it runs) rather than an outbox row. Added 2026-12-23 from 59.23.
- **59.25 Settings → AI & LLM stored in the database, keys encrypted** *(shipped v3.17.925 — the LLM provider, every provider's API key, model and address and the Google Maps, Regrid and ATTOM keys are `SystemSetting` fields (keys `EncryptedTextField`, sealed with the master key) read through `core/ai_config.py`; the settings page saves them to the database and they apply at once (no `.env` write, no web-worker reload), each change audited by field name without values; `config/settings.py` no longer reads them from the environment (the names stay empty, test overrides only); `core` 0166 copies an install's existing values from its environment once, never over a saved value; the location page adds `https://www.google.com` to its own `frame-src` when a Maps key is saved instead of the install-wide policy; property data lookups run only with a key (`core/tests/test_ai_config.py`). Owner rule 2026-12-23: everything is stored in the database, sensitive items encrypted; `.env` keeps only what must exist before the database is reachable)*
- **59.26 Remaining API secrets in the database, encrypted** *(shipped v3.17.940 — the Mapbox and Bing Maps keys (Settings → AI & LLM, next to the Google Maps key) and the Have I Been Pwned key (Settings → Security, Password Breach Check) are `EncryptedTextField`s of `SystemSetting` read through `core/ai_config.py`: write-only on the page, replaced or removed there, audited by field name, superusers only; `core` 0177 copies existing values from the environment once, never over a saved value. Browser push: the pair in use becomes the encrypted `psa.WebPushVapidKey` row (`psa` 0132: a valid environment pair also replaces a different, unused row; an invalid or half pair is skipped), so subscribed browsers keep working; the contact address is set in the Service Desk settings. `config/settings.py` no longer reads any of these names from the environment. Satellite pictures use the key saved now instead of the one the process started with, and a failed request no longer logs its URL, which carried the key (`core/tests/test_api_keys_in_database.py`, `psa/tests/test_web_push_keys.py`))* — `HIBP_API_KEY`, `MAPBOX_ACCESS_TOKEN`, `BING_MAPS_API_KEY` and the web push VAPID key pair (`WEBPUSH_VAPID_PRIVATE_KEY` / `PUBLIC_KEY` / `SUBJECT`) were still read from the environment; move them to encrypted storage with a one-time copy, as 59.25. Added 2026-12-23 from the 59.25 inventory.
- **59.27 Remaining application settings in the database** *(planned)* — settings still read from the environment that the application can read from the database: AI abuse limits and PII redaction (`AI_MAX_*`, `AI_PII_REDACTION_ENABLED`), breach check switches (`HIBP_*`), password, session and lockout policy (`PASSWORD_MIN_LENGTH`, `PASSWORD_REQUIRE_SPECIAL`, `SESSION_*`, `AXES_*`, `REQUIRE_2FA`, `AZURE_SSO_TRUSTED_AS_2FA`; some duplicate existing `SystemSetting` fields to reconcile), maps (`MAP_DEFAULT_ZOOM`, `MAP_DRAGGING_ENABLED`), alert thresholds, retention periods (`OFFICE_*`, `IMPORT_STAGING_RETENTION_DAYS`, `PSA_AI_HISTORY_RETENTION_DAYS`), `MOBILE_TOKEN_TTL_DAYS`, `AUTO_UPDATE_*`, `EMAIL_TIMEOUT`, `ALLOW_PRIVATE_IP_INTEGRATIONS`, `WEBPUSH_ALLOWED_HOST_SUFFIXES`. Security policy switches need step-up and an audit entry on change. Stay in `.env` (needed before the database is reachable, or the boundary itself): `SECRET_KEY`, `API_KEY_SECRET`, `APP_MASTER_KEY*`, `VAULT_ROOT_KEY_*`, `DB_*`, `SQLITE_*`, cache, path and log locations, cluster identity, process role, HTTPS / cookie / CSP / proxy headers, release signers and the emergency restart secret. Added 2026-12-23 from the 59.25 inventory.

</details>

---

<a id="phase-60"></a>

## Phase 60 — Optional ticket routing **(M · PSA)** [shipped — v3.17.664]
<!-- phase: ws=A area=ticketing -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** Ticketing

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 60](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-60).

---

<a id="phase-61"></a>

## Phase 61 — One-customer migration rehearsals (IT Glue, Hudu) **(M · imports)** [shipped — v3.17.664]
<!-- phase: ws=C -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 61](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-61).

---

<a id="phase-62"></a>

## Phase 62 — Pluggable document editors **(L · documents)** [in progress]
<!-- phase: ws=C view=later deps=documents next="62.5 Google Docs connector" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation · **Depends on:** documents  
**Next:** 62.5 Google Docs connector

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

View, edit and create Word, Excel and PowerPoint files attached to
documentation, tickets and assets, through an editor the MSP chooses: on the
clientst0r server, on a separate VM, or an existing editor service. Local files
stay in clientst0r, which keeps every version. Shipped v3.17.668, built and tested against
protocol-accurate fakes; **not yet verified against a real ONLYOFFICE,
Collabora or Microsoft 365 service**.

- **62.1 Editor framework** *(shipped v3.17.668 — not yet verified against a real service)* — binary
  file versions with checksums, atomic saves, stale-save refusal and a
  quarantine for late or refused saves (30-day retention); edit sessions with
  scoped, expiring, revocable tokens; outbound requests only to approved editor
  hosts (metadata addresses, redirects and DNS rebinding blocked; private CA
  supported, TLS always verified); New Word / Excel / PowerPoint, templates,
  Preview, Edit, Download, Rename, Save a Copy, Version History, Restore,
  Export PDF where the editor supports it; legacy and macro-enabled files kept
  and opened read-only with conversion to a new copy; full-screen editor with
  "changes in editor" vs "saved to clientst0r" status; Settings → Integrations
  → Office Documents (superusers configure instances, organization admins pick
  approved ones), diagnostics and an explicit round-trip test; every action
  audited, tokens redacted from logs. No malware scanner ships; a hook is
  provided.
- **62.2 ONLYOFFICE Docs (self-hosted)** *(shipped v3.17.668 — not yet verified against a real service)* — signed (JWT)
  editor configuration and callbacks, every callback status, force-save,
  per-save document keys, revocation drops the editor, PDF and legacy
  conversion via the conversion service. Requires ONLYOFFICE Docs 10.0 or
  later.
- **62.3 Collabora Online (self-hosted)** *(shipped v3.17.668 — not yet verified against a real service)* — WOPI host
  (CheckFileInfo, GetFile, PutFile, locks, rename), proof-key verification,
  timestamp and lock conflict handling, form-posted tokens with renewal,
  postMessage origin checks. CODE is labelled evaluation / development only;
  licensed Collabora Online is supported for production.
- **62.4 Microsoft 365 documents** *(shipped v3.17.668 — not yet verified against a real service)* — separately enabled
  on the Microsoft 365 connection: per-user delegated sign-in for document
  scopes only, administrator-chosen libraries and folders, link and open
  SharePoint / OneDrive files in Microsoft 365, create in a chosen folder, and
  explicit import / export of copies. Linked files stay in Microsoft 365; no
  sync, no sharing links. Embedding Microsoft's editors directly over
  clientst0r-stored files (WOPI) is not offered (it requires Microsoft's
  partner program).
  - **Edit in Microsoft 365** *(shipped v3.17.671 — not yet verified against a real tenant)* —
    a working-copy round trip for clientst0r Word, Excel and PowerPoint files:
    the current revision (checksum verified) is uploaded as the user to their
    own OneDrive or an approved library / folder and opened in Microsoft 365;
    *Save back to clientst0r* stores the Microsoft copy as a new revision on
    request only (stale-base saves are kept as conflicts, double saves are
    no-ops, permission re-checked); Finish / Discard delete or keep the copy
    per administrator policy. MSP staff can use the platform (MSP) tenant or
    the customer's own; customer users only their own customer's; another
    customer's tenant is never used, and a confirm step names the receiving
    tenant first. Other users and the ONLYOFFICE / Collabora
    editors show who is editing in Microsoft 365. Customer users need the new
    `office_edit_in_m365` permission. A scheduled task reminds about or ends
    idle sessions and never imports. No sharing links.
- **62.5 Google Docs** *(planned)* — optional connector. Open a copy in
  Google Drive, then import the edited file back as a new version; files are
  never left shared in Drive.
- **62.6 Permissions and customer boundaries** *(shipped — staff side v3.17.668; customer portal editing v3.17.885 — not yet verified against a real editor)* — opening a file follows the same view and edit permissions as
  its document, ticket or asset, rechecked on every save; tokens are limited
  to one file, one user and one session. Customer portal: per-organization
  setting (off by default) to open Office ticket attachments read-only, or
  also edit files the customer attached to an open ticket, in a portal-surface
  editor; never internal files, no save-as-copy, every save rechecked.
- **62.7 Installation and operations** *(shipped v3.17.668 — not yet verified against a real service)* — editor installer
  for the same server or a separate VM (preflight, verified signing keys,
  pinned and held versions, secrets never on the command line), drain before
  editor upgrades or provider switches, uninstall that keeps every document,
  and clientst0r updates that never upgrade or restart an editor.
- **62.8 Managed Local ONLYOFFICE** *(shipped v3.17.668 as **untested** — off by default; not yet run against a real container, and the helper refuses to install a release until it passes the live checklist)* —
  an optional, off-by-default mode in which a deployment runs one
  ONLYOFFICE Docs container on its own VM, pinned by image digest, managed
  from the Office settings page through a root-owned helper with a fixed set
  of operations (install, status, start, stop, restart, update, rollback,
  redacted logs, uninstall). Sessions are drained and saves verified before
  any restart, backups are taken before updates, rollback uses a matching
  backup, uninstall keeps documents and editor data, and the app never gets
  Docker access.
- **62.9 Managed Local Collabora (CODE)** *(shipped v3.17.671 — untested against a real container)* —
  a second engine for the managed mode, one engine at a time and chosen only
  from the engines the root configuration allows. Pinned image digests
  (every CODE release untested until the live checklist passes), resource
  limits, loopback-only port, editor traffic limited to clientst0r over
  HTTPS, WOPI allow-list restricted to the deployment, admin secret and proof
  key held by root. The existing Collabora provider is configured
  automatically after install. Switching engines drains sessions and keeps
  every document. Labelled evaluation / development; licensed Collabora
  Online stays supported through the external provider.
- **62.10 Reverse-proxy setup for managed editors** *(shipped v3.17.671 — untested against a real container)* —
  the root helper writes only its own Nginx files for the editor: a
  dedicated host name (TLS on this server, or on a device in front of it), or
  Collabora's opt-in same-host paths as a snippet the administrator includes
  once. `nginx -t` before every reload and the previous files restored on
  failure; clientst0r's own site is detected and never modified. Same-host
  shows the shared-origin warning, needs an explicit, audited acceptance and
  strips cookies and authorization headers on the editor paths. Switching
  between same-host and a dedicated name is a supported operation (drain,
  rewrite, update the provider's address, re-check) without reinstalling.
  Setup checks cover DNS, certificate, the Nginx files and all three
  reachability paths, including a browser probe.
- **62.11 Capacity checks for managed editors** *(shipped v3.17.671 — untested against a real container)* —
  setup checks warn about, or refuse, an editor that would starve
  clientst0r of memory or CPU, with the verdict, limits and a recommendation
  per engine on the settings page.

- **62.12 Live verification harness for managed editors** *(shipped v3.17.671; first run against a real Collabora CODE container on 2026-11-13 found the welcome-dialog problem fixed in v3.17.674)* —
  one command that checks a managed Collabora or ONLYOFFICE editor with a
  real headless browser: create, open, type, save, close and reopen DOCX,
  XLSX and PPTX files and confirm the stored revision and its checksum; a
  read-only user cannot save; two users edit at once; a long session with a
  delayed save; restart, stop/start, update and rollback, and uninstall and
  reinstall through clientst0r's own operations; and, in same-host path
  mode, that clientst0r's session cookie never reaches the editor. Runs
  safely on a live install by default (its own test organization and users,
  removed at the end; refuses while real users have documents open), with an
  optional disposable-VM profile that adds installation and reboot checks.
  Produces a JSON result and a report, and a release is marked tested only
  from a passing result for its exact image digest.
- **62.13 Server setup for managed editors from Settings** *(shipped v3.17.672 — not yet run on a real host)* —
  one form on the Managed page installs Docker (only if absent), the Office
  service helper, the container firewall and the helper's Nginx files, and,
  for the same-host layout, the include line in clientst0r's own site. It
  runs through the root helper from the signed release (never the app
  directory), with every argument checked again and `nginx -t` before any
  reload; the web process only records the request, the scheduler runs it
  in its own process, and the output and result are audited.

**Sizing:** **L** — framework 1–2 weeks, ONLYOFFICE 1 week, Collabora 1 week,
Microsoft 365 and Google Docs 1–2 weeks each.

- **62.14 Front proxy on gunicorn's port** *(shipped v3.17.673 — not yet run on a real host)* —
  for servers where the device in front talks to gunicorn's TCP port directly, the root helper's
  `front-proxy on` moves that port to an Nginx site in front of gunicorn's unix socket (systemd
  drop-in, health compared through the port and the socket, automatic rollback), so the same-host
  editor locations can be added without any change to DNS or the device in front. Server setup
  runs it first when it is needed.
- **62.15 Native Collabora runtime (no Docker)** *(shipped v3.17.687 — not yet run on a real host; both pinned releases marked untested)* —
  the managed Collabora editor can run from Collabora's own packages instead of a container,
  chosen at setup (Settings → Set up this server, or `--runtime native`). The installer adds
  Collabora's CODE apt repository with its signing key pinned by fingerprint; Install puts the
  exact `coolwsd` and `code-brand` versions from the helper's release list in place, pins and
  holds them, and runs the package's systemd service on a loopback port with memory and CPU
  limits, the same editor settings as the container, a root-kept proof key and an nftables
  rule that lets the editor's own user reach only clientst0r over HTTPS. Start, stop, update,
  roll back, uninstall, logs, setup checks, layouts and engine switching work for both
  runtimes. ONLYOFFICE keeps running in Docker.

</details>

---

<a id="phase-63"></a>

## Phase 63 — RMM integration and technician workspace **(XL · P0 · RMM)** [in progress]
<!-- phase: ws=D stage=1 view=next order=4 deps="52, 56, 57; Rem0te contract" next="63.11–63.16, 63.19 and 63.25 as Rem0te ships each item; 63.24 with provider sandbox tenants" blocker="63.11–63.16 need Rem0te contract items (P2/P3, R13, P10, P6, R7/P5, P7, R2)" unblock="Rem0te ships the items; two-application tests pass" -->
**Status:** 🔵 In progress · **Priority:** P0 · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 52, 56, 57; Rem0te contract  
**Next:** 63.11–63.16, 63.19 and 63.25 as Rem0te ships each item; 63.24 with provider sandbox tenants  
**Blocked:** 63.11–63.16 need Rem0te contract items (P2/P3, R13, P10, P6, R7/P5, P7, R2) — *unblocks when:* Rem0te ships the items; two-application tests pass

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

One place for a technician to see a customer's devices, alerts and tickets,
act on them within their permission level, and leave a record of what was
done. Builds on Phase 56 (ticket AI and RMM handoff), Phase 57 (technician
security levels) and Phase 52 (technician workspace).

- **63.1 Rem0te contract revision 2** *(shipped v3.17.664)* — Ed25519 request and delegation
  keys with overlapping rotation, the contract revision negotiated per
  connection (revision 1 still accepted), each organization bound to its own
  Rem0te business, containment pauses shown as Degraded, and undeliverable
  events recorded and re-applied later. One connection status everywhere
  (Connected, Degraded, Disconnected, Authentication Problem, Configuration
  Required), a setup wizard with Test connection, and a reconciliation job
  with backoff. Tested against a real Rem0te 0.30.1 (99/102; job-across-restart
  case pending R11). Extends 56.7 and 56.8.
- **63.2 Technician workspace and navigation** *(shipped v3.17.664)* — recent devices, saved
  views with default filters on dense lists (assets, RMM alerts, routing
  triage, invoices, timesheet approvals), open-in-context links and
  setup guidance on empty pages. Extends Phase 52 and Phase 58.
- **63.3 Device Workspace** *(shipped v3.17.664)* — one page per device with stored RMM data,
  each fact's source and age, and an explicit "not supported by this RMM"
  where a provider has no such field. Per-provider field maps, opt-in service
  lists (Tactical RMM) and a rate-limited Refresh from RMM.
- **63.4 Ticket RMM panel** *(shipped v3.17.664; audit 2026-11-20: read-only diagnostics work for synced RMMs but return nothing for Rem0te connections until 63.11)* — affected devices on a ticket (same customer
  only), device health and history, read-only diagnostics, result notes and
  verify-then-close.
- **63.5 AI Troubleshoot** **OPTIONAL AI** *(shipped v3.17.664)* — gated by `psa_ai_enabled` and
  off per customer until switched on. Sharing rules per customer, runbook and
  KB matching, an installation-wide monthly cap and an optional command
  allowlist. Suggested commands are shown as text only and never run.
- **63.6 Alert-to-ticket policy** *(shipped v3.17.664)* — rules, maintenance windows, site
  outage grouping and recovery notes for Rem0te and synced RMM alerts. Off
  (legacy one ticket per alert) until an administrator switches it on.
- **63.7 One-click support workflows** *(shipped v3.17.664)* — guided evidence, likely causes,
  remediation the connected RMM advertises (with approval) or manual steps,
  and recovery confirmed by monitoring. Structured editor, JSON kept as an
  advanced view. Routing a ticket never starts a remote session or authorizes
  an endpoint action.
- **63.8 L1 / L2 / L3 RMM permission levels** *(shipped v3.17.664)* — one server-side decision
  for every RMM action, built-in level templates, per-customer and per-action
  overrides, second-person approvals with approver e-mail, and level changes
  that need a second administrator. Extends Phase 57.
- **63.9 Technician UX and accessibility** *(shipped v3.17.664)* — sidebar entries for the new
  pages, named controls and visible focus on technician pages, checked at
  phone and tablet widths. *(audit 2026-12-03: 65 form controls on Alert Policies, Maintenance windows, the alert
  rule form and Technician Access had no accessible name; labelled, with a test and a browser focus check, v3.17.844)*
- **63.10 Tests and coordination** *(shipped v3.17.664)* — unit and browser tests per part, a
  cross-peer run against a real Rem0te, and a shared coordination record
  (`INTEGRATION_COORDINATION.md`) with the Rem0te project. *(record brought up to date for Rem0te 0.68.0,
  citing the cross-peer CI run, v3.17.723)*

**Added 2026-11-20 — remaining PSA/RMM workflow (P0).** Each item needs the matching Rem0te contract item
(Rem0te backlog Priority 9 in `docs/plans/platform-program/REM0TE_FEATURE_EXPANSION_ROADMAP.md`); none is
claimed until a two-application test passes against real Rem0te code. Clientst0r requests and records; Rem0te
approves, executes and verifies.

- **63.11 Read-only diagnostics from Rem0te** *(shipped v3.17.914 — audit 2026-12-24: the "planned" annotation was stale; built under 51.113 (P2/P3 requests and signed events from the ticket panel, behind the revision-3 setting) and counted there)* — no AI involved; results
  stored on the ticket with their observation time.
- **63.12 Device health summary in the ticket** *(shipped v3.17.926 — the P10 computer summary on request shipped under 51.113 (v3.17.914, each group with its own observed time); v3.17.926: the ticket RMM panel's "Device facts" per device: warranty from the asset (expired / expiring / active / unknown, with its source and check date), disks, installed memory and CPU from the RMM's synced facts, software count and hardware with a link to the device workspace, open security alerts and matching vulnerabilities, recent alerts — every value with its source and as-of time, stale data badged stale, and what a provider does not supply said as "not provided by this RMM" (CPU and memory utilisation are not synced by any provider); query growth per device bounded by a test)* — with an age per field group.
- **63.13 Remote session launch from the ticket** *(partial — launch links shipped v3.17.903 under 51.113 (P6, control only, audited, never stored) and the ticket lists each as "Launch requested, not confirmed" (v3.17.926); the session record needs a confirmation event Rem0te does not send — proposed as CR-CS4 C (INTEGRATION_COORDINATION.md §18), inactive until agreed)* — a deep link only, no
  credential in any response; the session record is written back to the ticket.
- **63.14 Proposal status events and automatic result notes** *(partial — signed fix events (P5) for referrals shipped v3.17.914 under 51.113; v3.17.926: one automatic staff-only timeline note per fix / action request when it reaches a final status (who asked, device, customer, approvals, status, outcome, error), written once however often events or polls repeat; a reported success whose outcome is not a success (uncertain, not executed, refused, failed) is recorded as failed; recovery verification afterwards from monitoring Clientst0r holds (verified / not confirmed / unknown, one more note). Catalog action proposals are still polled: Rem0te has no signed proposal events in revision 3)* — replaces the
  poll and the technician click; results arrive signed.
- **63.15 Handoff note and ticket status to Rem0te** *(partial — audit 2026-12-24: the handoff note (P7) shipped v3.17.903 under 51.113 and is counted there; sending later ticket status changes to Rem0te has no contract route yet)*.
- **63.16 Patch status on demand and newer alert kinds** *(partial — v3.17.926: Clientst0r handlers for AGENT_SILENT, DRIVE_FREE, UPTIME_LONG, UPDATES_MISSING, UPDATE_FAILED and WARRANTY_EXPIRING with their detail schemas, alert-policy categories and one-ticket dedupe, plus local warranty tickets (`manage.py rmm_warranty_tickets`) sharing a dedupe key with Rem0te's WARRANTY_EXPIRING; data-driven catalog actions (service restart, disk cleanup, health diagnostics, scheduled restart and update install with a scheduling window and a Clientst0r second approver) offered only when Rem0te advertises them with the same parameter schema. All of it is inactive behind the proposed revision 4 (CR-CS4, INTEGRATION_COORDINATION.md §18, `integrations/rem0te/revision4.py`); the kinds stay "not sent" and the actions hidden until Rem0te agrees and ships it)* —
  the six newer alert kinds only after both sides declare the revision.
- **63.17 Contract hygiene** *(shipped v3.17.885 — SR-23 outbound client certificate: optional per-connection TLS client certificate presented to a Rem0te peer that pins one, stored encrypted, validated, rotated and audit-logged (`manage.py rem0te_client_cert`); the Rem0te-side parts (SR-33 interop record, SR-27 automatic PSA tickets) are 63.19, owner decision 2026-12-08)* — re-vendor the interop file (SR-33), outbound client certificate to
  Rem0te (SR-23), complete the double-ticket guard (SR-27).
- **63.18 Platform-aware device views (P2)** *(planned — needs per-endpoint capability flags from Rem0te)* —
  Windows, Linux and macOS endpoints shown at the capability Rem0te actually reports; read-only agents
  labelled read-only; no Windows-only action offered on Linux or macOS, refused at the API as well as hidden.
  See `docs/plans/platform-program/CROSS_PLATFORM_REQUIREMENTS.md`.
- **63.19 Rem0te-side contract hygiene** *(planned — conditional on Rem0te: SR-33 needs Rem0te to regenerate the interop record, SR-27 needs Rem0te to suppress automatic PSA tickets for mapped businesses or expose that setting; requested in the coordination file 2026-12-08)* —
  re-vendor the regenerated interop file; warn in the setup wizard and add a cross-peer test when both ticket paths are on.
  Also tracks the Rem0te-side review items SR-28 (R4, pause reason off the wire), SR-29 (R11, inference retry
  budget), SR-30 (mapping uniqueness with revoked rows) and SR-31 (R3, documented technician probe); the
  Clientst0r-side mitigations are in place (see `docs/security/FINDINGS_REGISTER.md`).
- **63.20 NinjaOne sign-in that works** *(shipped v3.17.903 — the provider exchanges the stored client ID and secret at the region's `/ws/oauth/token` (client credentials grant with the read-only monitoring scope, or the refresh token grant when a refresh token is stored, a rotated refresh token kept sealed), through the guarded session with no redirects and bounded timeouts, renews before expiry and keeps the token in memory only; refusals name NinjaOne's error code, never the secret; the refresh token is optional on the form and an edit can clear a stored one (audited, never shown) to switch to client credentials; tested against mocked responses shaped like NinjaOne's documentation; verify: a sync against a NinjaOne tenant — no tenant or credentials are available here (2026-12-15); found by the configuration-screen audit 2026-12-09, [CONFIGURATION_SCREENS_AUDIT](plans/integrations/CONFIGURATION_SCREENS_AUDIT.md))* — the NinjaOne
  screen stores a client ID, client secret and refresh token, but the provider reads only an access token and nothing
  exchanges the stored values for one, so a NinjaOne connection cannot sync. Exchange and refresh the token in the
  provider, then verify against a NinjaOne tenant.

**Added 2026-12-10 — integration health and policy assignment (Batch 3).**

- **63.21 Integration health view** *(shipped v3.17.890 — one page (Integrations → Integration health) over every
  connection the viewer may see: RMM, PSA, MDM, backup, security vendors, accounting, distributors, network
  controllers, Microsoft 365, warranty / tax / payment lookups, e-mail intake and Connect peers; last success, last
  attempt, last failure with its redacted message (kept after a later success), Stale when the last success is older
  than the sync interval allows, read from stored status only; permission-gated, audited Retry now for the types with
  a per-connection sync, run after the response under a per-connection lock; linked from Integrations, the system
  warnings and the dashboard Needs attention panel when a sync is failing)*
- **63.22 Duplicate and unmatched counts per connection** *(shipped — counted from the records the last sync stored for
  RMM (unresolved customer, shared serial numbers), MDM (no matched asset, shared serial numbers), PSA (companies not
  mapped) and backup (systems without an asset) shipped v3.17.890; v3.17.903 adds network controllers (UniFi, Omada,
  Grandstream: cached devices no asset holds, several devices matched to one asset; not tracked while asset import has
  never run), Microsoft 365 (enabled users without a contact of the customer, users matched by several contacts; not
  tracked for a platform-owned tenant), accounting (billed customers without a customer link, links sharing a customer
  name) and distributors (webhook events not applied to an order, orders sharing an order number), each with its own
  label on the health page)*
- **63.23 Policy assignment requests** *(shipped — request flow shipped v3.17.890: preview of the affected endpoints of
  one customer and connection, exclusions with reasons (other customer, removed, Rem0te contract route, RMM permission),
  the `automation.deploy` RMM permission with the second-person approval bound to the exact operation, hand-off,
  per-device results recorded with the provider's message, audit history; every provider is shown "not verified" on its
  configuration screen and nothing is sent to a provider until 63.24; audit 2026-12-15: the Clientst0r request side is
  complete in the code (mdm/policy_assignment.py, mdm/views_policy.py) — sending to each provider and reading its
  results back is 63.24 (needs a sandbox tenant per provider) and the Rem0te route 63.25, counted there; Clientst0r
  requests and records, the RMM or MDM authorizes and executes)* — extends the request side of 106.4.
- **63.24 Sandbox verification of policy assignment per provider** *(planned — needs a sandbox tenant per provider:
  Intune, Jamf Pro, Kandji, Android Enterprise and each RMM)* — implement each provider's assignment call (write
  permissions, Intune through group assignment), verify it against the sandbox, then mark that provider verified so
  approved requests are sent and the provider's per-device results come back without a technician copying them.
- **63.25 Rem0te policy assignment route** *(planned — needs a Rem0te contract item: a policy catalog and a
  policy-assignment proposal with per-device results; requested through the coordination file)* — until then Rem0te
  devices are excluded from requests with the reason and the assignment is done in Rem0te.
- **63.26 Syncro RMM provider** *(partial — shipped v3.17.909: read-only provider `syncro_rmm` (integrations/providers/rmm/syncro_rmm.py) reads agent-managed customer assets (GET /api/v1/customer_assets, 25 per page), RMM alerts (open in full, resolved back to the last sync; tied to an asset only when asset and customer agree), installed applications and customers from Syncro's OpenAPI reference, with bearer-token auth reusing the Syncro PSA's key and address helpers; customer mapping, serial, online state (agent-offline trigger) and last sync time come from documented fields. Not verified against a live Syncro account; OS, hardware and addresses sit in agent data the API reference does not describe and are read only when present under the names Syncro's agent-data page uses; alerts have no severity in the API (stored as warnings); no console link (no documented asset URL). v3.17.914: field names re-checked against the public OpenAPI reference (api-docs.syncromsp.com/swagger.json, 2026-12-20): every path, list key, page size, paging meta, alert status values and created_after, asset, alert and installed-application fields the provider reads are documented; agent data is not, so it is now also read from the documented `rmm_store.general` object when `properties.kabuto_information` is absent. Remaining: a live tenant test)* — owner request 2026-12-16: more RMM options for installs that do not use Rem0te. Same fault isolation and scope rules as the other providers; no privileged actions are run in the RMM.
- **63.27 N-able N-central provider** *(shipped v3.17.909 — read-only provider type `nable_ncentral`: the User-API token (JWT) is exchanged at /api/auth/authenticate for short-lived access tokens; devices from /api/devices (paged; customer and site mapping, OS, device class, last check-in), single-device refresh with the asset record (serial, make, model, IP, MAC), alerts from the active-issues route of every customer and site; setup screen. The REST docs define no online flag (online = checked in within 30 minutes) and no meaning for notificationState (N-central's state ids are used, unknown = warning); software inventory and console links not offered; not yet verified against a live N-central server)* — owner request 2026-12-16: more RMM options for installs that do not use Rem0te; same fault isolation and scope rules as the other providers; no privileged actions are run in the RMM.
- **63.28 N-able N-sight provider** *(shipped v3.17.909 — read-only provider type `nable_nsight` through the Data Extraction API at the region's server: servers and workstations per client and site (OS, IP, MAC, serial, make, model, online, last 24x7 upload), failing checks and offline/overdue/unreachable states as alerts, single-device refresh from the device's site; setup screen lists the regional servers. N-sight takes the API key only in the query string: it is kept out of logs, errors, redirects and the stored URL, and calls are paced to 60 a minute; software inventory not offered; not yet verified against a live N-sight account)* — owner request 2026-12-16: more RMM options for installs that do not use Rem0te; same fault isolation and scope rules as the other providers; no privileged actions are run in the RMM.
- **63.29 Kaseya VSA 10 provider** *(shipped v3.17.909 — read-only provider `kaseya_vsa` on the VSA 10 REST API (api.vsax.net reference): Third-Party Token ID + secret as Basic auth; devices from /api/v3/devices joined with /api/v3/assets (OS, hardware, serial, IP/MAC, last seen, console link), OData $top/$skip paging to Meta.TotalCount; Organization → customer, Site → site; notifications per device as alerts (the partner-wide list names no device; at most 1,000 devices per sync for the 3,600 requests/hour budget); installed software from the asset list; setup screen with token ID/secret. Not verified against a live VSA 10 tenant)* — provider type `kaseya_vsa`: read-only device inventory, alerts and status through the existing RMM sync (devices, customer mapping, last seen, OS, health), same fault isolation and scope rules as the other providers; no privileged actions are run in the RMM.
- **63.30 ConnectWise RMM provider** *(shipped v3.17.909 — read-only provider `connectwise_rmm` on the ConnectWise Asio platform API, separate from ConnectWise Automate: OAuth client credentials (JSON body to {region}/v1/token, configurable read scopes); endpoints from /api/platform/v1/device/endpoints plus each endpoint's details (name, OS, hardware, serial, IP/MAC, software), company and site names; online/last seen from the v2 heartbeat route (best effort, unknown is never online). ConnectWise's own reference is behind a partner login: routes come from the platform's OpenAPI document as published with a partner tool, the heartbeat route from public partner clients, and the token format was confirmed against the public token route. No alerts: the API has no alert list. Not verified against a live ConnectWise RMM tenant)* — provider type `connectwise_rmm`: read-only device inventory, alerts and status through the existing RMM sync (devices, customer mapping, last seen, OS, health), same fault isolation and scope rules as the other providers; no privileged actions are run in the RMM.
- **63.31 Pulseway provider** *(shipped v3.17.909 — read-only provider `pulseway` (integrations/providers/rmm/pulseway.py) for Pulseway's cloud or an Enterprise Server: token ID and secret (Basic auth); devices from GET /v3/devices merged with GET /v3/assets (online state, organization and site mapping, manufacturer, model, serial, OS, IP/MAC, last seen, agent version, disks, adapters for the Device Workspace), device notifications as alerts (per-device reads, skipped when the account has none and stopped once all are attributed; Pulseway has no resolved state), installed software, console links from the asset's ExternalUrl on the connection's own host. Not verified against a live Pulseway account)* — owner request 2026-12-16: more RMM options for installs that do not use Rem0te. Same fault isolation and scope rules as the other providers; no privileged actions are run in the RMM.
- **63.32 MeshCentral provider** *(shipped v3.17.909 — owner request 2026-12-16: read-only client for MeshCentral's /control.ashx WebSocket (the protocol meshctrl uses), on the established websocket-client (its process-wide cookie jar disabled, so no cookie from one connection reaches another) library (Apache-2.0, hash-locked; owner decision 2026-12-17 replaced the earlier hand-written standard-library client, its framing and handshake code removed) behind the same outbound address checks, with redirects refused and a per-message size cap: sign-in with a login token or account username and password (x-meshauth), device groups mapped to customers, devices with name, hostname, OS, device type, the address the agent connects from, online state and last connection, server-side paging (maxdeviceview), single-device refresh and "Open in MeshCentral" links; bounded timeouts, limited retries with backoff, the socket closed every time, outbound policy and TLS verification as for the other providers, https only. MeshCentral has events and notifications but no alerts, so no alerts are synced; serial, MAC, disks and adapters need per-device calls that are not made. Not verified against a live MeshCentral server)* — provider type `meshcentral`; no privileged actions are run in the RMM (only the read actions meshes, nodes, lastconnects and lastconnect can be sent).
- **63.33 Setup guides and provider list for the new RMM providers** *(shipped v3.17.909 — docs/INTEGRATION_SETUP_GUIDE.md (also the in-app Integrations guide): a section for each of Syncro RMM, N-able N-central, N-able N-sight, Kaseya VSA 10, ConnectWise RMM, Pulseway and MeshCentral with what is synced, credentials, least-privilege role, base URL or region, steps and limits, a row each in the customer/site/device-link table, an RMM troubleshooting list (bad credentials, rate limits, MeshCentral TLS, N-sight redirects) and a plain note that all seven are read-only and not yet confirmed against a live account; listings in README.md, FEATURES.md (Limited), COMPARISON.md, docs/msp-documentation.md and the Hudu and IT Glue import guides. The Integrations provider picker already lists all seven from the catalog. Guard: core/tests/test_doc_integrity.py::RMMProviderGuideTests)* — per-provider setup guides (API credentials, least-privilege role, base URL), the Integrations provider list, README and FEATURES integration listings.
- **63.34 Activate contract revision 4 with Rem0te (CR-CS4)** *(planned — conditional on Rem0te agreeing to and shipping the proposal in INTEGRATION_COORDINATION.md §18)* — vendor the agreed schemas, add the release to the tested matrix, extend cross-peer scenario s14 with the catalog actions, the six monitor kinds and session confirmation events, record confirmed sessions on the ticket, then switch `revision4.ACTIVE` on.
- **63.35 Schedule local warranty tickets** *(shipped v3.17.926 — owner decision 2026-12-24: a daily Scheduled Tasks entry `rmm_warranty_tickets`, off until an administrator turns it on, skipped while the Service Desk module is off)* — `manage.py rmm_warranty_tickets` opens them on demand; the scheduler entry runs it daily once enabled.

Acceptance: the end-to-end chain alert → ticket → diagnostics → proposal → approval in Rem0te → signed
result → verified recovery → ticket update runs in the cross-peer suite with both applications' real code.

**Sizing:** **XL** — ten parts across integrations, assets, PSA, AI and
permissions; interoperability with Rem0te is claimed only for what both
applications have passed end to end.

</details>

---

<a id="phase-64"></a>

## Phase 64 — Roles, permission groups and access settings **(L · security)** [complete]
<!-- phase: ws=F stage=1 deps="57, 63" note="64.1–64.8 shipped; portal_contract_review and vault_export are reserved flags (no feature to guard yet)" -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** 57, 63  
**Note:** 64.1–64.8 shipped; portal_contract_review and vault_export are reserved flags (no feature to guard yet)

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 64](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-64).

---

<a id="phase-65"></a>

## Phase 65 — Contract documents and digital signing **(L · sales)** [in progress]
<!-- phase: ws=B view=later deps="15, 64" next="65.10 reviewed legal wording" blocker="Starter contract wording is sample text" unblock="Legal review of the wording" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 15, 64  
**Next:** 65.10 reviewed legal wording  
**Blocked:** Starter contract wording is sample text — *unblocks when:* Legal review of the wording

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Write a contract for a client, get internal approval, send it for signature
and keep the signed result with its evidence. Separate from PSA billing
contracts (which a signed contract can start) and from the existing client
agreements and quote acceptance. Items 65.1–65.9 **shipped v3.17.669**.

- **65.1 Builder** *(shipped v3.17.669)* —
  start from a template, a copy of an earlier contract or a blank page;
  client, title, number, type, owner, account manager, dates, duration,
  renewal and notice terms, billing frequency, payment terms, currency, tax,
  one-time and recurring line items, signers and attachments. Rich text with
  headings, lists, tables and page breaks; every section can be renamed,
  reordered, left out or removed; autosave with a visible saved state and a
  conflict warning when the draft changed elsewhere.
- **65.2 Templates and clauses** *(shipped v3.17.669)* —
  seven starter templates (managed IT services, project statement of work,
  recurring support, backup and disaster recovery, security services,
  renewal, amendment or addendum), each marked as sample wording with a review note
  that blocks sending until it is replaced. Customer-only templates,
  template versions (contracts keep the text they were created with), a
  clause library, merge fields and placeholder checks.
- **65.3 Built-in signing** *(shipped v3.17.669)* —
  personal links that need no account, several signers in parallel or in
  order, internal countersignature from the signed-in staff account, typed
  or drawn signatures, consent and intent statements, decline with a
  reason, optional e-mailed 6-digit code, a phone-friendly page with no
  third-party assets, and a downloadable copy. Each signature is bound to
  the exact version and its SHA-256.
- **65.4 Open tracking and alerts** *(shipped v3.17.669)* —
  link requests, likely human views (interaction beacon with a one-use
  nonce) and verified views are kept apart; mail scanners, previewers and
  prefetchers are recognised by a heuristic and never count as views; alerts
  are de-duplicated and repeat-view alerts have a cooldown. Wording never
  claims who opened a link unless the signer verified.
- **65.5 Delivery and reminders** *(shipped v3.17.669)* —
  e-mail with retries ("accepted by the mail server", not "delivered"),
  copy-link, resend, revoke, replace a signer, link expiry, acceptance
  deadline and automatic reminders that stop when the signer signs or the
  contract closes.
- **65.6 Statuses and versions** *(shipped v3.17.669)* —
  draft, pending approval, ready to send, sent, viewed, partially signed,
  signed, declined, expired, voided and superseded, enforced on the server;
  frozen versions, revise, amend, renew, replace and void with a reason;
  approval bound to the exact version and required again after a change.
- **65.7 PDFs and evidence** *(shipped v3.17.669)* —
  an issued PDF per version and a final signed PDF with an audit
  certificate, made without fetching remote resources; an append-only
  timeline; an evidence package with SHA-256 sums.
- **65.8 Dashboard, client record and settings** *(shipped v3.17.669)* —
  search and filters, follow-up, recently viewed, awaiting approval or
  countersignature and upcoming renewals, one-time and recurring values
  shown separately; a Contracts card on the client record; deployment and
  per-customer settings for branding, alerts, reminders, expiry, signing
  rules, e-mail wording and access-log retention.
- **65.9 Permissions** *(shipped v3.17.669)* —
  uses the contract permissions of Phase 64 (64.1) through one helper per
  customer: view, view pricing, edit drafts, manage templates, submit for
  approval, approve (never the version's own author or submitter), send,
  manage signing links, countersign, void, download signed copies, view
  audit evidence and settings. Lists follow the technician's client and
  record scope; alerts are re-checked when they are created and again when
  they are delivered. Internal countersignatures need a signed-in staff
  account with the countersign permission; a customer account signs only as
  an authorized contract signer. External signers use the pages under
  `/sign/`.
- **65.10 Reviewed legal wording** *(planned)* — the starter wording is sample
  text; per-jurisdiction reviewed templates are not included.
- **65.11 Sample contract library** *(shipped v3.17.761)* — twelve starter agreements (month-to-month, 12-month and
  36-month managed services, prepaid block hours, statement of work, time and materials, master services agreement
  with a schedule, and more), each marked as not legal advice; **Use this sample** makes your own editable copy, and
  re-seeding never overwrites your edits.
- **65.12 Contract terms** *(shipped v3.17.761)* — month-to-month, annual, multi-year or custom fixed term with a
  notice period, on contract documents and billing contracts; existing contracts are mapped from their dates and keep
  billing as before.
- **65.13 E-signature before activation, conversion or billing** *(shipped v3.17.761)* — every quote, and every
  contract that is not month-to-month, needs the customer's e-signature before it is accepted, converted, activated
  or billed; changing the signed terms needs a new signature; enforced in models, services, views and scheduled jobs.
  The month-to-month exemption is a setting in Settings → Billing.
- **65.14 Viewed tracking** *(shipped v3.17.761)* — quote, invoice and contract links record first view, last view and
  view count per recipient (staff previews, email scanners and bots are not counted), shown as Sent → Viewed →
  Signed / Accepted / Paid with an audit entry, a webhook and an email to the owner.
- **65.15 Contract follow-ups** *(shipped v3.17.815–v3.17.819 — in-app notifications for quote and invoice views
  v3.17.815; linking a signed amendment to an existing billing contract v3.17.817; separate quote sign links per
  e-mail recipient v3.17.818; invoice links that open without signing in v3.17.819)* — link a signed amendment to an
  existing billing contract; a no-sign-in invoice link for leads; separate links per recipient for quotes; in-app
  notifications for quote and invoice views.

**Sizing:** **L** — a new app with its own models, background jobs, PDFs and
public signing pages; integrates with PSA billing contracts, the scheduler,
mail settings and roles.

</details>

---

<a id="phase-66"></a>

## Phase 66 — Client pulse checks **(M · client relationship)** [shipped — v3.17.808]
<!-- phase: ws=G area=crm deps="portal, scheduler" -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** G. Customer Portal & Communications · **Area:** CRM · **Depends on:** portal, scheduler

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 66](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-66).

---

<a id="phase-67"></a>

## Phase 67 — Interface, navigation and dashboard redesign **(L · usability)** [complete]
<!-- phase: ws=I area=usability deps=64 -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability · **Depends on:** 64

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 67](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-67).

---

<a id="phase-68"></a>

## Phase 68 — Commercial price book and service plans **(L · sales)** [in progress]
<!-- phase: ws=B view=later deps=15 next="68.1 staff screens; 68.2 plans on contracts; 68.3 item picker" note="Prerequisite of 103" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 15  
**Next:** 68.1 staff screens; 68.2 plans on contracts; 68.3 item picker  
**Note:** Prerequisite of 103

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

A single priced catalog and named service plans, so quotes, contracts and invoices stop typing prices by
hand. Audit: [docs/plans/COMMERCIAL_OPS_AUDIT.md](plans/COMMERCIAL_OPS_AUDIT.md). Separate from the ticket
request catalog (`ServiceCatalogItem`).

- **68.1 Price book and products** *(shipped v3.17.885 — staff screens (Billing → Price Book & Plans: books, items with price history, distributor price) and the customer price lookup used by the quote, invoice and contract editors; models and Django admin shipped v3.17.692)* — products and services with SKU,
  unit, cost, list price and markup.
- **68.2 Service plans** *(shipped v3.17.885 — plan screens (create, edit, items); a billing contract references a plan and "Apply plan" copies its hours, SLA, inclusions and prices (as bundled services, once); quotes carry a plan; plans shipped v3.17.692)* — named plans (included hours, meters, bundled
  items) that a contract can reference.
- **68.3 Catalog links on quote, invoice and contract lines** *(shipped v3.17.885 — item picker in the quote, invoice and contract bundle editors fills the customer's price and links the line; cost and list price are snapshotted once and never re-priced; another customer's own items are refused; line fields and snapshot shipped v3.17.692)* — optional product reference on
  each line type.
- **68.4 Distributor price into the price book** *(shipped v3.17.885 — "Distributor price" in the quote and invoice item picker and on the price book page copies the distributor's current price into the item cost (with history and audit) and re-prices the pick; cost refreshed from a distributor connection on
  request, with price history, shipped v3.17.816)* — copy distributor pricing at quote time.

**Sizing:** **L** — models and admin, then line-level integration across quotes, contracts and invoices.

</details>

---

<a id="phase-69"></a>

## Phase 69 — Labor rate cards and cost rates **(M · billing)** [in progress]
<!-- phase: ws=B view=later deps="2, 68" next="69.1–69.3 rates used by invoicing (with 101.4)" note="Prerequisite of 101" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 2, 68  
**Next:** 69.1–69.3 rates used by invoicing (with 101.4)  
**Note:** Prerequisite of 101

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **69.1 Rate cards** *(shipped — audit 2026-11-30: complete; first — shipped v3.17.692 for reporting; invoicing still prices ticket time at the contract rate, or $0 without a contract — fixed in Phase 101)* — bill rates by role, client and ticket type, with
  effective dates.
- **69.2 Rate snapshots on time entries** *(shipped — audit 2026-11-30: complete; first — snapshots stored v3.17.692; not yet used by invoicing, and the time screens never set after-hours or holiday rate types)* — bill and cost rate stored on
  each entry so history does not drift.
- **69.3 Remove placeholder rates** *(shipped v3.17.692 + v3.17.808 — profitability and reports v3.17.692; v3.17.808: the $60 loaded-rate fallback removed from resourcing, an unset rate shows as not set)* — replace the 60% cost assumption and the fixed fallback
  rates in profitability and reports with real rate lookups.
- **69.4 Effective-dated billable targets** *(shipped v3.17.810 — each change has an effective date and a history; utilization and capacity reports use the target in effect on each day)*.

**Sizing:** **M** — rate models, time-entry snapshot, then report changes.

</details>

---

<a id="phase-70"></a>

## Phase 70 — Contracts, recurring billing and quote conversion **(M · P0 · billing)** [in progress]
<!-- phase: ws=B stage=1 view=next order=3 deps="65, 68, 69" next="70.1 hours, rates and SLA with 70.4 contract line items" -->
**Status:** 🔵 In progress · **Priority:** P0 · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 65, 68, 69  
**Next:** 70.1 hours, rates and SLA with 70.4 contract line items

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **70.1 Quote to contract** *(shipped v3.17.885 — the quote carries a service plan and contract terms (included hours, hourly and overage rates, payment terms, SLA, inclusions, exclusions) that are part of what the customer signs; the billing contract gets them, and the chosen recurring lines become catalog-linked bundled services billed line by line; one-off lines stay with the quote invoice; an accepted, signed quote's recurring lines (one billing frequency) create
  a linked draft billing contract once, with term, start date and renewal, shipped v3.17.822)* — accepting a quote can create a billing contract after a conversion
  review: selected package, inclusions and exclusions, recurring and one-time charges, included and block hours,
  overage rates, quantities, term, frequency, payment terms, effective dates, renewal and SLA carried across;
  idempotent (a retry or reopened quote never creates a second contract, invoice or project); the signed legal
  document (Phase 65) and the billing contract stay distinct and are linked.
- **70.2 Quote to invoice** *(shipped v3.17.821)* — one-off lines copied to an invoice using the existing source link;
  never the whole contract value up front unless agreed, no one-time charge for a recurring item, prices frozen at
  acceptance, lines reference the quote and catalog item.
- **70.3 Signed document to billing contract** *(shipped v3.17.885 — contract documents carry included hours and hourly / overage rates in the signed terms; the draft billing contract gets them, the payment terms in days, the start and next billing date and the signed lines as bundled services, billed line by line when untaxed and exact, else the signed total stays the recurring amount)* — carry line items, hours, rates and next billing
  date across.
- **70.4 Bill bundle items and recurring charges** *(shipped v3.17.885 — per contract "Bill bundled services": each bundle item becomes an invoice line (with its catalog snapshot) on the recurring invoice and the consolidated invoice; frequencies convert exactly (monthly on quarterly x3, yearly on its anniversary), prorated with the base fee; one-time items billed once (a void invoice releases them); the hours x rate fallback never adds to a line-billed contract; off for existing contracts so nothing is billed twice; legacy and renewal e-signature checks include the bundle; renewals carry it without one-time items; due date from payment terms)*.
- **70.5 Database uniqueness for recurring invoices** *(shipped v3.17.690)* — constraint on contract and billing period.
- **70.6 Quote and requisition pages with a customer selected** *(shipped v3.17.867 — found by the browser acceptance pass 2026-12-06)* — with a customer selected, quote and requisition pages (list, detail and actions) open records where that customer is the owning organization or the client, and stay closed to every other customer; customer users still see only records their organizations own. The quote form labels its fields Owning organization and Client.

**Sizing:** **M** — conversions and the recurring-billing hardening.

</details>

---

<a id="phase-71"></a>

## Phase 71 — Accounting sync completion **(L · accounting)** [in progress]
<!-- phase: ws=B view=later deps=44 next="71.11 sandbox verification; 71.9 other providers" blocker="Provider capabilities verified only against mocks" unblock="QuickBooks Online and Xero sandbox accounts" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 44  
**Next:** 71.11 sandbox verification; 71.9 other providers  
**Blocked:** Provider capabilities verified only against mocks — *unblocks when:* QuickBooks Online and Xero sandbox accounts

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Builds on Phase 44, which covers customer sync, invoice create and payment pull for QuickBooks Online and Xero.

- **71.1 Invoice push safety** *(shipped v3.17.690)* — no duplicate invoice after a
  timeout, idempotency keys, row lock on push.
- **71.2 QuickBooks Online mapping fixes** *(shipped v3.17.690 — GL code to Item mapping)* — correct item and account references.
- **71.3 Xero payment account setting** *(shipped v3.17.690)* — replace the bank account placeholder.
- **71.4 Invoice update, credit memos, refunds and voids** *(shipped v3.17.885 — pushed invoices queue a sparse update (QBO) / line update (Xero) when saved and a void when voided (Xero deletes drafts; a provider-voided invoice is never revived); credit memos go out as QBO credit memos / Xero credit notes and are applied to the invoice they credit; refunds and lost disputes post as QBO refund receipts / Xero credit note plus refund payment; all through the 71.8 queue; earlier audit 2026-11-30: only local credit memos existed)*.
- **71.5 Tax-code mapping** *(shipped v3.17.885 — invoice, update and credit-memo pushes send each line's mapped tax code (QBO TaxCodeRef, Xero TaxType, exclusive amounts) and the billed tax when Clientst0r is authoritative (QBO TxnTaxDetail.TotalTax, Xero TaxAmount); only once sales tax is configured; a stale calculation is refused before sending; earlier audit 2026-11-30: helper had no caller)*.
- **71.6 Payment posting to the provider** *(shipped v3.17.885 — the accounting queue consumes payments.accounting.pending_posts(): once the invoice is in the accounting system each gateway payment / refund is posted with a request id (QBO requestid, Xero Idempotency-Key), linked to the provider payment id so the pull never re-imports it, and the source marked posted or failed; earlier: adapters existed with no caller)*.
- **71.11 Sandbox verification** *(planned)* — every QuickBooks Online and Xero capability exercised against a
  real sandbox company before it is called production ready; today all provider tests use mocked HTTP.
- **71.7 Webhooks with signature checks** *(shipped v3.17.885 — per-connection receiver /integrations/accounting/webhooks/<provider>/<id>/: QBO intuit-signature and Xero x-xero-signature HMAC-SHA256 over the whole body with the encrypted per-connection key, Xero intent-to-receive (200/401, empty body), realm / tenant checked, redeliveries acknowledged once, no provider I/O in the request — each entity becomes a queued refresh)*.
- **71.8 Retry queue and error review** *(shipped v3.17.885 — durable AccountingSyncJob outbox, scheduled task Accounting Sync Queue every 5 minutes, exponential backoff (1 min to 6 h, six attempts), definite refusals stop as Needs review; review page with retry now / cancel / resolve-with-note (audited); recurring-invoice pushes that did not complete are queued for retry; earlier audit 2026-11-30: attempts recorded only)*.
- **71.9 Other providers** *(planned)* — after QuickBooks Online and Xero, additional accounting providers
  as demand and real-provider testing allow.
- **71.10 Billing-event integrity** *(shipped v3.17.885 — stable billing-event ids (unique event key, refused duplicates counted), request ids kept across retries, credit memos reconciled by push key before a retry creates, durable queue, and a duplicate-detection report (unknown-outcome pushes, shared provider ids, multiply-created invoices, doubled payments); one invoice per contract period shipped v3.17.690)* — stable internal billing-event
  IDs, idempotency keys, durable sync queue, reconciliation and duplicate detection; ambiguous submissions
  are reconciled before any retry; posted invoices changed only via provider amendment, void or credit memo.

**Sizing:** **L** — safety fixes first, then provider capabilities one at a time.

</details>

---

<a id="phase-72"></a>

## Phase 72 — Payment processing and sales tax **(L · payments)** [in progress]
<!-- phase: ws=B view=later deps=71 next="Provider verification; payment posting to accounting" blocker="Payment providers verified only against mocks" unblock="Payment provider sandbox accounts" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 71  
**Next:** Provider verification; payment posting to accounting  
**Blocked:** Payment providers verified only against mocks — *unblocks when:* Payment provider sandbox accounts

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **72.1 Stripe** *(shipped v3.17.690 — needs verification with test-mode keys)*.
- **72.2 GoCardless** *(shipped v3.17.690 — needs verification with sandbox keys)*.
- **72.3 Portal billing** *(shipped v3.17.690)* — invoices, balances and online payment for
  customers.
- **72.4 Payment webhooks, refunds and idempotency** *(shipped v3.17.690; posting payments to accounting planned under 71.6)*.
- **72.5 Tax providers** *(shipped v3.17.690 — needs verification with sandbox credentials)* — real Avalara and TaxJar calls, and no silent zero tax on failure.
- **72.6 Quote tax default** *(shipped v3.17.690)* — warn instead of defaulting to zero.

**Sizing:** **L** — provider code needs sandbox testing before release.

</details>

---

<a id="phase-73"></a>

## Phase 73 — Procurement, distributors, licensing and warranty lifecycle **(L · procurement)** [in progress]
<!-- phase: ws=C view=later deps="4, 13, 68" next="73.3 live distributor verification; 73.8, 73.9" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation · **Depends on:** 4, 13, 68  
**Next:** 73.3 live distributor verification; 73.8, 73.9

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **73.1 Software licensing** *(shipped v3.17.885 — Google Workspace license sync: per-customer service-account connection (sealed key, domain-wide delegation, read-only licensing scope), Enterprise License Manager assignments per SKU into subscriptions and seats; audit 2026-11-30: Google Workspace sync not built; shipped v3.17.699)* — license subscriptions,
  seat assignments, renewals and utilization alerts; Microsoft 365 and Pax8 sync; per-customer monthly
  license cost feeds the Pricing Advisor (a subscription without a unit cost leaves the cost unknown).
- **73.2 Distributor ordering** *(shipped v3.17.885 — submit a purchase order to a distributor from the order page (confirmation, one live submission per distributor, audit), order status and tracking refresh by hand and on the scheduled distributor probe; audit 2026-11-30: provider place_order methods existed, unused)* — submit purchase orders to distributors, order status.
- **73.3 Distributor adapters** *(partial — Ingram Micro calls follow the connection's API environment (Production or Sandbox on the connection screen; the /sandbox paths were hard-coded; existing Ingram connections stay on Sandbox after the upgrade until an administrator switches them), Ingram invoice details read for vendor bills, TD SYNNEX catalog listing reported as not available on the provider screen and in the adapter instead of an empty catalog, shipped v3.17.926; live verification against real distributor accounts and further distributors planned)* — production endpoints, TD SYNNEX catalog, further
  distributors.
- **73.4 Receiving to inventory and assets** *(shipped v3.17.885 — receiving writes stock movements (stock_in per line into the MSP's inventory item for the SKU), complete asset records (cost, supplier, PO number, purchase date; existing serials completed, not duplicated), a per-line destination, and validated all-or-nothing receipts with errors shown instead of swallowed; audit 2026-11-30: receiving created receipts, back-orders and assets)* — stock movements, complete asset records, no
  swallowed errors.
- **73.5 Warranty consolidation** *(shipped v3.17.885 — one lookup path (integrations.warranty_lookup) used by the scheduled check, the asset page's "Check warranty now" and the connection test; WarrantyConnection is the only credential store (System Settings credentials migrated); live Dell TechDirect, HP Inc. and Lenovo adapters, HPE recognised without an API; Integrations → Warranty lookups page)* — one warranty lookup path and credential store.
- **73.6 Asset acquisition cost and replacement history** *(shipped v3.17.811)* — purchase cost, supplier
  and PO/invoice number on the asset; "replaced by" link to the newer asset (same customer, no loops) with
  the replacement date, shown in both directions on the asset page.
- **73.7 Vendor bills** *(shipped v3.17.926 — vendor bills with lines linked to purchase order lines and receipts, entered by hand or imported from a distributor's invoice data (Ingram); three-way match of price, quantity received and quantity ordered with tolerances in Settings → Billing → Vendor bills; a mismatch blocks approval unless someone allowed to approve invoices gives a reason, audited; an approved bill is pushed once to QuickBooks Online (Bill) or Xero (ACCPAY) through the accounting queue, reconciled by push key before any retry; vendor returns (RMA) against received lines with status, expected and received credit, credit applied to a later bill from the same vendor; received lines billed to the customer once as account charges on Ready for Billing (orders from a quote are billed by the quote's invoice))*.
- **73.8 Customer credit for goods returned after billing** *(planned)* — when a received line already billed to the customer is returned to the vendor, offer the matching customer credit.
- **73.9 Vendor credit as a provider credit document** *(planned)* — push applied RMA credit as a QuickBooks Online VendorCredit / Xero supplier credit note instead of a negative bill line, and verify vendor bill pushes against real accounting companies.

License reconciliation, renewal deadlines and vendor cost checks continue in [Phase 154](#phase-154).

**Sizing:** **L** — licensing first, then procurement wiring.

</details>

---

<a id="phase-74"></a>

## Phase 74 — Backup monitoring, backup management and endpoint health **(XL · P1 · backup)** [in progress]
<!-- phase: ws=D stage=2 view=next order=8 deps="63, 82; St0r API (74.7)" next="74.13 opt-in provider actions; 74.7 when the St0r API lands" blocker="74.7 needs St0r’s integration API (in development, St0r PR #54)" unblock="St0r ships /api/v1 with scoped tokens" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 63, 82; St0r API (74.7)  
**Next:** 74.13 opt-in provider actions; 74.7 when the St0r API lands  
**Blocked:** 74.7 needs St0r’s integration API (in development, St0r PR #54) — *unblocks when:* St0r ships /api/v1 with scoped tokens

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **74.1 Backup monitoring framework** *(shipped v3.17.695)* — jobs, runs, repositories with capacity,
  restore tests, alert policies and alerts (with tickets), customer and device views, MSP-wide connections
  with per-customer mapping. Stale data is shown as stale, never healthy. See `docs/BACKUP_MONITORING.md`.
- **74.2 Standalone backup providers** *(shipped v3.17.885 — commercial products: Comet Backup (74.8) and Veeam
  Backup & Replication (REST API, job level, read-only) polled with sealed credentials and bounded timeouts;
  Proxmox Backup Server polling and signed push reports for restic, Borg and Kopia shipped v3.17.695; verification
  against real servers pending)* — commercial products as they
  can be tested.
- **74.3 Rem0te backup and endpoint health** *(planned)* — needs additions to the Rem0te contract.
- **74.4 Security product adapters** *(moved to 84.5 — one plan for security vendor connectors)* — replace the Defender stub; further vendors.
- **74.5 Device workspace panels** *(shipped v3.17.885 — security panel (security alerts naming the device,
  vulnerabilities matching its RMM-reported software) and events panel (event layer, every source), customer- and
  permission-scoped; backup panel shipped v3.17.695)*.
- **74.6 Compliance backup evidence** *(shipped v3.17.695 — the evidence pack reads backup monitoring data; audit 2026-11-20)* — replace the hard-coded zero.

**Added 2026-11-20 — unified backup management (P1).** Extends the framework above; no second backup module and
no backup engine inside Clientst0r. Every provider is an implementation of the existing provider interface
(`backup_monitoring/providers/base.py`) feeding the same jobs, runs, repositories, restore tests, alerts and
tickets. Several connections per provider are already supported (MSP-wide or per customer); each new provider
keeps that. Specification: `docs/plans/backup-integrations/README.md`.

- **74.7 St0r / UrBackup provider** *(planned — read-only first; needs a versioned service API in St0r)* —
  several St0r installations, each mapped to one or more customers and sites; protected clients, file and
  image backup status, last success and failure, job history, running jobs, storage, retention, replication
  status and lag, restore-test results and server health, as far as St0r's API provides them. Clientst0r never
  reads St0r's database or UrBackup's files. St0r API requirements are recorded in the St0r repository roadmap.
- **74.8 Comet Backup provider** *(shipped v3.17.885 — read-only admin API provider: users, devices, protected
  items, storage vaults, job history, restore counts, version and licensing counts; explicit account-to-customer
  mapping; deep links; real-server verification pending; replication status and webhooks not yet read)* — several Comet Management Servers; users,
  devices, protected items, storage vaults, policies, job history, last success, storage use, retention,
  restore activity and licensing counts through the documented admin API, using an administrator account
  limited to the needed permissions. Devices map to existing assets by stable provider identifiers; no
  duplicate inventory records. Deep links to the Comet console for devices, protected items and history.
- **74.9 Backup overview and protection coverage** *(shipped v3.17.885 — overview page across providers with
  filters, coverage against the asset inventory (verified / failed / overdue / not protected / unknown), suggested
  matches in a review queue, separate backup, replication, integrity-check and restore columns; no site column yet (assets carry no site);
  audit 2026-11-30:
  per-customer dashboard existed)* — one page across all providers: customer, site,
  device, provider, protection status, last success, backup age against the RPO, replication, restore
  verification, storage, open alerts and related tickets, filterable. Coverage compares the asset inventory
  with provider inventories: verified, failed, overdue, not protected, unknown. A device whose backup identity
  is not yet matched is **unknown**, never "unprotected"; uncertain matches wait in a review queue. Backup
  success, replication success, restore verification and recoverability are separate states; none is
  inferred from another.
- **74.10 Backup alerts on the event layer** *(shipped v3.17.885 — RPO, replication failed / lagging,
  unprotected-device and restore-failure kinds; tickets resolve only after a later successful backup or a recorded
  technician decision; audit 2026-11-30: failed, missed, capacity and stale kinds with dedup and tickets existed)* — failed, missed and overdue-against-RPO backups,
  unprotected devices, storage near capacity, replication failure and lag, failed restore tests, server
  offline; deduplicated by provider event identity so repeated delivery never opens a second ticket; flows
  into the existing alert-to-ticket policy and the Phase 82 event layer. A ticket closes only after a later
  successful backup or a recorded technician decision.
- **74.11 Permissioned backup actions** *(partial — recovery points shipped v3.17.926 (PBS snapshots, Veeam restore
  points tied to jobs, Comet snapshots from job history labelled as such; as-of time, stale labelling, retention
  compliance against a per-customer policy on the Alert policy page); restore requests shipped v3.17.926 (technician or,
  where the customer's policy allows, a portal user with ticket permission; ticket + PSAApproval; approved on the request
  page by a second person holding the new `approve_backup_restore` permission with password step-up; progress recorded
  by a person; audited; no provider is ever called); restore tests with evidence files and scheduled "restore test due"
  reminders (off by default) shipped v3.17.926; starting a backup and any provider-side restore action planned as
  74.13)* — start a backup, view schedules,
  configuration and retention, request a restore and follow its status, where the provider's API supports it
  (checked per connection from the provider's reported capabilities). Restores and anything destructive need
  a permission of their own, step-up authentication and an audit record; ordinary technicians never get
  provider-administrator operations.
- **74.12 Backup reports** *(shipped v3.17.885 — per-customer protection and restore-verification report on
  screen, PDF and CSV; coverage added to the evidence pack; `protection_report()` ready for 89.2)* — per-customer protection and restore-verification report (PDF/CSV),
  feeding the evidence pack (74.6) and service reviews (89.2).
- **74.13 Opt-in provider restore and backup actions** *(planned, added 2026-12-24)* — for a provider whose API
  supports it, an explicit per-connection opt-in (default off) to start a backup or hand an approved restore request to
  the backup product, with a separate write credential, the restore approval and step-up of 74.11, an audit record and
  the result read back; never for providers without a documented action API. Also: listing Comet vault snapshots
  without a live device connection when the API allows it.

Customer-portal backup status is 77.8; backup billing from verified counts is 92.6.

**Sizing:** **L** — framework, then providers, then Rem0te contract changes.

</details>

---

<a id="phase-75"></a>

## Phase 75 — Profitability analytics, customer commercial portal, onboarding wizard and executive dashboard **(L · analytics)** [in progress]
<!-- phase: ws=H stage=5 view=later deps="68–74" next="75.2 customer commercial portal; 75.5 permissions" -->
**Status:** 🔵 In progress · **Priority:** P3\* · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting · **Depends on:** 68–74  
**Next:** 75.2 customer commercial portal; 75.5 permissions

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **75.1 Profitability analytics** *(shipped v3.17.692; audit 2026-11-20: reports use three revenue definitions — one includes tax, one counts unbilled bundles, one uses contract terms — unified in Phase 102.7, shipped v3.17.768)* — margin by client, contract, plan and service line from
  rate snapshots.
- **75.2 Customer commercial portal** *(shipped v3.17.885 — portal Billing → "Plans, agreements & backups" for billing contacts: the customer's plans with their own prices, customer-visible items and entitlements, active agreements (term, billing, payment terms, hours remaining, inclusions, billed services) and backup job status with the time the data arrived; device health is the portal Health page (78.6); invoices and payment shipped earlier)* — plans, invoices, device health and backup status.
- **75.3 Commercial onboarding wizard** *(shipped v3.17.700)* — new-customer onboarding (customer, locations,
  quantities, service plan and add-ons from the price book, contract template, SLA, billing, accounting mapping,
  payment, RMM, backup, warranty, draft quote or agreement, approval, activation) and lifecycle changes (plan
  change, users, devices, locations, renewal, price increase, offboarding). Commercial changes are drafts that go
  through approval; missing prices stay missing.
- **75.4 Executive dashboard** *(shipped v3.17.693 — backup and license cards follow those modules)* — recurring revenue, margin, renewals and receivables.
- **75.5 Commercial permissions** *(shipped v3.17.885 — the new price book, plan, picker and portal screens enforce the pricing permissions server-side (customer users 403; reading needs a pricing, quoting or invoicing permission; cost and margin only with pricing_view_internal_cost_rates, in pages and JSON); customer users editing their own billing contract can no longer change hours, rates, payment terms or bundled services; pricing, profitability, payments and tax permissions shipped v3.17.690–692)* — roles for rates, cost visibility and payments.
- **75.6 Executive dashboard drill-down** *(shipped v3.17.693)* — drill from every metric to the
  underlying records, with date, customer, service-line and location filters; estimates labelled as not
  accounting-certified.
- **75.7 Onboarding choice lists usable** *(shipped v3.17.857)* — the wizard's radio and checkbox lists (customer
  step "Create a new customer / Use an existing customer", add-ons, distributors) were styled as text boxes and showed
  as blank boxes that never looked selected; they render as labelled radio and check inputs.

**Sizing:** **L** — depends on Phases 68–74.

</details>

---

<a id="phase-76"></a>

## Phase 76 — Profitability and pricing advisor **(L · OPTIONAL AI)** [shipped — v3.17.696]
<!-- phase: ws=E -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** E. Sales & CRM · **Area:** CRM

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 76](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-76).

---

<a id="phase-77"></a>

## Phase 77 — Customer command center portal **(XL · portal)** [planned]
<!-- phase: ws=G area=psa stage=5 view=later deps="72, 73, 74" next="77.1 unified customer dashboard" -->
**Status:** ⬜ Planned · **Priority:** P3\* · **Workstream:** G. Customer Portal & Communications · **Area:** PSA · **Depends on:** 72, 73, 74  
**Next:** 77.1 unified customer dashboard

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **77.1 Unified customer dashboard** *(partial — portal home page shipped v3.17.926: open tickets, approvals waiting on the user, published business reviews, invoices due for billing contacts and assets/warranty for co-managed IT users, each only where the user's role and the customer's settings allow it, no MSP-internal data; the IT health, licensing, plan/allowance, quote and maintenance sections are planned)* — sections for IT health, backup and recovery, services and
  contracts (plan, allowances, renewals), licensing, service desk, financial (invoices, payments, quotes,
  receipts and provider-hosted payment methods), maintenance and communications.
- **77.2 Customer self-service requests** *(planned)* — new and removed users, licenses, hardware, upgrades,
  services, quote and purchase approvals, contract review, tickets, and invoice download and payment. Anything
  affecting pricing, contracts, security or infrastructure requires MSP approval.
- **77.3 Multi-location views** *(partial — location limits for portal and co-managed IT users shipped v3.17.926: admins pick one or more of the customer's locations per member on Roles -> Portal access (`portal.PortalLocationScope`); tickets (their site), approvals tied to tickets and co-managed assets (placement at a location) are filtered, and a record with no location is visible only to members with no limit, except the member's own tickets, which stay visible whatever their site (owner decision 2026-12-24); documents have no location so a limited member gets no customer documents; limited co-managed users cannot add assets or documents. Planned: location filter for invoices and per-location dashboards, a location on assets and documents, tenant-level (customer group) permissions)* — tenant and location-level permissions.

Depends on Phases 72, 73 and 74.

**Added 2026-11-20 (planned):**

- **77.8 Backup status for customers** *(partial — recovery report in the portal shipped v3.17.926: protected and
  unprotected systems, last successful backup, last verified restore, recovery points summary and open restore
  requests, customer-scoped, stale data labelled, off by default per customer (Alert policy); backup-related tickets
  not listed there yet)* — protected-device counts, backup health, latest backup and restore
  verification, backup-related tickets; never backup contents or internal provider configuration. Needs 74.9.
- **77.9 Maintenance notices and managed assets** — scheduled maintenance from the status page and the
  customer's managed devices (with MDM compliance once Phase 106 lands), filtered by portal permissions.
- **77.10 Co-managed IT access** *(shipped v3.17.915 — the MSP switches co-managed access on per customer (off by default; Customer → More → Co-managed IT access, `portal.CoManagedAccess`, separate switches for asset and documentation editing) and gives the customer's own members the built-in "Co-managed IT" add-on role (`portal_comanaged_it` + the organization's tickets, filing and public replies; delegation rules apply, never to MSP staff). In the portal they get the organization's tickets (internal notes never shown or writable), new Assets pages (list/detail of inventory fields, add/edit while allowed; no notes, custom fields or purchase cost) and Documentation pages (shared published documents with internal blocks stripped and the customer's own documents; write and edit customer-written documents while allowed; never the global KB or MSP-internal documents). Credentials stay on the existing portal vault path (sharing rule, policy, approvals); no billing, other customers or staff pages. Every request a co-managed IT user makes on portal pages and every switch / role change is in the audit log. Remaining: co-managed IT users reply to tickets but do not change status, priority or assignment; no asset delete)* — a customer's own IT staff sign in with a restricted role that works that customer's tickets, assets and documentation (and credentials only through the vault policy and its approvals), never MSP-internal notes, other customers or billing administration; every action audited. Added 2026-12-20 from the competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)).

**Sizing:** **XL** — the largest portal surface; split into release-sized slices by section.

</details>

---

<a id="phase-78"></a>

## Phase 78 — Customer health score **(M)** [shipped — v3.17.814]
<!-- phase: ws=H deps="66, 74, 75" -->
**Status:** ✅ Complete · **Priority:** — · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting · **Depends on:** 66, 74, 75

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 78](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-78).

---

<a id="phase-79"></a>

## Phase 79 — Agit8or Connect: secure application-to-application integration **(XL · integrations)** [in progress]
<!-- phase: ws=D view=next order=10 deps="Rem0te contract" next="79.29 needs an owner-approved public harness release" blocker="79.6 is Rem0te work; 79.7 would duplicate Phase 63 over a second channel" unblock="Decision on one Rem0te channel; Rem0te Stage 8" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** Rem0te contract  
**Next:** 79.29 needs an owner-approved public harness release  
**Blocked:** 79.6 is Rem0te work; 79.7 would duplicate Phase 63 over a second channel — *unblocks when:* Decision on one Rem0te channel; Rem0te Stage 8

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

A reusable, self-hosted standard for Agit8or applications to discover, pair, authenticate and exchange
events with each other, starting with Clientst0r and Rem0te. It runs alongside the existing
`ticket-rmm-v1` link, which keeps working unchanged.

- **79.1 Protocol and SDKs** *(shipped v3.17.692)* — versioned protocol and OpenAPI spec;
  Python and TypeScript SDKs checked against shared test vectors.
- **79.2 Pairing and credentials** *(shipped v3.17.692)* — single-use, short-lived pairing
  codes with administrator approval on the receiving side; a key pair per connection; short-lived access
  tokens; no long-lived shared API keys.
- **79.3 Permissions and customer grants** *(shipped — audit 2026-11-30: complete; first — framework and three read/publish scopes shipped v3.17.692)* — human-readable scopes in
  risk tiers; explicit per-customer grants; per-grant revocation and an emergency disconnect.
- **79.4 Signed events and webhooks** *(shipped v3.17.692 — signed, replay-protected delivery; audit 2026-12-24: incoming events of a negotiated MSP status profile ARE acted on since v3.17.918 (79.73: state and incidents applied, optional tickets from `profiles._maybe_ticket`); other event types are stored only)* — signed, replay-protected
  delivery with retries and a failed-delivery queue.
- **79.5 Connection wizard and credential dashboard** *(shipped v3.17.692)* — off by default
  until enabled by an administrator.
- **79.6 Rem0te side** *(planned)* — implemented in the Rem0te repository against the shared contract.
- **79.7 Device sync, alert tickets, ticket-to-device and approved remote actions over Connect** *(planned)*.

**Secure HTTPS Quick Connect** — guided, default-deny connection setup on top of this protocol; audit, design and increment plan in [docs/plans/quick-connect/](plans/quick-connect/AUDIT.md). Connect stays off by default; Quick Connect is not offered on production installations until 79.23 and 79.24 pass.

- **79.8 Connect hardening from the Quick Connect audit** *(shipped v3.17.743 — findings QC-04, 08, 09, 10, 11, 12, 14 fixed and QC-03 in part; the SDK's fallback transport loopback gap moves to 79.12)* — outbound requests never reach loopback or link-local addresses and use only the approved port, approvals respect the kill switch, a public address is required before pairing, unauthenticated refusals no longer grow the audit log, and a request claiming an existing installation needs a second administrator.
- **79.9 Browser-mediated bootstrap** *(shipped v3.17.748 — off by default behind a per-installation Quick Connect switch; serves qc-bootstrap and qc-source-binding, the diagnostics probe follows with 79.18)* — the administrator authorises the connection in the other application's own admin page; a short-lived, single-use, signed invitation and an authorization code with PKCE replace typed codes; no password ever passes between applications.
- **79.10 Default-deny source policy for Connect** *(shipped v3.17.746)* — Connect endpoints refuse every address until one is authorised, with IPv4 and IPv6 addresses and ranges, explicit deny winning, no allow-all and no implicit trust for private addresses, checked before any authentication and independent of the general API settings; reuses the API access policy engine.
- **79.11 Per-connection inbound addresses** *(shipped v3.17.746)* — a second, per-connection allowlist that every request must also pass; a request is bound to the connection whose address rule it matched, so shared NAT addresses stay separated by key; unexpected sources are refused and shown, never added automatically.
- **79.12 Approved outbound destinations** *(shipped v3.17.746 — includes the SDK fallback transport's loopback fix)* — per connection: host, port, approved addresses, trust anchor and expected identity; every resolved and connected address is checked against the approved set; an address change blocks the connection until an administrator approves it and it is retested.
- **79.13 Two-sided authorization** *(shipped v3.17.750)* — each side approves permissions, customers and the other side's source address independently; the reverse direction is its own approval; elevated permissions and widening network changes need a second administrator.
- **79.14 Staged configuration changes** *(shipped — network changes v3.17.746, permission and customer changes v3.17.750)* — network and permission changes are staged with a preview of who gains or loses access, approved, and committed atomically; rollback only ever narrows access; changes reach every worker through a policy version.
- **79.15 Certificate verification and pinning** *(shipped v3.17.746)* — certificates are always verified, an IP address is accepted only when the certificate names it, a private CA can be set per connection, and an optional public-key pin is available; a failure blocks the connection.
- **79.16 Connection health states** *(shipped v3.17.752)* — Pending Setup, Awaiting Approval, Awaiting Network Authorization, Testing, Connected, Degraded, Offline, Security Blocked, Suspended and Revoked, from separate transport, TLS, authentication, authorization and operational checks every 60 seconds with jitter and hysteresis; "Connected" only after every test passed.
- **79.17 Automatic reconnection** *(shipped v3.17.752 — the delay ladder uses ±20% jitter so waits never fall near zero)* — backoff from 10 seconds to 15 minutes with jitter and a circuit breaker, restart-safe on the scheduler; never after a revocation, suspension, identity or certificate change, unauthorised address or other security failure, and the evidence of a security failure is kept.
- **79.18 Event queue recovery** *(shipped v3.17.752)* — events wait while a peer is offline instead of being used up by retries, drain in order on recovery, expire by age, and can be requeued from the failed list.
- **79.19 Connection alerts** *(shipped — email, system warnings and the bell v3.17.752; event layer, webhook, muting and a ticket per incident v3.17.754)* — status changes go through the shared event layer and existing notification channels, with deduplication, rate limits, muting and recovery notices; an optional ticket per incident, never one per check.
- **79.20 Connection diagnostics** *(shipped — fifteen checks v3.17.752; history tab, redacted export, diagnostics in the activation gate and a full run every 15 minutes v3.17.754)* — fifteen independent checks from DNS to reverse connectivity, each with a result, explanation, next step, error code and time, a run history, and a redacted export.
- **79.21 Public Agit8or Connect standard** *(shipped v3.17.885 — first tagged release v1.2.0 of the public repository (github.com/agit8or1/agit8or-connect, 2026-12-08: SDKs 1.2.0, protocol agit8or-connect/1 revision 1.1 plus negotiated extensions); Clientst0r pinned to it in docs/agit8or-connect/PIN.json, every vendored test vector byte-identical and checked by a test; public repository published 2026-11-21 with its hardening work merged)* — a public repository with the specification, OpenAPI, message schemas, test vectors, conformance tests, a reference peer, examples and an integration guide; this repository keeps a pinned copy.
- **79.22 SDK updates for protocol revision 1.1** *(shipped — audit 2026-11-30: complete; first — specification, OpenAPI, test vectors and Python/TypeScript SDK support shipped v3.17.747; publishing in the public repository is 79.21)* — Python and TypeScript support for the optional bootstrap, source-binding and diagnostics extensions with new test vectors; version 1 messages and vectors unchanged, so version 1 peers keep working.
- **79.23 Independent interoperability testing** *(shipped v3.17.887 — 2026-12-09 runs, both on one host over real HTTPS with a per-run test CA: Clientst0r↔Clientst0r 32/32 steps (C02 passes since 79.26; `docs/plans/quick-connect/evidence/interop-20261209T084624Z.md`), Clientst0r↔public reference peer (agit8or-connect v1.2.0, unmodified, HTTPS worker) 28/28 steps including the TypeScript SDK client (`refpeer-20261209T085440Z.md`): default deny on both layers, both pairing flows, permissions, address and certificate changes, outages and recovery, revocation and suspension; driver fixes only (union-route source rule, POST test call, the peer's requested scopes); Quick Connect with the reference peer is 79.29)* — Clientst0r and the reference peer connect over real HTTPS on one host, covering both pairing flows, address and certificate changes, outages and recovery, without changes to host firewalls, DNS or proxies.
- **79.24 Security review of Quick Connect** *(shipped v3.17.885 — independent review 2026-12-08 (docs/agit8or-connect/SECURITY_REVIEW_2026-12-08.md), findings fixed; owner sign-off 2026-12-09, accepting the review's recommendations and the L2/L4 residual risks (v3.17.888); audit 2026-11-30: limitations document existed, review outstanding)* — an independent review, an updated threat model and limitations, and owner sign-off before Quick Connect is offered on production installations.
- **79.25 Quick Connect wizard** *(shipped — wizard v3.17.748, connection test before Connected v3.17.750; automatic retests follow with 79.16–79.18)* — enter a host name or address (HTTPS on 443 by default), check the network and certificate, authorise in the other application, compare the code, choose permissions and customers, allow the other side's address, watch the tests, and only then see Connected.
- **79.26 Suspended is not revoked** *(shipped v3.17.885 — a suspended connection answers connection_suspended only to its own key holder from an admitted address; the other side shows "Suspended by the other application", is not blocked, checks every 15 minutes and reconnects after a resume or kill-switch release without pairing again)* — a suspended connection answers with its own protocol error, so
  suspend → resume and a kill-switch release recover without pairing again (today the other side treats suspension
  as revocation and blocks the pair; found by the 79.23 harness).
- **79.27 Accurate reason after a revoke** *(shipped v3.17.885 — the revoking side keeps a 7-day revocation notice on its token endpoint only and answers the verified key holder connection_revoked, never a token; the other side shows "Revoked by the peer"; the previously approved addresses can reach the token endpoint for those 7 days, see LIMITATIONS.md)* — the other side shows "revoked by the peer" rather than
  "source not authorised" once a connection is revoked.
- **79.28 Administrator-approved initiator port** *(shipped v3.17.885 — a responder accepts initiator ports besides 443 after a fresh password and a second administrator's approval through a protected change; ports below 1024, 443, well-known database/cache/cluster ports and more than 4 ports are refused; removals take effect at once; audited; Initiator ports card on the Network page)* — let a Quick Connect responder accept an initiator on
  an approved port other than 443.
- **79.29 Quick Connect with the reference peer** *(planned — conditional on an owner-approved public agit8or-connect release whose HTTPS harness worker (`python/agit8or_connect/harness/state.py`) persists Quick Connect attempt state across its worker processes; today an attempt can be lost between requests, so the 2026-12-09 reference-peer run (79.23) covers the code flows only)* — run Quick Connect (protocol revision 1.1) between Clientst0r and the reference peer over HTTPS, both directions.
- **79.70 Hub kit pinned (catalog 0.4.0, SDK 1.3.0-rc.1)** *(shipped v3.17.918 — the clientst0r hub kit generated with `tools/host_kit.py` from agit8or-connect 34da998 is kept under `docs/agit8or-connect/kit/` with its checksums, disabled `host.json` (hub role; peers rem0te, OPNMGR, St0r) and the catalog; the SDK directory module is adopted byte-identical, checked by a test)* — the reviewed upstream commit and catalog are the trust anchor for the hub work below.
- **79.71 Customer import and sync wizard (customer-directory/1)** *(shipped v3.17.918 — Connected Applications → a connection → Customers: import selected companies from rem0te, OPNMGR or St0r (preview, every row starts at Skip, create / link / rename / keep / take name, confirm), populate the other application by offering selected organizations (none by default, at most 500, never one imported from the same connection), review unmapped companies and conflicts, scheduled previews that never apply anything, per-link name authority (Clientst0r by default, reverse synchronization per company); `customers:discover` is a separate read permission with no tenant access, and importing or linking never creates a tenant grant; the extension is advertised in discovery and negotiated from the other installation's identity-checked discovery at pairing or at a capability check; links are unique per installation, connection, peer installation and remote id; after a disconnect and a new pairing with the same installation, the import offers the company linked to the same remote id on the earlier connection as a suggestion (still a decision; shipped v3.17.926); tested with in-process reference peers only, not yet with running rem0te, OPNMGR or St0r installations)* — Clientst0r as the customer directory of record for the connected MSP applications.
- **79.72 Customers across connected applications** *(shipped v3.17.918 — one page and a per-organization view listing each organization's linked or granted companies in rem0te, OPNMGR and St0r, open alerts and linked tickets from the Rem0te ticket integration and the profiles, alerts received over Connect, last synchronization and synchronization errors, from local records only; device, firewall and backup health from the 79.73 profiles counted per state with the time observed, and current, stale, source disconnected and not reported kept distinct; not yet run against live applications)* — the hub's consolidated customer view.
- **79.73 Hub synchronization engine and MSP profiles** *(partial — v3.17.918: inbound receipts and sync cursors from the upstream `integration/sync.sql` as a Django migration (connect 0011), SDK `sync.py` and `catalog.py` adopted byte-identical, the catalog verified against the pinned manifest digest, `prepare` / `apply_change` in the receiving transaction with the connection and grant locked; negotiated profiles rem0te-clientst0r/1, opnmgr-clientst0r/1 and st0r-clientst0r/1 advertised and accepted (alerts, device health, firewall inventory and health, VPN, posture, drift, backup health) with unknown members dropped, revision order, duplicates and stale revisions ignored, equal-revision conflicts recorded and not applied; optional tickets for incidents (off by default, medium severity and up; the existing Rem0te ticket integration keeps ownership so no second ticket is opened), a source's "resolved" added as a note and never closing a ticket, ticket status / lifecycle returned through the durable outbox only to the originating connection and incident; receipts pruned after 30 days. v3.17.926: conflicts keep the validated data that was not applied and are resolved on Connected Applications → a connection → Synchronization (keep local, accept the other application's value only while active, granted and still the latest revision, or dismiss; resolved by / at, audited, customer-scoped); reported Rem0te devices and St0r backup clients are linked to RMMDevice / ProtectedSystem / Asset of the same customer, suggested by external id or serial number, never by a name, confirmed by an administrator (one asset carries both its endpoint and backup record); per-connection reconciliation report (current / stale / disconnected / conflicting, last successful synchronization, CSV export); Rem0te `incident_id` treated as the ticket-rmm-v1 `alert_id` so one alert gets one ticket whichever channel is first, replays included; a disconnect keeps every local record and an incident reported again after a new pairing with the same installation links to its earlier ticket. Not done: firewall subjects linked to assets (79.79), pull reconciliation (the 0.4.0 profiles are push only), a MariaDB run of the profile tests (CI), a live run against running applications)* — receive what the connected applications report and return ticket status.
- **79.74 Connected Applications management dashboard** *(partial — v3.17.918: the index shows one row per connection from local records only (product and icon, name, address, remote version, protocol and negotiated capabilities, status, last success / inbound / outbound, customer grants, links and directory conflicts, pending and failed events, key rotation next date and last error) in a fixed number of queries; the detail page gains Synchronize now (a customer directory preview, when negotiated) and Retry failed jobs (requeues every failed event); Test, Rotate key, Suspend / Resume, Diagnostics, Disconnect and Revoke already existed. v3.17.926: the certificate expiry seen by the last diagnostics run is kept on the connection and shown with the days left (warning under 21 days, expired, or not checked yet), compatibility (protocol version supported here, negotiated extensions, the expected status profile, the SDK version here; the other side's SDK version is shown as not reported because discovery does not carry it) and open synchronization conflicts per connection. Not done: latency, the other application's SDK version (needs a discovery member, asked in INTEGRATION_COORDINATION.md Q-SYNC-5), and a re-authentication step on Suspend and Rotate (they keep their existing behaviour); not run against live applications)* — one place to run every connection.
- **79.75 Extended MSP contracts (company details, sites, contacts, assets, inventories)** *(planned — conditional: msp-company/1, msp-site/1, msp-contact/1, msp-asset/1, msp-ticket-sync/1, msp-backup-inventory/1 and msp-endpoint-inventory/1 do not exist in the agit8or-connect catalog yet; they need versioned, negotiated upstream contracts with schemas and fixtures before any host advertises them; business contacts need their own grant; proposal drafted in docs/agit8or-connect/proposals/MSP_CONTRACTS.md (v3.17.918); v3.17.926: a receive path for msp-company/1, msp-site/1 and msp-contact/1 is prepared and switched off (`connect/msp_contracts.py`, nothing advertised, `OFFERED` empty): draft-schema validation, the customer only through the connection's grant and an existing customer-directory link, `contacts:read` for contacts, per-record revisions, pending sites and contacts until an administrator links or creates them, field-level authority with field conflicts; proposal fixtures in docs/agit8or-connect/proposals/examples; what Clientst0r accepts and the open questions are in INTEGRATION_COORDINATION.md (2026-12-24); not advertised, not usable on any connection)* — synchronize more than ids and names once the contracts exist.
- **79.76 In-repository SDK aligned with the public SDK** *(partial — v3.17.918: 13 modules byte-identical to SDK 1.3.0-rc.1 (audit, canonical, discovery, jws, keys, pairing, quick_connect, replay, rotation, scopes, tenants, tokens, webhooks; with directory from 79.70, `docs/agit8or-connect/PIN.json` hub_kit `aligned_modules`); kept: errors.py because Clientst0r's token endpoint answers `connection_suspended` / `connection_revoked` (79.27) and the SDK has no such codes; http.py because the SDK's address tables let `allow_private` reach local-use NAT64 64:ff9b:1::/48, which the local check refuses (never loosened); `__init__.py` version and docstring until the rest is aligned; reference_peer.py and the remaining SDK-only modules still to align)* — one SDK instead of two.
- **79.77 Connected-application data in Customer 360 and risk scoring** *(partial — v3.17.918: a "Connected applications" panel on the Customer 360 overview (`connect/c360.py`, `templates/connect/_c360_panel.html`) with Rem0te device online/offline counts, St0r backup status counts (labelled backup status, never a verified restore), OPNManager firewall connectivity, VPN tunnels, configuration drift and posture, and open profile incidents with their tickets, each with its observation time and a Current / Stale / Source disconnected / Not reported badge counted per subject and never merged; drill-down to the hub page and into the originating product (schema `path` joined only to the https origin of the connection's verified address) for users with view_app_connections; the panel is absent while Connect is off, for customer users and for a customer with no profile data, link or grant; constant query count. Four health score signals (`connect/health_signals.py`: devices online, backup status current, firewalls online, open critical/high incidents) with stale, disconnected and unknown data left out as unknown, existing weights unchanged, left out while Connect is off; v3.17.926: the asset page shows the endpoint and backup records linked to the asset (79.73) with Current / Stale / Source disconnected, for users with view_app_connections while Connect is on; not done: patch and endpoint security and last recovery points (no catalog profile carries them yet))* — use what the connected applications report where technicians already work.
- **79.78 Agit8or Connect switched on in Settings, not in .env** *(shipped v3.17.921 — Settings → Integrations →
  Agit8or Connect (superusers): an on/off switch and the public address (canonical https, checked with the Quick
  Connect grammar) stored in SystemSetting; turning it on or changing the address while on asks for the password (and
  authenticator code) again, turning it off needs none and keeps every connection and record; takes effect without a
  restart and is written to the audit log; `connect.identity` reads the setting (once per request), the environment is
  no longer read; migration core 0165 copied an AGIT8OR_CONNECT_* value from .env into Settings once on upgrade)* —
  the owner asked for every setting to live in Settings.
- **79.79 Firewall subjects linked to assets** *(planned)* — link OPNMGR firewall inventory and health subjects to
  Clientst0r assets the same way as devices and backup clients (79.73: external id or serial, confirmed by an
  administrator, same customer only).

**Sizing:** **XL** — protocol and Clientst0r side first, then the Rem0te side, then integration features.

</details>

---

<a id="phase-80"></a>

## Phase 80 — Agit8or Identity: single sign-on for people **(L · security)** [in progress]
<!-- phase: ws=F view=later deps=Keycloak next="80.4 Keycloak deployment; 80.5; 80.6" blocker="80.4 Keycloak deployment requires approval" unblock="Owner approves a Keycloak deployment" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** Keycloak  
**Next:** 80.4 Keycloak deployment; 80.5; 80.6  
**Blocked:** 80.4 Keycloak deployment requires approval — *unblocks when:* Owner approves a Keycloak deployment

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Single sign-on across Agit8or applications through a shared, self-hosted Keycloak, using standard OpenID
Connect. Each application keeps making its own authorization decisions; signing in to one application never
grants access to another. Kept separate from Agit8or Connect (separate keys, audiences, revocation and audit).

- **80.1 Architecture and migration plan** *(shipped v3.17.885 — documents in `docs/agit8or-identity/` finished
  and reconciled with the code: CS-ID-01–07, 09–12 implemented (80.2, 80.3), CS-ID-08 partial, CS-ID-13/14 not
  started; conformance tests mapped to test classes; owner decisions listed in ARCHITECTURE.md §13)* — design
  documents; nothing is deployed without approval.
- **80.2 Web "sign out everywhere"** *(shipped v3.17.689)* — per-user session cut-off; sign out other
  sessions or everywhere; automatic on password and 2FA changes and on deactivation; administrator sign-out.
- **80.3 OpenID Connect sign-in client** *(shipped v3.17.690 — verified live against Keycloak 2026-12-09 (111.5, v3.17.886); private_key_jwt, back-channel logout delivery and step-up acr not yet exercised live)* — works with any certified
  provider; off by default; local, Microsoft and LDAP sign-in unchanged.
- **80.4 Keycloak deployment** *(planned)* — requires approval.
- **80.5 Single sign-on between Clientst0r and Rem0te** *(planned)*.
- **80.6 Customer portal users** *(planned)*.

**Sizing:** **L** — client and session work first, then the identity server, then cross-application sign-on.

</details>

---

<a id="phase-81"></a>

## Phase 81 — API access control and network restrictions **(L · security)** [in progress]
<!-- phase: ws=F state=partial next="81.4 per-key concurrency limits" -->
**Status:** 🟡 Partial · **Priority:** — · **Workstream:** F. Security & Administration · **Area:** Security  
**Next:** 81.4 per-key concurrency limits

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 81](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-81).

---

<a id="phase-82"></a>

## Phase 82 — Shared operational event and alert foundation **(L · monitoring)** [in progress]
<!-- phase: ws=D view=later deps=81 next="82.13 health reports over Connect; 82.3 per-connection rate limits; 82.14 vendor probes and history with the Phase 84 connectors" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 81  
**Next:** 82.13 health reports over Connect; 82.3 per-connection rate limits; 82.14 vendor probes and history with the Phase 84 connectors

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

One normalized layer over the alert sources that exist today — security alerts, RMM and Rem0te alerts,
backup alerts and website / WAN monitors — instead of a new alert engine per feature. Each source keeps its
own model; the shared layer is what the Operations Center, wallboards, correlation, notifications and reports
read.

- **82.1 Normalized event and alert envelope** *(shipped v3.17.719 — security, RMM, Rem0te, backup and website-monitor alerts projected; address, account and IOC fields are filled as connectors supply them, Phase 84)* — customer, source and connection, vendor event ID,
  type, times, severity, confidence, rule, asset and endpoint, addresses, account, MITRE ATT&CK mapping, IOC
  references, deduplication key, correlation group and a size-capped raw-event reference.
- **82.2 One alert ↔ incident ↔ ticket link** *(shipped v3.17.719 — existing source links copied, manual linking per customer)* — replaces the five per-source ticket links for new
  work; alert, incident and ticket lifecycles stay separate, synchronized only on purpose.
- **82.3 Bounded ingestion** *(shipped v3.17.885 — per-connection delivery rate limit for security vendor and SIEM webhooks, checked after authentication and before the replay claim, counts on the ingestion page; scheduler queue with time budget, backpressure cap, retries, dead letters and idempotent projection shipped v3.17.719; webhook payload caps since v3.17.716)* — scheduler-driven queues with backpressure, retries, a dead-letter
  table, idempotency, per-connection rate limits and payload caps; a failing source cannot slow the Service
  Desk.
- **82.4 Retention and storage quotas** *(shipped — install-wide retention, raw-payload pruning and an event quota v3.17.719; per-source and per-customer retention v3.17.720)* — per-customer and per-source retention, raw-event
  pruning and quotas, sized for the SQLite and PostgreSQL deployments.
- **82.5 Ingestion health** *(shipped v3.17.719)* — last successful ingestion, error counts and diagnostics per source;
  monitoring of the monitoring.
- **82.6 Permissions and feature switches** *(shipped v3.17.885 — correlation, automation (event grouping, auto tickets, auto-run playbooks) and AI incident analysis switches on the ingestion page, audited; ingestion switch v3.17.719; permission keys and the Security Analyst / Security Administrator roles v3.17.720 (Level 1–3 Technician roles extended))* — new permission keys and seeded roles (Level 1–3
  technician, Security Analyst, Security Administrator), all editable; module switches for ingestion,
  correlation, automation and AI analysis.

**Monitoring health and reliability** — added 2026-11-21 from community feedback (GitHub Discussion
[#161](https://github.com/agit8or1/clientst0r/discussions/161), credit: **Dijar Vrella**). A dashboard that
shows "0 alerts" might be a quiet, healthy customer — or a collector that could not read the source at all
(expired credentials, a removed API permission, an unreachable endpoint, events that could not be stored). Zero
alerts is not evidence of health unless collection is verified, so a failed, stale or unverified source is never
presented as healthy. These items implement the
[Monitoring Health Standard 1.0.0](https://github.com/agit8or1/clientst0r/blob/main/docs/standards/MONITORING_HEALTH_STANDARD.md),
the shared contract for Clientst0r and later MSPZero products.

- **82.7 Source-health telemetry** *(shipped v3.17.769)* — four independent fields per monitoring source
  (operational health, collection outcome, alert status, failure reason) plus last attempt, last success,
  query window, records retrieved / processed / committed / rejected, newest verified event time, duration,
  consecutive failures, completeness, freshness threshold and a redacted diagnostic; stored on the existing
  integration health record and written by polled security connectors, RMM sync and polled backup connections.
- **82.8 Empty-window verification and failure classification** *(shipped v3.17.769)* — an HTTP error,
  refused permission or malformed response is never an empty result; an empty window is healthy / quiet only
  after a bounded, read-only probe or an authenticated connection test in the same attempt, otherwise
  unverified; the newest event comes from validated timestamps (never the first record unless the provider
  documents ordering) or is unknown; the collection cursor moves only after a complete window.
- **82.9 Monitoring reliability view and dashboard status** *(shipped v3.17.769)* — Security & Monitoring →
  Monitoring reliability (also linked from Events): per-customer roll-up with drill-down to each source (icon, text and tooltip,
  last successful collection), a tenant-scoped JSON feed (schema 1.0.0); the Security Overview says whether
  alert collection is verified; the Business Overview security and backup cards are marked incomplete while a
  source behind them is not verified; the customer security digest sends "all clear" only when monitoring is
  verified. Shared RMM connections count against every customer whose devices they serve.
- **82.10 Recovery and alerting** *(shipped v3.17.769)* — exponential backoff with jitter that honours
  Retry-After, transient failures Degraded until they persist, per-source freshness thresholds evaluated every
  minute, one technician e-mail when a critical source fails persistently or goes stale and one on recovery,
  system warnings while it lasts, every state change in the audit log; nothing is disabled or suppressed
  automatically.
- **82.11 AI visibility safeguards** **OPTIONAL AI** *(shipped v3.17.769 for incident summaries)* — health is
  decided by deterministic code; AI incident summaries receive the source-health facts (no credentials, errors
  or event content) and any summary for a customer whose monitoring is not verified leads with the
  deterministic visibility statement, e.g. "Zero threats detected in the successfully monitored sources.
  Monitoring is not verified for Microsoft Defender (source unavailable), so overall security status cannot be
  verified." Phase 90 must use the same context and guard.
- **82.12 Monitoring Health Standard and conformance tests** *(shipped v3.17.769 — standard 1.0.0, JSON
  Schema, example payloads, validator and conformance cases C1–C13 and C15; C14 waits for 82.13)* —
  acceptance tests A–J from Discussion #161 (verified quiet window, missing permission, failed ingestion,
  endpoint unavailable, stale, unordered results, partial ingestion, AI reporting, tenant isolation, recovery).
- **82.13 Health reports from other products** *(planned — needs a new Connect event type)* — products such as
  Rem0te report schema 1.0.0 records over Agit8or Connect (`events:publish`, granted customers only); a product
  that stops reporting shows stale. Specified in the standard, section 11.
- **82.14 Security vendor probes and history** *(planned — with the Phase 84 connectors)* — each real vendor
  connector implements its provider-specific bounded probe and, where the vendor's API allows it, history retrieval
  for the coverage backfill (82.17); until then vendor connections without an API adapter are
  push-only and shown as unverified when quiet.

**Monitoring coverage: gaps, recovery and delivered-late alerts** — added 2026-11-26 from community feedback
(GitHub Discussion [#161](https://github.com/agit8or1/clientst0r/discussions/161), credit: **Dijar Vrella**): a
source that recovers after several failed reads and backfills the missed window must be marked "recovered,
delivered late" rather than look verified quiet, so analysts know those alerts were not seen in real time.
Implements [Monitoring Health Standard 1.1.0](https://github.com/agit8or1/clientst0r/blob/main/docs/standards/MONITORING_HEALTH_STANDARD.md)
§6.5; extends 82.7–82.12 (shipped v3.17.769).

- **82.15 Coverage gap history** *(shipped v3.17.795)* — one record per interruption, per customer and source: failed
  reads, consecutive failures, outage start, recovery time, last successful read and last verified coverage;
  states Verified Quiet, Active Monitoring, Coverage Gap, Recovered – Delivered Late, Partial Recovery and
  Unrecoverable Gap; gaps stay on record after recovery; an open gap is never shown as quiet.
- **82.16 Event time, delivery delay and delivered-late marking** *(shipped v3.17.795)* — the source's own event time is
  kept apart from the ingestion time, with the delay; alerts first stored after an outage are marked delivered late
  on the alert list and detail, incident details, the event timeline and wallboards, with a filter.
- **82.17 Backfill with durable checkpoints** *(shipped v3.17.795)* — after recovery the scheduler retrieves the missed
  window where the source supports it: page checkpoints persisted in the database (a restart resumes), bounded
  pages and attempts, backoff, a lookback cap; never on page render. Proxmox Backup Server pages its task history;
  Rem0te alert feeds by sequence (82.21); security connectors opt in by declaring history support (none of the
  shipped adapters does yet; they come with the Phase 84 vendor connectors, see 82.14).
- **82.18 Declared history capability and completeness** *(shipped v3.17.795)* — per provider: history support, maximum
  lookback, ordering and a pagination completeness signal. A window is fully recovered only when the declaration
  and the retrieval both establish it; a 200 response alone or an undeclared capability never is.
- **82.19 Delayed alerts through normal workflows and gap notifications** *(shipped v3.17.795)* — backfilled alerts go
  through the existing deduplication, alert-to-ticket rules and incident correlation (playbook approvals
  unchanged), with the ticket and incident marked delivered late; one technician e-mail per gap when a critical
  source stays interrupted past a threshold (default 60 minutes, 0 = off) and when a gap cannot be fully recovered;
  settings audited.
- **82.20 Coverage on the reliability page, feed and wallboards** *(shipped v3.17.795)* — Monitoring reliability shows
  current health and coverage side by side plus a 30-day gap history with a delayed-alerts filter; the JSON feed
  carries the schema 1.1.0 `coverage` object; a wallboard widget shows current health, historical gaps and
  delayed alerts with icon, text and tooltip per state, outage duration, events delivered late and maximum delay.
- **82.21 Rem0te alert feed coverage and history** *(shipped v3.17.801)* — each paired Rem0te connection's signed
  alert feed is its own monitoring source: every poll is a collection, a failed read (or a pairing that can no longer
  poll) opens a coverage gap, and alerts Rem0te raised inside the gap are marked delivered late on the alert, its
  ticket and the event timeline, whether they arrive by push, poll or backfill. The missed window is proven complete
  by Rem0te's gap-free sequence numbers: every number up to Rem0te's newest, nothing rejected or unapplied, nothing
  older than the lookback cap; a hole in the numbers is Partial Recovery. Uses the existing contract feed
  (`GET /alerts/events`), no protocol change.

**Sizing:** **L** — envelope and links first, then queueing, retention and health.

</details>

---

<a id="phase-83"></a>

## Phase 83 — NOC/SOC wallboards and secure display pairing **(XL · monitoring)** [in progress]
<!-- phase: ws=H stage=6 view=later deps=82 next="83.1 presentation mode" -->
**Status:** 🔵 In progress · **Priority:** P3\* · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting · **Depends on:** 82  
**Next:** 83.1 presentation mode

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Extends the wallboards shipped in the Reports module (12-column boards, rotation and permission-checked
widget sources) into large-screen operations displays.

- **83.1 Presentation mode** *(planned)* — dedicated dark display theme, viewport-fitted grid that scales from
  1080p to 4K without page scrolling, adjustable density, stale-data indicators and labelled sample data
  where real data is missing.
  Acceptance (82.9, Monitoring Health Standard §7): every monitoring widget distinguishes zero verified alerts,
  actual alerts, permission failure, source unavailable, collection failure, ingestion failure, stale and
  unknown with an icon and text, never colour alone, and shows the last successful collection; monitoring
  health is a separate element from security alert severity; a customer with a failed critical source never
  shows as fully healthy.
- **83.2 Preset boards** *(planned)* — Service Desk, Technician, NOC, SOC, Executive (financial permissions
  enforced), MSP Operations and a customer-scoped board. Early presets use data that exists today; security
  and NOC widgets fill in as Phases 82 and 84 land.
- **83.3 Widget catalog** *(planned)* — KPI, line, area, bar, stacked bar, donut, gauge, status, alert list,
  ticket queue, timeline, leaderboards, availability, security feed, incident table, SLA, backup,
  infrastructure health, geographic events (only where location data is reliable, never shown as a definite
  attacker location) and saved-report widgets. No custom SQL or code.
- **83.4 Board editor** *(planned)* — drag-and-drop placement and resizing, duplicate, thresholds, filters
  (customer, team, technician, time range), preview, draft and published versions with history, cloning,
  validated import / export, per-user and team defaults, rotation, refresh interval, transitions and optional
  sound alerts.
- **83.5 Efficient refresh** *(planned)* — one cached snapshot request per board per interval with
  conditional responses, a bounded minimum interval and recovery after disconnects, instead of a query per
  widget.
- **83.6 Secure display pairing** *(shipped v3.17.800–v3.17.802 — pairing by code, display links, IP rules, expiry, revocation and audit v3.17.800; credential rotation v3.17.802; extends the token-based schedule board pattern)* — read-only
  display identities paired by an administrator, with expiry, rotation, instant revocation, per-board and
  per-customer scope, optional address restrictions (Phase 81) and an audit trail. A display holds no user
  session and reaches no write or admin function; on expiry it blanks.
  - **Wallboard displays without sign-in** *(shipped v3.17.800)* — pair a TV with one wallboard by typing the
    8-character code it shows, or open a one-time-shown display link (the secret travels in the URL fragment); optional IP / CIDR rule and expiry
    per display, data fixed to the board's customer (every customer only when the approver sees every
    customer), vault and sign-in widgets withheld, revoke and rename from the board's Displays page,
    audit entries for pair, link, rename and revoke. Guide: [WALLBOARD_DISPLAYS.md](WALLBOARD_DISPLAYS.md).
  - **Display credential rotation** *(shipped v3.17.802)* — a paired TV gets a new credential every 30 days and
    on request (**Rotate credential**) at its next refresh, without pairing again; the old one ends when the TV
    uses the new one, and after 7 days at the latest; **Replace link** issues a new display link, shown once,
    and ends the old link and its screens; each rotation audited.
- **83.7 Visual validation** *(planned)* — screenshot checks of every preset at 1920×1080, 2560×1440,
  3840×2160, desktop and tablet widths.

**Sizing:** **XL** — presentation mode and presets first, then the editor, then pairing.

</details>

---

<a id="phase-84"></a>

## Phase 84 — Security connector framework and vendor integrations **(XL · security)** [planned]
<!-- phase: ws=D area=security,integrations stage=6 view=later deps="81, 82" next="84.1 connector SDK; vendor batches" -->
**Status:** ⬜ Planned · **Priority:** P3\* · **Workstream:** D. RMM & Platform Integrations · **Area:** Security, Integrations · **Depends on:** 81, 82  
**Next:** 84.1 connector SDK; vendor batches

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Extends the security alerts module (vendor connections, SIEM webhook endpoints and the integration SDK) into
a connector framework, then real vendor connectors in batches. A connector is listed as shipped only after
authentication, ingestion, normalization and error handling have been run against a real instance or the
vendor's test environment.

- **84.1 Connector SDK** *(partial — the pull-connector part delivered by 119.4 v3.17.898: polling with checkpoints, pagination, rate-limit handling, backoff, retries, health and connection tests in `threat_exposure/sources/connector.py` on the guarded client; security vendor connectors keep the existing `SecurityProvider` telemetry contract. Remaining: token-expiry warnings, credential rotation and the C1–C13 conformance cases per vendor connector)* — polling with checkpoints, pagination, rate-limit handling, backoff,
  retries, duplicate suppression, token-expiry warnings, credential rotation, health checks and diagnostics.
  Acceptance: every connector records Monitoring Health Standard 1.0.0 telemetry through the shared contract
  (82.7) — raises on HTTP / permission / malformed responses, implements its provider-specific bounded
  empty-window probe or declares it unsupported, declares whether its API guarantees ordering — and passes the
  conformance cases C1–C13 against a recorded fixture of the real API. To be delivered by 119.4 (one connector SDK for security connectors and threat intelligence sources).
- **84.2 Generic receivers** *(planned)* — signed webhook receiver with replay protection (Phase 81) and a
  TLS syslog collector for CEF, LEEF and JSON, run as its own service and off by default. The generic signed webhook receiver is delivered by 119.21 *(partial v3.17.898 — threat intelligence connectors: HMAC with timestamp, replay window, size cap and rate limit)*; the syslog collector stays here.
- **84.3 Connection administration** *(partial — honest capability labels shipped v3.17.723: vendors without a working API adapter are marked webhook only, their test and sync say "not implemented", and the scheduled poller skips them; the rest planned — extends Vendor Connections)* — vendor picker, credentials
  (never shown again), test connection, customers, categories, severity mapping, polling frequency, routing,
  test ingestion, retention and sync status.
- **84.4 Batch A** *(planned)* — Wazuh, Microsoft Sentinel, OPNsense, pfSense.
- **84.5 Batch B** *(partial — Microsoft Defender for Endpoint shipped v3.17.926: the reference stub replaced by a polling connector built from Microsoft's published API (client-credentials token, `GET /api/alerts` filtered on lastUpdateTime with paging, empty-window probe), credentials as encrypted JSON on the connection, the bounded vendor client `security_alerts/adapters/http.py` (connect/read timeouts, no redirects, Microsoft API hosts only, reads retried with backoff, long Retry-After recorded for the poller, writes never resent after an unclear answer), cursor and last success kept by the monitoring health record, "Last successful poll" and a Stale badge on Vendor Connections, polled and webhook alerts deduplicated by alert id; scheduled API polling behind a new switch that is off on every existing and new connection; tested with mocked responses only, not against a live tenant. CrowdStrike Falcon and SentinelOne planned: their API documentation is only available behind a vendor sign-in, so it could not be verified)* — Microsoft Defender for Endpoint (replacing the reference stub), CrowdStrike
  Falcon, SentinelOne.
- **84.6 Batch C** *(planned)* — Splunk, Elastic Security, Graylog.
- **84.7 Later batches** *(planned, in order of API availability)* — IBM QRadar; Sophos and Huntress;
  Fortinet, Palo Alto Networks and SonicWall; Microsoft Entra ID, Okta, Duo and Google Workspace; AWS
  Security Hub, GuardDuty and Azure security services; Microsoft Defender for Office 365, Proofpoint and
  Mimecast; Tenable, Qualys and Greenbone / OpenVAS.
- **84.8 ExploitHound and MailThreatZero** *(planned)* — optional native connectors for vulnerability,
  exposure and email-threat findings, mapped to customers and assets where the APIs provide it.
- **84.9 Defender for Endpoint government clouds** *(planned)* — the GCC High and DoD API and sign-in hosts
  as a per-connection choice (only the commercial hosts are allowed today), and a live verification of the
  Defender connector against a test tenant.

**Sizing:** **XL** — SDK and generic receivers first, then one batch at a time.

</details>

---

<a id="phase-85"></a>

## Phase 85 — Operations Center, alert triage and correlation **(L · security)** [planned]
<!-- phase: ws=D area=security stage=6 view=later deps="82, 84" next="85.1 Operations Center" -->
**Status:** ⬜ Planned · **Priority:** P3\* · **Workstream:** D. RMM & Platform Integrations · **Area:** Security · **Depends on:** 82, 84  
**Next:** 85.1 Operations Center

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **85.1 Operations Center** *(planned)* — one dark operations page under Security & Monitoring combining
  Service Desk incidents, Rem0te and RMM alerts, monitors, backups, security alerts and investigations,
  outages, maintenance and customer impact, with drill-down to the customer, asset, alert, incident or
  ticket.
- **85.2 Alert triage** *(planned — extends the security alert queue)* — Investigating, Contained, False
  Positive and Suppressed statuses; analyst assignment, escalation, grouping, related alerts, notes,
  evidence, closure reasons and history.
- **85.3 Correlation rules** *(planned — replaces the fixed 60-minute grouping)* — configurable rules and
  windows, source reliability weights, rule tests and simulation, explanations, versions, false-positive
  controls and performance limits; never across customers.
- **85.4 Incident timelines and ticket links** *(planned)* — incidents linked explicitly to tickets and
  assets, with one timeline across sources.

**Sizing:** **L** — triage and the Operations Center first, then correlation.

</details>

---

<a id="phase-86"></a>

## Phase 86 — SOAR Lite: approval-driven security automation **(L · security)** [planned]
<!-- phase: ws=D area=security stage=6 view=later deps="85, 51.20; Rem0te contract" next="86.1 builder on the Phase 91 engine" -->
**Status:** ⬜ Planned · **Priority:** P3\* · **Workstream:** D. RMM & Platform Integrations · **Area:** Security · **Depends on:** 85, 51.20; Rem0te contract  
**Next:** 86.1 builder on the Phase 91 engine

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Extends incident playbooks and the support-workflow approval model. Read-only by default; nothing runs
because an event or a model said so.

- **86.1 Workflow builder** *(planned)* — triggers, enrichment, severity routing, tickets, incidents,
  notifications and IOC lookups, with dry runs, versions, execution history, failure recovery, per-customer
  policies and an emergency stop.
- **86.2 Approval gates and action catalog** *(partial — endpoint isolation and release shipped v3.17.926: `EndpointIsolationRequest` (requested, approved, sent, vendor acknowledged, confirmed isolated, released, failed, rejected, not available) in `security_alerts/isolation.py`; requested by a technician on the incident or by the new playbook step "Request endpoint isolation" (the playbook keeps its 51.20 approval; even an auto-run playbook only records the request), approved or rejected by someone holding security_alerts_manage_connections for the incident's customer, sent only through a connection of the incident's own customer with endpoint actions switched on (off by default), confirmed only from the vendor's read-back of the device (Defender machine actions) with source and time shown, unavailable or failed never shown as success, every change on the incident timeline and in the audit log; the quarantine tag step now reports "tagged … label only, not isolated" instead of "ok … flagged for quarantine". Process termination, service restarts, account disabling, network blocks, scripts and reboots, scoped action tokens and timeouts remain planned)* — isolation, process termination, service restarts,
  account disabling, firewall and network blocks, quarantine, scripts and reboots each need their own
  permission and an approval record, with scoped action tokens, timeouts and idempotency. Automated
  remediation is off by default.
- **86.3 Rem0te endpoint actions** *(planned — needs Rem0te contract additions)* — endpoint detail and
  monitoring history, diagnostics and evidence collection, approved remediation with tracked results, and
  remote sessions where authorized.
- **86.4 Dedicated endpoint-action permission and second approver** *(planned)* — a role permission of its
  own for approving endpoint actions (today the connection-management permission), and an optional rule that
  the approver is not the requester.

> Prerequisite added 2026-11-20: 51.20 (playbooks behind approval) ships first. Phase 86 then becomes the one
> automation path for security actions; no fifth rule engine — it reuses the workflow engine's safety work
> from Phase 91.

**Sizing:** **L** — dry-run builder first, then approvals, then Rem0te actions as the contract allows.

</details>

---

<a id="phase-87"></a>

## Phase 87 — Alert routing, on-call and escalation **(M · monitoring)** [planned]
<!-- phase: ws=D stage=6 view=later deps="82, 85" next="87.1 notification routing" -->
**Status:** ⬜ Planned · **Priority:** P3\* · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 82, 85  
**Next:** 87.1 notification routing

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Extends on-call shifts, alert policies and maintenance windows to every alert source.

- **87.1 Notification routing** *(planned)* — email, SMS, mobile push, in-app and webhooks per severity,
  customer and technician preference, with delivery history, retries and failed-delivery alerts.
- **87.2 On-call rotations and escalation chains** *(planned)* — rotations, acknowledgement deadlines,
  after-hours policies and escalation steps.
- **87.3 Storm protection** *(partial — grouping along recorded dependencies and likely-root-cause summaries
  shipped v3.17.926 with 88.2, on top of site-outage grouping and maintenance suppression; acceptance below
  (monitoring-source failures through the same rules, 82.10) planned)* — grouping, likely-root-cause summaries and
  suppression during wide outages and maintenance.
  Acceptance: monitoring-source failures route through the same rules; suppression never hides a persistent
  monitoring failure (82.10).

**Sizing:** **M**.

</details>

---

<a id="phase-88"></a>

## Phase 88 — Service dependency and impact mapping **(M · assets)** [in progress]
<!-- phase: ws=D stage=6 view=later deps="16, 82" next="88.1 provenance of inferred links" -->
**Status:** 🔵 In progress · **Priority:** P3\* · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 16, 82  
**Next:** 88.1 provenance of inferred links

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Extends asset relationships and the topology view.

- **88.1 Dependency graph** *(re-scoped 2026-11-20: the relationship graph, services and dependency chains shipped in Phase 16; what remains is impact analysis and provenance on top of them)* — customers, sites, endpoints, servers, VMs, hosts, network, storage,
  applications, services, internet links and backup, from assets, Rem0te inventory and discovery; inferred
  links are marked unverified until confirmed.
- **88.2 Impact analysis** *(shipped v3.17.926 — impact walk over recorded asset and service relationships
  (bounded depth and size, cycle-safe, one customer only) with affected assets, services, customer, contacts and
  open tickets on the ticket of an outage or a single alert; probable cause with the dependency path when an
  upstream device alerts with the devices that depend on it; optional dependency correlation in the alert policy:
  one parent ticket per outage, dependent alerts and earlier tickets linked as children, replays change nothing,
  children close only on their own recovery; maintenance window preview (dry run) of the devices, assets, alert
  categories, website monitors, recurring ticket schedules and dependent items; optional customer outage notice on
  the customer's own status page, off by default)* — affected services and customers for an outage, root-cause
  suggestions, related tickets, one ticket per underlying failure, and maintenance impact previews.
- **88.3 Impact for monitors outside the alert policy** *(planned)* — website monitor, WAN link and backup
  failures counted in the same impact and correlation (today only RMM and Rem0te alerts handled by the alert
  policy correlate), and the stored impact of an open outage refreshed when its relationships change.

**Sizing:** **M**.

</details>

---

<a id="phase-89"></a>

## Phase 89 — Security posture scorecards and customer service reviews **(L · reporting)** [planned]
<!-- phase: ws=H stage=5 view=later deps="78, 82, 84" next="89.1 posture scorecard" -->
**Status:** ⬜ Planned · **Priority:** P3\* · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting · **Depends on:** 78, 82, 84  
**Next:** 89.1 posture scorecard

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Extends the customer health score (Phase 78) and scheduled reports.

- **89.1 Security posture scorecard** *(planned)* — MFA, endpoint protection, encryption, patching,
  unsupported systems, backups, vulnerabilities, identity and firewall findings and monitoring coverage; each
  item shows its source, check time, deductions and remediation, and missing data stays missing. Optional
  framework mappings; a score is never presented as a certification. Monitoring coverage uses the
  source-health roll-up (82.9): an unverified or stale source is missing data, never a pass.
- **89.2 Customer review reports** *(partial — consolidated business review shipped v3.17.926: per customer and period, assembled from the service desk and SLA, released security reviews, the IT roadmap and budget, asset lifecycle and warranty, backup status and agreement summary (no rates or cost); sections without data say so; staff write the summary and recommendations; publishing freezes an immutable snapshot, a correction is a new version; shared with the customer's portal users; PDF and print. Planned: scheduling and e-mail delivery, CSV, per-customer branding choice, endpoint and patch health, availability and recurring-problem sections)* — monthly service review, executive summary, service desk and
  SLA, security posture and incidents, endpoint, patch and backup health, availability, productivity,
  recurring problems and recommendations; MSP and customer branding, scheduling, email, PDF and CSV,
  history, access control and data-freshness notes.

**Sizing:** **L**.

</details>

---

<a id="phase-90"></a>

## Phase 90 — AI Operations Analyst **(L · OPTIONAL AI)** [planned]
<!-- phase: ws=H stage=6 view=later deps="85, 56" next="90.1 alert analysis" -->
**Status:** ⬜ Planned · **Priority:** P3\* · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting · **Depends on:** 85, 56  
**Next:** 90.1 alert analysis

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Extends the AI gateway (Phase 56), gated by `psa_ai_enabled` and the per-customer AI policy.

- **90.1 Alert and incident analysis** *(planned)* — summaries, repeated-alert detection, likely causes,
  related events, investigation steps, remediation options, timelines and customer-friendly summaries, using
  only the models an administrator enabled, with multi-model comparison where allowed.
- **90.2 Clear provenance** *(planned)* — raw evidence, verified facts, correlation findings, AI
  interpretation, recommendations and actions needing approval are labelled separately.
- **90.3 Guardrails** *(planned)* — no autonomous or destructive actions, no secrets in prompts, no
  cross-customer data, content from tickets, logs and events treated as data, redacted activity logs,
  budgets, rate limits and timeouts.
- **90.4 Monitoring visibility** *(planned — reuses 82.11)* — every analysis receives the deterministic
  source-health context and identifies material visibility gaps; a model can never report an environment as
  healthy because a collector returned zero alerts (conformance case C15).

**Sizing:** **L**.

</details>

---

<a id="phase-91"></a>

## Phase 91 — Workflow automation safety **(M · P1 · PSA)** [in progress]
<!-- phase: ws=A area=psa stage=1 view=next order=5 deps=14 next="91.10 builder controls for wait conditions; browser check of the waiting-steps timeline" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA · **Depends on:** 14  
**Next:** 91.10 builder controls for wait conditions; browser check of the waiting-steps timeline

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

> Status (audit 2026-11-20): loop prevention within one event and charge-once shipped v3.17.732; customer checks on assignment actions shipped v3.17.727. The items below that are not marked remain planned.

Automation that can be inspected, tested before it runs and cannot run away. Extends the workflow engine
(Phase 14) and ticket routing.

- **91.1 Loop and storm protection** *(shipped v3.17.885 — per-rule (default 300) and per-ticket (default 20) hourly firing limits (91.9), overridable per rule, with cut-offs recorded and coalesced on the run log and shown on the flow page; loop prevention within one event and the 50-action budget shipped v3.17.732)* — a rule never re-fires inside its own chain; per-rule and
  per-ticket rate limits with a cut-off that is recorded and shown.
- **91.2 Execution log** *(shipped v3.17.739 — runs and per-action results on the rule's flow page, scoped to the viewer's customers; kept 30 days, at most 500 per rule; rule version history shipped v3.17.926 — WorkflowRuleVersion stored on every create and change (any save path), runs and waiting steps point at their version, versions page with what changed, rule form edits and deletes audited)* — every firing recorded with trigger, rule version, each action and its
  result, actor and duration, visible on the rule page.
- **91.3 Dry run** *(shipped v3.17.741 — conditions with the ticket's values and each planned action, through read-only planners; no writes, messages or calls; audited)* — evaluate rules against a chosen ticket with no side effects.
- **91.4 Permission checks for high-impact actions** *(shipped v3.17.885 — charges above a rule's automatic limit (all charges when blank, the default) wait on the Charges awaiting approval page for someone with billing_manage_charges; setting the limit needs billing_manage_charges; dry run shows "would hold"; charge once per rule and ticket shipped v3.17.732, assignment customer checks v3.17.727)* — charges behind approval or a cap with
  fire-once protection; assignment and watchers limited to technicians allowed at that customer.

**Added 2026-11-20 (planned, P1):**

- **91.6 Time-based triggers and delayed actions** *(shipped v3.17.926 — triggers "No reply within a time" (customer, vendor, technician or anyone, counted from the last public reply in business hours on the ticket's SLA calendar, once per waiting period), "On a schedule" (every 5 minutes to 31 days, period claimed with a conditional update) and "Vendor follow-up due" (new Ticket.vendor_follow_up_at, set on the ticket or by a "Set vendor follow-up" step); steps "Wait" (duration such as "2 business hours", cancelled if a named party replies or its condition no longer holds), "Wait until" (condition with timeout) and "Wait for approval"; the rest of the branch is stored as a WorkflowPendingAction run by the SLA workflow tick under a lease, re-checked (rule on, same customer, not switched off for it, ticket open) before running, unique per firing and step, progress committed with each step; waiting steps listed on the rule page with cancel / resume / approve / reject (audited); builder, flow and dry run know the new steps)* — "no reply in N hours", scheduled rules and wait steps, run
  by the scheduler.
- **91.7 Retries for transient failures** *(shipped v3.17.926 — a step failing with a transient error (the new "E-mail a technician" step's mail server errors, any connection or time-out error) keeps the rest of the branch for another attempt after 1, 5, 15 ... minutes, at most PSA_WORKFLOW_RETRY_ATTEMPTS (3) in all, then shown as failed; each attempt is a run-log row with its number; other errors are not retried. The engine has no PSA push step, so there is nothing else to retry)* — mail and PSA pushes retried with backoff; the execution log (91.2)
  records each attempt.
- **91.8 Per-customer overrides** *(shipped v3.17.926 — WorkflowRuleOverride: switch an MSP-wide rule off for one customer, or change a "No reply" rule's wait and party there; applied in the engine's rule query, the timers and before every waiting step runs; page per rule, permission at that customer, audited; tests prove another customer is unaffected)* — switch off or adjust an MSP-wide rule for one customer.
- **91.10 Visual builder controls for wait conditions** *(planned)* — "Wait until" conditions, `only_if` and
  `cancel_if_reply_from` are edited in the raw JSON today; the builder shows only the duration of a wait.
- **91.11 Workflow e-mail through the delivery outbox** *(shipped v3.17.940 — "E-mail a technician" stores its message in the delivery outbox (kind `workflow_email`) in the same transaction as the step's progress, so a worker that dies before that commit no longer sends it again on the retry; sent right after commit, retried about two days, cancelled when the recipient is inactive, has no address or lost access, or the ticket was deleted or moved to another customer; uses Settings → Email when set up; the run log says "handed to the delivery outbox"; fixed Message-ID per message)* —
  not exactly once: a stop between the mail server accepting the message and our note of it still sends it twice,
  with the same Message-ID. A rule's first pass keeps no progress; there, a rule started by "Run another rule" can
  store a message twice if a later e-mail of that same rule cannot be stored and the whole step is tried again.
- **91.9 Limits across events** — per-rule and per-ticket firing limits over time, with a visible cut-off.

**Sizing:** **M**.

</details>

---

<a id="phase-92"></a>

## Phase 92 — Verified usage and recurring billing **(M · billing)** [in progress]
<!-- phase: ws=B view=now state=partial deps="70; Rem0te counts (92.4)" next="92.1 recurring charge generation" note="Prerequisite of 102; 92.2-92.4, 92.6, 92.7 brought into scope by the owner's 2026-12-24 assignment" -->
**Status:** 🟡 Partial · **Priority:** — · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 70; Rem0te counts (92.4)  
**Next:** 92.1 recurring charge generation  
**Note:** Prerequisite of 102; 92.2-92.4, 92.6, 92.7 brought into scope by the owner's 2026-12-24 assignment

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Per-device and per-user billing that never bills an unverified count. Extends contracts and billing
(Phase 70). Matching license purchases, use and invoices is [Phase 154](#phase-154).

- **92.1 Recurring charge generation** *(planned)* — a scheduler job creates each next-period charge once,
  with an audit trail; the "recurring" option on charges does this today in name only.
- **92.2 Usage count snapshots** *(shipped v3.17.926 — a usage meter says what it is checked against (managed
  endpoints across RMM, MDM and backup, one kind of device, or licence seats purchased or in use); a daily count
  (`psa_count_usage`, Billing → Usage counts, "Count now") stores each count as a snapshot with every source, its
  last sync, the identities counted, merges, exclusions and conflicts; a count from stale, missing or conflicting
  data is recorded as such and never proposes a change; meters gain included units and a minimum commitment, and
  an editor on the agreement page)* — monthly per-customer device and user counts with source,
  observed time and verification state (verified, stale, unverified); stale or unverified counts never update
  a meter.
- **92.3 Reconciliation** *(shipped v3.17.926 — a reliable count that differs from what is (or will be) billed
  opens one adjustment request per meter and period; before the period is invoiced an approval corrects the count,
  after it raises a charge or credit that still goes through Ready for Billing; approval needs
  billing_manage_charges for the customer, re-checks the comparison, is audited, and a replayed count adds no
  request or charge; open under-billing appears in the Revenue Leakage report and its CSV; there is no automatic
  adjustment (owner decision 2026-12-10))* — billed versus observed per agreement; differences become adjustment
  requests that need approval, never automatic invoice changes.
- **92.4 Count sources** *(partial — synced RMM devices, MDM devices, backup-protected systems and Microsoft 365,
  Google Workspace and Pax8 licence seats shipped v3.17.926, one device counted once across sources by asset,
  serial or RMM link (host name only when it cannot join two devices); Rem0te signed counts still need the contract)*
  — synced RMM devices first, Rem0te through a signed count once the
  contract supports it, Microsoft 365 seats from licensing.

- **92.6 Backup service billing from verified counts** *(partial — per protected system shipped v3.17.926 through
  the same review; per GB/TB not built: no provider reports a reliable measurement yet)* — per protected device,
  server, workstation or licensed user, per GB/TB only where the provider reports a reliable measurement, or
  a fixed monthly service; counts come from 74.7–74.9 and go through the same review step as other verified
  usage — never an automatic invoice change. Reuses contracts, service plans and invoicing; no second billing
  engine.
- **92.7 Device-management billing from verified MDM counts** *(shipped v3.17.926 — MDM-managed devices as a
  meter's count, with the MDM module's freshness rule)* — same rules, counts
  from Phase 106.

**Sizing:** **M**.

</details>

---

<a id="phase-93"></a>

## Phase 93 — Business-hours SLA calendars **(M · PSA)** [in progress]
<!-- phase: ws=A area=ticketing view=now deps="—" next="Close the phase once 93.8 is released" note="Prerequisite of 101" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** A. Core PSA & Ticketing · **Area:** Ticketing · **Depends on:** —  
**Next:** Close the phase once 93.8 is released  
**Note:** Prerequisite of 101

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **93.1 Calendars** *(shipped v3.17.890 — SLA calendars under Service Desk settings: working hours per weekday
  (split days allowed), IANA time zone, around-the-clock option, install default; customers pick one on their SLA page
  (parent customers inherit) and contracts on the contract form; precedence contract > customer > install default;
  holidays reuse resourcing holidays — install-wide and customer holidays when the calendar observes them, plus
  holidays of one calendar only, which are not days off for capacity planning)* — working hours, time zone and
  holidays per install default, customer and contract, reusing resourcing holidays.
- **93.2 SLA clocks on calendars** *(shipped v3.17.890 — first response and resolution due dates, pause credit,
  warning/at-risk and breach computed in working time on the calendar stored on the ticket, through daylight-saving
  changes in both directions, holidays and weekends; routing business hours read the same calendar, with the routing
  settings' own hours only where no calendar applies; tickets created before calendars, and installs without one,
  keep around-the-clock due dates)* — due dates, pause and resume, and breach flags computed in
  working time; routing business hours read the same calendar; existing due dates unchanged on upgrade unless
  recomputed explicitly.
- **93.3 SLA due dates on every ticket creation path** *(shipped v3.17.853)* — every new
  ticket with a priority gets its due dates when it is created (customer portal, e-mail, recurring tickets, mobile API,
  service requests, alert and backup integrations as well as the staff form); before, tickets from several of those
  paths showed "No SLA". Found 2026-12-04 while building 116.34.
- **93.4 Priority changes keep SLA pause credit and apply everywhere** *(shipped v3.17.854)* — a priority change
  recalculates due dates with the time the SLA clock was paused, keeps a deadline already met or missed, and applies on
  every path that changes priority (staff quick action, mobile API, alert escalation, workflow "set priority", OPTIONAL AI
  priority suggestion). Found 2026-12-04 while building 93.3.

**Added 2026-11-20 (planned):** several coverage schedules per contract (for example 8×5 for normal work and
24×7 for priority 1), and an at-risk forecast from queue load and remaining working time.

- **93.5 Priority-specific coverage schedules** *(shipped v3.17.890 — per-priority coverage on the contract form,
  for example 8×5 for normal work and 24×7 for priority 1; a priority change moves the ticket onto the new coverage
  with its pause credit counted on that calendar)* — several coverage schedules per contract.
- **93.6 Explicit recompute of stored due dates** *(shipped v3.17.890 — administrators preview, per customer or for
  all open tickets, which due dates and calendars would change, then apply to the tickets they select after a
  confirmation; values are computed again when applied, settled targets keep their deadline, each change is audited)*
  — existing due dates never move on their own when calendars, holidays or targets change.
- **93.7 Reopen resumes the clock** *(shipped v3.17.890 — a resolved ticket's clock is stopped; reopening resumes it
  with the resolved period credited in working time, instead of charging it and breaching on reopen; tickets resolved
  before this release are reopened as before)* — reopening a resolved ticket.
- **93.8 At-risk forecast from queue load** *(shipped v3.17.892 — "Forecast at risk" for tickets on track by the
  two-hour window whose technician has more queued work ahead (tickets due earlier, at the median logged time of
  recently resolved tickets per priority, one hour without history) than working time left on the ticket's calendar;
  ticket list filter, SLA chip and row badge with the reason, dispatch console tab and summary; unassigned tickets are
  skipped; the two-hour at-risk state is unchanged)* — predict SLA risk from the assignee's queue and the working
  time left, beyond the fixed "due within two working hours" window.
- **93.9 Every SLA surface counts in working time** *(shipped v3.17.890 — ticket page SLA clock card showing the
  calendar, its hours and time zone, where it came from, and working time left; ticket list SLA buckets and time
  left, Needs attention, the dashboard SLA figures, My Work, the dispatch console's at-risk filter and queue,
  technician recommendations, the SLA forecast report and workflow / routing "SLA % elapsed" all use the ticket's
  calendar)* — no surface shows wall-clock risk for a working-hours ticket.

**Sizing:** **M**.

</details>

---

<a id="phase-94"></a>

## Phase 94 — Evidence integrity and routine backups **(M · P0 · security)** [shipped — v3.17.807]
<!-- phase: ws=F stage=1 deps="—" -->
**Status:** ✅ Complete · **Priority:** P0 · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** —

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 94](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-94).

---

<a id="phase-95"></a>

## Phase 95 — PSA migration importers **(L · imports)** [in progress]
<!-- phase: ws=C view=next deps="61, 94.3" next="95.2 run the ITFlow importer against a real ITFlow installation" -->
**Status:** 🔵 In progress · **Priority:** — · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation · **Depends on:** 61, 94.3  
**Next:** 95.2 run the ITFlow importer against a real ITFlow installation

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Extends the import framework (Phase 61): a PSA source becomes another source of the one-customer plan,
review, apply, rollback and reconciliation flow, so later sources reuse every guarantee. Guide:
[Migrating from ITFlow](migrating-from-itflow.md).

- **95.1 Importer guarantees** *(shipped v3.17.890 — for the plan-based importers: IT Glue, Hudu and ITFlow)* —
  every importer offers dry run, field mapping, duplicate detection, a per-record error report, rollback and an
  integrity report; destructive imports need explicit confirmation and a verified backup. The plan is the dry run
  (nothing is written until a reviewed plan is applied); duplicates are matched by stable keys and re-runs are
  idempotent (source-ID mapping); each record is applied in its own savepoint so one failure never aborts the
  batch; a downloadable error report lists failed, unavailable and skipped records with the reason; the
  reconciliation report adds time and money totals; rollback removes only records the batch created and keeps
  (and lists) records edited since. Apply and rollback now need a typed confirmation and a verified backup from
  the last 24 hours (a restore-verified pre-upgrade snapshot or a restore-verified off-host backup); the legacy
  import rollback has the same gate. The legacy all-organizations importers keep their own dry run.
- **95.2 First PSA source** *(shipped — ITFlow export importer shipped v3.17.890 and tested against a
  schema-faithful fixture export; v3.17.903 matches ITFlow technicians to Clientst0r technicians by e-mail (ticket
  assignee and time-entry technician; no single active technician with the address: left unassigned and noted in the
  plan, never guessed); invoices are reconciled but not imported, tracked as 95.8; verify: the run against a real ITFlow
  installation is outstanding — no ITFlow installation or export of one is available here (2026-12-15))* — clients, contacts, tickets with comments and attachments,
  contracts, time, invoices, assets and credentials from one source, proven against a real instance.
  Chosen first because its schema and API are published and an installation can be exported locally, so the
  test export is reproducible; Clientst0r also already connects to it as a PSA provider.
- **95.3 Further sources** *(partial — ConnectWise PSA, Autotask, HaloPSA and Syncro shipped v3.17.926 as
  sources of the one-customer plan, built from vendor docs, sandbox run pending: tested with synthetic fixtures
  shaped after each vendor's published API, never run against a real or sandbox account (2026-12-24). Companies,
  sites, contacts, configurations/assets, tickets with notes and time entries, agreements as draft/expired/cancelled
  contract records (never active, never billing); read-only credentials stored encrypted, bounded timeouts, retries
  with backoff, paging; imported history runs no billing, notifications, workflow rules, SLA clocks or accounting
  (a test per source). Guide-level limits: attachments, contract/status mapping pages for these sources and a
  broader CSV import are planned, see 95.12)* — HaloPSA, ConnectWise Manage, Autotask, Syncro and a
  broader CSV import (ITFlow became the first source, 95.2), each listed as shipped only after a real-instance or sandbox run.
- **95.4 Value and field mapping with defaults and preview** *(shipped v3.17.890)* — per migration, each
  source ticket status, priority and category, the queue, contract type and status, and archived records start
  on a default and can be changed; a change rebuilds the plan from the staged data so the result is previewed
  before apply. The page also shows which source field goes where.
- **95.5 Tickets with history** *(shipped v3.17.890)* — tickets keep their source reference, dates, contact,
  asset and site; replies become comments (internal stays internal); worked time becomes time entries that are
  excluded from billing so they are never invoiced twice; attachments keep their files and the reply they
  belong to. Imported history runs no workflows, notifications, routing or SLA clocks, and contracts arrive as
  drafts (never active).
- **95.6 Verification report** *(shipped v3.17.890)* — per type: records in the export, imported, matched to
  existing records, skipped, failed, not importable and found in Clientst0r now; time and money totals; spot
  checks linking each sampled source ID to the record it became; every record not imported with the reason,
  downloadable as CSV.
- **95.7 Export bundle upload** *(shipped v3.17.890)* — a ZIP of the source tables (TSV from the database
  client, CSV, or JSON including API responses) plus the uploads folder; paths and sizes are checked, the bundle
  is never served and is deleted once staged; credentials come over only from a plain-text export and are
  encrypted in the staging. Administrator-only and audited (upload, mapping changes, apply and rollback
  confirmations and refusals, report downloads).
- **95.8 Invoice and payment history** *(shipped v3.17.926 — owner decision 2026-12-24: imported invoices are
  read-only history on the existing invoice model, marked imported with the source system, source id and number
  and the import time (a Clientst0r `IMP-` reference that never collides with invoice numbering); the default
  invoice queries, and so every send, reminder, late-fee, accounting, revenue, receivables, aging, report and
  dashboard path, never see them; a database check and model guards refuse sending, payments, lines, credit memos,
  voids, edits and accounting pushes; lines and payments are kept as the source reported them; shown with the
  status "Imported history" in their own section of the invoice list and the customer account, and on a read-only
  page; imported quietly (no notifications, workflows, tax or accounting) by the ITFlow, ConnectWise PSA, Autotask,
  HaloPSA and Syncro sources inside the plan, apply, replay and rollback guarantees; the vendor sources are built
  from vendor docs with a sandbox run pending (95.3); Atera, SuperOps and JSON invoice history planned, see 95.12)*
  — import past invoices and payments as read-only history that can never be sent, reminded or pushed to
  accounting again, and is never counted as revenue or receivables.
- **95.9 Whole-export run** *(partial — shipped v3.17.926 for ConnectWise PSA, Autotask, HaloPSA, Syncro and Atera:
  a run lists the source's customers, maps each to a Clientst0r customer, builds one dry run report, reviews and
  applies every customer in the one-customer dependency order with resume, rollback and a per-customer
  reconciliation summary; a customer is matched only by an earlier import of the same source customer, tax id, a
  website domain that names exactly one customer, or the operator's explicit mapping, never by name alone; creating
  missing customers only on request; ITFlow bundle and SuperOps customer lists planned, see 95.12)* — one run over every client of an export (each client to its customer,
  creating missing customers on request) instead of one migration per client.
- **95.10 Atera and SuperOps sources** *(partial — built from the vendor API documentation in v3.17.915 and
  tested with synthetic responses shaped after it: Atera (REST v3, `X-API-KEY`) and SuperOps (GraphQL, API token
  and `CustomerSubDomain` header) are rehearsal sources with paging, bounded timeouts, retries with backoff on rate
  limits, the key stored encrypted, and records checked against the chosen customer; locations, contacts, assets,
  tickets and comments from both, time entries from Atera; SuperOps worklogs not read yet; shipped status after a
  real or sandbox run, none available here (2026-12-21))* — two more PSA sources on the same plan, mapping, dry
  run, rollback and verification guarantees (95.1); listed as shipped only after a real-instance or sandbox run.
  Added 2026-12-20 from the competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)). Guide:
  [Migrating from Atera or SuperOps](migrating-from-atera-superops.md).
- **95.11 Generic JSON import** *(shipped v3.17.915 — a documented, versioned format
  ([Importing from a JSON file](importing-json.md)); upload with size and record limits, safe parsing and
  file-level checks; one customer of the file to a customer the importer may manage (creating missing customers
  is 95.9); per-record validation errors in the plan and the error report; value mapping, duplicate detection,
  dry run, apply with confirmation and verified backup, rollback and audit through the plan-based importer)* — a
  JSON file of customers, contacts, assets, tickets or documents imported through the same mapping, preview,
  validation, duplicate detection, dry run and rollback as the plan-based importers. Added 2026-12-20 from the
  competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)).

- **95.12 PSA migration follow-ups** *(planned)* — real or sandbox runs of the four 95.3 sources (needs vendor
  accounts); ticket attachments from them; contract type/status mapping pages and archived-record choice for them;
  SuperOps and ITFlow customer lists for whole-MSP runs (95.9); one background task for a whole run instead of one
  task per customer; Autotask zone lookup from the user name; invoice history (95.8) from Atera, SuperOps and the generic
  JSON format, and a portal view of imported history for customer users.

**Acceptance (95.2):** a real ITFlow export of at least one client with tickets, replies, time and attachments
is applied into a test customer, the verification report shows every type complete with matching minutes, the
spot checks match the source, and a rollback leaves the customer as it was.

**Sizing:** **L**.

</details>

---

<a id="phase-96"></a>

## Phase 96 — First-install setup wizard and interactive onboarding **(L · P0 · UX)** [in progress]
<!-- phase: ws=I area=usability stage=1 view=later deps="59, 64, 67" next="96.5 sample data" -->
**Status:** 🔵 In progress · **Priority:** P0 · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability · **Depends on:** 59, 64, 67  
**Next:** 96.5 sample data

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P0. A Setup Assistant for new installs and guided tours of the live interface. The wizard writes the
existing settings; it is not a second settings system. Spec:
[docs/plans/phases-96-100/96-setup-wizard-and-tours.md](plans/phases-96-100/96-setup-wizard-and-tours.md).

- **96.1 Default password and install readiness** *(shipped v3.17.730 — banner, system warning, readiness card; audit 2026-12-03: last-backup age has been checked since v3.17.744 through the off-host backup health — older than the configured alert days is a high-severity item with a link; test added v3.17.845)* — flag the installer's default administrator
  password until it is changed; one readiness check (2FA, site URL, mail, backups, scheduler, disk, pending
  migrations) with fix links, built on the upgrade preflight and system warnings.
- **96.2 First-install detection** *(shipped v3.17.786)* — the wizard is offered automatically only on a fresh install,
  after 2FA enrolment; upgraded installs are never redirected; extends the onboarding step engine with an
  install session that needs no customer. Built: `SystemSetting.setup_assistant_state` (migration marks existing
  installs "not offered"), a runtime guard (one user, no customers, no tickets), superusers only, "Later".
- **96.3 Setup Assistant, core steps** *(shipped v3.17.786 — superusers only until the setup permission lands)* — MSP details and branding, administrator security, modules,
  technicians, teams and roles, review; progress, save and resume, Back / Next / Skip, required and optional
  steps marked; reopen any time under Administration → General without overwriting anything.
- **96.4 Setup Assistant, service steps** *(shipped v3.17.786 — first prospect follows Phase 97)* — first customer or first prospect, service desk mail,
  routing and notifications, optional integrations with their existing connection tests, backup and health
  readiness. Secrets never appear in summaries or logs.
- **96.5 Isolated sample data** *(planned)* — an optional, clearly marked demo customer that never appears in
  reports, exports, billing or outbound messages, removable in one action.
- **96.6 Guided tours** *(planned)* — real tours over the live interface (highlighted element, step prompt) for
  owner, manager, sales, Level 1 and Level 2/3 technicians and portal users; steps follow permissions, enabled
  modules and current navigation; completion, dismissal and replay per user; no new UI framework.
- **96.7 Contextual help** *(planned)* — help links from the relevant screens and a rewritten getting-started
  guide.
- **96.8 Where each setup step stands** *(shipped v3.17.890 — Batch 3)* — every Setup Assistant step can show what
  works, what failed and what to do next, from the database and the stored readiness checks only (no outbound call):
  customers, outgoing mail and each mailbox, queues, SLA defaults and contracts, accounting connections, readiness.
- **96.9 Ticket queue step** *(shipped v3.17.890 — Batch 3)* — lists the active queues and adds one (unique name and
  slug); basic path.
- **96.10 SLA targets step** *(shipped v3.17.890 — Batch 3)* — default first-response and resolution targets per
  priority, written to the priorities with a before/after audit entry; an unchanged form writes nothing; contracts and
  customer overrides still win.
- **96.11 Accounting connection step** *(shipped v3.17.890 — Batch 3)* — the accounting providers as tiles opening
  their own configuration screens (113.14), with each connection's last sync, its last error and a fix link; optional.
- **96.12 Mailbox intake status** *(shipped v3.17.890 — Batch 3)* — the mail step lists each mailbox that turns e-mail
  into tickets with its last check, the last error when it failed and a link to fix it, or a link to add the first one.
- **96.13 Off-host backup readiness warning can be set aside when backups are made elsewhere** *(shipped v3.17.912 — owner request 2026-12-19: Settings → Maintenance → Off-host backups, "Backed up another way": a superuser records how the install is backed up (a note, and confirmation that `keys.env` is included or kept elsewhere); while off-host backups are not configured or switched off, the readiness check shows that statement, who recorded it and when, instead of a warning, and says Clientst0r does not check those backups; a configured destination that fails still warns; recorded and withdrawn in the audit log; core 0159, `core/tests/test_readiness.py` ExternalBackupStatementTests)*
  - *(fixed v3.17.913 — owner report 2026-12-20: after the statement was recorded the settings center still showed the warning from the list stored by the last full readiness check; recording or withdrawing now re-runs the off-host check in that stored list, and the stored list re-runs it once by itself when the off-host settings changed after the list was made (a statement recorded before v3.17.913).)*
- **96.14 Dismiss readiness items; the readiness section folds away** *(shipped v3.17.913 — owner request 2026-12-20: on Administration a superuser can dismiss an item that needs attention with a reason (audited; listed as dismissed with who and why; Undo dismiss); critical items cannot be dismissed; a dismissal ends by itself once the check passes, so a later failure warns again; the Install readiness section opens by itself only while something needs attention and otherwise folds to one line; the setup assistant counts dismissed items the same way.)*

Dependencies: Phases 59 (preflight), 64 (roles), 67 (navigation). Acceptance: fresh installs (script and
Docker) are offered the wizard after 2FA enrolment and upgraded installs are not; every step saves through the
existing settings; sample data never reaches real figures. Testing: detection on empty and populated databases,
2FA ordering with the real middleware, permission and customer-boundary tests for every step and tour, upgrade
rehearsal, a browser run of a multi-page tour.

**Added 2026-11-20 (planned):** one module-health page — for each module: enabled, configured, connection
tested, healthy, documented — linked from the setup wizard and Settings.

**Sizing:** **L** — readiness and detection first, then the wizard, then tours.

</details>

---

<a id="phase-97"></a>

## Phase 97 — Prospect IT assessment and CRM enhancements **(L · P1 · sales)** [planned]
<!-- phase: ws=E stage=4 view=later deps="5, 64, 75.3" next="97.1 assessment templates" -->
**Status:** ⬜ Planned · **Priority:** P1 · **Workstream:** E. Sales & CRM · **Area:** CRM · **Depends on:** 5, 64, 75.3  
**Next:** 97.1 assessment templates

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P1. Extends the CRM (Phase 5) so a salesperson or technician can record a prospect's whole IT
environment during a meeting, then turn approved answers into draft records when the deal is won. Spec:
[docs/plans/phases-96-100/97-prospect-assessment-crm.md](plans/phases-96-100/97-prospect-assessment-crm.md).

- **97.1 Assessment templates** *(partial — shipped v3.17.926: versioned templates (crm.AssessmentTemplate) with sections and Yes / No / Unknown, number, choice and text questions, a starter template covering business, endpoints, servers, network, applications, security, backup, current IT support and financial questions, immutable once an assessment uses it, new versions copy the rules; built on its own JSON schema, not yet the request-form schema engine; no in-app template editor (new versions are edited in admin), conditional questions planned. Remaining: the gaps named in this note)* — reusable, versioned templates on the request-form schema engine:
  sections, optional and conditional questions, Yes / No / Unknown, numbers, choices and short text; a starter
  template covering business profile, endpoints, servers, network, applications, security, backup, current IT
  support and business and financial details.
- **97.2 Assessments on leads and opportunities** *(partial — shipped v3.17.926: assessments attach to opportunities with one answer form, several assessments per opportunity, notes and evidence file per question; not on leads, no Quick / Detailed split, autosave or per-section attachments yet. Remaining: the gaps named in this note)* — Quick and Detailed views of the same answers,
  autosave and resume, notes and attachments per section, tablet and phone layout, several assessments per
  lead over time.
- **97.3 Answer provenance** *(partial — shipped v3.17.926: each answer stores who supplied it, who recorded it and when, source (interview, inventory import, technician observation) and verified / unverified / disputed, with Unknown an explicit answer; no per-answer history yet (see 97.4). Remaining: the gaps named in this note)* — who supplied each answer, who recorded it, and whether it is
  verified, unverified or disputed; "Unknown" is an explicit answer.
- **97.4 Revisions and compare** *(planned)* — immutable revisions with side-by-side comparison.
- **97.5 Reports and summaries** *(partial — shipped v3.17.926: staff report and a customer-facing summary without internal notes, cost or margin, printable and as PDF; the AI summaries and revision-based reports are not built. Remaining: the gaps named in this note)* — printable and PDF report, customer-facing variant without
  internal notes; **OPTIONAL AI** assessment and meeting summaries with action items, gated by
  `psa_ai_enabled`, drafts only.
- **97.6 Conversion to draft records** *(planned)* — on conversion, verified answers become draft customer,
  location, contact, asset, documentation, plan, quote, contract, onboarding project and remediation records
  through the existing lead conversion and onboarding wizard; unverified answers become "to confirm" items;
  duplicates are linked, not created.
- **97.7 Risk and readiness scores** *(planned)* — deterministic, explained per answer; unknown never counts as
  healthy.
- **97.8 Qualification rules** *(planned)* — MSP-defined qualification and profitability acceptance rules,
  advisory only.
- **97.9 Unified communications history** *(planned)* — sales activities, assessment events and (with Phase 99)
  calls on one timeline.
- **97.10 Imports and reconciliation** *(planned)* — optional spreadsheet import before conversion; discovery
  and RMM counts reconciled after conversion for review, never overwriting answers.
- **97.11 Assessment template editor** *(planned)* — in-app editor for unlocked template versions (sections, questions, rules), conditional questions, and moving the template schema onto the request-form schema engine; found while building 97.1.

Dependencies: Phases 5 (CRM), 64 (roles), 75.3 (commercial onboarding). Acceptance: one answer set behind both
views; only verified answers create records; prospects stay out of customer lists until conversion. Testing:
schema compatibility with request forms, conversion and rollback, sales versus technical permissions,
customer-boundary tests, AI gating, a tablet-viewport browser run.

**Sizing:** **L** — templates and assessments first, then provenance, revisions and conversion.

Program link (2026-11-20): this phase carries the IT Discovery wizard of the
[MSP billing program](plans/msp-billing-program/README.md) §H. Opportunity → quote today creates an empty quote;
97 and 98 feed Phase 103 proposals.

</details>

---

<a id="phase-98"></a>

## Phase 98 — Service estimator and forecast accuracy **(L · P1 · sales)** [planned]
<!-- phase: ws=E stage=4 view=later deps="97, 68–70, 75, 76, 92" next="98.1 estimation models" -->
**Status:** ⬜ Planned · **Priority:** P1 · **Workstream:** E. Sales & CRM · **Area:** CRM · **Depends on:** 97, 68–70, 75, 76, 92  
**Next:** 98.1 estimation models

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P1. Estimates monthly effort, cost and a price range from the Phase 97 assessment with a
deterministic, explainable engine, then checks the forecast against actual results. Spec:
[docs/plans/phases-96-100/98-service-estimator-forecasting.md](plans/phases-96-100/98-service-estimator-forecasting.md).

- **98.1 Estimation models** *(planned)* — MSP-defined, versioned rules per user, endpoint, server, location,
  application and service, with low / expected / high hours, onboarding hours and bounded complexity
  allowances; changes need approval.
- **98.2 Calculation engine** *(partial — shipped v3.17.926: deterministic findings from answers and priced estimate lines (Decimal, core.money, pricing resolver; unpriced stays unpriced); hours, labour cost, margin range and confidence are not built. Remaining: the gaps named in this note)* — deterministic: monthly hours range, onboarding and remediation
  estimate, labor cost from existing cost rates, known vendor costs (unknown stays unknown), price range for the
  target margin, projected gross profit, confidence, assumptions and missing-data warnings, each with its
  working shown.
- **98.3 Estimates on opportunities** *(partial — shipped v3.17.926: estimates are stored per assessment with their priced lines and mapped price-book items; not frozen on send and no model version yet. Remaining: the gaps named in this note)* — stored with their inputs and model version; frozen when a
  quote is sent.
- **98.4 Explanations** *(planned)* — **OPTIONAL AI**, gated by `psa_ai_enabled`: explains estimates, risks,
  missing information and plan fit, and drafts proposal text; every figure is checked against the computed
  input. AI never approves pricing, edits contracts or sends proposals.
- **98.5 Plan comparison and draft quote** *(partial — shipped v3.17.926: selected estimate lines are added to a draft quote through the existing opportunity-to-quote path (never sent); no comparison against service plans yet. Remaining: the gaps named in this note)* — compare the MSP's own service plans against the
  estimate; create a draft quote through the existing draft-with-approval pattern; never sent automatically.
- **98.6 Forecast-versus-actual reviews** *(planned)* — 30, 60 and 90-day and quarterly reviews of hours, labor
  cost and margin with onboarding effort separated from steady state; surfaced in existing reports, the
  executive overview and the advisor.
- **98.7 Assumption-change recommendations** *(planned)* — proposals based on review history that a person
  accepts into a new draft model version; nothing applied silently.
- **98.8 Prospect intelligence** *(planned)* — missing services, upsell, readiness report and follow-up
  questions.

Dependencies: Phase 97; Phases 68, 69 (pricing, rate cards), 70 (quote conversion), 75 and 76 (profitability,
advisor); Phase 92 improves actual counts. Acceptance: same inputs always give the same results; unknown costs
never shown as numbers; costs and margins visible only with internal-cost permission. Testing: table-driven
engine tests, onboarding split, cost visibility, customer scoping of actuals, AI figure validation, an end-to-end
run from assessment to 30-day review.

**Sizing:** **L** — models and engine first, then plan comparison, then reviews.

Program link (2026-11-20): the rules-based workload estimator, low / expected / high scenarios and standard
proposal generation of the [MSP billing program](plans/msp-billing-program/README.md) §H build on this phase;
all of it works without AI.

</details>

---

<a id="phase-99"></a>

## Phase 99 — Phone system integration and call-to-ticket **(XL · P2 · integrations)** [in progress]
<!-- phase: ws=G area=integrations,ticketing stage=6 view=now deps="64, 81, 82" next="99.13 live provider verification, then 99.2 Asterisk bridge and 99.12 role keys" -->
**Status:** 🔵 In progress · **Priority:** P2 · **Workstream:** G. Customer Portal & Communications · **Area:** Ticketing, Integrations · **Depends on:** 64, 81, 82  
**Next:** 99.13 live provider verification, then 99.2 Asterisk bridge and 99.12 role keys

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P2. Connects Clientst0r to a PBX the MSP already runs; media and routing stay on the PBX and calls
never transit Clientst0r. First target: Asterisk 22 LTS and FreePBX 17 through the Asterisk Manager Interface,
via a small bridge on the PBX host. No platform is listed as supported until its integration is verified. Spec:
[docs/plans/phases-96-100/99-pbx-integration.md](plans/phases-96-100/99-pbx-integration.md).

**Decision 2026-12-24: owner go.** Build started on `dev/telephony`. Design and audit:
[docs/TELEPHONY.md](TELEPHONY.md). The first increment uses providers with public, documented webhooks and APIs,
building only what those documents describe: a provider-neutral `telephony` app (connections with sealed
credentials, extensions, call records, events, a derived E.164 phone index), the Clientst0r signed event contract
v1 (HMAC with a mandatory timestamp, for PBX bridges and middleware) and a Twilio Programmable Voice adapter
(signature-verified status callbacks, click-to-call through the technician's own phone). Everything is off by
default; providers are mocked in tests and nothing is verified against a live account yet. RingCentral, 3CX and
Microsoft Teams Phone call records stay planned under 99.11 until their delivery authentication, licensing or
real-time suitability is confirmed from their documentation.

- **99.1 Adapter framework and signed event contract** *(shipped v3.17.926 — telephony app with adapter registry, signed contract v1 and Twilio adapter; signature, timestamp and replay checks on api_access.webhook_guard; per-connection rate limit; telephony_webhook endpoint group for Phase 81 rules; ranked call states so late events never move a call backwards)* — vendor-neutral call events with HMAC
  signatures, timestamps, replay protection, ordering and retries on the existing webhook guard; network
  rules from Phase 81.
- **99.2 Asterisk / FreePBX bridge** *(planned)* — a small outbound-only process on the PBX host with an
  on-disk buffer; AMI kept on localhost; continuous integration against a real containerized Asterisk.
- **99.3 Number normalization and matching** *(partial — E.164 normalization and strong matching to contacts and customers, ambiguous numbers listed and never auto-picked, shipped v3.17.926; leads, PSA contacts and users as sources planned)* — E.164 normalization; matches to contacts,
  customers, leads and users, with ambiguous matches shown as such. A phone number never establishes identity
  or authorization.
- **99.4 Caller popup** *(partial — polled screen pop for the technician whose extension rings, permission-filtered match, unverified-caller label, confirm caller, create or link a ticket shipped v3.17.926; contract and SLA facts and new lead planned)* — compact slide-out with caller, customer, open tickets and permitted
  contract and SLA facts; quick ticket or new lead.
- **99.5 Click-to-call** *(partial — Twilio click-to-call from the technician's own extension on contact and call pages, per-technician rate limit, audit, honest states shipped v3.17.926; ticket and lead pages and the PBX bridge command queue planned)* — from customer, contact, ticket and lead records through the PBX, with
  permission checks, rate limits and an audit trail.
- **99.6 Call log and timelines** *(partial — call log and call page; calls on ticket, contact and customer pages; time entry draft from a call through the ticket's manual time entry (technician submits, normal approval, never billed automatically) shipped v3.17.926; lead timeline planned)* — inbound, outbound and missed calls on ticket, contact,
  customer and lead timelines.
- **99.7 Missed calls, voicemail-to-ticket and callbacks** *(planned)* — voicemail-to-ticket optional and off
  by default; callback due times in business hours.
- **99.8 Queue and agent status** *(planned)* — where the PBX reports them; IVR, trunks and routing stay in the
  PBX.
- **99.9 Health alerts** *(planned)* — bridge offline and signature failures through the event layer
  (Phase 82).
- **99.10 Recording and transcription policy** *(partial — off by default, https links to provider-held recordings only, encrypted, after an administrator confirms the consent notice shipped v3.17.926; own permission, audited access and transcription planned)* — off by default; links to PBX-held recordings only,
  behind their own permission; transcription would be **OPTIONAL AI** with consent and retention settings.
- **99.11 Further adapters** *(partial — Twilio Programmable Voice adapter shipped v3.17.926 (mocked tests, not live-verified); RingCentral, 3CX, Microsoft Teams Phone call records, Yeastar, Wazo, FreeSWITCH and Grandstream planned)* — Yeastar P-Series, 3CX, Wazo Platform, FreeSWITCH / FusionPBX,
  Grandstream UCM, RingCentral (once a per-delivery verification scheme is confirmed) and Microsoft Teams Phone
  call records (post-call logs only, no live popup), one at a time, each after licensing checks and a verified
  integration.
- **99.12 Dedicated telephony role keys** *(planned)* — `telephony_view_calls`, `telephony_click_to_call`,
  `telephony_listen_recordings`, `telephony_manage_connections` in the role registry; the first increment uses
  `tickets_view`, `tickets_create` / `tickets_edit` and `integrations_configure`.
- **99.13 Live provider verification** *(planned)* — a recorded run against a real provider account (test
  numbers, no customer traffic) in the integration validation register before any platform is listed as
  supported.
- **99.14 Call-log polling and retention** *(planned)* — provider call-log polling with bounded retries and
  backoff to back-fill missed webhooks, and a scheduler task pruning call metadata after the retention period.

Dependencies: Phases 81, 82, 64; uses Phase 93 calendars and Phase 97 leads when present. Acceptance: a
disconnected PBX never affects sign-in or ticketing; call state is stored in the database; every call
operation is permission-checked. Testing: signature, replay and ordering tests, customer-boundary tests on
popups and call lists, failure-isolation tests, and a CI job placing real calls against containerized
Asterisk 22.

**Sizing:** **XL** — contract and bridge first, then matching and popup, then click-to-call and call history.

</details>

---

<a id="phase-100"></a>

## Phase 100 — Optional simple PBX appliance **(XL · P4 · exploratory)** [planned]
<!-- phase: ws=G area=integrations state=deferred view=later deps=99 next="Go/no-go review after Phase 99 ships" blocker="Exploratory; not built until Phase 99 is proven" unblock="Go decision against the recorded criteria" -->
**Status:** ⏸️ Deferred · **Priority:** P4 · **Workstream:** G. Customer Portal & Communications · **Area:** Integrations · **Depends on:** 99  
**Next:** Go/no-go review after Phase 99 ships  
**Blocked:** Exploratory; not built until Phase 99 is proven — *unblocks when:* Go decision against the recorded criteria

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P4, exploratory. An optional, separate PBX appliance built on an existing open-source engine (no new
SIP or media stack), isolated from the Clientst0r application and database so voice keeps working when
Clientst0r is offline. **Not to be built until Phase 99 is proven with real users and the go/no-go criteria
are met.** The owner go of 2026-12-24 covers the Phase 99 integration; this appliance keeps its own go/no-go. Spec:
[docs/plans/phases-96-100/100-simple-pbx-appliance.md](plans/phases-96-100/100-simple-pbx-appliance.md).

- **100.1 Research refresh** *(planned)* — Asterisk versus FreeSWITCH, licensing, measured footprint, trunk and
  NAT compatibility, TLS / SRTP, toll-fraud prevention, call-rate and destination limits, emergency calling
  (Kari's Law and RAY BAUM'S Act dispatchable location), recording consent, updates and support burden.
- **100.2 Go / no-go review** *(planned)* — recorded against the criteria in the spec: shipped Phase 99,
  documented demand, staffed patching, emergency-calling scope, toll-fraud defaults, licensing review and
  measured capacity.
- **100.3 Implementation plan** *(planned — only on a go decision)* — minimum feature set: trunks, DID routing,
  extensions, ring groups, sales and support queues, basic IVR, voicemail, business hours and holidays,
  transfers, call history, softphones, Clientst0r popups through the Phase 99 bridge, health monitoring, backup,
  restore and updates.

Dependencies: Phase 99 shipped and proven; Phases 59, 93, 94. Acceptance for this phase: a recorded go/no-go
decision. Testing (if built): the Phase 99 Asterisk CI harness, security scans, emergency-calling tests on a
test route, update and restore rehearsals, load tests.

**Sizing:** **XL** if built; the exploratory work itself is **S**.

</details>

---

<a id="phase-101"></a>

## Phase 101 — Ticket Time & Charges and prepaid-hour ledger **(XL · P0 · billing)** [shipped — v3.17.751]
<!-- phase: ws=B stage=1 deps="1, 36, 69, 70, 73, 93" -->
**Status:** ✅ Complete · **Priority:** P0 · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 1, 36, 69, 70, 73, 93

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 101](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-101).

---

<a id="phase-102"></a>

## Phase 102 — Ready for Billing queue and invoice integrity **(L · P0 · billing)** [in progress]
<!-- phase: ws=B stage=1 view=next order=2 deps="15, 36, 75, 92, 101" -->
**Status:** 🔵 In progress · **Priority:** P0 · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 15, 36, 75, 92, 101

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P0 (§D, §E). Extends Phase 36 pre-invoice approval and the existing invoices.

- **102.1 Account charge bundling under a lock** *(shipped v3.17.753)* — bundling a customer's account charges into an
  invoice runs in one transaction with a row lock; today two quick clicks can bill the same charges twice.
- **102.2 Accurate unbilled list** *(shipped v3.17.753)* — the client-account "Unbilled work" list excludes time already
  invoiced.
- **102.3 Ready for Billing queue** *(shipped v3.17.885 — agreement recurring fees due now listed per customer (billed once, by the recurring run or on a consolidated draft) and customer-approved extra work marked on its lines; earlier: time, items, fees, account charges, adjustments and project milestones with approve, hold, exclude and adjust shipped v3.17.753. Recurring account charges (psa.Charge templates) appear once their generator, 92.1, creates them)* — approved unbilled time, items, expenses, overages, recurring
  charges, milestones and customer-approved work across tickets; review, approve, hold, exclude, adjust.
- **102.4 Consolidated invoices** *(shipped v3.17.885 — completed project milestones on the same draft, claimed under the customer billing lock so the project page and the queue bill a milestone once; earlier: tickets, account charges and the agreement fee on one draft shipped v3.17.757)* — several tickets, charges and the contract fee on one invoice;
  every line keeps its source; retries never double bill; finalized invoices corrected only by credit notes.
- **102.5 Invoice presentation** *(shipped v3.17.767)* — itemized, grouped by ticket, monthly summary or summary with a
  service report; MSP branding. Default in Settings → Billing, overridable per customer, contract and draft invoice;
  frozen when the invoice leaves draft; the same layout on the staff page, portal and PDF.
- **102.6 Recurring billing gaps** *(shipped v3.17.885 — billing in arrears per agreement (the period is invoiced when it ends, under the same once-per-period key; cancel-at-period-end bills the last period then cancels), failed-billing alerts (one open issue per agreement, kind and period, shown as system warnings and in their digest; a later run that bills the period resolves it; one agreement failing no longer stops the run), and Billing → Recurring billing with a stored dry run; switching automatic billing on needs a dry run from the last 24 hours)* — billing in arrears, failed-billing alerts, an in-app dry run. Diagnostic hardening (pending main verification) keeps exception and accounting error text out of recurring billing issues and scheduler output. Skip warnings identify contracts and organizations by numeric ID only. Generation errors use fixed log messages.
  before automatic billing is switched on (extends Phase 15 and 92).
- **102.7 One set of financial definitions** *(shipped v3.17.768)* — billed, collected and recognized revenue, direct cost,
  gross profit and margin defined once and used by every report (Phase 75.1 today uses three revenue definitions);
  partial costs labelled as partial.
- **102.8 Settings → Billing** *(shipped v3.17.757)* — a page for the billing settings that exist but cannot be changed
  anywhere (invoice approval threshold, late fees, automatic accounting push), with per-customer and per-contract
  overrides showing where each value comes from.
- **102.9 Ticket billing follow-ups from Phase 101** *(shipped v3.17.885 — "Out of scope" time classification billed at the labour rate under a flat-fee or prepaid agreement without using prepaid hours; extra work requests the customer approves in the portal (client approvals) or staff record with a note, holding the linked time and item lines off invoices until approved; customer and MSP stock with a storage-location filter in Add Item; `GET/POST /api/mobile/v1/tickets/<id>/billing/` for items and the billing summary)* — out-of-scope work charged under a flat-fee agreement (billable overriding covered), customer approval of extra work and an approval step for item lines from the ticket, an MSP-wide or per-location stock picker for ticket items, and items and the billing summary in the mobile API.
- **102.10 Where each invoice line came from** *(shipped v3.17.890 — the staff invoice page lists every line's
  source: the agreement and period, the time entry with technician, date and who approved its timesheet, the item,
  the account charge and who raised it, the device or seat count with its source and the time it was read (kept on
  the line when it is written, so it survives the meter reset), a line typed by hand and who added it, hand changes
  of quantity or price, and the Ready for Billing decision that approved it)* — line provenance.
- **102.11 Changes since the last invoice** *(shipped v3.17.890 — an agreement invoice is compared with the previous
  invoice of the same agreement: lines added or no longer billed, quantity and price changes, the change in total
  and the agreement's recorded edits since)* — contract and quantity changes.
- **102.12 Stale device and seat counts** *(shipped v3.17.890 — usage counts record their source (by hand, RMM,
  MDM, PSA, directory, import, API) and when they were read; counts older than Settings → Billing "Count is stale
  after" (7 days by default) are flagged on the draft and listed before the next billing run. Device and seat
  syncs that write counts automatically are not wired yet: counts are set through the agreement meter (by hand,
  import or API); owner decision 2026-12-10: no automatic device or seat counts yet)* — stale counts flagged
  before billing.
- **102.13 Billing reconciliation** *(shipped v3.17.890 — per agreement period and month: expected (the agreement's
  fixed lines at today's terms plus the usage counted), invoiced and the total the accounting system reported,
  with not invoiced, differs, not synced, not read back and accounting drift states, and a CSV; audit 2026-12-24:
  the usage part of "expected" was read from the invoice itself, so usage could never differ — since v3.17.926 it
  comes from the independent count (92.2), with under-billed and over-billed states, and usage that cannot be
  counted independently is marked as not checked)* — expected vs invoiced vs synced.
- **102.14 Approval history** *(shipped v3.17.890 — the invoice's audit trail (created, approved, held, sent,
  pushed, edited) with the approvals on its lines)* — who approved what.
- **102.15 Recovery from failed accounting sync** *(shipped v3.17.890 — failed and unresolved pushes and dead or waiting
  accounting jobs listed with the reason and a retry (the invoice's own push: permission-checked, held invoices
  refused, an unknown earlier outcome reconciled first so no second invoice is created), tested with the provider
  test double; verification against a real QuickBooks Online / Xero company still to do)* — visible failure,
  safe idempotent retry.
- **102.16 Review before posting** *(shipped v3.17.890 — Billing → Before posting lists draft invoices with stale
  counts, quantity or price changes, an unusual change in total (Settings → Billing threshold, 25% by default),
  failed syncs or an approval hold, and the draft invoice shows the same list; reminders only, every invoice is
  still approved and sent by a person)* — needs-review list before charges are posted.
- **102.17 Billing day at the end of the month** *(shipped v3.17.939)* — a contract billed on the 29th, 30th or 31st is
  billed on the last day of a shorter month and on its own day again after that, also across renewals, in arrears and
  for partial periods. A contract that had already moved to an earlier day stays there until its next billing date is
  changed.
- **102.18 Ready for Billing leaves nothing out** *(shipped v3.17.940)* — the list, its totals, the dashboard figure and
  the draft preview stopped at 100 tickets and 500 account charges, milestones and due agreements, without saying so.
  Everything waiting is now read, in batches (153.151).

</details>

---

<a id="phase-103"></a>

## Phase 103 — Quote builder, options and price-book selection **(L · P1 · sales)** [in progress]
<!-- phase: ws=E stage=4 view=later deps="65, 68, 70" next="103.1 price book in the editors; 103.4 quantity limits; 103.6 discount thresholds" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** E. Sales & CRM · **Area:** CRM · **Depends on:** 65, 68, 70  
**Next:** 103.1 price book in the editors; 103.4 quantity limits; 103.6 discount thresholds

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P1 (§G). Extends the existing quotes and the Phase 65 signing; no second quote or signing module.

- **103.1 Price book in the editors** *(planned)* — catalog search on quote and invoice lines with price
  snapshots (completes 68.3) and staff screens for the price book outside Django admin (completes 68.1);
  customer-specific, bundle, volume and effective-dated prices; stale distributor price warnings.
- **103.2 Recurring and one-time totals** *(partial — one-time and per-frequency recurring totals of the chosen
  lines, tax and total on the quote page, PDF and sign page, one billing contract per frequency (psa.quote_options.totals,
  quote_contracting.create_contracts_by_frequency) shipped v3.17.926; contract value over the term planned)* — monthly
  recurring, one-time subtotal and contract value shown separately, tax separately; payment terms, contract length,
  effective and expiry dates, assumptions and exclusions.
- **103.3 Quote templates** *(shipped v3.17.926 — QuoteTemplate with immutable versions saved from a quote, new quotes re-priced from the price book for the customer, service plan carried; psa.quote_revisions)* — editable, versioned templates fed by service plans and the price book.
- **103.4 Packages and optional items** *(partial — packages (choose one), choose-at-most-one, bundles, optional lines
  and dependencies; the customer chooses on the sign page or staff record the choice; the choice is part of the
  signed content and only chosen lines reach contracts, invoices, purchase orders and projects shipped v3.17.926;
  per-line quantity limits the customer can change planned)* — Good / Better / Best options in one proposal, optional,
  mutually exclusive and bundled items with quantity limits and dependencies; the customer chooses, the chosen
  configuration becomes a fixed, approved revision before signing, and the signature evidence covers it; only the
  chosen option is ever activated.
- **103.5 Revisions and signing** *(shipped v3.17.926 — revision chain with frozen earlier revisions, renewed
  internal approval and signature for a revision of a signed quote, multi-party sequential signing with
  countersignature through a contract document, decline with reason on the sign page, hourly expiry and reminder
  job psa_quote_lifecycle through the delivery outbox)* — quote versions with immutable accepted revisions; multiple and
  sequential signers, MSP countersignature, decline with reason, reminders, expiry job, reusing the Phase 65
  contract-document signing that already supports these.
- **103.6 Margin guardrails** *(partial — staff-only line and total margin from the cost snapshot, Settings →
  Billing minimum quote margin, sending and signing blocked until an approval bound to the content and costs is
  recorded shipped v3.17.926; large-discount approval thresholds planned)* — revenue, direct cost and expected margin against the target before
  sending; approval thresholds for low margin and large discounts, enforced server-side; never shown to customers.
- **103.7 Quote-to-cash dashboard** *(partial — Quotes → Quote to cash: each quote with stage, approval blocker,
  contracts, purchase orders, invoices, billed and paid, per customer in reach shipped v3.17.926; onboarding and
  unbilled-work stages planned)* — drafts, approvals, sent, awaiting signature, accepted, awaiting
  activation, onboarding, unbilled work, draft and overdue invoices, with blockers and next actions; sales
  analytics kept apart from contracted and recognized revenue.

</details>

---

<a id="phase-104"></a>

## Phase 104 — Customer approvals, deposits, change orders and portal billing **(L · P1 · billing)** [in progress]
<!-- phase: ws=B stage=4 view=later deps="72, 101, 103" next="104.1 out-of-scope approval" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 72, 101, 103  
**Next:** 104.1 out-of-scope approval

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P1 (§B, §G, §J).

- **104.1 Out-of-scope approval from a ticket** *(planned)* — itemized estimate through a secure link; approve,
  decline or ask; approver, time, exact revision and decision recorded; work and invoices link to it; changes past
  the contract threshold need a new approval.
- **104.2 Deposits and payment schedules** *(shipped v3.17.926 — fixed or percentage deposits and installments
  (due date or milestone) on a quote or project, deposit invoices posted to the deposit liability account, a paid
  deposit applied once to a later invoice (unique application under the billing lock), refund of an unapplied
  deposit by credit memo, project balance before tax; psa.billing.deposits)* — percentage or fixed deposits, milestones, deposit
  invoices, balance due, application to the final invoice, refunds and credits; deposits not counted as earned
  revenue early.
- **104.3 Change orders** *(shipped v3.17.926 — ChangeOrder on a project or agreement with revisions, effective
  date, customer approval in the portal or recorded by staff, dispute and resolution, project change orders billed
  once on the project invoice, agreement change orders as one account charge, optional contract amendment
  document; psa.billing.change_orders)* — through the quote and signing path; the original agreement is kept, the
  difference, effective date and authorization recorded, with version history.
- **104.4 Portal billing additions** *(planned)* — agreements, block balances and usage history, service
  summaries, disputes and explanation requests; never costs, margins or internal notes.
- **104.5 Deposit liability in accounting pushes** *(planned)* — deposit invoice lines carry the deposit liability
  account and a liability provenance (104.2); verify each accounting provider maps that account and the later
  credit line, so a deposit is not booked as earned revenue in the ledger it is pushed to.
- **104.6 Recurring change orders on agreements** *(planned)* — an approved agreement change order is billed as one
  account charge today (104.3); a change that alters the recurring amount from its effective date is not built.
- **104.7 Named approvers for change orders** *(planned)* — portal approval and dispute of change orders follow the
  customer approval permission; limiting them to named approvers per customer is not built.

</details>

---

<a id="phase-105"></a>

## Phase 105 — Market pricing research and AI proposals **(L · P3 · OPTIONAL AI)** [planned]
<!-- phase: ws=E stage=6 view=later deps="76, 97, 98, 103, 56" next="105.1 research provider" -->
**Status:** ⬜ Planned · **Priority:** P3 · **Workstream:** E. Sales & CRM · **Area:** CRM · **Depends on:** 76, 97, 98, 103, 56  
**Next:** 105.1 research provider

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Priority P3 (§I). Extends Phase 76; every switch separate, off by default, gated by `psa_ai_enabled`; billing and
quoting work fully without it.

- **105.1 Research provider and markets (OPTIONAL AI)** *(planned)* — a configurable search provider, geographic
  markets (city to national, several territories), legitimate public sources only, terms and rate limits respected;
  each observation stores source, URL, retrieval date, region, scope, price, unit, terms, confidence and
  comparability; nothing invented, verified prices kept apart from estimates.
- **105.2 Item and package pricing (OPTIONAL AI)** *(planned)* — Analyze Pricing on catalog items, packages and
  custom packages with scope normalization; recommendations combine market evidence with internal cost and never
  override the target margin; prices change only on explicit acceptance.
- **105.3 Prospect proposal (OPTIONAL AI)** *(planned)* — Analyze Prospect & Build Quote: Phase 97 assessment,
  Phase 98 estimate, market evidence, Basic / Standard / Premium, margins, risks and gaps, into an editable Phase
  103 quote; proposal text written only from recorded facts; approval stays human.
- **105.4 Market reports and customer reviews (OPTIONAL AI)** *(planned)* — market and pricing intelligence
  reports with methodology, sources and limitations; renewal reviews; a what-if simulator that separates facts,
  assumptions and AI suggestions.
- **105.5 AI pricing settings (OPTIONAL AI)** *(planned)* — per-feature switches, provider and model, search
  provider, encrypted keys, budgets and request limits, data-sharing rules, research retention; redaction, no
  secrets sent, prompt-injection protection for fetched pages, usage and cost logging.

</details>

---

<a id="phase-106"></a>

## Phase 106 — Device management (MDM) integrations **(XL · P2 · devices)** [in progress]
<!-- phase: ws=D stage=3 view=next order=9 deps="64, 74.9, 82, 92" next="106.4 approved device actions, lock and retire first; sandbox-tenant verification per provider" blocker="Mosyle has no official API documentation found" unblock="Obtain official Mosyle API documentation (other providers unaffected)" -->
**Status:** 🔵 In progress · **Priority:** P2 · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 64, 74.9, 82, 92  
**Next:** 106.4 approved device actions, lock and retire first; sandbox-tenant verification per provider  
**Blocked:** Mosyle has no official API documentation found — *unblocks when:* Obtain official Mosyle API documentation (other providers unaffected)

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Inventory, compliance and approved device workflows through established MDM providers — Microsoft Intune with
Entra ID devices, Jamf Pro, Kandji, Mosyle (once its official API documentation is obtained), Apple Business Manager (device assignment and enrollment records) and
Android Enterprise through a supporting provider. No native MDM server. Specification:
`docs/plans/mdm/README.md`.

- **106.1 Provider connections** *(shipped v3.17.885 — `mdm` app: Intune + Entra ID, Jamf Pro, Kandji, Apple Business Manager and Android Enterprise connections per customer or MSP-wide with customer mapping; sealed credentials, rotation with audit and expiry warning, TLS verification, bounded timeouts, connection test recording provider version, granted permissions, capabilities and excess permissions; read-only enforced in code; Mosyle listed as unavailable)* — several connections per provider, each mapped to customers;
  least-privilege provider credentials (read-only first), sealed storage, rotation, TLS verification, a
  connection test and the provider's reported capabilities.
- **106.2 Device inventory** *(shipped v3.17.885 — scheduled and on-demand sync, idempotent upsert by provider ID, removed devices kept, personal devices only where the customer allows and never with apps, serial matching to assets and RMM devices with review and sticky decisions, never creating assets)* — Windows, macOS, iPhone, iPad and Android, corporate and (where the
  customer allows) personal devices: identity, customer, assigned user, OS and version, enrollment, last
  check-in, compliance, encryption, policy state, apps where available, ownership. Matched to existing assets
  and RMM devices by stable identifiers; unmatched devices stay "unmatched", never duplicated.
- **106.3 Compliance views and alerts** *(shipped v3.17.885 — per-customer overview, device list with filters and CSV, compliance alert page; not-compliant, unencrypted, stale-device, stale-connection and expiring-credential alerts on the Phase 82 event layer, one ticket per alert by customer policy)* — non-compliant, unencrypted and stale devices per customer,
  through the Phase 82 event layer into tickets.
- **106.4 Approved device actions** *(partial — lock and retire on Microsoft Intune shipped v3.17.926: request, digest-bound second-person approval, requester step-up, typed device name for retire, sent through a separate action app registration, confirmed only when Intune's read-back lists the action; refusals make no provider call; mocked Graph only, live tenant verification pending; enrollment and assignment workflows, app deployment, lost mode, wipe and other providers planned)* — enrollment and assignment workflows, policy
  and profile assignment, app deployment, lock, lost mode, retire and wipe, only where the provider supports
  them. Wipe, retire and other destructive actions need their own permission, fresh authentication, typed
  confirmation and an audit record; no AI-initiated destructive action; the provider's own authorization
  stays separate from the Clientst0r approval.
- **106.5 Offboarding and onboarding** *(shipped v3.17.885 — ticket Device steps: leaver review and authorized retirement per assigned device, license recovery and documentation update; joiner assignment, enrollment, enrollment confirmed and documentation update; every step an approval-gated ticket checklist step, no command sent; audit 2026-12-24: the account-disable request is now the 109.3 offboarding proposal from the same ticket, and device retire or lock is a 106.4 request)* — the employee-leaver checklist gains an MDM device review,
  authorized retirement and license recovery steps, each an approved task, ending in a documentation update.
- **106.6 One device record across sources** *(shipped v3.17.885 — MDM facts with source, last sync and currency in the Device Workspace and on the MDM device page with the matched asset and RMM device; unified device report with CSV; verified per-customer device counts deduplicated across providers for 92.7; Rem0te devices appear through the existing RMM records)* — asset, RMM (including Linux and macOS devices from
  Rem0te, shown at the level Rem0te actually supports) and MDM facts on one device page, each with its source
  and age; unified device reporting; device counts available to 92.7.

Depends on: Phase 82 (events), 64 (roles), 74.9's matching approach, 92 (billing). Security: least privilege per
provider, customer isolation, step-up for destructive actions, never send device or user secrets to AI.
Acceptance: inventory from a sandbox tenant of each provider built, with a test that a wipe without step-up and
the wipe permission is refused at the API.

</details>

---

<a id="phase-107"></a>

## Phase 107 — Documentation search, attachments, sharing and asset history **(L · P3 · documentation)** [in progress]
<!-- phase: ws=C stage=4 state=partial view=next deps="16, 53" next="107.4 retire duplicate graphs; 107.5-107.7 follow-ups" -->
**Status:** 🟡 Partial · **Priority:** P3 · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation · **Depends on:** 16, 53  
**Next:** 107.4 retire duplicate graphs; 107.5-107.7 follow-ups

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **107.1 Ranked full-text search** for documents, assets and the knowledge base *(shipped v3.17.926 — audit
  2026-12-24: delivered earlier under 113.26 (full-text matching with word-by-word, alias and snippet support) and
  113.30 (bm25 relevance on SQLite, InnoDB full-text on MariaDB/MySQL); the record said "planned" only because the phase
  was never reconciled)*.
- **107.2 Document attachments and expiring share links** *(shipped v3.17.926 — document attachments panel on the
  document page (upload, list, download through `files:serve_attachment`, remove; same size, type, content and
  private-storage rules as every attachment, `files_*` permissions on the document, audited). Share links: one
  document or one earlier version, expiry from 1 hour to 90 days, optional password (hashed; ten wrong passwords lock
  the link), optional view limit, view count, revoke at any time; only the SHA-256 of the 256-bit token is stored; the
  public page `/shared/d/<token>/` is read-only, rate limited per address and per link, never cached or indexed, shows
  internal-only blocks removed, credential-shaped text hidden and links into the vault reduced to text, never
  attachments; create, revoke and every view or failed password is audited; unknown, expired, revoked, used-up and
  unpublished links answer alike; `docs/share.py`, `docs/share_views.py`, `docs/views/sharing.py`)* — share links
  scoped, logged and revocable. Open: share links for global knowledge-base articles and uploaded files are not
  offered (planned 107.5).
- **107.3 Per-asset field history and bulk asset editing** *(shipped v3.17.926 — `assets.AssetChange` written from the
  asset save signal so web edits, bulk edits, API, imports and sync are all covered (field, old and new value, who,
  source, batch); history page per asset, compare an earlier moment with today, compare two assets of the same
  customer; staff bulk edit of up to 200 selected assets of the selected customer for eleven plain fields, with a
  preview of every change before it is applied, per-asset permission check, per-asset save and audit entry;
  secret-looking custom fields are never stored; `assets/history.py`, `assets/bulk.py`,
  `assets/views/history_pages.py`)*. Open: tag changes are not in the history (planned 107.6); saves from the REST
  API record the change as "system" until the API sets the actor (planned 107.7).
- **107.4 Retire duplicate graphs** *(planned)* — one relationship view instead of the asset map, topology and
  connectivity diagrams.
- **107.5 Share links for global knowledge-base articles and uploaded files** *(planned)* — needs a rule for which
  articles are public-safe and a file download path that does not use the private media route.
- **107.6 Tag and relationship changes in asset history** *(planned)*.
- **107.7 Attribute REST API and mobile asset edits in asset history** *(planned)* — set the acting user on the asset
  before saving so these show a person rather than "system".

Reuses Phase 16 relationships, Phase 53 readiness and the vault's permission model.

</details>

---

<a id="phase-108"></a>

## Phase 108 — Discovery scope approval and suggested-device staging **(M · P3 · network)** [planned]
<!-- phase: ws=C stage=4 view=later deps="32, 33" next="108.1 approved scan ranges" blocker="108.4 SNMP/LLDP/CDP collection" unblock="Owner decision (previously declined)" -->
**Status:** ⬜ Planned · **Priority:** P3 · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation · **Depends on:** 32, 33  
**Next:** 108.1 approved scan ranges  
**Blocked:** 108.4 SNMP/LLDP/CDP collection — *unblocks when:* Owner decision (previously declined)

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **108.1 Administrator-approved scan ranges** a collector cannot exceed, scheduled runs for approved ranges and
  rate limits *(planned)*.
- **108.2 Suggested / unverified state** for discovered devices and inferred links, never overwriting approved
  documentation *(partial — inferred links and port entries are proposals until approved, shipped v3.17.926; discovered
  devices from Phase 32 imports are not yet staged this way)*.
- **108.3 Honour `classify_enabled`** in the collector *(planned)*.
- **108.4 SNMP, LLDP/CDP, MAC and ARP tables, switch-port association and SNMP-based network monitoring**
  *(dropped — owner decision 2026-12-24: no native collector; replaced by 108.5 supplied data)*.
- **108.5 Topology from supplied data**: CSV/JSON upload and an API endpoint (`topology` key scope) stage neighbour
  and switch-port rows in a review queue; a technician approves with preview; devices match by asset id, serial or
  MAC and name-only matches are flagged; move history on the asset and topology pages; per-install module switch
  (Settings → Integrations → Network topology data, off by default); source and as-of time on every record
  *(shipped v3.17.926 — upload, API, review queue, strong-key matching, move history, module switch; see
  `docs/NETWORK_TOPOLOGY_DATA.md`)*.
- **108.6 Map neighbour and port data from integrations** that already sync it *(planned — no current integration
  syncs neighbour or switch-port tables; it will reuse the same review queue)*.

</details>

---

<a id="phase-109"></a>

## Phase 109 — Microsoft 365 administration **(L · P3 · cloud)** [in progress]
<!-- phase: ws=D stage=6 view=later deps="64, 82" next="Live verification of 109.1 to 109.3 against an authorized test tenant; 109.5 scheduled refresh and approved baseline" -->
**Status:** 🔵 In progress · **Priority:** P3 · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 64, 82  
**Next:** Live verification of 109.1 to 109.3 against an authorized test tenant; 109.5 scheduled refresh and approved baseline

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

*Test coverage 2026-12-26:* Graph and Intune mocks now distinguish the exact login and Graph HTTPS origins.
Defender polling tests also reject lookalike hosts. All checks use synthetic responses.

*Audit 2026-12-24:* the earlier summary "Today: read-only tenant inventory with manual sync" was inaccurate. The
Microsoft 365 connection's app registration also sends and replies to mail for the helpdesk mailbox (Mail.Send) and
marks polled messages read, and the separate Documents capability (per-user delegated consent) creates, uploads and
exports files. Tenant inventory reads remain GET-only. Tenant administration (109.3) never uses that connection: it
writes only through a separate administrative app registration, after an approved proposal. Nothing in this phase
has been verified against a live tenant: every test mocks Microsoft Graph (live tenant verification pending: needs
an authorized test tenant).

- **109.1 Structured tenant models** replacing the single cached JSON row, with history *(shipped v3.17.926 — tenant users (incl. guests, enabled state, last sign-in where available), groups and direct memberships, snapshots with per-section availability and a change log of added, removed and changed fields; a refused permission reads "not available (permission X missing)" and keeps the last good data; licences linked through the licensing records; every row customer-scoped; platform-owned connections refused; mocked Graph only)*.
- **109.2 Users, licenses, guests, dormant and disabled accounts, MFA registration, security defaults,
  conditional-access visibility, service health and baseline drift** *(shipped v3.17.926 — per-customer tenant page: users and guests, dormant (setting per connection) and disabled accounts, licence utilisation from licensing, group membership, MFA registration, Conditional Access, security defaults and Secure Score with drift against the previous read, open service-health incidents, change log; each section shows its last good read and stale data is labelled; drift is against the previous read, an approved baseline is 109.5; mocked Graph only)*.
- **109.3 Prepared new-user provisioning from a ticket** — user, licenses, groups, mailbox, onboarding tasks;
  approval before anything is written to the tenant; least-privilege delegated access *(shipped v3.17.926 — onboarding and offboarding proposals from the new_employee and offboard request tickets: preview, digest-bound second-person approval (RMM approvals, action identity.administer), requester step-up, execution through a separate administrative app registration with application permissions (not delegated) configured apart from the read connection; idempotent create (lookup by UPN and immutable id, no adoption of users Clientst0r did not create), assignLicense add and remove sets, group membership, mailbox provisioning read-back, block sign-in, session revocation, licence and group removal, mailbox and Intune notes, device lock or retire requests (106.4); each step confirmed by read-back, partial runs resumable within 24 hours, temporary password stored in the customer's vault, ticket timeline notes; mocked Graph only)*.
- **109.4 Google Workspace inventory** where practical *(planned)*. Read-only base for the Google Workspace
  administration of [Phase 155](#phase-155).
- **109.5 Scheduled tenant inventory refresh and drift against an approved baseline** — a pinned, approved
  snapshot to compare against, and an opt-in scheduled read with the existing bounded refresh rules *(planned)*.
- **109.6 Two-administrator approval to turn on tenant administration** — enabling administrative access or
  replacing its app registration as a protected change, instead of one administrator with step-up *(planned)*.

</details>

---

<a id="phase-110"></a>

## Phase 110 — Service-delivery reporting and one set of definitions **(L · P3 · reporting)** [in progress]
<!-- phase: ws=H stage=5 view=later deps="3, 75, 102" next="110.1 one calculation layer" -->
**Status:** 🔵 In progress · **Priority:** P3 · **Workstream:** H. Reporting, Analytics & Optional AI · **Area:** Reporting · **Depends on:** 3, 75, 102  
**Next:** 110.1 one calculation layer

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **110.1 One calculation layer** — executive providers become the only source for revenue, MRR, margin and
  utilization; the duplicate KPI, scorecard, wallboard and health-score pages are retired *(planned)*.
- **110.2 Service delivery** — tickets per customer, device and technician, first response, resolution, reopens,
  escalations, repeat issues, satisfaction, common problems, automation impact *(planned)*.
- **110.3 Sales** — pipeline, win rate, sales cycle, renewals and churn *(planned)*.
- **110.4 Every dashboard figure traceable to its records** *(shipped v3.17.890 — one definition per KPI tile
  (core/kpi_registry.py) for the customer dashboard and the Global View: what is counted, which dates and times
  decide and which customers are in scope, shown in an information popover on the tile; the number opens the exact
  records (the ticket list where a test proves it lists exactly them, otherwise the figure's records page); the
  tile, the records page and its CSV are read from the same query, checked for every tile on seeded data with
  scope applied. The Documents and Passwords tiles now count by the document list's and vault's own rules)* — every
  figure explains itself and opens the records it counts.
- **110.5 Exports that agree with the screen** *(shipped v3.17.890 — CSV export of every dashboard figure's
  records and of every Business Overview card's records (all rows, from the same collected rows as the card and
  its list), spreadsheet-formula safe; staff need the report export permission, as for every report export)* — the total on screen, the list and the export never disagree.
- **110.6 Reliable scheduled reports** *(shipped v3.17.890 — each schedule records its last result (delivered,
  generation failed, e-mail not delivered, not run because access changed, paused) with the reason and the last
  successful delivery; a failed run leaves a failed report record and is retried with a growing delay (15 minutes,
  doubling, at most daily) instead of silently every tick; failing schedules are listed at the top of Scheduled
  Reports with a "retry on the next run" button)* — scheduled reports either arrive or say why not.
- **110.7 Report pages on the same definitions** — the remaining report pages under Reports (ticket aging, SLA
  trends, operational metrics, profitability tables) read their figures from the metric definitions and offer
  the same records-and-CSV drill-down *(planned)*.
- **110.8 Definitions page** — one page listing every figure's definition, for owners and auditors *(planned)*.
- **110.9 Real e-mail delivery check for scheduled reports** — confirm delivery and retry against a real mail
  server and a real report volume *(planned — verify)*.

</details>

---

<a id="phase-111"></a>

## Phase 111 — Identity lifecycle and access reviews **(L · P1 · security)** [complete]
<!-- phase: ws=F stage=1 deps="57, 64, 80" note="111.1 passkeys await a real browser and authenticator (readiness gap); 111.5 live OIDC sign-in verified 2026-12-09" -->
**Status:** ✅ Complete · **Priority:** P1 · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** 57, 64, 80  
**Note:** 111.1 passkeys await a real browser and authenticator (readiness gap); 111.5 live OIDC sign-in verified 2026-12-09

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 111](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-111).

---

<a id="phase-112"></a>

## Phase 112 — Complete user documentation with annotated screenshots **(L · P1 · docs)** [shipped — v3.17.798]
<!-- phase: ws=I area=documentation stage=7 deps=67 -->
**Status:** ✅ Complete · **Priority:** P1 · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Documentation · **Depends on:** 67

Full description, sub-items and release history: [ROADMAP_HISTORY.md — Phase 112](https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP_HISTORY.md#phase-112).

---

<a id="phase-113"></a>

## Phase 113 — One consistent interface, shared design system and standalone guarantees **(L · P1 · usability)** [in progress]
<!-- phase: ws=I area=usability stage=7 view=now order=4 deps=67 next="113.10 customer deep links once contract proposals CX-1–CX-3 are agreed" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability · **Depends on:** 67  
**Next:** 113.10 customer deep links once contract proposals CX-1–CX-3 are agreed


Builds on Phase 67 (navigation, settings center, palette, dashboard, workspaces — shipped) rather than replacing it.
Plan and acceptance criteria: [docs/ux/UX_ROADMAP.md](ux/UX_ROADMAP.md),
[docs/ux/UX_ACCEPTANCE_CRITERIA.md](ux/UX_ACCEPTANCE_CRITERIA.md). Clientst0r stays complete on its own: every
increment is tested with no peer application and no RMM configured. Hiding a link stays presentation only.

<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

- **113.1 Audit and baselines** *(shipped v3.17.779)* — page audit in light and dark at six widths
  ([UX_AUDIT](ux/UX_AUDIT.md), [COMPONENT_INVENTORY](ux/COMPONENT_INVENTORY.md)); workflow click counts and timings plus
  per-page server time and query counts with re-runnable scripts ([WORKFLOW_BENCHMARKS](ux/WORKFLOW_BENCHMARKS.md)).
- **113.2 Shared design specification v1.0.0** *(shipped v3.17.779)* — semantic tokens for light and dark with WCAG 2.2 AA
  contrast checked by a test, type, spacing, density, breakpoints, icon map and component specs
  ([SHARED_DESIGN_SYSTEM](ux/SHARED_DESIGN_SYSTEM.md), [design-tokens.json](ux/design-tokens.json)); a development-time
  specification other applications adopt independently, never a runtime dependency.
- **113.3 Standalone requirements and cross-application contract** *(shipped v3.17.779)* — permanent standalone rules,
  gap table and test-matrix coverage ([STANDALONE_REQUIREMENTS](ux/STANDALONE_REQUIREMENTS.md)); application switcher,
  customer context and deep-link contract with proposals needing peer agreement marked as such
  ([CROSS_APP_UX_CONTRACT](ux/CROSS_APP_UX_CONTRACT.md), [REM0TE_HANDOFF](ux/REM0TE_HANDOFF.md)). Fixed on the way: the
  ticket page no longer calls the RMM peer while rendering; RMM alert panels say "No RMM is connected" instead of
  showing healthy.
- **113.4 Urgent accessibility fixes** *(shipped v3.17.789 — 418 label and name findings on 93 other pages listed in docs/ux/UX_AUDIT.md for later increments)* — styled error messages, readable skip link and current-page marker,
  focus ring and top-bar contrast, names for unlabelled fields and icon buttons, 404/500 pages inside the shell.
- **113.5 Design tokens in CSS** *(shipped v3.17.793 — CDN libraries and Inter v3.17.791; token stylesheet, theme mapping and System theme v3.17.793. Existing styles start reading the tokens as pages are touched; the portal's own colours are not mapped yet)* — one generated token stylesheet, existing themes mapped onto it, a
  system-following theme, self-hosted Inter, every CDN script and font bundled.
- **113.6 Standalone hardening** *(shipped v3.17.783; audit 2026-12-03: the two GitHub update checks that ran while a page loaded were removed in v3.17.804 — the smoke test no longer exempts any page, v3.17.845)* — no-network smoke test over every page, peer-unreachable fixture, RMM-only
  navigation, widgets and tabs hidden when no RMM is connected, timeout lint, safe removal of an RMM connection,
  restore-without-peer test.
- **113.7 Page performance** *(shipped v3.17.888 — audit 2026-11-30: Ctrl+K and ticket detail targets not met; shipped v3.17.788 — Ctrl+K fully opened is 25 queries against a target of 10; ticket detail time target not met under load; concurrent and MariaDB runs to follow; worker warm-up shipped v3.17.828 — each worker builds the URL tables at start and compiles every template in the background, so the first page it serves after an update's reload no longer takes 1–5 s; the sidebar and page frame still cost ~100 ms of every page)* *(shipped v3.17.885 — query targets met v3.17.885: Ctrl+K fully opened 9 queries (superuser) / 10 (technician), was 18/23 on the budget fixture; ticket detail 92/94, was 104/109; the page frame reads 3–7 fewer queries per page; budgets tightened in core/tests/test_page_budgets.py; the 400 ms ticket detail time target is still not met — 0.6–0.9 s on a loaded host, about a third SQL compilation and a third template rendering; not yet timed under concurrent load or on MariaDB; v3.17.888: owner accepted the 400 ms target and the 30-second kept access-group grants (2026-12-09); the ticket page now meets it warm on the budget fixture — median 298–357 ms (superuser) and 303–338 ms (technician) over 15 requests, two runs — with an opt-in timing test `core/tests/test_page_timing.py` (`CLIENTST0R_PAGE_TIMING=1`); concurrent-load and MariaDB timing still open)* — ticket detail, dispatch board, My Work, client workspace and palette within
  query budgets; synthetic 10/100, 60/1,200 and 200/5,000 datasets.
- **113.8 Shell and page headers** *(shipped v3.17.790 — page header used on 27 main pages; the rest move to it as they are touched; the guide screenshots it changed were retaken v3.17.799)* — one page-header component, section tabs only when the sidebar is collapsed
  or on phones, "Service Desk" and "Customer" used consistently, less space above content.
- **113.9 Technician speed** *(shipped v3.17.785 — "Ready to invoice" is a dashboard figure users add under Customize; the built-in layouts are full)* — timer in the first screen without a page reload, invoice draft in three clicks
  with its confirmation kept, workspace presets (presentation only, never extra permissions).
- **113.10 Optional application switcher** *(shipped v3.17.784 — switcher with stored status, verified home links and per-customer greying; customer deep links are 113.13)* — shown only when a peer is paired and the user may open it;
  depends on the contract proposals agreed with the peer.
- **113.13 Customer deep links in the switcher** *(planned — conditional on contract proposals CX-1–CX-3, sent to the Rem0te session 2026-11-25)* — open the same customer in the peer app from the switcher, only for customers both apps verifiably share.
- **113.11 Later** *(shipped v3.17.885 — search ranking (exact, starts-with, word start, contains) in the Ctrl+K palette and search page, saved searches in the saved-views bar, bulk-action previews (security alert decide, timesheet approve/reject, documentation Make global), six training paths with per-user progress (the KB bulk-audience action has no preview yet); role dashboards, migration previews and the security overview already existed; setup assistant shipped v3.17.786 as Phase 96.2–96.4; interface components page shipped v3.17.787)* — component showcase, role dashboards, customer onboarding and setup wizard, migration
  previews, search ranking and saved searches, bulk-action previews, security-center views, training paths.
- **113.12 Button contrast in every theme** *(shipped v3.17.834 — found by the dispatch acceptance pass 2026-12-01; themes whose primary colour can't carry a white label set their own button fill and label (`--btn-primary-*`: dark labels in Dracula, Gruvbox and Sunset, deeper fills in Monokai, Nord and Solarized); secondary outline buttons use the theme's secondary text colour; core/tests/test_theme_contrast.py checks every theme; acceptance pass re-run 2026-12-02 with no contrast failures; link-style buttons use the theme's readable link colour v3.17.859, found on the onboarding "Reopen this step" button in Dracula)* — secondary
  outline buttons fall under 4.5:1 in Dark (3.39), Dracula (3.04), Monokai (3.17), Nord, Gruvbox, Solarized, Ocean,
  Purple and Sunset (4.07–4.49), and the solid primary button's white text in Dracula (2.41), Gruvbox (2.48), Sunset
  (2.57), Solarized (3.68), Monokai (3.79) and Nord (4.03). These are the themes' own button colours, used on every
  page; each theme's button colours to meet WCAG 2.2 AA, with a test over every theme like the link test.
- **113.14 One configuration screen per integration** *(shipped v3.17.889 — owner request 2026-12-09; accounting, distributors, warranty, PSA, RMM, device management, backup monitoring, payments, security vendors and Office editors; audit in [CONFIGURATION_SCREENS_AUDIT](plans/integrations/CONFIGURATION_SCREENS_AUDIT.md))* —
  every integration category page shows one tile per provider with its connections, and Add opens that provider's
  own screen (`<category>/<provider>/new/`); editing opens the same screen. Each screen shows only the provider's
  fields, its sign-in method, where its keys are, setup steps, redirect or webhook URL and documentation link.
  The provider is fixed by the URL or the stored connection; fields not on the screen keep their stored values;
  secrets stay write-only; every permission, ownership, audit and protected-change check is unchanged; the old
  create addresses open the provider tiles. Shared framework: `integrations/provider_screens.py`.
- **113.15 Provider screens for the one-provider settings pages** *(shipped v3.17.892 — found by the 113.14 audit
  2026-12-09; Sales Tax (`/tax/settings/providers/<provider>/`), SMS (`/core/settings/sms/providers/<provider>/`) and AI
  & LLM (`/core/settings/ai/providers/<provider>/`) now show one tile per provider and open its own screen; storage
  and field names unchanged; not yet exercised against real provider accounts)* —
  tax (Avalara, TaxJar), SMS (Twilio, Plivo, Vonage, Telnyx) and the legacy AI settings page still show every
  provider's inputs on one page; give each provider its own section or screen with only its fields and help (Telnyx
  has no account SID). Each screen shows only its provider's fields, labels, help and setup steps (Telnyx: API key
  and number, no account SID); saving one provider never changes another's values (tax: each provider's own
  connection; AI: only the screen's .env keys, also fixing the old full-form save that reset unsubmitted models;
  SMS: fields the provider does not use keep their stored values, and switching providers needs a new token);
  required fields and E.164 numbers are checked on the server; secrets stay write-only; permissions unchanged
  (superuser for SMS and AI, `manage_tax_settings` for tax); the old full-form POSTs still work.
- **113.16 Needs attention on the dashboard** *(shipped v3.17.889 — owner request 2026-12-09, Batch 2. The first panel on the
  Global View and on a selected customer's dashboard: one row per ticket that needs someone to act (SLA breached or
  at risk, held replies and approvals the viewer can decide, escalations, customer replies, first response,
  unassigned, critical/high priority with or without an SLA, the viewer's due reminders), its primary reason and the
  others as indicators, a deterministic order, terminal tickets out and paused SLA clocks respected (psa/attention.py).
  Technicians see Mine; dispatchers and managers choose Team or All permitted clients. Every action count, "View all"
  and the Due today, SLA, unassigned, escalated and open figures open the ticket list filtered to exactly their tickets
  (new `?attention=`, `?ascope=` and `?due=today` filters; Due today used to open every open ticket). Saved layouts
  keep their arrangement and get the panel first. Keyboard navigation and a ticket preview that keeps the scope,
  selection and scroll. Verified in headless Chromium at 1366×768 and 390 px (scripts/ux/attention_acceptance.py);
  "overdue customer/vendor follow-ups" are the viewer's due ticket reminders — there is no vendor follow-up date yet)*
  — a ranked list of the actual tickets that need attention, ahead of the counts.
- **113.17 Vendor follow-up date on tickets** *(planned — found 2026-12-10 building 113.16; conditional on an owner decision)* — a
  "follow up with vendor by" date on a ticket waiting on a vendor, so overdue vendor follow-ups appear in Needs attention
  as their own reason instead of relying on a personal reminder.
- **113.36 README and product presentation standard** *(shipped with the README overhaul 2026-12-10, branch
  dev/readme-overhaul; the release version is added when it is released)* — the README reorganized around the
  product's differentiators, with the generated status graphic and per-area table kept; a sourced comparison page with review dates; Service Intelligence and Customer 360 gallery
  sections captured from the demo instance (AI output as a labelled demo fixture, `scripts/demo/seed_ai_fixture.py`);
  feature demonstrations recorded with `scripts/capture_walkthrough.py --script`; a reusable presentation standard
  for the related products (`docs/ux/README_DESIGN_GUIDE.md`). Verified by `core.tests.test_doc_integrity`,
  `scripts/docs_check.py` and renders of the README in light and dark mode at desktop and 390 px width.
- **113.18 One set of ticket filters everywhere** *(shipped v3.17.890 — Batch 3, service desk)* — customer, site, team,
  access group, owner, status, priority and SLA state (breached, at risk, due today, on track, paused, no SLA) mean the
  same on the ticket list, in saved and shared queues and on the dispatch console (psa/ticket_filters.py). The console's
  SLA filter used its own four-hour "at risk" window and a separate "breached" rule; it now reads the list's states,
  and older "no due date" bookmarks still work. Values may repeat; the list links to the console with the same
  filters and back. Filters only narrow the viewer's own ticket scope. The console's "SLA at risk" queue tab uses the
  same two-hour at-risk state as the list (owner decision 2026-12-10: one definition, no separate horizon).
- **113.19 Shared saved queues** *(shipped v3.17.890 — Batch 3)* — a saved ticket view can be shared with every
  technician or one access group by people who may assign tickets at every customer; others see it next to their own
  views and on a new Queues page with counts. A shared queue shares filters only: each viewer's rows and counts come
  from their own customer scope and row rules, so it never shows a ticket they could not otherwise open. Sharing,
  unsharing and deleting are audited.
- **113.20 Split workspace on the ticket list** *(shipped v3.17.890 — Batch 3)* — list on the left, the selected
  ticket on the right (facts, latest messages, reply, time entry, status / priority / owner); j/k or arrows move, o
  opens the full ticket, r replies, t logs time, Esc returns to the list. The filters, the list's scroll position and
  the selected ticket (in the address) are kept while moving between tickets and on reload. Below 992 px the list
  works as before and a row opens the full ticket page.
- **113.21 Reply and time-entry drafts survive switching tickets** *(shipped v3.17.890 — Batch 3)* — the reply is
  the ticket page's existing server-side draft, autosaved from the split view too and mirrored in the browser; the
  time entry (split view and ticket page) is kept in the browser per user and ticket until the server confirms it was
  logged. Browser storage failures fall back to the server draft (reply) or the plain form (time).
- **113.22 Changed-meanwhile check before a reply or change is applied** *(shipped v3.17.890 — Batch 3)* — forms
  carry when the ticket was shown; when someone else replied, noted, or changed status, owner or priority since, the
  server holds the submit, keeps the draft and lists who changed what and when; the technician chooses send anyway,
  review the ticket, or keep editing. Enforced on the server for replies and quick changes; clients that send no
  marker are not checked. The split view also warns while the reply is being written.
- **113.23 Bulk ticket actions with a preview** *(shipped v3.17.890 — Batch 3)* — assign, set status, set priority,
  close and merge-into from the ticket list (none existed before). A preview lists each selected ticket with the change
  (from → to) or why it is skipped (outside your access, no permission at that customer, already in that state,
  closed, close-out requirements, different customer); nothing changes without the confirmation, and a POST without it
  only gets the preview.
- **113.24 Per-ticket results of bulk actions** *(shipped v3.17.890 — Batch 3)* — after confirming, each ticket is
  changed through the single-ticket action (same permission checks, close-out rules, system notes and audit entries;
  the plan is worked out again at that moment) and reported as changed, skipped or failed with the reason, plus one
  audited summary.
- **113.25 Search aliases** *(shipped v3.17.890 — owner request 2026-12-10, Batch 3: reviewers of documentation tools
  reported exact-name-only search. One alias list, `core/search_aliases.py` (pw/password/credential, fw/firewall,
  dc/domain controller, ad, ap, vpn, o365, mfa and more), symmetric and checked by a test; ticket short forms `#123`,
  `T-123`, `ticket 123` and `123` list PSA-year-000123 first; customers by initials; assets by host name, IP and MAC
  address as well as name, tag and serial; an alias ranks just after an exact match)* — common abbreviations,
  synonyms, ticket number forms and customer short names in the Ctrl+K palette and on the search page.
- **113.26 Full-text matching** *(shipped v3.17.890 — every word of a query, or an alias of it, in any order and
  as a word start: document and knowledge-base bodies, ticket subjects and descriptions, asset fields. SQLite FTS5
  indexes on documents, tickets and assets kept current by triggers and re-created after every migrate
  (`core/search_fulltext.py`, `manage.py rebuild_search_index`); word-by-word indexed `icontains` on databases
  without FTS5. Exact names still rank first; matched text is shown with the words highlighted. Body-only matches are
  ordered by title, not by relevance score — see 113.30)* — words in body text, not only exact names.
- **113.27 Nested-folder search** *(shipped v3.17.890 — reviewers reported nested-folder search friction. A document
  is found by its own name, by its folder's name and by a folder path typed with slashes ("Network/Firewalls/Site A",
  or its end, with the last part optionally the document's title); results in the palette and on the search page show
  the folder path (`core/search_folders.py`); folder names of another customer are never shown or used to widen
  results)* — documents in nested folders found by name and path, with the path shown.
- **113.28 Related records in search results** *(shipped v3.17.890 — an asset lists its tickets and linked documents,
  a document the assets it describes and the tickets that cite it, a ticket its device and documentation, each with the
  customer's Customer 360 page for staff (`core/search_related.py`: Ticket.related_asset, affected devices,
  related documentation, KB links, the asset's profile document and asset↔document relationships); a fixed number of
  queries per group)* — links among tickets, assets, documents and Customer 360 in results.
- **113.29 Search permissions for results, counts and snippets** *(shipped v3.17.890 — results, per-group counts,
  snippets and related records all come from the source record's scoping (customer boundaries, role flags, access
  groups and technician client scope, customer-portal visibility); a word inside an internal-only block never matches
  or appears for a customer user; the vault gets no snippet and the palette does not search it; customer users get no
  Customer 360 links; tests prove a user without access gets neither the result, nor a count including it, nor a
  snippet or related link naming it)* — every search surface enforced against the record's own permissions.
- **113.30 Search speed and relevance at scale** *(shipped v3.17.914 — MariaDB/MySQL full-text path and production-sized timing completed the item; query-count and time test shipped v3.17.890 (the search
  page and the palette use the same number of queries for 2 or 27 matching rows per group, with ceilings,
  core/tests/test_search_fulltext.py); relevance scoring shipped v3.17.903: inside each match tier documents, knowledge
  base articles, tickets and assets are ordered by FTS5 bm25 relevance with the title, subject or name weighted ten
  times (one correlated lookup in the same query, so query counts are unchanged), and by the number of query words in
  the title on databases without FTS5 (`core.search_ranking.relevance_expression`, `core/tests/test_search_fulltext.py`
  RelevanceTests); MariaDB/MySQL: InnoDB FULLTEXT indexes (core migration 0160, MySQL vendors
  only), words matched with MATCH ... AGAINST in boolean mode (a word InnoDB does not index stays a substring match),
  relevance inside a tier from the natural-language score with the title weighted ten times, the same tiers and query
  counts as FTS5 (`core/tests/test_search_innodb.py` InnodbSearchTests, run on MariaDB); the command palette reads its
  ticket page by key (`core/tests/test_search_ticket_page.py` PaletteTicketPageTests). Timed at 1,000,000 tickets
  (docs/optimization/RESULTS.md, DATABASE.md DB-022/DB-023): MariaDB global search 62-89 s → 6.4-9.9 s, palette
  12-51 s → 3.6-5.0 s; SQLite palette 44-47 s → 1.2-2.2 s, SQLite global search 4.6 s SQL (unchanged). PostgreSQL is
  not a supported database (config/settings.py), so no tsvector path. Remaining at that size: the whole-query
  substring scan over ticket number and subject)* — keep search fast and well ordered on large installs.
- **113.31 Dashboard screenshots after Needs attention** *(shipped v3.17.890 — Batch 3)* — the administrator,
  technician and phone dashboard views of the screenshot gallery and the "What is Clientst0r" guide figure retaken
  with the Needs attention panel, captions and callouts updated in the manifests.
- **113.32 Comparison page reconciled** *(shipped v3.17.890 — Batch 3)* — COMPARISON.md states what ships: ranked
  search (match quality, not full text), loop refusal and firing limits on workflow rules, Service Intelligence with
  its OPTIONAL AI parts, Needs attention, and one configuration screen per integration provider.
- **113.33 Setup controls in context, not in daily navigation** *(shipped v3.17.903 — review 2026-12-15: the sidebar's only
  stand-alone setup entry was Alert Policies (Security & Monitoring); since v3.17.903 it is the Configure menu of the
  alerts page it governs (section `ops_alerts`: one **Alerts** sidebar entry opening RMM Alerts, or Alert Policies for
  a routing manager on an install without an RMM), its rule and maintenance pages light the same entry
  (`core/navigation.py`, `core/tests/test_navbar_grouping.py`); rule, template and policy administration elsewhere
  already sits in section Configure menus (Ticket Routing, Workflow Rules, Shift Templates, Project Templates,
  Auto-Ticket Rules, Vendor Connections) and the settings center, and a ticket shows what applies to it (115.20))* — review which
  sidebar entries are setup pages used rarely (rule, template and policy administration) and reach them from the
  screens they affect (as 115.20 does for a ticket's rules), keeping the navigation tests and tab budgets.
- **113.37 Custom menu links** *(shipped v3.17.901)* — administrators add links to the left sidebar from **Settings → General → Menu Links** (superusers;
  every change audit-logged): name, URL (an http(s) address or a page of this site starting with a single "/"; other
  schemes, "//", backslashes, whitespace and credentials refused), Font Awesome icon, who sees it (everyone signed in,
  MSP staff only, superusers only), open in a new tab (`rel="noopener noreferrer"`), order and on/off. They appear in
  a **Links** group drawn only when the user may see at least one; links on this site are also Ctrl+K palette
  destinations; the customer portal never shows them. Tested by `core/tests/test_menu_links.py`.

Acceptance: see [UX_ACCEPTANCE_CRITERIA](ux/UX_ACCEPTANCE_CRITERIA.md). Usability targets are measured, not claimed;
security steps are counted separately and never removed to save a click.

</details>

---

<a id="phase-114"></a>

## Phase 114 — Dispatch console **(L · P1 · dispatch)** [shipped — v3.17.837]
<!-- phase: ws=A area=psa stage=1 state=verify view=now order=1 deps=11 next="dispatchers using it on live data (114.1, 114.3, 114.8)" -->
**Status:** ✅ Complete — verify · **Priority:** P1 · **Workstream:** A. Core PSA & Ticketing · **Area:** PSA · **Depends on:** 11


Turns the dispatch board (`/psa/dispatch/`, Phase 11) into a full-width dispatch and scheduling console. Builds on
the shift schedules, working hours, holidays, approved leave, skills and teams of the resourcing app, the skill
ranking, the geo-aware dispatch of Phase 11 and the audit log; one new record, the technician appointment, because a
ticket's due date is not a scheduled visit and nothing recorded planned technician time before.

<details markdown="1">
<summary>Details and acceptance criteria</summary>

- **114.1 Technician appointments** *(shipped v3.17.830 — psa.TicketAppointment and psa/dispatch.py; endpoints under /psa/dispatch/appointments/)* — a ticket's scheduled time with a technician (start, end, remote or
  onsite, site, dispatch notes), separate from its due date and SLA deadline; several per ticket. Scheduling,
  moving, resizing and returning to the queue go through one service that checks permissions and the customer
  boundary on the server, the technician's eligibility, overlapping appointments, working hours, shifts, approved
  leave and holidays (conflicts need an explicit confirmation), refuses exact duplicates, detects a concurrent change
  by another dispatcher, and writes every change to the audit log. Undo replays the inverse change through the same
  checks.
- **114.2 Full-width board** *(shipped v3.17.830; on phones and tablets the toolbar wraps in rows instead of one control per line, v3.17.833)* — no maximum-width container, the whole space between the sidebar and the
  window edge, sticky technician names and date headers, calendar and queue scrolling independently, rows of bounded
  height, a full-screen mode that collapses the navigation, all themes, compact typography.
- **114.3 Calendar views and navigation** *(shipped v3.17.830 — preferences on the user profile; v3.17.833 fixes Previous / Today / Next and the Go to week links, which pointed at the page itself, and keeps Alt+←/→ from also going Back / Forward)* — Day (hours), Work Week, Week, Two Weeks, Month and Agenda;
  previous, next, today, this week, next week, previous week, date picker, custom range and refresh, stepping by
  the selected view; the visible range shown and today highlighted; each user's view, filters and display settings
  remembered.
- **114.4 Ticket queue** *(shipped v3.17.830; v3.17.838: tab counts and the summary strip cover every open ticket in scope, a tab longer than 400 shows the first 400 in its sort order with a note saying so, and the oldest tickets are no longer left out)* — replaces the "Other" column with a collapsible, resizable queue on the right:
  unassigned, assigned but unscheduled, overdue, due today, upcoming, SLA at risk and scheduled outside the visible
  range, each with a count; search, filters, sorting and dragging onto the calendar. Due dates and appointments are
  shown as different things.
- **114.5 Technician rows** *(shipped v3.17.836 — v3.17.830 except breaks; v3.17.836: a break is a gap of up to three hours between two working windows (split working hours or two shifts), drawn hatched on the Day timeline and as a note in the other views, left out of capacity, and an appointment across it is listed as a conflict; holidays and leave block the day)* — name and avatar, availability now, working hours, scheduled and remaining
  hours, ticket count, utilization, team, leave; filter, group by team, collapse, hide; non-working time, breaks,
  leave, holidays, conflicting appointments and overbooked technicians visibly distinct.
- **114.6 Ticket cards** *(shipped v3.17.830; status and priority from the quick view shipped v3.17.831 — priority moves the SLA deadlines, resolving or closing stays on the ticket page's close-out)* — compact, comfortable and detailed densities with chosen fields (number,
  subject, customer, priority, status, technician, start and end, duration, SLA deadline, remote or onsite, site);
  details on hover; a quick-view drawer with the common ticket actions; nothing truncated without a way to read it.
- **114.7 Drag-and-drop dispatching** *(shipped v3.17.830 — resizing on the Day view; in other views the duration is set in the dialog)* — assign, schedule, move between technicians and dates, change the
  start time, resize to change the duration and return to the queue, with a scheduling dialog to confirm or change
  technician, date, start, duration, remote or onsite, site and notes; the same actions from the keyboard; undo.
- **114.8 Toolbar, filters and summary strip** *(shipped v3.17.830)* — technician, team, customer, priority, status, site,
  remote or onsite, SLA, search, hide technicians without work, weekends, completed appointments, density,
  full screen and reset, the less used ones in a popover; a compact strip with unassigned, unscheduled, scheduled
  today, overdue, SLA at risk, available and overbooked technicians and scheduled capacity, which filters the board
  when clicked.
- **114.9 Dispatch recommendations** *(shipped v3.17.832 — suggestions in the queue, dialog and quick view rank by skills, availability, workload, the customer's preferred and avoided technicians (set per customer on the PSA settings page) and SLA urgency (overdue or due within 4 h; priority acts through its SLA targets); v3.17.839: travel time from a shared position to the ticket's site counts in the score while dispatch locations are on (straight-line estimate, full points at the site, none at a set number of minutes), and every factor's points are set on the Service Desk settings page (superuser, audited, defaults keep the earlier scores); v3.17.890: SLA urgency uses the same two-hour at-risk window as the ticket list and dispatch tabs, owner decision 2026-12-10)* — advisory technician suggestions from availability, workload,
  skills, customer preferences, location, priority and SLA; never assigns or reschedules by itself.
- **114.10 Concurrency and scale** *(shipped v3.17.835 — v3.17.830: only the visible range is read, a fixed number of queries whatever the number of appointments (tested), compare-and-set versions refuse stale changes; v3.17.835: a refresh redraws only the technician rows, month or agenda days and queue parts whose HTML changed, keeps scroll, focus and the queue search, outlines the changed cards and names the ticket; the server still renders the visible range's body for each refresh, and the page compares it part by part; browser check in Day, Week, Month and Agenda with scripts/ux/dispatch_acceptance.py 2026-12-02)* — only the visible range is loaded, a bounded number of queries
  whatever the number of technicians and tickets, incremental updates of what other dispatchers changed, clear
  conflict messages.
- **114.11 Documentation and acceptance** *(shipped v3.17.833 — guide and screenshots v3.17.830, brought up to date for breaks, time zones, the queue counts and suggestion weights v3.17.841 (Day view and settings figures, demo technician in another zone with a split day); acceptance pass 2026-12-01 with scripts/ux/dispatch_acceptance.py: all 13 themes at 390, 768, 1280 and 1920 px, all six views in light and dark, drag-to-schedule, Undo, quick view and keyboard; the board's own contrast fixed; the themes' button colours are tracked as 113.12)* — dispatch guide, screenshots of the Day, Week and Two Weeks
  views, acceptance checks across views, themes and screen widths.
- **114.12 Working hours in the technician's time zone on the board** *(shipped v3.17.837 — found while testing
  114.5, 2026-12-02; the board reads working hours in the technician's profile time zone like every scheduling check,
  and a row whose zone differs from the board's shows that zone with an explanation; the profile zone is set by the
  technician on their profile page)* — the board reads working hours as wall-clock times in the viewer's time zone, while the scheduling
  checks read them in the technician's profile time zone (UTC unless set). With different zones the board and the
  conflict warnings disagree by the offset; both should use the technician's time zone.

</details>

---

<a id="phase-115"></a>

## Phase 115 — Clientst0r Service Intelligence **(XL · P2 · ticketing)** [in progress]
<!-- phase: ws=A area=ticketing view=now deps="52, 56, 63, 114" next="115.16 phone-layout acceptance by field technicians" -->
**Status:** 🔵 In progress · **Priority:** P2 · **Workstream:** A. Core PSA & Ticketing · **Area:** Ticketing · **Depends on:** 52, 56, 63, 114  
**Next:** 115.16 phone-layout acceptance by field technicians


Requested 2026-12-03. *Smarter tickets. Better communication. Consistent results.* One named, integrated capability
— not a chatbot and not six separate menus — with one administration page, one icon, and its parts built into the
existing ticket, dispatch, reporting and knowledge base screens: **Communication Intelligence** (115.1–115.3),
**Resolution Intelligence** (115.5, 115.6), **Workflow Intelligence** (115.7, 115.8, 115.10, 115.12), **Field Service
Intelligence** (115.9), **Quality Intelligence** (115.11) and **Service Insights** (115.4, reporting in 115.12);
115.13–115.17 are shared. Helps technicians write clear replies, troubleshoot consistently and close tickets
completely, with a person approving everything that reaches a customer or changes a system. The checklists, process
flows, communication rules, closure requirements and templates work with AI switched off; every AI part is
**OPTIONAL AI**, gated by `psa_ai_enabled` and its own switch, with automatic AI off by default. Builds on reply
suggestions (Phase 56), AI Troubleshoot and support workflows (63.5, 63.7), ticket checklists and the unified
closeout (52.28), KB drafts (52.29), runbooks (Phase 38) and dispatch appointments (Phase 114) rather than adding
parallel engines. Full requirements, the reuse map and open decisions:
[docs/plans/service-intelligence/README.md](plans/service-intelligence/README.md).

<details markdown="1">
<summary>Details and acceptance criteria</summary>

- **115.1 Communication rules** *(shipped v3.17.847 — non-AI rules; AI-backed checks arrive with 115.2; rule pages and the reply check browser-checked 2026-12-06 v3.17.866; role rules cover access-group and membership roles at the ticket's customer, and the rule form lists one customer's contacts v3.17.868)* — rules for customer replies with an enforcement level each (off,
  informational, warn, acknowledge, correct before sending, supervisor approval), set per installation, team or
  queue, customer, contact, technician or role, category and priority; most specific wins unless an installation
  rule is mandatory. Deterministic rules (credential requests, secrets in a reply, missing next steps) need no AI;
  when an AI-backed mandatory rule cannot run the reply is held, with an audited override. A preview shows which
  rules apply to a customer, contact, technician or ticket and where each was inherited from.
- **115.2 Response review in the reply editor** **OPTIONAL AI** *(shipped v3.17.885 — "Analyze response" in the reply box: built-in checks (sensitive data, commitments and times, tone, empathy, unanswered questions, next steps, clarity, jargon by the customer's preference, spelling) with reasons, suggestions and a score, each applied or ignored; OPTIONAL AI review (findings must quote the reply), AI score and seven rewrites that may not add times, numbers, links or commitments; reviews recorded without the reply text)* — Analyze response and optional review
  before sending: possible concerns about tone, clarity, completeness, jargon, empathy, promises, sensitive data and
  next steps (never judgments of intent), a score, highlighted wording with reasons and suggestions, and rewrite
  actions (professional, simpler, more empathetic, concise, more technical, explain simply, spelling and grammar),
  each accepted or rejected individually. Never sends on its own; never invents findings, actions or times.
- **115.3 Customer and contact communication preferences** *(shipped v3.17.847; browser-checked 2026-12-06 v3.17.866)* — technical level, length and format per
  customer and contact, shown in the reply editor and used by 115.2.
- **115.4 Communication quality reporting** **OPTIONAL AI** *(shipped v3.17.885 — Service Intelligence → Communication quality: recurring concerns, scores, triggered rules and outcomes, technician and customer rows, monthly customer trends, coaching opportunities, scoped to the manager's customers and labelled coaching input; OPTIONAL AI coaching summary for one customer from its aggregated figures only)* — recurring concerns, scores, triggered
  rules, acknowledgments and overrides, customer trends and coaching opportunities; coaching input, not a basis for
  discipline on its own.
- **115.5 Troubleshooting recommendations** **OPTIONAL AI** *(shipped v3.17.847)* — causes, diagnostic
  sequence, past resolutions and KB articles with references, commands as text, risks, permissions, questions for
  the customer, missing information, escalation, complexity, rollback and verification; facts, assumptions and
  hypotheses kept visibly apart; only data the technician may see.
- **115.6 Internal AI notes** **OPTIONAL AI** *(shipped v3.17.847)* — structured internal notes on demand, on creation, on new
  information, on escalation or after a set unresolved time; labelled unverified until reviewed, never shown to
  customers, de-duplicated and rate-limited, never triggered by AI content, never executing anything.
- **115.7 Ticket checklists and workflows** *(shipped — checklists, versioned templates, copy, KB steps, dependencies, approvals and evidence v3.17.847; template recommendation by type, queue, priority, subject keywords and use on resolved tickets, subtasks on steps and templates, and checklist endpoints in the mobile API v3.17.885)* — manual checklists
  and process flows, versioned templates, copy from a ticket, build from a KB article or resolved ticket, template
  recommended by classification; steps with instructions, assignee, required or optional, times, dependencies,
  approvals, evidence, photos, pass or fail, customer acknowledgment, skip and failure reasons, rollback, and linked
  assets, KB articles and procedures (never run).
- **115.8 Branching and process-flow view** *(shipped v3.17.847; browser-checked 2026-12-06 v3.17.866; process flow on checklist templates v3.17.870)* — IF/THEN branches on step outcomes, dependencies and
  approval gates; checklist view by default, flow view on demand.
- **115.9 Onsite visit preparation** *(shipped v3.17.847)* — a checklist tied to a dispatch appointment: site, contact, access,
  tools, parts, documents, pre-visit diagnostics, photos, customer verification and follow-up; completed from a
  phone, offline with sync where practical (with 21.1).
- **115.10 Workflow generation** **OPTIONAL AI** *(shipped v3.17.885 — Propose a workflow on the checklist page: inactive until approved, disruptive steps need an approval and open questions need answers first, branches only with Process flow generation, one proposed step regenerated at a time, pending steps get a regenerated text to accept, settled steps never change)* — a proposed workflow from the ticket, environment,
  history, KB and templates; asks for missing information before disruptive steps; inactive until approved; single
  steps regenerated without touching completed ones.
- **115.11 Closure requirements and closure review** *(shipped — configurable closure requirements with audited override v3.17.847; built-in closure review (missing documentation, unanswered customer questions, KB opportunities) and OPTIONAL AI closure review on closure readiness v3.17.885)* — configurable requirements before
  close (steps, root cause, resolution, evidence, customer notified or confirmed, supervisor approval,
  documentation, testing, time entries), each without AI, with an authorized, audited override; **OPTIONAL AI**
  review of missing documentation, unanswered questions and KB opportunities.
- **115.12 Knowledge reuse and template versions** *(shipped — save as template and template versions with approval v3.17.847, draft KB article from a resolution (52.29); Service Intelligence → Knowledge reuse with template success rates, improvement, duplicate-template and recurring-issue suggestions and OPTIONAL AI KB article ideas v3.17.885)* — completed workflows to templates,
  resolutions to draft articles, improvement, duplicate and recurring-issue suggestions, success rates; template
  versions with approval, history and rollback; tickets keep their version; nothing published changes without
  approval.
- **115.13 Service Intelligence administration** *(shipped v3.17.847)* — one settings page; independent switches, automatic AI off by
  default; model from the existing AI settings; per-customer and per-contact settings, role permissions, request,
  token and cost limits, retention, audit, notifications, thresholds and customer exclusions.
- **115.14 Security, privacy and tenancy** *(shipped — redaction, untrusted-content fencing, scoping and limits v3.17.847 for 115.5 / 115.6; every later AI part (115.2, 115.4, 115.10, 115.11, 115.12) goes through one path (service_intelligence/ai_path.py) with the same switches, exclusions, per-ticket AI access, customer policy and sharing rules, redaction, fencing, limits, one customer per request and audit v3.17.885)* — AI context limited to what the requesting user may see, no
  cross-customer analysis, credentials redacted before any provider call, ticket and document content treated as
  untrusted data (prompt-injection tests), no command execution or automatic customer messages, rate limits, audit
  and retention.
- **115.15 Service Intelligence panel on the ticket** *(shipped v3.17.847; browser-checked 2026-12-06 v3.17.866)* — one collapsible panel (Response Review, Suggested Solutions,
  Checklist, Process Flow, Related Resolutions, Closure Review); AI controls only when switched on; authored,
  suggested, verified, approved, pending and completed content visibly distinct; checklist progress on the ticket
  and the dispatch board.
- **115.16 Documentation, tests and acceptance** *(shipped — automated tests v3.17.847; guide with screenshots v3.17.849; checklist API documentation and tests for every later AI part v3.17.885; browser runs at desktop and phone width (`scripts/ux/si_flow_acceptance.py`, `scripts/ux/si_acceptance.py`). Reconciled 2026-12-15: documentation and tests are complete; acceptance of the phone layout by field technicians on their own phones has not been done and needs real technicians — tracked as the readiness gap, not as unfinished development)* — guides, help, API documentation; tests with AI off,
  provider failures and limits (mandatory rules fail closed), rule inheritance, isolation and RBAC, prompt
  injection and leakage, branching and closure requirements, phone layout.
- **115.17 Service Intelligence branding and product pages** *(shipped — name, icon and single navigation entry v3.17.847; README, feature list, guide and screenshots v3.17.849; the Service Intelligence product page (Service Desk → Service Management) and contextual help on each capability in the ticket panel, reply box, checklist, closure readiness, dispatch, reports and knowledge base screens, linked to the guide v3.17.885)* — one icon and name across the ticket,
  dispatch, reporting and KB screens, contextual help on each capability, no separate top-level menus; README,
  feature list, guides, screenshots and release notes describe each component once it ships (never before).

- **115.18 Automatic closes checked against closure requirements** *(shipped v3.17.850)* — tickets closed by automation (stale-ticket auto-close, rules and integrations) are checked against the 115.11 closure requirements the way manual closes are, or are explicitly exempted with an audit entry. Every automatic close path runs `psa.closeout.automatic_close_problems` before changing anything: the customer follow-up auto-close, monitoring alert recovery ("close if sole") and Connect incident recovery. With unmet requirements the ticket stays open, the blocked close is recorded once in the audit log and as an internal note naming the requirements (the follow-up closes on a later run once they are met or overridden); with no requirements configured nothing changes. Audit 2026-12-04: workflow rules and support workflows have no close action, the email poller and portal replies only move tickets back to the technician, recurring tickets only create, a partner's terminal status on a shared ticket only leaves a note, and PSA sync mirrors external tickets into its own records, never into Clientst0r tickets, so no exemption was needed. A list of open tickets whose automatic close was blocked (Service Intelligence → Quality → Blocked automatic closes, tickets in the viewer's scope, current closure cycle) *(shipped v3.17.872)*.
- **115.19 Service Intelligence reachable from the ticket** *(shipped v3.17.890 — Batch 3)* — a row of quick links
  on the ticket's Service Intelligence card, visible without opening the panel: Analyze reply (to the reply box),
  Checklist, Process flow, Closure readiness, and — only when the AI switches and the customer allow them, **OPTIONAL
  AI** gated by `psa_ai_enabled` — AI internal note and Suggested solutions, which open the panel at that section.
- **115.20 What applies to this ticket and where it came from** *(shipped v3.17.890 — Batch 3)* — "Applies to this
  ticket", loaded after the ticket page (no extra queries on the page itself): the reply rules for the viewer's replies
  with the ones that hold a reply for supervisor approval and their source (installation, queue, category, priority,
  role, technician, customer, contact), held replies and how many the viewer can decide; each checklist template with
  its version and origin (the customer's support policy for a ticket type or queue, or added on the ticket), progress,
  branches and steps waiting for approval; each closure requirement with the scope that decided it; the SLA targets of
  the ticket's priority with their source (customer or parent-customer override, active contract, priority default).
  Edit links only for people allowed to edit that setting; works with AI off; closed by default on phones.
- **115.21 Service Intelligence holds in Needs attention** *(shipped v3.17.890 — Batch 3)* — audit 2026-12-10: held
  replies were already a Needs attention reason for people who can approve them (never the author); the gap was
  checklist steps waiting for an approval, now part of the Approval reason for people who may approve steps at that
  customer (`psa_manage_workflow_rules`), with the count equal to the list it opens.
- **115.22 Technician flow verified in a browser, desktop and phone** *(shipped v3.17.890 — Batch 3;
  `scripts/ux/si_flow_acceptance.py`)* — on a demo copy at 1280 and 390 px: reply checked, edited and held; the
  approver finds it under Needs attention and approves it; checklist evidence and an approved step; handoff summary and
  reassignment to a second technician; closeout refused until the root cause is recorded, then closed. Field
  technicians' own phone acceptance stays with 115.16.
</details>

---

<a id="phase-116"></a>

## Phase 116 — Customer 360 IT intelligence profile **(XL · P2 · documentation)** [in progress]
<!-- phase: ws=C area=documentation view=now deps="53, 74, 78, 93, 115" next="owner checks: 116.13 site sheet on a phone, 116.26 corrections queue choice, 116.30 live-model trial" -->
**Status:** 🔵 In progress · **Priority:** P2 · **Workstream:** C. Asset Management & Documentation · **Area:** Documentation · **Depends on:** 53, 74, 78, 93, 115  
**Next:** owner checks: 116.13 site sheet on a phone, 116.26 corrections queue choice, 116.30 live-model trial


Requested 2026-12-03. Expands the existing customer page into one place that explains a customer's whole IT
environment — overview and contacts, locations and facilities, infrastructure, domains and DNS, vendors, cloud and
applications, security, backup and DR, technology standards, support policies, contracts and licensing, lifecycle
roadmap, documentation completeness and health — so a technician new to the customer can work from it. Not a separate
application: new normalized records only where nothing exists today (domains, customer vendor accounts, technology
standards, support policies, cloud tenants, recovery plans, budgets, contact roles), every other section reads the
authoritative record in its own module, and critical parts reach tickets, quotes and procurement. Every record carries
verification metadata; synchronized and discovered values never overwrite verified ones. Works with no integration
configured; RMM, backup (including St0r), Microsoft 365, network and DNS sources are optional providers. AI parts are
**OPTIONAL AI**, gated by `psa_ai_enabled`. The owner's specification, the audit of what already exists (reuse map) and
the data-architecture decisions: [docs/plans/customer-360/README.md](plans/customer-360/README.md).

<details markdown="1">
<summary>Details and acceptance criteria</summary>

- **116.1 Record verification metadata** *(shipped v3.17.848)* — last updated, last verified, verified by, source (manual, imported, synced, discovered), owner, verification frequency, status (verified, pending verification, unknown, not applicable) and confidence for every Customer 360 record through one shared table; stale warnings when the frequency lapses; a Verify action with audit. Documents keep their own owner and review fields and are read through an adapter, not copied.
- **116.2 Customer 360 sections on the customer page** *(shipped v3.17.848)* — a section registry on the existing client workspace replacing its fixed tab list: Overview, Contacts, Locations, Infrastructure, Assets, Domains & DNS, Vendors, Cloud & Applications, Security, Backup & DR, Technology Standards, Procedures, Contracts & Licensing, Technology Roadmap, Documentation, Health & Risk, Activity. Existing tab URLs keep working; a section appears only when its module is enabled, the user may see it and it can hold data — no placeholder sections, no integration-only sections on standalone installs.
- **116.3 Customer overview profile** *(shipped v3.17.848)* — DBA, industry, business type, account manager, terminology glossary and employee count per customer; workstation, server and location counts computed from assets and locations (never stored twice); business-critical services from the existing service criticality; assigned technicians from the technician preferences (114.9); business hours from the Phase 93 calendar once it exists.
- **116.4 Contact roles** *(shipped v3.17.848)* — structured roles per contact (decision-maker, authorized requestor, billing, emergency, purchasing approval, security and compliance, technical, after-hours) and a preferred channel; the readiness contact-role requirement reads roles first and the job title as fallback; communication style stays with 115.3.
- **116.5 Vendor catalog and customer vendor accounts** *(shipped v3.17.848)* — the existing install-wide vendor catalog gains categories (ISP, telecom, VoIP, registrar, DNS, web, cloud, colocation, software, hardware, printers, security, alarm, access control, backup, cyber insurance, line-of-business, consultants, other IT providers); per-customer vendor accounts hold account numbers, services, primary, technical and authorized contacts, support channels, portal URLs, SLA, escalation, billing responsibility, contract dates and renewal terms, linked locations, assets and services, and vault credential references; renewal alerts through the existing expiry notifications; WAN circuits link to the ISP account.
- **116.6 Technology standards** *(shipped v3.17.848)* — per category (computers, servers, storage, firewalls, switches, access points, UPS, printers, monitors, docks, mobile, phones, cameras, access control, operating systems, productivity, virtualization, cloud, backup, endpoint security): preferred, approved alternative and prohibited manufacturers and models (linked to the hardware catalog and price book where possible), minimum specifications, standard configuration, budget guideline, warranty requirement, replacement lifecycle, approved distributors, approval requirement and exceptions with reasons; install-wide defaults a customer inherits and overrides.
- **116.7 Standards conflict warnings in quotes and procurement** *(shipped v3.17.848; quote and requisition warnings browser-checked at phone and desktop width 2026-12-06 v3.17.866)* — quote lines, requisition and purchase-order lines and ticket kit items that conflict with the customer's standards (prohibited, not approved, below minimum, missing warranty) show a warning; an authorized override records its justification in the audit log; unknown products warn and never block.
- **116.8 Domains register** *(shipped v3.17.848)* — multiple domains per customer with registrar (vendor account), registration and expiry, auto-renew, ownership, DNS host, nameservers, DNSSEC, website host, developer and maintainer, CMS and version, CDN or proxy, TLS provider, e-mail host and filtering, documented SPF, DKIM, DMARC and MTA-STS, marketing and delivery platforms, portal URLs, responsible parties, documents and credential references; links the existing website monitors and expiration records instead of copying them; expiry alerts reuse the existing expiry notifications.
- **116.9 Public DNS, RDAP and certificate discovery** *(shipped v3.17.848; live discovery against public DNS, RDAP and TLS verified 2026-12-08)* — opt-in per domain: RDAP (registrar, dates, status, nameservers, DNSSEC), public DNS (NS, MX, SPF, DMARC, MTA-STS, given DKIM selectors) and the certificate already read by the website check, stored as dated discovered observations beside — never over — verified values; bounded timeouts and retries, scheduled, never on page render; alerts for expiry, nameserver changes, missing or broken SPF or DMARC, DNSSEC failures and certificate mismatches.
- **116.10 Customer support policies** *(shipped v3.17.851)* — a versioned policy per customer: support hours (Phase 93 calendar), SLA read from the contract and customer overrides, authorized requestors (116.4), change approval, maintenance windows, onsite and remote access requirements, onboarding, offboarding, provisioning and disposal procedures (linked runbooks and documents), software install and purchasing approvals, escalation, notification requirements and technician instructions with a critical flag. Coordinated with Phase 115 rather than duplicating its rules.
- **116.11 Critical instructions on tickets** *(shipped v3.17.851)* — critical policy instructions and a requester-not-authorized notice shown when a ticket is opened or created (web, new-ticket form, mobile API), with optional recorded acknowledgment; inside the 115.15 panel once it ships; never shown to customer users.
- **116.12 Policy checklists on tickets** *(shipped v3.17.851; also when a ticket's type or queue changes v3.17.862)* — a policy maps ticket type, category or queue to a 115.7 checklist template attached automatically to matching tickets; required steps block closing through 115.11.
- **116.13 Locations and facilities** *(shipped v3.17.885 — LocationFacility per customer and location (shipping address, access, parking, hours, onsite contacts, server room, closets, demarc, wireless, emergency procedures; access codes as vault references); phone-first site sheet with directions, call buttons, WAN, racks, equipment, floor plans and existing photos shipped v3.17.848; 115.9 visit sheet reads the site sheet shipped v3.17.873; equipment and site photo uploads from the sheet shipped v3.17.876; site sheet API for the mobile app (`/api/mobile/v1/organizations/<id>/sites/<location>/`) and API keys (`/api/customer360/site-sheets/`, `/api/customer360/facilities/`) shipped v3.17.885; the mobile app reads it on a Site sheet screen opened from the customer screen (separate, unversioned mobile source) v3.17.885)* — per location: shipping address, building access, parking, onsite contacts, office hours, server room, network closet and demarc, emergency procedures, access codes only as vault references, equipment photos; a phone-friendly site sheet that 115.9 onsite preparation and the mobile app read.
- **116.14 Infrastructure by location** *(shipped v3.17.885 — per-location and customer-wide infrastructure views over existing assets, hardware, racks, subnets, IPs, VLANs, WAN, diagrams and discovery; Subnet.site link with preview-first exact-name backfill (admin action and customer page); DirectoryEnvironment, VPNConnection, DHCPScope and HAGroup records shipped v3.17.848; configuration backups in the site and customer views shipped v3.17.877; RMM and network integrations fill the records shipped v3.17.885 — RMM site → asset placement and joined AD domains → directories, UniFi networks → DHCP scopes and VPN connections, a customer's Microsoft 365 connection → Entra tenant, after each sync and with Fill from integrations, through 116.25 provenance; no integration reports HA groups, so those stay manual)* — the Infrastructure section groups the existing assets, hardware devices, racks, subnets, VLANs, IP addresses, WAN circuits, diagrams, discovery results and configuration backups by location; subnets gain a location link (backfilled only on an exact name match); new records for directory and cloud environments, remote access, VPN and SD-WAN, DHCP scopes and high-availability groups; RMM and network integrations fill what they can as optional providers.
- **116.15 Cloud services and subscriptions** *(shipped v3.17.848)* — cloud tenants per provider (tenant or organization id, admin portal, responsible administrators, reseller vendor account, authentication method, data residency, backup coverage, dependencies) linked to the existing license subscriptions and Microsoft 365 connections; renewal alerts from licensing; unused or redundant licenses only from synced consumption data, labelled with the sync time.
- **116.16 Line-of-business applications** *(shipped v3.17.848; demo application record and detail, impact and edit pages browser-checked 2026-12-06 v3.17.865)* — application detail on the existing customer services: vendor account, version, purpose, department, owner, hosting, server and database dependencies, licensing, install and configuration documents, update and compatibility requirements, backup and recovery notes, known issues, KB articles and credential references; outage impact lists dependent services, assets and users (with 88.2).
- **116.17 Security and compliance profile** *(shipped v3.17.848)* — a security control catalog and per-customer control state keeping required policy, documented configuration, observed state (dated, from optional RMM or security connectors), verified compliance and unknown apart — never compliant without verification evidence; cyber-insurance and regulatory requirements, approved exceptions with expiry and assessment history; reuses compliance frameworks and software policies.
- **116.18 Backup and DR profile** *(shipped v3.17.848)* — recovery plans per customer and per service or system (RTO, RPO, recovery order, DR locations, procedures, business continuity plan, emergency contacts) with restore-test history from backup monitoring, and a list of servers and critical systems without confirmed backup coverage. Provider health stays in Phase 74 (St0r and other providers optional).
- **116.19 Contracts, licensing and financial section** *(shipped v3.17.851)* — one section over billing contracts, contract documents, licenses, warranties and vendor contracts, plus technology budget lines (planned purchases, approved expenditures, capital items) behind a separate financial permission.
- **116.20 Technology lifecycle and roadmap** *(shipped v3.17.858 — lifecycle findings, roadmap items and conversion to a draft quote or budget line shipped v3.17.851; conversion to a ticket, project, opportunity, purchase requisition or customer approval v3.17.858; asking the customer again after a denial v3.17.859; target pages link back to the item v3.17.871)* — lifecycle findings (end of life, end of support, warranty, unsupported operating systems, age) from the existing asset fields and lifecycle report; roadmap items per customer (priority, quarter, estimate, status, source) that convert into an opportunity, quote, project, ticket, requisition or customer approval with a link back; a customer-facing roadmap through 116.26.
- **116.21 Health and risk signals from the profile** *(shipped v3.17.856 — documentation dimension and signals for domains, certificates, hardware support, vendor renewals, DNS findings, security controls, backup coverage and profile verification shipped v3.17.851; unsupported operating systems v3.17.856; current releases with their end-of-support dates and a warning band v3.17.857; Windows Server 2025 and kernel-version fix v3.17.859; Windows 11 by feature version and edition v3.17.884)* — new customer health signals and a documentation dimension: expiring domains, certificates and vendor contracts, unsupported hardware and operating systems, open security control gaps and documentation completeness; unknown is never healthy, every score drills down to its evidence.
- **116.22 Documentation completeness requirements** *(shipped v3.17.880 — requirement kinds for domains, ISP accounts, verified records, recovery plans and security review, with verification states, shipped v3.17.851; support policy kind shipped v3.17.856; scope by industry and by active agreement type shipped v3.17.879; critical requirements and missing-documentation tickets shipped v3.17.880)* — readiness requirement kinds for Customer 360 records (domain documented, ISP account, support policy, fresh verification, recovery plan), scope by industry and agreement, the states missing, unknown, not applicable, pending verification and verified, and optional tickets or notifications when critical documentation is missing or stale.
- **116.23 Profile templates and custom sections** *(shipped v3.17.885 — profile templates of every listed kind choosing the tabs (the others under More), an industry for empty profiles, readiness standards that apply to their customers and custom sections; custom sections configured without code (typed fields incl. a credential reference, conditional fields, single or repeatable records, own view and edit permissions) on a Custom tab, in the change history and webhooks; built on a Customer 360 field engine rather than the asset flexible-type engine)* — profile templates (small business, healthcare, financial, manufacturing, legal, retail, enterprise, co-managed, nonprofit, custom) choosing sections and readiness standards; custom sections and repeatable records on the existing flexible field engine with a credential-reference field type, conditional fields and section permissions, configured without code changes.
- **116.24 Customer context on the ticket** *(shipped v3.17.855; pending proposals on Customer 360 record pages v3.17.862, on vendor account and document pages v3.17.863)* — profile summary, policies, vendor support for affected assets, maintenance windows, standards, critical services, known issues and related documents on the ticket page; a propose-documentation-update action from the resolution creating a reviewed change linked both ways.
- **116.25 Sync provenance and reconciliation** *(shipped v3.17.885 — per-field provenance (source, discovered / documented / applied value, last sync, status) for RMM asset hardware fields, asset placement and the records 116.14 fills (directories incl. Entra tenants, DHCP, VPN); Sync review queue with Accept / Keep documented / Always keep / Resume, decisions mark the field verified and are audited; verified fields and records are never overwritten silently; read-only `/api/customer360/field-provenance/`; domain discovery keeps its own observed-vs-documented Accept flow (116.9))* — per synced field: source, last sync, status, manual override and conflict; a review queue where a synchronized value that differs from a verified one is proposed, never applied silently; first for RMM asset fields, then domain discovery and cloud tenants (with 108.2).
- **116.26 Customer portal exposure** *(shipped v3.17.885 — per customer and per section switches, off by default, for an "Our IT profile" portal page: inventory, contacts with confirm (verifies their roles) and corrections, purchasing preferences, roadmap without costs, security and backup summaries, contracts and warranties, a link to approvals and documentation corrections; customer submissions become documentation proposals reviewed in the Approvals queue (the 116.24 queue; owner decision 2026-12-09, v3.17.888: corrections stay there — they are customer proposals that need staff approval, while the 116.25 reconciliation queue is for conflicts between data sources); vault, notes, staff-only fields, infrastructure and financial records never exposed)* — per customer and per section switches, off by default: review inventory, verify contacts, propose purchasing preferences, review the roadmap, security and backup summaries, contracts and warranties, approve purchases and projects, submit documentation corrections into the 116.25 queue; internal notes, credentials, sensitive infrastructure and restricted financials never exposed.
- **116.27 Profile search, favourites and quick actions** *(shipped v3.17.883 — per-customer search across the Customer 360 sections (shipped v3.17.860); global palette, favourites and recent clients exist (Phase 67); per-user section visibility (More → Choose tabs) shipped v3.17.874; collapsible sections (fold any card, remembered in the browser) shipped v3.17.878; Customer 360 quick actions (call, site sheet, support policy) shipped v3.17.881; Customer 360 record pages in Favorites and Recent shipped v3.17.882; inline editing of the simple profile fields shipped v3.17.883; phone layout verified 2026-12-08 at 390 px on the customer page and every Customer 360 tab)* — search within one customer across every section (permission-aware, never vault secrets), collapsible sections, per-user section visibility, favourites and recent records, quick actions, inline editing of simple fields, phone layout.
- **116.28 Import, export, bulk edit, API and webhooks** *(shipped v3.17.887 — read-only REST endpoints for the Customer 360 records under `/api/customer360/` (profiles, contact roles, domains, host names, hosting, vendor accounts, cloud services, applications, phone systems/numbers/trunks, physical security systems with doors and cameras, backup and DR plans, security controls, roadmap items; existing API keys and customer filter, MSP staff only, section read permissions, vault references never secrets) (shipped v3.17.860); per-customer JSON export with the same permissions, audited (shipped v3.17.875); CSV import with column mapping, form validation, duplicate detection, preview and rollback, bulk edit (set a field, archive, restore, soft delete), write endpoints (create, update, archive, soft delete; stricter than reads) for domains, host names, hosting, vendor accounts, cloud services, applications, phone systems, numbers and trunks, roadmap items and contact roles, and customer360.record.* webhook events for every Customer 360 record shipped v3.17.885; standards import (customer technology standards per category and their product lists, a new customer standard starting as a copy of the install default) and write endpoints, import and bulk edit for the profile, security controls, backup and DR plans and the physical security records (access control systems, doors, video systems, cameras, alarm systems), with changes to verified critical records filed as change requests for approval (202) instead of applied, shipped v3.17.887)* — spreadsheet import for contact roles, vendors, domains, standards, locations and applications through the import staging (mapping, duplicate detection, validation, preview, rollback); authorized export and bulk edit; REST endpoints with scoped keys and customer filters; webhook events for the new records.
- **116.29 Change history, soft delete and approvals** *(shipped v3.17.885 — before and after history (fields and links, person, source) on every Customer 360 record from model signals; snapshots of deleted records with restore by the record's edit permission; per-customer change rules, off by default: approval for changes to verified critical records through requested changes in the existing Approvals queue (approving applies them), and field protection for the financial and security sections)* — before and after history on every Customer 360 record, soft delete with authorized restore, optional approval for changes to verified critical records (existing approvals), field-level protection for financial and security sections.
- **116.30 Customer intelligence** **OPTIONAL AI** *(shipped v3.17.885 — non-AI facts page per kind (summary, onsite, gaps, lifecycle, QBR, resolved tickets); AI suggestions and questions behind `psa_ai_enabled` + its own switch + the AI capability, through the customer's AI policy/profile/budget, sanitized and enveloped input, no vault content, output filter, kept as suggestions for review and audited)* — off unless `psa_ai_enabled` and its own switch are on: environment summaries, onsite preparation, missing or conflicting documentation, lifecycle and product suggestions from the standards, QBR preparation, documentation updates from resolved tickets and questions answered from authorized data only; every output is a suggestion for human review; never changes verified records, approves purchases or runs actions; vault content never sent.
- **116.31 Documentation, tests and acceptance** *(shipped v3.17.887 — user guide with screenshots (docs/CUSTOMER_360.md) and per-area tests shipped with the increments; scripted browser acceptance pass `scripts/ux/c360_acceptance.py` (2026-12-06): every Customer 360 tab and the list, detail and form pages of every record type at 390 and 1280 px in a light and a dark theme, the customer page in all 13 themes, and search, create/archive, Verify, ticket policy and Customer context flows; its findings fixed (muted text, badges and warning alerts below 4.5:1 in the other themes; ticket page controls cut off at phone width); API documentation (`user-guide/api.md`, all `/api/customer360/` routes incl. site sheets and provenance), a tenant-isolation matrix over every Customer 360 page (GET and POST) and API endpoint, sync and reconciliation tests, AI prompt-injection and leakage tests, an automated standalone pass with no integration configured and the browser pass over the new Sync review and Customer intelligence pages (2026-12-08, 573 checks) shipped v3.17.885; the browser pass now also covers the standards conflict warnings on the quote and requisition (116.7) and the customer switcher for a scoped technician (116.33), and the Custom tab with seeded data (its Delete button's dark-theme contrast fixed), 616 page checks and 16 flows on 2026-12-09, none failed, shipped v3.17.887)* — user and API documentation, guides with screenshots and release notes per increment; permission and tenant-isolation tests for every section, sync and reconciliation tests, prompt-injection and leakage tests for 116.30, phone layout and accessibility checks, and a standalone acceptance pass with no integration configured.

- **116.32 Location page lists the location's assets** *(shipped v3.17.850)* — the existing location detail page filters assets by a location field assets do not have, so it always shows none; read them the way the 116.13 site sheet does (hardware placed at the site, rack-mounted devices, asset ↔ location relationships).
- **116.33 Customer switcher limited to customers in scope** *(shipped v3.17.850; browser-checked 2026-12-06 v3.17.866)* — the customer switcher lists customers outside a technician's client scope (opening them is refused); list only customers the user may open.
- **116.34 Customer SLA overrides on ticket due dates** *(shipped v3.17.852; per-target inheritance v3.17.857)* — customer SLA overrides (inherited from a parent customer) are recorded and shown on the support policy page, but ticket due dates use only the priority defaults and the contract matrix; apply the overrides when due dates are computed.
- **116.35 Approvals limited to the technician's customers** *(shipped v3.17.855)* — with no customer selected, the Approvals page, My Work and the notification count listed approvals of every customer to technicians limited to selected customers, and such a technician with write access could decide them; they now follow the customer switcher's rule (client scope plus access-group customers).
- **116.36 Edit customer SLA overrides outside onboarding** *(shipped v3.17.856)* — customer SLA overrides could only be set in the onboarding wizard, whose fields showed the priority defaults even where a contract or parent customer applied; an SLA overrides page per customer (owner with customer-settings permission, audited before and after) shows for each blank field the value it inherits and where from, linked from the customer edit form and the support policy section; the onboarding step shows the inherited values too.
- **116.37 Hostnames (FQDNs) and hosting services** *(shipped v3.17.858; display polish v3.17.860; hosting renewal e-mails, expiration records and health signal v3.17.861; daily DNS check of host names under opted-in domains v3.17.864; hosting service guide figure v3.17.865)* — per customer, every hostname in use (public and internal: website, mail, remote access, portals, SSO, applications) with what it points to and what serves it (asset, hosting service, cloud tenant or application), certificate and owner, linked to its registered domain and website monitor; hosting services (shared, managed, VPS, dedicated, colocation, platform) with provider account, plan, control panel, credential reference, region, renewal and backups; optional bounded DNS lookups stored beside the manual values.
- **116.38 Phone systems** *(shipped v3.17.858; per-system default emergency address v3.17.863)* — per customer, the phone system (hosted, on-premises, hybrid; provider account, admin portal, credential reference, locations, PBX hardware), numbers and DIDs with porting details and emergency (E911) address per number, trunks and circuits, business-hours, after-hours and holiday call flow, auto attendant, ring groups and voicemail routing; documentation only, nothing is changed on a PBX.
- **116.39 Physical security systems** *(shipped v3.17.858; display polish v3.17.860; readiness and health entries link to the Physical security tab v3.17.866; badge procedures in profile completeness v3.17.869; read permission confirmed by the owner 2026-12-07)* — per customer, door access control (platform, controllers, doors and readers, credential types, who may add or remove badges, provisioning procedure), video surveillance (recorders, cameras by location, retention, who may view or export footage) and intrusion alarm (monitoring company, account, panel, call list; codes only as vault references); field facts per location on the site sheet without codes.
- **116.40 Customer 360 facts on the ticket** *(shipped v3.17.890 — a compact Customer 360 card under the ticket's Site
  card: customer name and key contacts, domains with registrar, DNS, website and e-mail host and expiry, hosting
  services, renewals in the next 120 days, backup coverage and the Microsoft Secure Score; every value with its source,
  last verification or sync time and a Verified / Stale / Not verified badge (lapsed verification, discovery older than
  three days, a Secure Score older than a week or from a failed sync are Stale, never current); loaded after the page,
  MSP staff only, each group behind its own module permission and the customer scope; a group without data shows "not
  collected" with an add link only for people who may add it; link to the full profile)*
- **116.41 Domains and vendor accounts as verifiable records** *(shipped v3.17.892 — domains (every 365 days,
  `monitoring_edit` and the domain register's own rule) and customer vendor accounts (every 180 days, `assets_edit` and
  the vendor accounts' own rule) are registered with the verification metadata; their detail pages carry the Verify
  action and status form for editors and their lists a verification column; readiness, health and documentation
  proposals open them on their own tab or page; the ticket's Customer 360 card shows each domain's and vendor
  account's Verified / Stale / Not verified state, a Vendor accounts group, and the verification of documented
  renewal dates)* — found while building 116.40: domains and customer vendor accounts were not registered with the
  verification metadata (116.1), so the ticket card could show them only as documented with their last edit date, or
  as discovered; register them, with the Verify action and frequency, and show their verification on the ticket card.
- **116.42 Suggested security checklist** *(shipped v3.17.900 — seven new control areas (protective DNS /
  DNS security, IP reputation blocking inbound and outbound, geo-IP blocking, admin interface exposure, network
  segmentation, backup protection; existing keys unchanged); an install-wide MSP baseline at
  `/customers/360/security-baseline/` (suggested or not, required or recommended, short guidance per area; shipped
  defaults work without setup; changes and resets need *Manage customer settings* and are audited); on each
  customer's Security tab the suggested items with their state read from the controls (verified, approved exception,
  configured, gap, not started / unknown, set aside) and a done count; "Apply suggestions" (confirmation, audited,
  *Edit assets* plus the Security tab's read flags) records MSP-standard requirements only where the requirement is
  still unknown, never overwrites a recorded requirement and never marks anything configured or verified)* — requested
  2026-12-14: "For clients, have a suggested checklist for security. Dns filtering, ip reputation blocking inbound
  and outbound, etc". Extends 116.17 (shipped v3.17.848).
- **116.43 Customer IT roadmap and budget** *(shipped v3.17.915 — initiatives are the 116.20 roadmap items, extended with a recurring cost (per month or year), an owner, the statuses planned, in progress and deferred, and a server-set link to the record they were accepted from (customer360 0021); `/customers/360/<customer>/it-budget/`: multi-year budget (3–5 years) per currency by category and year (one-time and recurring, recurring from the target quarter on) and one-time per quarter, deferred and declined items listed apart, lines without an estimate counted per year; suggestions computed from asset end of life, end of support, warranty end and OS end of support (estimate from the applying standard's budget or the asset's purchase cost, else "No estimate"), technology-standard gaps and open Threat & Exposure findings (their own estimates; module on and `threat_view_details`), accepted only by a technician (`assets_edit`, recomputed on the server, audited) into a proposed item linked to its source; IT budget plan card on the Lifecycle & Roadmap tab; CSV behind `reports_export` (formula-safe, audited); optional `it_roadmap` section of the Threat & Exposure quarterly business review (`reports/it_roadmap_section.py`); portal "IT budget plan" switch, off by default (`customer360/tests/test_it_budget.py`). Remaining: not verified by hand in a browser; the business review section exists only in the Threat & Exposure QBR (module off by default))* — per customer, initiatives with target quarter, estimated one-time and recurring cost and status, a multi-year budget by category built from lifecycle replacements (asset end of life, warranty), technology-standard gaps and risk findings, each line linked to its source record; shown on Customer 360, in business review reports and (optionally) in the portal. Extends the 116.20 roadmap items (shipped v3.17.851); audit 2026-12-21: the 2026-12-20 note "no budget or initiative model" missed TechnologyRoadmapItem / TechnologyBudgetLine, which this item builds on. Added 2026-12-20 from the competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)).

</details>

---

<a id="phase-117"></a>

## Phase 117 — Security remediation and hardening (audit 2026-12-10) **(XL · P0 · security)** [in progress]
<!-- phase: ws=F area=security view=now deps="51, 53" next="117.1 explicit grants" -->
**Status:** 🔵 In progress · **Priority:** P0 · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** 51, 53  
**Next:** 117.1 explicit grants


<details markdown="1">
<summary>Details, completed work and acceptance criteria</summary>

Remediation of the security audit of v3.17.889 (commit 41c1bb4e4, 2026-12-10). Every finding is revalidated against the
code before it is fixed; an item is marked shipped only with a regression test, and tested or ready only with evidence.
Exploitable details are not published here; a summary is in [SECURITY.md](../SECURITY.md).

- **117.1 C01: Permissions from one customer membership no longer apply to other customers** *(shipped v3.17.890 — permissions come only from an explicitly assigned global role (inside the client scope, with its record scope), each customer membership at its own customer and subsidiaries, or an access group; one grant's permission is never combined with another grant's customers; a membership no longer adds to a global role; with a customer selected, page checks answer for that customer; org-level filters count only grants covering every record; the write / admin / owner decorators decide MSP staff by their grants or a membership at the target customer itself, never one at another customer)*
- **117.2 C01: Safe upgrade for existing accounts, authorization review screen and lockout protection** *(shipped v3.17.890 — the upgrade grants nothing and records affected accounts for review (accounts 0078); `manage.py authz_impact` read-only impact report (`--summary`, `--json`) with explicit, recorded `--restore` / `--assign-role` / `--revert`; Access Management → Roles → Review → Authorization review lists what each account had and holds now, with confirmed, audited, reversible restores; the last active superuser cannot be deactivated, demoted or deleted from any path)*
- **117.3 C02: Staff without an explicit grant see no customer records (deny by default)** *(shipped v3.17.890 — no global role, membership or access group means no reach and no capability; the Django staff flag alone grants no customer data (PSA, documents, vault, readiness, integrations, decorators, API key owners and API reach); the section gate denies accounts with no grant; core.tenancy and PSA customer lists bound staff by their grants; v3.17.891: the upgrade rehearsal's no-2FA-device user may be refused by the section permission check (403) before 2FA setup; the smoke test accepts either refusal and still checks the setup redirect on the dashboard)*
- **117.4 Record checks match list checks; revoked and expired access ends immediately** *(shipped v3.17.890 – v3.17.914 — shipped v3.17.890: object checks use the same per-grant rule as lists (accounts.scope can_access_object / scoped_queryset, core.tenancy with a permission = orgs_with_perm); revoked memberships, removed group members, changed roles and deactivated accounts apply to the next check, also within a request; expired technician assignments are read live; web asset, documentation and vault pages (list, detail and edit) apply the record scope of the grant (own or assigned records only) the same way as the REST API, and list, detail and edit give the same answer; the section gate admits a member limited to own or assigned records to exactly those pages. API keys of such members keep API access and reach only those records. Navigation links followed a time-based expiry up to 30 s late (every page re-checks); since v3.17.914 the navigation decision cache ends an entry when the user's first time-limited grant (technician access assignment, direct or through a group, or RMM allow override) expires. Since v3.17.903 the web contact list and detail apply the grant (customers holding `assets_view`, Global View included, and the record scope) and the asset page's warranty check refuses assets outside the grant's record scope. Since v3.17.906: the documentation diagram list, detail, editor, save and delete apply the docs_view grant's record scope (list and detail give the same answer); stored files follow their page — document files and diagram exports the record scope, ticket attachments the ticket list's answer, and location images, expense receipts and customer logos no longer open for any MSP staff member (reach and ticket visibility instead); PSA project, invoice, purchase-order, dispatch and ticket pages that filtered by the selected customer only when one was selected return nothing without one unless the user has every-customer reach. Since v3.17.906: the views that returned every customer's rows to any MSP staff member, client-scoped technicians included, use the per-grant helpers — PSA change request, problem and release lists (change_view / problem_view / release_view per customer, the detail pages' rule) and the customers a problem or release can be filed against, canned replies, the new-ticket customer and asset pickers (asset picker needs assets_view), the ticket list's client filter, customers' own service catalog copies and their approvers; MSP-wide reports (PSA ad-hoc reports, accounting / AR aging / bank / billing reconciliation, MRR forecast, ticket aging, SLA forecast, procurement summary / vendor cost / forecasting, hardware margin, quote conversion, KPI dashboard, operational metrics, trends) hold only the viewer's client-scope customers (reports.access.report_scope_ids); the device workspace opens in global view only with every-customer reach and assets_view; monitoring rack, subnet and closet pages and the rack JSON endpoints give the list's answer (monitoring.access.visible_rows; global view needs monitoring_view at the record's customer), rack devices accept only the rack's own customer's assets, and device ports need assets_view on the asset. MSP-wide request types, global canned replies and SLA recompute (superuser) stay install-wide by design. Since v3.17.914: the customer-name pickers that listed every customer to MSP staff and the posted values behind them use the same reach — the UniFi site → customer picker and its save accept the controller's customer and sub-customers where the user holds integrations_configure for the whole customer (integrations.views.network._site_org_targets, also Omada / Grandstream), the process create picker lists exactly the customers its docs_create check accepts, and the service catalog editor's "only / never these customers" pickers list the customers the user may select (customers outside it already on the item are kept, not dropped); the catalog change queue and the approve / reject page show proposals for MSP-wide items and for customer copies the catalog list shows (_catalog_item_or_404's rule). Not re-audited in this pass: the other customer pickers that list active customers (about 110 call sites) — each page still checks the posted customer)*
- **117.5 Machine-readable authorization inventory of every endpoint** *(shipped v3.17.890 — `docs/security/authz-inventory.json` from `scripts/security/authz_inventory.py`: every route with methods, authentication, permissions, customer boundary, record check and classification; GraphQL fields, background tasks and AI workflows; reviewed public-endpoint list with reason and owner)*
- **117.6 CI check that blocks new endpoints without mandatory authorization** *(shipped v3.17.890 — `core.tests.security.test_authz_inventory` fails on an endpoint without recognized authorization, an unreviewed public endpoint or a stale inventory, and requests every protected endpoint without credentials)*
- **117.7 Security regression suite across roles, customers, subsidiaries, API identities and revoked users** *(shipped v3.17.890 — `core/tests/security/`: role matrix over list, detail, search, count, export and write on web, REST, GraphQL, mobile and portal, plus access removed between two requests; the two cases that waited for 117.1 / 117.3 pass since they landed)*
- **117.8 API key access is the intersection of key level, scopes, account, membership, customer and record scope** *(shipped v3.17.890 — one validation path for every endpoint that accepts a key, including inbound leads; unknown level or scope refused; multi-customer reach limited to the owner's client scope and customers where they hold API access; record scope applied to keys; Read-Only keys refused on every write; keys never use a person's reveal approval)*
- **117.9 API key lifecycle: rotation, expiry, revocation, concurrency, no plaintext key in logs** *(shipped v3.17.890 — a key switched off by an administrator or offboarding stays off for its owner, a rotated key cannot be switched back on, every key change is audited first; keys masked in log lines)*
- **117.10 C03: Sensitive operations require a durable audit record; audit failures alert administrators** *(shipped v3.17.890 for API writes, API credential reveals and one-time codes, API key changes, audit export and clean-up: written first, refused with 503 when the audit log is unavailable; reads continue and failures are reported by log, administrator e-mail, system warning and a catch-up entry; correlation id on every entry; the web operations followed in 117.50 (v3.17.893) and 117.99 (v3.17.903))*
- **117.11 Audit integrity, retention, deletion rights and secret redaction** *(shipped v3.17.890 — central redaction of secrets in every new entry; clean-up recorded in the same transaction as the deletion; tamper evidence, external copy and deletion rights reviewed)*
- **117.50 Remaining sensitive web operations (vault reveals, permission and role changes, integration settings, exports) write their audit entry first through the shared audit guard** *(shipped v3.17.893 for the main paths, completed v3.17.903 by 117.99: web, extension, REST, mobile and portal reveals, TOTP codes and QR seeds write the entry before anything is decrypted (a decrypt failure rolls it back); break-glass, reveal requests and approve / deny decisions are audited first; role template create, edit, clone, archive and delete, member role assignment, member add / edit / remove / suspend, user access and global role changes, ownership transfer, access groups and Technician Access (presets, assignments, denies, protected changes, superuser policy) run as audited changes; PSA, RMM, UniFi, Omada, Grandstream, Microsoft 365, distributor, accounting, warranty, security vendor, MDM, backup and Google Workspace connection create / edit / delete are audited before the change with changed field names only; data export, report CSV / PDF exports and downloads, the backup protection report and payroll export write an export entry before the file leaves. Refused with the 117.10 503 and no effect when the audit log is unavailable; correlation id on every entry. The remaining paths (other exports, pairing and OAuth connect, mapping pages, mailbox and SIEM settings) followed in 117.99)*
- **117.99 Audit-first for the remaining sensitive web paths: other CSV / file exports (assets, hardware, compliance, customer 360, executive, PSA and portal exports), Connect / Rem0te pairing, Microsoft 365 document connect, accounting OAuth connect, e-mail ingestion and SIEM webhook settings, LDAP / OIDC role mapping pages and portal organization-admin member changes** *(shipped v3.17.903 — `audit.guard.audited_export` on the remaining CSV / file exports (licences, hardware CSV, rack, diagram and label exports, compliance evidence packs, Customer 360 records, Business Overview and dashboard figure records, documentation exports single and bulk, MDM device lists and reports, billing reconciliation, mileage, request-type and payroll CSVs, quote signature evidence, Pulse exports, import rehearsal reports and inventories, API access rules, Connect diagnostics); views that write their own entry keep it (`own_entry`, no duplicate). LDAP group mappings and single sign-on provider pages (role and customer mappings) run as audited changes; e-mail ingestion mailboxes and SIEM webhook endpoints are recorded by the integration settings hooks; the Microsoft 365 document connect callback and disconnect and the accounting OAuth callback are audited changes; Connect pairing steps (outbound request, invitation, inbound approve / reject, local approval) write their entry before anything changes; the portal organization-admin access change was already written with its entry in one transaction. Refused with the 117.10 503 and no effect when the audit log is unavailable. `audit/tests_audit_first_exports.py` walks every routed view and fails on a file export without the guard)*
- **117.12 C04: CodeQL analysis completes for Python, JavaScript/TypeScript and Actions** *(shipped v3.17.890 — the failed JavaScript/TypeScript job of the v3.17.889 run never got a runner (GitHub infrastructure; the re-run passed, and a local CodeQL 2.27.6 run extracts and analyses all three languages); such jobs are now retried once automatically, PR runs are de-duplicated, and a weekly check fails when any language has no recent successful analysis on main; the open alerts were fixed in code or triaged)*
- **117.13 C05: Security scans fail when a scanner crashes or is incomplete; documented exceptions** *(shipped v3.17.890 — every scanner result goes through scripts/ci/scan_gate.py: clean / findings / incomplete / malformed / crashed, SARIF checked against the 2.1.0 schema and against the scanner's own report; the weekly full-tree Semgrep scan blocks on existing findings too; one register of accepted findings with reason, owner and expiry, expired entries fail CI)*
- **117.14 Full-tree vulnerability, secret and dependency scans with an SBOM** *(shipped v3.17.890 — CodeQL, Semgrep, Bandit, Ruff security rules, pip-audit (resolved and floors), OSV-Scanner, Gitleaks and TruffleHog over the full history, Trivy filesystem and image (before push), CycloneDX SBOM, vendored JavaScript libraries checked; findings fixed or recorded in the register; v3.17.891: the image build leaves out the offline review image (.oss-scanner), and pip's SBOM listing of its vendored setuptools 70.3.0 is registered; the full-text search module's identifier-only SQL is checked at import and registered; workflow shell scripts pass actionlint/shellcheck; the authorization inventory job installs the optional GraphQL API and prints what differs when stale)*
- **117.15 Deployment, update, backup and release-artifact security; production fails safe without required secrets** *(partial — v3.17.927 the rollback rehearsal generates temporary keys in memory when settings load; placeholder, short or reused secrets stop production and an update to such an install rolls back before migrating; privileged temporary files moved out of shared /tmp; release tags already SSH-signature-verified on update; an old migration no longer runs the service-fix script on every database migrate (the update script runs it); shipped v3.17.890. v3.17.903: published images signed and verified (117.56), preview builds' commit signatures checked with an opt-in requirement, systemd sandboxing of the shipped units (117.57), build dependencies of source builds hash-checked (117.16); v3.17.914: the refused-configuration rollback rehearsed end to end by the real update script in a throwaway repository (`core/tests/test_production_secrets.py` RefusedConfigurationRollbackRehearsalTests: a placeholder secret stops the update before backup and migrations, the previous code is back, the journal says rolled_back, the value is never printed); remaining: the same on a real install, and signed commits on main before signed preview builds can be required by default)*
- **117.16 GitHub Actions permissions, action pinning and dependency provenance** *(shipped v3.17.903 — every workflow read-only by default with write access per job, every action SHA-pinned (enforced by a test), base image pinned by digest with Dependabot, scanner tools hash-pinned or checksum-verified; shipped v3.17.890. Hash-locked application installs shipped v3.17.891 (117.55); optional LDAP and GraphQL sets hash-locked v3.17.892 (117.82); v3.17.903: build dependencies of source builds hash-checked — requirements-build-lock.txt (setuptools, setuptools-scm, wheel, packaging, vcs-versioning; checked against the core lock) is passed as PIP_BUILD_CONSTRAINT by install.sh, update.sh, the in-app update and its rollback, the dependency preflight, the upgrade rehearsal, both Dockerfiles and CI, after pip is brought to the lock's own hash-checked version; verified that pip then refuses an unpinned or wrong-hash build dependency for mysqlclient, python-ldap and maxminddb (3.12 and 3.13))*
- **117.55 Hash-locked application dependency installs (constraints file with hashes for install, update and the image)** *(shipped v3.17.892 — requirements-lock.txt pins every package of requirements.txt with its sha256 hashes; install.sh, update.sh, the in-app update, the Docker image and CI install only with pip --require-hashes from it; a missing or stale lock or a hash mismatch stops the install, and an update rolls back to the previous release; the optional LDAP and GraphQL sets have their own locks (117.82, shipped v3.17.892))*
- **117.82 Hash-locked installs for the optional dependencies (LDAP, GraphQL)** *(shipped v3.17.892 — requirements-graphql-lock.txt and requirements-optional-lock.txt are compiled by scripts/lock_requirements.sh with the core lock as a constraint and list only the packages it does not pin; update.sh, the in-app update, the authorization-inventory CI job and the scanner image install them only together with the core lock with pip --require-hashes, still only when wanted (GraphQL when its file is present, LDAP with a build toolchain); scripts/check_requirements_lock.py refuses a missing, unhashed or stale optional lock or one that repeats a core package, and that set is skipped with a warning; python-ldap's build dependencies are not hash-checked yet (117.16))*
- **117.56 Signed container images and signature verification for preview-channel updates** *(partial — shipped v3.17.903: every published image is signed by digest with Sigstore keyless signing in docker-image.yml (cosign pinned by SHA-256, no signing key to keep) and the signature is verified in the same job; scripts/verify_image_signature.sh verifies an image before it runs (only this repository's image workflow on main or a v* tag) and prints the digest to pin, documented in docs/docker.md; the in-app update checks a preview commit's SSH signature against the trusted release signers (git verify-commit), logs the result and refuses an unsigned one when CLIENTST0R_PREVIEW_REQUIRE_SIGNATURE=true. Owner decision needed (2026-12-15): commits on main are not signed, so signed preview builds stay opt-in until every commit landing on main is signed with a key in deploy/root-helper/allowed_signers; then the default can become required)*
- **117.57 systemd sandboxing for the web and worker services (private /tmp, read-only system, no new privileges where possible)** *(shipped v3.17.903 — the jobs that never call sudo (monitor, PSA and RMM sync, accounting sync, breach scan) get NoNewPrivileges, private /tmp and /dev, a read-only OS, kernel, cgroup, clock and hostname protection, no SUID/realtime/namespaces, native system calls, IP and local sockets only and no capabilities; gunicorn, the scheduler and the auto-update, which call the root helper through sudo, get a private /tmp, no realtime and no personality changes, since every other setting also binds the helper (apt upgrades, /etc, systemd units). Same units written by install.sh; install directory, logs, uploads and backups stay writable, the vault root key is only read. docs/SYSTEMD_SANDBOXING.md (including how existing installs adopt the units; an update only warns about drift). Not verified on a running install from here: the units pass systemd-analyze verify)*
- **117.58 Wider Semgrep rule sets (default, Django, JavaScript, secrets) blocking in CI after triage** *(shipped v3.17.892 — the Semgrep job runs p/default, p/django, p/javascript and p/secrets next to p/owasp-top-ten and p/python, blocking at ERROR severity in both the baseline scan of pushes and pull requests and the weekly full-tree scan (same gate, SARIF validation and upload); a local full-tree run with Semgrep 1.184.0 raised 151 new blocking results, all checked against the code and none a real problem: published TEST-ONLY conformance vectors and contract example keys, raw SQL over quoted model or catalog identifiers with bound values, tar extraction through the 'data' filter, a response text line read as SQL and a CSP WebSocket source; recorded in the register with reasons; the gate is clean on that run)*
- **117.80 Remaining high-severity code-scanning results triaged: real ones fixed, false positives recorded with reasons** *(shipped v3.17.891 — upload errors no longer echo request data, LDAP group and base DNs checked before use, the email subject pattern refuses runaway patterns and searches only the start of a subject, settings that write .env keep every value on one line and create the file owner-only, Snyk failures no longer store exception text, site-monitor certificate checks need TLS 1.2, provider URL checks compare the host instead of a substring, media path containment and office blank files use fixed lookups, linear-time trimming in the TypeScript SDK; reviewed false positives in the register; remaining results 117.83)*
- **117.81 Redirects back to the current page go through the same-site helper** *(shipped v3.17.891 — form-error and settings redirects in PSA, portal, reports, AI profiles, routing, field operations, hardware sign-in, workspace views and the role landing page use core.safe_redirect; a path a browser would read as another host falls back to a fixed page)*
- **117.83 Triage of the code-scanning results outside the 117.80 pass (DOM text inserted as HTML in eight scripts and templates, password-vault logging and hashing, two regexes, ITFlow request logging)** *(shipped v3.17.892 — of the 21 results, 6 fixed here (patch-panel preview, SMS credential check and contract editor no longer parse form, server or stored text as markup; the ITFlow request log line no longer carries the API key; linear version and model-stub patterns), 4 confirmed fixed by the vault follow-ups (117.90, 117.92), 11 reviewed false positives registered with reasons; three later results from newer code fixed in the same pass (service desk loading line, ticket short-form pattern, source-health failure log); a local CodeQL rescan leaves no blocking result outside test code)*
- **117.17 Rem0te interoperability tests against the latest supported release and main** *(shipped v3.17.890 — the pin lists the supported contract revisions and the required tested releases (0.68.0 baseline, 0.154.0 latest), and the cross-peer workflow tests both on every change plus Rem0te main daily without blocking; local runs 141/141 on both; verify: first runs in CI, the required-check setting, and the restart scenario's timing margin against 0.68.0)*
- **117.18 Rem0te integration security: mappings, signatures, replay protection, deduplication, direct-mode refusals** *(shipped v3.17.890 — a switched-off pairing, an inactive connection or the emergency kill switch stops Rem0te traffic both ways; ambiguous or customer-less mappings are refused; the technician's access is re-checked on every retry; one open proposal per computer and action; proposed contract features stay inactive; cross-peer suite passes 141/141 against Rem0te 0.154.0 and 0.68.0 with these changes)*
- **117.19 Vault encryption, key derivation and key rotation review** *(shipped v3.17.890 — reviewed: AES-256-GCM with random nonces, HKDF purpose keys and AAD binding, key from the environment or a key file only, verified rotation command; first-run key creation never replaces a configured key, logs no key material and writes a private `.env`)*
- **117.20 Credential disclosure: permission, step-up, cache headers, clipboard and durable audit** *(shipped v3.17.890 — every secret-bearing response is `no-store`; reveal, TOTP and QR are audited and the approval spent in one transaction, nothing shown when the audit fails; optional identity confirmation per access rule (refused on API, extension, mobile and portal); QR on demand and spending the approval; clipboard cleared after 30 s and secrets hidden after 60 s; vault import superuser-only and audited)*
- **117.21 OPTIONAL AI: untrusted input, data minimization, validated responses, no automatic execution** *(shipped v3.17.890 — a customer's stored vault secrets are removed from every AI request and stored evidence; documentation AI follows the customer's AI policy and refuses text with credentials; property import checks the AI switch, delimits fetched pages and validates the answer; suggested workflows stay inside the ticket's customer with server-set risk; queued analysis stops when the policy turns it off; endpoint output and Customer 360 facts redacted; model output still needs a human to apply)*
- **117.65 OPTIONAL AI: document import review saves a draft to accept instead of replacing the document** *(shipped v3.17.903 — the review result is kept as a draft beside the document (a newer review replaces a waiting one); the document page links it to people who may edit; the comparison page shows the current and proposed text through the document sanitizer with the gaps found; accepting is a normal edit (version kept, approval-gated documents go back to review), refused when the document changed since the review, claimed once and audited; discard leaves the document; hidden while AI is off)*
- **117.66 OPTIONAL AI: optional second approver for high-impact AI-suggested actions (start workflow, escalate)** *(shipped v3.17.903 — Settings → AI → Installation-wide limits, off by default: the first approval is recorded (claimed atomically, audited) and the action waits; it runs only when a different person who may approve other people's requests approves it again; the action applier refuses a high-impact action without two different approvers, so no other path runs it on one approval; refusals audited; the ticket shows who gave the first approval)*
- **117.90 Browser-extension master-password verification key derived from the installation key, bound to the user and token** *(shipped v3.17.891 — the extension pairs once per token and receives a key derived from the installation's master key for this user and token; the earlier construction from the stored password hash is no longer accepted and unpaired tokens are refused with a stable code, never verified)*
- **117.91 Browser-extension endpoints authenticate by extension token only** *(shipped v3.17.891 — reviewed: every CSRF-exempt extension endpoint requires the bearer token and ignores a signed-in session; regression test sends cookie-only requests to each endpoint and expects a refusal)*
- **117.92 No secret material in vault decryption and TOTP logs** *(shipped v3.17.891 — decryption and authenticator-code logs record the entry and the error type only: no plaintext or its length, no ciphertext bytes, version byte or key context, no characters of an authenticator seed; error messages shown to the user no longer quote seed characters)*
- **117.93 Stable refusal code for vault entries that need identity confirmation; browser extension explains it** *(shipped v3.17.891 — REST, extension, mobile and web refusals carry `code` (`step_up_required`, `approval_required`, `policy_unavailable`, `reveal_denied`) and, for a step-up, the entry's web path; the browser extension tells the user to reveal the entry in the web app with a link; the mobile app (not in this repository) can use the documented code)*
- **117.94 OPTIONAL AI: install-wide Ollama address goes through the outbound guard** *(shipped — test connection, document AI and receipt reading use the guarded session with the AI gateway's local-model exception (LAN allowed, loopback only for a local address, metadata refused, no redirects) and a refused address is not saved, shipped v3.17.891; per-customer daily request limit for documentation AI shipped v3.17.903 — the install-wide provider has no price data, so the budget counts requests: Settings → AI → Installation-wide limits, blank = no limit, counted with a conditional update before anything is sent, refused text is not counted)*
- **117.22 HTTP security headers, CSP, cookies, trusted proxies, CORS and rate limits** *(shipped v3.17.890 — Content Security Policy enforced by default (CSP_REPORT_ONLY=True is the fallback); API throttles and sign-in lockouts keyed on the real client address behind trusted proxies; rate-limit and lockout counters shared by all workers (private file cache); forwarded scheme/host headers from untrusted peers logged, ignored with STRICT_PROXY_HEADERS; only https:// form origins when HTTPS is enforced; production settings checked by a test)*
- **117.23 Authenticated dynamic scan (DAST) against an isolated local deployment** *(shipped v3.17.890 — authenticated scans as anonymous, technician, superuser and portal user against an isolated local copy with outbound traffic blocked, before and after the fixes; malformed filter values no longer cause server errors, the Office choice on Add Document keeps its script nonce, vendor edit and analytics event pages fixed; reports kept outside the repository)*
- **117.24 Vulnerability classes: SSRF, redirects, uploads, archives, path traversal, deserialization, resource exhaustion** *(shipped v3.17.890 — document HTML limited to the editor's own attributes and the page action dispatcher refuses code evaluation; rack, closet and vehicle pages escape server values; device SSH and IMAP ingestion connect only to allowed addresses; Microsoft 365 report downloads guarded; import size and decompression limits; read-once links and approval decisions claimed atomically; Snyk fixes limited to scanned versions (v3.17.927 uses the scan record for the pip argument in both views); follow-ups 117.70–117.73)*
- **117.70 Ignore forwarded scheme headers from untrusted peers by default (STRICT_PROXY_HEADERS on)** *(shipped v3.17.903 — `STRICT_PROXY_HEADERS` defaults to on (False / 0 / off turn it off): X-Forwarded-Proto / Host / Port / Ssl and Forwarded from a peer that is not a trusted proxy are dropped and the peer is logged once an hour; nginx on the same host (unix socket, 127.0.0.1, ::1), `TRUSTED_PROXY_CIDRS` and the proxies listed under API Access Control stay trusted. The Docker Compose file keeps logging-only mode (`STRICT_PROXY_HEADERS=False`) because Docker picks the nginx container's address; upgrade note in docs/UPGRADE_AND_RECOVERY.md, after the warnings shipped in v3.17.890)*
- **117.71 Settings and integration pages show server error text as text, not markup** *(shipped v3.17.891 — integration, AI, SMS, Snyk and knowledge-base import settings escape every server and error value before it is shown)*
- **117.72 Single-use vault reveal approvals consumed atomically before the secret is returned** *(shipped v3.17.891 — the approval is claimed with one conditional update in the same transaction as the audit entry on the web, API, extension, portal and mobile reveals; a second reveal racing for the same approval is refused)*
- **117.73 Mobile sign-in second-factor tokens kept in the shared cache across workers** *(shipped v3.17.891 — the cross-worker rate-limit cache, with the same in-process fallback; a token can be used once even across workers)*
- **117.74 Content Security Policy without inline styles, with a narrowed image source list and report-to** *(partial — images limited to this server and the dashboard map tiles, other hosts via CSP_IMG_SRC_EXTRA; report-to with Reporting-Endpoints next to report-uri on HTTPS; Google Maps embed allowed only with a key; base layout styles moved to classes; enforced-policy browser sweep clean; v3.17.903: 72 of the 105 <style> blocks moved to static/css/pages/ (linked where they were, same cascade order), scripts/security/inline_styles.py lists what is left and core/tests/test_inline_styles.py stops it growing; remaining: 33 <style> blocks (template code, self-contained offline/maintenance/sign-in/public/print pages, SVG diagrams) and 961 style attributes, listed in docs/security/CSP_INLINE_STYLES.md, so style-src keeps 'unsafe-inline'; no browser sweep of the moved pages yet; partial — v3.17.906: all 961 template style attributes and the 6 in static/js gone (static/css/utilities.css classes, token colours, .js-hidden and validated data-ui-* attributes applied by csp-events.js through the CSSOM), <style> blocks 33 → 13 (base.html, sign-in, CSAT, public status page, wallboards, vehicle diagrams moved); remaining: 13 <style> blocks (self-contained blocked/offline pages, print documents, portal/contract colours from data), the build-status pages written in core/views.py (9 <style>, 28 attributes), Django admin and sanitized rich text with style attributes, so style-src keeps 'unsafe-inline'; browser check v3.17.906 — 66 pages (122 image pairs, light and dark) compared before/after in Chromium with a pixel diff, one regression found and fixed (Support Difficulty unrated bars invisible in the dark theme, now the strong border token in template and script), see docs/security/CSP_VISUAL_CHECK_2026-12-15.md; pages outside that list not checked; substantial — v3.17.914: `<style>` elements need the per-request nonce (`style-src-elem 'self' 'nonce-…'`; every template block and the maintenance page carry it; the Android / iOS build-status pages in core/views/mobile.py have no style attributes left and nonce their blocks), Django admin and the browsable API keep 'unsafe-inline' for `<style>` as a documented exception, `style-src-attr 'unsafe-inline'` stays for rich-text widths, Django admin and vendored libraries, and `style-src 'self' 'unsafe-inline'` is the fallback for browsers without CSP Level 3; a test fails on a template `<style>` without the nonce; no enforced-policy browser sweep of every page after this change)*
  - *(fixed v3.17.914 — 2026-12-20 browser sweep of 260 pages under the enforced policy: the only violation outside Django's debug error page was the roadmap page itself, where the text "`<style>` blocks" in this item was rendered as a real style element and hid the rest of the page; raw HTML in roadmap prose other than the phase anchors and folded history is now shown as text.)*
- **117.95 Service desk scheduled jobs stop while the Service Desk module is off** *(shipped v3.17.891 — the scheduler skips every PSA job type (mail in and out, SLA and approval timers, recurring tickets and invoices, late fees, renewals, reminders, stock scans) without claiming it, and each command started outside the scheduler returns with a log line; procurement jobs need the Service Desk too; automatic AI ticket notes pause while retention continues)*
- **117.96 GraphQL and the mobile API follow the module switches** *(shipped v3.17.891 — mobile ticket endpoints and scheduled-task writes answer 404 like the web and REST; combined mobile views (dashboard, dispatch, calendar, agenda, knowledge base, code scan, active ticket) leave out the parts of a module that is off; GraphQL monitor, expiration and diagram queries fail with module_disabled and global articles and counts are left out)*
- **117.97 Import staging files encrypted at rest with a retention limit** *(shipped v3.17.891 — uploaded import files and staged migration attachments sealed with a purpose key, private permissions; an hourly task deletes them when the import finishes or after IMPORT_STAGING_RETENTION_DAYS (7) idle, plus unreferenced files; imported records are kept)*
- **117.98 System status and public status pages show only evidence-based states** *(shipped v3.17.891 — each component shows its last real result and time (healthy, degraded, failing, stale, not checked, not configured, off), never an assumed running; scheduled tasks use the same states; a public status page shows unknown for a monitor result that is off, never checked or out of date)*
- **117.85 Network scan upload requires asset create/edit rights in a customer within reach; preview and apply use only the scan uploaded for that customer** *(shipped v3.17.891)*
- **117.86 Audit entries record the client address behind trusted proxies, not the proxy's** *(shipped v3.17.891)*
- **117.87 Catalog model add page and duplicate technician preset names no longer cause server errors** *(shipped v3.17.891)*
- **117.88 Test runs do not write to the deployment's log files** *(shipped v3.17.891)*
- **117.75 Customer deletion keeps finalized financial and audit records** *(shipped v3.17.890 — a customer with sent, paid or void invoices, payments, online payment attempts, prepaid-hours ledger entries, credits or invoiced charges cannot be deleted by any path (Delete page, merge, admin and its bulk action, integration removal, `cleanup_imported_orgs` even with `--force`, import rollback, any other delete); the page explains why and points to deactivating the customer; drafts still go with it; audit entries of a deleted customer or a hard-deleted user are kept unchanged, so the audit chain still verifies)*
- **117.76 Vault help text matches the implementation** *(shipped v3.17.890 — the Password Vault help page now describes server-side AES-256-GCM encryption with HKDF purpose keys from the install master key (not zero-knowledge), reveal approval and break-glass, audited reveals and key rotation; claims of per-customer master passwords, reuse detection, breach notifications, passphrase generation, direct LastPass/1Password import and vault export were removed)*
- **117.77 Removing an integration never deletes customers** *(shipped v3.17.890 — deleting an RMM or PSA connection no longer deletes customers it imported, even ones holding nothing else; their data, tickets, documents, billing and audit records stay, and the delete pages say so; a PSA connection's external-id mappings are unlinked; removing imported-only customers stays available only through `cleanup_imported_orgs`, which keeps the billing guard)*
- **117.78 Removing an accounting or other integration keeps its billing and audit history** *(shipped v3.17.890 — deleting an accounting connection keeps its audit log and invoice push attempts, with the connection's name and provider recorded on them (existing rows filled by the migration); an open push attempt releases its slot so the invoice can go through another connection; a read-only "History of deleted connections" page and the admin show them; deleting an RMM connection keeps the Rem0te alert-event journal; synced mirrors, mappings and work queues still go with their connection)*
- **117.25 Security report, SECURITY.md and architecture documentation** *(shipped v3.17.890 — SECURITY.md security review and architecture sections, public review docs/security/SECURITY_REVIEW_2026-12.md, upgrade notes in the release notes; reproduction details kept private)*
- **117.40 The Django admin-site flag no longer classifies an account as MSP staff for internal content (internal notes, internal documents); only User Type Staff does** *(shipped v3.17.892 — psa.visibility.is_msp_staff / msp_staff_q, the media file rules and the PSA and documentation template helpers count superusers and User Type Staff only; an account with only the admin-site flag gets the customer rule: no internal notes, internal attachments or internal-only documentation; other admin-site flag shortcuts 117.44)*
- **117.41 Members limited to their own or assigned records keep the per-customer capabilities of their role (upload, create, API access) on every page, with records limited by that scope** *(shipped v3.17.906 — v3.17.903: `accounts.permission_utils.can_act_on_record` (a grant holding the permission covers the record's customer and record scope) and `user_has_org_perm` for creating; documents (create, publish on create, edit, publish, delete), file upload / delete / download on a record and the asset and rack pages' file buttons (`files.access`), the asset warranty check, the shared `org_flag_required` / `monitoring_perm` gate (create flags at the customer, record flags on the record the URL names: asset create and delete and the other asset and monitoring pages that use it), the section gate for those pages, and REST API create / edit / delete and document publish / archive now let such a member act on the records the scope reaches and refuse the customer's other records; moving a row to another customer still needs org-wide rights. v3.17.906, the rest: Office file targets (edit an attachment or Office file, add an Office file to a record, create a document) and documentation diagrams (list, detail, create, edit, save, delete, added to the record-scoped section pages) apply the grant's record scope. Reviewed and kept org-wide by design (fail closed): locations (no owner / assignee field, so an own / assigned grant covers none), network discovery (imports write any asset of the customer and the pages show the whole site), Customer 360 sections (customer-wide summaries) and document / diagram templates (shared building blocks of the whole customer))*
- **117.42 PSA quote, invoice and contract forms admit MSP staff by the form's own permission (quotes, billing) instead of the generic create-permission gate** *(shipped v3.17.892 — `require_form_write`: quotes by quotes_edit, invoices and contracts from a quote by billing_send_invoices, billing contracts by billing_send_invoices or the earlier create permissions, now also checked at the contract's own customer when it is saved; customer users keep the writing-membership rule; quick actions follow)*
- **117.43 Compliance evidence packs require a compliance permission in addition to customer reach** *(shipped v3.17.892 — new `compliance_evidence` permission at the customer for evidence packs and the compliance framework pages that share their gate, on top of client scope (MSP staff) or an Owner / Admin membership (customer users); accounts 0079 grants it to every role that reached packs and moves untouched built-in roles to their new definition, simple roles derive it, superusers unchanged; not given through access groups, which never reached packs)*
- **117.44 Remaining Django admin-site flag shortcuts follow User Type Staff and explicit grants (write-permission emulation in quick actions and the ticket workspace, documentation write buttons, readiness reach, global KB, resourcing, integration and task pages)** *(shipped v3.17.892 — core.decorators.passes_require_write / passes_require_admin give quick actions, dashboard widgets, the ticket and client workspaces, documentation, vault, asset, scheduled-task and integration buttons the decorators' own rule; readiness, the global KB, vehicles, navigation and session sign-out classify by User Type Staff; resourcing view-as and edits need resourcing_view_team, leave cancel resourcing_approve_leave; accounting, distributor and warranty pages need a platform administrator (global integrations_configure); global report templates and wallboards need reports_manage_dashboards / reports_view_dashboards for every customer; assignment pools, rosters and staff-activity queries use msp_staff_q; the Python dependency scanner and the Mobile Apps admin pages are superuser-only. Kept on purpose: the firewall's documented bypass_for_staff switch, refusals that protect flag holders (portal invites, customer member pickers) and review / audit tooling)*
- **117.45 Technicians without any customer in reach no longer fall into Global View** *(shipped v3.17.890)*
- **117.46 REST API and GraphQL reach follows the technician's client scope and access groups** *(shipped v3.17.890)*
- **117.47 Documentation and report widgets follow the technician's client scope** *(shipped v3.17.890)*
- **117.48 Customer boundary fixes from the authorization inventory: service desk, routing, CRM, processes, webhooks, API knowledge base** *(shipped v3.17.890)*
- **117.49 Remaining authorization inventory review items (vault Global View, records without a detected record check)** *(shipped v3.17.903 – v3.17.914 — shipped v3.17.903: the vault access-rule form in Global View offers only the entries and people of customers where the user manages access rules (it listed every active user); the 44 record lookups the inventory flagged as made without a customer filter were reviewed, each with the check that limits it, in `docs/security/authz-object-review.json`, and a new flagged lookup now fails CI; global document templates follow the KB audience for customer users. Shipped v3.17.906: all 290 record-id URLs without a detected record check reviewed: the 159 admin `<object_id>/` redirects read no record (the detector now says so), 131 views reviewed from the code; 118 had a real check, recorded with that check in `docs/security/authz-object-review.json`, and 13 had gaps that are now fixed: any MSP staff member could read any customer's time-entry history; project task delete / reschedule / dependency and ticket KB unlink ignored the customer when none was selected (a client-scoped technician without a reachable customer reached every customer's tasks); onboarding sessions opened on the permission at the MSP's own organization instead of the customer the session is for; customer groups (which customers receive shared KB articles, and a list of every customer) were managed with KB edit rights at a single customer; location images, expense receipts and customer logos opened for any staff member. Saving a ticket checklist as a template no longer copies a link to the customer's own KB article. A new record-id URL without a detected or reviewed check now fails CI. Since v3.17.914 (2026-12-20): INV B-4 / B-5 implemented with the most restrictive rule that keeps current use working, confirmed by the owner 2026-12-20 (docs/security/SECURITY_REVIEW_2026-12.md): compliance evidence packs and the compliance pages need compliance_evidence for the whole customer (a grant limited to own / assigned records no longer opens them); platform-level integration rights keep needing the flag for every customer, and the sites of a customer's own controller can be assigned only to customers where the user holds integrations_configure. The inventory reports 0 record-id URLs with no detected or reviewed check (173 reviewed entries). Owner decision 2026-12-20: the defaults are confirmed, and an all-customer access group keeps counting as a global role for platform rights.*
- **117.100 Blocking Bandit and Ruff diagnostics of the 2026-12-15 audit fixed in code, without new register entries** *(shipped v3.17.906 — full-text relevance as an expression with allowlisted, quoted identifiers instead of RawSQL (core.search_ranking.Bm25Relevance); the catalog index stamp, the vault conversion and rollback tooling and the integration-secret counts through the ORM (vault/raw_columns.py: stored values typed as text, field names resolved by the ORM, every value bound) instead of hand-built SQL and `.extra()`; the ingestion example client HTTPS-only through http.client; bidirectional controls as escapes (117.102) and SHA-256 keys (117.101); the full-tree Bandit and Ruff security gates pass with the existing register)*
- **117.101 Inventory fingerprints and inventory match keys use SHA-256, with a backward-compatible re-keying of stored rows** *(shipped v3.17.906 — threat_exposure/inventory/fingerprints.py; the writer and the correlation re-key a row found under its SHA-1 key in place (associations, matches, verification, manual status and history kept) or merge a duplicate pair; `manage.py threat_intel_inventory_rekey` re-keys provable rows in short, resumable batches (`--status`, `--dry-run`, `--rollback`, `--finalise`); threat_exposure 0022 adds two nullable columns that keep the old key until finalised)*
- **117.102 Threat intelligence text cannot spoof what is displayed with bidirectional or invisible characters** *(shipped v3.17.906 — threat_exposure.intel.sanitize strips bidirectional controls (U+061C, U+200E/F, U+202A–U+202E, U+2066–U+2069) and zero-width / invisible format characters, also when they arrive as character references, and rejects them in URLs; zero-width joiners are kept between non-ASCII letters (Persian, Indic, emoji); Arabic, Hebrew and CJK text unchanged; the source holds escapes only)*
- **117.141 Opening a high-security entry (`hp_fetch`) is a CSRF-checked POST** *(shipped v3.17.908 — the fetch spends a single-use approval, writes the disclosure audit row and feeds the detection counters; as a GET a cross-site link could do that for the signed-in user (the session cookie is SameSite=Lax); GET is now 405 and spends nothing, a POST without a token is refused)*
- **117.143 Opening a high-security entry (`hp_fetch`) has a hard per-user rate limit like the server-side reveal (30/h)** *(shipped v3.17.908 — owner decision 2026-12-16: django-ratelimit, key user, 30 per hour, own counter (the reveal limit is unaffected); checked inside the disclosure transaction after the policy allows it and before the approval is claimed, so refused attempts are not counted; past the limit 429 `rate_limited` with a message the page shows, nothing delivered, no approval spent, audit row `hp_fetch_rate_limited`)*
- **117.110 CI scanner environment advisories closed: mcp 1.29.0 → 1.30.0 (GHSA-qx49-fqc8-xw99 high; GHSA-w4fh-qvv9-3v23, GHSA-5h93-6whr-6q8j, GHSA-rwrf-2pqf-9j8j, GHSA-84m7-p3x7-pcfv), wcmatch 8.5.2 → 13.0.1 (GHSA-53pm-wgxf-c6qf), bracex 3.2.4 → 3.3** *(shipped v3.17.909 — semgrep 1.189.0, the newest release, pins mcp==1.29.0 and wcmatch~=8.3, so `scripts/ci/scanner-overrides.txt` overrides exactly those two with the advisories named and `scripts/ci/lock_scanner_requirements.sh` (uv pip compile --override --generate-hashes) regenerates the lock; every other package keeps its version and hashes; installs with --require-hashes on Python 3.12 and 3.13; semgrep (same 256 findings on 973 files as before with the CI rule sets), bandit, ruff, pip-audit and cyclonedx-py run; opentelemetry-api was already 1.45.3 (fixed in v3.17.906's semgrep 1.189.0 update))*
- **117.111 Every hash lock audited on its own on every security run, the CI scanner environment included** *(shipped v3.17.909 — `security.yml` dependency-audit runs pip-audit --require-hashes on requirements-lock, -graphql-lock, -optional-lock, -build-lock and scripts/ci/scanner-requirements.txt, each through pip_audit_summary.py and the exceptions register (`--label` names the set); the scanner lock was audited by no step before; no ignore flags)*
- **117.112 Unused dependencies removed: requests-oauthlib and oauthlib (core), graphene-file-upload and graphene-django-optimizer (GraphQL)** *(shipped v3.17.911 — none is imported anywhere in the code or settings; locks regenerated with pip-compile seeded from the current locks, so only those entries left (core 91 → 89, GraphQL 10 → 8 packages); existing installations keep the installed copies, which nothing loads)*
- **117.113 Replace bleach, which upstream marks inactive (deprecated), with a maintained HTML sanitizer** *(shipped v3.17.914 — nh3 0.3.8 (MIT, Rust ammonia, no Python dependencies; hash-locked) replaces bleach in contracts/sanitize.py, psa/email_parsing.py and docs/models.py with the same tag, attribute, protocol and link-rel allow-lists; bleach and tinycss2 removed from requirements and the lock; a 65-input characterization corpus recorded with bleach 6.4.0 before the switch and pinned with nh3 after it (core/tests/html_sanitizer_corpus.json), 76 of 260 outputs differ, each kind explained in docs/security/DEPENDENCY_AUDIT.md: attribute order and serialization, script/style content removed instead of kept as text, tags outside the allow-list removed instead of shown escaped in documents, a small linkifier for bare www./http(s) addresses in email; pip-audit of the lock clean)*
- **117.114 Quill editor 2.0.3: no release since 2024-11 and GHSA-v3m3-f69x-jf25 (HTML export XSS, low) has no fixed version — decide on a maintained editor or keep the register exception (expires 2027-03-10)** *(shipped v3.17.914 — owner decision 2026-12-20: keep Quill and harden around it. Re-checked 2026-12-20: npm latest still 2.0.3, OSV: 2.0.3 affected, no fix; register exception renewed to 2027-06-20 with the evidence. Tests send a hostile Quill export through every field the editor fills: contract clause and template section bodies on save (contracts/tests/test_quill_fields.py), contract sections (test_security.py), document bodies on every rendering path (docs/tests_quill_fields_117_114.py); the mobile KB API no longer falls back to the raw source as body_html when rendering fails)*
- **117.115 Drop the scanner security overrides once semgrep itself allows mcp >= 1.30.0 and wcmatch >= 11.2** *(blocked — upstream: checked 2026-12-20 (pip download --no-deps of the newest semgrep, 1.190.0): it still declares mcp==1.29.0 and wcmatch~=8.3, so the overrides stay; until then `pip check` in the scanner venv reports the two overridden declarations; the CI install uses --no-deps from the lock; re-check at the next semgrep release)*
- **117.116 Bring the in-app dependency scanner's pip-audit from 2.7.x to the current 2.10.x line** *(shipped v3.17.914 — `pip-audit==2.10.*` (2.10.1) in requirements and the lock (toml, html5lib and webencodings leave it; platformdirs, tomli, tomli-w come in, all MIT; pip-audit of the lock clean); scan_python_packages parses 2.10.1 output (tested on real output of a throwaway venv), counts packages pip-audit could not audit (skip_reason) as skipped instead of clean, shows them on the scan page, and prefers the pip-audit beside the running interpreter over PATH)*
- **117.120 Dashboard edit controls escape translated text; widget contract modules load from an allowlist; dashboard logging uses constant format strings** *(shipped — next release; audit 2026-12-16, branch dev/audit-semgrep — audit of the 20 Semgrep findings of security run 49788104311: the Customise drawer and widget panel aria-labels and layout notes are wrapped in a force_escape filter block (a translation can add no markup; the label is escaped exactly once), core.dashboard_widgets._load refuses any name outside CONTRACT_MODULES, dashboard.js logs with a constant format string; regression tests core/tests/test_dashboard_translation_escape.py and core/tests/test_dashboard_contract_imports.py)*
- **117.121 Semgrep findings in test code removed at the source, reviewed false positives annotated and listed in the scanner exceptions register** *(shipped — next release; audit 2026-12-16, branch dev/audit-semgrep — the OTP storage tests read and write the stored column through the ORM (Cast / Value, no hand-built SQL); the vault codex cleanup test uses constant per-engine DDL; the status-strip redaction test builds an unsigned TEST-ONLY JWT-shaped value at run time instead of a committed token; four narrow `nosemgrep` annotations with reasons (identifier-only DDL in core/mysql_partial_unique.py, the import allowlist, a translate-as match that spans to an unrelated `as` tag, and a CSRF-token match the rule cannot span on a long form, backed by a test that a token-less POST is refused); scanner_exceptions_doc.py lists one row per named rule and strips template comment closers)*
- **117.130 Full test suite runs without the project's own deprecation and resource warnings** *(shipped v3.17.914 — code-quality audit 2026-12-16, full SQLite suite with PYTHONWARNINGS=default: the deprecated utcnow() call (117.132), the update script's unclosed output pipe (core/upgrade/apply.py), unclosed devnull/file handles in 15 test modules and unconsumed FileResponses in the media-serving tests closed; the image-safety fixture mutes only Pillow 13's IM-writer deprecation around the one file it builds to prove IM is refused; v3.17.914 — the upgrade rehearsal and the mobile build keep their detached child until it exits (core/detached.py), and the test runner creates the missing static_collected directory. The Azure sign-in `response_mode` notice is 117.139. Not re-measured on a full-suite run since)*
- **117.131 Correctness lint rules kept at zero in production code by CI** *(shipped v3.17.911 — code-quality audit 2026-12-16: a blocking step in .github/workflows/security.yml runs `ruff check --select F811,F601,F632,PLE2502,DTZ003,B006` over production code (tests, migrations, static and vendored code excluded, as for the 51.128 step); the three shadowed re-imports (portal/views.py, psa/views.py, vault/views_access.py), the repeated `mod_threat_intel` key in core/guide_coverage.py and a conditional with identical branches in integrations/rem0te/actions.py removed)*
- **117.132 Timezone-correct timestamps and day boundaries** *(shipped v3.17.911 — deprecated, naive `datetime.utcnow()` replaced with aware UTC times (Halo token cache, Rem0te pairing and ticket protocol timestamps, same wire format); day boundaries that used the UTC date (`timezone.now().date()`, a day ahead every evening in the configured time zone) use `timezone.localdate()` like the other ~250 call sites: restore-test date default and future check, technician-location retention, OPTIONAL AI daily usage buckets (now the same day as the documentation AI guard); snapshot list fallback time aware; website-monitor response time from a monotonic clock; AI request-limit reset time from the configured zone)*
- **117.133 File and temporary-file handles closed** *(shipped v3.17.911 — the encrypted snapshot export's spooled temporary file and the Office CA-bundle read now close deterministically (context managers); other open()/sqlite3/socket uses reviewed: FileResponse-owned handles and try/finally-closed connections left as they are)*
- **117.134 CSRF middleware system check that understands the configured subclass** *(shipped v3.17.911 — Django's security.W003 compares the literal CsrfViewMiddleware path and fired on every `check --deploy` for core.csrf_middleware.MultiDomainCsrfViewMiddleware; it is silenced in config/settings.py and replaced by core.security_checks.check_csrf_middleware (core.E052), an error on every `check` when MIDDLEWARE has no CsrfViewMiddleware subclass)*
- **117.135 Sanitising patterns without literal invisible characters** *(shipped v3.17.911 — the Rem0te ticket-text and OPTIONAL AI prompt sanitising patterns (integrations/rem0te/jobs.py, psa_ai/services/guardrails.py) hold `\u` escapes instead of literal bidirectional and zero-width characters; same compiled patterns)*
- **117.136 Reduce the most complex request handlers** *(partial — v3.17.914: steps moved into helpers unchanged: m365_sync 60 → 7 (section builders in integrations/m365_document.py, the document pinned byte-identical to the old code's), contract_form 51 → 16, _process_batch 40 → 18, dispatch_board 38 → 10, quote_form 32 → 16; production functions over 25: 66 → 61. The other 14 of the 19 remain)* — code-quality audit 2026-12-16: 19 functions in recently changed production modules exceed McCabe complexity 25, the largest integrations.views.m365_sync (60), psa.views.contract_form (51), threat_exposure.intel.store._process_batch (40), psa.views.dispatch_board (38); split behind existing tests, one view at a time
- **117.137 Naive datetime parsing review** *(shipped v3.17.914 — every `date.today()` in production code (66 in apps, 8 in scripts) is `timezone.localdate()` (CI scripts: the UTC date); the zone-less `strptime()` calls are explicit: Autotask, ConnectWise and Halo ticket timestamps are UTC (they were naive and saved in the install's zone, off by its UTC offset), Nessus HOST_END is read as UTC like other zone-less import times, the Datto install date is local midnight (aware), certificate and MDM dates chain `.replace(tzinfo=UTC)`, and calendar-date / time-of-day form parses carry `# noqa: DTZ007` with the reason; core/tests/test_naive_datetime.py fails on a new `date.today()` or zone-less `strptime()` outside tests. Audit note: code-quality audit 2026-12-16: 24 `datetime.strptime()` calls without a zone in production code (PSA/RMM provider date parsing, audit and routing filters, resourcing shift views) and 73 `date.today()` calls; in-process they follow TIME_ZONE because Django sets TZ, but each should be made explicitly aware or local (`timezone.make_aware`, `timezone.localdate()`), with tests per provider)*
- **117.138 Type checking for recently changed modules** *(shipped v3.17.914 — owner decision 2026-12-20: mypy 2.5.0 as a CI-only tool from its own hash lock (scripts/ci/typecheck-requirements.txt, audited with the other locks), job type-check in security.yml (in the audit report) over the `files` list of scripts/ci/mypy.ini: 10 recently changed modules, 0 errors after annotation-only fixes in five; the list is a ratchet checked by scripts/ci/test_typecheck_config.py; never installed in production)*
- **117.139 Azure / Entra ID sign-in with `response_mode=form_post`** *(shipped v3.17.914 — the sign-in and account-link flows request `response_mode=form_post`, so the code never travels in a URL; the callback accepts POST (CSRF-exempt only there, state + PKCE + nonce of the session's flow verified as before). Microsoft's POST is cross-site, so the SameSite=Lax session cookie is not sent: without a flow in the session the callback relays the fields once from this site's own page (no-store, no Referer, nonce'd auto-submit with a Continue button), and the relayed POST carries the cookie; nothing is stored in between. A relayed POST still without a session, or a code in the query string, is refused. Not tried against a live Entra ID tenant. Audit note: code-quality audit 2026-12-16: MSAL warns on every sign-in start that `form_post` is recommended (RFC 9700 §4.3.1); accounts/azure_auth.py uses the default query response. Moving needs a POST callback that keeps the flow state although SameSite=Lax cookies are not sent on a cross-site POST; design and tests first, no change made in the audit)*
- **117.140 Regression tests for the existing security controls on the Phase 152 dashboard endpoints** *(shipped v3.17.911 — audit 2026-12-16: CSRF with the real CsrfViewMiddleware on layout save, widget options, role defaults, status strip preferences, map view and portal links (refused without a token and from a foreign Origin, accepted with one); idle and over-age sessions and sessions that never passed their second factor or must enrol first get no widget, figure, status strip or map data and save no layout (real SessionIdleTimeoutMiddleware and Enforce2FAMiddleware); coverage matrix of the 17 listed controls in the audit report)*
- **117.142 Clearing a dashboard role default is audited like saving one** *(shipped v3.17.911 — `action: clear` on dashboard_role_default_save writes a `delete` audit row when a default existed)*
- **117.145 Data migrations use historical models (CI check)** *(shipped v3.17.911 — audit 2026-12-16 Phase 8: `core/tests/test_migration_historical_models.py` fails on any import of an app's live models inside a migration function, with file:line; the one reviewed exception (integrations 0029, decryption on an unsaved instance) is listed with its reason and fails when stale)*
- **117.146 Customer-scoped cache keys checked everywhere** *(shipped v3.17.912 — with 153.80: `core/tests/test_cache_boundaries.py` CacheInventoryTests scans the AST of every production file: each Django cache call site, module-level cache store and lru_cache must be classified with what it holds; customer- or user-scoped keys must be built from the customer / user (followed through local names, constants and key builders), install-wide keys may not sit next to a read of the viewer's customer, no lru_cache takes a request, user or customer; runtime isolation tests for the notification counts, integration strip, RMM presence, Business Overview and AI counters; register docs/optimization/CACHING.md)* — audit 2026-12-16 Phase 8: customer-keyed caching is tested for the dashboard data cache (CachedDataIsolationTests) and role/access-group navigation cache only; a general check that every cache key built from customer data includes the customer is missing
- **117.147 Failed-migration cleanup tested beyond the conditional-unique rules** *(shipped v3.17.914 — core/tests/test_failed_migration_cleanup.py: a multi-step migration failing forward at its last step or backward after a schema step, on a scratch database: nothing left and nothing recorded with transactional DDL, the partial schema the MariaDB/MySQL recovery path handles (simulated, not run on MariaDB), an irreversible step refusing before any change; every project migration mixing schema and data steps is atomic and reversible)* — audit 2026-12-16 Phase 8: RestoreLatestSchemaTests and the conditional-unique rollback were the only failed-migration cleanup tests
- **117.148 Remove the unregistered model modules** *(shipped v3.17.912 — audit 2026-12-17: `assets/domain_models.py` (`Domain`, `SSLCertificate`), `core/checklist_models.py` (`Checklist`, `ChecklistItem`) and `docs/runbook_models.py` (`Runbook` and three step/execution models) existed since v2.0.0 with no migration, no table and no importer; importing one registers models with no schema (a test did, and failed MariaDB shard 6). Removed; domains live in `customer360.CustomerDomain`, certificates in `monitoring`. `docs/ORGANIZATION_CASCADE_DELETION.md` no longer lists the two that never existed as data. A source scan fails when any class subclassing a model base is not a registered model (`core/tests/test_unregistered_models.py`))*
- **117.160 Trusted-proxy cache reads the saved proxies on a freshly booted host** *(shipped v3.17.911)* — `core/client_ip` marked its cache stale with a 0.0 timestamp; `time.monotonic()` counts from boot, so within 10 s of boot the first lookup and every reset skipped the proxies saved in Settings and the forwarded address was not used. The marker is now minus infinity. Found when the test runner froze cache lifetimes (CI runners are freshly booted); the runner (`core/testing_runner.py`) keeps per-process cache lifetimes from expiring mid-test so query-count comparisons no longer flake. Tests: `api_access/tests.py::TrustedProxyTests`, `core/tests/test_testing_runner.py::TimedCacheFreezeTests`.
- **117.144 Weekly full scans reviewed clean on main** *(shipped v3.17.910 — the Monday full-history Gitleaks and full-tree Semgrep scans had 20 and 11 unreviewed findings on main (Rem0te revision-3 contract examples on the TEST-ONLY keys, synthetic test fixtures, a docstring, a dev-only ffmpeg call, a constant DROP TABLE in vault migration 0019), each checked and recorded one by one in `.gitleaksignore` and `.github/security-exceptions.toml`. The code-scanning gate's seven high CodeQL alerts: MeshCentral's TLS context now sets a TLS 1.2 minimum explicitly; the dashboard map loads Leaflet only from this site's /static/ .js/.css files (no longer any same-origin path, such as uploaded media); four HMAC/SHA-256 fingerprints flagged as password hashing are recorded as false positives; verified 2026-12-17: the full security workflow dispatched on main after v3.17.910 passed every job, run 50064707380)* — Follow-up 2026-12-24: run 50488964486 reported two unresolved history findings and one open code-scanning finding in the exception-document parser; the parser now uses literal comment boundaries; the history diagnostic emits only validated commit/rule/line and a path digest, and both history scanners run independently without swallowing failures. Full review and current-main verification are still pending.
- **117.149 Security & Code Quality program: public statement, standards and contributor documentation** *(shipped v3.17.911 — owner request 2026-12-17: README "Security & Code Quality" section naming only practices this repository performs, live workflow badges (build, tests, security scanning and dependency checks, CodeQL, release, licence; no coverage badge until a measured figure exists), program appendix in docs/standards/ENGINEERING_STANDARDS.md (engineering requirements, Clientst0r-specific requirements, release and coverage targets, vulnerability management, supply chain, report states, ExploitHound wording held until it is configured), docs/TESTING.md, docs/RELEASE_CHECKLIST.md, SECURITY.md practice section, CONTRIBUTING.md checklist and coverage targets, CLAUDE.md and AGENTS.md; SECURITY.md no longer implies the project scans itself with Snyk (an optional in-app integration))*
- **117.150 About page: Security & Code Quality section** *(shipped v3.17.911 — a compact section on the About page describes how the application is built and checked: automated security analysis, CVE and dependency monitoring, code quality reviews, credential protection, regression testing, performance reviews, routine security audits and AI-assisted code review, with links to the security policy, the vulnerability report form, the repository and the automated checks; it states practices only (no pass/fail status, scores, finding counts, tool names or schedules) and ends with a plain statement that no software can be guaranteed free of vulnerabilities; the administrators' Security Features page links to it)*
- **117.153 Weekly CI runs moved to the weekend and staggered** *(shipped v3.17.911 — install and upgrade Saturday 01:53, CodeQL Saturday 03:17, security.yml Saturday 06:41 (CodeQL's weekly analyses are on main before the code-scanning gate reads them), MariaDB suite Sunday 03:23, coverage Sunday 05:47, all UTC; every weekly workflow keeps workflow_dispatch; a test pins the schedule; not ready until the first weekend runs on main)*
- **117.154 Line coverage of the full test suite, weekly and on demand** *(shipped v3.17.911 — `.github/workflows/coverage.yml`: four shards on SQLite under coverage.py 7.18.0 from its own hash lock (`scripts/ci/coverage-requirements.txt`, audited with the other locks), `.coveragerc` measuring every app, config and agit8or_connect and omitting only tests, migrations, venv, static and vendored code; combined TOTAL and per-file table in the job summary, coverage.xml/json/txt kept 30 days as an artifact; local full-suite measurement 2026-12-17: 83.45% (229,594 of 275,112 lines, 15,917 tests at 4 workers, 114.5 min; reference only, the ratchet baseline must come from CI), recorded in docs/QUALITY_BASELINE.md; no coverage service or badge; first complete CI run on main 2026-12-21: run 50827398169 on v3.17.914, four shards, 16,878 tests, 0 failures, 84.01% (238,827 of 284,275 lines))* — **Audit note 2026-12-17:** the first CI run on main (50160394736) reported 53.49% because three of four shards crashed (shared-cache in-memory SQLite: "database table is locked" in a threaded test, whose unpicklable error ended the parallel pool) and `| tee` hid the failure; that figure is not a baseline. v3.17.912: coverage runs on a file test database (`SQLITE_TEST_NAME`, journal DELETE), the shard step uses pipefail and fails without Django's summary line (`scripts/ci/test_coverage_ratchet.py::RepositoryCoverageConfigTests`). Audit 2026-12-18: run 50191412518 (all four shards complete, 15,797 tests OK) measured 82.89%, but the shard script skipped every directory named docs, so the `docs` app's 280 tests never ran under coverage or on MariaDB; fixed (scripts/ci/test_shards.py now matches Django's discovery: 16,032 of 16,032 tests; `core/tests/test_ci_shards.py::TestShardsCoverEveryAppTests`). The baseline is recorded only from a run with every test. *Test isolation 2026-12-27:* The test runner clears per-worker audit failure state between tests. A regression test covers a pending failed write across the reset.
- **117.155 Coverage ratchet: no unexplained reduction** *(shipped v3.17.911 — `scripts/ci/coverage_ratchet.py` against `scripts/ci/coverage-baseline.json`: report-only (WARNING) until the first full CI run on main is recorded, then a drop of more than 0.1 points fails unless the baseline is lowered with a history entry giving the reason; arming steps in docs/QUALITY_BASELINE.md; v3.17.915: armed at 84.01% (mode enforce) from run 50827398169 on main after owner review 2026-12-21)*
- **117.156 ShellCheck and Hadolint in security.yml: no new findings** *(shipped v3.17.911 — job `shell-docker-lint`: ShellCheck 0.12.0 over every tracked `.sh` file (installers, deploy and maintenance scripts that run as root) and Hadolint 2.16.1 over both Dockerfiles, fetched with pinned SHA-256 by fetch_tool.sh and gated by scan_gate.py; existing findings (49 ShellCheck in 22 scripts, 6 Hadolint in 2 Dockerfiles, measured 2026-12-17) are baseline debt in `scripts/ci/lint-baseline.json`, one more of a rule in a file blocks; parse failures are incomplete scans, never clean; not ready until the first CI run)*
- **117.157 Burn down the ShellCheck baseline debt (49 findings in 22 shell scripts)** *(shipped v3.17.914 — 49 → 40 in v3.17.912 (SC2337 pipefail races, SC2115, SC2148), 40 → 0 now: quoting in install.sh, scripts/bootstrap_ubuntu.sh and the update script (array for the pre-compile list), read -r, exit codes tested directly, single-unit loops, unused variables, pgrep, mkdir/chmod; the AI gateway setup now reads the worker's /proc environ through sudo (the redirect ran unprivileged, so the master-key check could not fire); SC1091 / SC2024 / SC2016 accepted inline with a reason; the manual database fallback of install.sh and the invalid-sudoers removal of install_auto_update.sh, unreachable under set -e before, now run; ShellCheck baseline empty and kept empty by scripts/ci/test_scan_gate.py)*
- **117.158 Burn down the Hadolint baseline debt (6 findings in 2 Dockerfiles)** *(shipped v3.17.914 — 6 → 0: exec-form HEALTHCHECK (`/bin/sh -c`, same command), numeric USER (uid 1000 / 10001, the users the Dockerfiles create), DL3008 accepted with `# hadolint ignore=DL3008` and its reason (Debian drops superseded package versions from its mirrors, so pinned apt versions would break the build; the production base image is pinned by digest); Hadolint baseline empty)*
- **117.159 Machine-readable audit report of every security run** *(shipped v3.17.911 — final `audit-report` job in security.yml (needs every other job, always runs): `audit-report.json` artifact and job summary with repository, version, commit, date, each check's tool and pinned version and its state from PASS, FAIL, WARNING, NOT RUN, NOT APPLICABLE, UNAVAILABLE derived from the job results and per-step outcomes; skipped or cancelled is NOT RUN, never PASS; gate test counts included; `scripts/ci/audit_report.py` with unit tests; not ready until the first CI run)*
- **117.161 Measure duplicate code and gate it as a ratchet** *(moved to 153.2 and 153.5 — 2026-12-17: the duplication measurement is 153.2 (`scripts/quality/code_metrics.py`, standard library only, so no new CI dependency) and the ratchet is 153.5 (`scripts/quality/quality_ratchet.py` in security.yml); measured baseline in docs/optimization/BASELINE.md)*
- **117.162 Code-scanning alert on main after v3.17.911 fixed at the source** *(shipped v3.17.912 — CodeQL `py/bad-tag-filter` (high) on `scripts/ci/scanner_exceptions_doc.py`: the pattern that strips a comment end from a suppression reason matched `-->` but not the `--!>` form; it now matches both. Found because the code-scanning gate of a branch security run (50168509874) reads main's open alerts. Test: `core/tests/test_security_scanning.py::ScannerConfigurationTests`)*
- **117.163 "Back to the page you were on" never lands on the service worker** *(shipped v3.17.912 — 2026-12-19, owner report: choosing a customer from the company drop-down or switching to Global View showed the service worker's JavaScript. Root cause: the worker re-sent every page navigation as `fetch(request, {cache: 'no-cache'})`; a request rebuilt with options gets the worker as its referrer (Fetch spec), so the server saw `Referer: /sw.js` and "stay on page" redirected there. `static/sw.js` `navigationInit` keeps the page's referrer and policy; `core.safe_redirect.safe_referer` also refuses `/sw.js`, `/favicon.ico`, `/csp-report/`, `/static/` and `/media/`; `/sw.js` opened as a page (Sec-Fetch-Dest: document) redirects home. `core/tests/test_offline_pages.py` ServedWorkerTests (runs the worker's function in Node; fails on the old worker), `core/tests/test_safe_redirect.py` SafeNextTests, SwitchGlobalViewRedirectTests)*
- **117.164 CodeQL analyses Python in four parts on the full database** *(shipped — on main since 2026-12-25, not yet in a numbered release; passed there on push and on the weekly schedule (runs 51816161426, 51931261209, 51991519315). First proved on the development branch: run 51710869186 on 2026-12-25 passed all four parts, merged and uploaded one Python result with 224 alerts; every Python alert open on main was still in it except the one fixed here. Runs with three parts on 2026-12-25 (51691545072, 51704157598): stack-trace (about 44 minutes) and sensitive-data (9) passed, the rest ran out of memory on `py/polynomial-redos`, which records a path edge for every regular expression user input can reach (31 million, 1.2 GB), alert or not. It now has its own part, written with `--max-paths=0`: the same alerts without path steps (checked locally, 6 s and 0.4 GB). Its open findings are fixed at the source: `hardware/export.py` flattens SVG in one pass (the old patterns were quadratic on unclosed tags; output unchanged for well-formed drawings; `hardware/tests.py` FlattenSvgTests). PR #235 (merged 2026-12-25: one thread, 10 GB heap, undivided suite) also passed on main (51782566768, 229 alerts: the same 224 and the five fixed here) but took 4 h 20 min of the runner's 6-hour limit; the four parts, about 55 minutes, replace it. From v3.17.926 the single Python analysis ran out of memory on the hosted runner while writing its results (three runs; the result paths of py/stack-trace-exposure and the sensitive-data queries), so the CI check was unavailable and a local run stood in. `.github/workflows/codeql.yml` now runs four slices of the default code-scanning suite (`.github/codeql/python-part-*.qls`), each on the same full database so data flow between modules is unchanged; `python-results` checks with `scripts/ci/codeql_partition.py` that the slices are exactly the default suite (none missing or repeated), merges them with `codeql github merge-results` and uploads one `/language:python` result, so alerts, dismissals and the weekly gate's `--require-category` are unchanged. No paid runner. `core/tests/test_security_scanning.py` CodeQLPartitionTests)*
- **117.165 Review the high-severity code-scanning findings of the first full Python analysis since v3.17.926** *(shipped — on main since 2026-12-26, not yet in a numbered release. 2026-12-25: fourteen blocking findings. Twelve log lines or script outputs carried a customer or contract name, or a value CodeQL ties to the vault's `Password` model through the customer link; no password was logged. They now carry record IDs or fixed text: the import matcher, the recurring-invoice job, RMM hardware provenance, `setup.py` and the demo, benchmark and browser-run scripts. `core/tests/test_log_customer_names.py` LogCustomerNamesTests. `py/weak-sensitive-data-hashing` on the SHA-256 content checksums in `psa/models.py` and `psa/quote_options.py` (integrity checksums, not password hashes) are accepted in the exceptions register until 2027-06-11 (owner decision 2026-12-25). 2026-12-26: the full-history secret scan reported two test lines on main since v3.17.926, a synthetic value and a public API address; both are listed by commit and line in `.gitleaksignore` (owner decision). The two OpenSSF Scorecard alerts that also blocked the gate are accepted in the register (owner decision 2026-12-26): the Pillow advisory until 2027-01-22, like its existing entry, and the missing approving reviews of a one-maintainer repository until 2027-06-26; the gate now tells Scorecard entries apart from Semgrep ones. The full security check, code-scanning gate included, passed on main on 2026-12-26 (run 52011335283))*
- **117.167 Rights are checked at the customer a record belongs to** *(shipped v3.17.927 — review of reported customer-boundary issues against v3.17.926: most reported pages were already fixed; the remaining gaps needed an MSP staff account limited to some customers, or a user with roles at two customers. Closed: status pages are listed, created and managed only where the technician is an administrator of the page's customer (pages for every client need every client); invoices and quotes need the permission at the customer they are addressed to, a contract opens for customer users only with a writing membership; project, recurring-ticket, requisition and purchase-order forms and ticket changes ask for the write permission at the record's customer, not the selected one; applying a project template, moving a task, task dependencies and template edits need a write permission (they took any sign-in at the customer); SLA trends, client health, sales funnel, alert MTTA, the multi-location report and the vendor pages count only the viewer's customers, and staff without a global role see only customers whose membership grants the report's permission. Regression tests for every page named in the three advisories: `core/tests/security/test_advisory_org_targets.py`)*
- **117.168 Advisory recheck: cloud platform addresses and development keys** *(shipped v3.17.927 — the outbound request guard refuses two more platform-only addresses, 168.63.129.16 (Azure) and fd20:ce::254 (Google Cloud, IPv6), under every policy; a DEBUG run without SECRET_KEY or API_KEY_SECRET gets a random per-checkout value instead of one computed from hostname and path; regression tests for the webhook, property import, Microsoft sign-in, RMA and vehicle claims)*
- **117.171 Review Microsoft sign-in links made by e-mail match** *(shipped v3.17.927 — Users & Access → Older Microsoft links lists every account still holding a link made automatically before v3.17.688, with its access and any different Microsoft account refused for the same address; a superuser confirms (password and authenticator code) or removes each one, and removal ends the account's web and mobile sessions; a system warning stays until all are reviewed; confirm and remove failed on MariaDB until v3.17.928)*
- **117.172 Incoming security reports are checked every day** *(shipped v3.17.927 — `scripts/security/report_inbox.py` lists private advisories and security-related issues whose reporter waits for an answer (48 hours) or has had no update for 7 days; read-only, a failed check never reads as nothing waiting; a permanent rule in CLAUDE.md and AGENTS.md)*
- **117.173 Code-scanning alerts below the blocking level reviewed one by one** *(shipped v3.17.929 — about 570 open medium and low alerts were read against the code. Fixed: the password rules of Settings → Security were not applied when an administrator creates a user or resets a password, nor to a portal invitation; e-mail addresses in the change approver list, asset profile values and mobile build output were not escaped; demo data accounts had fixed passwords. The others were closed on GitHub with a reason; findings in the exceptions register stay open there until their expiry review)*
- **117.174 People pickers of change, problem and release records follow the customer** *(shipped v3.17.929 — `psa.visibility.people_for` offers and accepts MSP staff and the customer's own members as approver, assignee or release manager; every active user was listed before, including members of other customers. Vault lockdown rotation tasks use the same rule)*
- **117.179 Quote, purchase order and report PDFs escape stored text** *(shipped v3.17.930 — every stored value is escaped before it reaches ReportLab's markup in `psa/pdf.py`, `psa/po_pdf.py` and the figures of `reports/pdf_export.py`, so a signer's name or a description can't add images, links or formatting; the other PDF generators were read and already escape)*
- **117.175 Own e-mail changes are confirmed at the new address** *(shipped v3.17.930 — a user's own address change counts once a signed link sent to the new address was opened by the same signed-in user; an address of another account is refused; five links an hour; the old address is told; protected accounts keep the second-administrator approval (`accounts/email_change.py`))*
- **117.176 Mobile API follows the portal boundary for customer portal accounts** *(shipped v3.17.930 — portal accounts reach their session, tickets, shared articles and push registration only, a new endpoint is staff-only until listed; workflows need `docs_view`; only MSP staff remove a ticket's technician)*
- **117.177 REST document search matches only readable text** *(shipped v3.17.930 — `/api/documents/?search=` uses `docs.kb_visibility.text_search_q` like the web, portal and mobile searches)*
- **117.178 E-mail replies by ticket number come from people on the ticket** *(shipped v3.17.930 — a ticket number in the subject attaches a message only when the sender is on the ticket, others get a separate ticket with a note; only people on the ticket add Cc addresses; the first DMARC verdict counts; the mailbox settings `enforce_dmarc` and `spam_keyword_threshold`, read since v3.17.188 without a field, exist now (psa 0130))*
- **117.180 Mobile tickets follow each customer grant** *(shipped v3.17.931 — the mobile API reads and changes tickets only where the technician holds the permission at that customer; customer users change no status, priority or dates and get no time totals, contract hours or closure category; the customer page counts shared tickets only)*
- **117.181 Audit entries keep technician text from customer administrators and record failed sign-ins** *(shipped v3.17.931 — entry details with submitted form text are for technicians; a refused web sign-in is stored as failed)*
- **117.182 API keys never use a reveal approval; note pages are not cached** *(shipped v3.17.931 — an approval required by a classification policy refuses an API key like the entry's own flag does; secure note pages send no-store and keep decryption errors in the log; a web reveal answers 503 when its audit entry cannot be written)*
- **117.183 Phone notifications without internal note text, and none after sign-out** *(shipped v3.17.931 — the text of an internal note stays out of the push relay; signing out ends the notifications of that phone, and the last session ends all of them)*
- **117.184 Floor plan generation and property import follow the customer's AI settings** *(shipped v3.17.931 — a customer excluded from AI, or limited to local models, is refused on both pages (OPTIONAL AI))*
- **117.185 E-mail addresses are compared exactly** *(shipped v3.17.936 — a customer's own tickets, the support mailbox, portal invitations, contact lookups and authorized requesters match an address by the same characters, upper and lower case aside, also where the database collation ignores accents)*
- **117.186 Sender and copied addresses are read before names are decoded** *(shipped v3.17.936 — completes 117.178: address headers of inbound e-mail are parsed first, an unclear sender belongs to no ticket, more than one sender header is held; the mailbox page says DMARC results come from the mail server)*
- **117.166 GraphQL: user list and asset changes follow the caller's customers and record scope** *(shipped v3.17.927 — Found while rechecking the GraphQL customer boundary fixed in v3.17.593: `users` and `user(id)` returned every account to a technician limited to selected customers, and now return members of the customers they reach plus staff colleagues; `updateAsset` and `deleteAsset` checked the permission at the customer but not the record scope, and now use `can_act_on_record` like the web and REST. `api/tests_graphql_tenancy.py` covers every resolver and mutation across customers.)*
- **117.169 Authenticator seeds in old vault logs can be removed, and the vault log is private** *(shipped v3.17.927 — v3.4.6 to v3.17.606 logged TOTP seeds and updating left them in `vault.log`. `manage.py vault_scrub_logs` (`vault/log_scrub.py`) finds them in the log directory, lists the entries whose seed to replace and overwrites them with `--apply`, rotated and `.gz` copies included; the system journal and log collectors stay a documented manual step (SECURITY.md, Log Files). `vault.log` is 0640, existing files included (`config/log_handlers.py`); installers create the log directory 0750. Vault breach-check, Bitwarden-import, code and QR error logs carry the error type only, so no message can quote a value or a password's hash prefix. Regression tests added for the customer portal's access rules and for read-only members in network configuration backup)*

**Sizing:** **XL**.

</details>

---

<a id="phase-118"></a>

## Phase 118 — Threat & Exposure Assessment **(XL · P1 · security)** [in progress]
<!-- phase: ws=F area=security view=now deps="116, 117" next="118.2 data model, permissions and switches; 118.3 scoring engine" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** 116, 117  
**Next:** 118.2 data model, permissions and switches; 118.3 scoring engine


<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-11. A continuously maintained security and exposure profile for every customer, built into
Customer 360, the customer and MSP dashboards, reports, tickets, projects and quotes: what the customer has, what is
exposed and where it is hosted, which safeguards are really enforced, which threats are relevant, what is missing,
what it would cost to fix and how much risk that removes. **Higher score means higher risk** (0 minimal, 100
maximum) everywhere; an empty or insufficient assessment shows "Insufficient data", never zero. The score comes from
a deterministic, versioned engine and is kept independent of the customer health score. Works with no integration
and no AI; integrations are read-only evidence sources; no offensive scanning or probing. The module is off by
default and turning it off keeps its data. AI parts are **OPTIONAL AI**, gated by `psa_ai_enabled`. The owner's
specification, the architecture review and the requirement checklist:
[docs/threat_exposure/](threat_exposure/REQUIREMENTS.md) ([architecture](threat_exposure/ARCHITECTURE.md),
[checklist](threat_exposure/CHECKLIST.md)).

- **118.1 Architecture review, design documents and requirement checklist** *(shipped v3.17.894)* — review of what exists (Customer 360, health score, compliance and security, assets, domains, network, Microsoft 365 and RMM, backups, reports, PSA, permissions, scheduler, design system) with a reuse map; the data model, permissions, switches, background jobs, evidence model, scoring adapter and migration notes; a persistent checklist of every requirement.
- **118.2 Data model, permissions, feature switches and settings** *(shipped v3.17.894 — models, seed catalog, permissions and role defaults, switches, settings and template pages, access helper, provenance confirmation and AI adjustment decisions; audit 2026-12-15: per-template control emphasis editing (`templates/<pk>/controls/`, audited, with template copies) and the per-customer AI adjustment override form (118.16, **OPTIONAL AI**, no effect unless `psa_ai_enabled` and AI assistance are on) were already built and tested, so the item is complete)* — the `threat_exposure` app: assessments, business profile, data classification, criticality, control catalog and control assessments (12 control states, coverage, protection ladder, effectiveness kept apart from exceptions), observations, external services, findings, risk exceptions, immutable snapshots, industry templates and scoring configuration, every record bound to its customer; provenance on every answer (AI suggested, manual, customer self-reported, integration observed, technician verified) with a confirmation trail; storage for AI score adjustments; the section 27 permissions plus drafting with AI, confirming AI values and approving AI score adjustments; the module switch (off by default) and every section 27 setting; one access helper every later page uses; audit of settings and decisions.
- **118.3 Scoring engine (pure, deterministic, versioned)** *(shipped v3.17.894 — threat_exposure.scoring, model tea-2026.1, documented in docs/threat_exposure/SCORING.md; defaults are uncalibrated starting points; wired to stored records and the UI in 118.16)* — inherent and residual risk, assessment completeness and evidence confidence kept apart; category weights, normalization for not-applicable categories, critical overrides, unknown handling, provisional scores and "Insufficient data"; no double counting; "Why this score?" data; bounds for AI score adjustments enforced in the engine.
- **118.4 Business risk profile, data classification, criticality, dependencies and industry templates** *(shipped v3.17.894 — /threat-exposure/<customer>/profile/: business information with counts derived from records (locations, assets, vendor accounts, Customer 360 employee count) shown as "from records" and overridable, every data classification with all ten attributes, criticality ratings for applications, systems, locations, vendors and processes, business processes and system dependencies (stored as asset relationships, application dependencies read from Customer 360), category not-applicable requests with a separate approval, the industry template choice, template control emphasis editing and custom template copies; pre-fill of regulatory requirements from compliance enrolment; every save audited and recalculated; linked from Customer 360 in 118.16, asked in onboarding in 118.15, AI drafting in 118.26)* — templates are assessment starting points and never claim compliance.
- **118.5 External exposure inventory with per-service scores** *(shipped v3.17.894 — one record per external service with the general, hosting, network and access and external safeguard groups, linked to existing domains, DNS records, monitors, assets, locations, VLANs, vendor accounts and Customer 360 applications; network detail only with the sensitive-detail permission; safeguards with unknown, justified not-applicable and permission-gated verified states; pre-fill of certificate validity and supported software from monitors and documentation (stale or disconnected monitors never count as healthy); a per-service engine score with an expandable "why" and context-aware geo scoring; the exposure table with filtering, sorting and an audit-first CSV export; the engine adapter (threat_exposure.inputs build_inputs, threat_exposure.recalc recalculate with the AI adjustment, queue and manage.py threat_exposure_recalculate). The recalculation command is scheduled since 118.16. Shipped v3.17.905 — the service page lists its risk decisions (recorded on the service, its findings or its safeguards; `RiskException.external_service`, filled from the finding or control or chosen by hand) with "Request a decision" and the register filtered to the service; the host protection ladder (118.8) of the linked servers is shown per host and carried onto the service's "Endpoint protection on the host" safeguard on save and on the endpoint refresh, never over a person's answer and never healthy from a disconnected source)*
- **118.6 Internal network, content filtering, segmentation and the protection coverage matrix** *(shipped v3.17.894 — every save feeds the one engine adapter (threat_exposure.inputs) and queues a recalculation; category-level not applicable goes through the shared request-and-approval service; remaining: finding actions from a cell (118.17), Omada data holds no security facts to pre-fill)* — every content filtering, network infrastructure and segmentation control captured per location, network / VLAN, remote workforce or whole customer; network detail per scope (firewall manufacturer, model, firmware and support lifecycle, security subscription, IDS / IPS, default policies, rule review, logging, management, backups, redundancy, filtering ownership and review; addresses and rule notes need the sensitive-detail permission); website category policies for the specification's categories and administrator-defined ones (Allow, Block, Warn, Monitor, Restricted by group or schedule, Not applicable, Unknown), where a business-justified Allow is never a failure; the protection coverage matrix (controls × locations, networks and remote workers) with text-labelled cells (verified effective, partially effective, monitoring only, missing, failed, unknown, stale, not applicable) that open the configuration, evidence, exceptions and linked remediation; pre-fill from firewall assets and firmware checks, configuration backups and drift collection, VLAN documentation and UniFi controller data, with provenance and freshness (stale or disconnected sources never count as healthy, a person's answer is never overwritten); every save audited.
- **118.7 Identity and authentication coverage** *(shipped v3.17.894 — page /threat-exposure/<customer>/identity/: every section 7 item recorded per application, platform, account type and population with covered/total numbers and enforced / enrolled-only / available-only kept apart (enrollment alone never earns full credit); pre-fill from the stored Microsoft 365 / Entra sync (MFA coverage from conditional access, administrators, legacy authentication, device compliance, risk and location policies, phishing-resistant strength, guests) and from Phase 111 access reviews (marked as covering Clientst0r access only); a missing policy never proves MFA missing; administrators at 0 of N and privileged cloud accounts without MFA trigger the privileged-cloud override; a technician's answer is never overwritten by a refresh; MFA registration, sign-in activity and dormant or former-employee accounts are not in the synced data, so those items are recorded by hand)*
- **118.8 Endpoint and server security with protection states** *(shipped v3.17.894 — page /threat-exposure/<customer>/endpoint/: every section 8 item; the ten-step protection ladder per product and asset (installed, running, reporting and updated observed from synced RMM data, the other steps technician-set), agent check-in, definition and engine age, failed / stalled updates and pending restarts, unsupported operating systems, MDM enrollment, compliance and encryption, deny-rule software and unapproved remote support tools, open detections; install-wide freshness thresholds and escalation periods; servers with stale definitions, failed or stalled updates, a silent agent or a stopped product become finding candidates (observations) even with the product installed — 118.17 turns them into findings; disconnected or stale sources never count as healthy or raise candidates; antivirus state is read only where the RMM stores it (Datto RMM), other products are recorded by hand)*
- **118.9 Remote access inventory** *(shipped v3.17.894 — derived controls feed the one engine adapter and queue a recalculation; remaining: setting the service-scoped external exposure RDP control from the inventory (118.5))* — every remote access method (public Remote Desktop, RD Gateway, remote applications, VPN, ZTNA, RMM, remote support, unattended, vendor, administrative, personal device, cloud administrative and third-party support access) with every section 9 field, linked to external services, VPN connections, RMM connections, vendor accounts, systems and exceptions; an organization-specific approved / prohibited remote access software list; unauthorized, redundant, abandoned and undocumented tools identified from the locally held RMM software inventory as integration observations for review (never acted on or deleted; stale RMM data is marked stale); customer-wide remote access controls derived from the inventory, with confirmed unrestricted public RDP without MFA mapped to the critical override; every save audited.
- **118.10 Email security** *(shipped v3.17.894 — page /threat-exposure/<customer>/email/: every section 10 item, e-mail provider and security provider; SPF, DKIM, DMARC and DMARC enforcement per mail domain from the DNS results the scheduled domain discovery job already stores (or the documented records, which never prove absence) — no DNS query is made; legacy protocols from a conditional access block)*
- **118.11 Cloud, SaaS and data protection** *(shipped v3.17.894 — page /threat-exposure/<customer>/cloud/: every section 11 item (cloud and SaaS plus data protection); pre-fill of privileged cloud accounts with MFA, Defender alerts, guest and administrator counts from the Microsoft 365 sync and of the SaaS inventory and data classification from documentation; Microsoft Secure Score stored per tenant and shown on its own, never filling an answer or substituting for the risk score; category-level not applicable needs a justification and approval)*
- **118.12 Backup and disaster recovery** *(shipped v3.17.894 — `/threat-exposure/<customer>/backup/`: every critical system and application (servers, DR plan systems, assets critical services depend on, critical services and criticality ratings) with coverage, last backup job and last restore test side by side with source and age, RPO / RTO, recoverable yes / no / unknown; per-system answers in `BackupSystemRecord`; every listed item captured as a control with unknown always allowed and not applicable only with a justification; pre-fill from backup monitoring, Customer 360 backup and DR plans, restore tests and network configuration backups, with stale or disconnected sources never read as healthy; uncovered systems and recovery gaps listed; one confirmed unrecoverable critical system maps to the `no_recoverable_backups_critical` override; category not applicable needs a second person's approval; every save audited. Saves feed the one engine adapter and queue a recalculation. Remaining: per-system scopes are rolled up into customer-wide controls (no per-system engine scope yet), the Customer 360 link comes with 118.16; Microsoft 365 and SaaS backups have no source records to pre-fill from)*
- **118.13 Monitoring and incident response, incident timelines** *(shipped v3.17.894 — `/threat-exposure/<customer>/monitoring/`: every listed item captured as a control; pre-fill from security vendor connections, SIEM webhook endpoints, RMM and backup monitoring connections (freshness shown, stale sources never healthy), security alert rules and incident SLA policies; incident records link an existing security incident (title, severity and status read from it, never copied) or record a standalone one, and link affected applications, assets, controls, findings, tickets and before / after risk snapshots; a confirmed compromise needs `threat_verify_controls` and evidence, and while unresolved triggers the `active_compromise` override (floor 100) through `threat_exposure.resilience.engine_incidents`; timelines hold the 14 milestones, each confirmed, estimated or unverified with its evidence source, derived from the security incident without duplicates, with elapsed times labelled confirmed or estimate; every save audited; the adapter registers these incidents (`inputs.INCIDENT_SOURCES`), so a confirmed unresolved compromise sets the stored score to 100. Remaining: the Customer 360 link (118.16))*
- **118.14 Physical, third-party, human risk and governance** *(shipped v3.17.894 — `/threat-exposure/<customer>/governance/`: every listed item captured as a control, physical items per location; pre-fill from Customer 360 door access and video systems, vendor accounts with their verification state (116.41) and contract terms, the business profile's cyber insurance, compliance enrolment, security assessments and exceptions, the DR plan's continuity document and the support policy's change approval rules; `threat_exposure.resilience.governance_factors` exposes applicability facts, regulated and insured status, the review interval with its reasons and next due date, required controls and a data sensitivity floor for the adapter (contract in docs/threat_exposure/ARCHITECTURE.md section 3); category not applicable needs a second person's approval; the adapter applies the factors (unknown applicability facts filled, required controls made applicable, the data sensitivity floor, the governance summary in "Why this score?" and the next review date written to the assessment). Remaining: Clientst0r holds no training completion, phishing simulation or policy acknowledgement records, so those stay manual)*
- **118.16 Customer 360 risk section, overview summary and visuals** *(shipped v3.17.895, extended v3.17.898 — a "Threat & Exposure" Customer 360 section (`?tab=threat`) with a compact grouped sidebar of all 22 sections, each technical and organisational section linking its category page and the six decision and reporting sections (threat scenarios 118.20 and the remediation roadmap 118.21 drawn in place; findings 118.17, risk acceptance 118.22, history 118.18 and reports 118.23 opening their pages); a compact risk summary on the customer overview (residual and inherent score with band, previous score, 30-day, 90-day and 12-month changes from stored results with "—" when there is no history and a methodology-change flag, completeness, confidence, critical and high findings, overdue actions, accepted risks, unknown or unverified controls, last and next assessment, top three contributors linked to their records) that reads only the latest stored score; server-rendered SVG and HTML visuals: segmented risk gauge with uncertainty range, category risk bars with inherent ticks, 12-month trend (insufficient results are gaps, never 0), severity distribution, category heatmap, protection coverage summary linking the network matrix, completeness and evidence freshness, top contributors, significant changes and critical conditions; risk band colours as semantic tokens (design spec 1.1.0, WCAG AA checked) with text labels everywhere, a fall shown as improvement; dark and light, responsive, print view (`/threat-exposure/<customer>/overview/`); "Why this score?" from the stored explanation (category weights, controls and their contributions, evidence, scopes with the sensitive permission, overrides, confidence, model version, the AI adjustment line, recommendations); the per-customer AI score adjustment override form (OPTIONAL AI; `threat_manage_scoring`, audited, queues a recalculation); `manage.py threat_exposure_recalculate` scheduled by the core scheduler (queued customers every 15 minutes, every customer daily; idle while the module or Automated scoring is off); the portal "Security risk" page shows the final score only when customer-facing visibility is on and the user holds `threat_view_scores`. Remediation progress reads the findings lifecycle (118.17); projected risk after remediation shows the latest saved what-if plan (118.21), or an empty state when there is none)*
- **118.17 Findings and remediation lifecycle with ticket, project and quote actions** *(shipped v3.17.895, extended v3.17.898 — `/threat-exposure/<customer>/findings/` (the Customer 360 Findings section page), the findings of every customer the user may see, the finding page and a form to record findings by hand; every section 19 field and the 13 statuses; generation from stored records only (control gaps read as missing, failed, misconfigured or stale on applicable controls, triggered critical overrides, endpoint finding candidates, open remote access tool detections and critical systems confirmed unrecoverable; unknown is never a finding) in `manage.py threat_exposure_findings` on the scheduler and a "Generate" button, behind the "Automated findings" switch; one finding per dedup key and customer, updated in place, reopened when the condition returns, moved to Pending verification when the source clears it or the linked ticket closes; actions: create ticket, project or quote through the PSA records (one of each per finding, never duplicated, skipped while the native PSA is off for the customer), assign technician, schedule review, set status, request customer approval (recorded), document an exception or accept a risk (foundation RiskException; the technical score is unchanged), attach evidence (private files with the upload rules), verify remediation (threat_resolve_findings, evidence, and the source must no longer show the condition) and recalculate; automated tickets only with "Automated ticket creation" for new or reopened critical and high findings; findings that mirror a control gap, override or detection are tracking records and never counted twice in the score; every action audited. Accept and exception requests on a finding go through the customer decisions register (118.22); the Customer 360 section links the findings list (118.16). Remaining: links from the MSP dashboard (118.19) to a customer's findings)*
- **118.20 Threat scenario engine and heatmap** *(shipped v3.17.898 — the 16 scenarios of spec section 16 in a deterministic, versioned scenario model (`threat_exposure/scoring/scenarios.py`, `tea-scen-2026.1`, pure functions): likelihood and impact as 1-5 estimated ratings (labelled, never probabilities) from the stored controls' engine credit, the profile, documented exposure, open findings and unresolved incidents; inherent and residual risk (higher = more risk) floored by the critical overrides each scenario names; weakest-scope safeguards so one weak asset is never masked; unknown safeguards earn only the conservative credit and below the threshold the scenario shows Insufficient data; existing, missing and unknown safeguards, affected scopes, a plain-English explanation and a projected reduction; evaluated by recalc and stored in the ScoreResult breakdown; the scenario list and 5 x 5 likelihood x impact heatmap in the Customer 360 Threat & Exposure section and at `/threat-exposure/<customer>/scenarios/`, and a scenario page with affected systems, applications, locations, business processes, data classifications, associated findings, tickets, projects and estimated cost)*
- **118.21 What-if remediation planner** *(shipped v3.17.898 — `/threat-exposure/<customer>/planner/` to choose open findings, missing or partial controls or the recommended set and project them by re-running the pure engine on the inputs stored with the latest score (`ScoreEngineData`): current and projected score and band, reduction (one recalculation, overlaps never added up), per-category and per-scenario changes, remaining critical conditions and critical findings, labour, one-time, monthly and annual costs (threat_view_costs) and the recommended order (critical conditions first, then reduction per hour); saved plans (`RemediationPlan`) labelled projected and never mixed with real results, converting to tickets, projects and quotes through the 118.17 finding actions without duplicates; the Customer 360 Remediation roadmap section and the overview's Projected risk after remediation show the latest plan; Remediation planning switch and permissions respected. Shipped v3.17.905 — dependencies between remediations: on a saved plan a technician records which remediation waits for which (cycles refused, audited); the order keeps every item after its prerequisites, prerequisites outside the plan and cycles are shown, and the projection gives the risk after each step of the order)*
- **118.22 Risk acceptance and customer decisions** *(shipped v3.17.898 — the customer decisions register (`/threat-exposure/<customer>/acceptance/`, the Customer 360 "Risk acceptance and exceptions" section) with accepted, declined, deferred, transferred (insurance), temporary, pending, expiring, expired, revoked and rejected filters; decision requests on the existing risk exception record from a finding, a control answer or by hand (justification, compensating controls, business owner, customer representative, affected assets, supporting documents, correspondence and an expiry date that is always required); approval or rejection by a holder of `threat_accept_risk` who is not the requester; approval puts the finding in Accepted risk and flags a linked control accepted with its technical state kept, so accepting a risk never lowers the technical score and it stays visible beside the score as accepted risk; re-review with new dates, renewal as a new request, revoke and withdraw; optional customer acknowledgement in the portal behind the "Electronic acknowledgement" switch, addressed to one portal user, with the text written and reviewed by staff before it is sent and the name, time, IP address, browser and exact text (SHA-256) recorded, plus a statement that it is not legal protection or proof of compliance; `manage.py threat_exposure_maintenance` on the scheduler expires decisions past their date (the finding reopens, the expiry is audited and recorded with a history snapshot; a past-date decision reads Expired before the job runs) and sends expiry and overdue-review reminders once per date through the existing e-mail notification settings; the finding "document exception" and "accept risk" actions now create requests; every step audited. Remaining: acknowledgement documents in customer reports (118.23))*
- **118.23 Customer-facing and technical reports, PDF and quarterly business review integration** *(shipped v3.17.898 — `/threat-exposure/<customer>/reports/` (the Customer 360 "Reports" entry): seven report types (Security & Risk Assessment executive summary with page 1 and all 15 spec pages, technical assessment, findings and remediation, external exposure, risk acceptance register, quarterly business review, per-category detail) built only from stored rows (latest score result and breakdown, earlier results, findings, the foundation risk exception fields, snapshot comparisons) and frozen when generated; configurable sections, reporting period, MSP-branded, customer-branded and white-label; printable HTML and PDF through the existing ReportLab helper (`reports.pdf_export`) with band labels in colour and a falling score shown as improvement; customer-facing reports behind "Customer reports" show the final score only, no engine score, AI adjustment line, addresses, ports, host names, evidence or internal notes, findings in business language (what we found, why it matters, what protects you, what we recommend, what it costs, how it affects your risk), start as drafts and reach the portal only after a reviewer with `threat_publish_reports` releases them (withdraw keeps the report); portal list, view and PDF for users with `threat_view_scores` while customer-facing visibility is on; internal technical reports behind "Technical reports" for staff with `threat_view_details`, sensitive detail only with `threat_view_sensitive`; generating needs `threat_generate_reports`, staff PDF downloads `threat_export`, every download through `audit.guard.audited_export`; OPTIONAL AI narrative only from a stored AIDraft a staff member chose, labelled AI-drafted and shown only while AI is on; two report types registered with the existing scheduled reports (technical assessment, latest released customer report). Threat scenario, remediation roadmap and projected risk sections read the stored scenarios and the latest saved plan (118.20 / 118.21); scheduled PDFs attach the rendered report. Remaining: no QBR or monthly client-report feature exists to extend, so the QBR is a standalone report type; PDF headings are not yet kept with the following table)*
- **118.24 Integration adapter architecture, observations and conflict detection** *(shipped v3.17.898 — an adapter registry (`threat_exposure/adapters/`) that maps data existing integrations have already stored to append-only observations per control and scope (source, observed time, last successful sync, raw and normalized status, confidence, freshness, evidence reference): Microsoft 365 / Entra identity, Microsoft 365 cloud and Secure Score, RMM devices with device management, Entra device compliance and open detections, domains and DNS, website certificate monitors, backup monitoring, security monitoring sources (EDR and firewall vendor connections, SIEM endpoints, RMM and backup connections), firewalls and network configuration, remote access tools from the RMM software inventory and the Customer 360 security profile; most wrap the stage B pre-fills; no outside call and no scanning; section 18's list shown in a registry page (`/threat-exposure/settings/adapters/`, `threat_manage_scoring`) with each source available, partly available or labelled planned (OPNMGR, m0nitor, secure web gateways, vulnerability management and WAF store no data); adapters fill only unanswered or pre-filled rows and never overwrite a person's answer; a stale or disconnected source makes its controls stale (also before the next run, through the engine adapter), never healthy, and keeps the last sync time and the history; conflicts between an integration and a recorded answer or between two integrations become review tasks (`ObservationConflict`) shown on the control and in a conflicts list, cap an unverified answer's evidence confidence, and are resolved by `threat_verify_controls` (keep the answer with a reason, or accept the observation), audited, and cleared automatically when the sources agree; `manage.py threat_exposure_adapters` on the scheduler every 3 hours behind the "Integration adapters" switch (off by default) queues recalculation for customers whose observations changed; per-customer adapter status and the conflicts list in the Customer 360 Threat & Exposure section, with a "Refresh from integrations" button. Remaining: per-device EDR protection state from EDR consoles, DNS filtering, secure web gateway, e-mail security, vulnerability scanner, OPNMGR, m0nitor and WAF adapters need integrations that store such data; observations are evidence on control rows, not engine scopes per device)* Extended by Phase 119: the capability registry, connector interface and per-adapter switches (119.4), technology inventory observations beside the control observations (119.5), and enrichment, network firmware and optional peer adapters (119.24-119.26).
- **118.25 Threat intelligence correlation** *(shipped v3.17.898 — a local advisory store (vendor, product, affected version ranges or fixed version, severity, exploited-in-the-wild flag, publication and patch dates, references, optional single-customer scope) filled by staff, by a documented CSV / JSON import and from the asset vulnerability records Clientst0r already holds; defensive correlation with each customer's documented and synced inventory only (external services, asset firmware and operating systems, RMM software inventory) with the section 17 statuses (confirmed affected, potentially affected, version unknown, patch status unknown, mitigated, remediated, not affected, requires verification), a confidence and evidence per match, stale or disconnected RMM data never shown as not affected; technician-recorded statuses (audited, kept until the version changes) and a finding per match that shares the engine dedup key; matches feed the engine through `inputs.INTEL_SOURCES` (a confirmed exploited advisory on an internet-facing service raises the existing override); `manage.py threat_exposure_intel` on the scheduler re-correlates and queues recalculations; the Customer 360 "Threat intelligence" section, the MSP-wide affected customer report (publication and patch dates, exposure, inventory, safeguards, technician, deadline, ticket, verification) and the dashboard query "Customers affected by new advisories"; behind the "Threat intelligence" switch, off by default. Shipped v3.17.905 — endpoint protection states (118.8) of the asset or RMM device a match was found on are shown as existing protections (stale sources labelled) on the customer page and the affected customer report. Advisory feeds are now Phase 119 (119.6-119.8) and scanner / vulnerability management imports 119.23, counted there)* A product-name match alone never confirms: an advisory without a vendor gives at most potentially affected (audit B7, 2026-12-12). The remaining feed, multi-source advisory, catalog-based matching and vulnerability management work is Phase 119: feeds (119.6-119.8), advisory processing (119.9), correlation (119.10), scoring (119.11), reassessment (119.12) and scanner imports (119.23).
- **118.27 Optional contribution to the customer health score** *(shipped v3.17.898 — an optional Security-dimension signal of the customer health score, off by default with its own "Include Threat & Exposure" switch on the health score weights page (install default or per customer): 100 minus the latest stored final risk score (higher risk, lower health), read from the stored result without the engine; insufficient data contributes nothing and is labelled, provisional results are labelled, results older than 45 days are stale and not scored; turning it on or off is audited and shown on the next snapshot as a methodology change, not a change in health; hidden from staff without `threat_view_scores` and never in the portal summary; the threat risk score stays independent)*
- **118.15 Assessment wizard, questionnaires and portal responses** *(shipped v3.17.895 — three onboarding steps after backup monitoring (business profile and data, internet-facing applications, key security questions) and the full wizard at /threat-exposure/<customer>/wizard/ for new and existing customers: conditional sections (external applications skipped after confirming none, Microsoft 365 only with a tenant, remote access asked and "none" filed as a category not-applicable request, regulated-data requirements only with regulated data), every stage B pre-fill on start, save and resume with progress, sections assigned to several technicians, Unknown, not applicable with justification, verification, bulk set and bulk confirm, comments with private evidence files, reusable location profiles and security standards, review and approval, expiration, and customer questionnaires in the portal (switch off by default) stored as customer self-reported until a technician confirms them; every value lands in the category records, audited and recalculated; the Customer 360 entry point is 118.16)* — runs inside customer onboarding (the existing `onboarding/` flow and Customer 360 setup): asks the profile and assessment questions conditionally, pre-fills from existing records (and from AI suggestions when OPTIONAL AI is on), can be saved partly and finished later; every profile and assessment item stays editable at any time from the customer's Customer 360 profile, each edit audited, recalculated in the background and recorded in history as a posture change.
- **118.18 Historical snapshots and change tracking** *(shipped v3.17.895 — immutable `AssessmentSnapshot` rows (daily, weekly and monthly from `manage.py threat_exposure_snapshots` on the scheduler; manual, before and after remediation, quarterly business review and incident-related by hand; an after-remediation snapshot offered on verification), each storing the exact engine inputs and model (compressed, `threat_exposure.snapshot_codec`) so "Reproduce this assessment" recomputes the stored scores, the AI score adjustment field by field apart from the engine score, and what changed since the previous snapshot: previous and new score, reason, controls changed, findings opened and resolved, assets added and removed, evidence changes, model version, policy changes, technician and time; methodology told apart from posture with `scoring.compare` (weights, thresholds, rules and turning the AI score adjustment on or off are methodology); comparisons over 7, 30 and 90 days, 6 and 12 months or a custom range; `/threat-exposure/<customer>/history/` is the improvement timeline for customer meetings (customers see the final score only, while customer-facing visibility is on); retention follows the evidence retention (each customer's newest snapshot and incident-linked ones kept); nothing is stored while the module or "Historical snapshots" is off. Remaining: the history section of reports (118.23) and the Customer 360 link (118.16))*
- **118.19 MSP-wide dashboard and saved filters** *(shipped v3.17.895 — `/threat-exposure/dashboard/` under Security & Monitoring → Threat & Exposure (module and "MSP risk dashboard" switches, `threat_view_global_dashboard`): totals, assessed, without a current assessment, average residual risk, critical- and high-risk customers, improving and deteriorating customers from stored score history (a lower score is an improvement; a methodology change is labelled and not counted), critical unresolved findings, overdue remediation, expiring accepted risks, stale assessments, unverified safeguards, integration failures (stale or disconnected sources), risk distribution, most common gaps, highest-risk applications and locations (locations ranked by weighted open gaps, no location score is stored), recent significant changes; the sortable, paginated customer table with every section 23 column and an audit-first CSV export (`threat_export`); the 19 named queries over stored rows, each opening the matching customers and records; saved filters through the existing saved views; every count, list, export and search limited to the viewer's customers; pre-computed rows only with a fixed query budget. Remaining: the findings-based widgets read only the foundation fields until the findings lifecycle (118.17) and threat intelligence (118.25) fill them)*
- **118.26 OPTIONAL AI assistance** *(shipped v3.17.895 — "Generate assessment with AI" (values validated against the catalog and allowed values, citing records, stored as AI suggested; invalid output dropped and logged), confirm or reject one at a time or in bulk, AI score adjustment Suggest / Auto-apply with accept, reject, revert and background re-request of stale adjustments (manage.py threat_exposure_ai_adjust), and eleven on-demand drafts (executive summary, explanations, recommendations, documentation gaps, evidence summaries, remediation plan, QBR narrative, customer communication drafts never sent, score-change explanation, finding priorities) at /threat-exposure/<customer>/ai/, all hidden with AI off; scheduler registration of the re-request command and the "Why this score?" adjustment line (118.16, 118.17) remain)* — **OPTIONAL AI** — gated by `psa_ai_enabled` and the module's AI switches. AI drafts the business profile and assessment answers (data classification, control states and coverage, external-service details) from existing records and onboarding answers, or a full suggested assessment in one action; drafted values carry the provenance AI suggested with their source records, count in the score labelled, lower evidence confidence and keep the result provisional until a technician confirms them (one at a time or in bulk, audited); they never count as verified effective, and the engine never takes a number from AI. Selectable AI score adjustment (Off by default, Suggest, Auto-apply; per-customer override; maximum 0–25 points, default 10): a signed adjustment with a reason citing records, bounded by the engine (never below a critical-override floor, clamped 0–100), stored and shown beside the engine score and the final score, audited on every decision, dropped when stale. AI never invents evidence, marks a control verified, accepts a risk, closes a finding or sends anything to the customer.
- **118.28 Demo data, documentation, screenshots and README highlight** *(shipped v3.17.906 — the last screenshots; earlier parts: user guide `docs/THREAT_EXPOSURE.md` (Clientst0r Docs, mapped to the Threat & Exposure navigation section) with the annotated MSP dashboard figure `guide-tea-dashboard`, and the demo seed `scripts/demo/seed_tea.py` (scores from the engine at three points in time, services, findings) shipped v3.17.895; README highlight "Threat & Exposure: customer risk you can explain" (no competitor names) shipped v3.17.905; screenshots of the customer pages, wizard and portal shipped v3.17.906 — annotated figures guide-tea-customer-overview, guide-tea-wizard and guide-tea-portal in docs/THREAT_EXPOSURE.md, captured from the demo; scripts/demo/seed_ti.py makes them reproducible)*

**Sizing:** **XL**.

</details>

---

<a id="phase-151"></a>

## Phase 151 — Vault security hardening and host-proof encryption **(XL · P0 · security)** [in progress]
<!-- phase: ws=F area=security deps="111, 117" next="151.25 mobile app refusal guidance; 151.18 backup restore test and finalize; 151.23 MySQL and hardware-key tests" -->
**Status:** 🔵 In progress · **Priority:** P0 · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** 111, 117  
**Next:** 151.25 mobile app refusal guidance; 151.18 backup restore test and finalize; 151.23 MySQL and hardware-key tests


<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-12. Hardens the credential vault end to end without any external key management service, paid
subscription or mandatory third-party infrastructure: one policy and disclosure service for every channel, per-customer
envelope encryption under a locally held root key, an optional host-proof layer encrypted in the browser, security
classifications, optional hardware security keys, suspicious access detection, scoped emergency lockdown,
tamper-evident auditing and a Vault Security dashboard. Existing credentials stay readable throughout; nothing is
migrated or reclassified automatically. The owner's specification, the access path inventory (33 confirmed gaps,
ranked), the architecture, the threat model, the work packages and the review of the earlier incident-controls branch:
[docs/vault_security/](vault_security/REQUIREMENTS.md) ([inventory](vault_security/INVENTORY.md),
[architecture](vault_security/ARCHITECTURE.md), [work packages](vault_security/WORKPACKAGES.md),
[threat model](vault_security/THREAT_MODEL.md), [branch review](vault_security/CODEX_BRANCH_REVIEW.md),
[progress](vault_security/PROGRESS.md)). Host-proof protection does not cover a compromised server that serves
modified browser code or a compromised browser; this is documented, not hidden.

- **151.1 Central policy and disclosure service** *(shipped v3.17.902 — `vault/policy.py` `decide()` (identity, lockdown, reach, channel policy, suspension, approval, access rules, MFA, step-up, hardware key, reason/ticket; fails closed with `policy_unavailable` 503), `vault/classification.py` default table and stricter-of resolution, `vault/policy_state.py` adapters (live since 151.2, 151.11–151.14 landed), `gate_reveal` / `gate_portal_reveal` / `can_access_password` run on it, `disclose(access=…)` re-decides inside the audit transaction and spends single-use step-up stamps, step-up stamps record method, passkey and single-use id shipped v3.17.902; audit 2026-12-15: reclassified from the code — every check in the order is backed by live state and two-person approval counts decisions (151.12); routing the remaining paths is tracked by 151.4 and 151.9 (151.5 shipped); audit 2026-12-15 (S2): single-use step-up stamps are now spent with a unique database INSERT (`VaultStepUpClaim`, vault 0033_s2_stepup_claims) as well as in the session, so concurrent requests of one session cannot spend one stamp twice; 8-thread tests of the stamp and of the full `disclose()` path with one single-use approval (exactly one disclosure) shipped v3.17.906, [AUDIT_2026-12-15.md](vault_security/AUDIT_2026-12-15.md))* — one `decide()` for user, channel, credential and action (allow, deny, step-up or approval required, with a stable reason code); `disclose()` re-checks it inside the audit transaction; no superuser or staff shortcuts; Global View always checks the credential's own customer.
- **151.2 Security state models, generations and permissions** *(shipped v3.17.902 — state built v3.17.902: `vault/models_security.py` (policy and session generations, scoped lockdowns and targets, channel-scoped suspensions, incidents and notes, per-actor minute counters, customer touches, settings; vault 0019 also drops the unreleased codex tables, keeping their events as audit rows), `vault/generation.py` (database generation read once per request, bumped by every lockdown, suspension and settings change), `vault/counters.py` (`F()` upsert increments, window sums, distinct customers; only the actor's own activity is suspendable), `vault/policy_state.py` (lockdown / suspension queries on a per-process snapshot keyed by the generation, fail closed); `vault_security_view` / `vault_security_admin` (accounts 0081, off on every role, pending); tested with 8 threads on a file SQLite database; product callers: `decide()` (151.1), detection (151.13) and lockdown (151.14) read and bump it, and the incident, lockdown, classification, key rotation, audit integrity, security key and dashboard pages check the two permissions (audit 2026-12-15: reclassified from the code; the permission registry marks them enforced v3.17.905); `vault_export` stays unimplemented until an export exists; MySQL concurrency not run here (151.23))* — lockdown, suspension, incident and counter tables; a policy generation read once per request so every worker honours changes on the next request; new vault security view/admin and export permissions, off by default.
- **151.3 Root key store and encrypted recovery kit** *(shipped v3.17.902)* — a local root key file outside the database (0600, refused when world-readable), never in backups; passphrase-encrypted offline recovery kit (Argon2id, AES-256-GCM) with verify and restore commands. Shipped: `vault/keystore.py` (file 0600 / directory 0700 owned by the app user, fail-closed load, fingerprints, legacy mode without the file), `vault/recovery_kit.py`, `manage.py vault_keys init|status|export-recovery-kit|verify-recovery-kit|restore-kit|rotate-root` (dry run unless `--apply`; console only), `VaultRootKeyRef`/`VaultRecoveryVerification`/`VaultCryptoState` (vault 0020), exclusion from `manage.py backup`, off-host backups and pre-upgrade snapshots, system warning and Security Features entry; docs/vault_security/ROOT_KEY.md. Nothing is encrypted under the root key until 151.6; re-wrapping on rotation arrives with 151.10.
- **151.6 Envelope encryption with per-customer and per-credential keys** *(shipped v3.17.914 — format v3, key rows, record UUIDs and mixed-version reads shipped v3.17.902, new-record v3 writes off by default (switched on by the 151.18 tooling); license-key reveal call sites on `get_license_key()` (web and REST) and, shipped v3.17.914, the entry edit form no longer renders the stored license key (before: the clear key, an unaudited reveal, or a v3 record's ciphertext) — blank keeps it, a new value is written through `set_license_key()`, a checkbox removes it; converting existing records is the 151.10 engine; audit 2026-12-15 (S2): substitution tests extended to Personal-vault entries across users, Personal content copied into a credential and ciphertext copied together with its record id to another customer (all refused) v3.17.906)* — immutable record identifiers, per-customer key-encryption keys, per-credential data keys, AES-256-GCM bound to customer, record, field purpose and format; legacy formats stay readable, no silent downgrade. Shipped: `vault/crypto/` (`envelope.py` `cs0r3$` format: AES-256-GCM under HKDF-SHA256 field keys, AAD binds format, customer, record UUID, purpose and DEK version; `keys.py` customer KEKs wrapped under the root key and record DEKs wrapped under the KEK, 60 s per-process KEK cache, `enable_envelope_writes` only with ready keys and a verified recovery kit, `disable_envelope_writes` refused while v3 records exist), `VaultCustomerKey`/`VaultDataKey`, `record_uuid` + `crypto_version` on `Password` and `PersonalVault` (vault 0021, UUIDs populated in batches), model `set_*`/`get_*` dispatch, legacy value in a v3 record refused with `EncryptionDowngradeError` + audit row + critical system warning (no lazy TOTP rewrite), `Password.reencrypt_for_organization()` (fixes the crypto side of G-04), `rotate_encryption_key` and upgrade snapshots skip v3 values.
- **151.5 REST, GraphQL, mobile and browser extension paths through the policy** *(shipped v3.17.902 — every REST, GraphQL, mobile and extension vault path asks `decide()` on its channel (lockdowns, suspensions, classification limits, stable codes); REST reveal/OTP throttles shared with the web counters, read-scoped API keys refused (`api_scope_write_required`, controlled migration date + system warning, no key revoked), secrets read only after per-field audit rows, moves checked for target rights and still refused until 151.6 re-encryption, metadata audited and no-store; mobile reveal on the shared gate (approval 403 + `request_url`), secret overwrite of approval-gated entries needs an approval, asset links need `vault_edit`, inactive customers excluded; extension without staff/superuser pass, token issue with step-up, permission, navigable pin, 10/h, 90-day TTL, durable audit and MFA flag, TOTP 100/h, registrable-domain autofill, durable no-store throttled sync; tokens revoked on password change / 2FA reset; portal users refused on bearer channels. Mobile notes search removal stays with 151.17; master-password verification before extension reveal is not required yet)* — reveal throttles, write-class API scope for reveals, safe customer moves, audit before decryption, extension permissions without staff bypass, stronger extension token issue.
- **151.7 Security classifications** *(shipped v3.17.914 — built v3.17.902: `Password.classification` / `usage` / `protection` / `policy_overrides` and `VaultClassificationPolicy` (vault 0022, existing entries stay Standard), §4.2 default table with built-in Critical floors, global rows with mandatory fields, customer rows, stricter-only credential overrides, policy rows cached per policy generation (fail closed), single-administrator fallback with warning and typed confirmation, lockout check before a classification is assigned, Vault → Classifications page and per-entry Classification page (lowering needs `vault_security_admin` + identity confirmation, audited), picker on the entry form, badge; enforced for MFA, fresh authentication and REST/extension/mobile/portal reveal through `decide()` and every `disclose()` of a classified entry; shipped v3.17.914 — the web vault asks for the access reason and the ticket (number of a ticket of the entry's customer, `tickets_view` there) when a reveal, license key, secure notes, TOTP code, QR code or attachment download is refused with `reason_required` / `ticket_required`, and sends them with the retry as `X-Vault-Reason` / `X-Vault-Ticket` headers or POST fields, never in the URL (`vault/reveal_context.py`); the reason is recorded truncated and redacted on the disclosure row, the ticket as its id; so Critical (two-person approval 151.12, reason) is assignable; channels without a prompt (portal, mobile, extension, REST) refuse such entries with the stable code; bearer MFA: extension tokens (WP-02b) and now mobile tokens (`MobileAuthToken.mfa_verified`, api_mobile 0003, set only by the `auth/mfa/` sign-in, kept never gained on refresh) carry the second factor; REST API keys are long-lived and not issued from a verified session, so MFA-classified entries stay refused on the API channel (Privileged and Critical refuse the API by default anyway); notifications, export limits, hardware keys and host-proof defaults are enforced by 151.11–151.16; review wizard is 151.22)* — Standard, Sensitive, Privileged and Critical with the default policy table, global and customer policies, stricter-only credential overrides, mandatory floors, single-administrator mode with warnings.
- **151.8 Audit chain key, vault audit fields, integrity page and retention** *(shipped v3.17.914 — v3.17.902: new audit entries are sealed with a key derived from the root key file's audit key (`root:a1`; earlier entries keep the install key and still verify; no fall back once in use, sealing stops and warns instead); vault disclosure and refusal rows carry channel, action, record id, classification, authentication method, device hash, ticket, truncated redacted reason, result, correlation id, policy generation and approval id (`audit/vault_fields.py`); Audit log → Integrity page (vault security permission install-wide: last check, first broken entry, per-key counts, Verify now); warnings for an unavailable chain key and a check older than two days; retention policies per class (vault 7 years, other 30 days) that stop a clean-up at the first kept entry, shortening needs identity confirmation and is announced; root key init / restore / rotate refused when their audit row cannot be written. lockdown and approval events use `require_security_audit` (151.14 / 151.12) and, shipped v3.17.914, so do classification policy, single-administrator mode and per-entry classification changes (refused when their row cannot be written); `manage.py vault_keys rotate-audit-key [--apply]` adds a new active audit-chain key (dry run by default, earlier keys kept decrypt-only so their entries still verify, durable row before the file changes, recovery kit marked stale); audit 2026-12-15 (S2): reordering tests, external checkpoints (`manage.py audit_chain checkpoint` / `verify-checkpoint`, a rewrite re-sealed with the real key fails the kept checkpoint), a scan of every audit row and log line after every reveal flow, and the limits against a compromised server administrator in THREAT_MODEL.md shipped v3.17.906)* — audit HMAC key from the root key file, channel, authentication method, device, ticket, reason and correlation fields, verification page and warnings, retention policies, syslog forwarding through the existing targets.
- **151.4 Web, personal vault and portal paths through the policy** *(shipped v3.17.902: web reveal (password, license key, secure notes), TOTP code, QR, detail, create, edit (`edit_secret` when a secret changes), delete, reveal request and break-glass (rate limited 20/h and 10/h), approvals, the breach check (`server_use`, approval required, audited before decrypt, not counted, 30/h), My Vault detail/edit/create/delete (decided and audited without title or text) and the portal list and reveal all decided by `decide()` against the entry's own customer; lockdown 423, suspension 429, outage 503 with their own wording; shipped v3.17.914 — the portal org-admin sharing pages decide a portal `share` action (active customer administrator of the entry's own customer, only "managed by the customer's admin" entries, lockdown, suspension, classification; refusals audited), and the list pages decide every row (web vault list: a refused row is withheld without its metadata; My Vault, portal list and portal sharing list hidden under a lockdown or suspension) with bounded queries — membership memoized per request, grants prefetched, query count independent of the row count (tested))* — reveal, TOTP, QR, breach check, approvals, break-glass, personal vault and portal reveal all decided centrally; closes the personal-entry metadata leak and the ungated breach check.
- **151.9 Background, server-use and export paths; tenant isolation matrix** *(shipped v3.17.914 — `vault/server_use.py` (`ServerUse`, `server_disclose()`: lockdown, classification server-use allowance, host-proof, one durable audit row per job before any decryption) used by the scheduled breach scan and the network-config collector; password export decided per entry; Django admin shows no secrets and cannot move, reclassify or delete entries; vault attachments need reveal reach; `disclose()` requires `access=`; no-direct-decrypt guard test with a reasoned allowlist; cross-channel isolation matrix (web, portal, REST, GraphQL, mobile, extension) shipped v3.17.902; shipped v3.17.914 — every download of a file attached to a vault entry (`/files/<id>/` and `/media/…`) is decided by `decide(action='reveal_attachment')` (approval — an approval for "Download attached file" or any reveal, spent like a reveal — access rules, MFA, step-up, hardware key, reason / ticket, checkout, lockdown, suspension) and audited per file (name, size, id) before the file is opened, no-store (`vault/attachments.py`); tag list counts only the customer's entries and the viewer's own personal ones; encryption of attachment files at rest is not built: the files are read raw by the gallery, Office and backup paths and an in-place rewrite of existing files needs the 151.18 migration discipline (dry run, backup, rollback) and per-customer keys that exist only once envelope writes are on — blocked on 151.18; audit 2026-12-15 (S2): the no-direct-decrypt guard also catches a stored ciphertext column handed straight to a decrypt call (the dead vault loop in `core/secrets_management.py` removed); portal reveal and extension TOTP tested to return nothing when the audit row cannot be written v3.17.906)* — scheduled breach scans, collectors, imports, admin and exports through the policy; a test that fails on any direct decryption outside the allowlist; synthetic multi-customer isolation tests across every channel.
- **151.10 Key rotation and migration jobs** *(shipped v3.17.902 — `vault/crypto/jobs.py` job engine (`root_rewrap`, `customer_kek`, `credential_dek`, and `legacy_to_v3` for the 151.18 tooling with dry run and originals kept in `VaultLegacyCiphertext`), batches prepared outside the write lock and applied in short transactions with a conditional update and read-back decryption per item, claim token + heartbeat so two runners never commit the same batch, resume after a crash, verification pass before `complete`, `VaultKeyRotationJob` progress/rate/ETA/longest lock (vault 0027); `manage.py vault_keys rotate-customer|rotate-credential|run-job|pause-job|jobs|retire` and `rotate-root --apply` creating an unstarted re-wrap job; jobs refused unless a verified recovery kit covers the current root keys; scheduler task `vault_rotation_tick` (core 0152) runs only jobs an administrator started; Vault -> Vault Key Rotation page (install-wide `vault_security_admin` + identity confirmation); `retire` marks root, customer and record keys retired only when nothing references them, never deletes. Not run on MySQL; audit 2026-12-15 (S2): retiring a root, customer or record key now also opens (without the key cache) every key or field that replaced it and refuses, leaving the old key usable, when anything does not decrypt, v3.17.906)* — root, customer and credential key rotation as resumable batch jobs with verification after every write, progress, heartbeat recovery and retirement only after verification; keys are never deleted automatically.
- **151.11 Optional hardware security keys** *(shipped v3.17.914 — built v3.17.902: off by default (mode disabled / optional / enforced by rules; sign-in, passkeys and authenticator codes unchanged); Administration → Security → Security keys (vault security permission install-wide; changes need `vault_security_admin` + identity confirmation, audited first): approved authenticators by AAGUID with pasted PEM attestation roots, rules per user, role, customer, classification or credential with a preview of locked-out users and refusal when every administrator would be locked out; "Register a security key" (attestation direct, cross-platform, user verification required) with `packed` x5c and `fido-u2f` attestation verified against the roots with `cryptography` (chain, signature, AAGUID extension, basic constraints); synchronised passkeys never qualify; administrator approval of individual keys of models without required attestation (never one's own); approval re-checked on every use; the passkey step-up stamps the key and its hardware class and `decide()` accepts only a still-approved key on a session channel; revocation by owner or administrator (row kept, audited, owner notified); lost-key exemptions of at most 24 h approved by a second administrator (single-administrator mode: after one hour), no host-proof material touched. Audit 2026-12-15 (§6, v3.17.906): end-to-end ceremony tests through the views with a software authenticator producing real WebAuthn messages (`accounts/tests_webauthn_ceremony.py`): enrolment, hardware step-up before a vault reveal, wrong origin / RP ID / cross-origin and expired challenges refused, a captured assertion replayed against a new challenge refused, a counter regression blocks the key and ends every session, a revoked key refused, an ordinary passkey never satisfies a hardware rule, lost-key exemption by a second administrator ends at once; lost-key procedure in `docs/vault_security/RECOVERY.md`. FIDO metadata and further attestation formats shipped v3.17.914: FIDO Metadata Service BLOB imported from an uploaded file (`accounts/fido_mds.py`, `FidoMetadataBlob` / `FidoMetadataEntry`, accounts 0085): JWS signature (ES256/RS256) and x5c chain verified with `cryptography` against the metadata root the administrator gives, no network request, CRLs not fetched (stated), an older or repeated BLOB refused, a past nextUpdate imported with a warning; entries replace the previous BLOB's; approved authenticators the BLOB reports revoked or compromised are disabled at once (audited); "Approve with these roots" / "Refresh roots" through `save_authenticator`; never approves on import. `tpm` (certInfo, pubArea, attested name, AIK certificate requirements), `android-key` (key description: challenge, TEE/StrongBox, origin generated, purpose sign, not all applications) and `apple` (nonce extension) verified (`accounts/webauthn_attestation_formats.py`), then the same chain check; tested with objects built to the specification and a test CA (`accounts/tests_attestation_formats.py`). Pending (testing only): real YubiKey/FIDO2 USB and NFC keys, real TPM / Android / Apple attestation, a real MDS BLOB and the browser ceremony (no keys, devices or browser here))* — approved authenticators by AAGUID and verified attestation, administered in the UI; enforcement per user, role, customer, classification or credential; revocation, replacement and a recovery procedure that cannot touch host-proof data. Physical-key verification pending.
- **151.12 Approvals, grants, checkout and offboarding** *(partial — built v3.17.902: approvals bound to credential, requester, customer, channel and action and spent with one conditional update (20 concurrent consumers claim once), two-person approval with per-approver decisions, no self-approval for any role except the explicit single-administrator fallback (15-minute delay, reason, administrator email), configurable approval expiry, time-window approvals (one-time codes now spend an approval otherwise), time-limited grants, exclusive checkout with rotation on check-in, break-glass single use and refused for Critical by default and during lockdown with a critical incident, expiry sweep task, access review per customer and offboarding checklist with one-action revocation (approvals, grants, checkouts, extension tokens, rotation tasks); host-proof recipient revocation arrives with 151.19, MySQL locking not exercised. Audit 2026-12-15 (§6, v3.17.906): the approver rules (approve permission at the entry's customer or that customer's organisation administrator, no self-approval outside the single-administrator fallback) are now enforced inside `vault.approvals.decide_request` and `create_grant` as well as in the views, and an approver whose e-mail address is the requester's counts as the requester (`vault/tests_approvals_independence.py`: service and view refusals, immediate refusal after a grant is revoked or an approval withdrawn, break-glass single use, audited, incident and 10/h rate limit); a second account with a different address cannot be detected, documented in `docs/vault_security/RECOVERY.md`)* — approvals bound to credential, customer, user, channel and action and consumed atomically; two-person approval; time-limited grants and checkout; break-glass governed by policy; offboarding report and one-step revocation.
- **151.13 Suspicious access detection and incidents** *(shipped v3.17.914 — built v3.17.902: `vault/detection.py` rules (10 disclosures / 5 min alert, 25 / 15 min suspend, 5 customers / 5 min incident, 5 failed step-ups or host-proof unlocks / 10 min throttle + session generation bump, extension TOTP volume, unauthorized attempts, Critical after business hours, unrecognised device, break-glass emergency access) with thresholds, windows, severity and monitor / enforce mode on Vault → Security incidents → Detection (`VaultDetectionRule`, `VaultDetectionSettings`, `VaultKnownDevice`, vault 0029; seeded in monitor mode, so no install suspends anyone until an administrator enforces a rule); counters incremented in the disclosure transaction (a disclosure that cannot be counted is refused), rules evaluated after commit, one incident and one notification per burst across workers (unique dedupe key); only the actor's own disclosures and failures can suspend them, refusals are counted against whoever made them, automated server use is not counted; suspensions block disclosure actions only (sign-in, lists, metadata and approval requests keep working) and are lifted from the incident page; incidents with acknowledge, notes, resolve and reopen (audited); `vault/notify.py` push, e-mail (high and critical), `vault.incident.opened` / `.resolved` webhooks for customer-scoped incidents only, optional staff-only tickets, all off the request path and without secret values; system warning and bell count; high and critical incidents mirrored one way into Security alerts while that module is on (title, rule and a link back, no summary; resolved with the vault incident); repeat occurrences summarised in a digest at most every 15 minutes (one sender across workers); open incident count with a filtered link in the Customer 360 Security section for users holding vault security view there; `vault_detection_prune` scheduler task every 15 minutes, which also sends a due digest (core 0153); fix: policy snapshots read in a transaction that changed vault state are never cached. Monitors and device step-up shipped v3.17.914: the unrecognised-device rule in enforce mode asks a person with known devices for a fresh identity confirmation before a web reveal from an unknown device (`policy_state.new_device_step_up_required`, `decide()` step-up with a reason prefix; web channel only, tokens carry no device); new alert-only rules seeded in monitor mode (vault 0037): `rapid_copy` (copy reports from the entry page, `POST /vault/<pk>/copied/`, count only, never suspends), `privilege_change` (roles granting vault permissions, memberships, superuser and global role grants via `accounts.role_audit`), `policy_change` (classification policies, access rules, detection rules and settings, security settings, hardware-key settings, requirements and authenticators; changed field names only; disabling the rule itself still reported) and `key_change` (root key status, envelope / field writes, legacy reads off, recovery code, rotation jobs) in `vault/monitors.py`, raised after commit. MySQL not run)* — configurable rules (10 reveals in 5 minutes alerts, 25 in 15 minutes suspends, 5 customers in 5 minutes opens an incident, failed unlocks, after-hours critical access, new devices), monitor or enforce, per-actor counters without global locks, deduplicated notifications by email, in-app warning, push, webhook and optional ticket.
- **151.14 Emergency vault lockdown and console recovery** *(shipped v3.17.914 — built v3.17.902: `vault/lockdown.py`, Vault → Emergency Lockdown page and `manage.py vault_lockdown` (status, activate, recover, review, recovery-code); all eight scopes refused by `decide()` on every channel from the next request on every worker and after restarts; activation needs `vault_security_admin` for everything in scope, identity confirmed within 60 s, typed `LOCK <scope>` and an existing recovery code, and in one transaction revokes extension tokens, cancels pending and expires unused approvals, ends vault session stamps (stamped on every sign-in), opens a critical incident and writes a durable audit row; recovery only on the server console with the recovery code (Argon2id hash only, vault 0030), restores nothing and signs affected users out; review list of credentials disclosed in the 30 days before with rotation tasks; tested with a second worker process on a file SQLite database. Web recovery, detection hook and setup step shipped v3.17.914: optional web recovery of user and credentials lockdowns (ARCHITECTURE §7.4; `VaultSecuritySettings.ui_recovery_narrow`, vault 0038, off by default, switched by an installation administrator with identity confirmation and typed `ALLOW WEB RECOVERY` / `CONSOLE ONLY`, audited): a second person (not the activator, not the locked user; installation administrator for a user lockdown, vault security admin at every affected customer for credentials), identity confirmed within 60 s, reason and typed `RECOVER N`; refusals audited; console and web share `_apply_recovery` (audit names the method and person); the lockdown_recovery detection hook (`report_emergency_access`) runs for both, tested without mocks; recovery code step in the setup guide (151.22). Remaining: `/vault/hp/state/` is a stub until 151.16; rotation/migration jobs are paused only through `decide()` refusing `server_use`; MySQL not run)* — install, customer, user, credential, classification, API-only and extension-only scopes; revokes extension tokens, approvals and grants and ends unlock sessions; survives restarts; recovery from the server console with a separately held recovery code, never restoring revoked material; affected-credential review and rotation tasks.
- **151.15 AI and integration boundary** *(partial — OPTIONAL AI, v3.17.902: `vault/ai_boundary.py` enforces the allowlisted prompt builders at run time: prompt builders (ticket context, Analyze-ticket evidence, AI Troubleshoot observations, customer intelligence facts), the AI text scrub and every provider call (`gateway.call_provider`, documentation AI guard, floor plan) run with vault record decryption refused (password, secure notes, license key, TOTP seed, personal entries; integration credentials unaffected), and every outgoing prompt, evidence document, queued job payload (checked again when the worker runs it) and bug-report payload is refused when it carries a vault object, a vault storage field or vault ciphertext; the check never reads stored values, so it is no oracle. Free-text pattern redaction stays as the secondary net (no vault matching since 51.145). Gated by `psa_ai_enabled` as before. shipped v3.17.914 — integration and service credentials are refused inside the boundary too (least privilege: the sealed credential columns of integrations, connected applications, device management, backup monitoring and license sync cannot be opened by prompt builders or provider calls; AI providers authenticate with the gateway's own sealed key), and legacy v2 vault ciphertext (plain base64, no prefix) is recognised by its structure (version byte, length, canonical base64) as well as by field name; transparently decrypted settings columns are not covered (they decrypt whenever such a row is loaded); vault entries marked `usage=service` have no separate least-privilege policy yet (which job may use which entry needs an owner decision))* — allowlisted serializers for every AI entry point, no decryption of vault entries to scrub prompts, no answers that reveal whether text matches a stored secret, separate handling of integration credentials.
  - *(planned — owner decision 2026-12-20: service-credential vault entries get an explicit per-entry allowlist of the background jobs that may use them, default deny; jobs that use an entry today are bound to it automatically at upgrade so nothing stops working.)*
- **151.16 Host-proof vault core** *(partial — optional high-security mode shipped v3.17.906: entries encrypted in the browser with plain WebCrypto (`static/vault/hp/hpcrypto.js`: PBKDF2-SHA256 600 000 iterations → AES-256-GCM wrap of an ECDH P-256 private key; items AES-256-GCM under a random item key with AAD binding customer, record and key version; no library, no CDN, scripts loaded with SRI under a tighter page CSP), the server stores only ciphertext and wrapped keys (`vault/models_hostproof.py`, vault 0034); `decide()` refuses every server-side secret action on every channel with `client_side_protected` (web/REST/GraphQL/mobile/extension reveal, TOTP code and QR, export, sync, breach scans, collectors, integrations, AI) and the model readers raise; ciphertext only through `disclose()` on the web channel; protecting an existing entry clears the server copy only after the browser verified it can decrypt; new entries can be encrypted from the start; lock badge in lists. Approval-gated high-security entries open after an approved **Open high-security entry** request (v3.17.907): requests bound to `hp_fetch` on the web channel (every other binding refused for them, `hp_fetch` refused for Standard entries, break-glass refused), decided by people other than the requester (two when the policy asks), the single-use approval claimed with one conditional UPDATE inside the `disclose()` transaction after the durable audit row, the losing concurrent fetch answered 403 `approval_already_used`, the Access card offers only that binding, the page explains a missing approval (`vault/tests_hostproof_approval.py`). Design deviation recorded in ARCHITECTURE §3 (WebCrypto/PBKDF2 instead of libsodium/Argon2id). My Vault items in high-security mode and user key-pair rotation shipped v3.17.914: a new My Vault note can be encrypted in the browser from the start, an existing one protected (fetched back and verified before the server copy is deleted); owner-only, AAD scope `u<user id>`, server pages hand over to the high-security page (`vault/hostproof_personal.py`, `ProtectedPersonalItem`, vault 0037); key-pair rotation re-wraps every held item, My Vault item, recovery share and pin to a new key pair and refuses to finish while anything is missing (151.19). Real-browser run v3.17.914: `scripts/ux/hostproof_browser_run.py`, headless Chromium 145 against a local demo instance, 20/20 steps (enrol, protect and share, open, pins and key-change warning, approval-gated open requested on the entry page, approved by an administrator, opened once, second open refused, My Vault create/open, recovery kit, rotation). Extension and mobile refusal guidance shipped v3.17.926: every refused reveal / one-time code on the REST API, the extension token API and the mobile API carries a versioned `refusal` object (`vault/refusal.py`: `user_action` open_in_web / step_up / sign_in_with_mfa / request_approval / approval_pending with the caller's own request id / wait / retry_later / contact_administrator, `high_security`, fixed message, same-server `web_path`, unmet requirement names) next to the unchanged `code`; refusal logic unchanged, no secret, entry name or other customer's data in it, 404 with no guidance outside the caller's scope; REST list `high_security` flag, extension sync sends high-security entries online-only without ciphertext; the browser extension shows the specific message, a "High security" badge and a same-server "Web app" link, never a reveal (`clientst0r-extension/src/background/refusal.js`, Node tests; manual extension check documented in docs/browser-extension-api.md, not run). Remaining: the native mobile app's use of the guidance (151.25), MySQL (CI only))* — browser-side keys protected by a separate vault passphrase (Argon2id), credentials encrypted in the browser with locally hosted, pinned and checksummed libraries under a strict content security policy; the server stores only ciphertext and wrapped keys.
- **151.17 Sensitive metadata encryption and safe search** *(partial — high-security part shipped v3.17.906: notes, username and URL of a high-security entry can move into its client-side ciphertext (stored blank in clear, so never indexed or searchable); `manage.py vault_crypto_report` counts fields kept in clear and unencrypted legacy TOTP seeds (counts only); `manage.py vault_fix_plaintext_totp --apply` encrypts those seeds (dry run by default, audited, read back). Standard entries shipped v3.17.914: Vault Security → Metadata protection (install-wide `vault_security_admin`, step-up, audited) chooses whether notes are encrypted (then not searchable) and which of username, database host / name, SSH host, email server and domain are encrypted with an exact-match blind index (HMAC-SHA256 under a key derived for blind indexes, per customer and field; `vault/metadata.py`, `vault/models_metadata.py`, vault 0038); vault list, global search, REST `search` and mobile search match encrypted values only exactly and never by a substring of the ciphertext; mobile search no longer reads notes; `manage.py vault_protect_metadata` converts existing entries (dry run by default, `--apply`, `--decrypt-all`, audited, read back); `rotate_encryption_key` re-seals the values and recomputes the indexes; reversing 0038 is refused while encrypted values remain; the vault keeps no credential history, so there is none to encrypt (a test fails if a history model appears). Remaining: notes are not encrypted by default (an administrator turns it on, so an upgrade changes nothing), custom-field keys are not covered, MySQL (CI only))* — password notes encrypted by default, configurable protection for usernames and connection details with exact-match blind indexes, legacy plaintext TOTP migration, and a report of remaining unencrypted fields without values.
- **151.18 Migration tooling** *(partial — shipped v3.17.905: `vault/migration_tools.py`, `manage.py vault_migrate` and Vault → Vault Migration (install-wide `vault_security_admin`, identity confirmation, typed confirmation for the steps that change storage, audited): preflight (root key file ready and recorded, verified recovery kit covering the current keys, a backup file or successful off-host backup from the last 24 hours referenced by name/size/time/SHA-256, format counts, every value that does not decrypt today listed by record id and error class), a mandatory dry run through the job engine that writes nothing, then the switch that turns on root-key writes for new entries and integration secrets (refused before a passing preflight and dry run) and administrator-started `legacy_to_v3` / `fields_to_v3` jobs with batches, read-back verification per record, pause/resume/cancel and conflict retry; verification of every converted value; rollback that restores the kept legacy copy of every entry not changed since and lists the rest (they stay readable on v3), and re-seals integration secrets to the master key. Nothing migrates on upgrade or on its own (`VaultMigrationRun`, vault 0032). Backup restore test and finalize shipped v3.17.906 (audit 2026-12-15 §9): `manage.py vault_migrate restore-test --backup FILE [--kit KIT] [--backup-key-file F]` (`vault/restore_check.py`) authenticates the archive (Fernet + the new integrity manifest of `manage.py backup`, or the off-host segment AEAD + manifest), restores the database into a private temporary directory, puts the root key from the recovery kit (or a copy of the key file) into a temporary key directory and, in a separate process (`manage.py vault_restore_check`, `config.settings_restore_check`), unwraps every customer key and reads every legacy, envelope v3, `enc2$` and `enc3$` value back; recorded and audited, and the preflight now requires a passing restore test of the backup it relies on (24 h); `manage.py backup` writes `manifest.json` (SHA-256 per file, HMAC-SHA256 under a key derived from APP_MASTER_KEY) and `manage.py restore` refuses a changed archive (`core/backup_integrity.py`); finalize / unfinalize (page with identity confirmation and typed FINALIZE / UNFINALIZE, or console `--yes`, audited, vault 0033_s3) refuses legacy-format entries and `enc2$` values in migrated columns on read after a passing complete verification, reversible because nothing is deleted, rollback refused while finalized; `docs/vault_security/RECOVERY.md` (key-loss consequences, restore procedure). Purge of the kept legacy copies shipped v3.17.914: `purge_dry_run` / `purge_legacy_copies` (`vault/migration_tools.py`, stage `purge`, vault 0039), `vault_migrate purge-legacy --dry-run | --confirm "PURGE N"` and the Vault Migration page; refused unless finalized for 7 days with legacy reads off, no active job, a passing complete verification and a passing restore test within 24 h, and a dry run within the hour with the same count; audited (dry run, started, finished), batched deletes. Remaining: MySQL/MariaDB dumps are not restored by the restore test (needs a scratch database server; not built, not run here), so on those installs the migration preflight and the purge cannot pass)* — preflight, backup restore test, dry run, resumable idempotent batches, record count verification, finalize only after verification, rollback.
- **151.19 Host-proof sharing, rotation and recovery** *(shipped v3.17.914 — sharing shipped v3.17.906: sharing by wrapping the item key in the browser to a recipient's P-256 key (ECIES with HKDF-SHA256) only for people who may see the entry and whose listed fingerprint was used; removal stops delivery at once, keeps the record and flags re-key and rotate-at-source; re-key replaces every wrap with a new item key version; optional install recovery key generated in an administrator's browser (private half downloaded once, passphrase-protected, never on the server), per-user opt-in, resets by a second administrator under a one-time passphrase with a forced passphrase change, all audited; without recovery a lost passphrase is stated as data loss. Pins, recovery kits, M-of-N and key-pair rotation shipped v3.17.914 (`vault/hostproof_keys.py`, vault 0037): fingerprint pins (trust on first use, a MAC only the owner's unlocked key computes, so a swapped key shows as changed and a rewritten pin as altered; both block wrapping until the user compares and accepts, audited); personal recovery kit (a one-time code shown once, AES-GCM wrap of the private key, use needs step-up and a new passphrase); organisational M-of-N recovery (Shamir over GF(2^8) in the browser, shares sealed to custodians, a reset needs an open request, releases sealed to the requester, delivered once, and the threshold; the recovery key is combined only in the requester's browser); user key-pair rotation re-wrapping every held item, My Vault item, share and pin, refused while anything is missing. Tested under Node (Shamir, kits, pins, rotation), Django (`vault/tests_hostproof_keys.py`), across workers (`vault/tests_hostproof_concurrency.py`) and in the browser run (pins, kit, rotation). Remaining: the M-of-N flow has not been run in a real browser, MySQL (CI only))* — sharing by wrapping keys to verified recipient public keys with fingerprint pins and key-change warnings, removal with key rotation, personal recovery kits and optional organisational M-of-N recovery that each user opts into.
- **151.20 Vault Security dashboard** *(partial — status summary shipped v3.17.905: Password Vault → Vault Security (`vault/views_dashboard.py`, `vault/security_summary.py`), read-only, counts and states only (never a value, ciphertext, key or fingerprint): legacy or root-key mode, active key id, recovery-kit state, envelope writes, entries by encryption format (customer vault and My Vault), classification counts, service credentials, approval-required entries, policy rows, pending requests / grants / checkouts, open and high incidents, suspensions, detection rules enforcing / monitoring / off, active lockdowns by scope, recovery code, post-lockdown rotation tasks, staff without MFA, hardware-key mode and keys, audit chain verification, rotation jobs; a section that cannot be read shows unknown, never fine; install-wide viewers see everything, customer-scoped MSP viewers their customers only; constant query count. Score, password health, filters and links shipped v3.17.914: 0–100 score (`vault/scoring.py`) with the documented deductions (Decimal shares, ROUND_HALF_UP), each check passed / failed with points, explanation and fixing page / unknown (deducts nothing, coverage shown) / out of scope for customer-limited viewers; password health from stored metadata (`vault/password_health.py`: weak, expired, stale, compromised; host-proof entries unknown) and an administrator-started reuse check through the server-use policy (keyed HMAC under a per-request random key, in memory only; stores counts and entry-id groups per customer, `VaultPasswordHealthCheck`, vault 0040; within a customer only; older than 30 days = unknown); customer and classification filters, drill-down lists (metadata only, 200 rows); links from Customer 360 Security, Administration → Security and the customer security report list. Remaining: filters by technician and date; light/dark and phone-width screenshots (151.23))* — Security → Vault Security: a 0–100 vault security score (higher is better) with an explanation for every deduction, unknown metrics shown as unknown, encryption and host-proof coverage, password health, incidents, lockdowns, approvals, key rotation, recovery verification and audit integrity, with filters and drill-down.
- **151.21 Integration credentials on root-derived keys** *(shipped v3.17.905 — `vault/secret_fields_v3.py`: every `secret_fields` column (RMM/PSA credential blobs, SMTP/LDAP/OIDC, webhook and Connect secrets) reads a second format `enc3$<root kid>$…` (AES-256-GCM under HKDF-SHA256 of the root key, AAD binding the column and, for row-bound columns, the row), written only while `VaultCryptoState.field_writes` is on (off by default; switched on by the 151.18 tooling after its preflight and dry run, off again only by its rollback); a missing root key fails closed (the value stays sealed, never re-sealed or blanked); existing values move only through `fields_to_v3` jobs started by an administrator (UUID-keyed tables included), which also re-seal values after a root key rotation; `check_secrets_storage` accepts `enc3$` only under a root key the key file holds and reports format counts; `rotate_encryption_key` never rewrites `enc3$` values. The vault license key column keeps its own format)* — optional move of the existing encrypted settings and integration credentials from the application master key to keys derived from the root key file, with the same migration discipline.
- **151.22 Security setup wizard** *(partial — read-only setup guide shipped v3.17.905: Vault Security → Setup guide (`vault/views_setup.py`), twelve steps in a safe order (review encryption, root key and verified recovery kit, lockdown recovery code, MFA, classifications, approvals, detection modes, notifications, hardware keys, host-proof (not available), recovery and audit verification, final status), each with its state read from the database and links to the existing page or console command; Standard / Enhanced / Maximum Security / custom comparison marks the steps that differ and shows compatibility warnings; never performs a key operation or saves a setting (no POST), every change keeps its page's confirmation, step-up and audit. Applying profiles shipped v3.17.914 (`vault/setup_profiles.py`): the guide lists exactly what a profile or a custom selection changes (detection rule modes, rules on, incident e-mail, hardware-key mode); applying needs `vault_security_admin` install-wide, identity confirmed within 60 s and the typed `APPLY <PROFILE>`, saves only what differs in one transaction with one audit row listing every change; refused until recovery is ready (lockdown recovery code set; in root-key mode a verified kit covering the current keys); Standard never lowers the hardware-key mode and enforcing keeps its all-administrators refusal; recovery code step on the guide; validation run (key store, audit chain, unauthenticated refusal, rules, recovery code, notifications; audited, last run shown). Envelope writes stay behind the 151.18 preflight. Remaining: the host-proof step waits for 151.16)* — the 13 guided steps with Standard, Enhanced, Maximum Security and custom profiles, compatibility warnings and a recorded recovery verification before any setting that could cause permanent loss.
- **151.23 Integration, concurrency, multi-worker and browser tests** *(partial — shipped v3.17.914: real-browser run of the high-security pages (`scripts/ux/hostproof_browser_run.py`, headless Chromium 145, local demo instance with a throwaway SQLite database, synthetic data; 20/20 steps on 2026-12-20); multi-worker tests (`vault/tests_hostproof_concurrency.py`: two worker processes with four threads each on a file SQLite copy with the production options: one single-use open approval claimed exactly once of eight simultaneous fetches with one disclosure row, released recovery shares delivered once to two simultaneous collects, the metadata policy changed in one worker applied in the other without a restart), alongside the existing 20-thread approval claim and multi-process lockdown tests. Remaining: MySQL / MariaDB runs only in CI, physical security keys stay a manual check, the M-of-N recovery flow in a real browser)* — the full regression list from the specification on the real framework and database engine, including concurrent approvals and lockdown, multiple workers, and an automated browser run of the host-proof flows; physical keys remain a manual check.
- **151.24 Documentation and release** *(partial — administrator guide shipped v3.17.905: `docs/VAULT_SECURITY.md` (permissions, dashboard, setup guide and profiles, each shipped control, lockdown / recovery-kit / key-rotation runbooks, upgrade notes, limitations), linked from the Password Vault guide, docs/README.md and Upgrading and recovery; in-app Help → Password Vault → Vault Security section and search entry. Updated v3.17.914: score, password health, applying profiles, validation run, device step-up and the new monitors, web recovery of narrow lockdowns, FIDO metadata and attestation formats, the legacy-copy purge runbook (VAULT_SECURITY.md, LOCKDOWN.md, RECOVERY.md §9), Help → Password Vault, SECURITY.md verified statements (what was tested and what not). Extension API refusal codes and refusal guidance (`docs/browser-extension-api.md`) shipped v3.17.926. Remaining: host-proof, metadata encryption and migration documentation with 151.16–151.19, test results (151.23), the guide in Clientst0r Docs (needs an annotated figure captured with the screenshot tooling))* — architecture, key lifecycle, host-proof, hardware keys, classifications, monitoring, lockdown, recovery, migration, limitations and test results, plus README, SECURITY, API and extension documentation.
- **151.25 Mobile app refusal guidance** *(planned)* — the native mobile app (local builds, separate unversioned source) shows the server's refusal guidance instead of a generic error when a vault reveal is refused: read `refusal` from the 403/409/423/429/503 body of `POST /api/mobile/v1/vault/<id>/reveal/` (and secret changes); show `refusal.message`; for `user_action` open_in_web / step_up / request_approval / approval_pending open the server URL joined with `refusal.web_path` (accept only a path starting with a single `/`) in the system browser; show the pending request id for approval_pending; offer sign-in again for sign_in_with_mfa; treat unknown actions as contact_administrator; never keep any value of an entry with `refusal.high_security: true`; contract version 1 in docs/browser-extension-api.md ("Refusal guidance"). The server side shipped with 151.16 (v3.17.926).

**Sizing:** **XL**.

</details>

---


<a id="phase-119"></a>

## Phase 119 — Threat intelligence, vulnerability management and customer impact **(XL · P1 · security)** [in progress]
<!-- phase: ws=F area=security,integrations view=next deps="118, 117" next="119.3 catalog, 119.4 capability registry and safe client, 119.9 advisory processing (stage A2)" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** F. Security & Administration · **Area:** Security, Integrations · **Depends on:** 118, 117  
**Next:** 119.3 catalog, 119.4 capability registry and safe client, 119.9 advisory processing (stage A2)


<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-12. Vendor-independent threat intelligence, vulnerability management and customer impact
assessment built on Threat & Exposure (Phase 118): public advisories, exploitation data and security news are
downloaded once into a shared local store; each customer's documented, imported and synchronized technology
inventory is normalized and matched locally, so every customer that may be affected is found with its evidence,
confidence and what to verify, whatever products the MSP uses. Works with no RMM, no firewall integration, no paid
intelligence subscription, no AI and no other Agit8or product; Rem0te, OPNMGR, m0nitor and Agit8or Connect are
optional adapters on the same interface as third-party products. Integrations are read-only; nothing is probed or
scanned. Deterministic matching alone confirms a vulnerability; a confirmed vulnerability is not a compromise; a
safeguard is not a remediation. **Higher score means higher risk**; unknown is never zero. The module is off by
default and turning it off keeps its data. AI parts are **OPTIONAL AI**, gated by `psa_ai_enabled`. The owner's
specification, the audit, the requirement checklist and the provider and source matrices:
[docs/threat_intel/](threat_intel/REQUIREMENTS.md) ([audit](threat_intel/AUDIT.md),
[checklist](threat_intel/CHECKLIST.md), [providers](threat_intel/PROVIDERS.md), [sources](threat_intel/SOURCES.md)).

- **119.1 Architecture review, requirement checklist, provider and source matrices** *(shipped v3.17.905 — `docs/threat_intel/AUDIT.md` (review of the existing implementation and reuse, 2026-12-12), `CHECKLIST.md` (one row per testable requirement of sections 2-29 with its implementing id and status; 112 duplicate rows left by branch merges removed and sections 28-29 added 2026-12-15; 908 rows), `PROVIDERS.md` and `SOURCES.md`)* — the audit of what Phase 118 and the integrations already provide (one advisory store, one observation model, one scoring engine, one permission catalogue, one switch pattern), the requirement checklist (one row per testable requirement of the specification), the provider capability matrix seeded from the code and the threat intelligence source matrix with licences, terms and rate limits, under `docs/threat_intel/`; extends 118.1.
- **119.2 Shared data model, permissions, switches, scheduled tasks and settings** *(shipped v3.17.898 — every Phase 119 shared table with its constraints and indexes (`threat_exposure` 0012: intelligence sources and fetch runs, threats grouping advisories by CVE, the 118.25 advisory store extended with source, revision, status, CVE ids and CVSS and unique per source, multi-product affected entries, revisions, the product catalog with aliases, identifiers, editions, supersedence and review queue, news items, connector definitions, mapping templates and import runs, capability declarations, per-adapter settings; customer-scoped technology observations sharing the control observation vocabulary through one abstract base, asset identities and links, ownership review, triage, campaign targets, alert rules and events, watchlists and briefings, documentation gaps and verification tasks); existing advisory matches re-keyed by threat with a data migration that keeps every row and manual status; eight new `threat_*` permissions with built-in role defaults (accounts 0081, Owners access group tech_access 0014); thirteen switches, all off and effective only under "Threat intelligence", grouped on the settings page (including OPTIONAL AI on public advisory text); all nine scheduled tasks registered once (core 0150), seeded disabled and idle with the reason while switched off; the feed fetcher interface. Then remaining: the Threat Intelligence navigation section and guide come with its first page (119.13); each task's work is registered by its owning id)* *(shipped v3.17.904 — the 119.2 part is complete (navigation and guide tracked by 119.13): `ti_correlate` and `ti_reconcile` now run 119.10 / 119.12; the reassessment queue table (0017); the correlation button queues instead of running in the request)*
- **119.3 Normalized technology catalog and version comparison** *(shipped v3.17.898 — our own version comparator with no new dependency (generic as in 118.25, dotted, semantic versioning, PEP 440, rpm-like epoch:version-release, Debian, Windows builds, and FortiOS, Cisco IOS, Junos and PAN-OS vendor schemes chosen per product), range expressions (everything 118.25 accepts, lists, inclusive and wildcard ranges, structured and OSV ranges), fixed-build lists for backported fixes, and "unknown" — never "not affected" — for an unreadable version; normalization of reported product strings to catalog products through manufacturer aliases, exact, normalized and token product aliases, CPE and package URL identifiers and product names, keeping edition and build, with a confidence; fuzzy matches are suggestions only; batch resolution with one catalog read; families, editions, lifecycle state, patch supersedence chains; the Technology catalog pages (products, manufacturers, aliases, identifiers, editions, supersedence, version and resolve testers) and the review queue for unmatched and ambiguous products (map or ignore), all audited and limited to `threat_manage_catalog` for every customer; a curated seed of about 60 common products (threat_exposure 0013). Then remaining: the inventory writers (119.5) and correlator (119.10) call it; hardware models are not seeded or linked to equipment models; component and configuration-prerequisite evaluation is 119.10)* *(shipped v3.17.904 — the remaining parts: the inventory writers and the 119.10 correlator resolve through the catalog; the equipment model catalog is mirrored into hardware products with model-name and model-number aliases and end-of-life dates (`catalog/hardware.py`, run by `ti_inventory`); components and configuration prerequisites are evaluated by 119.10 (they keep a match unconfirmed until verified))* — manufacturer and product aliases, CPE and package URL identifiers, product families, editions, hardware models, firmware, build numbers, vendor-specific version schemes (generic, PEP 440, Windows builds, firmware trains), patch supersedence, backported fixes and product lifecycle; an administrator-editable catalog and a review queue for unidentified and ambiguous products.
- **119.4 Capability registry, connector interface and safe outbound client** *(shipped — shipped v3.17.898: a guarded streamed download in `core/safe_http` (SSRF guards on every redirect hop, credentials dropped on a hop to another host, byte, decompressed-size, ratio and zip member caps, content-type allowlist, private temporary directory, bounded retries with backoff, per-host token bucket, 429 Retry-After returned instead of slept on) and its threat intelligence wrapper (`threat_exposure/http.py`: generic `Clientst0r/<version>` User-Agent, encrypted credentials in headers only, ETag / Last-Modified, private hosts only when an administrator allows them, redacted errors and logs, refused under tests); the connector SDK (`threat_exposure/sources/`: connection test, pagination with checkpoints, normalization, typed errors, health) around the 119.2 fetcher interface, fetcher and record-store registration and the fetch-run lifecycle (run rows, checkpoint before / after, failure backoff, rate-limit windows, stale and failing sources never shown as current); the capability registry as data (every provider and 118.24 adapter declares its spec section 3 capabilities with an honest status, fixture tests named, "live tested" only as a recorded manual verification), existing connections discovered from local rows, per-adapter switches; built-in source definitions from the source matrix (all disabled, no SANS ISC); pages for intelligence sources (enable / disable, write-only credentials, rate-limited audited connection test, fetch runs and errors, allowed private hosts) and the capability registry. v3.17.914: `IntegrationProvider` carries `capabilities` / `capability_key` / `capability_tests` / `capability_note`, read into the registry by `sources/capabilities.sdk_declarations()` (the static declaration wins; unknown capabilities and statuses and any `live_tested` claim are dropped), the Defender alerts stub declares itself; scanner imports and generic imports declared implemented with their tests, the alert receivers' inventory capabilities added. Customer and asset mapping and per-connection synchronization are the 119.5 inventory writers. Remaining: nothing is live tested)* — every integration declares its real capabilities (customer, device, hardware, OS and software inventory, versions, firmware, patch state, vulnerability findings, protection, identity, backup, alerts and more) with an honest status (fully or partially implemented, import, generic connector, fixture tested, live tested, licensing, planned, unsupported); one interface for validation, customer and asset mapping, retrieval, pagination, normalization, errors, health, evidence, rate limits and retries over the existing provider families; existing connections discovered and reused without re-entering credentials; MSP-wide and customer connections; per-adapter switches; read-only by design; a guarded outbound client with bounded timeouts, backoff, per-source rate limits and streamed downloads; extends 118.24 and the integration SDK and delivers the 84.1 connector SDK (one SDK).
- **119.5 Unified technology inventory from internal records and existing integrations** *(shipped v3.17.898 — `threat_exposure/inventory/` writes customer-scoped `InventoryObservation` rows from stored data only (no outside call): documented assets (OS, hardware, firmware), external services, Customer 360 business applications and cloud services (manual documentation is a first-class source and technicians can add a missing product by hand), the RMM device and software inventory of every RMM connection (NinjaOne, Datto RMM, ConnectWise Automate, Atera, Tactical RMM, Rem0te as stored), device management devices and apps (Intune, Jamf, Kandji, Android Enterprise as stored), UniFi / Omada / Grandstream devices and network configuration backup firmware; every product string resolved through the 119.3 catalog (only a deterministic match sets the product; fuzzy and ambiguous names stay unidentified, lower the confidence and go to the review queue); each row with customer, asset or service, source connection and record, reported and normalized values, observed and last-sync times, confidence, freshness (documentation ages too) and verification; append-only supersession, batched writes with a flat query count; assets consolidated across sources on serial, hardware UUID, MAC, RMM / MDM / Intune ids and integration links only (never IP or host name, never across customers; two documented assets on one identifier need review); unresolved RMM / MDM ownership goes to the ownership review queue and writes nothing; disagreeing versions keep both observations, are marked conflicting with a verification task; a disconnected or failing source keeps its rows, marked stale, never current; `ti_inventory` task (incremental by source stamps, per-source switches, Refresh now only queues); pages: all customers, customer inventory, consolidated assets, product drill-down (`test_ti_inventory`). Then remaining: per-device patch and protection facts, backup server versions and Intune detected apps (119.24); parsed firewall policy and firewall management APIs (119.25); Rem0te software inventory (119.26, contract-gated); the ownership and verification queue UI (119.16); Customer 360 record panels (119.15); nothing is live tested)* *(shipped v3.17.904 — the 119.5 part is complete, the remaining items are tracked by their own ids: changed observations queue the customer's reassessment (119.12) and hardware models come from the equipment catalog (119.3))* — one normalized inventory of products and versions per asset and service, from manual documentation and Customer 360 records (first-class sources) and from every integration that already stores data (NinjaOne, Datto RMM, ConnectWise Automate, Atera, Tactical RMM, Rem0te, Microsoft Intune, Jamf, Kandji, Android Enterprise, UniFi, Omada, network configuration backups, backup monitoring); each observation with customer, asset, source record, original and normalized value, times, confidence, freshness and verification; assets consolidated across sources by strong identifiers (never by IP address or host name alone, never across customers), unresolved ownership and conflicting values sent to review; disconnected sources keep their history and never read as secure.
- **119.6 Intelligence source registry and core vulnerability feeds** *(shipped — shipped v3.17.898: five fetchers on the 119.4 connector SDK, all disabled by default and fetched only by the "Vulnerability feeds" job (`ti_feeds_vuln`, `threat_exposure/feeds/`): CISA KEV (whole catalog with ETag / Last-Modified and catalogVersion checks, delisting lowers only KEV's own flag), NVD CVE API 2.0 (full backfill by page, then `lastModStartDate` / `lastModEndDate` windows of at most 120 days with overlap; optional API key in the `apiKey` header (checked 2026-12-13); paced to NVD's 5 / 50 requests per 30 seconds; 403 / 429 back off; CPE configurations into structured affected ranges, CVSS v4.0 / 3.x / 2 with NVD's primary score first, rejected CVEs), FIRST EPSS (daily bulk file, score date checkpoint, written only for CVEs that already have a threat: score-only signals never create threats), CISA Vulnrichment (SSVC exploitation, KEV and CVSS from the CISA ADP container) and the CVE List (CVE JSON 5 delta log queue, CNA affected versions, file URLs derived from the CVE id, never taken from the log); every record goes through the 119.9 ingest; a store failure now fails the run and keeps the checkpoint; the feed job runs requested, due and left-over work (backfill, queues) within a time budget; the source pages gained administrator-defined sources (a mirror read by a registered fetcher, created disabled), "Run now" (`threat_run_sync`, queued, no outside call while the page renders), editable category, trust level and priority, and NVD's notice. Fixture tested only. Shipped v3.17.905 — SSVC automatable and technical impact (CISA ADP) and CWE ids (NVD weaknesses, CVE JSON 5 problem types) stored as advisory signals and merged onto the threat with provenance, shown on the threat page with NVD's notice when NVD supplied data. v3.17.914: CVE List baseline import from an archive the administrator supplies (`manage.py threat_intel_cvelist_baseline`, `feeds/cvelist_baseline.py`: read in place without extraction, nested `cves.zip` through a private temporary file, member path and file name must match the record id, encrypted members refused, member / size / record / compression-ratio caps, one fetch run and an audit record, checkpoint untouched, `--dry-run`). SSVC fields shipped v3.17.905. Remaining: nothing live tested)* — an extensible source registry (category, trust level, priority, polling frequency, enable per source, licence and attribution, checkpoint, health) with the free core sources: CISA Known Exploited Vulnerabilities, NIST NVD API 2.0 (incremental by last-modified date, NVD notice shown), FIRST EPSS (daily file), CISA Vulnrichment and the CVE List; downloaded locally, no customer data sent out, no paid subscription needed.
- **119.7 Ecosystem and vendor advisory feeds** *(partial — shipped v3.17.898: one connector per source, all disabled until an administrator enables them: OSV bulk ecosystem exports (zip bootstrap under the download caps, then changed records only; non-commercial and malicious-package records excluded by default), GitHub Advisory Database (date cursor, optional token), Microsoft Security Response Center (CSAF advisories with fixed builds, KB fixes and exploitation, plus CVRF update supersedence into the catalog), one CSAF / VEX reader for Red Hat, Siemens and any provider (provider metadata, directory and ROLIE distributions on the provider's own host, product tree and relationships, VEX statuses, restricted TLP skipped), CERT-EU, CISA advisories and FortiGuard PSIRT RSS as metadata with CVE ids, CERT/CC notes with vendor status, and endoflife.date lifecycle dates written into catalog products only on a deterministic mapping and never over an administrator's dates; hostile XML / JSON and oversized archives fail the run visibly and keep the stored data; fixture tests only. Shipped v3.17.905 — CSAF checksums (ROLIE hash links, else `.sha256` / `.sha512` next to the document) verified, a mismatch or unreadable checksum rejects the document, unverified documents counted in the checkpoint; vendor prioritisation: vendor sources whose vendor is in the 119.5 inventory run ahead of their priority and are flagged on the source page. Remaining: OpenPGP signatures (no OpenPGP library in the dependency set; adding one is an owner decision, 2026-12-15; still not authorized 2026-12-20), per-record OSV licence storage, more built-in vendor PSIRT definitions; nothing live tested)* — OSV and GitHub Advisories (bulk data, per-record licence kept), Microsoft Security Response Center (CVRF and CSAF, including update supersedence), CSAF and VEX providers discovered through provider metadata, CERT-EU, CERT/CC, vendor PSIRT feeds for vendors in customer inventories, and product lifecycle data from endoflife.date.
- **119.8 Security newsfeed and non-CVE threat records** *(shipped — shipped v3.17.898: RSS 2.0, RSS 1.0 and Atom news ingestion (defusedxml, conditional requests, the feed's ttl honoured, item and size caps) stored as metadata only: headline, the feed's own excerpt as sanitized text of at most 500 characters (never the full article), dates, link without tracking parameters, categories; an allowlist HTML sanitizer (`intel/sanitize.py`: no scripts, styles, frames or images, so no tracking pixels; http(s) links only); deduplication per source and item, story clustering by CVE, canonical link and headline similarity so a story told twice never counts twice; CVE ids linking stories to their threats, also when the threat arrives later; deterministic threat categories; corroborated non-CVE story clusters (two or more sources) and TAXII 2.1 / STIX 2.1 campaigns, intrusion sets, threat actors, malware families, reports and named indicators become non-CVE `TI-` threats through the 119.9 store, with industries and regions from STIX targets and name merge across collections; a read-only TAXII client with `added_after` and cursor paging, page and object caps, TLP AMBER / RED content skipped; 14 built-in news sources (all disabled; SANS ISC not built in) and custom `news_rss` / `taxii` fetchers; the `ti_feeds_news` task runs them. Shipped v3.17.905 — custom news (RSS / Atom) and TAXII sources are offered by the 119.6 "Add a source" form; the newsfeed page is 119.13. v3.17.914: STIX relationships resolved across pages and runs (`feeds/taxii.py` StixContext: bounded memory of object refs, pending relationships and markings kept in the checkpoint; late industry and region facts go to the threats through a `threat_facts` record kind and sink, so fetching never writes models; restricted markings honoured on every page). Remaining: nothing is live tested)* — RSS and Atom feeds from security publications and CERT organizations stored as metadata only (headline, short sanitized summary, dates, link, source), stories clustered with the advisories and threats they cover, custom feeds, optional TAXII 2.1 collections; non-CVE threats as records (ransomware and phishing campaigns, business e-mail compromise, MFA fatigue, identity attacks, supply-chain and vendor compromises, cloud and authentication provider incidents, malicious browser extensions, end-of-life announcements, withdrawn or defective updates, configuration recommendations, industry and regional threats, provider outages).
- **119.9 Advisory processing, multi-source merge and revision history** *(shipped v3.17.898 — the one ingest API every feed calls (`threat_exposure.intel.ingest`, idempotent per source record, batched with one transaction per batch so a failure leaves earlier batches committed and the run resumable, bounded queries per batch); one advisory per source record with one entry per affected product (vendor, product, CPE, purl, structured ranges, fixed versions, components, configurations, platform), CVSS, the source's KEV / EPSS / exploitation / ransomware / patch facts, aliases, dates, references and revision; one threat per CVE, an advisory naming several CVEs linked to every CVE threat, a no-CVE advisory grouped by alias or given its own threat and renamed or merged (matches, manual statuses, triage and news kept) once a CVE is assigned; effective threat fields with provenance and the other sources' values alongside (vendor versions over aggregators, NVD CVSS by default, known exploited raised by any source and lowered only by its own); material-change revisions with a field-level diff (affected ranges, fixed versions, severity band, exploited, rejected / withdrawn, CVE ids) while description or reference-order changes only move last seen; rejected and withdrawn threats turn their matches "withdrawn" with manual statuses and notes kept and nothing deleted; a material-change signal and hook for re-correlation (`threat_exposure` 0013; the 118.25 module became the `intel/` package with every name re-exported). Then remaining: no feed calls the ingest yet (119.6-119.8); applicable security updates and vendor mitigations are kept as remediation text and references until the catalog supersedence (119.3) and correlation (119.10) read them)* *(shipped v3.17.904 — the remaining parts: applicable security updates per affected product (`AdvisoryAffected.security_updates`, KB ids also read from remediation text) and vendor mitigations (`Advisory.mitigations`) stored without changing existing content hashes; affected products resolved to catalog products in batches (`intel/affected.py`, re-resolved after catalog edits, `resolution` exact / suggested / unmatched with a normalized vendor-product key for unresolved rows) by the correlation task)* — every advisory normalized (identifiers, products, versions, components, configurations, CVSS, EPSS, exploitation and ransomware status, dates, patches, fixed versions, mitigations, references, source confidence); several advisories per CVE and one advisory for several CVEs, merged into one threat without losing any source; updates, corrections, rejected CVEs, withdrawn advisories and revised ranges processed; an audited history of material changes; extends 118.25.
- **119.10 Customer impact correlation with explanations** *(shipped v3.17.904 — `threat_exposure/ti_impact.py` correlates each customer's current technology inventory (119.5 observations, or the 118.25 documented and synced records for a customer not inventoried yet) with advisory products resolved in the catalog: exact, family, hardware, firmware and edition relations confirm only on a deterministic product match with the vendor confirmed, fresh and non-conflicting evidence and no unchecked component or configuration prerequisite; fuzzy name matches and unknown vendors give at most potentially affected, another manufacturer never matches; installed updates and their supersedence chain remediate; insufficient, conflicting and stale evidence are told apart (`evidence_state`); every match carries an explanation (inventory record, version rule, source, exposure, access restriction, lifecycle, exploitation and EPSS, business importance, responsible technician, missing information, safeguards as context only, what to verify) with links; manual statuses kept until the version changes; customer-scoped, flat query count, idempotent; non-CVE threats correlated by product, industry and region at most as requires verification, never implying compromise; `intel.correlate_org` delegates to it (`test_ti_engine`). Remaining: AI match suggestions (119.17, OPTIONAL AI); the pages that show the explanation are 119.13-119.15)* — deterministic matching on catalog products (exact, family, version range, hardware, firmware, component and configuration) for confirmation, fuzzy and AI suggestions only as potential matches; installed updates and supersedence, exposure and access restriction, support status, documented safeguards (never treated as remediation), exploitation and business criticality; the existing statuses with insufficient, conflicting and stale evidence told apart; a human-readable explanation with links to every evidence record and what a technician should verify; non-CVE threats correlated by product, industry and region without implying compromise; batched, incremental and local; extends 118.25.
- **119.11 Risk scoring integration** *(shipped v3.17.906 — the remaining factors: model `tea-2026.3` (`intel_method` contextual) weighs, with "Risk score contribution" on, the customer's unresolved security incidents on the scope or customer-wide (×1.25 high / critical or confirmed compromise, ×1.1 lower), the scope's data sensitivity from the Threat & Exposure business profile and data classifications (×0.9-1.2) and the affected item count (+5 % per item beyond the first, six steps), capped at 2.5, each factor a Why this score? reason; `tea-2026.2` and `tea-2026.1` snapshots keep their methods and reproduce (`test_ti_remainders::ContextScoringTests`); factor values are uncalibrated defaults)* *(shipped v3.17.904 — scoring model `tea-2026.2` (stored `tea-2026.1` snapshots decode with the legacy method and reproduce): one likelihood bump per threat and scope with the strongest status (several feeds, inventory items or a finding of the same CVE never stack), weighted by `ti_scoring.signal_weight` (severity, known exploitation, proof of concept, ransomware, EPSS, network attack without authentication, high privileges, fix available for over 30 days; capped) behind the "Risk score contribution" switch; version / patch unknown and requires verification add a small bump (none in the optimistic bound, the potential bump in the pessimistic one) so missing information is never zero risk, lower evidence confidence and keep the result provisional below 60 % intelligence coverage; intelligence coverage, uncertain count and per-threat contributions with reasons in the result and the Why this score? breakdown; inherent, residual, completeness, confidence and coverage stay separate; news is not an engine input. Remaining: existing security incidents and per-threat data sensitivity are not factors; the affected asset count is shown, not weighed)* — the existing engine (new model version) weighs severity, exploitation probability, known exploitation, ransomware association, exposure, authentication, criticality, safeguards, verified mitigation, patch availability and age, evidence confidence and freshness; each threat counted once across feeds, findings and tickets; unknown versions and patch states lower coverage and confidence instead of reading as zero; inherent and residual risk, completeness, confidence and intelligence coverage kept separate; Why this score? lines and snapshots; extends 118.3 and 118.25.
- **119.12 Automatic reassessment and scheduled reconciliation** *(shipped v3.17.904 — `threat_exposure/ti_reassess.py`: a coalescing reassessment queue (`ImpactReassessment`, one row per customer plus one for threats, threat_exposure 0017) fed by the advisory ingest's material-change hook (new and revised advisories, exploitation, fixes), new customers, external services, control assessments and observations, findings and technician verification (saves), changed inventory observations from `ti_inventory` (software, firmware, updates, synchronized or disconnected sources) and the task's own detectors (threat data such as EPSS changed after correlation, evidence aged out, a remediation finding changed); `ti_correlate` (every 15 minutes) and `ti_reconcile` (daily, every active customer) process it in bounded batches with a time budget, idempotent, oldest first, and queue a score recalculation only for customers whose matches changed; the "Correlate now" button only queues; behind "Customer impact assessment" and "Automatic reassessment". Remaining: nothing is live tested on production volumes)* — targeted background reassessment when an advisory arrives or changes, exploitation becomes known, EPSS changes materially, a fix is published, a customer is onboarded, inventory, firmware, updates, external services, firewall observations or controls change, an integration synchronizes or disconnects, evidence becomes stale, a remediation ticket is resolved or a technician records verification; no full portfolio run during a page request; daily reconciliation for missed events.
- **119.13 Threat Intelligence area: overview, live newsfeed and CVE explorer** *(shipped v3.17.904 — a Threat Intelligence section (`/threat-exposure/intel/overview/`, news, explorer; `access.require_intel_perm`, 404 while off): fourteen clickable KPI cards limited to the viewer's customers, severity and status charts, active exploitation, most affected products, followed threats and feed health; the live newsfeed (threats by recency with source, CVE, known-exploited and ransomware badges, affected products, potential / confirmed customers, affected items, items to verify, remediation progress, assignee, headlines and follow / bookmark quick actions, plus a headlines view); the CVE explorer with every filter of spec 12.33-12.49, sorting, search, pagination, saved views (`core.workspace` `ti_explorer`) and an audited, formula-safe CSV export (threat_export); relevant-to-my-customers by default with an all-intelligence view; read-only aggregates from stored matches through `threat_exposure/ti_views_data.py` (the one adapter to switch to the 119.10 engine). Campaign, verification-queue, gap, health and report pages are linked by 119.16 / 119.18 / 119.28 / 119.29 as they land)* — under Security: overview with clickable KPI cards (new critical and high threats, known exploited, potentially and confirmed affected customers, affected assets, internet-facing services, missing critical patches, unverified assets, overdue and remediated items, customers with insufficient information, failed feeds, stale integrations), the live newsfeed with impact counts and quick actions, the CVE explorer, active exploitation, filters, saved views, sorting, search, pagination and exports; relevant-to-my-customers by default with an all-intelligence view; every count limited to the viewer's customers.
- **119.14 Advisory detail and triage actions** *(shipped v3.17.904 — `/threat-exposure/intel/threats/<id>/` with overview, customer impact, affected assets, exposure and safeguards, remediation, tickets, timeline, evidence and sources tabs (impact tabs only with threat_view_details and only the viewer's customers; raw evidence only with threat_view_sensitive); follow and bookmark (personal), acknowledge, investigating and assign (threat_manage_findings at the customer, or for every customer with it everywhere; the assignee must see the customer), dismiss (threat_mark_not_affected, reason required); every action audited; a dismissals page to review (by someone other than the dismisser), withdraw and see reopened ones; the 119.9 material-change hook reopens active acknowledgements and dismissals (`threat_exposure/triage.py`))* — an advisory page with overview, customer impact, affected assets, exposure and safeguards, remediation, tickets, timeline, evidence and sources tabs; follow, acknowledge, assign, investigate, bookmark and dismiss with permissions; dismissals audited, scoped and reviewable; a revision or a change in exploitation status reopens the review.
- **119.15 Customer 360 and record-page integration** *(shipped v3.17.906 — the remaining panels and drill-down: a Threat intelligence panel on Customer 360 business application pages (the application's own inventory observations and its server assets, this customer only) and the drill-down by location ("Threats by location" on the customer's threat intelligence section, a location filter in the CVE explorer limited to customers the viewer may see) (`test_ti_remainders::ApplicationAndLocationTests`); not reviewed by hand in a browser)* *(shipped v3.17.904 — a compact Threat Intelligence card on the Customer 360 overview and at the top of the customer's Threat & Exposure threat intelligence section (current and previous score, trend, new, confirmed, potential and known exploited threats, affected services and assets, missing critical patches and inventory detail, open tickets and overdue remediation, coverage, evidence freshness, last assessment), an intelligence timeline, "Why flagged" lines per match, a link to Why this score?, drill-down into the CVE explorer by customer, and panels on asset and external service pages, all staff with threat_view_details at the customer. Remaining: panels on business application pages (matches carry no application link yet) and drill-downs by location)* — a compact summary on the customer overview and a Threat Intelligence section within Threat & Exposure (current and previous score, trend, new threats, confirmed, potential and known exploited vulnerabilities, affected services and assets, missing patches and inventory, open and overdue remediation, coverage, freshness, last assessment), drill-downs, panels on asset, external service and application pages, a customer intelligence timeline, why a customer was flagged and why the score changed, and adding missing information from the advisory screen; extends 118.16.
- **119.16 Documentation gaps and verification queue** *(shipped v3.17.904 — `threat_exposure/workflows/gaps.py`: twelve gap rules over stored data (firmware, OS build, server patch information, application version, unknown endpoint protection, missing RMM association and customer-to-provider mapping, stale inventory, unverified internet-facing service, conflicting control answers, unknown backup version, missing responsible technician) raised per customer, kept idempotent, closed automatically when the information appears and never re-raised once dismissed with a reason; run after every `ti_inventory` run; per-customer coverage state (complete, reduced confidence, incomplete) shown on the pages and reports so an undocumented customer never looks safer, exposed for the 119.11 scoring; pages: all-customer gaps dashboard, customer gaps with inline firmware / OS version entry, documentation tasks, staff-only tickets through the PSA ticket service, and the verification queue (start, complete with a note, dismiss); the product and ownership review queues stay on their 119.3 / 119.5 pages (`test_ti_workflows::GapDetectionTests`). Not verified by hand in a browser)* — automatic gap detection (firmware, OS build, patch or application version missing, unknown endpoint protection, missing RMM association or provider mapping, stale inventory, unverified exposure, conflicting controls, unknown backup version, missing technician), a gaps dashboard with inline resolution and documentation tasks, the effect on coverage and confidence, and the verification queue and product and ownership review queues.
- **119.17 Intelligence alert rules and escalation** *(shipped v3.17.906 — the remaining parts: a suppression-rule list (Alerts → Rules → Suppressions: rule, condition, customer and threat criteria, a required reason and end date within 90 days, end early, counts of suppressed alerts, audited; matching alerts are recorded as suppressed) and two further channel kinds over existing channels: push (browser push and the mobile app) and text message (the configured SMS provider, recipients' profile phones, a short text without detail, only while SMS is on) (`test_ti_remainders::SuppressionTests`); not verified by hand, no live delivery tested)* *(shipped v3.17.904 — `threat_exposure/workflows/alerting.py` evaluates eight fixed conditions (known exploited on an internet-facing service, critical threat across several customers, overdue remediation, vendor compromise, unassigned affected item, missing critical inventory, failed synchronization, unavailable intelligence source) over current matches through one adapter (`workflows/impact.py`) in the `ti_alerts` task; deduplication with an occurrence count, cooldowns, per-run and per-install caps with one combined storm alert, PSA maintenance windows suppress, quiet hours hold until they end, emergency override, escalation after a delay up to three levels (named people or the on-call shift), acknowledgement (audited), history; delivery in the application (bell), e-mail (digest unless emergency), the customer's outbound webhooks and new Teams / Slack / signed webhook channels (`IntelAlertChannel`, URL and signing secret encrypted, HTTPS public addresses only through the guarded client, failures counted and shown); recipients only ever hear about customers they may see, MSP-wide alerts carry counts only; alerts projected into the event layer (source `threat_intel`); nothing executes an action (`test_ti_workflows::AlertTests`). Remaining: further channel kinds and a separate suppression-rule list; not verified by hand)* — configurable rules (known exploited on an internet-facing service, critical threat across several customers, overdue update, vendor compromise, unassigned affected asset, missing critical inventory, failed synchronization or feed) delivered in the application, by e-mail, Microsoft Teams, Slack and webhooks, with acknowledgement, escalation through on-call, deduplication, cooldowns, maintenance windows, suppression, quiet hours, emergency override, history and delivery failure monitoring; no customer notification unless explicitly configured; built on the existing event layer, digests, outbound webhooks, on-call shifts and maintenance windows.
- **119.18 Remediation campaigns and per-customer tickets** *(shipped v3.17.906 — PSA projects: one project per campaign target through the app's own PSA projects (this customer only, the campaign checklist as project tasks, the target's ticket joins it, a customer's open project for the same threat is reused, non-billable by default, needs PSA projects and the service desk on; completing it never verifies the target; per target and for every target the user may work, audited) (`test_ti_remainders::CampaignProjectTests`); not verified by hand)* *(shipped v3.17.904 — `threat_exposure/workflows/campaigns.py` and campaign pages: one campaign per threat with priority, deadline, instructions, verification checklist and a customer communication draft (never sent automatically); one target per affected customer the creator may work, refreshed on demand; per-customer staff-only tickets through the PSA ticket service holding only that customer's items (no other customer's names, assets or evidence), one per customer and threat across campaigns and findings, linked back; target workflow (acknowledge, start, complete, verify with evidence and no confirmed-affected item left, exception with reason and expiry needing threat_accept_risk, escalate, reopen, assign technician), closing the ticket never verifies; disclosure, detection, notification, acknowledgement, start, completion and verification times, exposure duration and deadline met or missed, campaign progress; the legacy vulnerability ticket stays per customer (`test_ti_workflows::CampaignTests`, `test_ti_workflows::LegacyVulnerabilityTicketTests`). Remaining: PSA projects are not used; not verified by hand)* — one campaign per threat across customers and assets with technicians, priority, deadlines, instructions, verification checklists, communication drafts, progress, exceptions, escalations and completion evidence; separate customer tickets through the existing finding actions with no other customer's names, assets or evidence and no duplicates; closing a ticket never confirms remediation without evidence; disclosure, detection, notification, acknowledgement, start, completion and verification times, exposure duration and SLA performance; fixes cross-customer content in the legacy vulnerability ticket; extends 118.17.
- **119.19 Watchlists, suggested watchlists and briefings** *(shipped v3.17.904 — private, team and every-technician watchlists (sharing needs threat_manage_watchlists for every customer) of vendors, products, operating systems, hardware models, CVEs, industries, threat categories, customers and customer groups (private lists, own customers only), critical services and technology stacks, matched on the advisories themselves so a watched product is reported without inventory; suggestions from catalog products in the viewer's own customers' inventory (no customer names or counts); immediate (next hourly `ti_briefings` run), daily and weekly briefings by e-mail (notification and digest settings respected) or the notification bell with a My briefings page (`ThreatBriefing`, threat_exposure 0017), each limited to what the recipient may see)* — watchlists for vendors, products, operating systems, hardware models, CVEs, industries, threat categories, customer groups, critical services and technology stacks; suggestions from current inventory; notifications even where inventory is incomplete; daily, weekly and immediate briefings.
- **119.20 Generic import builder** *(shipped v3.17.898 — first part: Imports pages under Threat & Exposure (sources and history, new import, mapping wizard, dry run and import result, mapping templates) behind "Threat intelligence" and "Integration adapters" and the "Manage integration adapters" permission; CSV, XLSX, JSON and XML readers with strict byte, record, column and cell caps (XLSX without macros or external links, stored values only, formulas never calculated; XML through defusedxml with document types and entities refused); uploaded files staged encrypted; sample data, mapping suggestions from column names, a fixed list of safe transforms (no code, no user-written patterns), explicit customer mapping (one customer or value by value, never guessed, only the importer's customers), asset linking only on a unique host name or serial match, validation, duplicate rows and re-imported files detected, dry run with catalog match counts, commit, row errors with a formula-safe audited CSV, reusable templates (the spec's example mapping built in), import sources that can be disabled, history limited to the viewer's customers, everything audited. Remaining: the commit writes through the 119.5 inventory writer once both are merged (until then it reports the inventory as unavailable); advisory and news targets; scheduled pickup is 119.21)* *(shipped v3.17.905 — the 119.20 part is complete: the commit writes through the merged 119.5 writer (real-writer test, no skip); "The file contains" chooses the target: technology inventory, advisories, security news or non-CVE threat records (install-wide, only for administrators holding "Manage integration adapters" for every customer) or scanner findings (119.23), each with its own field list, suggestions, validation, dry run and commit through the 119.22 adapter SDK into the advisory store (119.9), the news store (119.8) and the non-CVE threat records; scheduled file pickup stays with 119.21; not verified by hand in a browser)* — CSV, XLSX, JSON and XML imports with a visual field mapping wizard, sample preview, mapping suggestions, customer and asset mapping, safe predefined transformations (no executable code), validation, duplicate detection, dry run, results, error reports, reusable templates and history; file size limits, safe XML parsing, malicious file and formula-injection protection; builds on the existing import service.
- **119.21 Generic read-only REST and webhook connectors** *(shipped — REST pull connectors and signed webhook receivers shipped v3.17.898: administrator-defined endpoint, write-only encrypted credential (header only), static query parameters (credentials refused), page / offset / cursor / next-link pagination, fixed JSON path extraction, every hop on the allowed host through the 119.4 safe client (SSRF, private hosts only with an allowed host), POST connection test (rate-limited, audited), scheduled synchronization with backoff and run requests (`ti_connectors`); webhooks with a per-connector hashed URL token and secret, HMAC-SHA256 over timestamp and body (constant-time compare), timestamp and replay window, size cap, rate limit, audit trail without payloads; records feed the technology inventory with explicit customer rules and same-customer asset matching. v3.17.914: RSS / Atom pull as a connector kind (`connectors/rss_pull.py`, install-wide, news / advisory / threat targets, the 119.8 parser, conditional requests, item cap) and "Existing security alert receivers" (`connectors/alerts_source.py`: alerts the SIEM webhook endpoints and security vendor connections already stored become inventory, nothing fetched, a customer connector limited to its customer's receivers, incremental by alert id); the rotate button shows only for webhook connectors. Remaining: live verification)* *(shipped — advisory, news and threat targets, the 119.20 mapping engine (`mapping.map_record`: fixed JSON paths plus the fixed transforms) and the real 119.5 writer shipped v3.17.905, all through the 119.22 adapter SDK; RSS and Atom as a connector kind (`rss`) and existing SIEM and security vendor webhooks as connector sources (`alerts`, stored alerts into the technology inventory) shipped v3.17.914; live verification against real endpoints not done)* — read-only REST connectors with stored encrypted credentials, connection test, paging and scheduled synchronization, authenticated webhooks with replay protection (the webhook part of 84.2), existing SIEM and security vendor webhooks as sources, RSS and Atom; SSRF, redirect and credential-leak protection, private management endpoints only where the network access policy allows them.
- **119.22 Versioned ingestion API and adapter SDK** *(shipped v3.17.905 — `/api/threat-intel/v1/`: version, limits and schema (GET) and POST of observations (customer scoped), advisories, news and non-CVE threats (install-wide) to an "Ingestion API" source an administrator creates disabled; API keys only, limited to the new "Threat intelligence ingestion" resource with write access (unrestricted keys refused), all API key rules (Read-Only, network, audit before write, concurrency), "Manage integration adapters" at each target customer (every customer for install-wide targets), records only to customers the key reaches; strict schema (unknown keys refuse the request, nothing written; value errors refuse the record), required Idempotency-Key (same body replays the stored response, another body 409, 7-day retention), 1 MB / 500 records, per-key throttle and the shared per-source ingest limit (429 Retry-After), an ImportRun with row errors and an audit entry per call (no body stored); the adapter SDK (`threat_exposure/connectors/sdk.py`: `Adapter` base class, canonical record validation and `deliver`) used by file imports, REST and webhook connectors, the API and scanner imports; docs/threat_intel/INGESTION_API.md with tested example payloads and a standard-library client (`test_ti_ingest`); not verified by hand against a live sender)* — a stable, versioned ingestion API for inventory, observations and advisories with API key scopes and customer checks, and adapter SDK documentation with working examples for third-party developers.
- **119.23 Vulnerability scanner imports** *(partial — file import shipped v3.17.905: "Vulnerability scanner findings" target of the import builder reading Nessus v2 (.nessus) and Greenbone / OpenVAS XML reports (defusedxml, caps) and CSV exports (built-in templates for Nessus / Tenable, Qualys and Rapid7 CSV layouts; rows of one finding merged), explicit customer assignment, unique host name asset linking, `ScannerFinding` rows per customer and source (a later complete export marks missing findings as no longer reported, kept), the scanner's operating system into the technology inventory through the 119.5 writer, a customer-scoped Scanner findings page; formats implemented from public format documentation, fixture tested with synthetic files only. v3.17.914: open findings naming a CVE are 119.10 correlation evidence (`ti_impact._add_scanner_evidence`: an evidence line on the asset's match, unknown / verification / not-affected statuses raised to potentially affected — not-affected marked conflicting —, otherwise a `scanner` basis match, potentially affected while fresh (30 days) and requires verification when older; never confirmed by a scanner alone; importing findings queues the customer for reassessment). Remaining: native Tenable, Qualys, Rapid7 and Greenbone APIs — blocked (2026-12-15): need vendor accounts / API credentials to verify against, none available)* — import of exported findings from Tenable, Qualys, Rapid7 and Greenbone through the import builder (formats verified against vendor documentation, fixture tested with synthetic files); native APIs remain a backlog item until credentials are available.
- **119.24 Endpoint, identity, device management and backup enrichment** *(partial — v3.17.927 scheduled Microsoft 365 refresh accepts paging links only for the HTTPS Graph origin on the default port, without embedded credentials; shipped v3.17.905: inventory writers over data existing integrations already store, through the 119.5 writer: security products per endpoint from the 118.8 protection states (RMM, device management, asset and alert records; a disconnected source held, reading stale) and the backup product protecting each asset from backup monitoring systems a technician confirmed (suggestions never count; the providers report no versions). Blocked 2026-12-15: native EDR, identity, Defender, Intune, Google Workspace and backup APIs need verified documentation and credentials (Phase 84 connectors); v3.17.914: scheduled Microsoft 365 security refresh, opt-in ("Scheduled Microsoft 365 security refresh", off by default; `inventory/m365_refresh.py` in the `ti_inventory` task): once a day per active connection with its existing app registration, Secure Score, Conditional Access, Entra devices, Defender alerts and roles only, read-only Graph GETs, paging links off graph.microsoft.com refused, a failed endpoint keeps the stored data and is recorded, the full sync's time and documentation untouched; Entra ID devices become operating-system inventory (`m365_devices` writer). Not run against a live tenant)* — more of what existing connections already allow: per-device protection and installed software where the provider stores them, scheduled Microsoft 365 security refresh, Defender alerts, Intune device data, Google Workspace and backup product versions; native EDR, identity and security connectors come from Phase 84 (84.4-84.7) and gain the inventory capability as they land; backup and other APIs (Acronis, Datto, Cove and others) only after their official API is verified and cited.
- **119.25 Firewall and network firmware observations** *(partial — shipped v3.17.905: network appliances reported by an RMM (the network device class, or a firewall vendor such as SonicWall, Fortinet, Palo Alto, WatchGuard, MikroTik) give firmware observations with the product name stripped from the version, with fixtures for NinjaOne with Fortinet and Datto RMM with SonicWall; configuration backup (FortiGate, Cisco, MikroTik and others), UniFi / Omada controllers and documented firewall assets were already written by 119.5. Blocked 2026-12-15: firewall management APIs (FortiManager, Panorama, SonicWall NSM, Meraki, OPNsense, pfSense and others) need verified documentation and device credentials; unchanged 2026-12-20)* — firmware and model observations from network configuration backups (FortiGate, Cisco, MikroTik and others), UniFi and Omada; firewall management APIs (Fortinet, Palo Alto, SonicWall, OPNsense, pfSense and others) through the Phase 84 connectors as they land, FortiManager and Meraki only after verification; fixtures for the NinjaOne with Fortinet and Datto RMM with SonicWall acceptance cases.
- **119.26 Optional Agit8or peers: Rem0te, OPNMGR and m0nitor** *(blocked — no Agit8or Connect capability for security findings, OPNMGR or m0nitor data is agreed; v3.17.914 proposes `threat_inventory_v1` and restates `security_findings_v1` in INTEGRATION_COORDINATION.md §17; Rem0te inventory and alerts keep working through the existing pairing; nothing is called)* — the optional peers as adapters on the same interface as third-party products: Rem0te inventory and alerts already read; Rem0te security findings, OPNMGR firewall data and m0nitor monitoring data only through an agreed Agit8or Connect capability (contract coordination, never required).
- **119.27 OPTIONAL AI threat intelligence assists** *(shipped — shipped v3.17.905: five draft assists per threat and customer (`threat_exposure/ai/intel_assists.py`, `/threat-exposure/<customer>/intel/threats/<id>/ai/`, linked from a threat's Customer impact tab and campaign rows): threat summary with plain-English and technical explanation and a suggested remediation and verification checklist behind "AI on public advisory text" (only the public advisory record is sent), and a customer impact summary, missing information and a customer notification draft behind "AI processing" (that one customer's matches, also needs View customer impact); both off by default and gated by `psa_ai_enabled` and AI assistance; through the existing AI layer (customer AI policy, exclusion, model profile, budget, secret scrub, redaction, untrusted-content envelope, output filter, citations checked against the facts), `threat_ai_generate`, POST only, audited, stored as drafts that are never sent and never change a match, finding, ticket or score; fixture-tested with the AI client mocked. v3.17.914: related advisories and product mapping / category suggestions (public advisory text only, `intel_public_ai_enabled`), and customer-wide executive summaries and weekly briefings (one customer's matches, `intel_ai_enabled`; Customer-wide drafts page `/threat-exposure/<org>/intel/ai/`, POST only, `threat_ai_generate`); same AI layer, drafts only, tested with a fake provider. Remaining: not verified against a live AI provider)* — **OPTIONAL AI**, gated by `psa_ai_enabled`: summaries, plain-English and technical explanations, customer impact summaries, suggested product mappings, categories, remediation checklists and verification steps, missing information, notification drafts, executive summaries, weekly briefings and related advisories, through the existing AI gateway, redaction, customer isolation and usage tracking; no private inventory sent by default; external text treated as untrusted; AI never confirms, closes, changes or overrides evidence; everything works without it.
- **119.28 Threat intelligence reports, QBR sections, exports and portal visibility** *(shipped v3.17.906 — chart images in the PDF reports: bar charts drawn with the ReportLab graphics the PDF builder already uses (no outside asset), each bar labelled with its value, for current threats, age of open threats, remediation deadlines and the last 90 days; `reports.pdf_export` accepts a `chart` on any table entry (`test_ti_remainders::ReportChartTests`); not verified by hand)* *(shipped v3.17.904 — nine report sections (summary, known exploited, internet-facing exposure, outstanding critical patches, campaigns and SLA, vulnerability ageing, before-and-after history, vendor risk, inventory completeness, integration coverage and gaps) in a new "Threat intelligence" report type with customer and internal audiences (customer versions drop inventory labels and evidence) and as optional QBR sections; a scheduled technical report; MSP-wide report page across the customers you may see with ageing distribution and coverage; CSV and spreadsheet exports (formula-safe, `core/xlsx_safe.py`) audited before they run; PDF through the existing report builder; portal page of current advisories and remediation work, off by default, only with customer visibility and the portal switch, only the signed-in customer (`test_ti_workflows::ReportTests`, `test_ti_workflows::PageTests`). Remaining: chart images in the PDF reports; not verified by hand)* — MSP-wide and customer reports (known exploited, internet-facing exposure, outstanding critical patches, campaigns, vulnerability ageing, SLA, history, vendor risk, inventory completeness, integration coverage, gaps, risk improvement) with charts and before-and-after comparisons, PDF, CSV and spreadsheet exports, technical and customer-facing versions, QBR integration and optional customer portal visibility; extends 118.23.
- **119.29 Intelligence health, retention and performance** *(shipped v3.17.905: Intelligence Health page (`/threat-exposure/intel/health/`, `threat_exposure/ti_health.py`, stored rows only): per-source state never shown as current when stale, failing, rate limited or never synchronized, last successful and attempted update, records imported, updated and failed, recent runs and API errors (redacted), rate limit state, processing backlog (queued reassessments, imports, unmatched products), the threat intelligence scheduled tasks, integration failures limited to the viewer's customers, retention, and a banner that a source problem never means a customer is unaffected; configurable retention (`ti_retention` task / `threat_intel_retention`, four periods in module settings, bounded SQLite-friendly batches, newest 20 fetch runs per source and newest revision per advisory kept, customer evidence never pruned, `--dry-run`); retention indexes (threat_exposure 0019_ti_ops); a page budget and a 3000-item large-inventory correlation test with a flat query count; cached dashboard results and configurable concurrency shipped v3.17.906 (`test_ti_remainders::DashboardCacheTests`, `::JobConcurrencyTests`): the overview's aggregates are cached per viewer scope for at most the configured seconds (default 300, 0 = off) and dropped in every worker after any intelligence task or changed correlation; at most the configured number of intelligence jobs run at once (default 2, one of each kind, expiring database leases))* — an intelligence health page (last successful and attempted update, records imported, updated and failed, API errors, rate limit state, stale sources, backlog, integration failures, unmatched products), configurable retention, cached results and a large-inventory performance test; a failed source never implies a secure customer.
- **119.30 Demo data, mixed-vendor acceptance test, documentation and screenshots** *(shipped — shipped v3.17.905: `manage.py seed_threat_intel_demo` (`threat_exposure/demo_intel.py`: seven invented customers — manual documentation, NinjaOne, Datto RMM, Rem0te, CSV import, an unaffected product, insufficient information — and the synthetic advisory CVE-2099-0001 through the real inventory, ingest, correlation, scoring and campaign; `--reset`), the end-to-end mixed-vendor acceptance test over the same data (inventory → correlation → scoring → campaign → report, statuses, evidence and isolation; fixture data, no live integration), and the Threat Intelligence chapter of the Threat & Exposure guide (setup, sources, inventory, pages, health, retention, OPTIONAL AI, demo data, permissions, troubleshooting; the navigation section is mapped to it). Screenshots shipped v3.17.906: annotated figures of the Intelligence Overview, Live newsfeed, CVE explorer, a threat's page, Intelligence Health and a remediation campaign in the guide, captured in Chromium from the seeded demo (scripts/demo/seed_ti.py; the pages rendered and every annotated element was found, no interaction tested). v3.17.914: administrator guide (docs/threat_intel/ADMIN_GUIDE.md: switches, scheduled tasks, sources and the CVE List baseline import, permissions, the Microsoft 365 refresh, OPTIONAL AI, health and retention), integration setup guide (docs/threat_intel/INTEGRATION_SETUP.md: every inventory source, imports, scanner evidence, connector kinds, peers and known gaps), the existing ingestion API guide linked as the API guide, and a README highlight with verified statements only)* — synthetic demonstration data, the end-to-end mixed-vendor acceptance test (manual documentation, NinjaOne, Datto RMM, Rem0te, CSV import, an unaffected product and insufficient information), user, administrator, integration setup, API, permissions, scoring and troubleshooting documentation, screenshots and the README highlight once functional.

**Sizing:** **XL**.

</details>

---

<a id="release-history"></a>

<a id="phase-152"></a>
## Phase 152 — Operations dashboard redesign **(XL · P1 · usability)** [in progress]
<!-- phase: ws=I area=usability deps=67 -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability · **Depends on:** 67


<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-15 with a mockup. Redesigns the existing dashboard (no second dashboard): a 24-column grid of
draggable, resizable widgets saved per user on the server, a restored client locations map, a compact Needs Attention
list, client health and today's schedule, five KPI cards, a personalised daily summary, a compact integration status
strip with management portal links, and a simplified collapsible navigation that keeps every existing page reachable.
Every widget reads the installation's own records through the existing permission-scoped queries; nothing is
hard-coded or sampled, and missing information shows as unknown or empty. Works standalone, with no optional
integration required.

- **152.1 Dashboard layout engine** *(shipped v3.17.907 — GridStack 14.1.1 vendored; schema v2 in UserProfile.dashboard_layout_v2 with server-side validation (core/dashboard_layout.py); v1 layouts upgraded in memory and never rewritten, retired keys reported, 'g_map' is the map widget again; Global View and customer layouts apart; role defaults accept v2; widget contract registry for the D2–D4 modules)* — 24-column draggable, resizable grid (GridStack, vendored), schema v2 (x, y, w, h, visibility, widget settings, KPI order, responsive layouts, version), server-side validation, backward-compatible upgrade of saved layouts, separate Global View and customer layouts, role defaults, one-click recommended layout
- **152.2 Edit mode** *(shipped v3.17.907 — Customise: drag by grip, resize, add, remove, restore, full screen, per-widget options menu, compact, reset to recommended, save, cancel; keyboard: arrow keys move and Shift + arrows resize a focused grip, plus move and size buttons in each widget menu; touch through GridStack; geometry edited only on the 24-column grid)* — drag and resize handles, add, remove, hide and restore widgets, fullscreen, per-widget options, reset, save and cancel, keyboard and touch alternatives, collision prevention and optional compaction
- **152.3 Recommended default layout from the 2026-12 mockup** *(shipped v3.17.907 — map 14 | needs attention 10 columns, health 12 | schedule 12 below, cells taken by fallbacks or closed when a widget is unavailable; LEAD_KEYS, split_grid and the lead-panel viewport rules removed; row height fitted to the window, no page scroll at 1920x1080, 1600x900 and 1366x768 on a copy of the installation's data; owner decision 2026-12-16: every staff role keeps the same recommended default layout, and the panels some roles had by default (my ticket queue, workload, team utilization, my time) stay available under Add widget; administrators can still save a role default; v3.17.908: with a configured connection the second row is health 8 | schedule 8 | connected services 8 (152.17), health 12 | schedule 12 without one)* — client locations and needs attention on row 1 (about 58/42), client health and today's schedule on row 2, fitting 1920x1080 without page scrolling; Needs Attention no longer forced to dominate (LEAD_KEYS and viewport fitting reviewed)
- **152.4 Dashboard header and daily summary** *(shipped v3.17.907 — title, customer context button opening the client switcher, deterministic summary from the figures' own counts (core/dashboard_summary.py), refresh, Customise and New Ticket actions, integration strip slot)* — title, customer context switcher, a deterministic personalised operational summary (greeting, critical and high tickets, SLA breaches, outages, approvals) with correct singular and plural
- **152.5 KPI cards** *(shipped v3.17.907 — five defaults in both views (new Critical / high and Monitors down figures; Global View also gains assigned to me, due today and pending approvals), every figure in core/kpi_registry.py, count equal to the list it opens, order and visibility saved per view)* — five default cards (open tickets, unassigned, critical or high, SLA breached, monitors down) whose counts equal their filtered destinations; optional cards (SLA at risk, active clients, pending approvals, assigned to me, due today, RMM alerts); reorderable
- **152.6 Client locations map widget** *(shipped v3.17.907 — scoped map endpoint, per-site status service, remembered view and the widget module (clustering, filters, hover and popup actions, fit, reset, fullscreen, light and dark tiles), registered as the dashboard's map widget in both views; the old all-clients map dialog removed; browser-checked 2026-12-15 on a copy of the installation data; mockup comparison with 152.16)* — restored as a first-class widget; permission-scoped location endpoint; per-site status from monitoring, outages, incidents, RMM alerts, backups and urgent tickets (unknown or stale never green); clustering, filters, hover and click popups with actions, fit, reset, fullscreen, remembered view, light and dark tiles
- **152.7 Needs Attention widget** *(shipped v3.17.907 — compact ranked list (critical outages / P1 > breached SLA > high > at risk > unassigned > awaiting customer > approvals > other), grouped duplicates, View all with the queue's count, Mine/Team/All from the widget menu saved per user; rows fit the cell; outages without a ticket are 152.40)* — compact five-row actionable list ranked by operational urgency (critical outages and P1 first), grouped duplicates, View all to the matching queue, Mine/Team/All scope menu, healthy empty state
- **152.8 Client Health widget** *(shipped v3.17.907 — lowest authorised customers first from the stored health snapshots (no second algorithm), dimension view inside a customer, rows fill the cell)* — lowest-scoring customers first with bars from the existing health score (thresholds, unknown, stale, coverage kept), size-aware rows, links to health details
- **152.9 Today's Schedule widget** *(shipped v3.17.907 — ticket appointments and onsite visits, alert maintenance windows, scheduled tasks and ticket deadlines in the user's time zone, Mine/Everyone, calendar link; customer and portal users included v3.17.908 — their own organization's appointments and onsite visits on the tickets the portal lets them see (own, or the organization's with the portal permission; Mine/Everyone only then) plus status-page maintenance, on the customer dashboard and the portal home, portal links, no internal tasks, routing maintenance, SLA deadlines or technician names)* — today's appointments, visits, maintenance and scheduled tasks in the user's time zone, deadlines distinguished, cancelled excluded, calendar link, size-aware rows
- **152.10 Optional widget library** *(shipped v3.17.907 — eleven size-aware library widgets for both views in the Customise drawer (my tickets, ticket trends, workload, SLA performance, monitoring health, RMM alerts, backup health, security alerts, expirations, approvals, recent customers) next to the existing widgets; Global View contracts and business overview are 152.41)* — existing widgets plus my tickets, ticket trends, workload, SLA performance, monitoring health, RMM alerts, backup health, security alerts, expirations, contracts, approvals, recent customers, quick actions, business overview and system status, each permission-gated
- **152.40 Needs Attention: outages without a ticket** *(shipped v3.17.914 — core/dashboard_outages.py: open site outages (AlertIncident) with no open ticket, active critical RMM alerts no alert record ties to an open ticket or open outage, enabled website monitors declared down; read only where the viewer has tickets_view / RMM alert visibility / monitoring_view, Team and All scopes only (never Mine), five rows at most above the ticket rows with a total, a New ticket link only where tickets_create holds; a fixed number of queries whatever the number of outages)* — monitors down and RMM site outages that have no ticket yet shown as rows above ticket work (today only ticket-linked outages, psa.routing AlertIncident, rank as critical)
- **152.41 Global View contracts and business overview widgets** *(shipped v3.17.914 — two Global View library widgets: Contract renewals across every customer in reach (contracts_view; ending in the renewal window, auto-renewing, past their end date) and Business overview (monthly recurring revenue from stored contract amounts with reports.queries.monthly_amount in Decimal, only for reports_view_financial; active and ending contracts; quotes sent and awaiting the customer; documents awaiting signature); each figure only with its own permission, refused with a customer selected, fixed query count)* — the contract renewals and billing summary widgets read the selected customer only; versions across every customer in reach for the widget library
- **152.11 Widget refresh** *(shipped v3.17.907 — per-widget fragment refresh on each widget's interval and the figures row plus summary every minute (core:dashboard_kpis); paused while the tab is hidden, in edit mode or with a widget menu open; one request per widget at a time; failed refreshes keep the content and say since when it is stale)* — per-widget refresh without page reload, paused when the tab is hidden, no duplicate requests, map view and layout preserved, loading, empty, stale and error states
- **152.12 Sidebar and top header** *(shipped v3.17.907 — sidebar regrouped on core.navigation (Tickets, Projects and Schedule split out of Service Desk, Reports moved up, divider before Business, Knowledge and Security, one-page groups as links, brand at the top, Settings and the signed-in user at the foot, selected page in the primary colour); top bar beside the sidebar with page_header / header_actions / topbar_client_switcher blocks and a permission-gated + New Ticket; clientst0r:sidebar-toggled event; spec dark sidebar colours wait for 152.60)* — simplified collapsible sidebar (Dashboard, My Work, Tickets, Customers, Assets, Projects, Schedule, Reports; Business, Knowledge, Security; Settings and user) with every existing page reachable through groups; top header with search, notifications, customise and New Ticket
- **152.13 Integration status strip** *(shipped v3.17.907 — strip builder, fragment, JSON refresh, preferences, retry and settings links, on the dashboard header beside the daily summary; browser-checked 2026-12-15)* — compact per-connection health indicators from the stored integration health records, problems first, +N overflow, tooltip and details popover, retry and settings when authorised, per-user preferences, hidden when nothing is configured
- **152.14 Management portal links for integrations** *(shipped v3.17.907 — per-connection portal URL (new field, RMM and backup keep their console fields), provider defaults and instance consoles, validated editor and settings-page card, strip links)* — a validated HTTPS management portal URL per connection with provider defaults and overrides; indicators open the portal in a new tab (noopener, noreferrer), else the integration's page
- **152.50 Portal link override for e-mail intake mailboxes and connected applications** *(shipped v3.17.914 — management_portal_url on e-mail intake mailboxes (psa 0122) and connected applications (connect 0009), resolved and validated by integrations.portal_links (https only unless allowed, never a value carrying the connection's password or secrets), edited through integrations:portal_link_edit (UUID route for connected applications) with the same permission as the connection's own settings page and an audited change; the Management portal card is on the mailbox and the connected application pages)* — they use the provider console (Microsoft 365 mailboxes: Exchange admin center) or the peer's own address only; an override field needs psa and connect migrations
- **152.15 Responsive dashboard** *(shipped v3.17.907 — 24 columns from 1024 px, 12 columns on tablets, one column on phones (tablets: two columns in reading order, 2026-12-15 merge); layout changes are saved only from the 24-column grid, so a phone never overwrites the desktop layout)* — optimised for 1920x1080, 1600x900 and 1366x768, two columns on tablets, single column on phones, mobile changes never overwrite the desktop layout
- **152.16 Visual acceptance** *(partial — integration screenshots at 1920x1080, 1600x900, 1366x768, 768x1024 and 390x844 in both themes on a copy of the installation data checked and fixed 2026-12-15, no console errors; comparison with the owner's mockup remaining (image not received))* — automated browser screenshots at 1920x1080, 1600x900, 1366x768, tablet and phone in both themes against a copy of the installation's data, compared with the mockup; no console errors
- **152.17 Connected services widget** *(shipped v3.17.908 — dashboard widget 'services' (integrations/dashboard_services.py) with one tile per configured connection from the status strip's stored health (no second health algorithm, no provider call on render or refresh): provider icon, name, status dot and label, last successful sync (relative, absolute in the tooltip), failed-record count, stale marker; green only for a current successful sync, red failing, amber partial or stale, grey never synced, grey "Off" for turned-off connections, never-configured kinds not shown; tile opens the management portal (new tab, noopener noreferrer) else the connection's page; Retry for problem connections when allowed; problems-only option; tiles that do not fit the cell counted in "+N more · View all"; refreshed every 60 s. Recommended layout row 2 is now client health 8 | today's schedule 8 | connected services 8 (the widget takes its cell only with a configured connection, otherwise 12 | 12; administrators who add it by hand with nothing configured see a one-line pointer to Administration → Integrations, nobody else gets an empty panel); KPI cards slightly lower; saved layouts are not rewritten (Add widget / Apply recommended layout); the header strip is left out while the widget is on the grid. Browser-checked 2026-12-16 on a copy of the installation data)* — owner request 2026-12-16: connected services and integration status indicators on the dashboard, fitted by making tiles smaller
- **152.30 Align the older location map endpoints with the scoped map** *(shipped v3.17.914 — both endpoints are GET-only and built by locations.dashboard_map.location_geojson on map_scope, the dashboard map's own scope: inactive customers and closed sites left out, assets_view required per customer, shared and closed-customer owners masked, the 5,000-site cap with `truncated`; map-data is the selected customer only (400 without one), global-map-data every customer in reach (staff only); one implementation, same GeoJSON shape)* — locations:location_map_data and locations:global_location_map_data (location pages; the older dashboard dialog was removed in the 2026-12-15 merge) check reach but not assets_view or inactive customers the way locations:dashboard_map_data does; move them onto the same scope or retire them once nothing calls them
- **152.31 Site-linked website and service monitors** *(shipped v3.17.914 — optional site on a website monitor (monitoring.WebsiteMonitor.site, migration monitoring 0017; the form offers the customer's own and associated sites); the map's site status reads the site's enabled monitors where the viewer has monitoring_view: declared down is critical even when stale, a failed last check or a warning is a warning, a stale or never-checked monitor is stale, never healthy; the count shows in the map popup and the monitors are listed on the location page (50 at most, the viewer's customers only); the monitor page links its site)* — website monitors have no site, so the map's site status reads WAN checks, RMM devices placed at the site, site outages, backup alerts and tickets only; an optional site on a monitor would let its result count for that site
- **152.60 Shell dark palette tokens** *(shipped v3.17.914 — design tokens 1.2.0: dark nav tokens (sidebar #0D131D, raised and hover #171D28, border #303B4A, active #1683F8 on #0F1B2E) and nav.selected-bg / selected-text for both themes, four new contrast pairs (all WCAG AA: #1683F8 4.53:1 on #171D28, 5.00:1 on #0D131D), REM0TE_HANDOFF and SHARED_DESIGN_SYSTEM noted; dark themes keep the spec nav values instead of their light-theme mapping (build_token_css.py) and the sidebar's selected state reads them; not checked in a browser)* — the owner's dark-theme values for the sidebar and top bar (sidebar #0D131D, panel #171D28, border #303B4A, primary #1683F8) as design tokens through the token process (version bump, contrast pairs, REM0TE_HANDOFF note); the sidebar uses the existing nav and action-primary tokens until then (found 2026-12-15 while building 152.12)
- **152.61 Navigation screenshots and legends after 152.12** *(shipped v3.17.908 — the documentation screenshots (docs/screenshots.md and the README) and the guide figures recaptured on the demo instance with the new sidebar, rail and top bar, their alt text and legends rewritten in scripts/screenshot_manifest.json and scripts/guide_screenshots.json; new figures for the dashboard guide (docs/DASHBOARD.md): Global View, a customer, edit mode with the Customise drawer, the map popup, the integration strip and the phone layout; the capture now fails on console and script errors; the dashboard figures are retaken once the Connected services widget (152.17) lands; dashboard figures retaken after the 152.17 Connected services merge, the strip figure replaced by guide-dash-services / dashboard-connected-services-light, and the portal home figure shows Today's schedule)* — recapture the sidebar, rail and top-bar figures (docs/screenshots.md, guide figures such as guide-x1-what-dashboard) and update their legends in scripts/guide_screenshots.json; the current images still show the 2026-11 sidebar
- **152.62 Top bar at 1440 px with a long customer name** *(shipped v3.17.908 — the page header shrinks before the tools: the dashboard's customer button stays on the title's row and its name ends in an ellipsis (full name in the button text, its accessible name, and in the tooltip); + New Ticket keeps its text at every desktop width on every page (owner decision 2026-12-16) and other things give way instead: below 1800 px Go to shows its icon only (label and key hint hidden), the account name is hidden, the icon buttons, page actions and New Ticket are padded more tightly and the client switcher is capped (150 px from 1440 px, 130 px below 1500 px; name ends in an ellipsis, full name in its tooltip and menu); the dashboard's Refresh / Customise / Actions labels go below 2048 px; below 1440 px the search box folds into Go to (Ctrl K); where shown it keeps 146–200 px so its placeholder shows whole. From 1440 px the dashboard header's customer button shows at least 14 characters of the name (16 at 1440 px for Harbor Point Credit Union and Northwind Logistics). scripts/ux/topbar_acceptance.py checked 66 cases on a copy of the demo data 2026-12-16 (1024–1920 px, light and dark, Global View, Harbor Point Credit Union and a 58-character name): no overlap, nothing outside the window, no sideways scroll, placeholder fits (checked by typing it into the field), New Ticket text visible in every case and at least 14 characters of the customer name from 1440 px; core/tests/test_topbar_layout.py pins the rules; dashboard documentation images recaptured)* — found 2026-12-16 while recapturing the documentation: at 1440 px the dashboard title's customer button runs into Go to (Harbor Point Credit Union overlaps the Ctrl K button) and the search placeholder is cut to "Search... ("; the top bar needs to shorten or wrap the page header before the tools
- **152.63 Dashboard wording found in the documentation pass** *(shipped v3.17.908 — the Billing summary description and every figure definition (counts and scope on the KPI cards) use plain wording instead of permission code names and code paths, checked across the registries by core/tests/test_dashboard_wording.py; the integration strip and the Connected services widget share one summary count: "no problems" only when every connection that is on has a current successful sync, never-synced ones are counted as "not synced yet" and running retries as "retrying", and the problems-only view no longer shows a healthy tick then; connected applications are labelled from the application catalog ("Other application", "Rem0te") instead of the raw type code on the strip, the widget's tiles and the integration health page)* — found 2026-12-16: the Customise drawer shows a permission code name in the Billing summary description ("(billing_view_invoices)"); the integration strip's summary reads "no problems" when every connection is grey (never synced), which reads as healthy; a connection whose provider is Other is labelled "other" in lower case
- **152.70 Dashboard page without the hidden widgets' panels** *(shipped v3.17.911 — audit 2026-12-16 phase 4: the panels that can be added from the Customise drawer were rendered into every dashboard page as inert templates (a third of the page); they now come from `core:dashboard_panel_templates` (/dashboard/panels/, login required, every widget's gate checked again, `no-store`) fetched once when editing starts; page HTML at 1,000 clients 293 KB → 230 KB (superuser, Global View), 399 KB → 251 KB (one client))*
- **152.71 Client scope of a technician read in bounded queries** *(shipped v3.17.911 — audit 2026-12-16 phase 4: `core.utils.descendant_org_ids_many` walks every selected customer's subsidiaries at once (one query per tree level, none inside a request) instead of once per customer; a technician scoped to 100 of 1,000 customers made 125 queries per dashboard page and 114–125 per widget, figures or map request, now 26 / 15–26; scoped to 1,000 of 10,000: 1,030 queries and 8.9 s per page, 1,014–1,025 queries and 8–12.6 s per widget, now 30 queries and 0.73 s, 15–26 queries and 45–195 ms; flat as the scope grows)*
- **152.72 Map data names each site's links by key** *(shipped v3.17.911 — audit 2026-12-16 phase 4: popup link URLs are sent once per response as templates (`actions`, `{site}` / `{org}` / `{lat}` / `{lng}`) and each site lists only the keys it may follow (`acts`), still decided per site and re-checked by every page; tooltips and popups are built when opened instead of for every marker on each refresh; map data for 1,330 sites 1.63 MB → 0.79 MB (127 KB → 79 KB gzip), 1.0–1.3 s → 0.47–0.78 s; for 5,000 sites 6.2 MB → 3.0 MB, 3.8–7.3 s → 3.3–4.8 s)*
- **152.73 Client health widget reads stored headline figures** *(shipped v3.17.911 — audit 2026-12-16 phase 4: each snapshot also stores the overall score, coverage and staleness for every combination of the four permissions a viewer can lack (`CustomerHealthSnapshot.variants`, health_score 0003); the widget reads those instead of decoding every signal of every customer, with exactly the rows the full computation gives (tested for every role); snapshots stored before fall back to the full computation, `manage.py compute_health_scores --fill-variants` backfills them from their stored signals; 1,000 clients, Global View: 946–1,228 ms and 54.6 MB peak → 209 ms and 5.0 MB; 10,000 clients: 11.4–16.5 s and 548 MB → 2.1–2.4 s and 51 MB)*
- **152.74 Map refresh answers 304 when nothing changed** *(shipped v3.17.911 — audit 2026-12-16 phase 4: the map data carries an ETag of this user's own answer; the page sends it on its two-minute refresh and an unchanged map answers 304 with no body and no redraw; the answer is encoded once (it was encoded twice); the server still computes the statuses for each refresh (152.78))*
- **152.75 Site statuses select the mapped sites by subquery** *(shipped v3.17.911 — audit 2026-12-16 phase 4: `locations.site_status.compute(..., within=)` selects WAN, ticket, visit and placement rows with the mapped-site query instead of binding every site id into each source query (when the map is not truncated); rows of other sites are ignored)*
- **152.76 Dashboard performance regression tests** *(shipped v3.17.911 — audit 2026-12-16 phase 4: core/tests/test_dashboard_perf.py: query counts of the page, every widget, the figures, the panel templates and the map data stay equal when the number of clients (and a scoped technician's scope) grows; stored health figures equal the full computation for every role; map payload per-site size ceiling and 304 behaviour; no dashboard request opens an outbound connection; the integration strip cache is keyed by user, customer and permission generation; none of them depends on timing)*
- **152.77 Dashboard benchmark on isolated datasets** *(shipped v3.17.911 — audit 2026-12-16 phase 4: scripts/bench/dashboard_dataset.py builds a new SQLite database of N clients with sites, WAN links, RMM devices and alerts, tickets, monitors and health snapshots from the real scorer (never the installation database, demo settings, outbound connections refused); scripts/bench/dashboard_bench.py measures page, widget, figures, map and strip time, query count, SQL time, peak memory, response and static sizes and the refresh schedule; measured before and after at 100, 1,000 and 10,000 clients, results and budgets in docs/DASHBOARD.md "Performance")*
- **152.78 Dashboard server time at 10,000 clients** *(partial — v3.17.914 (2026-12-20): Needs attention rows ranked over the most urgent reasons only, from the reason counts already read (one query, row query 135 -> 51 ms SQL, superuser widget 681 -> 523 ms CPU with the 152.40 outage rows included; technician within noise; same rows and order), the map ETag made from the answer's head and the site signatures so a 304 no longer encodes the body, RMM alerts past 1,000 devices read through the viewer's RMM scope (304: Python calls 1.01 M -> 0.82 M, bound values 16,641 -> 9,687, time within noise); CPU-time medians of 9 warm runs, load 16-25, docs/optimization/DASHBOARD.md D-07 / D-08; still open: the Needs attention count query (~140 ms SQL, the customer-replied subqueries, 153.14) and a 304 still computes every status; v3.17.912, profiled with cProfile and per-query timing on the isolated 10,000-client dataset, answers byte-identical to the previous release for five viewers (superuser and scoped technician, Global View and one customer, technician reaching every customer): map data: when the map stops at 5,000 sites the sources select the drawn sites by subquery (sites up to the last one drawn in the map's order, `_drawn_sites`; a LIMIT inside IN is refused by MariaDB/MySQL) instead of binding 5,000 site ids into eight queries, the backup source reads its customers' open alerts instead of binding every placed asset id twice past 1,000 assets, each site's signature encoder is made once; 4,871 -> 2,334 ms (superuser, 1.0-1.3 s measured alone) and 3,704 -> 757 ms (technician), the unchanged 304 refresh 2,752 -> 1,686 ms and 2,568 -> 739 ms; client health in Global View reads each customer's latest snapshot as one text in the customer query and parses only the viewer's stored variant: 2,660 -> 941 ms and 50.6 -> 18.6 MB (superuser), 2,563 -> 1,289 ms (technician); Today's schedule annotates only the SLA deadline (the two comment subqueries ran for every open ticket in reach): technician reaching every customer 1,140 -> 131 ms (SQL 988 -> 33 ms); bench 2026-12-18, 5 warm runs, medians, base commit run immediately before, load 4-8 on 40 cores, about ±30 %; still open: Needs attention unchanged (0.4-0.8 s, SQL-bound counting reasons over every open ticket in reach; needs query-plan work, 153.14), the map's 304 refresh still computes every status, map data and client health stay near or above 1 s at 10,000 customers (SQLite reads each snapshot's variants past its 12 KB signals); no cache added; tests locations/tests_dashboard_map.py DashboardMapTruncatedTests and core/tests/test_dashboard_perf.py VariantFromTextTests)* — measured 2026-12-16 on the isolated 10,000-client dataset after 152.70–152.75 (scripts/bench): map data for 5,000 sites 3.3–4.8 s (2.2–2.7 s for an unchanged 304 refresh, which still computes every status: the RMM and backup sources bind lists of asset and device ids, each site is hashed for its signature), client health in Global View 2.1–2.4 s (ranks every customer's stored figures to show the lowest few), Needs attention 0.5–1.3 s and Today's schedule up to 1.0 s for a technician who reaches every customer; budgets and figures in docs/DASHBOARD.md "Performance"
- **152.79 Rendered pages stop listing every customer a user may switch to** *(shipped v3.17.912 — `organization_context` gives templates `user_organizations` as a lazy `AuthorizedOrganizations` (same queryset and rules: every active customer for superusers and unscoped staff, a scoped technician's scope plus access-group customers, a customer user's active memberships at active customers, by name); the navbar switcher reads the first 11 rows and, past ten, one COUNT; its recents check the ids without listing every customer; iterating (the PSA scope banner template) still reads them all; measured 2026-12-18 on the isolated 10,000-client dataset (scripts/bench, 5 warm runs each, medians, base commit run immediately before, load 4-8 on 40 cores): dashboard page 1,043 -> 194 ms and 30.2 -> 2.2 MB peak (superuser, Global View), 744 -> 348 ms (one customer), 800 -> 334 ms (technician reaching every customer), 842 -> 242 ms (scoped technician); integration strip refresh 577-1,047 -> 32-100 ms; one more query per page (the COUNT), flat as customers grow; tests core/tests/test_switchable_customers.py)* — found by profiling 2026-12-16: the `organization_context` context processor (core/context_processors.py `_user_lists`) loads every authorized customer as a list on each request that renders a template, the dashboard page and the integration strip refresh included (the client switcher shows ten of them; the PSA scope banner loops over all); about 0.5–0.6 s of each such request at 10,000 customers with 1–2 ms of SQL; affects every page, not only the dashboard
- **152.80 Connected services shows configured services only** *(shipped v3.17.913 — owner request 2026-12-20: the widget (integrations/dashboard_services.py) no longer shows a connection that is turned off (the two inactive, never-synced PSA rows on the owner's installation were grey "Off" tiles) or was never configured (`status_strip.is_configured`: an RMM / PSA / Omada row without its endpoint, or any row without stored credentials that has never synced or been used); with nothing left the widget shows its empty state (administrators) or is not offered; the header strip is unchanged (it already left turned-off rows out) and the integration pages still list every row; tests integrations/tests_dashboard_more.py::ConfiguredOnlyTests)*
- **152.81 Connected services: install-wide settings services** *(shipped v3.17.913 — integrations/dashboard_more.py: outgoing mail (SMTP enabled with a host), SMS (enabled with account, token and sender; amber when the chosen provider cannot send), LDAP sign-in (enabled with server and search base), Microsoft Entra ID sign-in (enabled with tenant, client, secret and redirect URI), the AI provider — **OPTIONAL AI**, only while `psa_ai_enabled` is on and a provider key or an enabled gateway profile exists, state from the latest recorded analysis run — and Snyk (enabled with a token, latest scan); services whose delivery is not recorded here show a grey "Configured" mark, never green; superusers only (their settings pages are superuser-only); tests integrations/tests_dashboard_more.py::SettingsKindTests)*
- **152.82 Connected services: monitors, webhooks, editors, sign-in providers, threat intelligence, backups** *(shipped v3.17.913 — integrations/dashboard_more.py, stored state only: Office editor instances (enabled; stored health check, detected version, stale after 48 h), OpenID Connect providers (enabled with issuer and client; last sign-in), website monitors (one tile: enabled monitors, how many down, latest check, stale when no check for three intervals), outbound webhooks (active endpoints, latest delivery, failures in 24 h), threat intelligence feeds and connectors (enabled; `sources.health.source_health` per feed, failures / last success per connector), off-host backups (`offhost_backup.service.health`), the external audit copy (per target: last delivery, failures); Rem0te and MeshCentral come with the RMM tiles and paired applications with the Connected application tiles; OPNMGR, m0nitor and St0r store no configuration in this application yet, so they have no tile; tests integrations/tests_dashboard_more.py::RecordKindTests)*
- **152.83 Connected services: install-wide tiles scoped** *(shipped v3.17.913 — the install-wide kinds appear in Global View only, behind the strip's gate (MSP staff), per kind only for those who may open that service's settings (superuser pages; OpenID Connect: `can_manage_sso`; monitors: `can_view_platform`; threat intelligence: `threat_view_intel` at every customer); customer users and technicians with a narrowed client scope see none; no permission added; the list is cached 20 s per user and view like the strip and reads a fixed number of queries however many monitors, webhooks, deliveries, providers or editors exist; tests integrations/tests_dashboard_more.py::ScopeTests, integrations/tests_dashboard_more.py::QueryBudgetTests)*
- **152.84 Compact Connected services tiles** *(shipped v3.17.913 — one-line tiles (about 7 rem wide, 24 px high): service icon, short name (ellipsis) and a status mark whose shape differs per state (check, cross, triangle, arrows, question mark, dash) beside its colour; auto-fill grid, so a third-width cell holds four or five tiles a row and about two rows per grid row; provider, full status, last success and attempt, failed records and the sanitised latest error in the tooltip and the accessible name, and in a reserved one-line detail area on hover or keyboard focus (static/js/dashboard_services.js, text only); the summary line counts services and names untracked ones ("N not tracked"), "no problems" speaks only for tracked ones; semantic tokens, 44 px targets on phones; not yet checked in a browser; tests integrations/tests_dashboard_more.py::CompactRenderTests, integrations/tests_dashboard_services.py::ServicesStateTests)*
- **152.85 Scheduled health checks for document editors** *(shipped v3.17.927 — enabled editors are checked every hour, every two minutes while unhealthy, by the existing office_managed_operations task; before, an editor was checked only at install or by hand, so the dashboard showed a working editor as stale after 48 hours)*

</details>

---

## Release history

- [CHANGELOG.md](../CHANGELOG.md) — every release, newest first.
- [GitHub releases](https://github.com/agit8or1/clientst0r/releases).
- [ROADMAP_HISTORY.md](ROADMAP_HISTORY.md) — completed phases with their original wording and versions, earlier
  planning notes and the superseded sizing table.
- Machine-readable status: `GET /core/roadmap.json` on any install.

<a id="phase-153"></a>
## Phase 153 — Platform optimization, performance and maintainability **(XL · P1 · usability)** [in progress]
<!-- phase: ws=I area=usability deps="117, 152" next="153.13 query review; 153.71 large modules" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** I. Deployment, Updates & Reliability · **Area:** Usability · **Depends on:** 117, 152  
**Next:** 153.13 query review; 153.71 large modules

Requested 2026-12-17 against v3.17.911 (25c39c817). Measure first, then reduce database work, duplicated logic and
oversized modules without changing behaviour: every change keeps functionality, customer isolation, permissions,
financial results, API compatibility, URL names and upgrades, and comes with regression tests and before/after
measurements. No line-count target; nothing is removed unless it is proven unused. Optimization documents live in
`docs/optimization/`.

<details markdown="1">
<summary>Details and acceptance criteria</summary>

- **153.1 Code metrics baseline (stdlib, repeatable)** *(shipped v3.17.912 — `scripts/quality/code_metrics.py` over the git-tracked files, standard library only, deterministic JSON (`docs/optimization/baseline-metrics.json`) and Markdown (`baseline-metrics.md`): files, physical, blank and comment lines in 13 categories, AST statements, functions and classes, largest files, modules and functions, McCabe complexity per function (rule documented), functions over 75/150 lines, modules over 1,000/2,000 lines, the import-time graph of production modules with its cycles (Tarjan) and the app-level graph; about 15-40 s on 4-40 cores; tests `scripts/quality/test_code_metrics.py`, also run by the Django suite (`core/tests/test_quality_metrics.py`) and security.yml)* — files and physical lines by category (production, tests, migrations, docs, static, vendored, generated, seed data), executable statements, functions and classes, largest files and functions, cyclomatic complexity, import cycles; JSON plus a readable report
- **153.2 Duplicate-code measurement: exact and structural** *(shipped v3.17.912 — in `scripts/quality/code_metrics.py`: normalised 6-line windows over production Python, templates, JS and CSS (blank, comment and trivial lines dropped), duplicated lines and % per language and combined, maximal duplicate groups with file:line ranges; functions with the same abstracted AST (names and constants abstracted, attribute names kept, at least 5 statements) as structural groups; baseline 2026-12-17: 3.25% combined (Python 2.63, templates 6.02, JS 0.79, CSS 5.26), 84 structural groups; supersedes 117.161)* — normalised line-window duplication across Python, templates, JS and CSS, and AST-structure groups of similar functions; supersedes 117.161
- **153.3 Endpoint benchmark harness and synthetic profiles** *(shipped v3.17.912 — `scripts/bench/endpoint_dataset.py` builds a marked synthetic SQLite database per profile (small 25 customers / 500 assets / 5 technicians / 10,000 tickets, medium 100 / 5,000 / 25 / 100,000; large and enterprise defined, not run), reusing the scale and dashboard generators plus a portal user and mobile memberships; `scripts/bench/endpoint_bench.py` measures 37 pages and APIs (dashboard for a scoped technician and a superuser, map data, client list and Client 360, tickets, search, assets, documents, KB, vault, monitoring, reports and wallboard, invoices and quotes, scheduling, dispatch, REST and mobile API, portal): cold run, median/P95/P99 of warm runs, queries, duplicate queries, SQL time, slowest statements, tracemalloc peak and payload; refuses to run without `--disposable-db`, outside /var/tmp or the scratchpad, on any db.sqlite3 or without the dataset marker (`scripts/bench/bench_profiles.py`); outbound connections refused; tests `scripts/bench/test_bench_profiles.py`, URL names pinned by `core/tests/test_quality_metrics.py`; SQLite only, MariaDB not measured)* — query count, duplicate queries, median/P95/P99 time, peak memory and payload for representative pages and APIs on disposable databases (small and medium profiles; larger where resources allow), refusing to run against a non-test database
- **153.4 Optimization baseline and register** *(shipped v3.17.912 — `docs/optimization/BASELINE.md` (versions, Python, Django, SQLite, machine and load, commit, dataset sizes, method, warm vs cold, variance) with `baseline-bench.json` (small and medium profiles; large and enterprise recorded as NOT RUN) and `baseline-metrics.json`/`.md`; `docs/optimization/FINDINGS.md` register (ID, component, file, description, severity, impact, proposed solution, status, baseline, updated, % change, test evidence, commit, limitations) seeded with OPT-001-012 (slowest and most query-heavy endpoints: ticket list activity subqueries and global search ranking, about 20 s and 34 s at 100,000 tickets; dispatch board size; N+1 in the mobile asset and WAN monitor lists; wallboard date casts; mobile SQL growing with tickets) and OPT-020-028 (module size, complexity, duplication groups, the one import cycle); structure pinned by `core/tests/test_quality_metrics.py`)* — docs/optimization/BASELINE.md and FINDINGS.md: the measured baseline with versions, dataset and commit, and a register of every finding with before/after and evidence
- **153.5 Quality ratchet in CI** *(shipped v3.17.912 — `scripts/quality/quality_ratchet.py` compares the code_metrics figures (duplication % per language and combined, structural groups, complexity max/average/over 10/over 20, functions over 150 lines, modules over 2,000 lines, import cycles) with `scripts/quality/quality-baseline.json`, recorded 2026-12-17 and enforced: growth fails unless an unexpired entry in `scripts/quality/quality-reasons.json` (metric, allowed value, reason, owner, review date at most a year ahead) accepts it, then WARNING; no baseline is WARNING, malformed input or changed rules never pass; `--record --reason` lowers the baseline after an improvement; new `code-quality` job in security.yml (no new actions) reported in the audit report as PASS/WARNING/FAIL/NOT RUN, its tests in the register job and the Django suite; runnable locally; the full analysis runs on every event (about 40 s on 4 cores), so there is no separate weekly variant; not ready until the first CI run)* — duplication, complexity, function and module size and import cycles may not grow without a recorded reason; light check on every push, the full analysis in the weekly run
- **153.10 Wallboard counts in one aggregate query** *(shipped v3.17.912 — reports `wallboard_data`: the six tile counts as two conditional aggregations bounded to the rows they count (open tickets; tickets created or closed today by an instant range, `_on_local_day`, no per-row timezone cast), same visibility, statuses and local-day rules; 27 → 9 queries and SQL 296 → 12 ms (small), 87 → 9 and 2,529 → 74 ms (medium benchmark); one aggregation over every ticket was measured slower (236 ms against 45 + 6 ms) and not kept (`reports/tests_wallboard_perf.py` WallboardDataCharacterizationTests, WallboardDataQueryTests, LocalDayBoundsTests; docs/optimization/DATABASE.md DB-001))* — reports wallboard_data: six ticket counts as one conditional aggregation, same visibility, dates and statuses
- **153.11 Wallboard on-shift technicians without per-user queries** *(shipped v3.17.912 — profiles and working hours loaded with the users (`select_related` / `prefetch_related`); `UserProfile.is_working_now` answers from prefetched rows with the same rule; query count no longer grows with technicians (92 → 4 view queries at 30 technicians, 332 → 4 at 110) (`reports/tests_wallboard_perf.py` WallboardDataQueryTests; DATABASE.md DB-002))* — profile and working-hours lookups loaded in bulk
- **153.12 Wallboard refresh without recomputing unchanged data** *(dropped — measured 2026-12-18 after 153.10/153.11: a poll is 9 queries and 12 ms SQL (small) / 74 ms (medium); an exact signature would need the same scans plus a time bucket (SLA overdue, minutes ago, as-of and on-shift change with the clock), and a 304 would show a stale as-of time as current; docs/optimization/DATABASE.md DB-003)* — only where tenant visibility and permissions stay exact
- **153.13 Query review of frequently used pages and polling endpoints** *(partial — shipped v3.17.912: ticket list and ticket search pick the page by primary key before reading activity columns (SQL 21.7 s → 26 ms at 100,000 tickets, OPT-001, `psa/tests/test_ticket_list_page.py` TicketListPageTests); global search reads the ticket page by key and materializes the bm25 MATCH once (SQL 33.6 s → 0.27 s, OPT-002, `core/tests/test_search_ticket_page.py` GlobalSearchTicketPageTests, `core/tests/test_search_bm25_materialized.py` Bm25MaterializedTests); REST API asset, contact, document and password lists without per-row reads (`api/tests_query_growth.py` APIListQueriesDoNotGrowWithRowsTests); SLA trend in one grouped query (195 → 1 for 13 weeks, `reports/tests_sla_trend_queries.py` SLATrendByPriorityTests); ticket aging reads the open tickets once (`reports/tests_ticket_aging_queries.py` TicketAgingReportTests); mobile asset list and WAN monitor list without per-row customer reads (`api_mobile/tests_query_growth.py`, `monitoring/tests_query_growth.py`); documents list 100 per page in the same category order (19.8 s → 0.58 s median at the enterprise size, `docs/tests_document_list_pages.py` DocumentListPageTests); dispatch board open-ticket counts per technician from a new index (psa 0120, analyzed on SQLite; board 17.4 s → 8.3 s at 1,000,000 tickets, `psa/tests/test_dispatch_open_counts.py` OpenCountTests); invoice list 50 per page, where it stopped at the newest 200 (966 → 524 ms at the enterprise size, `psa/tests/test_invoice_list_pages.py` InvoiceListPageTests); ticket indexes updated_at and (organization, status) (psa 0121, analyzed on SQLite): mobile dashboard 7.2 s → 0.98 s and Client 360 594 → 275 ms at 1,000,000 tickets, `psa/tests/test_dispatch_open_counts.py` TicketIndexes0121Tests. Shipped v3.17.914 (second pass, `core/tests/test_query_review_15313.py`): a scoped technician's client scope and memberships read once per request (OPT-011: dashboard 27 → 20 queries, ticket list 37 → 31, no duplicates, ScopedTechnicianReadsOnceTests); mobile dashboard reads the user's customers once (26 → 24, MobileDashboardCountsTests; one aggregate for its four counts measured slower and not kept); Client 360 overview merges open/unassigned and invoice counts (65 → 63, Client360OverviewCountsTests); wallboards, dashboards and displays read the same widget source once per render (WidgetSourcesSharedPerRenderTests); dispatch board renders the technician options once (9.3 → 3.4 MB, 86 → 39 MB peak, 11.7 → 8.7 s at 1,000,000 tickets under load, DispatchAssigneeOptionsOnceTests); command palette ticket page by key (44-47 s → 1.2-2.2 s, PaletteTicketPageTests). Open: ticket detail constant reads (OPT-004 growth fixed under 153.72), dispatch board build and rendering (OPT-003, about 8.7 s at 1,000,000 tickets), Client 360 one count per panel (OPT-008); docs/optimization/DATABASE.md DB-017 to DB-023)* — ticket list and detail, client detail and Client 360, asset list and detail, search, reports, portal, API and mobile API; query-count regression tests for each fix
- **153.14 Indexes from measured query plans** *(shipped v3.17.912 — psa 0118 (AddIndex only, reversible): `Ticket.created_at` (newest-first pages without a customer filter used a temporary b-tree over every ticket: 320 → 0.1 ms for the wallboard ticker, 17.5 → 0.4 ms for the ticket list page) and `Ticket.closed_at` (closed-today range scanned the table, 45 ms → under 1 ms), from EXPLAIN QUERY PLAN on the medium benchmark; MariaDB plans not run locally; docs/optimization/DATABASE.md DB-010; 2026-12-18 final A/B: the full closed_at index also served every closed_at IS NULL filter (a customer's open tickets) instead of the customer index, 0.31 → 6.2 ms per count on SQLite even after ANALYZE, so psa 0119 makes it partial (closed_at IS NOT NULL; the range still uses it; MariaDB gets no closed_at index, as before 0118, `reports/tests_wallboard_perf.py` OpenTicketCountPlanTests); the SLA forecast query (dispatch board) kept Ticket's -created_at ordering without a LIMIT and SQLite walked every ticket through the created_at index (3.6 → 27 ms for no row), now unordered (`psa/tests/test_sla_forecast.py` ForecastQueryTests))* — composite indexes only where a plan on SQLite and MariaDB shows the need
- **153.20 Dashboard client-side refresh review** *(shipped v3.17.912 — review 2026-12-18 of static/js/dashboard*.js: confirmed and fixed in static/js/dashboard.js: a reload for a changed URL (options saved, cell resized, ?fit= rows) joined the request still in flight for the old URL and showed its out-of-date answer; each widget now has one request slot (same URL joins, another URL cancels the obsolete request with AbortController and a cancelled or superseded answer never touches the widget); an unchanged widget fragment is no longer torn down and redrawn on every refresh (no destroy/mount, scroll and focus kept); the one-minute figures refresh no longer replaces the row when unchanged nor resets the three figures loaded on their own to their loading placeholder (each keeps its value until its new one arrives); verified, nothing to change: one 5-second scheduler for widgets and figures, paused while the tab is hidden, in edit mode or with a widget menu open (152.11), the map and integration strip skip their refresh while hidden and keep one request at a time, the map sends its ETag (152.74); no two widgets request the same endpoint; tests core/tests/test_dashboard_refresh_js.py (node harness for the request slot); no inline script or style added)* — overlapping timers, duplicate requests, obsolete request cancellation, DOM updates; builds on 152.11
- **153.30 One shared line-total calculation** *(shipped v3.17.912 — core/money.py: quote and invoice lines call one helper, five identical cent-rounding helpers aliased to it; results byte-identical)* — quote and invoice line totals through one tested Decimal ROUND_HALF_UP helper; results identical
- **153.31 Financial characterization tests** *(shipped v3.17.914 — psa/tests/test_financial_characterization.py pins 30 calculations (v3.17.912) and now refund and dispute amounts, distributor price parsing and report figures; FIN-08, FIN-12 and FIN-13 stay open defects in docs/optimization/FINANCIAL.md, now pinned)* — line totals, document totals, tax, discounts, credits, payments, recurring and contract billing, accounting provider amounts: half-cent, zero, fractional, negative, large and invalid values
- **153.32 Line totals without rounding reviewed** *(shipped v3.17.912 — contract bundle, requisition and purchase order lines now round like invoice lines (behaviour change, documented); register docs/optimization/FINANCIAL.md FIN-03/FIN-04; owner decisions 2026-12-19: contract document totals are the sum of the rounded lines (FIN-09, issued versions unchanged), a tiered line bills quantity × the shown unit price and the price picker shows the band total when it differs (FIN-10))* — the remaining line_total that multiplies without Decimal rounding, compared with the documented rules
- **153.40 Legacy permission definitions consolidated** *(shipped v3.17.912 — accounts/role_definitions.py holds the simple roles, the classic system templates and the MSP sample roles as grant sets built from each other plus two small helpers, and the one "can write" key list (4 copies before); accounts/models.py 3,217 → 1,913 lines; characterization snapshot from the unrefactored code (22 scenarios × 209 keys at 4 customers, every legacy namespace, template data and row scope) passes byte-identical; no permission name, stored value or migration changed; docs/optimization/PERMISSIONS.md)* — accounts/models.py: shared construction of the legacy namespaces; effective permissions of every role compared before and after, no expansion
- **153.50 AI provider implementations share request and response handling** *(shipped v3.17.912 — Moonshot, OpenAI and MiniMax on one chat-completions base, Anthropic and MiniMax Coding on one SDK base; keys redacted from errors, bounded connect/read timeouts, one retry with backoff; MiniMax Coding factory TypeError fixed; SDK clients: no retries, every attempt inside the worker timeout, also the API key test and property URL import, owner decision 2026-12-19)* — docs/services/llm_providers.py, provider-specific behaviour kept; no key in logs or errors
- **153.51 Integration provider workflows share compatible helpers** *(shipped v3.17.912 — UniFi, Omada and Grandstream connection views on shared helpers; ConnectWise Automate and Datto RMM share one OS mapping; QuickBooks Online and Xero share the reconcile audit and credit-memo adoption; characterization tests first, URL names and permissions unchanged)* — network providers (UniFi, Omada, Grandstream), RMM operating-system mapping, accounting reconciliation
- **153.52 Monitoring API validation and responses consolidated** *(shipped v3.17.912 — one error-handling decorator and shared lookup, validation and response helpers; responses byte-compatible, characterization tests first; unreachable duplicate patch-panel ports view removed, URL name kept)* — monitoring/api_views.py
- **153.53 Obsolete code removed with evidence** *(shipped v3.17.912 — 2,116 lines removed with evidence: the unimportable assets/models_flexible.py, three unreferenced modules, 15 never-rendered templates and a stylesheet, two management commands that could not run; owner decision 2026-12-19: the unwired GraphQL anonymous-introspection block switched on (`api/tests_graphql_introspection.py` AnonymousIntrospectionTests), the other candidates kept; every project command now loads in a test)* — assets/models_flexible.py and other unreferenced code proven unused (imports, dynamic loading, URLs, templates, commands, migrations)
- **153.54 Unused dependencies removed** *(shipped v3.17.912 — audit of every direct dependency: none further removable after 117.112, pyasn1 kept as the LDAP security floor with its reason; a test now requires each dependency to be imported or to carry a recorded reason)* — each proven unused
- **153.60 Help pages: illustrations and markup in templates** *(shipped v3.17.912 — the 11 help sections' HTML moved to templates/core/help/content/, the top bar repeated in all 17 SVG illustrations and the sidebar rail repeated in 16 became two includes, the section views share one table; core/help_views.py 2,977 → 529 lines, help source 241,218 → 188,398 bytes; all 14 help pages render identical normalised HTML to a snapshot taken before the move; docs/optimization/FRONTEND.md)* — core/help_views.py embedded HTML and SVG moved to templates or static files, content and accessibility unchanged
- **153.61 Shared template components for near-duplicate forms and detail pages** *(shipped v3.17.912 — six pairs share a base template or includes: profitability by contract/project, Quick Add PC/Server, the asset and rack image attachments, the process stage script, the purchase order/requisition line items, the location WAN table (−548 lines); invoice/quote, vehicle/shop inventory, network closet/rack and document/KB forms kept apart with the reason recorded; 23 rendered cases identical to a snapshot taken before; docs/optimization/FRONTEND.md)* — the pairs found by the duplication scan, visual output unchanged
- **153.62 Static asset review** *(shipped v3.17.912 — DataTables (101,742 bytes) loads only on the 16 pages that build a table, in the same cascade and script position; the second Select2 copy on the document and KB forms removed; no library vendored twice and no unused first-party CSS or JS (now a test); lossless image recompression measured at 0.67 % and not applied; −6.2 % static bytes on sampled pages, screenshots light and dark unchanged; docs/optimization/FRONTEND.md)* — duplicate libraries, unused CSS and JS, page-specific loading, image sizes
- **153.63 Defects found by the frontend review** *(shipped v3.17.912 — creating a global process returned HTTP 500 on every request: `global_process_create` passed `is_global=True` to `ProcessForm`, which did not accept it; the form now takes it and leaves out the customer-scoped tags and diagram fields the global form never shows. The document editor printed the first 200 characters of the document body and other debug lines to the browser console; removed. Tests: `processes/tests_global_create.py::GlobalProcessCreateTests`, `::DocumentFormLoggingTests`)*
- **153.70 Decompose psa/views.py by responsibility** *(shipped v3.17.912 — psa/views.py (13,393 lines) is the package psa/views/: 28 modules by responsibility (tickets, ticket actions, closeout, workspace, time, dispatch, invoices, quotes, contracts, procurement, changes, problems, releases, …; largest 1,269 lines), code moved verbatim (AST-identical), every old name re-exported from psa.views and mock.patch('psa.views.X') still reaching the code that uses X; authorization inventory identical after folding module paths (registry.SPLIT_MODULES); no URL, template or schema change; `psa/tests/test_views_package.py`, docs/optimization/DECOMPOSITION.md)* — package with compatible imports; URL names unchanged
- **153.71 Decompose other modules above 2,000 lines** *(partial — v3.17.912: 7 modules (24,591 lines) are packages, code moved verbatim, every old name re-exported, URL names unchanged: reports/views.py (12 submodules, largest 957 lines), integrations/views.py (11, 824), core/settings_views.py (10, 1,037), docs/views.py (9, 865), core/views.py (5, 1,111), accounts/views.py (7, 662), assets/views.py (6, 579); production modules above 2,000 lines 15 → 8. v3.17.914: core/models.py (8 submodules, largest 1,143 lines) and integrations/models.py (6, 862) are packages, with makemigrations --check empty and the model state and registration order identical before and after. Left with reasons: psa/models.py and assets/models.py (other open branches edit them), core/dashboard_widgets.py and core/navigation.py (registry module state, edited in parallel), vault/views.py (module-wide test spy); docs/optimization/DECOMPOSITION_MODULES.md)* — psa/models.py, reports/views.py, integrations/views.py and the rest, without schema changes
- **153.80 Cache review with tenant and permission boundaries** *(shipped v3.17.912 — every cache inventoried (owner, key, data, invalidation, TTL, stampede) in docs/optimization/CACHING.md; fixed: the Business Overview "Critical customer issues" card was cached under the tickets_view scope only although it lists security incidents read with security_alerts_view, so a viewer without that permission was served incident titles cached for one with it (providers now declare related_permissions, part of the key; `executive/tests.py` CachePermissionBoundaryTests); notification counts and the integration strip now key on the shared access generation, so a change in another worker is seen at once; the AI request and spend caps and the vault extension nonce moved to the shared counter store (caps were multiplied by the worker count; the nonce POST was refused on another worker; `core/tests/test_cache_boundaries.py`, `vault/tests_fa_vault.py` ExtensionNonceAcrossWorkersTests); no decrypted vault secret in any shared cache; open items in 153.84)* — ownership, keys, invalidation, expiry and stampede behaviour; includes 117.146
- **153.81 Background task review** *(shipped v3.17.912 — timers, scheduler claim and per-job guards reviewed (docs/optimization/RUNTIME.md RUN-01-14); fixed: autopay recorded a timeout or provider 5xx as a failure and the retry charged with a new idempotency key, so a charge that had gone through was made twice — the attempt now stays open and is re-sent with the same key within 23 h, and an attempt left by a stopped process is re-sent instead of blocking the cycle (`payments/tests.py` AutopayUnknownOutcomeTests); one refused recipient made scheduled reports retry and re-send to every recipient already served (PartialDeliveryTests); recurring tickets saved the schedule advance after the whole catch-up, so a stopped run made its tickets again (RecurringTicketCatchUpTests); late fees: INV-10's fee hid INV-1's (LateFeeTagTests); overlapping website-check runs checked each monitor twice (OverlappingRunsTests); SMTP without core.mailer had no timeout (EMAIL_TIMEOUT 30 s, EmailTimeoutTests); open items in 153.85)* — overlap, retries, timeouts, idempotency, duplicate notifications or invoices Review 2026-12-18: only an error after which the charge may have gone through (5xx, or the request was sent and no answer came back) keeps an autopay attempt open; a provider error raised before any request (not configured) or a 4xx fails as before (`payments/tests.py::OutcomeUnknownRuleTests`).
- **153.82 Streaming and chunked exports** *(shipped v3.17.912: the audit log CSV and managed devices CSV are streamed (`core.csv_safe.streaming_response`; rows read in key chunks by `core.csv_safe.iter_rows`, because on MariaDB `QuerySet.iterator` still loaded the whole result into the driver: CI 0.6 MB at 1,000 audit rows, 2.5 MB at 4,000, found 2026-12-18 by the 153.90 MariaDB run, `core/tests/test_csv_safe.py` IterRowsTests), byte-identical to the previous exports, same filters; devices read their customer, asset and connection with the row (2,501 → 1 query at 1,000 devices); tracemalloc peak 5.92 → 1.77 MB (audit, 5,000 rows) and 54.8 → 3.8 MB (devices, 5,000) (`audit/tests_export_streaming.py` AuditCsvStreamingTests, `mdm/tests_export_streaming.py` DeviceCsvStreamingTests); report and timesheet CSVs in reports/views.py and psa/views.py and the audit JSON are left for 153.86 (done there: audit JSON, mileage and payroll; report CSVs reviewed, not streamed); PDF and XLSX are built whole by their libraries; docs/optimization/RUNTIME.md EXP-01/02)* — CSV, PDF, Excel, report and customer data exports without whole-table loads
- **153.83 Deployment sizing from measurements** *(shipped v3.17.912 — docs/optimization/SIZING.md: dataset and database sizes (46.2 MB at 10,000 tickets, 262.7 MB at 100,000, 551 MB for the 10,000-customer dashboard set), maximum resident size of one benchmark process serving all 37 pages (338 MiB small, 356 MiB medium, re-run 2026-12-18 at cb82c7be7), per-request queries, SQL time, peak allocation and bytes after the Phase 153 fixes (ticket list SQL 21,720 → 21.5 ms, global search 33,644 → 404 ms at 100,000 tickets), the pages whose memory grows with rows; no hardware, user or throughput figure (none measured); MariaDB, large and enterprise profiles, concurrency, worker RSS under traffic, disk and network NOT RUN)* — only what the benchmarks support
- **153.84 Shared rate counters and atomic AI counters** *(shipped v3.17.912: `core/shared_counter.py` — counters and locks in the shared counter store, each read and write under an exclusive per-key `flock` in its private directory; the Connect, API access, ONLYOFFICE callback and CSP report limits now count across workers (a limit is the configured one, no longer × workers), the AI request and spend counters lose no update (900 of 900 from six processes, 357 without the lock), one integration retry per connection across workers (`core/tests/test_shared_counter.py` SharedFileCounterTests, InProcessCounterTests); one host only: a multi-host install would need a networked store. Was planned — from the 153.80 review: the Connect, API access, ONLYOFFICE callback and CSP report rate counters count per worker process (limit × workers); the AI counters are read then written, not atomic; the integration retry lock is per worker process; docs/optimization/CACHING.md CACHE-06, CACHE-07, RUNTIME.md RUN-14)*
- **153.85 Background task defects left by the 153.81 review** *(shipped v3.17.912: fire-once rules claim their marker before the actions run (RUN-07), recurring requisitions in one transaction (RUN-11), KB review reminders at most every 7 days per article (`Document.review_reminder_sent_at`, docs 0024; RUN-12), PSA sync lock per connection as RMM (`PSAConnection.sync_lock_until`, integrations 0054; RUN-09), each reproduced by a test that fails on the previous code; owner accepted 2026-12-18: 6h start timeouts on the oneshot units (RUN-08), the monitor and breach-scan timers no longer enabled by the installer as the scheduler runs both (RUN-10), the long scans in their own scheduler unit `clientst0r-scheduler-long` (`run_scheduler --lane`, RUN-13); existing installs adopt them at the update through the root helper (`apply-system-config` drop-ins, the long-scan unit installed when missing, the kept monitor and breach-scan timers run with `--skip-if-scheduled`), docs/SYSTEMD_SANDBOXING.md. Was planned — fire-once workflow rules write their marker after all actions (an action error repeats earlier actions each tick); recurring purchase requisitions are not created in one transaction with the template advance; kb_review_reminders has no sent marker; PSA sync has no per-connection overlap lock; website checks and the breach scan ship both as a systemd timer and as an enabled scheduler task; oneshot units have no start timeout; the scheduler runs every task in one sequence; docs/optimization/RUNTIME.md RUN-07-13)*
- **153.86 Streamed report and timesheet exports** *(shipped v3.17.912: audit log JSON streamed with the bytes of `json.dumps(rows, indent=2)`, mileage CSV streamed (both rows in key chunks), payroll CSV without two queries per submission (prefetched entries: 26 queries at 2 and at 12 submissions, was 26 → 46); all byte-identical to the previous code (oracle tests `audit/tests_export_streaming.py` AuditJsonStreamingTests, `psa/tests/test_export_streaming_153_86.py` ExportTests); the 17 report CSVs write rows already computed for the page and are left as they are (docs/optimization/RUNTIME.md EXP-03 to EXP-05). Was planned — the CSV exports in reports/views.py and the psa/views.py timesheet export, after their modules are split (153.70/153.71), and the audit log JSON; docs/optimization/RUNTIME.md)*
- **153.72 Ticket detail query count** *(shipped v3.17.912 — OPT-004: with a prepaid agreement the ticket page's billing estimate read each pending time entry's held prepaid hours with its own query; plan() now sums the postings already read for all entries (ledger.active_postings_by_entry) inside the page's read-only pass, and summary() reuses the blocks and account plan() read: 98/101 → 94/97 queries (superuser / technician, page-budget fixture), duplicates 4 → 1, no growth with time entries, comments, attachments, watchers or expenses (was +1 per pending entry); same allocations and summary; `psa/tests/test_ticket_detail_queries.py` TicketPageQueriesDoNotGrowTests, PlanFromPreReadPostingsTests; budget lowered to 94/98)* — query count independent of the ticket's rows, constant reads removed where they repeat
- **153.87 Plan review of unbounded ticket reads after the date indexes** *(shipped v3.17.912: every ticket SELECT with an ORDER BY and no LIMIT recorded over the full test suite (352 statements, about 80 production sites) and EXPLAINed on the 500,000-ticket copy; 7 report and executive reads made unordered or sorted in Python (2.1-2.6 s → 0-0.5 s each), the scorecard chart reads creation times only (DB-014, docs/optimization/DATABASE.md; `reports/tests_unordered_ticket_reads.py` UnorderedTicketReadTests, `executive/tests.py` CriticalIssuesOrderTests); 3 reads left (no gain unordered). Code paths the tests do not run were not recorded. Was planned — from the 153.90 A/B: with the psa 0118 created_at index SQLite may walk every ticket in created_at order for a query that keeps Ticket's default ordering and has no LIMIT (DB-013, the SLA forecast, 3.6 → 27 ms for no row, also after ANALYZE). The 37 benchmark endpoints have no such plan left; other code paths (reports, exports, management commands, syncs) were not reviewed; docs/optimization/RESULTS.md)* — EXPLAIN every unbounded Ticket read on the medium copy, `.order_by()` where the order is not used, a plan test per fix
- **153.90 Optimization results** *(shipped v3.17.912: docs/optimization/RESULTS.md — code metrics before/after, back-to-back A/B of 37 endpoints at 10,000, 100,000, 500,000 and 1,000,000 tickets on identical SQLite data (SQL time of all endpoints 74.3 → 1.8 s at 100,000; ticket list 179 s → 0.54 s and global search 625 → 3.1 s at 1,000,000), full suite, CI coverage 83.62 % and MariaDB suite results, behaviour changes, debt and rollback; the A/B found DB-012, DB-013 and the MariaDB export buffering, fixed before reporting; CPU, concurrency and MariaDB benchmarks NOT MEASURED, stated)* — before/after report with measured, estimated and untested items kept apart
- **153.150 Scale acceptance at 60/1,200, 250/5,000 and 500/10,000 customers/endpoints** *(partial — shipped v3.17.915: tiered synthetic datasets and runner (`scripts/bench/scale_acceptance.py`, profiles scale60/250/500), a manual MariaDB CI job (`.github/workflows/scale-acceptance.yml`), query-count budgets that must stay equal as the dataset grows (`ScaleTierBudgetTests`), and recorded SQLite and MariaDB 10.11 runs at all three tiers in [`docs/optimization/SCALE.md`](optimization/SCALE.md); remaining: millisecond budgets are not enforced by tests (timings are machine-dependent), MariaDB figures come from one CI run, and the gaps below)* — page and API timings (p50/p95) and query counts for the dashboard, ticket list and detail, Customer 360, asset list, vault list, billing queue and portal on SQLite and MariaDB at each tier, with budgets enforced by tests; the existing profiles (`scripts/bench/bench_profiles.py`) and the 10,000-client dashboard run (152.78) do not cover these tiers across the main pages. Added 2026-12-20 from the competitive readiness gap analysis ([tracker](IMPLEMENTATION_TRACKER.md)).
- **153.151 Billing queue renders every customer: bound and paginate** *(shipped v3.17.940 — 25 customers per page, 50 tickets per page in the ticket list; the totals of all customers load in a separate request; invoice lines are indexed by what they billed; measured on SQLite with 500 customers, 100,000 tickets and 2,000 waiting: page 10.0 s to 6.0 s and 3.6 MB to 0.8 MB, totals 2.7 s)* — found by the 153.150 runs: Ready for Billing runs a constant 32–36 queries but its time and page size grow with customers (0.6 s / 0.7 MB at 60 customers, 2.0 s / 3.7 MB at 500 on MariaDB; 2.7 s to 11 s p50 on SQLite); needs a page size and per-customer expansion on demand.
- **153.152 Agreements list of the billing review in pages** *(planned)* — the recurring agreements on the same page are still
  worked out and shown all at once: about 4 of the 6 seconds measured for 153.151 at 500 agreements.
- **153.152 Mobile ticket list ordering is slow on MariaDB at 500/10,000** *(planned)* — the ticket SELECT of `api_mobile:ticket_list` takes 629 ms of 665 ms at 500 customers (117 ms at 60) with a constant query count; needs a plan review (ordering over all member customers' tickets) on MariaDB.
- **153.153 Dashboard figures refresh scans all open tickets on MariaDB** *(planned)* — the one aggregate behind `core:dashboard_kpis` takes 182 ms of 205 ms at 500 customers (35 ms at 60), growing with open tickets; needs a covering index or cached counts, with the freshness shown.
- **153.154 Ticket page reads a labor rate once** *(planned — an unbilled time entry without a stored rate looks its rate up separately, three queries each; share the lookup within one read-only pass)*

</details>

---

<a id="phase-154"></a>

## Phase 154 — License management and revenue assurance **(XL · P1 · billing)** [in progress]
<!-- phase: ws=B view=now deps="73, 92, 102" next="154.1 separate license records and 154.14 period reconciliation (in development, not released)" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** B. Billing & Financial Management · **Area:** Billing · **Depends on:** 73, 92, 102  
**Next:** 154.1 separate license records and 154.14 period reconciliation (in development, not released)

<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-29. For every customer, tenant, product and service period, show what was bought, what the tenant
provides, who uses it, what the contract covers and what was invoiced, and open any difference down to its evidence.
Extends the licensing module (73.1), usage counts and their review (92.2–92.4), vendor bills (73.7), Ready for Billing
(Phase 102) and the Revenue Leakage report; there is no second billing engine. Missing data stays unknown, and nothing
is cancelled, reduced, credited or invoiced automatically. Fully part of the open-source edition.

**State:** the data model, calculation engine and import foundation are in development on a branch and not released.
No item below is available yet.

- **154.1 Separate records for each side of a license** *(planned)* —
  purchase, tenant entitlement, assignment, activity, vendor charge, contract obligation and customer invoice
  are kept apart with their source and dates, so each figure can be traced to where it came from. Existing
  subscriptions, prices, notes and renewal dates carry over.
- **154.2 The same seats counted once** *(planned)* —
  a distributor purchase and the tenant's report of the same seats are matched through a dated product crosswalk
  instead of added together; separate purchases are summed, and sources that disagree are shown as a conflict.
  The usage meters of 92.2 can use the reconciled count without changing invoices already issued.
- **154.3 Unknown purchased quantities shown as unknown** *(planned)* —
  Google Workspace reports assigned licenses only, and today's sync (73.1) records that number as the purchased
  quantity too; it becomes "unknown" until a purchase source confirms it, for existing records as well.
- **154.4 Vendor mapping work queue** *(planned)* —
  unmatched companies, unknown products, ambiguous matches, unallocated charges and inactive customers a vendor
  still bills, with suggested matches and their reasons, bulk preview, approval, undo and reprocessing. A name
  alone never attaches a financial record, and imported totals always equal mapped, excluded and unresolved
  amounts.
- **154.5 One connector interface with honest coverage** *(planned)* —
  every vendor connection says which data it can read (customers, subscriptions, assignments, activity, costs,
  billing lines, commitments, usage) and from which access; the support matrix separates native connections,
  imports and connections that need partner access.
- **154.6 Pax8 subscriptions and costs** *(planned)* —
  full-account sync with quantity, status and term changes, partner cost kept apart from retail price, vendor
  invoices and credits where the API offers them, and removed subscriptions noticed only after complete reads.
- **154.7 Microsoft 365 license detail and partner billing** *(planned)* —
  direct and group assignments, disabled and deleted accounts still holding licenses, activity signals where
  permitted, and Partner Center subscriptions, terms and invoices for eligible partners.
- **154.8 Google Workspace commitments and flexible plans** *(planned)* —
  reseller subscription data where authorized, with committed seats, flexible-plan usage and the maximum
  assignable seats shown as three different numbers.
- **154.9 Distributor cloud subscription feeds** *(planned)* —
  cloud subscriptions, invoice lines, credits and renewals from Ingram Micro, TD SYNNEX and Sherweb, separate
  from the ordering connections of 73.2 and 73.3, with a tested import where access is restricted to partners.
- **154.10 Counts from security, backup and management tools** *(planned)* —
  purchased, deployed and vendor-billed quantities for NinjaOne, SentinelOne, Comet Backup, dope.security,
  Printix, 1Password, Rem0te and St0r, reusing data already synced (92.4, 92.6). A discovered device is never
  assumed to be billable.
- **154.11 Further vendors** *(planned)* —
  more distributors and marketplaces, security, identity, backup, remote management, e-mail and communication
  products through the same connector and import path, each listed with what is really supported.
- **154.12 Cloud consumption** *(planned)* —
  Azure, AWS and Google Cloud billing data with its own units, usage periods, tiers, reservations and
  commitments, never mixed with license seats.
- **154.13 Vendor statement and license imports** *(planned)* —
  CSV, XLSX and JSON files for purchases, assignments, charges, credits and usage: templates, saved field maps,
  preview with before and after totals, row errors, duplicate detection and batches that can be undone. Covers
  manual purchases, perpetual licenses and maintenance renewals.
- **154.14 Reconciliation per service period** *(planned)* —
  expected billing from the contract in force compared with posted invoice lines less credits, for purchased,
  assigned, fixed-fee and bundled billing, with minimums, tiers, partial months and annual prepayments. Drafts,
  open billing cycles, taxes and voids stay separate.
- **154.15 License cost, revenue and margin** *(planned)* —
  vendor net cost, customer net revenue, gross profit, margin and markup per customer and product, vendor price
  increases the contract does not reflect, and monthly equivalents apart from actual charges. Currencies are
  never added together without a dated rate. Feeds the profitability reports (75.1).
- **154.16 Unused and overlapping license findings** *(planned)* —
  unassigned seats, licenses on disabled or departed accounts, accounts inactive for 30, 60 or 90 days,
  over-allocation and overlapping plans, each with evidence and confidence. Shared accounts, leave, spares,
  seasonal staff and legal holds can be exempted with a reason and an end date; missing activity data never
  counts as inactive.
- **154.17 Billing discrepancy findings** *(planned)* —
  missing, too low, too high or duplicate billing, services a vendor still charges after the customer cancelled,
  subscriptions nobody owns, ending trials and unexpected price or quantity changes, each with an owner, due
  date and next step.
- **154.18 Savings and recovery kept apart** *(planned)* —
  avoidable cost now, possible savings at renewal, possible billing recovery, credits owed and confirmed savings
  as separate figures that never count a seat twice. A saving is confirmed only by a later vendor statement, a
  recovery only by a posted invoice.
- **154.19 Renewal and notice deadlines** *(planned)* —
  commitment end, auto-renewal, notice deadline and the last date a reduction is possible, from the actual
  terms; an unknown deadline is shown as unknown. Reminders at 90, 60, 30, 14 and 7 days and before the notice
  date extend the existing renewal alerts.
- **154.20 Licensing workspace** *(planned)* —
  an overview with customers, subscriptions, assignments, reconciliation, unused licenses, billing
  discrepancies, renewals, vendor mapping, sync health and savings history; filters, saved views and exports,
  the age and coverage of the data next to each total, and every headline number opening its rows. Summaries on
  Customer 360 and the dashboard.
- **154.21 Daily reconciliation and grouped tickets** *(planned)* —
  a scheduled run after successful imports, a refresh on demand, and optional internal tickets grouped by
  customer and issue that are updated instead of created again each day.
- **154.22 Reviewed corrections** *(planned)* —
  acknowledge, assign, snooze, exempt, dispute, propose, approve, reject and reopen, with the full history. A
  billing correction is a draft with a before and after preview and separate approval; a vendor-side change
  becomes a tracked manual task unless a supported write is switched on, and it closes only when later data
  confirms it.
- **154.23 License checks before invoicing, hiring and leaving** *(planned)* —
  open differences shown before an invoice is approved, spare seats offered before new ones are bought, and
  unused licenses and vendor charges checked when a person leaves or a contract ends.
- **154.24 Owner report and customer review report** *(planned)* —
  a monthly internal report, and a customer report with approved recommendations only: no wholesale cost,
  margin, internal notes or other customers' data in any customer view, export, e-mail or ticket.
- **154.25 Guide, sample data and acceptance run** *(planned)* —
  setup guide, permissions and vendor support tables, a sample customer with a worked example, and tests for
  customer separation, failed or partial syncs, currencies, terms and large installations.

**Sizing:** **XL**.

</details>

---

<a id="phase-155"></a>

## Phase 155 — Cloud administration for Microsoft 365 and Google Workspace **(XL · P1 · cloud)** [planned]
<!-- phase: ws=D area=integrations view=next deps="109, 111, 116, 154" next="155.1 to 155.5: cloud area, capability matrix, connection checks and the shared approval path" -->
**Status:** ⬜ Planned · **Priority:** P1 · **Workstream:** D. RMM & Platform Integrations · **Area:** Integrations · **Depends on:** 109, 111, 116, 154  
**Next:** 155.1 to 155.5: cloud area, capability matrix, connection checks and the shared approval path

<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-29. Manage a customer's Microsoft 365 and Google Workspace accounts, groups, mailboxes and access from
the customer's record, with every change previewed, approved by a second person and checked afterwards. Extends Phase 109:
the Microsoft 365 inventory (109.1, 109.2) and the approved onboarding and offboarding steps (109.3) are the base, the
Google Workspace inventory stays 109.4, and scheduled refresh with an approved baseline stays 109.5. They are not
counted again here. Security assessment is [Phase 156](#phase-156). Not started; nothing below is available yet.

What a tenant allows depends on its edition, granted permissions and the provider's API. Actions that are not possible
are explained with manual steps and never reported as done.

- **155.1 Cloud area on the customer record** *(planned)* —
  overview, users, mailboxes, groups, access, licenses, security, changes and connections in Customer 360,
  always naming the customer, tenant, provider, last refresh and whether changes are allowed; several tenants
  and both platforms per customer. A read-only queue across customers; no bulk change across customers.
- **155.2 What each tenant supports** *(planned)* —
  a per-tenant list of what can be viewed and changed, based on permissions, roles, edition, directory source
  and connection health, with the reason and the manual alternative for everything that is not available.
- **155.3 Tenant connection and disconnect checks** *(planned)* —
  guided verification of customer, tenant, domains, partner relationship (including expiry) and granted
  permissions, detection of duplicate or wrong-customer connections, a first-day report, and an approved
  handover that ends jobs and access without deleting customer data.
- **155.4 Google Workspace administration connection** *(planned)* —
  a dedicated connection with only the permissions its functions need; the existing licensing connection (73.1)
  never gains administrative access.
- **155.5 One approval path for every cloud change** *(planned)* —
  the second-person approval, fresh sign-in check and read-back of 109.3 for all new actions, bound to the exact
  tenant, object, before and after values and ticket. An outdated approval stops the change, an uncertain write
  is never repeated blindly, and changes can be switched off per provider and tenant.
- **155.6 Microsoft 365 users** *(planned)* —
  create, edit, enable and disable accounts, invite guests, reset credentials with a secure handover, end
  sessions, and set managers and licenses. Attributes owned by an on-premises directory are pointed to their
  source.
- **155.7 Microsoft 365 groups and Teams membership** *(planned)* —
  create and edit supported groups, owners and members, with direct, nested and rule-based membership shown; the
  last owner, rule-based and privileged groups are protected.
- **155.8 Exchange Online worker** *(planned)* —
  an optional separate worker for Exchange functions Microsoft Graph does not offer: fixed, reviewed operations
  only, one tenant per session, least privilege. Everything else keeps working without it.
- **155.9 Exchange mailboxes and delegation** *(planned)* —
  user, shared, room and equipment mailboxes, aliases, forwarding, automatic replies, and Full Access, Send As
  and Send on Behalf managed separately. Size, archive, holds and retention are checked before a conversion or
  license removal; message content is never read.
- **155.10 Distribution lists and mail-enabled security groups** *(planned)* —
  owners, members, addresses, moderation, permitted senders and external senders, with the calculated recipients
  of dynamic lists shown but not edited.
- **155.11 Google Workspace users** *(planned)* —
  create, edit, suspend and restore accounts, aliases, organizational unit, password reset with a secure
  handover, sign-out, 2-Step Verification status and licenses.
- **155.12 Google Groups** *(planned)* —
  create and edit groups, owners, managers and members, nesting, posting, moderation, external access and
  collaborative inbox settings.
- **155.13 Gmail delegation and shared drives** *(planned)* —
  delegates, send-as addresses, forwarding and vacation replies where the API allows it; shared drive members,
  external sharing and ownership transfer plans with a completion check.
- **155.14 Who has access to what** *(planned)* —
  "What can this person access?" and "Who can access this?" across direct, group, delegated and external access,
  marking what is verified, inferred or not covered. Dated access reviews with decisions and follow-up tickets
  extend 111.2 to customer tenants.
- **155.15 Joiners, movers and leavers** *(planned)* —
  role templates, comparison with an existing user without copying sensitive access, extra seat cost shown first
  and spare seats reused (154.23), scheduled start and end, and leaver plans that keep mailboxes and files safe
  before licenses are released. Extends 109.3, 106.5 and the runbooks of Phase 38 to both platforms.
- **155.16 Leave and time-limited access** *(planned)* —
  dated absence, temporary delegation, contractor end dates and return to work. Returning never undoes changes
  made in between or reactivates an account suspended for an incident; an expiry that cannot be confirmed raises
  an alert.
- **155.17 Configuration baselines and staged rollout** *(planned)* —
  versioned defaults, customer groups and exceptions with clear precedence, compared per tenant, then observed,
  piloted, verified and widened with stop conditions. There is no "apply everywhere" action; each tenant's
  change needs its own approval. Uses the approved snapshots of 109.5.
- **155.18 Configuration history and selective restore** *(planned)* —
  encrypted snapshots of supported settings, comparison of two dates, and a restore proposal per setting that
  checks for later changes. Not a mailbox or file backup.
- **155.19 Compromised account investigation** *(planned)* —
  one case with sign-ins, authentication changes, forwarding, inbox rules, delegates, app consents and related
  alerts on a timeline, gaps in the evidence stated, linked to the security incident, with containment steps a
  person approves.
- **155.20 Sign-in and account help on the ticket** *(planned)* —
  the right user and tenant opened from the ticket with recent changes, account state, licenses, mailbox quota
  and provider incidents, and a "Why can't this person sign in?" checklist.
- **155.21 Mail delivery help and mail domain health** *(planned)* —
  trace a message by sender, recipient and time without reading its content, and compare mail records with the
  expected configuration using the domain data already collected (116.8, 116.9, 118.10). DNS changes stay
  manual.
- **155.22 Provider incidents and announced changes** *(planned)* —
  Microsoft and Google incidents, maintenance and retirements matched to the customers they affect: one internal
  incident with separate customer tickets, deadlines and owners. Extends the service health of 109.2.
- **155.23 Background job control** *(planned)* —
  a visible queue of failed cloud jobs, limits per tenant, late and repeated event handling, and a pause switch
  per connection, customer or job type.
- **155.24 Administrator roles, apps and consents** *(planned)* —
  permanent and eligible administrator roles, connected apps with their publisher, permissions, owners and
  credential expiry, new or unused high-impact consents, and owner confirmation. Nothing is granted or revoked
  automatically.
- **155.25 Devices, teams and sharing without an owner** *(planned)* —
  stale or duplicate device records across the directory, device management (106.6), RMM and assets; teams,
  groups, sites and shared drives without an owner; external sharing and storage trends. No scoring of
  employees.
- **155.26 Setup guides, demo tenants and acceptance tests** *(planned)* —
  permissions per action, consent and revocation steps, worker installation, a table of supported operations per
  platform, synthetic demo tenants and tests that two customers, and two tenants of one customer, stay separate.

**Sizing:** **XL**.

</details>

---

<a id="phase-156"></a>

## Phase 156 — Clientst0r Cloud Security Engine **(XL · P1 · security)** [planned]
<!-- phase: ws=F view=next deps="109, 118, 155" next="156.1 one-time source review with provenance and licenses" -->
**Status:** ⬜ Planned · **Priority:** P1 · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** 109, 118, 155  
**Next:** 156.1 one-time source review with provenance and licenses

<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-29. A self-hosted assessment of Microsoft 365 and Google Workspace security settings that runs inside
Clientst0r, explains each result with its evidence and follows it to a verified fix. **It does not exist yet.**

The plan is to take in reviewed parts of [ScubaGear](https://github.com/cisagov/ScubaGear) and
[ScubaGoggles](https://github.com/cisagov/ScubaGoggles), published by the Cybersecurity and Infrastructure Security
Agency (CISA), once, with attribution and license records, and to maintain the result here from then on. CISA has not
endorsed or certified Clientst0r or this work.

Results feed the existing risk assessment (118.7, 118.10, 118.11) and security incidents instead of a second risk score.
The engine only reads; changes go through the approval path of 155.5.

- **156.1 One-time source review** *(planned)* —
  fixed versions of both projects reviewed file by file before use: origin, version, checksum, license,
  dependencies, network calls and permissions recorded; anything unclear or unsuitable stays out and the gap is
  listed.
- **156.2 Credits and license notices** *(planned)* —
  a Sources & Credits page, third-party notices, a component list and credits on reports, naming the exact
  versions and what was changed.
- **156.3 Control catalog and coverage table** *(planned)* —
  every control of the selected versions with its original and local id, product, required permission, severity,
  guidance and status (included, rewritten, not covered and why); local additions are marked as such.
- **156.4 Microsoft 365 collector** *(planned)* —
  reads the settings the controls need with a read-only identity and stores them as a dated, versioned
  inventory.
- **156.5 Google Workspace collector** *(planned)* —
  the same for Google Workspace, with its own connection and permissions.
- **156.6 Repeatable evaluation** *(planned)* —
  the stored inventory is evaluated without network or credentials; the same input, rules and exceptions give
  the same result, and each report records its engine, rule and baseline versions, evidence date and coverage.
- **156.7 Isolated assessment worker and command line** *(planned)* —
  optional scheduled or on-demand runs outside the web process, one tenant at a time, with short-lived
  credentials, time and resource limits, cleaned-up temporary files and redacted logs. A partial run never
  replaces the last complete one.
- **156.8 Works without the original projects** *(planned)* —
  building, installing, updating and running need no access to the original projects, with automated checks that
  fail on a hidden download or a missing notice. Reading a live tenant still needs the Microsoft or Google API;
  saved inventories can be evaluated offline.
- **156.9 Import of ScubaGear reports** *(planned)* —
  upload existing Microsoft 365 result files without installing the scanner; a report for another or
  unidentified tenant is held back, and nothing in the file is executed.
- **156.10 Import of ScubaGoggles reports** *(planned)* —
  the same for Google Workspace result files; importing a file twice changes nothing, and partial or unknown
  versions never close a finding.
- **156.11 Results that say what is known** *(planned)* —
  pass, fail, manual review, unknown, unsupported, stale, exception and not applicable, with the share of
  controls covered. Missing data is never a pass or a fail, enrollment is not enforcement, and a score is not a
  compliance claim.
- **156.12 Security baseline per tenant** *(planned)* —
  administrator and user sign-in protection, emergency access, standing privileges, stale accounts and guests,
  app consents, legacy sign-in, forwarding, external sharing, audit logging, mail protection and recovery
  settings, each with the recommended state, its impact and the fix.
- **156.13 Exceptions, drift and history** *(planned)* —
  accepted exceptions with an owner and end date beside the original result; new, resolved and returned findings
  between runs; earlier results kept unchanged when rules change, with a side-by-side re-evaluation.
- **156.14 Remediation plan before any change** *(planned)* —
  exact change, affected accounts, license needs, lockout risk, pilot group, check and way back; report-only
  first where the provider offers it. Tenant-wide sign-in, mail flow, DNS and sharing policies are never changed
  from a scan: high-risk steps become a manual runbook.
- **156.15 One finding, one owner, one confirmed fix** *(planned)* —
  results from the engine, imported reports, custom standards and provider alerts linked to one finding and one
  ticket while each source keeps its own evidence. A finding is resolved only by fresh evidence, not by a
  renamed control, lost permission or expired scan.
- **156.16 Scheduled reviews and alerts** *(planned)* —
  configurable daily checks, internal tickets for serious findings, and warnings for expiring credentials,
  exceptions and overdue reviews.
- **156.17 Customer security review and operations report** *(planned)* —
  a plain-language monthly review of outcomes, remaining risks, accepted exceptions and open actions as a
  preview staff release, added to the business review (89.2), and an internal report of unassigned findings,
  blocked approvals and collector failures.
- **156.18 Maintaining the rules here** *(planned)* —
  instructions to add, revise, retire and test a control using this repository only, reference test data, a
  review register that separates automated checks from human sign-off, and a way back to the previous rule
  version.
- **156.19 Guides, sample tenants and acceptance tests** *(planned)* —
  setup and permission guides for both platforms, synthetic tenants, an offline installation test, and a full
  walk from collection to a confirmed fix for each provider.

**Sizing:** **XL**.

</details>

---

<a id="phase-157"></a>

## Phase 157 — Security transparency and installation health **(L · P1 · security)** [in progress]
<!-- phase: ws=F view=now deps="117, 151" next="157.13 and 157.15 with a real Snyk account; 157.14 with a hosted database" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** 117, 151  
**Next:** 157.13 and 157.15 with a real Snyk account; 157.14 with a hosted database

<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-29. Someone who evaluates Clientst0r can read what is protected, from whom and with which limits, and
check it. An administrator sees the state of the own installation. All results are the project's own; there has been no
outside audit. A [scope for one](security/trust/INDEPENDENT_REVIEW_SCOPE.md) is prepared.

- **157.1 Security statements as data** *(shipped v3.17.932)* —
  `security/trust-v1.json` holds each published statement, check, connection and release file with version, commit, date, evidence and limits; [EVIDENCE.md](security/trust/EVIDENCE.md) is generated from it. A statement turns stale when its code changes in a release.
- **157.2 Release files with checksums, component lists and provenance** *(shipped v3.17.932)* —
  a workflow adds source archive, extension ZIP, component lists, checksums and provenance to each published release. v3.17.932 is the first release with them; checksums, attestations and a rebuild of the source archive were checked on 2026-12-30. [How to verify a release](security/trust/VERIFY_A_RELEASE.md).
- **157.3 Who sees what, per surface** *(shipped v3.17.932)* —
  [customer visibility](security/trust/CUSTOMER_VISIBILITY.md) of tickets, notes, time, expenses, files, AI notes and RMM details in the portal, APIs, exports and e-mail, with tests for two customers and delegated staff.
- **157.4 Vault gates and key recovery** *(shipped v3.17.932)* —
  [which operation passes which gate](security/trust/VAULT_GATES.md), and a [recovery run](security/trust/KEY_RECOVERY.md) on a disposable installation.
- **157.5 List of outbound connections with a drift check** *(shipped v3.17.932)* —
  [75 connections](security/trust/OUTBOUND_CONNECTIONS.md) with trigger, data, default and how to turn each off; CI stops a new destination that nobody reviewed.
- **157.6 AI data flows and integration credentials** *(shipped v3.17.932)* —
  [what each AI feature sends](security/trust/AI_DATA_FLOWS.md) (OPTIONAL AI), and [what each integration may do](security/trust/INTEGRATION_CREDENTIALS.md) and how to revoke it.
- **157.7 Security Center for this installation** *(shipped v3.17.932)* —
  `/core/security/center/`, superusers only: 40 read-only checks with reason, steps and a way back, exceptions with an end date, a redacted report and JSON export. Nothing is sent anywhere.
- **157.8 Corrected public statements** *(shipped v3.17.932)* —
  README, security policy, About page, privacy policy and data protection guide say what the code does; statements that did not hold were withdrawn or narrowed. Examples for database TLS, Microsoft sign-in, AI keys and Snyk were corrected on 2026-12-30.
- **157.9 One AI switch and one set of limits for every AI feature (OPTIONAL AI)** *(shipped v3.17.932)* —
  receipt reading with Google Cloud Vision follows the master switch; documentation, floor plans, receipts and property import have the request, token and size limits and an audit entry without the text.
- **157.11 Limits and confirmation around stored secrets** *(shipped v3.17.932)* —
  My Vault items and vault attachments: 60 an hour per user. Data export asks for password and code. Opening a Secure Note writes an audit entry first. At most 20 API keys created or rotated an hour.
- **157.12 Microsoft 365 requests stay on Microsoft Graph** *(shipped v3.17.932)* —
  a request with a Microsoft 365 token goes to graph.microsoft.com only, next-page links included, and a repeated page link ends the read.
- **157.10 Encrypted country lookup and choice for address lookups** *(shipped v3.17.939)* —
  while the local country database is missing, countries are looked up at DB-IP over HTTPS, and a switch on the firewall page turns that off. With the Location maps module off, no address or position is sent to a map, property or picture service.
- **157.13 Snyk schedule and scan types follow the settings page** *(shipped v3.17.933)* —
  automatic scans use the frequency and scan types of the Snyk page once automated scans are switched on (off by default). A scan that failed or can't be read is shown as failed instead of clean, and code and infrastructure findings are counted.
- **157.15 Snyk container scan names its image** *(shipped v3.17.934)* —
  the Snyk page has a field for the image to scan. Without one the scan fails and says why. Findings of an image never offer a fix on this server.
- **157.14 TLS for the database connection** *(shipped v3.17.935)* —
  an encrypted connection to a MariaDB or MySQL server on another host, with its certificate and name checked, for the application, backups and restores. System Status shows what the connection uses.

</details>

<a id="phase-158"></a>

## Phase 158 — Cryptographic security and post-quantum readiness **(XL · P1 · security)** [in progress]
<!-- phase: ws=F area=security view=now deps="118, 157" next="trial of the beta with a first customer, then real mail, AI and official sources (158.6, 158.19, 158.21)" -->
**Status:** 🔵 In progress · **Priority:** P1 · **Workstream:** F. Security & Administration · **Area:** Security · **Depends on:** 118, 157  
**Next:** trial of the beta with a first customer, then real mail, AI and official sources (158.6, 158.19, 158.21)


<details markdown="1">
<summary>Details and acceptance criteria</summary>

Requested 2026-12-31 as a highlighted feature. Optional and off by default. Where cryptography is used, which policy it
meets, what has to change by when and what that costs, from authorized records only: nothing is scanned or attacked, and
no key or password is collected. Policy dates come from official publications and say who they bind.

- **158.1 Module switch, feature switches and emergency stop** *(partial — switches per feature, customer, site and collection category and the emergency stop, which also refuses drafts with AI and holds e-mails and push messages, shipped v3.17.938 as a beta; first use with a real customer planned)* —
  off by default for new and existing installs, with switches per feature, customer, site and collection category; the main switch overrides all of them. An emergency stop refuses collection, assessments and integration activity and drafts with AI, and holds messages.
- **158.2 Collection authorizations** *(partial — authorizations with preview, approval, exclusions and revocation, shipped v3.17.938 as a beta; first use with a real customer planned)* —
  evidence is accepted only under an approved, current authorization for that customer, source and category. Exclusions win, revocation applies to the next record, and the module never connects to an address someone enters.
- **158.3 Algorithm classification** *(partial — classification of the names in the built-in list, shown on the inventory page, shipped v3.17.938 as a beta; more vendor names planned as sources are connected)* —
  vendor names mapped to one algorithm with the original kept; an unrecognized name stays unknown.
- **158.4 Cryptographic inventory with evidence history** *(partial — inventory from imports, website checks, documented VPNs and backup plans, device management and RMM records, shipped v3.17.938 as a beta and tested with invented records only; records from connected applications planned)* —
  one record per use of an algorithm, with source, state, confidence and age of the evidence. Disagreeing sources are flagged and both kept. No key material is stored.
- **158.5 Imports and cryptographic bill of materials** *(partial — import with preview, both exports, snapshots, history and comparison, shipped v3.17.938 as a beta; a trial with files from real tools planned)* —
  CycloneDX, JSON and CSV import with preview and history, bill of materials export, snapshots and comparison.
- **158.6 Standards as versioned data** *(partial — versioned policies with review, impact preview, rollback, own policies, a policy per customer and four official profiles (NIST, US joint statement, Germany, United Kingdom), shipped v3.17.938 as a beta; the weekly check of the official pages is included but was tested with simulated answers only, never against the real pages; rollout of a new version in stages planned)* —
  policy profiles from official publications with source, date and who they bind; reviewed updates with preview and rollback.
- **158.7 Findings and explainable risk classes** *(partial — findings with their reasons, and state and person for many findings at once, shipped v3.17.938 as a beta; first use with a real customer planned)* —
  unknown is shown as unknown and never as compliant.
- **158.8 Post-quantum readiness and long-term confidentiality** *(partial — readiness figures, vendor answers, business facts, confidentiality periods and what operating systems and libraries can do, each with its source, shipped v3.17.938 as a beta; Linux distributions in the list of systems planned)* —
  separate figures for coverage, compliance, capability, deployment and verified deployment.
- **158.9 Dashboards, Customer 360 and asset pages** *(partial — customer pages, Customer 360 tab, asset panel, record history, a dashboard for all customers and for one with filters, trends and saved views, and findings across customers, shipped v3.17.938 as a beta; movable panels planned)* —
  overview for all customers and for one, with a tab at the customer and the asset.
- **158.10 Setup and task wizards with built-in guide** *(partial — guided setup that follows the real settings, and eleven task guides, shipped v3.17.938 as a beta; guides for integrations planned)* —
  guided steps from authorization to the first assessment, with plain-language explanations.
- **158.11 Vendor readiness** *(partial — product list with statements, sources and prepared questions, shipped v3.17.938 as a beta; the list starts empty; a list of common products to start from planned)* —
  support, required upgrade and announced plans per product, with source and date checked.
- **158.12 Agit8or Connect inventory contracts** *(partial — receiving side with thirteen messages of crypto-inventory version 1, their checks, a page per customer and pausing, shipped v3.17.938 as a beta, but not offered to any application and never tried with one; support in other applications planned)* —
  receiving side in Clientst0r. The connected applications are integration pending.
- **158.13 Migration planner with scenarios** *(partial — seven approaches side by side, approval and frozen plans, shipped v3.17.938 as a beta; first use with a real customer planned)* —
  actions by period, dependencies, unmet deadlines and budget shortfalls side by side.
- **158.14 Tickets, projects and quotes from findings** *(partial — tickets for one or several findings, one automatic ticket per assessment, projects and draft quotes, shipped v3.17.938 as a beta; first use with a real customer planned)* —
  no duplicates, preview for large actions; a closed ticket never verifies a finding.
- **158.15 Cost forecast** *(partial — estimates, budgets, planned against actual and forecasts by quarter or year, also across customers, shipped v3.17.938 as a beta; first use with real prices planned)* —
  estimated, quoted, approved and actual cost kept apart; unknown prices are marked unknown.
- **158.16 Exceptions with an end date** *(partial — requests, approval by a second person, customer consent, reminders as an alert and scheduled expiry, shipped v3.17.938 as a beta; first use with a real customer planned)* —
  request, approval, reminder and automatic return to review.
- **158.17 Report center with catalog, builder and schedules** *(partial — a catalog of 130 reports (129 available, one without a verified source), own templates, schedules, portal publishing and messages with a sign-in link to chosen people, shipped v3.17.938 as a beta; the messages were never sent through a real mail server; time zones, maintenance windows, reports started by an event, and charts, sorting, grouping, filters, preview and period comparison in own templates planned)* —
  the requested report catalog from shared datasets, in PDF, Excel, CSV, JSON and HTML.
- **158.18 Customer portal pages** *(partial — totals, published reports, questions with recorded answers and customer consent to an exception, shipped v3.17.938 as a beta; first use by a real customer planned)* —
  off by default; only what was published to the customer.
- **158.19 Alerts and digests** *(partial — alerts, own subscriptions, daily and weekly messages, quiet hours, pausing and passing on, shipped v3.17.938 as a beta; messages were never sent through a real mail or push service; a trial with real services and with alerts from a connected application planned)* —
  grouped, without repeats or secrets.
- **158.20 API for the module** *(partial — version 1 with reading, handing in records and assessing, shipped v3.17.938 as a beta, its fields may still change during the beta; a fixed version after the beta planned)* —
  scoped keys, pagination and limits; no endpoint takes a network target.
- **158.21 Assistance with explanations and summaries (OPTIONAL AI)** *(partial — thirteen kinds of drafts with a preview of what is sent, checks on the answer and approval by a person, shipped v3.17.938 as a beta; never tried with a real AI provider; a trial with one planned)* —
  off by default; never decides a classification, approval or authorization.
- **158.22 Retention, health page and audit trail** *(partial — periods, preview, daily cleaning, hold, removing a customer and the health page, shipped v3.17.938 as a beta; figures of integrations planned)* —
  retention preview and clean-up, job state and a diagnostic export without secrets.
- **158.23 Demo data, screenshots and measured limits** *(partial — invented demo data, six guide figures and measured limits with 1,000 invented customers, shipped v3.17.938 as a beta; measurements on a MariaDB server and automated accessibility and small-screen tests planned)* —
  fictional customers only, kept apart from real records.

</details>

<a id="related-documents"></a>

## Related planning documents

| Document | Covers |
|---|---|
| [Platform program](plans/platform-program/README.md) | Stages, areas, development rules, completion checklist |
| [Clientst0r audit](plans/platform-program/CLIENTST0R_AUDIT.md) · [Rem0te audit](plans/platform-program/REM0TE_AUDIT.md) | Code audits of 2026-11-20 behind the statuses |
| [Rem0te feature expansion](plans/platform-program/REM0TE_FEATURE_EXPANSION_ROADMAP.md) | Stage 8 backlog |
| [Cross-platform requirements](plans/platform-program/CROSS_PLATFORM_REQUIREMENTS.md) | Windows, Linux, macOS, MDM and backup responsibilities |
| [Billing program](plans/msp-billing-program/README.md) | Billing, quoting, CRM discovery specification |
| [Backup integrations](plans/backup-integrations/README.md) | St0r, Comet and unified backup management |
| [Device management](plans/mdm/README.md) | MDM providers and workflows |
| [Backup, MDM and cross-platform overview](plans/BACKUP_MDM_CROSS_PLATFORM_ROADMAP.md) | Combined plan |
| [Platform feature matrix](plans/MSP_PLATFORM_FEATURE_MATRIX.md) | Benchmark comparison (internal) |
| [Security review](plans/competitive/SECURITY_REVIEW.md) | Open findings |

<a id="maintaining"></a>

## How to update this roadmap

The **phase record** is the only place a status is written: the `## Phase N — …` header and the
`<!-- phase: … -->` line under it. Everything else on this page is generated from those records.

1. Header marker: `[planned]`, `[in progress]`, `[shipped — vX.Y.Z]` or `[complete]` — these feed
   `/core/roadmap.json` and the in-app roadmap page, so keep exactly these forms.
2. Record line: `ws` (workstream A–I), `area`, `stage`, `state` (`partial`, `blocked`, `deferred`, `verify`,
   `operational`), `view` (`now`, `next`, `later`), `order`, `deps`, `next`, `blocker`, `unblock`, `note`. Use double
   quotes for values with spaces; no double quotes or double hyphens inside values. Any other key or value is an
   error.
   - `area` — one or more of `psa`, `ticketing`, `billing`, `crm`, `documentation`, `security`, `integrations`,
     `reporting`, `usability`, comma-separated without spaces (`area=security,integrations`). Without it a phase
     takes its workstream's area: B billing, C documentation, D integrations, E CRM, F security, H reporting.
     Workstreams A, G and I span several areas, so their phases must name one. A phase counts toward more than one
     area only when `area=` lists them.
   - `state=operational` — shipped and in production use, with work still going on. Only with the `[in progress]`
     header marker; a finished phase changes its header instead.
3. When something ships: mark the sub-item in the phase's details `*(shipped vX.Y.Z)*`, update `next`, and when the
   whole phase is done change the header marker and move the phase's details to ROADMAP_HISTORY.md, leaving the
   link.
4. New phase: add the anchor `<a id="phase-N"></a>`, the header, the record line and a `**Status:**` line, plus a
   Details block; new phases are `[planned]`.
5. Run `python3 scripts/roadmap_dashboard.py`. This one command rewrites the generated tables and status lines and
   regenerates the development status graphic and data, [`docs/dev-status.svg`](dev-status.svg) and
   [`docs/dev-status.json`](dev-status.json) (shown at the top of the README, on the in-app roadmap page and in
   `/core/roadmap.json` under `dev_status`). `--check` fails when any of these files is out of date or a record is
   invalid (duplicate or unparseable phase, unknown key, state, view or area, a phase with no area, a header and
   state that contradict each other, counts that do not add up, a phase counted complete that still lists planned
   or partial items); the test suite and the Development status CI workflow run it on every push, and the workflow
   commits regenerated files on `main`. Commit the regenerated files in the same commit as the change.
6. Reconciliation: `--compare REF` (run by the pre-push hook against what the remote had, and by CI against the
   push's base) also fails when, compared with REF, a phase or a ROADMAP_HISTORY.md entry disappeared, a sub-item
   number (`N.M`) is gone from both files, or a phase newly counted complete has planned or partial items in its
   history section. Items change status or move to the history file; they are never deleted. Mark a withdrawn item
   `*(dropped — reason)*` and a withdrawn phase `state=deferred`. Install the hook once per clone with
   `scripts/git-hooks/install-pre-push.sh`.
7. Feature inventory: every item with a status annotation is a feature with an entry in
   [`docs/feature-inventory.json`](feature-inventory.json) — implementation level, test evidence, readiness and
   scope, kept separately. When an item's status changes, update its entry in the same commit; give a new
   unnumbered item an id with `python3 scripts/feature_extract.py`. `--check` fails when the inventory misses a
   feature, cites a test class or file that does not exist, contradicts the item's annotation, or when a phase
   recorded complete still holds unfinished features. The Progress block at the top and in the README comes from
   it; the method is in [Development status](DEVELOPMENT_STATUS.md).

### How the development status is counted

The three **progress indicators** (development completion, testing & validation, production readiness) are counted
per feature from the inventory — see [Development status](DEVELOPMENT_STATUS.md). The phase categories below
describe phases and are shown alongside, not used for those percentages.

Status comes only from the phase records above, never from commits or code. Each phase is in exactly one category:

| Category | Header marker | `state=` |
|---|---|---|
| Completed | `[shipped — vX.Y.Z]`, `[complete]`, `**— shipped**`, `**— complete**` | none |
| Awaiting verification | shipped / complete | `verify` |
| Operational | `[in progress]` | `operational` |
| In progress | `[in progress]` | none, or `verify` (verification applies to finished phases only) |
| Partial | not shipped / complete | `partial` |
| Blocked | not shipped / complete | `blocked` |
| Deferred | not shipped / complete | `deferred` |
| Planned | `[planned]` or none | none |

- **Completion %** = completed phases ÷ all phases, rounded half up to one decimal (0.0 with no phases). Phases
  awaiting verification are not counted as complete. The same formula is applied to each area's phases.
- **Active / inactive.** For phases that are not completed or awaiting verification: *active* when the record has
  `view=now`, or a sub-item in the phase section is annotated `*(shipped vX.Y.Z)*` or `*(partial … vX.Y.Z …)*` with a
  version within the last 20 patch releases of `config/version.py`; *inactive* when not active but started (in
  progress, operational, partial or blocked, or any shipped sub-item); otherwise *not started*. Because the window
  follows `config/version.py`, run the generator in the release commit that bumps the version.
- The method is also written out in `docs/dev-status.json` under `method`.
