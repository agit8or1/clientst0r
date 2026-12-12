"""Threat intelligence: Run due generic connectors
(`ti_connectors`; 119.2 task, work by 119.21).
Idle while the module, Threat intelligence or its switch is off."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: Run due generic connectors (idle while switched off).'
    task = 'ti_connectors'
