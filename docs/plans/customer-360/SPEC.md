# Customer 360 – IT Intelligence Profile (owner's specification, 2026-12-03)

Received from the owner on 2026-12-03. This is the requirement as given; the audit and phased plan are in
`README.md` next to this file. Wording rules of the repository apply to anything derived from it (no competitor
names; AI parts are OPTIONAL AI and gated by `psa_ai_enabled`; planned work is never described as shipped).

## Objective

Expand the existing customer profile into a comprehensive, centralized IT intelligence and documentation platform.
Every customer has a complete profile containing all relevant business, technical, operational, security, vendor,
purchasing and infrastructure information. A technician unfamiliar with a customer opens the profile and understands
the entire IT environment, preferences, policies and support requirements. Not a separate application: integrated
into the existing customer profile, documentation, asset management, ticketing, CRM, quoting, billing and RMM
integrations.

## Sections

1. **Customer overview** — legal name and DBA, industry and business type, locations/branches/remote offices,
   business hours and holidays, counts (employees, workstations, servers, locations), primary business contacts,
   authorized IT decision-makers, billing / emergency / purchasing-approval / security-and-compliance contacts,
   preferred communication methods, business-critical applications and services, special support instructions,
   customer-specific terminology, account manager and assigned technicians, relationship history.
2. **Domains, DNS, websites and hosting** — multiple domains per customer: registrar, registration and expiry,
   auto-renew, ownership, DNS host, nameservers, DNSSEC, website host / developer / maintainer, CMS and version,
   CDN / reverse proxy, TLS certificate provider and expiry, e-mail host, e-mail filtering, SPF / DKIM / DMARC /
   MTA-STS, marketing and e-mail delivery platforms, provider support, account ids and portal URLs, responsible
   parties, documentation and secure credential references. Where authorized, automated public DNS, RDAP,
   certificate and domain discovery; discovered information distinguished from manually verified information.
   Alerts for upcoming expirations, DNS problems, certificate issues and other risks.
3. **Vendor and service provider management** — a directory of every vendor/provider per customer (ISP, telecom,
   VoIP/PBX, registrar, DNS, web developer, web host, cloud, colocation, software, hardware, printers/copiers,
   security, alarm/surveillance, access control, backup/DR, cyber insurance, line-of-business vendors, consultants,
   other MSPs/IT departments). Each: name and category, services, account numbers, primary and technical contacts,
   support phone/e-mail, portal URLs, contracts, start/expiry, renewal terms, SLA, escalation, authorized support
   contacts, billing responsibility, associated locations/assets/services, notes and credential references. Global
   vendor records reused across customers with customer-specific account information.
4. **Hardware and software preferences** — per category (desktops/laptops, servers, storage/NAS, firewalls, switches,
   access points, UPS, printers/scanners, monitors, docks, mobile, phone systems, cameras, access control, OS,
   productivity, virtualization, cloud, backup, endpoint security): preferred manufacturers, approved alternatives,
   prohibited manufacturers/products, preferred models, minimum specifications, standard configurations, budget
   guidelines, warranty requirements, replacement lifecycle, approved distributors, purchasing/approval requirements,
   exceptions and reasons. Used by quoting, purchasing, procurement, asset recommendations, ticketing and optional AI
   recommendations; warn when a proposed product conflicts; authorized overrides with documented justification.
5. **Infrastructure and network documentation** by location — physical/virtual servers, hypervisors/clusters, AD
   domains, Entra tenants, cloud environments, topology and diagrams, IP addressing/subnets, VLANs, DHCP/DNS, WAN,
   public IPs, ISP circuits, firewalls/routers, switches, wireless, VPNs, SD-WAN/private links, storage, UPS/power,
   racks and equipment locations, remote access, dependencies, HA. Diagrams, attachments, structured records,
   relationships, links to assets; synchronized from RMM / network management integrations where available.
6. **Cloud services and subscriptions** — tenant/org ids, subscriptions and licensing, assigned/available licenses,
   billing cycles, renewals, admin portals, responsible administrators, resellers, authentication methods,
   integration dependencies, backup coverage, data residency, documentation. Renewal alerts; unused or redundant
   subscriptions when reliable data exists.
