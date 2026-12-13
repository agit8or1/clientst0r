"""Encrypted offline recovery kit for the vault root key file (roadmap 151.3,
docs/vault_security/ARCHITECTURE.md §2.2).

Kit = JSON::

    {"format": "cs0r-root-kit-1", "install_id": ..., "kids": [...], "audit_kids": [...],
     "fingerprints": {kid: fp}, "created": iso,
     "kdf": {"name": "argon2id", "version": 19, "t": 3, "m": 262144, "p": 4, "len": 32, "salt": b64},
     "cipher": "aes-256-gcm", "nonce": b64, "ciphertext": b64}

The whole root key file JSON is encrypted with AES-256-GCM under a key derived
from the passphrase with Argon2id (argon2-cffi ``hash_secret_raw``). The
additional authenticated data is ``cs0r-root-kit-1|<install_id>|<kids>|`` plus
the canonical JSON of every header field (format, ids, fingerprints, KDF
parameters and salt, cipher, nonce, created), so changing any byte of the kit —
header or ciphertext — fails the GCM tag. A wrong passphrase and a tampered kit
produce the same error by design.

Only ``cryptography`` and ``argon2-cffi`` are used.
"""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timezone as dt_timezone

from argon2.low_level import ARGON2_VERSION, Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from vault.keystore import RootKeyFile, RootKeyFileInvalid, fingerprint

KIT_FORMAT = 'cs0r-root-kit-1'
# ARCHITECTURE §2.2: t=3, m=256 MiB, p=4.
DEFAULT_KDF = {'name': 'argon2id', 'version': ARGON2_VERSION, 't': 3, 'm': 262144, 'p': 4, 'len': 32}
# Floor for kits this code writes, and ceilings for kits it reads (a crafted
# kit must not make the server allocate unbounded memory).
MIN_KDF = {'t': 2, 'm': 65536, 'p': 1}
MAX_KDF = {'t': 16, 'm': 2097152, 'p': 16}
MIN_PASSPHRASE = 16
MAX_KIT_BYTES = 1 << 20


class KitError(Exception):
    """Kit cannot be opened or is malformed. Never carries secrets."""


class KitPassphraseError(KitError):
    pass


def check_passphrase(passphrase: str):
    """[] when acceptable, else reasons. At least 16 characters, not built
    from a handful of repeated characters, and a reasonable strength score
    (vault.utils.calculate_password_strength)."""
    problems = []
    if len(passphrase) < MIN_PASSPHRASE:
        problems.append(f'use at least {MIN_PASSPHRASE} characters')
    if len(set(passphrase)) < 8:
        problems.append('use more distinct characters (at least 8 different ones)')
    from vault.utils import calculate_password_strength
    if calculate_password_strength(passphrase)['score'] < 50:
        problems.append('too predictable: use several unrelated words, or mix in digits and symbols')
    return problems


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode('ascii')


def _unb64(s, what) -> bytes:
    try:
        return base64.b64decode(str(s), validate=True)
    except (ValueError, TypeError):
        raise KitError(f'recovery kit field {what} is not base64') from None


def _derive(passphrase: str, kdf: dict, salt: bytes) -> bytes:
    return hash_secret_raw(passphrase.encode('utf-8'), salt, time_cost=kdf['t'], memory_cost=kdf['m'],
                           parallelism=kdf['p'], hash_len=kdf['len'], type=Type.ID, version=kdf['version'])


HEADER_FIELDS = ('format', 'install_id', 'kids', 'audit_kids', 'fingerprints', 'created', 'kdf', 'cipher', 'nonce')


def _aad(header: dict) -> bytes:
    canon = json.dumps({k: header[k] for k in HEADER_FIELDS}, sort_keys=True, separators=(',', ':'))
    return f'{KIT_FORMAT}|{header["install_id"]}|{",".join(header["kids"])}|{canon}'.encode('utf-8')


def build_kit(keyfile: RootKeyFile, passphrase: str, *, kdf=None, enforce_floor=True) -> dict:
    """Encrypt ``keyfile`` into a kit dict. Raises KitPassphraseError on a weak
    passphrase. ``kdf`` overrides the defaults (tests use smaller memory with
    enforce_floor=False; the command always uses DEFAULT_KDF)."""
    problems = check_passphrase(passphrase)
    if problems:
        raise KitPassphraseError('passphrase refused: ' + '; '.join(problems))
    params = dict(DEFAULT_KDF, **(kdf or {}))
    if enforce_floor and any(params[k] < MIN_KDF[k] for k in MIN_KDF):
        raise KitError('KDF parameters below the minimum')
    salt, nonce = os.urandom(16), os.urandom(12)
    params['salt'] = _b64(salt)
    header = {
        'format': KIT_FORMAT,
        'install_id': keyfile.install_id,
        'kids': keyfile.kids(),
        'audit_kids': [a['kid'] for a in keyfile.audit_keys],
        'fingerprints': dict(keyfile.fingerprints(), **{a: fp for a, fp in keyfile.audit_fingerprints().items()}),
        'created': datetime.now(dt_timezone.utc).replace(microsecond=0).isoformat(),
        'kdf': params,
        'cipher': 'aes-256-gcm',
        'nonce': _b64(nonce),
    }
    key = _derive(passphrase, params, salt)
    ct = AESGCM(key).encrypt(nonce, keyfile.to_json_bytes(), _aad(header))
    return dict(header, ciphertext=_b64(ct))


