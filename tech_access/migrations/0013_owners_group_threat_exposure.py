"""Phase 118: the default "Owners" access group gets the Threat & Exposure
permissions its built-in Owner role now holds (accounts 0080).

Same rule as 0011: a key is added only when the role the group carries right
now grants it, so nothing is widened. A group whose role an administrator
changed keeps exactly what it had. Frozen key list: later permissions never
reach groups through this migration."""
from django.db import migrations

KEYS = (
    'threat_accept_risk', 'threat_ai_generate', 'threat_approve_ai_adjustments', 'threat_approve_exceptions',
    'threat_confirm_ai', 'threat_create_assessments', 'threat_edit_assessments', 'threat_export',
    'threat_generate_reports', 'threat_manage_evidence', 'threat_manage_findings', 'threat_manage_integrations',
    'threat_manage_notifications', 'threat_manage_scoring', 'threat_manage_templates', 'threat_publish_reports',
    'threat_resolve_findings', 'threat_verify_controls', 'threat_view_costs', 'threat_view_details',
    'threat_view_global_dashboard', 'threat_view_history', 'threat_view_recommendations', 'threat_view_scores',
    'threat_view_sensitive',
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
        ('tech_access', '0012_protected_change_audit_prune'),
        ('accounts', '0080_roletemplate_threat_exposure'),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
