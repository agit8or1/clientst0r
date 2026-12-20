"""
151.11: tpm, android-key and apple attestation verification
(accounts/webauthn_attestation_formats.py) and the FIDO Metadata Service
BLOB import from a file (accounts/fido_mds.py, the security keys page).

The attestation objects and the BLOB are built here to the W3C WebAuthn
Level 2 (sections 8.3, 8.4, 8.8) and FIDO MDS3 specifications, signed by a
synthetic test CA with `cryptography`. No physical TPM, Android or Apple
device and no real MDS BLOB were used: the published vendor vectors carry
certificates that have since expired, and a real BLOB needs a download.
"""
import base64
import datetime
import hashlib
import json
import struct

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils as asym_utils
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts import fido_mds
from accounts import webauthn_attestation as wa
from accounts import webauthn_attestation_formats as fm
from accounts.models import ApprovedAuthenticator, FidoMetadataBlob, FidoMetadataEntry
from accounts.tests_hardware_keys import AAGUID, AAGUID_STR, HwAuthenticator, TestCA, _cert, _der, _name, _verify
from accounts.tests_passkeys import CHALLENGE, _login, cbor
from accounts.webauthn import WebAuthnError
from audit.models import AuditLog
from vault.tests_extension_gate import TEST_MIDDLEWARE


# --- DER helpers for the extensions the formats carry --------------------------------------

def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, 'big')
    return bytes([0x80 | len(b)]) + b


def tlv(tag, body):
    return bytes([tag]) + _len(len(body)) + body


def der_int(v):
    b = v.to_bytes(max(1, (v.bit_length() + 8) // 8), 'big', signed=True)
    return tlv(0x02, b)


def ctx(num, body):
    """[num] EXPLICIT, constructed, context class (numbers above 30 in high-tag form)."""
    if num < 31:
        return tlv(0xA0 | num, body)
    digits = []
    n = num
    while True:
        digits.insert(0, n & 0x7F)
        n >>= 7
        if not n:
            break
    tag = bytes([0xBF]) + bytes([d | 0x80 for d in digits[:-1]] + [digits[-1]])
    return tag + _len(len(body)) + body


def key_description(challenge, *, level=1, origin=0, purposes=(2,), all_apps=False):
    hw = ctx(1, tlv(0x31, b''.join(der_int(p) for p in purposes))) + ctx(702, der_int(origin))
    sw = ctx(600, tlv(0x05, b'')) if all_apps else b''
    return tlv(0x30, der_int(3) + tlv(0x0A, bytes([level])) + der_int(4) + tlv(0x0A, bytes([level]))
               + tlv(0x04, challenge) + tlv(0x04, b'') + tlv(0x30, sw) + tlv(0x30, hw))


def _leaf_with(ca, key, subject, extensions):
    now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(ca.name).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now)
         .not_valid_after(now + datetime.timedelta(days=30))
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True))
    for ext, critical in extensions:
        b = b.add_extension(ext, critical=critical)
    return b.sign(ca.key, hashes.SHA256())


class _Formats:
    def setUp(self):
        self.ca = TestCA('151.11 formats root')
        self.auth = HwAuthenticator()

    def make(self, fmt, stmt_fn):
        cdj = self.auth.client_data('webauthn.create', CHALLENGE)
        ad = self.auth.auth_data(0x05, attested=True)
        ch = hashlib.sha256(cdj).digest()
        return cdj, cbor({'fmt': fmt, 'attStmt': stmt_fn(ad, ch), 'authData': ad})