def kit_to_bytes(kit: dict) -> bytes:
    return (json.dumps(kit, indent=2, sort_keys=True) + '\n').encode('utf-8')


def parse_kit(data: bytes) -> dict:
    if len(data) > MAX_KIT_BYTES:
        raise KitError('file is too large to be a recovery kit')
    try:
        kit = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise KitError('not a recovery kit (invalid JSON)') from None
    if not isinstance(kit, dict) or kit.get('format') != KIT_FORMAT:
        raise KitError(f'not a {KIT_FORMAT} recovery kit')
    missing = [k for k in HEADER_FIELDS + ('ciphertext',) if k not in kit]
    if missing:
        raise KitError('recovery kit is incomplete: ' + ', '.join(missing))
    kdf = kit['kdf']
    if not isinstance(kdf, dict) or kdf.get('name') != 'argon2id' or kit.get('cipher') != 'aes-256-gcm':
        raise KitError('recovery kit uses an unsupported KDF or cipher')
    for k in ('t', 'm', 'p', 'len', 'version'):
        if not isinstance(kdf.get(k), int) or isinstance(kdf.get(k), bool):
            raise KitError('recovery kit KDF parameters are malformed')
    if any(kdf[k] > MAX_KDF[k] or kdf[k] < 1 for k in MAX_KDF) or kdf['len'] != 32:
        raise KitError('recovery kit KDF parameters are out of range')
    if not isinstance(kit['kids'], list) or not all(isinstance(k, str) for k in kit['kids']):
        raise KitError('recovery kit key list is malformed')
    return kit


def open_kit(kit: dict, passphrase: str) -> RootKeyFile:
    """Decrypt in memory. KitError('...wrong passphrase or the kit was
    altered') when the tag fails; the two cases are indistinguishable."""
    kit = parse_kit(kit_to_bytes(kit)) if isinstance(kit, dict) else parse_kit(kit)
    salt = _unb64(kit['kdf'].get('salt', ''), 'salt')
    nonce = _unb64(kit['nonce'], 'nonce')
    ct = _unb64(kit['ciphertext'], 'ciphertext')
    if len(salt) < 16 or len(nonce) != 12:
        raise KitError('recovery kit salt or nonce has the wrong length')
    key = _derive(passphrase, kit['kdf'], salt)
    try:
        plain = AESGCM(key).decrypt(nonce, ct, _aad(kit))
    except InvalidTag:
        raise KitError('the recovery kit could not be opened: wrong passphrase or the kit was altered') from None
    try:
        keyfile = RootKeyFile.from_json_bytes(plain)
    except RootKeyFileInvalid as e:
        raise KitError(f'the recovery kit decrypted but its content is invalid: {e}') from None
    # Header and content must agree (they do for every kit build_kit writes).
    if keyfile.install_id != kit['install_id'] or keyfile.kids() != kit['kids']:
        raise KitError('recovery kit header does not match its encrypted content')
    fps = dict(keyfile.fingerprints(), **keyfile.audit_fingerprints())
    if fps != kit['fingerprints']:
        raise KitError('recovery kit fingerprints do not match its encrypted content')
    return keyfile


def compare_with_live(kit_file: RootKeyFile, live: RootKeyFile):
    """[] when every live root and audit key is in the kit with the same
    fingerprint and the install ids match, else a list of differences
    (kids and fingerprints only)."""
    diffs = []
    if kit_file.install_id != live.install_id:
        diffs.append('the kit belongs to a different installation (install id differs)')
    kit_fps = dict(kit_file.fingerprints(), **kit_file.audit_fingerprints())
    for kid, fp in dict(live.fingerprints(), **live.audit_fingerprints()).items():
        if kid not in kit_fps:
            diffs.append(f'key {kid} is not in the kit (export a new kit after rotation)')
        elif kit_fps[kid] != fp:
            diffs.append(f'key {kid} in the kit does not match the live key')
    return diffs


__all__ = ['KIT_FORMAT', 'DEFAULT_KDF', 'KitError', 'KitPassphraseError', 'build_kit', 'open_kit', 'parse_kit',
           'kit_to_bytes', 'check_passphrase', 'compare_with_live', 'fingerprint']
