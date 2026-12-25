# Implementation tracker — competitive production readiness

Work items from the 2026-12-20 gap analysis ([COMPETITIVE_FEATURE_MATRIX.md](COMPETITIVE_FEATURE_MATRIX.md),
internal). `docs/ROADMAP.md` stays the source of truth for status: each item names its roadmap id, and nothing here
is "done" until its roadmap bullet and `docs/feature-inventory.json` entry say so with evidence.

Status values: **planned** (roadmap item, not started), **future scope** (roadmap item excluded from the current
scope — re-scoping is an owner decision), **in progress on branch** (another agent is finishing it now; do not
touch), **blocked** (needs something not available here — named), **verify** (built; needs a live, device or
browser run), **new** (added to the roadmap on 2026-12-20).

Owner areas follow the roadmap's areas: psa, ticketing, billing, crm, documentation, security, integrations,
reporting, usability.

## In progress on other branches (2026-12-20)

Recorded only; this analysis did not change their entries. They are being finished on the `dev/fin-*` branches (`.wt-fin-*` worktrees).

| Roadmap ids | Topic | Status |
|---|---|---|
| 151.* | Vault hardening and host-proof encryption | in progress on branch |
| 117.4, 117.49 | Record scope and authorization inventory review | in progress on branch |
| 117.74, 117.113–117.116 | CSP inline styles; sanitizer, Quill, scanner overrides, pip-audit | in progress on branch |
| 117.130, 117.136–117.139, 117.147 | Warnings, handler complexity, naive datetimes, typing, Entra form_post, failed-migration cleanup | in progress on branch |
| 117.157, 117.158 | ShellCheck and Hadolint debt | in progress on branch |
| 117.15, 117.56 | Deployment / release-artifact security, signed images | in progress on branch |
| 152.* | Dashboard redesign (dev/fin-services also adds 152.80–152.84) | in progress on branch |
| 113.30, 153.13, 153.31, 153.71 | Search at scale, query review, financial characterization, large modules | in progress on branch |
| 51.128, 51.158 | Lint backlog, fast MariaDB fresh install | in progress on branch |
| 119.* | Threat intelligence | in progress on branch |
| 63.26 | Syncro RMM provider | in progress on branch |
| 51.113 | Rem0te revision-3 routes from the ticket panel | in progress on branch |
| 96.13, 96.14 | Setup wizard items | in progress on branch |

## Work items

