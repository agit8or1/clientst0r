# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 6 migrations in `replaces`; a database that has applied them keeps them and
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

    replaces = [('audit', '0001_initial'), ('audit', '0002_redact_refused_object_names'), ('audit', '0003_audit_chain'), ('audit', '0004_audit_ship_targets'), ('audit', '0005_auditlog_org_kept_on_customer_delete'), ('audit', '0006_retention_policy')]

    initial = True

    dependencies = [
        ('assets', '0029_serial_events'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('core', '0139_offline_access_settings_devices'),
        ('docs', '0020_agreement_reminder_opt_out'),
        ('vault', '0016_password_encrypted_notes'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='AuditLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('username', models.CharField(blank=True, max_length=150)),
                ('action', models.CharField(choices=[('create', 'Create'), ('read', 'Read'), ('update', 'Update'), ('delete', 'Delete'), ('login', 'Login'), ('logout', 'Logout'), ('login_failed', 'Login Failed'), ('api_call', 'API Call'), ('sync', 'PSA Sync'), ('export', 'Export'), ('import', 'Import')], max_length=50)),
                ('object_type', models.CharField(blank=True, max_length=100)),
                ('object_id', models.PositiveIntegerField(blank=True, null=True)),
                ('object_repr', models.CharField(blank=True, max_length=255)),
                ('description', models.TextField(blank=True)),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                ('user_agent', models.TextField(blank=True)),
                ('path', models.CharField(blank=True, max_length=500)),
                ('timestamp', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('extra_data', models.JSONField(blank=True, default=dict)),
                ('success', models.BooleanField(default=True)),
                ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_logs', to='core.organization')),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_logs', to=settings.AUTH_USER_MODEL)),
                ('chain_kid', models.CharField(blank=True, max_length=16)),
                ('chain_mac', models.CharField(blank=True, max_length=64)),
                ('chain_seq', models.BigIntegerField(blank=True, null=True, unique=True)),
            ],
            options={
                'db_table': 'audit_logs',
                'ordering': ['-timestamp'],
                'indexes': [models.Index(fields=['organization', '-timestamp'], name='audit_logs_organiz_ab3135_idx'), models.Index(fields=['user', '-timestamp'], name='audit_logs_user_id_e11c73_idx'), models.Index(fields=['action', '-timestamp'], name='audit_logs_action_f48619_idx'), models.Index(fields=['object_type', 'object_id'], name='audit_logs_object__457405_idx')],
            },
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('audit', '0002_redact_refused_object_names').Migration.operations[0],  # RunPython
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='AuditChainState',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('base_seq', models.BigIntegerField(default=0)),
                    ('base_mac', models.CharField(blank=True, max_length=64)),
                    ('head_seq', models.BigIntegerField(default=0)),
                    ('head_mac', models.CharField(blank=True, max_length=64)),
                    ('sealed_at', models.DateTimeField(blank=True, null=True)),
                    ('verified_at', models.DateTimeField(blank=True, null=True)),
                    ('verify_ok', models.BooleanField(null=True)),
                    ('verify_detail', models.TextField(blank=True)),
                    ('first_broken_seq', models.BigIntegerField(blank=True, null=True)),
                    ('root_key_required', models.BooleanField(default=False)),
                    ('verify_summary', models.JSONField(blank=True, default=dict)),
                ],
                options={
                    'db_table': 'audit_chain_state',
                },
            ),
            migrations.CreateModel(
                name='AuditShipTarget',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=100)),
                    ('kind', models.CharField(choices=[('syslog_tls', 'Syslog over TLS (RFC 5424 / 5425)'), ('https', 'HTTPS endpoint')], max_length=20)),
                    ('host', models.CharField(blank=True, help_text='Syslog collector host name', max_length=255)),
                    ('port', models.PositiveIntegerField(default=6514)),
                    ('url', models.URLField(blank=True, help_text='HTTPS endpoint', max_length=500)),
                    ('http_format', models.CharField(choices=[('ndjson', 'JSON lines, Authorization: Bearer'), ('splunk_hec', 'Splunk HTTP Event Collector')], default='ndjson', max_length=20)),
                    ('token', vault.secret_fields.EncryptedTextField(blank=True, default='', help_text='Bearer / HEC token (stored encrypted)')),
                    ('ca_pem', models.TextField(blank=True, help_text='Extra CA certificate (PEM) for a private collector')),
                    ('enabled', models.BooleanField(default=True)),
                    ('shipped_through_seq', models.BigIntegerField(default=0)),
                    ('last_ok_at', models.DateTimeField(blank=True, null=True)),
                    ('last_attempt_at', models.DateTimeField(blank=True, null=True)),
                    ('last_error', models.CharField(blank=True, max_length=500)),
                    ('failures', models.PositiveIntegerField(default=0)),
                    ('next_attempt_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'audit_ship_targets',
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='AuditRetentionPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('action_class', models.CharField(max_length=40, unique=True)),
                    ('keep_days', models.PositiveIntegerField()),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'audit_retention_policies',
                    'ordering': ['action_class'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='auditlog',
            name='organization',
            field=models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='audit_logs', to='core.organization'),
        ),
        migrations.AlterField(
            model_name='auditlog',
            name='user',
            field=models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='audit_logs', to=settings.AUTH_USER_MODEL),
        ),
    ]
