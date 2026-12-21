"""59.14 Integration validation register: catalogue coverage, labels, permissions, audit, append-only."""
from datetime import date, timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from integrations import validation as vr
from integrations.models import AppendOnlyError, RMMConnection, ValidationRun
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def staff(name, **flags):
    user = _make_msp_tech(User.objects.create_user(name, f'{name}@x.test', 'pw'))
    role = RoleTemplate.objects.create(name=f'role {name}', **flags)
    user.profile.global_role_template = role
    user.profile.save()
    return user


def post_data(key='rmm:tactical_rmm', **kw):
    d = {'integration_key': key, 'kind': 'sandbox', 'run_date': date.today().isoformat(),
         'provider_version': '1.2.3', 'result': 'passed', 'notes': 'ok'}
    d.update(kw)
    return d


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ValidationRegisterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('vr-admin', 'a@x.test', 'pw')
        cls.configurer = staff('vr-conf', integrations_view=True, integrations_configure=True)
        cls.viewer = staff('vr-view', integrations_view=True)
        cls.outsider = staff('vr-out')

    def test_catalogue_every_integration_appears_unverified_without_runs(self):
        self.client.force_login(self.viewer)
        html = self.client.get(reverse('integrations:validation_register')).content.decode()
        keys = vr.catalogue_keys()
        self.assertGreater(len(keys), 50)
        for key in keys:
            self.assertIn(f'data-integration="{key}"', html)
        self.assertEqual(html.count('data-validation-state="unverified"'), len(keys))
        self.assertIn(vr.UNVERIFIED_LABEL, html)
        self.assertNotIn('data-validation-state="passed"', html)

    def test_catalogue_has_known_integrations_and_unique_keys(self):
        cat = vr.catalogue()
        self.assertEqual(len(cat), len({e.key for e in cat}))
        for k in ('rmm:rem0te', 'rmm:tactical_rmm', 'accounting:xero', 'unifi', 'm365'):
            self.assertIn(k, vr.catalogue_keys())

    def test_latest_run_shown_and_newer_supersedes(self):
        vr.record_run(integration_key='accounting:xero', kind='live', run_date=date.today() - timedelta(days=3),
                      provider_version='v2', result='passed', user=self.admin)
        vr.record_run(integration_key='accounting:xero', kind='live', run_date=date.today(),
                      provider_version='v2', result='failed', user=self.admin)
        self.client.force_login(self.admin)
        html = self.client.get(reverse('integrations:validation_register')).content.decode()
        self.assertIn('Last run failed (live)', html)
        self.assertIn('2 runs recorded', html)
        self.assertEqual(html.count('data-validation-state="unverified"'), len(vr.catalogue_keys()) - 1)

    def test_permissions(self):
        url = reverse('integrations:validation_record')
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse('integrations:validation_register')).status_code, 200)
        self.assertNotIn('Record a run', self.client.get(reverse('integrations:validation_register')).content.decode().split('<h2')[0])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, post_data()).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse('integrations:validation_register')).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(ValidationRun.objects.count(), 0)

    def test_configurer_and_superuser_can_record_with_audit(self):
        for user in (self.configurer, self.admin):
            self.client.force_login(user)
            r = self.client.post(reverse('integrations:validation_record'), post_data())
            self.assertEqual(r.status_code, 302, r.content[:300])
        self.assertEqual(ValidationRun.objects.count(), 2)
        run = ValidationRun.objects.filter(recorded_by=self.configurer).get()
        self.assertEqual(run.recorded_by_name, 'vr-conf')
        log = AuditLog.objects.filter(object_type='integration_validation_run', object_id=run.pk).get()
        self.assertEqual(log.user, self.configurer)
        self.assertEqual(log.extra_data['integration'], 'rmm:tactical_rmm')

    def test_form_rejects_bad_input(self):
        self.client.force_login(self.admin)
        url = reverse('integrations:validation_record')
        bad = [post_data(key='rmm:nope'), post_data(provider_version=''),
               post_data(run_date=(date.today() + timedelta(days=2)).isoformat()),
               post_data(result='great'), post_data(evidence_url='javascript:alert(1)')]
        for data in bad:
            self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertEqual(ValidationRun.objects.count(), 0)

    def test_append_only(self):
        run = vr.record_run(integration_key='rmm:rem0te', kind='sandbox', run_date=date.today(),
                            provider_version='1', result='partial', user=self.admin)
        run.notes = 'edited'
        with self.assertRaises(AppendOnlyError):
            run.save()
        with self.assertRaises(AppendOnlyError):
            run.delete()
        with self.assertRaises(AppendOnlyError):
            ValidationRun.objects.all().delete()
        with self.assertRaises(AppendOnlyError):
            ValidationRun.objects.all().update(result='passed')
        run.refresh_from_db()
        self.assertEqual(run.notes, '')

    def test_run_survives_user_deletion_with_name(self):
        u = User.objects.create_user('vr-gone', 'g@x.test', 'pw')
        run = vr.record_run(integration_key='rmm:rem0te', kind='live', run_date=date.today(),
                            provider_version='1', result='passed', user=u)
        u.delete()
        run.refresh_from_db()
        self.assertIsNone(run.recorded_by)
        self.assertEqual(run.recorded_by_name, 'vr-gone')

    def test_integration_card_shows_label_then_latest_result(self):
        org = Organization.objects.create(name='Card Org', slug='card-org')
        RMMConnection.objects.create(organization=org, provider_type='tactical_rmm', name='Card RMM',
                                     base_url='https://rmm.example.test')
        self.client.force_login(self.admin)
        url = reverse('integrations:integration_list') + '?view=list'
        html = self.client.get(url).content.decode()
        self.assertIn('data-validation-state="unverified"', html)
        self.assertIn('Not verified', html)
        vr.record_run(integration_key='rmm:tactical_rmm', kind='sandbox', run_date=date.today(),
                      provider_version='0.1', result='passed', user=self.admin)
        html = self.client.get(url).content.decode()
        self.assertIn('data-validation-state="passed"', html)
        self.assertIn('Verified (sandbox)', html)
        self.assertIn(reverse('integrations:validation_register'), html)

    def test_management_command(self):
        out = StringIO()
        call_command('record_validation_run', '--integration', 'rmm:rem0te', '--kind', 'sandbox', '--provider-version', '9',
                     '--result', 'passed', '--by', 'ci', stdout=out)
        run = ValidationRun.objects.get()
        self.assertEqual((run.recorded_by, run.recorded_by_name), (None, 'ci'))
        self.assertTrue(AuditLog.objects.filter(object_type='integration_validation_run').exists())
        with self.assertRaises(CommandError):
            call_command('record_validation_run', '--integration', 'bogus', '--kind', 'live', '--provider-version', '1',
                         '--result', 'passed', '--by', 'ci', stdout=out)
        self.assertEqual(ValidationRun.objects.count(), 1)
