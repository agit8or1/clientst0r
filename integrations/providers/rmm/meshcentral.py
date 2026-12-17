"""
MeshCentral Provider (self-hosted, open source)

MeshCentral has no REST device list. Its web UI and its command-line tool
(meshctrl) talk to the server over one WebSocket, /control.ashx, with JSON
messages. This provider speaks that protocol, read-only:

  * Sign-in: the `x-meshauth` header on the WebSocket upgrade,
    base64(username) "," base64(password), exactly as meshctrl sends it
    (meshctrl.js serverConnect()). A MeshCentral *login token* (My Account →
    Login Tokens: a `~t:...` username and a password, no second factor) is
    used the same way and is the recommended credential. After the upgrade
    the server sends `serverinfo` and then `userinfo` (meshuser.js), or, when
    the sign-in is refused, `{"action": "close", "cause": "noauth", ...}`
    (webserver.js; causes noauth / notools / locked / banned, msg tokenrequired when
    the account has a second factor). The server-wide login key (meshctrl
    --loginkey, which can sign in as any user) and a domain `?key=` in the URL
    are deliberately not supported: one is an all-powerful secret and the
    other would put a secret in the URL.
  * Device groups: `{"action": "meshes"}` → `{"action": "meshes", "meshes":
    [{"_id": "mesh//…", "name", "desc", "mtype", …}]}` (meshuser.js
    serverCommandMeshes, CloneSafeMesh). Each device group is mapped to a
    customer (client_id = group id, client_name = group name), the way other
    providers' clients / organizations are.
  * Devices: `{"action": "nodes"}` → `{"action": "nodes", "nodes":
    {"<meshid>": [{"_id": "node//…", "name", "rname", "host", "ip", "osdesc",
    "icon", "conn", "pwr", "agent": {"ver", "id", "caps"}, …}]}}` (meshuser.js
    case 'nodes'). `conn` is a bit mask (1 agent, 2 Intel AMT CIRA, 4 Intel
    AMT direct, 8 relay, 16 MQTT); `ip` is the address the agent connects
    from (meshagent.js). When the server limits how many devices one view
    may show (domain `maxdeviceview`, announced in serverinfo), the request
    pages with `skip` / `limit` and the answer carries them back.
  * Last connection: `{"action": "lastconnects"}` → `{"lastconnects":
    {"<nodeid>": <ms>}}` for the devices of the current view, and
    `{"action": "lastconnect", "nodeid"}` → `{"time", "addr"}` for one
    (meshuser.js serverCommandLastConnects / serverCommandLastConnect).

Sources (MeshCentral master, 2026-12-15, commit 1d9af79):
  https://github.com/Ylianst/MeshCentral/blob/master/meshctrl.js
  https://github.com/Ylianst/MeshCentral/blob/master/meshuser.js
  https://github.com/Ylianst/MeshCentral/blob/master/webserver.js
  https://github.com/Ylianst/MeshCentral/blob/master/meshagent.js
  https://docs.meshcentral.com/meshctrl/  (MeshCtrl guide)

Alerts: MeshCentral has no monitoring alerts. Its event log (`events`) records
what happened (agent connected, device edited, user signed in), and its
notifications are messages to signed-in users; neither is an alert with a
severity and a resolved state, so this provider syncs no alerts.

Only the read actions in READ_ACTIONS are ever sent; nothing is run, changed
or woken in MeshCentral. The WebSocket protocol (upgrade handshake, framing,
masking, ping/pong, close) is done by the established websocket-client
library (https://github.com/websocket-client/websocket-client, Apache-2.0).
The connection itself goes through the same outbound policy as the other
providers' HTTP sessions (core.safe_http): the host is resolved once, every
address is checked, the TCP connection is made to a checked address, the
connected peer is checked again, and TLS is set up with certificate and host
name verification before the socket is handed to websocket-client, which
therefore never resolves or connects anything itself (redirects are refused
for the same reason). Plain http is refused because the password would
travel in clear.
"""
import base64
import ipaddress
import json
import logging
import socket
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, urlsplit

