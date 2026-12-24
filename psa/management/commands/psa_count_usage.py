"""92.2-92.4: count every usage meter that is checked against inventory.

Daily. Takes a UsageSnapshot of each active meter whose count basis is not
"entered by hand" and, when a reliable count differs from what is (or will
be) billed, opens an adjustment request for a person to review. Nothing is
billed, credited or changed here (psa.billing.usage).
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Count usage meters from synced inventory and open adjustment requests for review.'

    def handle(self, *args, **options):
        from psa.billing import usage
        from psa.feature_flags import skip_job_while_psa_off
        if skip_job_while_psa_off(self, 'psa_count_usage'):
            return
        stats = usage.run_all()
        self.stdout.write(f"counted {stats['counted']} meter(s), {stats['requests']} adjustment request(s) open, "
                          f"{stats['unreliable']} count(s) not reliable, {stats['errors']} error(s)")
        if stats['errors']:
            raise CommandError(f"{stats['errors']} meter(s) could not be counted; see the log.")
