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
