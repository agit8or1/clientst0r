"""Threat intelligence: Send due watchlist briefings
(`ti_briefings`; 119.2 task, work by 119.19).
Idle while the module, Threat intelligence or its switch is off."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: Send due watchlist briefings (idle while switched off).'
    task = 'ti_briefings'
