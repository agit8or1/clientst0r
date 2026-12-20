# Dashboard optimization register (Phase 153, workstream W3)

Findings of the dashboard performance review that follows Phase 152's pass (152.70–152.77): roadmap 152.78 (server
time at 10,000 customers), 152.79 (rendered pages list every switchable customer) and 153.20 (client-side refresh).

## Method

- **Dataset**: the isolated 10,000-customer SQLite database made by `scripts/bench/dashboard_dataset.py` (10,000
  customers, 14,763 sites, 60,000 tickets, 28,592 RMM devices, 10,000 health snapshots, 551 MB), copied fresh for
  each run. Never the installation database.
- **Runs**: `scripts/bench/dashboard_bench.py --runs 5 --widget-runs 5`: the page cold once (caches cleared) and 5
  warm runs, each widget and endpoint 5 warm runs; the figures below are warm medians. "Before" is the base commit
  (2f7c6f931, v3.17.911 + roadmap) run immediately before "after" on an identical copy, so both saw the same
  machine conditions.
- **Machine**: 40 cores shared with other work; load average 4–8 during the final runs. Repeated runs of unchanged
  code varied by about ±30 % (for example superuser one-customer Needs attention 170 ms before vs 312 ms after,
  code unchanged), so changes smaller than that are not claimed.
- **Profiling**: cProfile of single requests and per-query wall time (`connection.execute_wrapper`), on a separate
  copy of the dataset.
- **Correctness**: the health, Needs attention and schedule fragments, the map data and the figures of five viewers
  (superuser and scoped technician in Global View and in one customer, a technician reaching every customer), with
  the clock fixed, are byte-identical before and after (30 of 30 responses), plus the navbar switcher markup.

## Register

