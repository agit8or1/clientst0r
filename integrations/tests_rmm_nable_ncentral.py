"""63.27: N-able N-central provider. No N-central server is called: the token
exchange (POST /api/auth/authenticate) and the REST routes are mocked with
response shapes from N-able's developer documentation (Device, QueryResponse,
active issues, AuthenticateResponse)."""
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

import requests
from django.test import TestCase

from core.models import Organization

from .models import RMMAlert, RMMConnection, RMMDevice
from .providers.base import AuthenticationError, ProviderError, RateLimitError
from .providers.rmm import RMM_PROVIDER_REGISTRY, get_rmm_provider
from .providers.rmm.nable_ncentral import NableNcentralProvider
from .sync import RMMSync

# A made-up token in JWT form, assembled at run time (not a credential).
JWT = '.'.join(('eyJhbGciOiJIUzI1NiJ9', 'eyJzdWIiOiJhcGktdXNlciJ9', 'c2VjcmV0LXNpZ25hdHVyZS12YWx1ZQ'))


def _recent(minutes=2):
    return (datetime.now(dt_timezone.utc) - timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def device(device_id, **over):
    row = {
        'deviceId': device_id, 'uri': f'/api/devices/{device_id}', 'longName': f'WS-{device_id}',
        'discoveredName': f'ws{device_id}.corp.local', 'deviceClass': 'Workstations - Windows',
        'deviceClassLabel': 'Workstations - Windows', 'description': '', 'isProbe': False, 'osId': 'winnt',
        'supportedOs': 'Microsoft Windows 11 Pro', 'supportedOsLabel': 'Windows 11 Pro',
        'lastLoggedInUser': 'CORP\\jo', 'stillLoggedIn': True, 'licenseMode': 'Professional',
        'orgUnitId': 120, 'soId': 50, 'soName': 'MSP', 'customerId': 101, 'customerName': 'Acme Dental',
        'siteId': 120, 'siteName': 'Main office', 'lastApplianceCheckinTime': _recent(),
    }
    row.update(over)
    return row


def page(items, number=1, size=100, total_pages=1):
    return {'data': items, 'pageNumber': number, 'pageSize': size, 'itemCount': len(items),
            'totalItems': len(items), 'totalPages': total_pages, '_links': {}}


AUTH_OK = {'tokens': {'access': {'token': 'access-1', 'type': 'Bearer', 'expirySeconds': 3600},
                      'refresh': {'token': 'refresh-1', 'type': 'Body', 'expirySeconds': 90000}},
           'refresh': '/api/auth/refresh', 'validate': '/api/auth/validate'}


class Resp:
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


def make_conn(org, **over):
    fields = dict(organization=org, provider_type='nable_ncentral', name='N-central',
                  base_url='https://ncentral.example.test', customer_scope=RMMConnection.CUSTOMER_SCOPE_SINGLE,
                  sync_software=False, map_to_assets=False)
    fields.update(over)
    conn = RMMConnection.objects.create(**fields)
    conn.set_credentials({'api_token': JWT})
    conn.save()
    return conn


class _Case(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Acme Dental', slug='acme-dental')
        self.conn = make_conn(self.org)

    def provider(self, routes, auth=None):
        p = get_rmm_provider(self.conn)
        p.session.post = mock.Mock(side_effect=list(auth or [Resp(200, AUTH_OK)] * 5))
        p.session.request = mock.Mock(side_effect=routes)
        return p


class NcentralAuthTests(_Case):
    def test_registered(self):
        self.assertIs(RMM_PROVIDER_REGISTRY['nable_ncentral'], NableNcentralProvider)

    def test_jwt_exchanged_for_bearer_access_token(self):
        p = self.provider(lambda m, url, **kw: Resp(200, page([])))
        self.assertTrue(p.test_connection())
        post = p.session.post
        self.assertEqual(post.call_args.args[0], 'https://ncentral.example.test/api/auth/authenticate')
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], f'Bearer {JWT}')
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertIsNotNone(post.call_args.kwargs['timeout'])
        call = p.session.request.call_args
        self.assertEqual(call.kwargs['headers']['Authorization'], 'Bearer access-1')
        self.assertEqual(call.kwargs['params'], {'pageNumber': 1, 'pageSize': 1})
        self.assertNotIn(JWT, call.args[1])

    def test_token_reused_then_renewed_after_expiry(self):
        p = self.provider(lambda m, url, **kw: Resp(200, page([])))
        p._get_json('/api/devices')
        p._get_json('/api/devices')
        self.assertEqual(p.session.post.call_count, 1)
        p._token_expires_at = 0
        p._get_json('/api/devices')
        self.assertEqual(p.session.post.call_count, 2)

    def test_401_with_a_held_token_signs_in_once_more(self):
        answers = [Resp(401), Resp(200, page([]))]
        p = self.provider(lambda m, url, **kw: answers.pop(0))
        p._access_token, p._token_expires_at = 'stale', 10 ** 12
        p._get_json('/api/devices')
        self.assertEqual(p.session.post.call_count, 1)

    def test_refused_sign_in_names_status_not_token(self):
        p = self.provider(lambda m, url, **kw: Resp(200, page([])),
                          auth=[Resp(401, {'status': 401, 'message': f'bad token {JWT}'})] * 2)
        with self.assertLogs('integrations', level='ERROR') as logs:
            self.assertFalse(p.test_connection())
        with self.assertRaises(AuthenticationError) as ctx:
            p._token()
        self.assertNotIn(JWT, str(ctx.exception))
        self.assertNotIn(JWT, '\n'.join(logs.output))
        p.session.request.assert_not_called()

    def test_missing_token_fails_closed(self):
        self.conn.set_credentials({})
        self.conn.save()
        p = self.provider(lambda m, url, **kw: Resp(200, page([])))
        with self.assertRaises(AuthenticationError):
            p._token()
        p.session.post.assert_not_called()

    def test_sign_in_transport_error_reports_type_only(self):
        p = self.provider(lambda m, url, **kw: Resp(200, page([])),
                          auth=[requests.exceptions.ConnectionError(f'https://x/?t={JWT}')])
        with self.assertRaises(ProviderError) as ctx:
            p._token()
        self.assertNotIn(JWT, str(ctx.exception))


