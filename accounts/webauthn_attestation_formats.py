"""
The ``tpm``, ``android-key`` and ``apple`` attestation statement formats
(151.11; W3C WebAuthn Level 2 sections 8.3, 8.4 and 8.8), verified with
`cryptography` and a small DER reader. Each verifier returns the attestation
certificate chain (leaf first); accounts.webauthn_attestation then checks the
chain against the roots an administrator configured for the authenticator
model (or imported from FIDO metadata), exactly as for ``packed``.

tpm          ver "2.0"; the AIK certificate's signature over certInfo with
             the statement's alg; certInfo (TPMS_ATTEST) magic
             TPM_GENERATED_VALUE, type TPM_ST_ATTEST_CERTIFY, extraData equal
             to the hash of authenticatorData || clientDataHash, attested name
             equal to nameAlg || H(pubArea); pubArea's key equal to the
             credential key; the AIK certificate requirements of 8.3.1
             (version 3, empty subject, a critical subject alternative name,
             the tcg-kp-AIKCertificate extended key usage, not a CA, the AAGUID
             extension when present matching).
android-key  the leaf's key equals the credential key; the signature over
             authenticatorData || clientDataHash verifies with it; the key
             description extension's attestationChallenge equals
             clientDataHash; allApplications is absent; in the TEE-enforced
             list the key was generated in the device (origin GENERATED) for
             signing (purpose SIGN); the attestation security level is TEE or
             StrongBox (software-only keys are not accepted as hardware).
apple        the nonce extension equals SHA-256(authenticatorData ||
             clientDataHash) and the leaf's key equals the credential key.

Not covered: ``android-safetynet`` (deprecated by its maker) stays recorded
and unverified. These verifiers are tested with attestation objects built in
the tests to the specification with a test CA; no physical TPM, Android or
Apple device has been used here.
"""
from __future__ import annotations

import hashlib
import struct

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtensionOID, ObjectIdentifier

from . import webauthn
from .webauthn import WebAuthnError

OID_ANDROID_KEY_DESCRIPTION = ObjectIdentifier('1.3.6.1.4.1.11129.2.1.17')
OID_APPLE_NONCE = ObjectIdentifier('1.2.840.113635.100.8.2')
OID_TCG_KP_AIK_CERTIFICATE = ObjectIdentifier('2.23.133.8.3')

TPM_GENERATED_VALUE = 0xFF544347
TPM_ST_ATTEST_CERTIFY = 0x8017
TPM_ALG_RSA, TPM_ALG_ECC, TPM_ALG_NULL = 0x0001, 0x0023, 0x0010
TPM_NAME_HASHES = {0x0004: hashlib.sha1, 0x000B: hashlib.sha256, 0x000C: hashlib.sha384, 0x000D: hashlib.sha512}
TPM_ECC_NIST_P256 = 0x0003
ALG_HASH = {webauthn.ALG_ES256: hashlib.sha256, webauthn.ALG_RS256: hashlib.sha256}

KM_ORIGIN_GENERATED = 0
KM_PURPOSE_SIGN = 2
TAG_PURPOSE, TAG_ALL_APPLICATIONS, TAG_ORIGIN = 1, 600, 702


# --- a minimal DER reader (definite lengths only) ----------------------------------------

def _tlv(data: bytes, pos: int):
    """(tag class, constructed, tag number, value start, value end) at `pos`."""
    try:
        first = data[pos]
        pos += 1
        cls, constructed, number = first >> 6, bool(first & 0x20), first & 0x1F
        if number == 0x1F:
            number = 0
            for _ in range(4):
                b = data[pos]
                pos += 1
                number = (number << 7) | (b & 0x7F)
                if not b & 0x80:
                    break
            else:
                raise WebAuthnError('bad_attestation', 'DER tag')
        length = data[pos]
        pos += 1
        if length & 0x80:
            n = length & 0x7F
            if n == 0 or n > 4:
                raise WebAuthnError('bad_attestation', 'DER length')
            length = int.from_bytes(data[pos:pos + n], 'big')
            pos += n
        end = pos + length
        if end > len(data):
            raise WebAuthnError('bad_attestation', 'DER truncated')
        return cls, constructed, number, pos, end
    except IndexError:
        raise WebAuthnError('bad_attestation', 'DER truncated')


