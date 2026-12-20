# Platform optimization: results (roadmap 153.90)

Before/after report of the Platform optimization program (Phase 153), requested 2026-12-17 against v3.17.911
(`25c39c817`). The program's work is integrated on branch `dev/opt-base`, which has **not** been merged to main or
released. Every figure below is labelled **measured** (with method, data and commit), **estimated** (none are used
for a result) or **not measured / NOT RUN**. Detail per workstream is in the area documents listed at the end; the
finding-by-finding register is [FINDINGS.md](FINDINGS.md).

- **Before**: `2f7c6f931` = v3.17.911 plus the Phase 153 roadmap (no code change). Code metrics and the baseline
  benchmark in [BASELINE.md](BASELINE.md) were taken there.
- **After**: `dev/opt-base` at ``8d9148653`` (all program workstreams merged).

## Summary

- **Measured, same data, back to back** (37 endpoints, v3.17.911 against the merged branch): at 100,000 tickets the
  SQL time of all endpoints together fell from 74.3 s to 1.8 s (−98 %), queries from 1,165 to 817 and duplicate
  queries from 129 to 27. The ticket list fell from 14.8 s to 0.49 s, global search from 24.7 s to 0.50 s and the
  wallboard poll from 87 queries / 2.1 s to 9 queries / 82 ms. At 500,000 tickets the old ticket list took 79 s,
  global search 209 s and a wallboard poll 10 s (the new ones 0.50 s, 1.5 s and 0.31 s); at 1,000,000 tickets
  179 s, 625 s and 21 s (now 0.54 s, 3.1 s and 0.62 s).
- **Correctness kept**: permissions (294-case snapshot identical), financial results (characterization tests; the
  deliberate rounding changes are listed below), page bytes (help pages, templates, exports, dashboard fragments
  byte-identical), URL names and imports (split packages re-export every name), authorization inventory identical.
- **Maintainability**: duplication 3.25 % → 2.64 %, modules over 2,000 lines 17 → 7, `psa/views.py` 13,383 lines →
  28 modules, 21 dead files removed; all held by a CI ratchet.
- **Found by this final comparison and fixed before reporting**: two plan regressions from the new ticket indexes
  (DB-012, DB-013) and, on MariaDB, exports that were not really streamed (153.82); MariaDB-only test failures.
- **Fixed after the final comparison**: the documents list, 19.8 s → 0.58 s median at the enterprise size (100 per
  page, OPT-010, figures below); the invoice list, 966 → 524 ms, 50 per page (it showed only the newest 200); the
  mobile dashboard, 7.2 s → 0.98 s, and Client 360, 594 → 275 ms (two ticket indexes, DB-016, psa 0121).
- **Dispatch board after the final comparison**: 17.4 s → 8.3 s median at 1,000,000 tickets (open-ticket counts
  per technician from a new index, DB-015, psa 0120).
- **Still slow** (open, with figures): dispatch board (8.4 s at 1,000,000 tickets, rendering a 9.3 MB page), global
  search (3.2 s), website and WAN monitor lists (2.0–2.3 s), asset list (1.5 s); Client 360 still makes one count per section.
- Full suite 16,293 tests, 0 failures at the final comparison; after the follow-ups (153.85, 153.13) 16,350 tests
  with 1 failure, a test that still expected the monitor timer (fixed in `3803c9fca`, re-run with its class: OK).
  CI coverage 83.62 % (reference 83.47 %).

## Before and after

### Code (measured, `scripts/quality/code_metrics.py`, git-tracked files, same rules version)

| Metric | Before | After | Change |
|---|---:|---:|---:|
| Total repository lines (all categories) | 1,278,992 | 1,302,279 | +1.8 % (docs +7,012, tests +7,840, inventory and register files) |
| Production application lines (Python, excluding tests, migrations, tooling, seed data) | 513,939 | 511,756 | −0.4 % |
| Production Python files | 2,089 | 2,175 | +86 (split modules) |
| Executable Python statements (production) | 263,025 | 264,004 | +0.4 % |
| Test lines | 263,003 | 270,843 | +3.0 % |
| Duplicated lines (exact, 6-line window, Python + templates + JS + CSS) | 17,049 | 13,814 | −19.0 % |
| Duplication percentage (combined) | 3.25 % | 2.64 % | −0.61 points |
| — Python / templates / JS / CSS | 2.63 / 6.02 / 0.79 / 5.26 % | 2.05 / 5.10 / 0.79 / 5.19 % | |
| Structurally similar function groups (functions in them) | 84 (205) | 73 (176) | −13 % |
| Largest production module | `psa/views.py` 13,383 lines | `psa/models.py` 9,480 lines | `psa/views.py` is now 28 modules, largest 1,269 |
| Modules over 2,000 lines / over 1,000 lines | 17 / 47 | 7 / 42 | −59 % / −11 % |
| Largest function | `RoleTemplate.get_or_create_system_templates` 1,153 lines | `create_github_releases` command 921 lines | the 1,153-line function became data (153.40) |
| Functions over 150 lines / over 75 lines | 74 / 505 | 64 / 492 | −14 % / −3 % |
| Average cyclomatic complexity | 5.28 | 5.27 | −0.01 |
| Maximum complexity | 183 (`psa/dispatch_board.py` `build`) | 183 (unchanged) | 0 |
| Functions over complexity 10 / 20 | 2,677 / 711 | 2,674 / 711 | −3 / 0 |
| Import-time cycles (modules in them) | 1 (3) | 1 (3) | unchanged (OPT-028 open) |
| Confirmed dead code removed | — | 21 files, 2,116 lines | evidence E1–E9 in PROVIDERS_AND_DEAD_CODE.md |
| Unused dependencies removed | — | 0 in this program | every direct requirement mapped to an import or a recorded reason; 117.112 (before the program) had removed 4 |

Production lines barely moved, as intended: no line-count target was set; the reductions are duplication, oversized
modules and functions, and dead code, with the moved code still in place.

### Endpoints (measured, back-to-back A/B on identical data)

