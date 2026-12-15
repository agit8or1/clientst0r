"""Key rotation and re-encryption jobs (roadmap 151.10, docs/vault_security/ARCHITECTURE.md §2.7).

Kinds
-----
``root_rewrap``     after ``vault_keys rotate-root --apply`` added a new root key: re-wrap every
                    customer KEK under the active root key.
``customer_kek``    a new KEK version for one customer (or one user's Personal vault); re-wrap every
                    record DEK of that customer under it.
``credential_dek``  a new DEK for one entry; re-encrypt every field of it.
``legacy_to_v3``    re-encrypt one customer's (or user's) legacy-format entries with envelope v3, keeping
                    the original ciphertext in ``VaultLegacyCiphertext``. The migration tooling (151.18)
                    creates these after its preflight; nothing here starts one on its own.
``fields_to_v3``    re-seal one ``secret_fields`` column (integration and service credentials, 151.21) from
                    ``enc2$`` (APP_MASTER_KEY) -- or ``enc3$`` under an older root key -- to ``enc3$`` under
                    the active root key (``vault.secret_fields_v3``). Created by the migration tooling only.

How a batch runs (SQLite with several workers, ``transaction_mode=IMMEDIATE``)
------------------------------------------------------------------------------
1. *Prepare, outside any transaction* (no write lock): read up to ``batch_size`` items after the
   job's cursor, decrypt / unwrap them with the old key, encrypt / wrap with the new key and check
   in memory that the new value opens to the same bytes. Bounded by ``PREPARE_SECONDS``.
2. *Apply, one short write transaction*: re-check the job claim (``claim_token`` + status), then per
   item, in a savepoint: conditional UPDATE (only when the stored value is still the one prepared;
   otherwise it is a conflict and retried later), read the row back and decrypt it through the
   normal readers; any mismatch rolls back that item only and records ``{ref, error class}``. The
   job's progress (cursor, counts, heartbeat) commits in the same transaction.

Claiming: a runner sets ``claim_token`` and ``heartbeat_at`` with a conditional UPDATE that succeeds
only when nobody holds the job or the holder's heartbeat is older than ``STALE_SECONDS``; every
batch commit re-checks the token, so two runners never commit the same batch. A runner killed
mid-batch leaves nothing half-written (its transaction rolls back) and the next runner resumes at
the committed cursor after the heartbeat goes stale.

Nothing here logs, audits or stores a secret value or key material; errors are recorded as the
exception class only. No key is ever deleted: rotation adds versions, the old ones stay
decrypt-only, and ``retire_*`` only marks a key retired once nothing references it.
"""
from __future__ import annotations

import logging
import os
import secrets as _secrets
import time
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.db.models import F, Max, Q
from django.utils import timezone

from vault import keystore
from vault.crypto import CRYPTO_VERSION_ENVELOPE, EnvelopeError, EnvelopeIntegrityError, is_v3
from vault.crypto import envelope, keys

logger = logging.getLogger('vault')

DEFAULT_BATCH = 200
MAX_BATCH = 2000
PREPARE_SECONDS = 2.0      # preparation budget per batch (outside the write lock)
LOCK_BUDGET_SECONDS = 0.5  # apply budget per write transaction; the rest of the batch goes to the next one
STALE_SECONDS = 300        # a claim whose heartbeat is older than this can be taken over
MAX_PASSES = 3
MAX_ERRORS_KEPT = 200
TICK_SECONDS = 50          # scheduler tick budget (the tick runs every minute)
AUDIT_OBJECT_TYPE = 'vault_key_rotation_job'

# Test instrumentation only: called as _FAULT_HOOK(stage, job, index) for every
# item ('prepare' before preparing, 'apply' inside the write transaction).
_FAULT_HOOK = None


class RotationError(Exception):
    """A refused job operation; the message names no value or key material."""


class ClaimLost(Exception):
    """Another runner holds the job, or it was paused."""


class _Conflict(Exception):
    """The stored value changed between prepare and apply."""


class RewrapVerifyError(EnvelopeIntegrityError):
    """A rewritten value did not read back to the same key or plaintext."""


class LegacyValueUnreadable(EnvelopeError):
    """A legacy value could not be decrypted, so it is not converted."""


def _err(exc) -> str:
    return type(exc).__name__


def _models():
    from vault.models import Password, PersonalVault, VaultKeyRotationJob, VaultLegacyCiphertext
    from vault.models_envelope import VaultCustomerKey, VaultDataKey
    return Password, PersonalVault, VaultKeyRotationJob, VaultLegacyCiphertext, VaultCustomerKey, VaultDataKey


def _job_model():
    from vault.models_rotation import VaultKeyRotationJob
    return VaultKeyRotationJob


# ---------------------------------------------------------------------------
# audit (identifiers and counts only)
# ---------------------------------------------------------------------------

def _audit(job, event, description, *, user=None, request=None, success=True, extra=None):
    from audit.vault_fields import require_security_audit
    data = {'event': event, 'job_id': job.pk, 'kind': job.kind, 'status': job.status,
            'organization_id': job.organization_id, 'owner_user_id': job.owner_user_id,
            'record_uuid': str(job.record_uuid) if job.record_uuid else None, 'target': job.target or None,
            'old_kid': job.old_kid, 'new_kid': job.new_kid, 'processed': job.processed, 'total': job.total,
            'failed': job.failed_count}
    data.update(extra or {})
    require_security_audit(event, user=user, request=request, description=description,
                           object_type=AUDIT_OBJECT_TYPE, object_id=job.pk, object_repr=str(job)[:200],
                           organization=job.organization if job.organization_id else None, extra=data,
                           success=success)


# ---------------------------------------------------------------------------
# preconditions (fail closed)
# ---------------------------------------------------------------------------

def key_store_problems(*, need_kit=True):
    """Reasons a job that writes under the root key must not run now."""
    st = keystore.status()
    problems = list(st['problems'])
    if st['mode'] != 'ready':
        problems.append(f'the vault root key file is not ready (mode {st["mode"]})')
    if st.get('unrecorded_kids'):
        problems.append('root keys not recorded in the database (vault_keys status --record)')
    if need_kit and not st.get('kit_current'):
        problems.append('no verified recovery kit covers the current root keys (vault_keys export-recovery-kit '
                        'and verify-recovery-kit)')
    return problems, st


def _require_key_store(*, need_kit=True):
    problems, st = key_store_problems(need_kit=need_kit)
    if problems:
        raise RotationError('; '.join(dict.fromkeys(problems)))
    return st


def _scope(job):
    if job.organization_id:
        return ('org', job.organization_id)
    if job.owner_user_id:
        return ('user', job.owner_user_id)
    return None


def _scope_filter(scope):
    kind, ident = scope
    return {'organization_id': ident, 'owner_user__isnull': True} if kind == 'org' else \
        {'owner_user_id': ident, 'organization__isnull': True}


# ---------------------------------------------------------------------------
# records (Password, PersonalVault)
# ---------------------------------------------------------------------------

PASSWORD_COLUMNS = (('encrypted_password', 'password'), ('encrypted_notes', 'secure_notes'),
                    ('otp_secret', 'totp_seed'), ('license_key', 'license_key'))
PERSONAL_COLUMNS = (('encrypted_content', 'personal_content'),)


