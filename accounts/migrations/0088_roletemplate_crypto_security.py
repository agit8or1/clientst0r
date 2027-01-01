"""Cryptographic Security permissions (Phase 158): 31 new role permissions.

Only built-in roles whose permissions still equal what was seeded receive
their new definition; customized and custom roles get nothing. No built-in
role holds crypto_delete_data. Checksums are recomputed as in 0081."""
import hashlib

from django.db import migrations, models

from core.migration_ops import AddFields

_TECH = (
    'crypto_view', 'crypto_view_executive', 'crypto_view_findings',
    'crypto_view_inventory', 'crypto_create_tickets',
)
_SENIOR = _TECH + (
    'crypto_view_sensitive', 'crypto_import', 'crypto_run_assessments',
    'crypto_manage_exceptions', 'crypto_generate_reports',
)
_MANAGER = _SENIOR + (
    'crypto_view_portfolio', 'crypto_schedule_assessments', 'crypto_export',
    'crypto_approve_exceptions', 'crypto_create_projects', 'crypto_create_quotes',
    'crypto_approve_remediation', 'crypto_view_costs', 'crypto_manage_costs',
    'crypto_schedule_reports', 'crypto_publish_reports',
)
_ADMIN = _MANAGER + (
    'crypto_manage_authorization', 'crypto_manage_integrations', 'crypto_manage_policies',
    'crypto_manage_standards', 'crypto_approve_standards', 'crypto_view_audit',
    'crypto_manage_retention', 'crypto_manage_ai', 'crypto_disable_module',
)
_READER = (
    'crypto_view', 'crypto_view_executive', 'crypto_view_findings',
    'crypto_view_inventory', 'crypto_view_portfolio', 'crypto_view_audit',
)
NEW_KEYS = _ADMIN + ('crypto_delete_data',)
GRANTS = {
    'org_owner': _ADMIN, 'org_admin': _ADMIN, 'security_admin': _ADMIN, 'service_manager': _MANAGER,
    'tech_l1': _TECH, 'tech_l2': _SENIOR, 'tech_l3': _SENIOR,
    'security_analyst': (*_SENIOR, 'crypto_view_portfolio'), 'auditor': _READER,
    'billing_finance': ('crypto_view', 'crypto_view_executive', 'crypto_view_costs', 'crypto_manage_costs'),
    'customer_admin': ('crypto_view_executive',),
}
# seed_key -> (previous version, new version)
SEED_VERSIONS = {
    'org_owner': (14, 15), 'org_admin': (10, 11), 'service_manager': (6, 7), 'tech_l1': (6, 7),
    'tech_l2': (6, 7), 'tech_l3': (6, 7), 'security_analyst': (4, 5), 'security_admin': (4, 5),
    'billing_finance': (6, 7), 'auditor': (6, 7), 'customer_admin': (3, 4),
}
SKIP = {'is_system_template', 'is_archived'}


def _checksum(values, rmm_tier=''):
    # Frozen copy of accounts.role_seeds.checksum.
    body = ';'.join(f'{k}={int(bool(v))}' for k, v in sorted(values.items()))
    return hashlib.sha256(f'{body}|tier={rmm_tier or ""}'.encode()).hexdigest()


def grant_to_untouched_builtins(apps, schema_editor):
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    names = [f.name for f in RoleTemplate._meta.get_fields()
             if isinstance(f, models.BooleanField) and f.name not in SKIP]
    old_names = [n for n in names if n not in NEW_KEYS]
    for role in RoleTemplate.objects.exclude(seed_key='').exclude(seed_checksum=''):
        if _checksum({n: getattr(role, n) for n in old_names}, role.rmm_tier) != role.seed_checksum:
            continue
        for key in GRANTS.get(role.seed_key, ()):
            setattr(role, key, True)
        role.seed_checksum = _checksum({n: getattr(role, n) for n in names}, role.rmm_tier)
        before, after = SEED_VERSIONS.get(role.seed_key, (None, None))
        if role.seed_version == before:
            role.seed_version = after
        role.save()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0087_roletemplate_approve_backup_restore'),
    ]

    operations = [
        AddFields('roletemplate', [(name, models.BooleanField(default=False)) for name in NEW_KEYS]),
        migrations.RunPython(grant_to_untouched_builtins, migrations.RunPython.noop),
    ]
