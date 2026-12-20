# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 73 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('accounts', '0001_initial'), ('accounts', '0002_userprofile'), ('accounts', '0003_roletemplate_membership_role_template'), ('accounts', '0004_userprofile_global_role_template_and_more'), ('accounts', '0005_add_azure_fields_to_userprofile'), ('accounts', '0006_add_theme_field'), ('accounts', '0007_add_background_settings'), ('accounts', '0008_add_feature_toggles'), ('accounts', '0009_add_preset_background'), ('accounts', '0010_add_solid_color_background'), ('accounts', '0011_add_tooltips_enabled'), ('accounts', '0012_add_time_format'), ('accounts', '0013_update_locale_en_to_en_us'), ('accounts', '0014_add_preferred_organization'), ('accounts', '0015_roletemplate_psa_ai_admin_and_more'), ('accounts', '0016_membership_is_org_admin'), ('accounts', '0017_roletemplate_psa_ai_request_triage'), ('accounts', '0018_userprofile_notify_assigned_email_and_more'), ('accounts', '0019_roletemplate_kb_perms'), ('accounts', '0020_roletemplate_billing_record_payments_and_more'), ('accounts', '0021_roletemplate_procurement_approve_pr_and_more'), ('accounts', '0022_roletemplate_crm_create_lead_and_more'), ('accounts', '0023_roletemplate_change_approve_cab_and_more'), ('accounts', '0024_roletemplate_problem_assign_and_more'), ('accounts', '0025_roletemplate_vault_manage_access_rules'), ('accounts', '0026_roletemplate_catalog_approve_change_and_more'), ('accounts', '0027_roletemplate_outsourcing_share_tickets'), ('accounts', '0028_roletemplate_security_alerts_acknowledge_and_more'), ('accounts', '0029_userprofile_quick_actions_config'), ('accounts', '0030_userprofile_portal_notify_csat_invite_and_more'), ('accounts', '0031_userprofile_portal_notify_sms_status_change'), ('accounts', '0032_roletemplate_vault_extension_offline_cache_and_more'), ('accounts', '0033_add_ticket_permissions'), ('accounts', '0034_alter_userprofile_background_mode_and_more'), ('accounts', '0035_roletemplate_network_discovery_generate'), ('accounts', '0036_encrypt_otp_secrets'), ('accounts', '0037_userprofile_shortcut_pins'), ('accounts', '0038_roletemplate_reveal_off_by_default'), ('accounts', '0039_roletemplate_routing_manage_rules_and_more'), ('accounts', '0040_keep_monitoring_integrations_access'), ('accounts', '0041_ldap_group_mapping'), ('accounts', '0042_roletemplate_rmm_tier'), ('accounts', '0043_userprofile_ldap_groups_checked_at'), ('accounts', '0044_keep_file_upload_delete_access'), ('accounts', '0045_roles_access_program'), ('accounts', '0046_roles_access_seed_and_review'), ('accounts', '0047_roletemplate_office_edit_in_m365'), ('accounts', '0048_ui_density_dashboard_prefs'), ('accounts', '0049_everyone_on_professional_dark'), ('accounts', '0050_dashboard_global_layout'), ('accounts', '0051_azure_sso_identity_link'), ('accounts', '0052_user_session_epoch'), ('accounts', '0053_roletemplate_manage_sso_settings'), ('accounts', '0054_payment_permissions'), ('accounts', '0055_roletemplate_manage_tax_settings'), ('accounts', '0056_pricing_permissions'), ('accounts', '0057_app_connection_permissions'), ('accounts', '0058_roletemplate_view_profitability'), ('accounts', '0059_roletemplate_backup_monitoring'), ('accounts', '0060_roletemplate_manage_health_score_settings'), ('accounts', '0061_roletemplate_act_on_pricing_recommendations'), ('accounts', '0062_roletemplate_manage_licensing'), ('accounts', '0063_roletemplate_manage_customer_onboarding'), ('accounts', '0064_roletemplate_events_permissions'), ('accounts', '0065_builtin_role_display_names'), ('accounts', '0066_authzgeneration'), ('accounts', '0067_userprofile_last_global_view_at'), ('accounts', '0068_userprofile_workspace_level'), ('accounts', '0069_alter_userprofile_theme'), ('accounts', '0070_email_digest_items'), ('accounts', '0071_profile_dispatch_preferences'), ('accounts', '0072_profile_workspace_tucked_tabs'), ('accounts', '0073_retire_classic_dashboard')]

    initial = True

    dependencies = [
        ('core', '0094_scheduledtask_choices_office_and_667'),
        ('otp_static', '0003_add_timestamps'),
        ('otp_totp', '0003_add_timestamps'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='Membership',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('role', models.CharField(choices=[('admin', 'Admin'), ('editor', 'Editor'), ('owner', 'Owner'), ('readonly', 'Read-Only')], default='readonly', max_length=20)),
                    ('is_active', models.BooleanField(default=True)),
                    ('invited_at', models.DateTimeField(auto_now_add=True)),
                    ('invited_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='invited_memberships', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='memberships', to='core.organization')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='memberships', to=settings.AUTH_USER_MODEL)),
                    ('role_template', models.ForeignKey(blank=True, help_text='Granular role template (overrides simple role if set)', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='memberships', to='accounts.roletemplate')),
                    ('is_org_admin', models.BooleanField(default=False, help_text='Org Admin: lets a portal user manage which other members of the same organization can access vault items shared in `org_admin_managed` mode. Independent of the staff Admin role; only meaningful for client portal users.')),
                ],
                options={
                    'db_table': 'memberships',
                    'ordering': ['-created_at'],
                    'unique_together': {('user', 'organization')},
                },
            ),
            migrations.CreateModel(
                name='UserProfile',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('phone', models.CharField(blank=True, max_length=50)),
                    ('title', models.CharField(blank=True, help_text='Job title', max_length=100)),
                    ('department', models.CharField(blank=True, max_length=100)),
                    ('avatar', models.ImageField(blank=True, null=True, upload_to='avatars/')),
                    ('timezone', models.CharField(default='UTC', max_length=50)),
                    ('locale', models.CharField(choices=[('en', 'English'), ('fr', 'French'), ('de', 'German'), ('es', 'Spanish')], default='en', max_length=10)),
                    ('two_factor_enabled', models.BooleanField(default=False)),
                    ('two_factor_method', models.CharField(blank=True, choices=[('totp', 'Authenticator App'), ('email', 'Email'), ('sms', 'SMS')], default='totp', max_length=20)),
                    ('last_login_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('failed_login_attempts', models.IntegerField(default=0)),
                    ('account_locked_until', models.DateTimeField(blank=True, null=True)),
                    ('email_notifications', models.BooleanField(default=True)),
                    ('notification_frequency', models.CharField(choices=[('daily', 'Daily Digest'), ('hourly', 'Hourly Digest'), ('realtime', 'Real-time'), ('weekly', 'Weekly Digest')], default='realtime', max_length=20)),
                    ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='profile', to=settings.AUTH_USER_MODEL)),
                    ('global_role_template', models.ForeignKey(blank=True, help_text='For staff users: role template that applies globally across all organizations', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='staff_users', to='accounts.roletemplate')),
                    ('user_type', models.CharField(choices=[('org_user', 'Organization User (Client)'), ('staff', 'Staff User (MSP Tech)')], default='org_user', help_text='Staff users have global access across all organizations. Org users only see their assigned organizations.', max_length=20)),
                    ('auth_source', models.CharField(choices=[('azure_ad', 'Azure AD / Microsoft Entra ID'), ('ldap', 'LDAP/Active Directory'), ('local', 'Local')], default='local', help_text='Authentication source for this user', max_length=20)),
                    ('azure_ad_oid', models.CharField(blank=True, default='', help_text='Azure AD Object ID (OID)', max_length=255)),
                    ('theme', models.CharField(choices=[('dark', 'Dark Mode'), ('default', 'Default Blue'), ('dracula', 'Dracula'), ('green', 'Forest Green'), ('gruvbox', 'Gruvbox'), ('monokai', 'Monokai'), ('nord', 'Nord (Arctic)'), ('ocean', 'Ocean Blue'), ('purple', 'Purple Haze'), ('solarized', 'Solarized Light'), ('sunset', 'Sunset Orange')], default='default', max_length=30)),
                    ('background_image', models.ImageField(blank=True, help_text='Custom background image for your profile', null=True, upload_to='backgrounds/')),
                    ('background_mode', models.CharField(choices=[('custom', 'Custom Upload'), ('none', 'No Background Image'), ('preset', 'Preset Abstract Backgrounds'), ('random', 'Random from Internet'), ('solid_color', 'Solid Color')], default='none', max_length=20)),
                    ('preset_background', models.CharField(blank=True, choices=[('abstract-1', 'Purple Gradient'), ('abstract-2', 'Blue Gradient'), ('abstract-3', 'Orange Coral'), ('abstract-4', 'Teal Wave'), ('abstract-5', 'Pink Nebula'), ('abstract-6', 'Cyan Fluid'), ('abstract-7', 'Red Geometric'), ('abstract-8', 'Blue Teal'), ('abstract-9', 'Yellow Gold'), ('abstract-10', 'Indigo Dark'), ('abstract-11', 'Magenta Flow'), ('abstract-12', 'Navy Space')], default='abstract-1', help_text='Select a preset abstract background', max_length=50)),
                    ('background_color', models.CharField(blank=True, default='#1a1a2e', help_text='Solid background color (hex code)', max_length=7)),
                    ('tooltips_enabled', models.BooleanField(default=True, help_text='Show helpful tooltips throughout the interface')),
                    ('time_format', models.CharField(choices=[('12', '12-hour (AM/PM)'), ('24', '24-hour')], default='24', max_length=2)),
                ],
                options={
                    'db_table': 'user_profiles',
                },
            ),
            migrations.CreateModel(
                name='RoleTemplate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=100)),
                    ('description', models.TextField(blank=True)),
                    ('is_system_template', models.BooleanField(default=False, help_text='System templates cannot be deleted or modified by users')),
                    ('vault_view', models.BooleanField(default=True, help_text='View passwords and secrets')),
                    ('vault_create', models.BooleanField(default=False, help_text='Create passwords and secrets')),
                    ('vault_edit', models.BooleanField(default=False, help_text='Edit passwords and secrets')),
                    ('vault_delete', models.BooleanField(default=False, help_text='Delete passwords and secrets')),
                    ('vault_export', models.BooleanField(default=False, help_text='Export passwords')),
                    ('vault_view_password', models.BooleanField(default=True, help_text='View actual password values')),
                    ('assets_view', models.BooleanField(default=True, help_text='View assets')),
                    ('assets_create', models.BooleanField(default=False, help_text='Create assets')),
                    ('assets_edit', models.BooleanField(default=False, help_text='Edit assets')),
                    ('assets_delete', models.BooleanField(default=False, help_text='Delete assets')),
                    ('docs_view', models.BooleanField(default=True, help_text='View documents')),
                    ('docs_create', models.BooleanField(default=False, help_text='Create documents')),
                    ('docs_edit', models.BooleanField(default=False, help_text='Edit documents')),
                    ('docs_delete', models.BooleanField(default=False, help_text='Delete documents')),
                    ('docs_publish', models.BooleanField(default=False, help_text='Publish/unpublish documents')),
                    ('files_view', models.BooleanField(default=True, help_text='View files')),
                    ('files_upload', models.BooleanField(default=False, help_text='Upload files')),
                    ('files_delete', models.BooleanField(default=False, help_text='Delete files')),
                    ('monitoring_view', models.BooleanField(default=True, help_text='View monitors')),
                    ('monitoring_create', models.BooleanField(default=False, help_text='Create monitors')),
                    ('monitoring_edit', models.BooleanField(default=False, help_text='Edit monitors')),
                    ('monitoring_delete', models.BooleanField(default=False, help_text='Delete monitors')),
                    ('monitoring_trigger', models.BooleanField(default=False, help_text='Manually trigger checks')),
                    ('integrations_view', models.BooleanField(default=False, help_text='View integrations')),
                    ('integrations_configure', models.BooleanField(default=False, help_text='Configure integrations')),
                    ('integrations_sync', models.BooleanField(default=False, help_text='Trigger sync operations')),
                    ('audit_view', models.BooleanField(default=False, help_text='View audit logs')),
                    ('audit_export', models.BooleanField(default=False, help_text='Export audit logs')),
                    ('org_view_members', models.BooleanField(default=True, help_text='View organization members')),
                    ('org_invite_members', models.BooleanField(default=False, help_text='Invite new members')),
                    ('org_manage_members', models.BooleanField(default=False, help_text='Edit/remove members')),
                    ('org_manage_settings', models.BooleanField(default=False, help_text='Change organization settings')),
                    ('api_access', models.BooleanField(default=False, help_text='Access API endpoints')),
                    ('api_keys_manage', models.BooleanField(default=False, help_text='Create/manage API keys')),
                    ('organization', models.ForeignKey(blank=True, help_text='If null, this is a system-wide template', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='role_templates', to='core.organization')),
                    ('psa_ai_admin', models.BooleanField(default=False, help_text='Configure AI (model, threshold, allow/blocklist, voice)')),
                    ('psa_ai_apply_high_risk', models.BooleanField(default=False, help_text='Apply medium- or high-risk AI actions (state changes, assignment)')),
                    ('psa_ai_apply_low_risk', models.BooleanField(default=False, help_text='Apply low-risk AI actions (e.g. set priority, add internal note)')),
                    ('psa_ai_approve_action', models.BooleanField(default=False, help_text="Approve another user's pending AI action")),
                    ('psa_ai_approve_reply', models.BooleanField(default=False, help_text="Approve another user's pending AI reply")),
                    ('psa_ai_billing', models.BooleanField(default=False, help_text='Modify financial fields (invoiced amount, contract usage) via AI')),
                    ('psa_ai_create_workflow', models.BooleanField(default=False, help_text='Create or assign a workflow from an AI suggestion')),
                    ('psa_ai_run_script', models.BooleanField(default=False, help_text='Run an AI-suggested RMM script against an asset')),
                    ('psa_ai_send_high_risk', models.BooleanField(default=False, help_text='Send medium- or high-risk AI replies (requires admin in most orgs)')),
                    ('psa_ai_send_low_risk', models.BooleanField(default=False, help_text='Send low-risk AI replies as public ticket comments')),
                    ('psa_ai_view', models.BooleanField(default=True, help_text='View AI suggestions and the AI inbox')),
                    ('psa_ai_request_triage', models.BooleanField(default=True, help_text='Request read-only AI triage guidance for a ticket (advisory output only)')),
                    ('kb_view_articles', models.BooleanField(default=True, help_text='View KB articles (browse the knowledge base)')),
                    ('kb_edit_articles', models.BooleanField(default=False, help_text='Create / edit / delete KB articles')),
                    ('kb_move_articles', models.BooleanField(default=False, help_text='Move KB articles between categories (bulk move)')),
                    ('kb_manage_categories', models.BooleanField(default=False, help_text='Create / edit / delete KB categories (global or org)')),
                    ('kb_publish_articles', models.BooleanField(default=False, help_text='Publish/unpublish KB articles (toggle is_published)')),
                    ('billing_record_payments', models.BooleanField(default=False)),
                    ('billing_send_invoices', models.BooleanField(default=False)),
                    ('billing_view_aging', models.BooleanField(default=False, help_text='See the cross-client aging report.')),
                    ('billing_view_invoices', models.BooleanField(default=False)),
                    ('reports_manage_dashboards', models.BooleanField(default=False, help_text='Create / edit / delete dashboards + widgets.')),
                    ('reports_manage_scheduled', models.BooleanField(default=False, help_text='Configure scheduled reports.')),
                    ('reports_view_capacity', models.BooleanField(default=False, help_text='Capacity / utilization report — exposes target hours + realization % per tech across the team.')),
                    ('reports_view_dashboards', models.BooleanField(default=True)),
                    ('reports_view_financial', models.BooleanField(default=False, help_text='Profitability, effective hourly rate, revenue leakage, margin analytics — surfaces revenue + cost numbers.')),
                    ('reports_view_sla', models.BooleanField(default=False, help_text="SLA trend report. Defaults off because techs don't need it.")),
                    ('resourcing_approve_leave', models.BooleanField(default=False, help_text='Approve / deny LeaveRequest.')),
                    ('resourcing_manage_cost_rates', models.BooleanField(default=False, help_text='Edit per-tech loaded $/hr rates. Drives all profitability math.')),
                    ('resourcing_manage_holidays', models.BooleanField(default=False)),
                    ('resourcing_view_team', models.BooleanField(default=False, help_text='See the staff tech roster + cost rates list.')),
                    ('procurement_approve_pr', models.BooleanField(default=False, help_text='Approve / reject submitted Purchase Requisitions.')),
                    ('procurement_create_po', models.BooleanField(default=False, help_text='Create / edit Purchase Orders and convert PR to PO.')),
                    ('procurement_create_pr', models.BooleanField(default=True, help_text='Create / edit Purchase Requisitions (techs file these).')),
                    ('procurement_send_po', models.BooleanField(default=False, help_text='Email PO PDF to vendor and mark as sent.')),
                    ('procurement_view', models.BooleanField(default=True, help_text='View Purchase Requisitions and Purchase Orders.')),
                    ('crm_create_lead', models.BooleanField(default=False, help_text='Create / edit leads (file inbound prospects).')),
                    ('crm_manage_campaigns', models.BooleanField(default=False, help_text='Create / edit marketing campaigns and view ROI.')),
                    ('crm_manage_pipeline', models.BooleanField(default=False, help_text='Move opportunities through stages, convert leads, create / edit opportunities.')),
                    ('crm_view', models.BooleanField(default=False, help_text='View leads, opportunities, campaigns, and the pipeline.')),
                    ('crm_view_forecast', models.BooleanField(default=False, help_text='See $-weighted pipeline forecast (revenue projections).')),
                    ('change_approve_cab', models.BooleanField(default=False, help_text='Sit on the CAB and vote on changes.')),
                    ('change_create', models.BooleanField(default=True, help_text='Submit a change request for CAB review.')),
                    ('change_implement', models.BooleanField(default=False, help_text='Move an approved change into Implementing.')),
                    ('change_view', models.BooleanField(default=True)),
                    ('problem_assign', models.BooleanField(default=False, help_text='Assign problems to investigators / reassign owners.')),
                    ('problem_create', models.BooleanField(default=True)),
                    ('problem_resolve', models.BooleanField(default=False, help_text='Move a problem to resolved/closed status.')),
                    ('problem_view', models.BooleanField(default=True)),
                    ('vault_manage_access_rules', models.BooleanField(default=False, help_text='Create / edit / delete vault GeoIP / IP / time access rules.')),
                    ('catalog_approve_change', models.BooleanField(default=False, help_text='Approve / reject ServiceCatalogChange proposals.')),
                    ('catalog_propose_change', models.BooleanField(default=True, help_text='Propose edits to a service catalog item that requires approval.')),
                    ('release_freeze', models.BooleanField(default=False, help_text='Flip a release to frozen/completed/rolled_back.')),
                    ('release_manage', models.BooleanField(default=False, help_text='Create / edit release windows + bundle changes.')),
                    ('release_view', models.BooleanField(default=True)),
                    ('outsourcing_share_tickets', models.BooleanField(default=False, help_text='Share a ticket with an outsourcing partner via HMAC-signed webhook.')),
                    ('security_alerts_acknowledge', models.BooleanField(default=False, help_text='Acknowledge / dismiss / resolve alerts and convert to PSA tickets.')),
                    ('security_alerts_create_rules', models.BooleanField(default=False, help_text='Create / edit / delete auto-ticket rules + suppression windows.')),
                    ('security_alerts_manage_connections', models.BooleanField(default=False, help_text='Create / edit / delete EDR / AV / firewall connections.')),
                    ('security_alerts_view', models.BooleanField(default=True, help_text='View the security alert triage list and alert detail.')),
                    ('vault_extension_offline_cache', models.BooleanField(default=False, help_text='Allow the browser extension to bulk-sync the visible vault as encrypted blobs for offline access.')),
                    ('vault_extension_use', models.BooleanField(default=False, help_text='Use the browser extension (autofill / TOTP / reveal via Authorization: Bearer token).')),
                    ('tickets_assign', models.BooleanField(default=False, help_text='Assign a ticket to another user (re-assignment).')),
                    ('tickets_close', models.BooleanField(default=True, help_text='Move a ticket to a terminal status (resolved / closed).')),
                    ('tickets_create', models.BooleanField(default=True, help_text='File new tickets.')),
                    ('tickets_delete', models.BooleanField(default=False, help_text='Hard-delete a ticket.')),
                    ('tickets_edit', models.BooleanField(default=True, help_text='Edit ticket subject / description / status / priority.')),
                    ('tickets_view', models.BooleanField(default=True, help_text='View tickets in the PSA / mobile surfaces.')),
                    ('tickets_view_all', models.BooleanField(default=False, help_text='View tickets across all organizations (not just tickets in orgs the user is a member of).')),
                    ('network_discovery_generate', models.BooleanField(default=False, help_text='Generate remote network discovery scripts and tokens')),
                ],
                options={
                    'db_table': 'role_templates',
                    'ordering': ['name'],
                    'unique_together': {('name', 'organization')},
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0005_add_azure_fields_to_userprofile').Migration.operations[2],  # RunPython
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='locale',
            field=models.CharField(choices=[('en-us', 'English (US)'), ('es', 'Spanish'), ('fr', 'French'), ('de', 'German'), ('pt-br', 'Portuguese (Brazil)')], default='en-us', max_length=10),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0013_update_locale_en_to_en_us').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='userprofile',
            name='preferred_organization',
            field=models.ForeignKey(blank=True, help_text='Default organization to load on login', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0015_roletemplate_psa_ai_admin_and_more').Migration.operations[11],  # RunPython
        migrations.AddField(
            model_name='userprofile',
            name='notify_assigned_email',
            field=models.BooleanField(default=True, help_text='Send me an email when a PSA ticket is assigned to me.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='notify_assigned_sms',
            field=models.BooleanField(default=False, help_text='Text my UserProfile.phone when a PSA ticket is assigned to me. Requires SMS to be configured globally and a phone number on this profile.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='notify_scheduled_email',
            field=models.BooleanField(default=True, help_text='Send me an email when an assigned ticket gets a due date (or a new one).'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='notify_scheduled_sms',
            field=models.BooleanField(default=False, help_text='Text me when an assigned ticket gets a due date.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='quick_actions_config',
            field=models.JSONField(blank=True, default=list, help_text='Ordered list of quick-action keys the user wants on their dashboard. Empty = use defaults.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='portal_notify_csat_invite',
            field=models.BooleanField(default=True, help_text='Email me a CSAT survey link when one of my tickets is resolved.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='portal_notify_status_change',
            field=models.BooleanField(default=True, help_text='Send me an email when one of my tickets changes status.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='portal_notify_ticket_reply',
            field=models.BooleanField(default=True, help_text='Send me an email when a staff member replies to one of my tickets.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='portal_notify_sms_status_change',
            field=models.BooleanField(default=False, help_text='v3.17.238: text my profile phone when one of my tickets changes status. Requires SMS to be enabled globally and a phone number on file. Off by default since SMS often costs.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='background_mode',
            field=models.CharField(choices=[('custom', 'Custom Upload'), ('none', 'No Background Image'), ('preset', 'Preset Abstract Backgrounds'), ('random', 'Random from Internet'), ('solid_color', 'Solid Color')], default='preset', max_length=20),
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='preset_background',
            field=models.CharField(blank=True, choices=[('abstract-1', 'Purple Gradient'), ('abstract-2', 'Blue Gradient'), ('abstract-3', 'Orange Coral'), ('abstract-4', 'Teal Wave'), ('abstract-5', 'Pink Nebula'), ('abstract-6', 'Cyan Fluid'), ('abstract-7', 'Red Geometric'), ('abstract-8', 'Blue Teal'), ('abstract-9', 'Yellow Gold'), ('abstract-10', 'Indigo Dark'), ('abstract-11', 'Magenta Flow'), ('abstract-12', 'Navy Space')], default='abstract-12', help_text='Select a preset abstract background', max_length=50),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0036_encrypt_otp_secrets').Migration.operations[0],  # RunPython
        migrations.AddField(
            model_name='userprofile',
            name='shortcut_pins',
            field=models.JSONField(blank=True, default=None, help_text='Up to three shortcut-strip keys. Unset = defaults; empty list = none.', null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='roletemplate',
            name='vault_view_password',
            field=models.BooleanField(default=False, help_text='View actual password values'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='routing_manage_rules',
            field=models.BooleanField(default=False, help_text='Ticket routing: change settings, customer overrides, rules and on-call shifts.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='routing_override',
            field=models.BooleanField(default=False, help_text='Ticket routing: accept or reject routing suggestions.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='routing_test',
            field=models.BooleanField(default=False, help_text='Ticket routing: use Test routing (read-only dry run).'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0040_keep_monitoring_integrations_access').Migration.operations[0],  # RunPython
        migrations.CreateModel(
            name='LDAPGroupMapping',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('group_dn', models.CharField(help_text='Distinguished name of the directory group', max_length=500)),
                ('group_dn_normalized', models.CharField(editable=False, max_length=500)),
                ('is_active', models.BooleanField(default=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='ldap_group_mappings', to='core.organization')),
                ('role_template', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='ldap_group_mappings', to='accounts.roletemplate')),
            ],
            options={
                'db_table': 'ldap_group_mappings',
                'ordering': ['organization__name', 'group_dn'],
                'unique_together': {('group_dn_normalized', 'organization')},
            },
        ),
        migrations.AddField(
            model_name='membership',
            name='ldap_group_mapping',
            field=models.ForeignKey(blank=True, help_text='LDAP group mapping that manages this membership, if any', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='memberships', to='accounts.ldapgroupmapping'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='rmm_tier',
            field=models.CharField(blank=True, choices=[('', 'None'), ('l1', 'RMM L1'), ('l2', 'RMM L2'), ('l3', 'RMM L3'), ('platform_admin', 'Platform Administrator')], default='', help_text='RMM role tier, from the global role template only.', max_length=20),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0042_roletemplate_rmm_tier').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='userprofile',
            name='ldap_groups_checked_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0044_keep_file_upload_delete_access').Migration.operations[0],  # RunPython
        migrations.AddField(
            model_name='membership',
            name='additional_roles',
            field=models.ManyToManyField(blank=True, help_text='Extra roles in this organization; permissions add up.', related_name='additional_memberships', to='accounts.roletemplate'),
        ),
        migrations.AddField(
            model_name='membership',
            name='record_scope',
            field=models.CharField(choices=[('organization', 'Every record of the organization'), ('assigned', 'Records assigned to the user'), ('own', 'Records the user created or requested')], default='organization', help_text='Which records of this organization the roles apply to.', max_length=20),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='archived_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='audience',
            field=models.CharField(choices=[('internal', 'Internal (MSP staff)'), ('customer', 'Customer portal'), ('any', 'Any')], default='any', help_text='Who the role is meant for. Customer roles may hold customer-assignable permissions only.', max_length=10),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='billing_approve_invoices',
            field=models.BooleanField(default=False, help_text='Approve invoices.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='billing_issue_credit',
            field=models.BooleanField(default=False, help_text='Issue credit memos.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='billing_manage_charges',
            field=models.BooleanField(default=False, help_text='Add charges, invoice tickets / projects, push invoices to accounting.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='cloned_from',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='clones', to='accounts.roletemplate'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_approve',
            field=models.BooleanField(default=False, help_text='Approve a contract version.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_countersign',
            field=models.BooleanField(default=False, help_text='Countersign contracts.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_download_signed',
            field=models.BooleanField(default=False, help_text='Download signed agreements.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_edit_draft',
            field=models.BooleanField(default=False, help_text='Create / edit contract drafts.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_manage_links',
            field=models.BooleanField(default=False, help_text='Generate / revoke signing links.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_manage_templates',
            field=models.BooleanField(default=False, help_text='Manage contract templates and clauses.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_send',
            field=models.BooleanField(default=False, help_text='Send / resend signing invitations.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_settings',
            field=models.BooleanField(default=False, help_text='Configure signing and contract notification settings.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_submit_approval',
            field=models.BooleanField(default=False, help_text='Submit a contract for internal approval.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_view',
            field=models.BooleanField(default=False, help_text='View contracts.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_view_audit',
            field=models.BooleanField(default=False, help_text='View signing audit evidence.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_view_pricing',
            field=models.BooleanField(default=False, help_text='View contract pricing.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='contracts_void',
            field=models.BooleanField(default=False, help_text='Void / supersede contracts.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='crm_approve_commissions',
            field=models.BooleanField(default=False, help_text='Decide and pay out commissions.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='docs_view_internal',
            field=models.BooleanField(default=False, help_text='Customer users: see internal documentation.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='integrations_view_synced_psa',
            field=models.BooleanField(default=False, help_text='View synced PSA companies, contacts and tickets.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='is_archived',
            field=models.BooleanField(default=False, help_text='Archived roles cannot be newly assigned; existing assignments keep working.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='netconfig_view_configs',
            field=models.BooleanField(default=False, help_text='Read stored device configurations.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='org_manage_privileged',
            field=models.BooleanField(default=False, help_text='Assign or remove privileged roles (user, role, security or platform administration).'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='org_owner',
            field=models.BooleanField(default=False, help_text='Organization owner. Given only through the ownership transfer workflow.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='portal_agreements_view_org',
            field=models.BooleanField(default=False, help_text="Portal: see coworkers' agreement signatures and evidence."),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='portal_approve_requests',
            field=models.BooleanField(default=False, help_text='Portal: request approver (decide client approvals).'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='portal_billing_contact',
            field=models.BooleanField(default=False, help_text='Portal: billing contact (invoices and billing notices).'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='portal_contract_review',
            field=models.BooleanField(default=False, help_text='Portal: contract reviewer.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='portal_contract_sign',
            field=models.BooleanField(default=False, help_text='Portal: authorized contract signer.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='portal_tickets_create',
            field=models.BooleanField(default=False, help_text='Portal: file tickets and service requests.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='portal_tickets_reply',
            field=models.BooleanField(default=False, help_text='Portal: reply, secure reply, escalate and vote on visible tickets.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='portal_tickets_view_org',
            field=models.BooleanField(default=False, help_text="Portal: see every shared ticket of the customer, not only the user's own."),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='psa_manage_workflow_rules',
            field=models.BooleanField(default=False, help_text='Manage workflow rules and templates.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='quotes_approve_discount',
            field=models.BooleanField(default=False, help_text='Approve discounts and pricing exceptions on quotes.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='quotes_edit',
            field=models.BooleanField(default=False, help_text='Create and edit draft quotes.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='quotes_send',
            field=models.BooleanField(default=False, help_text='Send quotes to customers.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='quotes_view',
            field=models.BooleanField(default=False, help_text='View quotes and the priced service catalog.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='reports_export',
            field=models.BooleanField(default=False, help_text='Export reports and report files.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='resourcing_view_payroll',
            field=models.BooleanField(default=False, help_text='Timeclock dashboard and payroll export.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='roles_manage',
            field=models.BooleanField(default=False, help_text='Create, clone, edit and archive custom roles.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='scheduling_manage_wallboard',
            field=models.BooleanField(default=False, help_text='Configure the scheduling wallboard.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='seed_checksum',
            field=models.CharField(blank=True, default='', help_text='Checksum of the permissions as last seeded. Differs once the role is customized.', max_length=64),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='seed_key',
            field=models.SlugField(blank=True, default='', help_text='Set on built-in templates: the stable key the seeder recognizes them by.', max_length=40),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='seed_version',
            field=models.PositiveIntegerField(default=0, help_text='Version of the built-in definition last applied.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='tickets_view_internal',
            field=models.BooleanField(default=False, help_text='See internal ticket notes and internal-only attachments (MSP staff only).'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='timesheets_approve',
            field=models.BooleanField(default=False, help_text='Approve timesheets.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='vault_approve_reveal',
            field=models.BooleanField(default=False, help_text="Approve another technician's password reveal request."),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='vehicles_manage',
            field=models.BooleanField(default=False, help_text='Create / edit / delete fleet records.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='vehicles_view',
            field=models.BooleanField(default=False, help_text='View fleet vehicles.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='client_scope',
            field=models.CharField(choices=[('all', 'All clients'), ('assigned', 'Clients with a technician access assignment'), ('selected', 'Selected organizations only')], default='all', help_text='MSP staff: which clients the global role applies to.', max_length=20),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='record_scope',
            field=models.CharField(choices=[('organization', 'Every record of the clients in scope'), ('assigned', 'Records assigned to the user'), ('own', 'Records the user created')], default='organization', help_text='MSP staff: which records of in-scope clients the global role covers.', max_length=20),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='scope_organizations',
            field=models.ManyToManyField(blank=True, help_text="MSP staff with 'Selected organizations only': the organizations they reach.", related_name='+', to='core.organization'),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='OwnershipTransfer',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('completed', 'Completed'), ('cancelled', 'Cancelled')], default='pending', max_length=12)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('from_user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='ownership_transfers', to='core.organization')),
                    ('previous_owner_role', models.ForeignKey(blank=True, help_text='Role the previous owner keeps; empty = stays co-owner.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='accounts.roletemplate')),
                    ('requested_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('to_user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'ownership_transfers',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='RoleReviewItem',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('reason', models.CharField(choices=[('staff_no_global_role', 'MSP staff without a global role (reach decided by memberships)'), ('legacy_owner_role', 'Owner role without a template'), ('legacy_admin_role', 'Admin role without a template'), ('customer_internal_role', 'Customer user holds a role with internal-only permissions'), ('customer_legacy_write_role', 'Customer user on a simple Editor / Admin / Owner role'), ('template_overrides_role', 'Role template set together with a different simple role'), ('no_active_owner', 'Organization without an active owner'), ('builtin_customized', 'Built-in role customized; newer definition not applied'), ('superuser_membership', 'Superuser with organization memberships'), ('inactive_user_owner', 'Inactive user is an organization owner'), ('other', 'Other')], max_length=40)),
                    ('detail', models.TextField(blank=True)),
                    ('source', models.CharField(default='migration_0046', max_length=40)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('resolved', 'Resolved'), ('dismissed', 'Dismissed')], default='open', max_length=12)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('membership', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='accounts.membership')),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('resolved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('role_template', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='accounts.roletemplate')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'role_review_items',
                    'ordering': ['status', 'reason', 'pk'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0046_roles_access_seed_and_review').Migration.operations[0],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='office_edit_in_m365',
            field=models.BooleanField(default=False, help_text='Customer users: edit Office files in Microsoft 365 (a working copy). MSP staff follow their edit permission on the file.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0047_roletemplate_office_edit_in_m365').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='userprofile',
            name='dashboard_layout',
            field=models.JSONField(blank=True, default=dict, help_text='Per-user dashboard widget order, hidden widgets and sizes.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='dashboard_variant',
            field=models.CharField(choices=[('modern', 'Dashboard'), ('classic', 'Classic dashboard')], default='modern', help_text='The classic dashboard stays available while the new one beds in.', max_length=12),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='ui_density',
            field=models.CharField(choices=[('compact', 'Compact'), ('comfortable', 'Comfortable')], default='compact', help_text='Compact fits more on screen; Comfortable adds spacing.', max_length=12),
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='background_mode',
            field=models.CharField(choices=[('custom', 'Custom Upload'), ('none', 'No Background Image'), ('preset', 'Preset Abstract Backgrounds'), ('random', 'Random from Internet'), ('solid_color', 'Solid Color')], default='none', max_length=20),
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='theme',
            field=models.CharField(choices=[('professional', 'Professional Dark'), ('dark', 'Dark Mode'), ('default', 'Default Blue'), ('dracula', 'Dracula'), ('green', 'Forest Green'), ('gruvbox', 'Gruvbox'), ('monokai', 'Monokai'), ('nord', 'Nord (Arctic)'), ('ocean', 'Ocean Blue'), ('purple', 'Purple Haze'), ('solarized', 'Solarized Light'), ('sunset', 'Sunset Orange')], default='professional', max_length=30),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0049_everyone_on_professional_dark').Migration.operations[0],  # RunPython
        migrations.AddField(
            model_name='userprofile',
            name='dashboard_global_layout',
            field=models.JSONField(blank=True, default=dict, help_text='Per-user Global View dashboard widget order, hidden widgets and sizes.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='azure_ad_linked_at',
            field=models.DateTimeField(blank=True, help_text='When the Microsoft identity was explicitly linked (by the user after re-authenticating, or by an administrator). Empty for links made automatically before v3.17.688.', null=True),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='azure_ad_tid',
            field=models.CharField(blank=True, default='', help_text='Microsoft Entra tenant ID (tid) this account is linked to. Empty on links made before v3.17.688; captured on the next sign-in.', max_length=64),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='azure_ad_oid',
            field=models.CharField(blank=True, db_index=True, default='', help_text='Microsoft Entra object ID (oid) this account is linked to', max_length=255),
        ),
        migrations.CreateModel(
            name='AzureADLinkRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('tenant_id', models.CharField(max_length=64)),
                ('object_id', models.CharField(max_length=64)),
                ('claimed_email', models.CharField(blank=True, default='', max_length=320)),
                ('claimed_name', models.CharField(blank=True, default='', max_length=255)),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                ('status', models.CharField(choices=[('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected')], default='pending', max_length=10)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='azure_link_requests', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'azure_ad_link_requests',
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddField(
            model_name='userprofile',
            name='sessions_valid_after',
            field=models.DateTimeField(blank=True, help_text='Web sessions signed in before this time are signed out on their next request.', null=True),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='manage_sso_settings',
            field=models.BooleanField(default=False, help_text='MSP staff (global role): configure single sign-on (OIDC) providers, mappings and linked accounts.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='auth_source',
            field=models.CharField(choices=[('azure_ad', 'Azure AD / Microsoft Entra ID'), ('ldap', 'LDAP/Active Directory'), ('local', 'Local'), ('oidc', 'Single sign-on (OIDC)')], default='local', help_text='Authentication source for this user', max_length=20),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0053_roletemplate_manage_sso_settings').Migration.operations[2],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='process_refunds',
            field=models.BooleanField(default=False, help_text='Refund card / bank payments through the payment provider.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='manage_payment_providers',
            field=models.BooleanField(default=False, help_text='Configure payment provider connections, webhook secrets and autopay.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0054_payment_permissions').Migration.operations[2],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='manage_tax_settings',
            field=models.BooleanField(default=False, help_text='Configure sales tax and apply audited manual tax overrides.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0055_roletemplate_manage_tax_settings').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='pricing_approve_discounts',
            field=models.BooleanField(default=False, help_text='Approve customer prices below an item minimum price.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='pricing_manage_labor_rate_cards',
            field=models.BooleanField(default=False, help_text='Create / edit labor roles, rate cards and billing rules.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='pricing_manage_price_books',
            field=models.BooleanField(default=False, help_text='Create / edit price books, items, tiers, customer overrides and scheduled changes.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='pricing_manage_service_plans',
            field=models.BooleanField(default=False, help_text='Create / edit service plans and customer plan subscriptions.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='pricing_view_internal_cost_rates',
            field=models.BooleanField(default=False, help_text='See internal costs, margins and technician cost rates in pricing.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0056_pricing_permissions').Migration.operations[5],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='view_app_connections',
            field=models.BooleanField(default=False, help_text='Agit8or Connect: see connected applications, their permissions, customer grants, key fingerprints and activity (never secrets).'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='manage_app_connections',
            field=models.BooleanField(default=False, help_text='Agit8or Connect: pair, approve, test, rotate, disconnect and revoke connected applications and use the emergency kill switch. High-risk grants also need a second administrator.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0057_app_connection_permissions').Migration.operations[2],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='view_profitability',
            field=models.BooleanField(default=False, help_text='MSP staff only: labour cost, margin and profitability (profitability reports, margin analytics, effective rate, contract / project margin). Never shown to customer users.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0058_roletemplate_view_profitability').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='view_backup_status',
            field=models.BooleanField(default=False, help_text='View backup monitoring: jobs, runs, repositories, alerts and restore tests.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='manage_backup_integrations',
            field=models.BooleanField(default=False, help_text='Create / edit / delete backup connections and alert policies; record restore tests; acknowledge backup alerts.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0059_roletemplate_backup_monitoring').Migration.operations[2],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='manage_health_score_settings',
            field=models.BooleanField(default=False, help_text='Customer health score: change the dimension and signal weights and thresholds.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0060_roletemplate_manage_health_score_settings').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='act_on_pricing_recommendations',
            field=models.BooleanField(default=False, help_text='MSP staff only: accept or dismiss Pricing Advisor recommendations. Accepting creates a draft quote or contract amendment; nothing active is changed.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0061_roletemplate_act_on_pricing_recommendations').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='manage_licensing',
            field=models.BooleanField(default=False, help_text='Create / edit / delete software license subscriptions and assignments, and run license syncs.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0062_roletemplate_manage_licensing').Migration.operations[1],  # RunPython
        _historical('accounts', '0062_roletemplate_manage_licensing').Migration.operations[2],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='manage_customer_onboarding',
            field=models.BooleanField(default=False, help_text='Run the customer onboarding and lifecycle change wizards (MSP staff only). Commercial changes are drafts that still go through approval.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0063_roletemplate_manage_customer_onboarding').Migration.operations[1],  # RunPython
        migrations.AddField(
            model_name='roletemplate',
            name='events_link',
            field=models.BooleanField(default=False, help_text='Link or unlink tickets and incidents on events.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='events_manage_ingestion',
            field=models.BooleanField(default=False, help_text='Change event ingestion, retention and the storage quota; retry failed items.'),
        ),
        migrations.AddField(
            model_name='roletemplate',
            name='events_view',
            field=models.BooleanField(default=False, help_text='View the shared event list (every alert source) and ingestion health.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0064_roletemplate_events_permissions').Migration.operations[3],  # RunPython
        _historical('accounts', '0064_roletemplate_events_permissions').Migration.operations[4],  # RunPython
        _historical('accounts', '0065_builtin_role_display_names').Migration.operations[0],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='AuthzGeneration',
                fields=[
                    ('id', models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                    ('value', models.BigIntegerField(default=0)),
                ],
                options={
                    'verbose_name': 'Authorization generation',
                    'db_table': 'accounts_authz_generation',
                },
            ),
            migrations.CreateModel(
                name='EmailDigestItem',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('subject', models.CharField(max_length=255)),
                    ('body', models.TextField()),
                    ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='email_digest_items', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['created_at', 'id'],
                },
            ),
        ]),
        migrations.AddField(
            model_name='userprofile',
            name='last_global_view_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='workspace_level',
            field=models.CharField(choices=[('essentials', 'Essentials (L1)'), ('standard', 'Standard (L2)'), ('advanced', 'Advanced (L3)')], default='standard', help_text='Workspace layout: how much of the ticket page and My Work starts expanded. Layout only; it never changes what you are allowed to do.', max_length=12),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='theme',
            field=models.CharField(choices=[('professional', 'Professional Dark'), ('system', 'System (follows your device: light or dark)'), ('dark', 'Dark Mode'), ('default', 'Default Blue'), ('dracula', 'Dracula'), ('green', 'Forest Green'), ('gruvbox', 'Gruvbox'), ('monokai', 'Monokai'), ('nord', 'Nord (Arctic)'), ('ocean', 'Ocean Blue'), ('purple', 'Purple Haze'), ('solarized', 'Solarized Light'), ('sunset', 'Sunset Orange')], default='professional', max_length=30),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='dispatch_preferences',
            field=models.JSONField(blank=True, default=dict, help_text='Dispatch board view, filters and display settings.'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='workspace_tucked_tabs',
            field=models.JSONField(blank=True, default=list, help_text='Customer 360 sections shown under More on the customer page instead of as tabs.'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('accounts', '0073_retire_classic_dashboard').Migration.operations[0],  # RunPython
        migrations.AlterField(
            model_name='userprofile',
            name='dashboard_variant',
            field=models.CharField(choices=[('modern', 'Dashboard')], default='modern', help_text='Retired: every user has the same dashboard.', max_length=12),
        ),
    ]
