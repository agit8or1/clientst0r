# Test evidence

What tests and CI workflows cover each area of the competitive readiness program, and the latest known results.
State as of `main` v3.17.912 (`0c2d64062`), 2026-12-20. Report states follow
[ENGINEERING_STANDARDS.md](standards/ENGINEERING_STANDARDS.md): a skipped or incomplete run is never PASS.

## Latest results

| Check | Result | Evidence |
|---|---|---|
| Full Django suite, release v3.17.912 | **PASS** — 16,372 tests OK | Release run recorded for v3.17.912 (release notes and session log, 2026-12-19) |
| Coverage workflow on `main` (4 shards) | **PASS** — 16,417 tests run (4,206 + 4,033 + 4,054 + 4,124), 0 failures; **83.71%** line coverage of 277,871 production lines | GitHub Actions run 50617779543, 2026-12-20; ratchet still report-only because `scripts/ci/coverage-baseline.json` has no baseline ([QUALITY_BASELINE.md](QUALITY_BASELINE.md)) |
| Tests on MariaDB | PASS | `.github/workflows/tests-mariadb.yml` on `0c2d64062` |
| security (scanners) | PASS | `.github/workflows/security.yml` on `0c2d64062` |
| CodeQL | PASS | `.github/workflows/codeql.yml` on `0c2d64062` |
| Install and upgrade | PASS | `.github/workflows/install-upgrade.yml` on `0c2d64062` |
| docker-image | PASS | `.github/workflows/docker-image.yml` on `0c2d64062` |
| Migration check | PASS | `.github/workflows/migration-check.yml` on `0c2d64062` |
| Authorization inventory | PASS | `.github/workflows/authz-inventory.yml` on `0c2d64062` |
| Development status | PASS | `.github/workflows/dev-status.yml` on `0c2d64062` |
| cross-peer (baseline, Rem0te 0.68.0, revision 2) | PASS | `.github/workflows/cross-peer-e2e.yml`, push 2026-12-19 and schedule 2026-12-20 |
| cross-peer (latest, Rem0te 0.194.3, revision 3) | PASS | same |
| cross-peer (main, Rem0te `main`) | **FAIL** (non-blocking leg) — 114 passed, 1 failed (s12 approval enrolment, RP ID changed on Rem0te) | run 50615717088, 2026-12-20; [REM0TE_COMPATIBILITY.md](REM0TE_COMPATIBILITY.md) RC-1 |
| Live runs against vendor accounts | **NOT RUN** for every vendor integration except the OIDC check against Keycloak (2026-12-09, `scripts/oidc/live_check.py`) | [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md#external-integration-validation) |
| Load / scale tests at 250/5,000 and 500/10,000 | **NOT RUN** | 153.150 |
| HA failover test | **NOT APPLICABLE** yet (no supported HA topology) | 59.12 |
| ExploitHound | **UNAVAILABLE** — not configured; never claimed | CLAUDE.md |

This document was written without running the test suite (documentation task; the shared host runs other agents'
suites). The 16,372 figure is the release record; the 16,417 figure is the CI coverage run on the same commit
(it discovers a slightly different set because of sharding).

## Feature evidence per program phase

Computed from `docs/feature-inventory.json` after the 2026-12-20 additions (current scope only; "test evidence" is a
cited `path::Class` that the generator checks exists, or a recorded manual verification). The mapping of roadmap
phases to program phases is the one used in [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md).

| Program phase | Roadmap phases | Current features | Development | Test evidence | Ready | Distinct test classes | Future-scope features |
|---|---|---:|---:|---:|---:|---:|---:|
| 1 Enterprise PSA | 10, 11, 14, 25, 35, 52, 60, 91, 93, 114 | 134 | 100.0% | 134 (100.0%) | 127 (94.8%) | 118 | 0 |
| 2 Contracts, billing, financial | 1, 3, 15, 27, 36, 44, 69, 70, 71, 72, 92, 101, 102 | 96 | 100.0% | 96 (100.0%) | 71 (74.0%) | 132 | 8 |
| 3 CRM, sales, procurement, quotes, warranty | 4, 5, 13, 65, 68, 73, 97, 98, 103, 104 | 51 | 100.0% | 51 (100.0%) | 41 (80.4%) | 78 | 32 |
| 4 Rem0te integration and ticket workspace | 63, 79 | 49 | 99.5% | 49 (100.0%) | 34 (69.4%) | 105 | 13 |
| 5 Documentation and physical infrastructure | 16, 17, 22, 32, 33, 34, 53, 55, 62, 107, 108 | 84 | 100.0% | 84 (100.0%) | 68 (81.0%) | 79 | 9 |
| 6 Credential and access governance | 28, 31, 37, 57, 64, 80, 81, 111, 151 | 77 | 91.2% | 75 (97.4%) | 50 (64.9%) | 261 | 4 |
| 7 Customer 360 and vCIO | 66, 75, 78, 89, 116, 118 | 89 | 98.9% | 87 (97.8%) | 59 (66.3%) | 368 | 2 |
| 8 AI and service intelligence | 56, 76, 90, 105, 115 | 36 | 100.0% | 36 (100.0%) | 26 (72.2%) | 77 | 9 |
| 9 Portal and co-managed IT | 12, 40, 54, 77 | 43 | 97.7% | 42 (97.7%) | 42 (97.7%) | 33 | 3 |
| 10 Integration ecosystem | 9, 74, 82, 84, 106, 109, 119 | 67 | 93.3% | 65 (97.0%) | 27 (40.3%) | 186 | 18 |
| 11 Migration and import | 61, 95 | 14 | 85.7% | 12 (85.7%) | 10 (71.4%) | 14 | 3 |
| 12 Performance, quality, deployment | 42, 49, 51, 59, 94, 117, 153 | 314 | 93.9% | 298 (94.9%) | 231 (73.6%) | 656 | 2 |
| 13 Reporting and dashboards | 19, 26, 47, 83, 110, 152 | 58 | 88.8% | 52 (89.7%) | 33 (56.9%) | 75 | 12 |
| Other (not mapped above) | 2, 6, 7, 8, 18, 20, 21, 23, 38, 39, 41, 43, 45, 46, 48, 50, 58, 67, 85, 86, 87, 88, 96, 99, 100, 112, 113 | 203 | 99.4% | 198 (97.5%) | 166 (81.8%) | 243 | 32 |

## Main test modules per area

The modules most often cited as feature evidence in the inventory, plus the integration suites.

| Program phase | Test modules |
|---|---|
| 1 Enterprise PSA | `psa/tests/test_phase10_email.py`, `psa/tests/test_sla_calendars.py`, `psa/tests/test_phase11_dispatch.py`, `psa/tests/test_dispatch_console.py`, `psa/tests/test_workflow_kb_contracts.py`, `psa/tests/test_project_templates.py`, `psa/tests/test_project_budget.py` |
| 2 Billing and financial | `psa/tests/test_billing_finish_102.py`, `psa/tests/test_billing_integrity_102.py`, `psa/tests/test_contract_billing_integrity.py`, `integrations/tests_accounting_completion.py`, `integrations/tests_invoice_push_safety.py`, `payments/tests.py`, `reports/tests.py` |
| 3 CRM, sales, procurement | `crm/tests.py`, `psa/tests/test_procurement_itil.py`, `psa/tests/test_contracts_esign.py`, `pricing/tests.py`, `pricing/tests_commerce.py`, `integrations/tests_warranty.py` |
| 4 Rem0te and workspace | `integrations/tests_rem0te.py`, `integrations/tests_rem0te_rev2.py`, `integrations/tests_rem0te_rev3.py`, `integrations/tests_rem0te_matrix.py`, `integrations/tests_rem0te_client_cert.py`, `psa_ai/tests_rem0te_51.py`, `psa_ai/tests_rem0te_security.py`, `rmm_permissions/tests.py`, `connect/tests/`, `core/tests/test_standalone_peer_unreachable.py`; two-application suite `scripts/e2e/cross_peer/` (s1–s13) |
| 5 Documentation and infrastructure | `docs/tests.py`, `docs/tests_lifecycle.py`, `assets/tests.py`, `hardware/tests.py`, `netconfig/tests.py`, `core/tests/test_org_hierarchy.py` |
| 6 Credential and access | `vault/tests.py`, `vault/tests_hostproof.py`, `vault/tests_detection.py`, `vault/tests_migration_tools.py`, `accounts/tests_roles_access.py`, `api_access/tests.py`, `psa_ai/tests_vault_exclusion.py`, role matrix `core/tests/security/`; JavaScript crypto `.github/workflows/vault-hp-js.yml` |
| 7 Customer 360 and vCIO | `customer360/tests/`, `health_score/tests.py`, `threat_exposure/tests/test_scoring.py` |
| 8 AI and service intelligence | `service_intelligence/tests/`, `psa_ai/tests_ai_security.py`, `psa_ai/tests_assist.py`, `psa_ai/tests_second_approver.py` |
| 9 Portal | `portal/tests.py`, `portal/tests_guided_requests.py`, `statuspage/tests.py`, `core/tests/test_settings_portal.py` |
| 10 Integrations | `integrations/tests_rmm_*.py` (one per RMM provider), `mdm/tests.py`, `backup_monitoring/tests.py`, `events/tests_coverage.py`, `threat_exposure/tests/test_ti_*.py` — all against recorded or mocked vendor responses |
| 11 Migration and import | `imports/tests_psa_migration.py`, `imports/tests_rehearsal.py`, `imports/tests_rehearsal_sources.py`, `imports/tests_importers.py` |
| 12 Performance, quality | `core/tests/test_page_budgets.py`, `core/tests/test_page_timing.py` (opt-in timing), `core/tests/test_dashboard_perf.py`, `core/tests/test_security_scanning.py`, `core/tests/test_dependency_lock.py`, `core/tests/test_dev_status.py`; `scripts/bench/` (benchmarks, not CI) |
| 13 Reporting and dashboards | `reports/tests.py`, `core/tests/test_dashboard_grid.py`, `core/tests/test_dashboard_ops.py`, `locations/tests_dashboard_map.py`, `integrations/tests_status_strip.py` |

## Gaps in the evidence

- 36 current features have no test evidence: 27 not started, 7 complete but awaiting tests (`docs/dev-status.json`
  `implemented_untested`) and 2 partially built.
- Vendor integrations: automated tests use recorded or mocked responses only (see above); "tested" in the inventory
  never means "live-verified".
- Mobile app screens (8.17) have no automated tests.
- Browser-only behaviour (drag, canvas, phone layouts) is covered by headless runs at most; several items await a
  hand check in a browser.
