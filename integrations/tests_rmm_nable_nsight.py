"""63.28: N-able N-sight provider (Data Extraction API). No N-sight server is
called: the XML answers are built from the element names in N-able's
developer documentation (list_clients, list_sites, list_servers,
list_workstations, list_failing_checks). The vendor takes the API key in the
query string; these tests check it never reaches a log line, an error, a
stored URL or a redirect."""
import logging
from unittest import mock

import requests
from django.test import TestCase

from core.models import Organization

from .health import redact_for
from .models import RMMAlert, RMMConnection, RMMDevice
from .providers.base import AuthenticationError, ProviderError, RateLimitError
from .providers.rmm import RMM_PROVIDER_REGISTRY, get_rmm_provider
from .providers.rmm.nable_nsight import NableNsightProvider
from .sync import RMMSync

KEY = 'nsight-test-key'


def result(body, status='OK'):
    return (f'<?xml version="1.0" encoding="UTF-8"?><result created="2026-12-16T10:00:00+00:00" host="SERVER" '
            f'status="{status}">{body}</result>').encode()


CLIENTS = result('<items><client><name><![CDATA[Acme Dental]]></name><clientid>11</clientid>'
                 '<view_dashboard>0</view_dashboard><timezone/><server_count>1</server_count>'
                 '<workstation_count>1</workstation_count></client></items>')
SITES = result('<items><site><siteid>21</siteid><name><![CDATA[Main office]]></name>'
               '<connection_ok>1</connection_ok><creation_date>2020-01-01</creation_date>'
               '<primary_router/><secondary_router/></site></items>')
SERVERS = result('<items><server><guid>g-1</guid><name><![CDATA[DC01]]></name><description/>'
                 '<user>CORP\\admin</user><domain>corp</domain><manufacturer>Dell Inc.</manufacturer>'
                 '<model>PowerEdge R650</model><ip>10.0.0.5</ip><external_ip>203.0.113.5</external_ip>'
                 '<mac1>00:11:22:33:44:55</mac1><mac2/><mac3/><os>Microsoft Windows Server 2022</os>'
                 '<os_details>Windows Server 2022 Standard (20348)</os_details><serverid>1201</serverid>'
                 '<online>1</online><utc_time_247>2026-12-16 09:58:00</utc_time_247>'
                 '<wins_name>DC01</wins_name><device_serial>SRV-SN-1</device_serial>'
                 '<last_scan_time>2026-12-15 02:00:00</last_scan_time></server></items>')
WORKSTATIONS = result('<items><workstation><guid>g-2</guid><name><![CDATA[Front desk]]></name>'
                      '<manufacturer>Lenovo</manufacturer><model>ThinkPad T14</model><ip>10.0.0.20</ip>'
                      '<mac1>AA:BB:CC:DD:EE:FF</mac1><os>Microsoft Windows 11 Pro</os>'
                      '<workstationid>1302</workstationid><online>0</online><utc_time_247/>'
                      '<dsc_utc_time>2026-12-15 08:00:00</dsc_utc_time><wins_name>FRONTDESK</wins_name>'
                      '<chassis_type>10</chassis_type><device_serial>WS-SN-2</device_serial></workstation>'
                      '</items>')
FAILING = result('<items><client><clientid>11</clientid><name>Acme Dental</name><site><siteid>21</siteid>'
                 '<name>Main office</name><workstations><workstation><id>1302</id><name>Front desk</name>'
                 '<offline><description>Offline</description><startdate>2026-12-15</startdate>'
                 '<starttime>18:00:00</starttime></offline><failed_checks/></workstation></workstations>'
                 '<servers><server><id>1201</id><name>DC01</name><failed_checks><check><checkid>9001</checkid>'
                 '<check_type>1001</check_type><dsc_247>1</dsc_247><description>Disk Space Check - C:</description>'
                 '<date>2026-12-16</date><time>09:30:00</time><formatted_output>5% free</formatted_output>'
                 '<checkstatus>testerror</checkstatus><startdate>2026-12-16</startdate><starttime>09:00:00'
                 '</starttime></check><check><checkid>9002</checkid><dsc_247>2</dsc_247>'
                 '<description>Backup Check</description><date>2026-12-16</date><time>03:00:00</time>'
                 '<formatted_output/></check></failed_checks></server></servers></site></client></items>')

