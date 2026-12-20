# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 6 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('api_access', '0001_initial'), ('api_access', '0002_address_limits'), ('api_access', '0003_trusted_proxies'), ('api_access', '0004_webhook_deliveries'), ('api_access', '0005_rollback_window'), ('api_access', '0006_connect_decision_surface')]

    initial = True

    dependencies = [
        ('api', '0003_apikey_scope'),
        ('core', '0112_update_channel_two_channels'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ApiAccessRule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('network', models.CharField(help_text='IPv4 / IPv6 address or CIDR range', max_length=64)),
                    ('action', models.CharField(choices=[('allow', 'Allow'), ('deny', 'Deny')], default='allow', max_length=10)),
                    ('surface', models.CharField(choices=[('api', 'Inbound API'), ('webhook', 'Inbound webhooks'), ('both', 'API and webhooks')], default='api', max_length=10)),
                    ('scope', models.CharField(choices=[('global', 'Global'), ('customer', 'Customer'), ('api_key', 'API key'), ('integration', 'Integration'), ('endpoint_group', 'Endpoint group')], default='global', max_length=20)),
                    ('target', models.CharField(blank=True, default='', max_length=40)),
                    ('description', models.CharField(blank=True, default='', max_length=255)),
                    ('is_active', models.BooleanField(default=True)),
                    ('expires_at', models.DateTimeField(blank=True, help_text='Temporary rule: stops applying at this time', null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('match_count', models.PositiveBigIntegerField(default=0)),
                    ('last_matched_at', models.DateTimeField(blank=True, null=True)),
                    ('api_key', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='access_rules', to='api.apikey')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='api_access_rules', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'api_access_rules',
                    'ordering': ['scope', 'action', 'name'],
                    'indexes': [models.Index(fields=['is_active', 'scope'], name='api_access__is_acti_549569_idx')],
                },
            ),
            migrations.CreateModel(
                name='ApiAccessDecision',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                    ('last_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('count', models.PositiveIntegerField(default=1)),
                    ('source_ip', models.GenericIPAddressField(blank=True, db_index=True, null=True)),
                    ('surface', models.CharField(choices=[('api', 'Inbound API'), ('webhook', 'Inbound webhooks'), ('connect', 'Agit8or Connect')], max_length=10)),
                    ('endpoint_group', models.CharField(blank=True, default='', max_length=40)),
                    ('integration', models.CharField(blank=True, default='', max_length=40)),
                    ('method', models.CharField(blank=True, default='', max_length=10)),
                    ('path', models.CharField(blank=True, default='', max_length=255)),
                    ('reason', models.CharField(max_length=40)),
                    ('detail', models.CharField(blank=True, default='', max_length=255)),
                    ('rule_name', models.CharField(blank=True, default='', max_length=120)),
                    ('api_key_prefix', models.CharField(blank=True, default='', max_length=20)),
                    ('policy_version', models.PositiveIntegerField(default=0)),
                    ('api_key', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='api.apikey')),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('rule', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='decisions', to='api_access.apiaccessrule')),
                ],
                options={
                    'db_table': 'api_access_decisions',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='ApiAccessSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('api_mode', models.CharField(choices=[('unrestricted', 'Unrestricted'), ('allowlist', 'Allowlist only'), ('denylist', 'Denylist'), ('combined', 'Combined')], default='unrestricted', max_length=20)),
                    ('webhook_mode', models.CharField(choices=[('unrestricted', 'Unrestricted'), ('allowlist', 'Allowlist only'), ('denylist', 'Denylist'), ('combined', 'Combined')], default='unrestricted', max_length=20)),
                    ('policy_version', models.PositiveIntegerField(default=1)),
                    ('decision_retention_days', models.PositiveIntegerField(default=30)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('api_max_body_kb', models.PositiveIntegerField(default=0)),
                    ('api_rate_per_address', models.PositiveIntegerField(default=0)),
                    ('webhook_max_body_kb', models.PositiveIntegerField(default=0)),
                    ('webhook_rate_per_address', models.PositiveIntegerField(default=0)),
                    ('revert_armed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('revert_at', models.DateTimeField(blank=True, null=True)),
                    ('revert_snapshot', models.JSONField(blank=True, default=dict)),
                ],
                options={
                    'verbose_name': 'API access settings',
                    'db_table': 'api_access_settings',
                },
            ),
            migrations.CreateModel(
                name='TrustedProxy',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('network', models.CharField(max_length=64, unique=True)),
                    ('description', models.CharField(blank=True, max_length=200)),
                    ('is_active', models.BooleanField(default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'api_access_trusted_proxies',
                    'ordering': ['network'],
                },
            ),
            migrations.CreateModel(
                name='WebhookDelivery',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('receiver', models.CharField(max_length=80)),
                    ('digest', models.CharField(max_length=64)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('expires_at', models.DateTimeField(db_index=True)),
                ],
                options={
                    'db_table': 'api_access_webhook_deliveries',
                    'constraints': [models.UniqueConstraint(fields=('receiver', 'digest'), name='uniq_webhook_delivery')],
                },
            ),
        ]),
    ]
