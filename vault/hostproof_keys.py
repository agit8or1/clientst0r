"""High-security vault: personal recovery kits, fingerprint pins, key-pair
rotation and M-of-N recovery — server side (roadmap 151.16 / 151.19).

As in ``vault.hostproof``, the browser does all cryptography
(``static/vault/hp/hpcrypto.js``); this module checks shapes, permissions and
state, stores what the browser sends and audits it durably. It never receives
a passphrase, a kit code, a private key, an item key or a Shamir share in clear.

* Personal recovery kit (``set_kit`` / ``remove_kit``): a second wrap of the
  user's private key under a random 256-bit code shown once in the browser.
  Using it (``vault.hostproof.rewrap`` with ``via_kit``) needs a confirmed
  identity and is audited.
* Pins (``save_pins``): the user's pins of colleagues' fingerprints with a MAC
  only the user's browser can compute; the server stores and returns them and
  cannot forge one (a rewritten pin shows as tampered in the browser).
* Key-pair rotation (``rotation_inventory`` → ``rotate_start`` →
  ``rotate_wraps`` (batches) → ``rotate_finish``): a pending key pair receives
  everything the user holds, re-wrapped in the browser; the finish step checks
  that nothing current is missing and swaps the keys in one transaction. It can
  be resumed: an entry re-keyed or newly shared meanwhile is reported missing
  and wrapped in the next round.
* M-of-N recovery (``create_split`` via ``vault.hostproof.create_recovery_key``,
  ``open_request``, ``release_share``, ``collect_shares``): the recovery private
  key exists only as Shamir shares sealed to custodians; for one reset, custodians
  re-seal their share to the requesting custodian, who combines them in the
  browser. The server delivers each release once and records who released what.
"""
from __future__ import annotations

import re

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from . import hostproof as hp
from .models_hostproof import (
    ProtectedPersonalItem, ProtectedSecretKey, VaultKeyPin, VaultKeyRotationWrap, VaultRecoveryKey,
    VaultRecoveryRequest, VaultRecoveryShare, VaultRecoveryShareRelease, VaultUserKeypair,
)

HEX64 = re.compile(r'^[0-9a-f]{64}$')
HEX32 = re.compile(r'^[0-9a-f]{32}$')
MAX_SPLIT_CUSTODIANS = 20
MAX_PINS_PER_CALL = 200
MAX_ROTATION_BATCH = 300
REASON_MIN = 10


def _require_step_up(request, message='Confirm your identity first.'):
    from .disclosure import step_up_satisfied
    if not step_up_satisfied(request):
        raise hp.HostProofError(message, status=403, code='step_up_required')


def _require_unlocked_state(request):
    from .views_lockdown import hostproof_lock_state
    state, _reason, _gen = hostproof_lock_state(request)
    if state != 'unlocked':
        raise hp.HostProofError('The vault is locked down; key changes are not possible now.', status=423,
                                code='vault_locked')


def _active_for_update(user):
    keypair = VaultUserKeypair.objects.select_for_update().filter(user=user, status='active').first()
    if keypair is None:
        raise hp.HostProofError('You have no high-security vault key yet.', status=404, code='not_enrolled')
    return keypair


def _version(data, expected):
    try:
        given = int(data.get('version') or 0)
    except (TypeError, ValueError):
        given = 0
    if given != expected:
        raise hp.HostProofError('Key version mismatch; reload the page.', status=409, code='version_mismatch')


# --- personal recovery kit -------------------------------------------------------------

def validate_kit(data):
    kit_id = data.get('kit_id')
    if not isinstance(kit_id, str) or not HEX32.match(kit_id):
        raise hp.HostProofError('kit_id is missing.')
    hp._b64(data.get('kit_wrap_iv'), field='kit_wrap_iv', exact=12)
    hp._b64(data.get('kit_wrapped_private_key'), field='kit_wrapped_private_key', min_len=100,
            max_len=hp.MAX_WRAPPED_PRIVATE_KEY_BYTES)
    return kit_id


