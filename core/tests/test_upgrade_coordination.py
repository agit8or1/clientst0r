"""Coordinated upgrade across application hosts (roadmap 59.18).

core/upgrade/coordination.py: a database upgrade lock next to the per-host
flock, a database maintenance flag the other hosts of a multi-host install
read, scheduler heartbeats per host, and the updater's refusals on an install
set up as multi-host (CLUSTER_MULTI_HOST). A single-host install keeps its
behaviour: no database read in the maintenance middleware, the upgrade still
runs when the database lock cannot be taken, and a second host seen in the
heartbeats is only a warning.
"""
import os
import shutil
import subprocess
import tempfile
import threading
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.db import OperationalError, connection
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from core import maintenance
from core.management.commands import run_scheduler
from core.models import ClusterHost, UpgradeCoordination
from core.upgrade import coordination as C
from core.upgrade import journal, preflight
from core.upgrade.revision import Target

SHA1, SHA2 = '1' * 40, '2' * 40


def _dead_pid():
    p = subprocess.Popen(['true'])
    p.wait()
    return p.pid


def _seen(host, ago=timedelta(seconds=10), version='3.17.1'):
    ClusterHost.objects.update_or_create(host_id=host, defaults={
        'last_seen_at': timezone.now() - ago, 'version': version})


class _Tmp:
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix='cs0r-coord-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        o = override_settings(MAINTENANCE_FLAG_FILE=str(self.tmp / 'run' / 'maintenance.json'),
                              UPGRADE_BACKUP_DIR=self.tmp / 'backups', CLUSTER_HOST_ID='host-a')
        o.enable()
        self.addCleanup(o.disable)
        for cache in (maintenance._cache, maintenance._cluster_cache):
            cache.reset()
            self.addCleanup(cache.reset)


class HostDetectionTests(_Tmp, TestCase):

    def test_single_host_has_nothing_to_report(self):
        self.assertEqual(C.check_hosts(), [])
        _seen('host-a')
        self.assertEqual(C.check_hosts(), [])
        self.assertEqual(C.check_hosts(auto=True), [], 'single host: the nightly update still runs')

    def test_other_host_without_the_setting_is_only_a_warning(self):
        _seen('host-b')
        warnings = C.check_hosts(auto=True)
        self.assertEqual(len(warnings), 1)
        self.assertIn('host-b', warnings[0])
        self.assertIn('CLUSTER_MULTI_HOST', warnings[0])
        _seen('host-b', ago=timedelta(hours=1))
        self.assertEqual(C.check_hosts(), [], 'a host gone for an hour is not reported')

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_multi_host_refuses_the_automatic_update(self):
        with self.assertRaisesRegex(C.Refused, 'automatic update does not run'):
            C.check_hosts(auto=True)

    @override_settings(CLUSTER_MULTI_HOST=True, CLUSTER_HOST_ALIVE_SECONDS=180)
    def test_multi_host_refuses_while_another_host_runs(self):
        _seen('host-b', ago=timedelta(seconds=30))
        with self.assertRaisesRegex(C.Refused, 'host-b'):
            C.check_hosts()
        _seen('host-b', ago=timedelta(seconds=400))
        self.assertEqual(C.check_hosts(), [], 'stopped as the procedure says: allowed')

    def test_heartbeat_upserts_one_row_per_host(self):
        self.assertTrue(C.record_heartbeat())
        self.assertTrue(C.record_heartbeat())
        self.assertEqual(list(ClusterHost.objects.values_list('host_id', flat=True)), ['host-a'])

    def test_every_scheduler_run_records_a_heartbeat_even_on_standby(self):
        from core import scheduler_lease
        scheduler_lease.acquire('scheduler', 'other:1:x', ttl=600)
        out = StringIO()
        with mock.patch.object(run_scheduler.Command, 'run_task', lambda s, t: None):
            call_command('run_scheduler', stdout=out)
        self.assertIn('Standby', out.getvalue())
        self.assertTrue(ClusterHost.objects.filter(host_id='host-a').exists())

    def test_heartbeat_failure_never_raises(self):
        with mock.patch.object(ClusterHost.objects, 'filter', side_effect=OperationalError('locked')):
            self.assertFalse(C.record_heartbeat())

    def test_preflight_reports_the_hosts(self):
        self.assertEqual(preflight.check_hosts().status, 'ok')
        _seen('host-b')
        self.assertEqual(preflight.check_hosts().status, 'warn')
        with override_settings(CLUSTER_MULTI_HOST=True):
            self.assertEqual(preflight.check_hosts().status, 'fail')


