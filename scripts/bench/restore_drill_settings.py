"""Django settings for one install of the timed restore drill (roadmap 59.13, scripts/bench/restore_drill.py).

The drill has two disposable installs under one drill directory (default /var/tmp/clientst0r-restore-drill/):
``source`` (the host that is lost) and ``target`` (the clean host). ``DRILL_INSTALL`` names the install directory;
its ``install.env`` holds that install's keys and database settings, the way ``.env`` does on a real host. This
module never reads the deployment's ``.env`` (load_dotenv is neutralised before config.settings is imported, as in
scripts/demo/demo_settings.py) and refuses an install directory that is not inside a marked drill directory
(restore_drill_guard.check_install_dir).

Differences from production settings, all stated in the drill report: 2FA enforcement, the lockout backend and the IP
firewall middleware are dropped (the drill signs in with a session it creates, as the benchmarks do), mail is kept in
memory, logging goes to the console, the cache is per-process memory. Database engine options, WAL mode, MEDIA_ROOT
handling, the vault and the off-host backup code are the production ones.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restore_drill_guard as _guard  # noqa: E402  (pure)

import dotenv  # noqa: E402

dotenv.load_dotenv = lambda *args, **kwargs: False

INSTALL_DIR = _guard.check_install_dir(os.environ.get('DRILL_INSTALL', ''))
_ENV = _guard.read_env_file(INSTALL_DIR / 'install.env')
for _name in [n for n in os.environ if n.startswith(('DB_', 'ANTHROPIC_', 'OPENAI_', 'MINIMAX_', 'MOONSHOT_',
                                                      'OLLAMA_', 'HIBP_', 'APP_MASTER_KEY', 'VAULT_ROOT_KEY'))]:
    del os.environ[_name]
if _ENV.get('DB_ENGINE') == 'mysql':
    _guard.check_scratch_mysql(_ENV.get('DB_NAME', ''), _ENV.get('DB_HOST', ''))
os.environ.update(_ENV)
os.environ['DEBUG'] = 'False'

from config.settings import *  # noqa: F401,F403,E402

if _ENV.get('DB_ENGINE') == 'sqlite3':
    DATABASES['default']['NAME'] = str(INSTALL_DIR / 'db' / _guard.SQLITE_NAME)  # noqa: F405
else:
    DATABASES['default']['CONN_MAX_AGE'] = 0  # noqa: F405

ALLOWED_HOSTS = ['127.0.0.1', 'localhost']
MEDIA_ROOT = str(INSTALL_DIR / 'media')
STATIC_ROOT = str(INSTALL_DIR / 'static')
UPLOAD_ROOT = INSTALL_DIR / 'uploads'
AI_GATEWAY_KEY_DIR = str(INSTALL_DIR / 'ai-gateway')
OFFHOST_BACKUP_STAGING_DIR = str(INSTALL_DIR / 'staging')
VAULT_MIGRATION_BACKUP_DIR = str(INSTALL_DIR / 'backups')

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'WARNING'},
}
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
WHITENOISE_USE_FINDERS = True
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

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
CACHES['ratelimit'] = CACHES['default']
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
