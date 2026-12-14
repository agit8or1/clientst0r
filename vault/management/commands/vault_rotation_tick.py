"""manage.py vault_rotation_tick — the scheduler task ``vault_rotation_tick`` (roadmap 151.10).

Advances, within one minute's budget, every vault key rotation job that an
administrator started (from Vault -> Key rotation or ``vault_keys run-job``).
Pending jobs are never started here, and with no started job it does nothing.
"""
from django.core.management.base import BaseCommand

from vault.crypto import jobs


class Command(BaseCommand):
    help = 'Advance vault key rotation jobs an administrator started (scheduler task).'

    def add_arguments(self, parser):
        parser.add_argument('--max-seconds', type=float, default=jobs.TICK_SECONDS)

    def handle(self, *args, **opts):
        ran = jobs.tick(max_seconds=opts['max_seconds'])
        for job in ran:
            self.stdout.write(f'job #{job.pk} {job.kind} {job.status} {job.processed}/{job.total} '
                              f'({job.failed_count} failed)')
