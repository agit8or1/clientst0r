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
    data.update(show=True, csrf_token=context.get('csrf_token'))
    return data
