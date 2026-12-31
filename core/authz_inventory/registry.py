"""
Reviewed semantics of every view decorator, guard helper and DRF class the
authorization inventory recognises (117.5).

The detector (core.authz_inventory.detector) identifies a decorator by the
code object of the wrapper it leaves on the view (``module:co_qualname``), not
by the name it was imported under, so an alias or a ``functools.wraps`` copy of
the view's name cannot pass for a check it is not.

Each entry says what the wrapper enforces:

  auth      the authentication it requires before the view runs (None: none)
  perm_vars closure variables of the wrapper (or its factory) holding the
            permission name(s) it checks
  perm      a fixed description of the permission it checks
  boundary  how it limits the request to an organization / customer
  gate      a non-authorization condition (feature switch, HTTP method, ...)

An endpoint whose wrapper chain contains a wrapper missing from this table is
reported as UNKNOWN until the wrapper is reviewed and added here
(core.tests.security.test_authz_inventory). Adding an entry is a security
review: read the wrapper, then record only what it really enforces.
"""

SESSION = 'session'
SESSION_STAFF = 'session (MSP staff)'
SESSION_SUPERUSER = 'session (superuser)'

DECORATORS = {
    # --- Django ---------------------------------------------------------------------------------------
    'django.contrib.auth.decorators:user_passes_test.<locals>.decorator.<locals>._view_wrapper': {
        'special': 'user_passes_test'},
    'django.views.decorators.http:require_http_methods.<locals>.decorator.<locals>.inner': {
        'special': 'methods'},
    'django.views.decorators.csrf:csrf_exempt.<locals>._view_wrapper': {'gate': 'csrf_exempt'},
    'django.views.decorators.cache:never_cache.<locals>._view_wrapper': {},
    # Marks every response Cache-Control: no-store (117.20); adds no access requirement.
    'vault.disclosure:no_store_view.<locals>._wrapped': {},
    # Runs the view's request as an audited change / writes the export audit entry
    # first (117.50); may answer 503 when the audit log is unavailable, adds no
    # access requirement.
    'audit.guard:audited_change.<locals>.decorator.<locals>.wrapped': {},
    'audit.guard:audited_export.<locals>.decorator.<locals>.wrapped': {},
    # Monitoring JSON endpoints' shared error handling (153.52): turns JSON/value errors into 400s and
    # other errors into a logged JSON 500, re-raises Http404; adds no access requirement. It sits
    # innermost, below login_required and monitoring_perm.
    'monitoring.api_views:_api_errors.<locals>.decorator.<locals>.wrapped': {},
    'django.views.decorators.clickjacking:xframe_options_sameorigin.<locals>._view_wrapper': {},
    'django.utils.decorators:_multi_decorate.<locals>._wrapper': {'special': 'method_decorator'},
    'django.utils.decorators:make_middleware_decorator.<locals>._make_decorator.<locals>._decorator.'
    '<locals>._view_wrapper': {},
    'django.contrib.admin.options:ModelAdmin.get_urls.<locals>.wrap.<locals>.wrapper': {
        'special': 'admin_view'},
    'django.contrib.admin.sites:AdminSite.get_urls.<locals>.wrap.<locals>.wrapper': {
        'special': 'admin_view'},
    'django.contrib.admin.sites:AdminSite.admin_view.<locals>.inner': {
        'auth': 'session (Django admin: staff + admin permission)'},
    'django_ratelimit.decorators:ratelimit.<locals>.decorator.<locals>._wrapped': {'gate': 'rate limit'},
    'django.views.decorators.debug:sensitive_post_parameters.<locals>.decorator.<locals>.'
    'sensitive_post_parameters_wrapper': {},
    'django.views.decorators.debug:sensitive_variables.<locals>.decorator.<locals>.'
    'sensitive_variables_wrapper': {},
    'django.views.decorators.common:no_append_slash.<locals>._view_wrapper': {},
    # Staff accounts get a short page; everyone else falls through to the
    # wrapped two_factor dispatch (login_required).
    'portal.auth_views:_portal_users_only.<locals>.dispatch': {},

    # --- accounts / core ----------------------------------------------------------------------------
    'accounts.permission_utils:require_perm.<locals>.decorator.<locals>._wrapped': {
        'auth': SESSION, 'perm_vars': ('perm_name',), 'boundary': 'permission at the selected customer'},
    'accounts.permission_utils:require_perm_any_org.<locals>.decorator.<locals>._wrapped': {
        'auth': SESSION, 'perm_vars': ('perm_name',), 'boundary': 'permission in any organization'},
    'core.decorators:require_write.<locals>.wrapper': {
        'auth': SESSION, 'perm': 'write role (membership or staff)', 'boundary': 'membership at the customer'},
    # 117.42: superusers; MSP staff by one of the form's own permissions at the
    # selected customer (any customer in Global View; the view re-checks the
    # customer picked) or a writing membership there; customer users by a
    # writing membership.
    'core.decorators:require_form_write.<locals>.decorator.<locals>.wrapper': {
        'auth': SESSION, 'perm_vars': ('perms',), 'boundary': 'permission or write membership at the customer'},
    'core.decorators:require_admin.<locals>.wrapper': {
        'auth': SESSION, 'perm': 'admin role', 'boundary': 'membership at the customer'},
    'core.decorators:require_owner.<locals>.wrapper': {
        'auth': SESSION, 'perm': 'owner role', 'boundary': 'membership at the customer'},
    'core.decorators:require_organization_context.<locals>.wrapper': {
        'boundary': 'selected customer required'},
    'core.feature_gates:require_feature.<locals>.decorator.<locals>.wrapped': {'gate': 'module switch'},
    'core.org_handoff:org_handoff.<locals>.wrapper': {'boundary': 'customer handoff limited to authorized customers'},
    'core.permissions_policy:allow_browser_features.<locals>.decorator.<locals>.wrapper': {},
    'core.ai_gate:require_ai_enabled_json.<locals>._wrapped': {'gate': 'AI switch'},
    'core.public_throttle:throttled.<locals>.deco.<locals>.wrapper': {'gate': 'rate limit'},
    'core.security_views:_superuser_view.<locals>.wrapped': {'auth': SESSION_SUPERUSER, 'perm': 'superuser'},
    'core.security_views:_superuser_api.<locals>.wrapped': {'auth': SESSION_SUPERUSER, 'perm': 'superuser'},
    'core.views.common:_json_superuser_required.<locals>.wrapped': {'auth': SESSION_SUPERUSER, 'perm': 'superuser'},

    # --- PSA / reports / resourcing -----------------------------------------------------------------
    'psa.feature_flags:require_psa_enabled.<locals>.wrapper': {'gate': 'PSA switch'},
    'psa.views.procurement:_msp_staff_only.<locals>._wrapped': {'auth': SESSION_STAFF, 'perm': 'MSP staff'},
    'psa.routing.permissions:require_routing_perm.<locals>.decorator.<locals>.wrapped': {
        'auth': SESSION, 'perm_vars': ('perm',)},
    'psa.dispatch_views:_guard.<locals>.wrapper': {},
    'reports.access:require_msp_wide_perm.<locals>.decorator.<locals>._wrapped': {
        'auth': SESSION, 'perm_vars': ('perm_name',), 'boundary': 'permission across every customer'},
    'resourcing.views:require_msp_perm.<locals>.decorator.<locals>._wrapped': {
        'auth': SESSION, 'perm_vars': ('perm_name',)},

    # --- monitoring / hardware / assets / inventory --------------------------------------------------
    'monitoring.access:monitoring_perm.<locals>.deco.<locals>.wrapped': {
        'auth': SESSION, 'perm_vars': ('flags',),
        'boundary': 'permission at the selected customer or the record owner'},
    'hardware.access:org_view.<locals>.deco.<locals>.wrapper': {
        'auth': SESSION, 'perm_vars': ('perm',), 'boundary': 'permission at the selected customer'},
    'hardware.access:catalog_view.<locals>.wrapper': {'auth': SESSION, 'perm': 'assets_view or catalog manager'},
    'hardware.access:catalog_admin.<locals>.wrapper': {'auth': SESSION, 'perm': 'catalog manager'},
    'assets.views_custom:require_catalog_manager.<locals>.wrapper': {'auth': SESSION, 'perm': 'catalog manager'},
    'assets.views.catalog:_catalog_staff_only.<locals>.wrapped': {'auth': SESSION_STAFF, 'perm': 'MSP staff'},
    # Lets anonymous requests through to the view's own @login_required.
    'inventory.access:msp_staff_only.<locals>.wrapped': {'perm': 'MSP staff (signed-in users)'},
    'vehicles.urls:_msp_staff_only.<locals>._wrapped': {'perm': 'MSP staff (signed-in users)'},

    # --- integrations -------------------------------------------------------------------------------
    'integrations.ownership:integration_access.<locals>.decorator.<locals>.wrapper': {
        'auth': SESSION, 'perm_vars': ('level', 'org_flag'),
        'boundary': 'integration owner customer (integrations.ownership)'},
    'integrations.views.common:rmm_staff_only.<locals>.wrapper': {'auth': SESSION_STAFF, 'perm': 'MSP staff'},
    'integrations.views.common:psa_staff_only.<locals>.wrapper': {
        'auth': SESSION_STAFF, 'perm': 'integrations_view_synced_psa', 'boundary': 'permission at the selected customer'},
    'integrations.m365docs.views:handles_microsoft_errors.<locals>.wrapper': {},
    'integrations.m365docs.views_edit:_permission_message.<locals>.wrapper': {},

    # --- docs / vault ---------------------------------------------------------------------------------
    'docs.views.common:_docs_flag.<locals>.decorator.<locals>.wrapper': {
        'perm_vars': ('action',), 'boundary': 'docs permission at the selected customer'},
    'docs.views.common:require_staff_user.<locals>.wrapper': {'auth': SESSION_STAFF, 'perm': 'MSP staff'},
    'docs.views.common:require_kb_perm.<locals>.deco.<locals>.wrapper': {'auth': SESSION, 'perm_vars': ('perm_name',)},
    'vault.extension_auth:extension_auth_required.<locals>._wrapped': {
        'auth': 'browser extension token', 'boundary': 'token owner + selected customer'},
    'vault.views:_write_or_msp_staff.<locals>.wrapper': {'auth': SESSION, 'perm': 'write role or MSP staff'},
    # 151.16 high-security pages / JSON endpoints: refuse anything but a browser session
    # (no API key, mobile or extension bearer), mark responses no-store, set the tighter
    # page CSP. Every entry decision is vault.policy.decide() inside vault.hostproof.
    'vault.views_hostproof:host_proof_page.<locals>.wrapper': {
        'auth': SESSION, 'gate': 'browser session only (no bearer tokens); no-store; high-security CSP'},
    'vault.views_hostproof:json_endpoint.<locals>.wrapper': {
        'auth': SESSION, 'gate': 'browser session only (no bearer tokens); no-store'},

    # --- portal / pulse / payments / health / status pages / mdm ------------------------------------
    'portal.views:portal_required.<locals>.wrapped': {
        'auth': 'session (customer portal)', 'boundary': 'portal membership (one customer)'},
    'pulse.views:staff_required.<locals>.wrapped': {'auth': SESSION_STAFF, 'perm': 'MSP staff'},
    'pulse.portal_views:pulse_required.<locals>.wrapped': {'gate': 'Pulse switch'},
    'payments.views:staff_required.<locals>.wrapped': {'auth': SESSION_STAFF, 'perm': 'MSP staff'},
    'health_score.views:staff_required.<locals>.wrapped': {'auth': SESSION_STAFF, 'perm': 'MSP staff'},
    # Cryptographic Security (Phase 158): crypto_security.access is the module's only gate.
    'crypto_security.access:require_org_perm.<locals>.decorator.<locals>.wrapped': {
        'auth': SESSION, 'perm_vars': ('perm',), 'gate': 'Cryptographic Security module switch',
        'boundary': 'permission at the customer in the URL (404 otherwise)'},
    'crypto_security.access:require_install_perm.<locals>.decorator.<locals>.wrapped': {
        'auth': SESSION, 'perm_vars': ('perm',), 'gate': 'Cryptographic Security module switch',
        'boundary': 'permission for every customer, or superuser'},
    'crypto_security.access:require_staff_perm.<locals>.decorator.<locals>.wrapped': {
        'auth': SESSION_STAFF, 'perm_vars': ('perm',), 'gate': 'Cryptographic Security module switch',
        'boundary': 'customers where the user holds the permission (request.crypto_org_ids)'},
    # Threat & Exposure Assessment (Phase 118): threat_exposure.access is the module's only gate.
    'threat_exposure.access:require_module.<locals>.wrapped': {'gate': 'Threat & Exposure module switch'},
    'threat_exposure.access:require_org_perm.<locals>.decorator.<locals>.wrapped': {
        'auth': SESSION, 'perm_vars': ('perm',), 'gate': 'Threat & Exposure module switch',
        'boundary': 'permission at the customer in the URL (404 otherwise)'},
    'threat_exposure.access:require_install_perm.<locals>.decorator.<locals>.wrapped': {
        'auth': SESSION, 'perm_vars': ('perm',), 'gate': 'Threat & Exposure module switch',
        'boundary': 'permission for every customer, or superuser'},
    # 119.2 threat intelligence pages: module + "Threat intelligence" (and the area's switch) on, else 404;
    # perm at one customer or more; every row is limited to request.threat_org_ids.
    'threat_exposure.access:require_intel_perm.<locals>.decorator.<locals>.wrapped': {
        'auth': SESSION, 'perm_vars': ('perm',), 'gate': 'Threat & Exposure + Threat intelligence switches',
        'boundary': 'customers where the user holds the permission (request.threat_org_ids)'},
    # 118.19 MSP-wide dashboard: module and dashboard switches, threat_view_global_dashboard at a customer;
    # every row is limited to the customers holding it (the export also to threat_export).
    'threat_exposure.views_dashboard:require_dashboard.<locals>.wrapped': {
        'auth': SESSION, 'perm': 'threat_view_global_dashboard', 'gate': 'Threat & Exposure module switch',
        'boundary': 'customers where the user holds threat_view_global_dashboard'},
    'statuspage.views:require_msp_staff.<locals>.wrapper': {'auth': SESSION_STAFF, 'perm': 'MSP staff'},
    'mdm.views:require.<locals>.deco.<locals>.inner': {'auth': SESSION, 'perm_vars': ('perm',)},
    'service_intelligence.quality_views:_write_on_post.<locals>.wrapper': {'perm': 'write role on POST'},

    # --- contracts / connect ------------------------------------------------------------------------
    'contracts.public_views:public.<locals>.deco.<locals>.wrapper': {'gate': 'rate limit + hardened headers'},
    # Peer API: the view verifies the request signature (connect.auth); the
    # wrapper only rate-limits and bounds the body.
    'connect.views_api:endpoint.<locals>.deco.<locals>.wrapper': {'gate': 'Connect switch + rate limit'},
    'connect.views_ui:page.<locals>.deco.<locals>.wrapper': {
        'auth': SESSION, 'perm': 'view_app_connections / manage_app_connections'},
    'connect.views_qc:qc_page.<locals>.wrapper': {'gate': 'Quick Connect switch'},
}

