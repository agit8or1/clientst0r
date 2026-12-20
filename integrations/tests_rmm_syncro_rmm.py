"""63.26: Syncro RMM provider. Vendor HTTP is mocked with payloads shaped
like Syncro's OpenAPI examples (https://api-docs.syncromsp.com/swagger.json);
no real Syncro account is called."""
from unittest import mock

import requests
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Organization

from .models import RMMAlert, RMMConnection, RMMDevice
from .providers.base import AuthenticationError, ProviderError, RateLimitError
from .providers.rmm import RMM_PROVIDER_REGISTRY, get_rmm_provider
from .providers.rmm.syncro_rmm import SyncroRMMProvider
from .sync import RMMSync
from .tests_provider_screens import SECRET, TEST_MIDDLEWARE, _AdminCase

API_KEY = 'T0ken-syncro-never-logged-77a1'


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.headers = {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f'{self.status_code}')


def customer(cid, name):
    return {'id': cid, 'firstname': 'A', 'lastname': 'B', 'fullname': 'A B', 'business_name': name,
            'business_then_name': name}


def asset(aid, cid, cname, name='FRONTDESK', offline=False, agent=True, info=None):
    raw = {
        'id': aid, 'name': name, 'customer_id': cid, 'contact_id': None,
        'created_at': '2026-10-20T21:40:27.117-07:00', 'updated_at': '2026-12-01T09:00:00.000-07:00',
        'properties': {'kabuto_information': info} if info else {},
        'asset_type': 'Syncro Device', 'asset_serial': f'SER{aid}', 'external_rmm_link': None,
        'customer': customer(cid, cname), 'rmm_links': [], 'address': None, 'policy_folder_id': None,
        'rmm_store': None,
    }
    if agent:
        raw['rmm_store'] = {'id': aid, 'asset_id': aid, 'account_id': 1,
                            'triggers': {'agent_offline_triggered': 'true' if offline else 'false',
                                         'low_hd_space_triggered': 'false'},
                            'windows_updates': {}, 'emsisoft': {}, 'general': {}}
    return raw


def rmm_alert(alid, asset_id, cid, resolved=False, text='Low disk space'):
    return {'id': alid, 'customer_id': cid, 'ticket_number': None, 'ticket_status': None,
            'computer_name': 'FRONTDESK', 'properties': {}, 'resolved': resolved, 'check_id': 1,
            'status': 'resolved' if resolved else 'active', 'formatted_output': f'{text} (details)',
            'description': text, 'created_at': '2026-12-01T01:22:35.058-07:00',
            'updated_at': '2026-12-02T01:22:35.058-07:00', 'asset_id': asset_id}


