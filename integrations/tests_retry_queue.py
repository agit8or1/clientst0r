"""59.24 Integration retries as queued rows: a retry survives a stopped web
process, runs once, keeps its lease while the sync runs, drops the result of a
worker that lost it, and is checked again before it runs. Syncs are replaced
by stand-ins: no provider is called."""
import dataclasses
import threading
from contextlib import contextmanager
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection as db
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import RoleTemplate
from audit.models import AuditLog
from core.models import Organization, ScheduledTask
from integrations import health_overview as ho
from integrations import retry_queue as rq
from integrations.models import IntegrationRetry, RMMConnection
from integrations.sync import acquire_sync_lock, run_locked
from integrations.tests_integration_health import make_rmm, make_staff
from psa.tests._base import TEST_MIDDLEWARE


@contextmanager
def syncing(fn, key='rmm', **changes):
    """Replace one source's sync by `fn`."""
    source = dataclasses.replace(ho.SOURCES_BY_KEY[key], retry=fn, **changes)
    with mock.patch.dict(ho.SOURCES_BY_KEY, {key: source}):
        yield


def results():
    return list(AuditLog.objects.filter(object_type='integration_retry').order_by('pk'))


def expire(job):
    IntegrationRetry.objects.filter(pk=job.pk).update(claimed_until=timezone.now() - timedelta(seconds=1))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, INTEGRATION_RETRY_INLINE=True)
class RetryQueueTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Retry', slug='acme-retry')
        cls.other = Organization.objects.create(name='Other Retry', slug='other-retry')
        cls.syncer = make_staff('retry-syncer', integrations_view=True, integrations_sync=True)

    def setUp(self):
        cache.clear()
        self.conn = make_rmm(self.org)
        self.calls = []

    def ok(self, conn):
        self.calls.append(conn.pk)
        return True, 'synced 3 devices'

    def request(self, org=None, conn=None, user=None):
        req = RequestFactory().post('/')
        req.user, req.current_organization = user or self.syncer, org
        ho.request_retry(req, 'rmm', (conn or self.conn).pk)
        return IntegrationRetry.objects.latest('pk')

    def queued(self, **kw):
        """Asked for, but the web process stopped before it started."""
        with self.captureOnCommitCallbacks(execute=False):
            return self.request(**kw)

    def tick(self):
        out = StringIO()
        call_command('integration_retry_queue', stdout=out)
        return out.getvalue()

    # -- survives a stopped process -------------------------------------------

    def test_row_is_written_with_the_request_and_run_after_commit(self):
        with syncing(self.ok):
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                job = self.request()
            self.assertEqual((job.status, job.active_key, self.calls), ('queued', f'rmm:{self.conn.pk}', []))
            self.assertEqual(len(callbacks), 1)
            callbacks[0]()
        job.refresh_from_db()
        self.assertEqual((job.status, job.message, job.active_key, job.attempts), ('done', 'synced 3 devices', None, 1))
        self.assertIsNotNone(job.finished_at)
        self.assertEqual(self.calls, [self.conn.pk])

    def test_process_stopped_before_the_start(self):
        job = self.queued()
        with syncing(self.ok):
            self.assertIn('1 due, 1 run', self.tick())
            self.assertIn('0 due, 0 run', self.tick())
        job.refresh_from_db()
        self.assertEqual((job.status, self.calls), ('done', [self.conn.pk]))
        self.assertEqual([a.description for a in results()], [
            'Retry requested for RMM connection "Tactical Acme".',
            'Retry of RMM connection "Tactical Acme" finished: synced 3 devices'])
        self.assertEqual({a.user for a in results()}, {self.syncer})

    def test_process_stopped_during_the_run(self):
        job = self.queued()
        self.assertTrue(rq.claim(job.pk, 'web-1:10:dead'))
        with syncing(self.ok):
            self.assertIn('0 due', self.tick())         # its lease still runs
            expire(job)
            self.assertIn('1 due, 1 run', self.tick())
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts, self.calls), ('done', 2, [self.conn.pk]))

    def test_pressing_retry_again_starts_an_abandoned_row(self):
        job = self.queued()
        with syncing(self.ok), self.captureOnCommitCallbacks(execute=True), \
                self.assertRaisesMessage(ho.RetryRefused, 'A retry of this connection is already running.'):
            self.request()
        job.refresh_from_db()
        self.assertEqual((job.status, IntegrationRetry.objects.count()), ('done', 1))

    def test_attempt_limit(self):
        job = self.queued()
        for n in range(rq.MAX_ATTEMPTS):
            self.assertTrue(rq.claim(job.pk, f'web:{n}:dead'))
            expire(job)
        self.assertFalse(rq.claim(job.pk, 'web:9:x'))
        with syncing(self.ok):
            self.assertIn('0 run, 1 failed', self.tick())
        job.refresh_from_db()
        self.assertEqual((job.status, job.message, job.active_key), ('failed', rq.INTERRUPTED, None))
        self.assertEqual(self.calls, [])
        self.assertFalse(results()[-1].success)
        self.assertIn('interrupted 3 times', results()[-1].description)
        self.queued()                                   # the connection is free again

    # -- once at a time ---------------------------------------------------------

    def test_two_workers_run_it_once(self):
        job = self.queued()

        def second_worker_arrives(conn):
            self.assertFalse(rq.run_one(job.pk))
            self.assertEqual(rq.tick()['due'], 0)
            return self.ok(conn)
        with syncing(second_worker_arrives):
            self.assertTrue(rq.run_one(job.pk))
            self.assertFalse(rq.run_one(job.pk))
        self.assertEqual(self.calls, [self.conn.pk])
        self.assertEqual(len(results()), 2)

    def test_one_unfinished_retry_per_connection(self):
        self.queued()
        with self.assertRaises(ho.RetryRefused):
            self.queued()
        self.queued(conn=make_rmm(self.org, name='Second'))
        self.assertEqual(IntegrationRetry.objects.count(), 2)
        self.assertEqual(len(results()), 2)             # the refused one is not audited

    def test_waits_for_another_sync_of_the_connection(self):
        """The sync lock a killed process (or the scheduled sync) holds."""
        job = self.queued()
        self.assertTrue(acquire_sync_lock(self.conn))
        with syncing(lambda conn: run_locked(conn, lambda: self.ok(conn))):
            self.tick()
            job.refresh_from_db()
            self.assertEqual((job.status, job.attempts, job.message), ('queued', 0, rq.WAITING))
            self.assertIn('0 due', self.tick())          # not before WAIT is over
            RMMConnection.objects.filter(pk=self.conn.pk).update(sync_lock_until=None)
            IntegrationRetry.objects.filter(pk=job.pk).update(not_before=timezone.now())
            self.tick()
        job.refresh_from_db()
        self.assertEqual((job.status, job.message), ('done', 'synced 3 devices'))

    def test_waiting_ends(self):
        job = self.queued()
        IntegrationRetry.objects.filter(pk=job.pk).update(requested_at=timezone.now() - rq.MAX_WAIT * 2)
        acquire_sync_lock(self.conn)
        with syncing(lambda conn: run_locked(conn, lambda: self.ok(conn))):
            self.tick()
        job.refresh_from_db()
        self.assertEqual((job.status, job.message), ('failed', rq.WAITED_TOO_LONG))

    # -- lease --------------------------------------------------------------------

    def test_renewal_extends_only_the_owners_lease(self):
        job = self.queued()
        start = timezone.now()
        self.assertTrue(rq.claim(job.pk, 'a', start))
        self.assertTrue(rq.renew(job.pk, 'a', start + timedelta(minutes=4)))
        self.assertFalse(rq.renew(job.pk, 'b'))
        later = start + timedelta(minutes=8)            # past the first lease, inside the renewed one
        self.assertFalse(rq.claim(job.pk, 'b', later))
        self.assertTrue(rq.claim(job.pk, 'b', start + timedelta(minutes=10)))
        self.assertFalse(rq.renew(job.pk, 'a'))

    def test_keeper_runs_only_while_the_sync_runs(self):
        job = self.queued()
        seen = []

        def sync(conn):
            seen.extend(t for t in threading.enumerate() if isinstance(t, rq.LeaseKeeper))
            raise RuntimeError('token=SECRET-KEY-1234')
        with syncing(sync), self.assertLogs('integrations.retry_queue', 'ERROR'):
            rq.run_one(job.pk)
        self.assertEqual([t.job_id for t in seen], [job.pk])
        self.assertTrue(seen[0].daemon)
        self.assertFalse(seen[0].is_alive())

    def test_keeper_stops_on_a_lost_lease_and_after_the_time_limit(self):
        with mock.patch.object(rq, 'renew', side_effect=[True, OSError('locked'), False]) as renew, \
                self.assertLogs('integrations.retry_queue', 'WARNING'):
            keeper = rq.LeaseKeeper(1, 'w', interval=0.01)
            keeper.start()
            keeper.join(10)
        self.assertFalse(keeper.is_alive())
        self.assertEqual(renew.call_count, 3)
        with mock.patch.object(rq, 'renew', return_value=True), self.assertLogs('integrations.retry_queue', 'ERROR'):
            keeper = rq.LeaseKeeper(1, 'w', interval=0.01, max_run=timedelta(seconds=0.05))
            keeper.start()
            keeper.join(10)
        self.assertFalse(keeper.is_alive())

    def test_lost_lease_records_nothing_over_the_new_owner(self):
        job = self.queued()

        def sync(conn):
            expire(job)
            self.assertTrue(rq.claim(job.pk, 'new-owner'))
            return True, 'late result'
        with syncing(sync), self.assertLogs('integrations.retry_queue', 'WARNING'):
            rq.run_one(job.pk)
        job.refresh_from_db()
        self.assertEqual((job.status, job.claimed_by, job.message), ('running', 'new-owner', ''))
        self.assertEqual(len(results()), 1)             # only the request

    # -- checked again before the run --------------------------------------------

    def assertRefused(self, job, message):
        with syncing(self.ok):
            self.tick()
        job.refresh_from_db()
        self.assertEqual((job.status, job.message, self.calls), ('failed', message, []))
        self.assertFalse(results()[-1].success)
        self.assertIn(message, results()[-1].description)

    def test_connection_turned_off(self):
        job = self.queued()
        RMMConnection.objects.filter(pk=self.conn.pk).update(is_active=False)
        self.assertRefused(job, rq.CONNECTION_OFF)

    def test_connection_deleted(self):
        job = self.queued()
        self.conn.delete()
        self.assertRefused(job, rq.CONNECTION_GONE)

    def test_source_switched_off(self):
        job = self.queued()
        with syncing(self.ok, enabled=lambda: False):
            self.tick()
        job.refresh_from_db()
        self.assertEqual((job.status, job.message, self.calls), ('failed', rq.SOURCE_OFF, []))

    def test_requester_deactivated(self):
        job = self.queued()
        User.objects.filter(pk=self.syncer.pk).update(is_active=False)
        self.assertRefused(job, rq.REQUESTER_GONE)

    def test_requester_deleted(self):
        user = make_staff('retry-leaver', integrations_view=True, integrations_sync=True)
        job = self.queued(user=user)
        user.delete()
        self.assertRefused(job, rq.REQUESTER_GONE)

    def test_requester_lost_the_permission(self):
        job = self.queued()
        RoleTemplate.objects.filter(name='role retry-syncer').update(integrations_sync=False)
        self.assertRefused(job, rq.REQUESTER_REFUSED)

    def test_requester_is_no_longer_staff(self):
        job = self.queued()
        profile = User.objects.get(pk=self.syncer.pk).profile
        type(profile).objects.filter(pk=profile.pk).update(user_type='org_user')
        self.assertRefused(job, rq.REQUESTER_REFUSED)

    # -- customer isolation ---------------------------------------------------------

    def test_customer_view_is_kept_for_the_run(self):
        with self.assertRaises(LookupError):
            self.queued(org=self.other)
        self.assertFalse(IntegrationRetry.objects.exists())
        job = self.queued(org=self.org)
        self.assertEqual((job.in_customer_view, job.scope_organization), (True, self.org))
        # Moved to another customer before the run: outside the view it was asked from.
        RMMConnection.objects.filter(pk=self.conn.pk).update(organization=self.other)
        self.assertRefused(job, rq.REQUESTER_REFUSED)

    def test_lost_customer_view_is_not_read_as_global_view(self):
        job = self.queued(org=self.org)
        IntegrationRetry.objects.filter(pk=job.pk).update(scope_organization=None)
        self.assertRefused(job, rq.REQUESTER_REFUSED)

    def test_customer_view_run(self):
        job = self.queued(org=self.org)
        with syncing(self.ok):
            self.tick()
        job.refresh_from_db()
        self.assertEqual((job.status, results()[-1].organization), ('done', self.org))

    # -- results, audit, housekeeping --------------------------------------------

    def test_secrets_are_redacted_in_the_row_and_the_audit_log(self):
        job = self.queued()
        with syncing(lambda c: (False, 'refused key SECRET-KEY-1234')):
            self.tick()
        job.refresh_from_db()
        self.assertEqual(job.status, 'failed')          # a sync that ran and failed is a result, not repeated
        self.assertEqual(job.attempts, 1)
        for text in (job.message, results()[-1].description, str(results()[-1].extra_data)):
            self.assertNotIn('SECRET-KEY-1234', text)
        job = self.queued()
        with syncing(mock.Mock(side_effect=RuntimeError('SECRET-KEY-1234'))), \
                self.assertLogs('integrations.retry_queue', 'ERROR'):
            self.tick()
        job.refresh_from_db()
        self.assertEqual(job.message, 'Retry failed (RuntimeError). See the server log.')

    def test_prune_keeps_recent_and_unfinished_rows(self):
        old = timezone.now() - rq.KEEP - timedelta(days=1)
        for status, finished in (('done', old), ('failed', old), ('done', timezone.now()), ('running', None)):
            IntegrationRetry.objects.create(source='rmm', connection_id=1, status=status, requested_at=old,
                                            claimed_until=timezone.now() + rq.LEASE, finished_at=finished)
        self.assertEqual(rq.tick()['pruned'], 2)
        self.assertEqual(set(IntegrationRetry.objects.values_list('status', flat=True)), {'done', 'running'})

    def test_scheduler_task(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS, LONG_TASKS
        self.assertEqual(COMMAND_TASKS['integration_retry_queue'], ('integration_retry_queue', []))
        self.assertIn('integration_retry_queue', LONG_TASKS)
        ScheduledTask.get_or_create_defaults()
        task = ScheduledTask.objects.get(task_type='integration_retry_queue')
        self.assertEqual((task.interval_minutes, task.enabled), (1, True))

    def test_page_reads_no_queue_rows(self):
        self.client.force_login(self.syncer)
        self.queued()
        with CaptureQueriesContext(db) as queries:
            r = self.client.get(reverse('integrations:health'))
        self.assertFalse([q for q in queries.captured_queries if 'integrations_retry' in q['sql']])
        self.assertContains(r, 'Retry requested for RMM connection')


@override_settings(INTEGRATION_RETRY_INLINE=False)
class RetryThreadTests(TransactionTestCase):
    """Real threads on real commits: the immediate start and the renewal."""
    serialized_rollback = True

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser('retry-root', 'r@x.test', 'pw')
        self.conn = make_rmm(Organization.objects.create(name='Thread Retry', slug='thread-retry'))

    def test_background_start_renews_the_lease_while_the_sync_runs(self):
        seen = {}

        def sync(conn):
            row = IntegrationRetry.objects.filter(connection_id=conn.pk)
            row.update(claimed_until=timezone.now() - timedelta(seconds=1))     # about to be taken over
            deadline = timezone.now() + timedelta(seconds=15)
            while timezone.now() < deadline and not seen.get('renewed'):
                seen['renewed'] = row.get().claimed_until > timezone.now()
                threading.Event().wait(0.05)
            seen['in_transaction'] = db.in_atomic_block
            return True, 'done'
        req = RequestFactory().post('/')
        req.user, req.current_organization = self.admin, None
        with syncing(sync), mock.patch.object(rq, 'RENEW_SECONDS', 0.1):
            ho.request_retry(req, 'rmm', self.conn.pk)
            for t in threading.enumerate():
                if t.name == 'integration-retry':
                    t.join(30)
        job = IntegrationRetry.objects.get()
        self.assertEqual((job.status, job.attempts), ('done', 1))
        self.assertEqual(seen, {'renewed': True, 'in_transaction': False})
