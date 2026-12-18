# Deployment sizing from measurements (153.83)

Workstream W5 of the Platform optimization program (roadmap Phase 153). This page states only what was measured,
where and how. It gives **no hardware requirement, no user or request capacity and no throughput figure**: none of
those was measured. Everything not measured is listed as NOT RUN at the end.

Sources: [BASELINE.md](BASELINE.md) (commit `2f7c6f931`, before the Phase 153 fixes), [DATABASE.md](DATABASE.md),
[DASHBOARD.md](DASHBOARD.md), [CACHING.md](CACHING.md), [RUNTIME.md](RUNTIME.md), and a re-run of the endpoint
benchmark for this page (below).

## How the measurements were taken

- One Django process, in-process test client, one request at a time (`scripts/bench/endpoint_bench.py`,
  `scripts/demo/demo_settings.py`: DEBUG off, LocMem cache, cached templates; 2FA, lockout and IP firewall
  middleware removed). Not gunicorn, not concurrent, no network, TLS, reverse proxy or static files.
- SQLite 3.45.1 file databases built by `scripts/bench/endpoint_dataset.py` (synthetic, fixed seed) and
  `scripts/bench/dashboard_dataset.py`; Python 3.12.3, Django 6.0.11.
- Host: shared development VM, 40 vCPUs, 31.3 GB RAM, busy with other work (load average 5-82 during the runs).
  **Query counts, SQL time, response bytes and Python peak allocation are the reliable figures; wall times are
  indicative** and only compared within one run.
- "Peak MB" is the tracemalloc peak of Python allocations for one request, not the process size.

## Data sizes (measured)

| Dataset | Customers | Assets | Tickets | Other | SQLite file |
|---|---:|---:|---:|---|---:|
| small | 25 | 500 | 10,000 (39,973 comments, 15,070 time entries) | 370 RMM devices, 300 invoices | 46.2 MB (built in 50 s) |
| medium | 100 | 5,000 | 100,000 (400,557 comments, 150,374 time entries) | 3,684 RMM devices, 1,200 invoices | 262.7 MB (built in 7 min 16 s) |
| dashboard | 10,000 | — | 60,000 | 14,763 sites, 28,592 RMM devices, 10,000 health snapshots | 551 MB |

Roughly 2.6 KB of database per ticket with its comments and time entries at both ticket profiles (46.2 MB /
10,000; 262.7 MB / 100,000) — a property of the synthetic data (comment and entry counts per ticket are fixed by the
generator), not a forecast for real data.

## Process memory (measured for this page)

`/usr/bin/time -v` around the endpoint benchmark, which serves all 37 pages and APIs in one process (cold run,
3 warm runs and one tracemalloc run each), at commit `cb82c7be7`:

| Dataset | Maximum resident set size | Wall time of the whole run | Load average (start → end) |
|---|---:|---:|---|
| small | 346,560 KB (338 MiB) | 1 min 39 s | 8.1 → 5.2 |
| medium | 364,952 KB (356 MiB) | 2 min 54 s | 7.6 → 19.1 |

This is one process that also ran the benchmark harness, the test client and tracemalloc, so it is an upper bound
for one application worker serving these pages, not a measurement of a gunicorn worker. The shipped unit
(`deploy/clientst0r-gunicorn.service`) starts 4 workers with a 300 s timeout; their combined size was not measured.
Each worker keeps its own LocMem cache (up to 10,000 entries, CACHING.md), so cache memory is per worker.

## Per-request cost after the Phase 153 fixes (measured)

Small profile, re-run 2026-12-18 at commit `cb82c7be7`, 3 warm runs (median); the baseline column is BASELINE.md
(20 warm runs, commit `2f7c6f931`):

| Endpoint | Queries | SQL ms (baseline) | SQL ms | Peak MB | Response bytes | Median ms (indicative) |
|---|---:|---:|---:|---:|---:|---:|
| ticket list | 24 | 2,324 | 11.9 | 9.36 | 597,421 | 585 |
| ticket search | 23 | 1,493 | 11.8 | 9.36 | 596,635 | 560 |
| global search | 35 | 2,904 | 43.3 | 1.83 | 169,206 | 297 |
| wallboard data (polled) | 9 | 296 | 12.2 | 0.14 | 1,685 | 58 |
| ticket detail | 102 | 51 | 17.1 | 2.70 | 261,926 | 393 |
| dispatch board | 40 | 117 | 126.3 | 20.09 | 1,740,726 | 1,866 |
| documents list | 14 | 4.8 | 2.7 | 6.14 | 620,641 | 577 |
| invoice list | 15 | 7.2 | 11.2 | 5.72 | 529,992 | 1,459 |
| dashboard (superuser) | 14 | 11.1 | 10.7 | 2.24 | 230,567 | 144 |
| API: assets | 9 | 66.1 | 6.1 | 0.56 | 25,570 | 95 |
| mobile API: dashboard | 26 | 103 | 87.1 | 0.24 | 3,899 | 217 |
| portal home (ticket list) | 27 | 16.1 | 21.6 | 1.66 | 93,929 | 774 |

