"""High-security (client-side encrypted) vault entries: server side — roadmap 151.16 / 151.17 / 151.19.

The browser does every cryptographic operation (static/vault/hp/hpcrypto.js); this
module validates the *shape* of what the browser sends (formats, sizes, a real
P-256 public key, fingerprints, minimum key-derivation cost), checks who may do
what through ``vault.policy.decide()``, stores it, and audits it durably. It
never receives a passphrase, a private key in clear, an item key in clear or a
plaintext secret, and it has no code that could decrypt what it stores.

Operations (all audited with ``require_audit``; a failed audit write rolls the
change back):

* ``enrol`` / ``rewrap``     — a user's key pair; passphrase change; recovery opt-in.
* ``stage_protection`` / ``confirm_protection`` — protect an existing entry: the
  browser stores ciphertext (``pending``), fetches it back, decrypts and compares,
  then confirms; only then are the server-readable secret fields (and any
  metadata the user chose to protect, 151.17) cleared, in one transaction.
* ``create_protected``      — a new entry encrypted in the browser from the start.
* ``write`` (edit / re-key) — new ciphertext; re-keying replaces every wrap.
* ``share`` / ``unshare``   — wrap the item key to a recipient who may see the
  entry; removal keeps the record, clears the wrapped key, and flags the entry
  for re-keying and for rotation at the source.
* recovery (151.19): an install recovery key (public half only), and a reset of
  a user's private-key wrap made by whoever holds the recovery key.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import uuid

from django.db import transaction
from django.utils import timezone

from .models_hostproof import (
    FORMAT_ITEM, PBKDF2_MAX_ITERATIONS, PBKDF2_MIN_ITERATIONS, ProtectedSecret, ProtectedSecretKey,
    VaultRecoveryKey, VaultUserKeypair,
)

FORMAT_SEAL = 'cs0r-ecies-1'
MAX_CIPHERTEXT_BYTES = 64 * 1024
MAX_WRAPPED_PRIVATE_KEY_BYTES = 512
PROTECTABLE_METADATA = ('notes', 'username', 'url')
METADATA_INDEXED = ('username',)  # of PROTECTABLE_METADATA, those with a 151.17 blind index
SECRET_FIELDS_CLEARED = {'encrypted_password': '', 'encrypted_notes': '', 'otp_secret': '', 'license_key': ''}


class HostProofError(Exception):
    """A request the server refuses (bad shape, wrong state, not allowed). The
    message is a public sentence; it never contains submitted values."""

    def __init__(self, message, status=400, code='invalid'):
        super().__init__(message)
        self.status = status
        self.code = code


# --- validation -------------------------------------------------------------------

def _b64(value, *, field, min_len=1, max_len=MAX_CIPHERTEXT_BYTES, exact=None) -> bytes:
    if not isinstance(value, str) or not value:
        raise HostProofError(f'{field} is missing.')
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise HostProofError(f'{field} is not base64.') from None
    if exact is not None and len(raw) != exact:
        raise HostProofError(f'{field} has the wrong length.')
    if not (min_len <= len(raw) <= max_len):
        raise HostProofError(f'{field} has the wrong length.')
    return raw


def fingerprint_of(spki_b64: str) -> str:
    return hashlib.sha256(base64.b64decode(spki_b64)).hexdigest()


def validate_public_key(spki_b64, fingerprint=None, *, field='public_key') -> str:
    """A real P-256 SubjectPublicKeyInfo; returns its fingerprint (and checks the
    one the browser computed)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_der_public_key
    raw = _b64(spki_b64, field=field, min_len=60, max_len=200)
    try:
        key = load_der_public_key(raw)
    except Exception:  # noqa: BLE001 - any parse failure is a refusal
        raise HostProofError(f'{field} is not a public key.') from None
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise HostProofError(f'{field} must be an ECDH P-256 key.')
    fp = hashlib.sha256(raw).hexdigest()
    if fingerprint is not None and fingerprint != fp:
        raise HostProofError(f'{field} does not match its fingerprint.')
    return fp


def validate_sealed(value, *, field='wrapped_key', max_ct=256):
    """An ECIES envelope as hpcrypto.seal() writes it (shape only)."""
    if not isinstance(value, str) or len(value) > 4096:
        raise HostProofError(f'{field} is missing or too long.')
    try:
        box = json.loads(value)
    except ValueError:
        raise HostProofError(f'{field} is not a sealed key.') from None
    if not isinstance(box, dict) or box.get('v') != FORMAT_SEAL or set(box) != {'v', 'epk', 'iv', 'ct'}:
        raise HostProofError(f'{field} is not a sealed key.')
    validate_public_key(box['epk'], field=f'{field} (ephemeral key)')
    _b64(box['iv'], field=f'{field} (iv)', exact=12)
    _b64(box['ct'], field=f'{field} (ciphertext)', min_len=17, max_len=max_ct)
    return value


