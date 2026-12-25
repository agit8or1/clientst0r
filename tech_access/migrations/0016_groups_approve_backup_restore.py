"""Roadmap 74.11: the default "Owners" and "Administrators" access groups get
`approve_backup_restore`, which their built-in roles now hold (accounts 0087).

Same rule as 0011 / 0014: a key is added only when the role the group
carries right now grants it, so nothing is widened. A group whose role an
administrator changed keeps exactly what it had. Frozen key list."""
from django.db import migrations

KEYS = ('approve_backup_restore',)
GROUPS = ('owners', 'administrators')


def forwards(apps, schema_editor):
    TechnicianGroup = apps.get_model('tech_access', 'TechnicianGroup')
    for group in TechnicianGroup.objects.filter(seed_key__in=GROUPS).select_related('role_template'):
        role = group.role_template
        if role is None:
            continue
        add = [k for k in KEYS if getattr(role, k, False)]
        current = list(group.feature_permissions or [])
        merged = sorted(set(current) | set(add))
        if merged != sorted(current):
            group.feature_permissions = merged
            group.save(update_fields=['feature_permissions'])


def backwards(apps, schema_editor):
    TechnicianGroup = apps.get_model('tech_access', 'TechnicianGroup')
    for group in TechnicianGroup.objects.filter(seed_key__in=GROUPS):
        kept = [k for k in (group.feature_permissions or []) if k not in KEYS]
        if kept != list(group.feature_permissions or []):
            group.feature_permissions = kept
            group.save(update_fields=['feature_permissions'])


class Migration(migrations.Migration):

    dependencies = [
        ('tech_access', '0015_cascade_checked'),
        ('accounts', '0087_roletemplate_approve_backup_restore'),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
