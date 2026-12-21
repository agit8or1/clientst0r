# Decomposition of modules above 2,000 lines (Phase 153, roadmap 153.71)

Branch `dev/opt-modules`, based on `dev/opt-base` (69be7e26d). `psa/views.py` is roadmap 153.70 (another
workstream) and is not covered here. Line counts are physical lines (`wc -l`).

## Method

Each module becomes a package of the same name. One commit per module; nothing else changes in that commit apart
from the references listed for the module.

- **Moved verbatim.** Every top-level statement of the old module (functions, classes, constants, section comments)
  is copied unchanged into one submodule, in the old order. A check (`verify`, below) compares the statements of
  the old file (from git) with those of the submodules: each must appear exactly once, nothing added.
- **The only textual changes inside moved code**, required because the code now sits one package deeper:
  - relative imports get one more leading dot (`from .models import X` → `from ..models import X`), including
    imports inside functions;
  - `logging.getLogger(__name__)` becomes `logging.getLogger('<old module name>')`, so log records keep their
    logger name (log configuration, `assertLogs` and log searches are unaffected).
  Uses of `__file__`, other uses of `__name__`, and `global` assignments to module state shared across submodules
  are stopped by the tool and handled by hand (recorded per module).
- **Imports.** Each submodule imports only the names its code uses (the old import statements, filtered to those
  names) and takes shared helpers from a sibling submodule. The submodules form an acyclic graph (no import
  cycles; the quality ratchet counts them).
- **Compatibility.** The package `__init__.py` keeps the old module docstring and import block and re-exports
  every name the old module bound, so `from <module> import <name>`, `<module>.<name>`, URL configurations
  (`views.<name>`) and the names other code imports keep working. Checked by importing the old file from git and
  comparing its names with the package (`exports`, below) and by
  `core/tests/test_module_decomposition.py::SplitPackageSurfaceTests`.
- **Patches.** A test that patches `<module>.<name>` replaces the package attribute only; code in a submodule looks
  the name up in the submodule. Every `patch('<module>.…')`, `patch.object(<module>, …)` and `assertLogs` target
  was searched for (tests and production code); the changes are listed per module.
- **References by path or view name.** The authorization inventory names views by `__module__`, so the entries of
  the moved views change from `<module>.<name>` to `<module>.<part>.<name>`: the reviewed allowlist
  (`docs/security/authz-public-allowlist.json`) and record-lookup review (`docs/security/authz-object-review.json`)
  entries are renamed and `docs/security/authz-inventory.json` regenerated
  (`python3 scripts/security/authz_inventory.py`); the regenerated inventory is identical to the old one apart
  from those view paths and the file references in reviewed checks. `docs/feature-inventory.json` evidence that
  named the old file now names the submodule(s) holding the feature. Scanner register entries
  (`.github/security-exceptions.toml`) that name the old file are updated per module.

Tools (kept out of the repository, run from a scratch directory): `split.py` (the split, from a spec of line ranges
per submodule), `verify.py` (statements moved verbatim), `check_exports.py` (every old name importable),
`inv_same.py` (inventory identical apart from view paths), `dupcheck.py` (duplicated lines touching the package).

## Register

| Module | Lines before | Package after (lines) | Largest submodule | Status |
|---|---|---|---|---|
| `reports/views.py` | 5,218 | 12 submodules + `__init__.py` (5,425 in all) | `operations_reports.py` 957 | Done |
| `integrations/views.py` | 4,954 | 11 submodules + `__init__.py` (5,198 in all) | `unifi.py` 824 | Done |
| `core/settings_views.py` | 3,656 | 10 submodules + `__init__.py` (3,822 in all) | `snyk.py` 1,037 | Done |
| `docs/views.py` | 3,412 | 9 submodules + `__init__.py` (3,619 in all) | `documents.py` 865 | Done |
| `core/views.py` | 2,836 | 5 submodules + `__init__.py` (2,923 in all) | `mobile.py` 1,111 | Done |
| `accounts/views.py` | 2,415 | 7 submodules + `__init__.py` (2,535 in all) | `organizations.py` 662 | Done |
| `assets/views.py` | 2,100 | 6 submodules + `__init__.py` (2,212 in all) | `asset_pages.py` 579 | Done |

## Summary

Seven modules split (24,591 lines before; largest submodule now 1,111 lines). Production Python modules above 2,000
lines: 17 at the 153.4 baseline, 15 on `dev/opt-base` (153.40 and 153.60 work), 8 after this branch. Import cycles
unchanged (1, 3 modules: `office.providers`, not touched here). Quality baseline re-recorded at the end
(`scripts/quality/quality-baseline.json`, reason "153.71 …").