Same harness (`scripts/bench/endpoint_bench.py`), same 37 endpoints, same viewers, same Python, Django and
SQLite. Each run used a fresh copy (SQLite backup API) of the baseline's own generated database
(`/var/tmp/clientst0r-opt-bench/{small,medium}`, fixed seeds): **before** ran the code of `2f7c6f931`
(exported with `git archive`, with today's `scripts/bench/` so both sides use the same harness); **after** ran
``8d9148653`` on a copy migrated to `psa 0119` (the only schema change, indexes). The runs went one after another
on 2026-12-18 with the host otherwise idle (load average 0.4–1.3 on 40 vCPUs), unlike the baseline (load 8–82), so
wall times are comparable within these pairs; SQL time is the sum of statement times of the median run.
**Limit of the SQL figure (found 2026-12-18, 153.13)**: it is timed around `execute()` only. SQLite does part of a
statement's work while rows are fetched, after `execute()` returns, and that time counts as Python time here. On the
dispatch board at 1,000,000 tickets the harness reported 1.3 s of SQL, but a profile showed 8.2 s more in the
driver's `fetchmany`, and each statement run on its own to the last row took up to 4.5 s. So a page whose SQL figure is
small is not proven to spend its time in Python; the wall time (median, P95) is the complete figure. All SQL
comparisons in this report used the same method on both sides, so the before/after changes stay comparable. The bench
JSON files are in `/var/tmp/clientst0r-opt-final/` (disposable copies, not committed).

**Expected +1 query on HTML pages**: a user who may switch to more than 10 customers now reads the first 11 and one
`COUNT`, instead of every customer, on every page (D-01, 152.79). At these profiles (25 and 100 customers) that is one
extra query of about 0.1–0.3 ms; at 10,000 customers it is what took the dashboard from 1,043 to 194 ms. Responses
are 264 bytes smaller on most pages for the same reason (the switcher lists fewer rows) and from FE-14.

**Found and fixed by this comparison** (DATABASE.md DB-012, DB-013): the first run of the merged branch showed the
scoped dashboard's SQL at 5.7 → 27.8 ms and the dispatch board's at 42.6 → 73.7 ms (small). Both came from the new
ticket indexes (153.14): SQLite used the full `closed_at` index for `closed_at IS NULL` and walked the `created_at`
index for an unbounded ordered query. psa 0119 (partial index) and an unordered forecast query fixed them; the tables
below are the run after those fixes.

**Query-count ranges** (for example 23–26) are the lowest and highest count over the warm runs. The extra queries
come from work that runs on a clock, not from the page: the once-a-minute session and presence stamps and the
notification-count cache refresh. Repeating one page settled on the lowest count, with
the clock-driven writes only in some runs.

#### Headline figures (sums over the same 37 endpoints, one request each)

| Metric | Small before | Small after | Medium before | Medium after | Change (medium) |
|---|---:|---:|---:|---:|---:|
| Database queries (lowest count per endpoint) | 1,019 | 843 | 1,165 | 817 | −30 % |
| Duplicate queries | 118 | 31 | 129 | 27 | −79 % |
| SQL time, ms | 3,948 | 272 | 74,262 | 1,799 | −98 % |
| Median response time, ms (sum) | 11,742 | 8,136 | 86,796 | 13,320 | −85 % |
| Largest per-request Python allocation (dispatch board), MB | 20.3 | 19.9 | 32.3 | 32.1 | −1 % |
| Dashboard (superuser), median ms | 137 | 131 | 196 | 185 | within noise |
| Ticket list, median ms | 1,535 | 516 | 14,835 | 490 | −97 % |
| Client detail / Client 360, median ms | 227 | 236 | 498 | 516 | within noise (OPT-008 open) |
| Wallboard data (polled every 30 s), queries / median ms | 27 / 202 | 9 / 23 | 87 / 2,104 | 9 / 82 | −90 % / −96 % |
| REST API asset list, median ms | 208 | 41 | 263 | 52 | −80 % |
| Reports index, median ms | 97 | 103 | 104 | 103 | within noise; report generation not measured |

CPU time was not measured separately; wall time of a single in-process request is the closest figure here.

#### Small profile (25 customers, 500 assets, 10,000 tickets; 20 warm runs)

| Endpoint | Queries before → after | Duplicates | SQL ms before → after | SQL change | Median ms before → after | Peak MB before → after | Bytes before → after |
|---|---|---|---|---:|---|---|---|
| login page | 6 → 6 | 0 → 0 | 0.7 → 0.7 | +0 % | 13.0 → 12.7 | 0.34 → 0.34 | 4,441 → 4,441 |
| dashboard (scoped L1 tech) | 30–31 → 31–32 | 4 → 4 | 5.7 → 5.8 | +1 % | 219.3 → 224.8 | 1.84 → 1.78 | 187,028 → 186,764 |
| dashboard (superuser) | 13–14 → 14–15 | 0 → 0 | 5.7 → 5.3 | −6 % | 137.4 → 130.6 | 2.28 → 2.22 | 230,831 → 230,567 |
| dashboard figures refresh | 11 → 11 | 0 → 0 | 4.7 → 4.4 | −6 % | 46.4 → 46.2 | 0.13 → 0.13 | 8,694 → 8,694 |
| dashboard map data | 18 → 18 | 0 → 0 | 2.2 → 2.1 | −5 % | 57.3 → 55.6 | 0.25 → 0.25 | 22,708 → 22,708 |
| dashboard map data (scoped L1) | 26 → 26 | 1 → 1 | 3.6 → 3.6 | +0 % | 66.2 → 66.4 | 0.16 → 0.16 | 2,653 → 2,653 |
| client list | 11 → 12 | 0 → 0 | 2.5 → 2.8 | +12 % | 164.6 → 178.6 | 2.08 → 2.09 | 202,023 → 201,759 |
| client detail / Client 360 workspace | 64–65 → 65–66 | 0 → 0 | 12.4 → 12.4 | +0 % | 226.9 → 235.8 | 2.27 → 2.22 | 216,037 → 215,767 |
| customer operations | 26 → 27 | 0 → 0 | 3.7 → 4.2 | +12 % | 168.4 → 181.0 | 1.77 → 1.69 | 167,388 → 167,124 |
| ticket list | 22–25 → 24–27 | 0 → 0 | 1,035.3 → 10.3 | −99 % | 1,535.4 → 516.4 | 9.22 → 9.36 | 597,416 → 597,049 |
| ticket list (scoped L1) | 35–47 → 37 | 3 → 3 | 1,052.8 → 12.8 | −99 % | 1,571.7 → 560.5 | 8.80 → 9.15 | 556,615 → 556,344 |
| ticket search | 21 → 23–26 | 0 → 0 | 620.8 → 11.3 | −98 % | 1,105.6 → 546.7 | 9.64 → 10.20 | 596,865 → 596,620 |
| ticket detail | 101 → 102–105 | 6 → 6 | 16.1 → 16.5 | +2 % | 381.8 → 380.2 | 2.76 → 2.69 | 262,194 → 261,930 |
| ticket create form | 22 → 23 | 0 → 0 | 2.5 → 2.7 | +9 % | 95.9 → 100.6 | 1.95 → 1.90 | 173,698 → 173,434 |
| global search | 33–36 → 35 | 0 → 0 | 822.8 → 37.4 | −95 % | 1,058.4 → 274.2 | 1.87 → 1.81 | 169,470 → 169,206 |
| asset list | 22 → 23–26 | 0 → 0 | 4.2 → 4.6 | +9 % | 259.4 → 270.9 | 2.95 → 2.87 | 263,630 → 263,366 |
| asset detail | 37 → 38 | 0 → 0 | 5.0 → 5.0 | +0 % | 149.8 → 147.6 | 1.96 → 1.90 | 188,747 → 188,153 |
| documents list | 13 → 14 | 0 → 0 | 2.4 → 2.6 | +7 % | 597.2 → 603.7 | 6.20 → 6.15 | 620,631 → 620,641 |
| knowledge base | 17 → 18 | 2 → 1 | 2.2 → 2.3 | +5 % | 137.3 → 137.4 | 2.15 → 2.06 | 193,811 → 193,547 |
| vault list | 10 → 11 | 0 → 0 | 1.1 → 1.4 | +22 % | 100.1 → 107.5 | 1.72 → 1.66 | 166,535 → 166,545 |
| website monitors | 10 → 11–14 | 0 → 0 | 1.5 → 1.7 | +14 % | 151.8 → 162.9 | 2.24 → 2.19 | 217,151 → 217,153 |
| WAN monitors | 49 → 12 | 13 → 0 | 5.5 → 2.1 | −62 % | 176.7 → 151.3 | 2.29 → 2.22 | 199,753 → 199,763 |
| reports index | 13–16 → 14 | 0 → 0 | 1.4 → 1.6 | +19 % | 96.7 → 103.3 | 1.82 → 1.75 | 177,804 → 177,540 |
| PSA wallboard page | 8 → 9 | 0 → 0 | 1.0 → 1.1 | +15 % | 84.3 → 86.5 | 1.68 → 1.62 | 161,529 → 161,265 |
| wallboard data | 27 → 9 | 1 → 0 | 171.9 → 3.6 | −98 % | 201.8 → 23.3 | 0.15 → 0.14 | 1,667 → 1,683 |
| invoice list | 14–17 → 15 | 0 → 0 | 3.5 → 4.0 | +13 % | 702.1 → 753.5 | 5.80 → 5.74 | 530,256 → 529,992 |
| invoice detail | 32 → 33–36 | 5 → 5 | 5.2 → 5.3 | +2 % | 164.1 → 166.8 | 1.85 → 1.77 | 172,059 → 171,795 |
| quote detail | 26 → 27 | 2 → 2 | 3.8 → 3.8 | −2 % | 141.0 → 138.7 | 1.80 → 1.74 | 170,187 → 169,923 |
| scheduling | 8 → 9 | 0 → 0 | 1.2 → 1.4 | +9 % | 108.0 → 109.1 | 1.68 → 1.61 | 161,063 → 160,799 |
| dispatch board | 39 → 40–43 | 4 → 4 | 42.6 → 42.1 | −1 % | 904.4 → 968.1 | 20.26 → 19.90 | 1,740,990 → 1,740,726 |
| API: organizations | 8 → 8 | 0 → 0 | 0.9 → 0.9 | +2 % | 15.7 → 16.1 | 0.19 → 0.19 | 4,674 → 4,674 |
| API: assets | 108 → 9 | 25 → 0 | 11.3 → 2.4 | −79 % | 208.4 → 40.9 | 0.49 → 0.56 | 25,570 → 25,570 |
| mobile API: dashboard | 26 → 26 | 2 → 2 | 43.9 → 42.2 | −4 % | 100.3 → 99.5 | 0.23 → 0.23 | 3,899 → 3,899 |
| mobile API: tickets | 9 → 9 | 0 → 0 | 33.5 → 1.7 | −95 % | 71.0 → 39.3 | 0.60 → 0.60 | 21,068 → 21,060 |
| mobile API: assets | 58–59 → 8 | 47 → 0 | 6.5 → 1.7 | −73 % | 93.0 → 41.1 | 0.46 → 0.47 | 14,670 → 14,670 |
| portal home (ticket list) | 27–28 → 27–28 | 3 → 3 | 5.0 → 5.3 | +7 % | 374.0 → 399.0 | 1.67 → 1.66 | 93,929 → 93,929 |
| portal knowledge base | 19 → 19 | 0 → 0 | 2.9 → 3.1 | +7 % | 56.2 → 59.3 | 0.30 → 0.30 | 5,087 → 5,087 |

#### Medium profile (100 customers, 5,000 assets, 100,000 tickets; 7 warm runs)

| Endpoint | Queries before → after | Duplicates | SQL ms before → after | SQL change | Median ms before → after | Peak MB before → after | Bytes before → after |
|---|---|---|---|---:|---|---|---|
| login page | 6 → 6 | 0 → 0 | 0.6 → 0.7 | +5 % | 12.6 → 13.0 | 0.34 → 0.34 | 4,441 → 4,441 |
| dashboard (scoped L1 tech) | 26–27 → 27–28 | 4 → 4 | 8.7 → 8.2 | −5 % | 203.8 → 177.6 | 1.84 → 1.58 | 162,784 → 162,520 |
| dashboard (superuser) | 13–14 → 14–15 | 0 → 0 | 52.1 → 54.0 | +4 % | 196.3 → 185.3 | 2.48 → 2.23 | 230,841 → 230,577 |
| dashboard figures refresh | 11 → 11 | 0 → 0 | 49.6 → 51.9 | +5 % | 95.1 → 95.8 | 0.13 → 0.13 | 8,703 → 8,703 |
| dashboard map data | 18 → 18 | 0 → 0 | 4.3 → 4.4 | +2 % | 119.3 → 113.1 | 0.77 → 0.77 | 88,647 → 88,647 |
| dashboard map data (scoped L1) | 26 → 26 | 1 → 1 | 7.5 → 8.2 | +9 % | 67.7 → 67.3 | 0.16 → 0.16 | 1,546 → 1,546 |
| client list | 11 → 12 | 0 → 0 | 10.3 → 11.2 | +10 % | 194.3 → 182.5 | 2.29 → 2.03 | 202,400 → 202,136 |
| client detail / Client 360 workspace | 64–65 → 65–66 | 0 → 0 | 260.8 → 281.6 | +8 % | 497.6 → 515.9 | 2.48 → 2.22 | 216,082 → 215,813 |
| customer operations | 26 → 27 | 0 → 0 | 9.0 → 9.4 | +4 % | 199.8 → 191.7 | 1.94 → 1.69 | 167,389 → 167,125 |
| ticket list | 23–36 → 24 | 0 → 0 | 14,328.1 → 11.5 | −100 % | 14,835.1 → 490.3 | 10.21 → 9.09 | 608,135 → 607,984 |
| ticket list (scoped L1) | 35–53 → 37 | 5 → 3 | 14,360.7 → 13.7 | −100 % | 15,040.8 → 525.0 | 10.08 → 9.29 | 567,352 → 567,201 |
| ticket search | 21–42 → 23–25 | 0 → 0 | 16,639.3 → 12.7 | −100 % | 17,106.0 → 536.5 | 9.64 → 9.07 | 607,630 → 607,283 |
| ticket detail | 79 → 80–82 | 2 → 2 | 15.6 → 15.1 | −3 % | 358.3 → 319.2 | 2.58 → 2.33 | 217,664 → 217,400 |
| ticket create form | 22 → 23 | 0 → 0 | 2.4 → 2.8 | +15 % | 119.0 → 114.1 | 2.54 → 2.28 | 186,527 → 186,263 |
| global search | 33–48 → 35 | 0 → 0 | 24,415.7 → 266.6 | −99 % | 24,669.5 → 504.5 | 2.08 → 1.81 | 168,681 → 168,415 |
| asset list | 22 → 23 | 0 → 0 | 15.7 → 16.9 | +7 % | 349.1 → 319.4 | 3.31 → 3.05 | 270,779 → 270,515 |
| asset detail | 37 → 38 | 0 → 0 | 4.5 → 5.2 | +15 % | 153.6 → 150.6 | 2.16 → 1.90 | 188,750 → 188,156 |
| documents list | 13 → 14–20 | 0 → 0 | 3.7 → 3.9 | +5 % | 2,287.3 → 1,992.8 | 19.38 → 19.13 | 1,936,027 → 1,936,037 |
| knowledge base | 17–20 → 18 | 2 → 1 | 2.4 → 2.3 | −4 % | 154.5 → 139.3 | 2.59 → 2.33 | 201,890 → 201,626 |
| vault list | 10 → 11 | 0 → 0 | 1.2 → 1.4 | +15 % | 106.1 → 100.7 | 1.91 → 1.66 | 166,536 → 166,546 |
| website monitors | 10 → 11 | 0 → 0 | 1.6 → 1.8 | +10 % | 329.8 → 310.6 | 4.06 → 3.81 | 374,611 → 374,642 |
| WAN monitors | 160 → 12 | 49 → 0 | 17.3 → 2.5 | −86 % | 435.8 → 282.7 | 4.42 → 4.11 | 327,430 → 327,426 |
| reports index | 13 → 14 | 0 → 0 | 1.3 → 1.7 | +31 % | 103.6 → 102.5 | 2.03 → 1.75 | 177,805 → 177,541 |
| PSA wallboard page | 8 → 9 | 0 → 0 | 0.9 → 1.2 | +34 % | 90.2 → 87.7 | 1.88 → 1.62 | 161,530 → 161,266 |
| wallboard data | 87 → 9 | 1 → 0 | 2,014.6 → 50.3 | −98 % | 2,103.9 → 82.0 | 0.25 → 0.25 | 2,298 → 2,300 |
| invoice list | 14 → 15–18 | 0 → 0 | 6.4 → 6.2 | −3 % | 847.3 → 734.3 | 6.04 → 5.80 | 535,078 → 534,814 |
| invoice detail | 32 → 33 | 5 → 5 | 5.3 → 5.4 | +2 % | 178.1 → 164.0 | 2.03 → 1.78 | 172,060 → 171,796 |
| quote detail | 26 → 27 | 2 → 2 | 4.0 → 3.7 | −8 % | 150.4 → 133.0 | 1.99 → 1.74 | 170,188 → 169,924 |
| scheduling | 8 → 9 | 0 → 0 | 1.1 → 1.2 | +12 % | 112.1 → 100.2 | 1.87 → 1.62 | 161,064 → 160,800 |
| dispatch board | 39–42 → 40–43 | 4 → 4 | 788.9 → 308.2 | −61 % | 3,532.5 → 3,316.3 | 32.30 → 32.06 | 2,921,817 → 2,921,553 |
| API: organizations | 8 → 8 | 0 → 0 | 1.1 → 1.0 | −4 % | 19.5 → 18.7 | 0.25 → 0.25 | 9,139 → 9,139 |
| API: assets | 108 → 9 | 0 → 0 | 32.0 → 7.9 | −75 % | 262.9 → 51.8 | 0.49 → 0.57 | 25,820 → 25,820 |
| mobile API: dashboard | 26 → 26 | 2 → 2 | 602.8 → 607.0 | +1 % | 677.3 → 677.0 | 0.24 → 0.24 | 3,948 → 3,948 |
| mobile API: tickets | 9–10 → 9 | 0 → 0 | 575.9 → 5.9 | −99 % | 624.8 → 45.3 | 0.61 → 0.61 | 21,468 → 21,442 |
| mobile API: assets | 58 → 8 | 49 → 0 | 8.5 → 4.7 | −45 % | 102.8 → 42.4 | 0.46 → 0.47 | 14,927 → 14,927 |
| portal home (ticket list) | 27–28 → 27–28 | 3 → 3 | 5.1 → 5.3 | +4 % | 396.7 → 378.9 | 1.68 → 1.67 | 94,160 → 94,160 |
| portal knowledge base | 19 → 19 | 0 → 0 | 3.2 → 3.1 | −3 % | 62.8 → 58.0 | 0.30 → 0.30 | 5,087 → 5,087 |

#### Large profile (500 customers, 25,000 assets, 100 technicians, 500,000 tickets, 2,000,732 comments)

Built 2026-12-18 with `scripts/bench/endpoint_dataset.py --profile large` (1,251 MB, 66 min of which 42 min were
migrations while the test suite ran). Not run in the baseline. **Before** = v3.17.911 code on a copy with the two new
indexes dropped, **one** warm run for 12 headline endpoints only (the old ticket list, ticket search and global search
take 79-209 s per request, and each endpoint is requested three times); the test suite and two short test runs
overlapped part of this run, so its wall times are an upper bound. **After** = `8d9148653`, three warm runs of all 37
endpoints with the host idle (load 0.3-1.7). Query counts and SQL statement times are the reliable figures.

| Endpoint | Queries before → after | Duplicates | SQL ms before → after | SQL change | Median ms before → after | Peak MB before → after | Bytes before → after |
|---|---|---|---|---:|---|---|---|
| dashboard (superuser) | 14 → 14–15 | 0 → 0 | 251.7 → 250.7 | −0 % | 410.8 → 374.8 | 3.51 → 2.23 | 230,549 → 230,285 |
| ticket list | 43 → 24 | 0 → 0 | 78,497.2 → 11.8 | −100 % | 79,370.6 → 498.1 | 11.10 → 9.78 | 645,786 → 645,170 |
| ticket list (scoped L1) | 60 → 37 | 8 → 3 | 86,306.3 → 15.2 | −100 % | 86,993.3 → 560.7 | 10.42 → 9.24 | 605,281 → 604,365 |
| ticket search | 42 → 23 | 0 → 0 | 96,803.8 → 14.0 | −100 % | 97,405.7 → 559.7 | 11.60 → 10.81 | 648,291 → 648,191 |
| global search | 51 → 35 | 0 → 0 | 208,581.1 → 1,236.4 | −99 % | 208,914.3 → 1,471.5 | 3.16 → 1.86 | 168,957 → 168,537 |
| WAN monitors | 750 → 12 | 239 → 0 | 78.4 → 5.2 | −93 % | 1,702.0 → 1,066.7 | 16.40 → 15.09 | 1,081,437 → 1,081,739 |
| wallboard data | 312 → 9 | 1 → 0 | 9,940.0 → 263.5 | −97 % | 10,214.6 → 313.0 | 0.56 → 0.74 | 4,561 → 4,557 |
| dispatch board | 39 → 40 | 4 → 4 | 3,815.0 → 1,314.2 | −66 % | 11,572.1 → 9,353.3 | 51.27 → 50.04 | 5,049,613 → 5,049,505 |
| API: assets | 108 → 9 | 0 → 0 | 122.2 → 35.5 | −71 % | 336.7 → 82.4 | 0.54 → 0.59 | 25,980 → 25,980 |
| mobile API: tickets | 9 → 9 | 0 → 0 | 2,949.0 → 29.8 | −99 % | 3,003.4 → 82.8 | 0.63 → 0.63 | 21,336 → 21,398 |
| mobile API: assets | 58 → 8 | 48 → 0 | 23.1 → 28.6 | +24 % | 117.1 → 71.9 | 0.48 → 0.49 | 14,480 → 14,480 |
| portal home (ticket list) | 28 → 27–28 | 3 → 3 | 6.2 → 5.5 | −11 % | 377.5 → 388.6 | 1.64 → 1.65 | 94,354 → 94,354 |

The +24 % SQL on the mobile asset list compares one run with a median of three (its wall time fell 117 → 72 ms).

All 37 endpoints on the merged branch at this size:

| Endpoint | Queries | Duplicates | SQL ms | Median ms | P95 ms | Peak MB | Bytes |
|---|---:|---:|---:|---:|---:|---:|---:|
| login page | 6 | 0 | 0.6 | 12.1 | 14.4 | 0.34 | 4,441 |
| dashboard (scoped L1 tech) | 27–28 | 4 | 10.2 | 189.8 | 211.5 | 1.59 | 162,481 |
| dashboard (superuser) | 14–15 | 0 | 250.7 | 374.8 | 410.0 | 2.23 | 230,285 |
| dashboard figures refresh | 11 | 0 | 249.9 | 293.0 | 306.7 | 0.13 | 8,711 |
| dashboard map data | 18 | 0 | 12.3 | 286.5 | 286.5 | 3.68 | 453,125 |
| dashboard map data (scoped L1) | 26 | 1 | 10.2 | 68.1 | 69.1 | 0.16 | 1,524 |
| client list | 12 | 0 | 38.9 | 203.1 | 207.2 | 2.03 | 202,216 |
| client detail / Client 360 workspace | 65–66 | 0 | 314.7 | 545.1 | 549.8 | 2.24 | 215,711 |
| customer operations | 27 | 0 | 9.3 | 175.3 | 175.8 | 1.71 | 167,125 |
| ticket list | 24 | 0 | 11.8 | 498.1 | 514.4 | 9.78 | 645,170 |
| ticket list (scoped L1) | 37 | 3 | 15.2 | 560.7 | 932.7 | 9.24 | 604,365 |
| ticket search | 23 | 0 | 14.0 | 559.7 | 588.7 | 10.81 | 648,191 |
| ticket detail | 87 | 2 | 21.9 | 342.7 | 353.5 | 2.34 | 217,511 |
| ticket create form | 23 | 0 | 5.2 | 198.9 | 358.4 | 3.98 | 231,099 |
| global search | 35 | 0 | 1,236.4 | 1,471.5 | 1,510.0 | 1.86 | 168,537 |
| asset list | 23 | 0 | 78.0 | 569.2 | 570.6 | 10.74 | 309,086 |
| asset detail | 38 | 0 | 5.4 | 140.1 | 149.1 | 1.90 | 187,916 |
| documents list | 14–20 | 0 | 11.6 | 9,633.2 | 9,982.8 | 88.72 | 8,963,825 |
| knowledge base | 18 | 1 | 3.6 | 183.9 | 203.2 | 3.70 | 244,535 |
| vault list | 11 | 0 | 1.6 | 107.6 | 107.7 | 1.68 | 166,546 |
| website monitors | 11 | 0 | 2.0 | 1,184.5 | 1,219.9 | 12.45 | 1,210,181 |
| WAN monitors | 12 | 0 | 5.2 | 1,066.7 | 1,623.1 | 15.09 | 1,081,739 |
| reports index | 14 | 0 | 2.0 | 110.9 | 111.2 | 1.78 | 177,541 |
| PSA wallboard page | 9 | 0 | 1.5 | 96.7 | 99.5 | 1.63 | 161,266 |
| wallboard data | 9 | 0 | 263.5 | 313.0 | 328.7 | 0.74 | 4,557 |
| invoice list | 15 | 0 | 15.4 | 852.1 | 869.1 | 6.21 | 557,025 |
| invoice detail | 33 | 5 | 5.8 | 166.1 | 179.9 | 1.78 | 171,796 |
| quote detail | 27 | 2 | 3.9 | 133.5 | 136.8 | 1.74 | 169,924 |
| scheduling | 9 | 0 | 1.3 | 96.9 | 102.4 | 1.61 | 160,800 |
| dispatch board | 40 | 4 | 1,314.2 | 9,353.3 | 10,909.9 | 50.04 | 5,049,505 |
| API: organizations | 8 | 0 | 1.9 | 24.7 | 25.5 | 0.27 | 9,119 |
| API: assets | 9 | 0 | 35.5 | 82.4 | 88.2 | 0.59 | 25,980 |
| mobile API: dashboard | 26–27 | 2 | 3,054.6 | 3,186.1 | 3,208.5 | 0.34 | 3,982 |
| mobile API: tickets | 9 | 0 | 29.8 | 82.8 | 87.5 | 0.63 | 21,398 |
| mobile API: assets | 8 | 0 | 28.6 | 71.9 | 75.0 | 0.49 | 14,480 |
| portal home (ticket list) | 27–28 | 3 | 5.5 | 388.6 | 447.8 | 1.65 | 94,354 |
| portal knowledge base | 19 | 0 | 4.1 | 60.9 | 63.4 | 0.30 | 5,087 |

What the large profile shows: the fixed endpoints stay flat from 100,000 to 500,000 tickets (ticket list 490 → 498 ms,
REST and mobile lists, wallboard queries). The pages that are still slow at this size are the open findings: the
documents list renders every document (2,010: 9.6 s, 89 MB per request, a 9 MB page; OPT-010), the dispatch board
(9.4 s, 50 MB; OPT-003), the mobile dashboard (3.2 s SQL; OPT-012), global search (1.2 s SQL, cause not profiled at this size),
and the website and WAN monitor lists, whose pages grow with the number of monitors (1.1-1.2 s, about 1.1 MB).

#### Enterprise profile (1,000 customers, 100,000 assets, 250 technicians, 1,000,000 tickets, 3,998,320 comments)

Built 2026-12-18 with `scripts/bench/endpoint_dataset.py --profile enterprise` (2.5 GB; migrations 35 min, data
about 55 min), then `ANALYZE`. **Before** = v3.17.911 code on a copy with the two new indexes dropped and `ANALYZE`
re-run, one warm run of the same 12 endpoints as the large profile (64 min: an old ticket list, search or global
search request takes 3-10 min); **after** = the merged branch, three warm runs of all 37 endpoints (7 min). Both ran
one after the other with the host otherwise idle (load average 0.3-1.2).

| Endpoint | Queries before → after | Duplicates | SQL ms before → after | SQL change | Median ms before → after | Peak MB before → after | Bytes before → after |
|---|---|---|---|---:|---|---|---|
| dashboard (superuser) | 14 → 14–15 | 0 → 0 | 505.0 → 523.9 | +4 % | 694.6 → 651.5 | 4.79 → 2.23 | 230,558 → 230,294 |
| ticket list | 43 → 24 | 0 → 0 | 178,113.0 → 12.2 | −100 % | 178,741.6 → 542.4 | 14.17 → 11.51 | 702,828 → 702,745 |
| ticket list (scoped L1) | 60 → 37 | 8 → 3 | 177,857.0 → 17.1 | −100 % | 178,513.9 → 595.2 | 13.56 → 9.84 | 662,368 → 661,940 |
| ticket search | 42 → 23–26 | 0 → 0 | 192,455.7 → 14.8 | −100 % | 193,676.1 → 597.0 | 13.26 → 11.08 | 704,821 → 704,544 |
| global search | 51 → 35 | 0 → 0 | 624,484.2 → 2,872.7 | −100 % | 624,946.1 → 3,139.9 | 4.46 → 1.88 | 169,251 → 168,960 |
| WAN monitors | 1488 → 12 | 477 → 0 | 155.0 → 10.1 | −94 % | 3,258.0 → 2,187.5 | 31.17 → 28.57 | 2,006,617 → 2,001,930 |
| wallboard data | 762 → 9 | 1 → 0 | 19,865.5 → 537.1 | −97 % | 20,529.8 → 620.0 | 1.38 → 1.75 | 9,215 → 9,232 |
| dispatch board | 39 → 42–46 | 4 → 4 | 7,995.0 → 2,552.3 | −68 % | 25,062.5 → 17,401.0 | 88.28 → 85.75 | 9,299,355 → 9,299,399 |
| API: assets | 108 → 9 | 0 → 0 | 451.4 → 129.1 | −71 % | 666.2 → 181.2 | 0.57 → 0.61 | 25,985 → 25,985 |
| mobile API: tickets | 9 → 9 | 0 → 0 | 6,903.6 → 60.3 | −99 % | 6,977.4 → 131.5 | 0.66 → 0.66 | 21,555 → 21,659 |
| mobile API: assets | 58 → 8 | 46 → 0 | 70.8 → 109.7 | +55 % | 171.7 → 163.9 | 0.51 → 0.52 | 14,651 → 14,651 |
| portal home (ticket list) | 28 → 27–28 | 3 → 3 | 6.2 → 6.6 | +6 % | 401.9 → 387.9 | 1.67 → 1.67 | 94,388 → 94,388 |

The dispatch board makes 3-7 more queries than before (42-46 against 39) for a third of the SQL time; the mobile
asset list's SQL time rose at both large sizes (+24 %, +55 %; 58 → 8 queries, wall time lower) and was not
investigated further (listed under remaining debt).

All 37 endpoints on the merged branch at this size:

| Endpoint | Queries | Duplicates | SQL ms | Median ms | P95 ms | Peak MB | Bytes |
|---|---:|---:|---:|---:|---:|---:|---:|
| login page | 6 | 0 | 0.6 | 12.1 | 14.3 | 0.34 | 4,441 |
| dashboard (scoped L1 tech) | 27–28 | 4 | 12.6 | 204.9 | 223.7 | 1.60 | 162,482 |
| dashboard (superuser) | 14–15 | 0 | 523.9 | 651.5 | 659.3 | 2.23 | 230,294 |
| dashboard figures refresh | 11 | 0 | 521.1 | 569.1 | 573.5 | 0.13 | 8,719 |
| dashboard map data | 18 | 0 | 24.4 | 556.3 | 942.1 | 7.35 | 902,811 |
| dashboard map data (scoped L1) | 26 | 1 | 15.7 | 79.5 | 82.4 | 0.17 | 1,527 |
| client list | 12 | 0 | 140.7 | 318.1 | 320.8 | 2.04 | 202,714 |
| client detail / Client 360 workspace | 65–66 | 0 | 356.6 | 594.2 | 597.2 | 2.23 | 215,738 |
| customer operations | 27 | 0 | 12.0 | 189.5 | 195.7 | 1.70 | 167,994 |
| ticket list | 24 | 0 | 12.2 | 542.4 | 1,001.8 | 11.51 | 702,745 |
| ticket list (scoped L1) | 37 | 3 | 17.1 | 595.2 | 603.1 | 9.84 | 661,940 |
| ticket search | 23–26 | 0 | 14.8 | 597.0 | 1,172.8 | 11.08 | 704,544 |
| ticket detail | 98 | 2 | 39.2 | 473.4 | 510.6 | 5.53 | 442,692 |
| ticket create form | 23 | 0 | 4.0 | 223.8 | 740.6 | 6.58 | 298,648 |
| global search | 35 | 0 | 2,872.7 | 3,139.9 | 3,183.8 | 1.88 | 168,960 |
| asset list | 23–29 | 0 | 334.9 | 1,536.8 | 1,540.5 | 41.20 | 361,515 |
| asset detail | 38 | 0 | 5.9 | 147.2 | 151.3 | 1.91 | 187,917 |
| documents list | 14–19 | 0 | 29.2 | 19,760.5 | 19,941.6 | 175.62 | 17,748,854 |
| knowledge base | 18 | 1 | 6.4 | 235.3 | 247.3 | 5.41 | 298,292 |
| vault list | 11 | 0 | 1.9 | 109.6 | 136.5 | 1.68 | 166,547 |
| website monitors | 11 | 0 | 2.2 | 2,253.3 | 2,289.9 | 23.29 | 2,260,101 |
| WAN monitors | 12 | 0 | 10.1 | 2,187.5 | 2,717.1 | 28.57 | 2,001,930 |
| reports index | 14 | 0 | 2.6 | 111.2 | 112.9 | 1.77 | 177,542 |
| PSA wallboard page | 9 | 0 | 1.8 | 97.9 | 99.6 | 1.64 | 161,267 |
| wallboard data | 9 | 0 | 537.1 | 620.0 | 645.7 | 1.75 | 9,232 |
| invoice list | 15 | 0 | 30.0 | 966.2 | 1,008.7 | 6.60 | 584,404 |
| invoice detail | 33 | 5 | 6.3 | 159.9 | 163.3 | 1.79 | 171,797 |
| quote detail | 27 | 2 | 4.0 | 131.6 | 156.9 | 1.73 | 169,925 |
| scheduling | 9 | 0 | 1.5 | 105.9 | 106.8 | 1.62 | 160,801 |
| dispatch board | 42–46 | 4 | 2,552.3 | 17,401.0 | 18,528.3 | 85.75 | 9,299,399 |
| API: organizations | 8 | 0 | 2.9 | 26.1 | 27.4 | 0.32 | 9,012 |
| API: assets | 9 | 0 | 129.1 | 181.2 | 185.0 | 0.61 | 25,985 |
| mobile API: dashboard | 26–27 | 2 | 7,029.9 | 7,228.6 | 7,237.6 | 0.54 | 4,003 |
| mobile API: tickets | 9 | 0 | 60.3 | 131.5 | 138.7 | 0.66 | 21,659 |
| mobile API: assets | 8 | 0 | 109.7 | 163.9 | 173.4 | 0.52 | 14,651 |
| portal home (ticket list) | 27–28 | 3 | 6.6 | 387.9 | 392.6 | 1.67 | 94,388 |
| portal knowledge base | 19 | 0 | 9.3 | 65.7 | 67.1 | 0.30 | 5,087 |

From 500,000 to 1,000,000 tickets the fixed ticket pages and API lists stay flat (ticket list 498 → 542 ms, 12 ms
SQL). What still grows with the data, all open findings: documents list 19.8 s and 176 MB per request (OPT-010),
dispatch board 17.4 s (OPT-003), mobile dashboard 7.0 s SQL (OPT-012), global search 2.9 s SQL, asset list 1.5 s
and 41 MB, dashboard figures 0.5 s SQL, website and WAN monitor lists 2.2 s.

Documents list after 153.13 (measured 2026-12-18 on the same enterprise copy, 4,010 documents, superuser, 5 warm
runs; the table above has 20): median 19,760.5 → 582.8 ms, P95 19,941.6 → 603.5 ms, cold 19,637.9 → 1,302.7 ms,
17 → 16 queries, SQL 29.2 → 7.4 ms, peak allocation 175.6 → 6.7 MB, page 17,748,854 → 622,327 B. The page now shows
100 documents, grouped as before; most of the remaining time is rendering those 100 in both the card and the table
view. The copy had the two 153.85 migrations applied first (nullable columns, no data change).

### Second pass (2026-12-20, roadmap 113.30 and 153.13)

Measured on a private copy of the same enterprise database (`/var/tmp/clientst0r-fin-perf/enterprise`, migrated to
this branch; only `core 0160` is new and does nothing on SQLite). **Before** = v3.17.912 (`git archive 0c2d64062`),
**after** = this branch, back to back, 3 warm runs each, with the host shared by other work (load average 18-26):
query counts, duplicates, bytes and peak memory are the reliable figures, wall times are indicative. Details and
methods: DATABASE.md DB-017 to DB-023.

| Endpoint | Queries before → after | Duplicates | SQL ms before → after | Median ms before → after | Peak MB before → after | Bytes before → after |
|---|---|---|---|---|---|---|
| dashboard (scoped L1 tech) | 27 → 20 | 4 → 0 | 9.7 → 7.2 | 259.5 → 277.7 | 1.61 → 1.61 | 162,480 → 162,480 |
| dashboard map data (scoped L1) | 26 → 22 | 1 → 0 | 13.4 → 14.7 | 105.6 → 108.6 | 0.17 → 0.17 | 1,527 → 1,527 |
| ticket list (scoped L1) | 37 → 31 | 3 → 0 | 25.7 → 22.6 | 890.9 → 1,243.9 (P95 1,687.7 → 1,326.2) | 10.54 → 9.83 | 662,260 → 662,260 |
| client detail / Client 360 workspace | 65 → 63 | 0 → 0 | 98.2 → 77.4 | 468.4 → 431.3 | 2.24 → 2.24 | 215,755 → 215,755 |
| dispatch board | 45 → 40 | 4 → 4 | 2,145.6 → 2,952.1 | 11,712.5 → 8,663.9 | 85.74 → 38.71 | 9,299,399 → 3,420,005 |
| mobile API: dashboard | 26 → 24 | 2 → 0 | 1,069.0 → 1,088.2 | 1,375.4 → 1,374.6 | 0.54 → 0.50 | 4,003 → 4,003 |
| global search (SQLite, unchanged path) | 35 → 35 | 0 → 0 | 4,655.8 → 4,634.7 | 5,138.6 → 5,015.1 | 1.88 → 1.88 | 168,960 → 168,960 |
| command palette `printer` (not a bench endpoint) | 18 → 18 | — | 46,530 → 2,046 | 46,755 → 2,246 | — | — |

The dispatch board's SQL figure differs between the two runs with the same statements (load); its remaining time is
`build` (about 4.9 s, a 20,000-row scan of open tickets) and rendering (about 4.2 s), cProfile on the same copy.

**MariaDB (113.30).** Local MariaDB 10.11.20 with a copy of the enterprise data (comments and time entries left
out), superuser in Global View, 3 warm runs, the same `measure()`:

| Request | No FULLTEXT index (icontains) | FULLTEXT indexes | + palette by key (DB-023) |
|---|---:|---:|---:|
| global search `printer` | 62,496 ms (SQL 61,693) | 9,922 ms (SQL 9,389) | — |
| global search `printer jam` / `vlan trunk` / `the server` / `dc01` | 75,714 / 14,873 / 88,694 / 12,471 ms | 6,980 / 6,577 / 6,463 / 6,380 ms | — |
| palette `printer` | 46,587 ms | 20,429 ms | 4,975 ms |
| palette `printer jam` / `vlan trunk` / `the server` / `dc01` | 47,416 / 18,177 / 51,183 / 12,167 ms | 14,150 / 11,893 / 12,264 / 11,813 ms | 3,783 / 3,600 / 3,643 / 3,663 ms |

Both paths return the same counts for these queries. Building the indexes on that copy took 95.5 s (tickets, subject
and description), 16.4 s (ticket subject), 4.8 s (assets) and 0.7 s (documents): migration 0160 holds those tables
for that long on an install of this size (MariaDB builds a FULLTEXT index in place but blocks writes to the table).
What remains on MariaDB is the whole-query substring match on ticket number and subject (a scan, kept because it also
finds text inside a word) and the per-group counts.

### Other measured results

| Area | Before | After | Method and evidence |
|---|---|---|---|
| Dashboard at 10,000 customers (superuser, Global View) | 1,043 ms, 30.2 MB peak | 194 ms, 2.2 MB | `scripts/bench/dashboard_bench.py`, 551 MB synthetic database, A/B on identical copies (DASHBOARD.md D-01) |
| Dashboard figures strip refresh (same) | 577 ms | 32 ms | D-01 |
| Client health widget (same) | 2,660 ms, 50.6 MB | 941 ms, 18.6 MB | D-05 |
| Dashboard schedule widget (same) | 1,140 ms (988 ms SQL) | 131 ms (33 ms SQL) | D-06 |
| Dashboard map data (same; superuser / technician) | 4,871 / 3,704 ms | 2,334 / 757 ms | D-02 (map still open, D-08) |
| Wallboard on-shift technicians (2,000 tickets, 110 technicians) | 332 queries | 4 queries | A/B in-process (DATABASE.md DB-002) |
| SLA trend by priority (13 weeks / daily) | 195 / 1,335 queries | 1 / 1 | DB-005 |
| REST API asset list (52 rows) | 159 queries | 10 | DB-004 |
| Ticket indexes (100,000 tickets): ticker / list page / closed today | 320 / 17.5 / 45 ms | 0.1 / 0.4 / < 0.1 ms | EXPLAIN QUERY PLAN and timing, DB-010 |
| Managed devices CSV, 5,000 devices (peak memory) | 54.79 MB | 3.76 MB | streamed export, RUNTIME.md EXP-02 |
| Audit log CSV, 5,000 rows (peak memory) | 5.9 MB | 1.8 MB | EXP-01 |
| Static bytes on pages that no longer load DataTables (16 pages keep it) | 1,637,469 B | 1,535,727 B (−6.2 %) | FRONTEND.md FE-14 |
| `core/help_views.py` | 2,977 lines, 241 KB | 529 lines + 13 templates; −661 lines in total | FE-1, byte-identical pages |

### Tests and coverage

| Metric | Before | After | Notes |
|---|---:|---:|---|
| Full local suite (SQLite, `manage.py test --parallel`) | 16,026 run, 0 failed (v3.17.911 release run) | 16,293 run, 0 failed, 22 skipped (2026-12-18, `226f2b705`, 48 min) | +267 tests run |
| Test methods added / removed by the program | — | 263 added, 0 removed | `git diff 2f7c6f931` counts 263 added `def test_` lines; the 4 removed ones are provider `test_connection` methods (not tests) merged in 153.51 |
| Regression tests that fail on the old code | — | one class per fixed defect, named in FINDINGS.md and the area registers | characterization tests pin unchanged behaviour (permissions, financial results, help pages, templates, monitoring JSON, exports) |
| Line coverage (CI, 4 shards, complete run) | 83.47 % (229,845 / 275,354 lines, 16,080 tests; run 50201805929 on `3be779ba1`: v3.17.911 + the coverage fixes, no optimization code) | 83.62 % (232,315 / 277,838 lines; 16,338 tests in 4 complete shards, 0 failed; run 50314852123 on `226f2b705`): +0.15 points, same `.coveragerc`, no file excluded | coverage ratchet stays report-only until the first complete run on main (docs/QUALITY_BASELINE.md) |
| MariaDB test run (CI, 8 shards) | passed on `3be779ba1` (run 50201809163) | passed: 16,341 tests in 8 shards, 0 failed, 44 skipped (MariaDB 10.11, run 50345993722 on `5475ba44b`). The first run (`226f2b705`) failed 6 shards: 9 tests read SQLite-specific SQL text or database keys, and the audit export did not bound memory on MariaDB (fixed, 153.82) | |
| Security workflow | — | every job passes (actionlint fixed in `d22615cb7`) except code scanning, which reads main's open py/bad-tag-filter alert (fixed on `dev/shellcheck-debt`, 117.162); install and upgrade run 50314864354 passed | |

### Not measured or NOT RUN

| Item | State |
|---|---|
| Large (500,000 tickets) and enterprise (1,000,000 tickets) benchmark profiles | large: RUN (above); enterprise: RUN (above) |
| Any benchmark on MariaDB | RUN for search only (113.30, second pass above: global search and palette on a local MariaDB 10.11.20 copy of the enterprise data); the 37-endpoint benchmark: NOT RUN on MariaDB |
| CPU consumption per request | NOT MEASURED (wall and SQL times only) |
| Throughput, concurrency, users per worker, gunicorn RSS under real traffic | NOT MEASURED (SIZING.md) |
| Report generation time (scheduled reports, PDF) | NOT MEASURED; report pages are covered only by query counts (DB-005, DB-006) |
| Browser rendering, transferred bytes with compression, Core Web Vitals | NOT MEASURED (FE-14 counts uncompressed static bytes) |
| Background jobs' duration and memory | NOT MEASURED |

No hardware requirement or capacity figure is derived from these results (SIZING.md says why).

**Process note.** While investigating DB-012 the production database file was opened once, read-only
(`mode=ro`), to read its planner statistics (`sqlite_stat1`); nothing was written and no customer data was copied
or recorded. All measurements use the disposable benchmark databases; it was not repeated.

## Changes completed

| Roadmap | Item | State |
|---|---|---|
| 153.1–153.5 | Code metrics, duplication measurement, endpoint benchmark harness with disposable-database guard, baseline and register, quality ratchet in CI | shipped |
| 153.10, 153.11, 153.14 | Wallboard in one aggregate, on-shift technicians without per-user queries, ticket date indexes (with the 0119 follow-up, DB-012, DB-013) | shipped |
| 153.12 | Wallboard conditional refresh | dropped with measurements (a poll is 9 queries) |
| 153.13 | Query review of frequently used pages: ticket list, ticket search, global search, REST and mobile lists, SLA trend, ticket aging, WAN monitors, documents and invoice lists (paginated), dispatch board open-ticket counts (psa 0120), mobile dashboard and Client 360 ticket indexes (psa 0121) | partial (open: dispatch board rendering, Client 360 per-section counts, scoped-technician reads) |
| 153.20 | Dashboard client-side refresh review | shipped |
| 152.78, 152.79 | Dashboard server time at 10,000 customers (Phase 152 follow-up) | 152.79 shipped, 152.78 partial (map) |
| 153.30–153.32 | Shared line-total and rounding helpers; financial characterization tests; line totals without rounding | 153.30/153.32 shipped, 153.31 partial |
| 153.40 | Legacy permission definitions consolidated | shipped |
| 153.50–153.54 | AI providers, integration providers, monitoring API consolidated; 21 obsolete files removed; dependency check | shipped |
| 153.60–153.63 | Help pages in templates, shared form/detail templates, static assets loaded where used, defects found (global process creation, editor console logging) | shipped |
| 153.70, 153.72 | `psa/views.py` split into 28 modules; ticket detail query count | shipped |
| 153.71 | Other modules over 2,000 lines | partial (7 of 14 candidates split) |
| 153.80, 153.81, 153.83 | Cache boundary review, background task review, sizing from measurements | shipped |
| 153.82 | Streaming exports | shipped (audit log, managed devices; the rest in 153.86) |
| 153.84 | Rate limits, AI counters and the integration retry lock shared and atomic across workers (`core/shared_counter.py`) | shipped |
| 153.85 | Background task defects: RUN-07, 09, 11, 12 fixed; RUN-08, 10, 13 as the owner accepted | complete |
| 153.86 | Audit JSON and mileage CSV streamed, payroll CSV without per-row queries (RUNTIME.md EXP-03 to EXP-05) | shipped |
| 153.87 | Plan review of unbounded ticket reads: 7 report and executive reads unordered (DB-014) | shipped |

## Files reorganized

- `psa/views.py` (13,383 lines) → `psa/views/` package of 28 modules (largest 1,269). Every name stays importable
  from `psa.views`; `mock.patch('psa.views.X')` still reaches the submodules (DECOMPOSITION.md).
- `reports/views.py`, `integrations/views.py`, `core/settings_views.py`, `docs/views.py`, `core/views.py`,
  `accounts/views.py`, `assets/views.py` → packages of the same name (DECOMPOSITION_MODULES.md), names and URL names
  unchanged.
- `core/help_views.py` → 529 lines plus 13 help templates under `templates/core/help/content/`.
- Not split (left with reasons in DECOMPOSITION_MODULES.md): `psa/models.py`, `core/models.py`,
  `integrations/models.py`, `assets/models.py` (models files: migration state and app labels stay untouched),
  `core/dashboard_widgets.py`, `core/navigation.py`, `vault/views.py`.

## Duplicate implementations consolidated

| What | Before | After | Characterization evidence |
|---|---|---|---|
| Legacy permission definitions (simple roles, system templates, MSP sample roles, "can write" list) | 207 + 844 + 262 lines of repeated construction, 4 copies of the write list | data definitions + 6 / 2 / 6 lines of construction, 1 list | `accounts/tests_permission_snapshot.py::PermissionSnapshotTests`: effective permissions of every role and template identical (294 cases) |
| Line totals (quote, invoice, contract bundle, requisition, purchase order lines; reconciliation) | 5 implementations, 3 rounding rules | `core.money.line_total` (Decimal, ROUND_HALF_UP) | `psa/tests/test_financial_characterization.py`, `psa/tests/test_financial_fixes.py` |
| Rounding helpers (`_money`, `money`, `_q2` × 3) | 5 copies | `core.money.money`, `quantize_cents` | `::RoundingHelperTests` |
| AI provider request/response handling | 930-line module, cloud providers 513 lines | 710 / 297 | `docs/tests_llm_providers.py` |
| Monitoring JSON API validation and responses | 1,005 lines, 242 duplicated | 740, 26 | `monitoring/tests_api_views_contract.py::MonitoringApiContractTests` (exact JSON) |
| Network controller views, RMM OS mapping, accounting reconciliation | 2 × 16-entry tables; per-provider copies | 1 shared table; shared helpers | `integrations/tests_network_views_contract.py`, `tests_rmm_os_mapping.py`, `tests_accounting_reconcile_contract.py` |
| Help page markup and illustrations | 666 duplicated lines in Python | 0 (28 in templates) | `core/tests/test_help_characterization.py` (byte-identical pages) |
| Near-duplicate form and detail templates (6 pairs) | 5,716 lines | 5,120 | `core/tests/test_template_pairs.py::TemplatePairsCharacterizationTests` |

## Performance improvements verified

Each fix has a regression test that fails on the old code or pins a query count that does not grow with rows; the
tests are named in FINDINGS.md and the area registers. Measured improvements are those in the tables above; no
improvement in this report is estimated.

## Security implications

- **No permission expansion.** Effective permissions of every role and template are pinned by a snapshot
  (`PermissionSnapshotTests`); the authorization inventory regenerated after the psa split is identical to the one
  before it (3,562 endpoints, same classifications and object checks; DECOMPOSITION.md).
- **Fixed during the program** (all with regression tests, CACHING.md, RUNTIME.md, PROVIDERS_AND_DEAD_CODE.md):
  the executive "Critical customer issues" card was cached under a key without the security-alerts permission, so a
  viewer without it could be served the incidents cached for one with it for up to 300 s (CACHE-01); notification
  counts and the integration strip used a per-process permission generation (CACHE-02/03); AI daily caps counted per
  worker (CACHE-04); the browser extension's verification nonce did not survive a different worker (CACHE-05); AI
  provider error texts could include the API key (P-50b); the document editor logged up to 200 characters of the
  document body to the browser console (153.63); autopay could charge twice after a timeout (RUN-02).
- **Vault**: no decrypted secret in any shared cache (CACHING.md); no vault code path changed except the extension
  nonce storage.
- **Scanner exceptions added**: one bandit B108 entry for the benchmark guard's `/var/tmp` root
  (`scripts/bench/bench_profiles.py`, expires 2027-06-18) and two gitleaks fingerprints for moved placeholder text
  (`.gitleaksignore`, with reasons). No suppression of a production finding.

## Database changes and migration requirements

- Six migrations. Indexes: `psa/migrations/0118_ticket_date_indexes.py` adds Ticket `created_at` and
  `closed_at` indexes; `psa/migrations/0119_ticket_closed_at_partial_index.py` replaces the `closed_at` index with a
  partial one (`closed_at IS NOT NULL`, DB-012). On MariaDB, which has no partial indexes, Django creates no
  `closed_at` index (system check W037 at migrate), so MariaDB gets the `created_at` index only. No data change, both
  reversible. Measured on the medium benchmark copy (100,000 tickets, SQLite): `migrate` including Django start-up
  13.8 s for 0118, 17.6 s for both; not measured on MariaDB or on a production-size copy.
  One more index (153.13): `psa` 0120 `psa_ticket_assignee_open_idx` (assigned_to, status, closed_at), then
  `ANALYZE` of that index on SQLite (0.2 s); 1.7 s to build at 1,000,000 tickets, migrate 22.5 s with Django
  start-up; not timed on MariaDB. Reversible (drops the index and its statistics row).
  Two more (153.13): `psa` 0121 `psa_ticket_updated_at_idx` (updated_at) and `psa_ticket_org_status_idx`
  (organization, status), analyzed on SQLite the same way; about 1.4 s each to build, migrate 26.3 s with Django
  start-up at 1,000,000 tickets; not timed on MariaDB. The ticket table now has three more indexes than at the start
  of 153.13; each ticket write updates them (not measured).
  Two nullable columns (153.85): `docs` 0024 `Document.review_reminder_sent_at` and `integrations` 0054
  `PSAConnection.sync_lock_until`, both `AddField` without a default: one `ALTER TABLE ... ADD COLUMN ... NULL` each on
  SQLite (`sqlmigrate`, no table rebuild); a plain `ADD COLUMN` on MariaDB, not timed there. Reversible.
  Second pass (113.30): `core` 0160 `search_fulltext_mysql` adds six InnoDB FULLTEXT indexes on MariaDB / MySQL only
  (nothing on SQLite, where FTS5 tables exist already). Timed on the local MariaDB copy of the enterprise data: about
  118 s in all, 95.5 s of it the ticket (subject, description) index; writes to the table being indexed wait meanwhile.
  Not in Django's model state (raw `ALTER TABLE`); reversible (drops the six indexes). Non-atomic (DDL commits).
- No other model, field or table change; no historical migration edited.

## Installation and upgrade implications

- New optional setting `EMAIL_TIMEOUT` (seconds, default 30): SMTP sends that used no timeout now give up after
  30 s. Documented in `.env.example`.
- No new dependency, no new service, no new required configuration.

**Behaviour changes for the release notes** (all deliberate, tested):

- Contract bundle, requisition and purchase order line totals round half up to the cent like quote and invoice lines
  (FIN-03, FIN-04): a total that ended on an exact half cent can differ by one cent from before.
- Autopay: a timeout, connection error or provider 5xx keeps the attempt open (`outcome_unknown`) and the next run
  re-sends it with the same idempotency key for up to 23 h, then leaves it for staff, instead of starting a new
  charge (RUN-02).
- Scheduled reports: one refused recipient no longer re-sends the report to every recipient already served
  (RUN-03).
- Audit log (CSV and JSON), managed-devices and mileage CSV exports stream (same content, `StreamingHttpResponse`), reading rows in chunks
  of 500 by key, so memory stays bounded on MariaDB as well (1 + rows/500 queries).
- Global process creation works (it returned an error, 153.63).
- A fire-once workflow rule whose action fails is not run again (it used to repeat its earlier actions at every
  tick until the hourly limit); the error is shown on the rule (153.85).
- KB review reminders list an article at most once every 7 days (153.85).
- The documents list shows 100 documents per page (with First / Previous / Next / Last); column sorting in the
  table view sorts within the page; "select all" for the bulk action selects the page (153.13).
- AI (Anthropic and MiniMax Coding): a rate-limited (429) or dropped call is no longer retried by the SDK; the error
  is shown and the user retries. The API key test gives up after 40 s, the property URL import after 280 s (was up to
  30 minutes with SDK defaults).
- Contract documents: new drafts and versions total the rounded lines (a document total can differ by a cent from
  before, now always equal to the lines shown); issued and signed versions are unchanged.
- Tiered prices: billing unchanged (quantity × shown unit price); a warning shows the band total when it differs.
- GraphQL: anonymous `__schema` / `__type` queries are refused ("Introspection requires sign-in") unless DEBUG.
- The invoice list shows 50 invoices per page with First / Previous / Next / Last; before, it showed the newest 200
  and older invoices were reachable only by search or filters (153.13).
- Background jobs (153.85): the breach, security and Python dependency scans run from `clientst0r-scheduler-long`;
  oneshot jobs stop after 6 h. New installs do not enable the `monitor` and `breach-scan` timers (the scheduler runs
  both). Existing native installs get the same at the update from the root helper: the long-scan unit is installed
  and enabled, drop-ins are added next to the units, and the kept timers do nothing while the scheduler runs
  their job. This reaches production at the first signed release that carries it.
- The Connect, API access, ONLYOFFICE callback and CSP report rate limits are counted by all workers together
  (153.84): each limit is now the configured number, where before every worker counted on its own (the
  effective limit was the configured one times the worker count).

## Remaining technical debt

- **Open findings** (FINDINGS.md): dispatch board build and render (OPT-003: its open-ticket counts are fixed, DB-015,
  and the page is 3.4 MB instead of 9.3 MB, DB-021; about 8.7 s per request remain at the enterprise size, `build`
  complexity 183), Client 360 one count per panel (OPT-008, 63 queries),   complexity (OPT-021: max 183, 2,674 functions over 10), long functions (OPT-022: 64 over 150 lines), the
  `office/providers` import cycle (OPT-028).
- **Modules over 2,000 lines**: 7 (four models files, `core/dashboard_widgets.py`, `core/navigation.py`,
  `vault/views.py`), 153.71.
- **Planned follow-ups**: financial items FIN-07 to FIN-20 that are open (FINANCIAL.md).
- **Not investigated**: the mobile asset list's SQL time rose at the large and enterprise sizes (23 → 29 ms, 71 →
  110 ms) although it makes 8 queries instead of 58 and answers faster; the dispatch board and global search grow with the
  data (enterprise figures above).