def set_kit(request, data):
    """Store (or replace) the kit wrap of the active key pair."""
    _require_step_up(request, 'Confirm your identity to create a recovery kit.')
    kit_id = validate_kit(data)
    with transaction.atomic():
        keypair = _active_for_update(request.user)
        _version(data, keypair.version)
        replaced = bool(keypair.kit_id)
        keypair.kit_id = kit_id
        keypair.kit_wrapped_private_key = data['kit_wrapped_private_key']
        keypair.kit_wrap_iv = data['kit_wrap_iv']
        keypair.kit_created_at = timezone.now()
        keypair.save()
        hp._audit('vault_hp_kit_created', request, user=request.user, action='create',
                  description='High-security vault: personal recovery kit ' + ('replaced' if replaced else 'created'),
                  extra={'keypair_version': keypair.version, 'replaced': replaced})
    return keypair


def remove_kit(request, data):
    _require_step_up(request, 'Confirm your identity to remove your recovery kit.')
    with transaction.atomic():
        keypair = _active_for_update(request.user)
        _version(data, keypair.version)
        if not keypair.kit_id:
            raise hp.HostProofError('You have no recovery kit.', status=404, code='no_kit')
        keypair.kit_id = keypair.kit_wrapped_private_key = keypair.kit_wrap_iv = ''
        keypair.kit_created_at = None
        keypair.save()
        hp._audit('vault_hp_kit_removed', request, user=request.user, action='delete',
                  description='High-security vault: personal recovery kit removed',
                  extra={'keypair_version': keypair.version})
    return keypair


# --- pins ------------------------------------------------------------------------------

def pins_for(user):
    return [{'subject_id': p.subject_id, 'fingerprint': p.fingerprint, 'verified': p.verified, 'mac': p.mac,
             'owner_id': p.owner_id, 'owner_version': p.owner_keypair_version,
             'updated_at': p.updated_at.isoformat()}
            for p in VaultKeyPin.objects.filter(owner=user).order_by('subject_id')]


def _hex64(value):
    return isinstance(value, str) and bool(HEX64.match(value))


def _parse_pin(pin, keypair, user, User):
    """(subject_id, owner_version, fingerprint, mac, verified) of one pin, or HostProofError."""
    if not isinstance(pin, dict):
        raise hp.HostProofError('Malformed pin.')
    try:
        subject_id = int(pin.get('subject_id'))
        owner_version = int(pin.get('owner_version'))
    except (TypeError, ValueError):
        raise hp.HostProofError('Malformed pin.') from None
    fp, mac = pin.get('fingerprint'), pin.get('mac')
    if not _hex64(fp) or not _hex64(mac):
        raise hp.HostProofError('Malformed pin.')
    if owner_version != keypair.version:
        raise hp.HostProofError('Key version mismatch; reload the page.', status=409, code='version_mismatch')
    if subject_id == user.pk or not User.objects.filter(pk=subject_id).exists():
        raise hp.HostProofError('Malformed pin.')
    return subject_id, owner_version, fp, mac, pin.get('verified') is True


def _upsert_pin(user, subject_id, owner_version, fp, mac, verified):
    """Create or update one pin; the change to audit, or None."""
    row = VaultKeyPin.objects.select_for_update().filter(owner=user, subject_id=subject_id).first()
    if row is None:
        VaultKeyPin.objects.create(owner=user, subject_id=subject_id, fingerprint=fp,
                                   verified=verified, owner_keypair_version=owner_version, mac=mac)
        return {'subject_id': subject_id, 'change': 'pinned', 'verified': verified}
    change = None
    if row.fingerprint != fp:
        change = 'key_change_accepted'
    elif verified and not row.verified:
        change = 'verified'
    row.fingerprint, row.verified, row.mac, row.owner_keypair_version = fp, verified, mac, owner_version
    row.save()
    if change:
        return {'subject_id': subject_id, 'change': change, 'verified': verified}
    return None


