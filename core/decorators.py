"""
Permission decorators for role-based access control
"""
import copy
from functools import wraps
from django.shortcuts import redirect
from core.safe_redirect import redirect_to_current_path
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from accounts.models import Membership
from accounts.role_definitions import WRITE_PERMISSION_KEYS


def _request_membership(user, org_id):
    import copy

    from accounts import authz_cache
    if authz_cache.current_context() is None:
        return None
    try:
        org_pk = int(org_id)
    except (TypeError, ValueError):
        return None
    from accounts.permission_utils import _membership_rows
    for membership in _membership_rows(user):
        if membership.organization_id == org_pk:
            return copy.copy(membership)
    return None


def get_user_membership(request, org_id=None):
    """
    Get the current user's membership for the active organization - or, when
    the URL names one (`org_id`), for that organization. A role held in the
    selected organization never authorizes an action on a different
    organization named in the URL.
    Returns None if no active organization or no membership.
    """
    if not request.user.is_authenticated:
        return None

    if org_id is None:
        org_id = request.session.get('current_organization_id')
    if not org_id:
        return None

    # Inside a request the user's active memberships are already read once
    # (accounts.permission_utils._membership_rows, dropped on any membership
    # or role change); a dashboard asks for the same membership several
    # times. A copy is returned, so a caller changing it never touches the
    # shared row. A membership of an inactive organization is not in that
    # list and is read below as before.
    found = _request_membership(request.user, org_id)
    if found is not None:
        return found

    def read():
        try:
            return Membership.objects.select_related('organization').get(
                user=request.user,
                organization_id=org_id,
                is_active=True
            )
        except Membership.DoesNotExist:
            return None
    # Inside a request the answer is kept with the request's authorization
    # memo (dropped on any membership, role or organization change), so the
    # buttons of one page asking for a membership the user does not hold
    # read it once, not once per button (153.13, OPT-011). A copy again.
    from accounts import authz_cache
    if authz_cache.current_context() is None:
        return read()
    try:
        key = ('membership_lookup', request.user.pk, int(org_id))
    except (TypeError, ValueError):
        return read()
    row = authz_cache.memo(key, read)
    return copy.copy(row) if row is not None else None


# Membership.can_write(): any of these create permissions.
WRITE_PERMS = WRITE_PERMISSION_KEYS


ADMIN_PERMS = ('org_manage_settings', 'roles_manage')
OWNER_PERMS = ('org_manage_members',)


def _staff_grant(request, org_id, perms):
    """MSP staff (superusers and User Type Staff; the Django admin-site flag
    alone is a customer account, 117.40): whether one of
    their grants holds one of `perms` at the customer named by the URL or
    selected - their global role inside the client scope, a membership at
    that customer (without a global role) or an access group, the rules of
    accounts.permission_utils (117.1 / 117.3: the Django staff flag itself
    and a membership at another customer grant nothing). In Global View (no
    customer selected) whether some grant holds it anywhere; the create form
    then asks for one (require_organization_context), and the view's own
    permission check runs for the customer picked. None for non-staff."""
    from accounts.permission_utils import is_msp_staff, user_has_org_perm, user_has_perm_any_org
    user = request.user
    if not is_msp_staff(user):
        return None
    target = org_id if org_id is not None else request.session.get('current_organization_id')
    if target:
        return any(user_has_org_perm(user, target, p) for p in perms)
    return any(user_has_perm_any_org(user, p) for p in perms)


def _staff_profile_can_write(request, org_id=None):
    return bool(_staff_grant(request, org_id, WRITE_PERMS))


def _staff_decision(request, kwargs, perms, message, membership_check=lambda m: False):
    """Superusers pass (True); MSP staff are decided by their grants (True or
    PermissionDenied); customer users fall through to their membership
    (None)."""
    if request.user.is_superuser:
        return True
    decided = _staff_grant(request, kwargs.get('org_id'), perms)
    if decided is None:
        return None
    if decided:
        return True
    # These decorators are a coarse gate in front of the views' own
    # per-permission checks: a membership AT the customer named in the URL
    # (or selected) still passes them as it always did - never a membership
    # at another customer (117.1) and never the Django staff flag (117.3).
    membership = get_user_membership(request, kwargs.get('org_id'))
    if membership is not None and membership_check(membership):
        return True
    org_id = kwargs.get('org_id')
    if org_id is not None:
        # A customer named in the URL that the user does not reach at all
        # is not found (as for a customer user without a membership there).
        from accounts.permission_utils import staff_client_org_ids
        reach = staff_client_org_ids(request.user)
        try:
            if reach is not None and int(org_id) not in reach:
                raise Http404
        except (TypeError, ValueError):
            raise Http404
    raise PermissionDenied(message)


