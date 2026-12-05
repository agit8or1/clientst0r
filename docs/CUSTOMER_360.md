# Customer 360

*One place that explains a customer's whole IT environment.*

Customer 360 turns the customer page into a full profile of the customer's IT: who they are and who may ask for
what, their sites, infrastructure, domains, vendors, cloud services and applications, security and backup posture,
standards, support policy, contracts, lifecycle plans and how well all of it is documented. A technician who has
never worked for the customer can start from it.

It is not a separate application. Every section is a tab on the customer page you already use, and most sections
read the records other modules keep (assets, locations, contracts, licences, backup monitoring, website monitors,
the vault) instead of copying them. New records exist only where nothing held the information before: the business
profile, contact roles, vendor accounts, domains, facility details, infrastructure records, cloud services,
application profiles, security controls, backup and recovery plans, technology standards, support policies,
roadmap items and budget lines. Every screenshot is a capture of the application against a demo database; the
customers, people and domains in it are invented.

Customer 360 is for **MSP staff only**. Customer users never see a section, and every Customer 360 address answers
"not found" to them. It needs no integration: everything works on a standalone install, and data from an RMM,
backup monitoring, security connections or Microsoft 365 is shown only as an optional, dated extra.

**Planned, not available yet** (roadmap [Phase 116](ROADMAP.md#phase-116)): profile templates and custom sections
(116.23), customer context on the ticket page itself (116.24), per-field sync provenance and a reconciliation queue
(116.25), profile sections in the customer portal (116.26), search within one customer's profile and per-user section
visibility (116.27), spreadsheet import, export, bulk edit, REST endpoints and webhooks for the new records (116.28),
field-level change history, soft delete and approvals for verified records (116.29), OPTIONAL AI customer
intelligence (116.30), and the remaining documentation, tests and acceptance work (116.31). Parts of shipped items
are also still planned; they are named in each section below.

## Where it lives

Open a customer (**Customers → All Customers**, then the customer, or `/accounts/organizations/<id>/`). The
Customer 360 sections sit among the customer page's own tabs (Overview, Tickets, Assets, Contacts and the others);
tabs that do not fit on one line are under **More**. Existing tab links keep working.

<!-- guide-figure: guide-c360-profile -->
![The Profile tab of a customer page with numbered callouts on the section tabs, the computed counts, the business profile with its verification badge, the special support instructions, business hours, the key contacts and the customer terminology](images/guides/guide-c360-profile.png "Customer page → Profile.")

1. Customer 360 sections are further tabs on the customer page, shown only when you may see them; the rest are under More.
2. Employees as recorded; workstations, servers and locations counted from the customer's assets and locations when the page opens.
3. Verification: status, who verified the record and when, with Verify and Status for those who may edit.
4. Special support instructions from the profile. Only the support policy's critical instructions are shown on tickets.
5. Business hours: customer hours are not configured anywhere yet; MSP support hours and holidays come from their own settings.
6. Key contacts by contact role (Contact roles tab).
7. Customer terminology: the customer's own words and what they mean.
<!-- /guide-figure -->

A section appears only when you may see it **and** it can show something: it has records, or you may add the first
one. There are no placeholder tabs, and no tab exists only for an integration you have not configured.

| Tab | What it holds | Records it adds | Read | Change |
|---|---|---|---|---|
| Profile | Business profile, counts, special instructions, business hours, critical services, assigned technicians, key contacts, terminology | Profile, terms | MSP staff who may open the customer | *Edit assets* |
| Locations | Each location with its facility details and site sheet | Facility details | *View assets* | *Edit assets* |
| Infrastructure | Assets, hardware, racks, subnets, VLANs, WAN, diagrams and discovery by location; directories, VPNs, DHCP scopes, HA groups | Directory, VPN, DHCP scope, HA group | *View assets* (racks and IP data also need *View monitors*) | *Edit assets* |
| Contact roles | Structured roles and preferred channel per contact | Contact roles | MSP staff who may open the customer | *Edit assets* |
| Support policy | The versioned support policy and its checklist rules | Support policy, checklist rules | MSP staff who may open the customer | *Edit assets* |
| Domains & DNS | The domain register, discovery and findings | Domains | *View monitors* | *Edit monitors* |
| Cloud & Applications | Cloud services and application profiles | Cloud services, application profiles | MSP staff who may open the customer | *Edit assets* |
| Contracts & Licensing | Billing contracts, contract documents, licences, warranties, vendor contracts, technology budget | Budget lines | Each group under its own module's permission; budget lines need *View financial reports* | Budget lines: *View financial reports* and *Edit assets* |
| Vendors | The customer's vendor accounts | Vendor accounts | *View assets* | *Edit assets* |
| Lifecycle & Roadmap | Lifecycle findings and the technology roadmap | Roadmap items | Findings: *View assets* | *Edit assets* |
| Technology Standards | The customer's standards and the install defaults it inherits | Customer standards | *View assets* | *Edit assets* |
| Security | Security and compliance profile, exceptions, assessments | Controls, exceptions, assessments | *View assets* and *View security alerts* | Also *Edit assets* |
| Backup & DR | Backup coverage, backup plans, DR plans, restore tests | Backup plans, DR plans | *View backup monitoring* | *Manage backup connections* |

"MSP staff who may open the customer" means the customer is inside your client scope or you hold an active
membership there, the same rule as the customer page. Permissions are the role permissions of
[Roles and access](ROLES_AND_ACCESS.md), checked for that customer; superusers hold all of them. A customer outside
your reach, or a record of another customer reached through this customer's address, answers "not found", so its
existence is not confirmed. Every change is recorded in the audit log.

## Record verification

Most Customer 360 records carry the same verification details: status (**Verified**, **Pending verification**,
**Unknown**, **Not applicable** or **Missing**), who verified it and when, the source (manual, imported, synced or
discovered), confidence, an owner and how often it must be verified again. A record that was never verified is
**Unknown**, never verified. When the frequency lapses, the badge adds **Stale**.

- **Verify** confirms the record is accurate now; **Status** sets one of the other states. Both need the record's
  edit permission (the table above), and both are audited.
- Default re-verification: profile and support policy 365 days; contact roles, facility details, directories, VPNs,
  cloud services, application profiles and backup plans 180 days; DHCP scopes, HA groups, security control records
  and DR plans 365 days.
- Documents keep their own owner and review dates: verifying a document marks it reviewed.
- Domains, vendor accounts, technology standards, roadmap items and budget lines carry no verification badge.

Verification feeds the Documentation dimension of the health score and the readiness requirements (see
[Health and readiness](#health-and-readiness)).

## Profile and contact roles

**Profile** holds the doing-business-as name, industry, business type, account manager, employee count, special
support instructions and a terminology glossary. Workstation, server and location counts are worked out from the
customer's assets and locations each time the page opens; nothing is stored twice. Business-critical services are the
customer's services with high or critical criticality, and assigned technicians come from the customer's technician
preferences. **Business hours**: there is no customer-specific business-hours calendar yet, so customer hours always
read *Not configured*; the MSP support hours (ticket routing settings) and holidays are shown when they exist.

The special support instructions on the profile are shown only on the profile. Instructions that must reach
technicians on tickets belong in the support policy's technician instructions, flagged critical.

**Contact roles** gives each contact structured roles — IT decision maker, authorized requestor, billing contact,
emergency contact, purchasing approval, security and compliance, technical contact, after-hours contact — and a
preferred channel. The *Key contacts* card on the profile lists them. The documentation readiness contact-role check
reads these roles first and the job title only as a fallback.

## Support policy

**Support policy** (`/customers/360/<id>/policy/`) holds one policy per customer: support hours, SLA notes,
emergency procedure, who may request work, change approval, maintenance windows, onsite and remote access
requirements, onboarding, offboarding, provisioning and disposal procedures (linked processes and documents),
software install and purchasing approval, escalation, notification requirements and technician instructions.

<!-- guide-figure: guide-c360-policy -->
![A customer's support policy with numbered callouts on the version badge, Edit policy, the critical technician instructions, the SLA targets, who may request work, the checklist rules and the version history](images/guides/guide-c360-policy.png "Customer page → Support policy → History and checklists.")

1. The current version. Every save adds a new version; nothing is overwritten.
2. Edit policy: needs asset edit permission at the customer.
3. Technician instructions flagged Critical: shown on the customer's tickets and the new-ticket form.
4. SLA targets per priority: the default, the active contract and the customer's override, read live (minutes, response / resolution).
5. Who may request work, and the contacts holding the Authorized requestor role.
6. Checklists attached to new tickets: an approved checklist template per ticket type and / or queue.
7. History: every version with who saved it, when and what changed; earlier versions stay readable.
<!-- /guide-figure -->

- **Versions.** Saving adds a new version with who saved it, when and a "what changed" note; the previous version
  stays readable under *History*. Saving with no change adds nothing.
- **SLA.** The table shows, per priority, the priority default, the active contract's SLA matrix and the customer's
  SLA override (inherited from a parent customer), read where they live. A customer's override is set on the
  customer's **SLA overrides** page (linked from the customer edit form and from this section, for owners with the
  customer-settings permission) or in the SLA step of the onboarding wizard. A blank field there shows the value it
  inherits and where from (parent customer, contract or priority default); every change is audited. When a ticket is created, or its priority changes, its due dates come from
  the customer override first, then the contract, then the priority default, for response and resolution separately.
  A target the customer leaves blank takes the nearest parent customer's value for that target, so a child that
  overrides only the response keeps its parent's resolution.
  Every new ticket with a priority gets due dates, whatever created it (staff form, portal, e-mail, recurring
  schedules, the mobile app, alerts and the other creators). Due dates already stored are not recalculated.
- **Who may request work.** *Anyone at the customer*, or *Only authorized requestors*: the contacts holding the
  Authorized requestor role. With the second, a ticket whose requester is not one of them gets a notice.
- **Checklists attached to new tickets.** A rule maps a ticket type and / or queue to a Service Intelligence checklist
  template. A new ticket of this customer that matches gets the template's approved, active version as checklist
  steps, never twice; a later approved version is used once it is approved. Required steps block closing through the
  ticket's existing close-out rules (see [Service Intelligence](SERVICE_INTELLIGENCE.md)).

### Critical instructions on tickets

When the current policy has technician instructions flagged **critical**, or allows only authorized requestors,
MSP staff see an alert at the top of the customer's tickets. Customer users never see it.

<!-- guide-figure: guide-c360-ticket-alert -->
![The top of a ticket with numbered callouts on the critical customer instructions, the Acknowledge button, the notice that the requester is not an authorized requestor and the SLA badge](images/guides/guide-c360-ticket-alert.png "A ticket of a customer whose support policy has critical instructions and only allows authorized requestors.")

1. The customer's critical instructions from the current support policy, shown to MSP staff only.
2. Acknowledge records that you read them, per ticket and policy version.
3. The requester is not an authorized requestor: confirm with one before doing the work.
4. SLA due dates are set on every new ticket; a customer's SLA override wins over the contract and the priority default.
<!-- /guide-figure -->

- The same instructions appear on the **new-ticket form** once the customer is chosen, in the **Support policy**
  section of the Service Intelligence panel on the ticket (with change approval, maintenance windows, access and
  approval rules, and the policy checklists that apply), and in the ticket detail of the **mobile app API**
  (`support_policy`; acknowledge with `POST /api/mobile/v1/tickets/<id>/policy-ack/`).
- **Acknowledge** records that you read the critical instructions, once per ticket, policy version and technician,
  and writes an audit entry. A new policy version asks again.
- Acknowledging is optional: it never blocks working or closing the ticket.

## Locations and infrastructure

**Locations** lists the customer's locations with their facility details: shipping address, building access, parking,
office hours, onsite contacts, server room, network closets, demarc, wireless notes, emergency procedures and access
codes. Access codes are only references to vault entries, shown as links to the people the vault allows.

Each location has a **site sheet** (`/customers/360/<id>/sites/<location>/`) laid out for a phone:

<!-- guide-figure: guide-c360-site-sheet -->
![The site sheet of a location on a phone with numbered callouts on Directions, the address and hours with the verification badge, getting in, the onsite contacts with call buttons, the equipment rooms and the emergency procedures](images/guides/guide-c360-site-sheet.png "Customer page → Locations → a location's site sheet, on a phone.")

1. Directions opens the address in your maps app.
2. Street and shipping address, office hours, and the facility record's verification.
3. Building access and parking. Access codes are only links to vault entries you may open.
4. Onsite contacts with tap-to-call and e-mail.
5. Server room, network closets, demarc and wireless notes.
6. Emergency procedures. Further down: WAN circuits, racks, equipment, floor plans and photos already recorded for the site.
<!-- /guide-figure -->

Further down the sheet lists the location's WAN circuits, racks and closets, the equipment at the site (hardware
placed there, devices mounted in its racks and asset ↔ location relationships), floor plans and the photos already
stored for the site. Each part that lives in another module keeps that module's permission (racks and IP data need
*View monitors*, diagrams *View documents*). The location page in Locations lists the same equipment. Planned:
uploading new equipment photos from the sheet, and Service Intelligence visit preparation and the mobile app reading
the sheet.

**Infrastructure** groups the existing assets, hardware, racks, subnets, VLANs, IP addresses, WAN circuits, diagrams
and network discovery results by location, per site and for the whole customer, and adds four records: directory
environments (Active Directory or Entra), VPN and private links, DHCP scopes and high-availability groups.
Subnets can be linked to a location: **Link subnets to sites** proposes a link only when a subnet's location text
equals the name of exactly one of the customer's locations, shows a preview first and links nothing else. Planned:
RMM and network integrations filling the new records.

## Domains & DNS

**Domains & DNS** is a register of the customer's domains: ownership, registrar and account, registration and expiry,
auto-renew, DNS host and nameservers, DNSSEC, website host, developer, maintainer, CMS and version, CDN, TLS
provider, e-mail host and filtering, documented SPF, DKIM selectors, DMARC and MTA-STS, marketing and delivery
platforms, responsible parties, notes and a vault reference. It links the existing website monitors and expiration
records (**Link existing monitors**) instead of copying them. Internal names (`.local`, `.internal`, `.lan` and
similar) can be recorded with *Internal name* ticked; they are never looked up.

<!-- guide-figure: guide-c360-domain -->
![A domain in the Domains & DNS register with numbered callouts on Check now, the expiry and discovery cards, the findings, a discovered value that differs from the documented one, its Accept button and the discovery sources](images/guides/guide-c360-domain.png "Customer page → Domains & DNS → a domain.")

1. Check now runs discovery once, within a short time limit; otherwise the scheduled task checks opted-in domains once a day.
2. Registration and certificate expiry with where each date comes from (amber or red within the same warning windows as the findings), and when discovery last ran and last succeeded.
3. Findings from the documented record and the latest successful discovery: expiry, SPF, DMARC, DKIM, DNSSEC, nameservers, MTA-STS, certificate.
4. A discovered value that differs from the documented one. Discovery never overwrites what you documented.
5. Accept copies the discovered value into the documented record (audited).
6. Each source (public DNS, RDAP, TLS) with its last attempt and last success; a failed source is never shown as healthy.
<!-- /guide-figure -->

**Discovery** is off per domain until someone with *Edit monitors* switches it on in **Edit**. It then reads:

- **RDAP**: registrar, registration and expiry dates, status, nameservers and DNSSEC delegation;
- **public DNS**: NS, MX, SPF (with its DNS lookup count), DMARC, MTA-STS and the DKIM selectors you documented;
- **the TLS certificate**: from a linked website monitor when it has a fresh reading, otherwise one bounded handshake.

Results are stored as dated observations **beside** the documented values, never over them. *Documented and
discovered* highlights differences; **Accept** copies one discovered value into the documented record and is
audited. A source that failed or timed out is shown as failed or unavailable, never as healthy, and its findings are
neither raised nor cleared until it answers again.

**Findings**: registration or certificate expiry within the warning window (Administration settings for domain and
SSL expiry warnings; the expiry badges on the domain list and page use the same windows), an invalid certificate, a domain that does not exist in public DNS, missing or multiple SPF
records, SPF that allows all senders or needs too many lookups, missing DMARC or DMARC `p=none`, a documented DKIM
selector with no key, broken DNSSEC, nameservers that differ from the documented ones, and an MTA-STS policy that
does not match.

**The scheduled task** *Customer Domain Discovery and Findings* (Administration → Automation → Task Scheduler, every 60 minutes,
on by default) checks each opted-in domain about once a day, at most 50 per run, oldest first, then re-evaluates the
findings of every domain and e-mails new ones once — to superusers and the customer's administrators and owners who
are MSP staff, never to customer users. Expiry e-mails go through the existing expiry notifications and are skipped
when a linked expiration record or website monitor already covers the date. **Check now** on a domain runs the same
discovery once, within 10 seconds, at most once a minute. Nothing is looked up while a page loads. Public DNS needs
the `dnspython` package (in `requirements.txt`); without it DNS is recorded as unavailable and RDAP and the certificate
still run.

## Vendors

**Vendors** lists the customer's vendor accounts: the vendor (from the install-wide vendor catalog, which now has
categories such as ISP, registrar, VoIP, cloud, backup, cyber insurance and line-of-business), services, account
number, the customer's primary, technical and authorized contacts, the vendor's contacts, support phone and e-mail,
portal, SLA, escalation, billing responsibility, contract dates, renewal terms and notice, linked locations, assets
and services, and a vault reference for the credential (only the entry's title is ever shown, and only to people the
vault allows). An active account with a contract end date gets an expiration record, so renewals reach the existing
Expirations page, dashboard and expiry e-mails. WAN circuits can name their ISP account. **Shared catalog** shows the
customer accounts held with each vendor across the customers you may see.

## Cloud & Applications

**Cloud services** per platform (Microsoft 365, Google Workspace, Azure and others): tenant or organization id,
admin portal, administrators, reseller, authentication method, backup coverage and provider, data residency,
dependencies, renewal and billing cycle, documents and a vault reference. They link to the existing licence
subscriptions and Microsoft 365 connections. Seat counts, and unused or redundant licence hints, appear only from
synced licence data and say when it was synced; renewals reach the Expirations page.

**Applications** are profiles on the customer's existing services: version, vendor account, department, business
owner, hosting, servers and databases it runs on, other applications it needs, locations, licence, support contacts,
documents and KB articles, recovery procedure, update and compatibility requirements, backup requirements, known
issues and vault references. **Outage impact** lists what an outage of the application touches, from recorded links only.

## Contracts & Licensing

One section over records that live elsewhere, each shown under its own module's permission and linked to it:
billing contracts, contract documents (totals only with the contracts pricing permission), licences and
subscriptions, asset warranties and vendor contract dates. A banner lists everything ending or renewing within 90
days.

<!-- guide-figure: guide-c360-finance -->
![The Contracts & Licensing tab of a customer page with numbered callouts on the renewals banner, billing contracts, contract documents, licences, warranties, vendor contracts and the technology budget](images/guides/guide-c360-finance.png "Customer page → Contracts & Licensing.")

1. Everything ending or renewing within 90 days.
2. Billing contracts, then contract documents; each group is shown only under its own module's permission.
3. Licences and subscriptions from the licensing module.
4. Asset warranties: expired and ending within 90 days.
5. Vendor contract dates from the customer's vendor accounts.
6. Technology budget lines by fiscal year and quarter, only with the view financial reports permission.
<!-- /guide-figure -->

**Technology budget** lines (planned purchases, approved expenditures and capital items) are kept per fiscal year
and quarter, with a status (planned, approved, purchased, cancelled) and links to a quote, requisition or roadmap
item. They are financial records: without the *View financial reports* permission ("Profitability, effective rate,
revenue leakage, margin analytics"; Owner and Admin roles hold it, Editor and Read-Only do not) nothing about budget
lines is shown, and the budget pages answer "not found". Changing them also needs *Edit assets*. Lines are archived,
never deleted.

## Lifecycle & Roadmap

**Lifecycle findings** are worked out from the asset records each time: end of life (the vendor's date, or purchase
date plus expected lifespan) passed or approaching, out of vendor support, warranty expired or expiring, age (when
age warnings are on in settings), and unsupported operating systems from a dated list of Windows, Windows Server,
Ubuntu, CentOS and Debian releases and their publisher's end-of-support date (only a date already passed raises a
finding). Replaced assets raise none.

<!-- guide-figure: guide-c360-lifecycle -->
![The Lifecycle & Roadmap tab of a customer page with numbered callouts on the lifecycle findings, Add to roadmap, a finding already on the roadmap, Add roadmap item and the roadmap items](images/guides/guide-c360-lifecycle.png "Customer page → Lifecycle & Roadmap.")

1. Lifecycle findings worked out from the asset records: end of life, end of support, warranty, age and unsupported operating systems.
2. Add to roadmap starts a roadmap item from the finding.
3. A finding that is already on the roadmap.
4. Add roadmap item: priority, target quarter or date, estimate, status and linked assets.
5. Open roadmap items. Open one to turn it into a draft quote or a planned budget line.
<!-- /guide-figure -->

**Roadmap items** have a priority, target year and quarter or date, estimated cost, status (proposed, approved,
scheduled, done, declined), category, linked assets and the finding they came from. On an item's page,
**Conversions** offers:

- **Create draft quote** — a draft quote for the customer with one line at the estimate, for people who may draft
  quotes there (PSA on, *Manage the sales pipeline*);
- **Add to budget** — a planned budget line with the estimate, category and target period (financial permission).

Nothing converts by itself: each conversion is a button press, linked both ways and audited. Conversion to an
opportunity, project, ticket, requisition or customer approval, and a customer-facing roadmap, are planned.

## Technology Standards

Per category (computers, servers, firewalls, switches, access points, printers, operating systems, backup, endpoint
security and the others): preferred, approved and prohibited manufacturers and models (linked to the hardware catalog
and price book where possible), minimum specifications, standard configuration, budget guideline, warranty
requirement, replacement lifecycle, approved distributors, whether purchases need approval, and exceptions with
reasons. **Install defaults** (`/customers/360/standards/defaults/`, editable by superusers and holders of *Manage
organization settings*) apply to every customer; a customer can **Customize** a category, which replaces the default
for that category as a whole, and **Revert to install default**.

Quote lines, requisition and purchase-order lines and ticket kit items that conflict with the customer's standards
show a warning: prohibited, not approved, below the minimum specification, or missing the required warranty. An
unknown product only warns. Someone with *Approve purchase requisitions* at the customer can accept a conflict with a
justification, which is audited. Where a category requires approval, an open conflict must be accepted before the
quote is sent or the requisition submitted; saving is never blocked.

## Security

The **Security** tab keeps five things apart for each of 23 control areas (EDR / antivirus, MFA, conditional access,
patch management, e-mail security, cyber insurance and regulatory requirements and the others): the required
policy and where it comes from, what is documented as configured, what integrations observe, verified compliance,
and the reading derived from them.

<!-- guide-figure: guide-c360-security -->
![The Security tab of a customer page with numbered callouts on the counts, the required policy, documented configuration, observed, verified compliance and reading columns](images/guides/guide-c360-security.png "Customer page → Security.")

1. Controls verified compliant, unknown, and gaps.
2. Required policy: required, recommended or not required, and where the requirement comes from.
3. Documented / configured: what is recorded as set up, by whom and from which source.
4. Observed: read-only data from integrations Clientst0r already holds, with its time. Here the security connection has never synced, so the reading is stale, not healthy.
5. Verified compliance: the result, who verified it, when, and the evidence. Verifications expire.
6. Reading: only Verified compliant counts as compliant. Below it, the record's own verification badge.
<!-- /guide-figure -->

- **Observed** is built when the page opens from data Clientst0r already holds — security vendor connections, SIEM
  webhooks, RMM device data, Microsoft 365 conditional access and device compliance, software policies — with its
  source and time. Nothing is called. Without such data the area says *No integration data*.
- **Verify** on a row records a compliance verification (compliant, partly compliant or not compliant) with evidence;
  it expires after its validity period. The record's own verification badge, under the reading, is the general
  record verification described above and is separate from compliance.
- Only **Verified compliant**, while the verification has not expired, reads as compliant. Unknown, configured-only,
  observed-only and expired controls never do.
- **Approved exceptions** need a reason and an expiry date and can be revoked; **Assessment history** keeps internal
  reviews, third-party assessments, penetration tests, insurance questionnaires and audits.

## Backup & DR

<!-- guide-figure: guide-c360-backup -->
![The Backup & DR tab of a customer page with numbered callouts on the coverage summary, a system not in any backup plan, a system with stale backup data, the backup plans, the disaster recovery plan with RTO and RPO, and the restore tests](images/guides/guide-c360-backup.png "Customer page → Backup & DR.")

1. Servers and critical systems, and how many have confirmed backup coverage.
2. Not in any active backup plan.
3. In a plan, but backup monitoring has no successful backup within the plan's frequency: stale, never covered.
4. Backup plans: schedule, retention, offsite, immutable, encrypted and the systems they protect.
5. Disaster recovery plans: location, activation, emergency contacts, and recovery order, RTO and RPO per system.
6. Restore tests, kept in the backup monitoring history.
<!-- /guide-figure -->

**Systems without confirmed backup coverage** checks the customer's servers and storage, systems listed in a DR
plan, and assets a high or critical service depends on. Coverage is **confirmed** only when an active backup plan
lists the system and, where backup monitoring has a job for it, the latest job succeeded within the plan's expected
frequency on fresh data. Older monitoring data, or a connection that stopped reporting, is **stale**, never covered.
A plan with no monitoring data confirms coverage by itself and says so. Backup monitoring is optional.

**Backup plans** record the provider, schedule, expected frequency, retention, offsite copy, immutability,
encryption, replication and the protected systems. **Disaster recovery plans** record the DR location, activation
criteria, procedure and business continuity documents, emergency contacts, and per system the recovery order, RTO
and RPO. **Restore tests** recorded here go into the backup monitoring restore history, with the system, plan,
duration and evidence.

## Health and readiness

**Customer health score** ([Client health](CLIENT_HEALTH.md)). Customer 360 adds a **Documentation** dimension
(default weight 10) and signals to existing dimensions:

| Dimension | Signal | Weight |
|---|---|---|
| Technical | Domain registrations, TLS certificates, Unsupported hardware, Unsupported operating systems, Vendor and cloud renewals | 1 each |
| Security | DNS and e-mail findings | 1 |
| Security | Required security controls (required controls not verified compliant) | 2 |
| Backup | Backup coverage | 2 |
| Documentation | Documentation readiness | 2 |
| Documentation | Profile completeness (profile, key contact roles, domains, vendor accounts, facility details, ISP accounts, cloud services, backup and DR plans, security requirements) | 2 |
| Documentation | Verified records, Verification freshness | 1 each |

Every signal lists the records behind it. Nothing to score is Unknown, never healthy; a signal whose data comes
from a module that is switched off is skipped. *Unsupported operating systems* scores the assets whose OS name and
version name a release in the lifecycle release table (Lifecycle & Roadmap): a release past its publisher's end of
support scores 0, one whose support ends within 180 days 50, one still supported 100. Assets without OS text, or
naming a release the table does not know (Windows 11, whose servicing ends per feature version and edition, and
macOS, which has no published end-of-support date), are not scored: they are listed or counted in the explanation.

**Documentation readiness** ([Documenting customers](msp-documentation.md)) gains six requirement kinds for
standards: *domains documented* (with chosen fields), *ISP account for every WAN circuit*, *records verified and
current*, *recovery plan for critical systems*, *security profile reviewed* and *support policy present* (a current
support policy version; optionally verified and not overdue, and with chosen policy fields filled in). Gaps show their verification state
(verified, stale, pending, unknown, missing or not applicable); existing exceptions apply. Planned: scope by industry
or agreement, and tickets or notifications when critical documentation is missing.

## Who can do what

Role permission names, with their keys: *View assets* (`assets_view`), *Edit assets* (`assets_edit`), *View
monitors* (`monitoring_view`), *Edit monitors* (`monitoring_edit`), *View security alerts* (`security_alerts_view`),
*View backup monitoring* (`view_backup_status`), *Manage backup connections* (`manage_backup_integrations`), *View
financial reports* (`reports_view_financial`), *Manage the sales pipeline* (`crm_manage_pipeline`), *Approve purchase
requisitions* (`procurement_approve_pr`), *Change organization settings* (`org_manage_settings`).

| Action | Who |
|---|---|
| See any Customer 360 section | MSP staff who may open the customer; customer users never |
| Change profile, contact roles, locations, infrastructure, vendors, cloud, applications, support policy, roadmap, customer standards | *Edit assets* at the customer |
| See / change domains, Check now, Accept, link monitors | *View monitors* / *Edit monitors* |
| See / change the security profile | *View assets* and *View security alerts* / plus *Edit assets* |
| See / change backup and DR | *View backup monitoring* / *Manage backup connections* |
| See / change budget lines | *View financial reports* / plus *Edit assets* |
| Create a draft quote from a roadmap item | PSA on for the customer and *Manage the sales pipeline* |
| Accept a standards conflict | *Approve purchase requisitions* at the customer |
| Install-wide technology standards | Superusers and *Change organization settings* |
| Verify a record | The record's edit permission (documents: their own edit rule) |
| Acknowledge critical instructions | MSP staff who may open the ticket |

## Related guides

- [Tickets, dispatch and projects](TICKETS.md): SLA due dates, critical instructions and policy checklists on tickets.
- [Service Intelligence](SERVICE_INTELLIGENCE.md): checklist templates and closure requirements.
- [Client health](CLIENT_HEALTH.md): how the health score is built.
- [Documenting customers](msp-documentation.md): documentation readiness standards.
- [Backup monitoring](BACKUP_MONITORING.md): backup jobs and restore tests.
- [Quotes and licensing](QUOTES_AND_LICENSING.md) and [Procurement](PROCUREMENT.md): where standards warnings appear.
- [Roles and access](ROLES_AND_ACCESS.md): the permissions named on this page.
