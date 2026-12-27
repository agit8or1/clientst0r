# Project conventions for AI assistants

This file is loaded automatically by AI assistants (Claude Code etc.) when working in this repo. Conventions below are **mandatory** unless the user explicitly overrides them in the conversation.

## Engineering, security and code quality standards (permanent)

`docs/standards/ENGINEERING_STANDARDS.md` (adopted 2026-12-16) applies to every change by every agent and developer:
secure development review, CVE and dependency management, code construction, performance, automated checks (a scanner
that fails to run is never reported as passing), ExploitHound correlation (never claim a scan without its report),
regression tests for every security fix, exceptions with justification, evidence, scope, review date and owner, and the
end-of-task report (what changed, security implications, vulnerabilities, dependencies, tests run with results, new
warnings or debt, performance, limitations). Its appendix maps each section to the controls in this repository; where
it and this file differ, the stricter rule applies.

The Security & Code Quality program (adopted 2026-12-17, appendix of the same document) is part of that standard:
engineering requirements for every change, the Clientst0r-specific requirements (customer isolation, vault, billing
integrity, migrations, dashboard performance, integration credentials, role-based access, API compatibility),
release quality targets ([`docs/RELEASE_CHECKLIST.md`](docs/RELEASE_CHECKLIST.md)), coverage and duplication targets
enforced as a ratchet from measured baselines ([`docs/QUALITY_BASELINE.md`](docs/QUALITY_BASELINE.md)), testing
practice ([`docs/TESTING.md`](docs/TESTING.md)), report states (PASS, FAIL, WARNING, NOT RUN, NOT APPLICABLE,
UNAVAILABLE — a skipped or incomplete scan is never PASS), and the public "Security & Code Quality" statement in the
README and on the About page, which names only verified practices. ExploitHound is not configured: never claim it.

## Roadmap discipline

**Every release that adds, extends, or completes a feature MUST update `docs/ROADMAP.md` in the same commit.**

**Every development task that changes functionality MUST reconcile the roadmap in the same commit:** update the
matching phase record / sub-bullet (or add a planned item), then run `python3 scripts/roadmap_dashboard.py` — the one
command that regenerates the ROADMAP.md tables and the development status graphic and data (`docs/dev-status.svg`,
`docs/dev-status.json`, shown at the top of the README, on `/core/roadmap/` and under `dev_status` in
`/core/roadmap.json`). Never mark a phase complete because code was committed; status comes only from the records.
CI (`.github/workflows/dev-status.yml`) and `core.tests.test_dev_status` fail when the generated files are stale or a
record is invalid. Every phase needs an area (`area=` in the record, required for workstreams A, G and I).

### Roadmap reconciliation before every push (permanent)

These apply to every development session and every change — features, bug fixes, security fixes, documentation
and releases. **No task is complete until the roadmap and development statistics are reconciled and the applicable
CI checks pass.**

1. Before every GitHub push, reconcile all changes against `docs/ROADMAP.md` (the authoritative roadmap).
2. Add newly identified features, deficiencies and outstanding work to the roadmap as planned items.
3. Update existing items whenever their implementation or verification status changes (shipped, partial, verify).
4. Run `python3 scripts/roadmap_dashboard.py` before committing; it regenerates every statistic, progress bar,
   badge and generated roadmap table (`docs/ROADMAP.md` tables and Progress block, the README Development status
   block, `docs/dev-status.svg`, `docs/dev-status.json`) from the roadmap and `docs/feature-inventory.json`.
5. Commit the generated files in the same commit as the change they describe.
6. Never inflate completion: a phase is complete only when its header and record say so and no current feature in
   it is unfinished; implementation and verification are recorded separately (see "Progress methodology" below):
   untested but working code is implemented and awaits testing; unverified work is never marked tested or ready.
7. Never delete to move the percentage: phases, sub-items and `docs/ROADMAP_HISTORY.md` entries change status or
   move to the history file, never vanish. Withdrawn items are marked `*(dropped — reason)*`, withdrawn phases
   `state=deferred`.

Enforcement (do not bypass, never `git push --no-verify` for a change):
- Pre-push hook (`scripts/git-hooks/pre-push-roadmap.sh`, installed by `scripts/git-hooks/install-pre-push.sh`)
  runs `roadmap_dashboard.py --ref <pushed commit> --compare <remote's commit or origin/main>` and blocks the push.
- `.github/workflows/dev-status.yml` recalculates everything independently on every push of every branch and fails
  when generated files are stale, a record is invalid, or reconciliation against the push's base fails; failures
  appear as error annotations and in the job summary. `core.tests.test_dev_status` covers the rules.
- Agents other than Claude Code follow the same rules from `AGENTS.md`.

## Progress methodology (permanent)

Progress is measured per feature for the current release scope, with three indicators that are never combined
(full method: `docs/DEVELOPMENT_STATUS.md`):

