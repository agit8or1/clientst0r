# Inline styles and the Content Security Policy

Roadmap 117.74. Scripts allow no inline code (`script-src 'self' 'nonce-…'`, `script-src-attr 'none'`). Since
v3.17.NEXT `<style>` elements need the per-request nonce (`style-src-elem 'self' 'nonce-…'`); style attributes are
still allowed (`style-src-attr 'unsafe-inline'`, for the reasons below), and `style-src 'self' 'unsafe-inline'`
remains as the fallback for browsers without CSP Level 3. What is
left in the templates and in `static/js` is listed by `python3 scripts/security/inline_styles.py` (`--attrs` for
the `style=""` attributes per file). `core/tests/test_inline_styles.py` holds ceilings, so the numbers can only go
down.

## Done

- v3.17.903: the CSS of 72 `<style>` blocks moved to `static/css/pages/<template>.css`, linked with `{% static %}` at
  the same place, so the cascade order is unchanged. A test checks every file there is linked and every link has
  its file.
- v3.17.906: all 961 `style=""` attributes in the templates and the 6 in `static/js` are gone, and 20 more `<style>`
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
- v3.17.NEXT (2026-12-20): `<style>` elements need the nonce. The policy is split:
  `style-src-elem 'self' 'nonce-…'` (no injected `<style>` element applies: the CSS-selector exfiltration risk),
  `style-src-attr 'unsafe-inline'` (style attributes, see below) and `style-src 'self' 'unsafe-inline'` as the
  fallback for browsers without CSP Level 3 (no nonce there, which would switch `'unsafe-inline'` off for them).
  Every template `<style>` (the 13 below) carries `nonce="{{ csp_nonce }}"`; the maintenance page, rendered without
  a request context, gets the request's nonce from `core.maintenance`. The build-status pages in
  `core/views/mobile.py` carry the nonce on their 9 `<style>` blocks and their 28 style attributes became classes
  defined in those blocks (the hidden "current task" row uses `hidden`). Django admin (`/admin/`) and the REST
  framework's browsable API keep `'unsafe-inline'` in `style-src-elem` (their own templates have `<style>` without a
  nonce; `core.csp_middleware.INLINE_STYLE_PATHS`), a documented exception. `core/tests/test_inline_styles.py`
  fails on a template `<style>` without the nonce, on a style attribute or a block without the nonce in the build
  pages, and checks the header (`StyleElementPolicyTests`).

  Not checked in a browser: the header and the markup are checked by tests; no enforced-policy browser sweep of
  every page was run. The vendored scripts were searched for code that creates `<style>` elements (none: jQuery
  only names the tag in a parser pattern), as in 2026-12-15.

## Inline `<style>` blocks kept, with the nonce (13, 2026-12-20)

| Template | Why it is inline |
|---|---|
| `templates/maintenance.html`, `templates/firewall_blocked.html`, `templates/axes/lockout.html`, `templates/core/offline.html` | shown when the app or the address is blocked, or offline from the service worker cache: must render without loading anything else |
| `templates/portal/_look_style.html`, `templates/portal/auth/_base.html` (2) | template code: the portal's accent and sign-in background colours |
| `templates/contracts/{approve,preview,sign/page}.html` | template code: the contract document CSS (`doc_css`) |
| `templates/vehicles/inventory_print_qr.html`, `templates/vehicles/inventory_qr_print_all.html`, `compliance/templates/compliance/evidence_pack.html` | printable / saved documents that must keep their styles when saved or printed |

## Style attributes: `style-src-attr 'unsafe-inline'` stays (documented exception)

- Django admin and the REST framework browsable-API templates (their own attributes), `locations/admin.py`
  (6 style attributes) and `core/debug_version_view.py` (1).
- Rich text: the document sanitizer keeps `style` with an allow-list of properties (width, height, max-width,
  aspect-ratio; issue #127), so stored documents can carry those style attributes. Turning them into `data-ui-*`
  attributes would lose the widths in the HTML export and in the mobile app, which render without
  `static/js/csp-events.js`; not done.
- Vendored libraries that build markup: none found that writes a `style` attribute (2026-12-15 search), but no
  enforced-policy browser sweep has confirmed it for every page.

Removing `'unsafe-inline'` from `style-src-attr` needs that sweep and a decision on the rich-text widths. A
style attribute can only restyle the element it is on (no selectors), and `img-src` limits `url()` to this server
and the map tiles.
