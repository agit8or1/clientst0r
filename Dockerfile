# Clientst0r — production Dockerfile
#
# Multi-stage Python 3.13 build. Stage 1 compiles wheels with a full
# toolchain into a venv. Stage 2 copies the venv into a slim runtime
# image, runs the app as a non-root user.
#
# Build:  docker build -t clientst0r .
# Run:    docker compose up -d   (see docker-compose.yml)

# ─── Stage 1 — builder ────────────────────────────────────────────────
# Python 3.13 (51.141; CPython 3.13.18 in this digest). The hash locks are
# compiled on 3.12 and install unchanged on 3.13 (same package set when
# compiled on 3.13); CI runs the authorization inventory on both versions.
# Debian 12 (bookworm), pinned: python:3.12-slim moved to Debian 13, whose
# MariaDB 11.8 client tools refuse a server without TLS, and the bundled db
# service (mariadb:10.11) has none -- so the verified pre-migrate backup
# (mysqldump) failed and the entrypoint refused to migrate. Moving on means
# giving the db service TLS, not turning TLS off in the client.
# The base image is pinned by digest (provenance: the build uses exactly the
# image that was reviewed); Dependabot (.github/dependabot.yml, docker)
# proposes digest updates, and the runtime stage installs Debian's security
# updates on top, which the Trivy image scan in docker-image.yml checks.
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Toolchain for mysqlclient and any wheel that compiles natively.
# apt versions are not pinned on purpose (117.158): the base image is pinned by digest, and Debian drops
# superseded package versions from its mirrors at every security update, so pinned versions would break
# the build instead of making it reproducible.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libmariadb-dev \
        libmariadb-dev-compat \
        pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Dependencies only from the hash lock (roadmap 117.55): exact versions, and
# pip refuses any file whose sha256 is not in requirements-lock.txt. The check
# fails the build when the lock is missing or no longer matches requirements.txt.
# Build dependencies of source builds (mysqlclient) are hash-checked too
# (roadmap 117.16): PIP_BUILD_CONSTRAINT points pip at requirements-build-lock.txt.
# It needs pip >= 25.3, so the venv's pip is first replaced by the lock's own
# pinned, hash-checked pip.
COPY requirements.txt requirements-lock.txt requirements-build.txt requirements-build-lock.txt /tmp/deps/
COPY scripts/check_requirements_lock.py scripts/locked_pip_requirement.py /tmp/deps/
RUN python /tmp/deps/check_requirements_lock.py --lock /tmp/deps/requirements-lock.txt \
        --requirements /tmp/deps/requirements.txt \
    && python /tmp/deps/locked_pip_requirement.py /tmp/deps/requirements-lock.txt > /tmp/deps/pip-only.txt \
    && pip install --require-hashes --no-deps -r /tmp/deps/pip-only.txt \
    && PIP_BUILD_CONSTRAINT=/tmp/deps/requirements-build-lock.txt \
        pip install --require-hashes -r /tmp/deps/requirements-lock.txt


# ─── Stage 2 — runtime ────────────────────────────────────────────────
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    DJANGO_SETTINGS_MODULE=config.settings

# Runtime libs only: mariadb client library, the mariadb client tools
# (mysqldump / mysql: the pre-upgrade backup and its restore test), curl (used
# by HEALTHCHECK) and ping (scheduled WAN connection checks; Docker's default
# ping_group_range lets the non-root user send ICMP echo).
# apt versions are not pinned on purpose (117.158): the base image is pinned by digest, and Debian drops
# superseded package versions from its mirrors at every security update, so pinned versions would break
# the build instead of making it reproducible.
# hadolint ignore=DL3008
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends \
        libmariadb3 \
        mariadb-client \
        curl \
        iputils-ping \
    && rm -rf /var/lib/apt/lists/* \
    && /usr/local/bin/python -m pip uninstall --yes --quiet pip

# The base image's own pip is removed above (roadmap 51.141): the app runs from
# /opt/venv, which has the lock's pinned pip, and the base pip's vendored
# libraries (listed in its SBOM) were what the image scan blocked on with the
# Python 3.13 base (older urllib3 and msgpack inside pip 26.2.2).

# Copy the prebuilt venv from the builder stage.
COPY --from=builder /opt/venv /opt/venv

# Non-root runtime user. uid 1000 is the common host-default — matches
# typical bind-mount ownership without extra chown gymnastics.
RUN useradd -m -u 1000 clientst0r \
    && mkdir -p /app /app/logs /app/media /app/static_collected /app/backups /var/lib/itdocs/uploads /var/log/itdocs \
    && chown -R clientst0r:clientst0r /app /var/lib/itdocs /var/log/itdocs \
    && chmod 750 /var/log/itdocs

# The AI gateway worker's own user (Phase 57.3, OPTIONAL AI; the
# `ai-gateway` compose profile). Primary group `clientst0r`, so it can read
# the code (files are 644, nothing in /app is group-writable) and share the
# gateway key directory with the app, which reads public.key only.
# private.key is 0600 and owned by this user. The worker never gets .env.
RUN useradd -M -u 1001 -g clientst0r -s /usr/sbin/nologin clientst0r-ai \
    && mkdir -p /var/lib/clientst0r/ai-gateway \
    && chown clientst0r-ai:clientst0r /var/lib/clientst0r/ai-gateway \
    && chmod 750 /var/lib/clientst0r/ai-gateway

WORKDIR /app

# Copy source. .dockerignore keeps node_modules, venvs, db files,
# .git, mobile/, local_apps/, etc. out of the context.
COPY --chown=clientst0r:clientst0r . /app/

# clientst0r (useradd -u 1000 above), by uid so the host can resolve it (117.158).
USER 1000

# collectstatic is intentionally NOT run during build. It needs
# SECRET_KEY / ALLOWED_HOSTS / DB settings which only exist at run
# time. The entrypoint runs it after env is wired up.

EXPOSE 8000

# Healthcheck hits the dedicated /health/ endpoint added in v3.17.490.
HEALTHCHECK --interval=30s --timeout=10s --start-period=30m --retries=3 \
    CMD ["/bin/sh", "-c", "curl -fsS http://localhost:8000/health/ || exit 1"]

# Entrypoint waits for DB + runs migrations + collectstatic, then
# execs CMD.
COPY --chown=clientst0r:clientst0r docker-entrypoint.sh /app/docker-entrypoint.sh
RUN chmod +x /app/docker-entrypoint.sh
ENTRYPOINT ["/app/docker-entrypoint.sh"]

# --timeout 300: AI documentation generation (especially local Ollama models
# on CPU) legitimately runs for several minutes. A shorter worker timeout gets
# the worker SIGKILLed mid-request, so the browser receives gunicorn's HTML 500
# page instead of our JSON error ("Server returned HTML instead of JSON" — #138).
# Provider HTTP timeouts are capped below this so a genuinely stuck model
# returns a clean JSON error before the worker is reaped.
CMD ["gunicorn", "config.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "4", \
     "--timeout", "300", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
