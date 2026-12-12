"""Threat intelligence: Refresh the technology inventory from stored integration data
(`ti_inventory`; 119.2 task, work by 119.5).
Idle while the module, Threat intelligence or its switch is off."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: refresh the technology inventory from stored data (idle while switched off).'
    task = 'ti_inventory'
