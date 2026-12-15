"""Customer KEK and record DEK lifecycle for envelope encryption v3 (roadmap 151.6).

- A customer KEK (32 random bytes) is created on the first v3 write for that
  customer, wrapped with AES-256-GCM under the newest active root key, AAD
  ``cs0r3-kek|<scope>|<version>|<root kid>``.
- A record DEK (32 random bytes) is created on the record's first v3 write,
  wrapped under the customer's active KEK, AAD
  ``cs0r3-dek|<scope>|<record uuid>|<dek version>|<kek version>``. The scope in
  the unwrap AAD is the record's *current* customer, so a record moved to another
  customer without re-encryption fails closed.
- Unwrapped KEKs are cached per process for ``KEK_CACHE_SECONDS``; unwrapped DEKs
  live only on the model instance that used them.

``scope`` is ``('org', organization_id)`` or ``('user', user_id)`` (Personal vault).
Nothing here logs, audits or puts into an exception message any key material.
"""
from __future__ import annotations

import base64
import os
import threading
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.db import IntegrityError, transaction

from vault import keystore
from vault.crypto import (CRYPTO_VERSION_ENVELOPE, EnvelopeIntegrityError, EnvelopeKeyMissing,
                          EnvelopeWritesRefused)

KEY_BYTES = 32
NONCE_BYTES = 12
KEK_CACHE_SECONDS = 60
_INSTANCE_CACHE_ATTR = '_envelope_dek_cache'

_LOCK = threading.Lock()
_KEK_CACHE = {}   # (row pk, root kid, wrapped value) -> (expires monotonic, key bytes)


# ---------------------------------------------------------------------------
# scope
# ---------------------------------------------------------------------------

def scope_of(record):
    """('org', id) or ('user', id) for a record that implements envelope_scope()."""
    kind, ident = record.envelope_scope()
    if kind not in ('org', 'user') or ident is None:
        raise EnvelopeIntegrityError('the record has no customer or owner to bind its keys to')
    return kind, int(ident)


def scope_label(scope) -> str:
    kind, ident = scope
    return str(ident) if kind == 'org' else f'u{ident}'


def _scope_filter(scope):
    kind, ident = scope
    return {'organization_id': ident, 'owner_user__isnull': True} if kind == 'org' else \
        {'owner_user_id': ident, 'organization__isnull': True}


# ---------------------------------------------------------------------------
# wrapping (AES-256-GCM from `cryptography`)
# ---------------------------------------------------------------------------

def _wrap(wrapping_key: bytes, key: bytes, aad: bytes) -> str:
    nonce = os.urandom(NONCE_BYTES)
    return base64.b64encode(nonce + AESGCM(wrapping_key).encrypt(nonce, key, aad)).decode('ascii')


def _unwrap(wrapping_key: bytes, wrapped: str, aad: bytes, what: str) -> bytes:
    try:
        blob = base64.b64decode(wrapped, validate=True)
    except Exception:
        raise EnvelopeIntegrityError(f'the wrapped {what} is malformed') from None
    if len(blob) != NONCE_BYTES + KEY_BYTES + 16:
        raise EnvelopeIntegrityError(f'the wrapped {what} is malformed')
    try:
        key = AESGCM(wrapping_key).decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], aad)
    except InvalidTag:
        raise EnvelopeIntegrityError(f'the wrapped {what} failed authentication') from None
    if len(key) != KEY_BYTES:
        raise EnvelopeIntegrityError(f'the wrapped {what} has the wrong length')
    return key


def _kek_aad(label, version, root_kid) -> bytes:
    return f'cs0r3-kek|{label}|{version}|{root_kid}'.encode()


def _dek_aad(label, record_uuid, dek_version, kek_version) -> bytes:
    return f'cs0r3-dek|{label}|{record_uuid}|{dek_version}|{kek_version}'.encode()


def _root_key(kid):
    try:
        return keystore.get_root_key(kid)
    except keystore.KeystoreError as e:
        raise EnvelopeKeyMissing(str(e)) from None


