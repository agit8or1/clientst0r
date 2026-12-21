"""Exactly one scheduler runner across hosts (roadmap 59.12).

Two hosts with the scheduler timer enabled must never run the same task twice.
SchedulerLease (core/scheduler_lease.py) picks the runner per lane; standby
processes exit and take over once the runner stops renewing. ScheduledTask.claim()
re-checks that a task is still due inside its UPDATE, so a runner working from an
old snapshot cannot re-run a task another runner just finished.
"""
import threading
import time
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from core import scheduler_lease as L
from core.management.commands import run_scheduler
from core.models import ScheduledTask, SchedulerLease


def _expire(name):
    SchedulerLease.objects.filter(name=name).update(expires_at=timezone.now() - timedelta(seconds=1))


class LeaseTests(TestCase):

    def test_first_holder_wins_and_second_stands_by(self):
        self.assertTrue(L.acquire('scheduler', 'host-a:1:x', ttl=60))
        self.assertFalse(L.acquire('scheduler', 'host-b:2:y', ttl=60))
        self.assertEqual(L.current('scheduler').holder, 'host-a:1:x')

    def test_holder_renews_its_own_lease(self):
        L.acquire('scheduler', 'a', ttl=60)
        before = L.current('scheduler').expires_at
        self.assertTrue(L.renew('scheduler', 'a', ttl=600))
        self.assertGreater(L.current('scheduler').expires_at, before)
        self.assertFalse(L.renew('scheduler', 'b', ttl=600))

    def test_expired_lease_is_taken_over(self):
        L.acquire('scheduler', 'a', ttl=60)
        _expire('scheduler')
        self.assertFalse(L.renew('scheduler', 'a', ttl=60), 'an expired lease is not renewed')
        self.assertTrue(L.acquire('scheduler', 'b', ttl=60))
        lease = L.current('scheduler')
        self.assertEqual(lease.holder, 'b')
        self.assertEqual(lease.previous_holder, 'a')
        self.assertEqual(lease.takeovers, 1)
        self.assertEqual(lease.taken_over_from, 'a')
        # The old holder, back from the dead, does not get it back.
        self.assertFalse(L.acquire('scheduler', 'a', ttl=60))

    def test_released_lease_is_free_at_once_and_not_a_takeover(self):
        L.acquire('scheduler', 'a', ttl=600)
        self.assertTrue(L.release('scheduler', 'a'))
        self.assertTrue(L.acquire('scheduler', 'b', ttl=600))
        self.assertEqual(L.current('scheduler').takeovers, 0)
        self.assertEqual(L.current('scheduler').taken_over_from, '')

    def test_release_by_non_holder_does_nothing(self):
        L.acquire('scheduler', 'a', ttl=600)
        self.assertFalse(L.release('scheduler', 'b'))
        self.assertEqual(L.current('scheduler').holder, 'a')

    def test_lanes_have_separate_leases(self):
        self.assertEqual(L.lease_name_for_lane('all'), L.lease_name_for_lane('short'))
        self.assertNotEqual(L.lease_name_for_lane('long'), L.lease_name_for_lane('short'))
        self.assertTrue(L.acquire(L.lease_name_for_lane('short'), 'a', ttl=60))
        self.assertTrue(L.acquire(L.lease_name_for_lane('long'), 'b', ttl=60))


class ClaimRechecksDueTests(TestCase):
    """Regression: claim() used to accept any row not marked running, so a
    runner holding a stale snapshot re-ran a task the other runner had just
    completed and rescheduled."""

    def setUp(self):
        self.task, _ = ScheduledTask.objects.update_or_create(
            task_type='psa_sync',
            defaults={'interval_minutes': 60, 'enabled': True, 'last_status': 'success',
                      'last_run_at': timezone.now() - timedelta(hours=2),
                      'next_run_at': timezone.now() - timedelta(minutes=1)},
        )

    def test_stale_snapshot_cannot_reclaim_a_finished_task(self):
        first = ScheduledTask.objects.get(pk=self.task.pk)
        stale = ScheduledTask.objects.get(pk=self.task.pk)
        self.assertTrue(first.should_run() and stale.should_run())
        self.assertTrue(first.claim())
        first.mark_completed()
        self.assertFalse(stale.claim())

    def test_a_task_not_yet_due_cannot_be_claimed(self):
        ScheduledTask.objects.filter(pk=self.task.pk).update(
            next_run_at=timezone.now() + timedelta(minutes=30))
        self.assertFalse(self.task.claim())

    def test_never_run_task_without_next_run_is_claimable(self):
        ScheduledTask.objects.filter(pk=self.task.pk).update(
            last_status='pending', last_run_at=None, next_run_at=None)
        self.task.refresh_from_db()
        self.assertTrue(self.task.claim())


def _only_tasks_due(task_types):
    ScheduledTask.get_or_create_defaults()
    ScheduledTask.objects.update(enabled=False)
    past = timezone.now() - timedelta(minutes=1)
    for t in task_types:
        ScheduledTask.objects.filter(task_type=t).update(
            enabled=True, last_status='success', last_run_at=past - timedelta(hours=1),
            next_run_at=past)


