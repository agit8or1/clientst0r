"""Rebuild the phone number index used for caller matching (roadmap 99.3)."""
from django.core.management.base import BaseCommand

from telephony.matching import rebuild_all


class Command(BaseCommand):
    help = 'Rebuild the E.164 phone index from contact and customer phone fields.'

    def handle(self, *args, **options):
        self.stdout.write(f'Indexed {rebuild_all()} number(s).')
