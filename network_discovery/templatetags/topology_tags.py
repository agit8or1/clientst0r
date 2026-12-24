from django import template

from network_discovery import switch
from network_discovery.models import SwitchPortEntry, TopologyMove

register = template.Library()


@register.simple_tag
def topology_enabled():
    return switch.enabled()


@register.inclusion_tag('network_discovery/_asset_topology.html')
def asset_topology(asset):
    """Where a device is (port map) and where it has been (moves), labelled
    with source and as-of time. Renders nothing while the module is off."""
    if not switch.enabled():
        return {'show': False}
    return {
        'show': True,
        'entries': SwitchPortEntry.objects.filter(
            organization_id=asset.organization_id, device_asset=asset).select_related('switch_asset')[:10],
        'moves': TopologyMove.objects.filter(
            organization_id=asset.organization_id, device_asset=asset)
        .select_related('from_switch', 'to_switch')[:10],
    }
