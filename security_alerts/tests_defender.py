"""84.5: Microsoft Defender for Endpoint polling connector and the bounded
vendor HTTP client. Every HTTP call is mocked with the response shapes from
Microsoft's published API documentation; nothing reaches a real tenant.
"""
import json
from datetime import timedelta
from unittest import mock
from urllib.parse import urlsplit

import requests
from django.contrib.contenttypes.models import ContentType
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from security_alerts.adapters import http
from security_alerts.adapters.defender import (
    DefenderForEndpoint,
    isolation_state_from_actions,
)
from security_alerts.models import SecurityAlert, SecurityVendorConnection

CREDS = json.dumps({'tenant_id': 'tenant-1', 'client_id': 'client-1', 'client_secret': 'very-secret-value'})


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.headers = headers or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakeVendor:
    """Answers requests.request by URL; records every call."""

    def __init__(self, alerts=(), actions=(), post=None, alert_pages=None):
        self.calls = []
        self.alerts = list(alerts)
        self.alert_pages = alert_pages
        self.actions = list(actions)
        self.post = post or FakeResponse(201, {'id': 'act-1', 'type': 'Isolate', 'status': 'Pending'})

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        parts = urlsplit(url)
        if parts.scheme != 'https':
            raise AssertionError('Expected HTTPS in Defender test')
        if parts.netloc.lower() == 'login.microsoftonline.com':
            return FakeResponse(200, {'token_type': 'Bearer', 'expires_in': 3599, 'access_token': 'tok-abc'})
        if parts.netloc.lower() != 'api.security.microsoft.com':
            raise AssertionError('Unexpected Defender test origin')
        if parts.path == '/api/alerts':
            if self.alert_pages is not None:
                return FakeResponse(200, {'value': self.alert_pages.pop(0)})
            return FakeResponse(200, {'@odata.context': 'x', 'value': self.alerts})
        if parts.path == '/api/machineactions':
            return FakeResponse(200, {'value': self.actions})
        if method == 'POST':
            return self.post if isinstance(self.post, FakeResponse) else self.post()
        return FakeResponse(404)

    def api_calls(self, needle):
        return [c for c in self.calls if needle in c[1]]


class DefenderOriginTests(SimpleTestCase):
    def test_rejects_unexpected_origins(self):
        fake = FakeVendor()
        for url in ('https://login.microsoftonline.com.example.org/token',
                    'https://login.microsoftonline.com@example.org/token',
                    'https://example.org/login.microsoftonline.com',
                    'https://example.org/api/alerts',
                    'http://api.security.microsoft.com/api/alerts'):
            with self.subTest(url=url), self.assertRaises(AssertionError):
                fake('POST', url)

    def test_query_cannot_override_the_api_route(self):
        fake = FakeVendor()
        login = 'https://login.microsoftonline.com/tenant/token'
        self.assertIn('access_token', fake('POST', login).json())
        alerts = 'https://api.security.microsoft.com/api/alerts?name=login.microsoftonline.com'
        self.assertEqual(fake('GET', alerts).json()['value'], [])


def defender_alert(alert_id='da637308392288907382_-880718168', severity='High', machine='12ee6dd8c8'):
    # Shape from learn.microsoft.com/defender-endpoint/api/get-alerts (shortened).
    return {'id': alert_id, 'incidentId': 7587, 'severity': severity, 'status': 'New',
            'title': "Suspicious 'Meterpreter' behavior was detected", 'description': 'Malware detected.',
            'alertCreationTime': '2026-12-20T10:53:48.7657932Z', 'lastUpdateTime': '2026-12-20T10:53:50.19Z',
            'machineId': machine, 'computerDnsName': 'temp123.corp.example', 'evidence': [{'big': 'x'}]}


def patch_http(fake):
    return mock.patch.multiple('security_alerts.adapters.http', _sleep=mock.Mock(),
                               requests=mock.Mock(request=fake, RequestException=requests.RequestException,
                                                  Timeout=requests.Timeout))


