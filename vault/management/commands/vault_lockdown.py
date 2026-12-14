"""Emergency vault lockdown from the server console (roadmap 151.14, WP-10).

  vault_lockdown status
  vault_lockdown activate --scope install|customer|user|credentials|classification|api|extension|mobile
                          [--org ID] [--user ID|USERNAME] [--password-ids 1,2] [--classification KEY]
                          --reason TEXT --confirm-lockdown
  vault_lockdown recover --id N --confirm-recovery [--code-file PATH]
  vault_lockdown review --id N            (prints the review list, creates rotation tasks)
  vault_lockdown recovery-code [--replace-lost] [--code-file PATH]

Recovery is only possible here, and only with the lockdown recovery code. The
code is read from a terminal prompt (not echoed) or from --code-file, never
from the command line (it would show in the process list and shell history),
and is never printed, logged or audited. `recovery-code` prints a new code
exactly once.
"""
from __future__ import annotations

import getpass
import sys

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from core.models import Organization
from vault import lockdown as ld
from vault.models_security import VaultLockdown


def _os_user():
    try:
        return getpass.getuser()
    except Exception:
        return 'unknown'


class Command(BaseCommand):
    help = 'Emergency vault lockdown: status, activate, console recovery, review list, recovery code.'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='action', required=True)
        sub.add_parser('status', help='List active and recent lockdowns.')
        p = sub.add_parser('activate', help='Activate a lockdown.')
        p.add_argument('--scope', required=True, choices=ld.SCOPES)
        p.add_argument('--org', type=int)
        p.add_argument('--user')
        p.add_argument('--password-ids', default='')
        p.add_argument('--classification', default='')
        p.add_argument('--reason', required=True)
        p.add_argument('--confirm-lockdown', action='store_true')
        p = sub.add_parser('recover', help='Recover (lift) a lockdown with the recovery code.')
        p.add_argument('--id', type=int, required=True)
        p.add_argument('--confirm-recovery', action='store_true')
        p.add_argument('--code-file', help='Read the recovery code from this file instead of prompting')
        p = sub.add_parser('review', help='Print the review list of a lockdown and create rotation tasks.')
        p.add_argument('--id', type=int, required=True)
        p = sub.add_parser('recovery-code', help='Generate (or replace) the lockdown recovery code.')
        p.add_argument('--replace-lost', action='store_true',
                       help='Replace a lost code without the current one (only while no lockdown is active)')
        p.add_argument('--code-file', help='Read the CURRENT recovery code from this file instead of prompting')

    def handle(self, *args, **opts):
        from vault.keystore import KeystoreError, refuse_outside_console
        try:
            refuse_outside_console()
        except KeystoreError:
            raise CommandError('vault_lockdown runs only from a console on the server, not inside the web server')
        return getattr(self, '_' + opts['action'].replace('-', '_'))(opts)

    # --- helpers ----------------------------------------------------------------------

    def _read_code(self, opts, prompt):
        path = opts.get('code_file')
        if path:
            try:
                with open(path, encoding='utf-8') as fh:
                    code = fh.read().strip()
            except OSError as exc:
                raise CommandError(f'cannot read the code file ({exc.__class__.__name__})')
            if not code:
                raise CommandError('the code file is empty')
            return code
        if not sys.stdin.isatty():
            raise CommandError('no terminal to prompt for the recovery code; use --code-file')
        return getpass.getpass(prompt)

    def _describe(self, x):
        scope = x.get_scope_display()
        if x.scope == 'customer':
            scope += f' (customer {x.organization_id})'
        elif x.scope == 'user':
            scope += f' (user {x.target_user_id})'
        elif x.scope == 'classification':
            scope += f' ({x.classification})'
        elif x.scope == 'credentials':
            scope += f' ({x.targets.count()} credential(s))'
        state = 'ACTIVE' if x.recovered_at is None else f'recovered {x.recovered_at:%Y-%m-%d %H:%M} ({x.recovery_method})'
        return f'#{x.pk}  {state}  {scope}  activated {x.activated_at:%Y-%m-%d %H:%M}'

    # --- actions ------------------------------------------------------------------------

    def _status(self, opts):
        active = VaultLockdown.objects.filter(recovered_at__isnull=True).order_by('activated_at')
        self.stdout.write(f'Recovery code: {"set" if ld.recovery_code_configured() else "NOT SET"}')
        if not active:
            self.stdout.write('No lockdown is active.')
        for x in active:
            self.stdout.write(self._describe(x))
        recent = VaultLockdown.objects.filter(recovered_at__isnull=False).order_by('-recovered_at')[:10]
        for x in recent:
            self.stdout.write(self._describe(x))

    def _activate(self, opts):
        if not opts['confirm_lockdown']:
            raise CommandError('add --confirm-lockdown to activate the lockdown')
        spec = ld.ScopeSpec(scope=opts['scope'])
        if opts.get('org'):
            spec.organization = Organization.objects.filter(pk=opts['org']).first()
        if opts.get('user'):
            User = get_user_model()
            raw = opts['user']
            spec.target_user = (User.objects.filter(pk=int(raw)).first() if raw.isdigit()
                                else User.objects.filter(username=raw).first())
        spec.classification = opts.get('classification') or ''
        try:
            spec.password_ids = tuple(int(p) for p in str(opts.get('password_ids') or '').split(',') if p.strip())
        except ValueError:
            raise CommandError('--password-ids takes whole numbers separated by commas')
        try:
            lockdown = ld.activate(spec, actor=None, reason=opts['reason'], via='console',
                                   actor_label=f'console:{_os_user()}')
        except ld.LockdownError as exc:
            raise CommandError(str(exc))
        effects = getattr(lockdown, '_effects', {})
        self.stdout.write(self.style.WARNING(f'Lockdown {lockdown.pk} is ACTIVE.'))
        for key, value in effects.items():
            self.stdout.write(f'  {key}: {value}')
        self.stdout.write(f'Recover with: manage.py vault_lockdown recover --id {lockdown.pk} --confirm-recovery')

    def _recover(self, opts):
        if not opts['confirm_recovery']:
            raise CommandError('add --confirm-recovery to recover the lockdown')
        code = self._read_code(opts, 'Lockdown recovery code: ')
        try:
            lockdown = ld.recover(opts['id'], code, operator_label=f'console:{_os_user()}', via='console')
        except ld.LockdownError as exc:
            raise CommandError(str(exc))
        tasks = lockdown.rotation_tasks.filter(status='open').count()
        self.stdout.write(self.style.SUCCESS(f'Lockdown {lockdown.pk} recovered.'))
        self.stdout.write('Revoked extension tokens, cancelled approvals and ended sessions were not restored; '
                          'affected users must sign in again.')
        self.stdout.write(f'Open rotation tasks: {tasks} (see the lockdown page or `vault_lockdown review`).')

    def _review(self, opts):
        lockdown = VaultLockdown.objects.filter(pk=opts['id']).first()
        if lockdown is None:
            raise CommandError(f'No lockdown {opts["id"]}.')
        created = ld.build_rotation_tasks(lockdown)
        since, until = ld.review_window(lockdown)
        self.stdout.write(f'Review list for lockdown {lockdown.pk}: disclosures {since:%Y-%m-%d %H:%M} .. '
                          f'{until:%Y-%m-%d %H:%M}')
        items = ld.review_list(lockdown)
        for item in items:
            who = ', '.join(f'{u["username"] or u["user_id"]}({u["count"]})' for u in item['users'][:10])
            self.stdout.write(f'  password #{item["password_id"]}: {item["count"]} disclosure(s), last '
                              f'{item["last"]:%Y-%m-%d %H:%M}; {who}')
        if not items:
            self.stdout.write('  (no disclosures in scope)')
        self.stdout.write(f'Rotation tasks created: {created}')

    def _recovery_code(self, opts):
        current = None
        if ld.recovery_code_configured() and not opts['replace_lost']:
            current = self._read_code(opts, 'Current lockdown recovery code: ')
        try:
            code = ld.set_recovery_code(user=None, via='console', current_code=current,
                                        replace_lost=opts['replace_lost'])
        except ld.LockdownError as exc:
            raise CommandError(str(exc))
        self.stdout.write('New lockdown recovery code (shown once; store it offline, away from this server):')
        self.stdout.write(code)