- **Development completion** — implementation credit: complete 100%, substantial 75%, partial 50%, early 25%, not
  started 0%. Complete means it works as described, even untested or with minor bugs; missing testing, QA or
  acceptance never makes a feature incomplete. Stubs, placeholders, mock implementations and models without a
  caller are not implemented (early at most).
- **Testing & validation** — features with evidence: existing test classes (`path::Class`, checked by the generator)
  or a recorded manual verification (date, by, note). Never mark anything tested or validated without evidence.
- **Production readiness** — complete, tested and without a known gap (`readiness_gap` otherwise).
- Only `scope: current` counts; future (optional, aspirational, long-term, conditional) and withdrawn features are
  excluded with a reason. Count each feature once; a gap tracked by another item is counted there.
- The single source of truth is `docs/feature-inventory.json`, one entry per roadmap feature (ids `N.M`, or
  `<!-- f:N.M -->` markers from `scripts/feature_extract.py`). Every change that alters a feature's implementation,
  tests or readiness updates its entry from the code, with evidence, in the same commit as its roadmap annotation.
  The annotation and the inventory must agree; a phase recorded complete may not hold unfinished features.
- Classify from the code (models, views, APIs, migrations, integrations, tests), not from commit messages or
  roadmap prose; when they disagree, correct the roadmap annotation with a dated audit note.

Why: the roadmap is the single source of truth for shipped + in-progress + planned features. It's published in **four** surfaces (in-app HTML at `/core/roadmap/`, About-page card, GitHub, and a polling-friendly JSON feed at `/core/roadmap.json`). If it gets stale, all four surfaces lie.

How (manual sub-bullets):
- Annotate the matching sub-bullet with the version: `*(shipped v3.17.NNN)*` or `*(partial — X shipped v3.17.NNN; Y deferred)*`.
- For new feature requests not on the roadmap yet, ADD them as planned items (not implemented) before / alongside building them.
- The phase record is the only place a status is written: the `## Phase N — …` header plus the `<!-- phase: … -->` line under it (workstream, stage, state, view, deps, next, blocker). The dashboard tables, NOW/NEXT/LATER, blockers and per-phase status lines are generated — run `python3 scripts/roadmap_dashboard.py` after editing; `core.tests.test_roadmap_dashboard` fails when the page is out of date. See "How to update this roadmap" at the end of `docs/ROADMAP.md`.
- When a whole phase completes, move its details verbatim to `docs/ROADMAP_HISTORY.md` and leave the link; never delete history.
- Keep `<a id="phase-N"></a>` above every phase header (GitHub and the in-app page slug headings differently).
- Bump `config/version.py`, write a `CHANGELOG.md` entry, and update `docs/ROADMAP.md` — all in one commit.

How (phase-header status — required for the JSON feed):
- The JSON endpoint at `/core/roadmap.json` parses each `## Phase N — Title ...` header to compute status. Use **one of these** parseable status markers on the header line so the feed updates automatically:
  - `[planned]` — default (or no marker)
  - `[in progress]`
  - `[shipped — v3.17.NNN]` — preferred form for completed phases that mark the version
  - `[complete]` — preferred when the entire phase + all sub-phases are done
  - `**— shipped**` or `**— complete**` (legacy inline form, still parseable)
  - Use exactly these forms (no extra words inside the brackets): the in-app page badges only `[in progress]` verbatim. Partial, Blocked, Deferred and Needs-verification go in the record line as `state=`.
- When a phase **completes**, ALWAYS update the header marker. Otherwise the JSON feed shows it as planned and the website's polling won't reflect reality.
- Sub-phase items (under a phase) carry their own `*(shipped vN.N.N)*` annotations on the bullet — those are visible in the rendered HTML but don't appear in the JSON feed (which is per-phase, not per-bullet).

How (downstream consumers):
- External dashboards / status pages can poll `GET /core/roadmap.json`. Cached server-side; light to call. Response shape: `{generated_at, current_version, phase_count, shipped_count, phases: [{number, title, size, status, version}, ...]}`. Status enum: `planned` / `in_progress` / `shipped` / `complete`.
- Additive fields: `dev_status` (`overall`, `areas`, `categories`, `method`, `reference_version`, `features` — the three feature indicators overall and per area — the same numbers as `docs/dev-status.json`) and per-phase `category`, `areas`, `activity`. Static copies: `docs/dev-status.json` and `docs/dev-status.svg` (no timestamps; regenerated, never hand-edited).

## Release pattern

Every release commit ships:
1. The actual feature change
2. `config/version.py` bumped (string + patch int both)
3. `CHANGELOG.md` entry at the top with `## [N.N.N] - YYYY-MM-DD`
4. `docs/ROADMAP.md` updated if the release touches a roadmap item
5. `git push origin HEAD:main` from the worktree (not `/home/administrator/`)

The post-commit hook auto-creates the version tag locally; the pre-push hook pushes unpushed tags.

Security labelling: the in-app update badge turns into a red "Security Update" only for a release whose notes have a `### Critical security` heading or whose title starts with "Critical security". Use that only for fixes an administrator should install right away (exploitable without special access, data exposure, authentication bypass). Routine hardening and review fixes go under `### Fixed` or `### Changed`, and release titles describe the change without the word "security" where it would read as an alert.

