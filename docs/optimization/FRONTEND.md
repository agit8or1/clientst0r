# Front end: help pages, shared templates and static assets (Phase 153, W7)

Roadmap items 153.60, 153.61 and 153.62, measured against v3.17.911 (`2f7c6f931`, branch `dev/opt-base`) on
2026-12-17. Branch `dev/opt-frontend`. Nothing here changes what a page shows, its headings, ids, alt text,
aria labels, links, CSRF tokens, autoescaping or CSP; each change is proven by a rendering comparison and, for the
pages listed below, by screenshots in the light and dark theme.

## Method

- **Template output.** Characterization tests render the pages before the change and record a snapshot of the
  normalised HTML: the HTML is parsed into a token stream (tags with attributes in source order, end tags, text with
  whitespace runs collapsed, comments), whitespace-only text between tags dropped, and hashed with SHA-256; the
  headings, ids, aria-labels, alt text, SVG titles and links are stored next to the hash in readable form. The
  snapshot was committed before the refactoring commit, and the same test must pass after it.
  - Help pages: `core/tests/test_help_characterization.py` renders the `<main>` region of all 14 help URLs
    (index, 12 sections, search) through the full stack; snapshot `core/tests/help_pages_snapshot.json`.
  - Template pairs: `core/tests/test_template_pairs.py` renders 23 cases (both pages of every consolidated pair,
    with representative context: empty and populated lists, form errors, escaping-sensitive values such as
    `Managed <Gold>` and `Acme "Co"`) through a test engine whose `base.html` is a stub printing every block and
    whose `{% url %}` prints its name and arguments (`core/tests/_template_stub_tags.py`); includes, filters,
    custom tags, forms, CSRF token and autoescaping run as in production. Snapshot `core/tests/template_pairs_snapshot.json`.
- **Bytes per page.** A disposable demo instance (`scripts/demo/demo_settings.py`, a copy of a demo SQLite
  database, never a deployment) served the base commit and this branch side by side. Headless Chromium opened
  each page in a fresh browser context (no cache) at 1440 x 900 as an MSP superuser, once in Default Blue (light)
  and once in Professional Dark; the figure is the sum of `decodedBodySize` of every `/static/` resource in the
  page's Resource Timing entries (uncompressed bytes; the deployment adds gzip/brotli through WhiteNoise). The same
  run recorded console errors, computed styles of probe selectors (Select2, DataTables, help SVGs, headings, cards)
  and a full-page screenshot; screenshots were compared pixel by pixel.
- **Screenshots** (36 before, 36 after, 18 pages x 2 themes) are kept outside the repository at
  `/tmp/claude-1000/s/842570631635/scratchpad/shots/opt/` (`before-<page>-<theme>.png`, `after-<page>-<theme>.png`).
  Every page except the dashboard differs in at most 0.008 % of pixels, all of it the animated status dot in the
  top bar and a hover state in the ticket list; the dashboard differs in its asynchronously loaded widgets
  (0.7-0.9 %), identical after a 10-second wait (one "Loading" placeholder and no console error on both).

## Register

