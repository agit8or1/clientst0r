"""Phase 158: the default "Owners" access group gets the Cryptographic Security
permissions its Owner role now holds (accounts 0088). Same rule as 0014: a key
is added only when the role the group carries grants it."""
from django.db import migrations

KEYS = (
    'crypto_view', 'crypto_view_executive', 'crypto_view_findings',
    'crypto_view_inventory', 'crypto_view_sensitive', 'crypto_view_portfolio',
    'crypto_manage_authorization', 'crypto_manage_integrations', 'crypto_manage_policies',
    'crypto_manage_standards', 'crypto_approve_standards', 'crypto_run_assessments',
    'crypto_schedule_assessments', 'crypto_import', 'crypto_export',
    'crypto_manage_exceptions', 'crypto_approve_exceptions', 'crypto_create_tickets',
    'crypto_create_projects', 'crypto_create_quotes', 'crypto_approve_remediation',
    'crypto_view_costs', 'crypto_manage_costs', 'crypto_generate_reports',
    'crypto_schedule_reports', 'crypto_publish_reports', 'crypto_view_audit',
    'crypto_manage_retention', 'crypto_manage_ai', 'crypto_disable_module',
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
        ('tech_access', '0016_groups_approve_backup_restore'),
        ('accounts', '0088_roletemplate_crypto_security'),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
