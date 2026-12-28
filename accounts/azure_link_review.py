"""Users & Access -> Older Microsoft links (117.171).

Before v3.17.688 a Microsoft sign-in was linked to an account because the
e-mail address matched. Those links carry no ``azure_ad_linked_at`` and keep
working for accounts that are not superusers, so an administrator checks each
one here: confirm it, or remove it and end the account's sessions.
Superusers only."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .models import AzureADLinkRequest, Membership, UserProfile

MAX_ROWS = 500


def _older_profiles():
    return UserProfile.objects.filter(azure_ad_linked_at__isnull=True).exclude(azure_ad_oid='')


def older_links():
    """Profiles still holding a link made by e-mail match."""
    return _older_profiles().select_related('user').order_by('user__username')


def usable_count():
    """Older links that can still be used to sign in: active accounts, not
    superusers (azure_auth.resolve_sso_user refuses the others)."""
    return older_links().filter(user__is_active=True, user__is_superuser=False).count()


def _by_user(rows):
    out = {}
    for row in rows:
        out.setdefault(row.user_id, []).append(row)
    return out


def review_rows(viewer):
    profiles = list(older_links()[:MAX_ROWS])
    ids = [p.user_id for p in profiles]
    memberships = _by_user(Membership.objects.filter(user_id__in=ids, is_active=True).select_related('organization'))
    # Another Microsoft account was refused for the same e-mail address: the
    # linked one may not be the account's owner.
    link_requests = _by_user(AzureADLinkRequest.objects.filter(user_id__in=ids, status='pending'))
    rows = []
    for p in profiles:
        other = [r for r in link_requests.get(p.user_id, []) if r.object_id.lower() != p.azure_ad_oid.lower()]
        rows.append({
            'profile': p, 'user': p.user, 'memberships': memberships.get(p.user_id, []), 'conflicts': other,
            'own': p.user_id == viewer.pk, 'can_confirm': not p.user.is_superuser and p.user_id != viewer.pk,
            'no_password': not p.user.has_usable_password(), 'key': f'{p.user_id}:{p.azure_ad_oid}',
        })
    return rows


def _selected(request):
    """(user id, object id) pairs. The object id is the one the page showed,
    so a link that changed since then is never confirmed or removed."""
    out = []
    for value in request.POST.getlist('link')[:MAX_ROWS]:
        user_id, _, oid = value.partition(':')
        if user_id.isdigit() and oid:
            out.append((int(user_id), oid))
    return out


def _locked(user_id, oid):
    # MariaDB has FOR UPDATE but not FOR UPDATE OF. Keep the display query's
    # user join out of the lock and read the user only after locking the profile.
    return (_older_profiles().filter(user_id=user_id, azure_ad_oid=oid)
            .order_by('pk').select_for_update().first())


def confirm_link(user_id, oid, actor, request=None):
    """Keep an older link. False when it changed, or may not be confirmed."""
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    with transaction.atomic():
        profile = _locked(user_id, oid)
        if profile is None or profile.user.is_superuser or profile.user_id == actor.pk:
            return False
        profile.azure_ad_linked_at = timezone.now()
        profile.save(update_fields=['azure_ad_linked_at'])
        AuditLog.log(user=actor, action='update', object_type='User', object_id=user_id,
                     object_repr=str(profile.user), ip_address=get_client_ip(request) if request else None,
                     description='Older Microsoft sign-in link confirmed',
                     extra_data={'event': 'azure_sso_older_link_confirmed', 'tid': profile.azure_ad_tid, 'oid': oid})
    return True


def remove_link(user_id, oid, actor, request=None):
    """Remove an older link and end the account's web and mobile sessions."""
    from . import session_epoch
    from .azure_auth import unlink_identity
    with transaction.atomic():
        profile = _locked(user_id, oid)
        if profile is None or profile.user_id == actor.pk:
            return False
        unlink_identity(profile.user, actor, request=request)
        session_epoch.sign_out(profile.user, session_epoch.SCOPE_ALL, actor=actor, request=request,
                               reason='older Microsoft link removed', revoke_mobile=True)
    return True


def _superuser(request):
    if not request.user.is_superuser:
        from .role_audit import record_denied
        record_denied(request, 'azure_link_review')
        raise PermissionDenied('Superusers only.')


@login_required
@require_GET
def azure_link_review(request):
    from django_otp.plugins.otp_totp.models import TOTPDevice
    _superuser(request)
    return render(request, 'accounts/azure_link_review.html', {
        'rows': review_rows(request.user), 'max_rows': MAX_ROWS,
        'needs_otp': TOTPDevice.objects.filter(user=request.user, confirmed=True).exists(),
    })


def _reauth_error(request):
    from tech_access.protected import (
        confirmed_with_passkey,
        reauth_locked,
        verify_credentials,
    )
    if confirmed_with_passkey(request) and not reauth_locked(request.user):
        return ''
    return verify_credentials(request.user, request.POST.get('password', ''), request.POST.get('otp', ''),
                              request=request)


@login_required
@require_POST
def azure_link_review_action(request):
    _superuser(request)
    actions = {'confirm': (confirm_link, 'confirmed'), 'remove': (remove_link, 'removed')}
    if request.POST.get('action') not in actions:
        raise PermissionDenied('Unknown action.')
    apply, word = actions[request.POST['action']]
    chosen = _selected(request)
    if not chosen:
        messages.info(request, 'Select at least one account.')
        return redirect('accounts:azure_link_review')
    # Removing only narrows access; confirming keeps a way in.
    error = _reauth_error(request) if apply is confirm_link else ''
    if error:
        messages.error(request, error)
        return redirect('accounts:azure_link_review')
    done = sum(apply(user_id, oid, request.user, request=request) for user_id, oid in chosen)
    if done:
        messages.success(request, f'{done} link{"" if done == 1 else "s"} {word}.')
    if done < len(chosen):
        messages.warning(request, f'{len(chosen) - done} not changed: the link changed meanwhile, or it belongs to '
                                  'a superuser or to you.')
    return redirect('accounts:azure_link_review')


def system_warnings():
    from django.urls import reverse

    from core.models import SystemSetting
    if not SystemSetting.get_settings().azure_ad_enabled:
        return []
    n = usable_count()
    if not n:
        return []
    return [{
        'id': 'azure_older_links', 'severity': 'medium', 'category': 'sign_in',
        'title': f'{n} Microsoft sign-in link{"" if n == 1 else "s"} made by e-mail match to review',
        'detail': 'Linked automatically before v3.17.688. Confirm or remove each one.',
        'action_url': reverse('accounts:azure_link_review'), 'action_label': 'Review links', 'source_date': None,
    }]
