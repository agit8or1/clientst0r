"""Profile, sessions, layout, quick actions, theme, password change and two-factor setup.

accounts.views.profile: moved verbatim from accounts/views.py (roadmap 153.71).
"""
import re
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth import update_session_auth_hash
from django.views.decorators.http import require_POST
from django.conf import settings as django_settings
from audit.models import AuditLog
from ..models import UserProfile
from ..context_processors import background_is_locked
from ..forms import UserProfileForm, PasswordChangeForm
from core.client_ip import get_client_ip
from .common import logger


@login_required
def profile(request):
    """
    User profile view showing memberships and personal info.
    """
    profile, created = UserProfile.objects.get_or_create(user=request.user)
    memberships = request.user.memberships.filter(is_active=True).select_related('organization')

    return render(request, 'accounts/profile.html', {
        'profile': profile,
        'memberships': memberships,
        'mobile_sessions': _active_mobile_sessions(request.user),
        **_azure_link_context(request.user),
    })


def _azure_link_context(user):
    """Microsoft sign-in link status for the profile and user pages (v3.17.688)."""
    try:
        from ..azure_auth import AzureOAuthClient
        enabled = AzureOAuthClient().is_enabled()
    except Exception:
        enabled = False
    from django_otp.plugins.otp_totp.models import TOTPDevice
    from ..models import AzureADLinkRequest
    return {
        'azure_sso_enabled': enabled,
        'azure_link_needs_otp': TOTPDevice.objects.filter(user=user, confirmed=True).exists(),
        'azure_link_requests': list(AzureADLinkRequest.objects.filter(user=user, status='pending')[:10]),
    }


def _active_mobile_sessions(user):
    try:
        from api_mobile.models import MobileAuthToken
        return list(MobileAuthToken.active_for(user))
    except Exception:
        return []


@login_required
@require_POST
def mobile_sessions_revoke(request, user_id=None):
    """Sign out every mobile-app session of a user.

    Without `user_id`: the requesting user's own sessions. With it: an
    administrator ending another user's sessions (superuser only — the same
    rule as the rest of the user-management pages).
    """
    from api_mobile.models import MobileAuthToken
    from audit.models import AuditLog

    if user_id is None or user_id == request.user.id:
        target = request.user
        back = redirect('accounts:profile')
    else:
        if not request.user.is_superuser:
            messages.error(request, "You don't have permission to manage this user's sessions.")
            return redirect('core:dashboard')
        target = get_object_or_404(User, id=user_id)
        back = redirect('accounts:user_detail', user_id=target.id)

    n = MobileAuthToken.revoke_all_for(target)
    try:
        AuditLog.log(
            user=request.user, action='update',
            object_type='user', object_id=target.pk, object_repr=target.username,
            description=f'Signed out {n} mobile app session(s) of {target.username}',
            extra_data={'op': 'revoke_all_mobile_sessions', 'revoked': n},
        )
    except Exception:
        pass
    messages.success(request, f'Signed out {n} mobile app session(s).')
    return back


def _wants_mobile_revoke(request, default):
    """The 'also sign out the mobile app' choice. The forms send a hidden 0
    before the checkbox's 1, so the last value wins; absent = `default`."""
    values = request.POST.getlist('revoke_mobile')
    if not values:
        return default
    return values[-1] in ('1', 'on', 'true')


@login_required
@require_POST
def sessions_sign_out(request):
    """The signed-in user ends their own web sessions.

    scope=others (default): every other browser; this one stays signed in.
    scope=all: every browser, this one too; mobile app sessions are revoked
    as well unless the user unticks it.
    Only ever acts on request.user (no user id is read from the request).
    """
    from .. import session_epoch
    scope = session_epoch.SCOPE_ALL if request.POST.get('scope') == 'all' else session_epoch.SCOPE_OTHERS
    user = request.user
    revoke_mobile = _wants_mobile_revoke(request, default=(scope == session_epoch.SCOPE_ALL))
    n = session_epoch.sign_out(user, scope, actor=user, request=request,
                               reason='signed out by the user', revoke_mobile=revoke_mobile)
    if scope == session_epoch.SCOPE_ALL:
        return redirect(django_settings.LOGIN_URL)
    msg = 'Signed out of all other web sessions.'
    if revoke_mobile:
        msg += f' {n} mobile app session(s) signed out.'
    messages.success(request, msg)
    return redirect('accounts:profile')


