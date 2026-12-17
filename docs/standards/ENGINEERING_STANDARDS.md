<!-- Adopted 2026-12-16 at the owner's request. Sections 1–12 are the owner's text; the appendix maps them to this repository. -->

# AGIT0R ENGINEERING, SECURITY & CODE QUALITY STANDARDS

## Purpose

All development in this repository must follow consistent security, software engineering, performance and reliability standards.

These requirements apply to:
- Claude Code
- OpenAI Codex
- Other AI coding agents
- Human developers
- Automated development and CI/CD workflows

Security and code quality are ongoing development requirements, not activities performed only before a release.

The goal is to prevent vulnerabilities, exploitable defects, poor code construction, dependency risks, performance problems and regressions before they reach production.

## 1. Secure Development Requirements

Before implementing changes, understand the existing architecture, security controls, dependencies and application behavior.

Review new and modified code for:

- SQL injection and unsafe database queries.
- Command injection and unsafe process execution.
- Cross-site scripting (XSS).
- Cross-site request forgery (CSRF).
- Server-side request forgery (SSRF).
- Path traversal and unsafe file operations.
- Authentication and authorization bypasses.
- Insecure session and token handling.
- Cross-customer or cross-tenant data exposure.
- Insecure cryptography and TLS validation.
- Unsafe deserialization and input handling.
- Privilege escalation.
- Exposed secrets, passwords and API credentials.
- Insecure defaults and configuration.
- Race conditions and concurrency problems.
- Resource exhaustion and denial-of-service conditions.

Use secure, framework-supported implementations rather than custom security mechanisms when reliable established solutions exist.

Follow OWASP guidance and applicable industry security standards.

## 2. CVE and Dependency Management

Continuously review direct and transitive dependencies.

Check applicable:
- CVE records.
- GitHub Security Advisories.
- OSV vulnerability database.
- CISA Known Exploited Vulnerabilities.
- EPSS exploitability information where available.
- Language-specific dependency advisories.
- Container and operating system package vulnerabilities.

Include runtime, development, testing, build and CI dependencies.

Determine whether an affected dependency is actually used in a production or shipped component.

Requirements:
- Maintain current, supported dependency versions.
- Prefer security patches and compatible maintenance releases.
- Remove obsolete and unnecessary dependencies.
- Keep lockfiles synchronized.
- Preserve reproducible builds.
- Review abandoned and unsupported packages.
- Validate dependency licenses and provenance.
- Generate and maintain an SBOM where appropriate.

Never blindly upgrade major dependencies without compatibility testing.

## 3. Code Construction and Best Practices

All new and modified code must be maintainable, efficient and consistent with the project's established architecture.

Require:

- Strong typing and appropriate validation.
- Clear function and module responsibilities.
- Consistent naming and formatting.
- Appropriate error handling.
- Safe database transactions.
- Efficient database queries.
- Proper resource and connection cleanup.
- Secure logging and error messages.
- Appropriate concurrency controls.
- Timeouts and retry limits.
- No hardcoded credentials.
- No unnecessary duplication.
- No unused or abandoned code.
- No unnecessary dependencies.
- No unexplained security suppressions.

Avoid excessively complex functions, deeply nested logic, unnecessary abstraction and inefficient processing.

Do not introduce shortcuts that compromise maintainability or security.

## 4. Performance and Efficiency

Review code for unnecessary resource consumption.

Consider:
- N+1 database queries.
- Missing or inefficient indexes.
- Repeated API requests.
- Excessive polling.
- Blocking operations in asynchronous code.
- Memory leaks.
- Unbounded queues.
- Inefficient algorithms.
- Excessive frontend rendering.
- Large initial application bundles.
- Unnecessary background processing.

Use profiling and benchmarks when making material performance changes.

Preserve application functionality, monitoring accuracy and security controls.

## 5. Automated Security and Quality Checks

Maintain appropriate automated checks for the languages and technologies used by this project.

Use applicable tools such as:

