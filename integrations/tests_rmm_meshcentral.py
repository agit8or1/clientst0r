"""MeshCentral provider (63.32): the read-only /control.ashx WebSocket client.

Message shapes follow MeshCentral's own source (meshuser.js 'nodes' /
serverCommandMeshes / serverCommandLastConnects, webserver.js close causes,
meshctrl.js x-meshauth); see integrations/providers/rmm/meshcentral.py.
Three layers: the provider against a scripted fake session (sign-in,
paging, mapping, errors, retries, socket always closed, read-only); the
transport with websocket-client mocked (connection arguments, outbound guard,
TLS, error mapping, close); and websocket-client's real frame reader over a
socket pair (size cap, fragments, ping, deadline).
"""
import base64
import json
import socket
import ssl
import struct
import time
from collections import deque
from datetime import datetime, timezone
from unittest import mock

import websocket

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.models import Organization
from integrations.models import RMMConnection, RMMDevice
from integrations.providers.base import AuthenticationError, ProviderError, RateLimitError
from integrations.providers.rmm import RMM_PROVIDER_REGISTRY, get_rmm_provider
from integrations.providers.rmm import meshcentral as mc
from integrations.providers.rmm.meshcentral import (
    MeshCentralProvider, MeshProtocolError, MeshSocket, _BoundedSocket, _CappedWebSocket,
)
from integrations.sync import RMMSync
from integrations.tests_provider_screens import SECRET, TEST_MIDDLEWARE, _AdminCase

PASSWORD = 'meshcentral-test-password'
MESH_A = 'mesh//AaAaAaAa'
MESH_B = 'mesh//BbBbBbBb'
MESHES = [{'_id': MESH_A, 'name': 'Alpha Dental', 'mtype': 2, 'desc': ''},
          {'_id': MESH_B, 'name': 'Beta Law', 'mtype': 2, 'desc': ''}]
NODE_WIN = {'_id': 'node//Win1@x$y', 'name': 'FRONTDESK', 'rname': 'frontdesk', 'host': None,
            'ip': '203.0.113.7', 'osdesc': 'Windows 11 Pro - 23H2/22631', 'icon': 1, 'conn': 1, 'pwr': 1,
            'agent': {'ver': 0, 'id': 4, 'caps': 15}, 'links': {'user//admin': {'rights': 4294967295}},
            'sessions': {'kvm': {'user//admin': 1}}}
NODE_LINUX = {'_id': 'node//Lin2', 'name': 'web01', 'rname': 'web01.example', 'ip': '::ffff:198.51.100.4',
              'osdesc': 'Ubuntu 24.04.1 LTS', 'icon': 4, 'agent': {'ver': 0, 'id': 6, 'caps': 15}}
NODE_PHONE = {'_id': 'node//Ph3', 'name': 'Pixel', 'icon': 3, 'agent': {'id': 14}}
LASTCONNECTS = {'node//Lin2': 1765900000000}


class FakeSession(MeshSocket):
    """MeshSocket without a network: answers from a responder, records sends."""

    instances = []
    responder = None          # message -> list of messages to queue
    greeting = None           # messages queued on open
    open_error = None         # exception (or list of exceptions, one per attempt) raised by open()

    def __init__(self, url, headers, **kw):
        super().__init__(url, headers, **kw)
        self.sent, self.queue, self.closed = [], deque(), False
        FakeSession.instances.append(self)

    def open(self):
        err = FakeSession.open_error
        if isinstance(err, list):
            err = err.pop(0) if err else None
        if err is not None:
            raise err
        self.queue.extend(FakeSession.greeting if FakeSession.greeting is not None else [
            {'action': 'serverinfo', 'serverinfo': {'name': 'mesh'}},
            {'action': 'userinfo', 'userinfo': {'_id': 'user//sync'}}])

    def send_json(self, message):
        if message.get('action') not in mc.READ_ACTIONS:
            raise ProviderError('read-only')
        self.sent.append(message)
        self.queue.extend((FakeSession.responder or standard_responder)(message))

    def recv_json(self):
        if not self.queue:
            raise mc._Transient('MeshCentral did not answer in time.')
        return self.queue.popleft()

    def close(self):
        self.closed = True


def standard_responder(message, nodes=None, lastconnects=None, chatter=True):
    nodes = nodes if nodes is not None else {MESH_A: [NODE_WIN, NODE_PHONE], MESH_B: [NODE_LINUX]}
    out = [{'action': 'event', 'event': {'etype': 'node', 'action': 'nodeconnect'}}] if chatter else []
    action = message['action']
    if action == 'meshes':
        out.append({'action': 'meshes', 'meshes': MESHES, 'tag': message.get('tag')})
    elif action == 'nodes':
        if message.get('id'):
            found = {m: [n for n in ns if n['_id'] == message['id']] for m, ns in nodes.items()}
            found = {m: ns for m, ns in found.items() if ns}
            out.append({'action': 'nodes', 'responseid': message['responseid'], 'nodes': found})
        else:
            out.append({'action': 'nodes', 'responseid': message['responseid'], 'nodes': nodes})
    elif action == 'lastconnects':
        out.append({'action': 'lastconnects', 'lastconnects': lastconnects if lastconnects is not None
                    else LASTCONNECTS, 'tag': message.get('tag')})
    elif action == 'lastconnect':
        out.append({'action': 'lastconnect', 'nodeid': message['nodeid'], 'time': 1765000000000,
                    'addr': '198.51.100.4:51000'})
    return out


