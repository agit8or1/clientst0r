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
application profiles, phone systems, phone numbers and trunks, security controls, physical security systems, backup
and recovery plans, technology standards, support policies, roadmap items and budget lines. Every screenshot is a capture of the application against a demo database; the
customers, people and domains in it are invented.

Customer 360 is for **MSP staff only**. Customer users never see a section, and every Customer 360 address answers
"not found" to them. It needs no integration: everything works on a standalone install, and data from an RMM,
backup monitoring, security connections or Microsoft 365 is shown only as an optional, dated extra.

**Planned, not available yet** (roadmap [Phase 116](ROADMAP.md#phase-116)): profile templates and custom sections
(116.23), per-field sync provenance and a reconciliation queue
(116.25), profile sections in the customer portal (116.26), favourites and quick actions
(116.27; search within one customer and choosing your tabs are available),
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
| Phone systems | Phone systems, numbers and DIDs, trunks and circuits, call flow, E911 warnings | Phone systems, numbers, trunks | *View assets* | *Edit assets* |
| Contracts & Licensing | Billing contracts, contract documents, licences, warranties, vendor contracts, technology budget | Budget lines | Each group under its own module's permission; budget lines need *View financial reports* | Budget lines: *View financial reports* and *Edit assets* |
| Vendors | The customer's vendor accounts | Vendor accounts | *View assets* | *Edit assets* |
| Lifecycle & Roadmap | Lifecycle findings and the technology roadmap | Roadmap items | Findings: *View assets* | *Edit assets* |
| Technology Standards | The customer's standards and the install defaults it inherits | Customer standards | *View assets* | *Edit assets* |
| Security | Security and compliance profile, exceptions, assessments | Controls, exceptions, assessments | *View assets* and *View security alerts* | Also *Edit assets* |
| Backup & DR | Backup coverage, backup plans, DR plans, restore tests | Backup plans, DR plans | *View backup monitoring* | *Manage backup connections* |
| Physical security | Door access control with doors and readers, video surveillance with cameras, intrusion alarms | Access control systems, doors, video systems, cameras, alarm systems | *View assets* | *Edit assets* |

"MSP staff who may open the customer" means the customer is inside your client scope or you hold an active
membership there, the same rule as the customer page. Permissions are the role permissions of
[Roles and access](ROLES_AND_ACCESS.md), checked for that customer; superusers hold all of them. A customer outside
your reach, or a record of another customer reached through this customer's address, answers "not found", so its
existence is not confirmed. Every change is recorded in the audit log.

### Searching a customer

The search box above the customer page's tabs searches that one customer's Customer 360 records: profile and
terminology, contact roles, support policy, facility details, domains, host names and hosting services, cloud
services and application profiles, phone systems, numbers and trunks, vendor accounts, roadmap items, standards
overrides, security controls, backup and DR plans, and physical security systems, doors, cameras and alarms. Type at
least two characters; matching ignores case.

- Results are grouped by section. Each shows the record type, a link to the record (or to its section when the record
  has no page of its own) and the matching text with the match highlighted. **Open section** opens the section tab.
- Only sections you may open are searched, by the same rule as the section tab in the table above, and only this
  customer's records. The box is shown when at least one searchable section is visible to you.
- Passwords, PINs, alarm codes and other vault entries are never searched or shown, nor are account numbers.
  Archived records are left out.
- Each section type lists at most eight matches; when more match, the section says so: refine the search.

### Choosing your tabs

**More → Choose tabs** on the customer page lists the Customer 360 sections you can see for that customer. Untick
the ones you rarely use: they move from the tab strip to the **More** menu on every customer page, for you only.
Nothing is hidden from anyone else, no record changes, and a section opened from More (or a link) shows as a tab
while it is open. Tick it again to bring the tab back.

### Folding cards

Every card on the customer page (Overview and each Customer 360 tab) folds away: click its title, or the chevron
next to it when the title holds a badge or button. Folded cards stay folded on every customer in this browser until
you open them again; nothing is hidden from anyone else. Keyboard users reach the title with Tab and fold it with
Enter or Space.

The **Quick actions** row under the customer's name adds three Customer 360 actions next to Create ticket, Add contact and the others: **Call** the customer's main number (a phone link, so it dials on a phone), **Site sheet** (the primary location's site sheet, or the only location's; with several locations and none primary it opens the Locations tab as **Site sheets**) and **Support policy**. Each appears only when you can see the tab it opens.

Site sheets and the phone system, vendor account, cloud service, application and roadmap item pages can be starred with the star in the top bar, and appear under **Favorites** and **Recent** (and in the Ctrl+K palette) like tickets and documents. Each entry is checked again every time the menu opens, with the same rules as the page, so a deleted record or a lost permission drops it from the list.

### Editing a field in place

On the **Profile** tab, users who can edit the customer see a pencil next to Doing business as, Industry, Business
type, Account manager, Employees and Special support instructions. Click it, change the value and press **Save**;
click the pencil again to cancel. Only that field changes, the change is audited, and if someone else changed the
same field since the page was loaded the save is refused so their value is not overwritten. **Edit** on the card
still opens the full form.

The customer page and every Customer 360 tab work at phone width (checked at 390 px): cards stack, tabs that do not fit move to **More**, the
quick actions scroll sideways, and nothing runs off the screen.

## Record verification

Most Customer 360 records carry the same verification details: status (**Verified**, **Pending verification**,
**Unknown**, **Not applicable** or **Missing**), who verified it and when, the source (manual, imported, synced or
discovered), confidence, an owner and how often it must be verified again. A record that was never verified is
**Unknown**, never verified. When the frequency lapses, the badge adds **Stale**.

- **Verify** confirms the record is accurate now; **Status** sets one of the other states. Both need the record's
  edit permission (the table above), and both are audited.
- Default re-verification: profile and support policy 365 days; contact roles, facility details, directories, VPNs,
  cloud services, application profiles, hosting services and backup plans 180 days; host names 365 days; DHCP scopes, HA groups, security control records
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
6. Checklists attached to tickets: an approved checklist template per ticket type and / or queue.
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
- **Checklists attached to tickets.** A rule maps a ticket type and / or queue to a Service Intelligence checklist
  template. A new ticket of this customer that matches gets the template's approved, active version as checklist
  steps, never twice; a later approved version is used once it is approved. An open ticket whose type or queue is
  changed so that it matches a rule gets that checklist too; steps already on the ticket stay, and a closed ticket
  gets nothing new. Required steps block closing through the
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

### Customer context and documentation proposals on tickets

- The Service Intelligence panel on a ticket has a **Customer context** section for MSP staff: the customer's profile
  summary, scheduled maintenance, vendor support for the affected assets, the standards that apply to them and any
  deviations, critical services and applications that depend on them, known problems with their workarounds, and
  related documents. Each part follows its own module permission and the customer scope; it loads when the panel
  opens and works with AI switched off.
- **Propose documentation update** (in the resolution box of a resolved ticket) proposes a change to a Customer 360
  record, a document or a vendor account, or new documentation; the reason starts from the resolution summary. The
  proposal goes to **Approvals**. The reviewer needs edit permission on that record and cannot review their own
  proposal; it is decided once. The ticket and the proposal link to each other, the ticket gets a note at each step,
  and every step is audited. Approving records the decision; the reviewer then changes the record itself. A
  customer's proposals are listed at `/customers/360/<id>/doc-proposals/`. A Customer 360 record with proposals
  awaiting review shows **N pending proposals** beside its verification badge, and a vendor account or document shows
  it beside its title; the link opens those proposals. Only staff who can see the customer's Customer 360 records see
  it.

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
*View monitors*, diagrams *View documents*). The location page in Locations lists the same equipment. An onsite
[visit sheet](SERVICE_INTELLIGENCE.md#the-visit-sheet-on-a-phone) shows the site's building access, parking, office
hours, equipment rooms, emergency procedures, onsite contacts and access-code vault links, with a link to the full
site sheet, to anyone who may read the customer's sites.

**Site photos.** Under Photos on the site sheet, anyone who may edit the customer's sites (*Edit assets*) and holds
*View files* and *Upload files* can add equipment and site photos (JPEG, PNG, WebP or GIF, up to 15 MB, ten at a time,
40 per site) with an optional caption; on a phone the file picker offers the camera. Each photo is decoded and saved
again, which removes its metadata, including the phone's location. Photos belong to the customer whose sheet they
were added on, so a location shared by several customers keeps each customer's photos apart. They are shown to MSP
staff with *View assets* and *View files* for the customer; deleting one needs *Delete files*. Adding and deleting
are written to the audit log.

**The site sheet for the mobile app and integrations.** The same sheet is available as data:
`GET /api/mobile/v1/organizations/<id>/sites/` lists the customer's locations and
`GET /api/mobile/v1/organizations/<id>/sites/<location>/` returns the sheet (facility details, onsite contacts with
phone numbers, access codes as vault references, equipment, WAN circuits, racks, floor plans and diagrams) to MSP
staff signed in to the app, with the same permissions as the page; through API keys the same data is at
`/api/customer360/site-sheets/`. The mobile app's own screen for it ships with the app, which is built separately.

**Infrastructure** groups the existing assets, hardware, racks, subnets, VLANs, IP addresses, WAN circuits, diagrams
and network discovery results by location, per site and for the whole customer, and adds four records: directory
environments (Active Directory or Entra), VPN and private links, DHCP scopes and high-availability groups.
Subnets can be linked to a location: **Link subnets to sites** proposes a link only when a subnet's location text
equals the name of exactly one of the customer's locations, shows a preview first and links nothing else.
**Configuration backups** lists, per site and for the whole customer, every network device (switch, router, firewall,
access point and similar) and every other asset that has a stored configuration: when its latest configuration was
captured and how, when it was last confirmed unchanged (flagged when that is more than seven days ago), its drift
result and whether an approved baseline exists. Devices without any backup are marked. The list shows times and
drift only, never the configuration text; opening a device goes to Configuration Backups, which keeps its own rule
for reading configurations (*View passwords*). The section is hidden while the Configuration Backups or Monitoring
module is switched off.

**Filled from integrations.** Integrations you already use fill these records from the data their own sync keeps,
with no extra call to the provider: an RMM device's site places its asset at the customer location with exactly that
name, and the Windows domain RMM devices report they are joined to becomes an Active Directory directory; a UniFi
controller's networks with a DHCP server become DHCP scopes and its site-to-site, remote-user and client VPN networks
become VPN connections (at the location named like the controller site, linked to the IPAM subnet when one matches);
a customer's own Microsoft 365 connection becomes its Entra tenant with the tenant ID and primary domain. This runs
after each RMM, UniFi and Microsoft 365 sync, and on demand with **Fill from integrations** on the Infrastructure page
(*Edit assets*; shown only when an integration is configured for the customer). Platform-owned connections fill a
customer only through their own customer mapping. A record created this way and later deleted by a person is not
created again. Each filled record shows which integration it came from and when it last synced. Nothing reports
high-availability groups, so those stay manual.

### Sync review (provenance and reconciliation)

Every value an integration reports for a documented field is recorded with its source and last sync time: RMM
hardware fields of assets (serial number, manufacturer, model, host name, IP and MAC address, operating system, CPU,
memory, storage), an asset's location, and the fields of directories, DHCP scopes and VPN connections filled as
above. Empty fields are filled, and a field keeps following its source while it still holds the value that source
wrote. A reported value that differs from what a person entered, or from a value someone verified, is never applied:
it goes to **Sync review** (Infrastructure → **Sync review**, `/customers/360/<id>/reconciliation/`), which shows
the record, the documented and the reported value, the source and the last sync. With *Edit assets*:

- **Accept** writes the reported value (accepting a location moves the asset there);
- **Keep documented** keeps the current value; the same reported value is not proposed again, a different one is;
- **Always keep** stops that source proposing changes to the field until **Resume proposals**.

Accepting or keeping marks the field verified, so later changes from the source are proposed rather than applied; a
verified record (the Verify badge) is treated the same way. Every decision is written to the audit log. The
**All synced fields** filter lists every recorded value with its source and last sync time. Through the API the
same data is read-only at `/api/customer360/field-provenance/`.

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

### Host names and hosting services

The Domains & DNS pages have three tabs: **Domains**, **Host names** and **Hosting services**.

**Host names** list the customer's individual names (FQDNs) such as `www.example.com`, `mail.example.com`,
`vpn.example.com` or `dc01.corp.local`: purpose (website, mail, remote access / VPN, portal, API, autodiscover,
single sign-on, application, other), public or internal, what it points to (IP addresses or a CNAME target, as
documented), what serves it (an asset, a hosting service, a cloud service or a line-of-business application of the
same customer), the TLS certificate provider and expiry, the customer contact who owns it, who maintains it, notes
and a verification badge. A pasted URL is reduced to its host name; IP addresses and wildcards are refused. A name
under one of the customer's registered domains is linked to that domain automatically (the longest match wins, so
`www.shop.example.com` links to `shop.example.com` when both are registered). Internal names (`.local`, `.corp`,
single labels and the like) are always marked internal; a public-looking name can be marked internal too (split DNS).

<!-- guide-figure: guide-c360-hostnames -->
![The Host names list of a customer with numbered callouts on the Domains, Host names and Hosting services tabs, an internal host name, a host name linked to its registered domain, what serves a name, and a certificate expiry badge](images/guides/guide-c360-hostnames.png "Customer page → Domains & DNS → Host names.")

1. Domains & DNS has three tabs: Domains, Host names and Hosting services.
2. Internal names are always marked internal and are never looked up.
3. A public name under one of the customer's registered domains is linked to that domain automatically.
4. What serves the name: an asset, a hosting service, a cloud service or an application of the same customer.
5. Certificate expiry from a website monitor that checks the host, otherwise the documented date; amber within the SSL expiry warning window.
<!-- /guide-figure -->

When a website monitor of the customer already checks a URL on the host, the host name shows that monitor, its
status and the certificate expiry it read; nothing is checked twice. Otherwise the certificate badge uses the
documented expiry. Badges use the SSL expiry warning window.

**Check DNS** on a public host name reads A, AAAA and CNAME once, with the same bounded resolver and time limit as
the domain discovery, at most once a minute, when someone with *Edit monitors* presses it. A host name under a
domain with discovery switched on is also checked by the hourly *Customer Domain Discovery and Findings* task, once a
day; nothing is looked up while a page loads. The answer is stored with its time beside the documented
*points to* value and never overwrites it; **differs** marks a different answer, and a failed, timed-out or
unavailable check is shown as such, never as healthy. Internal and archived host names are never looked up.

<!-- guide-figure: guide-c360-hostname -->
![A host name page with numbered callouts on Check DNS, the certificate card, the website monitors card, and the documented value beside the discovered answer marked as differing](images/guides/guide-c360-hostname.png "Customer page → Domains & DNS → Host names → a host name.")

1. Check DNS reads A, AAAA and CNAME once, at most once a minute, when someone with Edit monitors presses it; names under a domain with discovery on are also checked daily.
2. The certificate expiry and where it comes from.
3. A website monitor of the customer that already checks a URL on the host, with its status; nothing is checked twice.
4. The documented points-to value and the last answer with its time. The answer never overwrites the documented value; differs marks a different answer, and a failed check is shown as failed.
<!-- /guide-figure -->

**Hosting services** record shared web hosting, managed WordPress, VPS, dedicated servers, colocation, app
platforms and e-mail hosting: the provider (one of the customer's vendor accounts), plan, account id, control panel,
the admin login as a vault reference (only the entry's title is shown, and only to people who may see it), server or
IP, data center or region, renewal date, auto-renew and renewal warning (days), who backs it up and how (with links to the customer's backup
plans), the domains it hosts, the customer contacts, the provider's support contact, notes and a verification badge.
Its host names are the ones whose *Hosting service* is set to it. Renewal badges use the same states and warning
window as domain expiry, and the Domains & DNS panel on the customer page counts renewals that are due or overdue.
A hosting service with a renewal date gets an expiration record, so the renewal appears on the Expirations page and
the dashboard, is e-mailed by the *Domain Expiry Check* task once inside the service's renewal warning (30 days
unless set) and again when it lapses, and counts in the *Vendor, cloud and hosting renewals* health signal. Archiving
the service or clearing its date removes the record.

<!-- guide-figure: guide-c360-hosting -->
![A hosting service page with numbered callouts on the verification badge, the renewal card with its e-mail warning, the provider vendor account, the admin login shown as a vault reference, and the linked domains and host names](images/guides/guide-c360-hosting.png "Customer page → Domains & DNS → Hosting services → a hosting service.")

1. Who last verified the record and when; Verify records a new check, the status menu marks it outdated or wrong.
2. The renewal badge uses the domain expiry states; the service is e-mailed the set number of days before renewal (30 unless changed) and again when it lapses.
3. The provider is one of the customer's vendor accounts, with its account number and support details.
4. The admin login is a vault reference: only the entry's title is shown, and only to people who may see it.
5. The domains it hosts and the host names whose Hosting service is set to it.
<!-- /guide-figure -->

Host names and hosting services follow the domain register's permissions (*View monitors* / *Edit monitors*), are
archived rather than deleted and every change is audited.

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

## Phone systems

**Phone systems** records how the customer's phones work, without connecting to the phone system itself: nothing
is read from or sent to a PBX or carrier. It links to records that already exist instead of repeating them.

- **Phone system**: name, platform (hosted / cloud PBX, on-premises PBX, hybrid, Teams Phone, other), product and
  version, the provider as one of the customer's vendor accounts (its support contacts, support phone, contract end
  and renewal are shown from the account), admin portal, the admin login as a vault reference, the locations it
  serves, PBX and gateway hardware as links to existing assets, handsets as linked assets and/or a count of endpoints
  that are not inventoried, and notes.
- **Call flow**, as text: business-hours, after-hours and holiday routing, the auto attendant / IVR menu, ring groups
  and queues, and voicemail and voicemail-to-email delivery.
- **Numbers**: the number, type (main, DID, toll-free, fax, E911 callback), what it rings (department, user, ring
  group, auto attendant), the carrier as a vendor account, porting status and date, the porting PIN as a vault
  reference, and the **E911 / emergency address** as one of the customer's locations. A phone system can name a
  **default E911 / emergency address**: its numbers without an address of their own use it, marked *(system
  default)*, and a number's own address always wins. A number with neither is flagged on the section, the phone
  pages and when it is saved; toll-free numbers are inbound only and are not flagged. The same number written differently (spaces, brackets, dashes) cannot be recorded twice.
- **Trunks and circuits**: SIP trunk, PRI or POTS lines with the carrier account, channel count, location, circuit id
  and, when one is recorded, the WAN link it uses.

<!-- guide-figure: guide-c360-phone -->
![A phone system page with numbered callouts on the emergency address warning, the provider and administration, the sites and equipment, the call flow, a number without an emergency address, a ported number with its porting PIN as a vault reference, and the trunks and circuits](images/guides/guide-c360-phone.png "Customer page → Phone systems → a phone system.")

1. Numbers on this system without an E911 / emergency address. Toll-free numbers are inbound only and are not counted.
2. The provider is one of the customer's vendor accounts: support phone, contract end and renewal are read from the account. The admin login is a vault reference.
3. Locations served, PBX and gateway hardware as existing assets, and handsets recorded as assets or only counted.
4. Call flow as text: business hours, after hours, holidays, auto attendant, ring groups and voicemail.
5. A number with no emergency address is flagged here, on the Phone systems tab and when it is saved.
6. Porting status and date; the porting PIN is a vault reference, shown only to people the vault allows.
7. Trunks and circuits with the carrier account, channels, location, circuit id and, when recorded, the WAN link.
<!-- /guide-figure -->

The **Phone systems** tab lists the systems, the main numbers and the count of numbers without an emergency address;
**Numbers, trunks and systems** opens the full list (with an archive), and each system has its own page with its
numbers and trunks. A location's **site sheet** shows the main numbers and the after-hours routing of the systems
that serve it. Vault references show only the entry's title, and only to people the vault allows. Systems, numbers
and trunks can be verified like other Customer 360 records (systems every 180 days, numbers and trunks yearly) and
are archived, never deleted. Customer users do not see phone records.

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
5. Open roadmap items. Open one to turn it into a draft quote, a planned budget line, a ticket, a project, an opportunity, a requisition or a customer approval request.
<!-- /guide-figure -->

**Roadmap items** have a priority, target year and quarter or date, an estimated one-time cost and an estimated
recurring cost (per month or per year), status (planned, proposed, approved, scheduled, in progress, done, deferred,
declined), an owner, category, linked assets and the finding or record they came from. On an item's page,
**Conversions** offers:

- **Create draft quote** — a draft quote for the customer with one line at the estimate, for people who may draft
  quotes there (PSA on, *Manage the sales pipeline*);
- **Add to budget** — a planned budget line with the estimate, category and target period (financial permission);
- **Create ticket** — a staff-only ticket for the customer with the item's title and description, the priority
  matching the item's (critical P1, high P2, medium P3, low P4), the default queue and the New status, and the
  asset the item was raised from; SLA due dates are set as for any new ticket (PSA on for the customer, *Create
  tickets*);
- **Create project** — a project in Planning for the customer, with you as owner, the target date (or the end of the
  target quarter or year) as due date and the estimate as money budget (PSA on, Projects module on);
- **Create opportunity** — a sales opportunity in Discovery with the estimate as value, the target date as expected
  close date, you as owner and the item's quote attached when it has one (CRM module on, *Manage the sales
  pipeline*);