class UpgradeLockTests(_Tmp, TestCase):

    def test_first_holder_wins_another_host_is_refused(self):
        self.assertTrue(C.acquire('host-a:1:x')[0])
        won, row = C.acquire('host-b:2:y')
        self.assertFalse(won)
        self.assertEqual(row.holder, 'host-a:1:x')

    def test_expired_lock_is_free(self):
        C.acquire('host-b:2:y')
        UpgradeCoordination.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertTrue(C.acquire('host-a:1:x')[0])

    def test_lock_of_a_dead_local_process_is_free_at_once(self):
        C.acquire(f'host-a:{_dead_pid()}:z')
        self.assertTrue(C.acquire('host-a:1:x')[0])

    def test_lock_of_a_live_local_process_is_kept(self):
        C.acquire(f'host-a:{os.getpid()}:z')
        self.assertFalse(C.acquire('host-a:1:x')[0])

    def test_release_and_renew(self):
        C.acquire('host-a:1:x')
        C.set_maintenance('host-a:1:x', target_version='9.9.9')
        UpgradeCoordination.objects.update(expires_at=timezone.now() + timedelta(seconds=5),
                                           maintenance_expires_at=timezone.now() + timedelta(seconds=5))
        self.assertTrue(C.renew('host-a:1:x', stage='migrating', status='running'))
        row = C.state()
        self.assertGreater(row.expires_at, timezone.now() + timedelta(minutes=5))
        self.assertGreater(row.maintenance_expires_at, timezone.now() + timedelta(minutes=5))
        self.assertEqual(row.stage, 'migrating')
        self.assertFalse(C.renew('host-b:2:y'))
        self.assertTrue(C.release('host-a:1:x', status='complete'))
        row = C.state()
        self.assertEqual((row.holder, row.maintenance, row.status), ('', False, 'complete'))
        self.assertTrue(C.acquire('host-b:2:y')[0])


def _ok(request):
    return HttpResponse('app', status=200)


class ClusterMaintenanceFlagTests(_Tmp, TestCase):

    def setUp(self):
        super().setUp()
        self.rf = RequestFactory()
        self.mw = maintenance.MaintenanceModeMiddleware(_ok)
        C.acquire('host-b:2:y')
        C.set_maintenance('host-b:2:y', target_version='9.9.9', target_ref='v9.9.9')
        UpgradeCoordination.objects.update(host_id='host-b')

    def _get(self, path='/dashboard/'):
        maintenance._cluster_cache.reset()
        return self.mw(self.rf.get(path, HTTP_ACCEPT='text/html'))

    def test_single_host_install_never_reads_the_database(self):
        with self.assertNumQueries(0):
            r = self._get()
        self.assertEqual(r.status_code, 200)

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_other_hosts_serve_the_maintenance_page(self):
        r = self._get()
        self.assertEqual(r.status_code, 503)
        self.assertIn('9.9.9', r.content.decode())
        self.assertEqual(self._get('/health/').status_code, 200)
        self.assertEqual(self.mw(self.rf.get('/health/ready/')).status_code, 503)

    @override_settings(CLUSTER_MULTI_HOST=True, CLUSTER_HOST_ID='host-b')
    def test_the_upgrading_host_uses_only_its_file_flag(self):
        self.assertEqual(self._get().status_code, 200)

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_flag_lapses_when_not_renewed(self):
        UpgradeCoordination.objects.update(maintenance_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self._get().status_code, 200)

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_flag_lapses_after_two_hours_even_if_renewed(self):
        UpgradeCoordination.objects.update(maintenance_since=timezone.now() - timedelta(hours=3))
        self.assertEqual(self._get().status_code, 200)

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_cleared_flag(self):
        C.clear_maintenance('host-b:2:y')
        self.assertEqual(self._get().status_code, 200)

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_database_error_is_no_flag(self):
        with mock.patch.object(C, 'state', side_effect=OperationalError('gone')):
            self.assertEqual(self._get().status_code, 200)

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_host_behind_the_installed_release_serves_the_maintenance_page(self):
        C.clear_maintenance('host-b:2:y')
        UpgradeCoordination.objects.update(installed_version='999.0.0', installed_by_host='host-b')
        r = self._get()
        self.assertEqual(r.status_code, 503)
        self.assertIn('still being brought up to the same version', r.content.decode())
        from config.version import VERSION
        UpgradeCoordination.objects.update(installed_version=VERSION)
        self.assertEqual(self._get().status_code, 200)


