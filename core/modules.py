"""Optional modules: one registry of what can be switched on, what each one
needs, and what people see once it is on.

Rendered by core.modules_views.settings_modules (Settings → Modules →
Optional modules) and, as one form of switches, by
core.settings_views.settings_features (Settings → Modules → Feature
Toggles). Nothing here changes a default: the switches are SystemSetting
booleans (and, for routing and the portal, their own settings rows), read as
they are. Every module switch is on for a new install; core/feature_gates.py
enforces them (routes, menus, scheduled jobs).

A module is either
  * *switchable here* — `field` names a SystemSetting boolean. The page can
    turn it on or off. Turning it on while something in `requires` is off is
    refused; turning it off while a module that requires it is on is allowed
    but the page says which modules stop working;
  * *managed elsewhere* — `field` is None and `state` reads the module's own
    settings (routing mode, per-customer portal rows, status pages). The page
    links to where it is managed.

`requires` lists hard dependencies: the dependent module's pages 404 or its
menu is hidden while the dependency is off. `works_better_with` lists soft
ones, shown as a hint only.
"""
from __future__ import annotations

from dataclasses import dataclass

from django.urls import NoReverseMatch, reverse


@dataclass(frozen=True)
class Module:
    key: str
    label: str
    icon: str
    summary: str
    shows: tuple                     # what users see when it is on
    settings_links: tuple = ()       # ((label, url_name), ...)
    field: str = ''                  # SystemSetting boolean, '' = managed elsewhere
    requires: tuple = ()             # module keys
    works_better_with: tuple = ()    # module keys (hint only)
    optional_ai: bool = False
    note: str = ''
    group: str = 'Service desk'
    # url name of the page that switches this module when it is a
    # SystemSetting boolean edited elsewhere (the portal feature switches
    # live on Settings → Customer portal). The page shows its state and
    # links there; it is not switched here.
    managed_at: str = ''
    # Shows "Beta" in the title of every page whose URL namespace is `key`
    # (core/templatetags/page_header.py). Remove it when the beta ends.
    beta: bool = False