- **Create requisition** — a draft purchase requisition with one line at the estimate, linked to the item's ticket
  and project when they exist (PSA on, Procurement module on, *Create purchase requisitions*);
- **Ask customer to approve** — a customer sign-off in the portal (Approvals) showing the item's title, description,
  target, estimate and priority (PSA on and Customer approvals turned on in the portal settings). The customer
  decides it; staff cannot. When the item is still Proposed, the decision moves it to Approved or Declined.
  After a denial or a cancellation the button reads **Ask customer again**: it sends a new request, returns a
  Declined item to Proposed, and keeps the earlier request in the approval history.

<!-- guide-figure: guide-c360-roadmap-item -->
![A roadmap item page with numbered callouts on the plan, the finding the item was raised from, the linked budget line, the ticket and project created from the item, and the buttons for the remaining conversions](images/guides/guide-c360-roadmap-item.png "Customer page → Lifecycle & Roadmap → a roadmap item.")

1. Status, priority, category, target and estimate.
2. Linked assets and the lifecycle finding the item was raised from.
3. A record created from the item is linked here, and the record leads back to the item. Pressing a button again leads to the existing record.
4. A project in Planning with the target as due date and the estimate as budget.
5. Each button is shown only to people who may create that record for the customer; here the CRM module is off, so there is no Create opportunity button.
6. Ask customer to approve: a sign-off the customer decides in the portal; a proposed item then becomes Approved or Declined.
<!-- /guide-figure -->

