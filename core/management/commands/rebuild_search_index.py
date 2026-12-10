"""Rebuild the full-text search indexes (113.26).

They are kept current by database triggers and re-created after every
`migrate`, so this is only needed after restoring a database with a tool
that skips triggers, or to check that the indexes exist.
"""
from django.core.management.base import BaseCommand

from core import search_fulltext


class Command(BaseCommand):
    help = 'Create (if missing) and rebuild the full-text search indexes.'

    def handle(self, *args, **options):
        done = search_fulltext.rebuild()
        if done:
            self.stdout.write(self.style.SUCCESS('Rebuilt: ' + ', '.join(done)))
        else:
            self.stdout.write('No full-text index on this database; search uses word-by-word matching.')
