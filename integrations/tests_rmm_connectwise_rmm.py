"""63.30: ConnectWise RMM (Asio platform) provider. Fixtures follow the
platform's OpenAPI document (endpoint list, endpoint details, companies,
sites, token) and the heartbeat shape used by public partner clients. No
ConnectWise tenant is called: the token route and the API are mocked."""
from unittest import mock

import requests
from django.test import TestCase

from core.models import Organization

from .models import RMMConnection, RMMDevice, RMMSoftware
from .providers.base import AuthenticationError, ProviderError, RateLimitError
from .providers.rmm import RMM_PROVIDER_REGISTRY, get_rmm_provider
from .providers.rmm.connectwise_rmm import ConnectWiseRMMProvider

BASE = 'https://openapi.service.itsupport247.net'
CLIENT_SECRET = 'cwrmm-test-secret'
ACCESS_TOKEN = 'cwrmm-test-access-token'
EP1 = 'b1bab436-f68c-42d7-b504-d4184327d701'
EP2 = '4a9caa07-d45a-4c14-aa36-8c1c26e7a029'
CLIENT = '436f6d6d-616e-6420-4944-5a207a0a2c76'
SITE = '436f6d6d-616e-6420-4944-5a207a0a2c77'

ENDPOINT_LIST = {'endpoints': [
    {'clientId': CLIENT, 'siteId': SITE, 'endpointId': EP1, 'regId': 'r1', 'endpointType': 'Desktop',
     'osType': 'windows'},
    {'clientId': CLIENT, 'siteId': SITE, 'endpointId': EP2, 'regId': 'r2', 'endpointType': 'Server',
     'osType': 'windows'},
]}
DETAIL = {
    'createTimeUTC': '2023-12-26T17:12:11.994Z', 'agentInstalledUTC': '2023-09-05T13:41:39.331Z',
    'endpointID': EP1, 'clientID': CLIENT, 'siteID': SITE, 'friendlyName': 'FRONTDESK',
    'resourceType': 'Desktop', 'endpointType': 'Desktop',
    'baseBoard': {'manufacturer': 'Dell Inc.', 'model': '0X8DXD', 'serialNumber': 'BB123'},
    'bios': {'manufacturer': 'Dell Inc.', 'version': '1.2.3', 'serialNumber': 'SVC123'},
    'networks': [{'vendor': 'Intel', 'ipv4': '192.168.1.10', 'ipv4List': ['192.168.1.10'],
                  'macAddress': '00:11:22:33:44:55'}],
    'os': {'product': 'Windows 11 Pro', 'version': '10.0.22631', 'type': 'Workstation', 'arch': 'x64'},
    'system': {'product': 'OptiPlex', 'model': 'OptiPlex 7090', 'serialNumber': 'SVC123',
               'systemName': 'FRONTDESK', 'domain': 'corp.local'},
    'installedSoftwares': [{'name': 'Google Chrome', 'version': '120.0', 'publisher': 'Google LLC',
                            'installDate': '2024-01-16T14:01:12.884Z'}],
}
DETAIL2 = dict(DETAIL, endpointID=EP2, friendlyName='FILESRV', endpointType='Server',
               os={'product': 'Windows Server 2022 Standard', 'version': '10.0.20348'},
               system={'systemName': 'FILESRV', 'model': 'PowerEdge'}, installedSoftwares=[])
COMPANIES = [{'id': CLIENT, 'name': 'Acme Dental', 'friendlyName': 'Acme Dental'}]
SITES = [{'id': SITE, 'name': 'Main Office', 'friendlyName': 'Main Office', 'company': {'id': CLIENT}}]
HEARTBEAT = {'status': 'success', 'successfulRecords': [{'clientID': CLIENT, 'siteID': SITE, 'endpoints': [
    {'endpointID': EP1, 'DcDateTimeUTC': '2026-12-16T11:00:00.000Z', 'Availability': True},
    {'endpointID': EP2, 'DcDateTimeUTC': '2026-12-10T12:00:00Z', 'Availability': False}]}],
    'failedRecords': []}


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f'{self.status_code} error')


def token_ok():
    return _Resp(200, {'access_token': ACCESS_TOKEN, 'scope': 'platform.asset.read', 'token_type': 'Bearer',
                       'expires_in': 3599})


