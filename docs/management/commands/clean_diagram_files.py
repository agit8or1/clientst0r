"""List, or with --apply delete, diagram pictures no diagram uses.

    python manage.py clean_diagram_files            what would be deleted
    python manage.py clean_diagram_files --apply    delete them
"""
from django.core.management.base import BaseCommand

from docs.diagram_files import unused


class Command(BaseCommand):
    help = 'Find diagram picture files that no diagram uses; delete them with --apply'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='delete the files (default: only count them)')

    def handle(self, *args, **options):
        count = size = failed = 0
        for path, nbytes in unused():
            if options['apply']:
                try:
                    path.unlink()
                except OSError as e:
                    failed += 1
                    self.stderr.write(f'Not deleted: {path}: {e}')
                    continue
            count, size = count + 1, size + nbytes
        word = 'Deleted' if options['apply'] else 'Unused'
        self.stdout.write(f'{word}: {count} diagram picture(s), {size / 1e6:.1f} MB')
        if count and not options['apply']:
            self.stdout.write('Nothing was deleted. Run again with --apply to delete them.')
        if failed:
            self.stdout.write(f'{failed} file(s) could not be deleted.')