def validate_kdf(data):
    try:
        iterations = int(data.get('kdf_iterations'))
    except (TypeError, ValueError):
        raise HostProofError('kdf_iterations is missing.') from None
    if data.get('kdf', 'PBKDF2-SHA256') != 'PBKDF2-SHA256':
        raise HostProofError('Unsupported key derivation.')
    if not (PBKDF2_MIN_ITERATIONS <= iterations <= PBKDF2_MAX_ITERATIONS):
        raise HostProofError(f'Key derivation needs at least {PBKDF2_MIN_ITERATIONS} iterations.')
    _b64(data.get('kdf_salt'), field='kdf_salt', min_len=16, max_len=32)
    _b64(data.get('wrap_iv'), field='wrap_iv', exact=12)
    # PKCS#8 of a P-256 key is ~138 bytes; plus the 16-byte GCM tag.
    _b64(data.get('wrapped_private_key'), field='wrapped_private_key', min_len=100,
         max_len=MAX_WRAPPED_PRIVATE_KEY_BYTES)
    return iterations


def validate_item(data):
    if data.get('format', FORMAT_ITEM) != FORMAT_ITEM:
        raise HostProofError('Unsupported item format.')
    _b64(data.get('iv'), field='iv', exact=12)
    _b64(data.get('ciphertext'), field='ciphertext', min_len=17)
    try:
        version = int(data.get('item_key_version'))
    except (TypeError, ValueError):
        raise HostProofError('item_key_version is missing.') from None
    if version < 1:
        raise HostProofError('item_key_version must be positive.')
    meta = data.get('protected_metadata') or []
    if not isinstance(meta, list) or any(m not in PROTECTABLE_METADATA for m in meta):
        raise HostProofError('protected_metadata may only name notes, username and url.')
    return version, sorted(set(meta))


# --- audit -------------------------------------------------------------------------

def _audit(operation, request, *, user, description, organization=None, password=None, extra=None,
           action='update'):
    """Durable audit row (raises AuditUnavailable). Never carries a key, a
    ciphertext or a fingerprint-free secret — ids, versions and counts only."""
    from audit.guard import require_audit
    data = {'channel': 'web', 'event_class': 'vault', 'host_proof': True}
    if password is not None:
        data['record_uuid'] = str(password.record_uuid)
        organization = organization or password.organization
    data.update(extra or {})
    return require_audit(
        operation, request=request, user=user, action=action, organization=organization,
        object_type='password' if password is not None else 'vault_hp_key',
        object_id=password.pk if password is not None else user.pk,
        object_repr=((password.title if password is not None else user.get_username()) or '')[:255],
        description=description, extra_data=data)


# --- key pairs ---------------------------------------------------------------------

def active_keypair(user):
    return VaultUserKeypair.objects.filter(user=user, status='active').order_by('-version').first()


def active_recovery_key():
    return VaultRecoveryKey.objects.filter(status='active').order_by('-version').first()


def _apply_recovery_wrap(keypair, data):
    """Optional recovery opt-in: the private key sealed to the active recovery key."""
    wrap = data.get('recovery_wrapped_private_key')
    if not wrap:
        return False
    recovery = active_recovery_key()
    if recovery is None or str(data.get('recovery_key_fingerprint')) != recovery.fingerprint:
        raise HostProofError('The recovery key changed; reload the page.', status=409, code='recovery_key_changed')
    keypair.recovery_wrapped_private_key = validate_sealed(wrap, field='recovery_wrapped_private_key', max_ct=400)
    keypair.recovery_key = recovery
    return True


def enrol(request, data):
    """Store a new key pair for request.user. Replacing an existing one needs a
    fresh identity confirmation; the old pair is kept as superseded (its item
    keys stay recoverable with the recovery key, never readable by the server)."""
    from .disclosure import step_up_satisfied
    user = request.user
    fp = validate_public_key(data.get('public_key'), data.get('fingerprint'))
    iterations = validate_kdf(data)
    if not data.get('recovery_wrapped_private_key') and data.get('acknowledge_loss') is not True:
        raise HostProofError('Confirm that losing the passphrase without a recovery key means losing the data.',
                             code='acknowledge_loss')
    with transaction.atomic():
        current = list(VaultUserKeypair.objects.select_for_update().filter(user=user, status='active'))
        if current and not step_up_satisfied(request):
            raise HostProofError('Confirm your identity to replace your vault key.', status=403,
                                 code='step_up_required')
        # An unfinished key-pair rotation (151.19) is abandoned by a new enrolment.
        VaultUserKeypair.objects.filter(user=user, status='pending').delete()
        latest = VaultUserKeypair.objects.filter(user=user).order_by('-version').first()
        version = (latest.version + 1) if latest else 1
        if int(data.get('version') or 0) != version:
            raise HostProofError('Key version mismatch; reload the page.', status=409, code='version_mismatch')
        now = timezone.now()
        for old in current:
            old.status, old.superseded_at = 'superseded', now
            old.save(update_fields=['status', 'superseded_at', 'updated_at'])
        keypair = VaultUserKeypair(
            user=user, version=version, public_key=data['public_key'], fingerprint=fp, kdf='PBKDF2-SHA256',
            kdf_iterations=iterations, kdf_salt=data['kdf_salt'], wrapped_private_key=data['wrapped_private_key'],
            wrap_iv=data['wrap_iv'])
        recovery = _apply_recovery_wrap(keypair, data)
        keypair.save()
        _audit('vault_hp_enrol', request, user=user, action='create',
               description=f'High-security vault key v{version} enrolled'
                           + (' (replacing the previous key)' if current else ''),
               extra={'keypair_version': version, 'replaced': [k.version for k in current],
                      'recovery_opt_in': recovery, 'kdf_iterations': iterations})
    return keypair