def _record_columns(model):
    Password, PersonalVault = _models()[:2]
    return PASSWORD_COLUMNS if model is Password else PERSONAL_COLUMNS


def _raw_columns(model, pks):
    """pk -> {column: raw stored value} without field converters (the license key
    column is otherwise decrypted on load)."""
    cols = [c for c, _ in _record_columns(model)]
    if not pks:
        return {}
    table = model._meta.db_table
    qn = connection.ops.quote_name
    out = {}
    placeholders = ', '.join(['%s'] * len(pks))
    with connection.cursor() as cur:
        cur.execute(f'SELECT {qn("id")}, {", ".join(qn(c) for c in cols)} FROM {qn(table)} '
                    f'WHERE {qn("id")} IN ({placeholders})', list(pks))
        for row in cur.fetchall():
            out[row[0]] = dict(zip(cols, row[1:]))
    return out


def record_plaintexts(record, raw):
    """{column: (purpose, plaintext)} for every non-empty secret column, read
    through the model's own readers. Raises LegacyValueUnreadable rather than
    ever treating an unreadable value as plaintext."""
    from vault.secret_fields import is_sealed
    Password = _models()[0]
    out = {}
    if isinstance(record, Password):
        if raw.get('encrypted_password'):
            out['encrypted_password'] = ('password', record.get_password())
        if raw.get('encrypted_notes'):
            out['encrypted_notes'] = ('secure_notes', record.get_secure_notes())
        otp_raw = raw.get('otp_secret')
        if otp_raw:
            if not is_v3(otp_raw) and otp_raw.startswith('otpauth://') and not envelope.record_is_v3(record):
                otp = otp_raw   # legacy plaintext URI: read it without the reader's write-back
            else:
                otp = record.get_otp_secret()
            if not otp:
                raise LegacyValueUnreadable('the TOTP value could not be read')
            out['otp_secret'] = ('totp_seed', otp)
        if raw.get('license_key'):
            lic = record.get_license_key()
            if not lic or is_sealed(lic):   # the field hands back the ciphertext when it cannot decrypt
                raise LegacyValueUnreadable('the license key could not be read')
            out['license_key'] = ('license_key', lic)
    else:
        if raw.get('encrypted_content'):
            out['encrypted_content'] = ('personal_content', record.get_content())
    for column, (purpose, value) in out.items():
        if not isinstance(value, str) or value == '':
            raise LegacyValueUnreadable(f'the {purpose} value could not be read')
    return out


def _read_back(model, pk, plaintexts):
    """Load the row fresh and decrypt every column through the normal readers."""
    rec = model._base_manager.get(pk=pk)
    if rec.crypto_version < CRYPTO_VERSION_ENVELOPE:
        raise RewrapVerifyError('the entry was not marked as envelope v3')
    raw = _raw_columns(model, [pk])[pk]
    got = record_plaintexts(rec, raw)
    if set(got) != set(plaintexts):
        raise RewrapVerifyError('the set of encrypted fields changed')
    for column, (purpose, value) in plaintexts.items():
        if got[column][1] != value:
            raise RewrapVerifyError('a re-encrypted field did not read back to the same value')
        stored = getattr(rec, column)
        if not is_v3(stored):
            raise RewrapVerifyError('a re-encrypted field is not in the v3 format')


@dataclass
class _Resealed:
    pk: int
    ref: str
    model: type
    record_uuid: object
    label: str
    version: int
    wrapped: str
    kek_row_id: int | None
    columns: dict                          # column -> new v3 value
    plaintexts: dict                       # column -> (purpose, plaintext); memory only
    raw: dict                              # column -> raw stored value (condition + legacy copy)
    crypto_version: int
    originals: list = field(default_factory=list)   # (purpose, value, reencoded)


def _legacy_originals(record, raw):
    """Legacy column values to keep, always in an encrypted form."""
    from vault.secret_fields import is_sealed
    from vault.encryption_v2 import encrypt_totp_secret
    Password = _models()[0]
    out = []
    for column, purpose in _record_columns(type(record)):
        value = raw.get(column)
        if not value:
            continue
        reencoded = False
        if isinstance(record, Password) and column == 'otp_secret' and value.startswith('otpauth://'):
            value, reencoded = encrypt_totp_secret(value, org_id=record.organization_id), True
        elif isinstance(record, Password) and column == 'license_key' and not is_sealed(value):
            value, reencoded = type(record)._meta.get_field('license_key').seal(value), True
        out.append((purpose, value, reencoded))
    return out


def prepare_reseal(record, raw, kek_row, kek, *, keep_originals=False):
    """A new DEK for ``record`` (next version) and every secret column sealed
    with it, checked in memory. Writes nothing."""
    DataKey = _models()[5]
    scope = keys.scope_of(record)
    label = keys.scope_label(scope)
    plaintexts = record_plaintexts(record, raw)
    last = DataKey.objects.filter(record_uuid=record.record_uuid).aggregate(m=Max('version'))['m'] or 0
    version = last + 1
    dek = os.urandom(keys.KEY_BYTES)
    kek_version = kek_row.version if kek_row is not None else 1
    wrapped = keys._wrap(kek, dek, keys._dek_aad(label, record.record_uuid, version, kek_version))
    if keys._unwrap(kek, wrapped, keys._dek_aad(label, record.record_uuid, version, kek_version),
                    'record key') != dek:
        raise RewrapVerifyError('the new record key did not unwrap')
    columns = {}
    for column, (purpose, plaintext) in plaintexts.items():
        sealed = envelope.seal_value(dek, version, label, record.record_uuid, purpose, plaintext)
        v, nonce, ct = envelope.decode(sealed)
        if envelope.open_value(dek, v, nonce, ct, label, record.record_uuid, purpose) != plaintext:
            raise RewrapVerifyError('a re-encrypted field did not open in memory')
        columns[column] = sealed
    return _Resealed(pk=record.pk, ref=str(record.record_uuid), model=type(record), record_uuid=record.record_uuid,
                     label=label, version=version, wrapped=wrapped,
                     kek_row_id=kek_row.pk if kek_row is not None else None, columns=columns,
                     plaintexts=plaintexts, raw=raw, crypto_version=record.crypto_version,
                     originals=_legacy_originals(record, raw) if keep_originals else [])


