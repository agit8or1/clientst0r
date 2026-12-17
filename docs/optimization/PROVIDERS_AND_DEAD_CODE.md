# Providers, duplicated integration code, obsolete code and dependencies (Phase 153, W6)

Workstream W6 of Phase 153 (roadmap ids 153.50–153.54), branch `dev/opt-providers`, based on v3.17.911.
Rule followed throughout: characterize first (tests that pass on the old code), then consolidate; nothing is
removed without the evidence written down here. Line counts are physical lines (`wc -l`).

## Register

| ID | Component | File | Description | Severity | Impact | Solution | Status | Lines before → after | Test evidence | Commit | Limitations |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P-50a | AI providers (153.50) | docs/services/llm_providers.py | Moonshot and OpenAI `generate()`/`test_connection()` identical apart from URL, label and probe text; MiniMax chat v2 the same protocol with a different URL, token field and status block; Anthropic and MiniMax Coding identical SDK calls | Low (maintainability) | Five copies of request/response/error handling | `_ChatCompletionsProvider` (Moonshot, OpenAI, MiniMax) and `_AnthropicCompatibleProvider` (Anthropic, MiniMax Coding); provider-specific URLs, auth, models, payload fields, messages and receipt vision kept | Done | module 930 → 710; cloud providers 513 → 297 | `docs/tests_llm_providers.py` (3 classes, 30 tests) | see git log | No live provider call |
| P-50b | AI providers (153.50) | same | API key could appear in returned error text: providers echo the key in 401 bodies (`Incorrect API key provided: …`) and exceptions may include it; errors are shown to administrators and may be logged by callers | Medium (secret exposure to UI/logs) | Key in Settings → AI test result and in caller logs | `_redact()` on every error string (key; MiniMax also group id via `_secrets()`); HTTP error bodies capped at 500 characters | Done | — | `test_key_never_in_error`, `test_key_never_in_error_or_log`, `test_error_body_bounded` | see git log | Redaction is exact-match on the configured key |
| P-50c | AI providers (153.50) | same | Chat-completions calls used one 120 s value for connect and read, no retry; Anthropic SDK retries (default 2) at 280 s | Low (fault isolation) | An unreachable host held a worker 120 s; SDK worst case 3 × 280 s > 300 s worker timeout | Connect 10 s / read 120 s (test 30 s, vision 60 s); one retry after 1 s, only on connect timeout, 429 or 503 (the provider did not run the request); never on read timeout or 5xx other than 503. SDK `max_retries` pinned at 2 | Partial | — | `test_timeouts_and_retry_fit_worker_budget`, `test_retry_*`, `test_no_retry_on_server_error`, `test_sdk_retries_are_limited` | see git log | SDK worst case unchanged (lowering retries or timeout changes long document generation; owner decision) |
| P-50d | AI providers (153.50) | same | `get_configured_provider()` passes `group_id` to `MiniMaxCodingProvider`, whose constructor rejected it (TypeError in receipt OCR and floor-plan generation when MiniMax Coding is selected) | Low (bug) | Feature unusable with that provider | Constructor accepts and ignores `group_id` | Done | — | `FactoryTests.test_configured_minimax_coding_builds` | see git log | `get_configured_provider()` still reads `MINIMAX_API_KEY`/`MINIMAX_MODEL` for MiniMax Coding while the documentation generator reads `MINIMAX_CODING_*`; left as is (changing which key is used is a behaviour change) |
| P-52a | Monitoring JSON API (153.52) | monitoring/api_views.py | Nine copies of the JSON-decode / ValueError / Http404 / 500 handler, four copies of the content-type check, four of the selected-customer lookup, four of the patch-panel lookup, two of the board-position update | Low (maintainability) | Fixes to one endpoint's error handling missed the others (the Http404 pass-through had to be added nine times) | `_api_errors(invalid_value, invalid_json)` decorator, `_fail`, `_json_required`, `_in_selected_customer`, `_patch_panel`, `_panel_port`, `_set_board_position`; per-endpoint messages kept (e.g. `Invalid JSON` on the asset-port endpoint, `Invalid value` only where it was a 400 before) | Done | 1005 → 740 | `monitoring/tests_api_views_contract.py::MonitoringApiContractTests` (exact JSON and key order, status codes) | see git log | An unexpected error raised before the old `try` (lookup, content-type check, DELETE) now returns the JSON 500 instead of Django's HTML 500; same status |
| P-52b | Monitoring JSON API (153.52) | monitoring/api_views.py, monitoring/urls.py | `api_views.patch_panel_ports_list` was unreachable: `api/patch-panels/<pk>/ports/` is declared earlier for `patch_panel_views.patch_panel_api_ports`, so Django never dispatched to it (it also filtered `rack__organization=None` in global view) | Low (dead code) | 45 lines never executed | URL name `api_patch_panel_ports_list` kept and pointed at the view that always served the path | Done | (in P-52a) | `test_patch_panel_ports_list_name_resolves_to_patch_panel_view` | see git log | — |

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
