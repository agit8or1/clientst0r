"""Faster hand-over of a dead scheduler runner's claimed task (roadmap 59.17).

ScheduledTask records the runner (its lease holder id) that claimed a run, and
the runner's lease keeper renews the claim while the task runs. Another runner
may take the task over once the claiming holder has no live lease, has not
renewed the claim for one lease lifetime and -- when it ran on this host -- its
process is gone; never while the holder is alive, and never twice.
"""
import os
import subprocess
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

HOUR = timedelta(hours=1)


def _dead_pid():
    p = subprocess.Popen(['true'])
    p.wait()
    return p.pid


def _only_due(task_type):
    ScheduledTask.get_or_create_defaults()
    ScheduledTask.objects.update(enabled=False)
    ScheduledTask.objects.filter(task_type=task_type).update(
        enabled=True, last_status='success', last_run_at=timezone.now() - HOUR,
        next_run_at=timezone.now() - timedelta(minutes=1))
    return ScheduledTask.objects.get(task_type=task_type)


def _claimed_by(task, holder, renewed_ago=HOUR, started_ago=timedelta(minutes=10)):
    now = timezone.now()
    ScheduledTask.objects.filter(pk=task.pk).update(
        last_status='running', last_run_at=now - started_ago, claimed_by=holder,
        claim_renewed_at=now - renewed_ago if renewed_ago is not None else None)
    task.refresh_from_db()
    return task


class ClaimHandoverTests(TestCase):

    def setUp(self):
        self.task = _only_due('psa_sync')

    def test_claim_records_the_holder(self):
        self.assertTrue(self.task.claim('host-a:10:aa'))
        self.task.refresh_from_db()
        self.assertEqual(self.task.claimed_by, 'host-a:10:aa')
        self.assertIsNotNone(self.task.claim_renewed_at)

    def test_dead_holder_on_another_host_is_taken_over_after_its_lease_expired(self):
        L.acquire('scheduler', 'host-a:10:aa', ttl=60)
        _claimed_by(self.task, 'host-a:10:aa')
        self.assertFalse(self.task.should_run(), 'never while the holder has a live lease')
        self.assertFalse(self.task.claim('host-b:20:bb'))
        SchedulerLease.objects.filter(name='scheduler').update(expires_at=timezone.now() - timedelta(seconds=1))
        self.task.refresh_from_db()
        self.assertTrue(self.task.holder_is_gone())
        self.assertTrue(self.task.should_run())
        self.assertTrue(self.task.claim('host-b:20:bb'))
        self.task.refresh_from_db()
        self.assertEqual(self.task.claimed_by, 'host-b:20:bb')
        self.assertEqual(self.task.last_status, 'running')

    def test_live_lease_in_another_lane_keeps_the_claim(self):
        L.acquire('scheduler-long', 'host-a:10:aa', ttl=60)
        _claimed_by(self.task, 'host-a:10:aa')
        self.assertFalse(self.task.holder_is_gone())
        self.assertFalse(self.task.claim('host-b:20:bb'))

    def test_holder_that_lost_its_lease_but_still_renews_the_claim_keeps_it(self):
        _claimed_by(self.task, 'host-a:10:aa', renewed_ago=timedelta(seconds=5))
        self.assertFalse(self.task.should_run())
        self.assertFalse(self.task.claim('host-b:20:bb'))

    def test_local_holder_whose_process_exists_is_never_declared_dead(self):
        holder = f'{L.host_id()}:{os.getpid()}:cc'
        _claimed_by(self.task, holder)
        self.assertFalse(self.task.holder_is_gone())
        self.assertFalse(self.task.should_run())

    def test_local_holder_whose_process_is_gone_is_taken_over(self):
        holder = f'{L.host_id()}:{_dead_pid()}:dd'
        _claimed_by(self.task, holder)
        self.assertTrue(self.task.holder_is_gone())
        self.assertTrue(self.task.claim('new:1:ee'))

    def test_claim_rechecks_inside_the_update(self):
        """Judged dead from a stale read, but the holder renewed meanwhile."""
        _claimed_by(self.task, 'host-a:10:aa')
        self.assertTrue(self.task.holder_is_gone())
        ScheduledTask.objects.filter(pk=self.task.pk).update(claim_renewed_at=timezone.now())
        self.assertFalse(self.task.claim('host-b:20:bb'))
        # ... or another runner already took it over.
        ScheduledTask.objects.filter(pk=self.task.pk).update(
            claim_renewed_at=timezone.now() - HOUR, claimed_by='host-c:30:cc')
        self.assertFalse(self.task.claim('host-b:20:bb'))

    def test_claim_without_a_holder_keeps_the_stale_window_rule(self):
        _claimed_by(self.task, '', renewed_ago=None)
        self.assertFalse(self.task.should_run())
        self.assertFalse(self.task.claim('host-b:20:bb'))
        ScheduledTask.objects.filter(pk=self.task.pk).update(last_run_at=timezone.now() - timedelta(hours=7))
        self.task.refresh_from_db()
        self.assertTrue(self.task.should_run())

    def test_late_result_of_a_runner_that_was_taken_over_is_dropped(self):
        old = ScheduledTask.objects.get(pk=self.task.pk)
        self.assertTrue(old.claim('host-a:10:aa'))
        ScheduledTask.objects.filter(pk=self.task.pk).update(claimed_by='host-b:20:bb')
        self.assertFalse(old.mark_completed())
        self.task.refresh_from_db()
        self.assertEqual(self.task.last_status, 'running', "the new runner's claim stays")
        self.assertEqual(self.task.claimed_by, 'host-b:20:bb')

    def test_own_result_is_recorded(self):
        self.assertTrue(self.task.claim('host-a:10:aa'))
        runs = self.task.run_count
        self.assertTrue(self.task.mark_completed())
        self.task.refresh_from_db()
        self.assertEqual((self.task.last_status, self.task.run_count), ('success', runs + 1))
        self.assertGreater(self.task.next_run_at, timezone.now())