def apply_reseal(p: _Resealed, job=None):
    """Inside the caller's transaction: the new DEK row, the conditional column
    update, the legacy copies, then a read-back through the model readers."""
    _p, _pv, _job, LegacyCT, _ck, DataKey = _models()
    try:
        with transaction.atomic():
            DataKey.objects.create(record_uuid=p.record_uuid, version=p.version, customer_key_id=p.kek_row_id,
                                   wrapped_key=p.wrapped)
    except IntegrityError:
        raise _Conflict() from None
    (DataKey.objects.filter(record_uuid=p.record_uuid, version__lt=p.version, status='active')
     .update(status='decrypt_only'))
    qs = p.model._base_manager.filter(pk=p.pk, crypto_version=p.crypto_version)
    qn = connection.ops.quote_name
    where, params = [], []
    for column, _purpose in _record_columns(p.model):
        value = p.raw.get(column)
        if value is None:
            where.append(f'{qn(column)} IS NULL')
        else:
            where.append(f'{qn(column)} = %s')
            params.append(value)
    qs = qs.extra(where=where, params=params)
    updates = dict(p.columns, crypto_version=CRYPTO_VERSION_ENVELOPE)
    if qs.update(**updates) != 1:
        raise _Conflict()
    if p.originals:
        # A row left from an earlier conversion that was rolled back is brought up to the value the
        # record holds now (the original being replaced); nothing is deleted.
        existing = dict(LegacyCT.objects.filter(record_uuid=p.record_uuid).values_list('purpose', 'value'))
        new_rows = []
        for purpose, value, reencoded in p.originals:
            if purpose not in existing:
                new_rows.append(LegacyCT(record_uuid=p.record_uuid, purpose=purpose, value=value, reencoded=reencoded,
                                         model_label=p.model._meta.label_lower, job=job))
            elif existing[purpose] != value:
                LegacyCT.objects.filter(record_uuid=p.record_uuid, purpose=purpose).update(
                    value=value, reencoded=reencoded, job=job)
        if new_rows:
            LegacyCT.objects.bulk_create(new_rows)
    _read_back(p.model, p.pk, p.plaintexts)


# ---------------------------------------------------------------------------
# kind handlers
# ---------------------------------------------------------------------------

class _Handler:
    kind = ''

    def items(self, job, after, limit):
        raise NotImplementedError

    def remaining(self, job):
        raise NotImplementedError

    def ref(self, item):
        return str(item.pk)

    def start(self, job):
        """Kind-specific preparation when an administrator starts the job."""

    def prepare(self, job, items, ctx):
        """[(item_pk, ref, prepared or exception)] for the batch."""
        raise NotImplementedError

    def apply(self, job, prepared, ctx):
        raise NotImplementedError


class _RootRewrap(_Handler):
    kind = 'root_rewrap'

    def _qs(self, job):
        CK = _models()[4]
        return CK.objects.exclude(root_kid=job.new_kid)

    def items(self, job, after, limit):
        return list(self._qs(job).filter(pk__gt=after).order_by('pk')[:limit])

    def remaining(self, job):
        return self._qs(job).count()

    def start(self, job):
        st = _require_key_store()
        if not st.get('active_kid'):
            raise RotationError('the root key file has no active key')
        job.new_kid = st['active_kid']
        olds = sorted(set(self._qs(job).values_list('root_kid', flat=True)))
        job.old_kid = ','.join(olds)[:64]

    def prepare(self, job, items, ctx):
        out = []
        new_root = keys._root_key(job.new_kid)
        for i, row in enumerate(items):
            _fault('prepare', job, i)
            try:
                aad_old = keys._kek_aad(row.scope_label, row.version, row.root_kid)
                kek = keys._unwrap(keys._root_key(row.root_kid), row.wrapped_key, aad_old, 'customer key')
                aad_new = keys._kek_aad(row.scope_label, row.version, job.new_kid)
                wrapped = keys._wrap(new_root, kek, aad_new)
                if keys._unwrap(new_root, wrapped, aad_new, 'customer key') != kek:
                    raise RewrapVerifyError('the re-wrapped customer key did not unwrap')
                out.append((row.pk, self.ref(row), (row.root_kid, row.wrapped_key, wrapped, kek)))
            except Exception as e:
                out.append((row.pk, self.ref(row), e))
        return out

    def ref(self, row):
        return f'customer-key:{row.pk}'

    def apply(self, job, prepared, ctx):
        CK = _models()[4]
        pk, (old_kid, old_wrapped, new_wrapped, kek) = prepared
        n = CK.objects.filter(pk=pk, root_kid=old_kid, wrapped_key=old_wrapped).update(
            root_kid=job.new_kid, wrapped_key=new_wrapped)
        if n != 1:
            raise _Conflict()
        row = CK.objects.get(pk=pk)
        got = keys._unwrap(keys._root_key(row.root_kid), row.wrapped_key,
                           keys._kek_aad(row.scope_label, row.version, row.root_kid), 'customer key')
        if got != kek:
            raise RewrapVerifyError('the re-wrapped customer key read back differently')


class _CustomerKek(_Handler):
    kind = 'customer_kek'

    def _old_keys(self, job):
        CK = _models()[4]
        return CK.objects.filter(**_scope_filter(_scope(job))).exclude(pk=job.new_key_ref)

    def _qs(self, job):
        DK = _models()[5]
        return DK.objects.filter(customer_key__in=self._old_keys(job).values('pk'))

    def items(self, job, after, limit):
        return list(self._qs(job).select_related('customer_key').filter(pk__gt=after).order_by('pk')[:limit])

    def remaining(self, job):
        if not job.new_key_ref:
            return self._qs(job).count() if _scope(job) else 0
        return self._qs(job).count()

    def ref(self, row):
        return str(row.record_uuid)

    def start(self, job):
        CK = _models()[4]
        scope = _scope(job)
        if scope is None:
            raise RotationError('a customer key rotation needs a customer or a Personal vault owner')
        _require_key_store()
        flt = _scope_filter(scope)
        if not CK.objects.filter(**flt).exists():
            raise RotationError('this customer has no envelope key yet; there is nothing to rotate')
        try:
            kid, root = keys._active_root()
        except EnvelopeError as e:
            raise RotationError(str(e)) from None
        label = keys.scope_label(scope)
        with transaction.atomic():
            olds = list(CK.objects.filter(**flt).order_by('version'))
            version = olds[-1].version + 1
            kek = os.urandom(keys.KEY_BYTES)
            kind, ident = scope
            row = CK.objects.create(
                organization_id=ident if kind == 'org' else None, owner_user_id=ident if kind == 'user' else None,
                version=version, root_kid=kid, wrapped_key=keys._wrap(root, kek, keys._kek_aad(label, version, kid)))
            CK.objects.filter(pk__in=[o.pk for o in olds], status='active').update(status='decrypt_only')
        keys.clear_caches()
        job.new_key_ref = row.pk
        job.new_kid = f'v{version}'
        job.old_kid = ','.join(f'v{o.version}' for o in olds)[:64]

    def prepare(self, job, items, ctx):
        CK = _models()[4]
        if 'new' not in ctx:
            new_row = CK.objects.get(pk=job.new_key_ref)
            ctx['new'] = (new_row, keys.unwrap_customer_key(new_row))
        new_row, new_kek = ctx['new']
        out = []
        for i, row in enumerate(items):
            _fault('prepare', job, i)
            try:
                old = row.customer_key
                label = old.scope_label
                if label != new_row.scope_label:
                    raise EnvelopeIntegrityError('the record key belongs to another customer')
                dek = keys._unwrap(keys.unwrap_customer_key(old), row.wrapped_key,
                                   keys._dek_aad(label, row.record_uuid, row.version, old.version), 'record key')
                aad_new = keys._dek_aad(label, row.record_uuid, row.version, new_row.version)
                wrapped = keys._wrap(new_kek, dek, aad_new)
                if keys._unwrap(new_kek, wrapped, aad_new, 'record key') != dek:
                    raise RewrapVerifyError('the re-wrapped record key did not unwrap')
                out.append((row.pk, self.ref(row), (old.pk, row.wrapped_key, wrapped, dek)))
            except Exception as e:
                out.append((row.pk, self.ref(row), e))
        return out

    def apply(self, job, prepared, ctx):
        DK = _models()[5]
        pk, (old_ck, old_wrapped, new_wrapped, dek) = prepared
        n = DK.objects.filter(pk=pk, customer_key_id=old_ck, wrapped_key=old_wrapped).update(
            customer_key_id=job.new_key_ref, wrapped_key=new_wrapped)
        if n != 1:
            raise _Conflict()
        row = DK.objects.select_related('customer_key').get(pk=pk)
        ck = row.customer_key
        got = keys._unwrap(keys.unwrap_customer_key(ck), row.wrapped_key,
                           keys._dek_aad(ck.scope_label, row.record_uuid, row.version, ck.version), 'record key')
        if got != dek:
            raise RewrapVerifyError('the re-wrapped record key read back differently')