- **Accepted ratchet increase**: `complexity_over_10` 2,674 against the 2,671 baseline, from four functions that
  gained branches in the 153.81 fixes (`scripts/quality/quality-reasons.json`, review by 2027-03-31).
- **MariaDB**: the program's measurements are SQLite only; on MariaDB the `closed_at` index does not exist (DB-012).
  The MariaDB CI run found exports that were not bounded there (`QuerySet.iterator` is buffered by the driver; fixed
  in `f3d52bc10`) and nine tests that read SQLite-specific SQL text (fixed in `787e29f28`, `5475ba44b`).

## Outstanding blockers

- The security workflow's code-scanning gate fails on every branch until main's open py/bad-tag-filter alert
  (`scripts/ci/scanner_exceptions_doc.py`) is fixed on main; the fix is on `dev/shellcheck-debt` (117.162).
- Release: owner approval is required to merge `dev/opt-base` (and `dev/coverage-complete`, `dev/shellcheck-debt`,
  `dev/remove-domain-models`) to main.

## Decisions needed from the owner

Decided 2026-12-19 ("accept recs"):
- GraphQL: anonymous schema introspection is refused outside DEBUG (`api.graphql.middleware.AuthenticationMiddleware`
  wired in; it was written but never configured, so an anonymous POST returned the schema). The placeholder
  permission and logging middlewares beside it were removed. Signed-in users still introspect.
