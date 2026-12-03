# Customer 360 – IT intelligence profile (Phase 116): audit and plan

Plan for the owner's specification in [SPEC.md](SPEC.md) (received 2026-12-03). Roadmap:
[Phase 116](../../ROADMAP.md#phase-116). Status of every item lives only in the roadmap record and
`docs/feature-inventory.json`; this file explains the reasoning and is never the place a status is claimed.

Audit performed 2026-12-03 on `main` at v3.17.845 plus the Phase 115 branches (`dev/si-*`), from the code (models,
views, URLs, tests), not from release notes. One install is one MSP: `core.Organization` is a **customer**, and
MSP-wide settings are install-global (`core.SystemSetting`). "Customer" below always means an `Organization` row.

Wording rules that apply to everything derived from this plan: no competitor names in roadmap or product prose
(factual integration listings such as the existing IT Glue and Hudu importers are fine); every AI part is
**OPTIONAL AI**, gated by `psa_ai_enabled` and its own switch; Rem0te, St0r, Microsoft 365 and every other
integration are optional providers — each Customer 360 section works with manual, verified records and no
integration configured; planned work is never described as shipped.

## 1. Summary

Clientst0r already holds most of the *raw material* of a customer profile — contacts, locations, assets, rich network
documentation, a vault, documents and KB, contracts and billing, licensing, backup monitoring, a health score and
documentation readiness standards. What it lacks is (a) the records that have no home today (domains, per-customer
vendor accounts, technology standards, support policies, cloud tenants, line-of-business application detail, DR plans,
budgets, contact roles), (b) per-record verification and provenance, and (c) one customer page that organises all of it
by section and pushes the critical parts into tickets, quotes and procurement. Customer 360 is therefore an
**extension of the existing client workspace** (`accounts/client_workspace.py`, `/accounts/organizations/<id>/`) plus a
small set of new normalized models, not a new application.

Legend: **exists** — usable as is for the section's core need; **partial** — a real foundation that the section reuses
but which covers only part of the requirement; **missing** — nothing usable today.

## 2. Reuse map (spec section → existing pieces → status)

| # | Spec section | Existing pieces (model / view / file, roadmap phase) | Status |
|---|---|---|---|
| 1 | Customer overview | `core.Organization` (name, `legal_name`, `tax_id`, address, phone, website, `primary_contact_*` text fields, `organization_type`, `parent` hierarchy — Phase 18, `sla_overrides` JSON); `locations.Location` (multi-site, `is_primary`); `assets.Contact` (name, email, phone, **free-text `title` only — no roles**); `psa.CustomerTechnicianPreference` (preferred / avoid technicians — 114.9); `contracts.ContractDocument.account_manager` (per contract, not per customer); `crm.Lead.industry` / `employee_count` (leads only, not customers); `core.SupportRating`; activity tab. Communication *style* preferences: `service_intelligence.CommunicationPreference` (115.3, on `dev/si-communication`, not on main). **Missing:** DBA, industry, business type, employee / workstation / server counts, business hours and holidays (Phase 93 planned), contact roles (decision-maker, billing, emergency, purchasing approval, security), preferred channel, business-critical services list on the profile, terminology, account manager per customer. | partial |
| 2 | Domains, DNS, websites, hosting | `monitoring.WebsiteMonitor` (URL checks, TLS issuer / subject / expiry read from the live certificate, manually entered `domain_expires_at` / `domain_registrar`, expiry notifications in `monitoring/expiry_notifications.py`, `check_websites` command, uptime history `MonitorCheck` — Phase 40); `monitoring.Expiration` (manual expiry rows of type `domain`, `ssl_cert`, `license`, `contract`, `warranty`, `insurance`…); `vault.Password.domain` / `url`. **Missing:** a domain record (registrar, DNS host, nameservers, DNSSEC, auto-renew, ownership, web host / developer, CMS, CDN, e-mail host and filtering, SPF / DKIM / DMARC / MTA-STS); any RDAP or DNS lookup (no resolver library in `requirements.txt`; no RDAP client); discovered-vs-verified distinction. | partial (expiry monitoring only) |
| 3 | Vendors and providers | `assets.Vendor` — **install-global catalog** (website, support URL / phone, contact, payment terms, `account_number`, `distributor_provider`, JSON `custom_fields`); `assets.EquipmentModel`, `hardware.Manufacturer` (FK to `Vendor`), `hardware.HardwareModel` (Phase 55); `pricing.PriceBookItem.vendor`; `locations.WAN` (`isp_name`, `isp_account_number`, `isp_support_phone/email`, contract dates — ISP only, as text); `integrations.DistributorConnection`. **Missing:** customer-specific vendor accounts (account number, services, authorized contacts, portal URL, SLA, escalation, billing responsibility, contract dates, renewal terms, linked locations / assets / services, credential references); vendor categories (ISP, VoIP, registrar, alarm, insurance…); renewal alerts for vendor contracts. | partial (global catalog only) |
| 4 | Hardware and software preferences | `assets.SoftwarePolicy` (per-customer allow / deny **software name patterns**, a security control, not purchasing); `hardware.HardwareModel` / `Manufacturer` catalog; `pricing.PriceBookItem` (vendor, SKU, distributor); quoting `psa.Quote` / `QuoteLineItem` (FK `price_book_item`), procurement `psa.PurchaseRequisition` / `PurchaseRequisitionLineItem` (free-text description, SKU, distributor) and `PurchaseOrder` (Phase 4, 13, 73, 103); `Asset.lifespan_years`. **Missing:** technology standards per category (preferred / alternative / prohibited manufacturers and models, minimum specs, budget, warranty, lifecycle, approved distributors, approvals, exceptions) and any conflict check in quotes or procurement. | missing |
| 5 | Infrastructure and network | `assets.Asset` (servers, network gear, OS, IP, MAC, rack placement), `hardware.HardwareDevice` / `DevicePort` / `PortVLAN` / `Cable` / `WirelessSSID` / `LogicalInterface` (Phase 55); `monitoring.Rack` (FK `site` → Location), `VLAN`, `VLANGroup`, `Subnet` (**`location` is a CharField, not a FK**), `IPAddress`; `locations.WAN` (circuits, public IP, gateway, DNS, monitoring); `docs.Diagram` / `DiagramVersion` (draw.io, Phase 16); `network_discovery` (remote collector import, `DiscoverySite`, `NetworkLink`, `SwitchPortEntry` — Phases 32/33); `netconfig.ConfigBackup` (Phase 34); `integrations.UnifiConnection` / `OmadaConnection` / `GrandstreamConnection` / `NetworkAssetLink`; RMM sync `integrations/sync.py` (`RMMSync`, `RMMDevice.linked_asset`). **Missing:** AD domain / Entra tenant / cloud environment records, VPN / SD-WAN / remote-access records, DHCP scopes, HA / cluster grouping, a per-location infrastructure view on the customer page. | partial (most structured records exist) |
| 6 | Cloud services and subscriptions | `licensing.SoftwareProduct` / `LicenseSubscription` (quantity purchased / consumed, cost, billing frequency, renewal date, auto-renew, source, `LicenseAlertLog` — 73.1); `integrations.M365Connection` (`tenant_id`, sync status, **single `cached_data` JSON**; structured tenant models are 109.1 planned); `integrations.ExternalObjectMap`. **Missing:** cloud tenant / organization record per provider (admin portal, responsible admins, reseller, auth method, data residency, backup coverage), unused / redundant subscription detection from reliable data. | partial |
| 7 | Security and compliance | `compliance.ComplianceFramework` / `OrganizationCompliance` / `OrganizationComplianceItem` / `RecertificationReminder` (Phase 41); `security_alerts` (vendor connections, alerts, incidents, playbooks — Phases 9, 23, 84); `assets.SoftwarePolicy`, `assets.Vulnerability`; vault access rules; security posture scorecard 89.1 planned. **Missing:** a per-customer security control profile with required → configured → observed → verified → unknown states; observed posture from RMM (Rem0te or another RMM) is not structured (only `RMMDevice.raw_data`); cyber-insurance requirements, approved exceptions, assessment history. | partial |
| 8 | Backup and DR | `backup_monitoring` (`BackupConnection` providers: Proxmox Backup Server, restic, Borg, Kopia; `ProtectedSystem` → customer / asset; `BackupJob`, `BackupRun`, `BackupRepository`, `RestoreTest`, `BackupAlert` — Phase 74); health score backup dimension. St0r provider is 74.7 *(planned)*, cross-provider coverage 74.9 *(partial)*. **Missing:** DR plan (RTO / RPO, recovery order, DR locations, BCP, emergency contacts, recovery procedures) and "systems without confirmed backup coverage" on the customer page. | partial (monitoring), missing (DR plan) |
| 9 | Line-of-business applications | `assets.Service` (per customer: name, status, **criticality**, owner); `assets.Relationship` and `core.Relation` (two relationship tables, `depends_on`, `documented_by` — Phase 16; one view planned in 107.4); `docs.Document` (KB, procedures); impact analysis 88.2 *(planned)*. **Missing:** application detail (vendor account, version, department, hosting, database, licensing, update and compatibility requirements, known issues), outage impact. | partial |
| 10 | Support policies and procedures | `Organization.sla_overrides` (JSON); `psa.FollowUpPolicy`, `psa.ClientPSASettings`; maintenance windows exist only for status pages (`statuspage.MaintenanceWindow`) and releases (`psa.ReleaseWindow`); runbooks `processes.Process` (Phase 38 onboarding / offboarding); ticket checklists `psa.TicketChecklistItem` (closeout 52.28); on the Phase 115 branches: communication rules (115.1), checklist templates and branching (115.7 / 115.8), closure requirements (115.11), ticket panel frame (115.15). **Missing:** customer support policy record (authorized requestors, change approval, onsite / remote access requirements, purchasing approvals, escalation, notification requirements, technician instructions), critical instructions on the ticket, policy-driven checklists. | missing (pieces to reuse) |
| 11 | Locations and facilities | `locations.Location` (addresses, coordinates, building data, phone, satellite / street-view / property images, `LocationFloorPlan`, shared locations), `monitoring.Rack.site`, `field_ops.ClientSiteGeofence`, mobile app (Phases 8 / 21). **Missing:** shipping address, building access, parking, onsite contacts, office hours, server room / closet / demarc locations, access codes as vault references, equipment photos per location, a phone-friendly site sheet. | partial |
| 12 | Contracts, licensing, financial | `psa.Contract` (billing agreements, Phase 1 / 15 / 70), `contracts` app (contract documents, signing, versions — Phase 65), `psa.Invoice`, `psa.Quote`, `pricing.ClientServicePlan`, `licensing.LicenseSubscription`, `Asset.warranty_expiry` / `purchase_cost`; client workspace tabs *Contracts* and *Billing*; `psa.RecurringPurchaseTemplate`. **Missing:** vendor contracts / leases as records (only `Expiration` rows and WAN dates), technology budgets, planned purchases and approved expenditures, a restricted financial permission on the profile. | partial |
| 13 | Lifecycle and strategic planning | `Asset.vendor_end_of_life` / `vendor_end_of_support` / `warranty_expiry` / `lifespan_years` / `lifecycle_score()`, `reports.views.asset_lifecycle_report` (Phase 13); `EquipmentModel.eol_date` / `eos_date`; `advisor.Finding` / `Recommendation` → draft quote or contract (Phase 76, commercial only); `crm.Opportunity`; customer review reports 89.2 *(planned)*. **Missing:** technology roadmap items per customer and their conversion into opportunity / quote / project / ticket / requisition / approval; customer-facing roadmap. | partial |
| 14 | Credentials | `vault.Password` (encrypted, per customer, folders, `expires_at` reminders, `requires_reveal_approval`, breach checks), `VaultAccessRule` (GeoIP / CIDR / time — Phase 31), `VaultRevealRequest` (Phase 37), audit of reveals (`password.accessed` webhook / `audit.AuditLog`), `core.SecureNote`; readiness requirement kind `credential_reference`. **Missing:** a typed credential-reference field used by the new records (vendor accounts, domains, facilities) so nothing secret is stored outside the vault; location-level vault scoping. | exists (reuse) |
| 15 | Health and risk | `health_score` (Phase 78: dimensions technical, security, backup, service delivery, commercial, satisfaction; configurable weights; unknown and stale never scored as healthy; evidence references; `CustomerHealthSnapshot`; portal view). **Missing:** documentation dimension, signals for expiring domains / certificates / vendor contracts, unsupported hardware and OS, open security risks from the new profile. | partial |
| 16 | Documentation completeness and verification | `readiness` (Phase 53: `DocumentationStandard` scoped to all / customer type / asset type, `StandardRequirement` kinds document exists / fresh / owner, asset fields, contact role **by title text**, credential reference, relationship present; `StandardException` with reason and expiry); `docs.Document.owner` / `last_reviewed_at` / `review_interval_days` / `requires_approval` / `DocumentVersion`. **Missing:** verification metadata for anything other than documents (last verified, verified by, source, confidence, frequency), the five states missing / unknown / not applicable / pending verification / verified, requirements per agreement, optional tickets when critical documentation is missing. | partial |
| 17 | Templates and custom fields | `assets.AssetType` / `AssetTypeField` / `FlexibleAsset` (typed fields: dropdown, date, URL, number ranges, regex validation, required), `assets.AssetCustomField`; document templates (`Document.is_template`, versions); readiness standards per customer type. **Missing:** customer profile templates per industry, custom sections on the profile, repeatable records, conditional fields, credential-reference field type, section-level permissions. | partial |
| 18 | OPTIONAL AI customer intelligence | `psa_ai` (settings, budgets, `AISuggestion` review flow, `psa_ai_enabled`), AI asset documents (`Asset.ai_document`), Phase 90 analyst *(planned)*. **Missing:** everything customer-profile specific. | missing |
| 19 | Integrations and sync | `integrations` (RMM: Atera, ConnectWise Automate, Datto RMM, NinjaOne, Rem0te, Tactical RMM; PSA importers; UniFi, Omada, Grandstream; M365; distributors; warranty; accounting), `IntegrationSyncHealth`, `ExternalObjectMap`, `RMMDevice.link_status` / ownership confirmation, `events` (Phase 82). Suggested / unverified state for discovered devices 108.2 *(planned)*. **Missing:** per-field provenance (source, last sync, override, conflict) and a reconciliation queue that never overwrites verified values. | partial |
| 20 | Ticketing integration | Ticket page (`psa.views.ticket_detail`) already shows contract, vault entries, RMM panel, similar tickets, KB links (`psa.TicketKBLink`), affected assets (`psa.TicketAffectedAsset`), checklist; KB draft from resolution (52.29); SI ticket panel frame 115.15 on `dev/si-hub`. **Missing:** customer profile summary, policies, vendor support for the affected asset, maintenance windows, standards and critical services on the ticket; documentation-update proposals from a resolution. | partial |
| 21 | Customer portal | `portal` (tickets, KB, vault, approvals, agreements, billing, health summary `portal_health_enabled`, preferences, request forms); command center portal Phase 77 *(planned)*. **Missing:** inventory review, contact verification, standards, roadmap, security and backup summaries, documentation correction requests. | partial |
| 22 | User interface | Client workspace (`accounts/client_workspace.py`: tabs overview, tickets, assets, RMM, contacts, documents, passwords, contracts, billing, projects, activity, members — each gated by the module's own permission; quick actions); Ctrl+K palette `core/palette.py`; `core.Favorite`, `PageFavorite`, `RecentClient`, `SavedView`; `organization_service_info` keyword pages (VoIP, e-mail, O365, web, firewall, procedures — keyword matching, no structured data). **Missing:** the 17 sections, profile search, collapsible sections, per-user section visibility, inline editing. | partial |
| 23 | Data architecture and API | DRF API (`api/urls.py`: organizations, contacts, assets, documents, passwords, tags, hardware) with scoped API keys (Phase 43 / 81); `core.Webhook` events (asset / document / password / user / organization); `imports` (IT Glue, Hudu, CSV / XLSX with mappings, staged records and rollback — Phases 61 / 95); CSV export on several lists. **Missing:** API, webhooks, import and export for every new record. | partial |
| 24 | Security, auditing, change management | Tenant boundary helpers (`OrganizationManager`, `for_organization()`, Phase 49 / 51), role templates and access groups (`accounts.RoleTemplate`, `tech_access.TechnicianGroup` — Phase 64), `audit.AuditLog` (hash-chained, Phase 94), versions for documents / diagrams / contracts, `psa.PSAApproval`, `Document.requires_approval`, `files.Attachment`. **Missing:** before / after field history on the new records, soft delete with recovery (only `SecureNote.is_deleted` and `Document.is_archived` today), optional approval for critical changes, financial field protection. | partial |

Phase 115 coordination: support policies (116.10–116.12) and the ticket context (116.24) build on 115.1 / 115.3
(communication rules and preferences), 115.7 / 115.8 (checklist templates), 115.9 (onsite preparation, which should
read the facility sheet of 116.13) and the 115.15 ticket panel. Customer 360 does not create a second preference,
checklist or panel model.

## 3. Architectural gaps

1. **No per-record verification or provenance.** Only documents carry owner / last reviewed. Every Customer 360
   record needs last verified, verified by, source (manual, imported, synced, discovered), confidence and frequency,
   and synced values need a source and conflict state, or the profile cannot say what is trustworthy (16, 19).
2. **Contacts have no roles.** Readiness infers roles from the job title text. Authorized requestors, approvers,
   emergency and billing contacts must be structured before policies, portal verification and ticket banners can
   use them (1, 10, 21).
3. **Vendors are global only.** `assets.Vendor` has an `account_number` but no customer link; ISP data is
   duplicated as text on `locations.WAN`. A per-customer vendor account is the join that domains, cloud tenants,
   applications, contracts and standards all reference (3).
4. **No domain record.** Domain and certificate data are attributes of a website monitor; a domain without a website
   (mail-only, parked) cannot be documented, and nothing reads public DNS or RDAP (2).
5. **Two relationship tables** (`assets.Relationship`, `core.Relation`) and several graph views; new records should use
   one (`core.Relation`, generic FKs) and leave consolidation to 107.4.
6. **IPAM location is free text** (`monitoring.Subnet.location`), so infrastructure cannot be grouped by site without an
   additive FK.
7. **Business hours and holidays per customer do not exist** (Phase 93 planned); support policies must reference that
   calendar rather than add another.
8. **Customer page is a tab list over module querysets** with a fixed TABS tuple; it needs section registration with
   per-section permission and visibility so new sections appear only when their module exists and holds data.
9. **No soft delete or field history** for most models; the new records should get both from the start through one
   shared mixin and the existing audit log.
10. **Purchasing has no product identity on requisition lines** (free-text description / SKU), so standards checks can
    only match by price-book item, manufacturer or model when present, and must warn rather than block when unknown.

## 4. Phased implementation plan (Phase 116)

Each item is a shippable increment: models with additive migrations, views inside the customer page, permission
checks, tests (function, permission / tenant isolation, integrity and — where relevant — sync and security), user
documentation and a roadmap / inventory update. No item ships a placeholder: a section appears only when its records
can be created and shown. Order: foundations first, then the highest-value sections.

**Stage A — foundations**

- **116.1 Record verification metadata** — one shared table (`customer360.RecordVerification`, generic FK) and mixin:
  last updated (from the record), last verified, verified by, source (manual, imported, synced, discovered), owner,
  verification frequency, status (verified, pending verification, unknown, not applicable), confidence; stale warning
  when the frequency lapses; "Verify" action with audit. Documents keep `owner` / `last_reviewed_at` /
  `review_interval_days` and are read through an adapter, not copied. *Accept:* verify / unverify on any registered
  record, stale badge, history in the audit log, tests for permission and cross-customer refusal.
- **116.2 Customer 360 sections on the customer page** — section registry replacing the fixed TABS tuple in
  `accounts/client_workspace.py`: Overview, Contacts, Locations, Infrastructure, Assets, Domains & DNS, Vendors, Cloud &
  Applications, Security, Backup & DR, Technology Standards, Procedures, Contracts & Licensing, Technology Roadmap,
  Documentation, Health & Risk, Activity. Existing tabs keep their URLs (`?tab=`). A section shows only when its module
  is installed / enabled, the user may see it, and it has a create action or data; standalone installs never see
  integration-only sections. *Accept:* existing tab URLs unchanged, nav reachability and page-budget tests, phone layout.
- **116.3 Customer overview profile** — `CustomerProfile` (one-to-one with Organization): DBA, industry, business type,
  account manager, special-instruction summary pointer, terminology glossary (`CustomerTerm`), manually entered
  employee count; workstation / server / location counts **computed** from assets and locations (never stored twice);
  business-critical services from `assets.Service.criticality`; assigned technicians from
  `CustomerTechnicianPreference`; business hours from the Phase 93 calendar once it exists (until then the section
  says it is not configured rather than inventing hours).
- **116.4 Contact roles** — `ContactRole` (many-to-many) with decision-maker, authorized requestor, billing, emergency,
  purchasing approval, security and compliance, technical, after-hours; preferred channel per contact (style
  preferences stay in 115.3); readiness `contact_role` requirement reads roles first and the title as fallback.
- **116.5 Vendor catalog and customer vendor accounts** — `assets.Vendor` stays the shared catalog and gains
  categories; `CustomerVendorAccount` holds per-customer account number, services, primary / technical / authorized
  contacts, support phone / e-mail, portal URL, SLA, escalation path, billing responsibility, start / expiry / renewal
  terms, linked locations, assets and services, credential references (vault FK) and notes; renewal alerts through the
  existing expiry notification path. `locations.WAN` gains an optional FK to the ISP account (text fields kept).
- **116.6 Technology standards** — install-wide `TechnologyCategory` catalog and per-customer `TechnologyStandard`:
  preferred / approved alternative / prohibited manufacturers and models (FKs to `hardware.Manufacturer`,
  `hardware.HardwareModel`, `assets.EquipmentModel` or `pricing.PriceBookItem` where possible, text otherwise), minimum
  specifications, standard configuration (document reference), budget guideline, warranty requirement, replacement
  lifecycle, approved distributors, approval requirement, exceptions with reason; install-wide defaults a customer
  inherits and overrides.
- **116.7 Standards conflict warnings in quotes and procurement** — warning on quote lines, requisition / PO lines and
  ticket kit items whose product conflicts with the customer's standard (prohibited, not approved, below minimum,
  missing warranty); authorized override with a recorded justification (audit); unknown products warn, never block.

**Stage B — domains, policies and sites**

- **116.8 Domains register** — `CustomerDomain`: registrar (vendor account), registration and expiry, auto-renew,
  ownership, DNS host, nameservers, DNSSEC, website host / developer / maintainer, CMS and version, CDN / proxy, TLS
  provider, e-mail host and filtering, SPF / DKIM / DMARC / MTA-STS as documented values, marketing and delivery
  platforms, portal URLs, responsible parties, documents and credential references. Links existing `WebsiteMonitor`
  rows (TLS expiry already read from the live certificate) and offers existing `Expiration` rows of type domain /
  ssl_cert for linking — nothing copied. Expiry alerts reuse `monitoring/expiry_notifications.py`.
- **116.9 Public DNS, RDAP and certificate discovery** — opt-in per domain: RDAP (registrar, dates, status,
  nameservers, DNSSEC) over HTTPS, public DNS (NS, MX, SPF, DMARC, MTA-STS, given DKIM selectors) and the certificate
  already read by the website check; stored as dated *discovered observations* next to, never over, verified values;
  bounded timeouts and retries, scheduled, never on page render; alerts for expiry, nameserver change, missing or
  broken SPF / DMARC, DNSSEC failure and certificate mismatch. Needs a DNS resolver dependency (decision below).
- **116.10 Customer support policies** — `SupportPolicy` (versioned) per customer: support hours (Phase 93 calendar
  reference), SLA (reads `sla_overrides` / contract, no copy), authorized requestors (116.4 roles), change approval,
  maintenance windows (`CustomerMaintenanceWindow`), onsite and remote access requirements, onboarding / offboarding /
  provisioning / disposal procedures (links to `processes.Process` runbooks and documents), software install and
  purchasing approvals, escalation, notification requirements, technician instructions with a "critical" flag.
- **116.11 Critical instructions on tickets** — critical policy instructions and a requester-not-authorized notice shown
  when a ticket is opened or created (web, new-ticket form, mobile API), with optional acknowledgment recorded;
  rendered in the 115.15 panel when that ships, as a standalone banner otherwise. Never shown to customer users.
- **116.12 Policy checklists on tickets** — a policy maps ticket type / category / queue to a 115.7 checklist template
  that is attached automatically to matching tickets; required steps block closing through 115.11. Depends on 115.7.
- **116.13 Locations and facilities** — `LocationFacility` (one-to-one with `locations.Location`): shipping address,
  building access, parking, onsite contacts (Contact FKs), office hours, server room / network closet / demarc
  descriptions, emergency procedures, access codes only as vault references, equipment photos (`files.Attachment`);
  a phone-friendly site sheet used by 115.9 onsite preparation and the mobile app.

**Stage C — environment sections**

- **116.14 Infrastructure by location** — the Infrastructure section groups existing assets, hardware devices, racks,
  subnets / VLANs / IPs, WAN circuits, diagrams, discovery and config backups by location; additive
  `Subnet.site` FK (backfilled only on an exact name match, the text field kept); new records for directory and cloud
  environments (AD domain, Entra tenant), remote access / VPN / SD-WAN, DHCP scopes and HA groups; RMM and network
  integrations fill what they can as optional providers.
- **116.15 Cloud services and subscriptions** — `CloudTenant` per provider (tenant / org id, admin portal, responsible
  administrators, reseller vendor account, authentication method, data residency, backup coverage, dependencies),
  linking `licensing.LicenseSubscription` and `M365Connection`; renewal alerts from licensing; unused or redundant
  licenses only from synced consumption data, labelled with the sync time.
- **116.16 Line-of-business applications** — `ApplicationProfile` (one-to-one with `assets.Service`): vendor account,
  version, purpose, department, owner, hosting, server and database dependencies (`core.Relation`), licensing,
  install / configuration documents, update and compatibility requirements, backup and recovery notes, known issues, KB
  links, credential references; outage impact lists dependent services, assets and users (feeds 88.2).
- **116.17 Security and compliance profile** — `SecurityControl` catalog and per-customer `SecurityControlState` with
  separate required policy, documented configuration, observed state (from optional RMM / security connectors, dated),
  verified compliance and unknown; never shown compliant without verification evidence; cyber-insurance and regulatory
  requirements, approved exceptions with expiry, assessment history; reuses `compliance` frameworks and
  `SoftwarePolicy`.
- **116.18 Backup and DR profile** — `RecoveryPlan` per customer and per service / system: RTO / RPO, recovery order,
  DR locations, procedures (documents), BCP, emergency contacts, restore-test history from `backup_monitoring`;
  "no confirmed backup coverage" list of servers and critical systems without a `ProtectedSystem`. Provider health is
  Phase 74 (St0r 74.7 and others are optional providers).
- **116.19 Contracts, licensing and financial section** — one section over billing contracts, contract documents,
  licenses, warranties and vendor contracts; `TechnologyBudget` lines (planned purchases, approved expenditures,
  capital items) behind a separate financial permission; nothing financial shown to roles without it.
- **116.20 Technology lifecycle and roadmap** — lifecycle findings (EOL / EOS / warranty / unsupported OS / age) from
  existing asset fields and `asset_lifecycle_report`; `RoadmapItem` per customer (priority, quarter, estimate,
  status, source finding) that converts into an opportunity, quote, project, ticket, requisition or customer approval
  with a back-link; customer-facing roadmap behind 116.26.

**Stage D — quality, ticketing and portal**

- **116.21 Health and risk signals from the profile** — new `health_score` signals and a documentation dimension:
  expiring domains / certificates / vendor contracts, unsupported hardware and OS, open security control gaps,
  documentation completeness; existing rules kept (unknown is never healthy, evidence drill-down, configurable
  weights).
- **116.22 Documentation completeness requirements** — new readiness requirement kinds for Customer 360 records (domain
  documented, ISP vendor account, support policy present, verification fresh, recovery plan present), scope by
  industry and agreement, states missing / unknown / not applicable / pending verification / verified, optional ticket
  or notification when critical documentation is missing or stale.
- **116.23 Profile templates and custom sections** — `ProfileTemplate` presets (small business, healthcare, financial,
  manufacturing, legal, retail, enterprise, co-managed, nonprofit, custom) selecting sections and readiness standards;
  custom sections and repeatable records reusing the flexible-asset field engine (`AssetType` / `AssetTypeField`) with
  a credential-reference field type, conditional fields and section permissions — no code changes needed.
- **116.24 Customer context on the ticket** — profile summary, policies, vendor support for affected assets,
  maintenance windows, standards, critical services, known issues and related documents on the ticket page without
  leaving it; a "propose documentation update" action from the resolution creating a reviewed change linked both ways.
- **116.25 Sync provenance and reconciliation** — `FieldProvenance` for synced fields (source, last sync, status,
  manual override, conflict); a review queue where a sync that differs from a verified value is proposed, never
  applied silently; first for RMM → asset fields, then domains discovery and cloud tenants; coordinates with 108.2.
- **116.26 Customer portal exposure** — per customer and per section switches (off by default): review inventory,
  verify contacts, propose purchasing preferences, review roadmap, security and backup summaries, contracts and
  warranties, approve purchases / projects (existing portal approvals), submit documentation corrections into the
  116.25 queue; internal notes, credentials, sensitive infrastructure and restricted financials never exposed.

**Stage E — scale, safety and AI**

- **116.27 Profile search, favourites and quick actions** — search within one customer across all sections (respecting
  permissions, never vault secrets), collapsible sections, per-user section visibility, favourites and recent records
  (`core.Favorite`, `RecentClient`), quick actions, inline editing of simple fields, phone layout.
- **116.28 Import, export, bulk edit, API and webhooks** — CSV / XLSX import for contacts roles, vendors, domains,
  standards, locations and applications through the `imports` staging (mapping, duplicate detection, validation,
  preview, rollback); authorized export; bulk edit; DRF endpoints with scoped keys and tenant filters; webhook events
  for the new records.
- **116.29 Change history, soft delete and approvals** — before / after history on every Customer 360 record (audit
  log), soft delete with authorized restore, optional approval for changes to verified critical records (reuses
  `PSAApproval`), field-level protection for financial and security sections.
- **116.30 Customer intelligence** **OPTIONAL AI** — off unless `psa_ai_enabled` and its own switch are on: environment
  summary, onsite preparation, missing or conflicting documentation, lifecycle and product suggestions from standards,
  QBR preparation, documentation updates from resolved tickets, questions answered from authorized data only;
  everything is a suggestion for human review; never modifies verified records, approves purchases or runs actions;
  vault content never sent.
- **116.31 Documentation, tests and acceptance** — user and API documentation, guides with screenshots, release notes
  per increment; permission and tenant-isolation tests for every section, sync and reconciliation tests, prompt-injection
  and leakage tests for 116.30, phone layout and accessibility checks; standalone acceptance (no integrations).

## 5. Data architecture, permissions and migration

- **Normalized records, not blobs.** Each section has its own tables with FKs to `Organization` (and to `Location` where
  location-level). JSON only for provider observations (raw RDAP / DNS answers) and template definitions.
- **Reference, never copy.** Counts come from assets / locations; SLA from contracts and `sla_overrides`; credentials
  from the vault (FK, never a secret field); documents from `docs`; backups from `backup_monitoring`; checklists from
  Phase 115; business hours from Phase 93. Existing text fields (`WAN.isp_*`, `Organization.primary_contact_*`,
  `WebsiteMonitor.domain_*`) stay readable and are offered for linking, not migrated destructively.
- **Shared catalogs install-global** (vendors, technology categories, security controls, templates), customer data per
  `Organization`. Since one install is one MSP, there is no MSP tenant column; isolation is between customers.
- **New app** `customer360` for the new models (one models module per area, as Phase 115 does), with relationships
  through `core.Relation`. Existing apps gain only additive, nullable FKs.
- **Permissions.** Each section registers a permission (view / edit) in the existing role templates and access groups
  (`accounts.RoleTemplate`, `tech_access.TechnicianGroup` row scope); every query goes through the customer-scoped
  managers; customer users see only portal-exposed sections. Financial and security sections have their own
  permission. Tests for cross-customer refusal on every view and API endpoint.
- **Migrations.** Additive only, reversible, no data rewritten; backfills (WAN → vendor account, Subnet → site,
  Expiration → domain) are explicit admin actions with a preview, never automatic during migrate. Backup / restore
  covers the new tables through the existing database backup.
- **Standalone.** Every section works with manual records. Integration data (RMM, St0r, M365, network controllers, DNS
  discovery) is optional, dated, shows its last successful sync and is never shown as current when stale.
- **Decision needed:** DNS lookups need a resolver library (e.g. `dnspython`, a new dependency) or a system resolver
  call limited to A / AAAA; RDAP needs only HTTPS through `core/safe_http.py`.

## 6. Out of the first phase

- Automatic changes in any external system (DNS records, registrars, Microsoft 365, RMM policies): Clientst0r records and
  requests; it never executes.
- New integrations that do not exist yet: OPNManager, Intune / Defender / Entra posture beyond 109 and 84,
  vulnerability scanners, external password managers, warranty lookups beyond `WarrantyConnection`; St0r and Comet
  backup providers stay in Phase 74.
- Business-hours calendars (Phase 93), structured Microsoft 365 tenant models (109.1), impact analysis (88.2),
  relationship-view consolidation (107.4), ranked full-text search (107.1) and the command center portal (Phase 77) —
  Customer 360 uses them when they ship and does not rebuild them.
- Importers from further documentation platforms beyond the existing IT Glue, Hudu and CSV / XLSX importers.
- Automatic AI actions of any kind; AI-generated content written straight into verified documentation.
- Wireless coverage heat maps, and any SNMP / LLDP / CDP collection (not wanted).
- Merging the two relationship tables or replacing the existing tab URLs.
