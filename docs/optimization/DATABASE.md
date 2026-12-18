# Database performance: reports, wallboard and frequently used pages

Workstream W2 of the Platform optimization program (roadmap Phase 153: 153.10-153.14). Register rows use the
`DB-NNN` series and name the program-wide `OPT-NNN` finding they close where there is one
([FINDINGS.md](FINDINGS.md), on branch `dev/opt-baseline`). Nothing below is estimated: every figure was measured
as stated, and what was not measured says so.

## Method

Three measurement methods, named in each row:

- **bench** — `scripts/bench/endpoint_bench.py` (153.3, branch `dev/opt-baseline`) on private copies of the
  disposable synthetic databases (`/var/tmp/clientst0r-opt-bench-w2/{small,medium}/bench.sqlite3`, copied with the
  SQLite backup API from the baseline's `/var/tmp/clientst0r-opt-bench/`): small = 25 customers, 500 assets,
  10,000 tickets, 39,973 comments; medium = 100 customers, 5,000 assets, 100,000 tickets. In-process test client,
  `scripts/demo/demo_settings.py`, cached template loader, warm median of 3-7 runs, SQL time = sum of statement
  times (median run). "Before" is either the baseline's figure (FINDINGS.md, commit `2f7c6f931`) or an A/B run
  of the previous code on the same copy minutes apart; the row says which. After the index migration (DB-010) the
  copies were migrated to `psa 0118`.
- **A/B in-process** — a throw-away test module (not committed) that runs the previous and the new
  implementation alternately in the same process on the same test data, `CaptureQueriesContext` for the query
  count and `time.perf_counter` over N calls (median).
- **test** — the committed regression test's own query counts.

The host is a shared 40-vCPU VM that was under heavy load from other work during most runs (load average 4-65):
**query counts and SQL statement times are the reliable figures; wall times are indicative** and only compared
within one A/B pair. SQLite 3.45.1, Django 6.0.11, Python 3.12.3. MariaDB: not measured (no local server); the
CI MariaDB job runs the regression tests.

## Register

| ID | Component | File | Description | Severity | Impact | Solution | Status | Baseline | Updated | % change | Test evidence | Commit | Limitations |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| DB-001 (OPT-007, 153.10) | Wallboard data (polled every 30 s per board) | `reports/views.py` `wallboard_data` | Six COUNT queries over every visible ticket; "opened / closed today" filtered on a per-row timezone cast (`django_datetime_cast_date`) no index can serve | Medium | Every open wallboard, every poll | Two conditional aggregations, each over the rows it counts: the open tickets (4 counts) and the tickets created or closed today (2 counts) by an instant range on the stored value (`_on_local_day`, bounds verified to be the first instants of the local day, date lookup as fallback). One aggregation over every ticket was measured first (236 ms at 100,000 tickets) and replaced by the two bounded ones (45 + 6 ms) | fixed | bench small (baseline): 27 queries, SQL 296 ms, median 363 ms; medium (baseline): 87 queries, SQL 2,529 ms, median 2,667 ms | bench small: 9 queries, SQL 11.6 ms, median 53 ms; medium: 9 queries, SQL 73.6 ms, median 123 ms | queries −67 % / −90 %; SQL −96 % / −97 % | `reports/tests_wallboard_perf.py::WallboardDataCharacterizationTests`, `::WallboardDataQueryTests`, `::LocalDayBoundsTests` | `03a853cf4`, `6f357501e` | 9 queries include session, user and permission reads of the request |
| DB-002 (OPT-007, 153.11) | Wallboard on-shift technicians | `reports/views.py` `wallboard_data`, `accounts/models.py` `UserProfile.is_working_now` | Profile and working hours read per technician (2-3 queries each) | Medium | Grows with the number of technicians | `select_related('profile')` + `prefetch_related('resourcing_working_hours')`; `is_working_now` answers from prefetched rows with the same rule (no rows = always on, rows on other days only = off, inclusive window) | fixed | A/B in-process (view only, no middleware): 200 tickets / 30 technicians 92 queries, 162 ms; 2,000 tickets / 110 technicians 332 queries, 556 ms | same data: 4 queries, 41 ms; 4 queries, 122 ms (measured with the one-aggregation version of DB-001) | −96 % / −99 % queries | `reports/tests_wallboard_perf.py::WallboardDataQueryTests` (flat with +12 technicians; old code 76 → 112) | `03a853cf4` | Other callers of `is_working_now` (capacity, GPS) keep the per-user queries unless they prefetch |
| DB-003 (153.12) | Wallboard conditional refresh | `reports/views.py` `wallboard_data` | ETag / 304 on unchanged data, considered | Low | — | Not done: after DB-001/002 a poll costs 9 queries and 11.6 ms SQL (small) / 73.6 ms (medium); a signature that stays exact would need the same scans (open tickets, today's range, technicians' working hours) plus a time bucket, because SLA overdue, "minutes ago", "as of" and on-shift change with the clock, not with the data. The page shows "as of" from each response, so a 304 would show a stale time as current | wontfix | — | — | — | — | — | Revisit only if a poll measures above ~100 ms SQL |
| DB-004 (OPT-006, 153.13) | REST API lists | `api/views.py` `AssetViewSet`, `ContactViewSet`, `DocumentViewSet`, `PasswordViewSet` | Each serialized row read its customer (`organization_name`), assets / documents / passwords also their tags and creator; documents for a customer user also the author's profile | Medium | Integrations and scripts | `select_related('organization', 'created_by'[__profile])`, `prefetch_related('tags')` on the viewset querysets (passwords: list action only) | fixed | A/B in-process (test client), 7 / 52 rows: superuser assets 28 / 159 queries, contacts 16 / 59, documents 36 / 159, passwords 40 / 126; customer user documents 41 / 215. 52 rows: assets 367 ms, documents 313 ms | same: assets 10 / 10, contacts 9 / 9, documents 10 / 10, passwords 27 / 27; customer documents 16 / 16. 52 rows: assets 198 ms, documents 187 ms | −94 % (assets, 52 rows); −92 % customer documents | `api/tests_query_growth.py::APIListQueriesDoNotGrowWithRowsTests` | `549437987` | The baseline's 108 queries on the bench were not re-measured with the bench |
| DB-005 (153.13) | SLA trend by priority (SLA trends page, executive scorecard, wallboard widget, executive provider) | `reports/queries.py` `sla_trend_by_priority` | Three COUNT queries per bucket and priority: 3 × 5 × buckets | Medium | Report pages; grows with the date range | One query grouped by priority and local creation date (`TruncDate`, same timezone as the `__date` filters), bucketed in Python | fixed | A/B in-process, 135 tickets, 2026-01-05..2026-04-03: week 195 queries 370 ms, day 1,335 queries 2,612 ms, month 60 queries 119 ms | week 1 query 11.9 ms, day 1 query 15.9 ms, month 1 query 13.9 ms | −99.5 % / −99.9 % / −98 % queries | `reports/tests_sla_trend_queries.py::SLATrendByPriorityTests` (previous implementation as oracle) | `aafd6e59e` | |
| DB-006 (153.13) | Ticket aging report | `reports/views.py` `ticket_aging_report` | Per age bucket a count, a priority list and a recount of every open ticket (15 queries over the open tickets) | Low | Report page | One `values_list('priority__code', 'created_at')`, bucketed with the same half-open ranges | fixed | A/B (test client, file swap) ~300 / ~3,000 open tickets: 27 queries, 249 / 266 ms | 13 queries, 215 / 244 ms | −52 % queries | `reports/tests_ticket_aging_queries.py::TicketAgingReportTests` | `d6d256ae5` | The 200-row aged list still renders full rows |
| DB-007 (OPT-001, 153.13) | Ticket list and ticket search | `psa/views.py` `ticket_list` (`_ticket_page`) | The latest staff / customer comment of each ticket (correlated subqueries) were computed for every ticket matching the filters before sorting and cutting the 200-row page | High | Every ticket list and ticket search | Pick the page by primary key with the same filters and ordering (a subquery runs only where a filter or the sort needs it), then read only those rows with every column | fixed | bench small (A/B, same copy): list SQL 1,642 ms, median 2,469 ms; L1 SQL 1,565 ms; search SQL 970 ms. medium (baseline): list SQL 21,720 ms, median 22,783 ms; search 21,943 ms median | bench small: list SQL 20.8 ms, median 811 ms; L1 32.7 ms; search 23.9 ms. medium: list SQL 25.9 ms, median 792 ms; search SQL 24.1 ms, median 836 ms | SQL −98.7 % (small) / −99.9 % (medium) | `psa/tests/test_ticket_list_page.py::TicketListPageTests` | `8316ef454`, `07c754390` | One more query (22 → 23). Rows that tie on every sort key (same `created_at`) had no defined order before and still have none; the page shows the first query's order |
| DB-008 (OPT-002, 153.13) | Global search (ticket results) and bm25 relevance (ranked tickets, documents, assets) | `core/search_views.py` `global_search` (`take`), `core/search_ranking.py` `Bm25Relevance`, `core/paging.py` | Two causes, measured on the medium copy with the exact statement: (1) selected with its `select_related` joins, SQLite nested the joins (priorities × queues × customers) around every matching ticket: 18.6 s for the statement without any relevance column; (2) the bm25 relevance was a correlated subquery that ran the whole FTS5 MATCH again for every candidate (33.9 s with it, 19.4 s with a materialized MATCH) | High | Every global search | The ticket page's keys are picked first with the same filters and ORDER BY and no joins (`core.paging.page_by_pk`, also used by DB-007), then 10 rows are read whole; the MATCH behind bm25 is materialized once per statement (`WITH m AS MATERIALIZED`), the correlated form kept for SQLite < 3.35 | fixed | bench small (A/B, same copy): SQL 1,162 ms, median 1,504 ms, 33 queries; medium (baseline): SQL 33,644 ms, median 34,068 ms, 38 queries | bench small: SQL 39.6 ms, median 297 ms, 34 queries; medium: SQL 273 ms, median 534 ms, 34 queries | SQL −96.6 % (small) / −99.2 % (medium) | `core/tests/test_search_ticket_page.py::GlobalSearchTicketPageTests`, `core/tests/test_search_bm25_materialized.py::Bm25MaterializedTests` | `07c754390` | One more query (the page's keys). bm25 change is SQLite only (MariaDB ranks by word hits, unchanged). Equal-relevance ties: as DB-007 |
| DB-009 (OPT-005, OPT-009, 153.13) | Mobile asset list; WAN monitor list | `api_mobile/views_assets.py` `asset_list_view`; `monitoring/views.py` `wan_monitor_list` | Customer read per asset row; in the global view the location filter read each location's customer | Medium | Mobile asset tab; monitoring list (grows with locations) | `select_related('organization')` | fixed | bench A/B (same copy): mobile assets small 58 queries (47 duplicate), SQL 20.7 ms; medium 58 (49), SQL 9.8 ms. WAN monitors small 49 queries (13 duplicate), SQL 5.8 ms; medium 160 (49), SQL 17.4 ms, median 445 ms | mobile assets 8 queries (0 duplicate), SQL 2.1 / 5.2 ms. WAN monitors 11 / 11 queries (0 duplicate), SQL 2.2 / 2.6 ms, median 308 ms (medium) | queries −86 % (mobile), −78 % / −93 % (WAN) | `api_mobile/tests_query_growth.py::MobileAssetListQueriesDoNotGrowTests`, `monitoring/tests_query_growth.py::WANListQueriesDoNotGrowTests` | `8a0712c4e` | |
| DB-010 (153.14) | Ticket indexes | `psa/models.py` `Ticket.Meta.indexes`, `psa/migrations/0118_ticket_date_indexes.py` | EXPLAIN QUERY PLAN (SQLite, medium copy): newest tickets without a customer filter (`ORDER BY created_at DESC LIMIT 5` wallboard ticker, `LIMIT 200` ticket list page) used `USE TEMP B-TREE FOR ORDER BY` over every ticket; `closed_at` range (closed today) was `SCAN t` | Medium | Wallboard polls, ticket list default sort | `Index(created_at)` `psa_ticket_created_at_idx`, `Index(closed_at)` `psa_ticket_closed_at_idx`; AddIndex only, reversible (`sqlmigrate --backwards` = two DROP INDEX), `makemigrations --check` clean | fixed | raw SQL on the medium copy: ticker 320 ms, list page 17.5 ms, closed-today range 45 ms | ticker 0.1 ms, list page 0.4 ms, closed-today range < 0.1 ms (`SCAN t USING INDEX`, `SEARCH ... closed_at>? AND closed_at<?`) | −99.9 % / −98 % / −99.9 % | `reports/tests_wallboard_perf.py::TicketDateIndexPlanTests`; the plans in this row | `1d254faea` | MariaDB plans not run locally; the same ORDER BY ... LIMIT and range shapes are what a single-column B-tree serves there. `created_at` ranges were already served on SQLite by a skip-scan of `(priority_id, created_at)`; no index was added for that alone |

