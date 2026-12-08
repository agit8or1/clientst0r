"""Open PSA tickets for missing critical documentation (Phase 116.22).

Run by the scheduler (task readiness_missing_doc_tickets, daily, gated on
PSA). Does nothing unless a standard has "open tickets" on and at least one
critical requirement. See readiness.tickets.
"""
from django.core.management.base import BaseCommand

from readiness import tickets


class Command(BaseCommand):
    help = 'Open a ticket per customer when critical documentation required by a standard is missing'

    def handle(self, *args, **options):
        s = tickets.run()
        if s.skipped_reason:
            self.stdout.write(f'Skipped: {s.skipped_reason}')
            return
        self.stdout.write(
            f'{len(s.opened)} ticket(s) opened; {s.already_open} already open; '
            f'{s.waiting} waiting after a recent ticket; {s.errors} error(s) '
            f'({s.standards} standard(s), {s.customers} customer(s)).')
