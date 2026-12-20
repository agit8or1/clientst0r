"""
Security-key registration with attestation (151.11, WP-07, ARCHITECTURE §5.2).

The ordinary passkey registration (accounts.webauthn.verify_registration)
requests no attestation and never trusts one. Security-key enrolment asks the
authenticator for its attestation and checks it here against the attestation
root certificates an administrator configured for that authenticator model
(accounts.models.ApprovedAuthenticator). Only `cryptography` is used; no
network call is made.

Verified formats (W3C WebAuthn Level 2, §8.2 and §8.6):

* ``packed`` with an ``x5c`` chain: the statement signature over
  authenticatorData || SHA-256(clientDataJSON) with the leaf certificate's key,
  the leaf certificate requirements of §8.2.1 (version 3, OU "Authenticator
  Attestation", not a CA, the id-fido-gen-ce-aaguid extension, when present,
  not critical and equal to the credential's AAGUID), and the chain to a
  configured root;
* ``fido-u2f``: one P-256 certificate, the U2F signature over
  0x00 || rpIdHash || clientDataHash || credentialId || publicKeyU2F, and the
  chain to a configured root.

* ``tpm``, ``android-key`` and ``apple``: see
  accounts.webauthn_attestation_formats (151.11), then the same chain check.

``none``, ``packed`` self attestation and every other format
(``android-safetynet``, ...) are recorded with their format and treated as
unverified: such a credential is never an approved hardware key by
attestation (an administrator may still approve it individually when the
authenticator entry allows that).

Chain checks: at most MAX_CHAIN certificates; every certificate inside its
validity period; each certificate directly issued by the next (issuer name
and signature, ``Certificate.verify_directly_issued_by``); every issuer a CA
(basicConstraints cA=true, path length respected, keyCertSign when keyUsage
is present); the last certificate either is a configured root (byte-equal)
or is issued by one. The result names the root by its SHA-256 fingerprint so
a later removal of that root withdraws the approval (checked on use).
"""
import datetime
import hashlib
from dataclasses import dataclass

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtensionOID, NameOID, ObjectIdentifier

from . import webauthn
from .webauthn import FLAG_AT, WebAuthnError

FIDO_GEN_CE_AAGUID = ObjectIdentifier('1.3.6.1.4.1.45724.1.1.4')
ZERO_AAGUID = '00000000-0000-0000-0000-000000000000'
MAX_CHAIN = 5
MAX_ROOTS = 20
MAX_ROOTS_PEM = 64 * 1024
VERIFIED_FORMATS = ('packed', 'fido-u2f', 'tpm', 'android-key', 'apple')
RECORDED_FORMATS = ('none', 'packed', 'fido-u2f', 'tpm', 'android-key', 'android-safetynet', 'apple')


def format_aaguid(raw: bytes) -> str:
    h = bytes(raw or b'').hex()
    if len(h) != 32:
        return ''
    return f'{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}'


def normalise_aaguid(value) -> str:
    """'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx' (lower case) or '' when not an AAGUID."""
    h = ''.join(ch for ch in str(value or '').strip().lower() if ch != '-')
    if len(h) != 32 or any(ch not in '0123456789abcdef' for ch in h):
        return ''
    return format_aaguid(bytes.fromhex(h))


# --- trust roots ----------------------------------------------------------------------

class TrustRootError(ValueError):
    pass


def fingerprint(cert: x509.Certificate) -> str:
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def _is_ca(cert) -> bool:
    try:
        bc = cert.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
    except x509.ExtensionNotFound:
        return False
    return bool(bc.ca)


