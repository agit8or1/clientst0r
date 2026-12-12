"""Threat intelligence: Evaluate intelligence alert rules and deliver alerts
(`ti_alerts`; 119.2 task, work by 119.17).
Idle while the module, Threat intelligence or its switch is off."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: Evaluate intelligence alert rules and deliver alerts (idle while switched off).'
    task = 'ti_alerts'
