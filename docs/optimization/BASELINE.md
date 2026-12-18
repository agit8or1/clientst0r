# Optimization baseline

Roadmap 153.1-153.5. The measured starting point of the Platform optimization program (Phase 153): code metrics and
duplication of the whole repository, and endpoint measurements on disposable synthetic databases. Every later
change in [FINDINGS.md](FINDINGS.md) is compared with these figures, measured the same way. Nothing here is
estimated; what was not measured says so.

## Environment

| | |
|---|---|
| Commit | `2f7c6f931443473bea913c7838c447136de3f75b` (v3.17.911 plus the Phase 153 roadmap); the tooling commits of branch `dev/opt-baseline` do not change application code |
| Date | 2026-12-17 |
| Application | Clientst0r 3.17.911 |
| Python / Django | Python 3.12.3, Django 6.0.11 |
| Database | SQLite 3.45.1 (file database, rollback journal, `ANALYZE` run after generation). MariaDB: **not measured** |
| Settings | `scripts/demo/demo_settings.py`: DEBUG off, throwaway keys, LocMem cache, cached template loader (as in production); the 2FA enforcement, login lockout and IP firewall middleware are removed, so their cost is not included |
| Server model | In-process Django test client, one process, one request at a time. Production runs gunicorn with 4 workers (`deploy/clientst0r-gunicorn.service`); worker count, network, TLS, the reverse proxy and static files are not part of these figures |
| Machine | Shared development VM: 40 vCPUs (QEMU Virtual CPU 2.5+), 31.3 GB RAM, Linux 6.8.0, x86_64 |
| Load | The host was busy with other work during every run: load average between 8 and 82 on 40 vCPUs (recorded per run in `baseline-bench.json`, `meta.load_average_start/end`). The benchmark ran under `nice -n 10` |

## Code metrics (153.1, 153.2)

`python3 scripts/quality/code_metrics.py --json docs/optimization/baseline-metrics.json --markdown docs/optimization/baseline-metrics.md`
— standard library only, over the files git tracks; deterministic (the same tree gives byte-identical output; the
serial and parallel runs were compared). Runtime: 15-22 s on 40 vCPUs (parallel by file), 40 s with `--jobs 4`
(about what a GitHub runner has), about 140 s of CPU in total. Full report: [baseline-metrics.md](baseline-metrics.md).
The categories, the complexity rule, the import-graph rule and the duplication rules are documented in the script's
docstring (rules version 1).

### Lines by category

| Category | Files | Physical lines | Blank | Comment | Statements | Functions | Classes |
|---|---:|---:|---:|---:|---:|---:|---:|
| Production Python | 2,089 | 513,939 | 68,567 | 19,042 | 263,025 | 21,630 | 3,772 |
| Tests | 860 | 263,003 | 34,517 | 6,256 | 184,418 | 22,422 | 4,004 |
| Migrations | 874 | 46,820 | 4,603 | 933 | 5,577 | 156 | 820 |
| Templates | 1,629 | 137,843 | 7,304 | 1,813 | | | |
| JavaScript | 79 | 17,462 | 1,144 | 1,502 | | | |
| CSS | 121 | 16,583 | 1,237 | 1,452 | | | |
| Documentation | 279 | 148,051 | 21,370 | 0 | | | |
| Tooling scripts (`scripts/`) | 172 | 48,673 | 4,475 | 1,610 | 17,444 | 1,020 | 69 |
| Seed data and fixtures | 85 | 45,983 | 5,644 | 367 | (Python parts counted in the JSON) | | |
| Vendored third-party | 64 | 1,535 | 201 | 95 | | | |
| Generated | 13 | 8,888 | 1 | 453 | | | |
| Static assets (binary; SVG lines counted) | 722 | 234 | 19 | 0 | | | |
| Other (workflows, shell, units, config) | 188 | 29,940 | 2,295 | 1,821 | | | |
| **Total** | **7,175** | **1,278,954** | | | | | |

