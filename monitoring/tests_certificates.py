"""The website check notes which cryptography the certificate uses."""
import datetime

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.x509.oid import NameOID
from django.test import SimpleTestCase

from .certificates import algorithms

NAME = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'shop.example')])


def made(key, digest):
    now = datetime.datetime.now(datetime.UTC)
    return (x509.CertificateBuilder().subject_name(NAME).issuer_name(NAME).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1)).sign(key, digest)
            .public_bytes(serialization.Encoding.DER))


class CertificateAlgorithmTests(SimpleTestCase):
    def test_key_and_signature_are_named(self):
        for key, digest, expected in (
                (rsa.generate_private_key(65537, 2048), hashes.SHA256(), ('RSA-2048', 'sha256WithRSAEncryption')),
                (ec.generate_private_key(ec.SECP256R1()), hashes.SHA384(), ('P-256', 'ecdsa-with-SHA384')),
                (ed25519.Ed25519PrivateKey.generate(), None, ('Ed25519', 'ed25519'))):
            self.assertEqual(algorithms(made(key, digest)), expected)

    def test_an_unreadable_certificate_never_stops_the_check(self):
        for data in (b'', b'not a certificate', None):
            self.assertEqual(algorithms(data), ('', ''))
