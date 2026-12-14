"""Delete vault access detection counters older than a day (roadmap 151.13).

Run every 15 minutes by the scheduler task `vault_detection_prune`, which
also sends the digest of repeat incident occurrences when one is due.
Incidents, suspensions and known devices are kept."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Delete vault access detection counter buckets older than a day'

    def add_arguments(self, parser):
        parser.add_argument('--hours', type=int, default=24, help='Keep this many hours (minimum 1).')

    def handle(self, *args, **options):
        from vault.detection import prune
        hours = max(1, int(options['hours']))
        counters, touches = prune(hours * 3600)
        self.stdout.write(f'Vault detection: deleted {counters} counter buckets and {touches} customer touches '
                          f'older than {hours} h.')
        from vault.notify import send_digest
        digest = send_digest()
        if digest.get('sent'):
            self.stdout.write(f"Vault detection: digest of {digest['incidents']} repeated incident(s) sent.")