class _Routes:
    """Canned Syncro API keyed by path; list endpoints page by `page`."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, method, url, **kw):
        path = url.split('syncromsp.com', 1)[1]
        params = dict(kw.get('params') or {})
        self.calls.append((method, path, params, kw.get('headers') or {}))
        route = self.routes.get(path)
        if route is None:
            return _Resp(404, {'error': 'not found'})
        return route(params) if callable(route) else _Resp(200, route)


def paged(key, pages, meta=True):
    def route(params):
        page = int(params.get('page', 1))
        items = pages[page - 1] if page <= len(pages) else []
        body = {key: items}
        if meta:
            body['meta'] = {'total_pages': len(pages), 'page': page}
        return _Resp(200, body)
    return route


class _Base(TestCase):
    def setUp(self):
        self.msp = Organization.objects.create(name='MSP', slug='syncro-rmm-msp')

    def _next(self):
        self._n = getattr(self, '_n', 0) + 1
        return self._n

    def connection(self, **kw):
        conn = RMMConnection.objects.create(
            organization=kw.pop('owner', self.msp), provider_type='syncro_rmm', name=f'Syncro RMM {self._next()}',
            base_url=kw.pop('base_url', 'https://acme.syncromsp.com'),
            customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI, sync_software=kw.pop('sync_software', False), **kw)
        conn.set_credentials({'api_key': API_KEY})
        conn.save()
        return conn

    def provider(self, routes, conn=None):
        p = get_rmm_provider(conn or self.connection())
        vendor = _Routes(routes)
        p.session.request = mock.Mock(side_effect=vendor)
        return p, vendor


class SyncroRMMProviderTests(_Base):

    def test_registered(self):
        self.assertIs(RMM_PROVIDER_REGISTRY['syncro_rmm'], SyncroRMMProvider)

    def test_bearer_token_in_header_never_in_url(self):
        p, vendor = self.provider({'/api/v1/me': {'user_id': 1, 'subdomain': 'acme'}})
        self.assertTrue(p.test_connection())
        method, path, params, headers = vendor.calls[0]
        self.assertEqual((method, path), ('GET', '/api/v1/me'))
        self.assertEqual(headers['Authorization'], f'Bearer {API_KEY}')
        self.assertNotIn('api_key', params)
        url = p.session.request.call_args.args[1]
        self.assertNotIn(API_KEY, url)

    def test_base_url_with_api_path_is_tolerated(self):
        p, vendor = self.provider({'/api/v1/me': {'user_id': 1}},
                                  conn=self.connection(base_url='https://acme.syncromsp.com/api/v1'))
        self.assertTrue(p.test_connection())
        self.assertEqual(vendor.calls[0][1], '/api/v1/me')

    def test_assets_paged_agent_assets_only_and_mapped(self):
        info = {'os': {'name': 'Microsoft Windows 11 Pro'}, 'general': {'form_factor': 'Laptop',
                                                                       'manufacturer': 'Dell Inc.',
                                                                       'model': 'Latitude 7440'},
                'ip': '192.168.1.10', 'mac_address': '00-11-22-33-44-55'}
        pages = [[asset(1, 10, 'Acme Ltd', info=info)] + [asset(100 + i, 10, 'Acme Ltd', name=f'PC{i}')
                                                          for i in range(24)],
                 [asset(2, 11, 'Bolt Inc', offline=True), asset(3, 11, 'Bolt Inc', agent=False)]]
        p, vendor = self.provider({'/api/v1/customer_assets': paged('assets', pages)})
        devices = p.list_devices()
        self.assertEqual([c[2]['page'] for c in vendor.calls], [1, 2])
        by_id = {d['external_id']: d for d in devices}
        self.assertNotIn('3', by_id, 'an asset without the Syncro agent is not a device')
        self.assertEqual(len(devices), 26)
        d = by_id['1']
        self.assertEqual((d['device_name'], d['client_id'], d['client_name'], d['site_id']),
                         ('FRONTDESK', '10', 'Acme Ltd', ''))
        self.assertEqual((d['serial_number'], d['manufacturer'], d['model']), ('SER1', 'Dell Inc.', 'Latitude 7440'))
        self.assertEqual((d['os_type'], d['device_type'], d['ip_address'], d['mac_address']),
                         ('windows', 'laptop', '192.168.1.10', '00:11:22:33:44:55'))
        self.assertTrue(d['is_online'])
        self.assertIsNotNone(d['last_seen'])
        self.assertFalse(by_id['2']['is_online'])
        self.assertEqual(by_id['2']['os_type'], '', 'no agent data: OS stays blank, never guessed')

    def test_agent_data_from_the_rmm_store_general_object(self):
        # 63.26: the OpenAPI reference documents rmm_store.general as an object
        # (keys not listed); read it when properties carry no agent data.
        raw = asset(5, 10, 'Acme Ltd')
        raw['rmm_store']['general'] = {'manufacturer': 'HP', 'model': 'EliteDesk 800', 'form_factor': 'Desktop'}
        p, _ = self.provider({'/api/v1/customer_assets': paged('assets', [[raw]])})
        d = p.list_devices()[0]
        self.assertEqual((d['manufacturer'], d['model'], d['device_type']), ('HP', 'EliteDesk 800', 'workstation'))
        self.assertEqual(d['os_type'], '', 'no OS in the agent data: never guessed')

    def test_paging_without_meta_stops_on_a_short_page(self):
        pages = [[asset(i, 1, 'Acme') for i in range(1, 26)], [asset(30, 1, 'Acme')]]
        p, vendor = self.provider({'/api/v1/customer_assets': paged('assets', pages, meta=False)})
        self.assertEqual(len(p.list_devices()), 26)
        self.assertEqual(len(vendor.calls), 2)

    def test_alerts_tied_to_verified_assets_only(self):
        assets_route = paged('assets', [[asset(1, 10, 'Acme'), asset(2, 11, 'Bolt')]])

        def alerts(params):
            if params['status'] == 'active':
                return _Resp(200, {'rmm_alerts': [rmm_alert(5, 1, 10), rmm_alert(6, 2, 10),
                                                  rmm_alert(7, 999, 10)], 'meta': {'total_pages': 1}})
            self.assertIn('created_after', params)
            return _Resp(200, {'rmm_alerts': [rmm_alert(8, 1, 10, resolved=True)], 'meta': {'total_pages': 1}})

        p, vendor = self.provider({'/api/v1/customer_assets': assets_route, '/api/v1/rmm_alerts': alerts})
        got = {a['external_id']: a for a in p.list_alerts()}
        self.assertEqual(got['5']['device_id'], '1')
        self.assertEqual(got['6']['device_id'], '', 'asset of another customer: not attached')
        self.assertEqual(got['7']['device_id'], '', 'unknown asset: not attached')
        self.assertEqual((got['8']['status'], got['8']['device_id']), ('resolved', '1'))
        self.assertIsNotNone(got['8']['resolved_at'])
        self.assertEqual((got['5']['message'], got['5']['severity'], got['5']['status']),
                         ('Low disk space', 'warning', 'active'))
        self.assertFalse([c for c in vendor.calls if c[0] != 'GET'], 'read-only')

    def test_software(self):
        apps = [{'name': 'Google Chrome', 'vendor': 'Google LLC', 'version': '123.0.0', 'installed_at': '2026-01-15'}]
        p, vendor = self.provider({'/api/v1/customer_assets/7/installed_applications':
                                   paged('installed_applications', [apps])})
        sw = p.list_software('7')
        self.assertEqual((sw[0]['name'], sw[0]['vendor'], sw[0]['version']), ('Google Chrome', 'Google LLC', '123.0.0'))
        self.assertEqual(vendor.calls[0][2]['per_page'], 100)
        with self.assertRaises(ProviderError):
            p.list_software('../me')

    def test_get_device_and_organizations(self):
        p, _ = self.provider({'/api/v1/customer_assets/7': {'asset': asset(7, 10, 'Acme Ltd')},
                              '/api/v1/customers': paged('customers', [[customer(10, 'Acme Ltd')]])})
        self.assertEqual(p.get_device('7')['client_name'], 'Acme Ltd')
        self.assertEqual(p.list_organizations()[0]['external_id'], '10')

    def test_401_is_an_authentication_error_without_the_key(self):
        p, _ = self.provider({'/api/v1/customer_assets': lambda params: _Resp(401, {'error': 'bad'})})
        with self.assertLogs('integrations', level='DEBUG') as logs, self.assertRaises(AuthenticationError) as ctx:
            p.list_devices()
        self.assertNotIn(API_KEY, str(ctx.exception))
        self.assertNotIn(API_KEY, '\n'.join(logs.output))
        self.assertFalse(p.test_connection())

    def test_429_rate_limit_and_retry_policy(self):
        p, _ = self.provider({'/api/v1/customer_assets': lambda params: _Resp(429)})
        with self.assertRaises(RateLimitError):
            p.list_devices()
        retry = p.session.get_adapter('https://acme.syncromsp.com').max_retries
        self.assertIn(429, retry.status_forcelist)
        self.assertGreater(retry.backoff_factor, 0)
        self.assertLessEqual(retry.total, 3)

    def test_timeout_and_malformed_json(self):
        p, _ = self.provider({})
        p.session.request = mock.Mock(side_effect=requests.exceptions.Timeout())
        with self.assertRaises(ProviderError):
            p.list_devices()
        self.assertIsNotNone(p.session.request.call_args.kwargs['timeout'])
        p2, _ = self.provider({'/api/v1/customer_assets': lambda params: _Resp(200, ValueError('<html>'))})
        with self.assertRaises(ProviderError):
            p2.list_devices()

    def test_missing_key_fails_closed(self):
        conn = self.connection()
        conn.set_credentials({})
        conn.save()
        p, vendor = self.provider({}, conn=conn)
        with self.assertRaises(AuthenticationError):
            p.list_devices()
        self.assertEqual(vendor.calls, [])


class SyncroRMMSyncTests(_Base):

    def test_sync_creates_devices_and_alerts(self):
        conn = self.connection()
        routes = _Routes({
            '/api/v1/me': {'user_id': 1},
            '/api/v1/customer_assets': paged('assets', [[asset(1, 10, 'Acme Ltd'), asset(2, 11, 'Bolt Inc')]]),
            '/api/v1/rmm_alerts': paged('rmm_alerts', [[rmm_alert(5, 1, 10)]]),
        })
        with mock.patch('requests.Session.request', side_effect=routes), \
                mock.patch.object(SyncroRMMProvider, 'test_connection', return_value=True):
            conn.sync_alerts = True
            conn.save()
            RMMSync(conn).sync_all()
        self.assertEqual(set(RMMDevice.objects.filter(connection=conn).values_list('external_id', 'client_name')),
                         {('1', 'Acme Ltd'), ('2', 'Bolt Inc')})
        self.assertTrue(RMMAlert.objects.filter(connection=conn, external_id='5', device__external_id='1').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SyncroRMMScreenTests(_AdminCase):

    def setUp(self):
        super().setUp()
        self.global_view()

    def _data(self, **over):
        data = {'name': 'Syncro agents', 'base_url': 'https://acme.syncromsp.com', 'owner': '',
                'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI, 'sync_interval_minutes': 60,
                'provider_type': 'syncro_rmm'}
        data.update(over)
        return data

    def test_create_stores_token_and_never_renders_it(self):
        url = reverse('integrations:rmm_provider_new', args=['syncro-rmm'])
        r = self.client.post(url, self._data(syncro_rmm_api_key=SECRET))
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        conn = RMMConnection.objects.get(name='Syncro agents')
        self.assertEqual((conn.provider_type, conn.get_credentials()['api_key']), ('syncro_rmm', SECRET))
        self.assertNotIn(SECRET, self.client.get(reverse('integrations:rmm_edit', args=[conn.pk])).content.decode())

    def test_requires_token_and_a_syncro_address(self):
        url = reverse('integrations:rmm_provider_new', args=['syncro-rmm'])
        r = self.client.post(url, self._data(base_url='https://syncro.example.test'))
        self.assertContains(r, 'This field is required for Syncro RMM')
        self.assertContains(r, 'Syncro Base URL should end with syncromsp.com')
        self.assertFalse(RMMConnection.objects.filter(name='Syncro agents').exists())