| ID | Component | File | Description | Severity | Impact | Solution | Status | Baseline | Updated | % change | Test evidence | Commit | Limitations |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D-01 | Every templated page (context processor) | core/context_processors.py, core/client_switcher.py | `organization_context` loaded every customer the user may switch to as a list on each request that renders a template; the switcher shows ten | High | Every page; ~0.5–0.8 s and ~28 MB per request at 10,000 customers | Lazy `AuthorizedOrganizations` over the same queryset: first 11 rows + COUNT for the switcher, recents checked by id, full list only when iterated | Fixed (152.79) | Page 1,043 ms, 30.2 MB peak (superuser, Global View); strip refresh 577 ms | Page 194 ms, 2.2 MB; strip 32 ms | −81 % page, −94 % strip | core/tests/test_switchable_customers.py::SwitchableCustomersTests | 9132cf320 | One more query per page (the COUNT), constant; the PSA scope banner template still lists all when used |
| D-02 | Map data, site selection | locations/dashboard_map.py | Past 5,000 drawn sites the source queries bound all 5,000 site ids into each of eight queries (~45,000 values prepared one by one by Django) | High | Map data 4.9 s (superuser), 3.7 s (technician); every 2-minute refresh, 304 included | Subquery of the sites up to the last drawn one in the map's order (`_drawn_sites`; portable, no LIMIT in IN) | Fixed (152.78) | 4,871 ms / 3,704 ms; 304 refresh 2,752 / 2,568 ms | 2,334 ms / 757 ms (1.0–1.3 s superuser measured alone); 304 1,686 / 739 ms | −52 % / −80 % | locations/tests_dashboard_map.py::DashboardMapTruncatedTests | 867b94698 | Ties at the cut and sites of no customer are read and ignored |
| D-03 | Map data, backup source | locations/site_status.py | Every placed asset id (~9,700) bound twice into the backup alert query | Medium | ~0.2 s of the map request | Past 1,000 assets read the customers' open alerts with an asset and keep those of placed assets | Fixed (152.78) | included in D-02 | included in D-02 | — | locations/tests_dashboard_map.py::SiteStatusTests (bound vs unbound equality) | 867b94698 | RMM devices and alerts still bind ids: measured faster than reading all devices or re-running the placement subqueries |
| D-04 | Map data, per-site signature | locations/dashboard_map.py | A JSON encoder built for each of 5,000 site signatures | Low | ~tens of ms | One encoder, identical output | Fixed (152.78) | included in D-02 | included in D-02 | — | byte-identical map data (method above) | 867b94698 | Signatures still hashed per site |
| D-05 | Client health widget, Global View | core/dashboard_ops.py | Snapshot ids bound back into a second query (10,000 ids), 10,000 snapshot objects, every snapshot's 16 stored variants decoded to use one | High | 2.6 s and 50 MB per refresh (5 min) at 10,000 customers | Latest snapshot as one `id\|date\|variants` text in the customer query; only the viewer's variant parsed (`_variant_from_text`, whole-object fallback) | Fixed (152.78) | 2,660 ms, 50.6 MB (superuser); 2,563 ms (technician) | 941 ms, 18.6 MB; 1,289 ms | −65 % / −50 % | core/tests/test_dashboard_perf.py::VariantFromTextTests, ::HealthHeadlineFiguresTests | 867b94698 | SQLite reads each snapshot's variants past its ~12 KB signals (~0.3 s); 10,000 customer objects still made for the permission checks |
| D-06 | Today's schedule | core/dashboard_ops.py, psa/my_work.py | Deadline query used `annotate_activity`, whose two comment subqueries ran for every open ticket in reach before the LIMIT; twice when nothing is due today | High | 1.1 s per refresh for a technician reaching every customer | Annotate only the next SLA deadline (`psa.my_work.next_sla_due`), read only the columns shown | Fixed (152.78) | 1,140 ms, 988 ms SQL | 131 ms, 33 ms SQL | −89 % | core/tests/test_dashboard_ops.py (schedule tests), byte-identical fragments | 867b94698 | — |
| D-07 | Needs attention | psa/attention.py | Reason counts and ranked rows over every open ticket in reach (subqueries per reason); the row query ranked every ticket that needs attention to show five | Medium | 0.4–0.8 s per refresh in Global View | Rows ranked over the most urgent reasons only (`psa.attention._ranked`): from the reason counts already read, the reasons in rank order up to the first one that alone fills the rows (reasons nobody has left out) narrow the one row query; every other ticket has a later primary reason, so the rows and their order are the same, still one query. The count query is unchanged | Partial (152.78, 2026-12-20) | Row query 135 ms SQL; widget 681 ms CPU (superuser), 332 ms (technician) | Row query 51 ms SQL; widget 523 ms CPU, 322 ms (includes the outage rows 152.40 added, ~11 ms SQL) | −62 % row query; −23 % superuser widget, technician within noise | core/tests/test_dashboard_outages.py::AttentionRankedByReasonTests | see 152.78 | The count query (~140 ms SQL, ~100 ms of it the "customer replied" comment subqueries over every open ticket) is not changed: 153.14 |
| D-08 | Map 304 refresh | locations/dashboard_map.py, locations/site_status.py | An unchanged map still computes every site status to compare the ETag; the ETag was the hash of the whole encoded body (5,000 sites, ~3 MB) and the RMM alert query bound every placed device id | Medium | 0.7–1.7 s per 2-minute refresh at 10,000 customers | ETag from the answer's head and the per-site signatures (the body is encoded only for a 200); past 1,000 devices the RMM alerts are read through the viewer's RMM scope subquery instead of binding each device id (placement subqueries for devices and alerts were measured and rejected: SQL 257 -> 552–755 ms). Statuses are still computed | Partial (152.78, 2026-12-20) | 1,396 ms CPU (superuser), 922 ms (technician); 1.01 M Python calls, 16,641 bound values, JSON encoding 196 ms (superuser) | 1,354 ms CPU, 882 ms; 0.82 M calls, 9,687 bound values, 134 ms | −19 % Python calls; time within noise (−3 % / −4 %) | locations/tests_dashboard_map.py (ETag and 304 tests) | see 152.78 | Every status is still computed for a 304; the devices query still binds the placed asset ids past 1,000 (the subquery alternative was slower) |
| D-09 | Widget reloads (browser) | static/js/dashboard.js | A reload for a changed URL (options saved, cell resized, extra rows) joined the request in flight for the old URL and showed its out-of-date answer | Medium | Wrong (stale) widget content after an option change during a refresh | Request slot per widget: same URL joins, another URL aborts the obsolete one (AbortController); a superseded answer is never applied | Fixed (153.20) | — | — | — | core/tests/test_dashboard_refresh_js.py::DashboardRequestSlotTests | 45bf134a3 | Browser behaviour checked with a node harness and source checks, not in a browser |
| D-10 | Widget refresh redraw (browser) | static/js/dashboard.js | Every refresh tore the widget down and rebuilt its DOM even when the fragment was unchanged | Low | Lost scroll/focus risk, needless work every 1–5 min per widget | Unchanged fragment leaves the widget as it is | Fixed (153.20) | — | — | — | core/tests/test_dashboard_refresh_js.py::DashboardRefreshSourceTests | 45bf134a3 | Fragments that carry relative times still redraw when those change |
| D-11 | Figures refresh (browser) | static/js/dashboard.js | Every minute the figures row was replaced and the three figures loaded on their own fell back to their loading placeholder (flicker) | Low | Visible flicker every minute | Row left as is when unchanged; loaded figures kept until their new value arrives; unchanged figure not replaced | Fixed (153.20) | — | — | — | core/tests/test_dashboard_refresh_js.py::DashboardRefreshSourceTests | 45bf134a3 | — |
| D-12 | Timers, hidden tab, duplicates (browser) | static/js/dashboard*.js | Review of overlapping timers, pause when hidden (152.11), duplicate requests across widgets | — | — | Verified, nothing to change: one 5-second scheduler for widgets and figures (paused hidden, editing, menu open); map and strip skip while hidden and keep one request each; no two widgets request the same endpoint | Verified (153.20) | — | — | — | core/tests/test_dashboard_refresh_js.py::DashboardRefreshSourceTests | 45bf134a3 | — |