def _active_root():
    """(kid, key) of the newest active root key, recorded in the database first
    (a key the database does not reference could vanish unnoticed; a key whose
    fingerprint differs from the recorded one is refused)."""
    try:
        keyfile = keystore.load()
        kid, key = keystore.active_root_key()
        from vault.models_keystore import VaultRootKeyRef
        ref = VaultRootKeyRef.objects.filter(kid=kid).only('fingerprint').first()
        if ref is None:
            keystore.record_refs(keyfile, created_by='vault.crypto')
        elif ref.fingerprint != keystore.fingerprint(key):
            raise keystore.RootKeyFileInvalid(
                f'root key {kid} in the file does not match the key this database was set up with')
        return kid, key
    except keystore.KeystoreError as e:
        raise EnvelopeKeyMissing(str(e)) from None


# ---------------------------------------------------------------------------
# customer KEKs
# ---------------------------------------------------------------------------

def clear_caches():
    with _LOCK:
        _KEK_CACHE.clear()
        _LEGACY_READS['value'] = None
        _LEGACY_READS['until'] = 0.0


def unwrap_customer_key(row) -> bytes:
    cache_key = (row.pk, row.root_kid, row.wrapped_key)
    now = time.monotonic()
    with _LOCK:
        hit = _KEK_CACHE.get(cache_key)
    if hit and hit[0] > now:
        return hit[1]
    if row.status == 'retired':
        raise EnvelopeKeyMissing(f'customer key {row.scope_label} v{row.version} is retired')
    key = _unwrap(_root_key(row.root_kid), row.wrapped_key, _kek_aad(row.scope_label, row.version, row.root_kid),
                  'customer key')
    with _LOCK:
        _KEK_CACHE[cache_key] = (now + KEK_CACHE_SECONDS, key)
    return key


def active_customer_key(scope, *, create=True):
    """(VaultCustomerKey, key bytes) for the scope's newest active KEK; creates
    version 1 (or the next version) when none is active and ``create``."""
    from vault.models_envelope import VaultCustomerKey
    flt = _scope_filter(scope)
    for _attempt in range(3):
        row = VaultCustomerKey.objects.filter(status='active', **flt).order_by('-version').first()
        if row is not None:
            return row, unwrap_customer_key(row)
        if not create:
            raise EnvelopeKeyMissing(f'customer {scope_label(scope)} has no active key')
        kid, root = _active_root()
        last = VaultCustomerKey.objects.filter(**flt).order_by('-version').values_list('version', flat=True).first()
        version = (last or 0) + 1
        kek = os.urandom(KEY_BYTES)
        kind, ident = scope
        try:
            with transaction.atomic():
                row = VaultCustomerKey.objects.create(
                    organization_id=ident if kind == 'org' else None,
                    owner_user_id=ident if kind == 'user' else None,
                    version=version, root_kid=kid,
                    wrapped_key=_wrap(root, kek, _kek_aad(scope_label(scope), version, kid)))
        except IntegrityError:
            continue   # another worker created it first; use theirs
        with _LOCK:
            _KEK_CACHE[(row.pk, row.root_kid, row.wrapped_key)] = (time.monotonic() + KEK_CACHE_SECONDS, kek)
        return row, kek
    raise EnvelopeKeyMissing(f'could not create a key for customer {scope_label(scope)}')


# ---------------------------------------------------------------------------
# record DEKs
# ---------------------------------------------------------------------------

def _instance_cache(record):
    cache = record.__dict__.get(_INSTANCE_CACHE_ATTR)
    if cache is None:
        cache = {}
        record.__dict__[_INSTANCE_CACHE_ATTR] = cache
    return cache


def forget_record_keys(record):
    """Drop the DEKs cached on the instance (after a move or a rotation)."""
    record.__dict__.pop(_INSTANCE_CACHE_ATTR, None)
    record.__dict__.pop('_envelope_write_dek', None)


def _open_dek_row(row, label):
    kek = unwrap_customer_key(row.customer_key)
    return _unwrap(kek, row.wrapped_key,
                   _dek_aad(label, row.record_uuid, row.version, row.customer_key.version), 'record key')