class _ProviderCase(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='MSP', slug='msp-mesh')
        self.conn = RMMConnection.objects.create(
            organization=self.org, provider_type='meshcentral', name='Mesh', base_url='https://mesh.example.test/',
            customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI)
        self.conn.set_credentials({'username': '~t:AbCdEf', 'password': PASSWORD})
        self.conn.save()
        FakeSession.instances = []
        FakeSession.responder = None
        FakeSession.greeting = None
        FakeSession.open_error = None
        self.provider = get_rmm_provider(self.conn)
        self.provider.socket_class = FakeSession
        self.provider.sleep = lambda s: None

    def sent_actions(self):
        return [m['action'] for s in FakeSession.instances for m in s.sent]


class MeshCentralAuthTests(_ProviderCase):
    def test_registered_and_read_only_flags(self):
        self.assertIs(RMM_PROVIDER_REGISTRY['meshcentral'], MeshCentralProvider)
        self.assertFalse(MeshCentralProvider.supports_alerts)
        self.assertFalse(MeshCentralProvider.supports_software)

    def test_x_meshauth_header_like_meshctrl(self):
        self.assertTrue(self.provider.test_connection())
        header = FakeSession.instances[0].headers['x-meshauth']
        user, pw = header.split(',')
        self.assertEqual(base64.b64decode(user).decode(), '~t:AbCdEf')
        self.assertEqual(base64.b64decode(pw).decode(), PASSWORD)
        self.assertTrue(FakeSession.instances[0].closed)
        self.assertEqual(FakeSession.instances[0].path, '/control.ashx')

    def test_domain_path_kept(self):
        ws = MeshSocket('https://mesh.example.test/tenant1/', {}, connect_timeout=1, read_timeout=1,
                        deadline=time.monotonic() + 1)
        self.assertEqual(ws.path, '/tenant1/control.ashx')

    def test_missing_credentials(self):
        self.conn.set_credentials({'username': 'x'})
        self.conn.save()
        p = get_rmm_provider(self.conn)
        with self.assertRaises(AuthenticationError):
            p._get_auth_headers()

    def _closed_with(self, **close):
        FakeSession.greeting = [{'action': 'close', **close}]
        with self.assertRaises(ProviderError) as cm:
            self.provider.list_devices()
        self.assertTrue(FakeSession.instances[-1].closed)
        return cm.exception

    def test_bad_password(self):
        e = self._closed_with(cause='noauth', msg='noauth')
        self.assertIsInstance(e, AuthenticationError)
        self.assertEqual(len(FakeSession.instances), 1, 'a refused sign-in is not retried')

    def test_second_factor_needs_login_token(self):
        e = self._closed_with(cause='noauth', msg='tokenrequired')
        self.assertIsInstance(e, AuthenticationError)
        self.assertIn('login token', str(e))

    def test_banned_is_rate_limit(self):
        self.assertIsInstance(self._closed_with(cause='banned'), RateLimitError)

    def test_locked_and_notools(self):
        self.assertIn('locked', str(self._closed_with(cause='locked')))
        self.assertIn('tools', str(self._closed_with(cause='notools', msg='notools')))

    def test_url_key_domain_refused(self):
        e = self._closed_with(cause='noauth', msg='nokey')
        self.assertNotIsInstance(e, AuthenticationError)
        self.assertIn('URL', str(e))

    def test_closed_before_userinfo_is_auth_failure(self):
        FakeSession.greeting = [{'action': 'serverinfo', 'serverinfo': {}}]

        class Closing(FakeSession):
            def recv_json(self):
                if not self.queue:
                    raise mc._Transient('MeshCentral closed the connection.')
                return self.queue.popleft()
        self.provider.socket_class = Closing
        with self.assertRaises(AuthenticationError):
            self.provider.list_devices()

    def test_test_connection_false_and_no_secret_logged(self):
        FakeSession.greeting = [{'action': 'close', 'cause': 'noauth', 'msg': 'noauth'}]
        with self.assertLogs('integrations', level='DEBUG') as logs:
            self.assertFalse(self.provider.test_connection())
        text = '\n'.join(logs.output)
        self.assertNotIn(PASSWORD, text)
        self.assertNotIn(base64.b64encode(PASSWORD.encode()).decode(), text)

    def test_http_refused(self):
        with self.assertRaises(ProviderError):
            MeshSocket('http://mesh.example.test', {}, connect_timeout=1, read_timeout=1,
                       deadline=time.monotonic() + 1)

    def test_internal_address_refused_without_opt_in(self):
        with override_settings(ALLOW_PRIVATE_IP_INTEGRATIONS=False):
            ws = MeshSocket('https://127.0.0.1:4443', {}, connect_timeout=1, read_timeout=1,
                            deadline=time.monotonic() + 2)
            with self.assertRaises(ProviderError):
                ws.open()
            self.assertIsNone(ws.sock)