Minified vendored files are one line each, so "vendored" understates their size (bytes are in the JSON).

### Complexity, size and imports (production Python)

| Figure | Value |
|---|---|
| Functions | 21,630 |
| Cyclomatic complexity | average 5.28, max 183 (`psa/dispatch_board.py:373` `build`); 2,677 above 10, 711 above 20 |
| Function length | 74 over 150 lines, 483 over 75; longest `accounts/models.py:1598` `RoleTemplate.get_or_create_system_templates` (1,153 lines) |
| Modules | 17 over 2,000 lines, 45 over 1,000; largest `psa/views.py` (13,383 lines), `psa/models.py` (9,474), `reports/views.py` (5,166), `integrations/views.py` (5,057) |
| Import graph | 2,089 modules, 3,649 module-level edges (11,492 deferred in-function or TYPE_CHECKING imports excluded); **1 import-time cycle** (`office.providers` ↔ `office.providers.collabora` / `onlyoffice`); app level: 3 cycles, the largest through 22 apps |

### Duplication

Exact (normalised 6-line windows; blank, comment and trivial lines dropped; production code only):

| Language | Files | Significant lines | Duplicated lines | % | Groups |
|---|---:|---:|---:|---:|---:|
| Python | 2,089 | 404,495 | 10,630 | 2.63 | 646 |
| Templates | 1,629 | 93,082 | 5,604 | 6.02 | 311 |
| JavaScript | 79 | 13,639 | 108 | 0.79 | 7 |
| CSS | 121 | 13,435 | 707 | 5.26 | 29 |
| **Combined** | 3,918 | 524,651 | 17,049 | **3.25** | 993 |

Structural: **84 groups** of functions with the same abstracted AST (at least 5 statements). The largest groups and
the files with most duplicated lines are in [baseline-metrics.md](baseline-metrics.md) and seeded as OPT-023 to
OPT-027 in the register.

## Endpoint benchmark (153.3)

### Method

1. `scripts/bench/endpoint_dataset.py <new db under /var/tmp> --profile <name>` builds the database from a migrated
   template: the scale generator (`scripts/ux/seed_scale.py`), the dashboard extras
   (`scripts/bench/dashboard_dataset.py`), a portal user, and memberships of one all-customer technician in every
   customer (the mobile API lists member customers only). Fixed seeds. It writes the marker `<db>.bench.json`.
2. `scripts/bench/endpoint_bench.py <db> --disposable-db --runs N --merge-into docs/optimization/baseline-bench.json`
   refuses any database without the flag, outside /var/tmp or the temporary directory (TMPDIR), named `db.sqlite3` or without the
   marker; outbound connections are refused for the whole run; DRF throttles are switched off.
3. Per endpoint: **cold** = caches cleared and connections closed, then the first request (includes the first
   compilation of templates and the SQLite page cache of a new connection); **warm** = N further requests: median,
   P95 and P99 by nearest rank (below 100 runs P99 is the slowest run), SQL query count of the last run (a range when
   it varied between runs, e.g. cache refreshes), duplicate queries (identical SQL and parameters repeated in one
   request), SQL time (perf_counter around every statement, median), the three slowest statements (added after the
   baseline runs: for the small profile they come from a targeted re-run quoted in FINDINGS.md); then one request
   under tracemalloc for the peak Python allocation; payload = bytes of the response body.

**Variance.** With the host under load from other work, wall times varied between repeated runs of the same endpoint
by up to a factor of 3-4 (for example the portal home: 2,180 ms median in the full run, 525 ms in a re-run of five
endpoints minutes later; the ticket list 3,420 ms then 1,997 ms). Query counts, duplicate queries, payload and peak
memory were identical across runs; statement times varied by about ±40 %. Compare wall times only with a re-run
under the same conditions, ideally both runs back to back.

### Profiles

