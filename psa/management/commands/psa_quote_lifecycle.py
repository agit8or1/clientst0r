"""Roadmap 103.5: expire sent quotes past their date, queue expiry reminders
(delivery outbox) and accept quotes whose multi-party signing document is
complete (psa.quote_lifecycle). Run by the scheduler (task
psa_quote_lifecycle, hourly); idempotent."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Expire quotes, queue expiry reminders and accept quotes signed by every party.'

    def handle(self, *args, **options):
        from psa.feature_flags import skip_job_while_psa_off
        if skip_job_while_psa_off(self, 'psa_quote_lifecycle'):
            return
        from psa.quote_lifecycle import run
        result = run()
        self.stdout.write(f"Quotes: {result['expired']} expired, {result['reminders']} reminder(s) queued, "
                          f"{result['accepted']} accepted after signing.")
