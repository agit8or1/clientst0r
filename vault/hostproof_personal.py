"""High-security (client-side encrypted) My Vault items — server side (roadmap 151.16).

A My Vault item (``PersonalVault``) belongs to one user and is never shared, so
its item key is sealed to the owner's own key pair only. The browser encrypts
the content (``hpcrypto.encryptItem`` with the scope ``u<user id>`` in the AAD);
the server stores ciphertext and the sealed key in ``ProtectedPersonalItem``.

* ``create``            — a new item encrypted in the browser from the start;
* ``stage`` / ``confirm`` — protect an existing item: the browser read the content
  through the audited My Vault reveal, stores ciphertext (``pending``), fetches it
  back, decrypts and compares, then confirms; only then is the server copy cleared;
* ``fetch``             — ciphertext and sealed key, decided by ``decide()``
  (``hp_fetch``: owner only, lockdowns, step-up) inside one transaction with a
  durable audit row and the hourly limit of ``vault.hostproof.fetch``;
* ``write``             — new ciphertext (same item key, or a new one with ``rekey``).

``decide()`` refuses every server-side read of such an item
(``reveal_secure_notes`` → ``client_side_protected``) and
``PersonalVault.get_content`` raises ``ClientSideProtectedError``.
"""
from __future__ import annotations

import hashlib
import uuid

from django.db import transaction
from django.utils import timezone

from . import hostproof as hp
from .models_hostproof import ProtectedPersonalItem, VaultUserKeypair

MAX_TITLE = 255
MAX_CATEGORY = 100


def _decide(request, action, item):
    from .policy import AccessRequest, audit_denial, decide
    access = AccessRequest(user=request.user, request=request, channel='web', action=action, credential=item)
    decision = decide(access)
    if not decision.allowed:
        audit_denial(access, decision)
        raise hp.HostProofError(decision.reason, status=decision.status, code=decision.code)
    return access, decision


def _audit(operation, request, item, description, *, action='update', extra=None):
    from audit.guard import require_audit
    data = {'channel': 'web', 'event_class': 'vault', 'host_proof': True, 'record_uuid': str(item.record_uuid)}
    data.update(extra or {})
    return require_audit(operation, request=request, user=request.user, action=action, organization=None,
                         object_type='personal_vault', object_id=item.pk,
                         object_repr=f'Personal vault item #{item.pk}', description=description, extra_data=data)


def _own_wrap(request, data, version):
    """The item key sealed to the owner's active key pair (fingerprint checked)."""
    keypair = VaultUserKeypair.objects.filter(user=request.user, status='active').first()
    if keypair is None:
        raise hp.HostProofError('You have no high-security vault key yet.', status=404, code='not_enrolled')
    if data.get('fingerprint') != keypair.fingerprint:
        raise hp.HostProofError('Your key changed; reload the page.', status=409, code='recipient_key_changed')
    return keypair, hp.validate_sealed(data.get('wrapped_key'))


def _validated_item(data):
    version, meta = hp.validate_item(data)
    if meta:
        raise hp.HostProofError('My Vault items have no separate metadata to protect.')
    return version


def create(request, data):
    from .models import PersonalVault
    try:
        record_uuid = uuid.UUID(str(data.get('record_uuid')))
    except ValueError:
        raise hp.HostProofError('record_uuid is missing.') from None
    title = (data.get('title') or '').strip()
    if not title or len(title) > MAX_TITLE:
        raise hp.HostProofError('A title is required (255 characters at most).')
    category = (data.get('category') or '').strip()[:MAX_CATEGORY]
    if _validated_item(data) != 1:
        raise hp.HostProofError('A new item starts at item key version 1.')
    item = PersonalVault(user=request.user, title=title, category=category, encrypted_content='',
                         protection='host_proof', is_favorite=data.get('is_favorite') is True)
    item.record_uuid = record_uuid
    _decide(request, 'create', item)
    with transaction.atomic():
        if PersonalVault.objects.filter(record_uuid=record_uuid).exists():
            raise hp.HostProofError('record_uuid is taken; reload the page.', status=409, code='uuid_taken')
        keypair, wrapped = _own_wrap(request, data, 1)
        item.save()
        ProtectedPersonalItem.objects.create(item=item, status='active', item_key_version=1,
                                             ciphertext=data['ciphertext'], iv=data['iv'], keypair=keypair,
                                             wrapped_key=wrapped, protected_at=timezone.now())
        _audit('personal_vault_hp_create', request, item, 'High-security My Vault item created (client-side '
               'encrypted)', action='create')
    return item


def stage(request, item, data):
    _decide(request, 'hp_write', item)
    if item.protection == 'host_proof':
        raise hp.HostProofError('This item is already protected.', status=409, code='already_protected')
    if _validated_item(data) != 1:
        raise hp.HostProofError('A new protection starts at item key version 1.')
    with transaction.atomic():
        keypair, wrapped = _own_wrap(request, data, 1)
        ProtectedPersonalItem.objects.filter(item=item).delete()
        secret = ProtectedPersonalItem.objects.create(item=item, status='pending', item_key_version=1,
                                                      ciphertext=data['ciphertext'], iv=data['iv'],
                                                      keypair=keypair, wrapped_key=wrapped)
        _audit('personal_vault_hp_protect_staged', request, item,
               'High-security protection of a My Vault item staged (pending verification)')
    return secret


