"""Integration and service credentials under a root-derived key (roadmap 151.21, WP-05c,
docs/vault_security/ARCHITECTURE.md §11 and §14).

The ``secret_fields`` columns (RMM/PSA credential blobs, SMTP/LDAP/OIDC secrets, webhook
secrets, Connect keys ...) are sealed with ``enc2$`` under a key derived from
``APP_MASTER_KEY``. This module adds an optional second format whose key comes from the
vault root key file instead (never stored in the database, never in backups):

    enc3$<root kid>$<base64( 0x03 || nonce(12) || AES-256-GCM ciphertext+tag )>

    field key = HKDF-SHA256(root key[kid], salt=None, info="cs0r-field-secrets-v3")
    AAD       = "cs0r-enc3|<root kid>|" + the column's existing AAD
                ("<app>.<Model>.<field>", plus "#<pk>" for bind_row columns)

Only primitives from ``cryptography`` are used. The root kid is in the value, so a root
key rotation keeps old values readable (``decrypt_only`` keys stay in the file) and the
151.18 tooling re-seals them under the active key with a ``fields_to_v3`` job.

Writes use ``enc3$`` only while ``VaultCryptoState.field_writes`` is on. It is off by
default and switched on only by the migration tooling (``vault.migration_tools``) after
its preflight and dry run; turning it off is refused while any ``enc3$`` value exists,
except by the tooling's explicit, audited rollback. Reading needs no switch: an
``enc3$`` value opens whenever its root key is present and fails closed (an error, never
a fallback to another key) when it is not.

Nothing here logs or puts into an exception message any key material or plaintext.
"""
from __future__ import annotations

import base64
import binascii
import os
import re
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from vault.secret_fields import SecretFieldError

PREFIX = 'enc3$'
VERSION = 3
HKDF_INFO = b'cs0r-field-secrets-v3'
_KID_RE = re.compile(r'^r[0-9]{1,6}$')

# Columns that never take the enc3$ format: the vault license key keeps its enc2$ column
# layer around an envelope-v3 value (ARCHITECTURE §2.5 note 2), and the migration engine
# relies on that.
EXCLUDED_AADS = frozenset({'vault.Password.license_key'})


class FieldKeyUnavailable(SecretFieldError):
    """The root key an enc3$ value needs is not available (fail closed)."""


class FieldWritesRefused(SecretFieldError):
    """Switching enc3$ writes on or off was refused (preconditions unmet)."""


def is_v3(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def kid_of(value):
    """The root kid an enc3$ value was sealed under, or None for anything else."""
    if not is_v3(value):
        return None
    kid, sep, _rest = value[len(PREFIX):].partition('$')
    return kid if sep and _KID_RE.match(kid) else None


def _aad(kid: str, aad) -> bytes:
    if isinstance(aad, bytes):
        aad = aad.decode('utf-8')
    return f'cs0r-enc3|{kid}|{aad or ""}'.encode('utf-8')


def _field_key(root: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=HKDF_INFO).derive(root)


def _root(kid):
    from vault import keystore
    try:
        return keystore.get_root_key(kid)
    except keystore.KeystoreError as e:
        raise FieldKeyUnavailable(str(e)) from None


def _active_root():
    """(kid, key) of the active root key, checked against the database fingerprint."""
    from vault.crypto import EnvelopeError, keys
    try:
        return keys._active_root()
    except EnvelopeError as e:
        raise FieldKeyUnavailable(str(e)) from None


def active_kid():
    return _active_root()[0]


def seal(plaintext: str, aad, *, kid=None) -> str:
    """Encrypt under the active root key (or ``kid``)."""
    if plaintext is None:
        raise ValueError('Cannot seal None')
    if not isinstance(plaintext, str):
        plaintext = str(plaintext)
    if kid is None:
        kid, root = _active_root()
    else:
        root = _root(kid)
    nonce = os.urandom(12)
    ct = AESGCM(_field_key(root)).encrypt(nonce, plaintext.encode('utf-8'), _aad(kid, aad))
    return f'{PREFIX}{kid}$' + base64.b64encode(struct.pack('B', VERSION) + nonce + ct).decode('ascii')


def unseal(value: str, aad) -> str:
    kid = kid_of(value)
    if kid is None:
        raise SecretFieldError('Malformed enc3 envelope')
    body = value[len(PREFIX) + len(kid) + 1:]
    try:
        blob = base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError) as e:
        raise SecretFieldError(f'Malformed envelope: {type(e).__name__}') from None
    if len(blob) < 1 + 12 + 16 or blob[0] != VERSION:
        raise SecretFieldError('Malformed enc3 envelope')
    root = _root(kid)
    try:
        pt = AESGCM(_field_key(root)).decrypt(blob[1:13], blob[13:], _aad(kid, aad))
    except InvalidTag:
        raise SecretFieldError('enc3 value failed authentication (wrong column, row or tampered)') from None
    try:
        return pt.decode('utf-8')
    except UnicodeDecodeError:
        raise SecretFieldError('enc3 value is not text') from None


# ---------------------------------------------------------------------------
# the write switch (VaultCryptoState.field_writes, off by default)
# ---------------------------------------------------------------------------

def writes_enabled() -> bool:
    """One cheap query. A database without the column/table yet (a fresh install
    in the middle of ``migrate``) cannot have the switch on; any other database
    error propagates (fail closed: the write is refused rather than guessed)."""
    from django.db import OperationalError, ProgrammingError, connection, transaction
    from vault.models_keystore import VaultCryptoState

    def _q():
        return bool(VaultCryptoState.objects.filter(pk=1).values_list('field_writes', flat=True).first())

    try:
        if connection.in_atomic_block:
            with transaction.atomic():   # savepoint: a missing table must not poison the caller's transaction
                return _q()
        return _q()
    except (OperationalError, ProgrammingError) as e:
        msg = str(e).lower()
        if 'no such table' in msg or 'no such column' in msg or "doesn't exist" in msg \
                or 'unknown column' in msg or 'does not exist' in msg:
            return False
        raise


