"""63.31: Pulseway provider. Vendor HTTP is mocked with payloads shaped like
the Pulseway REST API v3 reference (https://api.pulseway.com/); no real
Pulseway account is called."""
import base64
from unittest import mock

import requests
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Organization

from . import rmm_fields
from .models import RMMAlert, RMMConnection, RMMDevice
from .providers.base import AuthenticationError, ProviderError, RateLimitError
from .providers.rmm import RMM_PROVIDER_REGISTRY, get_rmm_provider
from .providers.rmm import pulseway as pw
from .providers.rmm.pulseway import PulsewayProvider
from .sync import RMMSync
from .tests_provider_screens import SECRET, TEST_MIDDLEWARE, _AdminCase

TOKEN_ID = 'tok-id-1'
TOKEN_SECRET = 'pulseway-test-secret'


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


def device_row(ident, name, org_id=102, org='Acme Ltd', site_id=7, site='Main office', online=True):
    return {'Identifier': ident, 'Name': name, 'GroupId': 1, 'GroupName': 'Workstations',
            'IsAgentInstalled': True, 'IsMdmEnrolled': False, 'IsOnline': online, 'SiteId': site_id,
            'SiteName': site, 'OrganizationId': org_id, 'OrganizationName': org, 'HasCustomFields': False}


def asset_row(ident, name, description='Windows 11 Pro', kind='windows'):
    return {
        'Identifier': ident, 'Name': name, 'GroupName': 'Acme Ltd - Main office - Workstations',
        'Description': description, 'Type': kind, 'ClientVersion': '9.14.2',
        'LastSeenOnline': '2026-12-01T10:00:00Z',
        'ExternalUrl': f'https://pulseway.example.com/app/main/systems/{ident}/details',
        'AssetInfo': [
            {'CategoryName': 'System', 'CategoryData': {'Name': name, 'Manufacturer': 'Dell Inc.',
                                                        'Model': 'OptiPlex 7090', 'DNS Host Name': name.lower()}},
            {'CategoryName': 'BIOS', 'CategoryData': {'Serial Number': f'SN-{name}'}},
            {'CategoryName': 'Operating System', 'CategoryData': {'Name': description, 'Version': '10.0.22631',
                                                                  'Last Logged On User': 'ACME\\jdoe'}},
        ],
        'PublicIpAddress': '203.0.113.5', 'OrganizationId': 102, 'SiteId': 7,
        'IpAddresses': [{'Name': 'Ethernet0', 'MAC': '001122334455',
                         'IPs': [{'IP': '192.168.0.9', 'V6': False}]}],
        'Disks': [{'Name': 'C:', 'System': True, 'FreePercentage': 73, 'TotalValue': 277358588}],
        'LocalIpAddresses': [{'Name': 'Ethernet0', 'PhysicalAddress': '0A0027000010', 'DhcpEnabled': False,
                              'SubnetMask': '255.255.255.0', 'IpV4': '192.168.1.10',
                              'IpV6': 'fe80::b785:162b:b297:74d0%16'}],
    }


def notification(nid, priority='critical', message='Disk C: is below 9%', when='2026-12-01T16:15:02Z'):
    return {'Id': nid, 'Message': message, 'DateTime': when, 'Priority': priority}


def odata(items):
    """An OData list route honouring $top / $skip."""
    def route(params):
        top, skip = int(params.get('$top', 100)), int(params.get('$skip', 0))
        return _Resp(200, {'Data': items[skip:skip + top], 'Meta': {'ResponseCode': 200}})
    return route


class _Routes:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, method, url, **kw):
        path = url.split('/v3', 1)[1]
        params = dict(kw.get('params') or {})
        self.calls.append((method, path, params, kw.get('headers') or {}))
        route = self.routes.get(path)
        if route is None:
            return _Resp(404, {'Meta': {'ResponseCode': 404}})
        return route(params) if callable(route) else _Resp(200, route)


