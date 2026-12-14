"""Maintenance page while an upgrade migrates the database (51.154).

core/maintenance.py serves a 503 page (HTML) or JSON 503 while the flag file
exists, never touching the database; /health/ and static files stay
available; a stale flag is ignored. core/upgrade/apply.py sets the flag right
before `migrate` and clears it afterwards, also when the update fails.
"""
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings

from core import maintenance
from core.maintenance import MaintenanceModeMiddleware


class _FlagMixin:
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix='cs0r-maint-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        o = override_settings(MAINTENANCE_FLAG_FILE=str(self.tmp / 'run' / 'maintenance.json'))
        o.enable()
        self.addCleanup(o.disable)
        maintenance._cache.reset()
        self.addCleanup(maintenance._cache.reset)


def _ok(request):
    return HttpResponse('app', status=200)


class MiddlewareTests(_FlagMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.rf = RequestFactory()
        self.mw = MaintenanceModeMiddleware(_ok)

    def test_no_flag_passes_through(self):
        r = self.mw(self.rf.get('/dashboard/'))
        self.assertEqual((r.status_code, r.content), (200, b'app'))

    def test_html_page_with_retry_after_and_no_database(self):
        maintenance.set_flag(target_version='9.9.9', target_ref='v9.9.9')
        with self.assertNumQueries(0):
            r = self.mw(self.rf.get('/dashboard/', HTTP_ACCEPT='text/html'))
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r['Retry-After'], '60')
        self.assertTrue(r['Content-Type'].startswith('text/html'))
        body = r.content.decode()
        self.assertIn('Clientst0r is updating', body)
        self.assertIn('http-equiv="refresh" content="15"', body)
        self.assertIn('9.9.9', body)
        self.assertNotIn('<script', body)

    def test_api_and_json_requests_get_json(self):
        maintenance.set_flag()
        for req in (self.rf.get('/api/tickets/'),
                    self.rf.get('/core/api/update-progress/'),
                    self.rf.get('/x/', HTTP_ACCEPT='application/json'),
                    self.rf.post('/x/', data='{}', content_type='application/json'),
                    self.rf.get('/x/', HTTP_X_REQUESTED_WITH='XMLHttpRequest')):
            with self.assertNumQueries(0):
                r = self.mw(req)
            self.assertEqual(r.status_code, 503, req.path)
            self.assertEqual(json.loads(r.content)['code'], 'maintenance')
            self.assertIn('detail', json.loads(r.content))
            self.assertEqual(r['Retry-After'], '60')

    def test_health_stays_200_and_says_maintenance(self):
        maintenance.set_flag()
        with self.assertNumQueries(0):
            r = self.mw(self.rf.get('/health/'))
        self.assertEqual(r.status_code, 200)
        data = json.loads(r.content)
        self.assertTrue(data['ok'])
        self.assertTrue(data['maintenance'])

    def test_static_files_are_exempt(self):
        maintenance.set_flag()
        r = self.mw(self.rf.get('/static/css/errors.css'))
        self.assertEqual(r.status_code, 200)

    def test_stale_flag_is_ignored_and_logged(self):
        maintenance.set_flag()
        path = maintenance.flag_path()
        data = json.loads(path.read_text())
        data['since'] = time.time() - maintenance.MAINTENANCE_MAX_AGE - 60
        path.write_text(json.dumps(data))
        maintenance._cache.reset()
        with self.assertLogs('core', level='WARNING') as logs:
            r = self.mw(self.rf.get('/dashboard/'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('stale maintenance flag', '\n'.join(logs.output))

    def test_flag_of_processes_that_are_gone_is_ignored(self):
        maintenance.set_flag(pids=[999999999])
        r = self.mw(self.rf.get('/dashboard/'))
        self.assertEqual(r.status_code, 200)

    def test_unreadable_flag_falls_back_to_the_file_age(self):
        path = maintenance.flag_path()
        path.parent.mkdir(parents=True)
        path.write_text('not json')
        maintenance._cache.reset()
        self.assertEqual(self.mw(self.rf.get('/dashboard/')).status_code, 503)
        old = time.time() - maintenance.MAINTENANCE_MAX_AGE - 60
        os.utime(path, (old, old))
        maintenance._cache.reset()
        self.assertEqual(self.mw(self.rf.get('/dashboard/')).status_code, 200)

    def test_flag_is_checked_at_most_once_a_second(self):
        self.mw(self.rf.get('/a/'))
        maintenance.set_flag()            # resets this process's cache itself
        maintenance._cache.checked = time.monotonic()
        maintenance._cache.value = None    # as another process would see it for up to 1 s
        with mock.patch('core.maintenance.os.stat') as stat:
            self.assertEqual(self.mw(self.rf.get('/a/')).status_code, 200)
            stat.assert_not_called()
        maintenance._cache.checked -= 2
        self.assertEqual(self.mw(self.rf.get('/a/')).status_code, 503)

    def test_flag_file_is_private(self):
        path = maintenance.set_flag()
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), '0o600')
        self.assertEqual(oct(os.stat(path.parent).st_mode & 0o777), '0o700')
        self.assertTrue(maintenance.clear_flag())
        self.assertFalse(path.exists())
        self.assertFalse(maintenance.clear_flag())

    @override_settings(SECURE_SSL_REDIRECT=False)
    def test_whole_stack_answers_without_the_database(self):
        """Through every middleware in settings: the 503 comes before sessions,
        authentication and the firewall look at the database."""
        maintenance.set_flag()
        with self.assertNumQueries(0):
            r = self.client.get('/accounts/login/')
        self.assertEqual(r.status_code, 503)
        self.assertIn('Clientst0r is updating', r.content.decode())
        with self.assertNumQueries(0):
            r = self.client.get('/health/')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['maintenance'])

    def test_middleware_is_installed_early(self):
        from django.conf import settings
        mw = list(settings.MIDDLEWARE)
        i = mw.index('core.maintenance.MaintenanceModeMiddleware')
        self.assertLess(i, mw.index('django.contrib.sessions.middleware.SessionMiddleware'))
        self.assertLess(i, mw.index('django.contrib.auth.middleware.AuthenticationMiddleware'))
        self.assertGreater(i, mw.index('whitenoise.middleware.WhiteNoiseMiddleware'))