def use_for(aad) -> bool:
    """Whether a write to the column with this AAD is sealed with enc3$ now."""
    base = str(aad or '').split('#', 1)[0]
    return base not in EXCLUDED_AADS and writes_enabled()


def iter_fields():
    """(model, field) for every column that can hold enc3$ values."""
    from vault.secret_fields import iter_envelope_fields
    for model, field in iter_envelope_fields():
        if field.aad not in EXCLUDED_AADS:
            yield model, field


def field_label(model, field) -> str:
    return f'{model._meta.app_label}.{model.__name__}.{field.name}'


def resolve_field(label):
    """(model, field) for 'app.Model.field', or None."""
    for model, field in iter_fields():
        if field_label(model, field) == label:
            return model, field
    return None


def _count(model, field, where_sql, params):
    from django.db import connection
    qn = connection.ops.quote_name
    with connection.cursor() as cur:
        cur.execute(f'SELECT COUNT(*) FROM {qn(model._meta.db_table)} WHERE {where_sql}', params)
        return cur.fetchone()[0]


def format_counts():
    """{'app.Model.field': {'enc2': n, 'enc3': n, 'enc3_old_kid': n, 'other': n}}
    for every column with data. Counts only, never values."""
    from django.db import connection
    qn = connection.ops.quote_name
    try:
        active = active_kid()
    except SecretFieldError:
        active = None
    out = {}
    for model, field in iter_fields():
        col = qn(field.column)
        with connection.cursor() as cur:
            cur.execute(f'SELECT {col} FROM {qn(model._meta.db_table)} WHERE {col} IS NOT NULL AND {col} <> %s',
                        [''])
            counts = {'enc2': 0, 'enc3': 0, 'enc3_old_kid': 0, 'other': 0}
            for (v,) in cur.fetchall():
                if isinstance(v, (bytes, bytearray)):
                    v = v.decode('utf-8', 'replace')
                if not isinstance(v, str):
                    counts['other'] += 1
                elif v.startswith(PREFIX):
                    counts['enc3' if kid_of(v) == active else 'enc3_old_kid'] += 1
                elif v.startswith('enc2$'):
                    counts['enc2'] += 1
                else:
                    counts['other'] += 1
        if any(counts.values()):
            out[field_label(model, field)] = counts
    return out


def v3_value_count(kid=None) -> int:
    """Number of enc3$ values (under ``kid`` when given) across every column."""
    from django.db import connection
    qn = connection.ops.quote_name
    n = 0
    for model, field in iter_fields():
        col = qn(field.column)
        pattern = f'{PREFIX}{kid}$%' if kid else f'{PREFIX}%'
        n += _count(model, field, f'{col} LIKE %s', [pattern])
    return n


def _audit(event, description, extra, *, user=None, request=None, success=True):
    from audit.vault_fields import require_security_audit
    require_security_audit(event, user=user, request=request, description=description[:500],
                           object_type='vault_crypto_state', extra=dict(extra, event=event), success=success)


def enable_writes(*, actor='', user=None, request=None):
    """Switch new integration-secret writes to enc3$. Refused unless the root key
    file is ready and recorded and a verified recovery kit covers the current
    root keys. The migration tooling calls this after its own preflight."""
    from vault import keystore
    from vault.models_keystore import VaultCryptoState
    st = keystore.status()
    problems = list(st['problems'])
    if st['mode'] != 'ready':
        problems.append(f'root key file is not ready (mode {st["mode"]})')
    if st.get('unrecorded_kids'):
        problems.append('root keys not recorded in the database (vault_keys status --record)')
    if not st.get('kit_current'):
        problems.append('no verified recovery kit covers the current root keys')
    if problems:
        _audit('vault_field_writes_refused', 'Integration secrets on the root-derived key: switch-on refused',
               {'problems': problems, 'actor': actor[:150]}, user=user, request=request, success=False)
        raise FieldWritesRefused('root-derived integration secret writes not enabled: ' + '; '.join(problems))
    state = VaultCryptoState.load()
    if not state.field_writes:
        state.field_writes = True
        state.save(update_fields=['field_writes', 'updated_at'])
    _audit('vault_field_writes_on', 'Integration secrets on the root-derived key: writes switched on',
           {'active_kid': st['active_kid'], 'actor': actor[:150]}, user=user, request=request)
    return state


def disable_writes(*, actor='', user=None, request=None, rollback=False):
    """Refused while any enc3$ value exists (never silently downgrade), unless
    ``rollback``: the migration tooling's explicit, audited rollback, after which
    later saves of those columns write enc2$ again."""
    from vault.models_keystore import VaultCryptoState
    n = v3_value_count()
    if n and not rollback:
        _audit('vault_field_writes_off_refused', 'Integration secrets on the root-derived key: switch-off refused',
               {'enc3_values': n, 'actor': actor[:150]}, user=user, request=request, success=False)
        raise FieldWritesRefused(f'{n} integration secret value(s) use the root-derived key; writes cannot go back '
                                 f'to APP_MASTER_KEY except through vault_migrate rollback')
    state = VaultCryptoState.load()
    if state.field_writes:
        state.field_writes = False
        state.save(update_fields=['field_writes', 'updated_at'])
    _audit('vault_field_writes_off', 'Integration secrets on the root-derived key: writes switched off',
           {'actor': actor[:150], 'rollback': bool(rollback), 'enc3_values': n}, user=user, request=request)
    return state
