"""Every landing page is reachable from the navigation.

A landing page is a named GET page with no path arguments (see
nav_landing_routes.py for how they are found). Each one must be linked by
core/navigation.py — an entry, a section tab or Configure item, or a tab's /
section's `also`
(a sub-page that lights its parent) — or be listed in ALLOWED_UNLINKED below
with the reason it has no link of its own: usually the page one level up that
links it ("reached from X"), sometimes that it is an alias or a dead page.

When this test fails for a new page, add it to navigation.py (preferred) or
to the allow-list with a reason. The before → after map of the navigation is
docs/navigation-map.md.
"""
from django.test import SimpleTestCase

from core import navigation
from core.tests.nav_landing_routes import landing_routes

# Linked from base.html itself rather than navigation.py.
BASE_HTML = {
    'home': 'the brand link',
    'core:search': 'the top-bar search form',
    'core:settings_home': 'the settings center: the pinned Administration link, the top-bar gear '
                          'and the account menu (navigation.settings_home_url())',
    'psa:doc_view_notices': 'the top-bar notification bell (core.notifications SOURCES: Quotes and invoices '
                            'opened by customers), shown to MSP staff when PSA is on',
}

ALLOWED_UNLINKED = {
    'assets:asset_compare': 'reached from each asset\'s History page (Compare two points in time) (107.3)',
    'crm:assessment_templates': 'reached from each opportunity\'s Assessments card (Templates button) (115.4)',
    'crm:assessment_service_map': 'reached from the Assessment templates page (Service map) (115.4)',
    'psa:billing_usage': 'reached from Billing Review and Billing integrity (Usage counts button) (92.2)',
    'telephony:call_list': 'reached from Phone system settings (Call log) and the call log card (All calls); telephony is off by default (11)',
    'telephony:me_active': 'JSON polled by the screen pop, not a page (11)',
    'psa:quote_templates': 'reached from the Quotes list (Templates button) (103.3)',
    'psa:quote_to_cash': 'reached from the Quotes list (Quote to cash button) (103.7)',
    'reports:psa_customer_sentiment': 'reached from the Service Desk reports catalog (Customer sentiment card) and each ticket\'s Customer sentiment card, both shown only while the OPTIONAL AI customer sentiment switch is on (56.10)',
    'core:dashboard_kpis': 'JSON endpoint polled by the dashboard (the figures row and daily summary refresh), not a page (152.5 / 152.11)',
    'core:dashboard_panel_templates': 'HTML fragment fetched by the dashboard in edit mode (widget templates for the Customise drawer), not a page (152.70)',
    'vault:hostproof_state': 'JSON state endpoint polled by the high-security vault pages, not a page (151.14; 151.16)',
    'vault:hp_keys': 'reached from the Password Vault list (My vault key button) and every high-security entry page (151.16)',
    'vault:hp_rotation_inventory': 'JSON endpoint the My vault key page reads to rotate a personal key, not a page (151.16)',
    'vault:metadata_policy': 'reached from the Vault Security dashboard (Metadata protection button, install-wide view) (151.17)',
    'vault:hp_recovery': 'reached from the Vault Security dashboard (High-security recovery button) and setup-guide step 10 (151.19)',
    'threat_exposure:adapters_registry': 'reached from the Threat & Exposure settings page (Integration adapters button) (118.24)',
    'threat_exposure:intel_affected': 'reached from each customer\'s Threat & Exposure "Threat intelligence" section page (All affected customers button) and the advisory store (118.25)',
    'threat_exposure:intel_advisories': 'reached from each customer\'s Threat & Exposure "Threat intelligence" section page (Advisory store button, shown with threat_manage_integrations for every customer) (118.25)',
    'threat_exposure:catalog_list': 'reached from the Threat Intelligence overview (Sources, integrations and settings: Technology catalog, shown with threat_manage_catalog for every customer) and the advisory store (119.3 / 119.13)',
    'threat_exposure:catalog_manufacturers': 'reached from the technology catalog tabs (catalog/_nav.html) (119.3)',
    'threat_exposure:catalog_review': 'reached from the technology catalog tabs (catalog/_nav.html, Review queue) (119.3)',
    'threat_exposure:ti_sources': 'reached from the Threat Intelligence overview (Sources, integrations and settings: Intelligence sources, and the Failed intelligence feeds card, shown with threat_manage_intel_sources for every customer) and the capability registry (119.4 / 119.13)',
    'threat_exposure:ti_inventory': 'reached from each customer\'s technology inventory page (All customers tab) and its Threat & Exposure "Threat intelligence" section page (Technology inventory button); the Threat Intelligence section (119.13) links it later (119.5)',
    'threat_exposure:ti_connectors_rest': 'reached from the capability registry (REST and webhook connectors button, shown while "Integration adapters" is on); the Threat Intelligence section (119.13) links it later (119.21)',
    'threat_exposure:ti_capabilities': 'reached from the intelligence sources page (Capability registry button) (119.4)',
    'threat_exposure:ti_imports': 'reached from the import builder tabs (connectors/_nav.html); the Threat Intelligence section (119.13) links it later (119.20)',
    'threat_exposure:ti_import_templates': 'reached from the import builder tabs (connectors/_nav.html, Mapping templates) (119.20)',
    'threat_exposure:ti_import_findings': 'reached from the import builder tabs (connectors/_nav.html, Scanner findings) (119.23)',
    'threat_exposure:ti_gaps': 'reached from the all-affected-customers report (Documentation gaps button) and each customer\'s advisories page (119.16)',
    'threat_exposure:ti_verification': 'reached from the all-affected-customers report (Verification queue button) and the workflow tabs (workflows/_nav.html) (119.16)',
    'threat_exposure:ti_alerts': 'reached from the all-affected-customers report (Alerts button), the workflow tabs and the notification bell (119.17)',
    'threat_exposure:ti_alert_rules': 'reached from the intelligence alerts page (Alert rules button) and the workflow tabs (119.17)',
    'threat_exposure:ti_alert_channels': 'reached from the alert rules page (Channels button) (119.17)',
    'threat_exposure:ti_alert_suppressions': 'reached from the alert rules page (Suppressions button) (119.17)',
    'threat_exposure:ti_campaigns': 'reached from the all-affected-customers report (Campaigns button) and the workflow tabs (119.18)',
    'threat_exposure:ti_reports': 'reached from the all-affected-customers report (Intelligence report button) and the workflow tabs (119.28)',
    'threat_exposure:finding_list_all': 'reached from each customer\'s Threat & Exposure findings page (All customers button); the MSP-wide dashboard (118.19) links it later (118.17)',
    'integrations:accounting_removed_history': 'reached from the Accounting Connections page (History of deleted connections link, shown when a removed connection left history) (117.78)',
    'mdm:policy_list': 'reached from the MDM section tabs (mdm/_nav.html "Policy assignments") on every MDM page (63.23)',
    'psa:billing_queue_totals': 'JSON read by Billing Review for the totals of all customers, not a page (153.151)',
    'psa:billing_integrity': 'reached from psa:billing_review (Before posting button) and the invoice integrity card on each draft invoice (102.16)',
    'psa:sla_calendars': 'reached from PSA settings (psa:global_settings, SLA calendars link) and the calendar choice on the contract form (93.1)',
    'psa:sla_recompute': 'preview-then-confirm step; reached from psa:sla_calendars (Recompute button) after a calendar change (93.6)',
    'psa:ticket_queues': 'reached from the ticket list saved-views menu (All queues link, shown on shareable lists) (113.19)',
    'psa:recurring_billing': 'reached from psa:billing_review (Recurring billing link above Ready for billing) and the recurring billing system warnings (102.6)',
    'psa:workflow_charge_approvals': 'reached from psa:workflow_rule_list (Charges awaiting approval button) and the billing queue (91.4)',
    'customer360:vendor_catalog': 'reached from every vendor catalog entry (assets vendor detail, "Customers using this vendor") and each customer\'s Vendors section (116.5)',
    'customer360:profile_templates': 'reached from each customer\'s Profile template page (Manage templates) and the Custom tab of the customer page (116.23)',
    'customer360:security_baseline': 'reached from each customer\'s Security tab (Suggested security checklist, MSP baseline button) (116.42)',
    'customer360:standards_defaults': 'reached from each customer\'s technology standards page (Install defaults button) and the Customer 360 Technology Standards section (116.6)',
    'connect:hub': 'reached from connect:index (Customers across connected applications) when Agit8or Connect is enabled',
    'connect:network': 'reached from connect:index (Network button) when Agit8or Connect is enabled',
    'connect:reauth': 'password confirmation step; reached only by redirect from a protected Connect action',
    'advisor:settings': 'reached from advisor:finding_list (Thresholds button) and per customer from the advisor pages',
    'accounts:password_change': 'reached from accounts:profile',
    'accounts:quick_add_menu': 'legacy quick-add launcher (require_admin); only its own quick forms link back to it. Not linked on purpose',
    'accounts:two_factor_setup': 'reached from accounts:profile',
    'accounts:passkeys': 'reached from accounts:two_factor_setup (Passkeys button, 111.1)',
    'accounts:security_keys_mine': 'reached from accounts:passkeys (Security keys link) and the hardware-key step-up page (151.11)',
    'oidc_sso:account': 'reached from accounts:profile (Single sign-on button)',
    'assets:contact_list': 'reached from assets:contact_detail',
    'assets:equipment_model_list': 'reached from assets:equipment_model_detail',
    'assets:relationship_map': 'reached from the Link records form (Cancel); its page exists since 113.4 and gets a menu entry later',
    'assets:rma_list': 'reached from assets:serial_search',
    'core:free_consult': 'reached from core:about',
    'core:global_dashboard': 'reached through the client switcher (Global View, accounts:switch_to_global_view)',
    'core:help_assets': 'reached from core:help_index',
    'core:help_documentation': 'reached from core:help_index',
    'core:help_features': 'dead page: linked only from shadowed core/templates/core/help/*.html that never render',
    'core:help_getting_started': 'reached from core:help_index',
    'core:help_locations': 'reached from core:help_index',
    'core:help_monitoring': 'reached from core:help_index',
    'core:help_reports': 'reached from core:help_index',
    'core:help_search': 'reached from core:help_index',
    'core:help_security': 'reached from core:help_index',
    'core:help_vault': 'reached from core:help_index',
    'core:help_vehicles': 'reached from core:help_index',
    'core:help_workflows': 'reached from core:help_index',
    'core:report_bug': 'a fetch POST endpoint, opened as the Report Bug modal (Help tabs)',
    'docs:agreement_list': 'reached from docs:agreement_manage',
    'docs:ai_assistant': 'reached from docs:document_list',
    'docs:category_list': 'reached from psa:kb_browse',
    'docs:customer_group_list': 'reached from psa:kb_browse (Customer groups button) and the global KB editor',
    'docs:diagram_template_list': 'reached from docs:diagram_list',
    'docs:document_import': 'reached from docs:document_list',
    'docs:template_list': 'reached from docs:document_list',
    'field_ops:my_location_history': 'reached from field_ops:dispatch_sharing',
    'psa:field_home': 'reached from psa:my_work (Field mode button) and the Site visit card on every ticket (21.13)',
    'psa:field_onsite': 'reached from psa:field_home (Onsite now button)',
    'psa:mileage_report': 'reached from psa:field_home (Mileage report button and My trips card) (21.14)',
    'psa:dispatch_changes': 'JSON polled by the dispatch board (psa:dispatch_board) for changes by other dispatchers',
    'service_intelligence:communication_rule_contacts': 'JSON fetched by the communication rule form (service_intelligence:communication_rule_create / _edit) for one customer\'s contacts (115.1)',
    'hardware:coverage': 'reached from hardware:catalog',
    'hardware:import_jobs': 'reached from hardware:catalog',
    'hardware:model_requests': 'reached from hardware:catalog',
    'hardware:search': 'reached from hardware:cable_list',
    'integrations:m365docs_home': 'reached from integrations:m365_detail',
    'integrations:psa_companies': 'reached from the integration detail page (integrations:integration_list)',
    'integrations:psa_contacts': 'reached from integrations:psa_contact_detail',
    'integrations:psa_tickets': 'reached from the integration detail page (integrations:integration_list)',
    'integrations:rmm_software': 'reached from integrations:rmm_detail',
    'inventory:category_list': 'reached from inventory:inventory_dashboard',
    'inventory:location_list': 'reached from inventory:inventory_dashboard',
    'inventory:transaction_list': 'reached from inventory:inventory_dashboard',
    'locations:location_list': 'reached from the dashboard and location forms (Clients > Infrastructure)',
    'netconfig:lifecycle': 'reached from netconfig:device_list',
    'network_discovery:topology_settings': 'reached from Settings > Integrations (integrations:integration_list, superusers)',
    'processes:execution_list': 'reached from processes:process_list',
    'processes:global_process_list': 'reached from processes:process_list (Global Workflows button, superusers)',
    'psa:request_type_list': 'reached from psa:service_catalog',
    'psa:request_type_report': 'reached from psa:request_type_list',
    'psa:request_type_starters': 'reached from psa:request_type_list',
    'psa:requester_sites': 'reached from assets:contact_detail',
    'readiness:broken_relationships': 'reached from readiness:overview',
    'readiness:repair_queue': 'reached from readiness:overview',
    'readiness:standard_list': 'reached from readiness:overview',
    'reports:wallboard': 'reached from reports:home',
    'resourcing:capacity_report': 'reached from resourcing:tech_roster',
    'resourcing:leave_approvals': 'reached from resourcing:my_leave',
    'resourcing:tech_cost_rate_list': 'reached from resourcing:tech_cost_rate_edit',
    'resourcing:tech_roster': 'reached from resourcing:my_resourcing',
    'scheduling:overdue_tasks': 'reached from scheduling:task_list',
    'scheduling:scheduling_dashboard': 'reached from My Tasks (scheduling:my_tasks)',
    'ticket_routing:on_call': 'reached from ticket_routing:overview',
    'vehicles:vehicles_dashboard': 'reached from vehicles:service_alert_list',
}


