"""151.13 (WP-09): suspicious access detection rules, settings and known devices.

Every rule is seeded in monitor mode: an existing install records and notifies
but suspends nobody until an administrator switches a rule to enforce."""
import datetime

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import vault.models_detection

# Frozen copy of vault.detection.RULES defaults at the time of this migration.
SEED = [
    # key, threshold, window_seconds, suspend_seconds, severity
    ('reveal_burst_alert', 10, 300, 0, 'medium'),
    ('reveal_burst_suspend', 25, 900, 900, 'high'),
    ('customer_spread', 5, 300, 0, 'high'),
    ('unlock_failures', 5, 600, 600, 'medium'),
    ('extension_totp_volume', 30, 300, 0, 'medium'),
    ('denied_attempts', 20, 600, 0, 'medium'),
    ('critical_after_hours', 1, 60, 0, 'high'),
    ('new_device', 1, 60, 0, 'low'),
    ('emergency_access', 1, 60, 0, 'critical'),
]


def seed(apps, schema_editor):
    Rule = apps.get_model('vault', 'VaultDetectionRule')
    alias = schema_editor.connection.alias
    existing = set(Rule.objects.using(alias).values_list('key', flat=True))
    Rule.objects.using(alias).bulk_create([
        Rule(key=k, enabled=True, mode='monitor', threshold=t, window_seconds=w, suspend_seconds=s, severity=sev)
        for k, t, w, s, sev in SEED if k not in existing])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0151_upgrade_auto_rehearse'),
        ('vault', '0026_merge_vault_wave2'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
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
            options={'db_table': 'vault_detection_rule', 'ordering': ['key']},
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
            options={'db_table': 'vault_detection_settings', 'verbose_name': 'Vault detection settings',
                     'verbose_name_plural': 'Vault detection settings'},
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
            options={'db_table': 'vault_known_device', 'constraints': [
                models.UniqueConstraint(fields=('user_id', 'device_id'), name='vault_known_device_uniq')]},
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