# Reviewed third-party view classes whose checks live in code the detector
# does not parse (installed packages).
VIEW_CLASSES = {
    'two_factor.views.profile.DisableView': {
        'auth': 'session + verified second factor (otp_required in dispatch)'},
    'graphene_django.views.GraphQLView': {
        'auth': 'session (every root resolver requires login; see the graphql section)'},
}

# Guard helpers called inside a view body, by resolved ``module:qualname``.
# Each one refuses the request unless its condition holds.
GUARD_CALLS: dict[str, str] = {}

# DRF authentication classes -> label.
DRF_AUTHENTICATION = {
    'api.authentication.APIKeyAuthentication': 'API key',
    'rest_framework.authentication.SessionAuthentication': 'session',
    'api_mobile.authentication.MobileTokenAuthentication': 'mobile token',
}

# DRF permission classes -> (requires authentication, label).
DRF_PERMISSIONS = {
    'rest_framework.permissions.IsAuthenticated': (True, 'authenticated'),
    'rest_framework.permissions.AllowAny': (False, 'public'),
    'customer360.api.IsCustomer360Reader': (True, 'MSP staff + key level may read'),
}

# Calls whose string arguments name a permission.
PERM_HELPERS = {
    'user_has_perm', 'user_has_org_perm', 'has_perm_for_org', 'user_has_perm_any_org', 'orgs_with_perm',
    'filter_by_org_perm', 'scoped_queryset', 'scope_q', 'can_access_object', 'staff_holds_at',
    'staff_holds_everywhere', 'client_org_ids_for_perm', 'grants_for', 'has_msp_wide_perm', 'has_msp_perm',
    'require_org_perm', 'reachable_org_ids', 'scope_to_request', 'accessible_org_ids', '_check_kb_perm',
    'has_routing_perm', 'has_any', 'record_denied', '_require_org_perm', 'require_perm', 'require_perm_any_org',
    'can_create_in_org', 'can_edit_in_org', '_org_flag_allowed', 'org_flag_required', 'has_org_perm',
    'key_role_allows', 'monitoring_perm', 'require_msp_wide_perm',
}

