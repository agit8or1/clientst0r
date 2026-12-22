"""Run Snyk scans started from the browser that are still queued (roadmap 59.19).

Run by run_scheduler (task type `snyk_scan_queue`, long lane). Picks up a
queued scan no web process started and runs again a scan whose worker stopped
(its claim lease ran out); see core.snyk_queue.
"""
from django.core.management.base import BaseCommand

from core import snyk_queue


class Command(BaseCommand):
    help = 'Run queued or interrupted Snyk scans started from the browser.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=3)
        parser.add_argument('--budget', type=int, default=1200, help='Seconds this run may spend')

    def handle(self, *args, **opts):
        c = snyk_queue.tick(limit=opts['limit'], budget_seconds=opts['budget'])
        self.stdout.write('Snyk scan queue: {due} due, {ran} run, {failed} failed after interruptions.'.format(**c))