def _apply_rewrap_changes(keypair, data):
    """Apply a new passphrase wrap and/or recovery opt-in / opt-out to ``keypair`` (unsaved); what changed."""
    changed = []
    if data.get('wrapped_private_key'):
        keypair.kdf_iterations = validate_kdf(data)
        keypair.kdf_salt, keypair.wrap_iv = data['kdf_salt'], data['wrap_iv']
        keypair.wrapped_private_key = data['wrapped_private_key']
        keypair.must_change_passphrase = False
        changed.append('passphrase')
    if data.get('recovery_wrapped_private_key'):
        _apply_recovery_wrap(keypair, data)
        changed.append('recovery_opt_in')
    elif data.get('recovery_opt_out') is True:
        keypair.recovery_wrapped_private_key, keypair.recovery_key = '', None
        changed.append('recovery_opt_out')
    return changed


def _require_kit_sets_passphrase(keypair, changed):
    if 'passphrase' not in changed or not keypair.kit_id:
        raise HostProofError('A recovery kit sets a new passphrase.', code='kit_requires_passphrase')


def rewrap(request, data):
    """Change the passphrase wrap of the active key pair (same key pair), and/or
    add or remove the recovery opt-in. A recovery reset is finished here.

    ``via_kit`` (151.19): the browser opened the key with the user's personal
    recovery kit because the passphrase was forgotten; that needs a confirmed
    identity (the account password and second factor) and is audited."""
    from .disclosure import step_up_satisfied
    user = request.user
    via_kit = data.get('via_kit') is True
    if via_kit and not step_up_satisfied(request):
        raise HostProofError('Confirm your identity to use your recovery kit.', status=403,
                             code='step_up_required')
    with transaction.atomic():
        keypair = VaultUserKeypair.objects.select_for_update().filter(user=user, status='active').first()
        if keypair is None:
            raise HostProofError('You have no high-security vault key yet.', status=404, code='not_enrolled')
        if int(data.get('version') or 0) != keypair.version:
            raise HostProofError('Key version mismatch; reload the page.', status=409, code='version_mismatch')
        changed = _apply_rewrap_changes(keypair, data)
        if not changed:
            raise HostProofError('Nothing to change.')
        if via_kit:
            _require_kit_sets_passphrase(keypair, changed)
            changed.append('via_recovery_kit')
        keypair.save()
        _audit('vault_hp_kit_used' if via_kit else 'vault_hp_rewrap', request, user=user,
               description='High-security vault key: ' + ', '.join(changed),
               extra={'keypair_version': keypair.version, 'changed': changed})
    return keypair


def keypair_public(keypair):
    return {'user_id': keypair.user_id, 'version': keypair.version, 'public_key': keypair.public_key,
            'fingerprint': keypair.fingerprint}


def keypair_private_record(keypair):
    """What the owner's browser needs to unlock (still encrypted)."""
    recovery = keypair.recovery_key
    return {**keypair_public(keypair), 'kdf': keypair.kdf, 'kdf_iterations': keypair.kdf_iterations,
            'kdf_salt': keypair.kdf_salt, 'wrapped_private_key': keypair.wrapped_private_key,
            'wrap_iv': keypair.wrap_iv, 'must_change_passphrase': keypair.must_change_passphrase,
            'recovery_opt_in': bool(keypair.recovery_wrapped_private_key),
            'recovery_key_fingerprint': recovery.fingerprint if recovery else None,
            # 151.19 personal recovery kit (still encrypted, under the code the user keeps).
            'has_kit': bool(keypair.kit_id), 'kit_id': keypair.kit_id,
            'kit_wrapped_private_key': keypair.kit_wrapped_private_key, 'kit_wrap_iv': keypair.kit_wrap_iv,
            'kit_created_at': keypair.kit_created_at.isoformat() if keypair.kit_created_at else None}


# --- entries -----------------------------------------------------------------------

def _decide(request, action, password, **kwargs):
    from .policy import AccessRequest, audit_denial, decide
    access = AccessRequest(user=request.user, request=request, channel='web', action=action,
                           credential=password, **kwargs)
    decision = decide(access)
    if not decision.allowed:
        audit_denial(access, decision)
    return access, decision


def may_receive(user, password) -> bool:
    """A recipient must be able to open the entry themselves (hp_fetch reach in
    the entry's own customer, active account, not a portal user)."""
    from .policy import AccessRequest, reach_allowed
    if password.is_personal and password.personal_owner_id != user.pk:
        return False
    return reach_allowed(AccessRequest(user=user, request=None, channel='web', action='hp_fetch',
                                       credential=password))


