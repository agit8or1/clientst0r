# README and product presentation standard

A short, reusable standard for the GitHub landing pages of Clientst0r and the related products (Rem0te, Office
Unbound, OPNMGR, Depl0y, St0r, M0nitor, Agit8or Connect, OSS Scanner). Clientst0r's [README](../../README.md) is the
reference implementation. Apply the standard in each product's own repository; nothing here is loaded at runtime.

The goal is a page that reads as engineer-maintained and credible. Someone arriving for the first time should know
within one screen what the product is, who it is for, and whether it is mature enough to try.

---

## 1. Branding

- Use the product's own wordmark as an SVG, in a light and a dark variant, served from the repository
  (`docs/images/github/<product>-wordmark.svg`, `…-wordmark-dark.svg`). Never hotlink brand assets from another
  repository or a CDN.
- Use the colours from the shared design system ([SHARED_DESIGN_SYSTEM.md](SHARED_DESIGN_SYSTEM.md),
  [design-tokens.json](design-tokens.json)). Navigation `#14243A`, primary `#2563EB` and accent `#0D9488` are the
  family colours. Generated graphics (status SVGs, social previews) take these values; they do not invent new ones.
- Do not use AI-generated artwork, stock illustrations, mascots or decorative gradients. Product imagery is real
  screenshots and the product's own artwork (for Clientst0r, the hardware catalog SVGs).

## 2. Hero layout

The first screen, in this order, centred:

1. Wordmark in a `<picture>` with a `prefers-color-scheme: dark` source, about 420 px wide.
2. A one-line tagline in bold. It states what the product is, not a slogan.
3. One or two sentences of description: category, deployment model, audience.
4. A short positioning line (for example *Self-hosted · MIT licensed · Unlimited technicians and customers*). Every
   item must be verifiable from the code or the license.
5. Badges (see §4).
6. A navigation line of 6 to 9 links separated by ` · ` (Installation, Features, Screenshots, Walkthrough,
   Comparison, Documentation, Roadmap, Releases). Every link must resolve.
7. The generated development-status graphic, linked to the roadmap (§9).
8. One full-width screenshot of the product's main screen in its default theme, linked to the gallery, with a
   one-line caption in `<sub>`.

## 3. Heading hierarchy

- One `#` (only if the wordmark is not used as the title). Sections are `##`, feature details `###`.
- Headings are sentence case and plain text: no emojis, no decorative icons, no trailing punctuation.
- Heading text is stable, because other pages link to its anchors. When renaming a heading, search for links to the
  old anchor.
- Put a short lead paragraph (one to three sentences) under each `##` before any list or table.

## 4. Badges

- At most four or five, on one line: license, latest release, the main CI or security scanning workflow, and the
  container build if there is one.
- Only badges that reflect something real and current. No vanity badges (stars, "made with", visitor counters).
- Use `img.shields.io` for license and release, and the workflow's own `badge.svg` for CI.

## 5. Screenshots

- Real captures of the running application with **synthetic demo data only**. No real customers, people, hostnames,
  credentials or tokens. Capture from a scripted demo instance (Clientst0r: `scripts/demo/`,
  `scripts/screenshot_manifest.json`) so any image can be regenerated.
- One capture size: a 1440 px wide viewport at device scale 2, cropped to the content, with no browser chrome.
  Phone views use a 390 × 844 viewport. Optimise to an indexed PNG; keep most images under 400 KB.
- Use **two-column tables** (`<table>` with `width="50%"` cells) for pairs of related screens, and **full width**
  for the one or two screens that carry a section (a populated rack, the main dashboard).
- Include both the dark and the light theme across the page, and say which theme each image is in.
- No fake UI, no mock-ups, no annotation clutter on README images. Numbered callouts belong in the guides.
- Every image has useful `alt` text that describes what is on screen, not "screenshot".

## 6. Captions

- Bold label, then one plain sentence on why the screen matters to the reader:
  `<b>Trace the cable</b><br>Switch port to desk, through the patch panel and wall jack.`
- Mention the theme only in the gallery, not in every README caption.
- If what is shown is a fixture rather than live output (for example AI output), the caption and the alt text say
  so.

## 7. Feature spotlights

- A section per differentiator, not a list of every feature. Lead with what the reader gains, then a compact list of
  capabilities, then screenshots, then a link to the full guide.
- Mark optional or AI features explicitly (`OPTIONAL AI`) and say what works without them.
- Label status honestly: available, partial (with the limitation), in development, planned. Never describe planned
  work as available.
- Long capability lists go in `<details>` blocks so the page stays scannable.

## 8. Walkthroughs and video

- GitHub does not play repository or release videos inline. Use a **poster image linked to the video** (an MP4
  release asset), and at most one short animated GIF on the page.
- Keep feature demonstrations to 15–45 seconds of a realistic workflow, with on-screen captions and no narration or
  music. Publish a transcript and WebVTT captions for the full walkthrough.
- Store large media as release assets, never in the repository. Keep the release asset links of older versions
  working.

## 9. Completion tracking

- Keep the generated development-status graphic near the top and the detailed per-area table further down. Both are
  generated from the roadmap and the feature inventory (Clientst0r: `scripts/roadmap_dashboard.py`). Never edit
  generated figures by hand, and never remove the `<!-- generated:… -->` markers.
- Development completion, testing and validation, and production readiness are three separate figures. Never
  combine them into one number.
- Link the method ([DEVELOPMENT_STATUS.md](../DEVELOPMENT_STATUS.md)) next to the figures.

## 10. Documentation navigation

- A table of guides (name, one-line description) near the end of the README, plus links to the full feature list,
  the comparison page, the roadmap, the changelog and the security policy.
- Installation instructions stay complete in the README's Installation section, including security warnings
  (default credentials, key backup, TLS). Link the full guide; do not shorten in a way that makes a deployment
  insecure.

## 11. Light and dark mode

- Use `<picture>` with `prefers-color-scheme` sources for logos and diagrams that need two variants.
- Generated SVGs must read on both `#ffffff` and `#0d1117` backgrounds: either an opaque background of their own,
  or colours that pass WCAG AA contrast on both.
- Do not put text in images where Markdown would do.

## 12. Mobile presentation

- Check the rendered page at 390 px wide. Tables of screenshots must collapse to legible images. Avoid tables with
  more than four text columns in the README; move wide comparisons to a separate page.
- No horizontal page scrolling except inside code blocks.

## 13. Honest feature-status reporting

- Every claim can be traced to code, a test, or the feature inventory. If it cannot, cut it.
- Say what the product is not (for Clientst0r: not an RMM, not a SIEM, not an accounting package).
- Comparisons with named products go only on the comparison page and in a short README section. They cite official
  sources with a review date, use the labels Native / Integration / Partial / Planned / Not offered / Not verified,
  and say where the other product is stronger.
- No "zero cost" claims. Licensing examples are labelled illustrative and list what they exclude.
- Do not imply certification, compliance or freedom from vulnerabilities.

## 14. Checklist before merging a README change

- [ ] Every image and relative link resolves (Clientst0r: `python3 scripts/docs_check.py`,
      `core.tests.test_doc_integrity`).
- [ ] Generated blocks regenerate cleanly (`python3 scripts/roadmap_dashboard.py --check`).
- [ ] Rendered with GitHub's renderer in light and dark mode, at desktop and 390 px width, with no overflow.
- [ ] No secrets, real customer data or real people in any image or video.
- [ ] No planned feature described as available; limitations still disclosed.
- [ ] Social preview (1280 × 640 PNG) still current.
