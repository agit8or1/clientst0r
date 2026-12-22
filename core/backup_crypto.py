"""Encryption of ``manage.py backup`` archives (roadmap 59.22).

Archives written since roadmap 59.22 (format marker ``CS0RBA1``, version 1) use the segmented
AES-256-GCM construction of the off-host backup (``core.offhost_backup.crypto``,
the STREAM layout): the tar is streamed through it, so neither the whole archive
nor an unencrypted copy of it is ever held in memory or written to disk, and a
changed, reordered, truncated or extended archive fails to decrypt.

The key is APP_MASTER_KEY, as before: each archive derives its own key with
HKDF-SHA256 from APP_MASTER_KEY and a random salt, under a context different
from the off-host backup's, so neither kind of archive opens as the other. The
header carries an 8-byte key id (SHA-256 of a fixed context and the key, never
the key) so restore picks APP_MASTER_KEY or APP_MASTER_KEY_PREVIOUS and can say
which key an archive needs.

Archives written before (a single Fernet token over the whole tar.gz, which
starts with ``gAAAAA``) are still read: Fernet needs the whole token in memory,
so those are decrypted the old way. Nothing else changes in the archive: the
same tar.gz with the same integrity manifest (core.backup_integrity).
"""
from __future__ import annotations

import os
from pathlib import Path

from core.offhost_backup import crypto

MAGIC = b'CS0RBA1\n'
PROFILE = crypto.Profile(magic=MAGIC, info=b'clientst0r on-host backup v1',
                         kid_context=b'clientst0r on-host backup key id v1\x00', key_label='APP_MASTER_KEY')
FERNET_PREFIX = b'gAAAAA'
FORMAT_STREAM = 'stream-v1'
FORMAT_FERNET = 'fernet'


class BackupDecryptError(Exception):
    """The archive is not readable with the configured keys. The message names no key or content."""


def detect(path) -> str:
    """``stream-v1``, ``fernet`` (written before 59.22) or ``unknown``."""
    with open(path, 'rb') as fh:
        head = fh.read(len(MAGIC))
    if head == MAGIC:
        return FORMAT_STREAM
    if head.startswith(FERNET_PREFIX):
        return FORMAT_FERNET
    return 'unknown'


def open_writer(sink, segment_size=crypto.SEGMENT_SIZE):
    """An EncryptingWriter under the current APP_MASTER_KEY; ``close()`` it to seal the last segment."""
    from vault.encryption import get_master_key
    return crypto.EncryptingWriter(sink, raw_key=get_master_key(), profile=PROFILE, segment_size=segment_size)


def _new_private_file(path):
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(fd, 'wb')


def decrypt_to_file(src_path, dst_path) -> str:
    """Decrypt an encrypted ``manage.py backup`` archive into ``dst_path`` (a new
    0600 file) with APP_MASTER_KEY, or APP_MASTER_KEY_PREVIOUS for an archive
    taken before a key rotation. Returns the format read. Raises
    BackupDecryptError; ``dst_path`` is removed on failure."""
    from vault.encryption import get_decryption_keys
    fmt = detect(src_path)
    dst_path = Path(dst_path)
    try:
        if fmt == FORMAT_STREAM:
            with open(src_path, 'rb') as src, _new_private_file(dst_path) as dst:
                crypto.decrypt_stream(src, dst, raw_keys=get_decryption_keys(), profile=PROFILE)
        elif fmt == FORMAT_FERNET:
            from cryptography.fernet import InvalidToken
            from vault.encryption import get_multi_fernet
            try:
                data = get_multi_fernet().decrypt(Path(src_path).read_bytes())
            except InvalidToken:
                raise BackupDecryptError('the encrypted archive did not authenticate: it was changed, or it was '
                                         'made with another APP_MASTER_KEY') from None
            with _new_private_file(dst_path) as dst:
                dst.write(data)
            del data
        else:
            raise BackupDecryptError('not an encrypted Clientst0r backup (unknown format)')
    except crypto.BackupCryptoError as e:
        dst_path.unlink(missing_ok=True)
        raise BackupDecryptError(f'the encrypted archive did not authenticate: {e}') from None
    except BackupDecryptError:
        dst_path.unlink(missing_ok=True)
        raise
    return fmt