def _validated_wraps(password, wraps, version, *, require_user):
    """[(recipient keypair, wrapped key)] — each to a user with an active key
    pair whose fingerprint the browser used, who may see the entry."""
    if not isinstance(wraps, list) or not wraps or len(wraps) > 200:
        raise HostProofError('At least one wrapped key is required.')
    out, seen = [], set()
    for w in wraps:
        if not isinstance(w, dict):
            raise HostProofError('Malformed wrapped key.')
        try:
            uid = int(w.get('user_id'))
        except (TypeError, ValueError):
            raise HostProofError('Malformed wrapped key.') from None
        if uid in seen:
            raise HostProofError('A recipient is listed twice.')
        seen.add(uid)
        keypair = VaultUserKeypair.objects.select_related('user').filter(user_id=uid, status='active').first()
        if keypair is None:
            raise HostProofError('A recipient has no high-security vault key.', code='recipient_not_enrolled')
        if w.get('fingerprint') != keypair.fingerprint:
            raise HostProofError("A recipient's key changed; reload and verify the fingerprint.", status=409,
                                 code='recipient_key_changed')
        if not keypair.user.is_active or not may_receive(keypair.user, password):
            raise HostProofError('A recipient cannot see this entry.', status=403, code='recipient_not_allowed')
        out.append((keypair, validate_sealed(w.get('wrapped_key'))))
    if require_user is not None and require_user.pk not in seen:
        raise HostProofError('Wrap the item key to yourself too.', code='self_wrap_required')
    return out


def _store_wraps(secret, wraps, version, user):
    ProtectedSecretKey.objects.bulk_create([
        ProtectedSecretKey(secret=secret, recipient_id=kp.user_id, keypair=kp, item_key_version=version,
                           wrapped_key=wrapped, wrapped_by=user)
        for kp, wrapped in wraps])


def current_key_for(user, secret):
    return (ProtectedSecretKey.objects
            .filter(secret=secret, recipient=user, item_key_version=secret.item_key_version,
                    revoked_at__isnull=True, keypair__status='active')
            .exclude(wrapped_key='').select_related('keypair').first())


def _require_holder(user, secret):
    if current_key_for(user, secret) is None:
        raise HostProofError('You do not hold a key for this entry.', status=403, code='no_wrapped_key')


def stage_protection(request, password, data):
    """Step 1 of protecting an existing entry: store the browser's ciphertext
    as pending. Nothing server-readable is cleared yet."""
    access, decision = _decide(request, 'hp_write', password)
    if not decision.allowed:
        raise HostProofError(decision.reason, status=decision.status, code=decision.code)
    if password.protection == 'host_proof':
        raise HostProofError('This entry is already protected.', status=409, code='already_protected')
    version, meta = validate_item(data)
    if version != 1:
        raise HostProofError('A new protection starts at item key version 1.')
    with transaction.atomic():
        wraps = _validated_wraps(password, data.get('wraps'), version, require_user=request.user)
        ProtectedSecret.objects.filter(password=password, status='pending').delete()
        secret = ProtectedSecret.objects.create(
            password=password, status='pending', item_key_version=1, ciphertext=data['ciphertext'],
            iv=data['iv'], protected_metadata=meta, created_by=request.user, updated_by=request.user)
        _store_wraps(secret, wraps, 1, request.user)
        _audit('vault_hp_protect_staged', request, user=request.user, password=password,
               description=f"High-security protection of '{password.title}' staged (pending verification)",
               extra={'recipients': sorted(kp.user_id for kp, _ in wraps), 'protected_metadata': meta})
    return secret


def _purge_server_readable_copies(password):
    """Old server-decryptable copies of the secret kept for rollback (151.18)."""
    from .models_rotation import VaultLegacyCiphertext
    deleted, _ = VaultLegacyCiphertext.objects.filter(record_uuid=password.record_uuid).delete()
    return deleted


def confirm_protection(request, password, data):
    """Step 2: the browser decrypted what it stored and it matched. Clear every
    server-readable secret field (and the protected metadata) in one
    transaction and mark the entry high-security."""
    access, decision = _decide(request, 'hp_write', password)
    if not decision.allowed:
        raise HostProofError(decision.reason, status=decision.status, code=decision.code)
    if data.get('verified') is not True:
        raise HostProofError('The browser has to verify the stored ciphertext first.', code='not_verified')
    from .models import Password
    with transaction.atomic():
        secret = ProtectedSecret.objects.select_for_update().filter(password=password, status='pending').first()
        if secret is None:
            raise HostProofError('Nothing is pending for this entry.', status=409, code='not_pending')
        _require_holder(request.user, secret)
        if (data.get('ciphertext_sha256') or '') != hashlib.sha256(secret.ciphertext.encode()).hexdigest():
            raise HostProofError('The verified ciphertext is not the stored one.', status=409, code='mismatch')
        fields = dict(SECRET_FIELDS_CLEARED, protection='host_proof')
        for name in secret.protected_metadata:
            fields[name] = ''
            if name in METADATA_INDEXED:
                fields[f'{name}_bidx'] = ''  # 151.17: no index of a value the server no longer holds
        Password.objects.filter(pk=password.pk).update(**fields)
        purged = _purge_server_readable_copies(password)
        secret.status, secret.protected_at = 'active', timezone.now()
        secret.save(update_fields=['status', 'protected_at', 'updated_at'])
        _audit('vault_hp_protect', request, user=request.user, password=password,
               description=f"'{password.title}' is now client-side protected (high-security mode)",
               extra={'protected_metadata': secret.protected_metadata, 'legacy_copies_removed': purged})
    password.refresh_from_db()
    return secret


