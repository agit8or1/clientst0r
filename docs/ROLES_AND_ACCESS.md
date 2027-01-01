# Roles and access

How Clientst0r decides who may do what, for MSP staff and for customer users. Everything here is enforced on the
server; hiding a button is never the check.

<!-- guide-figure: guide-roles -->
![Roles with numbered callouts on the built-in roles, Create custom role, Compare, Why does someone have access, and Access groups](images/guides/guide-roles.png "Administration → Users & Access → Roles.")

1. Built-in roles. Assign one to a person, or copy it as the start of a custom role.
2. Create a custom role with exactly the permissions you choose.
3. Compare roles side by side.
4. Why does someone have access? Pick a person and a permission to see which role grants it.
5. Access groups: limit which customers a group of technicians can see.
<!-- /guide-figure -->

## Concepts

- **Permission**: one named capability, such as `tickets_edit` or `contracts_countersign`. Every permission is listed
  in the permission registry (`accounts/permission_registry.py`) with its module, kind of action, sensitivity, whether
  a customer role may hold it, and a description. New sensitive permissions are always off by default.
- **Role**: a set of permissions (a role template). Built-in roles ship with the product. Custom roles belong to one
  organization. Roles can be created, cloned, renamed and archived. Archiving keeps a role on the people who hold it
  but stops anyone assigning it again.
- **Membership**: a person's access to one organization. It has a primary role, optional *additional roles*, and a
  *record scope*.
- **Global role** (MSP staff only): the role a technician holds across clients. Its *client scope* decides which
  clients it reaches: all of them, the clients where the technician has a live technician access assignment, or a
  selected list (with their subsidiaries).
- **Record scope**: within an organization, a membership or global role covers the whole organization, only the
  records assigned to the person, or only the records they created.

## How roles combine

- Roles add up **within one membership**: the primary role plus the additional roles, evaluated at that organization.
- Each grant keeps its own scope. A permission from one organization never applies in another. A wide view in one
  grant never widens a narrow edit right in another. Example: *edit own tickets* at Customer A plus *view all
  tickets* at Customer B does not let you edit someone else's ticket anywhere.
- A parent organization's membership covers its subsidiaries.
- Customer users are evaluated for the organization they have selected. A permission from one customer's membership
  does not open a page while another customer is selected. `user_has_perm_any_org` is the explicit cross-organization
  helper for the few places (background jobs, menus) that need "anywhere".
- *Staff only* permissions (internal notes, quotes, CRM, resourcing team data, AI and similar) never
  take effect for a customer user, whatever their role says.

## Access groups

An access group (Users & Access → Access groups) is a named group of MSP staff that carries an optional internal
role, optional **per-feature permissions**, and a customer scope: every customer, or chosen customers and their
subsidiaries. Each member holds the group's role and its per-feature permissions at those customers **in addition
to** their own access (global role inside their client scope, and their memberships). Effective access is the
union; a group never removes anything.

- Resolved where every other permission is: `user_has_org_perm`, `user_has_perm`, `orgs_with_perm` and the row
  scoping in `accounts.scope` add one grant per group, each with the group's own customers. Pages, the API,
  background jobs and the "why does this person have access" page all see the same answer. Removing a member or
  deleting the group revokes the access at the next check.
- Row scope stays per permission. `staff_client_org_ids` and `core.tenancy.accessible_org_ids` /
  `scope_to_request` are the technician's own client scope and never include group customers; group customers are
  added only where the permission is named (`orgs_with_perm`, `filter_by_org_perm`, `accounts.scope`,
  `scope_to_request(..., perm=...)`, workflow rules under `psa_manage_workflow_rules`). The customer switcher
  (`navigable_org_ids`) lets a member select a group customer; there, and whenever a customer is selected,
  `user_has_perm` answers for that customer. MSP-wide checks (single sign-on, payment gateways, platform integrations, MSP-wide report
  figures) count a group only when it covers every customer, like a global role.
- Groups hold MSP staff only; adding a customer user is refused wherever it is attempted. A group never sets the
  superuser or Django staff flag and never grants an RMM tier: tiers come from the global role, which needs a
  protected change.
- Managing groups needs `roles_manage` across every customer. A group whose role is privileged also needs that level
  (`org_owner` for an owner role, `org_manage_privileged` otherwise); only a superuser manages a group whose role
  holds permissions they lack, or a group they belong to. Every change is in the audit trail with before / after.
- The same groups receive technician access presets on the Technician Access page.
- Default groups, created once and empty: L1 Tech, L2 Tech, L3 Tech, Managers, Sales, Sales Managers, Owners,
  Administrators, Billing, Auditors — each with the matching built-in role, scope all customers.

### Per-feature permissions

The group page has a **Permissions by feature** table: one row per feature module (Tickets & queues, Assets &
inventory, Billing & finance, Operations, ...) with an access level, and an **Advanced** list per module to tick
single permissions. This lets a group say, for example, "edit Operations (vehicles), view Procurement, nothing in
Sales & CRM" without creating a role for that combination. A group can use a role, per-feature permissions, or
both; a member holds the union, at the group's customers only.

| Level | What it gives in the module |
|-------|-----------------------------|
| None | Nothing. |
| View | Permissions whose action is view or download. |
| Edit | View, plus create and edit. |
| Full | Edit, plus everything else: assign, delete, approve, send, export, reveal, run, settings, audit history, sign. |
| Custom | Shown when the ticked permissions match no level exactly (set under Advanced). |

- The mapping lives in one place, `accounts/group_features.py` (`ACTION_LEVEL`, with `KEY_LEVEL` moving a few
  permissions up a level: viewing tickets of every customer, the ticket routing tools, financial and margin
  figures, signed agreements, connected applications and raw synced data are Full; running a monitor check now is
  Edit; viewing the audit trail is View). Member and invitation management belong to no level and can only be
  ticked under Advanced.
- What is stored is the list of permissions, not the level: a permission added to Clientst0r later is not given
  to a group until an administrator picks it.
- A group's per-feature permissions never include critical permissions (user, role and ownership
  administration, security and platform settings, API keys), ownership, or customer-portal permissions. Those
  are refused on save and ignored if present. A group's role is still the only way a group carries critical
  permissions, under the rules for privileged roles below.
- Each row shows how many of the module's permissions the group's role already gives ("From the role"), and the
  Advanced list marks them; lowering a level never takes away what the role gives.
- "Why does this person have access" (Roles → Why) names the group and says whether its role or its per-feature
  permissions gave the permission; the Technician Access "why" page lists the group's per-feature permissions.

**Who can edit them.** The same rule as for the group itself: `roles_manage` across every customer (superusers
always), never a group you are a member of, and nobody but a superuser can give a permission they do not hold
themselves across every customer, or change a group whose role or per-feature permissions hold one. Like a change
of the group's role, a change of its per-feature permissions applies on save (no second approval); adding a member
who would gain technician access presets still waits for a second administrator. Every change is in the audit
trail with the group before and after and the permissions added and removed (`access_group.updated`,
`access_group.features_reset`).

**Defaults.** Custom groups start with none (they hold only their role). Each default group starts with the
per-feature permissions below, which are always within its built-in role, so they show its purpose and keep it
working if the role is later removed. **Reset to defaults** on a default group's page puts them back.

