"""Threat & Exposure Assessment permissions (Phase 118, 118.2).

Adds one role permission per section 27 permission of the specification, plus
the owner's AI permissions (draft with AI, confirm AI suggestions, approve AI
score adjustments). The module is new, so no existing access is preserved
here: superusers hold everything, and only built-in roles whose permissions
still equal what was seeded (not customized) receive their new definition:

  Owner, Organization Administrator   every threat_* permission
  Manager (service manager)           view, work, verify, resolve, exceptions,
                                      acceptance, costs, reports, export,
                                      global dashboard, AI drafting
  L1 Tech                             view and work assessments
  L2 / L3 Tech, Security Analyst      L1 plus sensitive detail, verification,
                                      resolution, reports, confirming AI values
                                      (analyst: also the global dashboard)
  Security Administrator              Manager plus scoring, templates,
                                      integrations, notifications, AI adjustments
  Auditor                             read scores, details, history, dashboard
  Customer Administrator              scores and history (effective only while
                                      customer-facing risk visibility is on)

Customized and custom roles get nothing; an administrator grants it in the
role editor. Simple roles derive the flags (accounts.models.derive_legacy_flags).

Seed checksums cover every permission field, so (as in 0079) the checksum is
recomputed for every role whose permissions still match what was seeded, and
an untouched built-in role on the previous definition moves to the new one.
"""
import hashlib

from django.db import migrations, models

NEW_KEYS = (
    'threat_view_scores', 'threat_view_details', 'threat_view_sensitive', 'threat_create_assessments',
    'threat_edit_assessments', 'threat_verify_controls', 'threat_manage_evidence',
    'threat_manage_findings', 'threat_resolve_findings', 'threat_approve_exceptions',
    'threat_accept_risk', 'threat_manage_scoring', 'threat_manage_templates',
    'threat_manage_integrations', 'threat_view_recommendations', 'threat_view_costs',
    'threat_generate_reports', 'threat_publish_reports', 'threat_view_history',
    'threat_manage_notifications', 'threat_export', 'threat_view_global_dashboard', 'threat_ai_generate',
    'threat_confirm_ai', 'threat_approve_ai_adjustments',
)
SKIP = {'is_system_template', 'is_archived'}
_SERVICE_MANAGER = (
    'threat_accept_risk', 'threat_ai_generate', 'threat_approve_exceptions', 'threat_confirm_ai',
    'threat_create_assessments', 'threat_edit_assessments', 'threat_export', 'threat_generate_reports',
    'threat_manage_evidence', 'threat_manage_findings', 'threat_publish_reports',
    'threat_resolve_findings', 'threat_verify_controls', 'threat_view_costs', 'threat_view_details',
    'threat_view_global_dashboard', 'threat_view_history', 'threat_view_recommendations',
    'threat_view_scores', 'threat_view_sensitive',
)
_TECH_L1 = (
    'threat_create_assessments', 'threat_edit_assessments', 'threat_manage_evidence',
    'threat_manage_findings', 'threat_view_details', 'threat_view_history', 'threat_view_recommendations',
    'threat_view_scores',
)
_TECH_L2 = (
    'threat_confirm_ai', 'threat_create_assessments', 'threat_edit_assessments',
    'threat_generate_reports', 'threat_manage_evidence', 'threat_manage_findings',
    'threat_resolve_findings', 'threat_verify_controls', 'threat_view_details', 'threat_view_history',
    'threat_view_recommendations', 'threat_view_scores', 'threat_view_sensitive',
)
_TECH_L3 = (
    'threat_confirm_ai', 'threat_create_assessments', 'threat_edit_assessments',
    'threat_generate_reports', 'threat_manage_evidence', 'threat_manage_findings',
    'threat_resolve_findings', 'threat_verify_controls', 'threat_view_details', 'threat_view_history',
    'threat_view_recommendations', 'threat_view_scores', 'threat_view_sensitive',
)
_SECURITY_ANALYST = (
    'threat_confirm_ai', 'threat_create_assessments', 'threat_edit_assessments',
    'threat_generate_reports', 'threat_manage_evidence', 'threat_manage_findings',
    'threat_resolve_findings', 'threat_verify_controls', 'threat_view_details',
    'threat_view_global_dashboard', 'threat_view_history', 'threat_view_recommendations',
    'threat_view_scores', 'threat_view_sensitive',
)
_SECURITY_ADMIN = (
    'threat_accept_risk', 'threat_ai_generate', 'threat_approve_ai_adjustments',
    'threat_approve_exceptions', 'threat_confirm_ai', 'threat_create_assessments',
    'threat_edit_assessments', 'threat_export', 'threat_generate_reports', 'threat_manage_evidence',
    'threat_manage_findings', 'threat_manage_integrations', 'threat_manage_notifications',
    'threat_manage_scoring', 'threat_manage_templates', 'threat_publish_reports',
    'threat_resolve_findings', 'threat_verify_controls', 'threat_view_costs', 'threat_view_details',
    'threat_view_global_dashboard', 'threat_view_history', 'threat_view_recommendations',
    'threat_view_scores', 'threat_view_sensitive',
)
_AUDITOR = (
    'threat_view_details', 'threat_view_global_dashboard', 'threat_view_history', 'threat_view_scores',
)
_CUSTOMER_ADMIN = (
    'threat_view_history', 'threat_view_scores',
)

