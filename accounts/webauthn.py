"""
WebAuthn (passkey) verification without an external WebAuthn library.

Only what a relying party needs to register a passkey and check a sign-in
assertion (W3C Web Authentication Level 2, sections 7.1 and 7.2):

  * a strict, minimal CBOR decoder (RFC 8949) for the attestation object,
    authenticator data and COSE keys: definite lengths only, no tags, no
    floats, bounded nesting and size, no duplicate map keys, no trailing
    bytes;
  * COSE public keys for ES256 (alg -7, EC2 / P-256) and RS256 (alg -257,
    RSA >= 2048 bits) loaded with `cryptography`; every other algorithm is
    refused;
  * clientDataJSON checks: type, single-use challenge (constant-time),
    exact origin, no cross-origin;
  * authenticator data checks: rpIdHash == SHA-256(rpId), user present,
    user verified when required, attested credential data on registration,
    exact length (extensions parsed and bounded, never trusted);
  * attestation formats "none" and "packed" (self attestation, or an x5c
    leaf whose signature is checked). The attestation is never treated as
    proof of the authenticator's make: no trust anchors are configured and
    the result says so (`attestation_trusted` is always False);
  * assertion signature over authenticatorData || SHA-256(clientDataJSON)
    and the signature counter, which must grow whenever either side is
    non-zero (a regression suggests a cloned authenticator).

Every failure raises WebAuthnError with a short machine code; callers show
a generic message and audit the code.
"""
import base64
import hashlib
import hmac
import json
import struct
from dataclasses import dataclass

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

ALG_ES256 = -7
ALG_RS256 = -257
SUPPORTED_ALGS = (ALG_ES256, ALG_RS256)

FLAG_UP = 0x01
FLAG_UV = 0x04
FLAG_BE = 0x08
FLAG_BS = 0x10
FLAG_AT = 0x40
FLAG_ED = 0x80

MAX_CBOR_BYTES = 16 * 1024
MAX_CBOR_DEPTH = 8
MAX_CBOR_ITEMS = 256
MAX_CREDENTIAL_ID = 1023
MAX_CLIENT_DATA = 4096
MIN_RSA_BITS = 2048


class WebAuthnError(Exception):
    def __init__(self, code, detail=''):
        super().__init__(f'{code}: {detail}' if detail else code)
        self.code = code
        self.detail = detail


# --- base64url ----------------------------------------------------------

def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64url_decode(value, field='value') -> bytes:
    if not isinstance(value, str) or len(value) > 64 * 1024:
        raise WebAuthnError('bad_encoding', field)
    s = value.strip()
    if not s or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_=' for c in s):
        raise WebAuthnError('bad_encoding', field)
    s = s.rstrip('=')
    try:
        return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))
    except (ValueError, TypeError):
        raise WebAuthnError('bad_encoding', field)


# --- CBOR -----------------------------------------------------------------

class _Reader:
    # (code, detail) of the error raised when a read runs past the end; subclasses for other formats override it.
    _truncated = ('bad_cbor', 'truncated')

    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.items = 0

    def take(self, n):
        if n < 0 or self.pos + n > len(self.data):
            raise WebAuthnError(*self._truncated)
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def argument(self, info):
        if info < 24:
            return info
        if info == 24:
            value = self.take(1)[0]
        elif info == 25:
            value = struct.unpack('>H', self.take(2))[0]
        elif info == 26:
            value = struct.unpack('>I', self.take(4))[0]
        elif info == 27:
            value = struct.unpack('>Q', self.take(8))[0]
        elif info == 31:
            raise WebAuthnError('bad_cbor', 'indefinite length')
        else:
            raise WebAuthnError('bad_cbor', 'reserved additional info')
        return value

    def item(self, depth=0):
        if depth > MAX_CBOR_DEPTH:
            raise WebAuthnError('bad_cbor', 'nesting too deep')
        self.items += 1
        if self.items > MAX_CBOR_ITEMS:
            raise WebAuthnError('bad_cbor', 'too many items')
        initial = self.take(1)[0]
        major, info = initial >> 5, initial & 0x1F
        if major == 7:
            if info == 20:
                return False
            if info == 21:
                return True
            if info == 22:
                return None
            raise WebAuthnError('bad_cbor', 'unsupported simple value or float')
        value = self.argument(info)
        if major == 0:
            return value
        if major == 1:
            return -1 - value
        if major == 2:
            return bytes(self.take(value))
        if major == 3:
            try:
                return self.take(value).decode('utf-8')
            except UnicodeDecodeError:
                raise WebAuthnError('bad_cbor', 'invalid text')
        if major == 4:
            if value > len(self.data) - self.pos:
                raise WebAuthnError('bad_cbor', 'array longer than input')
            return [self.item(depth + 1) for _ in range(value)]
        if major == 5:
            if value * 2 > len(self.data) - self.pos:
                raise WebAuthnError('bad_cbor', 'map longer than input')
            out = {}
            for _ in range(value):
                key = self.item(depth + 1)
                if not isinstance(key, (int, str)) or isinstance(key, bool):
                    raise WebAuthnError('bad_cbor', 'map key type')
                if key in out:
                    raise WebAuthnError('bad_cbor', 'duplicate map key')
                out[key] = self.item(depth + 1)
            return out
        raise WebAuthnError('bad_cbor', 'tags are not accepted')


