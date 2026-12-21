# Quality baseline

Measured baselines for the CI quality gates that compare against a recorded starting point (roadmap
117.154–117.158). Every number here was measured as stated; nothing is estimated. Where a measurement has not
been made, it says so.

## Line coverage (117.154, 117.155)

**How it is measured.** `.github/workflows/coverage.yml` runs the full Django test suite weekly (Sunday 05:47
UTC) and on demand, on SQLite, in four shards (`scripts/ci/test_shards.py`), each with Django's parallel runner
under coverage.py 7.18.0 (`scripts/ci/coverage-requirements.txt`). `.coveragerc` measures production code:
every app (every directory with an `apps.py`), `config/` and `agit8or_connect/`; it omits only tests,
migrations, the virtualenv, static files and vendored code. Files no test imports count as 0%, they are not
left out. Line coverage, no branch coverage.

**CI baseline: 84.01%, enforced** (recorded 2026-12-21 after owner review). A later CI run more than 0.1 points
below it fails the Coverage workflow (`scripts/ci/coverage-baseline.json`, mode `enforce`).

| | |
|---|---|
| Run | Coverage run [50827398169](https://github.com/agit8or1/clientst0r/actions/runs/50827398169), 2026-12-21, `main` on commit e14915a7b (v3.17.914) |
| Tests | four shards, 16,878 run, 29 skipped, 0 failures; every shard printed its summary line |
| **Total** | **84.01%**: 238,827 of 284,275 production lines covered |

**First complete CI run (branch, reference only):**

| | |
|---|---|
| Run | Coverage run 50201805929, 2026-12-18, branch dev/coverage-complete on commit 3be779ba1 |
| Tests | four shards, 16,080 run, 22 skipped, 0 failures; every shard printed its summary line |
| **Total** | **83.47%**: 229,845 of 275,354 production lines covered |

Earlier runs are not baselines: run 50160394736 (v3.17.911, reported 53.49%) had three crashed shards hidden
by `tee`; run 50191412518 (82.89%) left out the `docs` app's 280 tests because the shard script skipped every
directory named docs (fixed in 3be779ba1, `core/tests/test_ci_shards.py`).

**Local measurement (reference only, not the CI baseline):**

| | |
|---|---|
| Date | 2026-12-17, branch dev/sec-quality-b on commit 4c6e2417b (v3.17.910) |
| Scope | **Full suite**: `manage.py test --parallel 4` over every discovered test module, under `coverage run --rcfile=.coveragerc` (coverage.py 7.18.0, Python 3.12.3), SQLite file test database (developer settings `test_settings_fast` with `--keepdb`), on the development host |
| Tests | 15,917 run, 22 skipped, 1 failure; the failure (`RepositoryScanPolicyTests.test_pinned_tool_downloads_are_verified`) came from editing `scripts/ci/fetch_tool.sh` while the run was in progress (the run had loaded the previous test); the same test passes on the finished change |
| Wall time | 114 min 30 s at 4 workers (without coverage the suite is reported at about 47 min with 12 workers; that comparison was not measured here) |
| **Total** | **83.45%** — 229,594 of 275,112 production lines covered (2,088 files in the JSON report; 180 empty files skipped in the text report) |
| Not executed at all | 61 files with 3,471 statements at 0% (mostly management commands for seeding, fixing and exporting data, plus `api/graphql/middleware.py` and `types.py`) |
| Lowest apps | locations 56.4% (2,717 lines), vehicles 59.4%, scheduling 59.6%, processes 61.8%, hardware 64.1%, assets 64.4% |
| Highest apps | health_score 95.7%, readiness 95.4%, statuspage 93.7% |

The local figure is not used as the ratchet baseline: the CI run uses other settings (the in-memory SQLite
test database, the runner's Python build, four shards) and only a CI number is comparable with later CI runs.

### Arming the ratchet

1. Run **Coverage** on `main` (Actions → Coverage → Run workflow), or wait for the Sunday run. All four shards
   and the report job must succeed; a run with a failed or cancelled shard is not a baseline.
2. From the report job's summary (or `coverage.json` in the `coverage-report-<sha>` artifact) take the TOTAL
   percentage, lines valid and lines covered.
3. In `scripts/ci/coverage-baseline.json` set `percent` to that total, fill `measured`
   (`{"date": ..., "commit": ..., "run_url": ..., "lines_valid": ..., "lines_covered": ...}`), set `mode` to
   `"enforce"`, and record the run here. From then on a drop of more than `tolerance` (0.1 points) fails.
4. An explained reduction (code removed together with its tests, a deliberate change of what is measured)
   lowers `percent` in the same commit and adds a `history` entry with the date, old and new value and reason.
   Never add a production file to `omit` to raise the number; `RepositoryCoverageConfigTests` refuses it.

## ShellCheck and Hadolint (117.156–117.158)

Measured 2026-12-17 on commit 4c6e2417b (v3.17.910) with the pinned tools from `scripts/ci/fetch_tool.sh`,
exactly as the `shell-docker-lint` job in `security.yml` runs them:

| Tool | Scope | Findings | Files with findings |
|---|---|---|---|
| ShellCheck 0.12.0 (`--severity style`) | 42 tracked `*.sh` files | 49 (1 error, 21 warning, 23 info, 4 style) | 22 |
| Hadolint 2.16.1 | `Dockerfile`, `.oss-scanner/Dockerfile` | 6 (4 warning, 2 info) | 2 |

ShellCheck by rule: SC2086 ×9, SC2337 ×7, SC1091 ×6, SC2046 ×6, SC2162 ×4, SC2181 ×4, SC2034 ×3, SC2043 ×3,
SC2024 ×2, SC2009, SC2016, SC2115, SC2148, SC2174 ×1 each. Most findings: `scripts/bootstrap_ubuntu.sh` (11),
`install.sh` (10). The one error-level finding is SC2148 (no shebang) in
`docker/mariadb/initdb/10-verify-database.sh`.

Hadolint by rule: DL3008 ×3 (unpinned apt packages: `Dockerfile` ×2, `.oss-scanner/Dockerfile` ×1), DL3066 ×2
(non-numeric `USER`), DL3025 ×1 (shell-form `CMD`, `Dockerfile`). Levels: 4 warning, 2 info.

These counts are recorded per file and rule in `scripts/ci/lint-baseline.json`. The gate
(`scripts/ci/scan_gate.py shellcheck|hadolint`) reports up to that many findings of a rule in a file as baseline
debt (the audit report shows the check as WARNING) and blocks on any finding above it, in a new file or of a
new rule. The burn-down is planned as 117.157 (ShellCheck) and 117.158 (Hadolint); lower the baseline with each
fix (`python scripts/ci/scan_gate.py baseline --tool shellcheck --report shellcheck.json` prints current
counts).

Burn-down (2026-12-20, same pinned tools): 40 → 0 ShellCheck and 6 → 0 Hadolint findings; both baselines in
`scripts/ci/lint-baseline.json` are empty and `scripts/ci/test_scan_gate.py` keeps them empty, so any finding
blocks. Fixed in the code: quoting (SC2086/SC2046) in `install.sh`, `scripts/bootstrap_ubuntu.sh` and the update
script's pre-compile step (an array instead of an unquoted list), `read -r` (SC2162), exit codes tested directly
instead of through `$?` (SC2181), single-unit loops written as one check (SC2043), unused variables (SC2034),
`pgrep` instead of `ps | grep` (SC2009), `mkdir -p` then `chmod 700` (SC2174), and in
`deploy/setup-ai-gateway-user.sh` the master-key check of the worker's environment now reads
`/proc/<pid>/environ` through `sudo cat` (SC2024: the redirect ran as the web user, which cannot read another
user's environ, so run the documented way the check could not fire). Two behaviour changes follow from SC2181 under `set -e`: the
manual database fallback of `install.sh` and the removal of an invalid sudoers file in
`scripts/install_auto_update.sh` were unreachable before (the failing command ended the script) and now run.
Inline directives with a reason: `# shellcheck source=/dev/null` for the venv `activate` and `/etc/os-release`
(SC1091, files that exist only at run time), SC2024 in `scripts/fix_gunicorn_env.sh` (the redirect reads the
user's own temp file) and SC2016 in `scripts/verify_image_signature.sh` (regex characters, not an expansion).
Hadolint: exec-form `HEALTHCHECK` (`/bin/sh -c`, the same command), numeric `USER` (uid 1000 and 10001, the
users created above them), and `# hadolint ignore=DL3008` with the reason (Debian drops superseded package
versions from its mirrors, so pinned apt versions would break the build).

## Type checking (117.138)

mypy (CI only, `scripts/ci/typecheck-requirements.txt`) checks the `files` list of `scripts/ci/mypy.ini` in
`security.yml` (job type-check); any error fails the job. Baseline 2026-12-20: 10 modules, 0 errors. A module
joins the list once it checks clean; removing one needs a reason here and an update of
`scripts/ci/test_typecheck_config.py` (`BASELINE_MODULES`).

## Code metrics, duplication and the quality ratchet (153.1, 153.2, 153.5)

**How it is measured.** `scripts/quality/code_metrics.py` (standard library only) reads every git-tracked file and
reports lines by category, AST statements, cyclomatic complexity, function and module size, import cycles, exact
duplication (normalised 6-line windows over production Python, templates, JS and CSS) and structural duplication
(functions with the same abstracted AST). The rules are in the script's docstring and
[optimization/BASELINE.md](optimization/BASELINE.md); the output is deterministic for a given tree.

**Baseline (recorded, enforced).** Measured 2026-12-17 on commit 2f7c6f931 (v3.17.911 plus the Phase 153 roadmap)
and recorded in `scripts/quality/quality-baseline.json`:

| Figure | Baseline |
|---|---|
| Duplication, combined | 3.25% (Python 2.63%, templates 6.02%, JS 0.79%, CSS 5.26%) |
| Structural duplicate groups | 84 |
| Cyclomatic complexity | max 183, average 5.28; 2,677 functions above 10, 711 above 20 |
| Functions over 150 lines | 74 |
| Modules over 2,000 lines | 17 |
| Import cycles (import time) | 1 (3 modules) |

Re-recorded 2026-12-18 on branch `dev/opt-modules` (roadmap 153.71, on top of the merged 153.10–153.63 work):
duplication 2.64% combined (Python 2.05%, templates 5.1%, JS 0.79%, CSS 5.19%), 73 structural groups, complexity
max 183 / average 5.27 / 2,671 above 10 / 711 above 20, 64 functions over 150 lines, 8 modules over 2,000 lines,
1 import cycle (3 modules). History and reasons in `scripts/quality/quality-baseline.json`; the module splits are
in [optimization/DECOMPOSITION_MODULES.md](optimization/DECOMPOSITION_MODULES.md).

The duplication target (below 5%) is met combined; templates and CSS are above it (findings OPT-027). The
`code-quality` job of `security.yml` runs `scripts/quality/quality_ratchet.py` on every run: a figure above its
baseline (percentages allow 0.02 points of rounding, counts none) fails unless an unexpired entry in
`scripts/quality/quality-reasons.json` accepts it (then WARNING). After an improvement, keep the gain with
`python3 scripts/quality/quality_ratchet.py --record --reason "..."`. The same command without arguments checks a
local checkout. A change of the measuring rules bumps `RULES_VERSION` and requires re-recording the baseline.

## Not yet verified

All of the above is implemented and tested locally; none of it has run on GitHub Actions yet. The first
`security.yml` run after the merge is the first CI evidence for 117.156 and 117.159, the first weekend for
117.153, and the first `coverage.yml` run for 117.154/117.155. The quality ratchet (153.5) is enforced from the
local measurement above, which is identical in CI because it reads only tracked files; its first CI evidence is the
first `security.yml` run after the merge.