def save_pins(request, data):
    """Upsert pins made in the browser. A pin moving to another fingerprint (the
    user accepted a colleague's new key) or becoming verified is audited."""
    pins = data.get('pins')
    if not isinstance(pins, list) or not pins or len(pins) > MAX_PINS_PER_CALL:
        raise hp.HostProofError('pins is missing.')
    User = get_user_model()
    with transaction.atomic():
        keypair = VaultUserKeypair.objects.filter(user=request.user, status='active').first()
        if keypair is None:
            raise hp.HostProofError('You have no high-security vault key yet.', status=404, code='not_enrolled')
        changes = []
        for pin in pins:
            change = _upsert_pin(request.user, *_parse_pin(pin, keypair, request.user, User))
            if change:
                changes.append(change)
        if changes:
            hp._audit('vault_hp_pins', request, user=request.user,
                      description='High-security vault: key pins updated '
                                  + ', '.join(f"{c['change']} user {c['subject_id']}" for c in changes)[:400],
                      extra={'pins': changes[:50]})
    return len(pins)


# --- key-pair rotation -------------------------------------------------------------------

def _held_items(user, keypair):
    """Current item keys the user holds through ``keypair``."""
    rows = (ProtectedSecretKey.objects.filter(recipient=user, keypair=keypair, revoked_at__isnull=True,
                                              secret__status__in=('active', 'pending'))
            .exclude(wrapped_key='').select_related('secret__password'))
    return [r for r in rows if r.item_key_version == r.secret.item_key_version]


def _held_personal(user, keypair):
    return list(ProtectedPersonalItem.objects.filter(item__user=user, keypair=keypair).select_related('item'))


def _held_shares(user, keypair):
    return list(VaultRecoveryShare.objects.filter(custodian=user, keypair=keypair)
                .select_related('recovery_key'))


def rotation_inventory(request):
    """Everything the browser must re-wrap: wrapped item keys (no ciphertext),
    My Vault item keys, recovery shares and pins. Audited as one read."""
    _require_unlocked_state(request)
    user = request.user
    keypair = hp.active_keypair(user)
    if keypair is None:
        raise hp.HostProofError('You have no high-security vault key yet.', status=404, code='not_enrolled')
    pending = VaultUserKeypair.objects.filter(user=user, status='pending').first()
    staged = set()
    if pending is not None:
        staged = {(w.kind, w.object_id, w.item_key_version)
                  for w in VaultKeyRotationWrap.objects.filter(keypair=pending)}
    items = [{'key_id': k.pk, 'record_uuid': str(k.secret.password.record_uuid),
              'item_key_version': k.item_key_version, 'wrapped_key': k.wrapped_key,
              'staged': ('item', k.pk, k.item_key_version) in staged}
             for k in _held_items(user, keypair)]
    personal = [{'item_id': p.pk, 'record_uuid': str(p.item.record_uuid), 'item_key_version': p.item_key_version,
                 'wrapped_key': p.wrapped_key, 'staged': ('personal', p.pk, p.item_key_version) in staged}
                for p in _held_personal(user, keypair)]
    shares = [{'share_id': s.pk, 'index': s.index, 'sealed_share': s.sealed_share,
               'recovery_key': {'version': s.recovery_key.version, 'fingerprint': s.recovery_key.fingerprint,
                                'threshold': s.recovery_key.threshold, 'share_count': s.recovery_key.share_count},
               'staged': ('share', s.pk, None) in staged}
              for s in _held_shares(user, keypair)]
    pins = pins_for(user)
    with transaction.atomic():
        hp._audit('vault_hp_rotation_inventory', request, user=user, action='read',
                  description='High-security vault: key rotation list delivered (wrapped keys only, no ciphertext)',
                  extra={'keypair_version': keypair.version, 'items': len(items), 'personal': len(personal),
                         'shares': len(shares), 'pins': len(pins)})
    return {'keypair_version': keypair.version,
            'pending_version': pending.version if pending is not None else None,
            'items': items, 'personal': personal, 'shares': shares, 'pins': pins}