class Routes:
    def __init__(self, details=None, heartbeat=HEARTBEAT, endpoint_list=ENDPOINT_LIST):
        self.details = {EP1: DETAIL, EP2: DETAIL2} if details is None else details
        self.heartbeat, self.endpoint_list = heartbeat, endpoint_list
        self.calls = []

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, dict(kw.get('params') or {}), kw.get('headers') or {}))
        assert method == 'GET', 'the provider only reads'
        path = url[len(BASE):]
        if path == '/api/platform/v1/device/endpoints':
            return _Resp(200, self.endpoint_list)
        if path.startswith('/api/platform/v1/device/endpoints/'):
            ident = path.rsplit('/', 1)[1]
            detail = self.details.get(ident)
            return detail if isinstance(detail, _Resp) else _Resp(200 if detail else 404, detail or {})
        if path == '/api/platform/v1/company/companies':
            return _Resp(200, COMPANIES)
        if path == '/api/platform/v1/company/sites':
            return _Resp(200, SITES)
        if path == '/api/platform/v2/device/endpoints/heartbeat':
            return self.heartbeat if isinstance(self.heartbeat, _Resp) else _Resp(200, self.heartbeat)
        raise AssertionError(f'unexpected {method} {url}')


def make_conn(org, creds=None, **kw):
    kw.setdefault('customer_scope', RMMConnection.CUSTOMER_SCOPE_SINGLE)
    conn = RMMConnection.objects.create(organization=org, provider_type='connectwise_rmm', name='CW RMM',
                                        base_url=BASE, **kw)
    conn.set_credentials(creds or {'client_id': '0e30abc', 'client_secret': CLIENT_SECRET})
    conn.save()
    return conn


class ConnectWiseRMMTokenTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Acme Dental', slug='acme')

    def provider(self, tokens, routes=None, creds=None):
        p = get_rmm_provider(make_conn(self.org, creds))
        p.session.post = mock.Mock(side_effect=list(tokens))
        p.session.request = mock.Mock(side_effect=routes or Routes())
        return p

    def test_registered_and_separate_from_automate(self):
        self.assertIs(RMM_PROVIDER_REGISTRY['connectwise_rmm'], ConnectWiseRMMProvider)
        self.assertIsNot(RMM_PROVIDER_REGISTRY['connectwise_automate'], ConnectWiseRMMProvider)
        self.assertFalse(ConnectWiseRMMProvider.supports_alerts)

    def test_client_credentials_json_body_then_bearer(self):
        routes = Routes()
        p = self.provider([token_ok()], routes)
        self.assertTrue(p.test_connection())
        post = p.session.post
        self.assertEqual(post.call_args.args[0], f'{BASE}/v1/token')
        self.assertEqual(post.call_args.kwargs['json'], {
            'grant_type': 'client_credentials', 'client_id': '0e30abc', 'client_secret': CLIENT_SECRET,
            'scope': 'platform.companies.read platform.sites.read platform.asset.read'})
        self.assertNotIn('data', post.call_args.kwargs)
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertIsNotNone(post.call_args.kwargs['timeout'])
        headers = routes.calls[0][3]
        self.assertEqual(headers['Authorization'], f'Bearer {ACCESS_TOKEN}')
        self.assertTrue(headers['X-Request-ID'])
        self.assertNotIn(CLIENT_SECRET, routes.calls[0][1])

    def test_custom_scope_is_sent(self):
        p = self.provider([token_ok()], creds={'client_id': 'c', 'client_secret': 's',
                                               'scope': ' platform.asset.read   platform.devices.read '})
        p.test_connection()
        self.assertEqual(p.session.post.call_args.kwargs['json']['scope'],
                         'platform.asset.read platform.devices.read')

    def test_token_reused_until_expiry(self):
        p = self.provider([token_ok(), token_ok()])
        p._make_request('GET', '/api/platform/v1/company/companies')
        p._make_request('GET', '/api/platform/v1/company/sites')
        self.assertEqual(p.session.post.call_count, 1)
        p._token_expires_at = 0
        p._make_request('GET', '/api/platform/v1/company/sites')
        self.assertEqual(p.session.post.call_count, 2)

    def test_refused_sign_in_names_the_error_not_the_secret(self):
        refused = {'error': 'not found', 'description': 'oauth app does not exist'}
        p = self.provider([_Resp(404, refused), _Resp(404, refused)])
        with self.assertLogs('integrations', level='DEBUG') as logs:
            self.assertFalse(p.test_connection())
            with self.assertRaises(AuthenticationError) as ctx:
                p._token()
        self.assertIn('oauth app does not exist', str(ctx.exception))
        self.assertNotIn(CLIENT_SECRET, str(ctx.exception))
        self.assertNotIn(CLIENT_SECRET, '\n'.join(logs.output))

    def test_non_json_token_answer_is_refused(self):
        p = self.provider([_Resp(200, ValueError('html'))])
        with self.assertRaises(AuthenticationError):
            p._token()

    def test_token_rate_limit(self):
        p = self.provider([_Resp(429, {})])
        with self.assertRaises(RateLimitError):
            p._token()

    def test_token_request_timeout_is_a_provider_error(self):
        p = self.provider([requests.exceptions.Timeout()])
        with self.assertRaises(ProviderError) as ctx:
            p._token()
        self.assertNotIn(CLIENT_SECRET, str(ctx.exception))

    def test_nothing_configured_fails_closed(self):
        p = self.provider([], creds={'client_id': 'c'})
        self.assertFalse(p.test_connection())
        p.session.post.assert_not_called()
        p.session.request.assert_not_called()


class ConnectWiseRMMDeviceTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Acme Dental', slug='acme')
        self.conn = make_conn(self.org)

    def provider(self, routes):
        p = get_rmm_provider(self.conn)
        p.session.post = mock.Mock(return_value=token_ok())
        p.session.request = mock.Mock(side_effect=routes)
        return p

    def test_devices_mapped_from_list_details_and_heartbeat(self):
        routes = Routes()
        devices = {d['external_id']: d for d in self.provider(routes).list_devices()}
        d = devices[EP1]
        self.assertEqual(d['device_name'], 'FRONTDESK')
        self.assertEqual(d['hostname'], 'FRONTDESK')
        self.assertEqual(d['device_type'], 'workstation')
        self.assertEqual(d['manufacturer'], 'Dell Inc.')
        self.assertEqual(d['model'], 'OptiPlex 7090')
        self.assertEqual(d['serial_number'], 'SVC123')
        self.assertEqual(d['os_type'], 'windows')
        self.assertEqual(d['os_version'], 'Windows 11 Pro 10.0.22631')
        self.assertEqual(d['ip_address'], '192.168.1.10')
        self.assertEqual(d['mac_address'], '00:11:22:33:44:55')
        self.assertTrue(d['is_online'])
        self.assertEqual(d['last_seen'].day, 16)
        self.assertEqual((d['client_id'], d['client_name']), (CLIENT, 'Acme Dental'))
        self.assertEqual((d['site_id'], d['site_name']), (SITE, 'Main Office'))
        self.assertNotIn('installedSoftwares', d['raw_data'])
        self.assertEqual(devices[EP2]['device_type'], 'server')
        self.assertFalse(devices[EP2]['is_online'])
        beat = [c for c in routes.calls if c[1].endswith('/heartbeat')][0]
        self.assertEqual(beat[2], {'resourceType': 'endpoints', 'resources': f'{EP1},{EP2}'})

    def test_heartbeat_in_batches_of_400(self):
        rows = [dict(ENDPOINT_LIST['endpoints'][0], endpointId=f'ep-{i}') for i in range(401)]
        routes = Routes(endpoint_list={'endpoints': rows}, details={f'ep-{i}': DETAIL for i in range(401)},
                        heartbeat={'successfulRecords': [], 'failedRecords': []})
        self.assertEqual(len(self.provider(routes).list_devices()), 401)
        batches = [c[2]['resources'].count(',') + 1 for c in routes.calls if c[1].endswith('/heartbeat')]
        self.assertEqual(batches, [400, 1])

    def test_heartbeat_failure_leaves_online_unknown_not_green(self):
        routes = Routes(heartbeat=_Resp(403, {'error': 'forbidden'}))
        devices = self.provider(routes).list_devices()
        self.assertEqual(len(devices), 2)
        self.assertFalse(any(d['is_online'] for d in devices))
        self.assertTrue(all(d['last_seen'] is None for d in devices))

    def test_failed_detail_skips_that_endpoint_only(self):
        routes = Routes(details={EP1: DETAIL, EP2: _Resp(500, {})})
        devices = self.provider(routes).list_devices()
        self.assertEqual([d['external_id'] for d in devices], [EP1])

    def test_every_detail_failing_fails_the_sync(self):
        routes = Routes(details={EP1: _Resp(500, {}), EP2: _Resp(500, {})})
        with self.assertRaises(ProviderError):
            self.provider(routes).list_devices()

    def test_unexpected_list_payload_is_an_error(self):
        with self.assertRaises(ProviderError):
            self.provider(Routes(endpoint_list={'items': []})).list_devices()

    def test_malformed_json_is_an_error(self):
        with self.assertRaises(ProviderError):
            self.provider(lambda m, u, **kw: _Resp(200, ValueError('bad'))).list_devices()

    def test_401_is_an_authentication_failure(self):
        p = self.provider(lambda m, u, **kw: _Resp(401, {'error': 'unauthorized request'}))
        with self.assertRaises(ProviderError) as ctx:
            p.list_devices()
        self.assertIn('Authentication failed', str(ctx.exception))

    def test_429_and_session_backoff(self):
        with self.assertRaises(ProviderError):
            self.provider(lambda m, u, **kw: _Resp(429)).list_devices()
        retry = ConnectWiseRMMProvider(self.conn).session.get_adapter(BASE).max_retries
        self.assertIn(429, retry.status_forcelist)
        self.assertGreater(retry.backoff_factor, 0)

    def test_timeout_is_a_provider_error(self):
        def boom(method, url, **kw):
            self.assertIsNotNone(kw.get('timeout'))
            raise requests.exceptions.Timeout()
        with self.assertRaises(ProviderError):
            self.provider(boom).list_devices()

    def test_software_from_details(self):
        routes = Routes()
        p = self.provider(routes)
        p.list_devices()
        before = len(routes.calls)
        sw = p.list_software(EP1)
        self.assertEqual(len(routes.calls), before)
        self.assertEqual((sw[0]['name'], sw[0]['version'], sw[0]['vendor']), ('Google Chrome', '120.0', 'Google LLC'))
        self.assertEqual(sw[0]['install_date'].year, 2024)
        fresh = self.provider(routes)
        self.assertEqual(len(fresh.list_software(EP1)), 1)

    def test_no_alert_route(self):
        routes = Routes()
        self.assertEqual(self.provider(routes).list_alerts(), [])
        self.assertEqual(routes.calls, [])

    def test_get_device(self):
        d = self.provider(Routes()).get_device(EP1)
        self.assertEqual(d['device_name'], 'FRONTDESK')
        self.assertTrue(d['is_online'])
        self.assertEqual(d['client_name'], 'Acme Dental')
        self.assertNotIn('_availability', DETAIL, 'the API answer is not changed in place')
        self.assertIn('installedSoftwares', DETAIL)


