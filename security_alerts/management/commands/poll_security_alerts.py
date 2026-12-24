"""
Run every 5 minutes via cron. For each active SecurityVendorConnection
whose poll_interval has elapsed, look up the matching SecurityProvider
adapter and run sync().
"""
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = 'Poll all active security-vendor connections for new alerts.'

    def add_arguments(self, parser):
        parser.add_argument('--connection-id', type=int)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        from security_alerts.models import SecurityVendorConnection

        # 84.5: only connections whose API polling was switched on.
        qs = SecurityVendorConnection.objects.filter(is_active=True, sync_enabled=True, api_polling_enabled=True)
        if opts['connection_id']:
            qs = qs.filter(pk=opts['connection_id'])

        now = timezone.now()
        ran = 0
        for conn in qs:
            # Skip if last_sync_at is recent enough
            if conn.last_sync_at:
                next_due = conn.last_sync_at + timedelta(minutes=conn.poll_interval_minutes)
                if next_due > now:
                    continue
            # Retry backoff and the provider's Retry-After (monitoring health
            # contract, roadmap 82.10): a failing source waits, it is not
            # hammered and it is not switched off.
            from events.source_health_store import due
            if not opts['connection_id'] and not due(conn, 'security', now):
                self.stdout.write(f'  [wait] {conn.name}: retry backoff after a failed collection')
                continue
            # Only a working API adapter polls; a stub (supports_polling =
            # False) is skipped so its connection never shows a false "OK".
            from security_alerts.capabilities import api_adapter
            adapter = api_adapter(conn.provider)
            if not adapter:
                self.stdout.write(f'  [skip] No API integration for {conn.provider}; webhook only')
                continue
            self.stdout.write(f'  Polling {conn.name}...')
            if opts['dry_run']:
                continue
            result = adapter.sync(conn)
            self.stdout.write(f'    -> {result}')
            ran += 1

        self.stdout.write(self.style.SUCCESS(f'Polled {ran} connection{"s" if ran != 1 else ""}.'))
        self._read_back_isolation(opts)

    def _read_back_isolation(self, opts):
        """86.2: read back the device state of sent isolation requests
        (not on a dry run or a single-connection run)."""
        if opts['dry_run'] or opts['connection_id']:
            return
        from security_alerts.isolation import refresh_open
        checked = refresh_open()
        if checked:
            self.stdout.write(f'Read back {checked} isolation request(s).')