def _record_model_for_uuid(record_uuid):
    Password, PersonalVault = _models()[:2]
    for model in (Password, PersonalVault):
        if model._base_manager.filter(record_uuid=record_uuid).exists():
            return model
    return None


class _CredentialDek(_Handler):
    kind = 'credential_dek'

    def items(self, job, after, limit):
        model = _record_model_for_uuid(job.record_uuid)
        if model is None:
            return []
        return list(model._base_manager.filter(record_uuid=job.record_uuid, pk__gt=after)[:1])

    def remaining(self, job):
        model = _record_model_for_uuid(job.record_uuid)
        if model is None:
            return 0
        if not job.new_kid:
            return 1
        rec = model._base_manager.get(record_uuid=job.record_uuid)
        raw = _raw_columns(model, [rec.pk])[rec.pk]
        want = int(job.new_kid[1:])
        for column, _purpose in _record_columns(model):
            value = raw.get(column)
            if column == 'license_key' and value:
                value = rec.license_key
            if value and (not is_v3(value) or envelope.decode(value)[0] != want):
                return 1
        return 0

    def ref(self, rec):
        return str(rec.record_uuid)

    def start(self, job):
        _require_key_store()
        model = _record_model_for_uuid(job.record_uuid)
        if model is None:
            raise RotationError('no vault entry has this record id')
        rec = model._base_manager.get(record_uuid=job.record_uuid)
        if not envelope.record_is_v3(rec):
            raise RotationError('this entry still uses the legacy format; it has no record key to rotate')
        if getattr(rec, 'protection', 'server') != 'server':
            raise RotationError('host-proof entries are rotated by their owners in the browser')

    def prepare(self, job, items, ctx):
        out = []
        for i, rec in enumerate(items):
            _fault('prepare', job, i)
            try:
                kek_row, kek = keys.active_customer_key(keys.scope_of(rec))
                raw = _raw_columns(type(rec), [rec.pk])[rec.pk]
                out.append((rec.pk, self.ref(rec), prepare_reseal(rec, raw, kek_row, kek)))
            except Exception as e:
                out.append((rec.pk, self.ref(rec), e))
        return out

    def apply(self, job, prepared, ctx):
        pk, p = prepared
        apply_reseal(p, job)
        ctx['new_kid'] = f'v{p.version}'


class _LegacyToV3(_Handler):
    kind = 'legacy_to_v3'

    def _qs(self, job):
        Password, PersonalVault = _models()[:2]
        scope = _scope(job)
        if scope is None:
            return Password._base_manager.none()
        if scope[0] == 'org':
            return Password._base_manager.filter(organization_id=scope[1], crypto_version__lt=CRYPTO_VERSION_ENVELOPE,
                                                 protection='server')
        return PersonalVault._base_manager.filter(user_id=scope[1], crypto_version__lt=CRYPTO_VERSION_ENVELOPE)

    def items(self, job, after, limit):
        return list(self._qs(job).filter(pk__gt=after).order_by('pk')[:limit])

    def remaining(self, job):
        return self._qs(job).count()

    def ref(self, rec):
        return str(rec.record_uuid)

    def start(self, job):
        if _scope(job) is None:
            raise RotationError('a migration job needs a customer or a Personal vault owner')
        if job.dry_run:
            return
        _require_key_store()
        if not keys.envelope_writes_enabled():
            raise RotationError('envelope v3 writes are off; the migration tooling switches them on after its '
                                'preflight, so entries created meanwhile are not left in the legacy format')

    def prepare(self, job, items, ctx):
        out = []
        if not items:
            return out
        scope = _scope(job)
        if 'kek' not in ctx:
            if job.dry_run:
                ctx['kek'] = (None, os.urandom(keys.KEY_BYTES))   # in memory only; nothing is written
            else:
                ctx['kek'] = keys.active_customer_key(scope)
        kek_row, kek = ctx['kek']
        model = type(items[0])
        raws = _raw_columns(model, [r.pk for r in items])
        for i, rec in enumerate(items):
            _fault('prepare', job, i)
            try:
                out.append((rec.pk, self.ref(rec), prepare_reseal(rec, raws[rec.pk], kek_row, kek,
                                                                  keep_originals=True)))
            except Exception as e:
                out.append((rec.pk, self.ref(rec), e))
        return out

    def apply(self, job, prepared, ctx):
        pk, p = prepared
        apply_reseal(p, job)


