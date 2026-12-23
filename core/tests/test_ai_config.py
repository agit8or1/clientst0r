"""Settings -> AI & LLM stored in the database, keys encrypted (roadmap 59.25)."""
import importlib
import os
from pathlib import Path
from unittest import mock

from django.apps import apps as django_apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core import ai_config
from core.models import SystemSetting

TEST_MIDDLEWARE = [m for m in settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

SECRET = 'sk-ant-59-25-never-shown'


def _save(**fields):
    s = SystemSetting.get_settings()
    for k, v in fields.items():
        setattr(s, k, v)
    s.save()
    SystemSetting.forget_request_copy()


class AccessorTests(TestCase):

    def test_built_in_defaults_when_nothing_is_saved(self):
        self.assertEqual(ai_config.get('LLM_PROVIDER'), 'anthropic')
        self.assertEqual(ai_config.get('OLLAMA_BASE_URL'), 'http://localhost:11434')
        self.assertEqual(ai_config.get('ANTHROPIC_API_KEY'), '')
        self.assertFalse(ai_config.configured('REGRID_API_KEY'))

    def test_saved_value_wins_over_a_settings_override(self):
        with override_settings(ANTHROPIC_API_KEY='from-test-override'):
            self.assertEqual(ai_config.get('ANTHROPIC_API_KEY'), 'from-test-override')
            _save(anthropic_api_key=SECRET)
            self.assertEqual(ai_config.get('ANTHROPIC_API_KEY'), SECRET)

    def test_every_variable_maps_to_a_field(self):
        names = {f.name for f in SystemSetting._meta.get_fields()}
        for name, field in ai_config.FIELDS.items():
            self.assertIn(field, names, name)
        for name in ai_config.SECRETS:
            self.assertEqual(type(SystemSetting._meta.get_field(ai_config.FIELDS[name])).__name__,
                             'EncryptedTextField', name)

    def test_keys_are_sealed_in_the_database(self):
        _save(openai_api_key=SECRET)
        with connection.cursor() as cur:
            cur.execute('SELECT openai_api_key FROM system_settings WHERE id = 1')
            raw = cur.fetchone()[0]
        self.assertNotIn(SECRET, raw)
        self.assertEqual(ai_config.get('OPENAI_API_KEY'), SECRET)


class EnvironmentIsNotReadTests(SimpleTestCase):

    def test_settings_hold_no_environment_value(self):
        for name in ai_config.FIELDS:
            self.assertEqual(getattr(settings, name, ''), '', name)
        text = (Path(settings.BASE_DIR) / 'config' / 'settings.py').read_text()
        for name in ai_config.FIELDS:
            self.assertNotIn(f"os.getenv('{name}'", text)
        self.assertNotIn("os.getenv('ANTHROPIC_API_KEY'",
                         (Path(settings.BASE_DIR) / 'psa_ai' / 'services' / 'reply_generator.py').read_text())


class CarryOverMigrationTests(TestCase):
    migration = importlib.import_module('core.migrations.0166_ai_settings_in_database')

    def run_with(self, environ):
        self.migration.carry_over_environment(django_apps, None, environ=environ)
        SystemSetting.forget_request_copy()
        return SystemSetting.objects.get(pk=1)

    def test_environment_values_are_copied_once_and_encrypted(self):
        row = self.run_with({'ANTHROPIC_API_KEY': SECRET, 'CLAUDE_MODEL': 'claude-opus-5-5',
                             'GOOGLE_MAPS_API_KEY': 'maps-key\n', 'LLM_PROVIDER': 'anthropic', 'UNRELATED': 'x'})
        self.assertEqual((row.anthropic_api_key, row.claude_model, row.google_maps_api_key),
                         (SECRET, 'claude-opus-5-5', 'maps-key'))
        with connection.cursor() as cur:
            cur.execute('SELECT anthropic_api_key FROM system_settings WHERE id = 1')
            self.assertNotIn(SECRET, cur.fetchone()[0])

    def test_a_saved_value_is_never_overwritten(self):
        _save(claude_model='claude-sonnet-5-5', anthropic_api_key='kept')
        row = self.run_with({'CLAUDE_MODEL': 'claude-opus-5-5', 'ANTHROPIC_API_KEY': 'from-env'})
        self.assertEqual((row.claude_model, row.anthropic_api_key), ('claude-sonnet-5-5', 'kept'))

    def test_empty_environment_changes_nothing(self):
        SystemSetting.get_settings()
        row = self.run_with({})
        self.assertEqual(row.anthropic_api_key, '')

    def test_test_runs_skip_the_copy(self):
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'from-shell'}), \
                mock.patch('sys.argv', ['manage.py', 'test']):
            self.migration.carry_over_unless_testing(django_apps, None)
        self.assertEqual(SystemSetting.get_settings().anthropic_api_key, '')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MapsFrameTests(TestCase):
    """www.google.com is framed only by the location page, only with a key (59.25)."""

    def setUp(self):
        from accounts.models import Membership, Role
        from core.models import Organization
        from locations.models import Location
        self.org = Organization.objects.create(name='Maps 59.25', slug='maps-59-25')
        self.user = get_user_model().objects.create_superuser('maps-su', 'm@example.test', 'pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.loc = Location.objects.create(organization=self.org, name='HQ', city='Town')
        self.client.force_login(self.user)
        session = self.client.session
        session['2fa_prompted'] = True
        session['current_organization_id'] = self.org.id
        session.save()

    def frame_src(self, path):
        r = self.client.get(path)
        self.assertEqual(r.status_code, 200)
        header = r.get('Content-Security-Policy') or r.get('Content-Security-Policy-Report-Only') or ''
        return next((d for d in header.split(';') if d.strip().startswith('frame-src')), '')

    def test_google_framed_only_on_the_location_page_with_a_key(self):
        detail = reverse('locations:location_detail', args=[self.loc.pk])
        self.assertNotIn('www.google.com', self.frame_src(detail))
        _save(google_maps_api_key='maps-key')
        self.assertIn('https://www.google.com', self.frame_src(detail))
        self.assertNotIn('www.google.com', self.frame_src(reverse('core:settings_ai')))