def data_key_for_read(record, dek_version: int) -> bytes:
    from vault.models_envelope import VaultDataKey
    scope = scope_of(record)
    label = scope_label(scope)
    cache = _instance_cache(record)
    hit = cache.get((label, dek_version))
    if hit is not None:
        return hit
    row = (VaultDataKey.objects.select_related('customer_key')
           .filter(record_uuid=record.record_uuid, version=dek_version).first())
    if row is None:
        raise EnvelopeKeyMissing(f'record key v{dek_version} for this entry is missing')
    if row.status == 'retired':
        raise EnvelopeKeyMissing(f'record key v{dek_version} for this entry is retired')
    if row.customer_key.scope_label != label:
        raise EnvelopeIntegrityError('the record key belongs to another customer (moved without re-encryption)')
    dek = _open_dek_row(row, label)
    cache[(label, dek_version)] = dek
    return dek


def data_key_for_write(record, *, fresh=False):
    """(dek_version, dek) to seal with. Reuses the record's newest active DEK
    unless ``fresh``; creates one under the customer's active KEK otherwise."""
    from vault.models_envelope import VaultDataKey
    scope = scope_of(record)
    label = scope_label(scope)
    if record.__dict__.pop('_envelope_fresh_dek', False):
        fresh = True
        record.__dict__.pop('_envelope_write_dek', None)
    pinned = record.__dict__.get('_envelope_write_dek')
    if pinned is not None and pinned[0] == label:
        return pinned[1], _instance_cache(record)[(label, pinned[1])]
    for _attempt in range(3):
        latest = (VaultDataKey.objects.select_related('customer_key')
                  .filter(record_uuid=record.record_uuid).order_by('-version').first())
        if latest is not None and not fresh:
            if latest.customer_key.scope_label != label:
                raise EnvelopeIntegrityError(
                    'this entry moved to another customer without re-encryption; re-encrypt it first')
            if latest.status == 'active':
                dek = _open_dek_row(latest, label)
                _instance_cache(record)[(label, latest.version)] = dek
                record.__dict__['_envelope_write_dek'] = (label, latest.version)
                return latest.version, dek
        kek_row, kek = active_customer_key(scope)
        version = (latest.version if latest is not None else 0) + 1
        dek = os.urandom(KEY_BYTES)
        try:
            with transaction.atomic():
                VaultDataKey.objects.create(
                    record_uuid=record.record_uuid, version=version, customer_key=kek_row,
                    wrapped_key=_wrap(kek, dek, _dek_aad(label, record.record_uuid, version, kek_row.version)))
                if latest is not None:
                    (VaultDataKey.objects.filter(record_uuid=record.record_uuid, version__lt=version, status='active')
                     .update(status='decrypt_only'))
        except IntegrityError:
            fresh = False   # a concurrent writer added a version; reuse it
            continue
        _instance_cache(record)[(label, version)] = dek
        record.__dict__['_envelope_write_dek'] = (label, version)
        return version, dek
    raise EnvelopeKeyMissing('could not create a record key for this entry')


# ---------------------------------------------------------------------------
# the write switch (VaultCryptoState.envelope_writes, off by default)
# ---------------------------------------------------------------------------

def envelope_writes_enabled() -> bool:
    """One cheap query; database errors propagate (fail closed, never guess)."""
    from vault.models_keystore import VaultCryptoState
    return bool(VaultCryptoState.objects.filter(pk=1).values_list('envelope_writes', flat=True).first())


LEGACY_READS_CACHE_SECONDS = 30
_LEGACY_READS = {'value': None, 'until': 0.0}


def clear_legacy_reads_cache():
    with _LOCK:
        _LEGACY_READS['value'] = None
        _LEGACY_READS['until'] = 0.0


