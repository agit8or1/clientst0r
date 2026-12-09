"""Customer portal permissions become explicit grants (accounts.portal_access).

From this release a membership on a simple role (no role template) no longer
implies every portal permission: Owner / Admin keep all five, Editor keeps
filing and replying, Read-Only holds none (accounts.models.
LEGACY_ROLE_PORTAL_FLAGS). Role templates are unchanged.

This migration keeps legitimate access of existing customer memberships:

1. creates the customer add-on roles Ticket Contributor, Organization Ticket
   Viewer, Agreement Evidence Viewer and Named Approver (reseed of the
   built-in definitions);
2. adds them (and Request Approver) to active, template-less memberships of
   active customer users, recording each one as a PortalAccessGrant:
     - simple Read-Only members keep filing and replying (Ticket Contributor);
     - portal administrators (is_org_admin) keep organization-wide tickets,
       approvals and agreement evidence;
     - named approvers of a request type at the customer keep approving the
       types that name them (Named Approver).
   Everyone else gets the new defaults (own tickets only; no approvals or
   coworkers' agreement evidence).

Reverse: removes exactly the recorded add-ons (never one given by hand). See
the impact report first: `manage.py portal_access_impact` (docs/
ROLES_AND_ACCESS.md, "Customer portal permissions").
"""
from django.db import migrations


def forwards(apps, schema_editor):
    from accounts.portal_access import apply_plan, plan_grants
    from accounts.role_seeds import seed_builtin_roles
    RoleTemplate = apps.get_model('accounts', 'RoleTemplate')
    RoleReviewItem = apps.get_model('accounts', 'RoleReviewItem')
    seed_builtin_roles(RoleTemplate, RoleReviewItem=RoleReviewItem, source='migration')
    plan = plan_grants(apps.get_model('accounts', 'Membership'), apps.get_model('auth', 'User'),
                       apps.get_model('accounts', 'UserProfile'), apps.get_model('psa', 'ServiceRequestApprover'))
    apply_plan(plan, RoleTemplate, apps.get_model('accounts', 'PortalAccessGrant'), source='migration')


def backwards(apps, schema_editor):
    from accounts.portal_access import revert_grants
    revert_grants(apps.get_model('accounts', 'PortalAccessGrant'), source='migration')


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0002_portalstatusphrase'),
        ('accounts', '0076_portal_access_grants'),
        ('psa', '0076_service_request_approvers'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