Cost recorded honestly: Python duplicated lines 8,129 → 8,217 (+88, 2.03 % → 2.05 %). Each package `__init__.py`
keeps the old import block so every previously importable name stays importable, and a submodule that needs the
same run of six or more of those imports repeats it; the duplication scan counts such runs. Within the ratchet's
0.02-point rounding tolerance; recorded in the new baseline. Reordering or merging the `__init__` imports would
remove most of it but changes import order at package load, which was not worth the risk in a move-only change.

Patch retargeting was checked to matter: with the old target `integrations.views.get_request_organization`,
`integrations.tests_platform_scope_51_91.PlatformScopeTests.test_global_view_customer_picker` fails after the
split (the package attribute is patched, the view in `overview.py` is not); with the new target it passes.

## Modules above 2,000 lines left, and why

After `dev/fin-debt` (2026-12-20) split `core/models.py` and `integrations/models.py` (below), these remain. That branch
also left the last three alone because other open branches edit them in parallel:

| Module | Lines | Why not split here |
|---|---|---|
| `psa/views.py` | 13,393 | Roadmap 153.70, another workstream. |
| `psa/models.py` | 9,504 | Models: the proof method is in place (see `core/models.py` below). Not split on `dev/fin-debt` (2026-12-20): `dev/fin-authz` and `dev/fin-dash` have uncommitted edits to it, and a split moves every line those edits touch; split once they are merged. |
| `assets/models.py` | 2,147 | A dry run splits it cleanly (5 submodules, largest 895 lines, no cycle once `AssetBaseline` sits with `Asset`). Not split on `dev/fin-debt`: `dev/fin-authz` has uncommitted edits to it; split once merged. |
| `core/dashboard_widgets.py` | 2,710 | The widget registry is module state rebuilt with `global WIDGETS, BY_KEY, KEYS, …` in `_register` (import time and tests), read by about 25 modules and tests as `dw.<name>` and patched with `patch.object(dw, …)` (`_STRIP`, `build_kpi_monitors`, `visible_tickets`) and `patch('core.dashboard_widgets.…')`. Submodules holding their own bindings of that state would stop seeing re-registrations and patches; splitting needs a registry object first (a behaviour-level refactor, not a move). The split tool refuses it (`global` assignment). |
| `core/navigation.py` | 2,657 | Mostly the navigation registry as data (`SECTIONS` alone is 748 lines, `PRIMARY` 161), read as `navigation.<name>` by about 40 modules and tests and patched with `patch.object(navigation, 'destinations_for', …, create=True)`. Splitting the data from the functions that read it is a candidate for a later pass; not attempted here. |
| `vault/views.py` | 2,123 | Security-sensitive; `vault/tests_paths_web.py` spies on `vault.views.decide` for every web vault path, so a split must patch `decide` in each submodule that calls it, which restructures that test. Left for the vault workstream. |

## Models modules (dev/fin-debt, 2026-12-20)

The same tool and rules, with three extra proofs because Django reads models by import:

- **Migration state.** `makemigrations --check --dry-run` for the app finds nothing
  (`core/tests/test_module_decomposition.py::SplitModelMigrationStateTests`), and the state of every model of the
  core, integrations, assets and psa apps (`ModelState.from_model`: fields, options, bases, managers, table; 200
  models) was dumped before and after and compared: identical apart from class paths Django prints for objects that
  are not part of migrations (listed per package below).
- **Registration order.** The parts are listed in the old module's order and import only earlier parts, so Django
  registers the models in the same order as before (checked on the dump, and by
  `::SplitModelPackageTests`).
- **Names and patches.** Every old top-level name is re-exported (`::SplitPackageSurfaceTests`); no test patches a
  module attribute of these modules (`patch('core.models.…')` / `patch.object(<models module>, …)`: none).