| Profile | Customers | Assets | Technicians | Tickets | Other records | State |
|---|---:|---:|---:|---:|---|---|
| small | 25 | 500 | 5 | 10,000 (39,973 comments, 15,070 time entries) | 38 sites, 100 contacts, 370 RMM devices, 110 documents, 100 vault entries, 300 invoices, 25 quotes | run, 20 warm runs (46 MB database, built in 50 s) |
| medium | 100 | 5,000 | 25 | 100,000 (400,557 comments, 150,374 time entries) | 149 sites, 400 contacts, 3,684 RMM devices, 410 documents, 400 vault entries, 1,200 invoices, 100 quotes | run, 7 warm runs (263 MB database, built in 7 min 16 s) |
| large | 500 | 25,000 | 100 | 500,000 | | **NOT RUN**: defined; at the medium profile one ticket-list request already takes about 20 s and global search 34 s, and both grow linearly with tickets (OPT-001, OPT-002), so the large run is left until those are fixed |
| enterprise | 1,000 | 100,000 | 250 | 1,000,000 | | **NOT RUN**: SQLite file and generation time out of scope for this host |

### Small profile (20 warm runs)

| Endpoint | Viewer | Status | Median ms | P95 ms | P99 ms | Cold ms | Queries | Dup. queries | SQL ms | Peak MB | Bytes |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| login page | anon | 200 | 30.2 | 36.4 | 36.5 | 742.7 | 6 | 0 | 2.13 | 0.34 | 4,441 |
| dashboard (scoped L1 tech) | l1 | 200 | 377.0 | 459.6 | 468.9 | 1,215.0 | 30–31 | 4 | 12.52 | 1.85 | 187,028 |
| dashboard (superuser) | super | 200 | 305.5 | 408.2 | 607.3 | 727.4 | 13–14 | 0 | 11.05 | 2.28 | 230,531 |
| dashboard figures refresh | super | 200 | 129.3 | 170.9 | 203.1 | 588.3 | 11 | 0 | 10.38 | 0.13 | 8,694 |
| dashboard map data | super | 200 | 163.4 | 289.4 | 303.2 | 282.6 | 18 | 0 | 6.56 | 0.26 | 23,638 |
| dashboard map data (scoped L1) | l1 | 200 | 192.9 | 301.4 | 440.8 | 299.0 | 26–28 | 1 | 11.05 | 0.16 | 2,653 |
| client list | super | 200 | 383.4 | 535.7 | 541.4 | 690.6 | 11 | 0 | 5.47 | 2.08 | 201,723 |
| client detail / Client 360 workspace | super_org | 200 | 497.2 | 594.3 | 604.0 | 1,515.6 | 64–65 | 0 | 28.51 | 2.27 | 215,970 |
| customer operations | super_org | 200 | 392.1 | 488.4 | 517.0 | 576.2 | 26 | 0 | 9.69 | 1.75 | 167,388 |
| ticket list | super | 200 | 3,419.7 | 4,059.3 | 4,235.6 | 4,575.2 | 25–40 | 0 | 2,324.21 | 10.34 | 597,477 |
| ticket list (scoped L1) | l1 | 200 | 3,923.4 | 9,663.0 | 10,173.0 | 3,075.8 | 47–60 | 8 | 2,327.98 | 9.07 | 556,676 |
| ticket search | super | 200 | 2,903.2 | 5,488.4 | 6,761.4 | 3,037.0 | 21–42 | 0 | 1,493.18 | 9.35 | 596,911 |
| ticket detail | super_org | 200 | 1,287.9 | 1,843.9 | 2,663.4 | 3,214.8 | 102–102 | 6 | 50.62 | 2.79 | 262,178 |
| ticket create form | super_org | 200 | 302.6 | 445.9 | 573.5 | 640.5 | 22 | 0 | 7.46 | 1.95 | 173,698 |
| global search | super | 200 | 4,672.6 | 6,706.9 | 7,059.9 | 3,239.9 | 33–47 | 0 | 2,903.54 | 1.9 | 169,470 |
| asset list | super | 200 | 878.7 | 1,078.4 | 1,091.2 | 1,038.5 | 22 | 0 | 11.12 | 2.91 | 261,525 |
| asset detail | super_org | 200 | 352.4 | 437.7 | 509.2 | 890.0 | 37 | 0 | 11.75 | 1.96 | 188,509 |
| documents list | super | 200 | 1,259.8 | 1,475.2 | 2,206.0 | 1,665.9 | 13–16 | 0 | 4.84 | 6.21 | 620,631 |
| knowledge base | super | 200 | 312.7 | 350.5 | 354.9 | 638.1 | 17–20 | 2 | 5.15 | 2.13 | 193,811 |
| vault list | super_org | 200 | 223.2 | 269.9 | 277.1 | 454.9 | 10 | 0 | 3.05 | 1.72 | 166,535 |
| website monitors | super | 200 | 422.3 | 465.1 | 468.3 | 700.7 | 10 | 0 | 3.76 | 2.25 | 216,934 |
| WAN monitors | super | 200 | 392.1 | 421.7 | 433.1 | 453.4 | 49–52 | 13 | 12.6 | 2.29 | 199,652 |
| reports index | super | 200 | 183.1 | 226.8 | 238.3 | 377.7 | 13 | 0 | 3.19 | 1.82 | 177,804 |
| PSA wallboard page | super | 200 | 154.8 | 205.8 | 207.6 | 280.0 | 8 | 0 | 2.33 | 1.68 | 161,529 |
| wallboard data | super | 200 | 362.6 | 526.3 | 529.4 | 502.3 | 27 | 1 | 295.93 | 0.15 | 1,664 |
| invoice list | super | 200 | 1,465.6 | 1,725.5 | 1,791.7 | 2,411.6 | 15–17 | 0 | 7.2 | 5.79 | 530,256 |
| invoice detail | super | 200 | 347.6 | 414.5 | 563.3 | 770.7 | 32–35 | 5 | 13.33 | 1.88 | 172,059 |
| quote detail | super | 200 | 257.7 | 322.4 | 344.9 | 646.8 | 26–27 | 2 | 8.89 | 1.8 | 170,187 |
| scheduling | super | 200 | 204.4 | 242.2 | 295.7 | 471.4 | 8 | 0 | 2.61 | 1.68 | 161,063 |
| dispatch board | super | 200 | 3,823.3 | 7,195.4 | 7,405.2 | 2,487.5 | 42–53 | 4 | 117.48 | 19.85 | 1,732,190 |
| API: organizations | super | 200 | 77.9 | 294.8 | 313.8 | 312.3 | 8 | 0 | 3.17 | 0.19 | 4,674 |
| API: assets | super | 200 | 1,345.7 | 2,141.5 | 2,242.3 | 1,759.8 | 108–112 | 25 | 66.07 | 0.49 | 25,570 |
| mobile API: dashboard | mobile | 200 | 285.4 | 507.2 | 634.1 | 1,265.7 | 26 | 2 | 103.34 | 0.23 | 3,899 |
| mobile API: tickets | mobile | 200 | 217.7 | 468.9 | 601.3 | 498.2 | 9–10 | 0 | 85.13 | 0.6 | 21,068 |
| mobile API: assets | mobile | 200 | 375.7 | 700.3 | 782.6 | 428.9 | 58–59 | 47 | 19.72 | 0.45 | 14,670 |
| portal home (ticket list) | portal | 200 | 2,180.1 | 4,759.3 | 6,238.9 | 2,505.5 | 27–28 | 3 | 16.14 | 1.65 | 93,931 |
| portal knowledge base | portal | 200 | 305.6 | 550.3 | 1,216.0 | 615.0 | 19–22 | 0 | 18.78 | 0.29 | 5,087 |

