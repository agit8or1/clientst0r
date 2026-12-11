"""Storage for import staging files: encrypted at rest, private on disk.

Uploaded import files (`ImportJob.source_file`: spreadsheets, CSV and floor
plan exports) and attachments downloaded while staging a migration
rehearsal (`StagedRecord.blob`) can hold customer data and credentials.
They are written through `EncryptedStagingStorage`:

* the content is sealed with AES-256-GCM under a key derived from
  APP_MASTER_KEY with HKDF for this purpose only (`import_staging_v1`), the
  same construction as the vault and the encrypted model fields; reading
  tries APP_MASTER_KEY_PREVIOUS too, so a key rotation does not strand a
  staged import;
* new directories are created 0700 and files 0600;
* callers see the plaintext: `FieldFile.open()`, `.read()` and `.seek()`
  work as before, in text or binary mode.

A file written before this storage existed has no header and is read as it
is; the retention job (imports.retention) removes it within the retention
period like any other staging file.
"""
import os
import struct

from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage

MAGIC = b'CS0RSTG'
VERSION = 1
HEADER = MAGIC + struct.pack('B', VERSION)
NONCE_BYTES = 12
TAG_BYTES = 16
OVERHEAD = len(HEADER) + NONCE_BYTES + TAG_BYTES
KEY_CONTEXT = b'import_staging_v1'
AAD = b'imports.staging'


class StagingDecryptError(Exception):
    """A staged file could not be decrypted (wrong key or altered file)."""


def seal_bytes(data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from vault.encryption_v2 import derive_key
    nonce = os.urandom(NONCE_BYTES)
    return HEADER + nonce + AESGCM(derive_key(KEY_CONTEXT)).encrypt(nonce, bytes(data), AAD)


def is_sealed(raw: bytes) -> bool:
    return raw[:len(HEADER)] == HEADER


def open_bytes(raw: bytes) -> bytes:
    """Plaintext of a stored file; a file without the header is returned
    unchanged (written before encryption at rest)."""
    if not is_sealed(raw):
        return raw
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from vault.encryption import get_decryption_keys
    from vault.encryption_v2 import derive_key
    body = raw[len(HEADER):]
    if len(body) < NONCE_BYTES + TAG_BYTES:
        raise StagingDecryptError('Staged file is truncated')
    nonce, ct = body[:NONCE_BYTES], body[NONCE_BYTES:]
    for master in get_decryption_keys():
        try:
            return AESGCM(derive_key(KEY_CONTEXT, master)).decrypt(nonce, ct, AAD)
        except Exception:
            continue
    raise StagingDecryptError(
        'Staged file could not be decrypted with APP_MASTER_KEY or APP_MASTER_KEY_PREVIOUS')


class EncryptedStagingStorage(FileSystemStorage):
    """FileSystemStorage under MEDIA_ROOT that seals file content."""

    def __init__(self, **kwargs):
        kwargs.setdefault('file_permissions_mode', 0o600)
        kwargs.setdefault('directory_permissions_mode', 0o700)
        super().__init__(**kwargs)

    def _save(self, name, content):
        if hasattr(content, 'seek'):
            try:
                content.seek(0)
            except Exception:
                pass
        data = b''.join(
            c if isinstance(c, bytes) else str(c).encode('utf-8') for c in content.chunks())
        return super()._save(name, ContentFile(seal_bytes(data)))

    def _open(self, name, mode='rb'):
        if any(m in mode for m in 'wa+'):
            raise ValueError('Staging files are written with save(), not opened for writing.')
        with super()._open(name, 'rb') as fh:
            data = open_bytes(fh.read())
        if 'b' in mode:
            return ContentFile(data, name=name)
        return ContentFile(data.decode('utf-8'), name=name)

    def size(self, name):
        """Size of the plaintext, as callers expect."""
        size = super().size(name)
        try:
            with open(self.path(name), 'rb') as fh:
                if is_sealed(fh.read(len(HEADER))):
                    return max(0, size - OVERHEAD)
        except OSError:
            pass
        return size


_storage = None


def staging_storage():
    """The storage the import FileFields use (a callable, so migrations
    record a reference and tests may override MEDIA_ROOT)."""
    global _storage
    if _storage is None:
        _storage = EncryptedStagingStorage()
    return _storage