| Id | Phase | Work item | Owner area | Depends on | Status | Roadmap |
|---|---|---|---|---|---|---|
| CP-1.1 | 1 | Bring the last SLA-calendar feature to ready | psa | — | verify | 93.* |
| CP-1.2 | 1 | Dispatcher run of the dispatch console on a live-sized database | psa | — | verify | 114.1 |
| CP-1.3 | 1 | Workflow canvas: drag, keyboard moves, phone layout in a real browser | ticketing | — | verify | 14.1 |
| CP-2.1 | 2 | Usage billing from verified RMM, endpoint, backup and MDM counts: snapshots, reconciliation, recurring charge generation | billing | CP-10.1 (live counts), 106 | future scope | 92.1–92.7 |
| CP-2.2 | 2 | Accounting read-back and retry against real QuickBooks Online and Xero companies | billing | sandbox accounts | blocked (vendor accounts) | 102.13, 102.15, 71.11 |
| CP-3.1 | 3 | Prospect assessments and service estimator | crm | — | future scope | 97.*, 98.* |
| CP-3.2 | 3 | Quote builder with price book, packages, optional items, revisions, margin guardrails; deposits and change orders | crm, billing | 68 (shipped) | future scope | 103.*, 104.* |
| CP-3.3 | 3 | Reviewed legal wording for signed documents | crm | external legal review | blocked (external) | 65.10 |
| CP-4.1 | 4 | Rem0te revision-3 routes into the cross-peer suite; fixes P4/P5 and computer summary P10 | integrations | Rem0te 0.158+ | in progress on branch | 51.113 (63.11, 63.13, 63.15 counted there) |
| CP-4.2 | 4 | Newer Rem0te monitor kinds as contract kinds | integrations | Rem0te contract revision | blocked (peer) | 63.16 |
| CP-4.3 | 4 | More remediable catalog actions from a ticket (disk clean-up, reboot, update install) | integrations | Rem0te R8 | blocked (peer) | INTEGRATION_COORDINATION §13 |
| CP-4.4 | 4 | Fix the scheduled cross-peer `main` leg: s12 approval enrolment refused (approval signer RP ID changed on Rem0te `main`) | integrations | — (Rem0te documents it: WEBAUTHN_RP_ID = APPROVAL_RP_ID, `rpIdProblem` in its approval signer) | harness fix 2026-12-21 on dev/w1-crosspeer-main: the test Rem0te creates passkeys for the signer's RP ID (`scripts/e2e/cross_peer/run.py`, `remediation_chain.SIGNER_RP_ID`); CI result recorded on merge | 117.17 |
| CP-5.1 | 5 | Ranked full-text search, document attachments and share links, per-asset field history | documentation | 113.30 | future scope | 107.* |
| CP-6.1 | 6 | Vault rotation, password health, host-proof sharing | security | — | in progress on branch | 151.19, 151.20 |
| CP-6.2 | 6 | Remaining record-scope and authorization review items | security | owner decisions INV B-4/B-5 | in progress on branch | 117.4, 117.49 |
| CP-6.3 | 6 | Entra ID sign-in with `response_mode=form_post`; live run against Entra | security | Entra tenant | in progress on branch | 117.139 |
| CP-6.4 | 6 | Mobile token lifetime from `.env` with a default expiry | security | — | built on rel/915 (W1-A): 90-day default, 7-day grace for older tokens | **8.22** |
| CP-7.1 | 7 | Customer IT roadmap and budget (initiatives, multi-year budget from lifecycle, standards and risk findings) | documentation, reporting | 116.6, 118 (shipped) | built on rel/915 (W2-A), extends the 116.19/116.20 roadmap items; browser check pending | **116.43** |
| CP-7.2 | 7 | Customer-facing technology alignment assessments | documentation | 97.1 | future scope | 97.1–97.7 |
| CP-7.3 | 7 | Customer review (QBR) reports and security posture scorecard | reporting | 110.1 | future scope | 89.1, 89.2 |
| CP-8.1 | 8 | Live check of OPTIONAL AI features against Anthropic, OpenAI and a real Ollama host | integrations | provider keys, Ollama host | blocked (accounts) | 153.50, 117.94, 116.30 |
| CP-8.2 | 8 | AI guardrails and operations analyst | security | 85 | future scope | 90.* |
| CP-9.1 | 9 | Co-managed IT access for customer IT staff | security, psa | 64, 151.4 | built on rel/915 (W2-B): tickets, assets, documentation; per-customer switch off by default; status/priority changes and browser check pending | **77.10** |
| CP-9.2 | 9 | Customer command center: unified dashboard, self-service, multi-location | psa | 72, 73, 74 | future scope | 77.1–77.3 |
| CP-10.1 | 10 | Sandbox or live runs for every vendor integration (RMM, PSA mirrors, accounting, payments, tax, distributors, warranty, backup, MDM, M365) — see the register in PRODUCTION_READINESS.md | integrations | vendor accounts | blocked (vendor accounts) | 63.20, 63.27–63.32, 71.11, 72.1, 72.2, 72.5, 73.2, 73.5, 74.2, 106.1, 51.59 |
| CP-10.2 | 10 | Microsoft 365 administration and Google Workspace inventory | integrations | 106 | future scope | 109.1–109.4 |
| CP-10.3 | 10 | Security vendor connectors (EDR, identity, firewall) replacing the Defender reference stub | security | vendor documentation and credentials | future scope / blocked | 84.*, 119.24, 119.25 |
| CP-10.4 | 10 | Reconcile the Collabora live-harness note (2026-11-13) with the inventory "never verified" entries | documentation | — | new (tracker only) | 62.3, 62.9, 62.15 |
| CP-10.5 | 10 | Integration validation register in the product | integrations | — | built on rel/915 (W2-D): register empty until runs are recorded | **59.14** |
| CP-11.1 | 11 | PSA migration sources: ConnectWise PSA, Autotask, HaloPSA, Syncro; Atera, SuperOps; generic JSON | integrations | 95.1 (shipped), a real export or sandbox per source | 95.11 built on rel/915; 95.10 built from vendor docs, sandbox run pending (W2-C) | 95.3, **95.10**, **95.11** |
| CP-11.2 | 11 | Run the IT Glue, Hudu and ITFlow importers on real exports | integrations | real exports | blocked (data) | 95.2, 61 |
| CP-11.3 | 11 | Imported invoice history and whole-export runs | billing | owner decision (95.8) | future scope | 95.8, 95.9 |
| CP-12.1 | 12 | Scale acceptance at 60/1,200, 250/5,000, 500/10,000 across the main pages on SQLite and MariaDB | usability | `scripts/bench/` | partial on rel/915 (W2-E): all tiers measured on SQLite and MariaDB, query budgets enforced; findings 153.151–153.153 | **153.150** |
| CP-12.2 | 12 | High-availability reference architecture with a recorded failover test | usability | MariaDB path (51.158) | new, planned | **59.12** |
| CP-12.3 | 12 | Timed restore drill at 500/10,000 | usability | CP-12.1 dataset | new, planned | **59.13** |
| CP-12.4 | 12 | Record the coverage ratchet baseline (run 50827398169 on v3.17.914: 84.01%, replacing the earlier proposal of 83.71% from run 50617779543) | usability | owner approved 2026-12-21 | done on dev/w1-coverage-baseline (mode enforce) | 117.154, 117.155 |
| CP-13.1 | 13 | One calculation layer; report pages and a definitions page on the same metric definitions | reporting | 110.4 (shipped) | future scope | 110.1–110.3, 110.7, 110.8 |
| CP-13.2 | 13 | Dashboard visual acceptance against the owner's mockup | usability | mockup image | blocked (owner) | 152.16 |
| CP-13.3 | 13 | Wallboard presentation mode, preset boards, board editor | reporting | 82 | future scope | 83.1–83.7 |