Each button is shown only to people who may change the roadmap and may create that record for the customer. Nothing
converts by itself: each conversion is a button press, recorded in the audit log (on the item and on the new
record), and linked both ways: the item's Conversions card links to the record, and the record's description (for
an approval, the record it names) leads back to the item. The page of a ticket, project, quote, requisition or
opportunity made from an item also shows **From the technology roadmap** with a link to the item, for staff who may
read that customer in Customer 360. An item has at most one record of each kind (apart from approvals asked
again); pressing a button again leads to the existing one. A customer-facing roadmap is planned.

### IT roadmap and budget

**IT budget** (from the roadmap list, or **Budget and suggestions** on the IT budget plan card of the Lifecycle &
Roadmap tab) turns the roadmap items into a multi-year budget: per category and year the one-time and the recurring
cost, and the one-time cost per quarter, for the current year and the next two to four (choose 3, 4 or 5 years).

- Items that are planned, proposed, approved, scheduled, in progress or done count. Deferred and declined items are
  listed but never added up.
- A recurring cost counts from the item's target quarter on: the part of that year that is left, then whole years.
- A cost left empty stays unknown: it adds nothing, and every year shows how many of its lines have no estimate.
  Items without a target year are counted apart. Amounts in different currencies get their own table and are never
  converted.

