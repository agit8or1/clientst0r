"""Recalculate Threat & Exposure scores in the background (118.4 / 118.5).

    manage.py threat_exposure_recalculate            # customers queued by a change
    manage.py threat_exposure_recalculate --all      # every customer with assessment data
    manage.py threat_exposure_recalculate --org 12   # one customer (always recalculated)

Does nothing while the module is off. Scheduled by the core scheduler (118.16:
`threat_exposure_recalc` every 15 minutes, `threat_exposure_recalc_all` daily; threat_exposure.jobs). The queue and `--all` also need the
"Automated scoring" switch. Unchanged inputs (same fingerprint, configuration
revision and model, computed within a day) are not stored again.
"""
from django.core.management.base import BaseCommand, CommandError

from threat_exposure import access, jobs, recalc


class Command(BaseCommand):
    help = 'Recalculate Threat & Exposure scores of queued customers (or --all / --org).'

    def add_arguments(self, parser):
        parser.add_argument('--all', action='store_true')
        parser.add_argument('--org', type=int)
        parser.add_argument('--limit', type=int, default=None)

    def handle(self, *args, **opts):
        if not access.module_enabled():
            self.stdout.write('Threat & Exposure Assessment is off; nothing to do.')
            return
        from core.models import Organization
        if opts['org']:
            org = Organization.objects.filter(pk=opts['org']).first()
            if org is None:
                raise CommandError('No such customer.')
            row = recalc.recalculate(org, force=True)
            self.stdout.write(f'{org}: {row.final_score if row and row.final_score is not None else "insufficient data"}')
            return
        if not jobs.job_allowed('automated_scoring_enabled'):
            self.stdout.write('Automated scoring is off; nothing to do.')
            return
        if opts['all']:
            from threat_exposure.models import BusinessProfile, ControlAssessment, ExternalService
            ids = (set(ControlAssessment.objects.values_list('organization_id', flat=True))
                   | set(ExternalService.objects.values_list('organization_id', flat=True))
                   | set(BusinessProfile.objects.values_list('organization_id', flat=True)))
            count = 0
            for org in Organization.objects.filter(pk__in=ids).order_by('pk'):
                recalc.recalculate(org)
                count += 1
            self.stdout.write(f'{count} customer(s) recalculated.')
            return
        done = recalc.process_queue(opts['limit'], stdout=self.stdout)
        self.stdout.write(f'{done} queued customer(s) recalculated.')