@login_required
@require_POST
def user_sessions_sign_out(request, user_id):
    """An administrator signs another user out of every web session (and,
    by default, the mobile app). Superuser only, like the rest of the user
    pages, and needs the administrator's password (+ authenticator code)
    confirmed within the last few minutes (tech_access.protected)."""
    from tech_access.protected import has_fresh_auth, reauthenticate
    from .. import session_epoch

    if not request.user.is_superuser:
        messages.error(request, "You don't have permission to manage this user's sessions.")
        return redirect('core:dashboard')
    target = get_object_or_404(User, id=user_id)
    password = request.POST.get('password', '')
    if password:
        err = reauthenticate(request, password, request.POST.get('otp', ''))
        if err:
            messages.error(request, err)
            return redirect('accounts:user_detail', user_id=target.id)
    if not has_fresh_auth(request):
        messages.error(request, 'Confirm your password to sign this user out everywhere.')
        return redirect('accounts:user_detail', user_id=target.id)

    revoke_mobile = _wants_mobile_revoke(request, default=True)
    n = session_epoch.sign_out(target, session_epoch.SCOPE_ALL, actor=request.user, request=request,
                               reason='signed out by an administrator', revoke_mobile=revoke_mobile)
    if target.pk == request.user.pk:
        return redirect(django_settings.LOGIN_URL)
    msg = f"Signed {target.username} out of every web session."
    if revoke_mobile:
        msg += f' {n} mobile app session(s) signed out.'
    messages.success(request, msg)
    return redirect('accounts:user_detail', user_id=target.id)


@login_required
def profile_edit(request):
    """
    Edit user profile and personal information.
    """
    profile, created = UserProfile.objects.get_or_create(user=request.user)

    # v3.17.527: when an administrator has set a system-wide background policy,
    # the profile's background controls render inside a disabled <fieldset>, and
    # a disabled fieldset submits nothing at all. `background_mode` is a required
    # form field, so left alone that means the user cannot save their profile —
    # not merely that their background gets blanked. Substituting the stored
    # values into the POST fixes both: the form validates, and it writes back
    # exactly what was already there.
    locked = background_is_locked()
    post_data = request.POST
    if locked and request.method == 'POST':
        post_data = request.POST.copy()
        post_data['background_mode'] = profile.background_mode
        post_data['background_color'] = profile.background_color
        post_data['preset_background'] = profile.preset_background

    if request.method == 'POST':
        form = UserProfileForm(post_data, request.FILES, instance=profile, user=request.user)
        form.request = request  # password + passkey confirmation (tech_access.protected)
        if form.is_valid():
            # Save normally: this form's save() also writes first_name/last_name/
            # email onto the User, which commit=False would skip.
            form.save()
            messages.success(request, 'Profile updated successfully.')
            if getattr(form, 'email_proposal', None):
                messages.info(request, 'Your new e-mail address takes effect once another administrator '
                                       'approves it. Your current address has been told.')
            if getattr(form, 'email_to_confirm', None):
                from ..email_change import send_link
                problem = send_link(request.user, form.email_to_confirm, request)
                if problem:
                    messages.error(request, problem)
                else:
                    messages.info(request, f'We sent a link to {form.email_to_confirm}. Your e-mail address '
                                           'changes when you open it.')
            return redirect('accounts:profile')
    else:
        form = UserProfileForm(instance=profile, user=request.user)

    from tech_access.services import pending_email_change
    return render(request, 'accounts/profile_edit.html', {
        'form': form,
        'profile': profile,
        'email_protected': form.email_change_protected(),
        'email_pending': pending_email_change(request.user),
        'email_needs_otp': _has_otp_device(request.user),
    })


