"""Customer sentiment (OPTIONAL AI, roadmap 56.10): queue new customer
messages and analyse due ones now. The scheduler already does this every
minute (task `poll_analysis_jobs`); this is the manual equivalent. Does
nothing while the customer sentiment switch or AI features are off."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Queue and analyse customer message sentiment (OPTIONAL AI; idle while switched off).'

    def handle(self, *args, **opts):
        from psa_ai.services import sentiment
        if not sentiment.enabled():
            self.stdout.write('Customer sentiment is off (or AI features are off): nothing to do.')
            return
        counts = sentiment.tick()
        self.stdout.write(f"{counts['queued']} message(s) queued, {counts['analysed']} analysed.")
