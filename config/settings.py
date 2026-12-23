"""
Django settings for Clientst0r
"""
import os
from pathlib import Path
from dotenv import load_dotenv
from django.utils.translation import gettext_lazy as _
from .version import get_version

# Load environment variables.
# override=True so the .env file is authoritative over any stale variables
# already present in the process environment. This matters for the in-app
# Settings → AI & LLM page, which writes keys to .env and reloads gunicorn:
# under Docker Compose, `env_file: .env` injects the (often empty) keys into
# the container environment at startup, and a plain load_dotenv() would NOT
# overwrite them — so a key saved via the UI would never take effect (#137).
#
# The AI gateway worker may run as its own OS user (clientst0r-ai, see
# deploy/setup-ai-gateway-user.sh) that is deliberately unable to read .env,
# which holds APP_MASTER_KEY. It gets its settings from the environment its
# launcher passes instead, so an unreadable .env is skipped for that process
# only; for every other process it is still an error.
#
# Only the .env next to this checkout is read (51.163). A bare load_dotenv()
# searches every parent directory, so a development worktree or a scratch copy
# inside an install would silently load that install's .env (its database,
# keys and feature switches).
DOTENV_PATH = Path(__file__).resolve().parent.parent / '.env'
try:
    load_dotenv(DOTENV_PATH, override=True)
except PermissionError:
    if os.environ.get('CLIENTST0R_PROCESS_ROLE') != 'ai_gateway':
        raise

# The AI gateway worker (config/settings_ai_gateway.py) runs from this same
# file but must never hold the vault master key or any other secret: it only
# needs the database and its own gateway private key. Its launcher sets
# CLIENTST0R_PROCESS_ROLE=ai_gateway; every secret-looking variable that
# .env just loaded is dropped again before anything below reads it, and the
# few settings that must be non-empty get throwaway per-process values.
# DB_PASSWORD is the one secret it keeps: the worker reads and writes its
# rows through the database by design, and without it a MariaDB/MySQL
# install's worker could not connect at all.
AI_GATEWAY_ROLE = 'worker' if os.environ.get('CLIENTST0R_PROCESS_ROLE') == 'ai_gateway' else ''
_AI_GATEWAY_KEEP = ('AI_GATEWAY_KEY_DIR', 'DB_PASSWORD')
if AI_GATEWAY_ROLE:
    import secrets as _secrets
    for _name in list(os.environ):
        if (any(t in _name for t in ('KEY', 'SECRET', 'TOKEN', 'PASSWORD', 'PASSWD', 'CREDENTIAL'))
                and _name not in _AI_GATEWAY_KEEP):
            del os.environ[_name]
    os.environ['SECRET_KEY'] = _secrets.token_urlsafe(48)
    os.environ['API_KEY_SECRET'] = _secrets.token_urlsafe(48)

# Build paths
BASE_DIR = Path(__file__).resolve().parent.parent

# Version
VERSION = get_version()

# Security settings
DEBUG = os.getenv('DEBUG', 'False').lower() == 'true'

# SECRET_KEY must be set in production
SECRET_KEY = os.getenv('SECRET_KEY')
if not SECRET_KEY:
    if DEBUG:
        # FIX: Generate unique development key instead of hardcoded value
        # This prevents accidental use of predictable key if DEBUG left True in production
        import socket
        import hashlib
        hostname = socket.gethostname()
        # Generate unique key based on hostname + base directory path
        unique_seed = f"{hostname}-{BASE_DIR}-django-dev-key"
        SECRET_KEY = 'django-insecure-' + hashlib.sha256(unique_seed.encode()).hexdigest()
    else:
        raise ValueError("SECRET_KEY environment variable must be set in production")

# ALLOWED_HOSTS - Support for multiple domains
# In DEBUG mode, allow all hosts for flexibility
# In production, use environment variable with wildcard support
if DEBUG:
    ALLOWED_HOSTS = ['*']  # Allow all hosts in development
else:
    # Production: Use env var with support for wildcards like *.example.com
    allowed_hosts_env = os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1')
    ALLOWED_HOSTS = [host.strip() for host in allowed_hosts_env.split(',') if host.strip()]

# Optional dedicated host for the customer portal (core/portal_surface.py).
# When set here it overrides Settings -> General -> Portal host name and is
# added to ALLOWED_HOSTS (and so to the CSRF origins generated below). A host
# saved in the settings page instead must already be in ALLOWED_HOSTS; the
# page refuses one that is not.
PORTAL_HOSTNAME = os.getenv('PORTAL_HOSTNAME', '').strip().lower()
if PORTAL_HOSTNAME and '*' not in ALLOWED_HOSTS and PORTAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(PORTAL_HOSTNAME)

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',

    # Third party
    'rest_framework',
    # Kept only for migration history (field_ops 0002 and api_mobile
    # 0001/0002 reference it; its rows are hashed into
    # api_mobile.MobileAuthToken and deleted). Nothing authenticates with it.
    'rest_framework.authtoken',
    'django_filters',
    'django_otp',
    'django_otp.plugins.otp_totp',
    'django_otp.plugins.otp_static',
    'two_factor',
    'axes',

    # Local apps
    'core.apps.CoreConfig',
    'accounts.apps.AccountsConfig',
    'vault.apps.VaultConfig',
    'assets.apps.AssetsConfig',
    'docs.apps.DocsConfig',
    'readiness.apps.ReadinessConfig',
    'licensing.apps.LicensingConfig',
    'files.apps.FilesConfig',
    'audit.apps.AuditConfig',
    'api.apps.ApiConfig',
    'api_mobile.apps.ApiMobileConfig',
    'integrations.apps.IntegrationsConfig',
    'monitoring.apps.MonitoringConfig',
    'processes.apps.ProcessesConfig',
    'locations.apps.LocationsConfig',
    'imports.apps.ImportsConfig',
    'reports.apps.ReportsConfig',
    'executive.apps.ExecutiveConfig',
    'vehicles.apps.VehiclesConfig',
    'inventory.apps.InventoryConfig',
    'scheduling.apps.SchedulingConfig',
    'psa.apps.PsaConfig',
    'psa.routing.apps.TicketRoutingConfig',
    'psa.support_workflows.apps.SupportWorkflowsConfig',
    'service_intelligence.apps.ServiceIntelligenceConfig',  # Phase 115
    'customer360.apps.Customer360Config',  # Phase 116 Customer 360
    'psa_ai.apps.PsaAiConfig',
    'tech_access.apps.TechAccessConfig',
    'rmm_permissions.apps.RmmPermissionsConfig',
    'portal.apps.PortalConfig',
    'resourcing.apps.ResourcingConfig',
    'crm.apps.CrmConfig',
    'security_alerts.apps.SecurityAlertsConfig',
    'backup_monitoring.apps.BackupMonitoringConfig',
    'mdm.apps.MdmConfig',
    'compliance.apps.ComplianceConfig',
    'field_ops.apps.FieldOpsConfig',
    'statuspage.apps.StatusPageConfig',
    'netconfig.apps.NetConfigConfig',
    'network_discovery.apps.NetworkDiscoveryConfig',
    'hardware.apps.HardwareConfig',
    'office.apps.OfficeConfig',
    'contracts.apps.ContractsConfig',
    'pricing.apps.PricingConfig',
    'advisor.apps.AdvisorConfig',
    'pulse.apps.PulseConfig',
    'oidc_sso.apps.OidcSsoConfig',
    'payments.apps.PaymentsConfig',
    'tax.apps.TaxConfig',
    'connect.apps.ConnectConfig',  # Agit8or Connect (app-to-app); off unless AGIT8OR_CONNECT_ENABLED
    'api_access.apps.ApiAccessConfig',  # API and webhook network rules (Phase 81)
    'events.apps.EventsConfig',  # Shared operational event layer (Phase 82)
    'health_score.apps.HealthScoreConfig',
    'threat_exposure.apps.ThreatExposureConfig',  # Phase 118 Threat & Exposure Assessment
    'onboarding.apps.OnboardingConfig',
]

