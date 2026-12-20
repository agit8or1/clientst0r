# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 10 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('reports', '0001_initial'), ('reports', '0002_scheduledreport_output_format_and_more'), ('reports', '0003_wallboards'), ('reports', '0004_alter_wallboard_organization'), ('reports', '0005_savedquery'), ('reports', '0006_sync_savedquery_target_model_choices'), ('reports', '0007_wallboard_displays'), ('reports', '0008_wallboard_display_rotation'), ('reports', '0009_agreement_usage_alerts'), ('reports', '0010_b3_report')]

    initial = True

    dependencies = [
        ('core', '0131_missing_doc_tickets'),
        ('psa', '0109_missing_doc_tickets'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='Dashboard',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('is_default', models.BooleanField(default=False)),
                    ('is_global', models.BooleanField(default=False)),
                    ('layout', models.JSONField(default=dict, help_text='Dashboard widget layout')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, to='core.organization')),
                ],
                options={
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='DashboardWidget',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('title', models.CharField(max_length=200)),
                    ('widget_type', models.CharField(choices=[('metric', 'Metric Card'), ('chart_line', 'Line Chart'), ('chart_bar', 'Bar Chart'), ('chart_pie', 'Pie Chart'), ('table', 'Data Table'), ('list', 'List View'), ('calendar', 'Calendar'), ('map', 'Map')], max_length=20)),
                    ('data_source', models.CharField(help_text='Data source identifier', max_length=100)),
                    ('query_params', models.JSONField(default=dict)),
                    ('position', models.JSONField(default=dict, help_text='Grid position {x, y, width, height}')),
                    ('refresh_interval', models.IntegerField(default=300, help_text='Auto-refresh interval in seconds (0 = no auto-refresh)')),
                    ('configuration', models.JSONField(default=dict, help_text='Widget-specific configuration')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('dashboard', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='widgets', to='reports.dashboard')),
                ],
                options={
                    'ordering': ['dashboard', 'position'],
                },
            ),
            migrations.CreateModel(
                name='ReportTemplate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('report_type', models.CharField(choices=[('asset_summary', 'Asset Summary'), ('asset_lifecycle', 'Asset Lifecycle'), ('password_audit', 'Password Security Audit'), ('document_usage', 'Document Usage'), ('monitor_uptime', 'Monitor Uptime'), ('expiration_forecast', 'Expiration Forecast'), ('user_activity', 'User Activity'), ('organization_metrics', 'Organization Metrics'), ('custom', 'Custom Query')], max_length=50)),
                    ('query_template', models.TextField(help_text='SQL or Django ORM query template')),
                    ('parameters', models.JSONField(default=dict, help_text='Report parameters schema')),
                    ('is_global', models.BooleanField(default=False, help_text='Available to all users')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='report_templates', to='core.organization')),
                ],
                options={
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='ScheduledReport',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('frequency', models.CharField(choices=[('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly'), ('quarterly', 'Quarterly')], max_length=20)),
                    ('delivery_method', models.CharField(choices=[('email', 'Email'), ('download', 'Download Only'), ('both', 'Email and Download')], default='email', max_length=20)),
                    ('recipients', models.JSONField(default=list, help_text='List of email addresses')),
                    ('parameters', models.JSONField(default=dict)),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_run', models.DateTimeField(blank=True, null=True)),
                    ('next_run', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='core.organization')),
                    ('template', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='reports.reporttemplate')),
                    ('output_format', models.CharField(default='pdf', help_text='Output format: pdf | csv | excel | json', max_length=10)),
                    ('consecutive_failures', models.PositiveIntegerField(default=0)),
                    ('last_error', models.TextField(blank=True, default='')),
                    ('last_status', models.CharField(blank=True, choices=[('', 'Not run yet'), ('ok', 'Delivered'), ('failed', 'Generation failed'), ('delivery_failed', 'Email not delivered'), ('refused', 'Not run: access changed'), ('paused', 'Paused: owner no longer allowed')], default='', max_length=20)),
                    ('last_success_at', models.DateTimeField(blank=True, null=True)),
                ],
                options={
                    'ordering': ['next_run'],
                },
            ),
            migrations.CreateModel(
                name='GeneratedReport',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('generating', 'Generating'), ('completed', 'Completed'), ('failed', 'Failed')], default='pending', max_length=20)),
                    ('format', models.CharField(choices=[('pdf', 'PDF'), ('excel', 'Excel'), ('csv', 'CSV'), ('json', 'JSON')], default='pdf', max_length=10)),
                    ('parameters', models.JSONField(default=dict)),
                    ('file', models.FileField(blank=True, null=True, upload_to='reports/%Y/%m/')),
                    ('file_size', models.BigIntegerField(blank=True, null=True)),
                    ('error_message', models.TextField(blank=True)),
                    ('generation_time', models.DurationField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('generated_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='core.organization')),
                    ('template', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='reports.reporttemplate')),
                    ('scheduled_report', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='reports.scheduledreport')),
                ],
                options={
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='AnalyticsEvent',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('event_name', models.CharField(max_length=100)),
                    ('event_category', models.CharField(choices=[('user', 'User Action'), ('system', 'System Event'), ('api', 'API Call'), ('security', 'Security Event')], max_length=20)),
                    ('metadata', models.JSONField(default=dict)),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('user_agent', models.TextField(blank=True)),
                    ('timestamp', models.DateTimeField(auto_now_add=True)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='core.organization')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['-timestamp'],
                    'indexes': [models.Index(fields=['event_name', 'timestamp'], name='reports_ana_event_n_4c7109_idx'), models.Index(fields=['user', 'timestamp'], name='reports_ana_user_id_b7c69a_idx'), models.Index(fields=['organization', 'timestamp'], name='reports_ana_organiz_cbf356_idx')],
                },
            ),
            migrations.CreateModel(
                name='Wallboard',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(help_text='Free-text label shown in the wallboard list and as the page title.', max_length=120)),
                    ('description', models.TextField(blank=True)),
                    ('refresh_seconds', models.PositiveIntegerField(default=60, help_text='How often each widget refreshes on the rendered page. Set to 0 to disable auto-refresh.')),
                    ('rotate_seconds', models.PositiveIntegerField(default=0, help_text='If > 0, the rotation view will move to the next wallboard after this many seconds. 0 means rotation skips this board.')),
                    ('is_active', models.BooleanField(default=True, help_text='Off ⇒ board still saves but is hidden from rotation + the list view.')),
                    ('order', models.PositiveIntegerField(default=100, help_text='Rotation position. Lower fires first; ties broken by name.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='wallboards_created', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, help_text='Org that owns this wallboard. Leave empty for a "Global" board visible to staff/superusers and aggregating across every tenant.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='wallboards', to='core.organization')),
                ],
                options={
                    'db_table': 'reports_wallboards',
                    'ordering': ['order', 'name'],
                    'indexes': [models.Index(fields=['organization', 'is_active', 'order'], name='reports_wal_organiz_877b7f_idx')],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='WallboardWidget',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('title', models.CharField(max_length=200)),
                    ('widget_type', models.CharField(choices=[('metric', 'Metric Card'), ('chart_line', 'Line Chart'), ('chart_bar', 'Bar Chart'), ('chart_pie', 'Pie Chart'), ('table', 'Data Table'), ('list', 'List View'), ('calendar', 'Calendar'), ('map', 'Map')], max_length=20)),
                    ('data_source', models.CharField(help_text='Key from reports.widget_sources.REGISTRY (e.g. "open_tickets_count", "revenue_trend_30d").', max_length=100)),
                    ('query_params', models.JSONField(blank=True, default=dict)),
                    ('configuration', models.JSONField(blank=True, default=dict, help_text='Widget-specific config (color, sub-title, etc.)')),
                    ('position', models.JSONField(default=dict, help_text='12-column grid position as {x, y, width, height}.')),
                    ('order', models.PositiveIntegerField(default=100, help_text='Render order within the wallboard. Lower first.')),
                    ('refresh_seconds', models.PositiveIntegerField(blank=True, help_text='Per-widget refresh override. NULL ⇒ inherit from the wallboard.', null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('wallboard', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='widgets', to='reports.wallboard')),
                ],
                options={
                    'db_table': 'reports_wallboard_widgets',
                    'ordering': ['wallboard', 'order'],
                },
            ),
            migrations.CreateModel(
                name='SavedQuery',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('target_model', models.CharField(choices=[('psa.Ticket', 'PSA Tickets'), ('assets.Asset', 'Assets'), ('vault.Password', 'Vault Passwords'), ('psa.Invoice', 'Invoices'), ('psa.TicketTimeEntry', 'Time Entries')], help_text='Which app+model to query.', max_length=80)),
                    ('filters', models.JSONField(blank=True, default=list, help_text='List of {field, op, value} dicts. Bad fields are silently ignored at run time.')),
                    ('columns', models.JSONField(blank=True, default=list, help_text="Ordered list of field names to render. Empty = all columns from the target_model's default set.")),
                    ('sort_by', models.CharField(blank=True, max_length=120)),
                    ('is_shared', models.BooleanField(default=False, help_text='When true, other members of the same organization can see + run this query.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('last_run_at', models.DateTimeField(blank=True, null=True)),
                    ('last_run_count', models.PositiveIntegerField(default=0)),
                    ('organization', models.ForeignKey(blank=True, help_text='Optional. When set, results are filtered to this org. Null = run against every org the requester can see.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='saved_queries', to='core.organization')),
                    ('owner', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='saved_queries', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'reports_saved_queries',
                    'ordering': ['-updated_at'],
                    'indexes': [models.Index(fields=['owner', '-updated_at'], name='reports_sav_owner_i_a05031_idx'), models.Index(fields=['organization', 'is_shared'], name='reports_sav_organiz_3f9f72_idx')],
                },
            ),
            migrations.CreateModel(
                name='WallboardDisplay',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(help_text='e.g. "NOC TV left".', max_length=120)),
                    ('kind', models.CharField(choices=[('paired', 'Paired display'), ('link', 'Display link')], default='paired', max_length=10)),
                    ('credential_hash', models.CharField(blank=True, editable=False, help_text='HMAC-SHA256 of the display credential (paired) or link token (link). Empty until a paired TV collects its credential.', max_length=64, null=True, unique=True)),
                    ('scope', models.JSONField(blank=True, default=dict, editable=False, help_text='Data scope fixed when the display was authorised: {"org_ids": [id] | null, "perm_orgs": {perm: [ids] | null}}.')),
                    ('allowed_networks', models.TextField(blank=True, help_text='Optional IP addresses / CIDR ranges, one per line. Empty = any network.')),
                    ('expires_at', models.DateTimeField(blank=True, null=True)),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('pairing_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('pairing_user_agent', models.CharField(blank=True, max_length=255)),
                    ('last_seen_at', models.DateTimeField(blank=True, null=True)),
                    ('last_seen_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('last_seen_user_agent', models.CharField(blank=True, max_length=255)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='wallboard_displays_created', to=settings.AUTH_USER_MODEL)),
                    ('revoked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='wallboard_displays_revoked', to=settings.AUTH_USER_MODEL)),
                    ('wallboard', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='displays', to='reports.wallboard')),
                    ('credential_issued_at', models.DateTimeField(blank=True, editable=False, null=True)),
                    ('previous_credential_hash', models.CharField(blank=True, editable=False, max_length=64, null=True, unique=True)),
                    ('rotate_requested_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ],
                options={
                    'db_table': 'reports_wallboard_displays',
                    'ordering': ['wallboard', '-created_at'],
                },
            ),
            migrations.CreateModel(
                name='WallboardPairingRequest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('code_hash', models.CharField(editable=False, max_length=64, unique=True)),
                    ('secret_hash', models.CharField(editable=False, max_length=64, unique=True)),
                    ('requested_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('user_agent', models.CharField(blank=True, max_length=255)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('expires_at', models.DateTimeField(db_index=True)),
                    ('approved_at', models.DateTimeField(blank=True, null=True)),
                    ('display', models.OneToOneField(blank=True, help_text='Set when someone approves the code; the TV then collects its credential and this request is deleted.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='pairing_request', to='reports.wallboarddisplay')),
                ],
                options={
                    'db_table': 'reports_wallboard_pairing_requests',
                },
            ),
            migrations.CreateModel(
                name='AgreementUsageAlert',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('pattern', models.CharField(choices=[('under_serviced', 'Under-serviced (upsell signal)'), ('over_serviced', 'Over-serviced (re-quote signal)')], max_length=20)),
                    ('month', models.DateField(help_text='First day of the last month of the pattern window.')),
                    ('window_months', models.PositiveSmallIntegerField(default=3)),
                    ('details', models.JSONField(blank=True, default=list)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('contract', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='usage_alerts', to='psa.contract')),
                ],
                options={
                    'db_table': 'reports_agreement_usage_alerts',
                    'ordering': ['-month', '-pk'],
                    'constraints': [models.UniqueConstraint(fields=('contract', 'pattern', 'month'), name='reports_agreement_usage_alert_once')],
                },
            ),
            migrations.CreateModel(
                name='AgreementUsageNotice',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('read_at', models.DateTimeField(blank=True, null=True)),
                    ('emailed_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('alert', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='notices', to='reports.agreementusagealert')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='agreement_usage_notices', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'reports_agreement_usage_notices',
                    'constraints': [models.UniqueConstraint(fields=('alert', 'user'), name='reports_agreement_usage_notice_once')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='wallboard',
            unique_together={('organization', 'name')},
        ),
    ]
