"""{% load service_intelligence %} — Service Intelligence on other pages.

    {% service_intelligence_panel ticket %}   the ticket panel (115.15)
    {% si_icon %}                              the one Service Intelligence icon class
"""
from django import template

from service_intelligence import branding
from service_intelligence.panel import _REGISTRY, sections_for

register = template.Library()


@register.inclusion_tag('service_intelligence/_ticket_panel.html', takes_context=True)
def service_intelligence_panel(context, ticket):
    """The collapsible panel, closed by default; nothing when no section is
    visible. Technicians only: customers never see it. The sections are
    loaded from service_intelligence:ticket_panel when the panel is first
    opened, so the ticket page pays no query for them (115.15)."""
    request = context.get('request')
    sections = []
    if _REGISTRY and ticket is not None and request is not None and context.get('is_msp_staff'):
        sections = sections_for(request, ticket)
    keys = {s.key for s in sections}
    return {
        'ticket': ticket, 'si_sections': sections,
        # 115.19: quick links to each capability, shown without opening the panel.
        'si_quick': {
            'analyze': bool(context.get('si_comm')),
            'ai_note': 'resolution_note' in keys,
            'suggestions': 'resolution_suggestions' in keys,
            'closure': 'quality' in keys,
        },
        'si_name': branding.NAME, 'si_icon': branding.ICON, 'si_tagline': branding.TAGLINE,
    }


@register.simple_tag
def si_icon():
    return branding.ICON


@register.simple_tag(takes_context=True)
def si_resolution_state(context, ticket):
    """115.5 / 115.6: what the Resolution Intelligence sections show
    (computed once per request)."""
    from service_intelligence.resolution_panel import state
    request = context.get('request')
    if request is None or ticket is None:
        return {}
    return state(request, ticket)


@register.simple_tag
def si_help(key):
    """115.17: contextual help for one capability ({} for an unknown key)."""
    from service_intelligence.help import entry
    return entry(key)
