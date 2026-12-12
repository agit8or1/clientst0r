"""Instance-wide policy for interactive vault disclosures."""
import logging
import os
import time
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.core.mail import mail_admins
from django.db import transaction
from django.utils import timezone

from .security_models import VaultEvent, VaultState

logger = logging.getLogger('vault.security')


def login_stamp(sender, request, **kwargs):
    if request is not None and hasattr(request, 'session'):
        request.session['vault_login_at'] = time.time()


def mark_key(request, cred):
    request.session.pop('vault_proof', None)
    if not cred.backup_eligible and not cred.backup_state and not cred.clone_warning:
        request.session['vault_proof'] = [cred.pk, time.time(), request.user.pk]


def key_required():
    return bool(os.environ.get('VAULT_APPROVED_KEY_HASHES', '').strip())


def verified(request, channel):
    from .disclosure import has_session_auth
    if channel != 'web' or not has_session_auth(request):
        return False
    proof = request.session.get('vault_proof')
    if not proof:
        return False
    pk, issued, owner = proof
    if owner != request.user.pk or not 0 <= time.time() - issued < 60:
        return False
    from accounts.models import PasskeyCredential
    approved = [s.strip() for s in os.environ['VAULT_APPROVED_KEY_HASHES'].split(',')]
    return PasskeyCredential.objects.filter(
        pk=pk, user=request.user, confirmed=True, credential_hash__in=approved,
        backup_eligible=False, backup_state=False, clone_warning=False).exists()


def state():
    return VaultState.objects.select_for_update().get_or_create(pk=1)[0]


def alert(actor, kind):
    VaultEvent.objects.create(actor=actor, kind=kind)

    def notify():
        message = f'Vault event {kind} for account ID {actor}. Review vault security events.'
        logger.warning('%s', message)
        mail_admins('Vault security event', message)
    transaction.on_commit(notify, robust=True)


@transaction.atomic
def change_lock(locked, actor):
    from .models import VaultRevealRequest, WebExtensionAuthToken
    control = state()
    if control.locked == locked:
        return
    control.locked = locked
    control.generation = time.time_ns() // 1000
    control.save()
    # Also invalidate anything issued during containment before reopening.
    VaultRevealRequest.objects.filter(
        status__in=['pending', 'approved'], revealed_at__isnull=True
    ).update(status='cancelled')
    WebExtensionAuthToken.objects.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
    alert(actor, 'lockdown' if locked else 'recovered')


@transaction.atomic
def protect(request, tenant, channel, entry=None):
    control = state()
    if control.locked:
        raise PermissionDenied('Emergency vault lockdown is active.')
    if control.generation:
        from .disclosure import has_session_auth
        if has_session_auth(request):
            issued = request.session.get('vault_login_at', 0)
        else:
            token = getattr(request, 'extension_token', None) or getattr(request, 'auth', None)
            created = getattr(token, 'created_at', None)
            issued = created.timestamp() if created else 0
        if issued * 1000000 <= control.generation:
            raise PermissionDenied('Sign in again or replace the pre-recovery token.')
    if key_required() and not verified(request, channel):
        raise PermissionDenied('Confirm with an approved security key in the web vault.')

    actor = request.user.pk
    now = timezone.now()
    recent = VaultEvent.objects.filter(actor=actor, at__gte=now - timedelta(minutes=15))
    if recent.filter(kind='suspended').exists():
        raise PermissionDenied('Temporary vault suspension. Contact your administrator.')
    VaultEvent.objects.create(actor=actor, tenant=tenant, entry=entry, kind='access')
    accesses = recent.filter(kind='access')
    burst = accesses.filter(at__gte=now - timedelta(minutes=5))
    if accesses.count() >= 25:
        alert(actor, 'suspended')
    elif burst.count() >= 10 and not recent.filter(kind='burst').exists():
        alert(actor, 'burst')
    if (burst.exclude(tenant=None).values('tenant').distinct().count() >= 5
            and not recent.filter(kind='multiple_customers').exists()):
        alert(actor, 'multiple_customers')
