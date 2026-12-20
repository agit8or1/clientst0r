"""
Core middleware for organization context
"""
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
        from accounts import authz_cache
        # Resolving the organization reads the user's client scope and
        # memberships; it runs in a context of its own (no organization
        # selected yet), and only the entries that do not depend on the
        # selected organization (authz_cache.CONTEXT_FREE_KEYS) are carried
        # into the request's context, so they are not read twice (OPT-011).
        pre = authz_cache.bind_request(request)
        try:
            self._resolve(request)
            ctx = authz_cache.current_context()
            resolved = dict(ctx.memo) if ctx is not None else {}
        finally:
            authz_cache.unbind(pre)
        # Per-request authorization context (accounts.authz_cache): the
        # selected organization for user_has_perm, the actor for the role
        # audit trail, and the memo that dies with the request.
        token = authz_cache.bind_request(request)
        authz_cache.carry_over(resolved)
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

    @staticmethod
    def _is_member(request, org):
        return hasattr(request.user, 'memberships') and request.user.memberships.filter(
            organization=org, is_active=True).exists()

    @classmethod
    def _may_select(cls, request, org):
        """Superusers and staff: their client scope; everyone else: an
        active membership of `org`."""
        if request.user.is_superuser or request.is_staff_user:
            return cls._staff_may_reach(request, org)
        return cls._is_member(request, org)

    @staticmethod
    def _select(request, org):
        request.current_organization = org
        request.session['current_organization_id'] = org.id
        request.session.modified = True

    def _resolve(self, request):
        request.current_organization = None
        request.is_staff_user = False
        if not request.user.is_authenticated:
            return

        # Check if user is a staff user (MSP tech)
        profile = getattr(request.user, 'profile', None)
        if profile is not None and hasattr(profile, 'is_staff_user'):
            request.is_staff_user = profile.is_staff_user()

        request.current_organization = self._session_org(request)
        if not request.current_organization:
            # No (reachable) client in the session: auto-select one.
            self._auto_select(request, profile)

    def _session_org(self, request):
        """The client kept in the session, if it is active and still reachable."""
        org_id = request.session.get('current_organization_id')
        if not org_id:
            return None
        try:
            org = Organization.objects.get(id=org_id, is_active=True)
        except Organization.DoesNotExist:
            return None
        # Superusers and staff users have access to all orgs, org users need membership
        return org if self._may_select(request, org) else None

    def _preferred_org(self, request, profile):
        """preferred_organization from the user profile (#115), access verified."""
        pref = getattr(profile, 'preferred_organization', None) if profile is not None else None
        if pref is not None and pref.is_active and self._may_select(request, pref):
            return pref
        return None

    def _recent_client(self, request):
        """The client this user last worked in (core.RecentClient), so a new
        session doesn't drop them into an arbitrary first client and make them
        pick again. Access is re-checked here, exactly like the session value.
        Returns (organization, switched_at) or (None, None)."""
        from .models import RecentClient
        staff = request.user.is_superuser or request.is_staff_user
        for rc in (RecentClient.objects.filter(user=request.user, organization__is_active=True)
                   .select_related('organization').order_by('-switched_at')[:5]):
            if (staff and self._staff_may_reach(request, rc.organization)) or self._is_member(
                    request, rc.organization):
                return rc.organization, rc.switched_at
        return None, None

    @staticmethod
    def _resume_global_view(request, profile, recent_org, recent_at):
        """A new session opens where the user left off: if they were in Global
        View more recently than in any client, open Global View instead of a
        client. Only for users Global View is open to: superusers and staff
        with access to every client. True when Global View was reopened."""
        last_global = getattr(profile, 'last_global_view_at', None) if profile is not None else None
        if last_global is None or not (recent_org is None or last_global > recent_at):
            return False
        from accounts.permission_utils import staff_client_org_ids
        if not (request.user.is_superuser or staff_client_org_ids(request.user) is None):
            return False
        request.session['global_view_mode'] = True
        request.session.modified = True
        return True

    def _first_staff_client(self, request, global_view_mode):
        """Superusers and staff without a client: the first active client
        they may select, unless they are in Global View."""
        from accounts.permission_utils import staff_client_org_ids
        scope = None if request.user.is_superuser else staff_client_org_ids(request.user)
        if scope is not None:
            # A client-scoped technician has no Global View: it
            # would show every client's rows.
            global_view_mode = False
            request.session.pop('global_view_mode', None)
        if global_view_mode:
            return None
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
        return candidates.first()

    def _auto_select(self, request, profile):
        """Pick a client when the session has none: the preferred client, the
        last client worked in, Global View, or the first client available."""
        staff = request.user.is_superuser or request.is_staff_user
        # Check if user explicitly wants global view (superusers only)
        global_view_mode = request.session.get('global_view_mode', False)
        preferred_org = self._preferred_org(request, profile)

        recent_org = recent_at = None
        if not preferred_org and not global_view_mode:
            recent_org, recent_at = self._recent_client(request)
            if staff and self._resume_global_view(request, profile, recent_org, recent_at):
                recent_org = None
                global_view_mode = True

        if preferred_org and not global_view_mode:
            self._select(request, preferred_org)
        elif recent_org is not None:
            self._select(request, recent_org)
        elif staff:
            first_org = self._first_staff_client(request, global_view_mode)
            if first_org:
                self._select(request, first_org)
        elif hasattr(request.user, 'memberships'):
            # Org users: the first membership with an active organization
            # (one query; .exists() then .first() used to read it twice).
            membership = request.user.memberships.filter(
                is_active=True, organization__is_active=True,
            ).select_related('organization').first()
            if membership is not None:
                self._select(request, membership.organization)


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