def _passes(request, org_id, perms, membership_check):
    user = request.user
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    if _staff_grant(request, org_id, perms):
        return True
    membership = get_user_membership(request, org_id)
    return bool(membership is not None and membership_check(membership))


def passes_require_write(request, org_id=None):
    """Whether `require_write` lets this request through (for `org_id`, or
    the selected customer), without raising: superusers; MSP staff whose
    grants hold a write permission there; a membership there that can
    write. The Django admin-site flag alone counts for nothing (117.44).
    Buttons and quick actions use this to match the POST they lead to."""
    return _passes(request, org_id, WRITE_PERMS, lambda m: m.can_write())


def passes_require_admin(request, org_id=None):
    """`require_admin` without raising (see passes_require_write)."""
    return _passes(request, org_id, ADMIN_PERMS, lambda m: m.can_admin())


def require_write(view_func):
    """
    Decorator that checks if user has write permission (Editor or above).
    Read-only users will be denied access.
    Superusers always pass; MSP staff are decided by their grants.
    """
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        # Superusers pass; MSP staff need a grant holding a write permission
        # at this customer (117.3: no Django-staff bypass).
        if _staff_decision(request, kwargs, WRITE_PERMS, 'Write permission required',
                           membership_check=lambda m: m.can_write()):
            return view_func(request, *args, **kwargs)

        membership = get_user_membership(request, kwargs.get('org_id'))

        if not membership:
            if kwargs.get('org_id') is not None:
                # The URL names an organization this user is not a member of.
                raise Http404
            messages.error(request, "Please select an organization first.")
            return redirect('home')

        if not membership.can_write():
            messages.error(request, "You don't have permission to perform this action. Editor role or higher required.")
            raise PermissionDenied("Write permission required")

        return view_func(request, *args, **kwargs)

    return wrapper


def require_form_write(*staff_perms):
    """`require_write` for a form whose own permission decides MSP staff
    (117.42): superusers pass; MSP staff pass when one of their grants holds
    one of `staff_perms` at the customer named by the URL or selected (in
    Global View: at some customer; the view then checks the customer
    picked), or a membership there that can write; customer users need a
    membership that can write, as with `require_write`. The view keeps its
    own per-customer permission check - this gate only stops the generic
    create permissions (vault, assets, docs, files, monitoring) from
    refusing, say, a finance-only role before the form's own check."""
    perms = tuple(staff_perms)
    if not perms:
        raise ValueError('require_form_write needs at least one permission')

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if _staff_decision(request, kwargs, perms, 'Permission required',
                               membership_check=lambda m: m.can_write()):
                return view_func(request, *args, **kwargs)
            membership = get_user_membership(request, kwargs.get('org_id'))
            if not membership:
                if kwargs.get('org_id') is not None:
                    raise Http404
                messages.error(request, "Please select an organization first.")
                return redirect('home')
            if not membership.can_write():
                messages.error(request, "You don't have permission to perform this action. "
                                        "Editor role or higher required.")
                raise PermissionDenied("Write permission required")
            return view_func(request, *args, **kwargs)
        wrapper.required_form_perms = perms
        return wrapper
    return decorator


def require_admin(view_func):
    """
    Decorator that checks if user has admin permission (Admin or Owner).
    Editors and Read-only users will be denied access.
    Superusers always pass; MSP staff are decided by their grants.
    """
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        # Superusers pass; MSP staff need a grant holding organization
        # settings / roles management at this customer (117.3).
        if _staff_decision(request, kwargs, ADMIN_PERMS, 'Admin permission required',
                           membership_check=lambda m: m.can_admin()):
            return view_func(request, *args, **kwargs)

        membership = get_user_membership(request, kwargs.get('org_id'))

        if not membership:
            if kwargs.get('org_id') is not None:
                # The URL names an organization this user is not a member of.
                raise Http404
            messages.error(request, "Please select an organization first.")
            return redirect('home')

        if not membership.can_admin():
            messages.error(request, "You don't have permission to perform this action. Admin role or higher required.")
            raise PermissionDenied("Admin permission required")

        return view_func(request, *args, **kwargs)

    return wrapper


