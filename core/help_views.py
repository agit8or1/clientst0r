"""
Integrated documentation and help system
"""
from django.shortcuts import render
from django.urls import reverse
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
    toc = [
        {'anchor': 'quick-start', 'heading': 'Quick Start'},
        {'anchor': 'organizations', 'heading': 'Organizations'},
        {'anchor': 'users-roles', 'heading': 'Users & Roles'},
        {'anchor': 'api-keys', 'heading': 'API Keys'},
    ]
    content = """
    <h4>Getting Started with Clientst0r</h4>
    <p class="lead">Welcome! This guide walks you through setting up your instance and getting your team up and running.</p>

    <h5 class="mt-4" id="quick-start"><i class="fas fa-rocket"></i> Quick Start</h5>
    <ol>
        <li><strong>Log in</strong> — Use your credentials or Azure AD SSO if configured.</li>
        <li><strong>Create or select an Organization</strong> — All data is scoped to organizations.</li>
        <li><strong>Invite your team</strong> — Go to <em>Settings → Users &amp; Access → Members</em> and invite members.</li>
        <li><strong>Assign roles</strong> — Grant appropriate permissions (Owner, Admin, Editor, Read-Only).</li>
        <li><strong>Add assets or passwords</strong> — Start populating your inventory or vault.</li>
        <li><strong>Set up monitoring</strong> — Create monitors for servers and services.</li>
    </ol>

    <h5 class="mt-4" id="organizations"><i class="fas fa-building"></i> Organizations</h5>
    <p>Organizations are the top-level containers for all data. Clientst0r is multi-tenant — each client, department, or team has its own organization with full data isolation.</p>
    <ul>
        <li><strong>Create:</strong> <em>Customers → All Customers → Create Customer</em></li>
        <li><strong>Switch:</strong> Use the client switcher in the top bar, or <em>Go to</em> (Ctrl+K / Cmd+K) and type the client's name</li>
        <li><strong>Scoping:</strong> Assets, passwords, vehicles, and monitors all belong to one organization</li>
        <li><strong>Global items:</strong> Some templates and reference data are shared across all organizations</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 250" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="The application layout: the top bar with Go to (Ctrl K), search, alerts, help, settings, the client switcher and the account menu; the sidebar with its sections and Administration at the foot; the client switcher open on Acme Corp, with Global View and the client list.">
        <title>The application layout: the top bar with Go to (Ctrl K), search, alerts, help, settings, the client switcher and the account menu; the sidebar with its sections and Administration at the foot; the client switcher open on Acme Corp, with Global View and the client list.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="250" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="94" y="6" width="48" height="14" rx="7" fill="#c62f3a"/>
        <text x="118" y="16" fill="#ffffff" font-size="8" font-weight="bold" font-family="sans-serif" text-anchor="middle">Update</text>
        <rect x="0" y="27" width="158" height="223" fill="#0f1a2b"/>
        <line x1="158" y1="27" x2="158" y2="250" stroke="#1f2f48"/>
        <rect x="10" y="36" width="9" height="9" rx="2" fill="#1f2f48"/>
        <text x="26" y="44" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Dashboard</text>
        <text x="152" y="44" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▾</text>
        <rect x="10" y="51" width="9" height="9" rx="2" fill="#1f2f48"/>
        <text x="26" y="59" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">My Work</text>
        <text x="152" y="59" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▾</text>
        <rect x="10" y="66" width="9" height="9" rx="2" fill="#1f2f48"/>
        <text x="26" y="74" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Service Desk</text>
        <text x="152" y="74" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▾</text>
        <rect x="10" y="81" width="9" height="9" rx="2" fill="#2563eb"/>
        <text x="26" y="89" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Customers</text>
        <text x="152" y="89" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▴</text>
        <rect x="6" y="95" width="146" height="12" rx="3" fill="#12303c"/>
        <text x="30" y="104" fill="#e5e9f0" font-size="8.5" font-family="sans-serif">All Customers</text>
        <text x="30" y="117" fill="#aab4c3" font-size="8.5" font-family="sans-serif">Customer Workspace</text>
        <text x="30" y="130" fill="#aab4c3" font-size="8.5" font-family="sans-serif">Customer Operations</text>
        <rect x="10" y="137" width="9" height="9" rx="2" fill="#1f2f48"/>
        <text x="26" y="145" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Assets &amp; Network</text>
        <text x="152" y="145" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▾</text>
        <rect x="10" y="152" width="9" height="9" rx="2" fill="#1f2f48"/>
        <text x="26" y="160" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Business</text>
        <text x="152" y="160" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▾</text>
        <rect x="10" y="167" width="9" height="9" rx="2" fill="#1f2f48"/>
        <text x="26" y="175" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Knowledge &amp; Vault</text>
        <text x="152" y="175" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▾</text>
        <rect x="10" y="182" width="9" height="9" rx="2" fill="#1f2f48"/>
        <text x="26" y="190" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Security &amp; Monitoring</text>
        <text x="152" y="190" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▾</text>
        <rect x="10" y="197" width="9" height="9" rx="2" fill="#1f2f48"/>
        <text x="26" y="205" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Reports</text>
        <text x="152" y="205" fill="#8d99ab" font-size="8" font-family="sans-serif" text-anchor="end">▾</text>
        <line x1="0" y1="224" x2="158" y2="224" stroke="#1f2f48"/>
        <circle cx="15" cy="237" r="4.5" fill="#1f2f48"/>
        <text x="26" y="240" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Administration</text>
        <text x="166" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Customers</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">All Customers</tspan></text>
        <rect x="166" y="48" width="62" height="16" rx="4" fill="#2563eb"/>
        <text x="173" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">All Customers</text>
        <text x="168" y="86" fill="#e5e9f0" font-size="14" font-weight="bold" font-family="sans-serif">Customers</text>
        <rect x="168" y="98" width="286" height="32" rx="4" fill="#151b24" stroke="#2a3443"/>
        <text x="180" y="118" fill="#84b4ff" font-size="11" font-family="sans-serif">Acme Corp</text>
        <text x="444" y="118" fill="#8d99ab" font-size="10" font-family="sans-serif" text-anchor="end">42 assets</text>
        <rect x="168" y="138" width="286" height="32" rx="4" fill="#151b24" stroke="#2a3443"/>
        <text x="180" y="158" fill="#84b4ff" font-size="11" font-family="sans-serif">Beta Client Inc</text>
        <text x="444" y="158" fill="#8d99ab" font-size="10" font-family="sans-serif" text-anchor="end">18 assets</text>
        <rect x="168" y="178" width="286" height="32" rx="4" fill="#151b24" stroke="#2a3443"/>
        <text x="180" y="198" fill="#84b4ff" font-size="11" font-family="sans-serif">Gamma Solutions</text>
        <text x="444" y="198" fill="#8d99ab" font-size="10" font-family="sans-serif" text-anchor="end">7 assets</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="none" stroke="#ffffff" stroke-width="1.5"/>
        <rect x="470" y="28" width="220" height="196" rx="5" fill="#1a212c" stroke="#2a3443"/>
        <text x="482" y="44" fill="#8d99ab" font-size="8" font-weight="bold" font-family="sans-serif">CURRENT CONTEXT</text>
        <rect x="482" y="50" width="9" height="10" rx="1" fill="#f0a020"/>
        <text x="497" y="59" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Acme Corp</text>
        <text x="482" y="73" fill="#84b4ff" font-size="9" text-decoration="underline" font-family="sans-serif">Customer operations</text>
        <line x1="470" y1="82" x2="690" y2="82" stroke="#2a3443"/>
        <circle cx="487" cy="96" r="5" fill="none" stroke="#aab4c3"/>
        <line x1="482" y1="96" x2="492" y2="96" stroke="#aab4c3" stroke-width="0.8"/>
        <text x="498" y="100" fill="#e5e9f0" font-size="10" font-family="sans-serif">Global View</text>
        <line x1="470" y1="110" x2="690" y2="110" stroke="#2a3443"/>
        <text x="482" y="124" fill="#8d99ab" font-size="8" font-weight="bold" font-family="sans-serif">CLIENTS</text>
        <circle cx="487" cy="138" r="5" fill="#15803d"/>
        <text x="487" y="141" fill="#ffffff" font-size="7" font-family="sans-serif" text-anchor="middle">✓</text>
        <rect x="640" y="131" width="40" height="13" rx="2" fill="#f0a020"/>
        <text x="660" y="141" fill="#1a1a1a" font-size="8" font-weight="bold" font-family="sans-serif" text-anchor="middle">ACTIVE</text>
        <text x="498" y="142" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Acme Corp</text>
        <rect x="483" y="153" width="8" height="10" rx="1" fill="none" stroke="#aab4c3"/>
        <text x="498" y="162" fill="#e5e9f0" font-size="10" font-family="sans-serif">Beta Client Inc</text>
        <rect x="483" y="173" width="8" height="10" rx="1" fill="none" stroke="#aab4c3"/>
        <text x="498" y="182" fill="#e5e9f0" font-size="10" font-family="sans-serif">Gamma Solutions</text>
        <line x1="470" y1="196" x2="690" y2="196" stroke="#2a3443"/>
        <text x="482" y="214" fill="#e5e9f0" font-size="10" font-family="sans-serif">☰  View all customers</text>
        <line x1="599" y1="22" x2="599" y2="27" stroke="#79c0ff" stroke-width="1.5"/>
        <rect x="262" y="230" width="236" height="15" rx="7" fill="#1f6feb44"/>
        <text x="380" y="241" fill="#79c0ff" font-size="9.5" font-family="sans-serif" text-anchor="middle">Customer switcher: pick a customer or Global View</text>
        <line x1="498" y1="237" x2="490" y2="224" stroke="#79c0ff" stroke-width="1.5" stroke-dasharray="3,2"/>
      </svg>
      <p class="help-screenshot-caption">The customer switcher in the top bar, beside search, alerts, help and the settings gear. Pick a customer, or <strong>Global View</strong> for every customer you can reach; <strong>View all customers</strong> opens the full list. All data (assets, passwords, monitors) is isolated per organization.</p>
    </div>

    <h5 class="mt-4" id="users-roles"><i class="fas fa-users"></i> Users &amp; Roles</h5>
    <p>Access control uses role-based permissions with four built-in roles:</p>
    <div class="table-responsive mt-3">
        <table class="table table-sm table-bordered">
            <thead><tr><th>Role</th><th>Capabilities</th></tr></thead>
            <tbody>
                <tr><td><span class="badge bg-danger">Owner</span></td><td>Full control including billing and organization deletion</td></tr>
                <tr><td><span class="badge bg-warning text-dark">Admin</span></td><td>Manage users, settings, all data — no billing</td></tr>
                <tr><td><span class="badge bg-primary">Editor</span></td><td>Create and edit data; cannot manage users or settings</td></tr>
                <tr><td><span class="badge bg-secondary">Read-Only</span></td><td>View data only; cannot create, edit, or delete</td></tr>
            </tbody>
        </table>
    </div>
    <p>Custom roles with 42 granular permissions are available for fine-grained control.</p>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 247" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Administration, Users &amp; Access, Members: the member list with the four built-in roles, Owner, Admin, Editor and Read-Only.">
        <title>Administration, Users &amp; Access, Members: the member list with the four built-in roles, Owner, Admin, Editor and Read-Only.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="247" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="220" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="247" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="221" x2="26" y2="221" stroke="#1f2f48"/>
        <circle cx="15" cy="233" r="6" fill="#2563eb"/>
        <circle cx="15" cy="233" r="2" fill="#0f1a2b"/>
        <rect x="1" y="226" width="3" height="14" rx="1" fill="#84b4ff"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Administration</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Users &amp; Access</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Members</tspan></text>
        <rect x="42" y="48" width="62" height="16" rx="4" fill="none" stroke="#2a3443"/>
        <text x="73" y="59" fill="#84b4ff" font-size="9" font-weight="bold" font-family="sans-serif" text-anchor="middle">All settings</text>
        <text x="112" y="59" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Users &amp; Access</text>
        <rect x="190" y="48" width="41" height="16" rx="4" fill="none"/>
        <text x="197" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Users</text>
        <rect x="235" y="48" width="52" height="16" rx="4" fill="#2563eb"/>
        <text x="242" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Members</text>
        <rect x="290" y="48" width="41" height="16" rx="4" fill="none"/>
        <text x="297" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Roles</text>
        <rect x="335" y="48" width="106" height="16" rx="4" fill="none"/>
        <text x="342" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Access Management</text>
        <rect x="445" y="48" width="111" height="16" rx="4" fill="none"/>
        <text x="452" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Directory Services</text>
        <text x="564" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">More ▾</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="180" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Header -->
          <rect width="700" height="36" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect y="18" width="700" height="18" fill="#161b22"/>
          <text x="16" y="22" fill="#8b949e" font-size="10" font-family="monospace">User</text>
          <text x="200" y="22" fill="#8b949e" font-size="10" font-family="monospace">Email</text>
          <text x="400" y="22" fill="#8b949e" font-size="10" font-family="monospace">Role</text>
          <text x="520" y="22" fill="#8b949e" font-size="10" font-family="monospace">Joined</text>
          <text x="630" y="22" fill="#8b949e" font-size="10" font-family="monospace">Actions</text>
          <!-- Rows -->
          <rect y="36" width="700" height="36" fill="#0d1117" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="58" fill="#e6edf3" font-size="12" font-family="sans-serif">John Smith</text>
          <text x="200" y="58" fill="#8b949e" font-size="11" font-family="sans-serif">j.smith@acme.com</text>
          <rect x="400" y="46" width="48" height="16" rx="8" fill="#da3633"/>
          <text x="424" y="58" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Owner</text>
          <text x="520" y="58" fill="#8b949e" font-size="11" font-family="sans-serif">2026-01-12</text>
          <rect y="72" width="700" height="36" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="94" fill="#e6edf3" font-size="12" font-family="sans-serif">Sarah Lee</text>
          <text x="200" y="94" fill="#8b949e" font-size="11" font-family="sans-serif">s.lee@acme.com</text>
          <rect x="400" y="82" width="44" height="16" rx="8" fill="#9a6700"/>
          <text x="422" y="94" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Admin</text>
          <text x="520" y="94" fill="#8b949e" font-size="11" font-family="sans-serif">2026-02-24</text>
          <rect y="108" width="700" height="36" fill="#0d1117" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="130" fill="#e6edf3" font-size="12" font-family="sans-serif">Mike Johnson</text>
          <text x="200" y="130" fill="#8b949e" font-size="11" font-family="sans-serif">m.johnson@acme.com</text>
          <rect x="400" y="118" width="46" height="16" rx="8" fill="#1f6feb"/>
          <text x="423" y="130" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Editor</text>
          <text x="520" y="130" fill="#8b949e" font-size="11" font-family="sans-serif">2026-03-10</text>
          <rect y="144" width="700" height="36" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="166" fill="#e6edf3" font-size="12" font-family="sans-serif">Anna Chen</text>
          <text x="200" y="166" fill="#8b949e" font-size="11" font-family="sans-serif">a.chen@acme.com</text>
          <rect x="400" y="154" width="68" height="16" rx="8" fill="#3d444d"/>
          <text x="434" y="166" fill="#e6edf3" font-size="10" font-family="sans-serif" text-anchor="middle">Read-Only</text>
          <text x="520" y="166" fill="#8b949e" font-size="11" font-family="sans-serif">2026-04-02</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">The member list under <em>Settings → Users &amp; Access → Members</em>, showing the four built-in roles. Roles are color-coded: <strong style="color:#f85149">Owner</strong> (red), <strong style="color:#d29922">Admin</strong> (amber), <strong style="color:#58a6ff">Editor</strong> (blue), <strong style="color:#8b949e">Read-Only</strong> (grey).</p>
    </div>

    <h5 class="mt-4" id="api-keys"><i class="fas fa-key"></i> API Keys</h5>
    <p>API keys authenticate programmatic access to the REST API and the browser extension.</p>
    <ul>
        <li><strong>Generate:</strong> Open <em>API Keys</em> (<code>/api/keys/</code>, linked from <em>Apps &amp; Downloads → Browser Extension</em> in the account menu; superusers also from <em>Settings → Users &amp; Access → Access Management</em>) → <em>Create API Key</em></li>
        <li><strong>Format:</strong> Keys are prefixed <code>cst_live_…</code> (keys created before the prefix change start <code>itdocs_live_…</code> and keep working)</li>
        <li><strong>Usage:</strong> Pass as <code>Authorization: Bearer YOUR_KEY</code></li>
        <li><strong>Scope:</strong> Keys are tied to your user and inherit your organization access</li>
        <li><strong>Revoke:</strong> Delete a key instantly to invalidate all uses</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 208" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="The API Keys page (/api/keys/), opened from Access Management or the browser extension page: Create API Key, a key row with Copy and Delete, and the new key shown once.">
        <title>The API Keys page (/api/keys/), opened from Access Management or the browser extension page: Create API Key, a key row with Copy and Delete, and the new key shown once.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="208" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="181" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="208" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="182" x2="26" y2="182" stroke="#1f2f48"/>
        <circle cx="15" cy="194" r="6" fill="#2563eb"/>
        <circle cx="15" cy="194" r="2" fill="#0f1a2b"/>
        <rect x="1" y="187" width="3" height="14" rx="1" fill="#84b4ff"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Administration</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Users &amp; Access</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Access Management</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">API Keys</tspan></text>
        <!-- page content -->
        <g transform="translate(38 50) scale(0.94)">
          <rect width="700" height="160" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Card header -->
          <rect width="700" height="42" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect y="24" width="700" height="18" fill="#161b22"/>
          <text x="16" y="27" fill="#e6edf3" font-size="13" font-weight="bold" font-family="sans-serif">API Keys</text>
          <rect x="570" y="10" width="116" height="22" rx="4" fill="#1f6feb"/>
          <text x="628" y="25" fill="#fff" font-size="11" font-family="sans-serif" text-anchor="middle">+ Create API Key</text>
          <!-- Key row -->
          <rect x="12" y="52" width="676" height="42" rx="4" fill="#0d1117" stroke="#30363d"/>
          <text x="28" y="70" fill="#e6edf3" font-size="11" font-family="sans-serif">Browser Extension Key</text>
          <rect x="28" y="76" width="340" height="14" rx="3" fill="#161b22" stroke="#30363d"/>
          <text x="36" y="87" fill="#3fb950" font-size="10" font-family="monospace">cst_live_xK9mP…Qr7v</text>
          <rect x="380" y="73" width="66" height="18" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="413" y="85" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">Copy</text>
          <rect x="460" y="73" width="60" height="18" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="490" y="85" fill="#f85149" font-size="10" font-family="sans-serif" text-anchor="middle">Delete</text>
          <text x="534" y="85" fill="#8b949e" font-size="10" font-family="sans-serif">Created 2d ago</text>
          <!-- Warning box -->
          <rect x="12" y="104" width="676" height="44" rx="4" fill="#3fb95022" stroke="#3fb95055"/>
          <text x="28" y="122" fill="#3fb950" font-size="11" font-family="sans-serif">✓ Key created! Copy it now — it will only be shown once.</text>
          <rect x="28" y="128" width="440" height="14" rx="3" fill="#161b22" stroke="#30363d"/>
          <text x="36" y="139" fill="#79c0ff" font-size="10" font-family="monospace">cst_live_xK9mPL3t8nQjR2sYfBdWcAeZuHvMoTgNiXkCpDwF4yEq0Qr7v</text>
          <!-- Annotations -->
          <line x1="200" y1="87" x2="200" y2="106" stroke="#f0b429" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="120" y="106" width="160" height="0" rx="8" fill="#f0b42944"/>
        </g>
      </svg>
      <p class="help-screenshot-caption">The API Keys page, linked from <em>Access Management</em>. Copy the full key immediately after creation — it is only shown once. Use the key prefix shown afterwards to identify it.</p>
    </div>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Getting Started',
        'section_id': 'getting-started',
        'prev_section': None,
        'next_section': {'title': 'Asset Management', 'url_name': 'core:help_assets'},
        'toc': toc,
        'content': content,
    })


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
    toc = [
        {'anchor': 'asset-tracking', 'heading': 'Asset Tracking'},
        {'anchor': 'network-management', 'heading': 'Network Management'},
        {'anchor': 'rack-management', 'heading': 'Rack Management'},
        {'anchor': 'port-configuration', 'heading': 'Port Configuration'},
        {'anchor': 'asset-categories', 'heading': 'Asset Categories'},
        {'anchor': 'reporting', 'heading': 'Reporting & Analytics'},
    ]
    content = """
    <h4>Asset Management</h4>
    <p class="lead">Track and manage all IT equipment, servers, network devices, and hardware assets.</p>

    <h5 class="mt-4" id="asset-tracking"><i class="fas fa-server"></i> Asset Tracking</h5>
    <ul>
        <li><strong>Comprehensive Information:</strong> Track make, model, serial numbers, purchase dates, warranties</li>
        <li><strong>Custom Fields &amp; Types:</strong> MSP staff add fields (for all or chosen asset types) and extra asset types under <em>Settings &rarr; General &rarr; Custom Fields &amp; Types</em>; they apply to every customer</li>
        <li><strong>Equipment Catalog:</strong> Pick a manufacturer and model from the shared catalog to fill in Manufacturer and Model</li>
        <li><strong>Photos:</strong> Attach images to an asset; they show on the asset page</li>
        <li><strong>Relationships:</strong> Link related assets, dependencies, and parent/child relationships</li>
        <li><strong>Lifecycle Tracking:</strong> Purchase date, expected lifespan, end-of-life reminders and warranty expiry</li>
        <li><strong>Needs Reorder:</strong> Flag assets for physical replacement — visible in the asset list with a yellow badge</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 266" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Assets &amp; Network, All Assets: the asset list with the yellow Reorder badge on a flagged asset.">
        <title>Assets &amp; Network, All Assets: the asset list with the yellow Reorder badge on a flagged asset.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="266" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="239" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="266" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="99" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="240" x2="26" y2="240" stroke="#1f2f48"/>
        <circle cx="15" cy="252" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="252" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Assets &amp; Network</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">All Assets</tspan></text>
        <rect x="42" y="48" width="68" height="16" rx="4" fill="#2563eb"/>
        <text x="49" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">All Assets</text>
        <rect x="114" y="48" width="84" height="16" rx="4" fill="none"/>
        <text x="121" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Serial Search</text>
        <rect x="202" y="48" width="117" height="16" rx="4" fill="none"/>
        <text x="209" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Network Scan Import</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="200" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Table header -->
          <rect x="0" y="0" width="700" height="36" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect x="0" y="18" width="700" height="18" fill="#161b22"/>
          <text x="16" y="22" fill="#8b949e" font-size="11" font-family="monospace">Name</text>
          <text x="200" y="22" fill="#8b949e" font-size="11" font-family="monospace">Type</text>
          <text x="320" y="22" fill="#8b949e" font-size="11" font-family="monospace">IP / Host</text>
          <text x="460" y="22" fill="#8b949e" font-size="11" font-family="monospace">Status</text>
          <text x="580" y="22" fill="#8b949e" font-size="11" font-family="monospace">Actions</text>
          <!-- Row 1 -->
          <rect x="0" y="36" width="700" height="40" fill="#0d1117" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="60" fill="#e6edf3" font-size="12" font-family="sans-serif">Core Switch</text>
          <text x="200" y="60" fill="#79c0ff" font-size="11" font-family="sans-serif">Switch</text>
          <text x="320" y="60" fill="#8b949e" font-size="11" font-family="monospace">192.168.1.1</text>
          <rect x="460" y="48" width="54" height="18" rx="9" fill="#1f6feb"/>
          <text x="487" y="61" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Active</text>
          <!-- Reorder badge callout -->
          <rect x="535" y="48" width="68" height="18" rx="9" fill="#d29922"/>
          <text x="569" y="61" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">↩ Reorder</text>
          <!-- Row 2 -->
          <rect x="0" y="76" width="700" height="40" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="100" fill="#e6edf3" font-size="12" font-family="sans-serif">Rack A Server 1</text>
          <text x="200" y="100" fill="#79c0ff" font-size="11" font-family="sans-serif">Server</text>
          <text x="320" y="100" fill="#8b949e" font-size="11" font-family="monospace">192.168.1.10</text>
          <rect x="460" y="88" width="54" height="18" rx="9" fill="#1f6feb"/>
          <text x="487" y="101" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Active</text>
          <!-- Row 3 -->
          <rect x="0" y="116" width="700" height="40" fill="#0d1117" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="140" fill="#e6edf3" font-size="12" font-family="sans-serif">Patch Panel A</text>
          <text x="200" y="140" fill="#79c0ff" font-size="11" font-family="sans-serif">Patch Panel</text>
          <text x="320" y="140" fill="#8b949e" font-size="11" font-family="sans-serif">–</text>
          <rect x="460" y="128" width="68" height="18" rx="9" fill="#21262d"/>
          <text x="494" y="141" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">Inactive</text>
          <!-- Annotation: Reorder badge -->
          <line x1="569" y1="66" x2="588" y2="164" stroke="#f0b429" stroke-width="1.5" stroke-dasharray="4,2"/>
          <rect x="540" y="164" width="96" height="20" rx="10" fill="#f0b42966"/>
          <text x="588" y="178" fill="#f0b429" font-size="10" font-family="sans-serif" text-anchor="middle">Reorder flag</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Asset list showing the yellow <strong>↩ Reorder</strong> badge on flagged assets. Use the filter bar to show only assets needing reorder.</p>
    </div>

    <h5 class="mt-4" id="network-management"><i class="fas fa-network-wired"></i> Network Management</h5>
    <ul>
        <li><strong>IP Address Management:</strong> Track IPs, subnets, VLANs</li>
        <li><strong>MAC Addresses:</strong> Record network interface details</li>
        <li><strong>Network Diagrams:</strong> Create visual network topology maps</li>
        <li><strong>Port Assignments:</strong> Track switch ports and patch panel connections</li>
    </ul>

    <h5 class="mt-4" id="rack-management"><i class="fas fa-warehouse"></i> Rack Management</h5>
    <ul>
        <li><strong>Data Centers:</strong> Organize assets by locations and data centers</li>
        <li><strong>Racks:</strong> Visual rack layout with U-space allocation</li>
        <li><strong>Drag &amp; Drop:</strong> Easily move devices between rack positions</li>
        <li><strong>Power Management:</strong> Track power consumption and capacity</li>
        <li><strong>Environmental Monitoring:</strong> Record temperature, humidity, and conditions</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 341" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Assets &amp; Network, Infrastructure, Racks: a 42U rack layout with devices by U position, power draw and temperature.">
        <title>Assets &amp; Network, Infrastructure, Racks: a 42U rack layout with devices by U position, power draw and temperature.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="341" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="314" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="341" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="99" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="315" x2="26" y2="315" stroke="#1f2f48"/>
        <circle cx="15" cy="327" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="327" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Assets &amp; Network</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Infrastructure</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Racks</tspan></text>
        <rect x="42" y="48" width="41" height="16" rx="4" fill="#2563eb"/>
        <text x="49" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Racks</text>
        <rect x="87" y="48" width="95" height="16" rx="4" fill="none"/>
        <text x="94" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Network Closets</text>
        <rect x="186" y="48" width="79" height="16" rx="4" fill="none"/>
        <text x="193" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Patch Panels</text>
        <rect x="269" y="48" width="117" height="16" rx="4" fill="none"/>
        <text x="276" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Port Configurations</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="280" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Rack cabinet frame -->
          <rect x="60" y="20" width="200" height="240" rx="4" fill="#0d1117" stroke="#444c56" stroke-width="2"/>
          <text x="160" y="14" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">Rack A — 42U</text>
          <!-- U number ruler -->
          <rect x="60" y="20" width="22" height="240" fill="#161b22" stroke="#30363d"/>
          <!-- U rows — filled devices -->
          <!-- 1U patch panel at top -->
          <rect x="82" y="28" width="174" height="14" rx="2" fill="#2d333b" stroke="#444c56"/>
          <text x="90" y="39" fill="#8b949e" font-size="8" font-family="monospace">1U</text>
          <text x="170" y="39" fill="#6e7681" font-size="8" font-family="sans-serif" text-anchor="middle">Patch Panel A</text>
          <!-- 1U switch -->
          <rect x="82" y="44" width="174" height="14" rx="2" fill="#1f3a5f" stroke="#1f6feb"/>
          <text x="90" y="55" fill="#58a6ff" font-size="8" font-family="monospace">2U</text>
          <text x="170" y="55" fill="#79c0ff" font-size="8" font-family="sans-serif" text-anchor="middle">Core Switch</text>
          <!-- 2U server -->
          <rect x="82" y="60" width="174" height="28" rx="2" fill="#1a3a2a" stroke="#3fb950"/>
          <text x="90" y="71" fill="#56d364" font-size="8" font-family="monospace">3U</text>
          <text x="170" y="74" fill="#3fb950" font-size="8" font-family="sans-serif" text-anchor="middle">Server A (2U)</text>
          <circle cx="238" cy="74" r="3" fill="#3fb950"/>
          <!-- 1U blank -->
          <rect x="82" y="90" width="174" height="14" rx="2" fill="#161b22" stroke="#30363d" stroke-dasharray="2,2"/>
          <text x="90" y="101" fill="#3d444d" font-size="8" font-family="monospace">5U</text>
          <text x="170" y="101" fill="#3d444d" font-size="8" font-family="sans-serif" text-anchor="middle">— empty —</text>
          <!-- 4U storage -->
          <rect x="82" y="106" width="174" height="56" rx="2" fill="#2d1f3f" stroke="#8957e5"/>
          <text x="90" y="117" fill="#bc8cff" font-size="8" font-family="monospace">6U</text>
          <text x="170" y="134" fill="#bc8cff" font-size="8" font-family="sans-serif" text-anchor="middle">NAS Storage (4U)</text>
          <!-- UPS at bottom -->
          <rect x="82" y="220" width="174" height="28" rx="2" fill="#3a2a1a" stroke="#e3b341"/>
          <text x="90" y="231" fill="#e3b341" font-size="8" font-family="monospace">38U</text>
          <text x="170" y="234" fill="#e3b341" font-size="8" font-family="sans-serif" text-anchor="middle">UPS (2U)</text>
          <!-- Legend / info panel -->
          <rect x="300" y="20" width="380" height="240" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="316" y="38" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">Rack A Details</text>
          <line x1="316" y1="44" x2="664" y2="44" stroke="#30363d"/>
          <!-- Stats -->
          <text x="316" y="62" fill="#8b949e" font-size="10" font-family="sans-serif">Location</text>
          <text x="460" y="62" fill="#e6edf3" font-size="10" font-family="sans-serif">Server Room 1, Rack Row B</text>
          <text x="316" y="80" fill="#8b949e" font-size="10" font-family="sans-serif">Total U</text>
          <text x="460" y="80" fill="#e6edf3" font-size="10" font-family="sans-serif">42U</text>
          <text x="316" y="98" fill="#8b949e" font-size="10" font-family="sans-serif">Used U</text>
          <text x="460" y="98" fill="#e6edf3" font-size="10" font-family="sans-serif">12U</text>
          <text x="316" y="116" fill="#8b949e" font-size="10" font-family="sans-serif">Free U</text>
          <text x="460" y="116" fill="#3fb950" font-size="10" font-family="sans-serif">30U available</text>
          <text x="316" y="134" fill="#8b949e" font-size="10" font-family="sans-serif">Power Draw</text>
          <text x="460" y="134" fill="#e6edf3" font-size="10" font-family="sans-serif">1.4 kW / 4.0 kW cap</text>
          <!-- Power bar -->
          <rect x="460" y="140" width="160" height="8" rx="4" fill="#21262d"/>
          <rect x="460" y="140" width="56" height="8" rx="4" fill="#1f6feb"/>
          <text x="316" y="165" fill="#8b949e" font-size="10" font-family="sans-serif">Temperature</text>
          <text x="460" y="165" fill="#3fb950" font-size="10" font-family="sans-serif">22°C ✓</text>
          <!-- Device list -->
          <text x="316" y="188" fill="#8b949e" font-size="10" font-family="sans-serif">Assets in rack:</text>
          <rect x="316" y="194" width="8" height="8" rx="1" fill="#1f6feb"/>
          <text x="330" y="202" fill="#c9d1d9" font-size="10" font-family="sans-serif">Core Switch</text>
          <rect x="316" y="208" width="8" height="8" rx="1" fill="#3fb950"/>
          <text x="330" y="216" fill="#c9d1d9" font-size="10" font-family="sans-serif">Server A</text>
          <rect x="316" y="222" width="8" height="8" rx="1" fill="#8957e5"/>
          <text x="330" y="230" fill="#c9d1d9" font-size="10" font-family="sans-serif">NAS Storage</text>
          <rect x="316" y="236" width="8" height="8" rx="1" fill="#e3b341"/>
          <text x="330" y="244" fill="#c9d1d9" font-size="10" font-family="sans-serif">UPS</text>
          <!-- Annotation -->
          <line x1="256" y1="74" x2="296" y2="74" stroke="#3fb950" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="258" y="66" width="40" height="16" rx="8" fill="#1a7f3744"/>
          <text x="278" y="77" fill="#3fb950" font-size="9" font-family="sans-serif" text-anchor="middle">Online</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Visual rack layout showing U-space allocation, power consumption bar, and environmental data. Drag devices between U positions to reorganize.</p>
    </div>

    <h5 class="mt-4" id="port-configuration"><i class="fas fa-ethernet"></i> Port Configuration</h5>
    <p>Switches and patch panels support per-port configuration with VLAN management.</p>
    <ul>
        <li><strong>Switch ports:</strong> Set mode (Access / Trunk / Hybrid), native VLAN, tagged VLANs, speed, and status</li>
        <li><strong>Patch panel ports:</strong> Set label, destination cable, cable type, VLAN, and status</li>
        <li><strong>Bulk edit:</strong> Configure all ports in one screen — changes saved in a single click</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 228" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Assets &amp; Network, Infrastructure, Port Configurations: per-port mode, native VLAN, tagged VLANs and status.">
        <title>Assets &amp; Network, Infrastructure, Port Configurations: per-port mode, native VLAN, tagged VLANs and status.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="228" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="201" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="228" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="99" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="202" x2="26" y2="202" stroke="#1f2f48"/>
        <circle cx="15" cy="214" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="214" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Assets &amp; Network</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Infrastructure</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Port Configurations</tspan></text>
        <rect x="42" y="48" width="41" height="16" rx="4" fill="none"/>
        <text x="49" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Racks</text>
        <rect x="87" y="48" width="95" height="16" rx="4" fill="none"/>
        <text x="94" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Network Closets</text>
        <rect x="186" y="48" width="79" height="16" rx="4" fill="none"/>
        <text x="193" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Patch Panels</text>
        <rect x="269" y="48" width="117" height="16" rx="4" fill="#2563eb"/>
        <text x="276" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Port Configurations</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="160" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Header row -->
          <rect x="0" y="0" width="700" height="32" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect x="0" y="18" width="700" height="14" fill="#161b22"/>
          <text x="16" y="21" fill="#8b949e" font-size="10" font-family="monospace">Port #</text>
          <text x="80" y="21" fill="#8b949e" font-size="10" font-family="monospace">Description</text>
          <text x="240" y="21" fill="#8b949e" font-size="10" font-family="monospace">Mode</text>
          <text x="330" y="21" fill="#8b949e" font-size="10" font-family="monospace">Native VLAN</text>
          <text x="460" y="21" fill="#8b949e" font-size="10" font-family="monospace">Tagged VLANs</text>
          <text x="590" y="21" fill="#8b949e" font-size="10" font-family="monospace">Status</text>
          <!-- Port row -->
          <rect x="0" y="32" width="700" height="38" fill="#0d1117" stroke="#21262d" stroke-width="0.5"/>
          <text x="22" y="55" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif" text-anchor="middle">1</text>
          <rect x="80" y="38" width="150" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="88" y="53" fill="#8b949e" font-size="10" font-family="sans-serif">Uplink to Core</text>
          <!-- Mode select -->
          <rect x="240" y="38" width="80" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="250" y="53" fill="#e6edf3" font-size="10" font-family="sans-serif">Trunk ▾</text>
          <!-- Native VLAN -->
          <rect x="330" y="38" width="120" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="340" y="53" fill="#e6edf3" font-size="10" font-family="sans-serif">VLAN 1 - Default ▾</text>
          <!-- Tagged -->
          <rect x="460" y="38" width="120" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="470" y="53" fill="#e6edf3" font-size="10" font-family="sans-serif">10, 20, 30 ▾</text>
          <!-- Status -->
          <rect x="590" y="38" width="80" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="600" y="53" fill="#3fb950" font-size="10" font-family="sans-serif">Active ▾</text>
          <!-- Port row 2 -->
          <rect x="0" y="70" width="700" height="38" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="22" y="93" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif" text-anchor="middle">2</text>
          <rect x="80" y="76" width="150" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="88" y="91" fill="#8b949e" font-size="10" font-family="sans-serif">Workstation A</text>
          <rect x="240" y="76" width="80" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="250" y="91" fill="#e6edf3" font-size="10" font-family="sans-serif">Access ▾</text>
          <rect x="330" y="76" width="120" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="340" y="91" fill="#e6edf3" font-size="10" font-family="sans-serif">VLAN 10 - Staff ▾</text>
          <rect x="460" y="76" width="120" height="22" rx="3" fill="#21262d" stroke="#30363d" opacity="0.4"/>
          <text x="470" y="91" fill="#555" font-size="10" font-family="sans-serif">(disabled)</text>
          <rect x="590" y="76" width="80" height="22" rx="3" fill="#21262d" stroke="#30363d"/>
          <text x="600" y="91" fill="#3fb950" font-size="10" font-family="sans-serif">Active ▾</text>
          <!-- Annotations -->
          <line x1="280" y1="98" x2="280" y2="120" stroke="#79c0ff" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="220" y="120" width="120" height="16" rx="8" fill="#1f6feb44"/>
          <text x="280" y="131" fill="#79c0ff" font-size="10" font-family="sans-serif" text-anchor="middle">Mode controls VLANs</text>
          <line x1="500" y1="108" x2="500" y2="138" stroke="#f0b429" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="420" y="138" width="160" height="16" rx="8" fill="#f0b42944"/>
          <text x="500" y="149" fill="#f0b429" font-size="10" font-family="sans-serif" text-anchor="middle">Disabled in Access mode</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Port configuration table. <strong>Mode</strong> controls which VLAN fields are active — Tagged VLANs are disabled in Access mode.</p>
    </div>

    <h5 class="mt-4" id="asset-categories"><i class="fas fa-list"></i> Asset Categories</h5>
    <p>Supported asset types include:</p>
    <div class="row">
        <div class="col-md-6">
            <ul>
                <li>Servers &amp; Virtual Machines</li>
                <li>Network Equipment (switches, routers, firewalls)</li>
                <li>Storage Devices (NAS, SAN)</li>
                <li>Workstations &amp; Laptops</li>
            </ul>
        </div>
        <div class="col-md-6">
            <ul>
                <li>Mobile Devices (phones, tablets)</li>
                <li>Printers &amp; Peripherals</li>
                <li>Security Equipment (cameras, access control)</li>
                <li>Power Distribution (UPS, PDU)</li>
            </ul>
        </div>
    </div>

    <h5 class="mt-4" id="reporting"><i class="fas fa-chart-line"></i> Reporting &amp; Analytics</h5>
    <ul>
        <li><strong>Asset Reports:</strong> Generate reports on inventory, warranties, and costs</li>
        <li><strong>Export Options:</strong> Export data to CSV, PDF, or Excel</li>
        <li><strong>Depreciation Tracking:</strong> Monitor asset value over time</li>
        <li><strong>Warranty Alerts:</strong> Get notified before warranties expire</li>
    </ul>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Asset Management',
        'section_id': 'assets',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Getting Started', 'url_name': 'core:help_getting_started'},
        'next_section': {'title': 'Service Vehicles', 'url_name': 'core:help_vehicles'},
    })


