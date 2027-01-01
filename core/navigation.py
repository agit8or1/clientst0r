"""The application's navigation, in one place.

Everything that links one page to another at the application level is built
from this module:

* the sidebar (``PRIMARY``: eight work sections — Dashboard, My Work,
  Tickets, Customers, Assets, Projects, Schedule, Reports — then, under a
  divider, Business, Knowledge and Security; ``ADMIN`` is pinned at its foot
  as the Settings link to the settings center; 152.12),
* the section tabs above a page's content (``SECTIONS``), with an overflow
  "More" menu and a per-section "Configure" menu (``Section.configure``),
* the breadcrumb trail (section › workspace › page),
* the settings center (``core:settings_home``) and the settings workspace
  header on every settings page (ten ``SETTINGS_CATEGORIES``, rendered by
  ``core/_settings_menu.html``),
* the account menu (the top bar's shortcuts were dropped in 152.12: the
  sidebar's first sections are the same pages),
* ``destinations_for(ctx)``: every destination the user may open, flat.

A *section* is a landing page plus the handful of sibling pages that belong
beside it; they render as a row of pills (``core/_section_tabs.html``) when
the current page is one of them, and the current one's are nested in the
sidebar.

Gating: every tab and entry carries a ``gate`` that mirrors the page's own
view-level check (feature flag, MSP staff, superuser, role permission,
OPTIONAL AI), and ``_PermProbe`` adds the URL-prefix rules
``SectionPermissionMiddleware`` applies. A link the server would answer with
403 is not drawn. Pages keep their own checks; hiding a link is presentation,
never access control. docs/navigation-map.md maps every old menu entry to its
place here, and core/tests/test_nav_reachability.py fails when a new
landing page has no link and no allow-list reason.
"""
from dataclasses import dataclass, field

from django.urls import NoReverseMatch, get_script_prefix, get_urlconf, reverse
from django.utils.functional import Promise
from django.utils.translation import get_language, gettext_lazy as _

from core import feature_gates, nav_cache
from core.feature_gates import MODULE_SWITCHES as _FLAG_FIELDS
from service_intelligence import branding as si_branding


# -- gates (each takes the template context) ---------------------------------

def _user(ctx):
    return ctx.get('user')


def _superuser(ctx):
    u = _user(ctx)
    return bool(u is not None and u.is_superuser)


def _app_connections_viewer(ctx):
    """Agit8or Connect pages: only while the feature is on, for holders of
    view_app_connections."""
    u = _user(ctx)
    from connect.identity import enabled as connect_enabled
    if u is None or not connect_enabled():
        return False
    from accounts.permission_utils import user_has_perm
    return user_has_perm(u, 'view_app_connections')


def _msp_staff(ctx):
    """MSP staff: superusers and User Type Staff (psa.visibility.is_msp_staff;
    117.44: not the Django admin-site flag)."""
    u = _user(ctx)
    return bool(ctx.get('is_staff_user')
                or (u is not None and u.is_superuser))


def _staff_user_or_superuser(ctx):
    """base.html's `is_staff_user or user.is_superuser` (no Django is_staff)."""
    return bool(ctx.get('is_staff_user') or _superuser(ctx))


def _platform_admin(ctx):
    """integrations.ownership.can_manage_platform: the accounting,
    distributor and warranty-lookup pages (117.44: superusers or a global
    integrations_configure grant, not the Django admin-site flag)."""
    u = _user(ctx)
    if u is None:
        return False
    from integrations.ownership import can_manage_platform
    return bool(can_manage_platform(u))


def _platform_viewer(ctx):
    """integrations.validation.can_view (can_view_platform): the validation
    register (59.14), the same check its view makes."""
    u = _user(ctx)
    if u is None:
        return False
    from integrations.validation import can_view
    return can_view(u)


def _flag(name):
    def gate(ctx):
        return bool(ctx.get(name))
    return gate


def _threat_exposure_on(ctx):
    """Threat & Exposure (Phase 118) is off for a new install, so it is not a
    core.feature_gates.MODULE_SWITCHES entry: read the setting itself."""
    return bool(getattr(ctx.get('system_settings'), 'threat_exposure_enabled', False))


def _crypto_security_on(ctx):
    """Cryptographic Security (Phase 158) is off for a new install: read the setting itself."""
    return bool(getattr(ctx.get('system_settings'), 'crypto_security_enabled', False))


def _ai_enabled(ctx):
    """OPTIONAL AI: the AI pages 404 or stay empty unless `psa_ai_enabled` is on."""
    return bool(getattr(ctx.get('system_settings'), 'psa_ai_enabled', False))


def _all(*gates):
    def gate(ctx):
        return all(g(ctx) for g in gates)
    return gate


def _any(*gates):
    def gate(ctx):
        return any(g(ctx) for g in gates)
    return gate


def _current_org(ctx):
    request = ctx.get('request')
    org = getattr(request, 'current_organization', None) if request is not None else None
    return org if org is not None else ctx.get('current_organization')


def _has_org(ctx):
    return _current_org(ctx) is not None


# Gates that mirror a page's own view-level check, so the link appears exactly
# for the users the page would let in. Each imports lazily (navigation is
# loaded early) and fails closed.

def _can_manage_sso(user):
    from oidc_sso.permissions import can_manage_sso
    return can_manage_sso(user)


def _view_check(fn):
    # The answer depends on the user and the context, not on the page: it is
    # kept between requests by core.nav_cache (dropped on any access change).
    key = ('gate', id(fn))

    def gate(ctx):
        u = _user(ctx)
        if u is None or not getattr(u, 'is_authenticated', False):
            return False
        memo = nav_cache.decisions(ctx)
        if memo is not None:
            hit = memo.get(key)
            if hit is not None:
                return hit
        try:
            ok = bool(fn(u, ctx))
        except Exception:
            return False  # not kept: the failure may be passing
        if memo is not None:
            memo[key] = ok
        return ok
    return gate


def _is_msp_staff(user):
    from psa.visibility import is_msp_staff
    return bool(is_msp_staff(user))


def _check_shift_manager(u, ctx):
    """resourcing.shift_views.templates: can_manage_shifts (MSP staff)."""
    from resourcing.shift_views import can_manage_shifts
    return _is_msp_staff(u) and can_manage_shifts(u)


def _check_geo_admin(u, ctx):
    """field_ops.dispatch_views.dispatch_geo_settings: a superuser technician."""
    return u.is_superuser and _is_msp_staff(u)


def _check_advisor(u, ctx):
    """advisor.views: MSP staff with view_profitability for some customer."""
    from advisor.permissions import can_view_any
    return can_view_any(u)


def _check_contracts(u, ctx):
    """contracts.views.dashboard: MSP staff with contracts_view somewhere."""
    from contracts import permissions as contract_perms
    return _is_msp_staff(u) and contract_perms.has_any(u, contract_perms.VIEW)


def _check_contract_settings(u, ctx):
    from contracts import permissions as contract_perms
    return _is_msp_staff(u) and contract_perms.has_any(u, contract_perms.SETTINGS)


def _check_price_book_reader(u, ctx):
    """pricing.views._require_read: MSP staff with a pricing, quoting or invoicing permission."""
    from pricing.views import _may_read
    return _is_msp_staff(u) and _may_read(u)


def _check_routing_manager(u, ctx):
    """psa.routing PERM_MANAGE: alert policy, support workflows admin."""
    from psa.routing.permissions import can_manage
    return can_manage(u)


def _check_workflow_manager(u, ctx):
    """psa.workflow_access.can_manage: psa_manage_workflow_rules."""
    from psa.workflow_access import can_manage
    return can_manage(u)


def _check_org_admin(u, ctx):
    """core.decorators.require_admin: superuser, MSP staff whose grants hold
    organization settings / roles management here, or an Owner/Admin
    membership of the current customer (117.3: not the Django staff flag)."""
    if u.is_superuser:
        return True
    request = ctx.get('request')
    if request is None:
        return False
    from core.decorators import ADMIN_PERMS, _staff_grant, get_user_membership
    if _staff_grant(request, None, ADMIN_PERMS):
        return True
    membership = get_user_membership(request)
    return bool(membership and membership.can_admin())


def _check_billing_reviewer(u, ctx):
    """psa.views.billing_review: require_admin plus MSP staff."""
    return _check_org_admin(u, ctx) and (u.is_superuser or _is_msp_staff(u))


def _check_aging_reader(u, ctx):
    # Same rule as psa.views.aging_report: billing_view_aging somewhere.
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(u, 'billing_view_aging')
    return allowed is None or bool(allowed)


def _perm(name):
    """`@require_perm(name)`: accounts.permission_utils.user_has_perm."""
    def check(u, ctx):
        from accounts.permission_utils import user_has_perm
        return user_has_perm(u, name)
    return _view_check(check)


def _org_perm(name):
    """A body check `has_perm_for_org(user, <selected client>, name)`; with no
    client selected the view redirects (or shows the global view), so the
    link stays."""
    def check(u, ctx):
        org = _current_org(ctx)
        if org is None:
            return True
        from accounts.permission_utils import has_perm_for_org
        return has_perm_for_org(u, org.pk, name)
    return _view_check(check)


def _check_vault_classifications(u, ctx):
    """vault.views_classification.classification_policy: vault_security_view
    (or _admin) install-wide, or in the selected client (151.7)."""
    from vault.policy_state import can_view_vault_security
    org = _current_org(ctx)
    return can_view_vault_security(u, None) or (org is not None and can_view_vault_security(u, org))


def _check_vault_lockdown(u, ctx):
    """vault.views_lockdown.lockdown_overview: vault_security_view (or _admin)
    install-wide or at any customer (151.14)."""
    from vault.policy_state import can_view_vault_security
    if can_view_vault_security(u, None):
        return True
    org = _current_org(ctx)
    return org is not None and can_view_vault_security(u, org)


def _check_vault_access_review(u, ctx):
    """vault.views_access.access_review: vault_security_view (or _admin) at
    any customer (151.12)."""
    from vault.policy_state import can_view_vault_security
    if can_view_vault_security(u, None):
        return True
    org = _current_org(ctx)
    return org is not None and can_view_vault_security(u, org)


def _check_vault_offboarding(u, ctx):
    """vault.views_access.offboarding_*: install-wide vault_security_view (151.12)."""
    from vault.policy_state import can_view_vault_security
    return can_view_vault_security(u, None)


def _check_vault_key_rotation(u, ctx):
    """vault.views_keys.key_rotation: vault_security_view (or _admin)
    install-wide (151.10)."""
    from vault.policy_state import can_view_vault_security
    return can_view_vault_security(u, None)


def _check_vault_security_dashboard(u, ctx):
    """vault.views_dashboard.security_dashboard: vault_security_view (or _admin)
    install-wide, or MSP staff holding it at some customers (151.20)."""
    from vault.security_summary import viewer_scope
    return viewer_scope(u) is not None


def _check_vault_incidents(u, ctx):
    """vault.views_incidents.incident_list: vault_security_view (or _admin)
    install-wide or at any customer (151.13)."""
    from vault.detection import visible_incidents
    return visible_incidents(u) is not None


def _check_access_rules(u, ctx):
    """vault.views._require_access_rules_perm: vault_manage_access_rules, and
    in the selected client when one is selected."""
    from accounts.permission_utils import user_has_org_perm, user_has_perm
    if not user_has_perm(u, 'vault_manage_access_rules'):
        return False
    org = _current_org(ctx)
    return org is None or user_has_org_perm(u, org, 'vault_manage_access_rules')


def _check_catalog_changes(u, ctx):
    """psa.views.catalog_change_list: staff (else 404) holding
    catalog_propose_change or catalog_approve_change."""
    from accounts.permission_utils import user_has_perm
    return ((u.is_superuser or bool(ctx.get('is_staff_user')))
            and (user_has_perm(u, 'catalog_propose_change')
                 or user_has_perm(u, 'catalog_approve_change')))


def _perm_any_org(name):
    """`@require_perm_any_org(name)`."""
    def check(u, ctx):
        from accounts.permission_utils import user_has_perm_any_org
        return user_has_perm_any_org(u, name)
    return _view_check(check)


def _mdm_access(name):
    """mdm.views.require(name): MSP staff holding `name` at some customer."""
    def check(u, ctx):
        from mdm.access import has_any
        return has_any(u, name)
    return _view_check(check)


def _msp_wide(name, legacy='membership'):
    """`reports.access.require_msp_wide_perm(name, legacy=...)`."""
    def check(u, ctx):
        from reports.access import has_msp_wide_perm
        return has_msp_wide_perm(u, name, legacy=legacy)
    return _view_check(check)


def _check_integrations(u, ctx):
    """integrations.views.integration_list, as integrations.ownership rules
    it: in global view the platform viewers (superuser or an
    MSP technician whose global role grants integrations_configure, _sync or
    _view); inside a customer, integrations_view for that customer. Both
    also pass the /integrations/ section rule (SectionPermissionMiddleware,
    integrations_view). Rows and actions keep their own checks. The
    Administration link stays with MSP staff (superuser or technician;
    117.44: not the Django admin-site flag); customer users are not offered it."""
    from types import SimpleNamespace
    from accounts.middleware import SectionPermissionMiddleware
    from integrations.ownership import _org_flag_allowed, can_open_global_integrations
    if not (u.is_superuser or _is_msp_staff(u)):
        return False
    org = _current_org(ctx)
    if SectionPermissionMiddleware.denial(SimpleNamespace(current_organization=org), u,
                                          'integrations_view') is not None:
        return False
    if org is None:
        # 51.91: platform staff, or a narrowed technician whose global role
        # reaches some customers' own connections (ownership.platform_scope).
        return can_open_global_integrations(u)
    return _org_flag_allowed(u, org, 'integrations_view')


def _check_rmm_policy_reader(u, ctx):
    """rmm_permissions.views._gate: policy.manage or audit.review."""
    from rmm_permissions.views import _reader
    return _reader(u)


def _check_members(u, ctx):
    """accounts.views.member_list admits any active member of the current
    organization; the link is offered to those who administer it (Owner /
    Admin, or a role that manages or invites members)."""
    org = _current_org(ctx)
    if org is None:
        return False
    m = (u.memberships.filter(organization=org, is_active=True)
         .select_related('role_template').first())
    if m is None:
        return False
    if u.is_superuser or m.can_admin():
        return True
    from accounts.permission_utils import user_has_org_perm
    return (user_has_org_perm(u, org, 'org_manage_members')
            or user_has_org_perm(u, org, 'org_invite_members'))


def _can_view_vault_security_everywhere(u):
    """audit.views_integrity.integrity: vault_security_view/admin install-wide (151.8)."""
    from vault.policy_state import can_view_vault_security
    return bool(u.is_active and can_view_vault_security(u, None))


def _can_manage_role_dashboards(u):
    """core.dashboard_views.dashboard_role_settings: can_manage_role_defaults."""
    from core.dashboard_views import can_manage_role_defaults
    return can_manage_role_defaults(u)


def _check_roles(u, ctx):
    """accounts.roles_views.role_list: a current organization and
    _can_view_roles (roles_manage, or manage / invite members)."""
    org = _current_org(ctx)
    if org is None:
        return False
    from accounts.roles_views import _can_view_roles
    return _can_view_roles(u, org)


def _can_manage_access_groups(u):
    """accounts.access_group_views: access_groups.can_manage (roles_manage
    MSP-wide)."""
    from accounts.access_groups import can_manage
    return can_manage(u)


def _check_office_org_manager(u, ctx):
    """office.views_admin.org_policy: a current organization the user may
    manage (superuser, or org_manage_settings there)."""
    from office.views_admin import _can_manage_org
    return _can_manage_org(u, _current_org(ctx))


def _check_office_templates(u, ctx):
    """office.views_admin.template_list: _can_manage_org or superuser."""
    if u.is_superuser:
        return True
    from office.views_admin import _can_manage_org
    return _can_manage_org(u, _current_org(ctx))


def _check_field_ops_admin(u, ctx):
    """field_ops.views.settings_view: _org_admin_only."""
    from field_ops.views import _org_admin_only
    return _org_admin_only(u)


def _check_threat_exposure_admin(u, ctx):
    """threat_exposure.views.settings_view: access.require_install_perm('threat_manage_scoring')."""
    from threat_exposure.access import can_manage_install
    return can_manage_install(u, 'threat_manage_scoring')


def _check_crypto_viewer(u, ctx):
    """crypto_security.views.overview: access.require_staff_perm('crypto_view')."""
    from crypto_security.access import org_ids
    allowed = org_ids(u, 'crypto_view')
    return allowed is None or bool(allowed)


def _check_crypto_admin(u, ctx):
    """crypto_security.views.settings_view: access.require_install_perm(SETTINGS_PERM)."""
    from crypto_security.access import SETTINGS_PERM, can_manage_install
    return can_manage_install(u, SETTINGS_PERM)


def _check_crypto_policy_admin(u, ctx):
    """crypto_security.views_findings.weights: access.require_install_perm('crypto_manage_policies')."""
    from crypto_security.access import can_manage_install
    return can_manage_install(u, 'crypto_manage_policies')