class _Base(TestCase):
    def setUp(self):
        self.msp = Organization.objects.create(name='MSP', slug='pulseway-msp')

    def _next(self):
        self._n = getattr(self, '_n', 0) + 1
        return self._n

    def connection(self, base_url='https://api.pulseway.com/v3', **kw):
        conn = RMMConnection.objects.create(
            organization=kw.pop('owner', self.msp), provider_type='pulseway', name=f'Pulseway {self._next()}',
            base_url=base_url, customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI,
            sync_software=kw.pop('sync_software', False), **kw)
        conn.set_credentials({'token_id': TOKEN_ID, 'token_secret': TOKEN_SECRET})
        conn.save()
        return conn

    def provider(self, routes, conn=None):
        p = get_rmm_provider(conn or self.connection())
        vendor = _Routes(routes)
        p.session.request = mock.Mock(side_effect=vendor)
        return p, vendor


class PulsewayProviderTests(_Base):

    def test_registered(self):
        self.assertIs(RMM_PROVIDER_REGISTRY['pulseway'], PulsewayProvider)

    def test_basic_auth_header_never_in_url(self):
        p, vendor = self.provider({'/devices': odata([])})
        self.assertTrue(p.test_connection())
        headers = vendor.calls[0][3]
        expected = base64.b64encode(f'{TOKEN_ID}:{TOKEN_SECRET}'.encode()).decode()
        self.assertEqual(headers['Authorization'], f'Basic {expected}')
        url = p.session.request.call_args.args[1]
        self.assertEqual(url, 'https://api.pulseway.com/v3/devices')
        self.assertNotIn(TOKEN_SECRET, url)
        self.assertNotIn(TOKEN_SECRET, str(vendor.calls[0][2]))

    def test_api_base(self):
        self.assertEqual(PulsewayProvider.api_base('https://api.pulseway.com'), 'https://api.pulseway.com/v3')
        self.assertEqual(PulsewayProvider.api_base('https://api.pulseway.com/v3/'), 'https://api.pulseway.com/v3')
        self.assertEqual(PulsewayProvider.api_base('https://pw.example.com'), 'https://pw.example.com/api/v3')
        self.assertEqual(PulsewayProvider.api_base('https://pw.example.com/api/v3'), 'https://pw.example.com/api/v3')

    def test_devices_paged_merged_and_mapped(self):
        rows = [device_row(f'id-{i}', f'PC{i}') for i in range(150)]
        rows[0] = device_row('id-0', 'FRONTDESK', online=False)
        assets = [asset_row('id-0', 'FRONTDESK'), asset_row('id-1', 'DC01', 'Windows Server 2022 Standard')]
        p, vendor = self.provider({'/devices': odata(rows), '/assets': odata(assets)})
        devices = {d['external_id']: d for d in p.list_devices()}
        self.assertEqual(len(devices), 150)
        device_calls = [c[2] for c in vendor.calls if c[1] == '/devices']
        self.assertEqual([(c['$top'], c['$skip']) for c in device_calls], [(100, 0), (100, 100)])
        asset_calls = [c[2] for c in vendor.calls if c[1] == '/assets']
        self.assertEqual(asset_calls[0]['include'], pw.ASSET_SECTIONS)
        d = devices['id-0']
        self.assertEqual((d['device_name'], d['hostname'], d['is_online']), ('FRONTDESK', 'frontdesk', False))
        self.assertEqual((d['client_id'], d['client_name'], d['site_id'], d['site_name']),
                         ('102', 'Acme Ltd', '7', 'Main office'))
        self.assertEqual((d['manufacturer'], d['model'], d['serial_number']),
                         ('Dell Inc.', 'OptiPlex 7090', 'SN-FRONTDESK'))
        self.assertEqual((d['os_type'], d['os_version'], d['device_type']),
                         ('windows', 'Windows 11 Pro 10.0.22631', 'workstation'))
        self.assertEqual((d['ip_address'], d['mac_address']), ('192.168.1.10', '0A:00:27:00:00:10'))
        self.assertIsNotNone(d['last_seen'])
        self.assertEqual(devices['id-1']['device_type'], 'server')
        self.assertEqual(devices['id-5']['os_type'], '', 'no asset record: OS stays blank')

    def test_a_failed_asset_read_fails_the_device_list(self):
        p, _ = self.provider({'/devices': odata([device_row('a', 'PC')]), '/assets': lambda params: _Resp(500)})
        with self.assertRaises(ProviderError):
            p.list_devices()

    def test_notifications_read_per_device_until_all_attributed(self):
        rows = [device_row('a', 'PC1'), device_row('b', 'PC2'), device_row('c', 'PC3')]
        p, vendor = self.provider({
            '/devices': odata(rows), '/assets': odata([]),
            '/notifications': odata([notification(1), notification(2, 'low')]),
            '/devices/a/notifications': odata([notification(1)]),
            '/devices/b/notifications': odata([notification(2, 'low', when=1463473104)]),
        })
        p.list_devices()
        alerts = {a['external_id']: a for a in p.list_alerts()}
        self.assertEqual((alerts['1']['device_id'], alerts['1']['severity'], alerts['1']['status']),
                         ('a', 'critical', 'active'))
        self.assertEqual((alerts['2']['device_id'], alerts['2']['severity']), ('b', 'info'))
        self.assertEqual(alerts['2']['triggered_at'].year, 2016, 'epoch seconds are parsed')
        self.assertNotIn('/devices/c/notifications', [c[1] for c in vendor.calls], 'stops once all are found')
        self.assertFalse([c for c in vendor.calls if c[0] != 'GET'], 'read-only')

    def test_no_notifications_means_no_per_device_reads(self):
        p, vendor = self.provider({'/notifications': odata([]), '/devices': odata([device_row('a', 'PC')])})
        self.assertEqual(p.list_alerts(), [])
        self.assertEqual([c[1] for c in vendor.calls], ['/notifications'])
        self.assertEqual(p.list_alerts(status='resolved'), [])

    def test_software_and_device_ids_are_checked(self):
        p, vendor = self.provider({'/assets/abc-1': {'Data': {'Identifier': 'abc-1', 'InstalledSoftware': [
            {'Name': 'Google Chrome', 'Publisher': 'Google Inc.', 'Version': '60.0.3112.90'}]}}})
        sw = p.list_software('abc-1')
        self.assertEqual((sw[0]['name'], sw[0]['vendor'], sw[0]['version']),
                         ('Google Chrome', 'Google Inc.', '60.0.3112.90'))
        self.assertEqual(vendor.calls[0][2]['include'], 'InstalledSoftware')
        with self.assertRaises(ProviderError):
            p.list_software('../organizations')

    def test_get_device(self):
        p, _ = self.provider({'/devices/abc-1': {'Data': dict(device_row('abc-1', 'PC'), ComputerType='windows')},
                              '/assets/abc-1': {'Data': asset_row('abc-1', 'PC')}})
        d = p.get_device('abc-1')
        self.assertEqual((d['external_id'], d['model']), ('abc-1', 'OptiPlex 7090'))

    def test_organizations(self):
        p, _ = self.provider({'/organizations': odata([{'Id': 102, 'Name': 'Acme Ltd', 'Type': 'Customer'}])})
        self.assertEqual(p.list_organizations()[0]['external_id'], '102')

    def test_401_is_an_authentication_error_without_the_secret(self):
        p, _ = self.provider({'/devices': lambda params: _Resp(401, {'Meta': {'ResponseCode': 401}})})
        with self.assertLogs('integrations', level='DEBUG') as logs, self.assertRaises(AuthenticationError) as ctx:
            p.list_devices()
        self.assertNotIn(TOKEN_SECRET, str(ctx.exception))
        self.assertNotIn(TOKEN_SECRET, '\n'.join(logs.output))
        self.assertFalse(p.test_connection())

    def test_429_rate_limit_and_retry_policy(self):
        p, _ = self.provider({'/devices': lambda params: _Resp(429)})
        with self.assertRaises(RateLimitError):
            p.list_devices()
        retry = p.session.get_adapter('https://api.pulseway.com/v3').max_retries
        self.assertIn(429, retry.status_forcelist)
        self.assertGreater(retry.backoff_factor, 0)
        self.assertTrue(retry.respect_retry_after_header)

    def test_timeout_and_malformed_json(self):
        p, _ = self.provider({})
        p.session.request = mock.Mock(side_effect=requests.exceptions.Timeout())
        with self.assertRaises(ProviderError):
            p.list_devices()
        self.assertIsNotNone(p.session.request.call_args.kwargs['timeout'])
        p2, _ = self.provider({'/devices': lambda params: _Resp(200, ValueError('<html>'))})
        with self.assertRaises(ProviderError):
            p2.list_devices()

    def test_missing_credentials_fail_closed(self):
        conn = self.connection()
        conn.set_credentials({'token_id': TOKEN_ID})
        conn.save()
        p, vendor = self.provider({}, conn=conn)
        with self.assertRaises(AuthenticationError):
            p.list_devices()
        self.assertEqual(vendor.calls, [])

    def test_console_link_only_on_the_connections_host(self):
        conn = self.connection(base_url='https://pulseway.example.com')
        dev = RMMDevice(connection=conn, external_id='abc-1', raw_data={'Asset': asset_row('abc-1', 'PC')})
        self.assertEqual(PulsewayProvider.console_hosts(conn), {'pulseway.example.com'})
        self.assertIn('/app/main/systems/abc-1/details', PulsewayProvider.device_console_url(conn, dev))
        cloud = self.connection()
        self.assertEqual(PulsewayProvider.console_hosts(cloud), set())

    def test_device_workspace_facts(self):
        conn = self.connection()
        dev = RMMDevice(connection=conn, external_id='abc-1',
                        raw_data=dict(device_row('abc-1', 'PC'), Asset=asset_row('abc-1', 'PC')))
        f = rmm_fields.facts(dev)
        self.assertEqual((f['agent_version'], f['logged_in'], f['public_ip']), ('9.14.2', 'ACME\\jdoe', '203.0.113.5'))
        self.assertEqual(f['disks'][0]['percent'], 27)
        self.assertEqual(f['nics'][0]['mac'], '0A0027000010')
        self.assertIn('reboot', f['unsupported'])