class MeshCentralDeviceTests(_ProviderCase):
    def test_devices_groups_and_mapping(self):
        devices = {d['external_id']: d for d in self.provider.list_devices()}
        self.assertEqual(set(devices), {'node//Win1@x$y', 'node//Lin2', 'node//Ph3'})
        self.assertEqual(self.sent_actions(), ['meshes', 'nodes', 'lastconnects'])
        win, lin, ph = devices['node//Win1@x$y'], devices['node//Lin2'], devices['node//Ph3']
        self.assertEqual((win['device_name'], win['hostname'], win['device_type'], win['os_type']),
                         ('FRONTDESK', 'frontdesk', 'workstation', 'windows'))
        self.assertEqual(win['os_version'], 'Windows 11 Pro - 23H2/22631')
        self.assertEqual(win['ip_address'], '203.0.113.7')
        self.assertTrue(win['is_online'])
        self.assertLess(abs((datetime.now(timezone.utc) - win['last_seen']).total_seconds()), 60)
        self.assertEqual((win['client_id'], win['client_name']), (MESH_A, 'Alpha Dental'))
        self.assertEqual((win['site_id'], win['site_name']), ('', ''))
        for dropped in ('links', 'sessions'):
            self.assertNotIn(dropped, win['raw_data'])
        self.assertEqual((lin['device_type'], lin['os_type'], lin['ip_address'], lin['is_online']),
                         ('server', 'linux', '198.51.100.4', False))
        self.assertEqual(lin['last_seen'], datetime.fromtimestamp(1765900000, tz=timezone.utc))
        self.assertEqual((lin['client_id'], lin['client_name']), (MESH_B, 'Beta Law'))
        # No OS description: the agent type decides; no last connection known.
        self.assertEqual((ph['device_type'], ph['os_type'], ph['last_seen'], ph['ip_address']),
                         ('mobile', 'android', None, None))
        self.assertTrue(all(s.closed for s in FakeSession.instances))

    def test_paging_when_server_limits_the_view(self):
        nodes = [dict(NODE_LINUX, _id=f'node//n{i}') for i in range(5)]
        FakeSession.greeting = [{'action': 'serverinfo', 'serverinfo': {'maxdeviceview': 2}},
                                {'action': 'userinfo', 'userinfo': {}}]

        def responder(m):
            if m['action'] == 'nodes':
                page = nodes[m['skip']:m['skip'] + m['limit']]
                return [{'action': 'nodes', 'responseid': m['responseid'], 'nodes': {MESH_B: page},
                         'skip': m['skip'], 'limit': m['limit']}]
            return standard_responder(m, lastconnects={})
        FakeSession.responder = responder
        devices = self.provider.list_devices()
        self.assertEqual(len(devices), 5)
        pages = [(m['skip'], m['limit']) for m in FakeSession.instances[0].sent if m['action'] == 'nodes']
        self.assertEqual(pages, [(0, 2), (2, 2), (4, 2)])

    def test_missing_lastconnects_does_not_fail_the_sync(self):
        self.provider.LASTCONNECT_WAIT = 0.05
        FakeSession.responder = lambda m: [] if m['action'] == 'lastconnects' else standard_responder(m)
        devices = self.provider.list_devices()
        self.assertEqual(len(devices), 3)

    def test_server_error_result(self):
        FakeSession.responder = lambda m: ([{'action': 'nodes', 'responseid': m['responseid'],
                                             'result': 'Invalid group id'}] if m['action'] == 'nodes'
                                           else standard_responder(m))
        with self.assertRaisesRegex(ProviderError, 'Invalid group id'):
            self.provider.list_devices()

    def test_malformed_nodes(self):
        FakeSession.responder = lambda m: ([{'action': 'nodes', 'responseid': m['responseid'], 'nodes': []}]
                                           if m['action'] == 'nodes' else standard_responder(m))
        with self.assertRaises(MeshProtocolError):
            self.provider.list_devices()

    def test_timeout_retried_then_reported(self):
        FakeSession.open_error = [mc._Transient('Could not connect'), mc._Transient('Could not connect'),
                                  mc._Transient('Could not connect')]
        with self.assertRaisesRegex(ProviderError, 'Could not connect'):
            self.provider.list_devices()
        self.assertEqual(len(FakeSession.instances), 3, 'one try and two retries')
        self.assertTrue(all(s.closed for s in FakeSession.instances))

    def test_transient_then_success(self):
        FakeSession.open_error = [mc._Transient('reset')]
        self.assertEqual(len(self.provider.list_devices()), 3)
        self.assertEqual(len(FakeSession.instances), 2)

    def test_interactive_test_connection_single_retry(self):
        FakeSession.open_error = [mc._Transient('x')] * 5
        self.assertFalse(self.provider.test_connection())
        self.assertEqual(len(FakeSession.instances), 2)

    def test_get_device(self):
        d = self.provider.get_device('node//Lin2')
        self.assertEqual((d['external_id'], d['client_name']), ('node//Lin2', 'Beta Law'))
        self.assertEqual(d['last_seen'], datetime.fromtimestamp(1765000000, tz=timezone.utc))
        sent = FakeSession.instances[0].sent
        self.assertEqual([m['action'] for m in sent], ['meshes', 'nodes', 'lastconnect'])
        self.assertEqual(sent[1]['id'], 'node//Lin2')
        with self.assertRaisesRegex(ProviderError, 'not found'):
            self.provider.get_device('node//gone')
        with self.assertRaises(ProviderError):
            self.provider.get_device('../../etc')

    def test_no_alerts(self):
        self.assertEqual(self.provider.list_alerts(), [])
        self.assertEqual(self.sent_actions(), [])

    def test_only_read_actions_can_be_sent(self):
        ws = MeshSocket('https://mesh.example.test', {}, connect_timeout=1, read_timeout=1,
                        deadline=time.monotonic() + 1)
        for action in ('runcommands', 'wakedevices', 'removedevices', 'changedevice', 'poweraction', 'msg'):
            with self.assertRaises(ProviderError):
                ws.send_json({'action': action})
        self.assertEqual(mc.READ_ACTIONS, {'meshes', 'nodes', 'lastconnects', 'lastconnect'})

    def test_console_link(self):
        dev = RMMDevice(connection=self.conn, organization=self.org, external_id='node//Win1@x$y')
        url = MeshCentralProvider.device_console_url(self.conn, dev)
        self.assertEqual(url, 'https://mesh.example.test/?viewmode=10&gotonode=Win1%40x%24y')
        self.assertEqual(MeshCentralProvider.console_hosts(self.conn), {'mesh.example.test'})

    def test_sync_files_devices_per_group(self):
        sync = RMMSync(self.conn)
        sync.provider.socket_class = FakeSession
        sync.provider.sleep = lambda s: None
        self.conn.sync_alerts = True
        self.conn.sync_software = False
        self.conn.map_to_assets = False
        self.conn.save()
        sync.sync_devices()
        sync.sync_alerts()
        stored = {d.external_id: d for d in RMMDevice.objects.filter(connection=self.conn)}
        self.assertEqual(set(stored), {'node//Win1@x$y', 'node//Lin2', 'node//Ph3'})
        self.assertEqual(stored['node//Lin2'].client_name, 'Beta Law')
        self.assertEqual(stored['node//Lin2'].client_id, MESH_B)
        self.assertEqual(sync.stats['devices']['errors'], 0)
        self.assertEqual(sync.stats['alerts']['errors'], 0)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MeshCentralScreenTests(_AdminCase):
    def test_create_and_edit_keeps_password(self):
        self.global_view()
        data = {'name': 'Mesh', 'base_url': 'https://mesh.example.test', 'owner': '',
                'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI, 'sync_interval_minutes': 60,
                'provider_type': 'meshcentral'}
        url = reverse('integrations:rmm_provider_new', args=['meshcentral'])
        r = self.client.post(url, dict(data, mesh_username='~t:tok'))
        self.assertEqual(r.status_code, 200, 'password is required')
        r = self.client.post(url, dict(data, mesh_username='~t:tok', mesh_password=SECRET))
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        conn = RMMConnection.objects.get(name='Mesh')
        self.assertEqual(conn.provider_type, 'meshcentral')
        self.assertEqual(conn.get_credentials(), {'username': '~t:tok', 'password': SECRET})
        edit = reverse('integrations:rmm_edit', args=[conn.pk])
        body = self.client.get(edit).content.decode()
        self.assertIn('Edit MeshCentral connection', body)
        self.assertNotIn(SECRET, body)
        r = self.client.post(edit, dict(data, name='Mesh 2', mesh_username='~t:tok2', mesh_password=''))
        self.assertEqual(r.status_code, 302, r.content.decode()[:800])
        self.assertEqual(RMMConnection.objects.get(pk=conn.pk).get_credentials(),
                         {'username': '~t:tok2', 'password': SECRET})


