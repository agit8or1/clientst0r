"""Send the hourly, daily and weekly notification digests that are due (roadmap 52.25)."""
from django.core.management.base import BaseCommand, CommandError

from accounts.digests import send_due_digests


class Command(BaseCommand):
    help = 'Send notification e-mail digests that are due'

    def handle(self, *args, **options):
        out = send_due_digests()
        self.stdout.write(f"digests sent={out['sent']} dropped_items={out['dropped']} failed={out['failed']}")
        if out['failed']:
            raise CommandError(f"{out['failed']} digest e-mail(s) failed; they will be retried")
