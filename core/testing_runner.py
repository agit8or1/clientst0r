"""Test runner: per-process timed caches do not expire in the middle of a test (audit 2026-12-17).

Several modules keep small per-process caches that are reloaded after a fixed number of seconds (security
policy, application switcher, notification counts, trusted proxies, navigation, SLA calendars). Tests that compare query counts
before and after adding data (``…_do_not_grow…``) warm every cache first; when a slow runner crosses one of those
expiry times between the two measurements, the second request carries one reload query and the comparison fails
although nothing grows with the data (seen on MariaDB: lib_sla 9 vs 10, the SLA forecast ticket list 24 vs 25).

This runner sets those lifetimes to a day for the test run, in the main process and in every parallel worker, so a
query count never depends on wall-clock time. Saving the underlying rows still clears the caches (their signal
handlers are unchanged), and a test that needs the real lifetime patches it back. Production values are untouched.
"""
import importlib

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


def _init_worker_with_frozen_caches(counter, *args, **kwargs):
    _init_worker(counter, *args, **kwargs)
    freeze_timed_caches()


class FrozenCacheParallelTestSuite(ParallelTestSuite):
    init_worker = _init_worker_with_frozen_caches


class ClientstorTestRunner(DiscoverRunner):
    parallel_test_suite = FrozenCacheParallelTestSuite

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        freeze_timed_caches()
