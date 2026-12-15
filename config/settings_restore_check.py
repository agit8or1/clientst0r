"""Settings for the vault backup restore test (vault/restore_check.py, roadmap 151.18).

Used only by ``manage.py vault_restore_check``, which ``vault.restore_check`` starts in
a separate process. Everything comes from the normal settings except the database and
the vault root key file, which point at the temporary copies the restore test made:

    CLIENTST0R_RESTORE_CHECK_DB        the restored SQLite database (a temporary file)
    CLIENTST0R_RESTORE_CHECK_KEY_FILE  the root key file in a temporary 0700 directory,
                                       or empty (legacy mode)

The live database and key file are never opened by that process.
"""
import os

from config.settings import *  # noqa: F401,F403

_restore_db = os.environ.get('CLIENTST0R_RESTORE_CHECK_DB', '')
if not _restore_db:
    raise RuntimeError('config.settings_restore_check is only for manage.py vault_restore_check')

CLIENTST0R_RESTORE_CHECK = True
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': _restore_db,
        'OPTIONS': {'timeout': 20},
    }
}
# A path that cannot exist when no key file was restored: the vault then runs in
# legacy mode instead of falling back to the live key file.
VAULT_ROOT_KEY_FILE = (os.environ.get('CLIENTST0R_RESTORE_CHECK_KEY_FILE', '')
                       or os.path.join(os.path.dirname(_restore_db), 'no-root-key', 'root.key'))
VAULT_ROOT_KEY_CONTAINER = False
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'restore-check'},
          'ratelimit': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'restore-check'}}
