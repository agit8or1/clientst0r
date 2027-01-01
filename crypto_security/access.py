"""The one access helper of Cryptographic Security (158).

Same rules as threat_exposure.access: nothing is reachable while the module is
off; MSP staff hold a permission per customer; a customer user holds only
CUSTOMER_KEYS, at their own customer, while customer visibility is on. A
record of another customer answers 404, like a missing one.
"""
from __future__ import annotations

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404 as _get_or_404

from . import switches

CUSTOMER_KEYS = frozenset({'crypto_view_executive'})
SETTINGS_PERM = 'crypto_disable_module'
# Switches on the settings page that need a permission of their own as well.
SWITCH_PERMS = {'ai_enabled': 'crypto_manage_ai', 'integrations_enabled': 'crypto_manage_integrations',
                'scheduled_assessments_enabled': 'crypto_schedule_assessments'}


def _active(user):
    return bool(user is not None and user.is_authenticated and user.is_active)


def is_staff(user):
    from psa.visibility import is_msp_staff
    return is_msp_staff(user)


def _customer_may(perm):
    return perm in CUSTOMER_KEYS and switches.feature_enabled('portal_enabled')


def org_ids(user, perm):
    """Customers where `user` holds `perm` (None = every customer)."""
    if not _active(user) or not switches.module_enabled():
        return set()
    if user.is_superuser:
        return None
    if not is_staff(user) and not _customer_may(perm):
        return set()
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, perm)
    return set() if allowed is None and not is_staff(user) else allowed


def has_perm(user, organization, perm) -> bool:
    if organization is None or not _active(user) or not switches.module_enabled():
        return False
    if user.is_superuser:
        return True
    from accounts.permission_utils import has_perm_for_org, user_has_org_perm
    if is_staff(user):
        return has_perm_for_org(user, organization, perm)
    return _customer_may(perm) and user_has_org_perm(user, organization, perm)


def can_manage_install(user, perm) -> bool:
    if not _active(user) or not switches.module_enabled():
        return False
    if user.is_superuser:
        return True
    from accounts.permission_utils import staff_holds_everywhere
    return is_staff(user) and staff_holds_everywhere(user, perm)


def require_org_perm(perm):
    """Login, module on and `perm` at the customer in the URL (`org_id`);
    the view receives `request.crypto_org`."""
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            from core.models import Organization
            if not switches.module_enabled():
                raise Http404('Cryptographic Security is turned off.')
            org = _get_or_404(Organization, pk=kwargs.get('org_id'))
            if not has_perm(request.user, org, perm):
                raise Http404('No such customer.')
            request.crypto_org = org
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


def require_staff_perm(perm):
    """Login, module on and `perm` at one customer or more; the view receives
    `request.crypto_org_ids` (None = every customer) and must filter by it."""
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not switches.module_enabled():
                raise Http404('Cryptographic Security is turned off.')
            allowed = org_ids(request.user, perm)
            if not is_staff(request.user) or not (allowed is None or allowed):
                raise PermissionDenied('This needs a Cryptographic Security permission.')
            request.crypto_org_ids = allowed
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


def require_install_perm(perm):
    """Login, module on and `perm` for every customer (or superuser)."""
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not switches.module_enabled():
                raise Http404('Cryptographic Security is turned off.')
            if not can_manage_install(request.user, perm):
                raise PermissionDenied('This needs the permission for every customer.')
            return view(request, *args, **kwargs)
        return wrapped
    return decorator