### core/models.py → core/models/

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 48 | old docstring and import block; re-exports |
| `organization.py` | 433 | Organization, BetaTesterRequest, ConsultRequest, SupportRating (20–445) |
| `base.py` | 325 | badge colours, Tag, BaseModel, Relation, Favorite, SecureNote (446–759) |
| `settings.py` | 653 | SystemSetting (760–1402) |
| `scheduling.py` | 1,143 | ScheduledTask (1403–2540) |
| `cluster.py` | — | added after the split (59.12, 2026-12-21): SchedulerLease, SharedCacheEntry (new models, not moved) |
| `security.py` | 585 | SnykScan, firewall settings / rules / log, SecureNoteAccessLog (2541–3119) |
| `webhooks.py` | 296 | Webhook, WebhookOutbox, WebhookDelivery (3120–3407) |
| `package_scans.py` | 148 | SystemPackageScan, PythonPackageScan, SystemWarningNotification (3408–3550) |
| `user_state.py` | 503 | recent clients / devices / pages, page favorites, saved views, dashboard role defaults and mappings, readiness results, off-host backups, training progress, offline devices, custom menu links (3551–4044) |

- verify: 39 statements in the old module, 39 in the submodules, none missing or added; 51 old top-level names
  (imports included), none missing from the package.
- Migration state: identical apart from the printed path of `SecureNote` in the auto-created through models of
  `SecureNote.recipients` and `.read_by`.
- Hand fix: `SystemSetting` has the class attribute `BACKGROUND_PRESET_CHOICES = BACKGROUND_PRESET_CHOICES`; the
  symbol table treats the right-hand name as class-local, so the tool did not import it into `settings.py`; added to
  that file's `core.backgrounds` import (ruff F821 caught it).
- References: `docs/security/authz-object-review.json` (secure note link check) names `core/models/base.py`;
  `docs/feature-inventory.json` evidence naming `core/models.py` (26 entries) names the submodule(s) holding the
  model each feature uses.

### integrations/models.py → integrations/models/

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 42 | old docstring and import block; re-exports |
| `connections.py` | 313 | ConnectionOwnership, PSAConnection, ExternalObjectMap, PSACompany, PSAContact, PSATicket (18–319) |
| `rmm.py` | 436 | RMM connections, devices, alerts, software, device snapshots (320–745) |
| `network.py` | 203 | UniFi, Omada, Grandstream connections (746–938) |
| `microsoft365.py` | 343 | M365 connections, document grants, allowed locations, linked cloud documents, edit sessions (939–1271) |
| `commerce.py` | 862 | distributor, accounting, payment, warranty and tax connections, accounting audit log, customer links, item mappings, invoice push attempts, sync jobs, webhook events (1272–2117) |
| `sync_health.py` | 224 | IntegrationSyncHealth, NetworkAssetLink, Rem0te identities and replay guard, strip preferences (2118–2329) |

- verify: 37 statements in the old module, 37 in the submodules, none missing or added; 52 old top-level names
  (imports included), none missing from the package.
- `NetworkAssetLink` stays with the sync health models (its old position) rather than with the network
  connections, so the registration order is unchanged.
- Migration state: identical apart from the printed path of the plain mixin `ConnectionOwnership` in the bases of
  the eleven connection models (not a model, absent from every migration; `makemigrations` writes nothing).
- References: `docs/feature-inventory.json` evidence naming `integrations/models.py` (14 entries) names the
  submodule(s) holding the model each feature uses. Authorization inventory: unchanged.

## reports/views.py → reports/views/

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 83 | old docstring and import block; re-exports |
| `common.py` | 84 | organization helpers (26–57); `_parse_date`, `_fmt_money`, `_fmt_pct`, `PROFITABILITY_LABEL`, `_financial_definitions`, `_csv_response` (used by three submodules) |
| `generation.py` | 666 | reports home, templates, generation, generated reports, schedules, analytics (58–187, 442–961) |
| `dashboards.py` | 269 | report dashboards and widgets (188–441) |
| `psa_reports.py` | 109 | PSA report list, runner, CSV (962–1059) |
| `profitability.py` | 556 | profitability, effective hourly rate, revenue leakage, SLA trends, margin analytics (1060–1646) |
| `executive.py` | 311 | executive scorecard, client health, CRM funnel, security alert MTTA (1805–2103) |
| `wallboards.py` | 603 | wallboard, its data feed, configurable wallboards (1647–1804, 2104–2528) |
| `agreements.py` | 337 | agreement reconciliation and profitability (2529–2760, 2962–3055) |
| `saved_queries.py` | 215 | saved queries (2761–2961) |
| `financial_reports.py` | 705 | accounting / A/R aging / bank / billing reconciliation, multi-location, MRR forecast (3056–3751) |
| `procurement_reports.py` | 530 | procurement summary and forecasting, vendor cost history, asset lifecycle, hardware margin (3925–4446) |
| `operations_reports.py` | 957 | software compliance, ticket aging, SLA forecast, quote conversion, KPI, operational, workflow, trends (3752–3924, 4447–5218) |