def create_protected(request, organization, data):
    """A new high-security entry, encrypted in the browser from the start. The
    record UUID is chosen by the browser (it is bound into the ciphertext)."""
    from .models import Password
    from .policy import AccessRequest, audit_denial, decide
    access = AccessRequest(user=request.user, request=request, channel='web', action='create',
                           organization_id=organization.pk)
    decision = decide(access)
    if not decision.allowed:
        audit_denial(access, decision)
        raise HostProofError(decision.reason, status=decision.status, code=decision.code)
    try:
        record_uuid = uuid.UUID(str(data.get('record_uuid')))
    except ValueError:
        raise HostProofError('record_uuid is missing.') from None
    title = (data.get('title') or '').strip()
    if not title or len(title) > 255:
        raise HostProofError('A title is required (255 characters at most).')
    version, meta = validate_item(data)
    if version != 1:
        raise HostProofError('A new entry starts at item key version 1.')
    password_type = data.get('password_type') or 'website'
    if password_type not in dict(Password.PASSWORD_TYPES):
        raise HostProofError('Unknown entry type.')
    plain = {}
    for name in PROTECTABLE_METADATA:
        value = (data.get(name) or '').strip()
        if name in meta and value:
            raise HostProofError(f'{name} is protected: send it inside the ciphertext only.')
        plain[name] = value[:2000 if name == 'url' else 255] if name != 'notes' else value[:20000]
    with transaction.atomic():
        if Password._base_manager.filter(record_uuid=record_uuid).exists():
            raise HostProofError('record_uuid is taken; reload the page.', status=409, code='uuid_taken')
        password = Password(organization=organization, title=title, password_type=password_type,
                            encrypted_password='', protection='host_proof', created_by=request.user,
                            last_modified_by=request.user, **plain)
        password.record_uuid = record_uuid
        password.save()
        wraps = _validated_wraps(password, data.get('wraps'), 1, require_user=request.user)
        secret = ProtectedSecret.objects.create(
            password=password, status='active', item_key_version=1, ciphertext=data['ciphertext'],
            iv=data['iv'], protected_metadata=meta, created_by=request.user, updated_by=request.user,
            protected_at=timezone.now())
        _store_wraps(secret, wraps, 1, request.user)
        _audit('vault_hp_create', request, user=request.user, password=password, action='create',
               description=f"High-security entry '{title}' created (client-side encrypted)",
               extra={'recipients': sorted(kp.user_id for kp, _ in wraps), 'protected_metadata': meta})
    return password


# 117.143 (owner decision 2026-12-16): opening a high-security entry has the
# same hard per-user limit as the server-side reveal (vault.views.password_reveal,
# django-ratelimit, key 'user', 30 per hour), on its own counter so the two
# limits do not eat into each other. Only attempts the policy allows are counted
# (the check runs inside disclose() after decide() and before the approval is
# claimed): a refused attempt (no permission, approval missing, step-up needed,
# no wrapped key) discloses and spends nothing, is already audited as a denial
# and fed to suspicious-access detection, and counting it would let a denied
# user lock themselves out without ever opening anything. An attempt that is
# counted but then fails (audit outage, lost approval race) discloses nothing
# either; it stays counted, which only errs toward the limit.
HP_FETCH_RATE = '30/h'
HP_FETCH_RATE_GROUP = 'vault.hp_fetch'
HP_FETCH_RATE_MESSAGE = ('Rate limit reached: you can open at most 30 high-security entries per hour. '
                         'Nothing was opened and no approval was used. Try again later.')


class FetchRateLimited(HostProofError):
    def __init__(self):
        super().__init__(HP_FETCH_RATE_MESSAGE, status=429, code='rate_limited')


def _fetch_rate_limit(request):
    from django_ratelimit.core import is_ratelimited
    if is_ratelimited(request, group=HP_FETCH_RATE_GROUP, key='user', rate=HP_FETCH_RATE, increment=True):
        raise FetchRateLimited()


def _audit_fetch_rate_limited(request, password):
    """The refusal is recorded; a failed audit write is reported (health) but
    does not turn the refusal into a different answer."""
    from audit.guard import AuditUnavailable
    try:
        _audit('vault_hp_fetch_rate_limited', request, user=request.user, password=password,
               action='hp_fetch_rate_limited',
               description=(f"High-security entry '{password.title}' not opened: rate limit "
                            f"exceeded ({HP_FETCH_RATE.replace('/h', ' per hour')})"),
               extra={'rate': HP_FETCH_RATE, 'outcome': 'rate_limited'})
    except AuditUnavailable:
        pass


