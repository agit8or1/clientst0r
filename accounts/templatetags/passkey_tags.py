"""{% passkey_confirm_link %}: next to a password + authenticator-code
confirmation, a link to confirm with password + passkey instead (111.1).
Renders nothing for a user without a passkey."""
from urllib.parse import urlencode

from django import template
from django.urls import reverse
from django.utils.html import format_html

register = template.Library()


@register.simple_tag(takes_context=True)
def passkey_confirm_link(context):
    request = context.get('request')
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return ''
    from accounts.passkeys import has_passkey
    if not has_passkey(user):
        return ''
    url = reverse('accounts:passkey_step_up') + '?' + urlencode({'next': request.get_full_path()})
    return format_html(
        '<a class="small passkey-confirm-link" href="{}">Confirm with a passkey instead</a>'
        '<span class="visually-hidden"> — afterwards submit without the password</span>', url)