7. **Security and compliance profile** — EDR/AV, firewall requirements, MFA, IAM, password policies and managers,
   conditional access, device compliance, encryption, local admin restrictions, allow/deny lists, USB policy, DLP,
   e-mail security, DNS/web filtering, vulnerability and patch management, awareness training, SIEM/logging,
   incident response, remote access policy, cyber insurance requirements, regulatory obligations, approved
   exceptions, assessment history. From Rem0te or another compatible RMM: endpoint security posture, health, policy
   compliance, risks. Show required policy vs configured policy vs observed device state vs verified compliance vs
   unknown; never show unverified settings as compliant.
8. **Backup and disaster recovery** — providers/platforms, protected systems, schedules, retention, offsite,
   immutable coverage, encryption, replication, DR locations, RTO/RPO, recovery procedures, backup and restore
   testing history, emergency contacts, business continuity plans, recovery order. Backup health from supported
   providers including St0r; identify systems without confirmed backup coverage.
9. **Line-of-business applications** — name/version, vendor, purpose, department, owner, hosting, server/database
   dependencies, licensing, support contacts, install and configuration documentation, update requirements,
   compatibility restrictions, backup and recovery, known issues, KB articles, credential references; impact of an
   application outage on systems and users.
10. **Customer-specific support policies and procedures** — support hours, SLA, emergency procedures, authorized
    requestors, change approval, maintenance windows, onsite and remote access requirements, onboarding,
    offboarding, provisioning, disposal, software install approvals, purchasing approvals, escalation, notification
    requirements, communication preferences, ticket handling rules, technician instructions. Mandatory checklists
    attached to applicable tickets automatically; critical instructions shown prominently when a ticket is opened or
    created.
11. **Physical locations and facilities** — physical and shipping addresses, building access, parking, onsite
    contacts, office hours, server room and network closet locations, racks, demarc, floor plans, equipment photos,
    wireless coverage, location assets, emergency procedures, secure references to access codes. Convenient on
    mobile for onsite visits.
12. **Contracts, licensing and financial information** — MSAs, coverage and exclusions, billable/non-billable
    activities, rates, hardware/software agreements, leases, vendor contracts, license agreements, renewals,
    warranties, technology budgets, planned purchases, approved expenditures, capital expenses. Integrated with
    quoting, invoicing, recurring billing and contracts; sensitive financial information restricted.
13. **Technology lifecycle and strategic planning** — aging/EOL hardware, end-of-support software, expiring
    warranties, unsupported OS, capacity, planned upgrades, security projects, technical debt, recommended
    replacements, upcoming expenses, QBR recommendations. Recommendations convert into opportunities, quotes,
    projects, tickets, procurement requests and customer approval requests. Customer-facing roadmap where portal
    permissions allow.
14. **Credentials and sensitive information** — secure references (admin accounts, vendor portals, registrars,
    network equipment, cloud, licenses, API credentials, emergency access, facility access) through the existing
    vault. Never in notes or plaintext custom fields; encrypted; granular RBAC including customer and location;
    audited access and changes; rotation reminders; never in AI prompts, logs, notifications, search indexes,
    exports or unauthorized API responses; external vault integrations where available.
15. **Customer health and risk dashboard** — overall IT, endpoint, security posture, patch compliance, backup,
    network availability, unsupported hardware/software, expiring contracts/domains/certificates, open security
    risks, open tickets, SLA performance, documentation completeness, renewals, replacements, recommendations.
    Drill-down to evidence; transparent, configurable, explainable scores; unknown never counted as healthy;
    separate technical, security, documentation and service-delivery scores.
16. **Documentation completeness and verification** — per record: last updated, last verified, verified by, source,
    owner, verification frequency and status, confidence, stale warnings, change history. Requirements configurable
    per customer, industry and agreement. Distinguish missing, unknown, not applicable, pending verification and
    verified. Optional tickets or notifications when critical documentation is missing or outdated.
