"""
Integrated documentation and help system
"""
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
import markdown
import os
import re


# ── Searchable index ─────────────────────────────────────────────────────────
# Each entry: section title, url name, anchor id, heading, plain-text keywords
HELP_INDEX = [
    # Getting Started
    {'section': 'Getting Started', 'url_name': 'core:help_getting_started',
     'anchor': 'quick-start', 'heading': 'Quick Start',
     'text': 'setup organization users login first steps onboarding'},
    {'section': 'Getting Started', 'url_name': 'core:help_getting_started',
     'anchor': 'organizations', 'heading': 'Organizations',
     'text': 'organizations clients multi-tenant isolation scoping'},
    {'section': 'Getting Started', 'url_name': 'core:help_getting_started',
     'anchor': 'users-roles', 'heading': 'Users & Roles',
     'text': 'users roles permissions rbac owner admin editor read-only invite'},
    {'section': 'Getting Started', 'url_name': 'core:help_getting_started',
     'anchor': 'api-keys', 'heading': 'API Keys',
     'text': 'api keys authentication tokens bearer authorization profile'},

    # Assets
    {'section': 'Asset Management', 'url_name': 'core:help_assets',
     'anchor': 'asset-tracking', 'heading': 'Asset Tracking',
     'text': 'asset tracking make model serial number purchase date warranty lifecycle custom fields custom asset types equipment catalog vendor manufacturer photos'},
    {'section': 'Asset Management', 'url_name': 'core:help_assets',
     'anchor': 'network-management', 'heading': 'Network Management',
     'text': 'network ip address subnet vlan mac address topology diagram port assignment switch patch panel'},
    {'section': 'Asset Management', 'url_name': 'core:help_assets',
     'anchor': 'rack-management', 'heading': 'Rack Management',
     'text': 'rack data center location u-space drag drop power consumption temperature humidity'},
    {'section': 'Asset Management', 'url_name': 'core:help_assets',
     'anchor': 'port-configuration', 'heading': 'Port Configuration',
     'text': 'port configuration switch patch panel access trunk hybrid vlan native tagged speed status'},
    {'section': 'Asset Management', 'url_name': 'core:help_assets',
     'anchor': 'asset-categories', 'heading': 'Asset Categories',
     'text': 'server virtual machine network switch router firewall storage NAS SAN workstation laptop mobile printer UPS PDU'},
    {'section': 'Asset Management', 'url_name': 'core:help_assets',
     'anchor': 'reporting', 'heading': 'Reporting & Analytics',
     'text': 'report analytics export csv pdf depreciation warranty alert needs reorder'},

    # Vehicles
    {'section': 'Service Vehicles', 'url_name': 'core:help_vehicles',
     'anchor': 'vehicle-tracking', 'heading': 'Vehicle Tracking',
     'text': 'vehicle fleet tracking make model year VIN license plate mileage odometer status condition GPS'},
    {'section': 'Service Vehicles', 'url_name': 'core:help_vehicles',
     'anchor': 'insurance', 'heading': 'Insurance & Registration',
     'text': 'insurance registration policy provider expiration premium renewal alert 30 days'},
    {'section': 'Service Vehicles', 'url_name': 'core:help_vehicles',
     'anchor': 'maintenance', 'heading': 'Maintenance Management',
     'text': 'maintenance service history oil change tire rotation inspection scheduled cost labor parts next due overdue'},
    {'section': 'Service Vehicles', 'url_name': 'core:help_vehicles',
     'anchor': 'fuel', 'heading': 'Fuel Tracking',
     'text': 'fuel log fill-up gallons cost MPG miles per gallon efficiency trend analysis'},
    {'section': 'Service Vehicles', 'url_name': 'core:help_vehicles',
     'anchor': 'damage', 'heading': 'Damage Reporting',
     'text': 'damage incident report photo severity minor moderate major repair tracking insurance claim'},
    {'section': 'Service Vehicles', 'url_name': 'core:help_vehicles',
     'anchor': 'vehicle-inventory', 'heading': 'Vehicle Inventory',
     'text': 'vehicle inventory equipment cables tools hardware quantity low stock value storage location'},

    # Vault
    {'section': 'Password Vault', 'url_name': 'core:help_vault',
     'anchor': 'security-features', 'heading': 'Security Features',
     'text': 'AES-256-GCM encryption at rest master key HKDF server-side decryption access control reveal approval break-glass audit log key rotation'},
    {'section': 'Password Vault', 'url_name': 'core:help_vault',
     'anchor': 'breach-detection', 'heading': 'Breach Detection',
     'text': 'breach detection HIBP have i been pwned compromised password breached badge scan strength'},
    {'section': 'Password Vault', 'url_name': 'core:help_vault',
     'anchor': 'password-management', 'heading': 'Password Management',
     'text': 'password store organize search copy clipboard show hide notes URL tags labels'},
    {'section': 'Password Vault', 'url_name': 'core:help_vault',
     'anchor': 'password-generator', 'heading': 'Password Generator',
     'text': 'password generator random strong cryptographic length character passphrase pronounceable'},
    {'section': 'Password Vault', 'url_name': 'core:help_vault',
     'anchor': 'totp', 'heading': 'TOTP / Two-Factor Auth',
     'text': 'TOTP two factor 2FA authenticator QR code one-time password OTP'},
    {'section': 'Password Vault', 'url_name': 'core:help_vault',
     'anchor': 'sharing', 'heading': 'Sharing & Collaboration',
     'text': 'share credential organization access control read-only temporary history'},
    {'section': 'Password Vault', 'url_name': 'core:help_vault',
     'anchor': 'import-export', 'heading': 'Import & Export',
     'text': 'import export CSV LastPass 1Password backup migrate'},
    {'section': 'Password Vault', 'url_name': 'core:help_vault',
     'anchor': 'vault-security', 'heading': 'Vault Security (administrators)',
     'text': 'vault security dashboard setup guide root key recovery kit classification detection incident '
             'lockdown hardware security key audit chain rotation'},

    # Monitoring
    {'section': 'Website & WAN Monitoring', 'url_name': 'core:help_monitoring',
     'anchor': 'overview', 'heading': 'Overview',
     'text': 'website monitor WAN connection outbound check from the server no agent'},
    {'section': 'Website & WAN Monitoring', 'url_name': 'core:help_monitoring',
     'anchor': 'website-monitors', 'heading': 'Website Monitors',
     'text': 'HTTP HTTPS URL check interval status code redirect response time history uptime 30 90 365'},
    {'section': 'Website & WAN Monitoring', 'url_name': 'core:help_monitoring',
     'anchor': 'alerting', 'heading': 'Alerting',
     'text': 'alert down recovery email webhook monitor.down monitor.up check_failed threshold'},
    {'section': 'Website & WAN Monitoring', 'url_name': 'core:help_monitoring',
     'anchor': 'ssl-monitoring', 'heading': 'Certificate and Domain Expiry',
     'text': 'SSL certificate expiry warning days issuer domain expiration WHOIS daily email'},
    {'section': 'Website & WAN Monitoring', 'url_name': 'core:help_monitoring',
     'anchor': 'wan-checks', 'heading': 'WAN Connection Checks',
     'text': 'WAN ping monitor target interval scheduled down recovery alert wan.down wan.up maintenance'},
    {'section': 'Website & WAN Monitoring', 'url_name': 'core:help_monitoring',
     'anchor': 'status-pages', 'heading': 'Status Pages and Incidents',
     'text': 'status page incident maintenance window uptime published'},

    # Security
    {'section': 'Security', 'url_name': 'core:help_security',
     'anchor': 'vulnerability-scanning', 'heading': 'Vulnerability Scanning',
     'text': 'vulnerability scan CVE python package OS severity critical high medium low scheduled fix'},
    {'section': 'Security', 'url_name': 'core:help_security',
     'anchor': 'authentication', 'heading': 'Authentication & Access Control',
     'text': '2FA two-factor TOTP Azure AD SSO password policy session timeout IP whitelist lockout'},
    {'section': 'Security', 'url_name': 'core:help_security',
     'anchor': 'rbac', 'heading': 'Role-Based Access Control',
     'text': 'RBAC role permissions owner admin editor read-only custom organization scoping'},
    {'section': 'Security', 'url_name': 'core:help_security',
     'anchor': 'audit-logging', 'heading': 'Audit Logging',
     'text': 'audit log action timestamp user change before after search filter export retention immutable'},
    {'section': 'Security', 'url_name': 'core:help_security',
     'anchor': 'data-protection', 'heading': 'Data Protection',
     'text': 'encryption rest transit TLS backup GDPR data privacy secure file'},

    # API
    {'section': 'API', 'url_name': 'core:help_api',
     'anchor': 'api-overview', 'heading': 'API Overview',
     'text': 'REST API JSON GraphQL webhook rate limit pagination base URL'},
    {'section': 'API', 'url_name': 'core:help_api',
     'anchor': 'authentication', 'heading': 'API Keys',
     'text': 'API key bearer token Authorization header permission level read-only editor scope organization'},
    {'section': 'API', 'url_name': 'core:help_api',
     'anchor': 'rest-api', 'heading': 'REST API',
     'text': 'REST endpoint assets contacts documents passwords tags organizations reveal OTP publish GET POST PUT PATCH DELETE'},
    {'section': 'API', 'url_name': 'core:help_api',
     'anchor': 'graphql', 'heading': 'GraphQL',
     'text': 'GraphQL query mutation websiteMonitors session CSRF'},
    {'section': 'API', 'url_name': 'core:help_api',
     'anchor': 'webhooks', 'heading': 'Webhooks',
     'text': 'webhook event payload signature HMAC asset document password location monitor WAN down up'},
    {'section': 'API', 'url_name': 'core:help_api',
     'anchor': 'filtering', 'heading': 'Filtering & Pagination',
     'text': 'filter search ordering pagination page organization query parameter'},

    # Reports
    {'section': 'Reports & Dashboards', 'url_name': 'core:help_reports',
     'anchor': 'report-templates', 'heading': 'Report Templates',
     'text': 'report template generate PDF CSV JSON asset summary lifecycle password audit monitor uptime user activity expiration'},
    {'section': 'Reports & Dashboards', 'url_name': 'core:help_reports',
     'anchor': 'scheduled-reports', 'heading': 'Scheduled Reports',
     'text': 'scheduled report recurring daily weekly monthly quarterly email delivery download only'},
    {'section': 'Reports & Dashboards', 'url_name': 'core:help_reports',
     'anchor': 'psa-reports', 'heading': 'Service Desk and Finance Reports',
     'text': 'profitability SLA ticket aging AR aging reconciliation MRR forecast scorecard'},
    {'section': 'Reports & Dashboards', 'url_name': 'core:help_reports',
     'anchor': 'dashboards', 'heading': 'Dashboards & Wallboards',
     'text': 'dashboard wallboard widget TV NOC rotate metric chart table'},
    {'section': 'Reports & Dashboards', 'url_name': 'core:help_reports',
     'anchor': 'saved-queries', 'heading': 'Saved Queries',
     'text': 'saved query filter columns tickets assets invoices time entries'},

    # Workflows
    {'section': 'Workflows', 'url_name': 'core:help_workflows',
     'anchor': 'processes', 'heading': 'Processes',
     'text': 'workflow process checklist stages steps onboarding offboarding maintenance incident procedure'},
    {'section': 'Workflows', 'url_name': 'core:help_workflows',
     'anchor': 'executing', 'heading': 'Executing a Process',
     'text': 'execute run workflow checklist stage complete progress audit trail assigned user'},
    {'section': 'Workflows', 'url_name': 'core:help_workflows',
     'anchor': 'global-processes', 'heading': 'Global Processes',
     'text': 'global process shared organization standard procedure template library'},

    # Documentation
    {'section': 'Documentation & KB', 'url_name': 'core:help_documentation',
     'anchor': 'documents', 'heading': 'Documents',
     'text': 'document runbook WYSIWYG markdown editor upload category tag knowledge base'},
    {'section': 'Documentation & KB', 'url_name': 'core:help_documentation',
     'anchor': 'templates', 'heading': 'Document Templates',
     'text': 'document template reusable skeleton runbook client report onboarding'},
    {'section': 'Documentation & KB', 'url_name': 'core:help_documentation',
     'anchor': 'knowledge-base', 'heading': 'Knowledge Base',
     'text': 'knowledge base KB article search category global publish organization'},
    {'section': 'Documentation & KB', 'url_name': 'core:help_documentation',
     'anchor': 'diagrams', 'heading': 'Network Diagrams',
     'text': 'network diagram topology visual drag drop node switch server connection export'},
    {'section': 'Documentation & KB', 'url_name': 'core:help_documentation',
     'anchor': 'ai-assistant', 'heading': 'AI Writing Assistant',
     'text': 'AI assistant generate enhance validate document draft improve quality'},

    # Locations
    {'section': 'Locations & WAN', 'url_name': 'core:help_locations',
     'anchor': 'locations', 'heading': 'Locations',
     'text': 'location site office data center address floor plan physical'},
    {'section': 'Locations & WAN', 'url_name': 'core:help_locations',
     'anchor': 'wan-connections', 'heading': 'WAN Connections',
     'text': 'WAN internet connection ISP fibre cable DSL bandwidth circuit ID public IP contract'},
]


