# Module decomposition: psa/views.py (153.70)

Workstream of the Platform optimization program (roadmap Phase 153, item 153.70; finding OPT-020 in
[FINDINGS.md](FINDINGS.md)). `psa/views.py` (13,393 lines, the largest production module) is now the package
`psa/views/`, one module per responsibility. Behaviour, URL names, decorators and templates are unchanged; there is
no schema change and no migration. Every figure below was measured on branch `dev/opt-psa-views` (base
`69be7e26d`).

## What moved where

Code moved verbatim. The only textual changes inside moved code: relative imports gained one dot
(`from .models` → `from ..models`, the code now lives one package deeper), and each module lists the imports it
uses at its top (the old module's imports, including the ones in the middle of the file, filtered per module), in
the order the module first uses them: sorted the same way in every module, the shared Django and core imports formed
identical runs that raised Python duplication from 2.03 % to 2.07 % (156 duplicated header lines); in first-use
order 18 remain and the figure is unchanged.
Comment banners that sat above a mid-file import travel with the next moved statement. The logger keeps its name
(`logging.getLogger('psa.views')`, defined once in `_common` and imported where used).

Old line ranges are the first and last line of each moved statement in `psa/views.py` at `69be7e26d`; "defs" counts
the functions and constants the module defines.

| Module | Old lines | Lines now | Defs |
|---|---|---:|---:|
| `psa/views/_common.py` — customer reach, ticket scope, permission checks, request helpers used by several modules | 63-247, 1757-1765, 2170-2195, 3166-3169, 12938-12942 | 244 | 23 |
| `psa/views/tickets.py` — ticket list, detail, create, page panels | 250-1299, 1640-1754, 2005-2012, 5409-5448 | 1,250 | 23 |
| `psa/views/settings.py` — install-wide PSA settings, ranking weights, follow-up policy | 1302-1509 | 220 | 6 |
| `psa/views/ticket_actions.py` — comments, mentions, merge, attachments, watchers, follow-up pause | 1512-1534, 1772-2002, 2015-2167, 2198-2415, 2839-2963 | 789 | 17 |
| `psa/views/customers.py` — per-customer PSA settings, portal invitations | 1537-1637, 8215-8387 | 299 | 2 |
| `psa/views/ticket_status.py` — closeout, quick actions | 2427-2832 | 436 | 4 |
| `psa/views/canned_replies.py` | 2966-3125 | 176 | 4 |
| `psa/views/time_tracking.py` — timers, manual time, expenses, timesheets | 3132-3163, 3172-3348, 5507-5548, 11555-11989 | 723 | 19 |
| `psa/views/catalog.py` — service catalog and its governance | 3353-3644, 10964-11167 | 525 | 11 |
| `psa/views/projects.py` — projects, tasks, templates, timeline | 3652-3836, 5556-5666, 12108-12554 | 779 | 16 |
| `psa/views/recurring.py` — recurring ticket schedules | 3839-3981 | 158 | 2 |
| `psa/views/kb.py` — KB browsing, ticket KB links | 3984-4247 | 282 | 6 |
| `psa/views/approvals.py` | 4250-4371 | 137 | 4 |
| `psa/views/contracts.py` | 4379-4778 | 422 | 7 |
| `psa/views/email_ingestion.py` | 4781-5075 | 311 | 4 |
| `psa/views/quotes.py` — quotes, acceptance, quote to invoice / contract | 5083-5406, 5451-5504, 7879-7907, 13314-13393 | 518 | 8 |
| `psa/views/workflows.py` — workflow rules, templates, suggestions, process workflows on tickets | 5674-6190, 8137-8207 | 618 | 17 |
| `psa/views/dispatch.py` — dispatch board, travel, assignment, heatmap | 6198-6635, 8394-8548 | 621 | 9 |
| `psa/views/invoices.py` — invoices, payments, billing review, accounting, client account, charges, aging | 6643-7708, 7962-8129 | 1,269 | 27 |
| `psa/views/documents.py` — quote / invoice PDFs and email, document view notices | 7716-7876, 7910-7954, 13291-13311 | 256 | 6 |
| `psa/views/procurement.py` — requisitions, purchase orders, distributors, receiving, vendors | 8558-9719 | 1,184 | 26 |
| `psa/views/changes.py` — change requests (CAB) | 9727-10134 | 429 | 12 |
| `psa/views/problems.py` | 10142-10575 | 455 | 9 |
| `psa/views/releases.py` | 10583-10954 | 392 | 10 |
| `psa/views/outsourcing.py` | 11183-11501 | 347 | 6 |
| `psa/views/customer_responses.py` — CSAT answers, secure message replies | 11508-11548, 13225-13288 | 130 | 3 |
| `psa/views/workspace.py` — drafts, presence, checklist, sign-off, KB draft, job kit | 11996-12101, 12827-12935, 12945-13218 | 523 | 17 |
| `psa/views/technician.py` — My Work | 12561-12820 | 278 | 4 |
| `psa/views/__init__.py` — the old module's namespace (re-exports) and the patch compatibility | (docstring 1-7, imports) | 238 | — |

Line counts: before, one module of 13,393 lines; after, 29 files with 14,009 lines in total (per-module import
lists and docstrings), the largest 1,269 (`invoices.py`).

Placement rules: a helper used by views of more than one module moved down to `_common` (`_client_ip`,
`_scoped_ticket_for_write`, `_staff_or_403`, `_wants_json`, `_can_assign`, `_eligible_assignees`, besides the
helpers at the top of the old file); four definitions were placed by responsibility rather than by position
(`ticket_followup_pause` → ticket_actions, `ticket_route_urls` → tickets, `ticket_expense_add` → time_tracking,
`quote_detail` → quotes) and `_ticket_activity` sits with the ticket page that uses it. The modules form an acyclic
graph: every module imports `_common`; besides that tickets → workspace; ticket_actions and ticket_status →
tickets; quotes and documents → invoices; problems, releases and technician → changes. No module imports the
package itself; the import-cycle figures are unchanged.

## Compatibility

- **Names.** `psa/views/__init__.py` binds every name the old module bound: its 302 functions and constants
  (re-exported from their modules) and its 82 imported names (imported from the same sources). `from psa.views
  import X`, `psa.views.X` in `psa/urls.py`, `core/urls.py`'s `__import__('psa.views', ...)` and the call-time
  imports in other psa modules (`from .views import _scoped_ticket_qs`, ...) are unchanged.
  `psa/tests/test_views_package.py` freezes both lists and checks each object is the one its module defines.
- **`mock.patch('psa.views.<name>')`.** A patch rebinds the package attribute; a function in a submodule reads its
  own module's globals. The package's class (`_ViewsPackage.__setattr__`) passes a rebinding on to every view
  module holding the same object, and the end of the patch restores it the same way, which is what the single
  module did. Every patch target in the repository (searched: `patch('psa.views.`, `patch("psa.views.`,
  `patch.object(psa.views`, `__import__('psa.views'`):

  | Target | Patched in | Used by |
  |---|---|---|
  | `get_request_organization` | `psa/tests/test_dispatch_scope.py`, `test_approvals_scope.py`, `test_sla_forecast.py` (2), `test_service_desk.py` | dispatch, approvals, tickets and other modules |
  | `_check_kb_perm` | `docs/tests_kb_audience.py`, `docs/tests_make_global.py` | kb (and `docs` views via call-time import) |
  | `recompute_for_priority_change` | `psa/tests/test_sla_creation_paths.py` | tickets, ticket_status |
  | `_ticket_page` | `psa/tests/test_ticket_list_page.py` | tickets |
  | `_scoped_ticket_qs` | `psa/tests/test_ticket_reminders.py` | `_common` and most modules |
  | `_org_perm` | `psa/tests/test_offline_sync.py` | `_common`, ticket_actions and others |

  No patch target in a test was changed. Evidence that the mechanism carries them: with the class assignment
  removed, `test_dispatch_scope` (scoped technician), `test_offline_sync` (lost permission), `test_ticket_reminders`
  (out-of-scope reminder) and `docs.tests_kb_audience` (publish rights) fail, as do the new
  `PatchTargetTests`; with it, all pass. The other patches in that list do not change their tests' outcome either
  way (as before the split).
- **Module paths.** Views now report `psa.views.<module>.<name>` as `__module__`. Keys that name a view by module
  path were renamed, nothing else: `audit/tests_audit_first_exports.py` `DOWNLOADS_NOT_EXPORTS` (quote_pdf,
  invoice_pdf → `psa.views.documents`; po_pdf → `psa.views.procurement`; test intent unchanged),
  `core/authz_inventory/registry.py` (`_msp_staff_only` wrapper → `psa.views.procurement:`),
  `docs/security/authz-public-allowlist.json` and `authz-object-review.json` `view` keys (csat_respond,
  secure_reply_submit → customer_responses; ticket_partner_webhook → outsourcing; time_entry_correct →
  time_tracking; workflow_rule_delete, workflow_rule_flow → workflows). The reviewed `check` texts keep their
  original `psa/views.py:<line>` references (they record what was reviewed, when).
- **Authorization inventory** (`scripts/security/authz_inventory.py`, gate `core.tests.security.test_authz_inventory`).
  Regenerated; folded back to `psa.views.<name>` (module paths only, order of string lists ignored) it is identical
  to the inventory at `69be7e26d`: same 3,562 endpoints, classifications, permissions, boundaries and object checks.
  One detector rule was needed for that: the detector follows the helpers a view calls by resolving names in the
  view's globals, and in the single module helpers imported inside a function (`user_has_perm`) were also module
  globals. Without help, 35 endpoints lost record/customer facts and one record-id URL
  (`catalog_change_decide`) lost its detected object check. `core.authz_inventory.registry.SPLIT_MODULES =
  {'psa.views'}` makes code in a split module's submodules resolve through the package namespace as well
  (`detector._resolution_namespace`; other modules unchanged, `AuthorizationInventoryResolutionTests`).
- **Feature inventory.** 111 entries named `psa/views.py` as implementation evidence; they now name
  `psa/views/__init__.py` (the package that holds every view); 153.13's evidence names `psa/views/tickets.py`.
- **Untouched references.** Prose and comments elsewhere that say `psa.views.<name>` stay true (the names are
  still there). Historical documents (`docs/optimization/baseline-metrics.json`, BASELINE.md, ROADMAP history) keep
  their `psa/views.py` figures.

## Commits

1. `psa.views` becomes a package; `_common.py` extracted (rename of `psa/views.py` to `psa/views/__init__.py`).
2. Ticket work modules (tickets, ticket_actions, ticket_status, workspace, time_tracking, dispatch, kb, approvals,
   canned_replies, email_ingestion, outsourcing, customer_responses) and the inventory resolution rule.
3. The remaining modules; `__init__.py` holds only the namespace; the commit-2 modules' import lists reordered
   (first use); roadmap, inventory and this document.

Each commit was tested with the labels below. Verbatim check (`ast` comparison, independent of the splitter): all
302 non-import top-level statements of the old module appear exactly once in the new modules with an identical
AST (relative import levels compared one shallower); every non-blank old line outside the docstring and the
import statements appears in the new modules. `ruff check --select F401,F841,F811,F601,F632,PLE2502,DTZ003,B006`
(the CI gates, ruff 0.17.7) passes on `psa/views/`.

## Tests

Labels: `psa accounts core.tests.test_page_budgets core.tests.security.test_authz_inventory
core.tests.test_dev_status core.tests.test_roadmap_dashboard docs.tests_kb_audience docs.tests_make_global
audit.tests_audit_first_exports service_intelligence` (fast runner, file test DB, 8 workers).

| State | Result |
|---|---|
| Before (`69be7e26d`) | 3,394 tests, OK |
| Commit 1 | 3,399 tests, OK (+5 `test_views_package`) |
| Commit 2 | 3,401 tests, OK (+2 inventory resolution) |
| Commit 3 | 3,417 tests, OK (labels plus `core.tests.test_feature_status`, 16 tests) |

## Quality ratchet

`python3 scripts/quality/quality_ratchet.py` (153.5), measured before (base) and after (commit 3):

| Figure | Before (base) | After |
|---|---:|---:|
| modules_over_2000_lines | 15 | 14 |
| duplication_percent / python | 2.63 / 2.03 | 2.63 / 2.03 |
| structural_groups | 73 | 73 |
| complexity_max / average | 183 / 5.27 | 183 / 5.27 |
| complexity_over_10 / over_20 | 2,671 / 711 | 2,671 / 711 |
| functions_over_150_lines | 64 | 64 |
| import_cycles / modules_in_import_cycles | 1 / 3 | 1 / 3 |

Result PASS; the improvement in modules over 2,000 lines is recorded as the new baseline in the branch's last
commit (`--record`).
