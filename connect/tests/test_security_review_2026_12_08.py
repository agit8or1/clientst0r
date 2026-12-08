"""Fixes from the independent Quick Connect / Agit8or Connect security review
of 2026-12-08 (docs/agit8or-connect/SECURITY_REVIEW_2026-12-08.md, roadmap
79.24): M2 outbound deadline, L1 exact egress, L2 review counting, L3 fresh
re-authentication for resume and kill-switch release, L4 preview, L5 the
attempt's own administrator, I2 port 443 up front, I5 rotation days, and the
generic re-authentication answer (M1) on the Connect confirm page."""
import datetime
import ipaddress
import os
import socket
import ssl
import tempfile
import threading
import time
from unittest import mock

from django.test import SimpleTestCase

from agit8or_connect import quick_connect as qc
from agit8or_connect.errors import ConnectError

from .base import CS_BASE, PEER_IP, ConnectTestCase
from .test_increment_c2 import AUTHORIZE, BROWSER_IP, UI, QcTestCase


# --- M2: overall deadline on outbound requests ------------------------------------------

def _self_signed_localhost():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),
                                                        x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),
                           critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    return cert_pem, key_pem


class _DripServer:
    """A local TLS server that answers one byte at a time: either the status
    line and headers (``phase='headers'``) or, after complete headers, the
    body (``phase='body'``)."""

    def __init__(self, cert_pem, key_pem, phase, interval=0.2):
        self.phase, self.interval = phase, interval
        self.stop = threading.Event()
        d = tempfile.mkdtemp(prefix='qc-review-')
        self._files = [os.path.join(d, 'c.pem'), os.path.join(d, 'k.pem')]
        for path, text in zip(self._files, (cert_pem, key_pem)):
            with open(path, 'w') as f:
                f.write(text)
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(*self._files)
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        self.sock.settimeout(10)
        try:
            raw, _ = self.sock.accept()
        except OSError:
            return
        try:
            with self.ctx.wrap_socket(raw, server_side=True) as tls:
                tls.settimeout(10)
                buf = b''
                while b'\r\n\r\n' not in buf:
                    chunk = tls.recv(4096)
                    if not chunk:
                        return
                    buf += chunk
                head = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100000\r\n'
                if self.phase == 'body':
                    tls.sendall(head + b'\r\n')
                    drip = b'x' * 100000
                else:
                    drip = head + b'X-Slow: ' + b'y' * 60000 + b'\r\n\r\n'
                for i in range(len(drip)):
                    if self.stop.is_set():
                        return
                    tls.sendall(drip[i:i + 1])
                    time.sleep(self.interval)
        except (OSError, ssl.SSLError):
            return

    def close(self):
        self.stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        for path in self._files:
            try:
                os.unlink(path)
            except OSError:
                pass


