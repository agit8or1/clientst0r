# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 18 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.deletion
import core.migration_ops
import datetime
import django.db.models.deletion
import django.utils.timezone
import uuid
import vault.models_detection
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('vault', '0019_security_state'), ('vault', '0020_keystore'), ('vault', '0025_webextensionauthtoken_policy_fields'), ('vault', '0022_classification'), ('vault', '0021_envelope_v3'), ('vault', '0026_merge_vault_wave2'), ('vault', '0030_lockdown_recovery'), ('vault', '0029_detection'), ('vault', '0028_approvals'), ('vault', '0027_rotation_jobs'), ('vault', '0031_merge_vault_wave3'), ('vault', '0032_migration_tooling'), ('vault', '0034_s4_host_proof'), ('vault', '0033_s3_restore_test_finalize'), ('vault', '0033_s2_stepup_claims'), ('vault', '0034_merge_wave_s'), ('vault', '0035_merge_host_proof'), ('vault', '0036_cascade_checked')]

    dependencies = [
        ('audit', '0005_auditlog_org_kept_on_customer_delete'),
        ('core', '0158_webhook_outbox'),
        ('psa', '0116_b3_report'),
        ('vault', '0018_webextensionauthtoken_master_paired_at'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        _historical('vault', '0019_security_state').Migration.operations[0],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='VaultPolicyGeneration',
                fields=[
                    ('id', models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                    ('value', models.BigIntegerField(default=0)),
                ],
                options={
                    'verbose_name': 'Vault policy generation',
                    'db_table': 'vault_policy_generation',
                },
            ),
            migrations.CreateModel(
                name='VaultAccessCounter',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('actor_id', models.BigIntegerField(default=0)),
                    ('source', models.CharField(blank=True, default='', max_length=64)),
                    ('metric', models.CharField(max_length=48)),
                    ('bucket', models.BigIntegerField(help_text='Minutes since the Unix epoch (UTC).')),
                    ('count', models.PositiveIntegerField(default=0)),
                ],
                options={
                    'db_table': 'vault_access_counter',
                    'indexes': [models.Index(fields=['bucket'], name='vault_counter_bucket')],
                    'constraints': [models.UniqueConstraint(fields=('actor_id', 'source', 'metric', 'bucket'), name='vault_counter_key_uniq')],
                },
            ),
            migrations.CreateModel(
                name='VaultCustomerTouch',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('actor_id', models.BigIntegerField()),
                    ('organization_id', models.BigIntegerField()),
                    ('bucket', models.BigIntegerField(help_text='Minutes since the Unix epoch (UTC).')),
                ],
                options={
                    'db_table': 'vault_customer_touch',
                    'indexes': [models.Index(fields=['actor_id', 'bucket'], name='vault_touch_actor_bucket')],
                    'constraints': [models.UniqueConstraint(fields=('actor_id', 'organization_id', 'bucket'), name='vault_touch_key_uniq')],
                },
            ),
            migrations.CreateModel(
                name='VaultLockdown',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('scope', models.CharField(choices=[('install', 'Whole install'), ('customer', 'One customer'), ('user', 'One user'), ('credentials', 'Selected credentials'), ('classification', 'One classification'), ('api', 'API access (REST and GraphQL)'), ('extension', 'Browser extension'), ('mobile', 'Mobile app')], max_length=16)),
                    ('classification', models.CharField(blank=True, max_length=32)),
                    ('reason', models.TextField(blank=True)),
                    ('activated_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('activation_generation', models.BigIntegerField(default=0)),
                    ('recovered_at', models.DateTimeField(blank=True, db_index=True, null=True)),
                    ('recovery_method', models.CharField(blank=True, choices=[('console', 'Server console'), ('ui', 'Web interface')], max_length=16)),
                    ('activated_by', models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='vault_lockdowns', to='core.organization')),
                    ('recovered_by', models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('target_user', models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='vault_lockdowns_targeting', to=settings.AUTH_USER_MODEL)),
                    ('incident', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='vault.vaultsecurityincident')),
                ],
                options={
                    'db_table': 'vault_lockdown',
                    'ordering': ['-activated_at', '-id'],
                },
            ),
            migrations.CreateModel(
                name='VaultSecurityIncident',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('severity', models.CharField(choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='medium', max_length=10)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('acknowledged', 'Acknowledged'), ('resolved', 'Resolved')], db_index=True, default='open', max_length=16)),
                    ('rule_key', models.CharField(max_length=64)),
                    ('actor_id', models.BigIntegerField(blank=True, db_index=True, help_text='User id of the actor (no foreign key: kept after deletion).', null=True)),
                    ('source', models.CharField(blank=True, help_text='Source address for incidents not tied to a signed-in actor.', max_length=64)),
                    ('dedupe_key', models.CharField(max_length=191, unique=True)),
                    ('first_seen', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_seen', models.DateTimeField(default=django.utils.timezone.now)),
                    ('occurrences', models.PositiveIntegerField(default=1)),
                    ('summary', models.TextField(blank=True)),
                    ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('resolution', models.TextField(blank=True)),
                    ('acknowledged_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('lockdown', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='incidents', to='vault.vaultlockdown')),
                    ('organization', models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='vault_security_incidents', to='core.organization')),
                    ('resolved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticket')),
                ],
                options={
                    'db_table': 'vault_security_incident',
                    'ordering': ['-last_seen', '-id'],
                    'indexes': [models.Index(fields=['status', 'severity'], name='vault_inc_status_sev'), models.Index(fields=['organization', 'status'], name='vault_inc_org_status')],
                },
            ),
            migrations.CreateModel(
                name='VaultIncidentNote',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('body', models.TextField()),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('author', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('incident', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='notes', to='vault.vaultsecurityincident')),
                ],
                options={
                    'db_table': 'vault_incident_note',
                    'ordering': ['created_at', 'id'],
                },
            ),
            migrations.CreateModel(
                name='VaultSecuritySettings',
                fields=[
                    ('id', models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                    ('notify_email', models.BooleanField(default=True, help_text='E-mail security administrators about new high and critical incidents.')),
                    ('ticket_min_severity', models.CharField(choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='high', max_length=10)),
                    ('single_admin_mode', models.BooleanField(default=False, help_text='One administrator: Critical credentials fall back from two-person approval to one approval with a mandatory reason and administrator notification.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('ticket_queue', models.ForeignKey(blank=True, db_constraint=False, help_text='Open an internal ticket in this queue for new incidents (none = no tickets).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.queue')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Vault security settings',
                    'verbose_name_plural': 'Vault security settings',
                    'db_table': 'vault_security_settings',
                },
            ),
            migrations.CreateModel(
                name='VaultSessionGeneration',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('scope', models.CharField(choices=[('install', 'Install'), ('organization', 'Customer'), ('user', 'User')], max_length=16)),
                    ('scope_id', models.BigIntegerField(default=0)),
                    ('value', models.BigIntegerField(default=0)),
                ],
                options={
                    'db_table': 'vault_session_generation',
                    'constraints': [models.UniqueConstraint(fields=('scope', 'scope_id'), name='vault_sessgen_scope_uniq')],
                },
            ),
            migrations.CreateModel(
                name='VaultSuspension',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('rule_key', models.CharField(max_length=64)),
                    ('channels', models.JSONField(blank=True, default=list)),
                    ('reason', models.TextField(blank=True)),
                    ('dedupe_key', models.CharField(max_length=191, unique=True)),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_seen', models.DateTimeField(default=django.utils.timezone.now)),
                    ('occurrences', models.PositiveIntegerField(default=1)),
                    ('expires_at', models.DateTimeField(blank=True, null=True)),
                    ('lifted_at', models.DateTimeField(blank=True, null=True)),
                    ('incident', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='suspensions', to='vault.vaultsecurityincident')),
                    ('lifted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vault_suspensions', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_suspension',
                    'ordering': ['-created_at', '-id'],
                    'indexes': [models.Index(fields=['user', 'lifted_at'], name='vault_susp_user_lifted')],
                },
            ),
            migrations.CreateModel(
                name='VaultLockdownTarget',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('lockdown', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='targets', to='vault.vaultlockdown')),
                    ('password', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='vault.password')),
                ],
                options={
                    'db_table': 'vault_lockdown_target',
                    'constraints': [models.UniqueConstraint(fields=('lockdown', 'password'), name='vault_lockdown_target_uniq')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('vault', '0019_security_state').Migration.operations[15],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='VaultCryptoState',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('install_id', models.CharField(blank=True, max_length=36)),
                    ('envelope_writes', models.BooleanField(default=False)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('field_writes', models.BooleanField(default=False, help_text='Integration and service secrets are written with the root-derived key (enc3$, 151.21).')),
                    ('legacy_reads_off', models.BooleanField(default=False, help_text='Finalized (151.18): legacy-format vault entries and enc2$ integration secrets are refused on read. Reversible from Vault Migration while the kept legacy copies exist.')),
                ],
                options={
                    'db_table': 'vault_crypto_state',
                },
            ),
            migrations.CreateModel(
                name='VaultRootKeyRef',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kid', models.CharField(max_length=16, unique=True)),
                    ('fingerprint', models.CharField(help_text='HMAC-SHA256(key, "cs0r-root-fingerprint")[:16]; identifies the key, cannot recover it.', max_length=32)),
                    ('status', models.CharField(choices=[('active', 'Active'), ('decrypt_only', 'Decrypt only'), ('retired', 'Retired')], default='active', max_length=16)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.CharField(blank=True, help_text='OS user who ran vault_keys.', max_length=150)),
                ],
                options={
                    'db_table': 'vault_root_key_refs',
                    'ordering': ['created_at', 'kid'],
                },
            ),
            migrations.CreateModel(
                name='VaultRecoveryVerification',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('root_kit', 'Root key recovery kit')], max_length=32)),
                    ('ok', models.BooleanField()),
                    ('at', models.DateTimeField(auto_now_add=True)),
                    ('by_label', models.CharField(blank=True, help_text='OS user for console verifications.', max_length=150)),
                    ('kids', models.JSONField(blank=True, default=list)),
                    ('fingerprints', models.JSONField(blank=True, default=dict)),
                    ('detail', models.CharField(blank=True, max_length=300)),
                    ('by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_recovery_verifications',
                    'ordering': ['-at'],
                    'indexes': [models.Index(fields=['kind', 'ok', '-at'], name='vault_recver_kind_ok_at')],
                },
            ),
            migrations.CreateModel(
                name='VaultClassificationPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('classification', models.CharField(choices=[('standard', 'Standard'), ('sensitive', 'Sensitive'), ('privileged', 'Privileged'), ('critical', 'Critical')], max_length=16)),
                    ('settings', models.JSONField(blank=True, default=dict)),
                    ('mandatory_fields', models.JSONField(blank=True, default=list)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.ForeignKey(blank=True, help_text='Empty for the install-wide policy.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Vault classification policy',
                    'verbose_name_plural': 'Vault classification policies',
                    'db_table': 'vault_classification_policy',
                    'constraints': [models.UniqueConstraint(fields=('organization', 'classification'), name='uniq_vault_class_policy_org'), models.UniqueConstraint(condition=models.Q(('organization__isnull', True)), fields=('classification',), name='uniq_vault_class_policy_global')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='webextensionauthtoken',
            name='mfa_verified',
            field=models.BooleanField(default=False, help_text='Issued from a session verified with a second factor (or a passkey). Credentials whose policy requires MFA are refused to tokens without it.'),
        ),
        migrations.AddField(
            model_name='webextensionauthtoken',
            name='revoked_reason',
            field=models.CharField(blank=True, default='', help_text='Why the token was revoked (user, password_changed, two_factor_reset, ...).', max_length=40),
        ),
        migrations.AddField(
            model_name='password',
            name='classification',
            field=models.CharField(choices=[('standard', 'Standard'), ('sensitive', 'Sensitive'), ('privileged', 'Privileged'), ('critical', 'Critical')], db_index=True, default='standard', max_length=16),
        ),
        migrations.AddField(
            model_name='password',
            name='policy_overrides',
            field=models.JSONField(blank=True, default=dict, help_text='Stricter-only policy settings for this credential.'),
        ),
        migrations.AddField(
            model_name='password',
            name='protection',
            field=models.CharField(choices=[('server', 'Server-side encryption'), ('host_proof', 'Host-proof')], default='server', max_length=12),
        ),
        migrations.AddField(
            model_name='password',
            name='usage',
            field=models.CharField(choices=[('human', 'Human use'), ('service', 'Service / integration')], default='human', help_text='Service credentials are read by the server for an integration.', max_length=10),
        ),
        migrations.AddField(
            model_name='password',
            name='crypto_version',
            field=models.PositiveSmallIntegerField(default=2, editable=False),
        ),
        migrations.AddField(
            model_name='personalvault',
            name='crypto_version',
            field=models.PositiveSmallIntegerField(default=2, editable=False),
        ),
        migrations.AddField(
            model_name='password',
            name='record_uuid',
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.AddField(
            model_name='personalvault',
            name='record_uuid',
            field=models.UUIDField(editable=False, null=True),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('vault', '0021_envelope_v3').Migration.operations[4],  # RunPython
        migrations.AlterField(
            model_name='password',
            name='record_uuid',
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
        migrations.AlterField(
            model_name='personalvault',
            name='record_uuid',
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='VaultCustomerKey',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('version', models.PositiveIntegerField()),
                    ('root_kid', models.CharField(help_text='Root key id this KEK is wrapped under.', max_length=16)),
                    ('wrapped_key', models.TextField(help_text='base64(nonce || AES-256-GCM(root key, KEK)); AAD binds scope, version and root kid.')),
                    ('status', models.CharField(choices=[('active', 'Active'), ('decrypt_only', 'Decrypt only'), ('retired', 'Retired')], default='active', max_length=16)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='vault_customer_keys', to='core.organization')),
                    ('owner_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='vault_personal_keys', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_customer_keys',
                    'ordering': ['organization_id', 'owner_user_id', 'version'],
                    'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('organization__isnull', False), ('owner_user__isnull', True)), models.Q(('organization__isnull', True), ('owner_user__isnull', False)), _connector='OR'), name='vault_custkey_one_scope'), models.UniqueConstraint(condition=models.Q(('organization__isnull', False)), fields=('organization', 'version'), name='vault_custkey_org_version'), models.UniqueConstraint(condition=models.Q(('owner_user__isnull', False)), fields=('owner_user', 'version'), name='vault_custkey_user_version')],
                },
            ),
            migrations.CreateModel(
                name='VaultDataKey',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('record_uuid', models.UUIDField(db_index=True)),
                    ('version', models.PositiveIntegerField()),
                    ('wrapped_key', models.TextField(help_text='base64(nonce || AES-256-GCM(KEK, DEK)); AAD binds scope, record uuid, DEK version and KEK version.')),
                    ('status', models.CharField(choices=[('active', 'Active'), ('decrypt_only', 'Decrypt only'), ('retired', 'Retired')], default='active', max_length=16)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('customer_key', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='data_keys', to='vault.vaultcustomerkey')),
                ],
                options={
                    'db_table': 'vault_data_keys',
                    'ordering': ['record_uuid', 'version'],
                    'constraints': [models.UniqueConstraint(fields=('record_uuid', 'version'), name='vault_datakey_record_version')],
                },
            ),
            migrations.CreateModel(
                name='VaultLockdownRecoveryCode',
                fields=[
                    ('id', models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                    ('code_hash', models.CharField(help_text='Argon2id hash (argon2-cffi encoded form).', max_length=255)),
                    ('set_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('set_via', models.CharField(choices=[('console', 'Server console'), ('ui', 'Web interface')], default='console', max_length=10)),
                    ('version', models.PositiveIntegerField(default=1, help_text='Counts code replacements.')),
                    ('set_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Vault lockdown recovery code',
                    'db_table': 'vault_lockdown_recovery_code',
                },
            ),
            migrations.CreateModel(
                name='VaultRotationTask',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('organization_id', models.BigIntegerField(blank=True, db_index=True, help_text="The credential's customer when the task was created.", null=True)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('rotated', 'Rotated'), ('not_needed', 'Not needed')], db_index=True, default='open', max_length=12)),
                    ('disclosure_count', models.PositiveIntegerField(default=0)),
                    ('last_disclosed_at', models.DateTimeField(blank=True, null=True)),
                    ('completed_at', models.DateTimeField(blank=True, null=True)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('assigned_to', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('completed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('lockdown', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rotation_tasks', to='vault.vaultlockdown')),
                    ('password', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='vault.password')),
                ],
                options={
                    'db_table': 'vault_rotation_task',
                    'ordering': ['status', '-last_disclosed_at', 'id'],
                    'constraints': [models.UniqueConstraint(fields=('lockdown', 'password'), name='vault_rotation_task_uniq')],
                },
            ),
            migrations.CreateModel(
                name='VaultDetectionRule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('key', models.CharField(max_length=48, unique=True)),
                    ('enabled', models.BooleanField(default=True)),
                    ('mode', models.CharField(choices=[('monitor', 'Monitor (record and notify only)'), ('enforce', 'Enforce (suspend / throttle)')], default='monitor', max_length=10)),
                    ('threshold', models.PositiveIntegerField(default=1)),
                    ('window_seconds', models.PositiveIntegerField(default=300)),
                    ('suspend_seconds', models.PositiveIntegerField(default=900)),
                    ('severity', models.CharField(choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='medium', max_length=10)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_detection_rule',
                    'ordering': ['key'],
                },
            ),
            migrations.CreateModel(
                name='VaultDetectionSettings',
                fields=[
                    ('id', models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                    ('business_hours_source', models.CharField(choices=[('calendar', "The customer's SLA calendar (else the fixed hours below)"), ('fixed', 'The fixed hours below')], default='calendar', max_length=10)),
                    ('business_start', models.TimeField(default=datetime.time(8, 0))),
                    ('business_end', models.TimeField(default=datetime.time(18, 0))),
                    ('business_days', models.JSONField(blank=True, default=vault.models_detection._default_days, help_text='Working weekdays, 0 = Monday ... 6 = Sunday.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('last_digest_at', models.DateTimeField(blank=True, help_text='When the last digest of repeat occurrences was sent (at most one every 15 minutes).', null=True)),
                    ('ticket_organization', models.ForeignKey(blank=True, db_constraint=False, help_text='Customer (normally your own company) that tickets for install-wide incidents are filed under. None = install-wide incidents open no ticket.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_detection_settings',
                    'verbose_name': 'Vault detection settings',
                    'verbose_name_plural': 'Vault detection settings',
                },
            ),
            migrations.CreateModel(
                name='VaultKnownDevice',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('user_id', models.BigIntegerField()),
                    ('device_id', models.CharField(max_length=64)),
                    ('first_seen', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_seen', models.DateTimeField(default=django.utils.timezone.now)),
                ],
                options={
                    'db_table': 'vault_known_device',
                    'constraints': [models.UniqueConstraint(fields=('user_id', 'device_id'), name='vault_known_device_uniq')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('vault', '0029_detection').Migration.operations[3],  # RunPython
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='action',
            field=models.CharField(default='reveal_password', max_length=32),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='approvals_received',
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='approvals_required',
            field=models.PositiveSmallIntegerField(default=1),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='channel',
            field=models.CharField(default='web', max_length=16),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='consumed_channel',
            field=models.CharField(blank=True, max_length=16),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='grant_type',
            field=models.CharField(choices=[('single_use', 'One disclosure'), ('window', 'Time window'), ('checkout', 'Checkout')], default='single_use', max_length=16),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='legacy_binding',
            field=models.BooleanField(default=False, help_text='Existed before 151.12; bound at upgrade to its credential, requester, customer, any channel and any reveal action of that credential.'),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization'),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='ticket',
            field=models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticket'),
        ),
        migrations.AddField(
            model_name='vaultrevealrequest',
            name='window_ends',
            field=models.DateTimeField(blank=True, null=True),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='VaultAccessGrant',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('starts', models.DateTimeField(default=django.utils.timezone.now)),
                    ('ends', models.DateTimeField()),
                    ('channels', models.JSONField(default=list, help_text='Channels the grant covers (web, mobile, extension, api).')),
                    ('reason', models.TextField()),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('revoke_reason', models.CharField(blank=True, choices=[('expired', 'Expired'), ('revoked', 'Revoked'), ('offboarded', 'Offboarding'), ('access_review', 'Access review'), ('lockdown', 'Lockdown')], max_length=20)),
                    ('granted_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('password', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='access_grants', to='vault.password')),
                    ('revoked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.ticket')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vault_access_grants', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_access_grant',
                    'ordering': ['-created_at', '-id'],
                    'indexes': [models.Index(fields=['password', 'user', 'revoked_at'], name='vault_grant_lookup'), models.Index(fields=['revoked_at', 'ends'], name='vault_grant_sweep')],
                },
            ),
            migrations.CreateModel(
                name='VaultApprovalDecision',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('approver_username', models.CharField(blank=True, max_length=150)),
                    ('decision', models.CharField(choices=[('approve', 'Approve'), ('deny', 'Deny')], max_length=10)),
                    ('notes', models.TextField(blank=True)),
                    ('self_approval', models.BooleanField(default=False, help_text='Single-administrator fallback: the requester approved after the delay.')),
                    ('decided_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('approver', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('request', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='decisions', to='vault.vaultrevealrequest')),
                ],
                options={
                    'db_table': 'vault_approval_decision',
                    'ordering': ['decided_at', 'id'],
                    'constraints': [models.UniqueConstraint(fields=('request', 'approver'), name='vault_approval_one_per_approver')],
                },
            ),
            migrations.CreateModel(
                name='VaultCheckout',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('reason', models.TextField()),
                    ('channels', models.JSONField(default=list)),
                    ('checked_out_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('due_at', models.DateTimeField()),
                    ('rotate_on_checkin', models.BooleanField(default=True)),
                    ('checked_in_at', models.DateTimeField(blank=True, null=True)),
                    ('close_reason', models.CharField(blank=True, choices=[('checked_in', 'Checked in'), ('expired', 'Expired'), ('revoked', 'Revoked'), ('offboarded', 'Offboarding'), ('access_review', 'Access review'), ('lockdown', 'Lockdown')], max_length=20)),
                    ('approval', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='vault.vaultrevealrequest')),
                    ('checked_in_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('password', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='checkouts', to='vault.password')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vault_checkouts', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_checkout',
                    'ordering': ['-checked_out_at', '-id'],
                    'indexes': [models.Index(fields=['checked_in_at', 'due_at'], name='vault_checkout_sweep')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('checked_in_at__isnull', True)), fields=('password',), name='vault_checkout_one_open')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('vault', '0028_approvals').Migration.operations[13],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='VaultKeyRotationJob',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('root_rewrap', 'Root key rotation: re-wrap customer keys'), ('customer_kek', 'Customer key rotation: re-wrap record keys'), ('credential_dek', 'Credential key rotation: re-encrypt fields'), ('legacy_to_v3', 'Legacy format to envelope v3'), ('fields_to_v3', 'Integration secrets to the root-derived key')], max_length=20)),
                    ('status', models.CharField(choices=[('pending', 'Not started'), ('running', 'Running'), ('paused', 'Paused'), ('verifying', 'Verifying'), ('complete', 'Complete'), ('failed', 'Failed'), ('cancelled', 'Cancelled')], default='pending', max_length=12)),
                    ('record_uuid', models.UUIDField(blank=True, null=True)),
                    ('dry_run', models.BooleanField(default=False)),
                    ('old_kid', models.CharField(blank=True, help_text='Key ids being replaced (labels only).', max_length=64)),
                    ('new_kid', models.CharField(blank=True, help_text='Key id written by this job (label only).', max_length=32)),
                    ('new_key_ref', models.PositiveIntegerField(blank=True, help_text='Row id of the new customer key (customer_kek jobs).', null=True)),
                    ('batch_size', models.PositiveIntegerField(default=200)),
                    ('total', models.PositiveIntegerField(default=0)),
                    ('processed', models.PositiveIntegerField(default=0)),
                    ('failed_count', models.PositiveIntegerField(default=0)),
                    ('conflicts', models.PositiveIntegerField(default=0, help_text='Items changed by someone else mid-batch; retried.')),
                    ('cursor', models.BigIntegerField(default=0, help_text='Highest row id handled in the current pass.')),
                    ('passes', models.PositiveSmallIntegerField(default=1)),
                    ('batches', models.PositiveIntegerField(default=0)),
                    ('lock_ms_total', models.PositiveIntegerField(default=0, help_text='Time spent inside write transactions.')),
                    ('lock_ms_max', models.PositiveIntegerField(default=0, help_text='Longest single write transaction.')),
                    ('work_ms_total', models.PositiveIntegerField(default=0, help_text='Total batch time including preparation.')),
                    ('error_summary', models.JSONField(blank=True, default=list, help_text='[{"ref", "error"}] only: record uuids or key row ids and error classes, never values.')),
                    ('detail', models.CharField(blank=True, help_text='Last status message (no values).', max_length=300)),
                    ('claim_token', models.CharField(blank=True, max_length=32)),
                    ('heartbeat_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by_label', models.CharField(blank=True, max_length=150)),
                    ('started_at', models.DateTimeField(blank=True, null=True)),
                    ('started_by_label', models.CharField(blank=True, help_text='Who started it (user name, or the OS user at the console).', max_length=150)),
                    ('finished_at', models.DateTimeField(blank=True, null=True)),
                    ('verified_at', models.DateTimeField(blank=True, help_text='When the verification pass found no item left on the old key.', null=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('owner_user', models.ForeignKey(blank=True, help_text='Personal vault scope (customer key and migration jobs of one user).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('started_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('cursor_key', models.CharField(blank=True, help_text='Last primary key handled (fields_to_v3 jobs; any key type).', max_length=64)),
                    ('target', models.CharField(blank=True, help_text='Column a fields_to_v3 job converts ("app.Model.field"), label only.', max_length=100)),
                ],
                options={
                    'db_table': 'vault_key_rotation_jobs',
                    'ordering': ['-created_at', '-id'],
                    'indexes': [models.Index(fields=['status', 'kind'], name='vault_rotjob_status_kind')],
                    'constraints': [models.CheckConstraint(condition=models.Q(('organization__isnull', True), ('owner_user__isnull', True), _connector='OR'), name='vault_rotjob_one_scope')],
                },
            ),
            migrations.CreateModel(
                name='VaultLegacyCiphertext',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('record_uuid', models.UUIDField()),
                    ('model_label', models.CharField(help_text='e.g. vault.password', max_length=40)),
                    ('purpose', models.CharField(max_length=40)),
                    ('value', models.TextField()),
                    ('reencoded', models.BooleanField(default=False, help_text='The original was stored in clear; this is its legacy-encrypted form.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('job', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='vault.vaultkeyrotationjob')),
                ],
                options={
                    'db_table': 'vault_legacy_ciphertexts',
                    'ordering': ['record_uuid', 'purpose'],
                    'constraints': [models.UniqueConstraint(fields=('record_uuid', 'purpose'), name='vault_legacyct_record_purpose')],
                },
            ),
            migrations.CreateModel(
                name='VaultMigrationRun',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('stage', models.CharField(choices=[('preflight', 'Preflight'), ('dry_run', 'Dry run'), ('run', 'Migration started'), ('verify', 'Verification'), ('rollback', 'Rollback'), ('writes', 'Write switch'), ('restore_test', 'Backup restore test'), ('finalize', 'Finalize')], max_length=12)),
                    ('ok', models.BooleanField(help_text='None while the jobs of a dry run or migration still run.', null=True)),
                    ('at', models.DateTimeField(auto_now_add=True)),
                    ('finished_at', models.DateTimeField(blank=True, null=True)),
                    ('by_label', models.CharField(blank=True, max_length=150)),
                    ('backup', models.JSONField(blank=True, default=dict)),
                    ('report', models.JSONField(blank=True, default=dict)),
                    ('job_ids', models.JSONField(blank=True, default=list)),
                    ('detail', models.CharField(blank=True, max_length=300)),
                    ('by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_migration_runs',
                    'ordering': ['-at', '-id'],
                    'indexes': [models.Index(fields=['stage', '-at'], name='vault_migrun_stage_at')],
                },
            ),
            migrations.CreateModel(
                name='ProtectedSecret',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('status', models.CharField(choices=[('pending', 'Pending verification'), ('active', 'Active')], default='pending', max_length=10)),
                    ('format', models.CharField(default='cs0r-hp-1', max_length=20)),
                    ('item_key_version', models.PositiveIntegerField(default=1)),
                    ('ciphertext', models.TextField(help_text='AES-256-GCM ciphertext of the secret payload, base64.')),
                    ('iv', models.CharField(max_length=32)),
                    ('protected_metadata', models.JSONField(blank=True, default=list, help_text='Metadata fields moved into the ciphertext (notes, username, url); stored blank in clear.')),
                    ('rekey_required', models.BooleanField(default=False, help_text='A recipient was removed: a remaining holder must rotate the item key.')),
                    ('rotate_at_source', models.BooleanField(default=False, help_text='Someone who lost access may have seen the secret: change it at the source.')),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('protected_at', models.DateTimeField(blank=True, null=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('password', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='protected_secret', to='vault.password')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_hp_protected_secret',
                },
            ),
            migrations.CreateModel(
                name='VaultRecoveryKey',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('version', models.PositiveIntegerField(unique=True)),
                    ('status', models.CharField(choices=[('active', 'Active'), ('retired', 'Retired')], db_index=True, default='active', max_length=10)),
                    ('algorithm', models.CharField(default='ECDH-P256', max_length=20)),
                    ('public_key', models.TextField(help_text='SubjectPublicKeyInfo (DER), base64.')),
                    ('fingerprint', models.CharField(help_text='SHA-256 of the public key (hex).', max_length=64)),
                    ('label', models.CharField(blank=True, max_length=120)),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('retired_at', models.DateTimeField(blank=True, null=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('retired_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_hp_recovery_key',
                    'ordering': ['-version'],
                },
            ),
            migrations.CreateModel(
                name='VaultUserKeypair',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('version', models.PositiveIntegerField()),
                    ('status', models.CharField(choices=[('active', 'Active'), ('superseded', 'Superseded')], db_index=True, default='active', max_length=12)),
                    ('algorithm', models.CharField(default='ECDH-P256', max_length=20)),
                    ('public_key', models.TextField(help_text='SubjectPublicKeyInfo (DER), base64.')),
                    ('fingerprint', models.CharField(db_index=True, help_text='SHA-256 of the public key (hex).', max_length=64)),
                    ('kdf', models.CharField(default='PBKDF2-SHA256', max_length=20)),
                    ('kdf_iterations', models.PositiveIntegerField()),
                    ('kdf_salt', models.CharField(help_text='Base64 salt (16-32 bytes).', max_length=64)),
                    ('wrapped_private_key', models.TextField(help_text='AES-256-GCM(PKCS#8 private key) under the passphrase key.')),
                    ('wrap_iv', models.CharField(max_length=32)),
                    ('recovery_wrapped_private_key', models.TextField(blank=True, help_text='The private key sealed to the recovery public key (opt-in), or empty.')),
                    ('must_change_passphrase', models.BooleanField(default=False, help_text='Set by a recovery reset: the next unlock must choose a new passphrase.')),
                    ('recovered_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('superseded_at', models.DateTimeField(blank=True, null=True)),
                    ('recovered_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('recovery_key', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='user_wraps', to='vault.vaultrecoverykey')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vault_keypairs', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'vault_hp_user_keypair',
                    'ordering': ['user_id', '-version'],
                    'constraints': [models.UniqueConstraint(fields=('user', 'version'), name='vault_hp_keypair_user_version')],
                },
            ),
            migrations.CreateModel(
                name='ProtectedSecretKey',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('item_key_version', models.PositiveIntegerField()),
                    ('wrapped_key', models.TextField(blank=True, help_text='ECIES envelope (JSON) of the item key; blank once revoked.')),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('revoked_at', models.DateTimeField(blank=True, null=True)),
                    ('recipient', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vault_protected_keys', to=settings.AUTH_USER_MODEL)),
                    ('revoked_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('secret', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='keys', to='vault.protectedsecret')),
                    ('wrapped_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('keypair', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='wrapped_items', to='vault.vaultuserkeypair')),
                ],
                options={
                    'db_table': 'vault_hp_protected_key',
                    'ordering': ['secret_id', 'recipient_id'],
                    'indexes': [models.Index(fields=['secret', 'item_key_version'], name='vault_hp_pr_secret__de9373_idx')],
                },
            ),
            migrations.CreateModel(
                name='VaultStepUpClaim',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('stamp_hash', models.CharField(max_length=64, unique=True)),
                    ('user_id', models.BigIntegerField()),
                    ('claimed_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ],
                options={
                    'db_table': 'vault_stepup_claim',
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='vaultcustomerkey',
            name='organization',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='vault_customer_keys', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='vaultcustomerkey',
            name='owner_user',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='vault_personal_keys', to=settings.AUTH_USER_MODEL),
        ),
    ]
