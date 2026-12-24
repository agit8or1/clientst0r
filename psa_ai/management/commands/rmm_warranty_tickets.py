"""Open one staff ticket per asset whose warranty expires soon, deduplicated
with Rem0te WARRANTY_EXPIRING alerts (psa_ai/services/warranty_tickets.py)."""
from django.core.management.base import BaseCommand

from psa_ai.services import warranty_tickets


class Command(BaseCommand):
    help = 'Open warranty-expiring tickets (one per asset and expiry date, shared with Rem0te alerts).'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=warranty_tickets.WINDOW_DAYS,
                            help='Expiring within this many days (default 30).')

    def handle(self, *, days, **kwargs):
        from psa.feature_flags import skip_job_while_psa_off
        if skip_job_while_psa_off(self, 'rmm_warranty_tickets'):
            return
        n = warranty_tickets.open_local_all(days=max(1, min(days, 365)))
        self.stdout.write(f'{n} warranty ticket(s) opened.')