- CodeQL.
- Semgrep.
- OSV-Scanner.
- Trivy.
- Gitleaks.
- Bandit.
- Ruff.
- ESLint.
- PHPStan.
- Composer audit.
- npm audit.
- govulncheck.
- cargo-audit.
- ShellCheck.
- Language-specific type checkers and linters.

Also validate:
- GitHub Actions security and permissions.
- Dockerfiles and container dependencies.
- Infrastructure configuration.
- Dependency lockfiles.
- Release and update integrity.
- Secret handling.
- Installation and upgrade procedures.

Do not assume every tool applies to every repository. Select the appropriate scanners for the actual technology stack.

Ensure security checks execute successfully. A scanner that fails to execute must never be reported as passing.

## 6. ExploitHound Independent Security Scanning

ExploitHound.com is an independent repository scanning service used alongside this project's own security checks.

When its results or supported integration are available:

- Review its findings.
- Correlate findings with existing scanners.
- Investigate potentially exploitable code.
- Remove duplicate reports while retaining evidence.
- Track confirmed findings through remediation.
- Verify fixes with appropriate regression tests.

Do not assume ExploitHound findings are automatically correct or automatically false positives.

Do not treat ExploitHound as a replacement for dependency audits, static analysis, testing or independent code review.

Never claim an ExploitHound scan completed without actual evidence.

## 7. Testing and Regression Prevention

Every meaningful code change must include appropriate tests.

Depending on the change, verify:

- Unit tests.
- Integration tests.
- Authentication and authorization.
- Customer and tenant isolation.
- Database migrations.
- API compatibility.
- Installation and upgrades.
- Backup and recovery.
- Error handling.
- Concurrency.
- Cross-platform compatibility.
- Existing application functionality.

Security fixes must include regression tests demonstrating that the original vulnerability or failure is prevented.

Do not remove or weaken tests merely to achieve a passing build.

Do not introduce new warnings or failures without documenting and resolving them.

Existing technical debt should be tracked and reduced progressively.

## 8. Continuous Security and Audit Schedule

This project participates in the following independent review processes:

**Every development change**
- Review security implications.
- Run applicable tests and quality checks.
- Check new dependencies.
- Preserve existing security controls.

**Daily**
- Incremental GitHub security and code review by ChatGPT.
- Review recent changes, advisories, alerts and outstanding findings.

**Weekly**
- Comprehensive repository security and code-quality audit.
- Full dependency and CVE review.
- Static analysis and secret scanning.
- Performance and maintainability review.
- Regression and test coverage review.
- ExploitHound findings correlation.
- Comparison with previous audit results.

**Monthly**
- Architecture and technical debt review.
- Dependency lifecycle review.
- Security control and release process review.

These audits are independent. Passing one does not establish that the others passed.

## 9. Vulnerability Severity and Remediation

Use severity, exploitability, exposure and business impact to prioritize findings.

Internal remediation targets:

- Actively exploited vulnerabilities: immediate triage.
- Critical: 48 hours.
- High: 7 days.
- Medium: 30 days.
- Low: 90 days.

Never silently dismiss a finding.

Every retained exception must have:
- A clear justification.
- Supporting evidence.
- An identifiable scope.
- A review date.
- A documented owner or responsible team.

Do not use blanket exclusions to achieve green security dashboards.

## 10. Development and Release Rules

Before completing development work:

1. Review existing implementation and requirements.
2. Identify security and compatibility implications.
3. Implement the change using established project conventions.
4. Add appropriate regression tests.
5. Run relevant static analysis and dependency checks.
6. Run applicable unit and integration tests.
7. Review the final changes for unintended effects.
8. Update relevant documentation and changelog.
9. Report actual verification results.
10. Identify remaining limitations.

Do not deploy to production, alter customer data, rotate live credentials, weaken security policies or publish releases without appropriate authorization.

Use focused commits and preserve unrelated work.

## 11. Reporting Requirements

At the end of each meaningful development task, report:

- What changed.
- Security implications.
- Vulnerabilities discovered and corrected.
- Dependencies added or updated.
- Tests executed and results.
- New warnings or technical debt.
- Performance implications.
- Remaining limitations.

