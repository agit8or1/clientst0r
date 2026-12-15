"""Support workflow refresh under lock contention and concurrent requests
(roadmap 51.94).

The two-app run (scripts/e2e/cross_peer, scenario s12) hit
"database is locked" followed by TransactionManagementError: refresh() held
one transaction around Rem0te's HTTP poll and its writes, swallowed the
lock error inside that transaction and then kept querying.

These tests run on real transactions (TransactionTestCase), so the engine's
own atomic blocks commit and on_commit side effects run as in production.

  * A lock reported on a write during the Rem0te poll is injected through
    Django's own error wrapper, exactly as SQLite's SQLITE_BUSY (or a
    MariaDB deadlock) surfaces.
  * Concurrent refreshes run in threads against the shared test database.
    SW_CONCURRENCY_ROUNDS (default 3) repeats the concurrent round.
"""
import os
import sqlite3
import threading
from unittest import mock

from django.db import OperationalError, connection, transaction
from django.test import TransactionTestCase, override_settings

from psa.models import TicketComment
from psa.routing.models import AlertPolicyRule
from psa.routing.tests_alerts import AlertBase, policy_on
from psa.tests._base import TEST_MIDDLEWARE
from psa_ai.models import RMMRequest
from tech_access.testing import grant

from . import engine
from .models import WorkflowRun
from .tests import FakeRem0teWithAlerts

SUCCEEDED_NOTE = 'Rem0te reports windows.service.start@1 succeeded'
SUCCEEDED_LOG = 'Rem0te reports the job succeeded'


def _shared_cache_db():
    """The default SQLite test database is in memory with a shared cache: a
    conflicting writer gets "database table is locked" at once, with no busy
    wait (see psa/routing/tests.py ConcurrencyTests)."""
    name = str(connection.settings_dict.get('NAME') or '')
    return connection.vendor == 'sqlite' and (':memory:' in name or 'mode=memory' in name)


# What the backend's driver raises for a held lock and for an unrelated
# failure: SQLite answers SQLITE_BUSY as "database is locked"; MariaDB/MySQL
# answer a deadlock (1213) or a lock wait timeout (1205), and e.g. 2013 for a
# lost connection.
LOCK = 'lock'
OTHER = 'other'


def _driver_error(conn, kind):
    if conn.vendor == 'mysql':
        if kind == LOCK:
            return conn.Database.OperationalError(1213, 'Deadlock found when trying to get lock; '
                                                        'try restarting transaction')
        return conn.Database.OperationalError(2013, 'Lost connection to server during query')
    return sqlite3.OperationalError('database is locked' if kind == LOCK else 'disk I/O error')


class _InjectLock:
    """An execute wrapper that makes the first `times` statements matching
    `match` fail the way the database driver reports a held write lock. It
    raises the driver's own exception inside connection.wrap_database_errors,
    so Django converts it and marks an open transaction as needing rollback,
    as it does for a real SQLITE_BUSY or MariaDB deadlock."""

    def __init__(self, match, times=1, kind=LOCK):
        self.match, self.left, self.kind, self.hits = match, times, kind, 0

    def __call__(self, execute, sql, params, many, context):
        if self.left > 0 and self.match(sql):
            self.left -= 1
            self.hits += 1
            conn = context['connection']
            with conn.wrap_database_errors:
                raise _driver_error(conn, self.kind)
        return execute(sql, params, many, context)