MODULES = (
    # ---- Service desk ---------------------------------------------------
    Module(
        'psa', 'Service Desk', 'fa-ticket-alt',
        'Native tickets, queues, SLA, projects, contracts, quotes, invoices and procurement.',
        shows=(
            'Service Desk menu for MSP staff: My Work, Tickets, Dispatch Board, Projects, '
            'Service Management, Billing, Procurement',
            'Modules → Security (security alerts) for MSP staff',
            'SLA, contract renewal and overdue invoice sections on Customer operations',
            'Customers with an active external PSA connection are opted out automatically',
        ),
        settings_links=(('Service Desk settings', 'core:settings_psa'),
                        ('Per-customer Service Desk settings', 'psa:client_settings')),
        field='psa_enabled',
    ),
    Module(
        'ticket_ai', 'Ticket AI', 'fa-wand-magic-sparkles',
        'OPTIONAL AI: suggested replies and suggested actions on Service Desk tickets.',
        shows=(
            'AI suggestions on the ticket page for staff whose role allows it',
            'Tickets → AI Inbox tab',
            'My Profile → My AI keys for MSP staff',
        ),
        settings_links=(('Service Desk settings (AI knobs)', 'core:settings_psa'),
                        ('AI provider and key', 'core:settings_ai'),
                        ('Ticket AI profiles', 'psa_ai:profiles')),
        field='psa_ai_enabled', requires=('psa',), optional_ai=True,
        note='Also needs an AI provider key (Settings → AI). Every suggestion '
             'is reviewed by a person before anything is sent or applied.',
    ),
    Module(
        'routing', 'Ticket routing', 'fa-route',
        'Rule-based choice of queue, team or technician for new and rerouted tickets. Not AI.',
        shows=(
            'Suggest only: a routing suggestion on the ticket for staff to accept or reject',
            'Automatic: new tickets are assigned by the rules',
        ),
        settings_links=(('Routing settings and rules', 'ticket_routing:overview'),),
        requires=('psa',),
        note='Switched by the routing mode (Off / Suggest only / Automatic) on its own page.',
    ),
    Module(
        'portal', 'Customer portal', 'fa-door-open',
        'Signed-in customer users see their shared tickets, file requests and read their status page.',
        shows=(
            '/portal/ for users of customers with the portal turned on',
            'Portal tickets, requests, knowledge base and status page',
        ),
        settings_links=(('Customer portal settings', 'core:settings_portal'),
                        ('Per-customer Service Desk settings', 'psa:client_settings')),
        requires=('psa',),
        note='Turned on per customer (Customer portal settings → Customers, or the '
             'per-customer Service Desk settings). There is no global portal switch.',
    ),
    Module(
        'portal_announcements', 'Portal announcements', 'fa-bullhorn',
        'Announcements on the portal home page.',
        shows=('An announcements panel on the customer portal home',),
        field='psa_portal_announcements_enabled', requires=('psa',), works_better_with=('portal',),
        settings_links=(('Customer portal settings', 'core:settings_portal'),),
        managed_at='core:settings_portal',
    ),
    Module(
        'portal_voting', 'Portal "affected too" votes', 'fa-hand',
        'Portal users can mark a ticket they can see as affecting them too.',
        shows=('An "I\'m affected too" button on portal tickets',),
        field='psa_portal_voting_enabled', requires=('psa',), works_better_with=('portal',),
        settings_links=(('Customer portal settings', 'core:settings_portal'),),
        managed_at='core:settings_portal',
    ),
    Module(
        'portal_escalation', 'Portal escalation', 'fa-arrow-up',
        'Portal users can escalate one of their tickets.',
        shows=('An Escalate button on portal tickets',),
        field='psa_portal_escalation_enabled', requires=('psa',), works_better_with=('portal',),
        settings_links=(('Customer portal settings', 'core:settings_portal'),),
        managed_at='core:settings_portal',
    ),
    Module(
        'portal_approvals', 'Portal customer approvals', 'fa-circle-check',
        'Approvals flagged for the customer are shown to portal users to decide.',
        shows=('Approvals in the customer portal menu',),
        field='psa_portal_customer_approvals_enabled', requires=('psa',), works_better_with=('portal',),
        settings_links=(('Customer portal settings', 'core:settings_portal'),),
        managed_at='core:settings_portal',
    ),
    Module(
        'csat', 'Satisfaction surveys (CSAT)', 'fa-star',
        'Email a 1–5 star survey link when a ticket is resolved or closed.',
        shows=('A survey email to the requester after resolution',),
        field='psa_csat_enabled', requires=('psa',),
        note='Needs outgoing email (Settings → Email / SMTP).',
    ),
    Module(
        'pulse', 'Pulse checks', 'fa-heart-pulse',
        'Service-feedback surveys sent to people at client organizations, by hand or monthly / quarterly.',
        shows=('Clients → Pulse Checks for MSP staff',
               'A Feedback page in the customer portal (requests to answer, opt-out switch)',
               'A pulse check trend card on client records for MSP staff'),
        settings_links=(('Pulse checks', 'pulse:check_list'),),
        field='pulse_enabled', works_better_with=('portal',),
        note='E-mailed links need outgoing email (Settings → Email / SMTP); without it, '
             'portal users can still answer from the portal.',
    ),
    Module(
        'client_health', 'Customer health', 'fa-heart-circle-check',
        'A health score per customer from tickets, SLA, monitoring and billing signals.',
        shows=('Business → Customer Health for MSP staff', 'Daily health score snapshots'),
        settings_links=(('Customer health', 'health_score:list'),),
        field='client_health_enabled', works_better_with=('psa',), group='Business',
    ),
    Module(
        'crypto_security', 'Cryptographic Security', 'fa-lock',
        'Beta: test it with one customer first and check its results before you act on them. '
        'Where cryptography is used at each customer, whether it meets published transition dates, and how ready '
        'it is for post-quantum cryptography. Works from authorized records only; nothing is scanned. Off for a '
        'new install; turning it off stops it and keeps every record.',
        shows=('Security → Cryptographic Security for MSP staff with permission',),
        settings_links=(('Cryptographic Security settings', 'crypto_security:settings'),),
        field='crypto_security_enabled', works_better_with=('threat_exposure',), group='Business', beta=True,
    ),
    Module(
        'threat_exposure', 'Threat & Exposure Assessment', 'fa-shield-virus',
        'Per-customer security and exposure profile with a deterministic, explainable risk score '
        '(higher means more risk). Off for a new install; turning it off hides it and stops its jobs '
        'but keeps every record.',
        shows=('Settings → Modules → Threat & Exposure for administrators',
               'Assessment pages as they are added (Phase 118)'),
        settings_links=(('Threat & Exposure settings', 'threat_exposure:settings'),),
        field='threat_exposure_enabled', works_better_with=('security_alerts', 'client_health'),
        group='Business',
    ),
    Module(
        'security_alerts', 'Security alerts and incidents', 'fa-shield-halved',
        'Alerts from security vendors, incidents, playbooks, SIEM endpoints and weekly digests.',
        shows=('Security → Security Overview, Security Alerts and Security Incidents for MSP staff',
               'Alert polling, incident SLA checks and weekly digest emails'),
        settings_links=(('Security alerts', 'security_alerts:alert_list'),),
        field='security_alerts_enabled', requires=('psa',),
        note='Off: the pages are a 404 and polling stops. Digest unsubscribe links keep working.',
    ),
    Module(
        'projects', 'Projects', 'fa-diagram-project',
        'Projects with tasks, timelines, templates and project billing.',
        shows=('Projects', 'Projects in the mobile app'),
        settings_links=(('Projects', 'psa:project_list'),),
        field='projects_enabled', requires=('psa',),
    ),
    Module(
        'quotes', 'Quotes', 'fa-file-invoice-dollar',
        'Draft, send and track quotes; accepted quotes become orders.',
        shows=('Business → Quotes', 'Quote cards on the dashboard'),
        settings_links=(('Quotes', 'psa:quote_list'),),
        field='quotes_enabled', requires=('psa',),
        note='Off: the staff quote pages are a 404. Signing links already sent to customers keep working.',
    ),
    Module(
        'change_management', 'Change, problem and release management', 'fa-code-branch',
        'Change requests with approvals, problem records and releases.',
        shows=('Service Management → Change Requests, Problems and Releases',),
        settings_links=(('Change requests', 'psa:change_request_list'),),
        field='change_management_enabled', requires=('psa',),
    ),
    Module(
        'procurement', 'Procurement and vendors', 'fa-truck',
        'Requisitions, purchase orders, receiving, back-orders and vendors.',
        shows=('Business → Procurement and Vendors for MSP staff',
               'Recurring purchase requisitions and the distributor health probe'),
        settings_links=(('Purchase orders', 'psa:po_list'),),
        field='procurement_enabled', requires=('psa',),
    ),

    # ---- Business --------------------------------------------------------
    Module(
        'crm', 'CRM', 'fa-chart-pie',
        'Leads, opportunities, campaigns and commissions.',
        shows=('Modules → CRM for MSP staff',),
        field='crm_enabled', works_better_with=('psa',), group='Business',
        note='Converting an opportunity into a quote creates a Service Desk quote; turn on the Service Desk to work with it.',
    ),
    Module(
        'contracts', 'Contract documents', 'fa-file-signature',
        'Draft contracts from templates and clauses, send them for e-signature and track them.',
        shows=('Business → Contracts → Contract Documents, Templates and Clauses for MSP staff',
               'Contract reminders and expirations'),
        settings_links=(('Contract documents', 'contracts:dashboard'),),
        field='contracts_enabled', group='Business',
        note='Off: the staff pages are a 404 and reminders stop. Signing links already sent keep '
             'working. PSA service agreements are part of PSA, not this module.',
    ),
    Module(
        'licensing', 'Software licensing', 'fa-key',
        'Software subscriptions per customer, renewals, utilization and license sync.',
        shows=('Business → Licensing for MSP staff', 'License sync and renewal alerts'),
        settings_links=(('Licensing', 'licensing:overview'),),
        field='licensing_enabled', group='Business',
    ),

    # ---- Operations ------------------------------------------------------
    Module(
        'monitoring', 'Monitoring', 'fa-heart-pulse',
        'Website and SSL monitoring, WAN connections, expirations, status pages and config backups.',
        shows=('Operations → Monitoring', 'Uptime section on Customer operations'),
        settings_links=(('Website monitors', 'monitoring:website_monitor_list'),),
        field='monitoring_enabled', group='Operations',
    ),
    Module(
        'status_pages', 'Status pages', 'fa-signal',
        'Public or portal status pages with services and incidents.',
        shows=('Operations → Monitoring → Status Pages for staff',
               'Service Status in the customer portal',
               'Each page is off until enabled; public pages are reached only by their link'),
        settings_links=(('Status pages', 'statuspage:list'),),
        field='status_pages_enabled', requires=('monitoring',), group='Operations',
        note='Each page also has its own on/off switch. The menu entry sits under Monitoring.',
    ),
    Module(
        'netconfig', 'Configuration backups', 'fa-file-code',
        'Scheduled backups of network device configurations with change history.',
        shows=('Operations → Monitoring → Configuration Backups', 'Configuration backups in the mobile app'),
        settings_links=(('Configuration backups', 'netconfig:device_list'),),
        field='netconfig_enabled', requires=('monitoring',), group='Operations',
        note='The menu entry sits under Monitoring.',
    ),
    Module(
        'backup_monitoring', 'Backup monitoring', 'fa-database',
        'Customer backup jobs from backup vendors, alerts and restore tests.',
        shows=('Assets → Backup Monitoring', 'Backup polling and alerts'),
        settings_links=(('Backup monitoring', 'backup_monitoring:dashboard'),),
        field='backup_monitoring_enabled', group='Operations',
    ),
    Module(
        'mdm', 'Device management (MDM)', 'fa-mobile-screen',
        'Managed-device inventory and compliance from Microsoft Intune, Jamf Pro, Kandji, Apple Business Manager '
        'and Android Enterprise. Read-only: no device commands are sent.',
        shows=('Assets → Device Management', 'MDM sync and compliance alerts',
               'Device-management facts in the Device Workspace'),
        settings_links=(('Device management', 'mdm:dashboard'),),
        field='mdm_enabled', group='Operations',
    ),
    Module(
        'workflows', 'Workflows', 'fa-tasks',
        'Process definitions and tracked runs.',
        shows=('Operations → Workflows',),
        settings_links=(('Workflows', 'processes:process_list'),),
        field='workflows_enabled', group='Operations',
    ),
    Module(
        'inventory', 'Inventory', 'fa-boxes',
        'Spare parts, consumables, tools and stock alerts.',
        shows=('Operations → Inventory',),
        settings_links=(('Inventory', 'inventory:inventory_dashboard'),),
        field='inventory_enabled', group='Operations',
    ),
    Module(
        'scheduling', 'Scheduling', 'fa-calendar-alt',
        'Recurring scheduled tasks with sign-off, calendar and wallboard.',
        shows=('Operations → Scheduling',),
        settings_links=(('Scheduled tasks', 'scheduling:task_list'),),
        field='scheduling_enabled', group='Operations',
    ),
    Module(
        'vehicles', 'Service vehicles', 'fa-truck',
        'Fleet, mileage, maintenance, fuel and damage logs.',
        shows=('Operations → Vehicles',),
        settings_links=(('Vehicles', 'vehicles:vehicle_list'),),
        field='vehicles_enabled', group='Operations',
        note='Expense receipts stay available while this is off.',
    ),
    Module(
        'field_ops', 'Field operations', 'fa-location-crosshairs',
        'Timeclock, technician location sharing and geo-aware dispatch.',
        shows=('Schedule → Shifts & Locations → Location Sharing and Timeclock',
               'Clock in / out and location sharing in the mobile app'),
        settings_links=(('Field Ops settings', 'field_ops:settings'),),
        field='field_ops_enabled', group='Operations',
        note='Off: the pages are a 404 and the mobile app stops sending locations. People can still '
             'view and delete their own location history, and old history is still pruned.',
    ),
    Module(
        'onboarding', 'Customer onboarding', 'fa-user-plus',
        'A guided wizard for onboarding, changing and offboarding customers.',
        shows=('Clients → Onboard Customer',),
        settings_links=(('Onboard customer', 'onboarding:start'),),
        field='onboarding_enabled', group='Operations',
    ),
    Module(
        'webhooks', 'Webhooks', 'fa-bolt',
        'Send event notifications to your endpoints.',
        shows=('Events are delivered to the endpoints configured on the Webhooks page',),
        settings_links=(('Webhooks', 'core:webhook_list'),),
        field='webhooks_enabled', group='Operations',
    ),
    # ---- Documentation and vault -----------------------------------------
    Module(
        'global_kb', 'Global knowledge base', 'fa-globe',
        'A staff-only knowledge base shared across customers.',
        shows=('Knowledge → Knowledge Base for staff',),
        settings_links=(('KB import', 'core:settings_kb_import'),),
        field='global_kb_enabled', group='Documentation and vault',
        note='Off: the knowledge base pages are a 404. Customer documents are not affected.',
    ),
    Module(
        'diagrams', 'Diagrams', 'fa-project-diagram',
        'Drawings and diagram templates in the documentation.',
        shows=('Knowledge → Diagrams',),
        settings_links=(('Diagrams', 'docs:diagram_list'),),
        field='diagrams_enabled', group='Documentation and vault',
        note='Network diagrams drawn from hardware and cables (Assets) are not affected.',
    ),
    Module(
        'readiness', 'Documentation readiness', 'fa-clipboard-check',
        'Checks of what is documented for each customer and what is missing.',
        shows=('Knowledge → Documentation Readiness',),
        settings_links=(('Documentation readiness', 'readiness:overview'),),
        field='readiness_enabled', group='Documentation and vault',
    ),
    Module(
        'locations_map', 'Location maps', 'fa-map-location-dot',
        'Maps and address lookup for client locations.',
        shows=('Maps on location pages and the dashboard',),
        field='locations_map_enabled', group='Documentation and vault',
    ),

    Module(
        'reports', 'Reports & Analytics', 'fa-chart-bar',
        'Dashboards, wallboards, report templates, scheduled reports and the Service Desk and billing reports.',
        shows=('Modules → Reports for MSP staff', 'Wallboard and agreement reconciliation quick actions',
               'Scheduled report emails'),
        settings_links=(('Feature toggles', 'core:settings_features'),),
        field='reports_enabled', group='Operations',
        note='Off: every /reports/ page is a 404 and scheduled reports pause.',
    ),
    Module(
        'secure_notes', 'Secure Notes', 'fa-lock',
        'Encrypted, self-destructing notes sent to users or by link.',
        shows=('Vault → Secure Notes',),
        settings_links=(('Feature toggles', 'core:settings_features'),),
        field='secure_notes_enabled', group='Documentation and vault',
        note='Off: the notes pages are a 404. Links already sent, and ticket secure '
             'messages, still open until they expire.',
    ),

    # ---- Asset health ----------------------------------------------------
    Module(
        'asset_age', 'Asset age warnings', 'fa-hourglass-half',
        'Warn when assets approach or pass the age thresholds in General settings.',
        shows=('Age warnings on asset pages', 'Aged assets in the Customer operations asset section'),
        settings_links=(('General settings (thresholds)', 'core:settings_general'),),
        field='asset_age_warnings_enabled', group='Asset health',
    ),
    Module(
        'warranty_checks', 'Warranty lookups', 'fa-certificate',
        'Look up warranty expiry for PCs and servers from vendor APIs (Dell, HP, Lenovo).',
        shows=('Warranty dates filled in on assets by the scheduler',),
        field='warranty_checks_enabled', group='Asset health',
        note='Needs vendor API credentials.',
    ),
    Module(
        'firmware_checks', 'Firmware checks', 'fa-microchip',
        'Check network devices for newer firmware.',
        shows=('Firmware update badges on assets',),
        field='firmware_checks_enabled', group='Asset health',
    ),

    # ---- Always available ------------------------------------------------
    Module(
        'imports', 'Data imports', 'fa-file-import',
        'Bring in data from other documentation tools and spreadsheets.',
        shows=('Settings → System → Data Import for superusers',),
        settings_links=(('Data import', 'imports:import_list'),),
        group='Always available',
        note='No switch: always available to superusers.',
    ),
    Module(
        'mobile', 'Mobile app', 'fa-mobile-alt',
        'The Android app and its API.',
        shows=('Apps & Downloads in the account menu', 'Mobile app builds under Settings → Mobile'),
        settings_links=(('Mobile apps', 'core:mobile_apps_admin'),),
        group='Always available',
        note='No switch of its own: the mobile API is available to signed-in users, and its tickets, '
             'dispatch, knowledge base, projects, inventory and other screens follow their modules\' switches.',
    ),
)

