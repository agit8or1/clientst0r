"""Permission definitions of the simple roles and the classic system templates.

One place for the permission sets that accounts/models.py used to spell out
in full, flag by flag, once per role (153.40):

  * the simple roles (Membership.role without a role template: Owner, Admin,
    Editor, Read-Only) - LEGACY_ROLE_KEYS and LEGACY_ROLE_GRANTS, built into
    a namespace by legacy_role_flags();
  * the classic system role templates (Owner, Administrator, Editor, Help
    Desk, IT Manager, Documentation Writer, Read-Only) - CLASSIC_TEMPLATE_KEYS
    and their grant sets, built by classic_template();
  * the MSP sample roles (Client, Client Admin, Technician, Tech Manager,
    Office Manager), each an explicit extension of the one before.

Each role is the set of keys it grants; every other key of its key list is
False. Sets are built from each other only where one role really is the
other plus or minus the listed keys, so every role-specific difference is
visible in one line. Nothing here is stored: changing a set changes what a
simple role holds at once, and what a new system template is created with.
accounts/tests_permission_snapshot.py compares the complete result with a
committed snapshot; a change to any set fails it.

Plain data, no Django imports: role keys are the Role values ('owner', ...).
"""

# "Can write": any of these create / upload permissions (Membership.can_write,
# core.decorators.require_write, and the permissions derived from writing).
WRITE_PERMISSION_KEYS = ('vault_create', 'assets_create', 'docs_create', 'files_upload', 'monitoring_create')


# --- simple roles (memberships without a role template) -----------------------

# Every flag a simple role defines, in definition order. Permissions added
# later are derived from these (accounts.models.derive_legacy_flags) or come
# from LEGACY_ROLE_EXTRA_FLAGS.
LEGACY_ROLE_KEYS = (
    'vault_view', 'vault_create', 'vault_edit', 'vault_delete', 'vault_export', 'vault_view_password',
    'vault_manage_access_rules', 'vault_extension_use', 'vault_extension_offline_cache',
    'assets_view', 'assets_create', 'assets_edit', 'assets_delete',
    'docs_view', 'docs_create', 'docs_edit', 'docs_delete', 'docs_publish',
    'files_view', 'files_upload', 'files_delete',
    'monitoring_view', 'monitoring_create', 'monitoring_edit', 'monitoring_delete', 'monitoring_trigger',
    'integrations_view', 'integrations_configure', 'integrations_sync',
    'audit_view', 'audit_export',
    'org_view_members', 'org_invite_members', 'org_manage_members', 'org_manage_settings',
    'api_access', 'api_keys_manage',
    # KB
    'kb_view_articles', 'kb_edit_articles', 'kb_move_articles', 'kb_manage_categories', 'kb_publish_articles',
    # Reports + financials (v3.17.145)
    'reports_view_dashboards', 'reports_view_financial', 'view_profitability', 'reports_view_sla',
    'reports_view_capacity', 'reports_manage_dashboards', 'reports_manage_scheduled',
    'resourcing_view_team', 'resourcing_manage_cost_rates', 'resourcing_approve_leave',
    'resourcing_manage_holidays',
    'billing_view_invoices', 'billing_send_invoices', 'billing_record_payments', 'billing_view_aging',
    # Procurement (Phase 4)
    'procurement_view', 'procurement_create_pr', 'procurement_approve_pr', 'procurement_create_po',
    'procurement_send_po',
    # CRM (Phase 5)
    'crm_view', 'crm_create_lead', 'crm_manage_pipeline', 'crm_manage_campaigns', 'crm_view_forecast',
    # Change management (Phase 6.1)
    'change_view', 'change_create', 'change_approve_cab', 'change_implement',
    # Problem management (Phase 6.2)
    'problem_view', 'problem_create', 'problem_assign', 'problem_resolve',
    # Release + catalog governance (Phase 6.3)
    'release_view', 'release_manage', 'release_freeze', 'catalog_propose_change', 'catalog_approve_change',
    # PSA Tickets (v3.17.477)
    'tickets_view', 'tickets_create', 'tickets_edit', 'tickets_assign', 'tickets_view_all', 'tickets_close',
    'tickets_delete',
)

# Read-Only: the view permission of every module, nothing else (KB articles,
# report dashboards, procurement, CRM, change, problem, release and tickets
# included); no password reveal, no API access.
LEGACY_READONLY_GRANTS = frozenset({
    'vault_view', 'assets_view', 'docs_view', 'files_view', 'monitoring_view', 'integrations_view',
    'org_view_members', 'kb_view_articles', 'reports_view_dashboards', 'procurement_view', 'crm_view',
    'change_view', 'problem_view', 'release_view', 'tickets_view',
})

