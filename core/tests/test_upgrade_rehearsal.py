"""Migration rehearsal on a copy of the database (51.153).

The rehearsal itself runs for real (a subprocess with a hard timeout, the
SQLite backup-API copy, the scratch directory and its cleanup, the stored
result); only git is replaced by a stand-in that "checks out" a tiny fake
release whose manage.py prints what `migrate -v 2` prints. Nothing here
touches the install's database, checkout or state files.
"""
import json
import os
import shutil
import sqlite3
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from core.upgrade import rehearsal
from core.upgrade.revision import Target

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]
SHA = 'a' * 40

MIGRATE_OUTPUT = '''Operations to perform:
  Apply all migrations: core, threat_exposure
Running pre-migrate handlers for application core
Running migrations:
  Applying core.0151_upgrade_auto_rehearse... OK (0.012s)
  Applying threat_exposure.0012_ti_foundation... OK (95.400s)
  Applying threat_exposure.0013_catalog... OK (2.250s)
Running post-migrate handlers for application core
'''


def fake_manage_py(body):
    return ('import os, sqlite3, sys, time\n'
            'assert sys.argv[1:] == ["migrate", "--noinput", "-v", "2"], sys.argv\n'
            # The copy is the database the release sees, next to manage.py.
            'db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "db.sqlite3")\n'
            'assert sqlite3.connect(db).execute("select v from t").fetchone()[0] == "live"\n'
            'assert os.environ["DB_ENGINE"] == "sqlite3"\n'
            'assert os.environ["CLIENTST0R_REHEARSAL"] == "1"\n' + body)


