"""Expire vault reveal approvals, access grants and overdue checkouts (151.12).

Run by the scheduler (`vault_grant_sweep`, every 5 minutes). Every use checks
the end time itself, so an expired approval or grant is refused immediately
even before the sweep runs; the sweep records the expiry and queues rotation
for checkouts that asked for it.
"""
from django.core.management.base import BaseCommand

from vault.approvals import sweep


class Command(BaseCommand):
    help = 'Expire vault reveal approvals, time-limited access grants and overdue checkouts'

    def handle(self, *args, **options):
        result = sweep()
        self.stdout.write(', '.join(f'{k}={v}' for k, v in result.items()))