import websocket  # websocket-client
from websocket import _handshake as _ws_handshake

from core.safe_http import UnsafeURLError, configured_service_policy, is_allowed_ip, resolve_public_addresses

from ..base import INTERACTIVE_TIMEOUT
from ..rmm_base import AuthenticationError, BaseRMMProvider, ProviderError, RateLimitError

logger = logging.getLogger('integrations')

CONTROL_PATH = 'control.ashx'
RESPONSE_ID = 'clientst0r'
# The only actions this client sends: each one reads.
READ_ACTIONS = frozenset({'meshes', 'nodes', 'lastconnects', 'lastconnect'})

_OPCODE = websocket.ABNF


class _NoCookieJar:
    """websocket-client keeps one process-wide jar: every Set-Cookie with a
    Domain from any handshake is stored and replayed on later handshakes to
    matching hosts. In a server process that syncs several connections, a
    cookie set for one MeshCentral login would travel with another login's
    credentials. MeshCentral needs no cookie (x-meshauth authenticates every
    connection), and nothing else in Clientst0r uses websocket-client, so the
    jar stores nothing and sends nothing."""

    def add(self, set_cookie):
        return None

    def set(self, set_cookie):
        return None

    def get(self, host):
        return ''


_ws_handshake.CookieJar = _NoCookieJar()
_DATA_OPCODES = (_OPCODE.OPCODE_TEXT, _OPCODE.OPCODE_BINARY, _OPCODE.OPCODE_CONT)

# conn bits that mean MeshCentral can reach the device now: the agent, or
# Intel AMT over CIRA or directly.
_REACHABLE = 1 | 2 | 4

# MeshCentral device icon (the agent's platform type, editable 1-8).
ICON_DEVICE_TYPE = {1: 'workstation', 2: 'laptop', 3: 'mobile', 4: 'server', 6: 'network'}

# MeshAgent ids (meshctrl.js agentsStr) whose OS is clear, for devices
# without an OS description.
_AGENT_OS = {
    **{i: 'windows' for i in (1, 2, 3, 4, 21, 22, 34, 42, 43)},
    **{i: 'linux' for i in (5, 6, 15, 18, 19, 20, 25, 26, 27, 32, 33)},
    **{i: 'macos' for i in (11, 16, 29)},
    **{i: 'android' for i in (9, 12, 14)},
}

# Node keys not kept in raw_data: user IDs and rights, live sessions, the
# push-messaging flag and stored-credential markers.
_DROP_KEYS = ('links', 'sessions', 'pmt', 'ssh', 'rdp', 'intelamt')


class MeshProtocolError(ProviderError):
    """The server broke the WebSocket protocol or answered unexpectedly."""


class _Transient(ProviderError):
    """A failure worth one more try: refused/reset connection, timeout, 5xx."""


class _BoundedSocket:
    """The verified TLS socket as websocket-client sees it: every receive is
    bounded by the session's overall deadline (websocket-client only knows a
    per-call timeout), and the upgrade response may not exceed a byte budget
    (websocket-client reads response headers without a limit)."""

    def __init__(self, sock, deadline_of: Callable[[], float], handshake_limit: int):
        self._sock = sock
        self._deadline_of = deadline_of
        self.handshake_limit = handshake_limit
        self._received = 0

    def __getattr__(self, name):
        return getattr(self._sock, name)

    def recv(self, bufsize):
        remaining = self._deadline_of() - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('deadline')
        if self._sock.gettimeout() is None or self._sock.gettimeout() > remaining:
            self._sock.settimeout(remaining)
        data = self._sock.recv(bufsize)
        if self.handshake_limit is not None:
            self._received += len(data)
            if self._received > self.handshake_limit:
                raise MeshProtocolError('MeshCentral sent an oversized response to the WebSocket upgrade.')
        return data


