"""Compliance evidence packs: the `compliance_evidence` role permission (117.43).

Before this, compliance evidence packs (and the compliance framework pages that
share their gate) opened for any MSP staff member whose client scope reached
the customer, and for a customer user holding an Owner or Admin membership
there, whatever their role said. They now need `compliance_evidence` at the
customer as well.

So nobody loses access on upgrade, the permission is granted to every role
template that reached evidence packs:

  * every role meant for MSP staff or for anyone (audience internal / any);
  * customer roles that are the primary or an additional role of an active
    Owner or Admin membership, or of an MSP staff member's membership, or an
    MSP staff member's global role, and the built-in Customer Administrator.

Simple roles without a template derive it (accounts.models.derive_legacy_flags);
superusers keep access. Built-in roles keep their "not customized" state: the
seed checksum covers every permission field and their definitions now carry
the flag, so it is recomputed for each built-in role whose checksum still
matched what was seeded (a built-in customer role other than Customer
Administrator that is granted the flag here is left customized).
"""
import hashlib

from django.db import migrations, models

NEW_KEY = 'compliance_evidence'
SKIP = {'is_system_template', 'is_archived'}
# Built-in definitions that now carry the flag: seed_key -> (previous version, new version).
SEED_VERSIONS = {
    'org_owner': (10, 11), 'org_admin': (6, 7), 'service_manager': (3, 4),
    'tech_l1': (3, 4), 'tech_l2': (3, 4), 'tech_l3': (3, 4),
    'security_analyst': (1, 2), 'security_admin': (1, 2),
    'sales_rep': (1, 2), 'sales_manager': (2, 3), 'billing_finance': (5, 6), 'auditor': (3, 4),
    'customer_admin': (1, 2),
}


def _checksum(values, rmm_tier=''):
    # Frozen copy of accounts.role_seeds.checksum.
    body = ';'.join(f'{k}={int(bool(v))}' for k, v in sorted(values.items()))
    return hashlib.sha256(f'{body}|tier={rmm_tier or ""}'.encode()).hexdigest()


def grant_to_roles_that_reached_packs(apps, schema_editor):
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    Membership = apps.get_model('accounts', 'Membership')
    UserProfile = apps.get_model('accounts', 'UserProfile')
    names = [f.name for f in RoleTemplate._meta.get_fields()
             if isinstance(f, models.BooleanField) and f.name not in SKIP]
    old_names = [n for n in names if n != NEW_KEY]

    staff_ids = set(UserProfile.objects.filter(user_type='staff').values_list('user_id', flat=True))
    reaching = Membership.objects.filter(is_active=True).filter(
        models.Q(role__in=['owner', 'admin']) | models.Q(user_id__in=staff_ids))
    customer_ids = set(reaching.exclude(role_template__isnull=True).values_list('role_template_id', flat=True))
    Through = Membership.additional_roles.through
    customer_ids |= set(Through.objects.filter(membership__in=reaching).values_list('roletemplate_id', flat=True))
    customer_ids |= set(UserProfile.objects.filter(user_type='staff', global_role_template__isnull=False)
                        .values_list('global_role_template_id', flat=True))

    for rt in RoleTemplate.objects.all():
        matched = (bool(rt.seed_key and rt.seed_checksum)
                   and _checksum({n: getattr(rt, n) for n in old_names}, rt.rmm_tier) == rt.seed_checksum)
        grant = (rt.audience != 'customer' or rt.pk in customer_ids or rt.seed_key == 'customer_admin')
        fields = []
        if grant and not rt.compliance_evidence:
            rt.compliance_evidence = True
            fields.append(NEW_KEY)
        # A built-in customer role whose definition does not carry the flag
        # but that is granted it here (it is an Owner / Admin membership's
        # role) is now customized: its checksum is left as it was, so a later
        # definition upgrade does not take the flag away again.
        follows_definition = rt.audience != 'customer' or rt.seed_key == 'customer_admin'
        if matched and (follows_definition or NEW_KEY not in fields):
            rt.seed_checksum = _checksum({n: getattr(rt, n) for n in names}, rt.rmm_tier)
            fields.append('seed_checksum')
            # An untouched built-in role on the previous definition is now on
            # the new one (it equals it); an older one is left for the seeder.
            prev_new = SEED_VERSIONS.get(rt.seed_key)
            if prev_new and rt.seed_version == prev_new[0] and rt.compliance_evidence:
                rt.seed_version = prev_new[1]
                fields.append('seed_version')
        if fields:
            rt.save(update_fields=fields)


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0078_authorization_review_items'),
    ]

    operations = [
        migrations.AddField(
            model_name='roletemplate',
            name='compliance_evidence',
            field=models.BooleanField(default=False, help_text="Compliance: generate and download evidence packs and manage the customer's compliance frameworks, attestations and reports (customer users: owners and administrators only)."),
        ),
        migrations.RunPython(grant_to_roles_that_reached_packs, migrations.RunPython.noop),
    ]
