# Instructions for coding agents

This file is for any AI coding agent working in this repository. `CLAUDE.md` holds the full project conventions
(release pattern, wording, standalone operation, design system, dev workflow, testing); they apply to every agent.
The rules below are repeated here because they are **permanent and mandatory** for every development session and
every change — features, bug fixes, security fixes, documentation and releases.

## Roadmap reconciliation and development statistics

No development task is complete until the roadmap and development statistics are reconciled and the applicable CI
checks pass.

1. **Before every GitHub push**, reconcile all changes against the authoritative roadmap, `docs/ROADMAP.md`.
2. **Add** newly identified features, deficiencies and outstanding work to the roadmap (as planned items).
3. **Update** existing roadmap items whenever their implementation or verification status changes: sub-items get
   `*(shipped vX.Y.Z)*` or `*(partial — … vX.Y.Z …)*`; a phase's status lives only in its header marker and its
   `<!-- phase: … -->` record (see "How to update this roadmap" at the end of `docs/ROADMAP.md`).
4. **Regenerate** all development statistics, progress bars, badges and generated roadmap documentation before
   committing: `python3 scripts/roadmap_dashboard.py` (writes the `docs/ROADMAP.md` tables,
   `docs/dev-status.svg` and `docs/dev-status.json`). Never hand-edit generated output.
5. **Same commit:** generated updates go in the same commit as the development change they describe.
6. **No inflation:** never raise a completion percentage artificially or mark unverified functionality complete.
   Status comes from the phase records, never from commits; unverified finished work is `state=verify`; a phase
   that still lists planned or partial items is not complete.
7. **No removal:** preserve completed history and never remove unfinished items to change a percentage. Phases,
   sub-items and `docs/ROADMAP_HISTORY.md` entries change status or move to the history file; withdrawn items are
   marked `*(dropped — reason)*`, withdrawn phases `state=deferred`.

## Enforcement

- `python3 scripts/roadmap_dashboard.py --check` — records valid and generated files current.
- `python3 scripts/roadmap_dashboard.py --check --compare origin/main` — also reconciliation: no phase, sub-item or
  history entry removed; no phase newly complete with unfinished items.
- Pre-push hook: install once per clone with `scripts/git-hooks/install-pre-push.sh`; it checks the pushed commit
  against what the remote had and blocks the push on failure. Never bypass it with `--no-verify` for a change.
- CI: `.github/workflows/dev-status.yml` recalculates and validates everything independently on every push of every
  branch, reports failures as error annotations and in the job summary, and on `main` commits regenerated files
  with a plain push (no force-push, branch protections respected).
- Tests: `core.tests.test_dev_status` (classification, percentages, duplicates, invalid data, reconciliation).