- verify: 111 statements in the old module, 111 in the submodules, none missing or added. exports: 147 names, none
  missing, none of a different type. Submodule imports acyclic.
- Rewrites inside moved code: relative imports only (no logger, `__file__` or `global` in this module).
- Patch targets: none (`patch('reports.views.…')` / `patch.object` on the module: no occurrences). Tests and code
  that import names from `reports.views` (`_local_day_bounds`, `_user_can_see_wallboards`, `_global_templates_ok`,
  `_global_wallboards_ok`, `get_user_organizations`) use the re-exports.
- Authorization: `reports.views.saved_query_delete` / `saved_query_form` review entries renamed to
  `reports.views.saved_queries.*`; their check text pointed at stale lines of the old file
  (`reports/views.py:2905`, `:2740-2750,2789`) and now names the current lines (`reports/views/saved_queries.py:209`,
  `:46-55,88`). Inventory regenerated: 3,562 endpoints, 0 unknown, identical apart from view paths.
- Feature inventory: 48 entries that named `reports/views.py` now name the submodule(s) with the feature.
- Ruff (0.17.7, the CI version) on the package: the CI rule sets (F401, F841, F811, F601, F632, PLE2502, DTZ003,
  B006) and F821–F823 pass; the `S` rules report the same single S112 finding as on the old file
  (`wallboards.py:169`, old line 1795).
- Quality ratchet: PASS. Python duplicated lines 8,129 → 8,141 (+12: the package `__init__` repeats the old
  import block, which one submodule also needs in full); duplication % unchanged (2.03 %). Modules above 2,000
  lines −1.
- Tests (`~/.cache/test-pydeps/fasttest`): `reports core.tests.test_page_budgets core.tests.security
  core.tests.test_dev_status core.tests.test_roadmap_dashboard core.tests.test_authz_117_44
  core.tests.test_command_palette`: 631 tests, OK. `core.tests.test_module_decomposition`: 4 tests, OK.

## integrations/views.py → integrations/views/

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 94 | old docstring and import block (including the mid-file accounting import); re-exports |
| `common.py` | 153 | `logger`, `_rem0te_summary`, `psa_staff_only`, `rmm_staff_only`, `_platform_suppliers`, `__reverse_safe`, `_encryption_error_message`, `_owner_choices_for`, `_provider_picker` (33–83, 284–363, 381–392) |
| `overview.py` | 216 | integrations list page (84–283) |
| `psa.py` | 498 | PSA connections, synced records, organization mapping (364–380, 393–715, 1780–1916) |
| `rmm.py` | 787 | RMM connections, pairing, devices, alerts, software, sync, client import, organization mapping (716–1272 without `_refuse_blocked_device`, 1623–1779, 1917–1983) |
| `rmm_review.py` | 385 | association review, device decisions, device open/delete, map data; `_refuse_blocked_device` (1226–1241, 1273–1622) |
| `network.py` | 427 | shared network-controller views (153.51), site mapping helpers, asset import helper, Omada and Grandstream (1984–2131, 2334–2442, 3044–3198) |
| `unifi.py` | 824 | UniFi views, `unifi_site_org`, sync, import, placement (2132–2331, 2443–3043) |
| `m365.py` | 550 | Microsoft 365 (3199–3734) |
| `distributors.py` | 388 | distributors (3735–4106) |
| `accounting.py` | 676 | accounting connections, OAuth, webhooks, queue (4107–4606, 4770–4874, 4894–4954) |
| `warranty.py` | 200 | warranty connections and the per-asset check (4607–4769, 4875–4893) |

- verify: 157 statements, none missing or added. exports: 219 names, none missing (`_UNIFI`, `_OMADA`,
  `_GRANDSTREAM` are `_NetworkKind` instances: the comparison imports a second copy of the old module, whose class
  object differs). Submodule imports acyclic: `_refuse_blocked_device` moved with the review views and
  `unifi_site_org` with the UniFi views to break the two cycles the first layout had (rmm ↔ rmm_review,
  network ↔ unifi).
- Rewrites inside moved code: relative imports; `logging.getLogger(__name__)` in `distributor_stock_check`
  (old line 4088) → `logging.getLogger('integrations.views')`. The module logger was already
  `logging.getLogger('integrations')` and is unchanged.