# Optional apps - only add if installed (allows updates without dependencies).
# find_spec, not import: importing graphene_django here reads Django settings
# while this module is half-loaded, so graphene cached an empty GRAPHENE
# config and every GraphQL request failed with "A Schema is required".
from importlib.util import find_spec as _find_spec
for _optional_app in ('graphene_django', 'corsheaders'):
    if _find_spec(_optional_app) is not None:
        INSTALLED_APPS.append(_optional_app)

MIDDLEWARE = [
    # First: forwarding headers (X-Forwarded-Proto, ...) only from a trusted proxy.
    'core.proxy_headers.TrustedProxyHeadersMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'core.security_headers_middleware.SecurityHeadersMiddleware',  # Enhanced security headers
    'core.csp_middleware.ContentSecurityPolicyMiddleware',  # CSP header + per-request nonce
    'whitenoise.middleware.WhiteNoiseMiddleware',
    # While an upgrade migrates the database: a 503 "updating" page, no DB access (51.154).
    'core.maintenance.MaintenanceModeMiddleware',
    'django.middleware.gzip.GZipMiddleware',  # Compress responses
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.locale.LocaleMiddleware',
    'django.middleware.common.CommonMiddleware',
    'api_access.enforce.ApiAccessMiddleware',  # API / webhook network rules; web pages untouched
    'api.concurrency.ApiKeyConcurrencyMiddleware',  # frees per-key concurrency leases (81.4)
    'core.portal_surface.PortalHostMiddleware',  # optional dedicated portal host name
    'core.csrf_middleware.MultiDomainCsrfViewMiddleware',  # Custom CSRF for multi-domain support
    'core.middleware.SignedOutJsonMiddleware',  # polled JSON status APIs: 401, never a login redirect
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'accounts.middleware.SessionEpochMiddleware',  # sign out everywhere (session epoch)
    'core.firewall_middleware.FirewallMiddleware',  # IP and GeoIP firewall (after auth for request.user)
    'django_otp.middleware.OTPMiddleware',
    'core.portal_surface.PortalUserGuardMiddleware',  # customer users stay on the portal surface
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'axes.middleware.AxesMiddleware',
    'core.middleware.CurrentOrganizationMiddleware',
    'accounts.middleware.SectionPermissionMiddleware',  # vault_view / docs_view / assets_view by URL prefix
    'core.org_context_guard.OrgContextGuardMiddleware',  # refuse saves made after switching client in another tab
    'accounts.middleware.SessionIdleTimeoutMiddleware',
    'accounts.middleware.Enforce2FAMiddleware',
    'accounts.middleware.UserLanguageMiddleware',
    'core.ai_abuse_control.AIAbuseControlMiddleware',  # AI endpoint protection
    'audit.middleware.AuditLoggingMiddleware',
    'tech_access.middleware.ReadTrackingMiddleware',  # theft detection + containment
    'core.workspace.WorkspaceMiddleware',  # default saved list views + recent devices
    'core.palette.RecentPageMiddleware',  # top-bar Recent menu + command palette
    'core.offline_pages.OfflinePageMiddleware',  # 21.1: which pages the service worker may keep offline
]

# Optional middleware - only add if dependencies are installed
import importlib.util as _importlib_util
if _importlib_util.find_spec('corsheaders') is not None:
    # Insert CORS middleware early in the stack (after WhiteNoise, before sessions)
    MIDDLEWARE.insert(MIDDLEWARE.index('whitenoise.middleware.WhiteNoiseMiddleware'),
                      'corsheaders.middleware.CorsMiddleware')

ROOT_URLCONF = 'config.urls'

# Flash message levels -> Bootstrap alert classes (Django's own tag for
# messages.error() is "error", which no stylesheet defines).
from django.contrib.messages import constants as _msg
MESSAGE_TAGS = {
    _msg.DEBUG: 'secondary',
    _msg.INFO: 'info',
    _msg.SUCCESS: 'success',
    _msg.WARNING: 'warning',
    _msg.ERROR: 'danger',
}

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.organization_context',
                'accounts.context_processors.user_theme',
                # 64.8: hide report export buttons without reports_export.
                'accounts.context_processors.report_export',
                # "Help Us Grow" destinations — the support modal is in
                # base.html on every page, so no view can supply them.
                'core.context_processors.support_links',
                'core.context_processors.csp_nonce',
                'core.context_processors.default_password_warning',
                'core.dashboard_views.role_ui_defaults',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Database
# Supports both MariaDB (production) and SQLite (local testing)
DB_ENGINE = os.getenv('DB_ENGINE', 'mysql')

if DB_ENGINE == 'sqlite3':
    # SQLite (small installs, development).
    #
    # SQLITE_JOURNAL_MODE (default WAL): readers never wait for a writer and
    # a writer waits for readers no longer, which is what kept sign-ins
    # failing while a long write ran. WAL needs the database on a local
    # disk (not NFS/SMB); set SQLITE_JOURNAL_MODE=DELETE there. With WAL,
    # recent commits live in db.sqlite3-wal until a checkpoint: copy the
    # database only through SQLite's backup API (manage.py backup,
    # upgrade_backup, core/upgrade/snapshot.py), never with cp.
    # synchronous=NORMAL is the WAL setting that keeps the database
    # consistent after a crash (a power cut may drop the last commits).
    # Every atomic() block starts as BEGIN IMMEDIATE, so two writers queue
    # for the lock (busy timeout) instead of one failing with "database is
    # locked" when its read upgrades to a write.
    _SQLITE_JOURNAL = os.getenv('SQLITE_JOURNAL_MODE', 'WAL').strip().upper() or 'WAL'
    if _SQLITE_JOURNAL not in ('WAL', 'DELETE', 'TRUNCATE', 'PERSIST'):
        _SQLITE_JOURNAL = 'WAL'
    _SQLITE_INIT = [f'PRAGMA journal_mode={_SQLITE_JOURNAL}', 'PRAGMA busy_timeout=20000']
    if _SQLITE_JOURNAL == 'WAL':
        _SQLITE_INIT += ['PRAGMA synchronous=NORMAL', 'PRAGMA journal_size_limit=67108864']
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
            'OPTIONS': {
                'timeout': 20,
                'transaction_mode': 'IMMEDIATE',
                'init_command': ';'.join(_SQLITE_INIT),
            },
            # Keep a worker's connection for a minute instead of opening
            # (and re-running the PRAGMAs) on every request.
            'CONN_MAX_AGE': int(os.getenv('SQLITE_CONN_MAX_AGE', '60')),
            'CONN_HEALTH_CHECKS': True,
        }
    }
    # Test runs only: a file test database instead of Django's in-memory one. In shared-cache memory mode a test
    # that touches the database from a second thread fails with "database table is locked", and that error crashes
    # the parallel test pool (the CI coverage run, 117.154). core/testing_runner.py checkpoints the WAL before
    # each worker copy.
    if os.getenv('SQLITE_TEST_NAME'):
        DATABASES['default']['TEST'] = {'NAME': os.getenv('SQLITE_TEST_NAME')}
else:
    # MariaDB for production
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': os.getenv('DB_NAME', 'itdocs'),
            'USER': os.getenv('DB_USER', 'itdocs'),
            'PASSWORD': os.getenv('DB_PASSWORD', ''),
            'HOST': os.getenv('DB_HOST', 'localhost'),
            'PORT': os.getenv('DB_PORT', '3306'),
            'OPTIONS': {
                'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
                'charset': 'utf8mb4',
            },
            'CONN_MAX_AGE': 600,  # Keep connections open for 10 minutes (connection pooling)
        }
    }

