<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/github/clientst0r-wordmark-dark.svg">
  <img src="docs/images/github/clientst0r-wordmark.svg" alt="Clientst0r" width="420">
</picture>

**Your clients. Your infrastructure. Your data. One platform.**

Self-hosted, open-source IT documentation, password vault, service desk and asset platform for MSPs.

[![License: MIT](https://img.shields.io/github/license/agit8or1/clientst0r?color=blue)](LICENSE) [![Latest release](https://img.shields.io/github/v/release/agit8or1/clientst0r?label=release)](https://github.com/agit8or1/clientst0r/releases) [![CodeQL](https://github.com/agit8or1/clientst0r/actions/workflows/codeql.yml/badge.svg)](https://github.com/agit8or1/clientst0r/actions/workflows/codeql.yml) [![Docker image](https://github.com/agit8or1/clientst0r/actions/workflows/docker-image.yml/badge.svg)](https://github.com/agit8or1/clientst0r/actions/workflows/docker-image.yml)

[Features](FEATURES.md) · [Screenshots](docs/screenshots.md) · [Quick start](#quick-start) · [Docs](#documentation) · [Roadmap](docs/ROADMAP.md) · [Comparison](COMPARISON.md)

[![Development status: development completion, testing and validation, and production readiness of the current feature scope, with phase counts and progress by area. Generated from docs/ROADMAP.md; click for the detailed roadmap.](docs/dev-status.svg)](docs/ROADMAP.md)

</div>

---

[![The Clientst0r dashboard in the Professional Dark theme with a client selected: the ten-section sidebar, the top bar with Go to (Ctrl K), Favorites, Recent and the customer switcher, quick actions, a KPI row of open, at-risk, overdue and unassigned tickets, pending approvals, work due today and RMM alerts, then the ticket queue, SLA overview, technician workload, upcoming tasks and system status](docs/images/github/client-dashboard-dark.png)](docs/screenshots.md)

<sub>Dashboard in the Professional Dark theme (the default). Click for the full screenshot gallery.</sub>

## Development status

<!-- generated:progress -->

| Indicator | Current scope | |
|---|---|---|
| **Development completion** | **100.0%** | 919 complete, 1 substantial, 0 partial, 0 early, 0 not started (credit 100/75/50/25/0) |
| **Testing & validation** | **99.7%** | 917 of 920 features with test evidence; 3 implemented features awaiting tests |
| **Production readiness** | **88.7%** | 816 of 920 features implemented, tested and without a known gap |

920 current features counted; 142 future and 3 withdrawn features are excluded (1065 in the inventory). Development completion, testing and readiness are separate measures, never combined. Method: [Development status](docs/DEVELOPMENT_STATUS.md).

| Area | Features | Development | Testing | Readiness |
|---|---:|---:|---:|---:|
| PSA | 148 | 100.0% | 98.0% | 87.2% |
| Ticketing | 105 | 99.8% | 100.0% | 91.4% |
| Billing | 99 | 100.0% | 100.0% | 77.8% |
| CRM | 17 | 100.0% | 100.0% | 58.8% |
| Documentation | 175 | 100.0% | 100.0% | 88.0% |
| Security | 183 | 100.0% | 100.0% | 96.7% |
| Integrations | 84 | 100.0% | 100.0% | 82.1% |
| Reporting | 37 | 100.0% | 100.0% | 100.0% |
| Usability | 77 | 100.0% | 100.0% | 90.9% |

<!-- /generated:progress -->

## Why Clientst0r?

- **Self-hosted.** It runs on your server, as a Docker Compose stack or a native install. There is no hosted tier and no usage telemetry; outbound calls are the GitHub update check and the integrations you configure.
- **One place for the daily work.** Documentation, the credential vault, tickets, contracts, assets, racks and network ports live in one application and link to each other. A ticket shows the client's contract, the asset it concerns, the runbook and the credentials the job needs.
- **Your data stays on your server.** Customer records, ticket history and secrets sit in your database, under your backup policy.
- **Open source.** MIT-licensed, with no paid tiers, seat limits or license activation.
- **Role-based access per customer.** Every record belongs to a customer organization. Customer users see only their own organization and only the tickets you share with them. Technician access to AI and RMM tools is assigned per customer.
- **Optional AI.** AI features are off by default and call nothing until an administrator turns them on and configures a provider. Local models (Ollama) are supported.

## Watch it work

[![Walkthrough animation: a technician starts from the dashboard, opens the sidebar and its icon-rail flyouts, finds a client with Ctrl+K, works from the client workspace and the queue into a ticket, documents a switch port on the panel artwork, traces its cable and reads the runbook behind the ticket](docs/images/github/walkthrough-poster.png)](docs/images/github/walkthrough.gif)

A 52-second excerpt of the walkthrough recorded on **v3.17.683** (the interface has gained pages since then).
Full video: [3¾-minute walkthrough (MP4)](https://github.com/agit8or1/clientst0r/releases/download/v3.17.683/clientst0r-walkthrough.mp4) ·
[84-second highlight](https://github.com/agit8or1/clientst0r/releases/download/v3.17.683/clientst0r-walkthrough-highlight.mp4) ·
[transcript](docs/media/walkthrough.txt) · [captions](docs/media/walkthrough.vtt).
Regenerate it, or the screenshots, with [`scripts/demo/`](scripts/demo/README.md).

## Visual tour

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/events-dark.png"><img src="docs/images/github/events-dark.png" alt="Events list in the Professional Dark theme: alerts from security vendors and SIEM, RMM, Rem0te, backups and website monitors in one table with severity, customer, source, status and last seen"></a>
<b>One list of events</b> · Dark<br>Security, RMM, Rem0te, backup and website-monitor alerts, side by side.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/wallboard-dark.png"><img src="docs/images/github/wallboard-dark.png" alt="A Service Desk wallboard in the Professional Dark theme with KPI tiles for open tickets, overdue tickets, monitors down and expiring certificates, a monitor status chart, tickets opened over 30 days and tickets by priority"></a>
<b>Wallboards</b> · Dark<br>Configurable boards of KPIs and charts for a shared screen.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/ticket-detail-light.png"><img src="docs/images/github/ticket-detail-light.png" alt="Ticket laid out as a conversation: customer messages on the left, technician replies on the right, an amber internal note marked staff only, beside the Cc list, the client's contract, the closeout checklist and the asset card"></a>
<b>Ticket workspace</b> · Light<br>The conversation beside the contract, SLA, asset and credentials.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/ticket-rmm-requests-dark.png"><img src="docs/images/github/ticket-rmm-requests-dark.png" alt="Requests to the RMM on a ticket: a handoff marked sent, a read-only disk space diagnostic with its result, and a fix referral approved in the RMM"></a>
<b>RMM requests on a ticket</b> · Dark<br>Handoffs and requests to a paired RMM; diagnostics and fixes with Rem0te are in development.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/vault-dark.png"><img src="docs/images/github/vault-dark.png" alt="Password vault in the Professional Dark theme listing credentials for one client with title, username and security status, every secret hidden"></a>
<b>Password vault</b> · Dark<br>AES-256-GCM at rest; every reveal checked and audited.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/technician-access-light.png"><img src="docs/images/github/technician-access-light.png" alt="Technician Access settings: assignments of L1, L2 and L3 presets to technicians per customer, protected changes waiting, an effective-access preview and the preset capability table"></a>
<b>Technician access per customer</b> · Light<br>L1/L2/L3 presets; widening access needs a second administrator.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/rack-elevation-dark.png"><img src="docs/images/github/rack-elevation-dark.png" alt="Rack elevation drawn from catalog artwork: firewall, core switch, patch panel, servers and NAS at their U positions"></a>
<b>Racks from real artwork</b> · Dark<br>Each device drawn across its U span; click through to its ports.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/hardware-trace-light.png"><img src="docs/images/github/hardware-trace-light.png" alt="Cable trace from a switch port through a patch panel, a permanent link and a wall jack to a workstation, marked as a complete documented path"></a>
<b>Trace the cable</b> · Light<br>Switch port to desk, through panel and wall jack.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/billing-ready-dark.png"><img src="docs/images/github/billing-ready-dark.png" alt="Billing Review in the Professional Dark theme with the Ready for Billing queue: tickets sent to billing with their time lines, account charges with one on hold, an adjustment, and buttons to create drafts or one consolidated draft"></a>
<b>Ready for Billing</b> · Dark<br>Review what each ticket would invoice, hold or exclude lines, then draft; nothing is sent.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/contract-awaiting-signature-light.png"><img src="docs/images/github/contract-awaiting-signature-light.png" alt="A 12-month contract sent for e-signature with status Viewed, its term and notice period, the signer, and how many times the customer opened the link"></a>
<b>E-signature before it takes effect</b> · Light<br>Sent, Viewed and Signed, with the customer's view count.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/business-overview-dark.png"><img src="docs/images/github/business-overview-dark.png" alt="Business Overview in the Professional Dark theme: filters for dates, customer, service line and location above cards for MRR and ARR, invoiced revenue, gross margin, customer profitability, growth and churn, and contract renewals, each with its data source and completeness"></a>
<b>Business Overview</b> · Dark<br>Revenue, margin and renewals, each card naming its source.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/api-access-light.png"><img src="docs/images/github/api-access-light.png" alt="API Access Control settings: global mode for the inbound API and webhooks, a trial window that undoes changes, per-address limits, and allow and deny rules by address range and scope"></a>
<b>API access control</b> · Light<br>Allow and deny rules for the API and webhooks, with a rollback window.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/portal-ticket-light.png"><img src="docs/images/github/portal-ticket-light.png" alt="Customer portal ticket: the shared conversation in the same layout, with no internal notes"></a>
<b>Customer portal</b> · Light<br>Customers see the shared conversation, never internal notes.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/command-palette-dark.png"><img src="docs/images/github/command-palette-dark.png" alt="Command palette open over the dashboard with grouped results for a client, its tickets, devices and documents"></a>
<b>Go to anything with Ctrl+K</b> · Dark<br>Pages, settings, clients, tickets, devices and documents.
</td>
</tr>
</table>

**[See all screenshots →](docs/screenshots.md)** — light and Professional Dark, plus the phone layout.

## Features at a glance

Full list with status, configuration and limitations: **[FEATURES.md](FEATURES.md)**.

- **Service desk (PSA):** tickets, queues, SLAs with pause, time and expenses, My Work, email-to-ticket, service catalog with guided portal requests, problems, changes, workflow rules, optional rule-based routing. Off until you turn on `psa_enabled`.
- **Service Intelligence:** reply rules with supervisor approval, customer communication preferences, ticket checklists with IF/THEN branches and versioned templates, onsite visit sheets that work offline on a phone, and closure requirements checked on every close, response review in the reply box, communication quality and knowledge-reuse reports — none of it needs AI; OPTIONAL AI suggested solutions, internal notes, response rewrites, proposed workflows and closure review, each off by default. See [docs/SERVICE_INTELLIGENCE.md](docs/SERVICE_INTELLIGENCE.md).
- **Clients:** one workspace per customer, parent/child organizations, locations, an onboarding wizard, a customer operations page.
- **Customer 360:** the customer page as a full IT profile — business profile and contact roles, a versioned support policy whose critical instructions and checklists reach tickets, site sheets, infrastructure by location, a domain register with opt-in DNS / RDAP / certificate discovery, host names and hosting services, vendor accounts, cloud services and applications, phone systems, physical security (door access, cameras, alarms), security controls kept apart from verified compliance, backup coverage and DR plans, technology standards with quote warnings, lifecycle findings and a roadmap, budget lines, record verification feeding the health score, search within one customer and read-only REST endpoints. Staff only, no integration needed. See [docs/CUSTOMER_360.md](docs/CUSTOMER_360.md).
- **Documentation:** WYSIWYG or Markdown documents, templates, versions with compare and restore, review and approval, a global knowledge base shared with chosen customers, documentation readiness scores, draw.io diagrams, agreements.
- **Password vault:** encrypted entries, folders, access rules, reveal approval, break-glass, breach checks, per-entry portal visibility.
- **Assets and network:** assets with custom types and fields, a hardware catalog with panel artwork, ports, cables, racks, IPAM and VLANs, network config backups, network controller sync.
- **Monitoring and security:** website, SSL and WAN monitors, status pages, backup monitoring, security alerts from webhooks and SIEM endpoints, incidents, a shared event list.
- **RMM:** device, alert and software sync from six RMM products (Rem0te included), a device workspace, and alert-to-ticket with a paired RMM.
- **Business:** contracts with sample agreements and e-signature, quotes with e-signature, a ready-for-billing queue, consolidated invoices, prepaid hours, contract documents with signing, CRM, procurement, licensing, accounting push, profitability and Business Overview.
- **Reports:** profitability and SLA reports, custom dashboards, wallboards, scheduled reports, client health score, pricing advisor.
- **Administration:** a searchable settings center, roles with about a hundred permission switches, SSO, a REST API with scoped keys, outbound webhooks, a built-in scheduler, web updates.

## What's new

Since the last documentation refresh (v3.17.762), releases through **v3.17.841** added:

- **Dispatch console.** Service Desk → Dispatch Board shows technicians against Day, Work week, Week, Two weeks, Month or Agenda views, with appointments kept apart from due dates, drag-and-drop scheduling with undo, a ticket queue with exact counts, breaks between working windows, working hours in each technician's own time zone, and refreshes that redraw only what another dispatcher changed. Suggested technicians weigh skills, availability, workload, the customer's preferred technicians, SLA urgency and (with dispatch locations on) travel time; Service Desk Settings sets the points. Suggestions never assign anything. See [docs/TICKETS.md](docs/TICKETS.md#dispatch-board).
- **Setup and modules.** A Setup Assistant for new installs; every optional module can be switched off; RMM-only screens are hidden without an RMM; an application switcher appears only when another application is paired.
- **Quotes, invoices and contracts.** Invoice an accepted quote or turn it into a draft billing contract, a sign link for each quote recipient, invoice links that open without signing in, a bell notice when a customer opens a quote or invoice, invoice layouts with letterhead, signed amendments linked to an existing contract, and proration at contract end.
- **Notifications and the portal.** E-mail digests (hourly, daily or weekly) and a customer health summary in the portal (off by default).
- **Wallboard displays.** A board on a TV without anyone signing in, paired once, with credentials that can be replaced.
- **Monitoring and audit.** Coverage gaps, backfill and delivered-late alerts for monitoring sources and Rem0te alert feeds; an external audit copy over syslog-TLS or HTTPS; deleting audit entries takes a second administrator.
- **Interface.** Libraries and the Inter font bundled (no CDN), a System theme, readable button text in every colour theme, one page header, faster pages after an update, and Clientst0r Docs: searchable guides with annotated screenshots in the app.
- **Development status.** Feature-level progress (implementation, testing and production readiness) generated from the roadmap and shown at the top of this page; every push is reconciled against the roadmap.
- **Configuration reference.** [`.env.example`](.env.example) lists every environment variable the application reads, with its default.

Earlier, from v3.17.683 through v3.17.761:

- **Navigation.** Ten sidebar sections (Dashboard, My Work, Service Desk, Clients, Assets & Network, Business, Knowledge & Vault, Security & Monitoring, Reports, and Administration at the foot) that collapse to an icon rail with flyouts. **Ctrl+K** opens Go to; the sidebar has a **Jump to** filter; any page can be starred into **Favorites**, and **Recent** lists what you opened last.
- **AI (OPTIONAL AI).** Off by default, gated by `psa_ai_enabled` and a per-customer AI policy. Ticket AI uses model profiles for Anthropic, OpenAI or a local Ollama model; documentation AI also supports Moonshot and MiniMax. Secrets are redacted from the evidence sent, and vault data, attachments and internal notes are never sent. Ticket *Analyze* and *Compare models* run through a paired RMM; reply drafts, triage and suggested actions do not need one.
- **Rem0te.** Rem0te is a separate RMM application, not part of this repository. Clientst0r pairs with it over a signed contract (ticket-rmm-v1 revision 2: Ed25519 signatures, replay protection, the Rem0te tenant pinned by immutable IDs). Tested with both real applications in CI: pairing, Rem0te alerts becoming Clientst0r tickets with a link back, optional AI analysis of Rem0te-supplied evidence, containment, revoked access and tenant isolation. Read-only diagnostics, remediation proposals and results flowing back to the ticket are **in development**: the contract routes are agreed but not yet built on the Rem0te side. Approval of any endpoint action always happens in Rem0te, never in Clientst0r or by AI.
- **Technician security.** L1/L2/L3 technician access per customer with expiry and a "why can this technician" page, optional Superuser Approval by a second administrator, and vault visibility that shows a customer's entries only where a membership or global role grants it.
- **Wallboards.** Configurable boards under Reports → Wallboards, and a public token-protected scheduler wallboard.
- **Security alerts and events.** Generic JSON vendor webhooks and SIEM webhook endpoints (CEF, JSON, Syslog format over HTTPS), incidents, and a shared **Events** list that copies security, RMM, Rem0te, backup and website-monitor alerts into one place with ingestion health and retention per source and per customer.
- **API security.** API Access Control (IP/CIDR allow and deny rules for the API and webhooks), a rollback window that undoes risky changes, webhook signatures with timestamps and replay protection, API key expiry and rotation, mutual TLS per API key, and trusted proxies set in Settings.
- **Business tools.** Business Overview, backup monitoring (Proxmox Backup Server, restic, Borg, Kopia), client health scores, software licensing, the pricing advisor and the customer onboarding wizard. Payments (Stripe, GoCardless), sales tax (Avalara, TaxJar) and OIDC sign-in are in the code but not yet verified against live services; see [FEATURES.md](FEATURES.md).

- **Billing.** Time & Charges and Add Item on tickets, a prepaid-hour ledger, a **Ready for Billing** queue and consolidated invoices on Billing Review, and **Administration → General → Billing**. See [docs/BILLING.md](docs/BILLING.md).
- **Contracts.** Twelve sample agreements (starting points, not legal advice), terms and notice periods, e-signature required before a quote or a non-month-to-month contract takes effect, and Viewed tracking on quote, invoice and contract links.
- **Customer follow-up (off by default).** Follow-up emails to customers on waiting tickets, then confirm-or-close with the reason recorded.
- **Access groups and backups.** L1/L2/L3 Tech, Manager, Sales, Owner and other groups of staff with a role and customer scope ([docs](docs/ROLES_AND_ACCESS.md#access-groups)); encrypted **off-host backups** to SFTP or a mounted directory with weekly restore verification ([docs](docs/BACKUP_AND_RESTORE.md)).
- **System Updates.** Builds are named the same way everywhere, the channel is explained on the page, and one status shows while an update runs.
- **Faster pages.** Cached permission decisions, vendored front-end libraries (no outside hosts on first visit) and SQLite in WAL mode.
- **Connected Applications (early release, off by default).** Agit8or Connect with Quick Connect pairing, default-deny addresses, health, incidents and diagnostics. Not independently reviewed; see [docs/CONNECTED_APPLICATIONS.md](docs/CONNECTED_APPLICATIONS.md).

Release-by-release detail: [CHANGELOG.md](CHANGELOG.md).

## Coming soon

No dates. Status comes from the [roadmap](docs/ROADMAP.md); ideas and votes go to [GitHub discussion #161](https://github.com/agit8or1/clientst0r/discussions/161).

**Roadmap highlights** (all planned; priority P0 = essential, P4 = exploratory; details in the [roadmap](docs/ROADMAP.md) and the [Phases 96–100 specs](docs/plans/phases-96-100/README.md))

- **P0** — First-install setup wizard and guided tours (Phase 96): a Setup Assistant for new installs, readiness checks, and walkthroughs of the live interface by role.
- **P1** — Prospect IT assessment (Phase 97): record a prospect's IT environment during a meeting, with Quick and Detailed views of one answer set, and turn verified answers into draft records on conversion.
- **P1** — Service estimator and forecast accuracy (Phase 98): deterministic effort, cost and price estimates from the assessment, compared with actual results after onboarding. AI explanations are optional.
- **P2** — Phone system integration (Phase 99): caller popups, click-to-call and call-to-ticket from an existing PBX, starting with Asterisk and FreePBX.
- **P4** — Optional simple PBX appliance (Phase 100): exploratory; not built unless the phone integration is proven and there is demand.

**In development**

- Rem0te ticket actions: read-only diagnostics, remediation proposals approved in Rem0te, and results returned to the ticket (contract revision 3).
- Shared event and alert foundation (Phase 82, remainder): per-connection rate limits, which arrive with push connectors, and the correlation, automation and AI analysis switches. (Event permissions, the Security Analyst and Security Administrator roles, and per-source and per-customer retention shipped in v3.17.720.)

**Planned**

- Contracts, recurring billing and quote conversion (Phase 70): accepting a quote creates a contract or invoice.
- Customer command center portal (Phase 77): one customer dashboard for health, backups, contracts, licensing and billing, with self-service requests.
- NOC/SOC wallboards and secure display pairing (Phase 83): presentation mode, preset boards and paired read-only displays.
- Security connector framework and vendor integrations (Phase 84): a connector SDK, a TLS syslog collector, then vendor connectors in batches.
- Operations Center, alert triage and correlation (Phase 85).
- SOAR Lite (Phase 86): approval-driven security automation, read-only by default.
- Alert routing, on-call and escalation (Phase 87).
- Service dependency and impact mapping (Phase 88).
- Security posture scorecards and customer service reviews (Phase 89).
- AI Operations Analyst (Phase 90, OPTIONAL AI): alert and incident analysis with labelled provenance, no autonomous actions.

**Under consideration**

- Live wallboard updates over server-sent events (SSE)
- API concurrency limits with a shared cache
- Lead capture from an IMAP mailbox
- JSON and Excel report export

## How it compares

Clientst0r covers ground that is often split across several tool categories: IT documentation, PSA/ticketing, password management, asset and network documentation, basic monitoring, and billing. It is not a full RMM (device management runs in a paired RMM such as Rem0te), not a SIEM (it receives alerts, it does not collect logs), and not an accounting package (it pushes invoices to one). **[COMPARISON.md](COMPARISON.md)** goes category by category: what is native, what comes through integrations, what is planned, and where a dedicated tool fits better.

## Quick start

### Docker

Requires Docker Engine 24.0+ with Docker Compose v2.24+, about 2 GB of disk for the image and 1 GB for the database volume.

```bash
git clone https://github.com/agit8or1/clientst0r.git
cd clientst0r
cp .env.example .env
# edit .env and set at least:
#   SECRET_KEY, APP_MASTER_KEY, API_KEY_SECRET, DB_PASSWORD, DB_ROOT_PASSWORD
#   ALLOWED_HOSTS and BASE_URL for your hostname
# optional: DJANGO_SUPERUSER_USERNAME / _EMAIL / _PASSWORD to create the first admin
docker compose up -d
```

Compose refuses to start if a required secret is missing. `.env.example` ships placeholder values for `SECRET_KEY`, `API_KEY_SECRET` and the database passwords; replace every one of them. Keep a copy of `APP_MASTER_KEY` off the server: without it, vault data in a backup cannot be decrypted.

The app listens on port 8000. The `.env.example` defaults assume HTTPS (`SECURE_SSL_REDIRECT=True`, secure cookies), so put TLS in front: your own reverse proxy, or the bundled Nginx profile (`docker compose --profile proxy up -d`). Other profiles: `cache` (Redis) and `ai-gateway`. Full guide: **[docs/docker.md](docs/docker.md)**.

### Native install (Ubuntu or Debian)

Ubuntu 20.04+ / Debian 11+, 2 GB RAM (4 GB recommended), 10 GB free disk.

```bash
git clone https://github.com/agit8or1/clientst0r.git && cd clientst0r && bash install.sh
```

The installer sets up Python (3.11–3.13), MariaDB, Gunicorn on port 8000 and the systemd units, generates the encryption keys and runs migrations.

> [!WARNING]
> `install.sh` creates a superuser named **`admin`** with the password **`ChangeMe123!`**. Change it immediately at first login, and enrol 2FA (required by default).

`install.sh` does **not** install Nginx or TLS. Put your own reverse proxy in front of port 8000; a sample config is in `deploy/nginx-clientst0r.conf`. Full guide: **[INSTALL.md](INSTALL.md)**.

### First steps

1. Sign in, change the default password and enrol 2FA.
2. Create your first client under **Clients**.
3. Add technicians under **Administration → Users & Access → Access Management** and set their **User Type** to **Staff**. Everyone else is a customer user.
4. Turn on the service desk under **Administration → Modules → Feature Toggles** if it is off (every module is on for a new install; an upgrade keeps each one as it was).
5. For the customer portal, set its address and branding under **Administration → General → Customer Portal**.
6. Check **Administration → Automation → Task Scheduler**. Periodic jobs run from the built-in scheduler; no crontab is needed.

## Updating and backups

**Update from the web UI:** **Administration → System → System Updates** → *Check for Updates* → *Apply*. Superusers also see an **Update Available** pill when a newer release is published. Apply installs a reviewed, pinned commit, verifies the release tag signature, runs preflight checks and takes a verified backup before it changes anything. Rollback is not automatic: restoring a pre-upgrade backup is a command run on the server, shown on the Updates page. See [docs/UPGRADE_AND_RECOVERY.md](docs/UPGRADE_AND_RECOVERY.md) and [docs/AUTO_UPDATE.md](docs/AUTO_UPDATE.md).

CLI fallback (native installs; bypasses the verified pipeline):

```bash
git pull && python manage.py migrate && sudo systemctl restart clientst0r-gunicorn.service
```

Under Docker: `docker compose pull && docker compose up -d`.

Standalone backups:

```bash
python manage.py backup --output-dir /var/backups/clientst0r --encrypt --retention-days 30
```

Restore is command-line only (`python manage.py restore <file>`). Docker users: see [Backups](docs/docker.md#backups).

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        B[Web browser]
        P[Customer portal]
        M[Mobile app / PWA]
    end
    B & P & M --> APP["Clientst0r<br/>Django app on Gunicorn"]
    APP --> DB[("MariaDB / MySQL<br/>or SQLite")]
    S["Built-in scheduler<br/>(systemd timer or<br/>scheduler container)"] --> DB
    APP -- outbound APIs --> I["PSA, RMM, accounting,<br/>network controllers, M365"]
    APP <-- signed contract --> R["Rem0te<br/>(separate application)"]
```

One server per MSP; there is no clustered deployment. Redis is optional (cache only). MariaDB is the production database; SQLite is for local development.

## Supported versions and limitations

- Security fixes land on the current **3.17.x** line. See [SECURITY.md](SECURITY.md).
- **Single server by design.** One VM or container host per MSP.
- **Self-hosted only.** There is no public demo instance. Optional managed hosting and support are offered separately by [MSP Reboot](#msp-reboot).
- **The service desk is opt-in** (`psa_enabled` off by default).
- **AI is optional** (`psa_ai_enabled` off by default).
- **Some integrations are not verified against live services:** payments (Stripe, GoCardless), sales tax (Avalara, TaxJar), OIDC with real identity providers, office editors (ONLYOFFICE, Collabora, Microsoft 365 documents). Warranty lookups (Dell, HPE, Lenovo) are stubs; enter warranty dates by hand. Security vendor names in the connection list are labels: alerts arrive only through the generic JSON webhook or a SIEM webhook endpoint.

## How Clientst0r protects client data

Full walkthrough with evidence and known gaps: [docs/CLIENT_DATA_PROTECTION.md](docs/CLIENT_DATA_PROTECTION.md). Administrators can check each protection per customer under **Administration → Security → Security Features**.

- **Customers see the shared conversation, never your working notes.** Internal notes, time entries, expenses and the RMM's view stay with technicians; posting to technician-only URLs returns 403.
- **Revealing a credential is its own permission, and every reveal is recorded.** Optional per-entry approval and access rules (country, address range, time) apply first; reveals are rate-limited. The web vault, REST and mobile APIs and the browser extension use the same check.
- **Sign-in defaults:** TOTP 2FA required for everyone, Argon2 hashes, 12+ character passwords, lockout after 5 failures for 30 minutes, sign-out after 60 minutes idle or 8 hours.
- **Encryption:** vault passwords, TOTP seeds and stored integration credentials use AES-256-GCM with per-purpose keys; tokens are stored as HMAC-SHA256 hashes. Ticket text and attachments are not encrypted by the app.
- **Staff have broader access than customers, by design.** The vault is stricter: a technician sees a customer's entries only where a membership or global role grants "view vault". Ticket AI and RMM tools need an L1/L2/L3 assignment at each customer.
- **Ticket AI (OPTIONAL AI)** is off until a superuser enables it and sets each customer's AI policy. Nothing AI produces reaches a customer until a technician presses Send.
- **A paired RMM does the device work.** Pairing is a protected change a second administrator approves and is pinned to one RMM tenant. Any endpoint action is approved in the RMM, never in Clientst0r or by AI. Rem0te is the only known implementation of the pairing contract.

Known limitations (audit log deletable by superusers, with each deletion recorded; Azure AD sign-in skips local TOTP; mobile tokens last until revoked; CSP report-only by default): [docs/CLIENT_DATA_PROTECTION.md](docs/CLIENT_DATA_PROTECTION.md#limitations).

## Security

- TOTP 2FA, Argon2, brute-force lockout and session limits, set in **Administration → Security → Security Settings** (environment variables take precedence).
- AES-256-GCM for vault entries and every other stored secret; `manage.py rotate_encryption_key` and `manage.py check_secrets_storage`.
- Role permissions for passwords, documents, assets, files, monitors and integrations, enforced across the web UI, search, the APIs and the mobile app.
- Azure AD / Entra ID SSO, LDAP / Active Directory sign-in, and OIDC sign-in (not yet verified against a live provider).
- API Access Control, API key expiry and mutual TLS, signed webhooks with replay protection, application-level IP and GeoIP rules.
- Content-Security-Policy with per-request nonces, report-only by default (`CSP_REPORT_ONLY=False` to enforce).
- CodeQL and dependency scanning in CI.

**Found a vulnerability?** Report it privately through [GitHub Security Advisories](https://github.com/agit8or1/clientst0r/security/advisories/new), not a public issue. Policy: [SECURITY.md](SECURITY.md).

## Documentation

| Guide | What it covers |
|---|---|
| [Installation](INSTALL.md) | Native install, upgrade, troubleshooting |
| [Docker](docs/docker.md) | Compose layout, profiles, backups, upgrades |
| [Upgrades and recovery](docs/UPGRADE_AND_RECOVERY.md) | Update channels, verified backups, restore |
| [Features](FEATURES.md) | Every area with status, configuration and limitations |
| [Comparison](COMPARISON.md) | Coverage by tool category |
| [Screenshots](docs/screenshots.md) | Full visual tour |
| [Roadmap](docs/ROADMAP.md) | Shipped, in progress and planned phases |
| [Changelog](CHANGELOG.md) | Release history |
| [Integrations](docs/INTEGRATION_SETUP_GUIDE.md) | PSA, RMM, M365, accounting and distributors |
| [API access control](docs/API_ACCESS_CONTROL.md) | Address rules, webhook signatures, mutual TLS |
| [API](docs/API_V2_GRAPHQL.md) | REST and GraphQL endpoints |
| [Client data protection](docs/CLIENT_DATA_PROTECTION.md) | Who sees what, vault reveals, ticket AI, RMM pairing |
| [Billing and contracts](docs/BILLING.md) | Time & Charges, prepaid hours, Ready for Billing, consolidated invoices, contract e-signature |
| [Backups](docs/BACKUP_AND_RESTORE.md) | Off-host encrypted backups and restore verification |
| [Connected Applications](docs/CONNECTED_APPLICATIONS.md) | Agit8or Connect and Quick Connect (early release) |
| [Service Intelligence](docs/SERVICE_INTELLIGENCE.md) | Reply rules, response review, checklists and templates, visit sheets, closure requirements and review, reports, OPTIONAL AI suggestions |
| [Customer 360](docs/CUSTOMER_360.md) | The customer page as an IT profile: support policy, sites, domains, vendors, security, backup, standards, roadmap |
| [Technician access](docs/TECHNICIAN_ACCESS.md) | Per-customer L1/L2/L3 presets, protected changes |
| [Hardware inventory](docs/HARDWARE_INVENTORY.md) | Device catalog, panel artwork, ports, cables, racks |
| [Security policy](SECURITY.md) | Supported versions, reporting |
| [FAQ](docs/faq.md) · [More docs](docs/README.md) | Everything else |

## Contributing

Issues and pull requests are welcome.

- **Bugs:** [open a bug report](https://github.com/agit8or1/clientst0r/issues/new?template=bug_report.yml)
- **Ideas:** [open a feature request](https://github.com/agit8or1/clientst0r/issues/new?template=feature_request.yml) or join [discussion #161](https://github.com/agit8or1/clientst0r/discussions/161)
- **Code:** fork, branch, add a test in the relevant app's `tests.py`, run `python manage.py test <app>`, then open a PR. See [CONTRIBUTING.md](CONTRIBUTING.md).

Questions: [GitHub Issues](https://github.com/agit8or1/clientst0r/issues) or [Discussions](https://github.com/agit8or1/clientst0r/discussions).

## License

MIT — see [LICENSE](LICENSE). Every first-party feature works on a self-hosted install: no paid tiers, no seat or client limits, no license activation.

## MSP Reboot

Clientst0r is built by the people behind **[MSP Reboot](https://mspreboot.com)**, an MSP consulting practice working with owners on pricing, operations, margins and service delivery. **Optional managed hosting and commercial support** are offered separately for teams that would rather not run it themselves. None of that is required to use Clientst0r; paying for hosting or support buys time and infrastructure, not access to features.

---

<div align="center">

If Clientst0r saves you time, a ⭐ helps other MSPs find it.

<sub>Built by a small team and one German Shepherd. Luna supervises.</sub>

</div>