class _FieldsToV3(_Handler):
    """One ``secret_fields`` column (``job.target`` = 'app.Model.field'). Items are
    ``(pk, raw value)`` read with raw SQL (the field converters would decrypt);
    the cursor is ``job.cursor_key`` because some of these tables have UUID keys."""
    kind = 'fields_to_v3'
    key_cursor = True

    def _resolve(self, job):
        from vault import secret_fields_v3 as v3
        found = v3.resolve_field(job.target)
        if found is None:
            raise RotationError('unknown integration secret column')
        return found

    def _where(self, job, field):
        from vault import secret_fields_v3 as v3
        qn = connection.ops.quote_name
        col = qn(field.column)
        sql = f'{col} IS NOT NULL AND {col} <> %s'
        params = ['']
        if job.new_kid:
            sql += f' AND {col} NOT LIKE %s'
            params.append(f'{v3.PREFIX}{job.new_kid}$%')
        return sql, params

    def _pk_param(self, model, key):
        pkf = model._meta.pk
        return pkf.get_db_prep_value(pkf.to_python(key), connection)

    def items(self, job, after, limit):
        model, field = self._resolve(job)
        qn = connection.ops.quote_name
        pkcol = qn(model._meta.pk.column)
        where, params = self._where(job, field)
        if job.cursor_key:
            where += f' AND {pkcol} > %s'
            params.append(self._pk_param(model, job.cursor_key))
        with connection.cursor() as cur:
            cur.execute(f'SELECT {pkcol}, {qn(field.column)} FROM {qn(model._meta.db_table)} WHERE {where} '
                        f'ORDER BY {pkcol} LIMIT %s', params + [int(limit)])
            rows = cur.fetchall()
        pkf = model._meta.pk
        return [_FieldItem(pkf.to_python(pk), pk, v) for pk, v in rows]

    def remaining(self, job):
        if not job.target:
            return 0
        model, field = self._resolve(job)
        if not job.new_kid:
            from vault import secret_fields_v3 as v3
            try:
                job = type(job)(target=job.target, new_kid=v3.active_kid())
            except Exception:
                pass
        where, params = self._where(job, field)
        qn = connection.ops.quote_name
        with connection.cursor() as cur:
            cur.execute(f'SELECT COUNT(*) FROM {qn(model._meta.db_table)} WHERE {where}', params)
            return cur.fetchone()[0]

    def ref(self, item):
        return str(item.pk)

    def start(self, job):
        from vault import secret_fields_v3 as v3
        self._resolve(job)
        _require_key_store()
        try:
            job.new_kid = v3.active_kid()
        except v3.SecretFieldError as e:
            raise RotationError(str(e)) from None
        if not job.dry_run and not v3.writes_enabled():
            raise RotationError('root-derived integration secret writes are off; the migration tooling switches '
                                'them on after its preflight, so values saved meanwhile are not left behind')

    @staticmethod
    def _plaintext(field, pk, raw):
        from vault import secret_fields as sf
        aad = field.row_aad(pk)
        if sf.is_sealed(raw):
            return aad, sf.unseal(raw, aad)
        # Pre-envelope value: decoded exactly as the field reads it today.
        return aad, sf.decode_legacy(raw, field.legacy)

    def prepare(self, job, items, ctx):
        from vault import secret_fields_v3 as v3
        model, field = self._resolve(job)
        kid = job.new_kid or v3.active_kid()
        out = []
        for i, item in enumerate(items):
            _fault('prepare', job, i)
            try:
                aad, plaintext = self._plaintext(field, item.pk, item.raw)
                if not isinstance(plaintext, str):
                    raise LegacyValueUnreadable('the value could not be read')
                new = v3.seal(plaintext, aad, kid=kid)
                if v3.unseal(new, aad) != plaintext:
                    raise RewrapVerifyError('the re-sealed value did not open in memory')
                out.append((item.pk, self.ref(item), (item.db_pk, item.raw, new, aad, plaintext, kid)))
            except Exception as e:
                out.append((item.pk, self.ref(item), e))
        return out

    def apply(self, job, prepared, ctx):
        from vault import secret_fields_v3 as v3
        model, field = self._resolve(job)
        pk, (db_pk, old, new, aad, plaintext, kid) = prepared
        qn = connection.ops.quote_name
        table, col, pkcol = qn(model._meta.db_table), qn(field.column), qn(model._meta.pk.column)
        with connection.cursor() as cur:
            cur.execute(f'UPDATE {table} SET {col} = %s WHERE {pkcol} = %s AND {col} = %s', [new, db_pk, old])
            if cur.rowcount != 1:
                raise _Conflict()
            cur.execute(f'SELECT {col} FROM {table} WHERE {pkcol} = %s', [db_pk])
            row = cur.fetchone()
        stored = row[0] if row else None
        if v3.kid_of(stored) != kid or v3.unseal(stored, aad) != plaintext:
            raise RewrapVerifyError('the re-sealed value read back differently')


@dataclass
class _FieldItem:
    pk: object        # python value (cursor, refs)
    db_pk: object     # as stored (raw SQL parameters)
    raw: str


HANDLERS = {h.kind: h for h in (_RootRewrap(), _CustomerKek(), _CredentialDek(), _LegacyToV3(), _FieldsToV3())}


def _fault(stage, job, index):
    if _FAULT_HOOK is not None:
        _FAULT_HOOK(stage, job, index)


# ---------------------------------------------------------------------------
# creating, starting, pausing
# ---------------------------------------------------------------------------

def _active_same(kind, *, organization_id=None, owner_user_id=None, record_uuid=None, target=''):
    from vault.models_rotation import ACTIVE_STATUSES
    return _job_model().objects.filter(kind=kind, status__in=ACTIVE_STATUSES, organization_id=organization_id,
                                       owner_user_id=owner_user_id, record_uuid=record_uuid,
                                       target=target or '').first()


def plan(kind, *, organization=None, owner_user=None, record_uuid=None, target=''):
    """What a job of this kind would touch now: {'items': n, 'detail': str}. Reads only."""
    Job = _job_model()
    job = Job(kind=kind, organization=organization, owner_user=owner_user, record_uuid=record_uuid,
              target=target or '')
    if kind == 'fields_to_v3':
        n = HANDLERS[kind].remaining(job)
        return {'items': n, 'detail': f'{n} value(s) in {target} to re-seal under the active root key'}
    if kind == 'root_rewrap':
        st = keystore.status()
        job.new_kid = st.get('active_kid') or ''
        n = HANDLERS[kind].remaining(job)
        return {'items': n, 'detail': f'{n} customer key(s) not yet wrapped under the active root key '
                                      f'{job.new_kid or "(none)"}'}
    if kind == 'customer_kek':
        n = HANDLERS[kind]._qs(job).count() if _scope(job) else 0
        return {'items': n, 'detail': f'{n} record key(s) to re-wrap under a new customer key'}
    if kind == 'credential_dek':
        model = _record_model_for_uuid(record_uuid)
        return {'items': 1 if model else 0, 'detail': 'one entry: every field re-encrypted under a new record key'
                if model else 'no entry has this record id'}
    n = HANDLERS[kind].remaining(job)
    return {'items': n, 'detail': f'{n} legacy-format entr{"y" if n == 1 else "ies"} to re-encrypt'}


def create_job(kind, *, organization=None, owner_user=None, record_uuid=None, dry_run=False,
               batch_size=DEFAULT_BATCH, user=None, label='', request=None, target=''):
    """A pending job (nothing runs until ``start_job``). Refused while another
    job of the same kind and scope is unfinished."""
    if kind not in HANDLERS:
        raise RotationError('unknown job kind')
    if dry_run and kind not in ('legacy_to_v3', 'fields_to_v3'):
        raise RotationError('dry runs exist for migration jobs; rotation commands show their plan instead')
    if organization is not None and owner_user is not None:
        raise RotationError('a job has one scope')
    if kind in ('customer_kek', 'legacy_to_v3') and organization is None and owner_user is None:
        raise RotationError('choose a customer or a Personal vault owner')
    if kind == 'credential_dek' and not record_uuid:
        raise RotationError('choose the entry (record id) to rotate')
    if kind == 'root_rewrap' and (organization is not None or owner_user is not None):
        raise RotationError('root key re-wrapping is install-wide')
    if kind == 'fields_to_v3':
        from vault import secret_fields_v3 as v3
        if organization is not None or owner_user is not None or record_uuid:
            raise RotationError('integration secret jobs are install-wide, one column each')
        if not target or v3.resolve_field(target) is None:
            raise RotationError('choose the integration secret column (app.Model.field)')
    elif target:
        raise RotationError('only integration secret jobs take a column')
    batch_size = max(1, min(int(batch_size or DEFAULT_BATCH), MAX_BATCH))
    Job = _job_model()
    with transaction.atomic():
        other = _active_same(kind, organization_id=getattr(organization, 'pk', None),
                             owner_user_id=getattr(owner_user, 'pk', None), record_uuid=record_uuid,
                             target=target)
        if other is not None:
            raise RotationError(f'job #{other.pk} of this kind for this scope is not finished yet')
        job = Job.objects.create(kind=kind, organization=organization, owner_user=owner_user,
                                 record_uuid=record_uuid, target=target or '', dry_run=dry_run,
                                 batch_size=batch_size,
                                 created_by=user if getattr(user, 'pk', None) else None,
                                 created_by_label=(label or getattr(user, 'username', '') or '')[:150],
                                 total=plan(kind, organization=organization, owner_user=owner_user,
                                            record_uuid=record_uuid, target=target)['items'])
        _audit(job, 'vault_rotation_job_create', f'Created vault key job #{job.pk}: {job.get_kind_display()}',
               user=user, request=request)
    return job