# django-ratelimit's key='ip' uses the client address behind trusted proxies
# (Settings → trusted proxies), not the proxy's own address (SR-11).
RATELIMIT_IP_META_KEY = 'core.client_ip.ratelimit_ip'

# Caching - Use locmem cache (in-memory) for better compatibility
# Database cache requires running createcachetable which may not be done on all systems
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'client-st0r-cache',
        'TIMEOUT': 300,  # 5 minutes default timeout
        'OPTIONS': {
            'MAX_ENTRIES': 10000,  # Maximum number of cache entries
        }
    }
}

# Rate-limit counters (django-ratelimit decorators and DRF throttles) must be
# shared by every application worker, or each worker counts separately and a
# limit is multiplied by the worker count. They live in a file cache in a
# private directory (0700, owned by the app user; never a shared /tmp, since
# the file cache unpickles what it reads). If that directory cannot be used,
# or under `manage.py test`, the per-process cache is used as before.
def _private_cache_dir(path):
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
        st = os.stat(path)
        return st.st_uid == os.getuid() and not (st.st_mode & 0o077)
    except (OSError, AttributeError):
        return False


import sys as _sys_cache
from config.shared_cache import shared_cache_config as _shared_cache_config  # noqa: E402
RATELIMIT_CACHE_DIR = os.getenv('RATELIMIT_CACHE_DIR', str(BASE_DIR / 'var' / 'ratelimit-cache'))
_UNDER_TEST = len(_sys_cache.argv) > 1 and _sys_cache.argv[1] == 'test'
# SHARED_CACHE_BACKEND (roadmap 59.12): unset/'file' keeps the per-host file
# cache below; 'database' puts these counters and tokens in the shared database,
# required when two or more application hosts serve one install
# (docs/HIGH_AVAILABILITY.md, config/shared_cache.py). Under `manage.py test`
# the per-process cache is used as before (cache.clear() resets both).
SHARED_CACHE_BACKEND = '' if _UNDER_TEST else os.getenv('SHARED_CACHE_BACKEND', '')
CACHES['ratelimit'] = _shared_cache_config(
    SHARED_CACHE_BACKEND,
    file_dir_ok=not _UNDER_TEST and _private_cache_dir(RATELIMIT_CACHE_DIR),
    file_dir=RATELIMIT_CACHE_DIR,
    default_cache=CACHES['default'],
)
RATELIMIT_USE_CACHE = 'ratelimit'

# Scheduler runner lease (roadmap 59.12, core/scheduler_lease.py): seconds a
# runner's lease lasts without renewal. A standby host takes over this long
# after the runner host stops. Renewed every third of it while a run lasts.
SCHEDULER_LEASE_SECONDS = int(os.getenv('SCHEDULER_LEASE_SECONDS', '120') or 120)

# Coordinated upgrades (roadmap 59.18, core/upgrade/coordination.py).
# CLUSTER_MULTI_HOST=True declares an install served by two or more application
# hosts: the updater then refuses the automatic (nightly) upgrade and refuses a
# manual one while another host's scheduler ran in the last
# CLUSTER_HOST_ALIVE_SECONDS, and every host reads the database-backed
# maintenance flag. Unset (the default) keeps single-host behaviour; a second
# host seen in the scheduler heartbeats is then only reported as a warning.
CLUSTER_MULTI_HOST = os.getenv('CLUSTER_MULTI_HOST', 'False').strip().lower() in ('1', 'true', 'yes', 'on')
# The name this host uses in heartbeats and the upgrade lock (default: hostname).
CLUSTER_HOST_ID = os.getenv('CLUSTER_HOST_ID', '').strip()
CLUSTER_HOST_ALIVE_SECONDS = int(os.getenv('CLUSTER_HOST_ALIVE_SECONDS', '180') or 180)
# Lifetime of the database upgrade lock without renewal (renewed every minute
# while an upgrade runs on a multi-host install).
UPGRADE_LOCK_SECONDS = int(os.getenv('UPGRADE_LOCK_SECONDS', '1200') or 1200)

# Password validation & hashing
# Django reads PASSWORD_HASHERS. Until v3.17.650 this list was assigned to
# AUTH_PASSWORD_HASHERS, which Django ignores, so PBKDF2 (the default) was
# used. Existing PBKDF2 hashes still verify and are upgraded to Argon2 at
# each user's next sign-in.
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    # Minimum length + special-character rule come from Settings → Security
    # (or PASSWORD_MIN_LENGTH / PASSWORD_REQUIRE_SPECIAL in the environment).
    {'NAME': 'core.security_policy.SystemPasswordPolicyValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'accounts.default_password.PublishedPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Authentication backends
AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    # Refuses the password install.sh published before v3.17.895, on every sign-in path
    # (accounts/default_password.py). Second, so Axes lockouts still apply.
    'accounts.default_password.RefusePublishedPasswordBackend',
    'accounts.azure_auth.AzureADBackend',  # Azure AD SSO
    'django.contrib.auth.backends.ModelBackend',
    # LDAP / Active Directory sign-in. Optional and off by default; configured
    # in Settings -> Directory Services (core.SystemSetting), re-read on every
    # attempt. Stays after ModelBackend so local accounts (incl. a break-glass
    # superuser) never depend on the directory. Axes stays first so lockouts
    # apply to LDAP attempts too. Needs python-ldap + django-auth-ldap
    # (requirements-optional.txt); without them it is a no-op.
    'accounts.ldap_backend.ClientSt0rLDAPBackend',
    # Generic OIDC single sign-on (oidc_sso). Never accepts credentials:
    # it only names the backend of sessions the OIDC callback signed in.
    'oidc_sso.backends.OIDCBackend',
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'America/New_York'  # Eastern Time (handles EST/EDT automatically)
USE_I18N = True
USE_TZ = True

LANGUAGES = [
    ('en-us', _('English (US)')),
    ('es',    _('Spanish')),
    ('fr',    _('French')),
    ('de',    _('German')),
    ('pt-br', _('Portuguese (Brazil)')),
]

LOCALE_PATHS = [BASE_DIR / 'locale']

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'static_collected'
STATICFILES_DIRS = [BASE_DIR / 'static']

# WhiteNoise configuration for static file serving
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# Under `manage.py test`, resolve {% static %} without the manifest.
#
# CompressedManifestStaticFilesStorage looks every static reference up in
# staticfiles.json, which is a build artefact produced by collectstatic. View
# tests render real templates, so the moment a new stylesheet is added to
# base.html the whole view suite errors with "Missing staticfiles manifest
# entry" until somebody runs collectstatic — a failure about the build state of
# the checkout, not about the code under test.
#
# Deployment is unaffected: update.sh runs collectstatic (step 4/5) and so does
# docker-entrypoint.sh, so the manifest is always regenerated before the app
# serves a request.
import sys as _sys_static
if 'test' in _sys_static.argv:
    STORAGES['staticfiles']['BACKEND'] = (
        'django.contrib.staticfiles.storage.StaticFilesStorage'
    )

# Media files (private, served via X-Accel-Redirect)
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
UPLOAD_ROOT = Path(os.getenv('UPLOAD_ROOT', '/var/lib/itdocs/uploads'))
# Days an uploaded import file or a staged migration attachment is kept
# when its import has not finished (imports.retention; finished imports
# lose theirs at the next hourly run). Imported records are never deleted.
IMPORT_STAGING_RETENTION_DAYS = int(os.getenv('IMPORT_STAGING_RETENTION_DAYS', '7'))

# Upload size limits (match nginx client_max_body_size)
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # 10MB in memory
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # 10MB in memory
DATA_UPLOAD_MAX_NUMBER_FIELDS = 10000  # Allow large forms (e.g., bulk imports)

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Security settings
# In DEBUG mode, allow HTTP cookies (for development/testing)
# In production, enforce HTTPS
if DEBUG:
    SESSION_COOKIE_SECURE = os.getenv('SESSION_COOKIE_SECURE', 'False').lower() == 'true'
    CSRF_COOKIE_SECURE = os.getenv('CSRF_COOKIE_SECURE', 'False').lower() == 'true'
else:
    SESSION_COOKIE_SECURE = os.getenv('SESSION_COOKIE_SECURE', 'True').lower() == 'true'
    CSRF_COOKIE_SECURE = os.getenv('CSRF_COOKIE_SECURE', 'True').lower() == 'true'

# Security policy precedence (core/security_policy.py): an environment
# variable that is explicitly set is an operator override and wins (the UI
# shows it read-only); otherwise the value saved in Settings → Security
# applies; otherwise the built-in default. The *_ENV-derived settings below
# are None when the variable is unset.
def _env_set(name):
    return os.getenv(name, '').strip() != ''


def _env_int(name):
    return int(os.getenv(name)) if _env_set(name) else None


def _env_bool(name):
    return os.getenv(name).strip().lower() in ('1', 'true', 'yes', 'on') if _env_set(name) else None


# Maximum session length (absolute, from sign-in), enforced by
# accounts.middleware.SessionIdleTimeoutMiddleware. Default 8 h (saved setting).
SESSION_ABSOLUTE_TIMEOUT = _env_int('SESSION_COOKIE_AGE')  # seconds, or None
# Session-store lifetime: the env value when set, else a 7-day backstop (the
# UI maximum) so the store never cuts a session shorter than the policy; the
# middleware applies the real limits.
SESSION_COOKIE_AGE = SESSION_ABSOLUTE_TIMEOUT or 7 * 24 * 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = os.getenv('SESSION_EXPIRE_AT_BROWSER_CLOSE', 'True').lower() == 'true'
SESSION_IDLE_TIMEOUT = _env_int('SESSION_IDLE_TIMEOUT')  # seconds, or None → saved setting (default 60 min)
# Mobile app token lifetime in days (8.22): default 90; 0 = no expiry (shown as a
# warning on the security features page); invalid → default + logged warning.
# Validation and the upgrade rule for older tokens: api_mobile/token_ttl.py.
from api_mobile.token_ttl import settings_ttl_days as _mobile_token_ttl_days  # noqa: E402
MOBILE_TOKEN_TTL_DAYS = _mobile_token_ttl_days(os.getenv('MOBILE_TOKEN_TTL_DAYS'))
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_HTTPONLY = False  # Must be False so JS can read csrftoken cookie for AJAX POST requests
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_FAILURE_VIEW = 'core.csrf_failure.csrf_failure'  # friendly page; already-signed-in login resubmits continue (v3.17.624)

# CSRF Trusted Origins - Multi-domain support for HTTPS
# Required for POST requests when using HTTPS
csrf_origins_env = os.getenv('CSRF_TRUSTED_ORIGINS', '')
if csrf_origins_env:
    # Use explicit env var if provided (comma-separated full URLs)
    CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in csrf_origins_env.split(',') if origin.strip()]
