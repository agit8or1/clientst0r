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


@register.simple_tag
def offline_evidence_attrs(ticket):
    """Data attributes that let static/js/ticket_offline_evidence.js keep a
    photo or file captured offline in the device queue (21.1): the replay
    endpoint, the ticket and the server's upload limits (size and the
    attachment type allow-list), so the device refuses what the server would."""
    from django.urls import reverse
    from django.utils.html import format_html

    from psa.attachment_rules import TYPES_BY_EXT
    from psa.views._common import ATTACHMENT_MAX_BYTES
    return format_html(
        ' data-offline-evidence-url="{}" data-offline-ticket="{}" data-max-bytes="{}" data-allowed-ext="{}"',
        reverse('psa:ticket_offline_attach', kwargs={'ticket_number': ticket.ticket_number}),
        ticket.ticket_number, ATTACHMENT_MAX_BYTES, ','.join(sorted(TYPES_BY_EXT)))
