# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 9 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('api', '0001_initial'), ('api', '0002_add_system_package_scan'), ('api', '0003_apikey_scope'), ('api', '0004_apikey_lifecycle'), ('api', '0005_apikey_client_cert'), ('api', '0006_security_key_concurrency'), ('api', '0007_apikey_deactivated_by'), ('api', '0008_apikey_resource_scopes'), ('api', '0009_legacy_key_review')]

    initial = True

    dependencies = [
        ('auth', '0001_initial'),
        ('core', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='APIKey',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(help_text='Descriptive name for this API key', max_length=100)),
                    ('key_hash', models.CharField(db_index=True, max_length=64, unique=True)),
                    ('key_prefix', models.CharField(max_length=20)),
                    ('role', models.CharField(choices=[('admin', 'Admin'), ('editor', 'Editor'), ('owner', 'Owner'), ('readonly', 'Read-Only')], default='readonly', max_length=20)),
                    ('is_active', models.BooleanField(default=True)),
                    ('last_used_at', models.DateTimeField(blank=True, null=True)),
                    ('last_used_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='api_keys', to='core.organization')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='api_keys', to=settings.AUTH_USER_MODEL)),
                    ('scope', models.CharField(choices=[('single', 'Single organization'), ('descendants', 'Organization + sub-locations'), ('all', 'All accessible organizations')], default='single', help_text='Which organizations this key can address', max_length=20)),
                    ('expires_at', models.DateTimeField(blank=True, help_text='The key stops working at this time', null=True)),
                    ('rate_limit_per_minute', models.PositiveIntegerField(blank=True, help_text='Requests per minute for this key; empty uses the standard API limits', null=True)),
                    ('rotated_at', models.DateTimeField(blank=True, help_text='When this key was replaced by a new one', null=True)),
                    ('rotated_from', models.ForeignKey(blank=True, help_text='The key this one replaced', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rotated_to', to='api.apikey')),
                    ('client_cert_sha256', models.CharField(blank=True, default='', help_text='SHA-256 fingerprint of the client certificate this key requires', max_length=64)),
                    ('max_concurrent_requests', models.PositiveIntegerField(blank=True, help_text='Requests with this key allowed in flight at once; empty means no limit', null=True)),
                    ('deactivated_at', models.DateTimeField(blank=True, null=True)),
                    ('deactivated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('resource_scopes', models.JSONField(blank=True, default=None, help_text='Resources this key may use; empty means unrestricted (keys made before 51.85)', null=True)),
                    ('scope_review_note', models.CharField(blank=True, default='', max_length=500)),
                    ('scope_reviewed_at', models.DateTimeField(blank=True, null=True)),
                    ('scope_reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'api_keys',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='APIKeyLease',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('acquired_at', models.DateTimeField()),
                    ('expires_at', models.DateTimeField(db_index=True)),
                    ('api_key', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='leases', to='api.apikey')),
                ],
                options={
                    'db_table': 'api_key_leases',
                    'indexes': [models.Index(fields=['api_key', 'expires_at'], name='api_key_lea_api_key_cf1ade_idx')],
                },
            ),
            migrations.CreateModel(
                name='APIKeyPolicy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('review_days', models.PositiveIntegerField(default=90, help_text='An unrestricted key needs a review this many days after the last one')),
                    ('retirement_mode', models.CharField(choices=[('off', 'Off: unrestricted keys keep working'), ('warn', 'Warn only: keys keep working, every call carries a warning'), ('retire', 'Retire on a date: warn until then, refuse from that date')], default='off', max_length=10)),
                    ('retire_on', models.DateField(blank=True, help_text='From this day unrestricted keys are refused (retire mode)', null=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'api_key_policy',
                },
            ),
            migrations.CreateModel(
                name='APIKeyUsage',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('route', models.CharField(max_length=200)),
                    ('resource', models.CharField(blank=True, default='', help_text='Resource the route declares; empty when it declares none', max_length=40)),
                    ('access', models.CharField(choices=[('read', 'Read'), ('write', 'Write')], max_length=5)),
                    ('count', models.PositiveBigIntegerField(default=0)),
                    ('first_seen_at', models.DateTimeField()),
                    ('last_seen_at', models.DateTimeField()),
                    ('last_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('last_user_agent', models.CharField(blank=True, default='', max_length=200)),
                    ('api_key', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='usage', to='api.apikey')),
                ],
                options={
                    'db_table': 'api_key_usage',
                    'ordering': ['-last_seen_at'],
                    'constraints': [models.UniqueConstraint(fields=('api_key', 'route', 'access'), name='api_key_usage_unique_route')],
                },
            ),
        ]),
    ]
