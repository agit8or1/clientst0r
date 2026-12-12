"""Generate Threat & Exposure findings in the background (118.17).

    manage.py threat_exposure_findings            # every customer with assessment data
    manage.py threat_exposure_findings --org 12   # one customer

Reads only stored records (the latest stored score result, endpoint finding
candidates, remote access detections, backup records); see
threat_exposure.findings_generate. Does nothing while the module or the
"Automated findings" switch is off. Automated tickets also need "Automated
ticket creation"; a finding never gets a second ticket.
"""
from django.core.management.base import BaseCommand, CommandError

from threat_exposure import access, findings_generate


class Command(BaseCommand):
    help = 'Create, update, reopen and clear Threat & Exposure findings from stored assessment data.'

    def add_arguments(self, parser):
        parser.add_argument('--org', type=int)

    def handle(self, *args, **opts):
        if not access.feature_enabled(findings_generate.SWITCH):
            self.stdout.write('Threat & Exposure Assessment or "Automated findings" is off; nothing to do.')
            return
        from core.models import Organization
        if opts['org']:
            orgs = list(Organization.objects.filter(pk=opts['org']))
            if not orgs:
                raise CommandError('No such customer.')
        else:
            orgs = list(Organization.objects.filter(pk__in=findings_generate.customers_with_data()).order_by('pk'))
        totals = {}
        for org in orgs:
            try:
                summary = findings_generate.sync(org) or {}
            except Exception as exc:  # noqa: BLE001 - one customer never stops the others
                self.stderr.write(f'{org}: failed ({exc})')
                continue
            for k, v in summary.items():
                totals[k] = totals.get(k, 0) + v
        self.stdout.write(f'{len(orgs)} customer(s): ' + ', '.join(f'{v} {k}' for k, v in sorted(totals.items())))
