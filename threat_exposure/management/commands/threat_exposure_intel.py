"""Threat intelligence correlation (`threat_exposure_intel` task, 118.25).

Copies the asset vulnerability records into the advisory store, re-derives
every customer's advisory matches from stored inventory, and queues a
background recalculation for each customer whose matches changed. Reads
local records only; nothing is downloaded or probed. Does nothing while the
module or "Threat intelligence" is off (stored advisories and matches are
kept).
"""
from django.core.management.base import BaseCommand

from threat_exposure import intel, jobs


class Command(BaseCommand):
    help = 'Threat & Exposure: correlate advisories with customer inventory and queue recalculations.'

    def add_arguments(self, parser):
        parser.add_argument('--org', type=int, help='Only this customer (organization id).')

    def handle(self, *args, **opts):
        if not jobs.job_allowed(intel.SWITCH):
            self.stdout.write('Threat & Exposure Assessment or Threat intelligence is off; nothing to do.')
            return
        from threat_exposure.intel.affected import resolve_pending
        resolve_pending()  # 119.9: affected products identified in the catalog before matching
        created, updated = intel.import_vulnerabilities()
        self.stdout.write(f'{created} advisory(ies) added and {updated} updated from asset vulnerability records.')
        if opts.get('org'):
            from core.models import Organization
            from threat_exposure import recalc
            org = Organization.objects.get(pk=opts['org'])
            summary = intel.correlate_org(org)
            if summary['changed']:
                recalc.request(org, reason='threat intelligence matches changed', inline=False)
            results = {org.pk: summary}
        else:
            results = intel.correlate_all()
        changed = sum(1 for s in results.values() if s['changed'])
        self.stdout.write(f'{len(results)} customer(s) correlated, {changed} queued for recalculation.')