ROUTES = {'list_clients': CLIENTS, 'list_sites': SITES, 'list_servers': SERVERS,
          'list_workstations': WORKSTATIONS, 'list_failing_checks': FAILING}


class Resp:
    def __init__(self, status=200, content=b''):
        self.status_code = status
        self.content = content


def make_conn(org, **over):
    fields = dict(organization=org, provider_type='nable_nsight', name='N-sight',
                  base_url='https://www.systemmonitor.us', customer_scope=RMMConnection.CUSTOMER_SCOPE_SINGLE,
                  sync_software=False, map_to_assets=False)
    fields.update(over)
    conn = RMMConnection.objects.create(**fields)
    conn.set_credentials({'api_key': KEY})
    conn.save()
    return conn


def router(routes=None, calls=None):
    routes = routes or ROUTES

    def get(url, params=None, **kw):
        if calls is not None:
            calls.append((url, dict(params or {}), kw))
        answer = routes[params['service']]
        return answer if isinstance(answer, Resp) else Resp(200, answer)
    return get


class _Case(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Acme Dental', slug='acme-dental')
        self.conn = make_conn(self.org)
        patcher = mock.patch.object(NableNsightProvider, 'MIN_INTERVAL_SECONDS', 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def provider(self, get):
        p = get_rmm_provider(self.conn)
        p.session.get = mock.Mock(side_effect=get)
        return p


class NsightRequestTests(_Case):
    def test_registered(self):
        self.assertIs(RMM_PROVIDER_REGISTRY['nable_nsight'], NableNsightProvider)

    def test_key_only_in_query_and_never_redirected(self):
        calls = []
        p = self.provider(router(calls=calls))
        self.assertTrue(p.test_connection())
        url, params, kw = calls[0]
        self.assertEqual(url, 'https://www.systemmonitor.us/api/')
        self.assertNotIn(KEY, url)
        self.assertEqual(params, {'apikey': KEY, 'service': 'list_clients'})
        self.assertFalse(kw['allow_redirects'])
        self.assertNotIn(KEY, str(kw['headers']))
        self.assertNotIn(KEY, self.conn.base_url)

    def test_redirect_is_refused(self):
        p = self.provider(router({'list_clients': Resp(302)}))
        with self.assertRaises(ProviderError) as ctx:
            p._call('list_clients')
        self.assertIn('redirect', str(ctx.exception))

    def test_missing_key_fails_closed(self):
        self.conn.set_credentials({})
        self.conn.save()
        p = self.provider(router())
        with self.assertRaises(AuthenticationError):
            p._call('list_clients')
        p.session.get.assert_not_called()

    def test_vendor_error_document_is_scrubbed(self):
        body = result(f'<error><errorcode>1</errorcode><message>Invalid API key {KEY} '
                      f'(apikey={KEY})</message></error>', status='FAIL')
        p = self.provider(router({'list_clients': Resp(200, body)}))
        with self.assertRaises(AuthenticationError) as ctx:
            p._call('list_clients')
        self.assertNotIn(KEY, str(ctx.exception))
        self.assertIn('Invalid API key', str(ctx.exception))

    def test_other_vendor_error_is_provider_error(self):
        body = result('<error><message>Service temporarily unavailable</message></error>', status='FAIL')
        p = self.provider(router({'list_clients': Resp(200, body)}))
        with self.assertRaises(ProviderError) as ctx:
            p._call('list_clients')
        self.assertNotIsInstance(ctx.exception, AuthenticationError)

    def test_http_401_429_and_500(self):
        for status, exc in ((401, AuthenticationError), (403, AuthenticationError), (429, RateLimitError),
                            (500, ProviderError)):
            with self.subTest(status=status):
                p = self.provider(router({'list_clients': Resp(status)}))
                with self.assertRaises(exc):
                    p._call('list_clients')

    def test_session_retries_429_with_backoff(self):
        p = get_rmm_provider(self.conn)
        retry = p.session.get_adapter('https://www.systemmonitor.us').max_retries
        self.assertIn(429, retry.status_forcelist)
        self.assertGreater(retry.backoff_factor, 0)
        self.assertLessEqual(retry.total, 3)

    def test_malformed_xml(self):
        for content in (b'<result status="OK"><items>', b'{"json": true}', b'',
                        b'<!DOCTYPE x [<!ENTITY a "b">]><result status="OK">&a;</result>'):
            with self.subTest(content=content[:20]):
                p = self.provider(router({'list_clients': Resp(200, content)}))
                with self.assertRaises(ProviderError):
                    p._call('list_clients')

    def test_transport_errors_never_quote_the_url(self):
        leaked = f'HTTPSConnectionPool: Max retries exceeded with url: /api/?apikey={KEY}&service=list_clients'
        for error in (requests.exceptions.ConnectionError(leaked), requests.exceptions.Timeout(leaked),
                      requests.exceptions.RetryError(leaked)):
            with self.subTest(error=type(error).__name__):
                def boom(url, params=None, **kw):
                    raise error
                p = self.provider(boom)
                with self.assertLogs('integrations', level='ERROR') as logs:
                    with self.assertRaises(ProviderError) as ctx:
                        p._call('list_clients')
                    self.assertFalse(p.test_connection())
                self.assertNotIn(KEY, str(ctx.exception))
                self.assertIsNone(ctx.exception.__cause__)
                self.assertNotIn(KEY, '\n'.join(logs.output))

    def test_urllib3_debug_line_is_masked(self):
        with self.assertLogs('urllib3.connectionpool', level='DEBUG') as logs:
            logging.getLogger('urllib3.connectionpool').debug(
                '%s://%s:%s "%s %s %s" %s %s', 'https', 'www.systemmonitor.us', 443, 'GET',
                f'/api/?apikey={KEY}&service=list_clients', 'HTTP/1.1', 200, None)
        self.assertNotIn(KEY, '\n'.join(logs.output))
        self.assertIn('apikey=***', '\n'.join(logs.output))

    def test_pacing_keeps_under_sixty_calls_a_minute(self):
        p = self.provider(router())
        with mock.patch.object(NableNsightProvider, 'MIN_INTERVAL_SECONDS', 1.0), \
                mock.patch('integrations.providers.rmm.nable_nsight.time.sleep') as sleep:
            p._call('list_clients')
            p._call('list_clients')
        self.assertTrue(sleep.called)
        self.assertLessEqual(sleep.call_args.args[0], 1.0)

    def test_interactive_test_connection_has_a_short_timeout(self):
        calls = []
        p = self.provider(router(calls=calls))
        p.test_connection()
        connect, read = calls[0][2]['timeout']
        self.assertLessEqual(connect, 5)
        self.assertLessEqual(read, 10)


class NsightDeviceTests(_Case):
    def test_clients_sites_servers_and_workstations(self):
        calls = []
        devices = self.provider(router(calls=calls)).list_devices()
        self.assertEqual([c[1]['service'] for c in calls],
                         ['list_clients', 'list_sites', 'list_servers', 'list_workstations'])
        self.assertEqual(calls[1][1]['clientid'], '11')
        self.assertEqual(calls[2][1]['siteid'], '21')
        server, laptop = devices
        self.assertEqual(server['external_id'], '1201')
        self.assertEqual(server['device_type'], 'server')
        self.assertEqual(server['os_type'], 'windows')
        self.assertEqual(server['os_version'], 'Windows Server 2022 Standard (20348)')
        self.assertEqual((server['manufacturer'], server['model'], server['serial_number']),
                         ('Dell Inc.', 'PowerEdge R650', 'SRV-SN-1'))
        self.assertEqual((server['ip_address'], server['mac_address']), ('10.0.0.5', '00:11:22:33:44:55'))
        self.assertTrue(server['is_online'])
        self.assertEqual(server['last_seen'].isoformat(), '2026-12-16T09:58:00+00:00')
        self.assertEqual((server['client_id'], server['client_name'], server['site_id'], server['site_name']),
                         ('11', 'Acme Dental', '21', 'Main office'))
        self.assertEqual(laptop['external_id'], '1302')
        self.assertEqual(laptop['device_type'], 'laptop')
        self.assertEqual(laptop['hostname'], 'FRONTDESK')
        self.assertFalse(laptop['is_online'])
        self.assertEqual(laptop['last_seen'].isoformat(), '2026-12-15T08:00:00+00:00')

    def test_device_workspace_field_map(self):
        from types import SimpleNamespace
        from . import rmm_fields
        raw = {'user': 'CORP\\jo', 'agent_version': '10.13.1', 'last_boot_time': '1765872000',
               'ip': '10.0.0.5', 'external_ip': '203.0.113.5'}
        f = rmm_fields.facts(SimpleNamespace(connection=self.conn, raw_data=raw))
        self.assertEqual((f['logged_in'], f['agent_version'], f['public_ip']), ('CORP\\jo', '10.13.1', '203.0.113.5'))
        self.assertEqual(f['ips'], ['10.0.0.5'])
        self.assertIsNotNone(f['last_boot'])
        self.assertIn('reboot', f['unsupported'])

    def test_a_failing_site_call_fails_the_listing(self):
        routes = dict(ROUTES, list_workstations=Resp(500))
        with self.assertRaises(ProviderError):
            self.provider(router(routes)).list_devices()


class NsightAlertTests(_Case):
    def test_failing_checks_and_offline_state(self):
        calls = []
        alerts = self.provider(router(calls=calls)).list_alerts()
        self.assertEqual(calls[-1][1], {'apikey': KEY, 'service': 'list_failing_checks', 'clientid': '11'})
        by_id = {a['external_id']: a for a in alerts}
        self.assertEqual(set(by_id), {'offline-1302', 'check-9001', 'check-9002'})
        disk = by_id['check-9001']
        self.assertEqual((disk['device_id'], disk['severity'], disk['alert_type']), ('1201', 'error', '24x7 check'))
        self.assertEqual(disk['message'], 'Disk Space Check - C:: 5% free')
        self.assertEqual(disk['triggered_at'].isoformat(), '2026-12-16T09:30:00+00:00')
        self.assertEqual(by_id['check-9002']['severity'], 'warning')
        self.assertEqual(by_id['offline-1302']['device_id'], '1302')
        self.assertEqual(by_id['offline-1302']['severity'], 'warning')
        self.assertTrue(all(a['status'] == 'active' for a in alerts))

    def test_device_filter_and_resolved(self):
        p = self.provider(router())
        self.assertEqual({a['device_id'] for a in p.list_alerts(device_id='1201')}, {'1201'})
        p.session.get.reset_mock()
        self.assertEqual(p.list_alerts(status='resolved'), [])
        p.session.get.assert_not_called()


class NsightSyncTests(_Case):
    def test_sync_refresh_and_no_key_in_logs_or_storage(self):
        with mock.patch('requests.Session.get', side_effect=router()), \
                self.assertLogs('integrations', level='DEBUG') as logs:
            stats = RMMSync(self.conn).sync_all()
        self.assertEqual(stats['devices']['created'], 2)
        self.assertEqual(stats['alerts']['created'], 3)
        server = RMMDevice.objects.get(connection=self.conn, external_id='1201')
        self.assertEqual(RMMAlert.objects.filter(device=server).count(), 2)
        self.assertNotIn(KEY, '\n'.join(logs.output))
        self.assertNotIn(KEY, str(server.raw_data))
        self.conn.refresh_from_db()
        self.assertNotIn(KEY, self.conn.base_url)
        self.assertNotIn(KEY, self.conn.last_error or '')

        # Single-device refresh reads the device's site again.
        calls = []
        p = self.provider(router(calls=calls))
        d = p.get_device('1302')
        self.assertEqual(d['external_id'], '1302')
        self.assertEqual([c[1]['service'] for c in calls], ['list_servers', 'list_workstations'])
        self.assertEqual(calls[0][1]['siteid'], '21')
        with self.assertRaises(ProviderError):
            p.get_device('unknown')

    def test_failed_sync_error_has_no_key(self):
        leaked = f'Max retries exceeded with url: /api/?apikey={KEY}&service=list_clients'

        def boom(url, params=None, **kw):
            raise requests.exceptions.ConnectionError(leaked)
        with mock.patch('requests.Session.get', side_effect=boom):
            with self.assertRaises(Exception):
                RMMSync(self.conn).sync_all()
        self.conn.refresh_from_db()
        self.assertNotIn(KEY, self.conn.last_error or '')
        self.assertNotIn(KEY, redact_for(self.conn, leaked))
