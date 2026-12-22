"""Streaming encryption for off-host backup archives (Phase 94.3, SR-17).

The archive is encrypted with a **backup key**: 32 random bytes generated in
Settings -> Off-host Backups, shown once for escrow, and stored on this host
only sealed with the application's secret mechanism
(``EncryptedTextField``). It is not APP_MASTER_KEY and it is never written
into an archive.

Construction: AES-256-GCM from ``cryptography`` in the segmented "STREAM"
layout (Hoang, Reyhanitabar, Rogaway, Vizar 2015 — the layout age and Tink's
AES-GCM-HKDF streaming AEAD use). Nothing new is invented here:

* A per-archive key is derived with HKDF-SHA256 from the backup key and a
  random 32-byte salt, so nonces never repeat across archives.
* The plaintext is cut into fixed-size segments. Segment ``i`` is sealed with
  nonce ``prefix(7) || i (uint32, big endian) || last-flag (1 byte)`` and the
  file header as associated data.
* The last segment carries last-flag 1. A reader refuses a stream that ends
  without a last segment (truncation), continues after one (extension),
  reorders segments (counter in the nonce) or has a changed header.

File layout::

    MAGIC(8) VERSION(1) KEY_ID(8) SALT(32) NONCE_PREFIX(7) SEGMENT_SIZE(4)
    segment_0 ... segment_n        each = ciphertext || 16-byte GCM tag

KEY_ID is the first 8 bytes of SHA-256(backup key): it tells a restorer which
escrowed key an archive needs without revealing anything about it.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import struct
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b'CS0RBK1\n'
VERSION = 1
SEGMENT_SIZE = 1 << 20
TAG = 16
HKDF_INFO = b'clientst0r offhost backup v1'
KEY_PREFIX = 'csbk1_'
_HEADER = struct.Struct('>8sB8s32s7sI')
HEADER_SIZE = _HEADER.size


class BackupCryptoError(Exception):
    """Wrong key, damaged or truncated archive. The message is safe to show."""


@dataclass(frozen=True)
class Profile:
    """One use of the segmented format: its magic (the format marker), the HKDF
    context and how the 8-byte key id in the header is computed. The off-host
    backup and ``manage.py backup`` (roadmap 59.22) share the construction but
    not keys, magic or context, so an archive of one kind never opens as the
    other."""
    magic: bytes
    info: bytes
    kid_context: bytes = b''
    key_label: str = 'backup key'

    def kid(self, raw: bytes) -> bytes:
        return hashlib.sha256(self.kid_context + raw).digest()[:8]


OFFHOST = Profile(MAGIC, HKDF_INFO)


# ---------------------------------------------------------------------------
# keys
# ---------------------------------------------------------------------------

def generate_key() -> str:
    """A new backup key in its printable form (``csbk1_`` + base64url)."""
    return KEY_PREFIX + base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('=')


def decode_key(text: str) -> bytes:
    t = ''.join((text or '').split())
    if t.startswith(KEY_PREFIX):
        t = t[len(KEY_PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(t + '=' * (-len(t) % 4))
    except (binascii.Error, ValueError):
        raise BackupCryptoError('That is not a backup key (expected csbk1_…).') from None
    if len(raw) != 32:
        raise BackupCryptoError('That is not a backup key (wrong length).')
    return raw


def key_id(text_or_raw) -> bytes:
    raw = text_or_raw if isinstance(text_or_raw, bytes) else decode_key(text_or_raw)
    return hashlib.sha256(raw).digest()[:8]


def key_fingerprint(text_or_raw) -> str:
    """Shown next to the key and recorded per archive, e.g. ``3fa2-91c0-77d1-0b4e``."""
    h = key_id(text_or_raw).hex()
    return '-'.join(h[i:i + 4] for i in range(0, 16, 4))


def _derive(raw_key, salt, info=HKDF_INFO):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info).derive(raw_key)


def _nonce(prefix, counter, last):
    if counter > 0xFFFFFFFF:
        raise BackupCryptoError('archive too large for one stream')
    return prefix + struct.pack('>I', counter) + (b'\x01' if last else b'\x00')


# ---------------------------------------------------------------------------
# writer
# ---------------------------------------------------------------------------

class EncryptingWriter:
    """File-like: ``write()`` plaintext, ``close()`` to seal the last segment.

    Writes ciphertext to ``sink`` (any binary file object). The sink is not
    closed. ``sha256`` is the hash of the ciphertext written, available after
    close."""

    def __init__(self, sink, key_text=None, segment_size=SEGMENT_SIZE, *, raw_key=None, profile=OFFHOST):
        raw = raw_key if raw_key is not None else decode_key(key_text)
        if len(raw) != 32:
            raise BackupCryptoError('encryption key must be 32 bytes')
        self._sink = sink
        self._seg = int(segment_size)
        salt, prefix = os.urandom(32), os.urandom(7)
        self._header = _HEADER.pack(profile.magic, VERSION, profile.kid(raw), salt, prefix, self._seg)
        self._aead = AESGCM(_derive(raw, salt, profile.info))
        self._prefix = prefix
        self._counter = 0
        self._buf = bytearray()
        self._hash = hashlib.sha256()
        self._closed = False
        self.bytes_out = 0
        self._emit(self._header)

    def _emit(self, data):
        self._sink.write(data)
        self._hash.update(data)
        self.bytes_out += len(data)

    def _seal(self, chunk, last):
        ct = self._aead.encrypt(_nonce(self._prefix, self._counter, last), bytes(chunk), self._header)
        self._counter += 1
        self._emit(ct)

    def write(self, data):
        if self._closed:
            raise ValueError('write to closed EncryptingWriter')
        self._buf += data
        # Strictly more than a segment: the remainder at close() is the last.
        while len(self._buf) > self._seg:
            self._seal(self._buf[:self._seg], False)
            del self._buf[:self._seg]
        return len(data)

    def flush(self):
        pass

    def close(self):
        if self._closed:
            return
        self._seal(self._buf, True)
        self._buf = bytearray()
        self._closed = True

    @property
    def sha256(self):
        return self._hash.hexdigest()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if exc[0] is None:
            self.close()


# ---------------------------------------------------------------------------
# reader
# ---------------------------------------------------------------------------

def read_header(f, profile=OFFHOST):
    head = f.read(HEADER_SIZE)
    if len(head) != HEADER_SIZE:
        raise BackupCryptoError('Not a Clientst0r off-host backup (file too short).')
    magic, version, kid, salt, prefix, seg = _HEADER.unpack(head)
    if magic != profile.magic:
        raise BackupCryptoError('Not a Clientst0r off-host backup (bad header).')
    if version != VERSION:
        raise BackupCryptoError(f'Unsupported backup format version {version}.')
    if not 1024 <= seg <= (64 << 20):
        raise BackupCryptoError('Damaged header (segment size).')
    return head, kid, salt, prefix, seg


def archive_key_fingerprint(path) -> str:
    """Which key an archive needs, read from its header."""
    with open(path, 'rb') as f:
        _, kid, *_ = read_header(f)
    h = kid.hex()
    return '-'.join(h[i:i + 4] for i in range(0, 16, 4))


def _fp(kid):
    h = kid.hex()
    return '-'.join(h[i:i + 4] for i in range(0, 16, 4))


class DecryptingReader:
    """File-like reader of the plaintext of an encrypted stream.

    Each segment is authenticated before any of its bytes are returned, so
    everything ``read()`` hands out is authentic; ``b''`` (end of data) is
    returned only after the segment flagged as the last one authenticated, so
    a caller that reads to the end has also proven the stream was neither
    truncated nor extended. Reading stops with BackupCryptoError on a wrong
    key, a changed, reordered, missing or added segment or a changed header.

    ``raw_keys``: candidate 32-byte keys (``manage.py backup`` tries
    APP_MASTER_KEY then APP_MASTER_KEY_PREVIOUS); the header's key id picks
    one. Otherwise ``key_text`` is a printable backup key."""

    def __init__(self, src, key_text=None, *, raw_keys=None, profile=OFFHOST):
        candidates = list(raw_keys) if raw_keys is not None else [decode_key(key_text)]
        head, kid, salt, prefix, seg = read_header(src, profile)
        raw = next((k for k in candidates if profile.kid(k) == kid), None)
        if raw is None:
            given = ', '.join(_fp(profile.kid(k)) for k in candidates) or 'none'
            raise BackupCryptoError(
                f'This archive was encrypted with a different {profile.key_label} '
                f'(archive needs key {_fp(kid)}, given {given}).')
        self._src, self._head, self._prefix = src, head, prefix
        self._aead = AESGCM(_derive(raw, salt, profile.info))
        self._size = seg + TAG
        self._counter = 0
        self._buf = bytearray()
        self._done = False
        self.bytes_out = 0
        self._cur = src.read(self._size)
        if not self._cur:
            raise BackupCryptoError('Archive is truncated (no data after the header).')

    def _next_segment(self):
        nxt = self._src.read(self._size)
        last = not nxt
        cur = self._cur
        if len(cur) < TAG:
            raise BackupCryptoError('Archive is truncated.')
        try:
            pt = self._aead.decrypt(_nonce(self._prefix, self._counter, last), cur, self._head)
        except InvalidTag:
            if last:
                raise BackupCryptoError('Archive is damaged or truncated (final segment failed '
                                        'authentication).') from None
            raise BackupCryptoError(f'Archive is damaged (segment {self._counter} failed authentication).') from None
        self._counter += 1
        self._cur = nxt
        self._done = last
        self._buf += pt
        self.bytes_out += len(pt)

    def read(self, n=-1):
        if n is None or n < 0:
            while not self._done:
                self._next_segment()
            out, self._buf = bytes(self._buf), bytearray()
            return out
        while len(self._buf) < n and not self._done:
            self._next_segment()
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def readable(self):
        return True

    def drain(self):
        """Read and authenticate everything left (the end of the stream must be
        proven even when the consumer stopped early). Returns the byte count."""
        n = 0
        while True:
            chunk = self.read(1 << 20)
            if not chunk:
                return n
            n += len(chunk)


def decrypt_stream(src, sink, key_text=None, *, raw_keys=None, profile=OFFHOST):
    """Decrypt ``src`` (binary file object) into ``sink``. Raises
    BackupCryptoError on a wrong key, tampering, truncation or extension.
    Returns the number of plaintext bytes written."""
    r = DecryptingReader(src, key_text, raw_keys=raw_keys, profile=profile)
    total = 0
    while True:
        chunk = r.read(1 << 20)
        if not chunk:
            return total
        sink.write(chunk)
        total += len(chunk)


def encrypt_file(src_path, dst_path, key_text, segment_size=SEGMENT_SIZE):
    with open(src_path, 'rb') as s, open(dst_path, 'wb') as d:
        w = EncryptingWriter(d, key_text, segment_size)
        for chunk in iter(lambda: s.read(1 << 20), b''):
            w.write(chunk)
        w.close()
    return w.sha256


def decrypt_file(src_path, dst_path, key_text):
    fd = os.open(str(dst_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with open(src_path, 'rb') as s, os.fdopen(fd, 'wb') as d:
        return decrypt_stream(s, d, key_text)