def legacy_reads_refused() -> bool:
    """151.18 finalize: are legacy-format vault entries and enc2$ integration
    secrets refused on read (``VaultCryptoState.legacy_reads_off``)?

    Asked only when a legacy-format value is about to be decrypted. Cached per
    process for LEGACY_READS_CACHE_SECONDS, so a finalize or its reversal reaches
    every worker within that time (the process that made the change clears its
    cache at once). A database without the column yet (in the middle of
    ``migrate``) cannot be finalized; any other database error propagates (fail
    closed: the read is refused rather than guessed)."""
    from django.db import OperationalError, ProgrammingError, connection
    if not keystore.is_configured():
        # Finalize needs a ready root key file: without one nothing can be
        # finalized (and no query is spent on every legacy read).
        return False
    now = time.monotonic()
    with _LOCK:
        if _LEGACY_READS['value'] is not None and _LEGACY_READS['until'] > now:
            return _LEGACY_READS['value']
    from vault.models_keystore import VaultCryptoState

    def _q():
        return bool(VaultCryptoState.objects.filter(pk=1).values_list('legacy_reads_off', flat=True).first())

    try:
        if connection.in_atomic_block:
            with transaction.atomic():   # savepoint: a missing column must not poison the caller's transaction
                value = _q()
        else:
            value = _q()
    except (OperationalError, ProgrammingError) as e:
        msg = str(e).lower()
        if 'no such table' in msg or 'no such column' in msg or "doesn't exist" in msg \
                or 'unknown column' in msg or 'does not exist' in msg:
            return False
        raise
    with _LOCK:
        _LEGACY_READS['value'] = value
        _LEGACY_READS['until'] = now + LEGACY_READS_CACHE_SECONDS
    return value


def v3_record_count() -> int:
    from vault.models import Password, PersonalVault
    return (Password.objects.filter(crypto_version__gte=CRYPTO_VERSION_ENVELOPE).count()
            + PersonalVault.objects.filter(crypto_version__gte=CRYPTO_VERSION_ENVELOPE).count())


def _audit(description, extra, success=True):
    from audit.models import AuditLog
    AuditLog.log(user=None, action='update', object_type='vault_crypto_state', description=description[:500],
                 extra_data=extra, success=success)


def enable_envelope_writes(*, actor=''):
    """Switch new records to v3. Refused unless the root key file is ready, its
    keys are recorded and a verified recovery kit covers every current root key.
    The migration tooling (151.18) adds its preflight and dry run before calling
    this; nothing calls it automatically."""
    from vault.models_keystore import VaultCryptoState
    st = keystore.status()
    problems = []
    if st['mode'] != 'ready':
        problems.append(f'root key file is not ready (mode {st["mode"]})')
    if not st.get('active_kid'):
        problems.append('no active root key')
    if st.get('unrecorded_kids'):
        problems.append('root keys not recorded in the database (vault_keys status --record)')
    if not st.get('kit_current'):
        problems.append('no verified recovery kit covers the current root keys')
    if problems:
        _audit('Envelope encryption v3 writes: switch-on refused', {'problems': problems, 'actor': actor[:150]},
               success=False)
        raise EnvelopeWritesRefused('envelope writes not enabled: ' + '; '.join(problems))
    state = VaultCryptoState.load()
    if not state.envelope_writes:
        state.envelope_writes = True
        state.save(update_fields=['envelope_writes', 'updated_at'])
    _audit('Envelope encryption v3 writes switched on', {'active_kid': st['active_kid'], 'actor': actor[:150]})
    return state


def disable_envelope_writes(*, actor=''):
    """Refused while any record uses v3: never silently downgrade."""
    from vault.models_keystore import VaultCryptoState
    n = v3_record_count()
    if n:
        _audit('Envelope encryption v3 writes: switch-off refused', {'v3_records': n, 'actor': actor[:150]},
               success=False)
        raise EnvelopeWritesRefused(f'{n} vault record(s) use envelope encryption v3; writes cannot go back to '
                                    f'the legacy format')
    state = VaultCryptoState.load()
    if state.envelope_writes:
        state.envelope_writes = False
        state.save(update_fields=['envelope_writes', 'updated_at'])
    _audit('Envelope encryption v3 writes switched off', {'actor': actor[:150]})
    return state
