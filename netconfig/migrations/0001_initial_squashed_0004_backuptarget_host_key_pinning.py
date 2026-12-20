# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 4 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('netconfig', '0001_initial'), ('netconfig', '0002_backuptarget'), ('netconfig', '0003_configbackup_change_request_configbackup_drift_state'), ('netconfig', '0004_backuptarget_host_key_pinning')]

    initial = True

    dependencies = [
        ('assets', '0025_remediationsuggestion'),
        ('core', '0067_alter_scheduledtask_task_type'),
        ('psa', '0062_ticket_is_status_page'),
        ('vault', '0014_webextensionauthtoken'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ConfigBackup',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('body', models.TextField(help_text='The configuration text as captured.')),
                    ('content_hash', models.CharField(db_index=True, help_text='SHA-256 of the body. Used to detect an unchanged config.', max_length=64)),
                    ('captured_at', models.DateTimeField(db_index=True)),
                    ('last_seen_at', models.DateTimeField(help_text='Most recent capture that produced this exact config. A device left alone moves this rather than writing a copy.')),
                    ('source', models.CharField(choices=[('manual', 'Pasted or uploaded by hand'), ('ssh', 'Collected over SSH'), ('scp', 'Collected over SCP'), ('api', 'Collected from a vendor API'), ('import', 'Imported from another system')], default='manual', max_length=20)),
                    ('firmware_version', models.CharField(blank=True, help_text='Running firmware at capture time, when the device reports it.', max_length=120)),
                    ('is_approved', models.BooleanField(default=False, help_text='Marks this as the known-good configuration to compare against.')),
                    ('note', models.CharField(blank=True, max_length=255)),
                    ('asset', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='config_backups', to='assets.asset')),
                    ('captured_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='config_backups_captured', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='config_backups', to='core.organization')),
                    ('change_request', models.ForeignKey(blank=True, help_text='The approved change this snapshot fell inside, when it did.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='config_backups', to='psa.changerequest')),
                    ('drift_state', models.CharField(blank=True, choices=[('', 'Not classified'), ('baseline', 'Matches the approved baseline'), ('expected', 'Changed inside an approved change window'), ('unauthorized', 'Changed outside any approved change window'), ('no_baseline', 'No approved baseline to compare against')], default='', help_text='How this snapshot compared to the approved baseline when it was taken.', max_length=20)),
                ],
                options={
                    'db_table': 'netconfig_backups',
                    'ordering': ['-captured_at'],
                    'indexes': [models.Index(fields=['asset', '-captured_at'], name='netcfg_asset_time_idx')],
                },
            ),
            migrations.CreateModel(
                name='BackupTarget',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('is_enabled', models.BooleanField(default=True, help_text='Uncheck to skip this device on scheduled runs.')),
                    ('host', models.CharField(help_text="Hostname or IP to connect to. Falls back to nothing — the asset's own IP is not assumed, because the management address is often not the one on the asset record.", max_length=255)),
                    ('port', models.PositiveIntegerField(default=22)),
                    ('username', models.CharField(max_length=150)),
                    ('adapter', models.CharField(default='generic', help_text='Platform. Decides which command prints the running config.', max_length=40)),
                    ('config_command', models.CharField(blank=True, help_text='Overrides the adapter default. For an appliance nobody wrote an adapter for.', max_length=255)),
                    ('version_command', models.CharField(blank=True, max_length=255)),
                    ('cadence_hours', models.PositiveIntegerField(default=24, help_text='Minimum hours between scheduled collections. Default daily.')),
                    ('last_attempt_at', models.DateTimeField(blank=True, null=True)),
                    ('last_success_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.TextField(blank=True)),
                    ('asset', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='config_backup_target', to='assets.asset')),
                    ('credential', models.ForeignKey(blank=True, help_text='Vault entry holding the password. Deleting it disables collection rather than silently falling back to anything.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='config_backup_targets', to='vault.password')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='config_backup_targets', to='core.organization')),
                    ('allow_legacy_ssh_rsa', models.BooleanField(default=False, help_text='Accept SHA-1 "ssh-rsa" host-key signatures (old devices only)')),
                    ('host_key', models.TextField(blank=True, help_text='Approved public key, base64 (as in known_hosts)')),
                    ('host_key_approved_at', models.DateTimeField(blank=True, null=True)),
                    ('host_key_approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('host_key_fingerprint', models.CharField(blank=True, help_text='SHA256:… of the approved key', max_length=80)),
                    ('host_key_type', models.CharField(blank=True, max_length=40)),
                    ('pending_host_key', models.TextField(blank=True)),
                    ('pending_host_key_fingerprint', models.CharField(blank=True, max_length=80)),
                    ('pending_host_key_seen_at', models.DateTimeField(blank=True, null=True)),
                    ('pending_host_key_type', models.CharField(blank=True, max_length=40)),
                ],
                options={
                    'db_table': 'netconfig_targets',
                    'ordering': ['asset__name'],
                },
            ),
        ]),
    ]