def _check_threat_dashboard(u, ctx):
    """threat_exposure.views_dashboard.require_dashboard: the "MSP risk
    dashboard" switch and threat_view_global_dashboard at a customer."""
    # The module switch itself is the section's _threat_exposure_on gate.
    from threat_exposure.models import ThreatExposureSettings
    if not ThreatExposureSettings.get().msp_dashboard_enabled:
        return False
    if u.is_superuser:
        return True
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(u, 'threat_view_global_dashboard')
    return allowed is None or bool(allowed)


def _check_threat_intel(u, ctx):
    """threat_exposure.views_ti.view_gate: access.require_intel_perm(threat_view_intel)
    (the module, "Threat intelligence" and the permission at one customer or more)."""
    from threat_exposure import access
    return access.intel_feature_enabled() and access.holds_anywhere(u, access.INTEL_VIEW_PERM)


def _check_threat_intel_watch(u, ctx):
    """threat_exposure.views_ti.watch_gate: as above plus "Watchlists and briefings"."""
    from threat_exposure import access
    return access.intel_feature_enabled('intel_watchlists_enabled') and access.holds_anywhere(
        u, access.INTEL_VIEW_PERM)



def _check_timesheet_approver(u, ctx):
    """psa.views._may_approve_timesheets."""
    if u.is_superuser:
        return True
    if not ctx.get('is_staff_user'):
        return False
    from accounts.permission_utils import orgs_with_perm
    return orgs_with_perm(u, 'timesheets_approve') is None


def _check_payroll_reader(u, ctx):
    """field_ops.views._payroll_ok (64.8)."""
    from accounts.permission_utils import staff_holds_everywhere
    return staff_holds_everywhere(u, 'resourcing_view_payroll')


def _check_fleet_reader(u, ctx):
    """accounts.middleware.SectionPermissionMiddleware fleet rule (64.8)."""
    from accounts.permission_utils import staff_holds_everywhere
    return staff_holds_everywhere(u, 'vehicles_view')


def _check_wallboard_manager(u, ctx):
    """scheduling wallboard settings (64.8)."""
    from accounts.permission_utils import staff_holds_everywhere
    return staff_holds_everywhere(u, 'scheduling_manage_wallboard')


def _check_catalog_manager(u, ctx):
    """assets.views_custom.require_catalog_manager."""
    from assets.views_custom import can_manage_asset_catalog
    return can_manage_asset_catalog(u)


_shift_manager = _view_check(_check_shift_manager)
_geo_admin = _view_check(_check_geo_admin)
_routing_manager = _view_check(_check_routing_manager)
_org_admin = _view_check(_check_org_admin)
_workflow_manager = _view_check(_check_workflow_manager)
_billing_reviewer = _view_check(_check_billing_reviewer)
_digest_reader = _perm('security_alerts_view')
_security_reader = _perm('security_alerts_view')
_aging_reader = _view_check(_check_aging_reader)
_rmm_policy_reader = _view_check(_check_rmm_policy_reader)


def _check_rmm_present(u, ctx):
    """An enabled RMM connection exists (integrations.presence). Standalone
    installs get no RMM-only entries; the pages keep their own checks and
    empty states, and Administration → Integrations stays the way in."""
    from integrations.presence import rmm_configured
    return rmm_configured(request=ctx.get('request'))


_rmm_present = _view_check(_check_rmm_present)
_members_admin = _view_check(_check_members)
_roles_reader = _view_check(_check_roles)
_access_group_manager = _view_check(lambda u, ctx: _can_manage_access_groups(u))
_office_org_manager = _view_check(_check_office_org_manager)
_office_templates = _view_check(_check_office_templates)
_field_ops_admin = _view_check(_check_field_ops_admin)
_threat_exposure_admin = _view_check(_check_threat_exposure_admin)
_threat_dashboard = _view_check(_check_threat_dashboard)
_crypto_viewer = _view_check(_check_crypto_viewer)
_crypto_admin = _view_check(_check_crypto_admin)
_crypto_policy_admin = _view_check(_check_crypto_policy_admin)
_threat_intel = _view_check(_check_threat_intel)
_threat_intel_watch = _view_check(_check_threat_intel_watch)
_timesheet_approver = _view_check(_check_timesheet_approver)
_payroll_reader = _view_check(_check_payroll_reader)
_fleet_reader = _view_check(_check_fleet_reader)
_wallboard_manager = _view_check(_check_wallboard_manager)
_catalog_manager = _view_check(_check_catalog_manager)
# psa.visibility.is_msp_staff: the ticket workspace views and the AI Inbox.
_psa_tech = _view_check(lambda u, ctx: _is_msp_staff(u))


def _global_kb_alone(ctx):
    """base.html's old rule: Global KB sat in the bar only while PSA is off
    (with PSA on it is Service Management → Knowledge Base)."""
    return bool(ctx.get('global_kb_enabled') and not ctx.get('psa_enabled')
                and _staff_user_or_superuser(ctx))


@dataclass(frozen=True)
class Tab:
    label: str
    url_name: str = ''
    icon: str = ''
    args: tuple = ()
    gate: object = None
    modal: str = ''        # id of a modal in base.html this tab opens instead
    dom_id: str = ''       # an id base.html's scripts look for
    download: bool = False  # a file download rather than a page
    keywords: str = ''     # extra words the settings search matches
    # Sub-pages (forms, detail pages, a hub's children) that mark this tab
    # as the current one.
    also: tuple = ()
    # A shortcut to a page whose home is another section (My Work → My Tasks,
    # which lives in Scheduling). It is drawn in this section's strip but not
    # indexed here, never marked current here and not nested in the sidebar,
    # so the page keeps one place in the navigation.
    link_only: bool = False
    # A view of the page chosen by its query string ((('view', 'sla'),)):
    # the tab links to url?view=sla and is the current one only while the
    # request carries those values. A sibling tab for the same page without
    # a query is then not current (Tickets: All Tickets vs. its SLA view).
    query: tuple = ()


@dataclass(frozen=True)
class Section:
    key: str
    menu: str
    label: str
    tabs: tuple
    gate: object = None
    # False where the landing page already carries its own local nav
    # (hardware/_nav.html, readiness/_nav.html), and for the settings
    # categories, whose pages render the settings workspace instead.
    render_tabs: bool = True
    # Pages that belong to the section for the navbar's active state but are
    # not tabs (forms, detail pages).
    also: tuple = field(default=())
    icon: str = ''
    # Secondary / configuration pages of the section (rules, templates,
    # connections). They are not sidebar links: they appear in the section's
    # "Configure" menu beside its tabs, in the sidebar filter and in
    # destinations_for(), each behind its own gate. They are indexed like
    # tabs, so their pages light this section.
    configure: tuple = ()


_psa = _flag('psa_enabled')
_field_ops = _flag('field_ops_enabled')


def _check_billing_settings(u, ctx):
    """psa.billing_settings_views.settings_billing: psa.billing.config.can_view."""
    from psa.billing.config import can_view
    return can_view(u)


_billing_settings = _view_check(_check_billing_settings)
_workflows = _flag('workflows_enabled')
_contracts = _view_check(_check_contracts)
# Settings → Modules switches (core/feature_gates.py) used by several gates.
_contract_docs = _all(_flag('contracts_enabled'), _contracts)
_change_mgmt = _flag('change_management_enabled')
_procurement = _flag('procurement_enabled')
_security_alerts = _flag('security_alerts_enabled')