def _children(data: bytes, start: int, end: int):
    out = []
    pos = start
    while pos < end:
        cls, cons, num, vs, ve = _tlv(data, pos)
        out.append((cls, cons, num, vs, ve))
        pos = ve
    if pos != end:
        raise WebAuthnError('bad_attestation', 'DER structure')
    return out


def _int(data, vs, ve) -> int:
    return int.from_bytes(data[vs:ve], 'big', signed=True)


def _same_key(cert_key, credential_key) -> bool:
    fmt = serialization.PublicFormat.SubjectPublicKeyInfo
    enc = serialization.Encoding.DER
    try:
        return cert_key.public_bytes(enc, fmt) == credential_key.public_bytes(enc, fmt)
    except (ValueError, TypeError, AttributeError):
        return False


def _load_chain(att_stmt):
    from .webauthn_attestation import _load_x5c
    return _load_x5c(att_stmt.get('x5c'))


# --- apple -------------------------------------------------------------------------------

def verify_apple(att_stmt, auth, client_hash, credential_key) -> list:
    chain = _load_chain(att_stmt)
    leaf = chain[0]
    try:
        ext = leaf.extensions.get_extension_for_oid(OID_APPLE_NONCE)
    except x509.ExtensionNotFound:
        raise WebAuthnError('bad_attestation', 'apple nonce extension')
    der = ext.value.value
    # SEQUENCE { [1] EXPLICIT OCTET STRING nonce }
    cls, cons, num, vs, ve = _tlv(der, 0)
    if (cls, cons, num) != (0, True, 16):
        raise WebAuthnError('bad_attestation', 'apple nonce structure')
    kids = _children(der, vs, ve)
    if len(kids) != 1 or kids[0][:3] != (2, True, 1):
        raise WebAuthnError('bad_attestation', 'apple nonce structure')
    inner = _children(der, kids[0][3], kids[0][4])
    if len(inner) != 1 or inner[0][:3] != (0, False, 4):
        raise WebAuthnError('bad_attestation', 'apple nonce structure')
    nonce = der[inner[0][3]:inner[0][4]]
    if nonce != hashlib.sha256(auth.raw + client_hash).digest():
        raise WebAuthnError('bad_attestation', 'apple nonce mismatch')
    if not _same_key(leaf.public_key(), credential_key):
        raise WebAuthnError('bad_attestation', 'apple certificate key is not the credential key')
    return chain


# --- android-key ---------------------------------------------------------------------------

def _auth_list(der, vs, ve) -> dict:
    """{tag number: (value start, value end)} of an AuthorizationList (explicit context tags)."""
    out = {}
    for cls, _cons, num, s, e in _children(der, vs, ve):
        if cls == 2:
            out[num] = (s, e)
    return out


def _purposes(der, span) -> set:
    # [1] EXPLICIT SET OF INTEGER
    s, e = span
    found = set()
    for cls, cons, num, vs, ve in _children(der, s, e):
        if (cls, num) == (0, 17):
            for c2, _c, n2, a, b in _children(der, vs, ve):
                if (c2, n2) == (0, 2):
                    found.add(_int(der, a, b))
    return found


def _origin(der, span):
    s, e = span
    kids = _children(der, s, e)
    if len(kids) == 1 and kids[0][:3] == (0, False, 2):
        return _int(der, kids[0][3], kids[0][4])
    return None


def verify_android_key(att_stmt, auth, client_hash, credential_key, alg) -> list:
    sig, stmt_alg = att_stmt.get('sig'), att_stmt.get('alg')
    if stmt_alg not in webauthn.SUPPORTED_ALGS or stmt_alg != alg:
        raise WebAuthnError('bad_attestation', 'alg')
    chain = _load_chain(att_stmt)
    leaf = chain[0]
    if not _same_key(leaf.public_key(), credential_key):
        raise WebAuthnError('bad_attestation', 'android-key certificate key is not the credential key')
    webauthn.verify_signature(stmt_alg, leaf.public_key(), sig, auth.raw + client_hash)
    der, fields = _key_description(leaf)
    _check_key_description(der, fields, client_hash)
    return chain


