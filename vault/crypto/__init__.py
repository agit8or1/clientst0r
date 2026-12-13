"""Vault envelope encryption, format v3 (roadmap 151.6, docs/vault_security/ARCHITECTURE.md §2).

    root key (file, vault.keystore) -> customer KEK (VaultCustomerKey) -> record DEK (VaultDataKey)
        -> field key HKDF-SHA256(DEK, "cs0r-field-v1|" + purpose) -> AES-256-GCM

Only primitives from ``cryptography`` are used (AESGCM, HKDF-SHA256, os.urandom);
nothing here is a home-made algorithm. ``envelope`` seals and opens field values;
``keys`` manages the key rows and the write switch.

Compatibility: v3 is written only for records created while
``VaultCryptoState.envelope_writes`` is on (off by default, switched on only by the
migration tooling). Every existing value keeps reading through the legacy readers.
A record marked ``crypto_version=3`` accepts only v3 values (no silent downgrade).
Errors subclass ``vault.encryption_v2.EncryptionError`` so existing handlers fail
closed; messages never contain key material or plaintext.
"""
from vault.encryption_v2 import EncryptionDowngradeError, EncryptionError

V3_PREFIX = 'cs0r3$'
CRYPTO_VERSION_LEGACY = 2
CRYPTO_VERSION_ENVELOPE = 3


class EnvelopeError(EncryptionError):
    """Base class for envelope (v3) failures."""


class EnvelopeKeyMissing(EnvelopeError):
    """A root key, customer KEK or record DEK the value needs is not available."""


class EnvelopeIntegrityError(EnvelopeError):
    """Malformed value, failed authentication tag or mismatched binding."""


class EnvelopeWritesRefused(EnvelopeError):
    """Switching envelope writes on or off was refused (preconditions unmet)."""


def is_v3(value) -> bool:
    return isinstance(value, str) and value.startswith(V3_PREFIX)


__all__ = [
    'V3_PREFIX', 'CRYPTO_VERSION_LEGACY', 'CRYPTO_VERSION_ENVELOPE', 'EncryptionError',
    'EncryptionDowngradeError', 'EnvelopeError', 'EnvelopeKeyMissing', 'EnvelopeIntegrityError',
    'EnvelopeWritesRefused', 'is_v3',
]
