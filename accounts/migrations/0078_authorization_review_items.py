"""Inherited and implicit access removed (117.1 / 117.3): list the affected
accounts for review.

From this release permissions come only from explicitly assigned global
roles, customer memberships and access groups, each with its own customers
and record scope (accounts.permission_utils, accounts.scope). This migration
changes no access and grants nothing (that would keep the removed rules
alive); it records every active account an old rule applied to as an open
RoleReviewItem, so administrators see them under Access Management ->
Authorization review and in `manage.py roles_migration_report`.

Before upgrading, `manage.py authz_impact` shows what each account will
lose; after it, the Authorization review screen or `authz_impact --restore`
gives access back explicitly and audited. Reverse: removes the open review
items this migration recorded.
"""
from django.db import migrations

SOURCE = 'migration_0078'


def forwards(apps, schema_editor):
    from accounts.authz_review import find_review_items, record_review_items
    try:
        TechnicianGroup = apps.get_model('tech_access', 'TechnicianGroup')
    except LookupError:  # pragma: no cover - app not installed
        TechnicianGroup = None
    items = find_review_items(apps.get_model('auth', 'User'), apps.get_model('accounts', 'UserProfile'),
                              apps.get_model('accounts', 'Membership'), TechnicianGroup)
    record_review_items(apps.get_model('accounts', 'RoleReviewItem'), items, SOURCE)


def backwards(apps, schema_editor):
    apps.get_model('accounts', 'RoleReviewItem').objects.filter(source=SOURCE, status='open').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0077_authorization_review'),
        ('tech_access', '0012_protected_change_audit_prune'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