# --- Transport on websocket-client (mocked) ---------------------------------------------

def _fake_tls():
    tls = mock.MagicMock(name='tls')
    tls.gettimeout.return_value = 5
    return tls


class _MockedTransport(MeshSocket):
    """MeshSocket with the TCP/TLS step and websocket.create_connection mocked."""

    tls = None
    library_ws = None
    connect_error = None
    calls = []

    def _connect_tls(self):
        type(self).tls = _fake_tls()
        return type(self).tls

    def create_connection(self, url, **kwargs):  # replaces the staticmethod
        _MockedTransport.calls.append((url, kwargs))
        if _MockedTransport.connect_error is not None:
            raise _MockedTransport.connect_error
        return _MockedTransport.library_ws


def _library_ws(*messages):
    """A mocked websocket-client WebSocket answering recv_data from `messages`."""
    ws = mock.MagicMock(name='WebSocket')
    ws.recv_data.side_effect = list(messages)
    return ws


class MeshSocketTransportTests(SimpleTestCase):
    def setUp(self):
        _MockedTransport.calls = []
        _MockedTransport.connect_error = None
        _MockedTransport.library_ws = _library_ws()
        self.ws = _MockedTransport('https://mesh.example.test/', {'x-meshauth': 'dQ==,cA=='}, connect_timeout=4,
                                   read_timeout=2, deadline=time.monotonic() + 30)

    def test_connection_arguments(self):
        self.ws.open()
        (url, kw), = _MockedTransport.calls
        self.assertEqual(url, 'wss://mesh.example.test:443/control.ashx')
        self.assertTrue(0 < kw['timeout'] <= 4)
        self.assertIsInstance(kw['socket'], _BoundedSocket)
        self.assertIs(kw['socket']._sock, _MockedTransport.tls, 'the checked, TLS-verified socket is used')
        self.assertEqual(kw['sslopt'], {'cert_reqs': ssl.CERT_REQUIRED, 'check_hostname': True})
        self.assertEqual(kw['header']['x-meshauth'], 'dQ==,cA==')
        self.assertTrue(kw['suppress_origin'])
        self.assertEqual(kw['redirect_limit'], 0, 'a redirect would connect without the guard')
        self.assertIs(kw['class_'], _CappedWebSocket)
        self.assertIsNone(kw['socket'].handshake_limit, 'the upgrade byte budget ends with the upgrade')
        self.assertIs(self.ws.sock, _MockedTransport.library_ws)

    def test_ipv6_and_port_in_url(self):
        ws = _MockedTransport('https://[2001:db8::5]:4443/t1', {}, connect_timeout=1, read_timeout=1,
                              deadline=time.monotonic() + 5)
        ws.open()
        self.assertEqual(_MockedTransport.calls[-1][0], 'wss://[2001:db8::5]:4443/t1/control.ashx')

    def test_close_closes_library_socket_and_tls(self):
        self.ws.open()
        lib, tls = self.ws.sock, _MockedTransport.tls
        self.ws.close()
        lib.close.assert_called_once()
        tls.close.assert_called_once()
        self.assertIsNone(self.ws.sock)
        self.ws.close()  # idempotent
        lib.close.assert_called_once()

    def test_close_survives_a_failing_goodbye(self):
        self.ws.open()
        self.ws.sock.close.side_effect = MeshProtocolError('bad frame during close')
        tls = _MockedTransport.tls
        self.ws.close()
        tls.close.assert_called_once()

    def test_upgrade_refusals(self):
        def bad(status):
            return websocket.WebSocketBadStatusException('Handshake status %d', status)
        cases = ((bad(401), AuthenticationError), (bad(403), AuthenticationError), (bad(429), RateLimitError),
                 (bad(404), ProviderError), (bad(503), mc._Transient),
                 (websocket.WebSocketTimeoutException('timed out'), mc._Transient),
                 (websocket.WebSocketConnectionClosedException('lost'), mc._Transient),
                 (websocket.WebSocketException('Invalid WebSocket Header'), MeshProtocolError),
                 (ConnectionResetError('reset'), mc._Transient))
        for error, exc in cases:
            with self.subTest(error=repr(error)):
                _MockedTransport.connect_error = error
                with self.assertRaises(exc):
                    self.ws.open()
                tls = _MockedTransport.tls
                self.ws.close()
                tls.close.assert_called_once()

    def test_redirect_refused(self):
        _MockedTransport.connect_error = websocket.WebSocketException('Redirect limit exhausted')
        with self.assertRaisesRegex(ProviderError, 'redirected'):
            self.ws.open()

    def test_header_injection_refused_before_connecting(self):
        self.ws.headers = {'x-meshauth': 'a\r\nEvil: 1'}
        with mock.patch.object(_MockedTransport, '_connect_tls') as tls:
            with self.assertRaises(ProviderError):
                self.ws.open()
        tls.assert_not_called()
        self.assertEqual(_MockedTransport.calls, [])

    def test_messages_and_timeouts(self):
        _MockedTransport.library_ws = _library_ws(
            (websocket.ABNF.OPCODE_BINARY, b'\x00\x01'),
            (websocket.ABNF.OPCODE_TEXT, b'[1, 2]'),
            (websocket.ABNF.OPCODE_TEXT, '{"action": "serverinfo"}'.encode()),
            (websocket.ABNF.OPCODE_TEXT, b'not json'),
            (websocket.ABNF.OPCODE_TEXT, b'\xff\xfe'),
            websocket.WebSocketTimeoutException('timed out'),
            websocket.WebSocketPayloadException('cannot decode'),
            websocket.WebSocketProtocolException('rsv is not implemented, yet'),
            (websocket.ABNF.OPCODE_CLOSE, b'\x03\xe8'),
            websocket.WebSocketConnectionClosedException('lost'))
        self.ws.open()
        self.assertEqual(self.ws.recv_json(), {'action': 'serverinfo'}, 'binary and non-object messages skipped')
        for call in self.ws.sock.settimeout.call_args_list:
            self.assertTrue(0 < call.args[0] <= 2)
        with self.assertRaisesRegex(MeshProtocolError, 'JSON'):
            self.ws.recv_json()
        with self.assertRaisesRegex(MeshProtocolError, 'UTF-8'):
            self.ws.recv_json()
        with self.assertRaisesRegex(mc._Transient, 'in time'):
            self.ws.recv_json()
        with self.assertRaises(MeshProtocolError):
            self.ws.recv_json()
        with self.assertRaises(MeshProtocolError):
            self.ws.recv_json()
        with self.assertRaisesRegex(mc._Transient, 'closed'):
            self.ws.recv_json()
        with self.assertRaisesRegex(mc._Transient, 'closed'):
            self.ws.recv_json()

    def test_overall_deadline_before_any_read(self):
        self.ws.open()
        self.ws.deadline = time.monotonic() - 1
        with self.assertRaisesRegex(mc._Transient, 'in time'):
            self.ws.recv_json()
        self.ws.sock.recv_data.assert_not_called()

    def test_send_json_text_and_read_only(self):
        self.ws.open()
        self.ws.send_json({'action': 'meshes', 'tag': 'x'})
        self.ws.sock.send.assert_called_once_with(json.dumps({'action': 'meshes', 'tag': 'x'}))
        for action in ('runcommands', 'wakedevices', 'removedevices', 'changedevice', 'poweraction', 'msg'):
            with self.assertRaises(ProviderError):
                self.ws.send_json({'action': action})
        self.ws.sock.send.assert_called_once()
        self.ws.sock.send.side_effect = websocket.WebSocketTimeoutException('timed out')
        with self.assertRaisesRegex(mc._Transient, 'timed out'):
            self.ws.send_json({'action': 'nodes'})


