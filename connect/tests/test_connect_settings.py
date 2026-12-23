"""Agit8or Connect is switched in Settings, never in .env (3.17.921).

SystemSetting.agit8or_connect_enabled / agit8or_connect_public_url decide
whether Connect is on and which public address it uses; migration 0165
carries over, once, an AGIT8OR_CONNECT_* value an installation had in its
environment; Settings -> Integrations -> Agit8or Connect (superusers) turns
it on with the password confirmed again, checks the address, takes effect
without a restart and is audited; turning it off needs no password and keeps
the records.
"""
from __future__ import annotations

import importlib
import os
from unittest import mock

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from connect import identity
from core.models import SystemSetting

from .base import TEST_MIDDLEWARE

URL = 'https://psa.example.com'
SETTINGS_PAGE = 'agit8or_connect_settings'


def _turn(enabled, url=''):
    s = SystemSetting.get_settings()
    s.agit8or_connect_enabled = enabled
    s.agit8or_connect_public_url = url
    s.save()


class SwitchReadsSettingsTests(TestCase):
    def test_off_by_default(self):
        self.assertFalse(identity.enabled())
        self.assertEqual(identity.configured_public_url(), '')

    def test_settings_switch_and_address(self):
        _turn(True, URL)
        self.assertTrue(identity.enabled())
        self.assertEqual(identity.configured_public_url(), URL)
        self.assertEqual(identity.public_url_problem(), '')

    def test_environment_is_not_read(self):
        with mock.patch.dict(os.environ, {'AGIT8OR_CONNECT_ENABLED': 'True',
                                          'AGIT8OR_CONNECT_PUBLIC_URL': URL}):
            self.assertFalse(identity.enabled())
            self.assertEqual(identity.configured_public_url(), '')

    def test_bad_stored_address_is_reported(self):
        _turn(True, 'http://psa.example.com')
        self.assertEqual(identity.configured_public_url(), '')
        self.assertIn('must be an absolute https', identity.public_url_problem())


class CarryOverMigrationTests(TestCase):
    migration = importlib.import_module('core.migrations.0165_agit8or_connect_settings')

    def run_with(self, env):
        with mock.patch.dict(os.environ, env, clear=False):
            for k in ('AGIT8OR_CONNECT_ENABLED', 'AGIT8OR_CONNECT_PUBLIC_URL'):
                if k not in env:
                    os.environ.pop(k, None)
            self.migration.carry_over_environment(django_apps, None)
        return SystemSetting.get_settings()

    def test_environment_values_are_copied(self):
        s = self.run_with({'AGIT8OR_CONNECT_ENABLED': 'True', 'AGIT8OR_CONNECT_PUBLIC_URL': URL + '/'})
        self.assertTrue(s.agit8or_connect_enabled)
        self.assertEqual(s.agit8or_connect_public_url, URL)

    def test_nothing_set_changes_nothing(self):
        s = self.run_with({})
        self.assertFalse(s.agit8or_connect_enabled)
        self.assertEqual(s.agit8or_connect_public_url, '')

    def test_false_in_environment_stays_off(self):
        s = self.run_with({'AGIT8OR_CONNECT_ENABLED': 'False'})
        self.assertFalse(s.agit8or_connect_enabled)

    def test_existing_address_is_not_overwritten(self):
        _turn(False, 'https://kept.example.com')
        s = self.run_with({'AGIT8OR_CONNECT_PUBLIC_URL': URL})
        self.assertEqual(s.agit8or_connect_public_url, 'https://kept.example.com')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SettingsPageTests(TestCase):
    def setUp(self):
        self.su = get_user_model().objects.create_user('cs_su', 'su@x.invalid', 'pw-Strong-1',
                                                       is_superuser=True, is_staff=True)
        self.client.force_login(self.su)

    def post(self, **data):
        return self.client.post(reverse(SETTINGS_PAGE), data)

    def test_reachable_while_off_and_connect_pages_hidden(self):
        r = self.client.get(reverse(SETTINGS_PAGE))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-testid="connect-state"')
        self.assertEqual(self.client.get(reverse('connect:index')).status_code, 404)

    def test_turning_on_needs_the_password(self):
        r = self.post(enabled='on', public_url=URL)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Re-enter your password')
        self.assertFalse(identity.enabled())
        r = self.post(enabled='on', public_url=URL, password='wrong')
        self.assertFalse(SystemSetting.get_settings().agit8or_connect_enabled)

    def test_turning_on_takes_effect_without_restart_and_is_audited(self):
        r = self.post(enabled='on', public_url=URL, password='pw-Strong-1')
        self.assertEqual(r.status_code, 302)
        s = SystemSetting.get_settings()
        self.assertTrue(s.agit8or_connect_enabled)
        self.assertEqual(s.agit8or_connect_public_url, URL)
        self.assertTrue(identity.enabled())
        self.assertEqual(self.client.get(reverse('connect:index')).status_code, 200)
        a = AuditLog.objects.filter(object_type='agit8or_connect_settings').latest('timestamp')
        self.assertEqual(a.extra_data['after'], {'enabled': True, 'public_url': URL})
        self.assertEqual(a.extra_data['before'], {'enabled': False, 'public_url': ''})

    def test_address_must_be_canonical_https(self):
        for bad in ('', 'http://psa.example.com', 'https://psa.example.com/', 'https://PSA.example.com',
                    'https://psa.example.com/app', 'https://psa.example.com:443', 'https://localhost'):
            r = self.post(enabled='on', public_url=bad, password='pw-Strong-1')
            self.assertEqual(r.status_code, 200, bad)
            self.assertFalse(SystemSetting.get_settings().agit8or_connect_enabled, bad)

    def test_changing_the_address_while_on_needs_the_password(self):
        _turn(True, URL)
        r = self.post(enabled='on', public_url='https://other.example.com')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(SystemSetting.get_settings().agit8or_connect_public_url, URL)

    def test_turning_off_needs_no_password_and_keeps_connections(self):
        from connect.models import InstallationIdentity
        _turn(True, URL)
        ident = identity.get()
        r = self.post(public_url=URL)
        self.assertEqual(r.status_code, 302)
        self.assertFalse(identity.enabled())
        self.assertTrue(InstallationIdentity.objects.filter(pk=ident.pk).exists())
        self.assertEqual(self.client.get(reverse('connect:index')).status_code, 404)

    def test_superusers_only(self):
        u = get_user_model().objects.create_user('cs_staff', 's@x.invalid', 'pw-Strong-1', is_staff=True)
        self.client.force_login(u)
        r = self.client.get(reverse(SETTINGS_PAGE))
        self.assertEqual(r.status_code, 302)
        r = self.post(enabled='on', public_url=URL, password='pw-Strong-1')
        self.assertFalse(SystemSetting.get_settings().agit8or_connect_enabled)

    def test_integrations_page_links_it_for_superusers(self):
        r = self.client.get(reverse('integrations:integration_list'))
        self.assertContains(r, 'data-testid="agit8or-connect-settings-link"')
