"""SMS provider settings.

core.settings_views.sms: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from ..models import SystemSetting
import re
from .common import is_superuser


# The providers core/sms.py can send through (its provider_map).
SMS_SENDING_PROVIDERS = ('twilio', 'plivo', 'vonage', 'telnyx')

_E164 = re.compile(r'^\+[0-9]{1,15}$')


def _sms_set_token(request, settings_obj, token):
    """Store a new SMS token; False (with a message) when it cannot be encrypted."""
    from vault.encryption import get_master_key, EncryptionError
    try:
        get_master_key()  # the field encrypts on save
    except EncryptionError:
        messages.error(
            request,
            'Could not save SMS auth token: your APP_MASTER_KEY is invalid or missing. '
            'Run: python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())" '
            'and update APP_MASTER_KEY in your .env file.'
        )
        return False
    settings_obj.sms_auth_token = token
    return True


def _sms_page_context(settings_obj):
    from ..settings_provider_screens import SMS
    active = settings_obj.sms_provider
    tiles = []
    for spec in SMS.available:
        is_active = spec.key == active
        configured = is_active and bool(settings_obj.sms_auth_token) and bool(settings_obj.sms_from_number) and (
            'sms_account_sid' not in spec.required or bool(settings_obj.sms_account_sid))
        tiles.append({'spec': spec, 'url': SMS.new_url_for(spec), 'active': is_active,
                      'configured': configured, 'status': ''})
    return {
        'settings': settings_obj,
        'category': SMS,
        'setting_tiles': tiles,
        'sms_unsupported': active not in SMS_SENDING_PROVIDERS,
        'token_set': bool(settings_obj.sms_auth_token),
        'current_tab': 'sms',
    }


@login_required
@user_passes_test(is_superuser)
def settings_sms(request):
    """SMS overview: the on/off switch and a tile per provider; each
    provider's credentials are on its own screen (settings_sms_provider, 113.15)."""
    settings_obj = SystemSetting.get_settings()

    if request.method == 'POST':
        settings_obj.sms_enabled = request.POST.get('sms_enabled') == 'on'
        # Older forms and scripts post the provider and credentials here too:
        # a field that is not posted keeps its stored value.
        provider = request.POST.get('sms_provider', settings_obj.sms_provider)
        if provider not in SMS_SENDING_PROVIDERS:
            # Sinch and AWS SNS are listed in the model but core/sms.py cannot
            # send through them: saving one would make every send fail with
            # "SMS is not configured or enabled".
            messages.error(request, 'That SMS provider is not supported for sending. '
                                    'Choose Twilio, Plivo, Vonage or Telnyx.')
            return redirect('core:settings_sms')
        settings_obj.sms_provider = provider
        settings_obj.sms_account_sid = request.POST.get('sms_account_sid', settings_obj.sms_account_sid)
        settings_obj.sms_from_number = request.POST.get('sms_from_number', settings_obj.sms_from_number)

        # Only update auth token if provided
        sms_auth_token = request.POST.get('sms_auth_token', '').strip()
        if sms_auth_token and not _sms_set_token(request, settings_obj, sms_auth_token):
            return redirect('core:settings_sms')

        settings_obj.updated_by = request.user
        settings_obj.save()

        messages.success(request, 'SMS settings updated successfully.')
        return redirect('core:settings_sms')

    return render(request, 'core/settings_sms.html', _sms_page_context(settings_obj))


@login_required
@user_passes_test(is_superuser)
def settings_sms_provider(request, provider):
    """One SMS provider's screen: only its fields and help (113.15).

    Saving makes this provider the sending provider. Fields it does not use
    (Telnyx has no account SID) keep their stored values. When the provider
    changes, the stored token belonged to the previous provider, so a new one
    is required.
    """
    from django.http import Http404
    from ..settings_provider_screens import SMS

    spec = SMS.get(provider)
    if spec is None or spec.key not in SMS_SENDING_PROVIDERS:
        raise Http404('Unknown SMS provider')
    settings_obj = SystemSetting.get_settings()
    switching = settings_obj.sms_provider != spec.key

    if request.method == 'POST':
        data = {f: (request.POST.get(f) or '').strip() for f in spec.fields}
        # Every required field must be filled in; a blank token keeps the
        # stored one only while the provider stays the same.
        check = dict(data)
        if not switching and settings_obj.sms_auth_token and not check.get('sms_auth_token'):
            check['sms_auth_token'] = 'stored'
        missing = SMS.missing_required(spec, check, creating=True)
        if missing:
            messages.error(request, f'{spec.label} was not saved: {", ".join(missing)} required.')
            return redirect('core:settings_sms_provider', provider=spec.slug)
        number = data.get('sms_from_number', '')
        if number and not _E164.match(number):
            messages.error(request, 'The from phone number must be in E.164 format, for example +15551234567.')
            return redirect('core:settings_sms_provider', provider=spec.slug)
        if data.get('sms_auth_token') and not _sms_set_token(request, settings_obj, data['sms_auth_token']):
            return redirect('core:settings_sms_provider', provider=spec.slug)
        if 'sms_account_sid' in spec.fields:
            settings_obj.sms_account_sid = data['sms_account_sid']
        if 'sms_from_number' in spec.fields:
            settings_obj.sms_from_number = number
        settings_obj.sms_provider = spec.key
        settings_obj.updated_by = request.user
        settings_obj.save()
        messages.success(request, f'{spec.label} saved; SMS is sent through {spec.label}.')
        return redirect('core:settings_sms_provider', provider=spec.slug)

    ctx = _sms_page_context(settings_obj)
    ctx.update(SMS.screen_context(spec, heading=spec.label, switching=switching,
                                  active_label=dict(SystemSetting._meta.get_field('sms_provider').choices)
                                  .get(settings_obj.sms_provider, settings_obj.sms_provider)))
    return render(request, 'core/settings_sms.html', ctx)
