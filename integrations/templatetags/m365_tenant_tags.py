"""109.3: show the provisioning link only where the customer has its own
Microsoft 365 connection (no control without a target)."""
from django import template

register = template.Library()


@register.simple_tag
def m365_proposals_available(ticket):
    from integrations.models import M365Connection
    org_id = getattr(ticket, 'organization_id', None)
    return bool(org_id) and M365Connection.objects.filter(organization_id=org_id, is_active=True).exists()