@login_required
def help_vehicles(request):
    """Service vehicles help"""
    toc = [
        {'anchor': 'vehicle-tracking', 'heading': 'Vehicle Tracking'},
        {'anchor': 'insurance', 'heading': 'Insurance & Registration'},
        {'anchor': 'maintenance', 'heading': 'Maintenance Management'},
        {'anchor': 'fuel', 'heading': 'Fuel Tracking'},
        {'anchor': 'damage', 'heading': 'Damage Reporting'},
        {'anchor': 'vehicle-inventory', 'heading': 'Vehicle Inventory'},
        {'anchor': 'assignments', 'heading': 'User Assignments'},
    ]
    content = """
    <h4>Service Vehicle Fleet Management</h4>
    <p class="lead">Comprehensive fleet management for service vehicles with mileage tracking, maintenance scheduling, and inventory management.</p>

    <h5 class="mt-4" id="vehicle-tracking"><i class="fas fa-truck"></i> Vehicle Tracking</h5>
    <ul>
        <li><strong>Vehicle Information:</strong> Track make, model, year, VIN, license plate</li>
        <li><strong>Mileage Tracking:</strong> Automatic odometer updates from fuel logs</li>
        <li><strong>Vehicle Status:</strong> Monitor active, maintenance, or retired status</li>
        <li><strong>Condition Tracking:</strong> Rate condition from excellent to needs repair</li>
        <li><strong>GPS Location:</strong> Store current vehicle coordinates (lat/long)</li>
        <li><strong>User Assignments:</strong> Track who's using each vehicle</li>
    </ul>

    <h5 class="mt-4" id="insurance"><i class="fas fa-shield-alt"></i> Insurance &amp; Registration</h5>
    <ul>
        <li><strong>Insurance Tracking:</strong> Policy number, provider, expiration dates</li>
        <li><strong>Premium Management:</strong> Track insurance costs</li>
        <li><strong>Registration Expiry:</strong> Monitor registration renewal dates</li>
        <li><strong>Expiration Alerts:</strong> Get notified 30 days before expiration</li>
    </ul>

    <h5 class="mt-4" id="maintenance"><i class="fas fa-wrench"></i> Maintenance Management</h5>
    <ul>
        <li><strong>Service History:</strong> Complete maintenance and repair logs</li>
        <li><strong>Scheduled Maintenance:</strong> Oil changes, tire rotations, inspections</li>
        <li><strong>Cost Tracking:</strong> Labor and parts costs for each service</li>
        <li><strong>Next Due:</strong> Track next service by mileage or date</li>
        <li><strong>Overdue Detection:</strong> Automatic alerts for overdue maintenance</li>
        <li><strong>Service Providers:</strong> Record mechanics and service centers</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 285" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Assets &amp; Network, Vehicles, All Vehicles, one vehicle: its service history with an overdue oil change in red.">
        <title>Assets &amp; Network, Vehicles, All Vehicles, one vehicle: its service history with an overdue oil change in red.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="285" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="258" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="285" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="99" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="259" x2="26" y2="259" stroke="#1f2f48"/>
        <circle cx="15" cy="271" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="271" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Assets &amp; Network</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Vehicles</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">All Vehicles</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Van 01</tspan></text>
        <rect x="42" y="48" width="79" height="16" rx="4" fill="#2563eb"/>
        <text x="49" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">All Vehicles</text>
        <rect x="125" y="48" width="90" height="16" rx="4" fill="none"/>
        <text x="132" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Service Alerts</text>
        <rect x="218" y="48" width="106" height="16" rx="4" fill="none"/>
        <text x="225" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Vehicle Inventory</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="220" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Header -->
          <rect width="700" height="36" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect y="18" width="700" height="18" fill="#161b22"/>
          <text x="16" y="22" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">Service History — Van 01 (Ford Transit 2022)</text>
          <rect x="580" y="8" width="106" height="22" rx="4" fill="#1f6feb"/>
          <text x="633" y="23" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">+ Log Service</text>
          <!-- Column headers -->
          <rect y="36" width="700" height="24" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="52" fill="#8b949e" font-size="10" font-family="monospace">Date</text>
          <text x="110" y="52" fill="#8b949e" font-size="10" font-family="monospace">Service Type</text>
          <text x="280" y="52" fill="#8b949e" font-size="10" font-family="monospace">Mileage</text>
          <text x="370" y="52" fill="#8b949e" font-size="10" font-family="monospace">Cost</text>
          <text x="450" y="52" fill="#8b949e" font-size="10" font-family="monospace">Provider</text>
          <text x="590" y="52" fill="#8b949e" font-size="10" font-family="monospace">Next Due</text>
          <!-- Row 1 — overdue -->
          <rect y="60" width="700" height="36" fill="#3a1a1a" stroke="#5a2a2a" stroke-width="0.5"/>
          <text x="16" y="80" fill="#f85149" font-size="11" font-family="sans-serif">Jan 10</text>
          <text x="110" y="80" fill="#e6edf3" font-size="11" font-family="sans-serif">Oil Change</text>
          <text x="280" y="80" fill="#c9d1d9" font-size="11" font-family="monospace">48,320 mi</text>
          <text x="370" y="80" fill="#e6edf3" font-size="11" font-family="sans-serif">$89.00</text>
          <text x="450" y="80" fill="#8b949e" font-size="11" font-family="sans-serif">Quick Lube Plus</text>
          <rect x="586" y="68" width="100" height="18" rx="9" fill="#da363344"/>
          <text x="636" y="81" fill="#f85149" font-size="10" font-family="sans-serif" text-anchor="middle">⚠ Overdue 2k mi</text>
          <!-- Row 2 — ok -->
          <rect y="96" width="700" height="36" fill="#0d1117" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="116" fill="#e6edf3" font-size="11" font-family="sans-serif">Dec 5</text>
          <text x="110" y="116" fill="#e6edf3" font-size="11" font-family="sans-serif">Tire Rotation</text>
          <text x="280" y="116" fill="#c9d1d9" font-size="11" font-family="monospace">46,100 mi</text>
          <text x="370" y="116" fill="#e6edf3" font-size="11" font-family="sans-serif">$45.00</text>
          <text x="450" y="116" fill="#8b949e" font-size="11" font-family="sans-serif">Bob's Garage</text>
          <rect x="590" y="104" width="90" height="18" rx="9" fill="#1a7f3744"/>
          <text x="635" y="117" fill="#3fb950" font-size="10" font-family="sans-serif" text-anchor="middle">Due in 6k mi</text>
          <!-- Row 3 — inspection -->
          <rect y="132" width="700" height="36" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="152" fill="#e6edf3" font-size="11" font-family="sans-serif">Nov 20</text>
          <text x="110" y="152" fill="#e6edf3" font-size="11" font-family="sans-serif">Annual Inspection</text>
          <text x="280" y="152" fill="#c9d1d9" font-size="11" font-family="monospace">44,800 mi</text>
          <text x="370" y="152" fill="#e6edf3" font-size="11" font-family="sans-serif">$210.00</text>
          <text x="450" y="152" fill="#8b949e" font-size="11" font-family="sans-serif">State DMV</text>
          <rect x="590" y="140" width="90" height="18" rx="9" fill="#1a7f3744"/>
          <text x="635" y="153" fill="#3fb950" font-size="10" font-family="sans-serif" text-anchor="middle">Due Nov 2026</text>
          <!-- Total cost summary -->
          <rect y="168" width="700" height="52" fill="#0d1117" stroke="#30363d"/>
          <text x="16" y="190" fill="#8b949e" font-size="10" font-family="sans-serif">Total this year: <tspan fill="#e6edf3">$1,248.00</tspan>   |   Avg cost/service: <tspan fill="#e6edf3">$156.00</tspan>   |   Services logged: <tspan fill="#e6edf3">8</tspan></text>
          <text x="16" y="208" fill="#f85149" font-size="10" font-family="sans-serif">⚠ 1 service overdue — oil change was due at 50,320 mi (current: 52,200 mi)</text>
          <!-- Annotation -->
          <line x1="636" y1="68" x2="636" y2="46" stroke="#f85149" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="576" y="36" width="120" height="0" fill="transparent"/>
        </g>
      </svg>
      <p class="help-screenshot-caption">Maintenance service history log. Overdue services are highlighted in red — the row turns red when mileage or date has passed the scheduled next-due point.</p>
    </div>

    <h5 class="mt-4" id="fuel"><i class="fas fa-gas-pump"></i> Fuel Tracking</h5>
    <ul>
        <li><strong>Fuel Logs:</strong> Record every fill-up with gallons and cost</li>
        <li><strong>MPG Calculation:</strong> Automatic miles-per-gallon tracking</li>
        <li><strong>Cost Analysis:</strong> Track fuel expenses per vehicle</li>
        <li><strong>Station Locations:</strong> Record where fuel was purchased</li>
        <li><strong>Trend Analysis:</strong> Monitor fuel efficiency over time</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 247" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Assets &amp; Network, Vehicles, All Vehicles, one vehicle: fuel figures and an MPG trend over the last eight fill-ups.">
        <title>Assets &amp; Network, Vehicles, All Vehicles, one vehicle: fuel figures and an MPG trend over the last eight fill-ups.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="247" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="220" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="247" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="99" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="221" x2="26" y2="221" stroke="#1f2f48"/>
        <circle cx="15" cy="233" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="233" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Assets &amp; Network</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Vehicles</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">All Vehicles</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Van 01</tspan></text>
        <rect x="42" y="48" width="79" height="16" rx="4" fill="#2563eb"/>
        <text x="49" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">All Vehicles</text>
        <rect x="125" y="48" width="90" height="16" rx="4" fill="none"/>
        <text x="132" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Service Alerts</text>
        <rect x="218" y="48" width="106" height="16" rx="4" fill="none"/>
        <text x="225" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Vehicle Inventory</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="180" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Stat cards row -->
          <rect x="12" y="12" width="155" height="60" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="28" y="32" fill="#8b949e" font-size="10" font-family="sans-serif">Avg MPG (30 days)</text>
          <text x="28" y="58" fill="#3fb950" font-size="26" font-weight="bold" font-family="sans-serif">22.4</text>
          <rect x="180" y="12" width="155" height="60" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="196" y="32" fill="#8b949e" font-size="10" font-family="sans-serif">Fuel Cost (month)</text>
          <text x="196" y="58" fill="#e6edf3" font-size="26" font-weight="bold" font-family="sans-serif">$284</text>
          <rect x="348" y="12" width="155" height="60" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="364" y="32" fill="#8b949e" font-size="10" font-family="sans-serif">Total Gallons</text>
          <text x="364" y="58" fill="#e6edf3" font-size="26" font-weight="bold" font-family="sans-serif">68.2</text>
          <rect x="516" y="12" width="172" height="60" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="532" y="32" fill="#8b949e" font-size="10" font-family="sans-serif">Fill-ups (month)</text>
          <text x="532" y="58" fill="#e6edf3" font-size="26" font-weight="bold" font-family="sans-serif">6</text>
          <!-- MPG trend chart -->
          <rect x="12" y="84" width="676" height="84" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="28" y="100" fill="#8b949e" font-size="10" font-family="sans-serif">MPG Trend (last 8 fill-ups)</text>
          <!-- Chart axes -->
          <line x1="50" y1="106" x2="50" y2="158" stroke="#30363d" stroke-width="1"/>
          <line x1="50" y1="158" x2="670" y2="158" stroke="#30363d" stroke-width="1"/>
          <!-- Y labels -->
          <text x="40" y="115" fill="#8b949e" font-size="8" font-family="monospace" text-anchor="end">25</text>
          <text x="40" y="135" fill="#8b949e" font-size="8" font-family="monospace" text-anchor="end">20</text>
          <text x="40" y="155" fill="#8b949e" font-size="8" font-family="monospace" text-anchor="end">15</text>
          <!-- Data points — MPG values mapped to y: 25mpg=y108, 20mpg=y128, 15mpg=y148 -->
          <!-- x positions: 75, 150, 225, 300, 375, 450, 525, 600 -->
          <polyline points="75,132 150,126 225,136 300,120 375,118 450,124 525,116 600,110"
          fill="none" stroke="#1f6feb" stroke-width="2"/>
          <polyline points="75,132 150,126 225,136 300,120 375,118 450,124 525,116 600,110"
          fill="url(#mpg-fill)" stroke="none" opacity="0.2"/>
          <!-- Data dots -->
          <circle cx="75" cy="132" r="3" fill="#58a6ff"/>
          <circle cx="150" cy="126" r="3" fill="#58a6ff"/>
          <circle cx="225" cy="136" r="3" fill="#58a6ff"/>
          <circle cx="300" cy="120" r="3" fill="#58a6ff"/>
          <circle cx="375" cy="118" r="3" fill="#58a6ff"/>
          <circle cx="450" cy="124" r="3" fill="#58a6ff"/>
          <circle cx="525" cy="116" r="3" fill="#58a6ff"/>
          <circle cx="600" cy="110" r="4" fill="#3fb950" stroke="#56d364" stroke-width="1.5"/>
          <text x="612" y="107" fill="#3fb950" font-size="9" font-family="monospace">22.4</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Fuel tracking dashboard showing average MPG, monthly cost, and an MPG trend chart. MPG is auto-calculated from each fill-up's mileage delta ÷ gallons.</p>
    </div>

    <h5 class="mt-4" id="damage"><i class="fas fa-car-crash"></i> Damage Reporting</h5>
    <ul>
        <li><strong>Incident Reports:</strong> Document damage with photos and descriptions</li>
        <li><strong>Severity Levels:</strong> Minor, moderate, major, or total loss</li>
        <li><strong>Repair Tracking:</strong> Monitor repair status from reported to completed</li>
        <li><strong>Cost Estimates:</strong> Track estimated and actual repair costs</li>
        <li><strong>Insurance Claims:</strong> Claim numbers and payout tracking</li>
        <li><strong>Photo Attachments:</strong> Upload damage photos for documentation</li>
        <li><strong>Side Diagrams:</strong> Click damage areas on the interactive vehicle diagram (driver and passenger sides)</li>
    </ul>

    <h5 class="mt-4" id="vehicle-inventory"><i class="fas fa-boxes"></i> Vehicle Inventory</h5>
    <ul>
        <li><strong>Equipment Tracking:</strong> Cables, connectors, hardware, tools</li>
        <li><strong>Quantity Management:</strong> Track item quantities and units</li>
        <li><strong>Low Stock Alerts:</strong> Get notified when inventory runs low</li>
        <li><strong>Value Tracking:</strong> Monitor total inventory value per vehicle</li>
        <li><strong>Categories:</strong> Organize by cables, tools, hardware, supplies</li>
        <li><strong>Storage Locations:</strong> Note where items are stored in vehicle</li>
    </ul>

    <h5 class="mt-4" id="assignments"><i class="fas fa-user-check"></i> User Assignments</h5>
    <ul>
        <li><strong>Assignment History:</strong> Track who used each vehicle and when</li>
        <li><strong>Mileage Records:</strong> Starting and ending mileage per assignment</li>
        <li><strong>Duration Tracking:</strong> Calculate how long each assignment lasted</li>
        <li><strong>Active Assignments:</strong> See current vehicle assignments</li>
    </ul>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Service Vehicles',
        'section_id': 'vehicles',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Asset Management', 'url_name': 'core:help_assets'},
        'next_section': {'title': 'Password Vault', 'url_name': 'core:help_vault'},
    })


@login_required
def help_vault(request):
    """Password vault help"""
    toc = [
        {'anchor': 'security-features', 'heading': 'Security Features'},
        {'anchor': 'breach-detection', 'heading': 'Breach Detection'},
        {'anchor': 'password-management', 'heading': 'Password Management'},
        {'anchor': 'password-generator', 'heading': 'Password Generator'},
        {'anchor': 'totp', 'heading': 'TOTP / Two-Factor Auth'},
        {'anchor': 'sharing', 'heading': 'Sharing & Collaboration'},
        {'anchor': 'import-export', 'heading': 'Import & Export'},
        {'anchor': 'vault-security', 'heading': 'Vault Security (administrators)'},
    ]
    content = """
    <h4>Password Vault</h4>
    <p class="lead">Store and manage credentials with AES-256-GCM encryption at rest, breach detection, and TOTP support.</p>

    <h5 class="mt-4" id="security-features"><i class="fas fa-lock"></i> Security Features</h5>
    <ul>
        <li><strong>Encryption at rest:</strong> Stored passwords are encrypted with AES-256-GCM, using purpose-specific keys derived (HKDF) from the install's master key (<code>APP_MASTER_KEY</code>); connections use TLS</li>
        <li><strong>Server-side decryption:</strong> The server decrypts a password when an authorized user reveals or copies it. This is not a zero-knowledge design: anyone who controls the server and its master key can decrypt the vault</li>
        <li><strong>Access Control:</strong> Entries belong to a customer; roles need the View passwords permission, and access rules can narrow it further</li>
        <li><strong>Reveal approval and break-glass:</strong> An entry can require an approval before it is revealed; break-glass access is logged and administrators are e-mailed</li>
        <li><strong>Audit Logging:</strong> Every reveal is recorded with user, time and IP address; creates, edits and deletes appear in the audit log</li>
        <li><strong>Key rotation:</strong> The master key can be rotated with <code>python manage.py rotate_encryption_key</code></li>
    </ul>

    <h5 class="mt-4" id="breach-detection"><i class="fas fa-shield-alt"></i> Breach Detection</h5>
    <ul>
        <li><strong>Have I Been Pwned Integration:</strong> Check passwords against known breaches</li>
        <li><strong>Private lookups:</strong> Only the first 5 characters of the password's hash are sent (k-anonymity); the password never leaves your server</li>
        <li><strong>Scheduled Scanning:</strong> A daily scan (Settings &rarr; Scheduler); an entry can also be checked on demand</li>
        <li><strong>Breached badge:</strong> Entries found in a breach are flagged on the entry and in the vault</li>
        <li><strong>Strength rating:</strong> Password strength is rated when you create or edit an entry</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 238" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Knowledge &amp; Vault, Password Vault, Passwords: an entry with a Breached badge, Reveal and Copy buttons and a live TOTP code.">
        <title>Knowledge &amp; Vault, Password Vault, Passwords: an entry with a Breached badge, Reveal and Copy buttons and a live TOTP code.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="238" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="211" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="238" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="131" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="212" x2="26" y2="212" stroke="#1f2f48"/>
        <circle cx="15" cy="224" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="224" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Knowledge &amp; Vault</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Password Vault</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Passwords</tspan></text>
        <rect x="42" y="48" width="63" height="16" rx="4" fill="#2563eb"/>
        <text x="49" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Passwords</text>
        <rect x="109" y="48" width="95" height="16" rx="4" fill="none"/>
        <text x="116" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Reveal Requests</text>
        <rect x="616" y="48" width="76" height="16" rx="4" fill="none" stroke="#2a3443"/>
        <text x="654" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif" text-anchor="middle">⚙ Configure ▾</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="170" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Card -->
          <rect x="12" y="12" width="676" height="146" rx="6" fill="#161b22" stroke="#30363d"/>
          <!-- Title row -->
          <text x="28" y="38" fill="#e6edf3" font-size="14" font-weight="bold" font-family="sans-serif">company-server-root</text>
          <text x="28" y="54" fill="#8b949e" font-size="11" font-family="sans-serif">username: root   |   server.company.com</text>
          <!-- Breach badge -->
          <rect x="500" y="22" width="80" height="20" rx="10" fill="#da363344"/>
          <text x="540" y="36" fill="#f85149" font-size="10" font-family="sans-serif" text-anchor="middle">⚠ Breached</text>
          <!-- Password row -->
          <rect x="28" y="66" width="320" height="28" rx="4" fill="#0d1117" stroke="#30363d"/>
          <text x="44" y="84" fill="#8b949e" font-size="13" font-family="monospace" letter-spacing="4">••••••••••••</text>
          <!-- Reveal button -->
          <rect x="360" y="66" width="80" height="28" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="400" y="84" fill="#79c0ff" font-size="11" font-family="sans-serif" text-anchor="middle">Reveal</text>
          <!-- Copy button -->
          <rect x="452" y="66" width="80" height="28" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="492" y="84" fill="#8b949e" font-size="11" font-family="sans-serif" text-anchor="middle">Copy</text>
          <!-- TOTP -->
          <rect x="28" y="106" width="150" height="28" rx="4" fill="#1f6feb22" stroke="#1f6feb66"/>
          <text x="44" y="124" fill="#79c0ff" font-size="13" font-family="monospace">483 291</text>
          <text x="190" y="124" fill="#8b949e" font-size="10" font-family="sans-serif">expires in 18s</text>
          <!-- Annotations -->
          <line x1="540" y1="42" x2="580" y2="10" stroke="#f85149" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="560" y="1" width="130" height="14" rx="7" fill="#da363344"/>
          <text x="625" y="12" fill="#f85149" font-size="10" font-family="sans-serif" text-anchor="middle">HIBP breach alert</text>
          <line x1="400" y1="66" x2="400" y2="44" stroke="#79c0ff" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="340" y="34" width="120" height="14" rx="7" fill="#1f6feb44"/>
          <text x="400" y="44" fill="#79c0ff" font-size="10" font-family="sans-serif" text-anchor="middle">Reveal shows plaintext</text>
          <line x1="103" y1="134" x2="60" y2="156" stroke="#3fb950" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="10" y="152" width="120" height="14" rx="7" fill="#1a7f3744"/>
          <text x="70" y="163" fill="#3fb950" font-size="10" font-family="sans-serif" text-anchor="middle">Live TOTP counter</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Password entry with breach detection badge, reveal-on-click password, copy button, and live TOTP counter.</p>
    </div>

    <h5 class="mt-4" id="password-management"><i class="fas fa-key"></i> Password Management</h5>
    <ul>
        <li><strong>Organized Storage:</strong> Group passwords by category, client, or service</li>
        <li><strong>Quick Search:</strong> Fast search across all credentials</li>
        <li><strong>Copy Protection:</strong> Secure clipboard with auto-clear</li>
        <li><strong>Show/Hide:</strong> Toggle password visibility</li>
        <li><strong>Notes &amp; URLs:</strong> Store additional context and login URLs</li>
        <li><strong>Tags &amp; Labels:</strong> Organize with custom tags</li>
    </ul>

    <h5 class="mt-4" id="password-generator"><i class="fas fa-random"></i> Password Generator</h5>
    <ul>
        <li><strong>Strong Passwords:</strong> Generate cryptographically secure passwords</li>
        <li><strong>Customizable:</strong> Set length, character types, and complexity</li>
    </ul>

    <h5 class="mt-4" id="totp"><i class="fas fa-mobile-alt"></i> TOTP / Two-Factor Auth</h5>
    <ul>
        <li><strong>TOTP Storage:</strong> Store TOTP secrets alongside credentials</li>
        <li><strong>Live Counter:</strong> View the current 6-digit code with countdown timer</li>
        <li><strong>QR Code Setup:</strong> Scan QR codes directly from authenticator apps</li>
        <li><strong>Browser Extension:</strong> TOTP codes auto-copied during autofill</li>
    </ul>

    <h5 class="mt-4" id="sharing"><i class="fas fa-users"></i> Sharing &amp; Collaboration</h5>
    <ul>
        <li><strong>Shared within the customer:</strong> Staff with the View passwords permission at a customer see its entries</li>
        <li><strong>Access rules:</strong> Narrow which roles or people can see particular entries</li>
        <li><strong>Time-limited reveal approvals:</strong> An approved reveal request is valid for a limited time and used once</li>
        <li><strong>Access history:</strong> The audit log shows who revealed each password</li>
    </ul>

    <h5 class="mt-4" id="import-export"><i class="fas fa-download"></i> Import &amp; Export</h5>
    <ul>
        <li><strong>Import from CSV:</strong> Bulk import passwords from a CSV or spreadsheet (Imports)</li>
        <li><strong>Bitwarden Import:</strong> Import a Bitwarden JSON export (Settings)</li>
        <li><strong>Backups:</strong> Vault entries are included, still encrypted, in the install's backups</li>
    </ul>

    <h5 class="mt-4" id="vault-security"><i class="fas fa-shield-halved"></i> Vault Security (administrators)</h5>
    <p>Optional controls, all off until an administrator turns them on; an upgrade changes nothing. They need the
    Vault security view / admin role permissions (superusers hold both).</p>
    <ul>
        <li><strong>Vault Security dashboard:</strong> Password Vault &rarr; Vault Security shows, as counts and states only, the encryption mode and recovery kit, entries by encryption format, classifications, pending approvals, incidents and detection modes, lockdowns, hardware keys, multi-factor coverage, the audit chain and key rotation jobs</li>
        <li><strong>Setup guide:</strong> from the dashboard, the controls in a safe order (recovery first) compared with a Standard, Enhanced or Maximum Security profile; it links to each page and changes nothing itself</li>
        <li><strong>Root key and recovery kit:</strong> an optional key file outside the database, managed only on the server console (<code>manage.py vault_keys</code>); keep its verified offline recovery kit</li>
        <li><strong>Classifications, approvals and detection:</strong> Standard to Critical policies, two-person approval, grants and checkouts, and suspicious-access rules in monitor or enforce mode</li>
        <li><strong>Emergency lockdown:</strong> refuses vault access on every channel by scope; lifted only on the server console with the recovery code</li>
    </ul>
    <p>The administrator guide with the lockdown, recovery-kit and key-rotation runbooks is <code>docs/VAULT_SECURITY.md</code>.</p>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Password Vault',
        'section_id': 'vault',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Service Vehicles', 'url_name': 'core:help_vehicles'},
        'next_section': {'title': 'Monitoring', 'url_name': 'core:help_monitoring'},
    })