class _Base(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='cs0r-rehearse-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        o = override_settings(UPGRADE_BACKUP_DIR=self.tmp / 'backups' / 'upgrades',
                              UPDATE_PROGRESS_DIR=self.tmp / 'run',
                              UPGRADE_REHEARSAL_DIR=self.tmp / 'rehearsal')
        o.enable()
        self.addCleanup(o.disable)
        # A "live" WAL database with an uncheckpointed commit: the copy must hold it.
        self.live = self.tmp / 'live.sqlite3'
        con = sqlite3.connect(self.live)
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('PRAGMA wal_autocheckpoint=0')
        con.execute('create table t (v text)')
        con.execute("insert into t values ('live')")
        con.commit()
        self.addCleanup(con.close)
        self.manage_body = f'print({MIGRATE_OUTPUT!r})\n'
        self.git_calls = []
        self.checkouts = []
        patches = [
            mock.patch.object(rehearsal, '_db_file', return_value=self.live),
            mock.patch('core.upgrade.snapshot.db_engine', return_value='sqlite'),
            mock.patch('core.upgrade.revision.is_git_install', return_value=True),
            mock.patch('core.upgrade.revision.git', side_effect=self.fake_git),
            mock.patch.object(rehearsal, 'verify_revision', return_value='99.0.0'),
            mock.patch.object(rehearsal, '_audit'),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.target = Target('release', 'v99.0.0', SHA)

    def fake_git(self, *args, **kw):
        self.git_calls.append(args)
        ok = SimpleNamespace(returncode=0, stdout='', stderr='')
        if args[:2] == ('worktree', 'add'):
            code = Path(args[3])
            code.mkdir()
            (code / 'manage.py').write_text(fake_manage_py(self.manage_body))
            self.checkouts.append(code)
        elif args[:2] == ('worktree', 'remove'):
            shutil.rmtree(args[3], ignore_errors=True)
        elif args[0] == 'ls-tree':
            ok.stdout = f'100644 blob {"b" * 40}    1000\tmanage.py\n'
        return ok


class RehearsalRunTests(_Base):
    def test_success_records_timings_and_cleans_up(self):
        r = rehearsal.run(self.target)
        self.assertEqual(r['status'], 'ok', r)
        self.assertEqual(r['applied_count'], 3)
        self.assertEqual(r['slowest'][0], {'name': 'threat_exposure.0012_ti_foundation', 'seconds': 95.4})
        self.assertEqual(r['expected_downtime_minutes'], 1)   # the stand-in itself is fast
        self.assertIsNotNone(r['migrate_seconds'])
        # Copy and checkout are gone; the live checkout was never used.
        self.assertEqual(len(self.checkouts), 1)
        self.assertFalse(self.checkouts[0].exists())
        self.assertEqual([p.name for p in (self.tmp / 'rehearsal').iterdir()], ['rehearse.lock'])
        self.assertTrue(any(c[:2] == ('worktree', 'remove') for c in self.git_calls))
        self.assertNotIn(('worktree', 'prune'), self.git_calls)
        stored = rehearsal.read_state()
        self.assertEqual(stored['status'], 'ok')
        self.assertEqual(stat.S_IMODE(os.stat(rehearsal.state_path()).st_mode), 0o600)
        # The live database is unchanged.
        self.assertEqual(sqlite3.connect(self.live).execute('select count(*) from t').fetchone()[0], 1)

    def test_scratch_directory_is_private_while_it_runs(self):
        self.manage_body = ('import stat\n'
                            'd = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n'
                            'print("mode", oct(stat.S_IMODE(os.stat(d).st_mode)))\n'
                            'print("db", oct(stat.S_IMODE(os.stat(db).st_mode)))\n'
                            f'print({MIGRATE_OUTPUT!r})\n')
        r = rehearsal.run(self.target)
        self.assertEqual(r['status'], 'ok', r)
        self.assertIn('mode 0o700', r['output_tail'])
        self.assertIn('db 0o600', r['output_tail'])

    def test_no_migrations_means_no_downtime(self):
        self.manage_body = 'print("Operations to perform:\\nRunning migrations:\\n  No migrations to apply.")\n'
        r = rehearsal.run(self.target)
        self.assertEqual((r['status'], r['applied_count'], r['expected_downtime_minutes']), ('ok', 0, 0))

    def test_failed_migration_is_reported_not_claimed(self):
        self.manage_body = ('print("  Applying core.0151_x... OK (0.1s)")\n'
                            'print("  Applying threat_exposure.0012_y...", flush=True)\n'
                            'print("django.db.utils.OperationalError: no such column: foo")\n'
                            'sys.exit(1)\n')
        r = rehearsal.run(self.target)
        self.assertEqual(r['status'], 'failed')
        self.assertIn('no such column: foo', r['error'])
        self.assertIn('after 1 migration', r['error'])
        self.assertEqual(rehearsal.read_state()['status'], 'failed')
        self.assertFalse(self.checkouts[0].exists())

    def test_missing_python_packages_are_said_honestly(self):
        self.manage_body = ('print("ModuleNotFoundError: No module named \'shinynewlib\'")\n'
                            'sys.exit(1)\n')
        r = rehearsal.run(self.target)
        self.assertEqual(r['status'], 'unavailable')
        self.assertTrue(r['error'].startswith('could not rehearse:'))
        self.assertIn("No module named 'shinynewlib'", r['error'])

    def test_hard_timeout(self):
        self.manage_body = 'print("  Applying core.0151_x... OK (0.1s)", flush=True)\ntime.sleep(30)\n'
        r = rehearsal.run(self.target, timeout=2)
        self.assertEqual(r['status'], 'timeout')
        self.assertEqual(r['applied_count'], 1)
        self.assertLess(r['migrate_seconds'], 20)
        self.assertFalse(self.checkouts[0].exists())

    def test_not_enough_disk_is_refused_before_anything(self):
        with mock.patch.object(rehearsal.shutil, 'disk_usage', return_value=SimpleNamespace(free=10)):
            r = rehearsal.run(self.target)
        self.assertEqual(r['status'], 'unavailable')
        self.assertIn('not enough free disk space', r['error'])
        self.assertEqual(self.checkouts, [])

    def test_mysql_is_not_rehearsed(self):
        with mock.patch('core.upgrade.snapshot.db_engine', return_value='mysql'):
            r = rehearsal.run(self.target)
        self.assertEqual(r['status'], 'unavailable')
        self.assertIn('only an SQLite database', r['error'])

    def test_refused_while_an_upgrade_runs(self):
        with mock.patch('core.upgrade.journal.assess', return_value={'state': 'running'}):
            r = rehearsal.run(self.target)
        self.assertEqual(r['status'], 'unavailable')
        self.assertIn('an upgrade is running', r['error'])

    def test_unverifiable_revision_is_not_run(self):
        rehearsal.verify_revision.side_effect = rehearsal.RehearsalRefused('the tag is not signed')
        r = rehearsal.run(self.target)
        self.assertEqual(r['status'], 'unavailable')
        self.assertEqual(self.checkouts, [])

    def test_child_environment_keeps_live_paths_out(self):
        with mock.patch.dict(os.environ, {'UPDATE_PROGRESS_DIR': '/live/run', 'CLIENTST0R_BACKUP_DIR': '/live/b'}):
            env = rehearsal._child_env(self.tmp / 's')
        self.assertNotIn('UPDATE_PROGRESS_DIR', env)
        self.assertEqual(env['CLIENTST0R_BACKUP_DIR'], str(self.tmp / 's' / 'backups'))
        self.assertEqual(env['ITDOCS_LOG_DIR'], str(self.tmp / 's' / 'logs'))

    def test_child_dotenv_keeps_keys_but_points_side_effects_at_the_scratch_dir(self):
        # load_dotenv(override=True) in the child finds the nearest .env first; the
        # live .env (database, uploads, logs) must never reach a rehearsal.
        live = self.tmp / 'live'
        live.mkdir()
        (live / '.env').write_text('APP_MASTER_KEY=k1\nDB_ENGINE=mysql\nexport DB_NAME=prod\n'
                                   'UPLOAD_ROOT=/var/lib/itdocs/uploads\nAPI_KEY_SECRET=k2\n')
        code, scratch = self.tmp / 'code', self.tmp / 'scratch'
        code.mkdir()
        scratch.mkdir()
        with self.settings(BASE_DIR=live):
            rehearsal._write_child_dotenv(code, scratch)
        text = (code / '.env').read_text()
        self.assertIn('APP_MASTER_KEY=k1', text)
        self.assertIn('API_KEY_SECRET=k2', text)
        self.assertNotIn('mysql', text)
        self.assertNotIn('prod', text)
        self.assertNotIn('/var/lib/itdocs/uploads', text)
        self.assertIn('DB_ENGINE=sqlite3', text)
        self.assertIn(f"UPLOAD_ROOT={scratch / 'uploads'}", text)
        self.assertEqual(oct((code / '.env').stat().st_mode & 0o777), '0o600')

    def test_a_dead_running_entry_reads_as_failed(self):
        rehearsal.write_state({'status': 'running', 'pid': 999999999, 'target': self.target.as_dict()})
        self.assertEqual(rehearsal.current()['status'], 'failed')
        self.assertFalse(rehearsal.is_running())


class ParseTests(TestCase):
    def test_parse_migrate_output(self):
        got = rehearsal.parse_migrate_output(MIGRATE_OUTPUT + '  Applying x.0001_a... FAKED\n')
        self.assertEqual([m['name'] for m in got], ['core.0151_upgrade_auto_rehearse',
                                                    'threat_exposure.0012_ti_foundation',
                                                    'threat_exposure.0013_catalog'])
        self.assertEqual(got[1]['seconds'], 95.4)

    def test_expected_minutes(self):
        self.assertEqual(rehearsal.expected_minutes(1), 1)
        self.assertEqual(rehearsal.expected_minutes(61), 2)
        self.assertEqual(rehearsal.expected_minutes(600), 10)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RehearsalViewTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='cs0r-rehearse-view-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        o = override_settings(UPGRADE_BACKUP_DIR=self.tmp / 'backups', UPDATE_PROGRESS_DIR=self.tmp / 'run')
        o.enable()
        self.addCleanup(o.disable)
        User = get_user_model()
        self.su = User.objects.create_user('reh_su', 'su@x.invalid', 'pw', is_superuser=True, is_staff=True)
        self.staff = User.objects.create_user('reh_staff', 'st@x.invalid', 'pw', is_staff=True)
        self.offered = {'kind': 'release', 'ref': 'v9.9.9', 'sha': SHA, 'version': '9.9.9'}

    def _info(self):
        return {'update_available': True, 'target': self.offered, 'current_version': '1',
                'latest_version': '9.9.9', 'channels': {}}

    def test_superuser_starts_a_background_rehearsal_and_it_is_audited(self):
        self.client.force_login(self.su)
        with mock.patch('core.updater.UpdateService.check_for_updates', return_value=self._info()), \
                mock.patch.object(rehearsal, 'start_background', return_value=4242) as start:
            r = self.client.post(reverse('core:upgrade_rehearse'),
                                 {'kind': 'release', 'ref': 'v9.9.9', 'sha': SHA})
        self.assertEqual(r.status_code, 302)
        target = start.call_args.args[0]
        self.assertEqual((target.kind, target.ref, target.sha), ('release', 'v9.9.9', SHA))
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(action='update_rehearsal', user=self.su).exists())

    def test_only_a_version_on_offer(self):
        self.client.force_login(self.su)
        with mock.patch('core.updater.UpdateService.check_for_updates', return_value=self._info()), \
                mock.patch.object(rehearsal, 'start_background') as start:
            self.client.post(reverse('core:upgrade_rehearse'), {'kind': 'release', 'ref': 'v9.9.9', 'sha': 'b' * 40})
            self.client.post(reverse('core:upgrade_rehearse'), {'kind': 'release', 'ref': 'nope', 'sha': SHA})
        start.assert_not_called()

    def test_same_permission_as_apply(self):
        self.client.force_login(self.staff)
        with mock.patch.object(rehearsal, 'start_background') as start:
            r = self.client.post(reverse('core:upgrade_rehearse'), {'kind': 'release', 'ref': 'v9.9.9', 'sha': SHA})
            r2 = self.client.post(reverse('core:upgrade_rehearsal_settings'), {'auto_rehearse': 'on'})
        self.assertNotEqual(r.status_code, 200)
        self.assertIn(r.status_code, (302, 403))
        self.assertIn(r2.status_code, (302, 403))
        start.assert_not_called()
        from core.models import SystemSetting
        self.assertFalse(SystemSetting.get_settings().upgrade_auto_rehearse)
        self.assertEqual(self.client.get(reverse('core:upgrade_rehearse')).status_code in (302, 403, 405), True)

    def test_auto_rehearse_setting_defaults_off_and_is_audited(self):
        from core.models import SystemSetting
        self.assertFalse(SystemSetting.get_settings().upgrade_auto_rehearse)
        self.client.force_login(self.su)
        self.client.post(reverse('core:upgrade_rehearsal_settings'), {'auto_rehearse': 'on'})
        self.assertTrue(SystemSetting.get_settings().upgrade_auto_rehearse)
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(object_repr='Upgrade rehearsal').exists())
        self.client.post(reverse('core:upgrade_rehearsal_settings'), {})
        self.assertFalse(SystemSetting.get_settings().upgrade_auto_rehearse)

    def test_updates_page_shows_the_expected_downtime(self):
        rehearsal.write_state({'status': 'ok', 'target': self.offered, 'finished_at': '2026-12-13T10:00:00+00:00',
                               'applied_count': 3, 'migrate_seconds': 130.0, 'expected_downtime_minutes': 3,
                               'slowest': [{'name': 'threat_exposure.0012_ti_foundation', 'seconds': 95.4}]})
        self.client.force_login(self.su)
        with mock.patch('core.updater.UpdateService.check_for_updates', return_value=self._info()):
            r = self.client.get(reverse('core:system_updates'))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('Expected downtime about 3 min', body)
        self.assertIn('against a copy of this database', body)
        self.assertIn('threat_exposure.0012_ti_foundation', body)

    def test_updates_page_never_shows_a_failed_rehearsal_as_success(self):
        rehearsal.write_state({'status': 'unavailable', 'target': self.offered,
                               'error': 'could not rehearse: only an SQLite database can be rehearsed'})
        self.client.force_login(self.su)
        with mock.patch('core.updater.UpdateService.check_for_updates', return_value=self._info()):
            body = self.client.get(reverse('core:system_updates')).content.decode()
        self.assertIn('Could not rehearse', body)
        self.assertNotIn('Expected downtime', body)


class AutoRehearseTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='cs0r-rehearse-auto-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        o = override_settings(UPDATE_PROGRESS_DIR=self.tmp / 'run')
        o.enable()
        self.addCleanup(o.disable)
        self.info = {'target': {'kind': 'release', 'ref': 'v9.9.9', 'sha': SHA, 'version': '9.9.9'}}

    def test_off_by_default(self):
        with mock.patch.object(rehearsal, 'start_background') as start:
            self.assertEqual(rehearsal.maybe_auto(self.info), 'off')
        start.assert_not_called()

    def test_on_starts_once_per_version(self):
        from core.models import SystemSetting
        SystemSetting.get_settings()
        SystemSetting.objects.filter(pk=1).update(upgrade_auto_rehearse=True)
        with mock.patch.object(rehearsal, 'start_background') as start:
            self.assertEqual(rehearsal.maybe_auto(self.info), 'started')
            self.assertEqual(start.call_args.kwargs['trigger'], 'automatic')
            rehearsal.write_state({'status': 'ok', 'target': self.info['target']})
            self.assertEqual(rehearsal.maybe_auto(self.info), 'already rehearsed')
            self.assertEqual(rehearsal.maybe_auto({'target': None}), 'nothing to rehearse')
        self.assertEqual(start.call_count, 1)

    def test_start_background_detaches_a_management_command(self):
        with mock.patch.object(rehearsal.subprocess, 'Popen', return_value=SimpleNamespace(pid=5555)) as popen:
            pid = rehearsal.start_background(Target('release', 'v9.9.9', SHA))
        self.assertEqual(pid, 5555)
        cmd = popen.call_args.args[0]
        self.assertIn('upgrade_rehearse', cmd)
        self.assertEqual(cmd[cmd.index('--sha') + 1], SHA)
        self.assertTrue(popen.call_args.kwargs['start_new_session'])
        self.assertEqual(rehearsal.read_state()['status'], 'running')
        self.assertEqual(json.loads(rehearsal.state_path().read_text())['pid'], 5555)
