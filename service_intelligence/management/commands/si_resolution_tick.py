"""115.6 automatic internal AI notes and Resolution Intelligence retention.

Run by the in-app scheduler (task type `si_resolution_tick`). Queues open
tickets past the configured unresolved period, writes the queued automatic
notes (each request once, never retried) and deletes unreviewed AI outputs
older than the Service Intelligence retention period. Does nothing but the
retention cleanup while AI or the automatic-notes switch is off.
"""
from django.core.management.base import BaseCommand

from service_intelligence import resolution


class Command(BaseCommand):
    help = 'Write queued automatic AI notes (OPTIONAL AI) and apply Resolution Intelligence retention.'

    def handle(self, *args, **options):
        out = resolution.tick()
        if options.get('verbosity', 1):
            self.stdout.write(f'Resolution Intelligence: {out}')
