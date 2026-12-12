"""Threat intelligence: Apply intelligence retention
(`ti_retention`; 119.2 task, work by 119.29).
Idle while the module, Threat intelligence or its switch is off."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: Apply intelligence retention (idle while switched off).'
    task = 'ti_retention'
