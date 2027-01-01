<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/github/clientst0r-wordmark-dark.svg">
  <img src="docs/images/github/clientst0r-wordmark.svg" alt="ClientSt0r" width="420">
</picture>

# ClientSt0r — MSP Operations Platform

Manage service tickets, contracts, billing, assets, IT documentation and credentials in one
self-hosted, open-source platform. Customer 360 connects each client’s infrastructure and service history
with your professional services automation (PSA) workflows.

**Self-hosted · MIT licensed · Unlimited technicians and customers · No paid feature tiers**

[![License: MIT](https://img.shields.io/github/license/agit8or1/clientst0r?color=blue)](LICENSE) [![Latest release](https://img.shields.io/github/v/release/agit8or1/clientst0r?label=release)](https://github.com/agit8or1/clientst0r/releases) [![Build](https://github.com/agit8or1/clientst0r/actions/workflows/docker-image.yml/badge.svg?branch=main)](https://github.com/agit8or1/clientst0r/actions/workflows/docker-image.yml?query=branch%3Amain) [![Tests](https://github.com/agit8or1/clientst0r/actions/workflows/tests-mariadb.yml/badge.svg?branch=main)](https://github.com/agit8or1/clientst0r/actions/workflows/tests-mariadb.yml?query=branch%3Amain) [![Security scanning and dependency checks](https://github.com/agit8or1/clientst0r/actions/workflows/security.yml/badge.svg?branch=main)](https://github.com/agit8or1/clientst0r/actions/workflows/security.yml?query=branch%3Amain) [![CodeQL](https://github.com/agit8or1/clientst0r/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/agit8or1/clientst0r/actions/workflows/codeql.yml?query=branch%3Amain) [![Docker image](https://github.com/agit8or1/clientst0r/actions/workflows/docker-image.yml/badge.svg)](https://github.com/agit8or1/clientst0r/actions/workflows/docker-image.yml)

[Installation](#installation) · [Features](FEATURES.md) · [Screenshots](docs/screenshots.md) · [Walkthrough](#walkthroughs) · [Comparison](COMPARISON.md) · [Documentation](#documentation) · [Security](#security--code-quality) · [In development](#in-development) · [Roadmap](docs/ROADMAP.md) · [Releases](https://github.com/agit8or1/clientst0r/releases)

[![Development status: development completion, testing and validation, and production readiness of the current feature scope, with phase counts and progress by area. Generated from docs/ROADMAP.md; click for the detailed roadmap.](docs/dev-status.svg)](docs/ROADMAP.md)

<sub>Generated from the roadmap and the feature inventory on every release. Development, testing and readiness are measured separately. [Detailed breakdown](#development-status) · [Method](docs/DEVELOPMENT_STATUS.md)</sub>

</div>

[![The Clientst0r dashboard in the Professional Dark theme for the customer Northwind Logistics: the sidebar with Dashboard, My Work, Tickets, Customers, Assets, Projects, Schedule and Reports, then Business, Knowledge and Security; the top bar with the page title, Go to (Ctrl K), search, the customer switcher, Customise and New Ticket; a daily summary, five figures, a client locations map with a critical and an unmonitored site, Needs attention, client health, today's schedule and Connected services. All data is synthetic demo data.](docs/images/github/client-dashboard-dark.png)](docs/screenshots.md)

<p align="center"><sub>The operations dashboard in the Professional Dark theme, with synthetic demo data. Click for the full screenshot gallery.</sub></p>

## Security & Transparency

**One concrete protection:** showing a vault password needs its own permission at that customer, and the audit entry is
written before the password appears. If the entry can't be written, the password is not shown.
**Its most important limit:** the server holds the keys. Anyone with full control of the server can read what the
application can read. **What you set up:** keep a copy of the encryption key off the server, put HTTPS in front of the
application, and give each person only the role they need.

[Overview](docs/security/trust/OVERVIEW.md) ·
[Architecture](docs/VAULT_SECURITY.md) ·
[Who sees what](docs/security/trust/CUSTOMER_VISIBILITY.md) ·
[Outbound connections](docs/security/trust/OUTBOUND_CONNECTIONS.md) ·
[AI data flows](docs/security/trust/AI_DATA_FLOWS.md) ·
[Hardening checklist](docs/security/trust/HARDENING.md) ·
[Evidence and test results](docs/security/trust/EVIDENCE.md) ·
[Supported versions and advisories](docs/security/trust/SUPPORT_AND_ADVISORIES.md) ·
[Verify a release](docs/security/trust/VERIFY_A_RELEASE.md) ·
[Report a vulnerability privately](https://github.com/agit8or1/clientst0r/security/advisories/new) ·
[MSP Zero security page](https://mspzero.com/security)

There has been no independent audit or penetration test. The checks linked here are the project's own.

## In development

Being built and tested now. **Not in a release yet**, and there is no release date.

| | What it will do |
|---|---|
| **[License management and revenue assurance](docs/ROADMAP.md#phase-154)** | Compares what you bought, what is in use, what the contract says and what you invoiced, per customer. Finds unused licenses, billing differences and renewal deadlines. You decide every correction. |
| **[Microsoft 365 and Google Workspace administration](docs/ROADMAP.md#phase-155)** | Users, groups, mailboxes and access from the customer record, with a preview, an approval and a check of the result for every change. |
| **[Clientst0r Cloud Security Engine](docs/ROADMAP.md#phase-156)** | Compares tenant settings with published security baselines, on your own server, with findings, exceptions and reports. |

## What is Clientst0r?

Clientst0r is the system an MSP runs its service on: tickets, documentation, credentials, customer environments,
physical networks, contracts and invoices, all in one application on your own server. It is not just a ticketing
system, a documentation wiki, a password vault, an asset list or a PSA with integrations bolted on. Each of those
parts works from the same customer record. A ticket can show the customer's support policy, contract, affected
asset, runbook and the credentials the job needs, and the technician's access is checked per customer.

It is built by the team behind [MSP Reboot](#licensing-and-commercial-support), an MSP consulting practice, so that
a service business can own its operational platform outright: no per-technician licensing, paid feature tiers or
mandatory cloud subscription.

## What makes Clientst0r different

<table>
<tr>
<td width="50%" valign="top">

**[Service Intelligence](#service-intelligence-beyond-ticket-management)**<br>
Reply rules, communication preferences, IF/THEN troubleshooting checklists, closure requirements and quality
reporting. Most of it works without AI.

</td>
<td width="50%" valign="top">

**[Private technical assistance in every ticket](#private-technical-assistance-inside-every-ticket)**<br>
Optional AI notes written for technicians when a ticket arrives, changes or stalls. A technician reviews each
one, and customers never see them.

</td>
</tr>
<tr>
<td valign="top">

**[Customer 360](#customer-360-your-customers-complete-technology-environment)**<br>
Each customer's whole technology environment: policies, sites, domains, vendors, security, backup, standards,
lifecycle and budget.

</td>
<td valign="top">

**[Physical infrastructure](#physical-infrastructure-from-the-rack-to-the-workstation)**<br>
Device artwork from a hardware catalog, rack elevations, port documentation and cable traces from switch port
to desk.

</td>
</tr>
<tr>
<td valign="top">

**[Access governance](#control-access-without-compromising-productivity)**<br>
Per-customer L1/L2/L3 technician access with expiry, reveal approvals, break-glass and second-administrator
approval of protected changes.

</td>
<td valign="top">

**[AI on your terms](#ai-on-your-terms)**<br>
Off by default. Anthropic, OpenAI or a local Ollama model, with customer exclusions, redaction, limits and
audit.

</td>
</tr>
<tr>
<td valign="top">

**[Service desk and business operations](#unified-service-desk-and-business-operations)**<br>
Dispatch, SLAs, projects, portal, quotes, contracts with e-signature, billing review, profitability and MRR.

</td>
<td valign="top">

**[Ownership](#your-infrastructure-your-data-your-software)**<br>
MIT licensed and self-hosted, with your data in your database. No license keys or seat counts, and no usage statistics
sent to the project.

</td>
</tr>
</table>

## Service Intelligence: beyond ticket management

Clientst0r doesn't just help technicians manage tickets. It helps them troubleshoot effectively, communicate
professionally, follow established procedures and deliver consistent service. Service Intelligence has six parts.
**Only the parts marked OPTIONAL AI use a model**; the rest is rule-based and works with AI switched off.

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/si-response-review-light.png"><img src="docs/images/github/si-response-review-light.png" alt="The reply composer on a Northwind Logistics ticket after Check reply: the customer's and contact's communication preferences (technical, short, step by step) above the editor, and findings for a draft that asks for a password, uses the acronyms ASAP and SSID without explanation and has no next step"></a>
<b>Communication Intelligence</b><br>Every reply is checked against the customer's rules and preferences before it is sent.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/si-process-flow-dark.png"><img src="docs/images/github/si-process-flow-dark.png" alt="Process-flow view of a ticket checklist in the Professional Dark theme: completed steps, a pass/fail decision on pinging the device, the branch that was taken highlighted and the untaken branch greyed out"></a>
<b>Workflow Intelligence</b><br>Checklists with IF/THEN branches, evidence and approvals, drawn as a process flow.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/images/github/si-closure-light.png"><img src="docs/images/github/si-closure-light.png" alt="Closure readiness for a ticket: the closure requirements that apply, each with met or not met, and the close button held until they are satisfied"></a>
<b>Quality Intelligence</b><br>Tickets can't close until the evidence your process requires is there.
</td>
<td valign="top">
<a href="docs/images/github/si-quality-report-dark.png"><img src="docs/images/github/si-quality-report-dark.png" alt="Communication quality report in the Professional Dark theme: replies checked, findings by type, held and approved replies, and rows per technician and per customer"></a>
<b>Service Insights</b><br>Communication quality, recurring concerns and coaching opportunities, per technician and customer.
</td>
</tr>
</table>

<details>
<summary><b>Everything in Service Intelligence</b> (six capability areas)</summary>

**Resolution Intelligence** (OPTIONAL AI)
- Private troubleshooting recommendations and automatically generated private technician notes (see the
  [next section](#private-technical-assistance-inside-every-ticket)), or on-demand assistance.
- Likely and alternative root causes, a recommended diagnostic sequence and suggested **read-only** commands
  (shown as text, never run).
- Missing information and questions for the customer, references to earlier tickets and knowledge base articles,
  required permissions and risks, escalation advice, rollback and verification steps.
- Every claim is labelled **Fact** (stated in the ticket, cited), **Assumption** or **Hypothesis**.

**Communication Intelligence**
- Reply rules for the installation, a customer or a contact: wording to avoid, unexplained acronyms, missing next
  steps, requests for passwords or codes, secrets pasted into a reply, reply length.
- Customer and contact communication preferences (technical level, length, format) shown beside the editor.
- A response review in the reply box with findings before sending; an optional AI review, quality score and rewrite
  (OPTIONAL AI).
- Configurable enforcement per rule, from informational and warn through require acknowledgment and require
  correction to holding the reply for supervisor approval. Superuser exceptions need a reason and are audited.

**Workflow Intelligence**
- Ticket checklists with dependencies, required evidence, required approvals, customer acknowledgment, procedure
  references and rollback instructions.
- IF/THEN branches with a process-flow view; versioned checklist templates recommended by ticket type, queue and
  priority.
- Proposed workflows and process flows generated from the ticket (OPTIONAL AI), added only through review.

**Quality Intelligence**
- Ten closure requirements to choose from, installation-wide or per customer, queue, category or priority:
  checklist steps done, root cause and resolution documented, evidence attached, customer notified or confirmed,
  supervisor approval, documentation updated, post-resolution test, time logged.
- Premature closes are refused, overrides need a reason and are audited, and automatic closes are checked against
  the same requirements.
- Optional AI closure review (OPTIONAL AI).

**Field Service Intelligence**
- Onsite appointment preparation from the customer's site details, contacts and checklist.
- A phone-friendly visit sheet with pre-visit, onsite and post-visit steps that keeps working offline and syncs when
  the connection returns. Photos are not yet queued offline.

**Service Insights**
- Communication quality reporting, customer-specific trends and recurring concerns, coaching opportunities per
  technician.
- Knowledge reuse and template success rates, recurring-issue identification.
- Optional AI management summaries and knowledge base article ideas (OPTIONAL AI).

</details>

Guide: **[docs/SERVICE_INTELLIGENCE.md](docs/SERVICE_INTELLIGENCE.md)**.

## Private technical assistance inside every ticket

When an administrator turns it on, Clientst0r can prepare a **private, AI-generated internal note** for the
assigned technician without anyone asking for it:

- when a ticket is created,
- when the customer adds new information,
- when a ticket is escalated,
- when a ticket is still open after a configured number of hours,
- and on demand, when a technician presses *Generate*.

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/si-ai-note-dark.png"><img src="docs/images/github/si-ai-note-dark.png" alt="AI internal note awaiting review in the Service Intelligence panel of a ticket where internet works but shared drives do not open, in the Professional Dark theme. Labelled AI-generated, unverified, written when the ticket was created, by Demo fixture (no model called): findings marked Fact and Assumption, a suspected DNS cause marked Hypothesis, proposed resolution, next steps, impact, risks, rollback and verification, with Accept as internal note and Dismiss buttons. The AI text is a demo fixture."></a>
<b>1. A note waits for review</b><br>Labelled <i>AI-generated · unverified</i>, visible only to authorized staff.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/si-suggestions-light.png"><img src="docs/images/github/si-suggestions-light.png" alt="Suggested solutions for the same ticket: likely causes (DNS from DHCP, several users affected) and alternative causes (Kerberos time skew, SMB service down) with likelihood and basis, a diagnostic sequence with read-only commands such as ipconfig /all and nslookup, questions for the customer, missing information, escalation to the network team and a reference to an earlier resolved ticket. The AI text is a demo fixture."></a>
<b>2. Troubleshooting on demand</b><br>Causes, read-only checks, questions and a matching past ticket.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/images/github/si-ai-note-accepted-light.png"><img src="docs/images/github/si-ai-note-accepted-light.png" alt="A ticket conversation with an accepted AI note shown as an internal, staff-only note headed AI-generated, reviewed by Jordan Reyes, next to the technician's public reply to the customer. The AI text is a demo fixture."></a>
<b>3. Accepted notes become internal notes</b><br>Labelled as AI-generated and reviewed by the technician who accepted them.
</td>
<td valign="top">
<a href="docs/images/github/si-portal-unaffected-light.png"><img src="docs/images/github/si-portal-unaffected-light.png" alt="The same ticket in the customer portal: the customer's request and the technician's public reply, with no internal or AI-generated notes"></a>
<b>4. The customer sees only the conversation</b><br>The same ticket in the portal: no internal or AI notes.
</td>
</tr>
</table>

<sub>The AI text in these screenshots is a **demo fixture**, not live model output. The demo instance runs
Clientst0r's real pipeline (trigger, redaction, validation, storage, review) with the provider call replaced by a
fixed answer, and the output names itself "Demo fixture (no model called)". See
[`scripts/demo/seed_ai_fixture.py`](scripts/demo/seed_ai_fixture.py).</sub>

**How it behaves**, from the implementation ([details](docs/SERVICE_INTELLIGENCE.md#resolution-intelligence-optional-ai)):

- **Off by default.** It needs AI enabled for the installation, the *Automatic internal notes* switch, at least one
  trigger chosen under *When automatic internal notes are written*, and a customer AI policy that shares ticket text.
- **Suggestions wait for review.** A generated note stays *AI-generated · unverified* in the technician panel until
  someone presses **Accept as internal note** or **Dismiss**. Accepted notes become internal ticket notes labelled
  *AI-generated — reviewed by* that technician. Customers do not see either.
- **The assigned technician's permissions bound the context.** Automatic notes run with the assigned technician's
  Ticket AI access. **Unassigned tickets get no automatic note.** A ticket with a note awaiting review, or with
  nothing new since the last note, is skipped. A minimum gap between notes and a per-run cap apply.
- **Customer exclusions and sharing rules apply.** Excluded customers are never sent to a provider, and only what
  the technician may see is used, never another customer's data.
- **Redaction first.** Text that looks like a password, token or key is replaced before it reaches a provider. This is
  pattern matching and can miss one written in ordinary words. Ticket content is treated as untrusted data.
- **Limits and retention are configurable.** Requests per user per hour, per installation per day, tokens per month,
  and how long unreviewed outputs are kept (90 days by default). Every generation, acceptance and dismissal is
  audited.
- **AI advises; it does not act.** It cannot run commands, contact the customer or send a reply. Suggested commands
  are read-only text.

<p align="center">
<a href="https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-ai-assist.mp4"><img src="docs/images/demos/ai-assist-poster.png" alt="Video poster: a ticket with a private AI internal note awaiting review in the Service Intelligence panel. Play the 28-second demonstration: the automatic note waiting for the assigned technician, suggested solutions on request, an accepted note in the conversation, the customer portal without it, and the AI switches. The AI text is a demo fixture." width="720"></a><br>
<sub>Video (28 s, MP4, no audio): automatic note → suggested solutions → accepted note → the customer's view → the AI switches. The AI text is a demo fixture.</sub>
</p>

> [!NOTE]
> Automatic notes have automated tests (`service_intelligence/tests/test_resolution.py`) but have **not yet been
> checked against a live AI provider**, so the feature inventory does not count them as production ready.

## Customer 360: your customer's complete technology environment

A customer record in Clientst0r is the customer's whole IT profile, not a CRM card. Technicians can understand a
customer from one page instead of five disconnected tools, and the parts that matter during a ticket reach the
ticket: a versioned **support policy** with critical instructions and required checklists, authorized requesters,
and the site sheet for an onsite visit.

[![Customer 360 for Northwind Logistics in the Professional Dark theme: the profile tab with business details, contact roles and responsibilities, the record verification status and the tabs for support policy, locations and infrastructure, domains and DNS, vendors, cloud and applications, phone systems, security, backup and DR, physical security, standards, lifecycle and roadmap. All data is synthetic.](docs/images/github/c360-profile-dark.png)](docs/CUSTOMER_360.md)

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/c360-domains-light.png"><img src="docs/images/github/c360-domains-light.png" alt="Customer 360 Domains and DNS tab: a domain with its registrar and expiry, DNS records and a TLS certificate found by opt-in discovery, each observation with its source and date"></a>
<b>Domains, DNS and certificates</b><br>Registrar, expiry and opt-in DNS, RDAP and certificate discovery.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/c360-backup-light.png"><img src="docs/images/github/c360-backup-light.png" alt="Customer 360 Backup and DR tab: backup coverage per system, a disaster recovery plan with recovery objectives and the last restore test"></a>
<b>Backup coverage and DR</b><br>What is protected, the recovery plan, and when restores were last tested.
</td>
</tr>
</table>

<details>
<summary><b>Everything in Customer 360</b></summary>

- Business profile, contact roles and responsibilities, authorized requesters.
- Customer-specific support policies (versioned), critical instructions and technical procedures that reach tickets.
- Locations and infrastructure by site, network closets, site sheets for onsite visits.
- Domains and registrars, DNS and certificate discovery (opt-in), host names, websites and hosting services.
- Cloud services and applications, vendor relationships and accounts, telephone systems.
- Physical access control, surveillance and alarm systems.
- Security controls, kept apart from verified compliance; backup coverage and disaster recovery plans.
- Technology standards (with warnings on quotes and requisitions that break them), equipment lifecycle findings,
  technology roadmaps and budget lines.
- Customer health scores, record verification with review dates, search within one customer, change history and
  read-only REST endpoints.

</details>

Guide: **[docs/CUSTOMER_360.md](docs/CUSTOMER_360.md)** · Video:
[Customer 360 tour](https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-customer-360.mp4) (MP4).

## Threat & Exposure: customer risk you can explain

Threat & Exposure turns what Clientst0r already knows about a customer into a **0-100 risk score that shows its
working**. A deterministic, versioned scoring engine weighs controls across identity, email, endpoints, backup,
external exposure and more; every number has a "Why this score?" that names the safeguards, findings and critical
conditions behind it. Unknown is never treated as secure, stale integration data is never shown as healthy, and
accepting a risk is a recorded business decision that never hides the technical score.

[![The Threat & Exposure MSP dashboard: customers by risk band, the riskiest customers, critical conditions, freshness of the evidence and recent changes. All data is synthetic.](docs/images/guides/guide-tea-dashboard.png)](docs/THREAT_EXPOSURE.md)

<details>
<summary><b>Everything in Threat & Exposure</b></summary>

- An assessment wizard and industry templates as starting points (never compliance claims), with pre-fill from RMM,
  device management, monitoring, backup and documentation records and provenance on every answer.
- External exposure inventory with per-service scores, safeguards and the host protection ladder of the servers
  behind each service.
- Findings with deduplication, tickets, projects and quotes; risk acceptance with expiry, a second approver and
  optional customer acknowledgement in the portal.
- Snapshots and history, threat scenarios and a what-if remediation planner that re-runs the engine, orders work by
  risk reduction per hour and respects dependencies between remediations.
- Threat intelligence from free sources (CISA KEV, NVD, EPSS, CSAF vendor advisories, OSV and more, all optional)
  correlated with each customer's own inventory, including SSVC decision points and CWE weaknesses.
  Matching runs locally: no customer inventory is sent to an intelligence source, unknown is never shown as "not
  affected", and a stale source never reads as safe. Inventory comes from documentation, RMM integrations,
  device management, imports, scanner exports and connectors (REST, RSS / Atom, webhooks, an ingestion API).
- Customer-facing and technical reports, an MSP-wide dashboard and a portal summary behind its own switch.
- Optional AI drafting and score adjustment (**OPTIONAL AI**, off unless AI is enabled), bounded and always shown
  next to the engine score.

</details>

Guide: **[docs/THREAT_EXPOSURE.md](docs/THREAT_EXPOSURE.md)**; threat intelligence setup:
[administrator](docs/threat_intel/ADMIN_GUIDE.md), [integrations](docs/threat_intel/INTEGRATION_SETUP.md) and
[ingestion API](docs/threat_intel/INGESTION_API.md). The module is off by default; turn it on in Settings when
you are ready.

## Cryptographic Security (beta): know what your customers encrypt with, and what has to change

**This module is a beta.** Test it with one customer first, and check its results before you act on them.

Old encryption is being phased out, and the move to post-quantum cryptography has published dates. Cryptographic Security
shows **where cryptography is used at each customer, whether it meets the policy you chose, and what to replace first**.
It works from records you authorize. It scans nothing, attacks nothing and stores no keys or passwords. Unknown is always
shown as unknown, and "the vendor supports it" is never counted as "it is in use".

[![The Cryptographic Security dashboard: totals, findings by class, policy dates, algorithms, a trend and the customers side by side. All data is synthetic.](docs/images/guides/guide-crypto-dashboard.png)](docs/CRYPTOGRAPHIC_SECURITY.md)

<details>
<summary><b>Everything in Cryptographic Security</b></summary>

- An inventory of algorithms, protocols and certificates per customer, from files, a cryptographic bill of materials
  (CycloneDX) and records Clientst0r already has. Nothing is taken in without an approved, time-limited
  authorization that names the customer, the source and the assets.
- Policies from NIST, the BSI, the NCSC and a joint US statement, each with its source and version, or your own. A
  government date is never shown as a law that applies to everyone.
- Findings with one cause each, the reason behind every result, exceptions with an end date and a second approver, and
  tickets, projects and quotes. Closing a ticket never closes a finding: only new evidence does.
- Post-quantum readiness with separate figures for *can do it*, *switched on* and *seen in use*, and what vendors say.
- A migration planner that puts seven approaches side by side with hours, costs, missed dates and what is still unknown.
- 129 ready-made reports and a report builder, as PDF, Excel, CSV, JSON and CBOM, on a schedule if you like. Customers see
  only what you publish for them.
- Dashboards across customers, history, alerts, an API to read results and hand in records, and an emergency stop.
- Optional explanations and drafts written with AI (**OPTIONAL AI**, off by default). AI decides nothing.

</details>

Guide: **[docs/CRYPTOGRAPHIC_SECURITY.md](docs/CRYPTOGRAPHIC_SECURITY.md)**. The module is a beta. It is off by default and
is switched on for each customer separately.

## Physical infrastructure: from the rack to the workstation

Clientst0r draws each customer's physical network from a **hardware catalog with real device artwork**: front and
rear faces, the ports where they actually sit, modules in their bays. Racks are drawn from the same artwork. Every
port can be documented and every cable traced, so the technician on site knows which jack, which panel port and
which switch port before opening the closet.

[![Rack elevation in the Professional Dark theme drawn from catalog artwork: a FortiGate firewall, an HPE Aruba core switch, a 2U Panduit patch panel, Dell PowerEdge servers and a Synology NAS, each across its real unit span and named beside the rack](docs/images/github/rack-elevation-dark.png)](docs/HARDWARE_INVENTORY.md)

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/hardware-device-light.png"><img src="docs/images/github/hardware-device-light.png" alt="A Dell PowerConnect 3448P switch drawn from its catalog layout, front and rear, with the VLAN overlay colouring each port by its VLAN"></a>
<b>Device-specific artwork, front and rear</b><br>Every port documented on the device it belongs to, with VLAN overlays.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/hardware-trace-light.png"><img src="docs/images/github/hardware-trace-light.png" alt="Cable trace from switch port 12 through a patch panel, a permanent link and wall jack Office 104 A to workstation XYZ-WS-104, marked as a complete documented path"></a>
<b>End-to-end cable trace</b><br>Switch port, patch panel, permanent link, wall jack, workstation.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/images/github/hardware-port-editor-dark.png"><img src="docs/images/github/hardware-port-editor-dark.png" alt="Switch page with the port editor open for one port: description, mode, VLANs, PoE and the cable to the patch panel, with the port highlighted on the artwork"></a>
<b>Port documentation</b><br>Click a port on the artwork to set its VLANs, PoE and cable.
</td>
<td valign="top">
<a href="docs/images/github/hardware-panel-device-dark.png"><img src="docs/images/github/hardware-panel-device-dark.png" alt="A 48-port patch panel, front and rear, with the connected overlay showing which ports are cabled on each face"></a>
<b>Patch panels, front and rear</b><br>Which ports are patched at the front and which have permanent links behind.
</td>
</tr>
</table>

Also part of it: network closets and location-specific infrastructure, wall jack mapping, IPAM and VLANs, network
configuration backups over SSH with change tracking, and QR equipment labels. It documents; it does not poll or
configure devices. Guide: **[docs/HARDWARE_INVENTORY.md](docs/HARDWARE_INVENTORY.md)** · Video:
[rack, port and cable trace](https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-rack-cable.mp4) (MP4).

## Control access without compromising productivity

Most records belong to a customer; global articles and settings do not. A technician can be authorized for different
things at different customers: L1 at one, L2 at another, nothing at a third. Staff reach only the customers their grants
cover, and superusers reach all of them. Ticket AI and RMM tools also need a technician access assignment at each
customer. The credential vault follows its own role permissions.

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/technician-access-light.png"><img src="docs/images/github/technician-access-light.png" alt="Technician Access settings: L1, L2 and L3 presets assigned to technicians per customer, protected changes waiting for a second administrator, an effective-access preview and the preset capability table"></a>
<b>Technician access per customer</b><br>L1/L2/L3 presets with expiry and a "why can this technician…" explanation.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/vault-dark.png"><img src="docs/images/github/vault-dark.png" alt="Password vault in the Professional Dark theme listing credentials for one customer with title, username and security status, every secret hidden"></a>
<b>Encrypted credential vault</b><br>AES-256-GCM at rest; every reveal permission-checked and audited.
</td>
</tr>
</table>

- **Credentials:** AES-256-GCM encryption at rest; optional envelope encryption with per-customer keys, once you set up
  a root key; reveal as its own permission, optional per-entry reveal approval by a second person and access rules (country, address
  range, time), optional hardware-key step-up, break-glass access, every reveal audited before the secret is shown,
  in an audit log that is sealed into a tamper-evident chain, and an optional high-security mode that encrypts entries in the browser
  ([vault security](docs/VAULT_SECURITY.md), [recovery](docs/vault_security/RECOVERY.md)).
- **Sign-in:** two-factor sign-in (authenticator app or passkey) required by default, Argon2 password hashes, lockout
  and session limits; LDAP / Active Directory and Entra ID sign-in.
- **Governance:** technician access that expires, effective-access explanations, optional **Superuser Approval** and
  protected changes that a second administrator must approve. Deleting audit entries in the application always needs a
  second administrator.
- **Network and API:** application-level IP and GeoIP rules, API Access Control (allow and deny rules for the API
  and webhooks), scoped API keys with expiry, rotation and optional mutual TLS, signed webhooks with timestamps and
  replay protection.
- **Audit and integration:** an external copy of the audit log over syslog-TLS or HTTPS; RMM pairing signed with
  Ed25519 and pinned to one RMM tenant; AI access granted per technician per customer.

Clientst0r is not independently security-certified and makes no compliance claim. Known limitations are listed in
[docs/CLIENT_DATA_PROTECTION.md](docs/CLIENT_DATA_PROTECTION.md#limitations). Guides:
[Technician access](docs/TECHNICIAN_ACCESS.md) · [Password vault](docs/PASSWORD_VAULT.md) ·
[Security settings](docs/SECURITY_SETTINGS.md) · [API access control](docs/API_ACCESS_CONTROL.md).

## AI on your terms

Every AI feature in Clientst0r is **OPTIONAL AI**: off by default, switched on per feature, and never required for
the core product.

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/si-settings-light.png"><img src="docs/images/github/si-settings-light.png" alt="Service Intelligence settings: the six capabilities, the AI assistance switches one per AI part, limits for requests per user per hour, per day and tokens per month, the retention period and the list of customers excluded from AI"></a>
<b>One switch per AI feature</b><br>Limits, retention and customer exclusions in one place.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/ticket-ai-models-dark.png"><img src="docs/images/github/ticket-ai-models-dark.png" alt="AI model profiles in the Professional Dark theme: provider, model and key owner for each profile, with write-only sealed keys and per-customer AI policies"></a>
<b>Your providers, your keys</b><br>Model profiles and a policy per customer.
</td>
</tr>
</table>

- **Providers:** Ticket AI and Service Intelligence use Anthropic Claude, OpenAI or a local **Ollama** model.
  Documentation AI also supports Moonshot and MiniMax. External providers charge their own API fees.
- **Control:** one master switch, off at first, and separate switches for ticket AI and Service Intelligence. Customers
  can be excluded entirely, each customer's AI policy sets what ticket AI may share, and technicians need AI access at
  that customer.
- **Privacy:** text that looks like a credential or token is redacted by pattern (best effort), and vault entries are
  never read for a request. With a cloud provider configured, the text you allow **does leave your server** for that
  provider. With Ollama it goes to the address you enter, usually on your own network. What each feature sends:
  [AI data flows](docs/security/trust/AI_DATA_FLOWS.md).
- **Oversight:** AI use is recorded and has configurable request and token limits; ticket AI also has budgets. A person reviews an output
  before it becomes a note or a reply; the optional sentiment label is set without a review.
- **No autonomy:** AI cannot run commands, approve endpoint actions or send anything to a customer.

Guides: [AI, automation and communications](docs/AI_AUTOMATION_AND_COMMUNICATIONS.md) ·
[AI troubleshooting](docs/AI_TROUBLESHOOT.md).

## Unified service desk and business operations

The service desk is on for new installs and can be switched off (`psa_enabled`). Tickets, scheduling, projects, the portal, contracts and
invoices share one customer record, so billing review starts from the work that was done.

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/ticket-conversation-dark.png"><img src="docs/images/github/ticket-conversation-dark.png" alt="A ticket laid out as a conversation in the Professional Dark theme: the customer's e-mailed request and replies, an amber staff-only internal note, and a reply that carried a temporary password through a secure message"></a>
<b>Ticket workspace</b><br>The conversation beside the contract, SLA, asset and credentials.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/dispatch-board-dark.png"><img src="docs/images/github/dispatch-board-dark.png" alt="Dispatch board in the Professional Dark theme: a week of scheduled work per technician, with a banner flagging tickets close to breaching their SLA"></a>
<b>Dispatch console</b><br>Drag-and-drop scheduling with suggested technicians; suggestions never assign.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/images/github/billing-ready-dark.png"><img src="docs/images/github/billing-ready-dark.png" alt="Billing Review in the Professional Dark theme with the Ready for Billing queue: tickets with their time lines, account charges with one on hold, an adjustment, and buttons to create drafts or one consolidated draft"></a>
<b>Billing review</b><br>See what each ticket would invoice, hold or exclude lines, then draft.
</td>
<td valign="top">
<a href="docs/images/github/business-overview-dark.png"><img src="docs/images/github/business-overview-dark.png" alt="Business Overview in the Professional Dark theme: MRR and ARR, invoiced revenue, gross margin, customer profitability, growth and churn and contract renewals, each card naming its data source and completeness"></a>
<b>Business Overview</b><br>MRR, ARR, margin and renewals, each figure naming its source.
</td>
</tr>
<tr>
<td valign="top">
<a href="docs/images/github/contract-awaiting-signature-light.png"><img src="docs/images/github/contract-awaiting-signature-light.png" alt="A 12-month contract sent for e-signature with status Viewed, its term and notice period, the signer and how many times the customer opened the link"></a>
<b>Contracts with e-signature</b><br>Sent, Viewed and Signed before a contract takes effect.
</td>
<td valign="top">
<a href="docs/images/github/portal-ticket-light.png"><img src="docs/images/github/portal-ticket-light.png" alt="Customer portal ticket: the shared conversation in the same layout, with no internal notes"></a>
<b>Customer portal</b><br>Requests, approvals and shared conversations, never internal notes.
</td>
</tr>
</table>

| Service desk | Business |
|---|---|
| Tickets, queues and SLAs with pause; email-to-ticket | CRM pipeline, quotes with e-signature |
| My Work, dispatch console, technician scheduling and suggested technicians | Contracts, sample agreements and contract e-signature |
| Projects with dependencies and timelines | Ready for Billing, consolidated invoices, prepaid-hour ledger |
| Workflow rules, rule-based routing, problems and changes with CAB | Procurement, receiving and software licensing |
| Service catalog with guided portal requests and approvals | Profitability, Business Overview, customer health, pricing advisor |
| Reports, custom dashboards and configurable wallboards | Accounting push to QuickBooks Online and Xero |

Clientst0r is **not an accounting package**: invoices are pushed to QuickBooks Online or Xero, which hold the ledger.
Payments (Stripe, GoCardless) and sales tax (Avalara, TaxJar) are in the code but **not yet verified against live
services**. Guides: [Tickets](docs/TICKETS.md) · [Billing](docs/BILLING.md) ·
[Customer portal](docs/CUSTOMER_PORTAL.md) · [Reports](docs/REPORTS.md).

## Monitoring and events

Clientst0r collects alerts from the sources an MSP already runs into **one Events list**, so the service desk sees
them next to the customer and the ticket. It receives and organizes alerts. It is **not a SIEM, an EDR or an RMM**: it
does not collect logs, protect endpoints or manage devices.

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/images/github/events-dark.png"><img src="docs/images/github/events-dark.png" alt="Events list in the Professional Dark theme: alerts from security vendors and SIEM, RMM, Rem0te, backups and website monitors in one table with severity, customer, source, status and last seen"></a>
<b>One list of events</b><br>Security, RMM, Rem0te, backup and monitor alerts side by side.
</td>
<td width="50%" valign="top">
<a href="docs/images/github/wallboard-dark.png"><img src="docs/images/github/wallboard-dark.png" alt="A Service Desk wallboard with KPI tiles for open and overdue tickets, monitors down and expiring certificates, a monitor status chart, tickets opened over 30 days and tickets by priority"></a>
<b>Wallboards</b><br>Configurable boards for the office screen, on paired displays.
</td>
</tr>
</table>

Sources: security alerts by JSON webhook and SIEM webhook endpoints (CEF, JSON or Syslog format over HTTPS); RMM and
Rem0te alerts; backup monitoring (Proxmox Backup Server, restic, Borg, Kopia); website, SSL and WAN monitors with
status pages. Also: incidents, ingestion health and coverage gaps per source, alerts that arrived late, and
retention per source and customer. Vendor names in the security connection list are labels: alerts arrive through
the generic webhook or a SIEM endpoint. Guides: [Monitoring](docs/MONITORING.md) ·
[Security alerts and incidents](docs/SECURITY_ALERTS_AND_INCIDENTS.md).

## Clientst0r and Rem0te

Clientst0r works on its own, with any of thirteen supported RMMs, or paired with **[Rem0te](https://github.com/agit8or1/rem0te)**,
a separate RMM application. Each keeps its own job:

| Clientst0r | Rem0te |
|---|---|
| PSA and service desk | Remote monitoring and management |
| IT documentation and Customer 360 | Endpoint management and device telemetry |
| Credentials and access governance | Remote troubleshooting |
| Business operations, Service Intelligence | Approval and execution of endpoint operations |

**Shipped and tested with both real applications in CI:** pairing over a signed contract (ticket-rmm-v1: Ed25519
signatures, replay protection, the Rem0te tenant pinned by immutable IDs), approved by a second administrator in
Clientst0r; Rem0te alerts becoming Clientst0r tickets with a link back; optional AI analysis of Rem0te-supplied
evidence; revocation and tenant isolation.

**In development:** read-only diagnostics, remediation proposals and results returned to the ticket. The contract
routes are agreed but not yet built on the Rem0te side.

**Separation of authority:** Clientst0r requests and records; the RMM authorizes and executes. No endpoint action is
approved in Clientst0r or by AI. Guide: [Connected Applications](docs/CONNECTED_APPLICATIONS.md).

## Walkthroughs

[![Walkthrough animation: a technician starts from the dashboard, opens the sidebar and its icon-rail flyouts, finds a client with Ctrl+K, works from the client workspace and the queue into a ticket, documents a switch port on the panel artwork, traces its cable and reads the runbook behind the ticket](docs/images/github/walkthrough-poster.png)](docs/images/github/walkthrough.gif)

<sub>The animated walkthrough above (click to play the GIF) was recorded on v3.17.683; the interface has gained
pages since. Full video: [3¾-minute walkthrough](https://github.com/agit8or1/clientst0r/releases/download/v3.17.683/clientst0r-walkthrough.mp4) ·
[84-second highlight](https://github.com/agit8or1/clientst0r/releases/download/v3.17.683/clientst0r-walkthrough-highlight.mp4) ·
[transcript](docs/media/walkthrough.txt) · [captions](docs/media/walkthrough.vtt).</sub>

**Feature demonstrations** (recorded on v3.17.889 with synthetic data; MP4, captions on screen, no audio):

| Demonstration | Length | Shows |
|---|---:|---|
| [Private AI assistance](https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-ai-assist.mp4) | 0:28 | Automatic note awaiting review → suggested solutions → the accepted note → the customer's view → the AI switches (demo fixture AI text) |
| [Communication quality](https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-communication.mp4) | 0:20 | Customer and contact preferences, a draft checked against the rules, the communication quality report |
| [Workflow and closure](https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-workflow-closure.mp4) | 0:24 | A versioned template, the ticket's IF/THEN process flow, closure readiness and the onsite visit sheet |
| [Customer 360](https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-customer-360.mp4) | 0:31 | Profile, support policy, domains, security, backup and roadmap |
| [Rack and cable tracing](https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-rack-cable.mp4) | 0:28 | Rack elevation → switch → port → cable trace to the desk |
| [Access, dispatch and billing](https://github.com/agit8or1/clientst0r/releases/download/v3.17.889/clientst0r-demo-operations.mp4) | 0:29 | Technician access approval, dispatch board, billing review |

Regenerate any of them, or the screenshots, with [`scripts/demo/`](scripts/demo/README.md).

## Screenshot gallery

The [full gallery](docs/screenshots.md) has every screen in the light and Professional Dark themes, plus the phone
layout. A few more:

<table>
<tr>
<td width="33%" valign="top"><a href="docs/images/github/my-work-light.png"><img src="docs/images/github/my-work-light.png" alt="My Work: a running timer, open tickets in SLA order, tickets with customer replies and the waiting queues for one technician"></a><b>My Work</b> · Light</td>
<td width="33%" valign="top"><a href="docs/images/github/command-palette-dark.png"><img src="docs/images/github/command-palette-dark.png" alt="Command palette open over the dashboard with grouped results for a client, its tickets, devices and documents"></a><b>Go to with Ctrl+K</b> · Dark</td>
<td width="33%" valign="top"><a href="docs/images/github/si-comm-preferences-light.png"><img src="docs/images/github/si-comm-preferences-light.png" alt="Communication preferences for a customer and one contact: technical level, preferred length and format, and notes for technicians"></a><b>Communication preferences</b> · Light</td>
</tr>
<tr>
<td valign="top"><a href="docs/images/github/security-overview-dark.png"><img src="docs/images/github/security-overview-dark.png" alt="Security Overview: alerts, incidents, RMM security and monitoring scoped to the customers the role covers, with response times for the last thirty days"></a><b>Security Overview</b> · Dark</td>
<td valign="top"><a href="docs/images/github/client-dashboard-light.png"><img src="docs/images/github/client-dashboard-light.png" alt="The dashboard in the light theme with five figures, the client locations map, Needs attention, client health and today's schedule"></a><b>Dashboard</b> · Light</td>
<td valign="top"><a href="docs/images/github/si-visit-phone-dark.png"><img src="docs/images/github/si-visit-phone-dark.png" alt="An onsite visit sheet on a phone-width screen in the Professional Dark theme: the site details and the pre-visit, onsite and post-visit steps"></a><b>Visit sheet on a phone</b> · Dark</td>
</tr>
</table>

## How it compares

Clientst0r combines IT documentation, PSA and ticketing, a credential vault, asset and physical network
documentation, Service Intelligence and billing. Dedicated products often go deeper in one category and have larger
integration ecosystems, hosted service and formal support. Their published facts, with sources and a review date, are
on the comparison page.

| If you use… | Clientst0r's relationship to it |
|---|---|
| IT Glue or Hudu (documentation) | Covers documentation, vault, assets and racks, and adds a native PSA. Importers for both. They are mature hosted services with many more integrations. |
| HaloPSA, ConnectWise PSA, Autotask (PSA) | Covers ticketing, SLAs, dispatch, contracts and billing on your own server. They are more mature PSAs with deep accounting ecosystems. Sync from all three. |
| Syncro (PSA + RMM) | Clientst0r is not an RMM; pair it with an RMM such as Rem0te. Syncro has a native RMM. |
| ITFlow (open-source PSA) | The closest neighbour. Clientst0r is MIT rather than AGPL and adds Service Intelligence, Customer 360, access governance and hardware tracing; ITFlow is lighter to run. |
| NetBox (network source of truth) | NetBox is stronger for data-centre-scale DCIM and IPAM. Clientst0r documents MSP customer sites, from closet to desk. |

**[Read the full comparison →](COMPARISON.md)**

## Your infrastructure. Your data. Your software.

- **MIT licensed.** Use it, change it, host it for your customers.
- **No per-technician or per-customer licensing**, no paid first-party feature tiers and no license activation:
  every feature works on every self-hosted install.
- **No mandatory cloud subscription.** It runs on your server, as a Docker Compose stack or a native install.
- **Your records are stored in your database**, under your backup policy, with whole-install export. Integrations and
  cloud AI you switch on send parts of them to those services.
- **No usage statistics are sent to the project.** The server does make other connections after installation: the update
  check, breached-password and Python package checks, a country database, address lookups and map tiles. Each one, and how
  to turn it off, is in the [list of outbound connections](docs/security/trust/OUTBOUND_CONNECTIONS.md).
- **Optional commercial hosting and support** are offered separately by [MSP Reboot](#licensing-and-commercial-support).
  They buy time and infrastructure, not features.

Owning the software is not free to run. You provide the server, backups, updates and administration time, plus any
third-party API costs. The [comparison page](COMPARISON.md#software-licensing-an-illustration) has an illustrative
license-fee example with its exclusions spelled out.

## Installation

### Docker

Requires Docker Engine 24.0+ with Docker Compose v2.24+, about 2 GB of disk for the image and 1 GB for the database
volume.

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

Compose refuses to start if a required secret is missing. `.env.example` ships placeholder values for `SECRET_KEY`,
`API_KEY_SECRET` and the database passwords; replace every one of them.

> [!IMPORTANT]
> Keep a copy of `APP_MASTER_KEY` off the server. Without it, vault data in a backup cannot be decrypted.

The app listens on port 8000. The `.env.example` defaults assume HTTPS (`SECURE_SSL_REDIRECT=True`, secure cookies),
so put TLS in front: your own reverse proxy, or the bundled Nginx profile (`docker compose --profile proxy up -d`).
Other profiles: `cache` (Redis) and `ai-gateway`. Full guide: **[docs/docker.md](docs/docker.md)**.

### Native install (Ubuntu or Debian)

Ubuntu 20.04+ / Debian 11+, 2 GB RAM (4 GB recommended), 10 GB free disk.

```bash
git clone https://github.com/agit8or1/clientst0r.git && cd clientst0r && bash install.sh
```

The installer sets up Python (3.11–3.13), MariaDB, Gunicorn on port 8000 and the systemd units, generates the
encryption keys and runs migrations.

> [!WARNING]
> `install.sh` creates a superuser named **`admin`** with a random password, printed once at the end of the install
> and saved nowhere. Store it in your password manager, and enrol 2FA at first sign-in (required by default). If it
> is lost: `python3 manage.py changepassword admin` on the server.

`install.sh` does **not** install Nginx or TLS. Put your own reverse proxy in front of port 8000; a sample config is
in `deploy/nginx-clientst0r.conf`. Full guide: **[INSTALL.md](INSTALL.md)**.

### First steps

1. Sign in with the generated password and set up two-factor sign-in.
2. Create your first client under **Clients**.
3. Add technicians under **Administration → Users & Access → Access Management** and set their **User Type** to
   **Staff**. Everyone else is a customer user.
4. Turn on the service desk under **Administration → Modules → Feature Toggles** if it is off (every module is on for
   a new install; an upgrade keeps each one as it was).
5. For the customer portal, set its address and branding under **Administration → General → Customer Portal**.
6. Check **Administration → Automation → Task Scheduler**. Periodic jobs run from the built-in scheduler; no crontab
   is needed.

## Updating and backups

**Update from the web UI:** **Administration → System → System Updates** → *Check for Updates* → *Apply*.
Superusers also see an **Update Available** pill when a newer release is published. Apply installs a reviewed, pinned
commit, verifies the release tag signature, runs preflight checks and takes a verified backup before it changes
anything. Rollback is not automatic: restoring a pre-upgrade backup is a command run on the server, shown on the
Updates page. See [docs/UPGRADE_AND_RECOVERY.md](docs/UPGRADE_AND_RECOVERY.md) and
[docs/AUTO_UPDATE.md](docs/AUTO_UPDATE.md).

CLI fallback (native installs; bypasses the verified pipeline):

```bash
git pull && python manage.py migrate && sudo systemctl restart clientst0r-gunicorn.service
```

Under Docker: `docker compose pull && docker compose up -d`.

Standalone backups:

```bash
python manage.py backup --output-dir /var/backups/clientst0r --encrypt --retention-days 30
```

Restore is command-line only (`python manage.py restore <file>`). Encrypted off-host backups to SFTP or a mounted
directory, with weekly restore verification, are set up in the app ([docs](docs/BACKUP_AND_RESTORE.md)). Docker
users: see [Backups](docs/docker.md#backups).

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
    APP -. optional .-> AI["AI provider<br/>(Anthropic, OpenAI or local Ollama)"]
    APP <-- signed contract --> R["Rem0te<br/>(separate application)"]
```

One server per MSP; there is no clustered deployment. Redis is optional (cache only). MariaDB is the production
database; SQLite is for local development.

## Development status

The figures below are generated from [`docs/ROADMAP.md`](docs/ROADMAP.md) and
[`docs/feature-inventory.json`](docs/feature-inventory.json) by `scripts/roadmap_dashboard.py`, and checked in CI on
every push. Development completion means the feature works as described; testing means there is test evidence;
production readiness means implemented, tested and with no known gap. They are never combined into one number.

<!-- generated:progress -->

| Indicator | Current scope | |
|---|---|---|
| **Development completion** | **92.5%** | 1385 complete, 50 substantial, 23 partial, 0 early, 92 not started (credit 100/75/50/25/0) |
| **Testing & validation** | **93.5%** | 1450 of 1550 features with test evidence; 7 implemented features awaiting tests |
| **Production readiness** | **69.1%** | 1071 of 1550 features implemented, tested and without a known gap |

1550 current features counted; 125 future and 5 withdrawn features are excluded (1680 in the inventory). Development completion, testing and readiness are separate measures, never combined. Method: [Development status](docs/DEVELOPMENT_STATUS.md).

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

The gap between development and readiness is mostly integrations that have automated tests but have not been
verified against live services (payments, tax, OIDC providers, distributors, some backup products,
live AI providers). Each gap is listed per feature in the inventory and the [roadmap](docs/ROADMAP.md).

## Recent releases

Release-by-release detail is in the [changelog](CHANGELOG.md) and on the
[releases page](https://github.com/agit8or1/clientst0r/releases). Highlights since v3.17.908:

- **Encrypted database connection** to a server on another host, with certificate check (v3.17.935).
- **Customer sentiment** (OPTIONAL AI, off by default): the tone of customer messages on the ticket, in the list and in a
  report (v3.17.914).
- **Billing:** quote options and templates, deposits, payment schedules and change orders, vendor bills with
  three-way match, and usage counts checked against what you bill (v3.17.926).
- **Microsoft 365 and security integrations:** tenant users, groups and license history, onboarding and offboarding,
  and a Microsoft Defender for Endpoint connector (v3.17.926; tested with recorded answers only).
- **Workflow timers and outage impact:** rules that act when nobody replies in time, and what an outage touches across
  assets and services (v3.17.926).
- **Co-managed IT access:** a customer's own IT staff work their tickets, assets and documentation in the portal
  (v3.17.915).
- **Connected applications:** customer import and sync, status and optional tickets for incidents reported by Rem0te,
  OPNMGR and St0r (v3.17.918).
- **More than one server:** a documented setup with scheduler hand-over and coordinated upgrades (v3.17.916,
  v3.17.917).
- **Seven more RMM providers**, read-only (v3.17.909), and more migration sources (v3.17.915, v3.17.926).
- **Much faster new installs** from squashed migrations (v3.17.914).

From v3.17.907:

- **Operations dashboard** (Phase 152): a grid of draggable, resizable widgets saved per user, a client locations
  map whose pins are grey (never green) when a site has no current monitoring data, a compact Needs attention list,
  client health, today's schedule, five figures whose counts match the lists they open, and an integration status
  strip that opens each connection's management portal (or, coming next, a Connected services widget with one
  tile per connection; the portal home gains a Today's schedule card). See [The dashboard](docs/DASHBOARD.md).
- **Simpler sidebar and top bar**: Dashboard, My Work, Tickets, Customers, Assets, Projects, Schedule and Reports,
  then Business, Knowledge and Security; every page is still reachable, and **+ New Ticket** sits in the top bar.

Highlights from the v3.17.8xx series:

- **Service Intelligence** (Phase 115): reply rules and response review, communication preferences, branching
  checklists with process flows, closure requirements, onsite visit sheets, quality and knowledge-reuse reports, and
  OPTIONAL AI suggestions and automatic internal notes.
- **Customer 360** (Phase 116): the customer page as a full IT profile, with a support policy that reaches tickets,
  domain discovery, standards with quote warnings, lifecycle, roadmap and budget.
- **Dispatch console** (Phase 114): technicians against Day to Month views, drag-and-drop scheduling with undo,
  working hours in each technician's time zone and suggested technicians that never assign anything.
- **Quotes, contracts and billing:** quote to invoice and to a draft billing contract, sign links per recipient,
  signed amendments, Ready for Billing and consolidated invoices.
- **Operations:** a Needs attention panel on the dashboard, one configuration screen per integration, monitoring
  coverage gaps, an external audit copy, wallboards on paired displays, and a Setup Assistant for new installs.

## Roadmap highlights

Status comes from the [roadmap](docs/ROADMAP.md); nothing below has a date. Ideas and votes go to
[GitHub discussion #161](https://github.com/agit8or1/clientst0r/discussions/161).

**In development**
- License management and revenue assurance (Phase 154).
- Microsoft 365 and Google Workspace administration from the customer record (Phase 155).
- Clientst0r Cloud Security Engine: tenant settings compared with published baselines (Phase 156).
- Phone system: missed calls, voicemail to ticket, queues and more providers (Phase 99, remainder).

**Planned**
- Customer command center portal: IT health, licensing and maintenance on one page (Phase 77).
- More security vendor connectors, Operations Center and SOAR Lite (Phases 84–86); on-call and escalation (Phase 87).
- Wallboard presentation mode (Phase 83) and posture scorecards (Phase 89).
- AI Operations Analyst (Phase 90, OPTIONAL AI); assessments for leads and a service estimator (Phases 97–98).

## Supported versions and limitations

- Security fixes land on the current **3.17.x** line. See [SECURITY.md](SECURITY.md).
- **One server is the normal setup.** Several application servers behind a load balancer are supported, but failover was
  tested on one test machine only. See [HIGH_AVAILABILITY.md](docs/HIGH_AVAILABILITY.md).
- **Self-hosted only.** There is no public demo instance. Optional managed hosting is offered separately.
- **AI is optional** (`psa_ai_enabled`, off by default).
- **Not an RMM, SIEM or accounting package.** It works with them.
- **Office document editing works** (confirmed by the owner 2026-12-10); each editor service still has its own
  provider check to complete.
- **Many integrations are not verified against live services,** among them payments (Stripe, GoCardless), sales tax
  (Avalara, TaxJar), accounting, most RMM and PSA syncs, Microsoft 365, distributor ordering, warranty lookups (Dell,
  HP, Lenovo), some backup products and AI features. [FEATURES.md](FEATURES.md) marks each one as *Limited*.
- **Global search takes several seconds** with about a million tickets.
- **Known security limitations** (audit entries can be cleaned up with a second administrator's approval; single sign-on
  can stand in for the local second factor; mobile tokens last 90 days by default):
  [docs/CLIENT_DATA_PROTECTION.md](docs/CLIENT_DATA_PROTECTION.md#limitations) and
  [SECURITY.md](SECURITY.md#known-limitations).

## Security & Code Quality

Security, reliability and code quality are ongoing priorities throughout Clientst0r's development. Several layers of
automated testing, code analysis and routine security review help find potential vulnerabilities, improve performance
and keep the software reliable.

- **Routine security reviews** — regular reviews of the application code and its security controls to find weaknesses
  and insecure coding practices.
- **Vulnerability and CVE monitoring** — published security advisories are tracked against every dependency.
- **Automated code analysis** — checks for coding errors, insecure patterns, improper construction, unnecessary
  complexity and maintainability concerns run on every change.
- **Dependency and supply chain security** — third-party libraries are pinned with hashes and reviewed for security,
  maintenance and compatibility.
- **Credential and secret protection** — automated checks help prevent passwords, API keys and tokens from reaching
  the source code.
- **Performance and efficiency** — database query budgets and resource use are checked by tests, with measured
  before-and-after figures for performance work.
- **Automated and regression testing** — an extensive automated test suite covers application behaviour and the
  existing security controls, on SQLite and MariaDB.
- **AI-assisted code review** — AI-assisted development and review tools are used alongside conventional engineering
  review and automated analysis.
- **Ongoing security audits** — routine incremental reviews and periodic comprehensive audits of the code,
  dependencies, application security and development practices.
- **Responsible vulnerability management** — reported concerns are investigated and prioritised by severity, exposure
  and potential impact.

No software can be guaranteed free of vulnerabilities; we are committed to continually improving the security,
reliability and quality of Clientst0r, and to transparency and responsible disclosure.

If you discover a potential security concern, please report it privately as described in the
[Security Policy](SECURITY.md). Engineering standards for contributors: [CONTRIBUTING.md](CONTRIBUTING.md),
[docs/standards/ENGINEERING_STANDARDS.md](docs/standards/ENGINEERING_STANDARDS.md),
[docs/TESTING.md](docs/TESTING.md). Results of the automated checks:
[GitHub Actions](https://github.com/agit8or1/clientst0r/actions).

<a id="security-assurance"></a>

[![Security checks](https://github.com/agit8or1/clientst0r/actions/workflows/security.yml/badge.svg?branch=main)](https://github.com/agit8or1/clientst0r/actions/workflows/security.yml) [![Source security evidence](https://github.com/agit8or1/clientst0r/actions/workflows/msz-source-evidence.yml/badge.svg?branch=main)](https://github.com/agit8or1/clientst0r/actions/workflows/msz-source-evidence.yml) [![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/agit8or1/clientst0r/badge)](https://scorecard.dev/viewer/?uri=github.com/agit8or1/clientst0r)

Development standard: [SECURITY-ASSURANCE.md](SECURITY-ASSURANCE.md). Workflow badges report actual runs, not a guarantee of security or certification. Source SBOMs and attestations apply to their identified source snapshot, not separate release binaries.

## Security

- **Customers see the shared conversation, not internal notes.** Time entries, expenses, AI notes and RMM details are
  not shown to customers in the portal or on ticket pages. Invoices show billed work, including the text of time lines,
  and a resolution summary is written for the customer. Technician-only pages refuse customer accounts.
- **Revealing a credential is its own permission, and every reveal is recorded.** The web vault, REST and mobile
  APIs and the browser extension use the same check.
- **Sign-in defaults:** a second factor for everyone (authenticator app or passkey), Argon2 hashes, 12+ character
  passwords, a 30-minute lock of a username and address after 5 failures, sign-out after 60 minutes idle or 8 hours. Set
  in **Administration → Security → Security Settings** (environment variables take precedence).
- **Encryption:** vault passwords, authenticator seeds and stored integration credentials use AES-256-GCM with
  per-purpose keys; tokens are stored as HMAC-SHA256 hashes. Ticket text and attachments are not encrypted by the app.
- **Access to customer data comes from explicit grants.** Superusers have full access. Every route is in an
  authorization inventory that CI checks.

Full walkthrough with evidence and known gaps: [docs/CLIENT_DATA_PROTECTION.md](docs/CLIENT_DATA_PROTECTION.md).
Administrators can check each protection per customer under **Administration → Security → Security Features**.

**Found a vulnerability?** Report it privately through
[GitHub Security Advisories](https://github.com/agit8or1/clientst0r/security/advisories/new), not a public issue.
Policy: [SECURITY.md](SECURITY.md).

## Documentation

| Guide | What it covers |
|---|---|
| [Installation](INSTALL.md) · [Docker](docs/docker.md) | Native and Compose installs, profiles, upgrades, troubleshooting |
| [Getting started](docs/GETTING_STARTED.md) · [Admin guide](docs/ADMIN_GUIDE.md) | First steps and administration |
| [Upgrades and recovery](docs/UPGRADE_AND_RECOVERY.md) · [Backups](docs/BACKUP_AND_RESTORE.md) | Update channels, verified backups, off-host backups, restore |
| [Features](FEATURES.md) · [Comparison](COMPARISON.md) | Every area with status and limitations; named product comparisons |
| [Screenshots](docs/screenshots.md) · [Roadmap](docs/ROADMAP.md) · [Changelog](CHANGELOG.md) | Visual tour, phases, release history |
| [Service Intelligence](docs/SERVICE_INTELLIGENCE.md) | Reply rules, response review, checklists, visit sheets, closure requirements, reports, OPTIONAL AI |
| [Customer 360](docs/CUSTOMER_360.md) | The customer page as an IT profile |
| [Tickets](docs/TICKETS.md) · [Billing](docs/BILLING.md) · [CRM](docs/CRM.md) | Service desk, dispatch, billing and contracts, sales |
| [Hardware inventory](docs/HARDWARE_INVENTORY.md) · [Infrastructure](docs/INFRASTRUCTURE.md) | Device catalog, artwork, ports, cables, racks, IPAM |
| [Technician access](docs/TECHNICIAN_ACCESS.md) · [Roles and access](docs/ROLES_AND_ACCESS.md) | Per-customer presets, protected changes, access groups |
| [Client data protection](docs/CLIENT_DATA_PROTECTION.md) · [Security policy](SECURITY.md) | Who sees what, vault reveals, AI, RMM pairing; reporting |
| [AI, automation and communications](docs/AI_AUTOMATION_AND_COMMUNICATIONS.md) | AI providers, policies, automation |
| [Integrations](docs/INTEGRATION_SETUP_GUIDE.md) · [Connected Applications](docs/CONNECTED_APPLICATIONS.md) | PSA, RMM, M365, accounting, distributors; Agit8or Connect |
| [API](docs/API_V2_GRAPHQL.md) · [API access control](docs/API_ACCESS_CONTROL.md) | REST and GraphQL endpoints; address rules, webhook signatures, mutual TLS |
| [FAQ](docs/faq.md) · [All docs](docs/README.md) | Everything else |

## Community and contributing

Issues and pull requests are welcome.

- **Bugs:** [open a bug report](https://github.com/agit8or1/clientst0r/issues/new?template=bug_report.yml)
- **Ideas:** [open a feature request](https://github.com/agit8or1/clientst0r/issues/new?template=feature_request.yml)
  or join [discussion #161](https://github.com/agit8or1/clientst0r/discussions/161)
- **Code:** fork, branch, add a test in the relevant app's `tests.py`, run `python manage.py test <app>`, then open a
  PR. See [CONTRIBUTING.md](CONTRIBUTING.md).
- **Presentation:** README and screenshot conventions are in
  [docs/ux/README_DESIGN_GUIDE.md](docs/ux/README_DESIGN_GUIDE.md).

Questions: [GitHub Issues](https://github.com/agit8or1/clientst0r/issues) or
[Discussions](https://github.com/agit8or1/clientst0r/discussions).

## Licensing and commercial support

MIT — see [LICENSE](LICENSE). Every first-party feature works on a self-hosted install: no paid tiers, no seat or
client limits, no license activation.

Clientst0r is built by the people behind **[MSP Reboot](https://mspreboot.com)**, an MSP consulting practice working
with owners on pricing, operations, margins and service delivery. **Optional managed hosting and commercial support**
are offered separately for teams that would rather not run it themselves. None of that is required to use
Clientst0r; paying for hosting or support buys time and infrastructure, not access to features.


## MSP Zero ecosystem

This project is part of [MSP Zero](https://mspzero.com/), an independent collection of six free, self-hosted tools built from 24 years of MSP operations. Each product stands on its own; connections between products are optional. See [all products, current status and installation guides](https://mspzero.com/).

| Project | What it does |
|---|---|
| [Clientst0r](https://github.com/agit8or1/clientst0r) | MSP operations, PSA, service desk and customer documentation |
| [Rem0te](https://github.com/agit8or1/rem0te) | Self-hosted RMM and remote support |
| [OPNMGR](https://github.com/agit8or1/OPNMGR) | OPNsense firewall fleet management |
| [Depl0y](https://github.com/agit8or1/Depl0y) | Proxmox infrastructure and hardware management |
| [St0r](https://github.com/agit8or1/St0r) | UrBackup administration and recovery verification |
| [m0nitor](https://github.com/agit8or1/m0nitor) | Network traffic visibility and security monitoring |

Directory: [Open Source Alternative](https://opensourcealternative.dev/).

---

<div align="center">

If Clientst0r saves you time, a star helps other MSPs find it.

<sub>Built by a small team and one German Shepherd. Luna supervises.</sub>

</div>
