"""Phase 119 (119.2): the default "Owners" access group gets the threat
intelligence permissions its built-in Owner role now holds (accounts 0081).

Same rule as 0011: a key is added only when the role the group carries right
now grants it, so nothing is widened. A group whose role an administrator
changed keeps exactly what it had. Frozen key list: later permissions never
reach groups through this migration."""
from django.db import migrations

KEYS = (
    'threat_confirm_applicability', 'threat_manage_campaigns', 'threat_manage_catalog',
    'threat_manage_intel_sources', 'threat_manage_watchlists', 'threat_mark_not_affected', 'threat_run_sync',
    'threat_view_intel',
)


def forwards(apps, schema_editor):
    TechnicianGroup = apps.get_model('tech_access', 'TechnicianGroup')
    for group in TechnicianGroup.objects.filter(seed_key='owners').select_related('role_template'):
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
    for group in TechnicianGroup.objects.filter(seed_key='owners'):
        kept = [k for k in (group.feature_permissions or []) if k not in KEYS]
        if kept != list(group.feature_permissions or []):
            group.feature_permissions = kept
            group.save(update_fields=['feature_permissions'])


class Migration(migrations.Migration):

    dependencies = [
        ('tech_access', '0013_owners_group_threat_exposure'),
        ('accounts', '0081_roletemplate_threat_intel'),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
