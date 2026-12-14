"""Threat intelligence: Refresh the technology inventory from stored integration data
(`ti_inventory`; 119.2 task, work by 119.5: threat_exposure.inventory.runner).
Idle while the module, Threat intelligence or its switch is off."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: refresh the technology inventory from stored data (idle while switched off).'
    task = 'ti_inventory'

    def add_arguments(self, parser):
        # 119.5
        parser.add_argument('--full', action='store_true', help='Rewrite every customer, ignoring the stamps.')
        parser.add_argument('--customer', type=int, action='append', dest='org_ids',
                            help='Only this customer id (repeatable).')
