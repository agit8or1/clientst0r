"""152.14: the "Management portal" card on a connection's settings page."""
from django import template
from django.urls import NoReverseMatch, reverse

from integrations import portal_links

register = template.Library()


@register.inclusion_tag('integrations/_portal_link_card.html')
def portal_link_card(source_key, conn):
    """Where the connection's portal link goes now, and the editor for it.
    Draws nothing for a connection that is not saved yet."""
    if conn is None or not getattr(conn, 'pk', None):
        return {'show': False}
    edit_url = ''
    if portal_links.FIELD_BY_SOURCE.get(source_key) == 'management_portal_url':
        try:
            edit_url = reverse('integrations:portal_link_edit', args=[source_key, conn.pk])
        except NoReverseMatch:
            edit_url = ''
    return {'show': True, 'portal': portal_links.resolve(source_key, conn), 'edit_url': edit_url,
            'field': portal_links.FIELD_BY_SOURCE.get(source_key, '')}
