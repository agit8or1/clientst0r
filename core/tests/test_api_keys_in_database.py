"""Breach check, Mapbox and Bing keys and the push contact in the database (roadmap 59.26)."""
import importlib
import os
from unittest import mock

import requests
from django.apps import apps as django_apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from core import ai_config
from core.models import SystemSetting

TEST_MIDDLEWARE = [m for m in settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

SECRET = 'key-59-26-never-shown'
KEYS = {'MAPBOX_ACCESS_TOKEN': 'mapbox_access_token', 'BING_MAPS_API_KEY': 'bing_maps_api_key',
        'HIBP_API_KEY': 'hibp_api_key'}


def _save(**fields):
    s = SystemSetting.get_settings()
    for k, v in fields.items():
        setattr(s, k, v)
    s.save()
    SystemSetting.forget_request_copy()


def _raw(field):
    with connection.cursor() as cur:
        cur.execute(f'SELECT {field} FROM system_settings WHERE id = 1')
        return cur.fetchone()[0]


class CarryOverTests(TestCase):
    migration = importlib.import_module('core.migrations.0177_remaining_api_keys')

    def run_with(self, environ):
        self.migration.carry_over_environment(django_apps, None, environ=environ)
        SystemSetting.forget_request_copy()
        return SystemSetting.objects.filter(pk=1).first()

    def test_environment_values_are_copied_and_encrypted(self):
        row = self.run_with({**{name: f'{SECRET}-{name}\n' for name in KEYS},
                             'WEBPUSH_VAPID_SUBJECT': 'mailto:push@example.test'})
        for name, field in KEYS.items():
            self.assertEqual(getattr(row, field), f'{SECRET}-{name}')
            self.assertTrue(_raw(field).startswith(('enc2$', 'enc3$')), field)
            self.assertEqual(ai_config.get(name), f'{SECRET}-{name}')
        self.assertEqual(row.webpush_vapid_subject, 'mailto:push@example.test')

    def test_a_saved_value_is_never_overwritten(self):
        _save(hibp_api_key='kept', webpush_vapid_subject='https://kept.example.test')
        row = self.run_with({'HIBP_API_KEY': 'from-env', 'MAPBOX_ACCESS_TOKEN': 'new',
                             'WEBPUSH_VAPID_SUBJECT': 'mailto:env@example.test'})
        self.assertEqual((row.hibp_api_key, row.mapbox_access_token, row.webpush_vapid_subject),
                         ('kept', 'new', 'https://kept.example.test'))

    def test_blank_or_missing_values_change_nothing(self):
        SystemSetting.objects.all().delete()
        self.assertIsNone(self.run_with({}))
        self.assertIsNone(self.run_with({**dict.fromkeys(KEYS, ''), 'WEBPUSH_VAPID_SUBJECT': ' \n'}))

    def test_a_contact_that_does_not_fit_is_left_out(self):
        row = self.run_with({'WEBPUSH_VAPID_SUBJECT': 'mailto:' + 'a' * 300, 'HIBP_API_KEY': 'k'})
        self.assertEqual((row.webpush_vapid_subject, row.hibp_api_key), ('', 'k'))

    def test_test_runs_skip_the_copy(self):
        with mock.patch.dict(os.environ, {'HIBP_API_KEY': 'from-shell'}), \
                mock.patch('sys.argv', ['manage.py', 'test']):
            self.migration.carry_over_unless_testing(django_apps, None)
        self.assertEqual(SystemSetting.get_settings().hibp_api_key, '')

    def test_the_keys_count_as_secrets(self):
        for name, field in KEYS.items():
            self.assertIn(name, ai_config.SECRETS)
            self.assertIn(field, ai_config.SECRET_FIELDS)
        self.assertNotIn('WEBPUSH_VAPID_SUBJECT', ai_config.SECRETS)


class _PageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser('keys-su', 'k@example.test', 'pw')
        self.plain = User.objects.create_user('keys-plain', 'p@example.test', 'pw', is_staff=True)
        self.login(self.admin)

    def login(self, user):
        self.client.force_login(user)
        session = self.client.session
        session['2fa_prompted'] = True
        session.save()

    def assertAudited(self, field, **filters):
        row = AuditLog.objects.filter(**filters).latest('pk')
        self.assertEqual((row.extra_data['fields'], row.extra_data['keys_changed']), ([field], [field]))
        self.assertIn(field, row.description)
        self.assertEqual(row.user, self.admin)
        for entry in AuditLog.objects.all():
            self.assertNotIn(SECRET, f'{entry.description} {entry.object_repr} {entry.extra_data}')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MapKeysPageTests(_PageTests):
    url = property(lambda self: reverse('core:settings_ai'))

    def test_set_keep_replace_and_remove(self):
        for field in ('mapbox_access_token', 'bing_maps_api_key'):
            with self.subTest(field=field):
                r = self.client.post(self.url, {field: SECRET}, follow=True)
                self.assertNotContains(r, SECRET)
                self.assertContains(r, f'name="clear_{field}"')
                self.assertEqual(getattr(SystemSetting.get_settings(), field), SECRET)
                self.assertAudited(field, object_type='ai_settings')
                self.client.post(self.url, {field: ''})
                self.assertEqual(getattr(SystemSetting.get_settings(), field), SECRET)
                self.client.post(self.url, {field: SECRET + '-2'})
                self.assertEqual(getattr(SystemSetting.get_settings(), field), SECRET + '-2')
                r = self.client.post(self.url, {field: '', f'clear_{field}': '1'}, follow=True)
                self.assertEqual(getattr(SystemSetting.get_settings(), field), '')
                self.assertNotContains(r, f'name="clear_{field}"')

    def test_non_admin_is_refused(self):
        self.login(self.plain)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.client.post(self.url, {'mapbox_access_token': SECRET}).status_code, 302)
        self.assertEqual(SystemSetting.get_settings().mapbox_access_token, '')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BreachKeyPageTests(_PageTests):
    url = property(lambda self: reverse('core:settings_security'))

    def post(self, **data):
        return self.client.post(self.url, {'action': 'save_breach_key', **data}, follow=True)

    def stored(self):
        return SystemSetting.get_settings().hibp_api_key

    def test_set_keep_replace_and_remove(self):
        self.assertNotContains(self.client.get(self.url), 'name="clear_hibp_api_key"')
        r = self.post(hibp_api_key=SECRET)
        self.assertNotContains(r, SECRET)
        self.assertContains(r, 'name="clear_hibp_api_key"')
        self.assertEqual(self.stored(), SECRET)
        self.assertAudited('hibp_api_key', object_type='breach_check_settings')
        self.post(hibp_api_key='')
        self.assertEqual(self.stored(), SECRET)
        self.post(hibp_api_key=SECRET + '-2')
        self.assertEqual(self.stored(), SECRET + '-2')
        self.post(hibp_api_key='', clear_hibp_api_key='1')
        self.assertEqual(self.stored(), '')

    def test_the_two_forms_do_not_touch_each_other(self):
        _save(require_2fa=True, password_min_length=17)
        self.post(hibp_api_key=SECRET)
        s = SystemSetting.get_settings()
        self.assertEqual((s.require_2fa, s.password_min_length), (True, 17))
        self.client.post(self.url, {'password_min_length': '18', 'require_2fa': 'on'})
        s = SystemSetting.get_settings()
        self.assertEqual((s.hibp_api_key, s.password_min_length), (SECRET, 18))

    def test_non_admin_is_refused(self):
        self.login(self.plain)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.post(self.url, {'action': 'save_breach_key', 'hibp_api_key': SECRET})
        self.assertEqual(self.stored(), '')


class CallerTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.addCleanup(cache.clear)
        _save(locations_map_enabled=True)

    def test_the_breach_check_sends_the_stored_key(self):
        from vault.breach_checker import PasswordBreachChecker
        with mock.patch('vault.breach_checker.requests.get', return_value=mock.Mock(text='')) as get:
            PasswordBreachChecker().check_password('one')
            self.assertEqual(get.call_args.kwargs['headers'], {})
            _save(hibp_api_key=SECRET)
            PasswordBreachChecker().check_password('two')
            self.assertEqual(get.call_args.kwargs['headers'], {'hibp-api-key': SECRET})

    def test_pictures_use_the_key_saved_now(self):
        from locations.services import get_imagery_service
        self.assertIsNone(get_imagery_service().provider)
        response = mock.Mock(content=b'png', headers={})
        with mock.patch('locations.services.satellite_imagery.requests.get', return_value=response) as get:
            _save(bing_maps_api_key=SECRET)
            self.assertEqual(get_imagery_service().fetch_satellite_image(1, 2)[0], b'png')
            self.assertEqual(get.call_args.kwargs['params']['key'], SECRET)
            _save(mapbox_access_token=SECRET + '-m')
            get_imagery_service().fetch_satellite_image(1, 2)
            self.assertEqual(get.call_args.kwargs['params'], {'access_token': SECRET + '-m'})
            _save(mapbox_access_token='', bing_maps_api_key='')
            self.assertIsNone(get_imagery_service().provider)

    def test_a_failed_picture_does_not_log_the_key(self):
        from locations.services import get_imagery_service
        _save(mapbox_access_token=SECRET)
        error = requests.HTTPError(f'401 for url: https://api.mapbox.com/x?access_token={SECRET}')
        with mock.patch('locations.services.satellite_imagery.requests.get', side_effect=error), \
                self.assertLogs('locations', level='DEBUG') as logs:
            self.assertIsNone(get_imagery_service().fetch_satellite_image(1, 2))
        self.assertIn('HTTPError', '\n'.join(logs.output))
        self.assertNotIn(SECRET, '\n'.join(logs.output))

    def test_a_settings_override_works_until_a_key_is_saved(self):
        with override_settings(HIBP_API_KEY='override'):
            self.assertEqual(ai_config.get('HIBP_API_KEY'), 'override')
            _save(hibp_api_key=SECRET)
            self.assertEqual(ai_config.get('HIBP_API_KEY'), SECRET)
