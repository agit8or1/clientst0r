"""Helpers shared by the settings views: superuser check, project and home paths, interval wording.

core.settings_views.common: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from django.conf import settings as django_settings
import os
import logging
import re


_HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


def _is_hex_color(value: str) -> bool:
    """Validate before storing — the value is interpolated into a style
    attribute, and `<input type=color>` is trivially bypassed by a hand-rolled
    POST."""
    return bool(value and _HEX_COLOR_RE.match(value))


logger = logging.getLogger('core')


def get_project_home():
    """Get the project home directory dynamically (works for any user)."""
    # Use Django's BASE_DIR which is the project root
    return str(django_settings.BASE_DIR)


def get_user_home():
    """Get the current user's home directory."""
    return os.path.expanduser('~')


def is_superuser(user):
    """Check if user is a superuser."""
    return user.is_superuser


def _every_minutes(minutes):
    """'every day', 'every 6 hours', 'every 90 minutes' for a task interval."""
    minutes = int(minutes or 0)
    for size, unit in ((1440, 'day'), (60, 'hour')):
        if minutes >= size and minutes % size == 0:
            n = minutes // size
            return f'every {unit}' if n == 1 else f'every {n} {unit}s'
    return 'every minute' if minutes == 1 else f'every {minutes} minutes'