- Kept: `core/secrets_management.py` (documented developer import path), `licensing/costing.py` (tested helper), the
  three operator commands (support tools). C-53 closed.
- Anthropic SDK: no SDK retries; connect 10 s and the whole attempt within 280 s, for every Anthropic client
  (providers, the API key test at 30 s, the property URL importer, which used the SDK defaults of 600 s and 2
  retries). P-50c done.
- `tblib`: not added. It only makes tracebacks from parallel test workers readable (a serial run already shows them)
  and would be a new locked dependency.
- Background tasks (RUNTIME.md RUN-08, RUN-10, RUN-13): accepted 2026-12-18 and done (6h start timeouts, the
  installer no longer enables the duplicate timers, long scans in `clientst0r-scheduler-long`); existing installs
  adopt them at the update through the root helper (docs/SYSTEMD_SANDBOXING.md). The 6h limit is not from measured
  run lengths.

- FIN-09 (contract documents): totals are the sum of the rounded lines, as on invoices and quotes; issued and
  signed versions keep their frozen totals. FIN-10 (tiered prices): a line bills quantity × the unit price shown;
  where the bands total differs, the price picker and ticket charge form say so.

Still open:
- Release: the behaviour changes listed above need to be in the release notes; merging dev/opt-base with
  dev/shellcheck-debt and dev/remove-domain-models.

