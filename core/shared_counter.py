"""Counters and locks shared by every application worker, updated atomically (153.84).

They live in the shared counter cache (``core.proxy_headers.shared_counter_cache``:
the 'ratelimit' file cache in a private directory, config/settings.py). Django's
file cache implements ``incr`` and ``add`` as a read followed by a write, so two
workers counting at the same moment could both read 4 and both write 5. Here
every read-and-write of a key runs under an exclusive ``flock`` on one of
``STRIPES`` lock files in the same private directory, so it is atomic between
the processes of this host (and a thread lock covers threads of one process).

With another backend (the in-process cache under ``manage.py test`` or when the
private directory cannot be used, or a networked cache), the backend's own
``add`` and ``incr`` are used; the in-process cache makes them atomic within the
process, which is also all it shares.

Keys are the callers' own (per user, per customer, per address, per window):
nothing here combines or widens them.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import threading
from decimal import Decimal

STRIPES = 64
_thread_lock = threading.Lock()


def _cache():
    from core.proxy_headers import shared_counter_cache
    return shared_counter_cache()


def _file_dir(cache):
    from django.core.cache.backends.filebased import FileBasedCache
    return cache._dir if isinstance(cache, FileBasedCache) else None


@contextlib.contextmanager
def _locked(cache, key):
    """Hold the key's stripe lock (file cache only); yields nothing."""
    directory = _file_dir(cache)
    with _thread_lock:
        if directory is None:
            yield
            return
        stripe = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) % STRIPES
        os.makedirs(directory, mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(directory, f'.counter-lock-{stripe:02d}'), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


def hit(key, timeout):
    """Count one event in a fixed window: the count after it. The window's
    expiry is set by its first event (`timeout` seconds)."""
    cache = _cache()
    if _file_dir(cache) is None:
        if cache.add(key, 1, timeout):
            return 1
        try:
            return cache.incr(key)
        except ValueError:              # expired between add and incr
            cache.set(key, 1, timeout)
            return 1
    with _locked(cache, key):
        # The file cache keeps no separate expiry to preserve: store the
        # window's end with the count so a later hit does not extend it.
        import time
        now = time.time()
        entry = cache.get(key)
        if not isinstance(entry, tuple) or len(entry) != 2 or entry[1] <= now:
            entry = (0, now + timeout)
        count, ends = entry[0] + 1, entry[1]
        cache.set(key, (count, ends), max(1, int(ends - now) + 1))
        return count


def add_amount(key, amount, timeout):
    """Add `amount` (int or Decimal) to a running total and return it; the
    total expires `timeout` seconds after its latest change."""
    cache = _cache()
    with _locked(cache, key):
        current = cache.get(key, 0)
        total = (Decimal(str(current)) + amount) if isinstance(amount, Decimal) else current + amount
        cache.set(key, total, timeout)
        return total


def value(key, default=0):
    """A counter's current value (a window counter's count)."""
    entry = _cache().get(key, default)
    return entry[0] if isinstance(entry, tuple) and len(entry) == 2 else entry


def acquire(key, owner, timeout):
    """Take a lock held for `timeout` seconds unless released: True when this
    call took it, False when someone holds it."""
    cache = _cache()
    if _file_dir(cache) is None:
        return cache.add(key, owner, timeout)
    with _locked(cache, key):
        if cache.get(key) is not None:
            return False
        cache.set(key, owner, timeout)
        return True


def release(key):
    cache = _cache()
    with _locked(cache, key):
        cache.delete(key)