def _writes(table):
    def match(sql):
        s = sql.lstrip().upper()
        return s.startswith(('UPDATE', 'INSERT')) and table in sql
    return match


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RefreshTransactionTests(TransactionTestCase):
    # Restore migration-seeded rows after the flush, so later suites find them.
    serialized_rollback = True

    make_device = AlertBase.make_device
    event = AlertBase.event
    deliver = AlertBase.deliver
    raise_alert = AlertBase.raise_alert
    resolve = AlertBase.resolve
    link = AlertBase.link

    def setUp(self):
        AlertBase.setUp(self)
        self.fake.__class__ = FakeRem0teWithAlerts
        type(self.asset).objects.filter(pk=self.asset.pk).update(asset_type='desktop')
        self.asset.refresh_from_db()
        grant(self.tech, self.org, 'l2')
        policy_on()
        AlertPolicyRule.objects.create(name='Alpha to Lee', organization=self.org, conditions={},
                                       assign_mode='technician', assign_user=self.tech)
        self.raise_alert('cmsvc01', kind='SERVICE_STOPPED', title='SRV-01: service Spooler is Stopped')
        self.ticket = self.link('cmsvc01').ticket
        run = engine.start(self.tech, self.ticket, 'service-stopped')
        engine.propose(self.tech, run, 'windows.service.start@1', 'wf-spooler-1')
        self.run = WorkflowRun.objects.get(pk=run.pk)
        self.assertEqual(self.run.status, 'awaiting_approval')
        self.proposal = next(iter(self.fake.proposals.values()))

    def notes_with(self, text):
        return TicketComment.objects.filter(ticket=self.ticket, body__contains=text).count()

    def history_with(self, text):
        run = WorkflowRun.objects.get(pk=self.run.pk)
        return sum(text in h['text'] for h in run.history)

    def succeed_remotely(self):
        self.proposal.update(status='succeeded', outcome='succeeded',
                             observed={'before': 'stopped', 'after10s': 'running'})

    # -- the s12 failure ------------------------------------------------------

    def test_lock_while_recording_the_poll_does_not_break_the_transaction(self):
        """SQLite reports the write lock held while the polled proposal is
        recorded. Before 51.94 this was caught inside refresh()'s transaction
        and the next query raised TransactionManagementError."""
        self.succeed_remotely()
        inject = _InjectLock(_writes(RMMRequest._meta.db_table))
        with connection.execute_wrapper(inject):
            engine.refresh(self.run, force=True)
        self.assertEqual(inject.hits, 1)
        run = WorkflowRun.objects.get(pk=self.run.pk)
        self.assertEqual(run.status, 'verifying')
        self.assertEqual(RMMRequest.objects.get(pk=run.rmm_request_id).status, 'succeeded')
        self.assertEqual(self.notes_with(SUCCEEDED_NOTE), 1)
        self.assertEqual(self.history_with(SUCCEEDED_LOG), 1)

    def test_lock_on_the_run_write_retries_the_whole_unit_once(self):
        """The short write transaction is retried as a whole: the note is
        posted once, after the commit that succeeded."""
        self.succeed_remotely()
        inject = _InjectLock(_writes(WorkflowRun._meta.db_table), times=2)
        with connection.execute_wrapper(inject):
            engine.refresh(self.run, force=True)
        self.assertEqual(inject.hits, 2)
        self.assertEqual(WorkflowRun.objects.get(pk=self.run.pk).status, 'verifying')
        self.assertEqual(self.notes_with(SUCCEEDED_NOTE), 1)
        self.assertEqual(self.history_with(SUCCEEDED_LOG), 1)

    def test_retries_are_bounded_and_nothing_is_half_written(self):
        self.succeed_remotely()
        inject = _InjectLock(_writes(WorkflowRun._meta.db_table), times=1000)
        with connection.execute_wrapper(inject), mock.patch.object(engine.time, 'sleep') as slept:
            with self.assertRaises(OperationalError):
                engine.refresh(self.run, force=True)
        self.assertEqual(inject.hits, engine.LOCK_RETRIES)
        self.assertEqual(slept.call_count, engine.LOCK_RETRIES - 1)
        delays = [c.args[0] for c in slept.call_args_list]
        self.assertTrue(all(0 < d <= engine.LOCK_BACKOFF_MAX for d in delays), delays)
        self.assertEqual(WorkflowRun.objects.get(pk=self.run.pk).status, 'awaiting_approval')
        self.assertEqual(self.notes_with(SUCCEEDED_NOTE), 0)

    def test_other_database_errors_are_not_retried(self):
        self.succeed_remotely()
        inject = _InjectLock(_writes(WorkflowRun._meta.db_table), times=1000, kind=OTHER)
        with connection.execute_wrapper(inject), mock.patch.object(engine.time, 'sleep') as slept:
            with self.assertRaises(OperationalError):
                engine.refresh(self.run, force=True)
        self.assertEqual(inject.hits, 1)
        slept.assert_not_called()
        self.assertEqual(WorkflowRun.objects.get(pk=self.run.pk).status, 'awaiting_approval')

    def test_no_retry_inside_the_callers_transaction(self):
        """Inside an open transaction a failed statement leaves it unusable:
        the error goes to the caller, who rolls back as a whole."""
        self.succeed_remotely()
        inject = _InjectLock(_writes(WorkflowRun._meta.db_table), times=1000)
        with self.assertRaises(OperationalError):
            with transaction.atomic(), connection.execute_wrapper(inject):
                engine.refresh(self.run, force=True)
        self.assertEqual(inject.hits, 1)
        self.assertEqual(WorkflowRun.objects.get(pk=self.run.pk).status, 'awaiting_approval')

    def test_rem0te_is_polled_outside_any_transaction(self):
        from integrations.rem0te import actions as rem0te_actions
        seen = []
        real = rem0te_actions.refresh

        def spy(req, force=False):
            seen.append(connection.in_atomic_block)
            return real(req, force=force)
        self.succeed_remotely()
        with mock.patch.object(rem0te_actions, 'refresh', side_effect=spy):
            engine.refresh(self.run, force=True)
        self.assertEqual(seen, [False])

    def test_side_effects_wait_for_the_commit(self):
        """The ticket note is an on_commit effect: a rolled-back unit posts nothing."""
        self.succeed_remotely()
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                engine.refresh(self.run, force=True)
                self.assertEqual(self.notes_with(SUCCEEDED_NOTE), 0)
                raise RuntimeError('caller rolls back')
        self.assertEqual(WorkflowRun.objects.get(pk=self.run.pk).status, 'awaiting_approval')
        self.assertEqual(self.notes_with(SUCCEEDED_NOTE), 0)

    def test_repeated_refresh_is_idempotent(self):
        self.succeed_remotely()
        for _ in range(3):
            engine.refresh(self.run, force=True)
        self.assertEqual(WorkflowRun.objects.get(pk=self.run.pk).status, 'verifying')
        self.assertEqual(self.notes_with(SUCCEEDED_NOTE), 1)
        self.assertEqual(self.history_with(SUCCEEDED_LOG), 1)

    def test_repeated_propose_with_the_same_key_is_one_proposal(self):
        engine.propose(self.tech, self.run, 'windows.service.start@1', 'wf-spooler-1')
        self.assertEqual(len(self.fake.proposals), 1)
        self.assertEqual(RMMRequest.objects.filter(ticket=self.ticket).count(), 1)
        self.assertEqual(self.notes_with('requested windows.service.start@1 through Rem0te'), 1)
        # A different request while one is in progress is still refused.
        with self.assertRaises(engine.WorkflowRefused) as cm:
            engine.propose(self.tech, self.run, 'windows.service.start@1', 'wf-spooler-2')
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(len(self.fake.proposals), 1)

    # -- concurrent requests --------------------------------------------------

    def _concurrently(self, fn, n):
        barrier = threading.Barrier(n)
        errors = []

        def work():
            try:
                barrier.wait(timeout=10)
                fn()
            except Exception as exc:  # noqa: BLE001 — collected and asserted below
                errors.append(repr(exc))
            finally:
                connection.close()
        threads = [threading.Thread(target=work) for _ in range(n)]
        retries = 60 if _shared_cache_db() else engine.LOCK_RETRIES
        with mock.patch.object(engine, 'LOCK_RETRIES', retries):
            for th in threads:
                th.start()
            for th in threads:
                th.join(120)
        self.assertFalse(any(th.is_alive() for th in threads), 'a refresh hung')
        return errors

    def test_concurrent_refreshes_no_errors_no_duplicates(self):
        rounds = int(os.environ.get('SW_CONCURRENCY_ROUNDS', '3'))
        for i in range(rounds):
            with self.subTest(round=i):
                if i:
                    # Back to "approved, polled long ago" for the next round.
                    TicketComment.objects.filter(ticket=self.ticket, body__contains=SUCCEEDED_NOTE).delete()
                    WorkflowRun.objects.filter(pk=self.run.pk).update(status='approved', history=[], verify_by=None)
                    RMMRequest.objects.filter(pk=self.run.rmm_request_id).update(
                        status='approved', remote_status='approved')
                self.succeed_remotely()
                pk = self.run.pk
                errors = self._concurrently(lambda: engine.refresh(WorkflowRun(pk=pk), force=True), 6)
                self.assertEqual(errors, [])
                self.assertEqual(WorkflowRun.objects.get(pk=pk).status, 'verifying')
                self.assertEqual(self.notes_with(SUCCEEDED_NOTE), 1)
                self.assertEqual(self.history_with(SUCCEEDED_LOG), 1)
                self.assertEqual(RMMRequest.objects.filter(ticket=self.ticket).count(), 1)

    def test_concurrent_refresh_and_recovery_verify_once(self):
        """A poll and monitoring's alert.resolved arrive together (the s12
        end): the run is verified once, with one technician note."""
        self.succeed_remotely()
        engine.refresh(self.run, force=True)
        self.assertEqual(WorkflowRun.objects.get(pk=self.run.pk).status, 'verifying')
        link = self.link('cmsvc01')
        from django.utils import timezone
        type(link).objects.filter(pk=link.pk).update(state='resolved', recovered_at=timezone.now())
        pk = self.run.pk

        def one(i):
            if i % 2:
                engine.on_alert_recovered(type(link).objects.get(pk=link.pk), None)
            else:
                engine.refresh(WorkflowRun(pk=pk), force=True)
        counter = iter(range(100))
        lock = threading.Lock()

        def fn():
            with lock:
                i = next(counter)
            one(i)
        errors = self._concurrently(fn, 6)
        self.assertEqual(errors, [])
        self.assertEqual(WorkflowRun.objects.get(pk=pk).status, 'verified')
        self.assertEqual(TicketComment.objects.filter(ticket=self.ticket, body__startswith='Technician note').count(),
                         1)
        self.assertEqual(self.history_with('Confirmed by monitoring'), 1)
