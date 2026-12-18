"""153.84: counters and locks shared by every worker, updated atomically.

The production counter store is a file cache (config/settings.py 'ratelimit').
These tests run core.shared_counter against a real FileBasedCache in a private
temporary directory, from several forked processes at once, the way gunicorn
workers use it: no update is lost and only one process takes a lock.
"""
import json
import os
import stat
import tempfile
import time
from decimal import Decimal
from unittest import mock

from django.core.cache.backends.filebased import FileBasedCache
from django.core.cache.backends.locmem import LocMemCache
from django.test import SimpleTestCase

from core import shared_counter

PROCS = 6
EACH = 150


def _use(cache):
    """Point core.shared_counter at `cache`. A patch, not override_settings(CACHES):
    that rebuilds django.core.cache.caches, and objects bound to the old
    'ratelimit' cache at import (DRF's SimpleRateThrottle.cache) then no longer
    match it for the rest of the run (seen on the MariaDB shard 2026-12-18)."""
    return mock.patch('core.proxy_headers.shared_counter_cache', return_value=cache)


def _hit_many(key):
    for _ in range(EACH):
        shared_counter.hit(key, 600)
        shared_counter.add_amount(key + ':spend', Decimal('0.01'), 600)
        shared_counter.add_amount(key + ':n', 1, 600)
    return True


def _try_lock(key, start):
    while time.time() < start:
        time.sleep(0.001)
    return shared_counter.acquire(key, os.getpid(), 600)


class SharedFileCounterTests(SimpleTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, 'counters')
        os.makedirs(self.dir, mode=0o700)
        self.override = _use(FileBasedCache(self.dir, {'TIMEOUT': 600, 'OPTIONS': {'MAX_ENTRIES': 20000}}))
        self.override.start()

    def tearDown(self):
        self.override.stop()
        self.tmp.cleanup()

    def _run(self, target, *args):
        """Run `target` in PROCS forked processes at once (each opens its own
        cache objects, as a worker does); their results."""
        children = []
        for _ in range(PROCS):
            r, w = os.pipe()
            pid = os.fork()
            if pid == 0:                                  # child: no database, no test runner
                os.close(r)
                code = 1
                try:
                    os.write(w, json.dumps(target(*args)).encode())
                    code = 0
                except BaseException:                     # reported to the parent
                    import traceback
                    os.write(w, json.dumps({'error': traceback.format_exc()}).encode())
                finally:
                    os._exit(code)
            os.close(w)
            children.append((pid, r))
        out = []
        for pid, r in children:
            with os.fdopen(r) as fh:
                data = fh.read()
            _pid, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0, data)
            out.append(json.loads(data))
        return out

    def test_no_update_lost_between_processes(self):
        self._run(_hit_many, 'sc:test')
        self.assertEqual(shared_counter.value('sc:test'), PROCS * EACH)
        self.assertEqual(shared_counter.value('sc:test:n'), PROCS * EACH)
        self.assertEqual(shared_counter.value('sc:test:spend'), Decimal('0.01') * PROCS * EACH)

    def test_one_process_takes_the_lock(self):
        got = self._run(_try_lock, 'sc:lock', time.time() + 0.3)
        self.assertEqual(sorted(got), [False] * (PROCS - 1) + [True])
        shared_counter.release('sc:lock')
        self.assertTrue(shared_counter.acquire('sc:lock', 1, 600))

    def test_window_fixed_by_its_first_hit(self):
        t0 = 1_000_000.0
        with mock.patch('time.time', return_value=t0):
            self.assertEqual(shared_counter.hit('sc:w', 60), 1)
        with mock.patch('time.time', return_value=t0 + 59):
            self.assertEqual(shared_counter.hit('sc:w', 60), 2)     # still the first window
        with mock.patch('time.time', return_value=t0 + 61):
            self.assertEqual(shared_counter.hit('sc:w', 60), 1)     # not extended by the second hit

    def test_lock_files_private(self):
        shared_counter.hit('sc:p', 60)
        locks = [f for f in os.listdir(self.dir) if f.startswith('.counter-lock-')]
        self.assertTrue(locks)
        for f in locks:
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dir, f)).st_mode) & 0o077, 0)


class InProcessCounterTests(SimpleTestCase):
    """Without the file cache (tests, or no private directory) the backend's
    own add/incr are used, as before."""

    def test_window_and_lock(self):
        with _use(LocMemCache('sc-a', {})):
            self.assertEqual([shared_counter.hit('k', 60) for _ in range(3)], [1, 2, 3])
            self.assertEqual(shared_counter.value('k'), 3)
            self.assertEqual(shared_counter.add_amount('s', Decimal('1.5'), 60), Decimal('1.5'))
            self.assertEqual(shared_counter.add_amount('s', Decimal('1.5'), 60), Decimal('3.0'))
            self.assertTrue(shared_counter.acquire('l', 1, 60))
            self.assertFalse(shared_counter.acquire('l', 2, 60))
            shared_counter.release('l')
            self.assertTrue(shared_counter.acquire('l', 3, 60))