class MeshProviderOnMockedTransportTests(_ProviderCase):
    """The provider's session loop over the mocked library: close on every path."""

    def setUp(self):
        super().setUp()
        _MockedTransport.calls = []
        _MockedTransport.connect_error = None
        self.provider.socket_class = _MockedTransport

    def test_close_on_protocol_error_mid_session(self):
        _MockedTransport.library_ws = _library_ws(websocket.WebSocketProtocolException('Illegal frame'))
        with self.assertRaises(MeshProtocolError):
            self.provider.list_devices()
        _MockedTransport.library_ws.close.assert_called_once()
        _MockedTransport.tls.close.assert_called_once()

    def test_sign_in_and_devices_through_the_library(self):
        def text(msg):
            return (websocket.ABNF.OPCODE_TEXT, json.dumps(msg).encode())
        lib = _library_ws(text({'action': 'serverinfo', 'serverinfo': {}}), text({'action': 'userinfo'}),
                          text({'action': 'meshes', 'meshes': MESHES}),
                          text({'action': 'nodes', 'responseid': mc.RESPONSE_ID, 'nodes': {MESH_B: [NODE_LINUX]}}),
                          text({'action': 'lastconnects', 'lastconnects': LASTCONNECTS}))
        _MockedTransport.library_ws = lib
        devices = self.provider.list_devices()
        self.assertEqual([d['external_id'] for d in devices], ['node//Lin2'])
        sent = [json.loads(c.args[0])['action'] for c in lib.send.call_args_list]
        self.assertEqual(sent, ['meshes', 'nodes', 'lastconnects'])
        header = _MockedTransport.calls[0][1]['header']['x-meshauth']
        self.assertEqual(base64.b64decode(header.split(',')[1]).decode(), PASSWORD)
        lib.close.assert_called_once()

    def test_server_error_retried_and_closed(self):
        _MockedTransport.connect_error = websocket.WebSocketBadStatusException('Handshake status %d', 502)
        with self.assertRaisesRegex(ProviderError, 'HTTP 502'):
            self.provider.list_devices()
        self.assertEqual(len(_MockedTransport.calls), 3, 'one try and two retries')

    def test_refused_upgrade_not_retried(self):
        _MockedTransport.connect_error = websocket.WebSocketBadStatusException('Handshake status %d', 401)
        with self.assertRaises(AuthenticationError):
            self.provider.list_devices()
        self.assertEqual(len(_MockedTransport.calls), 1)


