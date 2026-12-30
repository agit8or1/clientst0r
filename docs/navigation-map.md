# Navigation map: before → after

## 2026-12 shell (152.12): simplified sidebar and top bar

**No URL, route name, section, tab or permission check changed.** The same
sections, entries and gates are regrouped; `core/tests/test_nav_shell.py`
(`RegistryTests.test_no_destination_was_dropped`) pins that every sidebar
destination before 152.12 is still an entry, and the reachability, role and
grouping tests run unchanged in substance.

| Before | After |
|---|---|
| Service Desk (Tickets, Dispatch Board, Scheduling, Shifts & Locations, Projects, Service Management, Workflows) | **Tickets** (Tickets, Dispatch Board, Service Management, Workflows); **Projects** (one link); **Schedule** (Scheduling, Shifts & Locations) |
| Clients | **Customers** (unchanged entries) |
| Assets & Network | **Assets** |
| Business, Knowledge & Vault, Security & Monitoring after Assets; Reports last | **Reports** after Schedule; a divider; **Business**, **Knowledge**, **Security** |
| Administration pinned at the foot | **Settings** (same link to the settings center), then the signed-in user (avatar or initials, name, role; opens the profile) |
| Brand in the top bar | Brand at the top of the sidebar (from 992px; the coloured bar keeps it below that) |
| Top-bar shortcuts (Dashboard, My Work, Tickets, Customers, Assets, Projects, Reports) | Removed: they are the sidebar's first sections now |

* A group with one page (Projects, Reports) is a plain link instead of a
  disclosure button with a list of one. The others still expand in place
  (flyouts in the rail).
* The selected page has the primary action colour as its background.
* Keyboard: `g p` opens Projects, `g e` opens Schedule; the other `g`
  shortcuts are unchanged (`g t` is Tickets).
* Top bar (from 992px with a sidebar): the page surface colour; on the left
  the page's own header (`{% block page_header %}`, empty by default); on the
  right Go to, Favorites, Recent, search, notifications, help, the gear, the
  client switcher (`{% block topbar_client_switcher %}`, a page may replace
  it), page actions (`{% block header_actions %}`), **+ New Ticket** (the
  dashboard header's check: PSA on, write access and `tickets_create` in the
  selected customer, not switched off for the role) and the account menu.
* `static/js/app_nav.js` fires `clientst0r:sidebar-toggled` on `window`
  (detail `{rail}`) after the sidebar collapses or expands, once the new width
  is laid out.

## 2026-11 overhaul: ten sections, Configure menus, settings center

