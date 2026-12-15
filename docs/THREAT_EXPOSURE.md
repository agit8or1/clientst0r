# Threat & Exposure

A security and exposure profile for each customer: what the customer has, what is reachable from the internet,
which safeguards are really in place, what is missing, and a risk score built from those answers. MSP staff work
with it on each customer's Customer 360 page and on an MSP-wide dashboard under **Security & Monitoring →
Threat & Exposure**. Customers see none of it unless an administrator turns on customer-facing visibility.

The screenshot in this guide is a capture of the application against a demo database; the customers and
people in it are invented.

**Higher means more risk.** Every risk score runs from 0 (minimal) to 100 (critical). A score that goes down is
an improvement.

This guide covers what is available today. Threat intelligence (public advisories matched against each
customer's technology) has its own chapter, [Threat Intelligence](#threat-intelligence), below. Parts that are
still planned appear as "available in a later release" where the pages mention them.

## Turning it on

The module is **off by default**. While it is off, its pages return "not found", its links are hidden, its
scheduled jobs do nothing and nothing is deleted.

1. A superuser switches it on in **Administration → Modules → Optional Modules** (*Threat & Exposure*).
2. Once it is on, **Administration → Modules → Threat & Exposure** holds the settings. It needs the
   *Manage scoring* permission at every customer (or a superuser). The page has:
   - **Feature switches.** The working parts (customer and MSP risk dashboards, assessment wizard, external
     exposure inventory, automated scoring, historical snapshots, automated findings) are on, so turning the
     module on gives a working module. Everything that reaches customers, automates an action, costs money or
     uses AI is off: *Customer questionnaires*, *Customer-facing risk visibility*, *AI assistance*,
     *AI-generated assessment drafts*, *Automated ticket creation* and *Cost recommendations* among them.
     The threat intelligence switches are described in [Threat Intelligence](#threat-intelligence).
   - **Scoring and evidence:** how Unknown answers count, the completeness and confidence thresholds for
     *Insufficient data* and *Provisional*, how long evidence stays fresh, the reassessment interval, the
     evidence retention and the AI score adjustment mode (below).
   - **Category weights and risk bands:** the weight of each category (they must total 100) and the lowest
     score of each band.
   - **Critical overrides:** rules that keep a customer's risk at or above a minimum while a dangerous
     condition exists (for example a remote desktop port open to the internet without protection).
   - Links to **Industry templates** (the starting point for a customer's profile), **Location profiles and
     security standards** (answer sets you can reuse across customers) and the endpoint freshness limits.

Every change to the settings, weights, bands, overrides and templates is recorded in the audit log with the
values before and after.

## Who sees what

Access comes from roles (**Administration → Users & Access**), with 25 *Threat & Exposure* permissions. The ones
you meet most often:

| Permission | Allows |
|---|---|
| View scores | The risk score and band of a customer. |
| View details / View sensitive detail | The answers, controls and evidence; sensitive detail adds scopes, addresses and other infrastructure detail. |
| Create / Edit assessments | Starting the wizard and editing answers. |
| Verify controls | Marking a safeguard as verified effective. |
| Manage findings / Resolve findings | Working findings, and verifying that one is remediated. |
| Manage scoring | The settings page and the per-customer AI adjustment override. |
| Export | The CSV export of the dashboard's customer table. |
| View global dashboard | The MSP-wide dashboard. |
| Draft with AI / Confirm AI values / Approve AI adjustments | OPTIONAL AI drafting, confirming drafted values and deciding on score adjustments. |

The built-in roles get sensible defaults: L1 technicians view scores and details and edit assessments, L2/L3
also verify controls and resolve findings, managers and security analysts get the global dashboard, auditors
read only, and the security administrator manages scoring and templates. Customized roles are not changed; grant
the permissions yourself.

A technician needs the permission at a customer to see anything about it, and every list, count and export
covers only the customers they can reach. Customer users can hold only *View scores* and *View history*, and only
while customer-facing visibility is on.

## The risk score

Clientst0r keeps four measures apart and never combines them:

- **Residual risk** (the main score): the risk that remains after the safeguards that apply and work.
- **Inherent risk:** exposure, business impact and likelihood before safeguards.
- **Assessment completeness:** the share of the assessment that is answered (0 to 100 %).
- **Evidence confidence:** how good, how trustworthy and how recent the evidence is (0 to 100 %).

| Score | Band |
|---|---|
| 0–19 | Minimal |
| 20–34 | Low |
| 35–49 | Moderate |
| 50–69 | Elevated |
| 70–84 | High |
| 85–100 | Critical |
| — | Insufficient data |

The bands can be changed in the settings. Every coloured mark also carries its band name.

- **Unknown is not secure.** An unanswered or Unknown safeguard earns less credit than one that is in place but
  unverified. It is not a confirmed failure either: it is never listed as a missing safeguard or turned into a
  finding.
- **Insufficient data.** With no applicable safeguard, completeness under 25 % or confidence under 15 % (the defaults), there is no
  score: the customer shows *Insufficient data*, never 0. Such customers are left out of averages and sort last.
- **Provisional.** A score is marked provisional while completeness is under 70 %, confidence under 50 % (the defaults), the
  uncertainty range is wider than 20 points, any answer is still unconfirmed (AI-suggested or reported by the
  customer) or an AI adjustment is applied. The overview lists the reasons.
- **Stale evidence** (past its freshness limit, or from a disconnected integration) is never read as healthy.
- **Why this score?** on a customer's overview opens the explanation: category weights, each safeguard and its
  contribution, the evidence, overrides, confidence, the scoring model version and the AI adjustment as its own
  line.

Scores are recalculated in the background after every change (queued customers every 15 minutes, every customer
daily, while *Automated scoring* is on). A page never runs the calculation itself; it shows the latest stored
result. The full method is in [the scoring reference](threat_exposure/SCORING.md).

## The AI score adjustment (OPTIONAL AI)

**OPTIONAL AI.** Available only while AI is enabled for the install (`psa_ai_enabled`) and the module's *AI
assistance* switch is on. Off by default.

- **Mode** (settings page): *Off*, *Suggest* (a holder of *Approve AI adjustments* accepts or rejects each
  proposal) or *Auto-apply* (applied, labelled and revertible). **Largest AI adjustment** is 0 to 25 points either
  way (default 10). A customer can have its own mode and maximum (**AI score adjustment** on the customer's
  overview, *Manage scoring*).
- The adjustment is a signed number of points with a reason that cites records. The final score never goes below
  a triggered critical-override minimum and stays within 0–100. It is never applied to *Insufficient data*.
- Staff see the engine score, the adjustment and the final score; customers see the final score only. When the
  answers change the adjustment is dropped and requested again. Every decision is audited.

With *AI-generated assessment drafts* also on, **Generate assessment with AI** drafts answers from records you may
see. Drafted values are labelled AI suggested, cite their source records, keep the score provisional and lower its
confidence until someone with *Confirm AI values* confirms them (one at a time or in bulk, on the wizard's
**Confirm** page). The **AI assistance (optional)** tab adds drafts such as an executive summary or a remediation
plan; nothing is sent to the customer. AI never marks a safeguard verified, accepts a risk or closes a finding.

## Assessing a customer

### In customer onboarding

With the module and the *Assessment wizard* switch on, new-customer onboarding gets three steps after backup
monitoring, so the RMM and backup records already exist to pre-fill from:

1. **Business profile and data:** industry, size, what data the customer holds and how critical it is.
2. **Internet-facing applications:** skipped once you confirm there are none.
3. **Key security questions:** the most important safeguards of each section that applies. Microsoft 365
   questions appear only when a tenant is linked, remote access questions only when there is remote access, and
   regulated-data requirements only when such data is held.

Answers are saved per step, so onboarding can be finished later. With the module off the steps say so and can be
skipped.

### The assessment wizard

The full wizard is on the customer's Threat & Exposure pages (**Assessment wizard** tab), for new and existing
customers. Starting it pre-fills what Clientst0r already knows (domains and DNS, monitors, RMM and Microsoft 365
data, backups, Customer 360 records), labelled with where each value came from. You can:

- save and resume, and follow the progress per section;
- assign sections to several technicians;
- answer *Unknown*, or *Not applicable* with a justification;
- set or confirm several answers at once, add comments and attach private evidence files;
- apply a reusable location profile or security standard;
- send the assessment for review and approval by someone other than the last editor. An approved assessment
  expires after the reassessment interval.

Every item stays editable afterwards from the customer's pages. Each edit is audited with the values before and
after, queues a recalculation and shows up in the history as a posture change.

<!-- guide-figure: guide-tea-wizard -->
![The Threat & Exposure assessment wizard for a customer with numbered callouts on the progress bar, Pre-fill from records, Submit for review, the sections table and the customer questionnaire form](images/guides/guide-tea-wizard.png "Customers → a customer → Threat & Exposure → Assessment wizard.")

1. Share of the applicable questions answered. Unknown is a valid answer but counts as unanswered.
2. Pre-fill from records: values Clientst0r already holds (assets, RMM, Microsoft 365, domains, backups, alerts and documentation). Nothing is guessed.
3. Submit for review: a reviewer approves the assessment or sends it back.
4. Sections: which are asked, how many questions are answered, and Confirm first where nothing is on record. Assign a section to a technician or open it.
5. Customer questionnaires: send sections to a portal user. Their answers stay customer-reported until a technician confirms them.
<!-- /guide-figure -->

## A customer's Threat & Exposure pages

Open a customer and choose **Threat & Exposure** (Customer 360, visible to staff with *View scores* while the
*Customer risk dashboard* switch is on). The customer overview also shows a compact risk summary.

- **Executive overview:** residual and inherent score with band, the previous score and the 30-day, 90-day and
  12-month changes ("—" with no history; a change across a scoring-method change is flagged), completeness,
  confidence, critical and high findings, unknown or unverified safeguards, last and next assessment, the top
  three contributors, a risk gauge with its uncertainty range, category bars, a 12-month trend (missing results
  are gaps, never 0) and a category heatmap. **Open risk overview** gives a printable page.
- **Business risk profile** with criticality, dependencies and the external exposure inventory (one record per
  internet-facing service, each with its own score).
- One page per area: internal network security (with the protection coverage matrix per location), identity and
  authentication, endpoint and server security, remote access, email security, cloud and SaaS security and data
  protection, backup and disaster recovery, monitoring and incident response, and physical, third-party, human and
  governance risk.
- **Findings and recommendations** and **Assessment history** open their pages (below), and **Remediation
  progress** on the overview shows remediated against open findings with the overdue count.
- Threat scenarios, the remediation roadmap, risk acceptance and reports show "available in a later release".

<!-- guide-figure: guide-tea-customer-overview -->
![A customer's Threat & Exposure executive overview with numbered callouts on the residual score gauge, the score history and assessment dates, the finding and control counts, the top risks, risk by category and the section navigation](images/guides/guide-tea-customer-overview.png "Customers → a customer → Threat & Exposure.")

1. Residual risk: the final score with its band and the range it could move to once unknown and unconfirmed answers are settled.
2. Inherent and previous risk, the 30-day, 90-day and 12-month changes (“—” with no history) and the last and next assessment.
3. Open critical and high findings, overdue actions, accepted risks and the controls that are unknown or not yet verified.
4. Top risks: the items whose remediation would lower the score most.
5. Risk by category: residual risk per category (bar) with the inherent risk before safeguards (tick) and each category's weight.
6. One page per area, then findings, history, risk decisions, threat intelligence and reports.
<!-- /guide-figure -->

## Findings

A finding is a gap that needs action. The customer's findings are at `/threat-exposure/<customer>/findings/` and
the findings of every customer you can reach at `/threat-exposure/findings/`. The Customer 360 section links
the customer's list.

- With *Automated findings* on, findings are generated hourly (or with **Generate**) from stored records only:
  safeguards recorded as missing, failed, misconfigured or stale, triggered critical overrides, endpoint
  protection problems, unapproved remote access tools and critical systems confirmed unrecoverable. Unknown never
  becomes a finding. You can also record a finding by hand.
- A finding found again is updated, not duplicated; a remediated one whose condition returns is reopened.
- Statuses: New, Under review, Confirmed, Assigned, Scheduled, In progress, Awaiting customer, Awaiting vendor,
  Pending verification, Remediated, Accepted risk, False positive, Reopened.
- Actions: create a ticket, project or quote (one of each per finding, only while the PSA is on for that
  customer), assign a technician, schedule a review, request customer approval, document an exception or accept a
  risk with an expiry date (the technical score is unchanged), attach evidence and **verify remediation** (needs
  *Resolve findings*, evidence, and a source that no longer shows the condition).
- *Automated ticket creation* (off by default) opens tickets for new or reopened critical and high findings.
- Findings that mirror a gap the score already counts are never counted twice. Every action is audited.

## History

`/threat-exposure/<customer>/history/` (the **History and improvement timeline** tab next to Findings) is the
improvement timeline for customer meetings.

- With *Historical snapshots* on, daily, weekly and monthly snapshots are stored automatically. **Take a
  snapshot** adds one by hand: manual assessment, before or after remediation, quarterly business review or
  incident-related. Verifying a remediation offers an after-remediation snapshot.
- Snapshots never change. Each keeps the exact inputs and scoring model, so **Reproduce this assessment** gives
  the same scores again, and it records what changed: score, safeguards, findings opened and resolved, assets,
  evidence and policy.
- **Compare** over 7, 30 or 90 days, 6 or 12 months, or a custom range. The change is split into **security
  posture** (answers, evidence, findings) and **scoring method** (weights, bands, rules and turning the AI
  adjustment on or off), so a method change is not mistaken for an improvement.

## The MSP dashboard

**Security & Monitoring → Threat & Exposure** (`/threat-exposure/dashboard/`). Shown to MSP staff with *View
global dashboard* while the module and the *MSP risk dashboard* switch are on. Everything on it is limited to the
customers you can reach and read from stored scores and records.

<!-- guide-figure: guide-tea-dashboard -->
![The Threat & Exposure dashboard with numbered callouts on the customer table and CSV export buttons, the average residual risk, the improving and deteriorating customers, the unverified safeguards, the risk distribution, the recent significant changes, the most common gaps and the named queries](images/guides/guide-tea-dashboard.png "Security & Monitoring → Threat & Exposure.")

1. Customer table: every customer with its scores, sortable and filterable. Export CSV next to it needs the Export permission and is audited.
2. Average residual risk of the customers with a score, with its band. Customers with insufficient data are left out, never counted as 0.
3. Customers improving and deteriorating: the latest score against the score 30 days earlier. A lower score is an improvement; a scoring-method change is not counted.
4. Unverified safeguards: enabled but not verified, or still awaiting confirmation (AI suggested or reported by the customer).
5. Risk distribution: customers per band, highest risk first. Each band opens the filtered customer table.
6. Recent significant changes: customers whose score moved by the significant-change threshold or into a new band in 30 days.
7. Most common security gaps: safeguards recorded as missing, misconfigured or failed, with how many customers have each. Unknown is never a gap.
8. Queries: 19 ready-made questions. Each opens the matching customers and the records behind the match.
<!-- /guide-figure -->

- **Totals:** customers, assessed (with a score), without a current assessment, average residual risk, critical- and
  high-risk customers, improving and deteriorating customers over 30 days, critical unresolved findings, overdue
  remediation, expiring accepted risks, stale assessments, unverified safeguards and integration failures. The
  linked totals open the customer table filtered to those customers.
- **Improving and deteriorating** compare the latest score with the score 30 days earlier: a lower score is an
  improvement. A change that came with a scoring-method change is labelled and not counted.
- **Unverified safeguards** are safeguards recorded as enabled but not verified, plus positive answers still
  awaiting confirmation (AI suggested or reported by the customer).
- **Highest-risk locations** rank open gaps weighted by how important each safeguard is; no location score is
  stored.

### The customer table and saved filters

**Customer table** (or the **Customers and queries** tab) lists every customer with its industry, overall risk,
a score per category, critical findings, completeness, confidence, 30-day change, last assessment and assigned
technician. Select a column heading to sort. A category shows a number only when the customer has a score, the
category applies and enough of it is answered; otherwise it says *Insufficient data*, *Not applicable* or *Not
scored*.

- **Filter** by query, customer name, risk band, industry, change, scored or not, and technician.
- **Queries** (also on the dashboard) are 19 ready-made questions such as *Public remote desktop exposure*,
  *Missing administrative MFA*, *Missing EDR*, *Overdue restore tests* or *Unauthorized remote access software*.
  Each lists the matching customers and the records behind the match. Only confirmed gaps match; Unknown never
  does.
- **Save the filtered table as a view** with the saved views bar above the table. A saved view keeps the filters
  and query, not access: whoever opens it sees only their own customers.
- **Export CSV** (needs *Export*) downloads the table for the customers where you hold the permission. The export
  is written to the audit log before the file is sent.

## Threat Intelligence

Threat intelligence downloads public vulnerability and threat information once, keeps it in Clientst0r, and
matches it locally against what each customer runs. No customer inventory is ever sent to an intelligence
provider. It works with no RMM at all (documented assets and services count), with any of the supported RMMs, with
imports, and with several sources for one customer at the same time. Rem0te is one optional source among the
others; nothing needs it.

Four rules hold everywhere:

- **Only a deterministic match confirms.** A product identified exactly, with a version inside the affected
  range and fresh, consistent evidence, can be *Confirmed affected*. A fuzzy name match, an unknown vendor or an
  unchecked prerequisite gives at most *Potentially affected*.
- **Unknown is never "not affected".** A product with no recorded version shows as *Version unknown*; a missing
  patch level as *Patch status unknown*.
- **A confirmed vulnerability is not a compromise**, and a safeguard is not a remediation.
- **A failed or stale source never means a customer is safe.** The health page and every count say when data is
  not current.

### Turning it on

Everything is **off by default** and turning a switch off keeps the data. In **Administration → Modules →
Threat & Exposure**, the *Threat intelligence* group holds the switches:

- **Threat intelligence** — the area itself (needed by everything below).
- **Vulnerability feeds** and **Security newsfeeds** — the scheduled downloads. Each source must also be enabled
  on its own (below): enabling a source is consent to that outbound traffic.
- **Customer impact assessment** — the technology inventory and the matching against it.
- **Automatic reassessment**, **Risk score contribution**, **Remediation campaigns**, **Watchlists and
  briefings**, **Emergency notifications**, customer reports and portal visibility — each part on its own.
- **AI processing** and **AI on public advisory text** — the optional AI drafts (below).

The threat intelligence scheduled tasks are created disabled; enable the ones you use in the scheduled tasks settings.

### Sources

**Intelligence sources** (linked from the overview for holders of *Manage intelligence sources*) lists the built-in
sources (known exploited vulnerabilities, the national vulnerability database, exploit prediction scores,
ecosystem and vendor advisories, CERT advisories, newsfeeds) and any custom feed. Each one shows its licence and
terms, poll interval, rate limit and health; an optional API key is stored encrypted and never shown again.
*Run now* queues a fetch; nothing is fetched while a page loads.

### What each customer runs

The technology inventory (*Customer impact assessment*) is built from what Clientst0r already stores: documented
assets and external services, Customer 360 applications and cloud services, RMM device and software inventory of
every RMM connection, device management, network configuration backups and imports (CSV, spreadsheet, JSON or XML
through the import builder, or a REST or webhook connector). Each record keeps its source, when it was last
synchronized and until when it counts as fresh. A product name that is not in the catalog goes to the catalog's
review queue instead of being guessed.

### The Threat Intelligence pages

In the **Threat Intelligence** section of the navigation (MSP staff with *See public threat intelligence*):

- **Intelligence Overview** — key figures limited to your customers: new critical and high threats, known
  exploited, potentially and confirmed affected customers, affected assets, internet-facing items, missing
  critical patches, unverified items, overdue remediation, stale integrations and failed feeds. Every figure is a
  link to the matching list.
- **Threat Newsfeed** — threats by recency with their sources, badges and impact on your customers, or the
  headlines view.
- **CVE Explorer** — every threat with filters, sorting, saved views and an audited CSV export. A threat's page has
  tabs for customer impact, affected assets, exposure and safeguards, remediation, tickets, timeline, evidence and
  sources, and the triage actions (follow, acknowledge, investigate, assign, dismiss with a reason).
- **Customer impact** — every matched item at your customers with *why it was flagged*, the confidence, the
  evidence and what is missing.
- **Dismissed Threats**, **Watchlists** and **My Briefings** — dismissal review and personal or team watchlists.
- **Intelligence Health** — described below.

<!-- guide-figure: guide-ti-overview -->
![The Threat Intelligence overview with numbered callouts on the page navigation, the key figures, the latest threats, customer impact by status, the most affected products and the source and settings links](images/guides/guide-ti-overview.png "Security & Monitoring → Threat Intelligence.")

1. The Threat Intelligence pages: overview, live newsfeed, CVE explorer, customer impact, health and dismissals.
2. Key figures limited to your customers. Every figure opens the matching list.
3. What just happened: the latest threats with confirmed and potentially affected customers and remediation progress.
4. Customer impact by status: confirmed affected, potentially affected and version unknown.
5. Most affected products across your customers.
6. Intelligence sources, the technology catalog and inventory, the capability registry and the module settings.
<!-- /guide-figure -->

<!-- guide-figure: guide-ti-newsfeed -->
![The live threat newsfeed with numbered callouts on the filters and a threat with its badges and customer impact](images/guides/guide-ti-newsfeed.png "Security & Monitoring → Threat Intelligence → Live newsfeed.")

1. Search, relevant to my customers or all intelligence, severity and known exploited only.
2. Threats by recency with their source, severity and CVSS badges, the affected products and the impact on your customers. Follow, bookmark or open each.
<!-- /guide-figure -->

<!-- guide-figure: guide-ti-explorer -->
![The CVE explorer with numbered callouts on the saved views, the filters, Export CSV and the threat table](images/guides/guide-ti-explorer.png "Security & Monitoring → Threat Intelligence → CVE explorer.")

1. Saved views: all threats, known exploited, critical in the last 7 days, assigned to me and overdue.
2. Filters: severity, exploitation, CVSS, EPSS, first seen and sorting; More filters adds vendor, product, customer, exposure, confidence, status and more.
3. Export CSV: the filtered list, audited.
4. Each threat with confirmed and potentially affected customers, affected items, items to verify and remediation progress.
<!-- /guide-figure -->

<!-- guide-figure: guide-ti-threat -->
![A threat's page with numbered callouts on the impact summary, the section tabs, what happened, the triage actions and the triage history](images/guides/guide-ti-threat.png "Security & Monitoring → Threat Intelligence → a threat.")

1. Tabs: customer impact, affected assets, exposure and safeguards, remediation, tickets, timeline, evidence and sources.
2. What happened: the advisory summary, exploitation, ransomware use, CVSS, EPSS and whether a fix is available.
3. Triage: follow, bookmark, acknowledge, investigate or assign, for one customer or every customer. Dismissing needs a reason and is reviewed by another technician.
4. The triage history of this threat.
<!-- /guide-figure -->

Campaigns, documentation gaps, the verification queue, intelligence alerts and intelligence reports are linked from
the same area. A **remediation campaign** holds one target per affected customer, creates one staff-only ticket per
customer and threat (never one per asset, never with another customer's details) and tracks verification. Its
customer communication text is a draft: nothing is sent automatically.

<!-- guide-figure: guide-ti-campaign -->
![A remediation campaign with numbered callouts on the instructions and checklist, the progress figures, the per-customer targets and Add newly affected customers](images/guides/guide-ti-campaign.png "Security & Monitoring → Threat Intelligence → Campaigns → a campaign.")

1. Instructions and the verification checklist for every customer target.
2. Progress: customers, verified or closed, deadlines met or missed, overdue and average exposure.
3. One target per affected customer with its status, technician, assets, ticket and timeline. Acknowledge, start, verify, assign, escalate or record an exception per customer.
4. Add customers a later correlation run found affected. Once the campaign is active, Create customer tickets opens one staff-only ticket per customer and threat, never with another customer's details. Nothing is sent to customers automatically.
<!-- /guide-figure -->

### Intelligence Health

**Threat Intelligence → Intelligence Health** shows, from stored data only:

- every source with its state (*Current*, *Stale* when there was no success within three poll intervals,
  *Failing*, *Rate limited*, *Never synchronized*, *Disabled*), last successful and last attempted update, records
  imported, updated and failed, the runs and failed runs of the last seven days and the last error (stored
  redacted);
- the recent failed fetches with their HTTP status and rate limit;
- the processing backlog: queued reassessments and the oldest one, imports pending or running, unmatched products
  in the catalog review queue;
- the threat intelligence scheduled tasks with their last run and status;
- integration failures at your customers: inventory sources that failed, are disconnected or stale, and failing
  connectors;
- retention: the configured periods, and for administrators what the next runs would prune.

When any source or integration is not current the page says so at the top: threats published while a source was
down may not be matched yet, and stale inventory is treated as uncertain.

<!-- guide-figure: guide-ti-health -->
![Intelligence Health with numbered callouts on the key figures, the sources table, recent failed fetches, scheduled tasks, integration failures and retention](images/guides/guide-ti-health.png "Security & Monitoring → Threat Intelligence → Health.")

1. Current, failing, stale and rate-limited sources, queued reassessments, pending imports and unmatched products.
2. Every source with its state, last attempt, imported and updated records and the last error (stored redacted).
3. Recent failed fetches.
4. The Threat Intelligence scheduled tasks, whether each is enabled and when it last ran.
5. Retention periods and what the next retention run would prune.
<!-- /guide-figure -->

### Retention

The *Apply intelligence retention* task (`manage.py threat_intel_retention`, `--dry-run` to only count) prunes, in
batches of 500 rows so a large backlog never holds the database for long:

| What | Default | Always kept |
|---|---|---|
| Finished fetch runs | 90 days | the newest 20 of each source, and any run still in progress |
| Superseded advisory revisions | 730 days | the newest revision of each advisory |
| News items (headline and short summary only) | 365 days | items fetched within the period |
| Finished import runs and their redacted row errors | 180 days | pending and running imports |

The periods are in the module settings. Advisories, threats, customer matches (current or past), inventory,
campaigns, tickets and audit records are never pruned. Uploaded import files are removed by the import staging
retention.

### AI drafts (OPTIONAL AI)

With the install's AI switch (`psa_ai_enabled`), *AI assistance* and one of the intelligence AI switches on, a
threat's **Customer impact** tab and a campaign's customer rows link to **AI drafts** for that customer:

- with **AI on public advisory text**: *Threat summary and explanation* (plain-English and technical) and
  *Suggested remediation and verification checklist*. Only the public advisory record is sent; no customer name,
  inventory or evidence.
- with **AI processing**: *Customer impact summary*, *Missing information* and *Customer notification draft*.
  These send that one customer's matched items for the threat (status, confidence, product and version seen,
  why flagged, safeguards) and need *See assessment details* at the customer as well.

Generating needs *Draft with AI* at the customer and follows the customer's AI policy: exclusion, model profile,
budget and usage tracking, redaction and removal of stored secrets. Advisory and feed text is treated as untrusted
data, and an answer that cites a record the facts did not contain is rejected. A draft is a suggestion: it is never
sent and never confirms, dismisses, closes or changes a match, finding, ticket or score. Every draft is in the
audit log. Everything else works with AI off.

### Demonstration data

On a test or demonstration install, `manage.py seed_threat_intel_demo --enable-switches` creates seven invented
"Demo TI" customers and the synthetic advisory CVE-2099-0001 and runs the real pipeline over them:

| Customer | Where its technology comes from | Result |
|---|---|---|
| 1 | an internet-facing IIS service documented by hand | potentially or confirmed affected |
| 2, 3, 4 | IIS reported by NinjaOne, Datto RMM and Rem0te connections | confirmed affected |
| 5 | IIS in a CSV inventory import | potentially or confirmed affected |
| 6 | nginx only | not matched |
| 7 | IIS documented without a version | version unknown |

It also adds a remediation campaign with the five affected customers. The RMM connections are rows with invented
`.example.invalid` hosts and synchronization off, the demo source is disabled, and nothing is fetched or sent.
`--reset` removes it all. The same data drives the automated end-to-end acceptance test.

### Permissions

| Permission | Allows |
|---|---|
| *See public threat intelligence* | the Threat Intelligence pages and public threat data |
| *See assessment details, control states and evidence* | customers, assets, matches and evidence (customer impact), at the customers where it is held |
| *See sensitive infrastructure detail* | raw evidence on a match |
| *Confirm that a customer is affected* / *Mark a customer not affected* | manual statuses, with a reason |
| *Create and run remediation campaigns* | campaigns and their tickets |
| *Manage intelligence sources and feeds* / *Manage product mappings* | sources, credentials and catalog mappings (install-wide) |
| *Draft with AI* (OPTIONAL AI) | the AI drafts above |
| *Export assessment data* | the CSV exports (audited first) |

Every list, count and export is limited to the customers where you hold the permission.

### Troubleshooting

- **A customer that should be affected is not listed.** Check the customer's technology inventory: is the product
  there, with a version, and fresh? Is it in the catalog review queue as unmatched? Is the source current on
  Intelligence Health?
- **Everything says Version unknown.** The source reports products without versions; enable software inventory in
  the RMM connection or document the version.
- **A source is Failing or Rate limited.** The last error is on Intelligence Health and on the source page; a rate
  limited source resumes on its own after the time shown. Check the source's credential and terms.
- **Counts differ between two technicians.** Each sees only the customers where they hold the permission.

## Customers in the portal

Both are off by default.

- **Security risk** (portal menu): with *Customer-facing risk visibility* on, portal users with *View scores*
  (the built-in Customer Administrator role has it) see their own customer's final score, band, trend and
  category summary. They never see the engine score, the AI adjustment, internal notes, scopes, addresses or
  links to staff pages. With *View history* they also see the improvement timeline (final scores only).
- **Security questionnaires**: with *Customer questionnaires* on, a technician sends a questionnaire to a portal
  user from the assessment wizard. The customer answers the business profile, data and the questions a customer
  can answer, in plain choices (*Yes, in place*, *Partly*, *No*, *I don't know*). Answers are stored as reported
  by the customer, keep the score provisional and never replace a technician's or an integration's answer until a
  technician confirms them.

<!-- guide-figure: guide-tea-portal -->
![The customer portal's Security risk page with numbered callouts on the portal menu entry, the final score, the counts, risk by area and the trend](images/guides/guide-tea-portal.png "Customer portal → Security risk.")

1. Security risk in the portal menu, while Customer-facing risk visibility is on and the portal user has View scores.
2. The customer's final score and band with its range. A falling score is an improvement.
3. Findings, overdue actions, accepted risks and controls not yet confirmed. No engine score, AI adjustment or internal notes.
4. Risk by area: the category summary.
5. Trend of the final scores over the last 12 months.
<!-- /guide-figure -->

## Related

- [Customer 360](CUSTOMER_360.md): the customer page the Threat & Exposure section belongs to.
- [Security alerts and incidents](SECURITY_ALERTS_AND_INCIDENTS.md): live alerts and incident handling.
- [Roles and access](ROLES_AND_ACCESS.md): granting the permissions above.
- [Scoring reference](threat_exposure/SCORING.md) and [architecture](threat_exposure/ARCHITECTURE.md).
- Threat intelligence specification, requirement checklist and source and provider matrices:
  [docs/threat_intel/](threat_intel/REQUIREMENTS.md).