class _CappedWebSocket(websocket.WebSocket):
    """websocket-client's WebSocket with a cap on the size of one message,
    checked from each frame header before its payload is read."""

    max_message_bytes = 64 * 1024 * 1024

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._message_bytes = 0

    def recv_frame(self):
        buf = self.frame_buffer
        if buf.needs_header():
            buf.recv_header()
        if buf.needs_length():
            buf.recv_length()
        opcode = buf.header[4]
        before = self._message_bytes if opcode == _OPCODE.OPCODE_CONT else 0
        if before + buf.length > self.max_message_bytes:
            raise MeshProtocolError('MeshCentral sent a message larger than Clientst0r accepts.')
        frame = super().recv_frame()
        if frame.opcode in _DATA_OPCODES:
            self._message_bytes = 0 if frame.fin else before + len(frame.data)
        return frame


class MeshSocket:
    """One MeshCentral session on websocket-client, text (JSON) messages only.

    Every read and write is bounded by the read timeout and by an overall
    deadline; `close()` always closes the socket.
    """

    MAX_HANDSHAKE_BYTES = 16 * 1024
    MAX_MESSAGE_BYTES = _CappedWebSocket.max_message_bytes
    # websocket.create_connection, replaceable in tests.
    create_connection = staticmethod(websocket.create_connection)

    def __init__(self, url: str, headers: Dict[str, str], *, connect_timeout: float, read_timeout: float,
                 deadline: float, policy=None):
        parts = urlsplit(url)
        if parts.scheme != 'https':
            raise ProviderError('MeshCentral is reached over https only: the password must not travel in clear.')
        self.host = parts.hostname or ''
        self.port = parts.port or 443
        path = parts.path.rstrip('/') + '/' + CONTROL_PATH
        self.path = path if path.startswith('/') else '/' + path
        host = f'[{self.host}]' if ':' in self.host else self.host
        self.ws_url = f'wss://{host}:{self.port}{self.path}'
        self.headers = headers
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.deadline = deadline
        self.policy = policy or configured_service_policy()
        self.sock = None          # the websocket-client WebSocket once open
        self._tls = None          # the verified TLS socket under it

    # -- connection ---------------------------------------------------------------

    def _remaining(self) -> float:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise _Transient('MeshCentral did not answer in time.')
        return remaining

    def _connect_tls(self):
        """TCP to a checked address, peer re-checked, TLS verified (core.safe_http policy)."""
        try:
            addresses = resolve_public_addresses(self.host, self.port, self.policy)
        except UnsafeURLError as e:
            raise ProviderError(f'MeshCentral address not allowed ({e}).') from None
        except socket.gaierror:
            raise _Transient(f'Could not resolve {self.host}.') from None
        raw, last = None, None
        for ip in addresses:
            try:
                raw = socket.create_connection((ip, self.port), timeout=min(self.connect_timeout, self._remaining()))
                break
            except OSError as e:
                last = e
        if raw is None:
            raise _Transient(f'Could not connect to MeshCentral at {self.host}: {last}')
        try:
            peer = raw.getpeername()[0]
            if peer not in addresses or not is_allowed_ip(peer, self.policy):
                raise ProviderError('Connected MeshCentral peer is not an allowed address.')
            ctx = ssl.create_default_context()  # CERT_REQUIRED + check_hostname
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            raw.settimeout(min(self.connect_timeout, self._remaining()))
            return ctx.wrap_socket(raw, server_hostname=self.host)
        except ssl.SSLCertVerificationError as e:
            raw.close()
            raise ProviderError(f'MeshCentral certificate not trusted ({e.verify_message}). Use a certificate '
                                'from a trusted CA, or a reverse proxy that has one.') from None
        except (ssl.SSLError, OSError) as e:
            raw.close()
            raise _Transient(f'TLS handshake with MeshCentral failed: {e}') from None
        except Exception:
            raw.close()
            raise

    def open(self):
        for name, value in self.headers.items():
            if any(c in f'{name}{value}' for c in '\r\n'):
                raise ProviderError('Invalid header value.')
        self._tls = self._connect_tls()
        bounded = _BoundedSocket(self._tls, lambda: self.deadline, self.MAX_HANDSHAKE_BYTES)
        try:
            self.sock = self.create_connection(
                self.ws_url,
                timeout=min(self.connect_timeout, self._remaining()),
                socket=bounded,            # already connected, checked and TLS-verified: no own connect
                sslopt={'cert_reqs': ssl.CERT_REQUIRED, 'check_hostname': True},
                header=dict(self.headers, **{'User-Agent': 'Clientst0r'}),
                suppress_origin=True,      # like meshctrl: no Origin header
                redirect_limit=0,          # a redirect would make the library connect on its own
                class_=_CappedWebSocket,
                enable_multithread=False,
            )
        except websocket.WebSocketBadStatusException as e:
            status = getattr(e, 'status_code', 0) or 0
            if status in (401, 403):
                raise AuthenticationError('MeshCentral refused the sign-in.') from None
            if status == 429:
                raise RateLimitError('MeshCentral rate limit exceeded.') from None
            if status >= 500:
                raise _Transient(f'MeshCentral server error (HTTP {status}).') from None
            raise ProviderError(f'MeshCentral did not accept the WebSocket upgrade (HTTP {status}). '
                                'Check that the base URL is the MeshCentral address.') from None
        except websocket.WebSocketTimeoutException:
            raise _Transient('MeshCentral did not answer in time.') from None
        except websocket.WebSocketConnectionClosedException:
            raise _Transient('MeshCentral closed the connection.') from None
        except websocket.WebSocketException as e:
            if 'redirect' in str(e).lower():
                raise ProviderError('MeshCentral redirected the WebSocket upgrade: set the base URL to the '
                                    'final MeshCentral address.') from None
            raise MeshProtocolError('MeshCentral answered the WebSocket upgrade unexpectedly.') from None
        except (ssl.SSLError, OSError) as e:
            raise _Transient(f'Connection to MeshCentral lost: {e}') from None
        bounded.handshake_limit = None

    # -- messages -----------------------------------------------------------------

    def recv_message(self) -> Optional[str]:
        """The next text message, None for a binary one. Raises on close."""
        try:
            self.sock.settimeout(min(self.read_timeout, self._remaining()))
            opcode, data = self.sock.recv_data()
        except websocket.WebSocketTimeoutException:
            raise _Transient('MeshCentral did not answer in time.') from None
        except websocket.WebSocketConnectionClosedException:
            raise _Transient('MeshCentral closed the connection.') from None
        except (websocket.WebSocketProtocolException, websocket.WebSocketPayloadException):
            raise MeshProtocolError('MeshCentral broke the WebSocket protocol.') from None
        except (ssl.SSLError, OSError) as e:
            raise _Transient(f'Connection to MeshCentral lost: {e}') from None
        if opcode == _OPCODE.OPCODE_CLOSE:
            raise _Transient('MeshCentral closed the connection.')
        if opcode != _OPCODE.OPCODE_TEXT:
            return None
        if isinstance(data, str):
            return data
        try:
            return bytes(data).decode('utf-8')
        except UnicodeDecodeError:
            raise MeshProtocolError('MeshCentral sent text that is not UTF-8.') from None

    def send_json(self, message: Dict[str, Any]):
        if message.get('action') not in READ_ACTIONS:
            raise ProviderError(f"Refusing to send MeshCentral action {message.get('action')!r}: read-only client.")
        try:
            self.sock.settimeout(min(self.read_timeout, self._remaining()))
            self.sock.send(json.dumps(message))
        except websocket.WebSocketTimeoutException:
            raise _Transient('Sending to MeshCentral timed out.') from None
        except (websocket.WebSocketException, ssl.SSLError, OSError) as e:
            raise _Transient(f'Connection to MeshCentral lost: {e}') from None

    def recv_json(self) -> Dict[str, Any]:
        """The next JSON object message (binary and non-object ones skipped)."""
        while True:
            text = self.recv_message()
            if text is None:
                continue
            try:
                data = json.loads(text)
            except ValueError:
                raise MeshProtocolError('MeshCentral sent a message that is not JSON.') from None
            if isinstance(data, dict):
                return data

    def close(self):
        ws, self.sock = self.sock, None
        tls, self._tls = self._tls, None
        try:
            if ws is not None:
                # Best effort: the closing handshake is a courtesy, the socket is closed regardless.
                try:
                    ws.close(timeout=1)
                except Exception:  # never let a failed goodbye keep the socket open
                    logger.debug('MeshCentral: closing handshake failed')
        finally:
            if tls is not None:
                try:
                    tls.close()
                except OSError:
                    pass