def _highlight(text, query):
    """Wrap query matches in <mark> tags (case-insensitive)."""
    if not query:
        return text
    escaped = re.escape(query)
    return re.sub(f'({escaped})', r'<mark>\1</mark>', text, flags=re.IGNORECASE)


@login_required
def help_search(request):
    """Full-text search across all help sections."""
    q = request.GET.get('q', '').strip()
    results = []
    if q:
        q_lower = q.lower()
        seen = set()
        for entry in HELP_INDEX:
            key = (entry['url_name'], entry['anchor'])
            if key in seen:
                continue
            haystack = (
                entry['heading'] + ' ' +
                entry['text'] + ' ' +
                entry['section']
            ).lower()
            if q_lower in haystack:
                seen.add(key)
                results.append({
                    **entry,
                    'heading_hl': _highlight(entry['heading'], q),
                    'text_hl': _highlight(entry['text'], q),
                    'section_hl': _highlight(entry['section'], q),
                })
    from core import guides
    return render(request, 'core/help/search_results.html', {
        'q': q,
        'results': results,
        # The same words in the guides (Clientst0r Docs).
        'guide_results': guides.search(q, limit=8) if q else [],
        'title': 'Help Search',
    })


# ── Help sections ───────────────────────────────────────────────────────────
# Each section renders core/help/section.html with its content from
# templates/core/help/content/<key>.html (moved out of this module in 153.60).
SECTIONS = {
    'getting_started': {
        'title': 'Getting Started',
        'section_id': 'getting-started',
        'prev_section': None,
        'next_section': {'title': 'Asset Management', 'url_name': 'core:help_assets'},
        'toc': [
            {'anchor': 'quick-start', 'heading': 'Quick Start'},
            {'anchor': 'organizations', 'heading': 'Organizations'},
            {'anchor': 'users-roles', 'heading': 'Users & Roles'},
            {'anchor': 'api-keys', 'heading': 'API Keys'},
        ],
    },
    'assets': {
        'title': 'Asset Management',
        'section_id': 'assets',
        'prev_section': {'title': 'Getting Started', 'url_name': 'core:help_getting_started'},
        'next_section': {'title': 'Service Vehicles', 'url_name': 'core:help_vehicles'},
        'toc': [
            {'anchor': 'asset-tracking', 'heading': 'Asset Tracking'},
            {'anchor': 'network-management', 'heading': 'Network Management'},
            {'anchor': 'rack-management', 'heading': 'Rack Management'},
            {'anchor': 'port-configuration', 'heading': 'Port Configuration'},
            {'anchor': 'asset-categories', 'heading': 'Asset Categories'},
            {'anchor': 'reporting', 'heading': 'Reporting & Analytics'},
        ],
    },
    'vehicles': {
        'title': 'Service Vehicles',
        'section_id': 'vehicles',
        'prev_section': {'title': 'Asset Management', 'url_name': 'core:help_assets'},
        'next_section': {'title': 'Password Vault', 'url_name': 'core:help_vault'},
        'toc': [
            {'anchor': 'vehicle-tracking', 'heading': 'Vehicle Tracking'},
            {'anchor': 'insurance', 'heading': 'Insurance & Registration'},
            {'anchor': 'maintenance', 'heading': 'Maintenance Management'},
            {'anchor': 'fuel', 'heading': 'Fuel Tracking'},
            {'anchor': 'damage', 'heading': 'Damage Reporting'},
            {'anchor': 'vehicle-inventory', 'heading': 'Vehicle Inventory'},
            {'anchor': 'assignments', 'heading': 'User Assignments'},
        ],
    },
    'vault': {
        'title': 'Password Vault',
        'section_id': 'vault',
        'prev_section': {'title': 'Service Vehicles', 'url_name': 'core:help_vehicles'},
        'next_section': {'title': 'Monitoring', 'url_name': 'core:help_monitoring'},
        'toc': [
            {'anchor': 'security-features', 'heading': 'Security Features'},
            {'anchor': 'breach-detection', 'heading': 'Breach Detection'},
            {'anchor': 'password-management', 'heading': 'Password Management'},
            {'anchor': 'password-generator', 'heading': 'Password Generator'},
            {'anchor': 'totp', 'heading': 'TOTP / Two-Factor Auth'},
            {'anchor': 'sharing', 'heading': 'Sharing & Collaboration'},
            {'anchor': 'import-export', 'heading': 'Import & Export'},
            {'anchor': 'vault-security', 'heading': 'Vault Security (administrators)'},
        ],
    },
    'monitoring': {
        'title': 'Website & WAN Monitoring',
        'section_id': 'monitoring',
        'prev_section': {'title': 'Password Vault', 'url_name': 'core:help_vault'},
        'next_section': {'title': 'Security', 'url_name': 'core:help_security'},
        'toc': [
            {'anchor': 'overview', 'heading': 'Overview'},
            {'anchor': 'website-monitors', 'heading': 'Website Monitors'},
            {'anchor': 'alerting', 'heading': 'Alerting'},
            {'anchor': 'ssl-monitoring', 'heading': 'Certificate and Domain Expiry'},
            {'anchor': 'wan-checks', 'heading': 'WAN Connection Checks'},
            {'anchor': 'status-pages', 'heading': 'Status Pages and Incidents'},
        ],
    },
    'security': {
        'title': 'Security',
        'section_id': 'security',
        'prev_section': {'title': 'Monitoring', 'url_name': 'core:help_monitoring'},
        'next_section': {'title': 'Reports & Dashboards', 'url_name': 'core:help_reports'},
        'toc': [
            {'anchor': 'vulnerability-scanning', 'heading': 'Vulnerability Scanning'},
            {'anchor': 'authentication', 'heading': 'Authentication & Access Control'},
            {'anchor': 'rbac', 'heading': 'Role-Based Access Control'},
            {'anchor': 'audit-logging', 'heading': 'Audit Logging'},
            {'anchor': 'data-protection', 'heading': 'Data Protection'},
            {'anchor': 'security-alerts', 'heading': 'Security Alerts'},
        ],
    },
    'api': {
        'title': 'API & Integrations',
        'section_id': 'api',
        'prev_section': {'title': 'Locations & WAN', 'url_name': 'core:help_locations'},
        'next_section': None,
        'toc': [
            {'anchor': 'api-overview', 'heading': 'API Overview'},
            {'anchor': 'authentication', 'heading': 'API Keys'},
            {'anchor': 'rest-api', 'heading': 'REST API'},
            {'anchor': 'graphql', 'heading': 'GraphQL'},
            {'anchor': 'webhooks', 'heading': 'Webhooks'},
            {'anchor': 'filtering', 'heading': 'Filtering & Pagination'},
        ],
    },
    'reports': {
        'title': 'Reports & Dashboards',
        'section_id': 'reports',
        'prev_section': {'title': 'Security', 'url_name': 'core:help_security'},
        'next_section': {'title': 'Workflows', 'url_name': 'core:help_workflows'},
        'toc': [
            {'anchor': 'report-templates', 'heading': 'Report Templates'},
            {'anchor': 'scheduled-reports', 'heading': 'Scheduled Reports'},
            {'anchor': 'psa-reports', 'heading': 'Service Desk and Finance Reports'},
            {'anchor': 'dashboards', 'heading': 'Dashboards & Wallboards'},
            {'anchor': 'saved-queries', 'heading': 'Saved Queries'},
        ],
    },
    'workflows': {
        'title': 'Workflows',
        'section_id': 'workflows',
        'prev_section': {'title': 'Reports & Dashboards', 'url_name': 'core:help_reports'},
        'next_section': {'title': 'Documentation & KB', 'url_name': 'core:help_documentation'},
        'toc': [
            {'anchor': 'processes', 'heading': 'Processes'},
            {'anchor': 'executing', 'heading': 'Executing a Process'},
            {'anchor': 'global-processes', 'heading': 'Global Processes'},
        ],
    },
    'documentation': {
        'title': 'Documentation & KB',
        'section_id': 'documentation',
        'prev_section': {'title': 'Workflows', 'url_name': 'core:help_workflows'},
        'next_section': {'title': 'Locations & WAN', 'url_name': 'core:help_locations'},
        'toc': [
            {'anchor': 'documents', 'heading': 'Documents'},
            {'anchor': 'templates', 'heading': 'Document Templates'},
            {'anchor': 'knowledge-base', 'heading': 'Knowledge Base'},
            {'anchor': 'diagrams', 'heading': 'Network Diagrams'},
            {'anchor': 'ai-assistant', 'heading': 'AI Writing Assistant'},
        ],
    },
    'locations': {
        'title': 'Locations & WAN',
        'section_id': 'locations',
        'prev_section': {'title': 'Documentation & KB', 'url_name': 'core:help_documentation'},
        'next_section': {'title': 'API & Integrations', 'url_name': 'core:help_api'},
        'toc': [
            {'anchor': 'locations', 'heading': 'Locations'},
            {'anchor': 'wan-connections', 'heading': 'WAN Connections'},
            {'anchor': 'floor-plans', 'heading': 'Floor Plans'},
        ],
    },
}


