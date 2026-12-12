"""OPTIONAL AI score adjustment in the background (118.26): request an
adjustment for every customer whose latest score has none for its current
answers (a new result, or a stale adjustment dropped after the answers
changed). Does nothing unless the module, psa_ai_enabled and the AI
assistance switch are on and the effective mode is Suggest or Auto-apply."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Request OPTIONAL AI score adjustments that are due (new results and stale adjustments).'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=None)

    def handle(self, *args, **opts):
        from threat_exposure.ai.adjust import request_due
        n = request_due(limit=opts['limit'], stdout=self.stdout)
        self.stdout.write(f'{n} adjustment(s) requested.')