@login_required
def help_monitoring(request):
    """Monitoring help. Kept in step with user-guide/wan-monitoring.md."""
    toc = [
        {'anchor': 'overview', 'heading': 'Overview'},
        {'anchor': 'website-monitors', 'heading': 'Website Monitors'},
        {'anchor': 'alerting', 'heading': 'Alerting'},
        {'anchor': 'ssl-monitoring', 'heading': 'Certificate and Domain Expiry'},
        {'anchor': 'wan-checks', 'heading': 'WAN Connection Checks'},
        {'anchor': 'status-pages', 'heading': 'Status Pages and Incidents'},
    ]
    content = """
    <h4>Website &amp; WAN Monitoring</h4>
    <p class="lead">Checks run from the server outward; nothing is installed on what is being checked.</p>

    <h5 class="mt-4" id="overview"><i class="fas fa-wifi"></i> Overview</h5>
    <ul>
        <li><strong>Website monitors</strong> (<em>Security &amp; Monitoring &rarr; Monitoring &rarr; Website Monitors</em>): an <code>http://</code> or <code>https://</code> URL, checked on a schedule and on <strong>Check Now</strong>, with down and recovery alerts, certificate expiry emails, and a stored check history.</li>
        <li><strong>WAN connection checks</strong> (on a location's WAN connection): pings to the WAN's monitor target at its interval and on <strong>Check Status</strong>, with down and recovery alerts and a stored check history.</li>
        <li>There are no TCP port, DNS or keyword-match checks.</li>
    </ul>

    <h5 class="mt-4" id="website-monitors"><i class="fas fa-globe"></i> Website Monitors</h5>
    <ul>
        <li><strong>Interval:</strong> set per monitor in minutes (default 60). The scheduler looks for due monitors every 5 minutes, so shorter intervals behave like 5.</li>
        <li><strong>The check:</strong> one <code>GET</code> with a 10-second timeout; redirects are not followed.</li>
        <li><strong>Status:</strong> 2xx is <strong>Active</strong>; a redirect is <strong>Warning</strong> (the site answered); any other code, a timeout, a connection error or an invalid certificate is <strong>Down</strong>. An address refused by the outbound-request guard (private networks unless <code>ALLOW_PRIVATE_IP_INTEGRATIONS=True</code>; cloud metadata always) is <strong>Error</strong>, which does not alert.</li>
        <li><strong>Certificates:</strong> for HTTPS the certificate is validated and its issuer, subject, serial, validity dates and TLS version are recorded.</li>
        <li><strong>History and uptime:</strong> every check is kept for 400 days. Uptime is the share of checks that were not Down, shown on status pages (30, 90 and 365 days), in the Monitor Uptime report (30 days) and in compliance evidence packs. A monitor with no checks in a window shows no figure.</li>
    </ul>

    <h5 class="mt-4" id="alerting"><i class="fas fa-bell"></i> Alerting</h5>
    <ul>
        <li><strong>Down:</strong> with <em>Notify on down</em> on, one email after 2 failed checks in a row (setting <code>WEBSITE_DOWN_ALERT_THRESHOLD</code>); further failures send nothing.</li>
        <li><strong>Recovery:</strong> one email on the first successful check after a down alert.</li>
        <li><strong>Recipients:</strong> active superusers and the admins and owners of the monitor's organization. Needs outgoing email under <em>Settings &rarr; Communications &rarr; SMTP / Email</em>.</li>
        <li><strong>Webhooks:</strong> organization webhooks can subscribe to <code>monitor.check_failed</code> (every failed check), <code>monitor.down</code> and <code>monitor.up</code> (once per transition). Plain JSON, signed when the webhook has a secret; no built-in Slack or Teams format.</li>
        <li>There are no escalation policies, alert grouping or per-monitor recipient lists.</li>
    </ul>

    <h5 class="mt-4" id="ssl-monitoring"><i class="fas fa-certificate"></i> Certificate and Domain Expiry</h5>
    <ul>
        <li><strong>Certificates:</strong> a daily job emails once when a certificate enters its warning window (the larger of the monitor's and the global setting) and once more when it expires. A renewed certificate starts over.</li>
        <li><strong>Domains:</strong> there is no WHOIS lookup. Enter domains on <em>Security &amp; Monitoring &rarr; Monitoring &rarr; Expirations</em>; the same daily job emails about them.</li>
    </ul>

    <h5 class="mt-4" id="wan-checks"><i class="fas fa-network-wired"></i> WAN Connection Checks</h5>
    <ul>
        <li>Turn on monitoring for the WAN connection and set a monitor target (IP or hostname).</li>
        <li><strong>Check Status</strong> runs a check immediately. The WAN page shows the last result, failed checks in a row and 30-day uptime; <em>Security &amp; Monitoring &rarr; Monitoring &rarr; WAN Connections</em> lists every monitored WAN.</li>
        <li><strong>Schedule:</strong> each WAN is checked at its own interval (default 5 minutes); the scheduler looks for due WANs every minute. A check sends 3 pings and any answer counts as up.</li>
        <li><strong>Alerts:</strong> after 2 checks in a row with no answer (setting <code>WAN_DOWN_ALERT_THRESHOLD</code>) the WAN is marked Down and one email goes to superusers and the customer's admins and owners; the first answer after that sends one recovery email. Webhooks: <code>wan.check_failed</code>, <code>wan.down</code>, <code>wan.up</code>.</li>
        <li><strong>Paused:</strong> WANs set to Inactive, Planned or Under Maintenance are not checked on the schedule; use Under Maintenance to silence alerts during planned work.</li>
        <li>A check that cannot run (no <code>ping</code> on the server) is a check error: recorded, but not counted as a failure.</li>
    </ul>

    <h5 class="mt-4" id="status-pages"><i class="fas fa-history"></i> Status Pages and Incidents</h5>
    <ul>
        <li>Status pages publish chosen website monitors under audience-friendly names, with current status and uptime.</li>
        <li>Incidents and maintenance windows are posted on a status page by hand, optionally linked to a ticket. Outages do not create incidents, and maintenance windows do not silence monitor alerts.</li>
    </ul>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Website & WAN Monitoring',
        'section_id': 'monitoring',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Password Vault', 'url_name': 'core:help_vault'},
        'next_section': {'title': 'Security', 'url_name': 'core:help_security'},
    })


@login_required
def help_security(request):
    """Security features help"""
    toc = [
        {'anchor': 'vulnerability-scanning', 'heading': 'Vulnerability Scanning'},
        {'anchor': 'authentication', 'heading': 'Authentication & Access Control'},
        {'anchor': 'rbac', 'heading': 'Role-Based Access Control'},
        {'anchor': 'audit-logging', 'heading': 'Audit Logging'},
        {'anchor': 'data-protection', 'heading': 'Data Protection'},
        {'anchor': 'security-alerts', 'heading': 'Security Alerts'},
    ]
    content = """
    <h4>Security Features</h4>
    <p class="lead">Comprehensive security tools including vulnerability scanning, breach detection, and audit logging.</p>

    <h5 class="mt-4" id="vulnerability-scanning"><i class="fas fa-shield-alt"></i> Vulnerability Scanning</h5>
    <ul>
        <li><strong>Python Package Scanner:</strong> Scan Python dependencies for known vulnerabilities</li>
        <li><strong>OS Package Scanner:</strong> Check system packages for security updates</li>
        <li><strong>CVE Database:</strong> Integration with Common Vulnerabilities and Exposures database</li>
        <li><strong>Severity Ratings:</strong> CRITICAL, HIGH, MEDIUM, LOW classifications</li>
        <li><strong>Automated Scans:</strong> Scheduled security checks (hourly, daily, weekly)</li>
        <li><strong>Fix Recommendations:</strong> Suggested remediation actions</li>
        <li><strong>Historical Tracking:</strong> Monitor vulnerability trends over time</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 285" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Administration, Security, Vulnerability Scans: findings by severity with CVE, installed and fixed versions.">
        <title>Administration, Security, Vulnerability Scans: findings by severity with CVE, installed and fixed versions.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="285" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="258" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="285" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="259" x2="26" y2="259" stroke="#1f2f48"/>
        <circle cx="15" cy="271" r="6" fill="#2563eb"/>
        <circle cx="15" cy="271" r="2" fill="#0f1a2b"/>
        <rect x="1" y="264" width="3" height="14" rx="1" fill="#84b4ff"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Administration</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Security</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Vulnerability Scans</tspan></text>
        <rect x="42" y="48" width="62" height="16" rx="4" fill="none" stroke="#2a3443"/>
        <text x="73" y="59" fill="#84b4ff" font-size="9" font-weight="bold" font-family="sans-serif" text-anchor="middle">All settings</text>
        <text x="112" y="59" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Security</text>
        <rect x="158" y="48" width="111" height="16" rx="4" fill="none"/>
        <text x="165" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Security Dashboard</text>
        <rect x="273" y="48" width="106" height="16" rx="4" fill="none"/>
        <text x="280" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Security Settings</text>
        <rect x="383" y="48" width="106" height="16" rx="4" fill="none"/>
        <text x="390" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Security Features</text>
        <rect x="493" y="48" width="117" height="16" rx="4" fill="#2563eb"/>
        <text x="500" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Vulnerability Scans</text>
        <text x="617" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">More ▾</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="220" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Header -->
          <rect width="700" height="36" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect y="18" width="700" height="18" fill="#161b22"/>
          <text x="16" y="25" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">Package Vulnerability Scan — Latest Results</text>
          <rect x="578" y="8" width="108" height="22" rx="4" fill="#1f6feb"/>
          <text x="632" y="23" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Settings</text>
          <!-- Summary row -->
          <rect x="12" y="44" width="90" height="44" rx="4" fill="#3a1a1a" stroke="#f85149"/>
          <text x="57" y="62" fill="#f85149" font-size="20" font-weight="bold" font-family="sans-serif" text-anchor="middle">3</text>
          <text x="57" y="78" fill="#ff7b72" font-size="9" font-family="sans-serif" text-anchor="middle">CRITICAL</text>
          <rect x="112" y="44" width="90" height="44" rx="4" fill="#2d1f00" stroke="#e3b341"/>
          <text x="157" y="62" fill="#e3b341" font-size="20" font-weight="bold" font-family="sans-serif" text-anchor="middle">7</text>
          <text x="157" y="78" fill="#e3b341" font-size="9" font-family="sans-serif" text-anchor="middle">HIGH</text>
          <rect x="212" y="44" width="90" height="44" rx="4" fill="#1a1f2e" stroke="#d29922"/>
          <text x="257" y="62" fill="#d29922" font-size="20" font-weight="bold" font-family="sans-serif" text-anchor="middle">12</text>
          <text x="257" y="78" fill="#d29922" font-size="9" font-family="sans-serif" text-anchor="middle">MEDIUM</text>
          <rect x="312" y="44" width="90" height="44" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="357" y="62" fill="#8b949e" font-size="20" font-weight="bold" font-family="sans-serif" text-anchor="middle">5</text>
          <text x="357" y="78" fill="#8b949e" font-size="9" font-family="sans-serif" text-anchor="middle">LOW</text>
          <!-- Table -->
          <rect y="100" width="700" height="22" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="115" fill="#8b949e" font-size="10" font-family="monospace">Package</text>
          <text x="180" y="115" fill="#8b949e" font-size="10" font-family="monospace">Installed</text>
          <text x="260" y="115" fill="#8b949e" font-size="10" font-family="monospace">CVE</text>
          <text x="380" y="115" fill="#8b949e" font-size="10" font-family="monospace">Severity</text>
          <text x="470" y="115" fill="#8b949e" font-size="10" font-family="monospace">Fix version</text>
          <text x="590" y="115" fill="#8b949e" font-size="10" font-family="monospace">Action</text>
          <!-- Row 1 - critical -->
          <rect y="122" width="700" height="28" fill="#1a0a0a" stroke="#4a1515" stroke-width="0.5"/>
          <text x="16" y="140" fill="#e6edf3" font-size="11" font-family="monospace">cryptography</text>
          <text x="180" y="140" fill="#8b949e" font-size="11" font-family="monospace">41.0.3</text>
          <text x="260" y="140" fill="#58a6ff" font-size="10" font-family="monospace">CVE-2024-0727</text>
          <rect x="378" y="128" width="64" height="16" rx="8" fill="#da3633"/>
          <text x="410" y="140" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">CRITICAL</text>
          <text x="470" y="140" fill="#3fb950" font-size="11" font-family="monospace">42.0.8</text>
          <rect x="590" y="128" width="80" height="16" rx="4" fill="#1f6feb"/>
          <text x="630" y="140" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Auto-fix</text>
          <!-- Row 2 - high -->
          <rect y="150" width="700" height="28" fill="#1a1400" stroke="#3a3000" stroke-width="0.5"/>
          <text x="16" y="168" fill="#e6edf3" font-size="11" font-family="monospace">pillow</text>
          <text x="180" y="168" fill="#8b949e" font-size="11" font-family="monospace">10.0.1</text>
          <text x="260" y="168" fill="#58a6ff" font-size="10" font-family="monospace">CVE-2023-50447</text>
          <rect x="378" y="156" width="44" height="16" rx="8" fill="#9a6700"/>
          <text x="400" y="168" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">HIGH</text>
          <text x="470" y="168" fill="#3fb950" font-size="11" font-family="monospace">10.3.0</text>
          <rect x="590" y="156" width="80" height="16" rx="4" fill="#1f6feb"/>
          <text x="630" y="168" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Auto-fix</text>
          <!-- Row 3 - medium -->
          <rect y="178" width="700" height="28" fill="#0d1117" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="196" fill="#e6edf3" font-size="11" font-family="monospace">django</text>
          <text x="180" y="196" fill="#8b949e" font-size="11" font-family="monospace">4.2.8</text>
          <text x="260" y="196" fill="#58a6ff" font-size="10" font-family="monospace">CVE-2024-27351</text>
          <rect x="378" y="184" width="58" height="16" rx="8" fill="#6e4c00"/>
          <text x="407" y="196" fill="#e3b341" font-size="10" font-family="sans-serif" text-anchor="middle">MEDIUM</text>
          <text x="470" y="196" fill="#3fb950" font-size="11" font-family="monospace">4.2.14</text>
          <rect x="590" y="184" width="80" height="16" rx="4" fill="#1f6feb"/>
          <text x="630" y="196" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Auto-fix</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Vulnerability scanner results showing CVE IDs, severity levels, installed vs safe versions, and one-click auto-fix. Scans run on schedule or on-demand.</p>
    </div>

    <h5 class="mt-4" id="authentication"><i class="fas fa-user-shield"></i> Authentication &amp; Access Control</h5>
    <ul>
        <li><strong>Two-Factor Authentication (2FA):</strong> TOTP-based 2FA with QR code setup</li>
        <li><strong>Azure AD Integration:</strong> Single sign-on with Microsoft Azure AD</li>
        <li><strong>Password Policies:</strong> Enforce strong password requirements</li>
        <li><strong>Session Management:</strong> Automatic timeout and secure session handling</li>
        <li><strong>IP Whitelisting:</strong> Restrict access by IP address</li>
        <li><strong>Failed Login Detection:</strong> Account lockout after repeated failures</li>
    </ul>

    <h5 class="mt-4" id="rbac"><i class="fas fa-user-tag"></i> Role-Based Access Control (RBAC)</h5>
    <ul>
        <li><strong>42 Granular Permissions:</strong> Fine-grained control over features</li>
        <li><strong>Custom Roles:</strong> Create organization-specific roles</li>
        <li><strong>Role Templates:</strong> Owner, Admin, Editor, Read-Only presets</li>
        <li><strong>Permission Inheritance:</strong> Hierarchical role structures</li>
        <li><strong>Organization Scoping:</strong> Isolate data by organization</li>
    </ul>

    <h5 class="mt-4" id="audit-logging"><i class="fas fa-clipboard-list"></i> Audit Logging</h5>
    <ul>
        <li><strong>Comprehensive Logs:</strong> Every action logged with timestamp and user</li>
        <li><strong>Change Tracking:</strong> Before/after values for all modifications</li>
        <li><strong>Search &amp; Filter:</strong> Query logs by user, action, date, or resource</li>
        <li><strong>Export Logs:</strong> Download audit trails for compliance</li>
        <li><strong>Retention Policies:</strong> Configurable log retention periods</li>
        <li><strong>Immutable Records:</strong> Logs cannot be modified or deleted</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 257" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Administration, Users &amp; Access, Audit Log: actions by user with filters; a failed sign-in is highlighted in red.">
        <title>Administration, Users &amp; Access, Audit Log: actions by user with filters; a failed sign-in is highlighted in red.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="257" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="230" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="257" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="231" x2="26" y2="231" stroke="#1f2f48"/>
        <circle cx="15" cy="243" r="6" fill="#2563eb"/>
        <circle cx="15" cy="243" r="2" fill="#0f1a2b"/>
        <rect x="1" y="236" width="3" height="14" rx="1" fill="#84b4ff"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Administration</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Users &amp; Access</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Audit Log</tspan></text>
        <rect x="42" y="48" width="62" height="16" rx="4" fill="none" stroke="#2a3443"/>
        <text x="73" y="59" fill="#84b4ff" font-size="9" font-weight="bold" font-family="sans-serif" text-anchor="middle">All settings</text>
        <text x="112" y="59" fill="#e5e9f0" font-size="9" font-weight="bold" font-family="sans-serif">Users &amp; Access</text>
        <rect x="190" y="48" width="41" height="16" rx="4" fill="none"/>
        <text x="197" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Users</text>
        <rect x="235" y="48" width="52" height="16" rx="4" fill="none"/>
        <text x="242" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Members</text>
        <rect x="290" y="48" width="41" height="16" rx="4" fill="none"/>
        <text x="297" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Roles</text>
        <rect x="335" y="48" width="106" height="16" rx="4" fill="none"/>
        <text x="342" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Access Management</text>
        <rect x="445" y="48" width="63" height="16" rx="4" fill="#2563eb"/>
        <text x="452" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Audit Log</text>
        <text x="516" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">More ▾</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="190" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Header -->
          <rect width="700" height="36" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect y="18" width="700" height="18" fill="#161b22"/>
          <text x="16" y="25" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">Audit Log</text>
          <!-- Filter bar -->
          <rect x="12" y="44" width="140" height="22" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="20" y="59" fill="#8b949e" font-size="10" font-family="sans-serif">All users ▾</text>
          <rect x="162" y="44" width="120" height="22" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="170" y="59" fill="#8b949e" font-size="10" font-family="sans-serif">All actions ▾</text>
          <rect x="292" y="44" width="120" height="22" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="300" y="59" fill="#8b949e" font-size="10" font-family="sans-serif">Last 7 days ▾</text>
          <!-- Column headers -->
          <rect y="74" width="700" height="22" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="89" fill="#8b949e" font-size="10" font-family="monospace">Time</text>
          <text x="110" y="89" fill="#8b949e" font-size="10" font-family="monospace">User</text>
          <text x="210" y="89" fill="#8b949e" font-size="10" font-family="monospace">Action</text>
          <text x="360" y="89" fill="#8b949e" font-size="10" font-family="monospace">Resource</text>
          <text x="530" y="89" fill="#8b949e" font-size="10" font-family="monospace">IP Address</text>
          <!-- Rows -->
          <rect y="96" width="700" height="28" fill="#0d1117" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="114" fill="#8b949e" font-size="10" font-family="monospace">09:42:11</text>
          <text x="110" y="114" fill="#e6edf3" font-size="11" font-family="sans-serif">jsmith</text>
          <rect x="210" y="102" width="84" height="16" rx="8" fill="#1f6feb44"/>
          <text x="252" y="114" fill="#79c0ff" font-size="10" font-family="sans-serif" text-anchor="middle">password.view</text>
          <text x="360" y="114" fill="#c9d1d9" font-size="11" font-family="sans-serif">Vault: github-root</text>
          <text x="530" y="114" fill="#8b949e" font-size="10" font-family="monospace">10.0.1.5</text>
          <rect y="124" width="700" height="28" fill="#161b22" stroke="#21262d" stroke-width="0.5"/>
          <text x="16" y="142" fill="#8b949e" font-size="10" font-family="monospace">09:38:04</text>
          <text x="110" y="142" fill="#e6edf3" font-size="11" font-family="sans-serif">s.lee</text>
          <rect x="210" y="130" width="66" height="16" rx="8" fill="#1a7f3744"/>
          <text x="243" y="142" fill="#3fb950" font-size="10" font-family="sans-serif" text-anchor="middle">asset.create</text>
          <text x="360" y="142" fill="#c9d1d9" font-size="11" font-family="sans-serif">Asset: New NAS Unit</text>
          <text x="530" y="142" fill="#8b949e" font-size="10" font-family="monospace">10.0.1.12</text>
          <rect y="152" width="700" height="28" fill="#1a0d0d" stroke="#4a1515" stroke-width="0.5"/>
          <text x="16" y="170" fill="#8b949e" font-size="10" font-family="monospace">09:31:55</text>
          <text x="110" y="170" fill="#e6edf3" font-size="11" font-family="sans-serif">unknown</text>
          <rect x="210" y="158" width="80" height="16" rx="8" fill="#da363344"/>
          <text x="250" y="170" fill="#f85149" font-size="10" font-family="sans-serif" text-anchor="middle">login.failed</text>
          <text x="360" y="170" fill="#c9d1d9" font-size="11" font-family="sans-serif">User: admin (3rd attempt)</text>
          <text x="530" y="170" fill="#f85149" font-size="10" font-family="monospace">185.234.x.x</text>
          <!-- Annotation -->
          <line x1="290" y1="166" x2="490" y2="66" stroke="#f85149" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="430" y="48" width="140" height="16" rx="8" fill="#da363344"/>
          <text x="500" y="60" fill="#f85149" font-size="10" font-family="sans-serif" text-anchor="middle">Failed logins highlighted</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Audit log showing every user action with timestamp, action type color-coded by category, resource affected, and source IP. Failed logins are highlighted in red.</p>
    </div>

    <h5 class="mt-4" id="data-protection"><i class="fas fa-lock"></i> Data Protection</h5>
    <ul>
        <li><strong>Encryption at Rest:</strong> Database encryption for sensitive data</li>
        <li><strong>Encryption in Transit:</strong> TLS 1.2+ for all connections</li>
        <li><strong>Secure File Storage:</strong> Encrypted file attachments</li>
        <li><strong>Backup Encryption:</strong> Encrypted database backups</li>
        <li><strong>GDPR Compliance:</strong> Data privacy and right-to-delete support</li>
    </ul>

    <h5 class="mt-4" id="security-alerts"><i class="fas fa-bell"></i> Security Alerts</h5>
    <ul>
        <li><strong>Vulnerability Alerts:</strong> Notify when new CVEs discovered</li>
        <li><strong>Breach Notifications:</strong> Alert when passwords found in breaches</li>
        <li><strong>Failed Login Alerts:</strong> Suspicious authentication attempts</li>
        <li><strong>Permission Changes:</strong> Notify on role or access modifications</li>
        <li><strong>Certificate Expiration:</strong> Warn before SSL certificates expire</li>
    </ul>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Security',
        'section_id': 'security',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Monitoring', 'url_name': 'core:help_monitoring'},
        'next_section': {'title': 'Reports & Dashboards', 'url_name': 'core:help_reports'},
    })


