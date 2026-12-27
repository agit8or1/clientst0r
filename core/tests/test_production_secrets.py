"""Production refuses placeholder, short or reused secrets (config/secret_checks.py, roadmap 117.15)."""
import secrets
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from config.secret_checks import InsecureSecret, check_production_secrets

ROOT = Path(settings.BASE_DIR)


def good():
    return secrets.token_urlsafe(50)


class ProductionSecretTests(SimpleTestCase):
    def test_random_secrets_pass(self):
        check_production_secrets(good(), good(), 'bWFzdGVyLWtleQ==')

    def test_env_example_placeholders_are_refused(self):
        example = (ROOT / '.env.example').read_text()
        values = dict(line.split('=', 1) for line in example.splitlines()
                      if line and not line.startswith('#') and '=' in line)
        for name in ('SECRET_KEY', 'API_KEY_SECRET'):
            with self.subTest(name):
                kwargs = {'secret_key': good(), 'api_key_secret': good()}
                kwargs['secret_key' if name == 'SECRET_KEY' else 'api_key_secret'] = values[name].strip()
                with self.assertRaises(InsecureSecret) as ctx:
                    check_production_secrets(**kwargs)
                self.assertIn(name, str(ctx.exception))
                self.assertNotIn(values[name].strip(), str(ctx.exception), 'the value itself is never echoed')

    def test_short_low_entropy_and_reused_secrets_are_refused(self):
        for key in ('short', 'a' * 60, 'django-insecure-' + good()):
            with self.subTest(key[:20]), self.assertRaises(InsecureSecret):
                check_production_secrets(key, good())
        same = good()
        with self.assertRaisesRegex(InsecureSecret, 'must differ'):
            check_production_secrets(same, same)
        with self.assertRaisesRegex(InsecureSecret, 'APP_MASTER_KEY'):
            check_production_secrets(good(), good(), 'replace-me')

    def test_debug_and_ai_gateway_are_not_checked(self):
        check_production_secrets('short', 'short', debug=True)
        check_production_secrets('short', 'short', ai_gateway=True)

    def test_settings_and_upgrade_paths_apply_the_check(self):
        self.assertIn('check_production_secrets(SECRET_KEY, API_KEY_SECRET', (ROOT / 'config/settings.py').read_text())
        script = (ROOT / 'deploy/update_instructions.sh').read_text()
        load = script.index("import django; django.setup()")
        self.assertLess(load, script.index('manage.py" migrate --noinput'),
                        'the new settings are loaded before the database is migrated')
        self.assertIn('rollback_code "the new release cannot start', script)
        self.assertIn("django.setup()", (ROOT / 'update.sh').read_text())


class GunicornFixMigrationTests(SimpleTestCase):
    """core 0017 must not run a host script (117.15)."""

    def test_migration_runs_nothing(self):
        import importlib
        from unittest import mock
        mod = importlib.import_module('core.migrations.0017_auto_apply_gunicorn_fix')
        with mock.patch('subprocess.run') as run, mock.patch('os.chmod') as chmod:
            mod.apply_gunicorn_fix(None, None)
        run.assert_not_called()
        chmod.assert_not_called()
        self.assertNotIn('subprocess', Path(mod.__file__).read_text())


from core.tests import test_dependency_lock as _dl  # noqa: E402


class RefusedConfigurationRollbackRehearsalTests(_dl.UpdateScriptRehearsalTests):
    """117.15: the refused-configuration rollback rehearsed end to end. deploy/update_instructions.sh runs for
    real in a throwaway git repository (CLIENTST0R_UPDATE_SANDBOX=1, a fake pip, the test interpreter as the
    venv python) whose target revision loads settings that apply the real config/secret_checks.py: a
    placeholder secret stops the update before the database is touched, the previous code is put back, the
    journal says rolled_back, and the value is never printed. Not a real install: no service, database or
    root helper is involved (those steps are after the check or skipped in the sandbox)."""

    # The inherited dependency-lock rehearsals run in their own module.
    test_missing_lock_stops_before_any_install_and_rolls_back = None
    test_hash_mismatch_stops_the_update_and_rolls_back = None
    test_good_lock_is_installed_with_hashes = None

    PLACEHOLDER = 'django-insecure-replace-me-with-a-real-secret-0123456789'

    def _settings(self, *, placeholder=False):
        import shutil
        shutil.copy(ROOT / 'config' / 'secret_checks.py', self.base / 'config' / 'secret_checks.py')
        (self.base / 'config' / '__init__.py').write_text('')
        # The rehearsal commits this file. Generate the keys in the test process
        # loading it so no usable key is stored in the fixture's git history.
        key = repr(self.PLACEHOLDER) if placeholder else 'token_urlsafe(50)'
        (self.base / 'config' / 'settings.py').write_text(
            'from secrets import token_urlsafe\n'
            'from config.secret_checks import check_production_secrets\n'
            f'SECRET_KEY = {key}\n'
            'API_KEY_SECRET = token_urlsafe(50)\n'
            'APP_MASTER_KEY = token_urlsafe(50)\n'
            'DEBUG = False\n'
            'INSTALLED_APPS = []\n'
            'check_production_secrets(SECRET_KEY, API_KEY_SECRET, APP_MASTER_KEY, debug=DEBUG)\n')

    def test_fixture_generates_fresh_keys_on_each_load(self):
        import runpy
        self._settings()
        path = self.base / 'config' / 'settings.py'
        first = runpy.run_path(str(path))
        second = runpy.run_path(str(path))
        for name in ('SECRET_KEY', 'API_KEY_SECRET', 'APP_MASTER_KEY'):
            self.assertTrue(first[name] != second[name], name)
            self.assertFalse(first[name] in path.read_text(), name)

    def test_placeholder_secret_rolls_back_before_migrating(self):
        import json
        self._version('1.0.1')
        self._settings(placeholder=True)
        target = self.commit('target whose configuration production refuses')
        r, head, _pip = self.run_update(target)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 1, out[-3000:])
        self.assertIn('the new release cannot start with this configuration', out)
        self.assertIn('SECRET_KEY is still a placeholder value', out)
        self.assertNotIn(self.PLACEHOLDER, out)
        self.assertIn('Rolling the code back', out)
        self.assertEqual(head, self.prev)
        self.assertNotIn('Step 3/5: Running database migrations', out)
        self.assertNotIn('Taking and verifying a pre-upgrade backup', out)
        state = json.loads((self.tmp / 'journal.json').read_text())
        self.assertEqual(state.get('status'), 'rolled_back')
        self.assertIn('cannot start with this configuration', state.get('error', ''))

    def test_good_secrets_pass_the_configuration_check(self):
        self._version('1.0.1')
        self._settings()
        target = self.commit('target with a sound configuration')
        r, _head, _pip = self.run_update(target)
        self.assertNotIn('cannot start with this configuration', r.stdout + r.stderr)
