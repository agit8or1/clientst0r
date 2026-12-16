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
