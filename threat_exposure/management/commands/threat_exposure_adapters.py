"""Integration adapters (118.24), scheduled by the core scheduler
(`threat_exposure_adapters` task): for every active customer, map the data
existing integrations have already stored (RMM, device management, security
vendor connections and alerts, backup monitoring, Microsoft 365, website
monitors, domains and DNS, network configuration, the Customer 360 security
profile) to observations, fill unanswered control rows, detect conflicts with
recorded answers and queue a recalculation for customers whose observations
changed. Reads Clientst0r's own database only: no outside call, no scanning.

Does nothing while the module or the "Integration adapters" switch (off by
default) is off.
"""
from django.core.management.base import BaseCommand

from threat_exposure import access
from threat_exposure.adapters import runner


class Command(BaseCommand):
    help = 'Threat & Exposure: read stored integration data into observations and detect conflicts.'

    def add_arguments(self, parser):
        parser.add_argument('--org', type=int, action='append', help='Only this customer (repeatable).')

    def handle(self, *args, **opts):
        if not access.module_enabled():
            self.stdout.write('Threat & Exposure Assessment is off; nothing to do.')
            return
        if not access.feature_enabled(runner.SWITCH):
            self.stdout.write('Integration adapters are off; nothing to do.')
            return
        runner.run_all(stdout=self.stdout, org_ids=opts.get('org'))