# Editor (technicians): Read-Only plus create / edit work. No delete, export,
# settings, audit, financial reports, billing, approvals, ticket reassign or
# hard-delete; KB without category management; CRM without campaigns or
# forecast; procurement requisitions only.
LEGACY_EDITOR_GRANTS = LEGACY_READONLY_GRANTS | frozenset({
    'vault_create', 'vault_edit', 'vault_view_password', 'vault_extension_use',
    'assets_create', 'assets_edit', 'docs_create', 'docs_edit', 'files_upload',
    'monitoring_create', 'monitoring_edit', 'monitoring_trigger', 'api_access',
    'kb_edit_articles', 'kb_move_articles', 'kb_publish_articles',
    'procurement_create_pr', 'crm_create_lead', 'crm_manage_pipeline',
    'change_create', 'problem_create', 'catalog_propose_change',
    'tickets_create', 'tickets_edit', 'tickets_close',
})

# Owner: everything.
LEGACY_OWNER_GRANTS = frozenset(LEGACY_ROLE_KEYS)

# Admin: everything except managing members and organization settings, API
# keys and scheduled reports (admins typically delegate that).
LEGACY_ADMIN_GRANTS = LEGACY_OWNER_GRANTS - frozenset({
    'org_manage_members', 'org_manage_settings', 'api_keys_manage', 'reports_manage_scheduled',
})

LEGACY_ROLE_GRANTS = {
    'owner': LEGACY_OWNER_GRANTS,
    'admin': LEGACY_ADMIN_GRANTS,
    'editor': LEGACY_EDITOR_GRANTS,
    'readonly': LEGACY_READONLY_GRANTS,
}


def legacy_role_flags(role):
    """{key: bool} for every LEGACY_ROLE_KEYS key of simple role `role`. An
    unknown role is Read-Only."""
    grants = LEGACY_ROLE_GRANTS.get(role, LEGACY_READONLY_GRANTS)
    return {k: k in grants for k in LEGACY_ROLE_KEYS}


# --- classic system role templates --------------------------------------------

PSA_AI_KEYS = ('psa_ai_view', 'psa_ai_send_low_risk', 'psa_ai_send_high_risk', 'psa_ai_approve_reply',
               'psa_ai_apply_low_risk', 'psa_ai_apply_high_risk', 'psa_ai_approve_action', 'psa_ai_run_script',
               'psa_ai_create_workflow', 'psa_ai_billing', 'psa_ai_admin')
SECURITY_ALERT_KEYS = ('security_alerts_view', 'security_alerts_manage_connections', 'security_alerts_acknowledge',
                       'security_alerts_create_rules')
EVENT_KEYS = ('events_view', 'events_link', 'events_manage_ingestion')
ROUTING_KEYS = ('routing_manage_rules', 'routing_test', 'routing_override')

# The keys the classic templates set (the simple-role keys without the
# browser-extension flags, plus the modules added since). Fields of
# RoleTemplate not listed keep their model default when a classic template is
# created. Order as the templates were first written.
CLASSIC_TEMPLATE_KEYS = (
    LEGACY_ROLE_KEYS[:7]                                           # vault (no extension flags)
    + LEGACY_ROLE_KEYS[9:35]                                       # assets .. org_manage_settings
    + ('manage_customer_onboarding',)
    + LEGACY_ROLE_KEYS[35:37]                                      # api_access, api_keys_manage
    + PSA_AI_KEYS
    + LEGACY_ROLE_KEYS[37:45]                                      # KB, dashboards, financial, view_profitability
    + ('act_on_pricing_recommendations',)
    + LEGACY_ROLE_KEYS[45:80]                                      # sla .. catalog_approve_change
    + ('outsourcing_share_tickets',) + SECURITY_ALERT_KEYS + EVENT_KEYS
    + LEGACY_ROLE_KEYS[80:]                                        # tickets
    + ROUTING_KEYS
)

# Keys only Owner's template sets; the other templates leave them at the model
# default. The narrower templates also leave outsourcing, routing and the
# profitability split alone.
CLASSIC_OWNER_ONLY_KEYS = ('act_on_pricing_recommendations', 'manage_customer_onboarding')
CLASSIC_NARROW_OMITTED_KEYS = CLASSIC_OWNER_ONLY_KEYS + ('outsourcing_share_tickets', 'view_profitability') + ROUTING_KEYS

