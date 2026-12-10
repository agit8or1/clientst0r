"""63.21 Integration health page: stored status only (no provider called while
rendering), last failure kept after a later success, duplicates and unmatched
counts, permission-gated and audited Retry now, system warning and the
dashboard Needs attention line."""
import dataclasses
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from integrations import health, health_overview
from integrations.models import IntegrationSyncHealth, RMMConnection, RMMDevice
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def make_staff(username, **flags):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    role = RoleTemplate.objects.create(name=f'role {username}', **flags)
    profile = user.profile
    profile.global_role_template = role
    profile.save()
    return user


def make_rmm(org, name='Tactical Acme', **kw):
    conn = RMMConnection.objects.create(organization=org, provider_type='tactical_rmm', name=name,
                                        base_url='https://rmm.example.test', **kw)
    conn.set_credentials({'api_key': 'SECRET-KEY-1234'})
    conn.save()
    return conn


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, INTEGRATION_RETRY_INLINE=True)
class IntegrationHealthTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Health', slug='acme-health')
        cls.admin = User.objects.create_superuser('health-admin', 'a@x.test', 'pw')
        cls.viewer = make_staff('health-viewer', integrations_view=True)
        cls.syncer = make_staff('health-syncer', integrations_view=True, integrations_sync=True)

    def setUp(self):
        cache.clear()
        self.conn = make_rmm(self.org)

    def test_last_failure_survives_a_later_success(self):
        health.record_sync(self.conn, 'rmm', status='error', error='401 Unauthorized api_key=SECRET-KEY-1234')
        row = IntegrationSyncHealth.objects.get(object_id=self.conn.pk, kind='rmm')
        failed_at = row.last_failure_at
        self.assertIsNotNone(failed_at)
        self.assertNotIn('SECRET-KEY-1234', row.last_failure_error)
        health.record_sync(self.conn, 'rmm', status='success', updated=3)
        row.refresh_from_db()
        self.assertEqual(row.status, 'success')
        self.assertEqual(row.last_failure_at, failed_at)
        self.assertIn('401', row.last_failure_error)

    def test_page_reads_stored_status_and_counts(self):
        health.record_sync(self.conn, 'rmm', status='error', error='Connection refused')
        for i, serial in enumerate(('SN1', 'SN1', 'SN2')):
            RMMDevice.objects.create(connection=self.conn, organization=self.org, external_id=f'd{i}',
                                     device_name=f'PC{i}', serial_number=serial)
        RMMDevice.objects.create(connection=self.conn, organization=self.org, external_id='u1', device_name='LOST',
                                 ownership_status=RMMDevice.OWNERSHIP_UNRESOLVED)
        self.client.force_login(self.admin)
        with mock.patch('integrations.sync.RMMSync.sync_all', side_effect=AssertionError('provider called')):
            r = self.client.get(reverse('integrations:health'))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Tactical Acme', html)
        self.assertIn('Failing', html)
        self.assertIn('Connection refused', html)
        self.assertIn('2 share a serial number', html)
        self.assertIn('1 to review', html)
        self.assertIn('Retry now', html)

    def test_stale_success_is_not_shown_as_current(self):
        health.record_sync(self.conn, 'rmm', status='success', when=timezone.now() - timedelta(days=5))
        req = RequestFactory().get('/')
        req.user, req.current_organization = self.admin, None
        row = next(r for r in health_overview.collect(req) if r.source == 'rmm')
        self.assertEqual(row.state, 'stale')
        self.assertEqual(row.state_label, 'Stale')

    def test_view_only_user_cannot_retry(self):
        self.client.force_login(self.viewer)
        html = self.client.get(reverse('integrations:health')).content.decode()
        self.assertIn('Tactical Acme', html)
        self.assertNotIn('Retry now', html)
        with mock.patch('integrations.health_overview._retry_rmm') as run:
            r = self.client.post(reverse('integrations:health_retry', args=['rmm', self.conn.pk]))
        self.assertEqual(r.status_code, 302)
        run.assert_not_called()
        self.assertFalse(AuditLog.objects.filter(object_type='integration_retry').exists())

    def test_retry_runs_once_and_is_audited(self):
        self.client.force_login(self.syncer)
        source = health_overview.SOURCES_BY_KEY['rmm']
        patched = mock.patch.dict(health_overview.SOURCES_BY_KEY, {'rmm': dataclasses.replace(
            source, retry=lambda c: (True, 'synced 3 devices'))})
        with patched, self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse('integrations:health_retry', args=['rmm', self.conn.pk]))
        self.assertEqual(r.status_code, 302)
        entries = list(AuditLog.objects.filter(object_type='integration_retry').order_by('pk'))
        self.assertEqual(len(entries), 2)
        self.assertIn('Retry requested', entries[0].description)
        self.assertIn('finished: synced 3 devices', entries[1].description)
        self.assertEqual(entries[0].user, self.syncer)
        # The lock is released after the run; a second request while one runs is refused.
        cache.add(health_overview._lock_key('rmm', self.conn.pk), 1, 60)
        req = RequestFactory().post('/')
        req.user, req.current_organization = self.syncer, None
        with patched, self.assertRaises(health_overview.RetryRefused):
            health_overview.request_retry(req, 'rmm', self.conn.pk)

    def test_other_customer_connection_is_404_inside_a_customer(self):
        other = Organization.objects.create(name='Other Health', slug='other-health')
        conn = make_rmm(other, name='Other RMM')
        req = RequestFactory().post('/')
        req.user, req.current_organization = self.syncer, self.org
        with self.assertRaises(LookupError):
            health_overview.request_retry(req, 'rmm', conn.pk)

    def test_customer_user_refused(self):
        u = User.objects.create_user('health-cust', 'c@x.test', 'pw')
        self.client.force_login(u)
        self.assertEqual(self.client.get(reverse('integrations:health')).status_code, 403)

    def test_system_warning_and_needs_attention_link(self):
        health.record_sync(self.conn, 'rmm', status='error', error='timed out')
        from core.system_warnings import collect_system_warnings
        w = [x for x in collect_system_warnings(min_severity='info') if x['category'] == 'integration']
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]['action_url'], reverse('integrations:health'))
        from core.dashboard_attention import _integrations_failing
        req = RequestFactory().get('/')
        req.user = self.syncer
        self.assertEqual(_integrations_failing(req, None)['count'], 1)
        req.user = self.viewer
        self.assertIsNone(_integrations_failing(req, None))

    def test_integrations_page_links_health(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse('integrations:integration_list')).content.decode()
        self.assertIn(reverse('integrations:health'), html)