SECTIONS = (
    # ---- My Work ---------------------------------------------------------
    # The technician's own pages. The sidebar lists them flat (PRIMARY →
    # My Work); this section is their shared tab strip. Each tab carries the
    # gate of the page it opens.
    Section('psa_my_work', 'psa', _('My Work'), tabs=(
        Tab(_('My Queue'), 'psa:my_work', 'fa-inbox', gate=_psa,
            keywords='my work assigned sla timers waiting'),
        Tab(_('My Tasks'), 'scheduling:my_tasks', 'fa-list-check', gate=_flag('scheduling_enabled'),
            link_only=True),
        Tab(_('My Timesheet'), 'psa:my_timesheet', 'fa-clock', gate=_psa),
        Tab(_('Timesheet Approvals'), 'psa:timesheet_approval_queue', 'fa-user-clock',
            gate=_all(_psa, _timesheet_approver)),
        # resourcing.shift_views.schedule: a technician sees their own week.
        Tab(_('My Schedule'), 'resourcing:shift_schedule', 'fa-calendar-week', gate=_all(_msp_staff, _psa),
            link_only=True),
        Tab(_('My Leave'), 'resourcing:my_leave', 'fa-umbrella-beach'),
        Tab(_('My Resources'), 'resourcing:my_resourcing', 'fa-user-graduate',
            keywords='skills certifications working hours'),
        Tab(_('My Billable Target'), 'resourcing:my_billable_target', 'fa-bullseye'),
    )),

    # ---- Service Desk ------------------------------------------------------
    # The ticket workspace: All Tickets stays first (the sidebar's Tickets
    # link keeps opening /psa/tickets/); the other views are the same list
    # under ?view= (psa.views.TICKET_VIEWS), MSP technicians only, like the
    # view itself. AI Inbox mirrors psa_ai.views.ai_inbox (AI on, MSP staff).
    Section('psa_tickets', 'psa', _('Tickets'), gate=_psa, also=('psa:ticket_create',), tabs=(
        Tab(_('All Tickets'), 'psa:ticket_list', 'fa-list', keywords='tickets helpdesk'),
        Tab(_('Overview'), 'psa:ticket_list', 'fa-chart-simple', gate=_psa_tech,
            query=(('view', 'overview'),), keywords='ticket counts summary'),
        Tab(_('My Queue'), 'psa:my_work', 'fa-inbox', link_only=True),
        Tab(_('Unassigned'), 'psa:ticket_list', 'fa-user-plus', gate=_psa_tech,
            query=(('view', 'unassigned'),), keywords='unassigned assign dispatch pick up'),
        Tab(_('SLA'), 'psa:ticket_list', 'fa-stopwatch', gate=_psa_tech,
            query=(('view', 'sla'),), keywords='sla at risk breached overdue deadline'),
        Tab(_('Escalated'), 'psa:ticket_list', 'fa-arrow-up-right-dots', gate=_psa_tech,
            query=(('view', 'escalated'),), keywords='escalated escalation l2 l3'),
        Tab(_('Approvals'), 'psa:ticket_list', 'fa-circle-check', gate=_psa_tech,
            query=(('view', 'approvals'),), keywords='ticket approvals pending cab'),
        Tab(_('AI Inbox'), 'psa_ai:inbox', 'fa-wand-magic-sparkles', gate=_all(_ai_enabled, _psa_tech)),
    ), configure=(
        Tab(_('Recurring Tickets'), 'psa:recurring_list', 'fa-repeat'),
        Tab(_('Canned Replies'), 'psa:canned_reply_list', 'fa-magic'),
        Tab(_('Email Ingestion'), 'psa:email_config_list', 'fa-envelope-open-text'),
        # MSP-wide automation; the views are MSP staff only.
        Tab(_('Workflow Rules'), 'psa:workflow_rule_list', 'fa-bolt', gate=_msp_staff),
        Tab(_('Workflow Flow Map'), 'psa:workflow_rule_map', 'fa-project-diagram',
            # psa_manage_workflow_rules (psa.workflow_access.can_manage).
            gate=_all(_workflow_manager, _msp_staff)),
    )),
    Section('psa_dispatch', 'psa', _('Dispatch Board'), gate=_all(_msp_staff, _psa), tabs=(
        Tab(_('Dispatch Board'), 'psa:dispatch_board', 'fa-table-list'),
        # Routing pages check their own permissions (manage / test / override).
        Tab(_('Routing Triage'), 'ticket_routing:triage', 'fa-inbox', gate=_msp_staff),
        # psa.views.dispatch_heatmap: MSP staff (_staff_or_403).
        Tab(_('Load Heatmap'), 'psa:dispatch_heatmap', 'fa-table-cells'),
    ), configure=(
        Tab(_('Ticket Routing'), 'ticket_routing:overview', 'fa-route', gate=_msp_staff,
            keywords='routing rules queues on-call'),
    )),
    # Who works when, and where dispatch may see them.
    Section('psa_shifts', 'psa', _('Shifts & Locations'), gate=_all(_msp_staff, _psa), tabs=(
        Tab(_('Shift Schedule'), 'resourcing:shift_schedule', 'fa-user-clock'),
        # A technician's own opt-in to share their position with dispatch.
        Tab(_('Location Sharing'), 'field_ops:dispatch_sharing', 'fa-location-dot', gate=_field_ops),
        # field_ops.views.timeclock_dashboard: staff holding resourcing_view_payroll.
        Tab(_('Timeclock'), 'field_ops:timeclock_dashboard', 'fa-stopwatch',
            gate=_all(_field_ops, _payroll_reader)),
    ), configure=(
        Tab(_('Shift Templates'), 'resourcing:shift_templates', 'fa-layer-group', gate=_shift_manager),
        Tab(_('Dispatch Locations'), 'field_ops:dispatch_geo_settings', 'fa-map-location-dot',
            gate=_all(_field_ops, _geo_admin)),
    )),
    Section('ops_scheduling', 'ops', _('Scheduling'), gate=_flag('scheduling_enabled'), tabs=(
        Tab(_('All Tasks'), 'scheduling:task_list', 'fa-tasks'),
        Tab(_('My Tasks'), 'scheduling:my_tasks', 'fa-user-check'),
        Tab(_('Calendar'), 'scheduling:task_calendar', 'fa-calendar-alt'),
    ), configure=(
        Tab(_('Wallboard'), 'scheduling:wallboard_settings', 'fa-tv', gate=_all(_msp_staff, _wallboard_manager)),
    )),
    Section('psa_projects', 'psa', _('Projects'), gate=_all(_psa, _flag('projects_enabled')), tabs=(
        Tab(_('Projects'), 'psa:project_list', 'fa-diagram-project'),
    ), configure=(
        Tab(_('Project Templates'), 'psa:project_template_list', 'fa-clipboard-list'),
    )),
    Section('psa_service', 'psa', _('Service Management'), gate=_psa, tabs=(
        Tab(_('Service Catalog'), 'psa:service_catalog', 'fa-th'),
        Tab(_('Catalog Changes'), 'psa:catalog_change_list', 'fa-clipboard-check',
            gate=_view_check(_check_catalog_changes)),
        Tab(_('Change Requests'), 'psa:change_request_list', 'fa-code-branch',
            gate=_all(_change_mgmt, _perm('change_view'))),
        Tab(_('Problems'), 'psa:problem_list', 'fa-bug', gate=_all(_change_mgmt, _perm('problem_view'))),
        Tab(_('Releases'), 'psa:release_list', 'fa-rocket', gate=_all(_change_mgmt, _perm('release_view'))),
        Tab(_('Approvals'), 'psa:approval_list', 'fa-circle-check', gate=_msp_staff),
        # Phase 115.1/115.3: technicians' own way in (the pages check scope and permissions themselves).
        Tab(_('Held Replies'), 'service_intelligence:communication_held', 'fa-hourglass-half', gate=_msp_staff,
            keywords='service intelligence reply approval supervisor held'),
        Tab(_('Customer Preferences'), 'service_intelligence:communication_preferences', 'fa-comments',
            gate=_msp_staff, keywords='service intelligence communication technical level length format'),
        # Phase 115.17: the Service Intelligence product page; its reports (115.4, 115.12) light it.
        Tab(si_branding.NAME, 'service_intelligence:overview', si_branding.ICON, gate=_msp_staff,
            keywords='service intelligence overview communication quality coaching knowledge reuse template '
                     'success rate recurring issues response review',
            also=('service_intelligence:communication_report', 'service_intelligence:knowledge')),
        # The Knowledge Base lives under Knowledge & Vault (no shortcut here: tab budget).
    )),
    # Workflows: runbooks (processes, a module switch), the ticket support
    # workflows (routing managers) and the rule templates / suggestions whose
    # home is Administration → Automation.
    Section('ops_workflows', 'ops', _('Workflows'), also=('support_workflows:admin_new',
                                                         'support_workflows:admin_edit'), tabs=(
        Tab(_('Runbooks'), 'processes:process_list', 'fa-tasks', gate=_all(_workflows, _org_perm('docs_view')),
            keywords='workflows processes procedures'),
        # processes.views.runbook_dashboard needs a customer selected.
        Tab(_('Workflow Dashboard'), 'processes:runbook_dashboard', 'fa-gauge', gate=_all(_workflows, _has_org),
            keywords='runbook dashboard'),
        Tab(_('Support Workflows'), 'support_workflows:admin', 'fa-diagram-next',
            gate=_all(_psa, _routing_manager), keywords='ticket workflows guided troubleshooting'),
        Tab(_('Templates'), 'psa:workflow_template_list', 'fa-clone', gate=_all(_psa, _msp_staff),
            link_only=True),
        # OPTIONAL AI: suggestions come from the AI engine.
        Tab(_('Suggestions'), 'psa:workflow_suggestion_list', 'fa-lightbulb',
            gate=_all(_psa, _msp_staff, _ai_enabled), link_only=True),
    )),

    # ---- Clients -------------------------------------------------------------
    # The organization list is every technician's "All clients" page (client
    # switcher) and a customer user's list of their organizations.
    Section('clients_all', 'clients', _('Customers'), tabs=(
        # The client workspace (owned by the client-workspace pages) and its
        # forms light Clients; the workspace draws its own ?tab= strip.
        Tab(_('All Customers'), 'accounts:organization_list', 'fa-building', also=(
            'accounts:organization_detail', 'accounts:organization_edit',
            'accounts:organization_create', 'accounts:organization_delete',
            'accounts:organization_service_info', 'accounts:ownership_transfer',
            'accounts:member_add', 'accounts:member_edit', 'accounts:member_remove')),
    )),

    # One item in the Clients group (not a new menu): the onboarding wizard.
    Section('clients_onboarding', 'clients', _('Onboard Customer'), tabs=(
        Tab(_('Onboard Customer'), 'onboarding:start', 'fa-user-plus',
            gate=_all(_flag('onboarding_enabled'), _msp_staff, _perm_any_org('manage_customer_onboarding')),
            also=('onboarding:session', 'onboarding:step'),
            keywords='onboarding new customer wizard lifecycle change renewal offboarding'),
    )),

    # ---- Assets & Network ----------------------------------------------------
    Section('assets_all', 'assets', _('All Assets'), tabs=(
        Tab(_('All Assets'), 'assets:asset_list', 'fa-box'),
        Tab(_('Serial Search'), 'assets:serial_search', 'fa-barcode'),
        Tab(_('Scan Asset'), 'assets:asset_scan', 'fa-qrcode', gate=_msp_staff,
            keywords='barcode qr nfc tag scanner camera phone field'),
        # require_organization_context: needs a customer selected.
        Tab(_('Network Scan Import'), 'assets:network_scan_import', 'fa-satellite-dish', gate=_has_org),
    )),
    # hardware/_nav.html already is this section's local nav.
    Section('assets_hardware', 'assets', _('Hardware & Ports'), render_tabs=False, tabs=(
        Tab(_('Devices'), 'hardware:device_list', 'fa-server'),
        Tab(_('Cables'), 'hardware:cable_list', 'fa-ethernet'),
        # The same VLAN records as IPAM → VLANs, seen from the switch ports
        # (tagged / untagged members, VLAN groups).
        Tab(_('VLAN Ports'), 'hardware:vlan_list', 'fa-layer-group', keywords='vlans tagged untagged groups'),
        Tab(_('Labels'), 'hardware:labels', 'fa-tags'),
        Tab(_('Import / export'), 'hardware:import_csv', 'fa-file-csv'),
        Tab(_('Hardware Catalog'), 'hardware:catalog', 'fa-book', keywords='models catalog'),
    )),
    Section('assets_diagrams', 'assets', _('Network Diagrams'), render_tabs=False, tabs=(
        Tab(_('Physical Connectivity'), 'hardware:diagram', 'fa-project-diagram', args=('connectivity',),
            keywords='connectivity topology'),
        Tab(_('VLAN View'), 'hardware:diagram', 'fa-sitemap', args=('vlan',)),
    )),
    Section('assets_infra', 'assets', _('Infrastructure'), tabs=(
        Tab(_('Racks'), 'monitoring:rack_list', 'fa-server'),
        Tab(_('Network Closets'), 'monitoring:network_closet_list', 'fa-network-wired'),
        Tab(_('Patch Panels'), 'monitoring:patch_panel_list', 'fa-grip'),
        Tab(_('Port Configurations'), 'assets:port_config_list', 'fa-ethernet'),
    )),
    # Customer backup health (backup_monitoring); not the platform's own backups.
    Section('assets_backups', 'assets', _('Backup Monitoring'),
            gate=_all(_flag('backup_monitoring_enabled'), _perm_any_org('view_backup_status')),
            render_tabs=False, tabs=(
        Tab(_('Dashboard'), 'backup_monitoring:dashboard', 'fa-database',
            also=('backup_monitoring:customer_detail', 'backup_monitoring:job_detail',
                  'backup_monitoring:policy_edit', 'backup_monitoring:system_create',
                  'backup_monitoring:system_edit', 'backup_monitoring:customer_report',
                  'backup_monitoring:system_detail')),
        Tab(_('Overview & Coverage'), 'backup_monitoring:overview', 'fa-shield-halved',
            also=('backup_monitoring:coverage_review', 'backup_monitoring:asset_coverage')),
        Tab(_('Alerts'), 'backup_monitoring:alert_list', 'fa-bell'),
        Tab(_('Restore Tests'), 'backup_monitoring:restore_test_list', 'fa-rotate-left',
            also=('backup_monitoring:restore_test_create', 'backup_monitoring:restore_test_evidence')),
        Tab(_('Restore Requests'), 'backup_monitoring:restore_request_list', 'fa-clock-rotate-left',
            also=('backup_monitoring:restore_request_create', 'backup_monitoring:restore_request_detail',
                  'backup_monitoring:restore_request_decide', 'backup_monitoring:restore_request_advance')),
        Tab(_('Connections'), 'backup_monitoring:connection_list', 'fa-plug',
            gate=_perm_any_org('manage_backup_integrations'),
            also=('backup_monitoring:connection_create', 'backup_monitoring:connection_edit',
                  'backup_monitoring:connection_provider_new',
                  'backup_monitoring:connection_groups')),
    )),
    # Managed devices from MDM providers (mdm); MSP technicians only.
    Section('assets_mdm', 'assets', _('Device Management'),
            gate=_all(_flag('mdm_enabled'), _mdm_access('integrations_view')),
            render_tabs=False, tabs=(
        Tab(_('Overview'), 'mdm:dashboard', 'fa-mobile-screen',
            also=('mdm:policy_edit',), keywords='mdm intune jamf kandji android apple business manager'),
        Tab(_('Managed Devices'), 'mdm:device_list', 'fa-tablet-screen-button'),
        Tab(_('Device Compliance'), 'mdm:compliance', 'fa-shield-halved'),
        Tab(_('Device Report'), 'mdm:report', 'fa-table-list'),
        Tab(_('MDM Connections'), 'mdm:connection_list', 'fa-plug',
            gate=_mdm_access('integrations_configure'),
            also=('mdm:connection_create', 'mdm:connection_edit', 'mdm:connection_provider_new')),
    )),
    Section('assets_ipam', 'assets', _('IPAM'), tabs=(
        Tab(_('Subnets & IPs'), 'monitoring:subnet_list', 'fa-sitemap', keywords='ipam subnets addresses'),
        # The VLAN register with its subnets (the canonical VLAN list).
        Tab(_('VLANs'), 'monitoring:vlan_list', 'fa-layer-group'),
    )),
    Section('ops_inventory', 'ops', _('Inventory'), gate=_all(_flag('inventory_enabled'), _staff_user_or_superuser), tabs=(
        Tab(_('Dashboard'), 'inventory:inventory_dashboard', 'fa-tachometer-alt'),
        Tab(_('All Items'), 'inventory:item_list', 'fa-boxes'),
        Tab(_('Low Stock'), 'inventory:low_stock_report', 'fa-exclamation-triangle'),
        Tab(_('Tools'), 'inventory:tool_list', 'fa-screwdriver-wrench'),
    )),
    # The fleet pages are MSP staff only (vehicles/urls.py).
    Section('ops_vehicles', 'ops', _('Vehicles'), gate=_all(_msp_staff, _fleet_reader, _flag('vehicles_enabled')),
            also=('vehicles:inventory_global_list', 'vehicles:inventory_by_vehicle',
                  'vehicles:shop_inventory_list'), tabs=(
        Tab(_('All Vehicles'), 'vehicles:vehicle_list', 'fa-truck'),
        Tab(_('Service Alerts'), 'vehicles:service_alert_list', 'fa-bell'),
        Tab(_('Vehicle Inventory'), 'vehicles:inventory_list', 'fa-boxes-stacked'),
    )),

    # ---- Business ------------------------------------------------------------
    Section('mod_crm', 'modules', _('CRM'), gate=_all(_msp_staff, _flag('crm_enabled')), tabs=(
        Tab(_('Overview'), 'crm:home', 'fa-home'),
        Tab(_('Pipeline'), 'crm:pipeline', 'fa-columns'),
        Tab(_('Leads'), 'crm:lead_list', 'fa-user-plus'),
        Tab(_('Opportunities'), 'crm:opportunity_list', 'fa-handshake'),
        Tab(_('Campaigns'), 'crm:campaign_list', 'fa-bullhorn'),
        Tab(_('Commissions'), 'crm:commission_list', 'fa-hand-holding-usd'),
        Tab(_('Commission Rules'), 'crm:commission_rule_list', 'fa-cogs'),
    )),
    # One Contracts heading over two distinct systems: the PSA service
    # agreements (billing) and the contract-document system (drafting,
    # clauses, signing). Each tab keeps its own gate.
    Section('mod_contracts', 'modules', _('Contracts'), tabs=(
        Tab(_('Service Desk Contracts'), 'psa:contract_list', 'fa-file-contract', gate=_psa,
            keywords='service agreements billing'),
        Tab(_('Contract Documents'), 'contracts:dashboard', 'fa-file-signature', gate=_contract_docs,
            keywords='agreements signing e-signature msa sow proposals'),
        Tab(_('Templates'), 'contracts:template_list', 'fa-file-lines', gate=_contract_docs),
        Tab(_('Clauses'), 'contracts:clause_list', 'fa-paragraph', gate=_contract_docs),
    ), configure=(
        Tab(_('Contract Settings'), 'contracts:settings', 'fa-sliders',
            gate=_all(_contract_docs, _view_check(_check_contract_settings))),
    )),
    # licensing/_nav.html is this section's local nav. MSP staff only
    # (/licensing/ is a STAFF_ONLY_PREFIX).
    Section('mod_licensing', 'modules', _('Licensing'), gate=_all(_msp_staff, _flag('licensing_enabled')),
            render_tabs=False,
            also=('licensing:customer', 'licensing:subscription_detail', 'licensing:subscription_create',
                  'licensing:subscription_edit', 'licensing:renewals', 'licensing:mappings'), tabs=(
        Tab(_('Licensing'), 'licensing:overview', 'fa-key'),
    )),
    Section('psa_quotes', 'psa', _('Quotes'), gate=_all(_psa, _flag('quotes_enabled')), tabs=(
        Tab(_('Quotes'), 'psa:quote_list', 'fa-file-invoice-dollar'),
    )),
    Section('psa_invoices', 'psa', _('Invoices'), gate=_psa, tabs=(
        Tab(_('Invoices'), 'psa:invoice_list', 'fa-file-invoice'),
    )),
    Section('psa_billing', 'psa', _('Billing'), gate=_psa, tabs=(
        Tab(_('Aging Report'), 'psa:aging_report', 'fa-chart-column', gate=_aging_reader),
        Tab(_('Billing Review'), 'psa:billing_review', 'fa-list-check', gate=_billing_reviewer),
        # Online payments, refunds and provider connections (payments app): MSP staff only.
        Tab(_('Payments'), 'payments:index', 'fa-credit-card', gate=_msp_staff,
            also=('payments:connection_create', 'payments:connection_edit', 'payments:attempt_detail',
                  'payments:connection_provider_new')),
        # Phase 68: price book and service plans (pricing app), MSP staff only.
        Tab(_('Price Book & Plans'), 'pricing:home', 'fa-tags', gate=_view_check(_check_price_book_reader),
            keywords='products services catalog sku service plans pricing',
            also=('pricing:book_create', 'pricing:book_detail', 'pricing:book_edit', 'pricing:item_create',
                  'pricing:item_edit', 'pricing:plan_create', 'pricing:plan_detail', 'pricing:plan_edit')),
    )),
    # Purchasing carries vendor costs: MSP staff only (psa.views._msp_staff_only).
    Section('psa_procurement', 'psa', _('Procurement'), gate=_all(_msp_staff, _psa, _procurement), tabs=(
        Tab(_('Requisitions'), 'psa:requisition_list', 'fa-clipboard-list'),
        Tab(_('Purchase Orders'), 'psa:po_list', 'fa-file-invoice'),
        Tab(_('Back-orders'), 'psa:back_order_list', 'fa-hourglass-half'),
        # 73.7: vendor bills (three-way match, approval, accounting push) and returns.
        Tab(_('Vendor bills'), 'psa:vendor_bill_list', 'fa-file-invoice-dollar',
            keywords='accounts payable three-way match vendor invoice rma return credit',
            also=('psa:vendor_bill_detail', 'psa:vendor_bill_edit', 'psa:vendor_bill_new',
                  'psa:vendor_rma_new', 'psa:vendor_rma_detail', 'psa:po_bill_customer')),
        Tab(_('Vendors'), 'psa:vendor_list', 'fa-truck', link_only=True),
    )),
    Section('psa_vendors', 'psa', _('Vendors'), gate=_all(_msp_staff, _psa, _procurement), tabs=(
        Tab(_('Vendors'), 'psa:vendor_list', 'fa-truck'),
    )),
    Section('mod_pulse', 'modules', _('Pulse Checks'), gate=_all(_msp_staff, _flag('pulse_enabled')),
            also=('pulse:check_create', 'pulse:check_detail', 'pulse:check_edit', 'pulse:check_send',
                  'pulse:send_detail'), tabs=(
        Tab(_('Pulse Checks'), 'pulse:check_list', 'fa-heart-pulse'),
        Tab(_('Opt-outs'), 'pulse:opt_out_list', 'fa-user-slash'),
    )),

    Section('mod_health', 'modules', _('Customer Health'), gate=_all(_msp_staff, _flag('client_health_enabled')),
            also=('health_score:detail', 'health_score:recompute'), tabs=(
        Tab(_('Customer Health'), 'health_score:list', 'fa-heart-circle-check'),
        Tab(_('Weights'), 'health_score:settings', 'fa-sliders', gate=_perm('manage_health_score_settings')),
    )),

    # ---- Knowledge & Vault ---------------------------------------------------
    Section('docs_documents', 'docs', _('Documentation'), tabs=(
        Tab(_('Documents'), 'docs:document_list', 'fa-file-alt'),
        Tab(_('Office Templates'), 'office:template_list', 'fa-file-word', gate=_office_templates),
    )),
    # One Knowledge Base entry point: the PSA knowledge browser while PSA is
    # on, the documentation-side global KB list while it is off. Both read
    # the same global KB articles; each is staff only.
    Section('docs_kb', 'docs', _('Knowledge Base'), tabs=(
        Tab(_('Knowledge Base'), 'psa:kb_browse', 'fa-book',
            gate=_all(_psa, _msp_staff, _flag('global_kb_enabled')), keywords='kb articles global'),
        Tab(_('Knowledge Base'), 'docs:global_kb_list', 'fa-book', gate=_global_kb_alone,
            keywords='kb articles global'),
    )),
    Section('docs_diagrams', 'docs', _('Diagrams'), tabs=(
        Tab(_('Diagrams'), 'docs:diagram_list', 'fa-project-diagram', gate=_flag('diagrams_enabled')),
        Tab(_('Import Floor Plans'), 'locations:floor_plan_import', 'fa-file-upload',
            gate=_org_perm('assets_create')),
    )),
    Section('docs_review', 'docs', _('Review & Publishing'), tabs=(
        Tab(_('Drafts'), 'docs:document_drafts_list', 'fa-pen-ruler'),
        Tab(_('Approval Queue'), 'docs:kb_approval_queue', 'fa-check-double'),
        Tab(_('Review Queue'), 'docs:kb_review_queue', 'fa-calendar-check'),
        Tab(_('Archived'), 'docs:document_archived_list', 'fa-box-archive'),
        Tab(_('KB Analytics'), 'docs:kb_analytics', 'fa-chart-line', gate=_staff_user_or_superuser),
    )),
    # readiness/_nav.html already is this section's local nav.
    Section('docs_readiness', 'docs', _('Documentation Readiness'), gate=_flag('readiness_enabled'),
            render_tabs=False, tabs=(
        Tab(_('Documentation Readiness'), 'readiness:overview', 'fa-clipboard-check'),
    )),
    Section('vault_passwords', 'vault', _('Password Vault'), tabs=(
        Tab(_('Passwords'), 'vault:password_list', 'fa-key'),
        # vault.views.vault_reveal_request_list: superuser or MSP staff.
        Tab(_('Reveal Requests'), 'vault:reveal_request_list', 'fa-eye', gate=_staff_user_or_superuser),
        # 151.12: your requests, grants and checkouts (every vault user).
        Tab(_('Vault Access'), 'vault:access_overview', 'fa-user-lock'),
        # 151.13 / 151.14: operational security pages (vault security viewers only).
        Tab(_('Vault Security Incidents'), 'vault:security_incidents', 'fa-user-shield',
            gate=_view_check(_check_vault_incidents),
            also=('vault:security_incident_detail', 'vault:security_detection')),
        Tab(_('Emergency Lockdown'), 'vault:lockdown_overview', 'fa-lock',
            gate=_view_check(_check_vault_lockdown), also=('vault:lockdown_detail',)),
        # 151.20 / 151.22: the summary page; the setup guide opens from it (tab budget).
        Tab(_('Vault Security'), 'vault:security_dashboard', 'fa-shield-halved',
            gate=_view_check(_check_vault_security_dashboard), also=('vault:security_setup',)),
    ), configure=(
        Tab(_('Vault Access Review'), 'vault:access_review', 'fa-user-check',
            gate=_view_check(_check_vault_access_review)),
        Tab(_('Vault Offboarding'), 'vault:offboarding_index', 'fa-user-minus',
            gate=_view_check(_check_vault_offboarding), also=('vault:offboarding_report',)),
        Tab(_('Vault Access Rules'), 'vault:access_rule_list', 'fa-shield-halved',
            gate=_view_check(_check_access_rules)),
        Tab(_('Vault Classifications'), 'vault:classification_policy', 'fa-layer-group',
            gate=_view_check(_check_vault_classifications), also=('vault:password_classification',)),
        Tab(_('Vault Key Rotation'), 'vault:key_rotation', 'fa-rotate', gate=_view_check(_check_vault_key_rotation),
            also=('vault:migration',)),
    )),
    Section('vault_personal', 'vault', _('My Vault'), tabs=(
        Tab(_('My Vault'), 'vault:personal_vault_list', 'fa-sticky-note'),
    )),
    Section('vault_notes', 'vault', _('Secure Notes'), gate=_flag('secure_notes_enabled'), tabs=(
        Tab(_('Inbox'), 'core:secure_note_inbox', 'fa-inbox'),
        Tab(_('Sent'), 'core:secure_note_sent', 'fa-paper-plane'),
        Tab(_('Secret Links'), 'core:secure_note_links_dashboard', 'fa-link'),
    )),

    # ---- Security & Monitoring ----------------------------------------------
    # Operational security (alerts, incidents); the administrative security
    # settings are Administration → Security.
    Section('mod_security', 'modules', _('Security Alerts'), gate=_all(_msp_staff, _psa, _security_alerts), tabs=(
        Tab(_('Security Alerts'), 'security_alerts:alert_list', 'fa-triangle-exclamation'),
    ), configure=(
        Tab(_('Vendor Connections'), 'security_alerts:connection_list', 'fa-plug', keywords='edr',
            also=('security_alerts:connection_create', 'security_alerts:connection_edit',
                  'security_alerts:connection_provider_new')),
        Tab(_('Auto-Ticket Rules'), 'security_alerts:rule_list', 'fa-bolt'),
        Tab(_('SIEM Endpoints'), 'security_alerts:siem_endpoint_list', 'fa-tower-broadcast',
            gate=_security_reader),
        Tab(_('Weekly Digest'), 'security_alerts:digest_subscriptions', 'fa-envelope-open-text',
            gate=_digest_reader),
    )),
    # Incident handling: each view is @require_perm('security_alerts_view');
    # the MTTA report is reports_view_sla across every customer.
    Section('mod_security_ops', 'modules', _('Security Incidents'),
            gate=_all(_msp_staff, _psa, _security_alerts), tabs=(
        Tab(_('Incidents'), 'security_alerts:incident_list', 'fa-fire', gate=_security_reader),
        Tab(_('Incident Playbooks'), 'security_alerts:playbook_list', 'fa-book-open', gate=_security_reader),
        Tab(_('Threat Overview'), 'security_alerts:threat_overview', 'fa-shield-virus',
            gate=_security_reader),
        Tab(_('Alert Response Times'), 'reports:security_alert_mtta', 'fa-stopwatch',
            gate=_msp_wide('reports_view_sla'), keywords='mtta security response analytics'),
    )),
    # Cryptographic Security (Phase 158): MSP staff with crypto_view at a customer, module on.
    Section('mod_crypto_security', 'modules', _('Cryptographic Security'),
            gate=_all(_msp_staff, _crypto_security_on, _crypto_viewer), render_tabs=False, tabs=(
        Tab(_('Cryptographic Security'), 'crypto_security:overview', 'fa-lock',
            keywords='encryption tls certificates ciphers algorithms post-quantum pqc cbom',
            also=('crypto_security:customer', 'crypto_security:inventory', 'crypto_security:record', 'crypto_security:import',
                  'crypto_security:import_run', 'crypto_security:finding_list',
                  'crypto_security:finding_detail', 'crypto_security:exception_new', 'crypto_security:readiness',
                  'crypto_security:customer_policy', 'crypto_security:history', 'crypto_security:compare',
                  'crypto_security:ai_list', 'crypto_security:ai_new', 'crypto_security:ai_text',
                  'crypto_security:customer_sites', 'crypto_security:peer_list', 'crypto_security:dashboard', 'crypto_security:finding_search', 'crypto_security:customer_dashboard',
                  'crypto_security:guide', 'crypto_security:retention', 'crypto_security:health', 'crypto_security:customer_data',
                  'crypto_security:alert_list', 'crypto_security:subscription_new', 'crypto_security:subscription_edit',
                  'crypto_security:request_list', 'crypto_security:request_new', 'crypto_security:report_center', 'crypto_security:report_new', 'crypto_security:report_detail',
                  'crypto_security:template_new', 'crypto_security:template_edit', 'crypto_security:schedule_list',
                  'crypto_security:plan_list', 'crypto_security:plan_new', 'crypto_security:plan_detail',
                  'crypto_security:plan_edit', 'crypto_security:estimate',
                  'crypto_security:vendor_list', 'crypto_security:vendor_detail', 'crypto_security:vendor_new',
                  'crypto_security:vendor_edit',
                  'crypto_security:context_list',
                  'crypto_security:context_edit', 'crypto_security:scope_list',
                  'crypto_security:scope_new', 'crypto_security:scope_detail')),
    )),
    # Threat & Exposure (Phase 118): the MSP-wide dashboard (118.19), MSP
    # staff with threat_view_global_dashboard while the module is on.
    Section('mod_threat_exposure', 'modules', _('Threat & Exposure'),
            gate=_all(_msp_staff, _threat_exposure_on, _threat_dashboard), render_tabs=False, tabs=(
        Tab(_('Threat & Exposure Dashboard'), 'threat_exposure:dashboard', 'fa-shield-virus',
            also=('threat_exposure:dashboard_customers', 'threat_exposure:dashboard_export')),
    )),
    # 113.33: alert policy (which RMM / monitoring alerts open tickets,
    # maintenance windows) is set up rarely, so it is the Configure menu of
    # the alerts page it governs rather than a sidebar entry of its own.
    # Without an RMM the entry lands on the policy page for routing managers.
    Section('ops_alerts', 'ops', _('Alerts'),
            gate=_all(_msp_staff, _any(_rmm_present, _all(_psa, _routing_manager))), tabs=(
        Tab(_('RMM Alerts'), 'integrations:rmm_alerts', 'fa-bell', gate=_rmm_present,
            keywords='monitoring rmm alerts'),
    ), configure=(
        Tab(_('Alert Policies'), 'ticket_routing:alerts', 'fa-sliders', gate=_all(_psa, _routing_manager),
            keywords='alert policy rules auto ticket maintenance suppression rmm',
            also=('ticket_routing:alert_rule_new', 'ticket_routing:alert_rule_edit',
                  'ticket_routing:alert_maintenance')),
    )),
    # Threat Intelligence (Phase 119, 119.13): MSP staff with threat_view_intel while the module
    # and "Threat intelligence" are on. The pages carry their own local tabs (ti/_nav.html).
    Section('mod_threat_intel', 'modules', _('Threat Intelligence'),
            gate=_all(_msp_staff, _threat_exposure_on, _threat_intel), render_tabs=False, tabs=(
        Tab(_('Intelligence Overview'), 'threat_exposure:ti_overview', 'fa-satellite-dish',
            keywords='threat intelligence cve kev vulnerabilities'),
        Tab(_('Threat Newsfeed'), 'threat_exposure:ti_news', 'fa-rss', keywords='security news advisories'),
        Tab(_('CVE Explorer'), 'threat_exposure:ti_explorer', 'fa-magnifying-glass',
            also=('threat_exposure:ti_explorer_export', 'threat_exposure:ti_threat', 'threat_exposure:ti_ai')),
        Tab(_('Dismissed Threats'), 'threat_exposure:ti_dismissals', 'fa-eye-slash'),
        Tab(_('Intelligence Health'), 'threat_exposure:ti_health', 'fa-heart-pulse',
            keywords='intelligence health feeds sources stale failing retention backlog'),
        Tab(_('Watchlists'), 'threat_exposure:ti_watchlists', 'fa-binoculars', gate=_threat_intel_watch,
            also=('threat_exposure:ti_watchlist',)),
        Tab(_('My Briefings'), 'threat_exposure:ti_briefings', 'fa-newspaper', gate=_threat_intel_watch),
    )),
    Section('ops_monitoring', 'ops', _('Monitoring'), gate=_flag('monitoring_enabled'), tabs=(
        Tab(_('Website Monitors'), 'monitoring:website_monitor_list', 'fa-globe'),
        Tab(_('WAN Connections'), 'monitoring:wan_monitor_list', 'fa-network-wired'),
        Tab(_('Expirations'), 'monitoring:expiration_list', 'fa-calendar-times'),
        Tab(_('Status Pages'), 'statuspage:list', 'fa-heart-pulse', gate=_all(_msp_staff, _flag('status_pages_enabled'))),
        Tab(_('Configuration Backups'), 'netconfig:device_list', 'fa-file-code',
            gate=_flag('netconfig_enabled'), keywords='config backups'),
    )),

    # ---- Reports -------------------------------------------------------------
    Section('mod_reports', 'modules', _('Reports'), gate=_all(_msp_staff, _flag('reports_enabled')), tabs=(
        # The reports linked from Reports Home open with Reports Home selected.
        Tab(_('Reports Home'), 'reports:home', 'fa-home', also=(
            'reports:accounting_reconciliation',
            'reports:agreement_profitability',
            'reports:agreement_reconciliation',
            'reports:ar_aging_report',
            'reports:asset_lifecycle_report',
            'reports:bank_reconciliation_report',
            'reports:billing_reconciliation_report',
            'reports:crm_sales_funnel',
            'reports:hardware_margin_report',
            'reports:kpi_dashboard',
            'reports:mrr_forecast_report',
            'reports:multi_location_report',
            'reports:operational_metrics_report',
            'reports:procurement_forecasting',
            'reports:procurement_summary',
            'reports:psa_client_health',
            'reports:psa_effective_hourly_rate',
            'reports:psa_margin_analytics',
            'reports:psa_profitability_by_client',
            'reports:psa_profitability_by_contract',
            'reports:psa_profitability_by_project',
            'reports:psa_profitability_by_tech',
            'reports:psa_reports_list',
            'reports:psa_revenue_leakage',
            'reports:psa_sla_trends',
            'reports:quote_conversion_report',
            'reports:saved_query_list',
            'reports:scheduled_list',
            'reports:sla_forecast_report',
            'reports:ticket_aging_report',
            'reports:trends_report',
            'reports:vendor_cost_history',
            'reports:workflow_performance_report',
        )),
        Tab(_('Executive Scorecard'), 'reports:exec_scorecard', 'fa-chart-pie',
            gate=_msp_wide('reports_view_financial'), keywords='executive scorecard kpi owner revenue mrr'),
        Tab(_('Dashboards'), 'reports:dashboard_list', 'fa-th-large'),
        Tab(_('Analytics'), 'reports:analytics_overview', 'fa-chart-line',
            gate=_perm('reports_view_dashboards')),
        Tab(_('Wallboards'), 'reports:wallboard_list', 'fa-tv'),
        Tab(_('Generate Reports'), 'reports:template_list', 'fa-file-pdf'),
        Tab(_('Report History'), 'reports:generated_list', 'fa-history'),
        Tab(_('Software Compliance'), 'reports:software_compliance_report', 'fa-scale-balanced',
            gate=_msp_wide('assets_view', legacy='staff')),
        # Phase 76: profitability findings and pricing recommendations.
        Tab(_('Pricing Advisor'), 'advisor:finding_list', 'fa-scale-balanced',
            gate=_view_check(_check_advisor), keywords='profitability margin pricing advisor underpriced renewal'),
    )),

    # ---- Settings center: ten categories -------------------------------------
    # The Administration landing (core:settings_home) shows them as cards;
    # each settings page carries the settings workspace header
    # (core/_settings_menu.html: category tabs plus the category's pages).
    # Every gate is the page's own check.
    Section('settings_general', 'settings', _('General'), icon='fa-sliders-h', render_tabs=False, tabs=(
        Tab(_('General Settings'), 'core:settings_general', 'fa-sliders-h', gate=_superuser,
            keywords='site name url timezone branding logo company'),
        Tab(_('Setup Assistant'), 'core:setup_assistant', 'fa-wand-magic-sparkles', gate=_superuser,
            keywords='setup assistant wizard first install getting started new install onboarding',
            also=('core:setup_assistant_step', 'core:setup_assistant_action')),
        Tab(_('Customer Portal'), 'core:settings_portal', 'fa-door-open', gate=_superuser,
            keywords='portal customer client branding logo login sign-in background url host '
                     'hostname layout navigation theme colour color welcome support contact'),
        Tab(_('Service Desk'), 'core:settings_psa', 'fa-ticket-alt', gate=_all(_superuser, _psa),
            keywords='tickets portal surfaces ai optional', also=('psa:settings', 'psa:client_settings')),
        # Phase 115: the one administration entry for Service Intelligence.
        Tab(si_branding.NAME, 'service_intelligence:settings', si_branding.ICON, gate=_superuser,
            keywords='service intelligence communication resolution workflow field service quality insights '
                     'checklists process flows closure response review optional ai exclusions limits',
            also=('service_intelligence:communication_rules', 'service_intelligence:quality_policies',
                  'service_intelligence:quality_blocked',
                  'service_intelligence:workflow_template_list', 'service_intelligence:resolution_settings')),
        # Phase 102.8: the page's own check (psa.billing.config.can_view).
        Tab(_('Billing'), 'core:settings_billing', 'fa-file-invoice-dollar', gate=_billing_settings,
            keywords='billing invoice approval threshold late fee accounting push quickbooks xero tax rate '
                     'currency overrides customer contract'),
        Tab(_('Custom Fields & Types'), 'assets:custom_field_list', 'fa-sliders-h',
            gate=_catalog_manager, keywords='asset types fields setup'),
        Tab(_('Tags'), 'core:tag_list', 'fa-tags', gate=_superuser,
            also=('core:tag_create', 'core:tag_edit', 'core:tag_delete')),
        # 113.37: links added to the sidebar's Links group (core.menu_links).
        Tab(_('Menu Links'), 'core:menu_link_list', 'fa-link', gate=_superuser,
            keywords='menu links sidebar navigation custom url bookmarks shortcuts external',
            also=('core:menu_link_create', 'core:menu_link_edit', 'core:menu_link_delete')),
        Tab(_('Holidays'), 'resourcing:holiday_list', 'fa-calendar-day',
            gate=_perm_any_org('resourcing_manage_holidays'), keywords='public holidays calendar'),
        Tab(_('Equipment Catalog'), 'assets:vendor_list', 'fa-database', gate=_msp_staff,
            keywords='vendors models asset setup'),
    )),
    Section('settings_access', 'settings', _('Users & Access'), icon='fa-users-cog',
            render_tabs=False, tabs=(
        Tab(_('Users'), 'accounts:user_list', 'fa-user', gate=_superuser,
            keywords='accounts people staff logins', also=('accounts:user_create', 'accounts:user_detail', 'accounts:user_edit',
                                                         'accounts:azure_link_review')),
        Tab(_('Members'), 'accounts:member_list', 'fa-users', gate=_members_admin,
            keywords='invite team people'),
        Tab(_('Roles'), 'accounts:role_list', 'fa-id-badge', gate=_roles_reader,
            keywords='permissions templates', also=('accounts:role_review', 'accounts:role_compare',
                                                    'accounts:permission_catalog', 'accounts:portal_access',
                                                    'accounts:access_explain', 'accounts:authorization_review')),
        Tab(_('Access groups'), 'accounts:access_group_list', 'fa-people-group', gate=_access_group_manager,
            keywords='groups teams l1 l2 l3 tech manager sales owner billing auditor',
            also=('accounts:access_group_create', 'accounts:access_group_edit')),
        Tab(_('Access reviews'), 'accounts:access_review_list', 'fa-user-check', gate=_access_group_manager,
            keywords='access review attestation recertification periodic who has access',
            also=('accounts:access_review_detail',)),
        Tab(_('Break-glass'), 'accounts:break_glass', 'fa-triangle-exclamation', gate=_superuser,
            keywords='break glass emergency account alert offboarding offboard leaver',
            also=('accounts:offboard', 'accounts:offboarding_record')),
        Tab(_('Credential rotation'), 'accounts:rotation_queue', 'fa-rotate',
            gate=_all(_msp_staff, _perm_any_org('vault_edit')),
            keywords='rotate password rotation queue offboarding leaver vault'),
        Tab(_('Access Management'), 'accounts:access_management', 'fa-users-cog', gate=_superuser,
            keywords='users roles permissions api keys tokens'),
        # Group mappings are linked from the Directory Services page (tab budget).
        Tab(_('Directory Services'), 'core:settings_directory', 'fa-address-book', gate=_superuser,
            keywords='ldap active directory ad azure entra directory groups roles group mappings',
            also=('accounts:ldap_group_mappings', 'accounts:ldap_group_mapping_delete')),
        # External audit copy (superusers) opens from the Audit Log page; superusers always
        # see this tab, and the settings row stays within its tab budget.
        Tab(_('Audit Log'), 'audit:audit_log_list', 'fa-clipboard-list', gate=_org_admin,
            keywords='activity history who syslog siem splunk tamper append-only log shipping external copy',
            also=('audit:external_copy',)),
        Tab(_('Audit integrity'), 'audit:integrity', 'fa-link',
            gate=_view_check(lambda u, ctx: _can_view_vault_security_everywhere(u)),
            keywords='audit tamper chain verify hash retention vault security'),
        Tab(_('Role Dashboards'), 'core:dashboard_role_settings', 'fa-table-cells-large',
            gate=_view_check(lambda u, ctx: _can_manage_role_dashboards(u)),
            keywords='dashboard widgets landing page sidebar quick actions role defaults presets'),
    )),
    Section('settings_security', 'settings', _('Security'), icon='fa-shield-alt', render_tabs=False, tabs=(
        Tab(_('Security Dashboard'), 'core:security_dashboard', 'fa-chart-line', gate=_superuser,
            also=('core:package_scanner_dashboard', 'core:python_scanner_dashboard')),
        Tab(_('Security Center'), 'core:security_center', 'fa-shield-halved', gate=_superuser,
            keywords='posture checks mfa coverage exceptions report export insurance review hardening',
            also=('core:security_center_report',)),
        # Offline Access is linked from the Security Settings page (tab budget).
        Tab(_('Security Settings'), 'core:settings_security', 'fa-shield-alt', gate=_superuser,
            keywords='password policy session 2fa mfa two-factor two factor authentication totp lockout login '
                     'offline access field mode saved pages queue managed devices browser enrolment retention '
                     'breach check have i been pwned hibp key',
            also=('core:settings_offline',)),
        Tab(_('Security Features'), 'core:security_features', 'fa-list-check', gate=_superuser),
        Tab(_('Technician Access'), 'tech_access:index', 'fa-user-shield', gate=_superuser,
            keywords='l1 l2 l3 presets assignments',
            also=('tech_access:why', 'tech_access:assignment_detail', 'tech_access:change_detail')),
        Tab(_('Superuser Approval'), 'tech_access:superuser_policy', 'fa-user-lock', gate=_superuser),
        Tab(_('Security keys'), 'accounts:security_keys_admin', 'fa-key',
            gate=_view_check(lambda u, ctx: _can_view_vault_security_everywhere(u)),
            keywords='hardware security key yubikey fido2 webauthn attestation aaguid u2f nfc usb vault'),
        Tab(_('Single sign-on (OIDC)'), 'oidc_sso:settings', 'fa-right-to-bracket',
            gate=_view_check(lambda u, ctx: _can_manage_sso(u)),
            keywords='sso oidc openid connect keycloak identity provider idp single sign-on federation',
            also=('oidc_sso:provider_detail',)),
        Tab(_('RMM Permissions'), 'rmm_permissions:index', 'fa-user-lock', gate=_rmm_policy_reader,
            keywords='rmm roles overrides approvals remote actions policy',
            also=('rmm_permissions:approvals', 'rmm_permissions:technician', 'rmm_permissions:customer')),
        Tab(_('Vault Visibility'), 'core:vault_visibility', 'fa-eye-slash', gate=_superuser),
        Tab(_('Firewall & GeoIP'), 'core:firewall_settings', 'fa-shield-halved', gate=_superuser,
            keywords='geo geoip geo-blocking geoblock country allowlist blocklist ip rules block fail2ban bans jails',
            # Fail2ban opens from the firewall page (tab budget of the settings row).
            also=('core:firewall_ip_rules', 'core:firewall_country_rules', 'core:firewall_logs',
                  'core:fail2ban_status')),
        Tab(_('API Access Control'), 'api_access:index', 'fa-network-wired', gate=_superuser,
            keywords='api ip allowlist denylist cidr ipv6 webhook network restriction trusted proxy x-forwarded-for',
            also=('api_access:rule_create', 'api_access:rule_edit', 'api_access:test',
                  'api_access:decisions', 'api_access:diagnostics', 'api_access:import')),
        # Scan Configuration is reached from the Vulnerability Scans page.
        Tab(_('Vulnerability Scans'), 'core:snyk_scans', 'fa-bug', gate=_superuser,
            keywords='snyk scan configuration', also=('core:settings_snyk',)),
    )),
    Section('settings_integrations', 'settings', _('Integrations'), icon='fa-plug', render_tabs=False, tabs=(
        Tab(_('Integrations'), 'integrations:integration_list', 'fa-plug',
            gate=_view_check(_check_integrations),
            keywords='psa rmm m365 unifi connections overview',
            also=('integrations:psa_new', 'integrations:psa_provider_new', 'integrations:rmm_new',
                  'integrations:rmm_provider_new')),
        Tab(_('Validation register'), 'integrations:validation_register', 'fa-clipboard-check',
            gate=_platform_viewer, keywords='verified live sandbox vendor documentation run',
            also=('integrations:validation_record',)),
        Tab(_('RMM · Rem0te'), 'integrations:rem0te_setup', 'fa-desktop', gate=_superuser,
            keywords='remote access rmm'),
        Tab(_('Connected Applications'), 'connect:index', 'fa-link', gate=_app_connections_viewer,
            keywords='agit8or connect app pairing rem0te keys kill switch',
            also=('connect:connect_app', 'connect:invite', 'connect:request_review', 'connect:detail')),
        Tab(_('Accounting'), 'integrations:accounting_list', 'fa-calculator', gate=_platform_admin,
            keywords='quickbooks xero sync queue retry webhooks',
            also=('integrations:accounting_queue', 'integrations:accounting_provider_new')),
        Tab(_('Sales Tax'), 'tax:settings', 'fa-percent', gate=_perm_any_org('manage_tax_settings'),
            keywords='sales tax avalara avatax taxjar rates exemptions nexus vat',
            also=('tax:rate_create', 'tax:rate_edit', 'tax:category_create', 'tax:category_edit',
                  'tax:provider_settings')),
        Tab(_('Distributors'), 'integrations:distributor_list', 'fa-warehouse',
            gate=_platform_admin, keywords='pricing stock suppliers ingram synnex pax8',
            also=('integrations:distributor_provider_new',)),
        Tab(_('Warranty lookups'), 'integrations:warranty_list', 'fa-shield-alt',
            gate=_platform_admin, keywords='warranty dell hp lenovo expiry',
            also=('integrations:warranty_edit', 'integrations:warranty_provider_new')),
        Tab(_('Webhooks'), 'core:webhook_list', 'fa-bolt', gate=_org_admin,
            keywords='events callbacks http notifications api', also=('core:webhook_create', 'core:webhook_edit', 'core:webhook_delete',
                  'core:webhook_deliveries')),
        Tab(_('Office Documents'), 'office:settings', 'fa-file-word', gate=_superuser,
            keywords='onlyoffice collabora editor',
            also=('office:install', 'office:managed', 'office:quarantine_list', 'office:instance_new',
                  'office:instance_provider_new',
                  'office:instance_edit', 'office:instance_delete', 'office:instance_diagnostics',
                  'office:managed_diagnostics', 'office:onlyoffice_browser_probe')),
        Tab(_('Office Documents (organization)'), 'office:org_policy', 'fa-file-word',
            gate=_office_org_manager, keywords='office editing organization policy'),
        Tab(_('Phone system'), 'telephony:settings', 'fa-phone', gate=_platform_admin,
            keywords='telephony pbx voip twilio calls screen pop click to call',
            also=('telephony:connection_new', 'telephony:connection_edit')),
    )),
    # OPTIONAL AI. The master switch (psa_ai_enabled) is in General → PSA;
    # these pages configure the provider and the ticket models, so they stay
    # open to superusers while the switch is off (the card says so).
    Section('settings_ai', 'settings', _('AI Configuration'), icon='fa-robot', render_tabs=False, tabs=(
        Tab(_('AI & LLM'), 'core:settings_ai', 'fa-robot', gate=_superuser,
            keywords='llm large language model openai anthropic models optional ai provider api key',
            also=('core:settings_ai_provider',)),
        Tab(_('Ticket AI models'), 'psa_ai:profiles', 'fa-wand-magic-sparkles', gate=_superuser,
            keywords='llm optional ai profiles models'),
    )),
    Section('settings_automation', 'settings', _('Automation'), icon='fa-gears', render_tabs=False, tabs=(
        Tab(_('Task Scheduler'), 'core:settings_scheduler', 'fa-clock', gate=_superuser,
            keywords='cron jobs periodic'),
        Tab(_('Workflow Templates'), 'psa:workflow_template_list', 'fa-clone', gate=_all(_psa, _msp_staff),
            keywords='ticket rules starter'),
        # OPTIONAL AI: suggestions come from the AI engine.
        Tab(_('Workflow Suggestions'), 'psa:workflow_suggestion_list', 'fa-lightbulb',
            gate=_all(_psa, _msp_staff, _ai_enabled), keywords='ai rules'),
    )),
    Section('settings_email', 'settings', _('Communications'), icon='fa-envelope',
            render_tabs=False, tabs=(
        Tab(_('SMTP / Email'), 'core:settings_smtp', 'fa-envelope', gate=_superuser,
            keywords='email e-mail mail outgoing smtp server sender notifications'),
        Tab(_('SMS Provider'), 'core:settings_sms', 'fa-sms', gate=_superuser,
            keywords='sms twilio plivo vonage telnyx text messages', also=('core:settings_sms_provider',)),
        Tab(_('Consultation Requests'), 'core:consult_requests', 'fa-comments', gate=_superuser),
    )),
    Section('settings_features', 'settings', _('Modules'), icon='fa-puzzle-piece',
            render_tabs=False, tabs=(
        Tab(_('Feature Toggles'), 'core:settings_features', 'fa-toggle-on', gate=_superuser,
            keywords='enable disable on off psa crm features modules'),
        Tab(_('Optional Modules'), 'core:settings_modules', 'fa-puzzle-piece', gate=_superuser),
        Tab(_('Field Ops'), 'field_ops:settings', 'fa-location-crosshairs', gate=_field_ops_admin,
            keywords='gps geofence retention'),
        Tab(_('Cryptographic Security'), 'crypto_security:settings', 'fa-lock',
            gate=_all(_crypto_security_on, _crypto_admin),
            keywords='encryption post-quantum emergency stop collection authorization'),
        Tab(_('Cryptographic policies'), 'crypto_security:policies', 'fa-lock',
            gate=_all(_crypto_security_on, _crypto_policy_admin), keywords='nist standards transition dates profile',
            also=('crypto_security:policy_detail',)),
        Tab(_('Cryptographic risk weights'), 'crypto_security:weights', 'fa-lock',
            gate=_all(_crypto_security_on, _crypto_policy_admin), keywords='scoring priority factors'),
        Tab(_('Threat & Exposure'), 'threat_exposure:settings', 'fa-shield-halved',
            gate=_all(_threat_exposure_on, _threat_exposure_admin),
            keywords='threat exposure risk assessment weights scoring templates',
            also=('threat_exposure:template_list', 'threat_exposure:endpoint_freshness',
                  'threat_exposure:answer_sets')),
    )),
    Section('settings_system', 'settings', _('System'), icon='fa-server', render_tabs=False, tabs=(
        Tab(_('System Status'), 'core:system_status', 'fa-heartbeat', gate=_superuser,
            keywords='health services disk'),
        Tab(_('System Updates'), 'core:system_updates', 'fa-sync-alt', gate=_superuser,
            keywords='update upgrade version release'),
        Tab(_('Mobile Apps'), 'core:mobile_apps_admin', 'fa-mobile-alt', gate=_superuser,
            keywords='android apk builds'),
        Tab(_('Interface components'), 'core:component_showcase', 'fa-swatchbook', gate=_superuser,
            keywords='ui style guide design system components showcase theme density'),
    )),
    Section('settings_maintenance', 'settings', _('Maintenance'), icon='fa-tools', render_tabs=False, tabs=(
        Tab(_('Maintenance'), 'core:maintenance', 'fa-tools', gate=_superuser, keywords='cleanup backup'),
        Tab(_('Off-host Backups'), 'core:offhost_backup', 'fa-cloud-arrow-up', gate=_superuser,
            keywords='backup offsite off-site sftp restore verification disaster recovery escrow'),
        Tab(_('Data Import'), 'imports:import_list', 'fa-file-import', gate=_superuser,
            keywords='migrate import migration psa itflow atera superops json', also=('imports:rehearsal_list', 'imports:psa_create', 'imports:json_create')),
        Tab(_('Data Export'), 'core:settings_data_export', 'fa-file-export', gate=_superuser,
            keywords='export download backup csv'),
        Tab(_('Demo Data'), 'core:settings_kb_import', 'fa-database', gate=_superuser,
            keywords='sample knowledge base import'),
        Tab(_('Vault Import'), 'core:vault_import', 'fa-key', gate=_superuser, keywords='passwords csv'),
    )),

    # ---- Account ----------------------------------------------------------
    Section('account_profile', 'account', _('My Profile'), tabs=(
        Tab(_('My Profile'), 'accounts:profile', 'fa-user'),
        # OPTIONAL AI: a technician's own provider keys (psa_ai.profile_views.own_keys).
        Tab(_('My AI keys'), 'psa_ai:own_keys', 'fa-key', gate=_all(_ai_enabled, _staff_user_or_superuser)),
    )),
    # The account menu's "My Work Details": the same pages as My Work's
    # resourcing tabs, whose home is the My Work section.
    Section('account_work', 'account', _('My Work Details'), tabs=(
        Tab(_('My Resources'), 'resourcing:my_resourcing', 'fa-user-graduate', link_only=True),
        Tab(_('My Leave'), 'resourcing:my_leave', 'fa-umbrella-beach', link_only=True),
        Tab(_('My Billable Target'), 'resourcing:my_billable_target', 'fa-bullseye', link_only=True),
    )),
    Section('account_help', 'account', _('Help'), tabs=(
        Tab(_('Documentation & Help'), 'core:help_index', 'fa-book'),
        Tab(_('Clientst0r Docs'), 'core:guides', 'fa-book-open', also=('core:guide',),
            keywords='documentation guides manual search'),
        Tab(_('Training Paths'), 'core:training_index', 'fa-graduation-cap', also=('core:training_path',),
            keywords='training onboarding learning checklist guides'),
        Tab(_('Platform Documentation'), 'core:documentation', 'fa-book-open'),
        Tab(_('About'), 'core:about', 'fa-info-circle'),
        Tab(_('Roadmap'), 'core:roadmap', 'fa-map'),
        Tab(_('Report Bug'), icon='fa-bug', modal='reportBugModal'),
        Tab(_('Help Us Grow'), icon='fa-heart', modal='supportProjectModal'),
    )),
    Section('account_apps', 'account', _('Apps & Downloads'), tabs=(
        # `menu-install-pwa` is the hook base.html's PWA script attaches the
        # install prompt to (it used to be on the account-menu entry).
        Tab(_('Install App / Add to Home Screen'), 'core:install_app', 'fa-download',
            dom_id='menu-install-pwa'),
        Tab(_('Android App (APK)'), 'core:download_mobile_app', 'fab fa-android',
            args=('android',), download=True),
        Tab(_('Browser Extension'), 'core:download_browser_extension', 'fa-puzzle-piece',
            download=True),
    )),
)