elif DEBUG:
    # In DEBUG mode with wildcard ALLOWED_HOSTS, we need to be permissive
    # Add common development origins
    CSRF_TRUSTED_ORIGINS = [
        'http://localhost:8000',
        'http://127.0.0.1:8000',
        'https://localhost:8000',
        'https://127.0.0.1:8000',
    ]

    # Auto-detect all local IP addresses and add them to trusted origins
    import socket
    try:
        # Get hostname and primary IP
        hostname = socket.gethostname()
        local_ip = socket.gethostbyname(hostname)
        if local_ip and local_ip != '127.0.0.1':
            CSRF_TRUSTED_ORIGINS.extend([
                f'http://{local_ip}:8000',
                f'https://{local_ip}:8000',
            ])

        # Also try to get all network interfaces
        import socket
        addrs = socket.getaddrinfo(hostname, None)
        for addr in addrs:
            ip = addr[4][0]
            if ip and ip not in ['127.0.0.1', '::1'] and ':' not in ip:  # Skip loopback and IPv6
                CSRF_TRUSTED_ORIGINS.extend([
                    f'http://{ip}:8000',
                    f'https://{ip}:8000',
                ])
    except Exception:
        pass
else:
    # In production, auto-generate from ALLOWED_HOSTS
    # http:// origins only when the install does not redirect to HTTPS: with the
    # redirect on, no legitimate form is ever posted from a plain-HTTP page.
    _https_only = os.getenv('SECURE_SSL_REDIRECT', 'True').lower() == 'true'
    CSRF_TRUSTED_ORIGINS = []
    for host in ALLOWED_HOSTS:
        if host and host != '*':
            CSRF_TRUSTED_ORIGINS.append(f'https://{host}')
            if not _https_only:
                CSRF_TRUSTED_ORIGINS.append(f'http://{host}')

# Security Headers - Enhanced for Production
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
SECURE_SSL_REDIRECT = os.getenv('SECURE_SSL_REDIRECT', 'False' if DEBUG else 'True').lower() == 'true'

# HSTS - Strict Transport Security (31536000 = 1 year in production)
# Start with shorter duration, increase to 1 year after testing
SECURE_HSTS_SECONDS = int(os.getenv('SECURE_HSTS_SECONDS', '0' if DEBUG else '31536000'))
# includeSubDomains is OPT-IN — auto-cascading would force HTTPS on every
# sibling subdomain (e.g. mail.example.com), which is rarely what an admin
# wants on first enable. Set SECURE_HSTS_INCLUDE_SUBDOMAINS=True only after
# verifying every public subdomain has a valid TLS cert.
SECURE_HSTS_INCLUDE_SUBDOMAINS = (
    SECURE_HSTS_SECONDS > 0
    and os.getenv('SECURE_HSTS_INCLUDE_SUBDOMAINS', 'False').lower() == 'true'
)
SECURE_HSTS_PRELOAD = os.getenv('SECURE_HSTS_PRELOAD', 'False').lower() == 'true'  # Only enable after 1 year+ HSTS

# security.W003 matches only Django's own CSRF middleware path and so always
# fired for core.csrf_middleware.MultiDomainCsrfViewMiddleware (a subclass).
# core.security_checks.check_csrf_middleware (core.E052) replaces it: an error,
# on every check, when MIDDLEWARE holds no CsrfViewMiddleware subclass.
SILENCED_SYSTEM_CHECKS = ['security.W003']

# Proxy SSL Header (for Gunicorn behind nginx/caddy)
# Set this if you're behind a reverse proxy that terminates SSL
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https') if not DEBUG else None

# Referrer Policy - Don't leak URLs to external sites
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'

# Cross-Origin-Opener-Policy (COOP) - Only enable for HTTPS
# Browsers reject this header on HTTP (non-localhost), so only set it when using HTTPS
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin' if SECURE_SSL_REDIRECT else None

