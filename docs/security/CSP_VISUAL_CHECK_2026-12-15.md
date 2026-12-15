# Visual check of the inline-style removal (117.74), 2026-12-15

The 117.74 work moved every template `style=""` attribute (961) and the six in `static/js` to classes in
`static/css/utilities.css`, token colours, `.js-hidden` and validated `data-ui-*` attributes applied by
`static/js/csp-events.js` (commits `1fb7c5754`, `1677a5246`, `e39f59724`, about 350 templates). This is the
browser comparison of the pages before and after that change.

## Method

- **Before:** `main` at v3.17.905 (`92b75e484`), a detached worktree. **After:** `dev/wave-e` at `21a50c0a6`
  (the coming v3.17.906), branch `dev/f3-screens`.
- Two copies of the same isolated demo database (`scripts/demo/setup_demo.py` data, from an earlier full build),
  each migrated by its own checkout, each served by `manage.py runserver --settings=demo_settings` from its own
  worktree on a separate localhost port. No production database, settings or server was used.
- Captured with the project's own `scripts/capture_screenshots.py` (same file in both checkouts): headless
  Chromium 1208, 1440 px wide, device scale 1, the theme switched through the application's own toggle
  (Default Blue for light, Professional Dark for dark), animations off, cropped at the end of the content
  (at most 4000 px), PNG without quantisation.
- Identical seeding on both copies for the public pages: one contract signing link and one quote signing link
  (fixed invented tokens), and for the wizard pages one in-progress assessment for Harbor Point Credit Union.
- Pixel diff with Pillow: per-channel absolute difference, a pixel counts as changed when its greyscale
  difference is above 24 (of 255). Reported as changed pixels and the share of the image, with the bounding box.
  Every page with a non-zero result was inspected side by side.

## Pages compared

64 pages in both themes plus 8 in the light theme only (portal and public pages, which have no theme toggle, and
the two wizard pages), 122 image pairs. Settings → Snyk and Settings → Directory were also captured after
switching their enable toggles on, which shows the sections hidden with `data-ui-hidden` / `.js-hidden`; the
contract signing page also with **Draw** selected (signature pad).

| Page (route) | Light: changed px (%) | Dark: changed px (%) |
|---|---|---|
| Rack, Assets & Network (`/monitoring/racks/6/`) | 0 | 0 |
| Rack list (`/monitoring/racks/`) | 0 | 0 |
| Rack elevation, hardware (`/hardware/racks/7/`) | 0 | 0 |
| Network closet (`/monitoring/closets/3/`) | 0 | 0 |
| Vehicle detail with damage diagram (`/vehicles/vehicles/1/`) | 0 | 0 |
| Report damage form with van diagram (`/vehicles/vehicles/1/damage/create/`) | 0 | 0 |
| Vehicles dashboard (`/vehicles/`) | 0 | 0 |
| Wallboard (`/reports/wallboards/1/`) | 0 | 0 |
| Wallboard editor (`/reports/wallboards/1/edit/`) | 0 | 0 |
| Settings → Snyk (`/core/settings/snyk/`) | 0 | 0 |
| Settings → Snyk, scanning switched on | 0 | 0 |
| Snyk scan history (`/core/settings/snyk/scans/`) | 0 | 0 |
| Settings → Directory (`/core/settings/directory/`) | 0 | 0 |
| Settings → Directory, LDAP and Azure AD switched on | 1 546 (0.03) | 1 470 (0.028) |
| Compliance overview, progress bars (`/compliance/organizations/4/`) | 0 | 0 |
| Compliance checklist (`/compliance/organizations/4/pci-dss-v4/`) | 0 | 0 |
| Readiness, progress bars (`/readiness/customer/2/`) | 0 | 0 |
| Licensing, customer (`/licensing/customer/5/`) | 0 | 0 |
| Tags, tag badges (`/core/tags/`) | 4 (0.0) | 0 |
| Interface components, progress bars (`/core/ui/components/`) | 0 | 0 |
| Dashboard (`/core/dashboard/`) | 167 (0.012) | 81 (0.006) |
| Global dashboard (`/core/global-dashboard/`) | 0 | 178 (0.012) |
| Ticket list (`/psa/`) | 0 | 0 |
| Ticket detail (`/psa/t/PSA-2026-000001/`) | 56 (0.001) | 30 (0.001) |
| Ticket detail with RMM panel (`/psa/t/PSA-2026-000036/`) | 0 | 0 |
| Dispatch board (`/psa/dispatch/`) | 0 | 0 |
| Asset list (`/assets/`) | 0 | 0 |
| Asset detail (`/assets/9/`) | 0 | 0 |
| Asset detail with artwork (`/assets/23/`) | 0 | 0 |
| Asset ports (`/assets/9/ports/`) | 0 | 0 |
| Asset form (`/assets/9/edit/`) | 0 | 0 |
| Patch panels (`/monitoring/patch-panels/`) | 0 | 0 |
| Vault list (`/vault/`) | 0 | 0 |
| Vault entry (`/vault/8/`) | 0 | 0 |
| Vault entry form (`/vault/8/edit/`) | 0 | 0 |
| Documents (`/docs/`) | 0 | 0 |
| Document (`/docs/northwind-network-overview/`) | 0 | 0 |
| Document editor (`/docs/northwind-network-overview/edit/`) | 0 | 0 |
| Knowledge base article (`/docs/runbook-warehouse-scanner-onboarding/`) | 0 | 0 |
| Customer overview (`/accounts/organizations/2/`) | 0 | **6 250 (0.14)** |
| Customer tickets tab (`/accounts/organizations/2/?tab=tickets`) | 0 | 0 |
| Reports (`/reports/`) | 0 | 0 |
| Business overview (`/reports/business-overview/`) | 0 | 0 |
| Client health report (`/reports/psa/client-health/`) | 0 | 0 |
| CRM sales funnel (`/reports/crm/sales-funnel/`) | 0 | 0 |
| Contract (`/contracts/1/`) | 0 | 0 |
| Contract form, PSA (`/psa/contracts/new/`) | 0 | 0 |
| Settings centre (`/core/settings/`) | 0 | 0 |
| Settings → Security (`/core/settings/security/`) | 0 | 0 |
| Settings → Scheduler (`/core/settings/scheduler/`) | 0 | 0 |
| Settings → Updates (`/core/settings/updates/`) | 4 762 (0.253) | 4 754 (0.252) |
| System status (`/core/settings/system-status/`) | 1 041 (0.018) | 1 995 (0.035) |
| Security dashboard (`/core/security/`) | 251 (0.009) | 355 (0.013) |
| Security alerts (`/security/alerts/`) | 0 | 0 |
| Threat overview (`/security/threat-overview/`) | 0 | 0 |
| Threat & Exposure customer overview (`/threat-exposure/2/overview/`) | 0 | 0 |
| Threat & Exposure dashboard (`/threat-exposure/dashboard/`) | 0 | 0 |
| Portal home (`/portal/`) | 0 | — |
| Portal ticket (`/portal/t/PSA-2026-000017/`) | 0 | — |
| Portal approvals (`/portal/approvals/`) | 0 | — |
| Public contract signing page (`/sign/t/…/`) | 0 | — |
| Public contract signing page, Draw (signature pad) | 0 | — |
| Public quote signing page, signature pad (`/portal/quote/…/sign/`) | 0 | — |
| Assessment wizard, top 1200 px (`/threat-exposure/4/wizard/`) | 0 | — |
| Assessment wizard section (`/threat-exposure/4/wizard/s/identity/`) | 0 | — |