## Owner decisions needed

1. **Scope.** Bring the future-scope phases the program needs (77, 83, 84, 89, 90, 92, 97, 103, 104, 107, 109, 110)
   into the current scope? Development completion would drop from 96.8% to about 87.8% and readiness from 74.9% to
   about 67.4% ([PRODUCTION_READINESS.md](PRODUCTION_READINESS.md#program-scope)).
2. **Vendor accounts.** Which sandbox or partner accounts to obtain first (CP-10.1); without them no integration can
   be marked ready.
3. Pending from earlier: dashboard mockup (152.16), signed preview builds (117.56), INV B-4/B-5 (117.49), OpenPGP
   dependency (119.7), Identity deployment (80.4), imported invoice history (95.8), required status checks for the
   cross-peer legs (117.17), coverage baseline (CP-12.4).
4. Wording: the roadmap now names Atera and SuperOps as import sources in 95.10, in the same way 95.3 already lists
   import sources; confirm this counts as an integration listing.

## Prioritized implementation plan

Waves are groups of independent work packages that parallel agents can run without editing the same files. Each
package lists the file areas it owns; a package must not edit another package's area in the same wave. Every
package updates only its own roadmap bullets and inventory entries and runs `python3 scripts/roadmap_dashboard.py`
(the generated files are the one shared area — rebase before pushing).

### Wave 0 — finish what is in flight (now)

The `dev/fin-*` branches above. No new package may touch `vault/`, `audit/`, `core/dashboard_widgets.py`,
`core/navigation.py`, `threat_exposure/`, `integrations/rem0te/`, `psa/models.py` splits or `scripts/ci/` until
they merge.

### Wave 1 — small, independent fixes (after wave 0 merges)

| Package | Items | File areas |
|---|---|---|
| W1-A Mobile token lifetime | 8.22 (CP-6.4) | `config/settings.py` (one setting), `.env.example`, `api_mobile/`, `core/security_features.py`, `docs/CLIENT_DATA_PROTECTION.md` |
| W1-B Cross-peer `main` leg | CP-4.4 | `scripts/e2e/cross_peer/` only (after Rem0te documents the RP ID) |
| W1-C Collabora evidence reconcile | CP-10.4 | `docs/feature-inventory.json` entries 62.* only, after a harness run (`office/` live harness) |
| W1-D Coverage baseline | CP-12.4 | `scripts/ci/coverage-baseline.json`, `docs/QUALITY_BASELINE.md` (owner review) |

### Wave 2 — new product capabilities (parallel, disjoint apps)

| Package | Items | File areas |
|---|---|---|
| W2-A Customer IT roadmap and budget | 116.43 (CP-7.1) | `customer360/` (new models, views, templates under `templates/customer360/`), report section in `reports/` only through a new module |
| W2-B Co-managed IT access | 77.10 (CP-9.1) | `portal/` (new views and templates), `accounts/` role definitions, `tech_access/` — no `vault/` edits (uses the existing policy API) |
| W2-C Import sources | 95.10, 95.11 (CP-11.1) | `imports/migration/` new source modules, `imports/services/` JSON importer, `imports/tests_*` |
| W2-D Integration validation register | 59.14 (CP-10.5) | `integrations/` new model and admin page, `templates/integrations/` |
| W2-E Scale acceptance | 153.150 (CP-12.1) | `scripts/bench/`, `core/tests/test_page_budgets.py` additions, `docs/optimization/` |

### Wave 3 — operations and validation (needs wave 2 datasets or external resources)

| Package | Items | File areas |
|---|---|---|
| W3-A HA reference architecture | 59.12 (CP-12.2) | `docs/UPGRADE_AND_RECOVERY.md`, `deploy/`, `docker/` compose profiles; scheduler single-runner lock in `scheduling/` if missing |
| W3-B Timed restore at scale | 59.13 (CP-12.3) | `scripts/bench/`, `core/management/commands/` restore tooling (read-only use), `docs/BACKUP_AND_RESTORE.md` |
| W3-C Vendor sandbox runs | CP-10.1, CP-2.2, CP-8.1 | one package per vendor family, each limited to its provider module and inventory entries; runs only with owner-provided accounts |

### Wave 4 — future-scope phases, if the owner re-scopes them

In dependency order: 110.1 one calculation layer → 92 usage billing → 103/104 quotes, deposits, change orders →
77 command center → 89 reviews → 83 wallboards → 107 search and attachments → 109 Microsoft 365 → 84/85/87/90
security operations. Each is a roadmap phase of its own; split into packages by app when the wave starts.

## Feature completion program (2026-12-24)

Owner assignment of 2026-12-24: 19 objectives, five critical first. Started from v3.17.925 (`c90962f23`). The
duplication audit read the code, not the roadmap; its classifications are below, and each line names the roadmap ids
that carry the status. Branches are `dev/*` in `.wt-*` worktrees; nothing reaches `main` without the owner's word.

Classification: **built** (implemented and tested), **untested**, **partial**, **missing**, **blocked** (external
dependency, named), **owner** (needs an owner decision).

### Critical

| # | Objective | Audit result (2026-12-24) | Roadmap | Branch | Status |
|---|---|---|---|---|---|
| 1 | Usage billing and reconciliation | Usage meters had no count history and nothing fed them; reconciliation took expected usage from the invoice itself (circular). Fixed/recurring, proration, stale-count flags, revenue leakage for time: built. | 92.2–92.4, 102.12, 102.13 | `dev/usage-recon` | in progress |
| 2 | Agit8or Connect two-way sync | Company import/export, matching, grants, deep links, diagnostics, idempotent inbox: built. Profile conflict review, device/backup → asset linking, certificate expiry, reconciliation report: partial/missing. Sites, contacts, assets, inventories, full resync: blocked on contract (msp-* proposals, 79.75). | 79.71–79.77 | `dev/connect-sync` | in progress |
| 3 | Rem0te ticket integration | Diagnostics, handoffs, summaries, fix referrals, launch, failure-never-success, dedupe, degradation: built. Warranty/security/session history on the ticket panel: partial. Catalog actions beyond service start and the six monitor kinds: blocked on Rem0te (revision 4 proposal). | 51.113, 63.11–63.16 | `dev/rem0te-ticket` | in progress |
| 4 | Workflow automation | Builder, dry run, run log, rate limits, loop guard, charge approvals: built. Delays, waits, retries, durable steps, versions, per-customer overrides: missing. | 91.2, 91.6–91.8, 14 | `dev/wf-timers` | in progress |
| 5 | Microsoft 365 and Intune | Licences, Conditional Access, Secure Score: built. Structured inventory with history, groups, dormant accounts, MFA registration, service health, provisioning proposals, device actions: missing. Live verification: blocked (needs an authorized test tenant). | 106.4, 106.5, 109.1–109.3 | `dev/m365-admin` | in progress |

### High priority and remaining (audit results; work not started)

| # | Objective | Audit result (2026-12-24) | Roadmap |
|---|---|---|---|
| 6 | Quoting and proposals | Selected-lines-only to contract/invoice and signed-quote lock: built. Packages, options, margin approvals, multi-signer, expiry/reminders: missing (signing reusable from contracts). | 103.2–103.7 |
| 7 | Deposits, schedules, change orders | Milestone/fixed-fee billing, credit memos, refunds: built. Deposits and payment schedules: missing. Change orders exist as contract amendments without billing deltas. | 104.1–104.3 |
| 8 | CRM assessments and estimation | Missing (security assessments and provenance patterns exist to reuse). `opportunity_to_quote` has no test. | 97, 98 |
| 9 | Procurement and vendor billing | POs, partial receipts, back orders, distributor ordering: built. Vendor bills, three-way match, vendor RMA, bill push: missing. TD SYNNEX catalog is a stub. Ingram calls hardcode sandbox paths (bug). | 73.2–73.7 |
| 10 | PSA migration | ITFlow, Atera, SuperOps, JSON with dry run, mapping, resume, rollback, reconciliation, quiet import, idempotency: built. ConnectWise, Autotask, HaloPSA, Syncro sources and whole-MSP migration: missing. | 95.3, 95.8, 95.9 |
| 11 | Telephony | Phone-system documentation only. | 99, 100 (owner go/no-go after 99) |
| 12 | Backup management | Comet, Veeam, PBS, coverage, restore-test separation: built. St0r/UrBackup: blocked (St0r API). Backup/restore requests, recovery points, portal recovery report: missing. | 74.7, 74.11, 74.12 |
| 13 | Security integrations | Normalized events (webhook), dedupe, incidents, playbook approvals: built. Polling connectors are stubs or missing; no isolation request/confirmation model. | 84.4–84.8, 86.2 |
| 14 | Outage correlation | Site-outage grouping, maintenance suppression, recovery: built for RMM alerts. Dependency graph not used for impact; no maintenance preview. | 85.3, 87.2, 88.1, 88.2 |
| 15 | Documentation and assets | Ranked search: built (113.26/113.30; 107.1 inventory is stale). Share links, document attachment UI, asset history/compare/bulk edit: missing. | 107.1–107.4 |
| 16 | Business reviews and portal | Security QBR, budgets, approvals: built. Consolidated review, unified portal dashboard, location permissions: missing. | 77.1, 77.3, 89 |
| 17 | High-security vault on mobile/extension | Server refuses correctly; clients show a generic error. | 151.16 |
| 18 | Offline field evidence | Text queues: partial. Offline photos and attachment queue: missing. | 21, 115.9 |
| 19 | Topology from supplied data | Neighbour and port ingest exists, nothing feeds it; no review, move history or module switch. No native collector (owner decision). | 33, 108 |
