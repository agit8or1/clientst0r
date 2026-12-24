"""Portal navigation link for the customer recovery report (74.11 / 77.8)."""
from django import template

register = template.Library()


@register.filter
def bm_portal_recovery(request):
    try:
        from backup_monitoring.portal_views import nav_target
        return nav_target(request)
    except Exception:  # noqa: BLE001 - the navigation never breaks a portal page
        return ''