class ApplySetsTheFlagTests(_FlagMixin, TestCase):
    """core.upgrade.apply: the flag is up exactly while the update script
    migrates (stand-in script; the migrate call itself is a stub)."""

    def setUp(self):
        super().setUp()
        from core.upgrade import apply as upgrade_apply, preflight
        from core.upgrade.revision import Target
        self.apply = upgrade_apply
        o = override_settings(UPGRADE_BACKUP_DIR=self.tmp / 'backups',
                              UPDATE_PROGRESS_DIR=self.tmp / 'progress')
        o.enable()
        self.addCleanup(o.disable)
        snap = self.tmp / 'backups' / 'snap'
        patches = [
            mock.patch.object(upgrade_apply, 'is_git_install', return_value=True),
            mock.patch.object(upgrade_apply, 'head_sha', return_value='1' * 40),
            mock.patch.object(upgrade_apply, 'check_remote_unchanged'),
            mock.patch.object(upgrade_apply, 'fetch'),
            mock.patch.object(upgrade_apply, 'verify_release_tag', return_value='ok'),
            mock.patch.object(upgrade_apply, 'version_at', return_value='99.0.0'),
            mock.patch.object(upgrade_apply.preflight, 'run',
                              return_value=[preflight.Check('disk space', 'ok', 'plenty')]),
            mock.patch.object(upgrade_apply.snapshot, 'create', return_value=snap),
            mock.patch.object(upgrade_apply.snapshot, 'verify',
                              return_value={'ok': True, 'level': 'restore-test', 'checks': []}),
            mock.patch.object(upgrade_apply, '_audit'),
            mock.patch.object(upgrade_apply, '_groom'),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.target = Target('release', 'v99.0.0', '2' * 40)
        self.seen = self.tmp / 'seen.txt'

    def _script(self, body):
        path = self.tmp / f'update-{time.monotonic_ns()}.sh'
        path.write_text('#!/bin/bash\n' + body)
        os.chmod(path, 0o700)
        return mock.patch.object(self.apply, 'extract_to_private_file', return_value=path)

    # A stand-in for `manage.py migrate`: records whether the flag file
    # existed while it ran.
    def _migrate(self):
        flag = maintenance.flag_path()
        return f'if [ -f "{flag}" ]; then echo up >> "{self.seen}"; else echo down >> "{self.seen}"; fi\n'

    def test_flag_is_up_during_migrate_only(self):
        body = (f'{self._migrate()}'
                'echo "Step 3/5: Running database migrations..."\n'
                f'{self._migrate()}'
                'echo "Step 3/5: Migrations completed"\n'
                f'{self._migrate()}'
                'echo "Step 4/5: Collecting static files..."\n'
                'echo "Update complete!"\n')
        # Each line is read as the script prints it; give the reader a moment
        # before the stand-in checks the flag.
        body = body.replace('\nif [', '\nsleep 0.3; if [')
        with self._script(body):
            r = self.apply.run(self.target)
        self.assertTrue(r['success'], r)
        self.assertEqual(self.seen.read_text().split(), ['down', 'up', 'down'])
        self.assertFalse(maintenance.flag_path().exists())

    def test_flag_records_the_target_and_is_cleared_when_migrate_fails(self):
        body = ('echo "Step 3/5: Running database migrations..."\n'
                f'sleep 0.3; cp "{maintenance.flag_path()}" "{self.tmp}/copy.json"\n'
                'echo "django.db.utils.OperationalError: boom"\n'
                'exit 3\n')
        with self._script(body):
            r = self.apply.run(self.target)
        self.assertFalse(r['success'])
        data = json.loads((self.tmp / 'copy.json').read_text())
        self.assertEqual((data['target_version'], data['target_ref']), ('99.0.0', 'v99.0.0'))
        self.assertIn(os.getpid(), data['pids'])
        self.assertFalse(maintenance.flag_path().exists())

    def test_flag_is_cleared_when_the_pipeline_raises(self):
        body = 'echo "Step 3/5: Running database migrations..."\nsleep 0.3\necho "Update complete!"\n'
        real = self.apply._Reporter.__call__

        def explode(reporter, line, level='info'):
            real(reporter, line, level)
            if 'Running database' in line:
                raise RuntimeError('reader crashed')
        with self._script(body), mock.patch.object(self.apply._Reporter, '__call__', explode):
            r = self.apply.run(self.target)
        self.assertFalse(r['success'])
        self.assertIn('reader crashed', r['error'])
        self.assertFalse(maintenance.flag_path().exists())

    def test_marker_lines(self):
        self.apply._maintenance_marker('[t] Step 3/5: Running database migrations...', self.target, '99.0.0', 1)
        self.assertTrue(maintenance.flag_path().exists())
        self.apply._maintenance_marker('[t] ERROR: Database migration failed. The code is', self.target, '', 1)
        self.assertFalse(maintenance.flag_path().exists())
        self.apply._maintenance_marker('[t] Step 3/5: Running database migrations...', self.target, '', 1)
        self.apply._maintenance_marker('[t] Step 4/5: Collecting static files...', self.target, '', 1)
        self.assertFalse(maintenance.flag_path().exists())
