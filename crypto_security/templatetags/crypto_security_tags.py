from django import template

from crypto_security import panels, switches

register = template.Library()


@register.inclusion_tag('crypto_security/_asset_panel.html', takes_context=True)
def crypto_asset_panel(context, asset):
    """Cryptographic records of one asset; empty while the module is off or without permission."""
    request = context.get('request')
    if request is None or not switches.module_enabled():
        return {'panel': None}
    return {'panel': panels.asset_panel(request.user, asset)}
