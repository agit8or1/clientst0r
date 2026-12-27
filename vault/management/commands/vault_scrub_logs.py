"""manage.py vault_scrub_logs [--apply] [--path FILE_OR_DIR ...]

Removes authenticator (TOTP) seeds that versions before v3.17.607 wrote to
vault.log, its rotated copies and other captured logs, and lists the vault
entries whose seed was logged so it can be replaced at its source. Dry run by
default. Prints counts and entry ids, never a logged value.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from vault.log_scrub import log_files, scrub_file


class Command(BaseCommand):
    help = 'Remove TOTP seeds logged by versions before v3.17.607 from the log files (dry run unless --apply).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Overwrite them (otherwise only count).')
        parser.add_argument('--path', action='append', default=[],
                            help='Log file or directory to check instead of the log directory (repeatable).')

    def handle(self, *args, **opts):
        apply = opts['apply']
        try:
            files = log_files(opts['path'] or [settings.LOG_DIR])
        except OSError as exc:
            raise CommandError(f'The log directory could not be read ({type(exc).__name__}).') from None
        if apply:
            self._audit(len(files))
        lines, full, partial, failed = 0, set(), set(), 0
        for path in files:
            try:
                result = scrub_file(path, apply)
            except (OSError, EOFError) as exc:
                failed += 1
                self.stderr.write(f'  {path}: not checked ({type(exc).__name__})')
                continue
            if result.lines:
                self.stdout.write(f'  {path}: {result.lines} line(s) with a logged seed')
            lines += result.lines
            full |= result.full_ids
            partial |= result.partial_ids
        self.stdout.write(f'Log files checked: {len(files) - failed}; lines with a logged seed: {lines}')
        self._report(lines, full, partial - full, apply)
        if failed:
            raise CommandError(f'{failed} log file(s) could not be checked; run this as the account that owns them.')

    def _audit(self, count):
        from audit.guard import require_audit
        require_audit('vault_log_scrub', user=None, action='update', object_type='vault_log',
                      object_repr='Log files', description='Logged TOTP seeds removed from log files (vault_scrub_logs)',
                      extra_data={'channel': 'system', 'files': count})

    def _report(self, lines, full, partial, apply):
        if not lines:
            return
        if full:
            self.stdout.write('Entries whose whole seed was logged (replace the seed at its source): '
                              + ', '.join(map(str, sorted(full))))
        if partial:
            self.stdout.write('Entries with some characters of the seed logged: '
                              + ', '.join(map(str, sorted(partial))))
        self.stdout.write('Logged seeds overwritten.' if apply
                          else 'Dry run: nothing changed. Run with --apply to overwrite them.')
        self.stdout.write('Copies outside these files (system journal, log shipping, backups) are not covered.')
