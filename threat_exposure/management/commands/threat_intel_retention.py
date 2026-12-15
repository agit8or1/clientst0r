"""Threat intelligence: Apply intelligence retention
(`ti_retention`; 119.2 task, work by 119.29: threat_exposure.ti_retention).
Idle while the module, Threat intelligence or its switch is off."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: Apply intelligence retention (idle while switched off).'
    task = 'ti_retention'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Count what would be pruned; delete nothing.')
        parser.add_argument('--max-batches', type=int, default=0,
                            help='At most this many delete batches of 500 rows (default 200).')