class MeshCentralProvider(BaseRMMProvider):
    """MeshCentral: device groups and devices over the /control.ashx WebSocket, read-only."""

    provider_name = 'MeshCentral'
    supports_alerts = False
    supports_software = False

    # Background sync budget; interactive calls (test connection) use the
    # shared interactive budget instead.
    CONNECT_TIMEOUT = 10
    READ_TIMEOUT = 30
    TOTAL_TIMEOUT = 180
    RETRIES = 2
    BACKOFF = 1.0
    # How long to wait for the optional last-connection times.
    LASTCONNECT_WAIT = 15
    MAX_PAGES = 1000
    # Unrelated messages (events, notifications) skipped while waiting for one answer.
    MAX_SKIPPED = 20000

    socket_class = MeshSocket
    sleep = staticmethod(time.sleep)

    # -- credentials --------------------------------------------------------------

    def _get_auth_headers(self) -> Dict[str, str]:
        creds = self.credentials or {}
        username, password = creds.get('username') or '', creds.get('password') or ''
        if not username or not password:
            raise AuthenticationError('MeshCentral username (or login token name) and password are not configured.')
        b64 = lambda s: base64.b64encode(s.encode('utf-8')).decode('ascii')  # noqa: E731
        return {'x-meshauth': f'{b64(username)},{b64(password)}'}

    # -- session ------------------------------------------------------------------

    def _budget(self):
        if self._interactive_deadline is not None:
            remaining = max(self._interactive_deadline - time.monotonic(), 0.1)
            return INTERACTIVE_TIMEOUT[0], INTERACTIVE_TIMEOUT[1], remaining, 1
        return self.CONNECT_TIMEOUT, self.READ_TIMEOUT, self.TOTAL_TIMEOUT, self.RETRIES

    def _run(self, work: Callable[['MeshSocket', Dict[str, Any]], Any]):
        """Sign in, run `work(ws, serverinfo)`, close. Transient failures are
        retried a limited number of times with backoff, inside one deadline."""
        connect, read, total, retries = self._budget()
        deadline = time.monotonic() + total
        headers = self._get_auth_headers()
        attempt = 0
        while True:
            ws = self.socket_class(self.base_url, headers, connect_timeout=connect, read_timeout=read,
                                   deadline=deadline)
            try:
                ws.open()
                serverinfo = self._sign_in(ws)
                return work(ws, serverinfo)
            except _Transient as e:
                attempt += 1
                wait = self.BACKOFF * (2 ** (attempt - 1))
                if attempt > retries or time.monotonic() + wait >= deadline:
                    raise ProviderError(str(e)) from None
                logger.warning('MeshCentral %s: %s; retrying (%d/%d)', self.connection.pk, e, attempt, retries)
            finally:
                ws.close()
            self.sleep(wait)

    def _sign_in(self, ws: MeshSocket) -> Dict[str, Any]:
        """Wait for userinfo (signed in) or a close message (refused)."""
        serverinfo = {}
        for _ in range(self.MAX_SKIPPED):
            try:
                msg = ws.recv_json()
            except _Transient as e:
                if 'closed' in str(e):
                    raise AuthenticationError('MeshCentral closed the connection before signing in. Check the '
                                              'username and password (or login token).') from None
                raise
            action = msg.get('action')
            if action == 'close':
                self._raise_close(msg)
            if action == 'serverinfo' and isinstance(msg.get('serverinfo'), dict):
                serverinfo = msg['serverinfo']
            if action == 'userinfo':
                return serverinfo
        raise MeshProtocolError('MeshCentral never confirmed the sign-in.')

    @staticmethod
    def _raise_close(msg):
        cause, why = msg.get('cause'), msg.get('msg')
        if cause == 'banned':
            raise RateLimitError('MeshCentral is temporarily blocking sign-ins after too many failed attempts.')
        if cause == 'notools':
            raise AuthenticationError('This MeshCentral account may not connect with tools (the "No MeshCmd" '
                                      'site right): use an account without it.')
        if cause == 'locked':
            raise AuthenticationError('The MeshCentral account is locked.')
        if why == 'tokenrequired':
            raise AuthenticationError('This MeshCentral account needs a second factor. Create a login token '
                                      '(My Account → Login Tokens) and use its username and password.')
        if why == 'nokey':
            raise ProviderError('This MeshCentral domain needs a login key in the URL, which Clientst0r does not '
                                'support (it would put a secret in the URL).')
        raise AuthenticationError('MeshCentral rejected the username or password.')

    def _await(self, ws: MeshSocket, match: Callable[[Dict[str, Any]], bool]) -> Dict[str, Any]:
        for _ in range(self.MAX_SKIPPED):
            msg = ws.recv_json()
            if msg.get('action') == 'close':
                self._raise_close(msg)
            if match(msg):
                return msg
        raise MeshProtocolError('MeshCentral did not answer the request.')

    def _await_optional(self, ws: MeshSocket, match, wait: float):
        """Like _await, but a slow or missing answer gives None (the stream
        stays usable: websocket-client keeps a partly received frame)."""
        saved = ws.deadline
        ws.deadline = min(saved, time.monotonic() + wait)
        try:
            return self._await(ws, match)
        except _Transient as e:
            if time.monotonic() >= saved or 'closed' in str(e) or 'lost' in str(e):
                raise
            return None
        finally:
            ws.deadline = saved

    @staticmethod
    def _check_result(msg, what):
        result = msg.get('result')
        if result not in (None, 'ok'):
            raise ProviderError(f'MeshCentral could not list {what}: {str(result)[:200]}')

    def _meshes(self, ws) -> Dict[str, Dict[str, Any]]:
        ws.send_json({'action': 'meshes', 'responseid': RESPONSE_ID, 'tag': RESPONSE_ID})
        msg = self._await(ws, lambda m: m.get('action') == 'meshes' and isinstance(m.get('meshes'), list))
        return {m['_id']: m for m in msg['meshes'] if isinstance(m, dict) and m.get('_id')}

    @staticmethod
    def _page_nodes(msg) -> List[Dict[str, Any]]:
        nodes = msg.get('nodes')
        if not isinstance(nodes, dict):
            raise MeshProtocolError('MeshCentral sent a device list in an unknown shape.')
        out = []
        for meshid, group in nodes.items():
            for node in group if isinstance(group, list) else []:
                if isinstance(node, dict) and node.get('_id'):
                    out.append(dict(node, meshid=meshid))
        return out

    def _lastconnects(self, ws) -> Dict[str, Any]:
        ws.send_json({'action': 'lastconnects', 'tag': RESPONSE_ID})
        msg = self._await_optional(ws, lambda m: m.get('action') == 'lastconnects', self.LASTCONNECT_WAIT)
        if msg is None or not isinstance(msg.get('lastconnects'), dict):
            return {}
        return msg['lastconnects']

    def _raw(self, node, meshes, lastconnect=None):
        raw = {k: v for k, v in node.items() if k not in _DROP_KEYS}
        mesh = meshes.get(node.get('meshid')) or {}
        raw['meshname'] = mesh.get('name') or ''
        if lastconnect is not None:
            raw['lastconnect'] = lastconnect
        return raw

    # -- contract -----------------------------------------------------------------

    def test_connection(self) -> bool:
        try:
            self._run(lambda ws, info: self._meshes(ws))
            return True
        except Exception as e:
            logger.error(f'MeshCentral connection test failed: {e}')
            return False

    def list_devices(self, page_size: int = 100, updated_since: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Every device the account can see, in every device group it can see.
        MeshCentral has no "changed since" filter, so `updated_since` is not used."""

        def work(ws, serverinfo):
            meshes = self._meshes(ws)
            limit = serverinfo.get('maxdeviceview')
            paging = isinstance(limit, int) and not isinstance(limit, bool) and limit > 0
            devices, seen, skip = [], set(), 0
            for _ in range(self.MAX_PAGES):
                request = {'action': 'nodes', 'responseid': RESPONSE_ID}
                if paging:
                    request.update(skip=skip, limit=limit)
                ws.send_json(request)
                msg = self._await(ws, lambda m: m.get('action') == 'nodes' and m.get('responseid') == RESPONSE_ID)
                self._check_result(msg, 'devices')
                page = self._page_nodes(msg)
                last = self._lastconnects(ws)
                for node in page:
                    if node['_id'] in seen:
                        continue
                    seen.add(node['_id'])
                    try:
                        devices.append(self.normalize_device(self._raw(node, meshes, last.get(node['_id']))))
                    except Exception as e:
                        logger.error(f'Error normalizing MeshCentral device {node.get("_id")}: {e}')
                if not paging or len(page) < limit:
                    return devices
                skip += len(page)
            logger.warning('MeshCentral: stopped after %d pages of devices', self.MAX_PAGES)
            return devices

        devices = self._run(work)
        logger.info(f'MeshCentral: retrieved {len(devices)} devices')
        return devices

    def get_device(self, device_id: str) -> Dict[str, Any]:
        device_id = str(device_id or '')
        if not device_id.startswith('node/') or len(device_id) > 1024:
            raise ProviderError('Not a MeshCentral device ID.')

        def work(ws, serverinfo):
            meshes = self._meshes(ws)
            ws.send_json({'action': 'nodes', 'id': device_id, 'responseid': RESPONSE_ID})
            msg = self._await(ws, lambda m: m.get('action') == 'nodes' and m.get('responseid') == RESPONSE_ID)
            self._check_result(msg, 'the device')
            page = [n for n in self._page_nodes(msg) if n['_id'] == device_id]
            if not page:
                raise ProviderError(f'MeshCentral device not found: {device_id}')
            ws.send_json({'action': 'lastconnect', 'nodeid': device_id, 'tag': RESPONSE_ID})
            lc = self._await_optional(ws, lambda m: m.get('action') == 'lastconnect' and m.get('nodeid') == device_id,
                                      self.LASTCONNECT_WAIT)
            time_ms = lc.get('time') if lc and not lc.get('noinfo') else None
            return self.normalize_device(self._raw(page[0], meshes, time_ms))

        return self._run(work)

    def list_alerts(self, device_id=None, status=None, updated_since=None, page_size=100) -> List[Dict]:
        """MeshCentral has events and notifications, not alerts (see the module docstring)."""
        return []

    def normalize_alert(self, raw_data: Dict) -> Dict:
        raise NotImplementedError('MeshCentral has no alerts.')

    # -- normalisation ------------------------------------------------------------

    @staticmethod
    def _ip(value) -> Optional[str]:
        text = str(value or '').strip()
        if text.startswith('::ffff:') and '.' in text:
            text = text[7:]
        try:
            return str(ipaddress.ip_address(text))
        except ValueError:
            return None

    @staticmethod
    def _os_type(osdesc: str, agent_id) -> str:
        low = (osdesc or '').lower()
        if 'windows' in low:
            return 'windows'
        if 'macos' in low or 'mac os' in low or 'os x' in low or 'darwin' in low:
            return 'macos'
        if 'android' in low:
            return 'android'
        if 'ios' in low.split() or 'ipados' in low:
            return 'ios'
        if any(w in low for w in ('linux', 'ubuntu', 'debian', 'centos', 'red hat', 'fedora', 'suse', 'alpine',
                                  'raspbian', 'mint', 'arch', 'rocky', 'alma', 'openwrt')):
            return 'linux'
        if low:
            return 'other'
        return _AGENT_OS.get(agent_id if isinstance(agent_id, int) else -1, 'other')

    def normalize_device(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        A MeshCentral node (meshuser.js 'nodes'), with `meshid`, `meshname`
        and `lastconnect` (ms) added by this client:

            {"_id": "node//aBc…", "meshid": "mesh//xYz…", "meshname": "Acme",
             "name": "FRONTDESK", "rname": "frontdesk", "host": null,
             "ip": "203.0.113.7", "osdesc": "Windows 11 Pro - 23H2/22631",
             "icon": 1, "conn": 1, "pwr": 1,
             "agent": {"ver": 0, "id": 4, "caps": 15},
             "lastconnect": 1765900000000}

        The device group is the customer. Online means MeshCentral can reach
        the device now (agent, or Intel AMT); an online device was seen at
        this sync, an offline one at its last connection.
        """
        conn = raw_data.get('conn')
        conn = conn if isinstance(conn, int) and not isinstance(conn, bool) else 0
        is_online = bool(conn & _REACHABLE)
        agent = raw_data.get('agent') if isinstance(raw_data.get('agent'), dict) else {}
        icon = raw_data.get('icon')
        osdesc = str(raw_data.get('osdesc') or '')
        name = raw_data.get('name') or raw_data.get('rname') or raw_data.get('host') or ''
        host = raw_data.get('rname') or raw_data.get('host') or name
        ip = self._ip(raw_data.get('ip')) or self._ip(raw_data.get('host'))
        if is_online:
            last_seen = datetime.now(timezone.utc)
        else:
            last_seen = self._parse_datetime(raw_data.get('lastconnect'))
        meshid = raw_data.get('meshid') or ''
        return {
            'external_id': str(raw_data.get('_id') or ''),
            'device_name': str(name),
            'device_type': ICON_DEVICE_TYPE.get(icon, 'unknown') if isinstance(icon, int) else 'unknown',
            'manufacturer': '',
            'model': '',
            'serial_number': '',
            'os_type': self._os_type(osdesc, agent.get('id')),
            'os_version': osdesc,
            'hostname': str(host),
            'ip_address': ip,
            'mac_address': '',
            'is_online': is_online,
            'last_seen': last_seen,
            'client_id': str(meshid),
            'client_name': str(raw_data.get('meshname') or ''),
            'site_id': '',
            'site_name': '',
            'raw_data': raw_data,
        }

    # -- console links ------------------------------------------------------------

    # The MeshCentral web UI opens a device from ?gotonode=<node id without
    # the node/<domain>/ prefix> (views/default.handlebars).
    console_link_mode = 'static'

    @staticmethod
    def _console_base(connection):
        return ((getattr(connection, 'console_base_url', '') or '') or (connection.base_url or '')).rstrip('/')

    @classmethod
    def console_hosts(cls, connection):
        from .console import host_of
        hosts = {host_of(getattr(connection, 'console_base_url', '') or ''), host_of(connection.base_url or '')}
        return {h for h in hosts if h}

    @classmethod
    def device_console_url(cls, connection, device):
        base = cls._console_base(connection)
        node = (device.external_id or '').rsplit('/', 1)[-1]
        if not base or not node:
            return ''
        return f"{base}/?viewmode=10&gotonode={quote(node, safe='')}"
