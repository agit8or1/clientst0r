"""Hash-locked application dependencies (roadmap 117.55).

* scripts/check_requirements_lock.py refuses a missing lock, an entry that is not
  pinned or has no hash, a duplicate, and a lock that no longer satisfies
  requirements.txt; the repository's own lock passes;
* every install path (install.sh, update.sh, deploy/update_instructions.sh, the
  Dockerfile, CI) installs only from requirements-lock.txt with --require-hashes;
* a rehearsal of deploy/update_instructions.sh in a throwaway repository (sandbox
  mode, fake pip): a missing lock and a failed (hash) install both stop the
  update and put the previous revision back; a good lock is installed with
  --require-hashes.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
H1 = '--hash=sha256:' + 'a' * 64
H2 = '--hash=sha256:' + 'b' * 64


def _load():
    spec = importlib.util.spec_from_file_location('check_requirements_lock',
                                                  ROOT / 'scripts' / 'check_requirements_lock.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LockCheckTests(SimpleTestCase):
    def setUp(self):
        self.mod = _load()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.req = self.tmp / 'requirements.txt'
        self.req.write_text('Django>=6.0.11,<6.1  # comment\nrequests==2.33.*\n'
                            'pywin32>=1; sys_platform == "win32"\n')

    def check(self, lock_text):
        lock = self.tmp / 'lock.txt'
        lock.write_text(lock_text)
        return self.mod.check(lock, self.req)

    def test_good_lock_passes(self):
        self.assertEqual(self.check(
            f'# header\ndjango==6.0.11 \\\n    {H1} \\\n    {H2}\n    # via -r requirements.txt\n'
            f'requests==2.33.1 \\\n    {H1}\n'), [])

    def test_missing_lock_is_refused(self):
        problems = self.mod.check(self.tmp / 'nope.txt', self.req)
        self.assertEqual(len(problems), 1)
        self.assertIn('missing', problems[0])

    def test_entry_without_hash_or_exact_pin_is_refused(self):
        problems = self.check(f'django==6.0.11\nrequests>=2.33 \\\n    {H1}\n')
        self.assertTrue(any('django: no sha256 hash' in p for p in problems), problems)
        self.assertTrue(any('requests: not pinned' in p for p in problems), problems)

    def test_options_and_duplicates_are_refused(self):
        problems = self.check(f'--index-url https://example.invalid/simple\n'
                              f'django==6.0.11 \\\n    {H1}\ndjango==6.0.11 \\\n    {H1}\n'
                              f'requests==2.33.1 \\\n    {H1}\n')
        self.assertTrue(any('option lines' in p for p in problems), problems)
        self.assertTrue(any('listed twice' in p for p in problems), problems)

    def test_stale_lock_is_refused(self):
        problems = self.check(f'django==6.0.10 \\\n    {H1}\n')
        self.assertTrue(any('Django: the lock pins 6.0.10' in p for p in problems), problems)
        self.assertTrue(any('requests is in requirements.txt but not in the lock' in p for p in problems),
                        problems)

    def test_empty_lock_is_refused(self):
        self.assertTrue(self.check('# only comments\n'))

    def test_exit_codes(self):
        lock = self.tmp / 'lock.txt'
        lock.write_text(f'django==6.0.11 \\\n    {H1}\nrequests==2.33.1 \\\n    {H1}\n')
        self.assertEqual(self.mod.main(['--lock', str(lock), '--requirements', str(self.req)]), 0)
        self.assertEqual(self.mod.main(['--lock', str(self.tmp / 'x'), '--requirements', str(self.req)]), 1)

    def test_repository_lock_is_complete_and_current(self):
        self.assertEqual(self.mod.check(ROOT / 'requirements-lock.txt', ROOT / 'requirements.txt'), [])


class InstallPathsUseTheLockTests(SimpleTestCase):
    def read(self, rel):
        return (ROOT / rel).read_text()

    def test_shell_installers(self):
        for rel, needle in (('install.sh', 'pip install --require-hashes -r requirements-lock.txt'),
                            ('update.sh', 'pip install --require-hashes -r requirements-lock.txt'),
                            ('deploy/update_instructions.sh', 'install -q --require-hashes -r "$LOCK_FILE"')):
            text = self.read(rel)
            with self.subTest(rel=rel):
                self.assertIn(needle, text)
                self.assertIn('check_requirements_lock.py', text)
                self.assertNotIn('pip install -r requirements.txt', text)
                self.assertNotIn('install -q -r "$BASE_DIR/requirements.txt"; then', text)
                self.assertNotIn('--upgrade pip', text)

    def test_dockerfile(self):
        text = self.read('Dockerfile')
        self.assertIn('pip install --require-hashes -r /tmp/deps/requirements-lock.txt', text)
        self.assertIn('check_requirements_lock.py', text)
        self.assertNotIn('pip install -r /tmp/requirements.txt', text)

    def test_ci(self):
        for rel in ('.github/workflows/authz-inventory.yml', '.github/workflows/cross-peer-e2e.yml'):
            text = self.read(rel)
            with self.subTest(rel=rel):
                self.assertIn('--require-hashes -r requirements-lock.txt', text)
                self.assertNotIn('pip install --quiet -r requirements.txt', text)
        self.assertIn('python scripts/check_requirements_lock.py', self.read('.github/workflows/security.yml'))
        self.assertIn("'requirements-lock.txt'", self.read('.github/workflows/docker-image.yml'))


class UpdateScriptRehearsalTests(SimpleTestCase):
    """deploy/update_instructions.sh run for real against a throwaway git repository
    (CLIENTST0R_UPDATE_SANDBOX=1, a fake pip, the test interpreter as the venv python)."""

    def setUp(self):
        if not shutil.which('git') or not shutil.which('bash'):
            self.skipTest('needs git and bash')
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = self.tmp / 'app'
        (self.base / 'scripts').mkdir(parents=True)
        (self.base / 'config').mkdir()
        venv = self.base / 'venv' / 'bin'
        venv.mkdir(parents=True)
        self.pip_log = self.tmp / 'pip.log'
        (venv / 'python').write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        (venv / 'pip').write_text(
            '#!/bin/sh\n'
            f'echo "$*" >> "{self.pip_log}"\n'
            'case "$*" in *requirements-lock.txt*) '
            '  if [ -f "$FAKE_PIP_FAIL" ]; then '
            '    echo "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES FROM THE REQUIREMENTS FILE." >&2; exit 1; '
            '  fi;; esac\n'
            'exit 0\n')
        for f in ('python', 'pip'):
            (venv / f).chmod(0o755)
        (self.base / '.gitignore').write_text('venv/\nbackups/\n')
        shutil.copy(ROOT / 'scripts' / 'check_requirements_lock.py', self.base / 'scripts')
        shutil.copy(ROOT / 'scripts' / 'verify_requirements.py', self.base / 'scripts')
        (self.base / 'requirements.txt').write_text('packaging>=20\n')
        self._lock(True)
        self._version('1.0.0')
        self.git('init', '-q')
        self.prev = self.commit('previous release')

    def git(self, *args):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                               '-c', 'commit.gpgsign=false', '-C', str(self.base), *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, msg):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', msg)
        return self.git('rev-parse', 'HEAD')

    def _lock(self, present):
        lock = self.base / 'requirements-lock.txt'
        if present:
            lock.write_text(f'packaging==24.1 \\\n    {H1}\n')
        elif lock.exists():
            lock.unlink()

    def _version(self, v):
        (self.base / 'config' / 'version.py').write_text(f"VERSION = '{v}'\n")

    def run_update(self, target, fail_pip=False):
        self.git('checkout', '-q', '--detach', self.prev)
        self.pip_log.write_text('')
        flag = self.tmp / 'pip-fail'
        if fail_pip:
            flag.write_text('1')
        env = {
            'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(self.tmp),
            'CLIENTST0R_BASE_DIR': str(self.base), 'CLIENTST0R_SERVICE_NAME': 'rehearsal-none.service',
            'CLIENTST0R_TARGET_SHA': target, 'CLIENTST0R_TARGET_REF': 'v1.0.1',
            'CLIENTST0R_PREV_SHA': self.prev, 'CLIENTST0R_JOURNAL': str(self.tmp / 'journal.json'),
            'CLIENTST0R_UPDATE_SANDBOX': '1', 'FAKE_PIP_FAIL': str(flag),
        }
        r = subprocess.run(['bash', str(ROOT / 'deploy' / 'update_instructions.sh')], env=env,
                           capture_output=True, text=True, timeout=120)
        return r, self.git('rev-parse', 'HEAD'), self.pip_log.read_text()

    def test_missing_lock_stops_before_any_install_and_rolls_back(self):
        self._lock(False)
        self._version('1.0.1')
        target = self.commit('target without a lock')
        r, head, pip = self.run_update(target)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('requirements-lock.txt is missing', r.stdout + r.stderr)
        self.assertIn('the dependency lock (requirements-lock.txt) is missing', r.stdout)
        self.assertEqual(head, self.prev)
        # Only the rollback's reinstall of the previous revision ran, from its own lock.
        self.assertEqual(pip.strip().splitlines(), [f'install -q --require-hashes -r {self.base}/requirements-lock.txt'])

    def test_hash_mismatch_stops_the_update_and_rolls_back(self):
        self._version('1.0.1')
        target = self.commit('target with a lock')
        r, head, pip = self.run_update(target, fail_pip=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('a hash mismatch means a downloaded file was not the one reviewed', r.stdout)
        self.assertEqual(head, self.prev)
        self.assertIn(f'install -q --require-hashes -r {self.base}/requirements-lock.txt', pip)

    def test_good_lock_is_installed_with_hashes(self):
        self._version('1.0.1')
        target = self.commit('target with a lock')
        r, _head, pip = self.run_update(target)
        out = r.stdout + r.stderr
        self.assertIn(f'install -q --require-hashes -r {self.base}/requirements-lock.txt', pip)
        self.assertIn('Step 2/5: Core dependencies installed', out)
        self.assertNotIn('dependency lock', out)
        self.assertNotIn('hash-locked Python dependencies failed', out)