@login_required
def email_change_confirm(request, token):
    """Opened from the link sent to a new address (accounts.email_change).
    The change itself is a POST, so a mail scanner opening links changes nothing."""
    from ..email_change import apply_change, read_token
    if request.method == 'POST':
        problem = apply_change(request.user, token, request)
        if problem:
            messages.error(request, problem)
        else:
            messages.success(request, 'Your e-mail address was changed.')
        return redirect('accounts:profile')
    return render(request, 'accounts/email_change_confirm.html', {'new_email': read_token(request.user, token)})


@login_required
@require_POST
def workspace_layout_set(request):
    """Account menu: set the Workspace layout (113.9). Layout only."""
    from django.utils.http import url_has_allowed_host_and_scheme
    level = request.POST.get('workspace_level')
    if level in dict(UserProfile.WORKSPACE_LEVEL_CHOICES):
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        profile.workspace_level = level
        profile.save(update_fields=['workspace_level'])
    nxt = request.POST.get('next') or ''
    if not (nxt and url_has_allowed_host_and_scheme(
            nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure())):
        return redirect('accounts:profile')
    return redirect(nxt)


def _has_otp_device(user):
    # Same devices tech_access.protected.verify_credentials checks.
    from django_otp.plugins.otp_totp.models import TOTPDevice
    return TOTPDevice.objects.filter(user=user, confirmed=True).exists()


@login_required
def quick_actions_edit(request):
    """
    v3.17.230: customize the dashboard Quick Actions tile set.

    POST keys: `selected[]` (list of action keys, in user-preferred order
    as the JS submits them — drag-to-reorder works in the form).
    """
    from core.quick_actions import (
        QUICK_ACTIONS_REGISTRY, DEFAULT_QUICK_ACTION_KEYS, action_allowed, clean_keys, get_action)
    profile, _ = UserProfile.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        if 'reset' in request.POST:
            profile.quick_actions_config = []
            profile.save(update_fields=['quick_actions_config'])
            messages.success(request, 'Quick Actions reset to defaults.')
            return redirect('accounts:quick_actions_edit')
        # Known keys only, each once, capped (core.quick_actions.clean_keys).
        valid = clean_keys(request.POST.getlist('selected'))
        profile.quick_actions_config = valid
        profile.save(update_fields=['quick_actions_config'])
        messages.success(request, f'Saved {len(valid)} Quick Actions.')
        return redirect('accounts:quick_actions_edit')

    saved = profile.quick_actions_config or []
    if not saved:
        saved = list(DEFAULT_QUICK_ACTION_KEYS)
    saved_keys = clean_keys(saved)
    saved_set = set(saved_keys)

    selected = []
    for k in saved_keys:
        action = get_action(k)
        if action:
            selected.append({'key': k, 'label': action['label'], 'icon': action['icon']})

    available = []
    for action in QUICK_ACTIONS_REGISTRY:
        # Offer only shortcuts whose page would let this user in (the
        # dashboard drops the others when it renders).
        if action['key'] not in saved_set and action_allowed(action, request):
            available.append({
                'key': action['key'],
                'label': action['label'],
                'icon': action['icon'],
                'tooltip': action.get('tooltip', ''),
            })

    return render(request, 'accounts/quick_actions_edit.html', {
        'selected': selected,
        'available': available,
        'profile': profile,
    })


@login_required
def toggle_theme(request):
    """
    Toggle between light and dark theme.
    AJAX endpoint that switches theme and returns JSON response.

    v3.17.677: a dark palette (Professional Dark, Dark, Dracula, Monokai)
    switches to Default Blue; anything else, Nord included (it is a light
    palette), switches to Professional Dark.

    113.5: the System theme is light or dark depending on the device, which
    only the browser knows; the page posts {"dark": true|false} (what it is
    showing) and the toggle goes to the other one. Without it, System counts
    as light.
    """
    import json

    from django.http import JsonResponse

    from ..context_processors import SYSTEM_THEME, TOGGLE_DARK_THEME, TOGGLE_LIGHT_THEME, is_dark_theme

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    profile, created = UserProfile.objects.get_or_create(user=request.user)

    if profile.theme == SYSTEM_THEME:
        try:
            showing_dark = json.loads(request.body or b'{}').get('dark') is True
        except (ValueError, AttributeError):
            showing_dark = False
    else:
        showing_dark = is_dark_theme(profile.theme)
    profile.theme = TOGGLE_LIGHT_THEME if showing_dark else TOGGLE_DARK_THEME
    profile.save(update_fields=['theme'])

    return JsonResponse({'success': True, 'theme': profile.theme})


