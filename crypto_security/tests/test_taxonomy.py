from django.test import SimpleTestCase

from crypto_security.engine.taxonomy import (
    all_algorithms,
    get,
    normalize,
    signature_hash,
)


class TaxonomyTests(SimpleTestCase):
    def test_vendor_names_map_to_one_algorithm_and_keep_the_original(self):
        for name, key in (('secp256r1', 'p256'), ('prime256v1', 'p256'), ('curve25519-sha256@libssh.org', 'x25519'),
                          ('X25519MLKEM768', 'x25519mlkem768'), ('mlkem768x25519-sha256', 'x25519mlkem768'),
                          ('DES-EDE3-CBC', '3des'), ('XTS-AES-256', 'aes256xts'), ('DH Group 14', 'modp2048')):
            found = normalize(name)
            self.assertEqual((found.key, found.original), (key, name))

    def test_key_sizes(self):
        self.assertEqual((normalize('RSA-2048').key, normalize('RSA-2048').parameter), ('rsa', '2048'))
        self.assertEqual((normalize('DSA 1024 bits').key, normalize('dhe-3072').key), ('dsa', 'dh'))
        self.assertEqual(normalize('ffdhe2048').key, 'dh')

    def test_unrecognized_names_are_unknown_never_guessed(self):
        for name in ('', None, 'RSA-like', 'AES-999', 'ML-KEM-999', 'quantum safe', 'x' * 5000):
            found = normalize(name)
            self.assertFalse(found.recognized, name)
            self.assertEqual((found.kind, found.quantum), ('unknown', 'unknown'))

    def test_pre_standard_names_are_not_the_standard(self):
        self.assertNotEqual(normalize('Kyber768').key, normalize('ML-KEM-768').key)
        self.assertNotEqual(normalize('Dilithium').key, normalize('ML-DSA').key)

    def test_combined_signature_names(self):
        found = normalize('sha1WithRSAEncryption')
        self.assertEqual((found.key, found.uses, signature_hash('sha1WithRSAEncryption')),
                         ('rsa', ('signature',), 'sha1'))
        self.assertEqual((normalize('ecdsa-with-SHA384').key, signature_hash('ecdsa-with-SHA384')),
                         ('ecdsa', 'sha384'))
        self.assertEqual(signature_hash('RSA'), '')

    def test_hybrids_name_both_known_halves(self):
        for item in all_algorithms():
            self.assertEqual(bool(item.components), item.kind == 'hybrid', item.key)
            for part in item.components:
                self.assertIsNotNone(get(part), f'{item.key}: {part}')

    def test_signatures_and_key_agreement_named_with_their_curve(self):
        for name, key, use in (
                ('ECDSA P-256', 'p256', 'signature'), ('ecdsa-sha2-nistp384', 'p384', 'signature'),
                ('ecdsa_secp256r1_sha256', 'p256', 'signature'), ('ECDSA prime256v1', 'p256', 'signature'),
                ('ECDSA (P-521)', 'p521', 'signature'), ('ECDHE secp384r1', 'p384', 'key_establishment'),
                ('ECDH P-256', 'p256', 'key_establishment')):
            got = normalize(name)
            self.assertEqual((got.key, got.uses, got.original), (key, (use,), name))
        for name in ('ECDSA P-999', 'ECDSA P-256 / RSA-2048', 'ECDSA secp256k1', 'not ECDSA P-256'):
            self.assertFalse(normalize(name).recognized, name)