class MeshSocketGuardTests(SimpleTestCase):
    """The outbound guard runs before websocket-client sees anything."""

    def _ws(self, url='https://mesh.example.test'):
        ws = MeshSocket(url, {}, connect_timeout=1, read_timeout=1, deadline=time.monotonic() + 5)
        ws.create_connection = mock.Mock(side_effect=AssertionError('library must not be reached'))
        return ws

    def test_refused_address_never_reaches_the_library(self):
        with override_settings(ALLOW_PRIVATE_IP_INTEGRATIONS=False):
            ws = self._ws('https://127.0.0.1:4443')
            with mock.patch.object(mc.socket, 'create_connection') as tcp:
                with self.assertRaisesRegex(ProviderError, 'not allowed'):
                    ws.open()
            tcp.assert_not_called()
            ws.create_connection.assert_not_called()
            self.assertIsNone(ws.sock)

    def test_connects_to_checked_address_and_verifies_tls(self):
        raw = mock.MagicMock(name='raw')
        raw.getpeername.return_value = ('93.184.215.14', 443)
        ctx = mock.MagicMock(name='ctx')
        ws = self._ws()
        ws.create_connection = mock.Mock(return_value=mock.MagicMock())
        with mock.patch.object(mc, 'resolve_public_addresses', return_value=['93.184.215.14']) as resolve, \
                mock.patch.object(mc.socket, 'create_connection', return_value=raw) as tcp, \
                mock.patch.object(mc.ssl, 'create_default_context', return_value=ctx):
            ws.open()
        self.assertEqual(resolve.call_args.args[:2], ('mesh.example.test', 443))
        self.assertEqual(tcp.call_args.args[0], ('93.184.215.14', 443))
        ctx.wrap_socket.assert_called_once_with(raw, server_hostname='mesh.example.test')
        self.assertEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)  # never TLS 1.0 or 1.1
        self.assertIs(ws.create_connection.call_args.kwargs['socket']._sock, ctx.wrap_socket.return_value)
        # The default context verifies certificates and host names.
        default = ssl.create_default_context()
        self.assertEqual((default.verify_mode, default.check_hostname), (ssl.CERT_REQUIRED, True))

    def test_unexpected_peer_refused(self):
        raw = mock.MagicMock(name='raw')
        raw.getpeername.return_value = ('10.9.9.9', 443)
        ws = self._ws()
        with mock.patch.object(mc, 'resolve_public_addresses', return_value=['93.184.215.14']), \
                mock.patch.object(mc.socket, 'create_connection', return_value=raw):
            with self.assertRaisesRegex(ProviderError, 'peer'):
                ws.open()
        raw.close.assert_called_once()
        ws.create_connection.assert_not_called()

    def test_untrusted_certificate(self):
        raw = mock.MagicMock(name='raw')
        raw.getpeername.return_value = ('93.184.215.14', 443)
        ctx = mock.MagicMock(name='ctx')
        err = ssl.SSLCertVerificationError('verify failed')
        err.verify_message = 'self-signed certificate'
        ctx.wrap_socket.side_effect = err
        ws = self._ws()
        with mock.patch.object(mc, 'resolve_public_addresses', return_value=['93.184.215.14']), \
                mock.patch.object(mc.socket, 'create_connection', return_value=raw), \
                mock.patch.object(mc.ssl, 'create_default_context', return_value=ctx):
            with self.assertRaisesRegex(ProviderError, 'certificate not trusted'):
                ws.open()
        raw.close.assert_called_once()
        ws.create_connection.assert_not_called()

    def test_upgrade_response_budget(self):
        a, b = socket.socketpair()
        try:
            bounded = _BoundedSocket(a, lambda: time.monotonic() + 5, handshake_limit=10)
            b.sendall(b'x' * 32)
            with self.assertRaisesRegex(MeshProtocolError, 'oversized'):
                while True:
                    bounded.recv(8)
        finally:
            a.close()
            b.close()

    def test_bounded_socket_honours_the_deadline(self):
        a, b = socket.socketpair()
        try:
            a.settimeout(30)
            bounded = _BoundedSocket(a, lambda: time.monotonic() + 0.2, handshake_limit=None)
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                bounded.recv(8)
            self.assertLess(time.monotonic() - start, 3)
            with self.assertRaises(TimeoutError):
                _BoundedSocket(a, lambda: time.monotonic() - 1, None).recv(8)
        finally:
            a.close()
            b.close()