# Content Security Policy — sent on every HTML response by
# core.csp_middleware.ContentSecurityPolicyMiddleware (uses Django's built-in
# nonce support; templates put nonce="{{ csp_nonce }}" on inline <script>).
#
# CSP_REPORT_ONLY (default False since v3.17.890: enforced): True sends
# Content-Security-Policy-Report-Only instead, so violations are only reported
# to the `security.csp` log and nothing is blocked (a temporary fallback if a
# page breaks; the policy has no 'unsafe-inline' or 'unsafe-eval' for scripts).
# CSP_REPORT_URI: where browsers POST violation reports (logged, rate
# limited). Set to an empty string to send no report directive.
# CSP_ENABLED=False turns the header off entirely (emergency escape hatch).
from django.utils.csp import CSP as _CSP
CSP_ENABLED = os.getenv('CSP_ENABLED', 'True').lower() == 'true'
CSP_REPORT_ONLY = os.getenv('CSP_REPORT_ONLY', 'False').lower() == 'true'
CSP_REPORT_URI = os.getenv('CSP_REPORT_URI', '/csp-report/')


def _csp_hosts(raw):
    """Parse a comma-separated list of image sources: https://host,
    https://*.host or https://host:port. Anything else (schemes, paths,
    keywords, a bare * or https:) is ignored, so the list can only name
    specific HTTPS hosts."""
    import re as _re
    ok = _re.compile(r'^https://(\*\.)?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+(:\d{1,5})?$')
    return [h for h in (p.strip().lower().rstrip('/') for p in (raw or '').split(',')) if ok.match(h)]


# Map tiles drawn by the dashboard map (static/js/dashboard.js).
CSP_MAP_TILE_HOSTS = ['https://*.tile.openstreetmap.org', 'https://server.arcgisonline.com']
# Extra image hosts, e.g. CSP_IMG_SRC_EXTRA=https://images.example.com,https://*.cdn.example.net
CSP_IMG_SRC_EXTRA = _csp_hosts(os.getenv('CSP_IMG_SRC_EXTRA', ''))

# Browser push for Field Mode (psa/webpush.py, roadmap 21.9). Empty: the
# install generates and stores its own VAPID key pair on first use.
WEBPUSH_VAPID_PUBLIC_KEY = os.getenv('WEBPUSH_VAPID_PUBLIC_KEY', '')
WEBPUSH_VAPID_PRIVATE_KEY = os.getenv('WEBPUSH_VAPID_PRIVATE_KEY', '')
WEBPUSH_VAPID_SUBJECT = os.getenv('WEBPUSH_VAPID_SUBJECT', '')
WEBPUSH_ALLOWED_HOST_SUFFIXES = [h.strip() for h in os.getenv('WEBPUSH_ALLOWED_HOST_SUFFIXES', '').split(',') if h.strip()]
CSP_REPORT_RATE_LIMIT = int(os.getenv('CSP_REPORT_RATE_LIMIT', '30'))  # reports / minute / client IP
# No CDN hosts: every script, stylesheet and font is served from static/vendor
# (core/tests/test_no_cdn.py, static/vendor/VENDORED.md).
CSP_POLICY = {
    'default-src': [_CSP.SELF],
    # Inline <script> blocks carry the per-request nonce; no 'unsafe-inline'.
    'script-src': [_CSP.SELF, _CSP.NONCE],
    # No inline event-handler attributes: templates wire events through
    # static/js/csp-events.js (data-action, data-confirm, ...). A test fails
    # if one is added back (core/tests/test_csp.py).
    'script-src-attr': [_CSP.NONE],
    # Styles (117.74). <style> elements need the per-request nonce
    # (style-src-elem: every template block carries nonce="{{ csp_nonce }}",
    # core/tests/test_inline_styles.py fails on one without); stylesheets
    # come from this server. style="" attributes stay allowed
    # (style-src-attr 'unsafe-inline'): no template or app script writes one,
    # rich text turns its width/height into data-ui-* attributes, but
    # vendored libraries and Django admin / the browsable API still do, and
    # no enforced-policy browser sweep has covered every page yet
    # (docs/security/CSP_INLINE_STYLES.md). style-src is the fallback for
    # browsers without CSP Level 3 (-elem / -attr) and keeps the old rule;
    # no nonce there, which would switch 'unsafe-inline' off for them.
    # Django admin and the browsable API get 'unsafe-inline' in
    # style-src-elem too (core.csp_middleware.INLINE_STYLE_PATHS).
    'style-src': [_CSP.SELF, _CSP.UNSAFE_INLINE],
    'style-src-elem': [_CSP.SELF, _CSP.NONCE],
    'style-src-attr': [_CSP.UNSAFE_INLINE],
    'font-src': [_CSP.SELF, 'data:'],
    # Images: this server, inline/blob previews and the dashboard map tiles
    # (OpenStreetMap, Esri imagery). Logos, avatars, asset pictures and
    # document images are served from this server; other image hosts (for
    # example pictures linked from KB articles) are added with
    # CSP_IMG_SRC_EXTRA (117.74, was any https: host).
    'img-src': [_CSP.SELF, 'data:', 'blob:', *CSP_MAP_TILE_HOSTS, *CSP_IMG_SRC_EXTRA],
    'connect-src': [_CSP.SELF, 'https://api.pwnedpasswords.com', 'https://embed.diagrams.net'],
    # www.google.com: the location page's Google Maps embed, only when a
    # Google Maps key is configured (the enforced policy blocked it otherwise).
    'frame-src': [_CSP.SELF, 'https://embed.diagrams.net'] + (['https://www.google.com'] if os.getenv('GOOGLE_MAPS_API_KEY', '') else []),
    'worker-src': [_CSP.SELF],
    'manifest-src': [_CSP.SELF],
    'object-src': [_CSP.NONE],
    'base-uri': [_CSP.SELF],
    'form-action': [_CSP.SELF],
    # Becomes 'self' on responses marked X-Frame-Options: SAMEORIGIN.
    'frame-ancestors': [_CSP.NONE],
}

# Additional Security Headers via Middleware
# Passkeys (accounts/passkeys.py): the WebAuthn origin, e.g. https://psa.example.com.
# Empty: Settings → General → Site URL, else the request's own address.
WEBAUTHN_ORIGIN = os.getenv('WEBAUTHN_ORIGIN', '').strip()

# Permissions-Policy (formerly Feature-Policy)
PERMISSIONS_POLICY = {
    'geolocation': [],  # Disable geolocation
    'microphone': [],   # Disable microphone
    'camera': [],       # Disable camera
    'payment': [],      # Disable payment API
    'usb': [],          # Disable USB
}

# Django Axes (brute force protection)
# Lockout values resolve per request (env override > Settings → Security >
# default) through these callables. Env: AXES_FAILURE_LIMIT (attempts),
# AXES_COOLOFF_TIME (hours, may be fractional).
LOCKOUT_FAILURE_LIMIT = _env_int('AXES_FAILURE_LIMIT')
LOCKOUT_COOLOFF_HOURS = float(os.getenv('AXES_COOLOFF_TIME')) if _env_set('AXES_COOLOFF_TIME') else None
AXES_FAILURE_LIMIT = 'core.security_policy.axes_failure_limit'
AXES_COOLOFF_TIME = 'core.security_policy.axes_cool_off'
# Replaces deprecated AXES_LOCK_OUT_BY_COMBINATION_USER_AND_IP — same behavior
# (lock out on the username+IP pair).
AXES_LOCKOUT_PARAMETERS = [['username', 'ip_address']]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_URL = '/accounts/locked/'
# Portal sign-in lockouts get the portal's own page; staff ones still go to
# AXES_LOCKOUT_URL (portal/auth_views.py).
AXES_LOCKOUT_CALLABLE = 'portal.auth_views.lockout_response'
# Lockouts are keyed on the real client behind a trusted proxy (core.client_ip),
# never on the proxy's own address (one shared bucket for every visitor) and
# never on a forged X-Forwarded-For.
AXES_CLIENT_IP_CALLABLE = 'core.proxy_headers.client_ip_for_axes'

# Django Two-Factor Auth
TWO_FACTOR_PATCH_ADMIN = False
LOGIN_URL = 'two_factor:login'
LOGIN_REDIRECT_URL = 'home'
LOGOUT_REDIRECT_URL = 'two_factor:login'