class AppleAttestationTests(_Formats, SimpleTestCase):
    def apple_stmt(self, nonce_override=None, key=None):
        def fn(ad, ch):
            nonce = nonce_override or hashlib.sha256(ad + ch).digest()
            ext = x509.UnrecognizedExtension(fm.OID_APPLE_NONCE, tlv(0x30, tlv(0xA1, tlv(0x04, nonce))))
            leaf = _leaf_with(self.ca, key or self.auth.key, _name('Apple test leaf'), [(ext, False)])
            return {'x5c': [_der(leaf)]}
        return fn

    def test_verified(self):
        reg = _verify(*self.make('apple', self.apple_stmt()), [self.ca.cert])
        self.assertEqual(reg.attestation.fmt, 'apple')
        self.assertTrue(reg.attestation.verified)

    def test_nonce_mismatch_and_other_key_refused(self):
        with self.assertRaises(WebAuthnError):
            _verify(*self.make('apple', self.apple_stmt(nonce_override=b'\x01' * 32)), [self.ca.cert])
        with self.assertRaises(WebAuthnError):
            _verify(*self.make('apple', self.apple_stmt(key=ec.generate_private_key(ec.SECP256R1()))),
                    [self.ca.cert])

    def test_unknown_root_unverified(self):
        reg = _verify(*self.make('apple', self.apple_stmt()), [TestCA('Other').cert])
        self.assertFalse(reg.attestation.verified)


class AndroidKeyAttestationTests(_Formats, SimpleTestCase):
    def android_stmt(self, **kd):
        def fn(ad, ch):
            challenge = kd.pop('challenge', ch)
            ext = x509.UnrecognizedExtension(fm.OID_ANDROID_KEY_DESCRIPTION, key_description(challenge, **kd))
            leaf = _leaf_with(self.ca, self.auth.key, _name('Android test leaf'), [(ext, False)])
            return {'alg': -7, 'sig': self.auth.sign(ad + ch), 'x5c': [_der(leaf)]}
        return fn

    def test_verified(self):
        reg = _verify(*self.make('android-key', self.android_stmt()), [self.ca.cert])
        self.assertTrue(reg.attestation.verified)

    def test_requirements_refused(self):
        for kw in ({'challenge': b'\x02' * 32}, {'level': 0}, {'origin': 2}, {'purposes': (3,)},
                   {'all_apps': True}):
            with self.subTest(kw=kw), self.assertRaises(WebAuthnError):
                _verify(*self.make('android-key', self.android_stmt(**kw)), [self.ca.cert])


def _tpm_pub_area(key):
    nums = key.public_key().public_numbers()
    return (struct.pack('>HHI', fm.TPM_ALG_ECC, 0x000B, 0x00060472) + struct.pack('>H', 0)
            + struct.pack('>H', fm.TPM_ALG_NULL) + struct.pack('>H', fm.TPM_ALG_NULL)
            + struct.pack('>HH', fm.TPM_ECC_NIST_P256, fm.TPM_ALG_NULL)
            + struct.pack('>H', 32) + nums.x.to_bytes(32, 'big') + struct.pack('>H', 32) + nums.y.to_bytes(32, 'big'))


def _tpm_cert_info(extra, name, magic=fm.TPM_GENERATED_VALUE):
    return (struct.pack('>IH', magic, fm.TPM_ST_ATTEST_CERTIFY) + struct.pack('>H', 0)
            + struct.pack('>H', len(extra)) + extra + b'\x00' * 17 + b'\x00' * 8
            + struct.pack('>H', len(name)) + name + struct.pack('>H', 0))


class TpmAttestationTests(_Formats, SimpleTestCase):
    def tpm_stmt(self, *, magic=fm.TPM_GENERATED_VALUE, bad_extra=False, bad_name=False, subject=None, eku=True):
        def fn(ad, ch):
            aik = ec.generate_private_key(ec.SECP256R1())
            exts = [(x509.SubjectAlternativeName([x509.DNSName('tpm.example.test')]), True)]
            if eku:
                exts.append((x509.ExtendedKeyUsage([fm.OID_TCG_KP_AIK_CERTIFICATE]), False))
            exts.append((x509.UnrecognizedExtension(wa.FIDO_GEN_CE_AAGUID, b'\x04\x10' + AAGUID), False))
            leaf = _leaf_with(self.ca, aik, subject if subject is not None else x509.Name([]), exts)
            pub = _tpm_pub_area(self.auth.key)
            extra = hashlib.sha256(ad + ch).digest() if not bad_extra else b'\x00' * 32
            name = struct.pack('>H', 0x000B) + hashlib.sha256(pub if not bad_name else b'x').digest()
            info = _tpm_cert_info(extra, name, magic)
            return {'ver': '2.0', 'alg': -7, 'x5c': [_der(leaf)], 'sig': aik.sign(info, ec.ECDSA(hashes.SHA256())),
                    'certInfo': info, 'pubArea': pub}
        return fn

    def test_verified(self):
        reg = _verify(*self.make('tpm', self.tpm_stmt()), [self.ca.cert])
        self.assertTrue(reg.attestation.verified)
        self.assertEqual(reg.aaguid, AAGUID_STR)

    def test_requirements_refused(self):
        for kw in ({'magic': 0x12345678}, {'bad_extra': True}, {'bad_name': True}, {'subject': _name('x')},
                   {'eku': False}):
            with self.subTest(kw=kw), self.assertRaises(WebAuthnError):
                _verify(*self.make('tpm', self.tpm_stmt(**kw)), [self.ca.cert])

    def test_safetynet_stays_unverified(self):
        reg = _verify(*self.make('android-safetynet', lambda ad, ch: {'ver': '1', 'response': b'x'}), [self.ca.cert])
        self.assertFalse(reg.attestation.verified)