# --- websocket-client's real frame reader over a socket pair -------------------------------

def _server_frame(opcode, payload, fin=True):
    b0 = (0x80 if fin else 0) | opcode
    n = len(payload)
    if n < 126:
        head = bytes([b0, n])
    elif n < 65536:
        head = bytes([b0, 126]) + struct.pack('!H', n)
    else:
        head = bytes([b0, 127]) + struct.pack('!Q', n)
    return head + payload


class MeshSocketRealFramesTests(SimpleTestCase):
    """No handshake: an upgraded _CappedWebSocket on one end of a socket pair."""

    def setUp(self):
        self.client_end, self.server_end = socket.socketpair()
        self.server_end.settimeout(5)
        self.ws = MeshSocket('https://mesh.example.test', {}, connect_timeout=1, read_timeout=2,
                             deadline=time.monotonic() + 10)
        lib = _CappedWebSocket(enable_multithread=False)
        lib.sock = _BoundedSocket(self.client_end, lambda: self.ws.deadline, None)
        lib.connected = True
        self.ws.sock, self.ws._tls = lib, self.client_end

    def tearDown(self):
        self.ws.close()
        # MeshSocket.close() can leave the raw end open when a test already dropped the library socket.
        self.client_end.close()
        self.server_end.close()

    def test_fragments_ping_and_binary(self):
        body = json.dumps({'action': 'nodes', 'nodes': {}}).encode()
        A = websocket.ABNF
        self.server_end.sendall(
            _server_frame(A.OPCODE_BINARY, b'\x00\x01')
            + _server_frame(A.OPCODE_TEXT, body[:5], fin=False)
            + _server_frame(A.OPCODE_PING, b'hi')
            + _server_frame(A.OPCODE_CONT, body[5:10], fin=False)
            + _server_frame(A.OPCODE_CONT, body[10:]))
        self.assertEqual(self.ws.recv_json(), {'action': 'nodes', 'nodes': {}})
        pong = self.server_end.recv(64)
        self.assertEqual(pong[0] & 0x0F, A.OPCODE_PONG, 'websocket-client answers pings')
        self.assertTrue(pong[1] & 0x80, 'client frames are masked')

    def test_large_message_lengths(self):
        big = json.dumps({'action': 'x', 'pad': 'a' * 70000}).encode()
        self.server_end.sendall(_server_frame(websocket.ABNF.OPCODE_TEXT, big))
        self.assertEqual(len(self.ws.recv_json()['pad']), 70000)

    def test_size_cap_from_the_header(self):
        self.ws.sock.max_message_bytes = 100
        # Only the header is sent: the cap applies before any payload is read.
        self.server_end.sendall(bytes([0x80 | websocket.ABNF.OPCODE_TEXT, 127]) + struct.pack('!Q', 2 ** 40))
        with self.assertRaisesRegex(MeshProtocolError, 'larger'):
            self.ws.recv_json()

    def test_size_cap_across_fragments(self):
        self.ws.sock.max_message_bytes = 100
        A = websocket.ABNF
        self.server_end.sendall(_server_frame(A.OPCODE_TEXT, b'x' * 60, fin=False)
                                + _server_frame(A.OPCODE_CONT, b'x' * 60))
        with self.assertRaisesRegex(MeshProtocolError, 'larger'):
            self.ws.recv_json()

    def test_protocol_violations(self):
        A = websocket.ABNF
        cases = [(_server_frame(A.OPCODE_CONT, b'{}'), 'protocol'),
                 (bytes([0x80 | 0x40 | A.OPCODE_TEXT, 2]) + b'{}', 'protocol'),
                 (_server_frame(A.OPCODE_TEXT, b'not json'), 'JSON'),
                 (_server_frame(A.OPCODE_TEXT, b'\xff\xfe'), 'protocol|UTF-8')]
        for frame, word in cases:
            with self.subTest(word=word, frame=frame[:3]):
                self.setUp()
                self.server_end.sendall(frame)
                with self.assertRaisesRegex(MeshProtocolError, word):
                    self.ws.recv_json()

    def test_close_frame_and_eof(self):
        self.server_end.sendall(_server_frame(websocket.ABNF.OPCODE_CLOSE, struct.pack('!H', 1000)))
        with self.assertRaisesRegex(mc._Transient, 'closed'):
            self.ws.recv_json()

    def test_eof(self):
        self.server_end.shutdown(socket.SHUT_WR)
        with self.assertRaisesRegex(mc._Transient, 'closed'):
            self.ws.recv_json()

    def test_read_timeout_is_bounded(self):
        self.ws.read_timeout = 0.2
        start = time.monotonic()
        with self.assertRaisesRegex(mc._Transient, 'in time'):
            self.ws.recv_json()
        self.assertLess(time.monotonic() - start, 2)

    def test_trickle_cannot_outlast_the_deadline(self):
        frame = _server_frame(websocket.ABNF.OPCODE_TEXT, b'{"action":"slow"}')
        self.server_end.sendall(frame[:4])
        self.ws.deadline = time.monotonic() + 0.3
        start = time.monotonic()
        with self.assertRaises(mc._Transient):
            self.ws.recv_json()
        self.assertLess(time.monotonic() - start, 2)

    def test_partial_frame_survives_a_timeout(self):
        frame = _server_frame(websocket.ABNF.OPCODE_TEXT, b'{"action":"late"}')
        self.server_end.sendall(frame[:4])
        self.ws.read_timeout = 0.2
        with self.assertRaises(mc._Transient):
            self.ws.recv_json()
        self.server_end.sendall(frame[4:])
        self.ws.read_timeout = 2
        self.assertEqual(self.ws.recv_json(), {'action': 'late'})

    def test_close_sends_close_frame_and_closes(self):
        self.ws.close()
        data = self.server_end.recv(64)
        self.assertEqual(data[0] & 0x0F, websocket.ABNF.OPCODE_CLOSE)
        self.assertIsNone(self.ws.sock)
        self.ws.close()  # idempotent


class CookieIsolationTests(SimpleTestCase):
    """websocket-client's process-wide cookie jar is disabled: a cookie a
    server sets during one handshake is never sent on a later one."""

    def test_set_cookie_from_a_handshake_is_not_replayed(self):
        from websocket import _handshake
        _handshake.handshake_response(101, {'set-cookie': 'session=abc; Domain=mesh.example.com'}, None)
        self.assertEqual(_handshake.CookieJar.get('mesh.example.com'), '')
        headers, _key = _handshake._get_handshake_headers('/control.ashx', 'wss://mesh.example.com/control.ashx',
                                                          'mesh.example.com', 443, {})
        self.assertFalse(any(h.lower().startswith('cookie:') for h in headers), headers)

    def test_jar_is_the_no_op_jar(self):
        from websocket import _handshake
        self.assertIsInstance(_handshake.CookieJar, mc._NoCookieJar)
