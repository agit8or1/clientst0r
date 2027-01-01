"""Run integration retries that are still queued (roadmap 59.24).

Run by run_scheduler (task type `integration_retry_queue`, long lane). Picks
up a retry no web process started and runs again one whose worker stopped
(its claim lease ran out); see integrations.retry_queue.
"""
from django.core.management.base import BaseCommand

from integrations import retry_queue


class Command(BaseCommand):
    help = 'Run queued or interrupted integration retries.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=10)
        parser.add_argument('--budget', type=int, default=1200, help='Seconds after which no further retry starts')

    def handle(self, *args, **opts):
        c = retry_queue.tick(limit=opts['limit'], budget_seconds=opts['budget'])
        self.stdout.write('Integration retries: {due} due, {ran} run, {failed} failed after interruptions, '
                          '{pruned} old rows removed.'.format(**c))