def confirm(request, item, data):
    from .models import PersonalVault
    _decide(request, 'hp_write', item)
    if data.get('verified') is not True:
        raise hp.HostProofError('The browser has to verify the stored ciphertext first.', code='not_verified')
    with transaction.atomic():
        secret = ProtectedPersonalItem.objects.select_for_update().filter(item=item, status='pending').first()
        if secret is None:
            raise hp.HostProofError('Nothing is pending for this item.', status=409, code='not_pending')
        if secret.keypair.user_id != request.user.pk or secret.keypair.status != 'active':
            raise hp.HostProofError('You do not hold the key for this item.', status=403, code='no_wrapped_key')
        if (data.get('ciphertext_sha256') or '') != hashlib.sha256(secret.ciphertext.encode()).hexdigest():
            raise hp.HostProofError('The verified ciphertext is not the stored one.', status=409, code='mismatch')
        PersonalVault.objects.filter(pk=item.pk).update(encrypted_content='', protection='host_proof')
        purged = _purge_legacy(item)
        secret.status, secret.protected_at = 'active', timezone.now()
        secret.save(update_fields=['status', 'protected_at', 'updated_at'])
        _audit('personal_vault_hp_protect', request, item,
               'My Vault item is now client-side protected (high-security mode)',
               extra={'legacy_copies_removed': purged})
    item.refresh_from_db()
    return secret


def _purge_legacy(item):
    from .models_rotation import VaultLegacyCiphertext
    deleted, _ = VaultLegacyCiphertext.objects.filter(record_uuid=item.record_uuid).delete()
    return deleted


def fetch(request, item):
    """Ciphertext and the owner's sealed key: decided, rate limited and audited
    in one transaction before anything is read (the vault.disclosure order)."""
    from .disclosure import _claim_single_use_stamp, _decide_in_transaction, _needs_single_use
    from .policy import AccessRequest
    secret = ProtectedPersonalItem.objects.filter(item=item).select_related('keypair').first()
    if secret is None:
        raise hp.HostProofError('This item has no client-side ciphertext.', status=404, code='not_protected')
    access = AccessRequest(user=request.user, request=request, channel='web', action='hp_fetch', credential=item)
    try:
        with transaction.atomic():
            decision = _decide_in_transaction(access)
            if not decision.allowed:
                raise _Refused(access, decision)
            if _needs_single_use(access, decision) and not _claim_single_use_stamp(request):
                raise hp.HostProofError('Confirm your identity first.', status=403, code='step_up_required')
            hp._fetch_rate_limit(request)
            if secret.keypair.user_id != request.user.pk or secret.keypair.status != 'active':
                raise hp.HostProofError('You do not hold the key for this item.', status=403,
                                        code='no_wrapped_key')
            _audit('personal_vault_hp_fetch', request, item,
                   'High-security My Vault item opened (ciphertext delivered)', action='read',
                   extra={'field': 'host_proof'})
            return {'record_uuid': str(item.record_uuid), 'scope': f'u{item.user_id}', 'status': secret.status,
                    'format': secret.format, 'item_key_version': secret.item_key_version,
                    'ciphertext': secret.ciphertext, 'iv': secret.iv, 'wrapped_key': secret.wrapped_key,
                    'keypair_version': secret.keypair.version}
    except _Refused as refused:
        from .policy import audit_denial
        audit_denial(refused.access, refused.decision)
        raise hp.HostProofError(refused.decision.reason, status=refused.decision.status,
                                code=refused.decision.code) from None
    except hp.FetchRateLimited:
        try:
            _audit('personal_vault_hp_fetch_rate_limited', request, item,
                   'High-security My Vault item not opened: rate limit exceeded', action='hp_fetch_rate_limited')
        except Exception:  # noqa: BLE001 - the refusal stands even if it cannot be recorded
            pass
        raise


class _Refused(Exception):
    def __init__(self, access, decision):
        super().__init__(decision.code)
        self.access, self.decision = access, decision


def write(request, item, data):
    _decide(request, 'hp_write', item)
    version = _validated_item(data)
    with transaction.atomic():
        secret = ProtectedPersonalItem.objects.select_for_update().filter(item=item, status='active').first()
        if secret is None or item.protection != 'host_proof':
            raise hp.HostProofError('This item is not client-side protected.', status=409, code='not_protected')
        rekey = bool(data.get('rekey'))
        if rekey:
            if version != secret.item_key_version + 1:
                raise hp.HostProofError('Re-keying moves to the next item key version.', status=409,
                                        code='version_mismatch')
            keypair, wrapped = _own_wrap(request, data, version)
            secret.keypair, secret.wrapped_key, secret.item_key_version = keypair, wrapped, version
        elif version != secret.item_key_version:
            raise hp.HostProofError('Item key version mismatch; reload the page.', status=409,
                                    code='version_mismatch')
        secret.ciphertext, secret.iv = data['ciphertext'], data['iv']
        secret.save()
        changed = []
        title = data.get('title')
        if isinstance(title, str) and title.strip() and title.strip() != item.title:
            item.title = title.strip()[:MAX_TITLE]
            changed.append('title')
        category = data.get('category')
        if isinstance(category, str) and category.strip() != item.category:
            item.category = category.strip()[:MAX_CATEGORY]
            changed.append('category')
        if changed:
            item.save(update_fields=changed + ['updated_at'])
        _audit('personal_vault_hp_write', request, item,
               'High-security My Vault item ' + ('re-keyed' if rekey else 'updated') + ' (client-side encrypted)',
               extra={'item_key_version': secret.item_key_version, 'rekey': rekey, 'changed': changed})
    return secret
