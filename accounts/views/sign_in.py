"""Lockout page, old portal invite link and staff sign-in.

accounts.views.sign_in: moved verbatim from accounts/views.py (roadmap 153.71).
"""
from django.shortcuts import render
from django import forms as _forms  # noqa: E402
from django.contrib.auth.forms import AuthenticationForm as _AuthenticationForm  # noqa: E402
from two_factor.forms import (  # noqa: E402
    AuthenticationTokenForm as _AuthenticationTokenForm,
    BackupTokenForm as _BackupTokenForm,
)
from two_factor.views.core import LoginView as _TwoFactorLoginView  # noqa: E402


def lockout(request):
    """
    Custom account-locked page shown after too many failed login attempts.
    Provides remaining lockout time and auto-redirects once the lockout expires.
    """
    from django.utils import timezone
    from axes.models import AccessAttempt
    from core import security_policy

    cooloff = security_policy.lockout_cooloff()
    cooloff_minutes = int(cooloff.total_seconds() // 60)
    if cooloff_minutes >= 60 and cooloff_minutes % 60 == 0:
        hours = cooloff_minutes // 60
        cooloff_display = f"{hours} hour{'s' if hours != 1 else ''}"
    else:
        cooloff_display = f"{cooloff_minutes} minute{'s' if cooloff_minutes != 1 else ''}"
    failure_limit = security_policy.lockout_failure_limit()
    # The same address django-axes records (AXES_CLIENT_IP_CALLABLE).
    from core.proxy_headers import client_ip_for_axes
    ip = client_ip_for_axes(request)

    unlock_time = None
    time_remaining = None
    unlock_timestamp = None

    attempt = AccessAttempt.objects.filter(ip_address=ip).order_by('-attempt_time').first()
    if attempt:
        unlock_time = attempt.attempt_time + cooloff
        remaining = unlock_time - timezone.now()
        if remaining.total_seconds() > 0:
            total_minutes = int(remaining.total_seconds() / 60)
            if total_minutes >= 60:
                h = total_minutes // 60
                m = total_minutes % 60
                time_remaining = f"{h}h {m}m" if m else f"{h}h"
            else:
                time_remaining = f"{total_minutes} minute{'s' if total_minutes != 1 else ''}"
            unlock_timestamp = int(unlock_time.timestamp())

    return render(request, 'axes/lockout.html', {
        'cooloff_minutes': cooloff_minutes,
        'cooloff_display': cooloff_display,
        'failure_limit': failure_limit,
        'time_remaining': time_remaining,
        'unlock_time': unlock_time,
        'unlock_timestamp': unlock_timestamp,
    })


# ---------------------------------------------------------------------------
# Portal user invite — old link. Invitations sent before the portal had its
# own sign-in point here; the page now lives on the portal surface.
# ---------------------------------------------------------------------------

def portal_set_password(request, uidb64, token):
    """Redirect old invitation links to portal_auth:set_password."""
    from django.shortcuts import redirect
    from django.urls import reverse
    from core.portal_surface import portal_absolute_url
    path = reverse('portal_auth:set_password', kwargs={'uidb64': uidb64, 'token': token})
    return redirect(portal_absolute_url(path, request))


class StaffAuthenticationForm(_AuthenticationForm):
    """The staff sign-in form. Customer portal accounts (core.portal_surface.
    is_portal_user) are refused and pointed at the portal sign-in."""

    def clean(self):
        try:
            return super().clean()
        except _forms.ValidationError:
            # The former published installer password: say why, and how to recover.
            from accounts.default_password import REFUSED_MESSAGE, REQUEST_FLAG
            if getattr(self.request, REQUEST_FLAG, False):
                raise _forms.ValidationError(REFUSED_MESSAGE, code='published_password')
            raise

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        from core.portal_surface import is_portal_user, portal_login_url
        if is_portal_user(user):
            raise _forms.ValidationError(
                'This is the staff sign-in. Customer accounts sign in at the '
                'customer portal: %(url)s',
                code='portal_account',
                params={'url': portal_login_url(self.request)},
            )


class StaffLoginView(_TwoFactorLoginView):
    """two_factor's login wizard with StaffAuthenticationForm. Served at
    /account/login/ ahead of two_factor:login (config/urls.py)."""
    form_list = (
        (_TwoFactorLoginView.AUTH_STEP, StaffAuthenticationForm),
        (_TwoFactorLoginView.TOKEN_STEP, _AuthenticationTokenForm),
        (_TwoFactorLoginView.BACKUP_STEP, _BackupTokenForm),
    )

    @classmethod
    def get_prefix(cls, request, *args, **kwargs):
        # Field names stay "login_view-..." as with two_factor's own view.
        return 'login_view'

    def done(self, form_list, **kwargs):
        response = super().done(form_list, **kwargs)
        self.request.session['_auth_surface'] = 'staff'
        return response
