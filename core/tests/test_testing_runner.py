"""The project test runner freezes per-process cache lifetimes (core/testing_runner.py, audit 2026-12-17)."""
import importlib

from django.conf import settings
from django.test import SimpleTestCase

from core import testing_runner


class TimedCacheFreezeTests(SimpleTestCase):

    def test_project_runner_is_configured(self):
        self.assertEqual(settings.TEST_RUNNER, 'core.testing_runner.ClientstorTestRunner')

    def test_every_listed_lifetime_is_frozen_in_this_process(self):
        # Runs in a parallel worker under --parallel, in the main process otherwise: both must be frozen.
        for module_name, attr in testing_runner.TIMED_CACHES:
            with self.subTest(module=module_name):
                self.assertEqual(getattr(importlib.import_module(module_name), attr), testing_runner.FROZEN_SECONDS)

    def test_parallel_workers_freeze_after_django_initialises_them(self):
        suite = testing_runner.ClientstorTestRunner.parallel_test_suite
        self.assertIs(suite.init_worker, testing_runner._init_worker_with_frozen_caches)

    def test_sqlite_clone_checkpoints_first(self):
        from django.db.backends.sqlite3 import creation
        self.assertTrue(getattr(creation.DatabaseCreation._clone_test_db, '_checkpoints', False))

    def test_every_test_starts_with_empty_caches(self):
        from django.test import SimpleTestCase as STC
        self.assertTrue(getattr(STC._setup_and_call, '_resets_caches', False))


class CacheResetBetweenTestsTests(SimpleTestCase):
    """A value cached by one test is gone in the next (order: test_a before test_b, unittest sorts by name)."""

    def test_reset_discards_pending_audit_failures(self):
        from unittest.mock import patch
        from audit import health

        self.addCleanup(health.reset_for_tests)
        with patch.object(health, '_maybe_alert'), self.assertLogs('audit', level='CRITICAL'):
            health.note_failure(RuntimeError('synthetic failure'), operation='runner_probe', required=True)
        self.assertEqual(health.pending(), 1)
        testing_runner.reset_caches()
        self.assertEqual(health.pending(), 0)

    def test_a_fill_cache(self):
        from django.core.cache import cache
        cache.set('core.testing_runner.probe', 'from test_a', 3600)
        self.assertEqual(cache.get('core.testing_runner.probe'), 'from test_a')

    def test_b_cache_is_empty(self):
        from django.core.cache import cache
        self.assertIsNone(cache.get('core.testing_runner.probe'))