| Group | Default per-feature permissions |
|-------|----------------------------------|
| L1 Tech | Tickets Edit; Assets, Documentation, Knowledge base, Files, Passwords (list only), Monitoring, Backup, Security alerts, Procurement, Operations View; Service management view plus filing changes and problems; dashboards; AI suggestions view (OPTIONAL AI). Billing, Sales, Contracts, Pricing: None. |
| L2 Tech | As L1, plus Documentation and Files Edit, assets and KB articles edit, run monitor checks, acknowledge security alerts and link events, propose catalog changes, export reports. |
| L3 Tech | As L2, plus ticket assignment, Assets, Knowledge base (no publishing) and Monitoring Edit, implement changes, assign and resolve problems. |
| Managers | Service management Full; tickets including assignment, every customer's tickets, sharing and routing; Assets, Files and Monitoring Edit; documentation and KB including publishing; requisitions including approval; SLA, capacity and dashboard reports; leave approval; low-risk AI actions and approvals (OPTIONAL AI); vehicles, wallboard, workflow rules, timesheets. |
| Sales | Leads, pipeline and draft quotes; contract drafts with pricing and submission for approval; view and file tickets; Files Edit; dashboards. |
| Sales Managers | As Sales, plus campaigns, forecast, sending quotes, discount and commission approval, signed agreements, dashboard editing and report export, pricing discount approval. |
| Owners | Everything the Owner role holds that a group may give (critical and ownership permissions stay with the role). |
| Administrators | Service management, Documentation, Knowledge base, Files, Monitoring, Backup, Security alerts (not connections) and Operations Full; tickets and routing; assets; integration view and sync; licensing; reports and health score settings; API access; audit view. Member and role administration stay with the role. |
| Billing | Billing (invoices, payments, approvals, credits, charges, tax settings), Pricing & rate cards Full; financial and profitability reports, scheduled reports, pricing recommendations; contracts with pricing and signed agreements; quotes, tickets, Procurement View; payroll export. |
| Auditors | View across tickets (including every customer's and internal notes), service management, assets, documentation, KB, monitoring, backup, security alerts, integrations, CRM and quotes, contracts, procurement, reports, audit trail and vehicles. Nothing else. |

On upgrade, a default group gets these defaults only if that widens nothing: every default permission must already
be given by the role the group carries now, and the group must have no per-feature permissions yet. A default group
whose role an administrator changed or removed is left empty; its page shows that it differs from the defaults and
offers **Reset to defaults**, which follows the editing rule above.

## Helpers for application code

| Question | Helper |
|---|---|
| May this user do X at this organization? | `accounts.permission_utils.user_has_org_perm(user, org, perm)` |
| May this user do X at the selected organization? | `user_has_perm(user, perm)` (in a request) |
| Anywhere at all (explicitly cross-organization)? | `user_has_perm_any_org(user, perm)` |
| Which rows of a queryset may this user act on? | `accounts.scope.scoped_queryset(qs, user, perm, ...)` |
| This one record? | `accounts.scope.can_access_object(user, perm, obj, ...)` |
| Which portal tickets may a customer user see? | `accounts.scope.portal_ticket_queryset(qs, membership, user)` |
| Contract actions | `accounts.contract_access.can_contract(user, contract_org, action, contract=None)` |
| Should this person receive an alert about X? | `accounts.alert_access.may_receive_alert(user, perm, organization, obj)` |
| Why does someone have access? | `explain_access(user, org, perm)`, also the **Why?** page |

Check alert recipients both when the alert is generated and again when it is delivered, so someone whose access was
revoked in between gets nothing.

MSP-wide capabilities that are not about one customer (payroll, timesheet review, fleet, the scheduling wallboard,
report exports with no customer selected) use `staff_holds_everywhere(user, perm)`; per-customer staff capabilities
use `staff_holds_at(user, org, perm)`. Both keep the earlier behaviour for a Django-staff account with no role at
all. Fleet (`/vehicles/`) and report exports (`?format=csv|pdf|xlsx` under `/reports/`, generated report
downloads) are gated by URL in `SectionPermissionMiddleware`.

Since the 64.8 enforcement release every registry permission is checked except two that are **reserved**
(registry status `unimplemented`, shown as "Not yet implemented" in the role editor): `portal_contract_review` (there
is no customer page for reading contracts yet; signers use the signing link) and `vault_export` (no bulk vault export
exists). They are stored so roles keep their intent, but granting them allows nothing until the feature exists.

Report pages show their CSV / PDF / spreadsheet buttons and generated-report downloads only when the signed-in
staff member holds `reports_export` (at the selected customer, or for every customer when none is selected): the
`can_export_reports` template flag (`accounts.context_processors.report_export`) uses the same rule as the server-side
refusal (`accounts.permission_utils.can_export_reports`).

## Contracts

Provider actions need `contracts_view` plus the action's own permission for that customer: view pricing, edit drafts,
submit for approval, approve, send, manage signing links, countersign, void, download signed copies, view the audit
trail. Templates and contract settings are provider-wide. Nobody approves a contract version they wrote or submitted.

Customer actions come from the customer membership: **Contract Reviewer** (reserved until the portal has a contract
page; today it grants only the agreement view it includes) reads contracts sent to the customer,
**Authorized Contract Signer** signs them (only through a membership in the contract's own customer, not a parent's),
and **Billing Contact** sees pricing and invoices. A **Customer Administrator is not a signer** unless the Authorized
Contract Signer role is added. External signers without an account are handled by the contracts app's signing link,
which opens exactly one contract version and nothing else.

## Delegation and escalation protection

1. Superusers may assign anything; it is still audited.
2. Nobody changes their own role, scope or membership status.
3. Managing ordinary members needs `org_manage_members` at **that** organization: the one in the URL, not the one
   selected in the session. Assigning or removing a *privileged* role needs `org_manage_privileged` as well. A role
   is privileged when it holds a critical permission (user, role, settings, security or platform administration, an
   RMM tier, or ownership).
4. **Subset rule**: you can only hand out a role whose permissions you hold yourself at that organization, including
   additional roles.
5. **Ownership** is never assigned through member or role forms. It moves only through **Transfer ownership**, which
   asks for your password and the organization's name and is recorded.
6. Customer administrators assign customer roles only. They never assign roles to MSP staff or superusers, and never
   platform roles.
7. Organization settings never confer platform access. Superuser, staff type, global roles and client scope are
   changed by superusers only.
8. You can not edit, suspend or remove a member whose access exceeds yours.
9. The **last active owner** of an organization can not be removed, suspended, demoted or deactivated. Transfer
   ownership first.
10. Moving an organization under another parent needs settings rights at both. Creating organizations is for MSP
    staff and superusers.

There is no impersonation ("log in as") feature. If one is added, it needs its own permission and audit trail.

Every refusal of a privileged action is written to the audit log (`delegation.denied` / `access.denied`).

## Audit trail

Role, membership, additional-role, scope, global-role, account-status, invitation and ownership changes are written to
the audit log with before and after values. Values are reduced to safe forms: permission booleans, role names and ids,
scope names. Passwords, secrets, tokens and signing links are never recorded.

## Role management pages

| Page | URL |
|---|---|
| Roles (list, built-in / customized badges, unused roles) | `/accounts/roles/` |
| Role detail (holders, permissions by module) | `/accounts/roles/<id>/` |
| Create / edit with preview before saving | `/accounts/roles/create/`, `/accounts/roles/<id>/edit/` |
| Clone / archive | `/accounts/roles/<id>/clone/`, `/accounts/roles/<id>/archive/` (POST) |
| Compare roles | `/accounts/roles/compare/` |
| Why does someone have access? | `/accounts/roles/why/` |
| Permission catalog (and unassigned permissions) | `/accounts/roles/catalog/` |
| Customer portal access settings | `/accounts/roles/portal-access/` |
| Assign a member's roles and record scope | `/accounts/members/<user_id>/assign-role/` |
| Assignments to review (superuser) | `/accounts/roles/review/` |
| Transfer ownership | `/accounts/organizations/<id>/transfer-ownership/` |

## Upgrading from earlier releases

The upgrade never infers authority from a username, email address or job title, never removes an owner and never
silently grants a powerful role.

- Existing custom roles keep what they could do. New permissions that split an old one are switched on where the old
  permission was: role management and privileged member management where the role managed settings (and members),
  quotes where the role could edit anything, and internal ticket notes, which every staff member could see before.
  Portal behaviour everyone had (organization-wide shared tickets, filing and replying, deciding client approvals,
  coworkers' agreement signatures) stays on for custom role templates; for simple-role memberships it became an
  explicit grant in v3.17.888 (see "Customer portal permissions"). Invoice approval, credit memos and charges follow
  `billing_send_invoices`, commissions follow `crm_view_forecast`, timesheet approval follows
  `resourcing_approve_leave`, the wallboard and workflow rules follow `org_manage_settings`, fleet management follows
  any write permission, password reveal approval and stored device configurations follow `vault_view_password`,
  synced PSA data follows `integrations_view`, and report export and fleet viewing stay on. Internal documentation for
  customer users (`docs_view_internal`) is never granted automatically. Contract permissions, ownership and payroll go
  only to Owner and Full Administrator style system roles. Billing contact, contract reviewer and signer are never
  granted automatically. Memberships on a simple role (Owner, Admin, Editor, Read-only) follow the same rules.
- The existing **Owner** template and the **RMM L1/L2/L3** templates are adopted as the built-in Owner and Level 1–3
  Technician roles. Adoption only adds permissions. New built-in roles are created next to them. An existing role
  with the same name as a new built-in is left alone and listed for review.
- Built-in roles have plain display names: L1 Tech, L2 Tech, L3 Tech (were RMM L1 — Help Desk, RMM L2 —
  Technician, RMM L3 — Senior Technician), Manager (Service Manager), Sales (Sales Representative) and Auditor
  (Internal Read-Only / Auditor). A role an administrator renamed keeps its name. Renaming changes no permission.
  The older templates without a seed key (Administrator, Editor, Read-Only, Help Desk, IT Manager, Documentation
  Writer, Platform Administrator) are shown as **Legacy roles**; they keep working and stay assignable.
- Built-in roles carry a version and checksum. A later release upgrades a built-in role only if nobody changed it.
  A customized one is kept and listed for review.
- Whatever needs a person's decision goes on the review list (the **Review** page and
  `manage.py roles_migration_report`):
  - MSP staff without a global role;
  - customer users still on a simple Owner, Admin or Editor role;
  - customer users holding a role with internal permissions;
  - memberships where a template overrides an Owner or Admin simple role;
  - owner memberships of deactivated accounts;
  - organizations with no active owner.

  Listing an item changes nothing.

Commands:

    manage.py seed_roles                  create / adopt / upgrade the built-in roles (idempotent)
    manage.py roles_migration_report      list the review items (--refresh, --json, --all)
    manage.py roles_matrix                regenerate the tables below (--check in CI)
    manage.py portal_access_impact        customer portal permissions: impact report (--json, --apply, --restore, --revert)

## Customer portal permissions

Every portal capability beyond reading one's own tickets is an explicit grant (since v3.17.888):

| Capability | Permission | Granted by |
|---|---|---|
| See the customer's tickets, not only one's own | `portal_tickets_view_org` | Customer Administrator, Customer Manager, **Organization Ticket Viewer** add-on, simple Owner / Admin / Editor |
| File tickets and service requests | `portal_tickets_create` | Customer Administrator, Customer Manager, Customer Standard User, **Ticket Contributor** add-on, simple Owner / Admin / Editor |
| Reply, secure reply, escalate, vote | `portal_tickets_reply` | the same as filing |
| Decide client approvals | `portal_approve_requests` | Customer Administrator, Customer Manager, **Request Approver** add-on (also a default approver), **Named Approver** add-on (only request types naming the person), simple Owner / Admin |
| Coworkers' agreement signatures and evidence | `portal_agreements_view_org` | Customer Administrator, Customer Manager, Contract Reviewer, Authorized Contract Signer, **Agreement Evidence Viewer** add-on |
| Co-managed IT: the customer's assets and documentation in the portal, while the MSP has co-managed access on for the customer (77.10) | `portal_comanaged_it` | **Co-managed IT** add-on only (with the organization's tickets, filing and replying); see [Customer portal → Co-managed IT access](CUSTOMER_PORTAL.md#co-managed-it-access) |

- **Own tickets** are the ones the person filed, or that name them as requester or contact (by e-mail address).
  A person who changes their own address confirms it through a link sent to the new one (v3.17.930).
  Lists, ticket pages, search, dashboard tiles, the mobile API and every count use the same rule
  (`psa.visibility.customer_ticket_q`), so a count never includes a coworker's ticket the person cannot open.
- **New portal users** (the Invite button on the customer page, without a role choice) get the simple Read-Only role
  plus the Ticket Contributor add-on: their own tickets, filing and replying, nothing organization-wide. Ticking
  "portal admin" does not grant organization-wide access; add the add-ons (or a customer role) for that.
- **Simple roles** (memberships without a role template) no longer imply portal permissions: Owner and Admin are the
  customer's administrators and keep all five; Editor sees the organization's tickets and may file and reply, but
  does not approve or see coworkers' agreement evidence; Read-Only holds none.
  Role templates are unchanged.
- **Customer administrator**: the Customer Administrator and Customer Manager roles and the simple Owner / Admin
  roles. They keep organization-wide tickets, approvals and agreement evidence.
- **Revoked access**: a suspended membership or a deactivated account has no portal access at all (direct URLs
  are 404, nothing is listed or counted, the mobile API refuses them). E-mail to the support mailbox is a separate
  channel that threads by address and never signs anyone in: a revoked member's message is not linked to their
  account and gives no portal access.
- Server-side checks: every portal view that lists, shows or changes tickets, requests, approvals or agreement
  evidence checks the permission, not only the menu; another customer's records are 404.

### Upgrading: impact report, migration and restoring access

Before this release every simple-role membership held all five portal permissions. The upgrade migration
(`portal 0003_portal_access_explicit_grants`) keeps legitimate access by adding add-on roles to active, template-less
memberships of active customer users, and records each one (`PortalAccessGrant`):

- simple Read-Only members (everyone invited through the portal so far) keep filing and replying: **Ticket
  Contributor**;
- portal administrators (`is_org_admin`) keep organization-wide tickets, approvals and agreement evidence:
  **Organization Ticket Viewer**, **Request Approver**, **Agreement Evidence Viewer**;
- people named as approvers of a request type at the customer keep approving the types that name them: **Named
  Approver** (unlike Request Approver, it does not make them a default approver for request types without names).

Everyone else gets the new defaults: their own tickets, no approvals, only their own agreement signatures. Custom
role templates and the built-in customer roles keep exactly what they grant.

1. **Before upgrading** (CLI installs: after `git pull`, before `manage.py migrate`; or on a staging copy), run the
   read-only impact report:

       manage.py portal_access_impact             # per customer: who loses what, with counts
       manage.py portal_access_impact --json      # the same as JSON (for a spreadsheet or ticket)
       manage.py portal_access_impact --customer 12

   It lists, per customer, the memberships whose access changes (organization's tickets, filing, replying,
   approvals, agreement evidence), the explicit grants that keep access (planned or applied), revoked / inactive
   memberships (which have no access either way), and customers left with nobody who can approve requests. After
   the upgrade the same command shows the grants as applied.
2. **Upgrade** as usual (Settings → Updates). The migration applies the grants. `manage.py portal_access_impact
   --apply` does the same again (idempotent), e.g. after `manage.py seed_roles` created a missing add-on role.
3. **Restore access** where the report shows a legitimate loss:
   - one person or a whole customer gets back all five permissions:
     `manage.py portal_access_impact --restore --membership 345` or `--restore --customer 12`;
   - or, in the UI, add the add-on role (or a customer role) on the member's page
     (`/accounts/members/<user_id>/assign-role/`).
4. **Undo the recorded grants**: `manage.py portal_access_impact --revert [--customer 12] [--membership 345]`
   removes only add-ons the migration or the command added, never one given by hand. Reversing the migration
   (`manage.py migrate portal 0002`) removes the migration's grants; the simple-role rule itself changes with the
   code, so to put everyone back as before use `--restore` per customer.

Every `--apply`, `--restore` and `--revert` writes an audit log entry.

## Technician access, RMM tiers and OPTIONAL AI

Ticket AI (OPTIONAL AI, gated by `psa_ai_enabled`), RMM and remote-access capabilities are not role permissions.
They are decided per customer by technician access assignments (one customer each, with expiry) and the RMM tier of
the technician's global role. See [TECHNICIAN_ACCESS.md](TECHNICIAN_ACCESS.md).

<!-- BEGIN GENERATED: manage.py roles_matrix -->
## Default role matrix

Generated from `accounts/role_seeds.py`. A blank cell means the role does not hold the permission. Roles adopted from earlier releases (Owner, RMM L1/L2/L3) keep the permissions they already had; the columns show their built-in definition.

### Internal roles

| Permission | Organization Owner | Organization Administrator | Service Manager | Level 1 Technician | Level 2 Technician | Level 3 Technician | Security Analyst | Security Administrator | Sales Representative | Sales Manager | Billing / Finance | Internal Read-Only / Auditor |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Organization & users** | | | | | | | | | | | | |
| `org_view_members` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `org_invite_members` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `org_manage_members` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `org_manage_privileged` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `roles_manage` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `org_manage_settings` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `org_owner` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Tickets & queues** | | | | | | | | | | | | |
| `tickets_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `tickets_create` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |
| `tickets_edit` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `tickets_assign` | ✔ | ✔ | ✔ |  |  | ✔ |  |  |  |  |  |  |
| `tickets_view_all` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  | ✔ |
| `tickets_close` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |
| `tickets_delete` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `tickets_view_internal` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `outsourcing_share_tickets` | ✔ |  | ✔ |  |  |  |  |  |  |  |  |  |
| `routing_manage_rules` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `routing_test` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `routing_override` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| **Service management** | | | | | | | | | | | | |
| `change_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  | ✔ |
| `change_create` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |
| `change_approve_cab` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `change_implement` | ✔ | ✔ | ✔ |  |  | ✔ |  |  |  |  |  |  |
| `problem_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  | ✔ |
| `problem_create` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |
| `problem_assign` | ✔ | ✔ | ✔ |  |  | ✔ |  |  |  |  |  |  |
| `problem_resolve` | ✔ | ✔ | ✔ |  |  | ✔ |  |  |  |  |  |  |
| `release_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  | ✔ |
| `release_manage` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `release_freeze` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `catalog_propose_change` | ✔ | ✔ | ✔ |  | ✔ | ✔ |  |  |  |  |  |  |
| `catalog_approve_change` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| **Assets & inventory** | | | | | | | | | | | | |
| `assets_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `assets_create` | ✔ | ✔ | ✔ |  |  | ✔ |  |  |  |  |  |  |
| `assets_edit` | ✔ | ✔ | ✔ |  | ✔ | ✔ |  |  |  |  |  |  |
| `assets_delete` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `netconfig_view_configs` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Documentation** | | | | | | | | | | | | |
| `docs_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `docs_create` | ✔ | ✔ | ✔ |  | ✔ | ✔ |  |  |  |  |  |  |
| `docs_edit` | ✔ | ✔ | ✔ |  | ✔ | ✔ |  |  |  |  |  |  |
| `docs_delete` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `docs_publish` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| **Knowledge base** | | | | | | | | | | | | |
| `kb_view_articles` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `kb_edit_articles` | ✔ | ✔ | ✔ |  | ✔ | ✔ |  |  |  |  |  |  |
| `kb_move_articles` | ✔ | ✔ | ✔ |  |  | ✔ |  |  |  |  |  |  |
| `kb_manage_categories` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `kb_publish_articles` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| **Files & attachments** | | | | | | | | | | | | |
| `files_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |
| `files_upload` | ✔ | ✔ | ✔ |  | ✔ | ✔ |  |  | ✔ | ✔ |  |  |
| `files_delete` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| **Passwords & secrets** | | | | | | | | | | | | |
| `vault_view` | ✔ |  |  | ✔ | ✔ | ✔ |  |  |  |  |  |  |
| `vault_create` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `vault_edit` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `vault_delete` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `vault_export` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `vault_view_password` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `vault_approve_reveal` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `vault_manage_access_rules` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Monitoring & alerts** | | | | | | | | | | | | |
| `monitoring_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `monitoring_create` | ✔ | ✔ | ✔ |  |  | ✔ |  | ✔ |  |  |  |  |
| `monitoring_edit` | ✔ | ✔ | ✔ |  |  | ✔ |  | ✔ |  |  |  |  |
| `monitoring_delete` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `monitoring_trigger` | ✔ | ✔ | ✔ |  | ✔ | ✔ |  | ✔ |  |  |  |  |
| **Backup monitoring** | | | | | | | | | | | | |
| `view_backup_status` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `manage_backup_integrations` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `approve_backup_restore` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| **Security alerts** | | | | | | | | | | | | |
| `security_alerts_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `security_alerts_manage_connections` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `security_alerts_acknowledge` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `security_alerts_create_rules` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `events_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `events_link` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `events_manage_ingestion` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| **Integrations & RMM** | | | | | | | | | | | | |
| `integrations_view` | ✔ | ✔ | ✔ |  |  |  | ✔ | ✔ |  |  |  | ✔ |
| `integrations_view_synced_psa` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `integrations_configure` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `integrations_sync` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| **Sales, quotes & CRM** | | | | | | | | | | | | |
| `crm_view` | ✔ | ✔ |  |  |  |  |  |  | ✔ | ✔ |  | ✔ |
| `crm_create_lead` | ✔ |  |  |  |  |  |  |  | ✔ | ✔ |  |  |
| `crm_manage_pipeline` | ✔ |  |  |  |  |  |  |  | ✔ | ✔ |  |  |
| `crm_manage_campaigns` | ✔ |  |  |  |  |  |  |  |  | ✔ |  |  |
| `manage_customer_onboarding` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `crm_view_forecast` | ✔ |  |  |  |  |  |  |  |  | ✔ |  |  |
| `crm_approve_commissions` | ✔ |  |  |  |  |  |  |  |  | ✔ |  |  |
| `quotes_view` | ✔ | ✔ |  |  |  |  |  |  | ✔ | ✔ | ✔ | ✔ |
| `quotes_edit` | ✔ |  |  |  |  |  |  |  | ✔ | ✔ |  |  |
| `quotes_send` | ✔ |  |  |  |  |  |  |  |  | ✔ |  |  |
| `quotes_approve_discount` | ✔ |  |  |  |  |  |  |  |  | ✔ |  |  |
| **Contracts & signing** | | | | | | | | | | | | |
| `contracts_view` | ✔ | ✔ |  |  |  |  |  |  | ✔ | ✔ | ✔ | ✔ |
| `contracts_view_pricing` | ✔ |  |  |  |  |  |  |  | ✔ | ✔ | ✔ |  |
| `contracts_edit_draft` | ✔ |  |  |  |  |  |  |  | ✔ | ✔ |  |  |
| `contracts_manage_templates` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `contracts_submit_approval` | ✔ |  |  |  |  |  |  |  | ✔ | ✔ |  |  |
| `contracts_approve` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `contracts_send` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `contracts_manage_links` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `contracts_countersign` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `contracts_void` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `contracts_download_signed` | ✔ |  |  |  |  |  |  |  |  | ✔ | ✔ |  |
| `contracts_view_audit` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `contracts_settings` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Billing & finance** | | | | | | | | | | | | |
| `billing_view_invoices` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `billing_send_invoices` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `billing_record_payments` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `billing_view_aging` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `billing_approve_invoices` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `billing_issue_credit` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `billing_manage_charges` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `manage_tax_settings` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| **Procurement** | | | | | | | | | | | | |
| `procurement_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  | ✔ | ✔ |
| `procurement_create_pr` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `procurement_approve_pr` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `procurement_create_po` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `procurement_send_po` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `manage_licensing` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| **Reports & dashboards** | | | | | | | | | | | | |
| `reports_view_dashboards` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `reports_view_financial` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `view_profitability` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `act_on_pricing_recommendations` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `reports_view_sla` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  | ✔ |
| `reports_view_capacity` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  | ✔ |
| `manage_health_score_settings` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `reports_manage_dashboards` | ✔ | ✔ | ✔ |  |  |  |  |  |  | ✔ |  |  |
| `reports_manage_scheduled` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `reports_export` | ✔ | ✔ | ✔ |  | ✔ | ✔ |  | ✔ |  | ✔ | ✔ |  |
| **Resourcing** | | | | | | | | | | | | |
| `resourcing_view_team` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `resourcing_manage_cost_rates` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `resourcing_approve_leave` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `resourcing_manage_holidays` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| **Pricing & rate cards** | | | | | | | | | | | | |
| `pricing_manage_price_books` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `pricing_manage_service_plans` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `pricing_view_internal_cost_rates` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `pricing_manage_labor_rate_cards` | ✔ |  |  |  |  |  |  |  |  |  | ✔ |  |
| `pricing_approve_discounts` | ✔ |  |  |  |  |  |  |  |  | ✔ | ✔ |  |
| **API & automation** | | | | | | | | | | | | |
| `api_access` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `api_keys_manage` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| **Audit logs** | | | | | | | | | | | | |
| `audit_view` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  | ✔ |
| `audit_export` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `compliance_evidence` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| **AI assistance (OPTIONAL AI)** | | | | | | | | | | | | |
| `psa_ai_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |
| `psa_ai_request_triage` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |
| `psa_ai_send_low_risk` | ✔ |  | ✔ |  |  |  |  |  |  |  |  |  |
| `psa_ai_send_high_risk` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `psa_ai_approve_reply` | ✔ |  | ✔ |  |  |  |  |  |  |  |  |  |
| `psa_ai_apply_low_risk` | ✔ |  | ✔ |  |  |  |  |  |  |  |  |  |
| `psa_ai_apply_high_risk` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `psa_ai_approve_action` | ✔ |  | ✔ |  |  |  |  |  |  |  |  |  |
| `psa_ai_run_script` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `psa_ai_create_workflow` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `psa_ai_billing` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `psa_ai_admin` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| **Operations** | | | | | | | | | | | | |
| `vehicles_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  | ✔ |
| `vehicles_manage` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `scheduling_manage_wallboard` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `psa_manage_workflow_rules` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `timesheets_approve` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `resourcing_view_payroll` | ✔ | ✔ |  |  |  |  |  |  |  |  | ✔ |  |
| **Customer portal** | | | | | | | | | | | | |
| `portal_tickets_view_org` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `portal_tickets_create` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `portal_tickets_reply` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `portal_approve_requests` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `portal_agreements_view_org` | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Threat & exposure** | | | | | | | | | | | | |
| `threat_view_scores` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `threat_view_details` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `threat_view_sensitive` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_create_assessments` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_edit_assessments` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_verify_controls` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_manage_evidence` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_manage_findings` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_resolve_findings` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_approve_exceptions` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `threat_accept_risk` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `threat_manage_scoring` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `threat_manage_templates` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `threat_manage_integrations` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `threat_view_recommendations` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_view_costs` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `threat_generate_reports` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_publish_reports` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `threat_view_history` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `threat_manage_notifications` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `threat_export` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `threat_view_global_dashboard` | ✔ | ✔ | ✔ |  |  |  | ✔ | ✔ |  |  |  | ✔ |
| `threat_ai_generate` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `threat_confirm_ai` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_approve_ai_adjustments` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `threat_view_intel` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `threat_manage_intel_sources` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `threat_manage_catalog` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `threat_manage_watchlists` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_confirm_applicability` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_mark_not_affected` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `threat_manage_campaigns` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `threat_run_sync` | ✔ | ✔ | ✔ |  |  |  | ✔ | ✔ |  |  |  |  |
| **Cryptographic security** | | | | | | | | | | | | |
| `crypto_view` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  | ✔ | ✔ |
| `crypto_view_executive` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  | ✔ | ✔ |
| `crypto_view_findings` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `crypto_view_inventory` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | ✔ |
| `crypto_view_sensitive` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `crypto_view_portfolio` | ✔ | ✔ | ✔ |  |  |  | ✔ | ✔ |  |  |  | ✔ |
| `crypto_manage_authorization` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `crypto_manage_integrations` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `crypto_manage_policies` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `crypto_manage_standards` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `crypto_approve_standards` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `crypto_run_assessments` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `crypto_schedule_assessments` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `crypto_import` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `crypto_export` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `crypto_manage_exceptions` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `crypto_approve_exceptions` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `crypto_create_tickets` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `crypto_create_projects` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `crypto_create_quotes` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `crypto_approve_remediation` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `crypto_view_costs` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  | ✔ |  |
| `crypto_manage_costs` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  | ✔ |  |
| `crypto_generate_reports` | ✔ | ✔ | ✔ |  | ✔ | ✔ | ✔ | ✔ |  |  |  |  |
| `crypto_schedule_reports` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `crypto_publish_reports` | ✔ | ✔ | ✔ |  |  |  |  | ✔ |  |  |  |  |
| `crypto_view_audit` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  | ✔ |
| `crypto_manage_retention` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `crypto_manage_ai` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |
| `crypto_disable_module` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  |  |  |

### Customer roles and add-ons

| Permission | Customer Administrator | Customer Manager | Customer Standard User | Customer Read-Only | Billing Contact | Contract Reviewer | Authorized Contract Signer | Request Approver | Ticket Contributor | Organization Ticket Viewer | Named Approver | Co-managed IT | Agreement Evidence Viewer |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Organization & users** | | | | | | | | | | | | | |
| `org_view_members` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `org_invite_members` | ✔ |  |  |  |  |  |  |  |  |  |  |  |  |
| `org_manage_members` | ✔ |  |  |  |  |  |  |  |  |  |  |  |  |
| **Tickets & queues** | | | | | | | | | | | | | |
| `tickets_view` | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `tickets_create` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `tickets_edit` | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |
| `tickets_close` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Service management** | | | | | | | | | | | | | |
| `change_view` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| `release_view` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Assets & inventory** | | | | | | | | | | | | | |
| `assets_view` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Documentation** | | | | | | | | | | | | | |
| `docs_view` | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| **Knowledge base** | | | | | | | | | | | | | |
| `kb_view_articles` | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| **Files & attachments** | | | | | | | | | | | | | |
| `files_view` | ✔ | ✔ | ✔ | ✔ |  |  |  |  |  |  |  |  |  |
| `files_upload` | ✔ |  |  |  |  |  |  |  |  |  |  |  |  |
| **Procurement** | | | | | | | | | | | | | |
| `procurement_view` | ✔ |  |  |  |  |  |  |  |  |  |  |  |  |
| **Reports & dashboards** | | | | | | | | | | | | | |
| `reports_view_dashboards` | ✔ | ✔ |  |  |  |  |  |  |  |  |  |  |  |
| **Audit logs** | | | | | | | | | | | | | |
| `compliance_evidence` | ✔ |  |  |  |  |  |  |  |  |  |  |  |  |
| **Customer portal** | | | | | | | | | | | | | |
| `portal_tickets_view_org` | ✔ | ✔ |  |  |  |  |  |  |  | ✔ |  | ✔ |  |
| `portal_tickets_create` | ✔ | ✔ | ✔ |  |  |  |  |  | ✔ |  |  | ✔ |  |
| `portal_tickets_reply` | ✔ | ✔ | ✔ |  |  |  |  |  | ✔ |  |  | ✔ |  |
| `portal_approve_requests` | ✔ | ✔ |  |  |  |  |  | ✔ |  |  | ✔ |  |  |
| `portal_agreements_view_org` | ✔ | ✔ |  |  |  | ✔ | ✔ |  |  |  |  |  | ✔ |
| `portal_billing_contact` |  |  |  |  | ✔ |  |  |  |  |  |  |  |  |
| `portal_contract_review` |  |  |  |  |  | ✔ | ✔ |  |  |  |  |  |  |
| `portal_contract_sign` |  |  |  |  |  |  | ✔ |  |  |  |  |  |  |
| `portal_comanaged_it` |  |  |  |  |  |  |  |  |  |  |  | ✔ |  |
| **Threat & exposure** | | | | | | | | | | | | | |
| `threat_view_scores` | ✔ |  |  |  |  |  |  |  |  |  |  |  |  |
| `threat_view_history` | ✔ |  |  |  |  |  |  |  |  |  |  |  |  |
| **Cryptographic security** | | | | | | | | | | | | | |
| `crypto_view_executive` | ✔ |  |  |  |  |  |  |  |  |  |  |  |  |

## Built-in role mapping

| Requirement name | Template in the product | Key | Notes |
|---|---|---|---|
| Organization Owner | Owner | `org_owner` | adopted existing template |
| Organization Administrator | Organization Administrator | `org_admin` | new template |
| Service Manager | Manager | `service_manager` | new template |
| Level 1 Technician | L1 Tech | `tech_l1` | adopted existing template, RMM tier l1 |
| Level 2 Technician | L2 Tech | `tech_l2` | adopted existing template, RMM tier l2 |
| Level 3 Technician | L3 Tech | `tech_l3` | adopted existing template, RMM tier l3 |
| Security Analyst | Security Analyst | `security_analyst` | new template |
| Security Administrator | Security Administrator | `security_admin` | new template |
| Sales Representative | Sales | `sales_rep` | new template |
| Sales Manager | Sales Manager | `sales_manager` | new template |
| Billing / Finance | Billing / Finance | `billing_finance` | new template |
| Internal Read-Only / Auditor | Auditor | `auditor` | new template |
| Customer Administrator | Customer Administrator | `customer_admin` | new template |
| Customer Manager | Customer Manager | `customer_manager` | new template |
| Customer Standard User | Customer Standard User | `customer_user` | new template |
| Customer Read-Only | Customer Read-Only | `customer_readonly` | new template |
| Billing Contact | Billing Contact | `customer_billing_contact` | new template |
| Contract Reviewer | Contract Reviewer | `customer_contract_reviewer` | new template |
| Authorized Contract Signer | Authorized Contract Signer | `customer_contract_signer` | new template |
| Request Approver | Request Approver | `customer_request_approver` | new template |
| Ticket Contributor | Ticket Contributor | `customer_ticket_contributor` | new template |
| Organization Ticket Viewer | Organization Ticket Viewer | `customer_org_ticket_viewer` | new template |
| Named Approver | Named Approver | `customer_named_approver` | new template |
| Co-managed IT | Co-managed IT | `customer_comanaged_it` | new template |
| Agreement Evidence Viewer | Agreement Evidence Viewer | `customer_agreement_evidence_viewer` | new template |

## Permission catalog

Sensitivity: `critical` permissions make a role privileged (assigning it needs `org_manage_privileged`). "Customer" = a customer role may hold it. "Staff only" = never effective for a customer user. Status `pending` = defined, enforcement being wired up; `unimplemented` = the feature does not exist yet.

### Organization & users

Members, invitations, roles, ownership and organization settings.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `org_view_members` | View / list | standard | yes | enforced | View organization members |
| `org_invite_members` | Manage users | elevated | yes | enforced | Invite new members |
| `org_manage_members` | Manage users | elevated | yes | enforced | Manage ordinary members: edit, suspend, remove, assign non-privileged roles |
| `org_manage_privileged` | Manage roles | critical | no | enforced | Assign or remove privileged roles (roles holding user, role, security or platform administration) |
| `roles_manage` | Manage roles | critical | no | enforced | Create, clone, edit and archive custom roles |
| `org_manage_settings` | Manage settings | critical | no | enforced | Change organization settings |
| `manage_sso_settings` | Manage settings | critical | staff only | enforced | Configure single sign-on (OIDC): identity providers, role and customer mappings, linked accounts |
| `org_owner` | Manage roles | critical | no | enforced | Organization owner: ownership transfer, owner-only operations, billing and security policy. Only granted through ownership transfer. |

### Tickets & queues

Service Desk tickets, internal notes, assignment, routing and sharing.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `tickets_view` | View / list | standard | yes | enforced | View tickets in the PSA / mobile surfaces |
| `tickets_create` | Create | standard | yes | enforced | File new tickets |
| `tickets_edit` | Edit | standard | yes | enforced | Edit ticket subject / description / status / priority |
| `tickets_assign` | Assign / reassign | elevated | no | enforced | Assign a ticket to another user (re-assignment) |
| `tickets_view_all` | View / list | elevated | no | enforced | View tickets across all organizations (not just those the user is a member of) |
| `tickets_close` | Edit | standard | yes | enforced | Move a ticket to a terminal status (resolved / closed) |
| `tickets_delete` | Delete | sensitive | no | enforced | Hard-delete a ticket |
| `tickets_view_internal` | View / list | elevated | staff only | enforced | See internal ticket notes and internal-only attachments (MSP staff only) |
| `outsourcing_share_tickets` | Send / publish | sensitive | no | enforced | Share a ticket with an outsourcing partner via signed webhook |
| `routing_manage_rules` | Manage settings | elevated | staff only | enforced | Ticket routing: change settings, customer overrides, rules and on-call shifts |
| `routing_test` | View / list | standard | staff only | enforced | Ticket routing: use Test routing (read-only dry run) |
| `routing_override` | Approve | elevated | staff only | enforced | Ticket routing: accept or reject routing suggestions |

### Service management

Change, problem, release and service catalog governance.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `change_view` | View / list | standard | yes | enforced | View change requests |
| `change_create` | Create | standard | no | enforced | Submit a change request for CAB review |
| `change_approve_cab` | Approve | elevated | no | enforced | Sit on the CAB and vote on changes |
| `change_implement` | Execute scripts / actions | elevated | no | enforced | Move an approved change into Implementing |
| `problem_view` | View / list | standard | no | enforced | View problems |
| `problem_create` | Create | standard | no | enforced | Create problems |
| `problem_assign` | Assign / reassign | elevated | no | enforced | Assign problems to investigators / reassign owners |
| `problem_resolve` | Edit | elevated | no | enforced | Move a problem to resolved / closed |
| `release_view` | View / list | standard | yes | enforced | View release windows |
| `release_manage` | Edit | elevated | no | enforced | Create / edit release windows and bundle changes |
| `release_freeze` | Approve | elevated | no | enforced | Flip a release to frozen / completed / rolled back |
| `catalog_propose_change` | Create | standard | no | enforced | Propose edits to a service catalog item |
| `catalog_approve_change` | Approve | elevated | no | enforced | Approve / reject service catalog change proposals |

### Assets & inventory

Assets, hardware and network discovery.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `assets_view` | View / list | standard | yes | enforced | View assets |
| `assets_create` | Create | standard | no | enforced | Create assets |
| `assets_edit` | Edit | standard | no | enforced | Edit assets |
| `assets_delete` | Delete | elevated | no | enforced | Delete assets |
| `network_discovery_generate` | Execute scripts / actions | sensitive | no | enforced | Generate remote network discovery scripts and tokens |
| `netconfig_view_configs` | Reveal / copy secrets | sensitive | no | enforced | Read stored device configurations (may contain secrets) |

### Documentation

Documents, diagrams and their publication.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `docs_view` | View / list | standard | yes | enforced | View documents |
| `docs_create` | Create | standard | yes | enforced | Create documents |
| `docs_edit` | Edit | standard | yes | enforced | Edit documents |
| `docs_delete` | Delete | elevated | no | enforced | Delete documents |
| `docs_publish` | Send / publish | elevated | no | enforced | Publish / unpublish documents |
| `docs_view_internal` | View / list | sensitive | yes | enforced | Customer users: see internal documentation (internal blocks, MSP-written source and versions) |
| `office_edit_in_m365` | Edit | elevated | yes | enforced | Customer users: edit Office files in Microsoft 365 through a working copy in OneDrive / SharePoint (MSP staff follow their edit permission on the file) |

### Knowledge base

KB articles and categories.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `kb_view_articles` | View / list | standard | yes | enforced | View KB articles |
| `kb_edit_articles` | Edit | standard | no | enforced | Create / edit / delete KB articles |
| `kb_move_articles` | Edit | standard | no | enforced | Move KB articles between categories |
| `kb_manage_categories` | Manage settings | elevated | no | enforced | Create / edit / delete KB categories |
| `kb_publish_articles` | Send / publish | elevated | no | enforced | Publish / unpublish KB articles |

### Files & attachments

Uploaded files, photos and attachments.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `files_view` | Download | standard | yes | enforced | View and download files |
| `files_upload` | Create | standard | yes | enforced | Upload files |
| `files_delete` | Delete | elevated | no | enforced | Delete files |

### Passwords & secrets

The password vault and the browser extension.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `vault_view` | View / list | elevated | yes | enforced | List vault entries (titles and metadata, not values) |
| `vault_create` | Create | sensitive | yes | enforced | Create passwords and secrets |
| `vault_edit` | Edit | sensitive | yes | enforced | Edit passwords and secrets |
| `vault_delete` | Delete | sensitive | no | enforced | Delete passwords and secrets |
| `vault_export` | Export / bulk export | sensitive | no | unimplemented | Export passwords (no bulk export exists yet) |
| `vault_view_password` | Reveal / copy secrets | sensitive | yes | enforced | Reveal / copy password values |
| `vault_approve_reveal` | Approve | sensitive | no | enforced | Approve another technician's password reveal request |
| `vault_manage_access_rules` | Manage settings | critical | no | enforced | Manage vault GeoIP / IP / time access rules |
| `vault_extension_use` | Reveal / copy secrets | sensitive | no | enforced | Use the browser extension (autofill / TOTP / reveal) |
| `vault_extension_offline_cache` | Export / bulk export | sensitive | no | enforced | Let the browser extension bulk-sync the visible vault for offline use |
| `vault_security_view` | View audit history | sensitive | staff only | enforced | See vault security incidents, lockdowns and the Vault Security dashboard (at the customer, or for every customer) |
| `vault_security_admin` | Manage settings | critical | staff only | enforced | Act on vault security: incidents, suspensions, lockdowns and vault security settings |

### Monitoring & alerts

Website / WAN monitors, expirations, racks, IPAM.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `monitoring_view` | View / list | standard | yes | enforced | View monitors |
| `monitoring_create` | Create | standard | no | enforced | Create monitors |
| `monitoring_edit` | Edit | standard | no | enforced | Edit monitors |
| `monitoring_delete` | Delete | elevated | no | enforced | Delete monitors |
| `monitoring_trigger` | Execute scripts / actions | standard | no | enforced | Manually trigger checks |

### Backup monitoring

Customer backup jobs, repositories, alerts and restore tests.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `view_backup_status` | View / list | standard | staff only | enforced | View backup monitoring: jobs, runs, repositories, alerts and restore tests |
| `manage_backup_integrations` | Manage settings | sensitive | staff only | enforced | Create / edit / delete backup connections (provider credentials, ingest secrets) and alert policies; record restore tests and acknowledge backup alerts |
| `approve_backup_restore` | Approve | sensitive | staff only | enforced | Approve or deny restore requests (never the requester; password confirmation). Clientst0r records the decision; the restore is carried out in the backup product |

### Security alerts

EDR / AV / firewall alert ingestion and rules.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `security_alerts_view` | View / list | standard | staff only | enforced | View the security alert triage list |
| `security_alerts_manage_connections` | Manage settings | critical | staff only | enforced | Create / edit / delete EDR / AV / firewall connections |
| `security_alerts_acknowledge` | Edit | elevated | staff only | enforced | Acknowledge / dismiss / resolve alerts, convert to tickets |
| `security_alerts_create_rules` | Manage settings | elevated | staff only | enforced | Create / edit / delete auto-ticket rules and suppression windows |
| `events_view` | View / list | standard | staff only | enforced | View the shared event list (every alert source) and ingestion health |
| `events_link` | Edit | elevated | staff only | enforced | Link or unlink tickets and incidents on events |
| `events_manage_ingestion` | Manage settings | critical | staff only | enforced | Change event ingestion, retention and quota; retry failed items |

### Integrations & RMM

PSA / RMM / M365 and other connections and syncs.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `integrations_view` | View / list | standard | no | enforced | View integrations |
| `integrations_view_synced_psa` | View / list | elevated | staff only | enforced | View synced PSA companies, contacts and tickets (raw provider data) |
| `integrations_configure` | Manage settings | critical | no | enforced | Configure integrations |
| `integrations_sync` | Execute scripts / actions | elevated | no | enforced | Trigger sync operations |
| `view_app_connections` | View / list | elevated | staff only | enforced | Connected applications (Agit8or Connect): view connections, permissions, customer grants and activity |
| `manage_app_connections` | Manage settings | critical | staff only | enforced | Connected applications (Agit8or Connect): pair, approve, rotate, disconnect, revoke, kill switch |

### Sales, quotes & CRM

Leads, pipeline, campaigns, forecast and quotes.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `crm_view` | View / list | standard | staff only | enforced | View leads, opportunities, campaigns and the pipeline |
| `crm_create_lead` | Create | standard | staff only | enforced | Create / edit leads |
| `crm_manage_pipeline` | Edit | elevated | staff only | enforced | Move opportunities through stages, convert leads |
| `crm_manage_campaigns` | Edit | elevated | staff only | enforced | Create / edit marketing campaigns and view ROI |
| `manage_customer_onboarding` | Create | elevated | staff only | enforced | Run the customer onboarding and lifecycle change wizards (commercial changes are drafts that still go through approval; each step also needs the permission of the thing it changes) |
| `crm_view_forecast` | View / list | sensitive | staff only | enforced | See the weighted pipeline forecast |
| `crm_approve_commissions` | Approve | sensitive | staff only | enforced | Decide and pay out sales commissions |
| `quotes_view` | View / list | standard | staff only | enforced | View quotes and the priced service catalog |
| `quotes_edit` | Edit | elevated | staff only | enforced | Create and edit draft quotes |
| `quotes_send` | Send / publish | elevated | staff only | enforced | Send quotes to customers for acceptance |
| `quotes_approve_discount` | Approve | sensitive | staff only | enforced | Approve discounts and pricing exceptions on quotes |

### Contracts & signing

Contract generator: drafts, approval, signing and evidence.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `contracts_view` | View / list | elevated | staff only | enforced | View contracts |
| `contracts_view_pricing` | View / list | sensitive | staff only | enforced | View commercial terms and pricing in contracts |
| `contracts_edit_draft` | Edit | elevated | staff only | enforced | Create and edit contract drafts |
| `contracts_manage_templates` | Manage settings | sensitive | staff only | enforced | Manage contract templates and reusable clauses |
| `contracts_submit_approval` | Send / publish | elevated | staff only | enforced | Submit a contract for internal approval |
| `contracts_approve` | Approve | sensitive | staff only | enforced | Approve a specific contract version |
| `contracts_send` | Send / publish | sensitive | staff only | enforced | Send / resend signing invitations |
| `contracts_manage_links` | Send / publish | sensitive | staff only | enforced | Generate / revoke signing links |
| `contracts_countersign` | Sign / countersign | sensitive | staff only | enforced | Countersign contracts for the provider |
| `contracts_void` | Delete | sensitive | staff only | enforced | Void or supersede a contract |
| `contracts_download_signed` | Download | sensitive | staff only | enforced | Download signed agreements |
| `contracts_view_audit` | View audit history | sensitive | staff only | enforced | View detailed signing audit evidence |
| `contracts_settings` | Manage settings | critical | staff only | enforced | Configure signing and contract notification settings |

### Billing & finance

Invoices, payments, aging.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `billing_view_invoices` | View / list | sensitive | no | enforced | View invoices |
| `billing_send_invoices` | Send / publish | sensitive | no | enforced | Send invoices |
| `billing_record_payments` | Edit | sensitive | no | enforced | Record payments |
| `billing_view_aging` | View / list | sensitive | no | enforced | See the aging report (MSP staff: every client; customer users: their own account) |
| `billing_approve_invoices` | Approve | sensitive | staff only | enforced | Approve invoices through the approval gate |
| `billing_issue_credit` | Edit | sensitive | staff only | enforced | Issue credit memos |
| `billing_manage_charges` | Edit | sensitive | staff only | enforced | Add charges, invoice tickets / projects and push invoices to accounting |
| `process_refunds` | Edit | sensitive | staff only | enforced | Refund card / bank payments through the payment provider (full or partial) |
| `manage_payment_providers` | Manage settings | critical | staff only | enforced | Configure payment provider connections (keys, webhook secrets) and autopay |
| `manage_tax_settings` | Manage settings | sensitive | staff only | enforced | Configure sales tax (mode, provider, manual rates, categories, customer exemptions) and apply audited manual tax overrides |

### Procurement

Purchase requisitions and purchase orders.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `procurement_view` | View / list | standard | yes | enforced | View purchase requisitions and orders |
| `procurement_create_pr` | Create | standard | no | enforced | Create / edit purchase requisitions |
| `procurement_approve_pr` | Approve | elevated | no | enforced | Approve / reject purchase requisitions |
| `procurement_create_po` | Create | elevated | no | enforced | Create / edit purchase orders |
| `procurement_send_po` | Send / publish | elevated | no | enforced | Email purchase orders to vendors |
| `manage_licensing` | Edit | elevated | staff only | enforced | Create, edit and delete software license subscriptions and assignments; run license syncs |

### Reports & dashboards

Dashboards, financial / SLA / capacity reports, schedules.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `reports_view_dashboards` | View / list | standard | yes | enforced | View dashboards |
| `reports_view_financial` | View / list | sensitive | no | enforced | Profitability, effective rate, revenue leakage, margin analytics |
| `view_profitability` | View / list | sensitive | staff only | enforced | Labour cost and margin: profitability reports, margin analytics, effective rate / realization, contract and project margin (MSP staff only) |
| `act_on_pricing_recommendations` | Approve | sensitive | staff only | enforced | Accept or dismiss Pricing Advisor recommendations (accepting creates a draft quote or contract amendment only; MSP staff only) |
| `reports_view_sla` | View / list | elevated | staff only | enforced | SLA trend report |
| `reports_view_capacity` | View / list | elevated | staff only | enforced | Capacity / utilization report |
| `manage_health_score_settings` | Manage settings | elevated | staff only | enforced | Customer health score: change the dimension / signal weights and thresholds |
| `reports_manage_dashboards` | Edit | elevated | no | enforced | Create / edit / delete dashboards and widgets |
| `reports_manage_scheduled` | Export / bulk export | sensitive | no | enforced | Configure scheduled reports |
| `reports_export` | Export / bulk export | sensitive | staff only | enforced | Export reports (CSV / PDF), saved-query results and generated report files |

### Resourcing

Team roster, cost rates, leave and holidays.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `resourcing_view_team` | View / list | elevated | staff only | enforced | See the staff roster and cost rates |
| `resourcing_manage_cost_rates` | Edit | sensitive | staff only | enforced | Edit per-tech loaded cost rates |
| `resourcing_approve_leave` | Approve | elevated | staff only | enforced | Approve / deny leave requests |
| `resourcing_manage_holidays` | Manage settings | elevated | no | enforced | Manage holidays (an organization's own business-hours calendar) |

### Pricing & rate cards

Price books, service plans, labor rate cards, internal costs.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `pricing_manage_price_books` | Edit | sensitive | staff only | enforced | Create and edit price books, items, tiers, customer price overrides and scheduled price changes |
| `pricing_manage_service_plans` | Edit | sensitive | staff only | enforced | Create and edit service plans, their entitlements and customer plan subscriptions |
| `pricing_view_internal_cost_rates` | View / list | sensitive | staff only | enforced | See internal costs, margins and technician cost rates (hidden from everyone else) |
| `pricing_manage_labor_rate_cards` | Edit | sensitive | staff only | enforced | Create and edit labor roles, rate cards and billing rules |
| `pricing_approve_discounts` | Approve | sensitive | staff only | enforced | Approve customer prices below an item minimum price |

### API & automation

API access and API keys.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `api_access` | View / list | elevated | no | enforced | Access API endpoints |
| `api_keys_manage` | Manage settings | critical | no | enforced | Create / manage API keys |

### Audit logs

Audit trail viewing and export.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `audit_view` | View audit history | elevated | no | enforced | View audit logs |
| `audit_export` | Export / bulk export | sensitive | no | enforced | Export audit logs |
| `compliance_evidence` | Export / bulk export | sensitive | yes | enforced | Compliance evidence packs, frameworks, attestations and reports for the customer (customer users: owners and administrators only) |

### AI assistance (OPTIONAL AI)

AI suggestions, replies and actions; gated by psa_ai_enabled.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `psa_ai_view` | View / list | standard | staff only | enforced | View AI suggestions and the AI inbox |
| `psa_ai_request_triage` | View / list | standard | staff only | enforced | Request read-only AI triage guidance |
| `psa_ai_send_low_risk` | Send / publish | elevated | staff only | enforced | Send low-risk AI replies as public comments |
| `psa_ai_send_high_risk` | Send / publish | sensitive | staff only | enforced | Send medium- or high-risk AI replies |
| `psa_ai_approve_reply` | Approve | elevated | staff only | enforced | Approve another user's pending AI reply |
| `psa_ai_apply_low_risk` | Edit | elevated | staff only | enforced | Apply low-risk AI actions |
| `psa_ai_apply_high_risk` | Edit | sensitive | staff only | enforced | Apply medium- or high-risk AI actions |
| `psa_ai_approve_action` | Approve | elevated | staff only | enforced | Approve another user's pending AI action |
| `psa_ai_run_script` | Execute scripts / actions | sensitive | staff only | enforced | Run an AI-suggested RMM script against an asset |
| `psa_ai_create_workflow` | Create | elevated | staff only | enforced | Create or assign a workflow from an AI suggestion |
| `psa_ai_billing` | Edit | sensitive | staff only | enforced | Modify financial fields via AI |
| `psa_ai_admin` | Manage settings | critical | staff only | enforced | Configure AI (model, threshold, allow/blocklist, voice) |

### Operations

Fleet vehicles, scheduling wallboard, workflow rules, timesheets, payroll.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `vehicles_view` | View / list | standard | staff only | enforced | View fleet vehicles, receipts and vehicle inventory |
| `vehicles_manage` | Edit | elevated | staff only | enforced | Create, edit and delete vehicles, receipts and vehicle inventory |
| `scheduling_manage_wallboard` | Manage settings | elevated | staff only | enforced | Configure the public scheduling wallboard |
| `psa_manage_workflow_rules` | Manage settings | elevated | staff only | enforced | Manage ticket workflow rules and workflow templates (at the customers in the client scope; rules for every customer need an unrestricted client scope) |
| `timesheets_approve` | Approve | elevated | staff only | enforced | Review and approve timesheets |
| `resourcing_view_payroll` | Export / bulk export | sensitive | staff only | enforced | Timeclock dashboard and payroll export |

### Customer portal

What a customer user may do in the portal beyond the basics.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `portal_tickets_view_org` | View / list | standard | yes | enforced | See every shared ticket of the customer, not only the user's own |
| `portal_tickets_create` | Create | standard | yes | enforced | File tickets and service requests in the portal |
| `portal_tickets_reply` | Edit | standard | yes | enforced | Reply, send secure replies, escalate and vote on tickets the user can see |
| `portal_approve_requests` | Approve | elevated | yes | enforced | Request approver: decide client approvals for the customer |
| `portal_agreements_view_org` | View / list | sensitive | yes | enforced | See coworkers' agreement signatures and their evidence (not only the user's own) |
| `portal_billing_contact` | View / list | sensitive | yes | enforced | Billing contact: see invoices, pay them online, payment history and autopay for the customer |
| `portal_contract_review` | View / list | elevated | yes | unimplemented | Contract reviewer: read contracts sent to the customer (reserved: no customer contract page exists yet) |
| `portal_contract_sign` | Sign / countersign | sensitive | yes | enforced | Authorized contract signer: sign contracts for the customer |
| `portal_comanaged_it` | Edit | sensitive | yes | enforced | Co-managed IT: work the customer's tickets, assets and documentation in the portal while the MSP has co-managed access on for the customer (never internal notes, billing or other customers) |

### Threat & exposure

Threat & Exposure Assessment (Phase 118): risk scores, assessments, evidence, findings, exceptions and their reports.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `threat_view_scores` | View / list | standard | yes | enforced | See risk scores, classification and summary (customer users: only while customer-facing risk visibility is on) |
| `threat_view_details` | View / list | elevated | staff only | enforced | See assessment details, control states and evidence |
| `threat_view_sensitive` | View / list | sensitive | staff only | enforced | See sensitive infrastructure detail (public IPs, firewall and NAT rules, internal destinations) |
| `threat_create_assessments` | Create | elevated | staff only | enforced | Start assessments |
| `threat_edit_assessments` | Edit | elevated | staff only | enforced | Edit assessment answers, profiles, control states and external services |
| `threat_verify_controls` | Approve | elevated | staff only | enforced | Mark controls verified |
| `threat_manage_evidence` | Edit | elevated | staff only | enforced | Add and manage observations and evidence |
| `threat_manage_findings` | Edit | elevated | staff only | enforced | Create, assign and update findings |
| `threat_resolve_findings` | Approve | elevated | staff only | enforced | Resolve findings and verify their remediation |
| `threat_approve_exceptions` | Approve | sensitive | staff only | enforced | Approve risk exceptions |
| `threat_accept_risk` | Approve | sensitive | yes | enforced | Record a risk acceptance (never lowers the technical risk score) |
| `threat_manage_scoring` | Manage settings | sensitive | staff only | enforced | Change the module settings, category weights, thresholds and critical overrides |
| `threat_manage_templates` | Manage settings | elevated | staff only | enforced | Manage industry templates and the control catalog |
| `threat_manage_integrations` | Manage settings | sensitive | staff only | enforced | Manage integration adapters |
| `threat_view_recommendations` | View / list | standard | staff only | enforced | See internal recommendations |
| `threat_view_costs` | View / list | sensitive | staff only | enforced | See remediation cost estimates |
| `threat_generate_reports` | Create | elevated | staff only | enforced | Generate assessment reports |
| `threat_publish_reports` | Send / publish | sensitive | staff only | enforced | Publish reports to the customer |
| `threat_view_history` | View / list | standard | yes | enforced | See historical assessments and snapshots (customer users: only while customer-facing risk visibility is on) |
| `threat_manage_notifications` | Manage settings | elevated | staff only | enforced | Manage notification rules |
| `threat_export` | Export / bulk export | sensitive | staff only | enforced | Export assessment data |
| `threat_view_global_dashboard` | View / list | elevated | staff only | enforced | See the MSP-wide Threat & Exposure dashboard (only the customers the user reaches) |
| `threat_ai_generate` | Create | elevated | staff only | enforced | OPTIONAL AI: draft profile and assessment answers with AI (labelled AI suggested; never verified) |
| `threat_confirm_ai` | Approve | elevated | staff only | enforced | Confirm AI-suggested and self-reported values, one at a time or in bulk |
| `threat_approve_ai_adjustments` | Approve | sensitive | staff only | enforced | OPTIONAL AI: accept, reject or revert AI score adjustments |
| `threat_view_intel` | View / list | standard | staff only | enforced | See public threat intelligence (advisories, news, threats); affected-customer counts only cover the customers the user reaches |
| `threat_manage_intel_sources` | Manage settings | sensitive | staff only | enforced | Manage intelligence sources and feeds (outbound downloads, credentials) |
| `threat_manage_catalog` | Manage settings | elevated | staff only | enforced | Manage product mappings, aliases and the unidentified product review queue |
| `threat_manage_watchlists` | Edit | standard | staff only | enforced | Manage watchlists and briefing subscriptions |
| `threat_confirm_applicability` | Approve | elevated | staff only | enforced | Confirm that a customer is affected by a threat (requires verification) |
| `threat_mark_not_affected` | Approve | elevated | staff only | enforced | Mark a customer not affected by a threat |
| `threat_manage_campaigns` | Create | elevated | staff only | enforced | Create and run remediation campaigns across customers |
| `threat_run_sync` | Edit | elevated | staff only | enforced | Run intelligence and inventory synchronization now |

### Cryptographic security

Cryptographic Security (Phase 158): inventory, authorizations, policies, findings, remediation and reports.

| Key | Action | Sensitivity | Customer | Status | Description |
|---|---|---|---|---|---|
| `crypto_view` | View / list | standard | staff only | enforced | Open the module and see its overview |
| `crypto_view_executive` | View / list | standard | yes | enforced | See executive summaries (customer users: only what was published, while customer visibility is on) |
| `crypto_view_findings` | View / list | elevated | staff only | enforced | See technical findings |
| `crypto_view_inventory` | View / list | elevated | staff only | enforced | See the cryptographic inventory |
| `crypto_view_sensitive` | View / list | sensitive | staff only | enforced | See sensitive metadata of cryptographic records |
| `crypto_view_portfolio` | View / list | elevated | staff only | enforced | See summaries across customers |
| `crypto_manage_authorization` | Approve | sensitive | staff only | enforced | Create, approve and revoke collection authorizations |
| `crypto_manage_integrations` | Manage settings | sensitive | staff only | enforced | Switch integrations of the module on or off |
| `crypto_manage_policies` | Manage settings | sensitive | staff only | enforced | Choose and edit policy profiles |
| `crypto_manage_standards` | Manage settings | sensitive | staff only | enforced | Import standards updates |
| `crypto_approve_standards` | Approve | sensitive | staff only | enforced | Approve and roll back standards updates |
| `crypto_run_assessments` | Execute scripts / actions | elevated | staff only | enforced | Run an authorized assessment |
| `crypto_schedule_assessments` | Manage settings | elevated | staff only | enforced | Schedule assessments |
| `crypto_import` | Create | elevated | staff only | enforced | Import inventory and bill of materials files |
| `crypto_export` | Export / bulk export | sensitive | staff only | enforced | Export inventory and bill of materials files |
| `crypto_manage_exceptions` | Edit | elevated | staff only | enforced | Request and edit exceptions |
| `crypto_approve_exceptions` | Approve | sensitive | staff only | enforced | Approve exceptions |
| `crypto_create_tickets` | Create | elevated | staff only | enforced | Create remediation tickets |
| `crypto_create_projects` | Create | elevated | staff only | enforced | Create remediation projects |
| `crypto_create_quotes` | Create | sensitive | staff only | enforced | Create quote drafts from findings |
| `crypto_approve_remediation` | Approve | sensitive | staff only | enforced | Approve remediation |
| `crypto_view_costs` | View / list | sensitive | staff only | enforced | See remediation cost estimates |
| `crypto_manage_costs` | Edit | sensitive | staff only | enforced | Edit remediation cost estimates |
| `crypto_generate_reports` | Create | elevated | staff only | enforced | Generate reports |
| `crypto_schedule_reports` | Manage settings | elevated | staff only | enforced | Schedule reports |
| `crypto_publish_reports` | Send / publish | sensitive | staff only | enforced | Publish reports to the customer |
| `crypto_view_audit` | View audit history | sensitive | staff only | enforced | See the history of the module |
| `crypto_manage_retention` | Manage settings | sensitive | staff only | enforced | Change how long data is kept |
| `crypto_delete_data` | Delete | sensitive | staff only | enforced | Delete assessment data of a customer (no built-in role holds it) |
| `crypto_manage_ai` | Manage settings | sensitive | staff only | enforced | Switch OPTIONAL AI assistance of the module on or off |
| `crypto_disable_module` | Manage settings | sensitive | staff only | enforced | Change the settings of the module and use its emergency stop |

## Module coverage

| Application | Governed by |
|---|---|
| `accounts` | org_* / roles_manage / org_owner; accounts.delegation for every assignment path |
| `core` | organization switcher + client scope (accounts.scope); settings are superuser-only |
| `vault` | vault_* per customer (accounts.permission_utils.user_has_org_perm, vault.permissions) |
| `assets` | assets_* (section gate /assets/, /hardware/) + per-customer lookups |
| `hardware` | assets_* (hardware.access) |
| `docs` | docs_* and kb_* (section gate /docs/) |
| `readiness` | MSP staff only + per-customer lookups |
| `files` | files_* per customer |
| `audit` | audit_view / audit_export |
| `api` | api_access / api_keys_manage; API key level caps the owner (api.permissions) |
| `api_mobile` | tickets_* / assets_* per customer, mobile session tokens |
| `integrations` | integrations_* (section gate /integrations/), RMM via rmm_permissions + tech_access |
| `monitoring` | monitoring_* (section gate /monitoring/) |
| `processes` | membership write role (require_write) per customer |
| `locations` | membership write role per customer |
| `imports` | superuser / org_manage_settings |
| `reports` | reports_* (MSP staff only section) |
| `advisor` | view_profitability (else reports_view_financial) per customer + act_on_pricing_recommendations (MSP staff only, under /reports/) |
| `vehicles` | membership write role per customer |
| `inventory` | membership write / admin role per customer |
| `scheduling` | membership write / admin role per customer |
| `psa` | tickets_*, billing_*, procurement_*, change_* / problem_* / release_* / catalog_*, quotes_* |
| `psa.routing` | routing_* |
| `psa.support_workflows` | MSP staff + tickets_* |
| `psa_ai` | psa_ai_* (OPTIONAL AI, gated by psa_ai_enabled) + technician access ai_* capabilities |
| `tech_access` | technician access assignments (capability x customer x expiry); protected changes |
| `rmm_permissions` | RMM tier from the global role x technician access assignment |
| `portal` | customer membership + portal_* permissions; never internal notes or other customers |
| `resourcing` | resourcing_* (MSP staff) |
| `pricing` | pricing_* (MSP staff); cost fields need pricing_view_internal_cost_rates (pricing.permissions) |
| `crm` | crm_* (MSP staff only section) |
| `security_alerts` | security_alerts_* (MSP staff only section) |
| `backup_monitoring` | view_backup_status / manage_backup_integrations / approve_backup_restore per customer (MSP staff only section) |
| `compliance` | compliance_evidence per customer (+ client scope for MSP staff, Owner / Admin membership for customer users) |
| `field_ops` | MSP staff + tickets_* |
| `statuspage` | membership admin role |
| `netconfig` | MSP staff + per-customer lookups |
| `network_discovery` | network_discovery_generate + assets_* |
| `office` | docs_* / files_* per customer |
| `contracts` | contracts_* (staff) and portal_contract_* (customer) via accounts.contract_access |
| `payments` | manage_payment_providers / process_refunds (MSP staff); portal_billing_contact (customer) |
| `connect` | view_app_connections / manage_app_connections (MSP staff); app API by DPoP token + tenant grant |
| `crypto_security` | crypto_* per customer (crypto_security.access; module crypto_security_enabled; customer users only crypto_view_executive while customer visibility is on) |
| `threat_exposure` | threat_* per customer (threat_exposure.access; module threat_exposure_enabled; customer users only threat_view_scores / threat_view_history while customer visibility is on) |

<!-- END GENERATED: manage.py roles_matrix -->
