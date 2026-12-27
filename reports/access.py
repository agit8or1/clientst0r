"""
Who may read MSP-wide report figures (roles & permissions program).

Most report pages aggregate every customer: profitability, AR aging, MRR,
hardware margin, SLA trends. Two different checks used to guard them:

  * `@require_perm(flag)` — `accounts.permission_utils.user_has_perm`, which
    is True when the flag is held on *any* membership. A technician whose
    global role leaves the flag out, but who holds it through some customer
    membership, could read every customer's figures: a permission granted in
    one organization combined with an all-customers scope.
  * a bare "is MSP staff" test — no role flag at all, so a Level 1 technician
    could read every customer's invoices, margins and vendor costs.

`has_msp_wide_perm` is the one rule both now use:

  * superusers — yes;
  * MSP staff with a global role template — that template decides (it is the
    role that carries an all-customers scope);
  * MSP staff without a global role — unchanged legacy behaviour, given by
    `legacy` ('membership' = the old `user_has_perm` answer, 'staff' = the
    old "staff may see it" answer);
  * anyone else — no.
"""
from functools import wraps

from django.core.exceptions import PermissionDenied


def _global_role(user):
    profile = getattr(user, 'profile', None)
    if profile is None or not getattr(profile, 'is_staff_user', lambda: False)():
        return False, None
    return True, profile.get_global_permissions()


def has_msp_wide_perm(user, perm_name, legacy='membership'):
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    is_staff, global_perms = _global_role(user)
    if not is_staff:
        return False
    # An access group covering every customer counts like a global role
    # (accounts.access_groups); a group limited to some customers never
    # opens an MSP-wide figure.
    from accounts.access_groups import holds_msp_wide
    if holds_msp_wide(user, perm_name):
        return True
    if global_perms is not None:
        return bool(getattr(global_perms, perm_name, False))
    if legacy == 'staff':
        return True
    from accounts.permission_utils import user_has_perm_any_org
    return user_has_perm_any_org(user, perm_name, include_groups=False)


def _single_grant_scope(user, perm_name, ids):
    """`ids` narrowed for MSP staff without a global role: their memberships
    decide per customer, so only customers where one grant holds `perm_name`
    count - never the permission of one membership with the customers of
    another (117.1). With a global role, or an access group covering every
    customer, the permission holds for the whole client scope."""
    if ids is None or not perm_name or getattr(user, 'is_superuser', False):
        return ids
    from accounts.access_groups import holds_msp_wide
    if _global_role(user)[1] is not None or holds_msp_wide(user, perm_name):
        return ids
    from accounts.permission_utils import orgs_with_perm
    held = orgs_with_perm(user, perm_name)
    return ids if held is None else set(ids) & held


def viewer_client_scope(user, perm_name=None):
    """The customers whose figures `user` may see in an MSP-wide report:
    None for every customer of the install (superusers, staff with client
    scope 'all'), else a list of customer Organization ids (possibly empty)
    from the staff member's client_scope. Pass it as `organization=` to the
    reports.queries functions so aggregates (MRR, churn, utilization,
    profitability) only add up customers the viewer is entitled to.

    The technician's own client scope: customers reached only through an
    access group are not added (a group's role is not the role that opened
    the MSP-wide figure). Pass `perm_name`, the permission that opened the
    figure, so staff without a global role see only the customers whose
    membership grants it."""
    from accounts.permission_utils import direct_client_org_ids
    ids = _single_grant_scope(user, perm_name, direct_client_org_ids(user))
    return None if ids is None else sorted(ids)


def require_msp_wide_perm(perm_name, legacy='membership'):
    """View decorator for has_msp_wide_perm."""
    def decorator(view_fn):
        @wraps(view_fn)
        def _wrapped(request, *args, **kwargs):
            if not has_msp_wide_perm(request.user, perm_name, legacy=legacy):
                raise PermissionDenied(
                    f"Your role does not include the '{perm_name}' permission across every customer."
                )
            # Which permission opened the page: the rows are limited to the
            # customers where the viewer holds it (report_scope_ids).
            request.msp_wide_perm = perm_name
            return view_fn(request, *args, **kwargs)
        return _wrapped
    return decorator


# Report template types (reports.models.ReportTemplate.REPORT_TYPES) and the
# per-customer view flag the data behind each needs. A generated report is a
# copy of that data, so the same flag is checked again on download.
REPORT_TYPE_PERMS = {
    'asset_summary': 'assets_view',
    'asset_lifecycle': 'assets_view',
    'password_audit': 'vault_view',
    'document_usage': 'docs_view',
    'monitor_uptime': 'monitoring_view',
    'expiration_forecast': 'monitoring_view',
    # Audit-log activity: who did what in the organization.
    'user_activity': 'audit_view',
    'organization_metrics': 'org_view_members',
}


def report_type_perm(report_type):
    return REPORT_TYPE_PERMS.get(report_type)


def may_see_report_type(user, report_type, organization):
    """True when `user` may see a `report_type` report for `organization`."""
    from accounts.permission_utils import has_perm_for_org, user_has_org_perm
    perm = report_type_perm(report_type)
    if perm is None:
        return True
    if organization is None:
        return has_perm_for_org(user, None, perm)
    # has_perm_for_org follows orgs_with_perm (global role authoritative,
    # vault flags membership-scoped); user_has_org_perm adds the plain
    # membership answer for staff without a global role.
    return (has_perm_for_org(user, organization, perm)
            or user_has_org_perm(user, organization, perm))


def report_scope_ids(request):
    """117.4: the customers whose rows an MSP-wide report page shows this
    request: None (every customer) for superusers and MSP staff with every
    customer in their client scope; the technician's client scope
    (`viewer_client_scope`) for other MSP staff; a customer user's own active
    memberships otherwise. `require_msp_wide_perm` decides whether the report
    opens at all; this decides which customers' rows it holds. Before, every
    MSP staff member - client-scoped technicians included - read every
    customer's rows on these pages."""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated or not user.is_active:
        return set()
    if user.is_superuser:
        return None
    if getattr(request, 'is_staff_user', False):
        scope = viewer_client_scope(user, getattr(request, 'msp_wide_perm', None))
        return None if scope is None else set(scope)
    if not hasattr(user, 'memberships'):
        return set()
    return set(user.memberships.filter(is_active=True).values_list('organization_id', flat=True))


def scope_report_qs(request, qs, field='client_org', owner_field=None):
    """`qs` limited to `report_scope_ids` on `field` (a customer FK path).
    `owner_field`: for rows whose `field` may be empty (a purchase order
    without a client), the owning organization decides instead."""
    from django.db.models import Q
    ids = report_scope_ids(request)
    if ids is None:
        return qs
    q = Q(**{f'{field}_id__in': ids})
    if owner_field:
        q |= Q(**{f'{field}__isnull': True, f'{owner_field}_id__in': ids})
    return qs.filter(q)
