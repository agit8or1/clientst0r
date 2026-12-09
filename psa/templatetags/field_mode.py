"""{% field_visit_panel ticket %} — the Field Mode site-visit card on the
ticket page (roadmap 21.13; psa/field_mode.py)."""
from django import template

register = template.Library()


@register.inclusion_tag('psa/_field_visit_panel.html', takes_context=True)
def field_visit_panel(context, ticket):
    request = context.get('request')
    if request is None or not getattr(request.user, 'is_authenticated', False):
        return {'show': False}
    from psa.field_mode import ticket_panel_context
    data = ticket_panel_context(request, ticket)
    from core.offline_pages import offline_key as _offline_key
    data.update(show=True, csrf_token=context.get('csrf_token'), offline_key=_offline_key(request.user))
    return data


@register.simple_tag(takes_context=True)
def offline_key(context):
    """The signed-in user's opaque offline key (core/offline_pages.py). The
    device queue (static/js/field_mode.js) tags each item with it and only
    replays items of the user who is signed in."""
    request = context.get('request')
    from core.offline_pages import offline_key as _offline_key
    return _offline_key(getattr(request, 'user', None))