class NcentralErrorTests(_Case):
    def test_429_is_rate_limit_and_session_retries_with_backoff(self):
        p = self.provider(lambda m, url, **kw: Resp(429))
        with self.assertRaises(RateLimitError):
            p._get_json('/api/devices')
        retry = p.session.get_adapter('https://ncentral.example.test').max_retries
        self.assertIn(429, retry.status_forcelist)
        self.assertGreater(retry.backoff_factor, 0)
        self.assertLessEqual(retry.total, 3)

    def test_timeout(self):
        def boom(m, url, **kw):
            raise requests.exceptions.Timeout()
        p = self.provider(boom)
        with self.assertRaises(ProviderError):
            p.list_devices()

    def test_malformed_json(self):
        p = self.provider(lambda m, url, **kw: Resp(200, ValueError('no json')))
        with self.assertRaises(ProviderError):
            p.list_devices()

    def test_error_message_inside_200(self):
        p = self.provider(lambda m, url, **kw: Resp(200, {'Error Message': 'Internal error'}))
        with self.assertRaises(ProviderError) as ctx:
            p.list_devices()
        self.assertIn('Internal error', str(ctx.exception))

    def test_unexpected_shape(self):
        p = self.provider(lambda m, url, **kw: Resp(200, {'data': 'nope'}))
        with self.assertRaises(ProviderError):
            p.list_devices()

    def test_interactive_test_connection_has_a_short_timeout(self):
        p = self.provider(lambda m, url, **kw: Resp(200, page([])))
        p.test_connection()
        connect, read = p.session.request.call_args.kwargs['timeout']
        self.assertLessEqual(connect, 5)
        self.assertLessEqual(read, 10)