## Reviewed, no change needed (153.13)

Query counts at two sizes (5 and 20 extra tickets, assets, contacts, comments per customer; superuser and an MSP
technician; `CaptureQueriesContext`, warm second request), probe not committed:

| Endpoint | Queries (superuser / technician) | Grows with rows |
|---|---|---|
| Ticket list, `view=all`, `q=` search | 21-24 | no |
| Ticket detail (with 20 comments) | 80 / 82 | no (high constant, OPT-004) |
| My Work | 41 / 52 | no in the comment probe; +1 between 5 and 20 tickets in the asset/contact probe (not pursued) |
| Client detail / Client 360 workspace, Client 360 tabs | 61 / 56; 13 / 18 | no |
| Asset list, asset detail | 22-26; 32-36 | no |
| Global search | 39-41 | no (time: DB-008) |
| Reports home, PSA reports list, client health, analytics, generated / scheduled lists, dashboards list, KPI, operational metrics, trends, asset lifecycle, SLA forecast, wallboards list | 8-30 | no |
| Mobile API: tickets, organizations, dashboard, KB, vault, assignable users | 5-13 | no |
| REST API: organizations, tags | 10-11 | no |
| Portal: ticket list, ticket detail, status, KB, vault, request catalog, agreements | 19-38 | no |

## Open findings (not fixed here)

- **Configurable wallboard page** (`reports/views.py` `wallboard_view`): one data query per widget (17 → 32
  queries for 5 → 20 widgets). Each widget has its own data source and parameters; identical sources could share
  one read per request. Not changed.
- **Duplicate statements**: ticket aging had 5 identical counts (fixed, DB-006); the executive scorecard reads the
  same invoices, time entries and contracts twice (finance queries, left to the finance workstream); client
  health reads the organization list twice; the portal ticket detail reads the system settings row 4 times and
  the portal list reads the status page row twice.
- **Ticket detail** 80-102 queries (OPT-004), **dispatch board** rendering (OPT-003), **Client 360** per-section
  counts (OPT-008), **documents / invoice lists** page size (OPT-010), **scoped technician** repeated scope reads
  (OPT-011), **mobile dashboard / ticket list** SQL growth (OPT-012): not addressed in this workstream.
- `api_mobile/views_field_ops.py` and `resourcing/models.py` repeat the working-hours rule with per-user queries.
