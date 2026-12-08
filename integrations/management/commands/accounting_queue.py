"""Phase 71.6 / 71.8: run the accounting sync queue.

Queues gateway payments and refunds waiting for the accounting system
(payments.accounting.pending_posts) and runs every due AccountingSyncJob:
invoice updates and voids, credit memos, payment and refund posts, webhook
refreshes. Scheduled as `accounting_queue` (every 5 minutes); safe to run
concurrently (jobs are claimed one at a time with a conditional update).

Usage:
    manage.py accounting_queue [--connection ID] [--limit N] [--no-payments]
"""
from django.core.management.base import BaseCommand

from integrations.models import AccountingConnection
from integrations.services.accounting_queue import enqueue_pending_payment_posts, process_due


class Command(BaseCommand):
    help = 'Run due accounting sync jobs (QuickBooks Online / Xero).'

    def add_arguments(self, parser):
        parser.add_argument('--connection', type=int, default=None)
        parser.add_argument('--limit', type=int, default=100)
        parser.add_argument('--no-payments', action='store_true',
                            help='Do not queue pending gateway payments first.')

    def handle(self, *args, **options):
        connection = None
        if options['connection']:
            connection = AccountingConnection.objects.filter(pk=options['connection']).first()
            if connection is None:
                self.stderr.write('No such connection.')
                return
        queued = 0 if options['no_payments'] else enqueue_pending_payment_posts()
        counts = process_due(connection=connection, limit=max(1, options['limit']))
        self.stdout.write(
            f'queued {queued} payment post(s); ran {counts["run"]}: '
            f'{counts.get("succeeded", 0)} succeeded, {counts.get("retry", 0)} retrying, '
            f'{counts.get("dead", 0)} need review')