class OutboundDeadlineTests(SimpleTestCase):
    """A peer that drips bytes cannot hold the caller past the deadline."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cert_pem, cls.key_pem = _self_signed_localhost()

    def transport(self, **kw):
        from agit8or_connect.adapters.safe_http import SafeHttpTransport
        from core.safe_http import OutboundPolicy
        t = SafeHttpTransport(ca_pem=self.cert_pem, timeout=5, **kw)
        # Loopback is always refused for Connect; allow it for this local
        # server only, keeping every other part of the guarded path.
        policy = OutboundPolicy(allow_lan=True, allow_local=True, allowed_ports=None)
        t._policy = lambda: policy
        return t

    def _run(self, phase):
        server = _DripServer(self.cert_pem, self.key_pem, phase)
        self.addCleanup(server.close)
        started = time.monotonic()
        with self.assertRaises(ConnectError) as e:
            self.transport(total_timeout=1.5).request('GET', f'https://127.0.0.1:{server.port}/x')
        elapsed = time.monotonic() - started
        self.assertEqual(e.exception.code, 'transport_error')
        self.assertEqual(e.exception.status, 504)
        self.assertLess(elapsed, 4.5)
        self.assertGreaterEqual(elapsed, 1.4)

    def test_slow_body_stops_at_the_deadline(self):
        self._run('body')

    def test_slow_headers_stop_at_the_deadline(self):
        # Each byte arrives well inside the 5 s read timeout; only the
        # overall deadline ends it.
        self._run('headers')

    def test_default_deadline_is_bounded(self):
        from agit8or_connect.adapters.safe_http import MAX_TOTAL_TIMEOUT, SafeHttpTransport
        self.assertEqual(SafeHttpTransport(timeout=15).total_timeout, MAX_TOTAL_TIMEOUT)
        self.assertEqual(SafeHttpTransport(timeout=5).total_timeout, 10)

    def test_deadline_interrupts_a_blocked_read(self):
        from agit8or_connect.adapters.safe_http import _Deadline
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.settimeout(10)
        started = time.monotonic()
        with _Deadline(0.3) as d:
            d.register(a)
            data = a.recv(10)          # nothing is ever sent
        self.assertEqual(data, b'')
        self.assertTrue(d.expired)
        self.assertLess(time.monotonic() - started, 3)
        with self.assertRaises(ConnectError):
            d.check()

    def test_slow_stream_in_the_body_loop(self):
        """A fake response whose chunks keep coming: the loop checks the deadline."""
        from agit8or_connect.adapters import safe_http

        class SlowResponse:
            status_code = 200
            headers = {}

            def iter_content(self, n):
                while True:
                    time.sleep(0.1)
                    yield b'a'

            def close(self):
                pass

        class FakeSession:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def request(self, *a, **k):
                return SlowResponse()

        t = safe_http.SafeHttpTransport(total_timeout=0.5)
        with mock.patch.object(safe_http.SafeHttpTransport, '_session', lambda self, ctx, deadline=None:
                               FakeSession()), \
                mock.patch('core.safe_http.validate_url', lambda url, policy: url):
            started = time.monotonic()
            with self.assertRaises(ConnectError) as e:
                t.request('GET', 'https://peer.example/x')
        self.assertEqual(e.exception.status, 504)
        self.assertLess(time.monotonic() - started, 3)


# --- L1, L2, L5, I2: Quick Connect --------------------------------------------------------

class QuickConnectReviewFixes(QcTestCase):
    def test_l1_pairing_rules_need_exact_addresses(self):
        from connect import quick_connect as qcm
        self.assertEqual(qcm.pairing_nets([{'net': f'{PEER_IP}/32'}]), [f'{PEER_IP}/32'])
        with self.assertRaises(qcm.QuickConnectError) as e:
            qcm.pairing_nets([{'net': f'{PEER_IP}/32'}, {'net': '93.184.0.0/16'}])
        self.assertEqual(e.exception.code, 'invalid_egress')
        self.assertIn('exact', e.exception.message)

    def test_l1_responder_refuses_a_declared_range(self):
        from agit8or_connect.reference_peer import ReferencePeer
        from connect.models import QuickConnectGrant, SourceRule
        from .base import PEER_BASE
        peer = ReferencePeer(PEER_BASE.replace('rmm', 'qcr'), self.net, app_type='reference-peer',
                             display_name='Range peer', quick_connect=True, egress=['93.184.0.0/16'],
                             source_address=PEER_IP)
        url = peer.qc_start(CS_BASE, requested_scopes=self.SCOPES)
        review = self.browser_get(url)
        self.assertContains(review, 'data-qc-range')
        q = qc.parse_query(url)
        self.fresh()
        r = self.browser_post(AUTHORIZE, {'invitation': q['invitation'], 'state': q['state'], 'op': 'approve'})
        self.assertContains(r, 'data-qc-error="invalid_egress"')
        self.assertFalse(QuickConnectGrant.objects.exists())
        self.assertFalse(SourceRule.objects.filter(network='93.184.0.0/16').exists())

    def test_l2_rerendering_the_same_invitation_is_counted_once(self):
        from connect import quick_connect as qcm
        from connect.models import ConnectAuditEvent
        url = self.qpeer.qc_start(CS_BASE, requested_scopes=self.SCOPES)
        for _ in range(3):
            self.assertEqual(self.browser_get(url).status_code, 200)
        self.assertEqual(ConnectAuditEvent.objects.filter(operation='qc.invitation_reviewed').count(), 1)
        with mock.patch.object(qcm, 'REVIEW_LIMIT_USER', 1):
            # The same invitation still opens; a new one is over the limit.
            self.assertEqual(self.browser_get(url).status_code, 200)
            other = self.qpeer.qc_start(CS_BASE, requested_scopes=self.SCOPES)
            r = self.browser_get(other)
            self.assertContains(r, 'data-qc-error="rate_limited"', status_code=400)

    def test_l5_another_administrator_needs_fresh_auth_to_confirm(self):
        from django.test import Client
        from connect.models import Connection
        conn, link = self.start_here()
        back = self.peer_approves(link)
        self.assertEqual(self.browser_get(back).status_code, 302)
        other = Client()
        other.force_login(self.admin2)
        data = {'op': 'confirm', 'approve_peer': 'on'}
        self.browser_post(UI + f'quick-connect/{conn.pk}/', data, client=other)
        conn.refresh_from_db()
        self.assertEqual(conn.state, Connection.PENDING_PAIRING)
        self.assertEqual(self.rules(conn), [])
        self.fresh(other)
        self.browser_post(UI + f'quick-connect/{conn.pk}/', data, client=other)
        conn.refresh_from_db()
        self.assertEqual(conn.state, Connection.AWAITING_REMOTE, conn.last_error)

    def test_i2_other_ports_refused_up_front(self):
        from connect import quick_connect as qcm
        self.assertEqual(qcm.normalize_destination('peer.example:443'), 'https://peer.example')
        with self.assertRaises(qcm.QuickConnectError) as e:
            qcm.normalize_destination('https://peer.example:8443')
        self.assertEqual(e.exception.code, 'invalid_base')
        self.assertIn('443', e.exception.message)
        r = self.browser_post(UI + 'quick-connect/', {'url': 'https://peer.example:8443', 'op': 'check'})
        self.assertContains(r, 'port 443 only')
        self.assertNotContains(r, 'data-qc-screen="network"')


# --- L3, L4, I5, M1 on the Connect pages ---------------------------------------------------

class ConnectPageReviewFixes(ConnectTestCase):
    def post(self, path, data, client=None):
        return (client or self.ui).post(path, data, secure=True, HTTP_HOST='clientst0r.test')

    def test_l3_resume_needs_fresh_reauthentication(self):
        from connect import lifecycle
        from connect.models import Connection
        _, conn = self.pair_inbound()
        lifecycle.suspend(conn, self.admin)
        self.post(UI + f'{conn.pk}/', {'op': 'resume'})
        conn.refresh_from_db()
        self.assertEqual(conn.state, Connection.SUSPENDED)
        self.post(UI + f'{conn.pk}/', {'op': 'resume', 'password': 'wrong'})
        conn.refresh_from_db()
        self.assertEqual(conn.state, Connection.SUSPENDED)
        self.post(UI + f'{conn.pk}/', {'op': 'resume', 'password': 'pw-Admin-1!x'})
        conn.refresh_from_db()
        self.assertNotEqual(conn.state, Connection.SUSPENDED)

    def test_l3_kill_switch_release_needs_fresh_reauthentication(self):
        from connect import identity, lifecycle
        lifecycle.engage_kill_switch(self.admin)
        self.post(UI + 'kill-switch/', {'op': 'release'})
        self.assertTrue(identity.kill_switch_engaged())
        self.post(UI + 'kill-switch/', {'op': 'release', 'password': 'pw-Admin-1!x'})
        self.assertFalse(identity.kill_switch_engaged())

    def test_l4_preview_answers_one_unreachable_result_and_is_rate_limited(self):
        from connect import destinations, pairing

        def refused(url, **kw):
            host, port = destinations.host_port(url)
            return destinations.Preview(host=host, port=port, addresses=['10.0.0.9'],
                                        error='The connection to port 22 was refused.', code='tcp_refused')

        def timeout(url, **kw):
            host, port = destinations.host_port(url)
            return destinations.Preview(host=host, port=port, addresses=['10.0.0.9'],
                                        error='Port 22 did not answer within 5 s.', code='tcp_timeout')
        with mock.patch('connect.transport.probe', refused):
            a = pairing.preview_destination('https://10.0.0.9:22/', allow_private=True)
        with mock.patch('connect.transport.probe', timeout):
            b = pairing.preview_destination('https://10.0.0.9:22/', allow_private=True)
        self.assertEqual((a.code, a.error), (b.code, b.error))
        self.assertEqual(a.code, 'unreachable')
        from connect.ratelimit import LIMITS
        for _ in range(LIMITS['preview_user'][0]):
            pairing.preview_destination('https://peer.example/', user=self.admin)
        with self.assertRaises(pairing.PairingFailed) as e:
            pairing.preview_destination('https://peer.example/', user=self.admin)
        self.assertEqual(e.exception.code, 'rate_limited')
        # Another administrator has their own allowance.
        pairing.preview_destination('https://peer.example/', user=self.admin2)

    def test_i5_rotation_days_not_a_number_is_a_form_error(self):
        r = self.post(UI + 'new/other/', {'url': 'https://peer.example', 'rotation_days': 'abc', 'op': 'check'})
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, 'whole number of days', status_code=400)
        r = self.post(UI + 'new/other/', {'url': 'https://peer.example', 'rotation_days': '3', 'op': 'check'})
        self.assertEqual(r.status_code, 400)

    def test_m1_confirm_page_answers_generically_and_locks(self):
        from tech_access import protected
        r = self.post(UI + 'confirm/', {'password': 'wrong', 'next': UI})
        self.assertContains(r, protected.REAUTH_FAILED)
        self.assertNotContains(r, 'Password incorrect')
        from core import security_policy
        for _ in range(security_policy.lockout_failure_limit() - 1):
            self.post(UI + 'confirm/', {'password': 'wrong', 'next': UI})
        r = self.post(UI + 'confirm/', {'password': 'pw-Admin-1!x', 'next': UI})
        self.assertEqual(r.status_code, 200)            # refused, not redirected
        self.assertContains(r, 'Too many failed attempts')
        self.assertIsNone(self.ui.session.get(protected.SESSION_KEY))