def parse_trust_roots(pem) -> list:
    """The CA certificates in a PEM text. Raises TrustRootError for anything
    else (no certificate, a non-CA certificate, too many, too large)."""
    text = (pem or '').strip()
    if not text:
        return []
    if len(text) > MAX_ROOTS_PEM:
        raise TrustRootError('The certificate text is too large.')
    try:
        certs = x509.load_pem_x509_certificates(text.encode('ascii', 'strict'))
    except (ValueError, UnicodeEncodeError):
        raise TrustRootError('The text is not one or more PEM certificates.')
    if len(certs) > MAX_ROOTS:
        raise TrustRootError(f'At most {MAX_ROOTS} root certificates per authenticator.')
    for cert in certs:
        if not _is_ca(cert):
            raise TrustRootError('Every root certificate must be a CA certificate (basicConstraints cA=true).')
    return certs


def root_fingerprints(pem) -> set:
    """Fingerprints of the configured roots; an unreadable text gives none (fail closed)."""
    try:
        return {fingerprint(c) for c in parse_trust_roots(pem)}
    except TrustRootError:
        return set()


# --- chain -------------------------------------------------------------------------------

def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _in_validity(cert, at) -> bool:
    return cert.not_valid_before_utc <= at <= cert.not_valid_after_utc


def _issuer_ok(issuer, below_count) -> bool:
    """`issuer` may sign certificates: a CA whose path length allows
    `below_count` intermediate CAs beneath it, with keyCertSign when keyUsage
    is present."""
    try:
        bc = issuer.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
    except x509.ExtensionNotFound:
        return False
    if not bc.ca:
        return False
    if bc.path_length is not None and below_count > bc.path_length:
        return False
    try:
        ku = issuer.extensions.get_extension_for_oid(ExtensionOID.KEY_USAGE).value
    except x509.ExtensionNotFound:
        return True
    return bool(ku.key_cert_sign)


def _issued_by(cert, issuer) -> bool:
    try:
        cert.verify_directly_issued_by(issuer)
        return True
    except (ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm):
        return False


def verify_chain(chain, roots, at=None) -> str:
    """The fingerprint of the configured root `chain` (leaf first) leads to;
    raises WebAuthnError('untrusted_attestation') when it leads to none."""
    at = at or _now()
    if not chain or len(chain) > MAX_CHAIN:
        raise WebAuthnError('untrusted_attestation', 'chain length')
    if not roots:
        raise WebAuthnError('untrusted_attestation', 'no roots configured')
    for cert in chain:
        if not _in_validity(cert, at):
            raise WebAuthnError('untrusted_attestation', 'certificate outside its validity period')
    # Each certificate is issued by the next one in the chain.
    for i in range(len(chain) - 1):
        issuer = chain[i + 1]
        if not _issuer_ok(issuer, i) or not _issued_by(chain[i], issuer):
            raise WebAuthnError('untrusted_attestation', 'broken chain')
    last = chain[-1]
    last_der = last.public_bytes(serialization.Encoding.DER)
    intermediates = len(chain) - 1
    for root in roots:
        if not _in_validity(root, at):
            continue
        if root.public_bytes(serialization.Encoding.DER) == last_der:
            if len(chain) == 1:
                # A leaf that is itself a configured root proves nothing.
                continue
            return fingerprint(root)
        if _issuer_ok(root, intermediates) and _issued_by(last, root):
            return fingerprint(root)
    raise WebAuthnError('untrusted_attestation', 'no configured root')


# --- statements ------------------------------------------------------------------------

@dataclass
class Attestation:
    fmt: str
    has_chain: bool = False        # an x5c chain was presented and its signature verified
    verified: bool = False         # the chain leads to a configured root
    root_fingerprint: str = ''
    reason: str = ''               # why it is not verified ('' when verified)
    chain: tuple = ()              # the parsed certificates (leaf first), never stored


def _load_x5c(x5c):
    if not isinstance(x5c, list) or not x5c or len(x5c) > MAX_CHAIN \
            or not all(isinstance(c, bytes) and 0 < len(c) <= 8192 for c in x5c):
        raise WebAuthnError('bad_attestation', 'x5c')
    try:
        return [x509.load_der_x509_certificate(c) for c in x5c]
    except ValueError:
        raise WebAuthnError('bad_attestation', 'certificate')


