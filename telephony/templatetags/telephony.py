"""Template tags for the phone system integration (roadmap 99.4–99.6).

Every tag renders nothing (or a plain tel: link) when telephony is off or the
user is not MSP staff, so pages look exactly as before for installs that
never turn it on. The on/off answer is cached on the request.
"""
from django import template

register = template.Library()


def _state(context):
    request = context.get('request')
    if request is None:
        return None, False
    cached = getattr(request, '_telephony_state', None)
    if cached is None:
        from telephony.access import is_staff
        from telephony.models import TelephonySettings
        user = getattr(request, 'user', None)
        cached = bool(user is not None and TelephonySettings.enabled_for_pages() and is_staff(user))
        request._telephony_state = cached
    return request, cached


def _can_call(request):
    cached = getattr(request, '_telephony_c2c', None)
    if cached is None:
        from telephony.views_calls import _has_click_to_call
        cached = request._telephony_c2c = _has_click_to_call(request.user)
    return cached


@register.inclusion_tag('telephony/_popup.html', takes_context=True)
def telephony_popup(context):
    request, on = _state(context)
    return {'on': on and _has_extension(request)}


def _has_extension(request):
    from telephony.models import TelephonyExtension
    return TelephonyExtension.objects.filter(user=request.user, connection__is_active=True).exists()


@register.inclusion_tag('telephony/_phone.html', takes_context=True)
def telephony_phone(context, number):
    """A tel: link, plus a click-to-call button when the user may use it."""
    request, on = _state(context)
    return {'number': number, 'can_call': bool(number) and on and _can_call(request)}


@register.inclusion_tag('telephony/_call_log.html', takes_context=True)
def telephony_call_log(context, contact=None, ticket=None, organization=None, limit=10):
    request, on = _state(context)
    if not on:
        return {'on': False}
    from telephony.access import visible_calls
    qs = visible_calls(request.user)
    if contact is not None:
        qs = qs.filter(contact=contact)
    elif ticket is not None:
        qs = qs.filter(ticket=ticket)
    elif organization is not None:
        qs = qs.filter(client_org=organization)
    else:
        return {'on': False}
    return {'on': True, 'calls': list(qs[:limit])}