# Names (calls or attributes) that limit a request to an organization.
ORG_MARKERS = {
    'get_request_organization': 'selected customer',
    'current_organization': 'selected customer',
    'current_org': 'selected customer',
    'for_organization': 'selected customer (+ subsidiaries)',
    'scoped_queryset': 'grant scope (accounts.scope)',
    'scope_q': 'grant scope (accounts.scope)',
    'can_access_object': 'grant scope (accounts.scope)',
    'get_org_object_or_404': 'selected customer (+ subsidiaries)',
    'get_scoped_object_or_404': 'reachable customers',
    'scope_to_request': 'reachable customers',
    'accessible_org_ids': 'reachable customers',
    'user_has_org_perm': 'permission at the record / customer',
    'has_perm_for_org': 'permission at the record / customer',
    'staff_holds_at': 'permission at the record / customer',
    'ticket_reach': 'ticket visibility (api_mobile.scoping)',
    'orgs_with_perm': 'customers holding the permission',
    'filter_by_org_perm': 'customers holding the permission',
    'client_org_ids_for_perm': 'customers holding the permission',
    'reachable_org_ids': 'customers holding the permission',
    'navigable_org_ids': 'reachable customers',
    'staff_client_org_ids': 'technician client scope',
    'direct_client_org_ids': 'technician client scope',
    'authorized_organizations': 'reachable customers',
    '_user_reach_ids': 'API reach (api.scoping)',
    'resolve_scope_org_ids': 'API reach (api.scoping)',
    'resolve_create_org': 'API reach (api.scoping)',
    'portal_membership': 'portal membership (one customer)',
    'portal_ticket_queryset': 'portal membership (one customer)',
    'visible_tickets': 'ticket visibility (psa.visibility)',
    'tickets_visible_to': 'ticket visibility (psa.visibility)',
    'memberships_covering': 'membership at the customer',
    'get_user_membership': 'membership at the customer',
    'extension_token': 'token owner',
}

# Names that check one record (object-level authorization).
OBJECT_MARKERS = {
    'get_org_object_or_404', 'get_scoped_object_or_404', 'can_access_object', 'user_has_org_perm',
    'has_perm_for_org', 'staff_holds_at', 'scoped_queryset', 'scope_q', 'scope_to_request', 'for_organization',
    'accessible_org_ids', 'orgs_with_perm', 'filter_by_org_perm', 'client_org_ids_for_perm', 'portal_membership',
    'portal_ticket_queryset', 'visible_tickets', 'tickets_visible_to', 'ticket_reach', '_user_reach_ids', 'resolve_scope_org_ids',
    'can_view_ticket', 'can_edit_in_org', 'can_create_in_org',
}

# Attribute reads that make an in-view ``if`` an authentication / role test.
AUTH_ATTRS = {'is_authenticated', 'is_anonymous', 'is_superuser', 'is_staff', 'is_staff_user', 'is_active'}

# Modules that became packages and keep their former namespace on the package (every name re-exported):
# code in their submodules is resolved through the package as well, as when it was one module, so the
# helpers the detector follows do not depend on where an import now sits (psa/views.py -> psa.views, 153.70).
SPLIT_MODULES = {'psa.views'}
