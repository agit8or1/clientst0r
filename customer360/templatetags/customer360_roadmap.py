"""116.20: on a ticket, project, quote, requisition or opportunity created
from a Customer 360 technology roadmap item, a link back to that item.

``{% load customer360_roadmap %}{% roadmap_origin obj %}`` renders nothing
unless the viewer may read the item's customer in Customer 360
(customer360.access.can_view); one query on a target's reverse relation."""
from django import template
from django.urls import reverse

register = template.Library()


def origin_links(request, obj):
    if request is None or obj is None or not getattr(obj, 'pk', None):
        return []
    manager = getattr(obj, 'c360_roadmap_items', None)
    if manager is None:
        return []
    from customer360 import access
    links = []
    for item in manager.filter(archived=False).select_related('organization').order_by('title')[:10]:
        if access.can_view(request, item.organization):
            links.append({'title': item.title, 'status': item.get_status_display(),
                          'url': reverse('customer360:roadmap_detail', args=[item.organization_id, item.pk])})
    return links


@register.inclusion_tag('customer360/_roadmap_origin.html', takes_context=True)
def roadmap_origin(context, obj):
    return {'roadmap_links': origin_links(context.get('request'), obj)}