class SchedulerCommandLeaseTests(TestCase):

    def _run(self, **kw):
        out = StringIO()
        with patch.object(run_scheduler.Command, 'run_task', lambda self, t: None):
            call_command('run_scheduler', stdout=out, **kw)
        return out.getvalue()

    def test_runner_takes_and_releases_the_lease(self):
        _only_tasks_due(['psa_sync'])
        out = self._run()
        self.assertIn("Lease 'scheduler' held by", out)
        self.assertIn('1 tasks run', out)
        lease = L.current('scheduler')
        self.assertEqual(lease.holder, '')
        self.assertIsNone(lease.expires_at)

    def test_standby_while_another_host_holds_the_lease(self):
        _only_tasks_due(['psa_sync'])
        L.acquire('scheduler', 'other-host:99:abc', ttl=600)
        out = self._run()
        self.assertIn("Standby: scheduler lease 'scheduler' is held by other-host:99:abc", out)
        task = ScheduledTask.objects.get(task_type='psa_sync')
        self.assertEqual(task.last_status, 'success')
        self.assertLess(task.next_run_at, timezone.now(), 'standby must not run or reschedule')

    def test_takeover_after_the_holder_host_dies(self):
        _only_tasks_due(['psa_sync'])
        L.acquire('scheduler', 'dead-host:99:abc', ttl=600)
        self.assertIn('Standby', self._run())
        _expire('scheduler')
        out = self._run()
        self.assertIn('1 tasks run', out)
        lease = L.current('scheduler')
        self.assertEqual(lease.takeovers, 1)
        self.assertEqual(lease.taken_over_from, 'dead-host:99:abc')
        self.assertIsNotNone(lease.taken_over_at)
        self.assertEqual(lease.holder, '', 'released at the end of the run')

    def test_long_lane_does_not_wait_for_the_short_lane(self):
        _only_tasks_due(['security_scan'])
        L.acquire('scheduler', 'other-host:99:abc', ttl=600)
        out = self._run(lane='long')
        self.assertIn("Lease 'scheduler-long' held by", out)

    def test_runner_stops_when_the_lease_is_lost(self):
        _only_tasks_due(['psa_sync', 'update_check'])

        class LostKeeper:
            def __init__(self, *a, **k):
                self.lost = threading.Event()
                self.lost.set()

            def start(self):
                pass

            def stop(self):
                pass

        with patch.object(L, 'LeaseKeeper', LostKeeper):
            out = self._run()
        self.assertIn('the scheduler lease was lost', out)
        self.assertIn('0 tasks run', out)


class ConcurrentRunnerTests(TransactionTestCase):
    """Real concurrency: separate threads, separate database connections,
    committed writes (TransactionTestCase), against the test database."""

    # Restore the serialized test data after the flush, as every concurrency
    # TransactionTestCase here does; without it the flush re-creates content
    # types and a later serialized_rollback class collides on MariaDB.
    serialized_rollback = True

    def _in_thread(self, fn, results, barrier):
        def target():
            try:
                barrier.wait(timeout=30)
                results.append(fn())
            except Exception as exc:  # surfaced through the assertion below
                results.append(exc)
            finally:
                connection.close()
        return threading.Thread(target=target)

    def test_only_one_of_many_simultaneous_acquires_wins(self):
        results, barrier = [], threading.Barrier(6)
        threads = [self._in_thread(lambda i=i: L.acquire('scheduler', f'h{i}', ttl=60), results, barrier)
                   for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual([r for r in results if isinstance(r, Exception)], [])
        self.assertEqual(results.count(True), 1, results)

    def test_two_concurrent_scheduler_runs_never_run_a_task_twice(self):
        due = ['psa_sync', 'update_check', 'asset_age_check']
        _only_tasks_due(due)
        executed, lock = [], threading.Lock()

        def slow_task(cmd, task):
            with lock:
                executed.append(task.task_type)
            time.sleep(0.2)

        outputs, barrier = [], threading.Barrier(2)

        def run():
            out = StringIO()
            call_command('run_scheduler', stdout=out)
            return out.getvalue()

        with patch.object(run_scheduler.Command, 'run_task', slow_task):
            threads = [self._in_thread(run, outputs, barrier) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(120)
        self.assertEqual([o for o in outputs if isinstance(o, Exception)], [])
        self.assertEqual(sorted(executed), sorted(due), 'every due task exactly once')
        self.assertEqual(sum('Standby' in o for o in outputs), 1, outputs)

    def test_keeper_renews_and_detects_a_lost_lease(self):
        self.assertTrue(L.acquire('scheduler', 'a', ttl=3))
        keeper = L.LeaseKeeper('scheduler', 'a', ttl=3)
        keeper.start()
        try:
            time.sleep(2.5)
            self.assertGreaterEqual(keeper.renewals, 1)
            self.assertFalse(keeper.lost.is_set())
            # Another runner takes the lease (as after a network partition).
            SchedulerLease.objects.filter(name='scheduler').update(holder='b')
            deadline = time.monotonic() + 5
            while not keeper.lost.is_set() and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertTrue(keeper.lost.is_set())
        finally:
            keeper.stop()
        self.assertFalse(keeper.is_alive())
