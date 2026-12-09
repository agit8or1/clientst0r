"""Customer portal permissions: impact report and explicit grants
(accounts.portal_access, docs/ROLES_AND_ACCESS.md "Customer portal
permissions").

Read-only by default: lists, per customer, the portal memberships whose
access changes now that organization-wide tickets, filing / replying,
approvals and agreement evidence need an explicit role.

  manage.py portal_access_impact                    # text report
  manage.py portal_access_impact --json             # the same as JSON
  manage.py portal_access_impact --customer 12      # one customer (repeatable)
  manage.py portal_access_impact --apply            # add the upgrade's grants (idempotent)
  manage.py portal_access_impact --restore --customer 12            # give back all five
  manage.py portal_access_impact --restore --membership 345
  manage.py portal_access_impact --revert [--customer 12]           # remove recorded grants
"""
import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = ('Impact report for explicit customer-portal permissions (read-only by default); '
            '--apply / --restore / --revert change recorded add-on roles.')

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true', help='Print the report as JSON.')
        parser.add_argument('--customer', type=int, action='append', default=[],
                            help='Limit to this customer (organization id). Repeatable.')
        parser.add_argument('--membership', type=int, action='append', default=[],
                            help='--restore / --revert: only this membership id. Repeatable.')
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--apply', action='store_true',
                          help="Add the upgrade's explicit grants (what the migration does). Idempotent.")
        mode.add_argument('--restore', action='store_true',
                          help='Give the selected memberships back every portal permission they held '
                               'before the change (needs --customer or --membership).')
        mode.add_argument('--revert', action='store_true',
                          help='Remove recorded grants (added by the migration, --apply or --restore). '
                               'Add-ons given by hand are never touched.')

    def handle(self, *args, **opts):
        from django.contrib.auth.models import User
        from accounts import portal_access as pa
        from accounts.models import Membership, PortalAccessGrant, RoleTemplate, UserProfile
        orgs = opts['customer'] or None

        if opts['apply']:
            try:
                from psa.models import ServiceRequestApprover
            except Exception:  # pragma: no cover
                ServiceRequestApprover = None
            with transaction.atomic():
                plan = pa.plan_grants(Membership, User, UserProfile, ServiceRequestApprover, orgs)
                applied, missing = pa.apply_plan(plan, RoleTemplate, PortalAccessGrant, source='command')
            self._audit('Applied portal access grants', len(applied), orgs)
            self.stdout.write(f'Added {len(applied)} explicit grant(s).')
            if missing:
                self.stdout.write(self.style.WARNING(
                    'Missing built-in add-on roles (run manage.py seed_roles): ' + ', '.join(sorted(missing))))
            return
        if opts['restore']:
            if not (orgs or opts['membership']):
                raise CommandError('--restore needs --customer or --membership.')
            qs = (Membership.objects.filter(is_active=True, user__is_active=True)
                  .prefetch_related('additional_roles'))
            if orgs:
                qs = qs.filter(organization_id__in=orgs)
            if opts['membership']:
                qs = qs.filter(pk__in=opts['membership'])
            staff = pa._staff_user_ids(UserProfile, User)
            with transaction.atomic():
                plan = pa.plan_restore([m for m in qs if m.user_id not in staff])
                applied, missing = pa.apply_plan(plan, RoleTemplate, PortalAccessGrant, source='restore')
            self._audit('Restored portal access', len(applied), orgs)
            self.stdout.write(f'Restored access through {len(applied)} explicit grant(s).')
            if missing:
                self.stdout.write(self.style.WARNING(
                    'Missing built-in add-on roles (run manage.py seed_roles): ' + ', '.join(sorted(missing))))
            return
        if opts['revert']:
            with transaction.atomic():
                n = pa.revert_grants(PortalAccessGrant, organization_ids=orgs,
                                     membership_ids=opts['membership'] or None)
            self._audit('Removed recorded portal access grants', n, orgs)
            self.stdout.write(f'Removed {n} recorded grant(s).')
            return

        report = pa.impact_report(orgs)
        if opts['json']:
            self.stdout.write(json.dumps(report, indent=2))
        else:
            self.stdout.write(pa.format_report(report))

    def _audit(self, what, n, orgs):
        try:
            from audit.models import AuditLog
            AuditLog.log(user=None, action='update', object_type='accounts.PortalAccessGrant',
                         description=f'{what}: {n} add-on role(s) (manage.py portal_access_impact'
                                     + (f', customers {orgs}' if orgs else '') + ')')
        except Exception:  # pragma: no cover - auditing never blocks the command
            pass
