# Testing

How Clientst0r is tested, how to run the tests locally, and which automated checks run in CI. The binding rules
(what needs a test, regression tests for security fixes, coverage targets) are in
[docs/standards/ENGINEERING_STANDARDS.md](standards/ENGINEERING_STANDARDS.md); this page is the practical guide.

## Test suite

The suite uses Django's test runner (`unittest`-style `TestCase` / `SimpleTestCase` classes). Tests live next to
the code: `<app>/tests.py`, `<app>/tests_*.py` and `<app>/tests/test_*.py`. The full suite has roughly sixteen
thousand tests.

```bash
python3 manage.py test                              # everything (SQLite)
python3 manage.py test core                         # one app
python3 manage.py test core.tests.test_page_budgets # one module
python3 manage.py test --parallel 8 --keepdb        # faster repeat runs
```

View tests use `@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)` to bypass the 2FA and
HTTPS-redirect middleware (see `CLAUDE.md` → Testing). Use synthetic data only: never real customer data, real
credentials or production hosts.

### MariaDB

The supported production databases are SQLite and MariaDB/MySQL. To run the suite against MariaDB locally, start the
development instance with `scripts/dev/local_mariadb.sh start` ([docs/LOCAL_MARIADB.md](LOCAL_MARIADB.md)). In CI,
`tests-mariadb.yml` runs the whole suite on MariaDB 10.11 in eight shards, after checking that every migration
applies and that the models match the migrations.

### JavaScript

The vault's browser cryptography is tested with `node --test vault/tests_js/hpcrypto.test.js` (workflow
`vault-hp-js.yml`). Some Python tests run small JavaScript functions under `node` when it is installed (for example
the dashboard map's library loader); they are skipped, not passed, when `node` is missing.

## What every change needs

- A test for every new model, view and API endpoint (in the matching app).
- A regression test for every bug fix and every security fix, failing without the fix.
- Authorization and customer-isolation tests for anything that reads or changes customer data.
- Query-count tests for list pages and dashboard widgets (`core/tests/test_page_budgets.py`); counts must not grow
  with the number of rows or customers.
- Migrations: data migrations use historical models (`apps.get_model`), and a migration that touches many rows is
  timed on a copy first (see the migration check below).

## Automated checks in CI

| Area | Workflow | When |
|---|---|---|
| Test suite on MariaDB, migrations match models | `tests-mariadb.yml` | Every push to main, weekly, on demand |
| Migration safety (operation limits, field-after-create) | `migration-check.yml` | Every push and pull request |
| Authorization inventory and anonymous probes | `authz-inventory.yml` | Every push and pull request |
| Development status and roadmap consistency | `dev-status.yml` | Every push, on demand |
| Fresh install and upgrade from the previous release | `install-upgrade.yml` | Pull requests and pushes to main that touch install or upgrade code, scheduled, on demand |
| Two-application end-to-end tests (Clientst0r with Rem0te) | `cross-peer-e2e.yml` | Pull requests and pushes to main (the tests run when the integration changed), daily, on demand |
| Container image build and scan | `docker-image.yml` | Pushes to main that touch the image, pull requests to main, on demand |
| Vault browser cryptography | `vault-hp-js.yml` | Pushes and pull requests that touch the vault's browser code, on demand |
| Code analysis, dependencies, secrets, SBOM, workflow lint | `security.yml` | Every push and pull request, weekly full scan, on demand |
| CodeQL | `codeql.yml` | Pushes and pull requests to main, weekly, on demand |

`security.yml` runs CodeQL's companion gate, Semgrep, Bandit and Ruff (security and correctness rules), pip-audit
on every hash-locked requirements file, OSV-Scanner, Trivy, Gitleaks, a CycloneDX SBOM and actionlint. Each scanner
goes through `scripts/ci/scan_gate.py`: a finding blocks unless it has a reviewed, per-finding entry in
`.github/security-exceptions.toml` (or `.gitleaksignore` for secret-scan fingerprints), and a scanner that fails to
run, times out or produces malformed output fails the job; it is never reported as passing. The accepted findings
are listed in [docs/security/SCANNER_EXCEPTIONS.md](security/SCANNER_EXCEPTIONS.md).

## Coverage and quality baselines

Measured baselines (coverage, lint, warnings and their scope) and how regressions are detected are recorded in
[docs/QUALITY_BASELINE.md](QUALITY_BASELINE.md). Targets: production code at least 80% (90% long term),
security-sensitive code 95%, new code 90%, duplicate code below 5%. Duplication, complexity, function and module
size and import cycles are measured by `scripts/quality/code_metrics.py` and may not grow (`code-quality` job,
`scripts/quality/quality_ratchet.py`; run it locally before a large refactoring). Endpoint performance is measured
on disposable synthetic databases with `scripts/bench/endpoint_bench.py` ([optimization/BASELINE.md](optimization/BASELINE.md)).

## Before a release

Follow [docs/RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md).
