"""
Core middleware for organization context
"""
from django.shortcuts import redirect
from django.urls import reverse
from .models import Organization


class CurrentOrganizationMiddleware:
    """
    Sets current_organization on the request based on session.
    If user has only one org membership, auto-select it.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        self._resolve(request)
        # Per-request authorization context (accounts.authz_cache): the
        # selected organization for user_has_perm, the actor for the role
        # audit trail, and the memo that dies with the request.
        from accounts import authz_cache
        token = authz_cache.bind_request(request)
        try:
            return self.get_response(request)
        finally:
            authz_cache.unbind(token)

    @staticmethod
    def _staff_may_reach(request, org):
        """Superusers and MSP staff reach every client, unless the staff
        member's client scope (UserProfile.client_scope) narrows it."""
        if request.user.is_superuser:
            return True
        from accounts.permission_utils import navigable_org_ids
        scope = navigable_org_ids(request.user)
        return scope is None or org.pk in scope

    def _resolve(self, request):
        request.current_organization = None
        request.is_staff_user = False

        if request.user.is_authenticated:
            # Check if user is a staff user (MSP tech)
            # Pattern: getattr with None default, then explicit null check
            profile = getattr(request.user, 'profile', None)
            if profile is not None and hasattr(profile, 'is_staff_user'):
                request.is_staff_user = profile.is_staff_user()

            # Try to get org from session
            org_id = request.session.get('current_organization_id')
            if org_id:
                try:
                    org = Organization.objects.get(id=org_id, is_active=True)
                    # Superusers and staff users have access to all orgs, org users need membership
                    if request.user.is_superuser or request.is_staff_user:
                        if self._staff_may_reach(request, org):
                            request.current_organization = org
                    elif hasattr(request.user, 'memberships'):
                        if request.user.memberships.filter(organization=org, is_active=True).exists():
                            request.current_organization = org
                except Organization.DoesNotExist:
                    pass

            # If no org selected, auto-select based on preferred org or first available
            if not request.current_organization:
                # Check if user explicitly wants global view (superusers only)
                global_view_mode = request.session.get('global_view_mode', False)

                # Check preferred_organization from user profile (#115)
                preferred_org = None
                if profile is not None:
                    pref = getattr(profile, 'preferred_organization', None)
                    if pref is not None and pref.is_active:
                        # Verify access
                        if request.user.is_superuser or request.is_staff_user:
                            if self._staff_may_reach(request, pref):
                                preferred_org = pref
                        elif hasattr(request.user, 'memberships'):
                            if request.user.memberships.filter(organization=pref, is_active=True).exists():
                                preferred_org = pref

                # No preference: carry on in the client this user last worked
                # in (core.RecentClient), so a new session doesn't drop them
                # into an arbitrary first client and make them pick again.
                # Access is re-checked here, exactly like the session value.
                recent_org = None
                recent_at = None
                if not preferred_org and not global_view_mode:
                    from .models import RecentClient
                    for rc in (RecentClient.objects.filter(user=request.user, organization__is_active=True)
                               .select_related('organization').order_by('-switched_at')[:5]):
                        if ((request.user.is_superuser or request.is_staff_user)
                                and self._staff_may_reach(request, rc.organization)) or (
                                hasattr(request.user, 'memberships') and request.user.memberships.filter(
                                    organization=rc.organization, is_active=True).exists()):
                            recent_org = rc.organization
                            recent_at = rc.switched_at
                            break

                # A new session opens where the user left off: if they were in
                # Global View more recently than in any client, open Global
                # View instead of a client. With no history at all the usual
                # first-client choice below stands. Only for users Global View
                # is open to: superusers and staff with access to every client.
                if (not preferred_org and not global_view_mode
                        and (request.user.is_superuser or request.is_staff_user)):
                    last_global = getattr(profile, 'last_global_view_at', None) if profile is not None else None
                    if last_global is not None and (recent_org is None or last_global > recent_at):
                        from accounts.permission_utils import staff_client_org_ids
                        if request.user.is_superuser or staff_client_org_ids(request.user) is None:
                            recent_org = None
                            global_view_mode = True
                            request.session['global_view_mode'] = True
                            request.session.modified = True

                if preferred_org and not global_view_mode:
                    request.current_organization = preferred_org
                    request.session['current_organization_id'] = preferred_org.id
                    request.session.modified = True
                elif recent_org is not None:
                    request.current_organization = recent_org
                    request.session['current_organization_id'] = recent_org.id
                    request.session.modified = True
                elif request.user.is_superuser or request.is_staff_user:
                    from accounts.permission_utils import staff_client_org_ids
                    scope = None if request.user.is_superuser else staff_client_org_ids(request.user)
                    if scope is not None:
                        # A client-scoped technician has no Global View: it
                        # would show every client's rows.
                        global_view_mode = False
                        request.session.pop('global_view_mode', None)
                    # Skip auto-select if in global view mode
                    if not global_view_mode:
                        # Superusers and staff users: select first active organization
                        candidates = Organization.objects.filter(is_active=True)
                        if scope is not None:
                            # Customers they may select: client scope plus
                            # access-group customers. With none at all the
                            # technician stays without a customer, which is
                            # not Global View (core.tenancy.is_cross_tenant_user).
                            from accounts.permission_utils import navigable_org_ids
                            reach = navigable_org_ids(request.user)
                            if reach is not None:
                                candidates = candidates.filter(pk__in=reach)
                        first_org = candidates.first()
                        if first_org:
                            request.current_organization = first_org
                            request.session['current_organization_id'] = first_org.id
                            request.session.modified = True
                elif hasattr(request.user, 'memberships'):
                    # Org users: select first membership with active organization
                    memberships = request.user.memberships.filter(
                        is_active=True,
                        organization__is_active=True
                    ).select_related('organization')
                    if memberships.exists():
                        request.current_organization = memberships.first().organization
                        request.session['current_organization_id'] = request.current_organization.id
                        request.session.modified = True


def get_request_organization(request):
    """
    Helper to get current organization from request.

    Returns:
        Organization: The current organization set by CurrentOrganizationMiddleware
        None: If no organization is set (global view mode) or request not processed

    Note: Views should check for None and handle global view mode appropriately.
    """
    if hasattr(request, 'current_organization'):
        return request.current_organization
    return None


class SignedOutJsonMiddleware:
    """JSON status endpoints polled by an open page answer 401
    {"error": "signed_out"} instead of a redirect to the login page.

    Those endpoints are fetched by script (Settings -> Updates polls the update
    status and progress). When the tab's session has expired, the sign-in
    checks further down (idle timeout, session epoch, 2FA) redirect to the
    login page; fetch() follows that silently and hands the page HTML, so it
    looked stuck. Placed before AuthenticationMiddleware so it sees every one
    of those redirects. The views themselves still require a signed-in
    superuser (core.views._json_superuser_required); nothing about the status
    reaches anyone who is not one: the 401 body carries no status at all."""

    URL_NAMES = ('core:update_status_api', 'core:update_progress_api')

    def __init__(self, get_response):
        self.get_response = get_response
        self._paths = None

    def paths(self):
        if self._paths is None:
            out = set()
            for name in self.URL_NAMES:
                try:
                    out.add(reverse(name))
                except Exception:
                    pass
            self._paths = frozenset(out)
        return self._paths

    def __call__(self, request):
        response = self.get_response(request)
        if request.path in self.paths() and response.status_code in (301, 302, 303, 307, 308):
            from django.http import JsonResponse
            return JsonResponse({'error': 'signed_out'}, status=401)
        return response
