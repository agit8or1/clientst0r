"""Portal navigation link for the Customer 360 profile page (116.26)."""
from django import template

register = template.Library()


@register.filter
def c360_portal_profile(request):
    try:
        from customer360.portal_exposure import portal_nav_enabled
        return portal_nav_enabled(request)
    except Exception:  # noqa: BLE001 — the navigation never breaks a portal page
        return False
