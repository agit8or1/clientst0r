"""manage.py audit_chain seal|verify|tick|export|prune — the audit log's
tamper-evident chain (audit.chain, SR-07)."""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from audit import chain


class Command(BaseCommand):
    help = 'Seal, verify, export or clean up the tamper-evident audit log chain.'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='op', required=True)
        sub.add_parser('seal', help='Seal entries written since the last run')
        sub.add_parser('verify', help='Check every sealed entry; exit 1 when the chain does not verify')
        sub.add_parser('tick', help='Scheduler entry: seal, and verify once a day')
        ex = sub.add_parser('export', help='Write entries as gzip JSON lines')
        ex.add_argument('--out', required=True)
        ex.add_argument('--days', type=int, default=0, help='Only the last N days (0 = everything)')
        cp = sub.add_parser('checkpoint', help='Print the chain head as a checkpoint to keep off the server')
        cp.add_argument('--out', help='Also write it to this new file (owner-only)')
        vc = sub.add_parser('verify-checkpoint', help='Check that the chain still holds a kept checkpoint')
        vc.add_argument('file', help='A checkpoint file written by "checkpoint" (or "-" for stdin)')
        pr = sub.add_parser('prune', help='Archive, then delete sealed entries older than N days')
        pr.add_argument('--days', type=int, required=True)

    def handle(self, *args, **opts):
        op = opts['op']
        if op == 'seal':
            self.stdout.write(f'sealed {chain.seal()} entries')
        elif op == 'tick':
            sealed, verified = chain.tick()
            self.stdout.write(f'sealed {sealed} entries' + ('' if verified is None else
                                                             f'; verified: {"ok" if verified else "FAILED"}'))
            if verified is False:
                raise CommandError('audit chain verification failed; see Settings -> System warnings')
        elif op == 'verify':
            chain.seal()
            ok, problems = chain.verify()
            if ok:
                self.stdout.write(self.style.SUCCESS('audit chain verifies'))
            else:
                for p in problems:
                    self.stdout.write(self.style.ERROR(p))
                raise CommandError('audit chain does not verify')
        elif op == 'export':
            from audit.models import AuditLog
            chain.seal()
            qs = AuditLog.objects.all()
            if opts['days']:
                qs = qs.filter(timestamp__gte=timezone.now() - timedelta(days=opts['days']))
            n = chain.export(qs, opts['out'])
            self.stdout.write(f'exported {n} entries to {opts["out"]}')
        elif op == 'checkpoint':
            import json
            import os
            text = json.dumps(chain.checkpoint(), sort_keys=True)
            if opts.get('out'):
                fd = os.open(opts['out'], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'w') as fh:
                    fh.write(text + '\n')
            self.stdout.write(text)
        elif op == 'verify-checkpoint':
            import json
            import sys
            try:
                if opts['file'] == '-':
                    cp = json.loads(sys.stdin.read())
                else:
                    with open(opts['file'], encoding='utf-8') as fh:
                        cp = json.load(fh)
            except (OSError, ValueError) as e:
                raise CommandError(f'cannot read the checkpoint: {type(e).__name__}')
            ok, problems = chain.verify_checkpoint(cp)
            if not ok:
                for p in problems:
                    self.stdout.write(self.style.ERROR(p))
                raise CommandError('the audit chain does not hold this checkpoint')
            self.stdout.write(self.style.SUCCESS(f'checkpoint #{cp.get("seq")} is intact'))
        elif op == 'prune':
            if opts['days'] < 30:
                raise CommandError('Entries younger than 30 days are kept.')
            try:
                n, path = chain.prune_before(timezone.now() - timedelta(days=opts['days']))
            except chain.PruneRefused as e:
                raise CommandError(str(e))
            self.stdout.write(f'deleted {n} entries' + (f'; archive {path}' if path else ''))
            if n:
                _record_host_prune(n, opts['days'], path)
                self.stdout.write(self.style.WARNING('Recorded in the audit log and announced to the other '
                                                     'administrators and the recovery contact.'))


def _record_host_prune(deleted, days, path):
    """The Maintenance page asks a second administrator before audit entries
    are deleted (94.2); on the host that cannot be enforced, so a clean-up
    here is recorded and announced instead."""
    from django.contrib.auth import get_user_model
    from django.core.mail import send_mail
    from audit.models import AuditLog
    from tech_access.models import ProtectionSettings
    AuditLog.log(user=None, action='delete', object_type='audit_log',
                 description=f'Deleted {deleted} audit log entries older than {days} days on the host '
                             '(manage.py audit_chain prune, no second administrator)',
                 extra_data={'event': 'audit_log_cleanup', 'source': 'host command', 'days': days,
                             'deleted': deleted, 'archive': path.name if path else ''})
    recipients = {u.email for u in get_user_model().objects.filter(is_superuser=True, is_active=True) if u.email}
    s = ProtectionSettings.load()
    if s.recovery_email and s.recovery_verified_at:
        recipients.add(s.recovery_email)
    if recipients:
        send_mail('[Clientst0r] Audit log entries deleted on the host',
                  f'{deleted} audit log entries older than {days} days were deleted with manage.py audit_chain '
                  'prune on the server, without a second administrator\'s approval. They were archived first'
                  + (f' ({path.name}).' if path else '.') + ' If you did not expect this, review the audit log '
                  'and who has access to the server.',
                  None, sorted(recipients), fail_silently=True)