## Recommended future improvements (untested recommendations)

These are not measured; they are where the measurements point.

- Dispatch board: build the board from narrower values and paginate or virtualize columns (OPT-003); at the enterprise
  size it still takes 8.3 s and 86 MB per request, most of it building and rendering a 9.3 MB page.
- Global KB and portal article lists: page them like the documents list if article counts grow (they group every
  article).
- Mobile dashboard: the P1 count (priority join) is now its largest statement (OPT-012 fixed, 0.98 s at 1,000,000);
  one conditional aggregate for the four tiles was measured slower (DB-019).
- Client 360: defer the panels below the fold (OPT-008; two counts merged in DB-018).
- Search on MariaDB: the whole-query substring scan over ticket number and subject is most of the remaining 6-10 s at
  1,000,000 tickets (DB-022).
- Run the benchmark on MariaDB and on the large profile before any capacity statement (SIZING.md).

## Rollback

- The program changes code only, plus two index migrations (0118, 0119). To roll back after a release: install the previous
  release from Settings → Updates (or check out its tag), then `python manage.py migrate psa 0117` to drop the
  new indexes (optional: the indexes do no harm to the older code).
- Single changes can be reverted per workstream merge commit (list below); every workstream is a separate merge on
  `dev/opt-base`.

## Commit references