@login_required
def help_api(request):
    """API documentation"""
    toc = [
        {'anchor': 'api-overview', 'heading': 'API Overview'},
        {'anchor': 'authentication', 'heading': 'API Keys'},
        {'anchor': 'rest-api', 'heading': 'REST API'},
        {'anchor': 'graphql', 'heading': 'GraphQL'},
        {'anchor': 'webhooks', 'heading': 'Webhooks'},
        {'anchor': 'filtering', 'heading': 'Filtering & Pagination'},
    ]
    content = """
    <h4>API &amp; Integrations</h4>
    <p class="lead">A JSON REST API, an optional GraphQL endpoint, and outgoing webhooks.</p>

    <h5 class="mt-4" id="api-overview"><i class="fas fa-plug"></i> API Overview</h5>
    <ul>
        <li><strong>Base URL:</strong> <code>/api/</code>, JSON only (the browsable HTML view is on only with <code>DEBUG</code>).</li>
        <li><strong>Authentication:</strong> an API key as a Bearer token, or your signed-in session.</li>
        <li><strong>Pagination:</strong> 50 results per page.</li>
        <li><strong>Rate limit:</strong> 1,000 requests per hour per user, across all of that user's keys.</li>
        <li><strong>Permissions:</strong> the same role permissions as the web app, per customer, for reading, creating, editing, deleting, publishing and revealing.</li>
    </ul>

    <h5 class="mt-4" id="authentication"><i class="fas fa-key"></i> API Keys</h5>
    <p>Create keys at <strong>Settings &rarr; Users &amp; Access &rarr; Access Management &rarr; API Keys</strong> (superusers), or go to <code>/api/keys/</code>. The key is shown once. Send it in every request:</p>
    <div class="card mt-2 mb-3">
        <div class="card-body bg-dark">
            <code class="text-info">Authorization: Bearer cst_live_YOUR_KEY_HERE</code>
        </div>
    </div>
    <p>The <strong>permission level</strong> caps what a key can do, and a key never does more than your own role allows:</p>
    <ul>
        <li><strong>Read-Only</strong> &mdash; read only; no changes and no password, OTP or license-key reveals.</li>
        <li><strong>Editor</strong> &mdash; create, edit and reveal; no deleting and no publishing documents.</li>
        <li><strong>Admin / Owner</strong> &mdash; everything your role allows.</li>
    </ul>
    <p>The <strong>organization scope</strong> is the key's own organization, that organization and its sub-locations, or every customer you can reach. The browser extension uses an API key too, and needs Editor or higher to fill in passwords.</p>

    <h5 class="mt-4" id="rest-api"><i class="fas fa-exchange-alt"></i> REST API</h5>
    <table class="table table-sm mt-3">
        <thead><tr><th>Resource</th><th>Endpoint</th><th>Methods</th></tr></thead>
        <tbody>
            <tr><td>Assets</td><td><code>/api/assets/</code></td><td>GET, POST, PUT, PATCH, DELETE</td></tr>
            <tr><td>Contacts</td><td><code>/api/contacts/</code></td><td>GET, POST, PUT, PATCH, DELETE</td></tr>
            <tr><td>Documents</td><td><code>/api/documents/</code></td><td>GET, POST, PUT, PATCH, DELETE; <code>POST {id}/publish/</code>, <code>POST {id}/archive/</code></td></tr>
            <tr><td>Passwords</td><td><code>/api/passwords/</code></td><td>GET, POST, PUT, PATCH, DELETE; <code>?reveal=true</code>, <code>POST {id}/reveal/</code>, <code>GET {id}/otp/</code></td></tr>
            <tr><td>Tags</td><td><code>/api/tags/</code></td><td>GET; writes for superusers</td></tr>
            <tr><td>Organizations</td><td><code>/api/organizations/</code></td><td>GET</td></tr>
            <tr><td>Customer 360 records (MSP staff)</td><td><code>/api/customer360/&lt;records&gt;/</code></td><td>GET (list and detail; vault references by title only, never secrets)</td></tr>
        </tbody>
    </table>
    <p>Other modules (monitors, WAN connections, locations, tickets) have no REST endpoints.</p>

    <pre class="bg-dark p-3 rounded mt-3"><code class="text-light">curl -s https://your-server/api/assets/ \\
  -H "Authorization: Bearer cst_live_xxxxx" \\
  | python3 -m json.tool</code></pre>

    <h5 class="mt-4" id="graphql"><i class="fas fa-diagram-project"></i> GraphQL</h5>
    <p>When the optional <code>graphene-django</code> package is installed, <code>/api/v2/graphql/</code> answers queries for organizations, assets, passwords (no secrets), documents, diagrams, locations, website monitors and expirations, plus a few asset and document mutations. It uses your signed-in session and CSRF token; API keys are not accepted there. Drafts and documents pending review are returned only to users who can edit them, and a document created without the publish permission is saved as a draft.</p>

    <h5 class="mt-4" id="webhooks"><i class="fas fa-bell"></i> Webhooks</h5>
    <p>Configure webhooks at <strong>Settings &rarr; Integrations &rarr; Webhooks &rarr; Create Webhook</strong>.</p>
    <p>Supported events (fired from web, REST API, mobile and sync jobs alike):</p>
    <ul>
        <li><code>asset.created</code> / <code>asset.updated</code> / <code>asset.deleted</code></li>
        <li><code>document.created</code> / <code>document.updated</code> / <code>document.deleted</code></li>
        <li><code>password.created</code> / <code>password.updated</code> / <code>password.deleted</code> / <code>password.accessed</code> &mdash; metadata only, never the secret</li>
        <li><code>location.created</code> / <code>location.updated</code> / <code>location.deleted</code></li>
        <li><code>organization.updated</code></li>
        <li><code>user.login</code> / <code>user.logout</code> / <code>user.login_failed</code> / <code>user.password_changed</code> &mdash; customer users only, sent to the organizations they belong to (MSP staff activity is never sent)</li>
        <li><code>monitor.down</code> / <code>monitor.up</code> / <code>monitor.check_failed</code></li>
        <li><code>wan.down</code> / <code>wan.up</code> / <code>wan.check_failed</code></li>
        <li><code>workflow.started</code> / <code>workflow.completed</code> / <code>workflow.failed</code></li>
        <li><code>integration.synced</code> / <code>integration.failed</code></li>
        <li><code>connected_app.status_changed</code> &mdash; a Connected Application changed status (Degraded, Offline, Security Blocked, recovered); sent to the organization chosen under that connection's Alerts. Name, status and failure code only</li>
    </ul>
    <p>Each POST body is <code>{"event", "timestamp", "organization", "webhook_id", "data"}</code>. When a secret is set, the raw body is signed with HMAC-SHA256 in the <code>X-Webhook-Signature</code> header (<code>sha256=&lt;hex&gt;</code>). Deliveries are sent after the change is saved and are logged under the webhook's delivery history. Use <strong>Test</strong> on a webhook to send a sample payload.</p>

    <h5 class="mt-4" id="filtering"><i class="fas fa-filter"></i> Filtering &amp; Pagination</h5>
    <ul>
        <li><strong>Filter:</strong> <code>?asset_type=server</code>, <code>?needs_reorder=true</code> (fields vary by endpoint)</li>
        <li><strong>Search:</strong> <code>?search=server</code></li>
        <li><strong>Ordering:</strong> <code>?ordering=-created_at</code></li>
        <li><strong>Pages:</strong> <code>?page=2</code> (50 per page)</li>
        <li><strong>Customer:</strong> <code>?organization=&lt;id or slug&gt;</code>, or <code>?organization=all</code> for every customer in the key's scope</li>
    </ul>
    <p>The <a href="https://github.com/agit8or1/clientst0r/blob/main/user-guide/api.md">API guide</a> lists every filter, search field and ordering field.</p>
    """
    return render(request, 'core/help/section.html', {
        'title': 'API & Integrations',
        'section_id': 'api',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Locations & WAN', 'url_name': 'core:help_locations'},
        'next_section': None,
    })