SECTIONS_BY_KEY = {s.key: s for s in SECTIONS}

# The settings workspace, in display order.
SETTINGS_CATEGORIES = tuple(s.key for s in SECTIONS if s.menu == 'settings')

# Pages outside any section still light up their top-level menu.
NAMESPACE_MENU = {
    'psa': 'psa', 'psa_ai': 'psa',
    'processes': 'ops', 'inventory': 'ops', 'scheduling': 'ops',
    'vehicles': 'ops', 'statuspage': 'ops', 'netconfig': 'ops',
    'security_alerts': 'modules', 'crm': 'modules', 'reports': 'modules', 'pulse': 'modules', 'health_score': 'modules',
    'assets': 'assets', 'hardware': 'assets', 'backup_monitoring': 'assets', 'mdm': 'assets',
    'docs': 'docs', 'readiness': 'docs', 'locations': 'docs',
    'vault': 'vault',
    'resourcing': 'account',
    'integrations': 'settings',
}
# Monitoring hosts both the uptime tools (Operations) and the physical
# infrastructure pages (Assets → Infrastructure).
_MONITORING_INFRA_PREFIXES = ('rack', 'network_closet', 'subnet', 'ip_address',
                              'vlan', 'patch_panel')


def _build_index():
    """view name → its home section. Link-only tabs point at a page whose
    home is elsewhere and are skipped; configure pages belong to their
    section like tabs do."""
    index = {}
    for section in SECTIONS:
        for tab in section.tabs + section.configure:
            if tab.link_only:
                continue
            if tab.url_name:
                index.setdefault(tab.url_name, section)
            for name in tab.also:
                index.setdefault(name, section)
        for name in section.also:
            index.setdefault(name, section)
    return index


