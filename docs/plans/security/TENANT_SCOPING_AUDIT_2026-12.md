# Tenant-scoping audit — RMM data and related surfaces (December 2026)

Roadmap: Phase 51, item 51.90 (shipped v3.17.888) and 51.91 (follow-ups, shipped v3.17.NEXT — see the 51.91 section).

## Source of the findings

The owner's daily audits flagged that RMM devices, software, alerts, device maps and their counts did not apply
the technician's effective customer and device permissions everywhere. No written daily-audit report was found in
`docs/` or `docs/plans/` (searched for "daily audit", "scoping", "tenant", "cross-customer"), so this audit
re-derived every finding from the code. Each finding below names the file and the behaviour before the fix.

## The rule (one helper)

`integrations/rmm_visibility.py` — `rmm_scope(user, action)` returns an `RMMScope` (customers reached, customers
blocked); `scope_devices()` and `scope_device_rows()` (alerts, software) filter querysets with it **before** any
count, aggregate or slice; `can_see_rmm_data()` / `can_see_device()` are the object-level forms.

A device is visible when all of these hold:

| Condition | Source |
|---|---|
| Active MSP technician (customer users never) and not under containment | `psa.visibility.is_msp_staff`, `tech_access.Containment` |
| Device customer settled: `organization` set and `ownership_status = resolved` | `RMMDevice.is_exposed` |
| Single-customer connection: device's customer is the connection's customer | same tenant rule as `rmm_permissions.decision.can` |
| Customer reached by an `integrations_view` grant with record scope "organization" (membership → its subsidiaries; global role → client scope; access groups) **or** a live technician-access assignment there | `accounts.scope.grants_for`, `tech_access.AccessAssignment.live()` |
| Not blocked: no live explicit deny `*` and no live deny override of the action (or `*`) for this technician / their global role / everyone, at this customer, a parent of it, or every customer | `tech_access.ExplicitDeny`, `rmm_permissions.RMMPermissionOverride` |

Alerts additionally honour deny overrides on `alert.view`. Rows hanging off a device (alerts, software, projected
events) are attributed by the **device's** customer, never by the row's stored `organization` (which can lag a move).

Revocation: the scope is computed from current rows on every request and memoised for that request only
(`tech_access.request_cache`, dropped by any write to a rule row), so a revoked assignment, a new deny or a
containment applies on the next request. No cross-request cache holds RMM rows or counts. The navigation decision
cache (keyed by the authorization generation) only decides which links are shown; the pages behind those links
apply the rule themselves.

Parent/child: grants at a parent cover its subsidiaries (unchanged). **Changed:** an explicit deny or a deny /
require-approval override at a parent customer now also covers its subsidiaries — in the list rule and in the
decision engine (`tech_access.resolver._deny`, `rmm_permissions.decision._overrides`), so a deny always beats an
allow inherited from the parent. Allow overrides still apply only at the customer they name.

## Inventory — RMM devices, software, alerts, maps and counts

Legend for the "before" column: **C** effective customer permission, **D** device-level (tenant/single-customer
connection), **P** parent/child, **X** explicit denies / deny overrides, **K** containment, **U** unresolved
ownership hidden, **R** revocation on next request. ✓ honoured, ✗ not honoured, — not applicable.

