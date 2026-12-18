"""
Core context processors for templates
"""
from config.version import get_version
import django
import sys


def organization_context(request):
    """
    Add organization context to all templates.
    """
    # Get system settings for feature toggles and branding
    from .models import SystemSetting
    from .feature_gates import MODULE_SWITCHES, flags_from
    try:
        settings = SystemSetting.get_settings_for_request()
        # Every module switch (core.feature_gates.MODULE_SWITCHES).
        feature_toggles = flags_from(settings)
        feature_toggles.update({
            # Phase 12 portal feature toggles (v3.17.243).
            'psa_portal_announcements_enabled': getattr(settings, 'psa_portal_announcements_enabled', False),
            'psa_portal_voting_enabled': getattr(settings, 'psa_portal_voting_enabled', False),
            'psa_portal_escalation_enabled': getattr(settings, 'psa_portal_escalation_enabled', False),
            'psa_portal_customer_approvals_enabled': getattr(settings, 'psa_portal_customer_approvals_enabled', False),
            'psa_csat_enabled': getattr(settings, 'psa_csat_enabled', False),
            'portal_health_enabled': getattr(settings, 'portal_health_enabled', False),
        })
        system_settings = settings
    except Exception:
        # If settings can't be read, modules stay available (the URL gates
        # fail open too), except PSA, whose own check fails closed.
        feature_toggles = {name: True for name in MODULE_SWITCHES}
        feature_toggles['psa_enabled'] = False
        system_settings = None

    context = {
        'current_organization': getattr(request, 'current_organization', None),
        'is_staff_user': getattr(request, 'is_staff_user', False),
        'app_version': get_version(),  # Add version to all templates
        'DJANGO_VERSION': f"{'.'.join(map(str, django.VERSION[:3]))}",
        'PYTHON_VERSION': f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        'system_settings': system_settings,  # Add system settings for whitelabeling
        'update_badge': _update_badge(request, system_settings),
        # v3.17.314 — surface `require_organization_context` warning
        # state so templates that include `org_selector_warning.html`
        # render the org-picker banner correctly even when the view
        # uses `render()` (not TemplateResponse).
        'show_org_selector_warning': getattr(
            request, '_show_org_selector_warning', False),
        'available_organizations': getattr(
            request, '_available_organizations', []),
        **feature_toggles,  # Add feature toggles to context
    }

    # The user's quick actions, the customers they may switch to and the
    # navbar client switcher are read once per request: a template that
    # renders a partial with its own request context (the {% page_header %}
    # tag) runs these processors again. The request memo is dropped by any
    # access or settings change (accounts.signals), so a later render in the
    # same request still sees such a change (113.7).
    if request.user.is_authenticated:
        from accounts import authz_cache
        key = ('organization_context', request.user.pk, bool(context['is_staff_user']),
               getattr(context['current_organization'], 'pk', None))
        context.update(authz_cache.memo(key, lambda: _user_lists(request, context)))
    else:
        context['user_organizations'] = []

    # Which role-gated sections the user may open in the current customer,
    # by the same rule as accounts.middleware.SectionPermissionMiddleware, so
    # the navbar doesn't offer links that end in a 403.
    context['section_view'] = _section_view(request)

    return context


def _user_lists(request, context):
    """organization_context's per-user lists (signed-in users only)."""
    out = {}
    # v3.17.230: resolve user's quick actions for the dashboard partial.
    try:
        from .quick_actions import resolve_for_user
        from .dashboard_widgets import action_enabled
        # Actions an administrator removed for the user's role
        # (Role Dashboards) leave the shortcut strip too.
        out['resolved_quick_actions'] = [
            a for a in resolve_for_user(request.user, context)
            if action_enabled(request, f"qa:{a['key']}")]
    except Exception:
        out['resolved_quick_actions'] = []

    # The customers the user may switch to, as a lazy list (152.79): the
    # navbar shows at most ten of them, so a page reads their number and the
    # few it shows instead of every customer the user may reach.
    out['user_organizations'] = AuthorizedOrganizations(_switchable_queryset(request))

    # Navbar client switcher (templates/core/_client_switcher.html): recents,
    # search and the "View all clients" link, bounded for large client lists.
    try:
        from .client_switcher import switcher_context
        out['client_switcher'] = switcher_context(request, out['user_organizations'])
    except Exception:
        out['client_switcher'] = None
    return out


def _switchable_queryset(request):
    """Customers the user may switch to, by name (None: no customer)."""
    from .models import Organization
    # Superusers and MSP staff (116.33): every active customer, or a scoped
    # technician's client scope plus access-group customers, the rule the
    # switch view refuses with.
    if request.user.is_superuser or getattr(request, 'is_staff_user', False):
        from .client_switcher import authorized_organizations
        return authorized_organizations(request).order_by('name', 'pk')
    # Org users see only their memberships
    if hasattr(request.user, 'memberships'):
        return Organization.objects.filter(
            is_active=True, memberships__user=request.user, memberships__is_active=True,
        ).distinct().order_by('name', 'pk')
    return None


