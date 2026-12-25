"""Backup restore approval (roadmap 74.11).

Adds `approve_backup_restore`: approving or denying a backup restore request
for a customer (a second person, with password confirmation). New and off on
every existing role template, built-in or custom. Built-in roles still as
seeded keep that state (checksum recomputed with the new field, as in 0086),
then the seed definitions are re-applied: untouched built-in Owner and
Organization Administrator roles gain it (they already manage backup
integrations); customized roles are unchanged.
"""
import hashlib

from django.db import migrations, models

NEW_KEYS = ('approve_backup_restore',)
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


GRANT_TO = ('org_owner', 'org_admin')


def grant_untouched_builtins(apps, schema_editor):
    """Owner and Organization Administrator, while still as seeded, get the
    permission. Done explicitly because an earlier migration that runs the
    current seed definitions may already have stamped those rows with the
    current seed version, which makes the reseed below skip them."""
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    names = [f.name for f in RoleTemplate._meta.get_fields()
             if isinstance(f, models.BooleanField) and f.name not in SKIP]
    for rt in RoleTemplate.objects.filter(seed_key__in=GRANT_TO, organization__isnull=True).exclude(seed_checksum=''):
        values = {n: getattr(rt, n) for n in names}
        if _checksum(values, rt.rmm_tier) != rt.seed_checksum:
            continue  # customized: an administrator decides
        rt.approve_backup_restore = True
        values['approve_backup_restore'] = True
        rt.seed_checksum = _checksum(values, rt.rmm_tier)
        rt.save(update_fields=['approve_backup_restore', 'seed_checksum'])


def reseed(apps, schema_editor):
    from accounts.role_seeds import seed_builtin_roles
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    RoleReviewItem = apps.get_model('accounts', 'RoleReviewItem')
    seed_builtin_roles(RoleTemplate, RoleReviewItem=RoleReviewItem, source='migration')


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0086_roletemplate_portal_comanaged_it'),
    ]

    operations = [
        migrations.AddField(
            model_name='roletemplate', name='approve_backup_restore',
            field=models.BooleanField(
                default=False,
                help_text='Approve or deny restore requests for the customer (a second person; confirms the '
                          'password).')),
        migrations.RunPython(recompute_untouched_checksums, migrations.RunPython.noop),
        migrations.RunPython(grant_untouched_builtins, migrations.RunPython.noop),
        migrations.RunPython(reseed, migrations.RunPython.noop),
    ]
