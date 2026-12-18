"""Shared by the core views: stylesheet path, logger, superuser checks.

core.views.common: moved verbatim from core/views.py (roadmap 153.71).
"""
import logging
from django.http import JsonResponse


# Served from static/vendor so a CDN outage can't leave these pages unstyled.
BOOTSTRAP_CSS = 'vendor/bootstrap/5.3.0/css/bootstrap.min.css'

logger = logging.getLogger('core.views')


def is_superuser(user):
    """Check if user is a superuser."""
    return user.is_superuser


def _json_superuser_required(view):
    """For JSON endpoints a page polls: 401 {"error": "signed_out"} when not
    signed in, 403 {"error": "forbidden"} for a signed-in non-superuser, never
    a redirect to the login page (fetch() would follow it and get HTML)."""
    from functools import wraps

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated:
            return JsonResponse({'error': 'signed_out'}, status=401)
        if not is_superuser(user):
            return JsonResponse({'error': 'forbidden'}, status=403)
        return view(request, *args, **kwargs)
    return wrapped


def _superuser_test(user):
    """The mobile-app admin pages (build status and sideload builds):
    superusers. 117.44: the Django admin-site flag no longer opens them, and
    no technician grant covers installation builds."""
    return bool(user.is_active and user.is_superuser)
