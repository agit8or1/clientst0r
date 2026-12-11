"""Domain discovery's TLS handshake never negotiates below TLS 1.2 (117.14)."""
import ssl
from unittest import mock

from django.test import SimpleTestCase

from customer360 import domain_discovery as dd


class TlsMinimumVersionTests(SimpleTestCase):
    def test_handshake_context_requires_tls12(self):
        made = []
        real = ssl.create_default_context

        def capture(*a, **kw):
            ctx = real(*a, **kw)
            made.append(ctx)
            return ctx

        with mock.patch('core.safe_http.resolve_public_addresses', return_value=['192.0.2.1']), \
                mock.patch.object(dd.ssl, 'create_default_context', side_effect=capture), \
                mock.patch.object(dd.socket, 'create_connection', side_effect=OSError('offline')):
            status, *_ = dd.tls_handshake('example.com', dd.Budget(5))
        self.assertEqual(status, 'failed')
        self.assertEqual(len(made), 1)
        self.assertGreaterEqual(made[0].minimum_version, ssl.TLSVersion.TLSv1_2)