# --- FIDO metadata -----------------------------------------------------------------------------

def _b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def make_blob(signer_key, chain, payload, alg='ES256'):
    header = {'alg': alg, 'typ': 'JWT', 'x5c': [base64.b64encode(_der(c)).decode() for c in chain]}
    h, p = _b64u(json.dumps(header).encode()), _b64u(json.dumps(payload).encode())
    der = signer_key.sign(f'{h}.{p}'.encode(), ec.ECDSA(hashes.SHA256()))
    r, s = asym_utils.decode_dss_signature(der)
    return f'{h}.{p}.{_b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))}'.encode()


class MdsSigner:
    def __init__(self):
        self.root = TestCA('151.11 MDS root')
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.leaf = _cert(_name('MDS signer'), self.key, self.root.name, self.root.key, ca=False)

    def blob(self, no, entries, next_update=None):
        next_update = next_update or (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
        return make_blob(self.key, [self.leaf], {'legalHeader': 'test', 'no': no, 'nextUpdate': next_update,
                                                 'entries': entries})


def mds_entry(aaguid, roots_pem_certs, status='FIDO_CERTIFIED', description='Test key'):
    return {'aaguid': aaguid, 'metadataStatement': {
        'description': description,
        'attestationRootCertificates': [base64.b64encode(_der(c)).decode() for c in roots_pem_certs]},
        'statusReports': [{'status': 'NOT_FIDO_CERTIFIED', 'effectiveDate': '2020-01-01'},
                          {'status': status, 'effectiveDate': '2024-01-01'}]}


class MdsVerifyTests(SimpleTestCase):
    def setUp(self):
        self.s = MdsSigner()

    def test_valid_blob(self):
        payload, fp = fido_mds.verify_blob(self.s.blob(5, []), [self.s.root.cert])
        self.assertEqual((payload['no'], fp), (5, self.s.root.fingerprint))

    def test_refused(self):
        good = self.s.blob(5, [])
        h, p, sig = good.decode().split('.')
        tampered_payload = _b64u(json.dumps({'no': 99, 'entries': []}).encode())
        cases = {
            'wrong root': (good, [TestCA('Other').cert]),
            'tampered payload': (f'{h}.{tampered_payload}.{sig}'.encode(), [self.s.root.cert]),
            'not a jws': (b'abc', [self.s.root.cert]),
            'no root': (good, []),
            'other signer': (make_blob(ec.generate_private_key(ec.SECP256R1()), [self.s.leaf], {'no': 1, 'entries': []}),
                             [self.s.root.cert]),
        }
        for name, (raw, roots) in cases.items():
            with self.subTest(name), self.assertRaises(fido_mds.MetadataError):
                fido_mds.verify_blob(raw, roots)


class MdsImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('mds-admin', 'mds@example.test', 'pw-mds-151-11')

    def setUp(self):
        cache.clear()
        self.s = MdsSigner()
        self.vendor = TestCA('Vendor attestation root')

    def test_import_replaces_entries_disables_compromised_and_refuses_older(self):
        bad_aaguid = '11111111-2222-3333-4444-555555555555'
        ApprovedAuthenticator.objects.create(aaguid=bad_aaguid, name='Bad model', trust_roots_pem=self.vendor.pem)
        blob, report = fido_mds.import_blob(
            self.s.blob(10, [mds_entry(AAGUID_STR, [self.vendor.cert]),
                             mds_entry(bad_aaguid, [self.vendor.cert], status='ATTESTATION_KEY_COMPROMISE'),
                             {'attestationCertificateKeyIdentifiers': ['ab'], 'metadataStatement': {}}]),
            self.s.root.pem, by=self.admin)
        self.assertEqual((report['entries'], report['skipped_without_aaguid']), (2, 1))
        self.assertFalse(ApprovedAuthenticator.objects.get(aaguid=bad_aaguid).enabled)
        self.assertTrue(AuditLog.objects.filter(object_type='fido_metadata_blob').exists())
        with self.assertRaises(fido_mds.MetadataError):
            fido_mds.import_blob(self.s.blob(9, []), self.s.root.pem, by=self.admin)
        with self.assertRaises(fido_mds.MetadataError):
            fido_mds.import_blob(self.s.blob(10, []), self.s.root.pem, by=self.admin)
        fido_mds.import_blob(self.s.blob(11, [mds_entry(AAGUID_STR, [self.vendor.cert])]), self.s.root.pem,
                             by=self.admin)
        self.assertEqual(FidoMetadataEntry.objects.count(), 1)
        self.assertEqual(FidoMetadataBlob.objects.count(), 2)

    def test_use_entry_sets_roots_and_never_approves_compromised(self):
        bad = '11111111-2222-3333-4444-555555555555'
        fido_mds.import_blob(self.s.blob(1, [mds_entry(AAGUID_STR, [self.vendor.cert]),
                                             mds_entry(bad, [self.vendor.cert], status='REVOKED')]),
                             self.s.root.pem, by=self.admin)
        entry = fido_mds.use_entry(AAGUID_STR, by=self.admin)
        self.assertTrue(entry.attestation_required)
        self.assertEqual(wa.root_fingerprints(entry.trust_roots_pem), {self.vendor.fingerprint})
        with self.assertRaises(fido_mds.MetadataError):
            fido_mds.use_entry(bad, by=self.admin)
        self.assertFalse(ApprovedAuthenticator.objects.filter(aaguid=bad).exists())

    def test_stale_blob_imported_with_warning(self):
        _blob, report = fido_mds.import_blob(self.s.blob(3, [], next_update='2020-01-01'), self.s.root.pem,
                                             by=self.admin)
        self.assertTrue(report['warnings'])



@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class MdsPageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser('mds-page-admin', 'mdsp@example.test', 'pw-mds-151-11')
        self.s = MdsSigner()
        self.vendor = TestCA('Vendor attestation root')
        self.url = reverse('accounts:security_keys_admin')

    def data(self):
        return {'action': 'mds_import', 'root_pem': self.s.root.pem,
                'blob': SimpleUploadedFile('blob.jwt', self.s.blob(4, [mds_entry(AAGUID_STR, [self.vendor.cert])]))}

    def test_upload_needs_fresh_identity_and_admin(self):
        c = Client()
        _login(c, self.admin)
        c.post(self.url, self.data())
        self.assertFalse(FidoMetadataBlob.objects.exists())
        c.post(self.url, {'action': 'confirm', 'password': 'pw-mds-151-11'})
        resp = c.post(self.url, self.data(), follow=True)
        self.assertContains(resp, 'BLOB no. 4 imported')
        self.assertContains(c.get(self.url), f'data-mds="{AAGUID_STR}"')
        c.post(self.url, {'action': 'mds_use', 'aaguid': AAGUID_STR})
        self.assertTrue(ApprovedAuthenticator.objects.filter(aaguid=AAGUID_STR).exists())
        other = User.objects.create_user('mds-member', password='pw-mds-151-11x')
        c2 = Client()
        _login(c2, other)
        self.assertIn(c2.post(self.url, {'action': 'mds_import'}).status_code, (403, 404))
        self.assertEqual(FidoMetadataBlob.objects.count(), 1)