VIEW_INDEX = _build_index()


def section_for(view_name):
    return VIEW_INDEX.get(view_name)


def menu_for(view_name):
    section = section_for(view_name)
    if section is not None:
        return section.menu
    namespace, _sep, url_name = (view_name or '').rpartition(':')
    if namespace == 'monitoring':
        return 'assets' if url_name.startswith(_MONITORING_INFRA_PREFIXES) else 'ops'
    return NAMESPACE_MENU.get(namespace, '')


def _allowed(gate, ctx):
    return gate is None or gate(ctx)


# reverse() of the registry's own links: their names and arguments are
# constants, so the result only changes with the URLconf, the script prefix
# or the language. Bounded by the size of the registry.
_HREFS = {}


def _href(tab):
    key = (tab.url_name, tab.args, tab.query, get_urlconf(), get_script_prefix(), get_language())
    href = _HREFS.get(key)
    if href is None:
        try:
            href = reverse(tab.url_name, args=tab.args)
        except NoReverseMatch:
            href = ''
        if href and tab.query:
            from urllib.parse import urlencode
            href = f'{href}?{urlencode(tab.query)}'
        if len(_HREFS) < 4096:
            _HREFS[key] = href
    return href


# The registry's labels are lazy translations, evaluated again each time a
# template or str() reads them (several times per label per page). Each is
# translated once per language instead; the text is the same.
_LABELS = {}


