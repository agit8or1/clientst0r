# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 102 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('core', '0001_initial'), ('core', '0002_relation'), ('core', '0003_favorite_securenote'), ('core', '0004_systemsetting'), ('core', '0005_scheduledtask'), ('core', '0006_systemsetting_azure_ad_auto_create_users_and_more'), ('core', '0007_alter_scheduledtask_task_type'), ('core', '0008_organization_city_organization_country_and_more'), ('core', '0009_alter_scheduledtask_task_type'), ('core', '0011_add_update_check_task'), ('core', '0012_add_snyk_settings'), ('core', '0013_snykscan'), ('core', '0014_add_scan_cancellation'), ('core', '0015_add_vulnerability_tracking'), ('core', '0016_add_github_pat'), ('core', '0017_auto_apply_gunicorn_fix'), ('core', '0018_add_feature_toggles'), ('core', '0019_add_firewall_models'), ('core', '0020_add_whitelabeling_settings'), ('core', '0021_add_sms_provider_settings'), ('core', '0022_securenote_access_token_securenote_label_and_more'), ('core', '0023_securenote_max_views_securenoteaccesslog'), ('core', '0024_systemsetting_stay_on_page_after_org_switch'), ('core', '0025_add_map_settings'), ('core', '0026_add_global_locations_map_enabled'), ('core', '0027_add_location_map_and_secure_notes_toggles'), ('core', '0028_merge_migration_conflict'), ('core', '0029_add_snyk_product_selection'), ('core', '0030_systemsetting_reports_enabled'), ('core', '0031_add_organization_type'), ('core', '0032_update_organization_type_to_choices'), ('core', '0033_add_webhooks'), ('core', '0034_add_system_package_scan'), ('core', '0035_add_vehicles_toggle'), ('core', '0036_add_inventory_scheduling_flags'), ('core', '0037_support_ratings'), ('core', '0038_consult_requests'), ('core', '0039_asset_health_features'), ('core', '0040_vault_password_expiry_settings'), ('core', '0041_add_python_package_scan'), ('core', '0042_add_system_warning_notification'), ('core', '0043_add_psa_enabled'), ('core', '0044_rename_python_pack_scan_da_idx_python_pack_scan_da_05e073_idx_and_more'), ('core', '0045_add_psa_global_surface_flags'), ('core', '0046_add_psa_ai_settings'), ('core', '0047_fix_psa_ai_fields'), ('core', '0048_systemsetting_psa_default_currency_and_more'), ('core', '0049_systemsetting_crm_enabled'), ('core', '0050_organization_billing_markup_pct_and_more'), ('core', '0051_systemsetting_psa_csat_enabled'), ('core', '0052_organization_portal_primary_color'), ('core', '0053_organization_parent'), ('core', '0054_systemsetting_psa_portal_announcements_enabled_and_more'), ('core', '0055_systemsetting_invoice_approval_overage_pct_and_more'), ('core', '0056_systemsetting_quote_approval_threshold_total'), ('core', '0057_organization_region_organization_sla_overrides'), ('core', '0058_systemsetting_late_fee_min_days_overdue_and_more'), ('core', '0059_systemsetting_psa_auto_push_recurring_invoices'), ('core', '0060_organization_exposure_score_and_more'), ('core', '0061_betatesterrequest'), ('core', '0062_betatesterrequest_source_install'), ('core', '0063_geoip_map_background'), ('core', '0064_systemsetting_background_color_and_more'), ('core', '0065_alter_scheduledtask_task_type'), ('core', '0066_alter_scheduledtask_task_type'), ('core', '0067_alter_scheduledtask_task_type'), ('core', '0068_alter_systemsetting_background_color_style_and_more'), ('core', '0069_alter_systemsetting_background_policy'), ('core', '0070_alter_scheduledtask_last_run_at'), ('core', '0071_scheduledtask_periodic_commands'), ('core', '0072_systemsetting_psa_closeout_require_time'), ('core', '0073_encrypt_secrets_at_rest'), ('core', '0074_systemsetting_ldap_signin'), ('core', '0075_security_policy_idle_timeout'), ('core', '0076_hash_share_link_tokens'), ('core', '0077_scheduledtask_check_wans'), ('core', '0078_recent_client'), ('core', '0079_scheduledtask_poll_analysis_jobs'), ('core', '0080_systemsetting_latest_release'), ('core', '0081_scheduledtask_run_migration_rehearsals'), ('core', '0082_systemsetting_update_channel'), ('core', '0083_existing_installs_follow_main'), ('core', '0084_alter_scheduledtask_task_type'), ('core', '0085_recent_devices_saved_views'), ('core', '0086_scheduledtask_agreement_reminders_kb_link_check'), ('core', '0087_remove_unused_psa_surface_switches'), ('core', '0088_existing_installs_keep_reports_and_secure_notes'), ('core', '0089_scheduledtask_ldap_group_sync'), ('core', '0090_upgrade_backup_retention'), ('core', '0091_snyk_update_check'), ('core', '0092_scheduledtask_office_purge_quarantine'), ('core', '0093_scheduledtask_office_managed_operations'), ('core', '0094_scheduledtask_choices_office_and_667'), ('core', '0095_scheduledtask_contracts'), ('core', '0096_portal_surface'), ('core', '0097_scheduledtask_m365_edit_sessions'), ('core', '0098_pulse_enabled'), ('core', '0099_dashboard_role_defaults'), ('core', '0100_update_check_every_15_minutes'), ('core', '0101_portal_branding_layout'), ('core', '0102_page_favorites_recent_pages'), ('core', '0103_systemsetting_latest_security_release')]

    initial = True

    dependencies = [
        ('auth', '0001_initial'),
        ('contenttypes', '0002_remove_content_type_name'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='Organization',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=255, unique=True)),
                    ('slug', models.SlugField(max_length=255, unique=True)),
                    ('description', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('city', models.CharField(blank=True, max_length=100)),
                    ('country', models.CharField(blank=True, default='United States', max_length=100)),
                    ('email', models.EmailField(blank=True, max_length=254)),
                    ('legal_name', models.CharField(blank=True, help_text='Full legal business name', max_length=255)),
                    ('logo', models.ImageField(blank=True, null=True, upload_to='organizations/logos/')),
                    ('phone', models.CharField(blank=True, max_length=50)),
                    ('postal_code', models.CharField(blank=True, max_length=20)),
                    ('primary_contact_email', models.EmailField(blank=True, max_length=254)),
                    ('primary_contact_name', models.CharField(blank=True, max_length=255)),
                    ('primary_contact_phone', models.CharField(blank=True, max_length=50)),
                    ('primary_contact_title', models.CharField(blank=True, max_length=100)),
                    ('state', models.CharField(blank=True, max_length=50)),
                    ('street_address', models.CharField(blank=True, max_length=255)),
                    ('street_address_2', models.CharField(blank=True, max_length=255)),
                    ('tax_id', models.CharField(blank=True, help_text='Tax ID / EIN', max_length=50)),
                    ('website', models.URLField(blank=True)),
                    ('organization_type', models.CharField(blank=True, help_text='Client service type (e.g., Fully Managed, Break/Fix, etc.)', max_length=100)),
                ],
                options={
                    'db_table': 'organizations',
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='Tag',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=100)),
                    ('slug', models.SlugField(max_length=100)),
                    ('color', models.CharField(default='#6c757d', max_length=7)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tags', to='core.organization')),
                ],
                options={
                    'db_table': 'tags',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'slug')},
                },
            ),
            migrations.CreateModel(
                name='Relation',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('relation_type', models.CharField(choices=[('applies_to', 'Applies To'), ('contains', 'Contains'), ('credentials', 'Credentials'), ('depends_on', 'Depends On'), ('documented_by', 'Documented By'), ('related_to', 'Related To'), ('responsible_for', 'Responsible For'), ('used_by', 'Used By')], default='related_to', max_length=50)),
                    ('source_object_id', models.PositiveIntegerField()),
                    ('target_object_id', models.PositiveIntegerField()),
                    ('notes', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='relations', to='core.organization')),
                    ('source_content_type', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='source_relations', to='contenttypes.contenttype')),
                    ('target_content_type', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='target_relations', to='contenttypes.contenttype')),
                ],
                options={
                    'db_table': 'relations',
                    'indexes': [models.Index(fields=['organization', 'source_content_type', 'source_object_id'], name='relations_organiz_c1f810_idx'), models.Index(fields=['organization', 'target_content_type', 'target_object_id'], name='relations_organiz_f7a89b_idx'), models.Index(fields=['relation_type'], name='relations_relatio_f83807_idx')],
                },
            ),
            migrations.CreateModel(
                name='Favorite',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('object_id', models.PositiveIntegerField()),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('content_type', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='contenttypes.contenttype')),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='favorites', to='core.organization')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='favorites', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'favorites',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['user', 'content_type'], name='favorites_user_id_6849dd_idx'), models.Index(fields=['user', '-created_at'], name='favorites_user_id_f73cef_idx')],
                    'unique_together': {('user', 'content_type', 'object_id')},
                },
            ),
            migrations.CreateModel(
                name='SecureNote',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(max_length=255)),
                    ('encrypted_content', models.TextField()),
                    ('expires_at', models.DateTimeField(blank=True, help_text='Auto-delete after this time', null=True)),
                    ('read_once', models.BooleanField(default=False, help_text='Delete after first read')),
                    ('require_password', models.BooleanField(default=False, help_text='Require password to decrypt')),
                    ('access_password', models.CharField(blank=True, help_text='Hashed password for access', max_length=255)),
                    ('read_count', models.PositiveIntegerField(default=0)),
                    ('is_deleted', models.BooleanField(default=False)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='secure_notes', to='core.organization')),
                    ('read_by', models.ManyToManyField(blank=True, related_name='read_secure_notes', to=settings.AUTH_USER_MODEL)),
                    ('recipients', models.ManyToManyField(related_name='received_secure_notes', to=settings.AUTH_USER_MODEL)),
                    ('sender', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sent_secure_notes', to=settings.AUTH_USER_MODEL)),
                    ('access_token', models.CharField(blank=True, help_text='Unique token for link-only access', max_length=64, unique=True)),
                    ('label', models.CharField(blank=True, help_text='Optional label for tracking/organizing secret links', max_length=255)),
                    ('link_only', models.BooleanField(default=False, help_text='Link-only mode: no recipients, share via URL')),
                    ('max_views', models.PositiveIntegerField(blank=True, help_text='Maximum number of views before auto-expiring', null=True)),
                ],
                options={
                    'db_table': 'secure_notes',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['sender', '-created_at'], name='secure_note_sender__70279a_idx'), models.Index(fields=['-created_at'], name='secure_note_created_c19b68_idx')],
                },
            ),
            migrations.CreateModel(
                name='SystemSetting',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('site_name', models.CharField(default='Client St0r', max_length=255)),
                    ('site_url', models.URLField(blank=True, help_text='Base URL for email links', max_length=500)),
                    ('default_timezone', models.CharField(default='UTC', help_text='Default timezone for new users', max_length=50)),
                    ('session_timeout_minutes', models.PositiveIntegerField(default=480, help_text='Session timeout in minutes (default: 8 hours)')),
                    ('require_2fa', models.BooleanField(default=True, help_text='Require 2FA for all users')),
                    ('password_min_length', models.PositiveIntegerField(default=12, help_text='Minimum password length')),
                    ('password_require_special', models.BooleanField(default=True, help_text='Require special characters in passwords')),
                    ('failed_login_attempts', models.PositiveIntegerField(default=5, help_text='Max failed login attempts before lockout')),
                    ('lockout_duration_minutes', models.PositiveIntegerField(default=30, help_text='Account lockout duration')),
                    ('smtp_enabled', models.BooleanField(default=False, help_text='Enable email notifications')),
                    ('smtp_host', models.CharField(blank=True, help_text='SMTP server hostname', max_length=255)),
                    ('smtp_port', models.PositiveIntegerField(default=587, help_text='SMTP server port')),
                    ('smtp_username', models.CharField(blank=True, help_text='SMTP username', max_length=255)),
                    ('smtp_password', models.CharField(blank=True, help_text='SMTP password (encrypted)', max_length=255)),
                    ('smtp_use_tls', models.BooleanField(default=True, help_text='Use TLS for SMTP')),
                    ('smtp_use_ssl', models.BooleanField(default=False, help_text='Use SSL for SMTP')),
                    ('smtp_from_email', models.EmailField(blank=True, help_text='From email address', max_length=254)),
                    ('smtp_from_name', models.CharField(default='Client St0r', help_text='From name', max_length=255)),
                    ('notify_on_user_created', models.BooleanField(default=True, help_text='Notify admins when users are created')),
                    ('notify_on_ssl_expiry', models.BooleanField(default=True, help_text='Send SSL expiration warnings')),
                    ('notify_on_domain_expiry', models.BooleanField(default=True, help_text='Send domain expiration warnings')),
                    ('ssl_expiry_warning_days', models.PositiveIntegerField(default=30, help_text='Days before SSL expiry to warn')),
                    ('domain_expiry_warning_days', models.PositiveIntegerField(default=60, help_text='Days before domain expiry to warn')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='system_settings_updates', to=settings.AUTH_USER_MODEL)),
                    ('azure_ad_auto_create_users', models.BooleanField(default=True, help_text='Automatically create users on first Azure AD login')),
                    ('azure_ad_client_id', models.CharField(blank=True, help_text='Application (client) ID from Azure portal', max_length=255)),
                    ('azure_ad_client_secret', models.CharField(blank=True, help_text='Client secret (encrypted)', max_length=500)),
                    ('azure_ad_enabled', models.BooleanField(default=False, help_text='Enable Azure AD / Microsoft Entra ID authentication')),
                    ('azure_ad_redirect_uri', models.CharField(blank=True, help_text='Redirect URI configured in Azure (e.g., https://yourapp.com/auth/callback)', max_length=500)),
                    ('azure_ad_sync_groups', models.BooleanField(default=False, help_text='Sync Azure AD groups to roles')),
                    ('azure_ad_tenant_id', models.CharField(blank=True, help_text='Azure AD Tenant ID (GUID)', max_length=255)),
                    ('ldap_bind_dn', models.CharField(blank=True, help_text='Bind DN for LDAP queries (e.g., CN=ServiceAccount,OU=Users,DC=example,DC=com)', max_length=500)),
                    ('ldap_bind_password', models.CharField(blank=True, help_text='Password for bind DN (encrypted)', max_length=255)),
                    ('ldap_enabled', models.BooleanField(default=False, help_text='Enable LDAP/Active Directory authentication')),
                    ('ldap_group_search_base', models.CharField(blank=True, help_text='Base DN for group searches (optional)', max_length=500)),
                    ('ldap_require_group', models.CharField(blank=True, help_text='Require membership in this group (DN, optional)', max_length=500)),
                    ('ldap_server_uri', models.CharField(blank=True, help_text='LDAP server URI (e.g., ldap://dc.example.com:389)', max_length=500)),
                    ('ldap_start_tls', models.BooleanField(default=True, help_text='Use StartTLS for secure connection')),
                    ('ldap_user_search_base', models.CharField(blank=True, help_text='Base DN for user searches (e.g., OU=Users,DC=example,DC=com)', max_length=500)),
                    ('ldap_user_search_filter', models.CharField(default='(sAMAccountName=%(user)s)', help_text='LDAP filter for user lookups', max_length=255)),
                    ('snyk_api_token', models.CharField(blank=True, help_text='Snyk API token for vulnerability scanning', max_length=500)),
                    ('snyk_enabled', models.BooleanField(default=False, help_text='Enable Snyk security scanning')),
                    ('snyk_last_scan', models.DateTimeField(blank=True, help_text='Timestamp of last Snyk scan', null=True)),
                    ('snyk_org_id', models.CharField(blank=True, help_text='Snyk organization ID (optional)', max_length=255)),
                    ('snyk_scan_frequency', models.CharField(choices=[('daily', 'Daily'), ('hourly', 'Every Hour'), ('manual', 'Manual Only'), ('weekly', 'Weekly')], default='daily', help_text='How often to run automatic scans', max_length=20)),
                    ('snyk_severity_threshold', models.CharField(choices=[('critical', 'Critical'), ('high', 'High'), ('low', 'Low'), ('medium', 'Medium')], default='high', help_text='Minimum severity level to report', max_length=20)),
                    ('github_pat', models.CharField(blank=True, help_text='GitHub Personal Access Token for bug reporting (encrypted)', max_length=500)),
                    ('global_kb_enabled', models.BooleanField(default=True, help_text='Enable Global Knowledge Base (Staff-only shared KB)')),
                    ('monitoring_enabled', models.BooleanField(default=True, help_text='Enable Monitoring feature (Website & Service Monitoring)')),
                    ('workflows_enabled', models.BooleanField(default=True, help_text='Enable Workflows & Automation feature')),
                    ('custom_company_name', models.CharField(blank=True, help_text='Custom company name (replaces Client St0r branding)', max_length=255)),
                    ('custom_logo', models.ImageField(blank=True, help_text='Custom logo (recommended: 200x40px PNG with transparent background)', null=True, upload_to='branding/')),
                    ('custom_logo_height', models.PositiveIntegerField(default=30, help_text='Logo height in pixels (default: 30px)')),
                    ('sms_account_sid', models.CharField(blank=True, help_text='SMS provider account SID/API key', max_length=255)),
                    ('sms_auth_token', models.CharField(blank=True, help_text='SMS provider auth token (encrypted)', max_length=500)),
                    ('sms_enabled', models.BooleanField(default=False, help_text='Enable SMS functionality')),
                    ('sms_from_number', models.CharField(blank=True, help_text='From phone number (E.164 format, e.g., +15551234567)', max_length=20)),
                    ('sms_provider', models.CharField(choices=[('twilio', 'Twilio'), ('plivo', 'Plivo'), ('sinch', 'Sinch'), ('vonage', 'Vonage/Nexmo'), ('aws_sns', 'AWS SNS'), ('telnyx', 'Telnyx')], default='twilio', help_text='SMS provider for sending navigation links and notifications', max_length=20)),
                    ('stay_on_page_after_org_switch', models.BooleanField(default=True, help_text='Stay on current page when switching organizations instead of redirecting to dashboard')),
                    ('map_default_zoom', models.PositiveIntegerField(default=4, help_text='Default zoom level for dashboard maps (1-18)')),
                    ('map_dragging_enabled', models.BooleanField(default=True, help_text='Enable map dragging by default (can be toggled per-map)')),
                    ('global_locations_map_enabled', models.BooleanField(default=True, help_text='Enable global locations map for superusers and staff')),
                    ('locations_map_enabled', models.BooleanField(default=True, help_text='Enable location maps and geocoding features')),
                    ('secure_notes_enabled', models.BooleanField(default=True, help_text='Enable secure ephemeral notes feature')),
                    ('snyk_test_code', models.BooleanField(default=False, help_text='Scan source code with Snyk Code (snyk code test) - Requires Snyk Code enabled in dashboard')),
                    ('snyk_test_container', models.BooleanField(default=False, help_text='Scan Docker images with Snyk Container (snyk container test)')),
                    ('snyk_test_iac', models.BooleanField(default=False, help_text='Scan IaC files with Snyk IaC (snyk iac test)')),
                    ('snyk_test_open_source', models.BooleanField(default=True, help_text='Scan dependencies with Snyk Open Source (snyk test)')),
                    ('reports_enabled', models.BooleanField(default=True, help_text='Enable Reports & Analytics feature')),
                    ('webhooks_enabled', models.BooleanField(default=True, help_text='Enable Webhooks for event notifications')),
                    ('vehicles_enabled', models.BooleanField(default=True, help_text='Enable service vehicle fleet management features')),
                    ('inventory_enabled', models.BooleanField(default=True, help_text='Enable Inventory management')),
                    ('scheduling_enabled', models.BooleanField(default=True, help_text='Enable Scheduling and Task Management')),
                    ('asset_age_critical_years', models.PositiveIntegerField(default=5, help_text='Age (years) at which to show a red critical warning for assets without a lifespan set')),
                    ('asset_age_warning_years', models.PositiveIntegerField(default=3, help_text='Age (years) at which to show a yellow warning for assets without a lifespan set')),
                    ('asset_age_warnings_enabled', models.BooleanField(default=False, help_text='Show warnings when assets approach or exceed their age threshold')),
                    ('dell_api_key', models.CharField(blank=True, help_text='Dell TechDirect API key for warranty lookups', max_length=255)),
                    ('firmware_checks_enabled', models.BooleanField(default=False, help_text='Enable automatic firmware update checks for network devices (Ubiquiti, TP-Link, Grandstream, etc.)')),
                    ('hp_client_id', models.CharField(blank=True, help_text='HP API client ID for warranty lookups', max_length=255)),
                    ('hp_client_secret', models.CharField(blank=True, help_text='HP API client secret for warranty lookups', max_length=255)),
                    ('lenovo_client_id', models.CharField(blank=True, help_text='Lenovo warranty API client ID', max_length=255)),
                    ('lenovo_client_secret', models.CharField(blank=True, help_text='Lenovo warranty API client secret', max_length=255)),
                    ('warranty_checks_enabled', models.BooleanField(default=False, help_text='Enable warranty expiry lookups for PCs and servers via vendor APIs (Dell, HP, Lenovo)')),
                    ('notify_on_password_expiry', models.BooleanField(default=True, help_text='Send vault password expiration warnings')),
                    ('password_expiry_warning_days', models.PositiveIntegerField(default=14, help_text='Days before vault password expiry to warn')),
                    ('psa_enabled', models.BooleanField(default=False, help_text='Enable native PSA / Service Desk feature (off by default)')),
                    ('psa_anonymous_ticket_form_enabled', models.BooleanField(default=False, help_text='Allow public/anonymous ticket submissions')),
                    ('psa_desktop_alerts_enabled', models.BooleanField(default=False, help_text='Send desktop / browser alerts to staff')),
                    ('psa_email_to_ticket_enabled', models.BooleanField(default=False, help_text='Convert inbound emails to tickets')),
                    ('psa_external_alert_ingest_enabled', models.BooleanField(default=False, help_text='Accept alerts from external monitoring/RMM webhooks')),
                    ('psa_portal_enabled', models.BooleanField(default=False, help_text='Allow customer portal access for PSA clients')),
                    ('psa_sms_notifications_enabled', models.BooleanField(default=False, help_text='Send SMS to staff (no secrets in body)')),
                    ('psa_ai_anthropic_api_key', models.CharField(blank=True, help_text='Anthropic API key (encrypted at rest). Leave blank to fall back to the ANTHROPIC_API_KEY env var.', max_length=512)),
                    ('psa_ai_blocked_subject_keywords', models.TextField(blank=True, help_text='Newline-separated; suggestions are skipped when the ticket subject matches any of these (case-insensitive substring match).')),
                    ('psa_ai_daily_token_limit', models.PositiveIntegerField(default=200000, help_text='Per-organization daily token budget. AI generation stops for the day at this limit.')),
                    ('psa_ai_enabled', models.BooleanField(default=False, help_text='Enable AI Suggested Replies + Suggested Actions on PSA tickets (off by default)')),
                    ('psa_ai_min_confidence', models.DecimalField(decimal_places=2, default=0.75, help_text='Suggestions below this confidence (0–1) are shown collapsed and cannot be one-click approved.', max_digits=4)),
                    ('psa_ai_model_actions', models.CharField(default='claude-haiku-4-5-20251001', help_text='Model for structured action suggestions (Haiku is cheaper and fast)', max_length=80)),
                    ('psa_ai_model_replies', models.CharField(default='claude-sonnet-4-6', help_text='Model for client-facing reply drafts (Sonnet recommended)', max_length=80)),
                    ('psa_ai_provider', models.CharField(default='anthropic', help_text='AI provider — currently only "anthropic" is supported', max_length=30)),
                    ('psa_ai_suggestion_ttl_minutes', models.PositiveIntegerField(default=60, help_text='Suggestions older than this auto-expire (cannot be applied).')),
                    ('psa_ai_voice', models.TextField(blank=True, default='Professional, concise, confident.', help_text='Free-form sentence injected into the system prompt — sets the MSP voice/tone.')),
                ],
                options={
                    'verbose_name': 'System Setting',
                    'verbose_name_plural': 'System Settings',
                    'db_table': 'system_settings',
                },
            ),
            migrations.CreateModel(
                name='ScheduledTask',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('task_type', models.CharField(choices=[('asset_age_check', 'Asset Age Warning Check'), ('cleanup_stuck_scans', 'Cleanup Stuck Security Scans'), ('domain_expiry_check', 'Domain Expiry Check'), ('equipment_catalog_update', 'Equipment Catalog Update'), ('firmware_check', 'Firmware Update Check'), ('password_breach_scan', 'Password Breach Scanning'), ('python_dep_scan', 'Python Dependency Vulnerability Scan'), ('system_warnings_digest', 'System Warnings Digest Email'), ('vault_password_expiry', 'Vault Password Expiry Notifications'), ('prune_monitor_checks', 'Prune Website and WAN Check History'), ('network_config_backup', 'Network Device Config Backup'), ('psa_sync', 'PSA Synchronization'), ('accounting_sync', 'Accounting Sync (QuickBooks Online / Xero)'), ('rmm_sync', 'RMM Synchronization'), ('scheduling_alerts', 'Scheduled Task Alerts'), ('security_scan', 'Automated Security Scan'), ('ssl_expiry_check', 'SSL Certificate Expiry Check'), ('update_check', 'System Update Check'), ('warranty_check', 'Warranty Expiry Check'), ('website_monitoring', 'Website Monitoring Checks'), ('psa_generate_recurring_invoices', 'PSA Recurring Invoices (current period only)'), ('psa_advance_subscription_lifecycle', 'PSA Contract Lifecycle (resume / cancel / expire)'), ('psa_auto_renew_contracts', 'PSA Contract Auto-Renewal'), ('psa_sla_workflow_tick', 'PSA SLA Workflow Tick'), ('psa_escalate_idle_approvals', 'PSA Idle Approval Escalation'), ('psa_run_recurring_purchases', 'PSA Recurring Purchase Requisitions'), ('psa_generate_workflow_suggestions', 'PSA Workflow Suggestions (optional AI)'), ('psa_run_recurring_tickets', 'PSA Recurring Tickets'), ('psa_poll_email', 'PSA Email-to-Ticket Polling'), ('psa_send_outbound', 'PSA Outbound Email Retry Worker'), ('psa_auto_replenish_suggestions', 'Stock Minimum Scan'), ('psa_apply_late_fees', 'PSA Late Fees'), ('kb_review_reminders', 'KB Review Reminders'), ('auto_document_field_visits', 'Field Visit Auto-Documentation (GPS)'), ('prune_technician_locations', 'Prune Technician Location History'), ('sync_distributors', 'Distributor Health Probe'), ('run_scheduled_reports', 'Scheduled Reports'), ('poll_security_alerts', 'Security Alert Polling'), ('check_incident_sla_breaches', 'Security Incident SLA Breach Check'), ('recompute_exposure_scores', 'Security Exposure Score Recompute'), ('assets_warranty_alerts', 'Asset Warranty Expiry Emails'), ('assets_capture_baselines', 'Asset Configuration Baselines'), ('assets_generate_remediation_suggestions', 'Asset Remediation Suggestions (optional AI)'), ('send_compliance_recertifications', 'Compliance Recertification Reminders'), ('sync_network_assets', 'Network Device Asset Sync'), ('update_geoip_db', 'GeoIP Country Database Refresh'), ('check_wans', 'WAN Connection Checks'), ('poll_analysis_jobs', 'Ticket AI Analysis Job Recovery (optional AI)'), ('run_migration_rehearsals', 'IT Glue / Hudu Migration Rehearsal Worker'), ('send_security_digests', 'Security Alert Weekly Digest (customer contacts)'), ('psa_purge_secure_replies', 'Erase Expired Secure Ticket Replies'), ('agreement_reminders', 'Agreement Signature Reminders'), ('kb_link_check', 'KB Dead Link Check'), ('ldap_group_sync', 'LDAP Group Mapping Sync'), ('office_purge_quarantine', 'Purge Office Quarantine'), ('office_managed_operations', 'Managed ONLYOFFICE Operations'), ('upgrade_backup_prune', 'Pre-upgrade Backup Cleanup'), ('snyk_cli_update_check', 'Snyk CLI Update Check'), ('contracts_jobs', 'Contract Jobs'), ('contracts_maintenance', 'Contract Reminders and Expirations'), ('m365_edit_sessions', 'Microsoft 365 Edit Sessions'), ('pulse_send_due', 'Pulse Check Scheduled Sends')], max_length=50, unique=True)),
                    ('description', models.TextField(blank=True)),
                    ('enabled', models.BooleanField(default=True, help_text='Enable/disable this scheduled task')),
                    ('interval_minutes', models.PositiveIntegerField(default=5, help_text='How often to run this task (in minutes)')),
                    ('last_run_at', models.DateTimeField(blank=True, help_text='When the last run started', null=True)),
                    ('next_run_at', models.DateTimeField(blank=True, help_text='Next scheduled execution time', null=True)),
                    ('last_status', models.CharField(choices=[('failed', 'Failed'), ('pending', 'Pending'), ('running', 'Running'), ('success', 'Success')], default='pending', max_length=20)),
                    ('last_error', models.TextField(blank=True, help_text='Last error message if failed')),
                    ('run_count', models.PositiveIntegerField(default=0, help_text='Total number of executions')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                ],
                options={
                    'db_table': 'scheduled_tasks',
                    'ordering': ['task_type'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('core', '0011_add_update_check_task').Migration.operations[0],  # RunPython
        migrations.CreateModel(
            name='SnykScan',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('scan_id', models.CharField(help_text='Unique scan identifier', max_length=100, unique=True)),
                ('status', models.CharField(choices=[('cancelled', 'Cancelled'), ('completed', 'Completed'), ('failed', 'Failed'), ('pending', 'Pending'), ('running', 'Running'), ('timeout', 'Timed Out')], default='pending', max_length=20)),
                ('started_at', models.DateTimeField(auto_now_add=True)),
                ('completed_at', models.DateTimeField(blank=True, null=True)),
                ('duration_seconds', models.IntegerField(blank=True, help_text='Scan duration in seconds', null=True)),
                ('total_vulnerabilities', models.IntegerField(default=0)),
                ('critical_count', models.IntegerField(default=0)),
                ('high_count', models.IntegerField(default=0)),
                ('medium_count', models.IntegerField(default=0)),
                ('low_count', models.IntegerField(default=0)),
                ('scan_output', models.TextField(blank=True, help_text='Full Snyk scan output')),
                ('error_message', models.TextField(blank=True, help_text='Error message if scan failed')),
                ('severity_threshold', models.CharField(choices=[('critical', 'Critical'), ('high', 'High'), ('low', 'Low'), ('medium', 'Medium')], default='high', max_length=20)),
                ('project_path', models.CharField(default='/home/administrator', max_length=500)),
                ('vulnerabilities', models.JSONField(blank=True, default=dict, help_text='Detailed vulnerability information')),
                ('triggered_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='snyk_scans', to=settings.AUTH_USER_MODEL)),
                ('cancel_requested', models.BooleanField(default=False, help_text='User requested cancellation')),
                ('new_vulnerabilities_count', models.IntegerField(default=0, help_text='New vulnerabilities not in previous scan')),
                ('recurring_vulnerabilities_count', models.IntegerField(default=0, help_text='Vulnerabilities present in previous scan')),
                ('resolved_vulnerabilities_count', models.IntegerField(default=0, help_text='Vulnerabilities resolved since last scan')),
            ],
            options={
                'db_table': 'snyk_scans',
                'ordering': ['-started_at'],
                'indexes': [models.Index(fields=['-started_at'], name='snyk_scans_started_0a5284_idx'), models.Index(fields=['status'], name='snyk_scans_status_3ec6a4_idx'), models.Index(fields=['critical_count', 'high_count'], name='snyk_scans_critica_ed64b6_idx')],
            },
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('core', '0017_auto_apply_gunicorn_fix').Migration.operations[0],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='FirewallSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('ip_firewall_enabled', models.BooleanField(default=False, help_text='Enable IP-based firewall')),
                    ('ip_firewall_mode', models.CharField(choices=[('allowlist', 'Allow List (block all except listed IPs)'), ('blocklist', 'Block List (allow all except listed IPs)')], default='blocklist', help_text='Firewall operation mode', max_length=20)),
                    ('geoip_firewall_enabled', models.BooleanField(default=False, help_text='Enable GeoIP country-based firewall')),
                    ('geoip_firewall_mode', models.CharField(choices=[('allowlist', 'Allow List (block all except listed countries)'), ('blocklist', 'Block List (allow all except listed countries)')], default='blocklist', help_text='GeoIP operation mode', max_length=20)),
                    ('bypass_for_staff', models.BooleanField(default=True, help_text='Allow staff users to bypass firewall rules')),
                    ('bypass_for_api', models.BooleanField(default=False, help_text='Allow API requests to bypass firewall rules')),
                    ('log_blocked_requests', models.BooleanField(default=True, help_text='Log all blocked requests to audit log')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='firewall_settings_updates', to=settings.AUTH_USER_MODEL)),
                    ('portal_geoip_mode', models.CharField(choices=[('inherit', 'Same as the staff backend'), ('off', 'No country restriction'), ('allowlist', 'Allow List (block all except the portal countries)'), ('blocklist', 'Block List (allow all except the portal countries)')], default='inherit', help_text='Country policy for the customer portal and customer-facing links', max_length=20)),
                ],
                options={
                    'verbose_name': 'Firewall Settings',
                    'verbose_name_plural': 'Firewall Settings',
                    'db_table': 'firewall_settings',
                },
            ),
            migrations.CreateModel(
                name='FirewallCountryRule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('country_code', models.CharField(help_text='2-letter ISO country code (e.g., US, GB, CN)', max_length=2)),
                    ('country_name', models.CharField(help_text='Country name for display', max_length=100)),
                    ('is_active', models.BooleanField(default=True, help_text='Enable/disable this rule')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_country_rules', to=settings.AUTH_USER_MODEL)),
                    ('surface', models.CharField(choices=[('staff', 'Staff backend'), ('portal', 'Customer portal')], default='staff', help_text='Staff backend or customer portal country list', max_length=10)),
                ],
                options={
                    'db_table': 'firewall_country_rules',
                    'ordering': ['country_name'],
                    'indexes': [models.Index(fields=['is_active', 'country_code'], name='firewall_co_is_acti_bda094_idx')],
                    'unique_together': {('country_code',)},
                },
            ),
            migrations.CreateModel(
                name='FirewallIPRule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('ip_address', models.CharField(help_text='IP address or CIDR range (e.g., 192.168.1.100 or 192.168.0.0/16)', max_length=50)),
                    ('description', models.CharField(blank=True, help_text='Optional description (e.g., "Office Network", "VPN Gateway")', max_length=255)),
                    ('is_active', models.BooleanField(default=True, help_text='Enable/disable this rule')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_ip_rules', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'firewall_ip_rules',
                    'ordering': ['ip_address'],
                    'indexes': [models.Index(fields=['is_active', 'ip_address'], name='firewall_ip_is_acti_2f9510_idx')],
                },
            ),
            migrations.CreateModel(
                name='FirewallLog',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('ip_address', models.GenericIPAddressField()),
                    ('country_code', models.CharField(blank=True, max_length=2)),
                    ('country_name', models.CharField(blank=True, max_length=100)),
                    ('block_reason', models.CharField(choices=[('country_blocklist', 'Country in blocklist'), ('country_not_in_allowlist', 'Country not in allowlist'), ('geoip_lookup_failed', 'GeoIP lookup failed'), ('ip_blocklist', 'IP in blocklist'), ('ip_not_in_allowlist', 'IP not in allowlist')], max_length=50)),
                    ('request_path', models.CharField(max_length=500)),
                    ('request_method', models.CharField(max_length=10)),
                    ('user_agent', models.TextField(blank=True)),
                    ('timestamp', models.DateTimeField(auto_now_add=True)),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='firewall_blocks', to=settings.AUTH_USER_MODEL)),
                    ('surface', models.CharField(blank=True, default='', max_length=10)),
                ],
                options={
                    'db_table': 'firewall_logs',
                    'ordering': ['-timestamp'],
                    'indexes': [models.Index(fields=['-timestamp'], name='firewall_lo_timesta_1234f9_idx'), models.Index(fields=['ip_address', '-timestamp'], name='firewall_lo_ip_addr_ede97e_idx'), models.Index(fields=['country_code', '-timestamp'], name='firewall_lo_country_504018_idx')],
                },
            ),
            migrations.CreateModel(
                name='SecureNoteAccessLog',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('accessed_at', models.DateTimeField(auto_now_add=True)),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('user_agent', models.TextField(blank=True)),
                    ('country', models.CharField(blank=True, max_length=100)),
                    ('city', models.CharField(blank=True, max_length=100)),
                    ('secure_note', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='access_logs', to='core.securenote')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='secure_note_accesses', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'secure_note_access_logs',
                    'ordering': ['-accessed_at'],
                    'indexes': [models.Index(fields=['secure_note', '-accessed_at'], name='secure_note_secure__d8146c_idx'), models.Index(fields=['-accessed_at'], name='secure_note_accesse_9a4f49_idx')],
                },
            ),
            migrations.CreateModel(
                name='Webhook',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(help_text='Descriptive name for this webhook', max_length=255)),
                    ('url', models.URLField(help_text='URL to send webhook POST requests to', max_length=500)),
                    ('events', models.JSONField(default=list, help_text='List of event types to trigger this webhook')),
                    ('secret', vault.secret_fields.EncryptedTextField(blank=True, help_text='Secret key for signing webhook payloads (optional, encrypted)')),
                    ('is_active', models.BooleanField(default=True, help_text='Enable/disable this webhook')),
                    ('custom_headers', vault.secret_fields.EncryptedJSONField(blank=True, default=dict, help_text='Custom HTTP headers to include in requests (e.g., Authorization). Encrypted at rest.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_webhooks', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='Organization this webhook belongs to', on_delete=django.db.models.deletion.CASCADE, related_name='webhooks', to='core.organization')),
                ],
                options={
                    'db_table': 'webhooks',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'is_active'], name='webhooks_organiz_211990_idx')],
                },
            ),
            migrations.CreateModel(
                name='WebhookDelivery',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('event_type', models.CharField(max_length=50)),
                    ('payload', models.JSONField(help_text='The JSON payload sent to the webhook')),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('success', 'Success'), ('failed', 'Failed')], default='pending', max_length=20)),
                    ('response_code', models.IntegerField(blank=True, null=True)),
                    ('response_body', models.TextField(blank=True)),
                    ('error_message', models.TextField(blank=True)),
                    ('delivered_at', models.DateTimeField(auto_now_add=True)),
                    ('duration_ms', models.IntegerField(blank=True, help_text='Request duration in milliseconds', null=True)),
                    ('webhook', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='deliveries', to='core.webhook')),
                ],
                options={
                    'verbose_name_plural': 'Webhook deliveries',
                    'db_table': 'webhook_deliveries',
                    'ordering': ['-delivered_at'],
                    'indexes': [models.Index(fields=['webhook', '-delivered_at'], name='webhook_del_webhook_d0d563_idx'), models.Index(fields=['status'], name='webhook_del_status_269a2c_idx')],
                },
            ),
            migrations.CreateModel(
                name='SystemPackageScan',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('scan_date', models.DateTimeField(auto_now_add=True)),
                    ('package_manager', models.CharField(help_text='Package manager used (apt, yum, dnf, pacman)', max_length=50)),
                    ('total_packages', models.IntegerField(default=0)),
                    ('upgradeable_packages', models.IntegerField(default=0)),
                    ('security_updates', models.IntegerField(default=0)),
                    ('scan_data', models.JSONField(default=dict, help_text='Full scan results including package details')),
                ],
                options={
                    'db_table': 'system_package_scans',
                    'ordering': ['-scan_date'],
                    'indexes': [models.Index(fields=['-scan_date'], name='system_pack_scan_da_4cbddf_idx')],
                },
            ),
            migrations.CreateModel(
                name='SupportRating',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('category', models.CharField(choices=[('application', 'Application'), ('network', 'Network'), ('customer', 'Customer / Users'), ('hardware', 'Hardware'), ('overall', 'Overall')], max_length=20)),
                    ('rating', models.PositiveSmallIntegerField(choices=[(1, 'Low'), (2, 'Moderate'), (3, 'Elevated'), (4, 'High'), (5, 'Critical')])),
                    ('notes', models.CharField(blank=True, max_length=255)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='support_ratings', to='core.organization')),
                    ('rated_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'support_ratings',
                    'ordering': ['category'],
                    'unique_together': {('organization', 'category')},
                },
            ),
            migrations.CreateModel(
                name='ConsultRequest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=255)),
                    ('email', models.EmailField(max_length=254)),
                    ('company', models.CharField(blank=True, max_length=255)),
                    ('phone', models.CharField(blank=True, max_length=50)),
                    ('areas_of_interest', models.TextField(blank=True, help_text='Comma-separated area keys')),
                    ('description', models.TextField(blank=True, help_text='Tell us about your situation')),
                    ('best_time', models.CharField(blank=True, help_text='Best time to reach you', max_length=100)),
                    ('heard_from', models.CharField(blank=True, help_text='How did you hear about us?', max_length=255)),
                    ('submitted_at', models.DateTimeField(auto_now_add=True)),
                    ('is_read', models.BooleanField(default=False)),
                    ('notes', models.TextField(blank=True, help_text='Internal notes')),
                ],
                options={
                    'db_table': 'consult_requests',
                    'ordering': ['-submitted_at'],
                },
            ),
            migrations.CreateModel(
                name='PythonPackageScan',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('scan_date', models.DateTimeField(auto_now_add=True)),
                    ('total_packages', models.IntegerField(default=0)),
                    ('vulnerable_packages', models.IntegerField(default=0, help_text='Distinct packages with at least one vuln')),
                    ('total_vulnerabilities', models.IntegerField(default=0, help_text='Total vuln findings (a package can have multiple)')),
                    ('critical_count', models.IntegerField(default=0)),
                    ('high_count', models.IntegerField(default=0)),
                    ('medium_count', models.IntegerField(default=0)),
                    ('low_count', models.IntegerField(default=0)),
                    ('unknown_count', models.IntegerField(default=0)),
                    ('scan_succeeded', models.BooleanField(default=True)),
                    ('scan_error', models.TextField(blank=True)),
                    ('scan_data', models.JSONField(default=dict, help_text='Full pip-audit results: list of {name, version, vulns: [{id, fix_versions, severity, summary}]}')),
                ],
                options={
                    'db_table': 'python_package_scans',
                    'ordering': ['-scan_date'],
                    'indexes': [models.Index(fields=['-scan_date'], name='python_pack_scan_da_05e073_idx')],
                },
            ),
            migrations.CreateModel(
                name='SystemWarningNotification',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('warning_id', models.CharField(help_text='Stable warning id from system_warnings.collect_system_warnings()', max_length=200, unique=True)),
                    ('severity', models.CharField(max_length=20)),
                    ('title', models.TextField()),
                    ('notified_at', models.DateTimeField(auto_now_add=True)),
                    ('recipients_count', models.IntegerField(default=0)),
                ],
                options={
                    'db_table': 'system_warning_notifications',
                    'ordering': ['-notified_at'],
                    'indexes': [models.Index(fields=['-notified_at'], name='system_warn_notifie_a08051_idx')],
                },
            ),
            migrations.CreateModel(
                name='BetaTesterRequest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('google_account_email', models.EmailField(help_text='The Gmail address signed into Play Store on the device that will install the beta.', max_length=254)),
                    ('company', models.CharField(blank=True, max_length=200)),
                    ('role', models.CharField(blank=True, max_length=200)),
                    ('message', models.TextField(blank=True)),
                    ('heard_from', models.CharField(blank=True, max_length=200)),
                    ('status', models.CharField(choices=[('pending', 'Pending review'), ('approved', 'Approved (give me the URL)'), ('added_to_play', 'Added to Play Console'), ('rejected', 'Rejected')], default='pending', max_length=20)),
                    ('submitted_at', models.DateTimeField(auto_now_add=True)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('decision_note', models.CharField(blank=True, max_length=500)),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('user_agent', models.CharField(blank=True, max_length=500)),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='beta_tester_decisions', to=settings.AUTH_USER_MODEL)),
                    ('source_install', models.CharField(blank=True, max_length=255)),
                ],
                options={
                    'db_table': 'core_beta_tester_requests',
                    'ordering': ['-submitted_at'],
                    'indexes': [models.Index(fields=['status', '-submitted_at'], name='core_beta_t_status_67f992_idx'), models.Index(fields=['google_account_email'], name='core_beta_t_google__86c0c8_idx')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='snykscan',
            name='project_path',
            field=models.CharField(default='', max_length=500),
        ),
        migrations.AddField(
            model_name='snykscan',
            name='scan_type',
            field=models.CharField(choices=[('open_source', 'Open Source (Dependencies)'), ('code', 'Code (SAST)'), ('container', 'Container (Docker)'), ('iac', 'Infrastructure as Code')], default='open_source', help_text='Type of Snyk product used for this scan', max_length=20),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='organization',
            name='organization_type',
            field=models.CharField(blank=True, choices=[('', 'Not Specified'), ('fully_managed', 'Fully Managed'), ('break_fix', 'Break/Fix'), ('co_managed', 'Co-Managed'), ('consulting', 'Consulting Only'), ('project_based', 'Project-Based'), ('internal', 'Internal / Staff'), ('other', 'Other')], default='', help_text='Client service type', max_length=50),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_ai_anthropic_api_key',
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_ai_model_actions',
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_ai_model_replies',
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_ai_provider',
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_ai_max_output_tokens',
            field=models.PositiveIntegerField(default=2000, help_text='Hard cap on a single AI response — prevents runaway costs / over-long replies.'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_ai_per_user_daily_limit',
            field=models.PositiveIntegerField(default=50000, help_text='Per-user daily token cap (anti-abuse — one user cannot drain the org pool).'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_ai_per_user_rate_per_min',
            field=models.PositiveIntegerField(default=10, help_text='Max AI generations per user per minute (anti-abuse).'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_default_currency',
            field=models.CharField(default='USD', help_text='Default currency for new invoices (ISO 4217 code).', max_length=8),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_default_tax_rate',
            field=models.DecimalField(decimal_places=4, default=0, help_text='Default tax rate for new quotes / invoices (e.g. 0.0875 for 8.75%). Each quote/invoice can still override.', max_digits=5),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='crm_enabled',
            field=models.BooleanField(default=False, help_text='Enable CRM / sales pipeline (leads, opportunities, campaigns, commissions). Off by default.'),
        ),
        migrations.AddField(
            model_name='organization',
            name='billing_markup_pct',
            field=models.DecimalField(decimal_places=2, default=0, help_text='Optional markup % applied to time entries logged by techs from this partner org when billed back to the originating client. 0 = no markup.', max_digits=5),
        ),
        migrations.AddField(
            model_name='organization',
            name='is_outsourcing_partner',
            field=models.BooleanField(default=False, help_text='When true, this org can receive outsourced tickets via the share-ticket-to-partner endpoint. Requires partner_secret.'),
        ),
        migrations.AddField(
            model_name='organization',
            name='partner_endpoint_url',
            field=models.URLField(blank=True, help_text='Inbound webhook URL on the partner side that should receive ticket-share notifications.'),
        ),
        migrations.AddField(
            model_name='organization',
            name='partner_secret',
            field=models.CharField(blank=True, help_text='HMAC shared secret for verifying inbound webhook payloads. Auto-generated when is_outsourcing_partner flips to True.', max_length=64),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='organization',
            name='organization_type',
            field=models.CharField(blank=True, choices=[('', 'Not Specified'), ('fully_managed', 'Fully Managed'), ('break_fix', 'Break/Fix'), ('co_managed', 'Co-Managed'), ('consulting', 'Consulting Only'), ('project_based', 'Project-Based'), ('internal', 'Internal / Staff'), ('subcontractor', 'Subcontractor / Outsourcing Partner'), ('other', 'Other')], default='', help_text='Client service type', max_length=50),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_csat_enabled',
            field=models.BooleanField(default=False, help_text='Email a 1-5 star CSAT survey link to the requester when a ticket is resolved/closed. Off by default — enable after vetting your post-close email content.'),
        ),
        migrations.AddField(
            model_name='organization',
            name='portal_primary_color',
            field=models.CharField(blank=True, help_text="v3.17.233: hex color (e.g. #0d6efd) used as the primary accent on this org's customer portal pages. Empty = fall back to the system default.", max_length=20),
        ),
        migrations.AddField(
            model_name='organization',
            name='parent',
            field=models.ForeignKey(blank=True, help_text="Parent organization. Use for branch / division / subsidiary structures. The parent's queries see descendants' rows; descendants stay scoped to themselves.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='children', to='core.organization'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_portal_announcements_enabled',
            field=models.BooleanField(default=False, help_text='Render portal announcements on the customer portal home and expose the dismiss endpoint.'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_portal_customer_approvals_enabled',
            field=models.BooleanField(default=False, help_text='Show pending PSAApproval rows flagged is_client_approval to portal users + accept their decisions.'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_portal_escalation_enabled',
            field=models.BooleanField(default=False, help_text='Let portal users escalate one of their tickets directly (stamps escalated_at/by/reason + posts a public comment).'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_portal_voting_enabled',
            field=models.BooleanField(default=False, help_text='Let portal users "I\'m affected too" vote on tickets they can see.'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='invoice_approval_overage_pct',
            field=models.PositiveIntegerField(default=0, help_text='Auto-flag invoices when their source contract is at >= this consumed-percent. 0 = disabled.'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='invoice_approval_threshold_total',
            field=models.DecimalField(decimal_places=2, default=0, help_text='Auto-flag invoices for manager approval when total >= this dollar amount. 0 = disabled.', max_digits=12),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='quote_approval_threshold_total',
            field=models.DecimalField(decimal_places=2, default=0, help_text="Auto-create a PSAApproval chain when a Quote's total >= this dollar amount. 0 = disabled.", max_digits=12),
        ),
        migrations.AddField(
            model_name='organization',
            name='region',
            field=models.CharField(blank=True, help_text='Region / area tag — drives the multi-location report grouping. Free-text, normalized to lowercase for grouping.', max_length=80),
        ),
        migrations.AddField(
            model_name='organization',
            name='sla_overrides',
            field=models.JSONField(blank=True, default=dict, help_text='Per-priority SLA override map: {"P1": {"response_minutes": 15, "resolution_minutes": 240}}. Empty = inherit from contract / queue defaults.'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='late_fee_min_days_overdue',
            field=models.PositiveIntegerField(default=15, help_text='Days past due_date before a late fee is applied.'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='late_fee_pct',
            field=models.DecimalField(decimal_places=2, default=0, help_text='Late fee percent of overdue balance (e.g. 1.5 = 1.5%%). 0 = disabled.', max_digits=5),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_auto_push_recurring_invoices',
            field=models.BooleanField(default=False, help_text="When True, the recurring-invoice cron also pushes each newly-generated draft Invoice to the org's configured sync-enabled AccountingConnection. Off by default."),
        ),
        migrations.AddField(
            model_name='organization',
            name='exposure_score',
            field=models.PositiveIntegerField(default=0, help_text='Cached rolling security exposure score (0–1000). Recomputed by `manage.py recompute_exposure_scores`. Severity-weighted sum of open SecurityAlerts + open Vulnerabilities, scaled by asset count.'),
        ),
        migrations.AddField(
            model_name='organization',
            name='exposure_score_updated_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='geoip_map_background_image',
            field=models.ImageField(blank=True, help_text="Backdrop image used when the mode is 'image'.", null=True, upload_to='branding/geoip/'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='geoip_map_background_mode',
            field=models.CharField(choices=[('pattern', 'Colour pattern'), ('random', 'Random (a different pattern each visit)'), ('image', 'Uploaded image')], default='pattern', help_text='Backdrop behind the GeoIP world map.', max_length=20),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='geoip_map_background_pattern',
            field=models.CharField(choices=[('slate', 'Slate'), ('ocean', 'Ocean'), ('midnight', 'Midnight'), ('terrain', 'Terrain'), ('sunset', 'Sunset'), ('mono', 'Mono')], default='slate', help_text="Which colour pattern to use when the mode is 'pattern'.", max_length=40),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='background_color',
            field=models.CharField(blank=True, default='#1a1a2e', help_text='Hex colour used when the colour style is solid.', max_length=7),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='background_color_style',
            field=models.CharField(choices=[('solid', 'Solid colour'), ('preset', 'Preset pattern')], default='solid', help_text="Solid colour or preset pattern, when the policy is 'colour'.", max_length=20),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='background_image',
            field=models.ImageField(blank=True, help_text="Background image used when the policy is 'static image'.", null=True, upload_to='branding/backgrounds/'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='background_policy',
            field=models.CharField(choices=[('user', 'User controlled — each person picks their own'), ('image', 'Static image — one uploaded image for everyone'), ('color', 'Colour or pattern — one look for everyone'), ('random', 'Random images — a different image each page load')], default='user', help_text="Who decides the app background. Anything other than 'user controlled' overrides every user's own setting.", max_length=20),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='background_preset',
            field=models.CharField(blank=True, choices=[('abstract-1', 'Purple Gradient'), ('abstract-2', 'Blue Gradient'), ('abstract-3', 'Orange Coral'), ('abstract-4', 'Teal Wave'), ('abstract-5', 'Pink Nebula'), ('abstract-6', 'Cyan Fluid'), ('abstract-7', 'Red Geometric'), ('abstract-8', 'Blue Teal'), ('abstract-9', 'Yellow Gold'), ('abstract-10', 'Indigo Dark'), ('abstract-11', 'Magenta Flow'), ('abstract-12', 'Navy Space')], default='abstract-1', help_text='Which preset pattern to use when the colour style is preset.', max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='background_color_style',
            field=models.CharField(choices=[('solid', 'Solid colour'), ('preset', 'Preset pattern')], default='preset', help_text="Solid colour or preset pattern, when the policy is 'colour'.", max_length=20),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='background_policy',
            field=models.CharField(choices=[('user', 'User controlled — each person picks their own'), ('image', 'Static image — one uploaded image for everyone'), ('color', 'Colour or pattern — one look for everyone'), ('random', 'Random images — a different image each page load')], default='color', help_text="Who decides the app background. Anything other than 'user controlled' overrides every user's own setting.", max_length=20),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='background_preset',
            field=models.CharField(blank=True, choices=[('abstract-1', 'Purple Gradient'), ('abstract-2', 'Blue Gradient'), ('abstract-3', 'Orange Coral'), ('abstract-4', 'Teal Wave'), ('abstract-5', 'Pink Nebula'), ('abstract-6', 'Cyan Fluid'), ('abstract-7', 'Red Geometric'), ('abstract-8', 'Blue Teal'), ('abstract-9', 'Yellow Gold'), ('abstract-10', 'Indigo Dark'), ('abstract-11', 'Magenta Flow'), ('abstract-12', 'Navy Space')], default='abstract-12', help_text='Which preset pattern to use when the colour style is preset.', max_length=40),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='background_policy',
            field=models.CharField(choices=[('user', 'User controlled — each person picks their own'), ('image', 'Static image — one uploaded image for everyone'), ('color', 'Colour or pattern — one look for everyone'), ('random', 'Random images — a different image each page load')], default='user', help_text="Who decides the app background. Anything other than 'user controlled' overrides every user's own setting.", max_length=20),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='psa_closeout_require_time',
            field=models.BooleanField(default=False, help_text='Refuse to resolve/close a PSA ticket that has no time logged against it.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='organization',
            name='partner_secret',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='HMAC shared secret for verifying inbound webhook payloads. Auto-generated when is_outsourcing_partner flips to True.'),
        ),
        migrations.AlterField(
            model_name='securenote',
            name='encrypted_content',
            field=vault.secret_fields.SealedTextField(legacy='v1'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='azure_ad_client_secret',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Client secret (encrypted)', legacy='auto'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='dell_api_key',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Dell TechDirect API key for warranty lookups (encrypted)'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='github_pat',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='GitHub Personal Access Token for bug reporting (encrypted)', legacy='auto'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='hp_client_secret',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='HP API client secret for warranty lookups (encrypted)'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='ldap_bind_password',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Password for bind DN (encrypted)', legacy='auto'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='lenovo_client_secret',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Lenovo warranty API client secret (encrypted)'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='sms_auth_token',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='SMS provider auth token (encrypted)', legacy='auto'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='smtp_password',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='SMTP password (encrypted)', legacy='auto'),
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='snyk_api_token',
            field=vault.secret_fields.EncryptedTextField(blank=True, help_text='Snyk API token for vulnerability scanning (encrypted)'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[13],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[14],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[15],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[16],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[17],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[18],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[19],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[20],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[21],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[22],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[23],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[24],  # RunPython
        _historical('core', '0073_encrypt_secrets_at_rest').Migration.operations[25],  # RunPython
        migrations.AddField(
            model_name='systemsetting',
            name='ldap_attr_email',
            field=models.CharField(blank=True, default='mail', help_text='Directory attribute mapped to email', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ldap_attr_first_name',
            field=models.CharField(blank=True, default='givenName', help_text='Directory attribute mapped to first name', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ldap_attr_last_name',
            field=models.CharField(blank=True, default='sn', help_text='Directory attribute mapped to last name', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ldap_attr_username',
            field=models.CharField(blank=True, default='sAMAccountName', help_text='Directory attribute used as the local username (falls back to what the user typed)', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ldap_ca_cert_file',
            field=models.CharField(blank=True, default='', help_text='Optional path to a CA bundle (PEM) used to verify the LDAP server certificate', max_length=500),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ldap_group_type',
            field=models.CharField(choices=[('active_directory', 'Active Directory (member, nested groups)'), ('group_of_names', 'groupOfNames (member)'), ('group_of_unique_names', 'groupOfUniqueNames (uniqueMember)'), ('posix', 'posixGroup (memberUid)')], default='active_directory', help_text='How group membership is checked for the required / staff groups', max_length=30),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ldap_staff_group',
            field=models.CharField(blank=True, default='', help_text='Members of this group (DN) sign in as MSP staff; everyone else as organization users', max_length=500),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='ldap_verify_cert',
            field=models.BooleanField(default=True, help_text='Verify the LDAP server TLS certificate (StartTLS / ldaps://). Only turn off for lab servers with self-signed certificates.'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='session_idle_timeout_minutes',
            field=models.PositiveIntegerField(default=60, help_text='Sign out after this many minutes without activity (default: 60)'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='systemsetting',
            name='session_timeout_minutes',
            field=models.PositiveIntegerField(default=480, help_text='Maximum session length in minutes, counted from sign-in (default: 8 hours)'),
        ),
        migrations.AddField(
            model_name='securenote',
            name='link_issued_at',
            field=models.DateTimeField(blank=True, help_text='When the current secret link was created', null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.RenameField(
            model_name='securenote',
            old_name='access_token',
            new_name='access_token_hash',
        ),
        migrations.AlterField(
            model_name='securenote',
            name='access_token_hash',
            field=models.CharField(blank=True, help_text='HMAC-SHA256 of the link-only access token (the token is shown once)', max_length=64, null=True, unique=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('core', '0076_hash_share_link_tokens').Migration.operations[3],  # RunPython
        migrations.CreateModel(
            name='RecentClient',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('switched_at', models.DateTimeField(db_index=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='recent_clients', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'core_recent_clients',
                'ordering': ['-switched_at'],
                'indexes': [models.Index(fields=['user', '-switched_at'], name='core_recent_user_id_0858e2_idx')],
                'unique_together': {('user', 'organization')},
            },
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='latest_release_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='latest_release_version',
            field=models.CharField(blank=True, default='', max_length=32),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='update_channel',
            field=models.CharField(choices=[('stable', 'Stable: latest signed published release'), ('preview', 'Preview: newest commit on main (unreleased)')], default='stable', max_length=10),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('core', '0083_existing_installs_follow_main').Migration.operations[0],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='RecentDevice',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('asset', 'Asset'), ('rmm_device', 'RMM device'), ('hardware', 'Hardware device')], max_length=20)),
                    ('object_id', models.PositiveIntegerField()),
                    ('opened_at', models.DateTimeField(db_index=True)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='recent_devices', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'core_recent_devices',
                    'ordering': ['-opened_at'],
                    'indexes': [models.Index(fields=['user', '-opened_at'], name='core_recent_user_id_8bab81_idx')],
                    'unique_together': {('user', 'kind', 'object_id')},
                },
            ),
            migrations.CreateModel(
                name='SavedView',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('list_key', models.CharField(max_length=40)),
                    ('name', models.CharField(max_length=60)),
                    ('query', models.CharField(blank=True, max_length=1000)),
                    ('is_default', models.BooleanField(default=False)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='saved_views', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'core_saved_views',
                    'ordering': ['list_key', 'name'],
                    'indexes': [models.Index(fields=['user', 'list_key'], name='core_saved__user_id_53896b_idx')],
                    'unique_together': {('user', 'list_key', 'name')},
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_anonymous_ticket_form_enabled',
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_desktop_alerts_enabled',
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_email_to_ticket_enabled',
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_external_alert_ingest_enabled',
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_portal_enabled',
        ),
        migrations.RemoveField(
            model_name='systemsetting',
            name='psa_sms_notifications_enabled',
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('core', '0088_existing_installs_keep_reports_and_secure_notes').Migration.operations[0],  # RunPython
        migrations.AddField(
            model_name='systemsetting',
            name='upgrade_backups_keep',
            field=models.PositiveSmallIntegerField(blank=True, help_text='Verified pre-upgrade backups to keep (at least 1). Blank: UPGRADE_BACKUPS_KEEP, default 5.', null=True),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='upgrade_backups_max_age_days',
            field=models.PositiveIntegerField(blank=True, help_text='Also remove verified pre-upgrade backups older than this many days (the newest is always kept). Blank: no age limit.', null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='snyk_cli_check_error',
            field=models.TextField(blank=True, help_text='Error from the last Snyk CLI version check, if any'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='snyk_cli_checked_at',
            field=models.DateTimeField(blank=True, help_text='When the Snyk CLI version was last checked', null=True),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='snyk_cli_installed_version',
            field=models.CharField(blank=True, help_text='Snyk CLI version found on this server at the last check', max_length=50),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='snyk_cli_latest_version',
            field=models.CharField(blank=True, help_text='Newest Snyk CLI release at the last check', max_length=50),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='snyk_cli_notified_version',
            field=models.CharField(blank=True, help_text='Latest Snyk CLI version superusers were already alerted about', max_length=50),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='firewallcountryrule',
            unique_together=set(),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_hostname',
            field=models.CharField(blank=True, default='', help_text='Dedicated host name for the customer portal, e.g. portal.example.com. Leave empty to serve the portal at /portal/ on the main host.', max_length=253),
        ),
        migrations.AlterUniqueTogether(
            name='firewallcountryrule',
            unique_together={('country_code', 'surface')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='pulse_enabled',
            field=models.BooleanField(default=False, help_text='Enable pulse checks: periodic service-feedback surveys sent to people at client organizations. Off by default.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.CreateModel(
            name='DashboardRoleDefault',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('preset', models.CharField(max_length=20, unique=True)),
                ('layout', models.JSONField(blank=True, default=dict)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'core_dashboard_role_defaults',
                'ordering': ['preset'],
            },
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('core', '0100_update_check_every_15_minutes').Migration.operations[0],  # RunPython
        migrations.AddField(
            model_name='systemsetting',
            name='portal_accent_color',
            field=models.CharField(blank=True, default='', help_text="Default portal accent colour (hex). A customer's own portal colour wins.", max_length=7),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_content_width',
            field=models.CharField(choices=[('standard', 'Standard'), ('wide', 'Wide')], default='standard', max_length=10),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_default_theme',
            field=models.CharField(choices=[('system', "Follow the visitor's system setting"), ('light', 'Light'), ('dark', 'Dark')], default='system', help_text='Used when a signed-in user has not picked a light or dark theme, and on the sign-in pages.', max_length=10),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_login_background',
            field=models.CharField(choices=[('none', 'Standard (soft accent glow)'), ('color', 'Solid colour'), ('image', 'Image')], default='none', help_text='Background of the portal sign-in pages.', max_length=10),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_login_background_color',
            field=models.CharField(blank=True, default='', max_length=7),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_login_background_image',
            field=models.ImageField(blank=True, null=True, upload_to='branding/portal/backgrounds/'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_login_message',
            field=models.TextField(blank=True, default='', help_text='Plain-text welcome message on the portal sign-in page.', max_length=500),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_logo',
            field=models.ImageField(blank=True, help_text='Portal logo, used when the customer has no logo of its own.', null=True, upload_to='branding/portal/'),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_name',
            field=models.CharField(blank=True, default='', help_text='Name shown on portal pages. Blank: the custom company name, else the site name.', max_length=100),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_navigation',
            field=models.CharField(choices=[('top', 'Top bar'), ('side', 'Side navigation on wide screens')], default='top', max_length=10),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_support_email',
            field=models.EmailField(blank=True, default='', max_length=254),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_support_phone',
            field=models.CharField(blank=True, default='', max_length=40),
        ),
        migrations.AddField(
            model_name='systemsetting',
            name='portal_support_url',
            field=models.URLField(blank=True, default='', max_length=500),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='PageFavorite',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('path', models.CharField(max_length=255)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='page_favorites', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'core_page_favorites',
                    'ordering': ['-created_at'],
                    'unique_together': {('user', 'path')},
                },
            ),
            migrations.CreateModel(
                name='RecentPage',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('path', models.CharField(max_length=255)),
                    ('visited_at', models.DateTimeField(db_index=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='recent_pages', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'core_recent_pages',
                    'ordering': ['-visited_at'],
                    'unique_together': {('user', 'path')},
                    'indexes': [models.Index(fields=['user', '-visited_at'], name='core_recent_user_id_2897aa_idx')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='systemsetting',
            name='latest_security_release_version',
            field=models.CharField(blank=True, default='', max_length=32),
        ),
    ]