@login_required
def password_change(request):
    """
    Change user password.
    """
    if request.method == 'POST':
        form = PasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            try:
                # Save OTP device state before password change
                otp_device_id = request.session.get('_auth_user_otp_device_id')

                user = form.save()

                # CRITICAL: Update session to prevent logout after password change
                update_session_auth_hash(request, user)

                # Restore OTP verification state if it existed
                if otp_device_id:
                    request.session['_auth_user_otp_device_id'] = otp_device_id
                    request.session.modified = True

                # Every other web session of the account ends (this one stays).
                from .. import session_epoch
                session_epoch.sign_out(user, session_epoch.SCOPE_OTHERS, actor=user, request=request,
                                       reason='password changed')

                messages.success(request, 'Your password was successfully updated! '
                                          'Your other sessions have been signed out.')
                return redirect('accounts:profile')
            except Exception as e:
                messages.error(request, f'Error updating password: {str(e)}')
        else:
            # Form has validation errors - they will be displayed in template
            messages.error(request, 'Please correct the errors below.')
    else:
        form = PasswordChangeForm(request.user)

    return render(request, 'accounts/password_change.html', {
        'form': form,
    })


_TOTP_ENROL_AAD = 'accounts.session.totp_secret'


def _pending_totp_secret(request):
    """The not-yet-confirmed TOTP secret from the session, or None."""
    from vault.secret_fields import is_sealed, unseal
    value = request.session.get('totp_secret')
    if not value or not is_sealed(value):
        return None
    try:
        return unseal(value, _TOTP_ENROL_AAD)
    except Exception:
        return None