class RunnerReclaimTests(TestCase):

    def _run(self):
        out = StringIO()
        ran = []
        with patch.object(run_scheduler.Command, 'run_task', lambda self, t: ran.append(t.task_type)):
            call_command('run_scheduler', stdout=out)
        return out.getvalue(), ran

    def test_runner_reclaims_the_dead_holders_task_once(self):
        task = _only_due('psa_sync')
        L.acquire('scheduler', 'dead-host:99:abc', ttl=60)
        _claimed_by(task, 'dead-host:99:abc')
        out, ran = self._run()
        self.assertIn('Standby', out)
        self.assertEqual(ran, [])
        SchedulerLease.objects.filter(name='scheduler').update(expires_at=timezone.now() - timedelta(seconds=1))
        out, ran = self._run()
        self.assertEqual(ran, ['psa_sync'])
        self.assertIn('by runner dead-host:99:abc, whose lease expired', out)
        self.assertIn('1 stale run(s) reclaimed', out)
        task.refresh_from_db()
        self.assertEqual(task.last_status, 'success')
        out, ran = self._run()
        self.assertEqual(ran, [], 'not run a second time')

    def test_runner_leaves_a_task_whose_holder_is_alive(self):
        task = _only_due('psa_sync')
        L.acquire('scheduler-long', 'busy-host:7:xyz', ttl=600)
        _claimed_by(task, 'busy-host:7:xyz')
        out, ran = self._run()
        self.assertEqual(ran, [])
        self.assertIn('already running', out)

    def test_holder_is_recorded_on_the_task_the_runner_runs(self):
        task = _only_due('psa_sync')
        seen = []

        def capture(cmd, t):
            seen.append(ScheduledTask.objects.get(pk=t.pk).claimed_by)
        with patch.object(run_scheduler.Command, 'run_task', capture):
            out = StringIO()
            call_command('run_scheduler', stdout=out)
        holder = out.getvalue().split("Lease 'scheduler' held by ", 1)[1].split()[0]
        self.assertEqual(seen, [holder])
        task.refresh_from_db()
        self.assertEqual(task.claimed_by, holder)


class ConcurrentHandoverTests(TransactionTestCase):
    serialized_rollback = True

    def test_two_runners_reclaim_a_dead_holders_task_exactly_once(self):
        task = _only_due('psa_sync')
        _claimed_by(task, 'dead-host:99:abc')
        results, barrier = [], threading.Barrier(4)

        def attempt(i):
            try:
                t = ScheduledTask.objects.get(pk=task.pk)
                barrier.wait(timeout=30)
                results.append(t.claim(f'host-{i}:{i}:x'))
            except Exception as exc:
                results.append(exc)
            finally:
                connection.close()
        threads = [threading.Thread(target=attempt, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual([r for r in results if isinstance(r, Exception)], [])
        self.assertEqual(results.count(True), 1, results)

    def test_keeper_keeps_renewing_the_claim_after_losing_the_lease(self):
        task = _only_due('psa_sync')
        self.assertTrue(L.acquire('scheduler', 'a:1:x', ttl=3))
        self.assertTrue(task.claim('a:1:x'))
        keeper = L.LeaseKeeper('scheduler', 'a:1:x', ttl=3)
        keeper.track(task.pk)
        keeper.start()
        try:
            SchedulerLease.objects.filter(name='scheduler').update(holder='b:2:y')
            deadline = time.monotonic() + 6
            while not keeper.lost.is_set() and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertTrue(keeper.lost.is_set())
            before = keeper.claim_renewals
            time.sleep(2.5)
            self.assertGreater(keeper.claim_renewals, before, 'a live runner keeps its claim')
            task.refresh_from_db()
            self.assertLess(timezone.now() - task.claim_renewed_at, timedelta(seconds=3))
            self.assertFalse(task.holder_is_gone())
        finally:
            keeper.stop()
        self.assertFalse(keeper.is_alive())
