"""Backup integrity manifest (audit 2026-12-15 §9, roadmap 151.18).

``manage.py backup`` writes ``manifest.json`` into every archive: the SHA-256 and
size of every file in it (database dump, media, metadata) and an HMAC-SHA256
over that list under a key derived with HKDF-SHA256 from APP_MASTER_KEY
(``vault.encryption_v2.derive_key``, context below). ``manage.py restore`` and
the vault backup restore test (``vault.restore_check``) check it before anything
is restored, so a changed, added or removed file is refused.

What it protects against: anyone who can change the archive but does not hold
APP_MASTER_KEY (a backup share, an off-host target, a copy in transit). An
encrypted archive (``.enc``, the default) is additionally authenticated as a
whole by Fernet (AES-128-CBC + HMAC-SHA256). Someone who holds APP_MASTER_KEY can
forge both, but they can already read every backup.

Older archives without a manifest: an encrypted one is still authenticated by
Fernet; an unencrypted one cannot be verified and is refused unless the operator
says so explicitly (``restore --allow-unverified``).

Only standard primitives from ``cryptography`` / ``hashlib`` / ``hmac``; no key
material or file content is logged or put in a message.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path

MANIFEST_NAME = 'manifest.json'
FORMAT = 'cs0r-backup-manifest-1'
KEY_CONTEXT = b'cs0r-backup-manifest-v1'


class BackupIntegrityError(Exception):
    """The archive does not match its manifest, or the manifest is not authentic."""


class ManifestMissing(BackupIntegrityError):
    """An archive written before manifests existed."""


def _mac_keys():
    """Manifest keys for the current APP_MASTER_KEY first, then APP_MASTER_KEY_PREVIOUS."""
    from vault.encryption import get_decryption_keys
    from vault.encryption_v2 import derive_key
    return [derive_key(KEY_CONTEXT, k) for k in get_decryption_keys()]


def _file_digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _walk(root: Path):
    """Relative POSIX paths of every regular file under ``root`` except the manifest."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            p = Path(dirpath) / name
            rel = p.relative_to(root).as_posix()
            if rel == MANIFEST_NAME:
                continue
            if p.is_symlink() or not p.is_file():
                raise BackupIntegrityError(f'{rel} is not a regular file')
            out.append(rel)
    return out


def _canonical(files: dict) -> bytes:
    return json.dumps({'format': FORMAT, 'files': files}, sort_keys=True, separators=(',', ':')).encode()


def build(root) -> dict:
    root = Path(root)
    files = {rel: {'sha256': _file_digest(root / rel), 'size': (root / rel).stat().st_size} for rel in _walk(root)}
    key = _mac_keys()[0]
    return {'format': FORMAT, 'algorithm': 'HMAC-SHA256', 'files': files,
            'mac': hmac.new(key, _canonical(files), hashlib.sha256).hexdigest()}


def write(root) -> dict:
    """Write ``manifest.json`` into the backup directory ``root``; returns it."""
    manifest = build(root)
    path = Path(root) / MANIFEST_NAME
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, indent=1, sort_keys=True)
    return manifest


def verify(root) -> dict:
    """Check ``root`` (an extracted ``backup/`` directory) against its manifest.
    Returns {'files': n, 'bytes': total}. Raises ManifestMissing or
    BackupIntegrityError (the message names a file, never content)."""
    root = Path(root)
    path = root / MANIFEST_NAME
    if not path.is_file():
        raise ManifestMissing('the archive has no integrity manifest (written before manifests existed)')
    try:
        with open(path, encoding='utf-8') as fh:
            manifest = json.load(fh)
    except (OSError, ValueError):
        raise BackupIntegrityError('the integrity manifest cannot be read') from None
    if not isinstance(manifest, dict) or manifest.get('format') != FORMAT \
            or not isinstance(manifest.get('files'), dict) or not isinstance(manifest.get('mac'), str):
        raise BackupIntegrityError('the integrity manifest is malformed')
    files = manifest['files']
    expected = _canonical(files)
    if not any(hmac.compare_digest(hmac.new(k, expected, hashlib.sha256).hexdigest(), manifest['mac'])
               for k in _mac_keys()):
        raise BackupIntegrityError('the integrity manifest is not authentic (changed, or made with another '
                                   'APP_MASTER_KEY)')
    present = set(_walk(root))
    listed = set(files)
    if present - listed:
        raise BackupIntegrityError(f'file not in the manifest: {sorted(present - listed)[0]}')
    if listed - present:
        raise BackupIntegrityError(f'file missing from the archive: {sorted(listed - present)[0]}')
    total = 0
    for rel in sorted(listed):
        entry = files[rel]
        if not isinstance(entry, dict):
            raise BackupIntegrityError('the integrity manifest is malformed')
        p = root / rel
        size = p.stat().st_size
        if size != entry.get('size') or not hmac.compare_digest(_file_digest(p), str(entry.get('sha256', ''))):
            raise BackupIntegrityError(f'{rel} does not match the manifest (changed after the backup)')
        total += size
    return {'files': len(listed), 'bytes': total}
