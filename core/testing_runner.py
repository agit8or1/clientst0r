"""Test runner: per-process timed caches do not expire in the middle of a test (audit 2026-12-17).

Several modules keep small per-process caches that are reloaded after a fixed number of seconds (security
policy, application switcher, notification counts, trusted proxies, navigation, SLA calendars). Tests that compare query counts
before and after adding data (``…_do_not_grow…``) warm every cache first; when a slow runner crosses one of those
expiry times between the two measurements, the second request carries one reload query and the comparison fails
although nothing grows with the data (seen on MariaDB: lib_sla 9 vs 10, the SLA forecast ticket list 24 vs 25).

This runner sets those lifetimes to a day for the test run, in the main process and in every parallel worker, so a
query count never depends on wall-clock time. Saving the underlying rows still clears the caches (their signal
handlers are unchanged), and a test that needs the real lifetime patches it back. Production values are untouched.

Every test also starts with these caches empty. A test's database changes are rolled back without the save signals
that clear them, so a value cached during one test (an application peer, a security setting) would otherwise survive
into later tests in the same worker for the whole frozen day; with the real 30-second lifetimes it only usually
expired. Seen in the CI coverage run: a standalone page test found another test's Rem0te peer in the switcher cache.
"""
import importlib
import os

from django.test.runner import DiscoverRunner, ParallelTestSuite, _init_worker

FROZEN_SECONDS = 24 * 3600

# (module, attribute) of every per-process cache lifetime that a page request can reach.
TIMED_CACHES = (
    ('core.security_policy', 'CACHE_SECONDS'),
    ('core.app_switcher', 'CACHE_SECONDS'),
    ('core.notifications', 'CACHE_SECONDS'),
    ('core.client_ip', '_MANAGED_TTL'),
    ('core.nav_cache', 'TTL'),
    ('psa.sla_calendar', 'CACHE_SECONDS'),
)


def freeze_timed_caches():
    """Set every listed lifetime to FROZEN_SECONDS; returns {(module, attribute): original value}."""
    originals = {}
    for module_name, attr in TIMED_CACHES:
        module = importlib.import_module(module_name)
        originals[(module_name, attr)] = getattr(module, attr)   # AttributeError: the list is stale, fix it
        setattr(module, attr, FROZEN_SECONDS)
    return originals


def reset_caches():
    """Empty every cache in TIMED_CACHES (Django's configured caches included) before a test."""
    from django.core.cache import caches
    for alias in caches:
        caches[alias].clear()
    from core import client_ip, nav_cache
    from psa import sla_calendar, sla_forecast
    client_ip.reset_managed_cache()
    nav_cache.clear()
    sla_calendar.clear_cache()
    sla_forecast.clear_cache()
    # Database rollback leaves process-local failures pending. The next test's
    # first audit write would otherwise append a failure record from this test.
    from audit import health
    health.reset_for_tests()


def _install_per_test_reset():
    """Run reset_caches() before every Django test.

    SimpleTestCase._setup_and_call is the per-test entry of every Django test case (it runs _pre_setup, the test and
    _post_teardown); _pre_setup itself is a classmethod that may run eagerly once per class, so it is not used.
    """
    from django.test import SimpleTestCase
    if getattr(SimpleTestCase._setup_and_call, '_resets_caches', False):
        return
    original = SimpleTestCase._setup_and_call

    def _setup_and_call(self, result, debug=False):
        reset_caches()
        return original(self, result, debug)

    _setup_and_call._resets_caches = True
    SimpleTestCase._setup_and_call = _setup_and_call


def _init_worker_with_frozen_caches(counter, *args, **kwargs):
    _init_worker(counter, *args, **kwargs)
    freeze_timed_caches()
    _install_per_test_reset()


def _install_sqlite_clone_checkpoint():
    """Checkpoint a file SQLite test database before Django copies it for each parallel worker.

    Django clones a file test database with shutil.copy. In WAL mode (the shipped setting) the newest writes, such
    as the rows migrate creates last, can still be in the -wal file, and the copies would miss them. In-memory test
    databases are not affected.
    """
    from django.db.backends.sqlite3 import creation
    if getattr(creation.DatabaseCreation._clone_test_db, '_checkpoints', False):
        return
    original = creation.DatabaseCreation._clone_test_db

    def _clone_test_db(self, suffix, verbosity, keepdb=False):
        if not self.is_in_memory_db(self.connection.settings_dict['NAME']):
            self.connection.ensure_connection()
            with self.connection.cursor() as cursor:
                cursor.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        return original(self, suffix, verbosity, keepdb)

    _clone_test_db._checkpoints = True
    creation.DatabaseCreation._clone_test_db = _clone_test_db


def _ensure_static_root():
    """A checkout that never ran collectstatic has no STATIC_ROOT; WhiteNoise
    then warns "No directory at: .../static_collected/" for every test client
    (117.130). Create the (git-ignored) directory, as collectstatic would;
    nothing is served from it in tests."""
    from django.conf import settings
    root = getattr(settings, 'STATIC_ROOT', None)
    if root:
        os.makedirs(root, exist_ok=True)


class FrozenCacheParallelTestSuite(ParallelTestSuite):
    init_worker = _init_worker_with_frozen_caches


class ClientstorTestRunner(DiscoverRunner):
    parallel_test_suite = FrozenCacheParallelTestSuite

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        _ensure_static_root()
        freeze_timed_caches()
        _install_per_test_reset()
        _install_sqlite_clone_checkpoint()
