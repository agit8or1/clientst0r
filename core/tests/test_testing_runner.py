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
