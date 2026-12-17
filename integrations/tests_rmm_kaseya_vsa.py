"""63.29: Kaseya VSA 10 provider. Fixtures follow the response shapes in the
VSA 10 REST API reference (https://api.vsax.net); no VSA tenant is called:
the HTTP session is mocked."""
import base64
from unittest import mock

import requests
from django.test import TestCase

from core.models import Organization

from .models import RMMAlert, RMMConnection, RMMDevice, RMMSoftware
from .providers.base import ProviderError
from .providers.rmm import RMM_PROVIDER_REGISTRY, get_rmm_provider
from .providers.rmm.kaseya_vsa import KaseyaVSAProvider

TOKEN_ID = 'tok-id-1234'
TOKEN_SECRET = 'vsa-token-secret-value-5678'
DEV_ID = '11111111-2222-3333-4444-555555555555'
DEV2_ID = '66666666-7777-8888-9B2F-016B8D621AB5'

DEVICE = {'Identifier': DEV_ID, 'Name': 'Computer1', 'GroupId': 123, 'GroupName': 'Group1',
          'IsAgentInstalled': True, 'IsMdmEnrolled': False, 'IsOnline': True, 'SiteId': 6990,
          'SiteName': 'Main Office', 'OrganizationId': 6978, 'OrganizationName': 'Acme Dental',
          'HasCustomFields': False}
DEVICE2 = dict(DEVICE, Identifier=DEV2_ID, Name='Computer2', IsOnline=False)
ASSET = {
    'Identifier': DEV_ID, 'Name': 'Computer1', 'GroupName': 'Acme - Main - Group1',
    'Description': 'Windows 10 Enterprise', 'Type': 'windows', 'ClientVersion': '5.1.2',
    'LastSeenOnline': '2017-08-11T15:10:06Z',
    'ExternalUrl': f'https://acme.vsax.net/app/main/systems/{DEV_ID}/details',
    'AssetInfo': [
        {'CategoryName': 'System', 'CategoryData': {'Name': 'Computer1', 'Manufacturer': 'VMware, Inc.',
                                                    'Model': 'VMware Virtual Platform',
                                                    'DNS Host Name': 'computer1'}},
        {'CategoryName': 'BIOS', 'CategoryData': {'Serial Number': 'VMware-55 44', 'Manufacturer': 'Phoenix'}},
        {'CategoryName': 'Operating System', 'CategoryData': {'Name': 'Windows 10 Enterprise',
                                                              'Version': '10.0.15063.0',
                                                              'Last Logged On User': 'ORG\\username'}},
    ],
    'PublicIpAddress': '1.2.3.4', 'ComputerId': 54759, 'OrganizationId': 6978, 'SiteId': 6990,
    'IpAddresses': [{'Name': 'Ethernet0', 'MAC': '001122334455',
                     'IPs': [{'IP': '192.168.0.1', 'V6': False, 'Download': 5097, 'Upload': 2067}]}],
    'InstalledSoftware': [{'Name': 'Google Chrome', 'Publisher': 'Google Inc.', 'Version': '60.0.3112.90'},
                          {'Name': 'Google Update Helper', 'Publisher': 'Google Inc.', 'Version': '1.3.33.5'}],
    'LocalIpAddresses': [{'Name': 'NetworkAdapterName', 'PhysicalAddress': '0A0027000010', 'DhcpEnabled': False,
                          'IpV4': '192.168.1.1', 'IpV6': 'fe80::b785:162b:b297:74d0%16'}],
}
NOTIFICATIONS = [{'Id': 2750, 'Message': 'Disk C: low on free space', 'DateTime': 1463473104,
                  'Priority': 'critical'},
                 {'Id': 2749, 'Message': 'Service stopped', 'DateTime': 1463473083, 'Priority': 'elevated'}]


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


def page(items, total=None):
    return _Resp(200, {'Data': items, 'Meta': {'TotalCount': len(items) if total is None else total,
                                                'ResponseCode': 200}})


