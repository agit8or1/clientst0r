# Audit remediation 2026-12-16 (audited v3.17.907, a0acbe45b)

Remediation of the repository audit of 2026-12-16, in nine phases. Work was done on `dev/audit-*` branches merged
into `dev/audit-remediation`. The Phase 1 database fixes and three security fixes (117.141, 117.143, 117.144) were
released ahead of the rest on the owner's instruction (v3.17.908 and v3.17.910); everything else is on
`dev/audit-remediation`, held for the owner's review before it reaches main.

Every figure below was measured; "not measured" says so. Detailed per-phase notes are kept with the branch history.

## Completion table

| Item | Before | After | Evidence |
|---|---|---|---|
| MariaDB test failures | 3 errors (shard 6, run 49788104159) | 0 | main since v3.17.909 (run 49957352719); remediation branch run 50052155456 and run 50113232446 at 750f19df2 (all 8 shards) |
| Migration errors | 3 (OperationalError 1072, 1054 ×2 on MariaDB) | 0 | 51.159 and the reverse-migration fixes, v3.17.908 |
| Application dependency advisories | 0 | 0 | pip-audit (PyPI and OSV) on every hash lock, OSV-Scanner |
| Scanner tool dependency advisories | 6 (1 high, 5 medium; Dependabot) | 0 | 117.110 in v3.17.909; Dependabot open alerts 0 on 2026-12-17 |
| Semgrep findings (push gate, audit's 20) | 20 | 0 blocking | Phase 3: 15 fixed at the source, 5 reviewed false positives annotated in place |
| Semgrep findings (weekly full tree) | 11 blocking | 0 | 117.144, v3.17.910; full security workflow on main passed (run 50064707380) |
| Confirmed security findings | 4 (+1 found in Phase 9) | 0 open | 117.141 hp_fetch GET → CSRF-checked POST; 117.142 clearing a role default audited; 117.143 hp_fetch rate limit; dashboard map script loading restricted to /static/ (117.144); trusted-proxy cache after boot (117.160) |
| Lint (Ruff high-signal rules, production code) | 168 | 151 | Phase 5; correctness rules F811, F601, F632, PLE2502, DTZ003, B006 now 0 and blocking in CI (117.131) |
| Bandit HIGH | 14 | 12 | the two bidirectional-character findings removed (117.135) |
| Warnings in the full test suite (distinct locations) | 53 (44 resource, 4 user, 3 deprecation, 2 short HMAC key) | 28 (22 resource, 4 user, 0 deprecation, 2 short HMAC key; one of the 28, a test socket, fixed afterwards, not re-measured) | `PYTHONWARNINGS=default`, 4 workers, same method before and after |
| Dashboard query count (scoped technician, 10,000 clients, page) | 1,030 | 30 | Phase 4; query growth now 0 per client (`DashboardQueriesDoNotGrowWithClientsTests`) |
| Dashboard query count (superuser) | 13 | 13 | unchanged, flat at every size |
| Dashboard response time (scoped technician, 10,000 clients, page) | 8,853 ms | 730 ms | warm medians on SQLite, ±30% |
| Dashboard response time (superuser, 10,000 clients, page) | 1,342 ms | 733 ms | same method |
| Peak memory (client health widget, 10,000 clients) | 548 MB | 51 MB | same method |
| Automated test count | 15,727 (v3.17.908 full run, nearest measured before the merge) | 15,977 run, 0 failed, 22 skipped (SQLite, 2026-12-17) | full suite on SQLite |
| Code coverage | not measured | not measured | no coverage tooling existed; added by the Security & Code Quality program (117.153+) |
| Installation tests | passed (v3.17.907) | passed (runs 50089987081, 50122045550 at 750f19df2) | `install-upgrade.yml` |
| Upgrade tests | passed (v3.17.907) | passed (runs 50089987081, 50122045550 at 750f19df2) | same workflow (upgrade from the previous release) |
| CI workflow failures | 2 (Tests on MariaDB, security) | 0 at 750f19df2: MariaDB 50113232446, security 50122040037, install and upgrade 50122045550 all passed | GitHub Actions on the remediation branch |

## Per phase

1. **Database migration failures** — conditional-unique emulation took identifiers only into DDL (51.159), the
   reverse migrations restore exactly what they removed; shipped in v3.17.908 and green on MariaDB since.
2. **Dependency security** — the CI scanner environment carried six advisories because no CI step audited it; mcp
   1.30.0, wcmatch 13.0.1 through reviewed overrides (117.110), every hash lock audited on every run (117.111), four
   unused dependencies removed (117.112). Planned: bleach replacement (117.113), Quill (117.114), dropping the
   overrides (117.115), in-app pip-audit 2.10 (117.116).
3. **Existing Semgrep findings** — 20 triaged; test SQL rewritten without hand-built statements, a committed JWT
   literal replaced by a synthetic unsigned token, translated dashboard text escaped, widget modules loaded from an
   allow-list (117.120, 117.121).
4. **Dashboard performance** — scope checks no longer grow with the scope (152.71), the health widget reads one
   aggregate instead of decoding every signal (152.73), the map payload halved and answered with 304 when unchanged
   (152.72, 152.74, 152.75), hidden widget panels fetched only in edit mode (152.70). Remaining at 10,000 clients:
   health widget 2.1 s and map data 4.8 s exceed the documented budgets (planned 152.78, 152.79).
5. **Code quality and warnings** — see the table; open: 117.130 (remaining warnings), 117.136 (complex handlers),
   117.137 (naive datetime parsing), 117.138 (type checking, owner decision), 117.139 (Entra ID form_post).
6. **Security control regression tests** — a control-by-control matrix; 14 new regression tests for the dashboard
   endpoints (session expiry, MFA, CSRF, scope); two findings fixed (117.141, 117.142), a rate limit added (117.143).
7. **CI and installation verification** — every workflow run on the remediation branch; the full-tree scans had
   pre-existing findings on main, reviewed and released in v3.17.910 (117.144). A test that imported an unregistered
   model module broke MariaDB shard 6 and was fixed (removal of the module planned, 117.148).
8. **Preventing recurrence** — every listed area has a non-timing automated check; added: data migrations must use
   historical models (117.145). Gaps planned: customer-scoped cache keys checked everywhere (117.146), failed-migration
   cleanup beyond the conditional-unique rules (117.147). A dashboard query-growth test that depended on a 60-second
   cache expiring mid-test was fixed.
9. **Final verification** — the full suite with warnings enabled, every workflow dispatched on the branch. Two
   query-count comparisons failed intermittently because a per-process cache expired between the two measurements
   (MariaDB 24 vs 25, local 9 vs 10); the project test runner now keeps those cache lifetimes from expiring during a
   test. Doing so exposed a real defect (117.160): the trusted-proxy cache marked itself stale with a 0.0 timestamp,
   which on a host booted less than 10 s earlier read as fresh, so the proxies saved in Settings were skipped. Fixed
   with a regression test that fails on the old code.

## Remaining limitations

- Code coverage has never been measured; the first figures come from the coverage workflow added by the Security &
  Code Quality program.
- Dashboard at 10,000 clients: health widget and map data still exceed their budgets (152.78, 152.79).
- None of the seven new RMM providers (v3.17.909) has been verified against a live account.
- The planned items listed per phase.