Medium profile, same run conditions (3 warm runs, commit `cb82c7be7`); baseline BASELINE.md (7 warm runs):

| Endpoint | Queries | SQL ms (baseline) | SQL ms | Peak MB | Response bytes | Median ms (indicative) |
|---|---:|---:|---:|---:|---:|---:|
| ticket list | 24 | 21,720 | 21.5 | 8.93 | 606,731 | 977 |
| ticket search | 23 | 21,160 | 25.5 | 10.47 | 607,446 | 1,157 |
| global search | 35 | 33,644 | 403.5 | 1.83 | 168,415 | 794 |
| wallboard data (polled) | 9 | 2,529 | 88.8 | 0.25 | 2,303 | 136 |
| ticket detail | 80 | 50.1 | 31.6 | 2.34 | 217,386 | 560 |
| dispatch board | 40 | 1,040 | 871.9 | 32.06 | 2,921,553 | 4,246 |
| documents list | 14 | 6.6 | 6.1 | 19.13 | 1,936,037 | 3,297 |
| invoice list | 15 | 11.5 | 9.4 | 5.79 | 534,814 | 1,237 |
| dashboard (superuser) | 14 | 112.0 | 113.5 | 2.24 | 230,577 | 329 |
| API: assets | 9 | 62.9 | 11.6 | 0.57 | 25,820 | 89 |
| mobile API: dashboard | 26 | 822.7 | 970.6 | 0.24 | 3,948 | 1,082 |
| mobile API: tickets | 9 | 748.4 | 10.6 | 0.61 | 21,442 | 76 |
| portal home (ticket list) | 27 | 12.7 | 14.8 | 1.68 | 94,160 | 685 |

From small to medium (10× the tickets, 10× the assets, 4× the customers) the resident size of the benchmark process
grew from 338 to 356 MiB; the per-request peaks that grow are those of pages that render more rows (documents list
6.1 → 19.1 MB, dispatch board 20.1 → 32.1 MB). The mobile dashboard's SQL time still grows with tickets (OPT-012).
Full per-endpoint results: `/var/tmp/clientst0r-opt-bench-w5/{small,medium}/bench.json` (disposable copies, not
committed).

What these figures support:

- After DB-007 / DB-008 the ticket list, ticket search and global search no longer spend seconds in SQL at
  100,000 tickets (DATABASE.md: ticket list SQL 21,720 → 25.9 ms, global search 33,644 → 273 ms, medium profile).
- The pages with the largest per-request Python allocation are the dispatch board (20 MB small, 32 MB medium in the
  baseline; OPT-003 open), the ticket list (about 9-10 MB) and the documents and invoice lists (6 MB small, 19 MB for
  documents at medium; OPT-010 open). They grow with the rows shown, so memory per worker depends on which pages are
  used, not only on the number of users.
- At 10,000 customers the dashboard's per-request allocation fell from 30.2 to 2.2 MB and the client health widget's
  from 50.6 to 18.6 MB (DASHBOARD.md D-01, D-05); map data still takes 0.8-2.3 s per refresh at that size (D-02, D-08).
- A managed-devices CSV of 5,000 devices peaked at 54.8 MB before 153.82 and 3.8 MB after; the audit log CSV of
  5,000 rows 5.9 → 1.8 MB (RUNTIME.md EXP-01/02).
- With SQLite there is one writer at a time (`busy_timeout` 20 s in `config/settings.py`); a long write (a large
  migration, an import) makes other writers wait. The time a given migration holds the lock was not measured here.

## NOT RUN / not measured

| Item | State |
|---|---|
| MariaDB (any profile) | NOT RUN: no local server; the CI MariaDB job runs the regression tests only, not the benchmark |
| large profile (500 customers, 25,000 assets, 500,000 tickets) | NOT RUN |
| enterprise profile (1,000 customers, 100,000 assets, 1,000,000 tickets) | NOT RUN |
| Concurrency, throughput (requests per second), number of users or technicians per worker | NOT MEASURED |
| gunicorn worker RSS under real traffic, total memory of 4 workers | NOT MEASURED (upper bound of one benchmark process only, above) |
| CPU per request on a quiet machine | NOT MEASURED (shared host under load) |
| Disk I/O, database growth over time, backup size and duration | NOT MEASURED |
| Network, TLS, reverse proxy, static file delivery, browser rendering | NOT MEASURED |
| Background jobs' duration and memory (RMM / PSA sync, breach scan, reports) | NOT MEASURED |
| Redis or any shared cache backend | NOT RUN (the shipped configuration uses LocMem plus a file cache for counters) |

No minimum or recommended CPU, RAM or disk figure is given here because none follows from these measurements.

## How to repeat

```
python scripts/bench/endpoint_dataset.py /var/tmp/<dir>/bench.sqlite3 --profile small
/usr/bin/time -v python scripts/bench/endpoint_bench.py /var/tmp/<dir>/bench.sqlite3 --disposable-db --runs 3 \
    --json /var/tmp/<dir>/bench.json
```
