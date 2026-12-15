"""Ciphertext format v3: seal and open one field value (roadmap 151.6, ARCHITECTURE.md §2.4–2.5).

Column value::

    cs0r3$ + base64url-without-padding( 0x03 | dek_version u32 BE | nonce 12 | AES-256-GCM ciphertext+tag )

    field key = HKDF-SHA256(DEK, salt=None, info="cs0r-field-v1|" + purpose)
    AAD       = "cs0r3|" + scope + "|" + record_uuid + "|" + purpose + "|" + dek_version
    scope     = organization id, or "u" + user id for the Personal vault

The AAD binds the format, the customer, the immutable record id, the field purpose
and the key version, so a value copied to another record, customer or field fails
authentication. The prefix cannot occur in legacy values (standard base64, ``enc2$``,
Fernet ``gAAAAA``, ``otpauth://``), so format detection is by prefix only.

Downgrade protection: a record with ``crypto_version >= 3`` accepts only v3 values;
anything else raises ``EncryptionDowngradeError`` and leaves an audit row (record
uuid, model and purpose; never a value) that ``system_warnings()`` reports.
"""
from __future__ import annotations

import base64
import logging
import os
import re
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from vault.crypto import (CRYPTO_VERSION_ENVELOPE, V3_PREFIX, EncryptionDowngradeError, EnvelopeIntegrityError,
                          is_v3)
from vault.crypto import keys

logger = logging.getLogger('vault')

FORMAT_BYTE = 0x03
FIELD_INFO_PREFIX = b'cs0r-field-v1|'
NONCE_BYTES = 12
TAG_BYTES = 16
HEADER_BYTES = 1 + 4 + NONCE_BYTES
AUDIT_OBJECT_TYPE = 'vault_envelope'

PURPOSE_RE = re.compile(
    r'^(password|license_key|secure_notes|totp_seed|notes|username|history|personal_content'
    r'|conn_[a-z0-9_]{1,40}|custom:[^|\x00-\x1f]{1,100})$')
_B64URL_RE = re.compile(r'^[A-Za-z0-9_-]+$')


def _check_purpose(purpose):
    if not isinstance(purpose, str) or not PURPOSE_RE.match(purpose):
        raise EnvelopeIntegrityError('unknown field purpose')


def _field_key(dek: bytes, purpose: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=FIELD_INFO_PREFIX + purpose.encode()).derive(dek)


def build_aad(label: str, record_uuid, purpose: str, dek_version: int) -> bytes:
    return f'cs0r3|{label}|{record_uuid}|{purpose}|{dek_version}'.encode()


def encode(dek_version: int, nonce: bytes, ciphertext: bytes) -> str:
    blob = bytes([FORMAT_BYTE]) + struct.pack('>I', dek_version) + nonce + ciphertext
    return V3_PREFIX + base64.urlsafe_b64encode(blob).rstrip(b'=').decode('ascii')


def decode(value: str):
    """(dek_version, nonce, ciphertext+tag) from a v3 column value."""
    if not is_v3(value):
        raise EnvelopeIntegrityError('not an envelope v3 value')
    body = value[len(V3_PREFIX):]
    if not _B64URL_RE.match(body):
        raise EnvelopeIntegrityError('malformed envelope v3 value')
    try:
        blob = base64.urlsafe_b64decode(body + '=' * (-len(body) % 4))
    except Exception:
        raise EnvelopeIntegrityError('malformed envelope v3 value') from None
    if len(blob) < HEADER_BYTES + TAG_BYTES or blob[0] != FORMAT_BYTE:
        raise EnvelopeIntegrityError('malformed envelope v3 value')
    (dek_version,) = struct.unpack('>I', blob[1:5])
    if dek_version < 1:
        raise EnvelopeIntegrityError('malformed envelope v3 value')
    return dek_version, blob[5:HEADER_BYTES], blob[HEADER_BYTES:]


def seal_value(dek: bytes, dek_version: int, label: str, record_uuid, purpose: str, plaintext: str) -> str:
    _check_purpose(purpose)
    nonce = os.urandom(NONCE_BYTES)
    ct = AESGCM(_field_key(dek, purpose)).encrypt(nonce, plaintext.encode('utf-8'),
                                                 build_aad(label, record_uuid, purpose, dek_version))
    return encode(dek_version, nonce, ct)


def open_value(dek: bytes, dek_version: int, nonce: bytes, ciphertext: bytes, label: str, record_uuid,
               purpose: str) -> str:
    _check_purpose(purpose)
    try:
        pt = AESGCM(_field_key(dek, purpose)).decrypt(nonce, ciphertext,
                                                      build_aad(label, record_uuid, purpose, dek_version))
    except InvalidTag:
        raise EnvelopeIntegrityError('envelope v3 value failed authentication (wrong record, customer, field '
                                     'or tampered)') from None
    try:
        return pt.decode('utf-8')
    except UnicodeDecodeError:
        raise EnvelopeIntegrityError('envelope v3 value is not text') from None


