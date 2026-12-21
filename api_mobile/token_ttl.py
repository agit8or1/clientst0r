"""
Mobile app token lifetime (roadmap 8.22).

``MOBILE_TOKEN_TTL_DAYS`` in ``.env`` sets how many days a mobile app token
stays valid after it is issued (sign-in or refresh). Unset or empty means the
default, 90 days. ``0`` means no expiry (tokens last until revoked); it has to
be written explicitly and the security features page shows it as a warning.
Any other value must be a whole number from 1 to 3650; an invalid value falls
back to the default and logs a warning (startup never fails on it).

Tokens issued before an expiry applied (installs before 8.22, or while the
value was 0) carry no expiry. They get one the first time expiry applies to
them — the upgrade migration (0004), or the auth check for a token that still
has none — computed by :func:`legacy_expiry`: last use (or issue, if never
used) plus the lifetime, but never sooner than ``LEGACY_GRACE_DAYS`` after
that moment, so an upgrade never signs a technician out mid-shift.

This module is imported by ``config/settings.py``: keep it free of Django
model and settings imports at module level.
"""
import logging
from datetime import timedelta

logger = logging.getLogger('security')

ENV_NAME = 'MOBILE_TOKEN_TTL_DAYS'
DEFAULT_TTL_DAYS = 90
MAX_TTL_DAYS = 3650
LEGACY_GRACE_DAYS = 7


def parse_ttl_days(raw, *, log=True):
    """Lifetime in days from the raw environment value.

    Returns ``(days, error)``: ``error`` is None for a valid or absent value,
    otherwise a short reason, and ``days`` is then the default."""
    if raw is None or str(raw).strip() == '':
        return DEFAULT_TTL_DAYS, None
    text = str(raw).strip()
    try:
        days = int(text)
    except ValueError:
        error = 'not a whole number'
    else:
        if days == 0 or 1 <= days <= MAX_TTL_DAYS:
            return days, None
        error = f'outside 0 or 1–{MAX_TTL_DAYS}'
    if log:
        logger.warning('%s=%r is invalid (%s); using the default of %d days.',
                       ENV_NAME, text[:40], error, DEFAULT_TTL_DAYS)
    return DEFAULT_TTL_DAYS, error


def settings_ttl_days(raw):
    """The value config/settings.py stores (an int; invalid → default + warning)."""
    return parse_ttl_days(raw)[0]


def active_ttl_days():
    """The lifetime in force: settings.MOBILE_TOKEN_TTL_DAYS, validated again
    so a hand-set or overridden value can't disable expiry by accident."""
    from django.conf import settings
    value = getattr(settings, ENV_NAME, None)
    if value is None:
        return DEFAULT_TTL_DAYS
    return parse_ttl_days(value)[0]


def legacy_expiry(created_at, last_used_at, ttl_days, now):
    """Expiry for a token that had none, from the moment expiry first applies
    (``now``). None when ``ttl_days`` is 0 (no expiry configured)."""
    if not ttl_days:
        return None
    anchor = max(t for t in (created_at, last_used_at) if t is not None)
    return max(anchor + timedelta(days=ttl_days), now + timedelta(days=LEGACY_GRACE_DAYS))