class Routes:
    """Answers the VSA routes from fixtures and records each call."""

    def __init__(self, devices=None, assets=None, notifications=None):
        self.devices = [DEVICE, DEVICE2] if devices is None else devices
        self.assets = [ASSET] if assets is None else assets
        self.notifications = {DEV_ID: NOTIFICATIONS} if notifications is None else notifications
        self.calls = []

    def _slice(self, rows, params):
        skip, top = int(params.get('$skip', 0)), int(params.get('$top', 100))
        return page(rows[skip:skip + top], total=len(rows))

    def __call__(self, method, url, **kw):
        params = kw.get('params') or {}
        self.calls.append((method, url, dict(params), kw.get('headers') or {}))
        assert method == 'GET', 'the provider only reads'
        path = url.split('acme.vsax.net', 1)[1]
        if path == '/api/v3/devices':
            return self._slice(self.devices, params)
        if path == '/api/v3/assets':
            return self._slice(self.assets, params)
        if path.endswith('/notifications'):
            return self._slice(self.notifications.get(path.split('/')[4], []), params)
        if path == f'/api/v3/devices/{DEV_ID}':
            return _Resp(200, {'Data': DEVICE, 'Meta': {'ResponseCode': 200}})
        if path == f'/api/v3/assets/{DEV_ID}':
            return _Resp(200, {'Data': ASSET, 'Meta': {'ResponseCode': 200}})
        raise AssertionError(f'unexpected {method} {url}')


def make_conn(org, base_url='https://acme.vsax.net', name='VSA', **kw):
    kw.setdefault('customer_scope', RMMConnection.CUSTOMER_SCOPE_SINGLE)
    conn = RMMConnection.objects.create(organization=org, provider_type='kaseya_vsa', name=name,
                                        base_url=base_url, **kw)
    conn.set_credentials({'token_id': TOKEN_ID, 'token_secret': TOKEN_SECRET})
    conn.save()
    return conn


class KaseyaVSAProviderTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Acme Dental', slug='acme')
        self.conn = make_conn(self.org)

    def provider(self, routes):
        p = get_rmm_provider(self.conn)
        p.session.request = mock.Mock(side_effect=routes)
        return p

    def test_registered(self):
        self.assertIs(RMM_PROVIDER_REGISTRY['kaseya_vsa'], KaseyaVSAProvider)

    def test_basic_auth_with_token_id_and_secret(self):
        routes = Routes()
        p = self.provider(routes)
        self.assertTrue(p.test_connection())
        _, url, params, headers = routes.calls[0]
        self.assertEqual(url, 'https://acme.vsax.net/api/v3/devices')
        self.assertEqual(params, {'$top': 1})
        expected = base64.b64encode(f'{TOKEN_ID}:{TOKEN_SECRET}'.encode()).decode()
        self.assertEqual(headers['Authorization'], f'Basic {expected}')
        self.assertNotIn(TOKEN_SECRET, url)

    def test_base_url_with_api_path_is_trimmed(self):
        conn = make_conn(self.org, base_url='https://acme.vsax.net/api/v3/', name='VSA 2')
        self.assertEqual(KaseyaVSAProvider(conn).base_url, 'https://acme.vsax.net')

    def test_missing_credentials_fail_closed(self):
        self.conn.set_credentials({'token_id': TOKEN_ID})
        self.conn.save()
        p = KaseyaVSAProvider(self.conn)
        p.session.request = mock.Mock()
        self.assertFalse(p.test_connection())
        p.session.request.assert_not_called()

    def test_devices_merged_with_assets_and_mapped(self):
        p = self.provider(Routes())
        devices = {d['external_id']: d for d in p.list_devices()}
        d = devices[DEV_ID]
        self.assertEqual(d['device_name'], 'Computer1')
        self.assertEqual(d['hostname'], 'computer1')
        self.assertEqual(d['manufacturer'], 'VMware, Inc.')
        self.assertEqual(d['model'], 'VMware Virtual Platform')
        self.assertEqual(d['serial_number'], 'VMware-55 44')
        self.assertEqual(d['os_type'], 'windows')
        self.assertEqual(d['os_version'], 'Windows 10 Enterprise 10.0.15063.0')
        self.assertEqual(d['device_type'], 'workstation')
        self.assertEqual(d['ip_address'], '192.168.1.1')
        self.assertEqual(d['mac_address'], '0A:00:27:00:00:10')
        self.assertTrue(d['is_online'])
        self.assertEqual(d['last_seen'].year, 2017)
        self.assertEqual((d['client_id'], d['client_name']), ('6978', 'Acme Dental'))
        self.assertEqual((d['site_id'], d['site_name']), ('6990', 'Main Office'))
        self.assertNotIn('InstalledSoftware', d['raw_data'])
        # A device without an asset record keeps the device list's facts.
        d2 = devices[DEV2_ID]
        self.assertFalse(d2['is_online'])
        self.assertEqual(d2['os_type'], 'other')
        self.assertIsNone(d2['last_seen'])

    def test_server_os_is_a_server(self):
        p = KaseyaVSAProvider(self.conn)
        asset = dict(ASSET, Description='Windows Server 2022 Standard', AssetInfo=[])
        self.assertEqual(p.normalize_device(dict(asset, **DEVICE))['device_type'], 'server')

    def test_odata_paging_until_total_count(self):
        many = [dict(DEVICE, Identifier=f'dev-{i}', Name=f'PC{i}') for i in range(1203)]
        routes = Routes(devices=many, assets=[])
        p = self.provider(routes)
        self.assertEqual(len(p.list_devices()), 1203)
        skips = [c[2]['$skip'] for c in routes.calls if c[1].endswith('/api/v3/devices')]
        self.assertEqual(skips, [0, 500, 1000])
        self.assertTrue(all(c[2]['$count'] == 'true' for c in routes.calls))
        asset_tops = {c[2]['$top'] for c in routes.calls if c[1].endswith('/api/v3/assets')}
        self.assertEqual(asset_tops, {100})

    def test_unexpected_payload_is_an_error_not_an_empty_list(self):
        p = self.provider(lambda m, u, **kw: _Resp(200, {'Message': 'something else'}))
        with self.assertRaises(ProviderError):
            p.list_devices()

    def test_malformed_json_is_an_error(self):
        p = self.provider(lambda m, u, **kw: _Resp(200, ValueError('not json')))
        with self.assertRaises(ProviderError):
            p.list_devices()
        self.assertFalse(p.test_connection())

    def test_401_is_an_authentication_failure_without_the_secret_in_logs(self):
        p = self.provider(lambda m, u, **kw: _Resp(401, {'Message': 'Unauthorized'}))
        with self.assertLogs('integrations', level='DEBUG') as logs:
            with self.assertRaises(ProviderError) as ctx:
                p.list_devices()
            self.assertFalse(p.test_connection())
        self.assertIn('Authentication failed', str(ctx.exception))
        text = '\n'.join(logs.output)
        self.assertNotIn(TOKEN_SECRET, text)
        self.assertNotIn(base64.b64encode(f'{TOKEN_ID}:{TOKEN_SECRET}'.encode()).decode(), text)

    def test_429_raises_rate_limit_and_session_retries_with_backoff(self):
        p = self.provider(lambda m, u, **kw: _Resp(429))
        with self.assertRaises(ProviderError):
            p.list_devices()
        retry = KaseyaVSAProvider(self.conn).session.get_adapter('https://acme.vsax.net').max_retries
        self.assertIn(429, retry.status_forcelist)
        self.assertGreater(retry.backoff_factor, 0)
        self.assertLessEqual(retry.total, 3)

    def test_timeout_is_a_provider_error(self):
        def boom(method, url, **kw):
            self.assertIsNotNone(kw.get('timeout'))
            raise requests.exceptions.Timeout()
        p = self.provider(boom)
        with self.assertRaises(ProviderError):
            p.list_devices()

    def test_notifications_per_device(self):
        routes = Routes()
        p = self.provider(routes)
        p.list_devices()
        alerts = p.list_alerts()
        self.assertEqual(len(alerts), 2)
        a = alerts[0]
        self.assertEqual((a['external_id'], a['device_id']), ('2750', DEV_ID))
        self.assertEqual(a['severity'], 'critical')
        self.assertEqual(alerts[1]['severity'], 'error')
        self.assertEqual(a['status'], 'active')
        self.assertEqual(a['triggered_at'].year, 2016)
        self.assertNotIn('_device_id', a['raw_data'])
        paths = [c[1] for c in routes.calls if c[1].endswith('/notifications')]
        self.assertEqual(len(paths), 2)

    def test_notifications_are_bounded_per_sync(self):
        routes = Routes(notifications={})
        p = self.provider(routes)
        p._device_ids = [f'd{i}' for i in range(5)]
        with mock.patch.object(KaseyaVSAProvider, 'ALERT_DEVICE_LIMIT', 3):
            p.list_alerts()
        self.assertEqual(len([c for c in routes.calls if c[1].endswith('/notifications')]), 3)

    def test_software_from_the_asset_list_then_from_the_asset_route(self):
        routes = Routes()
        p = self.provider(routes)
        p.list_devices()
        before = len(routes.calls)
        sw = p.list_software(DEV_ID)
        self.assertEqual(len(routes.calls), before, 'no extra call: the asset list carried the software')
        self.assertEqual(sw[0], {'external_id': '', 'name': 'Google Chrome', 'version': '60.0.3112.90',
                                 'vendor': 'Google Inc.', 'install_date': None, 'raw_data': ASSET['InstalledSoftware'][0]})
        fresh = self.provider(routes)
        self.assertEqual(len(fresh.list_software(DEV_ID)), 2)
        self.assertEqual(routes.calls[-1][2], {'include': 'InstalledSoftware'})

    def test_get_device_reads_device_and_asset(self):
        p = self.provider(Routes())
        d = p.get_device(DEV_ID)
        self.assertEqual(d['serial_number'], 'VMware-55 44')
        self.assertTrue(d['is_online'])

    def test_console_link_only_on_the_tenant_host(self):
        from .providers.rmm.console import validated_console_url
        dev = RMMDevice(connection=self.conn, raw_data={'ExternalUrl': ASSET['ExternalUrl']})
        url = KaseyaVSAProvider.device_console_url(self.conn, dev)
        hosts = KaseyaVSAProvider.console_hosts(self.conn)
        self.assertEqual(validated_console_url(url, hosts), ASSET['ExternalUrl'])
        self.assertEqual(validated_console_url('https://evil.example/x', hosts), '')


