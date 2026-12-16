# Dependency audit and floors

Clientst0r installs its Python packages from `requirements.txt` (core), `requirements-graphql.txt` and
`requirements-optional.txt` (LDAP). This page explains how the floors are kept safe, how a release is checked, and
the result of the 2026-12-09 audit.

Each set is installed from a hash-locked file with `pip install --require-hashes`: `requirements-lock.txt` for the
core set (117.55), and `requirements-graphql-lock.txt` / `requirements-optional-lock.txt`, locked on top of the core
lock and installed together with it, for the optional sets (117.82). `scripts/check_requirements_lock.py` refuses a
lock that is missing, unhashed or out of step with its requirements file; `scripts/lock_requirements.sh` regenerates
all three.

## Why floors matter

`pip install -r requirements.txt` — what both update paths run (`deploy/update_instructions.sh` for
**Settings → Updates → Apply**, and `update.sh`) — keeps any installed version that still satisfies a requirement.
An existing installation therefore stays on the oldest version a range allows until the floor is raised. A clean
audit of what CI resolves *today* does not prove an existing installation is clean.

Three checks close that gap:

| Check | Where | Blocks |
|---|---|---|
| Installed packages satisfy every requirement, right after the install | `scripts/verify_requirements.py`, called by both update scripts; the in-app update rolls back when it fails | yes |
| Audit of each requirement at its **lowest permitted version** | `scripts/ci/requirement_floors.py` + pip-audit in `.github/workflows/security.yml` | yes |
| Audit of what CI resolves from the ranges today | pip-audit of all three files in `security.yml` | yes |
| Audit of each **hash lock** as installed — core, GraphQL, LDAP, build and the CI scanner environment (`scripts/ci/scanner-requirements.txt`) | pip-audit `--require-hashes` per lock in `security.yml` (117.111) | yes |
| What the **release image** really contains: requirement check, Django version, pip-audit of `pip freeze`, CycloneDX SBOM, named `clientst0r-<commit>-*` with the image digest in a manifest; attached to the tag's GitHub release; BuildKit SBOM and provenance attestations on the digest | `.github/workflows/docker-image.yml` | requirement check and audit: yes |

## Deployment version vs. CI-resolved version

They are different things and are reported separately:

* **CI-resolved** — the newest versions the ranges allow when CI runs (pip-audit of the requirement files).
* **Deployed** — what is installed in a given installation's virtual environment. Check it with
  `venv/bin/python scripts/verify_requirements.py requirements.txt` (and `venv/bin/pip freeze`); the release image's
  installed list and audit are the `dependencies-<commit>` artifacts of `docker-image.yml`.

## Audit of 2026-12-16 (v3.17.907 tree, 32260e775)

Scanners: pip-audit 2.10.1 (PyPI and OSV services) per lock file, OSV-Scanner 2.7.1 over the lock files, `npm audit`
for `sdk/typescript/agit8or-connect` (no dependencies), the OSV API for the vendored browser libraries, Trivy 0.77.0
(database of 2026-12-16) for the base image and the published v3.17.907 image (`ghcr.io/agit8or1/clientst0r`,
digest `sha256:a00f50c6…`).

| Environment | Packages | Advisories before | After |
|---|---|---|---|
| Application runtime (`requirements-lock.txt`) | 91 → 89 | 0 | 0 |
| GraphQL (`requirements-graphql-lock.txt`) | 10 → 8 | 0 | 0 |
| Optional LDAP (`requirements-optional-lock.txt`) | 3 | 0 | 0 |
| Build dependencies (`requirements-build-lock.txt`) | 5 | 0 | 0 |
| CI scanners (`scripts/ci/scanner-requirements.txt`) | 104 | 6 (mcp 5, wcmatch 1) | 0 |
| JavaScript: TypeScript SDK | 0 dependencies | 0 | 0 |
| JavaScript: vendored browser libraries (14) | 14 | 1 (quill, accepted in the register, no fix) | 1 |
| Release image, Debian packages | 563 findings, none with a fixed version (the build runs `apt-get upgrade`) | — | — |
| Release image, Python | setuptools 70.3.0 listed in pip's own vendored SBOM (register entry CVE-2025-47273); the installed setuptools is 84.2.1 | — | — |

The scanner lock was not audited by any CI step before 117.111, which is how the mcp and wcmatch advisories stayed
open while every application audit was clean. semgrep 1.189.0 (the newest release) declares `mcp==1.29.0` and
`wcmatch~=8.3`; `scripts/ci/scanner-overrides.txt` overrides exactly those two, with the advisories named, and
`scripts/ci/lock_scanner_requirements.sh` regenerates the lock with hashes. `pip check` in the scanner venv
reports the two overridden declarations; CI installs the lock with `--require-hashes --no-deps`.