def _render_section(request, key):
    section = SECTIONS[key]
    return render(request, 'core/help/section.html', {
        **section,
        'content_template': f'core/help/content/{key}.html',
    })


@login_required
def help_index(request):
    """Main help documentation index"""
    sections = [
        {'icon': 'fa-rocket', 'title': 'Getting Started', 'url_name': 'core:help_getting_started',
         'desc': 'First steps, organizations, users, and API keys.'},
        {'icon': 'fa-server', 'title': 'Asset Management', 'url_name': 'core:help_assets',
         'desc': 'Track hardware, networks, racks, and ports.'},
        {'icon': 'fa-truck', 'title': 'Service Vehicles', 'url_name': 'core:help_vehicles',
         'desc': 'Fleet management, maintenance, fuel, and damage reports.'},
        {'icon': 'fa-lock', 'title': 'Password Vault', 'url_name': 'core:help_vault',
         'desc': 'Encrypted credential storage, breach detection, and TOTP.'},
        {'icon': 'fa-heartbeat', 'title': 'Website & WAN Monitoring', 'url_name': 'core:help_monitoring',
         'desc': 'Scheduled website and WAN checks with down and recovery alerts; certificate expiry.'},
        {'icon': 'fa-shield-alt', 'title': 'Security', 'url_name': 'core:help_security',
         'desc': 'Vulnerability scanning, RBAC, audit logging, and 2FA.'},
        {'icon': 'fa-chart-bar', 'title': 'Reports & Dashboards', 'url_name': 'core:help_reports',
         'desc': 'Report templates, scheduled reports, PSA reports, dashboards and wallboards. MSP staff only.'},
        {'icon': 'fa-tasks', 'title': 'Workflows', 'url_name': 'core:help_workflows',
         'desc': 'Step-by-step checklists and process executions for repeatable IT tasks.'},
        {'icon': 'fa-book', 'title': 'Documentation & KB', 'url_name': 'core:help_documentation',
         'desc': 'Runbooks, knowledge base articles, network diagrams, and AI writing assistant.'},
        {'icon': 'fa-map-marker-alt', 'title': 'Locations & WAN', 'url_name': 'core:help_locations',
         'desc': 'Physical site management and WAN internet connection tracking.'},
        {'icon': 'fa-plug', 'title': 'API & Integrations', 'url_name': 'core:help_api',
         'desc': 'REST API, webhooks, authentication, and RMM integrations.'},
    ]
    return render(request, 'core/help/index.html', {
        'title': 'Help & Documentation',
        'sections': sections,
    })


