"""
Vault / AI and integration boundary (151.15, WP-16; spec Phase 11).

Vault secrets never reach an AI prompt, a diagnostic payload or a queued job
payload. The primary control is structural: every AI prompt builder uses an
explicit field allowlist (ticket subject and public conversation, asset
inventory fields, RMM status, documents the user chose, customer facts) and
none of them reads a vault entry. This module enforces that boundary at run
time, without ever decrypting or matching stored vault values:

* ``no_vault_decrypt(where)`` / ``@vault_free(where)``: while active, any
  attempt to decrypt a vault record (``Password`` password, secure notes,
  license key, TOTP seed, personal vault content; v3 envelope or legacy
  formats) raises ``VaultBoundaryViolation``. Prompt builders, the AI text
  scrub and the provider calls run inside it, so a future change that pulls
  vault data into an AI request fails closed instead of leaking. Integration
  credentials (a different key context) are not affected: the gateway and
  peers still authenticate.

* ``check_outbound(*parts, where=...)``: walks an outbound payload (strings,
  dicts, lists) and refuses it when it carries a vault model instance, a vault
  storage field (``encrypted_password``, ``otp_secret``, ``license_key``, ...)
  or vault ciphertext (v3 ``cs0r3$``, field ``enc2$`` envelopes, Fernet
  tokens). The decision depends only on the payload itself, never on stored
  values, so it is not an oracle for guessing secrets.

* Integration and service credentials (151.15, least privilege): the sealed
  credential columns of integrations, connected applications, device
  management, backup monitoring and license sync (``SealedTextField`` in
  ``INTEGRATION_CREDENTIAL_APPS``) cannot be opened inside a boundary scope
  either. No AI prompt builder or provider call needs them: AI providers
  authenticate with the AI gateway's own sealed key (psa_ai.gateway_keys),
  which is a separate key and is not affected. Transparently decrypted
  settings columns (``EncryptedTextField`` on settings rows, e.g. SMTP) are
  not covered: they are decrypted when such a row is loaded at all, so
  refusing them would break unrelated reads; they never enter a prompt
  because the builders are allowlists and check_outbound refuses ciphertext.

* Legacy vault ciphertext without a prefix (151.15): AES-GCM v2 password,
  TOTP and Personal-vault values are plain base64 of ``0x02 || nonce(12) ||
  ciphertext+tag(16+)``. check_outbound recognises that structure (version
  byte 2, at least 29 bytes, canonical base64) as well, not only the field
  name. A random base64 blob of that length starts with byte 2 one time in
  256; such a payload is refused (a false refusal, never a leak).

Free-text secrets a user typed into a ticket or document are a separate,
secondary net: ``psa_ai.services.secret_scrub`` pattern redaction and the
documentation AI credential refusal. Neither looks at the vault.

Violations are logged with the boundary name and a reason code only, never
with the payload.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import logging
import re

from django.core.exceptions import PermissionDenied

logger = logging.getLogger('vault.ai_boundary')

REFUSAL = ('This request was stopped at the vault boundary: it would have included vault data. '
           'Vault entries are never sent to AI providers, diagnostics or integration peers.')

# Storage-only column names of vault records. Never a legitimate key in an AI
# prompt, an evidence document, a diagnostic payload or a queued job.
VAULT_STORAGE_KEYS = frozenset({
    'encrypted_password', 'encrypted_notes', 'encrypted_content', 'otp_secret', 'license_key',
    'totp_seed', 'secure_notes', 'personal_content', 'wrapped_dek',
})

# Fields of vault entries that never enter AI context (documentation; the
# acceptance tests use the same list). Titles are left out too: customer
# intelligence and evidence say only whether entries exist.
VAULT_SENSITIVE_FIELDS = {
    'vault.password': ('title', 'username', 'url', 'notes', 'encrypted_notes', 'encrypted_password',
                       'otp_secret', 'license_key', 'custom_fields', 'email_server', 'domain',
                       'database_host', 'database_name', 'ssh_host'),
    'vault.personalvault': ('title', 'encrypted_content'),
}

_CIPHERTEXT = re.compile(r'cs0r3\$|enc2\$[A-Za-z0-9+/=]{8,}|\bgAAAAA[A-Za-z0-9_-]{40,}')
# Legacy AES-GCM v2 vault values (vault.encryption_v2): base64 whose first byte
# is the version 2 -> the text starts with "A" and one of g..v.
_V2_CANDIDATE = re.compile(r'(?<![A-Za-z0-9+/])A[g-v][A-Za-z0-9+/]{36,}={0,2}(?![A-Za-z0-9+/=])')
_V2_MIN_BYTES = 1 + 12 + 16

# Apps whose sealed columns hold integration / service credentials.
INTEGRATION_CREDENTIAL_APPS = frozenset({'integrations', 'connect', 'mdm', 'backup_monitoring', 'licensing', 'telephony'})
_MAX_DEPTH = 40

_SCOPE: contextvars.ContextVar[str] = contextvars.ContextVar('vault_ai_boundary', default='')


class VaultBoundaryViolation(PermissionDenied):
    """Vault data was about to cross the AI / integration boundary. A
    PermissionDenied, so an unhandled one becomes a 403, never a leak."""

    def __init__(self, reason, where=''):
        super().__init__(REFUSAL)
        self.message, self.reason, self.where = REFUSAL, reason, where


def active_scope() -> str:
    return _SCOPE.get()


@contextlib.contextmanager
def no_vault_decrypt(where: str):
    """Vault record decryption raises while this is active (nestable)."""
    token = _SCOPE.set(_SCOPE.get() or where or 'ai')
    try:
        yield
    finally:
        _SCOPE.reset(token)


def vault_free(where: str):
    """Decorator: run the function inside ``no_vault_decrypt(where)``."""
    def deco(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            with no_vault_decrypt(where):
                return fn(*args, **kwargs)
        return inner
    return deco


def assert_decrypt_allowed(purpose: str = '') -> None:
    """Called by the vault decrypt paths. Raises inside a boundary scope."""
    where = _SCOPE.get()
    if where:
        logger.warning('Vault decryption refused inside the AI boundary (%s, %s)', where, purpose or 'field')
        raise VaultBoundaryViolation('decrypt_in_boundary', where)


def assert_integration_decrypt_allowed(purpose: str = '') -> None:
    """Called when a sealed integration / service credential is opened
    (vault.secret_fields.SealedTextField). Raises inside a boundary scope."""
    where = _SCOPE.get()
    if where:
        logger.warning('Integration credential decryption refused inside the AI boundary (%s, %s)',
                       where, purpose or 'field')
        raise VaultBoundaryViolation('integration_credential_in_boundary', where)


def looks_like_v2_ciphertext(text: str) -> bool:
    """True when `text` holds a legacy v2 vault value (structure only: version
    byte 2, length, canonical base64). Never decrypts, never reads the vault."""
    import base64
    import binascii
    for m in _V2_CANDIDATE.finditer(text):
        token = m.group(0)
        if len(token) % 4:
            continue
        try:
            raw = base64.b64decode(token, validate=True)
        except (binascii.Error, ValueError):
            continue
        if len(raw) >= _V2_MIN_BYTES and raw[0] == 2:
            return True
    return False


def _violation(reason, where):
    logger.warning('Outbound payload refused at the vault boundary (%s, %s)', where or 'outbound', reason)
    return VaultBoundaryViolation(reason, where)


def _walk(value, where, depth):
    if depth > _MAX_DEPTH:
        raise _violation('too_deep', where)
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, str):
        if _CIPHERTEXT.search(value) or looks_like_v2_ciphertext(value):
            raise _violation('vault_ciphertext', where)
        return
    if isinstance(value, (bytes, bytearray, memoryview)):
        _walk(bytes(value).decode('utf-8', 'replace'), where, depth + 1)
        return
    meta = getattr(value, '_meta', None)
    if meta is not None and getattr(meta, 'app_label', '') == 'vault':
        raise _violation('vault_object', where)
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and k.lower() in VAULT_STORAGE_KEYS:
                raise _violation('vault_field', where)
            _walk(k, where, depth + 1)
            _walk(v, where, depth + 1)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for v in value:
            _walk(v, where, depth + 1)
        return
    if meta is not None:
        return  # another model instance: its str() is what a prompt would carry
    _walk(str(value), where, depth + 1)


def check_outbound(*parts, where: str = '') -> None:
    """Raise ``VaultBoundaryViolation`` when any part carries vault data.
    Depends on the payload only; touches no vault row."""
    for part in parts:
        _walk(part, where, 0)


def is_outbound_clean(*parts) -> bool:
    try:
        check_outbound(*parts, where='probe')
    except VaultBoundaryViolation:
        return False
    return True