class ApplyCoordinationTests(_Tmp, TestCase):
    """The real pipeline (core.upgrade.apply.run) with git, backup and the
    update script stubbed, as in test_upgrade_pipeline.ApplyPipelineTests."""

    def setUp(self):
        super().setUp()
        from core.upgrade import apply as upgrade_apply
        self.apply = upgrade_apply
        self.snap = self.tmp / 'backups' / 'snapshot-x'
        patches = [
            mock.patch.object(upgrade_apply, 'is_git_install', return_value=True),
            mock.patch.object(upgrade_apply, 'head_sha', return_value=SHA1),
            mock.patch.object(upgrade_apply, 'check_remote_unchanged'),
            mock.patch.object(upgrade_apply, 'fetch'),
            mock.patch.object(upgrade_apply, 'verify_release_tag', return_value='ok'),
            mock.patch.object(upgrade_apply, 'version_at', return_value='99.0.0'),
            mock.patch.object(upgrade_apply.preflight, 'run',
                              return_value=[preflight.Check('disk space', 'ok', 'plenty')]),
            mock.patch.object(upgrade_apply.snapshot, 'create', return_value=self.snap),
            mock.patch.object(upgrade_apply.snapshot, 'verify',
                              return_value={'ok': True, 'level': 'restore-test', 'checks': []}),
            mock.patch.object(upgrade_apply, '_groom'),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.target = Target('release', 'v99.0.0', SHA2)

    def _script(self, body):
        path = self.tmp / f'update-{len(list(self.tmp.iterdir()))}.sh'
        path.write_text('#!/bin/bash\n' + body)
        os.chmod(path, 0o700)
        return mock.patch.object(self.apply, 'extract_to_private_file', return_value=path)

    def _flag_at_script_start(self):
        """Wraps Popen to record the database flag when the script starts."""
        seen = {}
        real = subprocess.Popen

        def spy(*a, **k):
            row = C.state()
            seen['maintenance'] = bool(row and row.maintenance)
            seen['holder'] = row.holder if row else ''
            return real(*a, **k)
        return seen, mock.patch.object(self.apply.subprocess, 'Popen', side_effect=spy)

    def test_single_host_upgrade_as_before_with_the_lock_released(self):
        seen, spy = self._flag_at_script_start()
        with self._script('echo "Step 3/5: Running database migrations..."\n'
                          'echo "Step 3/5: Migrations completed"\necho "Update complete!"\n'), spy:
            r = self.apply.run(self.target)
        self.assertTrue(r['success'], r)
        self.assertFalse(seen['maintenance'], 'single host: no database flag')
        self.assertTrue(seen['holder'].startswith('host-a:'), 'the database lock is held during the run')
        row = C.state()
        self.assertEqual((row.holder, row.status, row.installed_version), ('', 'complete', '99.0.0'))
        self.assertIsNone(maintenance.read_flag(), 'file flag cleared as before')

    def test_single_host_runs_when_the_database_lock_is_unavailable(self):
        with mock.patch.object(C, 'acquire', side_effect=OperationalError('database is locked')), \
                self._script('echo "Update complete!"\n'):
            r = self.apply.run(self.target)
        self.assertTrue(r['success'], r)

    def test_auto_still_runs_on_a_single_host(self):
        with self._script('echo "Update complete!"\n'):
            r = self.apply.run(self.target, auto=True)
        self.assertTrue(r['success'], r)

    def test_another_live_upgrade_refuses_before_anything(self):
        C.acquire('host-b:2:y')
        with self._script('touch "$0.ran"\n') as m:
            r = self.apply.run(self.target)
        self.assertTrue(r['refused'])
        self.assertIn('Another upgrade is running', r['error'])
        m.assert_not_called()
        self.assertIsNone(journal.read(), 'refused before the journal was touched')
        self.assertEqual(C.state().holder, 'host-b:2:y')

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_multi_host_sets_the_database_flag_for_the_script_and_clears_it(self):
        seen, spy = self._flag_at_script_start()
        with self._script('echo "Update complete!"\n'), spy, \
                mock.patch.object(C._Keeper, 'start'), mock.patch.object(C._Keeper, 'stop'):
            r = self.apply.run(self.target)
        self.assertTrue(r['success'], r)
        self.assertTrue(seen['maintenance'])
        row = C.state()
        self.assertFalse(row.maintenance)
        self.assertEqual(row.holder, '')

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_multi_host_failed_script_clears_the_flag_and_releases(self):
        with self._script('echo "Step 3/5: Running database migrations..."\nexit 3\n'), \
                mock.patch.object(C._Keeper, 'start'), mock.patch.object(C._Keeper, 'stop'):
            r = self.apply.run(self.target)
        self.assertFalse(r['success'])
        row = C.state()
        self.assertEqual((row.maintenance, row.holder, row.status, row.installed_version),
                         (False, '', 'aborted', ''))

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_multi_host_refuses_auto(self):
        with self._script('exit 0\n') as m:
            r = self.apply.run(self.target, auto=True)
        self.assertTrue(r['refused'])
        self.assertIn('automatic update does not run', r['error'])
        m.assert_not_called()

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_multi_host_refuses_while_another_host_runs(self):
        _seen('host-b')
        with self._script('exit 0\n') as m:
            r = self.apply.run(self.target)
        self.assertTrue(r['refused'])
        self.assertIn('host-b', r['error'])
        m.assert_not_called()

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_multi_host_refuses_when_the_lock_cannot_be_read(self):
        with mock.patch.object(C, 'acquire', side_effect=OperationalError('gone')), \
                self._script('exit 0\n') as m:
            r = self.apply.run(self.target)
        self.assertTrue(r['refused'])
        m.assert_not_called()

    def test_single_host_warns_about_another_host(self):
        _seen('host-b')
        with self._script('echo "Update complete!"\n'):
            r = self.apply.run(self.target)
        self.assertTrue(r['success'], r)
        self.assertIn('WARNING: Other application hosts', '\n'.join(r['output']))

    def test_upgrade_status_shows_the_cluster_state(self):
        C.acquire('host-b:2:y')
        out = StringIO()
        call_command('upgrade_status', stdout=out)
        self.assertIn('upgrade lock: held by host-b:2:y', out.getvalue())
        self.assertIn('single (default)', out.getvalue())


class TwoHostConcurrencyTests(TransactionTestCase):
    """Separate threads with separate connections and distinct host ids."""
    serialized_rollback = True

    def setUp(self):
        self.local = threading.local()
        p = mock.patch.object(C, 'host_id', lambda: getattr(self.local, 'host', 'main'))
        p.start()
        self.addCleanup(p.stop)

    def _threads(self, fns):
        results, barrier = {}, threading.Barrier(len(fns))

        def wrap(name, fn):
            def target():
                self.local.host = name
                try:
                    barrier.wait(timeout=30)
                    results[name] = fn()
                except Exception as exc:
                    results[name] = exc
                finally:
                    connection.close()
            return threading.Thread(target=target)
        threads = [wrap(n, f) for n, f in fns.items()]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        return results

    def test_only_one_host_can_start_an_upgrade(self):
        res = self._threads({f'host-{i}': (lambda i=i: C.acquire(f'host-{i}:{i}:x')[0]) for i in range(5)})
        self.assertEqual([r for r in res.values() if isinstance(r, Exception)], [])
        self.assertEqual(list(res.values()).count(True), 1, res)

    def test_cluster_lock_refuses_the_second_host(self):
        inside, release = threading.Event(), threading.Event()

        def host_a():
            with C.cluster_lock(start_keeper=False):
                inside.set()
                release.wait(30)
            return 'ran'

        def host_b():
            inside.wait(30)
            try:
                with C.cluster_lock(start_keeper=False):
                    return 'ran'
            except C.Refused as e:
                return f'refused: {e}'
            finally:
                release.set()
        res = self._threads({'host-a': host_a, 'host-b': host_b})
        self.assertEqual(res['host-a'], 'ran')
        self.assertTrue(str(res['host-b']).startswith('refused: Another upgrade is running'), res)
        self.assertEqual(UpgradeCoordination.objects.get().holder, '')

    @override_settings(CLUSTER_MULTI_HOST=True)
    def test_flag_set_by_one_host_is_seen_by_the_other(self):
        set_, checked = threading.Event(), threading.Event()

        def host_a():
            won, _ = C.acquire('host-a:1:x')
            C.set_maintenance('host-a:1:x', target_version='9.9.9')
            seen_by_a = C.remote_maintenance()
            set_.set()
            checked.wait(30)
            C.release('host-a:1:x')
            return (won, seen_by_a)

        def host_b():
            set_.wait(30)
            during = C.remote_maintenance()
            checked.set()
            return during
        res = self._threads({'host-a': host_a, 'host-b': host_b})
        self.assertEqual(res['host-a'], (True, None), 'the upgrading host relies on its file flag')
        self.assertEqual(res['host-b']['reason'], 'cluster_upgrade')
        self.assertEqual(res['host-b']['host'], 'host-a')
        self.assertIsNone(C.remote_maintenance(), 'released: no flag')

    def test_keeper_renews_the_lock(self):
        C.acquire('main:1:x')
        UpgradeCoordination.objects.update(expires_at=timezone.now() + timedelta(seconds=2))
        keeper = C._Keeper('main:1:x', interval=0.3)
        keeper.start()
        try:
            deadline = timezone.now() + timedelta(seconds=5)
            while keeper.renewals < 1 and timezone.now() < deadline:
                threading.Event().wait(0.1)
        finally:
            keeper.stop()
        self.assertGreaterEqual(keeper.renewals, 1)
        self.assertGreater(UpgradeCoordination.objects.get().expires_at, timezone.now() + timedelta(minutes=5))