def cbor_decode_prefix(data: bytes):
    """(value, bytes consumed) for the first CBOR item in `data`."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_CBOR_BYTES:
        raise WebAuthnError('bad_cbor', 'size')
    reader = _Reader(bytes(data))
    value = reader.item()
    return value, reader.pos


def cbor_decode(data: bytes):
    """Exactly one CBOR item; trailing bytes are refused."""
    value, used = cbor_decode_prefix(data)
    if used != len(data):
        raise WebAuthnError('bad_cbor', 'trailing bytes')
    return value


# --- COSE keys --------------------------------------------------------------

def load_cose_key(cose):
    """(alg, public key object) from a decoded COSE_Key map."""
    if not isinstance(cose, dict):
        raise WebAuthnError('bad_key', 'not a map')
    kty, alg = cose.get(1), cose.get(3)
    if alg not in SUPPORTED_ALGS:
        raise WebAuthnError('unsupported_alg', str(alg))
    if alg == ALG_ES256:
        x, y = cose.get(-2), cose.get(-3)
        if kty != 2 or cose.get(-1) != 1 or not isinstance(x, bytes) or not isinstance(y, bytes) \
                or len(x) != 32 or len(y) != 32:
            raise WebAuthnError('bad_key', 'EC2 P-256 parameters')
        try:
            key = ec.EllipticCurvePublicNumbers(
                int.from_bytes(x, 'big'), int.from_bytes(y, 'big'), ec.SECP256R1()).public_key()
        except ValueError:
            raise WebAuthnError('bad_key', 'point not on curve')
        return alg, key
    n, e = cose.get(-1), cose.get(-2)
    if kty != 3 or not isinstance(n, bytes) or not isinstance(e, bytes) or not n or not e or len(e) > 8:
        raise WebAuthnError('bad_key', 'RSA parameters')
    n_int, e_int = int.from_bytes(n, 'big'), int.from_bytes(e, 'big')
    if n_int.bit_length() < MIN_RSA_BITS or e_int < 3 or e_int % 2 == 0:
        raise WebAuthnError('bad_key', 'RSA key too small or bad exponent')
    try:
        key = rsa.RSAPublicNumbers(e_int, n_int).public_key()
    except ValueError:
        raise WebAuthnError('bad_key', 'RSA key')
    return alg, key


def verify_signature(alg, key, signature: bytes, data: bytes):
    if not isinstance(signature, (bytes, bytearray)) or not signature or len(signature) > 1024:
        raise WebAuthnError('bad_signature', 'missing')
    try:
        if alg == ALG_ES256:
            if not isinstance(key, ec.EllipticCurvePublicKey):
                raise WebAuthnError('bad_signature', 'key type')
            key.verify(bytes(signature), data, ec.ECDSA(hashes.SHA256()))
        elif alg == ALG_RS256:
            if not isinstance(key, rsa.RSAPublicKey):
                raise WebAuthnError('bad_signature', 'key type')
            key.verify(bytes(signature), data, padding.PKCS1v15(), hashes.SHA256())
        else:
            raise WebAuthnError('unsupported_alg', str(alg))
    except InvalidSignature:
        raise WebAuthnError('bad_signature')
    except ValueError:
        raise WebAuthnError('bad_signature', 'malformed')


# --- authenticator data -----------------------------------------------------

@dataclass
class AuthData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    aaguid: bytes = b''
    credential_id: bytes = b''
    cose_key: dict = None
    raw: bytes = b''

    @property
    def user_present(self):
        return bool(self.flags & FLAG_UP)

    @property
    def user_verified(self):
        return bool(self.flags & FLAG_UV)

    @property
    def backup_eligible(self):
        return bool(self.flags & FLAG_BE)

    @property
    def backup_state(self):
        return bool(self.flags & FLAG_BS)


def parse_auth_data(data: bytes) -> AuthData:
    if not isinstance(data, (bytes, bytearray)) or len(data) < 37 or len(data) > MAX_CBOR_BYTES:
        raise WebAuthnError('bad_auth_data', 'length')
    data = bytes(data)
    out = AuthData(rp_id_hash=data[:32], flags=data[32],
                   sign_count=struct.unpack('>I', data[33:37])[0], raw=data)
    pos = 37
    if out.flags & FLAG_AT:
        if len(data) < pos + 18:
            raise WebAuthnError('bad_auth_data', 'attested credential data truncated')
        out.aaguid = data[pos:pos + 16]
        cred_len = struct.unpack('>H', data[pos + 16:pos + 18])[0]
        pos += 18
        if cred_len == 0 or cred_len > MAX_CREDENTIAL_ID or len(data) < pos + cred_len:
            raise WebAuthnError('bad_auth_data', 'credential id length')
        out.credential_id = data[pos:pos + cred_len]
        pos += cred_len
        cose, used = cbor_decode_prefix(data[pos:])
        if not isinstance(cose, dict):
            raise WebAuthnError('bad_auth_data', 'credential public key')
        out.cose_key = cose
        pos += used
    if out.flags & FLAG_ED:
        extensions, used = cbor_decode_prefix(data[pos:])
        if not isinstance(extensions, dict):
            raise WebAuthnError('bad_auth_data', 'extensions')
        pos += used
    if pos != len(data):
        raise WebAuthnError('bad_auth_data', 'trailing bytes')
    return out


# --- client data -------------------------------------------------------------

def check_client_data(client_data_json: bytes, expected_type, expected_challenge: bytes, origins):
    if not isinstance(client_data_json, (bytes, bytearray)) or not client_data_json \
            or len(client_data_json) > MAX_CLIENT_DATA:
        raise WebAuthnError('bad_client_data', 'size')
    try:
        client = json.loads(bytes(client_data_json).decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise WebAuthnError('bad_client_data', 'not JSON')
    if not isinstance(client, dict):
        raise WebAuthnError('bad_client_data', 'not an object')
    if client.get('type') != expected_type:
        raise WebAuthnError('wrong_type', str(client.get('type'))[:40])
    challenge = client.get('challenge')
    try:
        got = b64url_decode(challenge, 'challenge')
    except WebAuthnError:
        raise WebAuthnError('wrong_challenge')
    if not expected_challenge or not hmac.compare_digest(got, expected_challenge):
        raise WebAuthnError('wrong_challenge')
    if not isinstance(client.get('origin'), str) or client['origin'] not in set(origins):
        raise WebAuthnError('wrong_origin', str(client.get('origin'))[:200])
    if client.get('crossOrigin') is True:
        raise WebAuthnError('wrong_origin', 'cross-origin')
    return client


def _check_rp_and_flags(auth: AuthData, rp_id, require_uv):
    if not hmac.compare_digest(auth.rp_id_hash, hashlib.sha256(rp_id.encode('idna')).digest()):
        raise WebAuthnError('wrong_rp_id')
    if not auth.user_present:
        raise WebAuthnError('user_not_present')
    if require_uv and not auth.user_verified:
        raise WebAuthnError('user_not_verified')


# --- registration ------------------------------------------------------------

@dataclass
class RegisteredCredential:
    credential_id: bytes
    public_key: bytes  # the COSE key, CBOR-encoded as the authenticator sent it
    alg: int
    sign_count: int
    aaguid: bytes
    fmt: str
    user_verified: bool
    backup_eligible: bool
    backup_state: bool
    attestation_trusted: bool = False


def _verify_packed(att_stmt, auth: AuthData, client_hash, alg, key):
    if not isinstance(att_stmt, dict):
        raise WebAuthnError('bad_attestation', 'statement')
    sig = att_stmt.get('sig')
    stmt_alg = att_stmt.get('alg')
    signed = auth.raw + client_hash
    x5c = att_stmt.get('x5c')
    if x5c is None:
        if stmt_alg != alg:
            raise WebAuthnError('bad_attestation', 'self attestation alg mismatch')
        verify_signature(alg, key, sig, signed)
        return
    if not isinstance(x5c, list) or not x5c or not isinstance(x5c[0], bytes) or stmt_alg not in SUPPORTED_ALGS:
        raise WebAuthnError('bad_attestation', 'x5c')
    try:
        leaf = x509.load_der_x509_certificate(x5c[0]).public_key()
    except ValueError:
        raise WebAuthnError('bad_attestation', 'certificate')
    verify_signature(stmt_alg, leaf, sig, signed)


def verify_registration(*, client_data_json: bytes, attestation_object: bytes, challenge: bytes,
                        rp_id: str, origins, require_uv=False) -> RegisteredCredential:
    client_data_json = bytes(client_data_json or b'')
    check_client_data(client_data_json, 'webauthn.create', challenge, origins)
    att = cbor_decode(attestation_object)
    if not isinstance(att, dict) or not isinstance(att.get('fmt'), str) \
            or not isinstance(att.get('authData'), bytes) or 'attStmt' not in att:
        raise WebAuthnError('bad_attestation', 'object')
    auth = parse_auth_data(att['authData'])
    _check_rp_and_flags(auth, rp_id, require_uv)
    if not (auth.flags & FLAG_AT) or auth.cose_key is None:
        raise WebAuthnError('bad_auth_data', 'no attested credential data')
    alg, key = load_cose_key(auth.cose_key)
    client_hash = hashlib.sha256(client_data_json).digest()
    fmt = att['fmt']
    if fmt == 'none':
        if att['attStmt'] != {}:
            raise WebAuthnError('bad_attestation', 'none with a statement')
    elif fmt == 'packed':
        _verify_packed(att['attStmt'], auth, client_hash, alg, key)
    else:
        raise WebAuthnError('unsupported_attestation', fmt[:40])
    # Store the key exactly as received (re-encoding is unnecessary: the
    # decoder already validated it); slice it back out of authData.
    start = 37 + 18 + len(auth.credential_id)
    _, used = cbor_decode_prefix(auth.raw[start:])
    return RegisteredCredential(
        credential_id=auth.credential_id, public_key=auth.raw[start:start + used], alg=alg,
        sign_count=auth.sign_count, aaguid=auth.aaguid, fmt=fmt,
        user_verified=auth.user_verified, backup_eligible=auth.backup_eligible,
        backup_state=auth.backup_state)


# --- authentication ----------------------------------------------------------

@dataclass
class AssertionResult:
    sign_count: int
    user_verified: bool
    backup_state: bool


def verify_authentication(*, client_data_json: bytes, authenticator_data: bytes, signature: bytes,
                          challenge: bytes, rp_id: str, origins, public_key: bytes, alg: int,
                          stored_sign_count: int, require_uv=False) -> AssertionResult:
    """Checks one assertion for a credential already chosen by the caller
    (who must have matched the credential id to the signed-in user).
    Raises WebAuthnError('sign_count') on a counter regression; the caller
    records it as a possible cloned authenticator."""
    client_data_json = bytes(client_data_json or b'')
    check_client_data(client_data_json, 'webauthn.get', challenge, origins)
    auth = parse_auth_data(authenticator_data)
    if auth.flags & FLAG_AT:
        raise WebAuthnError('bad_auth_data', 'attested data in an assertion')
    _check_rp_and_flags(auth, rp_id, require_uv)
    cose = cbor_decode(public_key)
    key_alg, key = load_cose_key(cose)
    if key_alg != alg:
        raise WebAuthnError('bad_key', 'stored algorithm mismatch')
    verify_signature(alg, key, signature, auth.raw + hashlib.sha256(client_data_json).digest())
    if (auth.sign_count or stored_sign_count) and auth.sign_count <= stored_sign_count:
        raise WebAuthnError('sign_count', f'{auth.sign_count} <= {stored_sign_count}')
    return AssertionResult(sign_count=auth.sign_count, user_verified=auth.user_verified,
                           backup_state=auth.backup_state)