Not compared: `/reports/wallboards/2/` and `/assets/contacts/1/` returned 404 on both instances (not in this demo
data); the scheduling public wallboard and the vehicle receipt/inventory forms were not captured.

## Findings

**One regression, fixed on `dev/f3-screens`:**

- **Customer overview → Support Difficulty (dark theme): the unrated bars nearly disappeared.** The empty bars of
  the rating control changed from `#dee2e6` to `var(--bs-border-color)`, which is 1.4:1 against the dark card, so
  in the dark theme the clickable control was barely visible (6 250 changed pixels, all in that card). The hover and
  reset script also still used `#dee2e6`, so the bars changed colour after the first hover. Fix: the template and
  `_ratings_js.html` both use `var(--cs-color-border-strong)` (3.7:1 on the light and the dark surface, WCAG 2.2
  non-text contrast). In the light theme this makes the unrated bars darker grey than before (`#dee2e6` was 1.3:1
  on white). Test: `core/tests/test_contrast_fixes.py::SupportRatingBarTests`. Recaptured after the fix: the bars
  are visible in both themes.

**Differences that are not regressions:**

- **Security dashboard, scan history:** the High, Medium and Low counts are now shown in the status token colours
  (amber, amber text, info blue). Before, the inline colours were overridden by a theme rule and the counts showed
  grey or brown. Readable in both themes; in the dark theme High and Medium share the same amber.
- **Settings → Updates:** the build line names the checkout (`HEAD @ 92b75e4` against `dev/f3-screens @ 21a50c0,
  modified`). **Directory with Azure AD on:** the redirect URI contains the demo port. **System status, dashboards,
  ticket detail:** live figures (CPU and memory, database size, process id, a running timer). **Tags (light):**
  4 anti-aliasing pixels.

**Checked and unchanged:** rack and closet pages (positions, artwork, legends), vehicle and damage diagrams, the
wallboard, the Snyk and Directory sections hidden by `data-ui-hidden` / `.js-hidden` (hidden on load, shown by
their switches), progress bars set through `data-ui-width` (compliance, readiness, component showcase, wizard),
tag badges, both signature pads and the contract signing header colour.

**Seen during the check, not caused by 117.74 (identical before and after):**

- The assessment wizard section table (`/threat-exposure/<id>/wizard/s/<section>/`) is wider than its column at
  1440 px: the answer selects are cut to one or two letters and *Comments and evidence* runs under the section list.
- Under parallel captures the demo's SQLite database sometimes reported `database is locked` on the ticket
  presence endpoint (HTTP 500 on both instances); a demo-load artefact.

## Scope of this check

This is a rendering comparison of the listed pages with `style-src` still allowing `'unsafe-inline'` in both
builds. It shows the conversion renders the same; it is not a check with an enforced policy without
`'unsafe-inline'`, and pages not listed above were not looked at.
