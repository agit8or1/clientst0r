"""Scheduled Threat & Exposure snapshots and their retention (118.18).

    manage.py threat_exposure_snapshots           # due daily / weekly / monthly snapshots, then retention
    manage.py threat_exposure_snapshots --org 12 --kind manual --reason "QBR prep"

Daily for every assessed customer, weekly on Mondays, monthly on the first
of the month, each at most once a day. Retention removes snapshots older than
the evidence retention (keeping each customer's newest and those linked to an
incident record). Does nothing while the module or "Historical snapshots" is
off (retention needs the module only).
"""
from django.core.management.base import BaseCommand, CommandError

from threat_exposure import access, snapshots


class Command(BaseCommand):
    help = 'Take due Threat & Exposure snapshots and apply the evidence retention.'

    def add_arguments(self, parser):
        parser.add_argument('--org', type=int)
        parser.add_argument('--kind', default='manual')
        parser.add_argument('--reason', default='')
        parser.add_argument('--no-prune', action='store_true')

    def handle(self, *args, **opts):
        if not access.module_enabled():
            self.stdout.write('Threat & Exposure Assessment is off; nothing to do.')
            return
        if opts['org']:
            from core.models import Organization
            org = Organization.objects.filter(pk=opts['org']).first()
            if org is None:
                raise CommandError('No such customer.')
            snap = snapshots.take(org, opts['kind'], reason=opts['reason'])
            self.stdout.write(f'{org}: ' + ('snapshot taken' if snap else 'no snapshot (snapshots off)'))
            return
        stored = snapshots.run_scheduled(stdout=self.stdout)
        removed = 0 if opts['no_prune'] else snapshots.prune()
        self.stdout.write(f'{stored} snapshot(s) taken, {removed} removed by retention.')