| Commit | What |
|---|---|
| `2f7c6f931` | Phase 153 roadmap (the "before" of every measurement) |
| `a51494d9c`, `56509abc4`, `0be0c8395`, `e4e44e0ef` | 153.40 permission definitions (characterization snapshot first) |
| `1e9e3969a` | merge `dev/opt-finance` (153.30–153.32) |
| `4042d2936`, `d65d31131` | merge `dev/opt-frontend` (153.60–153.62); 153.63 defects |
| `d1594229b` | merge `dev/opt-baseline` (153.1–153.5) |
| `9bc287b29` | merge `dev/opt-dashboard` (152.78, 152.79, 153.20) |
| `848439cb3` | scanner findings of the integration run |
| `48c03cb5b` | merge `dev/opt-db` (153.10–153.14) |
| `69be7e26d` | merge `dev/opt-providers` (153.50–153.54) |
| `cfce25ac9`, `a68ff6d94` | template snapshot fix for MariaDB; scanner exceptions page |
| `42063c974` | merge `dev/opt-runtime` (153.80–153.86) |
| `bab3ecae7`, `c2886b8c6` | merge `dev/opt-modules` (153.71); accepted complexity increase |
| `083d3163f` | merge `dev/opt-psa-views` (153.70, 153.72) |
| `64036a2f2` | merge fallout: `EMAIL_TIMEOUT` documented, cache inventory paths |
| `7a83dbcaa`, `8d9148653` | DB-012 (partial `closed_at` index, psa 0119), DB-013 (unordered SLA forecast), found by the A/B |
| `5a38702b1` | merge `dev/coverage-complete` (test runner, CI shards, coverage reference; 117.154) |
| `a6b304aee`, `226f2b705` | findings register; 153.87 planned |
| the commit after `de75df8d2` | DB-014 (153.87): unbounded ordered ticket reads in reports and executive cards, from a whole-suite SQL capture |
| `d22615cb7` | actionlint findings in `coverage.yml` from the merge |
| `787e29f28`, `f3d52bc10`, `5475ba44b` | MariaDB: quoted-identifier test filters, key-chunked exports (153.82), snapshot keys |

