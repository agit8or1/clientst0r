# Release checklist

Every Clientst0r release follows this list. The quality targets come from
[docs/standards/ENGINEERING_STANDARDS.md](standards/ENGINEERING_STANDARDS.md#release-quality-targets); the release
mechanics from `CLAUDE.md` → Release pattern. A release is published only by, or on the instruction of, the project
owner.

## 1. Scope and records

- [ ] Every change in the release is on the roadmap: `docs/ROADMAP.md` bullets annotated `*(shipped v3.17.NNN)*` (or
      `partial`), matching entries in `docs/feature-inventory.json`, and `python3 scripts/roadmap_dashboard.py` run
      with its generated files in the same commit. Implementation, testing and readiness are recorded separately;
      nothing untested is marked tested or ready.
- [ ] `config/version.py` bumped (version string and patch number together).
- [ ] `CHANGELOG.md` entry at the top, `## [N.N.N] - YYYY-MM-DD`, under Added / Changed / Fixed. `### Critical
      security` only for fixes an administrator should install immediately.
- [ ] Release notes describe limitations and anything not yet verified (for example integrations not yet confirmed
      against a live account).

## 2. Tests

- [ ] The full suite passes on SQLite with no unexpected failures (record the count: run, failed, skipped).
- [ ] The MariaDB suite (`tests-mariadb.yml`) passed for the release candidate, or will run on the push and is
      watched; a failure is fixed before the next release.
- [ ] New code has tests; every bug or security fix has a regression test.
- [ ] Migrations: `makemigrations --check` clean; data migrations use historical models; large data migrations were
      timed on a copy of a realistic database.
- [ ] Install and upgrade tests (`install-upgrade.yml`) pass where the release touches install, upgrade or migration
      code.
- [ ] No unexplained reduction in coverage against `docs/QUALITY_BASELINE.md`.

## 3. Security and dependencies

- [ ] No unresolved critical vulnerability; no high-severity vulnerability without an approved exception.
- [ ] Secret scan of the commits being released is clean (no confirmed exposed credential).
- [ ] Dependency audit clean, or every remaining advisory has a register entry with reason, mitigation, owner and
      expiry (`.github/security-exceptions.toml`).
- [ ] Semgrep, CodeQL, Bandit and Ruff: no new blocking finding; any accepted finding is a per-finding register entry,
      and `docs/security/SCANNER_EXCEPTIONS.md` is regenerated.
- [ ] Authorization inventory current; new endpoints have authorization and customer-isolation tests.
- [ ] No new unexplained warnings or lint violations.

## 4. Publish

- [ ] Commit from a worktree, never from the production checkout; `git push origin HEAD:main` (the hooks create and
      push the version tag and check roadmap reconciliation — never `--no-verify`).
- [ ] `gh release create vN.N.N` with the CHANGELOG entry as notes, before any installation is updated.
- [ ] After the push: every workflow for the release commit has finished, and failures are investigated and fixed or
      reported to the owner.

## 5. After release

- [ ] Production installations update through Settings → Updates (or the scheduled updater); nobody applies an update
      to production without the owner.
- [ ] Open follow-ups from the release are on the roadmap as planned items.
