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

    replaces = [('assets', '0018_rmareturn'), ('assets', '0019_service'), ('assets', '0020_assetbaseline'), ('assets', '0021_softwarepolicy'), ('assets', '0022_vulnerability'), ('assets', '0023_assetgroup'), ('assets', '0024_asset_config_monitored'), ('assets', '0025_remediationsuggestion'), ('assets', '0026_asset_vendor_end_of_life_asset_vendor_end_of_support'), ('assets', '0027_custom_fields_and_types')]

    dependencies = [
        ('assets', '0017_asset_last_warranty_alert_sent_at'),
        ('core', '0077_scheduledtask_check_wans'),
        ('psa', '0036_psaapproval_escalated_at_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='RMAReturn',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('rma_number', models.CharField(blank=True, help_text='Vendor-issued RMA / case number.', max_length=80)),
                    ('serial_number', models.CharField(blank=True, max_length=120)),
                    ('reason', models.CharField(blank=True, help_text='Short reason: DOA, defective, wrong-spec, etc.', max_length=200)),
                    ('notes', models.TextField(blank=True)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('sent', 'Sent to vendor'), ('received_by_vendor', 'Received by vendor'), ('replaced', 'Replacement received'), ('refunded', 'Refunded'), ('closed', 'Closed'), ('cancelled', 'Cancelled')], default='open', max_length=30)),
                    ('opened_at', models.DateTimeField(auto_now_add=True)),
                    ('sent_at', models.DateTimeField(blank=True, null=True)),
                    ('received_at', models.DateTimeField(blank=True, null=True)),
                    ('closed_at', models.DateTimeField(blank=True, null=True)),
                    ('replacement_serial', models.CharField(blank=True, help_text='Serial of the replacement unit (when status=replaced).', max_length=120)),
                    ('refund_amount', models.DecimalField(blank=True, decimal_places=2, help_text='Refund amount in PO currency (when status=refunded).', max_digits=12, null=True)),
                    ('asset', models.ForeignKey(blank=True, help_text='Optional — the physical unit being returned.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rma_returns', to='assets.asset')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rma_returns', to='core.organization')),
                    ('purchase_order', models.ForeignKey(blank=True, help_text='Optional — the PO the bad unit was sourced from.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rma_returns', to='psa.purchaseorder')),
                    ('vendor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rma_returns', to='assets.vendor')),
                ],
                options={
                    'db_table': 'rma_returns',
                    'ordering': ['-opened_at'],
                    'indexes': [models.Index(fields=['organization', '-opened_at'], name='rma_returns_organiz_ad0e3d_idx'), models.Index(fields=['status'], name='rma_returns_status_c999f8_idx'), models.Index(fields=['vendor'], name='rma_returns_vendor__9e1bcd_idx')],
                },
            ),
            migrations.CreateModel(
                name='Service',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('status', models.CharField(choices=[('operational', 'Operational'), ('degraded', 'Degraded'), ('down', 'Down / Outage'), ('maintenance', 'Scheduled Maintenance')], default='operational', max_length=20)),
                    ('criticality', models.CharField(choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical / Tier-0')], default='medium', max_length=20)),
                    ('last_status_change', models.DateTimeField(blank=True, null=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='services', to='core.organization')),
                    ('owner', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='services_owned', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'services',
                    'ordering': ['name'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='services_organiz_e4215c_idx'), models.Index(fields=['criticality'], name='services_critica_a6f859_idx')],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='AssetBaseline',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('label', models.CharField(blank=True, help_text='Optional human label, e.g. "post-deployment v1.0".', max_length=100)),
                    ('snapshot', models.JSONField(blank=True, default=dict, help_text='Field map captured by `Asset.capture_baseline()`.')),
                    ('is_current', models.BooleanField(default=False, help_text='True for the most-recent baseline of this asset; previous baselines are kept for history.')),
                    ('asset', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='baselines', to='assets.asset')),
                    ('captured_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='asset_baselines', to='core.organization')),
                ],
                options={
                    'db_table': 'asset_baselines',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['asset', '-created_at'], name='asset_basel_asset_i_d60a5a_idx'), models.Index(fields=['asset', 'is_current'], name='asset_basel_asset_i_ecf70f_idx')],
                },
            ),
            migrations.CreateModel(
                name='SoftwarePolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=200)),
                    ('pattern', models.CharField(help_text='Case-insensitive substring matched against software name (e.g. "TeamViewer" matches "TeamViewer 15.x").', max_length=200)),
                    ('action', models.CharField(choices=[('deny', 'Deny — flag installs as violations'), ('require', 'Require — flag missing as violations')], max_length=20)),
                    ('severity', models.CharField(choices=[('info', 'Info'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='medium', max_length=20)),
                    ('is_active', models.BooleanField(default=True)),
                    ('notes', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(blank=True, help_text='None = MSP-wide policy applied to every client.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='software_policies', to='core.organization')),
                ],
                options={
                    'db_table': 'software_policies',
                    'ordering': ['-severity', 'name'],
                    'indexes': [models.Index(fields=['organization', 'is_active'], name='software_po_organiz_fb923e_idx')],
                },
            ),
            migrations.CreateModel(
                name='Vulnerability',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('cve_id', models.CharField(blank=True, help_text='CVE-YYYY-NNNN format when applicable.', max_length=40)),
                    ('title', models.CharField(max_length=300)),
                    ('description', models.TextField(blank=True)),
                    ('severity', models.CharField(choices=[('low', 'Low (CVSS 0.1–3.9)'), ('medium', 'Medium (CVSS 4.0–6.9)'), ('high', 'High (CVSS 7.0–8.9)'), ('critical', 'Critical (CVSS 9.0–10.0)')], default='medium', max_length=20)),
                    ('cvss_score', models.DecimalField(blank=True, decimal_places=1, help_text='CVSS 3.x base score 0.0–10.0', max_digits=4, null=True)),
                    ('affected_pattern', models.CharField(help_text='Case-insensitive substring matched against RMMSoftware.name (e.g. "Apache Log4j").', max_length=200)),
                    ('fixed_version', models.CharField(blank=True, help_text='First version where the issue is fixed (advisory ref).', max_length=100)),
                    ('published_at', models.DateField(blank=True, null=True)),
                    ('is_active', models.BooleanField(default=True)),
                    ('notes', models.TextField(blank=True)),
                    ('organization', models.ForeignKey(blank=True, help_text='None = global advisory applied to every org.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='vulnerabilities', to='core.organization')),
                ],
                options={
                    'db_table': 'vulnerabilities',
                    'ordering': ['-severity', '-published_at'],
                    'indexes': [models.Index(fields=['cve_id'], name='vulnerabili_cve_id_c3a712_idx'), models.Index(fields=['severity', 'is_active'], name='vulnerabili_severit_91947f_idx')],
                },
            ),
            migrations.CreateModel(
                name='AssetGroup',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('criteria', models.JSONField(blank=True, default=dict, help_text='Filter spec — see AssetGroup docstring for keys.')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='asset_groups', to='core.organization')),
                ],
                options={
                    'db_table': 'asset_groups',
                    'ordering': ['name'],
                    'unique_together': {('organization', 'name')},
                },
            ),
            migrations.CreateModel(
                name='RemediationSuggestion',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('kind', models.CharField(choices=[('firmware_update', 'Firmware update available'), ('drift', 'Configuration drift'), ('vulnerability', 'Vulnerability patch'), ('lifecycle', 'Lifecycle replacement'), ('health', 'Health score regression')], max_length=30)),
                    ('severity', models.CharField(choices=[('info', 'Info'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='medium', max_length=20)),
                    ('summary', models.CharField(help_text='Plain-text recommendation — "Patch Apache Log4j (CVE-2021-44228) on srv01 — fixed in 2.17.0"', max_length=400)),
                    ('rationale', models.TextField(blank=True, help_text='Why we suggested it; future LLM versions put their reasoning here.')),
                    ('payload', models.JSONField(blank=True, default=dict, help_text='Optional structured details: CVE id, fixed version, etc.')),
                    ('status', models.CharField(choices=[('pending', 'Pending review'), ('accepted', 'Accepted'), ('dismissed', 'Dismissed')], default='pending', max_length=20)),
                    ('generated_at', models.DateTimeField(auto_now_add=True)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('accepted_ticket_id', models.PositiveIntegerField(blank=True, help_text='Pk of the PSA Ticket spawned by accept().', null=True)),
                    ('asset', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='remediation_suggestions', to='assets.asset')),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                ],
                options={
                    'db_table': 'asset_remediation_suggestions',
                    'ordering': ['-generated_at'],
                    'indexes': [models.Index(fields=['status', '-generated_at'], name='asset_remed_status_9f5169_idx'), models.Index(fields=['asset', 'status'], name='asset_remed_asset_i_b7db9e_idx')],
                },
            ),
            migrations.CreateModel(
                name='AssetCustomField',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('label', models.CharField(max_length=100)),
                    ('key', models.SlugField(help_text='Stored name of the value. Letters, numbers, - and _.', max_length=64, unique=True)),
                    ('field_type', models.CharField(choices=[('text', 'Text'), ('textarea', 'Long text'), ('number', 'Number'), ('date', 'Date'), ('checkbox', 'Checkbox'), ('dropdown', 'Dropdown'), ('url', 'URL'), ('email', 'Email')], default='text', max_length=20)),
                    ('choices', models.TextField(blank=True, help_text='Dropdown options, one per line.')),
                    ('help_text', models.CharField(blank=True, max_length=255)),
                    ('is_required', models.BooleanField(default=False)),
                    ('asset_types', models.JSONField(blank=True, default=list, help_text='Asset type codes the field applies to. Empty means every type.')),
                    ('order', models.PositiveIntegerField(default=0)),
                    ('is_active', models.BooleanField(default=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='asset_custom_fields_created', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'asset_custom_fields',
                    'ordering': ['order', 'label'],
                },
            ),
        ]),
        migrations.AddField(
            model_name='asset',
            name='config_monitored',
            field=models.BooleanField(default=False, help_text='Auto-capture baselines on the daily cron when True.'),
        ),
        migrations.AddField(
            model_name='asset',
            name='vendor_end_of_life',
            field=models.DateField(blank=True, help_text="Vendor's announced end-of-life / end-of-sale date for this model. Overrides the estimate derived from purchase date.", null=True),
        ),
        migrations.AddField(
            model_name='asset',
            name='vendor_end_of_support',
            field=models.DateField(blank=True, help_text='Last day the vendor will support it. After this, security fixes stop arriving.', null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='assettype',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='asset_types', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='assettype',
            name='slug',
            field=models.SlugField(),
        ),
    ]
