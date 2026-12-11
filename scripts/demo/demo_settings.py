"""Settings for the isolated demo instance used to produce documentation media.

This module exists so screenshots and the walkthrough video can be captured
against a real, running Clientst0r without touching anything real:

* the database is a throwaway SQLite file under ``DEMO_DIR``;
* media and static roots live under ``DEMO_DIR`` too, so ``collectstatic``
  never writes into the deployed tree;
* 2FA enforcement, the lockout backend and the IP firewall are dropped, because
  a headless browser has no second factor and no stable source address;
* templates load uncached so template edits show up without a restart.

It is never imported by the application at runtime — nothing in ``config/`` or
any app references it. Use it explicitly:

    export DEMO_DIR=/var/tmp/clientst0r-demo
    export PYTHONPATH=scripts/demo:.
    python manage.py migrate --settings=demo_settings

See scripts/demo/README.md.
"""
import os
from pathlib import Path

# config.settings calls load_dotenv(), which walks up from config/ and would
# pick up the deployment's .env (database credentials, the real encryption key,
# AI provider keys). The demo must never read it: neutralise load_dotenv before
# config.settings is imported and supply throwaway values for what it requires.
import dotenv

dotenv.load_dotenv = lambda *args, **kwargs: False
for _name in [n for n in os.environ if n.startswith(('DB_', 'ANTHROPIC_', 'OPENAI_', 'MINIMAX_',
                                                      'MOONSHOT_', 'OLLAMA_', 'HIBP_'))]:
    del os.environ[_name]
os.environ['DEBUG'] = 'False'
# Not secrets: this instance holds only invented data and is never exposed.
os.environ['SECRET_KEY'] = 'demo-media-capture-key-not-used-anywhere-else'
os.environ['API_KEY_SECRET'] = 'demo-media-capture-api-key-secret-not-used-elsewhere'
os.environ['APP_MASTER_KEY'] = 'ZGVtby1vbmx5LWtleS1mb3ItZG9jcy1zY3JlZW5zISE='  # 32 bytes
os.environ.pop('APP_MASTER_KEY_PREVIOUS', None)

from config.settings import *  # noqa: F401,F403,E402

DEMO_DIR = Path(os.environ['DEMO_DIR'])
DEMO_DIR.mkdir(parents=True, exist_ok=True)

DEBUG = False
ALLOWED_HOSTS = ['127.0.0.1', 'localhost']

# Not a secret: this instance holds only invented data and is never exposed.
SECRET_KEY = 'demo-media-capture-key-not-used-anywhere-else'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': str(DEMO_DIR / 'demo.sqlite3'),
        'OPTIONS': {'timeout': 30},
    }
}

# Ticket AI gateway key pair: under DEMO_DIR, never the deployment's
# (~/.config/clientst0r/ai-gateway by default).
AI_GATEWAY_KEY_DIR = str(DEMO_DIR / 'ai-gateway')

MEDIA_ROOT = str(DEMO_DIR / 'media')
STATIC_ROOT = str(DEMO_DIR / 'static')
UPLOAD_ROOT = DEMO_DIR / 'uploads'

# The project's LOGGING writes to /var/log/itdocs; the demo logs to the console only.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'WARNING'},
}

# Serve static straight from the source tree: the hashed manifest is read once
# at startup, so a CSS edit would otherwise need a restart to appear.
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
WHITENOISE_AUTOREFRESH = True
WHITENOISE_USE_FINDERS = True

SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_CROSS_ORIGIN_OPENER_POLICY = None
# DEMO_PORT: the port runserver listens on (8099 unless that one is taken);
# capture with DEMO_BASE=http://127.0.0.1:<port> to match.
_DEMO_PORT = os.environ.get('DEMO_PORT', '8099')
CSRF_TRUSTED_ORIGINS = [f'http://127.0.0.1:{_DEMO_PORT}', f'http://localhost:{_DEMO_PORT}']

_DROP_MIDDLEWARE = {
    'accounts.middleware.Enforce2FAMiddleware',
    'axes.middleware.AxesMiddleware',
    'core.firewall_middleware.FirewallMiddleware',
}
MIDDLEWARE = [m for m in MIDDLEWARE if m not in _DROP_MIDDLEWARE]  # noqa: F405

AUTHENTICATION_BACKENDS = [
    b for b in AUTHENTICATION_BACKENDS if 'axes' not in b.lower()  # noqa: F405
] or ['django.contrib.auth.backends.ModelBackend']

CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
CACHES['ratelimit'] = CACHES['default']  # rate-limit counters (RATELIMIT_USE_CACHE)

# Uncached template loading, so iterating on a template does not need a restart.
for _tpl in TEMPLATES:  # noqa: F405
    if _tpl['BACKEND'].endswith('DjangoTemplates'):
        _tpl['APP_DIRS'] = False
        _tpl['OPTIONS'] = dict(_tpl.get('OPTIONS', {}))
        _tpl['OPTIONS']['loaders'] = [
            'django.template.loaders.filesystem.Loader',
            'django.template.loaders.app_directories.Loader',
        ]

# Nothing in this instance may reach the outside world.
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'

# The demo's invented domains use the reserved .example TLD, which Customer 360
# treats as an internal name (no public discovery, an "internal name" badge).
# In this instance .example stands in for public domains, so the Domains & DNS
# pages look the way they do for a real customer domain. The seeded
# observations come from in-process fakes (seed_c360.py); nothing here looks
# a domain up, and the demo's scheduler is never run.
import customer360.domain_names as _c360_names  # noqa: E402

_c360_names.INTERNAL_SUFFIXES = tuple(s for s in _c360_names.INTERNAL_SUFFIXES if s != 'example')
