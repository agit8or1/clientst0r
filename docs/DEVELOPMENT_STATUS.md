# Development status — how progress is measured

Clientst0r reports three separate progress indicators for the **current release scope**. They are computed by
`python3 scripts/roadmap_dashboard.py` from three files and never typed by hand:

| Source | What it holds |
|---|---|
| [`docs/ROADMAP.md`](ROADMAP.md) | Open phases, their records and feature items with status annotations |
| [`docs/ROADMAP_HISTORY.md`](ROADMAP_HISTORY.md) | Details of completed phases (their feature items) |
| [`docs/feature-inventory.json`](feature-inventory.json) | One entry per feature: implementation, testing, readiness, scope, evidence |

The results appear in the README, in the overview of `docs/ROADMAP.md`, in [`docs/dev-status.svg`](dev-status.svg)
and [`docs/dev-status.json`](dev-status.json), on the in-app roadmap page (`/core/roadmap/`) and in
`/core/roadmap.json` under `dev_status.features`.

## The unit: a feature

A feature is one roadmap item that carries a status annotation (`*(shipped vX.Y.Z)*`, `*(partial — …)*`,
`*(planned)*`, `*(blocked …)*`, `*(dropped — …)*`, …), in either roadmap file. Its id is `N.M`: the bold number at
the start of the item, a `### Sub-phase N.M` heading, or an invisible marker `<!-- f:N.M -->` at the end of the
item's first line (added by `scripts/feature_extract.py` for items written without a number). A phase written
without separate items is one feature `N.0`. Every feature is counted exactly once; an item that appears in both
files counts once (the roadmap entry wins). Notes, sub-bullets and prose without a status annotation are part of the
feature they sit under, not features of their own.

Feature ids are permanent. The reconciliation check fails when an id disappears from both files.

## Three indicators, never combined

**Development completion** — how much of the current scope is built:

| Implementation | Credit | Meaning |
|---|---:|---|
| `complete` | 100% | Works end to end as described. Minor bugs and missing tests do **not** reduce it. |
| `substantial` | 75% | Most of it works; a clearly bounded part is missing. |
| `partial` | 50% | Roughly half works. |
| `early` | 25% | Scaffolding or a first slice only. |
| `not_started` | 0% | Nothing functional. |

Development completion = Σ credit ÷ (current features × 100). Stubs, placeholders, mock implementations, empty
interfaces and settings without behaviour are **not** implementation: a model with no view, command or caller is
`early` at most. A feature is not incomplete merely because testing, QA or acceptance is missing — that is what the
other two indicators measure.

**Testing & validation** — current features with evidence ÷ current features. Evidence is either:

- `automated` — `test_evidence` lists test classes as `path/to/tests.py::ClassName`; the generator checks that each
  file and class exists, or
- `manual` — a recorded `verification` with `date`, `by` and `note` (what was checked, where).

Nothing counts as tested without one of these. The automation never marks a feature tested or validated on its own.

**Production readiness** — current features marked `ready` ÷ current features. `ready` requires complete
implementation, test evidence and no known gap; otherwise `readiness_gap` says what is missing (for example: only
mocked provider calls, never run against a real account, needs an owner decision, a known defect, a target not met).

All three use the same denominator, so each reads as a share of the current scope. The output also lists, per area
and overall, the count at each implementation level and the implemented features still awaiting tests.

## Scope

Only `scope: current` features count. Excluded, each with a `scope_reason`:

- `future` — optional enhancements, aspirational or long-term items, items conditional on something that does not
  exist yet, and items of not-started phases scheduled for later.
- `withdrawn` — dropped, moved to another item, re-scoped away or deferred out of scope.

A gap that another item already tracks is counted there, not twice: for example bundled services (1.6) are complete
as a definition, and billing them is feature 70.4.

## Implementation status and the roadmap must agree

`--check` fails when the inventory and the roadmap annotation disagree for a current feature:

| Roadmap annotation | Allowed implementation |
|---|---|
| `shipped` (every annotation on the item says shipped) | `complete` |
| `partial`, or a mix of shipped and planned | `substantial`, `partial`, `early` |
| `planned` | `not_started` |
| `blocked` | anything but `complete` |
| `dropped`, `moved`, `re-scoped`, `deferred` | scope must be `withdrawn` |

A phase recorded complete (or awaiting verification) may not contain a current feature that is not complete; reopen
it (`[in progress]` with `state=partial`) or finish the work.

When code review finds a misclassification, fix the roadmap annotation with a dated note, e.g.
`*(partial — audit 2026-11-30: model only, no view; shipped v3.17.312 — …)*`, and record the evidence in the
inventory. Never delete an item to move a percentage.

## Inventory entry

```json
"21.7": {
  "phase": "21",
  "title": "Technician signatures (canvas signature pad on completion)",
  "scope": "current",
  "implementation": "early",
  "implementation_evidence": ["psa/models.py"],
  "implementation_note": "TicketSignature model only; no views, templates or signature pad.",
  "testing": "automated",
  "test_evidence": ["psa/tests/test_workflow_kb_contracts.py::TicketSignatureTests"],
  "readiness": "not_ready",
  "readiness_gap": "No signature pad UI or endpoint.",
  "reviewed": "2026-11-30 code review"
}
```

`implementation_evidence` lists files in the repository; code that lives outside it (the gitignored mobile app) is
written as `"external: …"`. Fields: `phase`, `title`, `scope`, `scope_reason`, `implementation`,
`implementation_evidence`, `implementation_note`, `testing`, `test_evidence`, `verification`, `readiness`,
`readiness_gap`, `reviewed`. Any other field is an error.

## Workflow

1. Change code → update the roadmap item's annotation **and** the feature's inventory entry (implementation,
   evidence, tests, readiness) in the same commit. New roadmap items need a new inventory entry; run
   `python3 scripts/feature_extract.py` (or add `<!-- f:N.M -->` by hand) to give an unnumbered item its id.
2. Run `python3 scripts/roadmap_dashboard.py` — regenerates the README block, the ROADMAP tables, the SVG and the
   JSON. Commit them with the change.
3. The pre-push hook and the Development status CI workflow (every push, every branch) run `--check`: stale
   generated files, a feature missing from the inventory, an entry for a feature that no longer exists, cited test
   classes or files that do not exist, an annotation that contradicts the inventory, or a closed phase with
   unfinished features all fail the push. On `main` the workflow regenerates and commits the outputs.

## Reassessment of 2026-11-30

The first inventory came from a code review of all 986 features: each feature's models, views, commands, migrations,
integrations and tests were looked up in the repository. It replaced the earlier figure — the share of phases whose
header says complete (50.0%, 55 of 110 phases) — which ignored the work inside open phases and counted closed phases
whose items were only data models. The review corrected 41 roadmap annotations and reopened Phases 1, 8, 21, 36 and
81. Test evidence was mapped at test-class level; a class is cited only when it exercises the feature.
