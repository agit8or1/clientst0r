# Inline styles and the Content Security Policy

Roadmap 117.74. Scripts allow no inline code (`script-src 'self' 'nonce-…'`, `script-src-attr 'none'`). Styles
still allow `'unsafe-inline'` in `style-src`, because some pages still have inline styles (listed below). What is
left in the templates and in `static/js` is listed by `python3 scripts/security/inline_styles.py` (`--attrs` for
the `style=""` attributes per file). `core/tests/test_inline_styles.py` holds ceilings, so the numbers can only go
down.

## Done

- v3.17.903: the CSS of 72 `<style>` blocks moved to `static/css/pages/<template>.css`, linked with `{% static %}` at
  the same place, so the cascade order is unchanged. A test checks every file there is linked and every link has
  its file.
- v3.17.NEXT: all 961 `style=""` attributes in the templates and the 6 in `static/js` are gone, and 20 more `<style>`
  blocks moved (33 → 13):
  - Fixed values became classes. `static/css/utilities.css` (linked from every shell template) has one class per
    property and value, `u-<property>-<value>` (e.g. `u-maxw-1100px`, `u-ws-pre-wrap`), generated from the
    attributes they replaced. They use `!important`, because an inline style beats every stylesheet rule;
    `display` stays normal so scripts can still show and hide elements. Where Bootstrap has the same utility it is
    used instead (`w-auto`, `overflow-auto`, `object-fit-cover`, `text-nowrap`, …).
  - Colours use tokens: Bootstrap and design-token variables (`bg-body-tertiary`, `text-bg-success`,
    `var(--cs-color-status-warning-text)`, `var(--bs-orange)`, …). The dark panels on the rack, closet and vehicle
    pages use `bg-dark` and the Bootstrap grey scale (`--bs-gray-300` … `--bs-gray-700`) instead of hard-coded slate
    colours, so they look slightly more neutral than before.
  - `display:none` became `class="js-hidden"` (or `data-ui-hidden` inside `{% if %}`; `js-hidden-important` /
    `data-ui-hidden="important"` for `display:none !important`). `static/js/csp-events.js` turns it back into
    `element.style.display = 'none'` as the element is parsed or inserted, so scripts that show the element with
    `style.display = ''` or test `style.display === 'none'` behave as before.
  - Values that come from data use `data-ui-*` attributes that `csp-events.js` validates and applies through the
    CSSOM (`element.style`, which the policy does not restrict): `data-ui-width`, `-height`, `-min-width`,
    `-max-width`, `-left`, `-top`, `-margin-left`, `-padding-left` (lengths and `calc()`), `data-ui-flex`,
    `data-ui-bg`, `-color`, `-border-color` (hex, `rgb()`, `hsl()`, `var(--…)` or a colour word),
    `data-ui-vars="--name: value"` (custom properties), `data-ui-url-var` + `data-ui-url` and `data-ui-bg-image`
    (same-origin paths only). A value that does not match is ignored, so data cannot add other CSS (`url()` to
    another host, extra declarations). A value a script has already set on the element is kept. Elements with an
    `id` whose width or height scripts change (progress bars, the closet board) use these attributes too, so the
    scripts keep working.
  - Tag badges use `Tag.badge_bg` / `Tag.badge_fg` (`core.models.badge_colours_for`).
  - Moved `<style>` blocks: `base.html` (now `static/css/pages/base.css`, linked in the head after the page CSS),
    the sign-in pages (`two_factor/_base_focus.html`, `two_factor/core/login.html`), the CSAT pages, the public
    status page, the public schedule wallboard, the wallboard displays (`reports/display/*`) and the `<style>`
    inside the ten vehicle SVG diagrams (`static/css/pages/vehicles___diagram.css`, linked by the pages that include
    them).

Not checked in a browser: the converted pages were checked by template compilation, the unit tests and a class
check (every `u-*` class used is defined, every `data-ui-*` attribute used is handled), not by a browser sweep.

## Left: 13 `<style>` blocks (2026-12-15)

| Template | Why it is still inline |
|---|---|
| `templates/maintenance.html`, `templates/firewall_blocked.html`, `templates/axes/lockout.html`, `templates/core/offline.html` | shown when the app or the address is blocked, or offline from the service worker cache: must render without loading anything else |
| `templates/portal/_look_style.html`, `templates/portal/auth/_base.html` (2) | template code: the portal's accent and sign-in background colours |
| `templates/contracts/{approve,preview,sign/page}.html` | template code: the contract document CSS (`doc_css`) |
| `templates/vehicles/inventory_print_qr.html`, `templates/vehicles/inventory_qr_print_all.html`, `compliance/templates/compliance/evidence_pack.html` | printable / saved documents that must keep their styles when saved or printed |

## Left outside the templates

- `core/views.py`: the Android / iOS build status pages are HTML written in the view (9 `<style>` blocks, 28 style
  attributes); they should become templates with a page stylesheet.
- `locations/admin.py` (6 style attributes) and the Django admin and REST framework browsable-API templates (their
  own `<style>` elements and attributes); `core/debug_version_view.py` (1).
- Rich text: the document sanitizer keeps `style` with an allow-list of properties (width, height, max-width,
  aspect-ratio; issue #127), so stored documents can carry style attributes.

## The next step for the policy

The style attributes in user content and the Django admin mean `style-src-attr` needs `'unsafe-inline'` for now.
The `<style>` elements can be closed first: give the 13 template blocks and the build-status pages
`nonce="{{ csp_nonce }}"` (or move them), then split the policy into `style-src-elem 'self' 'nonce-…'` (no injected
`<style>` elements: the CSS-selector exfiltration risk) and `style-src-attr 'unsafe-inline'`. The Django admin and
browsable-API `<style>` elements would need the same before that, and an enforced-policy browser sweep should
confirm that no vendored library inserts `<style>` elements at run time (none of the vendored scripts creates one
or sets a `style` attribute as of 2026-12-15; DataTables and Select2 only read it).