def _text(label):
    if not isinstance(label, Promise):
        return label
    key = (id(label), get_language())
    hit = _LABELS.get(key)
    if hit is not None and hit[0] is label:
        return hit[1]
    text = str(label)
    if len(_LABELS) < 16384:
        _LABELS[key] = (label, text)  # holding `label` keeps its id unique
    return text


def _request_params(ctx):
    request = ctx.get('request')
    return getattr(request, 'GET', None) or {}


def _is_current(tab, match, params=None):
    view_name = getattr(match, 'view_name', '')
    if view_name in tab.also:
        return True
    if tab.url_name != view_name:
        return False
    if tab.query and any((params or {}).get(k) != str(v) for k, v in tab.query):
        return False
    if tab.args:
        return tuple(str(a) for a in tab.args) == tuple(str(a) for a in match.args) or \
            tuple(str(a) for a in tab.args) == tuple(str(v) for v in match.kwargs.values())
    return True


def _icon(name):
    return name if ' ' in name else f'fas {name}'


def _resolve(tabs, ctx, match):
    out = []
    params = _request_params(ctx)
    # Pages whose current view is a query tab: their plain tab steps back.
    viewed = {t.url_name for t in tabs if t.query and match is not None
              and _allowed(t.gate, ctx) and _is_current(t, match, params)}
    for tab in tabs:
        if not _allowed(tab.gate, ctx):
            continue
        href = '#' if tab.modal else _href(tab)
        if not href:
            continue
        out.append({
            'key': tab.url_name,
            'label': _text(tab.label),
            'href': href,
            'icon': _icon(tab.icon),
            'modal': tab.modal,
            'dom_id': tab.dom_id,
            'download': tab.download,
            'keywords': tab.keywords,
            'link_only': tab.link_only,
            'active': bool(match is not None and not tab.modal and not tab.link_only
                           and _is_current(tab, match, params)
                           and (tab.query or tab.url_name not in viewed)),
        })
    return out


def resolve_tabs(section, ctx, match=None):
    """The visible tabs of `section` for this context, as plain dicts."""
    return _resolve(section.tabs, ctx, match)


def resolve_configure(section, ctx, match=None, probe=None):
    """The section's Configure menu for this context: its configure pages
    that pass their gates (and, with a probe, the server's URL rules)."""
    if not section.configure or not _allowed(section.gate, ctx):
        return []
    items = [t for t in _resolve(section.configure, ctx, match) if not t['modal'] and not t['download']]
    if probe is not None:
        items = [t for t in items if probe.allows(t['href'].split('?', 1)[0])]
    return items


# A tab strip shows this many pills; when more survive the gates, the rest
# go into its "More" menu (one extra pill would cost what the menu does, so
# a strip of STRIP_TABS + 1 is drawn whole). The current page always stays
# among the visible pills. static/js/app_nav.js moves further pills into
# "More" when even these do not fit the row, so the strip never wraps.
STRIP_TABS = 6


def split_tabs(tabs, limit=STRIP_TABS):
    """(visible, more) for a strip of `tabs`."""
    tabs = list(tabs)
    if len(tabs) <= limit + 1:
        return tabs, []
    visible, more = tabs[:limit], tabs[limit:]
    current = next((t for t in more if t.get('active')), None)
    if current is not None:
        bumped = visible[-1]
        visible = visible[:-1] + [current]
        more = [bumped] + [t for t in more if t is not current]
    return visible, more


def _empty_state():
    return {'menu': '', 'section': '', 'section_label': '', 'tabs': [], 'tabs_visible': [],
            'tabs_more': [], 'configure': [], 'configure_active': None}


def nav_state(ctx):
    """What base.html needs for the current page.

    Returns ``{'menu', 'section', 'section_label', 'tabs', 'tabs_visible',
    'tabs_more', 'configure', 'configure_active'}``. ``tabs`` is non-empty
    only when the current page is itself one of the section's tabs or
    configure pages, the section is visible to this user, and more than one
    tab survives the gates — a strip with a single pill is noise.
    ``tabs_visible`` / ``tabs_more`` split it for the strip's "More" menu.
    ``configure`` is the section's Configure menu on those same pages.
    """
    state = _empty_state()
    user = _user(ctx)
    if user is None or not user.is_authenticated:
        return state  # signed-out pages carry no application navigation
    request = ctx.get('request')
    match = getattr(request, 'resolver_match', None) if request is not None else None
    view_name = getattr(match, 'view_name', '') or ''
    state['menu'] = menu_for(view_name)
    section = section_for(view_name)
    if section is None:
        return state
    state['section'] = section.key
    state['section_label'] = section.label
    if not (section.render_tabs and _allowed(section.gate, ctx)):
        return state
    own = [t for t in section.tabs + section.configure if not t.link_only]
    if not any(t.url_name == view_name for t in own):
        return state  # a form or detail page: highlight the menu, no strip
    tabs = resolve_tabs(section, ctx, match)
    if len(tabs) > 1:
        state['tabs'] = tabs
        state['tabs_visible'], state['tabs_more'] = split_tabs(tabs)
    if section.configure:
        state['configure'] = resolve_configure(section, ctx, match, _PermProbe(ctx))
        state['configure_active'] = next((c for c in state['configure'] if c['active']), None)
    return state


# =============================================================================
# Primary navigation: the sidebar.
#
# Ten sections (Dashboard, My Work, Service Desk, Clients, Assets & Network,
# Business, Knowledge & Vault, Security & Monitoring, Reports, and
# Administration pinned at the sidebar's foot). Each group's entries point at
# a SECTION above (its landing page is the first tab this user may open) or
# at a single page. The current entry's tabs are nested under it; a section's
# Configure pages are not sidebar links but stay findable through the
# sidebar filter (primary_nav()['extra']) and destinations_for().
# Administration is one link, to the settings center (core:settings_home),
# whose cards are the settings categories.
#
# Two layers of gating, both evaluated per request:
#   * the entry's own gate plus its section's gate (feature flags, staff,
#     superuser, role permissions, OPTIONAL AI): the page's own conditions;
#   * `_PermProbe`: the URL-prefix rules SectionPermissionMiddleware applies
#     (staff-only /reports/ /crm/ /security/ ..., and the vault_view /
#     docs_view / assets_view role flags for the current customer). A link the
#     server would answer with 403 is not drawn.
# =============================================================================

@dataclass(frozen=True)
class Entry:
    label: str
    section: str = ''      # key into SECTIONS_BY_KEY
    url_name: str = ''     # a single page (when no section)
    icon: str = ''
    args: tuple = ()
    gate: object = None
    keywords: str = ''     # extra words the sidebar filter matches
    shortcut: str = ''     # "g <key>" opens this entry (first visible wins)
    nest: bool = True      # False: the section's tabs are not drawn under it
    # The url takes the selected client's id (Client Workspace); the entry is
    # drawn only while a client is selected.
    current_org: bool = False


@dataclass(frozen=True)
class Group:
    key: str
    label: str
    icon: str
    entries: tuple
    shortcut: str = ''     # "g <key>" opens the group's landing page
    gate: object = None
    # Drawn under the sidebar's divider (Business, Knowledge, Security).
    secondary: bool = False


PRIMARY = (
    # The user's shortcut pins (core/shortcut_strip.py) are appended to this
    # group per request; see _overview_pins().
    Group('dashboard', _('Dashboard'), 'fa-gauge-high', shortcut='h', entries=(
        Entry(_('Overview'), url_name='core:dashboard', icon='fa-tachometer-alt',
              keywords='home dashboard personalized widgets'),
        Entry(_('Favorites'), url_name='core:favorite_list', icon='fa-star', keywords='starred'),
        # executive.views.overview: MSP staff with reports_view_dashboards
        # across customers (the decorator is read by _PermProbe); every card
        # then checks its own permission.
        Entry(_('Business Overview'), url_name='executive:overview', icon='fa-chart-line',
              gate=_msp_staff,
              keywords='executive owner business kpi mrr arr revenue margin profitability churn renewals '
                       'receivables utilization sla backlog'),
    )),
    # The technician's own pages, flat; their tab strip is SECTIONS
    # psa_my_work. My Tasks and My Schedule open the Scheduling and Shifts
    # pages; My Leave / Resources / Billable Target are also in the account
    # menu (My Work Details).
    Group('my_work', _('My Work'), 'fa-clipboard-check', shortcut='w', entries=(
        Entry(_('My Queue'), url_name='psa:my_work', icon='fa-inbox', gate=_psa,
              keywords='my work workspace assigned sla timers approvals'),
        Entry(_('My Tasks'), url_name='scheduling:my_tasks', icon='fa-list-check',
              gate=_flag('scheduling_enabled'), keywords='scheduled tasks'),
        Entry(_('My Timesheet'), url_name='psa:my_timesheet', icon='fa-clock', gate=_psa,
              keywords='time entries hours log time'),
        Entry(_('Timesheet Approvals'), url_name='psa:timesheet_approval_queue', icon='fa-user-clock',
              gate=_all(_psa, _timesheet_approver)),
        Entry(_('My Schedule'), url_name='resourcing:shift_schedule', icon='fa-calendar-week',
              gate=_all(_msp_staff, _psa), keywords='shifts rota on-call week'),
        Entry(_('My Leave'), url_name='resourcing:my_leave', icon='fa-umbrella-beach',
              keywords='holiday vacation time off'),
        Entry(_('My Resources'), url_name='resourcing:my_resourcing', icon='fa-user-graduate',
              keywords='skills certifications working hours'),
        Entry(_('My Billable Target'), url_name='resourcing:my_billable_target', icon='fa-bullseye',
              keywords='utilization target'),
    )),
    # Tickets (152.12: the Service Desk group without Projects and the
    # scheduling pages, which have their own groups below).
    Group('service_desk', _('Tickets'), 'fa-ticket', shortcut='t', entries=(
        Entry(_('Tickets'), section='psa_tickets', icon='fa-ticket',
              keywords='psa helpdesk queue ai inbox service desk'),
        Entry(_('Dispatch Board'), section='psa_dispatch', icon='fa-table-list', nest=False,
              keywords='schedule routing triage heatmap'),
        Entry(_('Service Management'), section='psa_service', icon='fa-th',
              keywords='itil catalog change problem release approvals'),
        Entry(_('Workflows'), section='ops_workflows', icon='fa-diagram-next',
              keywords='runbooks processes support workflows templates suggestions'),
    )),
    Group('clients', _('Customers'), 'fa-building', shortcut='c', entries=(
        Entry(_('All Customers'), section='clients_all', icon='fa-building',
              keywords='customers organizations clients client list'),
        # The selected client's workspace (accounts:organization_detail).
        Entry(_('Customer Workspace'), url_name='accounts:organization_detail', icon='fa-id-card',
              current_org=True, gate=_has_org, keywords='current client customer overview workspace'),
        Entry(_('Onboard Customer'), section='clients_onboarding', icon='fa-user-plus',
              keywords='onboarding new customer wizard lifecycle change renewal offboarding'),
        Entry(_('Customer Operations'), url_name='core:customer_ops_current', icon='fa-binoculars',
              keywords='sla uptime renewals invoices aging'),
    )),
    Group('assets', _('Assets'), 'fa-server', shortcut='d', entries=(
        Entry(_('All Assets'), section='assets_all', icon='fa-box',
              keywords='devices inventory serial relationships'),
        Entry(_('RMM Devices'), url_name='integrations:rmm_devices', icon='fa-desktop',
              gate=_all(_msp_staff, _rmm_present), keywords='agents endpoints online offline'),
        Entry(_('Device Workspace'), url_name='assets:device_workspace_home', icon='fa-laptop-medical',
              gate=_msp_staff, keywords='workspace connect diagnose patches recent devices'),
        Entry(_('Hardware & Ports'), section='assets_hardware', icon='fa-network-wired',
              keywords='devices cables vlans labels catalog'),
        Entry(_('Network Diagrams'), section='assets_diagrams', icon='fa-project-diagram',
              keywords='connectivity topology vlan view'),
        Entry(_('Infrastructure'), section='assets_infra', icon='fa-server',
              keywords='racks closets patch panels ports'),
        Entry(_('Backup Monitoring'), section='assets_backups', icon='fa-database',
              keywords='backups restore proxmox pbs restic borg kopia repositories'),
        Entry(_('Device Management'), section='assets_mdm', icon='fa-mobile-screen',
              keywords='mdm intune jamf kandji android apple business manager compliance encryption'),
        Entry(_('IPAM'), section='assets_ipam', icon='fa-sitemap', keywords='subnets ip addresses vlans'),
        Entry(_('Inventory'), section='ops_inventory', icon='fa-boxes', keywords='stock tools low'),
        Entry(_('Vehicles'), section='ops_vehicles', icon='fa-truck-pickup', keywords='fleet'),
    )),
    Group('projects', _('Projects'), 'fa-diagram-project', shortcut='p', entries=(
        Entry(_('Projects'), section='psa_projects', icon='fa-diagram-project',
              keywords='project milestones tasks gantt'),
    )),
    Group('schedule', _('Schedule'), 'fa-calendar-days', shortcut='e', entries=(
        Entry(_('Scheduling'), section='ops_scheduling', icon='fa-calendar-alt',
              keywords='tasks calendar wallboard appointments schedule'),
        Entry(_('Shifts & Locations'), section='psa_shifts', icon='fa-user-clock',
              keywords='shift schedule templates rota on-call dispatch location sharing consent geo timeclock'),
    )),
    Group('reports', _('Reports'), 'fa-chart-column', shortcut='r', entries=(
        Entry(_('Reports'), section='mod_reports', icon='fa-chart-bar',
              keywords='dashboards wallboards analytics compliance history'),
    )),
    # Under the divider.
    Group('business', _('Business'), 'fa-briefcase', shortcut='b', secondary=True, entries=(
        Entry(_('CRM'), section='mod_crm', icon='fa-chart-pie',
              keywords='sales pipeline leads opportunities campaigns commissions'),
        Entry(_('Contracts'), section='mod_contracts', icon='fa-file-signature',
              keywords='psa contracts agreements documents signing templates clauses'),
        Entry(_('Quotes'), section='psa_quotes', icon='fa-file-invoice-dollar', keywords='proposals'),
        Entry(_('Invoices'), section='psa_invoices', icon='fa-file-invoice'),
        Entry(_('Billing'), section='psa_billing', icon='fa-money-check-dollar',
              keywords='aging billing review'),
        Entry(_('Procurement'), section='psa_procurement', icon='fa-cart-shopping',
              keywords='requisitions purchase orders back-orders'),
        Entry(_('Vendors'), section='psa_vendors', icon='fa-truck', keywords='suppliers'),
        Entry(_('Licensing'), section='mod_licensing', icon='fa-key',
              keywords='software licenses subscriptions seats microsoft 365 pax8 renewals'),
        Entry(_('Pulse Checks'), section='mod_pulse', icon='fa-heart-pulse',
              keywords='feedback survey nps satisfaction client health'),
        Entry(_('Customer Health'), section='mod_health', icon='fa-heart-circle-check',
              keywords='client health customer health score churn risk unknown stale weights'),
    )),
    Group('knowledge', _('Knowledge'), 'fa-book-open', shortcut='k', secondary=True, entries=(
        Entry(_('Documentation'), section='docs_documents', icon='fa-file-alt',
              keywords='docs documents office templates'),
        Entry(_('Knowledge Base'), section='docs_kb', icon='fa-book', keywords='kb articles'),
        Entry(_('Diagrams'), section='docs_diagrams', icon='fa-project-diagram', keywords='floor plans'),
        Entry(_('Review & Publishing'), section='docs_review', icon='fa-check-double',
              keywords='drafts approval review archived kb analytics'),
        Entry(_('Documentation Readiness'), section='docs_readiness', icon='fa-clipboard-check'),
        Entry(_('Password Vault'), section='vault_passwords', icon='fa-key',
              keywords='passwords vault credentials reveal access rules'),
        Entry(_('My Vault'), section='vault_personal', icon='fa-sticky-note',
              keywords='personal passwords'),
        Entry(_('Secure Notes'), section='vault_notes', icon='fa-lock', keywords='inbox share secret links'),
    )),
    Group('security', _('Security'), 'fa-shield-halved', shortcut='a', secondary=True, entries=(
        # Read-only summary of the pages below. Same gates as the Security
        # Alerts / Incidents sections; the view's require_perm
        # ('security_alerts_view') and the staff-only /security/ prefix are
        # read by _PermProbe. Each widget inside follows its own source page.
        Entry(_('Security Overview'), url_name='security_alerts:overview', icon='fa-shield-halved',
              gate=_all(_msp_staff, _psa, _security_alerts),
              keywords='security overview operational summary alerts incidents rmm monitoring mtta mttr'),
        # Shared event layer (Phase 82): every source's alerts in one list;
        # staff-only /security/ prefix and events_view, scoped per customer.
        Entry(_('Events'), url_name='events:list', icon='fa-stream', gate=_all(_msp_staff, _perm('events_view')),
              keywords='events alerts all sources normalized ingestion health backup rmm rem0te website down'),
        # Monitoring Health Standard (Phase 82.9): is each source actually read?
        Entry(_('Monitoring reliability'), url_name='events:source_health', icon='fa-heart-pulse',
              gate=_all(_msp_staff, _perm('events_view')),
              keywords='monitoring health source health collection verified stale unverified failed connector '
                       'permission quiet zero alerts reliability'),
        Entry(_('Security Alerts'), section='mod_security', icon='fa-triangle-exclamation',
              keywords='edr siem vendor connections auto-ticket rules digest'),
        Entry(_('Security Incidents'), section='mod_security_ops', icon='fa-fire',
              keywords='incidents playbooks threats mtta response'),
        Entry(_('Cryptographic Security'), section='mod_crypto_security', icon='fa-lock', nest=False,
              keywords='encryption tls certificates algorithms post-quantum pqc cbom'),
        Entry(_('Threat & Exposure'), section='mod_threat_exposure', icon='fa-shield-virus', nest=False,
              keywords='threat exposure risk score assessment dashboard customers mfa edr backup queries'),
        Entry(_('Threat Intelligence'), section='mod_threat_intel', icon='fa-satellite-dish', nest=False,
              keywords='threat intelligence advisories cve newsfeed explorer watchlists campaigns gaps alerts kev'),
        # RMM alerts; their alert policy is in the section's Configure menu (113.33).
        Entry(_('Alerts'), section='ops_alerts', icon='fa-bell', nest=False,
              keywords='monitoring rmm alerts alert policy rules auto ticket maintenance suppression'),
        Entry(_('Monitoring'), section='ops_monitoring', icon='fa-globe',
              keywords='uptime websites wan expirations status pages config backups'),
    )),
)