def fetch(request, password):
    """Ciphertext plus the caller's own wrapped key, through disclose() (policy,
    approvals, durable audit, detection counters): hp_fetch is a disclosure."""
    from .disclosure import disclose
    from .policy import AccessRequest
    secret = ProtectedSecret.objects.filter(password=password).first()
    if secret is None:
        raise HostProofError('This entry has no client-side ciphertext.', status=404, code='not_protected')
    access = AccessRequest(user=request.user, request=request, channel='web', action='hp_fetch',
                           credential=password)
    key = current_key_for(request.user, secret)
    if key is None:
        _decide(request, 'hp_fetch', password)  # audits a policy refusal, if any
        raise HostProofError('You do not hold a key for this entry. Ask someone who does to share it.',
                             status=403, code='no_wrapped_key')

    def _read():
        return {
            'record_uuid': str(password.record_uuid), 'organization_id': password.organization_id,
            'status': secret.status, 'format': secret.format, 'item_key_version': secret.item_key_version,
            'ciphertext': secret.ciphertext, 'iv': secret.iv, 'protected_metadata': secret.protected_metadata,
            'wrapped_key': key.wrapped_key, 'keypair_version': key.keypair.version,
            'rekey_required': secret.rekey_required, 'rotate_at_source': secret.rotate_at_source,
        }
    try:
        return disclose(request, password, channel='web', field='host_proof', action='hp_fetch',
                        description=f"High-security entry '{password.title}' opened (ciphertext delivered)",
                        reveal=_read, access=access, extra={'host_proof': True},
                        limit=lambda: _fetch_rate_limit(request))
    except FetchRateLimited:
        # disclose() rolled back: nothing audited as a disclosure, no approval
        # claimed, nothing read. Record the refusal outside that transaction.
        _audit_fetch_rate_limited(request, password)
        raise


def write(request, password, data):
    """New ciphertext for a protected entry. With ``rekey`` the item key
    version goes up by one and ``wraps`` replaces every recipient's key."""
    access, decision = _decide(request, 'hp_write', password)
    if not decision.allowed:
        raise HostProofError(decision.reason, status=decision.status, code=decision.code)
    version, meta = validate_item(data)
    with transaction.atomic():
        secret = ProtectedSecret.objects.select_for_update().filter(password=password, status='active').first()
        if secret is None or password.protection != 'host_proof':
            raise HostProofError('This entry is not client-side protected.', status=409, code='not_protected')
        _require_holder(request.user, secret)
        rekey = bool(data.get('rekey'))
        if rekey:
            if version != secret.item_key_version + 1:
                raise HostProofError('Re-keying moves to the next item key version.', status=409,
                                     code='version_mismatch')
            wraps = _validated_wraps(password, data.get('wraps'), version, require_user=request.user)
        elif version != secret.item_key_version:
            raise HostProofError('Item key version mismatch; reload the page.', status=409, code='version_mismatch')
        newly_protected = [m for m in meta if m not in secret.protected_metadata]
        secret.ciphertext, secret.iv, secret.updated_by = data['ciphertext'], data['iv'], request.user
        secret.protected_metadata = meta
        extra = {'item_key_version': version, 'rekey': rekey, 'protected_metadata': meta}
        if rekey:
            old_version = secret.item_key_version
            superseded = ProtectedSecretKey.objects.filter(secret=secret, item_key_version=old_version,
                                                           revoked_at__isnull=True)
            superseded.update(wrapped_key='')  # the old item key no longer opens anything current
            secret.item_key_version = version
            secret.rekey_required = False
            _store_wraps(secret, wraps, version, request.user)
            extra['recipients'] = sorted(kp.user_id for kp, _ in wraps)
        secret.save()
        if newly_protected:
            from .models import Password
            cleared = {m: '' for m in newly_protected}
            cleared.update({f'{m}_bidx': '' for m in newly_protected if m in METADATA_INDEXED})
            Password.objects.filter(pk=password.pk).update(**cleared)
        _audit('vault_hp_write', request, user=request.user, password=password,
               description=(f"High-security entry '{password.title}' "
                            + ('re-keyed' if rekey else 'updated') + ' (client-side encrypted)'),
               extra=extra)
    return secret


