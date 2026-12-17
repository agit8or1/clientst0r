"""Hash-locked application dependencies (roadmap 117.55, optional sets 117.82).

* scripts/check_requirements_lock.py refuses a missing lock, an entry that is not
  pinned or has no hash, a duplicate, and a lock that no longer satisfies
  requirements.txt; the repository's own lock passes;
* the optional sets (GraphQL, LDAP) have their own locks on top of the core lock:
  an optional lock may not repeat a core package, and its requirements are checked
  against both locks together; update.sh, deploy/update_instructions.sh, CI and
  the scanner image install them only with --require-hashes, together with the
  core lock;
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


class OptionalLockCheckTests(SimpleTestCase):
    """Optional sets locked on top of the core lock (117.82)."""

    def setUp(self):
        self.mod = _load()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.core = self.tmp / 'core-lock.txt'
        self.core.write_text(f'django==6.0.11 \\\n    {H1}\nsqlparse==0.6.1 \\\n    {H1}\n')
        self.req = self.tmp / 'requirements-graphql.txt'
        self.req.write_text('graphene-django>=3.2.0\nDjango>=6.0  # shared with the core set\n')

    def check(self, lock_text, core=True):
        lock = self.tmp / 'opt-lock.txt'
        lock.write_text(lock_text)
        return self.mod.check(lock, self.req, self.core if core else self.tmp / 'nope.txt')

    def test_good_optional_lock_passes_with_shared_package_from_core(self):
        self.assertEqual(self.check(f'graphene-django==3.2.3 \\\n    {H1} \\\n    {H2}\n'), [])

    def test_package_already_in_core_lock_is_refused(self):
        problems = self.check(f'graphene-django==3.2.3 \\\n    {H1}\nDjango==6.0.11 \\\n    {H2}\n')
        self.assertTrue(any('django: already pinned by core-lock.txt' in p for p in problems), problems)

    def test_requirement_outside_both_locks_or_out_of_range_is_refused(self):
        self.req.write_text('graphene-django>=3.2.0\nDjango>=6.1\ngraphql-core>=3.2.12\n')
        problems = self.check(f'graphene-django==3.2.3 \\\n    {H1}\n')
        self.assertTrue(any('Django: the lock pins 6.0.11, requirements-graphql.txt asks for >=6.1' in p
                            for p in problems), problems)
        self.assertTrue(any('graphql-core is in requirements-graphql.txt but not in the lock' in p
                            for p in problems), problems)

    def test_unhashed_optional_entry_or_missing_core_is_refused(self):
        self.assertTrue(any('no sha256 hash' in p for p in self.check('graphene-django==3.2.3\n')))
        problems = self.check(f'graphene-django==3.2.3 \\\n    {H1}\n', core=False)
        self.assertEqual(len(problems), 1)
        self.assertIn('nope.txt is missing', problems[0])

    def test_missing_optional_lock_is_refused(self):
        problems = self.mod.check(self.tmp / 'absent.txt', self.req, self.core)
        self.assertIn('absent.txt is missing', problems[0])

    def test_cli_core_lock_option(self):
        lock = self.tmp / 'opt-lock.txt'
        lock.write_text(f'graphene-django==3.2.3 \\\n    {H1}\n')
        args = ['--lock', str(lock), '--requirements', str(self.req), '--core-lock', str(self.core)]
        self.assertEqual(self.mod.main(args), 0)
        lock.write_text(f'graphene-django==3.2.3 \\\n    {H1}\ndjango==6.0.11 \\\n    {H1}\n')
        self.assertEqual(self.mod.main(args), 1)

    def test_repository_optional_locks_are_complete_current_and_disjoint_from_core(self):
        results = self.mod.check_all()
        self.assertEqual(set(results), {'requirements-lock.txt', 'requirements-graphql-lock.txt',
                                        'requirements-optional-lock.txt', 'requirements-build-lock.txt'})
        self.assertEqual({k: v for k, v in results.items() if v}, {})
        core = self.mod.parse_lock((ROOT / 'requirements-lock.txt').read_text())
        for lock, wanted in (('requirements-graphql-lock.txt', 'graphene-django'),
                             ('requirements-optional-lock.txt', 'python-ldap')):
            pins = self.mod.parse_lock((ROOT / lock).read_text())
            with self.subTest(lock=lock):
                self.assertIn(wanted, pins)
                self.assertFalse(set(pins) & set(core))
        self.assertEqual(self.mod.main([]), 0)

    def test_lock_script_regenerates_the_optional_locks_against_the_core_lock(self):
        text = (ROOT / 'scripts' / 'lock_requirements.sh').read_text()
        for name in ('requirements-graphql-lock.txt:requirements-graphql.txt',
                     'requirements-optional-lock.txt:requirements-optional.txt'):
            self.assertIn(name, text)
        self.assertIn('-c requirements-lock.txt', text)
        self.assertIn('--generate-hashes', text)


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

    def test_optional_sets_install_only_hash_locked(self):
        for rel, needles in (
                ('update.sh', ('pip install --require-hashes -r requirements-lock.txt -r "$1"',
                               'install_optional_lock requirements-graphql-lock.txt requirements-graphql.txt',
                               'install_optional_lock requirements-optional-lock.txt requirements-optional.txt',
                               '--core-lock requirements-lock.txt')),
                ('deploy/update_instructions.sh', ('install -q --require-hashes -r "$LOCK_FILE" '
                                                   '-r "$BASE_DIR/$opt_lock"',
                                                   'requirements-graphql.txt:requirements-graphql-lock.txt',
                                                   'requirements-optional.txt:requirements-optional-lock.txt',
                                                   '--core-lock "$LOCK_FILE"')),
                ('.github/workflows/authz-inventory.yml',
                 ('--require-hashes -r requirements-lock.txt -r requirements-graphql-lock.txt',)),
                ('.oss-scanner/Dockerfile',
                 ('pip install --require-hashes -r /tmp/req/requirements-lock.txt '
                  '-r /tmp/req/requirements-optional-lock.txt',
                  'pip install --require-hashes -r /tmp/req/requirements-lock.txt \\'))):
            text = self.read(rel)
            with self.subTest(rel=rel):
                for needle in needles:
                    self.assertIn(needle, text)
                for unhashed in ('install -r requirements-graphql.txt', 'install -r requirements-optional.txt',
                                 'install --quiet -r requirements-graphql.txt', 'install -q -r "$BASE_DIR/$req_file"',
                                 'pip install -r /tmp/req/'):
                    self.assertNotIn(unhashed, text)
        # Only when wanted: GraphQL when its requirements file is present, LDAP only with a build toolchain.
        update = self.read('update.sh')
        self.assertIn('if [ -f "requirements-graphql.txt" ]; then', update)
        self.assertIn('if dpkg -l | grep -q build-essential; then', update)


class BuildDependencyLockTests(SimpleTestCase):
    """117.16: build dependencies of source builds are hash-locked and passed to pip as PIP_BUILD_CONSTRAINT."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        self.addCleanup(sys.path.remove, str(ROOT / 'scripts'))
        import check_requirements_lock
        import locked_pip_requirement
        self.mod, self.pipreq = check_requirements_lock, locked_pip_requirement

    def read(self, rel):
        return (ROOT / rel).read_text()

    def test_build_lock_covers_the_source_builds_and_agrees_with_the_core_lock(self):
        pins = self.mod.parse_lock(self.read('requirements-build-lock.txt'))
        # mysqlclient and python-ldap need setuptools; maxminddb (no cp313 wheel) setuptools-scm and wheel.
        self.assertTrue({'setuptools', 'setuptools-scm', 'wheel'} <= set(pins))
        core = self.mod.parse_lock(self.read('requirements-lock.txt'))
        for name in set(pins) & set(core):
            self.assertEqual(pins[name][0], core[name][0], name)
        self.assertEqual(self.mod.check_build(ROOT / 'requirements-build-lock.txt', ROOT / 'requirements-build.txt',
                                              ROOT / 'requirements-lock.txt'), [])

    def test_build_lock_that_disagrees_with_the_core_lock_is_refused(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        h = '--hash=sha256:' + 'a' * 64
        (tmp / 'core.txt').write_text(f'setuptools==84.2.1 \\\n    {h}\n')
        (tmp / 'build.txt').write_text(f'setuptools==80.0.0 \\\n    {h}\n')
        (tmp / 'build.in').write_text('setuptools\n')
        problems = self.mod.check_build(tmp / 'build.txt', tmp / 'build.in', tmp / 'core.txt')
        self.assertEqual(len(problems), 1)
        self.assertIn('setuptools', problems[0])

    def test_locked_pip_entry(self):
        found = self.pipreq.entry(self.read('requirements-lock.txt'))
        self.assertRegex(found, r'^pip==\S+ \\\n\s+--hash=sha256:[0-9a-f]{64}')
        self.assertIsNone(self.pipreq.entry('django==6.0.11 \\\n    --hash=sha256:' + 'a' * 64 + '\n'))

    def test_every_hash_locked_install_passes_the_build_lock(self):
        for rel, needles in (
                ('install.sh', ('export PIP_BUILD_CONSTRAINT="$PWD/requirements-build-lock.txt"',
                                'scripts/locked_pip_requirement.py requirements-lock.txt')),
                ('update.sh', ('export PIP_BUILD_CONSTRAINT="$PWD/requirements-build-lock.txt"',)),
                ('deploy/update_instructions.sh', ('PIP_BUILD_CONSTRAINT="$bc" "$VENV_DIR/bin/pip" "$@"',
                                                   'locked_pip install -q --require-hashes -r "$LOCK_FILE"',
                                                   'locked_pip install -q "${PREV_REQ[@]}"')),
                ('Dockerfile', ('PIP_BUILD_CONSTRAINT=/tmp/deps/requirements-build-lock.txt',
                                'pip install --require-hashes --no-deps -r /tmp/deps/pip-only.txt')),
                ('.oss-scanner/Dockerfile', ('ENV PIP_BUILD_CONSTRAINT=/tmp/req/requirements-build-lock.txt',)),
                ('.github/workflows/authz-inventory.yml', ('PIP_BUILD_CONSTRAINT',)),
                ('.github/workflows/cross-peer-e2e.yml', ('PIP_BUILD_CONSTRAINT',)),
                ('scripts/upgrade_rehearsal/rehearse.sh', ('PIP_BUILD_CONSTRAINT="$bc"',)),
                ('core/upgrade/preflight.py', ("env['PIP_BUILD_CONSTRAINT']",)),
                ('core/upgrade/snapshot.py', ("env['PIP_BUILD_CONSTRAINT']",))):
            text = self.read(rel)
            with self.subTest(rel=rel):
                for needle in needles:
                    self.assertIn(needle, text)
        self.assertIn('requirements-build-lock.txt', self.read('scripts/lock_requirements.sh'))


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


class Python313ContainerBaseTests(SimpleTestCase):
    """51.141: the image builds and runs on CPython 3.13 (bookworm, pinned by digest) with the
    same hash locks as the native 3.12 install, and CI exercises both interpreters."""

    def test_both_stages_use_the_same_digest_pinned_313_base(self):
        froms = [line.split()[1] for line in (ROOT / 'Dockerfile').read_text().splitlines()
                 if line.startswith('FROM ')]
        self.assertEqual(len(froms), 2)
        self.assertEqual(len(set(froms)), 1, 'builder and runtime stages must use the same base image')
        self.assertRegex(froms[0], r'^python:3\.13-slim-bookworm@sha256:[0-9a-f]{64}$')

    def test_ci_runs_the_authz_inventory_on_312_and_313(self):
        text = (ROOT / '.github' / 'workflows' / 'authz-inventory.yml').read_text()
        self.assertIn("python-version: ['3.12', '3.13']", text)
        self.assertIn('python-version: ${{ matrix.python-version }}', text)
        self.assertIn('fail-fast: false', text)


class ScannerEnvironmentAuditTests(SimpleTestCase):
    """117.110: the CI scanner environment (scripts/ci/scanner-requirements.txt) is hash-locked, audited on every
    run like the application locks, and its security overrides are explicit and justified."""

    LOCKS = ('requirements-lock.txt', 'requirements-graphql-lock.txt', 'requirements-optional-lock.txt',
             'requirements-build-lock.txt', 'scripts/ci/scanner-requirements.txt',
             'scripts/ci/coverage-requirements.txt')

    def _pins(self, path):
        import re
        return {m.group(1).lower(): m.group(2)
                for m in re.finditer(r'^([A-Za-z0-9_.-]+)==(\S+) \\$', (ROOT / path).read_text(), re.M)}

    def test_every_lock_is_audited_in_ci_with_hashes_and_through_the_gate(self):
        import re
        text = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        step = text.split('name: pip-audit of every hash-locked environment', 1)[1].split('\n      - ', 1)[0]
        for lock in self.LOCKS:
            self.assertIn(lock, step)
        self.assertIn('pip-audit -r "$lock" --require-hashes --disable-pip', step)
        self.assertIn('scripts/ci/pip_audit_summary.py', step)
        self.assertIn('--exceptions .github/security-exceptions.toml', step)
        self.assertIn('exit "$status"', step)
        # No blanket suppression anywhere in the dependency audit, and no step that masks a failure.
        self.assertNotRegex(text, r'--ignore-vuln|continue-on-error|\|\| true')
        self.assertFalse(re.search(r'pip-audit[^\n]*--skip-editable', text))

    def test_scanner_lock_is_fully_hashed_and_satisfies_the_overrides(self):
        from packaging.requirements import Requirement
        from packaging.version import Version
        lock = _load().parse_lock((ROOT / 'scripts' / 'ci' / 'scanner-requirements.txt').read_text())
        self.assertGreater(len(lock), 50)
        overrides = (ROOT / 'scripts' / 'ci' / 'scanner-overrides.txt').read_text().splitlines()
        reqs = [(i, Requirement(line)) for i, line in enumerate(overrides) if line.strip() and not line.startswith('#')]
        self.assertTrue(reqs)
        from packaging.utils import canonicalize_name
        for i, req in reqs:
            name = canonicalize_name(req.name)
            self.assertIn(name, lock, f'override {req} names a package the scanner lock does not hold')
            self.assertTrue(req.specifier.contains(Version(lock[name][0])),
                            f'{name} {lock[name][0]} is outside its security override {req.specifier}')
            # Each override states the advisories it closes in the comment block right above it.
            comment = []
            for line in reversed(overrides[:i]):
                if not line.startswith('#'):
                    break
                comment.append(line)
            self.assertRegex(' '.join(comment), r'GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}',
                             f'override {req} needs the advisory it closes')

    def test_scanner_lock_is_regenerated_with_hashes_and_the_overrides(self):
        script = (ROOT / 'scripts' / 'ci' / 'lock_scanner_requirements.sh').read_text()
        self.assertIn('--override scripts/ci/scanner-overrides.txt', script)
        self.assertIn('--generate-hashes', script)
        self.assertIn('scripts/ci/scanner-requirements.in', script)
        head = (ROOT / 'scripts' / 'ci' / 'scanner-requirements.txt').read_text().splitlines()[0]
        self.assertTrue(head.startswith('#'), 'the lock names how it is generated')

    def test_scanner_tools_keep_their_pinned_versions(self):
        pins = self._pins('scripts/ci/scanner-requirements.txt')
        for line in (ROOT / 'scripts' / 'ci' / 'scanner-requirements.in').read_text().splitlines():
            if '==' in line and not line.startswith('#'):
                name, version = line.split('#', 1)[0].strip().split('==')
                self.assertEqual(pins.get(name.lower()), version, name)

    def test_coverage_lock_is_hashed_ci_only_and_installed_from_the_lock(self):
        # 117.154: coverage.py has its own hash lock for the CI coverage run, never the application's requirements.
        import re
        lock = (ROOT / 'scripts' / 'ci' / 'coverage-requirements.txt').read_text()
        pins = re.findall(r'^[A-Za-z0-9_.-]+==\S+', lock, re.M)
        self.assertEqual(pins, ['coverage==7.18.0'])
        self.assertEqual(len(pins), len(re.findall(r'^[A-Za-z0-9_.-]+==\S+ \\\n\s+--hash=sha256:', lock, re.M)))
        for req in ROOT.glob('requirements*.txt'):
            self.assertNotRegex(req.read_text(), r'(?mi)^coverage\b', req.name)
        wf = (ROOT / '.github' / 'workflows' / 'coverage.yml').read_text()
        self.assertIn('--require-hashes --no-deps -r scripts/ci/coverage-requirements.txt', wf)
