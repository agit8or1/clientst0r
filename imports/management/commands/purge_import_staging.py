"""Delete import staging files past retention (imports.retention).

Run by the in-app scheduler as task `import_staging_cleanup` (hourly).
Imported records are never touched.
"""
from django.core.management.base import BaseCommand, CommandError

from imports import retention


class Command(BaseCommand):
    help = 'Delete uploaded import files and staged attachments past the retention period.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=None,
                            help='Retention in days (default: IMPORT_STAGING_RETENTION_DAYS, 7).')
        parser.add_argument('--dry-run', action='store_true', help='Count what would be deleted.')

    def handle(self, *args, **options):
        out = retention.purge(days=options['days'], dry_run=options['dry_run'])
        prefix = 'would delete' if options['dry_run'] else 'deleted'
        self.stdout.write(
            f"import staging ({out['days']} days): {prefix} {out['uploaded_files']} uploaded file(s), "
            f"{out['staged_files']} staged attachment(s), {out['orphans']} unreferenced file(s); "
            f"{out['errors']} error(s)")
        if out['errors']:
            raise CommandError(f"{out['errors']} staging file(s) could not be deleted; see the log.")