### Medium profile (7 warm runs)

Same commit; run after the small profile, load average 72 at the start falling to 8 at the end (20 min 53 s).
The ticket detail page measures a different ticket than in the small profile (the newest ticket of the first
customer), so its query count is not comparable across profiles.

| Endpoint | Viewer | Status | Median ms | P95 ms | P99 ms | Cold ms | Queries | Dup. queries | SQL ms | Peak MB | Bytes |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| login page | anon | 200 | 45.5 | 107.9 | 107.9 | 3,310.1 | 6 | 0 | 1.82 | 0.34 | 4,441 |
| dashboard (scoped L1 tech) | l1 | 200 | 633.6 | 896.9 | 896.9 | 6,103.1 | 26–27 | 4 | 32.43 | 1.84 | 162,784 |
| dashboard (superuser) | super | 200 | 483.2 | 645.6 | 645.6 | 11,011.3 | 13–14 | 0 | 112.01 | 2.48 | 230,541 |
| dashboard figures refresh | super | 200 | 157.7 | 197.3 | 197.3 | 493.9 | 11 | 0 | 95.08 | 0.13 | 8,703 |
| dashboard map data | super | 200 | 225.7 | 240.6 | 240.6 | 495.8 | 18 | 0 | 7.7 | 0.8 | 92,496 |
| dashboard map data (scoped L1) | l1 | 200 | 107.0 | 127.7 | 127.7 | 285.2 | 26 | 1 | 12.16 | 0.16 | 1,546 |
| client list | super | 200 | 271.6 | 293.9 | 293.9 | 614.1 | 11 | 0 | 13.13 | 2.28 | 202,100 |
| client detail / Client 360 workspace | super_org | 200 | 809.3 | 1,124.9 | 1,124.9 | 2,059.8 | 64–65 | 0 | 451.23 | 2.47 | 216,016 |
| customer operations | super_org | 200 | 257.9 | 392.7 | 392.7 | 705.9 | 26 | 0 | 11.93 | 1.94 | 167,389 |
| ticket list | super | 200 | 22,782.7 | 37,637.7 | 37,637.7 | 59,096.5 | 26–40 | 0 | 21,719.92 | 9.53 | 605,444 |
| ticket list (scoped L1) | l1 | 200 | 19,905.7 | 21,222.6 | 21,222.6 | 20,687.0 | 44–54 | 3 | 19,217.33 | 10.4 | 564,661 |
| ticket search | super | 200 | 21,942.8 | 22,875.1 | 22,875.1 | 25,496.9 | 21–42 | 0 | 21,159.69 | 9.91 | 607,673 |
| ticket detail | super_org | 200 | 575.6 | 600.0 | 600.0 | 1,669.9 | 79 | 2 | 50.09 | 2.58 | 217,649 |
| ticket create form | super_org | 200 | 177.8 | 190.5 | 190.5 | 358.5 | 22 | 0 | 9.55 | 2.54 | 186,527 |
| global search | super | 200 | 34,067.7 | 39,006.8 | 39,006.8 | 35,160.6 | 38–51 | 0 | 33,643.77 | 2.09 | 168,681 |
| asset list | super | 200 | 476.7 | 527.5 | 527.5 | 897.9 | 22 | 0 | 24.57 | 3.29 | 269,259 |
| asset detail | super_org | 200 | 246.7 | 271.7 | 271.7 | 637.5 | 37 | 0 | 15.0 | 2.15 | 188,548 |
| documents list | super | 200 | 3,802.7 | 4,583.5 | 4,583.5 | 4,178.8 | 13–16 | 0 | 6.55 | 19.37 | 1,936,027 |
| knowledge base | super | 200 | 201.4 | 208.9 | 208.9 | 404.4 | 17 | 2 | 4.65 | 2.59 | 201,890 |
| vault list | super_org | 200 | 155.2 | 162.1 | 162.1 | 383.1 | 10 | 0 | 2.51 | 1.91 | 166,536 |
| website monitors | super | 200 | 579.4 | 1,251.4 | 1,251.4 | 662.3 | 10 | 0 | 3.39 | 4.1 | 374,028 |
| WAN monitors | super | 200 | 870.8 | 928.8 | 928.8 | 898.2 | 160–163 | 49 | 60.72 | 4.4 | 326,886 |
| reports index | super | 200 | 177.5 | 196.0 | 196.0 | 379.2 | 13 | 0 | 4.26 | 2.02 | 177,805 |
| PSA wallboard page | super | 200 | 151.7 | 159.7 | 159.7 | 314.2 | 8 | 0 | 3.0 | 1.87 | 161,530 |
| wallboard data | super | 200 | 2,667.4 | 2,724.9 | 2,724.9 | 2,882.0 | 87–90 | 1 | 2,529.18 | 0.24 | 2,301 |
| invoice list | super | 200 | 1,118.1 | 1,217.6 | 1,217.6 | 1,414.3 | 14 | 0 | 11.45 | 6.04 | 535,078 |
| invoice detail | super | 200 | 264.0 | 300.6 | 300.6 | 594.0 | 32 | 5 | 16.17 | 2.03 | 172,060 |
| quote detail | super | 200 | 218.2 | 240.3 | 240.3 | 518.4 | 26 | 2 | 9.29 | 1.99 | 170,188 |
| scheduling | super | 200 | 174.9 | 207.8 | 207.8 | 321.9 | 8 | 0 | 3.92 | 1.87 | 161,064 |
| dispatch board | super | 200 | 4,364.7 | 4,847.4 | 4,847.4 | 5,566.5 | 41–42 | 4 | 1,040.08 | 32.31 | 2,921,817 |
| API: organizations | super | 200 | 34.8 | 39.2 | 39.2 | 159.5 | 8 | 0 | 3.66 | 0.25 | 9,139 |
| API: assets | super | 200 | 390.1 | 455.1 | 455.1 | 527.7 | 108 | 0 | 62.91 | 0.49 | 25,820 |
| mobile API: dashboard | mobile | 200 | 939.3 | 1,021.5 | 1,021.5 | 1,144.9 | 26–27 | 2 | 822.71 | 0.24 | 3,948 |
| mobile API: tickets | mobile | 200 | 818.4 | 865.2 | 865.2 | 942.1 | 9 | 0 | 748.44 | 0.6 | 21,468 |
| mobile API: assets | mobile | 200 | 172.3 | 177.9 | 177.9 | 256.1 | 58 | 49 | 21.63 | 0.46 | 14,927 |
| portal home (ticket list) | portal | 200 | 566.6 | 1,221.0 | 1,221.0 | 777.0 | 27–28 | 3 | 12.74 | 1.78 | 94,162 |
| portal knowledge base | portal | 200 | 110.6 | 117.9 | 117.9 | 187.1 | 19 | 0 | 13.2 | 0.3 | 5,087 |

## Reproducing

```bash
P=/home/administrator/venv/bin/python   # any environment with the requirements installed
nice -n 10 $P scripts/bench/endpoint_dataset.py /var/tmp/clientst0r-opt-bench/small/bench.sqlite3 --profile small
nice -n 10 $P scripts/bench/endpoint_bench.py /var/tmp/clientst0r-opt-bench/small/bench.sqlite3 --disposable-db \
    --runs 20 --json /var/tmp/clientst0r-opt-bench/small/bench.json --merge-into docs/optimization/baseline-bench.json
python3 scripts/quality/code_metrics.py --json docs/optimization/baseline-metrics.json \
    --markdown docs/optimization/baseline-metrics.md
python3 scripts/quality/quality_ratchet.py     # compare this checkout with the recorded quality baseline
```

`--only "ticket list,global search"` limits a run to some endpoints (by label substring), for before/after
comparisons of one finding.