### 2026-12-20 pass (152.78, dev/fin-dash)

Same dataset (`r10000`), base 0c2d64062 (v3.17.912) and the branch on two copies migrated by their own code.
The machine was far busier than in the 2026-12-18 runs (load average 16–25 on 40 cores), so wall times of
repeated runs varied by more than ±30 %; the figures above are process CPU-time medians of 9 warm runs per
endpoint (`time.process_time`, the in-process SQLite reads included), base and branch run back to back, plus
deterministic counts from cProfile (Python calls, values bound into SQL). Correctness: the map data of six
viewers (superuser, technician reaching every customer and scoped L1 technician; Global View and one customer;
clock fixed) is identical to the base apart from the new `website monitors` source name and the site signatures
(the new monitor count is part of the status), and the ranked Needs attention rows are identical for three viewers,
three scopes and four row limits (`_ranked` with and without the counts). `dashboard_bench.py` full runs:
`/var/tmp/clientst0r-bench/fin-dash/before.json`, `after.json` (local only).

## Caching and authorization

No cache was added. Everything above is computed per request under the same permission and customer rules as
before (the lazy customer list uses the very queryset the eager list used; the map's site subquery is built from the
viewer's own mapped-site query; the backup source keeps its customer filter). Revocation therefore takes effect on
the next request, as before; the per-request memo of `organization_context` is still dropped by any access or
settings change in the same request (accounts.signals).

## How to repeat

```
python scripts/bench/dashboard_bench.py /var/tmp/clientst0r-bench/<dir>/before.sqlite3 --runs 5 --widget-runs 5 --json before.json   # from a checkout of the old commit
python scripts/bench/dashboard_bench.py /var/tmp/clientst0r-bench/<dir>/after.sqlite3 --runs 5 --widget-runs 5 --json after.json
python scripts/bench/dashboard_compare.py before.json after.json
```