Compatibility (2026-12-16, throwaway venvs): the scanner lock installs with `--require-hashes` on CPython 3.12.3
and 3.13.18; semgrep with the six CI rule sets reports the same 256 findings on the same 973 files before and
after (subset: vault, api, accounts, integrations, scripts, static/js) on both; ruff `--select S` (1772 findings,
gate clean), bandit (full tree), pip-audit and cyclonedx-py run on both. The application locks (core + GraphQL +
LDAP, build constraint) install with `--require-hashes` on both interpreters; `pip check` clean,
`verify_requirements.py`: 50 requirements checked, 0 unsatisfied; `manage.py check` clean.

Maintenance status (latest release on PyPI, 2026-12-16): bleach is marked *Inactive* upstream (117.113); the vendored
Quill 2.0.3 has had no release since 2024-11 (117.114). Packages whose latest release is several years old but
which are feature-complete and have no advisory (for example text-unidecode, html5lib, toml, defusedxml,
sortedcontainers, promise, graphql-relay) are noted, not changed. The base image is Debian 12 (bookworm), which is
in Debian LTS until 2028-06; a scan of the Debian 13 (trixie) variant shows no fewer HIGH findings today, so the
base stays.

## Audit of 2026-12-09 (v3.17.887 baseline e132db1)

Scanner: pip-audit 2.10.1 in a separate virtual environment.

| Set | Packages | Advisories |
|---|---|---|
| CI-resolved, all three requirement files (before and after this change) | 102 | 0 |
| Lowest permitted versions, before this change | 54 | 35 — filelock 4.2.1→4.2.12 (30, fixed in 4.3.0), python-ldap 3.4.0 (4, fixed in 3.4.5), dnspython 2.9 (1, fixed in 2.9.2) |
| Lowest permitted versions, after this change | 54 | 0 |
| Production installation (read with `pip freeze`, nothing changed) | 123 | 30 — filelock 4.2.4 |

Django: the production installation runs **6.0.9**. Django's own release notes list issues fixed in 6.0.10
(memory exhaustion in `MultiPartParser` with base64 uploads, `Vary` cache-key collisions, SSRF/log injection in
GeoDjango, password hash shown to view-only admins of non-default user models) and 6.0.11 (SQL injection in
`range`/`in` lookups under specific conditions, XSS in `truncatechars_html`, cache poisoning via dot segments, admin
changelist information leaks, GeoDjango `RasterField` file write and `OGRGeometry.wkb` overflow). pip-audit's
advisory data did not list them for 6.0.9 on the day of the audit, so the floor is raised from the release notes,
not from the scanner. Clientst0r does not use `RasterField`, `truncatechars_html`/`Truncator(html=True)` or `range`
lookups; the MultiPartParser issue applies to every installation (request bodies are parsed before sign-in).

Floors raised (v3.17.888): Django `>=6.0.11,<6.1` (was 6.0.8), filelock `>=4.3.0` (was 4.2.1), dnspython
`>=2.9.2` (was 2.9), python-ldap `>=3.4.5,<3.5` (was `==3.4.*`), and django-filter `>=25.1,<26` (same range as
`==25.*`, with a floor that exists on PyPI so it can be audited).

### Upgrade rehearsal

Throwaway virtual environments (not the production one), the update's own dependency command:

| Start | `verify_requirements.py` before | `pip install -r requirements.txt` | After | `verify_requirements.py` after |
|---|---|---|---|---|
| Django 6.0.9 | 1 unsatisfied (Django) | ok | Django 6.0.11 | 46 checked, 0 unsatisfied |
| Django 6.0.10 | 1 unsatisfied (Django) | ok | Django 6.0.11 | 46 checked, 0 unsatisfied |
| filelock 4.2.4 | 1 unsatisfied (filelock) | ok | filelock 4.4.1 | 0 unsatisfied; pip-audit of the result: clean |

The full test suite (12,013 tests) passed on Django 6.0.11 on 2026-12-09 before the v3.17.888 release.

### Not verified here

* The checks inside the release container run in `docker-image.yml` on the next push; Docker is not available to
  the development account on this host, so they were not run locally.
* A GitHub audit of the next release commit and image digest is what ties the report to the release; the local run
  above is tied to the requirement files of this change only.