def start_job(job, *, user=None, label='', request=None):
    """pending -> running (kind preparation: a new customer key, the target root
    kid); paused -> running; failed -> running (a new pass over failed items).
    Only a started job is picked up by the scheduler tick."""
    Job = _job_model()
    job = Job.objects.get(pk=job.pk)
    handler = HANDLERS[job.kind]
    who = (label or getattr(user, 'username', '') or '')[:150]
    if job.status == 'pending':
        handler.start(job)   # may create the new customer key; refuses when preconditions fail
        with transaction.atomic():
            n = Job.objects.filter(pk=job.pk, status='pending').update(
                status='running', started_at=timezone.now(), started_by=user if getattr(user, 'pk', None) else None,
                started_by_label=who, new_kid=job.new_kid, old_kid=job.old_kid, new_key_ref=job.new_key_ref,
                total=handler.remaining(job), processed=0, cursor=0, cursor_key='', detail='')
            if n != 1:
                raise RotationError('the job changed meanwhile; reload and try again')
            job.refresh_from_db()
            _audit(job, 'vault_rotation_job_start', f'Started vault key job #{job.pk}: {job.get_kind_display()}',
                   user=user, request=request, extra={'by': who})
        return job
    if job.status in ('paused', 'failed'):
        if not job.dry_run:
            _require_key_store()
        retry = job.status == 'failed'
        with transaction.atomic():
            upd = {'status': 'running', 'claim_token': '', 'finished_at': None, 'detail': ''}
            if retry:
                upd.update(cursor=0, cursor_key='', failed_count=0, error_summary=[], passes=1)
            n = Job.objects.filter(pk=job.pk, status=job.status).update(**upd)
            if n != 1:
                raise RotationError('the job changed meanwhile; reload and try again')
            job.refresh_from_db()
            if retry:
                Job.objects.filter(pk=job.pk).update(total=job.processed + handler.remaining(job))
                job.refresh_from_db()
            _audit(job, 'vault_rotation_job_resume', f'Resumed vault key job #{job.pk}', user=user,
                   request=request, extra={'by': who, 'retry_failed': retry})
        return job
    raise RotationError(f'a {job.get_status_display().lower()} job cannot be started')


def pause_job(job, *, user=None, label='', request=None):
    """running/verifying -> paused at the next batch boundary (the claim is
    dropped, so the runner's next commit is refused and nothing half-done stays)."""
    Job = _job_model()
    with transaction.atomic():
        n = Job.objects.filter(pk=job.pk, status__in=('running', 'verifying')).update(
            status='paused', claim_token='', detail='paused by an administrator')
        if n != 1:
            raise RotationError('only a running job can be paused')
        job = Job.objects.get(pk=job.pk)
        _audit(job, 'vault_rotation_job_pause', f'Paused vault key job #{job.pk}', user=user, request=request,
               extra={'by': (label or getattr(user, 'username', '') or '')[:150]})
    return job


def cancel_job(job, *, user=None, label='', request=None):
    """pending/running/paused/verifying/failed -> cancelled. The claim is dropped
    first, so a runner's next commit is refused; whatever was already converted
    stays converted and readable (the migration tooling's rollback undoes it)."""
    Job = _job_model()
    with transaction.atomic():
        n = Job.objects.filter(pk=job.pk, status__in=('pending', 'running', 'paused', 'verifying', 'failed')).update(
            status='cancelled', claim_token='', finished_at=timezone.now(), detail='cancelled by an administrator')
        if n != 1:
            raise RotationError('only an unfinished job can be cancelled')
        job = Job.objects.get(pk=job.pk)
        _audit(job, 'vault_rotation_job_cancel', f'Cancelled vault key job #{job.pk}', user=user, request=request,
               extra={'by': (label or getattr(user, 'username', '') or '')[:150]})
    return job


# ---------------------------------------------------------------------------
# running
# ---------------------------------------------------------------------------

def _claim(job_id, token, stale_seconds):
    Job = _job_model()
    now = timezone.now()
    stale = now - timedelta(seconds=stale_seconds)
    return Job.objects.filter(pk=job_id, status__in=('running', 'verifying'), started_at__isnull=False).filter(
        Q(claim_token='') | Q(claim_token=token) | Q(heartbeat_at__isnull=True) | Q(heartbeat_at__lt=stale)
    ).update(claim_token=token, heartbeat_at=now) == 1


def _release(job_id, token):
    try:
        _job_model().objects.filter(pk=job_id, claim_token=token).update(claim_token='')
    except Exception as e:   # the claim expires on its own
        logger.warning('Vault key job %s: could not release the claim (%s)', job_id, _err(e))


def _check_claim(job_id, token, status=('running',)):
    n = _job_model().objects.filter(pk=job_id, claim_token=token, status__in=status).update(
        heartbeat_at=timezone.now())
    if n != 1:
        raise ClaimLost()


def _merge_errors(existing, new):
    out = list(existing or [])
    for ref, err in new:
        if len(out) >= MAX_ERRORS_KEPT:
            break
        out.append({'ref': ref, 'error': err})
    return out


def run_batch(job, token):
    """One batch. Returns True when this pass has no items left."""
    Job = _job_model()
    handler = HANDLERS[job.kind]
    t0 = time.monotonic()
    items = handler.items(job, job.cursor, job.batch_size)
    if not items:
        return True
    ctx = {}
    prepared = []
    deadline = t0 + PREPARE_SECONDS
    chunk = 50
    for start in range(0, len(items), chunk):
        prepared.extend(handler.prepare(job, items[start:start + chunk], ctx))
        if time.monotonic() > deadline:
            break
    ok, failures, conflicts = 0, [], []
    handled = len(prepared)
    tl0 = time.monotonic()
    with transaction.atomic():
        _check_claim(job.pk, token)
        for idx, (pk, ref, p) in enumerate(prepared):
            if idx and time.monotonic() - tl0 > LOCK_BUDGET_SECONDS:
                handled = idx   # keep the write lock short; the rest is prepared again next batch
                break
            _fault('apply', job, idx)
            if isinstance(p, Exception):
                failures.append((pk, ref, _err(p)))
                continue
            if job.dry_run:
                ok += 1
                continue
            try:
                with transaction.atomic():
                    handler.apply(job, (pk, p), ctx)
                ok += 1
            except _Conflict:
                conflicts.append(pk)
            except Exception as e:
                failures.append((pk, ref, _err(e)))
        if getattr(handler, 'key_cursor', False):
            # Any key type: stop just before the first conflict (it is retried next batch).
            order = [pk for pk, _ref, _p in prepared[:handled]]
            stop = order.index(conflicts[0]) if conflicts else len(order)
            kept_pks = set(order[:stop])
            kept = [(ref, err) for pk, ref, err in failures if pk in kept_pks]
            cursor_upd = {'cursor_key': str(order[stop - 1])[:64]} if stop else {}
        else:
            last_pk = prepared[handled - 1][0]
            cursor = last_pk if not conflicts else min(conflicts) - 1
            kept = [(ref, err) for pk, ref, err in failures if pk <= cursor]
            cursor_upd = {'cursor': cursor}
        upd = {'processed': F('processed') + ok, 'failed_count': F('failed_count') + len(kept),
               'conflicts': F('conflicts') + len(conflicts), 'batches': F('batches') + 1,
               'heartbeat_at': timezone.now(), **cursor_upd,
               'error_summary': _merge_errors(Job.objects.filter(pk=job.pk).values_list(
                   'error_summary', flat=True).first(), kept)}
        if ctx.get('new_kid'):
            upd['new_kid'] = ctx['new_kid']
        Job.objects.filter(pk=job.pk).update(**upd)
    t_end = time.monotonic()
    lock_ms = int((t_end - tl0) * 1000)
    work_ms = int((t_end - t0) * 1000)
    Job.objects.filter(pk=job.pk).update(lock_ms_total=F('lock_ms_total') + lock_ms,
                                         work_ms_total=F('work_ms_total') + work_ms)
    Job.objects.filter(pk=job.pk, lock_ms_max__lt=lock_ms).update(lock_ms_max=lock_ms)
    for pk, ref, err in failures:
        logger.warning('Vault key job %s: item %s failed (%s)', job.pk, ref, err)
    return False