@login_required
def two_factor_setup(request):
    """
    Setup 2FA/TOTP for user account.
    """
    from django_otp.plugins.otp_totp.models import TOTPDevice

    profile, created = UserProfile.objects.get_or_create(user=request.user)

    # Check for inconsistent state: profile says 2FA enabled but no TOTPDevice
    # This can happen if user enabled 2FA before TOTPDevice integration was added
    has_device = TOTPDevice.objects.filter(user=request.user, confirmed=True).exists()
    if profile.two_factor_enabled and not has_device:
        # Auto-fix: reset profile state to match device state
        profile.two_factor_enabled = False
        profile.save()
        messages.warning(request, '2FA configuration was inconsistent and has been reset. Please enable 2FA again.')

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'enable':
            # Generate new TOTP secret
            import pyotp
            secret = pyotp.random_base32()

            # Kept in the session until the code is confirmed — encrypted,
            # since sessions live in the database too.
            from vault.secret_fields import seal
            request.session['totp_secret'] = seal(secret, _TOTP_ENROL_AAD)

            # Generate QR code URL
            totp_uri = pyotp.totp.TOTP(secret).provisioning_uri(
                name=request.user.email or request.user.username,
                issuer_name='Clientst0r'
            )

            # Drawn here: the URI carries the secret, so it never goes to an
            # outside QR service.
            import qrcode
            import qrcode.image.svg
            qr_svg = qrcode.make(totp_uri, image_factory=qrcode.image.svg.SvgPathImage,
                                 box_size=8).to_string().decode()
            qr_svg = re.sub(r'^<svg width="[^"]+" height="[^"]+"', '<svg width="200" height="200"', qr_svg)

            return render(request, 'accounts/two_factor_setup.html', {
                'profile': profile,
                'secret': secret,
                'totp_uri': totp_uri,
                'totp_qr_svg': qr_svg,
                'step': 'verify',
            })

        elif action == 'verify':
            # Verify TOTP code
            secret = _pending_totp_secret(request)
            code = request.POST.get('code')

            if secret and code:
                import pyotp
                import base64
                from django_otp.plugins.otp_totp.models import TOTPDevice

                totp = pyotp.TOTP(secret)

                if totp.verify(code, valid_window=1):
                    # Convert base32 secret to hex (TOTPDevice expects hex-encoded keys)
                    key_bytes = base64.b32decode(secret)
                    hex_key = key_bytes.hex()

                    # Create or update TOTPDevice for django-two-factor-auth
                    device, created = TOTPDevice.objects.get_or_create(
                        user=request.user,
                        name='default',
                        defaults={'key': hex_key, 'confirmed': True}
                    )
                    if not created:
                        # Update existing device
                        device.key = hex_key
                        device.confirmed = True
                        device.save()

                    # Save to profile for compatibility
                    profile.two_factor_enabled = True
                    profile.two_factor_method = 'totp'
                    profile.save()

                    # Clear session
                    del request.session['totp_secret']

                    # This session just proved the code: mark it verified, or
                    # the 2FA middleware would end it on the next page.
                    from django_otp import login as otp_login
                    otp_login(request, device)

                    _audit_two_factor(request, 'enabled')

                    # Recovery codes straight away, shown once (stored hashed).
                    from ..otp_views import generate_backup_codes, render_fresh_backup_codes
                    codes = generate_backup_codes(request.user)
                    return render_fresh_backup_codes(request, codes, context={'just_enabled': True})
                else:
                    messages.error(request, 'Invalid code. Please try again.')

        elif action == 'disable':
            from core.security_policy import require_2fa
            if require_2fa():
                # The install requires 2FA: removing it is refused here (the
                # middleware would force a new enrolment anyway).
                messages.error(request, 'Two-factor sign-in is required on this installation '
                                        'and cannot be turned off.')
                _audit_two_factor(request, 'disable_refused', success=False,
                                  reason='two-factor required by policy')
                return redirect('accounts:two_factor_setup')
            if not _confirms_identity(request.user, request.POST.get('confirm_password') or '',
                                      request.POST.get('confirm_code') or ''):
                messages.error(request, 'To turn off 2FA, enter your current password or a valid '
                                        'code from your authenticator app or a recovery code.')
                _audit_two_factor(request, 'disable_refused', success=False,
                                  reason='password or code not confirmed')
                return redirect('accounts:two_factor_setup')

            # Every device: the authenticator and the recovery codes. A
            # leftover backup-code device would still count as 2FA.
            from django_otp import devices_for_user
            for device in list(devices_for_user(request.user, confirmed=None)):
                device.delete()

            # Update profile
            profile.two_factor_enabled = False
            profile.save()

            _audit_two_factor(request, 'disabled')
            messages.success(request, '2FA disabled. You will no longer be prompted for a code when logging in.')
            return redirect('accounts:profile')

    from core.security_policy import require_2fa
    from django_otp.plugins.otp_static.models import StaticToken
    return render(request, 'accounts/two_factor_setup.html', {
        'profile': profile,
        'step': 'initial',
        'two_factor_required': require_2fa(),
        'recovery_codes_left': StaticToken.objects.filter(device__user=request.user).count(),
    })


def _confirms_identity(user, password, code):
    """True when `password` is the user's current password, or `code` is a
    valid current code from one of their 2FA devices (authenticator or an
    unused recovery code, which is then spent)."""
    if password and user.has_usable_password() and user.check_password(password):
        return True
    code = (code or '').strip().replace(' ', '')
    if code:
        from django_otp import match_token
        return match_token(user, code) is not None
    return False


def _audit_two_factor(request, event, success=True, reason=''):
    extra = {'event': f'two_factor_{event}'}
    if reason:
        extra['reason'] = reason
    descriptions = {
        'enabled': 'Turned on two-factor sign-in',
        'disabled': 'Turned off two-factor sign-in',
        'disable_refused': 'Refused to turn off two-factor sign-in',
    }
    try:
        AuditLog.log(
            user=request.user, action='update', object_type='user',
            object_id=request.user.pk, object_repr=request.user.username,
            description=descriptions.get(event, event) + (f' ({reason})' if reason else ''),
            ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
            path=request.path, extra_data=extra, success=success,
        )
    except Exception:
        logger.exception('Audit entry for a two-factor change failed')
