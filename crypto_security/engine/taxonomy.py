"""Cryptographic taxonomy (158): names -> normalized algorithm records.

Pure and declarative: no database, no network, no judgement. Whether an
algorithm is acceptable is decided by policy rules for a stated purpose, never
here. The original name is always returned next to the normalized one, and a
name that is not recognized is returned as unknown, never guessed from a
similar name.

    normalize(name) -> Algorithm
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

TAXONOMY_VERSION = 1


@dataclass(frozen=True)
class Algorithm:
    key: str                  # stable id, '' = not recognized
    label: str
    family: str
    kind: str                 # public_key, symmetric, hash, mac, password, kdf, pqc, hybrid, unknown
    uses: tuple = ()          # vocab.PURPOSES keys the algorithm can serve
    parameter: str = ''       # key size, curve or parameter set
    quantum: str = 'unknown'  # vulnerable, resistant, hybrid, symmetric, unknown
    components: tuple = ()    # keys of both halves of a hybrid
    original: str = ''

    @property
    def recognized(self):
        return bool(self.key)


SIG, KEX, BULK, REST = 'signature', 'key_establishment', 'bulk_encryption', 'storage_encryption'
_TABLE = {}
_ALIASES = {}


def _squash(name):
    return re.sub(r'[^a-z0-9]+', '', name.lower())


def _add(key, label, family, kind, uses, quantum, *aliases, parameter='', components=()):
    if key in _TABLE:
        raise ValueError(f'duplicate algorithm {key}')
    _TABLE[key] = Algorithm(key, label, family, kind, tuple(uses), parameter, quantum, tuple(components))
    for alias in (key, label, *aliases):
        squashed = _squash(alias)
        if _ALIASES.setdefault(squashed, key) != key:
            raise ValueError(f'alias {alias!r} names both {_ALIASES[squashed]} and {key}')


# --- public key ---
_add('rsa', 'RSA', 'RSA', 'public_key', (SIG, KEX), 'vulnerable', 'rsaEncryption', 'ssh-rsa',
     'rsa-sha2-256', 'rsa-sha2-512')
_add('dsa', 'DSA', 'DSA', 'public_key', (SIG,), 'vulnerable', 'ssh-dss', 'dss')
_add('dh', 'Diffie-Hellman', 'DH', 'public_key', (KEX,), 'vulnerable', 'DHE', 'FFDHE', 'finite field dh')
_add('ecdh', 'ECDH', 'ECDH', 'public_key', (KEX,), 'vulnerable')
_add('ecdhe', 'ECDHE', 'ECDH', 'public_key', (KEX,), 'vulnerable')
_add('ecdsa', 'ECDSA', 'ECDSA', 'public_key', (SIG,), 'vulnerable')
_add('eddsa', 'EdDSA', 'EdDSA', 'public_key', (SIG,), 'vulnerable')
_add('ed25519', 'Ed25519', 'EdDSA', 'public_key', (SIG,), 'vulnerable', 'ssh-ed25519', parameter='Ed25519')
_add('ed448', 'Ed448', 'EdDSA', 'public_key', (SIG,), 'vulnerable', parameter='Ed448')
_add('x25519', 'X25519', 'ECDH', 'public_key', (KEX,), 'vulnerable', 'curve25519', 'curve25519-sha256',
     'curve25519-sha256@libssh.org', parameter='X25519')
_add('x448', 'X448', 'ECDH', 'public_key', (KEX,), 'vulnerable', 'curve448', parameter='X448')
# A curve name alone does not say whether it signs or agrees keys.
_add('p256', 'P-256', 'NIST curve', 'public_key', (SIG, KEX), 'vulnerable', 'secp256r1', 'prime256v1', 'nistp256',
     parameter='P-256')
_add('p384', 'P-384', 'NIST curve', 'public_key', (SIG, KEX), 'vulnerable', 'secp384r1', 'nistp384',
     parameter='P-384')
_add('p521', 'P-521', 'NIST curve', 'public_key', (SIG, KEX), 'vulnerable', 'secp521r1', 'nistp521',
     parameter='P-521')
for _b in (256, 320, 384, 512):
    _add(f'brainpoolp{_b}r1', f'Brainpool P{_b}r1', 'Brainpool curve', 'public_key', (SIG, KEX), 'vulnerable',
         parameter=f'brainpoolP{_b}r1')
for _n, _b in ((1, 768), (2, 1024), (5, 1536), (14, 2048), (15, 3072), (16, 4096), (17, 6144), (18, 8192)):
    _add(f'modp{_b}', f'MODP {_b} (group {_n})', 'DH', 'public_key', (KEX,), 'vulnerable', f'modp-{_b}',
         f'dh group {_n}', f'diffie-hellman group {_n}', parameter=str(_b))

# --- symmetric ---
for _b in (128, 192, 256):
    _add(f'aes{_b}', f'AES-{_b}', 'AES', 'symmetric', (BULK, REST), 'symmetric', parameter=str(_b))
    _add(f'aes{_b}gcm', f'AES-{_b}-GCM', 'AES', 'symmetric', (BULK, REST), 'symmetric', f'aes{_b}-gcm@openssh.com',
         parameter=str(_b))
    _add(f'aes{_b}cbc', f'AES-{_b}-CBC', 'AES', 'symmetric', (BULK, REST), 'symmetric', parameter=str(_b))
    _add(f'aes{_b}ctr', f'AES-{_b}-CTR', 'AES', 'symmetric', (BULK,), 'symmetric', parameter=str(_b))
for _b in (128, 256):
    _add(f'aes{_b}xts', f'AES-{_b}-XTS', 'AES', 'symmetric', (REST,), 'symmetric', f'xts-aes-{_b}',
         parameter=str(_b))
_add('aes', 'AES (size not stated)', 'AES', 'symmetric', (BULK, REST), 'symmetric', 'AES')
_add('aesgcm', 'AES-GCM (size not stated)', 'AES', 'symmetric', (BULK, REST), 'symmetric', 'AES-GCM')
_add('aesxts', 'AES-XTS (size not stated)', 'AES', 'symmetric', (REST,), 'symmetric', 'AES-XTS')
_add('chacha20', 'ChaCha20', 'ChaCha20', 'symmetric', (BULK,), 'symmetric', parameter='256')
_add('chacha20poly1305', 'ChaCha20-Poly1305', 'ChaCha20', 'symmetric', (BULK,), 'symmetric',
     'chacha20-poly1305@openssh.com', parameter='256')
_add('3des', 'Triple DES', '3DES', 'symmetric', (BULK, REST), 'symmetric', '3DES-CBC', 'DES3', 'TDEA',
     'des-ede3-cbc')
_add('des', 'DES', 'DES', 'symmetric', (BULK, REST), 'symmetric', 'des-cbc', parameter='56')
_add('rc4', 'RC4', 'RC4', 'symmetric', (BULK,), 'symmetric', 'arcfour')
_add('blowfish', 'Blowfish', 'Blowfish', 'symmetric', (BULK, REST), 'symmetric', 'bf-cbc', 'blowfish-cbc')

# --- hash, MAC, passwords, key derivation ---
_add('md5', 'MD5', 'MD5', 'hash', ('hash',), 'symmetric')
_add('sha1', 'SHA-1', 'SHA-1', 'hash', ('hash',), 'symmetric', 'sha')
for _b in (224, 256, 384, 512):
    _add(f'sha{_b}', f'SHA-{_b}', 'SHA-2', 'hash', ('hash',), 'symmetric', f'sha2-{_b}', parameter=str(_b))
    _add(f'sha3-{_b}', f'SHA3-{_b}', 'SHA-3', 'hash', ('hash',), 'symmetric', parameter=str(_b))
for _h in ('md5', 'sha1', 'sha256', 'sha384', 'sha512'):
    _add(f'hmac-{_h}', f'HMAC-{_TABLE[_h].label}', 'HMAC', 'mac', ('mac',), 'symmetric', parameter=_h)
_add('hmac', 'HMAC (hash not stated)', 'HMAC', 'mac', ('mac',), 'symmetric', 'HMAC')
for _k, _l in (('argon2', 'Argon2'), ('argon2id', 'Argon2id'), ('argon2i', 'Argon2i'), ('bcrypt', 'bcrypt'),
               ('scrypt', 'scrypt'), ('pbkdf2', 'PBKDF2')):
    _add(_k, _l, 'Argon2' if _k.startswith('argon2') else _l, 'password', ('password_storage', 'kdf'), 'symmetric')
_add('ntlm', 'NT hash', 'NT hash', 'password', ('password_storage',), 'symmetric', 'NTLM hash')
_add('hkdf', 'HKDF', 'HKDF', 'kdf', ('kdf',), 'symmetric')

# --- post-quantum ---
for _p in (512, 768, 1024):
    _add(f'mlkem{_p}', f'ML-KEM-{_p}', 'ML-KEM', 'pqc', (KEX,), 'resistant', parameter=f'ML-KEM-{_p}')
for _p in (44, 65, 87):
    _add(f'mldsa{_p}', f'ML-DSA-{_p}', 'ML-DSA', 'pqc', (SIG,), 'resistant', parameter=f'ML-DSA-{_p}')
for _h in ('SHA2', 'SHAKE'):
    for _p in ('128s', '128f', '192s', '192f', '256s', '256f'):
        _add(f'slhdsa-{_h}-{_p}'.lower(), f'SLH-DSA-{_h}-{_p}', 'SLH-DSA', 'pqc', (SIG,), 'resistant',
             parameter=f'{_h}-{_p}')
_add('mlkem', 'ML-KEM (set not stated)', 'ML-KEM', 'pqc', (KEX,), 'resistant', 'ML-KEM')
_add('mldsa', 'ML-DSA (set not stated)', 'ML-DSA', 'pqc', (SIG,), 'resistant', 'ML-DSA')
_add('slhdsa', 'SLH-DSA (set not stated)', 'SLH-DSA', 'pqc', (SIG,), 'resistant', 'SLH-DSA')
# The pre-standard submissions are different algorithms, not older names of the standards.
_add('kyber', 'Kyber (pre-standard)', 'Kyber', 'pqc', (KEX,), 'unknown', 'Kyber', 'kyber512', 'kyber768', 'kyber1024')
_add('dilithium', 'Dilithium (pre-standard)', 'Dilithium', 'pqc', (SIG,), 'unknown', 'Dilithium')
_add('sntrup761', 'Streamlined NTRU Prime 761', 'NTRU Prime', 'pqc', (KEX,), 'unknown', 'sntrup761')

# --- hybrids ---
_add('x25519mlkem768', 'X25519 + ML-KEM-768', 'Hybrid', 'hybrid', (KEX,), 'hybrid', 'X25519MLKEM768',
     'mlkem768x25519-sha256', components=('x25519', 'mlkem768'))
_add('p256mlkem768', 'P-256 + ML-KEM-768', 'Hybrid', 'hybrid', (KEX,), 'hybrid', 'SecP256r1MLKEM768',
     'mlkem768nistp256-sha256', components=('p256', 'mlkem768'))
_add('p384mlkem1024', 'P-384 + ML-KEM-1024', 'Hybrid', 'hybrid', (KEX,), 'hybrid', 'SecP384r1MLKEM1024',
     'mlkem1024nistp384-sha384', components=('p384', 'mlkem1024'))
_add('sntrup761x25519', 'X25519 + sntrup761', 'Hybrid', 'hybrid', (KEX,), 'hybrid', 'sntrup761x25519-sha512',
     'sntrup761x25519-sha512@openssh.com', components=('x25519', 'sntrup761'))
_add('x25519kyber768', 'X25519 + Kyber768 (pre-standard)', 'Hybrid', 'hybrid', (KEX,), 'hybrid',
     'X25519Kyber768Draft00', components=('x25519', 'kyber'))

_SIZED = re.compile(r'^(?:rsa|dsa|dh|dhe|ffdhe)[\s_-]*(\d{3,5})(?:[\s_-]*bits?)?$', re.IGNORECASE)
_SIGNATURES = re.compile(r'^(md5|sha1|sha224|sha256|sha384|sha512)with(rsa|dsa)(?:encryption)?$')
_ECDSA_WITH = re.compile(r'^ecdsawith(sha1|sha224|sha256|sha384|sha512)$')
# "ECDSA P-256", "ecdsa-sha2-nistp256", "ecdsa_secp256r1_sha256", "ECDHE secp384r1"
_ON_CURVE = re.compile(r'^(ecdsa|ecdhe?)(?:sha2)?((?:nist)?p(?:256|384|521)|secp(?:256|384|521)r1|prime256v1)'
                       r'(?:sha(?:256|384|512))?$')
MAX_NAME = 200


def signature_hash(name):
    """Hash key inside a combined signature name ('sha1WithRSAEncryption'), or ''."""
    squashed = _squash(str(name or '')[:MAX_NAME])
    match = _SIGNATURES.match(squashed) or _ECDSA_WITH.match(squashed)
    return match.group(1) if match else ''


def _signature(original, squashed):
    """A signature or key agreement named with its hash or curve; None otherwise."""
    signature = _SIGNATURES.match(squashed)
    if signature:
        return replace(_TABLE[signature.group(2)], original=original, uses=(SIG,))
    curve = _ON_CURVE.match(squashed)
    if curve:
        return replace(_TABLE[_ALIASES[curve.group(2)]], original=original,
                       uses=(SIG,) if curve.group(1) == 'ecdsa' else (KEX,))
    if _ECDSA_WITH.match(squashed):
        return replace(_TABLE['ecdsa'], original=original)
    return None


def normalize(name) -> Algorithm:
    original = str(name or '').strip()[:MAX_NAME]
    squashed = _squash(original)
    key = _ALIASES.get(squashed)
    if key:
        return replace(_TABLE[key], original=original)
    sized = _SIZED.match(original)
    if sized:
        base = {'r': 'rsa', 'f': 'dh'}.get(original[0].lower()) or ('dsa' if original[:3].lower() == 'dsa' else 'dh')
        return replace(_TABLE[base], original=original, parameter=sized.group(1))
    return _signature(original, squashed) or Algorithm('', original or 'Not stated', '', 'unknown', original=original)


def get(key):
    return _TABLE.get(key)


def all_algorithms():
    return tuple(_TABLE.values())
