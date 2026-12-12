"""Threat intelligence customer impact correlation (`ti_correlate`, and
`ti_reconcile` with --reconcile; 119.2 task, work by 119.10 / 119.12). Idle
while the module, Threat intelligence or Customer impact assessment is off.
118.25's `threat_exposure_intel` keeps running its own correlation until
119.10 makes it an alias of this task."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: correlate changed threats and customers (idle while switched off).'

    def add_arguments(self, parser):
        parser.add_argument('--reconcile', action='store_true', help='Full scheduled reconciliation pass.')

    def task_for(self, options):
        return 'ti_reconcile' if options.get('reconcile') else 'ti_correlate'