def rotate_start(request, data):
    """Create the pending key pair (replacing an unfinished one)."""
    _require_unlocked_state(request)
    _require_step_up(request, 'Confirm your identity to rotate your vault key.')
    fp = hp.validate_public_key(data.get('public_key'), data.get('fingerprint'))
    iterations = hp.validate_kdf(data)
    user = request.user
    with transaction.atomic():
        current = _active_for_update(user)
        VaultUserKeypair.objects.filter(user=user, status='pending').delete()
        latest = VaultUserKeypair.objects.filter(user=user).order_by('-version').first()
        version = latest.version + 1
        _version(data, version)
        pending = VaultUserKeypair(
            user=user, version=version, status='pending', public_key=data['public_key'], fingerprint=fp,
            kdf='PBKDF2-SHA256', kdf_iterations=iterations, kdf_salt=data['kdf_salt'],
            wrapped_private_key=data['wrapped_private_key'], wrap_iv=data['wrap_iv'])
        recovery = hp._apply_recovery_wrap(pending, data)
        pending.save()
        hp._audit('vault_hp_rotation_started', request, user=user, action='create',
                  description=f'High-security vault key rotation v{current.version} → v{version} started',
                  extra={'from_version': current.version, 'to_version': version, 'recovery_opt_in': recovery})
    return pending


def _pending_for(user, data):
    pending = VaultUserKeypair.objects.select_for_update().filter(user=user, status='pending').first()
    if pending is None:
        raise hp.HostProofError('No key rotation is in progress.', status=409, code='no_rotation')
    _version(data, pending.version)
    return pending


def _wrap_item(user, active, object_id, w):
    src = ProtectedSecretKey.objects.filter(pk=object_id, recipient=user, keypair=active,
                                            revoked_at__isnull=True).exclude(wrapped_key='').first()
    if src is None:
        raise hp.HostProofError('That entry key is no longer yours to re-wrap.', status=409,
                                code='stale_item')
    version = src.item_key_version
    return hp.validate_sealed(w.get('wrapped')), version


def _wrap_personal(user, active, object_id, w):
    src = ProtectedPersonalItem.objects.filter(pk=object_id, item__user=user, keypair=active).first()
    if src is None:
        raise hp.HostProofError('That My Vault item is no longer yours to re-wrap.', status=409,
                                code='stale_item')
    version = src.item_key_version
    return hp.validate_sealed(w.get('wrapped')), version


def _wrap_share(user, active, object_id, w):
    if not VaultRecoveryShare.objects.filter(pk=object_id, custodian=user, keypair=active).exists():
        raise hp.HostProofError('That recovery share is not yours.', status=409, code='stale_item')
    return hp.validate_sealed(w.get('wrapped'), field='sealed_share', max_ct=400), None


def _wrap_pin(user, active, object_id, w):
    value = w.get('wrapped')
    if not isinstance(value, str) or not HEX64.match(value) or \
            not VaultKeyPin.objects.filter(owner=user, subject_id=object_id).exists():
        raise hp.HostProofError('Malformed pin.')
    return value, None


# (value, item_key_version) of one re-wrapped value, by kind; each raises HostProofError when stale.
_WRAP_KINDS = {'item': _wrap_item, 'personal': _wrap_personal, 'share': _wrap_share, 'pin': _wrap_pin}


def rotate_wraps(request, data):
    """Stage a batch of re-wrapped values for the pending key pair."""
    _require_unlocked_state(request)
    user = request.user
    wraps = data.get('wraps')
    if not isinstance(wraps, list) or not wraps or len(wraps) > MAX_ROTATION_BATCH:
        raise hp.HostProofError(f'Send between 1 and {MAX_ROTATION_BATCH} re-wrapped values.')
    with transaction.atomic():
        pending = _pending_for(user, data)
        active = _active_for_update(user)
        stored = 0
        for w in wraps:
            if not isinstance(w, dict):
                raise hp.HostProofError('Malformed re-wrapped value.')
            kind = w.get('kind')
            try:
                object_id = int(w.get('object_id'))
            except (TypeError, ValueError):
                raise hp.HostProofError('Malformed re-wrapped value.') from None
            handler = _WRAP_KINDS.get(kind) if isinstance(kind, str) else None
            if handler is None:
                raise hp.HostProofError('Malformed re-wrapped value.')
            value, version = handler(user, active, object_id, w)
            VaultKeyRotationWrap.objects.update_or_create(
                keypair=pending, kind=kind, object_id=object_id,
                defaults={'wrapped': value, 'item_key_version': version})
            stored += 1
    return stored


