"""Vault security permissions (roadmap 151.2, vault hardening WP-03).

Adds `vault_security_view` (see vault security incidents, lockdowns and the
Vault Security dashboard) and `vault_security_admin` (act on them). Both are
new and default off on every role template, built-in or custom; superusers
hold them through is_superuser, and an administrator grants them in the role
editor. `vault_export` already exists (stored, not yet implemented) and is
not changed here.

Seed checksums cover every permission field, so (as in 0079 / 0080) the
checksum is recomputed for every built-in role whose permissions still match
what was seeded; the definitions themselves do not change (the new keys are
off in all of them), so no seed version moves.
"""
import hashlib

from django.db import migrations, models

NEW_KEYS = ('vault_security_view', 'vault_security_admin')
SKIP = {'is_system_template', 'is_archived'}


def _checksum(values, rmm_tier=''):
    # Frozen copy of accounts.role_seeds.checksum.
    body = ';'.join(f'{k}={int(bool(v))}' for k, v in sorted(values.items()))
    return hashlib.sha256(f'{body}|tier={rmm_tier or ""}'.encode()).hexdigest()


def recompute_untouched_checksums(apps, schema_editor):
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    names = [f.name for f in RoleTemplate._meta.get_fields()
             if isinstance(f, models.BooleanField) and f.name not in SKIP]
    old_names = [n for n in names if n not in NEW_KEYS]
    for rt in RoleTemplate.objects.exclude(seed_key='').exclude(seed_checksum=''):
        if _checksum({n: getattr(rt, n) for n in old_names}, rt.rmm_tier) != rt.seed_checksum:
            continue  # customized since it was seeded: left as it is
        rt.seed_checksum = _checksum({n: getattr(rt, n) for n in names}, rt.rmm_tier)
        rt.save(update_fields=['seed_checksum'])


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0080_roletemplate_threat_exposure'),
    ]

    operations = [
        migrations.AddField(
            model_name='roletemplate', name='vault_security_view',
            field=models.BooleanField(
                default=False,
                help_text='See vault security incidents, lockdowns and the Vault Security dashboard.')),
        migrations.AddField(
            model_name='roletemplate', name='vault_security_admin',
            field=models.BooleanField(
                default=False,
                help_text='Act on vault security: incidents, suspensions, lockdowns and vault security '
                          'settings.')),
        migrations.RunPython(recompute_untouched_checksums, migrations.RunPython.noop),
    ]