- Patch targets changed (intent unchanged; each now patches the submodule whose code looks the name up):

  | Test | Old target | New target |
  |---|---|---|
  | `core/tests/test_error_responses.py` `_call` (distributor and accounting test views) | `integrations.views.get_object_or_404` | `f'{view.__module__}.get_object_or_404'` (the called view's submodule) |
  | `integrations/tests_platform_ownership.py` `_denied` | `integrations.views.get_provider`, `integrations.views.get_rmm_provider` | `integrations.views.psa.get_provider`, `integrations.views.rmm.get_rmm_provider` |
  | `integrations/tests_platform_ownership.py` `test_sync_role_passes_the_sync_gate` | `integrations.views.get_provider` | `integrations.views.psa.get_provider` (only PSA views call `get_provider`; the UniFi sync this test posts to never did, before or after) |
  | `integrations/tests_platform_scope_51_91.py`, `integrations/tests.py` (`integration_list`) | `integrations.views.get_request_organization` | `integrations.views.overview.get_request_organization` |
  | `integrations/tests_authz_tech.py` | `integrations.views._get_unifi_provider`, `integrations.views.get_request_organization` (`_get_unifi_connection`) | `integrations.views.unifi._get_unifi_provider`, `integrations.views.unifi.get_request_organization` |

  `accounts/tests_authz_explicit_grants.py` and `audit/tests_audit_first_exports.py` call views through the
  package (re-exports, unchanged).
- Authorization: the inventory registry recognises `psa_staff_only` / `rmm_staff_only` wrappers by code key
  (`module:qualname`); the two keys in `core/authz_inventory/registry.py` now name `integrations.views.common`
  (without this the 31 PSA/RMM endpoints they guard became UNKNOWN). 2 allowlist and 17 review entries renamed;
  7 review texts pointed at old (partly stale) lines and now name the current file and lines. Inventory
  regenerated: 3,562 endpoints, 0 unknown, identical apart from view paths and those texts.
- Scanner register: the CodeQL `py/clear-text-logging-sensitive-data` entry for `integrations/views.py` (open
  alert at old line 1847 on main, the PSA company mapping log) now names `integrations/views/psa.py` (line 430);
  `docs/security/SCANNER_EXCEPTIONS.md` regenerated (`python3 scripts/ci/scanner_exceptions_doc.py`; it also
  picked up a gitleaks entry another workstream had added to the register without regenerating).
- Feature inventory: 20 entries now name the submodule(s).
- Ruff 0.17.7: CI rule sets and F821–F823 pass; `S` rules: the same findings (rule and count) as the old file.
- Quality ratchet: PASS; Python duplicated lines +12 (package `__init__` import block), duplication % unchanged.
- Tests: `integrations core.tests.test_error_responses accounts.tests_authz_explicit_grants
  audit.tests_audit_first_exports core.tests.test_page_budgets core.tests.security core.tests.test_dev_status
  core.tests.test_roadmap_dashboard core.tests.test_module_decomposition core.tests.test_security_scanning`:
  1,328 tests, OK (1 skipped).

## core/settings_views.py → core/settings_views/

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 77 | old docstring and import block; re-exports |
| `common.py` | 47 | `_HEX_COLOR_RE`, `_is_hex_color`, `logger`, `get_project_home`, `get_user_home`, `is_superuser`, `_every_minutes` (29–68) |
| `security.py` | 188 | security dashboard, security features, vault import, vault visibility (69–164, 3449–3461, 3586–3656) |
| `general.py` | 491 | general, security, features, SMTP, scheduler settings and the `apply_*_post` helpers the Setup Assistant imports (165–644) |
| `directory.py` | 169 | LDAP settings and test (645–802) |
| `system.py` | 512 | system status, maintenance (803–1296) |
| `ai.py` | 416 | AI and LLM settings and test (1297–1699) |
| `snyk.py` | 1,037 | Snyk settings, scans, remediation, CLI install and upgrade, restart (1700–2723) |
| `data.py` | 607 | KB import, data export, demo data import (2724–3317) |
| `sms.py` | 143 | SMS provider settings (3318–3448) |
| `api_keys.py` | 135 | API key validation endpoints (3462–3585) |

- verify: 93 statements, none missing or added. exports: 122 names, none missing or of another type. Imports
  acyclic (only `api_keys` → `ai` for `_saved_ai_key`, everything else → `common`).
- Rewrites inside moved code: relative imports only (the module logger is `logging.getLogger('core')`, unchanged).
- Patch targets: none (no `patch('core.settings_views.…')` or `patch.object` on the module). `core/setup_assistant_steps.py`
  imports `apply_*_post`, `NOTIFICATION_DAYS`, `NOTIFICATION_FLAGS` through the package; `core/urls.py` uses
  `settings_views.<view>` (re-exports).
- Authorization: 3 Snyk review entries renamed to `core.settings_views.snyk.*`, their line references now name
  `core/settings_views/snyk.py` (same decorator lines). Inventory regenerated: 3,562 endpoints, 0 unknown; identical
  apart from view paths and those texts, and one AI-workflow record: the inventory lists modules that call an AI
  provider with the scoping helpers and user-facing-output names found in the whole module file. The record was
  `core/settings_views.py` (helpers `for_organization`, `get_request_organization`, `orgs_with_perm` and
  user-facing output, all from other views in that file) and is now `core/settings_views/ai.py`, which references
  neither (the AI settings test is superuser-only and returns a JSON status). A file-level fact of the inventory,
  not a change in what the code does; no review rule applies to a record without user-facing output.
- Scanner register: 7 entries followed their findings, checked by running the scanners on the old file and on the
  package (Semgrep 1.189.0 with p/default p/django p/owasp-top-ten p/python, Bandit 1.9.4, Ruff 0.17.7): Semgrep
  `subprocess-injection` and `dangerous-subprocess-use` (2 each, the pip installs) and CodeQL
  `py/command-line-injection` (2) → `snyk.py`; Semgrep `sqlalchemy-execute-raw-query` (6), Bandit B608 and Ruff
  S608 (1 each, maintenance) → `system.py`; CodeQL `py/stack-trace-exposure` (2: data export and the APP_MASTER_KEY
  step of the demo import; the open GitHub alert at old line 3207 on main and the dismissed one at 2974) →
  `data.py`. Same totals per rule before and after (Semgrep 2/2/6 and `formatted-sql-query` 6; Bandit B404 6,
  B603 8, B105 2, B607 2, B110 1, B112 1, B608 1; Ruff S603 5, S607 2, S105 1, S608 1, S112 1, S110 1). CodeQL was
  not run locally; its two entries were placed from the alert locations on GitHub.
- Feature inventory: 15 entries now name the submodule(s).
- Quality ratchet: PASS.
- Tests: `core` (all core tests, including the authorization inventory, page budgets, dev status, roadmap dashboard,
  setup assistant, settings access and scanner register tests): 3,172 tests, OK (6 skipped).

## docs/views.py → docs/views/

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 80 | old docstring and import blocks (including the second block at old lines 46–49); re-exports |
| `common.py` | 455 | access checks and decorators (`_require_customer_visible`, `_require_full_source`, `_docs_flag`, `require_staff_user`, `require_kb_perm`), slug and upload helpers, document chooser, template reach, lifecycle and make-global / KB-scope helpers, action helpers (26–131, 2436–2527 and the named helpers) |
| `documents.py` | 865 | list, detail, create, edit, delete, upload, import, AI review and drafts (132–1089 without the helpers moved to `common`) |
| `global_kb.py` | 288 | global KB views (1090–1488 without the helpers moved to `common`) |
| `doc_templates.py` | 245 | templates and template lineage (1489–1613, 2816–2918) |
| `diagrams.py` | 447 | diagrams and diagram templates (1614–2044) |
| `categories.py` | 166 | categories (2045–2199) |
| `ai.py` | 212 | AI assistant, generate, enhance, validate, template lookup (2200–2396) |
| `review.py` | 448 | review and approval queues, versions, archive and drafts, KB analytics (2397–2435, 2528–2815, 2919–3021) |
| `export.py` | 413 | exports, bulk audience, customer groups, bulk make-global (3022–3412) |

- The submodule for templates is `doc_templates.py`, not `templates.py`, to keep it apart from template folders.
- verify: 117 statements, none missing or added. exports: 159 names, none missing or of another type. The first
  layout had a cycle (common → documents → global_kb → common); the helpers both document and global-KB views use
  (`_require_live_or_editor`, `_count_staff_view`, `_lifecycle_context`, `_link_source_template`, the
  make-global and KB-scope helpers) moved to `common`, after which the imports are acyclic.
- Rewrites inside moved code: relative imports; `logging.getLogger(__name__)` in `document_upload` (old line 674) →
  `logging.getLogger('docs.views')` (`core/tests/test_review_wave4.py` asserts on that logger name; unchanged).
- Patch targets changed: `docs/tests.py` `test_ai_review_unexpected_error_returns_json`:
  `docs.views._docs_ai_ready` → `docs.views.documents._docs_ai_ready` (the AI review view that test posts to).
  `docs/agreement_views.py` imports `_get_accessible_document` from the package (re-export).
- Authorization: the registry keys of `_docs_flag`, `require_staff_user` and `require_kb_perm` name
  `docs.views.common`; 3 review entries renamed and their text names the new files. Inventory identical apart
  from view paths and those texts.
- Scanner register: no entry names `docs/views.py`. (GitHub shows one open CodeQL `py/stack-trace-exposure` alert at
  old line 950 on main, not in the register; out of scope here and unchanged by the move.)
- Feature inventory: 16 entries now name the submodule(s).
- Ruff 0.17.7: CI rule sets and F821–F823 pass; `S` rules: no finding before or after.
- Quality ratchet: PASS.
- Tests: `docs audit.tests_audit_first_exports core.tests.test_review_wave4 core.tests.test_page_budgets
  core.tests.security core.tests.test_dev_status core.tests.test_roadmap_dashboard
  core.tests.test_module_decomposition core.tests.test_security_scanning`: 556 tests, OK.

## core/views.py → core/views/

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 48 | old docstring and import blocks (including the `csrf_exempt` import at old line 341); re-exports |
| `common.py` | 41 | `BOOTSTRAP_CSS`, `logger`, `is_superuser`, `_json_superuser_required`, `_superuser_test` (21–31, 1286–1300, 1706–1710) |
| `pages.py` | 420 | documentation, roadmap and its JSON, about, consultation, health, privacy, beta onboarding, consult requests, install page (32–417, 2810–2836) |
| `updates.py` | 985 | system updates, channel, upgrade backups and rehearsal, review, root helper install, checks, repair, apply, progress APIs, version diagnostic (418–1403) |
| `operations.py` | 318 | forced restart, emergency restart webhook, bug report (1404–1705) |
| `mobile.py` | 1,111 | mobile app builds and downloads (`download_mobile_app` alone is 885 lines), browser extension (1706–2809) |

- verify (with the rewrite below applied to the old text): 48 statements, none missing or added. exports: 69
  names, none missing or of another type. Imports acyclic (everything → `common`).
- Rewrites inside moved code: relative imports; `logging.getLogger(__name__)` (module logger and the one in
  `force_restart_services`) → `logging.getLogger('core.views')`; the fallback used when settings has no `BASE_DIR`,
  `Path(__file__).resolve().parent.parent` (four places in `pages.py`), becomes `.parent.parent.parent` so it still
  names the repository root from one directory deeper. Settings always define `BASE_DIR`, so the fallback is not
  reached in practice; the change keeps it correct.
- Patch targets changed: `core/tests/test_update_ux.py` `mock.patch('core.views.UpdateService')` →
  `core.views.updates.UpdateService` (`check_updates_now`). `audit/tests_audit_first_exports.py` keys its reviewed
  downloads by `module.function` of the routed view: `core.views.download_mobile_app` /
  `download_browser_extension` → `core.views.mobile.*`. `config/urls.py` imports `privacy_policy`,
  `beta_onboarding`, `health` from the package (re-exports).
- Authorization: the registry key of `_json_superuser_required` names `core.views.common`; 8 public allowlist
  entries renamed. Inventory identical apart from view paths.
- Scanner register: the CodeQL `py/clear-text-logging-sensitive-data` entry (root helper install output, GitHub
  alert at old line 957, `root_helper_install`) → `core/views/updates.py`. Semgrep (2 WARNING rules, 9 + 1),
  Bandit (B110 2, B404 4, B603 8, B607 7) and Ruff `S` (S607 7, S603 5, S110 2): same totals before and after;
  no other register entry names the file.
- Feature inventory: 8 entries. Four (49.13 search scoping, 49.16 export scoping, 49.18 AI data access, 51.30
  protected file downloads) named `core/views.py` without any view of it doing that work; they now name the
  package entry `core/views/__init__.py`, keeping what they claimed before (a reconciliation of those Phase 49
  entries is outside this item).
- Ruff 0.17.7: CI rule sets and F821–F823 pass. Quality ratchet: PASS.
- Tests: `core audit.tests_audit_first_exports`: 3,188 tests, OK (6 skipped).

## accounts/views.py → accounts/views/

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 63 | old docstring and import blocks (including the sign-in imports at old lines 2363–2369); re-exports |
| `common.py` | 8 | the module logger (`logging.getLogger('accounts')`, unchanged) |
| `switching.py` | 163 | customer switching, global view, access management (27–180) |
| `profile.py` | 568 | profile, sessions, layout, quick actions, theme, password change, two-factor setup (181–730) |
| `organizations.py` | 662 | customer list, create, detail, edit, SLA overrides, delete, support rating, service info (731–1207, 1317–1488) |
| `members.py` | 373 | member list, suspend, reactivate, welcome e-mail, add, edit, remove, ownership transfer (1208–1316, 1489–1737) |
| `users.py` | 577 | user management and customer merge (1738–2295) |
| `sign_in.py` | 121 | lockout page, old portal invite link, staff sign-in form and view (2296–2415) |

- verify: 53 statements, none missing or added. exports: 90 names, none missing or of another type. Imports
  acyclic (`users` → `members`, `profile`, `common`).
- Rewrites inside moved code: relative imports only.
- Patch targets: none. `config/urls.py` (`StaffLoginView`) and `accounts/tests.py` (`send_member_welcome_email`)
  import through the package.
- Authorization: 3 public allowlist entries and 1 review entry renamed to `accounts.views.sign_in.*`; the review text
  names `accounts/views/sign_in.py:69-75` (was the stale `accounts/views.py:2350-2356`). Inventory identical apart
  from view paths and that text. No registry key or scanner register entry names the module.
- Feature inventory: 10 entries now name the submodule(s).
- Ruff 0.17.7: CI rule sets and F821–F823 pass; `S`: 9 S110 before and after. Quality ratchet: PASS.
- Tests: `accounts core.tests.test_safe_redirect core.tests.test_page_budgets core.tests.security
  core.tests.test_dev_status core.tests.test_roadmap_dashboard core.tests.test_module_decomposition
  core.tests.test_security_scanning`: 971 tests, OK.

## assets/views.py → assets/views/

Not in the original candidate list, but a production module above 2,000 lines (2,100), so in scope for 153.71.

| Submodule | Lines | Contents (old lines) |
|---|---|---|
| `__init__.py` | 49 | old docstring and import block; re-exports |
| `asset_pages.py` | 579 | field filters, asset list, detail, create, edit, delete, asset JSON detail, equipment model lookups (21–437, 1050–1071, 1092–1217) |
| `contacts.py` | 266 | contacts (438–666, 1072–1091) |
| `ai_profile.py` | 398 | asset profile generation and AI documentation (667–1049) |
| `catalog.py` | 230 | equipment catalog (1218–1437) |
| `network_scan.py` | 435 | network scan import (1438–1861) |
| `rma.py` | 255 | RMA tracking, serial search and events (1862–2100) |

- The asset submodule is `asset_pages.py`, not `assets.py`, so `assets.views.assets` does not shadow the app name
  in reading.
- verify: 46 statements, none missing or added. exports: 75 names, none missing or of another type. Imports acyclic
  (no submodule imports another).
- Rewrites inside moved code: relative imports only (the loggers name `'assets'` / `'assets.views'` literally).
- Patch targets: none. `assets/tests_web_security_117.py` calls `views.network_scan_upload` through the package.
  `audit/tests_audit_first_exports.py` reviewed-download key `assets.views.network_scanner_download` →
  `assets.views.network_scan.network_scanner_download`.
- Authorization: registry key of `_catalog_staff_only` → `assets.views.catalog`; 6 review entries renamed, 3 texts
  name the new files and lines. Inventory: view paths and those texts, plus two file-level differences of the
  detector, recorded here:
  - `assets:contact_detail` lists one boundary fewer ("customers holding the permission"). The detector follows
    called names through the module's globals: `contact_detail` imports `can_view_row` inside the function, but the
    old module also imported it at the top, so the detector followed the top-level one into `can_view_row` and
    found `orgs_with_perm` there. `contacts.py` has no top-level `can_view_row` (no code in it uses one), so the
    detector no longer follows it. At run time the view always used its local import; the check is the same.
    Classification unchanged (protected).
  - The AI-workflow record `assets/views.py` is now two records, `ai_profile.py` and `asset_pages.py` (each calls the
    AI provider module), each with the scoping-helper names found in its own file.
- Scanner register: no entry names the file. Ruff `S`: 2 S110 before and after.
- Feature inventory: 11 entries now name the submodule(s).
- Ruff 0.17.7: CI rule sets and F821–F823 pass. Quality ratchet: PASS.
- Tests: `assets audit.tests_audit_first_exports core.tests.test_page_budgets core.tests.security
  core.tests.test_dev_status core.tests.test_roadmap_dashboard core.tests.test_module_decomposition
  core.tests.test_security_scanning`: 449 tests, OK.