def _missing_keyed(kind, rows, staged):
    """Pks of ``rows`` without a staged wrap of their current item key version."""
    out = []
    for r in rows:
        w = staged.get((kind, r.pk))
        if w is None or w.item_key_version != r.item_key_version:
            out.append(r.pk)
    return out


def _move_to_pending(pending, staged, personal, shares, pins):
    for p in personal:
        p.keypair, p.wrapped_key = pending, staged[('personal', p.pk)].wrapped
        p.save(update_fields=['keypair', 'wrapped_key', 'updated_at'])
    for s in shares:
        s.keypair, s.sealed_share = pending, staged[('share', s.pk)].wrapped
        s.save(update_fields=['keypair', 'sealed_share'])
    for pin in pins:
        pin.mac, pin.owner_keypair_version = staged[('pin', pin.subject_id)].wrapped, pending.version
        pin.save(update_fields=['mac', 'owner_keypair_version', 'updated_at'])


def rotate_finish(request, data):
    """Swap the keys: everything current must be staged. Returns the new key
    pair, or raises 409 ``rotation_incomplete`` naming what is missing."""
    _require_unlocked_state(request)
    _require_step_up(request, 'Confirm your identity to finish rotating your vault key.')
    user = request.user
    with transaction.atomic():
        pending = _pending_for(user, data)
        active = _active_for_update(user)
        staged = {(w.kind, w.object_id): w for w in VaultKeyRotationWrap.objects.filter(keypair=pending)}
        items, personal = _held_items(user, active), _held_personal(user, active)
        shares, pins = _held_shares(user, active), list(VaultKeyPin.objects.filter(owner=user))
        missing = {'items': _missing_keyed('item', items, staged),
                   'personal': _missing_keyed('personal', personal, staged),
                   'shares': [s.pk for s in shares if ('share', s.pk) not in staged],
                   'pins': [p.subject_id for p in pins if ('pin', p.subject_id) not in staged]}
        if any(missing.values()):
            raise RotationIncomplete(missing)
        now = timezone.now()
        ProtectedSecretKey.objects.bulk_create([
            ProtectedSecretKey(secret_id=k.secret_id, recipient=user, keypair=pending,
                               item_key_version=k.item_key_version, wrapped_key=staged[('item', k.pk)].wrapped,
                               wrapped_by=user)
            for k in items])
        # The old key pair no longer opens anything current.
        ProtectedSecretKey.objects.filter(pk__in=[k.pk for k in items]).update(wrapped_key='')
        _move_to_pending(pending, staged, personal, shares, pins)
        active.status, active.superseded_at = 'superseded', now
        active.save(update_fields=['status', 'superseded_at', 'updated_at'])
        pending.status = 'active'
        pending.save(update_fields=['status', 'updated_at'])
        VaultKeyRotationWrap.objects.filter(keypair=pending).delete()
        hp._audit('vault_hp_rotated', request, user=user,
                  description=f'High-security vault key rotated v{active.version} → v{pending.version}',
                  extra={'from_version': active.version, 'to_version': pending.version, 'items': len(items),
                         'personal': len(personal), 'shares': len(shares), 'pins': len(pins),
                         'recovery_opt_in': bool(pending.recovery_wrapped_private_key),
                         'kit_cleared': bool(active.kit_id)})
    return pending


class RotationIncomplete(hp.HostProofError):
    def __init__(self, missing):
        super().__init__('Some entries changed during the rotation; re-wrap them and finish again.', status=409,
                         code='rotation_incomplete')
        self.missing = missing