# Custom 2FA enforcement
# None unless REQUIRE_2FA is set in the environment; then Settings → Security
# decides (default: required). See core/security_policy.py.
REQUIRE_2FA = _env_bool('REQUIRE_2FA')
# Microsoft (Azure AD) sign-in replaces Clientst0r's 2FA only when Microsoft
# reports MFA for that sign-in. Set True when the tenant enforces MFA (e.g.
# Conditional Access) but its tokens don't say so (v3.17.660).
AZURE_SSO_TRUSTED_AS_2FA = os.getenv('AZURE_SSO_TRUSTED_AS_2FA', 'False').lower() == 'true'
PASSWORD_MIN_LENGTH = _env_int('PASSWORD_MIN_LENGTH')
PASSWORD_REQUIRE_SPECIAL = _env_bool('PASSWORD_REQUIRE_SPECIAL')

# HaveIBeenPwned Breach Checking
HIBP_ENABLED = os.getenv('HIBP_ENABLED', 'True').lower() == 'true'
HIBP_API_KEY = os.getenv('HIBP_API_KEY', '')  # Optional - increases rate limit
HIBP_CHECK_ON_SAVE = os.getenv('HIBP_CHECK_ON_SAVE', 'True').lower() == 'true'
HIBP_BLOCK_BREACHED = os.getenv('HIBP_BLOCK_BREACHED', 'False').lower() == 'true'

# Scan frequency options (in hours)
HIBP_SCAN_FREQUENCIES = [2, 4, 8, 16, 24]
HIBP_DEFAULT_SCAN_FREQUENCY = int(os.getenv('HIBP_SCAN_FREQUENCY', '24'))

# Integration Security (SSRF Protection)
# WARNING: Enabling this setting disables SSRF protection for integrations and monitoring
# Only enable if you need to connect to self-hosted services on private networks (RFC1918)
# Private IP ranges: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
ALLOW_PRIVATE_IP_INTEGRATIONS = os.getenv('ALLOW_PRIVATE_IP_INTEGRATIONS', 'False').lower() == 'true'

# Failed checks in a row before a down alert (monitoring.down_notifications,
# locations.wan_checks). Invalid values fall back to 2 where they are read.
WEBSITE_DOWN_ALERT_THRESHOLD = os.getenv('WEBSITE_DOWN_ALERT_THRESHOLD', '2')
WAN_DOWN_ALERT_THRESHOLD = os.getenv('WAN_DOWN_ALERT_THRESHOLD', '2')

# AI and External API Configuration
# Multi-LLM Provider Support
LLM_PROVIDER = os.getenv('LLM_PROVIDER', 'anthropic')  # anthropic, moonshot, minimax, minimax_coding, openai, ollama

# Anthropic Claude
ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY', '')
CLAUDE_MODEL = os.getenv('CLAUDE_MODEL', 'claude-sonnet-4-5-20250929')

# Moonshot AI (Kimi)
MOONSHOT_API_KEY = os.getenv('MOONSHOT_API_KEY', '')
MOONSHOT_MODEL = os.getenv('MOONSHOT_MODEL', 'moonshot-v1-8k')  # moonshot-v1-8k, moonshot-v1-32k, moonshot-v1-128k

# MiniMax Chat API
MINIMAX_API_KEY = os.getenv('MINIMAX_API_KEY', '')
MINIMAX_GROUP_ID = os.getenv('MINIMAX_GROUP_ID', '')
MINIMAX_MODEL = os.getenv('MINIMAX_MODEL', 'abab6.5-chat')  # abab6.5-chat, abab6.5s-chat, abab5.5-chat

# MiniMax Coding Plan API (M2.5)
MINIMAX_CODING_API_KEY = os.getenv('MINIMAX_CODING_API_KEY', '')
MINIMAX_CODING_MODEL = os.getenv('MINIMAX_CODING_MODEL', 'MiniMax-M2.5')

# OpenAI (future support)
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY', '')
OPENAI_MODEL = os.getenv('OPENAI_MODEL', 'gpt-4o')  # gpt-4o, gpt-4-turbo, gpt-3.5-turbo

# Ollama (on-premises, no API key required)
OLLAMA_BASE_URL = os.getenv('OLLAMA_BASE_URL', 'http://localhost:11434')
OLLAMA_MODEL = os.getenv('OLLAMA_MODEL', 'llama3.2')

# AI Abuse Controls (cost protection and PII redaction)
AI_MAX_PROMPT_LENGTH = int(os.getenv('AI_MAX_PROMPT_LENGTH', '10000'))  # characters
AI_MAX_DAILY_REQUESTS_PER_USER = int(os.getenv('AI_MAX_DAILY_REQUESTS_PER_USER', '100'))
AI_MAX_DAILY_REQUESTS_PER_ORG = int(os.getenv('AI_MAX_DAILY_REQUESTS_PER_ORG', '1000'))
AI_MAX_DAILY_SPEND_PER_USER = float(os.getenv('AI_MAX_DAILY_SPEND_PER_USER', '10.00'))  # USD
AI_MAX_DAILY_SPEND_PER_ORG = float(os.getenv('AI_MAX_DAILY_SPEND_PER_ORG', '100.00'))  # USD
AI_PII_REDACTION_ENABLED = os.getenv('AI_PII_REDACTION_ENABLED', 'True').lower() == 'true'

# Google Maps API for geocoding and satellite imagery
GOOGLE_MAPS_API_KEY = os.getenv('GOOGLE_MAPS_API_KEY', '')

# Mapbox API (alternative to Google Maps)
MAPBOX_ACCESS_TOKEN = os.getenv('MAPBOX_ACCESS_TOKEN', '')

# Bing Maps API (alternative mapping provider)
BING_MAPS_API_KEY = os.getenv('BING_MAPS_API_KEY', '')

# Map display settings
MAP_DEFAULT_ZOOM = int(os.getenv('MAP_DEFAULT_ZOOM', '4'))  # Default zoom level for dashboard maps
MAP_DRAGGING_ENABLED = os.getenv('MAP_DRAGGING_ENABLED', 'true').lower() == 'true'  # Enable map dragging

# Property data APIs
REGRID_API_KEY = os.getenv('REGRID_API_KEY', '')  # Regrid (formerly Loveland) parcel data
ATTOM_API_KEY = os.getenv('ATTOM_API_KEY', '')    # AttomData property records

# Django REST Framework
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'api.authentication.APIKeyAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 50,
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
        'api.throttles.APIKeyRateThrottle',  # per-key limit, when the key sets one
    ],
    'DEFAULT_THROTTLE_RATES': {
        # Anonymous (per-IP) - strict limits
        'anon': '50/hour',
        # Authenticated users - reasonable limits
        'user': '1000/hour',
        # Sensitive endpoints - much stricter
        'login': '10/hour',
        'password_reset': '5/hour',
        'token': '20/hour',
        # Mobile vault reveals — mirror the web vault's 30/hour rate.
        'vault_reveal': '30/hour',
        # Threat intelligence ingestion API (119.22), per API key.
        'ti_ingest': '600/hour',
        # AI endpoints - cost protection
        'ai_request': '100/day',
        'ai_burst': '10/minute',
    },
    # Production: Disable browsable API, use JSON-only
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ] if not DEBUG else [
        'rest_framework.renderers.JSONRenderer',
        'rest_framework.renderers.BrowsableAPIRenderer',
    ],
    # Strict parsers
    'DEFAULT_PARSER_CLASSES': [
        'rest_framework.parsers.JSONParser',
        'rest_framework.parsers.FormParser',
        'rest_framework.parsers.MultiPartParser',
    ],
    # Use the modern OpenAPI schema in both DEBUG and production. Setting
    # this to None makes DRF's coreapi import path call issubclass(None, ...)
    # which raises TypeError; setting to coreapi.AutoSchema would re-introduce
    # the deprecated coreapi dependency.
    'DEFAULT_SCHEMA_CLASS': 'rest_framework.schemas.openapi.AutoSchema',
}