# Administration, pinned at the sidebar's foot: one link to the settings
# center (core:settings_home), which lists these ten categories as cards.
# The entries stay the categories, each landing on its first page this user
# may open (settings_workspace(), the workspace header, destinations_for()).
# Customer users never get this group; an organization administrator on the
# customer side reaches the pages their own checks admit (Members, Roles,
# Webhooks, Office policy) from the account menu's "Organization settings".
ADMIN = Group('settings', _('Administration'), 'fa-gear', shortcut='s', gate=_msp_staff, entries=tuple(
    Entry(SECTIONS_BY_KEY[key].label, section=key, icon=SECTIONS_BY_KEY[key].icon, nest=False,
          keywords=' '.join(str(t.label) for t in SECTIONS_BY_KEY[key].tabs))
    for key in SETTINGS_CATEGORIES
))
# Kept for callers that still say SETTINGS.
SETTINGS = ADMIN

ALL_GROUPS = PRIMARY + (ADMIN,)

def _build_group_index():
    index = {}
    for group in ALL_GROUPS:
        for entry in group.entries:
            if entry.section:
                index.setdefault(('section', entry.section), group.key)
            if entry.url_name:
                index.setdefault(('url', entry.url_name), group.key)
    return index


GROUP_INDEX = _build_group_index()

# Pages outside any section or entry still light up a group.
NAMESPACE_GROUP = {
    'psa': 'service_desk', 'psa_ai': 'service_desk', 'ticket_routing': 'service_desk',
    'processes': 'service_desk', 'scheduling': 'schedule', 'field_ops': 'service_desk',
    'support_workflows': 'service_desk',
    'resourcing': 'my_work',
    'inventory': 'assets', 'vehicles': 'assets',
    'assets': 'assets', 'hardware': 'assets', 'network_discovery': 'assets', 'locations': 'assets',
    'backup_monitoring': 'assets', 'mdm': 'assets',
    'statuspage': 'security', 'netconfig': 'security', 'security_alerts': 'security', 'events': 'security',
    'crm': 'business', 'pulse': 'business', 'health_score': 'business', 'contracts': 'business',
    'reports': 'reports', 'executive': 'dashboard', 'advisor': 'reports',
    'docs': 'knowledge', 'readiness': 'knowledge', 'vault': 'knowledge',
    'integrations': 'settings', 'tech_access': 'settings', 'imports': 'settings',
    'audit': 'settings', 'rmm_permissions': 'settings', 'oidc_sso': 'settings', 'connect': 'settings',
}
# PSA pages that are commercial rather than service work.
_PSA_BUSINESS_PREFIXES = ('invoice', 'quote', 'contract', 'aging', 'billing', 'requisition',
                          'po_', 'purchase', 'back_order', 'vendor', 'credit_memo')
# PSA pages that belong to a project (152.12: Projects has its own group).
_PSA_PROJECT_PREFIXES = ('project', 'milestone')
# Integrations pages a technician works in daily, not configuration.
_WORK_PAGES = {
    'integrations:rmm_devices': 'assets', 'integrations:rmm_device_detail': 'assets',
    'integrations:rmm_device_delete': 'assets', 'integrations:rmm_software': 'assets',
    'integrations:rmm_alerts': 'security',
    # Alert policy's own sub-pages sit with it under Security & Monitoring.
    'ticket_routing:alerts': 'security',
    'ticket_routing:alert_rule_new': 'security', 'ticket_routing:alert_rule_edit': 'security',
    'ticket_routing:alert_maintenance': 'security',
    'accounts:ldap_group_mapping_delete': 'settings',
    'reports:security_alert_mtta': 'security',
    'core:settings_home': 'settings',
}
_CORE_SETTINGS_PREFIXES = ('settings_', 'security_', 'system_', 'firewall', 'fail2ban', 'snyk',
                           'webhook', 'maintenance', 'vault_visibility', 'mobile_apps',
                           'tag_', 'consult_requests', 'vault_import', 'package_scanner',
                           'python_scanner')


def group_for(view_name):
    """The primary group a page belongs to ('' when none, e.g. account pages)."""
    view_name = view_name or ''
    if view_name in _WORK_PAGES:
        return _WORK_PAGES[view_name]
    if ('url', view_name) in GROUP_INDEX:
        return GROUP_INDEX[('url', view_name)]
    section = section_for(view_name)
    if section is not None:
        # Account / help sections live in the account menu, not the sidebar.
        return GROUP_INDEX.get(('section', section.key), '')
    namespace, _sep, url_name = view_name.rpartition(':')
    if namespace == 'monitoring':
        return 'assets' if url_name.startswith(_MONITORING_INFRA_PREFIXES) else 'security'
    if namespace == 'core' and url_name.startswith(_CORE_SETTINGS_PREFIXES):
        return 'settings'
    if namespace == 'core' and url_name.startswith('secure_note'):
        return 'knowledge'
    if namespace == 'psa' and url_name.startswith(_PSA_BUSINESS_PREFIXES):
        return 'business'
    if namespace == 'psa' and url_name.startswith(_PSA_PROJECT_PREFIXES):
        return 'projects'
    if namespace == 'psa' and url_name.startswith('kb_'):
        return 'knowledge'
    if namespace == 'accounts' and url_name.startswith('organization'):
        return 'clients'
    if namespace == 'accounts' and url_name.startswith(('member', 'user_', 'role', 'ldap')):
        return 'settings'
    if namespace == 'office' and not url_name.startswith(('edit', 'open', 'new_', 'document')):
        return 'settings'
    return NAMESPACE_GROUP.get(namespace, '')


# The permission decorators a view may carry (accounts.permission_utils,
# reports.access), by the qualified name of the wrapper they install.
_PERM_DECORATORS = {
    # accounts.permission_utils
    'require_perm.<locals>.decorator.<locals>._wrapped': 'perm',
    'require_perm_any_org.<locals>.decorator.<locals>._wrapped': 'any_org',
    # reports.access
    'require_msp_wide_perm.<locals>.decorator.<locals>._wrapped': 'msp_wide',
    # psa.routing.permissions
    'require_routing_perm.<locals>.decorator.<locals>.wrapped': 'routing',
    # hardware.access (a client selected and the flag in it)
    'org_view.<locals>.deco.<locals>.wrapper': 'hardware_org',
    'catalog_view.<locals>.wrapper': 'hardware_catalog',
    # core.decorators
    'require_admin.<locals>.wrapper': 'org_admin',
}
_VIEW_REQUIREMENTS = {}


def _view_requirements(path):
    """The role-permission decorators on the view that serves `path`, as
    ``((kind, perm, legacy), ...)``, read from the decorator chain itself
    (functools.wraps keeps ``__wrapped__``), so a link follows the exact
    check the view applies. Cached per path; the URLconf does not change at
    run time."""
    if path in _VIEW_REQUIREMENTS:
        return _VIEW_REQUIREMENTS[path]
    from django.urls import Resolver404, resolve
    reqs = []
    try:
        f = resolve(path).func
    except Resolver404:
        f = None
    seen = set()
    while f is not None and id(f) not in seen:
        seen.add(id(f))
        # functools.wraps copies __qualname__; the code object keeps its own.
        code = getattr(f, '__code__', None)
        kind = _PERM_DECORATORS.get(getattr(code, 'co_qualname', ''))
        if kind:
            cells = dict(zip(f.__code__.co_freevars, f.__closure__ or ()))
            perm = cells.get('perm_name') or cells.get('perm')
            legacy = cells['legacy'].cell_contents if 'legacy' in cells else None
            reqs.append((kind, perm.cell_contents if perm is not None else None, legacy))
        f = getattr(f, '__wrapped__', None)
    _VIEW_REQUIREMENTS[path] = tuple(reqs)
    return _VIEW_REQUIREMENTS[path]


class _PermProbe:
    """Would the server open `path` for this user? Without raising.

    Two checks, both the server's own: SectionPermissionMiddleware's URL-prefix
    rule, and the role-permission decorators on the view itself
    (``require_perm``, ``require_perm_any_org``, ``require_msp_wide_perm``).
    Checks made inside a view body are mirrored by the tab gates above.

    One probe per render; each answer is looked up once, so a sidebar with
    several /docs/ links costs one orgs_with_perm call.
    """

    def __init__(self, ctx):
        from accounts.middleware import SectionPermissionMiddleware
        self.ctx = ctx
        self.user = _user(ctx)
        self.request = ctx.get('request')
        self.gate = SectionPermissionMiddleware(None)
        self._staff = None
        self._perm = {}
        self._memo = nav_cache.decisions(ctx)

    def _is_staff(self):
        if self._staff is None:
            from psa.visibility import is_msp_staff
            self._staff = bool(is_msp_staff(self.user))
        return self._staff

    def allows(self, path):
        # Kept between requests with the gate decisions (core.nav_cache).
        memo = self._memo
        if memo is not None:
            hit = memo.get(('probe', path))
            if hit is not None:
                return hit
        ok = self._allows(path)
        if memo is not None:
            memo[('probe', path)] = ok
        return ok

    def _allows(self, path):
        # Settings → Modules: a page whose module is turned off 404s.
        if not feature_gates.path_enabled(path, self.ctx):
            return False
        gate = self.gate
        if (path.startswith(gate.STAFF_ONLY_PREFIXES)
                and not path.startswith(gate.STAFF_ONLY_EXEMPT) and not self._is_staff()):
            return False
        for req in _view_requirements(path):
            if not self._view_allows(*req):
                return False
        perm = gate._required_perm(path)
        if perm is None:
            return True
        if perm not in self._perm:
            from types import SimpleNamespace
            from django.core.exceptions import PermissionDenied
            req = self.request
            if req is None or not hasattr(req, 'current_organization'):
                req = SimpleNamespace(current_organization=getattr(req, 'current_organization', None))
            try:
                gate._check(req, self.user, perm)
                self._perm[perm] = True
            except PermissionDenied:
                self._perm[perm] = False
        return self._perm[perm]

    def _view_allows(self, kind, perm, legacy):
        key = (kind, perm, legacy)
        if key not in self._perm:
            u = self.user
            if kind == 'perm':
                from accounts.permission_utils import user_has_perm
                ok = user_has_perm(u, perm)
            elif kind == 'any_org':
                from accounts.permission_utils import user_has_perm_any_org
                ok = user_has_perm_any_org(u, perm)
            elif kind == 'msp_wide':
                from reports.access import has_msp_wide_perm
                ok = has_msp_wide_perm(u, perm, legacy=legacy or 'membership')
            elif kind == 'routing':
                from psa.routing.permissions import has_routing_perm
                ok = has_routing_perm(u, perm)
            elif kind == 'hardware_org':
                # No client selected: the view redirects to pick one.
                from accounts.permission_utils import user_has_org_perm
                org = _current_org(self.ctx)
                ok = org is None or user_has_org_perm(u, org, perm)
            elif kind == 'hardware_catalog':
                from accounts.permission_utils import user_has_perm
                from hardware.access import can_manage_catalog
                ok = user_has_perm(u, 'assets_view') or can_manage_catalog(u)
            elif kind == 'org_admin':
                ok = _check_org_admin(u, self.ctx)
            else:
                ok = True
            self._perm[key] = bool(ok)
        return self._perm[key]


def _section_children(section, ctx, match, probe):
    if not _allowed(section.gate, ctx):
        return []
    return [t for t in resolve_tabs(section, ctx, match)
            if not t['modal'] and not t['download']
            and probe.allows(t['href'].split('?', 1)[0])]


def _resolve_entry(entry, ctx, match, probe, current_section):
    if not _allowed(entry.gate, ctx):
        return None
    view_name = getattr(match, 'view_name', '') or ''
    if entry.section:
        section = SECTIONS_BY_KEY[entry.section]
        tabs = _section_children(section, ctx, match, probe)
        configure = resolve_configure(section, ctx, match, probe)
        if not tabs and not configure:
            return None
        own = [t for t in tabs if not t['link_only']]
        keywords = entry.keywords
        if not entry.nest:
            keywords = ' '.join([str(keywords)] + [str(c['label']) for c in tabs])
        return {
            'key': section.key,
            'label': _text(entry.label),
            'icon': f'fas {entry.icon}',
            'href': (own or tabs or configure)[0]['href'],
            'active': current_section is not None and current_section.key == section.key,
            'keywords': keywords,
            'shortcut': entry.shortcut,
            # Drawn under the entry while it is current. A lone child would
            # only repeat the entry; link-only tabs live elsewhere.
            'children': own if (entry.nest and len(own) > 1) else [],
            # Every tab, for the breadcrumb trail, search and destinations.
            'tabs': tabs,
            # The section's Configure pages (not drawn in the sidebar).
            'configure': configure,
        }
    args = entry.args
    if entry.current_org:
        org = _current_org(ctx)
        if org is None:
            return None
        args = (org.pk,)
    try:
        href = reverse(entry.url_name, args=args)
    except NoReverseMatch:
        return None
    if not probe.allows(href):
        return None
    return {
        'key': entry.url_name,
        'label': _text(entry.label),
        'icon': f'fas {entry.icon}',
        'href': href,
        'active': view_name == entry.url_name and (
            not entry.current_org or tuple(str(a) for a in args) == tuple(
                str(v) for v in (getattr(match, 'args', ()) or tuple(getattr(match, 'kwargs', {}).values())))),
        'keywords': entry.keywords,
        'shortcut': entry.shortcut,
        'children': [],
        'tabs': [],
        'configure': [],
    }


def _overview_pins(ctx, probe, taken, path):
    """The user's shortcut pins as Dashboard entries (MSP staff only, the
    same eligibility and gates as the old strip), skipping any already in
    the group, plus the link that edits them."""
    from core import shortcut_strip
    user = _user(ctx)
    try:
        if not shortcut_strip.strip_eligible(user):
            return [], ''
        flags = {n: bool(ctx.get(n)) for n in _FLAG_FIELDS}
        pins = shortcut_strip.resolve_pins(user, flags)
    except Exception:
        return [], ''
    out = []
    for pin in pins:
        if pin['url'] in taken or not probe.allows(pin['url']):
            continue
        out.append({
            'key': f"pin:{pin['key']}",
            'label': pin['label'],
            'icon': f"fas {pin['icon']}",
            'href': pin['url'],
            'active': pin['url'] == path,
            'keywords': 'pinned shortcut',
            'shortcut': '',
            'children': [],
            'tabs': [],
            'pin': True,
        })
    try:
        edit = reverse('accounts:shortcut_pins_edit')
    except NoReverseMatch:
        edit = ''
    return out, edit


def settings_home_url():
    try:
        return reverse('core:settings_home')
    except NoReverseMatch:  # pragma: no cover - the route exists
        return ''