# ---------------------------------------------------------------------------
# record-level API used by the models
# ---------------------------------------------------------------------------

def record_is_v3(record) -> bool:
    return (getattr(record, 'crypto_version', None) or 0) >= CRYPTO_VERSION_ENVELOPE


def record_uses_v3(record) -> bool:
    """Whether a write to ``record`` is sealed with v3. A v3 record always is.
    A new, unsaved record becomes v3 at its first secret write when
    ``VaultCryptoState.envelope_writes`` is on. Existing legacy records stay
    legacy until the migration engine (151.10) converts them as a whole."""
    if record_is_v3(record):
        return True
    if record._state.adding and not record.__dict__.get('_envelope_decided'):
        record.__dict__['_envelope_decided'] = True
        if keys.envelope_writes_enabled():
            record.crypto_version = CRYPTO_VERSION_ENVELOPE
            return True
    return False


def seal_field(record, purpose: str, plaintext, *, legacy):
    """Seal ``plaintext`` for ``record``'s ``purpose`` field: v3 when the record
    uses it, otherwise ``legacy(plaintext)`` exactly as before. Empty stays empty."""
    if plaintext is None:
        raise ValueError('Cannot encrypt None value - plaintext must be a string')
    if not record_uses_v3(record):
        return legacy(plaintext)
    if plaintext == '':
        return ''
    _check_purpose(purpose)
    label = keys.scope_label(keys.scope_of(record))
    dek_version, dek = keys.data_key_for_write(record)
    return seal_value(dek, dek_version, label, record.record_uuid, purpose, plaintext)


def open_field(record, purpose: str, value, *, legacy):
    """Open a stored value. v3 values open by prefix on any record; on a v3
    record a legacy value raises EncryptionDowngradeError; on a legacy record
    ``legacy(value)`` runs unchanged."""
    # Never inside an AI / diagnostic boundary (151.15, vault.ai_boundary).
    from vault.ai_boundary import assert_decrypt_allowed
    assert_decrypt_allowed(purpose)
    if value is None:
        raise ValueError('Cannot decrypt None value - encrypted must be a string')
    if value == '':
        return ''
    if is_v3(value):
        dek_version, nonce, ct = decode(value)
        label = keys.scope_label(keys.scope_of(record))
        dek = keys.data_key_for_read(record, dek_version)
        return open_value(dek, dek_version, nonce, ct, label, record.record_uuid, purpose)
    if record_is_v3(record):
        report_downgrade(record, purpose)
        raise EncryptionDowngradeError(
            'Refused: a legacy-format value in a record that uses envelope encryption v3')
    if keys.legacy_reads_refused():
        # 151.18 finalize: every entry was converted and verified; a legacy
        # value now is a restored old row or a substituted ciphertext.
        report_downgrade(record, purpose)
        raise EncryptionDowngradeError(
            'Refused: legacy-format vault values are switched off (the vault migration was finalized)')
    return legacy(value)


def report_downgrade(record, purpose):
    """Durable record of a refused legacy value in a v3 record. Identifiers only."""
    meta = record._meta
    extra = {'event': 'downgrade_refused', 'model': f'{meta.app_label}.{meta.model_name}',
             'record_uuid': str(getattr(record, 'record_uuid', '')), 'purpose': purpose}
    logger.warning('Envelope v3 downgrade refused: %s %s field %s', extra['model'], extra['record_uuid'], purpose)
    try:
        from audit.models import AuditLog
        AuditLog.log(user=None, action='read', organization=getattr(record, 'organization', None)
                     if getattr(record, 'organization_id', None) else None,
                     object_type=AUDIT_OBJECT_TYPE, object_id=record.pk,
                     description='Refused a legacy-format value in an envelope-encrypted vault record '
                                 '(possible ciphertext substitution)',
                     extra_data=extra, success=False)
    except Exception as e:   # the refusal itself still stands
        logger.error('Could not audit an envelope downgrade refusal (%s)', type(e).__name__)


def system_warnings():
    """Critical warning while refused downgrades from the last 30 days exist."""
    from datetime import timedelta
    from django.utils import timezone
    from audit.models import AuditLog
    since = timezone.now() - timedelta(days=30)
    qs = AuditLog.objects.filter(object_type=AUDIT_OBJECT_TYPE, success=False, timestamp__gte=since)
    n = qs.count()
    if not n:
        return []
    last = qs.order_by('-timestamp').values_list('timestamp', flat=True).first()
    return [{
        'id': f'vault_envelope_downgrade:{last:%Y%m%d%H%M%S}', 'severity': 'critical',
        'category': 'vault_keystore',
        'title': 'Vault values in an older encryption format were refused',
        'detail': (f'{n} read(s) in the last 30 days found a legacy-format value in an envelope-encrypted vault '
                   f'record and refused it. This can mean someone changed the database directly. Review the audit '
                   f'log (object type {AUDIT_OBJECT_TYPE}) and restore the affected entries from a backup.'),
        'action_url': '', 'action_label': '', 'source_date': last,
    }]
