"""
Passkey pages (Phase 111.1): manage passkeys, use one as the second factor
at sign-in, and confirm a sensitive action (step-up) with password + passkey.

JSON endpoints are POST only, CSRF protected and called from
static/js/passkeys.js (no inline script). Every registration, removal, use
and failure is audit-logged (accounts.passkeys.audit).
"""
import django_otp
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import passkeys
from .passkeys import PasskeyError


def _staff_only(request):
    from core.portal_surface import is_portal_user
    if is_portal_user(request.user):
        raise Http404


def _is_verified(request):
    fn = getattr(request.user, 'is_verified', None)
    return bool(fn()) if callable(fn) else False


def _safe_next(request, default):
    nxt = request.POST.get('next') or request.GET.get('next') or ''
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                                require_https=request.is_secure()):
        return nxt
    return default


def _error(request, exc, action, purpose, status=400):
    passkeys.audit(request, 'login_failed' if action != 'register' else 'update',
                   f'Passkey {action} refused ({exc.code})', success=False,
                   extra={'code': exc.code, 'purpose': purpose})
    return JsonResponse({'ok': False, 'error': exc.message, 'code': exc.code}, status=status)


def _fresh_or_reauth(request):
    """'' when the session confirmed the password (+ second factor) recently,
    or the posted password / code do so now; else why not."""
    from tech_access.protected import has_fresh_auth, reauthenticate
    if has_fresh_auth(request):
        return ''
    password = request.POST.get('password', '')
    if not password:
        return 'Confirm your password first.'
    return reauthenticate(request, password, request.POST.get('otp', ''))


# --- management ------------------------------------------------------------------

@login_required
def passkey_list(request):
    _staff_only(request)
    from tech_access.protected import has_fresh_auth
    from django_otp.plugins.otp_totp.models import TOTPDevice
    return render(request, 'accounts/passkeys.html', {
        'passkeys': passkeys.user_passkeys(request.user),
        'fresh_auth': has_fresh_auth(request),
        'has_totp': TOTPDevice.objects.filter(user=request.user, confirmed=True).exists(),
        'max_passkeys': passkeys.MAX_PASSKEYS,
    })


@login_required
@require_POST
def passkey_confirm(request):
    """Confirm the password (+ authenticator code) before adding or removing
    a passkey; a passkey-only user confirms on the step-up page instead."""
    _staff_only(request)
    error = _fresh_or_reauth(request)
    if error:
        messages.error(request, error)
    return redirect('accounts:passkeys')


@login_required
@require_POST
def passkey_register_options(request):
    _staff_only(request)
    from tech_access.protected import has_fresh_auth
    if not has_fresh_auth(request):
        return JsonResponse({'ok': False, 'error': 'Confirm your password first.', 'code': 'not_fresh'},
                            status=403)
    if passkeys.user_passkeys(request.user).count() >= passkeys.MAX_PASSKEYS:
        return JsonResponse({'ok': False, 'error': 'You have the maximum number of passkeys.',
                             'code': 'too_many'}, status=400)
    try:
        options = passkeys.registration_options(request)
    except PasskeyError as exc:
        return JsonResponse({'ok': False, 'error': exc.message, 'code': exc.code}, status=400)
    return JsonResponse({'ok': True, 'publicKey': options})


@login_required
@require_POST
def passkey_register(request):
    _staff_only(request)
    from tech_access.protected import has_fresh_auth
    if not has_fresh_auth(request):
        request.session.pop(passkeys.SESSION_CHALLENGE, None)
        return JsonResponse({'ok': False, 'error': 'Confirm your password first.', 'code': 'not_fresh'},
                            status=403)
    try:
        cred = passkeys.register(request, request.body)
    except PasskeyError as exc:
        return _error(request, exc, 'register', passkeys.PURPOSE_REGISTER)
    if not _is_verified(request):
        # First second factor on this session: the password was confirmed
        # moments ago and the passkey just proved presence, so the session
        # counts as verified with it (as after setting up an authenticator).
        django_otp.login(request, cred)
    passkeys.audit(request, 'create', f'Passkey "{cred.name}" registered', credential=cred,
                   extra={'alg': cred.alg, 'format': cred.attestation_format, 'aaguid': cred.aaguid})
    return JsonResponse({'ok': True, 'redirect': reverse('accounts:passkeys')})