def rotate_cancel(request, data):
    with transaction.atomic():
        pending = _pending_for(request.user, data)
        version = pending.version
        pending.delete()
        hp._audit('vault_hp_rotation_cancelled', request, user=request.user, action='delete',
                  description=f'High-security vault key rotation to v{version} cancelled',
                  extra={'to_version': version})


# --- M-of-N recovery ----------------------------------------------------------------------

def validate_split(data, version, recovery_fingerprint):
    """[(keypair, index, sealed_share)], threshold, count — every custodian an
    install-wide vault security administrator with an active key pair whose
    fingerprint the browser used."""
    try:
        threshold, count = int(data.get('threshold')), int(data.get('share_count'))
    except (TypeError, ValueError):
        raise hp.HostProofError('threshold and share_count are required.') from None
    shares = data.get('shares')
    if not isinstance(shares, list) or len(shares) != count:
        raise hp.HostProofError('One share per custodian is required.')
    if not (2 <= threshold <= count <= MAX_SPLIT_CUSTODIANS):
        raise hp.HostProofError(f'Choose 2 to {MAX_SPLIT_CUSTODIANS} custodians and at least 2 required shares, '
                                'no more than the number of custodians.')
    out, users, indexes = [], set(), set()
    for share in shares:
        out.append(_validated_share(share, count, users, indexes))
    return out, threshold, count


def _validated_share(share, count, users, indexes):
    """(keypair, index, sealed_share) of one custodian share; records its user and index in the sets."""
    from .policy_state import can_admin_vault_security
    if not isinstance(share, dict):
        raise hp.HostProofError('Malformed share.')
    try:
        uid, index = int(share.get('user_id')), int(share.get('index'))
    except (TypeError, ValueError):
        raise hp.HostProofError('Malformed share.') from None
    if uid in users or index in indexes or not (1 <= index <= count):
        raise hp.HostProofError('A custodian or share number is repeated.')
    users.add(uid)
    indexes.add(index)
    keypair = VaultUserKeypair.objects.select_related('user').filter(user_id=uid, status='active').first()
    if keypair is None:
        raise hp.HostProofError('A custodian has no high-security vault key.', code='recipient_not_enrolled')
    if share.get('fingerprint') != keypair.fingerprint:
        raise hp.HostProofError("A custodian's key changed; reload and verify the fingerprint.", status=409,
                                code='recipient_key_changed')
    if not keypair.user.is_active or not can_admin_vault_security(keypair.user, None):
        raise hp.HostProofError('Custodians must be install-wide vault security administrators.', status=403,
                                code='recipient_not_allowed')
    return keypair, index, hp.validate_sealed(share.get('sealed_share'), field='sealed_share', max_ct=400)


def store_split(key, shares):
    VaultRecoveryShare.objects.bulk_create([
        VaultRecoveryShare(recovery_key=key, custodian_id=kp.user_id, keypair=kp, index=index, sealed_share=sealed)
        for kp, index, sealed in shares])


def _split_key_or_error():
    key = hp.active_recovery_key()
    if key is None:
        raise hp.HostProofError('No recovery key is active.', status=404, code='no_recovery_key')
    if not key.threshold:
        raise hp.HostProofError('The active recovery key is a single file, not split among custodians.',
                                status=409, code='not_split')
    return key


def open_request(request, data):
    hp._require_recovery_admin(request)
    key = _split_key_or_error()
    try:
        target_id = int(data.get('target_user_id'))
    except (TypeError, ValueError):
        raise hp.HostProofError('target_user_id is missing.') from None
    reason = (data.get('reason') or '').strip()
    if len(reason) < REASON_MIN:
        raise hp.HostProofError(f'Give a reason ({REASON_MIN} characters or more).', code='reason_required')
    if target_id == request.user.pk:
        raise hp.HostProofError('Recovering your own key needs a second administrator.', status=403,
                                code='self_recovery')
    with transaction.atomic():
        keypair = VaultUserKeypair.objects.filter(user_id=target_id, status='active', recovery_key=key).first()
        if keypair is None or not keypair.recovery_wrapped_private_key:
            raise hp.HostProofError('That user has not opted in to this recovery key.', status=404,
                                    code='no_recovery_wrap')
        VaultRecoveryRequest.objects.filter(recovery_key=key, requested_by=request.user, target_user_id=target_id,
                                            status='open').update(status='cancelled', completed_at=timezone.now())
        req = VaultRecoveryRequest.objects.create(recovery_key=key, requested_by=request.user,
                                                  target_user_id=target_id, reason=reason[:2000])
        hp._audit('vault_hp_recovery_request', request, user=request.user, action='create',
                  description=f'High-security vault recovery of user {target_id} requested (M-of-N, '
                              f'{key.threshold} of {key.share_count} shares)',
                  extra={'request_id': req.pk, 'target_user_id': target_id, 'recovery_key_version': key.version,
                         'reason': reason[:300]})
    _notify_custodians(req)
    return req


