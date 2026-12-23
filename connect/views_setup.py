"""Settings -> Integrations -> Agit8or Connect: switch Connect on or off and
set the public address other applications reach this installation at.

Install-wide, so superusers only. Reachable while Connect is off (every other
Connect page answers 404 then). Turning Connect on, or changing the address
while it is on, needs the user's password (and authenticator code) again;
turning it off does not, and keeps every connection, customer link, event and
audit record. Nothing here contacts another application.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import redirect, render
from django.urls import reverse

from agit8or_connect import quick_connect as qc
from agit8or_connect.errors import ConnectError

from . import identity

ADDRESS_RULE = ('Use the https address other applications reach this installation at, in canonical form: lower '
                'case, no path, no trailing slash and no ":443" (for example https://psa.example.com).')


def _is_superuser(user):
    return bool(user.is_active and user.is_superuser)


def address_problem(url: str) -> str:
    """'' when `url` is a canonical https base (the grammar other
    applications compare byte for byte), else what is wrong."""
    if not url:
        return 'Set the public address before turning Agit8or Connect on. ' + ADDRESS_RULE
    try:
        _, port, path = qc.parse_https_url(url)
        qc.check_base(url, allowed_ports=(port,))
    except ConnectError:
        return ADDRESS_RULE
    return ADDRESS_RULE if path else ''


def _audit(request, before, after):
    from audit.models import AuditLog
    AuditLog.objects.create(
        action='update', object_type='agit8or_connect_settings', object_repr='Agit8or Connect',
        description=(f"Agit8or Connect {'on' if after['enabled'] else 'off'}"
                     f"{', public address ' + after['public_url'] if after['public_url'] else ''}"
                     f" (was {'on' if before['enabled'] else 'off'}"
                     f"{', ' + before['public_url'] if before['public_url'] else ''})"),
        user=request.user, username=request.user.get_username(),
        extra_data={'before': before, 'after': after}, path=request.path[:500])


def _change_problem(request, current, wanted) -> str:
    """'' when `wanted` may be saved, else the message to show."""
    from tech_access.protected import has_fresh_auth, reauthenticate
    # Turning it off never fails on the address; a new address is
    # checked even while off, so a wrong one is caught before it is used.
    url_changed = wanted['public_url'] != current['public_url']
    if wanted['enabled'] or (wanted['public_url'] and url_changed):
        problem = address_problem(wanted['public_url'])
        if problem:
            return problem
    needs_password = wanted['enabled'] and (not current['enabled'] or url_changed)
    if not needs_password or has_fresh_auth(request):
        return ''
    problem = reauthenticate(request, request.POST.get('password', ''), request.POST.get('otp', ''))
    if not problem:
        return ''
    return ('Re-enter your password (and authenticator code) to turn Agit8or Connect on or '
            'change its address. ' + problem)


def _saved_message(current, wanted) -> str:
    if wanted['enabled'] and not current['enabled']:
        return 'Agit8or Connect is on. Pair another application under Connected Applications.'
    if current['enabled'] and not wanted['enabled']:
        return ('Agit8or Connect is off. Connections, customer links and records '
                'are kept; other applications can no longer reach it.')
    return 'Agit8or Connect settings saved.'


def _save(request, s, current, wanted):
    from core.models import SystemSetting
    s.agit8or_connect_enabled = wanted['enabled']
    s.agit8or_connect_public_url = wanted['public_url']
    s.save(update_fields=['agit8or_connect_enabled', 'agit8or_connect_public_url', 'updated_at'])
    SystemSetting.forget_request_copy()
    _audit(request, current, wanted)
    messages.success(request, _saved_message(current, wanted))


@login_required
@user_passes_test(_is_superuser)
def settings_view(request):
    from core.models import SystemSetting
    s = SystemSetting.get_settings()
    current = {'enabled': bool(s.agit8or_connect_enabled), 'public_url': s.agit8or_connect_public_url or ''}
    error = ''
    form = dict(current)
    if request.method == 'POST':
        wanted = {'enabled': request.POST.get('enabled') == 'on',
                  'public_url': (request.POST.get('public_url') or '').strip()}
        form = wanted
        if wanted == current:
            messages.info(request, 'Nothing changed.')
            return redirect('agit8or_connect_settings')
        error = _change_problem(request, current, wanted)
        if not error:
            _save(request, s, current, wanted)
            return redirect('agit8or_connect_settings')
    return render(request, 'connect/setup.html', {
        'current': current, 'form': form, 'error': error, 'address_rule': ADDRESS_RULE,
        'forced_on': not current['enabled'] and identity.enabled(),
        'hub_url': reverse('connect:index'),
    })