| ID | Component | File | Description | Severity | Impact | Solution | Status | Before | After | Test evidence | Commit | Limitations |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| FE-1 | Help pages | `core/help_views.py` | 11 help sections as Python strings of HTML with 17 inline SVG illustrations; the 26-line top bar repeated in all 17, the collapsed sidebar rail (16 lines) in 16; a link filled in with `str.replace` | Medium | Maintainability: markup edited inside Python, no template tooling, every illustration change copied 17 times | Content in `templates/core/help/content/<section>.html`; the top bar in `core/help/_svg_topbar.html`, the frame with the rail (height and active icon as parameters) in `core/help/_svg_app_frame.html`; the section views share one `SECTIONS` table and `_render_section`; the link uses `{% url %}` | Done | `help_views.py` 2,977 lines, 241,218 bytes | `help_views.py` 529 lines, 27,359 bytes + 13 templates 1,787 lines, 161,039 bytes (total -661 lines, -52,820 bytes) | `core/tests/test_help_characterization.py::HelpPagesCharacterizationTests` (all 14 pages identical), `core/tests/test_help_svgs.py::HelpSvgTests`, `core/tests/test_help_monitoring.py`, `core/tests/test_vault_help_accuracy.py` | `a7865a6bf`, `b31b47cf1` | The SVGs stay inline (they inherit the page's fonts and are checked for accessibility in the page); the figure wrapper and caption, 3 lines each, are not shared |
| FE-2 | Profitability by contract / by project | `templates/reports/psa_profitability_by_*.html` | Two 167-line pages identical except name, icon, intro, first column and empty message | Low | Maintainability | `reports/_psa_profitability_base.html` with blocks for the differences | Done | 334 lines, 17,064 bytes | 189 lines, 9,973 bytes | `core/tests/test_template_pairs.py::TemplatePairsCharacterizationTests` (4 cases), `reports/tests_profitability.py` | `650cc737c` | — |
| FE-3 | Quick Add PC / Server | `templates/assets/quick_*_form.html` | Same 10 form fields and layout, different wording, icons, button colour and tips | Low | Maintainability | `assets/_quick_asset_form_base.html` with blocks for wording, submit button, tips and info card | Done | 354 lines, 16,606 bytes | 232 lines, 11,656 bytes | `TemplatePairsCharacterizationTests` (4 cases, with and without form errors) | `23fa57c7a` | — |
| FE-4 | Asset and rack image attachments | `templates/assets/asset_detail.html`, `templates/monitoring/rack_detail.html` | Images tab, upload and viewer modals and the upload/view/delete script copied (script byte for byte) | Medium | A fix in one copy (e.g. the upload error path) would miss the other | `files/_image_gallery.html` (images), `files/_image_modals.html` (entity type, id, label), `files/_image_attachments_js.html` | Done | 2,768 lines, 144,891 bytes | 2,624 lines, 137,676 bytes | `TemplatePairsCharacterizationTests` (4 cases, with images and empty), `assets/tests_images.py`, `monitoring/tests.py` | `3f10a690f` | The rest of the two pages is different UI (see FE-11) |
| FE-5 | Process forms | `templates/processes/process_form.html`, `global_process_form.html` | Identical 73-line stage add/remove script | Low | Script fixes duplicated | `processes/_stage_formset_js.html` | Done | 555 lines, 22,495 bytes | 487 lines, 20,338 bytes | `TemplatePairsCharacterizationTests` (2 cases), `processes/tests.py` | `b8f83c49e` | Markup kept per page: organisation pick, tags and diagram fields and stage entity links exist only on the organisation form |
| FE-6 | Purchase order / requisition forms | `templates/psa/po_form.html`, `requisition_form.html` | Same 60-line line items table; ids prefixed `po-` / `pr-`; purchase orders add a shipping row | Low | Maintainability | `psa/_purchase_line_items.html` (prefix, show_shipping) | Done | 523 lines, 30,168 bytes | 473 lines, 25,328 bytes | `TemplatePairsCharacterizationTests` (4 cases, new and with lines), `psa/tests/test_procurement_73.py`, `test_procurement_itil.py` | `4f1c58f93` | The page scripts stay separate: the purchase order recomputes shipping and auto-fills the vendor |
| FE-7 | Location page / location form WAN table | `templates/locations/location_detail.html`, `location_form.html` | Same WAN connections table; the page adds the Primary badge and a View button | Low | Maintainability; the form evaluated `location.wan_connections.all` twice | `locations/_wan_table.html` (wans, show_details) | Done | 1,182 lines, 65,078 bytes | 1,115 lines, 59,339 bytes | `TemplatePairsCharacterizationTests` (5 cases), `locations/tests.py` | `ee950ad0b` | — |
| FE-8 | Invoice / quote forms | `templates/psa/invoice_form.html`, `quote_form.html` | Still near-duplicate (ratio 0.75) | — | — | Skipped: almost every invoice field carries `{% if locked %} disabled{% endif %}` and the quote has owning-organisation, contract terms and standards checks; one template would need a condition on nearly every line | Not changed | 447 lines | — | — | — | Revisit if the locked state moves to a form widget attribute |
| FE-9 | Vehicle inventory / shop inventory forms | `templates/vehicles/inventory_item_form.html`, `shop_inventory_form.html` | Ratio 0.88, 216 lines | — | — | Skipped: different field sets and order (reorder quantity, location in shop vs in vehicle), different breadcrumbs, QR and cancel URLs; blocks would outnumber the shared lines | Not changed | 216 lines | — | — | — | — |
| FE-10 | Network closet / rack pages | `templates/monitoring/network_closet_detail.html`, `rack_detail.html` | Scan pair (ratio 0.29): shared fragments of the device-edit and asset-info scripts | — | — | Skipped: the copies have diverged (element ids, `RackElevation.esc` vs `_e`, reload vs in-place refresh after delete); sharing means parameterising the script, a behaviour change to test in a browser, not a template move | Not changed | 3,044 lines | — | — | — | Candidate for a static JS module with its own browser test |
| FE-11 | Asset page / rack page (rest) | as FE-4 | Scan pair (ratio 0.17) | — | — | Only the image attachments were the same UI (FE-4); the rest is different | Partly shared | — | — | — | — | — |
| FE-12 | Document form / global KB form | `templates/docs/document_form.html`, `global_kb_form.html` | Scan pair (ratio 0.34): editor script fragments | — | — | Skipped: the editor scripts differ (file upload, Quill 2 content loading, debug logging only in the document form); the shared lines are fragments interleaved with page-specific code | Not changed | 1,216 lines | — | — | — | See finding F-2 |
| FE-13 | Location page / location form (rest) | as FE-7 | Scan pair (ratio 0.29) | — | — | Only the WAN table was the same UI (FE-7) | Partly shared | — | — | — | — | — |
| FE-14 | DataTables loaded on every page | `templates/base.html` | DataTables stylesheet and two scripts (101,742 bytes uncompressed, 90 KB of it script to parse and run) on every page; 16 list pages build a DataTable | Medium | Every other page downloads it once and parses it on every navigation | `vendor_css` / `vendor_js` blocks in `base.html` at the exact positions of the old tags; the 16 pages fill them with `includes/_datatables_css.html` / `_datatables_js.html`. Every rule in the DataTables stylesheet is scoped to its own classes (checked), so pages without a DataTable look the same | Done | 1,637,469 bytes (quick-add, profitability, location pages) | 1,535,727 bytes (-101,742, -6.2 %); dashboard 1,923,382 -> 1,821,640; DataTables page (vault) 1,637,469 -> 1,637,469 | `core/tests/test_static_assets.py::StaticLoadingTests`, `::StaticLoadingRenderTests`; browser check: 9 DataTables pages build their table before and after, no console error | `f447e77a4` | A new page that builds a DataTable must fill the two blocks (the test fails otherwise) |
| FE-15 | Select2 loaded twice | `templates/docs/document_form.html`, `global_kb_form.html` | Select2 stylesheet, theme and script loaded by the page on top of `base.html` (base initialises Select2 on every tags field) | Low | Script parsed and run twice; same URLs, so no extra transfer | Page copies removed | 3 extra tags on 2 pages | none | `StaticLoadingTests.test_no_page_loads_a_file_twice`; computed styles of `.select2-selection` identical before and after in both themes | `f447e77a4` | — |
| FE-16 | Duplicate vendored libraries | `static/vendor/` | Searched for the same library vendored twice (identical files by MD5 across `static/`, version folders) | — | — | None found; one version of each library | No change needed | — | — | `core/tests/test_vendored_libraries.py` | — | — |
| FE-17 | Unused CSS and JS | `static/css`, `static/js`, `hardware/static` | Every first-party stylesheet and script checked for a reference (path) from templates, Python, JS, CSS or the web manifest, tests excluded | — | — | None unused; a test now keeps it so | No change needed | — | — | `StaticLoadingTests.test_every_first_party_stylesheet_and_script_is_referenced` | `f447e77a4` | Static images: `images/logo.svg` (1,559 bytes) has no reference outside `core/tests/test_brand_name.py`; kept as the brand asset that test guards; never transferred by a page |
| FE-18 | Image sizes | `static/`, `docs/screenshots/`, `docs/images/` | Static images are all under 10 KB (PWA icons, SVGs). The guide screenshots (634 PNG, 165.8 MB) were re-encoded losslessly with Pillow (`optimize=True`, pixel data compared equal) | — | — | No change: the lossless saving is 1.1 MB (0.67 %), 7 files over 5 %; replacing binaries would add ~8 MB to the history for it. No zopfli/oxipng in the toolchain and no new tooling allowed | Not changed | 165,813,114 bytes | 164,707,300 bytes possible | — | — | Lossy formats (palette PNG, WebP) would change pixels and are out of scope |
| FE-19 | Same stylesheet linked twice | `templates/threat_exposure/overview/_body.html`, `_summary.html` | `css/threat_exposure.css` linked by both partials on the overview page | Low | None measurable: one URL, fetched once | Kept: `_summary.html` is also rendered alone (portal, summary tag) and needs its link | Accepted | — | — | `ALLOWED_REPEATS` in `core/tests/test_static_assets.py` | — | — |

## Findings outside these items (not changed here)

- **F-1 Global process create fails.** `processes/views.py` `global_process_create` calls `ProcessForm(is_global=True)`
  (GET and POST), but `ProcessForm.__init__` accepts no `is_global` argument: the page raises `TypeError` (HTTP 500)
  for every superuser. Found while writing the characterization context for `global_process_form.html`; the
  template itself renders with `ProcessForm()`. Needs a fix and a view test in the processes app.
- **F-2 Document body logged to the browser console.** `templates/docs/document_form.html` logs the first 200
  characters of the document body and its length with `console.log` while the editor loads. The data is the
  signed-in user's own, but debug logging of content should go.

## Tests run

`~/.cache/test-pydeps/fasttest` (SQLite, parallel), on the final branch state: `core.tests.test_static_assets
core.tests.test_template_pairs core.tests.test_help_characterization core.tests.test_help_svgs
core.tests.test_help_monitoring core.tests.test_vault_help_accuracy core.tests.test_inline_styles core.tests.test_csp
core.tests.test_template_blocks core.tests.test_templates_compile core.tests.test_design_tokens core.tests.test_no_cdn
core.tests.test_vendored_libraries core.tests.test_web_hardening_117 core.tests.test_nav_reachability
core.tests.test_page_header assets.tests assets.tests_images docs.tests processes.tests locations.tests
monitoring.tests reports.tests_profitability psa.tests.test_procurement_73 psa.tests.test_procurement_itil
psa.tests.test_form_friction`: 620 tests, OK. Not run: the full suite, MariaDB.
