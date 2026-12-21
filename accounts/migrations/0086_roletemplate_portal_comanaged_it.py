"""Co-managed IT access (roadmap 77.10).

Adds `portal_comanaged_it`: a customer user holding it works the customer's
tickets, assets and documentation in the portal while the MSP has co-managed
access switched on for that customer (portal.CoManagedAccess). New and off on
every existing role template, built-in or custom; nobody gains access.

Built-in roles still as seeded keep that state (checksum recomputed with the
new field, as in 0082), then the seed definitions are re-applied, which
creates the "Co-managed IT" customer add-on role.

On a fresh install an earlier reseed (0062 / 0064 run the live definitions)
already created the "Co-managed IT" role before this field existed, so it
holds the role's other permissions but not this one. While that row is still
as seeded, the permission is switched on here (as 0064 does for its keys).
"""
import hashlib

from django.db import migrations, models

NEW_KEYS = ('portal_comanaged_it',)
SKIP = {'is_system_template', 'is_archived'}


def _checksum(values, rmm_tier=''):
    # Frozen copy of accounts.role_seeds.checksum.
    body = ';'.join(f'{k}={int(bool(v))}' for k, v in sorted(values.items()))
    return hashlib.sha256(f'{body}|tier={rmm_tier or ""}'.encode()).hexdigest()


ROLE_KEY = 'customer_comanaged_it'


def recompute_untouched_checksums(apps, schema_editor):
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    names = [f.name for f in RoleTemplate._meta.get_fields()
             if isinstance(f, models.BooleanField) and f.name not in SKIP]
    old_names = [n for n in names if n not in NEW_KEYS]
    for rt in RoleTemplate.objects.exclude(seed_key='').exclude(seed_checksum=''):
        if _checksum({n: getattr(rt, n) for n in old_names}, rt.rmm_tier) != rt.seed_checksum:
            continue  # customized since it was seeded: left as it is
        if rt.seed_key == ROLE_KEY and rt.organization_id is None:
            rt.portal_comanaged_it = True
            rt.save(update_fields=['portal_comanaged_it'])
        rt.seed_checksum = _checksum({n: getattr(rt, n) for n in names}, rt.rmm_tier)
        rt.save(update_fields=['seed_checksum'])


def reseed(apps, schema_editor):
    from accounts.role_seeds import seed_builtin_roles
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    RoleReviewItem = apps.get_model('accounts', 'RoleReviewItem')
    seed_builtin_roles(RoleTemplate, RoleReviewItem=RoleReviewItem, source='migration')


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0085_fido_metadata'),
    ]

    operations = [
        migrations.AddField(
            model_name='roletemplate', name='portal_comanaged_it',
            field=models.BooleanField(
                default=False,
                help_text="Portal: co-managed IT (work the customer's tickets, assets and documentation while "
                          'co-managed access is on for the customer).')),
        migrations.RunPython(recompute_untouched_checksums, migrations.RunPython.noop),
        migrations.RunPython(reseed, migrations.RunPython.noop),
    ]