@login_required
def help_getting_started(request):
    """Getting started guide"""
    return _render_section(request, 'getting_started')


@login_required
def help_features(request):
    """Features documentation"""
    features_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'FEATURES.md')
    try:
        with open(features_path, 'r') as f:
            content = f.read()
            html_content = markdown.markdown(content, extensions=['tables', 'fenced_code', 'toc'])
    except Exception:
        html_content = "<p>Features documentation not available.</p>"

    return render(request, 'core/help/section.html', {
        'title': 'Features',
        'section_id': 'features',
        'toc': [],
        'content': html_content,
        'prev_section': None,
        'next_section': None,
    })


@login_required
def help_assets(request):
    """Asset management help"""
    return _render_section(request, 'assets')


@login_required
def help_vehicles(request):
    """Service vehicles help"""
    return _render_section(request, 'vehicles')


@login_required
def help_vault(request):
    """Password vault help"""
    return _render_section(request, 'vault')


@login_required
def help_monitoring(request):
    """Monitoring help. Kept in step with user-guide/wan-monitoring.md."""
    return _render_section(request, 'monitoring')


@login_required
def help_security(request):
    """Security features help"""
    return _render_section(request, 'security')


@login_required
def help_api(request):
    """API documentation"""
    return _render_section(request, 'api')


@login_required
def help_reports(request):
    """Reports & Dashboards help"""
    return _render_section(request, 'reports')


@login_required
def help_workflows(request):
    """Workflows / Processes help"""
    return _render_section(request, 'workflows')


@login_required
def help_documentation(request):
    """Documentation & Knowledge Base help"""
    return _render_section(request, 'documentation')


@login_required
def help_locations(request):
    """Locations & WAN Connections help"""
    return _render_section(request, 'locations')
