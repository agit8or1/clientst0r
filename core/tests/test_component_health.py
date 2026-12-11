"""System status shows component states from evidence only (117.98).

Never a default "healthy": a task that is merely enabled, a sync that never
ran or ran long ago, or a scheduler that stopped are shown as not checked,
stale or failing, with the time of the last real result.
"""
from datetime import timedelta

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import component_health
from core.models import Organization, ScheduledTask, SystemSetting

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]


def _by_key(rows):
    return {r['key']: r for r in rows}


class TaskStateTests(TestCase):

    def _task(self, **kw):
        defaults = dict(task_type='website_monitoring', enabled=True, interval_minutes=5)
        defaults.update(kw)
        return ScheduledTask.objects.create(**defaults)

    def test_enabled_but_never_run_is_not_checked(self):
        self.assertEqual(component_health.task_state(self._task())[0], 'not_checked')

    def test_recent_success_is_healthy(self):
        t = self._task(last_run_at=timezone.now() - timedelta(minutes=3), last_status='success')
        self.assertEqual(component_health.task_state(t)[0], 'healthy')

    def test_old_success_is_stale(self):
        t = self._task(last_run_at=timezone.now() - timedelta(hours=2), last_status='success')
        state, detail = component_health.task_state(t)
        self.assertEqual(state, 'stale')
        self.assertIn('every 5 min', detail)

    def test_failure_is_failing(self):
        t = self._task(last_run_at=timezone.now(), last_status='failed', last_error='boom')
        self.assertEqual(component_health.task_state(t), ('failing', 'boom'))

    def test_disabled_and_module_off(self):
        self.assertEqual(component_health.task_state(self._task(enabled=False))[0], 'disabled')
        s = SystemSetting.get_settings()
        s.monitoring_enabled = False
        s.save()
        t = ScheduledTask.objects.get(task_type='website_monitoring')
        t.enabled = True
        self.assertEqual(component_health.task_state(t)[0], 'disabled')


class ComponentTests(TestCase):

    def test_nothing_is_healthy_without_evidence(self):
        ScheduledTask.objects.all().delete()
        rows = _by_key(component_health.collect({'connected': True, 'engine': 'sqlite3'}))
        self.assertEqual(rows['web']['state'], 'healthy')        # served this request
        self.assertEqual(rows['database']['state'], 'healthy')   # queried on page load
        self.assertIsNotNone(rows['database']['checked_at'])
        self.assertEqual(rows['scheduler']['state'], 'not_checked')
        self.assertIsNone(rows['scheduler']['checked_at'])
        self.assertEqual(rows['monitor']['state'], 'not_configured')
        self.assertEqual(rows['psa_sync']['state'], 'not_configured')
        self.assertEqual(rows['rmm_sync']['state'], 'not_configured')
        self.assertEqual(rows['offhost_backup']['state'], 'not_configured')

    def test_database_failure_is_failing(self):
        rows = _by_key(component_health.collect({'connected': False, 'error': 'locked'}))
        self.assertEqual(rows['database']['state'], 'failing')

    def test_scheduler_stale_after_the_window(self):
        ScheduledTask.objects.all().delete()
        ScheduledTask.objects.create(task_type='update_check', enabled=True, interval_minutes=60,
                                     last_run_at=timezone.now() - timedelta(hours=3),
                                     last_status='success')
        row = _by_key(component_health.collect({'connected': True}))['scheduler']
        self.assertEqual(row['state'], 'stale')
        ScheduledTask.objects.update(last_run_at=timezone.now())
        self.assertEqual(_by_key(component_health.collect({'connected': True}))['scheduler']['state'],
                         'healthy')

    def test_psa_sync_states_follow_the_last_sync(self):
        from integrations.models import PSAConnection
        org = Organization.objects.create(name='Sync Co', slug='sync-co')
        conn = PSAConnection.objects.create(organization=org, provider_type='itflow', name='ITF',
                                            base_url='https://psa.example.com',
                                            sync_interval_minutes=60)

        def state():
            return _by_key(component_health.collect({'connected': True}))['psa_sync']

        self.assertEqual(state()['state'], 'not_checked')
        PSAConnection.objects.filter(pk=conn.pk).update(
            last_sync_at=timezone.now() - timedelta(minutes=10), last_sync_status='ok')
        row = state()
        self.assertEqual(row['state'], 'healthy')
        self.assertIsNotNone(row['checked_at'])
        PSAConnection.objects.filter(pk=conn.pk).update(
            last_sync_at=timezone.now() - timedelta(days=2))
        self.assertEqual(state()['state'], 'stale')
        PSAConnection.objects.filter(pk=conn.pk).update(
            last_sync_at=timezone.now(), last_sync_status='error', last_error='401')
        self.assertEqual(state()['state'], 'failing')
        PSAConnection.objects.filter(pk=conn.pk).update(sync_enabled=False)
        self.assertEqual(state()['state'], 'disabled')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SystemStatusPageTests(TestCase):

    def setUp(self):
        self.su = User.objects.create_superuser('ss-admin', 's@x.test', 'pw')
        self.client.force_login(self.su)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def test_page_shows_evidence_states_not_assumed_running(self):
        ScheduledTask.objects.all().delete()
        ScheduledTask.objects.create(task_type='website_monitoring', enabled=True,
                                     interval_minutes=5)
        resp = self.client.get(reverse('core:system_status'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('data-component="monitor" data-state="not_checked"', html)
        self.assertIn('data-component="scheduler" data-state="not_checked"', html)
        self.assertNotIn('Gunicorn: <span class="badge bg-success">Running', html)
        rows = _by_key(resp.context['components'])
        self.assertEqual(rows['monitor']['label'], 'Not checked')
        task = resp.context['tasks_status'][0]
        self.assertEqual(task['state'], 'not_checked')