CLASSIC_OWNER = frozenset(CLASSIC_TEMPLATE_KEYS)
# Administrator: the simple Admin role's limits, and no AI administration.
CLASSIC_ADMINISTRATOR = CLASSIC_OWNER - frozenset({
    'org_manage_members', 'org_manage_settings', 'api_keys_manage', 'reports_manage_scheduled', 'psa_ai_admin',
})
# Editor: the simple Editor role plus viewing security alerts and events,
# linking events, and the AI assistant short of approving actions, billing
# and administration.
CLASSIC_EDITOR = LEGACY_EDITOR_GRANTS | frozenset({
    'psa_ai_view', 'psa_ai_send_low_risk', 'psa_ai_send_high_risk', 'psa_ai_approve_reply',
    'psa_ai_apply_low_risk', 'psa_ai_apply_high_risk', 'psa_ai_run_script', 'psa_ai_create_workflow',
    'security_alerts_view', 'security_alerts_acknowledge', 'events_view', 'events_link',
})
# Read-Only: the simple Read-Only role plus viewing AI suggestions, security
# alerts and events.
CLASSIC_READONLY = LEGACY_READONLY_GRANTS | frozenset({'psa_ai_view', 'security_alerts_view', 'events_view'})
# Help Desk: Read-Only plus filing and working tickets, password reveal,
# document / file creation, requisitions, change / problem / catalog
# proposals, low-risk AI and acknowledging alerts.
CLASSIC_HELP_DESK = CLASSIC_READONLY | frozenset({
    'vault_view_password', 'docs_create', 'files_upload', 'procurement_create_pr', 'change_create',
    'problem_create', 'catalog_propose_change', 'psa_ai_send_low_risk', 'psa_ai_apply_low_risk',
    'security_alerts_acknowledge', 'events_link', 'tickets_create', 'tickets_edit', 'tickets_close',
})
# IT Manager: Administrator without password access beyond listing, document
# delete, integration configuration, audit export, invoicing and payments,
# cost rates, campaigns, outsourcing and AI approval / billing.
CLASSIC_IT_MANAGER = CLASSIC_ADMINISTRATOR - frozenset({
    'vault_create', 'vault_edit', 'vault_delete', 'vault_export', 'vault_view_password',
    'vault_manage_access_rules', 'docs_delete', 'integrations_configure', 'audit_export',
    'billing_send_invoices', 'billing_record_payments', 'resourcing_manage_cost_rates', 'crm_manage_campaigns',
    'outsourcing_share_tickets', 'psa_ai_approve_action', 'psa_ai_billing',
})
# Documentation Writer: Read-Only (without CRM) plus full documentation,
# files and knowledge base.
CLASSIC_DOCUMENTATION_WRITER = (CLASSIC_READONLY - frozenset({'crm_view'})) | frozenset({
    'docs_create', 'docs_edit', 'docs_delete', 'docs_publish', 'files_upload', 'files_delete',
    'kb_edit_articles', 'kb_move_articles', 'kb_manage_categories', 'kb_publish_articles',
})

# (name, description, granted keys, keys left at the model default), in
# creation order.
CLASSIC_TEMPLATES = (
    ('Owner', 'Full access to everything including user management and billing', CLASSIC_OWNER, ()),
    ('Administrator', 'Manage all content and settings, but cannot manage users or billing',
     CLASSIC_ADMINISTRATOR, CLASSIC_OWNER_ONLY_KEYS),
    ('Editor', 'Create and edit content, but cannot delete or manage settings',
     CLASSIC_EDITOR, CLASSIC_NARROW_OMITTED_KEYS),
    ('Help Desk', 'View and create tickets, view passwords, cannot edit or delete',
     CLASSIC_HELP_DESK, CLASSIC_NARROW_OMITTED_KEYS),
    ('IT Manager', 'Manage assets, monitoring, and infrastructure but limited password access',
     CLASSIC_IT_MANAGER, CLASSIC_OWNER_ONLY_KEYS + ('outsourcing_share_tickets',)),
    ('Documentation Writer', 'Full access to documentation, read-only for everything else',
     CLASSIC_DOCUMENTATION_WRITER, CLASSIC_NARROW_OMITTED_KEYS),
    ('Read-Only', 'View-only access to all content, cannot make any changes',
     CLASSIC_READONLY, CLASSIC_NARROW_OMITTED_KEYS),
)


def classic_template(name, description, granted, omitted=()):
    """get_or_create data of a classic system template: every
    CLASSIC_TEMPLATE_KEYS key not in `omitted`, True when in `granted`."""
    data = {'name': name, 'description': description, 'is_system_template': True}
    data.update({k: k in granted for k in CLASSIC_TEMPLATE_KEYS if k not in omitted})
    return data