@login_required
@require_POST
def passkey_delete(request, pk):
    _staff_only(request)
    cred = get_object_or_404(passkeys.user_passkeys(request.user), pk=pk)
    from tech_access.protected import has_fresh_auth
    if not has_fresh_auth(request):
        messages.error(request, 'Confirm your password before removing a passkey.')
        return redirect('accounts:passkeys')
    from core.security_policy import require_2fa
    from django_otp import devices_for_user
    others = [d for d in devices_for_user(request.user, confirmed=True)
              if not (d.__class__ is cred.__class__ and d.pk == cred.pk)
              and d.__class__.__name__ != 'StaticDevice']
    if require_2fa() and not others:
        messages.error(request, 'Two-factor sign-in is required: add an authenticator app or another '
                                'passkey before removing your last one.')
        return redirect('accounts:passkeys')
    name = cred.name
    passkeys.audit(request, 'delete', f'Passkey "{name}" removed', credential=cred)
    cred.delete()
    messages.success(request, f'Passkey "{name}" removed.')
    return redirect('accounts:passkeys')


# --- second factor at sign-in --------------------------------------------------------

def _verify_guard(request):
    if not request.user.is_authenticated:
        return redirect(reverse('two_factor:login'))
    if _is_verified(request):
        return redirect(_safe_next(request, reverse('core:dashboard')))
    if not passkeys.has_passkey(request.user):
        raise Http404
    return None


def passkey_verify(request):
    """Shown to a password-verified session whose second factor is a passkey
    (accounts.middleware.Enforce2FAMiddleware sends it here)."""
    guard = _verify_guard(request)
    if guard:
        return guard
    from django_otp.plugins.otp_totp.models import TOTPDevice
    if request.method == 'POST':
        # A recovery code instead of the passkey (lost or blocked passkey):
        # django-two-factor-auth only offers its backup step to users with a
        # TOTP default device.
        response = _verify_recovery_code(request)
        if response:
            return response
    return render(request, 'accounts/passkey_verify.html', {
        'next': _safe_next(request, ''),
        'has_totp': TOTPDevice.objects.filter(user=request.user, confirmed=True).exists(),
    })


def _verify_recovery_code(request):
    from django_otp.plugins.otp_static.models import StaticDevice
    code = (request.POST.get('recovery_code') or '').strip().replace(' ', '')
    device = None
    if code and len(code) <= 64:
        for candidate in StaticDevice.objects.filter(user=request.user, confirmed=True):
            if candidate.verify_is_allowed()[0] and candidate.verify_token(code):
                device = candidate
                break
    if device is None:
        passkeys.audit(request, 'login_failed', 'Recovery code refused on the passkey page', success=False,
                       extra={'code': 'bad_recovery_code'})
        if passkeys.record_failure(request) >= passkeys.MAX_VERIFY_FAILURES:
            logout(request)
            messages.error(request, 'Too many failed attempts. Sign in again.')
            return redirect(reverse('two_factor:login'))
        messages.error(request, 'That recovery code is not valid.')
        return None
    passkeys.clear_failures(request)
    django_otp.login(request, device)
    request.session['_auth_surface'] = 'staff'
    passkeys.audit(request, 'login', 'Signed in with a recovery code instead of a passkey',
                   extra={'purpose': 'recovery_code'})
    return redirect(_safe_next(request, reverse('core:dashboard')))


@require_POST
def passkey_verify_options(request):
    if not request.user.is_authenticated or _is_verified(request) or not passkeys.has_passkey(request.user):
        return JsonResponse({'ok': False, 'error': 'Not available.', 'code': 'not_available'}, status=403)
    try:
        return JsonResponse({'ok': True, 'publicKey': passkeys.authentication_options(
            request, passkeys.PURPOSE_SIGN_IN)})
    except PasskeyError as exc:
        return JsonResponse({'ok': False, 'error': exc.message, 'code': exc.code}, status=400)


@require_POST
def passkey_verify_finish(request):
    if not request.user.is_authenticated or _is_verified(request) or not passkeys.has_passkey(request.user):
        return JsonResponse({'ok': False, 'error': 'Not available.', 'code': 'not_available'}, status=403)
    try:
        cred = passkeys.authenticate(request, request.body, passkeys.PURPOSE_SIGN_IN)
    except PasskeyError as exc:
        response = _error(request, exc, 'sign-in', passkeys.PURPOSE_SIGN_IN)
        if passkeys.record_failure(request) >= passkeys.MAX_VERIFY_FAILURES:
            passkeys.audit(request, 'logout', 'Signed out after repeated passkey failures', success=False)
            logout(request)
            return JsonResponse({'ok': False, 'error': 'Too many failed attempts. Sign in again.',
                                 'code': 'too_many_failures', 'redirect': reverse('two_factor:login')},
                                status=403)
        return response
    passkeys.clear_failures(request)
    django_otp.login(request, cred)
    request.session['_auth_surface'] = 'staff'
    passkeys.audit(request, 'login', f'Signed in with passkey "{cred.name}" as second factor',
                   credential=cred, extra={'purpose': passkeys.PURPOSE_SIGN_IN})
    payload = _payload_next(request)
    return JsonResponse({'ok': True, 'redirect': payload})


