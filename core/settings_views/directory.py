"""Directory (LDAP) settings and connection test.

core.settings_views.directory: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from django.contrib import messages
from ..models import SystemSetting
from core.client_ip import get_client_ip
from .common import is_superuser


@login_required
@user_passes_test(is_superuser)
def settings_directory(request):
    """Directory services settings - LDAP and Azure AD."""
    settings = SystemSetting.get_settings()

    if request.method == 'POST':
        # LDAP Settings
        refusal, ldap_moved = _ldap_destination_refusal(settings, request.POST)
        if refusal:
            messages.error(request, refusal + ' Nothing was saved.')
            return redirect('core:settings_directory')
        _apply_ldap_post(settings, request.POST)
        ldap_errors, ldap_warnings = [], []
        if settings.ldap_enabled:
            from accounts.ldap_backend import (
                LDAP_AVAILABLE, LDAP_MISSING_MESSAGE, config_from_settings,
            )
            ldap_errors, ldap_warnings = config_from_settings(settings).validate()
            if not LDAP_AVAILABLE:
                ldap_errors.insert(0, LDAP_MISSING_MESSAGE)
            if ldap_errors:
                # Keep what was typed, but never switch on a broken config.
                settings.ldap_enabled = False

        # Azure AD Settings
        settings.azure_ad_enabled = request.POST.get('azure_ad_enabled') == 'on'
        settings.azure_ad_tenant_id = request.POST.get('azure_ad_tenant_id', settings.azure_ad_tenant_id)
        settings.azure_ad_client_id = request.POST.get('azure_ad_client_id', settings.azure_ad_client_id)

        # Only update client secret if provided
        azure_secret = request.POST.get('azure_ad_client_secret', '').strip()
        if azure_secret:
            # EncryptedTextField encrypts on save.
            settings.azure_ad_client_secret = azure_secret

        settings.azure_ad_redirect_uri = request.POST.get('azure_ad_redirect_uri', settings.azure_ad_redirect_uri)
        settings.azure_ad_auto_create_users = request.POST.get('azure_ad_auto_create_users') == 'on'
        if 'azure_ad_allowed_tenant_ids' in request.POST:
            from accounts.azure_auth import GUID_RE
            import re as _re
            raw = [t for t in _re.split(r'[\s,;]+', request.POST.get('azure_ad_allowed_tenant_ids', '').strip().lower()) if t]
            bad = [t for t in raw if not GUID_RE.match(t)]
            if bad:
                messages.warning(request, 'Ignored allowed tenants that are not tenant ID GUIDs: '
                                          + ', '.join(t[:40] for t in bad[:5]))
            settings.azure_ad_allowed_tenant_ids = '\n'.join(dict.fromkeys(t for t in raw if GUID_RE.match(t)))
        settings.azure_ad_sync_groups = request.POST.get('azure_ad_sync_groups') == 'on'

        settings.updated_by = request.user
        settings.save()
        from ..credential_destination import audit_destination_change
        audit_destination_change(request, settings, ldap_moved, 'core.SystemSetting', organization=None)

        if ldap_errors:
            messages.error(request, 'Settings saved, but LDAP sign-in was left OFF: '
                                    + ' '.join(ldap_errors))
        else:
            messages.success(request, 'Directory services settings updated successfully.')
        for warning in ldap_warnings:
            messages.warning(request, 'LDAP: ' + warning)
        return redirect('core:settings_directory')

    from accounts.ldap_backend import LDAP_AVAILABLE, LDAP_MISSING_MESSAGE
    return render(request, 'core/settings_directory.html', {
        'settings': settings,
        'current_tab': 'directory',
        'ldap_available': LDAP_AVAILABLE,
        'ldap_missing_message': LDAP_MISSING_MESSAGE,
        'ldap_group_type_choices': SystemSetting._meta.get_field('ldap_group_type').choices,
    })


_LDAP_TEXT_FIELDS = (
    'ldap_server_uri', 'ldap_bind_dn', 'ldap_user_search_base', 'ldap_user_search_filter',
    'ldap_require_group', 'ldap_staff_group', 'ldap_ca_cert_file', 'ldap_attr_username',
    'ldap_attr_email', 'ldap_attr_first_name', 'ldap_attr_last_name', 'ldap_group_type',
)


def _ldap_server_set(value):
    return {u.strip().rstrip('/').lower() for u in (value or '').replace(',', ' ').split() if u.strip()}


def _ldap_destination_refusal(settings, post):
    """51.149: the stored bind password is only sent to the directory server
    it was saved for. Returns (error or None, changes)."""
    from ..credential_destination import REENTER_MESSAGE, destination_changes, secrets_to_reenter
    after = {'ldap_server_uri': post.get('ldap_server_uri', '').strip()} if 'ldap_server_uri' in post else {}
    moved = destination_changes({'ldap_server_uri': settings.ldap_server_uri}, after)
    if post.get('ldap_clear_bind_password') == 'on':
        return None, moved   # nothing stored is reused
    # The field holds a list of servers. Removing or reordering saved servers sends the
    # password nowhere new; only a server that is not already saved needs it re-entered.
    if moved and _ldap_server_set(after.get('ldap_server_uri', '')) <= _ldap_server_set(settings.ldap_server_uri):
        return None, moved
    if secrets_to_reenter(moved, {'ldap_bind_password': post.get('ldap_bind_password', '')},
                          {'ldap_bind_password': bool(settings.ldap_bind_password)}):
        return 'LDAP bind password: ' + REENTER_MESSAGE, moved
    return None, moved


def _apply_ldap_post(settings, post):
    """Copy the LDAP form fields onto a SystemSetting instance (not saved).
    Callers check _ldap_destination_refusal() first."""
    settings.ldap_enabled = post.get('ldap_enabled') == 'on'
    for name in _LDAP_TEXT_FIELDS:
        if name in post:
            setattr(settings, name, post.get(name, '').strip())
    settings.ldap_start_tls = post.get('ldap_start_tls') == 'on'
    settings.ldap_verify_cert = post.get('ldap_verify_cert') == 'on'
    # Only replace the bind password when a new one is typed; an explicit
    # "clear" checkbox removes it (anonymous bind).
    if post.get('ldap_clear_bind_password') == 'on':
        settings.ldap_bind_password = ''
    else:
        ldap_password = post.get('ldap_bind_password', '').strip()
        if ldap_password:
            # EncryptedTextField encrypts on save.
            settings.ldap_bind_password = ldap_password


@login_required
@user_passes_test(is_superuser)
@require_POST
def settings_directory_ldap_test(request):
    """
    Test the LDAP settings currently in the form (falling back to the saved
    bind password when the field is blank): connect, bind, optionally look up
    a user. Never returns the bind password and never asks for a user password.
    """
    from django.http import JsonResponse
    from accounts.ldap_backend import config_from_settings, check_ldap_connection
    saved = SystemSetting.get_settings()
    # Work on an unsaved copy so testing never changes stored settings.
    draft = SystemSetting.objects.get(pk=saved.pk)
    # Never a typed server with the saved bind password (51.149).
    refusal, _moved = _ldap_destination_refusal(draft, request.POST)
    _apply_ldap_post(draft, request.POST)
    cfg = config_from_settings(draft)
    if refusal:
        # No connection is made. Settings that are wrong anyway are listed as well.
        errors, warnings = cfg.validate()
        message = refusal + ((' Also fix these settings: ' + ' '.join(errors)) if errors else '')
        return JsonResponse({'ok': False, 'message': message, 'steps': [], 'warnings': warnings})
    result = check_ldap_connection(cfg, username=request.POST.get('test_username', ''))
    try:
        from audit.models import AuditLog
        AuditLog.objects.create(
            user=request.user, username=request.user.username, action='update',
            description='LDAP connection test: ' + ('succeeded' if result['ok'] else 'failed'),
            ip_address=get_client_ip(request),
        )
    except Exception:
        pass
    return JsonResponse(result)