def require_owner(view_func):
    """
    Decorator that checks if user is an owner of the organization.
    Only owners can manage users and critical org settings.
    Superusers always pass; MSP staff are decided by their grants.
    """
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        # Superusers pass; MSP staff need a grant holding member management
        # at this customer (117.3).
        if _staff_decision(request, kwargs, OWNER_PERMS, 'Owner permission required',
                           membership_check=lambda m: m.can_manage_users()):
            return view_func(request, *args, **kwargs)

        membership = get_user_membership(request, kwargs.get('org_id'))

        if not membership:
            if kwargs.get('org_id') is not None:
                # The URL names an organization this user is not a member of.
                raise Http404
            messages.error(request, "Please select an organization first.")
            return redirect('home')

        if not membership.can_manage_users():
            messages.error(request, "You don't have permission to perform this action. Owner role required.")
            raise PermissionDenied("Owner permission required")

        return view_func(request, *args, **kwargs)

    return wrapper


def require_organization_context(view_func):
    """
    Decorator that ensures organization context exists before creating org-tied resources.
    If user is in global view (staff/superuser with no current_organization), shows
    warning banner with org selector and requires selection before proceeding.

    Apply to create views for models with ForeignKey to Organization.
    """
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from core.middleware import get_request_organization
        from core.models import Organization
        from core.tenancy import accessible_org_ids

        org = get_request_organization(request)

        def _choosable():
            qs = Organization.objects.filter(is_active=True)
            reach = accessible_org_ids(request)
            if reach is not None:
                qs = qs.filter(id__in=reach)
            return qs.order_by('name')

        # If org context exists, proceed normally
        if org:
            return view_func(request, *args, **kwargs)

        # Check if user can access global view (staff/superuser)
        is_staff = getattr(request, 'is_staff_user', False)
        if not (request.user.is_superuser or is_staff):
            # Regular user without org - shouldn't happen (middleware auto-selects)
            messages.error(request, "Organization context required. Please contact your administrator.")
            return redirect('core:dashboard')

        # User is in global view
        if request.method == 'POST':
            # Check if organization was selected via the warning banner
            selected_org_id = request.POST.get('_selected_organization_id')
            if selected_org_id:
                try:
                    # Only a customer this user may work in (not any active one).
                    selected_org = _choosable().get(id=selected_org_id)
                    # Switch to selected organization (same logic as switch_organization view)
                    request.session['current_organization_id'] = selected_org.id
                    if 'global_view_mode' in request.session:
                        del request.session['global_view_mode']
                    request.session.modified = True

                    # Set on request for this cycle
                    request.current_organization = selected_org

                    messages.success(request, f"Switched to organization: {selected_org.name}")

                    # Proceed with the view
                    return view_func(request, *args, **kwargs)
                except (Organization.DoesNotExist, ValueError):
                    messages.error(request, "Selected organization not found.")
            else:
                messages.error(request, "Please select an organization before creating this resource.")

            # POST without a valid org — redirect back as GET so the org selector warning
            # is shown. Never fall through to the view: it would try to save with org=None
            # and raise IntegrityError.
            return redirect_to_current_path(request)

        # GET request with no org — show form with warning banner.
        # Stash the warning state on `request` so the
        # `core.context_processors.organization_context` processor can
        # surface it to every template (the historic
        # `response.context_data` injection only worked for
        # TemplateResponse, which most views don't use — bug fixed
        # in v3.17.314).
        organizations = _choosable()
        request._show_org_selector_warning = True
        request._available_organizations = list(organizations)

        # Call the view to render the empty form
        response = view_func(request, *args, **kwargs)

        # Best-effort context_data injection for legacy TemplateResponse
        # callers; harmless if response.context_data doesn't exist.
        if hasattr(response, 'context_data'):
            response.context_data['show_org_selector_warning'] = True
            response.context_data['available_organizations'] = organizations

        return response

    return wrapper