17. **Customer templates and custom fields** — reusable profile templates (small business, healthcare, financial,
    manufacturing, legal, retail, enterprise, co-managed, nonprofit, custom). Custom sections and fields, required /
    optional / conditional, dropdown, multi-select, date, URL, credential reference, relationships, repeatable
    records, validation, section-level permissions — configurable without code changes.
18. **OPTIONAL AI customer intelligence** — off unless enabled: missing documentation, environment summaries, onsite
    preparation, conflicting information, security risks, lifecycle recommendations, QBR preparation, technology
    roadmaps, recurring issues, product recommendations from preferences, documentation updates from resolved
    tickets, onboarding/offboarding checklists, vendor consolidation. Answers questions such as "What do I need to
    know before replacing this customer's firewall?" from authorized data only. AI never modifies verified
    documentation, deploys changes, approves purchases or runs administrative actions; suggestions go to human
    review. Tenant isolation, access controls, sensitive information protected.
19. **Integrations and synchronization** — provider-independent framework (Rem0te, other RMMs, OPNManager, St0r,
    Microsoft 365, Entra, Intune, Defender, network monitoring, backup, DNS/domain, cloud hosting, hardware
    inventory, warranty lookup, password managers, vulnerability scanners). Each synchronized field records source,
    last sync, sync status, ownership, manual override and conflicts. Never silently overwrite verified
    documentation; reconciliation, review and approval.
20. **Ticketing integration** — from a ticket: customer profile, relevant assets, policies, vendor support, known
    issues, procedures, purchasing preferences, security requirements, maintenance windows, related tickets,
    critical services, without leaving the ticket. Propose documentation updates from ticket resolution; tickets and
    documentation changes reference each other.
21. **Customer portal** — selectively exposed: review inventory, verify contacts, update purchasing preferences,
    review roadmaps, security and backup summaries, contracts and warranties, approve purchases and projects, submit
    documentation corrections. Explicitly controlled; internal notes, credentials, sensitive infrastructure and
    restricted financials never exposed by default.
22. **User interface** — no page with hundreds of fields: an overview dashboard with sections Overview, Contacts,
    Locations, Infrastructure, Assets, Domains & DNS, Vendors, Cloud & Applications, Security, Backup & DR,
    Technology Standards, Procedures, Contracts & Licensing, Technology Roadmap, Documentation, Health & Risk,
    Activity. Global profile search, collapsible sections, configurable visibility, quick actions, favorites, recent
    records, cross-links, inline editing, responsive mobile, consistent design. Common information found in seconds.
23. **Data architecture and API** — normalized relational data, not notes or one JSON blob; reuse existing records;
    customer- and location-level records, one-to-many and many-to-many, shared vendor and technology catalogs, asset
    relationships, service dependencies, versioning, audit history, import/export, bulk edit, search/filter, REST
    API with scoped permissions, webhooks, sync, tenant isolation, RBAC. Structured imports (spreadsheets, supported
    documentation platforms) with field mapping, duplicate detection, validation and preview. Never duplicate
    another module's data — reference the authoritative record.
24. **Security, auditing and change management** — tenant isolation, granular permissions, field-level protection,
    audit trails, modification history with before/after, soft delete and authorized recovery, approval workflows
    for critical changes, secure attachments, API authorization, import/export authorization, no cross-tenant
    leakage. Optional approval for critical documentation changes.
25. **Implementation requirements** — audit first (customer profile, schema, documentation, assets, vendors, CRM,
    contracts, billing, ticketing, integrations); identify reuse and gaps; phased plan; preserve existing data and
    compatibility; additive migrations with recovery; integrate into the existing interface; permissions and tenant
    isolation from the start; automated tests for function, permissions, integrity, sync and security; update user
    and API documentation, release notes and progress tracking. No placeholder pages, mock dashboards, nonfunctional
    buttons or static sample data. Progress reflects implemented functionality; testing and QA tracked separately.

## Final goal

Customer 360 becomes the authoritative source of truth for every customer's IT environment, replacing separate
spreadsheets, disconnected documentation, vendor contact lists, purchasing preference documents and
customer-specific notes wherever equivalent functionality is provided — documentation platform, customer
intelligence, asset management, vendor management, lifecycle management and vCIO planning in one customer experience.