def linked_names():
    names = set()
    for g in navigation.ALL_GROUPS:
        for e in g.entries:
            if e.url_name:
                names.add(e.url_name)
    for s in navigation.SECTIONS:
        names.update(s.also)
        for t in list(s.tabs) + list(s.configure):
            if t.url_name:
                names.add(t.url_name)
            names.update(t.also)
    return names


class ReachabilityTests(SimpleTestCase):

    def test_every_landing_page_is_linked_or_allowed(self):
        missing = sorted(landing_routes() - linked_names() - set(BASE_HTML) - set(ALLOWED_UNLINKED))
        self.assertEqual(missing, [], 'landing pages with no navigation link and no allow-list reason')

    def test_allow_list_is_current(self):
        """No stale entries: each is still a landing page and still unlinked."""
        landing = landing_routes()
        linked = linked_names()
        for name, reason in ALLOWED_UNLINKED.items():
            with self.subTest(name=name):
                self.assertTrue(reason.strip())
                self.assertIn(name, landing)
                self.assertNotIn(name, linked)

    def test_the_audit_orphans_are_resolved(self):
        """The 35 pages the 2026-11 audit found with no link path at all."""
        orphans = [
            'accounts:quick_add_menu', 'assets:network_scan_import', 'assets:port_config_list',
            'assets:relationship_map', 'core:consult_requests', 'core:documentation',
            'core:help_features', 'core:secure_note_links_dashboard', 'core:vault_import',
            'field_ops:settings', 'field_ops:timeclock_dashboard', 'integrations:accounting_list',
            'integrations:distributor_list', 'monitoring:patch_panel_list', 'office:managed_diagnostics',
            'office:template_list', 'processes:runbook_dashboard', 'psa:dispatch_heatmap',
            'psa:my_timesheet', 'psa:timesheet_approval_queue', 'psa:workflow_suggestion_list',
            'psa:workflow_template_list', 'reports:analytics_overview', 'reports:security_alert_mtta',
            'reports:software_compliance_report', 'resourcing:holiday_list',
            'security_alerts:incident_list', 'security_alerts:playbook_list',
            'security_alerts:siem_endpoint_list', 'security_alerts:threat_overview',
            'vault:reveal_request_list', 'vehicles:inventory_by_vehicle',
            'vehicles:inventory_global_list', 'vehicles:inventory_list', 'vehicles:shop_inventory_list',
        ]
        self.assertEqual(len(orphans), 35)
        linked = linked_names()
        for name in orphans:
            with self.subTest(name=name):
                self.assertTrue(name in linked or name in ALLOWED_UNLINKED, name)