## Overall readiness assessment

**Ready for the owner's review, not yet for release without it.** The work is on `dev/opt-base`, integrated with
`dev/coverage-complete`; nothing is on main.

- Verified: full local suite (16,293, 0 failures), CI coverage shards (16,338, 0 failures), install and upgrade,
  migration check, authorization inventory, development status, the security jobs except code scanning (main's
  alert), the MariaDB suite (16,341 tests, 0 failures).
- Measured: the before/after tables above (SQLite only).
- Not verified: anything on MariaDB beyond the test suite; behaviour under concurrent load; browser rendering.
- Before a release: the owner's decisions above, the release notes' behaviour changes, and the code-scanning fix
  (`dev/shellcheck-debt`) on main first or in the same release. Migration 0119 runs after 0118 (dependency order).

## Area documents

[BASELINE.md](BASELINE.md) (method, environment, baseline benchmark), [FINDINGS.md](FINDINGS.md) (register),
[DATABASE.md](DATABASE.md), [DASHBOARD.md](DASHBOARD.md), [FINANCIAL.md](FINANCIAL.md),
[PERMISSIONS.md](PERMISSIONS.md), [PROVIDERS_AND_DEAD_CODE.md](PROVIDERS_AND_DEAD_CODE.md),
[FRONTEND.md](FRONTEND.md), [DECOMPOSITION.md](DECOMPOSITION.md), [DECOMPOSITION_MODULES.md](DECOMPOSITION_MODULES.md),
[CACHING.md](CACHING.md), [RUNTIME.md](RUNTIME.md), [SIZING.md](SIZING.md).