def _key_description(leaf) -> tuple:
    """(DER, top-level fields) of the leaf's Android key description extension."""
    try:
        ext = leaf.extensions.get_extension_for_oid(OID_ANDROID_KEY_DESCRIPTION)
    except x509.ExtensionNotFound:
        raise WebAuthnError('bad_attestation', 'android key description')
    der = ext.value.value
    cls, cons, num, vs, ve = _tlv(der, 0)
    if (cls, cons, num) != (0, True, 16):
        raise WebAuthnError('bad_attestation', 'key description structure')
    fields = _children(der, vs, ve)
    if len(fields) < 8:
        raise WebAuthnError('bad_attestation', 'key description fields')
    return der, fields


def _check_key_description(der, fields, client_hash):
    att_level = fields[1]
    challenge = fields[4]
    software, tee = fields[6], fields[7]
    if att_level[:3] != (0, False, 10) or _int(der, att_level[3], att_level[4]) not in (1, 2):
        raise WebAuthnError('bad_attestation', 'android-key: not attested by a TEE or StrongBox')
    if challenge[:3] != (0, False, 4) or der[challenge[3]:challenge[4]] != client_hash:
        raise WebAuthnError('bad_attestation', 'android-key attestation challenge mismatch')
    _check_auth_lists(der, software, tee)


def _check_auth_lists(der, software, tee):
    sw = _auth_list(der, software[3], software[4])
    hw = _auth_list(der, tee[3], tee[4])
    if TAG_ALL_APPLICATIONS in sw or TAG_ALL_APPLICATIONS in hw:
        raise WebAuthnError('bad_attestation', 'android-key: key usable by all applications')
    if TAG_ORIGIN not in hw or _origin(der, hw[TAG_ORIGIN]) != KM_ORIGIN_GENERATED:
        raise WebAuthnError('bad_attestation', 'android-key: key not generated in the TEE')
    if TAG_PURPOSE not in hw or KM_PURPOSE_SIGN not in _purposes(der, hw[TAG_PURPOSE]):
        raise WebAuthnError('bad_attestation', 'android-key: key not for signing')


# --- tpm -----------------------------------------------------------------------------------

class _Reader(webauthn._Reader):
    """Big-endian TPM structure reader; take() comes from the CBOR reader with a TPM-specific error."""
    _truncated = ('bad_attestation', 'tpm structure truncated')

    def __init__(self, data: bytes):
        self.data, self.pos = bytes(data), 0

    def u16(self):
        return struct.unpack('>H', self.take(2))[0]

    def u32(self):
        return struct.unpack('>I', self.take(4))[0]

    def tpm2b(self):
        return self.take(self.u16())

    def done(self):
        return self.pos == len(self.data)


def parse_pub_area(raw: bytes):
    """(type, nameAlg, public key object) of a TPMT_PUBLIC."""
    r = _Reader(raw)
    key_type, name_alg = r.u16(), r.u16()
    r.u32()          # objectAttributes
    r.tpm2b()        # authPolicy
    sym = r.u16()
    if sym != TPM_ALG_NULL:
        r.u16(), r.u16()
    scheme = r.u16()
    if scheme != TPM_ALG_NULL:
        r.u16()
    if key_type == TPM_ALG_RSA:
        r.u16()      # keyBits
        exponent = r.u32() or 65537
        n = int.from_bytes(r.tpm2b(), 'big')
        key = rsa.RSAPublicNumbers(exponent, n).public_key()
    elif key_type == TPM_ALG_ECC:
        curve = r.u16()
        kdf = r.u16()
        if kdf != TPM_ALG_NULL:
            r.u16()
        x, y = r.tpm2b(), r.tpm2b()
        if curve != TPM_ECC_NIST_P256:
            raise WebAuthnError('bad_attestation', 'tpm curve')
        key = ec.EllipticCurvePublicNumbers(int.from_bytes(x, 'big'), int.from_bytes(y, 'big'),
                                            ec.SECP256R1()).public_key()
    else:
        raise WebAuthnError('bad_attestation', 'tpm key type')
    if not r.done():
        raise WebAuthnError('bad_attestation', 'tpm pubArea trailing data')
    return key_type, name_alg, key