## Wording for documentation

- **No competitor name-dropping** in roadmap or marketing prose. Don't position the project as "X parity" or "matches Y's wedge". Describe what the product does on its own merits.
- Integration listings (e.g. "We integrate with ConnectWise Manage, Autotask, etc.") ARE factual feature statements — keep those as-is.
- AI-assisted features must be explicitly tagged **OPTIONAL AI** in the roadmap and gated by `psa_ai_enabled`.
- Don't position planned items as fully implemented. Use "planned", "in progress", "extends X (shipped vN.N.N)" markers.

## Standalone operation and optional integration (permanent)

Clientst0r is a complete, independently deployable application. Running it with no RMM, with Rem0te, with another
supported RMM, with several providers, or next to unrelated software are all first-class configurations.

- Never require Rem0te, another MSPZero app, Agit8or Connect, a central server or a shared identity provider for any
  local feature, for install, setup, sign-in, upgrade, backup or restore. Clientst0r keeps its own installer, database,
  local authentication and break-glass recovery, users, customers, roles, settings, API, AI configuration, notifications,
  reports, backups, updates and documentation.
- Don't restrict standalone features to push adoption of Rem0te, and don't degrade other RMM integrations in its favour.
- Standalone UI: no application switcher when no peer is configured, no peer-only widgets, nav sections or empty space,
  no nags, upsells or broken controls. Optional integrations stay discoverable in Administration → Integrations.
- Paired UI shows only capabilities both installed versions support.
- Fault isolation: outbound calls have bounded timeouts, limited retries with backoff, and stay off the page-render path;
  a down, slow, revoked or incompatible peer never blocks local pages; external data shows its last successful sync
  time and is never shown as current or healthy when stale.
- Removing or disabling an integration never deletes local customer data, tickets, documents, billing or audit records.
- Cross-app security: never share cookies or sessions between apps, never trust a peer's customer ID, role or user
  without verification, no arbitrary redirect URLs, no secrets in URLs. Protocol changes go through the integration
  coordination document; never edit the Rem0te repository from here.
- Clientst0r never executes privileged actions in an RMM directly (nor does AI): it requests and records; the RMM
  authorizes and executes.

Details and the test matrix: `docs/ux/STANDALONE_REQUIREMENTS.md`, `docs/ux/CROSS_APP_UX_CONTRACT.md`.

## Shared design system

- The design specification (`docs/ux/SHARED_DESIGN_SYSTEM.md`, `docs/ux/design-tokens.json`, semver) is a
  development-time spec, not a runtime dependency: every app bundles its own CSS, fonts and icons; no CDNs and no assets
  loaded from another app.
- Use semantic tokens instead of hard-coded colours and sizes in new or changed templates; text and UI colour pairs must
  meet WCAG 2.2 AA (`scripts/ux/check_design_tokens.py`, `core/tests/test_design_tokens.py`).
- Changing a token is a spec version change: bump the version in `design-tokens.json` and note it in
  `docs/ux/REM0TE_HANDOFF.md`.
- Never remove an approval, confirmation, step-up or server-side check to save a click.

## Dev workflow

- All edits go through `/home/administrator/.dev-worktree/` on the `dev-work` branch.
- Don't restart gunicorn — the user clicks Apply.
- Don't run destructive git commands (force-push, reset --hard) without explicit user approval.

## Testing

- New models / views / API endpoints need a test in the matching app's `tests.py`.
- Run `manage.py test <app>` before committing — fail fast.
- View tests use `@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)` to dodge the 2FA + HTTPS-redirect middleware.

## Security reports: daily check (permanent)

Incoming security reports (private GitHub advisories and security-related issues) are checked **every day**, with
`python3 scripts/security/report_inbox.py`. It is read-only and lists reports waiting for an answer.

1. At the start of a session, run the check (or read its stored result when it is less than 26 hours old) and tell the
   owner about anything marked `ANSWER` or `UPDATE` before other work. `CHECK FAILED` means unknown, never "nothing
   waiting".
2. First answer within 48 hours, a status update at least every 7 days (`SECURITY.md`).
3. Check every claim against the code, not the changelog. The answer says whether it is valid, the version and date of
   the fix, and what is still open. An open problem gets a fix with a regression test.
4. Details stay in the private advisory: no unpublished advisory ids or attack details in issues, commits, code,
   roadmap or changelog.
5. Posting an answer, publishing an advisory and requesting a CVE need the owner's go-ahead.

## Security assurance

Follow [MSZ-SDS v1.0](SECURITY-ASSURANCE.md) alongside existing project engineering requirements. Do not weaken security gates or accept findings without documented scope, compensating controls and expiry. Treat AI-generated changes as untrusted until reviewed and tested. Record commit-specific evidence and disclose limitations; never claim independent certification or binary provenance from a source-only scan.
