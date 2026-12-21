"""Running one install on two or more application hosts (roadmap 59.12).

Readiness endpoint for load balancers, and the database-backed shared cache
that keeps rate limits, two-factor step tokens and nonces the same on every
host (SHARED_CACHE_BACKEND=database). The scheduler runner lease is covered in
core/tests/test_scheduler_lease.py.
"""
import threading
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from config.shared_cache import DATABASE_CACHE_TABLE, shared_cache_config
from core import shared_counter
from core.cache_backends import SharedDatabaseCache
from core.models import SharedCacheEntry


@override_settings(SECURE_SSL_REDIRECT=False)
class HealthReadyTests(TestCase):

    def test_ready_when_database_answers(self):
        r = self.client.get('/health/ready/')
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['database'], 'ok')
        self.assertIn('version', body)

    def test_not_ready_when_database_fails_and_no_error_text_leaks(self):
        from core.views import pages
        with patch.object(pages, '_database_answers', return_value=False):
            r = self.client.get('/health/ready/')
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json(), {'ok': False, 'version': r.json()['version'], 'database': 'unavailable'})

    def test_database_probe_reports_failure_without_raising(self):
        from core.views import pages
        with patch.object(connection, 'cursor', side_effect=RuntimeError('secret dsn user:pw@db')):
            self.assertFalse(pages._database_answers())
        self.assertTrue(pages._database_answers())

    def test_liveness_endpoint_unchanged(self):
        self.assertEqual(self.client.get('/health/').status_code, 200)


class SharedCacheConfigTests(TestCase):
    default = {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'x'}

    def test_database_backend(self):
        cfg = shared_cache_config('database', True, '/tmp/x', self.default)
        self.assertEqual(cfg['BACKEND'], 'core.cache_backends.SharedDatabaseCache')
        self.assertEqual(cfg['LOCATION'], DATABASE_CACHE_TABLE)
        self.assertEqual(SharedCacheEntry._meta.db_table, DATABASE_CACHE_TABLE)

    def test_default_is_the_per_host_file_cache(self):
        for value in ('', 'file', None):
            cfg = shared_cache_config(value, True, '/var/x', self.default)
            self.assertTrue(cfg['BACKEND'].endswith('FileBasedCache'))
            self.assertEqual(cfg['LOCATION'], '/var/x')

    def test_unusable_directory_falls_back_to_the_process_cache(self):
        self.assertEqual(shared_cache_config('', False, '/var/x', self.default), self.default)

    def test_unknown_backend_is_refused(self):
        with self.assertRaises(ValueError):
            shared_cache_config('redis', True, '/var/x', self.default)


def _db_cache():
    return SharedDatabaseCache(DATABASE_CACHE_TABLE, {'TIMEOUT': 300})


class SharedDatabaseCacheTests(TestCase):

    def setUp(self):
        self.cache = _db_cache()

    def test_set_get_add(self):
        self.cache.set('k', {'a': 1}, 60)
        self.assertEqual(self.cache.get('k'), {'a': 1})
        self.assertFalse(self.cache.add('k', 'other', 60))
        self.assertTrue(self.cache.add('k2', 'v', 60))

    def test_incr_keeps_the_window_expiry(self):
        self.cache.add('window', 0, 60)
        before = SharedCacheEntry.objects.get(cache_key__endswith='window').expires
        self.assertEqual(self.cache.incr('window'), 1)
        self.assertEqual(self.cache.incr('window', 4), 5)
        after = SharedCacheEntry.objects.get(cache_key__endswith='window').expires
        self.assertEqual(before, after, 'a window counter must not be extended by a hit')
        self.assertLess(after, timezone.now() + timedelta(seconds=120))

    def test_incr_of_missing_or_expired_key_raises(self):
        with self.assertRaises(ValueError):
            self.cache.incr('missing')
        self.cache.set('old', 3, 60)
        SharedCacheEntry.objects.filter(cache_key__endswith='old').update(
            expires=timezone.now() - timedelta(seconds=5))
        with self.assertRaises(ValueError):
            self.cache.incr('old')

    def test_shared_counter_on_the_database_cache(self):
        with patch('core.proxy_headers.shared_counter_cache', return_value=self.cache):
            self.assertEqual([shared_counter.hit('h', 60) for _ in range(3)], [1, 2, 3])
            self.assertTrue(shared_counter.acquire('lock', 'host-a', 60))
            self.assertFalse(shared_counter.acquire('lock', 'host-b', 60))
            shared_counter.release('lock')
            self.assertTrue(shared_counter.acquire('lock', 'host-b', 60))

    def test_ratelimit_library_counts_on_the_database_cache(self):
        from django.test import RequestFactory
        from django_ratelimit.core import is_ratelimited
        request = RequestFactory().post('/x', REMOTE_ADDR='203.0.113.9')
        with override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
                                       'ratelimit': {'BACKEND': 'core.cache_backends.SharedDatabaseCache',
                                                     'LOCATION': DATABASE_CACHE_TABLE}},
                               RATELIMIT_USE_CACHE='ratelimit'):
            results = [is_ratelimited(request, group='ha-test', key='ip', rate='3/m', method='POST',
                                      increment=True) for _ in range(5)]
        self.assertEqual(results, [False, False, False, True, True])


class ConcurrentSharedCacheTests(TransactionTestCase):
    """Separate connections incrementing one key: no hit is lost."""

    # Restore the serialized test data after the flush, as every concurrency
    # TransactionTestCase here does; without it the flush re-creates content
    # types and a later serialized_rollback class collides on MariaDB.
    serialized_rollback = True

    def test_concurrent_increments_are_all_counted(self):
        cache = _db_cache()
        cache.add('n', 0, 300)
        errors, barrier = [], threading.Barrier(4)

        def worker():
            try:
                barrier.wait(timeout=30)
                c = _db_cache()
                for _ in range(25):
                    c.incr('n')
            except Exception as exc:
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        self.assertEqual(cache.get('n'), 100)