class PulsewaySyncTests(_Base):

    def test_sync_creates_devices_and_alerts(self):
        conn = self.connection()
        routes = _Routes({
            '/devices': odata([device_row('a', 'PC1'), device_row('b', 'PC2', org_id=103, org='Bolt Inc')]),
            '/assets': odata([asset_row('a', 'PC1')]),
            '/notifications': odata([notification(1)]),
            '/devices/a/notifications': odata([notification(1)]),
        })
        with mock.patch('requests.Session.request', side_effect=routes), \
                mock.patch.object(PulsewayProvider, 'test_connection', return_value=True):
            conn.sync_alerts = True
            conn.save()
            RMMSync(conn).sync_all()
        self.assertEqual(set(RMMDevice.objects.filter(connection=conn).values_list('external_id', 'client_name',
                                                                                     'site_name')),
                         {('a', 'Acme Ltd', 'Main office'), ('b', 'Bolt Inc', 'Main office')})
        self.assertTrue(RMMAlert.objects.filter(connection=conn, external_id='1', device__external_id='a').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PulsewayScreenTests(_AdminCase):

    def setUp(self):
        super().setUp()
        self.global_view()

    def _data(self, **over):
        data = {'name': 'Pulseway agents', 'base_url': 'https://api.pulseway.com/v3', 'owner': '',
                'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI, 'sync_interval_minutes': 60,
                'provider_type': 'pulseway'}
        data.update(over)
        return data

    def test_create_stores_token_and_never_renders_secret(self):
        url = reverse('integrations:rmm_provider_new', args=['pulseway'])
        r = self.client.post(url, self._data(pulseway_token_id='tid', pulseway_token_secret=SECRET))
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        conn = RMMConnection.objects.get(name='Pulseway agents')
        self.assertEqual(conn.get_credentials(), {'token_id': 'tid', 'token_secret': SECRET})
        edit = reverse('integrations:rmm_edit', args=[conn.pk])
        self.assertNotIn(SECRET, self.client.get(edit).content.decode())
        r = self.client.post(edit, self._data(name='Pulseway 2', pulseway_token_id='tid', pulseway_token_secret=''))
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.assertEqual(RMMConnection.objects.get(pk=conn.pk).get_credentials()['token_secret'], SECRET)

    def test_requires_token_id_and_secret(self):
        r = self.client.post(reverse('integrations:rmm_provider_new', args=['pulseway']), self._data())
        self.assertContains(r, 'This field is required for Pulseway')
        self.assertFalse(RMMConnection.objects.filter(name='Pulseway agents').exists())