def _finish_pass(job, token, *, user=None):
    """End of a pass: verify that nothing references the old key any more."""
    Job = _job_model()
    handler = HANDLERS[job.kind]
    with transaction.atomic():
        _check_claim(job.pk, token, status=('running', 'verifying'))
        Job.objects.filter(pk=job.pk).update(status='verifying')
    remaining = handler.remaining(job)
    now = timezone.now()
    with transaction.atomic():
        _check_claim(job.pk, token, status=('verifying',))
        job.refresh_from_db()
        if job.dry_run:
            upd = {'status': 'complete', 'finished_at': now,
                   'detail': f'dry run: {job.processed} would be re-encrypted, {job.failed_count} failed'}
            event = 'vault_rotation_job_dry_run'
        elif remaining == 0 and job.failed_count == 0:
            upd = {'status': 'complete', 'finished_at': now, 'verified_at': now,
                   'detail': 'verified: no item references the old key'}
            event = 'vault_rotation_job_complete'
        elif job.failed_count:
            upd = {'status': 'failed', 'finished_at': now,
                   'detail': f'{job.failed_count} item(s) failed and kept their old encryption; '
                             f'resume to retry them'}
            event = 'vault_rotation_job_failed'
        elif job.passes < MAX_PASSES:
            upd = {'status': 'running', 'cursor': 0, 'cursor_key': '', 'passes': job.passes + 1,
                   'total': job.processed + remaining, 'detail': f'{remaining} item(s) appeared or were changed '
                                                                 f'meanwhile; another pass follows'}
            event = None
        else:
            upd = {'status': 'failed', 'finished_at': now,
                   'detail': f'{remaining} item(s) still reference the old key after {job.passes} passes'}
            event = 'vault_rotation_job_failed'
        Job.objects.filter(pk=job.pk).update(**upd)
        job.refresh_from_db()
        if event:
            _audit(job, event, f'Vault key job #{job.pk} {job.status}: {job.detail}'[:500], user=user,
                   success=job.status == 'complete', extra={'remaining': remaining})
    if job.status == 'complete' and job.kind in ('customer_kek', 'root_rewrap'):
        keys.clear_caches()
    return job


def run_job(job_id, *, max_seconds=None, max_batches=None, token=None, stale_seconds=STALE_SECONDS):
    """Run a started job until it finishes, is paused, or the budget ends.
    Returns the job, or None when another runner holds it."""
    Job = _job_model()
    token = token or _secrets.token_hex(16)
    if not _claim(job_id, token, stale_seconds):
        return None
    deadline = time.monotonic() + max_seconds if max_seconds else None
    batches = 0
    try:
        while True:
            job = Job.objects.get(pk=job_id)
            if job.claim_token != token:
                break
            if job.status == 'running':
                if run_batch(job, token):
                    _finish_pass(job, token)
                batches += 1
            elif job.status == 'verifying':
                _finish_pass(job, token)
            else:
                break
            if max_batches and batches >= max_batches:
                break
            if deadline and time.monotonic() >= deadline:
                break
    except ClaimLost:
        pass
    except (Exception, KeyboardInterrupt) as e:
        try:
            Job.objects.filter(pk=job_id, claim_token=token).update(detail=f'interrupted: {_err(e)}'[:300])
        finally:
            _release(job_id, token)
        raise
    _release(job_id, token)
    return Job.objects.get(pk=job_id)


def tick(max_seconds=TICK_SECONDS):
    """Scheduler entry point: advance every started, unfinished job within the
    budget. Pending jobs (not started by an administrator) are never touched."""
    Job = _job_model()
    deadline = time.monotonic() + max_seconds
    ran = []
    for job_id in Job.objects.filter(status__in=('running', 'verifying'), started_at__isnull=False).order_by(
            'pk').values_list('pk', flat=True):
        left = deadline - time.monotonic()
        if left <= 1:
            break
        job = run_job(job_id, max_seconds=left)
        if job is not None:
            ran.append(job)
    return ran


# ---------------------------------------------------------------------------
# retiring keys (never deleting them)
# ---------------------------------------------------------------------------

def _retire_audit(event, description, extra, user=None, request=None):
    from audit.vault_fields import require_security_audit
    require_security_audit(event, user=user, request=request, description=description,
                           object_type='vault_key', extra=dict(extra, event=event))


# Decryptability check before a key is retired (security audit 2026-12-15, item 4).
# The reference counts above prove that nothing *points at* the old key; these
# prove that what replaced it actually opens, with no cache, before the old key
# stops being usable. Values are opened in memory and discarded; nothing is
# logged or returned but counts.

def _check_customer_keys_open(rows):
    """Unwrap every given customer key with its root key (no cache)."""
    bad = 0
    for row in rows:
        try:
            keys._unwrap(keys._root_key(row.root_kid), row.wrapped_key,
                         keys._kek_aad(row.scope_label, row.version, row.root_kid), 'customer key')
        except EnvelopeError:
            bad += 1
    return bad


def _check_data_keys_open(rows):
    """Unwrap every given record key under its customer key (no cache)."""
    bad = 0
    kek_by_pk = {}
    for row in rows:
        ck = row.customer_key
        try:
            if ck.pk not in kek_by_pk:
                kek_by_pk[ck.pk] = keys._unwrap(keys._root_key(ck.root_kid), ck.wrapped_key,
                                                keys._kek_aad(ck.scope_label, ck.version, ck.root_kid),
                                                'customer key')
            keys._unwrap(kek_by_pk[ck.pk], row.wrapped_key,
                         keys._dek_aad(ck.scope_label, row.record_uuid, row.version, ck.version), 'record key')
        except EnvelopeError:
            bad += 1
    return bad


