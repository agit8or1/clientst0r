"""151.13: seed the rapid-copy, privilege, policy and key change monitors in
monitor mode (the rules notify only). Reverse removes only these rows."""
from django.db import migrations

# Frozen copy of the vault.detection.RULES defaults of these rules.
SEED = [
    # key, threshold, window_seconds, suspend_seconds, severity
    ('rapid_copy', 10, 120, 0, 'medium'),
    ('privilege_change', 1, 300, 0, 'high'),
    ('policy_change', 1, 300, 0, 'medium'),
    ('key_change', 1, 300, 0, 'high'),
]


def seed(apps, schema_editor):
    Rule = apps.get_model('vault', 'VaultDetectionRule')
    alias = schema_editor.connection.alias
    existing = set(Rule.objects.using(alias).values_list('key', flat=True))
    Rule.objects.using(alias).bulk_create([
        Rule(key=k, enabled=True, mode='monitor', threshold=t, window_seconds=w, suspend_seconds=s, severity=sev)
        for k, t, w, s, sev in SEED if k not in existing])


def unseed(apps, schema_editor):
    Rule = apps.get_model('vault', 'VaultDetectionRule')
    Rule.objects.using(schema_editor.connection.alias).filter(key__in=[row[0] for row in SEED]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('vault', '0036_cascade_checked'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