**No URL or route name changed and no authorization check was weakened.**
Every link is still drawn behind the gate that mirrors its page's own check
(`core/navigation.py`), plus `_PermProbe` (the server's URL-prefix rules and
the view's permission decorators). Hiding a link is presentation only.
`core/tests/test_nav_reachability.py` proves every landing page is still
linked (or allow-listed with the page that links it);
`core/tests/test_nav_roles.py` opens every link the frame draws for seven
kinds of user; `core/tests/test_nav_overhaul.py` covers the new pieces
(sections per role, Configure menus, link-only tabs, the strip's More menu,
breadcrumbs, the rail/flyout markup, the settings center and
`destinations_for()`).

### What changed in the frame

* **Sidebar**: ten sections. Nine work sections in a scrolling list and
  **Administration pinned at the foot** as one link to the new settings
  center. A section header is a button: it expands / collapses and never
  navigates; only the current section starts expanded (the old "remember
  every open group" list is dropped). Expanded 248px, icon rail 64px; the
  rail is the default from 768px to 1199px (an explicit choice is
  remembered in `localStorage['appnav.rail']`: `1` rail, `0` expanded);
  below 768px the sidebar is the drawer. In the rail a section's icon opens
  its pages as a **flyout** (click / Enter / Space; arrow keys, Home / End;
  Escape closes and returns focus), with tooltips on hover and keyboard
  focus. The current link is scrolled into view inside the sidebar. Navy in
  every theme with a teal accent; the content area follows the theme.
* **Sidebar filter** also finds pages that are not sidebar links — tabs,
  Configure pages, settings pages, account pages (`pnav.extra`, from
  `destinations_for()`), so moving a page into a Configure menu does not
  make it harder to find.
* **Section tab strip** never wraps: past six pills the rest go into a
  **More** menu (the current page always stays a pill), and `app_nav.js`
  moves more pills into it when the row is too narrow. Beside it, the
  section's **Configure** menu (`Section.configure`) on that section's pages.
* **Breadcrumbs**: Section › Workspace › Page from the registry (e.g.
  Service Desk › Tickets › All Tickets; Service Desk › Tickets › Recurring
  Tickets). Detail pages can add their own last crumb with
  `{% block breadcrumb_tail %}` (base.html).
* **Settings center** (`core:settings_home`, `/core/settings/`, new): the
  Administration landing — compact searchable cards, one per settings
  category, each listing the pages this user may open (the same gates as
  the settings workspace). The settings workspace header stays on every
  settings page. The top-bar gear, the sidebar's Administration link and a
  customer administrator's "Organization settings" open it. A user with no
  settings page gets 403.
* **`destinations_for(ctx)`** (and `request_context(request)` for views):
  every destination the user may open, flat, from the same gated
  navigation — for the command palette.
* **Link-only tabs** (`Tab.link_only`): a shortcut in one section's strip to
  a page whose home is another section (My Work → My Tasks lives in
  Scheduling). They are not indexed, not nested in the sidebar and never
  marked current there, so each page has one place.

### Old → new (sidebar)

| Before (group → entry → page) | After (section → workspace → page) | Notes |
|---|---|---|
| Overview → Dashboard | **Dashboard** → Overview | `g h` |
| Overview → Favorites | Dashboard → Favorites | |
| Overview → pinned pages, Edit pinned pages | Dashboard → pinned pages, Edit pinned pages | |
| Overview → My Work → My Work | **My Work** → My Queue | `g w` |
| Overview → My Work → My Timesheet | My Work → My Timesheet | |
| Overview → My Work → Timesheet Approvals | My Work → Timesheet Approvals | approvers only |
| Operations → Scheduling → My Tasks | My Work → My Tasks (shortcut); home stays Service Desk → Scheduling | scheduling on |
| Operations → Shifts & Locations → Shift Schedule | My Work → My Schedule (shortcut); home stays Service Desk → Shifts & Locations | MSP staff + PSA |
| Account menu → My Work Details → My Leave / My Resources / My Billable Target | My Work → My Leave / My Resources / My Billable Target (account menu entry kept) | |
| Operations → Tickets → Tickets | **Service Desk** → Tickets → All Tickets | `g t` |
| Operations → Tickets → AI Inbox | Service Desk → Tickets → AI Inbox | OPTIONAL AI; MSP staff (the page 404s for others) since v3.17.683 |
| (new, v3.17.683) | Service Desk → Tickets → Overview, Unassigned, SLA, Escalated, Approvals: views of the ticket list at `/psa/?view=overview\|unassigned\|sla\|escalated\|approvals` (psa/ticket_workspace.py); All Tickets stays `/psa/` and first | MSP technicians (`psa.visibility.is_msp_staff`); a customer's `?view=` falls back to the plain list |
| Operations → Tickets → Recurring Tickets, Canned Replies, Email Ingestion, Workflow Rules, Workflow Flow Map | Service Desk → Tickets → **Configure** menu | same gates |
| Operations → Dispatch Board → Dispatch Board, Routing Triage, Load Heatmap | Service Desk → Dispatch Board (tabs on its pages, not nested in the sidebar) | MSP staff |
| Operations → Dispatch Board → Ticket Routing | Service Desk → Dispatch Board → Configure | MSP staff |
| Operations → Shifts & Locations → Shift Schedule, Location Sharing, Timeclock | Service Desk → Shifts & Locations (tabs) | |
| Operations → Shifts & Locations → Shift Templates, Dispatch Locations | Service Desk → Shifts & Locations → Configure | shift managers; geo admins |
| Operations → Scheduling → All Tasks, My Tasks, Calendar | Service Desk → Scheduling | |
| Operations → Scheduling → Wallboard | Service Desk → Scheduling → Configure | MSP staff |
| Operations → Projects → Projects | Service Desk → Projects | |
| Operations → Projects → Project Templates | Service Desk → Projects → Configure | |
| Operations → Service Management → (7 tabs) | Service Desk → Service Management (same tabs; Knowledge Base is a shortcut to Knowledge & Vault → Knowledge Base) | |
| Operations → Workflows → Workflows | Service Desk → Workflows → Runbooks | workflows on + docs_view |
| Operations → Workflows → Runbook Dashboard | Service Desk → Workflows → Workflow Dashboard | client selected |
| Tools & Automation → Support Workflows | Service Desk → Workflows → Support Workflows | PSA + routing managers |
| Administration → Automation → Workflow Templates / Suggestions | unchanged; also shortcuts in Service Desk → Workflows (Templates, Suggestions) | Suggestions: OPTIONAL AI |
| Clients & Assets → Clients | **Clients** → All Clients | `g c` |
| *(new)* | Clients → Client Workspace (the selected client's page, `accounts:organization_detail`) | client selected |
| Clients & Assets → Customer Operations | Clients → Customer Operations | |
| Clients & Assets → Devices → All Assets, Serial Search, Network Scan Import | **Assets & Network** → All Assets | `g d` |
| Clients & Assets → RMM Devices, Device Workspace | Assets & Network → RMM Devices, Device Workspace | MSP staff |
| Clients & Assets → Hardware & Ports → Devices, Cables, Labels, Import / export | Assets & Network → Hardware & Ports | |
| Hardware & Ports → VLANs (`/hardware/vlans/`) | Hardware & Ports → **VLAN Ports** | same VLAN records, seen from switch ports (tagged / untagged, VLAN groups) |
| Hardware & Ports → Catalog | Hardware & Ports → Hardware Catalog | |
| Hardware & Ports → Connectivity | Assets & Network → **Network Diagrams** → Physical Connectivity (+ VLAN View, previously only in the hardware page's own tabs) | |
| Clients & Assets → Infrastructure → Racks, Network Closets, Patch Panels, Port Configurations | Assets & Network → Infrastructure | |
| Infrastructure → IPAM, VLANs (`/monitoring/ipam/`, `/monitoring/vlans/`) | Assets & Network → **IPAM** → Subnets & IPs, VLANs (the canonical VLAN list, with subnets) | |
| Tools & Automation → Inventory, Vehicles | Assets & Network → Inventory, Vehicles | |
| Business → CRM | **Business** → CRM | `g b` |
| Business → Billing → Contracts; Business → Contract Documents → Contracts, Templates, Clauses | Business → **Contracts** → PSA Contracts, Contract Documents, Templates, Clauses | one heading, two systems kept distinct |
| Contract Documents → Settings | Business → Contracts → Configure → Contract Settings | contract settings permission |
| Business → Billing → Quotes / Invoices | Business → Quotes; Business → Invoices | PSA |
| Business → Billing → Aging Report, Billing Review | Business → Billing | aging readers; billing reviewers |
| Business → Procurement → Requisitions, Purchase Orders, Back-orders | Business → Procurement | MSP staff + PSA |
| Business → Procurement → Vendors | Business → **Vendors** (Procurement keeps a Vendors tab as a shortcut) | |
| Business → Pulse Checks | Business → Pulse Checks | |
| Clients & Assets → Documents → Documents, Office Templates | **Knowledge & Vault** → Documentation | `g k` |
| Operations → Service Management → Knowledge Base (PSA on); Tools & Automation → Global KB (PSA off) | Knowledge & Vault → **Knowledge Base** — one entry: the PSA KB browser with PSA on, the global KB list with PSA off | staff only either way |
| Clients & Assets → Diagrams, Review & Publishing, Documentation Readiness | Knowledge & Vault → same | |
| Clients & Assets → Passwords → Passwords, Reveal Requests | Knowledge & Vault → **Password Vault** | |
| Clients & Assets → Vault Access Rules | Knowledge & Vault → Password Vault → Configure → Vault Access Rules | `vault_manage_access_rules` |
| Clients & Assets → My Vault, Secure Notes | Knowledge & Vault → My Vault, Secure Notes | |
| (new in v3.17.683) `security_alerts:overview` `/security/overview/` | **Security & Monitoring** → Security Overview (first entry; `g a` lands here) | MSP staff + PSA on + `security_alerts_view`; each widget follows its source page (RMM: `integrations_view`, Monitoring: module + `monitoring_view`, alert MTTA: `reports_view_sla` across every customer). Read-only. |
| Tools & Automation → Security Alerts → Security Alerts | **Security & Monitoring** → Security Alerts | |
| Security Alerts → Vendor Connections, Auto-Ticket Rules, SIEM Endpoints, Weekly Digest | Security & Monitoring → Security Alerts → Configure | same gates |
| Tools & Automation → Security Incidents → Incidents, Playbooks, Threat Overview, Alert Response Times | Security & Monitoring → Security Incidents (Playbooks → Incident Playbooks) | `security_alerts_view`; MTTA `reports_view_sla` |
| Tools & Automation → RMM Alerts | Security & Monitoring → RMM Alerts | MSP staff |
| Tools & Automation → Alert Policy | Security & Monitoring → Alert Policies | PSA + routing managers |
| Tools & Automation → Monitoring → (5 tabs) | Security & Monitoring → Monitoring (Config Backups → Configuration Backups) | monitoring on |
| Reports & Analytics → Reports → (7 tabs) | **Reports** → Reports (+ Security Response Analytics, a shortcut to the MTTA report) | `g r` |
| Administration → nine category links | **Administration** (pinned) → the settings center | `g s` |

Spec items with no page of their own (not invented): "Recent items"
(recents live in the client switcher and, from the palette work, the
header), "Security Overview", "Monitoring Status" and "Monitoring
Configuration". The ticket tabs "Unassigned", "SLA", "Approvals" are filters
of the ticket list (its saved-view presets), not separate pages.

### Old → new (settings categories)

| Before | After | Notes |
|---|---|---|
| General: General Settings, Customer Portal, PSA, Equipment Catalog, Custom Fields & Types, Tags, Holidays | **General** (same pages; Equipment Catalog last) | |
| Organizations & Access: Access Management, Users, Members, Roles, Audit Log, Directory Services, LDAP Group Mappings | **Users & Access** (same pages) | |
| Organizations & Access: Office Documents (organization) | **Integrations** → Office Documents (organization) | org managers |
| Security (11 pages) | **Security** (Security Dashboard first) | superuser; RMM Permissions: policy readers |
| Integrations: Integrations, RMM · Rem0te, Webhooks, Office Documents, Accounting, Distributors | **Integrations** | |
| Integrations: AI & LLM, Ticket AI models | **AI Configuration** (tagged OPTIONAL AI; the card says when AI is off — the switch is General → Service Desk) | superuser, unchanged, so the provider can be set up before AI is switched on |
| Automation | **Automation** | |
| Email & Communications | **Communications** | |
| Features & Modules | **Modules** | |
| System | **System** | |
| Maintenance | **Maintenance** | |

---

## 2026-11 regroup: six work groups, Administration, settings workspace, top bar (superseded by the overhaul above)

**No URL changed and no authorization check was weakened.** Hiding a link is
presentation only; every gate in `core/navigation.py` mirrors the page's own
check, and `_PermProbe` now also reads the role-permission decorators on the
view itself (`require_perm`, `require_perm_any_org`, `require_msp_wide_perm`,
`require_routing_perm`, `require_admin`, the hardware `org_view` /
`catalog_view`) so the sidebar never draws a link the server answers with 403.
`core/tests/test_nav_roles.py` opens every drawn link for seven kinds of user;
`core/tests/test_nav_reachability.py` checks that every landing page is linked
or allow-listed with a reason.

### Sidebar groups

| Before (group → entry) | After (group → entry) | `g` key |
|---|---|---|
| My Work → Dashboard / My Work / Favorites | **Overview** → Dashboard / My Work / Favorites, then your pinned pages (the old shortcut strip under the bar) and "Edit pinned pages" | `g h`, `g w` |
| Tickets → Tickets, Dispatch Board, Shifts & Locations, Projects, Service Management | **Operations** → same entries | `g t` |
| Tools → Workflows, Scheduling | **Operations** → Workflows, Scheduling | |
| Clients → All Clients, Customer Operations | **Clients & Assets** → Clients, Customer Operations | `g c` |
| Devices → All Assets, RMM Devices, Device Workspace, Hardware & Ports, Infrastructure | **Clients & Assets** → Devices (All Assets), RMM Devices, Device Workspace, Hardware & Ports, Infrastructure | `g d` |
| Clients → Documents, Diagrams, Review & Publishing, Documentation Readiness, Passwords, Vault Access Rules | **Clients & Assets** → same entries | |
| My Work → My Vault, Secure Notes | **Clients & Assets** → My Vault, Secure Notes | |
| Clients → Billing, CRM; Tools → Procurement | **Business** → Billing, Contract Documents, CRM, Pulse Checks, Procurement | `g b` |
| Alerts → RMM Alerts, Security Alerts, Monitoring, Alert Policy | **Tools & Automation** → RMM Alerts, Security Alerts, Security Incidents *(new)*, Monitoring, Alert Policy | `g o`, `g a` |
| Tools → Support Workflows, Inventory, Vehicles, Global KB | **Tools & Automation** → same entries | |
| Reports → Reports | **Reports & Analytics** → Reports (+ Analytics, Software Compliance tabs) | `g r` |
| Settings (long list with nested pages) | **Administration** at the foot: the nine settings categories only | `g s` |

### Administration and the settings workspace

`templates/core/_settings_menu.html` is no longer a left-hand column repeated
in every settings template (it took `col-md-3` of the page); base.html draws
it once, above the content, on any page of a settings category: the category
tabs, the current category's pages, a search over every settings page you may
open, and a warning before leaving a settings form with unsaved changes
(`static/js/settings_ws.js`). `core/settings_groups.py` and the
`settings_menu` template tags are gone; the categories are sections with
`menu='settings'` in `core/navigation.py`.

| Old settings menu (group → page) | New category | Gate (mirrors the view) |
|---|---|---|
| System → General, PSA | General (+ Customer Portal: host name, branding, layout, portal features and per-customer switches) | su; PSA also needs the psa module |
| *(sidebar Settings → Asset Setup)* Equipment Catalog, Custom Fields & Types; Tags; Holidays | General | MSP staff; catalog managers; su; `resourcing_manage_holidays` |
| System → System Status, Updates; Mobile → Mobile Apps (Beta testers removed v3.17.681) | System | su; Mobile Apps: Django staff or su |
| Security → Security, Security Dashboard, Technician Access, RMM Permissions, Firewall, Fail2ban, Snyk | Security (+ Security Features, Vault Visibility, Superuser Approval, Vulnerability Scans) | su; RMM Permissions: its policy readers |
| Organizations & Access → Access Management, Directory, Office org policy | Organizations & Access (+ Users, Members, Roles, Audit Log, LDAP Group Mappings) | Access Management su (the old menu showed it to every signed-in user; the view redirects them); Members/Roles: org admins and roles readers; Office policy: org managers |
| Organizations & Access → Organizations | moved to **Clients & Assets → Clients** | auth |
| Integrations → Webhooks, Integrations, RMM · Rem0te, AI, Ticket AI models, Office Documents | Integrations (+ Accounting, Distributors) | Webhooks: Owner/Admin (`require_admin`, new on the list); Integrations: whoever the page admits (su, Django staff, or a technician whose global role grants `integrations_configure`, `_sync` or `_view` together with `integrations_view`; inside a customer, MSP staff with `integrations_view` there); the rest su; Accounting / Distributors: Django staff or su |
| Integrations → SMS; System → SMTP | Email & Communications (+ Consultation Requests) | su |
| System → Scheduler | Automation (+ Workflow Templates, Workflow Suggestions — OPTIONAL AI) | su; templates/suggestions: psa + MSP staff (+ `psa_ai_enabled`) |
| System → Features, Modules | Features & Modules (+ Field Ops settings) | su; Field Ops: org admins |
| System → Maintenance, Data Import, Data Export, KB import | Maintenance (+ Vault Import) | su |

Customer-side administrators (Owner / Admin of their organization, not MSP
staff) have no Administration group; the account menu shows **Organization
settings**, which opens the same workspace with only the pages their role
admits (Members, Roles, Webhooks, ...).

### Top bar (expands at 992px)

| Before | After |
|---|---|
| Brand, search, Favorites star, Beta app, Install app, Help Us Grow, clock, client switcher, account menu | Brand, **shortcuts** (Dashboard, My Work, Tickets, Clients, Devices, Projects, Reports — each only if its sidebar entry is drawn), search, **notifications bell**, **Help**, **Administration gear**, clock (very wide screens), client switcher, account menu |
| Beta app / Install app / Help Us Grow buttons | account menu, same accessible names and tooltips |
| Favorites star | Overview → Favorites |
| Theme toggle | account menu |
| Shortcut strip under the bar | pins in Overview |

The bell adds up counts the app already keeps — PSA approvals, RMM approval
requests, unread secure notes, contract notifications — each computed with its
page's check and cached per user for 60 seconds (`core/notifications.py`).

### Page frame

The trail and the section tabs share one row (`.page-frame`); the settings
workspace follows it. Pages that had their own "Dashboard › …" breadcrumb on
settings and role pages lost it (one trail per page), `ticket_routing/_nav.html`
keeps its tabs but not its breadcrumb, and `main` starts closer to the bar.

### Orphans (audit of 2026-11, 35 pages with no link path)

| Page | Resolution |
|---|---|
| `psa:my_timesheet`, `psa:timesheet_approval_queue` | Overview → My Work tabs (approvals: approvers only) |
| `psa:dispatch_heatmap` | Operations → Dispatch Board → Load Heatmap (MSP staff) |
| `field_ops:timeclock_dashboard` | Operations → Shifts & Locations → Timeclock (Django staff) |
| `processes:runbook_dashboard` | Operations → Workflows → Runbook Dashboard (customer selected) |
| `security_alerts:incident_list`, `playbook_list`, `threat_overview`, `reports:security_alert_mtta` | Tools & Automation → Security Incidents |
| `security_alerts:siem_endpoint_list` | Security Alerts → SIEM Endpoints |
| `vehicles:inventory_list` (+ the three redirect aliases in `also`) | Vehicles → Vehicle Inventory |
| `reports:analytics_overview`, `reports:software_compliance_report` | Reports tabs (`reports_view_dashboards`; `assets_view` across every customer) |
| `assets:network_scan_import` | Devices → Network Scan Import (customer selected) |
| `monitoring:patch_panel_list`, `assets:port_config_list` | Infrastructure tabs |
| `office:template_list` | Documents → Office Templates (org managers) |
| `vault:reveal_request_list` | Passwords → Reveal Requests (staff) |
| `core:secure_note_links_dashboard` | Secure Notes → Secret Links |
| `core:documentation` | account menu → Help → Platform Documentation |
| `resourcing:holiday_list`, `core:vault_import`, `core:consult_requests`, `field_ops:settings`, `integrations:accounting_list`, `integrations:distributor_list`, `psa:workflow_template_list`, `psa:workflow_suggestion_list`, `office:managed_diagnostics` | settings categories (above) |
| `assets:relationship_map` | **not linked**: its template does not exist, the page answers 500 |
| `core:help_features` | **not linked**: dead page, linked only from shadowed help templates |
| `accounts:quick_add_menu` | **not linked**: legacy launcher, admins only |

Every other unlinked landing page is in `ALLOWED_UNLINKED` in
`core/tests/test_nav_reachability.py` with the page that links it.

---

## Primary sidebar (technician workspace, superseded by the 2026-11 regroup above)

The dropdown menus in the top bar were replaced by a sidebar of seven
technician groups — **My Work, Tickets, Clients, Devices, Alerts, Tools,
Reports** — with **Settings** at its foot for administrative and advanced
configuration. The registry is `core/navigation.py` (`PRIMARY`, `SETTINGS`);
the markup is `templates/core/_primary_nav.html`; behaviour (filter as you
type, collapse to an icon rail, phone/tablet drawer, `g`-shortcuts) is
`static/js/app_nav.js`. The top bar keeps the brand, search, client switcher,
utility buttons and the account menu. **No URL changed**; every section keeps
its tabs above the content, and every tab is also nested under its entry in
the sidebar so the filter finds it by name.

Gating is the old gate for each entry plus the server's own URL rules
(`SectionPermissionMiddleware`: MSP-staff-only `/reports/ /crm/ /security/`,
and `vault_view` / `docs_view` / `assets_view` for the current customer). A
link the server would answer with 403 is not drawn.

| Before (top bar) | After (sidebar) | Gate |
|---|---|---|
| Dashboard (direct link) | My Work → Dashboard | auth |
| PSA → My Work | My Work → My Work | psa |
| PSA → Tickets | Tickets → Tickets (tabs nested) | psa |
| PSA → Dispatch Board | Tickets → Dispatch Board | psa |
| PSA → Projects | Tickets → Projects | psa |
| PSA → Service Management | Tickets → Service Management | psa |
| PSA → Billing | Clients → Billing | psa |
| PSA → Procurement | Tools → Procurement | psa |
| Operations → Workflows | Tools → Workflows | workflows |
| Operations → Inventory | Tools → Inventory | inventory |
| Operations → Scheduling | Tools → Scheduling | scheduling |
| Operations → Monitoring | Alerts → Monitoring | monitoring |
| Operations → Vehicles | Tools → Vehicles | vehicles |
| Modules → Security | Alerts → Security Alerts | staff + psa |
| Modules → CRM | Clients → CRM | staff + crm |
| Modules → Reports | Reports → Reports | staff |
| Assets → All Assets | Devices → All Assets | auth + assets_view |
| Assets → Hardware & Ports | Devices → Hardware & Ports | auth + assets_view |
| Assets → Infrastructure | Devices → Infrastructure | auth |
| Assets → Asset Setup | Settings → Asset Setup | staff + assets_view |
| Docs → Documents / Diagrams / Review & Publishing / Documentation Readiness | Clients → same four entries | auth + docs_view |
| Vault → Passwords | Clients → Passwords | auth + vault_view |
| Vault → Access Rules | Clients → Vault Access Rules | auth + vault_view |
| Vault → My Vault | My Work → My Vault | auth |
| Vault → Secure Notes | My Work → Secure Notes | auth |
| Admin → System / Security / Integrations / Mobile | Settings → System / Security / Integrations / Mobile | su |
| Admin → Organizations & Access | Clients → All Clients (Organizations); Settings → Access Management | auth / su |
| Favorites star (bar) | unchanged in the bar; also My Work → Favorites | auth |
| Global KB link (bar, PSA off) | Tools → Global KB | global_kb, not psa, staff/su |
| *(new)* | Clients → Customer Operations (`core:customer_ops_current`) | auth |
| *(new)* | Devices → RMM Devices (`integrations:rmm_devices`) | staff |
| *(new)* | Alerts → RMM Alerts (`integrations:rmm_alerts`) | staff |
| Account menu (My Profile, My Work Details, Help, Apps & Downloads, Sign Out) | unchanged, top bar | auth |

### Pages added on the dev branch (previously linked only from inside their apps)

Each gate is the page's own view-level check, so the link appears exactly for
the users the page lets in (`core/navigation.py`, the `_check_*` gates).
Pages with their own local nav (ticket routing's `_nav.html`) get a sidebar
entry rather than a tab strip.

| Page | Sidebar | Gate |
|---|---|---|
| Shift schedule (`resourcing:shift_schedule`, `/resourcing/shifts/`) | Tickets → Shifts & Locations (landing, tab) | staff |
| Shift templates (`resourcing:shift_templates`) | Tickets → Shifts & Locations → tab | staff + `can_manage_shifts` (`resourcing_approve_leave` or `routing_manage_rules`, su) |
| Share my position with dispatch, the technician's consent (`field_ops:dispatch_sharing`) | Tickets → Shifts & Locations → Location Sharing | staff |
| Dispatch geo settings (`field_ops:dispatch_geo_settings`) | Tickets → Shifts & Locations → Dispatch Locations | su who is MSP staff |
| Billing review (`psa:billing_review`, `/psa/billing-review/`) | Clients → Billing → tab | psa + `require_admin` + staff |
| Serial search (`assets:serial_search`, `/assets/serials/`) | Devices → All Assets → tab | auth + assets_view |
| Workflow flow map (`psa:workflow_rule_map`, `/psa/rules/flow/`) | Tickets → Tickets → Workflow Flow Map | psa + `require_admin` + staff |
| Support workflows admin (`support_workflows:admin`) | Tools → Support Workflows | psa + `routing_manage_rules` |
| Alert policy (`ticket_routing:alerts`) | Alerts → Alert Policy (its rule and maintenance pages light up Alerts too) | psa + `routing_manage_rules` |
| RMM permissions (`rmm_permissions:index`, `/settings/security/rmm-permissions/`) | Settings → RMM Permissions (also still in the Settings page menu) | `policy.manage` or `audit.review` |
| KB analytics (`docs:kb_analytics`) | Clients → Review & Publishing → KB Analytics (already a tab; unchanged) | staff/su |
| Security digest (`security_alerts:digest_subscriptions`) | Alerts → Security Alerts → Weekly Digest | staff + psa + `security_alerts_view` |
| LDAP group mappings (`accounts:ldap_group_mappings`) | Settings → LDAP Group Mappings | su |
| Rem0te setup wizard (`integrations:rem0te_setup`) | Administration → Integrations → Rem0te Setup (also still in the Settings page menu) | su |

### Saved views and default filters

The saved-views bar (`core/workspace.py` `SAVED_VIEW_LISTS`, drawn by
`templates/core/_work_context.html`) is on these lists. Each list keeps its
existing URL and query parameters; a saved view stores only those
parameters, and `?view=all` skips a default view.

| List | Filters (query parameters) | Bar shown to |
|---|---|---|
| Tickets (`psa:ticket_list`) | client status priority queue assigned q | staff |
| RMM devices (`integrations:rmm_devices`) | q status type link | staff |
| All assets (`assets:asset_list`) | client type manufacturer status location (site) needs_reorder q/search, sort, per_page (25/50/100/200, default 50, sorted by name); staff also rmm (online/offline/stale/linked/unlinked) and alerts=active | anyone who may open the list; RMM presets staff only |
| RMM alerts (`integrations:rmm_alerts`) | status severity client q | staff |
| Routing triage (`ticket_routing:triage`) | client routing (suggested/fallback) priority q | staff |
| Invoices (`psa:invoice_list`) | status client q | staff, or `billing_view_invoices` |
| Timesheet approvals (`psa:timesheet_approval_queue`) | tech decision | staff |

Keyboard: `?` help, `/` search, `j` jump-to (sidebar filter), `[` collapse,
`g` then `w t c d a o r s` for the groups.

The sections below describe the earlier condensed dropdowns; their **tabs**
are unchanged and still apply.

## Condensed dropdowns (superseded by the sidebar)

The global menu was condensed so each dropdown holds 3–7 entries. Every
destination the old menus carried is still reachable by ordinary clicks: either
as a menu entry, or as a **tab** on that entry's landing page. Tabs are drawn
above the page content by `templates/base.html` from the registry in
`core/navigation.py` (`SECTIONS`) through `templates/core/_section_tabs.html`,
and only on pages that are themselves tabs of the section. No URL changed, so
bookmarks and deep links keep working.

Gate shorthand (same conditions the old `base.html` used, entry for entry):

| Shorthand | Condition |
|---|---|
| **auth** | signed in |
| **staff** | `is_staff_user or user.is_superuser or user.is_staff` (MSP staff, see `psa/visibility.py:is_msp_staff`) |
| **staff/su** | `is_staff_user or user.is_superuser` |
| **su** | `user.is_superuser` |
| **psa**, **crm**, **workflows**, **inventory**, **scheduling**, **monitoring**, **vehicles**, **global_kb** | the matching `*_enabled` feature toggle |

Top-level order after: Dashboard · PSA · Operations · Modules · Assets · Docs ·
Vault · Admin, then the right-hand cluster (Favorites, Beta app, Install app,
Help Us Grow, Global KB, search, theme, clock, client switcher, account menu).

## Entry counts

| Menu | Before | After |
|---|---|---|
| Dashboard | direct link | direct link |
| PSA | 27 | 7 |
| Operations | 16 (all toggles on) | 5 |
| More → **Modules** | 17 (superuser, all on) | 3 |
| Assets | 12 (staff) | 4 (staff), 3 (customer) |
| Docs | 9 (staff) | 4 |
| Vault | 4 | 4 |
| Admin | 10 | 5 |
| Account | 15 (superuser, incl. Sign Out) | 5 (incl. Sign Out) |

## Dashboard

| Before | After | Gate |
|---|---|---|
| Dashboard (`core:dashboard`) | unchanged, direct link | auth |

## PSA (menu gate: psa)

| Before (PSA menu) | After | Gate |
|---|---|---|
| My Work | PSA → My Work | psa |
| Tickets | PSA → Tickets (tab: Tickets) | psa |
| New Ticket | "New Ticket" button on the ticket list | psa |
| Clients (`accounts:organization_list`) | Client switcher → All clients (also Admin → Organizations & Access) | psa or su |
| Service Catalog | PSA → Service Management (landing, tab) | psa |
| Catalog Changes | PSA → Service Management → tab | psa |
| Projects | PSA → Projects (tab: Projects) | psa |
| Project Templates | PSA → Projects → tab | psa |
| Recurring Tickets | PSA → Tickets → tab | psa |
| Knowledge Base (`psa:kb_browse`) | PSA → Service Management → tab | psa + staff |
| Approvals | PSA → Service Management → tab | psa + staff |
| Change Requests | PSA → Service Management → tab | psa |
| Problems | PSA → Service Management → tab | psa |
| Releases | PSA → Service Management → tab | psa |
| Contracts | PSA → Billing (landing, tab) | psa |
| Quotes | PSA → Billing → tab | psa |
| Invoices | PSA → Billing → tab | psa |
| Aging Report | PSA → Billing → tab | psa |
| Dispatch Board | PSA → Dispatch Board | psa |
| Requisitions | PSA → Procurement (landing, tab) | psa |
| Purchase Orders | PSA → Procurement → tab | psa |
| Back-orders | PSA → Procurement → tab | psa |
| Vendors (`psa:vendor_list`) | PSA → Procurement → tab | psa |
| Workflow Rules | PSA → Tickets → tab | psa |
| Canned Replies | PSA → Tickets → tab | psa |
| Email Ingestion | PSA → Tickets → tab | psa |
| AI Inbox | PSA → Tickets → tab (OPTIONAL AI: now hidden while `psa_ai_enabled` is off, when the page 404s) | psa + psa_ai_enabled |

## Operations (menu gate: any of workflows / inventory / scheduling / monitoring / vehicles)

| Before | After | Gate |
|---|---|---|
| Workflows | Operations → Workflows | workflows |
| Inventory: Dashboard | Operations → Inventory (landing, tab "Dashboard") | inventory |
| Inventory: All Items | Operations → Inventory → tab | inventory |
| Inventory: Low Stock | Operations → Inventory → tab | inventory |
| Inventory: Tools | Operations → Inventory → tab | inventory |
| Scheduling: All Tasks | Operations → Scheduling (landing, tab) | scheduling |
| Scheduling: Wallboard | Operations → Scheduling → tab | scheduling |
| Scheduling: My Tasks | Operations → Scheduling → tab | scheduling |
| Scheduling: Calendar | Operations → Scheduling → tab | scheduling |
| Monitoring: Website Monitors | Operations → Monitoring (landing, tab) | monitoring |
| Monitoring: WAN Connections | Operations → Monitoring → tab | monitoring |
| Monitoring: Expirations | Operations → Monitoring → tab | monitoring |
| Monitoring: Status Pages | Operations → Monitoring → tab | monitoring |
| Monitoring: Config Backups | Operations → Monitoring → tab | monitoring |
| Vehicles: All Vehicles | Operations → Vehicles (landing, tab) | vehicles |
| Vehicles: Service Alerts | Operations → Vehicles → tab | vehicles |

## More → Modules (menu gate: staff)

| Before (More) | After | Gate |
|---|---|---|
| Security Alerts | Modules → Security (landing, tab) | staff + psa |
| Vendor Connections | Modules → Security → tab | staff + psa |
| Auto-Ticket Rules | Modules → Security → tab | staff + psa |
| Security Dashboard | Admin → Security (landing, tab) | su |
| Vulnerability Scans | Admin → Security → tab | su |
| CRM Overview | Modules → CRM (landing, tab) | staff + crm |
| Pipeline, Leads, Opportunities, Campaigns, Commissions, Commission Rules | Modules → CRM → tabs | staff + crm |
| Reports Home | Modules → Reports (landing, tab) | staff |
| Dashboards, Wallboards, Generate Reports, Report History | Modules → Reports → tabs | staff |

## Assets (menu gate: none)

| Before | After | Gate |
|---|---|---|
| All Assets | Assets → All Assets | auth |
| Hardware & Ports | Assets → Hardware & Ports (existing `hardware/_nav.html` tabs) | auth |
| Cables | Hardware & Ports → Cables tab | auth |
| Connectivity Diagram | Hardware & Ports → Connectivity tab | auth |
| Labels | Hardware & Ports → Labels tab | auth |
| Hardware Catalog | Hardware & Ports → Catalog tab | auth |
| Infrastructure: Racks | Assets → Infrastructure (landing, tab) | auth |
| Infrastructure: Network Closets | Assets → Infrastructure → tab | auth |
| Infrastructure: IPAM | Assets → Infrastructure → tab | auth |
| Infrastructure: VLANs (`monitoring:vlan_list`) | Assets → Infrastructure → tab (distinct from Hardware's `hardware:vlan_list` tab) | auth |
| Setup: Equipment Catalog | Assets → Asset Setup (landing, tab) | staff |
| Setup: Custom Fields & Types | Assets → Asset Setup → tab | staff |

## Docs (menu gate: none)

| Before | After | Gate |
|---|---|---|
| Documents | Docs → Documents | auth |
| Diagrams | Docs → Diagrams (landing, tab) | auth |
| Import Floor Plans | Docs → Diagrams → tab | auth |
| Drafts | Docs → Review & Publishing (landing, tab) | auth |
| Approval Queue | Docs → Review & Publishing → tab | auth |
| Review Queue | Docs → Review & Publishing → tab | auth |
| Archived | Docs → Review & Publishing → tab | auth |
| KB Analytics | Docs → Review & Publishing → tab | staff/su |
| Documentation Readiness | Docs → Documentation Readiness (existing `readiness/_nav.html` tabs) | auth |

## Vault (menu gate: none)

| Before | After | Gate |
|---|---|---|
| Passwords | Vault → Passwords | auth |
| My Vault | Vault → My Vault | auth |
| Secure Notes | Vault → Secure Notes | auth |
| Access Rules | Vault → Access Rules | auth |

## Admin (menu gate: su)

| Before | After | Gate |
|---|---|---|
| Settings | Admin → System (landing, tab "Settings"; Settings sidebar unchanged) | su |
| System Status | Admin → System → tab (also in the Settings sidebar) | su |
| System Updates | Admin → System → tab | su |
| Security Dashboard | Admin → Security (landing, tab) | su |
| Vulnerability Scans | Admin → Security → tab | su |
| Scan Configuration | Admin → Security → tab (also in the Settings sidebar) | su |
| *(new, v3.17.651)* Security Features | Admin → Security → tab | su |
| *(new, v3.17.653)* Vault Visibility | Admin → Security → tab | su |
| *(new)* Security Center | Admin → Security → tab | su |
| *(new, v3.17.653)* Superuser Approval | Admin → Security → tab | su |
| Organizations | Admin → Organizations & Access (landing, tab) | su (page also reached by All clients) |
| Access Management | Admin → Organizations & Access → tab | su |
| Webhooks | Admin → Integrations → tab | su |
| *(Integrations — previously only in the Settings sidebar)* | Admin → Integrations (landing, tab) | su, Django staff, and technicians the Integrations page admits (see the Integrations setup guide's table) |
| Mobile Apps | Admin → Mobile (landing, tab) | su |

## Account menu (gate: auth)

| Before | After | Gate |
|---|---|---|
| My Profile | Account → My Profile | auth |
| My Resources | Account → My Work Details (landing, tab "My Resources") | auth |
| My Leave | Account → My Work Details → tab | auth |
| My Billable Target | Account → My Work Details → tab | auth |
| Documentation & Help | Account → Help (landing, tab) | auth |
| About | Account → Help → tab | auth |
| Roadmap | Account → Help → tab | auth |
| Report Bug (opens `#reportBugModal`) | Account → Help → tab, opens the same modal (modal still on every page) | auth |
| Help Us Grow (opens `#supportProjectModal`) | navbar Help Us Grow button (unchanged) and Account → Help → tab | auth |
| Install App / Add to Home Screen (`#menu-install-pwa`) | Account → Apps & Downloads (landing); the tab carries `id="menu-install-pwa"` so the PWA install prompt still attaches; Install app navbar button unchanged | auth |
| Android App (APK) | Account → Apps & Downloads → tab (download) | auth |
| Beta test the Android app | Removed v3.17.681 | — |
| Beta tester requests | Removed v3.17.681 (stored rows kept) | — |
| Browser Extension | Account → Apps & Downloads → tab (download) | auth |
| Sign Out (POST form to `logout`) | Account → Sign Out, same POST form with CSRF token | auth |

## Unchanged right-hand cluster

| Control | Gate |
|---|---|
| Favorites, Install app, Help Us Grow (modal) buttons (Beta app removed v3.17.681) | auth |
| Global KB link | global_kb and not psa, staff/su |
| Search form, theme toggle, clock | auth |
| Client switcher (`core/_client_switcher.html`, `#orgDropdown`): active client / Global View pill, switch list, new "All clients" link | `current_organization or su or is_staff_user`; Global View entry su or is_staff_user; All clients psa or su |
| Shortcut strip (`core/_shortcut_strip.html`, below the navbar): up to three pinned pages, My Work and Tickets by default, edited with the pencil | MSP staff only (`core/shortcut_strip.py`) |
| Update badge (links to Settings → Updates) when the scheduled check found a newer release | su |
| Customer operations link in the client switcher's current-context block (`core:customer_ops`); also an Operations button on the customer page | `current_organization`; the page itself gates each section by role |

## Settings sidebar additions

Pages reached from the Settings sidebar (`templates/core/_settings_menu.html`)
rather than a top-level menu:

| Page | Sidebar entry | Gate |
|---|---|---|
| Technician Access (`/settings/security/technician-access/`) | Security → Technician Access | su |
| Ticket AI models and customer AI policies (OPTIONAL AI; used only while `psa_ai_enabled` is on) | Integrations → Ticket AI models | su |
| RMM pairing for ticket integration (v3.17.658) | Integrations → Integrations (or Admin → Integrations), then the RMM connection → Configure | admin (Owner or Admin of that customer, staff or su); turning pairing on is a protected change |
| Optional Modules (`/core/settings/modules/`): every optional module, its dependencies, what users see, links to its settings | System → Optional Modules (next to Feature Toggles) | su |

## Customer users

Customer users (`profile.user_type != 'staff'`) get no Modules or Admin menu,
no Asset Setup entry and no staff-gated tabs (Approvals, Knowledge Base, KB
Analytics, Access Management). Pages under `/reports/`, `/crm/` and
`/security/` stay MSP-staff-only in `SectionPermissionMiddleware`; the
customer portal (`portal/base.html`) has its own navigation and is untouched.