class KaseyaVSASyncTests(TestCase):
    """The provider through the RMM sync: devices, alerts and software land."""

    def test_full_sync(self):
        org = Organization.objects.create(name='Acme Dental', slug='acme')
        conn = make_conn(org, sync_alerts=True, sync_software=True, map_to_assets=False)
        routes = Routes()
        with mock.patch('requests.Session.request', side_effect=routes):
            from .sync import RMMSync
            stats = RMMSync(conn).sync_all()
        self.assertEqual(stats['devices']['created'], 2)
        self.assertEqual(RMMDevice.objects.filter(connection=conn).count(), 2)
        self.assertEqual(RMMAlert.objects.filter(connection=conn).count(), 2)
        self.assertEqual(RMMSoftware.objects.filter(device__external_id=DEV_ID).count(), 2)
        self.assertEqual(RMMSoftware.objects.filter(device__external_id=DEV2_ID).count(), 0)
        self.assertEqual(stats['software']['errors'], 0)
        self.assertFalse(any('/assets/' in c[1] for c in routes.calls), 'software came from the asset list')
        self.assertTrue(all(c[0] == 'GET' for c in routes.calls))


class KaseyaVSAFormTests(TestCase):
    def test_spec_and_form_fields(self):
        from .forms import RMMConnectionForm
        from .provider_catalog import RMM
        spec = RMM.get('kaseya_vsa')
        self.assertIsNotNone(spec)
        self.assertEqual(set(spec.required), {'kvsa_token_id', 'kvsa_token_secret'})
        self.assertIn('kvsa_token_secret', spec.secrets)
        form = RMMConnectionForm(data={'provider_type': 'kaseya_vsa', 'name': 'VSA',
                                       'base_url': 'https://acme.vsax.net', 'sync_interval_minutes': 60,
                                       'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI,
                                       'kvsa_token_id': ' tid ', 'kvsa_token_secret': 'sec'})
        self.assertTrue(form.is_valid(), form.errors)
        conn = form.save()
        self.assertEqual(conn.get_credentials(), {'token_id': 'tid', 'token_secret': 'sec'})

    def test_token_required(self):
        from .forms import RMMConnectionForm
        form = RMMConnectionForm(data={'provider_type': 'kaseya_vsa', 'name': 'VSA',
                                       'base_url': 'https://acme.vsax.net', 'sync_interval_minutes': 60,
                                       'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI})
        self.assertFalse(form.is_valid())
        self.assertIn('kvsa_token_id', form.errors)
        self.assertIn('kvsa_token_secret', form.errors)
