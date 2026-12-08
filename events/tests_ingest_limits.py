"""Per-connection webhook rate limits (82.3) and the correlation, automation
and AI analysis module switches (82.6)."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from security_alerts.models import (
    RemediationPlaybook, RemediationPlaybookStep, SecurityAlert, SecurityAlertRule, SecurityVendorConnection,
    SIEMWebhookEndpoint, _correlate_alert_to_incident,
)

from . import ingest_limits as IL
from . import models as M
from . import switches


def _set(**kw):
    s = M.EventSettings.get()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()


class LimiterTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='IL A', slug='il-a')

    def test_counts_until_limit_then_refuses_with_retry(self):
        _set(push_rate_limit_per_minute=2)
        now = timezone.now().replace(second=10)
        self.assertEqual(IL.allow('k:1', 'K', self.org, now=now), (True, 0))
        self.assertEqual(IL.allow('k:1', 'K', self.org, now=now), (True, 0))
        ok, retry = IL.allow('k:1', 'K', self.org, now=now)
        self.assertFalse(ok)
        self.assertTrue(1 <= retry <= 61)
        row = M.IngestRate.objects.get(key='k:1')
        self.assertEqual((row.accepted_total, row.throttled_total), (2, 1))
        self.assertIsNotNone(row.last_throttled_at)

    def test_new_window_resets_and_connections_are_separate(self):
        _set(push_rate_limit_per_minute=1)
        now = timezone.now().replace(second=5)
        self.assertTrue(IL.allow('k:1', now=now)[0])
        self.assertFalse(IL.allow('k:1', now=now)[0])
        self.assertTrue(IL.allow('k:2', now=now)[0])
        self.assertTrue(IL.allow('k:1', now=now + timedelta(minutes=1))[0])

    def test_zero_means_no_limit(self):
        _set(push_rate_limit_per_minute=0)
        for _ in range(5):
            self.assertTrue(IL.allow('k:1')[0])
        self.assertFalse(M.IngestRate.objects.exists())

    def test_counter_failure_lets_delivery_through(self):
        from django.db import DatabaseError
        _set(push_rate_limit_per_minute=1)
        with mock.patch.object(M.IngestRate.objects, 'select_for_update', side_effect=DatabaseError):
            self.assertEqual(IL.allow('k:1'), (True, 0))


@override_settings(SECURE_SSL_REDIRECT=False)
class WebhookThrottleTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='IL W', slug='il-w')
        self.conn = SecurityVendorConnection.objects.create(organization=self.org, name='EDR', provider='defender',
                                                            category='edr', require_signature=False)
        _set(push_rate_limit_per_minute=1, correlation_enabled=False, automation_enabled=False)

    def post(self, ext):
        return Client().post(f'/security/webhook/{self.conn.issued_webhook_token}/',
                             data=f'{{"id":"{ext}","title":"t"}}', content_type='application/json')

    def test_over_limit_is_429_and_not_stored_then_retry_is_accepted(self):
        self.assertEqual(self.post('e1').status_code, 200)
        r = self.post('e2')
        self.assertEqual(r.status_code, 429)
        self.assertTrue(int(r['Retry-After']) >= 1)
        self.assertFalse(SecurityAlert.objects.filter(external_id='e2').exists())
        self.assertEqual(M.IngestRate.objects.get(key=f'security_vendor:{self.conn.pk}').throttled_total, 1)
        # The refused delivery took no replay claim: the same body retried in
        # the next window is stored (deferred, not dropped).
        M.IngestRate.objects.update(window_start=timezone.now() - timedelta(minutes=2))
        self.assertEqual(self.post('e2').status_code, 200)
        self.assertTrue(SecurityAlert.objects.filter(external_id='e2').exists())

    def test_unknown_token_does_not_spend_the_budget(self):
        for _ in range(3):
            self.assertEqual(Client().post('/security/webhook/bogus/', data='{}',
                                           content_type='application/json').status_code, 404)
        self.assertFalse(M.IngestRate.objects.exists())
        self.assertEqual(self.post('e1').status_code, 200)

    def test_siem_endpoint_is_limited_too(self):
        ep = SIEMWebhookEndpoint.objects.create(organization=self.org, name='SIEM', expected_format='cef',
                                                require_hmac=False)
        url = f'/security/siem/webhook/{ep.issued_token}/'
        line = 'CEF:0|Vendor|Prod|1|100|Name|5|src=10.0.0.1'
        self.assertNotEqual(Client().post(url, data=line, content_type='text/plain').status_code, 429)
        self.assertEqual(Client().post(url, data=line + ' x', content_type='text/plain').status_code, 429)


class SwitchTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='SW A', slug='sw-a')
        self.conn = SecurityVendorConnection.objects.create(organization=self.org, name='c', provider='defender',
                                                            category='edr')

    def alert(self, ext):
        return SecurityAlert.objects.create(connection=self.conn, organization=self.org, external_id=ext,
                                            severity='critical', title='a', asset_hint='host-1')

    def test_defaults_on(self):
        for name in switches.SWITCHES:
            self.assertTrue(switches.enabled(name))
        with self.assertRaises(ValueError):
            switches.enabled('nope')

    def test_correlation_off_opens_no_incident(self):
        _set(correlation_enabled=False)
        self.assertIsNone(_correlate_alert_to_incident(self.alert('c1')))
        _set(correlation_enabled=True)
        self.assertIsNotNone(_correlate_alert_to_incident(self.alert('c2')))

    def test_correlation_off_clears_event_group(self):
        _set(correlation_enabled=False)
        from . import projection
        a = self.alert('c3')
        projection.project(M.SOURCE_SECURITY, a.pk)
        self.assertEqual(M.OperationalEvent.objects.get(source=M.SOURCE_SECURITY, source_id=a.pk)
                         .correlation_group, '')

    def test_automation_off_creates_no_ticket(self):
        from security_alerts.adapters.base import _maybe_auto_ticket
        SecurityAlertRule.objects.create(organization=self.org, name='all')
        _set(automation_enabled=False)
        a = self.alert('t1')
        _maybe_auto_ticket(a)
        a.refresh_from_db()
        self.assertIsNone(a.auto_ticket)

    def test_automation_off_suggests_auto_run_playbook_instead(self):
        pb = RemediationPlaybook.objects.create(organization=self.org, name='Mail SOC', auto_run=True)
        RemediationPlaybookStep.objects.create(playbook=pb, order=10, action='send_email',
                                               config={'to': 'soc@example.com'})
        _set(automation_enabled=False)
        inc = _correlate_alert_to_incident(self.alert('p1'))
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(inc.events.filter(kind='playbook_suggested').exists())
        self.assertFalse(inc.events.filter(kind='playbook_action').exists())

    def test_ai_analysis_off_refuses_even_with_ai_on(self):
        from security_alerts.ai_summarizer import summarize_incident
        inc = _correlate_alert_to_incident(self.alert('ai1'))
        _set(ai_analysis_enabled=False)
        with mock.patch('security_alerts.ai_summarizer.is_ai_enabled', return_value=True), \
                mock.patch('security_alerts.ai_summarizer._provider_call') as call:
            out = summarize_incident(inc)
        self.assertFalse(out['enabled'])
        call.assert_not_called()

    def test_unreadable_settings_keep_default(self):
        with mock.patch.object(M.EventSettings, 'get', side_effect=RuntimeError):
            self.assertTrue(switches.enabled(switches.CORRELATION))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ModuleSettingsViewTests(TestCase):
    def _tech(self, name, **flags):
        role = RoleTemplate.objects.create(name=f'role {name}', **flags)
        user = _make_msp_tech(User.objects.create_user(name, password='pw'))
        user.profile.global_role_template = role
        user.profile.save()
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def post(self, c, **extra):
        data = {'action': 'modules', 'correlation_enabled': '1', 'push_rate_limit_per_minute': '100'}
        data.update(extra)
        return c.post('/security/events/ingestion/', data)

    def test_viewer_cannot_change_switches(self):
        c = self._tech('mod-viewer', events_view=True)
        self.assertEqual(self.post(c).status_code, 403)
        self.assertTrue(M.EventSettings.get().automation_enabled)

    def test_admin_changes_switches_with_audit(self):
        c = self._tech('mod-admin', events_view=True, events_manage_ingestion=True)
        self.assertEqual(self.post(c).status_code, 302)
        s = M.EventSettings.get()
        self.assertEqual((s.correlation_enabled, s.automation_enabled, s.ai_analysis_enabled,
                          s.push_rate_limit_per_minute), (True, False, False, 100))
        log = AuditLog.objects.get(description='Changed security module switches')
        self.assertFalse(log.extra_data['after']['automation_enabled'])
        self.assertTrue(log.extra_data['before']['automation_enabled'])

    def test_bad_limit_refused(self):
        c = self._tech('mod-admin2', events_view=True, events_manage_ingestion=True)
        self.post(c, push_rate_limit_per_minute='-5')
        self.assertEqual(M.EventSettings.get().push_rate_limit_per_minute, 600)
        self.assertTrue(M.EventSettings.get().automation_enabled)

    def test_page_lists_only_customers_in_reach(self):
        a = Organization.objects.create(name='Mod A', slug='mod-a')
        b = Organization.objects.create(name='Mod B', slug='mod-b')
        now = timezone.now()
        M.IngestRate.objects.create(key='siem:1', label='Visible conn', organization=a, window_start=now)
        M.IngestRate.objects.create(key='siem:2', label='Hidden conn', organization=b, window_start=now)
        c = self._tech('mod-all', events_view=True)
        body = c.get('/security/events/ingestion/').content.decode()
        self.assertIn('Visible conn', body)
        self.assertIn('Hidden conn', body)
        with mock.patch('events.views.orgs_with_perm', return_value={a.pk}):
            body = c.get('/security/events/ingestion/').content.decode()
        self.assertIn('Visible conn', body)
        self.assertNotIn('Hidden conn', body)