class _Conn(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Def Org', slug='def-84-5')
        self.conn = SecurityVendorConnection.objects.create(
            organization=self.org, name='Defender', provider='defender', category='edr',
            credentials_encrypted=CREDS, api_polling_enabled=True)
        self.adapter = DefenderForEndpoint()


class DefenderPollTests(_Conn):
    def test_polls_alerts_with_token_filter_and_normalizes(self):
        fake = FakeVendor(alerts=[defender_alert(), defender_alert('a2', 'Informational')])
        with patch_http(fake):
            out = self.adapter.poll_alerts(self.conn, since=timezone.now() - timedelta(hours=1))
        token_call = fake.api_calls('login.microsoftonline.com/tenant-1/oauth2/v2.0/token')[0]
        self.assertEqual(token_call[2]['data']['scope'], 'https://api.securitycenter.microsoft.com/.default')
        self.assertEqual(token_call[2]['data']['grant_type'], 'client_credentials')
        alert_call = fake.api_calls('https://api.security.microsoft.com/api/alerts')[0]
        self.assertIn('lastUpdateTime ge ', alert_call[2]['params']['$filter'])
        self.assertEqual(alert_call[2]['headers']['Authorization'], 'Bearer tok-abc')
        self.assertEqual(out[0]['external_id'], 'da637308392288907382_-880718168')
        self.assertEqual(out[0]['severity'], 'high')
        self.assertEqual(out[1]['severity'], 'info')
        self.assertEqual(out[0]['asset_hint'], 'temp123.corp.example')
        self.assertEqual(out[0]['raw_payload']['machineId'], '12ee6dd8c8')
        self.assertNotIn('evidence', out[0]['raw_payload'])

    def test_every_call_is_bounded_and_does_not_follow_redirects(self):
        fake = FakeVendor(alerts=[defender_alert()])
        with patch_http(fake):
            self.adapter.poll_alerts(self.conn)
        for _method, _url, kw in fake.calls:
            self.assertEqual(kw['timeout'], (http.CONNECT_TIMEOUT, http.READ_TIMEOUT))
            self.assertIs(kw['allow_redirects'], False)

    def test_pages_until_a_short_page(self):
        from security_alerts.adapters import defender as mod
        with mock.patch.object(mod, 'PAGE_SIZE', 2):
            fake = FakeVendor(alert_pages=[[defender_alert('p1'), defender_alert('p2')], [defender_alert('p3')]])
            with patch_http(fake):
                out = self.adapter.poll_alerts(self.conn)
        self.assertEqual([a['external_id'] for a in out], ['p1', 'p2', 'p3'])
        skips = [c[2]['params']['$skip'] for c in fake.api_calls('/api/alerts')]
        self.assertEqual(skips, [0, 2])

    def test_sync_stores_alerts_and_records_last_success(self):
        from integrations.models import IntegrationSyncHealth
        fake = FakeVendor(alerts=[defender_alert()])
        with patch_http(fake):
            result = self.adapter.sync(self.conn)
        self.assertTrue(result['ok'])
        self.assertEqual(SecurityAlert.objects.filter(connection=self.conn).count(), 1)
        row = IntegrationSyncHealth.objects.get(
            content_type=ContentType.objects.get_for_model(SecurityVendorConnection), object_id=self.conn.pk,
            kind='security')
        self.assertIsNotNone(row.last_success_at)
        self.assertIsNotNone(row.window_end_complete)

    def test_missing_credentials_fail_without_a_call(self):
        self.conn.credentials_encrypted = ''
        self.conn.save()
        fake = FakeVendor()
        with patch_http(fake):
            result = self.adapter.sync(self.conn)
        self.assertFalse(result['ok'])
        self.assertEqual(fake.calls, [])

    def test_auth_error_is_recorded_and_secret_redacted(self):
        def denied(method, url, **kw):
            return FakeResponse(401, {'error': 'very-secret-value'})
        with patch_http(denied):
            result = self.adapter.sync(self.conn)
        self.assertFalse(result['ok'])
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.last_sync_status, 'error')
        self.assertNotIn('very-secret-value', self.conn.last_error)

    def test_connection_test_reports_success_and_failure(self):
        with patch_http(FakeVendor(alerts=[])):
            self.assertTrue(self.adapter.test_connection(self.conn)['ok'])
        with patch_http(lambda m, u, **k: FakeResponse(403)):
            self.assertFalse(self.adapter.test_connection(self.conn)['ok'])

    def test_base_url_outside_microsoft_is_refused_before_any_call(self):
        self.conn.base_url = 'https://evil.example.com'
        self.conn.save()
        fake = FakeVendor(alerts=[defender_alert()])
        with patch_http(fake):
            result = self.adapter.sync(self.conn)
        self.assertFalse(result['ok'])
        self.assertEqual(fake.api_calls('evil.example.com'), [])


