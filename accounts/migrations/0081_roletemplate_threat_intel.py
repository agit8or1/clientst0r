"""Threat intelligence permissions (Phase 119, 119.2).

Eight new role permissions (PROGRAM section 6); the other spec section 23
permissions reuse the Phase 118 keys. Superusers hold everything; only
built-in roles whose permissions still equal what was seeded (not
customized) receive their new definition:

  Owner, Organization Administrator,
  Security Administrator           all eight
  Manager (service manager)        view intelligence, watchlists, confirm
                                   applicability, mark not affected,
                                   campaigns, run synchronization
  L1 Tech                          view intelligence, watchlists
  L2 / L3 Tech                     L1 plus confirm applicability and mark not
                                   affected (they recorded every intel status
                                   with threat_manage_findings before, 118.25)
  Security Analyst                 L2 plus run synchronization
  Auditor                          view intelligence

Customized and custom roles get nothing (an administrator grants it in the
role editor). No key is customer-assignable. Seed checksums are recomputed as
in 0080, and an untouched built-in role on the previous definition moves to
the new one.
"""
import hashlib

from django.db import migrations, models

NEW_KEYS = (
    'threat_view_intel', 'threat_manage_intel_sources', 'threat_manage_catalog', 'threat_manage_watchlists',
    'threat_confirm_applicability', 'threat_mark_not_affected', 'threat_manage_campaigns', 'threat_run_sync',
)
SKIP = {'is_system_template', 'is_archived'}
_TECH = ('threat_view_intel', 'threat_manage_watchlists')
_SENIOR = _TECH + ('threat_confirm_applicability', 'threat_mark_not_affected')
_MANAGER = _SENIOR + ('threat_manage_campaigns', 'threat_run_sync')

GRANTS = {
    'org_owner': NEW_KEYS,
    'org_admin': NEW_KEYS,
    'security_admin': NEW_KEYS,
    'service_manager': _MANAGER,
    'tech_l1': _TECH,
    'tech_l2': _SENIOR,
    'tech_l3': _SENIOR,
    'security_analyst': _SENIOR + ('threat_run_sync',),
    'auditor': ('threat_view_intel',),
}
# seed_key -> (previous version, new version)
SEED_VERSIONS = {
    'org_owner': (12, 13), 'org_admin': (8, 9), 'service_manager': (5, 6),
    'tech_l1': (5, 6), 'tech_l2': (5, 6), 'tech_l3': (5, 6),
    'security_analyst': (3, 4), 'security_admin': (3, 4), 'auditor': (5, 6),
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
        ('accounts', '0080_roletemplate_threat_exposure'),
    ]

    operations = [
        migrations.AddField(model_name='roletemplate', name='threat_view_intel',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_intel_sources',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_catalog',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_watchlists',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_confirm_applicability',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_mark_not_affected',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_manage_campaigns',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='roletemplate', name='threat_run_sync',
                            field=models.BooleanField(default=False)),
        migrations.RunPython(grant_to_untouched_builtins, migrations.RunPython.noop),
    ]
