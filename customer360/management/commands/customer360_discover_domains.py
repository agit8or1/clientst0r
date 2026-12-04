"""Scheduled public discovery and findings for registered domains (116.9).

Run by the in-app scheduler (ScheduledTask ``customer360_domain_discovery``).
For every non-archived domain with discovery switched on whose last attempt
is older than ``--refresh-hours``, it runs DNS / RDAP / MTA-STS / certificate
discovery inside a per-domain time budget, at most ``--limit`` domains per run
(the rest are picked up by the next run, oldest first). Then it re-evaluates
findings for every domain and e-mails new ones once.

Network failures are recorded on the domain's observations; the command
itself only fails on a programming error, which the Scheduled Tasks page then
shows.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone


class Command(BaseCommand):
    help = 'Discover public DNS / RDAP / certificate data for registered customer domains and send findings.'

    def add_arguments(self, parser):
        parser.add_argument('--refresh-hours', type=int, default=24)
        parser.add_argument('--limit', type=int, default=50)
        parser.add_argument('--no-notify', action='store_true')

    def handle(self, *args, **opts):
        from core.models import SystemSetting
        from customer360.domain_discovery import SCHEDULED_BUDGET, discover_domain
        from customer360.domain_findings import notify_findings, sync_findings
        from customer360.models import CustomerDomain

        cutoff = timezone.now() - timedelta(hours=max(1, opts['refresh_hours']))
        due = (CustomerDomain.objects.filter(is_archived=False, discovery_enabled=True)
               .filter(Q(last_discovery_at__isnull=True) | Q(last_discovery_at__lt=cutoff))
               .order_by('last_discovery_at', 'pk')[:max(0, opts['limit'])])
        checked = 0
        for domain in due:
            discover_domain(domain, budget_seconds=SCHEDULED_BUDGET, triggered_by='schedule')
            checked += 1
        # Expiry and documented-value findings change with time and edits, not
        # only with discovery: re-evaluate every active domain (database only).
        for domain in CustomerDomain.objects.filter(is_archived=False).prefetch_related('website_monitors'):
            sync_findings(domain)
        counts = {'due': 0, 'notified': 0, 'skipped': 0}
        if not opts['no_notify']:
            counts = notify_findings(SystemSetting.get_settings(), log=self.stdout.write)
        self.stdout.write(f'Domains checked: {checked}; findings notified: {counts["notified"]}, '
                          f'already sent: {counts["skipped"]}')