class ConnectWiseRMMSyncTests(TestCase):
    def test_full_sync(self):
        org = Organization.objects.create(name='Acme Dental', slug='acme')
        conn = make_conn(org, sync_alerts=True, sync_software=True, map_to_assets=False)
        routes = Routes()
        with mock.patch('requests.Session.post', return_value=token_ok()), \
                mock.patch('requests.Session.request', side_effect=routes):
            from .sync import RMMSync
            stats = RMMSync(conn).sync_all()
        self.assertEqual(stats['devices']['created'], 2)
        self.assertEqual(RMMDevice.objects.filter(connection=conn, is_online=True).count(), 1)
        self.assertEqual(RMMSoftware.objects.filter(device__external_id=EP1).count(), 1)


class ConnectWiseRMMFormTests(TestCase):
    def _data(self, **over):
        data = {'provider_type': 'connectwise_rmm', 'name': 'CW', 'base_url': BASE, 'sync_interval_minutes': 60,
                'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI, 'cwrmm_client_id': ' 0e30abc ',
                'cwrmm_client_secret': 'sec', 'cwrmm_scope': ''}
        data.update(over)
        return data

    def test_spec_and_save(self):
        from .forms import RMMConnectionForm
        from .provider_catalog import RMM
        spec = RMM.get('connectwise_rmm')
        self.assertEqual(set(spec.required), {'cwrmm_client_id', 'cwrmm_client_secret'})
        self.assertIn('cwrmm_client_secret', spec.secrets)
        form = RMMConnectionForm(data=self._data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().get_credentials(),
                         {'client_id': '0e30abc', 'client_secret': 'sec', 'scope': ''})

    def test_required_and_scope_checked(self):
        from .forms import RMMConnectionForm
        form = RMMConnectionForm(data=self._data(cwrmm_client_id='', cwrmm_scope='platform.asset.read; rm'))
        self.assertFalse(form.is_valid())
        self.assertIn('cwrmm_client_id', form.errors)
        self.assertIn('cwrmm_scope', form.errors)
