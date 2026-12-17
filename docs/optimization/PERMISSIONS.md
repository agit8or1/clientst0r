# Permission definition consolidation (153.40)

Workstream W5 of Phase 153 (platform optimization, performance and maintainability). Scope: the
permission definitions in `accounts/models.py` that were written out in full, flag by flag, once per
role, and identical authorization helpers next to them. Rule: any permission expansion (or reduction)
is a release blocker, so the change is proven byte-identical against a characterization snapshot
produced by the unrefactored code.

## What was repeated

| Location (before) | Lines | Repetition |
|---|---|---|
| `Membership._legacy_namespace` (simple roles Owner / Admin / Editor / Read-Only without a role template) | 207 | The same 87 keys written four times as `key=True/False` keyword arguments with the same per-module comments. Owner and Admin differ in 4 keys; Editor is Read-Only plus 25 keys. |
| `RoleTemplate.get_or_create_system_templates`, classic templates (Owner, Administrator, Editor, Help Desk, IT Manager, Documentation Writer, Read-Only) | 844 | Seven dicts of ~105 `'key': True/False` lines each, over the same 109-key list. Each template is a short difference from another (Administrator = Owner − 5 keys, IT Manager = Administrator − 16, Help Desk = Read-Only + 14, ...). |
| Same function, MSP sample roles (Client, Client Admin, Technician, Tech Manager, Office Manager) | 262 | "Everything Technician has" / "Everything Tech Manager has" copied in full into the next role (Tech Manager repeated Technician's 30 grants, Office Manager repeated both). |
| "Can write" key list `vault_create, assets_create, docs_create, files_upload, monitoring_create` | 4 copies | `Membership.can_write`, `derive_legacy_flags`, `core.decorators.WRITE_PERMS`, `accounts.role_migration.WRITE_FLAGS`. |

## New structure

`accounts/role_definitions.py` (plain data, no Django imports) holds every role as the **set of keys it
grants**; every other key of the role's key list is False.

- `LEGACY_ROLE_KEYS` (87 keys, definition order) and `LEGACY_READONLY_GRANTS`, `LEGACY_EDITOR_GRANTS`
  (= Read-Only + listed keys), `LEGACY_OWNER_GRANTS` (= all), `LEGACY_ADMIN_GRANTS` (= Owner − 4);
  `legacy_role_flags(role)` builds `{key: bool}` (unknown role → Read-Only, as before).
- `CLASSIC_TEMPLATE_KEYS` (109 keys: the simple-role keys without the two browser-extension flags plus
  `manage_customer_onboarding`, `act_on_pricing_recommendations`, the PSA AI, outsourcing, security
  alert, event and routing keys) and one grant set per classic template, each defined from the closest
  other role with the difference listed. `CLASSIC_TEMPLATES` carries name, description, grants and the
  keys that template leaves at the model default (the narrower templates never set the owner-only,
  outsourcing, routing and profitability keys; that distinction is kept exactly, because an omitted key
  takes the model field default on creation, which is not always False). `classic_template()` builds the
  `get_or_create` data.
- `SAMPLE_CLIENT` ⊂ `SAMPLE_CLIENT_ADMIN`; `SAMPLE_TECHNICIAN` ⊂ `SAMPLE_TECH_MANAGER` ⊂
  `SAMPLE_OFFICE_MANAGER`, each an explicit union; `SAMPLE_ROLES` carries names and descriptions. The
  existing `_build()` helper (all fields False, then grants) is unchanged.
- `WRITE_PERMISSION_KEYS`: the single "can write" list; `core.decorators.WRITE_PERMS` and
  `accounts.role_migration.WRITE_FLAGS` remain as names bound to it (imports elsewhere keep working).

`Membership._legacy_namespace` is now 5 lines (extra flags + `legacy_role_flags`);
`get_or_create_system_templates` builds its list from `CLASSIC_TEMPLATES` and `SAMPLE_ROLES`. Every
role-specific difference is one line in `role_definitions.py` with its reason in a comment.

Not changed: permission names, stored values, `LEGACY_ROLE_EXTRA_FLAGS`, `LEGACY_ROLE_PORTAL_FLAGS`,
`derive_legacy_flags` rules, the RMM tier templates (`rmm_role_templates`), the seeded built-in roles
(`role_seeds`, already set-based), migrations (`makemigrations --check`: no changes).

## Characterization method

`accounts/tests_permission_snapshot.py` builds the complete permission map in a test database and
compares its JSON rendering (`indent=1, sort_keys=True`) byte for byte with
`accounts/testdata/permission_snapshot.json`. The snapshot was generated and committed (a51494d9c) from
the code **before** any refactor; the refactor commits pass it unchanged.

Contents (244 KB):

- `legacy_roles`: for each of the 4 simple roles the full namespace after derivation (every attribute,
  673 values in total) plus `is_owner`, `can_admin`, `can_write`, `can_manage_users`,
  `can_manage_integrations` and a missing permission name;
- `system_template_data`: the exact data `get_or_create_system_templates()` passes for each of the 13
  classic and sample templates (2,023 key/value pairs, key presence included);
- `global_templates`: granted keys, seed key, RMM tier and audience of all 37 global built-in templates
  after seeding;
- `effective`: `permission_utils.effective_permissions` over all 209 registry keys at four customers
  (A, B unrelated; P parent, C subsidiary) for 22 scenarios = 18,392 decisions, plus `orgs_with_perm`,
  `user_has_perm_any_org` and `staff_holds_everywhere` for 10 representative keys and a missing key.
  Scenarios: simple Owner / Admin / Editor / Read-Only held by a customer user and by MSP staff
  without a global role, a custom organization-specific role, custom role + additional role, the
  Read-Only template, an Owner role overridden by the Read-Only template, MSP staff with a global
  Owner role (all clients), a global Editor role limited to selected client A, staff with only a
  membership, staff with no grant, a customer with no membership, superuser, inactive owner, a
  technician in an access group scoped to A, a parent-organization member, and a member limited to
  own records;
- `rows`: row-level scope for every scenario: `accounts.scope.scoped_queryset` on assets and
  `vault.permissions.visible_passwords` on vault entries, with one own and one other record at each
  of the four customers.

A second test asserts properties of the snapshot itself: nothing granted at customer B for anyone but
the superuser and the all-clients global role, no B rows in any scoped list, inactive and no-grant
accounts hold nothing, and the own-records member sees only their record.

Regenerate only for an intended, reviewed permission change:
`UPDATE_PERMISSION_SNAPSHOT=1 ~/.cache/test-pydeps/fasttest accounts.tests_permission_snapshot`
(the diff of the JSON file is then the review artifact).

## Register

| ID | Component | File | Description | Severity | Impact | Solution | Status | Lines before → after | Test evidence | Commit | Limitations |
|---|---|---|---|---|---|---|---|---|---|---|---|
| PERM-1 | Characterization | accounts/tests_permission_snapshot.py, accounts/testdata/permission_snapshot.json | No test pinned the complete effective permission map, so restructuring definitions could not be proven safe | Medium | Any change to what a role grants is now a test failure | Snapshot of every role, template, scenario and row scope from the unrefactored code | Done | 0 → 294 (test) + snapshot | accounts/tests_permission_snapshot.py::PermissionSnapshotTests | a51494d9c | Scenario-based: covers the listed scenarios and 4 customers, not every possible combination; tech_access capability decisions (`tech_access.resolver.decide`) are not in it (untouched) |
| PERM-2 | Simple-role definitions | accounts/models.py (`Membership._legacy_namespace`) → accounts/role_definitions.py | 4 × 87 keys written out per role | Low (maintainability) | One place per role; a new key is added once | Grant sets + `legacy_role_flags()` | Done | 207 → 6 (models) + ~95 (definitions) | PermissionSnapshotTests (`legacy_roles`, `effective`) | 56509abc4 | Editor / Read-Only now set `view_profitability=False` explicitly instead of receiving False from `derive_legacy_flags`; the resulting namespace is identical (snapshot) |
| PERM-3 | Classic system templates | accounts/models.py (`get_or_create_system_templates`) → accounts/role_definitions.py | 7 dicts × ~105 keys | Low (maintainability) | Differences between templates are explicit | Grant sets defined from each other + `classic_template()` | Done | 844 → 2 (models) + ~85 (definitions) | PermissionSnapshotTests (`system_template_data`, `global_templates`) | 56509abc4 | Keys a template leaves at the model default are kept as explicit omit lists (needed for identical creation data) |
| PERM-4 | MSP sample roles | same | Supersets copied in full | Low | Same | Explicit unions | Done | 262 → 6 (models, incl. Full Admin) + ~70 (definitions) | PermissionSnapshotTests (`system_template_data`) | 56509abc4 | — |
| PERM-5 | "Can write" list | accounts/models.py, core/decorators.py, accounts/role_migration.py | 4 identical copies | Low | One definition | `WRITE_PERMISSION_KEYS`, old names bound to it | Done | 4 copies → 1 | PermissionSnapshotTests (`can_write`, derived `vehicles_manage`, threat work keys) and the authorization suites below | 0be0c8395 | `accounts.role_migration` is used by migration 0046: the value is identical, the module now imports it |

`accounts/models.py`: 3,217 → 1,913 lines (−1,304); `accounts/role_definitions.py`: +281. Net
production code −1,023 lines.

## Looked at, not consolidated

- `core.decorators.ADMIN_PERMS` / `OWNER_PERMS` vs `Membership.can_admin`: same keys, but `can_admin`
  also honours the simple Owner/Admin role without a template; not identical logic, left alone.
- `permission_utils.user_has_org_perm` / `_direct_org_perm` and `orgs_with_perm` /
  `_direct_orgs_with_perm`: similar shape, different rules (access groups, staff scope); not identical.
- `role_seeds` and `rmm_role_templates`: already set-based (`_on`, `template_rows`), no repetition of
  this kind.
- `derive_legacy_flags` and `role_migration.EXPLICIT_MAPPING` describe the same derivation for two
  targets (simple roles live, existing templates in migration 0046); merging them would change a
  migration's code path, which this workstream does not do.

## Tests run (2026-12-17, dev/opt-perms)

- `accounts.tests_permission_snapshot` against the unrefactored code (snapshot generated, then rerun:
  2 tests OK), and against each refactor commit: OK, snapshot byte-identical.
- `makemigrations --check --dry-run`: No changes detected.
- Authorization suites after all code changes, one `fasttest` run, 2,110 tests, OK (2 skipped):
  `accounts tech_access vault rmm_permissions api_access`, `core.tests.test_authz_117_44`,
  `test_authz_search_dashboards`, `test_authz_tech_media`, `test_client_switcher_scope`,
  `test_dashboard_roles`, `test_nav_cache`, `test_nav_integrations_gate`, `test_nav_notifications`,
  `test_nav_overhaul`, `test_nav_reachability`, `test_nav_roles`, `test_nav_shell`,
  `test_navbar_grouping`, `test_navbar_sections`, `test_permissions_policy`,
  `test_search_permissions`, `test_settings_access`, `test_tenant_isolation`,
  `test_vault_export_permission`, `test_vault_tenant_isolation`, `test_webhook_list_access`,
  `psa.tests.test_authz_117_40_42`, `psa.tests.test_authz_ops`, `psa.tests.test_procurement_itil`,
  `integrations.tests_authz_tech`, `monitoring.tests_authz_tech`, `assets.tests_authz_tech`.
- Not run: the full suite; MariaDB (CI only).

Security implications: none intended and none observed: the snapshot pins every role's grants and
cross-customer denial, and it is unchanged. No dependency added.