# --- MSP sample roles (v3.17.164) ----------------------------------------------
# Starting points: every RoleTemplate boolean not granted here is False, so
# permission fields added later are off for them. Editable like any role.

# Client: customer portal user - files tickets, views what is shared.
SAMPLE_CLIENT = frozenset({
    'vault_view', 'vault_view_password', 'assets_view', 'docs_view', 'files_view', 'kb_view_articles',
    'change_view', 'procurement_view', 'release_view', 'tickets_view', 'tickets_create',
})
# Client Admin: Client plus own-organization user and vault management, and
# editing / closing own-organization tickets.
SAMPLE_CLIENT_ADMIN = SAMPLE_CLIENT | frozenset({
    'vault_create', 'vault_edit', 'docs_create', 'docs_edit', 'org_view_members', 'org_invite_members',
    'org_manage_members', 'tickets_edit', 'tickets_close',
})
# Technician: day-to-day support work; file and work tickets, no reassign.
SAMPLE_TECHNICIAN = frozenset({
    'vault_view', 'vault_create', 'vault_edit', 'vault_view_password',
    'assets_view', 'assets_create', 'assets_edit', 'docs_view', 'docs_create', 'docs_edit',
    'files_view', 'files_upload', 'monitoring_view', 'monitoring_create', 'monitoring_edit', 'monitoring_trigger',
    'integrations_view', 'org_view_members', 'kb_view_articles', 'kb_edit_articles', 'kb_move_articles',
    'reports_view_dashboards', 'procurement_view', 'procurement_create_pr', 'change_view', 'change_create',
    'problem_view', 'problem_create', 'psa_ai_request_triage',
    # Phase 6.3: view + propose only
    'release_view', 'catalog_propose_change',
    # Phase 9: view + acknowledge
    'security_alerts_view', 'security_alerts_acknowledge',
    'tickets_view', 'tickets_create', 'tickets_edit', 'tickets_close',
})
# Tech Manager: Technician plus approvals (leave, change, requisitions),
# deletes and publishing, full release / catalog governance, outsourcing,
# full security alerts, ticket assign and view-all.
SAMPLE_TECH_MANAGER = SAMPLE_TECHNICIAN | frozenset({
    'vault_delete', 'docs_delete', 'docs_publish', 'monitoring_delete', 'audit_view', 'org_invite_members',
    'kb_publish_articles', 'kb_manage_categories', 'reports_view_capacity', 'reports_view_sla',
    'resourcing_view_team', 'resourcing_approve_leave', 'procurement_approve_pr', 'change_approve_cab',
    'change_implement', 'problem_assign', 'problem_resolve', 'release_manage', 'release_freeze',
    'catalog_approve_change', 'outsourcing_share_tickets', 'security_alerts_manage_connections',
    'security_alerts_create_rules', 'tickets_assign', 'tickets_view_all',
})
# Office Manager: Tech Manager plus finance and operations - invoices,
# payments, aging, cost rates, CRM pipeline, purchase orders, integrations,
# API access, vault export / access rules and ticket delete.
SAMPLE_OFFICE_MANAGER = SAMPLE_TECH_MANAGER | frozenset({
    'vault_export', 'vault_manage_access_rules', 'integrations_configure', 'integrations_sync', 'audit_export',
    'api_access', 'billing_view_invoices', 'billing_send_invoices', 'billing_record_payments',
    'billing_view_aging', 'reports_view_financial', 'view_profitability', 'reports_manage_dashboards',
    'reports_manage_scheduled', 'resourcing_manage_cost_rates', 'resourcing_manage_holidays',
    'procurement_create_po', 'procurement_send_po', 'crm_view', 'crm_create_lead', 'crm_manage_pipeline',
    'crm_manage_campaigns', 'crm_view_forecast', 'tickets_delete',
})

SAMPLE_ROLES = (
    ('Client', 'Customer portal user — files tickets and views items their org admin has shared.', SAMPLE_CLIENT),
    ('Client Admin', "Customer org admin — manages who at their organization can see shared vault items + invite "
                     "other portal users.", SAMPLE_CLIENT_ADMIN),
    ('Technician', 'Internal tech doing day-to-day support work — tickets, time, asset edits, KB contributions.',
     SAMPLE_TECHNICIAN),
    ('Tech Manager', 'Supervises technicians — approves leave, dispatches work, approves change requests + '
                     'procurement requisitions.', SAMPLE_TECH_MANAGER),
    ('Office Manager', 'Financial + operations — sends invoices, records payments, sees aging, manages cost rates + '
                       'CRM pipeline.', SAMPLE_OFFICE_MANAGER),
)