# Encryption settings
def _env_or_file(name, default=''):
    """NAME from the environment, else the contents of the file named by
    NAME_FILE (Docker / systemd secrets), else `default`."""
    value = os.getenv(name, '')
    if value:
        return value
    path = os.getenv(f'{name}_FILE', '')
    if path:
        with open(path, encoding='utf-8') as fh:
            return fh.read().strip()
    return default


APP_MASTER_KEY = _env_or_file('APP_MASTER_KEY')
if not APP_MASTER_KEY and not DEBUG and not AI_GATEWAY_ROLE:
    raise ValueError("APP_MASTER_KEY must be set in production")
# Key rotation: previous master key(s), comma-separated. Decryption tries
# APP_MASTER_KEY first, then these; new ciphertext always uses APP_MASTER_KEY.
# Set this to the old key while `manage.py rotate_encryption_key` re-encrypts,
# then remove it.
APP_MASTER_KEY_PREVIOUS = _env_or_file('APP_MASTER_KEY_PREVIOUS')

# Vault root key file (roadmap 151.3, vault/keystore.py, docs/vault_security/ROOT_KEY.md).
# Optional: without the file the vault runs in legacy mode on APP_MASTER_KEY,
# exactly as before. Created only by `manage.py vault_keys init`; never inside
# BASE_DIR/MEDIA_ROOT and excluded from every backup. File 0600, directory 0700.
# VAULT_ROOT_KEY_CONTAINER=1 accepts a read-only Docker secret mount (0444,
# root-owned) and only when the process really runs in a container.
VAULT_ROOT_KEY_FILE = os.getenv('VAULT_ROOT_KEY_FILE', '/etc/clientst0r/vault/root.key')
VAULT_ROOT_KEY_CONTAINER = os.getenv('VAULT_ROOT_KEY_CONTAINER', '').lower() in ('1', 'true', 'yes')

# Agit8or Connect (connect/, docs/agit8or-connect/): app-to-app connections.
# Switched on, with the https address other apps reach this installation at,
# in Settings -> Integrations -> Agit8or Connect (SystemSetting
# agit8or_connect_enabled / agit8or_connect_public_url; connect.identity reads
# them). Not read from the environment: these two stay off / empty and exist
# only so tests and the interop harness can force Connect on.
AGIT8OR_CONNECT_ENABLED = False
AGIT8OR_CONNECT_PUBLIC_URL = ''

# AI gateway (psa_ai/services/gateway_keys.py): 'in_process' (default, not
# isolated) or 'worker' (only the restricted worker opens provider keys).
AI_GATEWAY_MODE = os.getenv('AI_GATEWAY_MODE', 'in_process')
AI_GATEWAY_KEY_DIR = os.getenv('AI_GATEWAY_KEY_DIR', '')

# Ticket AI and automation history (psa_ai/services/history.py): days kept
# for customers whose AI policy doesn't set its own window. 0 = keep.
try:
    PSA_AI_HISTORY_RETENTION_DAYS = max(0, int(os.getenv('PSA_AI_HISTORY_RETENTION_DAYS', '365')))
except ValueError:
    PSA_AI_HISTORY_RETENTION_DAYS = 365

# API Key settings - must be separate from SECRET_KEY for security
API_KEY_SECRET = os.getenv('API_KEY_SECRET')
if not API_KEY_SECRET:
    if DEBUG:
        # FIX: Generate completely independent key using different seed
        # Do NOT derive from SECRET_KEY - use separate entropy source
        import hashlib
        import socket
        hostname = socket.gethostname()
        # Use different seed than SECRET_KEY for key separation
        unique_seed = f"api-key-secret-{hostname}-{BASE_DIR}"
        API_KEY_SECRET = hashlib.sha256(unique_seed.encode()).hexdigest()
    else:
        raise ValueError("API_KEY_SECRET environment variable must be set in production (must differ from SECRET_KEY)")

# Present is not enough: a placeholder from .env.example, a short value or a
# reused secret also stops production (v3.17.890, roadmap 117.15).
from config.secret_checks import check_production_secrets  # noqa: E402
check_production_secrets(SECRET_KEY, API_KEY_SECRET, APP_MASTER_KEY, debug=DEBUG, ai_gateway=bool(AI_GATEWAY_ROLE))

# Emergency restart webhook (POST /emergency-restart/). Disabled unless set.
# Generate with: python -c "import secrets; print(secrets.token_urlsafe(32))"
EMERGENCY_RESTART_SECRET = os.getenv('EMERGENCY_RESTART_SECRET', '')
# v3.17.717: when true, only the signed form of the emergency restart call is
# accepted (X-Emergency-Timestamp + X-Emergency-Signature); the plain secret is refused.
EMERGENCY_RESTART_REQUIRE_SIGNED = os.getenv('EMERGENCY_RESTART_REQUIRE_SIGNED', 'false').lower() in ('1', 'true', 'yes')

