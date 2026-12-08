"""Optional TLS client certificate for Rem0te requests (SR-23, roadmap 63.17)."""
import os
from datetime import datetime, timedelta, timezone as dt_tz
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from audit.models import AuditLog
from core.models import Organization
from integrations.rem0te import client_cert, pairing
from integrations.rem0te import testing as rt


def _pair(days=30):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'clientst0r-test')])
    now = datetime.now(dt_tz.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=2))
            .not_valid_after(now + timedelta(days=days)).sign(key, hashes.SHA256()))
    return (cert.public_bytes(serialization.Encoding.PEM).decode(),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode())


class ClientCertificateTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name='Alpha', slug='cc-alpha')
        rt.setup_identity()
        self.conn = rt.make_connection(self.org)
        self.fake = rt.FakeRem0te()

    def test_presented_on_requests_and_removed_after(self):
        cert, key = _pair()
        facts = client_cert.set_certificate(self.conn, cert, key)
        self.assertEqual(len(facts['sha256']), 64)
        self.assertNotIn('PRIVATE', str(self.conn.field_mappings))
        seen = {}
        orig = self.fake._handle

        def handle(session, method, url, **kw):
            seen['cert'] = session.cert
            seen['exists'] = all(os.path.exists(p) for p in session.cert)
            seen['mode'] = oct(os.stat(session.cert[1]).st_mode & 0o777)
            return orig(session, method, url, **kw)
        self.fake._handle = handle
        with self.fake.running():
            pairing.check(self.conn)
        self.assertTrue(seen['exists'])
        self.assertEqual(seen['mode'], '0o600')
        self.assertFalse(any(os.path.exists(p) for p in seen['cert']))   # removed after the request
        self.assertTrue(AuditLog.objects.filter(object_type='integrations.RMMConnection',
                                                description__contains='client certificate').exists())

    def test_without_certificate_nothing_changes(self):
        seen = {}
        orig = self.fake._handle

        def handle(session, method, url, **kw):
            seen['cert'] = session.cert
            return orig(session, method, url, **kw)
        self.fake._handle = handle
        with self.fake.running():
            pairing.check(self.conn)
        self.assertIsNone(seen['cert'])

    def test_rotation_validation_and_clear(self):
        cert, key = _pair()
        first = client_cert.set_certificate(self.conn, cert, key)
        cert2, key2 = _pair()
        second = client_cert.set_certificate(self.conn, cert2, key2)
        self.assertEqual(second['previous_sha256'], first['sha256'])
        with self.assertRaises(client_cert.ClientCertError):
            client_cert.set_certificate(self.conn, cert, key2)          # key of another certificate
        with self.assertRaises(client_cert.ClientCertError):
            client_cert.set_certificate(self.conn, 'not a cert', key)
        old_cert, old_key = _pair(days=-1)
        with self.assertRaises(client_cert.ClientCertError):
            client_cert.set_certificate(self.conn, old_cert, old_key)   # expired
        self.assertEqual(client_cert.status(self.conn)['sha256'], second['sha256'])
        self.assertTrue(client_cert.clear_certificate(self.conn))
        self.assertEqual(client_cert.status(self.conn), {})
        self.assertNotIn(client_cert.CRED_KEY, self.conn.get_credentials())

    def test_management_command(self):
        import tempfile
        cert, key = _pair()
        with tempfile.TemporaryDirectory() as d:
            cp, kp = os.path.join(d, 'c.pem'), os.path.join(d, 'k.pem')
            open(cp, 'w').write(cert)
            open(kp, 'w').write(key)
            out = StringIO()
            call_command('rem0te_client_cert', str(self.conn.pk), '--cert', cp, '--key', kp, stdout=out)
        self.assertIn('SHA-256', out.getvalue())
        self.conn.refresh_from_db()
        self.assertTrue(client_cert.status(self.conn))
        call_command('rem0te_client_cert', str(self.conn.pk), '--clear', stdout=StringIO())
        self.conn.refresh_from_db()
        self.assertEqual(client_cert.status(self.conn), {})