**Suggestions** are worked out from the customer's records each time the page opens and are never saved on their
own:

- **Lifecycle replacements** — assets reaching end of life, end of vendor support, warranty end or the end of their
  operating system's support within the years shown (a date already passed is due in the current quarter and marked
  overdue). The estimate is the budget of the technology standard that applies to the asset, otherwise the asset's
  recorded purchase cost; the suggestion says which. With neither it shows **No estimate** — no figure is made up.
- **Technology standard gaps** — assets outside their standard (prohibited, not approved, below the minimum
  specification), with the standard's budget as estimate when it has one.
- **Risk findings** — open Threat & Exposure findings (not accepted risks, not awaiting verification) with their own
  one-time and monthly estimates, while that module is on and for people who may see the findings.

Lifecycle and standard suggestions need *View assets*. **Accept** (people who may change the roadmap, *Edit assets*)
turns a suggestion into a proposed roadmap item with the estimate, target quarter and priority, linked to its source
record (the asset, the standard or the finding — shown on the item's page as **Source**), and records it in the audit
log. A record already on the roadmap is not suggested again.

**Export CSV** (needs *Export reports* at the customer) downloads the items and the open suggestions; the download
is recorded in the audit log. The quarterly business review report of Threat & Exposure (when that module is on)
can include an **IT roadmap and budget** section with the yearly totals and the items (the internal version adds
source and owner). In the customer portal, the **IT budget plan** switch of the portal profile settings (off by
default, separate from the roadmap switch, which never shows costs) shows the customer the items' estimates and the
yearly totals.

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

The **Security** tab keeps five things apart for each of 30 control areas (EDR / antivirus, MFA, conditional access,
patch management, e-mail security, DNS filtering, IP reputation blocking, cyber insurance and regulatory requirements
and the others): the required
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

### Suggested security checklist

The MSP keeps one suggested security baseline for every customer at **Suggested security checklist**
(`/customers/360/security-baseline/`, the *MSP baseline* button on any customer's Security tab). For each control area
it says whether the area is suggested, at which level (required or recommended) and a line of guidance. It works out
of the box: the shipped defaults suggest MFA, EDR, patching, backup protection, e-mail security, DNS filtering and IP
reputation blocking (inbound and outbound), the perimeter firewall, admin interface exposure, encryption and local
admin rights as required, and protective DNS, geo-IP blocking, remote access, awareness training, password manager,
vulnerability scanning, conditional access, logging, incident response and network segmentation as recommended.
MSP staff can read the baseline; changing an area or resetting it to the shipped default needs *Manage customer
settings* (or a superuser) and is written to the audit log.

The network protection areas added with the checklist:

| Area | What it covers |
| --- | --- |
| Protective DNS / DNS security | Malicious domains blocked at the resolver; only the approved resolvers allowed (no DNS-over-HTTPS bypass). Content categories stay under *DNS / web filtering*. |
| IP reputation blocking (inbound) | Inbound connections from known-malicious, botnet, scanner and anonymizer addresses dropped at the edge. |
| IP reputation blocking (outbound) | Outbound connections to known command-and-control and malware addresses blocked and logged. |
| Geo-IP blocking | Traffic and sign-ins from countries the customer has no business with blocked. |
| Admin interface exposure | No firewall, VPN, RDP, SSH, hypervisor, NAS, printer or camera admin interface reachable from the internet. |
| Network segmentation | Guest, IoT and camera networks kept apart from business devices and servers. |
| Backup protection | Off-site and immutable or offline copies, separate credentials, restore tests (details in Backup & DR). |

On each customer's **Security** tab the *Suggested security checklist* lists the suggested items with the customer's
own requirement and a state read from the controls below it — nothing is stored for the checklist itself:

- **Verified** (verified compliant and current) and **Approved exception** count as done.
- **Configured, not verified** covers configured, partly configured, partly compliant and expired verifications.
- **Gap**: not configured, verified not compliant, or an observed gap.
- **Not started / unknown**: nothing recorded yet, or a requirement without a configuration.
- **Not required for this customer** and **Not applicable** are set aside and not counted.

**Apply suggestions** (with a confirmation; needs *Edit assets* and the Security tab's read permissions) records each
suggested item as a requirement from the *MSP standard* — at the suggested level, with the guidance as the required
level when that is empty — only where the customer's requirement is still unknown. A requirement the customer or
anyone else recorded is never overwritten, and nothing is marked configured or verified. The action is audited with
the areas it created, updated and left alone. Where the customer's change rules protect the security section from
your role, those areas are not changed and the page says so. Requirements recorded this way take part in the
*Required security controls* health signal like any other.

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

## Physical security

The **Physical security** tab documents the customer's building security systems: door access control, video
surveillance and intrusion alarms. Access control here means physical doors and badges; IT access controls (MFA,
conditional access and the others) belong to the **Security** tab. Nothing is copied: locations, assets, contacts and
vendor accounts are links to their own records. Nothing is controlled remotely and nothing is called — these are
documentation records.

- **Access control systems** record the platform, hosted or on premises, the provider, installer and monitoring
  company (vendor accounts from the Vendors tab), the admin portal and admin login, the locations covered, the
  controllers and panels (assets), the credential types in use (cards, fobs, mobile, PIN, biometric), the contacts
  who may request adding or removing badges, the badge provisioning and deprovisioning procedure for onboarding and
  offboarding, and integrations such as directory sync. Each system lists its **doors and readers**: name, location,
  reader type, unlock schedule and the controller the door is wired to.
- **Video surveillance systems** record the type (NVR, VMS, cloud), the provider and installer, the recorders
  (assets), retention in days and storage, remote viewing, who may view footage and who may request or export it,
  the footage request procedure and the admin login. Each system lists its **cameras**: name, location, placement,
  type, an optional asset and coverage notes. A system without a recorded retention is flagged **Retention not
  recorded**, on the tab and on its edit page, because footage requests depend on it.
- **Intrusion alarm systems** record the panel and where it and the keypads are, the monitoring company and its
  account number, the installer, zones, the arm and disarm schedule, the call list (contacts) and call order, and
  what a technician does when the alarm goes off.

<!-- guide-figure: guide-c360-physical-security -->
![The Physical security tab of a customer page with numbered callouts on the counts, the retention warning, the doors and readers, who may request badge changes, the video retention, a video system without a recorded retention, the alarm codes as vault references and the procedure on an alarm](images/guides/guide-c360-physical-security.png "Customer page → Physical security.")

1. Access control systems, doors and readers, video systems, cameras and alarm systems.
2. Video systems without a recorded footage retention.
3. The contacts who may request adding or removing badges; the provisioning and deprovisioning procedures follow.
4. Doors and readers: reader type, location, unlock schedule and controller.
5. Retention and storage, then who may view footage, who may request or export it and the footage request procedure.
6. Retention not recorded: footage requests depend on it.
7. Alarm codes and the verbal passcode are references to vault entries only, shown to people the vault allows.
8. The call list, call order and what a technician does when the alarm goes off; the same appears on the site sheet.
<!-- /guide-figure -->

Admin logins, alarm codes and the verbal passcode are **references to vault entries only**; no field holds a code.
The tab, the site sheet and the edit forms show a referenced entry's title, linked to the vault, only to people the
vault allows; others see that an entry exists that they may not see, and saving the form keeps it unchanged. Each
system has a verification badge (re-verify every 180 days by default).

The **site sheet** of a location shows the systems at that site — those covering the location, or with a door or
camera there — with what a field technician needs: the alarm's monitoring company and phone, account number, where
the panel is, the call list and the procedure on an alarm; who to call about doors and who may request badge
changes; the recorders, who may export footage and the retention. Codes appear only as vault links.

## Health and readiness

**Customer health score** ([Client health](CLIENT_HEALTH.md)). Customer 360 adds a **Documentation** dimension
(default weight 10) and signals to existing dimensions:

| Dimension | Signal | Weight |
|---|---|---|
| Technical | Domain registrations, TLS certificates, Unsupported hardware, Unsupported operating systems, Vendor, cloud and hosting renewals | 1 each |
| Security | DNS and e-mail findings | 1 |
| Security | Required security controls (required controls not verified compliant) | 2 |
| Backup | Backup coverage | 2 |
| Documentation | Documentation readiness | 2 |
| Documentation | Profile completeness (profile, key contact roles, domains, vendor accounts, facility details, ISP accounts, cloud services, backup and DR plans, security requirements, badge procedures for access control systems) | 2 |
| Documentation | Verified records, Verification freshness | 1 each |

Every signal lists the records behind it. Nothing to score is Unknown, never healthy; a signal whose data comes
from a module that is switched off is skipped. *Unsupported operating systems* scores the assets whose OS name and
version name a release in the lifecycle release table (Lifecycle & Roadmap): a release past its publisher's end of
support scores 0, one whose support ends within 180 days 50, one still supported 100. Windows 11 is scored per
feature version and edition: the OS text must name the edition (Home, Pro, Pro Education, Pro for Workstations,
Enterprise, Education, IoT Enterprise) and either the version (21H2 to 25H2) or its build (22000, 22621, 22631, 26100,
26200, for example "10.0.22631"); Home and Pro editions are serviced for 24 months, Enterprise and Education for 36.
Assets without OS text, or naming a release the table does not know (Windows 11 without an edition or with a newer
build, LTSC, and macOS, which has no published end-of-support date), are not scored: they are listed or counted in
the explanation.
A bare kernel version such as "Windows 10.0.17763", which servers and Windows 11 also report, is not read as
Windows 10.

**Documentation readiness** ([Documenting customers](msp-documentation.md)) gains six requirement kinds for
standards: *domains documented* (with chosen fields), *ISP account for every WAN circuit*, *records verified and
current*, *recovery plan for critical systems*, *security profile reviewed* and *support policy present* (a current
support policy version; optionally verified and not overdue, and with chosen policy fields filled in). Gaps show their verification state
(verified, stale, pending, unknown, missing or not applicable); existing exceptions apply. A standard can also be
scoped to **customers in an industry** (the industry on the Customer 360 profile, ignoring case and extra spaces) or
to **customers with an active agreement of a given type** (a PSA agreement marked active whose dates include today:
block of hours, monthly retainer, managed services or per-incident), next to every customer, customers of a type and
customers with assets of a type. A requirement can be marked **critical**, and a standard with **Open a ticket when a critical requirement is unmet** on opens one internal PSA ticket per customer (hidden from the customer portal, source *Documentation Readiness*) listing the unmet critical requirements and a link to the readiness page. The check runs once a day (scheduled task *Missing Documentation Tickets*, only while PSA is on); it never opens a second ticket while one is open, waits seven days after a ticket is closed before opening another, treats an accepted exception as met, and skips customers whose tickets live in an outside PSA. Critical requirements are marked on the readiness and repair queue pages.

## Customer intelligence

**Customer intelligence** (Infrastructure → **Customer intelligence**, `/customers/360/<id>/intelligence/`) collects
what Customer 360 knows for one purpose: an environment summary, onsite preparation for a location, missing or
conflicting documentation (missing areas and Sync review conflicts), lifecycle findings, QBR preparation and recently
resolved tickets. It shows these facts without any AI, and only the sections your role may read at the customer.

**OPTIONAL AI.** When AI features are on (Settings → PSA, `psa_ai_enabled`) and a superuser switches on **Customer
intelligence (AI)** on this page, technicians with the AI capability at the customer can ask for a suggestion from
those facts, or ask a question answered from them only. The request goes through the customer's AI policy, model
profile and budget like other AI features, only when someone asks (never while a page loads). Vault entries are never
sent, not even their titles; text from records and tickets is cleaned and marked as untrusted data, and ticket text is
sent only when the customer's AI policy shares it. Answers that contain secrets, prompt-injection markers or script
tags are blocked. Every answer is a suggestion kept on the page for review (**Useful** / **Dismiss**) and written to
the audit log; it never changes a record, approves a purchase or runs an action.

## Who can do what

Role permission names, with their keys: *View assets* (`assets_view`), *Edit assets* (`assets_edit`), *View
monitors* (`monitoring_view`), *Edit monitors* (`monitoring_edit`), *View security alerts* (`security_alerts_view`),
*View backup monitoring* (`view_backup_status`), *Manage backup connections* (`manage_backup_integrations`), *View
financial reports* (`reports_view_financial`), *Manage the sales pipeline* (`crm_manage_pipeline`), *Create tickets*
(`tickets_create`), *Create purchase requisitions* (`procurement_create_pr`), *Approve purchase requisitions*
(`procurement_approve_pr`), *Change organization settings* (`org_manage_settings`).

| Action | Who |
|---|---|
| See any Customer 360 section | MSP staff who may open the customer; customer users never |
| Change profile, contact roles, locations, infrastructure, vendors, cloud, applications, phone systems, support policy, roadmap, customer standards | *Edit assets* at the customer |
| See / change domains, host names and hosting services, Check now, Check DNS, Accept, link monitors | *View monitors* / *Edit monitors* |
| See / change the security profile | *View assets* and *View security alerts* / plus *Edit assets* |
| Apply the suggested security checklist to a customer | Same as changing the security profile |
| See / change the suggested security checklist (MSP baseline) | MSP staff / *Manage customer settings* or a superuser |
| See / change backup and DR | *View backup monitoring* / *Manage backup connections* |
| See / change physical security systems | *View assets* / *Edit assets* (vault entries: the vault's own rule) |
| See / change budget lines | *View financial reports* / plus *Edit assets* |
| Create a draft quote from a roadmap item | PSA on for the customer and *Manage the sales pipeline* |
| Create a ticket from a roadmap item | *Edit assets*, PSA on for the customer and *Create tickets* |
| Create a project from a roadmap item | *Edit assets*, PSA on for the customer and the Projects module on |
| Create an opportunity from a roadmap item | *Edit assets*, the CRM module on and *Manage the sales pipeline* |
| Create a requisition from a roadmap item | *Edit assets*, PSA on, the Procurement module on and *Create purchase requisitions* |
| Ask the customer to approve a roadmap item | *Edit assets*, PSA on for the customer and portal Customer approvals on |
| Accept a standards conflict | *Approve purchase requisitions* at the customer |
| Install-wide technology standards | Superusers and *Change organization settings* |
| Verify a record | The record's edit permission (documents: their own edit rule) |
| Acknowledge critical instructions | MSP staff who may open the ticket |
| Decide in Sync review, Fill from integrations | *Edit assets* at the customer |
| Customer intelligence facts | *View assets* (each section with its own permission) |
| Customer intelligence AI suggestions | AI features on, Customer intelligence (AI) on, the AI capability at the customer |
| Switch Customer intelligence (AI) on or off | Superusers |
| See change history and deleted records | The read permission of each record's section |
| Restore a deleted record, import, bulk edit, request a change | The record type's edit permission |
| Change rules, profile template, portal profile sections | *Change organization settings* at the customer |
| Approve a requested change | The approver permission chosen in the change rules (default *Change organization settings*), not the requester |
| Custom section records | The section's own view and edit permissions |

## API

Read-only REST endpoints under `/api/customer360/` list and show the Customer 360 records: profiles, contact roles,
domains, host names, hosting services, vendor accounts, cloud services, business applications, phone systems,
numbers and trunks, access control systems and doors, video systems and cameras, alarm systems, backup plans, DR
plans (with recovery objectives), security controls and roadmap items, facility details, site sheets, directories, VPN connections, DHCP scopes, HA groups and field provenance. They use the existing API keys, pagination
and customer filter (`?organization=<id|slug|all>`), plus `?updated_since=` and `?include_archived=true`. Only MSP
staff may call them, and each record needs the same read permission as its section above (the table under *Who can do
what*). No secret is ever returned: vault references show the entry's title only to users the vault allows, and
`{"restricted": true}` otherwise. The endpoint list is in the API guide (`user-guide/api.md`).

Two deliberate choices (confirmed by the owner, 2026-12-07): an API key's own permission level must allow *View
assets* for every endpoint, while each section's own permissions (monitoring, security, backup) are checked against
the key's user, so a key never reads more than its user. And profiles, contact roles, cloud services, applications
and roadmap items need *View assets* from the user through the API, although their web pages don't: the API errs on
the strict side.

**Export** (customer page → **More** → **Export Customer 360 records**) downloads one JSON file with that customer's
records, built exactly as the endpoints above return them, so the same permissions and secret rules apply. A record
type you may not read is left out and named under `omitted`; archived rows are included with
`?include_archived=1`. Each export is recorded in the audit log.
**Writes**: every record type above except facility details, site sheets, directories, VPN connections, DHCP
scopes, HA groups and field provenance can be created, changed and (soft) deleted over the API — profiles (one per
customer), contact roles, domains, host names, hosting services, vendor accounts, cloud services, applications,
phone systems, numbers and trunks, access control systems and doors, video systems and cameras, alarm systems,
backup and DR plans, security controls and roadmap items; record types with an archive flag can also be archived.
Writes are stricter than reads: the key's level must allow *Edit assets* and the record's own edit permission, its
user needs that permission at the customer (backup and DR plans: *Manage backup connections*, checked on the user), input goes through the
record's own form and vault references can't be set. A security control is written per area (`"area": "mfa"`) with
its policy and documented state; verified compliance needs evidence and stays on the control's Verify page. The
customer's change rules apply: protected fields need their permission (403), and a change to a verified critical
record by someone who is not an approver is **not applied** but filed as a change request for approval (`202` with
`change_request`; an optional `change_reason` goes with it), exactly like *Request a change* on the history page. **Webhooks** `customer360.record.created`, `.updated`, `.deleted` and `.restored` fire for every Customer 360
record, whatever made the change; they carry identifiers and the names of the changed fields, never values. Details:
`user-guide/api.md`.

## Change history, deleted records and change rules

Customer page → **More** → **Change history, import and settings**.

- **Change history** lists every change to a Customer 360 record with the value before and after, who made it and
  how (web page, REST API, import, bulk edit, portal, approved change, restore). Open one record's history from its
  name. Vault references show only that an entry changed. You see the history of the sections you may read.
- **Deleted records**: deleting a Customer 360 record (on its page, over the API, in bulk or by rolling back an
  import) keeps a snapshot. Anyone with the record's edit permission can **Restore** it, with its links to other
  records that still exist.
- **Change rules** (*Change organization settings* at the customer; all off until turned on):
  *Approval for changes to verified critical records* — the profile, domains, vendor accounts, cloud services, phone
  systems, hosting, access control and alarm systems, backup and DR plans, security controls and the support policy,
  once verified, change only by someone holding the approver permission; others use **Request a change** on the
  record's history, which lists the request under **Change requests** and in the Approvals queue. Approving applies
  the change (when the record still has the values it was requested against); nobody approves their own request.
  *Protect the financial fields* (budget lines, roadmap cost estimates, vendor billing fields, cloud billing cycle)
  and *Protect the security section* (controls, exceptions, assessments) — those change only with the permission you
  choose. The rules apply to people (pages, API, import, bulk edit), not to scheduled jobs and integrations.

## Import and bulk edit

**Import** (same menu): pick the record type, upload a UTF-8 CSV with a header row (download a template per type),
and check the preview: the columns are matched to fields (change the mapping and check again), every row is validated
by the record's own form, rows matching an existing record (domain name, vendor and account number, phone number,
contact and role, location…) are marked duplicates and skipped. **Import** creates the ready rows; **Roll back**
deletes what the import created (restorable). Related records can be named instead of numbered (vendor, contact
e-mail or name, location, phone system). Vault entries are never imported. Types: domains, host names, hosting
services, vendor accounts, cloud services, applications, phone systems, numbers and trunks, roadmap items, contact
roles, location facilities, the customer profile, security controls (one per area), backup and DR plans, access
control systems and doors, video systems and cameras, alarm systems, and **technology standards**:

- *Technology standards* — one row per category (named by name or slug) with the customer's minimums, budget,
  warranty, lifecycle and approval rule; a customer that already has its own standard for the category is a
  duplicate. A new customer standard starts with the install default's product list, as **Customize** does.
- *Standard products* — one row per product: category, kind (Preferred, Approved alternative, Prohibited, Approved
  exception), manufacturer, product, reason (required for an exception), expiry. When the customer still follows the
  install default for that category, its own standard is started first (a copy of the default), and a product
  already on that list is a duplicate. Install defaults themselves are changed only on their own page.

**Bulk edit**: choose records of one type, then set one simple field (yes/no, a choice, a date, a number or short
text), archive, restore from archive or delete them. Each record is checked by its form; failures are listed.
Both need the record type's edit permission and are in the change history (sources *Import* / *Bulk edit*).

## Profile templates and custom sections

**Profile templates** (`/customer360/profile-templates/`, from a customer's **Profile template** page → *Manage templates*; superusers and *Change organization settings*) describe a
kind of customer — small business, healthcare, financial services, manufacturing, legal, retail, enterprise,
co-managed, nonprofit or custom: the Customer 360 tabs shown (the others stay under **More**; nothing is hidden), an
industry set on an empty profile, the readiness standards that apply to its customers (in addition to each
standard's own scope) and its custom sections. Choose a customer's template under **Profile template** in the same
menu.

**Custom sections** are defined without code, one field per line:
`name | Label | type | required | choices: A; B | show if: other_field = value | help: text`, with the types text,
long text (`textarea`), number, date, yes/no (`boolean`), choice, web address (`url`), e-mail and credential (a
reference to one of the customer's vault entries; only its title is shown, to users the vault allows). A *show if*
field appears, and is required, only while the other field has that value. A section holds one record or several
(*repeatable*), applies to every customer or to customers whose template includes it, and has its own view and edit
permissions. Its records are on the customer's **Custom** tab, in the change history and in the webhooks.

## Customer portal

**Portal profile sections** (same menu; *Change organization settings*) decide what the customer's portal users see
under **Our IT profile**, each switch off until turned on: inventory (name, type, make and model, warranty end),
contacts with *These details are right* (verifies their contact roles) and corrections, purchasing preferences, the
technology roadmap (no costs), a security summary (counts by verification result), a backup summary (plan names and
offsite / encrypted / immutable), contracts and warranties, a link to approve purchases and projects, and
documentation corrections. What a customer sends becomes a documentation proposal reviewed in the Approvals queue;
nothing changes a record by itself. Vault entries, internal notes, special instructions, infrastructure details and
financial records are never shown. The page lists what the customer sent.

## Related guides

- [Tickets, dispatch and projects](TICKETS.md): SLA due dates, critical instructions and policy checklists on tickets.
- [Service Intelligence](SERVICE_INTELLIGENCE.md): checklist templates and closure requirements.
- [Client health](CLIENT_HEALTH.md): how the health score is built.
- [Documenting customers](msp-documentation.md): documentation readiness standards.
- [Backup monitoring](BACKUP_MONITORING.md): backup jobs and restore tests.
- [Quotes and licensing](QUOTES_AND_LICENSING.md) and [Procurement](PROCUREMENT.md): where standards warnings appear.
- [Roles and access](ROLES_AND_ACCESS.md): the permissions named on this page.