def _check_packed_leaf(leaf, aaguid: bytes):
    """WebAuthn §8.2.1 attestation certificate requirements."""
    if leaf.version != x509.Version.v3:
        raise WebAuthnError('bad_attestation', 'leaf version')
    subject = leaf.subject
    ou = [a.value for a in subject.get_attributes_for_oid(NameOID.ORGANIZATIONAL_UNIT_NAME)]
    if ou != ['Authenticator Attestation'] \
            or not subject.get_attributes_for_oid(NameOID.COUNTRY_NAME) \
            or not subject.get_attributes_for_oid(NameOID.ORGANIZATION_NAME) \
            or not subject.get_attributes_for_oid(NameOID.COMMON_NAME):
        raise WebAuthnError('bad_attestation', 'leaf subject')
    try:
        bc = leaf.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
    except x509.ExtensionNotFound:
        raise WebAuthnError('bad_attestation', 'leaf basic constraints')
    if bc.ca:
        raise WebAuthnError('bad_attestation', 'leaf is a CA')
    try:
        ext = leaf.extensions.get_extension_for_oid(FIDO_GEN_CE_AAGUID)
    except x509.ExtensionNotFound:
        return
    if ext.critical:
        raise WebAuthnError('bad_attestation', 'aaguid extension critical')
    value = ext.value.value  # UnrecognizedExtension: DER of an OCTET STRING
    if len(value) != 18 or value[0] != 0x04 or value[1] != 16 or value[2:] != bytes(aaguid):
        raise WebAuthnError('aaguid_mismatch', 'attestation certificate names another authenticator')


def _verify_packed_x5c(att_stmt, auth, client_hash) -> list:
    sig, stmt_alg = att_stmt.get('sig'), att_stmt.get('alg')
    if stmt_alg not in webauthn.SUPPORTED_ALGS:
        raise WebAuthnError('bad_attestation', 'alg')
    chain = _load_x5c(att_stmt.get('x5c'))
    webauthn.verify_signature(stmt_alg, chain[0].public_key(), sig, auth.raw + client_hash)
    _check_packed_leaf(chain[0], auth.aaguid)
    return chain


def _verify_fido_u2f(att_stmt, auth, client_hash, alg) -> list:
    chain = _load_x5c(att_stmt.get('x5c'))
    if len(chain) != 1:
        raise WebAuthnError('bad_attestation', 'fido-u2f needs exactly one certificate')
    leaf_key = chain[0].public_key()
    if not isinstance(leaf_key, ec.EllipticCurvePublicKey) or not isinstance(leaf_key.curve, ec.SECP256R1):
        raise WebAuthnError('bad_attestation', 'fido-u2f certificate key')
    if alg != webauthn.ALG_ES256:
        raise WebAuthnError('bad_attestation', 'fido-u2f credential key')
    x, y = auth.cose_key.get(-2), auth.cose_key.get(-3)
    public_u2f = b'\x04' + x + y
    data = b'\x00' + auth.rp_id_hash + client_hash + auth.credential_id + public_u2f
    webauthn.verify_signature(webauthn.ALG_ES256, leaf_key, att_stmt.get('sig'), data)
    return chain


@dataclass
class SecurityKeyRegistration:
    credential: webauthn.RegisteredCredential
    attestation: Attestation
    aaguid: str


