# Clientst0r — build environment for Anthropic's OSS Scanner
# (https://github.com/anthropics/oss-scanner).
#
# This is NOT the production image (that's ./Dockerfile). It builds an
# analysis image: the checkout at /src, every Python dependency installed,
# a migrated SQLite database, and the test suite already run once — so an
# agent with no network can read, run and test the app.
#
# The build has network access; everything after it runs offline.
# No real secrets are used: the keys in /src/.env are generated at build
# time and exist only inside this throwaway image.

FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Toolchain for mysqlclient + python-ldap, plus git (the updater code
# shells out to it) and openssh-client (netconfig's SSH collector).
# apt versions are not pinned on purpose (117.158): this throwaway analysis image takes the current Debian
# packages, and Debian drops superseded versions from its mirrors at every security update, so pinned
# versions would break the build instead of making it reproducible.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential pkg-config git curl ca-certificates \
        libmariadb-dev libmariadb-dev-compat \
        libldap2-dev libsasl2-dev \
        openssh-client \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first so they cache across source changes. Optional
# requirements (LDAP / AD auth) are installed too so that code path is
# importable and testable.
# Hash-locked like the production image (roadmap 117.55 / 117.82): pip refuses
# any file whose sha256 is not in the lock.
# Build dependencies of source builds (mysqlclient, python-ldap) hash-checked
# too (117.16): pip from the lock first (PIP_BUILD_CONSTRAINT needs pip >= 25.3).
COPY requirements.txt requirements-lock.txt requirements-optional.txt requirements-optional-lock.txt \
     requirements-build.txt requirements-build-lock.txt /tmp/req/
COPY scripts/check_requirements_lock.py scripts/locked_pip_requirement.py /tmp/req/
ENV PIP_BUILD_CONSTRAINT=/tmp/req/requirements-build-lock.txt
RUN python /tmp/req/check_requirements_lock.py --lock /tmp/req/requirements-lock.txt \
        --requirements /tmp/req/requirements.txt \
    && python /tmp/req/locked_pip_requirement.py /tmp/req/requirements-lock.txt > /tmp/req/pip-only.txt \
    && pip install --require-hashes --no-deps -r /tmp/req/pip-only.txt \
    && pip install --require-hashes -r /tmp/req/requirements-lock.txt \
    && (python /tmp/req/check_requirements_lock.py --lock /tmp/req/requirements-optional-lock.txt \
            --requirements /tmp/req/requirements-optional.txt --core-lock /tmp/req/requirements-lock.txt \
        && pip install --require-hashes -r /tmp/req/requirements-lock.txt -r /tmp/req/requirements-optional-lock.txt \
        || echo "WARNING: optional requirements (LDAP) failed to install")

# Non-root analysis user (roadmap 51.119). Dependencies are installed above
# as root into the system site-packages (read-only for this user); the
# checkout, its generated .env, the SQLite database, logs, media and uploads
# belong to `reviewer`, and every later step and command runs as that user.
# Nothing in the review flow needs root: the app, its migrations, the test
# suite and runserver all run unprivileged.
RUN useradd -m -u 10001 -s /bin/bash reviewer \
    && mkdir -p /src && chown reviewer:reviewer /src

# scanner contract: the checkout lives inside the image, at /src
COPY --chown=reviewer:reviewer . /src
WORKDIR /src
# reviewer (useradd -u 10001 above), by uid so the host can resolve it (117.158).
USER 10001

# Throwaway, per-image configuration. config/settings.py loads /src/.env
# with override=True. Production-like security settings (DEBUG off, 2FA
# required) except HTTPS redirect, since there is no TLS in the sandbox.
RUN python - <<'EOF'
import base64, os, secrets
env = {
    "DEBUG": "False",
    "SECRET_KEY": secrets.token_urlsafe(64),
    "API_KEY_SECRET": secrets.token_urlsafe(64),
    "APP_MASTER_KEY": base64.b64encode(os.urandom(32)).decode(),
    "DB_ENGINE": "sqlite3",
    "ALLOWED_HOSTS": "localhost,127.0.0.1,testserver",
    "SECURE_SSL_REDIRECT": "False",
    "SESSION_COOKIE_SECURE": "False",
    "CSRF_COOKIE_SECURE": "False",
    "REQUIRE_2FA": "True",
    "HIBP_ENABLED": "False",
    "UPLOAD_ROOT": "/src/uploads",
    "BASE_URL": "http://localhost:8000",
}
with open("/src/.env", "w") as f:
    f.writelines(f"{k}={v}\n" for k, v in env.items())
EOF

RUN mkdir -p /src/logs /src/media /src/uploads /src/static_collected \
    && python manage.py check \
    && python manage.py migrate --noinput \
    && python manage.py collectstatic --noinput >/dev/null

# Smoke-test the security core so we know the image works, but never fail
# the build on a test failure. The full suite takes longer than the
# scanner's build budget (each run rebuilds the test DB from migrations),
# so run it on demand instead:  python manage.py test --noinput
RUN timeout 900 python manage.py test --noinput vault accounts api \
    api_mobile.tests_reveal_fail_closed core.tests.test_client_ip \
    || echo "WARNING: smoke tests reported failures (or timed out)"

# An analysis image, not a service: nothing runs in it until an agent starts a
# command, so there is nothing for a container health check to probe.
HEALTHCHECK NONE

# To exercise the running app:
#   python manage.py createsuperuser
#   python manage.py runserver 127.0.0.1:8000