def settings_workspace(ctx, probe=None, match=None):
    """The settings categories this user may open.

    Returns ``{'categories', 'current'}``: each category is ``{key, label,
    icon, href, active, tabs}`` (only categories with a visible page), and
    ``current`` is the category holding the current page, or None.
    """
    probe = probe or _PermProbe(ctx)
    if match is None:
        request = ctx.get('request')
        match = getattr(request, 'resolver_match', None) if request is not None else None
    current_section = section_for(getattr(match, 'view_name', '') or '')
    cats = []
    for key in SETTINGS_CATEGORIES:
        section = SECTIONS_BY_KEY[key]
        tabs = _section_children(section, ctx, match, probe)
        if not tabs:
            continue
        cats.append({
            'key': key,
            'label': _text(section.label),
            'icon': f'fas {section.icon}',
            'href': tabs[0]['href'],
            'active': current_section is not None and current_section.key == key,
            'tabs': tabs,
        })
    current = next((c for c in cats if c['active']), None)
    return {'categories': cats, 'current': current}


def _account_menu(ctx, workspace, nav_section, view_name=''):
    """The account menu, in order. Entries are links ('href') or buttons that
    open a modal ('modal') or run a page action ('action')."""
    u = _user(ctx)
    items = []

    def section_link(key, icon, title):
        section = SECTIONS_BY_KEY[key]
        tabs = [t for t in resolve_tabs(section, ctx) if not t['modal'] and not t['download']]
        if tabs:
            items.append({'label': section.label, 'icon': f'fas {icon}', 'href': tabs[0]['href'],
                          'title': title,
                          'active': nav_section == key or any(t['key'] == view_name for t in tabs)})

    section_link('account_profile', 'fa-user', _('View and edit your user profile'))
    section_link('account_work', 'fa-user-graduate',
                 _('Skills, certifications, working hours, leave and billable target'))
    section_link('account_help', 'fa-book', _('Documentation, about, roadmap and bug reports'))
    # Apps & Downloads is reached through "Install app" below (its first tab).
    # Customer-side organization administrators have no Administration group;
    # this is their way to the settings center, which lists only the pages
    # their own checks admit.
    if workspace['categories'] and not _msp_staff(ctx):
        items.append({'label': _('Organization settings'), 'icon': 'fas fa-users-cog',
                      'href': settings_home_url() or workspace['categories'][0]['href'],
                      'title': _('Members, roles and organization settings'),
                      'active': workspace['current'] is not None or view_name == 'core:settings_home'})
    items.append({'divider': True})
    # The controls that used to sit in the bar, with the same accessible
    # names (the visible label is the name) and tooltips. Keep the trailing
    # comma: with one entry left, this must still be a tuple of tuples.
    for label, icon, url_name, title in (
            (_('Install app'), 'fas fa-download', 'core:install_app',
             _('Install the app on your phone or desktop')),
    ):
        try:
            items.append({'label': label, 'icon': icon, 'href': reverse(url_name), 'aria': label,
                          'title': title,
                          'active': url_name == 'core:install_app' and nav_section == 'account_apps'})
        except NoReverseMatch:
            pass
    # Rendered by core/_help_us_grow_button.html (opens #supportProjectModal).
    items.append({'label': _('Help Us Grow'), 'help_grow': True})
    items.append({'label': _('Toggle dark / light theme'), 'icon': 'fas fa-circle-half-stroke',
                  'action': 'toggleTheme', 'title': _('Toggle between dark and light theme')})
    return items if u is not None else []


def _empty_primary():
    return {'groups': [], 'settings': None, 'active_group': '', 'breadcrumbs': [],
            'workspace': {'categories': [], 'current': None}, 'account': [],
            'shortcuts': [], 'pin_edit': '', 'extra': [], 'destinations': [], 'links': []}


def primary_nav(ctx):
    """The sidebar, top bar and account menu for this request.

    Returns ``{'groups', 'settings', 'active_group', 'breadcrumbs',
    'workspace', 'account', 'shortcuts', 'pin_edit', 'extra',
    'destinations', 'links'}``. ``links`` are the custom menu links this user
    may see (core.menu_links, Settings → General → Menu Links; 113.37), drawn
    as the sidebar's Links group only when there is at least one. Each group is ``{key, label, icon, shortcut, href,
    active, entries}``; only groups with at least one visible entry are
    returned, and ``settings`` (the Administration group, whose ``href`` is
    the settings center) is None when the user may open none of it.
    ``destinations`` is destinations_for() for this request and ``extra`` the
    part of it the sidebar does not draw as links (Configure pages, settings
    pages, tabs that are not nested): the sidebar filter searches those too.
    """
    state = _empty_primary()
    user = _user(ctx)
    if user is None or not user.is_authenticated:
        return state
    request = ctx.get('request')
    match = getattr(request, 'resolver_match', None) if request is not None else None
    view_name = getattr(match, 'view_name', '') or ''
    path = getattr(request, 'path', '')
    current_section = section_for(view_name)
    active_group = group_for(view_name)
    probe = _PermProbe(ctx)

    def build(group):
        if not _allowed(group.gate, ctx):
            return None
        entries = [e for e in (_resolve_entry(en, ctx, match, probe, current_section)
                               for en in group.entries) if e is not None]
        _settle_active(entries, view_name)
        if group.key == 'dashboard':
            pins, state['pin_edit'] = _overview_pins(ctx, probe, {e['href'] for e in entries}, path)
            entries += pins
        if not entries:
            return None
        if group.key != active_group:
            # A page has one place: an entry lights only inside the current
            # group (My Work → My Tasks, not also Service Desk → Scheduling).
            for e in entries:
                e['active'] = False
                e['children'] = [dict(c, active=False) for c in e.get('children', [])]
        return {
            'key': group.key,
            'label': _text(group.label),
            'icon': f'fas {group.icon}',
            'shortcut': group.shortcut,
            'href': entries[0]['href'],
            'active': group.key == active_group,
            'entries': entries,
            'secondary': group.secondary,
            # One entry (Projects, Reports): the group is a plain link to it,
            # not a button that opens a list of one (152.12).
            'direct': len(entries) == 1 and group.key != 'dashboard',
            'divider': False,
        }

    state['groups'] = [g for g in (build(g) for g in PRIMARY) if g is not None]
    # The divider goes above the first secondary group that follows a
    # primary one (Business, Knowledge, Security).
    for i, g in enumerate(state['groups']):
        if g['secondary']:
            g['divider'] = i > 0
            break
    state['settings'] = build(ADMIN)
    if state['settings'] is not None:
        state['settings']['href'] = settings_home_url() or state['settings']['href']
    state['active_group'] = active_group
    state['workspace'] = settings_workspace(ctx, probe, match)
    state['breadcrumbs'] = _breadcrumbs(state, path, view_name)

    state['account'] = _account_menu(ctx, state['workspace'], current_section.key
                                     if current_section else '', view_name)
    state['shortcuts'] = _shortcuts(state['groups'] + ([state['settings']] if state['settings'] else []))

    try:
        from core.menu_links import visible_links
        state['links'] = visible_links(ctx)
    except Exception:  # pragma: no cover - custom links never take the sidebar down
        import logging
        logging.getLogger(__name__).exception('custom menu links failed')
        state['links'] = []
    state['destinations'] = _destinations(state, ctx)
    drawn = _drawn_hrefs(state)
    state['extra'] = [d for d in state['destinations'] if d['href'] not in drawn]
    return state


def _settle_active(entries, view_name):
    """Which of a group's entries light up for `view_name`."""
    if view_name and any(e['active'] and e['key'] == view_name for e in entries):
        # An entry for this exact page (Client Workspace on the selected
        # client) wins over the section entry that also covers it.
        for e in entries:
            if e['key'] != view_name:
                e['active'] = False
    if view_name in DETAIL_PARENT and not any(e['active'] for e in entries):
        # A record page (a ticket, an asset) lights the list it belongs to.
        parent = next((e for e in entries if e['key'] == DETAIL_PARENT[view_name]), None)
        if parent is not None:
            parent['active'] = True


def _shortcuts(groups):
    """The keyboard shortcuts of the groups and their entries, first one wins."""
    seen, shortcuts = set(), []
    for item in (x for g in groups for x in [g, *g['entries']]):
        key = item.get('shortcut')
        if key and key not in seen:
            seen.add(key)
            shortcuts.append({'key': key, 'label': item['label']})
    return shortcuts


def _drawn_hrefs(state):
    """Every link the sidebar draws (entries, their children, Administration)."""
    drawn = set()
    for g in state['groups']:
        for e in g['entries']:
            drawn.add(e['href'])
            drawn.update(c['href'] for c in e['children'])
    if state['settings']:
        drawn.add(state['settings']['href'])
    drawn.update(link['href'] for link in state.get('links') or ())
    return drawn


# Record pages that are not tabs, and the sidebar entry (its key) whose list
# they belong to: the entry lights up and the trail runs through it, e.g.
# Service Desk › Tickets › PSA-2026-000022 (the page adds the last crumb).
DETAIL_PARENT = {
    'psa:ticket_detail': 'psa_tickets',
    'psa:project_detail': 'psa_projects',
    'assets:asset_detail': 'assets_all',
    'assets:device_workspace': 'assets:device_workspace_home',
    'integrations:rmm_device_detail': 'integrations:rmm_devices',
}
# Pages whose trail is the section alone, because the page itself adds the
# record and its tab: the client workspace reads Clients › <client> › <tab>
# rather than Clients › Client Workspace › <client> › <tab>.
SECTION_ONLY_TRAIL = frozenset({'accounts:organization_detail'})


def _breadcrumbs(state, path, view_name=''):
    """Section › workspace › page for the current page; the last crumb has
    no link when it is this page. Detail pages add their own last crumb
    through base.html's {% block breadcrumb_tail %}."""
    groups = state['groups'] + ([state['settings']] if state['settings'] else [])
    group = next((g for g in groups if g['active']), None)
    if group is None:
        current = state['workspace']['current']
        if current is None:
            return []
        # A customer-side administrator on a settings page: no sidebar group.
        home = settings_home_url() or state['workspace']['categories'][0]['href']
        trail = [{'label': _('Organization settings'), 'href': home},
                 {'label': current['label'], 'href': current['href']}]
        tab = next((t for t in current['tabs'] if t['active']), None)
        if tab is not None and str(tab['label']) != str(current['label']):
            trail.append({'label': tab['label'], 'href': tab['href']})
    else:
        trail = [{'label': group['label'], 'href': group['href']}]
        entry = next((e for e in group['entries'] if e['active']), None)
        if view_name in SECTION_ONLY_TRAIL:
            entry = None
        if entry is not None:
            if str(entry['label']) != str(group['label']):
                trail.append({'label': entry['label'], 'href': entry['href']})
            tab = next((c for c in entry['tabs'] + entry.get('configure', []) if c['active']), None)
            if tab is not None and str(tab['label']) != str(trail[-1]['label']):
                trail.append({'label': tab['label'], 'href': tab['href']})
    if trail[-1]['href'] == path:
        trail[-1] = {'label': trail[-1]['label'], 'href': ''}
    return trail


# =============================================================================
# Every destination this user may open, flat — for the command palette, the
# sidebar filter and the search page. Built from the same resolved (gated and
# probed) navigation as the sidebar, so it can never offer more than the
# sidebar, the Configure menus, the settings center and the account menu do.
# =============================================================================

_ACCOUNT_SECTIONS = ('account_profile', 'account_work', 'account_help', 'account_apps')


def _destinations(state, ctx):
    out, seen, later = [], set(), []

    def add(item, group, section, kind, defer=False):
        href = item.get('href') or ''
        if not href or href == '#' or item.get('modal') or item.get('download'):
            return
        if defer:  # a link-only tab: its own home comes first
            later.append((item, group, section, kind))
            return
        if href in seen:
            return
        seen.add(href)
        out.append({
            'label': str(item['label']),
            'href': href,
            'icon': item.get('icon') or '',
            'group': str(group),
            'section': str(section),
            'keywords': str(item.get('keywords') or ''),
            'kind': kind,
        })

    for g in state['groups']:
        for e in g['entries']:
            if e.get('pin'):
                continue  # a pin repeats a page that has its own home
            add(e, g['label'], e['label'], 'entry')
            for t in e['tabs']:
                add(t, g['label'], e['label'], 'tab', defer=t.get('link_only'))
            for c in e.get('configure', []):
                add(c, g['label'], e['label'], 'configure')
    settings_label = state['settings']['label'] if state['settings'] else _('Organization settings')
    if state['workspace']['categories']:
        home = settings_home_url()
        if home:
            add({'label': _('Settings center'), 'href': home, 'icon': 'fas fa-gear',
                 'keywords': 'administration settings admin'}, settings_label, settings_label, 'settings')
        for cat in state['workspace']['categories']:
            for t in cat['tabs']:
                add(t, settings_label, cat['label'], 'settings')
    # Custom menu links (113.37) on this site; an external address is left to
    # the sidebar, which opens it with rel="noopener noreferrer".
    for link in state.get('links') or ():
        if not link['external']:
            add(link, _('Links'), _('Links'), 'link')
    for key in _ACCOUNT_SECTIONS:
        section = SECTIONS_BY_KEY[key]
        for t in resolve_tabs(section, ctx):
            add(t, _('Account'), section.label, 'account', defer=t.get('link_only'))
    for item, group, section, kind in later:
        add(item, group, section, kind)
    return out


def destinations_for(ctx, pnav=None):
    """Every destination the user may open, as a flat list of
    ``{label, href, icon, group, section, keywords, kind}`` dicts (one per
    URL; ``kind`` is entry / tab / configure / settings / account / link).

    `ctx` is a template context, or request_context(request) from a view.
    The gates are the sidebar's: feature flags, MSP staff, superuser, role
    permissions, OPTIONAL AI and the server's URL rules. Pass the result of
    primary_nav(ctx) as `pnav` when you already have it.
    """
    if pnav is None:
        pnav = primary_nav(ctx)
    return list(pnav.get('destinations') or [])




def request_context(request):
    """The context keys navigation reads, built from a request (for views
    and JSON endpoints that have no template context): the same values
    core.context_processors.organization_context supplies."""
    from core.models import SystemSetting
    try:
        settings_row = SystemSetting.get_settings_for_request()
    except Exception:
        settings_row = None
    ctx = {
        'request': request,
        'user': getattr(request, 'user', None),
        'is_staff_user': getattr(request, 'is_staff_user', False),
        'current_organization': getattr(request, 'current_organization', None),
        'system_settings': settings_row,
    }
    for name in _FLAG_FIELDS:
        ctx[name] = bool(getattr(settings_row, name, name != 'psa_enabled'))
    return ctx


# =============================================================================
# The shell around every page (152.12): who is signed in (the sidebar's foot)
# and the top header's "+ New Ticket" button. Both are read once per request.
# =============================================================================

def _initials(user, name):
    first = (getattr(user, 'first_name', '') or '').strip()
    last = (getattr(user, 'last_name', '') or '').strip()
    if first and last:
        return (first[0] + last[0]).upper()
    words = [w for w in str(name).replace('.', ' ').replace('_', ' ').replace('@', ' ').split() if w]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    return (str(name)[:2] or '?').upper()


def _role_label(user, ctx):
    """A short label for the user's role: Administrator for superusers, the
    global role of MSP staff (or Technician), else the membership role in the
    selected customer (or Customer). Presentation only."""
    if user.is_superuser:
        return _('Administrator')
    from psa.visibility import is_msp_staff
    if is_msp_staff(user):
        profile = getattr(user, 'profile', None)
        role = getattr(profile, 'global_role_template', None) if profile is not None else None
        name = (getattr(role, 'name', '') or '').strip()
        return name or _('Technician')
    org = _current_org(ctx)
    if org is not None:
        from accounts.models import Membership
        m = (Membership.objects.filter(user=user, organization=org, is_active=True)
             .only('role').first())
        if m is not None:
            return m.get_role_display()
    return _('Customer')


def user_identity(ctx):
    """``{name, initials, role, avatar}`` for the signed-in user, or None.
    Memoised on the request."""
    user = _user(ctx)
    if user is None or not user.is_authenticated:
        return None
    request = ctx.get('request')
    memo = getattr(request, '_nav_identity', None) if request is not None else None
    if memo is not None:
        return memo
    name = (user.get_full_name() or '').strip() or user.get_username()
    try:
        role = _role_label(user, ctx)
    except Exception:  # pragma: no cover - a label never takes the page down
        role = ''
    avatar = ''
    profile = getattr(user, 'profile', None)
    try:
        if profile is not None and getattr(profile, 'avatar', None):
            avatar = profile.avatar.url
    except (ValueError, AttributeError):
        avatar = ''
    out = {'name': name, 'initials': _initials(user, name), 'role': str(role), 'avatar': avatar}
    if request is not None:
        request._nav_identity = out
    return out


def new_ticket_href(ctx):
    """The ticket form's URL when this user may create a ticket in the
    selected customer (the dashboard header's check: PSA on, write access and
    tickets_create, and not switched off for the role), else ''."""
    request = ctx.get('request')
    user = _user(ctx)
    if request is None or user is None or not user.is_authenticated:
        return ''
    memo = getattr(request, '_nav_new_ticket', None)
    if memo is not None:
        return memo
    href = ''
    try:
        from core import dashboard_widgets as dw
        if dw.action_enabled(request, 'header:new_ticket') and dw._can_new_ticket(request):
            candidate = reverse('psa:ticket_create')
            if _PermProbe(ctx).allows(candidate):
                href = candidate
    except Exception:
        import logging
        logging.getLogger(__name__).exception('new ticket check failed')
        href = ''
    request._nav_new_ticket = href
    return href
