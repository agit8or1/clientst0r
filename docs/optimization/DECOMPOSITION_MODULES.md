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
