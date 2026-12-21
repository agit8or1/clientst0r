"""Template helper for the co-managed IT portal links (roadmap 77.10)."""
from django import template

register = template.Library()


@register.filter
def portal_comanaged(request):
    """Whether the request's portal user is co-managed IT at the active
    customer (portal.comanaged.comanaged_access). Never breaks the layout."""
    try:
        from portal.comanaged import comanaged_access
        return comanaged_access(request) is not None
    except Exception:  # pragma: no cover
        return False
