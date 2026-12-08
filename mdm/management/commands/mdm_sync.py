"""Sync due MDM connections and evaluate compliance alerts.

    manage.py mdm_sync [--connection ID] [--all] [--no-alerts]

Run by the scheduler (task `mdm_sync`, hourly); each connection syncs only
when its own interval has passed unless --all or --connection is given.
"""
from django.core.management.base import BaseCommand, CommandError

from mdm.alerts import evaluate_connection
from mdm.models import MdmConnection
from mdm.providers import UNAVAILABLE
from mdm.sync import sync_connection


class Command(BaseCommand):
    help = 'Sync MDM connections that are due and evaluate device compliance alerts.'

    def add_arguments(self, parser):
        parser.add_argument('--connection', type=int, help='Only this connection id (synced now).')
        parser.add_argument('--all', action='store_true', help='Sync every active connection now.')
        parser.add_argument('--no-alerts', action='store_true')

    def handle(self, *args, **opts):
        qs = MdmConnection.objects.filter(active=True).exclude(provider__in=list(UNAVAILABLE))
        if opts['connection']:
            qs = qs.filter(pk=opts['connection'])
        failures = 0
        for conn in qs:
            line = conn.name
            if opts['connection'] or opts['all'] or conn.is_due():
                result = sync_connection(conn)
                failures += not result['ok']
                line += ': ' + ('synced' if result['ok'] else 'ERROR ' + result['message'])
            else:
                line += ': not due'
            if not opts['no_alerts']:
                stats = evaluate_connection(conn)
                line += f" (alerts opened {stats['opened']}, resolved {stats['resolved']})"
            self.stdout.write(line)
        if failures:
            raise CommandError(f'{failures} MDM connection(s) failed to sync.')
