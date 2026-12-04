"""Phase 116.17 / 116.18: security and compliance profile, backup and DR plans.

Additive only (new tables). Depends on 0005_standards for now; the lead re-points it at
0007_cloud at merge.
"""

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('assets', '0031_vendor_category'),
        ('backup_monitoring', '0003_backupconnection_allow_private_address'),
        ('core', '0130_scheduledtask_customer360_domain_discovery'),
        ('customer360', '0007_cloud'),
        ('docs', '0022_kb_audience_customer_groups'),
        ('locations', '0010_wan_vendor_account'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='BackupPlan',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('name', models.CharField(help_text='e.g. "Nightly server backup" or "Microsoft 365 backup"', max_length=200)),
                ('provider_name', models.CharField(blank=True, help_text='Product or platform, when no vendor account is linked', max_length=200)),
                ('schedule', models.CharField(blank=True, help_text='e.g. "Daily 01:00, hourly snapshots 08–18"', max_length=255)),
                ('expected_frequency_hours', models.PositiveIntegerField(default=26, help_text='Longest acceptable time between successful backups. Monitoring data older than this shows as stale, not as covered.', validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(8784)])),
                ('retention', models.CharField(blank=True, help_text='e.g. "30 daily, 12 monthly, 7 yearly"', max_length=255)),
                ('offsite', models.BooleanField(blank=True, help_text='A copy is kept offsite', null=True)),
                ('offsite_location', models.CharField(blank=True, max_length=255)),
                ('immutable', models.BooleanField(blank=True, help_text='Backups are immutable / write-once', null=True)),
                ('encrypted', models.BooleanField(blank=True, help_text='Backups are encrypted', null=True)),
                ('replication', models.BooleanField(blank=True, help_text='Backups are replicated to a second target', null=True)),
                ('replication_target', models.CharField(blank=True, max_length=255)),
                ('notes', models.TextField(blank=True)),
                ('is_active', models.BooleanField(default=True, help_text='Retired plans are kept as history')),
                ('backup_connection', models.ForeignKey(blank=True, help_text='Backup monitoring source that reports these backups, if any', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='backup_monitoring.backupconnection')),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_backup_plans', to='core.organization')),
                ('protected_assets', models.ManyToManyField(blank=True, help_text='Systems this plan protects', related_name='c360_backup_plans', to='assets.asset')),
                ('updated_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('vendor_account', models.ForeignKey(blank=True, help_text="Backup provider from the customer's vendor accounts", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='customer360.customervendoraccount')),
            ],
            options={
                'db_table': 'customer360_backup_plans',
                'ordering': ['-is_active', 'name'],
            },
        ),
        migrations.CreateModel(
            name='DisasterRecoveryPlan',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('name', models.CharField(default='Disaster recovery plan', max_length=200)),
                ('dr_location', models.CharField(blank=True, help_text='Where systems are recovered (DR site, cloud region, provider)', max_length=255)),
                ('activation_criteria', models.TextField(blank=True, help_text='When and by whom the plan is invoked')),
                ('notes', models.TextField(blank=True)),
                ('is_active', models.BooleanField(default=True)),
                ('bcp_document', models.ForeignKey(blank=True, help_text='Business continuity plan', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('dr_site', models.ForeignKey(blank=True, help_text='DR site, when it is one of the documented locations', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='locations.location')),
                ('emergency_contacts', models.ManyToManyField(blank=True, related_name='c360_dr_plans', to='assets.contact')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_dr_plans', to='core.organization')),
                ('procedure_document', models.ForeignKey(blank=True, help_text='DR runbook', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
                ('updated_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'customer360_dr_plans',
                'ordering': ['-is_active', 'name'],
            },
        ),
        migrations.CreateModel(
            name='RecoveryObjective',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('rto_minutes', models.PositiveIntegerField(blank=True, help_text='Recovery time objective (minutes)', null=True)),
                ('rpo_minutes', models.PositiveIntegerField(blank=True, help_text='Recovery point objective (minutes)', null=True)),
                ('recovery_order', models.PositiveSmallIntegerField(default=10, help_text='Lower numbers are recovered first')),
                ('notes', models.TextField(blank=True)),
                ('asset', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_recovery_objectives', to='assets.asset')),
                ('plan', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='objectives', to='customer360.disasterrecoveryplan')),
                ('procedure_document', models.ForeignKey(blank=True, help_text='Recovery procedure for this system', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
            ],
            options={
                'db_table': 'customer360_recovery_objectives',
                'ordering': ['plan', 'recovery_order', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='RestoreTestDetail',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('duration_minutes', models.PositiveIntegerField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.asset')),
                ('backup_plan', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='restore_tests', to='customer360.backupplan')),
                ('evidence_document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
                ('restore_test', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='c360_detail', to='backup_monitoring.restoretest')),
            ],
            options={
                'db_table': 'customer360_restore_test_details',
            },
        ),
        migrations.CreateModel(
            name='SecurityAssessment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('assessed_on', models.DateField()),
                ('kind', models.CharField(choices=[('internal_review', 'Internal review'), ('third_party', 'Third-party assessment'), ('penetration_test', 'Penetration test'), ('vulnerability_scan', 'Vulnerability scan'), ('insurance_questionnaire', 'Insurance questionnaire'), ('regulatory_audit', 'Regulatory audit'), ('other', 'Other')], default='internal_review', max_length=30)),
                ('assessor', models.CharField(help_text='Person or firm that carried out the assessment', max_length=200)),
                ('summary', models.TextField()),
                ('result', models.CharField(blank=True, help_text='Score or overall result, if any', max_length=120)),
                ('next_due', models.DateField(blank=True, null=True)),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('document', models.ForeignKey(blank=True, help_text='The report (a document of this customer)', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_security_assessments', to='core.organization')),
            ],
            options={
                'db_table': 'customer360_security_assessments',
                'ordering': ['-assessed_on', '-pk'],
            },
        ),
        migrations.CreateModel(
            name='SecurityControl',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('area', models.CharField(choices=[('edr_av', 'EDR / antivirus'), ('firewall', 'Firewall requirements'), ('mfa', 'Multi-factor authentication'), ('iam', 'Identity and access management'), ('password_policy', 'Password policy'), ('password_manager', 'Password manager'), ('conditional_access', 'Conditional access'), ('device_compliance', 'Device compliance'), ('encryption', 'Encryption'), ('local_admin', 'Local admin restrictions'), ('app_control', 'Application allow / deny lists'), ('removable_media', 'USB / removable media'), ('dlp', 'Data loss prevention'), ('email_security', 'E-mail security'), ('dns_web_filtering', 'DNS / web filtering'), ('vulnerability_mgmt', 'Vulnerability management'), ('patch_mgmt', 'Patch management'), ('awareness_training', 'Security awareness training'), ('siem_logging', 'SIEM / logging'), ('incident_response', 'Incident response'), ('remote_access', 'Remote access policy'), ('cyber_insurance', 'Cyber insurance requirements'), ('regulatory', 'Regulatory obligations')], max_length=30)),
                ('requirement', models.CharField(choices=[('unknown', 'Unknown'), ('required', 'Required'), ('recommended', 'Recommended'), ('not_required', 'Not required')], default='unknown', max_length=20)),
                ('required_level', models.CharField(blank=True, help_text='The level asked for, e.g. "MFA for every user, phishing-resistant for admins".', max_length=255)),
                ('policy_text', models.TextField(blank=True, help_text='The policy wording or a summary of it.')),
                ('requirement_source', models.CharField(blank=True, choices=[('', 'Not recorded'), ('msp_standard', 'MSP standard'), ('customer_policy', 'Customer policy'), ('cyber_insurance', 'Cyber insurance policy'), ('regulation', 'Regulation / framework'), ('contract', 'Contract'), ('other', 'Other')], default='', max_length=20)),
                ('configured_state', models.CharField(choices=[('unknown', 'Unknown'), ('configured', 'Configured'), ('partial', 'Partly configured'), ('not_configured', 'Not configured'), ('not_applicable', 'Not applicable')], default='unknown', max_length=20)),
                ('configured_detail', models.TextField(blank=True, help_text='What is configured: product, policy names, scope, exclusions.')),
                ('configured_source', models.CharField(blank=True, choices=[('', 'Not recorded'), ('msp_documentation', 'MSP documentation'), ('msp_configured', 'Configured by the MSP'), ('customer_statement', 'Customer statement'), ('vendor_portal', 'Vendor portal / console'), ('imported', 'Imported'), ('other', 'Other')], default='', max_length=20)),
                ('configured_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('verification_result', models.CharField(choices=[('unverified', 'Not verified'), ('compliant', 'Verified compliant'), ('partially_compliant', 'Verified partly compliant'), ('non_compliant', 'Verified not compliant')], default='unverified', max_length=20)),
                ('verified_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('verification_evidence', models.TextField(blank=True, help_text='What was checked and how.')),
                ('verification_valid_days', models.PositiveSmallIntegerField(default=365, help_text='After this many days the verification has expired and the control reads as not verified.', validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(1825)])),
                ('notes', models.TextField(blank=True)),
                ('configured_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('evidence_document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_security_controls', to='core.organization')),
                ('updated_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('verified_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'customer360_security_controls',
                'ordering': ['organization', 'area'],
            },
        ),
        migrations.CreateModel(
            name='SecurityException',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('area', models.CharField(choices=[('edr_av', 'EDR / antivirus'), ('firewall', 'Firewall requirements'), ('mfa', 'Multi-factor authentication'), ('iam', 'Identity and access management'), ('password_policy', 'Password policy'), ('password_manager', 'Password manager'), ('conditional_access', 'Conditional access'), ('device_compliance', 'Device compliance'), ('encryption', 'Encryption'), ('local_admin', 'Local admin restrictions'), ('app_control', 'Application allow / deny lists'), ('removable_media', 'USB / removable media'), ('dlp', 'Data loss prevention'), ('email_security', 'E-mail security'), ('dns_web_filtering', 'DNS / web filtering'), ('vulnerability_mgmt', 'Vulnerability management'), ('patch_mgmt', 'Patch management'), ('awareness_training', 'Security awareness training'), ('siem_logging', 'SIEM / logging'), ('incident_response', 'Incident response'), ('remote_access', 'Remote access policy'), ('cyber_insurance', 'Cyber insurance requirements'), ('regulatory', 'Regulatory obligations')], max_length=30)),
                ('title', models.CharField(max_length=200)),
                ('reason', models.TextField(help_text='Why the control cannot be met.')),
                ('scope', models.TextField(blank=True, help_text='Affected systems, users or locations.')),
                ('compensating_controls', models.TextField(blank=True)),
                ('approver_name', models.CharField(blank=True, help_text='Approver, when not one of the customer contacts', max_length=150)),
                ('approved_on', models.DateField()),
                ('expires_on', models.DateField(help_text='Every exception expires; renew it with a new approval.')),
                ('revoked_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('revoke_reason', models.CharField(blank=True, editable=False, max_length=255)),
                ('approver_contact', models.ForeignKey(blank=True, help_text='Customer contact who approved it', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.contact')),
                ('created_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_security_exceptions', to='core.organization')),
                ('revoked_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'customer360_security_exceptions',
                'ordering': ['-expires_on', '-pk'],
            },
        ),
        migrations.AddIndex(
            model_name='backupplan',
            index=models.Index(fields=['organization', 'is_active'], name='c360_bkplan_org_act'),
        ),
        migrations.AddIndex(
            model_name='disasterrecoveryplan',
            index=models.Index(fields=['organization', 'is_active'], name='c360_drplan_org_act'),
        ),
        migrations.AddConstraint(
            model_name='recoveryobjective',
            constraint=models.UniqueConstraint(fields=('plan', 'asset'), name='c360_recobj_plan_asset'),
        ),
        migrations.AddIndex(
            model_name='securityassessment',
            index=models.Index(fields=['organization', 'assessed_on'], name='c360_secass_org_date'),
        ),
        migrations.AddConstraint(
            model_name='securitycontrol',
            constraint=models.UniqueConstraint(fields=('organization', 'area'), name='c360_secctl_org_area'),
        ),
        migrations.AddIndex(
            model_name='securityexception',
            index=models.Index(fields=['organization', 'area'], name='c360_secexc_org_area'),
        ),
    ]