def _notify_custodians(req):
    """Tell the other custodians a share is asked for (best effort, never
    blocks the request; no secret in the message)."""
    try:
        from django.core.mail import send_mail
        emails = [s.custodian.email for s in req.recovery_key.shares.select_related('custodian')
                  if s.custodian_id != req.requested_by_id and s.custodian.email]
        if emails:
            send_mail('Vault recovery: your share is requested',
                      f'{req.requested_by.get_username()} asked to recover the high-security vault key of user '
                      f'{req.target_user_id}. Reason: {req.reason[:300]}\n\nIf you agree, open Vault -> '
                      'High-security recovery, unlock your vault key and release your share.',
                      None, emails, fail_silently=True)
    except Exception:  # noqa: BLE001 - notification is best effort
        pass


def request_state(req, user):
    key = req.recovery_key
    releases = list(req.releases.select_related('share'))
    own = key.shares.filter(custodian_id=req.requested_by_id).exists()
    return {'id': req.pk, 'target_user_id': req.target_user_id, 'requested_by_id': req.requested_by_id,
            'reason': req.reason, 'status': req.status, 'created_at': req.created_at.isoformat(),
            'released_by': sorted(r.released_by_id for r in releases),
            'requester_holds_share': own, 'threshold': key.threshold, 'share_count': key.share_count,
            'enough': len(releases) + (1 if own else 0) >= key.threshold,
            'i_released': any(r.released_by_id == user.pk for r in releases),
            'i_am_custodian': key.shares.filter(custodian=user).exists()}


def release_share(request, request_id, data):
    """A custodian re-seals their share to the requester's key for one request."""
    hp._require_recovery_admin(request)
    with transaction.atomic():
        req = VaultRecoveryRequest.objects.select_for_update().select_related('recovery_key').filter(
            pk=request_id, status='open').first()
        if req is None or req.recovery_key.status != 'active':
            raise hp.HostProofError('That recovery request is not open.', status=404, code='not_open')
        if req.requested_by_id == request.user.pk:
            raise hp.HostProofError('The requester uses their own share directly.', status=409, code='own_request')
        if req.target_user_id == request.user.pk:
            raise hp.HostProofError('You cannot release a share to recover your own key.', status=403,
                                    code='self_recovery')
        share = VaultRecoveryShare.objects.filter(recovery_key=req.recovery_key, custodian=request.user).first()
        if share is None:
            raise hp.HostProofError('You hold no share of this recovery key.', status=403, code='not_custodian')
        requester_kp = hp.active_keypair(req.requested_by)
        if requester_kp is None or data.get('requester_fingerprint') != requester_kp.fingerprint:
            raise hp.HostProofError("The requester's key changed; reload and verify the fingerprint.", status=409,
                                    code='recipient_key_changed')
        sealed = hp.validate_sealed(data.get('sealed_for_requester'), field='sealed_for_requester', max_ct=400)
        if VaultRecoveryShareRelease.objects.filter(request=req, share=share).exists():
            raise hp.HostProofError('You already released your share for this request.', status=409,
                                    code='already_released')
        VaultRecoveryShareRelease.objects.create(request=req, share=share, released_by=request.user,
                                                 sealed_for_requester=sealed)
        hp._audit('vault_hp_recovery_share_released', request, user=request.user,
                  description=f'Recovery share {share.index} released to user {req.requested_by_id} for the '
                              f'recovery of user {req.target_user_id}',
                  extra={'request_id': req.pk, 'share_index': share.index, 'target_user_id': req.target_user_id,
                         'requester_id': req.requested_by_id})
    return req


