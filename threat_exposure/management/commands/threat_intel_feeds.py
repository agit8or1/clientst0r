"""Threat intelligence feeds (`ti_feeds_vuln`, `ti_feeds_news`; 119.2 task,
work by 119.6 / 119.7 / 119.8). Idle while the module, Threat intelligence or
the feed switch is off; each enabled source keeps its own interval."""
from threat_exposure.management.ti_command import TICommand


class Command(TICommand):
    help = 'Threat intelligence: fetch due vulnerability or news feeds (idle while switched off).'

    def add_arguments(self, parser):
        parser.add_argument('--kind', choices=('vuln', 'news'), default='vuln')

    def task_for(self, options):
        return 'ti_feeds_news' if options.get('kind') == 'news' else 'ti_feeds_vuln'