class NcentralDeviceTests(_Case):
    def test_paging_follows_total_pages(self):
        pages = {1: page([device(1), device(2)], 1, 2, 2), 2: page([device(3)], 2, 2, 2)}
        seen = []

        def routes(m, url, **kw):
            seen.append(kw['params']['pageNumber'])
            return Resp(200, pages[kw['params']['pageNumber']])
        p = self.provider(routes)
        rows = p.list_devices(page_size=2)
        self.assertEqual([r['external_id'] for r in rows], ['1', '2', '3'])
        self.assertEqual(seen, [1, 2])

    def test_paging_stops_on_a_full_last_page(self):
        p = self.provider(lambda m, url, **kw: Resp(200, page([device(1), device(2)], 1, 2, 1)))
        self.assertEqual(len(p.list_devices(page_size=2)), 2)
        self.assertEqual(p.session.request.call_count, 1)

    def test_field_mapping(self):
        p = NableNcentralProvider(self.conn)
        d = p.normalize_device(device(7, deviceClass='Servers - Windows', deviceClassLabel='Servers - Windows',
                                      supportedOsLabel='Windows Server 2022', siteId=None, siteName=None))
        self.assertEqual(d['external_id'], '7')
        self.assertEqual(d['device_name'], 'WS-7')
        self.assertEqual(d['hostname'], 'ws7.corp.local')
        self.assertEqual(d['device_type'], 'server')
        self.assertEqual(d['os_type'], 'windows')
        self.assertEqual(d['os_version'], 'Windows Server 2022')
        self.assertEqual((d['client_id'], d['client_name']), ('101', 'Acme Dental'))
        self.assertEqual((d['site_id'], d['site_name']), ('', ''))
        self.assertTrue(d['is_online'])
        self.assertIsNotNone(d['last_seen'])
        self.assertEqual(p.normalize_device(device(8, deviceClassLabel='Laptop - Windows'))['device_type'], 'laptop')

    def test_unknown_or_old_checkin_is_never_online(self):
        p = NableNcentralProvider(self.conn)
        self.assertFalse(p.normalize_device(device(1, lastApplianceCheckinTime=None))['is_online'])
        self.assertFalse(p.normalize_device(device(1, lastApplianceCheckinTime=_recent(240)))['is_online'])

    def test_get_device_adds_assets(self):
        detail = {k: v for k, v in device(9).items()
                  if k not in ('customerName', 'siteId', 'siteName', 'lastLoggedInUser')}
        assets = {'os': {'reportedos': 'Windows 11 Pro', 'version': '10.0.22631'},
                  'computersystem': {'serialnumber': 'SN-9', 'netbiosname': 'WS9', 'model': 'OptiPlex 7090',
                                     'manufacturer': 'Dell Inc.'},
                  'networkadapter': [{'ipaddress': '10.0.0.9', 'macaddress': '00:11:22:33:44:55'}]}

        def routes(m, url, **kw):
            if url.endswith('/api/devices/9'):
                return Resp(200, {'data': detail})
            if url.endswith('/api/devices/9/assets'):
                return Resp(200, {'data': assets})
            raise AssertionError(url)
        d = self.provider(routes).get_device('9')
        self.assertEqual((d['serial_number'], d['manufacturer'], d['model']), ('SN-9', 'Dell Inc.', 'OptiPlex 7090'))
        self.assertEqual((d['ip_address'], d['mac_address']), ('10.0.0.9', '00:11:22:33:44:55'))
        self.assertEqual(d['client_id'], '101')

    def test_device_workspace_field_map(self):
        from types import SimpleNamespace
        from . import rmm_fields
        raw = dict(device(1), _assets={'networkadapter': [{'ipaddress': '10.0.0.9', 'macaddress': 'x'}]})
        f = rmm_fields.facts(SimpleNamespace(connection=self.conn, raw_data=raw))
        self.assertEqual(f['logged_in'], 'CORP\\jo')
        self.assertEqual(f['ips'], ['10.0.0.9'])
        self.assertIn('agent_version', f['unsupported'])

    def test_get_device_without_assets_still_answers(self):
        def routes(m, url, **kw):
            if url.endswith('/assets'):
                return Resp(404)
            return Resp(200, device(4, isProbe=True))
        d = self.provider(routes).get_device('4')
        self.assertEqual(d['external_id'], '4')
        self.assertEqual(d['serial_number'], '')