def _check_record_fields_open(record_uuid, *, exclude_version=None):
    """Open every v3 field of the entry without using `exclude_version`.
    Returns the number of fields that do not open."""
    model = _record_model_for_uuid(record_uuid)
    if model is None:
        return 0
    rec = model._base_manager.get(record_uuid=record_uuid)
    raw = _raw_columns(model, [rec.pk]).get(rec.pk, {})
    label = keys.scope_label(keys.scope_of(rec))
    keys.forget_record_keys(rec)
    bad = 0
    for column, purpose in _record_columns(model):
        value = raw.get(column)
        if not value or not is_v3(value):
            continue
        try:
            version, nonce, ct = envelope.decode(value)
            if version == exclude_version:
                bad += 1
                continue
            envelope.open_value(keys.data_key_for_read(rec, version), version, nonce, ct, label,
                                rec.record_uuid, purpose)
        except EnvelopeError:
            bad += 1
    keys.forget_record_keys(rec)
    return bad


def retire_root_kid(kid, *, user=None, label='', request=None):
    from vault.models_keystore import VaultRootKeyRef
    CK = _models()[4]
    Job = _job_model()
    ref = VaultRootKeyRef.objects.filter(kid=kid).first()
    if ref is None:
        raise RotationError(f'the database has no root key {kid}')
    if ref.status == 'retired':
        raise RotationError(f'root key {kid} is already retired')
    try:
        active = keystore.load().active()
    except keystore.KeystoreError as e:
        raise RotationError(str(e)) from None
    if active and active['kid'] == kid:
        raise RotationError(f'root key {kid} is the active key; rotate first')
    n = CK.objects.filter(root_kid=kid).count()
    if n:
        raise RotationError(f'{n} customer key(s) are still wrapped under {kid}; run a root key re-wrap job first')
    if not Job.objects.filter(kind='root_rewrap', status='complete', verified_at__isnull=False).exclude(
            new_kid=kid).exists():
        raise RotationError('no completed, verified root key re-wrap job proves that nothing uses this key')
    bad = _check_customer_keys_open(CK.objects.exclude(status='retired').exclude(root_kid=kid))
    if bad:
        raise RotationError(f'{bad} customer key(s) do not open under their current root key; '
                            f'{kid} stays usable')
    with transaction.atomic():
        if CK.objects.filter(root_kid=kid).exists():
            raise RotationError(f'a customer key was wrapped under {kid} meanwhile')
        VaultRootKeyRef.objects.filter(pk=ref.pk).update(status='retired')
        _retire_audit('vault_root_key_retire', f'Retired root key {kid} (it stays in the key file, decrypt-only)',
                      {'kid': kid, 'fingerprint': ref.fingerprint, 'by': (label or '')[:150]}, user, request)


def retire_customer_key(pk, *, user=None, label='', request=None):
    CK, DK = _models()[4:6]
    row = CK.objects.filter(pk=pk).first()
    if row is None:
        raise RotationError('no such customer key')
    if row.status == 'retired':
        raise RotationError('this customer key is already retired')
    if row.status == 'active':
        raise RotationError('this is the customer\'s active key; rotate the customer key first')
    n = DK.objects.filter(customer_key=row).count()
    if n:
        raise RotationError(f'{n} record key(s) are still wrapped under this customer key')
    scope_rows = CK.objects.filter(organization_id=row.organization_id, owner_user_id=row.owner_user_id)
    bad = _check_customer_keys_open(scope_rows.exclude(status='retired').exclude(pk=row.pk))
    bad += _check_data_keys_open(DK.objects.select_related('customer_key').filter(
        customer_key__in=scope_rows.exclude(pk=row.pk)).exclude(status='retired'))
    if bad:
        raise RotationError(f'{bad} key(s) of this customer do not open under the newer customer key; '
                            'this key stays usable')
    with transaction.atomic():
        if DK.objects.filter(customer_key=row).exists():
            raise RotationError('a record key was wrapped under this customer key meanwhile')
        CK.objects.filter(pk=row.pk).update(status='retired')
        _retire_audit('vault_customer_key_retire', f'Retired customer key {row.scope_label} v{row.version}',
                      {'customer_key_id': row.pk, 'scope': row.scope_label, 'version': row.version,
                       'by': (label or '')[:150]}, user, request)
    keys.clear_caches()


def _versions_in_use(record_uuid):
    model = _record_model_for_uuid(record_uuid)
    if model is None:
        return set()
    rec = model._base_manager.get(record_uuid=record_uuid)
    used = set()
    for column, _purpose in _record_columns(model):
        value = getattr(rec, column)
        if value and is_v3(value):
            used.add(envelope.decode(value)[0])
    return used


def retire_data_key(pk, *, user=None, label='', request=None):
    DK = _models()[5]
    row = DK.objects.filter(pk=pk).first()
    if row is None:
        raise RotationError('no such record key')
    if row.status == 'retired':
        raise RotationError('this record key is already retired')
    if row.status == 'active':
        raise RotationError('this is the entry\'s active record key; rotate the entry first')
    if row.version in _versions_in_use(row.record_uuid):
        raise RotationError('a field of the entry is still encrypted with this record key')
    bad = _check_record_fields_open(row.record_uuid, exclude_version=row.version)
    if bad:
        raise RotationError(f'{bad} field(s) of the entry do not open with its other record keys; '
                            'this key stays usable')
    with transaction.atomic():
        DK.objects.filter(pk=row.pk).update(status='retired')
        _retire_audit('vault_data_key_retire', f'Retired record key v{row.version} of entry {row.record_uuid}',
                      {'data_key_id': row.pk, 'record_uuid': str(row.record_uuid), 'version': row.version,
                       'by': (label or '')[:150]}, user, request)


# ---------------------------------------------------------------------------
# reporting
# ---------------------------------------------------------------------------

def progress(job):
    """Rate and ETA from the job's own timings (no values)."""
    rate = None
    eta = None
    if job.work_ms_total and job.processed:
        rate = job.processed / (job.work_ms_total / 1000.0)
        left = max(0, job.total - job.processed)
        eta = int(left / rate) if rate else None
    return {'percent': job.percent, 'rate_per_s': round(rate, 1) if rate else None, 'eta_seconds': eta}


def system_warnings():
    """A failed job, or a started one whose heartbeat stopped, is a warning."""
    Job = _job_model()
    out = []
    try:
        failed = Job.objects.filter(status='failed').count()
        stale = Job.objects.filter(status__in=('running', 'verifying'), heartbeat_at__lt=timezone.now()
                                   - timedelta(minutes=30)).count()
    except Exception:
        return out
    if failed:
        out.append({'id': f'vault_rotation_failed:{failed}', 'severity': 'warning', 'category': 'vault_keystore',
                    'title': 'A vault key rotation job failed',
                    'detail': f'{failed} job(s) stopped with items that kept their old encryption. Every item is '
                              f'still readable; review the job and resume it to retry.',
                    'action_url': '/vault/security/keys/', 'action_label': 'Vault keys', 'source_date': None})
    if stale:
        out.append({'id': f'vault_rotation_stale:{stale}', 'severity': 'warning', 'category': 'vault_keystore',
                    'title': 'A vault key rotation job is not advancing',
                    'detail': f'{stale} started job(s) have not advanced for 30 minutes. Check that the scheduler '
                              f'task "Vault Key Rotation Jobs" is enabled and running.',
                    'action_url': '/vault/security/keys/', 'action_label': 'Vault keys', 'source_date': None})
    return out
