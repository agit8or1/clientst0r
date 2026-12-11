"""Request-scoped tenancy helpers.

`accounts.permission_utils.user_has_perm` answers a *capability* question —
"does this user hold the flag on any active membership" — which is the right
question for "may they manage holidays at all" and the wrong one for "may they
manage *this* holiday". A view that gates on a capability and then looks a
record up by primary key alone is reachable across tenants by anyone holding
that capability anywhere.

These helpers supply the missing half. They sit on top of the existing
`core.utils.OrganizationManager` / `descendant_org_ids` rather than beside
them, so parent/child organization behaviour stays consistent with the rest of
the application.
"""
from __future__ import annotations

from django.db import models
from django.shortcuts import get_object_or_404

from core.utils import descendant_org_ids


def is_cross_tenant_user(request) -> bool:
    """True for principals entitled to see every tenant.

    Mirrors the rule already used by `psa.views._scoped_ticket_qs`: Django
    superusers and staff users operate across clients; everybody else is
    bounded by membership.
    """
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if not getattr(request, 'is_staff_user', False):
        return False
    # A technician whose client scope is narrowed is bounded by it; one
    # without a global role reaches only their memberships' customers, and
    # a global role limited to assigned / own records is not a reach over
    # every record (117.1 / 117.3).
    from accounts.permission_utils import staff_client_org_ids
    if staff_client_org_ids(user) is not None:
        return False
    profile = getattr(user, 'profile', None)
    return (getattr(profile, 'record_scope', 'organization') or 'organization') == 'organization'


def accessible_org_ids(request, perm: str | None = None) -> set[int] | None:
    """Organization ids this request may touch, or None for "all of them".

    None is deliberately distinct from an empty set: None means unrestricted,
    an empty set means "this user is a member of nothing" and must match no
    rows at all.

    Without `perm` this is the direct reach only (client scope, or
    memberships) and never includes access-group customers. Pass `perm` -
    the permission the rows are read under - to get exactly the customers
    where one single grant (global role, membership or access group) holds
    that permission over every record (accounts.permission_utils.
    orgs_with_perm, 117.1).
    """
    user = getattr(request, 'user', None)
    if perm:
        # Exactly the customers where one single grant holds `perm` over
        # every record (117.1): never one grant's permission with another
        # grant's customers.
        if user is None or not user.is_authenticated:
            return set()
        from accounts.permission_utils import orgs_with_perm
        return orgs_with_perm(user, perm)
    if is_cross_tenant_user(request):
        return None
    return _direct_accessible_org_ids(request)


def _direct_accessible_org_ids(request):
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated or not hasattr(user, 'memberships'):
        return set()

    if getattr(request, 'is_staff_user', False) and not getattr(user, 'is_superuser', False):
        from accounts.permission_utils import staff_client_org_ids
        scope = staff_client_org_ids(user)
        if scope is not None:
            return set(scope)

    ids: set[int] = set()
    for org_id in user.memberships.filter(is_active=True).values_list(
            'organization_id', flat=True):
        # Membership of a parent implies access to its descendants, matching
        # core.utils.OrganizationQuerySet.for_organization.
        ids.update(descendant_org_ids(org_id))
    return ids


def scope_to_request(queryset, request, field: str = 'organization', *,
                     include_global: bool = False, perm: str | None = None):
    """Narrow `queryset` to the organizations this request may touch.

    Some tenant-scoped models treat a NULL organization as "applies to every
    tenant" — `resourcing.Holiday` does this for national holidays. Those rows
    are readable by everyone, so read paths pass `include_global=True`.

    Write paths deliberately do not: editing a shared row changes it for every
    tenant, which is an administrator's decision rather than a member's. A
    non-cross-tenant user gets a 404 on those, exactly as they would for
    another tenant's row.
    """
    allowed = accessible_org_ids(request, perm=perm)
    if allowed is None:
        return queryset
    predicate = models.Q(**{f'{field}_id__in': allowed})
    if include_global:
        predicate |= models.Q(**{f'{field}__isnull': True})
    return queryset.filter(predicate)


def get_scoped_object_or_404(model_or_qs, request, *, field: str = 'organization',
                             include_global: bool = False, perm: str | None = None, **lookup):
    """`get_object_or_404`, bounded to the caller's organizations.

    Raises Http404 rather than PermissionDenied on purpose: a 404 does not
    confirm that the record exists in some other tenant.
    """
    qs = model_or_qs if hasattr(model_or_qs, 'filter') else model_or_qs._default_manager.all()
    return get_object_or_404(
        scope_to_request(qs, request, field=field, include_global=include_global, perm=perm),
        **lookup,
    )


def get_org_object_or_404(model_or_qs, org, *, field: str = 'organization',
                          **lookup):
    """`get_object_or_404`, scoped exactly the way the list pages are.

    This is the current-organization rule — the organization selected in the
    switcher, plus its descendants — and is deliberately *not*
    `get_scoped_object_or_404` above, which spans every organization the user
    is a member of. PSA and resourcing want that wider rule and say so; the
    per-client pages do not, and widening them here would let a member of two
    clients open the unselected one's record by URL.

    It exists because the two halves had drifted apart. A list page runs
    `Model.objects.for_organization(org)`, which includes descendants — that
    is the whole point of `Organization.parent`, whose own help text reads
    "The parent's queries see descendants' rows". The detail, edit and delete
    views those lists link to looked the row up with a bare
    `organization=org`. So a parent organization's asset list rendered a
    subsidiary's server and the link to it returned 404.

    `descendant_org_ids(None)` is the empty set, so an unset organization
    matches no row — the same 404 a bare `organization=None` produced.
    """
    qs = model_or_qs if hasattr(model_or_qs, 'filter') else model_or_qs._default_manager.all()
    return get_object_or_404(
        qs.filter(**{f'{field}_id__in': descendant_org_ids(org)}),
        **lookup,
    )