@login_required
def help_reports(request):
    """Reports & Dashboards help"""
    toc = [
        {'anchor': 'report-templates', 'heading': 'Report Templates'},
        {'anchor': 'scheduled-reports', 'heading': 'Scheduled Reports'},
        {'anchor': 'psa-reports', 'heading': 'Service Desk and Finance Reports'},
        {'anchor': 'dashboards', 'heading': 'Dashboards & Wallboards'},
        {'anchor': 'saved-queries', 'heading': 'Saved Queries'},
    ]
    content = """
    <h4>Reports &amp; Dashboards</h4>
    <p class="lead">Per-customer reports you can generate or schedule, PSA and finance reports across customers, dashboards, wallboards and saved queries. Find them in the sidebar under <em>Reports</em>.</p>
    <div class="alert alert-info">Reports are for MSP staff only: most of them cover every customer, so customer users can't open them.</div>

    <h5 class="mt-4" id="report-templates"><i class="fas fa-file-lines"></i> Report Templates</h5>
    <p>A report template is a named report type. Generating it produces a file for the customer selected in the organization switcher, as <strong>PDF</strong>, <strong>CSV</strong> or <strong>JSON</strong>. The built-in templates:</p>
    <ul>
        <li><strong>Asset Summary</strong> &mdash; totals, recently added, needing reorder, warranty expired, by type</li>
        <li><strong>Asset Lifecycle</strong> &mdash; assets by age</li>
        <li><strong>Password Security Audit</strong> &mdash; shared entries: totals, TOTP use, recently updated, expired and expiring, by type and folder</li>
        <li><strong>Document Usage</strong> &mdash; totals, archived, recently created, by category and type</li>
        <li><strong>Monitor Uptime</strong> &mdash; 30-day uptime per website monitor and monitored WAN connection</li>
        <li><strong>Expiration Forecast</strong> &mdash; tracked expirations by due date and type</li>
        <li><strong>User Activity</strong> &mdash; audit-log events by action and by user, failed sign-ins, last 30 days</li>
        <li><strong>Organization Metrics</strong> &mdash; members, assets, vault entries, documents, monitors</li>
    </ul>
    <p>The PDF is a plain text document of the report data, suited to attachments and audit trails; CSV and JSON carry the same data. Add your own template at <em>Reports &rarr; Generate Reports &rarr; Create Template</em>; staff can make one global.</p>

    <h5 class="mt-4" id="scheduled-reports"><i class="fas fa-calendar-check"></i> Scheduled Reports</h5>
    <p>A schedule runs a template daily, weekly, monthly (every 30 days) or quarterly (every 90 days) for the selected customer, in the format you choose. The scheduler's <strong>Scheduled Reports</strong> task checks every 15 minutes. Each report is saved under <em>Reports &rarr; Report History</em>; with an email delivery option, each recipient gets their own copy as an attachment through the SMTP settings in <em>Settings &rarr; Communications &rarr; SMTP / Email</em>. <strong>Download Only</strong> saves the report without emailing it. If an email can't be sent, the report notes why and the schedule still moves on.</p>

    <h5 class="mt-4" id="psa-reports"><i class="fas fa-chart-line"></i> Service Desk and Finance Reports</h5>
    <p>The Reports home links to reports across all customers: ticket, SLA and response-time reports; profitability by client, tech, contract and project; revenue leakage and margins; agreement, billing, accounting and bank reconciliation; AR aging and MRR forecast; KPIs, trends and the executive scorecard; procurement and software compliance. Money reports need <strong>View financial reports</strong>; labour cost and margin (profitability, margin analytics, effective rate, contract and project margin) also need <strong>view_profitability</strong>, which is for MSP staff only. Profitability pages are an operational estimate, not your accounting P&amp;L: each hour is costed at the technician's cost rate on the day of the work, hours without a rate are shown as unknown and the page is marked <strong>Incomplete</strong> rather than costed at an assumed rate. SLA reports need <strong>View SLA reports</strong>. Most offer a date range and CSV export.</p>

    <h5 class="mt-4" id="dashboards"><i class="fas fa-table-cells"></i> Dashboards &amp; Wallboards</h5>
    <p>Dashboards are pages of widgets; each widget shows one data source as a metric, table or chart: open and overdue tickets, revenue and unbilled hours, at-risk clients, monitors down, SSL certificates, domains and warranties expiring soon, security alerts, failed logins and vault activity, and more. Wallboards are full-screen boards with the same widgets for a NOC or office TV. They can start from a template, refresh on their own interval, and rotate between boards.</p>

    <h5 class="mt-4" id="saved-queries"><i class="fas fa-magnifying-glass"></i> Saved Queries</h5>
    <p>Filter, pick columns and sort tickets, assets, vault entries (no secrets), invoices or time entries, then save the query to run again or export as CSV. A query can be limited to one customer and shared with its members. Vault queries only list shared entries you may view and your own personal entries.</p>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Reports & Dashboards',
        'section_id': 'reports',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Security', 'url_name': 'core:help_security'},
        'next_section': {'title': 'Workflows', 'url_name': 'core:help_workflows'},
    })


@login_required
def help_workflows(request):
    """Workflows / Processes help"""
    toc = [
        {'anchor': 'processes', 'heading': 'Processes'},
        {'anchor': 'executing', 'heading': 'Executing a Process'},
        {'anchor': 'global-processes', 'heading': 'Global Processes'},
    ]
    content = """
    <h4>Workflows</h4>
    <p class="lead">Define and execute step-by-step checklists for repeatable IT tasks — onboarding, offboarding, maintenance, incident response, and more.</p>

    <div class="alert alert-info mb-4">
        <i class="fas fa-info-circle"></i> <strong>Terminology:</strong>
        A <strong>Process</strong> is a reusable workflow template.
        An <strong>Execution</strong> is a live running instance of that process for a specific task or client.
    </div>

    <h5 class="mt-4" id="processes"><i class="fas fa-sitemap"></i> Processes</h5>
    <p>Each process defines the ordered steps required to complete a task:</p>
    <div class="table-responsive mt-2">
        <table class="table table-sm table-bordered">
            <thead><tr><th>Field</th><th>Description</th></tr></thead>
            <tbody>
                <tr><td><strong>Name</strong></td><td>e.g., "Employee Onboarding", "Network Device Replacement"</td></tr>
                <tr><td><strong>Category</strong></td><td>Onboarding / Offboarding / Maintenance / Incident / etc.</td></tr>
                <tr><td><strong>Stages</strong></td><td>Ordered list of steps — each with title, instructions, and checklist items</td></tr>
                <tr><td><strong>Organization</strong></td><td>Scoped to one org, or Global (shared across all)</td></tr>
            </tbody>
        </table>
    </div>
    <p>Stages can be drag-reordered and each stage can have:</p>
    <ul>
        <li>Detailed instructions for the person completing the step</li>
        <li>Sub-tasks (checklist items) within the stage</li>
        <li>An assigned role (who is responsible)</li>
        <li>A required flag (must complete before moving on)</li>
    </ul>
    <p>Manage processes at <em>Service Desk → Workflows → Runbooks</em>.</p>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 322" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Service Desk, Workflows, Runbooks: a running Employee Onboarding process with two stages done, one active and one pending.">
        <title>Service Desk, Workflows, Runbooks: a running Employee Onboarding process with two stages done, one active and one pending.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="322" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="295" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="322" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="67" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="296" x2="26" y2="296" stroke="#1f2f48"/>
        <circle cx="15" cy="308" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="308" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Service Desk</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Workflows</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Runbooks</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Employee Onboarding</tspan></text>
        <rect x="42" y="48" width="57" height="16" rx="4" fill="#2563eb"/>
        <text x="49" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Runbooks</text>
        <rect x="103" y="48" width="111" height="16" rx="4" fill="none"/>
        <text x="110" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Workflow Dashboard</text>
        <rect x="218" y="48" width="106" height="16" rx="4" fill="none"/>
        <text x="225" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Support Workflows</text>
        <rect x="328" y="48" width="63" height="16" rx="4" fill="none"/>
        <text x="335" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Templates</text>
        <rect x="395" y="48" width="73" height="16" rx="4" fill="none"/>
        <text x="402" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Suggestions</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="260" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Header -->
          <rect width="700" height="40" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect y="20" width="700" height="20" fill="#161b22"/>
          <text x="16" y="26" fill="#e6edf3" font-size="13" font-weight="bold" font-family="sans-serif">Employee Onboarding</text>
          <rect x="560" y="10" width="126" height="22" rx="4" fill="#1f6feb"/>
          <text x="623" y="25" fill="#fff" font-size="11" font-family="sans-serif" text-anchor="middle">▶ Execute Process</text>
          <!-- Progress bar -->
          <text x="16" y="58" fill="#8b949e" font-size="10" font-family="sans-serif">Progress: 3 / 6 stages complete</text>
          <rect x="16" y="62" width="668" height="8" rx="4" fill="#21262d"/>
          <rect x="16" y="62" width="334" height="8" rx="4" fill="#1f6feb"/>
          <!-- Stage 1 - complete -->
          <rect x="12" y="82" width="676" height="44" rx="4" fill="#161b22" stroke="#30363d"/>
          <rect x="12" y="82" width="4" height="44" rx="2" fill="#3fb950"/>
          <circle cx="34" cy="104" r="10" fill="#1a7f37" stroke="#3fb950"/>
          <text x="34" y="108" fill="#fff" font-size="12" font-family="sans-serif" text-anchor="middle">✓</text>
          <text x="54" y="99" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">1. Create AD Account</text>
          <text x="54" y="115" fill="#3fb950" font-size="10" font-family="sans-serif">Completed by j.admin · 9:02 AM</text>
          <text x="580" y="108" fill="#3d444d" font-size="10" font-family="sans-serif">IT Admin</text>
          <!-- Stage 2 - complete -->
          <rect x="12" y="132" width="676" height="44" rx="4" fill="#161b22" stroke="#30363d"/>
          <rect x="12" y="132" width="4" height="44" rx="2" fill="#3fb950"/>
          <circle cx="34" cy="154" r="10" fill="#1a7f37" stroke="#3fb950"/>
          <text x="34" y="158" fill="#fff" font-size="12" font-family="sans-serif" text-anchor="middle">✓</text>
          <text x="54" y="149" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">2. Provision Laptop</text>
          <text x="54" y="165" fill="#3fb950" font-size="10" font-family="sans-serif">Completed by j.admin · 10:45 AM</text>
          <text x="580" y="158" fill="#3d444d" font-size="10" font-family="sans-serif">IT Admin</text>
          <!-- Stage 3 - in progress -->
          <rect x="12" y="182" width="676" height="44" rx="4" fill="#1f3a5f" stroke="#1f6feb"/>
          <rect x="12" y="182" width="4" height="44" rx="2" fill="#1f6feb"/>
          <circle cx="34" cy="204" r="10" fill="#1f6feb" stroke="#58a6ff"/>
          <text x="34" y="208" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">3</text>
          <text x="54" y="199" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">3. Set Up Email &amp; Teams</text>
          <text x="54" y="215" fill="#79c0ff" font-size="10" font-family="sans-serif">In Progress — assigned to s.helpdesk</text>
          <rect x="580" y="193" width="96" height="18" rx="4" fill="#1f6feb"/>
          <text x="628" y="206" fill="#fff" font-size="10" font-family="sans-serif" text-anchor="middle">Mark Complete</text>
          <!-- Stage 4 - pending -->
          <rect x="12" y="232" width="676" height="20" rx="4" fill="#0d1117" stroke="#21262d" stroke-width="0.5" opacity="0.7"/>
          <circle cx="34" cy="242" r="8" fill="#21262d" stroke="#30363d"/>
          <text x="34" y="246" fill="#3d444d" font-size="9" font-family="sans-serif" text-anchor="middle">4</text>
          <text x="54" y="246" fill="#6e7681" font-size="11" font-family="sans-serif">4. Security Training (pending)</text>
          <!-- Annotation -->
          <line x1="628" y1="182" x2="660" y2="162" stroke="#79c0ff" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="620" y="150" width="72" height="14" rx="7" fill="#1f6feb44"/>
          <text x="656" y="161" fill="#79c0ff" font-size="9" font-family="sans-serif" text-anchor="middle">Active stage</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Process execution view. Green stages are complete (logged with timestamp and user), the blue stage is active, and grey stages are pending. Click <strong>Mark Complete</strong> to advance.</p>
    </div>

    <h5 class="mt-4" id="executing"><i class="fas fa-play-circle"></i> Executing a Process</h5>
    <ol>
        <li>Open a process from the library and click <strong>Execute</strong></li>
        <li>Fill in execution metadata: assigned user, target client, due date</li>
        <li>Work through each stage — check off items as completed</li>
        <li>Add notes per stage as needed</li>
        <li>Process is marked complete when all required stages are done</li>
    </ol>
    <p><strong>Execution tracking:</strong></p>
    <ul>
        <li><strong>Progress bar</strong> — shows % of stages completed</li>
        <li><strong>Audit trail</strong> — every stage completion logged with timestamp and user</li>
        <li><strong>Reassignment</strong> — assign individual stages to specific users</li>
        <li><strong>Due dates</strong> — overall and per-stage deadlines</li>
    </ul>
    <p>View all active and completed executions with <em>View All Executions</em> on <em>Service Desk → Workflows → Runbooks</em>.</p>

    <h5 class="mt-4" id="global-processes"><i class="fas fa-globe"></i> Global Processes</h5>
    <p><strong>Global Processes</strong> are available across all organizations — ideal for standardized IT procedures:</p>
    <ul>
        <li>Only <strong>superusers/staff</strong> can create global processes</li>
        <li>Global processes appear in every organization's process library</li>
        <li>Organizations can <strong>copy</strong> a global process to customize it</li>
    </ul>
    <p>Examples: Employee Onboarding Checklist, New Client Onboarding, Security Incident Response, Quarterly Review.</p>
    <p>Manage global processes from <em>Processes → Global Workflows</em>, or at <code>/processes/global/</code> (superusers only).</p>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Workflows',
        'section_id': 'workflows',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Reports & Dashboards', 'url_name': 'core:help_reports'},
        'next_section': {'title': 'Documentation & KB', 'url_name': 'core:help_documentation'},
    })


