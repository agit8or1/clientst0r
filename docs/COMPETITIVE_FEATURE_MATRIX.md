# Competitive feature matrix

> **Internal analysis — not product or marketing documentation.** Competitor product names appear here because the
> owner asked for a benchmark (2026-12-20). They must not be carried into `docs/ROADMAP.md`, the README, the About
> page or marketing prose (CLAUDE.md, "Wording for documentation").

Companion documents: [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md) (percentages and integration validation),
[IMPLEMENTATION_TRACKER.md](IMPLEMENTATION_TRACKER.md) (work items CP-*, waves), [TEST_EVIDENCE.md](TEST_EVIDENCE.md),
[KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md), [REM0TE_COMPATIBILITY.md](REM0TE_COMPATIBILITY.md). Earlier benchmarks
this updates rather than replaces: [plans/MSP_PLATFORM_FEATURE_MATRIX.md](plans/MSP_PLATFORM_FEATURE_MATRIX.md) and
[plans/competitive/GAP_ANALYSIS.md](plans/competitive/GAP_ANALYSIS.md) (2026-11-19, ten products, v3.17.719).

## Method

- **Clientst0r column** — read from the code on `main` v3.17.912 (`0c2d64062`), cross-checked with
  `docs/feature-inventory.json` and `docs/ROADMAP.md`. Status words: **Complete** (works as described; may lack a live
  vendor run), **Complete (not live-verified)** (built from vendor documentation, tested with mocked responses only),
  **Substantial**, **Partial**, **Early**, **Planned** (roadmap item, no code), **Missing** (no roadmap item before
  2026-12-20 and no code). Nothing was run for this document.
