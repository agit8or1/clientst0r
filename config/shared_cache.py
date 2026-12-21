"""Where the shared counter cache lives (roadmap 59.12, docs/HIGH_AVAILABILITY.md).

The 'ratelimit' cache holds state every application worker must agree on: rate
limit and lockout counters, DRF throttles, the mobile app's two-factor step
token, the browser extension's unlock nonce, AI spend caps and a few locks
(core.proxy_headers.shared_counter_cache, core/shared_counter.py). On one host
a private file cache is shared by all of its workers. With two or more
application hosts that file cache is per host, so limits multiply by the host
count and a token issued by one host is unknown to the next.

SHARED_CACHE_BACKEND=database moves it into the shared database
(table core_shared_cache, created by migration core 0161), which every host
already reaches. No extra service is needed. add() is Django's (a key that
exists and has not expired is refused); incr() locks the row and keeps the
key's expiry (core/cache_backends.py), so a window counter counts every hit
from every host exactly once.
"""

DATABASE_CACHE_TABLE = 'core_shared_cache'
CHOICES = ('', 'file', 'database')


def shared_cache_config(backend, file_dir_ok, file_dir, default_cache):
    """The CACHES['ratelimit'] entry for SHARED_CACHE_BACKEND `backend`.

    '' or 'file': the private per-host file cache (`file_dir`, when usable),
    else the per-process default cache, exactly the single-host behaviour.
    'database': Django's DatabaseCache on DATABASE_CACHE_TABLE.
    Anything else is refused at start-up rather than silently ignored."""
    backend = (backend or '').strip().lower()
    if backend not in CHOICES:
        raise ValueError(
            f"SHARED_CACHE_BACKEND={backend!r} is not supported (use 'file' or 'database')")
    if backend == 'database':
        return {
            'BACKEND': 'core.cache_backends.SharedDatabaseCache',
            'LOCATION': DATABASE_CACHE_TABLE,
            'TIMEOUT': 86400,
            'OPTIONS': {'MAX_ENTRIES': 50000, 'CULL_FREQUENCY': 4},
        }
    if file_dir_ok:
        return {
            'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
            'LOCATION': file_dir,
            'TIMEOUT': 86400,
            'OPTIONS': {'MAX_ENTRIES': 20000},
        }
    return dict(default_cache)
