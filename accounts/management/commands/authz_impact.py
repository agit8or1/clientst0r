"""Inherited and implicit access removed (117.1 / 117.3): impact report and
explicit, audited restores (accounts.authz_review, docs/ROLES_AND_ACCESS.md
"Authorization review").

Read-only by default:

  manage.py authz_impact                      # per-account report
  manage.py authz_impact --summary            # counts only (no names)
  manage.py authz_impact --json [--summary]   # the same as JSON
  manage.py authz_impact --user 12            # one account (repeatable)

Changes, only for the accounts named with --user, each recorded as an
AuthorizationRestore row and in the role audit trail:

  manage.py authz_impact --restore --user 12
        give back exactly the reach the old rule applied (an access group
        with a role holding what their memberships granted)
  manage.py authz_impact --assign-role 7 --user 12 [--limit-to-memberships]
        make the account MSP staff with global role 7
  manage.py authz_impact --revert 5           # undo recorded restore 5
"""
import json

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = ('Impact report for the removal of inherited / implicit access (read-only by default); '
            '--restore / --assign-role / --revert create or undo explicit, audited grants.')

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true')
        parser.add_argument('--summary', action='store_true', help='Counts only, no account names.')
        parser.add_argument('--user', type=int, action='append', default=[], help='Account id. Repeatable.')
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--restore', action='store_true',
                          help='Restore the previous reach of the --user accounts as an explicit access group.')
        mode.add_argument('--assign-role', type=int, metavar='ROLE_ID',
                          help='Assign this MSP-wide internal role as the global role of the --user accounts.')
        mode.add_argument('--revert', type=int, metavar='RESTORE_ID', help='Undo one recorded restore.')
        parser.add_argument('--limit-to-memberships', action='store_true',
                            help='With --assign-role: client scope = the account\'s membership customers.')

    def handle(self, *args, **opts):
        from django.contrib.auth.models import User

        from accounts import authz_review as ar
        from accounts.models import AuthorizationRestore, RoleTemplate

        if opts['revert']:
            row = AuthorizationRestore.objects.filter(pk=opts['revert']).first()
            if row is None:
                raise CommandError('No such restore.')
            try:
                ar.revert(row)
            except ar.RestoreError as exc:
                raise CommandError(str(exc))
            self.stdout.write(f'Reverted restore {row.pk}.')
            return
        if opts['restore'] or opts['assign_role']:
            if not opts['user']:
                raise CommandError('Name the accounts with --user (an administrator chooses each one).')
            role = None
            if opts['assign_role']:
                role = RoleTemplate.objects.filter(pk=opts['assign_role']).first()
                if role is None:
                    raise CommandError('No such role.')
            for uid in opts['user']:
                user = User.objects.filter(pk=uid).first()
                if user is None:
                    raise CommandError(f'No account {uid}.')
                try:
                    if role is not None:
                        row = ar.assign_global_role(user, role, limit_to_memberships=opts['limit_to_memberships'],
                                                    source='command')
                    else:
                        row = ar.restore_previous(user, source='command')
                except ar.RestoreError as exc:
                    raise CommandError(f'{user.get_username()}: {exc}')
                self.stdout.write(f'{user.get_username()}: {row.get_action_display()} (restore {row.pk}).')
            return

        report = ar.impact_report(opts['user'] or None)
        if opts['json']:
            data = {'summary': report['summary']} if opts['summary'] else report
            self.stdout.write(json.dumps(data, indent=2))
        else:
            self.stdout.write(ar.format_report(report, summary_only=opts['summary']))
