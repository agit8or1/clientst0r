"""The install-wide SystemSetting row.

core.models.settings: moved verbatim from core/models.py (roadmap 153.71).
"""
from django.db import models
from vault.secret_fields import EncryptedTextField
from core.container_images import validate_image_reference
from core.backgrounds import (
    DEFAULT_COLOR as DEFAULT_BACKGROUND_COLOR, DEFAULT_STARTING_PRESET as DEFAULT_BACKGROUND_STARTING_PRESET,
    PRESET_CHOICES as BACKGROUND_PRESET_CHOICES,
)


class SystemSetting(models.Model):
    """
    Global system settings stored in database.
    Singleton pattern - only one instance should exist.
    """
    # General Settings
    site_name = models.CharField(max_length=255, default='Clientst0r')
    site_url = models.URLField(max_length=500, blank=True, help_text='Base URL for email links')
    # Optional dedicated host name for the customer portal (core/portal_surface.py).
    # Empty: portal and staff pages share one host and are told apart by path.
    # Set: the portal and customer-facing links are served only on this host,
    # staff pages there are a 404, and portal links on the staff host redirect
    # here. The PORTAL_HOSTNAME environment variable, when set, overrides it.
    portal_hostname = models.CharField(
        max_length=253, blank=True, default='',
        help_text='Dedicated host name for the customer portal, e.g. portal.example.com. '
                  'Leave empty to serve the portal at /portal/ on the main host.')

    # Customer portal branding and layout (Settings → General → Customer
    # portal, core/portal_settings_views.py; applied by
    # portal/templatetags/portal_theme.py). Every default reproduces the
    # portal as it looked before these existed.
    PORTAL_LOGIN_BACKGROUNDS = [
        ('none', 'Standard (soft accent glow)'),
        ('color', 'Solid colour'),
        ('image', 'Image'),
    ]
    PORTAL_NAVIGATION_CHOICES = [
        ('top', 'Top bar'),
        ('side', 'Side navigation on wide screens'),
    ]
    PORTAL_CONTENT_WIDTHS = [
        ('standard', 'Standard'),
        ('wide', 'Wide'),
    ]
    PORTAL_DEFAULT_THEMES = [
        ('system', "Follow the visitor's system setting"),
        ('light', 'Light'),
        ('dark', 'Dark'),
    ]
    PORTAL_LOGIN_MESSAGE_MAX = 500
    portal_name = models.CharField(
        max_length=100, blank=True, default='',
        help_text='Name shown on portal pages. Blank: the custom company name, else the site name.')
    portal_logo = models.ImageField(
        upload_to='branding/portal/', blank=True, null=True,
        help_text="Portal logo, used when the customer has no logo of its own.")
    portal_accent_color = models.CharField(
        max_length=7, blank=True, default='',
        help_text="Default portal accent colour (hex). A customer's own portal colour wins.")
    portal_login_background = models.CharField(
        max_length=10, default='none', choices=PORTAL_LOGIN_BACKGROUNDS,
        help_text='Background of the portal sign-in pages.')
    portal_login_background_color = models.CharField(max_length=7, blank=True, default='')
    portal_login_background_image = models.ImageField(
        upload_to='branding/portal/backgrounds/', blank=True, null=True)
    portal_login_message = models.TextField(
        max_length=PORTAL_LOGIN_MESSAGE_MAX, blank=True, default='',
        help_text='Plain-text welcome message on the portal sign-in page.')
    portal_support_email = models.EmailField(blank=True, default='')
    portal_support_phone = models.CharField(max_length=40, blank=True, default='')
    portal_support_url = models.URLField(max_length=500, blank=True, default='')
    portal_navigation = models.CharField(
        max_length=10, default='top', choices=PORTAL_NAVIGATION_CHOICES)
    portal_content_width = models.CharField(
        max_length=10, default='standard', choices=PORTAL_CONTENT_WIDTHS)
    portal_default_theme = models.CharField(
        max_length=10, default='system', choices=PORTAL_DEFAULT_THEMES,
        help_text="Used when a signed-in user has not picked a light or dark theme, and on the sign-in pages.")

    default_timezone =models.CharField(max_length=50, default='UTC', help_text='Default timezone for new users')

    # Whitelabeling Settings
    custom_company_name = models.CharField(max_length=255, blank=True, help_text='Custom company name (replaces Clientst0r branding)')
    custom_logo = models.ImageField(upload_to='branding/', blank=True, null=True, help_text='Custom logo (recommended: 200x40px PNG with transparent background)')

    # GeoIP map backdrop (v3.17.522) — styling for the click-to-select world
    # map on the firewall + vault access-rule screens. Purely cosmetic; it never
    # affects which countries are blocked.
    GEOIP_MAP_BACKGROUND_MODES = [
        ('pattern', 'Colour pattern'),
        ('random', 'Random (a different pattern each visit)'),
        ('image', 'Uploaded image'),
    ]
    GEOIP_MAP_PATTERNS = [
        ('slate', 'Slate'),
        ('ocean', 'Ocean'),
        ('midnight', 'Midnight'),
        ('terrain', 'Terrain'),
        ('sunset', 'Sunset'),
        ('mono', 'Mono'),
    ]
    geoip_map_background_mode = models.CharField(
        max_length=20, default='pattern', choices=GEOIP_MAP_BACKGROUND_MODES,
        help_text='Backdrop behind the GeoIP world map.')
    geoip_map_background_pattern = models.CharField(
        max_length=40, default='slate', choices=GEOIP_MAP_PATTERNS,
        help_text="Which colour pattern to use when the mode is 'pattern'.")
    geoip_map_background_image = models.ImageField(
        upload_to='branding/geoip/', blank=True, null=True,
        help_text="Backdrop image used when the mode is 'image'.")
    custom_logo_height = models.PositiveIntegerField(default=30, help_text='Logo height in pixels (default: 30px)')

    # App background policy (v3.17.527) — system-wide control over the page
    # backdrop. Shaped like the GeoIP backdrop above, but with one extra mode:
    # 'user' hands the decision back to each person's own profile settings,
    # which is what happened unconditionally before this existed and stays the
    # default so upgrades change nothing.
    #
    # Any other value is enforced: the profile controls are disabled and the
    # policy wins for everyone. Users still see their controls, greyed out with
    # an explanation — hiding them entirely just moves the confusion.
    BACKGROUND_POLICIES = [
        ('user', 'User controlled — each person picks their own'),
        ('image', 'Static image — one uploaded image for everyone'),
        ('color', 'Colour or pattern — one look for everyone'),
        ('random', 'Random images — a different image each page load'),
    ]
    BACKGROUND_COLOR_STYLES = [
        ('solid', 'Solid colour'),
        ('preset', 'Preset pattern'),
    ]
    # A class attribute, not just the module-level import, so the settings
    # template can iterate it the same way as the two lists above.
    BACKGROUND_PRESET_CHOICES = BACKGROUND_PRESET_CHOICES
    # Stays 'user': the Navy Space default (v3.17.551) is a starting point
    # people can change, not a house style enforced on them. Enforcing it here
    # would grey out everybody's own background controls, which is a different
    # decision an admin should make deliberately. The starting picture is set
    # on the profile instead — see `accounts.UserProfile.background_mode`.
    background_policy = models.CharField(
        max_length=20, default='user', choices=BACKGROUND_POLICIES,
        help_text='Who decides the app background. Anything other than '
                  "'user controlled' overrides every user's own setting.")
    background_image = models.ImageField(
        upload_to='branding/backgrounds/', blank=True, null=True,
        help_text="Background image used when the policy is 'static image'.")
    background_color_style = models.CharField(
        max_length=20, default='preset', choices=BACKGROUND_COLOR_STYLES,
        help_text="Solid colour or preset pattern, when the policy is 'colour'.")
    background_color = models.CharField(
        max_length=7, default=DEFAULT_BACKGROUND_COLOR, blank=True,
        help_text='Hex colour used when the colour style is solid.')
    background_preset = models.CharField(
        max_length=40, default=DEFAULT_BACKGROUND_STARTING_PRESET, blank=True,
        choices=BACKGROUND_PRESET_CHOICES,
        help_text='Which preset pattern to use when the colour style is preset.')

    # Security Settings
    # Read through core.security_policy (env override > these > defaults).
    session_timeout_minutes = models.PositiveIntegerField(default=480, help_text='Maximum session length in minutes, counted from sign-in (default: 8 hours)')
    session_idle_timeout_minutes = models.PositiveIntegerField(default=60, help_text='Sign out after this many minutes without activity (default: 60)')
    require_2fa = models.BooleanField(default=True, help_text='Require 2FA for all users')
    password_min_length = models.PositiveIntegerField(default=12, help_text='Minimum password length')
    password_require_special = models.BooleanField(default=True, help_text='Require special characters in passwords')
    failed_login_attempts = models.PositiveIntegerField(default=5, help_text='Max failed login attempts before lockout')
    lockout_duration_minutes = models.PositiveIntegerField(default=30, help_text='Account lockout duration')

    # SMTP/Email Settings
    smtp_enabled = models.BooleanField(default=False, help_text='Enable email notifications')
    smtp_host = models.CharField(max_length=255, blank=True, help_text='SMTP server hostname')
    smtp_port = models.PositiveIntegerField(default=587, help_text='SMTP server port')
    smtp_username = models.CharField(max_length=255, blank=True, help_text='SMTP username')
    smtp_password = EncryptedTextField(blank=True, legacy='auto', help_text='SMTP password (encrypted)')
    smtp_use_tls = models.BooleanField(default=True, help_text='Use TLS for SMTP')
    smtp_use_ssl = models.BooleanField(default=False, help_text='Use SSL for SMTP')
    smtp_from_email = models.EmailField(blank=True, help_text='From email address')
    smtp_from_name = models.CharField(max_length=255, default='Clientst0r', help_text='From name')

    # Notification Settings
    notify_on_user_created = models.BooleanField(default=True, help_text='Notify admins when users are created')
    notify_on_ssl_expiry = models.BooleanField(default=True, help_text='Send SSL expiration warnings')
    notify_on_domain_expiry = models.BooleanField(default=True, help_text='Send domain expiration warnings')
    notify_on_password_expiry = models.BooleanField(default=True, help_text='Send vault password expiration warnings')
    ssl_expiry_warning_days = models.PositiveIntegerField(default=30, help_text='Days before SSL expiry to warn')
    domain_expiry_warning_days = models.PositiveIntegerField(default=60, help_text='Days before domain expiry to warn')
    password_expiry_warning_days = models.PositiveIntegerField(default=14, help_text='Days before vault password expiry to warn')

    # LDAP/Active Directory Settings
    ldap_enabled = models.BooleanField(default=False, help_text='Enable LDAP/Active Directory authentication')
    ldap_server_uri = models.CharField(max_length=500, blank=True, help_text='LDAP server URI (e.g., ldap://dc.example.com:389)')
    ldap_bind_dn = models.CharField(max_length=500, blank=True, help_text='Bind DN for LDAP queries (e.g., CN=ServiceAccount,OU=Users,DC=example,DC=com)')
    ldap_bind_password = EncryptedTextField(blank=True, legacy='auto', help_text='Password for bind DN (encrypted)')
    ldap_user_search_base = models.CharField(max_length=500, blank=True, help_text='Base DN for user searches (e.g., OU=Users,DC=example,DC=com)')
    ldap_user_search_filter = models.CharField(max_length=255, default='(sAMAccountName=%(user)s)', help_text='LDAP filter for user lookups')
    ldap_group_search_base = models.CharField(max_length=500, blank=True, help_text='Base DN for group searches (optional)')
    ldap_require_group = models.CharField(max_length=500, blank=True, help_text='Require membership in this group (DN, optional)')
    ldap_start_tls = models.BooleanField(default=True, help_text='Use StartTLS for secure connection')
    ldap_verify_cert = models.BooleanField(
        default=True,
        help_text='Verify the LDAP server TLS certificate (StartTLS / ldaps://). '
                  'Only turn off for lab servers with self-signed certificates.')
    ldap_ca_cert_file = models.CharField(
        max_length=500, blank=True, default='',
        help_text='Optional path to a CA bundle (PEM) used to verify the LDAP server certificate')
    ldap_attr_username = models.CharField(
        max_length=100, blank=True, default='sAMAccountName',
        help_text='Directory attribute used as the local username (falls back to what the user typed)')
    ldap_attr_email = models.CharField(max_length=100, blank=True, default='mail',
                                       help_text='Directory attribute mapped to email')
    ldap_attr_first_name = models.CharField(max_length=100, blank=True, default='givenName',
                                            help_text='Directory attribute mapped to first name')
    ldap_attr_last_name = models.CharField(max_length=100, blank=True, default='sn',
                                           help_text='Directory attribute mapped to last name')
    ldap_group_type = models.CharField(
        max_length=30,
        choices=[
            ('active_directory', 'Active Directory (member, nested groups)'),
            ('group_of_names', 'groupOfNames (member)'),
            ('group_of_unique_names', 'groupOfUniqueNames (uniqueMember)'),
            ('posix', 'posixGroup (memberUid)'),
        ],
        default='active_directory',
        help_text='How group membership is checked for the required / staff groups')
    ldap_staff_group = models.CharField(
        max_length=500, blank=True, default='',
        help_text='Members of this group (DN) sign in as MSP staff; everyone else as organization users')

    # Azure AD / Microsoft Entra ID Settings
    azure_ad_enabled = models.BooleanField(default=False, help_text='Enable Azure AD / Microsoft Entra ID authentication')
    azure_ad_tenant_id = models.CharField(max_length=255, blank=True, help_text='Azure AD Tenant ID (GUID)')
    azure_ad_client_id = models.CharField(max_length=255, blank=True, help_text='Application (client) ID from Azure portal')
    azure_ad_client_secret = EncryptedTextField(blank=True, legacy='auto', help_text='Client secret (encrypted)')
    azure_ad_redirect_uri = models.CharField(max_length=500, blank=True, help_text='Redirect URI configured in Azure (e.g., https://yourapp.com/auth/callback)')
    azure_ad_auto_create_users = models.BooleanField(
        default=False,
        help_text='Create an account on first Microsoft sign-in for an identity no account is '
                  'linked to. Such accounts get no client access and no staff rights. Never '
                  'used when the e-mail address belongs to an existing account.')
    azure_ad_allowed_tenant_ids = models.TextField(
        blank=True, default='',
        help_text='Extra Microsoft Entra tenant IDs (GUIDs, one per line or comma-separated) '
                  'whose users may sign in. Empty: only the configured tenant. Required when '
                  'the tenant is "common" or "organizations".')
    azure_ad_sync_groups = models.BooleanField(default=False, help_text='Sync Azure AD groups to roles')

    # Snyk Security Scanning Settings
    snyk_enabled = models.BooleanField(default=False, help_text='Enable Snyk security scanning')
    snyk_api_token = EncryptedTextField(blank=True, help_text='Snyk API token for vulnerability scanning (encrypted)')
    snyk_org_id = models.CharField(max_length=255, blank=True, help_text='Snyk organization ID (optional)')
    snyk_severity_threshold = models.CharField(
        max_length=20,
        default='high',
        choices=[
            ('critical', 'Critical'),
            ('high', 'High'),
            ('low', 'Low'),
            ('medium', 'Medium'),
        ],
        help_text='Minimum severity level to report'
    )
    snyk_scan_frequency = models.CharField(
        max_length=20,
        default='daily',
        choices=[
            ('daily', 'Daily'),
            ('hourly', 'Every Hour'),
            ('manual', 'Manual Only'),
            ('weekly', 'Weekly'),
        ],
        help_text='How often to run automatic scans'
    )
    snyk_last_scan = models.DateTimeField(null=True, blank=True, help_text='Timestamp of last Snyk scan')

    # Snyk Product Selection
    snyk_test_open_source = models.BooleanField(default=True, help_text='Scan dependencies with Snyk Open Source (snyk test)')
    snyk_test_code = models.BooleanField(default=False, help_text='Scan source code with Snyk Code (snyk code test) - Requires Snyk Code enabled in dashboard')
    snyk_test_container = models.BooleanField(default=False, help_text='Scan Docker images with Snyk Container (snyk container test)')
    snyk_container_image = models.CharField(
        max_length=255, blank=True, default='', validators=[validate_image_reference],
        help_text='Image that Snyk Container scans, such as registry.example.com/team/app:1.2')
    snyk_test_iac = models.BooleanField(default=False, help_text='Scan IaC files with Snyk IaC (snyk iac test)')

    # Snyk CLI update check (core.snyk_cli). Written by the daily scheduled
    # task and by the "Check for Updates" button; shown on Settings -> Snyk.
    snyk_cli_installed_version = models.CharField(max_length=50, blank=True, help_text='Snyk CLI version found on this server at the last check')
    snyk_cli_latest_version = models.CharField(max_length=50, blank=True, help_text='Newest Snyk CLI release at the last check')
    snyk_cli_checked_at = models.DateTimeField(null=True, blank=True, help_text='When the Snyk CLI version was last checked')
    snyk_cli_check_error = models.TextField(blank=True, help_text='Error from the last Snyk CLI version check, if any')
    snyk_cli_notified_version = models.CharField(max_length=50, blank=True, help_text='Latest Snyk CLI version superusers were already alerted about')

    @property
    def snyk_cli_update_available(self):
        from core.snyk_cli import is_newer
        return is_newer(self.snyk_cli_latest_version, self.snyk_cli_installed_version)

    # Bug Reporting
    github_pat = EncryptedTextField(blank=True, legacy='auto', help_text='GitHub Personal Access Token for bug reporting (encrypted)')

    # SMS Provider Settings
    sms_provider = models.CharField(
        max_length=20,
        default='twilio',
        choices=[
            ('twilio', 'Twilio'),
            ('plivo', 'Plivo'),
            ('sinch', 'Sinch'),
            ('vonage', 'Vonage/Nexmo'),
            ('aws_sns', 'AWS SNS'),
            ('telnyx', 'Telnyx'),
        ],
        help_text='SMS provider for sending navigation links and notifications'
    )
    sms_enabled = models.BooleanField(default=False, help_text='Enable SMS functionality')
    sms_account_sid = models.CharField(max_length=255, blank=True, help_text='SMS provider account SID/API key')
    sms_auth_token = EncryptedTextField(blank=True, legacy='auto', help_text='SMS provider auth token (encrypted)')
    sms_from_number = models.CharField(max_length=20, blank=True, help_text='From phone number (E.164 format, e.g., +15551234567)')

    # Feature Toggles
    monitoring_enabled = models.BooleanField(default=True, help_text='Enable Monitoring feature (Website & Service Monitoring)')
    global_kb_enabled = models.BooleanField(default=True, help_text='Enable Global Knowledge Base (Staff-only shared KB)')
    workflows_enabled = models.BooleanField(default=True, help_text='Enable Workflows & Automation feature')
    locations_map_enabled = models.BooleanField(default=True, help_text='Enable location maps and geocoding features')
    secure_notes_enabled = models.BooleanField(default=True, help_text='Enable secure ephemeral notes feature')
    reports_enabled = models.BooleanField(default=True, help_text='Enable Reports & Analytics feature')
    webhooks_enabled = models.BooleanField(default=True, help_text='Enable Webhooks for event notifications')
    vehicles_enabled = models.BooleanField(default=True, help_text='Enable service vehicle fleet management features')
    inventory_enabled = models.BooleanField(default=True, help_text='Enable Inventory management')
    scheduling_enabled = models.BooleanField(default=True, help_text='Enable Scheduling and Task Management')
    # On for a new install. Migration core 0125 changed these three defaults
    # from off; existing rows keep the value they had.
    psa_enabled = models.BooleanField(default=True, help_text='Enable native PSA / Service Desk feature')
    crm_enabled = models.BooleanField(default=True, help_text='Enable CRM / sales pipeline (leads, opportunities, campaigns, commissions)')
    pulse_enabled = models.BooleanField(default=True, help_text='Enable pulse checks: periodic service-feedback surveys sent to people at client organizations')
    # Module switches added in migration core 0125 for modules that used to
    # be always available: on by default, so an upgrade changes nothing.
    # core/feature_gates.py enforces them (routes 404, menus hide, jobs skip).
    projects_enabled = models.BooleanField(default=True, help_text='Projects, project templates and project tasks (PSA)')
    quotes_enabled = models.BooleanField(default=True, help_text='Quotes: drafting, sending and accepting (PSA)')
    change_management_enabled = models.BooleanField(default=True, help_text='Change requests, problems and releases (PSA)')
    procurement_enabled = models.BooleanField(default=True, help_text='Requisitions, purchase orders, back-orders and vendors (PSA)')
    security_alerts_enabled = models.BooleanField(default=True, help_text='Security alerts, incidents, SIEM endpoints and weekly digests')
    client_health_enabled = models.BooleanField(default=True, help_text='Client health scores')
    contracts_enabled = models.BooleanField(default=True, help_text='Contract documents: drafting, templates, clauses and signing')
    licensing_enabled = models.BooleanField(default=True, help_text='Software licensing: subscriptions, renewals and license sync')
    status_pages_enabled = models.BooleanField(default=True, help_text='Status pages (public and customer portal)')
    netconfig_enabled = models.BooleanField(default=True, help_text='Network device configuration backups')
    backup_monitoring_enabled = models.BooleanField(default=True, help_text='Customer backup monitoring, alerts and restore tests')
    mdm_enabled = models.BooleanField(default=True, help_text='Device management (MDM) integrations: managed-device inventory and compliance')
    field_ops_enabled = models.BooleanField(default=True, help_text='Field operations: timeclock, location sharing and geo-aware dispatch')
    onboarding_enabled = models.BooleanField(default=True, help_text='Customer onboarding wizard')
    # 21.1 offline pages and offline queues (core/offline_pages.py,
    # Settings -> Offline access). Off on new installs and on upgrade: saved
    # ticket copies and queued drafts on a device are an explicit choice.
    OFFLINE_MODES = [
        ('off', 'Off - nothing is kept on devices'),
        ('all', "On for technicians' browsers"),
        ('managed', 'On only for browsers an administrator approved (managed devices)'),
    ]
    offline_mode = models.CharField(
        max_length=10, choices=OFFLINE_MODES, default='off',
        help_text='Saved pages and the offline queue for MSP technicians.')
    offline_retention_hours = models.PositiveSmallIntegerField(
        default=24,
        help_text='Hours a saved page or queued draft is kept on a device before it is deleted '
                  '(and refused by the server). 1 to 72.')
    diagrams_enabled = models.BooleanField(default=True, help_text='Diagrams in documentation (drawings and floor plans)')
    readiness_enabled = models.BooleanField(default=True, help_text='Documentation readiness checks')
    # Phase 118: a new module, off by default (owner rule). Not one of the
    # always-on MODULE_SWITCHES: Settings -> Modules -> Optional modules
    # switches it; threat_exposure.access reads it.
    threat_exposure_enabled = models.BooleanField(
        default=False, help_text='Threat & Exposure Assessment (off by default; turning it off keeps the data)')
    crypto_security_enabled = models.BooleanField(
        default=False, help_text='Cryptographic Security & Post-Quantum Readiness (off by default; turning it off '
                                 'stops its jobs and keeps the data)')
    # Agit8or Connect (app-to-app connections, connect/): off by default and
    # switched in Settings -> Integrations -> Agit8or Connect, never in .env
    # (migration 0165 carried an AGIT8OR_CONNECT_* value from .env over once).
    # Turning it off keeps every connection, customer and audit record.
    agit8or_connect_enabled = models.BooleanField(
        default=False, help_text='Agit8or Connect: connections to other applications (off by default)')
    agit8or_connect_public_url = models.CharField(
        max_length=255, blank=True, default='',
        help_text='The https address other applications reach this installation at, '
                  'for example https://psa.example.com')

    # Network topology from supplied data (network_discovery, roadmap 33.5/108.5):
    # off by default, switched in Settings -> Integrations -> Network topology
    # data. Off hides the topology pages, refuses the API and uploads, and
    # nothing is staged; turning it off keeps every stored record.
    topology_ingest_enabled = models.BooleanField(
        default=False, help_text='Network topology from uploaded or pushed data (off by default)')

    # Settings -> AI & LLM (59.25). Stored here instead of .env; the keys are
    # encrypted with the master key. Blank model / provider / address fields
    # mean the built-in default (core.ai_config.DEFAULTS).
    llm_provider = models.CharField(max_length=32, blank=True, default='',
                                    help_text='Active LLM provider (blank: anthropic)')
    anthropic_api_key = EncryptedTextField(blank=True, help_text='Anthropic API key (encrypted)')
    claude_model = models.CharField(max_length=100, blank=True, default='')
    moonshot_api_key = EncryptedTextField(blank=True, help_text='Moonshot API key (encrypted)')
    moonshot_model = models.CharField(max_length=100, blank=True, default='')
    minimax_api_key = EncryptedTextField(blank=True, help_text='MiniMax API key (encrypted)')
    minimax_group_id = models.CharField(max_length=100, blank=True, default='')
    minimax_model = models.CharField(max_length=100, blank=True, default='')
    minimax_coding_api_key = EncryptedTextField(blank=True, help_text='MiniMax coding plan API key (encrypted)')
    minimax_coding_model = models.CharField(max_length=100, blank=True, default='')
    openai_api_key = EncryptedTextField(blank=True, help_text='OpenAI API key (encrypted)')
    openai_model = models.CharField(max_length=100, blank=True, default='')
    ollama_base_url = models.CharField(max_length=255, blank=True, default='')
    ollama_model = models.CharField(max_length=100, blank=True, default='')
    google_maps_api_key = EncryptedTextField(blank=True, help_text='Google Maps API key (encrypted)')
    regrid_api_key = EncryptedTextField(blank=True, help_text='Regrid parcel data API key (encrypted)')
    attom_api_key = EncryptedTextField(blank=True, help_text='ATTOM property data API key (encrypted)')
    # 59.26: the other API keys that were read from .env (core.ai_config).
    mapbox_access_token = EncryptedTextField(blank=True, help_text='Mapbox access token (encrypted)')
    bing_maps_api_key = EncryptedTextField(blank=True, help_text='Bing Maps API key (encrypted)')
    hibp_api_key = EncryptedTextField(blank=True, help_text='Have I Been Pwned API key (encrypted)')
    webpush_vapid_subject = models.CharField(
        max_length=255, blank=True, default='',
        help_text='Contact sent to browser push services, mailto: or https: (blank: the site address)')
    psa_csat_enabled = models.BooleanField(
        default=False,
        help_text='Email a 1-5 star CSAT survey link to the requester when '
                  'a ticket is resolved/closed. Off by default — enable '
                  'after vetting your post-close email content.',
    )
    # Phase 12 feature toggles (v3.17.243). All default off so existing
    # installs don't suddenly expose new portal endpoints — admins flip
    # them on after they've been deliberate about each.
    psa_portal_announcements_enabled = models.BooleanField(
        default=False,
        help_text='Render portal announcements on the customer portal home '
                  'and expose the dismiss endpoint.',
    )
    # Roadmap 78.6: customers see their own health summary in the portal
    # (technical, security, backup and service delivery only). Off by default.
    portal_health_enabled = models.BooleanField(
        default=False,
        help_text='Show customers their health summary in the portal (needs Customer health on).',
    )
    psa_portal_voting_enabled = models.BooleanField(
        default=False,
        help_text='Let portal users "I\'m affected too" vote on tickets they '
                  'can see.',
    )
    psa_portal_escalation_enabled = models.BooleanField(
        default=False,
        help_text='Let portal users escalate one of their tickets directly '
                  '(stamps escalated_at/by/reason + posts a public comment).',
    )
    psa_portal_customer_approvals_enabled = models.BooleanField(
        default=False,
        help_text='Show pending PSAApproval rows flagged is_client_approval '
                  'to portal users + accept their decisions.',
    )
    # Ticket closeout: when on, a ticket can't move to a resolved/closed
    # status until at least one finished time entry is logged on it.
    psa_closeout_require_time = models.BooleanField(
        default=False,
        help_text='Refuse to resolve/close a PSA ticket that has no time '
                  'logged against it.',
    )
    # Phase 20 v2 (v3.17.259) — financial approval thresholds. When set,
    # a post-save signal auto-flags `Invoice.requires_approval=True` for
    # any invoice that crosses either threshold. 0 = disabled.
    invoice_approval_threshold_total = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Auto-flag invoices for manager approval when total >= '
                  'this dollar amount. 0 = disabled.',
    )
    invoice_approval_overage_pct = models.PositiveIntegerField(
        default=0,
        help_text='Auto-flag invoices when their source contract is at >= '
                  'this consumed-percent. 0 = disabled.',
    )
    # Phase 20 v5 (v3.17.273) — conditional approval routing on Quote.
    quote_approval_threshold_total = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Auto-create a PSAApproval chain when a Quote\'s total '
                  '>= this dollar amount. 0 = disabled.',
    )
    # Roadmap 103.6: a quote with a line or a selected total below this
    # margin needs internal approval before it is sent. 0 = off.
    quote_min_margin_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text='Minimum quote margin in percent; below it sending needs approval. 0 = off.')
    # Roadmap 103.5: days before a sent quote expires that the customer is reminded. 0 = off.
    quote_expiry_reminder_days = models.PositiveIntegerField(
        default=3, help_text='Days before a sent quote expires that one reminder is e-mailed. 0 = off.')
    # Roadmap 104.2: the liability account deposit lines post to (accounting
    # push, per-line account code). Blank = the connection default.
    deposit_liability_account_code = models.CharField(
        max_length=40, blank=True, default='',
        help_text='Accounting account code for customer deposits (a liability until applied).')
    # E-signature rule (psa.contract_terms): contracts that are not
    # month-to-month, and every quote, need the customer's e-signature before
    # activation / conversion / billing. Month-to-month is exempt by default.
    contracts_esign_exempt_month_to_month = models.BooleanField(
        default=True,
        help_text='Month-to-month contracts can be activated and billed without a customer e-signature. '
                  'Off: every contract needs one.',
    )

    # Phase 15 v7 (v3.17.294) — late fee automation. When both knobs
    # are non-zero, the `psa_apply_late_fees` cron applies a fee Charge
    # to every overdue invoice once per overdue period.
    late_fee_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text='Late fee percent of overdue balance (e.g. 1.5 = 1.5%%). '
                  '0 = disabled.',
    )
    late_fee_min_days_overdue = models.PositiveIntegerField(
        default=15,
        help_text='Days past due_date before a late fee is applied.',
    )
    # Phase 102.12 / 102.16: the "review before posting" thresholds
    # (psa.billing.integrity). Reminders only: nothing is blocked by them.
    billing_stale_count_days = models.PositiveIntegerField(
        default=7,
        help_text='A device or seat count read longer ago than this many days is flagged as stale before billing.',
    )
    # 73.7: three-way match tolerances for vendor bills (Settings → Billing).
    # A billed unit price may differ from the purchase order price by the
    # larger of the percent and the amount; billed quantity may exceed the
    # received quantity by the percent. 0 = exact match required.
    vendor_bill_price_tolerance_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text='Vendor bill unit price may differ from the PO price by this percent.')
    vendor_bill_price_tolerance_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Vendor bill unit price may differ from the PO price by this amount.')
    vendor_bill_qty_tolerance_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text='Billed quantity may exceed the received quantity by this percent.')
    billing_unusual_change_pct = models.PositiveIntegerField(
        default=25,
        help_text='An agreement invoice whose total changed by this percent or more against the previous '
                  'invoice is flagged for review. 0 turns it off.',
    )

    # Phase 15 v11 (v3.17.299) — invoice automation: auto-push
    # contract-generated invoices to the configured AccountingConnection
    # the moment they're created. Off by default so installs that
    # want to review drafts first aren't surprised.
    psa_auto_push_recurring_invoices = models.BooleanField(
        default=False,
        help_text='When True, the recurring-invoice cron also pushes each '
                  'newly-generated draft Invoice to the org\'s configured '
                  'sync-enabled AccountingConnection. Off by default.',
    )

    # Billing defaults — used by the quote and invoice forms when the
    # specific row doesn't override.
    psa_default_tax_rate = models.DecimalField(
        max_digits=5, decimal_places=4, default=0,
        help_text='Default tax rate for new quotes / invoices (e.g. 0.0875 for 8.75%). Each quote/invoice can still override.',
    )
    psa_default_currency = models.CharField(
        max_length=8, default='USD',
        help_text='Default currency for new invoices (ISO 4217 code).',
    )
    # Phase 102.5: how invoices are laid out unless the customer, contract or
    # invoice says otherwise, and the text printed at the foot of every
    # invoice (payment instructions, thanks, registration numbers).
    invoice_presentation = models.CharField(
        max_length=20, default='itemized',
        choices=[('itemized', 'Itemized'), ('by_ticket', 'Grouped by ticket'),
                 ('monthly', 'Monthly summary'), ('service_report', 'Summary + service report')],
        help_text='Default invoice layout.')
    invoice_footer_text = models.TextField(
        blank=True, default='', help_text='Printed at the foot of invoices (payment instructions, etc.). Plain text.')

    # PSA AI Assist (Workstream 10) — admin-controlled at top level
    # API keys / provider / model selection live on Settings -> AI & LLM
    # (the llm_provider ... attom_api_key fields above, 59.25). The fields
    # here are PSA-behavior-specific only.
    psa_ai_enabled = models.BooleanField(default=False, help_text='Enable AI Suggested Replies + Suggested Actions on PSA tickets (off by default)')
    psa_ai_min_confidence = models.DecimalField(max_digits=4, decimal_places=2, default=0.75, help_text='Suggestions below this confidence (0–1) are shown collapsed and cannot be one-click approved.')
    psa_ai_suggestion_ttl_minutes = models.PositiveIntegerField(default=60, help_text='Suggestions older than this auto-expire (cannot be applied).')
    psa_ai_daily_token_limit = models.PositiveIntegerField(default=200000, help_text='Per-organization daily token budget. AI generation stops for the day at this limit.')
    psa_ai_per_user_daily_limit = models.PositiveIntegerField(default=50000, help_text='Per-user daily token cap (anti-abuse — one user cannot drain the org pool).')
    psa_ai_per_user_rate_per_min = models.PositiveIntegerField(default=10, help_text='Max AI generations per user per minute (anti-abuse).')
    psa_ai_max_output_tokens = models.PositiveIntegerField(default=2000, help_text='Hard cap on a single AI response — prevents runaway costs / over-long replies.')
    psa_ai_voice = models.TextField(blank=True, default='Professional, concise, confident.', help_text='Free-form sentence injected into the system prompt — sets the MSP voice/tone.')
    psa_ai_blocked_subject_keywords = models.TextField(blank=True, help_text='Newline-separated; suggestions are skipped when the ticket subject matches any of these (case-insensitive substring match).')

    # Asset Health Features
    asset_age_warnings_enabled = models.BooleanField(default=False, help_text='Show warnings when assets approach or exceed their age threshold')
    asset_age_warning_years = models.PositiveIntegerField(default=3, help_text='Age (years) at which to show a yellow warning for assets without a lifespan set')
    asset_age_critical_years = models.PositiveIntegerField(default=5, help_text='Age (years) at which to show a red critical warning for assets without a lifespan set')
    firmware_checks_enabled = models.BooleanField(default=False, help_text='Enable automatic firmware update checks for network devices (Ubiquiti, TP-Link, Grandstream, etc.)')
    warranty_checks_enabled = models.BooleanField(default=False, help_text='Enable warranty expiry lookups for PCs and servers via vendor APIs (Dell, HP, Lenovo)')
    dell_api_key = EncryptedTextField(blank=True, help_text='Dell TechDirect API key for warranty lookups (encrypted)')
    hp_client_id = models.CharField(max_length=255, blank=True, help_text='HP API client ID for warranty lookups')
    hp_client_secret = EncryptedTextField(blank=True, help_text='HP API client secret for warranty lookups (encrypted)')
    lenovo_client_id = models.CharField(max_length=255, blank=True, help_text='Lenovo warranty API client ID')
    lenovo_client_secret = EncryptedTextField(blank=True, help_text='Lenovo warranty API client secret (encrypted)')

    # UI/UX Settings
    stay_on_page_after_org_switch = models.BooleanField(default=True, help_text='Stay on current page when switching organizations instead of redirecting to dashboard')

    # Map Settings (Issue #57)
    map_default_zoom = models.PositiveIntegerField(default=4, help_text='Default zoom level for dashboard maps (1-18)')
    map_dragging_enabled = models.BooleanField(default=True, help_text='Enable map dragging by default (can be toggled per-map)')
    global_locations_map_enabled = models.BooleanField(default=True, help_text='Enable global locations map for superusers and staff')

    # Latest release the update check saw (v3.17.649). Kept here rather than
    # in the cache: the cache is per process, and the navbar's "update
    # available" badge must see what the scheduler's check found.
    latest_release_version = models.CharField(max_length=32, blank=True, default='')
    latest_release_checked_at = models.DateTimeField(null=True, blank=True)
    # Newest release with security fixes (a "### Security" section in its
    # notes) the check saw (v3.17.682); the badge turns red while it is newer
    # than the running version.
    latest_security_release_version = models.CharField(max_length=32, blank=True, default='')

    # Release channel (core/upgrade/channels.py). Stable installs signed,
    # published releases only; Preview also offers unreleased commits on main.
    UPDATE_CHANNEL_CHOICES = [
        ('stable', 'Official release: latest signed published release'),
        ('preview', 'Preview / testing: newest commit on main (unreleased)'),
    ]
    update_channel = models.CharField(max_length=10, choices=UPDATE_CHANNEL_CHOICES, default='stable')

    # Pre-upgrade backup retention (core/upgrade/retention.py, v3.17.667).
    # Blank keep: UPGRADE_BACKUPS_KEEP from the environment (default 5).
    upgrade_backups_keep = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text='Verified pre-upgrade backups to keep (at least 1). Blank: UPGRADE_BACKUPS_KEEP, default 5.')
    upgrade_backups_max_age_days = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Also remove verified pre-upgrade backups older than this many days (the newest '
                  'is always kept). Blank: no age limit.')

    # Upgrade rehearsal (core/upgrade/rehearsal.py, 51.153): rehearse the
    # recommended update's migrations on a copy of the database as soon as
    # the scheduled update check finds it. Off by default.
    upgrade_auto_rehearse = models.BooleanField(
        default=False,
        help_text='Rehearse the migrations of a newly found update on a copy of the database '
                  '(Settings -> Updates shows the expected downtime).')

    # First-install Setup Assistant (Phase 96.2, core/setup_assistant.py).
    # A settings row created on a fresh install starts 'offered'; migration
    # core 0126 gives every row that already existed 'not_offered', so an
    # upgraded install is never sent to the assistant. The automatic offer
    # also re-checks that the install still looks new (setup_assistant.looks_fresh).
    SETUP_NOT_OFFERED = 'not_offered'
    SETUP_OFFERED = 'offered'
    SETUP_IN_PROGRESS = 'in_progress'
    SETUP_COMPLETED = 'completed'
    SETUP_DISMISSED = 'dismissed'
    SETUP_ASSISTANT_STATES = [
        (SETUP_NOT_OFFERED, 'Not offered automatically'),
        (SETUP_OFFERED, 'Offered (new install)'),
        (SETUP_IN_PROGRESS, 'In progress'),
        (SETUP_COMPLETED, 'Completed'),
        (SETUP_DISMISSED, 'Dismissed ("Later")'),
    ]
    setup_assistant_state = models.CharField(
        max_length=12, choices=SETUP_ASSISTANT_STATES, default=SETUP_OFFERED,
        help_text='First-install Setup Assistant. Only "offered" and "in progress" are offered '
                  'automatically after sign-in.')
    setup_assistant_completed_at = models.DateTimeField(null=True, blank=True)
    setup_assistant_completed_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    # Metadata
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='system_settings_updates')

    class Meta:
        db_table = 'system_settings'
        verbose_name = 'System Setting'
        verbose_name_plural = 'System Settings'

    def __str__(self):
        return f"System Settings (Updated: {self.updated_at})"

    @classmethod
    def get_settings(cls):
        """Get or create the singleton settings instance."""
        settings, created = cls.objects.get_or_create(pk=1)
        return settings

    @classmethod
    def get_settings_for_request(cls):
        """get_settings() read once per request (accounts.authz_cache's
        request memo), for the code every page runs: the context processors
        and the navigation. Each caller gets its own copy, so changing one
        never shows in another; a save drops the memo (accounts.signals), so
        the rest of the request reads the new row. Outside a request this is
        get_settings()."""
        import copy

        from accounts import authz_cache
        return copy.copy(authz_cache.memo(('system_settings',), cls.get_settings))

    @classmethod
    def forget_request_copy(cls):
        """After SystemSetting.objects.filter(...).update(...): the rest of
        this request reads the row again (get_settings_for_request)."""
        from accounts import authz_cache
        authz_cache.forget(('system_settings',))

    def save(self, *args, **kwargs):
        """Enforce singleton pattern."""
        self.pk = 1
        super().save(*args, **kwargs)

    # The secret fields above are EncryptedTextField: the attribute already
    # holds the plaintext. These accessors remain for existing callers.
    def get_smtp_password_decrypted(self):
        """SMTP password (plaintext)."""
        return self.smtp_password or ''

    def get_ldap_bind_password_decrypted(self):
        """LDAP bind password (plaintext)."""
        return self.ldap_bind_password or ''

    def get_azure_ad_client_secret_decrypted(self):
        """Azure AD client secret (plaintext)."""
        return self.azure_ad_client_secret or ''

    def delete(self, *args, **kwargs):
        """Prevent deletion of settings."""
        pass