MODULES_BY_KEY = {m.key: m for m in MODULES}
GROUP_ORDER = ('Service desk', 'Business', 'Operations', 'Documentation and vault', 'Asset health',
               'Always available')

def _custom_state(key, settings):
    """(on, detail) for modules managed outside SystemSetting."""
    if key == 'routing':
        try:
            from psa.routing.models import RoutingSettings
            mode = RoutingSettings.load()
            return mode.mode != 'off', f'Mode: {mode.get_mode_display()}'
        except Exception:
            return False, 'Mode: Off'
    if key == 'portal':
        try:
            from psa.models import ClientPSASettings
            n = ClientPSASettings.objects.filter(portal_enabled=True).count()
        except Exception:
            n = 0
        return n > 0, f'On for {n} customer(s)'
    if key in ('imports', 'mobile'):
        return True, 'Always on'
    return False, ''


def is_beta(namespace) -> bool:
    """Whether the pages under this URL namespace belong to a module in beta."""
    return any(m.beta and m.key == namespace for m in MODULES)


def is_on(module, settings):
    """The module's own switch, ignoring its dependencies."""
    if module.field:
        return bool(getattr(settings, module.field, False))
    return _custom_state(module.key, settings)[0]


def missing_requirements(module, settings):
    """Modules in `requires` that are off."""
    return [MODULES_BY_KEY[k] for k in module.requires if not is_on(MODULES_BY_KEY[k], settings)]