@login_required
def help_documentation(request):
    """Documentation & Knowledge Base help"""
    toc = [
        {'anchor': 'documents', 'heading': 'Documents'},
        {'anchor': 'templates', 'heading': 'Document Templates'},
        {'anchor': 'knowledge-base', 'heading': 'Knowledge Base'},
        {'anchor': 'diagrams', 'heading': 'Network Diagrams'},
        {'anchor': 'ai-assistant', 'heading': 'AI Writing Assistant'},
    ]
    content = """
    <h4>Documentation &amp; Knowledge Base</h4>
    <p class="lead">Create, organize, and share technical documentation, runbooks, knowledge base articles, and network diagrams — with WYSIWYG or Markdown editors.</p>

    <h5 class="mt-4" id="documents"><i class="fas fa-file-alt"></i> Documents</h5>
    <p>Documents are rich-content pages scoped to your organization. Navigate to <em>Knowledge &amp; Vault → Documentation</em> to create and manage them.</p>
    <div class="table-responsive mt-2">
        <table class="table table-sm table-bordered">
            <thead><tr><th>Field</th><th>Description</th></tr></thead>
            <tbody>
                <tr><td><strong>Title</strong></td><td>Document name</td></tr>
                <tr><td><strong>Editor</strong></td><td>WYSIWYG (Quill) for formatted content, or Markdown for technical runbooks</td></tr>
                <tr><td><strong>Category</strong></td><td>Organize into folders/categories (up to 3 levels deep)</td></tr>
                <tr><td><strong>Tags</strong></td><td>Free-form labels for filtering and search</td></tr>
            </tbody>
        </table>
    </div>
    <p>Upload existing files (PDF, DOCX, images) with <em>Upload files</em> on <em>Knowledge &amp; Vault → Documentation</em>. Files are served through authenticated views only.</p>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 304" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Knowledge &amp; Vault, Documentation, Documents: a runbook open beside its categories and tags.">
        <title>Knowledge &amp; Vault, Documentation, Documents: a runbook open beside its categories and tags.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="304" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="277" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="304" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="131" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="278" x2="26" y2="278" stroke="#1f2f48"/>
        <circle cx="15" cy="290" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="290" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Knowledge &amp; Vault</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Documentation</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Documents</tspan></text>
        <rect x="42" y="48" width="63" height="16" rx="4" fill="#2563eb"/>
        <text x="49" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Documents</text>
        <rect x="109" y="48" width="100" height="16" rx="4" fill="none"/>
        <text x="116" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Office Templates</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="240" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <!-- Sidebar -->
          <rect width="180" height="240" rx="6" fill="#161b22" stroke="#30363d"/>
          <rect width="180" height="184" y="56" fill="#161b22"/>
          <text x="14" y="24" fill="#8b949e" font-size="10" font-family="sans-serif">CATEGORIES</text>
          <text x="14" y="46" fill="#c9d1d9" font-size="11" font-family="sans-serif">Network</text>
          <text x="14" y="66" fill="#c9d1d9" font-size="11" font-family="sans-serif">Runbooks</text>
          <rect x="10" y="72" width="160" height="20" rx="4" fill="#1f6feb22"/>
          <text x="22" y="86" fill="#58a6ff" font-size="11" font-family="sans-serif">Outage Runbook</text>
          <text x="14" y="106" fill="#c9d1d9" font-size="11" font-family="sans-serif">Client Reports</text>
          <text x="14" y="126" fill="#c9d1d9" font-size="11" font-family="sans-serif">Change Requests</text>
          <text x="14" y="156" fill="#8b949e" font-size="10" font-family="sans-serif">TAGS</text>
          <rect x="14" y="164" width="48" height="16" rx="8" fill="#1f6feb33" stroke="#1f6feb66"/>
          <text x="38" y="176" fill="#79c0ff" font-size="9" font-family="sans-serif" text-anchor="middle">network</text>
          <rect x="68" y="164" width="52" height="16" rx="8" fill="#3fb95033" stroke="#3fb95066"/>
          <text x="94" y="176" fill="#3fb950" font-size="9" font-family="sans-serif" text-anchor="middle">runbook</text>
          <rect x="126" y="164" width="44" height="16" rx="8" fill="#d2992233" stroke="#d2992266"/>
          <text x="148" y="176" fill="#d29922" font-size="9" font-family="sans-serif" text-anchor="middle">urgent</text>
          <!-- Main doc view -->
          <rect x="188" y="10" width="500" height="220" rx="4" fill="#0d1117" stroke="#21262d"/>
          <text x="204" y="34" fill="#e6edf3" font-size="16" font-weight="bold" font-family="sans-serif">Network Outage Runbook</text>
          <text x="204" y="52" fill="#3d444d" font-size="10" font-family="sans-serif">Last edited by j.admin · 2 days ago · Tags: network, runbook, urgent</text>
          <line x1="204" y1="60" x2="680" y2="60" stroke="#21262d"/>
          <!-- Doc content -->
          <text x="204" y="80" fill="#8b949e" font-size="11" font-weight="bold" font-family="sans-serif">## 1. Immediate Response</text>
          <text x="204" y="98" fill="#c9d1d9" font-size="10" font-family="sans-serif">1. Check WAN monitor dashboard for affected circuits</text>
          <text x="204" y="114" fill="#c9d1d9" font-size="10" font-family="sans-serif">2. Ping default gateway from affected site</text>
          <text x="204" y="130" fill="#c9d1d9" font-size="10" font-family="sans-serif">3. Contact ISP: 1-800-XXX-XXXX · Circuit ID: XXXX-XXXX</text>
          <text x="204" y="156" fill="#8b949e" font-size="11" font-weight="bold" font-family="sans-serif">## 2. Escalation Path</text>
          <text x="204" y="174" fill="#c9d1d9" font-size="10" font-family="sans-serif">Network Engineer → IT Manager → CTO</text>
          <!-- Code block -->
          <rect x="204" y="186" width="460" height="32" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="216" y="202" fill="#79c0ff" font-size="10" font-family="monospace">ping 8.8.8.8 -c 4  # test external connectivity</text>
          <!-- Annotation -->
          <line x1="613" y1="30" x2="590" y2="60" stroke="#f0b429" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="548" y="16" width="130" height="14" rx="7" fill="#f0b42944"/>
          <text x="613" y="27" fill="#f0b429" font-size="10" font-family="sans-serif" text-anchor="middle">Markdown or WYSIWYG</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Document view with category sidebar. Runbooks use Markdown for code snippets and structured steps. Tags are shown as color-coded chips for quick filtering.</p>
    </div>

    <h5 class="mt-4" id="templates"><i class="fas fa-copy"></i> Document Templates</h5>
    <p>Templates are reusable document skeletons — create once, generate new documents instantly:</p>
    <ul>
        <li><strong>Runbooks</strong> — "Network Outage Runbook" starter with standard sections</li>
        <li><strong>Client reports</strong> — "Monthly IT Summary" with placeholder fields</li>
        <li><strong>Onboarding docs</strong> — "New Employee IT Setup" checklist</li>
        <li><strong>Change requests</strong> — structured change request form</li>
    </ul>
    <p>Templates support the same WYSIWYG and Markdown editors as documents. Manage at <em>Knowledge &amp; Vault → Documentation → Organize → Templates</em>.</p>

    <h5 class="mt-4" id="knowledge-base"><i class="fas fa-book"></i> Knowledge Base</h5>
    <p>The Knowledge Base is a searchable article library for reference material within your organization:</p>
    <ul>
        <li><strong>URL slugs</strong> — human-readable URLs (<code>/docs/kb/my-article/</code>)</li>
        <li><strong>Categories</strong> — organize articles by topic</li>
        <li><strong>Search</strong> — full-text search across all KB articles</li>
        <li><strong>Edit history</strong> — versioned changes for all articles</li>
        <li><strong>Global KB</strong> — superusers can publish articles visible across all organizations (company-wide policies, SOPs)</li>
    </ul>

    <h5 class="mt-4" id="diagrams"><i class="fas fa-project-diagram"></i> Network Diagrams</h5>
    <p>Create interactive network topology diagrams with a drag-and-drop canvas at <em>Knowledge &amp; Vault → Diagrams</em>:</p>
    <ul>
        <li><strong>Node types</strong> — servers, switches, routers, firewalls, workstations, cloud, and more</li>
        <li><strong>Connections</strong> — labeled links with cable type and bandwidth</li>
        <li><strong>Templates</strong> — start from predefined diagram layouts</li>
        <li><strong>Export</strong> — PNG, SVG, or JSON format</li>
        <li>Diagrams can be embedded in documents and linked from asset records</li>
    </ul>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 304" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="Knowledge &amp; Vault, Diagrams: a network diagram from the internet through the firewall and core switch to servers, workstations and Wi-Fi.">
        <title>Knowledge &amp; Vault, Diagrams: a network diagram from the internet through the firewall and core switch to servers, workstations and Wi-Fi.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="304" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="277" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="304" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="131" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="278" x2="26" y2="278" stroke="#1f2f48"/>
        <circle cx="15" cy="290" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="290" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Knowledge &amp; Vault</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Diagrams</tspan></text>
        <rect x="42" y="48" width="57" height="16" rx="4" fill="#2563eb"/>
        <text x="49" y="59" fill="#ffffff" font-size="9" font-family="sans-serif">Diagrams</text>
        <rect x="103" y="48" width="111" height="16" rx="4" fill="none"/>
        <text x="110" y="59" fill="#aab4c3" font-size="9" font-family="sans-serif">Import Floor Plans</text>
        <!-- page content -->
        <g transform="translate(38 70) scale(0.94)">
          <rect width="700" height="240" rx="6" fill="#1a1f2e" stroke="#30363d"/>
          <text x="16" y="26" fill="#e6edf3" font-size="13" font-weight="bold" font-family="sans-serif">Office Network Topology</text>
          <rect x="580" y="10" width="108" height="22" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="634" y="25" fill="#8b949e" font-size="11" font-family="sans-serif" text-anchor="middle">Export ▾</text>
          <!-- Internet cloud -->
          <ellipse cx="350" cy="60" rx="60" ry="25" fill="#1f3a5f" stroke="#1f6feb"/>
          <text x="350" y="55" fill="#79c0ff" font-size="10" font-family="sans-serif" text-anchor="middle">Internet</text>
          <text x="350" y="68" fill="#58a6ff" font-size="9" font-family="monospace" text-anchor="middle">203.0.113.1</text>
          <!-- Firewall -->
          <line x1="350" y1="85" x2="350" y2="108" stroke="#e3b341" stroke-width="2"/>
          <rect x="310" y="108" width="80" height="34" rx="4" fill="#3a2a1a" stroke="#e3b341"/>
          <text x="350" y="122" fill="#e3b341" font-size="10" font-family="sans-serif" text-anchor="middle">Firewall</text>
          <text x="350" y="136" fill="#d29922" font-size="8" font-family="monospace" text-anchor="middle">10.0.0.1</text>
          <!-- Core switch -->
          <line x1="350" y1="142" x2="350" y2="162" stroke="#58a6ff" stroke-width="2"/>
          <rect x="295" y="162" width="110" height="30" rx="4" fill="#1f3a5f" stroke="#1f6feb"/>
          <text x="350" y="180" fill="#79c0ff" font-size="10" font-family="sans-serif" text-anchor="middle">Core Switch</text>
          <!-- Servers -->
          <line x1="310" y1="177" x2="200" y2="200" stroke="#3fb950" stroke-width="1.5"/>
          <rect x="140" y="200" width="120" height="30" rx="4" fill="#1a3a2a" stroke="#3fb950"/>
          <text x="200" y="218" fill="#3fb950" font-size="10" font-family="sans-serif" text-anchor="middle">Server Farm</text>
          <!-- Workstations -->
          <line x1="390" y1="177" x2="500" y2="200" stroke="#8957e5" stroke-width="1.5"/>
          <rect x="440" y="200" width="120" height="30" rx="4" fill="#2d1f3f" stroke="#8957e5"/>
          <text x="500" y="218" fill="#bc8cff" font-size="10" font-family="sans-serif" text-anchor="middle">Workstations</text>
          <!-- WiFi AP -->
          <line x1="350" y1="192" x2="350" y2="210" stroke="#c9d1d9" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="310" y="210" width="80" height="26" rx="4" fill="#2d333b" stroke="#6e7681"/>
          <text x="350" y="226" fill="#c9d1d9" font-size="9" font-family="sans-serif" text-anchor="middle">Wi-Fi AP</text>
          <!-- Labels on lines -->
          <text x="255" y="195" fill="#3fb950" font-size="8" font-family="sans-serif">1Gbps</text>
          <text x="435" y="195" fill="#8957e5" font-size="8" font-family="sans-serif">1Gbps</text>
          <text x="355" y="152" fill="#e3b341" font-size="8" font-family="sans-serif">WAN</text>
          <!-- Annotation -->
          <line x1="200" y1="200" x2="160" y2="170" stroke="#79c0ff" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="100" y="156" width="110" height="18" rx="9" fill="#1f6feb44"/>
          <text x="155" y="169" fill="#79c0ff" font-size="10" font-family="sans-serif" text-anchor="middle">Click to edit node</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Network diagram canvas showing firewall → core switch → servers/workstations/WiFi topology. Nodes are drag-and-drop; click any node to edit its properties or add links.</p>
    </div>

    <h5 class="mt-4" id="ai-assistant"><i class="fas fa-robot"></i> AI Writing Assistant</h5>
    <p>The built-in AI assistant helps write and improve documentation (OPTIONAL AI) with <em>AI Assistant</em> on <em>Knowledge &amp; Vault → Documentation</em>:</p>
    <div class="table-responsive mt-2">
        <table class="table table-sm table-bordered">
            <thead><tr><th>Feature</th><th>What It Does</th></tr></thead>
            <tbody>
                <tr><td><strong>Generate</strong></td><td>Create a document draft from a plain-English prompt</td></tr>
                <tr><td><strong>Enhance</strong></td><td>Improve clarity, grammar, and completeness of existing content</td></tr>
                <tr><td><strong>Validate</strong></td><td>Check a runbook for missing steps or logical gaps</td></tr>
            </tbody>
        </table>
    </div>
    <div class="alert alert-warning mt-2">
        <i class="fas fa-exclamation-triangle"></i> AI features are optional: they need the AI master switch (<em>Settings → General → PSA</em>) and an API key configured in <em>Settings → AI Configuration → AI &amp; LLM</em>.
    </div>
    """
    return render(request, 'core/help/section.html', {
        'title': 'Documentation & KB',
        'section_id': 'documentation',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Workflows', 'url_name': 'core:help_workflows'},
        'next_section': {'title': 'Locations & WAN', 'url_name': 'core:help_locations'},
    })


