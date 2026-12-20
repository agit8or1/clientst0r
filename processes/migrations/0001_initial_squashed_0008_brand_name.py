# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 8 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('processes', '0001_initial'), ('processes', '0002_add_feature_toggles'), ('processes', '0003_processexecution_psa_ticket_processexecutionauditlog'), ('processes', '0004_processexecution_psa_note_internal'), ('processes', '0005_processexecution_native_psa_ticket_and_more'), ('processes', '0006_processstagecompletion_spawned_ticket_and_more'), ('processes', '0007_access_removal_verification'), ('processes', '0008_brand_name')]

    initial = True

    dependencies = [
        ('integrations', '0023_accountingconnection'),
        ('psa', '0028_email_routing_and_quarantine'),
        ('vault', '0005_password_database_host_password_database_name_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='Process',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(max_length=255)),
                    ('slug', models.SlugField(max_length=255)),
                    ('description', models.TextField(blank=True)),
                    ('is_global', models.BooleanField(default=False, help_text='Global process - visible to all organizations')),
                    ('is_published', models.BooleanField(default=True)),
                    ('is_archived', models.BooleanField(default=False)),
                    ('is_template', models.BooleanField(default=False, help_text='Process template - can be cloned by organizations')),
                    ('category', models.CharField(choices=[('onboarding', 'User Onboarding'), ('offboarding', 'User Offboarding'), ('client_onboarding', 'Client Onboarding'), ('client_offboarding', 'Client Offboarding'), ('client_termination', 'Client Termination'), ('deployment', 'System Deployment'), ('maintenance', 'Maintenance'), ('incident', 'Incident Response'), ('backup', 'Backup/Recovery'), ('security', 'Security Audit'), ('change', 'Change Management'), ('other', 'Other')], default='other', max_length=50)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='processes_created', to=settings.AUTH_USER_MODEL)),
                    ('last_modified_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='processes_modified', to=settings.AUTH_USER_MODEL)),
                    ('linked_diagram', models.ForeignKey(blank=True, help_text='Link to a diagram for visual representation', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='processes', to='docs.diagram')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='processes', to='core.organization')),
                    ('tags', models.ManyToManyField(blank=True, related_name='processes', to='core.tag')),
                ],
                options={
                    'db_table': 'processes',
                    'ordering': ['title'],
                    'indexes': [models.Index(fields=['organization', 'slug'], name='processes_organiz_ac1971_idx'), models.Index(fields=['is_global', 'is_published'], name='processes_is_glob_513bf2_idx'), models.Index(fields=['category'], name='processes_categor_60cdd9_idx')],
                    'unique_together': {('organization', 'slug')},
                    'verbose_name': 'Workflow',
                    'verbose_name_plural': 'Workflows',
                },
            ),
            migrations.CreateModel(
                name='ProcessExecution',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('status', models.CharField(choices=[('not_started', 'Not Started'), ('in_progress', 'In Progress'), ('completed', 'Completed'), ('failed', 'Failed'), ('cancelled', 'Cancelled')], default='not_started', max_length=20)),
                    ('started_at', models.DateTimeField(blank=True, null=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('due_date', models.DateTimeField(blank=True, null=True)),
                    ('notes', models.TextField(blank=True)),
                    ('assigned_to', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='assigned_process_executions', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='process_executions', to='core.organization')),
                    ('process', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='executions', to='processes.process')),
                    ('started_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='started_process_executions', to=settings.AUTH_USER_MODEL)),
                    ('psa_ticket', models.ForeignKey(blank=True, help_text='Related external (third-party) PSA ticket for this execution', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='process_executions', to='integrations.psaticket')),
                    ('psa_note_internal', models.BooleanField(default=False, help_text='Make PSA ticket note internal/private (not visible to customer)')),
                    ('native_psa_ticket', models.ForeignKey(blank=True, help_text='Related native PSA ticket — set when a tech launches the workflow from the ticket detail page', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='process_executions', to='psa.ticket')),
                    ('subject_email', models.CharField(blank=True, help_text="Departing person's email / sign-in name (UPN) - used to verify their access was removed", max_length=254)),
                    ('subject_user', models.ForeignKey(blank=True, help_text="The departing person's Clientst0r account, if they have one", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='offboarding_executions', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'process_executions',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', '-created_at'], name='process_exe_organiz_7b437c_idx'), models.Index(fields=['assigned_to', 'status'], name='process_exe_assigne_126eae_idx'), models.Index(fields=['process', 'status'], name='process_exe_process_f024c9_idx')],
                },
            ),
            migrations.CreateModel(
                name='ProcessStage',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('order', models.PositiveIntegerField(default=0)),
                    ('title', models.CharField(max_length=255)),
                    ('description', models.TextField(blank=True, help_text='Detailed instructions for this stage')),
                    ('requires_confirmation', models.BooleanField(default=False, help_text='Stage requires user to confirm completion')),
                    ('estimated_duration_minutes', models.PositiveIntegerField(blank=True, help_text='Estimated time to complete (minutes)', null=True)),
                    ('linked_asset', models.ForeignKey(blank=True, help_text='Related asset', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='process_stages', to='assets.asset')),
                    ('linked_document', models.ForeignKey(blank=True, help_text='Related knowledge base document', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='process_stages', to='docs.document')),
                    ('linked_password', models.ForeignKey(blank=True, help_text='Related password/credential', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='process_stages', to='vault.password')),
                    ('linked_secure_note', models.ForeignKey(blank=True, help_text='Related secure note', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='process_stages', to='core.securenote')),
                    ('process', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='stages', to='processes.process')),
                ],
                options={
                    'db_table': 'process_stages',
                    'ordering': ['order', 'id'],
                    'indexes': [models.Index(fields=['process', 'order'], name='process_sta_process_315961_idx')],
                },
            ),
            migrations.CreateModel(
                name='ProcessStageCompletion',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('is_completed', models.BooleanField(default=False)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('notes', models.TextField(blank=True)),
                    ('completed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                    ('execution', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='stage_completions', to='processes.processexecution')),
                    ('stage', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='completions', to='processes.processstage')),
                    ('spawned_ticket', models.ForeignKey(blank=True, help_text='PSA ticket created from this stage via the runbook-to-ticket flow.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='spawned_from_stage_completions', to='psa.ticket')),
                ],
                options={
                    'db_table': 'process_stage_completions',
                    'ordering': ['stage__order'],
                    'indexes': [models.Index(fields=['execution', 'is_completed'], name='process_sta_executi_1255a8_idx')],
                    'unique_together': {('execution', 'stage')},
                },
            ),
            migrations.CreateModel(
                name='ProcessExecutionAuditLog',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('action_type', models.CharField(choices=[('execution_created', 'Execution Created'), ('execution_started', 'Execution Started'), ('execution_assigned', 'Execution Assigned'), ('execution_status_changed', 'Status Changed'), ('execution_completed', 'Execution Completed'), ('execution_failed', 'Execution Failed'), ('execution_cancelled', 'Execution Cancelled'), ('stage_completed', 'Stage Completed'), ('stage_uncompleted', 'Stage Uncompleted'), ('stage_notes_added', 'Stage Notes Added'), ('notes_updated', 'Execution Notes Updated'), ('due_date_changed', 'Due Date Changed'), ('access_verified', 'Access Removal Verified')], max_length=50)),
                    ('description', models.TextField(help_text='Human-readable description of the action')),
                    ('username', models.CharField(help_text='Username stored for history', max_length=150)),
                    ('stage_title', models.CharField(blank=True, help_text='Stage title stored for history', max_length=255)),
                    ('old_value', models.JSONField(blank=True, help_text='Previous value (for updates)', null=True)),
                    ('new_value', models.JSONField(blank=True, help_text='New value (for updates)', null=True)),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('user_agent', models.TextField(blank=True)),
                    ('execution', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='audit_logs', to='processes.processexecution')),
                    ('stage', models.ForeignKey(blank=True, help_text='Related stage (if action is stage-specific)', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_logs', to='processes.processstage')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='process_execution_audit_logs', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'process_execution_audit_logs',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['execution', '-created_at'], name='process_exe_executi_e014e1_idx'), models.Index(fields=['action_type', '-created_at'], name='process_exe_action__309558_idx'), models.Index(fields=['user', '-created_at'], name='process_exe_user_id_2fb521_idx')],
                },
            ),
            migrations.CreateModel(
                name='AccessRemovalCheck',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('system', models.CharField(choices=[('clientst0r', 'Clientst0r'), ('m365', 'Microsoft 365'), ('rmm', 'RMM')], max_length=20)),
                    ('target', models.CharField(blank=True, help_text='Which connection / account was checked', max_length=255)),
                    ('subject', models.CharField(blank=True, help_text='Who was checked', max_length=254)),
                    ('status', models.CharField(choices=[('removed', 'Removed'), ('orphaned', 'Access remains'), ('not_verifiable', 'Not verifiable here'), ('error', 'Check failed')], max_length=20)),
                    ('summary', models.CharField(blank=True, max_length=500)),
                    ('findings', models.JSONField(blank=True, default=list)),
                    ('checked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('execution', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='access_checks', to='processes.processexecution')),
                ],
                options={
                    'db_table': 'process_access_removal_checks',
                    'ordering': ['-created_at', '-id'],
                    'indexes': [models.Index(fields=['execution', 'system', '-created_at'], name='process_acc_executi_9c992d_idx')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='process',
            unique_together={('organization', 'slug')},
        ),
        migrations.AlterUniqueTogether(
            name='processstagecompletion',
            unique_together={('execution', 'stage')},
        ),
        migrations.AlterModelOptions(
            name='process',
            options={'ordering': ['title'], 'verbose_name': 'Workflow', 'verbose_name_plural': 'Workflows'},
        ),
    ]
