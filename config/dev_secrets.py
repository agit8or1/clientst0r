"""Random fallback secrets for DEBUG runs without SECRET_KEY / API_KEY_SECRET.

The fallback used to be a hash of the hostname and the checkout path, so anyone who knew or guessed those
two could compute the signing key. It is now random, created once per checkout in an owner-only, git-ignored
file (so reloads and worker processes agree on it). When the file cannot be written or is not usable the
value lasts for this process only. Production never gets here: config/settings.py stops without the variables.
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

MIN_LENGTH = 32


def _read(path: Path) -> str:
    """The stored value; '' when the file is a link, belongs to someone else, is open to others or is too short."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as fh:
        info = os.fstat(fh.fileno())
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            return ''
        value = fh.read(1024).strip()
    return value if len(value) >= MIN_LENGTH else ''


def _create(path: Path) -> None:
    """Write a new value; keeps the existing file when another process was first."""
    tmp = path.with_name(f'{path.name}.{os.getpid()}.{secrets.token_hex(4)}')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w') as fh:
            fh.write(secrets.token_urlsafe(50))
        os.link(tmp, path)  # atomic, and never replaces an existing file
    except FileExistsError:
        pass
    finally:
        os.unlink(tmp)


def dev_secret(name: str, base_dir) -> str:
    path = Path(base_dir) / f'.dev-secret-{name.lower()}'
    value = ''
    try:
        if not os.path.lexists(path):
            _create(path)
        value = _read(path)
    except (OSError, UnicodeDecodeError):
        pass
    if not value:
        print(f'WARNING: {name} is not set and {path} is not usable; using a random value for this process only.',
              file=sys.stderr)
        value = secrets.token_urlsafe(50)
    return value
