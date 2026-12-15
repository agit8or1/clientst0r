# Inline styles and the Content Security Policy

Roadmap 117.74. Scripts allow no inline code (`script-src 'self' 'nonce-…'`, `script-src-attr 'none'`). Styles
still allow `'unsafe-inline'` in `style-src`, because pages still have inline styles. What is left is listed by
`python3 scripts/security/inline_styles.py` (`--attrs` for the `style=""` attributes per template).
`core/tests/test_inline_styles.py` holds ceilings, so the numbers can only go down.

## Done (v3.17.NEXT)

The CSS of 72 `<style>` blocks (in 70 templates and style partials) moved to `static/css/pages/<template>.css`, linked
with `{% static %}` at the same place, so the cascade order is unchanged. A test checks every file there is linked
and every link has its file.

## Left: 33 `<style>` blocks (2026-12-15)

| Template | Why it is still inline |
|---|---|
| `templates/base.html` | the shell's first-paint and theme rules; the next candidate to move to `ui.css` (needs a browser check of every theme) |
| `templates/maintenance.html`, `templates/firewall_blocked.html`, `templates/axes/lockout.html`, `templates/core/offline.html` | shown when the app or the address is blocked, or offline from the service worker cache: must render without loading anything else |
| `templates/two_factor/_base_focus.html`, `templates/two_factor/core/login.html`, `templates/portal/auth/_base.html` (2) | sign-in pages; `portal/auth/_base.html` uses the portal's colours (template code) |
| `templates/portal/_look_style.html`, `templates/contracts/{approve,preview,sign/page}.html` | template code: the customer's portal or branding colours |
| `templates/psa/csat_respond.html`, `templates/psa/csat_thanks.html`, `templates/statuspage/public.html`, `templates/scheduling/wallboard_public.html`, `templates/reports/display/{base,board,pair}.html` | public or display pages with their own minimal head |
| `templates/vehicles/inventory_print_qr.html`, `templates/vehicles/inventory_qr_print_all.html`, `compliance/templates/compliance/evidence_pack.html` | printable / saved documents that must keep their styles when saved or printed |
| `templates/vehicles/{van,pickup}_diagram*.html` (10) | `<style>` inside inline SVG diagrams |

## Left: 961 `style=""` attributes in 366 templates

Largest: `vehicles/vehicle_detail.html` (56), `core/security_dashboard.html` (28), `monitoring/rack_detail.html` (24),
`core/system_updates.html` and `monitoring/network_closet_detail.html` (22 each). Many set a computed value
(`width: {{ pct }}%`, colours from data); those need a class per value or a CSSOM assignment from a script
(`element.style.width = …` is not restricted by CSP).

## The next step for the policy

Once no page outside the list above needs a `<style>` element, the policy can split: `style-src-elem 'self'
'nonce-…'` (no injected `<style>` elements: the CSS-selector exfiltration risk) with `style-src-attr
'unsafe-inline'` until the attributes are gone. Before that, check that no vendored library inserts `<style>`
elements at run time (enforced-policy browser sweep, as done for 117.74 in v3.17.891).
