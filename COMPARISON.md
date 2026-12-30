# Evaluating Clientst0r

This page is for teams deciding whether Clientst0r fits next to, or instead of, the tools they already run. It has
three parts:

1. **[Where Clientst0r is different](#where-clientst0r-is-different)**: the capabilities that set it apart, with
   their verification status.
2. **[Product notes](#product-notes)**: named products, what they are, how they are licensed and where they are
   stronger. Facts about other products come from their own documentation and pricing pages, linked beside each
   claim. They were **reviewed on 2026-12-10**. Vendors change products and prices often, so check the source
   before you decide.
3. **[Coverage by tool category](#coverage-by-tool-category)**: what Clientst0r does natively, through
   integrations, what is planned, and where a dedicated tool fits better.

**Labels used on this page:**

| Label | Meaning |
|---|---|
| **Native** | Built into the product. |
| **Integration** | Available through a separate product, add-on or integration. |
| **Partial** | Present, with a stated limitation. |
| **Planned** | On the product's published roadmap, not shipped. |
| **Not offered** | The vendor states the product does not do it. |
| **Not verified** | We could not confirm it from official sources. This does **not** mean the product lacks it. |

Status for Clientst0r itself comes from [`docs/feature-inventory.json`](docs/feature-inventory.json) and the
[roadmap](docs/ROADMAP.md). The inventory records whether each feature is implemented, has test evidence, and is
production ready.

---

## The basics

| | Clientst0r |
|---|---|
| License | MIT. No license fee, no seat or customer limits, no paid tiers, no license activation |
| Deployment | Self-hosted: `docker compose up -d`, or `bash install.sh` on Ubuntu / Debian |
| Database | MariaDB (MySQL also supported) on your infrastructure; SQLite for local development |
| Topology | One server per MSP is the normal setup; several application servers are supported, failover tested on one machine only |
| Tenancy | Every record belongs to a customer organization; customer users see only their own |
| Updates | Administration → System → System Updates: signed-tag check, preflight and a verified backup before Apply. Rollback is a manual restore command |
| Exports | Documents to Markdown, HTML, DOCX, PDF; audit logs to CSV/JSON; financial reports to CSV; whole-install JSON export |
| Telemetry | None. Outbound calls are the GitHub update check and the integrations and AI providers you configure |
| What you pay for | Your server and your time. Optional hosting and support are offered separately by [MSP Reboot](https://mspreboot.com) |

---

## Where Clientst0r is different

Commercial platforms have many of these capabilities in some form. What is unusual is having all of them in one
self-hosted, MIT-licensed application, built on one customer model.

| Capability | Clientst0r status | Notes |
|---|---|---|
| Documentation, credential vault and PSA in one application | Native | One customer record links tickets, documents, assets, credentials, contracts and invoices |
| Automatic private AI troubleshooting notes on tickets (OPTIONAL AI) | Native, not production-verified | Written when a ticket is created, the customer replies, it is escalated, or it stays open for a set number of hours. Notes wait for a technician to review them and customers never see them. Off by default. Not yet checked against a live AI provider |
| Customer-specific communication analysis | Native | Reply rules, customer and contact communication preferences, a response review before sending, held replies needing supervisor approval. No AI required |
| Conditional (IF/THEN) ticket workflows | Native | Checklists with dependencies, approvals, evidence, customer acknowledgment and branches; versioned templates; a process-flow view |
| Evidence-based closure requirements | Native | Closing is refused until the configured requirements are met; overrides are audited. Automatic closes are checked too (not yet verified on a live install) |
| Customer 360 | Native | Business profile, support policy, sites, domains with DNS and certificate discovery, vendors, cloud services, phone systems, physical security, security controls, backup and DR, standards, lifecycle, roadmap and budget |
| Physical infrastructure tracing | Native | Device artwork from a hardware catalog, rack elevations, ports, patch panels, wall jacks and end-to-end cable traces |
| Technician access governance | Native | L1/L2/L3 presets per customer with expiry, effective-access explanations, credential reveal approval, break-glass, second-administrator approval of protected changes |
| Local AI models | Native | Ollama for ticket AI and documentation AI |
| Self-hosted ownership and open-source license | Native | MIT; your server, your database, your backups |
| Unlimited users and customers, no paid feature tiers | Native | No seat counting or license keys in the code |

Not every competitor lacks these. Several have their own AI assistants, portals and workflow engines (see
the product notes below), and most have far larger integration ecosystems.

---

## Product notes

Each note covers what the product is, how it is deployed and licensed, where it overlaps with Clientst0r and where
it is the stronger choice. Prices are as published on the vendor's own pricing page on the review date, in the
vendor's currency, before tax.

### At a glance

| Product | Category | Deployment | License | Published pricing model | Source |
|---|---|---|---|---|---|
| **Clientst0r** | PSA, documentation, vault, assets | Self-hosted | MIT | No license fees | [LICENSE](LICENSE) |
| IT Glue | IT documentation | SaaS only | Proprietary | Per user per month, 36-month term, 5-user minimum, onboarding fee | [itglue.com/pricing](https://www.itglue.com/pricing/) |
| Hudu | IT documentation | Cloud or self-hosted (same price) | Proprietary | Per user per month; free portal users | [hudu.com/pricing](https://www.hudu.com/pricing) |
| HaloPSA | PSA | Cloud, private cloud, on-premises | Proprietary | Per agent per month; paid onboarding | [usehalo.com/pricing](https://usehalo.com/pricing/) |
| ConnectWise PSA | PSA | Mainly cloud | Proprietary | On request | [connectwise.com/platform/psa](https://www.connectwise.com/platform/psa) |
| Autotask PSA | PSA | Cloud | Proprietary | On request | [datto.com/products/autotask-psa](https://www.datto.com/products/autotask-psa/) |
| Syncro | PSA and RMM | SaaS | Proprietary | Per technician per month, unlimited endpoints | [syncrosecure.com/pricing](https://syncrosecure.com/pricing/) |
| ITFlow | PSA, documentation, billing | Self-hosted (managed hosting offered) | AGPL-3.0 | Free software | [github.com/itflow-org/itflow](https://github.com/itflow-org/itflow) |
| NetBox | Network source of truth (DCIM / IPAM) | Self-hosted; NetBox Cloud and Enterprise from NetBox Labs | Apache-2.0 | Free software; commercial editions | [github.com/netbox-community/netbox](https://github.com/netbox-community/netbox) |
| Zammad | Help desk | Self-hosted or hosted | AGPL-3.0 | Hosted per agent; optional support contracts | [zammad.com/en/pricing](https://zammad.com/en/pricing) |

### Capability coverage

This table covers only the capabilities where the products differ most. "Not verified" is common because vendor
pages are written for buyers, not for comparison.

| | Ticketing / PSA | IT documentation | Credential vault | Racks, cables, IPAM | Native RMM | Billing | AI assistance | Local LLM documented |
|---|---|---|---|---|---|---|---|---|
| **Clientst0r** | Native | Native | Native | Native | Integration (13 RMMs incl. Rem0te) | Native (payments and tax partial) | Native, OPTIONAL AI | Native (Ollama) |
| IT Glue | Integration ([source](https://www.itglue.com/features/)) | Native | Native | Partial: network docs via the paid Network Glue add-on; racks not verified | Integration | Not verified | Native ([source](https://www.itglue.com/pricing/)) | Not verified |
| Hudu | Not verified | Native | Native | Native: rack management and IPAM ([source](https://www.hudu.com/pricing)) | Integration | Not verified | Native, bring your own provider key ([source](https://support.hudu.com/hc/en-us/articles/30399540137751-Hudini-AI-v2)) | Not verified |
| HaloPSA | Native | Not verified | Partial: password storing ([source](https://usehalo.com/pricing/)) | Not verified | Integration | Native | Native ([source](https://usehalo.com/pricing/)) | Not verified |
| ConnectWise PSA | Native | Integration (separate product) | Not verified | Not verified | Integration / bundle | Native | Native ([source](https://www.connectwise.com/platform/ai/sidekick-psa)) | Not verified |
| Autotask PSA | Native | Integration (separate product) | Not verified | Not verified | Integration (Datto RMM) | Native | Partial ([source](https://www.datto.com/products/autotask-psa/)) | Not verified |
| Syncro | Native | Partial: documentation module | Partial: credential management | Not verified | Native | Native | Native ([source](https://syncrosecure.com/pricing/)) | Not verified |
| ITFlow | Native | Native | Native | Partial: IP plans and rack drawings ([source](https://github.com/itflow-org/itflow)) | Not verified | Native | Native, optional ([source](https://docs.itflow.org/ai)) | Native: Ollama, LocalAI ([source](https://docs.itflow.org/ai)) |
| NetBox | Not offered ([scope](https://github.com/netbox-community/netbox)) | Partial: infrastructure records only | Not verified | Native: DCIM, IPAM, cable tracing | Not offered | Not verified | Native: NetBox Copilot ([source](https://netboxlabs.com/docs/copilot/)) | Partial: on-premises Copilot add-on |

### IT Glue (Kaseya)

- **What it is:** a SaaS IT documentation platform: documentation, SOPs and runbooks, a password vault with
  rotation, flexible assets and relationship mapping. Network discovery and diagrams come through the paid
  Network Glue add-on. ([features](https://www.itglue.com/features/))
- **Deployment and licensing:** SaaS only, with no on-premises version offered or planned. Priced per user per
  month on a 36-month term, with a minimum of 5 users and an onboarding fee. ([pricing and FAQ](https://www.itglue.com/pricing/))
- **Overlap with Clientst0r:** documentation, vault, assets, runbooks. Clientst0r also has native ticketing and
  billing; IT Glue connects to a PSA instead.
- **Where IT Glue is stronger:** a mature, hosted service with 60+ integrations, a mobile app, a browser extension,
  SSO, password rotation for directory accounts, and a vendor statement of SOC 2 compliance.
  ([features](https://www.itglue.com/features/))

### Hudu

- **What it is:** IT documentation with a password vault, asset management, rack management, IPAM, a client portal
  and website and SSL monitoring. ([pricing](https://www.hudu.com/pricing))
- **Deployment and licensing:** cloud or self-hosted at the same per-user price. Self-hosted installs need a license
  key from Hudu's billing portal. ([pricing](https://www.hudu.com/pricing),
  [self-hosted guide](https://support.hudu.com/hc/en-us/articles/42785609779863-Self-Hosted-Standard-Setup-Guide))
- **Overlap with Clientst0r:** documentation, vault, assets, racks, IPAM, portal, website monitoring.
- **Where Hudu is stronger:** a focused, polished documentation product with 60+ integrations, a mobile app, a
  large user community and commercial support. ([pricing](https://www.hudu.com/pricing))
- Clientst0r imports from Hudu: [importing from Hudu](docs/importing-from-hudu.md).

### HaloPSA

- **What it is:** a PSA with ticketing, billing (time and materials, recurring, quote to invoice), a self-service
  portal, a CMDB with asset discovery, stock and inventory, and accounting integrations. Its AI features ("Halo AI")
  include suggested replies, sentiment analysis, drafts and triage. ([pricing](https://usehalo.com/pricing/))
- **Deployment and licensing:** Halo Cloud, private cloud or on-premises. On-premises installs run on SQL Server and
  IIS and contact Halo's license validation server. Priced per agent per month, with paid onboarding.
  ([deployment guide](https://www.usehalo.com/guides/2510), [pricing](https://usehalo.com/pricing/))
- **Where HaloPSA is stronger:** a mature PSA with broad accounting and RMM integrations, larger-scale deployments
  and vendor support.

### ConnectWise PSA

- **What it is:** a PSA with service desk, SLAs, time tracking, projects, automated billing, CPQ and reporting, part
  of the ConnectWise platform. AI comes through "ConnectWise Sidekick for PSA" (ticket summaries, sentiment,
  translation, AI-assisted resolution and email responses).
  ([PSA](https://www.connectwise.com/platform/psa), [Sidekick](https://www.connectwise.com/platform/ai/sidekick-psa))
- **Deployment and licensing:** mainly cloud. Pricing is on request.
- **Where ConnectWise PSA is stronger:** a large integration marketplace with a certified partner programme, a big
  peer community, formal training, and many years of production use at large MSPs.
  ([marketplace](https://marketplace.connectwise.com/psa-certified))
- Clientst0r can sync companies, contacts and tickets from ConnectWise PSA.

### Autotask PSA (Kaseya / Datto)

- **What it is:** a cloud PSA with service desk, contract, labour and expense billing, Datto RMM integration, 170+
  integrations, a mobile app and a client portal. ([product page](https://www.datto.com/products/autotask-psa/))
- **Deployment and licensing:** cloud only. Pricing is on request.
- **Where Autotask is stronger:** deep integration with the Kaseya and Datto stack, a large ecosystem and vendor
  support.
- Clientst0r can sync companies, contacts and tickets from Autotask.

### Syncro

- **What it is:** a combined PSA and RMM: native patching, scripting and remote access alongside ticketing,
  invoicing and payments, recurring billing, a client portal, a documentation module and credential management.
  ([pricing](https://syncrosecure.com/pricing/))
- **Deployment and licensing:** SaaS, priced per technician per month with unlimited endpoints.
  ([pricing](https://syncrosecure.com/pricing/))
- **Where Syncro is stronger:** a **native RMM** in the same product. Clientst0r is not an RMM and works with a
  paired one. Syncro also offers vendor support and states SOC 2 Type II certification.
  ([pricing](https://syncrosecure.com/pricing/))

### ITFlow

- **What it is:** the closest open-source neighbour. A self-hosted PSA and documentation platform covering ticketing
  with SLA timers, recurring tickets and projects, documentation of assets, contacts, licences and domains,
  encrypted credentials, network IP plans and rack drawings, quotes, invoices, recurring billing, payments and
  expenses, and a client portal. It has optional AI with Ollama, OpenAI or LocalAI.
  ([repository](https://github.com/itflow-org/itflow), [AI docs](https://docs.itflow.org/ai))
- **Deployment and licensing:** self-hosted under AGPL-3.0 (PHP and MariaDB); managed hosting is offered.
- **Differences:** Clientst0r is MIT-licensed and adds Service Intelligence, Customer 360, per-customer
  technician access governance, catalog-based hardware artwork with cable tracing, and paired-RMM workflows.
  ITFlow is lighter to run, has a longer public history and has its own community.
- Clientst0r can sync companies, contacts and tickets from ITFlow and post notes to ITFlow tickets.

### NetBox

- **What it is:** the reference open-source "network source of truth": DCIM (racks, devices, power), IPAM, circuits,
  cables with tracing, plugins and a REST API. By design it does not talk to network devices and is not a
  monitoring tool. ([repository](https://github.com/netbox-community/netbox))
- **Deployment and licensing:** Apache-2.0, self-hosted; NetBox Labs sells NetBox Cloud (with a free tier) and
  Enterprise. ([NetBox Cloud](https://netboxlabs.com/products/free-netbox-cloud/))
- **Where NetBox is stronger:** data-centre-scale modelling (power, circuits, multi-site DCIM), automation tooling
  and a large plugin ecosystem. If network modelling is your main need, NetBox is the better fit. Clientst0r's
  hardware documentation is aimed at MSP customer sites: closets, panels, wall jacks and the desk.

### Zammad

- **What it is:** an open-source help desk (AGPL-3.0), self-hosted or hosted, with an AI add-on on its paid plans.
  ([repository](https://github.com/zammad/zammad), [pricing](https://zammad.com/en/pricing))
- **Where Zammad is stronger:** omnichannel help desk features and a mature ticketing core. It is not an MSP
  platform: there is no IT documentation, credential vault or billing.

### Software licensing: an illustration

> [!NOTE]
> This illustration covers **software license fees only**, at the list prices published on the review date. It
> **excludes** hosting and infrastructure, administration time, backups, support contracts, migration, onboarding
> fees, add-ons, taxes and third-party API costs (including AI providers). Those costs are real for every option,
> and for a self-hosted application you carry them yourself. The products also cover different scopes, so this is
> not a like-for-like price comparison.

| For 8 technicians, per month | Published list price | Notes |
|---|---|---|
| Clientst0r | $0 software license | You run the server; optional paid hosting and support exist |
| IT Glue Basic | 8 × $29 = $232 | 36-month term, onboarding fee, documentation only ([source](https://www.itglue.com/pricing/)) |
| Hudu | 8 × $27 = $216 | Billed annually; documentation only ([source](https://www.hudu.com/pricing)) |
| Syncro Core | 8 × $129 = $1,032 | Billed annually; includes RMM ([source](https://syncrosecure.com/pricing/)) |
| HaloPSA | 8 × £66 = £528 | Billed annually, plus onboarding ([source](https://usehalo.com/pricing/)) |

---

## Coverage by tool category

### IT documentation tools

**Native**

| Capability | Status | Notes |
|---|---|---|
| Per-customer documents, templates, global knowledge base shared with chosen customers or groups | Native | WYSIWYG or Markdown; file attachments and expiring share links on customer documents |
| Versions, compare and restore; owners, review dates, drafts, approval | Native | |
| Documentation readiness scores and repair queue | Native | |
| Customer 360 IT profile | Native | See [docs/CUSTOMER_360.md](docs/CUSTOMER_360.md) |
| Assets with custom types and fields on the form and API | Native | Change history per asset and bulk edit; tag changes are not recorded |
| Hardware catalog, panel artwork, ports, cables, racks, labels, diagrams | Native | Documentation only; nothing is read from or pushed to devices |
| IPAM, VLANs, network config backups over SSH | Native | |
| Search | Native | Full-text matching of every word (or an alias) in document, knowledge-base, ticket and asset text, nested-folder paths, related records, highlighted matches, saved searches and the Ctrl+K palette; results are ranked by relevance |
| Office document editing (ONLYOFFICE, Collabora, Microsoft 365) | Native | Confirmed working by the owner (2026-12-10); each editor service still has its own provider check to complete |

**Through integrations and importers:** IT Glue and Hudu importers (organizations, assets, passwords, documents;
contacts, locations, networks; attachments and relationships only through the one-customer rehearsal), CSV/xlsx import, MagicPlan floor plans,
UniFi, Omada and Grandstream controller sync.

**When a dedicated tool fits better:** if you need a hosted service with no server to run, or a larger
integration ecosystem.

#### Importer behavior

Dry run is on by default. Each job keeps a log and tags imported records with their source; records land in the
customer their source record belongs to. A job is "Completed" only when nothing failed. Rollback runs in one
transaction, keeps records edited after the import, and reports "Partially rolled back" when anything was kept.
Re-running a CSV import matches existing rows instead of duplicating them. Guides:
[IT Glue](docs/importing-from-it-glue.md), [Hudu](docs/importing-from-hudu.md).

### PSA and ticketing

**Native** (on for new installs, can be switched off with `psa_enabled`)

| Capability | Status | Notes |
|---|---|---|
| Tickets, shared queues, SLAs with pause, time entries, expenses, My Work | Native | SLA calendars with working hours, time zones and holidays per customer, contract or priority |
| Service Intelligence: reply rules, response review, communication preferences, checklists with branches, closure requirements, visit sheets, quality reports | Native | No AI needed; see [docs/SERVICE_INTELLIGENCE.md](docs/SERVICE_INTELLIGENCE.md) |
| Email-to-ticket (IMAP, Microsoft 365) | Native | |
| Service catalog with guided portal requests and approvals | Native | |
| Problems, changes with CAB, workflow rules, rule-based routing (not AI) | Native | Chained rules refuse loops; per-rule and per-ticket hourly firing limits |
| Needs attention on the dashboard: breached and at-risk SLAs, held replies, approvals, escalations, customer replies, follow-ups | Native | Held replies and checklist approvals show only to people who can decide them |
| Projects, scheduling, resourcing | Native | |
| Dispatch console with drag-and-drop scheduling and suggested technicians | Native | Suggestions never assign anything |
| Customer portal | Native | Customers see only tickets you share with them, never internal notes |

**Through integrations:** sync of companies, contacts and tickets from ConnectWise PSA, Autotask, HaloPSA, Kaseya
BMS, Syncro, Freshservice, Zendesk and ITFlow, and from RangerMSP and Alga PSA (Partial, newly added). Projects,
agreements and field mapping are not synced. Process runs can post notes to ITFlow, ConnectWise PSA, Syncro, HaloPSA
and Autotask tickets.

**Planned:** alert routing, on-call and escalation (Phase 87).

**When a dedicated tool fits better:** if you need deep two-way PSA field
mapping.

### RMM

Clientst0r is **not an RMM**. It stores and shows RMM data and works with a paired RMM from tickets.

| Capability | Status | Notes |
|---|---|---|
| Device, alert and software sync | Integration | Atera, ConnectWise Automate, Datto RMM, NinjaOne, Tactical RMM, Rem0te; read-only and not yet confirmed against a live account: Syncro RMM, N-able N-central, N-able N-sight, Kaseya VSA 10, ConnectWise RMM, Pulseway, MeshCentral; polling |
| Device Workspace, ticket RMM panel, alert-to-ticket policy | Native | |
| Rem0te pairing (signed contract, Ed25519) and Rem0te alerts as tickets with a link back | Native | Tested with both real applications in CI. [Rem0te](https://github.com/agit8or1/rem0te) is a separate application |
| Diagnostics, remediation proposals and results from a ticket | Partial | Needs a Rem0te with contract revision 3; tested with both applications in CI, not on a live pairing |
| Running anything on a device | Not offered | Endpoint actions are approved and run in the RMM, never in Clientst0r or by AI |

**When a dedicated tool fits better:** always for endpoint management itself. Patching, scripting, remote control
and monitoring agents belong in the RMM.

### Password managers

| Capability | Status | Notes |
|---|---|---|
| Per-customer encrypted vault (AES-256-GCM), 15 entry types, folders, TOTP codes | Native | |
| Audited reveals, access rules, reveal approval, break-glass, expiry warnings | Native | |
| Vault visibility for technicians per customer | Native | |
| Breach checks (Have I Been Pwned, k-anonymity) | Native | Blocking breached passwords only by environment variable |
| Customer portal visibility per entry | Native | |
| Personal vault | Native | Standard notes use the server master key; optional high-security notes are encrypted in the browser with your own key |
| Browser extension | Partial | Separate component; unsigned, developer mode only |

**Through importers:** Bitwarden / Vaultwarden JSON.

**When a dedicated tool fits better:** for end-to-end encryption of every entry, a signed browser extension with
offline access, or password management for your customers' own staff.

### Monitoring and SIEM

| Capability | Status | Notes |
|---|---|---|
| Website, SSL and WAN monitors, status pages | Native | Checks at most every 5 minutes; no WHOIS |
| Backup monitoring | Native | Proxmox Backup Server (polled); restic, Borg, Kopia (push reports); Comet and Veeam verified only against mocked responses |
| Security alerts by generic JSON webhook | Partial | Microsoft Defender for Endpoint can be polled (not yet tried with a live tenant); the other vendor names are labels |
| SIEM webhook endpoints (CEF, JSON, Syslog format over HTTPS) | Native | No network syslog listener |
| Incidents, playbooks, auto-ticket rules, Security Overview | Native | |
| Events: one list of security, RMM, Rem0te, backup and monitor alerts, with coverage gaps | Native | Phase 82 remainder in progress |
| Wallboards and paired displays | Native | Presentation-mode boards: Phase 83 in progress |

**Planned:** a connector framework with vendor connectors (Phase 84), Operations Center and correlation (Phase 85),
SOAR Lite (Phase 86), posture scorecards (Phase 89).

**When a dedicated tool fits better:** for log collection, retention and search, network monitoring by SNMP, or
detection engineering. Clientst0r receives and organizes alerts; it does not collect logs.

### Billing

| Capability | Status | Notes |
|---|---|---|
| Contracts, recurring invoices, aging, late fees, approval gate | Native | |
| Quotes with e-signature, quote to invoice, quote to draft billing contract | Native | |
| Contract documents with e-signature, sample agreements | Native | Sample agreements are starting points, not legal advice |
| Time & Charges, prepaid-hour ledger, Ready for Billing queue, consolidated invoices | Native | |
| Price book and service plans | Native | |
| Labor rate cards | Partial | Managed in the Django admin |
| Profitability, Business Overview (MRR, ARR, margin, renewals), pricing advisor, licensing | Native | |
| Payments (Stripe, GoCardless) and sales tax (Avalara, TaxJar) | Partial | In the code; not yet verified against live or sandbox services |

**Through integrations:** QuickBooks Online and Xero (customer sync, invoices, payments, credit memos and
refunds; not verified against a real company). Clientst0r
is not an accounting package: it pushes invoices to one. Microsoft 365 and Pax8 license sync; Ingram Micro Xvantage,
Pax8 and TD Synnex catalog and pricing lookups (not verified against real distributor accounts).

**Planned:** customer command center portal (Phase 77), license management and revenue assurance (Phase 154).

**When a dedicated tool fits better:** for your general ledger and accounting, and for payment or tax processing
you need verified today.

### Identity and AI

| Capability | Status | Notes |
|---|---|---|
| TOTP 2FA required by default, LDAP / Active Directory | Native | |
| Azure AD / Entra ID SSO | Partial | Counts as 2FA only when Microsoft confirms MFA |
| OIDC sign-in | Native | Off by default; checked live with Keycloak, not with other providers |
| Passkeys | Partial | As the second factor; not yet tried with a real browser and authenticator |
| SAML | Not offered | |
| Per-customer permissions for passwords, documents, assets, files, monitors, integrations | Native | |
| Customer sentiment (OPTIONAL AI, off by default) | Native, not production-verified | Tone of customer messages on the ticket, in the list and in a report; staff only. Not yet run against a live AI provider |
| AI (OPTIONAL AI, off by default) | Native | Ticket AI and Service Intelligence: Anthropic, OpenAI, Ollama. Documentation AI also supports Moonshot and MiniMax. Credentials and tokens are redacted before anything is sent. External providers charge their own API fees |

---

## Getting started

```bash
git clone https://github.com/agit8or1/clientst0r.git
cd clientst0r
cp .env.example .env
# set SECRET_KEY, APP_MASTER_KEY, API_KEY_SECRET, DB_PASSWORD, DB_ROOT_PASSWORD
docker compose up -d
```

Or on Ubuntu / Debian: `bash install.sh` (creates `admin` with a random password, printed once). Full guides:
[README](README.md#installation), [INSTALL.md](INSTALL.md), [docs/docker.md](docs/docker.md).

## Learn more

- [Full feature list](FEATURES.md)
- [Screenshots](docs/screenshots.md)
- [Roadmap](docs/ROADMAP.md)
- [API documentation](docs/API_V2_GRAPHQL.md)
- [Security policy](SECURITY.md)
- [Changelog](CHANGELOG.md)
