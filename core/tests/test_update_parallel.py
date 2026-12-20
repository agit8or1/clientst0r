"""Faster updates (roadmap 51.157).

What runs side by side now, and the guarantees that did not change:

* the pre-upgrade backup archives the uploads while the database is copied
  (GNU tar when installed, a leaner tarfile loop otherwise), hashes its parts
  side by side, and verifies the files while the database restore test runs;
  the snapshot format is unchanged, so restore, verify, retention and older
  snapshots keep working;
* `manage.py post_update_steps` runs the optional post-update steps in one
  process, in order, each failure isolated;
* the update script runs the migration doctor alongside the backup re-check
  and collectstatic alongside the migration -- and a failure of either branch
  still fails the update (rolled back before the migration, reported with
  the backup after it), with the reload never reached;
* bytecode is pre-compiled through one process pool;
* the migration doctor no longer renders model states (same findings).

Every path is a temporary directory; the update script runs against a
throwaway git repository with a stand-in venv.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import threading
import time
from pathlib import Path
from unittest import mock

from django.conf import settings as django_settings
from django.core.management import call_command, get_commands
from django.test import SimpleTestCase, TestCase, override_settings

from core.management.commands import post_update_steps
from core.tests import test_upgrade_pipeline as tup
from core.upgrade import retention, snapshot

ROOT = Path(django_settings.BASE_DIR)
SCRIPT = ROOT / 'deploy' / 'update_instructions.sh'


def _tmp(test):
    tmp = Path(tempfile.mkdtemp(prefix='cs0r-parallel-test-'))
    test.addCleanup(shutil.rmtree, tmp, True)
    return tmp


class _SnapshotBase(tup._TmpMixin):
    """The disposable SQLite database / uploads / .env of SnapshotTests."""
    setUp = tup.SnapshotTests.setUp
    _make_db = tup.SnapshotTests._make_db
    _snap = tup.SnapshotTests._snap

    def _awkward_media(self):
        """Names and file types a real upload tree can hold."""
        m = self.media
        (m / 'docs' / 'deep' / 'er').mkdir(parents=True)
        (m / 'docs' / 'deep' / 'er' / 'report.pdf').write_bytes(os.urandom(70_000))
        (m / 'docs' / 'ünïcode näme.txt').write_bytes(b'unicode')
        (m / 'docs' / '-starts-with-dash').write_bytes(b'dash')
        (m / 'docs' / 'with\nnewline').write_bytes(b'newline')
        (m / 'docs' / (('long' * 40) + '.bin')).write_bytes(b'long name')
        (m / 'docs' / 'empty').write_bytes(b'')
        os.link(m / 'docs' / 'empty', m / 'docs' / 'hardlink-of-empty')
        os.link(m / 'attachments' / 'a.txt', m / 'attachments' / 'a-hardlink.txt')
        outside = self.tmp / 'outside'
        outside.mkdir()
        (outside / 'secret.txt').write_bytes(b'not an upload')
        os.symlink(outside / 'secret.txt', m / 'docs' / 'file-link')
        os.symlink(outside, m / 'dir-link')
        expected = {}
        for dirpath, _, files in os.walk(m):
            for f in files:
                p = Path(dirpath) / f
                if not p.is_symlink():
                    expected['media/' + p.relative_to(m).as_posix()] = p.read_bytes()
        return expected

    def _members(self, snap):
        with tarfile.open(snap / 'media.tar') as tar:
            out = {}
            for mem in tar.getmembers():
                self.assertTrue(mem.isfile(), f'{mem.name} is not a regular file member')
                out[mem.name] = tar.extractfile(mem).read()
            return out


def _python_tar():
    """Force the tarfile fallback for the duration of a test."""
    snapshot._GNU_TAR.clear()
    o = override_settings(UPGRADE_BACKUP_PYTHON_TAR=True)
    o.enable()
    return o


class MediaArchiveTests(_SnapshotBase, SimpleTestCase):
    def tearDown(self):
        snapshot._GNU_TAR.clear()

    def _round_trip(self, expect_archiver):
        expected = self._awkward_media()
        snap, report = self._snap()
        self.assertTrue(report['ok'], report)
        m = snapshot.load_manifest(snap)
        self.assertEqual(m['media']['archiver'], expect_archiver)
        self.assertTrue(m['media_parallel'])
        self.assertEqual(m['media']['files'], len(expected))
        self.assertEqual(m['media']['bytes'], sum(len(v) for v in expected.values()))
        self.assertEqual(self._members(snap), expected)   # symlinks never followed or stored
        # restore puts every upload back byte for byte
        shutil.rmtree(self.media)
        self.media.mkdir()
        (self.media / 'stray').write_bytes(b'x')
        with mock.patch('django.db.connections.close_all'):
            snapshot.restore(snap, code=False)
        got = {}
        for dirpath, _, files in os.walk(self.media):
            for f in files:
                p = Path(dirpath) / f
                got['media/' + p.relative_to(self.media).as_posix()] = p.read_bytes()
        self.assertEqual(got, expected)

    def test_gnu_tar_archive_round_trips(self):
        if not snapshot._gnu_tar():
            self.skipTest('GNU tar >= 1.29 not installed here (the Python path is tested below)')
        self._round_trip('gnu-tar')

    def test_python_archive_round_trips(self):
        o = _python_tar()
        self.addCleanup(o.disable)
        self._round_trip('python')

    def test_both_archivers_store_the_same_files(self):
        if not snapshot._gnu_tar():
            self.skipTest('GNU tar not installed here')
        self._awkward_media()
        gnu, _ = self._snap()
        o = _python_tar()
        self.addCleanup(o.disable)
        py, _ = self._snap()
        self.assertEqual(self._members(gnu), self._members(py))

    def test_gnu_tar_failure_falls_back_to_python(self):
        if not snapshot._gnu_tar():
            self.skipTest('GNU tar not installed here')
        lines = []

        class _Fail:
            returncode = 2

            def __init__(self, *a, **kw):
                pass

            def communicate(self, *a, **kw):
                return b'', b'tar: docs/x: file changed as we read it'

            def poll(self):
                return 2
        with mock.patch.object(snapshot.subprocess, 'Popen', _Fail):
            snap = snapshot.create(reason='test', out=lines.append)
        self.assertEqual(snapshot.load_manifest(snap)['media']['archiver'], 'python')
        self.assertTrue(any('archived with Python instead' in ln for ln in lines), lines)
        self.assertTrue(snapshot.verify(snap)['ok'])

    def test_vault_root_key_is_never_archived(self):
        key = self.media / 'vault-root.key'
        key.write_bytes(b'k' * 32)
        for forced in (False, True):
            o = _python_tar() if forced else None
            with mock.patch('vault.keystore.backup_excluded_paths', return_value=[str(key)]):
                snap = snapshot.create(reason='test')
            if o:
                o.disable()
            self.assertNotIn('media/vault-root.key', self._members(snap))
            self.assertTrue(snapshot.verify(snap)['ok'])


    def test_listing_excludes_exactly_what_is_excluded_path_excludes(self):
        """_media_entries resolves once per directory instead of per file."""
        from vault import keystore
        real_media = self.tmp / 'real-media'
        (real_media / 'keys').mkdir(parents=True)
        linked = self.tmp / 'media-link'
        os.symlink(real_media, linked)      # MEDIA_ROOT reached through a symlink
        key = real_media / 'keys' / 'vault-root.key'
        names = ['vault-root.key', 'vault-root.key.old', '.vault-root.key.tmp-123', 'vault-root.keyring',
                 'other.txt', 'vault-root.key-not']
        for n in names:
            (real_media / 'keys' / n).write_bytes(b'x')
        for key_path in (key, linked / 'keys' / 'vault-root.key'):
            with mock.patch.object(keystore, 'key_path', return_value=key_path):
                listed = {rel for _, rel, _ in snapshot._media_entries(linked)}
                expected = {f'keys/{n}' for n in names
                            if not keystore.is_excluded_path(linked / 'keys' / n)}
            self.assertEqual(listed, expected)
            self.assertEqual(listed, {'keys/vault-root.keyring', 'keys/other.txt', 'keys/vault-root.key-not'})


class ParallelBackupTests(_SnapshotBase, SimpleTestCase):
    def tearDown(self):
        snapshot._GNU_TAR.clear()

    def test_media_is_archived_while_the_database_is_copied(self):
        """The database copy waits for the media archive to have started: a
        sequential backup would time out here instead of finishing."""
        started = threading.Event()
        real_entries = snapshot._media_entries
        real_copy = snapshot.sqlite_copy.copy_database

        def entries(root):
            started.set()
            return real_entries(root)

        def copy(src, dst, **kw):
            self.assertTrue(started.wait(10), 'the media archive did not start before the database copy ended')
            return real_copy(src, dst, **kw)
        with mock.patch.object(snapshot, '_media_entries', entries), \
                mock.patch.object(snapshot.sqlite_copy, 'copy_database', copy):
            snap, report = self._snap()
        self.assertTrue(report['ok'], report)

    def test_a_failed_database_copy_stops_the_archive_and_leaves_nothing(self):
        o = _python_tar()
        self.addCleanup(o.disable)
        with mock.patch.object(snapshot.sqlite_copy, 'copy_database', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                snapshot.create(reason='test')
        self.assertEqual(list((self.tmp / 'backups').glob('snapshot-*')), [])
        self.assertFalse([t for t in threading.enumerate() if t.name == 'snapshot-media'])

    def test_a_failed_media_archive_fails_the_backup(self):
        o = _python_tar()
        self.addCleanup(o.disable)
        with mock.patch.object(snapshot._MediaArchive, '_python', side_effect=OSError('unreadable upload')):
            with self.assertRaisesMessage(OSError, 'unreadable upload'):
                snapshot.create(reason='test')
        self.assertEqual(list((self.tmp / 'backups').glob('snapshot-*')), [])

    def test_verify_reports_damaged_media_and_skips_the_database_result(self):
        snap = snapshot.create(reason='test')
        with open(snap / 'media.tar', 'r+b') as f:
            f.truncate(700)
        report = snapshot.verify(snap)
        self.assertFalse(report['ok'])
        names = [c['name'] for c in report['checks']]
        self.assertIn('media', [c['name'] for c in report['checks'] if not c['ok']])
        self.assertNotIn('database integrity', names)   # as before: only when the files pass
        self.assertEqual(names[:3], ['permissions', 'file media.tar', 'keys'])

    def test_verify_keeps_the_check_order(self):
        snap, report = self._snap()
        self.assertEqual([c['name'] for c in report['checks']],
                         ['permissions', 'checksums', 'keys', 'media', 'database integrity',
                          'row counts', 'migrations', 'vault'])

    def test_a_snapshot_written_by_an_older_release_still_verifies_and_restores(self):
        """Before 51.157: media.tar from tarfile.add() (pax), timings summed,
        no media_parallel / archiver keys."""
        snap = snapshot.create(reason='test')
        (snap / 'media.tar').unlink()
        with tarfile.open(snap / 'media.tar', 'w') as tar:
            for p in sorted(self.media.rglob('*')):
                if p.is_file():
                    tar.add(str(p), arcname='media/' + p.relative_to(self.media).as_posix(), recursive=False)
        os.chmod(snap / 'media.tar', 0o600)
        m = snapshot.load_manifest(snap)
        m.pop('media_parallel')
        m['media'].pop('archiver')
        m['files']['media.tar'] = {'sha256': snapshot._sha256(snap / 'media.tar'),
                                   'size': (snap / 'media.tar').stat().st_size}
        (snap / 'manifest.json').write_text(json.dumps(m))
        self.assertTrue(snapshot.verify(snap)['ok'])
        (self.media / 'attachments' / 'a.txt').write_bytes(b'changed')
        with mock.patch('django.db.connections.close_all'):
            snapshot.restore(snap, code=False)
        self.assertEqual((self.media / 'attachments' / 'a.txt').read_bytes(), b'hello attachment')

    def test_export_import_of_a_parallel_snapshot(self):
        snap, _ = self._snap()
        dest = self.tmp / 'off-host.cs0r'
        snapshot.export(snap, dest, 'correct horse battery')
        shutil.rmtree(snap)
        back = snapshot.import_export(dest, 'correct horse battery')
        self.assertTrue(snapshot.verify(back)['ok'])


class RestoreRecollectsStaticTests(SimpleTestCase):
    def setUp(self):
        self.base = _tmp(self)
        (self.base / 'manage.py').write_text('')
        o = override_settings(BASE_DIR=self.base)
        o.enable()
        self.addCleanup(o.disable)

    def test_collectstatic_runs_with_the_restored_code(self):
        lines = []
        with mock.patch.object(snapshot.subprocess, 'run',
                               return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
            self.assertTrue(snapshot._collect_static(lines.append))
        args = run.call_args.args[0]
        self.assertEqual(args[1:], [str(self.base / 'manage.py'), 'collectstatic', '--noinput'])
        self.assertIn('Static files of that revision collected.', lines)

    def test_a_collectstatic_failure_is_reported_not_fatal(self):
        lines = []
        with mock.patch.object(snapshot.subprocess, 'run',
                               return_value=subprocess.CompletedProcess([], 1, '', 'boom')):
            self.assertFalse(snapshot._collect_static(lines.append))
        self.assertTrue(lines[0].startswith('[WARN] collectstatic for the restored revision failed'))

    def test_restoring_the_code_recollects_static(self):
        manifest = {'git_sha': 'a' * 40, 'app_version': '3.17.900'}
        ok = subprocess.CompletedProcess([], 0, '', '')
        with mock.patch.object(snapshot, 'current_revision', return_value='b' * 40), \
                mock.patch.object(snapshot, '_git', return_value=ok), \
                mock.patch.object(snapshot.subprocess, 'run', return_value=ok), \
                mock.patch.object(snapshot, '_collect_static') as collect:
            self.assertTrue(snapshot._restore_code(manifest, None))
        collect.assert_called_once()


class EstimateOverlapTests(SimpleTestCase):
    def setUp(self):
        o = override_settings(UPGRADE_BACKUP_DIR=_tmp(self) / 'backups')
        o.enable()
        self.addCleanup(o.disable)

    def test_media_part_is_what_is_left_after_the_database(self):
        est = snapshot.estimate(100e6, 400e6)
        db_alone = max(1, round(100e6 / snapshot.DEFAULT_RATES['database']))
        media_alone = max(1, round(400e6 / snapshot.DEFAULT_RATES['media']))
        self.assertEqual(est['database'], db_alone)
        self.assertEqual(est['media'], media_alone - db_alone)
        self.assertEqual(est['total'], est['database'] + est['media'] + est['verify'])

    def test_media_part_is_never_below_a_second(self):
        est = snapshot.estimate(400e6, 1e6)
        self.assertEqual(est['media'], 1)


class RetentionWithParallelSnapshotsTests(_SnapshotBase, TestCase):
    def test_inventory_and_prune_handle_new_snapshots(self):
        first, _ = self._snap()
        old = time.time() - 3 * 3600
        for p in [*first.iterdir(), first]:
            os.utime(p, (old, old))
        second, _ = self._snap()
        rows = {r['path']: r for r in retention.inventory(quick=False)}
        self.assertTrue(rows[str(first)]['verified'])
        self.assertTrue(rows[str(second)]['verified'])
        removed = retention.prune(keep=1, trigger='test')
        self.assertEqual(len(removed), 1)
        self.assertEqual(len(list((self.tmp / 'backups').glob('snapshot-*'))), 1)


# ---------------------------------------------------------------------------
# manage.py post_update_steps
# ---------------------------------------------------------------------------

class PostUpdateStepsTests(SimpleTestCase):
    def _run(self, behaviour, *args):
        calls = []

        def fake(name, *a, **kw):
            calls.append((name, a))
            b = behaviour.get(name)
            if isinstance(b, BaseException):
                raise b
            kw['stdout'].write(f'{name} output\n')
        out = io.StringIO()
        with mock.patch.object(post_update_steps, 'call_command', side_effect=fake), \
                mock.patch('django.db.connections.close_all') as close_all:
            call_command('post_update_steps', *args, stdout=out)
        return calls, out.getvalue(), close_all

    def test_every_step_runs_in_order_in_one_process(self):
        calls, out, _ = self._run({})
        db = [c for c in calls if c[0] != 'update_geoip_db']
        self.assertEqual(db, [(n, a) for n, a, _, _ in post_update_steps.DB_STEPS])
        self.assertIn(('update_geoip_db', ('--max-age-days', '25')), calls)
        for _, _, ok_line, _ in post_update_steps.DB_STEPS:
            self.assertIn(ok_line, out)
        self.assertRegex(out, r'\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] Diagram previews generated')
        self.assertIn('update_geoip_db output', out)
        self.assertNotIn('[WARN]', out)

    def test_a_failing_step_warns_and_the_next_one_still_runs(self):
        calls, out, close_all = self._run({
            'generate_diagram_previews': RuntimeError('PIL missing'),
            'psa_seed_defaults': SystemExit(1),
            'psa_seed_sample_workflows': SystemExit(0)})
        self.assertIn('[WARN] Diagram preview generation failed (non-critical)', out)
        self.assertIn('[WARN] PSA seed_defaults failed (non-critical)', out)
        self.assertIn('PSA sample workflows installed', out)   # exit 0 is success
        self.assertIn('Default dashboard seeded', out)        # the last step still ran
        self.assertEqual([c[0] for c in calls if c[0] != 'update_geoip_db'],
                         [n for n, _, _, _ in post_update_steps.DB_STEPS])
        self.assertEqual(close_all.call_count, 2)   # a fresh connection after each failure

    def test_geoip_failure_is_a_warning(self):
        from django.core.management.base import CommandError
        _, out, _ = self._run({'update_geoip_db': CommandError('GeoIP database download failed: timeout')})
        self.assertIn('[WARN] GeoIP database update failed (non-critical): '
                      'GeoIP database download failed: timeout', out)

    def test_log_marker_leaves_the_timestamp_to_the_script(self):
        _, out, _ = self._run({}, '--log-marker', '@@step@@', '--skip-geoip')
        self.assertIn('@@step@@ Diagram previews generated\n', out)
        self.assertNotRegex(out, r'\[\d{4}-\d\d-\d\d')

    def test_sandbox_skips_geoip(self):
        calls, out, _ = self._run({}, '--skip-geoip')
        self.assertNotIn('update_geoip_db', [c[0] for c in calls])

    def test_every_step_is_a_real_command(self):
        commands = get_commands()
        for name, _, _, _ in post_update_steps.DB_STEPS + (('update_geoip_db', (), '', ''),):
            self.assertIn(name, commands)


# ---------------------------------------------------------------------------
# bytecode pre-compile through one pool
# ---------------------------------------------------------------------------

class PrecompileTests(SimpleTestCase):
    def test_compiles_every_package_and_reports_syntax_errors(self):
        tmp = _tmp(self)
        for pkg in ('a', 'b'):
            (tmp / pkg / 'sub').mkdir(parents=True)
            (tmp / pkg / '__init__.py').write_text('X = 1\n')
            (tmp / pkg / 'sub' / 'm.py').write_text('Y = 2\n')
        tool = ROOT / 'scripts' / 'precompile_bytecode.py'
        r = subprocess.run([sys.executable, str(tool), str(tmp / 'a'), str(tmp / 'b')],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(list(tmp.rglob('*.pyc'))), 4)
        (tmp / 'b' / 'bad.py').write_text('def (:\n')
        r = subprocess.run([sys.executable, str(tool), str(tmp / 'b')], capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(r.returncode, 1)

    def test_update_script_uses_it(self):
        s = SCRIPT.read_text()
        self.assertIn('scripts/precompile_bytecode.py', s)
        self.assertNotIn('compileall -q -j 0 $PKG_DIRS', s)


# ---------------------------------------------------------------------------
# the update script, end to end, with a stand-in venv
# ---------------------------------------------------------------------------

FAKE_PYTHON = textwrap.dedent('''\
    #!/bin/bash
    # Stand-in venv python for the update script tests.
    LOG="$FAKE_DIR/calls.log"
    if [ "$1" = "-I" ] || [ "$1" = "-" ]; then exec python3 "$@"; fi
    if [ "$1" = "-c" ]; then exit 0; fi
    echo "$*" >> "$LOG"
    case "$*" in
      *"manage.py migrate --noinput"*)
        touch "$FAKE_DIR/migrate.started"
        if [ -n "${FAKE_REQUIRE_OVERLAP:-}" ]; then
          for i in $(seq 100); do [ -e "$FAKE_DIR/static.started" ] && break; sleep 0.05; done
          [ -e "$FAKE_DIR/static.started" ] || { echo "collectstatic did not overlap"; exit 9; }
        fi
        echo "Applying x.0001... OK"; exit "${FAKE_MIGRATE_RC:-0}";;
      *"manage.py collectstatic"*)
        touch "$FAKE_DIR/static.started"
        if [ -n "${FAKE_REQUIRE_OVERLAP:-}" ]; then
          for i in $(seq 100); do [ -e "$FAKE_DIR/migrate.started" ] && break; sleep 0.05; done
        fi
        sleep "${FAKE_STATIC_SLEEP:-0}"
        mkdir -p "$(dirname "$1")/static_collected"
        echo new > "$(dirname "$1")/static_collected/staticfiles.json"
        echo "3 static files copied"; touch "$FAKE_DIR/static.done"; exit "${FAKE_STATIC_RC:-0}";;
      *"manage.py migration_doctor --check"*)
        touch "$FAKE_DIR/doctor.started"; echo "doctor says ${FAKE_DOCTOR_RC:-0}"; exit "${FAKE_DOCTOR_RC:-0}";;
      *"manage.py upgrade_backup --check-verified"*)
        if [ -n "${FAKE_REQUIRE_OVERLAP:-}" ]; then
          for i in $(seq 100); do [ -e "$FAKE_DIR/doctor.started" ] && break; sleep 0.05; done
        fi
        sleep "${FAKE_VERIFY_SLEEP:-0}"
        echo "backup verified? ${FAKE_VERIFY_RC:-0}"; touch "$FAKE_DIR/verify.done"; exit "${FAKE_VERIFY_RC:-0}";;
      *"manage.py post_update_steps"*)
        echo "post steps ran: ${*: -1}"; echo "@@step@@ Diagram previews generated"; exit 0;;
      *) exit 0;;
    esac
''')


class UpdateScriptParallelTests(SimpleTestCase):
    """deploy/update_instructions.sh in sandbox mode against a throwaway git
    repository (two commits: the installed one and the target)."""

    def setUp(self):
        self.tmp = _tmp(self)
        self.base = self.tmp / 'app'
        self.fake = self.tmp / 'fake'
        self.fake.mkdir()
        b = self.base
        (b / 'config').mkdir(parents=True)
        (b / 'scripts').mkdir()
        (b / 'pkg').mkdir()
        (b / 'pkg' / '__init__.py').write_text('')
        (b / 'requirements.txt').write_text('')
        (b / 'requirements-lock.txt').write_text('')
        (b / 'manage.py').write_text('')
        (b / 'scripts' / 'precompile_bytecode.py').write_text('')
        (b / '.gitignore').write_text('venv/\n')
        (b / 'config' / 'version.py').write_text("VERSION = '3.17.1'\n")
        venv = b / 'venv' / 'bin'
        venv.mkdir(parents=True)
        (venv / 'python').write_text(FAKE_PYTHON)
        (venv / 'pip').write_text('#!/bin/bash\nexit 0\n')
        for p in venv.iterdir():
            p.chmod(0o755)
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x.invalid',
               'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@x.invalid',
               'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'}
        self.git_env = env

        def git(*a):
            return subprocess.run(['git', *a], cwd=b, check=True, capture_output=True, text=True,
                                  env=env).stdout.strip()
        git('init', '-q')
        git('add', '-A')
        git('commit', '-q', '-m', 'installed')
        self.prev = git('rev-parse', 'HEAD')
        (b / 'config' / 'version.py').write_text("VERSION = '3.17.2'\n")
        git('commit', '-q', '-am', 'target')
        self.target = git('rev-parse', 'HEAD')
        git('reset', '-q', '--hard', self.prev)
        self.journal = self.tmp / 'journal.json'
        self.journal.write_text(json.dumps({'status': 'running', 'stage': 'backup_verified'}))
        self.backup = self.tmp / 'snapshot-x'
        self.backup.mkdir()

    def run_script(self, **fake):
        env = {**self.git_env, 'CLIENTST0R_BASE_DIR': str(self.base), 'CLIENTST0R_SERVICE_NAME': '',
               'CLIENTST0R_TARGET_SHA': self.target, 'CLIENTST0R_TARGET_REF': 'main',
               'CLIENTST0R_PREV_SHA': self.prev, 'CLIENTST0R_VERIFIED_BACKUP': str(self.backup),
               'CLIENTST0R_JOURNAL': str(self.journal), 'CLIENTST0R_UPDATE_SANDBOX': '1',
               'CLIENTST0R_PROGRESS_FILE': str(self.tmp / 'progress.json'),
               'FAKE_DIR': str(self.fake), 'TMPDIR': str(self.tmp)}
        env.update({f'FAKE_{k.upper()}': str(v) for k, v in fake.items()})
        r = subprocess.run(['/bin/bash', str(SCRIPT)], cwd=str(self.base), env=env, capture_output=True,
                           text=True, timeout=300)
        self.out = r.stdout + r.stderr
        self.calls = (self.fake / 'calls.log').read_text() if (self.fake / 'calls.log').exists() else ''
        return r.returncode

    def journal_data(self):
        return json.loads(self.journal.read_text())

    def head(self):
        return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=self.base, capture_output=True, text=True,
                              env=self.git_env).stdout.strip()

    def assert_in_order(self, *markers):
        pos = [self.out.index(m) for m in markers]
        self.assertEqual(pos, sorted(pos), self.out)

    def test_success_overlaps_and_keeps_the_order(self):
        rc = self.run_script(require_overlap=1)
        self.assertEqual(rc, 0, self.out)
        # the migration and collectstatic each waited for the other to start,
        # the backup re-check waited for the doctor to start: they overlapped
        self.assertNotIn('did not overlap', self.out)
        self.assert_in_order('Step 1/5: Code updated', 'backup verified? 0',
                             'Step 3/5: Running database migrations',
                             'Applying x.0001... OK', 'Step 3/5: Migrations completed',
                             'Step 4/5: Collecting static files', '3 static files copied',
                             'Step 4/5: Static files collected', 'post steps ran: --skip-geoip',
                             'Step 5/5: Scheduling service restart', 'Update complete!')
        self.assertEqual(self.journal_data()['status'], 'complete')
        self.assertEqual(self.calls.count('manage.py post_update_steps'), 1)
        self.assertRegex(self.out, r'\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] Diagram previews generated')
        self.assertNotIn('@@step@@', self.out)
        for one_by_one in ('generate_diagram_previews', 'psa_seed_defaults', 'seed_default_dashboard',
                           'update_geoip_db'):
            self.assertNotIn(one_by_one, self.calls)
        self.assertIn('precompile_bytecode.py', self.calls)
        self.assertEqual(list(self.tmp.glob('clientst0r-update.*')), [], 'scratch directory left behind')

    def test_migration_failure_fails_the_update_after_collectstatic_finished(self):
        manifest = self.base / 'static_collected' / 'staticfiles.json'
        manifest.parent.mkdir()
        manifest.write_text('old\n')
        rc = self.run_script(migrate_rc=1, static_sleep=1)
        self.assertEqual(rc, 3, self.out)
        self.assertTrue((self.fake / 'static.done').exists(), 'collectstatic was left running')
        # the service still runs the previous code: its manifest is put back
        self.assertEqual(manifest.read_text(), 'old\n')
        self.assertIn('static files manifest was put back', self.out)
        self.assertIn('ERROR: Database migration failed', self.out)
        self.assertIn(f'upgrade_restore {self.backup}', self.out)
        self.assertNotIn('Step 4/5', self.out)      # the maintenance page stays until here
        self.assertNotIn('Step 5/5', self.out)      # never reloaded
        self.assertNotIn('post_update_steps', self.calls)
        j = self.journal_data()
        self.assertEqual((j['status'], j['error']), ('failed', 'database migration failed'))

    def test_collectstatic_failure_fails_the_update(self):
        rc = self.run_script(static_rc=1)
        self.assertEqual(rc, 1, self.out)
        self.assert_in_order('Step 3/5: Migrations completed', 'Step 4/5: Collecting static files',
                             'ERROR: collectstatic failed')
        self.assertNotIn('Step 4/5: Static files collected', self.out)
        self.assertNotIn('Step 5/5', self.out)
        self.assertNotIn('post_update_steps', self.calls)
        j = self.journal_data()
        self.assertEqual((j['status'], j['error']), ('failed', 'collectstatic failed'))

    def test_unverified_backup_rolls_the_code_back_before_migrating(self):
        rc = self.run_script(verify_rc=1, verify_sleep=1)
        self.assertEqual(rc, 1, self.out)
        self.assertIn('is not verified; refusing to migrate', self.out)
        self.assertNotIn('manage.py migrate', self.calls)
        self.assertNotIn('collectstatic', self.calls)
        self.assertEqual(self.head(), self.prev)
        self.assertEqual(self.journal_data()['status'], 'rolled_back')

    def test_damaged_schema_stops_before_migrating_and_waits_for_the_backup_check(self):
        rc = self.run_script(doctor_rc=1, verify_sleep=1)
        self.assertEqual(rc, 3, self.out)
        self.assertTrue((self.fake / 'verify.done').exists(), 'the backup check was left running')
        self.assertIn('already contains part of a migration', self.out)
        self.assertNotIn('manage.py migrate', self.calls)
        self.assertNotIn('collectstatic', self.calls)
        self.assertEqual(self.journal_data()['status'], 'failed')

    def test_apply_turns_a_failed_branch_into_a_failed_upgrade(self):
        """What core.upgrade.apply reports for each exit: the journal decides."""
        from core.upgrade import apply as upgrade_apply
        self.assertIn('Step 4/5:', upgrade_apply.MAINTENANCE_OFF)
        self.assertIn('Step 3/5: Running database', upgrade_apply.MAINTENANCE_ON)
        # The "Step 4/5" start marker still matches the new wording.
        line = '[x] Step 4/5: Collecting static files (started alongside the migrations)...'
        self.assertTrue(any(m in line and step == 'Collect Static Files'
                            for m, _, step in upgrade_apply.STEP_TRIGGERS))


class DoctorWithoutRenderingTests(TestCase):
    def test_diagnose_never_renders_the_model_states(self):
        from core.upgrade import doctor
        from django.db.migrations.state import ProjectState
        from django.db.migrations.recorder import MigrationRecorder
        MigrationRecorder.Migration.objects.filter(
            app='core', name='0082_systemsetting_update_channel').delete()
        with mock.patch.object(ProjectState, 'apps', new_callable=mock.PropertyMock,
                               side_effect=AssertionError('state.apps rendered')):
            findings = {f.label: f for f in doctor.diagnose()}
        self.assertEqual(findings['core.0082_systemsetting_update_channel'].state, 'applied_unrecorded')

    def test_table_names_match_the_rendered_models(self):
        from core.upgrade import doctor
        from django.db import connection
        from core.testing_migrations import OriginalsLoader
        # A migration a squashed one replaces (51.158): the original history has it.
        state = OriginalsLoader(connection).project_state(('core', '0082_systemsetting_update_channel'))
        for model in ('systemsetting',):
            rendered = state.apps.get_model('core', model)._meta.db_table
            self.assertEqual(doctor._table_of(state, 'core', model), rendered)