def share(request, password, data):
    """Give one more person the item key (wrapped in the sharer's browser)."""
    access, decision = _decide(request, 'share', password)
    if not decision.allowed:
        raise HostProofError(decision.reason, status=decision.status, code=decision.code)
    with transaction.atomic():
        secret = ProtectedSecret.objects.select_for_update().filter(password=password, status='active').first()
        if secret is None:
            raise HostProofError('This entry is not client-side protected.', status=409, code='not_protected')
        _require_holder(request.user, secret)
        if secret.rekey_required:
            raise HostProofError('Re-key this entry before sharing it again.', status=409, code='rekey_required')
        wraps = _validated_wraps(password, [data.get('wrap') or {}], secret.item_key_version, require_user=None)
        keypair, _ = wraps[0]
        if keypair.user_id == request.user.pk or current_key_for(keypair.user, secret) is not None:
            raise HostProofError('That person already holds a key.', status=409, code='already_shared')
        _store_wraps(secret, wraps, secret.item_key_version, request.user)
        _audit('vault_hp_share', request, user=request.user, password=password,
               description=f"High-security entry '{password.title}' shared with user {keypair.user_id}",
               extra={'recipient_id': keypair.user_id, 'recipient_fingerprint': keypair.fingerprint,
                      'item_key_version': secret.item_key_version})
    return keypair


def unshare(request, password, data):
    """Remove a recipient: the server stops delivering their key at once (the
    row stays as the record, its sealed key cleared); the entry is flagged for
    re-keying by a remaining holder and for rotation at the source."""
    access, decision = _decide(request, 'unshare', password)
    if not decision.allowed:
        raise HostProofError(decision.reason, status=decision.status, code=decision.code)
    try:
        uid = int(data.get('user_id'))
    except (TypeError, ValueError):
        raise HostProofError('user_id is missing.') from None
    with transaction.atomic():
        secret = ProtectedSecret.objects.select_for_update().filter(password=password, status='active').first()
        if secret is None:
            raise HostProofError('This entry is not client-side protected.', status=409, code='not_protected')
        live = ProtectedSecretKey.objects.filter(secret=secret, revoked_at__isnull=True).exclude(wrapped_key='')
        if not live.filter(recipient_id=uid).exists():
            raise HostProofError('That person holds no key.', status=404, code='not_shared')
        if not live.exclude(recipient_id=uid).exists():
            raise HostProofError('The last key holder cannot be removed.', status=409, code='last_holder')
        now = timezone.now()
        revoked = ProtectedSecretKey.objects.filter(secret=secret, recipient_id=uid, revoked_at__isnull=True) \
            .update(revoked_at=now, revoked_by=request.user, wrapped_key='')
        secret.rekey_required = True
        secret.rotate_at_source = True
        secret.save(update_fields=['rekey_required', 'rotate_at_source', 'updated_at'])
        _audit('vault_hp_unshare', request, user=request.user, password=password, action='delete',
               description=(f"High-security entry '{password.title}': access of user {uid} removed; "
                            're-key required, rotate at the source'),
               extra={'recipient_id': uid, 'revoked_rows': revoked, 'item_key_version': secret.item_key_version})
    return secret


def recipients(password, secret=None):
    """Current and possible recipients (public data only)."""
    if secret is None and password.pk is not None:
        secret = ProtectedSecret.objects.filter(password=password).first()
    holders = {}
    if secret is not None:
        for k in (ProtectedSecretKey.objects.filter(secret=secret, item_key_version=secret.item_key_version)
                  .select_related('recipient')):
            holders[k.recipient_id] = {'revoked': k.revoked_at is not None or not k.wrapped_key}
    out = []
    keypairs = (VaultUserKeypair.objects.filter(status='active', user__is_active=True)
                .select_related('user').order_by('user__username'))
    for kp in keypairs:
        if kp.user_id not in holders and not may_receive(kp.user, password):
            continue
        out.append({**keypair_public(kp), 'name': kp.user.get_full_name() or kp.user.get_username(),
                    'holds_key': kp.user_id in holders and not holders[kp.user_id]['revoked'],
                    'revoked': holders.get(kp.user_id, {}).get('revoked', False)})
    return out


# --- recovery (151.19) -------------------------------------------------------------------

def _require_recovery_admin(request):
    from .disclosure import step_up_satisfied
    from .policy_state import can_admin_vault_security
    if not can_admin_vault_security(request.user, None):
        raise HostProofError('Only an install-wide vault security administrator can manage recovery.',
                             status=403, code='permission_denied')
    if not step_up_satisfied(request):
        raise HostProofError('Confirm your identity first.', status=403, code='step_up_required')


def _require_recovery_acknowledged(data, split):
    if split:
        if data.get('custodians_informed') is not True:
            raise HostProofError('Confirm that every custodian knows they hold a share.', code='acknowledge')
    elif data.get('stored_offline') is not True:
        raise HostProofError('Confirm that the recovery key file is stored offline.', code='acknowledge')


