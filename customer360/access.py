"""Who may see and change Customer 360 records.

* Customer 360 is for MSP staff only (psa.visibility.is_msp_staff). Customer
  users never see it: views answer 404, sections are hidden.
* Seeing a customer's records needs the customer inside the user's reach
  (core.tenancy.accessible_org_ids — client scope, access groups not
  included). Since 51.91 a membership outside a technician's client scope
  no longer opens Customer 360: memberships do not add to a global role
  (117.1), a staff member without one already reaches their memberships'
  customers inside the client scope, and the client workspace shows its
  data tabs only for customers the technician may switch to. The customer
  page itself (accounts.views.organization_detail) still shows the bare
  record to such a member.
* Changing records needs an existing role permission at that customer
  (``assets_edit`` by default: Customer 360 records are customer
  documentation, like assets and contacts), evaluated for that customer by
  accounts.permission_utils (global role, client scope, memberships and
  access groups).

Answers are memoized on the request, so a section's visibility test and the
page itself never repeat the work.
"""
from __future__ import annotations

DEFAULT_EDIT_PERM = 'assets_edit'


def _memo(request):
    memo = getattr(request, '_c360_access', None)
    if memo is None:
        memo = {}
        try:
            request._c360_access = memo
        except AttributeError:
            pass
    return memo


def is_staff(user):
    from psa.visibility import is_msp_staff
    return bool(user is not None and getattr(user, 'is_active', False) and is_msp_staff(user))


def can_view(request, org) -> bool:
    """May this request read Customer 360 records of `org`?"""
    if org is None:
        return False
    # 116.29: changes made while serving this request are this person's
    # (customer360.history: change history, change rules).
    from .history import set_actor_from_request
    set_actor_from_request(request)
    memo = _memo(request)
    key = ('view', org.pk)
    if key not in memo:
        memo[key] = _can_view(request, org)
    return memo[key]


def _can_view(request, org):
    user = request.user
    if not is_staff(user):
        return False
    if user.is_superuser:
        return True
    from core.tenancy import accessible_org_ids
    allowed = accessible_org_ids(request)
    return allowed is None or org.pk in allowed


def can_edit(request, org, perm: str = DEFAULT_EDIT_PERM) -> bool:
    """May this request change Customer 360 records of `org` that are
    governed by `perm`?"""
    if not can_view(request, org):
        return False
    memo = _memo(request)
    key = ('edit', org.pk, perm)
    if key not in memo:
        memo[key] = _can_edit(request, org, perm)
    return memo[key]


def _can_edit(request, org, perm):
    user = request.user
    if user.is_superuser:
        return True
    from accounts.permission_utils import has_perm_for_org
    return bool(has_perm_for_org(user, org, perm))


def get_org_or_404(request, org_id):
    """The customer `org_id` when this request may read it; 404 otherwise
    (customer users, customers outside reach, unknown ids alike)."""
    from django.http import Http404
    from django.shortcuts import get_object_or_404
    from core.models import Organization
    org = get_object_or_404(Organization, pk=org_id)
    if not can_view(request, org):
        raise Http404('No such customer.')
    return org


def require_edit(request, org, perm: str = DEFAULT_EDIT_PERM):
    from django.core.exceptions import PermissionDenied
    if not can_edit(request, org, perm):
        raise PermissionDenied('Your role may not change this customer\'s records.')