ISSUE = {'orgUnitId': 120, 'deviceId': 1, 'notificationState': 5, 'serviceId': 11,
         'serviceName': 'Windows UAC Status', 'serviceType': 'AMP', 'taskId': 555, 'serviceItemId': 3,
         '_extra': {'deviceName': 'WS-1', 'licenseMode': 'Professional'}}


def routes_for(devices, issues_by_unit, calls=None):
    def routes(m, url, **kw):
        if calls is not None:
            calls.append(url)
        if url.endswith('/api/devices'):
            return Resp(200, page(devices))
        if url.endswith('/api/customers'):
            return Resp(200, page([{'customerId': 101, 'customerName': 'Acme Dental'}]))
        if url.endswith('/api/sites'):
            return Resp(200, page([{'siteId': 120, 'siteName': 'Main office', 'parentId': 101}]))
        if '/api/org-units/' in url:
            unit = url.split('/api/org-units/')[1].split('/')[0]
            return Resp(200, page(issues_by_unit.get(unit, [])))
        raise AssertionError(url)
    return routes


class NcentralAlertTests(_Case):
    def test_active_issues_per_customer_and_site_deduplicated(self):
        calls = []
        p = self.provider(routes_for([], {'101': [ISSUE], '120': [ISSUE, dict(ISSUE, taskId=556,
                                                                              notificationState=99)]}, calls))
        alerts = p.list_alerts()
        self.assertEqual([a['external_id'] for a in alerts], ['1-555', '1-556'])
        self.assertEqual(alerts[0]['severity'], 'error')
        self.assertEqual(alerts[0]['device_id'], '1')
        self.assertEqual(alerts[0]['status'], 'active')
        self.assertIn('Windows UAC Status', alerts[0]['message'])
        self.assertEqual(alerts[1]['severity'], 'warning', 'an unknown state is never info')
        self.assertTrue(any('/api/org-units/101/active-issues' in c for c in calls))
        self.assertTrue(any('/api/org-units/120/active-issues' in c for c in calls))

    def test_resolved_request_returns_none_without_calls(self):
        p = self.provider(routes_for([], {}))
        self.assertEqual(p.list_alerts(status='resolved'), [])
        p.session.request.assert_not_called()


class NcentralSyncTests(_Case):
    def test_sync_stores_devices_and_alerts_without_secret_in_logs(self):
        routes = routes_for([device(1), device(2, lastApplianceCheckinTime=None)], {'101': [ISSUE]})
        with mock.patch.object(NableNcentralProvider, '_authenticate',
                               lambda self, jwt: setattr(self, '_access_token', 'a') or
                               setattr(self, '_token_expires_at', 10 ** 12)), \
                mock.patch('requests.Session.request', side_effect=lambda m, url, **kw: routes(m, url, **kw)), \
                self.assertLogs('integrations', level='DEBUG') as logs:
            stats = RMMSync(self.conn).sync_all()
        self.assertEqual(stats['devices']['created'], 2)
        self.assertEqual(stats['alerts']['created'], 1)
        d1 = RMMDevice.objects.get(connection=self.conn, external_id='1')
        self.assertTrue(d1.is_online)
        self.assertFalse(RMMDevice.objects.get(connection=self.conn, external_id='2').is_online)
        self.assertEqual(RMMAlert.objects.get(connection=self.conn).device, d1)
        self.assertNotIn(JWT, '\n'.join(logs.output))