def dependents_on(module, settings):
    """Modules that require `module` and are switched on themselves."""
    return [m for m in MODULES if module.key in m.requires and is_on(m, settings)]


def field_default(module):
    from core.models import SystemSetting
    if not module.field:
        return None
    return SystemSetting._meta.get_field(module.field).default


def _href(url_name):
    try:
        return reverse(url_name)
    except NoReverseMatch:
        return ''


def describe(settings):
    """Rows for the page, grouped: [(group, [row, ...]), ...]."""
    rows = {}
    for m in MODULES:
        own_on = is_on(m, settings)
        missing = missing_requirements(m, settings)
        detail = '' if m.field else _custom_state(m.key, settings)[1]
        rows.setdefault(m.group, []).append({
            'module': m,
            'on': own_on,
            'active': own_on and not missing,
            'missing': missing,
            'requires': [MODULES_BY_KEY[k] for k in m.requires],
            'works_better_with': [MODULES_BY_KEY[k] for k in m.works_better_with],
            'dependents_on': dependents_on(m, settings) if own_on else [],
            'detail': detail,
            'switchable': bool(m.field) and not m.managed_at,
            'managed_at': _href(m.managed_at) if m.managed_at else '',
            'default': field_default(m),
            'links': [(label, _href(name)) for label, name in m.settings_links if _href(name)],
        })
    return [(g, rows[g]) for g in GROUP_ORDER if g in rows]


class DependencyError(Exception):
    pass


def set_enabled(module, settings, enabled, user=None):
    """Switch a SystemSetting-backed module.

    Refuses (DependencyError) to turn a module on while something in
    `requires` is off. Returns ``(stopped, soft_missing)``: the modules that
    stop working because this one was turned off (they keep their own
    setting), and the `works_better_with` modules that are off when this one
    is turned on."""
    if not module.field or module.managed_at:
        raise ValueError(f'{module.key} is managed on its own settings page')
    soft_missing = []
    if enabled:
        missing = missing_requirements(module, settings)
        if missing:
            raise DependencyError(
                f'{module.label} needs {", ".join(m.label for m in missing)} turned on first.')
        soft_missing = [MODULES_BY_KEY[k] for k in module.works_better_with
                        if not is_on(MODULES_BY_KEY[k], settings)]
    stopped = [] if enabled else dependents_on(module, settings)
    setattr(settings, module.field, bool(enabled))
    if user is not None:
        settings.updated_by = user
    settings.save(update_fields=[module.field, 'updated_by', 'updated_at'])
    return stopped, soft_missing
