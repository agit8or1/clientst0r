"""
Shared helpers for org-scoped queries on the mobile API.

`accessible_org_ids(user)` returns the set of organization IDs the user
has an active Membership for. All list endpoints filter by this set so
a user from Org A cannot list / read rows from Org B even by guessing
the primary key.
"""
from __future__ import annotations

from django.contrib.auth.models import User


def accessible_org_ids(user: User):
    """Return the queryset of org IDs the user has active memberships in."""
    if not user or not user.is_authenticated:
        return []
    try:
        # 151.5 (S-06): a deactivated customer is out of reach on mobile,
        # as on the web and the REST API. Read once per request (the
        # authorization memo, dropped on any membership or organization
        # change): the dashboard asked three times (153.13, OPT-012).
        from accounts import authz_cache

        def read():
            return list(
                user.memberships.filter(is_active=True, organization__is_active=True)
                .values_list('organization_id', flat=True)
            )
        return list(authz_cache.memo(('member_org_ids', user.pk), read))
    except Exception:
        return []


def in_user_orgs(user: User, qs, field='organization_id'):
    """Filter `qs` to rows whose `field` is in the user's accessible orgs."""
    return qs.filter(**{f'{field}__in': accessible_org_ids(user)})


def perm_org_ids(user: User, perm: str):
    """Accessible org IDs narrowed to customers where the user holds `perm`.

    Role flags such as `vault_view` / `docs_view` / `assets_view` are
    per-customer: membership alone no longer implies the user may read a
    customer's passwords, documents or assets. `orgs_with_perm` returns None
    for every-customer reach (superusers, MSP staff whose global role grants
    it), in which case the membership scoping above is the only limit.
    """
    from accounts.permission_utils import orgs_with_perm
    base = accessible_org_ids(user)
    allowed = orgs_with_perm(user, perm)
    if allowed is None:
        return list(base)
    return [oid for oid in base if oid in allowed]


def has_any_perm(user: User, perm: str) -> bool:
    """True if `user` holds `perm` in at least one customer (or everywhere)."""
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, perm)
    return allowed is None or bool(allowed)


def readable_tickets(qs, user):
    """Narrow a Ticket queryset to what `user` may read, by the web's rules:
    MSP staff by `tickets_view` at each customer (accounts.permission_utils),
    customer users by the portal rule (psa.visibility)."""
    from accounts.permission_utils import filter_by_org_perm
    from psa.visibility import customer_visible_tickets, is_msp_staff
    if is_msp_staff(user):
        return filter_by_org_perm(qs, user, 'tickets_view')
    return customer_visible_tickets(qs, user)


def ticket_reach(qs, user, *, members_only=False):
    """`readable_tickets` of the customers the app shows `user`: their
    memberships and, for MSP staff unless `members_only`, the customers where
    a grant holds `tickets_view_all`."""
    from accounts.permission_utils import orgs_with_perm
    from psa.visibility import is_msp_staff
    ids = set(accessible_org_ids(user))
    if is_msp_staff(user) and not members_only:
        everywhere = orgs_with_perm(user, 'tickets_view_all')
        ids = None if everywhere is None else ids | everywhere
    if ids is not None:
        qs = qs.filter(organization_id__in=ids)
    return readable_tickets(qs, user)