def verify_security_key_registration(*, client_data_json: bytes, attestation_object: bytes, challenge: bytes,
                                     rp_id: str, origins, trust_roots_for=None) -> SecurityKeyRegistration:
    """Verify a navigator.credentials.create() response made with
    attestation 'direct' and user verification required.

    `trust_roots_for(aaguid_str)` returns the configured root certificates
    for that authenticator model (an empty list when there is no enabled
    entry). Raises WebAuthnError for anything malformed or with a bad
    signature; an attestation that is well formed but does not lead to a
    configured root is returned unverified (the key is still a passkey)."""
    client_data_json = bytes(client_data_json or b'')
    webauthn.check_client_data(client_data_json, 'webauthn.create', challenge, origins)
    att = webauthn.cbor_decode(attestation_object)
    if not isinstance(att, dict) or not isinstance(att.get('fmt'), str) \
            or not isinstance(att.get('authData'), bytes) or not isinstance(att.get('attStmt'), dict):
        raise WebAuthnError('bad_attestation', 'object')
    auth = webauthn.parse_auth_data(att['authData'])
    webauthn._check_rp_and_flags(auth, rp_id, require_uv=True)
    if not (auth.flags & FLAG_AT) or auth.cose_key is None:
        raise WebAuthnError('bad_auth_data', 'no attested credential data')
    alg, key = webauthn.load_cose_key(auth.cose_key)
    client_hash = hashlib.sha256(client_data_json).digest()
    fmt, stmt = att['fmt'][:40], att['attStmt']
    aaguid = format_aaguid(auth.aaguid)

    chain = None
    if fmt == 'none':
        if stmt != {}:
            raise WebAuthnError('bad_attestation', 'none with a statement')
        attestation = Attestation(fmt=fmt, reason='The authenticator sent no attestation.')
    elif fmt == 'packed' and stmt.get('x5c') is None:
        if stmt.get('alg') != alg:
            raise WebAuthnError('bad_attestation', 'self attestation alg mismatch')
        webauthn.verify_signature(alg, key, stmt.get('sig'), auth.raw + client_hash)
        attestation = Attestation(fmt=fmt, reason='Self attestation names no authenticator maker.')
    elif fmt == 'packed':
        chain = _verify_packed_x5c(stmt, auth, client_hash)
        attestation = Attestation(fmt=fmt, has_chain=True)
    elif fmt == 'fido-u2f':
        if auth.aaguid and any(auth.aaguid):
            raise WebAuthnError('bad_attestation', 'fido-u2f with an AAGUID')
        chain = _verify_fido_u2f(stmt, auth, client_hash, alg)
        attestation = Attestation(fmt=fmt, has_chain=True)
        aaguid = ZERO_AAGUID
    elif fmt in ('tpm', 'android-key', 'apple'):
        from . import webauthn_attestation_formats as formats
        if fmt == 'tpm':
            chain = formats.verify_tpm(stmt, auth, client_hash, key)
        elif fmt == 'android-key':
            chain = formats.verify_android_key(stmt, auth, client_hash, key, alg)
        else:
            chain = formats.verify_apple(stmt, auth, client_hash, key)
        attestation = Attestation(fmt=fmt, has_chain=True)
    else:
        attestation = Attestation(fmt=fmt, reason=f'The "{fmt}" attestation format is not verified here.')

    if chain is not None:
        attestation.chain = tuple(chain)
        roots = list(trust_roots_for(aaguid) or ()) if trust_roots_for else []
        if not roots:
            attestation.reason = 'No approved authenticator with root certificates matches this key model.'
        else:
            try:
                attestation.root_fingerprint = verify_chain(chain, roots)
                attestation.verified = True
            except WebAuthnError as exc:
                attestation.reason = f'The attestation does not chain to an approved root ({exc.detail}).'

    start = 37 + 18 + len(auth.credential_id)
    _, used = webauthn.cbor_decode_prefix(auth.raw[start:])
    credential = webauthn.RegisteredCredential(
        credential_id=auth.credential_id, public_key=auth.raw[start:start + used], alg=alg,
        sign_count=auth.sign_count, aaguid=auth.aaguid, fmt=fmt, user_verified=auth.user_verified,
        backup_eligible=auth.backup_eligible, backup_state=auth.backup_state,
        attestation_trusted=attestation.verified)
    return SecurityKeyRegistration(credential=credential, attestation=attestation, aaguid=aaguid)
