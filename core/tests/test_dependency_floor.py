"""Dependency floors are enforced on existing installations (v3.17.888).

* the floors themselves: core.tests.test_dependency_floors;
* scripts/verify_requirements.py reports a package below its floor, a missing
  package and a version above a cap, and skips markers that do not apply;
* both update paths run it right after `pip install -r requirements.txt` and
  stop (roll back) when it fails.
"""
import importlib.util
from importlib import metadata
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(settings.BASE_DIR)


def _load_script():
    spec = importlib.util.spec_from_file_location('verify_requirements', ROOT / 'scripts' / 'verify_requirements.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class VerifyRequirementsTests(SimpleTestCase):

    def setUp(self):
        self.mod = _load_script()

    def _check(self, lines, installed):
        def version_of(name):
            try:
                return installed[name.lower()]
            except KeyError:
                raise metadata.PackageNotFoundError(name)
        return self.mod.check([Requirement(x) for x in lines], version_of)

    def test_below_floor_is_reported(self):
        (req, inst, problem), = self._check(['Django>=6.0.11,<6.1'], {'django': '6.0.9'})
        self.assertEqual(inst, '6.0.9')
        self.assertIn('does not satisfy', problem)

    def test_upgraded_install_passes(self):
        (_, _, problem), = self._check(['Django>=6.0.11,<6.1'], {'django': '6.0.11'})
        self.assertIsNone(problem)

    def test_missing_and_above_cap(self):
        rows = self._check(['requests>=2.32', 'Django>=6.0.11,<6.1'], {'django': '6.1.4'})
        self.assertEqual([p for _, _, p in rows][0], 'not installed')
        self.assertIn('does not satisfy', rows[1][2])

    def test_marker_that_does_not_apply_is_skipped(self):
        self.assertEqual(self._check(['pywin32>=300; sys_platform == "win32"'], {}), [])

    def test_comments_and_options_are_ignored(self, ):
        import tempfile
        with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as fh:
            fh.write('# comment\n-r other.txt\n--index-url https://example.test\n\nDjango>=6.0.11,<6.1  # note\n')
        reqs = self.mod.read_requirements(fh.name)
        self.assertEqual([str(r) for r in reqs], ['Django<6.1,>=6.0.11'])

    def test_exit_codes(self):
        import io
        from contextlib import redirect_stdout
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.mod.main([]), 2)
            self.assertEqual(self.mod.main([str(ROOT / 'requirements.txt')]) in (0, 1), True)


class UpdatePathsRunTheCheckTests(SimpleTestCase):

    def test_in_app_update_checks_after_install_and_rolls_back(self):
        script = (ROOT / 'deploy' / 'update_instructions.sh').read_text()
        install = script.index('install -q --require-hashes -r "$LOCK_FILE"; then')
        verify = script.index('scripts/verify_requirements.py" "$BASE_DIR/requirements.txt"')
        self.assertLess(install, verify)
        self.assertIn('rollback_code "installed Python packages do not satisfy requirements.txt',
                      script[verify:verify + 400])

    def test_cli_update_checks_after_install(self):
        script = (ROOT / 'update.sh').read_text()
        self.assertLess(script.index('pip install --require-hashes -r requirements-lock.txt'),
                        script.index('scripts/verify_requirements.py requirements.txt'))

    def test_release_image_is_checked_audited_and_inventoried(self):
        wf = (ROOT / '.github' / 'workflows' / 'docker-image.yml').read_text()
        for needle in ('scripts/verify_requirements.py requirements.txt', 'pip-audit -r',
                       'cyclonedx-py requirements', 'clientst0r-${GITHUB_SHA}', 'steps.build.outputs.digest',
                       'sbom: true', 'provenance: mode=max'):
            self.assertIn(needle, wf)


class RequirementFloorsTests(SimpleTestCase):
    """scripts/ci/requirement_floors.py pins each requirement at the oldest
    version an existing installation may keep, for the floor audit in CI."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('requirement_floors',
                                                      ROOT / 'scripts' / 'ci' / 'requirement_floors.py')
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def test_floor_of_each_operator(self):
        f = lambda s: self.mod.floor(Requirement(s))
        self.assertEqual(f('Django>=6.0.11,<6.1'), '6.0.11')
        self.assertEqual(f('x==25.*'), '25.0')
        self.assertEqual(f('x~=1.4.2'), '1.4.2')
        self.assertEqual(f('x==2.0'), '2.0')
        self.assertIsNone(f('x<3'))

    def test_every_requirement_has_an_auditable_floor(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.mod.main([str(ROOT / n) for n in
                           ('requirements.txt', 'requirements-graphql.txt', 'requirements-optional.txt')])
        self.assertEqual(err.getvalue(), '', 'every requirement needs a lower bound')
        pins = dict(line.split('==') for line in out.getvalue().split())
        # Floors raised in v3.17.888: older versions carry published advisories.
        for name, low in (('Django', '6.0.11'), ('filelock', '4.3.0'), ('dnspython', '2.9.2'),
                          ('python-ldap', '3.4.5')):
            self.assertGreaterEqual(Version(pins[name]), Version(low), name)
        self.assertFalse([n for n, v in pins.items() if v.endswith('.0') and n == 'django-filter'],
                         'django-filter needs a floor that exists on PyPI')

    def test_security_workflow_audits_the_floors(self):
        wf = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        self.assertIn('scripts/ci/requirement_floors.py', wf)
        self.assertIn('pip-audit -r floors.txt --no-deps --disable-pip', wf)
