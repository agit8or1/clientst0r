# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 4 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
import uuid
import vault.secret_fields
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('backup_monitoring', '0001_initial'), ('backup_monitoring', '0002_msp_wide_nullable_customer'), ('backup_monitoring', '0003_backupconnection_allow_private_address'), ('backup_monitoring', '0004_coverage_replication_comet')]

    initial = True

    dependencies = [
        ('assets', '0031_vendor_category'),
        ('core', '0131_missing_doc_tickets'),
        ('psa', '0109_missing_doc_tickets'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='BackupAlertPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('missed_threshold_hours', models.PositiveIntegerField(default=26, help_text='Alert when a job has no successful run for this long.')),
                    ('consecutive_failures', models.PositiveIntegerField(default=2, help_text='Alert when the last N runs of a job all failed.')),
                    ('capacity_pct', models.PositiveIntegerField(default=85, help_text='Alert when a repository is this full.')),
                    ('alert_missing_protected_device', models.BooleanField(default=True, help_text='Alert when a protected system has no backup job.')),
                    ('restore_test_max_age_days', models.PositiveIntegerField(default=180, help_text='Restore tests older than this are shown as overdue.')),
                    ('auto_ticket', models.BooleanField(default=False, help_text='Open a PSA ticket for each new warning/critical alert (one per alert, never duplicated).')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='backup_alert_policy', to='core.organization')),
                    ('alert_restore_failures', models.BooleanField(default=True, help_text='Alert when the latest restore test of a system failed.')),
                    ('alert_unprotected_assets', models.BooleanField(default=True, help_text='Alert for assets an administrator confirmed no backup covers.')),
                    ('replication_lag_hours', models.PositiveIntegerField(default=24, help_text='Alert when a replication copy has not succeeded for this long.')),
                    ('rpo_hours', models.PositiveIntegerField(blank=True, help_text="Recovery point objective: alert when the newest completed backup is older than this. A device's own RPO (Customer 360 recovery objectives) takes precedence. Empty = off.", null=True)),
                ],
                options={
                    'verbose_name_plural': 'backup alert policies',
                },
            ),
            migrations.CreateModel(
                name='BackupConnection',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('provider', models.CharField(choices=[('pbs', 'Proxmox Backup Server'), ('comet', 'Comet Backup (Management Server)'), ('veeam', 'Veeam Backup & Replication (REST API)'), ('restic', 'restic (push reports)'), ('borg', 'BorgBackup (push reports)'), ('kopia', 'Kopia (push reports)')], max_length=20)),
                    ('name', models.CharField(max_length=120)),
                    ('credentials', vault.secret_fields.SealedTextField(blank=True)),
                    ('base_url', models.URLField(blank=True, help_text='e.g. https://pbs.example.com:8007 (API providers only).')),
                    ('verify_tls', models.BooleanField(default=True)),
                    ('ingest_id', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                    ('ingest_secret', vault.secret_fields.SealedTextField(blank=True)),
                    ('last_ingest_at', models.DateTimeField(blank=True, null=True)),
                    ('last_poll_at', models.DateTimeField(blank=True, help_text='Last successful contact (poll or accepted report).', null=True)),
                    ('last_poll_attempt_at', models.DateTimeField(blank=True, null=True)),
                    ('last_poll_status', models.CharField(blank=True, help_text='ok / error', max_length=20)),
                    ('last_poll_error', models.TextField(blank=True)),
                    ('active', models.BooleanField(default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('customer', models.ForeignKey(blank=True, help_text='Optional: pin everything this connection reports to one customer.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='backup_connections_for_customer', to='core.organization')),
                    ('organization', models.ForeignKey(blank=True, help_text='The customer this connection belongs to. Empty = MSP-wide (one backup server serving many customers).', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='backup_connections', to='core.organization')),
                    ('allow_private_address', models.BooleanField(default=False, help_text='Allow a private (LAN) address such as 10.x, 172.16-31.x or 192.168.x. Only MSP staff who manage every customer can change this; changes are audited.', verbose_name='Server is on a private network')),
                    ('capabilities', models.JSONField(blank=True, default=dict)),
                    ('console_url', models.URLField(blank=True, help_text='Optional: the provider console address used for deep links (defaults to the server address).')),
                ],
                options={
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='BackupJob',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('external_id', models.CharField(max_length=255)),
                    ('name', models.CharField(max_length=255)),
                    ('schedule', models.CharField(blank=True, max_length=255)),
                    ('retention', models.CharField(blank=True, max_length=255)),
                    ('expected_interval_hours', models.PositiveIntegerField(blank=True, help_text='Overrides the policy "missed" threshold for this job.', null=True)),
                    ('last_run_at', models.DateTimeField(blank=True, null=True)),
                    ('last_status', models.CharField(blank=True, max_length=10)),
                    ('last_success_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='jobs', to='backup_monitoring.backupconnection')),
                    ('organization', models.ForeignKey(blank=True, help_text='The customer whose data this job protects (empty = unmapped).', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='backup_jobs', to='core.organization')),
                    ('system', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='jobs', to='backup_monitoring.protectedsystem')),
                    ('console_path', models.CharField(blank=True, max_length=500)),
                    ('protected_bytes', models.BigIntegerField(blank=True, null=True)),
                    ('verification_state', models.CharField(blank=True, help_text='ok / failed / empty = not reported', max_length=10)),
                    ('verified_at', models.DateTimeField(blank=True, null=True)),
                ],
                options={
                    'ordering': ['name'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'external_id'), name='uniq_bm_job')],
                },
            ),
            migrations.CreateModel(
                name='BackupRepository',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('external_id', models.CharField(max_length=255)),
                    ('name', models.CharField(max_length=255)),
                    ('total_bytes', models.BigIntegerField(blank=True, null=True)),
                    ('used_bytes', models.BigIntegerField(blank=True, null=True)),
                    ('available', models.BooleanField(default=True)),
                    ('message', models.CharField(blank=True, max_length=500)),
                    ('last_checked_at', models.DateTimeField(blank=True, null=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='repositories', to='backup_monitoring.backupconnection')),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='backup_repositories', to='core.organization')),
                ],
                options={
                    'ordering': ['name'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'external_id'), name='uniq_bm_repo')],
                },
            ),
            migrations.CreateModel(
                name='BackupRun',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('external_id', models.CharField(max_length=255)),
                    ('started_at', models.DateTimeField()),
                    ('finished_at', models.DateTimeField(blank=True, null=True)),
                    ('status', models.CharField(choices=[('success', 'Success'), ('warning', 'Warning'), ('failed', 'Failed'), ('missed', 'Missed'), ('running', 'Running')], max_length=10)),
                    ('bytes_processed', models.BigIntegerField(blank=True, null=True)),
                    ('duration_seconds', models.PositiveIntegerField(blank=True, null=True)),
                    ('message', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='runs', to='backup_monitoring.backupconnection')),
                    ('job', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='runs', to='backup_monitoring.backupjob')),
                ],
                options={
                    'ordering': ['-started_at'],
                    'indexes': [models.Index(fields=['job', '-started_at'], name='backup_moni_job_id_b7c937_idx')],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'external_id'), name='uniq_bm_run')],
                },
            ),
            migrations.CreateModel(
                name='ProtectedSystem',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=255)),
                    ('external_id', models.CharField(max_length=255)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='backup_systems', to='assets.asset')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='systems', to='backup_monitoring.backupconnection')),
                    ('customer', models.ForeignKey(blank=True, help_text='Empty until mapped (systems found by an MSP-wide connection).', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='backup_protected_systems', to='core.organization')),
                    ('console_path', models.CharField(blank=True, help_text='Deep link path in the provider console.', max_length=500)),
                    ('group_name', models.CharField(blank=True, help_text='Provider grouping, e.g. the Comet user account or tenant.', max_length=255)),
                    ('hostname', models.CharField(blank=True, max_length=255)),
                    ('match_reason', models.CharField(blank=True, max_length=200)),
                    ('match_state', models.CharField(choices=[('unmatched', 'Not matched'), ('suggested', 'Suggested match (review)'), ('confirmed', 'Matched'), ('rejected', 'Suggestion rejected')], default='unmatched', max_length=12)),
                    ('matched_at', models.DateTimeField(blank=True, null=True)),
                    ('matched_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('serial_number', models.CharField(blank=True, max_length=255)),
                    ('suggested_asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.asset')),
                ],
                options={
                    'ordering': ['name'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'external_id'), name='uniq_bm_system')],
                },
            ),
            migrations.CreateModel(
                name='BackupAlert',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('missed', 'Missed backup'), ('failed', 'Backup failed'), ('repeated_failures', 'Repeated failures'), ('capacity', 'Repository capacity'), ('repo_unavailable', 'Repository unavailable'), ('no_job', 'Protected system has no job'), ('stale', 'No recent data from connection')], max_length=20)),
                    ('severity', models.CharField(choices=[('warning', 'Warning'), ('critical', 'Critical')], default='warning', max_length=10)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('acknowledged', 'Acknowledged'), ('resolved', 'Resolved')], default='open', max_length=15)),
                    ('title', models.CharField(max_length=300)),
                    ('detail', models.TextField(blank=True)),
                    ('dedup_key', models.CharField(max_length=300)),
                    ('first_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('occurrences', models.PositiveIntegerField(default=1)),
                    ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('acknowledged_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, help_text='Customer the alert concerns; empty = MSP-wide / unmapped.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='backup_alerts', to='core.organization')),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticket')),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='backup_monitoring.backupconnection')),
                    ('job', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='backup_monitoring.backupjob')),
                    ('repository', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='backup_monitoring.backuprepository')),
                    ('system', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='backup_monitoring.protectedsystem')),
                    ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='assets.asset')),
                    ('resolution', models.CharField(blank=True, max_length=20)),
                    ('resolution_note', models.CharField(blank=True, max_length=500)),
                    ('resolved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['-last_seen_at'],
                    'indexes': [models.Index(fields=['organization', 'status'], name='backup_moni_organiz_d3a76b_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('status__in', ['open', 'acknowledged'])), fields=('connection', 'dedup_key'), name='uniq_bm_live_alert')],
                },
            ),
            migrations.CreateModel(
                name='RestoreTest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('system_name', models.CharField(blank=True, help_text='Used when the system is not one of the monitored systems.', max_length=255)),
                    ('tested_on', models.DateField()),
                    ('result', models.CharField(choices=[('passed', 'Passed'), ('partial', 'Partial'), ('failed', 'Failed')], max_length=10)),
                    ('verified_by_name', models.CharField(blank=True, max_length=150)),
                    ('notes', models.TextField(blank=True)),
                    ('source', models.CharField(choices=[('manual', 'Recorded manually'), ('imported', 'Imported')], default='manual', max_length=10)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='backup_restore_tests', to='core.organization')),
                    ('system', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='restore_tests', to='backup_monitoring.protectedsystem')),
                    ('verified_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'ordering': ['-tested_on', '-pk'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('backup_monitoring', '0003_backupconnection_allow_private_address').Migration.operations[1],  # RunPython
        migrations.AlterField(
            model_name='backupalert',
            name='connection',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='backup_monitoring.backupconnection'),
        ),
        migrations.AlterField(
            model_name='backupalert',
            name='kind',
            field=models.CharField(choices=[('missed', 'Missed backup'), ('failed', 'Backup failed'), ('repeated_failures', 'Repeated failures'), ('capacity', 'Repository capacity'), ('repo_unavailable', 'Repository unavailable'), ('no_job', 'Protected system has no job'), ('stale', 'No recent data from connection'), ('rpo', 'Backup older than the RPO'), ('replication_failed', 'Replication failed'), ('replication_lag', 'Replication lagging'), ('unprotected', 'Device not protected'), ('restore_failed', 'Restore test failed')], max_length=20),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='AssetBackupCoverage',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('decision', models.CharField(choices=[('not_protected', 'Confirmed: no backup covers it'), ('not_required', 'Backup not required')], max_length=15)),
                    ('note', models.CharField(blank=True, max_length=500)),
                    ('decided_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('asset', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='backup_coverage', to='assets.asset')),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='backup_coverage_decisions', to='core.organization')),
                ],
            ),
            migrations.CreateModel(
                name='BackupGroupMapping',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('group_name', models.CharField(max_length=255)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='group_mappings', to='backup_monitoring.backupconnection')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                ],
                options={
                    'ordering': ['group_name'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'group_name'), name='uniq_bm_group_mapping')],
                },
            ),
            migrations.CreateModel(
                name='BackupReplication',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('external_id', models.CharField(max_length=255)),
                    ('name', models.CharField(max_length=255)),
                    ('target', models.CharField(blank=True, max_length=255)),
                    ('state', models.CharField(choices=[('ok', 'OK'), ('failed', 'Failed'), ('running', 'Running'), ('unknown', 'Not reported')], default='unknown', max_length=10)),
                    ('last_run_at', models.DateTimeField(blank=True, null=True)),
                    ('last_success_at', models.DateTimeField(blank=True, null=True)),
                    ('lag_seconds', models.PositiveBigIntegerField(blank=True, null=True)),
                    ('message', models.CharField(blank=True, max_length=500)),
                    ('last_checked_at', models.DateTimeField(blank=True, null=True)),
                    ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='replications', to='backup_monitoring.backupconnection')),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='backup_replications', to='core.organization')),
                ],
                options={
                    'ordering': ['name'],
                    'constraints': [models.UniqueConstraint(fields=('connection', 'external_id'), name='uniq_bm_replication')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='backupalert',
            name='replication',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to='backup_monitoring.backupreplication'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AddConstraint(
            model_name='backupalert',
            constraint=models.UniqueConstraint(condition=models.Q(('connection__isnull', True), ('status__in', ['open', 'acknowledged'])), fields=('organization', 'dedup_key'), name='uniq_bm_live_customer_alert'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('backup_monitoring', '0004_coverage_replication_comet').Migration.operations[33],  # RunPython
    ]
