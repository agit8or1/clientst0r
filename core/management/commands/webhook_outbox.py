"""Deliver stored webhook events that are due (roadmap 51.98, every event since 59.19).

Run every minute by run_scheduler (task type `webhook_outbox`). Each row is
claimed with a lease before it is sent; failed attempts back off up to a day
apart and stop after core.webhook_outbox.MAX_ATTEMPTS.
"""
from django.core.management.base import BaseCommand

from core import webhook_outbox


class Command(BaseCommand):
    help = 'Deliver stored webhook events that are due, with retries and backoff.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=200)
        parser.add_argument('--budget', type=int, default=40, help='Seconds this run may spend')

    def handle(self, *args, **opts):
        c = webhook_outbox.tick(limit=opts['limit'], budget_seconds=opts['budget'])
        self.stdout.write('Webhook outbox: {due} due, {delivered} delivered, {retrying} retrying, {dead} given up, '
                          '{cancelled} cancelled, {pruned} pruned.'.format(**c))