def create_recovery_key(request, data):
    """A new install recovery key (public half). ``mode='split'`` (151.19): its
    private half was split in the browser into Shamir shares sealed to
    custodians (``shares``, ``threshold``, ``share_count``); otherwise it was
    downloaded once as a passphrase-protected file."""
    from . import hostproof_keys
    _require_recovery_admin(request)
    fp = validate_public_key(data.get('public_key'), data.get('fingerprint'))
    split = data.get('mode') == 'split'
    _require_recovery_acknowledged(data, split)
    with transaction.atomic():
        latest = VaultRecoveryKey.objects.select_for_update().order_by('-version').first()
        version = (latest.version + 1) if latest else 1
        if int(data.get('version') or 0) != version:
            raise HostProofError('Recovery key version mismatch; reload the page.', status=409,
                                 code='version_mismatch')
        now = timezone.now()
        retired = list(VaultRecoveryKey.objects.filter(status='active').values_list('version', flat=True))
        VaultRecoveryKey.objects.filter(status='active').update(status='retired', retired_at=now,
                                                                retired_by=request.user)
        shares, threshold, count = (hostproof_keys.validate_split(data, version, fp) if split
                                    else ([], None, None))
        key = VaultRecoveryKey.objects.create(version=version, public_key=data['public_key'], fingerprint=fp,
                                              label=(data.get('label') or '')[:120], created_by=request.user,
                                              threshold=threshold, share_count=count)
        hostproof_keys.store_split(key, shares)
        _audit('vault_hp_recovery_key', request, user=request.user, action='create',
               description=(f'High-security vault recovery key v{version} created'
                            + (f', split {threshold} of {count} among custodians' if split else '')),
               extra={'recovery_key_version': version, 'retired_versions': retired,
                      'recovery_key_fingerprint': fp, 'mode': 'split' if split else 'file',
                      'threshold': threshold, 'share_count': count,
                      'custodians': sorted(kp.user_id for kp, _i, _s in shares)})
    return key


def retire_recovery_key(request):
    _require_recovery_admin(request)
    with transaction.atomic():
        versions = list(VaultRecoveryKey.objects.filter(status='active').values_list('version', flat=True))
        if not versions:
            raise HostProofError('No recovery key is active.', status=404, code='no_recovery_key')
        VaultRecoveryKey.objects.filter(status='active').update(status='retired', retired_at=timezone.now(),
                                                                retired_by=request.user)
        _audit('vault_hp_recovery_key_retired', request, user=request.user,
               description='High-security vault recovery key retired (no new recovery opt-ins)',
               extra={'retired_versions': versions})


def recovery_wrap_for(request, user_id):
    """The sealed private key of one user, for the recovery custodian's browser."""
    from . import hostproof_keys
    _require_recovery_admin(request)
    if int(user_id) == request.user.pk:
        raise HostProofError('Recovering your own key needs a second administrator.', status=403,
                             code='self_recovery')
    keypair = (VaultUserKeypair.objects.select_related('recovery_key', 'user')
               .filter(user_id=user_id, status='active').first())
    if keypair is None or not keypair.recovery_wrapped_private_key or keypair.recovery_key is None:
        raise HostProofError('That user has not opted in to recovery; their high-security entries cannot be '
                             'recovered.', status=404, code='no_recovery_wrap')
    hostproof_keys.require_split_request(request, int(user_id))  # 151.19: M-of-N keys need released shares
    with transaction.atomic():
        _audit('vault_hp_recovery_read', request, user=request.user, action='read',
               description=f'Recovery wrap of user {user_id} delivered to the recovery custodian',
               extra={'target_user_id': user_id, 'keypair_version': keypair.version,
                      'recovery_key_version': keypair.recovery_key.version})
    return {**keypair_public(keypair), 'recovery_wrapped_private_key': keypair.recovery_wrapped_private_key,
            'recovery_key': {'version': keypair.recovery_key.version,
                             'public_key': keypair.recovery_key.public_key,
                             'fingerprint': keypair.recovery_key.fingerprint}}


def recovery_reset(request, user_id, data):
    """Store the private key re-wrapped (in the custodian's browser) under a
    one-time passphrase; the user must choose a new passphrase on next unlock."""
    _require_recovery_admin(request)
    if int(user_id) == request.user.pk:
        raise HostProofError('Recovering your own key needs a second administrator.', status=403,
                             code='self_recovery')
    from . import hostproof_keys
    iterations = validate_kdf(data)
    with transaction.atomic():
        keypair = VaultUserKeypair.objects.select_for_update().filter(user_id=user_id, status='active').first()
        if keypair is None or not keypair.recovery_wrapped_private_key:
            raise HostProofError('That user has not opted in to recovery.', status=404, code='no_recovery_wrap')
        split_request = hostproof_keys.require_split_request(request, int(user_id))
        if int(data.get('version') or 0) != keypair.version:
            raise HostProofError('Key version mismatch; reload the page.', status=409, code='version_mismatch')
        keypair.kdf_iterations, keypair.kdf_salt = iterations, data['kdf_salt']
        keypair.wrap_iv, keypair.wrapped_private_key = data['wrap_iv'], data['wrapped_private_key']
        keypair.must_change_passphrase = True
        keypair.recovered_at, keypair.recovered_by = timezone.now(), request.user
        keypair.save()
        hostproof_keys.complete_request(split_request)
        _audit('vault_hp_recovery_reset', request, user=request.user,
               description=f'High-security vault key of user {user_id} reset by the recovery custodian',
               extra={'target_user_id': int(user_id), 'keypair_version': keypair.version,
                      'request_id': split_request.pk if split_request else None})
    return keypair
