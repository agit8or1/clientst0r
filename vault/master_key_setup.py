"""
First-run creation of APP_MASTER_KEY (used by the demo-data import).

Rules (117.19):
  * A configured key is never replaced. If one is set (environment,
    APP_MASTER_KEY_FILE or settings) but does not decode to 32 bytes, the
    caller gets an error to show; overwriting it would make every secret
    already encrypted under it unreadable.
  * Validation uses the vault's own decoder (`decode_master_key`), so every
    key shape the vault accepts (standard or URL-safe base64, padded or not)
    is accepted here too.
  * No key material is ever logged, not even a prefix.
  * A new .env is created readable by the owner only (0600); an existing
    .env keeps its mode, and one that already holds a non-empty
    APP_MASTER_KEY line is left untouched.
"""
from __future__ import annotations

import base64
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger('vault')

_KEY_LINE = re.compile(r'^\s*APP_MASTER_KEY\s*=\s*(.*)$', re.MULTILINE)


class MasterKeySetupError(Exception):
    """The key could not be ensured; the message is safe to show."""


def configured_key() -> str:
    from django.conf import settings
    return (os.getenv('APP_MASTER_KEY', '') or getattr(settings, 'APP_MASTER_KEY', '') or '').strip()


def ensure_master_key(env_path) -> bool:
    """Make sure a usable APP_MASTER_KEY exists. Returns True when a new key
    was generated (the app must be restarted to load it everywhere)."""
    from django.conf import settings
    from .encryption import EncryptionError, decode_master_key

    current = configured_key()
    if current:
        try:
            decode_master_key(current)
        except EncryptionError:
            raise MasterKeySetupError(
                'APP_MASTER_KEY is set but is not a valid base64-encoded 32-byte key. It is never '
                'replaced automatically, because data already encrypted with it would become '
                'unreadable. Correct it in .env (or APP_MASTER_KEY_FILE) and restart.')
        return False

    env_path = Path(env_path)
    content = ''
    if env_path.exists():
        content = env_path.read_text()
        for value in _KEY_LINE.findall(content):
            if value.strip():
                raise MasterKeySetupError(
                    '.env already contains an APP_MASTER_KEY that the running app did not load. '
                    'Restart the application instead of generating a new key.')
        content = _KEY_LINE.sub('', content).rstrip()
        if content:
            content += '\n'

    new_key = base64.b64encode(os.urandom(32)).decode()
    content += ('\n# Auto-generated encryption key for passwords and sensitive data\n'
                '# WARNING: Never change this key after data is encrypted '
                '(use manage.py rotate_encryption_key).\n'
                f'APP_MASTER_KEY={new_key}\n')
    if env_path.exists():
        env_path.write_text(content)
    else:
        fd = os.open(str(env_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as fh:
            fh.write(content)
    os.environ['APP_MASTER_KEY'] = new_key
    settings.APP_MASTER_KEY = new_key
    logger.warning('Generated a new APP_MASTER_KEY and saved it to %s; restart the application.', env_path)
    return True