@login_required
def help_locations(request):
    """Locations & WAN Connections help"""
    toc = [
        {'anchor': 'locations', 'heading': 'Locations'},
        {'anchor': 'wan-connections', 'heading': 'WAN Connections'},
        {'anchor': 'floor-plans', 'heading': 'Floor Plans'},
    ]
    content = """
    <h4>Locations &amp; WAN Connections</h4>
    <p class="lead">Manage physical sites and the internet (WAN) connections serving each location.</p>

    <h5 class="mt-4" id="locations"><i class="fas fa-map-marker-alt"></i> Locations</h5>
    <p>A <strong>Location</strong> represents a physical site where equipment is installed or staff work. Open <em>Locations</em> at <code>/locations/</code>; <em>Security &amp; Monitoring → Monitoring → WAN Connections</em> links to it.</p>
    <div class="table-responsive mt-2">
        <table class="table table-sm table-bordered">
            <thead><tr><th>Field</th><th>Description</th></tr></thead>
            <tbody>
                <tr><td><strong>Name</strong></td><td>e.g., "Head Office", "Data Center 1", "Remote Site A"</td></tr>
                <tr><td><strong>Address</strong></td><td>Street, city, state, country</td></tr>
                <tr><td><strong>Notes</strong></td><td>Site contacts, access instructions</td></tr>
                <tr><td><strong>Assets</strong></td><td>Assets can be associated with a location</td></tr>
                <tr><td><strong>Floor Plan</strong></td><td>Attach or auto-generate a floor plan diagram</td></tr>
            </tbody>
        </table>
    </div>
    <p>Locations provide a physical grouping for assets — assets can be further organized by rack or room within a location.</p>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 284" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="The Locations page (Assets &amp; Network): site cards with asset and WAN link counts, and one site&#x27;s details.">
        <title>The Locations page (Assets &amp; Network): site cards with asset and WAN link counts, and one site's details.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="284" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="257" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="284" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="99" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="258" x2="26" y2="258" stroke="#1f2f48"/>
        <circle cx="15" cy="270" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="270" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Assets &amp; Network</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Locations</tspan></text>
        <!-- page content -->
        <g transform="translate(38 50) scale(0.94)">
          <rect width="700" height="240" rx="6" fill="#0d1117" stroke="#30363d"/>
          <!-- Page header -->
          <text x="16" y="28" fill="#e6edf3" font-size="14" font-weight="bold" font-family="sans-serif">Locations</text>
          <rect x="598" y="10" width="90" height="26" rx="4" fill="#238636" stroke="#2ea043"/>
          <text x="643" y="27" fill="#fff" font-size="11" font-family="sans-serif" text-anchor="middle">+ Add Location</text>
          <!-- Location card 1 -->
          <rect x="12" y="44" width="210" height="90" rx="6" fill="#161b22" stroke="#30363d"/>
          <text x="26" y="64" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">Head Office</text>
          <text x="26" y="80" fill="#8b949e" font-size="10" font-family="sans-serif">123 Main St, Springfield</text>
          <rect x="26" y="90" width="50" height="16" rx="8" fill="#1f6feb33" stroke="#1f6feb66"/>
          <text x="51" y="102" fill="#79c0ff" font-size="9" font-family="sans-serif" text-anchor="middle">42 assets</text>
          <rect x="84" y="90" width="60" height="16" rx="8" fill="#3fb95033" stroke="#3fb95066"/>
          <text x="114" y="102" fill="#3fb950" font-size="9" font-family="sans-serif" text-anchor="middle">2 WAN links</text>
          <rect x="26" y="114" width="72" height="14" rx="3" fill="#21262d"/>
          <text x="62" y="125" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">View Details</text>
          <!-- Location card 2 -->
          <rect x="238" y="44" width="210" height="90" rx="6" fill="#161b22" stroke="#30363d"/>
          <text x="252" y="64" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">Data Center 1</text>
          <text x="252" y="80" fill="#8b949e" font-size="10" font-family="sans-serif">456 Park Ave, Denver</text>
          <rect x="252" y="90" width="50" height="16" rx="8" fill="#1f6feb33" stroke="#1f6feb66"/>
          <text x="277" y="102" fill="#79c0ff" font-size="9" font-family="sans-serif" text-anchor="middle">89 assets</text>
          <rect x="310" y="90" width="60" height="16" rx="8" fill="#3fb95033" stroke="#3fb95066"/>
          <text x="340" y="102" fill="#3fb950" font-size="9" font-family="sans-serif" text-anchor="middle">3 WAN links</text>
          <rect x="252" y="114" width="72" height="14" rx="3" fill="#21262d"/>
          <text x="288" y="125" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">View Details</text>
          <!-- Location card 3 -->
          <rect x="464" y="44" width="210" height="90" rx="6" fill="#161b22" stroke="#30363d"/>
          <text x="478" y="64" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">Remote Site A</text>
          <text x="478" y="80" fill="#8b949e" font-size="10" font-family="sans-serif">789 Oak Rd, Austin</text>
          <rect x="478" y="90" width="50" height="16" rx="8" fill="#1f6feb33" stroke="#1f6feb66"/>
          <text x="503" y="102" fill="#79c0ff" font-size="9" font-family="sans-serif" text-anchor="middle">17 assets</text>
          <rect x="536" y="90" width="60" height="16" rx="8" fill="#d2992233" stroke="#d2992266"/>
          <text x="566" y="102" fill="#d29922" font-size="9" font-family="sans-serif" text-anchor="middle">1 WAN link</text>
          <rect x="478" y="114" width="72" height="14" rx="3" fill="#21262d"/>
          <text x="514" y="125" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">View Details</text>
          <!-- Location detail panel at bottom -->
          <rect x="12" y="150" width="676" height="78" rx="6" fill="#161b22" stroke="#30363d"/>
          <text x="26" y="170" fill="#e6edf3" font-size="12" font-weight="bold" font-family="sans-serif">Head Office — Detail</text>
          <text x="26" y="186" fill="#8b949e" font-size="10" font-family="sans-serif">Address: 123 Main St, Springfield · Notes: Main reception on ground floor, server room L2</text>
          <text x="26" y="202" fill="#c9d1d9" font-size="10" font-family="sans-serif">42 assets assigned · 2 WAN connections · Floor plan: attached</text>
          <rect x="530" y="158" width="70" height="20" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="565" y="172" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">Edit</text>
          <rect x="608" y="158" width="70" height="20" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="643" y="172" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">Floor Plan</text>
          <!-- Annotation -->
          <line x1="51" y1="106" x2="130" y2="142" stroke="#79c0ff" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="100" y="140" width="100" height="14" rx="7" fill="#1f6feb44"/>
          <text x="150" y="151" fill="#79c0ff" font-size="9" font-family="sans-serif" text-anchor="middle">Asset count badge</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Location list showing site cards with address, asset count, and WAN links. Click a card to open the detail view showing full contact info, assigned assets, WAN connections, and floor plan.</p>
    </div>

    <h5 class="mt-4" id="wan-connections"><i class="fas fa-globe"></i> WAN Connections</h5>
    <p>Each location can have one or more <strong>WAN connections</strong> — the internet links serving that site. Access them from the location detail page.</p>
    <div class="table-responsive mt-2">
        <table class="table table-sm table-bordered">
            <thead><tr><th>Field</th><th>Description</th></tr></thead>
            <tbody>
                <tr><td><strong>Name</strong></td><td>e.g., "Primary Fibre", "4G Failover"</td></tr>
                <tr><td><strong>ISP</strong></td><td>Internet service provider name</td></tr>
                <tr><td><strong>Type</strong></td><td>Internet / MPLS / VPN / Dedicated Circuit / Fiber / Cable / DSL / Satellite / Wireless / Other</td></tr>
                <tr><td><strong>Bandwidth</strong></td><td>Download and upload speeds</td></tr>
                <tr><td><strong>Addressing</strong></td><td>Static IP, subnet mask, gateway and DNS servers</td></tr>
                <tr><td><strong>Circuit ID</strong></td><td>ISP circuit reference number for support calls</td></tr>
                <tr><td><strong>Contract</strong></td><td>Start and end dates, term and monthly cost of the ISP contract</td></tr>
                <tr><td><strong>Status</strong></td><td>Active / Inactive / Planned / Down / Under Maintenance</td></tr>
                <tr><td><strong>Monitoring</strong></td><td>On or off, the monitor target (IP or hostname), the check interval, and whether down and recovery emails are sent</td></tr>
            </tbody>
        </table>
    </div>
    <div class="alert alert-info mt-2">
        <i class="fas fa-info-circle"></i> A WAN connection can be <strong>monitored</strong> itself: turn on monitoring and set a
        monitor target, and it is pinged at its interval, with down and recovery alerts, check history and 30-day uptime.
        <strong>Check Status</strong> on the WAN page runs a check at once. See
        <a href="__HELP_MONITORING_URL__#wan-checks">WAN Connection Checks</a>.
    </div>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 255" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="A location&#x27;s WAN connections: ISP, type, bandwidth, circuit ID and status, with a contract expiry notice.">
        <title>A location's WAN connections: ISP, type, bandwidth, circuit ID and status, with a contract expiry notice.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="255" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="228" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="255" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="99" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="229" x2="26" y2="229" stroke="#1f2f48"/>
        <circle cx="15" cy="241" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="241" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Assets &amp; Network</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Locations</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Head Office</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">WAN Connections</tspan></text>
        <!-- page content -->
        <g transform="translate(38 50) scale(0.94)">
          <rect width="700" height="210" rx="6" fill="#0d1117" stroke="#30363d"/>
          <!-- Section header -->
          <text x="16" y="28" fill="#e6edf3" font-size="13" font-weight="bold" font-family="sans-serif">WAN Connections — Head Office</text>
          <rect x="586" y="10" width="102" height="24" rx="4" fill="#238636" stroke="#2ea043"/>
          <text x="637" y="26" fill="#fff" font-size="11" font-family="sans-serif" text-anchor="middle">+ Add Connection</text>
          <!-- Table header -->
          <rect x="12" y="44" width="676" height="24" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="26" y="61" fill="#8b949e" font-size="10" font-family="sans-serif">Name</text>
          <text x="154" y="61" fill="#8b949e" font-size="10" font-family="sans-serif">ISP</text>
          <text x="264" y="61" fill="#8b949e" font-size="10" font-family="sans-serif">Type</text>
          <text x="340" y="61" fill="#8b949e" font-size="10" font-family="sans-serif">Down / Up</text>
          <text x="444" y="61" fill="#8b949e" font-size="10" font-family="sans-serif">Circuit ID</text>
          <text x="570" y="61" fill="#8b949e" font-size="10" font-family="sans-serif">Status</text>
          <!-- Row 1 — Primary Fibre -->
          <rect x="12" y="68" width="676" height="34" rx="0" fill="#161b22" stroke="#21262d"/>
          <text x="26" y="89" fill="#e6edf3" font-size="11" font-family="sans-serif">Primary Fibre</text>
          <text x="154" y="89" fill="#c9d1d9" font-size="11" font-family="sans-serif">Comcast</text>
          <text x="264" y="89" fill="#c9d1d9" font-size="11" font-family="sans-serif">Fiber</text>
          <text x="340" y="89" fill="#c9d1d9" font-size="11" font-family="sans-serif">1Gbps / 500Mbps</text>
          <text x="444" y="89" fill="#8b949e" font-size="10" font-family="monospace">CMC-2024-8891</text>
          <rect x="564" y="76" width="52" height="18" rx="9" fill="#1a3a2a" stroke="#3fb950"/>
          <text x="590" y="89" fill="#3fb950" font-size="10" font-family="sans-serif" text-anchor="middle">Active</text>
          <!-- Row 2 — 4G Failover -->
          <rect x="12" y="102" width="676" height="34" rx="0" fill="#0d1117" stroke="#21262d"/>
          <text x="26" y="123" fill="#e6edf3" font-size="11" font-family="sans-serif">4G Failover</text>
          <text x="154" y="123" fill="#c9d1d9" font-size="11" font-family="sans-serif">Verizon</text>
          <text x="264" y="123" fill="#c9d1d9" font-size="11" font-family="sans-serif">Wireless</text>
          <text x="340" y="123" fill="#c9d1d9" font-size="11" font-family="sans-serif">50Mbps / 20Mbps</text>
          <text x="444" y="123" fill="#8b949e" font-size="10" font-family="monospace">VZN-LTE-0047</text>
          <rect x="557" y="110" width="66" height="18" rx="9" fill="#3a2a1a" stroke="#e3b341"/>
          <text x="590" y="123" fill="#e3b341" font-size="10" font-family="sans-serif" text-anchor="middle">Planned</text>
          <!-- Row 3 — MPLS -->
          <rect x="12" y="136" width="676" height="34" rx="0" fill="#161b22" stroke="#21262d"/>
          <text x="26" y="157" fill="#e6edf3" font-size="11" font-family="sans-serif">MPLS to DC1</text>
          <text x="154" y="157" fill="#c9d1d9" font-size="11" font-family="sans-serif">AT&amp;T</text>
          <text x="264" y="157" fill="#c9d1d9" font-size="11" font-family="sans-serif">MPLS</text>
          <text x="340" y="157" fill="#c9d1d9" font-size="11" font-family="sans-serif">100 / 100 Mbps</text>
          <text x="444" y="157" fill="#8b949e" font-size="10" font-family="monospace">ATT-MPLS-5523</text>
          <rect x="564" y="144" width="52" height="18" rx="9" fill="#1a3a2a" stroke="#3fb950"/>
          <text x="590" y="157" fill="#3fb950" font-size="10" font-family="sans-serif" text-anchor="middle">Active</text>
          <!-- Contract expiry note -->
          <rect x="12" y="180" width="676" height="22" rx="4" fill="#1f2d3a" stroke="#1f6feb44"/>
          <text x="24" y="195" fill="#79c0ff" font-size="10" font-family="sans-serif">ℹ Contract expiry reminders: Primary Fibre expires in 47 days — review renewal options</text>
          <!-- Annotation -->
          <line x1="590" y1="89" x2="640" y2="66" stroke="#3fb950" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="620" y="54" width="68" height="14" rx="7" fill="#1a3a2a44"/>
          <text x="654" y="65" fill="#3fb950" font-size="9" font-family="sans-serif" text-anchor="middle">Status badge</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">WAN connections for a location. Each row shows ISP name, connection type, bandwidth, circuit ID for support calls, and live status. A banner alerts when contracts are nearing expiry.</p>
    </div>

    <h5 class="mt-4" id="floor-plans"><i class="fas fa-drafting-compass"></i> Floor Plans</h5>
    <p>Attach a floor plan image to a location to map where equipment is physically installed:</p>
    <ul>
        <li><strong>Upload</strong> — attach an existing PNG/SVG floor plan image</li>
        <li><strong>Generate</strong> — auto-generate a simple floor plan from rack and asset data</li>
        <li><strong>Import</strong> — import from a structured JSON format</li>
    </ul>
    <p>Floor plans are visible on the location detail page and can be linked from individual asset records.</p>

    <div class="help-screenshot mt-3 mb-4">
      <svg viewBox="0 0 700 284" xmlns="http://www.w3.org/2000/svg" class="help-svg-screenshot" role="img" aria-label="A location&#x27;s floor plan: rooms by type with assets pinned where they are installed.">
        <title>A location's floor plan: rooms by type with assets pinned where they are installed.</title>
        <!-- app frame: v3.17.680 layout -->
        <rect width="700" height="284" rx="6" fill="#0e131a" stroke="#2a3443"/>
        <rect width="700" height="26" fill="#0a0e14"/>
        <line x1="0" y1="26" x2="700" y2="26" stroke="#2a3443"/>
        <rect x="8" y="6" width="14" height="14" rx="3" fill="#2563eb"/>
        <text x="28" y="17" fill="#e5e9f0" font-size="10" font-weight="bold" font-family="sans-serif">Clientst0r</text>
        <rect x="150" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="165" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="180" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="195" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="210" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="225" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="240" y="8" width="10" height="10" rx="2" fill="none" stroke="#aab4c3"/>
        <rect x="262" y="5" width="92" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="270" y="16" fill="#aab4c3" font-size="9" font-family="sans-serif">Go to…</text>
        <rect x="318" y="8" width="32" height="10" rx="2" fill="#1c2430"/>
        <text x="334" y="16" fill="#e5e9f0" font-size="7" font-weight="bold" font-family="sans-serif" text-anchor="middle">Ctrl K</text>
        <text x="368" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">★</text>
        <text x="386" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">↺</text>
        <rect x="398" y="5" width="96" height="16" rx="3" fill="none" stroke="#2a3443"/>
        <text x="406" y="16" fill="#8d99ab" font-size="9" font-family="sans-serif">Search…</text>
        <circle cx="508" cy="13" r="5" fill="none" stroke="#aab4c3" stroke-width="1.2"/>
        <text x="525" y="17" fill="#aab4c3" font-size="10" font-weight="bold" font-family="sans-serif" text-anchor="middle">?</text>
        <text x="542" y="17" fill="#aab4c3" font-size="11" font-family="sans-serif" text-anchor="middle">⚙</text>
        <rect x="556" y="5" width="86" height="16" rx="4" fill="#f0a020"/>
        <text x="564" y="16" fill="#1a1a1a" font-size="9" font-weight="bold" font-family="sans-serif">Acme Corp ▾</text>
        <circle cx="654" cy="13" r="5" fill="#aab4c3"/>
        <text x="663" y="16" fill="#e5e9f0" font-size="9" font-family="sans-serif">admin ▾</text>
        <rect x="0" y="27" width="30" height="257" fill="#0f1a2b"/>
        <line x1="30" y1="27" x2="30" y2="284" stroke="#1f2f48"/>
        <rect x="9" y="36" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="52" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="68" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="84" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="100" width="12" height="12" rx="3" fill="#2563eb"/>
        <rect x="1" y="99" width="3" height="14" rx="1" fill="#84b4ff"/>
        <rect x="9" y="116" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="132" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="148" width="12" height="12" rx="3" fill="#1f2f48"/>
        <rect x="9" y="164" width="12" height="12" rx="3" fill="#1f2f48"/>
        <line x1="4" y1="258" x2="26" y2="258" stroke="#1f2f48"/>
        <circle cx="15" cy="270" r="6" fill="#1f2f48"/>
        <circle cx="15" cy="270" r="2" fill="#0f1a2b"/>
        <text x="42" y="40" font-size="10" xml:space="preserve" font-family="sans-serif"><tspan fill="#84b4ff">Assets &amp; Network</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#84b4ff">Locations</tspan><tspan fill="#8d99ab">  ›  </tspan><tspan fill="#aab4c3">Head Office</tspan></text>
        <!-- page content -->
        <g transform="translate(38 50) scale(0.94)">
          <rect width="700" height="240" rx="6" fill="#0d1117" stroke="#30363d"/>
          <text x="16" y="26" fill="#e6edf3" font-size="13" font-weight="bold" font-family="sans-serif">Floor Plan — Head Office, Level 2</text>
          <rect x="590" y="8" width="100" height="22" rx="4" fill="#21262d" stroke="#30363d"/>
          <text x="640" y="23" fill="#8b949e" font-size="11" font-family="sans-serif" text-anchor="middle">Upload Image</text>
          <!-- Floor plan bounding box -->
          <rect x="16" y="38" width="480" height="192" rx="4" fill="#161b22" stroke="#30363d"/>
          <!-- Rooms -->
          <!-- Server Room -->
          <rect x="30" y="52" width="120" height="80" rx="2" fill="#1f3a5f" stroke="#1f6feb" stroke-width="1.5"/>
          <text x="90" y="90" fill="#79c0ff" font-size="10" font-family="sans-serif" text-anchor="middle">Server Room</text>
          <!-- Assets inside server room -->
          <rect x="40" y="98" width="22" height="14" rx="2" fill="#1f6feb66" stroke="#1f6feb"/>
          <text x="51" y="109" fill="#79c0ff" font-size="8" font-family="sans-serif" text-anchor="middle">SRV-1</text>
          <rect x="68" y="98" width="22" height="14" rx="2" fill="#1f6feb66" stroke="#1f6feb"/>
          <text x="79" y="109" fill="#79c0ff" font-size="8" font-family="sans-serif" text-anchor="middle">SW-01</text>
          <rect x="96" y="98" width="22" height="14" rx="2" fill="#1f6feb66" stroke="#1f6feb"/>
          <text x="107" y="109" fill="#79c0ff" font-size="8" font-family="sans-serif" text-anchor="middle">FW-01</text>
          <!-- Meeting Room A -->
          <rect x="160" y="52" width="110" height="70" rx="2" fill="#1a2a1a" stroke="#3fb950" stroke-width="1.5"/>
          <text x="215" y="90" fill="#3fb950" font-size="10" font-family="sans-serif" text-anchor="middle">Meeting A</text>
          <!-- Open Office -->
          <rect x="280" y="52" width="200" height="120" rx="2" fill="#2d1f3f" stroke="#8957e5" stroke-width="1.5"/>
          <text x="380" y="105" fill="#bc8cff" font-size="11" font-family="sans-serif" text-anchor="middle">Open Office</text>
          <!-- Desks grid -->
          <rect x="294" y="64" width="28" height="18" rx="2" fill="#8957e544" stroke="#8957e5"/>
          <rect x="330" y="64" width="28" height="18" rx="2" fill="#8957e544" stroke="#8957e5"/>
          <rect x="366" y="64" width="28" height="18" rx="2" fill="#8957e544" stroke="#8957e5"/>
          <rect x="402" y="64" width="28" height="18" rx="2" fill="#8957e544" stroke="#8957e5"/>
          <rect x="438" y="64" width="28" height="18" rx="2" fill="#8957e544" stroke="#8957e5"/>
          <!-- Corridor -->
          <rect x="30" y="140" width="450" height="20" rx="0" fill="#0d1117"/>
          <text x="255" y="154" fill="#3d444d" font-size="9" font-family="sans-serif" text-anchor="middle">— corridor —</text>
          <!-- Breakroom -->
          <rect x="30" y="168" width="110" height="56" rx="2" fill="#2a1a1a" stroke="#e3b341" stroke-width="1.5"/>
          <text x="85" y="200" fill="#e3b341" font-size="10" font-family="sans-serif" text-anchor="middle">Break Room</text>
          <!-- Bathroom -->
          <rect x="150" y="168" width="80" height="56" rx="2" fill="#1a1a2a" stroke="#6e7681" stroke-width="1.5"/>
          <text x="190" y="200" fill="#6e7681" font-size="10" font-family="sans-serif" text-anchor="middle">WC</text>
          <!-- Storage -->
          <rect x="240" y="168" width="240" height="56" rx="2" fill="#21262d" stroke="#30363d" stroke-width="1.5"/>
          <text x="360" y="200" fill="#8b949e" font-size="10" font-family="sans-serif" text-anchor="middle">Storage / IDF Closet</text>
          <!-- Legend panel -->
          <rect x="510" y="38" width="180" height="192" rx="4" fill="#161b22" stroke="#30363d"/>
          <text x="524" y="58" fill="#8b949e" font-size="10" font-family="sans-serif">LEGEND</text>
          <rect x="524" y="66" width="12" height="10" rx="2" fill="#1f3a5f" stroke="#1f6feb"/>
          <text x="542" y="76" fill="#c9d1d9" font-size="10" font-family="sans-serif">Server / Network</text>
          <rect x="524" y="84" width="12" height="10" rx="2" fill="#2d1f3f" stroke="#8957e5"/>
          <text x="542" y="94" fill="#c9d1d9" font-size="10" font-family="sans-serif">Workstations</text>
          <rect x="524" y="102" width="12" height="10" rx="2" fill="#1a2a1a" stroke="#3fb950"/>
          <text x="542" y="112" fill="#c9d1d9" font-size="10" font-family="sans-serif">Meeting Rooms</text>
          <rect x="524" y="120" width="12" height="10" rx="2" fill="#2a1a1a" stroke="#e3b341"/>
          <text x="542" y="130" fill="#c9d1d9" font-size="10" font-family="sans-serif">Kitchen / Break</text>
          <line x1="524" y1="150" x2="682" y2="150" stroke="#21262d"/>
          <text x="524" y="166" fill="#8b949e" font-size="10" font-family="sans-serif">ASSETS ON FLOOR</text>
          <text x="524" y="182" fill="#58a6ff" font-size="11" font-family="sans-serif">SRV-1 · SW-01 · FW-01</text>
          <text x="524" y="196" fill="#8b949e" font-size="10" font-family="sans-serif">Click asset to open record</text>
          <text x="524" y="212" fill="#3fb950" font-size="10" font-family="sans-serif">3 assets pinned</text>
          <!-- Annotation -->
          <line x1="79" y1="109" x2="79" y2="140" stroke="#79c0ff" stroke-width="1.5" stroke-dasharray="3,2"/>
          <rect x="44" y="138" width="110" height="14" rx="7" fill="#1f6feb44"/>
          <text x="99" y="149" fill="#79c0ff" font-size="9" font-family="sans-serif" text-anchor="middle">Click asset → detail</text>
        </g>
      </svg>
      <p class="help-screenshot-caption">Floor plan view showing room layout with assets pinned to their physical location. Click any asset badge to jump directly to its asset record. Rooms are color-coded by type.</p>
    </div>
    """
    # The content is plain HTML, not a template: fill links in here.
    content = content.replace('__HELP_MONITORING_URL__', reverse('core:help_monitoring'))
    return render(request, 'core/help/section.html', {
        'title': 'Locations & WAN',
        'section_id': 'locations',
        'toc': toc,
        'content': content,
        'prev_section': {'title': 'Documentation & KB', 'url_name': 'core:help_documentation'},
        'next_section': {'title': 'API & Integrations', 'url_name': 'core:help_api'},
    })