def parse_cert_info(raw: bytes) -> dict:
    r = _Reader(raw)
    out = {'magic': r.u32(), 'type': r.u16(), 'qualified_signer': r.tpm2b(), 'extra_data': r.tpm2b()}
    r.take(17)       # clockInfo
    r.take(8)        # firmwareVersion
    out['name'] = r.tpm2b()
    out['qualified_name'] = r.tpm2b()
    if not r.done():
        raise WebAuthnError('bad_attestation', 'tpm certInfo trailing data')
    return out


def _check_aik_cert(leaf, aaguid: bytes):
    _check_aik_profile(leaf)
    _check_aik_aaguid(leaf, aaguid)


def _check_aik_profile(leaf):
    if leaf.version != x509.Version.v3:
        raise WebAuthnError('bad_attestation', 'aik version')
    if len(leaf.subject) != 0:
        raise WebAuthnError('bad_attestation', 'aik subject must be empty')
    try:
        san = leaf.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
    except x509.ExtensionNotFound:
        raise WebAuthnError('bad_attestation', 'aik subject alternative name')
    if not san.critical:
        raise WebAuthnError('bad_attestation', 'aik subject alternative name not critical')
    try:
        eku = leaf.extensions.get_extension_for_oid(ExtensionOID.EXTENDED_KEY_USAGE).value
    except x509.ExtensionNotFound:
        raise WebAuthnError('bad_attestation', 'aik extended key usage')
    if OID_TCG_KP_AIK_CERTIFICATE not in list(eku):
        raise WebAuthnError('bad_attestation', 'aik extended key usage')
    try:
        bc = leaf.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
    except x509.ExtensionNotFound:
        raise WebAuthnError('bad_attestation', 'aik basic constraints')
    if bc.ca:
        raise WebAuthnError('bad_attestation', 'aik is a CA')


def _check_aik_aaguid(leaf, aaguid: bytes):
    from .webauthn_attestation import FIDO_GEN_CE_AAGUID
    try:
        ext = leaf.extensions.get_extension_for_oid(FIDO_GEN_CE_AAGUID)
    except x509.ExtensionNotFound:
        return
    if ext.critical:
        raise WebAuthnError('bad_attestation', 'aaguid extension critical')
    value = ext.value.value
    if len(value) != 18 or value[0] != 0x04 or value[1] != 16 or value[2:] != bytes(aaguid):
        raise WebAuthnError('aaguid_mismatch', 'attestation certificate names another authenticator')


def _check_cert_info(info, expected_extra_data, name_alg, pub_area):
    if info['magic'] != TPM_GENERATED_VALUE or info['type'] != TPM_ST_ATTEST_CERTIFY:
        raise WebAuthnError('bad_attestation', 'tpm certInfo magic or type')
    if info['extra_data'] != expected_extra_data:
        raise WebAuthnError('bad_attestation', 'tpm extraData mismatch')
    name_hash = TPM_NAME_HASHES.get(name_alg)
    if name_hash is None or info['name'] != struct.pack('>H', name_alg) + name_hash(pub_area).digest():
        raise WebAuthnError('bad_attestation', 'tpm attested name mismatch')


def verify_tpm(att_stmt, auth, client_hash, credential_key) -> list:
    if att_stmt.get('ver') != '2.0':
        raise WebAuthnError('bad_attestation', 'tpm version')
    stmt_alg = att_stmt.get('alg')
    if stmt_alg not in ALG_HASH:
        raise WebAuthnError('bad_attestation', 'alg')
    pub_area, cert_info_raw = att_stmt.get('pubArea'), att_stmt.get('certInfo')
    if not isinstance(pub_area, bytes) or not isinstance(cert_info_raw, bytes) \
            or len(pub_area) > 4096 or len(cert_info_raw) > 4096:
        raise WebAuthnError('bad_attestation', 'tpm structures')
    _type, name_alg, pub_key = parse_pub_area(pub_area)
    if not _same_key(pub_key, credential_key):
        raise WebAuthnError('bad_attestation', 'tpm pubArea is not the credential key')
    _check_cert_info(parse_cert_info(cert_info_raw), ALG_HASH[stmt_alg](auth.raw + client_hash).digest(),
                     name_alg, pub_area)
    chain = _load_chain(att_stmt)
    webauthn.verify_signature(stmt_alg, chain[0].public_key(), att_stmt.get('sig'), cert_info_raw)
    _check_aik_cert(chain[0], auth.aaguid)
    return chain