class VendorHttpRetryTests(TestCase):
    URL = 'https://api.security.microsoft.com/api/alerts'
    HOSTS = ('.security.microsoft.com',)

    def test_read_retries_transient_errors_with_backoff(self):
        answers = [FakeResponse(503), FakeResponse(429, headers={'Retry-After': '2'}), FakeResponse(200, {})]
        calls = []

        def fake(method, url, **kw):
            calls.append(url)
            return answers.pop(0)
        with patch_http(fake):
            resp = http.request('GET', self.URL, allowed_hosts=self.HOSTS, label='t')
            sleeps = [c.args[0] for c in http._sleep.call_args_list]
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_read_gives_up_after_bounded_attempts(self):
        calls = []

        def fake(method, url, **kw):
            calls.append(url)
            return FakeResponse(503)
        with patch_http(fake), self.assertRaises(http.VendorHTTPError):
            http.request('GET', self.URL, allowed_hosts=self.HOSTS, label='t')
        self.assertEqual(len(calls), http.MAX_READ_ATTEMPTS)

    def test_long_retry_after_is_raised_not_slept(self):
        with patch_http(lambda m, u, **k: FakeResponse(429, headers={'Retry-After': '600'})):
            with self.assertRaises(http.VendorHTTPError) as ctx:
                http.request('GET', self.URL, allowed_hosts=self.HOSTS, label='t')
            http._sleep.assert_not_called()
        self.assertEqual(ctx.exception.retry_after, 600)

    def test_write_with_5xx_is_ambiguous_and_never_resent(self):
        calls = []

        def fake(method, url, **kw):
            calls.append(url)
            return FakeResponse(503)
        with patch_http(fake), self.assertRaises(http.AmbiguousWrite):
            http.request('POST', self.URL, allowed_hosts=self.HOSTS, label='t', json={})
        self.assertEqual(len(calls), 1)

    def test_write_timeout_is_ambiguous(self):
        def fake(method, url, **kw):
            raise requests.Timeout('slow')
        with patch_http(fake), self.assertRaises(http.AmbiguousWrite):
            http.request('POST', self.URL, allowed_hosts=self.HOSTS, label='t', json={})

    def test_only_https_on_allowed_hosts(self):
        for url in ('http://api.security.microsoft.com/x', 'https://security.microsoft.com.evil.test/x',
                    'https://evil.test/x'):
            with self.assertRaises(http.HostNotAllowed):
                http.check_url(url, self.HOSTS)


class DefenderReadBackTests(TestCase):
    def test_state_from_newest_succeeded_isolation_action(self):
        rows = [
            {'id': 'old', 'type': 'Isolate', 'status': 'Succeeded', 'creationDateTimeUtc': '2026-12-01T00:00:00Z'},
            {'id': 'new', 'type': 'Unisolate', 'status': 'Succeeded', 'creationDateTimeUtc': '2026-12-02T00:00:00Z',
             'lastUpdateDateTimeUtc': '2026-12-02T00:01:00Z'},
            {'id': 'scan', 'type': 'RunAntiVirusScan', 'status': 'Succeeded',
             'creationDateTimeUtc': '2026-12-03T00:00:00Z'},
            {'id': 'p', 'type': 'Isolate', 'status': 'Pending', 'creationDateTimeUtc': '2026-12-04T00:00:00Z'},
        ]
        read = isolation_state_from_actions(rows)
        self.assertEqual(read['state'], 'not_isolated')
        self.assertEqual(read['action_id'], 'new')
        self.assertEqual(read['outcomes']['p'], 'pending')
        self.assertNotIn('scan', read['statuses'])

    def test_no_finished_action_is_unknown_never_isolated(self):
        read = isolation_state_from_actions([{'id': 'x', 'type': 'Isolate', 'status': 'Failed'}])
        self.assertEqual(read['state'], 'unknown')
        self.assertEqual(read['outcomes']['x'], 'failed')


class ConnectorDisabledByDefaultTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Off Org', slug='def-off')

    def _conn(self, **kw):
        return SecurityVendorConnection.objects.create(organization=self.org, name='d', provider='defender',
                                                       category='edr', credentials_encrypted=CREDS, **kw)

    def test_new_connection_polls_nothing_and_allows_no_endpoint_actions(self):
        conn = self._conn()
        self.assertFalse(conn.api_polling_enabled)
        self.assertFalse(conn.endpoint_actions_enabled)

    def test_scheduled_poller_skips_a_connection_with_polling_off(self):
        from django.core.management import call_command
        self._conn()
        fake = FakeVendor(alerts=[defender_alert()])
        with patch_http(fake):
            call_command('poll_security_alerts', stdout=mock.Mock())
        self.assertEqual(fake.calls, [])
        self.assertFalse(SecurityAlert.objects.exists())

    def test_scheduled_poller_polls_once_switched_on(self):
        from django.core.management import call_command
        self._conn(api_polling_enabled=True)
        with patch_http(FakeVendor(alerts=[defender_alert()])):
            call_command('poll_security_alerts', stdout=mock.Mock())
        self.assertEqual(SecurityAlert.objects.count(), 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PolledAndWebhookDedupeTests(_Conn):
    def test_webhook_then_poll_of_the_same_alert_stores_one(self):
        self.conn.require_signature = False
        self.conn.save()
        token, _secret = self.conn.issue_webhook_credentials()
        self.conn.save()
        body = defender_alert()
        resp = Client().post(reverse('security_alerts:webhook_receive', args=[token]), data=json.dumps(body),
                             content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(SecurityAlert.objects.filter(connection=self.conn).count(), 1)
        with patch_http(FakeVendor(alerts=[defender_alert()])):
            result = self.adapter.sync(self.conn)
        self.assertTrue(result['ok'])
        self.assertEqual(result['records_imported'], 0)
        self.assertEqual(SecurityAlert.objects.filter(connection=self.conn).count(), 1)

    def test_repeated_polls_store_each_alert_once(self):
        for _ in range(2):
            with patch_http(FakeVendor(alerts=[defender_alert(), defender_alert('b')])):
                self.adapter.sync(self.conn)
        self.assertEqual(SecurityAlert.objects.filter(connection=self.conn).count(), 2)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ConnectionListPollStateTests(_Conn):
    def test_stale_and_last_success_are_shown(self):
        from django.contrib.auth.models import User
        user = User.objects.create_superuser('def-admin', 'a@x.test', 'pw-Strong-123')
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        page = c.get(reverse('security_alerts:connection_list')).content.decode()
        self.assertIn('data-poll-state="stale"', page)   # polling on, never succeeded
        with patch_http(FakeVendor(alerts=[])):
            self.adapter.sync(self.conn)
        page = c.get(reverse('security_alerts:connection_list')).content.decode()
        self.assertIn('data-poll-state="current"', page)


class PollingOffIsAPushSourceTests(TestCase):
    """A vendor with an API adapter but polling switched off is monitored as a
    webhook (push) source, never dropped from monitoring health."""

    def test_defender_with_polling_off_is_listed_as_push(self):
        from events import source_health_store as store
        org = Organization.objects.create(name='Push Org', slug='def-push')
        SecurityVendorConnection.objects.create(organization=org, name='Defender push', provider='defender',
                                                category='edr')
        recs = store.gather({org.pk}, kinds=('push',))
        self.assertEqual({r['name'] for r in recs}, {'Defender push'})
        self.assertEqual(recs[0]['health'], 'unknown')