def _payload_next(request):
    import json
    try:
        data = json.loads(request.body.decode('utf-8'))
        nxt = data.get('next') if isinstance(data, dict) else ''
    except (UnicodeDecodeError, ValueError):
        nxt = ''
    if isinstance(nxt, str) and nxt and url_has_allowed_host_and_scheme(
            nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return reverse('core:dashboard')


# --- step-up -----------------------------------------------------------------------

@login_required
def passkey_step_up(request):
    _staff_only(request)
    hardware = request.GET.get('hardware') == '1'
    context = {
        'next': _safe_next(request, ''),
        'has_passkey': passkeys.has_passkey(request.user),
        'hardware': hardware,
    }
    if hardware:
        from .hardware_keys import has_approved_key
        context['has_hardware_key'] = has_approved_key(request.user)
    return render(request, 'accounts/passkey_step_up.html', context)


@login_required
@require_POST
def passkey_step_up_options(request):
    _staff_only(request)
    try:
        return JsonResponse({'ok': True, 'publicKey': passkeys.authentication_options(
            request, passkeys.PURPOSE_STEP_UP, hardware_only=request.GET.get('hardware') == '1')})
    except PasskeyError as exc:
        return JsonResponse({'ok': False, 'error': exc.message, 'code': exc.code}, status=400)


@login_required
@require_POST
def passkey_step_up_finish(request):
    """Password + passkey with user verification → fresh authentication for
    the sensitive pages that ask for it (tech_access.protected)."""
    _staff_only(request)
    import json
    from tech_access.protected import _record_reauth_failure, mark_fresh_auth, reauth_locked
    if reauth_locked(request.user):
        # The step-up lockout (security review M1) covers this page too.
        request.session.pop(passkeys.SESSION_CHALLENGE, None)
        return JsonResponse({'ok': False, 'error': 'Too many failed attempts. Sign out and sign in again.',
                             'code': 'locked'}, status=403)
    try:
        data = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        data = None
    password = data.get('password') if isinstance(data, dict) else None
    if not isinstance(password, str) or not password or not request.user.check_password(password):
        # Consume the challenge so a wrong password cannot be retried against
        # it; counted towards the step-up lockout like any other wrong password.
        request.session.pop(passkeys.SESSION_CHALLENGE, None)
        _record_reauth_failure(request.user, request)
        return _step_up_failed(request, PasskeyError('bad_password', 'Password or passkey not accepted.'))
    try:
        cred = passkeys.authenticate(request, request.body, passkeys.PURPOSE_STEP_UP)
    except PasskeyError as exc:
        return _step_up_failed(request, exc)
    passkeys.clear_failures(request)
    # 151.11: the stamp names the key and its hardware class, re-checked on use by the vault policy.
    from .hardware_keys import current_class
    hardware_class = current_class(cred)
    mark_fresh_auth(request, via='passkey', credential_pk=cred.pk,
                    hardware_class='' if hardware_class == 'unverified' else hardware_class)
    passkeys.audit(request, 'login', f'Confirmed identity with password and passkey "{cred.name}"',
                   credential=cred, extra={'purpose': passkeys.PURPOSE_STEP_UP, 'hardware_class': hardware_class})
    return JsonResponse({'ok': True, 'redirect': _payload_next(request)})


def _step_up_failed(request, exc):
    response = _error(request, exc, 'step-up', passkeys.PURPOSE_STEP_UP)
    if passkeys.record_failure(request) >= passkeys.MAX_VERIFY_FAILURES:
        passkeys.audit(request, 'logout', 'Signed out after repeated step-up failures', success=False)
        logout(request)
        return JsonResponse({'ok': False, 'error': 'Too many failed attempts. Sign in again.',
                             'code': 'too_many_failures', 'redirect': reverse('two_factor:login')},
                            status=403)
    return response