Distinguish confirmed vulnerabilities from potential issues and false positives.

Never claim a test, scan, benchmark or security review was performed unless it actually was.

## 12. Project-Specific Requirements

In addition to these shared standards, follow the security and reliability requirements specific to this product.

Preserve existing architecture and functionality. Identify product-specific risks before making changes.

**Final principle: Security, maintainability, performance and reliability are mandatory characteristics of every feature, not optional improvements to be postponed until release.**

---

## Appendix: how these standards apply in Clientst0r

Section 12 asks for product-specific requirements. In this repository they are already written down; this table
maps each section above to where it is enforced, so the standards and the existing controls stay one system.
Where the two differ, the stricter rule applies.

| Section | Where it lives in this repository |
|---|---|
| 1. Secure development | `CLAUDE.md` (standalone operation, cross-app security, no privileged RMM actions), `SECURITY.md` → Security Architecture (deny by default, record scope, durable audit before disclosure, vault rules), `docs/ux/STANDALONE_REQUIREMENTS.md` |
| 2. CVE and dependency management | `.github/workflows/security.yml` jobs `dependency-audit` (pip-audit of every hash lock — application, GraphQL, LDAP, build and the scanner tools' own environment (117.111) — and of the lowest permitted versions; hash-locked installs), `trivy-fs`, `sbom`; Dependabot; `docs/security/DEPENDENCY_AUDIT.md` |
| 3. Code construction | Ruff and Bandit (`python-sast`), Semgrep (`semgrep`), `CONTRIBUTING.md` → Coding Standards |
| 4. Performance | Query-count ceilings per page (`core/tests/test_page_budgets.py`) |
| 5. Automated checks | CodeQL (`codeql.yml`), Semgrep, Bandit, Ruff, Gitleaks (`secrets`), Trivy, actionlint (`workflow-lint`), ShellCheck and Hadolint (`shell-docker-lint`, no new findings against `scripts/ci/lint-baseline.json`), line coverage of the test suite (`coverage.yml`, ratchet `scripts/ci/coverage-baseline.json`, baseline in `docs/QUALITY_BASELINE.md`), authorization inventory (`authz-inventory.yml`), migration check, MariaDB suite, install and upgrade, cross-peer, vault JavaScript crypto, docker image build and scan. A scanner that does not run fails its job; it is never reported as passing. |
| 6. ExploitHound | No integration in this repository yet (roadmap 84.8, planned). Findings supplied by hand are correlated in `docs/security/FINDINGS_REGISTER.md` like any other source; no ExploitHound scan is claimed without its report. |
| 7. Testing | `CLAUDE.md` → Testing (a test for every new model, view and endpoint), `docs/DEVELOPMENT_STATUS.md` (test evidence per feature), security regression classes in `core/tests/security/` |
| 8. Audit schedule | `security.yml` runs on every push and every Saturday 06:41 UTC (advisories published since the last change), its `audit-report` job writing every check's tool, version and state (PASS, FAIL, WARNING, NOT RUN, NOT APPLICABLE, UNAVAILABLE) as a run artifact; the weekly runs are staggered over the weekend: install and upgrade Saturday 01:53, CodeQL Saturday 03:17, security Saturday 06:41, MariaDB suite Sunday 03:23, coverage Sunday 05:47 (UTC); audit reports under `docs/security/` (`SECURITY_REVIEW_2026-12.md`) and `SECURITY.md` → Security Review / Remediation sections |
| 9. Severity and exceptions | `docs/security/FINDINGS_REGISTER.md` (one row per finding, reconciled against code), `docs/security/SCANNER_EXCEPTIONS.md` (every accepted finding with reason, owner and review date; no blanket exclusions). The public disclosure timeline in `SECURITY.md` is a commitment to reporters; the internal targets in section 9 are stricter and are the ones we work to. |
| 10. Development and release | `CLAUDE.md` → Release pattern, Roadmap discipline, Dev workflow (no production deploys or applies without the owner) |
| 11. Reporting | Release notes in `CHANGELOG.md`; implementation, testing and readiness recorded separately in `docs/feature-inventory.json` |