def collect_shares(request, request_id):
    """The requester's own sealed share and the releases made to them. Each
    release is delivered once (then cleared); the request must have enough."""
    hp._require_recovery_admin(request)
    with transaction.atomic():
        req = VaultRecoveryRequest.objects.select_for_update().select_related('recovery_key').filter(
            pk=request_id, status='open', requested_by=request.user).first()
        if req is None:
            raise hp.HostProofError('That recovery request is not open.', status=404, code='not_open')
        key = req.recovery_key
        own = VaultRecoveryShare.objects.filter(recovery_key=key, custodian=request.user).first()
        releases = list(req.releases.select_related('share').filter(delivered_at__isnull=True)
                        .exclude(sealed_for_requester=''))
        if len(releases) + (1 if own else 0) < key.threshold:
            raise hp.HostProofError(f'{key.threshold} shares are needed; not enough were released yet.',
                                    status=409, code='not_enough_shares')
        body = {'request_id': req.pk, 'target_user_id': req.target_user_id,
                'recovery_key': {'version': key.version, 'fingerprint': key.fingerprint,
                                 'threshold': key.threshold, 'share_count': key.share_count,
                                 'public_key': key.public_key},
                'own_share': ({'index': own.index, 'sealed_share': own.sealed_share} if own else None),
                'releases': [{'from_user_id': r.released_by_id, 'index': r.share.index,
                              'sealed': r.sealed_for_requester} for r in releases]}
        now = timezone.now()
        VaultRecoveryShareRelease.objects.filter(pk__in=[r.pk for r in releases]).update(
            delivered_at=now, sealed_for_requester='')
        hp._audit('vault_hp_recovery_shares_collected', request, user=request.user, action='read',
                  description=f'Recovery shares delivered to the requester for the recovery of user '
                              f'{req.target_user_id}',
                  extra={'request_id': req.pk, 'releases': len(releases), 'own_share': own is not None})
    return body


def require_split_request(request, user_id):
    """For a split recovery key, a reset needs this requester's open request for
    this user with enough released shares. Returns the request (or None for a
    file recovery key)."""
    keypair = VaultUserKeypair.objects.filter(user_id=user_id, status='active').select_related('recovery_key').first()
    rkey = keypair.recovery_key if keypair is not None else None
    if rkey is None or not rkey.threshold:
        return None
    req = VaultRecoveryRequest.objects.filter(recovery_key=rkey, requested_by=request.user, target_user_id=user_id,
                                              status='open').first()
    if req is None:
        raise hp.HostProofError('Open a recovery request for this user first; the custodians must release their '
                                'shares.', status=409, code='request_required')
    state = request_state(req, request.user)
    if not state['enough']:
        raise hp.HostProofError(f'{rkey.threshold} shares are needed; not enough were released yet.', status=409,
                                code='not_enough_shares')
    return req


def complete_request(req):
    if req is not None:
        VaultRecoveryRequest.objects.filter(pk=req.pk, status='open').update(status='complete',
                                                                            completed_at=timezone.now())


def split_custodian_candidates():
    """Install-wide vault security administrators with an active key pair."""
    from .policy_state import can_admin_vault_security
    out = []
    for kp in (VaultUserKeypair.objects.filter(status='active', user__is_active=True).select_related('user')
               .order_by('user__username')):
        if can_admin_vault_security(kp.user, None):
            out.append({**hp.keypair_public(kp), 'name': kp.user.get_full_name() or kp.user.get_username()})
    return out


def recovery_key_public(key: VaultRecoveryKey | None):
    if key is None:
        return None
    return {'version': key.version, 'public_key': key.public_key, 'fingerprint': key.fingerprint,
            'threshold': key.threshold, 'share_count': key.share_count}
