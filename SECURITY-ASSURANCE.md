# MSPZero Secure Development Standard (MSZ-SDS) — v1.0

Status: adopted baseline proposal; implementation evidence is required before claiming compliance. This policy supplements the repository's existing engineering standards and security disclosure policy, and does not relax stronger controls.

## Development and AI-assisted changes
- Treat all code, including AI-generated code, as untrusted until reviewed, tested and scanned. Document material security decisions, assumptions and test evidence in PRs. Do not claim independent review from automated or AI review.
- Use least privilege, deny by default, explicit tenant and object authorization, safe parameterized queries, input validation and context-appropriate output encoding. Protect against injection, SSRF, CSRF and abuse; use established crypto and secure secrets storage. No hidden telemetry, embedded secrets or undocumented privileged access.
- Threat-model trust boundaries, network access, credentials, data exports and updates; test abuse cases and negative authorization paths. For this project: Tenant isolation, object-level authorization, vault cryptography and recovery, external integrations, session/CSRF protection, migration and restore drills.
- New dependencies must have a documented purpose, acceptable license, reviewed source and maintenance status, locked versions and integrity validation where supported. CI actions must use full commit SHAs; restrict workflow tokens and validate downloaded tools. Never run untrusted pull request code in a privileged release context.

## Verification and merge requirements
- Run repository-specific lint, tests, security regression checks, SAST, dependency and secret scanning; add container/IaC scans, DAST and license checks where applicable. Report incomplete or unsupported scans as unknown, never passing.
- Require relevant CI checks on the default branch, disable destructive ref changes, and maintain least-privilege repository rules with a documented sole-maintainer emergency recovery process. No self-approval is represented as independent review.
- Block releases for unaccepted critical/high findings, confirmed secrets, failed mandatory tests, failed or missing evidence, or failed signature verification. Scanner exceptions must record advisory/identifier, affected scope, risk owner, compensating measures, expiry, and a fix plan. Never silence a failure merely to pass CI.
- Release evidence: version and commit SHA, workflow run links, checksums, release-specific SBOM, binary/container provenance and signatures where distributed, and verification instructions. The source evidence workflow is only a source snapshot and does not attest separately built binaries or establish SLSA compliance. Protect release tags and publish immutably when available.

## Vulnerability response targets
| Severity | Target |
| --- | --- |
| Critical | Triage immediately; mitigate or fix within 24–48 hours |
| High | Within 7 days |
| Medium | Within 30 days |
| Low | Within 90 days |

Targets are not guarantees. If no fix exists, assess reachability and exposure, disable the affected feature or replace the dependency where practical, document compensating controls and review the exception until remediated. Report vulnerabilities privately via the existing SECURITY.md process. Never disclose sensitive finding details before coordinated remediation.

## Standards mapping and public evidence
| Control area | Reference | Evidence required |
| --- | --- | --- |
| Governance, risk and secure development | [NIST SSDF](https://csrc.nist.gov/projects/ssdf) | Policies, threat models, reviewed PRs, findings register |
| Application verification | [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/) | Applicable requirement-by-requirement tests and documented gaps; Level 2 target |
| Repo and supply-chain hygiene | [OpenSSF Scorecard](https://scorecard.dev/), [OSPS Baseline](https://baseline.openssf.org/) | Scan results, repository rules, dependency controls |
| Build and release integrity | [SLSA](https://slsa.dev/) | Build-system evidence, artifact-specific provenance and signatures; Level 3 target, not a claim |
| Responsible disclosure | [OpenSSF Best Practices](https://www.bestpractices.dev/) | Verified self-assessment and disclosure procedures |

Verification matrix: use the Actions results for the applicable commit; confirm enabled workflows, required checks, scanner alerts, SBOM availability and release evidence. Recheck weekly, after security-relevant changes, and before release. Publish only verifiable, non-sensitive results; do not claim certification or zero vulnerabilities.

Independent penetration testing and formal certification require separate qualified assessment. No badge or successful scan guarantees absence of vulnerabilities.

## Canonical version and updates

The central baseline is [MSZ-SDS v1.0](https://github.com/agit8or1/security-assurance/blob/f3d602f444b258a1f91a3ef575b634dcad6eb4a6/SECURITY-STANDARD.md) (immutable revision `f3d602f444b258a1f91a3ef575b634dcad6eb4a6`). Review updates against this revision, propose pinned changes via pull request, and require the project's own CI before adopting. Do not fetch executable policy from a floating branch during a build.