- **Competitor columns** — official vendor documentation only (product pages, pricing pages, help centres and
  documentation sites, official marketplaces), all accessed **2026-12-20**. Every cell has a source row with its URL
  in the [appendix](#appendix--sources). `Y` documented, `P` partial or limited, `A` add-on (separately licensed
  module or third-party product required), `–` not found on the pages reached (not proof of absence), blank = not
  assessed (capability outside that product's category).
- **Access limits** — 247 of 610 source rows rely on search-result text from the vendor's own domain because the
  page itself refused automated reading: docs.connectwise.com (sign-in redirect), the BrightGauge pages (HTTP 403),
  www.atera.com and support.atera.com (403), the Hudu help centre (403), lifecycleinsights.io (503) and its help
  centre (403). Those rows say "(search snippet)" in the appendix. Some CloudRadial rows cite the vendor's own blog;
  some ConnectWise marketplace listings are built by third parties and are counted as add-ons.
- **Product status notes** — MSP Manager is an N-able product (not Kaseya); still sold as of 2026-12-20.
  Lifecycle Insights is no longer sold to new customers; ScalePad ends its support after 2027-03-31.
  BrightGauge is now sold as ConnectWise "Reports and Dashboards". Kaseya 365 Ops is a bundle (Autotask, IT Glue,
  myITprocess, Quote Manager, ConnectBooster, Network Glue, MyGlue); its row values reflect the bundled modules.
- **Priority** — P0 blocks a production claim, P1 next increments, P2 within the program, P3 opportunistic.

Vendor codes: CWP ConnectWise PSA · AT Autotask PSA · HALO HaloPSA · SYN Syncro · ATR Atera · SO SuperOps ·
ITG IT Glue · HUDU Hudu · CWD ConnectWise Documentation (ITBoost) · MSPM MSP Manager · K365 Kaseya 365 Ops ·
QW QuoteWerks · CPQ ConnectWise CPQ · CR CloudRadial · LI Lifecycle Insights · BG BrightGauge.

## Commercial model and deployment

| Product | Pricing as documented | Self-hosted / on-premises |
|---|---|---|
| **Clientst0r** | Open source, no licence fee, unlimited customers and technicians, no paid tiers | Yes — `install.sh` (native) or `docker compose` |
| ConnectWise PSA | Quote-based packages (Essentials, Pro); no published per-user price | Yes — an on-premises edition is documented (search snippet) |
| Autotask PSA | Quote only; Essentials / Premium / Ultimate editions | No — "cloud-based platform" |
| HaloPSA | Per agent, GBP 66 per agent per month billed annually; onboarding packages required | Yes — on-premise prerequisites documented (SQL Server, IIS) |
| Syncro | Per technician, unlimited endpoints (Core $129, Team $179 per user per month, annual) | No |
| Atera | Per technician, unlimited devices; tier prices on the blocked pricing page (cited from vendor blog posts) | No — "cloud-based" |
| SuperOps | Per endpoint per month, unlimited technicians, 150-endpoint minimum, quote only | Not found |
| IT Glue | $29 / $38 / $44 per user per month, 36-month term, 5-user minimum | No — "strictly" SaaS |
| Hudu | $27 per user per month, no minimums; Radar discovery add-on | Yes — Docker on Ubuntu with a licence key |
| ConnectWise Documentation (ITBoost) | Quote-based tiers | Not found |
| MSP Manager | Quote only | No — "fully hosted" |
| Kaseya 365 Ops | $129 per user per month, 1-year term, 3-user minimum | No |
| QuoteWerks | $49 / $79 / $99 per concurrent user per month | Yes — Windows desktop on your own SQL Server, or Web |
| ConnectWise CPQ | Price on request; Basic up to 3 users | Not found |
| CloudRadial | Per portal user tiers ($145, from $795, from $1,795 per month) | No |
| Lifecycle Insights | No longer sold to new customers | No |
| BrightGauge | Flat monthly plans ($335 / $465 / $655), not per user | No (local agent only reaches on-premises data) |

## Capability matrix

### Phase 1 — Enterprise PSA: ticketing, dispatch, projects

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C1.1 | Ticketing: queues, statuses, priorities, custom fields | Complete | `psa/models.py` (Ticket, Queue), `psa/queues.py`, `psa/ticket_filters.py`; roadmap 10, 52, 113.18 | Y | Y | Y | Y | Y | Y |   |   |   | Y |   |   |   |   |   |   | — | P3 |  |
| C1.2 | E-mail to ticket (mailbox parsing, threading) | Complete | `psa/email_parsing.py`, `psa/imap_guard.py`, `psa/graph_outbound.py`; Phase 10 [complete] | Y | Y | Y | Y | Y | Y |   |   |   | Y |   |   |   |   |   |   | — | P3 |  |
| C1.3 | SLA with business-hours calendars and holidays | Complete | `psa/sla_calendar.py`, `psa/sla_calendar_customer.py`, `psa/models.py` SLACalendar; Phase 93 [in progress] | Y | Y | Y | P | Y | Y |   |   |   | P |   |   |   |   |   |   | One feature awaits readiness (inventory phase 93) | P2 | CP-1.1 |
| C1.4 | Dispatch board and technician scheduling | Complete | `psa/dispatch_board.py`, `psa/dispatch_views.py`; Phase 114 [shipped v3.17.837] | Y | Y | P | Y | – | P |   |   |   | Y |   |   |   |   |   |   | Dispatcher use on a live database not recorded (114.1) | P2 | CP-1.2 |
| C1.5 | Project management (phases, tasks, timeline, budgets) | Complete | `psa/models.py` Project, `templates/psa/project_timeline.html`; Phase 35 [complete] | Y | Y | Y | P | – | Y |   |   |   | – |   |   |   |   |   |   | — | P3 |  |
| C1.6 | Time entry and timesheet approval | Complete | Phase 25 [complete], Phase 101 ledger; `psa/ledger_views.py` | Y | Y | Y | P | P | P |   |   |   | P |   |   |   |   |   |   | — | P3 |  |
| C1.7 | Workflow and automation rules | Complete | `psa/workflow_engine.py`, `psa/workflow_dry_run.py`, `psa/workflow_runs.py`; Phase 14 and 91 [in progress] | Y | Y | Y | Y | Y | Y |   |   |   |   |   |   |   |   |   |   | Visual builder canvas not browser-verified (14.1) | P2 | CP-1.3 |
| C1.8 | Recurring and scheduled tickets | Complete | `scheduling/` (ScheduledTask), roadmap 11.9 note | Y | Y | Y | Y | Y | Y |   |   |   |   |   |   |   |   |   |   | — | P3 |  |
| C1.9 | Satisfaction (CSAT) surveys | Complete | `psa/csat.py`, `psa/models.py` TicketCSATSurvey; Phase 12; pulse checks Phase 66 | Y | Y | Y | A | Y | Y |   |   |   |   |   |   |   |   |   |   | — | P3 |  |

### Phase 2 — Contracts, billing, financial and accounting integrations

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C2.1 | Agreements with recurring billing | Complete | `psa/models.py` Contract, `psa/contract_terms.py`; Phases 1, 15, 70 [in progress] | Y | Y | Y | Y | Y | Y |   |   |   | P |   |   |   |   |   |   | Recurring charge generation from verified counts is Phase 92 (future scope) | P0 | CP-2.1 |
| C2.2 | Block hours and prepaid retainers | Complete | Phase 101 [shipped v3.17.751] prepaid-hour ledger, `psa/ledger_views.py` | Y | Y | Y | Y | Y | P |   |   |   |   |   |   |   |   |   |   | — | P3 |  |
| C2.3 | Usage billing from RMM, endpoint or license counts | Planned | Phase 92 (92.1–92.7, scope future, not started) | P | P | Y | Y | P | Y |   |   |   |   |   |   |   |   |   |   | No count snapshots or reconciliation feed billing | P0 | CP-2.1 |
| C2.4 | Invoicing: generate, approve, send | Complete | `psa/billing/`, `psa/billing_queue_views.py`, `psa/billing_integrity_views.py`; Phase 102 [in progress] | Y | Y | Y | Y | Y | Y |   |   |   | Y |   |   |   |   |   |   | Accounting read-back unverified against real QBO/Xero (102.13, 102.15) | P1 | CP-2.2 |
| C2.5 | QuickBooks Online | Complete (not live-verified) | `integrations/providers/accounting/quickbooks_online.py`; Phases 44, 71 | Y | Y | Y | Y | Y | Y |   |   |   | Y |   | A |   |   |   | Y | Never run against a real QBO company (71.11 sandbox verification, scope future) | P0 | CP-10.1 |
| C2.6 | Xero | Complete (not live-verified) | `integrations/providers/accounting/xero.py`; Phases 44, 71 | A | A | Y | Y | Y | Y |   |   |   | Y |   | A |   |   |   | Y | Never run against a real Xero organisation (71.11) | P0 | CP-10.1 |
| C2.7 | Stripe card and ACH | Complete (not live-verified) | `integrations/providers/payment/stripe.py`, `payments/`; 72.1 | A | P | Y | Y | – | Y |   |   |   |   | P | Y | P |   |   |   | Mocked HTTP only; needs test-mode keys | P1 | CP-10.1 |
| C2.8 | GoCardless direct debit | Complete (not live-verified) | `integrations/providers/payment/gocardless.py`; 72.2 | – | – | Y | – | – | – |   |   |   |   |   |   |   |   |   |   | Mocked HTTP only; needs sandbox keys | P2 | CP-10.1 |
| C2.9 | Sales tax (built-in and tax services) | Complete (not live-verified) | `tax/`, `integrations/providers/tax/avalara.py`, `taxjar.py`; 72.5, docs/TAX.md | A | Y | A | P | P | P |   |   |   |   |   | Y |   |   |   |   | Avalara/TaxJar never exercised with real accounts | P2 | CP-10.1 |
| C2.10 | Profitability per customer and agreement | Complete | Phase 75 [in progress, current items complete], Phase 76 [shipped], `executive/` | – | P | Y | P | – | Y |   |   |   |   |   |   |   |   |   |   | One calculation layer 110.1 (future scope) | P2 | CP-13.1 |

### Phase 3 — CRM, sales, procurement, quotes and warranty

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C3.1 | CRM opportunities and pipeline | Complete | `crm/models.py` Opportunity, `templates/crm/pipeline_kanban.html`; Phase 5 | Y | Y | Y | P | – | A |   |   |   |   |   | Y | P |   |   |   | Prospect assessments Phase 97 (future scope) | P2 | CP-3.1 |
| C3.2 | Quote builder with catalog and options | Partial | `psa/models.py` Quote, `psa/quote_contracting.py`, `psa/quote_invoicing.py`; Phase 68 price book | Y | Y | Y | Y | – | Y |   |   |   |   | Y | Y | Y |   |   |   | Price book in the editors, packages, optional items, revisions, margin guardrails: Phase 103 (future scope) | P1 | CP-3.2 |
| C3.3 | Distributor pricing and ordering | Partial | `integrations/providers/distributors/` (Ingram Xvantage, Pax8, TD SYNNEX), `psa/distributor_orders.py`; 73.2 | Y | A | Y | P | – | P |   |   |   |   | Y | Y | Y |   |   |   | No real distributor account run; Ingram still on sandbox paths; further distributors 73.3 (future) | P2 | CP-10.1 |
| C3.4 | E-signature and customer quote acceptance | Complete | `contracts/`, `portal/urls.py` quote sign; Phase 65 [in progress] | P | A | Y | P | – | P |   |   |   |   | Y | Y | Y |   |   |   | Legal wording review 65.10 (external) | P2 | CP-3.3 |
| C3.5 | Purchase orders and procurement | Complete | `psa/models.py` PurchaseOrder, `psa/receiving.py`, `psa/po_pdf.py`; Phases 4, 13, 73 | Y | Y | Y | Y | – | Y |   |   |   |   |   | P | P |   |   |   | Vendor bills 73.7 (future) | P3 |  |
| C3.6 | Warranty lookup and lifecycle | Complete (not live-verified) | `integrations/providers/warranty/` (Dell, HP, HPE, Lenovo); 17.5, 73.5 | A | – | P | Y | Y | – |   |   |   |   |   |   |   |   |   |   | Vendor APIs mocked only | P2 | CP-10.1 |

### Phase 4 — Clientst0r + Rem0te integration and unified ticket workspace

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C4.1 | RMM alerts create tickets | Complete | `integrations/rem0te/alerts.py`, `psa/routing/`; 63.x; cross-peer s4 | Y | Y | Y | Y | Y | Y |   |   |   | Y |   |   |   |   |   |   | Newer Rem0te alert kinds not in the contract (63.16) | P1 | CP-4.2 |
| C4.2 | Remote access from ticket or asset | Partial | `integrations/rem0te/routes_r3.py` (remote launch P6, 51.113), `integrations/providers/rmm/console.py` deep links | Y | Y | Y | Y | Y | Y |   |   |   | Y |   |   |   |   |   |   | Rem0te launch not in the cross-peer suite; setting stays off (51.113, in progress on another branch) | P1 | CP-4.1 |
| C4.3 | Run scripts or actions on an endpoint from a ticket | Complete | `psa_ai/services/rmm_actions.py`, `rmm_permissions/`; cross-peer s12 remediation chain | – | P | P | P | P | Y |   |   |   |   |   |   |   |   |   |   | Only one catalog action is remediable on Rem0te (R8) | P2 | CP-4.3 |
| C4.4 | Unified technician workspace | Complete | `psa/ticket_workspace.py`, Phase 52 [shipped v3.17.812] | – | Y | Y | P | – | Y |   |   |   |   |   |   |   |   |   |   | Rem0te device summary P10 not built (51.113) | P2 | CP-4.1 |

### Phase 5 — IT documentation and physical infrastructure

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C5.1 | Structured documentation and flexible assets | Complete | `docs/`, `assets/`, Phase 53 [shipped] |   |   | P | P | P | P | Y | Y | Y |   |   |   |   |   |   |   | — | P3 |  |
| C5.2 | Relationship mapping | Complete | Phase 16 [shipped v3.17.303] |   |   | P | – | P | – | Y | Y | P |   |   |   |   |   |   |   | Duplicate graphs 107.4 (future) | P3 |  |
| C5.3 | Network diagrams and topology | Substantial | `docs/models.py` Diagram, `hardware/diagrams.py`; Phase 33 [in progress] |   |   | – | – | – | Y | A | Y | – |   | Y |   |   |   |   |   | No link-layer data source (SNMP/LLDP declined by the owner) | P3 |  |
| C5.4 | Racks and physical locations | Complete | `monitoring/models.py` Rack, `hardware/`, `locations/`; Phases 18, 55 |   |   | – | – | – | – | P | Y | P |   |   |   |   |   |   |   | — | P3 |  |
| C5.5 | Knowledge base and SOPs | Complete | Phase 22 [complete], `docs/` KB | Y |   | Y | P | Y | Y | Y | Y | Y |   |   |   |   |   |   |   | — | P3 |  |
| C5.6 | Network discovery and auto documentation | Substantial | `network_discovery/`, Phases 32, 33, 108 (future) |   |   | Y | Y | Y | Y | A | A | P |   | Y |   |   |   |   |   | Discovery scope approval Phase 108 (future) | P3 |  |

### Phase 6 — Credential and access governance

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C6.1 | Password vault scoped per customer | Substantial | `vault/`; Phase 151 [in progress] host-proof and envelope encryption |   |   | P | Y | Y | P | Y | Y | Y |   |   |   |   |   |   |   | 151.* in progress on other branches | P0 | CP-6.1 |
| C6.2 | Credential access audit trail | Complete | `audit/chain.py` hash chain, `audit/shipping.py` external copy; 151.8 |   |   | Y | Y | – | – | Y | Y | Y |   |   |   |   |   |   |   | Tamper-evident, not tamper-proof (see KNOWN_LIMITATIONS) | P2 |  |
| C6.3 | Credential rotation and expiry reminders | Partial | 151.19 rotation (partial), 151.20 password health (partial) |   |   | – | – | – | – | A | – | – |   | Y |   |   |   |   |   | 151.* in progress | P1 | CP-6.1 |
| C6.4 | Browser extension | Substantial | `clientst0r-extension/`, `vault/extension_views.py`; Phase 28 (server API; extension binary out of scope) |   |   | – | – | A | – | Y | Y | – |   |   |   |   |   |   |   | Extension not published to browser stores | P3 |  |
| C6.5 | Role-based access with granular permissions | Complete | `accounts/`, `tech_access/`, Phase 64 [complete]; `docs/security/authz-inventory.json` | P |   | Y | Y | Y | Y | Y | Y | Y |   |   |   |   |   |   |   | 117.4 / 117.49 in progress | P1 | CP-6.2 |
| C6.6 | Staff single sign-on (OIDC, Entra ID) | Substantial | `oidc_sso/`, Azure SSO in `accounts/`; 111.5 live check vs Keycloak | Y |   | Y | Y | P | Y | Y | Y | Y |   |   |   |   |   |   |   | form_post for Entra (117.139 not started); only Keycloak live-tested | P1 | CP-6.3 |
| C6.7 | MFA enforcement | Complete | `accounts/middleware.py` (TOTP required), 151.11 hardware keys (substantial) | Y |   | Y | P | Y | Y | Y | Y | P |   |   |   |   |   |   |   | Physical FIDO2 keys untested | P2 |  |

### Phase 7 — Customer 360 and vCIO

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C7.1 | Customer 360 page | Complete | `customer360/`, Phase 116 [in progress, 116.2 shipped] | – |   | Y | Y | Y | P | – | P |   |   |   |   |   | P | P |   | — | P3 |  |
| C7.2 | Technology alignment and standards scoring | Substantial | 116.6 technology standards, `readiness/`, `threat_exposure/` (Phase 118) | – |   | – | P | – | – | A | – |   |   | Y |   |   | Y | Y |   | Customer-facing alignment assessment templates are prospect-only (Phase 97, future) | P2 | CP-7.2 |
| C7.3 | Business review (QBR) reporting | Partial | 116.30 QBR facts, 118.23 / 119.28 QBR sections | A |   | – | P | – | P | A | – | – |   | Y |   |   | Y | Y | Y | Customer review reports 89.2 (future) | P1 | CP-7.3 |
| C7.4 | Customer IT roadmap and budget planning | Missing | No budget or initiative model (only AI budgets in `psa_ai/models.py`) | A |   | – | – | – | – | A | – |   |   | Y |   |   | P | Y |   | New: 116.43 | P1 | CP-7.1 |
| C7.5 | Customer health or risk score, transparent | Complete | `health_score/`, Phase 78 [shipped v3.17.814]; Phase 118 risk with weights shown | – |   | – | P | – | – | – | – |   |   |   |   |   | P | Y |   | Weights uncalibrated (118.3) | P2 |  |

### Phase 8 — AI and service intelligence

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C8.1 | AI ticket summary and reply drafts (OPTIONAL AI) | Complete | `psa_ai/assist_views.py`, Phase 56 | Y |   | Y | P | Y | Y |   | – |   |   |   |   |   | P |   |   | Not verified against live AI providers (153.50) | P2 | CP-8.1 |
| C8.2 | AI triage and categorisation (OPTIONAL AI) | Complete | `service_intelligence/`, Phase 115 | Y |   | Y | Y | P | Y |   | – |   |   |   |   |   | Y |   |   | Live-model trial pending (116.30) | P2 | CP-8.1 |
| C8.3 | AI documentation generation (OPTIONAL AI) | Complete | Document AI in `docs/`, 117.21 | P |   | P | – | – | P |   | P | – |   |   |   |   | Y |   |   | Not verified against live providers | P3 | CP-8.1 |
| C8.4 | AI governance: opt-in, data controls, budgets | Complete | `psa_ai/models.py` AIBudgetDay/Month, `psa_ai/permissions.py`, AI gateway (`config/settings_ai_gateway.py`) | – |   | Y | P | P | P |   | Y |   |   |   |   |   | P |   |   | Phase 90 guardrails (future) | P2 |  |
| C8.5 | Local or self-hosted AI model | Complete (not live-verified) | `psa_ai/models.py` provider `ollama`; 117.94 | – |   | – | – | – | – |   | – |   |   |   |   |   | – |   |   | Not checked against a real Ollama host | P2 | CP-8.1 |

### Phase 9 — Customer portal and co-managed IT

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C9.1 | Customer portal: tickets and invoices | Complete | `portal/urls.py` tickets, billing, payments | Y | Y | Y | Y | P | Y |   | P |   | P |   |   |   | Y |   |   | — | P3 |  |
| C9.2 | Service catalog and request forms | Complete | `portal/urls.py` requests, `psa/request_forms.py`; Phase 54 | A | – | Y | Y | P | – |   | – |   |   |   |   |   | Y |   |   | — | P3 |  |
| C9.3 | Co-managed IT (customer IT staff, restricted) | Missing | `core/models.py` TYPE_COMANAGED is a label only; no customer-technician role | P | Y | Y | – | – | – |   | – |   |   |   |   |   | Y |   |   | New: 77.10 | P1 | CP-9.1 |
| C9.4 | Portal access to documentation and assets | Partial | `portal/urls.py`: KB, files, vault, profile; no asset or document pages | P | A | P | P | P | – | A | Y | – |   | Y |   |   | P |   |   | Covered by 77.1 / 77.10 | P2 | CP-9.1 |
| C9.5 | Customer approvals in the portal | Complete | `portal/urls.py` approvals, quote sign, agreements | Y | A | Y | P | Y | P |   | – |   |   |   |   |   | Y |   |   | Change orders and deposits Phase 104 (future) | P2 | CP-3.2 |

### Phase 10 — Integration ecosystem

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C10.1 | Third-party RMM integrations | Complete (not live-verified) | `integrations/providers/rmm/` (13 providers incl. Rem0te) | Y | Y | Y | – | – | – | Y | Y |   |   | – |   |   |   |   | Y | Only Rem0te is exercised against a real peer | P0 | CP-10.1 |
| C10.2 | Microsoft 365, Entra ID, Intune | Partial | `integrations/providers/m365.py`, `mdm/providers/intune.py`; Phase 106, 109 (future) | P | Y | Y | Y | Y | Y | Y | Y |   |   |   |   |   |   |   | – | Structured tenant models and admin 109.* (future); no sandbox run | P1 | CP-10.2 |
| C10.3 | Google Workspace | Partial | License sync only (73.1); 109.4 inventory (future) | A | – | Y | Y | Y | P | P | P |   |   |   |   |   |   |   |   | No directory/inventory sync | P2 | CP-10.2 |
| C10.4 | Backup provider integrations | Complete (not live-verified) | `backup_monitoring/providers/` (Veeam, Comet, PBS, push); Phase 74 | A | Y | Y | P | A | Y | Y | Y |   |   |   |   |   |   |   | Y | Mocked only; further providers 74.x | P1 | CP-10.1 |
| C10.5 | Endpoint protection / EDR | Early | `security_alerts/adapters/defender.py` is a labelled reference stub; Phase 84 (future) | – | P | Y | Y | A | Y |   | – |   |   |   |   |   |   |   | Y | No working EDR connector | P1 | CP-10.3 |
| C10.6 | Public REST API | Complete | `api/`, `api_access/`, Phase 43 | Y | Y | Y | Y | Y | Y | Y | Y |   |   |   |   |   |   |   |   | — | P3 |  |
| C10.7 | Webhooks | Complete | `core/models.py` Webhook, WebhookOutbox, WebhookDelivery | P | Y | Y | P | Y | P |   | Y |   |   |   |   |   |   |   |   | — | P3 |  |

### Phase 11 — Migration and import tools

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C11.1 | Import from another PSA | Partial | `imports/migration/itflow.py` (95.2, synthetic export only) | A | P | Y | Y | P | P |   |   |   |   |   |   |   |   |   |   | ConnectWise, Autotask, HaloPSA, Syncro (95.3), Atera, SuperOps (new 95.10) | P1 | CP-11.1 |
| C11.2 | Import from documentation platforms | Complete | `imports/services/itglue.py`, `hudu.py`; Phase 61, 95.1 | – |   | – | – | – | P | P | Y | Y |   |   |   |   |   |   |   | Not run against a real export recorded | P2 | CP-11.2 |
| C11.3 | CSV / JSON import with mapping | Partial | `imports/services/csv_importer.py`, `tabular.py` | Y | – | Y | P | P | P | Y | P | Y |   |   |   |   |   |   |   | Generic JSON import (new 95.11); broader CSV 95.3 | P2 | CP-11.1 |

### Phase 12 — Performance, code quality and deployment

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C12.1 | Self-hosted deployment | Complete | `install.sh`, `docker/`, Phase 42; Install and upgrade CI green on 0c2d64062 | Y | – | Y | – | – | – | – | Y | – | – | – | Y | – |   |   | – | — | P3 |  |
| C12.2 | Documented high availability and scale limits | Missing | No HA reference architecture; scale profiles in `scripts/bench/bench_profiles.py`, dashboard at 10,000 clients (152.78) | – | – | – | – | – | – |   | – |   |   |   |   |   |   |   |   | New: 59.12, 59.13, 153.150 | P1 | CP-12.1 |
| C12.3 | Licensing model | n/a | Open source, self-hosted, no per-technician or per-endpoint fee | P | P |   | Y | Y |   | Y |   | P | – | Y |   | P |   | – | P | — | — |  |

### Phase 13 — Reporting and dashboards

| Id | Capability | Clientst0r status | Clientst0r evidence (code) | CWP | AT | HALO | SYN | ATR | SO | ITG | HUDU | CWD | MSPM | K365 | QW | CPQ | CR | LI | BG | Gap | Priority | Tracker |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C13.1 | Built-in dashboards with KPIs | Substantial | `core/dashboard_widgets.py`, Phase 152 [in progress] | Y | Y | Y | Y | Y | Y |   |   |   | P |   |   |   | Y | Y | Y | Owner mockup acceptance pending (152.16) | P1 | CP-13.2 |
| C13.2 | Custom report builder | Complete | Phase 26 [complete], `reports/` | Y | Y | Y | P | Y | Y |   |   |   | P |   |   |   | – | Y | Y | — | P3 |  |
| C13.3 | Drill-down from figure to records | Partial | `core/kpi_registry.py` (110.4 dashboards) | – | Y | – | P | P | – |   |   |   |   |   |   |   | – | – | Y | Report pages on the same definitions 110.7, definitions page 110.8 (future) | P1 | CP-13.1 |
| C13.4 | TV / wallboard mode | Partial | `scheduling/` wallboard (Phase 47), `reports/` wallboards | – | Y | P | P | – | – |   |   |   |   |   |   |   | – | – | Y | Phase 83 presentation mode and board editor (future) | P2 | CP-13.3 |
| C13.5 | Scheduled report delivery | Complete | 110.6 reliable scheduled reports | – | Y | Y | Y | Y | Y |   |   |   |   |   |   |   | – | – | Y | Real mail delivery check 110.9 (future) | P3 |  |

### Documented-support counts per capability

Counts of vendors (of the 16) whose official documentation shows Yes, Partial or Add-on for the row; blank cells are not counted.

| Id | Yes | Partial | Add-on | Not found | Clientst0r |
|---|---:|---:|---:|---:|---|
| C1.1 | 7 | 0 | 0 | 0 | Complete |
| C1.2 | 7 | 0 | 0 | 0 | Complete |
| C1.3 | 5 | 2 | 0 | 0 | Complete |
| C1.4 | 4 | 2 | 0 | 1 | Complete |
| C1.5 | 4 | 1 | 0 | 2 | Complete |
| C1.6 | 3 | 4 | 0 | 0 | Complete |
| C1.7 | 6 | 0 | 0 | 0 | Complete |
| C1.8 | 6 | 0 | 0 | 0 | Complete |
| C1.9 | 5 | 0 | 1 | 0 | Complete |
| C2.1 | 6 | 1 | 0 | 0 | Complete |
| C2.2 | 5 | 1 | 0 | 0 | Complete |
| C2.3 | 3 | 3 | 0 | 0 | Planned |
| C2.4 | 7 | 0 | 0 | 0 | Complete |
| C2.5 | 8 | 0 | 1 | 0 | Complete (not live-verified) |
| C2.6 | 6 | 0 | 3 | 0 | Complete (not live-verified) |
| C2.7 | 4 | 3 | 1 | 1 | Complete (not live-verified) |
| C2.8 | 1 | 0 | 0 | 5 | Complete (not live-verified) |
| C2.9 | 2 | 3 | 2 | 0 | Complete (not live-verified) |
| C2.10 | 2 | 2 | 0 | 2 | Complete |
| C3.1 | 4 | 2 | 1 | 1 | Complete |
| C3.2 | 8 | 0 | 0 | 1 | Partial |
| C3.3 | 5 | 2 | 1 | 1 | Partial |
| C3.4 | 4 | 3 | 1 | 1 | Complete |
| C3.5 | 5 | 2 | 0 | 1 | Complete |
| C3.6 | 2 | 1 | 1 | 2 | Complete (not live-verified) |
| C4.1 | 7 | 0 | 0 | 0 | Complete |
| C4.2 | 7 | 0 | 0 | 0 | Partial |
| C4.3 | 1 | 4 | 0 | 1 | Complete |
| C4.4 | 3 | 1 | 0 | 2 | Complete |
| C5.1 | 3 | 4 | 0 | 0 | Complete |
| C5.2 | 2 | 3 | 0 | 2 | Complete |
| C5.3 | 3 | 0 | 1 | 4 | Substantial |
| C5.4 | 1 | 2 | 0 | 4 | Complete |
| C5.5 | 7 | 1 | 0 | 0 | Complete |
| C5.6 | 5 | 1 | 2 | 0 | Substantial |
| C6.1 | 5 | 2 | 0 | 0 | Substantial |
| C6.2 | 5 | 0 | 0 | 2 | Complete |
| C6.3 | 1 | 0 | 1 | 6 | Partial |
| C6.4 | 2 | 0 | 1 | 4 | Substantial |
| C6.5 | 7 | 1 | 0 | 0 | Complete |
| C6.6 | 7 | 1 | 0 | 0 | Substantial |
| C6.7 | 6 | 2 | 0 | 0 | Complete |
| C7.1 | 3 | 4 | 0 | 2 | Complete |
| C7.2 | 3 | 1 | 1 | 5 | Substantial |
| C7.3 | 4 | 2 | 2 | 4 | Partial |
| C7.4 | 2 | 1 | 2 | 5 | Missing |
| C7.5 | 1 | 2 | 0 | 6 | Complete |
| C8.1 | 4 | 2 | 0 | 1 | Complete |
| C8.2 | 5 | 1 | 0 | 1 | Complete |
| C8.3 | 1 | 4 | 0 | 3 | Complete |
| C8.4 | 2 | 4 | 0 | 1 | Complete |
| C8.5 | 0 | 0 | 0 | 7 | Complete (not live-verified) |
| C9.1 | 6 | 3 | 0 | 0 | Complete |
| C9.2 | 3 | 1 | 1 | 3 | Complete |
| C9.3 | 3 | 1 | 0 | 4 | Missing |
| C9.4 | 2 | 5 | 2 | 2 | Partial |
| C9.5 | 4 | 2 | 1 | 1 | Complete |
| C10.1 | 6 | 0 | 0 | 4 | Complete (not live-verified) |
| C10.2 | 7 | 1 | 0 | 1 | Partial |
| C10.3 | 3 | 3 | 1 | 1 | Partial |
| C10.4 | 6 | 1 | 2 | 0 | Complete (not live-verified) |
| C10.5 | 4 | 1 | 1 | 2 | Early |
| C10.6 | 8 | 0 | 0 | 0 | Complete |
| C10.7 | 4 | 3 | 0 | 0 | Complete |
| C11.1 | 2 | 3 | 1 | 0 | Partial |
| C11.2 | 2 | 2 | 0 | 4 | Complete |
| C11.3 | 4 | 4 | 0 | 1 | Partial |
| C12.1 | 4 | 0 | 0 | 10 | Complete |
| C12.2 | 0 | 0 | 0 | 7 | Missing |
| C12.3 | 4 | 5 | 0 | 2 | n/a |
| C13.1 | 9 | 1 | 0 | 0 | Substantial |
| C13.2 | 7 | 2 | 0 | 1 | Complete |
| C13.3 | 2 | 2 | 0 | 5 | Partial |
| C13.4 | 2 | 2 | 0 | 5 | Partial |
| C13.5 | 6 | 0 | 0 | 3 | Complete |

## Gap summary per program phase

Partially implemented, missing and unverified items found by this analysis. "New" marks an item added to the
roadmap on 2026-12-20; the rest already had a roadmap id. Work items and waves: [IMPLEMENTATION_TRACKER.md](IMPLEMENTATION_TRACKER.md).

| Phase | Top gaps |
|---|---|
| 1 PSA | Little: every current PSA feature is implemented and tested. Dispatcher use on a live database (114.1) and the workflow canvas in a browser (14.1) are unverified. |
| 2 Billing | Usage billing from verified RMM/endpoint/licence counts (Phase 92, future scope) — all six PSAs document it at least partly (HaloPSA, Syncro and SuperOps fully); Clientst0r bills from hand-entered quantities. No accounting, payment or tax provider has been run against a real account (71.11 future, 72.1, 72.2, 72.5). |
| 3 Sales | Quote builder with price book, packages, optional items, revisions and margin guardrails (Phase 103, future); deposits and change orders (104, future); one more distributor beyond three, none live-verified (73.2, 73.3). |
| 4 Rem0te | Revision-3 routes built but off and not in the cross-peer suite; fixes and computer summary not built (51.113, in progress); scheduled `main` leg failing on approval enrolment (new tracker CP-4.4). |
| 5 Documentation | Ranked full-text search, attachments and expiring share links, per-asset field history (Phase 107, future); search at scale on MariaDB (113.30, in progress). |
| 6 Access | Vault hardening programme 151.* (in progress on other branches); Entra form_post (117.139); mobile token lifetime cannot be set from `.env` (**new 8.22**). |
| 7 Customer 360 / vCIO | **New 116.43** customer IT roadmap and budget (no model exists; documented by Kaseya 365 Ops via myITprocess and Lifecycle Insights, as an add-on for ConnectWise PSA and IT Glue, partly by CloudRadial); customer review / QBR reports (89.2, future); customer-facing alignment assessments are prospect-only (97, future). |
| 8 AI | Built and governed, but never called against a live provider (153.50, 117.94); AI guardrails and operations analyst (Phase 90, future). Clientst0r is the only product in the set with a documented local-model option (Ollama). |
| 9 Portal | **New 77.10** co-managed IT access (documented by Autotask, HaloPSA and CloudRadial, partly by ConnectWise PSA); unified customer dashboard and self-service (77.1–77.3, future); portal has no asset or document pages. |
| 10 Integrations | 62 of 64 integrations never run against a live account; no working EDR connector (Defender is a stub, Phase 84 future); Microsoft 365 administration and Google Workspace inventory (109, future); **new 59.14** integration validation register. |
| 11 Migration | ConnectWise PSA, Autotask, HaloPSA, Syncro (95.3) and **new 95.10** Atera, SuperOps sources; **new 95.11** generic JSON import; no importer has run on a real export. |
| 12 Performance / deployment | **New 153.150** scale acceptance at 60/1,200, 250/5,000, 500/10,000 across main pages; **new 59.12** HA reference architecture; **new 59.13** timed restore at scale; fresh MariaDB install ~49 min (51.158); coverage ratchet baseline not recorded. |
| 13 Reporting | Report pages on the same metric definitions and a definitions page (110.7, 110.8, future); wallboard presentation mode and board editor (83, future); dashboard owner-mockup acceptance (152.16). |

### Code-quality findings in the same sweep

- **Stub presented as such:** `security_alerts/adapters/defender.py` is labelled "reference stub — no live alerts" in
  the UI (honest; not counted as an integration).
- **Duplicates:** two RMM-console link paths (`integrations/providers/rmm/console.py` and per-provider device links)
  are intentional; duplicate graphs are tracked as 107.4; duplicate KPI pages as 110.1.
- **Large modules / bottlenecks:** `psa/models.py` 9,504 lines and four other modules above 2,000 (153.71);
  dashboard Needs Attention 0.4–0.8 s and map/client health ~1 s at 10,000 customers (152.78); per-widget
  wallboard queries (153.13).
- **Stale records corrected:** inventory 63.11 / 63.13 / 63.15 said "blocked on Rem0te contract items not yet
  shipped" — the contract shipped in Rem0te 0.158 and the request code exists (51.113); corrected with an audit note.
  `docs/CLIENT_DATA_PROTECTION.md` overstated the SSO TOTP skip and implied the mobile token lifetime could be set;
  corrected.
- **Docs out of step with roadmap:** Collabora live harness run (roadmap 62 note, 2026-11-13) vs inventory "never
  verified" (CP-10.4).

## Appendix — sources

Every competitor cell above, with the evidence phrase and URL. Access date for all rows: 2026-12-20.

### ConnectWise PSA (CWP)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C1.1 | Yes | "Ticketing" in both Essentials and Pro; service boards | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C1.2 | Yes | "Email connector" in Essentials and Pro | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C1.3 | Yes | Holiday table "for use with Calendars"; SLA timing can use office hours (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/090/020/070/130?psa=1 |
| C1.4 | Yes | Dispatch Portal: "Drag and drop a ticket to the desired resource" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/060/025?psa=1&v=20171 |
| C1.5 | Yes | Projects with phases and budget hours; Work Plan and "Gantt tabs" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/050/010/010/020?psa=1&v=20155 |
| C1.6 | Yes | "Time tracking (timesheets)" in both tiers | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C1.7 | Yes | Workflow Rules setup table; "Platform workflow automation" (RPA bots Pro only) | https://docs.connectwise.com/ConnectWise_Documentation/090/020/070/130?psa=1 |
| C1.8 | Yes | Ticket docs point to "Fixed Fee or Recurring tickets"; service template generation options (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/060/010/010/001?psa=1 |
| C1.9 | Yes | "Surveys (CSAT, NPS, project surveys)" in both tiers | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C2.1 | Yes | "Contract management (agreements)" (Pro); "Agreements and quote-to-cash" | https://www.connectwise.com/platform/psa |
| C2.2 | Yes | "One Time Block - A block of dollars or hours ... like a retainer" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/090/020/020/010?psa=1&v= |
| C2.3 | Partial | Cloud billing: "reconcile cloud vendor spreadsheets from any provider"; tracks license counts. RMM device-count billing comes from the RMM integrations. Whether cloud billing is separately licensed is not stated. | https://www.connectwise.com/platform/business-management/psa/cloud-billing |
| C2.4 | Yes | "Automated billing ... catches gaps before invoicing" (Billing and finance, Pro) | https://www.connectwise.com/platform/psa |
| C2.5 | Yes | "Accounting sync (e.g., QuickBooks)" and "GL integration" (Pro); certified Wise-Sync for QBO on marketplace | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C2.6 | Add-on | Wise-Sync: "real-time sync between ConnectWise PSA and both Xero and QuickBooks Online" (marketplace, search snippet) | https://marketplace.connectwise.com/cloud-accounting-integration-by-wise-sync |
| C2.7 | Add-on | ConnectWise Payments (formerly WisePay): card and ACH, separate product. No Stripe connector by ConnectWise; only Emersion (third party, not certified) names Stripe (search snippet) | https://marketplace.connectwise.com/wise-pay |
| C2.8 | Not found | No GoCardless integration found on the marketplace or in the docs | https://marketplace.connectwise.com/integration-partners/finance |
| C2.9 | Add-on | Avalara AvaTax listed as a "ConnectWise Invent certified vendor"; tax codes are native (search snippet) | https://marketplace.connectwise.com/integration-partners/finance |
| C2.10 | Not found | No per-customer or per-agreement profitability report confirmed on the pages reached | https://www.connectwise.com/platform/psa |
| C3.1 | Yes | "Opportunity and sales management" (Pro) | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C3.2 | Yes | "Quotes and proposals" (Pro); "CPQ quoting" | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C3.3 | Yes | "Vendor pricing and ordering (POs)" (Pro) | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C3.4 | Partial | Portal Quotes section: "view quotes to sign". Full e-signature is in CPQ. (search snippet) | https://docs.connectwise.com/ConnectWise_Unified_Product/NEW_ConnectWise_Customer_Portal |
| C3.5 | Yes | "Procurement and inventory" (Pro) | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C3.6 | Add-on | Marketplace apps: "Update Warranty", ScalePad Lifecycle Insights "Dell, HP, and Lenovo warranty lookups" (search snippet) | https://marketplace.connectwise.com/vendors/scalepad/lifecycle-insights |
| C4.1 | Yes | "Automatically turn alerts to CW PSA tickets, tying managed devices to the correct agreements" | https://www.connectwise.com/platform/psa |
| C4.2 | Yes | "ScreenConnect: Creating New Support Sessions from a Ticket" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/060/010/030?psa=1 |
| C4.3 | Not found | No script run from a PSA ticket documented on the pages reached | https://www.connectwise.com/platform/psa |
| C4.4 | Not found | No single ticket + device + docs view documented on the pages reached | https://www.connectwise.com/platform/psa |
| C5.5 | Yes | "Documentation (knowledge base)" in both tiers | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C6.5 | Partial | Member security levels, e.g. imports need "Admin security level access" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/015/050?psa=1 |
| C6.6 | Yes | ConnectWise SSO: users "redirected to that provider [Entra ID] before completing the PSA login" (search snippet) | https://docs.connectwise.com/ConnectWise_Business_Knowledge/Getting_Started_with_ConnectWise_Home_and_Single_Sign-On |
| C6.7 | Yes | "Mandatory Multi-Factor Authentication" for ConnectWise SSO, TOTP (search snippet) | https://docs.connectwise.com/ConnectWise_Business_Knowledge/Getting_Started_with_ConnectWise_Home_and_Single_Sign-On/Mandatory_Multi-Factor_Authentication |
| C7.1 | Not found | Not confirmed on the pages reached | https://www.connectwise.com/platform/psa |
| C7.2 | Not found | No standards scoring in PSA; only third-party vCIO tools (vCIOToolbox) on the marketplace | https://marketplace.connectwise.com/vciotoolbox |
| C7.3 | Add-on | QBR-style client reporting is in Reports and Dashboards (BrightGauge), a separate product | https://docs.connectwise.com/BrightGauge/070/030 |
| C7.4 | Add-on | Budgets and roadmaps only via third-party vCIOToolbox (search snippet) | https://marketplace.connectwise.com/vciotoolbox |
| C7.5 | Not found | Not documented on the pages reached | https://www.connectwise.com/platform/psa |
| C8.1 | Yes | Sidekick pod: "ticket summary ... email response to contact" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/060/010/010/001?psa=1 |
| C8.2 | Yes | "AI Service Desk Agents: Classify and route tickets" | https://www.connectwise.com/platform/psa |
| C8.3 | Partial | Service desk agents "automate documentation" (ticket notes, not IT docs) | https://www.connectwise.com/platform/psa |
| C8.4 | Not found | No AI governance or BYO-model controls documented on the pages reached | https://www.connectwise.com/platform/ai/sidekick-psa |
| C8.5 | Not found | Sidekick is described as "hosted"; no local model | https://docs.connectwise.com/ConnectWise_Documentation/060/010/010/001?psa=1 |
| C9.1 | Yes | Portal: "submit and look up service tickets, make payments and view invoices" (search snippet) | https://docs.connectwise.com/ConnectWise_Unified_Product/ConnectWise_PSA_End_User_Portal |
| C9.2 | Add-on | "Form design: Available for purchase" | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C9.3 | Partial | Portal lets the customer "manage user permissions"; no co-managed technician role documented (search snippet) | https://docs.connectwise.com/ConnectWise_Unified_Product/ConnectWise_PSA_End_User_Portal |
| C9.4 | Partial | Portal shows projects, agreements and billing; no documentation or asset view confirmed (search snippet) | https://docs.connectwise.com/ConnectWise_Unified_Product/ConnectWise_PSA_End_User_Portal |
| C9.5 | Yes | Portal Quotes: "view quotes to sign" (search snippet) | https://docs.connectwise.com/ConnectWise_Unified_Product/NEW_ConnectWise_Customer_Portal |
| C10.1 | Yes | Listings by the RMM vendors: NinjaRMM "automatic service ticket creation", N-central, Datto (search snippet) | https://marketplace.connectwise.com/ninjarmm |
| C10.2 | Partial | "Office 365 billing and management" tier entry; Unite bills Office 365 licenses (search snippet) | https://docs.connectwise.com/Cloud_Billing/800/070?psa=1 |
| C10.3 | Add-on | TD SYNNEX connector covers "Google Workspace subscriptions" | https://marketplace.connectwise.com/siteassets/vendors/td-synnex/psa-integration-guide-connectwise-tds-v8.pdf |
| C10.4 | Add-on | AvePoint listed as "ConnectWise-certified", syncs billing orders (search snippet) | https://marketplace.connectwise.com/avepoint |
| C10.5 | Not found | No EDR-to-PSA integration verified within budget | https://marketplace.connectwise.com/integration-partners/certified |
| C10.6 | Yes | API members with public and private keys; regional hosts such as "api-na.myconnectwise.net" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/090/040/010/010?psa=1 |
| C10.7 | Partial | Members screen has an "API Callbacks" tab; behaviour not documented in the snippet (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/090/040/010/010?psa=1 |
| C11.1 | Add-on | Help Desk Migration (third party, "not currently ConnectWise Invent certified"); native merge is only PSA-to-PSA (search snippet) | https://marketplace.connectwise.com/help-desk-migration |
| C11.2 | Not applicable | PSA is not a documentation platform (see ITBoost) | — |
| C11.3 | Yes | Import "companies, contacts, activities, configurations, service tickets, products, and tax codes" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/015/050?psa=1 |
| C12.1 | Yes | "Connect to ConnectWise PSA On-Premises" (search snippet) | https://docs.connectwise.com/BrightGauge/040/020/030 |
| C12.2 | Not found | No high-availability or scale limits documented on the pages reached | https://www.connectwise.com/platform/psa |
| C12.3 | Partial | Packages (Essentials/Pro), quote-based; no published unit price | https://www.connectwise.com/en-au/platform/pricing/psa/compare-features |
| C13.1 | Yes | "Reporting and dashboards ... SLA dashboards and alerts" | https://www.connectwise.com/platform/psa |
| C13.2 | Yes | "Custom Reports Setup Table" (search snippet) | https://docs.connectwise.com/ConnectWise_Documentation/090/020/070/040?psa=1&v=20151 |
| C13.3 | Not found | Native drill-down not confirmed (it is a BrightGauge feature) | — |
| C13.4 | Not found | Native wallboard not confirmed (it is a BrightGauge feature) | — |
| C13.5 | Not found | Native scheduled delivery not confirmed (it is a BrightGauge feature) | — |

### Autotask PSA (AT)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C1.1 | Yes | "used to track support issues, service requests, incidents, and problems" (queues, issue/sub-issue also in Datto RMM integration docs) | https://www.autotask.net/help/content/3_features/7_servicedesk/ticketing_landing.htm |
| C1.2 | Yes | "Automatically convert emails arriving in your support email box into tickets" | https://ww1.autotask.net/help/Content/3_Features/7_ServiceDeskAutomation/SDAutomationLANDING.htm |
| C1.3 | Yes | "service level agreements (SLAs) to define your company's standards for service delivery" (business-hours or holiday calendars not verified) | https://ww1.autotask.net/help/Content/3_Features/7_ServiceDeskAutomation/SDAutomationLANDING.htm |
| C1.4 | Yes | Dispatching: "Tickets and tasks can be added to service calls to set aside a specific span of time"; appointments "scheduled through the Dispatch Calendar" (search snippet) | https://ww1.autotask.net/help/Content/3_Features/7_ServiceDeskAutomation/SDAutomationLANDING.htm |
| C1.5 | Yes | Project = "carefully planned series of tasks"; Project Schedule with phases and Gantt dependency lines (search snippet, German help page and Phases entity) | https://www.autotask.net/help/content/3_features/8_Projects/PROJECTSLANDING.htm ; https://ww18.autotask.net/help/content/3_features/8_Projects/Project_Pages/Page_Schedule/AddTask.htm |
| C1.6 | Yes | "Time & Expense Tracking" (Edition sheet 2025); timesheet approvers set on the "Approvers tab" (search snippet) | https://www.datto.com/wp-content/uploads/dlm_uploads/DAT_Autotask-Edition-Comparison-Sheet-2025.pdf ; https://www.autotask.net/help/developerhelp/Content/APIs/REST/Entities/TimeEntriesEntity.htm |
| C1.7 | Yes | "Workflow rules automatically perform certain actions when specific events happen and conditions are met" | https://ww1.autotask.net/help/Content/3_Features/7_ServiceDeskAutomation/SDAutomationLANDING.htm |
| C1.8 | Yes | "creating a series of tickets for that work" on "a regularly recurring schedule" | https://www.autotask.net/help/content/3_features/7_servicedesk/ticketing_landing.htm |
| C1.9 | Yes | SurveyResults entity: "survey results for surveys generated by Autotask", with TicketID (search snippet) | https://autotask.net/help/developerhelp/content/apis/rest/Entities/SurveyResultsEntity.htm |
| C2.1 | Yes | Recurring Service contracts "can have one or more associated Services ... or Service Bundles" (search snippet) | https://autotask.net/help/developerhelp/content/apis/rest/entities/RecurringSerContractEntityRelation.htm |
| C2.2 | Yes | "the customer pre-pays for a block of hours"; Retainer = prepaid dollar balance (search snippet) | https://autotask.net/help/developerhelp/content/apis/rest/Entities/ContractBlocksEntity.htm |
| C2.3 | Partial | Recurring service unit counts change by "unit adjustments" (search snippet); automatic count sync from the RMM not verified | https://autotask.net/help/developerhelp/content/apis/rest/entities/RecurringSerContractEntityRelation.htm |
| C2.4 | Yes | Billable items "must go through a financial approval process before they can be invoiced"; "Billing Automation" (Edition sheet 2025) | https://autotask.net/help/Content/3_Features/10_Billing/BILLINGLANDING.htm |
| C2.5 | Yes | "Autotask integrates with Intuit QuickBooks online and desktop versions"; 2026.6 notes: "map individual Autotask billing codes directly to specific QuickBooks Online items" | https://www.datto.com/products/autotask-psa/integration-hub/ ; https://psa.datto.com/releasenotes/Content/ENGLISH/2026.6ReleaseNotes.htm |
| C2.6 | Add-on | "integrate with a variety of accounting tools, like Xero" through Integration Hub connectors (third-party, e.g. Cloud Depot, ApplicationLink) | https://www.datto.com/products/autotask-psa/integration-hub/ |
| C2.7 | Partial | Card and eCheck payments through "Kaseya BNG Payment Gateway through its ConnectBooster user interface", inactive by default (search snippet); no Stripe found (Stripe is in Quote Manager only) | https://psa.datto.com/help/Content/3_Features/10_Billing/PaymentProcessing/About_Payment_Processing.htm |
| C2.8 | Not found | No GoCardless on the extensions page or Integration Hub page | https://www.autotask.net/help/Content/4_Admin/5ExtensionsIntegrations/EXTENSIONSLANDING.htm |
| C2.9 | Yes | "Automatic Tax Calculation powered by TaxJar" (Edition sheet 2025); billing help covers "options for calculating sales tax" | https://www.datto.com/wp-content/uploads/dlm_uploads/DAT_Autotask-Edition-Comparison-Sheet-2025.pdf |
| C2.10 | Partial | "Performance Workbooks" (Edition sheet 2025), including a Financials workbook; product page: "Improve Service Delivery and Profitability" | https://autotask.net/help/Content/5_LinkedDOCUMENTS/PerformanceAnalyticsWBs/AutotaskFinancialsWorkbooks.pdf |
| C3.1 | Yes | "Opportunity Management" (Edition sheet 2025); "Won Opportunity Wizard" (search snippet) | https://www.datto.com/wp-content/uploads/dlm_uploads/DAT_Autotask-Edition-Comparison-Sheet-2025.pdf |
| C3.2 | Yes | "Quoting" (Edition sheet 2025); Kaseya Quote Manager, if enabled, replaces Autotask quotes (search snippet) | https://psa.datto.com/help/Content/3_Features/5_Sales/Quotes/Select_Quoting_Tool.htm |
| C3.3 | Add-on | Through Kaseya Quote Manager (separate product): Ingram Micro and TD SYNNEX electronic ordering; D&H in supplier lists; no Pax8 connector found (search snippet) | https://help.quotemanager.kaseya.com/help/Content/2-integrate/supplier-integrations/supplier-integrations-product-feeds.htm |
| C3.4 | Add-on | Not found in Autotask; quote acceptance and Stripe payments are in Kaseya Quote Manager (search snippet) | https://help.quotemanager.kaseya.com/help/Content/3-manage/payments.htm |
| C3.5 | Yes | Inventory "issues purchase orders, and manages procurement"; "Inventory & Procurement" (Edition sheet 2025) | https://www.autotask.net/help/content/3_Features/Features_Landing.htm |
| C3.6 | Not found | No warranty lookup on the pages reached | https://www.autotask.net/help/content/3_Features/Features_Landing.htm |
| C4.1 | Yes | Datto RMM: "Each monitor type ... can be configured to create tickets in Autotask in designated queues" (search snippet) | https://rmm.datto.com/help/en/Content/2SETUP/Integrations/AutotaskIntegration.htm |
| C4.2 | Yes | "start from the Autotask ticket by clicking Web Remote in the Device Insight panel" (search snippet; needs Datto RMM) | https://rmm.datto.com/help/en/Content/3NEWUI/WebRemote/AutotaskTicket.htm |
| C4.3 | Partial | The Datto RMM Agent Browser can "execute tasks" on the endpoint (search snippet); running a script from the Autotask ticket itself not verified | https://rmm.datto.com/help/en/Content/5AGENT/AgentBrowser.htm |
| C4.4 | Yes | Device Insight panel in the ticket; the Autotask and IT Glue integration surfaces "IT Glue documents and passwords in tickets" (search snippet) | https://help.one.kaseya.com/help-wip/Content/Integrations/psa/autotask/autotask-it-glue.htm |
| C9.1 | Yes | "Allow your customers to create tickets in your Autotask instance"; clients can "pay invoices instantly through the Autotask client portal" (search snippet, Fall 2025 press release) | https://www.autotask.net/help/Content/4_Admin/5ExtensionsIntegrations/EXTENSIONSLANDING.htm ; https://www.kaseya.com/press-release/kaseya-unveils-fall-2025-innovations-delivering-automation-strengthened-cybersecurity-capabilities-and-elevated-customer-experience/ |
| C9.2 | Not found | No service catalog or request forms on the portal pages reached (Taskfire is a ticket extension only) | https://www.autotask.net/help/Content/4_Admin/5ExtensionsIntegrations/EXTENSIONSLANDING.htm |
| C9.3 | Yes | "The Co-managed Help Desk"; "Co-managed Licenses: Available" (Edition sheet 2025) | https://ww1.autotask.net/help/Content/3_Features/7_ServiceDeskAutomation/SDAutomationLANDING.htm |
| C9.4 | Add-on | Not found in the Autotask portal; documentation for customers comes through MyGlue (IT Glue add-on) | https://www.itglue.com/pricing/ |
| C9.5 | Add-on | Customer quote acceptance is through Kaseya Quote Manager (separate product); change-approval in the portal not verified | https://psa.datto.com/help/Content/3_Features/5_Sales/Quotes/Select_Quoting_Tool.htm |
| C10.1 | Yes | "Remote Monitoring Extensions that were developed by Autotask using a vendor's API" plus vendor-built integrations; Datto RMM native | https://www.autotask.net/help/Content/4_Admin/5ExtensionsIntegrations/EXTENSIONSLANDING.htm |
| C10.2 | Yes | "many Microsoft services integrate with Autotask, including Exchange Online, Outlook and Entra ID"; "Active Directory User Sync" | https://www.datto.com/products/autotask-psa/integration-hub/ |
| C10.3 | Not found | No Google Workspace on the extensions page or Integration Hub page | https://www.datto.com/products/autotask-psa/integration-hub/ |
| C10.4 | Yes | Datto BCDR: "manage and monitor all aspects of your Datto BCDR solution"; Hub category "Backup & Disaster Recovery" | https://www.autotask.net/help/Content/4_Admin/5ExtensionsIntegrations/EXTENSIONSLANDING.htm |
| C10.5 | Partial | Integration Hub category "Network Security" only; no named EDR vendor | https://www.datto.com/products/autotask-psa/integration-hub/ |
| C10.6 | Yes | "API Access" (Edition sheet 2025); REST API entity reference | https://www.autotask.net/help/developerhelp/Content/APIs/REST/Entities/_EntitiesOverview.htm |
| C10.7 | Yes | Webhooks for "Companies (Accounts), Contacts, Assets (Configuration Items), Tickets, Ticket Notes"; up to 50 active per entity per site (search snippet) | https://www.autotask.net/help/developerhelp/Content/APIs/Webhooks/WEBHOOKS.htm |
| C11.1 | Partial | Documented migration only from Kaseya's own BMS: "Upgrading from BMS to Autotask Ultimate" (search snippet) | https://help.bms.kaseya.com/help/Content/Integration/bms-autotask-migration.htm |
| C11.3 | Not found | Not checked within budget | - |
| C12.1 | Not found (SaaS only) | "cloud-based platform"; "requires no hardware to maintain" | https://www.datto.com/products/autotask-psa/ |
| C12.2 | Not found | No HA or scale limits published; only "from two technicians or a team of hundreds" (Edition sheet 2025) | https://www.datto.com/wp-content/uploads/dlm_uploads/DAT_Autotask-Edition-Comparison-Sheet-2025.pdf |
| C12.3 | Partial | Price on request only: "Request Pricing"; editions Essentials/Premium/Ultimate | https://www.datto.com/request/autotask-pricing/ |
| C13.1 | Yes | "Operational Dashboards" (Edition sheet 2025); "up to 20 dashboard tabs per tab group, each containing from one to 20 widgets" | https://autotask.net/help/content/3_features/2_Dashboards/DASHBOARDLANDING.htm |
| C13.2 | Yes | "Custom Report Engine (LiveReports)" (Edition sheet 2025); "LiveReports Designer is a powerful ... custom reporting engine" (search snippet) | https://www.autotask.net/help/Content/3_Features/11_Reporting/REPORTSLANDING.htm |
| C13.3 | Yes | Widgets are "charts, tables, and gauges that you can drill into and export" (search snippet) | https://ww18.autotask.net/help/content/3_Features/11_Reporting/REPORTINGINAUTOTASK.htm |
| C13.4 | Yes | "Wallboard License(s): 3 Included" (Premium) / "10 Included" (Ultimate) (Edition sheet 2025) | https://www.datto.com/wp-content/uploads/dlm_uploads/DAT_Autotask-Edition-Comparison-Sheet-2025.pdf |
| C13.5 | Yes | Publish LiveReports "to specified recipients once or on a repeating schedule" (search snippet) | https://www.autotask.net/help/Content/3_Features/11_Reporting/REPORTSLANDING.htm |
| (P8 extra) | Yes | Cooper Copilot: "Smart Ticket Summary", "Smart Writing Assistant", "Smart Resolution Summary", "Smart Ticket Triage" (Edition sheet 2025: Ultimate); 2026.6 notes an MCP server in Early Access | https://www.datto.com/blog/cooper-copilot-ai-assistant-autotask/ ; https://psa.datto.com/releasenotes/Content/ENGLISH/2026.6ReleaseNotes.htm |

### HaloPSA (HALO)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C1.1 | Yes | "Centralise every customer issue into a single Ticketing view" | https://www.usehalo.com/use/managed-service-providers |
| C1.2 | Yes | "If an email is received into a mailbox and cannot be matched to an existing ticket, a new ticket will be logged" (search snippet) | https://www.usehalo.com/guides/900 |
| C1.3 | Yes | "The SLA timer for the ticket will not countdown if it is a Holiday"; holidays can be imported by country and region (search snippet) | https://www.usehalo.com/guides/1928 |
| C1.4 | Partial | An appointment scheduler checks agent availability from the ticket; "Calendars & Appts" is listed. No dedicated dispatch board documented (search snippet) | https://www.usehalo.com/guides/1939 |
| C1.5 | Yes | "automated process with tasks, dependencies, and engineer assignments"; Gantt via the TopLeft Kanban integration (Add-on) | https://www.usehalo.com/use/managed-service-providers ; https://www.usehalo.com/integrations/topleft-kanban-integration |
| C1.6 | Yes | "timesheets must be submitted by the agent and then approved by the Timesheet Manager" (search snippet) | https://halopsa.com/guides/article/?kbid=1831 |
| C1.7 | Yes | Workflow automations include "Quick Action" and "Integration Runbook" types (search snippet) | https://usehalo.com/halopsa/guides/933 |
| C1.8 | Yes | Scheduled tickets can recur "daily, weekly, monthly, quarterly and annually" (search snippet) | https://www.usehalo.com/guides/1822 |
| C1.9 | Yes | CSAT survey sent on ticket closure via the Ticket Closed email; AI-estimated survey option also documented (search snippet) | https://www.usehalo.com/guides/1945 |
| C2.1 | Yes | "Automate the entire billing cycle for managed services, block hours, and per-device charges" | https://www.usehalo.com/use/managed-service-providers |
| C2.2 | Yes | Recurring pre-pay; unused "hours are subsequently accumulated and rolled over"; auto top-up threshold (search snippet) | https://www.usehalo.com/guides/2840 |
| C2.3 | Yes | "Quantities of recurring invoice lines can be automated based on the counts of various entities in Halo (such as licence and user count)" (search snippet) | https://www.usehalo.com/guides/1354 |
| C2.4 | Yes | "Convert engineer time, recurring services, and one-off charges into accurate invoices" | https://www.usehalo.com/use/managed-service-providers |
| C2.5 | Yes | QuickBooks Online Integration guide: import tax rates, customers, and products; sync invoices (search snippet) | https://www.usehalo.com/halopsa/guides/1234 |
| C2.6 | Yes | Xero Integration guide: Configuration > Integrations > Billing (search snippet) | https://www.usehalo.com/guides/1235 |
| C2.7 | Yes | Stripe guide covers webhook endpoints for syncing payments; ACH not confirmed (search snippet) | https://usehalo.com/halopsa/guides/1493/ |
| C2.8 | Yes | "GoCardless Integration" guide listed in the guides menu; no detail retrieved (search snippet) | https://usehalo.com/halopsa/guides/1493/ |
| C2.9 | Add-on | Avalara integration (requires an Avalara account); tax can also be applied in QuickBooks | https://www.usehalo.com/integrations |
| C2.10 | Yes | "Measure profitability per customer, per contract, and per engineer pod" | https://www.usehalo.com/use/managed-service-providers |
| C3.1 | Yes | "Sales & CRM" module; quotes are raised from opportunities (search snippet) | https://usehalo.com/pricing/ ; https://www.usehalo.com/use/vars |
| C3.2 | Yes | Multi-line quotes against opportunities, with vendor pricing and margin shown (search snippet) | https://www.usehalo.com/use/vars |
| C3.3 | Yes | Ingram Micro ("synchronises... customers and orders"), Dicker Data, and TD SYNNEX quote import (Q3 2025 notes); Pax8 API endpoints (search snippet) | https://usehalo.com/integration/ingram-micro-integration/ ; https://www.usehalo.com/product-updates/whats-new-in-halopsa-q3-2025 |
| C3.4 | Yes | Customers can draw or type a signature; Adobe Acrobat Sign integration syncs the signed status. No native DocuSign found (search snippet) | https://halopsa.com/guides/article/?kbid=2107 |
| C3.5 | Yes | "Purchase Orders" feature; sales orders raise invoices and POs (search snippet) | https://www.usehalo.com/guides/1990 |
| C3.6 | Partial | "the engineer sees the asset, the warranty, the linked contract"; no vendor warranty-lookup integration found | https://www.usehalo.com/use/managed-service-providers |
| C4.1 | Yes | Datto RMM: "alerts raised in Datto generate a ticket in Halo"; NinjaOne alert closes ticket on resolve (search snippet) | https://halopsa.com/guides/article?kbid=1084 ; https://www.usehalo.com/guides/1222 |
| C4.2 | Yes | Ticket action "Start NinjaOne Remote session" (v2.258+); "Remote Support" feature (search snippet) | https://www.usehalo.com/guides/1222 |
| C4.3 | Partial | Ticket action "Send Webhook/Queue Integration Runbook" (e.g. Azure Automation); no direct RMM script launch documented (search snippet) | https://www.usehalo.com/es/guides/2356 |
| C4.4 | Yes | "Every customer, in one centralised view"; the asset, warranty, and contract are shown on the ticket | https://www.usehalo.com/use/managed-service-providers |
| C5.1 | Partial | Asset types with custom fields and a CMDB; no flexible documentation templates found (IT Glue integration instead) | https://usehalo.com/pricing/ |
| C5.2 | Partial | CMDB listed; relationship mapping not detailed | https://usehalo.com/pricing/ |
| C5.3 | Not found | - | - |
| C5.4 | Not found | - | - |
| C5.5 | Yes | "Knowledge management" listed; AI surfaces "relevant knowledge base articles" | https://usehalo.com/pricing/ |
| C5.6 | Yes | "asset discovery" listed among the asset features | https://usehalo.com/pricing/ |
| C6.1 | Partial | Password-type fields are encrypted and audited; visibility can be restricted to selected customers. Not a full vault (search snippet) | https://www.usehalo.com/guides/1256 |
| C6.2 | Yes | "the act of viewing Password Fields (with the eye icon) is recorded and audited" (search snippet) | https://halopsa.com/guides/article/?kbid=1442 |
| C6.3 | Not found | - | - |
| C6.4 | Not found | - | - |
| C6.5 | Yes | Agent and role permissions; role-level access overrides agent-level access (search snippet) | https://usehalo.com/halopsa/guides/1409 |
| C6.6 | Yes | Entra ID SSO (B2B) guide and SAML 2.0 guide (search snippet) | https://www.usehalo.com/guides/2925 ; https://www.usehalo.com/fr/guides/2285 |
| C6.7 | Yes | Advanced Settings can force 2FA for all agents (search snippet) | https://halopsa.com/guides/article/?kbid=1442 |
| C7.1 | Yes | "Every customer, in one centralised view" | https://www.usehalo.com/use/managed-service-providers |
| C7.2 | Not found | - | - |
| C7.3 | Not found | Contract "next call date" can auto-create a review-meeting ticket, but no QBR report was found (search snippet) | https://usehalo.com/halopsa/guides/933 |
| C7.4 | Not found | - | - |
| C7.5 | Not found | - | - |
| C8.1 | Yes | "AI Generated Summary" field; option to "summarise the conversation"; suggested replies | https://usehalo.com/halopsa/guides/2137/ |
| C8.2 | Yes | "AI Suggested Priority", "AI Suggested Type"; AI sets priority, category, and agent | https://usehalo.com/halopsa/guides/2137/ |
| C8.3 | Partial | The guide has an "AI Article Creation" section, but its content was not retrieved | https://usehalo.com/halopsa/guides/2137/ |
| C8.4 | Yes | Per-feature toggles under Configuration > AI; bring your own Azure OpenAI, OpenAI, or "Own Amazon Bedrock connection (v2.244)" | https://usehalo.com/halopsa/guides/2137/ |
| C8.5 | Not found | Only cloud providers are listed | https://usehalo.com/halopsa/guides/2137/ |
| C9.1 | Yes | "Self-Service Portal branded to their business"; whether invoices show in the portal was not confirmed | https://www.usehalo.com/use/managed-service-providers |
| C9.2 | Yes | "Service Catalogue" feature | https://www.usehalo.com/use/managed-service-providers |
| C9.3 | Yes | "give external agents access to your Halo, but only for set customer(s)" (search snippet) | https://www.usehalo.com/guides/2333 |
| C9.4 | Partial | Knowledge base access guide; portal dashboards (search snippet) | https://www.usehalo.com/guides/1999 ; https://www.usehalo.com/guides/1508 |
| C9.5 | Yes | Customers sign quotes (draw or typed signature); Adobe Sign integration (search snippet) | https://halopsa.com/guides/article/?kbid=2107 |
| C10.1 | Yes | Datto RMM, CW Automate, CW RMM, NinjaOne, N-able N-central | https://www.usehalo.com/integrations |
| C10.2 | Yes | Azure AD, Azure SSO; Intune "for mobile device management (MDM)"; Microsoft CSP | https://www.usehalo.com/integrations |
| C10.3 | Yes | Google Workspace: "import agents and users, assign roles to them, and sync subscriptions" (search snippet) | https://www.usehalo.com/guides/1126 |
| C10.4 | Yes | Acronis Cyber Protect, Backup Radar, Bocada, Dropsuite | https://www.usehalo.com/integrations |
| C10.5 | Yes | Bitdefender GravityZone, ESET, Cynet, Coro | https://www.usehalo.com/integrations |
| C10.6 | Yes | Swagger API reference for HaloPSA/ITSM/CRM | https://www.usehalo.com/swagger |
| C10.7 | Yes | Outbound webhooks under Configuration > Integrations > Webhooks, JSON payloads, retries (search snippet) | https://www.usehalo.com/guides/838 |
| C11.1 | Yes | "To migrate from other tools (Autotask, Servicenow, Freshdesk) head to Configuration > Migrations" (search snippet) | https://www.usehalo.com/guides/1903 |
| C11.2 | Not found | IT Glue is an integration; no import from a documentation platform was found | https://www.usehalo.com/use/managed-service-providers |
| C11.3 | Yes | "Any data exported from Autotask can be imported with easy to use CSV imports" (search snippet) | https://usehalo.com/halopsa/compare/datto-autotask-alternative/ |
| C12.1 | Yes | On-Premise prerequisites: SQL Server, IIS, licence validation host (search snippet) | https://www.usehalo.com/de/guides/2510 |
| C12.2 | Not found | - | - |
| C12.3 | Per agent | GBP 66 per agent per month, billed annually; "No tiers, no bolt-ons"; named or concurrent licences | https://usehalo.com/pricing/ |
| C13.1 | Yes | "Reporting and dashboards" | https://www.usehalo.com/use/managed-service-providers |
| C13.2 | Yes | Query builder, or "Write a custom SQL Query" (search snippet) | https://usehalo.com/halopsa/guides/1563 |
| C13.3 | Not found | - | - |
| C13.4 | Partial | Publish a dashboard with "Allow anonymous access" or an iframe; wallboards via the SquaredUp integration (Add-on) (search snippet) | https://www.usehalo.com/guides/2229 |
| C13.5 | Yes | Reports can be "scheduled to send automatically" by email (search snippet) | https://halopsa.com/guides/article?kbid=887 |

### Syncro (SYN)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C1.1 | Yes | "How Ticket Statuses Change"; "Custom Fields for Assets & Tickets"; ticket views | https://docs.syncrosecure.com/tickets |
| C1.2 | Yes | "Automatically Create Tickets from Inbound Emails" | https://docs.syncrosecure.com/creating-tickets/tickets-from-emails |
| C1.3 | Partial | SLA "Active Hours" pause timers on business hours; holidays not found (search snippet) | https://docs.syncrosecure.com/slas |
| C1.4 | Yes | Calendar with multi-technician toggle view, drag-and-drop; "Automated Ticket Triage & Dispatch" (search snippet) | https://docs.syncrosecure.com/about-the-calendar-tabpage |
| C1.5 | Partial | "a project is a Parent Ticket and each task is a Child Ticket"; no Gantt or budgets | https://docs.syncrosecure.com/organize-report-on-tickets/project-management-in-syncro |
| C1.6 | Partial | "Capture billable and non-billable time"; "Employee Time Clock"; no timesheet approval found | https://syncrosecure.com/for-msps/psa/ |
| C1.7 | Yes | "Work with Ticket Automations"; "Ticket Automations Reference" | https://docs.syncrosecure.com/tickets |
| C1.8 | Yes | "Work with Recurring Tickets" | https://docs.syncrosecure.com/creating-tickets/create-a-recurring-ticket |
| C1.9 | Add-on | Simplesat survey embedded in email templates; no native survey found (search snippet) | https://docs.syncrosecure.com/simplesat-integration |
| C2.1 | Yes | Contract Manager; "generating complex recurring invoices" | https://docs.syncrosecure.com/create-contract |
| C2.2 | Yes | "Prepay Hours (Block Hours)" (search snippet) | https://docs.syncrosecure.com/invoices/recurring-invoices-fields-reference |
| C2.3 | Yes | "Asset Counter" line item: number of assets of a type becomes the quantity (search snippet) | https://docs.syncrosecure.com/invoices/line-items-recurring-invoices |
| C2.4 | Yes | "Estimates, Invoicing & Payments"; "Prepare an Invoice from Ticket Charges" | https://syncrosecure.com/pricing/ |
| C2.5 | Yes | "two-way integrations with leading accounting platforms like QuickBooks and Xero" | https://syncrosecure.com/for-msps/billing-and-invoicing/ |
| C2.6 | Yes | same as above; "Xero" in the integrations list | https://syncrosecure.com/software-integrations/ |
| C2.7 | Yes | Stripe payment processor doc; "credit card and ACH billing right inside your invoicing" | https://docs.syncrosecure.com/invoices-billing/stripe |
| C2.8 | Not found | GoCardless not listed among payment processors (Syncro Payments, Worldpay, Stripe, PayPal, Authorize.net) | https://docs.syncrosecure.com/invoices-billing |
| C2.9 | Partial | "Configure Tax Rates" (manual rates); no Avalara-type service found | https://docs.syncrosecure.com/administration/configure-tax-rates |
| C2.10 | Partial | Profit and Loss Summary; Customer Profitability template in Power BI (external tool) (search snippet) | https://docs.syncrosecure.com/reporting/about-the-reports-tabpage |
| C3.1 | Partial | Leads in the REST API; no pipeline or opportunity documentation found (search snippet) | https://api-docs.syncromsp.com/ |
| C3.2 | Yes | Estimates; Products & Services catalog with bundles | https://docs.syncrosecure.com/products-services-inventory |
| C3.3 | Partial | Pax8 integration listed; Electronic Ordering is Syncro-to-Syncro only (Ingram, TD SYNNEX, D&H not mentioned) | https://docs.syncrosecure.com/products-services-inventory/electronic-ordering |
| C3.4 | Partial | "approve or decline estimates via the End User Portal"; e-signature not mentioned | https://docs.syncrosecure.com/invoices-billing/estimates-quotes |
| C3.5 | Yes | "Work with Purchase Orders" | https://docs.syncrosecure.com/products-services-inventory/purchase-orders-restocking-inventory |
| C3.6 | Yes | "Asset Warranty Tracking" (Team plan) | https://syncrosecure.com/pricing/ |
| C4.1 | Yes | Native RMM; alerts "can come from monitors, scripts, or API" and tie into tickets (search snippet) | https://docs.syncrosecure.com/en_US/agents-alerts-automations/view-alerts |
| C4.2 | Yes | "Splashtop remote desktop", "Remote Access & Control" built in | https://syncrosecure.com/pricing/ |
| C4.3 | Partial | Scripting engine and "Guided Ticket Resolution" suggests scripts (Open Beta) | https://docs.syncrosecure.com/tickets/about-syncro-ai |
| C4.4 | Partial | Single PSA+RMM platform where tickets and billing "can be linked to client assets"; no combined workspace view documented | https://syncrosecure.com/for-msps/psa/ |
| C5.1 | Partial | "Documentation Module"; Hudu and IT Glue integrations; no structured templates found | https://syncrosecure.com/pricing/ |
| C5.2 | Not found | - | - |
| C5.3 | Not found | - | - |
| C5.4 | Not found | - | - |
| C5.5 | Partial | "Add Troubleshooting Documentation to Tickets"; Documentation Center pages | https://docs.syncrosecure.com/tickets |
| C5.6 | Yes | Network discovery profiles with IP range and recurring scans (search snippet) | https://docs.syncrosecure.com/network-discovery/work-with-network-discovery-profiles |
| C6.1 | Yes | Credentials stored per Organization or End User, "salted and encrypted" (search snippet) | https://docs.syncrosecure.com/customers-contacts/masked-credentials |
| C6.2 | Yes | Credential Access report shows "who has accessed the credential details and when" (search snippet) | https://docs.syncrosecure.com/imported/employee-reports |
| C6.3 | Not found | - | - |
| C6.4 | Not found | - | - |
| C6.5 | Yes | Security groups with View, Create, Edit and Delete permissions (search snippet) | https://docs.syncrosecure.com/security/security-perms |
| C6.6 | Yes | Staff SSO through Entra ID, Okta or Google over OpenID Connect (search snippet) | https://docs.syncrosecure.com/customize-employee-login-settings |
| C6.7 | Partial | Users turn on MFA per profile; no account-wide enforcement found (search snippet) | https://docs.syncrosecure.com/security/mfa |
| C7.1 | Yes | "About the Organization Details Page" (search snippet) | https://docs.syncrosecure.com/customers-contacts/about-the-org-details-page |
| C7.2 | Partial | "CIS-aligned security baselines, security posture scoring" (Microsoft 365 only, Team plan) | https://syncrosecure.com/pricing/ |
| C7.3 | Partial | Executive Summary Report Builder, customer-specific (search snippet); branded assessment reports | https://docs.syncrosecure.com/reporting/report-builders |
| C7.4 | Not found | - | - |
| C7.5 | Partial | "security posture scoring" (Microsoft 365 only) | https://syncrosecure.com/pricing/ |
| C8.1 | Partial | "AI Ticket Summarization"; reply drafting not documented | https://docs.syncrosecure.com/tickets/about-syncro-ai |
| C8.2 | Yes | Automated triage can suggest or auto-assign priority and technician | https://docs.syncrosecure.com/tickets/about-syncro-ai |
| C8.3 | Not found | - | https://docs.syncrosecure.com/tickets/about-syncro-ai |
| C8.4 | Partial | "Enable AI Features" checkbox with a toggle per capability; no BYO model | https://docs.syncrosecure.com/tickets/about-syncro-ai |
| C8.5 | Not found | Runs on third-party model providers in AWS and Azure | https://docs.syncrosecure.com/tickets/about-syncro-ai |
| C9.1 | Yes | "Branded Client Portal"; customers pay invoices online by card or ACH | https://syncrosecure.com/pricing/ |
| C9.2 | Yes | "Collect Information from End Users with a Request Form" | https://docs.syncrosecure.com/creating-tickets/collect-information-from-end-users-with-a-request-form |
| C9.3 | Not found | Portal permission groups exist for end users; no co-managed technician access found | https://docs.syncrosecure.com/en_US/security/portal-users-groups |
| C9.4 | Partial | Credentials can be visible in the portal ("View All" / "View Mine") (search snippet) | https://docs.syncrosecure.com/customers-contacts/masked-credentials |
| C9.5 | Partial | Estimate approval in the portal; change approvals not found | https://docs.syncrosecure.com/invoices-billing/estimates-quotes |
| C10.1 | Not found | Atera and NinjaOne appear only as migration sources | https://syncrosecure.com/software-integrations/ |
| C10.2 | Yes | "Microsoft 365 management, including Entra ID sync" (Team plan) | https://syncrosecure.com/pricing/ |
| C10.3 | Yes | "Google Workspace" listed | https://syncrosecure.com/software-integrations/ |
| C10.4 | Partial | Own Microsoft 365 Cloud Backup ($1.90/user add-on); no third-party backup integrations in the visible list | https://syncrosecure.com/pricing/ |
| C10.5 | Yes | Bitdefender, Huntress, Webroot, ThreatDown, Emsisoft, Guardz | https://syncrosecure.com/software-integrations/ |
| C10.6 | Yes | Swagger REST API; "Permission-Based API Access" | https://docs.syncrosecure.com/scripting-apis/syncro-rest-api |
| C10.7 | Partial | Outbound webhooks via Notification Sets (for example Teams); no general webhook reference found (search snippet) | https://docs.syncrosecure.com/integrations/microsoft-teams-integration |
| C11.1 | Yes | Autotask Importer and ConnectWise Importer (search snippet) | https://docs.syncrosecure.com/migrations |
| C11.2 | Not found | No IT Glue or Hudu importer found | https://docs.syncrosecure.com/migrations |
| C11.3 | Partial | CSV import from a fixed template; no field mapping found (search snippet) | https://docs.syncrosecure.com/importsexports/import-customerorgs |
| C12.1 | Not found | Cloud only; no self-hosted option on the pricing page | https://syncrosecure.com/pricing/ |
| C12.2 | Not found | - | - |
| C12.3 | Yes | "Per-technician pricing · Unlimited endpoints" | https://syncrosecure.com/pricing/ |
| C13.1 | Yes | "metrics dashboard" (Team plan); MSP Dashboard tab | https://syncrosecure.com/pricing/ |
| C13.2 | Partial | "Customizable Reports"; Report Builders; Power BI templates | https://docs.syncrosecure.com/reporting/report-builders |
| C13.3 | Partial | Asset reports with clickable quantities (search snippet) | https://docs.syncrosecure.com/rmm-reports |
| C13.4 | Partial | "Calendar Only View" for "a larger, public monitor"; no KPI wallboard found (search snippet) | https://docs.syncrosecure.com/about-the-calendar-tabpage |
| C13.5 | Yes | Scheduled Reports page: frequency, recipients, email body (search snippet) | https://docs.syncrosecure.com/reporting/about-the-reports-tabpage |

### Atera (ATR)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C1.1 | Yes | Tickets overview; ticketing system FAQ (search snippet) | https://support.atera.com/hc/en-us/articles/9258656888732-Tickets-overview |
| C1.2 | Yes | "Forward emails for automatic ticket creation" (search snippet) | https://support.atera.com/hc/en-us/articles/360012444033 |
| C1.3 | Yes | Business hours calendars; "From the Holidays tab, click Add holiday" (search snippet) | https://support.atera.com/hc/en-us/articles/215952807-Create-business-hours-calendars-for-SLA |
| C1.4 | Not found | - | - |
| C1.5 | Not found | Only a "Project (Hourly/One-Time Fee)" billing type (search snippet) | https://support.atera.com/hc/en-us/articles/23084972939164-Atera-Billing-and-Invoicing-module-FAQ |
| C1.6 | Partial | Timesheet report of technician time entries; no approval workflow found (search snippet) | https://support.atera.com/hc/en-us/articles/14951211214364-The-Reports-page |
| C1.7 | Yes | "Ticket automation rules" (search snippet) | https://support.atera.com/hc/en-us/articles/360018434920-Ticket-automation-rules |
| C1.8 | Yes | Recurring scheduled tickets; IT plans need Expert or higher (search snippet) | https://support.atera.com/hc/en-us/articles/360015669280-Schedule-a-ticket |
| C1.9 | Yes | "On Ticket Closed/Resolved, add Send Survey to Requester" (search snippet) | https://support.atera.com/hc/en-us/articles/223114408-Ticket-satisfaction-survey |
| C2.1 | Yes | Retainer/Flat Fee, Hourly and Remote Monitoring contracts; MSP edition only (search snippet) | https://support.atera.com/hc/en-us/articles/220944808-Billing-module-overview |
| C2.2 | Yes | "Create new Contract - Block Hours", rollover and overage (search snippet) | https://support.atera.com/hc/en-us/articles/221144967-Create-new-Contract-Block-Hours |
| C2.3 | Partial | "Remote Monitoring" contract type (per device, inferred from the name); details not seen (search snippet) | https://support.atera.com/hc/en-us/articles/220944808-Billing-module-overview |
| C2.4 | Yes | Invoice batches that can be edited, exported or emailed (search snippet) | https://support.atera.com/hc/en-us/articles/223305547-Create-an-Invoice-Batch |
| C2.5 | Yes | "Sync Atera with QuickBooks Online" (search snippet) | https://support.atera.com/hc/en-us/articles/360014558200-Sync-Atera-with-QuickBooks-Online |
| C2.6 | Yes | "Sync Atera with Xero" (search snippet) | https://support.atera.com/hc/en-us/articles/360016169080-Sync-Atera-with-Xero |
| C2.7 | Not found | Payments are marked paid manually or synced from QuickBooks or Xero (search snippet) | https://support.atera.com/hc/en-us/articles/23084972939164-Atera-Billing-and-Invoicing-module-FAQ |
| C2.8 | Not found | - | - |
| C2.9 | Partial | Manual tax types and rates; invoices sent to QuickBooks are "exported without taxes" (search snippet) | https://support.atera.com/hc/en-us/articles/360022636153-Add-taxes-for-inclusion-in-billing |
| C2.10 | Not found | - | - |
| C3.1 | Not found | - | - |
| C3.2 | Not found | No quote object documented; products and expenses only (search snippet) | https://support.atera.com/hc/en-us/articles/23084972939164-Atera-Billing-and-Invoicing-module-FAQ |
| C3.3 | Not found | - | - |
| C3.4 | Not found | - | - |
| C3.5 | Not found | - | - |
| C3.6 | Yes | Asset warranty: Dell lookup by serial number; ScalePad Lifecycle Manager integration (search snippet) | https://support.atera.com/hc/en-us/articles/25682971294236-Asset-warranty |
| C4.1 | Yes | Native RMM; from the Alerts tab, "create a new ticket for the alert" (search snippet) | https://support.atera.com/hc/en-us/articles/12198489752476-The-Site-page |
| C4.2 | Yes | Splashtop or AnyDesk "Connect" button in the Devices list (search snippet) | https://support.atera.com/hc/en-us/sections/13581275690780-Remote-access |
| C4.3 | Partial | Run Script from a device's Manage menu; running it from a ticket not confirmed (search snippet) | https://support.atera.com/hc/en-us/sections/12842741667228-RMM |
| C4.4 | Not found | - | - |
| C5.1 | Partial | "Documentation" section in support; custom assets (search snippet) | https://support.atera.com/hc/en-us/articles/6464799857564-Custom-assets |
| C5.2 | Partial | "Link assets and devices" (search snippet) | https://support.atera.com/hc/en-us/articles/17140449637532-Link-assets-and-devices |
| C5.3 | Not found | - | - |
| C5.4 | Not found | - | - |
| C5.5 | Yes | Knowledge base shared or per customer, shown in the portal (search snippet) | https://support.atera.com/hc/en-us/articles/211833798-The-Customer-Portal |
| C5.6 | Yes | Network Discovery scans and alerts; paid add-on on lower plans (search snippet) | https://support.atera.com/hc/en-us/articles/209358127-What-is-your-pricing-model |
| C6.1 | Yes | Passwords attached to customers, sites, contacts or devices, AES encrypted (search snippet) | https://support.atera.com/hc/en-us/articles/115012004987-Manage-passwords |
| C6.2 | Not found | - | - |
| C6.3 | Not found | - | - |
| C6.4 | Add-on | Keeper integration: "Password management occurs within Keeper's console" (search snippet) | https://support.atera.com/hc/en-us/articles/23284677515932-Keeper-FAQ |
| C6.5 | Yes | "Roles and permissions": custom access roles (search snippet) | https://support.atera.com/hc/en-us/articles/218007917-Roles-and-permissions |
| C6.6 | Partial | SSO (Azure AD, OpenID/SAML) only on Enterprise and Superpower plans (search snippet) | https://support.atera.com/hc/en-us/articles/18666639809436-Enable-single-sign-on-SSO |
| C6.7 | Yes | "Users without SSO are required to log in with two-factor authentication (2FA)" (search snippet) | https://support.atera.com/hc/en-us/articles/18666639809436-Enable-single-sign-on-SSO |
| C7.1 | Yes | "The Customer page" (search snippet) | https://support.atera.com/hc/en-us/articles/15621576353180-The-Customer-page |
| C7.2 | Not found | - | - |
| C7.3 | Not found | - | - |
| C7.4 | Not found | - | - |
| C7.5 | Not found | - | - |
| C8.1 | Yes | AI Copilot ticket summaries and reply drafting, "Compose with AI" (search snippet) | https://support.atera.com/hc/en-us/articles/9702543154844-AI-Copilot-s-capabilities |
| C8.2 | Partial | Copilot suggests next steps; autonomous resolution through Robin, a paid add-on (search snippet) | https://support.atera.com/hc/en-us/articles/12415153946140-Atera-s-AI-Copilot |
| C8.3 | Not found | - | - |
| C8.4 | Partial | Answers limited to the technician's role permissions; no BYO model (search snippet) | https://support.atera.com/hc/en-us/articles/10865164912028-Atera-AI-FAQ |
| C8.5 | Not found | - | - |
| C9.1 | Partial | Portal to "open tickets, track the status of tickets, access knowledge base"; invoices in the portal not found (search snippet) | https://support.atera.com/hc/en-us/articles/205116478-Do-you-have-a-Customer-Portal |
| C9.2 | Partial | Service Portal configuration documented; no service catalog details seen (search snippet) | https://support.atera.com/hc/en-us/articles/4547446363292-Configure-your-Service-Portal |
| C9.3 | Not found | - | - |
| C9.4 | Partial | Knowledge base in the portal; assets not found (search snippet) | https://support.atera.com/hc/en-us/articles/211833798-The-Customer-Portal |
| C9.5 | Yes | Ticket "Request approval": approve or decline in the portal (search snippet) | https://support.atera.com/hc/en-us/articles/22963600642460-Manage-ticket-approval-requests |
| C10.1 | Not found | Atera is itself the RMM | - |
| C10.2 | Yes | Entra identity provider and Microsoft Intune (via AI Center / Robin) (search snippet) | https://support.atera.com/hc/en-us/articles/30152573253020-AI-Center-Connect-Robin-to-Microsoft-Intune |
| C10.3 | Yes | "AI Center: Google Workspace Integration" (search snippet) | https://support.atera.com/hc/en-us/articles/24142861019420-AI-Center-Google-Workspace-Integration |
| C10.4 | Add-on | Acronis Cyber Protect billed per workload or per GB; App Center apps billed separately (search snippet) | https://support.atera.com/hc/en-us/articles/7669897040284-Acronis-Cyber-Protect-per-workload-and-per-GB-models |
| C10.5 | Add-on | App Center "backup and antivirus solutions"; vendors not named on the pages reached (search snippet) | https://support.atera.com/hc/en-us/articles/9903603088284-The-Devices-page |
| C10.6 | Yes | "API FAQ": API token with Bearer header at api.atera.com (search snippet) | https://support.atera.com/hc/en-us/articles/11071761826844-API-FAQ |
| C10.7 | Yes | Ticket automation rules can fire a webhook (search snippet) | https://support.atera.com/hc/en-us/articles/25381421604124-Release-Notes-2026 |
| C11.1 | Partial | Ticket migration through Professional Services from two CSV files (search snippet) | https://support.atera.com/hc/en-us/articles/15693968765084-Ticket-Migration |
| C11.2 | Not found | - | - |
| C11.3 | Partial | CSV templates, headers must stay unchanged; Growth plan and up (search snippet) | https://support.atera.com/hc/en-us/articles/115013718748-Import-data-to-Atera |
| C12.1 | Not found | "cloud-based" platform (search snippet) | https://support.atera.com/hc/en-us/articles/209358127-What-is-your-pricing-model |
| C12.2 | Not found | - | - |
| C12.3 | Yes | "per-technician pricing model (not per device)" (search snippet) | https://support.atera.com/hc/en-us/articles/209358127-What-is-your-pricing-model |
| C13.1 | Yes | Dashboards built from report tiles (search snippet) | https://support.atera.com/hc/en-us/articles/5666497171612-Atera-s-analytical-reports |
| C13.2 | Yes | "+ Create report" from datasets; higher plans only (search snippet) | https://support.atera.com/hc/en-us/articles/6411995254172-Create-analytical-reports |
| C13.3 | Partial | Filters and pivots on dashboards (search snippet) | https://support.atera.com/hc/en-us/articles/5666497171612-Atera-s-analytical-reports |
| C13.4 | Not found | - | - |
| C13.5 | Yes | "Schedule advanced reports" by repeating interval, as CSV, XLSX or HTML (search snippet) | https://support.atera.com/hc/en-us/articles/6461075581468-Schedule-advanced-reports |

### SuperOps (SO)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C1.1 | Yes | "Tickets that know the device context"; ticket fields article | https://superops.com/msp |
| C1.2 | Yes | Mailboxes under Domain and Email settings; "Add New Mailbox" | https://support.superops.com/en/articles/8544137-a-guide-to-setting-up-superops |
| C1.3 | Yes | SLA uses MSP or client business hours; "SLAs don't apply during holidays" (search snippet) | https://support.superops.com/en/articles/6642925-setting-up-holiday-management |
| C1.4 | Partial | "Scheduling in SuperOps" article; "SCHEDULING" tag; no dispatch board detail | https://support.superops.com/en/articles/9162522-scheduling-in-superops |
| C1.5 | Yes | "Project→Milestones→Tasks", Kanban, templates; Gantt only in marketing (search snippet) | https://support.superops.com/en/articles/6632327-getting-started-with-project-management |
| C1.6 | Partial | Timesheets in plan; Invoice Audit lists "worklog items that require your approval" (a billing approval, not timesheet approval) | https://support.superops.com/en/articles/8544137-a-guide-to-setting-up-superops |
| C1.7 | Yes | Event triggers, time triggers, runbooks: "Scan tickets for specific conditions and perform an action" | https://support.superops.com/en/articles/8544137-a-guide-to-setting-up-superops |
| C1.8 | Yes | "Settings > Ticket Scheduler > Create a Schedule" (search snippet) | https://support.superops.com/en/articles/8123305-faqs-psa |
| C1.9 | Yes | CSAT surveys for closed or resolved tickets, thumbs or 5-star (search snippet) | https://support.superops.com/en/articles/6632426-superops-advanced-configuration-for-reply-and-task-templates |
| C2.1 | Yes | Contract types: Recurring Service, Usage-Based, One-Time, Time and Material | https://support.superops.com/en/articles/10469472-getting-started-with-contract-management |
| C2.2 | Partial | No block-hours contract type; a Retainer Report shows "retainer hours purchased" and "hours consumed" | https://support.superops.com/en/articles/10469472-getting-started-with-contract-management |
| C2.3 | Yes | "Dynamic quantity adjusts item counts from... Clients, Sites, Assets, or Requesters" (search snippet) | https://support.superops.com/en/articles/10469510-understanding-billing-in-superops |
| C2.4 | Yes | Invoicing in both plans; "Every billable hour captured and invoiced" | https://support.superops.com/en/articles/6642955-generating-an-invoice |
| C2.5 | Yes | QuickBooks Online (and Desktop) in the marketplace | https://support.superops.com/en/articles/6632156-how-to-integrate-quickbooks-online-with-superops |
| C2.6 | Yes | Xero in the marketplace | https://support.superops.com/en/articles/9515555-how-to-integrate-xero-with-superops |
| C2.7 | Yes | Stripe lets clients pay invoices in the client portal; ACH not confirmed (search snippet) | https://superops.com/marketplace |
| C2.8 | Not found | Payments listed: Stripe, FlexPoint, Alternative Payments | https://superops.com/marketplace |
| C2.9 | Partial | Built-in Tax Framework (rates, regions, categories, applied automatically); no Avalara listed (search snippet) | https://forum.superops.com/msp/product-release-notes/post/release-notes-for-september-2026-z3oFreKz6eXQIJx |
| C2.10 | Yes | "Contract profitability analysis"; profitability reports | https://superops.com/msp |
| C3.1 | Add-on | No native CRM found; Zomentum CRM integration | https://superops.com/marketplace |
| C3.2 | Yes | "Quote Management"; quotes are converted to sales orders | https://support.superops.com/en/articles/14484855-creating-and-managing-sales-orders-in-superops |
| C3.3 | Partial | Pax8 subscription sync every 24 hours; usage-based Pax8 not supported; no Ingram, TD SYNNEX, or D&H | https://support.superops.com/en/articles/6632168-how-to-integrate-pax8-with-superops |
| C3.4 | Partial | Clients view quotes in the portal (requester roles such as approver); no e-signature found (search snippet) | https://support.superops.com/en/articles/7062695-using-the-client-portal |
| C3.5 | Yes | Create purchase orders, receive stock, complete fulfillment (search snippet) | https://support.superops.com/en/articles/14484855-creating-and-managing-sales-orders-in-superops |
| C3.6 | Not found | Asset "device lifecycle management" only | https://superops.com/pricing |
| C4.1 | Yes | Native RMM: "Custom alerts on AV and backup failures"; tickets "unified with your RMM and MDM" | https://superops.com/msp |
| C4.2 | Yes | "Unattended and WFH access"; Splashtop, TeamViewer, ScreenConnect integrations | https://superops.com/msp |
| C4.3 | Yes | Scripting, runbooks, "AI script generation" | https://superops.com/pricing?prod=msp |
| C4.4 | Yes | PSA and RMM in one platform: "Tickets that know the device context" | https://superops.com/msp |
| C5.1 | Partial | IT Documentation module; API field types include PASSWORD and SECURE_TEXT (search snippet); templates not confirmed | https://developer.superops.com/msp |
| C5.2 | Not found | Only documents linked to an asset were found | - |
| C5.3 | Yes | "topology mapping" (Super Plus plan) | https://superops.com/pricing?prod=msp |
| C5.4 | Not found | - | - |
| C5.5 | Yes | Knowledge base in both plans | https://superops.com/pricing?prod=msp |
| C5.6 | Yes | "network discovery" (Super plan) | https://superops.com/pricing?prod=msp |
| C6.1 | Partial | "Password files and folders... access control at all levels" (search snippet) | https://superops.com/managed-service-provider/password-management |
| C6.2 | Not found | - | - |
| C6.3 | Not found | - | - |
| C6.4 | Not found | - | - |
| C6.5 | Yes | Default plus custom technician roles; access limited per client group | https://support.superops.com/en/articles/6642957-setting-up-technician-roles |
| C6.6 | Yes | "Single Sign-On (SSO)"; Entra ID and Okta | https://support.superops.com/en/articles/8544137-a-guide-to-setting-up-superops |
| C6.7 | Yes | "Two-Factor Authentication (TFA)"; 2FA and IP whitelisting in plans | https://superops.com/pricing?prod=msp |
| C7.1 | Partial | "Client Management Made Easy" page (title only) (search snippet) | https://superops.com/psa-software/client-management |
| C7.2 | Not found | - | - |
| C7.3 | Partial | "Client-ready reports"; no QBR template found | https://superops.com/msp |
| C7.4 | Not found | - | - |
| C7.5 | Not found | - | - |
| C8.1 | Yes | Monica AI "Summarize Ticket"; AI Compose and rephrase (search snippet) | https://support.superops.com/en/articles/9064192-ai-powered-ticket-summarization |
| C8.2 | Yes | "Monica AI triage" | https://superops.com/msp |
| C8.3 | Partial | "ticket-to-article conversion" (KB) and script generation; AI KB drafting only in forum/marketing | https://superops.com/pricing |
| C8.4 | Partial | Toggles under Settings > My MSP > MonicaAI; uses OpenAI; monthly credits; no bring-your-own model found (search snippet) | https://support.superops.com/en/articles/9064192-ai-powered-ticket-summarization |
| C8.5 | Not found | - | - |
| C9.1 | Yes | Clients track "ticket information, project status, and invoices" in the portal (search snippet) | https://support.superops.com/en/articles/7062695-using-the-client-portal |
| C9.2 | Not found | - | - |
| C9.3 | Not found | - | - |
| C9.4 | Not found | - | - |
| C9.5 | Partial | Quotes are visible in the portal under the Company tab; approver role; quote status-change notifications (search snippet) | https://support.superops.com/en/articles/7062695-using-the-client-portal |
| C10.1 | Not found | Native RMM; NinjaOne, Datto, and N-able are not in the marketplace | https://superops.com/marketplace |
| C10.2 | Yes | Microsoft 365, Entra ID, Microsoft Intune | https://superops.com/marketplace |
| C10.3 | Partial | Google Calendar only | https://superops.com/marketplace |
| C10.4 | Yes | Acronis, Dropsuite, Axcient | https://superops.com/marketplace |
| C10.5 | Yes | SentinelOne, Huntress, Bitdefender, Sophos | https://superops.com/marketplace |
| C10.6 | Yes | "SuperOps API" developer docs | https://developer.superops.com/msp |
| C10.7 | Partial | MCP lists "webhook subscriptions"; no webhook setup guide was reached (search snippet) | https://support.superops.com/en/articles/16782631-superops-mcp-for-msps |
| C11.1 | Partial | "In-house migration" offered; no import tool documented | https://superops.com/msp |
| C11.2 | Partial | IT Glue and Hudu sync integrations; not a one-time import | https://superops.com/marketplace/hudu |
| C11.3 | Partial | Client "CSV import"; field mapping not described | https://support.superops.com/en/articles/8544137-a-guide-to-setting-up-superops |
| C12.1 | Not found | - | https://superops.com/pricing?prod=msp |
| C12.2 | Not found | - | - |
| C12.3 | Per endpoint | "per endpoint, per month, with unlimited technicians"; minimum of 150 endpoints; price by quote | https://superops.com/pricing?prod=msp |
| C13.1 | Yes | "CUSTOMIZABLE DASHBOARD"; widget dashboards | https://superops.com/msp |
| C13.2 | Yes | "custom data reports" | https://superops.com/pricing |
| C13.3 | Not found | - | - |
| C13.4 | Not found | - | - |
| C13.5 | Yes | "scheduled reports" / "scheduled sharing" | https://superops.com/pricing?prod=msp |

### IT Glue (ITG)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C5.1 | Yes | "asset template library"; flexible asset types (CSV import of flexible assets documented) | https://help.itglue.kaseya.com/help/Content/2-using/flexible-assets/where-to-document-various-it-assets.html |
| C5.2 | Yes | API related_items across "configurations, contacts, documents, ... flexible_assets, tickets" (search snippet); cross-account migration "preserves the related items" | https://api.itglue.com/developer/ |
| C5.3 | Add-on | Auto diagram in Network Glue ("tree and cluster views"; add-on $453/month) (search snippet); manual diagrams through "Embed Visio Online documents" | https://help.itglue.kaseya.com/help/Content/4-network-glue/using-network-glue/guide-to-the-network-glue-network-diagram.html |
| C5.4 | Partial | Locations with an address and a Google Map pin; no rack feature found, only a blog recommending external rack diagrams | https://help.itglue.kaseya.com/help/Content/1-admin/import-and-export/importing-csv-data-into-your-account.html |
| C5.5 | Yes | "Checklists, Workflows, and Runbooks" plus "AI-powered SOP generator" in all editions | https://www.itglue.com/pricing/ |
| C5.6 | Add-on | Network Glue: "device and port/connection documentation", $453/month add-on | https://www.itglue.com/pricing/ |
| C6.1 | Yes | "Vault and Password SafeShare" in all editions; passwords stored per organization | https://www.itglue.com/pricing/ |
| C6.2 | Yes | "each reveal resulting in an audit trail entry"; "At-Risk Password Report" (search snippet, security whitepaper) | https://www.itglue.com/resources/itglue-security/ |
| C6.3 | Add-on | "automated password rotation" is listed under Network Glue (add-on); no expiry reminders found | https://www.itglue.com/pricing/ |
| C6.4 | Yes | "Browser extension and mobile app" in all editions | https://www.itglue.com/pricing/ |
| C6.5 | Yes | Roles Administrator, Manager, Editor, Creator, Read-only, Lite; password access limited to "any combination of users and groups" (search snippet) | https://help.itglue.kaseya.com/help/Content/2-using/permissions/about-roles-and-permissions.html |
| C6.6 | Yes | "SSO/SAML, just-in-time SSO provisioning, and IP access control" in all editions | https://www.itglue.com/pricing/ |
| C6.7 | Yes | Administrators can turn on enforced MFA for all users (search snippet); whitepaper: "MFA is enforced on all user accounts" | https://help.itglue.kaseya.com/help/Content/2-using/permissions/about-roles-and-permissions.html |
| C7.1 | Not found | No customer 360 page documented on the pages reached (organization pages exist, but no dedicated overview evidence was captured) | - |
| C7.2 | Add-on | myITprocess (separate, from $199/month): "100+ standards library"; technology alignment reviews (search snippet) | https://www.itglue.com/pricing/ ; https://help.myitprocess.kaseya.com/help/Content/standards-alignment-compliance/TAM_Training_Manual.pdf |
| C7.3 | Add-on | myITprocess "QBR report builder" | https://help.myitprocess.kaseya.com/help/Content/reports/QBR-Report-Builder.htm |
| C7.4 | Add-on | myITprocess Strategic Roadmap "divided into four quarters" with a Budget Report (search snippet) | https://help.myitprocess.kaseya.com/help/Content/reports/QBR-Report-Builder.htm |
| C7.5 | Not found | No health or risk score found in IT Glue; standards scoring only in myITprocess | - |
| C9.4 | Add-on | MyGlue ($407/month): "end-user password and document managers ... co-managed collaboration ... self-service help center" | https://www.itglue.com/pricing/ |
| C10.1 | Yes | RMM syncs: "Addigy, Atera, Datto RMM, ... ConnectWise Automate, ... N-able RMM, NinjaRMM, ... Pulseway" (search snippet); limited by edition (Basic: one integration) | https://help.itglue.kaseya.com/help/Content/1-admin/getting-started/six-steps-to-a-successful-setup.html |
| C10.2 | Yes | Microsoft integration covers users, licenses, Intune devices and Entra ID; BitLocker keys and password rotation need Network Glue (search snippet) | https://help.itglue.kaseya.com/help/Content/1-admin/microsoft/it-glue-microsoft-integration-overview.html |
| C10.3 | Partial | Google Workspace only through Datto SaaS Protection backup sync (search snippet) | https://help.itglue.kaseya.com/help/Content/1-admin/other-integrations/integrating-datto-saas-protection-in-it-glue.html |
| C10.4 | Yes | Datto SaaS Protection, Datto Endpoint Backup, Spanning Backup for Microsoft 365 integrations | https://help.itglue.kaseya.com/help/Content/1-admin/other-integrations/integrating-with-spanning-backup-for-microsoft-365.html |
| C10.6 | Yes | "IT Glue API access" in all editions | https://api.itglue.com/developer/ |
| C11.2 | Partial | Imports Word, HTML and Confluence documents (100MB per import); no Hudu importer found; Cross-Account Migration is IT Glue to IT Glue only (search snippet) | https://help.itglue.kaseya.com/help/Content/2-using/documents/import-documents-in-to-it-glue.html |
| C11.3 | Yes | CSV import with a "File Import and Matching Guide" (matching rules per type; no matching for flexible assets) | https://help.itglue.kaseya.com/help/Content/1-admin/import-and-export/file-import-and-matching-guide.html |
| C12.1 | Not found (SaaS only) | "IT Glue is available strictly as a software-as-a-service (SaaS) platform" | https://www.itglue.com/pricing/ |
| C12.3 | Yes (documented) | Per user per month on a 36-month term with a 5-user minimum: Basic $29, Select $38, Enterprise $44; 1–4 user Enterprise option $49–102; onboarding fee "cannot be waived" | https://www.itglue.com/pricing/ |
| (P8 extra) | Yes | "Cooper Copilot AI and an AI-powered SOP generator" in all editions | https://www.itglue.com/pricing/ |

### Hudu (HUDU)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C5.1 | Yes | "Standardized layouts across teams and clients"; "Templates" | https://www.hudu.com/features |
| C5.2 | Yes | "Powerful relationships" / "Linked Relationships" | https://www.hudu.com/features |
| C5.3 | Yes | Network Maps rendered with Mermaid; LucidChart embeds; Radar "Build a network map" | https://www.hudu.com/features ; https://support.hudu.com/hc/en-us/articles/40793928646807-Mermaid-Diagrams |
| C5.4 | Yes | "Rack & physical layouts" | https://www.hudu.com/features |
| C5.5 | Yes | "Articles and internal documentation"; "Step-by-step checklists & SOPs" | https://www.hudu.com/features |
| C5.6 | Add-on | "Hudu Radar is an add-on product to help discover, document, and map client devices"; $44 to $449 per month | https://www.hudu.com/pricing |
| C6.1 | Yes | "Company and personal credential vaults" | https://www.hudu.com/features |
| C6.2 | Yes | Password changes tracked in Activity Logs; reveals logged (search snippet) | https://support.hudu.com/hc/en-us/articles/7718132777879-Password-Management |
| C6.3 | Not found | Expiration tracking covers domains, SSL, and contracts only | https://www.hudu.com/features |
| C6.4 | Yes | "Browser extension (Hudu Assist)" | https://www.hudu.com/pricing |
| C6.5 | Yes | "Role-based access and permissions"; "Group Permissions" | https://www.hudu.com/features |
| C6.6 | Yes | "Enforced SSO"; SAML with Google Workspace and OneLogin guides (search snippet) | https://www.hudu.com/pricing ; https://support.hudu.com/hc/en-us/articles/11310551739543-Understanding-SAML-SSO |
| C6.7 | Yes | "MFA, including Duo"; admin setting "All users must use 2FA" (search snippet) | https://www.hudu.com/pricing ; https://support.hudu.com/hc/en-us/articles/21388680733591-Admin-Security-Settings |
| C7.1 | Partial | "Magic Dash" company dashboard tiles (page title only) (search snippet) | https://www.hudu.com/tips_and_tricks_magic_dash |
| C7.2 | Not found | - | https://www.hudu.com/features |
| C7.3 | Not found | - | https://www.hudu.com/features |
| C7.4 | Not found | - | https://www.hudu.com/features |
| C7.5 | Not found | - | - |
| C8.1 | Not found | No ticketing (documentation product) | - |
| C8.2 | Not found | No ticketing | - |
| C8.3 | Partial | OpenAI integration lets Hudini "help with content" for KB write-ups; MCP server can create articles (search snippet) | https://www.hudu.com/integrations/open-ai |
| C8.4 | Yes | Admin > AI > Hudini; bring your own key (OpenAI, Azure OpenAI, Claude, Grok); "Hudu does not manage or include AI provider usage" (search snippet) | https://support.hudu.com/hc/en-us/articles/12356098186647-OpenAI |
| C8.5 | Not found | Only hosted providers are listed; community says local LLMs are not supported | https://support.hudu.com/hc/en-us/articles/30399540137751-Hudini-AI-v2 |
| C9.1 | Partial | "Client portals and controlled access" (documentation only; no tickets or invoices) | https://www.hudu.com/features |
| C9.2 | Not found | - | - |
| C9.3 | Not found | - | - |
| C9.4 | Yes | "Give clients access to their documentation with the external share portal" | https://www.hudu.com/features |
| C9.5 | Not found | - | - |
| C10.1 | Yes | Connected fields: NinjaOne, Datto RMM, ConnectWise RMM; PSA: Autotask, ConnectWise PSA, HaloPSA, SuperOps (search snippet) | https://support.hudu.com/hc/en-us/articles/32541029179671-Connected-Fields |
| C10.2 | Yes | Microsoft Office 365 and Intune integrations (search snippet) | https://support.hudu.com/hc/en-us/articles/32541029179671-Connected-Fields |
| C10.3 | Partial | Google Workspace SAML SSO only; no data integration found (search snippet) | https://support.hudu.com/hc/en-us/articles/11310882739735-SAML-SSO-with-Google-Workspace |
| C10.4 | Yes | Datto Backup integration (search snippet) | https://support.hudu.com/hc/en-us/articles/32541029179671-Connected-Fields |
| C10.5 | Not found | - | - |
| C10.6 | Yes | "Hudu API"; REST API with an API key | https://support.hudu.com/hc/en-us/articles/11422780787735-REST-API |
| C10.7 | Yes | Alert webhooks send a JSON payload on record create, update, or delete (search snippet) | https://support.hudu.com/hc/en-us/articles/9613883219991-Understanding-WebHooks |
| C11.2 | Yes | Team-run IT Glue migration (companies, assets, passwords with OTP); $199 fee currently waived (search snippet) | https://support.hudu.com/hc/en-us/articles/35018678965911-Migrate-Data-from-ITGlue-to-Hudu |
| C11.3 | Partial | "Data Import & Export" listed; CSV mapping not documented on the pages reached | https://www.hudu.com/features |
| C12.1 | Yes | "Yes, Hudu includes on-premise deployment options"; Docker on Ubuntu 22.04+, licence from Hudu HQ | https://www.hudu.com/pricing ; https://support.hudu.com/hc/en-us/articles/11475361347607-Getting-Started-With-Hudu-Self-Hosted |
| C12.2 | Not found | Minimum 4 GB RAM and 1 CPU only (search snippet) | https://support.hudu.com/hc/en-us/articles/11475312615831-Standard-Setup-Guide-for-Self-Hosted |
| C12.3 | Per user | "$27/user/mo" billed annually; "No minimums"; portal users free; Radar add-on per collector | https://www.hudu.com/pricing |

### ConnectWise Documentation (ITBoost) (CWD)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C5.1 | Yes | "Flexible Assets are created based on the custom templates you've created" (search snippet) | https://docs.connectwise.com/ITBoost/095/110 |
| C5.2 | Partial | Discovered assets "can be linked ... to KB articles, passwords, configurations and custom assets"; no relationship map | https://www.connectwise.com/platform/itboost/asset-discovery |
| C5.3 | Not found | Asset discovery page: no diagram or topology | https://www.connectwise.com/platform/itboost/asset-discovery |
| C5.4 | Partial | Locations are a core asset type (SOP steps link "Location"); rack documentation not found (search snippet) | https://docs.connectwise.com/ITBoost/040/030/020 |
| C5.5 | Yes | Knowledge base "with built-in best practices"; SOPs "standardize the way processes are followed" | https://www.connectwise.com/platform/itboost |
| C5.6 | Partial | Discovery through cloud integrations only (Azure, AWS, Office365, Webroot, Datto Backup, Meraki, TLS/SSL); no network scan | https://www.connectwise.com/platform/itboost/asset-discovery |
| C6.1 | Yes | "password vault"; v3 adds "granular permissions ... down to the record level" (search snippet) | https://docs.connectwise.com/ITBoost/110/010 |
| C6.2 | Yes | "generate password reports ... password audit trails" | https://www.connectwise.com/platform/itboost |
| C6.3 | Not found | Expiry notifications cover domains, SSL, flexible assets and templates, not passwords (search snippet) | https://docs.connectwise.com/ITBoost/095/130 |
| C6.4 | Not found | No browser extension documented | https://www.connectwise.com/platform/itboost |
| C6.5 | Yes | Record-level permissions on Passwords, KB, Runbooks, and Core and Custom Assets (search snippet) | https://docs.connectwise.com/ITBoost/110/010 |
| C6.6 | Yes | "Set Up ITBoost and SAML SSO"; "Set Up ITBoost and Azure SSO" (search snippet) | https://docs.connectwise.com/ITBoost/095/120/030 |
| C6.7 | Partial | Admins can require 2FA for a user; per user, not a global enforcement (search snippet) | https://docs.connectwise.com/ITBoost/095/050 |
| C7.3 | Not found | No QBR feature in ITBoost found | https://docs.connectwise.com/ITBoost |
| C8.3 | Not found | No AI documentation generation on the pages reached | https://www.connectwise.com/platform/itboost |
| C9.4 | Not found | Not documented on the pages reached | https://www.connectwise.com/platform/itboost |
| C10.x (PSA integration) | Yes | "Deep integration with ConnectWise PSA", one-click onboarding; notifications as a PSA service ticket | https://www.connectwise.com/platform/itboost |
| C11.2 | Yes | "Importing IT Glue into ITBoost" doc. Hudu import not found. (search snippet) | https://docs.connectwise.com/ITBoost/095/090/020 |
| C11.3 | Yes | "ITBoost Import Template"; importing "automatically creates the custom template form" (search snippet) | https://docs.connectwise.com/ITBoost/095/090/010 |
| C12.1 | Not found | Not documented | https://www.connectwise.com/platform/itboost |
| C12.3 | Partial | Quote-based; Basic, Plus and Premium tiers referenced (search snippet) | https://connectwise.com/platform/itboost/pricing |

### MSP Manager (N-able) (MSPM)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| status | Sold | "Try it free" / "Get a quote" on the product page; status post "MSP Manager: Service Plan & Ticketing Improvements" (2026-08-05); no end-of-life notice found; old customer portal retired 2025 | https://www.n-able.com/features/psa-software-for-msps ; https://status.n-able.com/category/msp-manager/ |
| C1.1 | Yes | "enterprise-grade ticketing system" | https://www.n-able.com/features/psa-software-for-msps |
| C1.2 | Yes | Emailed requests automatically become tickets "with the correspondence attached" | https://www.n-able.com/features/psa-software-for-msps |
| C1.3 | Partial | SLAs "can be defined" (no business-hours or holiday detail) | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C1.4 | Yes | Calendar appointments, iCal export, "staff workload overview" | https://www.n-able.com/features/psa-software-for-msps |
| C1.5 | Not found | - | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C1.6 | Partial | Ticket timers: "Starting a timer is as easy as just one click"; no timesheet approval found | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C2.1 | Partial | Service plans and service items with expiration and renewal | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-service-item-expiraton.htm |
| C2.4 | Yes | Bulk invoicing; invoices include time from tickets | https://www.n-able.com/features/psa-software-for-msps |
| C2.5 | Yes | "integrates with QuickBooks Online, QuickBooks Desktop, and Xero" | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C2.6 | Yes | Same: "... and Xero" | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C4.1 | Yes | Tickets created from the N-able RMM dashboard and tracked to resolution | https://www.n-able.com/features/psa-software-for-msps |
| C4.2 | Yes | Assets accessed through Take Control; "Take Control chat feature" | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C9.1 | Partial | Customers submit tickets and view knowledge articles and announcements (invoices in the portal not found) | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C13.1 | Partial | Managers can "review what their employees are working on"; "key business indicators" | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C13.2 | Partial | "reports can be generated" (no custom builder documented) | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C12.1 | Not found (hosted) | "a fully hosted helpdesk tool" (search snippet) | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |
| C12.3 | Not found | Price on request only ("Get a quote") | https://www.n-able.com/features/psa-software-for-msps |
| other P1–P13 | Not found | Projects, surveys, recurring tickets, workflow rules, payments, tax, CRM/quotes, procurement, warranty, service catalog, API/webhooks, scheduled reports: not on the pages reached | https://documentation.n-able.com/MSPM/userguide/en/Content/MSP-Manager-features-and-functionality.htm |

### Kaseya 365 Ops (K365)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| bundle | Yes | Seven modules: "Autotask, BMS or Vorex; IT Glue; myITprocess; Kaseya Quote Manager; ConnectBooster; Network Glue; and MyGlue" | https://www.kaseya.com/platform/kaseya-365-ops/ |
| bundle | Yes | "Autotask Ultimate and IT Glue Enterprise are included with Kaseya 365 Ops" | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C10.1 | Not found (RMM excluded) | No RMM in the Ops module list; "you can purchase Kaseya 365 Ops, User or Endpoint independently" (Endpoint is a separate SKU) | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C3.2 / C3.3 / C3.4 | Yes (bundled) | Kaseya Quote Manager is included (supplier e-ordering with Ingram and TD SYNNEX, and Stripe payments, per the Quote Manager help) | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C2.7 | Partial (bundled) | ConnectBooster is included, but "credit card and ACH processing fees are not included" | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C5.3 / C5.6 / C6.3 | Yes (bundled) | Network Glue (discovery, diagram, password rotation) is included | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C7.2 / C7.3 / C7.4 | Yes (bundled) | myITprocess (standards, QBR, roadmap) is included | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C9.4 | Yes (bundled) | MyGlue is included | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C8.x | Partial | Marketing only: "AI-driven automation", "AI-powered workflows"; AI capabilities come from the bundled Autotask and IT Glue Cooper Copilot | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C12.1 | Not found | No on-prem mentioned (all bundled modules are SaaS) | https://www.kaseya.com/platform/kaseya-365-ops/ |
| C12.3 | Yes (documented) | "$129 per user per month", "sold as a single subscription per user", minimum 3 users for new customers, "one-year term commitment", renewal increase "capped at 5% plus CPI" | https://www.kaseya.com/platform/kaseya-365-ops/ |

### QuoteWerks (QW)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C3.2 | Yes | "use previously setup products, bundles, required items, optional items, quote templates" | https://quotewerks.com/solutions/quoting-software/ |
| C3.3 | Yes (Pinnacle tier for IT/MSP distributor content) | Ingram Micro, TD SYNNEX, D&H, Amazon Business: "Access supplier product information, pricing, availability"; Pinnacle adds "IT/MSP distributor content" | https://quotewerks.com/integrations/ ; https://quotewerks.com/prices/ |
| C3.4 | Yes (QuoteValet, Balanced tier and up) | "Get customer signatures electronically"; "Electronic acceptance records the agreement"; "Know when quotes are viewed" | https://quotewerks.com/quotevalet/ |
| C3.5 | Partial (Pinnacle tier) | Pinnacle adds "procurement tracking"; VendorRFQ add-on $20/mo per user | https://quotewerks.com/prices/ |
| C3.1 / CRM-PSA integrations | Yes | HubSpot, Salesforce, ConnectWise, Autotask, HaloPSA, Zoho CRM; "115+ native integrations", Zapier, webhooks/API | https://quotewerks.com/integrations/ |
| C2.5 | Add-on | QuickBooks Online integration "$20/mo per site" | https://quotewerks.com/prices/ |
| C2.6 | Add-on | Xero integration "$20/mo per site" | https://quotewerks.com/prices/ |
| C2.7 | Yes (via QuoteValet gateways) | buyers pay "by credit card or ACH" through "80+ supported gateways" | https://quotewerks.com/quotevalet/ |
| C2.9 | Yes (Pinnacle tier) | Pinnacle adds "US sales tax rates" | https://quotewerks.com/prices/ |
| C8.x | Partial | Essential tier includes "AI Scripting" (no further detail on the page) | https://quotewerks.com/prices/ |
| C12.1 / deployment | Yes (desktop) | "Choose Web, Desktop, or Hybrid"; Desktop "requires a shared file server and either an on-premises SQL Server or hosted SQL database"; Web offers "QuoteWerks Hosted Database" or "Self-Hosted Microsoft SQL Environment" | https://quotewerks.com/quotewerks-web/quotewerks-web-for-desktop-users/ |
| C12.3 / pricing | Per concurrent user | Essential $49, Balanced $79, Pinnacle $99 per concurrent user/mo (annual about 8% less); unlimited named users; "No activation fees. No mandatory annual contracts." | https://quotewerks.com/prices/ |

### ConnectWise CPQ (CPQ)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C3.1 | Partial | "visibility into your entire sales pipeline, from opportunity to project handoff" (through the PSA/CRM integration) | https://www.connectwise.com/platform/cpq |
| C3.2 | Yes | "Quote templates, automated workflows"; item management and vendor catalogs; leasing and contract options | https://www.connectwise.com/platform/cpq/request-pricing/compare-features |
| C3.3 | Yes | "Pull and compare pricing from multiple distribution partners"; Ingram, TD SYNNEX, D&H, Arrow named. Pax8 not found. | https://www.connectwise.com/platform/cpq |
| C3.3 | Yes | D&H: "real-time product and pricing feeds", ordering once the deal is won (search snippet) | https://www.connectwise.com/platform/cpq/integration/dh-distributing |
| C3.4 | Yes | "eSignature" in every tier; "online quote delivery, and e-signature" | https://www.connectwise.com/platform/cpq/request-pricing/compare-features |
| C3.5 | Partial | "Procurement automation" in Premium only | https://www.connectwise.com/platform/cpq/request-pricing/compare-features |
| C2.7 | Partial | "ePayment via Authorize.net" in Premium; no Stripe | https://www.connectwise.com/platform/cpq/request-pricing/compare-features |
| C10.x (PSA integration) | Yes | PSA integration with "ConnectWise PSA and AutoTask" in every tier; "Combine ConnectWise PSA and CPQ, to place e-orders" | https://www.connectwise.com/platform/cpq/request-pricing/compare-features |
| C10.x (CRM) | Partial | Salesforce, Dynamics and NetSuite integrations in Standard and Premium only | https://www.connectwise.com/platform/cpq/request-pricing/compare-features |
| C12.1 | Not found | Not documented | https://www.connectwise.com/platform/cpq |
| C12.3 | Partial | Tiers by user count: Basic up to 3 users, Standard and Premium unlimited; price on request | https://www.connectwise.com/platform/cpq/request-pricing/compare-features |

### CloudRadial (CR)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C7.1 | Partial | vCIO planner "a clear roll-up report across all of your clients" (no per-client 360 page described) | https://www.cloudradial.com/vcio-account-planner |
| C7.2 | Yes | Assessment templates "pushed to multiple clients"; scoring generates "full risk reports"; "NIST 800-171a form" template | https://www.cloudradial.com/assessments |
| C7.3 | Yes | "On-Demand QBRs"; "QBRs and reports on demand" | https://www.cloudradial.com/qbr |
| C7.4 | Partial | Roadmap: "An IT roadmap they can see", "Show item priority and pricing"; budget only as revenue/margin per quarter, the word "budget" is not used | https://www.cloudradial.com/vcio-account-planner |
| C7.5 | Partial | "Client Scoring" identifies sales opportunities (not a health score) | https://www.cloudradial.com/qbr |
| C9.1 | Yes | clients "check ticket statuses"; invoices "pulled in from your PSA" with printable copy | https://www.cloudradial.com/unifiedclientportal ; https://blog.cloudradial.com/feature-deep-dive-invoices-quotes-and-agreements (search snippet) |
| C9.2 | Yes | Service Catalog with "Customized Questions" and "Approval Routing" | https://www.cloudradial.com/features/service-catalog |
| C9.3 | Yes | "Collaborate with clients, including in-house IT staff"; role-based read/edit per user; features toggled per client | https://www.cloudradial.com/comanagedit |
| C9.4 | Partial | "Endpoint Reporting: Devices and their details"; knowledge base articles; IT Glue documents linked only as a public link ("This isn't integration") | https://support.cloudradial.com/hc/en-us/articles/34519402123668-CloudRadial-Unified-Client-Portal-UCP-Overview (search snippet) ; https://www.cloudradial.com/integrations/it-glue (search snippet) |
| C9.5 | Yes | request approvals "before you provision or start work"; quote PDFs and links from the PSA shown in the portal; Storefront "Request a Quote" | https://www.cloudradial.com/unifiedclientportal ; https://blog.cloudradial.com/feature-deep-dive-invoices-quotes-and-agreements (search snippet) |
| C8.1 | Partial | ServiceAI "suggests a proven resolution" and coaches tech replies; no summarization or reply drafting described | https://www.cloudradial.com/serviceai |
| C8.2 | Yes (Professional tier and up) | ticket "auto-categorized, prioritized, and routed to the right tech" | https://www.cloudradial.com/serviceai ; https://www.cloudradial.com/pricing |
| C8.3 | Yes | builds knowledge base articles from tickets, chat logs and solutions | https://www.cloudradial.com/serviceai |
| C8.4 | Partial | ticket data isolated per MSP; "Azure OpenAI" infrastructure; no admin settings detailed | https://www.cloudradial.com/serviceai |
| C8.5 | Not found | Azure OpenAI only; no model choice or local model mentioned | https://www.cloudradial.com/serviceai |
| C13.1 | Yes | Dashboards give clients "the big picture for compliance, cybersecurity, and more" | https://www.cloudradial.com/qbr |
| C13.2 | Not found | no custom report builder described; third-party and custom reports are "archived in the portal" | https://www.cloudradial.com/qbr ; https://www.cloudradial.com/ |
| C13.3 / C13.4 / C13.5 | Not found | not documented on the pages reached | https://www.cloudradial.com/qbr |
| C10.x / PSA | Yes | Autotask, ConnectWise Manage, HaloPSA, Kaseya BMS, Syncro; Microsoft 365; "open API" | https://www.cloudradial.com/integrations |
| C12.1 / deployment | Cloud (SaaS) | browser, Microsoft Teams embed or desktop tray app; no self-hosted option | https://www.cloudradial.com/unifiedclientportal |
| C12.3 / pricing | Per portal user, suite tiers | Starter $145/mo (up to 500 users); Professional from $795/mo; Enterprise from $1,795/mo; setup fee equals one month; annual commitment billed monthly; "synced user or asset management agent" counted | https://www.cloudradial.com/pricing |

### Lifecycle Insights (LI)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C7.1 | Partial | Customer Success dashboard plots value against effort, with dots coloured by health; Customer Detail page (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948890729115-Customer-Success-and-the-CS-Dashboard |
| C7.2 | Yes | score = "sum of weighted points earned divided by the sum of weighted points possible" times 100; comparison reports (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948755470107-Assessments-scoring-and-weighting |
| C7.3 | Yes | Report Builder makes a "reusable business review template"; "Business Review Standards score" (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948870056987-Report-Builder-V2 ; https://help.lifecycleinsights.io/hc/en-us/articles/17948882794011-Customer-Success-Insights |
| C7.4 | Yes | Roadmap Board puts recommendations in quarterly lanes; budget forecast over "the next six quarters" from EOL assets, contracts and warranties (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948811047323-Using-Recommendations-Boards ; https://help.lifecycleinsights.io/hc/en-us/articles/17948628292507-Budget-Forecasts-Report-Creation-and-Reporting-Options |
| C7.5 | Yes | health score from weighted metrics (CSAT, sentiment, assessment scores); SmileBack automatic (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948910739995-Customer-Health-Metrics-v2-0 |
| C13.1 | Yes | Dashboard Tiles v2, budget forecast tile (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948570500507-Dashboard-Tiles-v2 |
| C13.2 | Yes | Report Builder V2 "template method to create reports across all your vCIO companies" (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948870056987-Report-Builder-V2 |
| C13.3 / C13.4 / C13.5 | Not found | not documented in reachable sources; CSV export of the item analysis table only | https://help.lifecycleinsights.io/hc/en-us/articles/17948664292123-How-to-Compare-Assessment-Analytics (search snippet) |
| PSA integration | Yes | Autotask: "Account, User, and Asset (Configuration) data is pulled", warranty write-back; ConnectWise Manage via API keys; pricing page lists Syncro and Halo PSA (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948218306843-Datto-Autotask-PSA-Integration ; https://help.lifecycleinsights.io/hc/en-us/articles/17948252317211-ConnectWise-Manage-Integration |
| RMM integration | Partial | RMM data only indirectly, via PSA fields (DattoLastCheckInDateTime) or Hudu; no direct N-able integration found (search snippet) | https://help.lifecycleinsights.io/hc/en-us/articles/17948370317211-Asset-LCI-Field-Mapping-by-Source ; https://help.lifecycleinsights.io/hc/en-us/articles/17948316050715-Hudu |
| C12.1 / deployment | Cloud (SaaS) | SOC 2 hosted service; end of support after 2027-03-31 | https://www.scalepad.com/lifecycle-insights |
| C12.3 / pricing | Not sold | "no longer available for new sales"; ScalePad CS is $25 per client per month on one ScalePad page and an "Add-on, $5/client" on another (search snippet, conflicting) | https://www.scalepad.com/lifecycle-insights ; https://www.scalepad.com/lifecycle-manager/pricing |

### BrightGauge (Reports and Dashboards) (BG)

| Row | Value | Evidence | Source (accessed 2026-12-20) |
|---|---|---|---|
| C13.1 | Yes | Autotask datasource: "130+ Default KPIs, 18 Datasets" (search snippet) | https://www.brightgauge.com/integrations |
| C13.2 | Yes | Report Designer: add "gauges, text modules, images ... cover page" (search snippet) | https://docs.connectwise.com/BrightGauge/070/010 |
| C13.3 | Yes | Clicking a gauge opens its metrics and can "navigate to the original source of information" (search snippet) | https://docs.connectwise.com/BrightGauge/120/020 |
| C13.4 | Yes | "displaying your dashboards on a big screen TV" (search snippet) | https://docs.connectwise.com/BrightGauge/010/020?mt-learningpath=brightgauge |
| C13.5 | Yes | "daily, weekly, or monthly recurring report schedule"; optional PDF attachment up to 25MB (search snippet) | https://docs.connectwise.com/BrightGauge/070/030 |
| C7.3 | Yes | Client Reporting: choose a client, then "send it immediately or schedule it" (search snippet) | https://docs.connectwise.com/BrightGauge/070/030 |
| C10.x (PSA sources) | Yes | Datasources for ConnectWise PSA Cloud and On-Premises, and Autotask (search snippet) | https://docs.connectwise.com/BrightGauge/040 |
| C10.1 | Yes | Datasources for ConnectWise RMM, Datto RMM and NinjaOne (NinjaRMM) (search snippet) | https://docs.connectwise.com/BrightGauge/040/010/160 |
| C10.2 | Not found | No native Microsoft 365 datasource; a community post requests one (search snippet) | https://product.connectwise.com/communities/96/topics/23156-microsoft-365-integration-to-brightgauge |
| C10.4 | Yes | "Datto REST API" datasource under Backup (search snippet) | https://docs.connectwise.com/BrightGauge/040/010/190 |
| C10.5 | Yes | "Connect to SentinelOne" under Security, with agent and threat datasets (search snippet) | https://docs.connectwise.com/BrightGauge/040/010/400 |
| C2.5 | Yes | Datasources for "Intuit QuickBooks Online", QuickBooks On-Premises and QuickBooks Web Connector (search snippet) | https://www.brightgauge.com/integrations |
| C2.6 | Yes | Integrations include "Datto and Xero" (search snippet) | https://www.brightgauge.com/integrations |
| C10.x (database / custom) | Partial | MySQL, Microsoft SQL Server and PostgreSQL connectors, marked "Contact Sales"; "Client Mapping for Custom Datasets" (search snippet) | https://docs.connectwise.com/BrightGauge/090/030 |
| C12.1 | Not found | SaaS; an agent only connects on-premises data sources (search snippet) | https://docs.connectwise.com/BrightGauge/040/020/030 |
| C12.3 | Partial | Flat monthly plans ($335, $465, $655 a month), datasource and admin add-ons, free viewers; not per technician (search snippet) | https://www.brightgauge.com/pricing |