# Logging
# Where the file log handlers write. Deployments leave it unset (/var/log/itdocs);
# the cross-peer e2e run points it at its own scratch directory.
LOG_DIR = Path(os.getenv('ITDOCS_LOG_DIR', '/var/log/itdocs'))

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'file': {
            'class': 'logging.FileHandler',
            'filename': str(LOG_DIR / 'django.log'),
            'formatter': 'verbose',
        },
        'vault_file': {
            'class': 'logging.FileHandler',
            'filename': str(LOG_DIR / 'vault.log'),
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'integrations': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
        'vault': {
            'handlers': ['console', 'vault_file'],
            'level': 'DEBUG',
            'propagate': False,
        },
        'security.csp': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

# `manage.py test` never writes to the deployment's log files (detected the
# same way as the rate-limit cache above): the file handlers are dropped and
# those loggers keep their console handler. Setting ITDOCS_LOG_DIR explicitly
# keeps file logging, in that directory.
import sys as _sys_log
RUNNING_TESTS = len(_sys_log.argv) > 1 and _sys_log.argv[1] == 'test'
if RUNNING_TESTS and not os.getenv('ITDOCS_LOG_DIR'):
    for _handler in ('file', 'vault_file'):
        LOGGING['handlers'][_handler] = {'class': 'logging.NullHandler'}
# Create log directory if it doesn't exist
elif not DEBUG:
    LOG_DIR.mkdir(parents=True, exist_ok=True)

# The maintenance flag (core/maintenance.py, 51.154): under `manage.py test`
# one file per test process in the temp directory, so a test that drives the
# upgrade pipeline never puts another test worker, or this install, into
# maintenance. '{pid}' is filled in when the path is used.
if RUNNING_TESTS:
    import tempfile as _tempfile_mt
    MAINTENANCE_FLAG_FILE = os.path.join(_tempfile_mt.gettempdir(), 'clientst0r-test-maintenance-{pid}.json')

# Office documents (office/, docs/OFFICE_DOCUMENTS.md). Hard ceiling for one
# Office file; each editor instance can lower it. OFFICE_SCAN_HOOK names a
# content scanner (dotted path); none ships with clientst0r, so the default
# '' accepts files unscanned and Office diagnostics say so.
OFFICE_MAX_FILE_MB = int(os.getenv('OFFICE_MAX_FILE_MB', '100'))
OFFICE_QUARANTINE_RETENTION_DAYS = int(os.getenv('OFFICE_QUARANTINE_RETENTION_DAYS', '30'))
OFFICE_SCAN_HOOK = os.getenv('OFFICE_SCAN_HOOK', '')

# Auto-Update Settings
GITHUB_REPO_OWNER = os.getenv('GITHUB_REPO_OWNER', 'agit8or1')
GITHUB_REPO_NAME = os.getenv('GITHUB_REPO_NAME', 'clientst0r')
AUTO_UPDATE_ENABLED = os.getenv('AUTO_UPDATE_ENABLED', 'True').lower() == 'true'
AUTO_UPDATE_CHECK_INTERVAL = int(os.getenv('AUTO_UPDATE_CHECK_INTERVAL', '21600'))  # 6 hours in seconds (reduced API calls)

# Upgrade safety (core/upgrade/, docs/UPGRADE_AND_RECOVERY.md).
# Pre-upgrade backups (database + uploads + keys) and the upgrade journal.
# Owner-only; keep it on a disk with room for a full copy of the database
# and uploads.
UPGRADE_BACKUP_DIR = Path(os.getenv('CLIENTST0R_BACKUP_DIR', str(BASE_DIR / 'backups' / 'upgrades')))
# Verified pre-upgrade backups kept (core/upgrade/retention.py). Settings ->
# Updates can override this; it is the default when that is blank.
UPGRADE_BACKUPS_KEEP = int(os.getenv('UPGRADE_BACKUPS_KEEP', '5'))
# Backups that never verified are kept this long for inspection, then removed.
UPGRADE_UNVERIFIED_GRACE_DAYS = int(os.getenv('UPGRADE_UNVERIFIED_GRACE_DAYS', '14'))
# Trusted release signers. Empty: /etc/clientst0r/allowed_signers (root
# helper), else the allowed_signers committed in the installed revision.
RELEASE_SIGNERS_FILE = os.getenv('CLIENTST0R_RELEASE_SIGNERS_FILE', '')
# Preview / testing builds (the head of main) are installed only when their
# commit carries an SSH signature from a trusted release signer (117.56).
# Off by default: commits on main are not signed yet (owner decision, see
# docs/UPGRADE_AND_RECOVERY.md "Signed preview builds"); the update log says
# whether a preview commit was signed either way.
UPDATE_PREVIEW_REQUIRE_SIGNATURE = os.getenv('CLIENTST0R_PREVIEW_REQUIRE_SIGNATURE', '').lower() in ('1', 'true', 'yes')
# MySQL/MariaDB: scratch database the backup is restore-tested into. Empty:
# <DB_NAME>_verify, created and dropped if the account may; otherwise a
# structural check of the dump is done instead.
UPGRADE_VERIFY_DB_NAME = os.getenv('CLIENTST0R_VERIFY_DB_NAME', '')

# GraphQL Configuration
GRAPHENE = {
    'SCHEMA': 'api.graphql.schema.schema',
    # DjangoDebugMiddleware records every SQL query for the response; only
    # useful (and only safe) in development.
    'MIDDLEWARE': [
        # Anonymous schema introspection is refused outside DEBUG (153.53).
        'api.graphql.middleware.AuthenticationMiddleware',
    ] + ([
        'graphene_django.debug.DjangoDebugMiddleware',
    ] if DEBUG else []),
}

# CORS Configuration for GraphQL API (SR-19, v3.17.729): only the API paths,
# and the localhost development origins only when DEBUG is on. The mobile
# app is native and needs no CORS; in production no origin is allowed.
CORS_URLS_REGEX = r'^/api/'
CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:19006",  # Expo default
    "http://localhost:8081",   # React Native default
] if DEBUG else []
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'origin',
    'user-agent',
    'x-csrftoken',
    'x-requested-with',
]

# Seconds an SMTP connection made without core.mailer (django.core.mail with no
# connection: digests, licensing and warranty alerts, KB reminders, threaded
# replies) may block. Django's default is no timeout, so one unanswering mail
# server held a scheduled task at "running" until the 6-hour stale reclaim
# (153.81). core.mailer.get_smtp_connection keeps its own 15 s.
EMAIL_TIMEOUT = int(os.getenv('EMAIL_TIMEOUT', '30'))

# ---------------------------------------------------------------------------
# PSA email-to-ticket — Phase 10.2 attachment ingestion limits.
# Override per-deployment via env or local settings if needed.
# ---------------------------------------------------------------------------
PSA_EMAIL_ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024  # 25 MB
PSA_EMAIL_ATTACHMENT_MIME_ALLOWLIST = [
    # Images
    'image/jpeg', 'image/png', 'image/gif', 'image/webp', 'image/svg+xml',
    # PDFs
    'application/pdf',
    # Plain text + structured text
    'text/plain', 'text/csv', 'text/html', 'text/markdown',
    # Office documents
    'application/msword',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.ms-excel',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.ms-powerpoint',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    # Archives commonly seen with logs / screenshots
    'application/zip',
]


# ---------------------------------------------------------------------------
# Local-only app loader (v3.17.432).
# Auto-discovers Django apps in `<BASE_DIR>/local_apps/<name>/` and adds
# them to INSTALLED_APPS. Used for environment-specific extensions that
# don't belong in the public repo (custom auth backends, internal-only
# dashboards, etc.).
#
# Drop a Django app at `local_apps/<name>/` with the standard layout
# (apps.py, urls.py, etc.) and it will be picked up automatically on
# next gunicorn restart. The directory itself is gitignored via
# `.git/info/exclude`. Nothing here is loaded if the directory doesn't
# exist — safe default for fresh clones.
# ---------------------------------------------------------------------------
import sys as _sys
_LOCAL_APPS_DIR = BASE_DIR / 'local_apps'
if _LOCAL_APPS_DIR.is_dir():
    _local_apps_path = str(_LOCAL_APPS_DIR)
    if _local_apps_path not in _sys.path:
        _sys.path.insert(0, _local_apps_path)
    for _entry in sorted(_LOCAL_APPS_DIR.iterdir()):
        if _entry.is_dir() and (_entry / 'apps.py').exists() \
                and not _entry.name.startswith(('_', '.')):
            INSTALLED_APPS.append(_entry.name)


# Only these reverse-proxy peers may supply a forwarding chain. Add the exact
# proxy CIDR when running behind a separate container or load balancer.
# Drop X-Forwarded-Proto/Host/Port and Forwarded from peers that are not
# trusted proxies (core.proxy_headers). On by default since 117.70: nginx on
# this host (TCP loopback or gunicorn's unix socket) and every proxy in
# TRUSTED_PROXY_CIDRS or Settings > trusted proxies are still believed. An
# install behind an unlisted proxy lists it (preferred) or sets
# STRICT_PROXY_HEADERS=False to go back to logging only.
STRICT_PROXY_HEADERS = os.getenv('STRICT_PROXY_HEADERS', 'True').strip().lower() not in ('false', '0', 'no', 'off')
TRUSTED_PROXY_CIDRS = [value.strip() for value in os.getenv(
    'TRUSTED_PROXY_CIDRS', '127.0.0.1/32,::1/128').split(',') if value.strip()]

# 151.5 (WP-02b): API keys whose resource scope gives the Password vault 'read'
# only no longer reveal secrets (reveal needs 'write'). Controlled migration
# path: set an ISO date (e.g. 2027-01-31) and such keys keep revealing until
# then, each use audited; administrators see the affected keys in System
# warnings. Empty (default) = refused now.
VAULT_API_READ_SCOPE_REVEAL_UNTIL = os.environ.get('VAULT_API_READ_SCOPE_REVEAL_UNTIL', '')

# Tests: per-process timed caches do not expire mid-test (query-count comparisons), see core/testing_runner.py.
TEST_RUNNER = 'core.testing_runner.ClientstorTestRunner'