| # | Surface | Before (C D P X K U R) | Finding | Status |
|---|---|---|---|---|
| 1 | `integrations.views.rmm_devices` list + `total` count | ✗ ✗ ✓ ✗ ✗ ✓ ✓ | Selected customer and **all** subsidiaries, whatever the technician's client scope; denies/containment ignored | Fixed (`scope_devices`, before counting) |
| 2 | `rmm_alerts` list, customer picker | ✗ ✗ ✓ ✗ ✗ ✓ ✓ | Same as 1 | Fixed |
| 3 | `rmm_software` summary (`Count` per title) | ✗ ✗ ✓ ✗ ✗ ✓ ✓ | Same as 1; aggregate over the unscoped rows | Fixed |
| 4 | `rmm_device_detail`, `rmm_device_open` | ✗ ✓ ✓ ✓ ✓ ✓ ✓ | Lookup covered subsidiaries outside the client scope (detail refused only on a block) | Fixed (lookup through the scope; block check kept) |
| 5 | `rmm_detail` (connection page): 20 devices, total/online counts | ✗ ✗ ✗ ✗ ✗ ✗ ✓ | Every customer's devices of the connection, unresolved included, for anyone with read access to the connection (incl. platform staff with a limited client scope) | Fixed |
| 6 | `rmm_review` queue and its counts | ✗ ✗ ✗ ✗ ✗ ✗ ✓ | Link-review devices of customers outside the reviewer's scope | Fixed: resolved devices by the rule; unresolved/moved only for global technicians or those who may decide for the connection |
| 7 | `rmm_device_decide` | ✗ — — ✗ ✗ — ✓ | Could act on a resolved device of a customer the technician can't see | Fixed (refused unless visible) |
| 8 | `rmm_device_map_data` (customer map) | ✗ ✗ — ✗ ✗ ✓ ✓ | Any technician with the customer selected | Fixed |
| 9 | `global_rmm_device_map_data` | ✗ ✗ ✗ ✗ ✗ ✓ ✓ | **Every customer's device locations for any MSP staff member** | Fixed |
| 10 | Global dashboard `g_kpi_rmm`, `g_rmm_alerts` (`core/dashboard_global.py`) | ✓ ✗ ✓ ✗ ✗ ✓ ✓ | integrations_view orgs only; denies, containment, assignment-based reach ignored | Fixed (gate + rows through the rule) |
| 11 | Customer dashboard `kpi_rmm_alerts`, `rmm_alerts`, map (`core/dashboard_widgets.py`) | ✗ ✗ ✓ ✗ ✗ ✓ ✓ | Counted subsidiaries outside scope; widget offered to denied technicians | Fixed (gate `_rmm_reaches`, rows through the rule) |
| 12 | Search + command palette (`core/search_views.SearchScope.rmm_devices`) | ✓ ✗ ✓ ✗ ✗ ✓ ✓ | Denies, containment, single-customer mismatch ignored | Fixed |
| 13 | Recent devices / `core:open_device` (`core/workspace._visible_device_ids`) | ✓ ✗ ✓ ✗ ✗ ✓ ✓ | Same as 12 | Fixed |
| 14 | My Work: RMM alerts panel, device health panel | ✗ ✗ ✓ ✗ ✗ ✓ ✓ | Used `assets_view`, not the RMM rule — counts disagreed with the RMM pages | Fixed |
| 15 | My Work: ownership review count | — — — ✗ ✗ ✓ ✓ | Contained technicians still got the count | Fixed |
| 16 | Client workspace RMM tab and counts (`accounts/client_workspace.py`) | ✗ ✗ ✓ ✗ ✗ ✗ ✓ | `for_organization` only: unresolved state not filtered, subsidiaries outside scope counted | Fixed |
| 17 | Asset list RMM filters/columns (`assets/list_filters.py`) | ✗ ✓ — ✗ ✗ ✓ ✓ | Online/offline/alert state shown or filterable without RMM access | Fixed |
| 18 | Asset detail RMM tab (`assets/views.py`, `can_see_rmm_data`) | ✓ ✗ ✓ ✗ ✗ ✓ ✓ | Helper ignored denies and containment | Fixed (helper rewritten on the rule) |
| 19 | Asset → Generate profile document (an **export** into a Document) | ✗ ✗ — ✗ ✗ ✓ ✓ | RMM data (incl. software) written into a document **by any user with docs/asset rights, including customer users** | Fixed (only for a technician who may see the data) |
| 20 | Device Workspace (`assets/workspace_views.py`) | ✗ ✓ ✓ ✓ ✓ ✓ ✓ | Showed RMM data to every technician not blocked | Fixed (rule applied; page still opens) |
| 21 | Device Workspace events panel | ✗ — — ✗ ✗ — ✓ | RMM-sourced events by `events_view` only | Fixed (`events.views.scoped_events`) |
| 22 | Ticket page RMM summary (`psa/views.py`) | ✓ ✗ ✓ ✗ ✗ ✓ ✓ | Through `can_see_rmm_data` | Fixed by 18 |
| 23 | New ticket prefilled from an RMM alert (`?rmm_alert=`) | ✗ ✗ — ✗ ✗ ✓ ✓ | Alert text readable for any staff member | Fixed |
| 24 | Customer operations alert section (`core/customer_ops.py`) | ✗ ✗ — ✗ ✗ ✓ ✓ | **Customer users with `integrations_view` and every staff member got alert device names and messages** | Fixed |
| 25 | Security alert "related devices" (`security_alerts/related.py`) | ✗ ✓ ✓ ✓ ✓ ✓ ✓ | Subsidiaries outside scope | Fixed |
| 26 | Troubleshoot device lookup (`psa_ai/services/troubleshoot.device_visible`, OPTIONAL AI) | ✗ ✗ — ✓ ✓ ✓ ✓ | AI capability only | Fixed (rule added) |
| 27 | My Work remote sessions (`psa_ai/workspace_sources.py`) | ✗ ✗ — ✗ ✗ ✓ ✓ | Device names by audit rows | Fixed |
| 28 | Software compliance report (`reports/views.software_compliance_report`) | ✗ ✗ — ✗ ✗ ✓ ✓ | **Every MSP staff member saw every customer's software and devices** | Fixed |
| 29 | MDM unified device report + CSV export (`mdm/summary.unified_rows`) | ✗ ✗ — ✗ ✗ ✓ ✓ | RMM columns by MDM permission only | Fixed (RMM part through the rule) |
| 30 | Operational events from RMM alerts (`events/sources.py`, `events/views.py`) | ✗ — — ✗ ✗ ✗ ✓ | Event customer taken from the alert row (could lag a move or point at the old customer); listed by `events_view` only | Fixed (device customer; RMM events through the rule) |
| 31 | Customer health score RMM signals (`health_score`) | ✗ — — ✗ ✗ ✗ ✓ | Alerts counted by the alert row's stored customer; device names shown to staff without RMM access | Fixed (device customer; signals hidden without RMM access, old snapshots recognised by key) |
| 32 | Customer 360 infrastructure sync / observed security (`customer360/infra_sync.py`, `security_observed.py`) | — ✓ — — — ✓ — | Background jobs per customer, by device customer, resolved only; display follows Customer 360 permissions | OK (reviewed) |
| 33 | Application switcher RMM facts (`core/app_switcher._rmm_facts`) | — — — — — ✓ — | Connection → customers mapping, no device rows | OK (reviewed) |
| 34 | `rmm_organization_mapping` (connection admin) | — — — — — — — | RMM client/site names and per-site counts, `integrations_configure` (admin) on the connection; in Global View the platform rule of A2 applies | Platform administrators only since 51.91 (A2: a narrowed technician is not a platform administrator) |
| 35 | Report widget "delayed events" (`reports/widget_sources.py`) | ✗ | Report-level customer scope, not the viewer's RMM rule | **Fixed 51.91** (`_rmm_events_scoped`: RMM-projected events by the viewer's `rmm_scope`, as `events.views.scoped_events`) |
| 36 | REST API (`api/`) | — | No RMM device/alert/software endpoint exists | n/a |

