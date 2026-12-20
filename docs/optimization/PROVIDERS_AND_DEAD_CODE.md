# Providers, duplicated integration code, obsolete code and dependencies (Phase 153, W6)

Workstream W6 of Phase 153 (roadmap ids 153.50–153.54), branch `dev/opt-providers`, based on v3.17.911.
Rule followed throughout: characterize first (tests that pass on the old code), then consolidate; nothing is
removed without the evidence written down here. Line counts are physical lines (`wc -l`).

## Register

| ID | Component | File | Description | Severity | Impact | Solution | Status | Lines before → after | Test evidence | Commit | Limitations |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P-50a | AI providers (153.50) | docs/services/llm_providers.py | Moonshot and OpenAI `generate()`/`test_connection()` identical apart from URL, label and probe text; MiniMax chat v2 the same protocol with a different URL, token field and status block; Anthropic and MiniMax Coding identical SDK calls | Low (maintainability) | Five copies of request/response/error handling | `_ChatCompletionsProvider` (Moonshot, OpenAI, MiniMax) and `_AnthropicCompatibleProvider` (Anthropic, MiniMax Coding); provider-specific URLs, auth, models, payload fields, messages and receipt vision kept | Done | module 930 → 710; cloud providers 513 → 297 | `docs/tests_llm_providers.py` (3 classes, 30 tests) | see git log | No live provider call |
| P-50b | AI providers (153.50) | same | API key could appear in returned error text: providers echo the key in 401 bodies (`Incorrect API key provided: …`) and exceptions may include it; errors are shown to administrators and may be logged by callers | Medium (secret exposure to UI/logs) | Key in Settings → AI test result and in caller logs | `_redact()` on every error string (key; MiniMax also group id via `_secrets()`); HTTP error bodies capped at 500 characters | Done | — | `test_key_never_in_error`, `test_key_never_in_error_or_log`, `test_error_body_bounded` | see git log | Redaction is exact-match on the configured key |
| P-50c | AI providers (153.50) | same | Chat-completions calls used one 120 s value for connect and read, no retry; Anthropic SDK retries (default 2) at 280 s | Low (fault isolation) | An unreachable host held a worker 120 s; SDK worst case 3 × 280 s > 300 s worker timeout | Connect 10 s / read 120 s (test 30 s, vision 60 s); one retry after 1 s, only on connect timeout, 429 or 503 (the provider did not run the request); never on read timeout or 5xx other than 503. SDK clients (owner decision 2026-12-19): no SDK retries, connect 10 s, connect + read within 280 s, built by `anthropic_client_kwargs` — also the API key test (30 s) and the property URL importer, which used the SDK defaults (600 s, 2 retries) | Done | — | `test_timeouts_and_retry_fit_worker_budget`, `test_retry_*`, `test_no_retry_on_server_error`, `test_sdk_attempt_fits_the_worker_timeout`, `test_other_anthropic_clients_use_the_same_limits` | see git log | One attempt per SDK call: a 429 or a dropped connection is shown to the user instead of retried (on a 429 the SDK waited for Retry-After, up to 60 s, so no retry fits the worker budget). A single attempt keeps its 270 s read window, so long document generation is unchanged |
| P-50d | AI providers (153.50) | same | `get_configured_provider()` passes `group_id` to `MiniMaxCodingProvider`, whose constructor rejected it (TypeError in receipt OCR and floor-plan generation when MiniMax Coding is selected) | Low (bug) | Feature unusable with that provider | Constructor accepts and ignores `group_id` | Done | — | `FactoryTests.test_configured_minimax_coding_builds` | see git log | `get_configured_provider()` still reads `MINIMAX_API_KEY`/`MINIMAX_MODEL` for MiniMax Coding while the documentation generator reads `MINIMAX_CODING_*`; left as is (changing which key is used is a behaviour change) |
| P-51a | Network controllers (153.51) | integrations/views.py | Create / edit / delete of UniFi, Omada and Grandstream, and detail / test / sync / import of Omada and Grandstream, were copies differing only in model, form, label, provider constructor and the sync noun | Low (maintainability) | 21 view bodies kept in step by hand | `_NetworkKind` spec plus `_network_create/_edit/_delete` and `_flat_detail/_test/_sync/_import_assets`; the 21 views keep their names, URL names, decorators (`integration_access` level, `audited_change`, `require_POST`) and docstrings and call the shared helper | Done | views.py 5057 → 4939 | `integrations/tests_network_views_contract.py::NetworkConnectionViewContractTests` (templates, context, messages, redirects, provider arguments, sync/import bookkeeping); permissions by the existing `tests_platform_ownership` and `tests_credential_destination` | see git log | UniFi detail / test / sync / import differ (cloud and controller modes, placement) and stay separate |
| P-51b | RMM OS mapping (153.51) | integrations/providers/rmm/connectwise_automate.py, datto.py, rmm_base.py | Identical `_map_os_type` in ConnectWise Automate and Datto RMM | Low | Two copies | `rmm_base.standard_os_type`, used by both as `_map_os_type` | Done | 2 × 16 → 1 × 21 (shared, documented) + 2 × 2 | `integrations/tests_rmm_os_mapping.py::StandardOsTypeTests` (table recorded from the old copies, including the "IOS XE" → macos quirk) | see git log | Atera, NinjaOne, Syncro, Pulseway, ConnectWise RMM, Kaseya and Tactical mappings differ (osx vs os x, red hat, empty text → '', word matching) and are not merged: merging would change stored values. A missing OS name now maps to `other` instead of raising |
| P-51c | Accounting reconciliation (153.51) | integrations/providers/accounting/base.py, quickbooks_online.py, xero.py | QuickBooks Online `_reconcile_logged` and Xero's inner `_done` were the same audit-log-and-result code; `_adopt_memo` identical in both | Low (billing-adjacent) | Divergence would change the reconcile audit trail or credit-memo adoption of one provider | Both moved to `BaseAccountingProvider`; search logic (QBO DocNumber/customer queries and PrivateNote match; Xero Reference filter and VOIDED/DELETED skip) stays per provider | Done | 44 lines → 26 | `integrations/tests_accounting_reconcile_contract.py` (QBO and Xero: found / absent / HTTP error / exception result and audit row fields, memo adoption); existing `tests_invoice_push_safety`, `tests_accounting_completion` | see git log | Line building (`_sales_lines` vs `_line_items`) targets different schemas and is not merged |
| P-52a | Monitoring JSON API (153.52) | monitoring/api_views.py | Nine copies of the JSON-decode / ValueError / Http404 / 500 handler, four copies of the content-type check, four of the selected-customer lookup, four of the patch-panel lookup, two of the board-position update | Low (maintainability) | Fixes to one endpoint's error handling missed the others (the Http404 pass-through had to be added nine times) | `_api_errors(invalid_value, invalid_json)` decorator, `_fail`, `_json_required`, `_in_selected_customer`, `_patch_panel`, `_panel_port`, `_set_board_position`; per-endpoint messages kept (e.g. `Invalid JSON` on the asset-port endpoint, `Invalid value` only where it was a 400 before) | Done | 1005 → 740 | `monitoring/tests_api_views_contract.py::MonitoringApiContractTests` (exact JSON and key order, status codes) | see git log | An unexpected error raised before the old `try` (lookup, content-type check, DELETE) now returns the JSON 500 instead of Django's HTML 500; same status |
| P-52b | Monitoring JSON API (153.52) | monitoring/api_views.py, monitoring/urls.py | `api_views.patch_panel_ports_list` was unreachable: `api/patch-panels/<pk>/ports/` is declared earlier for `patch_panel_views.patch_panel_api_ports`, so Django never dispatched to it (it also filtered `rack__organization=None` in global view) | Low (dead code) | 45 lines never executed | URL name `api_patch_panel_ports_list` kept and pointed at the view that always served the path | Done | (in P-52a) | `test_patch_panel_ports_list_name_resolves_to_patch_panel_view` | see git log | — |
| R-53a | Obsolete code (153.53) | assets/models_flexible.py | Second definition of `AssetType`, `AssetTypeField`, `FlexibleAsset` (the live ones are in assets/models.py) | Low | Misleading duplicate; cannot even be imported | Removed | Done | 177 → 0 | Evidence E1 | see git log | — |
| R-53b | Obsolete code (153.53) | core/security_scan.py | `run_vulnerability_scan`, `get_dependency_versions`: no caller (the scanner moved to management commands) | Low | — | Removed | Done | 117 → 0 | E2 | see git log | — |
| R-53c | Obsolete code (153.53) | integrations/providers/unifi_cloud.py | Older copy of `UnifiCloudProvider`; production imports `integrations.providers.unifi.UnifiCloudProvider` | Low | Two clients for one API | Removed; the outbound-policy test keeps covering the live class | Done | 122 → 0 | E3; `integrations.tests` | see git log | — |
| R-53d | Obsolete code (153.53) | api/graphql/types.py | Graphene types nothing imports (schema defines its own) | Low | — | Removed | Done | 35 → 0 | E4 | see git log | — |
| R-53e | Obsolete templates (153.53) | core/templates/core/help/*.html (9) | Never rendered: help views render only `core/help/{index,section,search_results}.html`, and `core/help/index.html` resolves to the project-level `templates/` copy first (DIRS before app directories) | Low | Shadowed, stale help text | Removed | Done | 353 → 0 | E5 | see git log | — |
| R-53f | Obsolete templates (153.53) | templates/vehicles/{inventory_by_vehicle,inventory_global_list,shop_inventory_list}.html | Their views are now redirects to the unified inventory page | Low | — | Removed (the redirect views and URL names stay) | Done | 343 → 0 | E6 | see git log | — |
| R-53g | Obsolete templates (153.53) | templates/monitoring/patch_panel_detail_old.html + static/css/pages/monitoring__patch_panel_detail_old.css | Superseded page and its stylesheet; referenced only by each other | Low | — | Removed | Done | 432 → 0 | E7 | see git log | — |
| R-53h | Obsolete templates (153.53) | templates/core/system_updates_debug.html | Never rendered | Low | — | Removed | Done | 36 → 0 | E8 | see git log | — |
| R-53i | Broken commands (153.53) | assets/management/commands/export_equipment_fixtures.py; docs/management/commands/seed_kb_articles_generator.py | Listed by `manage.py help` but fail when run: the first imports `EquipmentVendor`/`EquipmentCategory` (no such models), the second has no `Command` class (helper functions nothing imports) | Low | An operator running them gets a traceback | Removed; `core/tests/test_management_commands_load.py` now loads every project command | Done | 501 → 0 | E9; `ProjectManagementCommandsLoadTests` | see git log | — |
| C-53 | Candidates kept (153.53) | see "Candidates not removed" | Unreferenced or test-only modules whose removal needs a decision | — | — | Owner decision 2026-12-19: the GraphQL introspection block wired in; the other candidates kept (reasons below) | Done | — | — | — | — |
| D-54a | Dependencies (153.54) | requirements*.txt | Every direct dependency checked: all imported or needed by name (CLI tool, settings string, security floor); 117.112 removed the four unused ones | — | — | No removal; `core/tests/test_unused_dependencies.py` makes the classification a CI ratchet | Done | — | `DirectDependencyUseTests` | see git log | pyasn1 kept (see below) |

## 153.50 AI providers

Characterization (`docs/tests_llm_providers.py`), run against the unchanged module first: 23 tests, 20 passed and 3
failed — the two key-in-error tests (P-50b) and the MiniMax Coding factory test (P-50d), i.e. the defects fixed here.
Asserted per provider: endpoint URL, headers (Bearer token / SDK `api_key`, `base_url`), payload (model, messages,
`max_tokens` or `tokens_to_generate`, temperature only on generate), timeouts, parsed text (text blocks only for the
SDK providers), error strings (`API Error <status>: …`, `API error: <status> - <body>`, `MiniMax error: …`, MiniMax
Coding HTML hint), connection-test messages, receipt vision request and parse, factory and settings selection.
Usage accounting: providers return only `success` and `content`; request accounting is done by
`docs.services.ai_guard.GuardedProvider` (`reserve_docs_request`) and is unchanged.

Broad `except Exception` blocks in the five consolidated providers were narrowed to the errors that can occur
(`anthropic.AnthropicError` plus malformed-answer errors; `requests.RequestException`, `ValueError`, parse errors).
Ollama is unchanged (already guarded by `core.safe_http`).

## 153.52 Monitoring API

Characterization first: `monitoring/tests_api_views_contract.py` (8 tests) passed unchanged on the old module, then
again after the consolidation. It pins every success body (keys and order), every 400 message, the 404 for another
customer's rack, device or panel, the logged JSON 500 and the DELETE answer. Permissions are untouched: each endpoint
keeps its `login_required`, `require_http_methods` and `monitoring_perm(..., owner(...))` decorators in the same order;
the new `_api_errors` decorator sits innermost, so permission refusals are produced exactly as before.

Evidence for P-52b: `grep -rn "patch_panel_ports_list\|api_patch_panel_ports_list"` (code, templates, JS) finds only
the URL pattern; `resolve('/monitoring/api/patch-panels/<pk>/ports/').func` is `patch_panel_views.patch_panel_api_ports`
before and after the change (Django uses the first matching pattern).

## 153.51 Integration providers

All three consolidations were characterized first; each new test module passed against the unchanged code (the OS
table was recorded by running both old `_map_os_type` copies over it: they agreed with each other on every row,
including `Cisco IOS XE` → `macos`, which is kept). Amounts, statuses and stored values are unchanged: the accounting
change only moves the audit-log/result helper and the memo adoption to the base class.

## 153.53 Obsolete code

Method per item: repository-wide search outside `venv/`, `node_modules/`, `.git/` and `staticfiles/` for the module
path (dotted and file form), every public name it defines, and the template path; dynamic loading checked separately
(`import_module`/`__import__` call sites, `apps.get_model` strings, settings, `INSTALLED_APPS`, URL configuration,
fixtures, migrations, `scripts/`, `deploy/`, `.github/`, systemd units, documentation). Computed template names
(`render_to_string(widget.template)`, `core/error_pages.get_template(template_name)`) cannot reach the removed files.
Nothing was removed on a scanner's word alone.

- **E1 assets/models_flexible.py** — only mentions: `docs/ROADMAP.md` (this item) and one stale line in
  `docs/ORGANIZATION_CASCADE_DELETION.md` (corrected to `assets.models.FlexibleAsset`). No `import_module`,
  `get_model`, fixture, admin or migration reference to the module. The three classes are defined in
  `assets/models.py` (lines 1389, 1450, 1546), which migrations 0002/0027 describe and every caller imports. Importing
  the module fails: `RuntimeError: Conflicting 'assettype' models in application 'assets'` (checked with Django 6.0).
  Unchanged since the initial commit (e95999f4a). Removing it changes no model state (no migration needed).
- **E2 core/security_scan.py** — `run_vulnerability_scan` and `get_dependency_versions` appear only in their own
  definitions; every other `security_scan` hit is the scheduler task type or a URL name. CHANGELOG mentions only.
- **E3 integrations/providers/unifi_cloud.py** — the only importer was `integrations/tests.py` (an outbound-policy
  assertion on this copy; the same test asserts the live class, kept). Production code
  (`integrations/network_assets.py`) imports `integrations.providers.unifi`. `docs/threat_intel/PROVIDERS.md` updated.
- **E4 api/graphql/types.py** — no import of `api.graphql.types`; `GRAPHENE['SCHEMA']` is `api.graphql.schema.schema`.
- **E5 core/templates/core/help/** — no reference to any of the nine paths; `core/help_views.py` renders only the
  three project-level templates; `get_template('core/help/index.html').origin` is `templates/core/help/index.html`.
- **E6 vehicles templates** — no reference to the three template paths; `vehicles/views.py` `inventory_global_list`,
  `inventory_by_vehicle` and `shop_inventory_list` only redirect ("Keep legacy aliases").
- **E7 patch_panel_detail_old** — the template and stylesheet reference only each other.
- **E8 system_updates_debug.html** — no reference to `updates_debug` anywhere.
- **E9 commands** — `grep -w` of both command names across code, deploy, systemd, scripts, CI, documentation and
  `docs/security/authz-inventory.json`: no caller. `EquipmentVendor`/`EquipmentCategory` are defined nowhere;
  `seed_kb_articles_generator.py` defines only `generate_*_articles_extended` functions that nothing imports.

### Candidates not removed (decision needed)

| Path | Lines | Evidence | Why kept |
|---|---|---|---|
| core/secrets_management.py | 320 | No Python import; `SECURITY.md` (lines 1092, 1839) documents `from core.secrets_management import sanitize_log_data` as the log-sanitising utility; `docs/feature-inventory.json` cites it as evidence for 151.9; its `Command` class is outside `management/commands/` and cannot run | Documented as a developer-facing import path: remove together with a SECURITY.md change **Kept** (owner decision 2026-12-19): documented developer import path and 151.9 evidence. |
| api/graphql/middleware.py | 28 | Was not imported (`GRAPHENE['MIDDLEWARE']` held only `DjangoDebugMiddleware`, DEBUG only), so anonymous visitors could read the schema by introspection | **Wired in** (owner decision 2026-12-19): anonymous `__schema` / `__type` refused outside DEBUG; the no-op `PermissionMiddleware` and the `print` `LoggingMiddleware` removed; `api/tests_graphql_introspection.py::AnonymousIntrospectionTests` (fails on the old settings) |
| licensing/costing.py | 66 | `monthly_license_cost` used only by `licensing/tests.py` | Tested helper that may be planned for a view; needs the licensing owner **Kept** (owner decision 2026-12-19): small tested helper. |
| integrations/credential_destination.py | 4 | Re-export shim of `core.credential_destination`, imported by tests in three apps | Intended shim (51.149); kept |
| integrations/management/commands/debug_org_import.py, debug_psa_sync.py; locations/management/commands/geocode_locations.py | 441 | No reference in code, deploy, scripts, CI or docs; imports resolve | Operator tools; may be run by hand during support. Not obsolete on this evidence **Kept** (owner decision 2026-12-19): support tools run by hand. |

The help-page and patch-panel items above were found with a reference scan of every template path; the
`core/tests/test_management_commands_load.py` test now fails for any command that cannot load.

## 153.54 Dependencies

Every direct dependency of `requirements.txt`, `requirements-graphql.txt` and `requirements-optional.txt` was mapped
to its import names and searched for (`import`/`from` lines and `import_module` strings in all project `.py` files),
then, for the ones never imported, in settings strings, deploy files and the lock's `# via` lines. Result: no further
removable package. 117.112 (505858a35) had removed requests-oauthlib, oauthlib, graphene-file-upload and
graphene-django-optimizer.

Needed although never imported: gunicorn (server command), pip-audit (scanner command), whitenoise and
django-cors-headers (settings strings), tinycss2 (bleach CSS sanitizer; removed together with bleach in 117.113), and the security floors sqlparse, anyio,
msgpack, filelock and pyasn1. Imported packages also used by name: argon2-cffi (Argon2 hasher and the vault
recovery kit), mysqlclient (database engine), django-two-factor-auth (its `[phonenumbers]` extra is needed by its own
migrations 0003/0004 even though no project code uses phone numbers).

**pyasn1 (candidate, kept).** No project module imports it; in the core lock it is `# via -r requirements.txt` only,
and only python-ldap / pyasn1-modules (optional LDAP set) use it. Moving the floor to `requirements-optional.txt`
would drop it from core installs, but the update flow installs `requirements-lock.txt` without `--upgrade` and installs
the optional lock only when `build-essential` is present (update.sh), so an LDAP install whose optional step is
skipped would no longer be forced past the vulnerable versions. The requirement file's own rule ("Do NOT remove
without re-running pip-audit") and that loss of enforcement outweigh a ~90 kB pure-Python package. Recorded in
`NOT_IMPORTED` of the new test with this reason.

**Lock regeneration check.** The 117.112 method (pip-compile 7.7.0, Python 3.12, `scripts/lock_requirements.sh`
with each output seeded from the current lock) was reproduced in a scratch copy: the core, GraphQL and optional
locks regenerated byte-identically; the build lock differed only in pip-tools moving `setuptools` into its "unsafe"
section. No lock was changed on this branch.

**Ratchet.** `core/tests/test_unused_dependencies.py::DirectDependencyUseTests` fails when a requirement is not in
its import-name table, when a listed package is no longer imported and has no recorded reason, or when a recorded
reason has gone stale (the package is imported again or no longer listed).