class AuthorizedOrganizations:
    """The customers a user may switch to, ordered by name, read only as far
    as a template uses them (152.79): its length is one COUNT, a slice
    (``|slice:":10"``) reads only those rows, and iterating reads them all
    once. Before, every request that rendered a template loaded every
    authorized customer (10,000 rows for a superuser at 10,000 customers)."""

    def __init__(self, queryset):
        self._qs = queryset
        self._rows = [] if queryset is None else None
        self._count = None

    def _all(self):
        if self._rows is None:
            self._rows = list(self._qs)
        return self._rows

    def __iter__(self):
        return iter(self._all())

    def __len__(self):
        if self._rows is not None:
            return len(self._rows)
        if self._count is None:
            self._count = self._qs.count()
        return self._count

    def __bool__(self):
        return len(self) > 0

    def __getitem__(self, index):
        if self._rows is not None:
            return self._rows[index]
        if isinstance(index, slice):
            bounds = (index.start, index.stop)
            if any(b is not None and b < 0 for b in bounds) or index.step not in (None, 1):
                return self._all()[index]
            return list(self._qs[index])
        if index < 0:
            return self._all()[index]
        return self._qs[index]

    def __repr__(self):
        return f'<AuthorizedOrganizations {"unread" if self._rows is None else len(self._rows)}>'


class _SectionView(dict):
    """Lazy {perm: bool}: each flag is resolved on first lookup in a template."""

    def __init__(self, request):
        super().__init__()
        self._request = request

    def __missing__(self, perm):
        from accounts.middleware import SectionPermissionMiddleware
        user = getattr(self._request, 'user', None)
        ok = bool(user is not None and user.is_authenticated
                  and SectionPermissionMiddleware.denial(self._request, user, perm) is None)
        self[perm] = ok
        return ok


def _section_view(request):
    return _SectionView(request)


def support_links(request):
    """Expose the "Help Us Grow" destinations to every template.

    The support modal lives in `base.html` on every page, so the data it
    renders has to be in the global context rather than passed by a view.
    Everything comes from `config/support_links.py` — see that file before
    adding a URL anywhere in the modal markup.
    """
    from config.support_links import get_support_links
    try:
        return {'support': get_support_links()}
    except Exception:
        # A bad override must not take out every page in the app.
        return {'support': None}


def csp_nonce(request):
    """Per-request CSP nonce for inline <script nonce="{{ csp_nonce }}">.

    Set by core.csp_middleware.ContentSecurityPolicyMiddleware. Lazy: the
    nonce is generated (and added to the header) only when a template uses
    it. Empty string when the middleware is not installed, so templates never
    render nonce="None".
    """
    nonce = getattr(request, '_csp_nonce', None)
    return {'csp_nonce': nonce if nonce is not None else ''}


def _update_badge(request, system_settings):
    """The newer release the last update check found, for the navbar badge —
    superusers only (they are the ones who can apply it), and never a network
    call: it compares what the scheduled check stored with the running
    version, so it disappears as soon as the update is applied."""
    user = getattr(request, 'user', None)
    if not (user is not None and user.is_authenticated and user.is_superuser and system_settings is not None):
        return None
    latest = (getattr(system_settings, 'latest_release_version', '') or '').strip()
    if not latest:
        return None
    try:
        # While an upgrade is installing it, "Update available" is noise: the
        # Updates page shows the upgrade's progress instead.
        from core.upgrade.journal import is_running
        if is_running():
            return None
    except Exception:
        pass
    try:
        from packaging import version
        if version.parse(latest) <= version.parse(get_version()):
            return None
    except Exception:
        return None
    security = (getattr(system_settings, 'latest_security_release_version', '') or '').strip()
    is_security = False
    if security:
        try:
            is_security = version.parse(security) > version.parse(get_version())
        except Exception:
            is_security = False
    return {'version': latest, 'security': is_security,
            'security_version': security if is_security else ''}


def default_password_warning(request):
    """``default_password_warning``: True for a superuser who still signs in
    with the installer's password (core.readiness, Phase 96.1). Answered from
    a stored per-password result, so a normal page view costs a cache read."""
    user = getattr(request, 'user', None)
    if not (user is not None and user.is_authenticated and user.is_superuser):
        return {}
    try:
        from core.readiness import default_password_in_use
        return {'default_password_warning': default_password_in_use(user)}
    except Exception:
        # A failed check must not take out every page.
        return {}
