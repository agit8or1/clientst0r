"""Settings for the private demo copy used by scripts/oidc/live_check.py.

Never imported by the application. Everything lives under OIDC_LIVE_DIR (a
per-run temp directory): its own SQLite database, media, static and logs. The
deployment's .env is never read (load_dotenv is neutralised before
config.settings is imported, like scripts/demo/demo_settings.py), so the
production database, encryption key and provider keys are out of reach.

Differences from production settings, and why:
  * The lockout backend and the site IP/GeoIP firewall are dropped (the check
    runs in-process with Django's test client). Enforce2FAMiddleware STAYS:
    the check verifies that a password-only identity-provider sign-in is sent
    to local verification.
  * ALLOW_PRIVATE_IP_INTEGRATIONS is on: the test identity provider listens on
    127.0.0.1 (the provider row also sets allow_private_network).
  * Plain http on 127.0.0.1:8765, the host the test realm's redirect URIs name.
"""
import os
from pathlib import Path

import dotenv

dotenv.load_dotenv = lambda *args, **kwargs: False
for _name in [n for n in os.environ if n.startswith(('DB_', 'ANTHROPIC_', 'OPENAI_', 'MINIMAX_', 'MOONSHOT_',
                                                      'OLLAMA_', 'HIBP_', 'AGIT8OR_', 'TRUSTED_PROXY'))]:
    del os.environ[_name]
LIVE_DIR = Path(os.environ['OIDC_LIVE_DIR'])
for _sub in ('logs', 'media', 'static', 'uploads', 'ai-gateway', 'backups'):
    (LIVE_DIR / _sub).mkdir(parents=True, exist_ok=True)
os.environ['DEBUG'] = 'False'
os.environ['SECRET_KEY'] = os.environ['OIDC_LIVE_SECRET_KEY']
os.environ['API_KEY_SECRET'] = os.environ['OIDC_LIVE_SECRET_KEY'] + '-api'
os.environ['APP_MASTER_KEY'] = os.environ['OIDC_LIVE_MASTER_KEY']
os.environ.pop('APP_MASTER_KEY_PREVIOUS', None)
os.environ['ITDOCS_LOG_DIR'] = str(LIVE_DIR / 'logs')
os.environ['CLIENTST0R_BACKUP_DIR'] = str(LIVE_DIR / 'backups')
os.environ['DB_ENGINE'] = 'sqlite3'

from config.settings import *  # noqa: F401,F403,E402

DEBUG = False
SECRET_KEY = os.environ['OIDC_LIVE_SECRET_KEY']
ALLOWED_HOSTS = ['127.0.0.1']
CSRF_TRUSTED_ORIGINS = ['http://127.0.0.1:8765']
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': str(LIVE_DIR / 'db.sqlite3'),
                         'OPTIONS': {'timeout': 30}}}
AI_GATEWAY_KEY_DIR = str(LIVE_DIR / 'ai-gateway')
MEDIA_ROOT = str(LIVE_DIR / 'media')
STATIC_ROOT = str(LIVE_DIR / 'static')
UPLOAD_ROOT = LIVE_DIR / 'uploads'
UPGRADE_BACKUP_DIR = LIVE_DIR / 'backups'
LOG_DIR = LIVE_DIR / 'logs'
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'file': {'class': 'logging.FileHandler', 'filename': str(LIVE_DIR / 'logs' / 'app.log')}},
    'root': {'handlers': ['file'], 'level': 'WARNING'},
    'loggers': {'oidc_sso': {'handlers': ['file'], 'level': 'INFO', 'propagate': False}},
}
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
CACHES['ratelimit'] = CACHES['default']  # rate-limit counters (RATELIMIT_USE_CACHE)
SECURE_PROXY_SSL_HEADER = None
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
ALLOW_PRIVATE_IP_INTEGRATIONS = True
TRUSTED_PROXY_CIDRS = []

_DROP_MIDDLEWARE = {
    'axes.middleware.AxesMiddleware',
    'core.firewall_middleware.FirewallMiddleware',
}
MIDDLEWARE = [m for m in MIDDLEWARE if m not in _DROP_MIDDLEWARE]  # noqa: F405
AUTHENTICATION_BACKENDS = [b for b in AUTHENTICATION_BACKENDS if 'axes' not in b.lower()  # noqa: F405
                           ] or ['django.contrib.auth.backends.ModelBackend']
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
