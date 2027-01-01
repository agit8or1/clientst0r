"""The outbound guard over real TLS (51.86). The other tests speak plain HTTP,
where a socket can be duplicated; a TLS socket refuses that."""
import datetime
import os
import socket
import ssl
import tempfile
import time
from http.server import ThreadingHTTPServer
from unittest import mock

import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from core import safe_http
from core.tests import test_safe_http as net

HOST = 'public.example'


def _certificate():
    """A throw-away certificate for the test host, key and certificate in one PEM."""
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    return (key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
            cert.public_bytes(pem))


class TlsTests(net._FakeNetworkTestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        key, cert = _certificate()
        cls.ca, both = os.path.join(folder.name, 'ca.pem'), os.path.join(folder.name, 'server.pem')
        for path, data in ((cls.ca, cert), (both, key + cert)):
            with open(path, 'wb') as out:
                out.write(data)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(both)

        class Server(ThreadingHTTPServer):
            def finish_request(self, request, client_address):
                super().finish_request(context.wrap_socket(request, server_side=True), client_address)

        with mock.patch.object(net, 'ThreadingHTTPServer', Server):
            super().setUpClass()

    def setUp(self):
        super().setUp()
        build = safe_http.build_guarded_session

        def trusting():
            session = build()
            session.trust_env = False    # no CA bundle or proxy of the machine
            session.verify = self.ca
            return session

        patch = mock.patch.object(safe_http, 'build_guarded_session', side_effect=trusting)
        patch.start()
        self.addCleanup(patch.stop)

    def session(self, **kwargs):
        session = safe_http.guard_session(requests.Session(), safe_http.configured_service_policy(), **kwargs)
        session.trust_env = False
        session.verify = self.ca
        return session

    def test_a_page_is_fetched_over_https(self):
        self.assertEqual(safe_http.fetch_public_url(f'https://{HOST}/ok').status_code, 200)

    def test_integrations_reach_https_services_with_a_total_deadline(self):
        with self.session(total_timeout=5) as session:
            for _ in range(2):
                self.assertEqual(session.get(f'https://{HOST}/ok', timeout=2).status_code, 200)

    def test_a_download_over_https_is_stored(self):
        session = self.session()
        with mock.patch.object(safe_http, '_download_session', return_value=session), \
                safe_http.download_to_file(f'https://{HOST}/ok', allowed_types=None, retries=0) as got:
            self.assertTrue(os.path.getsize(got.path))

    def test_the_deadline_still_cuts_off_a_dripping_https_server(self):
        started = time.monotonic()
        with self.assertRaises(safe_http.FetchError) as ctx:
            safe_http.fetch_public_url(f'https://{HOST}/drip', total_timeout=0.7)
        self.assertIn('deadline', str(ctx.exception))
        with self.session(total_timeout=0.7) as session, self.assertRaises(safe_http.TotalDeadlineExceeded):
            session.get(f'https://{HOST}/drip', timeout=2)
        self.assertLess(time.monotonic() - started, 5)

    def test_an_untrusted_certificate_is_refused(self):
        session = self.session(total_timeout=5)
        session.verify = True
        with self.assertRaises(requests.exceptions.SSLError):
            session.get(f'https://{HOST}/ok', timeout=2)

    def test_the_deadline_covers_a_handshake_that_never_answers(self):
        listener = socket.create_server(('127.0.0.1', 0))     # accepts, then stays silent
        self.addCleanup(listener.close)
        with mock.patch.object(self.server, 'server_address', listener.getsockname()), \
                self.session(total_timeout=0.5) as session:
            started = time.monotonic()
            with self.assertRaises(safe_http.TotalDeadlineExceeded):
                session.get(f'https://{HOST}/ok', timeout=5)
            self.assertLess(time.monotonic() - started, 2)