## Other areas reviewed for the same class of problem

Reviewed at e132db1 (code reading; the fixed item is covered by a test). "Same permission model" means the area
decides by customer reach (client scope / memberships / access groups) — those use `accounts.scope` /
`orgs_with_perm` already, or were moved onto the client-scope rule here.

| # | Severity | Area / location | Finding | Status |
|---|---|---|---|---|
| A1 | High | Compliance evidence packs, checklists, report PDF, enrolment, re-certification (`compliance/views.py` `_user_can_access_pack`, used by every view) | Any MSP staff member passed for any `org_id` in the URL (view, edit, export ZIP/PDF), whatever their client scope; `/compliance/` is not a gated section | **Fixed**: staff reach only the customers of their client scope (`staff_client_org_ids`); test `compliance/tests.py::EvidencePackTests` |
| A2 | High | Platform connections in Global View (`integrations/ownership.py` `can_view_platform` / `connection_queryset`): Microsoft 365 detail (tenant users, licenses, mailboxes, roles), and PSA/RMM/UniFi/Omada/Grandstream connection pages | Platform access comes from the global role flag alone; a technician limited to some customers whose role holds `integrations_view` sees (and with sync/configure, changes) every customer's own connections in Global View. Restricted technicians normally land inside a customer (no Global View), which limits but does not close this | **Fixed 51.91** (both: platform rights need every customer; a narrowed technician opens only connections owned by customers their flag reaches — see below) |
| A3 | High | Security alerts, incidents, threat overview, Security Overview widgets, mobile dashboard (`security_alerts/views.py` `_user_orgs` → `filter(organization__in=…)`, `security_alerts/overview.py`, `api_mobile/views_dashboard.py`) | Scoped on `organization` (the MSP tenant that owns the connection) instead of the customer (`client_org`, else `organization`, the rule `executive/metrics.py`, `health_score` and `security_alerts/related.py` use) | **Fixed 51.91** (`executive.metrics.limit_customer_or_owner` in `views._by_customer`, `overview._by_customer`, report widgets and the mobile dashboard) |
| A4 | Medium | `security_alerts/views.py` `_owner_org` and forms | A new vendor connection / rule / SIEM endpoint created by a staff member without a membership is owned by the first organization row; the customer picker lists every customer | **Fixed 51.91** (`forms.CustomerScopeMixin`: customer and owner pickers limited to the reach for the action; the owner is chosen, defaulting to the user's membership or the only customer in reach, never guessed) |
| A5 | Low | `integrations/views.integration_list` Global View picker | Lists every active customer name to any staff member | **Fixed 51.91** (`navigable_org_ids`, as the customer switcher) |
| A6 | Low | Licensing Pax8 sync (`licensing/sync.py` `_pax8_map`) | An unmapped company is attributed to the customer with exactly the same name (unique, recorded) | Accepted for now (name match is exact, unique and recorded); not part of 51.91 |
| A7 | Info | Customer 360 (`customer360/access.py` `_can_view`) | Client scope **or** any membership (membership outside the client scope still grants view), same as the customer page | **Decided 51.91: stricter** — see below |
| A8 | Info | `api/scoping.py` `_user_reach_ids` | Staff reach every customer regardless of client scope; every consumer in these areas adds `filter_by_org_perm`, so nothing leaks today | Note for new API views |

Checked and found consistent with the rule (scoping call): Microsoft 365 documents (`integrations/m365docs/access.py`,
`has_perm_for_org`), M365 on tickets (`psa/views.py`, `filter_by_org_perm`), Customer 360 M365/RMM sync (by device or
connection customer, platform connections skipped), MDM pages and report (`mdm/access.py` on `orgs_with_perm`, unmapped
rows only with global reach), backups (`backup_monitoring/access.py` on `orgs_with_perm`, unmapped rows only with
global reach, customer report CSV/PDF through `allowed_orgs`), Customer 360 views, export and API (`access.get_org_or_404`,
`filter_by_org_perm`), vendor accounts (`customer360/vendor_accounts.visible_org_ids`), licensing (`licensing/access.py`,
`orgs_with_perm('assets_view')`, CSV through the same rows), distributors and accounting (platform administrators only).

## 51.91 follow-ups (shipped v3.17.NEXT)

**A2 — platform connections.** `integrations/ownership.py`: `can_view_platform` / `can_sync_platform` /
`can_manage_platform` now also need the flag to reach every customer (`orgs_with_perm(user, flag) is None`: client
scope "all", record scope "organization", or an access group covering every customer). That one change closes every
platform-wide surface for a narrowed technician: platform-owned connections, unassigned data and review queues, the
site → customer mapping (it lists every customer), "Make platform-owned", owner choices and the failing-sync count.
Customer-owned connections stay reachable in global view through `platform_scope(user, level)` — the customers where
a global-role flag admitting the level (view/sync/configure) reaches — for read and sync only; `integration_access`
and `connection_queryset` apply it, so a technician limited to customer A opens A's Microsoft 365 tenant page and
never B's. Creating, editing and deleting a customer's connection happens inside that customer. Superusers and
technicians who reach every customer see no change. In practice a client-scoped technician is placed inside a
customer by `CurrentOrganizationMiddleware` (no Global View), so `platform_scope` matters where a request still runs
without a customer: a technician with no customer in reach, or one whose global role is limited to assigned / own
records (that one is no longer platform staff either: connections have no assignee). Test:
`integrations/tests_platform_scope_51_91.py`.

**A3 — security alerts by customer.** Alerts and incidents are visible where their customer (`client_org`, else
the owning tenant) is in reach: lists, details, triage actions, bulk actions, the alert's incident list, Threat
Overview, the Security Overview widgets, the report widgets (`security_alerts_24h`, `security_alerts_open_critical`,
`alerts_by_severity`) and the mobile dashboard. Vendor connections, SIEM endpoints, alert rules and SLA policies stay
owned by their tenant and, when pinned to a customer, need that customer in reach too. Note: a technician limited to
customer A now sees A's alerts that arrive on the MSP's own connection (before: none), and a technician limited to the
MSP tenant no longer sees every customer's alerts on it. Test: `security_alerts/tests_customer_scope.py`.

**A4 — pickers.** The customer picker (`client_org`, a rule's `match_client_org`) lists only customers in reach for
the action (an existing record's current customer stays selectable); a new record gets an Owner picker over the same
customers, defaulting to the user's membership there or the only customer in reach. Without a default the form asks
instead of taking the first organization row.

**A5 — Integrations page picker.** Global-view picker lists `navigable_org_ids` (client scope plus access groups),
the same list as the customer switcher.

**A7 — decision: a membership outside a technician's client scope does not open Customer 360.** Chosen as the
stricter behaviour consistent with the other workspaces: memberships do not add to a global role (117.1);
`orgs_with_perm` / `accessible_org_ids` (the Customer 360 views' own row rule) already exclude it; the client
workspace shows data tabs only for customers the technician may switch to (`authorized_organizations`, the client
scope plus access groups). A staff member without a global role keeps their memberships' customers inside the
client scope (`staff_client_org_ids`). The customer page (`accounts.views.organization_detail`) still shows the bare
record to such a member — no data tabs. Test: `customer360/tests/test_access_scope_51_91.py`.

**#35 — report widget delayed events.** RMM-projected operational events follow the viewer's RMM rule
(`rmm_scope(user, alert.view)`); a render without a viewing user and without every client shows none of them.
Test: `reports/tests_widget_rmm_scope_51_91.py`.

## Tests

`integrations/tests_tenant_scope_matrix.py`: customers MSP / parent / subsidiary / unrelated; devices per customer
plus a single-customer-connection mismatch and an unresolved device (with alert and software rows still filed under
the parent); actors full / parent-limited / subsidiary-limited / denied at parent / deny override / contained /
revoked assignment / customer user. Asserts rows, counts, alert and software rows, device detail, both maps, the
global and customer dashboard widgets, search, My Work panels, the connection page and the software compliance
report agree for each actor.

Query budgets: the scope costs one query per request in the usual case (containment, `*` deny and deny override
existence checked together; rows read only when one exists), shared by the device and alert scopes; the customer list
of deny overrides now reads parent customers in the same query. `psa:ticket_detail` was raised by one
(`core/tests/test_page_budgets.py`, reason noted); every other page stays within its ceiling.