GRANTS = {
    'org_owner': NEW_KEYS,
    'org_admin': NEW_KEYS,
    'service_manager': _SERVICE_MANAGER,
    'tech_l1': _TECH_L1,
    'tech_l2': _TECH_L2,
    'tech_l3': _TECH_L3,
    'security_analyst': _SECURITY_ANALYST,
    'security_admin': _SECURITY_ADMIN,
    'auditor': _AUDITOR,
    'customer_admin': _CUSTOMER_ADMIN,
}
# seed_key -> (previous version, new version)
SEED_VERSIONS = {
    'org_owner': (11, 12), 'org_admin': (7, 8), 'service_manager': (4, 5),
    'tech_l1': (4, 5), 'tech_l2': (4, 5), 'tech_l3': (4, 5),
    'security_analyst': (2, 3), 'security_admin': (2, 3), 'auditor': (4, 5), 'customer_admin': (2, 3),
}


def _checksum(values, rmm_tier=''):
    # Frozen copy of accounts.role_seeds.checksum.
    body = ';'.join(f'{k}={int(bool(v))}' for k, v in sorted(values.items()))
    return hashlib.sha256(f'{body}|tier={rmm_tier or ""}'.encode()).hexdigest()


def grant_to_untouched_builtins(apps, schema_editor):
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    names = [f.name for f in RoleTemplate._meta.get_fields()
             if isinstance(f, models.BooleanField) and f.name not in SKIP]
    old_names = [n for n in names if n not in NEW_KEYS]
    for rt in RoleTemplate.objects.all():
        matched = (bool(rt.seed_key and rt.seed_checksum)
                   and _checksum({n: getattr(rt, n) for n in old_names}, rt.rmm_tier) == rt.seed_checksum)
        if not matched:
            continue
        fields = ['seed_checksum']
        for key in GRANTS.get(rt.seed_key, ()):
            setattr(rt, key, True)
            fields.append(key)
        rt.seed_checksum = _checksum({n: getattr(rt, n) for n in names}, rt.rmm_tier)
        prev_new = SEED_VERSIONS.get(rt.seed_key)
        if prev_new and rt.seed_version == prev_new[0]:
            rt.seed_version = prev_new[1]
            fields.append('seed_version')
        rt.save(update_fields=fields)


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0079_roletemplate_compliance_evidence'),
    ]

    operations = [
        migrations.AddField(model_name='roletemplate', name='threat_view_scores',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_view_details',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_view_sensitive',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_create_assessments',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_edit_assessments',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_verify_controls',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_evidence',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_findings',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_resolve_findings',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_approve_exceptions',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_accept_risk',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_scoring',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_templates',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_integrations',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_view_recommendations',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_view_costs',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_generate_reports',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_publish_reports',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_view_history',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_notifications',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_export',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_view_global_dashboard',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_ai_generate',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_confirm_ai',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_approve_ai_adjustments',
                            field=models.BooleanField(default=False)),
        migrations.RunPython(grant_to_untouched_builtins, migrations.RunPython.noop),
    ]
